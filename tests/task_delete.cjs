const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const elements = new Map();
const form = {};
const createElement = () => ({
  textContent: '',
  value: '',
  children: [],
  classList: {toggle() {}},
  querySelector: () => form,
  setAttribute() {},
  toggleAttribute() {},
  replaceChildren(...children) { this.children = children; },
  append(...children) { this.children.push(...children); },
  removeAttribute() {},
  getBoundingClientRect: () => ({bottom: 0}),
  focus() {},
  scrollIntoView() {},
  showModal() { this.open = true; },
  close() { this.open = false; this.onclose?.(); },
});
const element = id => {
  if (!elements.has(id)) elements.set(id, createElement());
  return elements.get(id);
};
const requests = [];
let interruption = 403;
let loginGate;
let loginToken = 'nas-session';
const ok = data => ({ok: true, json: async () => data});
const failure = (status, error) => ({ok: false, status, json: async () => ({error})});
const context = vm.createContext({
  window: {location: {protocol: 'https:'}, formatStoragePath: path => path},
  document: {getElementById: id => element(id), querySelectorAll: () => [], createElement},
  async fetch(path, options) {
    if (path.endsWith('/groups')) {
      requests.push({path});
      return ok({groups: []});
    }
    const data = JSON.parse(options.body);
    requests.push({path, ...data});
    if (path.endsWith('/preview')) {
      if (data.task_id === 'missing') return failure(400, '找不到成品');
      return ok({id: data.task_id, token: 'preview-token', path: '/nas/' + data.task_id + '.mp4',
        sidecars: [data.task_id + '.srt'], recycle_supported: true});
    }
    if (path.endsWith('/login')) return loginGate ? new Promise(resolve => loginGate.push(resolve)) : ok({session: loginToken, expires_in: 900});
    assert.equal(data.session, loginToken);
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
  const enterCredentials = (password = 'password') => {
    element('duplicate-username').value = 'nas-user';
    element('duplicate-password').value = password;
    form.oninput();
  };
  const cancel = () => element('duplicate-confirm-cancel').onclick();
  const detail = element('duplicate-confirm-detail');
  selection.setTasks(tasks);
  selection.toggleAll();
  selection.setTasks(tasks, tasks.slice(0, -1));
  await selection.deleteSelected();
  assert.equal(element('duplicate-batch-approved-count').textContent, '將永久刪除 4 項');
  assert.equal(element('duplicate-batch-rejected-count').textContent, '略過不刪 2 項');
  assert.deepEqual(Array.from(element('duplicate-batch-approved').children[0].children, child => child.textContent),
    ['first.mp4', '專屬附檔：first.srt', '/nas/first.mp4']);
  assert.deepEqual(Array.from(element('duplicate-batch-rejected').children, row => row.children[0].textContent),
    ['missing', 'ineligible']);
  assert.equal(element('duplicate-confirm-submit').textContent, '永久刪除 4 項');
  assert.equal(element('duplicate-login-jump').hidden, false);
  assert.equal(element('duplicate-confirm-submit').disabled, true);
  await submit();
  assert.ok(requests.every(request => request.path.endsWith('/preview') && request.task_id !== 'outside'));
  cancel();
  assert.equal(report, undefined);

  requests.length = 0;
  await selection.deleteSelected();
  enterCredentials();
  await submit();
  assert.deepEqual(requests.filter(request => request.path.endsWith('/task-delete')).map(request => request.task_id),
    ['first', 'changed', 'interrupted']);
  assert.equal(requests.filter(request => request.path.endsWith('/login')).length, 1);
  assert.match(detail.textContent, /已永久刪除 1 項、失敗 2 項、結果未確認 0 項、未執行 1 項、預覽略過 2 項/);
  assert.equal(selection.has('first'), false);
  assert.equal(requests.filter(request => request.path.endsWith('/groups')).length, 1);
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
  enterCredentials();
  await submit();
  assert.equal(requests.filter(request => request.path.endsWith('/login')).length, 1, 'A 403 clears the session');
  assert.equal(requests.filter(request => request.path.endsWith('/task-delete')).length, 1);
  assert.equal(report.refresh, true);
  assert.match(detail.textContent, /失敗 0 項、結果未確認 1 項、未執行 1 項/);
  assert.equal(selection.has('interrupted'), true);
  assert.equal(selection.has('remaining'), true);
  cancel();
  const queued = [tasks.find(task => task.task_id === 'interrupted')];
  interruption = 403;
  await context.window.duplicates.deleteTasks(queued, async () => '');
  enterCredentials();
  await submit();
  cancel();

  loginGate = [];
  await context.window.duplicates.deleteTasks(queued, async () => '');
  enterCredentials();
  const cancelledSuccess = submit();
  cancel();
  await context.window.duplicates.deleteTasks(queued, async () => '');
  enterCredentials();
  const cancelledFailure = submit();
  cancel();
  await context.window.duplicates.deleteTasks(queued, async () => '');
  enterCredentials('new-password');
  const activeLogin = submit();

  loginGate[0](ok({session: 'stale-session', expires_in: 900}));
  loginGate[1](failure(403, '過時登入遭拒'));
  await Promise.all([cancelledSuccess, cancelledFailure]);
  assert.equal(element('duplicate-confirm-submit').disabled, true, 'Stale requests must not re-enable the active submit');
  assert.equal(element('duplicate-confirm-error').textContent, '', 'Stale errors must not reach the new dialog');
  assert.equal(element('duplicate-password').value, 'new-password', 'Stale auth must not clear the new password');
  assert.equal(element('duplicate-logout').hidden, true, 'Stale successful auth must not install a session');
  loginToken = 'current-session';
  loginGate[2](ok({session: loginToken, expires_in: 900}));
  await activeLogin;
  assert.equal(requests.at(-1).session, loginToken);
  assert.match(detail.textContent, /NAS 登入或權限失效/);
  console.log('Complete deletion previews, filter scope, session expiry, cancelled authentication and uncertain responses: PASS');
})().catch(error => { console.error(error); process.exitCode = 1; });
