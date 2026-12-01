import {
  BoxGeometry, Mesh, MeshBasicMaterial, OrthographicCamera, Scene, WebGLRenderer,
} from './vendor/three.module.js';

export async function createQueueChart(onContextLoss) {
  const canvas = document.createElement('canvas');
  const handleContextLoss = event => {
    event.preventDefault();
    onContextLoss();
  };
  canvas.addEventListener('webglcontextlost', handleContextLoss);

  let renderer;
  try {
    renderer = new WebGLRenderer({ canvas, alpha: true, antialias: true });
  } catch (error) {
    canvas.removeEventListener('webglcontextlost', handleContextLoss);
    throw error;
  }
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  const scene = new Scene();
  const camera = new OrthographicCamera(-2, 2, 2, -2, 0.1, 30);
  camera.position.set(5, 4, 8);
  camera.lookAt(0, 1, 0);
  const geometry = new BoxGeometry(0.6, 1, 0.45);
  const bars = [];
  let destroyed = false;

  return {
    canvas,
    render(counts, width) {
      if (destroyed) return;
      const chartWidth = Math.max(1, Math.round(width));
      renderer.setSize(chartWidth, 144);
      const aspect = chartWidth / 144;
      const cameraHeight = Math.max(3.8, (counts.length * 0.9 + 1.5) / aspect);
      camera.left = -cameraHeight * aspect / 2;
      camera.right = cameraHeight * aspect / 2;
      camera.top = cameraHeight / 2;
      camera.bottom = -cameraHeight / 2;
      camera.updateProjectionMatrix();

      while (bars.length > counts.length) {
        const bar = bars.pop();
        scene.remove(bar);
        bar.material.dispose();
      }
      const max = Math.max(1, ...counts.map(item => item.count));
      counts.forEach((item, index) => {
        if (!bars[index]) {
          const bar = new Mesh(geometry, new MeshBasicMaterial());
          scene.add(bar);
          bars.push(bar);
        }
        const bar = bars[index];
        const height = item.count / max * 2;
        bar.material.color.set(item.color);
        bar.visible = height > 0;
        bar.scale.y = height;
        bar.position.set((index - (counts.length - 1) / 2) * 0.9, height / 2, 0);
      });
      renderer.render(scene, camera);
    },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      canvas.removeEventListener('webglcontextlost', handleContextLoss);
      geometry.dispose();
      for (const bar of bars) bar.material.dispose();
      renderer.dispose();
      renderer.forceContextLoss();
      canvas.remove();
    },
  };
}
