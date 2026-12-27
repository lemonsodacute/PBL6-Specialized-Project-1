import test from 'node:test';
import assert from 'node:assert/strict';
import { detectObjects, createFaceGate, faceSample } from '../public/proctor-v1/screen.mjs';

function scene(...items) {
  const data=new Float32Array(10*8400);
  for (const [i,[id,x,confidence=.85]] of items.entries()) {
    for(const [k,v] of [x,320,80,120].entries()) data[k*8400+i]=v;
    data[(4+id)*8400+i]=confidence;
  }
  return detectObjects(data,640,480,0,80);
}

test('one person and laptop are quiet, duplicate person boxes are suppressed',()=>{
  const result=scene([0,100],[0,103],[3,400]);
  assert.equal(result.candidate,false);
  assert.equal(result.boxes.length,2);
  assert.deepEqual(result.boxes[0].bbox,[60/640,180/480,140/640,300/480]);
});
test('two distinct people, phone, book, headphones, watch need verification',()=>{
  assert.ok(scene([0,110],[0,405]).candidate);
  for (const id of [1,2,4,5]) assert.ok(scene([id,224]).candidate);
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
