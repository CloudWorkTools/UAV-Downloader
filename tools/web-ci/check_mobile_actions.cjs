const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {writeFile} = require('node:fs/promises');
const {join} = require('node:path');
const {Cdp} = require('../../tests/subtitle_cdp.cjs');

function isReadOnlyPreview(request, origin) {
  try {
    const url = new URL(request.url);
    const body = JSON.parse(request.postData);
    if (request.method !== 'POST' || url.origin !== origin || url.search || url.hash) return false;
    if (url.pathname === '/api/duplicates/lookup') {
      return Object.keys(body).length === 1 && Array.isArray(body.urls)
        && body.urls.length === 1 && body.urls[0] === 'https://example.invalid/mobile-check';
    }
    return (url.pathname === '/api/download/batch' && body.action === 'preview')
      || (url.pathname === '/api/download/action' && ['nas_space', 'staging_status'].includes(body.action));
  } catch {
    return false;
  }
}

async function checkStagingConfirmation(c, resize, click, capture) {
  const dialog = '#staging-force-clear-dialog';
  await c.evaluate(`(() => {
    const fetchPage = window.fetch;
    window.stagingFixtureWrite = false;
    window.fetch = (url, options) => {
      if (url === '/api/download/action') {
        const {action} = JSON.parse(options.body);
        if (action === 'staging_status') {
          return Promise.resolve(Response.json({success:true, enabled:true, path:'/fixture-staging',
            available_bytes:6000000000, total_bytes:12000000000, waiting_count:0, failed:[]}));
        }
        if (action !== 'nas_space') {
          window.stagingFixtureWrite = true;
          return Promise.resolve(Response.json({success:false}, {status:400}));
        }
      }
      return fetchPage(url, options);
    };
  })()`);
  await click('#tab-btn-queue');
  await c.until('!document.querySelector("#staging-panel").hidden');
  for (const [name, width, height] of [['desktop', 1440, 960], ['mobile', 375, 812], ['narrow', 320, 568]]) {
    await resize(width, height);
    // On mobile/narrow, expand #queue-storage if collapsed to reveal #staging-force-clear
    const needsExpand = await c.evaluate(`(() => {
      const toggle = document.querySelector('#queue-aux-toggle');
      if (!toggle) return false;
      const style = window.getComputedStyle(toggle);
      if (style.display === 'none' || style.visibility === 'hidden') return false;
      return toggle.getAttribute('aria-expanded') === 'false';
    })()`);
    if (needsExpand) {
      await click('#queue-aux-toggle');
      // Wait for #staging-force-clear to become visible with a rect
      await c.until(`(() => {
        const el = document.querySelector('#staging-force-clear');
        if (!el) return false;
        const rect = el.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0;
      })()`);
    }
    await c.byId('staging-force-clear', 'element.focus()');
    await click('#staging-force-clear');
    await c.until(`document.querySelector('${dialog}').open`);
    await c.waitForStyles('#staging-force-clear-description > p', {backgroundColor:'rgb(56, 31, 43)'});
    await c.waitForStyles(`${dialog} form`, {display:'flex'});
    assert.ok(await c.evaluate(`(() => {
      const dialog = document.querySelector('${dialog}');
      const cancel = dialog.querySelector('[value=cancel]');
      const controls = [dialog, ...dialog.querySelectorAll('button')];
      return document.activeElement === cancel && dialog.scrollWidth <= dialog.clientWidth && controls.every(element => {
        const {left, right, top, bottom, width, height} = element.getBoundingClientRect();
        return width > 0 && height > 0 && left >= 0 && right <= innerWidth && top >= 0 && bottom <= innerHeight;
      });
    })()`), `staging confirmation must fit and focus Cancel at ${width}×${height}`);
    await capture(`staging-confirm-${name}.png`);
    if (name === 'desktop') {
      await c.command('Input.dispatchKeyEvent', {type:'keyDown', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
      await c.command('Input.dispatchKeyEvent', {type:'keyUp', key:'Escape', code:'Escape', windowsVirtualKeyCode:27});
    } else {
      await click(`${dialog} [value=cancel]`);
    }
    await c.until(`!document.querySelector('${dialog}').open && document.activeElement.id === 'staging-force-clear'`);
  }
  await c.evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))');
  assert.equal(await c.evaluate('window.stagingFixtureWrite'), false, 'cancel and Escape must not attempt a download write');
  console.log('Staging confirmation at 1440, 375 and 320 CSS pixels: PASS');
}

