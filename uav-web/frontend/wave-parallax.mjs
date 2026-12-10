import {
  MathUtils, Mesh, MeshBasicNodeMaterial, PerspectiveCamera, PlaneGeometry,
  Scene, SRGBColorSpace, TextureLoader, Vector2, WebGPURenderer,
} from 'three/webgpu';
import {
  cameraPosition, float, fwidth, mix, mx_noise_float, positionWorld,
  positionWorldDirection, texture, uniform, uv, varying, vec2, vec3,
} from 'three/tsl';
import { GRAVITY, WAVE_COMPONENTS } from './wave-physics.mjs';

let paused = false;
const sun = vec3(-0.57, 0.16, -0.81).normalize();

function skyColor(sky, direction) {
  const coord = vec2(direction.x.mul(0.62).add(0.49), direction.y.mul(1.3).max(0.004));
  const disk = direction.dot(sun).smoothstep(0.99989, 0.99999);
  return texture(sky, coord).rgb.add(vec3(1, 0.73, 0.39).mul(disk));
}

function animateOcean(material, sky, time, aspect) {
  // 用公尺計算波長，網格靠近鏡頭時加密，讓同一個波峰可以從遠處一路進入前景。
  const distance = uv().y.mul(6.55).exp().sub(1);
  const water = vec2(uv().x.sub(0.5).mul(distance.add(6)).mul(aspect.max(1)).mul(1.8),
    distance.negate().add(2));
  let surface = vec3(water.x, 0, water.y);
  let tangent = vec3(1, 0, 0);
  let bitangent = vec3(0, 0, 1);
  let wake = float(0);
  for (const { dirX, dirZ, k, omega, phase, amplitude, steepness } of WAVE_COMPONENTS) {
    const heading = vec2(dirX, dirZ);
    const angle = water.dot(heading).mul(k).sub(time.mul(omega)).add(phase);
    const lift = angle.sin().mul(amplitude);
    const surge = angle.cos().mul(amplitude * steepness);
    surface = surface.add(vec3(surge.mul(dirX), lift, surge.mul(dirZ)));
    const squeeze = lift.mul(-k * steepness);
    const slope = angle.cos().mul(amplitude * k);
    const derivative = vec3(squeeze.mul(dirX), slope, squeeze.mul(dirZ));
    tangent = tangent.add(derivative.mul(dirX));
    bitangent = bitangent.add(derivative.mul(dirZ));
    wake = wake.add(angle.add(omega * 0.85).sin().mul(amplitude * k * steepness));
  }
  material.positionNode = surface;
  const largeNormal = varying(bitangent.cross(tangent).normalize()).normalize();
  const compression = varying(float(1).sub(tangent.x.mul(bitangent.z).sub(tangent.z.mul(bitangent.x))));
  const parcel = varying(water);
  let ripples = vec2(0, 0);
  // 只在法線上疊加短波。超過一個像素可辨認的頻率後減弱，避免遠海閃爍。
  for (const [wavelength, heading, slope] of [[1.65, 0.85, 0.093], [0.81, 1.53, 0.072],
    [0.38, 0.26, 0.051], [0.18, 2.36, 0.034]]) {
    const k = 2 * Math.PI / wavelength;
    const dir = vec2(Math.cos(heading), Math.sin(heading));
    const bend = parcel.dot(vec2(0.47, -0.61)).mul(k * 0.21).add(time.mul(0.4)).sin();
    const phase = parcel.dot(dir).mul(k).add(bend).sub(time.mul(Math.sqrt(GRAVITY * k)));
    const resolved = fwidth(phase).smoothstep(0.65, 2.8).oneMinus();
    ripples = ripples.add(dir.mul(phase.cos().mul(slope).mul(resolved)));
  }
  const normal = largeNormal.sub(vec3(ripples.x, 0, ripples.y)).normalize();
  const eye = cameraPosition.sub(positionWorld).normalize();
  const ray = eye.negate().reflect(normal);
  const fresnel = normal.dot(eye).clamp(0, 1).oneMinus().pow(5).mul(0.98).add(0.02);
  const scattering = varying(surface.y).smoothstep(-0.8, 1.35);
  const body = mix(vec3(0.003, 0.028, 0.047), vec3(0.012, 0.17, 0.18), scattering);
  const shine = ray.dot(sun).max(0).pow(180).mul(2.1);
  const color = mix(body, skyColor(sky, ray), fresnel)
    .add(vec3(1, 0.67, 0.34).mul(shine));
  // 白沫沿著被壓縮的水團生成，退浪後短暫留下碎沫；紋理跟著水團運動。
  const bubbles = mx_noise_float(parcel.mul(3.2)).mul(0.55)
    .add(mx_noise_float(parcel.mul(0.85)));
  const breaking = compression.smoothstep(0.23, 0.44);
  const residual = varying(wake).smoothstep(0.28, 0.51).mul(0.46);
  const foam = breaking.max(residual).mul(bubbles.add(breaking).smoothstep(0.05, 0.84));
  const waterColor = mix(color, vec3(0.75, 0.82, 0.78), foam);
  material.colorNode = mix(waterColor, skyColor(sky, vec3(eye.x.negate(), 0, eye.z.negate())),
    varying(distance).smoothstep(95, 540).mul(0.92));
}

export async function mountWave(frame, toggle, signal) {
  const adapter = await navigator.gpu?.requestAdapter({ featureLevel: 'compatibility' }).catch(() => null);
  signal.throwIfAborted();
  // Chromium 的軟體 WebGPU 可能只畫出白色，改用能執行同一組取樣的 WebGL2。
  const renderer = new WebGPURenderer({ forceWebGL: !adapter || adapter.info?.isFallbackAdapter });
  const canvas = renderer.domElement;
  canvas.setAttribute('aria-hidden', 'true');
  const scene = new Scene();
  const camera = new PerspectiveCamera(57, 1, 0.15, 760);
  camera.position.set(0, 3.2, 0);
  camera.lookAt(0, 0, -14);
  const material = new MeshBasicNodeMaterial({ toneMapped: false });
  const geometry = new PlaneGeometry(2, 2, 208, 164);
  const ocean = new Mesh(geometry, material);
  ocean.frustumCulled = false;
  scene.add(ocean);
  const time = uniform(0);
  const aspect = uniform(1);
  const offset = new Vector2();
  const events = new AbortController();
  let art;
  let animation, lastFrame;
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
    aspect.value = camera.aspect = width / height;
    camera.position.x = offset.x;
    camera.lookAt(offset.x * 2, offset.y, -14);
    camera.updateProjectionMatrix();
    try { renderer.render(scene, camera); } catch { dispose(); }
  }

  function animate(now) {
    if (lastFrame !== undefined) time.value += (now - lastFrame) / 1000;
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
    offset.set(
      (x - 0.5) * 1.2,
      (0.5 - y) * 0.45,
    );
  }

  function reset() {
    if (!paused) offset.set(0, 0);
  }

  try {
    await renderer.init();
    signal.throwIfAborted();
    const loader = new TextureLoader();
    art = await loader.loadAsync('/wave-sky.webp');
    signal.throwIfAborted();
    art.colorSpace = SRGBColorSpace;
    scene.backgroundNode = skyColor(art, positionWorldDirection);
    animateOcean(material, art, time, aspect);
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
