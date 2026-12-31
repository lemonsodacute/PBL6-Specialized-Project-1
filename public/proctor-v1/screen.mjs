// Advisory only. Boxes use the original, unmirrored camera coordinates.
const clamp = n => Math.max(0, Math.min(1, n));
const area = ([a,b,c,d]) => (c-a)*(d-b);
function overlaps(a, b) {
  const intersection = Math.max(0, Math.min(a[2],b[2])-Math.max(a[0],b[0])) *
    Math.max(0, Math.min(a[3],b[3])-Math.max(a[1],b[1]));
  return intersection > .45 * (area(a)+area(b)-intersection);
}

// YOLO26n lan4, [1, 4+6, 8400]: cx, cy, w, h, then class probabilities.
export function detectObjects(data, width, height, padX, padY, faceBox, reminders) {
  const count = 8400;
  if (data.length !== 10 * count) throw Error('Incompatible detector');
  const candidates = [];
  for (let i=0; i<count; ++i) {
    let score = .20, id = -1;
    for (let j=0; j<6; ++j) {
      const value = data[(4+j)*count+i];
      if (value > score) { score=value; id=j; }
    }
    if (id < 0 || (id === 4 && score < .50)) continue;
    const cx=data[i]-padX, cy=data[i+count]-padY;
    const dx=data[i+2*count]/2, dy=data[i+3*count]/2;
    const bbox=[(cx-dx)/width,(cy-dy)/height,(cx+dx)/width,(cy+dy)/height].map(clamp);
    if (bbox[2]<=bbox[0] || bbox[3]<=bbox[1]) continue;
    // Keep the competing score on the SAME anchor before non-maximum suppression.
    const rival = id===1 || id===2 ? data[(4+3-id)*count+i] : 0;
    candidates.push({class_id:id,bbox,score,ambiguous:rival>=.25 && rival>=.55*score});
  }
  const kept = [];
  for (const box of candidates.sort((a,b)=>b.score-a.score)) {
    if (kept.some(other => other.class_id===box.class_id && overlaps(box.bbox,other.bbox))) continue;
    kept.push(box);
    if (kept.length===32) break;
  }
  // Send every supported object for server-side context and timing checks.
  const candidate = kept.filter(b=>b.class_id===0).length > 1 ||
    kept.some(b=>[1,2,3,4,5].includes(b.class_id));
  // Hide ambiguous eyewear in the live overlay only. The server still
  // receives the candidate for independent verification and human review.
  const visible = kept.filter(({class_id, bbox}) => {
    if (class_id !== 4 || !faceBox) return true;
    const [l,t,r,b]=faceBox;
    const x=(bbox[0]+bbox[2])/2, y=(bbox[1]+bbox[3])/2;
    return !(x>=l+.07*(r-l) && x<=r-.07*(r-l) && y>=t+.22*(b-t) && y<=t+.57*(b-t));
  });
  const prompts = reminders?.(visible, performance.now());
  // The neutral display label is browser-only. Never send a guessed class.
  const boxes=visible.filter(b=>!b.hidden).map(({class_id,bbox,ambiguous})=>
    ({class_id:ambiguous ? 6 : class_id,bbox}));
  return {candidate, ...(prompts ? {reminders:prompts} : {}),
    ...(visible.some(b=>b.phoneReminder) ? {phoneReminder:true} : {}), boxes};
}

function iris(points, a, b, center, top, bottom, width, height) {
  const x = i=>points[i].x*width, y = i=>points[i].y*height;
  const dx=x(b)-x(a), dy=y(b)-y(a), span=Math.hypot(dx,dy);
  if (span<8) return null;
  const down = i=>(y(i)*dx-x(i)*dy)/span;
  const upper=(down(top[0])+down(top[1]))/2;
  const aperture=(down(bottom[0])+down(bottom[1]))/2-upper;
  if (aperture/span<.10 || aperture/span>.65) return null;
  return [1-2*((x(center)-x(a))*dx+(y(center)-y(a))*dy)/(span*span),
          1-2*(down(center)-upper)/aperture,
          (down(center)-down(a))/span];
}

