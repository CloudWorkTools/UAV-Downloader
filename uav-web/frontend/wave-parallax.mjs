import {
  MathUtils, Mesh, MeshBasicNodeMaterial, OrthographicCamera, PlaneGeometry,
  Scene, SRGBColorSpace, TextureLoader, Vector2, WebGPURenderer,
} from 'three/webgpu';
import { texture, uniform, uv, vec2, vec3 } from 'three/tsl';

let paused = false;

function oceanColor(art, time, offset) {
  const point = uv();
  const sea = point.y.oneMinus().smoothstep(0.64, 0.97);
  // 遮罩沿著左側捲浪收窄，遠山與地平線保留原本輪廓。
  const crest = point.sub(vec2(0.17, 0.65)).div(vec2(0.33, 0.48))
    .length().smoothstep(0.65, 1).oneMinus();
  const shore = sea.max(crest);
  const swell = point.x.mul(19).add(point.y.mul(12)).sub(time.mul(0.85)).sin();
  const crossWave = point.y.mul(31).sub(point.x.mul(7)).add(time.mul(1.15)).sin();
  const ripple = point.y.mul(154).add(swell.mul(3)).add(point.x.mul(25)).sub(time.mul(2.3)).sin();
  const drift = vec2(crossWave.mul(0.0035), swell.mul(0.007).add(ripple.mul(0.001)));
  const edge = point.min(point.oneMinus());
  const weight = shore.mul(edge.x.min(edge.y).smoothstep(0, 0.025));
  const color = texture(art, point.add(drift.add(offset).mul(weight))).rgb;
  const reflection = color.r.smoothstep(0.19, 0.82).mul(sea).mul(ripple).mul(0.16);
  return color.add(vec3(1, 0.76, 0.42).mul(reflection));
}

export async function mountWave(frame, toggle, signal) {
  const adapter = await navigator.gpu?.requestAdapter({ featureLevel: 'compatibility' }).catch(() => null);
  signal.throwIfAborted();
  // Chromium 的軟體 WebGPU 可能只畫出白色，改用能執行同一組取樣的 WebGL2。
  const renderer = new WebGPURenderer({ forceWebGL: !adapter || adapter.info?.isFallbackAdapter });
  const canvas = renderer.domElement;
  canvas.setAttribute('aria-hidden', 'true');
  const scene = new Scene();
  const camera = new OrthographicCamera(-1, 1, 1, -1, 0.1, 4);
  camera.position.z = 1;
  const material = new MeshBasicNodeMaterial({ toneMapped: false, depthTest: false, depthWrite: false });
  const geometry = new PlaneGeometry(2, 2);
  scene.add(new Mesh(geometry, material));
  const time = uniform(0);
  const offset = uniform(new Vector2());
  const events = new AbortController();
  let art;
  let animation, lastFrame;
  let artAspect;
  const resize = new ResizeObserver(render);

  function dispose() {
    if (events.signal.aborted) return;
    events.abort();
    signal.removeEventListener('abort', dispose);
    resize.disconnect();
    cancelAnimationFrame(animation);
    if (canvas.isConnected) toggle.hidden = true;
    canvas.remove();
    geometry.dispose();
    material.dispose();
    art?.dispose();
    void renderer.dispose().catch(() => {});
  }

  function render() {
    const { clientWidth: width, clientHeight: height } = frame;
    if (!width || !height) return;
    const ratio = Math.min(devicePixelRatio, 1.25, 1920 / width, 1080 / height);
    if (canvas.width !== Math.floor(width * ratio) || canvas.height !== Math.floor(height * ratio)) {
      renderer.setDrawingBufferSize(width, height, ratio);
    }
    const aspect = width / height;
    const visibleX = Math.min(1, aspect / artAspect);
    const visibleY = Math.min(1, artAspect / aspect);
    const centerX = (0.21 * 2 - 1) * (1 - visibleX);
    camera.left = centerX - visibleX;
    camera.right = centerX + visibleX;
    camera.top = visibleY;
    camera.bottom = -visibleY;
    camera.updateProjectionMatrix();
    try { renderer.render(scene, camera); } catch { dispose(); }
  }

  function animate(now) {
    if (lastFrame !== undefined) time.value += Math.min((now - lastFrame) / 1000, 0.1);
    lastFrame = now;
    render();
    if (!events.signal.aborted) animation = requestAnimationFrame(animate);
  }

  function toggleMotion() {
    paused = !paused;
    toggle.textContent = paused ? '恢復背景' : '暫停背景';
    if (paused) {
      cancelAnimationFrame(animation);
    } else {
      lastFrame = undefined;
      animation = requestAnimationFrame(animate);
    }
  }

  function move(event) {
    if (paused || !event.isPrimary) return;
    const rect = frame.getBoundingClientRect();
    const x = MathUtils.clamp((event.clientX - rect.left) / rect.width, 0, 1);
    const y = MathUtils.clamp((event.clientY - rect.top) / rect.height, 0, 1);
    offset.value.set(
      (x - 0.5) * 0.014,
      (0.5 - y) * 0.01,
    );
  }

  function reset() {
    if (!paused) offset.value.set(0, 0);
  }

  try {
    await renderer.init();
    signal.throwIfAborted();
    const loader = new TextureLoader();
    art = await loader.loadAsync(frame.querySelector('img').src);
    artAspect = art.image.width / art.image.height;
    signal.throwIfAborted();
    art.colorSpace = SRGBColorSpace;
    material.colorNode = oceanColor(art, time, offset);
    renderer.onDeviceLost = dispose;
    render();
    if (events.signal.aborted) return;
    frame.append(canvas);
    signal.addEventListener('abort', dispose, { once: true });
    const options = { signal: events.signal, passive: true };
    window.addEventListener('pointermove', move, options);
    document.documentElement.addEventListener('pointerleave', reset, options);
    window.addEventListener('pointercancel', reset, options);
    window.addEventListener('pointerup', event => { if (event.pointerType !== 'mouse') reset(); }, options);
    toggle.addEventListener('click', toggleMotion, options);
    toggle.textContent = paused ? '恢復背景' : '暫停背景';
    toggle.hidden = false;
    resize.observe(frame);
    if (!paused) animation = requestAnimationFrame(animate);
  } catch {
    dispose();
  }
}
