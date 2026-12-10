export const SEASON_PALETTES = {
  // 經典暴風雨耶穌光：深暴風雨青灰烏雲 × 深普魯士藍 × 玉青 SSS × 和紙乳白浪沫
  summer: {
    skyTop: '#1d2730',
    skyHorizon: '#5c666d',
    horizonBand: '#252c31',
    fogColor: '#485258',
    deepWater: '#091c3a',
    midWater: '#163a66',
    shallowWater: '#6d9cb0',
    sssColor: '#2c7e86',
    foamColor: '#e6e2d6',
    sunColor: '#f7f1de',
    fujiBody: '#163056',
    fujiSnow: '#ebe8de',
    snowLine: 0.42,
  },
  // 春：微暖破曉雲隙的暴風雨天色 × 清亮靛藍海面
  spring: {
    skyTop: '#232a30',
    skyHorizon: '#6a6a66',
    horizonBand: '#2a2e2f',
    fogColor: '#4d524e',
    deepWater: '#0b1f3c',
    midWater: '#1a4066',
    shallowWater: '#7aa6b2',
    sssColor: '#37857f',
    foamColor: '#ece5d2',
    sunColor: '#f6e3c2',
    fujiBody: '#1a3350',
    fujiSnow: '#f0ead9',
    snowLine: 0.4,
  },
  // 秋：琥珀金耶穌光穿雲（壓住亮度避免過曝）× 暖調浪壁 SSS
  autumn: {
    skyTop: '#26252a',
    skyHorizon: '#6b5f52',
    horizonBand: '#2b2724',
    fogColor: '#554c42',
    deepWater: '#0c1c34',
    midWater: '#17395c',
    shallowWater: '#6e97a4',
    sssColor: '#b07a3e',
    foamColor: '#e8dfc9',
    sunColor: '#e8c98a',
    fujiBody: '#1c3048',
    fujiSnow: '#e9dfc6',
    snowLine: 0.38,
  },
  // 冬：冷冽暴雪深青灰 × 低雪線厚重雪冠富士山與冷霧
  winter: {
    skyTop: '#1f262c',
    skyHorizon: '#5a636a',
    horizonBand: '#242a30',
    fogColor: '#47505a',
    deepWater: '#081a36',
    midWater: '#133560',
    shallowWater: '#5f8fa6',
    sssColor: '#2b7c8a',
    foamColor: '#eef0ea',
    sunColor: '#dfe8ec',
    fujiBody: '#17324e',
    fujiSnow: '#f1f3ee',
    snowLine: 0.24,
  },
};

/* ------------------------------------------------------------------ */
/* 共用 GLSL 雜訊函式（注入各 fragment shader）                        */
/* ------------------------------------------------------------------ */

const NOISE_GLSL = /* glsl */ `
float hash21(vec2 p) {
  vec3 p3 = fract(vec3(p.xyx) * 0.1031);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}

float vnoise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  float a = hash21(i);
  float b = hash21(i + vec2(1.0, 0.0));
  float c = hash21(i + vec2(0.0, 1.0));
  float d = hash21(i + vec2(1.0, 1.0));
  return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}

float fbm(vec2 p) {
  float v = 0.0;
  float a = 0.5;
  for (int i = 0; i < 4; i++) {
    v += a * vnoise(p);
    p *= 2.03;
    a *= 0.5;
  }
  return v;
}
`;

/* ------------------------------------------------------------------ */
/* 2. Ocean：6 組 Gerstner Trochoidal 波 + 木版畫著色                    */
/* ------------------------------------------------------------------ */