export function faceSample(result, width, height) {
  const faces=result.faceLandmarks;
  if (faces.length!==1) return {candidate:true,face:{status:faces.length?'multiple_faces':'missing', bbox:null}};
  const points=faces[0];
  const xs=points.map(p=>p.x), ys=points.map(p=>p.y);
  const bounds=[Math.min(...xs),Math.min(...ys),Math.max(...xs),Math.max(...ys)];
  const bbox=bounds.map(clamp);
  const partial=bounds.some((v,i)=>v!==bbox[i]);
  // With a cropped chin still show a usable head pose, never learn a baseline.
  if (partial && (bounds[0]<0 || bounds[1]<0 || bounds[2]>1 || bounds[3]>1.15))
    return {candidate:true,face:{status:'out_of_frame',bbox}};
  const m=result.facialTransformationMatrixes?.[0]?.data;
  if (!m || m.length!==16 || points.length<478) return {candidate:true,face:{status:'landmarks',bbox}};
  const right=iris(points,33,133,468,[159,158],[145,153],width,height);
  const left=iris(points,362,263,473,[385,386],[380,374],width,height);
  // MediaPipe Web returns a column-major transform. Match the worker's
  // y-up to y-down conversion, with anatomical right and up positive.
  const degrees=180/Math.PI;
  const pose=[Math.atan2(m[2],Math.hypot(m[0],m[1]))*degrees,
              -Math.atan2(m[6],m[10])*degrees,Math.atan2(-m[1],m[0])*degrees];
  if (!pose.every(Number.isFinite)) return {candidate:true,face:{status:'pose',bbox}};
  if (partial) return {candidate:true,face:{status:'out_of_frame',bbox},pose};
  const scores=Object.fromEntries((result.faceBlendshapes?.[0]?.categories ?? []).map(c=>[c.categoryName,c.score]));
  const blink=Math.max(scores.eyeBlinkLeft ?? 0,scores.eyeBlinkRight ?? 0)>.50;
  if (blink || !left || !right || [left,right].some(a=>!a.every(Number.isFinite) ||
      Math.abs(a[0])>1.3 || Math.abs(a[1])>1.3)) return {candidate:true,face:{status:'eyes',bbox},pose};
  const down=Math.min(scores.eyeLookDownLeft ?? 0,scores.eyeLookDownRight ?? 0);
  return {face:{status:'detected',bbox},down,cornerY:[left[2],right[2]],values:[...pose,(left[0]+right[0])/2,(left[1]+right[1])/2]};
}

// Preview in the student's anatomical coordinates. These labels never enter
// the server's incident, evidence or lock calculations.
function directions([yaw,pitch,roll,h,v]) {
  const turn = Math.abs(yaw)/13, nod = Math.abs(pitch)/10, tilt = Math.abs(roll)/17;
  let head = 'HEAD_NEUTRAL';
  if (Math.max(turn,nod,tilt) >= 1) {
    if (turn>=nod && turn>=tilt) head = yaw>0 ? 'HEAD_RIGHT' : 'HEAD_LEFT';
    else if (nod>=tilt) head = pitch>0 ? 'HEAD_UP' : 'HEAD_DOWN';
    else head = roll>0 ? 'HEAD_TILT_LEFT' : 'HEAD_TILT_RIGHT';
  }
  if (!Number.isFinite(h) || !Number.isFinite(v)) return {head};
  const eyes = Math.max(Math.abs(h)/.23,Math.abs(v)/.19)<1 ? 'GAZE_CENTER'
    : Math.abs(h)/.23>=Math.abs(v)/.19 ? (h>0?'GAZE_RIGHT':'GAZE_LEFT')
    : (v>0?'GAZE_UP':'GAZE_DOWN');
  return {head,eyes};
}

