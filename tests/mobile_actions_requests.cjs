const assert = require('node:assert/strict');
const {isReadOnlyPreview} = require('../tools/web-ci/check_mobile_actions.cjs');

const origin = 'http://127.0.0.1:8080';
const request = (path, body, method = 'POST') => ({url: origin + path, method, postData: JSON.stringify(body)});
const video = 'https://example.invalid/mobile-check';
assert.equal(isReadOnlyPreview(request('/api/duplicates/lookup', {urls:[video]}), origin), true);
assert.equal(isReadOnlyPreview(request('/api/download/batch', {action:'preview'}), origin), true);
for (const action of ['nas_space', 'staging_status']) {
  assert.equal(isReadOnlyPreview(request('/api/download/action', {action}), origin), true);
}
for (const denied of [
  request('/api/download/batch', {action:'submit'}),
  request('/api/download/action', {action:'clear_completed'}),
  request('/api/settings', {resolution:'1080'}),
  request('/api/duplicates/scan', {root:'nas'}),
  request('/api/duplicates/recycle', {id:1}),
  request('/api/duplicates/lookup?mutate=1', {urls:[video]}),
  request('/api/duplicates/lookup', {urls:[video], action:'submit'}),
  request('/api/duplicates/lookup', {urls:['https://example.invalid/other']}),
  request('/api/duplicates/lookup', {urls:[video]}, 'PUT'),
  {url:'http://other.invalid/api/duplicates/lookup', method:'POST', postData:JSON.stringify({urls:[video]})},
  {url:origin + '/api/duplicates/lookup', method:'POST', postData:'{'},
]) assert.equal(isReadOnlyPreview(denied, origin), false, JSON.stringify(denied));
console.log('Mobile acceptance request boundary: PASS');
