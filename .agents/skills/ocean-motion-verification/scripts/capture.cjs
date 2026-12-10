const assert = require('node:assert/strict');
const {execFileSync, spawn} = require('node:child_process');
const {createHash} = require('node:crypto');
const {mkdir, mkdtemp, readFile, rm, writeFile} = require('node:fs/promises');
const {tmpdir} = require('node:os');
const {join, resolve} = require('node:path');
const {setTimeout: wait} = require('node:timers/promises');
const {Cdp} = require('../../../../tests/subtitle_cdp.cjs');

const root = resolve(__dirname, '../../../..');
const frame = 'document.getElementById("great-wave-frame")';
const toggle = 'document.getElementById("great-wave-toggle")';
const viewport = [
  {name: 'desktop', width: 1440, height: 960, mobile: false},
  {name: 'mobile', width: 390, height: 844, mobile: true},
];

const offlineSetup = `(() => {
  const contexts = new WeakMap();
  window.oceanContexts = canvas => [...(contexts.get(canvas) || [])];
  const getContext = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function(type, ...options) {
    const context = getContext.call(this, type, ...options);
    if (context) {
      if (!contexts.has(this)) contexts.set(this, new Set());
      contexts.get(this).add(type);
    }
    return context;
  };
  window.tailwind = {};
  const originalFetch = window.fetch.bind(window);
  window.fetch = (input, options) => {
    const url = new URL(typeof input === 'string' ? input : input.url || input, location.href);
    if (url.pathname === '/api/categories') {
      const categories = [{name: '全部影片', url: 'https://example.invalid/category'}];
      return Promise.resolve(Response.json({categories, groups: [{name: '分類', items: categories}]}));
    }
    if (['/api/browse', '/api/search'].includes(url.pathname)) {
      return Promise.resolve(Response.json({videos: [], complete: true, has_more: false}));
    }
    return originalFetch(input, options);
  };
})()`;

const local = (command, args, options = {}) =>
  execFileSync(command, args, {cwd: root, ...options});
const sha256 = buf => createHash('sha256').update(buf).digest('hex');

async function readAsset(base, path) {
  const response = await fetch(new URL(path, base), {redirect: 'error', signal: AbortSignal.timeout(10000)});
  assert.ok(response.ok, `${path}: HTTP ${response.status}`);
  return Buffer.from(await response.arrayBuffer());
}

async function identify(revision, container) {
  const sha = local('git', ['rev-parse', '--verify', `${revision}^{commit}`]).toString().trim();
  const preview = JSON.parse(local('docker', ['inspect', container]))[0];
  assert.ok(preview.State.Running, '預覽容器未執行');
  assert.equal(preview.Config.Image, `uav-web-preview:${sha.slice(0, 12)}`, '預覽映像未對應指定提交');
  assert.ok(preview.Mounts.every(mount => mount.Type !== 'bind'), '使用無主機掛載的隔離容器');
  const bindings = preview.NetworkSettings.Ports['8080/tcp'];
  assert.ok(bindings?.length === 1 && bindings[0].HostIp === '127.0.0.1', '預覽須只綁定本機');
  const url = `http://127.0.0.1:${bindings[0].HostPort}/`;
  const status = JSON.parse(await readAsset(url, '/api/status'));
  assert.equal(status.status, 'ok', '預覽服務未就緒');
  const assets = {};
  const waveTextures = local('git', ['ls-tree', '--name-only', sha, '--',
    'uav-web/frontend/wave-sky.webp', 'uav-web/frontend/wave-spectrum.webp']).toString().trim().split('\n');
  const sourceAssets = [['/', 'index.html'], ['/great-wave.webp', 'great-wave.webp']];
  for (const path of waveTextures.filter(Boolean)) {
    const filename = path.split('/').at(-1);
    sourceAssets.push([`/${filename}`, filename]);
  }
  for (const [urlPath, gitPath] of [...sourceAssets, ['/vendor/wave-parallax.mjs', null]]) {
    const content = await readAsset(url, urlPath);
    assets[urlPath] = sha256(content);
    if (gitPath) {
      const source = local('git', ['rev-parse', `${sha}:uav-web/frontend/${gitPath}`]).toString().trim();
      const served = local('git', ['hash-object', '--stdin'], {input: content}).toString().trim();
      assert.equal(served, source, `${urlPath} 與指定提交不同`);
    }
  }
  return {sha, url, container: preview.Id, image: preview.Image, assets};
}

