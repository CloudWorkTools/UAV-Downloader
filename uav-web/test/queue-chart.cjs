const {spawn} = require('node:child_process');
const {Cdp} = require('../../tests/subtitle_cdp.cjs');
const root = require('node:path').resolve(__dirname, '../..');
const moduleFile = process.argv[2] || 'queue-chart-pixi.mjs';
const chrome = spawn(process.env.CHROME_BIN || 'google-chrome', [
  '--headless', '--no-sandbox', '--allow-file-access-from-files',
  '--enable-unsafe-swiftshader', '--use-gl=angle', '--use-angle=swiftshader',
  '--remote-debugging-pipe', '--user-data-dir=/tmp/uav-graphics-chrome-' + process.pid,
], {stdio: ['ignore', 'ignore', 'ignore', 'pipe', 'pipe']});
(async () => {
  const page = new Cdp(chrome);
  await page.start('file://' + root + '/uav-web/frontend/index.html');
  const output = await page.evaluate(`(async () => {
    const {createQueueChart} = await import('./${moduleFile}');
    let lost = 0;
    const chart = await createQueueChart(() => { lost += 1; });
    document.body.append(chart.canvas);
    chart.render([{count: 2,color: '#65c8ff'}, {count: 1,color: '#fbbf24'}, {count: 0,color: '#6ee7b7'}, {count: 3,color: '#fb8ea0'}], 360);
    const gl = chart.canvas.getContext('webgl2') || chart.canvas.getContext('webgl');
    if (!gl) throw Error('no WebGL context');
    const pixels = new Uint8Array(gl.drawingBufferWidth * gl.drawingBufferHeight * 4);
    gl.readPixels(0, 0, gl.drawingBufferWidth, gl.drawingBufferHeight, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
    if (!pixels.some((value,index) => index % 4 === 3 && value)) throw Error('render has no visible pixels');
    if (Math.abs(chart.canvas.getBoundingClientRect().width - 360) > 1) throw Error('incorrect CSS canvas width');
    if ('${moduleFile}' === 'queue-chart-pixi.mjs') {
      if (Math.abs(chart.canvas.getBoundingClientRect().height - 20) > 1) throw Error('summary bar should be 20 CSS pixels tall');
      const rgba = (x, y) => {
        const offset = (y * gl.drawingBufferWidth + x) * 4;
        return [...pixels.slice(offset, offset + 4)];
      };
      const scale = gl.drawingBufferWidth / 360;
      const center = Math.round(10 * scale);
      const colorAt = x => rgba(Math.round(x * scale), center).slice(0, 3).join(',');
      if (colorAt(20) !== '101,200,255' || colorAt(140) !== '251,191,36' ||
          colorAt(260) !== '251,142,160') throw Error('segments must reflect nonzero counts in order');
      if (rgba(Math.round(118 * scale), center)[3] !== 0) throw Error('segments must have a visible gap');
      chart.render([{count: 0,color: '#65c8ff'}, {count: 0,color: '#fbbf24'}, {count: 0,color: '#6ee7b7'}, {count: 0,color: '#fb8ea0'}], 360);
      const empty = new Uint8Array(pixels.length);
      gl.readPixels(0, 0, gl.drawingBufferWidth, gl.drawingBufferHeight, gl.RGBA, gl.UNSIGNED_BYTE, empty);
      if (empty.some((value,index) => index % 4 === 3 && value)) throw Error('empty summary must not draw fake segments');
    }
    gl.getExtension('WEBGL_lose_context').loseContext();
    await new Promise(resolve => setTimeout(resolve, 100));
    if (lost !== 1) throw Error('context-loss callback did not fire');
    chart.destroy();
    chart.destroy();
    if (chart.canvas.isConnected) throw Error('canvas remains attached');
    return { width: 360, contextLostCallbacks: lost };
  })()`);
  console.log(moduleFile, 'PASS', JSON.stringify(output));
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
}).finally(() => chrome.kill());
