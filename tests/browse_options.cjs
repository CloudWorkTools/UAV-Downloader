const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync('uav-web/frontend/index.html', 'utf8');
const start = html.indexOf("    window.addEventListener('DOMContentLoaded', () => {\n      const browseTab");
const end = html.indexOf('\n    // Init', start);
assert(start >= 0 && end > start);
function run(supported) {
  const nodes = new Map();
  const original = [];
  const popover = [];
  const events = {};
  const root = {dataset: {ui: 'new'}};
  function element(id) {
    const item = {id, parentElement: null, hidden: false,
      before(slot) { slot.element = this; original.push(this); },
      matches() { return false; },
      classList: {toggle(name, enabled) { item[name] = enabled; }}
    };
    nodes.set(id, item);
    return item;
  }
  for (const id of ['tab-browse', 'browse-options', 'browse-options-trigger', 'browse-source-select', 'category-select', 'category-sidebar', 'uav-scene-season', 'search-hint', 'select-page-button']) element(id);
  for (const id of ['browse-source-select', 'category-select', 'uav-scene-season']) nodes.get(id).parentElement = element(id + '-label');
  nodes.get('browse-options').append = item => { item.location = 'popover'; popover.push(item); };
  const document = {documentElement: root, getElementById: id => nodes.get(id),
    createComment: () => ({after(item) { item.location = 'original'; }}),
    addEventListener: (name, fn) => { events[name] = fn; }};
  const window = {addEventListener: (name, fn) => { if (name === 'DOMContentLoaded') fn(); }};
  function HTMLElement() {}
  if (supported) HTMLElement.prototype.popover = null;
  vm.runInNewContext(html.slice(start, end), {document, window, HTMLElement});
  assert.equal(nodes.get('tab-browse')['browse-compact'], supported);
  assert.equal(nodes.get('browse-options-trigger').hidden, !supported);
  assert.equal(popover.length, supported ? 6 : 0);
  root.dataset.ui = 'classic';
  events['uav:appearance']();
  assert(original.every(item => item.location === 'original'));
  assert(nodes.get('browse-options-trigger').hidden);
  root.dataset.ui = 'new';
  events['uav:appearance']();
  assert.equal(nodes.get('tab-browse')['browse-compact'], supported);
}
run(true);
run(false);
console.log('browse options: PASS');