// A strong single detection can prompt immediately. Require a spatial match
// for weaker hits. An unstable label is a reason to ask, never to penalize.
export function createReminders() {
  let previous=[], previousHeadphones=[], peopleAt=-Infinity, lastPhone=-Infinity, reminded=false;
  return (boxes, now) => {
    const prompts=new Set();
    if (boxes.filter(b=>b.class_id===0 && b.score>=.25).length>=2) {
      if (now>peopleAt && now-peopleAt<=2000) prompts.add('people');
      peopleAt=now;
    } else peopleAt=-Infinity;
    // Only a phone near a visible torso can escalate locally. Keep sending
    // all candidates, including background and ambiguous objects, for review.
    const people=boxes.filter(b=>b.class_id===0 && b.score>=.50 && area(b.bbox)>=.08);
    const handheld=boxes.filter(b=>[1,2].includes(b.class_id)).sort((a,b)=>b.score-a.score);
    const current=[];
    for (const box of handheld) {
      const {bbox,score,class_id:id}=box;
      if (current.some(hit=>overlaps(bbox,hit.bbox)) ||
          boxes.some(b=>b.class_id===3 && b.score>=.35 && overlaps(bbox,b.bbox))) {
        box.hidden=true;
        continue;
      }
      const prev=previous.find(hit=>now>hit.time && now-hit.time<=900 && overlaps(bbox,hit.bbox));
      const conflict=box.ambiguous || handheld.some(b=>b.class_id!==id && b.score>=.30 &&
        b.score>=.55*score && overlaps(bbox,b.bbox)) || (prev && prev.id!==id && prev.score>=.4);
      const uncertainUntil=conflict ? now+800 : (prev?.uncertainUntil ?? 0);
      box.ambiguous=now<uncertainUntil || score<.50;
      const [x1,y1,x2,y2]=bbox, cx=(x1+x2)/2, cy=(y1+y2)/2;
      const near=people.some(({bbox:[l,t,r,b]})=>{
        if (cy<t+(b-t)/3 || cy>b) return false;
        if (cx>l && cx<r) return true;
        return id===2 && Math.min(r,x2)-Math.max(l,x1)>=.15*(x2-x1)
          && y2-y1>=.15*(b-t) && x2-x1<=.65*(r-l);
      });
      const strong=id===2 && !box.ambiguous && score>=.60 && near;
      const same=strong && prev?.strong && prev.id===id;
      const since=same ? prev.since : now, samples=same ? prev.samples+1 : 1;
      current.push({bbox,id,score,time:now,uncertainUntil,strong,since,samples});
      if (strong) {
        if (now-lastPhone>1600) reminded=false;
        lastPhone=now;
        if (!reminded && samples>=3 && now-since>=750) {
          box.phoneReminder=true;
          reminded=true;
        }
      }
      // Do not label a disconnected object at the edge as a held book.
      if (people.length && !near && (id===1 || x1<=.001 || x2>=.999)) {
        box.hidden=true;
        continue;
      }
      if (score>=.66 || (score>=.30 && prev?.score>=.30)) {
        prompts.add(box.ambiguous ? 'handheld' : id===1 ? 'book' : 'phone');
      }
    }
    previous=current;
    // Same prompt rule. A headphone is worn, so it never competes with a
    // phone or book label for the same region.
    const headphones=boxes.filter(b=>b.class_id===4 && b.score>=.50);
    if (headphones.some(({bbox,score})=>score>=.66 || previousHeadphones.some(hit=>
        now>hit.time && now-hit.time<=900 && overlaps(bbox,hit.bbox)))) prompts.add('headphone');
    previousHeadphones=headphones.map(({bbox})=>({bbox,time:now}));
    return [...prompts];
  };
}

