// Exercise the actual dialog in Chrome, including cancellation and stale responses.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {spawnSync} = require('node:child_process');
const html = fs.readFileSync('uav-web/frontend/index.html', 'utf8');
const dialog = html.slice(html.indexOf('  <dialog id="download-batch-dialog"'), html.indexOf('  <script src="/download-batch.js"'));
const temporary = fs.mkdtempSync(path.join(os.tmpdir(), 'uav-batch-'));
try {
  const page = path.join(temporary, 'test.html');
  fs.writeFileSync(page, '<body>' + dialog + '<script>' + fs.readFileSync('uav-web/frontend/download-batch.js', 'utf8') + `
    const check = (condition, message) => {if (!condition) throw Error(message);};
    const tick = () => new Promise(resolve => setTimeout(resolve, 0));
    const field = id => document.getElementById('batch-' + id);
    const encodedPath = 'smb://nas/videos/%E4%B8%AD%E6%96%87%20folder';
    if (window.formatStoragePath(encodedPath) !== 'smb://nas/videos/中文 folder') throw Error('SMB path must display readable text');
    if (window.formatStoragePath('/downloads/100%20literal') !== '/downloads/100%20literal') throw Error('Local path must stay literal');
    if (window.formatStoragePath('smb://nas/100%folder') !== 'smb://nas/100%folder') throw Error('Malformed escapes must remain visible');
    const dialog = document.getElementById('download-batch-dialog');
    const requests = [];
    const moveKey = 'c'.repeat(64);
    let lookupFails = false;
    let fail = false, lost = false, busy = false, overwriteBusy = false, conflictOnSubmit = false, slow, query = '台北空拍', received;
    window.fetch = async (url, options) => {
      if (url === '/api/duplicates/lookup') {
        const urls = JSON.parse(options.body).urls;
        if (lookupFails) return {ok:false,json:async()=>({error:'磁碟離線'})};
        const matches = Object.fromEntries(urls.map(value => {
          let result = {skip:false, matches:[]};
          if (value.endsWith('/force') || value.endsWith('/other-resolution')) {
            result = {skip:value.endsWith('/force'), matches:[{path:encodedPath, location:'smb://nas/videos/%E4%B8%AD%E6%96%87', root_id:'nas', confirmed:true, source:value},
              {path:'/media/share/ABP-123.mp4', location:'/media/share', root_id:'nas', confirmed:true, source:value},
              {path:'/downloads/ABP-123.mp4', location:'/downloads', root_id:'download', confirmed:true, source:value, move_key:moveKey},
              {path:'/downloads/ABP-124.mp4', location:'/downloads', root_id:'download', confirmed:true, source:value},
              {path:'/previous/ABP-123.mp4', location:'/previous', confirmed:false, source:value}]};
          } else if (value.endsWith('/same-code')) {
            result.matches = [{path:'/videos/ABP-123.mp4', confirmed:true, source:'https://another.example/ABP-123'}];
          } else if (value.endsWith('/missing-copy')) {
            result.matches = [{path:'/videos/ABP-123.mp4', confirmed:false, source:value}];
          } else if (value.endsWith('/history')) {
            result.history = true;
          }
          return [value, result];
        }));
        return {ok:true,json:async()=>({matches})};
      }
      check(url === '/api/download/batch', 'Wrong endpoint');
      const body = JSON.parse(options.body);
      requests.push(body);
      if (body.name === 'slow') await new Promise(resolve => {slow = resolve;});
      if (conflictOnSubmit && body.action === 'submit') {conflictOnSubmit=false; overwriteBusy=true; return {ok:false,status:400,json:async()=>({error:'此資料夾有未完成的覆寫任務，請待任務結束後再追加'})};}
      if (lost && body.action === 'submit') {
        const failure = lost; lost = false;
        if (failure === 'network') throw Error('connection lost');
        return {ok:false, status:failure, json:async()=>({error:'提交失敗'})};
      }
      if (fail && body.action === 'submit') return {ok:false, status:400, json:async()=>({error:'磁碟離線'})};
      return {ok:true,json:async()=>({success:true, name:body.name, base_destination:'/downloads', destination:body.storage === 'settings' ? '/downloads' : '/downloads/' + body.name,
        exists:body.name === '台北空拍', file_count:2, can_submit:!busy || (body.policy === 'merge' && !overwriteBusy), busy, overwrite_busy:overwriteBusy,
        moves:body.move_items?.map(item=>({url:item.url,status:'moved'})),
        tasks:body.urls?.length ? [{task_id:'test',dest:'/downloads/' + body.name}] : []})};
    };
    const batch = createDownloadBatch({getQuery:()=>query,onTasks:tasks=>{received=tasks;}});
    (async () => {
      const statusResult = batch.open(['/other-resolution', '/same-code', '/missing-copy', '/history', '/new'].map(path => 'https://example.com' + path));
      await tick();
      const groups = [...field('download-groups').children];
      check(groups.map(group => group.querySelector('.batch-group-title').textContent).join() === '尚未下載,待確認,已下載',
        'Download eligibility must not determine the displayed status');
      check(groups.every(group => !group.open), 'Status groups must start collapsed');
      check(groups.map(group => group.querySelector('.batch-group-count').textContent).join() === '已選 1／1 部,已選 3／3 部,已選 1／1 部',
        'Collapsed summaries must show selected and total counts');
      check(field('selected-count').textContent === '已選 5 部', 'Overall selection count missing');
      groups[2].querySelector('summary').click();
      const downloaded = groups[2].querySelector('input');
      check([...groups[2].querySelectorAll('.batch-choice-note')].map(note => note.textContent).join() ===
        'NAS · smb://nas/videos/中文,NAS · /media/share,下載空間 · /downloads', 'Show confirmed storage roots once, including a mounted NAS');
      check(groups[2].open && downloaded.checked, 'Expanding status must not change selection');
      downloaded.click();
      groups[2].querySelector('summary').click();
      check(!groups[2].open && groups[2].querySelector('.batch-group-count').textContent === '已選 0／1 部' &&
        field('selected-count').textContent === '已選 4 部', 'Collapsing must retain the selection and updated counts');
      groups[2].querySelector('summary').click();
      const details = groups[2].querySelector('td details');
      check(!details.open && details.textContent.includes('smb://nas/videos/中文 folder'), 'File details must be collapsed and use a readable path');
      details.querySelector('summary').click();
      check(details.open && details.querySelectorAll('button').length === 9, 'Expanded details must offer copy and play');
      check(groups[1].querySelectorAll('tr')[2].querySelectorAll('button').length === 1, 'An unconfirmed copy must only offer copy');
      field('cancel').click(); await statusResult;
      lookupFails = true;
      const failedLookupResult = batch.open(['https://example.com/new']); await tick();
      check(field('download-groups').hidden && field('submit').disabled && field('lookup-status').textContent.includes('磁碟離線'),
        'Lookup failure must display the error and block submission');
      field('cancel').click(); await failedLookupResult;
      lookupFails = false;
      let forceResult = batch.open(['https://example.com/force', 'https://example.com/new', 'https://example.com/history']); await tick();
      check(field('move-duplicates').checked && field('duplicates').textContent.includes('預定搬移'), 'Duplicate move default missing');
      field('download-groups').lastElementChild.querySelector('input').click();
      await tick();
      field('submit').click(); await tick(); await tick();
      check(await forceResult === true, 'Force download did not complete');
      check(requests.at(-1).force_urls[0] === 'https://example.com/force', 'Force choice missing from submission');
      check(requests.at(-1).urls.join() === 'https://example.com/force,https://example.com/new,https://example.com/history',
        'Grouping must preserve the original batch order');
      requests.length = 0;
      const movedResult = batch.open(['https://example.com/force']); await tick();
      field('submit').click(); await tick(); await tick();
      check(JSON.stringify(requests.at(-1).move_items) === JSON.stringify([{url:'https://example.com/force',copies:[moveKey]}]),
        'Default move must submit the verified copy without downloading');
      check(requests.at(-1).urls.length === 0 && field('status').textContent.includes('已搬移 1 部'),
        'Move-only submission must report its result');
      field('cancel').click(); check(await movedResult === true, 'Move outcome did not settle');
      requests.length = 0;
      const mixedResult = batch.open(['https://example.com/force', 'https://example.com/new']); await tick();
      field('submit').click(); await tick(); await tick();
      check(JSON.stringify(requests.at(-1).move_items) === JSON.stringify([{url:'https://example.com/force',copies:[moveKey]}]) &&
        JSON.stringify(requests.at(-1).urls) === JSON.stringify(['https://example.com/new']), 'Mixed batch must move the verified copy and download the new URL');
      check(dialog.open && field('status').textContent.includes('已搬移 1 部') && field('status').textContent.includes('已送入下載佇列'),
        'Mixed batch must show both outcomes');
      field('cancel').click(); check(await mixedResult === true, 'Mixed batch did not settle');
      requests.length = 0;
      const skippedResult = batch.open(['https://example.com/force']); await tick();
      field('move-duplicates').click();
      field('submit').click(); await tick();
      check(dialog.open && field('status').textContent.includes('全部略過'), 'All skipped needs an explanation');
      check(!requests.some(body => body.action === 'submit'), 'All skipped must not submit');
      field('cancel').click(); await skippedResult;
      requests.length = 0;
      const partialResult = batch.open(['https://example.com/a','https://example.com/b']); await tick();
      field('download-groups').querySelector('input').click();
      field('submit').click(); await tick(); await tick();
      check(await partialResult === true, 'Partial selection did not submit');
      check(JSON.stringify(requests.at(-1).urls) === JSON.stringify(['https://example.com/b']), 'Skipped item was submitted');
      requests.length = 0;
      let result = batch.open(['https://example.com/a','https://example.com/b']);
      await tick();
      check(field('name').value === '台北空拍', 'Query was not prefilled');
      check(field('base-destination').textContent === '/downloads', 'Configured path is not visible beside the choice');
      check(field('storage-settings').isConnected && field('storage-query').checked, 'Storage choices are not visible together');
      query = 'edited draft';
      check(field('name').value === '台北空拍', 'Open batch query changed');
      check(!field('conflict').hidden, 'Existing folder choices missing');
      field('cancel').click();
      check(await result === false, 'Cancel submitted a batch');
      check(requests.every(body=>body.action==='preview'), 'Cancel mutated queue');
      busy = true;
      result = batch.open(['https://example.com/append']); await tick();
      field('policy').value = 'merge'; field('policy').dispatchEvent(new Event('input',{bubbles:true})); await tick();
      check(!field('submit').disabled && field('status').textContent === '將追加至此資料夾，相同影片會略過。', 'Busy merge must allow append with accurate status');
      field('policy').value = 'overwrite'; field('policy').dispatchEvent(new Event('input',{bubbles:true})); await tick();
      check(field('submit').disabled && field('status').textContent.includes('合併'), 'Busy overwrite must be blocked');
      field('policy').value = 'merge'; field('policy').dispatchEvent(new Event('input',{bubbles:true})); await tick();
      conflictOnSubmit = true;
      const beforeConflict = requests.filter(body=>body.action==='submit').length;
      field('submit').click(); field('submit').click(); await tick(); await tick();
      check(dialog.open && field('name').value === 'edited draft', 'Conflict must preserve open dialog and name');
      check(field('submit').disabled && field('status').textContent.includes('覆寫任務'), 'New overwrite conflict must block retry');
      check(requests.filter(body=>body.action==='submit').length === beforeConflict + 1, 'Conflict double click submitted twice');
      overwriteBusy = false;
      field('policy').dispatchEvent(new Event('input',{bubbles:true})); await tick();
      check(!field('submit').disabled, 'Merge must recover after overwrite finishes');
      field('cancel').click(); await result;
      busy = false;
      requests.length = 0;
      result = batch.open(['https://example.com/a']);
      field('name').value = 'slow'; field('name').dispatchEvent(new Event('input',{bubbles:true}));
      field('name').value = 'latest'; field('name').dispatchEvent(new Event('input',{bubbles:true}));
      await tick(); slow(); await tick();
      check(field('destination').textContent === '/downloads/latest', 'Stale preview replaced latest destination');
      field('policy').value = 'overwrite'; field('policy').dispatchEvent(new Event('input',{bubbles:true}));
      await tick();
      check(field('submit').textContent === '覆寫並下載', 'Overwrite lacks explicit button');
      fail = true;
      field('submit').click(); await tick(); await tick();
      check(dialog.open && field('name').value === 'latest', 'Failed submission lost edit');
      check(field('status').textContent.includes('磁碟離線'), 'Submission error missing');
      fail = false;
      field('submit').click(); field('submit').click();
      check(field('cancel').disabled, 'Cancel enabled during submission');
      await tick(); await tick();
      check(await result === true, 'Submission did not resolve');
      check(received[0].dest === '/downloads/latest', 'Returned tasks not rendered');
      const submits = requests.filter(body=>body.action==='submit');
      check(submits.length === 2, 'Double click submitted more than once');
      check(submits[0].request_id === submits[1].request_id, 'Retry lost batch identity');
      for (const failure of ['network', 502, 403]) {
        result = batch.open(['https://example.com/lost-' + failure]); await tick();
        lost = failure;
        field('submit').click(); await tick(); await tick();
        check(dialog.open && field('name').disabled === (failure !== 403), 'Unexpected controls after failure: ' + failure);
        check(field('status').textContent.includes(failure === 403 ? '重新確認' : '同一批任務'), 'Recovery message missing: ' + failure);
        const original = requests.filter(body => body.action === 'submit').at(-1);
        field('submit').click(); await tick(); await tick();
        check(await result === true, 'Retry did not complete: ' + failure);
        check(JSON.stringify(requests.filter(body => body.action === 'submit').at(-1)) === JSON.stringify(original), 'Retry changed the request: ' + failure);
      }
      result = batch.open(['https://example.com/b']); await tick();
      const editedName = field('name').value;
      field('storage-settings').click();
      await tick();
      check(field('name').disabled && field('policy').value==='merge', 'Settings folder incorrectly creates suffix');
      check(field('destination').textContent === '/downloads', 'Settings option did not use configured path');
      field('storage-query').click(); await tick();
      check(!field('name').disabled && field('name').value === editedName, 'Switching storage lost the editable folder name');
      check(field('policy').value === 'new', 'Query folder did not restore new-folder default');
      dialog.dispatchEvent(new Event('cancel',{cancelable:true}));
      dialog.close(); await result;
      result = batch.open(['https://example.com/remember']); await tick();
      field('storage-settings').click(); await tick();
      field('cancel').click(); await result;
      result = batch.open(['https://example.com/remember-again']); await tick();
      check(field('storage-settings').checked && field('name').disabled, 'Storage choice was not remembered');
      check(localStorage.getItem('uav-download-storage') === 'settings', 'Storage choice was not persisted');
      field('storage-query').click(); await tick();
      field('cancel').click(); await result;
      query = '新的搜尋條件';
      result = batch.open(['https://example.com/query-again']); await tick();
      check(field('storage-query').checked && field('name').value === query && !field('name').disabled, 'Query choice did not reuse the new search');
      field('name').value = '自己命名'; field('name').dispatchEvent(new Event('input',{bubbles:true})); await tick();
      check(field('destination').textContent === '/downloads/自己命名', 'Edited name did not update destination');
      field('cancel').click(); await result;
      localStorage.setItem('uav-download-storage', 'settings');
      dialog.replaceWith(dialog.cloneNode(true));
      const restored = createDownloadBatch({getQuery:()=>query,onTasks:()=>{}});
      const restoredResult = restored.open(['https://example.com/reload']); await tick();
      check(field('storage-settings').checked && field('name').disabled, 'New controller did not restore the persisted choice');
      field('cancel').click(); await restoredResult;
      document.body.innerHTML='<p>BATCH_TEST_PASS</p>';
    })().catch(error=>{document.body.innerHTML='<p>BATCH_TEST_FAIL: '+error.message+'</p>';});
  </script>`);
  const result = spawnSync(process.env.CHROME_BIN || 'google-chrome', ['--headless','--no-sandbox','--disable-gpu','--no-first-run',
    '--window-size=390,844','--user-data-dir='+path.join(temporary,'profile'),'--dump-dom','--virtual-time-budget=2000','file://'+page],
    {encoding:'utf8',timeout:20000,maxBuffer:4*1024*1024});
  assert.ifError(result.error);
  assert.equal(result.status,0,result.stderr);
  const output=result.stdout.replace(/<script[\s\S]*?<\/script>/g,'');
  assert.match(output, /<p>BATCH_TEST_PASS<\/p>/, output);
  console.log('Download dialog, cancel, stale preview, overwrite, retry and double submit: PASS');
} finally { fs.rmSync(temporary,{recursive:true,force:true}); }
