import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import http from 'node:http';
import {once} from 'node:events';
import test from 'node:test';
import {clean, filters, queueUrl, taskLine} from './queue.js';

test('任務顯示保留繁中、過濾控制字元並正確處理未知進度', () => {
  const task = {name: '潮汐\x1b[31m邊界\x1b[0m\n\u202e', status: 'downloading', progress: 64, total_segments: 100};
  assert.equal(taskLine(task), '潮汐邊界 · 下載中 · 64%');
  assert.equal(taskLine({...task, total_segments: 0}), '潮汐邊界 · 下載中');
  assert.equal(taskLine({url: 'https://example.invalid/video?token=private', status: 'constructor'}), '下載任務 · constructor');
  assert.equal(clean('\x1b]52;c;SGVsbG8=\x07影片'), '影片');
  assert.equal(filters[1].matches('uploading'), true);
  assert.equal(filters[2].matches('paused'), true);
  assert.equal(filters[3].matches('completed'), true);
});

test('位址檢查拒絕內嵌帳密及明文遠端', () => {
  assert.equal(queueUrl('http://127.0.0.1:8080/base/').href, 'http://127.0.0.1:8080/base/api/download/tasks');
  assert.equal(queueUrl('https://example.org').href, 'https://example.org/api/download/tasks');
  assert.throws(() => queueUrl('http://example.org'));
  assert.throws(() => queueUrl('https://name:password@example.org'));
});

test('非互動輸出為單次唯讀請求並回報錯誤', async () => {
  let invalid = false;
  const requests = [];
  const server = http.createServer((request, response) => {
    requests.push([request.method, request.url]);
    response.setHeader('content-type', 'application/json');
    response.end(JSON.stringify(invalid ? {tasks: 'wrong'} : {tasks: [
      {task_id: '1', name: '潮汐\x1b[31m邊界', status: 'downloading', progress: 64, total_segments: 100},
    ]}));
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const url = `http://127.0.0.1:${server.address().port}`;
  const run = () => new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ['index.js', '--url', url], {cwd: import.meta.dirname});
    let output = '';
    let error = '';
    child.stdout.on('data', value => { output += value; });
    child.stderr.on('data', value => { error += value; });
    child.on('error', reject);
    child.on('close', code => resolve({code, output, error}));
  });
  try {
    const success = await run();
    assert.equal(success.code, 0);
    assert.match(success.output, /潮汐邊界 · 下載中 · 64%/);
    assert.doesNotMatch(success.output, /\x1b/);
    assert.deepEqual(requests, [['GET', '/api/download/tasks']]);
    invalid = true;
    const failure = await run();
    assert.equal(failure.code, 1);
    assert.match(failure.error, /任務格式不正確/);
  } finally {
    server.close();
  }
});
