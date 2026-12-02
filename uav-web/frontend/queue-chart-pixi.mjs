import { Application, Graphics } from './vendor/pixi.min.mjs';

export async function createQueueChart(onContextLoss) {
  const canvas = document.createElement('canvas');
  const app = new Application();
  const handleContextLoss = event => {
    event.preventDefault();
    onContextLoss();
  };
  canvas.addEventListener('webglcontextlost', handleContextLoss);

  try {
    await app.init({
      canvas,
      width: 1,
      height: 20,
      autoStart: false,
      backgroundAlpha: 0,
      preference: 'webgl',
      resolution: Math.min(window.devicePixelRatio || 1, 2),
      autoDensity: true,
    });
  } catch (error) {
    canvas.removeEventListener('webglcontextlost', handleContextLoss);
    if (app.renderer) app.renderer.destroy({ removeView: true });
    throw error;
  }

  const bars = new Graphics();
  app.stage.addChild(bars);
  let destroyed = false;

  return {
    canvas,
    render(counts, width) {
      if (destroyed) return;
      const chartWidth = Math.max(1, Math.round(width));
      app.renderer.resize(chartWidth, 20);
      bars.clear();
      const visible = counts.filter(item => item.count > 0);
      const total = visible.reduce((sum, item) => sum + item.count, 0);
      const gap = 3;
      const availableWidth = Math.max(0, chartWidth - gap * (visible.length - 1));
      let x = 0;
      for (const item of visible) {
        const segmentWidth = availableWidth * item.count / total;
        bars.roundRect(x, 3, segmentWidth, 14, Math.min(4, segmentWidth / 2)).fill(item.color);
        x += segmentWidth + gap;
      }
      app.render();
    },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      canvas.removeEventListener('webglcontextlost', handleContextLoss);
      // The landscape uses the same PixiJS resources across tabs.
      app.destroy({ removeView: true }, { children: true });
    },
  };
}
