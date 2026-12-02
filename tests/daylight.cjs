const assert = require('node:assert/strict');
const {test} = require('node:test');

test('daylight follows the local clock through noon, twilight and midnight', async () => {
  const {daylightAt} = await import('../uav-web/frontend/appearance-daylight.mjs');
  const at = (hour, minute = 0, second = 0) => daylightAt(new Date(2026, 0, 1, hour, minute, second));

  assert.ok(at(12).sun.alpha > 0 && at(12).moon.alpha === 0);
  assert.ok(at(0).moon.alpha > 0 && at(0).sun.alpha === 0);
  assert.ok(at(7, 15).sun.x < at(16, 45).sun.x);
  assert.ok(at(12).sun.y < at(7, 15).sun.y);
  assert.equal(at(23, 59, 59).sky, at(0).sky);
  assert.ok(at(5, 59, 59).moon.alpha < .001);
  assert.equal(at(6).sun.alpha, 0);
  assert.ok(at(18, 1).moon.alpha > 0);
  assert.equal(at(17, 59, 59).tint, at(18).tint);
  assert.ok(at(7, 15).shadow.direction > 0 && at(16, 45).shadow.direction < 0);
  assert.ok(at(7, 15).shadow.length > at(12).shadow.length);
  const utcNoon = new Date('2026-01-01T12:00:00Z');
  assert.deepEqual(daylightAt(utcNoon), at(utcNoon.getHours(), utcNoon.getMinutes()));
});
