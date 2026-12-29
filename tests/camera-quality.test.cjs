const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const ts = require('typescript');
function load(path, env={}) {
  const {outputText}=ts.transpileModule(readFileSync(path,'utf8'),{
    compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.CommonJS},
  });
  const exports={};
  new Function('exports',...Object.keys(env),outputText)(exports,...Object.values(env));
  return exports;
}
const camera='components/identity/captureLiveFrame.ts';
function pattern(variation, glare=false) {
  const rgba = new Uint8ClampedArray(96 * 96 * 4);
  for (let j=0; j<96*96; j++) {
    const n = glare && Math.floor(j/96)===32 && j%96>12 && j%96<84
      ? 255 : 135+(j%2 ? variation : -variation);
    rgba.set([n,n,n,255],4*j);
  }
  return rgba;
}
test('sharp samples without clipped bands outrank blurry or reflective samples',()=>{
  const {portraitQuality}=load(camera);
  const clean=portraitQuality(pattern(8),96);
  assert.ok(clean>portraitQuality(pattern(2),96));
  assert.ok(clean>portraitQuality(pattern(8,true),96));
});
test('identity takes a fresh burst but encodes only the best unaltered full frame; gaze captures once',async()=>{
  const frames = [pattern(1),pattern(9,true),pattern(9),pattern(0),pattern(0)];
  let samples=0, selected, encoded=0;
  const stream={getVideoTracks:()=>[{readyState:'live',enabled:true}]};
  const video={srcObject:stream,isConnected:true,readyState:3,videoWidth:640,videoHeight:480,
    requestVideoFrameCallback(callback){samples++;queueMicrotask(callback);return 1;}};
  const document={createElement(){
    const canvas={getContext:()=>({
      getImageData:()=>({data:frames[samples-1]}),
      drawImage(source,...args){
        assert.equal(source,video);
        if(canvas.width===640) {assert.deepEqual(args,[0,0,640,480]);selected=samples;}
      },
    }),toBlob(fn){encoded++;fn({selected});}};
    return canvas;
  }};
  const {captureLiveFrame}=load(camera,{window:{setTimeout},document});
  const image=await captureLiveFrame(video,stream);
  assert.equal(image.selected,3);
  assert.equal(samples,4);
  assert.equal(encoded,1);
  const gaze=await captureLiveFrame(video,stream,'gaze');
  assert.equal(gaze.selected,5);
  assert.equal(encoded,2);
});
test('early face preview does not complete a check or suppress an object alert',async()=>{
  let worker;
  class Worker {
    constructor(){worker=this;}
    postMessage(req){if(req.config)queueMicrotask(()=>this.onmessage({data:{ready:true}}));}
    terminate(){}
  }
  const {ClientScreening}=load('components/proctoring/clientScreening.ts',{Worker,createImageBitmap:async()=>({})});
  const screening=new ClientScreening({version:1,gaze:true,objects:true});
  await screening.ready;
  let preview,done=false;
  const check=screening.inspect({},value=>{preview=value;}).then(v=>{done=true;return v;});
  await new Promise(r=>setImmediate(r));
  worker.onmessage({data:{earlyFace:{face:{status:'detected'}}}});
  await new Promise(r=>setImmediate(r));
  assert.equal(preview.face.status,'detected');
  assert.equal(done,false);
  worker.onmessage({data:{candidate:true,preview:{boxes:[]}}});
  assert.equal((await check).verify,true);
  screening.close();
});
