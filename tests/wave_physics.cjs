// wave-physics 模組驗證（CommonJS，dynamic import ESM）。
'use strict';

const assert = require('node:assert');

(async () => {
  const mod = await import('../uav-web/frontend/wave-physics.mjs');
  const {
    GRAVITY,
    WAVE_COMPONENTS,
    windField,
    sampleOcean,
    oceanHeightAt,
    evaluateGreatWave,
    createBoatBuoyancy,
    updateBoatBuoyancy,
  } = mod;

  assert.strictEqual(GRAVITY, 9.81);

  // 1.  six 組波，每組欄位齊備且 k/omega 符合深水色散。
  assert.ok(Array.isArray(WAVE_COMPONENTS), 'WAVE_COMPONENTS 應為陣列');
  assert.strictEqual(WAVE_COMPONENTS.length, 6, '應有 6 組波');
  for (const c of WAVE_COMPONENTS) {
    for (const key of ['dirX', 'dirZ', 'wavelength', 'steepness', 'amplitude', 'phase', 'k', 'omega']) {
      assert.ok(Number.isFinite(c[key]), `波組欄位 ${key} 應為有限數值`);
    }
    assert.ok(Math.abs(c.k - (2 * Math.PI) / c.wavelength) < 1e-12);
    assert.ok(Math.abs(c.omega - Math.sqrt(GRAVITY * c.k)) < 1e-12);
  }

  // 2. windField：有限數值、speed >= 0、gust ∈ [0,1.5]，boost 1.45 速度快於 boost 1。
  for (let i = 0; i < 25; i++) {
    const x = i * 3.7;
    const z = -i * 2.3;
    const t = i * 0.77;
    const w1 = windField(x, z, t, 1);
    const w2 = windField(x, z, t, 1.45);
    for (const w of [w1, w2]) {
      for (const key of ['vx', 'vz', 'speed', 'gust']) {
        assert.ok(Number.isFinite(w[key]), `windField ${key} 應為有限數值`);
      }
      assert.ok(w.speed >= 0, 'speed 應 >= 0');
      assert.ok(w.gust >= 0 && w.gust <= 1.5, 'gust 應在 [0, 1.5]');
    }
    assert.ok(w2.speed > w1.speed, 'boost=1.45 的 speed 應大於 boost=1');
  }

  // 3. sampleOcean：有限座標、單位法線且 ny > 0、foam ∈ [0,1]。
  for (let i = 0; i < 200; i++) {
    const x = (i % 20) * 4.1 - 40;
    const z = Math.floor(i / 20) * 5.3 - 25;
    const t = i * 0.21;
    const s = sampleOcean(x, z, t);
    assert.ok(Number.isFinite(s.x) && Number.isFinite(s.y) && Number.isFinite(s.z), '座標應有限');
    const n = s.normal;
    const len = Math.hypot(n.x, n.y, n.z);
    assert.ok(Math.abs(len - 1) < 1e-4, `法線長度應為 1（實際 ${len}）`);
    assert.ok(n.y > 0, 'normal.y 應 > 0');
    assert.ok(s.foam >= 0 && s.foam <= 1, 'foam 應在 [0, 1]');
    assert.ok(Number.isFinite(s.steepness), 'steepness 應有限');
    const wind = windField(x, z, t, 1.45);
    const displaced = sampleOcean(x, z, t, wind);
    assert.ok(Math.abs(oceanHeightAt(displaced.x, displaced.z, t, wind) - displaced.y) < 0.015,
      '船底取樣應讀到同一個已位移的海面高度');
  }

  // 4. evaluateGreatWave：無 NaN、最高點 y > 7、浪頂 isCrest === true。
  let maxY = -Infinity;
  for (let i = 0; i <= 40; i++) {
    for (let j = 0; j <= 24; j++) {
      const u = i / 40;
      const v = j / 24;
      const g = evaluateGreatWave(u, v, i * 0.13 + j * 0.37);
      for (const key of ['x', 'y', 'z', 'nx', 'ny', 'nz', 'foam']) {
        assert.ok(Number.isFinite(g[key]), `evaluateGreatWave ${key} 不可為 NaN/Infinity`);
      }
      assert.ok(Math.abs(Math.hypot(g.nx, g.ny, g.nz) - 1) < 1e-3, '巨浪法線應為單位向量');
      assert.ok(g.foam >= 0 && g.foam <= 1, '巨浪 foam 應在 [0, 1]');
      assert.ok(g.x >= -18 && g.x <= 4, `主浪超出構圖範圍（x=${g.x}）`);
      assert.ok(g.z >= -4.5 && g.z <= 6.5, `z 應落在 [-4, 6] 附近（實際 ${g.z}）`);
      assert.strictEqual(g.isCrest, v > 0.82, 'isCrest 應為 v > 0.82');
      maxY = Math.max(maxY, g.y);
    }
  }
  assert.ok(maxY > 10, `最高點 y 應 > 10（實際 ${maxY}）`);
  const lip = evaluateGreatWave(1, 0.9, 0);
  const ridge = evaluateGreatWave(1 / 3, 1, 0);
  const barrel = evaluateGreatWave(0.57, 0, 0);
  assert.ok(lip.x > barrel.x + 2 && lip.y < ridge.y - 3, '浪唇向前伸出，再往下翻捲');
  assert.strictEqual(evaluateGreatWave(0.5, 0.9, 1.234).isCrest, true, '浪頂 isCrest 應為 true');

  // 5. updateBoatBuoyancy：120 步連續模擬後 y/pitch/roll 有限且穩定不發散。
  const state = createBoatBuoyancy(0, 0, 0.6);
  assert.strictEqual(state.length, 5.2);
  assert.strictEqual(state.width, 1.2);
  const prev = { y: 0, pitch: 0, roll: 0 };
  let maxJump = 0;
  for (let step = 0; step < 120; step++) {
    const t = step * 0.05;
    const wind = {
      speed: 1 + Math.sin(step * 0.3) * 0.8,
      gust: 0.3 + 0.4 * (0.5 + 0.5 * Math.sin(step * 0.17)),
    };
    updateBoatBuoyancy(state, t, wind, 0.016);
    for (const key of ['y', 'vy', 'pitch', 'vPitch', 'roll', 'vRoll']) {
      assert.ok(Number.isFinite(state[key]), `${key} 應為有限數值`);
    }
    for (const key of ['y', 'pitch', 'roll']) {
      assert.ok(Math.abs(state[key]) < 8, `${key} 不得發散（實際 ${state[key]}）`);
      maxJump = Math.max(maxJump, Math.abs(state[key] - prev[key]));
      prev[key] = state[key];
    }
  }
  assert.ok(maxJump < 1.2, `相鄰步變化應有界（實際最大 ${maxJump}）`);

  console.log('wave_physics: PASS');
})().catch((err) => {
  console.error('wave_physics: FAIL');
  console.error(err);
  process.exit(1);
});
