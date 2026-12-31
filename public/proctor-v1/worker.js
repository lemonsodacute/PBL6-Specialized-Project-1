// Classic dedicated worker: the MediaPipe WASM loader uses importScripts.
// Only local assets and pixel buffers enter this worker. It has no exam credentials.
'use strict';
const base = new URL('runtime/', self.location.href).href;
let detector, landmarker, gate, screen, context, pixels, shouldInspect;
let objectPending = false, reminders, confirm;
async function initialize(config) {
  screen = await import('./screen.mjs?v=9');
  shouldInspect = screen.createObjectSchedule();
  reminders = screen.createReminders();
  confirm = screen.createConfirmations();
  const loadObjects = async () => {
    importScripts(base + 'ort.wasm.min.js');
    self.ort.env.wasm.wasmPaths = base;
    self.ort.env.wasm.numThreads = 1;
    detector = await self.ort.InferenceSession.create(base + 'objects.onnx', {executionProviders:['wasm']});
    if (detector.inputNames[0] !== 'images' || detector.outputNames[0] !== 'output0' ||
        detector.outputMetadata[0].shape.join(',') !== '1,10,8400') throw Error('Wrong model');
    context = new OffscreenCanvas(640,640).getContext('2d',{willReadFrequently:true});
    pixels = new Float32Array(3 * 640 * 640);
  };
  const loadGaze = async () => {
    const {FilesetResolver,FaceLandmarker} = await import(base + 'vision_bundle.mjs');
    landmarker = await FaceLandmarker.createFromOptions(await FilesetResolver.forVisionTasks(base.slice(0,-1)), {
      baseOptions:{modelAssetPath:base+'face.task', delegate:'CPU'},
      runningMode:'VIDEO', numFaces:2, outputFaceBlendshapes:true, outputFacialTransformationMatrixes:true,
    });
    gate = screen.createFaceGate();
  };
  await Promise.all([config.objects && loadObjects(), config.gaze && loadGaze()]);
}

async function objects(bitmap, faceBox) {
  const scale = 640 / Math.max(bitmap.width,bitmap.height);
  const width = Math.round(bitmap.width*scale), height = Math.round(bitmap.height*scale);
  const padX = Math.floor((640-width)/2), padY = Math.floor((640-height)/2);
  context.fillStyle = '#727272';
  context.fillRect(0,0,640,640);
  context.drawImage(bitmap,padX,padY,width,height);
  const rgba = context.getImageData(0,0,640,640).data;
  const plane = 640*640;
  for (let i=0; i<plane; i++) {
    pixels[i]=rgba[4*i]/255;
    pixels[i+plane]=rgba[4*i+1]/255;
    pixels[i+2*plane]=rgba[4*i+2]/255;
  }
  const tensor = new self.ort.Tensor('float32',pixels,[1,3,640,640]);
  const {output0} = await detector.run({images:tensor});
  try { return screen.detectObjects(output0.data,width,height,padX,padY,faceBox,reminders,confirm); }
  finally { output0.dispose(); tensor.dispose(); }
}

self.onmessage = async ({data})=>{
  const {bitmap,config} = data;
  try {
    if (config) {
      await initialize(config);
      self.postMessage({ready:true});
      return;
    }
    const gaze = landmarker ? gate(screen.faceSample(
      landmarker.detectForVideo(bitmap,performance.now()),bitmap.width,bitmap.height)) : {};
    const inspect = detector && shouldInspect(performance.now(), objectPending || !landmarker);
    const {candidate:faceCandidate,...face} = gaze;
    // A progress message cannot complete a screening request or skip verification.
    if (inspect && landmarker && data.earlyFace) self.postMessage({earlyFace:face});
    const found = inspect ? await objects(bitmap, face.face?.bbox) : {};
    if (inspect) objectPending = found.candidate;
    const {candidate:objectCandidate,...boxes} = found;
    self.postMessage({candidate:!!(faceCandidate || objectCandidate),preview:{...face,...boxes}});
  } catch {
    self.postMessage({failed:true});
  } finally {
    bitmap?.close();
  }
};