export const OCEAN_VERTEX_SHADER = /* glsl */ `in vec3 position;
in vec3 normal;
in vec2 uv;
uniform mat4 modelMatrix;
uniform mat4 viewMatrix;
uniform mat4 projectionMatrix;

uniform float uTime;
uniform float uWaveAmp;
uniform vec4 uWaves[6];
uniform vec3 uWaveMotion[6];

out vec3 vWorldPos;
out vec3 vNormal;
out float vFoam;
out float vCrest;

void main() {
  vec3 base = (modelMatrix * vec4(position, 1.0)).xyz;
  vec3 offset = vec3(0.0);
  vec3 tangent = vec3(1.0, 0.0, 0.0);
  vec3 binormal = vec3(0.0, 0.0, 1.0);
  for (int i = 0; i < 6; i++) {
    vec4 wave = uWaves[i];
    vec3 motion = uWaveMotion[i];
    vec2 direction = wave.xy;
    float k = wave.z;
    float amplitude = wave.w * uWaveAmp;
    float phase = k * dot(direction, base.xz) - motion.x * uTime + motion.y;
    float s = sin(phase);
    float c = cos(phase);
    float horizontal = motion.z * amplitude;
    offset += vec3(horizontal * direction.x * c, amplitude * s, horizontal * direction.y * c);
    vec2 compression = -horizontal * k * s * direction;
    tangent += vec3(compression.x * direction.x, amplitude * k * direction.x * c, compression.y * direction.x);
    binormal += vec3(compression.x * direction.y, amplitude * k * direction.y * c, compression.y * direction.y);
  }
  float jacobian = tangent.x * binormal.z - tangent.z * binormal.x;
  float crest01 = clamp(offset.y / max(uWaveAmp * 1.9, 0.001), 0.0, 1.0);
  float cap = smoothstep(0.40, 0.92, crest01);
  vFoam = clamp((1.0 - jacobian) * 8.0 + cap * 0.9, 0.0, 1.0);
  vCrest = crest01;

  vec3 displaced = base + offset;
  vec3 n = normalize(cross(binormal, tangent));
  vec4 world = vec4(displaced, 1.0);
  vWorldPos = world.xyz;
  vNormal = normalize(mat3(modelMatrix) * n);
  gl_Position = projectionMatrix * viewMatrix * world;
}
`;

export const OCEAN_FRAGMENT_SHADER = /* glsl */ `uniform vec3 cameraPosition;
out vec4 fragColor;

uniform float uTime;
uniform vec3 uSunDir;
uniform vec3 uSunColor;
uniform vec3 uDeepColor;
uniform vec3 uMidColor;
uniform vec3 uShallowColor;
uniform vec3 uSssColor;
uniform vec3 uFoamColor;
uniform vec3 uSkyHorizon;
uniform vec2 uWindDir;
uniform vec3 uFogColor;
uniform float uFogDensity;
uniform float uDayFactor;

#ifdef STORM_FLUID
uniform sampler2D tFluid;
uniform vec4 uFluidBox;
#endif

in vec3 vWorldPos;
in vec3 vNormal;
in float vFoam;
in float vCrest;

${NOISE_GLSL}

void main() {
  vec3 N = normalize(vNormal);
#ifdef STORM_FLUID
  // 暴風細紋：取流體紋理坡度（b = x 向、a = z 向），少量混進法線，池邊淡出至零；
  // 原浪形與色帶不動，沒有 define 時不取任何紋理。
  vec2 fuv = (vWorldPos.xz - uFluidBox.xy) / uFluidBox.zw;
  vec2 fs = texture(tFluid, fuv).ba;
  float fade = smoothstep(0.0, 0.10, min(min(fuv.x, 1.0 - fuv.x), min(fuv.y, 1.0 - fuv.y)));
  N = normalize(N + vec3(-fs.x, 0.0, -fs.y) * 0.45 * fade);
#endif
  vec3 V = normalize(cameraPosition - vWorldPos);
  vec3 L = normalize(uSunDir);
  float dist = length(cameraPosition - vWorldPos);
  float ndv = clamp(dot(N, V), 0.0, 1.0);

  // 1) 浮世繪木版畫分階色帶：深普魯士藍 → 靛藍 → 粉青，smoothstep 柔和階梯過渡
  float water01 = clamp(vCrest * 0.5 + 0.5, 0.0, 1.0);
  vec3 water = uDeepColor;
  water = mix(water, uMidColor, smoothstep(0.30, 0.55, water01));
  water = mix(water, mix(uMidColor, uShallowColor, 0.45), smoothstep(0.55, 0.78, water01));
  water = mix(water, uShallowColor, smoothstep(0.78, 0.95, water01) * 0.85);
  water *= (0.45 + 0.55 * uDayFactor);

  // 2) 北齋條紋：沿波流方向的流動水紋 + 細微和紙肌理
  vec2 flowDir = uWindDir;
  float along = dot(vWorldPos.xz, flowDir);
  float wobble = fbm(vWorldPos.xz * 0.28 - flowDir * uTime * 0.16);
  float stripe = sin(along * 1.2 + -uTime * 0.55 + wobble * 6.0) * 0.5 + 0.5;
  stripe = smoothstep(0.68, 0.96, stripe);
  water = mix(water, water * 1.22 + uShallowColor * 0.08, stripe * 0.16);
  float paper = vnoise(vWorldPos.xz * 9.0 + uTime * 0.05);
  water *= (0.975 + paper * 0.05);

  // 3) 版畫反光：高光壓至 0.15 以內（溫潤不塑膠），天空反射減弱
  vec3 R = reflect(-V, N);
  vec3 skyRefl = mix(uSkyHorizon * 0.75, uSkyHorizon, clamp(R.y * 0.5 + 0.5, 0.0, 1.0));
  vec3 color = mix(water, skyRefl, pow(1.0 - ndv, 4.0) * 0.30);
  vec3 H = normalize(L + V);
  float spec = pow(max(dot(N, H), 0.0), 180.0);
  color += uSunColor * spec * 0.14 * uDayFactor;
  color += water * uSunColor * max(dot(N, L), 0.0) * 0.18 * uDayFactor;

  // 4) 逆光薄浪脊次表面散射 SSS（玉青透光）
  float sss = pow(clamp(dot(V, -L + N * 0.4), 0.0, 1.0), 3.0);
  float thin = smoothstep(0.20, 0.90, vCrest);
  color += uSssColor * sss * (0.22 + thin * 0.70) * uDayFactor;

  // 5) 泡沫只在真浪脊出現：清晰銳利的乳白邊緣，非灰白霧面
  vec2 foamUv = vWorldPos.xz - flowDir * uTime * 0.72;
  float fn = fbm(foamUv * vec2(1.4, 0.85));
  float lace = 1.0 - abs(2.0 * fbm(foamUv * 2.6) - 1.0);
  float foamMask = smoothstep(0.54, 0.86, vFoam + fn * 0.24)
                 * mix(0.22, 1.0, smoothstep(0.51, 0.95, lace));
  color = mix(color, uFoamColor * (0.94 + 0.08 * fn), foamMask);

  // 6) 墨藍輪廓線：視角邊緣 (1-ndv) 與泡沫交界，木版畫筆觸 (#0a172b)
  vec3 inkColor = vec3(0.039, 0.090, 0.169);
  float edge = pow(1.0 - ndv, 3.5);
  float foamEdge = smoothstep(0.38, 0.52, vFoam) * (1.0 - smoothstep(0.54, 0.62, vFoam));
  float ink = clamp(edge * 0.75 + foamEdge * 0.70, 0.0, 1.0);
  color = mix(color, inkColor, ink * 0.55);

  // 7) 遠距大氣霧（smoothstep 距離淡入 uFogColor）
  float fog = clamp(smoothstep(60.0, 460.0, dist) * (0.35 + uFogDensity * 0.85), 0.0, 1.0);
  color = mix(color, uFogColor, fog);

  fragColor = vec4(color, 1.0);
}
`;

