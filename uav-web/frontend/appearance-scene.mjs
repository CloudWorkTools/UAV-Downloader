// appearance-scene：@clarity-js/gl 原生暴風雨背景。
// 幾何與粒子来自 ./storm-geometry.mjs，着色器與調色盤来自 ./wave-shaders.mjs，
// 波動物理来自 ./wave-physics.mjs。
// Uniform 用 clarity 的 { value } 慣例（繪製時讀取），共用同一組物件即共享；
// 色碼以 hex → 0..1 array 原樣進 shader（無 tone mapping、無色彩空間轉換），保留原 GLSL 視覺。

import {
  Camera, Geometry, Node, catmullRom, createRenderer, material, quat, sphere, vec3,
} from '@clarity-js/gl';
import {
  FUJI_FRAGMENT_SHADER, FUJI_VERTEX_SHADER, GREAT_WAVE_FRAGMENT_SHADER,
  GREAT_WAVE_VERTEX_SHADER, OCEAN_FRAGMENT_SHADER, OCEAN_VERTEX_SHADER,
  SEASON_PALETTES, SKY_FRAGMENT_SHADER, SKY_VERTEX_SHADER,
} from './wave-shaders.mjs';
import {
  WAVE_COMPONENTS, createBoatBuoyancy, evaluateGreatWave, oceanAmplitude,
  oceanHeightAt, updateBoatBuoyancy, windField,
} from './wave-physics.mjs';
import {
  buildClawGeometry, buildFujiGeometry, buildIcon, buildSwellGeometry,
  buildWaveGrid, createBoat, createBoatKit, createOceanGeometry, createRain,
  createSpray, respawnParticle, sampleLittleWave, updateRain, updateSpray,
  updateWaveSurface,
} from './storm-geometry.mjs';
import {createStormFluid} from './storm-fluid.mjs';
import {createStormCourier} from './storm-courier.mjs';

const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
const clamp01 = v => clamp(v, 0, 1);
const smoothstep = (a, b, x) => {
  const t = clamp01((x - a) / (b - a));
  return t * t * (3 - 2 * t);
};
const hash01 = n => {
  const s = Math.sin(n * 127.1 + 311.7) * 43758.5453;
  return s - Math.floor(s);
};
// hex → 0..1 array：與舊版 setStyle(hex, LinearSRGBColorSpace) 一致（不改色域）。
const rgb = hex => [
  parseInt(hex.slice(1, 3), 16) / 255,
  parseInt(hex.slice(3, 5), 16) / 255,
  parseInt(hex.slice(5, 7), 16) / 255,
];

const MOON_COLOR = rgb('#d9e2ec');
const UP_AXIS = [0, 1, 0];

export async function createScene(onLost) {
  const host = document.createElement('div');
  host.id = 'uav-scene';
  host.setAttribute('aria-hidden', 'true');

  const desktop = innerWidth >= 820 && !matchMedia('(pointer: coarse)').matches;
  const waveUSeg = desktop ? 120 : 64;
  const waveVSeg = desktop ? 48 : 28;
  const pixelRatio = Math.min(devicePixelRatio || 1, desktop ? 2 : 1.5);

  // 空 canvas 沒有尺寸：先正確 resize（裝置像素 + CSS 像素），再交給 renderer。
  const canvas = document.createElement('canvas');
  host.append(canvas);
  const sizeCanvas = () => {
    const w = innerWidth, h = innerHeight;
    canvas.width = Math.max(1, Math.round(w * pixelRatio));
    canvas.height = Math.max(1, Math.round(h * pixelRatio));
    canvas.style.width = w + 'px';
    canvas.style.height = h + 'px';
    return [canvas.width, canvas.height];
  };
  sizeCanvas();
  const renderer = createRenderer(canvas, { antialias: true });

  // 初始化失敗（含建場景）時釋放 fluid 與 GPU context，避免洩漏。
  let wake;
  try {
    wake = createStormFluid(renderer, desktop);
    return buildStormScene({
      canvas, host, desktop, onLost, renderer, wake, sizeCanvas, waveUSeg, waveVSeg,
    });
  } catch (err) {
    try {
      wake?.dispose();
    } finally {
      renderer.dispose();
    }
    throw err;
  }
}

