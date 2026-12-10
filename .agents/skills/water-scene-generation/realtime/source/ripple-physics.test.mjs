import assert from 'node:assert/strict';
import test from 'node:test';
import { createWaterInteractions, OCEAN_WIND } from './water-interactions.mjs';
import { RIPPLE_BANDS, RIPPLE_DURATION, rippleHeightAt } from './ripple-physics.mjs';
import { createBoatBuoyancy, GRAVITY, oceanHeightAt, updateBoatBuoyancy } from './wave-physics.mjs';

test('點水波包依深水重力色散傳播並消散', () => {
  for (const { k, omega, groupSpeed } of RIPPLE_BANDS) {
    assert.ok(Math.abs(omega * omega - GRAVITY * k) < 1e-12);
    assert.equal(groupSpeed, 0.5 * omega / k);
  }
  assert.ok(RIPPLE_BANDS[0].groupSpeed > RIPPLE_BANDS.at(-1).groupSpeed);

  const radial = Array.from({ length: 100 }, (_, i) => rippleHeightAt(i * 0.02, 0.33));
  const crests = radial.filter((height, i) => height > 0.007 && height > radial[i - 1] && height > radial[i + 1]);
  assert.ok(crests.length >= 2);
  assert.ok(radial.some(height => height < -0.02));
  assert.equal(rippleHeightAt(1, -0.1), 0);
  assert.equal(rippleHeightAt(1, RIPPLE_DURATION), 0);
  assert.equal(rippleHeightAt(8, 0.6), 0);
});

test('浮力與點水取樣共用位移後的波高', () => {
  const time = { value: 0 };
  const water = createWaterInteractions(time);
  water.ripple(-0.8, -9.25);
  time.value = 0.42;
  const x = 0, z = -9.5;
  const expected = oceanHeightAt(x, z, time.value, OCEAN_WIND)
    + rippleHeightAt(Math.hypot(x + 0.8, z + 9.25), time.value);
  assert.equal(water.heightAt(x, z), expected);

  const boat = createBoatBuoyancy(x, z, 0.3);
  const calm = { ...boat };
  for (let i = 0; i < 45; i++) {
    time.value = i / 60;
    updateBoatBuoyancy(boat, time.value, OCEAN_WIND, 1 / 60, water.heightAt);
    updateBoatBuoyancy(calm, time.value, OCEAN_WIND, 1 / 60);
  }
  assert.ok(Math.abs(boat.roll - calm.roll) > 0.001);
  assert.equal(water.heightAt(x, z, RIPPLE_DURATION), oceanHeightAt(x, z, RIPPLE_DURATION, OCEAN_WIND));
});
