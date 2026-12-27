// A reproducible, synthetic input for the real local models. No predictions are encoded here.
export function drawPhone(canvas: HTMLCanvasElement) {
  canvas.width = 640;
  canvas.height = 480;
  const c = canvas.getContext('2d')!;
  const wood = c.createLinearGradient(0, 0, 640, 480);
  wood.addColorStop(0, '#f3e1c6');
  wood.addColorStop(1, '#bd966e');
  c.fillStyle = wood;
  c.fillRect(0, 0, 640, 480);
  c.save();
  c.translate(320, 240);
  c.rotate(.23);
  const rounded = (x: number, y: number, w: number, h: number, r: number, color: string | CanvasGradient) => {
    c.fillStyle = color;
    c.beginPath();
    c.roundRect(x, y, w, h, r);
    c.fill();
  };
  c.shadowColor = '#493b28ab';
  c.shadowBlur = 19;
  c.shadowOffsetY = 12;
  rounded(-94, -190, 188, 380, 25, '#181818');
  c.shadowColor = 'transparent';
  rounded(-93, -190, 186, 378, 25, '#686869');
  rounded(-91, -189, 182, 376, 24, '#111215');
  const screen = c.createLinearGradient(0, -180, 0, 180);
  screen.addColorStop(0, '#0f2142');
  screen.addColorStop(.4, '#478ccb');
  screen.addColorStop(1, '#c1d7d9');
  rounded(-84, -182, 168, 362, 18, screen);
  rounded(-27, -179, 54, 13, 8, '#0b0d12');
  c.textAlign = 'center';
  c.fillStyle = '#fff';
  c.font = '500 48px Arial';
  c.fillText('09:41', 0, -94);
  c.font = '12px Arial';
  c.fillText('Friday, December 25', 0, -70);
  rounded(-32, 170, 64, 4, 2, '#fff');
  c.restore();
}
