import test from 'node:test';
import assert from 'node:assert/strict';
import { createReminders, createConfirmations, createObjectSchedule, detectObjects, createFaceGate, faceSample } from '../public/proctor-v1/screen.mjs';

function scene(...items) {
  const data=new Float32Array(10*8400);
  for (const [i,[id,x,confidence=.85]] of items.entries()) {
    for(const [k,v] of [x,320,80,120].entries()) data[k*8400+i]=v;
    data[(4+id)*8400+i]=confidence;
  }
  return detectObjects(data,640,480,0,80);
}

test('laptop triggers verification while a duplicate person alone does not',()=>{
  const result=scene([0,100],[0,103],[3,400]);
  assert.equal(result.candidate,true);
  assert.equal(scene([0,100],[0,103]).candidate,false);
  assert.equal(result.boxes.length,2);
  assert.deepEqual(result.boxes[0].bbox,[60/640,180/480,140/640,300/480]);
});
test('two distinct people, phone, book, headphones, watch need verification',()=>{
  assert.ok(scene([0,110],[0,405]).candidate);
  for (const id of [1,2,3,4,5]) assert.ok(scene([id,224]).candidate);
  assert.equal(scene([2,224,.1]).candidate,false);
});
test('wrong model shape fails instead of silently passing',()=>{
  assert.throws(()=>detectObjects(new Float32Array(20),640,480,0,80));
});
test('missing or multiple faces request review, never a local verdict',()=>{
  for (const faces of [[],[[],[]]]) {
    const r=faceSample({faceLandmarks:faces},640,480);
    assert.equal(r.candidate,true);
    assert.equal(r.violation,undefined);
  }
});
test('personal reference remains frozen across sustained turns and recovery',()=>{
  const gate=createFaceGate();
  const neutral={values:[2,-2,2,.07,.02]};
  for (let n=0;n<8;n++) assert.equal(gate(neutral).candidate,false);
  for(const [i,delta] of [20,15,25,.35,.30].entries()) {
    for(const sign of [-1,1]) {
      const values=[...neutral.values]; values[i]+=delta*sign;
      for(let n=0;n<12;n++) assert.ok(gate({values}).candidate);
      assert.equal(gate(neutral).candidate,false);
    }
  }
});

test('object checks alternate only on fast quiet input, never on active objects or slow cameras',()=>{
  const sample = createObjectSchedule();
  assert.deepEqual([0,200,400,600,800].map(t=>sample(t,false)),[true,false,true,false,true]);
  assert.equal(sample(1000,true),true);
  assert.equal(sample(1200,true),true);
  assert.equal(sample(1600,false),true);
  assert.equal(sample(2000,false),true);
});

test('eyeglasses do not show a headphone label, ear-side proposals are still checked',()=>{
  const sample=(cx, score)=>{
    const data=new Float32Array(10*8400);
    for (const [k,v] of [cx,260,40,36].entries()) data[k*8400]=v;
    data[8*8400]=score;
    return detectObjects(data,640,480,0,80,[.2,.1,.8,.9]);
  };
  assert.deepEqual(sample(320,.328),{candidate:false,boxes:[]});
  assert.deepEqual(sample(320,.92),{candidate:true,boxes:[]});
  assert.equal(sample(120,.88).boxes[0].class_id,4);
  assert.equal(sample(120,.88).candidate,true);
});

test('local preview distinguishes head and eye directions, including partially obscured eyes',()=>{
  const gate=createFaceGate();
  for(let i=0;i<8;i++) gate({values:[0,0,0,0,0]});
  for (const [sign,name] of [[-1,'LEFT'],[1,'RIGHT']]) {
    const sample=gate({values:[sign*25,0,0,sign*.40,0]});
    assert.equal(sample.head,'HEAD_'+name);
    assert.equal(sample.eyes,'GAZE_'+name);
    assert.ok(sample.candidate);
    const partial=gate({pose:[sign*22,0,0]});
    assert.equal(partial.head,'HEAD_'+name);
    assert.equal(partial.eyes,undefined);
  }
  assert.equal(gate({values:[0,0,0,0,0]}).eyes,'GAZE_CENTER');
  assert.equal(gate({face:{status:'missing'}}).head,undefined);
});