// Exercise the shipped application with in-memory browse results and staging capacity.
async function checkMobileActions(url, evidence, stagingOnly = false) {
  assert.ok(url, 'a running ephemeral application URL is required');
  const chrome = spawn(process.env.CHROME_BIN || 'google-chrome',
    ['--headless', '--no-sandbox', '--disable-gpu', '--remote-debugging-pipe'],
    {stdio: ['ignore', 'ignore', 'ignore', 'pipe', 'pipe']});
  const c = new Cdp(chrome);
  const capture = async name => {
    if (!evidence) return;
    await c.waitForStyles('#duplicate-username', {minHeight:'40px'});
    const {data} = await c.command('Page.captureScreenshot', {format:'png'});
    await writeFile(join(evidence, name), Buffer.from(data, 'base64'));
  };
  const assertReadOnly = () => {
    const writes = c.eventLog.filter(event => event.method === 'Network.requestWillBeSent')
      .map(event => event.params.request).filter(request => !['GET', 'HEAD', 'OPTIONS'].includes(request.method));
    assert.ok(writes.every(request => isReadOnlyPreview(request, new URL(url).origin)),
      'acceptance must only preview/read space; never submit or mutate tasks/settings');
  };
  const click = selector => c.evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`);
  const launcher = '#mobile-action-fab';
  const openDialog = '#mobile-action-dialog[open][data-magic]';
  const selectionButtons = '#mobile-action-items button:not([hidden])';
  const resize = async (width, height) => {
    await c.command('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor:1, mobile:width < 640});
    await c.until(`innerWidth === ${width} && innerHeight === ${height}`);
    await c.evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))');
  };
  const pointerClick = async selector => {
    const point = await c.evaluate(`(() => {
      const element = document.querySelector(${JSON.stringify(selector)});
      const box = element.getBoundingClientRect();
      const x = box.left + box.width / 2, y = box.top + box.height / 2;
      return element.contains(document.elementFromPoint(x, y)) ? {x, y} : null;
    })()`);
    assert.ok(point, `${selector} must receive pointer input`);
    for (const type of ['mousePressed', 'mouseReleased']) {
      await c.command('Input.dispatchMouseEvent', {type, ...point, button:'left', clickCount:1});
    }
  };
  const checkMenuBounds = async selectors => {
    const failures = await c.evaluate(`(() => {
      const activity = document.querySelector('#backend-activity-panel').getBoundingClientRect();
      const scroll = document.querySelector('.workspace-scroll').getBoundingClientRect();
      const activityTop = Math.max(0, activity.top, scroll.top);
      const activityBottom = Math.min(innerHeight, activity.bottom, scroll.bottom);
      return [...document.querySelectorAll(${JSON.stringify(selectors)})].flatMap(button => {
        const {left, top, right, bottom, width, height} = button.getBoundingClientRect();
        const name = button.dataset.mobileSource || button.id;
        if (left < 0 || top < 0 || right > innerWidth || bottom > innerHeight || width < 44 || height < 44) {
          return name + ' is clipped or too small';
        }
        if (!button.contains(document.elementFromPoint(left + width / 2, top + height / 2))) {
          return name + ' is covered at its center';
        }
        if (activityTop < activityBottom && left < activity.right && right > activity.left
            && top < activityBottom && bottom > activityTop) {
          return name + ' overlaps the activity panel';
        }
        return [];
      });
    })()`);
    assert.deepEqual(failures, []);
  };
  const openMagic = async (canAvoidControls = false) => {
    await checkMenuBounds(launcher);
    const position = () => c.evaluate(`(() => {
      const book = document.querySelector("#search-book").getBoundingClientRect();
      const {right, top} = document.querySelector("#mobile-action-fab").getBoundingClientRect();
      return {right, top, bookRight:book.right};
    })()`);
    const closed = await position();
    const bookCorner = Math.min(await c.evaluate("innerWidth - 16"), closed.bookRight - 8);
    assert.ok(canAvoidControls || Math.abs(closed.right - bookCorner) < 1,
      `magic menu must follow the book's right edge: ${JSON.stringify(closed)}`);
    await pointerClick(launcher);
    await c.until(`document.querySelector(${JSON.stringify(openDialog)})?.getAnimations({subtree:true})
      .every(animation => animation.playState === "finished")`);
    await checkMenuBounds(`${launcher}, ${openDialog} ${selectionButtons}`);
    const opened = await position();
    assert.ok(Math.abs(opened.right - closed.right) < 1 && Math.abs(opened.top - closed.top) < 1,
      'the launch button must stay at the same book corner while opening');
  };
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
    if (stagingOnly) {
      await checkStagingConfirmation(c, resize, click, capture);
      assertReadOnly();
      return;
    }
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
      if (width === 390) await capture('mobile-batch.png');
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
    await openMagic();
    assert.equal(await c.evaluate('document.querySelectorAll("#mobile-action-items button:not([hidden])").length'), 3);
    await capture('desktop-selection.png');
    assert.deepEqual(await bookBounds(), before);
    await pointerClick('[data-mobile-source=download-selected-button]');
    await c.until('document.querySelector("#download-batch-dialog").open && !document.querySelector("#batch-submit").disabled');
    await click('#batch-cancel');
    await c.until('!document.querySelector("#download-batch-dialog").open');
    assert.equal(await c.evaluate('document.activeElement.id'), 'mobile-action-fab');
    assert.deepEqual(await bookBounds(), before);
    await click('#mobile-action-fab');
    await click('[data-mobile-source=browse-clear-mobile]');
    await c.until('document.querySelector("#mobile-selection-count").hidden');
    assert.deepEqual(await bookBounds(), before);
    for (const [width, height] of [[390, 844], [320, 568]]) {
      await resize(width, height);
      const mobileBefore = await bookBounds();
      await click('#video-grid input[type=checkbox]');
      assert.deepEqual(await bookBounds(), mobileBefore);
      await openMagic();
      assert.equal(await c.evaluate('document.querySelectorAll("[data-mobile-group], [data-mobile-ancestor]").length'), 0);
      assert.equal(await c.evaluate('document.querySelectorAll("#mobile-action-items button:not([hidden])").length'), 4);
      assert.deepEqual(await bookBounds(), mobileBefore);
      await pointerClick('[data-mobile-source=queue-add-mobile]');
      await c.until('!document.querySelector("#quick-modal").classList.contains("hidden")');
      await c.evaluate('closeQuickDownloadModal()');
      await click('#video-grid input[type=checkbox]');
      assert.deepEqual(await bookBounds(), mobileBefore);
    }
    for (const [width, height] of [[1920, 1080], [900, 400], [640, 500]]) {
      await resize(width, height);
      await click('#video-grid input[type=checkbox]');
      await openMagic();
      await pointerClick(launcher);
      await click('#video-grid input[type=checkbox]');
    }
    await resize(800, 300);
    await c.evaluate('document.querySelector(".workspace-scroll").scrollTop = 180');
    await c.evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))');
    assert.ok(await c.evaluate(`(() => {
      const next = document.querySelector('#btn-next-page');
      const box = next.getBoundingClientRect();
      return next.contains(document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2));
    })()`), 'the magic menu must not cover pagination in a short viewport');
    await openMagic(true);
    await pointerClick(launcher);
    await resize(900, 280);
    await c.evaluate('document.querySelector(".workspace-scroll").scrollTop = 9999');
    await c.evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))');
    await openMagic(true);
    await pointerClick(launcher);
    await checkStagingConfirmation(c, resize, click, capture);
    assertReadOnly();
    console.log('Full application mobile actions, selection, dialogs and desktop magic menu: PASS');
  } finally { c.close(); chrome.kill(); }
}
module.exports = {checkMobileActions, isReadOnlyPreview};
if (require.main === module) {
  const [url, evidence, mode] = process.argv.slice(2);
  checkMobileActions(url, evidence, mode === '--staging-only').catch(error => {console.error(error); process.exitCode = 1;});
}