/* ------------------------------------------------------------------ */
/* 3. Great Wave：主巨浪捲曲曲面與鷹爪浪冠                              */
/* ------------------------------------------------------------------ */

export const GREAT_WAVE_VERTEX_SHADER = /* glsl */ `in vec3 position;
in vec3 normal;
in vec2 uv;
uniform mat4 modelMatrix;
uniform mat4 viewMatrix;
uniform mat4 projectionMatrix;

uniform float uTime;

in float aFoam;
in float aCurl;
in float aStripe;

out vec2 vUv;
out vec3 vWorldPos;
out vec3 vNormal;
out float vFoam;
out float vCurl;
out float vStripe;

void main() {
  vUv = uv;
  vFoam = aFoam;
  vCurl = aCurl;
  vStripe = aStripe;

  // 唇緣微幅擺動，讓捲曲曲面有呼吸感
  vec3 pos = position + normal * (sin(uTime * 1.4 + position.x * 2.0 + position.y * 3.1) * 0.03 * (0.25 + aStripe));

  vec4 world = modelMatrix * vec4(pos, 1.0);
  vWorldPos = world.xyz;
  vNormal = normalize(mat3(modelMatrix) * normal);
  gl_Position = projectionMatrix * viewMatrix * world;
}
`;

export const GREAT_WAVE_FRAGMENT_SHADER = /* glsl */ `uniform vec3 cameraPosition;
out vec4 fragColor;

uniform float uTime;
uniform vec3 uSunDir;
uniform vec3 uSunColor;
uniform vec3 uDeepColor;
uniform vec3 uMidColor;
uniform vec3 uShallowColor;
uniform vec3 uSssColor;
uniform vec3 uFoamColor;
uniform vec3 uSkyHorizon;
uniform float uDayFactor;

in vec2 vUv;
in vec3 vWorldPos;
in vec3 vNormal;
in float vFoam;
in float vCurl;
in float vStripe;

${NOISE_GLSL}

void main() {
  vec3 V = normalize(cameraPosition - vWorldPos);
  vec3 N = normalize(vNormal);
  N *= dot(N, V) < 0.0 ? -1.0 : 1.0;
  vec3 L = normalize(uSunDir);
  float ndv = max(dot(N, V), 0.0);
  vec2 current = vec2(vUv.x * 7.5, vUv.y * 2.6 - uTime * 0.34);
  float turbulence = fbm(current * 2.4);
  float ribbon = sin((current.x + current.y * 0.88 + turbulence * 0.64) * 6.283);
  float band = smoothstep(0.12, 0.87, ribbon);
  vec3 water = mix(uDeepColor, uMidColor, 0.24 + band * 0.57);
  vec3 halfVec = normalize(V + L);
  water *= 0.70 + 0.20 * uDayFactor + 0.10 * max(dot(N, L), 0.0);
  water += uSkyHorizon * pow(1.0 - ndv, 4.0) * 0.18;
  water += uSunColor * pow(max(dot(N, halfVec), 0.0), 105.0) * 0.19;
  water += uSssColor * (0.10 + 0.38 * vCurl) * pow(max(dot(V, -L), 0.0), 2.0) * band;

  vec2 froth = vec2(vUv.x * 22.0, vUv.y * 5.0 - uTime * 0.51);
  float sheets = fbm(froth + vec2(turbulence * 1.2, 0.0));
  float bubbles = fbm(froth * 3.8 + vec2(sheets));
  float lace = 1.0 - abs(bubbles * 2.0 - 1.0);
  float surfaceFroth = vFoam + (sheets - 0.53) * 0.91 + (band - 0.55) * 0.16;
  float foamMask = smoothstep(0.37, 0.65, surfaceFroth);
  float pocket = smoothstep(0.42, 0.91, lace);
  float fineGrain = vnoise(vWorldPos.xy * 35.0 + vWorldPos.z * 7.0);
  vec3 foam = mix(uShallowColor * 0.83, uFoamColor, 0.53 + 0.46 * pocket);
  foam *= (0.83 + 0.14 * ndv + 0.12 * max(dot(N, L), 0.0)) * (0.94 + fineGrain * 0.12);
  vec2 grid = froth * vec2(5.0, 13.0);
  float seed = hash21(floor(grid));
  float bead = 1.0 - smoothstep(0.045, 0.20, length(fract(grid) - vec2(0.20 + seed * 0.60, 0.20 + fract(seed * 7.13) * 0.60)));
  water += uFoamColor * bead * step(0.71, seed) * (0.18 + surfaceFroth * 0.38);
  vec3 color = mix(water, foam, foamMask);
  fragColor = vec4(color, 1.0);
}
`;

