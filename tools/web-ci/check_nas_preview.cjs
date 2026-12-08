const {spawn} = require('node:child_process');
const {writeFile} = require('node:fs/promises');
const {Cdp} = require('../../tests/subtitle_cdp.cjs');
const assert = require('node:assert/strict');
const [url, evidence, mode, lastCapacityTime] = process.argv.slice(2);
assert.ok(url && evidence && (!mode || mode === '--offline') && (!mode || Number.isFinite(Number(lastCapacityTime))),
  'usage: check_nas_preview.cjs URL EVIDENCE [--offline LAST_CAPACITY_TIME]');
const chrome = spawn(process.env.CHROME_BIN || 'google-chrome', ['--headless', '--no-sandbox', '--disable-gpu', '--remote-debugging-pipe'], {stdio:['ignore','ignore','ignore','pipe','pipe']});
const c = new Cdp(chrome);
const click = (selector) => c.evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`);
const scroll = (selector) => c.evaluate(`document.querySelector(${JSON.stringify(selector)}).scrollIntoView({block:'center'})`);
const check = (condition) => c.until(condition);
const resize = (width, height) => c.command('Emulation.setDeviceMetricsOverride', {width,height,deviceScaleFactor:1,mobile:width < 640});
const twoFrames = () => c.evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))');
async function capture(name) {
  await twoFrames();
  const {data} = await c.command('Page.captureScreenshot', {format:'png'});
  await writeFile(evidence + '/' + name + '.png', Buffer.from(data,'base64'));
}
async function key(key, code, n) {
  const keyOptions = {key, code, windowsVirtualKeyCode:n, nativeVirtualKeyCode:n};
  await c.command('Input.dispatchKeyEvent', {type:'rawKeyDown', ...keyOptions});
  if (key === 'Enter') await c.command('Input.dispatchKeyEvent', {type:'char', text:'\r', unmodifiedText:'\r', ...keyOptions});
  await c.command('Input.dispatchKeyEvent', {type:'keyUp', ...keyOptions});
}

async function nasAction(action, fields = {}) {
  const response = await fetch(new URL('/api/download/action', url), {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({action, ...fields})
  });
  assert.ok(response.ok, action);
  return response.json();
}

async function checkOnline() {
  await c.start(url);
  await c.waitForStyles('#duplicate-username', {minHeight: '40px'});
  await resize(1440, 900);
  await check("window.nasBrowser && !!document.querySelector('#tab-btn-nas-files')");
  for (const width of [320, 390]) {
    await resize(width, 844);
    await check(`document.documentElement.clientWidth === ${width}`);
    const nav = await c.evaluate(`Array.from(document.querySelector('.app-navigation').children).map(node => {
      const control = node.querySelector('summary') || node;
      const rect = control.getBoundingClientRect();
      const label = Array.from(control.childNodes).find(child => child.nodeType === Node.TEXT_NODE && child.textContent.trim());
      const range = document.createRange();
      range.selectNodeContents(label);
      const text = range.getBoundingClientRect();
      const clipped = ['hidden', 'clip'].includes(getComputedStyle(control).overflowX)
        && (text.left < rect.left || text.right > rect.right);
      return {top: rect.top, right: rect.right, textLeft: text.left, textRight: text.right, clipped};
    })`);
    assert.equal(new Set(nav.map(item => item.top)).size, 1, 'keep mobile navigation on one row');
    assert.ok(nav.every((item, index) => !item.clipped && item.right <= width && item.textLeft >= 0
      && item.textRight <= (nav[index + 1]?.textLeft ?? width)),
    `all mobile labels are visible without overlap at ${width}px: ${JSON.stringify(nav)}`);
  }
  await resize(1440, 900);
  await click('#tab-btn-nas-files');
  const rows = "document.querySelector('#nas-browser-entries').rows";
  const countRequests = () => c.eventLog.filter(event => event.method === 'Network.requestWillBeSent' && (event.params.request.postData || '').includes('nas_list_files')).length;
  await check(`${rows}.length === 50 && ${rows}[0].textContent.includes('一月收藏')`);
  assert.equal(await c.evaluate("document.querySelector('#nas-browser-up').disabled"), true);
  await c.waitForStyles('#nas-browser-refresh', {minHeight: '44px'});
  await capture('desktop-files');
  const requests = countRequests();
  await click('#nas-browser-next');
  await check(`${rows}.length > 0 && ${rows}.length < 50 && document.querySelector('#nas-browser-page').textContent.includes('第 2')`);
  assert.equal(countRequests(), requests, 'changing pages uses the current directory listing');
  await click('#nas-browser-prev');
  await c.evaluate("Array.from(document.querySelectorAll('#nas-browser-entries button')).find(b => b.textContent === '空資料夾').click()");
  await check("document.querySelector('#nas-browser-status').textContent.includes('目前沒有檔案')");
  await capture('desktop-empty');
  await click('#nas-browser-up');
  await check(`${rows}.length === 50`);
  await c.evaluate("Array.from(document.querySelectorAll('#nas-browser-entries button')).find(b => b.textContent === '一月收藏').focus()");
  await key('Enter','Enter',13);
  await check(`${rows}.length === 1 && ${rows}[0].textContent.includes('精選')`);
  await click('#nas-browser-entries button');
  await check(`${rows}.length === 1 && ${rows}[0].textContent.includes('DEMO-007.mp4')`);
  await resize(390, 844);
  await capture('mobile-folder');
  await c.command('Network.emulateNetworkConditions', {offline:false,latency:1600,downloadThroughput:-1,uploadThroughput:-1});
  await click('#nas-browser-refresh');
  await check("document.querySelector('#nas-browser-status').textContent.includes('讀取中') && document.querySelector('#nas-browser-path').textContent.includes('精選')");
  await capture('mobile-loading');
  await c.command('Network.emulateNetworkConditions', {offline:false,latency:0,downloadThroughput:-1,uploadThroughput:-1});
  await check(`${rows}.length === 1 && ${rows}[0].textContent.includes('DEMO-007.mp4')`);

  await click('#nas-browser-up');
  await check(`${rows}.length === 1 && ${rows}[0].textContent.includes('精選')`);
  await click('#nas-browser-up');
  await check(`${rows}.length === 50`);
  await click('#nas-browser-next');
  await c.evaluate("Array.from(document.querySelectorAll('#nas-browser-entries .nas-browser-detail')).find(b => b.getAttribute('aria-label').includes('DEMO-008')).scrollIntoView({block:'center'})");
  await capture('mobile-files');
  await c.evaluate("Array.from(document.querySelectorAll('#nas-browser-entries .nas-browser-detail')).find(b => b.getAttribute('aria-label').includes('DEMO-008')).click()");
  await check("document.querySelector('#nas-browser-dialog').open && document.activeElement.textContent === '關閉'");
  await capture('mobile-details');
  await key('Escape','Escape',27);
  await check("!document.querySelector('#nas-browser-dialog').open");
  await resize(1440, 900);
  await click('#tab-btn-settings');
  await check("document.querySelector('#nas-index-sync-hours').value === '6' && !document.querySelector('#nas-space-settings').classList.contains('hidden')");
  const prior = (await nasAction('nas_sync_status')).last_success_at;
  await click('#nas-index-sync-now');
  await check(`fetch('/api/download/action', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({action:'nas_sync_status'})
  }).then(response=>response.json()).then(result=>result.state==='completed' && result.last_success_at > ${Number(prior)})`);
  await check("document.querySelector('#nas-index-sync-last-success').textContent.startsWith('上次成功')");
  assert.equal(await c.evaluate("document.querySelector('#nas-capacity-refresh-seconds').value"),'60');
  await scroll('#nas-maintenance-fields');
  await capture('desktop-settings');
  await click('#tab-btn-queue');
  await check("document.querySelector('#nas-space-queue-values').textContent.includes('剩餘空間')");
  await scroll('#nas-space-queue');
  await capture('desktop-capacity');
  console.log('PASS: root, subfolders, empty, 50 items and cached flip, keyboard, mobile details, settings sync, capacity');
}

async function checkOffline() {
  const before = Number(lastCapacityTime);
  const after = await nasAction('nas_space',{force:true});
  assert.ok(after.space_error && after.checked_at === before && after.space.free_bytes > 0, JSON.stringify(after));
  const priorSync = (await nasAction('nas_sync_status')).last_success_at;
  assert.ok(priorSync);
  await nasAction('nas_sync_now');
  let status;
  for (let i=0;i<75;i++) {
    status = await nasAction('nas_sync_status');
    if (status.state === 'failed') break;
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  assert.equal(status.state,'failed');
  assert.equal(status.last_success_at,priorSync);
  await c.start(url);
  await c.waitForStyles('#duplicate-username', {minHeight: '40px'});
  await resize(390, 844);
  await click('#tab-btn-nas-files');
  await c.until("document.querySelector('#nas-browser-status').textContent.includes('無法讀取 NAS') && document.querySelector('#nas-browser-refresh').textContent === '重試'");
  await capture('mobile-offline');
  await resize(1440, 900);
  await click('#tab-btn-queue');
  await c.until("document.querySelector('#nas-space-queue-values').textContent.includes('暫時無法更新') && document.querySelector('#nas-space-queue-values').textContent.includes('回報時間')");
  await capture('desktop-capacity-stale');
  await click('#tab-btn-settings');
  await c.until("document.querySelector('#nas-index-sync-state').textContent.includes('無法同步') && document.querySelector('#nas-index-sync-last-success').textContent.includes('上次成功')");
  await scroll('#nas-maintenance-fields');
  await capture('desktop-sync-failed');

  console.log('PASS: disconnected Samba retains the previous capacity timestamp and index success time, with retry and stale value visible');
}

(mode === '--offline' ? checkOffline() : checkOnline())
  .catch(error => { console.error(error); process.exitCode = 1; })
  .finally(() => { c.close(); chrome.kill(); });