function buildStormScene({
  canvas, host, desktop, onLost, renderer, wake, sizeCanvas, waveUSeg, waveVSeg,
}) {
  const scene = new Node();
  const camera = new Camera().perspective(40, innerWidth / innerHeight, 0.1, 300);

  // 共用 uniforms：海面／巨浪／富士／天空球／飛沫讀寫同一組 { value } 物件。
  const uTime = { value: 0 };
  const uSunDir = { value: vec3.normalize([0, 0, 0], [0.27, 0.39, -1]) };
  const uSunColor = { value: rgb('#f2e7cf') };
  const uSkyHorizon = { value: rgb('#b6ab92') };
  const uFogColor = { value: rgb('#a89c83') };
  const uFogDensity = { value: 0.55 };
  const uDayFactor = { value: 1 };
  const uDeepColor = { value: rgb('#0a234a') };
  const uMidColor = { value: rgb('#163d70') };
  const uShallowColor = { value: rgb('#5c8eab') };
  const uSssColor = { value: rgb('#2c8a8c') };
  const uFoamColor = { value: rgb('#ece5d5') };

  // vec4／vec3 陣列以 flat Float32Array 送出；成對向量（風向）用 array。
  const waveData = new Float32Array(WAVE_COMPONENTS.length * 4);
  const waveMotionData = new Float32Array(WAVE_COMPONENTS.length * 3);
  WAVE_COMPONENTS.forEach((w, i) => {
    waveData.set([w.dirX, w.dirZ, w.k, w.amplitude], i * 4);
    waveMotionData.set([w.omega, w.phase, w.steepness], i * 3);
  });
  const uWindDir = { value: [0.88, -0.47] };
  const uWaveAmp = { value: 0.48 };

  const oceanMaterial = material({
    vertex: OCEAN_VERTEX_SHADER,
    fragment: OCEAN_FRAGMENT_SHADER,
    defines: wake ? { STORM_FLUID: 1 } : {},
    uniforms: {
      uTime, uWindDir, uWaves: { value: waveData }, uWaveMotion: { value: waveMotionData },
      uWaveAmp, uSunDir, uSunColor, uDeepColor, uMidColor, uShallowColor, uSssColor,
      uFoamColor, uSkyHorizon, uFogColor, uFogDensity, uDayFactor,
      ...wake?.uniforms,
    },
  });
  const waveMaterial = material({
    vertex: GREAT_WAVE_VERTEX_SHADER,
    fragment: GREAT_WAVE_FRAGMENT_SHADER,
    uniforms: {
      uTime, uSunDir, uSunColor, uDeepColor, uMidColor, uShallowColor,
      uSssColor, uFoamColor, uSkyHorizon, uDayFactor,
    },
    cull: 'none',
  });
  const skyUniforms = {
    uTime,
    uDayFactor,
    uSkyTop: { value: rgb('#cfc5ae') },
    uSkyHorizon,
    uHorizonBand: { value: rgb('#484647') },
    uMoonPos: { value: vec3.normalize([0, 0, 0], [-0.3, 0.6, -0.7]) },
    uMoonAlpha: { value: 0 },
    uSunColor,
    uMoonColor: { value: MOON_COLOR },
  };
  const skyMaterial = material({
    vertex: SKY_VERTEX_SHADER,
    fragment: SKY_FRAGMENT_SHADER,
    uniforms: skyUniforms,
    cull: 'none',
    depthWrite: false,
  });
  const fujiUniforms = {
    uBodyColor: { value: rgb('#25476f') },
    uSnowColor: { value: rgb('#efe9da') },
    uSnowLine: { value: 0.45 },
    uHeight: { value: 9.5 },
    uSunDir,
    uSunColor,
    uSkyColor: uSkyHorizon,
    uFogColor,
    uFogDensity,
    uDayFactor,
  };
  const fujiMaterial = material({
    vertex: FUJI_VERTEX_SHADER,
    fragment: FUJI_FRAGMENT_SHADER,
    uniforms: fujiUniforms,
  });

  // 和紙天空球（不寫深度、order -100 永遠先畫，被場景物件遮擋）。
  // SKY_VERTEX_SHADER 宣告 position/normal/uv；球心在原點，normal 即單位化 position。
  const skyPositions = sphere(180, 4);
  const skyVertexCount = skyPositions.length / 3;
  const skyNormals = new Float32Array(skyPositions.length);
  const skyUvs = new Float32Array(skyVertexCount * 2);
  for (let i = 0; i < skyVertexCount; i++) {
    const x = skyPositions[i * 3], y = skyPositions[i * 3 + 1], z = skyPositions[i * 3 + 2];
    const inv = 1 / Math.hypot(x, y, z);
    skyNormals[i * 3] = x * inv;
    skyNormals[i * 3 + 1] = y * inv;
    skyNormals[i * 3 + 2] = z * inv;
    skyUvs[i * 2] = 0.5 + Math.atan2(z, x) / (2 * Math.PI);
    skyUvs[i * 2 + 1] = 0.5 - Math.asin(y * inv) / Math.PI;
  }
  const sky = new Node(new Geometry({
    attributes: {
      position: { data: new Float32Array(skyPositions), size: 3 },
      normal: { data: skyNormals, size: 3 },
      uv: { data: skyUvs, size: 2 },
    },
  }), skyMaterial);
  sky.order = -100;
  scene.add(sky);

  // 富士山：凹弧剖面 Lathe，右後方遠景。
  const fuji = new Node(buildFujiGeometry(), fujiMaterial);
  fuji.position = [13, -0.65, -69];
  fuji.scale = [0.52, 0.47, 0.52];
  scene.add(fuji);

  // Gerstner 海面（createOceanGeometry 已水平，不再 rotateX）。
  const ocean = new Node(
    createOceanGeometry(140, 120, desktop ? 160 : 84, desktop ? 140 : 72),
    oceanMaterial,
  );
  ocean.position = [0, 0, -18];
  scene.add(ocean);

  // 主巨浪曲面：逐幀 evaluateGreatWave 取樣。
  const waveGeo = buildWaveGrid(waveUSeg, waveVSeg);
  const greatWave = new Node(waveGeo, waveMaterial);
  scene.add(greatWave);

  // 鷹爪浪冠：共用細長彎管幾何，分佈於浪唇，向右下／右前扇開。
  const clawGeo = buildClawGeometry();
  const clawCount = desktop ? 72 : 42;
  const claws = [];
  for (let i = 0; i < clawCount; i++) {
    const mesh = new Node(clawGeo, waveMaterial);
    const clawQuat = quat.create();
    mesh.quaternion = clawQuat;
    scene.add(mesh);
    claws.push({
      mesh,
      quat: clawQuat,
      u: 0.26 + hash01(i * 4.27 + 8.7) * 0.73,
      v: 0.68 + hash01(i * 5.71 + 2.4) * 0.32,
      jitter: (hash01(i * 5.13) - 0.5) * 2,
      spin: (hash01(i * 9.7) - 0.5) * 1.35,
      phase: hash01(i * 3.3) * Math.PI * 2,
      scale: 0.44 + hash01(i * 7.9) * 0.76,
    });
  }

  // 近景左側三角浪（前景浪捲）。
  const littleGeo = buildWaveGrid(44, 20);
  const littleWave = new Node(littleGeo, waveMaterial);
  scene.add(littleWave);

  // 右側湧浪：兩道長弧自右上中段切向左下（近景），兩端沒入海面下。
  const swellA = catmullRom([[20, 0, -3], [12.7, 0, 1.7], [7.1, 0, 6.5], [-1.0, 0, 9.3]]);
  const swellB = catmullRom([[18.0, 0, 1], [12.8, 0, 7.8], [6.7, 0, 12], [-0.8, 0, 14.5]]);
  const swellCurve = curve => s => {
    const p = curve.at(s);
    return { x: p[0], z: p[2] };
  };
  const swellAMesh = new Node(buildSwellGeometry(swellCurve(swellA), 2.65, 64, 16), waveMaterial);
  const swellBMesh = new Node(buildSwellGeometry(swellCurve(swellB), 1.77, 64, 16), waveMaterial);
  scene.add(swellAMesh, swellBMesh);

  // 三艘押送船：浮力狀態由 wave-physics 驅動。
  const kit = createBoatKit();
  const boats = [
    { x: -5.25, z: 9.35, heading: 0.46, length: 4.9, width: 1.0 },
    { x: 1.4, z: 11.0, heading: 0.13, length: 6.0, width: 1.0 },
    { x: 5.6, z: -3.7, heading: -0.31, length: 6.4, width: 1.05 },
  ].map(spec => {
    const group = createBoat(kit, spec.length, spec.width);
    scene.add(group);
    return {
      group,
      buoy: createBoatBuoyancy(spec.x, spec.z, spec.heading, spec.length, spec.width),
    };
  });

  // 飛沫粒子：錯開生命相位，首幀即有完整飛沫場。
  const spray = createSpray(desktop ? 1600 : 600, uFoamColor, uDayFactor);
  scene.add(spray.points);
  const initialWind = windField(0, 2, 0);
  for (const p of spray.particles) {
    respawnParticle(p, 0, initialWind);
    p.life = Math.random() * p.ttl;
  }
  for (let i = 0; i < 24; i++) updateSpray(spray, 1 / 30, 0, initialWind);

  // 雨絲和飛沫共用同一風場。
  const rain = createRain(desktop ? 260 : 110);
  scene.add(rain.lines);

  /* ---------------- 逐幀更新 ---------------- */

  let running = false;
  let rafId = 0;
  let last = 0;
  let time = 0;
  let windBoost = 1;
  let windTarget = 1;

  const clawDir = [0, 0, 0];
  const clawAxis = [0, 0, 0];
  const clawAlign = quat.create();
  const clawSpin = quat.create();

  function updateClaws(wind) {
    for (const claw of claws) {
      const u = clamp01(claw.u + claw.jitter * 0.02);
      const v = clamp(claw.v + claw.jitter * 0.015, 0.8, 1);
      const lip = evaluateGreatWave(u, v, time, wind);
      clawDir[0] = 0.28 + 0.64 * smoothstep(0.42, 0.82, u) + claw.jitter * 0.26;
      clawDir[1] = 0.55 - 1.32 * smoothstep(0.48, 0.96, u);
      clawDir[2] = 0.25 + 0.19 * claw.jitter;
      vec3.normalize(clawDir);
      // 把 +y 轉向 clawDir 的短向量四元數：軸 = up × dir，角 = acos(up · dir)；再疊加繞 up 的 spin。
      vec3.cross(clawAxis, UP_AXIS, clawDir);
      vec3.normalize(clawAxis);
      quat.fromAxisAngle(clawAlign, clawAxis, Math.acos(clamp(vec3.dot(UP_AXIS, clawDir), -1, 1)));
      quat.fromAxisAngle(clawSpin, UP_AXIS, claw.spin);
      quat.multiply(claw.quat, clawAlign, clawSpin);
      claw.mesh.position[0] = lip.x;
      claw.mesh.position[1] = lip.y - 0.11;
      claw.mesh.position[2] = lip.z + 0.12;
      // 隨浪脈動與風勢呼吸。
      const s = claw.scale * (0.86 + 0.13 * Math.sin(time * 1.9 + claw.phase) + 0.12 * wind.gust);
      claw.mesh.scale[0] = s;
      claw.mesh.scale[1] = s;
      claw.mesh.scale[2] = s;
    }
  }

  function update(dt) {
    windBoost += (windTarget - windBoost) * Math.min(1, dt * 1.6);
    const wind = windField(0, 2, time, windBoost);
    uTime.value = time;
    uWaveAmp.value = oceanAmplitude(wind);
    const windLen = Math.hypot(wind.vx, wind.vz) || 1;
    uWindDir.value[0] = wind.vx / windLen;
    uWindDir.value[1] = wind.vz / windLen;
    updateWaveSurface(waveGeo, waveUSeg, waveVSeg, evaluateGreatWave, time, wind);
    updateWaveSurface(littleGeo, 44, 20, sampleLittleWave, time, wind);
    updateClaws(wind);
    for (const boat of boats) {
      updateBoatBuoyancy(boat.buoy, time, wind, dt);
      boat.group.position[0] = boat.buoy.x;
      boat.group.position[1] = boat.buoy.y + 0.11;
      boat.group.position[2] = boat.buoy.z;
      boat.group.rotation[0] = -boat.buoy.roll;
      boat.group.rotation[1] = -boat.buoy.heading;
      boat.group.rotation[2] = boat.buoy.pitch;
    }
    wake?.step(dt, boats);
    updateSpray(spray, dt, time, wind);
    updateRain(rain, dt, wind);
    swellAMesh.position[1] = Math.sin(time * 0.95) * 0.37;
    swellBMesh.position[1] = Math.sin(time * 1.1 + 1.2) * 0.41;
  }

  let rendererDisposed = false;
  function disposeRenderer() {
    if (rendererDisposed) return;
    rendererDisposed = true;
    wake?.dispose();
    renderer.dispose();
  }

  const courier = createStormCourier();

  function draw() {
    if (rendererDisposed) return;
    renderer.clear(0, 0, 0, 1);
    renderer.render(scene, camera);
  }

  function frame(now) {
    rafId = requestAnimationFrame(frame);
    const dt = clamp((now - last) / 1000, 0, 0.05);
    last = now;
    time += dt;
    update(dt);
    courier.update(dt);
    draw();
  }

  /* ---------------- 對外介面 ---------------- */

  function resize() {
    const [width, height] = sizeCanvas();
    renderer.setSize(width, height);
    const aspect = innerWidth / innerHeight;
    const portrait = aspect < 0.85;
    camera
      .perspective(portrait ? 59 : 40, aspect, 0.1, 300)
      .place(
        portrait ? [0.65, 2.45, 23] : [0, 2.45, 22],
        portrait ? [0.8, 4.85, -12] : [-0.5, 5.75, -12],
      );
    courier.resize();
    if (!running) draw();
  }

  function mount() {
    document.body.prepend(host);
    courier.mount();
    resize();
  }

  function start() {
    if (running) return;
    running = true;
    last = performance.now();
    rafId = requestAnimationFrame(frame);
  }

  function stop() {
    running = false;
    cancelAnimationFrame(rafId);
  }

  function setSeason(name) {
    const palette = SEASON_PALETTES[name] || SEASON_PALETTES.summer;
    skyUniforms.uSkyTop.value = rgb(palette.skyTop);
    uSkyHorizon.value = rgb(palette.skyHorizon);
    skyUniforms.uHorizonBand.value = rgb(palette.horizonBand);
    uFogColor.value = rgb(palette.fogColor);
    uDeepColor.value = rgb(palette.deepWater);
    uMidColor.value = rgb(palette.midWater);
    uShallowColor.value = rgb(palette.shallowWater);
    uSssColor.value = rgb(palette.sssColor);
    uFoamColor.value = rgb(palette.foamColor);
    uSunColor.value = rgb(palette.sunColor);
    fujiUniforms.uBodyColor.value = rgb(palette.fujiBody);
    fujiUniforms.uSnowColor.value = rgb(palette.fujiSnow);
    fujiUniforms.uSnowLine.value = palette.snowLine;
    if (!running) draw();
  }

  // 月色隨時間移動，主光固定穿過畫面右上方的雲隙。
  function bodyDir(body) {
    const elev = clamp01((0.43 - body.y) / 0.31);
    return vec3.normalize([0, 0, 0], [(body.x - 0.5) * 1.5, 0.18 + elev * 0.95, -0.85]);
  }

  function setDaylight(next) {
    const { sun, moon } = next;
    skyUniforms.uMoonPos.value = bodyDir(moon);
    skyUniforms.uMoonAlpha.value = moon.alpha;
    uDayFactor.value = 0.7 + sun.alpha * 0.3;
    if (!running) draw();
  }

  function setDownloading(active) {
    windTarget = active ? 1.45 : 1;
    rain.lines.material.uniforms.uOpacity.value = active ? 0.34 : 0.24;
    courier.setActive(active);
  }

  const onContextLost = event => {
    event.preventDefault();
    canvas.removeEventListener('webglcontextlost', onContextLost);
    disposeRenderer();
    if (onLost) onLost();
  };

  function destroy() {
    stop();
    window.removeEventListener('resize', resize);
    canvas.removeEventListener('webglcontextlost', onContextLost);
    // 逐一收集 scene.children 下的唯一 Geometry 再釋放（共用幾何只釋放一次）。
    const geometries = new Set();
    const collect = node => {
      if (node.geometry) geometries.add(node.geometry);
      for (const child of node.children) collect(child);
    };
    for (const node of scene.children) collect(node);
    for (const geometry of geometries) geometry.dispose();
    disposeRenderer();
    courier.destroy();
    host.remove();
  }

  // 預填一格靜態畫面：減少動畫／暫停狀態下仍有完整視覺。
  for (const boat of boats) boat.buoy.y = oceanHeightAt(boat.buoy.x, boat.buoy.z, 0, initialWind);
  update(0.016);
  resize();

  // 首格 update/resize 與 buildIcon 全部成功後才掛監聽，初始化失敗不留視窗監聽。
  const icon = buildIcon();
  window.addEventListener('resize', resize);
  canvas.addEventListener('webglcontextlost', onContextLost);

  return {
    icon,
    carrier: '/elf-courier.webp',
    mount,
    start,
    stop,
    setSeason,
    setDaylight,
    setDownloading,
    deliver: courier.deliver,
    stopDelivery: courier.stopDelivery,
    destroy,
  };
}