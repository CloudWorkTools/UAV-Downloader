const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {Cdp} = require('../../tests/subtitle_cdp.cjs');

// Exercise the shipped application; only the in-memory browse results are seeded.
async function checkMobileActions(url) {
  assert.ok(url, 'a running ephemeral application URL is required');
  const chrome = spawn(process.env.CHROME_BIN || 'google-chrome',
    ['--headless', '--no-sandbox', '--disable-gpu', '--remote-debugging-pipe'],
    {stdio: ['ignore', 'ignore', 'ignore', 'pipe', 'pipe']});
  const c = new Cdp(chrome);
  const click = selector => c.evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`);
  const openSelection = async () => {
    await click('#mobile-action-fab');
    await click('[data-mobile-group=selection]');
  };
  try {
    await c.start('about:blank');
    await c.command('Network.setBlockedURLs', {
      urls: ['/api/categories*', '/api/browse*'].map(path => new URL(path, url).href),
    });
    await c.command('Page.navigate', {url});
    await c.until('document.readyState !== "loading"', 45000);
    await c.command('Emulation.setDeviceMetricsOverride', {width:390, height:844, deviceScaleFactor:1, mobile:true});
    await c.until('document.querySelector("#mobile-action-fab") && !document.querySelector("#mobile-action-fab").hidden');
    await c.until('document.querySelector("#mobile-action-fab img").complete && document.querySelector("#mobile-action-fab img").naturalWidth > 0');
    assert.equal(await c.evaluate('document.querySelector("#mobile-action-fab img").getAttribute("src")'), '/mascot-fab.svg');
    assert.equal(await c.evaluate('getComputedStyle(document.querySelector("#mobile-action-fab")).position'), 'fixed');
    const position = await c.evaluate('(() => {const r=document.querySelector("#mobile-action-fab").getBoundingClientRect();return r.bottom <= 844 && r.right <= 390 && r.top >= 0 && r.left >= 0})()');
    assert.equal(position, true);
    assert.notEqual(await c.evaluate('getComputedStyle(document.querySelector("#select-page-button")).display'), 'none');
    const folder = 'mobile-preview-'.repeat(6) + 'videos';
    await c.until('document.querySelector("#video-grid").childElementCount > 0');
    await c.evaluate(`renderVideos([{url:"https://example.invalid/mobile-check",title:"Mobile acceptance",thumbnail:"/mascot-fab.svg"}]);
      displayedSearchQuery = ${JSON.stringify(folder)}`);
    await openSelection();
    assert.equal(await c.evaluate('document.querySelector("[data-mobile-source=download-selected-button]").hidden'), true);
    await click('[data-mobile-source=select-page-button]');
    assert.equal(await c.evaluate('document.querySelector("#video-grid input[type=checkbox]").checked'), true);
    await c.until('document.querySelector("#mobile-selection-count").textContent === "1" && !document.querySelector("#mobile-selection-count").hidden');
    assert.equal(await c.evaluate('document.activeElement.id'), 'mobile-action-fab');
    for (const [width, height] of [[390, 667], [320, 568]]) {
      await c.command('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor:1, mobile:true});
      await openSelection();
      await c.until('!document.querySelector("[data-mobile-source=download-selected-button]").hidden && document.querySelector("[data-mobile-source=download-selected-button]").textContent.includes("(1)")');
      assert.equal(await c.evaluate('getComputedStyle(document.querySelector("[data-mobile-source=download-selected-button]")).borderRadius'), '50%');
      await click('[data-mobile-source=download-selected-button]');
      await c.until(`document.querySelector('#download-batch-dialog').open
        && !document.querySelector('#batch-submit').disabled
        && document.querySelector('#batch-destination').textContent.includes(${JSON.stringify(folder)})`);
      for (const id of ['batch-cancel', 'batch-submit']) {
        assert.ok(await c.evaluate(`(() => {
          const button = document.getElementById(${JSON.stringify(id)});
          const {left, top, right, bottom, height} = button.getBoundingClientRect();
          const dialog = button.closest('dialog').getBoundingClientRect();
          const hit = document.elementFromPoint((left + right) / 2, (top + bottom) / 2);
          return height >= 44 && left >= Math.max(0, dialog.left) && top >= Math.max(0, dialog.top)
            && right <= Math.min(innerWidth, dialog.right) && bottom <= Math.min(innerHeight, dialog.bottom)
            && button.contains(hit);
        })()`), `${id} must be fully visible and reachable without scrolling at ${width}×${height}`);
      }
      await click('#batch-cancel');
      await c.until('!document.querySelector("#download-batch-dialog").open');
    }
    await openSelection();
    await click('[data-mobile-source=select-page-button]');
    await openSelection();
    await c.until('document.querySelector("[data-mobile-source=download-selected-button]").hidden');
    await click('#mobile-action-fab');
    assert.equal(await c.evaluate('document.activeElement.id'), 'mobile-action-fab');
    await click('#mobile-action-fab');
    await c.command('Input.dispatchKeyEvent', {type:'keyDown', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    await c.until('document.querySelector("#mobile-action-dialog").hidden');
    await click('#mobile-action-fab');
    await c.command('Input.dispatchMouseEvent', {type:'mousePressed', x:1, y:1, button:'left', clickCount:1});
    await c.command('Input.dispatchMouseEvent', {type:'mouseReleased', x:1, y:1, button:'left', clickCount:1});
    await c.until('document.querySelector("#mobile-action-dialog").hidden');
    await c.evaluate('switchTab("queue")');
    await click('#mobile-action-fab');
    await click('[data-mobile-source=queue-add-mobile]');
    await c.until('!document.querySelector("#quick-modal").classList.contains("hidden")');
    await c.evaluate('closeQuickDownloadModal()');
    await click('#mobile-action-fab');
    await c.command('Emulation.setDeviceMetricsOverride', {width:320, height:844, deviceScaleFactor:1, mobile:true});
    assert.ok(await c.evaluate(`(() => {
      const badge = document.querySelector('#queue-badge');
      badge.textContent = '999';
      badge.classList.remove('hidden');
      const count = badge.getBoundingClientRect();
      const menu = document.querySelector('#app-nav-extras summary').getBoundingClientRect();
      const queue = document.querySelector('#tab-btn-queue').getBoundingClientRect();
      return count.left >= queue.left && count.right <= queue.right && count.right <= menu.left;
    })()`), 'A three-digit queue count must fit in its button without covering mobile navigation');
    await c.command('Emulation.setDeviceMetricsOverride', {width:1280, height:900, deviceScaleFactor:1, mobile:false});
    await c.until('document.querySelector("#mobile-action-dialog").hidden');
    await c.evaluate('switchTab("browse")');
    assert.equal(await c.evaluate('getComputedStyle(document.querySelector("#mobile-action-fab")).display'), 'none');
    assert.notEqual(await c.evaluate('getComputedStyle(document.querySelector("#select-page-button")).display'), 'none');
    assert.notEqual(await c.evaluate('getComputedStyle(document.querySelector("#download-selected-button")).display'), 'none');
    await click('input[name=appearance][value=new]');
    await c.until('document.querySelector("#mobile-action-fab[data-magic]")?.checkVisibility()');
    assert.ok(await c.evaluate(`(() => {
      const launcher = document.querySelector('#mobile-action-fab').getBoundingClientRect();
      const activity = document.querySelector('#backend-activity-panel').getBoundingClientRect();
      return launcher.left >= activity.right || launcher.top >= activity.bottom;
    })()`), 'the closed launcher must leave the activity panel reachable');
    const bookBounds = () => c.evaluate(`['#search-book', '#video-grid'].map(selector => {
      const {x, y, width, height} = document.querySelector(selector).getBoundingClientRect();
      return {x, y, width, height};
    })`);
    const before = await bookBounds();
    await click('#video-grid input[type=checkbox]');
    await c.until('document.querySelector("#mobile-selection-count").textContent === "1"');
    assert.deepEqual(await bookBounds(), before, 'selecting a cover must leave the book and list in place');
    assert.ok(await c.evaluate(`['#selection-bar', '#select-page-button', '#download-selected-button']
      .every(selector => !document.querySelector(selector).checkVisibility())`));
    await click('#mobile-action-fab');
    await c.until('document.querySelector("#mobile-action-dialog[open][data-magic]")');
    assert.equal(await c.evaluate('document.querySelectorAll("#mobile-action-items button:not([hidden])").length'), 3);
    await click('[data-mobile-source=download-selected-button]');
    await c.until('document.querySelector("#download-batch-dialog").open && !document.querySelector("#batch-submit").disabled');
    await click('#batch-cancel');
    await c.until('!document.querySelector("#download-batch-dialog").open');
    assert.equal(await c.evaluate('document.activeElement.id'), 'mobile-action-fab');
    assert.deepEqual(await bookBounds(), before);
    await click('#mobile-action-fab');
    await click('[data-mobile-source=browse-clear-mobile]');
    await c.until('document.querySelector("#mobile-selection-count").hidden');
    assert.deepEqual(await bookBounds(), before);
    await c.command('Emulation.setDeviceMetricsOverride', {width:320, height:568, deviceScaleFactor:1, mobile:true});
    await c.until('matchMedia("(max-width: 639px)").matches');
    await c.evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))');
    await click('#video-grid input[type=checkbox]');
    await click('#mobile-action-fab');
    assert.equal(await c.evaluate('document.querySelectorAll("[data-mobile-group], [data-mobile-ancestor]").length'), 0);
    assert.equal(await c.evaluate('document.querySelectorAll("#mobile-action-items button:not([hidden])").length'), 4);
    await click('[data-mobile-source=queue-add-mobile]');
    await c.until('!document.querySelector("#quick-modal").classList.contains("hidden")');
    await c.evaluate('closeQuickDownloadModal()');
    const writes = c.eventLog.filter(event => event.method === 'Network.requestWillBeSent')
      .map(event => event.params.request).filter(request => !['GET', 'HEAD', 'OPTIONS'].includes(request.method));
    assert.ok(writes.every(request => {
      const path = new URL(request.url).pathname;
      const action = JSON.parse(request.postData).action;
      return (path === '/api/download/batch' && action === 'preview')
        || (path === '/api/download/action' && ['nas_space', 'staging_status'].includes(action));
    }), 'acceptance must only preview/read space; never submit or mutate tasks/settings');
    console.log('Full application mobile actions, selection, dialogs and desktop magic menu: PASS');
  } finally { c.close(); chrome.kill(); }
}
module.exports = {checkMobileActions};
if (require.main === module) checkMobileActions(process.argv[2]).catch(error => {console.error(error); process.exitCode = 1;});
