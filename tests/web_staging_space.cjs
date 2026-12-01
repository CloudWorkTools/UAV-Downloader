const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function element() {
  return {
    hidden: false, disabled: false, children: [], dataset: {}, textContent: '',
    append(...items) { this.children.push(...items); },
    replaceChildren() { this.children = []; },
    focus() {},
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
  console.log('Live staging capacity, lightweight request and retry recovery: PASS');
}

test().catch(error => { console.error(error); process.exitCode = 1; });
