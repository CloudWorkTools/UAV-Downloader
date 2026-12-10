import {
  AmbientLight, DirectionalLight, LinearFilter, Mesh, MeshBasicNodeMaterial,
  PerspectiveCamera, PlaneGeometry, Scene, SRGBColorSpace, TextureLoader, Vector2, WebGPURenderer,
} from 'three/webgpu';
import {
  cameraPosition, float, Fn, fwidth, Loop, mix, mx_noise_float, positionWorld,
  positionWorldDirection, texture, uniform, uv, varying, vec2, vec3,
} from 'three/tsl';
import { createBoatControls } from './boat-controls.mjs';
import { createSamuraiBoat } from './samurai-boat.mjs';
import { createWaterInteractions, OCEAN_WIND } from './water-interactions.mjs';
import { oceanAmplitude, WAVE_COMPONENTS } from './wave-physics.mjs';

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

function oceanNodes(water, time) {
  let surface = vec3(water.x, 0, water.y);
  let tangent = vec3(1, 0, 0);
  let bitangent = vec3(0, 0, 1);
  let wake = float(0);
  for (const { dirX, dirZ, k, omega, phase, amplitude: base, steepness } of WAVE_COMPONENTS) {
    const amplitude = base * oceanAmplitude(OCEAN_WIND);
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
  return { surface, tangent, bitangent, wake };
}

function oceanHeightNode(time, ripples) {
  return Fn(([point]) => {
    // 反推未水平位移的水團座標，再算船板正下方的當前水高。
    const parcel = point.toVar();
    Loop(5, () => {
      const { surface } = oceanNodes(parcel, time);
      parcel.addAssign(point.sub(surface.xz));
    });
    return oceanNodes(parcel, time).surface.y.add(ripples(point).x);
  });
}

function animateOcean(material, sky, atlas, time, aspect, interactions, { contactShader, visibleWater }) {
  // 用公尺計算波長，網格靠近鏡頭時加密，讓同一個波峰可以從遠處一路進入前景。
  const distance = uv().y.mul(6.55).exp().sub(1);
  const water = vec2(uv().x.sub(0.5).mul(distance.add(6)).mul(aspect.max(1)).mul(1.8),
    distance.negate().add(2));
  const { surface, tangent, bitangent, wake } = oceanNodes(water, time);
  const ripple = interactions.rippleShader(surface.xz);
  material.positionNode = surface.add(vec3(0, ripple.x, 0));
  material.maskNode = visibleWater(positionWorld);
  const surfaceRipple = interactions.rippleShader(positionWorld.xz);
  const wakeMarks = interactions.wakeShader(positionWorld.xz);
  const contact = contactShader(positionWorld);
  const surfaceSlope = surfaceRipple.yz.add(wakeMarks.xy).add(contact.xy);
  const largeNormal = varying(bitangent.cross(tangent).normalize())
    .sub(vec3(surfaceSlope.x, 0, surfaceSlope.y)).normalize();
  const compression = varying(float(1).sub(tangent.x.mul(bitangent.z).sub(tangent.z.mul(bitangent.x))));
  const parcel = varying(water);
  const patch = parcel.div(11.2).add(vec2(mx_noise_float(parcel.mul(0.13)),
    mx_noise_float(parcel.mul(0.11).add(vec2(7, 17)))).mul(0.07));
  const wind = windWaves(atlas, patch, time);
  const shortUV = vec2(patch.y.negate(), patch.x).mul(3.7).add(vec2(0.37, 0.16));
  const short = windWaves(atlas, shortUV, time.mul(Math.sqrt(3.7)));
  const footprint = fwidth(patch).length();
  const resolved = footprint.smoothstep(0.018, 0.1).oneMinus();
  const fine = footprint.smoothstep(0.005, 0.03).oneMinus();
  const slopes = wind.xy.mul(resolved.mul(0.086))
    .add(vec2(short.y, short.x.negate()).mul(fine.mul(0.034)));
  const normal = largeNormal.sub(vec3(slopes.x, 0, slopes.y)).normalize();
  const eye = cameraPosition.sub(positionWorld).normalize();
  const ray = eye.negate().reflect(normal);
  const fresnel = normal.dot(eye).clamp(0, 1).oneMinus().pow(5).mul(0.98).add(0.02);
  const scattering = positionWorld.y.smoothstep(-0.8, 1.35);
  const body = mix(vec3(0.003, 0.016, 0.034), vec3(0.012, 0.09, 0.113), scattering);
  // 一個像素涵蓋多個微小斜面，遠方的倒影和日光必須一起變寬，避免鏡面細線。
  const roughness = footprint.smoothstep(0.002, 0.04);
  const skyUV = vec2(ray.x.mul(0.62).add(0.49), ray.y.max(0.025).mul(1.3));
  const reflection = texture(sky, skyUV).level(roughness.mul(2).add(4.5)).rgb;
  const shine = ray.dot(sun).max(0).pow(mix(90, 32, roughness))
    .mul(mix(0.88, 0.27, roughness));
  const color = mix(body, reflection, fresnel)
    .add(vec3(1, 0.67, 0.34).mul(shine))
    .mul(surfaceRipple.x.mul(2.1).add(1).clamp(0.76, 1.24));
  // 白沫沿著被壓縮的水團生成，退浪後短暫留下碎沫；紋理跟著水團運動。
  const foamScale = parcel.mul(vec2(1.9, 3.2));
  const cells = mx_noise_float(foamScale.add(wind.xy.mul(0.09)));
  const lace = cells.abs().smoothstep(0.035, 0.22).oneMinus();
  const breaking = compression.add(wind.z.mul(resolved).mul(0.016)).smoothstep(0.15, 0.35);
  const residual = varying(wake).smoothstep(0.16, 0.38).mul(0.42);
  const flecks = mx_noise_float(parcel.mul(0.72)).smoothstep(-0.3, 0.45);
  const filaments = lace.mul(0.68).add(0.12).mul(flecks);
  const froth = breaking.mul(breaking).mul(0.38).add(breaking.max(residual).mul(filaments));
  const foam = mix(breaking.mul(0.18), froth, resolved).mul(varying(distance).smoothstep(30, 115).oneMinus());
  const localFoam = wakeMarks.z.max(contact.z).clamp(0, 0.82);
  const waterColor = mix(color, vec3(0.73, 0.79, 0.78), foam.max(localFoam));
  material.colorNode = mix(waterColor, skyColor(sky, vec3(eye.x.negate(), 0, eye.z.negate())),
    varying(distance).smoothstep(55, 350));
}

export async function mountWave(frame, toggle, signal) {
  const adapter = await navigator.gpu?.requestAdapter({ featureLevel: 'compatibility' }).catch(() => null);
  signal.throwIfAborted();
  // Chromium 的軟體 WebGPU 可能只畫出白色，改用能執行同一組取樣的 WebGL2。
  return drawWave(frame, toggle, signal, !adapter || adapter.info?.isFallbackAdapter);
}

async function drawWave(frame, toggle, signal, forceWebGL) {
  const renderer = new WebGPURenderer({ forceWebGL });
  const canvas = renderer.domElement;
  canvas.tabIndex = 0;
  canvas.setAttribute('role', 'group');
  canvas.setAttribute('aria-label', '小舟與海面');
  canvas.setAttribute('aria-describedby', 'instructions');
  const scene = new Scene();
  const camera = new PerspectiveCamera(57, 1, 0.15, 760);
  camera.position.set(0, 3.2, 0);
  camera.lookAt(0, 0, -14);
  const material = new MeshBasicNodeMaterial({ toneMapped: false });
  const geometry = new PlaneGeometry(2, 2, 244, 260);
  const ocean = new Mesh(geometry, material);
  ocean.frustumCulled = false;
  scene.add(ocean);
  const time = uniform(0);
  const aspect = uniform(1);
  const interactions = createWaterInteractions(time);
  const boatModel = createSamuraiBoat(oceanHeightNode(time, interactions.rippleShader), interactions.heightAt, time);
  const sunlight = new DirectionalLight('#ffe1bd', 2.4);
  sunlight.position.set(-4, 6, 3);
  scene.add(boatModel.boat, sunlight, new AmbientLight('#c3d8ef', 1.35));
  const offset = new Vector2();
  const events = new AbortController();
  const controls = createBoatControls(canvas, camera, boatModel, interactions, offset, events.signal);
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
    boatModel.dispose();
    sky?.dispose();
    atlas?.dispose();
    void renderer.dispose().catch(() => {});
  }

  function recover() {
    if (events.signal.aborted) return;
    dispose();
    if (!signal.aborted && !forceWebGL) void drawWave(frame, toggle, signal, true).catch(() => {});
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
    controls.resize();
    boatModel.syncContact();
    try { renderer.render(scene, camera); } catch { recover(); }
  }

  function animate(now) {
    const dt = lastFrame === undefined ? 0 : Math.min(0.05, (now - lastFrame) / 1000);
    time.value += dt;
    controls.update(time.value, dt);
    lastFrame = now;
    render();
    if (!events.signal.aborted) animation = requestAnimationFrame(animate);
  }

  function toggleMotion() {
    paused = !paused;
    controls.pause(paused);
    toggle.textContent = paused ? '恢復背景' : '暫停背景';
    if (paused) {
      cancelAnimationFrame(animation);
    } else {
      lastFrame = undefined;
      animation = requestAnimationFrame(animate);
    }
  }

  try {
    await renderer.init();
    signal.throwIfAborted();
    const loader = new TextureLoader();
    sky = await loader.loadAsync('./wave-sky.webp');
    signal.throwIfAborted();
    atlas = await loader.loadAsync('./wave-spectrum.webp');
    signal.throwIfAborted();
    atlas.generateMipmaps = false;
    atlas.minFilter = LinearFilter;
    sky.colorSpace = SRGBColorSpace;
    scene.backgroundNode = skyColor(sky, positionWorldDirection);
    animateOcean(material, sky, atlas, time, aspect, interactions, boatModel);
    renderer.onDeviceLost = recover;
    controls.pause(paused);
    render();
    if (events.signal.aborted) return;
    frame.append(canvas);
    signal.addEventListener('abort', dispose, { once: true });
    const options = { signal: events.signal, passive: true };
    toggle.addEventListener('click', toggleMotion, options);
    toggle.textContent = paused ? '恢復背景' : '暫停背景';
    toggle.hidden = false;
    resize.observe(frame);
    if (!paused) animation = requestAnimationFrame(animate);
  } catch {
    recover();
  }
}