test('medium-confidence live prompts require consecutive observations and clear after absence or timeout',()=>{
  const check=createReminders();
  const boxes=[0,0,1,2].map((class_id,i)=>({class_id,bbox:[.2*i,0,.2*i+.1,.3],score:.65}));
  assert.deepEqual(check(boxes,0),[]);
  assert.deepEqual(check(boxes,300),['people','book','phone']);
  assert.deepEqual(check(boxes.slice(1),500),['book','phone']);
  assert.deepEqual(check([],600),[]);
  assert.deepEqual(check(boxes,900),[]);
  assert.deepEqual(check(boxes,3001),[]);
});

test('strong book/phone prompt on first inference, independent objects remain distinct',()=>{
  const check=createReminders();
  const book={class_id:1,bbox:[0,0,.4,.6],score:.70};
  const phone={class_id:2,bbox:[.5,0,.8,.6],score:.78};
  assert.deepEqual(check([book,phone],0).sort(),['book','phone']);
  assert.deepEqual(check([{...phone,bbox:book.bbox}],250),['handheld']);
  assert.deepEqual(check([{...phone,bbox:book.bbox}],500),['handheld']);
  assert.deepEqual(check([{...phone,bbox:book.bbox}],1100),['phone']);
});
test('headphones prompt by the same rule as phones and books',()=>{
  const item=score=>[{class_id:4,bbox:[.2,.2,.3,.4],score}];
  assert.deepEqual(createReminders()(item(.70),0),['headphone']);
  const check=createReminders();
  assert.deepEqual(check(item(.55),0),[]);
  assert.deepEqual(check(item(.55),300),['headphone']);
  assert.deepEqual(check([],500),[]);
  assert.deepEqual(check(item(.55),700),[]);
});
test('same-anchor, overlapping and low-score handhelds cannot produce competing prompts',()=>{
  const raw=new Float32Array(84000);
  for (const [i,v] of [300,320,100,130].entries()) raw[i*8400]=v;
  raw[5*8400]=.71; raw[6*8400]=.55;
  const result=detectObjects(raw,640,480,0,80,null,createReminders());
  assert.equal(result.candidate,true);
  assert.deepEqual(result.reminders,['handheld']);
  assert.equal(result.boxes[0].class_id,6);
  const box=(id,x=.2,score=.75)=>({class_id:id,bbox:[x,.2,x+.2,.6],score});
  const check=createReminders();
  assert.deepEqual(check([box(1),box(2)],100),['handheld']);
  assert.deepEqual(check([box(1),box(3)],300),[]);
  assert.deepEqual(check([box(1,.2,.46)],500),[]);
  assert.deepEqual(check([box(1,.65,.46)],700),[]);
  assert.deepEqual(check([box(1,.65,.46)],900),['handheld']);
});
test('held phone triggers one local dialog per continuous episode, background book stays quiet',()=>{
  const check=createReminders();
  function frame(now,x=.745,score=.77) {
    const phone={class_id:2,bbox:[x,.61,x+.205,1],score};
    const prompts=check([{class_id:0,score:.9,bbox:[.24,.06,.80,1]},
      {class_id:1,score:.8,bbox:[0,0,.20,1]},phone],now);
    assert.ok(!prompts.includes('book'));
    return !!phone.phoneReminder;
  }
  assert.deepEqual([0,250,500,750,1000,1500,2000].map(t=>frame(t)),[false,false,false,true,false,false,false]);
  check([],2200);
  assert.deepEqual([3800,4050,4300,4550].map(t=>frame(t)),[false,false,false,true]);
  for (const t of [6500,6750,7000,7250,7500]) assert.equal(frame(t,0),false);
  for (const t of [9500,9750,10000,10250]) assert.equal(frame(t,.745,.54),false);
});