// Freeze a local relative reference only from plausible neutral samples.
// This is a sensitive prefilter, not the authoritative server calibration.
export function createFaceGate() {
  let baseline=null, samples=[], neutralCorners=null, neutralDown=0, lastDown=-Infinity;
  let nodding=false;
  function readPose(values) {
    const reading=directions(values);
    // Relax only the exit boundary, so jitter near 10° does not restart a nod.
    if (nodding && reading.head==='HEAD_NEUTRAL' && values[1]<=-8) reading.head='HEAD_DOWN';
    nodding=reading.head==='HEAD_DOWN';
    return reading;
  }
  const limits=[18,12,15,.25,.22];
  const spread=[6,6,6,.12,.12];
  return (sample, now=performance.now())=>{
    const {values, face}=sample;
    if (!values || !values.every(Number.isFinite)) {
      samples=[]; lastDown=-Infinity;
      const pose=sample.pose;
      if (pose?.length===3 && pose.every(Number.isFinite)) {
        const {head}=readPose(pose.map((v,i)=>v-(baseline?.[i]??0)));
        return {face,candidate:true,head};
      }
      nodding=false;
      return {face,candidate:true};
    }
    if (!baseline) {
      if (sample.down>=.50 || values.some((v,i)=>Math.abs(v)>limits[i])) {
        samples=[];
        return {face,candidate:true,...readPose(values)};
      }
      samples.push(sample);
      if (samples.length<7) return {face,candidate:false,initializing:true};
      const columns=values.map((_,i)=>samples.map(row=>row.values[i]).sort((a,b)=>a-b));
      if (columns.some((col,i)=>col[5]-col[1]>spread[i])) {
        samples.shift(); return {face,candidate:true,initializing:true};
      }
      baseline=columns.map(col=>col[3]);
      const corners=samples.map(row=>row.cornerY);
      neutralDown=samples.map(row=>row.down ?? 0).sort((a,b)=>a-b)[3];
      if (corners.every(c=>c?.length===2)) {
        neutralCorners=[0,1].map(i=>corners.map(c=>c[i]).sort((a,b)=>a-b)[3]);
      }
      samples=[];
    }
    const [yaw,pitch,roll,h,v]=values.map((n,i)=>n-baseline[i]);
    const candidate=Math.abs(yaw)>=13 || Math.abs(pitch)>=10 || Math.abs(roll)>=17 ||
      Math.abs(h)>=.23 || Math.abs(v)>=.19;
    const reading=readPose([yaw,pitch,roll,h,v]);
    // The upper eyelid follows the iris down. Check motion relative to the
    // corners plus both eyeLookDown scores, separately from head pitch.
    const drop=neutralCorners && sample.cornerY?.length===2
      ? Math.min(...sample.cornerY.map((y,i)=>y-neutralCorners[i])) : 0;
    const recent=now>lastDown && now-lastDown<=1200;
    // Eye shape varies with glasses and camera elevation. A smaller score
    // must rise above neutral AND agree with motion in both eyes.
    const relative=sample.down>=.32 && sample.down-neutralDown>=.12 &&
      (drop>=.035 || (drop>=.018 && v<=-.055));
    const confirmed=sample.down>=.48 && (drop>=.025 || v<=-.09);
    const down=Math.abs(yaw)<18 && Math.abs(pitch)<16 && Math.abs(h)<.23 &&
      (confirmed || relative || (recent && sample.down>=.30 && drop>=.018 && v<=-.04));
    if (down && recent) reading.eyes='GAZE_DOWN';
    lastDown=down ? now : -Infinity;
    return {candidate:candidate || down || nodding,face,...reading};
  };
}

// Keep face checks on every sample. Under steady input, alternate detector
// frames; never skip twice or defer an object check after a slow round trip.
export function createObjectSchedule() {
  let last = -Infinity, skipped = false;
  return (now, urgent) => {
    if (!urgent && !skipped && now - last < 350) {
      skipped = true;
      return false;
    }
    last = now;
    skipped = false;
    return true;
  };
}
