// 波動物理：純 ES Module，零 DOM / Three.js 依賴。
// 供給前端場景做 Gerstner 海面、《神奈川沖浪裏》巨浪與小船浮力模擬。

export const GRAVITY = 9.81;

// 6 組多方向 Gerstner Trochoidal 波：主浪群從左向右上方推進（+x，-z），
// 另帶兩組交叉湧浪與一組短碎浪。k 與 omega 依深水色散relation预先算好。
const RAW_COMPONENTS = [
  { dirX: 0.94, dirZ: -0.34, wavelength: 34.0, steepness: 0.90, amplitude: 0.62, phase: 0.0 },
  { dirX: 0.88, dirZ: -0.47, wavelength: 21.0, steepness: 0.85, amplitude: 0.45, phase: 1.7 },
  { dirX: 0.97, dirZ: -0.24, wavelength: 13.0, steepness: 0.80, amplitude: 0.28, phase: 3.1 },
  { dirX: 0.62, dirZ: -0.78, wavelength: 27.0, steepness: 0.75, amplitude: 0.38, phase: 4.4 },
  { dirX: 0.71, dirZ: 0.70, wavelength: 17.0, steepness: 0.70, amplitude: 0.24, phase: 0.9 },
  { dirX: 0.90, dirZ: -0.43, wavelength: 8.5, steepness: 0.65, amplitude: 0.14, phase: 2.3 },
];

export const WAVE_COMPONENTS = RAW_COMPONENTS.map((c) => {
  const len = Math.hypot(c.dirX, c.dirZ) || 1;
  const dirX = c.dirX / len;
  const dirZ = c.dirZ / len;
  const k = (2 * Math.PI) / c.wavelength;
  return { ...c, dirX, dirZ, k, omega: Math.sqrt(GRAVITY * k) };
});

function clamp(v, lo, hi) {
  return v < lo ? lo : v > hi ? hi : v;
}

function clamp01(v) {
  return clamp(v, 0, 1);
}

function smoothstep(edge0, edge1, x) {
  const t = clamp01((x - edge0) / (edge1 - edge0));
  return t * t * (3 - 2 * t);
}

// 主風向：由左向右上方吹拂（+x，-z）。
const WIND_DIR_X = 0.88;
const WIND_DIR_Z = -0.47;

// 三組多頻陣風疊加空間相移，回傳有限風場。
export function windField(x, z, time, boost = 1) {
  const t = time;
  const g1 = Math.sin(x * 0.08 + z * 0.05 + t * 0.9);
  const g2 = Math.sin(x * 0.21 - z * 0.17 + t * 1.7 + 2.1);
  const g3 = Math.cos(x * 0.37 + z * 0.29 + t * 2.6 + 4.0);
  const gust = clamp(0.55 + 0.42 * (g1 + 0.6 * g2 + 0.4 * g3), 0, 1.5);
  const swirl = 0.16 * (g2 - g3);
  const ca = Math.cos(swirl);
  const sa = Math.sin(swirl);
  const dx = WIND_DIR_X * ca - WIND_DIR_Z * sa;
  const dz = WIND_DIR_X * sa + WIND_DIR_Z * ca;
  const speed = Math.max(0, boost) * (5.0 + 2.4 * gust);
  return { vx: dx * speed, vz: dz * speed, speed, gust };
}

export function oceanAmplitude(wind) {
  return clamp(0.48 + 0.085 * (wind.speed ?? 1) + 0.11 * (wind.gust ?? 0), 0.48, 1.45);
}

