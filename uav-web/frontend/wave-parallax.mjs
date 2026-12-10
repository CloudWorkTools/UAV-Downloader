import {
  LinearFilter, MathUtils, Mesh, MeshBasicNodeMaterial, PerspectiveCamera, PlaneGeometry,
  Scene, SRGBColorSpace, TextureLoader, Vector2, WebGPURenderer,
} from 'three/webgpu';
import {
  cameraPosition, float, fwidth, mix, mx_noise_float, positionWorld,
  positionWorldDirection, texture, uniform, uv, varying, vec2, vec3,
} from 'three/tsl';
import { WAVE_COMPONENTS } from './wave-physics.mjs';

let paused = false;
const sun = vec3(-0.57, 0.16, -0.81).normalize();

function skyColor(sky, direction) {
  const coord = vec2(direction.x.mul(0.62).add(0.49), direction.y.mul(1.3).max(0.004));
  const disk = direction.dot(sun).smoothstep(0.99989, 0.99999);
  const horizon = vec3(0.41, 0.425, 0.445);
  return mix(horizon, texture(sky, coord).rgb, direction.y.smoothstep(-0.006, 0.036)).add(vec3(1, 0.73, 0.39).mul(disk));
}

function windWaves(atlas, parcel, seconds) {
  const frame = seconds.mul(64 / 6).mod(64);
  const pixel = parcel.fract().mul(128).add(1);
  function sample(index) {
    const tile = vec2(index.mod(8), index.div(8).floor());
    const coord = tile.mul(130).add(pixel).div(1040);
    return texture(atlas, vec2(coord.x, coord.y.oneMinus())).level(0).rgb;
  }
  return mix(sample(frame.floor()), sample(frame.floor().add(1).mod(64)), frame.fract()).sub(0.5).mul(6);
}

function animateOcean(material, sky, atlas, time, aspect) {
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
  const patch = parcel.div(11.2);
  const wind = windWaves(atlas, patch, time);
  const shortUV = vec2(patch.y.negate(), patch.x).mul(3.7).add(vec2(0.37, 0.16));
  const short = windWaves(atlas, shortUV, time.mul(Math.sqrt(3.7)));
  const footprint = fwidth(patch).length();
  const resolved = footprint.smoothstep(0.018, 0.1).oneMinus();
  const fine = footprint.smoothstep(0.005, 0.03).oneMinus();
  const slopes = wind.xy.mul(resolved.mul(0.115))
    .add(vec2(short.y, short.x.negate()).mul(fine.mul(0.055)));
  const normal = largeNormal.sub(vec3(slopes.x, 0, slopes.y)).normalize();
  const eye = cameraPosition.sub(positionWorld).normalize();
  const ray = eye.negate().reflect(normal);
  const fresnel = normal.dot(eye).clamp(0, 1).oneMinus().pow(5).mul(0.98).add(0.02);
  const scattering = varying(surface.y).smoothstep(-0.8, 1.35);
  const body = mix(vec3(0.003, 0.016, 0.034), vec3(0.012, 0.09, 0.113), scattering);
  const shine = ray.dot(sun).max(0).pow(250).mul(1.65);
  const color = mix(body, skyColor(sky, ray), fresnel)
    .add(vec3(1, 0.67, 0.34).mul(shine));
  // 白沫沿著被壓縮的水團生成，退浪後短暫留下碎沫；紋理跟著水團運動。
  const bubbles = mx_noise_float(parcel.mul(3.2)).mul(0.55)
    .add(mx_noise_float(parcel.mul(0.85)));
  const breaking = compression.add(wind.z.mul(resolved).mul(0.035)).smoothstep(0.135, 0.33);
  const residual = varying(wake).smoothstep(0.17, 0.38).mul(0.56);
  const foam = breaking.max(residual).mul(bubbles.add(wind.z.mul(0.28)).add(breaking.mul(0.48)).smoothstep(0.15, 0.77));
  const waterColor = mix(color, vec3(0.75, 0.82, 0.78), foam);
  material.colorNode = mix(waterColor, skyColor(sky, vec3(eye.x.negate(), 0, eye.z.negate())),
    varying(distance).smoothstep(55, 350));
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
  let sky, atlas;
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
    sky?.dispose();
    atlas?.dispose();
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
    sky = await loader.loadAsync('/wave-sky.webp');
    signal.throwIfAborted();
    atlas = await loader.loadAsync('/wave-spectrum.webp');
    signal.throwIfAborted();
    atlas.generateMipmaps = false;
    atlas.minFilter = LinearFilter;
    sky.colorSpace = SRGBColorSpace;
    scene.backgroundNode = skyColor(sky, positionWorldDirection);
    animateOcean(material, sky, atlas, time, aspect);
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
