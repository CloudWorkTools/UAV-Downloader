const assert = require('node:assert/strict');

(async () => {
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
assert.equal(daylightAt(new Date('2026-01-01T12:00:00Z')).sky,
  at(new Date('2026-01-01T12:00:00Z').getHours()).sky);

})().catch(error => { console.error(error); process.exitCode = 1; });
