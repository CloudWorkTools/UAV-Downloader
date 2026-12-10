import {
  MathUtils, Mesh, MeshBasicNodeMaterial, OrthographicCamera, PlaneGeometry,
  Scene, SRGBColorSpace, TextureLoader, Vector2, WebGPURenderer,
} from 'three/webgpu';
import { positionLocal, texture, uniform, uv, vec2, vec3 } from 'three/tsl';

let paused = false;

function animateOcean(material, art, time, offset) {
  const point = uv();
  const sea = point.y.oneMinus().smoothstep(0.64, 0.97);
  // 遮罩沿著左側捲浪收窄，遠山與地平線保留原本輪廓。
  const crest = point.sub(vec2(0.17, 0.65)).div(vec2(0.33, 0.48))
    .length().smoothstep(0.65, 1).oneMinus();
  // 水平面透視投影：越接近地平線，等距的浪峰在畫面上越密。
  const distance = point.y.mul(-1).add(0.43).max(0.045).reciprocal();
  const across = point.x.sub(0.5).mul(distance);
  const longWave = distance.mul(3.7).add(across.mul(4.2)).add(time.mul(1.8));
  const crossWave = distance.mul(6.1).sub(across.mul(2.2)).add(time.mul(2.45));
  const slope = longWave.cos().mul(0.68).add(crossWave.cos().mul(0.32));
  const height = longWave.sin().mul(0.7).add(crossWave.sin().mul(0.3));
  const curl = point.x.mul(17).add(point.y.mul(9)).sub(time.mul(1.25));
  const edge = point.min(point.oneMinus());
  const border = edge.x.min(edge.y).smoothstep(0, 0.045);
  const lift = height.mul(sea).mul(0.063).add(curl.sin().mul(crest).mul(0.034));
  const surge = slope.mul(sea).mul(0.023).add(curl.cos().mul(crest).mul(0.027));
  material.positionNode = positionLocal.add(vec3(surge, lift, 0).mul(border));

  const chop = crossWave.mul(3).add(longWave.sin()).add(time).sin();
  const drift = offset.mul(sea.max(crest)).add(vec2(chop, slope).mul(sea).mul(0.002));
  const color = texture(art, point.add(drift.mul(border))).rgb;
  const glint = slope.add(chop.mul(0.15)).smoothstep(0.35, 1.1).mul(sea);
  const reflected = vec3(0.22, 0.46, 0.56).mul(glint.mul(0.44));
  const sunlight = color.r.smoothstep(0.14, 0.72).mul(glint);
  material.colorNode = color.mul(height.mul(sea).mul(0.17).add(1))
    .add(reflected).add(vec3(0.75, 0.5, 0.26).mul(sunlight));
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
  const geometry = new PlaneGeometry(2, 2, 144, 96);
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
    animateOcean(material, art, time, offset);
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