const student={class_id:0,score:.9,bbox:[.24,.06,.80,1]};
const near=(class_id,score,bbox=[.4,.55,.6,.85])=>({class_id,score,bbox});
for (const [id,score,kind,bbox] of [[1,.25,'object_book'],[3,.40,'object_laptop'],
  [4,.50,'object_headphone',[.2,.2,.3,.4]],[5,.25,'object_smartwatch']]) {
  test(kind+' counts once after three frames and 750 ms, and again only after it was gone',()=>{
    const check=createConfirmations();
    const item=near(id,score,bbox && [.3,.2,.4,.4]);
    const at=(t,...boxes)=>check([student,...boxes],null,t);
    assert.deepEqual([0,300,749].map(t=>at(t,item)),[[],[],[]]);
    assert.deepEqual(at(750,item),[kind]);
    for (const t of [1100,2000,3500]) assert.deepEqual(at(t,item),[]);
    at(4000);
    assert.deepEqual([6000,6400,6800].map(t=>at(t,item)),[[],[],[kind]]);
    const weak=createConfirmations();
    for (const t of [0,400,800,1200]) assert.deepEqual(weak([student,{...item,score:score-.01}],null,t),[]);
  });
}
test('background, ambiguous and eyewear objects never count in the browser',()=>{
  const quiet=(boxes,face=null)=>{
    const check=createConfirmations();
    for (const t of [0,400,800,1200]) assert.deepEqual(check(boxes,face,t),[]);
  };
  quiet([student,near(1,.8,[0,.1,.15,.4])]);
  quiet([near(1,.8)]);
  quiet([student,near(1,.8),near(2,.5)]);
  quiet([student,{...near(1,.8),ambiguous:true}]);
  quiet([student,near(3,.8),near(1,.3)]);
  quiet([student,near(4,.8,[.45,.3,.55,.36])],[.35,.15,.65,.65]);
});
test('a second person counts once after three frames and 600 ms',()=>{
  const check=createConfirmations();
  const other={class_id:0,score:.25,bbox:[.82,.1,.99,1]};
  assert.deepEqual([0,300,599].map(t=>check([student,other],null,t)),[[],[],[]]);
  assert.deepEqual(check([student,other],null,600),['person_in_background']);
  assert.deepEqual(check([student,other],null,1200),[]);
  assert.deepEqual(check([student],null,1500),[]);
});

test('downward eye movement follows the eye corners even if lids move too; blinks reset it',()=>{
  const gate=createFaceGate();
  const neutral={values:[0,0,0,0,.08],cornerY:[-.07,-.07],down:.08};
  for(let i=0;i<8;i++)gate(neutral,i*200);
  const down={...neutral,cornerY:[-.01,-.02],down:.60};
  assert.equal(gate(down,2000).candidate,true);
  assert.equal(gate(down,2200).eyes,'GAZE_DOWN');
  assert.equal(gate({pose:[0,-14,0],face:{status:'eyes'}},2300).eyes,undefined);
  assert.equal(gate(down,2500).eyes,'GAZE_CENTER');
  assert.equal(gate(neutral,2700).eyes,'GAZE_CENTER');
  assert.equal(gate({...neutral,down:.7},2900).eyes,'GAZE_CENTER');
  const nod=gate({...neutral,values:[0,-18,0,0,.08]},3100);
  assert.equal(nod.head,'HEAD_DOWN');
  assert.equal(nod.eyes,'GAZE_CENTER');
});

test('a mild downward score must rise from baseline with movement in both eyes', () => {
  const gate=createFaceGate();
  const neutral={values:[0,-3,0,0,.08],cornerY:[-.07,-.07],down:.12};
  for(let i=0;i<7;i++) gate(neutral,i*200);
  const mild={...neutral,down:.38};
  for(const cornerY of [[-.07,-.07],[-.01,-.07]]) {
    for(const t of [1500,1750]) assert.equal(gate({...mild,cornerY},t).eyes,'GAZE_CENTER');
  }
  const down={...mild,cornerY:[-.028,-.029]};
  assert.equal(gate(down,2000).candidate,true);
  const result=gate(down,2300);
  assert.equal(result.eyes,'GAZE_DOWN');
  assert.equal(result.head,'HEAD_NEUTRAL');
  assert.equal(gate(neutral,2500).candidate,false);
  const high=createFaceGate();
  for(let i=0;i<7;i++) high(mild,i*200);
  for(const t of [2000,2500]) assert.equal(high(down,t).eyes,'GAZE_CENTER');
});

test('a downward head pose survives small pitch jitter and hidden eyes, then clears at neutral', () => {
  const gate=createFaceGate();
  for(let i=0;i<7;i++) gate({values:[0,4,0,0,0]},i*200);
  assert.equal(gate({values:[0,-5,0,0,0]},1500).head,'HEAD_NEUTRAL');
  assert.equal(gate({values:[0,-8,0,0,0]},1750).head,'HEAD_DOWN');
  const partial=gate({face:{status:'eyes'},pose:[0,-5,0]},2000);
  assert.equal(partial.head,'HEAD_DOWN');
  assert.equal(partial.eyes,undefined);
  const held=gate({values:[0,-5,0,0,0]},2250);
  assert.equal(held.head,'HEAD_DOWN');
  assert.ok(held.candidate);
  assert.equal(gate({values:[0,4,0,0,0]},2500).head,'HEAD_NEUTRAL');
});