/* ------------------------------------------------------------------ */
/* 4. Spray：Points 飛沫粒子系統                                        */
/* ------------------------------------------------------------------ */

export const SPRAY_VERTEX_SHADER = /* glsl */ `in vec3 position;
in vec3 normal;
in vec2 uv;
uniform mat4 modelMatrix;
uniform mat4 viewMatrix;
uniform mat4 projectionMatrix;

in float aSize;
in float aAlpha;
in float aSeed;

out float vAlpha;
out float vSeed;

void main() {
  vAlpha = aAlpha;
  vSeed = aSeed;
  vec4 mv = (viewMatrix * modelMatrix) * vec4(position, 1.0);
  // 浮世繪細密飛沫點：縮至原本 32%，clamp 1.8~8.5，避免大顆模糊雪球
  gl_PointSize = clamp(aSize * (280.0 / max(-mv.z, 0.1)) * 0.32, 1.8, 8.5);
  gl_Position = projectionMatrix * mv;
}
`;

export const SPRAY_FRAGMENT_SHADER = /* glsl */ `uniform vec3 cameraPosition;
out vec4 fragColor;

uniform vec3 uFoamColor;
uniform float uDayFactor;

in float vAlpha;
in float vSeed;

void main() {
  vec2 p = gl_PointCoord * 2.0 - 1.0;
  float d = length(p);
  if (d > 1.0) discard;
  // 邊緣較清晰、核心乳白的自然水點形狀
  float core = smoothstep(0.5, 0.18, d);
  float sparkle = 0.9 + 0.2 * fract(vSeed * 7.13);
  float alpha = core * vAlpha * (0.55 + 0.45 * uDayFactor);
  vec3 color = mix(uFoamColor * 0.82, uFoamColor, core);
  color += vec3(0.12) * pow(core, 2.0) * uDayFactor * sparkle;
  fragColor = vec4(color, alpha);
}
`;

