// Delivery stamp semantics and the scene drop performance without a browser.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const html = fs.readFileSync('uav-web/frontend/index.html', 'utf8');
const script = html.slice(html.indexOf('    let currentSite'), html.lastIndexOf('  </script>'));
const elements = new Map();
const element = id => {
  if (!elements.has(id)) elements.set(id, {value: '', checked: false, disabled: false, hidden: false,
    dataset: {}, innerHTML: '', textContent: '',
    classList: {add() {}, remove() {}, toggle() {}, contains() { return false; }},
    querySelector() { return null; }, querySelectorAll() { return []; }, appendChild() {}});
  return elements.get(id);
};
const transferEvents = [];
const context = vm.createContext({
  document: {getElementById: element, createElement: () => ({}), querySelectorAll: () => [],
    documentElement: {toggleAttribute() {}}},
  window: {addEventListener() {}, location: {protocol: 'http:', host: 'localhost'},
    dispatchEvent: event => transferEvents.push(event.detail),
    formatStoragePath: value => String(value ?? '')},
  alert() {},
  createVideoSelection: () => ({toggle() {}, setVisible() {}}),
  createTaskSelection: () => ({setTasks() {}, has: () => false, toggle() {}, clearSelection() {},
    canAction: () => false, canCancel: () => false, update() {}}),
  fetch: async () => ({ok: true, json: async () => ({success: true, tasks: [], removed: 0})}),
});
context.CustomEvent = class { constructor(type, {detail}) { this.type = type; this.detail = detail; } };
vm.runInContext(fs.readFileSync('uav-web/frontend/queue-summary.js', 'utf8'), context);
vm.runInContext(fs.readFileSync('uav-web/frontend/nas-settings.js', 'utf8'), context);
context.NasSettings = context.window.NasSettings;
context.window.createQueueSummary = undefined;
vm.runInContext(script, context);

// Card mount points built like the real DOM: each rendered row owns the stateful
// nodes the in-place refresh writes — status badge+stamp, phase line, workflow, progress.
const container = element('tasks-container');
const cards = new Map();
let menuOpen = false;
let renderedHtml = '';
const makeNode = (innerHTML = '') => ({innerHTML, textContent: innerHTML, title: '', className: '',
  removed: false, contains() { return false; }, removeAttribute() {}, remove() { this.removed = true; }});