async function screenshot(cdp, output, name) {
  const {data} = await cdp.command('Page.captureScreenshot', {format: 'png'});
  const png = Buffer.from(data, 'base64');
  await writeFile(join(output, `${name}.png`), png);
  return sha256(png);
}

async function playRecording(cdp, output, name, dimensions, action) {
  const pending = [];
  const timestamps = [];
  const raw = join(output, name);
  await mkdir(raw);
  let cursor = cdp.eventLog.length;
  const capture = () => {
    while (cursor < cdp.eventLog.length) {
      const {method, params} = cdp.eventLog[cursor++];
      if (method !== 'Page.screencastFrame') continue;
      const index = timestamps.length;
      timestamps.push(params.metadata.timestamp);
      pending.push(cdp.command('Page.screencastFrameAck', {sessionId: params.sessionId}));
      pending.push(writeFile(join(raw, `${index}.jpg`), Buffer.from(params.data, 'base64')));
    }
  };
  await cdp.command('Page.startScreencast', {format: 'jpeg', quality: 90, everyNthFrame: 1,
    maxWidth: dimensions.width, maxHeight: dimensions.height});
  const pump = setInterval(capture, 10);
  let actions;
  try {
    actions = await action();
  } finally {
    clearInterval(pump);
    await cdp.command('Page.stopScreencast');
    capture();
    await Promise.all(pending);
  }
  const span = timestamps.at(-1) - timestamps[0];
  assert.ok(timestamps.length >= 8 && span >= 3, `${name}: 實際錄影不足（${timestamps.length} 格，${span} 秒）`);
  const timing = timestamps.map((stamp, index) => {
    const next = timestamps[index + 1];
    return `file '${index}.jpg'${next ? `\nduration ${next - stamp}` : ''}`;
  }).join('\n');
  await writeFile(join(raw, 'timing.txt'), timing + '\n');
  local('ffmpeg', ['-loglevel', 'error', '-f', 'concat', '-safe', '0', '-i', join(raw, 'timing.txt'),
    '-fps_mode', 'vfr', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-movflags', '+faststart',
    join(output, `${name}.mp4`)]);
  const stream = JSON.parse(local('ffprobe', ['-v', 'error', '-show_streams', '-of', 'json',
    join(output, `${name}.mp4`)])).streams[0];
  assert.deepEqual([stream.width, stream.height], [dimensions.width, dimensions.height], `${name}: 錄影縮放了`);
  return {frames: timestamps.length, seconds: span, startedAt: timestamps[0], actions};
}

async function pressToggle(cdp, mobile) {
  if (!mobile) {
    assert.ok(await cdp.evaluate(`${toggle}.focus(); document.activeElement === ${toggle}`), '按鈕無法取得鍵盤焦點');
    for (const type of ['keyDown', 'keyUp']) {
      await cdp.command('Input.dispatchKeyEvent', {type, key: ' ', code: 'Space', windowsVirtualKeyCode: 32});
    }
    return;
  }
  const point = await cdp.evaluate(`(() => {
    const bounds = ${toggle}.getBoundingClientRect();
    const x = bounds.x + bounds.width / 2;
    const y = bounds.y + bounds.height / 2;
    return ${toggle}.contains(document.elementFromPoint(x, y)) ? {x, y} : null;
  })()`);
  assert.ok(point, '手機按鈕超出畫面或被遮擋');
  await cdp.command('Input.dispatchTouchEvent', {type: 'touchStart', touchPoints: [point]});
  await cdp.command('Input.dispatchTouchEvent', {type: 'touchEnd', touchPoints: []});
}

const mounted = `${frame}.querySelector("canvas")?.width > 0 && !${toggle}.hidden`;
const poster = `${frame}.querySelector("img").naturalWidth > 0 && !${frame}.querySelector("canvas") && ${toggle}.hidden`;
const reduced = (cdp, value) => cdp.command('Emulation.setEmulatedMedia', {features: [
  {name: 'prefers-reduced-motion', value},
]});