// 6 組 Gerstner 波：三維位移 + 解析切線/副法線外積法線 + 泡沫強度。
export function sampleOcean(x, z, time, windState = { speed: 1, gust: 0.3 }) {
  const windScale = oceanAmplitude(windState);
  let dx = 0;
  let dy = 0;
  let dz = 0;
  let tx = 0; // ∂P/∂x 的增量（基準切線為 (1,0,0)）
  let ty = 0;
  let tz = 0;
  let bx = 0; // ∂P/∂z 的增量（基準副法線為 (0,0,1)）
  let by = 0;
  let bz = 0;
  let qaK2 = 0;

  for (const c of WAVE_COMPONENTS) {
    const { k, omega } = c;
    const amp = c.amplitude * windScale;
    const qa = c.steepness * amp;
    const th = k * (c.dirX * x + c.dirZ * z) - omega * time + c.phase;
    const cosT = Math.cos(th);
    const sinT = Math.sin(th);
    const wx = c.dirX;
    const wz = c.dirZ;

    dx += qa * wx * cosT;
    dy += amp * sinT;
    dz += qa * wz * cosT;

    // 切線 T = ∂P/∂x
    tx += -qa * k * wx * wx * sinT;
    ty += amp * k * wx * cosT;
    tz += -qa * k * wx * wz * sinT;
    // 副法線 B = ∂P/∂z
    bx += -qa * k * wx * wz * sinT;
    by += amp * k * wz * cosT;
    bz += -qa * k * wz * wz * sinT;

    qaK2 += qa * k * k;
  }

  const Tx = 1 + tx;
  const Ty = ty;
  const Tz = tz;
  const Bx = bx;
  const By = by;
  const Bz = 1 + bz;

  // n = cross(B, T)，基準構型下指向 +y；再保證 ny > 0 並歸一化。
  let nx = By * Tz - Bz * Ty;
  let ny = Bz * Tx - Bx * Tz;
  let nz = Bx * Ty - By * Tx;
  if (ny < 0) {
    nx = -nx;
    ny = -ny;
    nz = -nz;
  }
  const nlen = Math.hypot(nx, ny, nz) || 1;
  nx /= nlen;
  ny /= nlen;
  nz /= nlen;

  // Jacobian 水平壓縮量（J < 1 表示波面擠壓）搭配浪高與風勢決定白帽泡沫。
  const J = Tx * Bz - Bx * Tz;
  const compression = clamp((1 - J) * 1.6, 0, 1);
  const windF = clamp((windState.speed ?? 1) / 3 + (windState.gust ?? 0) * 0.25, 0, 1);
  const heightFoam = Math.max(0, dy * 0.55 - 0.25) * (0.45 + 0.55 * windF);
  const foam = clamp(compression * 0.7 + heightFoam, 0, 1);

  return {
    x: x + dx,
    y: dy,
    z: z + dz,
    normal: { x: nx, y: ny, z: nz },
    foam,
    steepness: clamp01(qaK2 / 0.6),
  };
}

// 外緣沿浪背爬升，內緣從海面往內掏出拱形浪管。兩條曲線在唇尖會合。
const OUTER_RIM = [
  [-17, -2], [-14, 3.0], [-9.9, 13.2], [-4.6, 12.45],
  [-2.2, 12.1], [-1.1, 10.2], [-0.35, 9.6],
  [1.2, 9.1], [2.5, 7.8], [2.8, 5.65],
];
const INNER_RIM = [
  [-17, -2.8], [-10.6, -2.4], [-4.8, -2.1], [0.6, -2.1],
  [-2.1, 0.7], [-2.9, 5.8], [-1.25, 7.55],
  [0.0, 8.6], [2.3, 6.0], [2.8, 5.65],
];

function rimPoint(rim, u) {
  const segment = Math.min(2, Math.floor(u * 3));
  const t = u * 3 - segment;
  const s = 1 - t;
  const w0 = s * s * s;
  const w1 = 3 * s * s * t;
  const w2 = 3 * s * t * t;
  const w3 = t * t * t;
  const [a, b, c, d] = [rim[segment * 3], rim[segment * 3 + 1], rim[segment * 3 + 2], rim[segment * 3 + 3]];
  return { x: a[0] * w0 + b[0] * w1 + c[0] * w2 + d[0] * w3,
    y: a[1] * w0 + b[1] * w1 + c[1] * w2 + d[1] * w3 };
}

function greatWavePoint(u, v, time, windState) {
  const outer = rimPoint(OUTER_RIM, u);
  const inner = rimPoint(INNER_RIM, u);
  const charge = Math.sin(time * 0.94 - u * 3.3);
  const reach = smoothstep(0.24, 1, u);
  const ridge = smoothstep(0.38, 0.92, v);
  const ruffle = Math.sin(u * 87 - time * 2.8) * 0.11 + Math.sin(u * 151 + time * 1.9) * 0.06;
  const lift = charge * 0.42 + (windState.gust ?? 0) * 0.14;
  const height = inner.y + (outer.y - inner.y) * v;
  return {
    x: inner.x + (outer.x - inner.x) * v + reach * (0.75 * charge + ruffle * ridge),
    y: height - 1.38 * smoothstep(0, 10, height) + (lift + ruffle * ridge) * smoothstep(0, 0.32, u),
    z: 2.2 - 4.1 * v + 3.2 * Math.sin(Math.PI * v) + 2.5 * u + 0.35 * charge * reach,
  };
}

