const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const elements = new Map();
const form = {};
const element = id => {
  if (!elements.has(id)) elements.set(id, {
    textContent: '',
    classList: {toggle() {}},
    querySelector: () => form,
    setAttribute() {},
    removeAttribute() {},
    focus() {},
    showModal() { this.open = true; },
    close() { this.open = false; this.onclose?.(); },
  });
  return elements.get(id);
};
const requests = [];
let interruption = 403;
const ok = data => ({ok: true, json: async () => data});
const failure = (status, error) => ({ok: false, status, json: async () => ({error})});
const context = vm.createContext({
  window: {location: {protocol: 'https:'}, formatStoragePath: path => path},
  document: {getElementById: id => element(id), querySelectorAll: () => []},
  async fetch(path, options) {
    const data = JSON.parse(options.body);
    requests.push({path, ...data});
    if (path.endsWith('/preview')) {
      if (data.task_id === 'missing') return failure(400, '找不到成品');
      return ok({id: data.task_id, token: 'preview-token', path: '/nas/' + data.task_id + '.mp4',
        sidecars: [data.task_id + '.srt'], recycle_supported: true});
    }
    if (path.endsWith('/login')) return ok({session: 'nas-session', expires_in: 900});
    assert.equal(data.session, 'nas-session');
    assert.equal(data.token, 'preview-token');
    if (data.task_id === 'changed') return failure(400, '影片已變更，請重新預覽');
    if (data.task_id === 'interrupted') {
      if (interruption === 403) return failure(403, '工作階段已過期');
      throw Error('connection lost');
    }
    assert.equal(data.task_id, 'first');
    return ok({success: true});
  },
});
for (const script of ['duplicates', 'task-selection']) {
  vm.runInContext(fs.readFileSync('uav-web/frontend/' + script + '.js', 'utf8'), context);
}

(async () => {
  const tasks = ['first', 'changed', 'interrupted', 'remaining', 'missing', 'ineligible', 'outside'].map(task_id =>
    ({task_id, name: task_id, can_delete_output: task_id !== 'ineligible'}));
  let report;
  const selection = context.window.createTaskSelection({deleteCompletedDownload: chosen =>
    context.window.duplicates.deleteTasks(chosen, result => {
      report = result;
      selection.setTasks(tasks.filter(task => !result.deleted.includes(task.task_id)));
      return '';
    })
  });
  const submit = () => form.onsubmit({preventDefault() {}});
  const cancel = () => element('duplicate-confirm-cancel').onclick();
  const detail = element('duplicate-confirm-detail');
  selection.setTasks(tasks);
  selection.toggleAll();
  selection.setTasks(tasks, tasks.slice(0, -1));
  await selection.deleteSelected();
  assert.match(detail.textContent, /可完整刪除 4 項｜略過 2 項/);
  assert.match(detail.textContent, /\/nas\/first\.mp4\n專屬附檔：first\.srt/);
  assert.match(detail.textContent, /missing：找不到成品/);
  assert.match(detail.textContent, /ineligible：目前不符合/);
  assert.ok(requests.every(request => request.path.endsWith('/preview') && request.task_id !== 'outside'));
  cancel();
  assert.equal(report, undefined);

  requests.length = 0;
  await selection.deleteSelected();
  await submit();
  assert.deepEqual(requests.filter(request => request.path.endsWith('/task-delete')).map(request => request.task_id),
    ['first', 'changed', 'interrupted']);
  assert.equal(requests.filter(request => request.path.endsWith('/login')).length, 1);
  assert.match(detail.textContent, /已完整刪除 1 項、失敗 2 項、結果未確認 0 項、未執行 1 項、預覽略過 2 項/);
  assert.equal(selection.has('first'), false);
  for (const id of ['changed', 'interrupted', 'remaining', 'missing', 'ineligible', 'outside']) {
    assert.equal(selection.has(id), true);
  }
  await submit();
  assert.equal(requests.filter(request => request.path.endsWith('/task-delete')).length, 3, 'Closing the result must never retry');
  cancel();

  interruption = 'network';
  requests.length = 0;
  selection.setTasks(tasks, tasks.filter(task => ['interrupted', 'remaining'].includes(task.task_id)));
  await selection.deleteSelected();
  await submit();
  assert.equal(requests.filter(request => request.path.endsWith('/login')).length, 1, 'A 403 clears the session');
  assert.equal(requests.filter(request => request.path.endsWith('/task-delete')).length, 1);
  assert.equal(report.refresh, true);
  assert.match(detail.textContent, /失敗 0 項、結果未確認 1 項、未執行 1 項/);
  assert.equal(selection.has('interrupted'), true);
  assert.equal(selection.has('remaining'), true);
  console.log('Complete deletion previews, filter scope, session expiry and uncertain responses: PASS');
})().catch(error => { console.error(error); process.exitCode = 1; });