async function captureViewport(cdp, output, dimensions) {
  const {name, mobile} = dimensions;
  await cdp.until(mounted, 30000);
  const contexts = await cdp.evaluate(`oceanContexts(${frame}.querySelector('canvas'))`);
  assert.ok(contexts.includes('webgpu') || contexts.includes('webgl2'), '海面未使用圖形渲染後端');
  await screenshot(cdp, output, `${name}-running`);
  const ui = await playRecording(cdp, output, `${name}-ui`, dimensions, async () => {
    await wait(2200);
    await pressToggle(cdp, mobile);
    await cdp.until(`${toggle}.textContent === "恢復背景"`);
    const pausedAt = Date.now() / 1000;
    await screenshot(cdp, output, `${name}-paused`);
    await wait(1300);
    await pressToggle(cdp, mobile);
    await cdp.until(`${toggle}.textContent === "暫停背景"`);
    const resumedAt = Date.now() / 1000;
    await wait(2200);
    return {pausedAt, resumedAt};
  });

  // 只在診斷畫面隱藏前景與可讀性漸層，避免頁首、文字或游標造成海面像素誤判。
  await cdp.evaluate(`(() => {
    const style = document.createElement('style');
    style.id = 'ocean-capture-mask';
    style.textContent = 'body > :not(#great-wave-frame){visibility:hidden!important} #great-wave-frame{z-index:9999!important} #great-wave-frame::after{display:none!important}';
    document.head.append(style);
  })()`);
  const oceanA = await screenshot(cdp, output, `${name}-ocean-a`);
  await wait(650);
  assert.notEqual(await screenshot(cdp, output, `${name}-ocean-b`), oceanA, `${name}: 海面像素未隨時間改變`);
  const sea = await playRecording(cdp, output, `${name}-ocean`, dimensions, () => wait(6500));
  await cdp.evaluate(`${toggle}.click()`);
  await cdp.until(`${toggle}.textContent === "恢復背景"`);
  const paused = await screenshot(cdp, output, `${name}-ocean-paused-a`);
  await wait(650);
  assert.equal(await screenshot(cdp, output, `${name}-ocean-paused-b`), paused, `${name}: 暫停後海面仍在動`);
  await cdp.evaluate(`${toggle}.click()`);
  await cdp.until(`${toggle}.textContent === "暫停背景"`);
  await wait(650);
  assert.notEqual(await screenshot(cdp, output, `${name}-ocean-resumed`), paused, `${name}: 恢復後海面沒有動`);
  await cdp.evaluate('document.getElementById("ocean-capture-mask").remove()');
  await reduced(cdp, 'reduce');
  await cdp.until(poster);
  await screenshot(cdp, output, `${name}-reduced`);
  return {name, width: dimensions.width, height: dimensions.height, contexts, ui, sea};
}