// 巨浪曲面取樣：有限差分法線、泡沫與浪頂標記。
export function evaluateGreatWave(u, v, time, windState = { speed: 1, gust: 0.3 }) {
  const uu = clamp01(u);
  const vv = clamp01(v);
  const p = greatWavePoint(uu, vv, time, windState);

  const e = 1e-3;
  const u1 = Math.min(1, uu + e);
  const u0 = Math.max(0, uu - e);
  const v1 = Math.min(1, vv + e);
  const v0 = Math.max(0, vv - e);
  const pu = greatWavePoint(u1, vv, time, windState);
  const pu0 = greatWavePoint(u0, vv, time, windState);
  const pv = greatWavePoint(uu, v1, time, windState);
  const pv0 = greatWavePoint(uu, v0, time, windState);

  const du = { x: pu.x - pu0.x, y: pu.y - pu0.y, z: pu.z - pu0.z };
  const dv = { x: pv.x - pv0.x, y: pv.y - pv0.y, z: pv.z - pv0.z };

  let nx = dv.y * du.z - dv.z * du.y;
  let ny = dv.z * du.x - dv.x * du.z;
  let nz = dv.x * du.y - dv.y * du.x;
  let nlen = Math.hypot(nx, ny, nz);
  if (!(nlen > 1e-9)) {
    nx = 0;
    ny = 1;
    nz = 0;
    nlen = 1;
  }
  nx /= nlen;
  ny /= nlen;
  nz /= nlen;

  const crest = smoothstep(0.65, 1, vv) * 0.94;
  const lip = smoothstep(0.42, 0.91, uu) * (0.69 + vv * 0.27);
  const trough = smoothstep(0.7, 0.98, 1 - vv) * (1 - smoothstep(0.4, 0.66, uu)) * 0.66;
  const foam = clamp01(Math.max(crest, lip, trough) + (windState.gust ?? 0.3) * 0.025);

  return { x: p.x, y: p.y, z: p.z, nx, ny, nz, foam, isCrest: v > 0.82 };
}

// 小船初始浮力狀態。
export function createBoatBuoyancy(x, z, heading, length = 5.2, width = 1.2) {
  return {
    x,
    z,
    heading,
    length,
    width,
    y: 0,
    vy: 0,
    pitch: 0,
    vPitch: 0,
    roll: 0,
    vRoll: 0,
  };
}

// Gerstner 也會橫移頂點，反推原始座標才能取到船底正下方的水高。
export function oceanHeightAt(x, z, time, wind) {
  let baseX = x;
  let baseZ = z;
  for (let i = 0; i < 8; i++) {
    const surface = sampleOcean(baseX, baseZ, time, wind);
    baseX += x - surface.x;
    baseZ += z - surface.z;
  }
  return sampleOcean(baseX, baseZ, time, wind).y;
}

const BUOY_DT_MAX = 0.05;

// 四點采样 + 阻尼彈簧積分更新升沉/俯仰/橫滾（半隱式 Euler，dt 上限 0.05）。
export function updateBoatBuoyancy(state, time, windState, dt = 0.016, heightAt = oceanHeightAt) {
  const h = clamp(dt, 1e-4, BUOY_DT_MAX);
  const hx = Math.cos(state.heading) * state.length * 0.5;
  const hz = Math.sin(state.heading) * state.length * 0.5;
  const sx = -Math.sin(state.heading) * state.width * 0.5;
  const sz = Math.cos(state.heading) * state.width * 0.5;

  const bow = heightAt(state.x + hx, state.z + hz, time, windState);
  const stern = heightAt(state.x - hx, state.z - hz, time, windState);
  const port = heightAt(state.x - sx, state.z - sz, time, windState);
  const starboard = heightAt(state.x + sx, state.z + sz, time, windState);

  const targetY = (bow + stern + port + starboard) / 4;
  const pitchTarget = Math.atan2(bow - stern, state.length);
  const rollTarget = Math.atan2(starboard - port, state.width);

  state.vy += ((targetY - state.y) * 62 - state.vy * 12.5) * h;
  state.y += state.vy * h;

  state.vPitch += ((pitchTarget - state.pitch) * 66 - state.vPitch * 13.5) * h;
  state.pitch += state.vPitch * h;

  state.vRoll += ((rollTarget - state.roll) * 58 - state.vRoll * 12.5) * h;
  state.roll += state.vRoll * h;

  return state;
}
