// Score only a small central crop. This is an image-quality heuristic, never an
// identity score. Do not modify the probe or send intermediate frames.
export function portraitQuality(data: Uint8ClampedArray, width: number, glasses = false) {
  let light = 0, edges = 0, glare = 0;
  const count = data.length / 4;
  const luma = (i: number) => (data[i] + 2 * data[i + 1] + data[i + 2]) / 4;
  for (let i = 0; i < data.length; i += 4) {
    const y = luma(i);
    light += y;
    if (i >= width * 4 && (i / 4) % width !== 0) {
      edges += Math.min(40, Math.abs(y - luma(i - 4)) + Math.abs(y - luma(i - width * 4)));
    }
    // Avoid preferring the sharp edges of strong lens reflections.
    if (y > 235) glare += i < data.length * .65 ? 2 : 1;
    if (glasses) {
      // Rank the eye band separately so a bright window or sharp frame edges
      // don't outweigh a reflection on the lens. Never edit the actual image.
      const x = ((i / 4) % width) / width, row = i / data.length;
      if (row > .18 && row < .55 && x > .1 && x < .9 && y > 195) {
        glare += Math.min(1, (y - 195) / 40) * 4;
      }
    }
  }
  return (edges - 150 * glare) / count - Math.abs(light / count - 135) * .04;
}

// Reduce reflected screen light only while collecting the opt-in burst.
// Leave camera settings and the original frames untouched.
export async function captureIdentityPhotos(withGlasses: boolean, capture: () => Promise<Blob>, active: () => boolean) {
  if (!withGlasses) return [await capture()];
  const shade = document.createElement('div');
  shade.setAttribute('role', 'status');
  shade.setAttribute('data-glasses-capture', '');
  Object.assign(shade.style, {
    position: 'fixed', inset: '0', zIndex: '2147483647', display: 'grid', placeItems: 'center',
    background: 'rgba(5, 16, 24, .88)', color: '#d4ece8', fontSize: '18px', textAlign: 'center',
    pointerEvents: 'none',
  });
  shade.textContent = 'Nhìn thẳng vào camera, giữ yên đầu';
  (document.fullscreenElement ?? document.querySelector('dialog[open]') ?? document.body).appendChild(shade);
  const frames: Blob[] = [];
  try {
    await new Promise(resolve => setTimeout(resolve, 300));
    for (let i = 0; i < 3 && active(); i++) {
      shade.textContent = 'Giữ yên đầu · Đang chụp ' + (i + 1) + '/3';
      frames.push(await capture());
    }
    return frames;
  } finally {
    shade.remove();
  }
}

// Each call waits for a new live video frame and creates a new canvas/blob.
export async function captureLiveFrame(video: HTMLVideoElement, stream: MediaStream, mode: 'identity' | 'glasses' | 'gaze' = 'identity'): Promise<Blob> {
  const ready = () => video.isConnected && video.srcObject === stream && !video.paused && video.readyState >= 2
    && video.videoWidth > 0 && stream.getVideoTracks().some(track => track.readyState === 'live' && track.enabled && !track.muted);
  if (!ready()) throw new Error('Hãy bật camera và chờ hình ảnh trực tiếp trước khi xác minh.');
  const nextFrame = () => new Promise<void>((resolve, reject) => {
    const timeout = window.setTimeout(() => {
      if (handle !== undefined) video.cancelVideoFrameCallback(handle);
      reject(new Error('Chưa nhận được ảnh camera mới. Vui lòng thử lại.'));
    }, 2000);
    let handle: number | undefined;
    const done = () => { clearTimeout(timeout); resolve(); };
    if (typeof video.requestVideoFrameCallback === 'function') handle = video.requestVideoFrameCallback(done);
    else requestAnimationFrame(() => requestAnimationFrame(done));
  });
  await nextFrame();
  if (!ready()) throw new Error('Camera đã thay đổi hoặc ngắt kết nối. Vui lòng kiểm tra lại thiết bị.');
  const canvas = document.createElement('canvas');
  const ratio = Math.min(1, (mode === 'gaze' ? 640 : 1280) / Math.max(video.videoWidth, video.videoHeight));
  canvas.width = Math.round(video.videoWidth * ratio);
  canvas.height = Math.round(video.videoHeight * ratio);
  const context = canvas.getContext('2d');
  if (!context) throw new Error('Không thể chụp ảnh camera. Vui lòng thử lại.');
  if (mode !== 'gaze') {
    const preview = document.createElement('canvas');
    preview.width = 96; preview.height = 96;
    const sample = preview.getContext('2d', { willReadFrequently: true });
    if (!sample) throw new Error('Không thể đọc ảnh camera.');
    let best = -Infinity;
    const start = performance.now();
    for (let i = 0; i < 4; i++) {
      if (i) {
        if (performance.now() - start > 420) break;
        await new Promise(resolve => setTimeout(resolve, 65));
        await nextFrame();
      }
      if (!ready()) throw new Error('Camera đã thay đổi. Vui lòng xác minh lại.');
      const size = Math.min(video.videoWidth, video.videoHeight) * .5;
      sample.drawImage(video, (video.videoWidth - size) / 2, (video.videoHeight - size) / 2, size, size, 0, 0, 96, 96);
      const quality = portraitQuality(sample.getImageData(0, 0, 96, 96).data, 96, mode === 'glasses');
      if (quality >= best) {
        best = quality;
        context.drawImage(video, 0, 0, canvas.width, canvas.height);
      }
    }
  } else {
    context.drawImage(video, 0, 0, canvas.width, canvas.height);
  }
  const blob = await new Promise<Blob>((resolve, reject) => canvas.toBlob(value => value ? resolve(value) : reject(new Error('Không thể chụp ảnh camera.')), 'image/jpeg', mode === 'gaze' ? .75 : .94));
  if (!ready()) throw new Error('Camera đã ngắt kết nối. Vui lòng xác minh lại.');
  return blob;
}