Object.defineProperty(container, 'innerHTML', {
  get: () => renderedHtml,
  set(value) {
    renderedHtml = value;
    cards.clear();
    const chunk = value.split('<div class="queue-task-row').slice(1);
    for (const part of chunk) {
      const id = part.match(/data-task-id="([^"]+)"/)?.[1];
      if (!id) continue;
      const statusContent = part.match(/<span class="task-status[^>]*">([\s\S]*)<details/)?.[1]?.replace(/<\/span>\s*$/, '') ?? '';
      const status = makeNode(statusContent);
      // The stamp lives inside the status region: its visibility derives from the region's
      // content, exactly like the real DOM rebuilds it on every in-place write.
      const stamp = {get hidden() { return !status.innerHTML.includes('task-delivered-stamp">已送達'); }};
      const phaseSlot = part.match(/<div class="task-phase-slot"([^>]*)>([\s\S]*?)<\/div>/);
      const phase = phaseSlot === undefined ? null : makeNode(phaseSlot[2]);
      const issueSlot = part.match(/<div class="task-issue-slot"([^>]*)>([\s\S]*?)<\/div>/);
      const issue = issueSlot === undefined ? null : Object.assign(makeNode(issueSlot[2]), {hidden: issueSlot[1].includes('hidden')});
      const titleMatch = part.match(/<h4([^>]*)>([^<]*)<\/h4>/);
      const title = Object.assign(makeNode(titleMatch?.[2] || ''), {title: /title="([^"]*)"/.exec(titleMatch?.[1] || '')?.[1] || ''});
      const infoButton = makeNode();
      const infoAttributes = Object.fromEntries([...part.matchAll(/(aria-label|title)="([^"]*)"/g)].map(match => [match[1], match[2]]));
      infoButton.getAttribute = name => infoAttributes[name] ?? null;
      infoButton.setAttribute = (name, value) => { infoAttributes[name] = value; };
      const infoPopup = makeNode(part.match(/class="task-info-popup[^"]*">([^<]*)<\/span>/)?.[1]);
      const workflow = part.includes('class="task-workflow') ? makeNode() : null;
      const progress = part.includes('<div class="task-progress">') ? makeNode() : null;
      const card = {stamp, status, phase, issue, title, infoButton, infoPopup, workflow, progress,
        insertAdjacentHTML() {},
        querySelector: selector => ({'.task-delivered-stamp': stamp, '.task-status': status,
          '.task-phase-slot': phase, '.task-issue-slot': issue, 'h4[title]': title,
          'button[title="下載資訊"]': infoButton, '.task-info-popup': infoPopup,
          '.task-workflow': workflow, '.task-progress': progress}[selector] ?? null)};
      cards.set(id, card);
    }
  },
});
container.querySelector = selector => {
  if (selector === 'details[open]') return menuOpen ? {} : null;
  const id = selector.startsWith('input[data-task-id="') ? selector.slice(20, -2) : null;
  const card = id === null ? null : cards.get(id);
  return card ? {closest: name => name === '.queue-task-row' ? card : null} : null;
};

let ws;
context.WebSocket = class { constructor() { ws = this; } };
context.setTimeout = () => {};
element('daemon-status-badge');
context.initWebSocket();

const receive = message => ws.onmessage({data: JSON.stringify(message)});
const last = () => {
  const {live, active, delivered} = transferEvents.at(-1);
  return {live, active, delivered: [...delivered]};
};
const stamps = () => (element('tasks-container').innerHTML.match(/task-delivered-stamp">已送達/g) || []).length;
const active = (id, phase = '下載影片片段') => ({task_id: id, name: id, status: 'downloading', phase});

// First packet never replays a drop, even when tasks are already completed.
receive({type: 'tasks', data: [{task_id: 'first', status: 'completed'}]});
assert.deepEqual(last(), {live: true, active: false, delivered: []});
assert.equal(stamps(), 1, 'An initial completed task shows the stamp without a performance');

// New IDs and duplicates never deliver: only known IDs flipping false→true play.
receive({type: 'tasks', data: [active('a')]});
assert.deepEqual(last(), {live: true, active: true, delivered: []});
receive({type: 'tasks', data: [active('a'), {task_id: 'late', status: 'completed'}]});
assert.deepEqual(last(), {live: true, active: true, delivered: []}, 'Newly seen completed IDs are not deliveries');
receive({type: 'tasks', data: [active('a'), {task_id: 'late', status: 'completed'}]});
assert.deepEqual(last().delivered, [], 'A repeated completed ID never replays');
receive({type: 'tasks', data: [{...active('a'), status: 'completed'}, {task_id: 'late', status: 'completed'}]});
assert.deepEqual(last(), {live: true, active: false, delivered: ['a']}, 'The known download flips false→true once');
receive({type: 'tasks', data: [{task_id: 'a', status: 'completed'}, {task_id: 'late', status: 'completed'}]});
assert.deepEqual(last().delivered, [], 'Re-renders never replay a delivered task');
assert.equal(stamps(), 2, 'Every card keeps its stamp across re-renders');

// A lone completed task with no other activity still delivers.
receive({type: 'tasks', data: [active('lone')]});
receive({type: 'tasks', data: [{task_id: 'lone', status: 'completed'}]});
assert.deepEqual(last(), {live: true, active: false, delivered: ['lone']}, 'Delivery works with no other active task');

// A removed ID is forgotten: it reappears stamped but silent, and a fresh cycle delivers again.
receive({type: 'tasks', data: [active('cycle'), active('cycle2')]});
receive({type: 'tasks', data: [{task_id: 'cycle', status: 'completed'}, active('cycle2')]});
assert.deepEqual(last().delivered, ['cycle']);
receive({type: 'tasks', data: [active('cycle2')]});
receive({type: 'tasks', data: [{task_id: 'cycle', status: 'completed'}, active('cycle2')]});
assert.deepEqual(last().delivered, [], 'A reappearing ID that was removed is unknown again: stamp only');
receive({type: 'tasks', data: [{task_id: 'cycle', status: 'completed'}, active('cycle2')]});
assert.deepEqual(last().delivered, [], 'The known completed ID still never replays');
receive({type: 'tasks', data: [active('cycle')]});
receive({type: 'tasks', data: [{task_id: 'cycle', status: 'completed'}]});
assert.deepEqual(last().delivered, ['cycle'], 'A fresh download of the reapplied ID delivers again');

// Same-batch completions play once.
receive({type: 'tasks', data: [active('batch')]});
receive({type: 'tasks', data: [{task_id: 'batch', status: 'completed'}, {task_id: 'sibling', status: 'completed'}]});
assert.deepEqual(last(), {live: true, active: false, delivered: ['batch']}, 'Only the known batch member delivers');

// NAS upload in progress: 100% progress with uploading is not delivered.
receive({type: 'tasks', data: [active('upload')]});
receive({type: 'tasks', data: [{task_id: 'upload', status: 'uploading', progress: 100}]});
assert.deepEqual(last(), {live: true, active: false, delivered: []});
assert.equal(cards.get('upload').stamp.hidden, true, 'Uploading is not delivered');
receive({type: 'tasks', data: [{task_id: 'upload', status: 'completed', progress: 100}]});
assert.deepEqual(last(), {live: true, active: false, delivered: ['upload']}, 'Completed only after NAS upload success delivers');

// Failed, cancelled, skipped and subtitles-only tasks never deliver.
const terminal = ['failed', 'cancelled', 'skipped'];
receive({type: 'tasks', data: [...terminal.map(id => ({task_id: id, status: id})), {task_id: 'subs', status: 'completed', subtitles_only: true}, active('normal')]});
assert.deepEqual(last().delivered, [], 'Terminal statuses and subtitles-only tasks are not deliveries');
assert.ok(terminal.every(id => cards.get(id).stamp.hidden), 'Terminal tasks carry no visible stamp');
assert.equal(cards.get('subs').stamp.hidden, true, 'Subtitles-only completion carries no stamp');
receive({type: 'tasks', data: [...terminal.map(id => ({task_id: id, status: id})), {task_id: 'subs', status: 'completed', subtitles_only: true}, active('normal')]});
assert.deepEqual(last().delivered, [], 'Repeated terminal packets never deliver');
receive({type: 'tasks', data: [active('normal')]});
receive({type: 'tasks', data: [{task_id: 'normal', status: 'completed'}]});
assert.deepEqual(last().delivered, ['normal']);

// Forced merge completes with 已下載 plus the delivery stamp.
receive({type: 'tasks', data: [active('forced', '合併影片片段')]});
receive({type: 'tasks', data: [{task_id: 'forced', status: 'completed', force_merged_file: '【強制合併】X.mp4'}]});
assert.deepEqual(last().delivered, ['forced']);
assert.match(element('tasks-container').innerHTML, /task-delivered-stamp">已送達/);

// Reconnect resets the comparison: a still-delivered task never replays.
receive({type: 'tasks', data: [active('after')]});
receive({type: 'tasks', data: [{task_id: 'after', status: 'completed'}]});
assert.deepEqual(last().delivered, ['after']);
receive({type: 'daemon_status', connected: false});
assert.deepEqual(last(), {live: false, active: false, delivered: []}, 'Offline is reported as not live');
receive({type: 'tasks', data: [{task_id: 'after', status: 'completed'}]});
assert.deepEqual(last().delivered, [], 'After reconnect the ID is unknown again: no replay');
receive({type: 'tasks', data: [active('after')]});
receive({type: 'tasks', data: [{task_id: 'after', status: 'completed'}]});
assert.deepEqual(last().delivered, ['after'], 'A fresh download of the same task delivers again');

// Socket close also resets delivery state.
receive({type: 'tasks', data: [active('closed')]});
ws.onclose();
assert.deepEqual(last(), {live: false, active: false, delivered: []});
receive({type: 'tasks', data: [{task_id: 'closed', status: 'completed'}]});
assert.deepEqual(last().delivered, [], 'A task completed across a reconnect is not a delivery');

// An open operations menu keeps its DOM and focus, but stamps still refresh in place.
receive({type: 'tasks', data: [active('menu')]});
assert.equal(cards.get('menu').stamp.hidden, true);
menuOpen = true;
const htmlBefore = element('tasks-container').innerHTML;
receive({type: 'tasks', data: [{task_id: 'menu', status: 'completed'}]});
assert.deepEqual(last(), {live: true, active: false, delivered: ['menu']});
assert.equal(cards.get('menu').stamp.hidden, false, 'The stamp refreshes while the menu stays open');
assert.equal(element('tasks-container').innerHTML, htmlBefore, 'No full redraw replaces the open menu');

// A task that completes while the menu is open but has no DOM card never performs;
// closing the menu re-renders it with its static stamp, and the drop never replays.
menuOpen = false;
receive({type: 'tasks', data: [active('menuA')]});
menuOpen = true;
receive({type: 'tasks', data: [active('menuA'), active('menuB')]});
assert.equal(cards.has('menuB'), false, 'The card seen only behind the open menu is never drawn');
receive({type: 'tasks', data: [{task_id: 'menuA', status: 'completed'}, {task_id: 'menuB', status: 'completed'}]});
assert.deepEqual(last().delivered, ['menuA'], 'Only the completion with a DOM card performs');
assert.equal(cards.get('menuA').stamp.hidden, false, 'The existing card stamps immediately');
menuOpen = false;
receive({type: 'tasks', data: [{task_id: 'menuA', status: 'completed'}, {task_id: 'menuB', status: 'completed'}]});
assert.deepEqual(last().delivered, [], 'The re-render never replays a delivery');
assert.equal(cards.has('menuB'), true, 'Closing the menu draws the pending card');
assert.equal(cards.get('menuB').stamp.hidden, false, 'The drawn card carries its static stamp');

// The whole stateful region follows the snapshot while the menu is open: badge,
// phase, workflow and progress refresh in place and the container markup never redraws.
receive({type: 'tasks', data: [{task_id: 'sync', status: 'downloading', phase: '下載影片片段',
  progress: 30, total_segments: 10, downloaded_segments: 3, speed_formatted: '5 MB/s'}]});
const syncCard = cards.get('sync');
assert.match(syncCard.status.innerHTML, /下載中 \(5 MB\/s\)/, 'The drawn card shows its download state');
assert.match(syncCard.phase.innerHTML, /task-phase[^>]*>下載影片片段<\/p>/);
assert.equal(syncCard.progress.removed, false, 'A segmented download draws its progress bar');
menuOpen = true;
const htmlBeforeSync = element('tasks-container').innerHTML;
receive({type: 'tasks', data: [{task_id: 'sync', status: 'completed', phase: '', progress: 100,
  total_segments: 10, downloaded_segments: 10, speed_formatted: '0 B/s'}]});
assert.deepEqual(last(), {live: true, active: false, delivered: ['sync']});
assert.equal(syncCard.stamp.hidden, false, 'Delivered syncs with the completed badge');
assert.match(syncCard.status.innerHTML, /已完成/);
assert.doesNotMatch(syncCard.status.innerHTML, /下載中/, 'The download badge is replaced in place');
assert.equal(syncCard.phase.innerHTML, '', 'The stale phase line disappears');
assert.equal(syncCard.progress.removed, true, 'The stale progress bar disappears');
assert.match(syncCard.workflow.outerHTML, /完成/);
assert.equal(element('tasks-container').innerHTML, htmlBeforeSync, 'No full redraw replaces the open menu');
menuOpen = false;
receive({type: 'tasks', data: [{task_id: 'sync', status: 'completed'}]});
assert.match(cards.get('sync').status.innerHTML, /已完成/, 'The closing redraw keeps the completed badge');

// The open menu replaces its fixed phase slot even when no phase existed before.
const phaseStates = [
  {task_id: 'phase-transition', name: 'phase-transition', status: 'pending'},
  {task_id: 'error-retry', name: 'error-retry', status: 'uploading'},
];
receive({type: 'tasks', data: phaseStates});
menuOpen = true;
assert.equal(cards.get('phase-transition').phase.innerHTML, '');
assert.equal(cards.get('error-retry').phase.innerHTML, '');

receive({type: 'tasks', data: [
  {task_id: 'phase-transition', name: 'phase-transition', status: 'downloading', phase: '下載影片片段'},
  {task_id: 'error-retry', name: 'error-retry', status: 'uploading', phase: '傳送到 NAS'},
]});
assert.match(cards.get('phase-transition').phase.innerHTML, /task-phase[^>]*>下載影片片段<\/p>/);
assert.doesNotMatch(cards.get('phase-transition').phase.innerHTML, /role="alert"/);
assert.match(cards.get('error-retry').phase.innerHTML, /task-phase[^>]*>傳送到 NAS<\/p>/);

receive({type: 'tasks', data: [
  {task_id: 'phase-transition', name: 'phase-transition', status: 'downloading', phase: '下載影片片段'},
  {task_id: 'error-retry', name: 'error-retry', status: 'failed', error: '<script>alert(1)</script>'},
]});
assert.match(cards.get('error-retry').phase.innerHTML, /role="alert"/);
assert.match(cards.get('error-retry').phase.innerHTML, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
assert.doesNotMatch(cards.get('error-retry').phase.innerHTML, /<script>/);

receive({type: 'tasks', data: [
  {task_id: 'phase-transition', name: 'phase-transition', status: 'downloading', phase: '合併影片片段'},
  {task_id: 'error-retry', name: 'error-retry', status: 'uploading', phase: '傳送到 NAS'},
]});
assert.match(cards.get('phase-transition').phase.innerHTML, /task-phase[^>]*>合併影片片段<\/p>/);
assert.match(cards.get('error-retry').phase.innerHTML, /task-phase[^>]*>傳送到 NAS<\/p>/);
assert.doesNotMatch(cards.get('error-retry').phase.innerHTML, /role="alert"/);
assert.equal(element('tasks-container').innerHTML.includes('<details'), true, 'The open menu DOM remains');
menuOpen = false;
receive({type: 'tasks', data: phaseStates});

// Two adjacent old states must clear the stale capacity promise while their menus stay open.
const waitingTask = {task_id:'waiting', name:'等待任務', status:'pending', phase:'等待暫存空間：空間不足',
  url:'https://example.test/waiting', staging_dir:'/staging/waiting'};
receive({type:'tasks', data:[
  {...waitingTask, task_id:'waiting-a'},
  {...waitingTask, task_id:'waiting-b', name:'第二筆等待任務'},
]});
const waitingCard = cards.get('waiting-a');
assert.match(waitingCard.issue.innerHTML, /空間足夠時會自動繼續/);
assert.match(waitingCard.infoPopup.textContent, /階段：等待暫存空間/);
menuOpen = true;
const openIssueHtml = element('tasks-container').innerHTML;
receive({type:'tasks', data:[
  {...waitingTask, task_id:'waiting-a', status:'downloading', phase:'下載影片片段'},
  {...waitingTask, task_id:'waiting-b', status:'downloading', phase:'下載影片片段'},
]});
assert.equal(cards.get('waiting-a').issue.innerHTML, '', 'The first waiting banner clears when download starts');
assert.equal(cards.get('waiting-a').issue.hidden, true, 'The empty issue slot is hidden');
assert.equal(cards.get('waiting-b').issue.innerHTML, '', 'The adjacent waiting banner also clears');
assert.equal(cards.get('waiting-b').issue.hidden, true);
assert.match(cards.get('waiting-a').infoPopup.textContent, /階段：下載影片片段/);
assert.doesNotMatch(cards.get('waiting-a').infoPopup.textContent, /等待暫存空間/);
assert.equal(waitingCard.infoButton.getAttribute('aria-label'), waitingCard.infoPopup.textContent);
assert.equal(waitingCard.title.title, waitingCard.infoPopup.textContent);
assert.equal(element('tasks-container').innerHTML, openIssueHtml, 'The open menu DOM is not replaced');
menuOpen = false;

console.log('Delivery stamp: PASS');
