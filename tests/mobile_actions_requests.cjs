const assert = require('node:assert/strict');
const vm = require('node:vm');
const {isReadOnlyPreview} = require('../tools/web-ci/check_mobile_actions.cjs');
const {Cdp} = require('./subtitle_cdp.cjs');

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
  request('/api/download/action', {action:'force_clear_staging'}),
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

Cdp.prototype.waitForStyles.call({
  async until(condition) {
    const isReady = (element, backgroundColor) => vm.runInNewContext(condition, {
      document:{querySelector:() => element}, getComputedStyle:() => ({backgroundColor}),
    });
    assert.equal(isReady(null, 'rgb(56, 31, 43)'), false);
    assert.equal(isReady({}, 'rgba(0, 0, 0, 0)'), false);
    assert.equal(isReady({}, 'rgb(56, 31, 43)'), true);
  },
}, '#staging-force-clear-description > p', {backgroundColor:'rgb(56, 31, 43)'})
  .then(() => console.log('Mobile request boundary and screenshot style readiness: PASS'))
  .catch(error => {console.error(error); process.exitCode = 1;});
