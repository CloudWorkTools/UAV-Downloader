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
  const media = {matches: false, addEventListener(name, fn) { events.resize = fn; }};
  function element(id) {
    const item = {id, parentElement: null, hidden: false,
      before(slot) { slot.element = this; original.push(this); },
      matches() { return this.open || false; },
      hidePopover() { this.open = false; },
      setAttribute(name) { this[name] = true; },
      removeAttribute(name) { this[name] = false; },
      classList: {toggle(name, enabled) { item[name] = enabled; }}
    };
    nodes.set(id, item);
    return item;
  }
  for (const id of ['tab-browse', 'browse-options', 'browse-options-trigger', 'browse-source-select', 'category-select', 'category-sidebar', 'uav-scene-season', 'search-hint', 'select-page-button']) element(id);
  for (const id of ['browse-source-select', 'category-select', 'uav-scene-season']) nodes.get(id).parentElement = element(id + '-label');
  const layout = {querySelector(selector) {
    assert.equal(selector, '.browse-content');
    return {before(item) { item.location = 'sidebar-before-results'; }};
  }};
  nodes.get('tab-browse').querySelector = () => layout;
  nodes.get('browse-options').append = item => { item.location = 'popover'; popover.push(item); };
  const cardPanel = element('video-details-0');
  cardPanel.hasAttribute = name => Boolean(cardPanel[name]);
  cardPanel.toggleAttribute = (name, active) => { cardPanel[name] = active; };
  const document = {documentElement: root, getElementById: id => nodes.get(id),
    querySelectorAll(selector) { assert.equal(selector, '#video-grid .video-details'); return [cardPanel]; },
    createComment: () => ({after(item) { item.location = 'original'; }}),
    addEventListener: (name, fn) => { events[name] = fn; }};
  const window = {matchMedia: () => media, addEventListener: (name, fn) => { if (name === 'DOMContentLoaded') fn(); }};
  function HTMLElement() {}
  if (supported) HTMLElement.prototype.popover = null;
  vm.runInNewContext(html.slice(start, end), {document, window, HTMLElement});
  assert.equal(nodes.get('tab-browse')['browse-compact'], supported);
  assert.equal(nodes.get('browse-options-trigger').hidden, !supported);
  assert.equal(popover.length, supported ? 6 : 0);
  assert.equal(cardPanel.popover, supported);
  const panel = nodes.get('browse-options');
  const selected = nodes.get('category-select');
  selected.value = 'selected';
  panel.open = supported;
  media.matches = true;
  events.resize();
  assert.equal(nodes.get('tab-browse')['browse-side-options'], supported);
  assert.equal(panel.location, supported ? 'sidebar-before-results' : 'original');
  assert.equal(panel.popover, !supported);
  assert.equal(panel.open, false);
  assert.equal(selected.value, 'selected');
  media.matches = false;
  events.resize();
  assert.equal(panel.location, 'original');
  assert.equal(panel.popover, true);
  assert.equal(nodes.get('browse-options-trigger').hidden, !supported);
  media.matches = true;
  events.resize();
  cardPanel.open = supported;
  root.dataset.ui = 'classic';
  events['uav:appearance']();
  assert.equal(cardPanel.popover, false);
  assert.equal(cardPanel.open, false);
  assert(original.every(item => item.location === 'original'));
  assert(nodes.get('browse-options-trigger').hidden);
  assert.equal(panel.location, 'original');
  assert.equal(panel.popover, true);
  assert.equal(selected.value, 'selected');
  root.dataset.ui = 'new';
  events['uav:appearance']();
  assert.equal(nodes.get('tab-browse')['browse-compact'], supported);
  assert.equal(cardPanel.popover, supported);
}
run(true);
run(false);
console.log('browse options: PASS');
