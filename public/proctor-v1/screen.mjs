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
    if (bbox[2]>bbox[0] && bbox[3]>bbox[1]) candidates.push({class_id:id,bbox,score});
  }
  const kept = [];
  for (const box of candidates.sort((a,b)=>b.score-a.score)) {
    if (kept.some(other => other.class_id===box.class_id && overlaps(box.bbox,other.bbox))) continue;
    kept.push(box);
    if (kept.length===32) break;
  }
  // A single person and their laptop are allowed by the server policy.
  const candidate = kept.filter(b=>b.class_id===0).length > 1 ||
    kept.some(b=>[1,2,4,5].includes(b.class_id));
  // Hide ambiguous eyewear in the live overlay only. The server still
  // receives the candidate for independent verification and human review.
  const visible = kept.filter(({class_id, bbox}) => {
    if (class_id !== 4 || !faceBox) return true;
    const [l,t,r,b]=faceBox;
    const x=(bbox[0]+bbox[2])/2, y=(bbox[1]+bbox[3])/2;
    return !(x>=l+.07*(r-l) && x<=r-.07*(r-l) && y>=t+.22*(b-t) && y<=t+.57*(b-t));
  });
  return {candidate, ...(reminders ? {reminders:reminders(visible,performance.now())} : {}), boxes:visible.map(({class_id,bbox})=>({class_id,bbox}))};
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
          1-2*(down(center)-upper)/aperture];
}

export function faceSample(result, width, height) {
  const faces=result.faceLandmarks;
  if (faces.length!==1) return {candidate:true,face:{status:faces.length?'multiple_faces':'missing', bbox:null}};
  const points=faces[0];
  const xs=points.map(p=>p.x), ys=points.map(p=>p.y);
  const bounds=[Math.min(...xs),Math.min(...ys),Math.max(...xs),Math.max(...ys)];
  const bbox=bounds.map(clamp);
  if (bounds.some((v,i)=>v!==bbox[i])) return {candidate:true,face:{status:'out_of_frame',bbox}};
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
  if (!left || !right) return {candidate:true,face:{status:'eyes',bbox},pose};
  return {face:{status:'detected',bbox}, values:[...pose,(left[0]+right[0])/2,(left[1]+right[1])/2]};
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

// Keep weak proposals available for verification, but require repeat observations
// before prompting. Skipped detector frames are not negative observations.
export function createReminders() {
  const seen = new Map();
  return (boxes, now) => {
    const current = new Set();
    if (boxes.filter(b=>b.class_id===0 && b.score>=.25).length>=2) current.add('people');
    for (const box of boxes) {
      if (box.score<.50 || ![1,2].includes(box.class_id)) continue;
      if (boxes.some(b=>b.class_id!==box.class_id && [1,2,3].includes(b.class_id)
          && b.score>=.5 && overlaps(box.bbox,b.bbox))) continue;
      current.add(box.class_id===1?'book':'phone');
    }
    for (const key of seen.keys()) if (!current.has(key)) seen.delete(key);
    const prompts=[];
    for (const key of current) {
      const prev=seen.get(key);
      if (prev!==undefined && now>prev && now-prev<=2000) prompts.push(key);
      seen.set(key,now);
    }
    return prompts;
  };
}

// Freeze a local relative reference only from plausible neutral samples.
// This is a sensitive prefilter, not the authoritative server calibration.
export function createFaceGate() {
  let baseline=null, samples=[];
  const limits=[18,12,15,.25,.22];
  const spread=[6,6,6,.12,.12];
  return sample=>{
    const {values, face}=sample;
    if (!values || !values.every(Number.isFinite)) {
      samples=[];
      const pose=sample.pose;
      if (pose?.length===3 && pose.every(Number.isFinite)) {
        const {head}=directions(pose.map((v,i)=>v-(baseline?.[i]??0)));
        return {face,candidate:true,head};
      }
      return {face,candidate:true};
    }
    if (!baseline) {
      if (values.some((v,i)=>Math.abs(v)>limits[i])) {
        samples=[]; return {face,candidate:true,...directions(values)};
      }
      samples.push(values);
      if (samples.length<7) return {face,candidate:false,initializing:true};
      const columns=values.map((_,i)=>samples.map(row=>row[i]).sort((a,b)=>a-b));
      if (columns.some((col,i)=>col[5]-col[1]>spread[i])) {
        samples.shift(); return {face,candidate:true,initializing:true};
      }
      baseline=columns.map(col=>col[3]);
      samples=[];
    }
    const [yaw,pitch,roll,h,v]=values.map((n,i)=>n-baseline[i]);
    const candidate=Math.abs(yaw)>=13 || Math.abs(pitch)>=10 || Math.abs(roll)>=17 ||
      Math.abs(h)>=.23 || Math.abs(v)>=.19;
    return {candidate,face,...directions([yaw,pitch,roll,h,v])};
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
