import { Rectangle, Texture } from './vendor/pixi.min.mjs';

export function createRiverTextures() {
  const canvas = document.createElement('canvas');
  canvas.width = 304;
  canvas.height = 80;
  const context = canvas.getContext('2d');

  const glint = context.createLinearGradient(4, 16, 124, 16);
  glint.addColorStop(0, 'rgba(255,255,255,0)');
  glint.addColorStop(.19, 'rgba(255,255,255,.20)');
  glint.addColorStop(.41, 'rgba(255,255,255,.68)');
  glint.addColorStop(.56, 'rgba(255,255,255,.20)');
  glint.addColorStop(.68, 'rgba(255,255,255,.40)');
  glint.addColorStop(.58, 'rgba(255,255,255,.33)');
  glint.addColorStop(.76, 'rgba(255,255,255,.52)');
  glint.addColorStop(1, 'rgba(255,255,255,0)');
  context.fillStyle = glint;
  context.beginPath();
  context.moveTo(4, 16);
  context.bezierCurveTo(33, 12, 79, 12, 124, 16);
  context.bezierCurveTo(86, 19, 46, 20, 4, 16);
  context.fill();

  context.save();
  context.translate(144, 0);
  context.lineCap = 'round';
  const paths = [
    [24, 39, 48, 31, 89, 19, 144, 15],
    [27, 41, 51, 48, 97, 62, 148, 65],
    [45, 40, 62, 36, 91, 30, 113, 27],
  ];
  for (const [index, points] of paths.entries()) {
    const [x, y, c1x, c1y, c2x, c2y, endX, endY] = points;
    const gradient = context.createLinearGradient(x, y, endX, endY);
    gradient.addColorStop(0, 'rgba(255,255,255,0)');
    gradient.addColorStop(.16, `rgba(255,255,255,${index === 2 ? .15 : .34})`);
    gradient.addColorStop(.31, 'rgba(255,255,255,.19)');
    gradient.addColorStop(.37, 'rgba(255,255,255,.05)');
    gradient.addColorStop(.44, 'rgba(255,255,255,.18)');
    gradient.addColorStop(.56, 'rgba(255,255,255,.20)');
    gradient.addColorStop(.76, 'rgba(255,255,255,.08)');
    gradient.addColorStop(1, 'rgba(255,255,255,0)');
    context.strokeStyle = gradient;
    context.lineWidth = index === 2 ? 3 : 5;
    context.beginPath();
    context.moveTo(x, y);
    context.bezierCurveTo(c1x, c1y, c2x, c2y, endX, endY);
    context.stroke();
  }
  context.restore();

  const atlas = Texture.from(canvas);
  const textures = {
    glint: new Texture({source: atlas.source, frame: new Rectangle(0, 0, 128, 32)}),
    wake: new Texture({source: atlas.source, frame: new Rectangle(144, 0, 160, 80)}),
    destroy() {
      textures.glint.destroy();
      textures.wake.destroy();
      atlas.destroy(true);
    },
  };
  return textures;
}
