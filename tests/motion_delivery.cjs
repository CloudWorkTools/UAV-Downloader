const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

// Replace both renderer imports with recording scenes.
(async () => {
  const {daylightAt, seasonAt} = await import('../uav-web/frontend/appearance-daylight.mjs');
  const source = fs.readFileSync('uav-web/frontend/appearance-motion.mjs', 'utf8')
    .replace("import { daylightAt, seasonAt } from './appearance-daylight.mjs';\n", '')
    .replace("await import('./appearance-landscape.mjs')", "await globalThis.__loadScene('landscape')")
    .replace("await import('./vendor/storm-scene.mjs')", "await globalThis.__loadScene('storm')");

  const calls = [];
  const loaded = [];
  const scene = {
    icon: 'data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==',
    carrier: null,
    mount() { calls.push('mount'); },
    start() { calls.push('start'); },
    stop() { calls.push('stop'); },
    setSeason() {},
    setDaylight() {},
    setDownloading(value) { calls.push(`setDownloading:${value}`); },
    deliver() { calls.push('deliver'); },
    stopDelivery() { calls.push('stopDelivery'); },
    destroy() { calls.push('destroy'); },
  };

  const handlers = {window: {}, document: {}, reduced: {}, toggle: {}};
  const reduced = {matches: false, addEventListener(type, fn) { handlers.reduced[type] = fn; }};
  const root = {
    dataset: {ui: 'new', appearance: 'new'},
    style: {setProperty() {}, removeProperty() {}},
    setAttribute() {}, removeAttribute() {},
  };
  const document = {
    documentElement: root,
    hidden: false,
    getElementById: id => id === 'uav-motion-toggle'
      ? {disabled: false, hidden: true, textContent: '', addEventListener(type, fn) { handlers.toggle[type] = fn; }}
      : null,
    addEventListener(type, fn) { handlers.document[type] = fn; },
  };
  const context = vm.createContext({
    document,
    window: {addEventListener(type, fn) { handlers.window[type] = fn; }},
    matchMedia: () => reduced,
    localStorage: {getItem: () => null, setItem() {}},
    setInterval: () => 1, clearInterval() {},
    console,
    daylightAt, seasonAt,
    __loadScene: async name => {
      loaded.push(name);
      return {createScene: async () => scene};
    },
  });
  context.globalThis = context;
  vm.runInContext(source, context);
  await new Promise(resolve => setImmediate(resolve));

  const send = detail => handlers.window['uav:video-transfer']({detail});
  const reset = () => { calls.length = 0; };
  assert.deepEqual(calls, ['mount', 'setDownloading:false', 'start', 'setDownloading:false'],
    'Scene boots running with the current download state');
  reset();

  // A live completion delivers once.
  send({live: true, active: false, delivered: ['a']});
  assert.deepEqual(calls, ['setDownloading:false', 'deliver']);
  reset();

  // Disconnect cancels the performance and redraws, without a drop.
  send({live: false, active: false, delivered: []});
  assert.deepEqual(calls, ['stopDelivery', 'setDownloading:false'], 'Offline stops the delivery and updates the courier');
  reset();

  // While paused, completions are silent; resume re-reads state and never replays.
  handlers.toggle.click();
  assert.deepEqual(calls, ['stopDelivery', 'setDownloading:false', 'stop'], 'Pause stops any delivery and tucks the idle courier');
  reset();
  send({live: true, active: true, delivered: ['b']});
  assert.deepEqual(calls, ['setDownloading:false'], 'Paused scene drops nothing');
  reset();
  handlers.toggle.click();
  assert.deepEqual(calls, ['start', 'setDownloading:true'], 'Resume re-reads state without replaying the drop');
  reset();

  // A hidden tab stops the scene; returning does not backfill.
  document.hidden = true;
  handlers.document.visibilitychange();
  assert.deepEqual(calls, ['stopDelivery', 'setDownloading:false', 'stop'], 'Hidden tab stops any delivery and tucks the idle courier');
  reset();
  send({live: true, active: true, delivered: ['c']});
  assert.deepEqual(calls, ['setDownloading:false'], 'Hidden scene drops nothing');
  reset();
  document.hidden = false;
  handlers.document.visibilitychange();
  assert.deepEqual(calls, ['start', 'setDownloading:true'], 'Returning to the tab never replays a missed drop');
  reset();

  // Reduced motion keeps the scene still and delivery-free.
  reduced.matches = true;
  handlers.reduced.change();
  assert.deepEqual(calls, ['stopDelivery', 'setDownloading:false', 'stop'], 'Reduced motion stops any delivery and tucks the idle courier');
  reset();
  send({live: true, active: true, delivered: ['d']});
  assert.deepEqual(calls, ['setDownloading:false'], 'Reduced motion drops nothing');
  reset();

  // An offline packet while everything is already stopped stays silent but still cancels.
  send({live: false, active: false, delivered: []});
  assert.deepEqual(calls, ['stopDelivery', 'setDownloading:false']);
  assert.deepEqual(loaded, ['landscape']);
  reset();

  root.dataset.appearance = 'workbench';
  root.dataset.ui = 'workbench';
  await handlers.document['uav:appearance']();
  assert.deepEqual(loaded, ['landscape', 'storm']);
  assert.equal(calls[0], 'destroy');
  reduced.matches = false;
  handlers.reduced.change();
  reset();
  send({live: true, active: true, delivered: ['e']});
  assert.deepEqual(calls, ['setDownloading:true', 'deliver']);

  console.log('Motion delivery: PASS');
})().catch(error => { console.error(error); process.exit(1); });
