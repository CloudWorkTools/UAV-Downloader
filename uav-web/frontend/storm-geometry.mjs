// storm-geometry.mjs — 神奈川風暴海景的幾何段：Three.js → @clarity-js/gl 原生移植。
// 只用 Geometry / Node / material / lathe / sphere / box；本檔不建 renderer，場景組裝在別處。
// 浪、飛沫、雨的物理公式原樣保留；逐幀變動的屬性標 dynamic: true，改完資料呼叫 geometry.touch(name)。
import { Geometry, Node, material, box, sphere, lathe, normals, rgb, linear } from '@clarity-js/gl';
import { GRAVITY, evaluateGreatWave, oceanHeightAt } from './wave-physics.mjs';
import {
  RAIN_FRAGMENT_SHADER, RAIN_VERTEX_SHADER,
  SPRAY_FRAGMENT_SHADER, SPRAY_VERTEX_SHADER,
} from './wave-shaders.mjs';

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
// 調色盤色碼原樣進入自訂 shader uniform（與前版直通、不走色彩空間轉換一致）。
const color = hex => rgb(hex);

// three 的 setIndex 收數字陣列；Clarity 的 index 要 typed array，頂點數超過 65535 才用 Uint32。
function indexFor(indices, vertexCount) {
  return vertexCount > 65535 ? new Uint32Array(indices) : new Uint16Array(indices);
}

// 與 wave-physics.mjs 一致的有限差分法線（n = dv × du，強制 ny > 0）。
function finiteDifferenceNormal(du, dv) {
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
  if (ny < 0) {
    nx = -nx;
    ny = -ny;
    nz = -nz;
  }
  return { nx, ny, nz };
}

// three computeVertexNormals 的等價移植（索引幾何：面積加權、共享頂點平滑）。
function computeIndexedNormals(positions, index) {
  const normals = new Float32Array(positions.length);
  for (let t = 0; t + 2 < index.length; t += 3) {
    const a = index[t] * 3, b = index[t + 1] * 3, c = index[t + 2] * 3;
    const abx = positions[b] - positions[a], aby = positions[b + 1] - positions[a + 1], abz = positions[b + 2] - positions[a + 2];
    const acx = positions[c] - positions[a], acy = positions[c + 1] - positions[a + 1], acz = positions[c + 2] - positions[a + 2];
    const nx = aby * acz - abz * acy, ny = abz * acx - abx * acz, nz = abx * acy - aby * acx;
    normals[a] += nx; normals[a + 1] += ny; normals[a + 2] += nz;
    normals[b] += nx; normals[b + 1] += ny; normals[b + 2] += nz;
    normals[c] += nx; normals[c + 1] += ny; normals[c + 2] += nz;
  }
  for (let i = 0; i < normals.length; i += 3) {
    const l = Math.hypot(normals[i], normals[i + 1], normals[i + 2]) || 1;
    normals[i] /= l;
    normals[i + 1] /= l;
    normals[i + 2] /= l;
  }
  return normals;
}

/* ------------------------------------------------------------------ */
/* 圖示：離屏 Canvas 2D，192x16（12 格 16x16）藍色旋轉浪環              */
/* ------------------------------------------------------------------ */