/* ------------------------------------------------------------------ */
/* 5. Sky：暴風雨翻湧烏雲 × 右上破雲耶穌光體積光束（新增 uTime/uDayFactor）*/
/* ------------------------------------------------------------------ */

export const SKY_VERTEX_SHADER = /* glsl */ `in vec3 position;
in vec3 normal;
in vec2 uv;
uniform mat4 modelMatrix;
uniform mat4 viewMatrix;
uniform mat4 projectionMatrix;

out vec3 vDir;

void main() {
  vDir = normalize(position);
  gl_Position = projectionMatrix * (viewMatrix * modelMatrix) * vec4(position, 1.0);
}
`;

export const SKY_FRAGMENT_SHADER = /* glsl */ `uniform vec3 cameraPosition;
out vec4 fragColor;

uniform float uTime;
uniform vec3 uSkyTop;
uniform vec3 uSkyHorizon;
uniform vec3 uHorizonBand;
uniform vec3 uMoonPos;
uniform float uMoonAlpha;
uniform vec3 uSunColor;
uniform vec3 uMoonColor;
uniform float uDayFactor;

in vec3 vDir;

${NOISE_GLSL}

void main() {
  vec3 dir = normalize(vDir);
  vec2 p = dir.xy / max(0.38, -dir.z);
  vec2 gap = p - vec2(0.27, 0.39);
  float drift = uTime * 0.018;
  vec2 cloudUv = p * vec2(4.3, 7.5) - vec2(drift, drift * 0.24);
  vec2 warp = vec2(fbm(cloudUv * 0.62), fbm(cloudUv * 0.68 + 12.0));
  float density = fbm(cloudUv + warp * 1.55);
  float detail = fbm(cloudUv * 2.8 + warp * 2.0);
  float hole = exp(-dot(gap * vec2(3.0, 5.0), gap * vec2(3.0, 5.0))) * 0.43;
  float cloud = smoothstep(0.22, 0.69, density + detail * 0.22 - hole);
  vec3 air = mix(uHorizonBand, uSkyHorizon * 1.35, smoothstep(-0.16, 0.32, dir.y));
  vec3 cloudDark = mix(uSkyTop * 0.59, uHorizonBand * 1.40, density * 0.65 + detail * 0.35);
  float light = exp(-length(gap * vec2(2.8, 3.8)) * 2.8);
  float edgeLight = max(density - fbm(cloudUv + warp * 1.55 + vec2(0.15, 0.18)), 0.0);
  vec3 litCloud = cloudDark + uSunColor * edgeLight * (0.33 + 2.0 * light);
  vec3 col = mix(air, litCloud, cloud * 0.94);
  col += uSunColor * light * (1.0 - cloud) * (0.44 + uDayFactor * 0.18);

  float below = max(0.0, -gap.y);
  float rayAngle = atan(gap.x, below + 0.02);
  float rays = pow(0.5 + 0.5 * cos(rayAngle * 12.5 + 2.6), 5.0) * 0.46
             + pow(0.5 + 0.5 * cos(rayAngle * 22.7 - 0.25), 8.0) * 0.18;
  float beam = smoothstep(0.0, 0.065, below) * exp(-below * 4.3 - abs(gap.x) * 2.7);
  float mist = exp(-abs(p.y - 0.045) * 4.4) * exp(-abs(p.x - 0.33) * 1.50);
  col += uSunColor * (rays * beam * (0.47 + detail * 0.35) + mist * 0.22);
  col += uMoonColor * pow(max(dot(dir, normalize(uMoonPos)), 0.0), 140.0) * uMoonAlpha * 0.07;
  col *= 0.978 + vnoise(p * 530.0) * 0.045;

  fragColor = vec4(col, 1.0);
}
`;

/* ------------------------------------------------------------------ */
/* 6. Fuji：鋸齒狀垂流積雪線富士山                                      */
/* ------------------------------------------------------------------ */