async function withBrowser(url, graphics, output, tailwind) {
  const profile = await mkdtemp(join(tmpdir(), 'uav-ocean-chrome-'));
  const chrome = spawn(process.env.CHROME_BIN || 'google-chrome', [
    '--headless', '--no-sandbox', '--disable-dev-shm-usage', '--disable-background-networking',
    '--remote-debugging-pipe', '--no-proxy-server', `--user-data-dir=${profile}`,
    ...{
      hardware: ['--enable-unsafe-webgpu', '--use-angle=gl', '--ignore-gpu-blocklist'],
      software: ['--disable-webgpu', '--enable-unsafe-swiftshader', '--use-angle=swiftshader'],
      'no-gpu': ['--disable-webgpu', '--disable-webgl', '--disable-gpu'],
    }[graphics],
  ], {stdio: ['ignore', 'ignore', 'ignore', 'pipe', 'pipe']});
  const cdp = new Cdp(chrome);
  const exited = new Promise(resolve => chrome.once('close', resolve));
  chrome.on('error', error => console.error(error.message));
  let fixturePump;
  try {
    await cdp.start('about:blank');
    await cdp.command('Fetch.enable', {patterns: [{urlPattern: 'https://*'}]});
    let cursor = cdp.eventLog.length;
    fixturePump = setInterval(() => {
      while (cursor < cdp.eventLog.length) {
        const {method, params} = cdp.eventLog[cursor++];
        if (method !== 'Fetch.requestPaused') continue;
        const {requestId, request} = params;
        const remote = new URL(request.url);
        const response = tailwind && remote.origin === 'https://cdn.tailwindcss.com' && remote.pathname === '/'
          ? cdp.command('Fetch.fulfillRequest', {requestId, responseCode: 200,
            responseHeaders: [{name: 'Content-Type', value: 'application/javascript'}], body: tailwind.toString('base64')})
          : cdp.command('Fetch.failRequest', {requestId, errorReason: 'BlockedByClient'});
        response.catch(error => console.error(error.message));
      }
    }, 15);
    await cdp.command('Page.addScriptToEvaluateOnNewDocument', {source: offlineSetup});
    const {gpu} = await cdp.command('SystemInfo.getInfo', {}, null);
    const report = {graphics, glRenderer: gpu.auxAttributes?.glRenderer, devices: gpu.devices,
      uiStyles: tailwind ? {tailwindSha256: sha256(tailwind)} : {status: 'BLOCKED', reason: '未提供完整 Tailwind 樣式'}, viewports: []};
    await writeFile(join(output, `${graphics}.json`), JSON.stringify(report, null, 2) + '\n');
    for (const dimensions of viewport) {
      const {name, width, height, mobile} = dimensions;
      await cdp.command('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 1, mobile});
      await cdp.command('Emulation.setTouchEmulationEnabled', {enabled: mobile});
      await reduced(cdp, 'no-preference');
      await cdp.command('Page.navigate', {url});
      await cdp.until(`document.readyState === "complete" && innerWidth === ${width} && innerHeight === ${height}
        && document.querySelector('input[name=appearance][value=wave]') && ${toggle}`);
      await cdp.evaluate('document.querySelector("input[name=appearance][value=wave]").click()');
      await cdp.waitForStyles('#great-wave-frame', {position: 'fixed', pointerEvents: 'none', display: 'block'});
      if (tailwind) {
        await cdp.evaluate(`(() => {
          const probe = document.createElement('div');
          probe.id = 'ocean-style-probe';
          probe.className = 'flex';
          probe.style.visibility = 'hidden';
          document.body.append(probe);
        })()`);
        await cdp.waitForStyles('#ocean-style-probe', {display: 'flex'});
        await cdp.evaluate('document.getElementById("ocean-style-probe").remove()');
      }
      if (graphics === 'no-gpu') {
        await cdp.until('performance.getEntriesByType("resource").some(entry => entry.name.includes("/vendor/wave-parallax.mjs"))');
        await wait(1000);
        assert.ok(await cdp.evaluate(poster), `${name}: 關閉 GPU 後應顯示靜態原圖並隱藏暫停按鈕`);
        await screenshot(cdp, output, `${name}-no-gpu`);
        report.viewports.push({name, width, height, static: true});
      } else {
        report.viewports.push(await captureViewport(cdp, output, dimensions));
      }
      await writeFile(join(output, `${graphics}.json`), JSON.stringify(report, null, 2) + '\n');
    }
  } finally {
    clearInterval(fixturePump);
    cdp.close();
    chrome.kill();
    await exited;
    await rm(profile, {recursive: true, force: true, maxRetries: 3});
  }
}

async function main() {
  const [revision, container, evidence, graphics = 'hardware'] = process.argv.slice(2);
  assert.ok(revision && container && evidence && ['hardware', 'software'].includes(graphics),
    '用法：node capture.cjs <commit> <preview container> <new evidence directory> [hardware|software]');
  const output = resolve(evidence);
  await mkdir(output);
  const tailwind = process.env.OCEAN_TAILWIND_JS && await readFile(process.env.OCEAN_TAILWIND_JS);
  const identity = await identify(revision, container);
  await writeFile(join(output, 'candidate.json'), JSON.stringify(identity, null, 2) + '\n');
  await withBrowser(identity.url, graphics, output, tailwind);
  await withBrowser(identity.url, 'no-gpu', output, tailwind);
  const uiState = tailwind ? '介面樣式探針通過，待獨立影像審查。' : '完整介面樣式驗收 BLOCKED。';
  console.log(`海面像素、暫停／恢復及靜態備援檢查通過。${uiState}證據位於 ${output}`);
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
