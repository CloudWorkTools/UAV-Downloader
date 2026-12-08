const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function element() {
  return {
    hidden: false, disabled: false, children: [], dataset: {}, textContent: '',
    append(...items) { this.children.push(...items); },
    replaceChildren() { this.children = []; },
    focus() {},
    showModal() { this.open = true; },
    close(value = this.returnValue) {
      this.open = false;
      this.returnValue = value;
      return this.onclose();
    },
    toggleAttribute() {},
    classList: {add() {}, remove() {}, replace() {}},
  };
}

async function test() {
  const elements = new Map();
  const getElementById = id => {
    if (!elements.has(id)) elements.set(id, element());
    return elements.get(id);
  };
  const calls = [];
  const intervals = new Map();
  let nextTimer = 0;
  const initial = {
    enabled:true, path:'/staging', available_bytes:1e7, total_bytes:2e7, waiting_count:0, staging_refresh_seconds:5,
    failed:[{task_id:'failed', name:'測試影片', staging_bytes:1000, staging_dir:'/staging'}],
  };
  const replies = [
    initial, {success:true}, new Error('容量暫時無法讀取'), initial,
    {enabled:true, path:'/staging', available_bytes:1.5e7, total_bytes:2e7, waiting_count:0, staging_refresh_seconds:1},
    {enabled:true, path:'/new-staging', available_bytes:1e7, total_bytes:2e7, waiting_count:0},
    {...initial, path:'/new-staging'},
    {enabled:false, path:'', available_bytes:null, total_bytes:null, waiting_count:1, failed:[]},
  ];
  const context = vm.createContext({
    document:{getElementById, createElement:element},
    window:{},
    latestDownloadTasks:[],
    clearInterval:id => intervals.delete(id),
    setInterval:(_callback, delay) => { intervals.set(++nextTimer, delay); return nextTimer; },
    NasSettings:{formatSize:bytes => bytes + ' B'},
    async stagingAction(payload) {
      calls.push(JSON.parse(JSON.stringify(payload)));
      const reply = replies.shift();
      if (reply instanceof Error) throw reply;
      return reply;
    },
  });
  const html = fs.readFileSync('uav-web/frontend/index.html', 'utf8');
  vm.runInContext(html.slice(html.indexOf('    let stagingRefreshVersion'), html.indexOf('    // Tabs switching')), context);
  await context.refreshStaging();
  assert.deepEqual([...intervals.values()], [5000]);
  const list = getElementById('staging-failed');
  const [, retry, clear] = list.children[0].children;
  await retry.onclick();
  assert.match(getElementById('staging-status').textContent, /無法讀取暫存空間/);
  await context.refreshStaging();
  assert.equal(list.children[0].children[1], retry);
  assert.equal(retry.disabled, false);
  assert.equal(clear.disabled, false);
  await context.refreshStaging(true);
  assert.deepEqual([...intervals.values()], [1000]);
  assert.deepEqual(calls.at(-1), {action:'staging_status', capacity_only:true});
  assert.equal(getElementById('staging-delta').dataset.direction, 'up');
  assert.equal(getElementById('staging-meter').value, 0.25);
  assert.equal(list.children[0].children[1], retry);
  await context.refreshStaging(true);
  assert.deepEqual(calls.slice(-2), [{action:'staging_status', capacity_only:true}, {action:'staging_status'}]);
  assert.match(list.children[0].children[0].textContent, /暫存路徑：\/staging/);
  await context.refreshStaging();
  assert.equal(getElementById('staging-capacity').textContent, '預設暫存未啟用');
  assert.match(getElementById('staging-status').textContent, /既有任務仍使用原先的暫存磁碟/);
  const result = getElementById('staging-result');
  result.textContent = '';
  const disabledStatus = {enabled:false, path:'', waiting_count:0, failed:[]};
  replies.push(disabledStatus, {...disabledStatus, has_staging_tasks:true});
  await context.refreshStaging();
  const panel = getElementById('staging-panel');
  assert.equal(panel.hidden, true);
  await context.refreshStaging();
  assert.equal(panel.hidden, false);

  const dialog = getElementById('staging-force-clear-dialog');
  const forceButton = getElementById('staging-force-clear');
  const callsBeforeConfirm = calls.length;
  context.openStagingForceClear();
  assert.equal(dialog.open, true);
  dialog.close('cancel');
  dialog.returnValue = 'clear';
  context.openStagingForceClear();
  dialog.close();
  assert.equal(calls.length, callsBeforeConfirm);

  let finishClear;
  replies.push(new Promise(resolve => { finishClear = resolve; }), disabledStatus);
  context.openStagingForceClear();
  const clearing = dialog.close('clear');
  assert.deepEqual(calls.at(-1), {action:'force_clear_staging'});
  assert.match(result.textContent, /正在強制清除/);
  assert.equal(forceButton.disabled, true);
  assert.equal(list.disabled, true);
  context.openStagingForceClear();
  assert.equal(dialog.open, false);
  await retry.onclick();
  assert.equal(calls.length, callsBeforeConfirm + 1);
  finishClear({success:true, cleared_count:3, skipped_count:2, failed_count:1});
  await clearing;
  assert.deepEqual(calls.at(-1), {action:'staging_status'});
  assert.match(result.textContent, /清除 3 筆，略過 2 筆，失敗 1 筆。.*可能已刪除部分檔案/);
  assert.equal(panel.hidden, false);
  assert.equal(forceButton.disabled, false);
  assert.equal(list.disabled, false);

  replies.push({success:true, cleared_count:0, skipped_count:0, failed_count:0}, disabledStatus,
    new Error('暫存清除失敗'));
  context.openStagingForceClear();
  await dialog.close('clear');
  assert.equal(result.textContent, '沒有可清除的本機暫存。');
  replies.unshift({success:true, cleared_count:1, skipped_count:0, failed_count:0, warning:'無法儲存清除後的任務狀態。'}, disabledStatus);
  context.openStagingForceClear();
  await dialog.close('clear');
  assert.equal(result.textContent, '清除 1 筆，略過 0 筆，失敗 0 筆。 無法儲存清除後的任務狀態。');
  context.openStagingForceClear();
  await dialog.close('clear');
  assert.equal(result.textContent, '暫存清除失敗');
  assert.equal(forceButton.disabled, false);

  console.log('Live staging capacity, retry recovery and bulk cleanup: PASS');
}

test().catch(error => { console.error(error); process.exitCode = 1; });