export function buildIcon() {
  const canvas = document.createElement('canvas');
  canvas.width = 192;
  canvas.height = 16;
  const ctx = canvas.getContext('2d');
  for (let frame = 0; frame < 12; frame++) {
    const angle = frame * Math.PI * 2 / 12;
    ctx.save();
    ctx.translate(frame * 16 + 8, 8);
    ctx.lineWidth = 1.6;
    ctx.strokeStyle = 'rgba(56, 189, 248, 0.32)';
    ctx.beginPath();
    ctx.arc(0, 0, 5.5, 0, Math.PI * 2);
    ctx.stroke();
    ctx.strokeStyle = '#7dd3fc';
    ctx.lineCap = 'round';
    ctx.beginPath();
    ctx.arc(0, 0, 5.5, angle - 1.15, angle + 1.15);
    ctx.stroke();
    ctx.fillStyle = '#bae6fd';
    ctx.beginPath();
    ctx.arc(Math.cos(angle) * 5.5, Math.sin(angle) * 5.5, 1.5, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }
  return canvas.toDataURL('image/png');
}

/* ------------------------------------------------------------------ */
/* 幾何 builders                                                        */
/* ------------------------------------------------------------------ */

// 富士山：凹弧剖面（坡緩於麓、勢陡於頂），lathe 繞 Y 軸旋轉；法線由三角列表算出。
export function buildFujiGeometry() {
  const profile = [];
  const steps = 26;
  for (let i = 0; i <= steps; i++) {
    const t = i / steps;
    profile.push([Math.max(14.5 * Math.pow(1 - t, 1.45), 0.02), 9.5 * t]);
  }
  const tris = lathe(profile, 48);
  return new Geometry({
    attributes: {
      position: { data: tris, size: 3 },
      normal: { data: normals(tris), size: 3 },
    },
  });
}

// 鷹爪浪舌：沿 +Y 伸出、向 +X 內鈎的細長尖彎管錐（共享幾何，逐幀對齊浪唇）。
export function buildClawGeometry() {
  const steps = 12;
  const radial = 8;
  const bend = 2.05;
  const positions = [];
  const normals = [];
  const spine = [{ x: 0, y: 0, theta: 0 }];
  let x = 0;
  let y = 0;
  const sub = 4;
  for (let s = 0; s < steps; s++) {
    for (let q = 0; q < sub; q++) {
      const t = (s + q / sub) / steps;
      const theta = bend * smoothstep(0.28, 1, t);
      x += Math.sin(theta) / (steps * sub);
      y += Math.cos(theta) / (steps * sub);
    }
    spine.push({ x, y, theta: bend * smoothstep(0.28, 1, (s + 1) / steps) });
  }
  for (let s = 0; s <= steps; s++) {
    const t = s / steps;
    const { x: sx, y: sy, theta } = spine[s];
    const nx = Math.cos(theta);
    const ny = -Math.sin(theta);
    const radius = 0.15 * (0.62 + 0.38 * Math.min(1, t * 5))
      * Math.pow(1 - t, 0.62) * (1 - smoothstep(0.85, 1, t));
    for (let k = 0; k < radial; k++) {
      const a = k * Math.PI * 2 / radial;
      const rx = Math.cos(a) * nx;
      const ry = Math.cos(a) * ny;
      const rz = Math.sin(a);
      positions.push(sx + rx * radius, sy + ry * radius, rz * radius);
      normals.push(rx, ry, rz);
    }
  }
  const indices = [];
  for (let s = 0; s < steps; s++) {
    for (let k = 0; k < radial; k++) {
      const a = s * radial + k;
      const b = s * radial + (k + 1) % radial;
      const c = a + radial;
      const d = b + radial;
      indices.push(a, c, b, b, c, d);
    }
  }
  const count = (steps + 1) * radial;
  const foam = new Float32Array(count);
  const curl = new Float32Array(count);
  const stripe = new Float32Array(count);
  for (let i = 0; i < count; i++) {
    foam[i] = 0.78 + hash01(i * 1.7) * 0.22;
    curl[i] = 1;
    stripe[i] = hash01(i * 3.1 + 9);
  }
  const uvs = new Float32Array(count * 2);
  for (let step = 0; step <= steps; step++) {
    for (let ring = 0; ring < radial; ring++) {
      const index = (step * radial + ring) * 2;
      uvs[index] = step / steps;
      uvs[index + 1] = ring / radial;
    }
  }
  return new Geometry({
    attributes: {
      position: { data: new Float32Array(positions), size: 3 },
      normal: { data: new Float32Array(normals), size: 3 },
      uv: { data: uvs, size: 2 },
      aFoam: { data: foam, size: 1 },
      aCurl: { data: curl, size: 1 },
      aStripe: { data: stripe, size: 1 },
    },
    index: indexFor(indices, count),
  });
}

// 巨大浪曲面格線：position/normal/uv + aFoam/aCurl/aStripe，逐幀由 sample 填值。
export function buildWaveGrid(uSegments, vSegments) {
  const uCount = uSegments + 1;
  const vCount = vSegments + 1;
  const count = uCount * vCount;
  const uvs = new Float32Array(count * 2);
  const foam = new Float32Array(count);
  const curl = new Float32Array(count);
  const stripe = new Float32Array(count);
  for (let j = 0; j < vCount; j++) {
    const v = j / vSegments;
    for (let i = 0; i < uCount; i++) {
      const k = j * uCount + i;
      const u = i / uSegments;
      uvs[k * 2] = u;
      uvs[k * 2 + 1] = v;
      curl[k] = smoothstep(0.55, 0.95, v);
      stripe[k] = hash01(u * 61.7 + v * 12.9 + 3.3);
    }
  }
  const indices = [];
  for (let j = 0; j < vSegments; j++) {
    for (let i = 0; i < uSegments; i++) {
      const a = j * uCount + i;
      indices.push(a, a + 1, a + uCount, a + 1, a + uCount + 1, a + uCount);
    }
  }
  return new Geometry({
    attributes: {
      position: { data: new Float32Array(count * 3), size: 3, dynamic: true },
      normal: { data: new Float32Array(count * 3), size: 3, dynamic: true },
      uv: { data: uvs, size: 2 },
      aFoam: { data: foam, size: 1, dynamic: true },
      aCurl: { data: curl, size: 1 },
      aStripe: { data: stripe, size: 1 },
    },
    index: indexFor(indices, count),
  });
}

// sample(u, v, time, wind) 回傳 {x, y, z, nx, ny, nz, foam}；直接寫入屬性並標記更新。
export function updateWaveSurface(geometry, uSegments, vSegments, sample, time, wind) {
  const uCount = uSegments + 1;
  const positions = geometry.attributes.position.data;
  const normals = geometry.attributes.normal.data;
  const foam = geometry.attributes.aFoam.data;
  for (let j = 0; j <= vSegments; j++) {
    const v = j / vSegments;
    for (let i = 0; i <= uSegments; i++) {
      const k = j * uCount + i;
      const p = sample(i / uSegments, v, time, wind);
      positions[k * 3] = p.x;
      positions[k * 3 + 1] = p.y;
      positions[k * 3 + 2] = p.z;
      normals[k * 3] = p.nx;
      normals[k * 3 + 1] = p.ny;
      normals[k * 3 + 2] = p.nz;
      foam[k] = p.foam;
    }
  }
  geometry.touch('position');
  geometry.touch('normal');
  geometry.touch('aFoam');
}

function littleWavePoint(u, v, time) {
  const sway = Math.sin(time * 1.25 - u * 8 + v * 2.2);
  const crown = Math.pow(Math.max(0, 1 - Math.abs(u - 0.73) * 3.3), 1.45);
  const x = -14.5 + u * 15 + v * (1.3 + crown);
  const y = -2 + v * (1.8 + crown * 2.72 + 0.25 * sway);
  const z = 16 - u * 7.4 - v * (3.9 - crown * 0.6) + 0.22 * sway * v;
  return { x, y, z };
}

// 右側長弧湧浪：對稱浪脊自水面隆起；兩端與底部經平滑包絡沉入 y ≤ -1.6。
export function buildSwellGeometry(curve, height, uSegments, vSegments) {
  const uCount = uSegments + 1;
  const vCount = vSegments + 1;
  const positions = [];
  const indices = [];
  for (let j = 0; j < vCount; j++) {
    const v = j / vSegments;
    const lateral = (v - 0.5) * 2.6;
    const sideFade = smoothstep(0, 0.24, Math.sin(Math.PI * v));
    for (let i = 0; i < uCount; i++) {
      const s = i / uSegments;
      const { x, z } = curve(s);
      const h = height * (0.35 + 0.65 * Math.sin(Math.PI * s));
      const y0 = h * Math.pow(Math.sin(Math.PI * v), 1.25);
      const endFade = smoothstep(0, 0.18, s) * (1 - smoothstep(0.82, 1, s));
      const y = -3.35 + (y0 + 3.35) * endFade * sideFade;
      positions.push(x + lateral * 0.77, y, z + lateral * 0.64);
    }
  }
  for (let j = 0; j < vSegments; j++) {
    for (let i = 0; i < uSegments; i++) {
      const a = j * uCount + i;
      indices.push(a, a + 1, a + uCount, a + 1, a + uCount + 1, a + uCount);
    }
  }
  const positionData = new Float32Array(positions);
  const count = uCount * vCount;
  const uvs = new Float32Array(count * 2);
  const foam = new Float32Array(count);
  const curl = new Float32Array(count);
  const stripe = new Float32Array(count);
  for (let j = 0; j < vCount; j++) {
    for (let i = 0; i < uCount; i++) {
      const k = j * uCount + i;
      uvs[k * 2] = i / uSegments;
      uvs[k * 2 + 1] = j / vSegments;
      foam[k] = clamp01(1.8 * Math.pow(Math.max(0, 1 - Math.abs(2 * j / vSegments - 1)), 2.5));
      curl[k] = 0.4;
      stripe[k] = hash01(k * 1.3);
    }
  }
  return new Geometry({
    attributes: {
      position: { data: positionData, size: 3 },
      normal: { data: computeIndexedNormals(positionData, indices), size: 3 },
      uv: { data: uvs, size: 2 },
      aFoam: { data: foam, size: 1 },
      aCurl: { data: curl, size: 1 },
      aStripe: { data: stripe, size: 1 },
    },
    index: indexFor(indices, count),
  });
}

/* ------------------------------------------------------------------ */
/* 押送船：細長高船首木製獨木舟 × 7 名弓身划船者                            */
/* （深藍衣 × 淺頭巾，平面木刻風；幾何與材質三船共用）                     */
/* ------------------------------------------------------------------ */

const BOAT_HULL = '#956943';
const BOAT_WOOD = '#63432d';
const BOAT_CLOTH = '#1a3052';
const BOAT_SKIN = '#8a6f52';
const BOAT_BAND = '#f2ede2';

// 簡單 unlit GLSL3：頂點色 × 材色（沒有 color 屬性的幾何，renderer 給常量 1）。
const BOAT_UNLIT_VERTEX = /* glsl */ `in vec3 position;
in vec3 color;
uniform mat4 modelMatrix;
uniform mat4 viewMatrix;
uniform mat4 projectionMatrix;
uniform vec3 uColor;
out vec3 vColor;
void main() {
  vColor = color * uColor;
  gl_Position = projectionMatrix * viewMatrix * modelMatrix * vec4(position, 1.0);
}
`;

const BOAT_UNLIT_FRAGMENT = /* glsl */ `out vec4 fragColor;
in vec3 vColor;
void main() {
  fragColor = vec4(vColor, 1.0);
}
`;

const unlit = (hex, cull = 'back') => material({
  vertex: BOAT_UNLIT_VERTEX,
  fragment: BOAT_UNLIT_FRAGMENT,
  uniforms: { uColor: { value: linear(hex) } },
  cull,
});

export function createBoatKit() {
  // PlaneGeometry(1, 1, 28, 12) 的格線與 uv（position 由船體公式直接覆寫）。
  const segX = 28, segY = 12;
  const nx = segX + 1, ny = segY + 1, count = nx * ny;
  const positions = new Float32Array(count * 3);
  const tints = new Float32Array(count * 3);
  const grain = linear(BOAT_HULL);
  const indices = [];
  for (let iy = 0; iy < ny; iy++) {
    for (let ix = 0; ix < nx; ix++) {
      const i = iy * nx + ix;
      const u = ix / segX;
      const v = 1 - iy / segY;          // three 的 PlaneGeometry：頂列 v = 1
      const x = u * 2 - 1;
      const arc = v * Math.PI;
      const taper = Math.pow(Math.max(0.014, 1 - x * x), 0.84);
      const sheer = 0.30 + 0.66 * Math.pow(Math.abs(x), 3.4);
      positions[i * 3] = x * 0.5;
      positions[i * 3 + 1] = sheer - Math.sin(arc) * 0.48 * taper;
      positions[i * 3 + 2] = Math.cos(arc) * taper * 0.5;
      const plank = (Math.floor(v * 12) % 3 === 0 ? 0.63 : 1.06)
        * (0.84 + hash01(i + 10) * 0.19);
      tints[i * 3] = grain[0] * plank;
      tints[i * 3 + 1] = grain[1] * plank;
      tints[i * 3 + 2] = grain[2] * plank;
    }
  }
  for (let iy = 0; iy < segY; iy++) {
    for (let ix = 0; ix < segX; ix++) {
      const a = iy * nx + ix;
      indices.push(a, a + 1, a + nx, a + 1, a + nx + 1, a + nx);
    }
  }
  const hull = new Geometry({
    attributes: {
      position: { data: positions, size: 3 },
      color: { data: tints, size: 3 },
    },
    index: indexFor(indices, count),
  });
  const board = new Geometry({ attributes: { position: { data: box(1, 1, 1), size: 3 } } });
  // SphereGeometry(r, 10, 8) 的近似：detail 2 的等邊球（180 面）。
  const torsoTris = sphere(1, 2);
  const headTris = sphere(0.103, 2);
  // SphereGeometry(0.105, 10, 6, 0, 2π, 0, 0.43π)：只留頂部 0.43π 的球冠三角。
  const ballTris = sphere(0.105, 2);
  const cut = 0.105 * Math.cos(Math.PI * 0.43);
  const bandTris = [];
  for (let t = 0; t + 8 < ballTris.length; t += 9) {
    if (ballTris[t + 1] >= cut && ballTris[t + 4] >= cut && ballTris[t + 7] >= cut) {
      bandTris.push(ballTris[t], ballTris[t + 1], ballTris[t + 2], ballTris[t + 3], ballTris[t + 4], ballTris[t + 5], ballTris[t + 6], ballTris[t + 7], ballTris[t + 8]);
    }
  }
  return {
    hull,
    board,
    torsoGeo: new Geometry({ attributes: { position: { data: torsoTris, size: 3 } } }),
    headGeo: new Geometry({ attributes: { position: { data: headTris, size: 3 } } }),
    bandGeo: new Geometry({ attributes: { position: { data: bandTris, size: 3 } } }),
    wood: unlit(BOAT_WOOD),
    plank: unlit('#bc9667'),
    paintedHull: unlit('#ffffff', 'none'),   // 原 DoubleSide；頂點色自帶木紋
    cloth: unlit(BOAT_CLOTH),
    skin: unlit(BOAT_SKIN),
    band: unlit(BOAT_BAND),
  };
}

export function createBoat(kit, length, width) {
  const group = new Node();
  const hull = new Node(kit.hull, kit.paintedHull);
  hull.scale = [length, 1, width];
  group.add(hull);
  for (let i = -5; i <= 5; i++) {
    const seat = new Node(kit.board, i % 3 === 0 ? kit.wood : kit.plank);
    seat.scale = [length * 0.05, 0.048, width * (0.83 - 0.018 * i * i)];
    seat.position = [i * length * 0.071, 0.27, 0];
    group.add(seat);
  }
  // 7 名小型弓身划船者：深藍衣、淺頭巾，身軀低伏朝船中心線傾。
  for (let i = 0; i < 7; i++) {
    const side = i % 2 === 0 ? -1 : 1;
    const rower = new Node();
    const torso = new Node(kit.torsoGeo, kit.cloth);
    torso.scale = [0.23, 0.13, 0.115];
    torso.position = [0, 0.36, 0];
    torso.rotation = [0, 0, side * 0.34]; // 弓身向船中心線傾伏（僅 roll 有值）
    const head = new Node(kit.headGeo, kit.skin);
    head.position = [0.14, 0.47, 0];
    const band = new Node(kit.bandGeo, kit.band);
    band.position = [head.position[0], head.position[1] + 0.012, head.position[2]];
    rower.add(torso, head, band);
    rower.position = [(-0.33 + i * 0.11) * length, 0, side * width * 0.22];
    group.add(rower);
  }
  return group;
}

/* ------------------------------------------------------------------ */
/* 飛沫：mode points 的節點，重力＋風場拖曳，浪緣 respawn                  */
/* ------------------------------------------------------------------ */

export function createSpray(count, foamColorUniform, dayFactorUniform) {
  const positions = new Float32Array(count * 3);
  const sizes = new Float32Array(count);
  const alphas = new Float32Array(count);
  const seeds = new Float32Array(count);
  const particles = [];
  for (let i = 0; i < count; i++) {
    sizes[i] = 0.55 + hash01(i * 3.77) * 1.15;
    seeds[i] = hash01(i * 7.31 + 1.7);
    particles.push({ x: 0, y: -10, z: 0, vx: 0, vy: 0, vz: 0, life: 0, ttl: 1 });
  }
  const geometry = new Geometry({
    attributes: {
      position: { data: positions, size: 3, dynamic: true },
      aSize: { data: sizes, size: 1 },
      aAlpha: { data: alphas, size: 1, dynamic: true },
      aSeed: { data: seeds, size: 1 },
    },
    mode: 'points',
  });
  const sprayMaterial = material({
    vertex: SPRAY_VERTEX_SHADER,
    fragment: SPRAY_FRAGMENT_SHADER,
    uniforms: { uFoamColor: foamColorUniform, uDayFactor: dayFactorUniform },
    blend: 'alpha',
    depthWrite: false,
  });
  const points = new Node(geometry, sprayMaterial);
  points.cull = false;
  return { points, geometry, particles, positions, alphas };
}

// 飛沫來源：80% 主巨浪浪唇向富士山方向散開、10% 浪背頂端霧氣、10% 右側湧浪頂。
export function respawnParticle(p, time, wind) {
  const rand = Math.random;
  const pick = rand();
  p.drag = rand();
  if (pick < 0.8) {
    // 浪唇飛沫：自捲曲唇緣（v ∈ [0.8, 1.0]）向右後方富士山方向扇狀噴散。
    const lip = evaluateGreatWave(0.52 + rand() * 0.48, 0.64 + rand() * 0.36, time, wind);
    p.x = lip.x + (rand() - 0.5) * 0.6;
    p.y = lip.y + rand() * 0.4;
    p.z = lip.z + (rand() - 0.5) * 0.8;
    p.vx = 1.5 + rand() * 3.8;
    p.vy = -0.6 + rand() * 5.1;
    p.vz = -(0.4 + rand() * 2.0);
  } else if (pick < 0.9) {
    // 浪背頂端霧氣：自浪脊附近緩慢飄散的和紙白霧。
    const back = evaluateGreatWave(0.23 + rand() * 0.37, 0.90 + rand() * 0.10, time, wind);
    p.x = back.x + (rand() - 0.5) * 1.2;
    p.y = back.y + rand() * 0.5;
    p.z = back.z + (rand() - 0.5) * 1.4;
    p.vx = 0.2 + rand() * 0.7;
    p.vy = 0.3 + rand() * 0.9;
    p.vz = -(0.2 + rand() * 0.8);
    p.ttl = 1.6 + rand() * 1.6;
    p.life = 0;
    return;
  } else {
    // 右側湧浪頂飛沫。
    p.x = 6 + rand() * 11;
    p.y = 1.4 + rand() * 1.4;
    p.z = -6 + rand() * 16;
    p.vx = 0.4 + rand();
    p.vy = 0.8 + rand() * 1.8;
    p.vz = 0.5 + rand() * 1.5;
  }
  p.life = 0;
  p.ttl = 0.9 + rand() * 1.3;
}

export function updateSpray(spray, dt, time, wind) {
  const { particles, positions, alphas, geometry } = spray;
  for (let i = 0; i < particles.length; i++) {
    const p = particles[i];
    p.life += dt;
    if (p.life >= p.ttl || (p.y < 2.3 && p.y < oceanHeightAt(p.x, p.z, time, wind))) {
      respawnParticle(p, time, wind);
    } else {
      p.vy += (-GRAVITY - p.vy * (1 + 4 * p.drag)) * dt;
      p.vx += (wind.vx * 0.3 - p.vx) * dt * 1.1;
      p.vz += (wind.vz * 0.3 - p.vz) * dt * 1.1;
      p.x += p.vx * dt;
      p.y += p.vy * dt;
      p.z += p.vz * dt;
    }
    const t01 = p.life / p.ttl;
    alphas[i] = clamp01(t01 * 6) * clamp01((1 - t01) * 2.2) * 0.85;
    positions[i * 3] = p.x;
    positions[i * 3 + 1] = p.y;
    positions[i * 3 + 2] = p.z;
  }
  geometry.touch('position');
  geometry.touch('aAlpha');
}

export function createRain(count) {
  const positions = new Float32Array(count * 6);
  const alphas = new Float32Array(count * 2);
  const streaks = [];
  for (let i = 0; i < count; i++) {
    streaks.push({
      x: -20 + Math.random() * 40,
      y: -1 + Math.random() * 27,
      z: -14 + Math.random() * 34,
      len: 0.9 + Math.random() * 1.0,
      speed: 15 + Math.random() * 11,
    });
    alphas[i * 2] = 0.85;
    alphas[i * 2 + 1] = 0.12;
  }
  const geometry = new Geometry({
    attributes: {
      position: { data: positions, size: 3, dynamic: true },
      aAlpha: { data: alphas, size: 1 },
    },
    mode: 'lines',
  });
  const rainMaterial = material({
    vertex: RAIN_VERTEX_SHADER,
    fragment: RAIN_FRAGMENT_SHADER,
    uniforms: {
      uRainColor: { value: color('#cfd8dc') },
      uOpacity: { value: 0.24 },
    },
    blend: 'alpha',
    depthWrite: false,
  });
  const lines = new Node(geometry, rainMaterial);
  lines.cull = false;
  return { lines, geometry, streaks, positions };
}

export function updateRain(rain, dt, wind) {
  const { streaks, positions } = rain;
  for (let i = 0; i < streaks.length; i++) {
    const s = streaks[i];
    s.x += wind.vx * dt;
    s.y -= s.speed * dt;
    s.z += wind.vz * dt;
    if (s.y < -1 || Math.abs(s.x) > 24 || s.z < -18) {
      s.y = 20 + Math.random() * 8;
      s.x = -20 + Math.random() * 40;
      s.z = -14 + Math.random() * 34;
    }
    const k = i * 6;
    positions[k] = s.x;
    positions[k + 1] = s.y;
    positions[k + 2] = s.z;
    positions[k + 3] = s.x + wind.vx * s.len / s.speed;
    positions[k + 4] = s.y - s.len;
    positions[k + 5] = s.z + wind.vz * s.len / s.speed;
  }
  rain.geometry.touch('position');
}

// 近景三角浪丘取樣：littleWavePoint 無內建法線，以有限差分補法線與泡沫。
export function sampleLittleWave(u, v, time) {
  const p = littleWavePoint(u, v, time);
  const e = 0.01;
  const pu = littleWavePoint(clamp01(u + e), v, time);
  const pv = littleWavePoint(u, clamp01(v + e), time);
  const du = { x: pu.x - p.x, y: pu.y - p.y, z: pu.z - p.z };
  const dv = { x: pv.x - p.x, y: pv.y - p.y, z: pv.z - p.z };
  const n = finiteDifferenceNormal(du, dv);
  // 頂峰與上坡覆厚泡沫，基部留深普魯士藍。
  const foam = smoothstep(0.3, 0.75, v) * (0.55 + 0.45 * hash01(u * 31.7 + v * 7.3));
  return { x: p.x, y: p.y, z: p.z, nx: n.nx, ny: n.ny, nz: n.nz, foam };
}

/* ------------------------------------------------------------------ */
/* 海面：xz 平面格線，頂點由 OCEAN shader 以 Gerstner 波位移               */
/* ------------------------------------------------------------------ */

export function createOceanGeometry(width, depth, uSegments, vSegments) {
  const uCount = uSegments + 1;
  const vCount = vSegments + 1;
  const count = uCount * vCount;
  const positions = new Float32Array(count * 3);
  const normals = new Float32Array(count * 3);
  const uvs = new Float32Array(count * 2);
  for (let j = 0; j < vCount; j++) {
    const v = j / vSegments;
    for (let i = 0; i < uCount; i++) {
      const k = j * uCount + i;
      positions[k * 3] = -width / 2 + (i / uSegments) * width;
      positions[k * 3 + 1] = 0;
      positions[k * 3 + 2] = -depth / 2 + v * depth;
      normals[k * 3 + 1] = 1;
      uvs[k * 2] = i / uSegments;
      uvs[k * 2 + 1] = v;
    }
  }
  const indices = [];
  for (let j = 0; j < vSegments; j++) {
    for (let i = 0; i < uSegments; i++) {
      const a = j * uCount + i;
      indices.push(a, a + uCount, a + 1, a + 1, a + uCount, a + uCount + 1);  // 正面朝 +Y
    }
  }
  return new Geometry({
    attributes: {
      position: { data: positions, size: 3 },
      normal: { data: normals, size: 3 },
      uv: { data: uvs, size: 2 },
    },
    index: indexFor(indices, count),
  });
}