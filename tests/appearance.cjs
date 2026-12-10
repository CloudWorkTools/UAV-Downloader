const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('uav-web/frontend/appearance.js', 'utf8');

function page(saved, blocked = false) {
  const listeners = new Map();
  const windowListeners = new Map();
  const events = [];
  const storage = new Map();
  if (saved !== undefined) storage.set('uav-interface-appearance', saved);
  const inputs = ['classic', 'new', 'workbench', 'wave'].map(value => ({
    value,
    checked: value === 'classic',
    addEventListener(type, handler) { this[type] = handler; },
  }));
  const document = {
    documentElement: {dataset: {}},
    querySelectorAll: () => inputs,
    addEventListener(type, handler) { listeners.set(type, handler); },
    dispatchEvent(event) { events.push(event.type); },
  };
  const localStorage = {
    getItem(key) { if (blocked) throw Error('blocked'); return storage.get(key) ?? null; },
    setItem(key, value) { if (blocked) throw Error('blocked'); storage.set(key, value); },
  };
  vm.runInNewContext(source, {
    document, localStorage, Event: class Event { constructor(type) { this.type = type; } },
    window: {addEventListener(type, handler) { windowListeners.set(type, handler); }},
  });
  listeners.get('DOMContentLoaded')();
  return {document, inputs, events, storage, windowListeners};
}

for (const saved of [undefined, 'invalid', 'classic']) {
  const state = page(saved);
  assert.equal(state.document.documentElement.dataset.ui, 'classic');
  assert.equal(state.inputs[0].checked, true);
  assert.deepEqual(state.events, []);
}
const state = page();
state.inputs[1].checked = true;
state.inputs[1].change();
assert.equal(state.document.documentElement.dataset.ui, 'new');
assert.equal(state.storage.get('uav-interface-appearance'), 'new');
assert.equal(state.inputs[0].checked, false);
assert.deepEqual(state.events, ['uav:appearance']);
state.inputs[1].change();
assert.deepEqual(state.events, ['uav:appearance']);
assert.equal(page('new').inputs[1].checked, true);
assert.equal(page('workbench').document.documentElement.dataset.ui, 'workbench');
state.inputs[3].checked = true;
state.inputs[3].change();
assert.equal(state.document.documentElement.dataset.appearance, 'wave');
assert.equal(state.document.documentElement.dataset.ui, 'new');
assert.equal(state.storage.get('uav-interface-appearance'), 'wave');
assert.equal(page('wave').inputs[3].checked, true);
state.inputs[1].checked = true;
state.inputs[1].change();
assert.equal(state.document.documentElement.dataset.appearance, 'new');
assert.equal(state.document.documentElement.dataset.ui, 'new');
assert.deepEqual(state.events, ['uav:appearance', 'uav:appearance', 'uav:appearance']);
state.windowListeners.get('storage')({key: 'uav-interface-appearance', newValue: 'classic'});
assert.equal(state.document.documentElement.dataset.ui, 'classic');
assert.equal(state.inputs[0].checked, true);
assert.deepEqual(state.events, ['uav:appearance', 'uav:appearance', 'uav:appearance', 'uav:appearance']);
const blocked = page('new', true);
blocked.inputs[1].checked = true;
blocked.inputs[1].change();
assert.equal(blocked.document.documentElement.dataset.ui, 'new');
assert.deepEqual(blocked.events, ['uav:appearance']);
console.log('appearance: PASS');
