// Keep the browser runtime and model weights on the exam origin. No CDN or remote inference.
const fs = require('node:fs');
const path = require('node:path');

function prepareProctorAssets(root = path.resolve(__dirname, '..')) {
  const output = path.join(root, 'public/proctor-v1/runtime');
  const models = 'backend/models/proctoring/multitier/';
  const vision = 'node_modules/@mediapipe/tasks-vision/';
  const ort = 'node_modules/onnxruntime-web/dist/';
  const files = {
    'objects.onnx': models + 'yolo26_results_lan4/yolo26n_lan4_6cls/weights/best.onnx',
    'face.task': models + 'face_landmarker.task',
    'vision_bundle.mjs': vision + 'vision_bundle.mjs',
    'ort.wasm.min.js': ort + 'ort.wasm.min.js',
    'ort-wasm-simd-threaded.mjs': ort + 'ort-wasm-simd-threaded.mjs',
    'ort-wasm-simd-threaded.wasm': ort + 'ort-wasm-simd-threaded.wasm',
  };
  for (const suffix of ['internal', 'nosimd_internal']) {
    for (const ext of ['js', 'wasm']) {
      const file = 'vision_wasm_' + suffix + '.' + ext;
      files[file] = vision + 'wasm/' + file;
    }
  }
  fs.mkdirSync(output, { recursive: true });
  for (const [name, relative] of Object.entries(files)) {
    const source = path.join(root, relative), target = path.join(output, name);
    if (!fs.existsSync(source) && relative.startsWith(models)) {
      // Never accidentally serve an old checkpoint as a new one.
      fs.rmSync(target, { force: true });
      console.warn('Missing proctor model ' + relative + '. Affected sessions will use server verification.');
      continue;
    }
    if (!fs.existsSync(target) || !fs.readFileSync(source).equals(fs.readFileSync(target))) {
      fs.copyFileSync(source, target);
    }
  }
}
if (require.main === module) prepareProctorAssets();
module.exports = prepareProctorAssets;
