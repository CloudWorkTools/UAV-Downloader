const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const {spawn} = require('node:child_process');
const {Cdp} = require('./subtitle_cdp.cjs');

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const cover = 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180"><rect width="320" height="180" fill="#31435f"/><rect x="20" y="20" width="80" height="10" fill="#8aa2c8"/></svg>');
const cardHtml = url => `<article class="video-card group relative bg-[#1a1a22] rounded-xl overflow-hidden border border-[#2e2e3a] shadow-md flex flex-col">
  <div class="relative aspect-video bg-[#282832] overflow-hidden">
    <img src="${cover}" alt="" width="320" height="180">
    <label class="video-check"><input type="checkbox" aria-label="選取影片：${url}" data-url="${url}" onchange="selection.toggle(this.dataset.url, this.checked, this.closest('.video-card').querySelector('img'))"></label>
  </div>
</article>`;

(async () => {
  const root = 'uav-web/frontend/';
  const server = http.createServer((req, res) => {
    if (req.url === '/') {
      const html = fs.readFileSync(root + 'index.html', 'utf8').replace(/<script\b[^>]*>[\s\S]*?<\/script>/g, '');
      res.setHeader('Content-Type', 'text/html; charset=utf-8');
      res.end(html.replace('</body>', '<script src="/video-selection.js"></script><script src="/mobile-actions.js"></script></body>'));
    } else {
      const file = root + req.url.slice(1);
      if (!fs.existsSync(file)) {res.writeHead(404);res.end();return;}
      if (file.endsWith('.svg')) res.setHeader('Content-Type', 'image/svg+xml');
      if (file.endsWith('.css')) res.setHeader('Content-Type', 'text/css');
      if (file.endsWith('.js')) res.setHeader('Content-Type', 'text/javascript');
      res.end(fs.readFileSync(file));
    }
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const chrome = spawn(process.env.CHROME_BIN || 'google-chrome', ['--headless','--no-sandbox','--disable-gpu','--remote-debugging-pipe'], {stdio:['ignore','ignore','ignore','pipe','pipe']});
  const c = new Cdp(chrome);
  try {
    await c.start(`http://127.0.0.1:${server.address().port}/`);
    await c.command('Emulation.setDeviceMetricsOverride', {width:1280,height:1600,deviceScaleFactor:1,mobile:false});
    const check = url => `document.querySelector('#video-grid input[data-url=${JSON.stringify(url)}]')`;
    const click = url => c.evaluate(`${check(url)}.click()`);
    const state = () => c.evaluate(`(() => {
      const cards = [...document.querySelectorAll('.selection-flight-card')];
      const dots = [...document.querySelectorAll('.selection-flight-dot')];
      const layer = document.querySelector('.selection-flight-layer');
      const dotTiming = dots[0]?.getAnimations()[0]?.effect?.getTiming();
      return {
        cards: cards.length, dots: dots.length,
        cardDuration: cards[0]?.getAnimations()[0]?.effect?.getTiming()?.duration ?? null,
        dotDuration: dotTiming?.duration ?? null,
        dotDelay: dotTiming?.delay ?? null,
        count: document.getElementById('selected-count').textContent,
        layerPointerEvents: layer ? getComputedStyle(layer).pointerEvents : null,
        layerAria: layer?.getAttribute('aria-hidden') ?? null,
        layerFocusable: document.querySelectorAll('.selection-flight-layer [tabindex]').length,
        activeInLayer: Boolean(layer?.contains(document.activeElement)),
      };
    })()`);

    // New browse UI with two fixture covers; the sigil appears with the book.
    await c.evaluate(`(() => {
      document.documentElement.dataset.ui = 'new';
      document.dispatchEvent(new Event('uav:appearance'));
      window.selection = createVideoSelection({startBatch: async () => true});
      document.getElementById('video-grid').innerHTML = ${JSON.stringify(cardHtml('https://example.com/a') + cardHtml('https://example.com/b'))};
      selection.setVisible(['https://example.com/a', 'https://example.com/b']);
    })()`);
    await c.until('document.getElementById("mobile-action-fab").hasAttribute("data-magic")');

    // Single selection: immediate count, then one card on the next frame; 380ms flight plus 220ms landing within 600ms.
    const started = Date.now();
    await click('https://example.com/a');
    assert.equal((await state()).count, '1', 'count updates immediately');
    await c.until('document.querySelector(".selection-flight-card")');
    let snapshot = await state();
    assert.equal(snapshot.cards, 1, 'one light card flies on selection');
    assert.equal(snapshot.cardDuration, 380);
    assert.equal(snapshot.layerPointerEvents, 'none', 'foreground ignores clicks');
    assert.equal(snapshot.layerAria, 'true', 'foreground is hidden from assistive tech');
    assert.equal(snapshot.layerFocusable, 0, 'foreground has no focusable nodes');
    assert.equal(snapshot.activeInLayer, false, 'flight never takes focus');
    assert.equal(await c.evaluate(`document.elementFromPoint(640, 450)?.closest('.selection-flight-layer') ?? null`), null, 'clicks pass through the foreground');
    await c.until('document.getElementById("mobile-selection-count").textContent === "1"');
    await c.until('!document.querySelector(".selection-flight-card")');
    snapshot = await state();
    assert.ok(snapshot.dots > 0 && snapshot.dots <= 4, `landing shows 1-4 dots, got ${snapshot.dots}`);
    assert.equal(snapshot.dotDuration, 220);
    assert.equal(snapshot.dotDelay, 380);
    assert.ok(Math.max(snapshot.cardDuration, snapshot.dotDelay + snapshot.dotDuration) <= 600, 'whole performance stays within 600ms');
    await c.until('!document.querySelector(".selection-flight-dot")');
    assert.ok(Date.now() - started < 1500, 'performance finishes without lingering');

    // Deselecting the flying item stops it immediately with no landing dots.
    await click('https://example.com/b');
    await c.until('document.querySelector(".selection-flight-card")');
    assert.equal((await state()).cards, 1, 'second selection flies');
    await click('https://example.com/b');
    snapshot = await state();
    assert.equal(snapshot.cards, 0, 'deselecting the flying item stops it');
    assert.equal(snapshot.count, '1', 'deselect only removes the flying item from the count');
    await sleep(700);
    assert.equal((await state()).dots, 0, 'stopped flight never lands');

    // A new selection replaces the previous performance; never two cards at once.
    await c.evaluate(`selection.clear()`);
    await click('https://example.com/a');
    await c.until('document.querySelector(".selection-flight-card")');
    assert.equal((await state()).cards, 1);
    await click('https://example.com/b');
    await c.until('document.querySelector(".selection-flight-card")');
    assert.equal((await state()).cards, 1, 'a new selection replaces the previous flight');
    await c.until('!document.querySelector(".selection-flight-card")');
    await c.until('!document.querySelector(".selection-flight-dot")');

    // Clearing and replacing results clear the performance without landing.
    await c.evaluate(`selection.clear()`);
    await click('https://example.com/a');
    await c.evaluate(`selection.clear()`);
    assert.equal((await state()).cards, 0, 'clear removes the flying card');
    await sleep(700);
    assert.equal((await state()).dots, 0, 'clear never lands');
    await click('https://example.com/a');
    await c.evaluate(`selection.setVisible(['https://example.com/z'])`);
    assert.equal((await state()).cards, 0, 'replacing results clears the performance');
    await c.evaluate(`selection.setVisible(['https://example.com/a', 'https://example.com/b']);selection.clear()`);

    // Pausing animations stops the performance and keeps the selection result.
    await click('https://example.com/a');
    await c.evaluate(`document.documentElement.dataset.motion = 'paused'`);
    await c.until('!document.querySelector(".selection-flight-card")');
    await sleep(500);
    snapshot = await state();
    assert.equal(snapshot.cards, 0);
    assert.equal(snapshot.dots, 0, 'paused flight never lands');
    assert.equal(snapshot.count, '1', 'paused flight keeps the selection result');
    await c.evaluate(`document.documentElement.removeAttribute('data-motion');selection.clear()`);

    // Hiding the tab stops the performance and never replays it.
    await click('https://example.com/a');
    await c.evaluate(`Object.defineProperty(document, 'hidden', {value: true, configurable: true});document.dispatchEvent(new Event('visibilitychange'))`);
    await c.until('!document.querySelector(".selection-flight-card")');
    await sleep(500);
    assert.equal((await state()).dots, 0, 'hidden flight never lands');
    await c.evaluate(`Object.defineProperty(document, 'hidden', {value: false, configurable: true});document.dispatchEvent(new Event('visibilitychange'))`);
    await sleep(300);
    assert.equal((await state()).cards, 0, 'hidden performance does not replay');
    await c.evaluate(`selection.clear()`);

    // Select-all plays one batch performance from the book; clearing the page adds none.
    await c.evaluate(`document.getElementById('select-page-button').click()`);
    await c.until('document.querySelector(".selection-flight-card")');
    snapshot = await state();
    assert.equal(snapshot.cards, 1, 'select-all plays a single batch performance');
    assert.equal(snapshot.count, '2');
    await c.until('document.getElementById("mobile-selection-count").textContent === "2"');
    await c.until('!document.querySelector(".selection-flight-card")');
    assert.ok((await state()).dots <= 4);
    await c.until('!document.querySelector(".selection-flight-dot")');
    await c.evaluate(`document.getElementById('select-page-button').click()`);
    snapshot = await state();
    assert.equal(snapshot.count, '0');
    assert.equal(snapshot.cards, 0, 'clearing the page adds no performance');
    await sleep(500);
    assert.equal((await state()).dots, 0);

    // Quick select-all then clear cancels the batch flight mid-way; the dots still in delay go with it.
    await c.evaluate(`document.getElementById('select-page-button').click()`);
    await c.until('document.querySelector(".selection-flight-card")');
    assert.equal((await state()).cards, 1, 'select-all starts a flight');
    await c.evaluate(`document.getElementById('select-page-button').click()`);
    snapshot = await state();
    assert.equal(snapshot.cards, 0, 'clearing mid-flight cancels the card');
    assert.equal(snapshot.count, '0');
    await sleep(700);
    assert.equal((await state()).dots, 0, 'canceled batch flight never lands');

    // A new selection whose cover is hidden cancels the flying card without starting a new one.
    await click('https://example.com/a');
    await c.until('document.querySelector(".selection-flight-card")');
    assert.equal((await state()).cards, 1, 'selection flies before the cover hides');
    await c.evaluate(`${check('https://example.com/b')}.closest('.video-card').querySelector('img').style.display = 'none'`);
    await click('https://example.com/b');
    snapshot = await state();
    assert.equal(snapshot.cards, 0, 'a hidden-start selection cancels the flying card');
    assert.equal(snapshot.count, '2', 'both selections still apply');
    await sleep(700);
    assert.equal((await state()).dots, 0, 'canceled flight never lands');
    await c.evaluate(`${check('https://example.com/b')}.closest('.video-card').querySelector('img').style.display = '';selection.clear()`);

    // Invisible sigil or cover: the result shows without a flight.
    await c.evaluate(`document.getElementById('mobile-action-fab').hidden = true`);
    await click('https://example.com/a');
    await sleep(100);
    snapshot = await state();
    assert.equal(snapshot.cards, 0, 'no flight when the sigil is hidden');
    assert.equal(snapshot.count, '1', 'selection still applies');
    await c.evaluate(`document.getElementById('mobile-action-fab').hidden = false;selection.clear()`);
    await c.evaluate(`${check('https://example.com/a')}.closest('.video-card').querySelector('img').style.display = 'none'`);
    await click('https://example.com/a');
    await sleep(100);
    snapshot = await state();
    assert.equal(snapshot.cards, 0, 'no flight when the cover is not visible');
    assert.equal(snapshot.count, '1');
    await c.evaluate(`${check('https://example.com/a')}.closest('.video-card').querySelector('img').style.display = '';selection.clear()`);

    // Keyboard checking gets the same feedback as a click.
    await c.evaluate(`${check('https://example.com/b')}.focus()`);
    await c.command('Input.dispatchKeyEvent', {type:'keyDown', key:' ', code:'Space', windowsVirtualKeyCode:32, nativeVirtualKeyCode:32});
    await c.command('Input.dispatchKeyEvent', {type:'keyUp', key:' ', code:'Space', windowsVirtualKeyCode:32, nativeVirtualKeyCode:32});
    await c.until('document.querySelector(".selection-flight-card")');
    snapshot = await state();
    assert.equal(snapshot.cards, 1, 'keyboard checking flies the card too');
    assert.equal(snapshot.count, '1');
    await c.until('!document.querySelector(".selection-flight-card")');
    await c.until('!document.querySelector(".selection-flight-dot")');
    await c.evaluate(`selection.clear()`);

    // Reduced motion and the classic interface show results without a flight.
    await c.command('Emulation.setEmulatedMedia', {features:[{name:'prefers-reduced-motion',value:'reduce'}]});
    await click('https://example.com/a');
    await sleep(100);
    snapshot = await state();
    assert.equal(snapshot.cards, 0, 'reduced motion skips the flight');
    assert.equal(snapshot.count, '1', 'reduced motion still shows the result');
    await c.command('Emulation.setEmulatedMedia', {features:[{name:'prefers-reduced-motion',value:'no-preference'}]});
    await c.evaluate(`selection.clear()`);
    await sleep(100);
    await click('https://example.com/a');
    await c.until('document.querySelector(".selection-flight-card")');
    assert.equal((await state()).cards, 1);
    await c.command('Emulation.setEmulatedMedia', {features:[{name:'prefers-reduced-motion',value:'reduce'}]});
    await c.until('!document.querySelector(".selection-flight-card")');
    await sleep(500);
    snapshot = await state();
    assert.equal(snapshot.dots, 0, 'reduced motion stops a flight without landing');
    assert.equal(snapshot.count, '1');
    await c.command('Emulation.setEmulatedMedia', {features:[{name:'prefers-reduced-motion',value:'no-preference'}]});
    await c.evaluate(`selection.clear()`);

    await c.evaluate(`document.documentElement.dataset.ui = 'classic'`);
    await click('https://example.com/a');
    await sleep(100);
    snapshot = await state();
    assert.equal(snapshot.cards, 0, 'classic interface has no flight');
    assert.equal(snapshot.count, '1');
    await c.evaluate(`document.documentElement.dataset.ui = 'new';document.dispatchEvent(new Event('uav:appearance'));selection.clear()`);
    await click('https://example.com/a');
    await c.until('document.querySelector(".selection-flight-card")');
    assert.equal((await state()).cards, 1);
    await c.evaluate(`document.documentElement.dataset.ui = 'classic';document.dispatchEvent(new Event('uav:appearance'))`);
    await c.until('!document.querySelector(".selection-flight-card")');
    await sleep(500);
    assert.equal((await state()).dots, 0, 'switching to classic stops the flight');
    await c.evaluate(`document.documentElement.dataset.ui = 'new';document.dispatchEvent(new Event('uav:appearance'));selection.clear()`);
    console.log('Selection flight, interruption, visibility gates and classic isolation: PASS');
  } finally {c.close();chrome.kill();server.close();}
})().catch(e=>{console.error(e);process.exitCode=1});