export const FUJI_VERTEX_SHADER = /* glsl */ `in vec3 position;
in vec3 normal;
in vec2 uv;
uniform mat4 modelMatrix;
uniform mat4 viewMatrix;
uniform mat4 projectionMatrix;

out vec3 vLocalPos;
out vec3 vWorldPos;
out vec3 vNormal;

void main() {
  vLocalPos = position;
  vWorldPos = (modelMatrix * vec4(position, 1.0)).xyz;
  vNormal = normalize(mat3(modelMatrix) * normal);
  gl_Position = projectionMatrix * (viewMatrix * modelMatrix) * vec4(position, 1.0);
}
`;

export const FUJI_FRAGMENT_SHADER = /* glsl */ `uniform vec3 cameraPosition;
out vec4 fragColor;

uniform vec3 uBodyColor;
uniform vec3 uSnowColor;
uniform float uSnowLine;
uniform float uHeight;
uniform vec3 uSunDir;
uniform vec3 uSunColor;
uniform vec3 uSkyColor;
uniform vec3 uFogColor;
uniform float uFogDensity;
uniform float uDayFactor;

in vec3 vLocalPos;
in vec3 vWorldPos;
in vec3 vNormal;

${NOISE_GLSL}

void main() {
  float h = clamp(vLocalPos.y / max(uHeight, 0.001), 0.0, 1.0);
  float az = atan(vLocalPos.x, vLocalPos.z);

  // 鋸齒狀垂流積雪線：方位角變化的不規則雪溝往下延伸
  float groove = fbm(vec2(az * 3.0, 0.0));
  float fingers = pow(fbm(vec2(az * 14.0, 0.0)), 2.0);
  float lineAdj = uSnowLine + (groove - 0.5) * 0.10 + fingers * 0.16;
  lineAdj += (vnoise(vec2(az * 40.0, h * 8.0)) - 0.5) * 0.015;
  float above = smoothstep(lineAdj - 0.02, lineAdj + 0.02, h);
  float dripZone = smoothstep(lineAdj - 0.30, lineAdj - 0.04, h)
                 * (1.0 - smoothstep(lineAdj - 0.04, lineAdj + 0.01, h));
  float fingerStrength = smoothstep(0.45, 0.75, fingers);
  float snowMask = clamp(above + dripZone * fingerStrength, 0.0, 1.0);

  // 山體：深普魯士藍 + 微弱大氣透視
  vec3 N = normalize(vNormal);
  vec3 L = normalize(uSunDir);
  vec3 body = uBodyColor * (0.55 + 0.45 * max(dot(N, L), 0.0) * uDayFactor);
  body += uSkyColor * 0.06;

  // 雪冠：反射天光 + 日照暖/冷色調
  vec3 snowCol = mix(uSnowColor * 0.72, uSnowColor, uDayFactor)
               + uSunColor * pow(max(dot(N, L), 0.0), 2.0) * 0.35 * uDayFactor
               + uSkyColor * 0.10;

  vec3 col = mix(body, snowCol, snowMask);

  float dist = length(cameraPosition - vWorldPos);
  float fog = clamp(smoothstep(60.0, 600.0, dist) * (0.35 + uFogDensity * 0.85), 0.0, 1.0);
  col = mix(col, uFogColor, fog);

  fragColor = vec4(col, 1.0);
}
`;

/* ------------------------------------------------------------------ */
/* 7. Rain：斜向暴風雨絲（Three.js LineSegments 使用）                   */
/*    uniforms：uRainColor（可調成受右上耶穌光微亮的暖灰）、uOpacity     */
/* ------------------------------------------------------------------ */

export const RAIN_VERTEX_SHADER = /* glsl */ `in vec3 position;
in vec3 normal;
in vec2 uv;
uniform mat4 modelMatrix;
uniform mat4 viewMatrix;
uniform mat4 projectionMatrix;

in float aAlpha;

out float vAlpha;

void main() {
  vAlpha = aAlpha;
  gl_Position = projectionMatrix * (viewMatrix * modelMatrix) * vec4(position, 1.0);
}
`;

export const RAIN_FRAGMENT_SHADER = /* glsl */ `uniform vec3 cameraPosition;
out vec4 fragColor;

uniform vec3 uRainColor;
uniform float uOpacity;

in float vAlpha;

void main() {
  fragColor = vec4(uRainColor, vAlpha * uOpacity);
}
`;
