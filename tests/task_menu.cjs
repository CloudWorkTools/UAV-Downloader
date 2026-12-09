// Real DOM regression: progress updates must not replace an open task menu.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {spawnSync} = require('node:child_process');
const html = fs.readFileSync('uav-web/frontend/index.html', 'utf8');
const script = html.slice(html.indexOf('    let currentSite'), html.lastIndexOf('    // Init'));
const fixture = html.slice(html.indexOf('<body'), html.indexOf('  <script>\n    let currentSite')).replace(/<script[\s\S]*?<\/script>/g, '');
const temporary = fs.mkdtempSync(path.join(os.tmpdir(), 'uav-task-menu-'));
try {
  const page = path.join(temporary, 'test.html');
  fs.writeFileSync(page, fixture + '<script>' +
    fs.readFileSync('uav-web/frontend/download-batch.js', 'utf8') +
    fs.readFileSync('uav-web/frontend/video-selection.js', 'utf8') +
    fs.readFileSync('uav-web/frontend/task-selection.js', 'utf8') +
    fs.readFileSync('uav-web/frontend/queue-summary.js', 'utf8') +
    fs.readFileSync('uav-web/frontend/duplicates.js', 'utf8') + script + `
    const check = (condition, message) => { if (!condition) throw new Error(message); };
    (async () => {
      const issues = [
        {task_id:'space', name:'等待', status:'pending', phase:'等待暫存空間', staging_dir:'/tmp/staging'},
        {task_id:'source', name:'來源', status:'failed', error:'剩餘 2 個片段無法下載（HTTP 403）', can_force_merge:true},
        {task_id:'storage', name:'儲存', status:'failed', error:'儲存寫入錯誤: NAS 寫入失敗'},
        {task_id:'normal', name:'一般', status:'pending'},
      ];
      renderTasks(issues);
      document.getElementById('queue-issues-button').click();
      const issueRows = document.getElementById('tasks-container');
      check(issueRows.querySelectorAll('.queue-task-row').length === 3, 'Issue filter must include failures and space waits only');
      check(issueRows.textContent.includes('來源拒絕或阻擋') && issueRows.textContent.includes('儲存寫入失敗'), 'Issue reasons must be visible');
      check(issueRows.textContent.includes('更新容量') && issueRows.textContent.includes('重試') && issueRows.textContent.includes('強制合併'), 'Eligible actions must be visible');
      check(!issueRows.querySelector('input[data-task-id=normal]'), 'Ordinary pending task must stay outside issue filter');
      document.querySelector('#queue-summary-filter button').click();
      const task = {task_id:'menu-test', status:'downloading', name:'Test video', progress:10, total_segments:100};
      renderTasks([task]);
      const toolbar = document.getElementById('queue-batch-actions');
      const deleteSelected = document.getElementById('delete-tasks-button');
      check(toolbar.hidden, 'Batch actions should only appear for a selection');
      document.getElementById('select-tasks-button').click();
      check(document.getElementById('queue-selection-count').textContent === '已選 1 項', 'Selected count must update');
      check(deleteSelected.disabled, 'Selection without eligible output cannot be deleted');
      document.getElementById('queue-selection-mode').click();
      check(toolbar.hidden && !document.querySelector('#tasks-container input').checked, 'Clearing selection must hide the dock');
      const menu = document.querySelector('#tasks-container details');
      menu.querySelector('summary').click();
      await new Promise(resolve => setTimeout(resolve, 0));
      const button = menu.querySelector('button');
      button.focus();
      for (let progress = 11; progress <= 20; progress++) renderTasks([{...task, progress}], true);
      check(menu.isConnected && menu.open, 'Background update replaced or closed the open menu');
      check(document.activeElement === button, 'Background update lost keyboard focus');
      check(latestDownloadTasks[0].progress === 20, 'Latest task snapshot was lost');
      menu.querySelector('summary').click();
      await new Promise(resolve => setTimeout(resolve, 30));
      check(document.getElementById('tasks-container').textContent.includes('20%'), 'Closing menu did not apply latest progress');
      const completed = {...task, task_id:'finished', status:'completed', can_delete_output:true};
      renderTasks([task, completed]);
      const completedBox = document.querySelector('input[data-task-id=finished]');
      completedBox.click();
      check(document.getElementById('select-tasks-button').indeterminate, 'One of two selections must show mixed state');
      const safeRemoval = document.getElementById('remove-selected-records-button');
      check(!safeRemoval.disabled, 'Selected completed tasks should enable removing their records');
      document.querySelector('input[data-task-id="menu-test"]').click();
      safeRemoval.click();
      check(document.getElementById('task-remove-running').disabled, 'Record removal must exclude the selected unfinished task');
      const recordRemovalRequests = [];
      window.fetch = async (url, options) => {
        recordRemovalRequests.push(url);
        if (options) check(JSON.stringify(JSON.parse(options.body)) === JSON.stringify({action:'clear_completed', task_ids:['finished']}),
          'Record removal must send only selected completed IDs to clear_completed');
        return {ok:true, json:async () => ({success:true, removed:1, tasks:[task, completed]})};
      };
      await taskSelection.confirmCancel({preventDefault() {}});
      check(recordRemovalRequests.join(',') === '/api/download/action,/api/download/tasks', 'Record removal must keep the existing endpoint contract');
      document.querySelector('input[data-task-id="menu-test"]').click();
      check(!deleteSelected.disabled, 'Visible completed selection should enable complete deletion');
      const filterMenu = document.querySelector('#tasks-container details');
      filterMenu.querySelector('summary').click();
      document.querySelector('[data-queue-group=active]').click();
      check(!filterMenu.open && !filterMenu.isConnected, 'Changing filters must close and replace the row menu');
      check(deleteSelected.disabled, 'A selected output outside the new filter cannot be deleted');
      check(safeRemoval.disabled, 'A selected record outside the new filter cannot be removed');
      check(!document.querySelector('input[data-task-id=finished]'), 'The new filter must apply synchronously');
      document.querySelector('#queue-summary-filter button').click();
      check(!deleteSelected.disabled, 'Removing the filter must re-enable the visible selected output');
      const previewResponses = [];
      window.fetch = (url, options) => {
        check(url === '/api/duplicates/task-delete/preview' && JSON.parse(options.body).task_id === 'finished',
          'The visible selection must preview the completed task');
        return new Promise(resolve => previewResponses.push(resolve));
      };
      const deleteDialog = document.getElementById('duplicate-confirm');
      deleteSelected.focus();
      deleteSelected.click();
      check(deleteDialog.open && previewResponses.length === 1, 'Preview must open its modal while the request is pending');
      deleteDialog.requestClose();
      check(!deleteDialog.open && document.activeElement === deleteSelected && !deleteSelected.disabled,
        'Closing a pending preview must return focus to the available delete trigger');
      deleteSelected.click();
      check(deleteDialog.open && previewResponses.length === 2, 'A second preview must open before the first request resolves');
      previewResponses[1]({ok:false, status:400, json:async () => ({error:'Current preview was rejected'})});
      await new Promise(resolve => setTimeout(resolve, 0));
      previewResponses[0]({ok:false, status:400, json:async () => ({error:'Old preview was rejected'})});
      await new Promise(resolve => setTimeout(resolve, 0));
      const details = document.getElementById('duplicate-batch-rejected').textContent;
      check(details.includes('Current preview was rejected') && !details.includes('Old preview was rejected'),
        'The cancelled preview response must leave the current dialog untouched');
      deleteDialog.requestClose();
      document.querySelector('#tasks-container details').querySelector('summary').click();
      renderTasks([task]);
      check(deleteSelected.disabled && !taskSelection.has('finished'), 'An acknowledged removal must update selection even with a row menu open');
      let requestedAction = '';
      let actionRequests = 0;
      window.fetch = async (_url, options) => {
        requestedAction = JSON.parse(options.body).action;
        actionRequests++;
        return {ok:true, json:async () => ({success:true})};
      };
      const nextMenu = document.querySelector('#tasks-container details');
      nextMenu.querySelector('summary').click();
      nextMenu.querySelector('button[onclick*=taskAction]').click();
      await new Promise(resolve => setTimeout(resolve, 30));
      check(requestedAction === 'pause' && actionRequests === 1, 'Menu action must be submitted exactly once');
      check(!document.querySelector('#tasks-container details[open]'), 'Choosing an action left the menu open');
      const lastMenu = document.querySelector('#tasks-container details');
      lastMenu.querySelector('summary').click();
      renderTasks([], true);
      check(lastMenu.isConnected, 'Task removal interrupted the open menu');
      lastMenu.querySelector('summary').click();
      await new Promise(resolve => setTimeout(resolve, 30));
      check(document.getElementById('tasks-container').textContent.includes('目前沒有下載任務'), 'Closing menu did not apply task removal');
      // Selection and the modal are independent of the replaceable task cards.
      const paused = {...task, status:'paused', progress:20};
      renderTasks([paused]);
      document.querySelector('#tasks-container input[type=checkbox]').click();
      for (let progress = 21; progress <= 30; progress++) renderTasks([{...paused, progress}]);
      check(document.querySelector('#tasks-container input[type=checkbox]').checked, 'Background updates lost the selected task');
      check(!document.getElementById('edit-tasks-button').hidden, 'Selection no longer offers editing');
      let saveRequests = 0;
      window.fetch = async (url, options) => {
        if (url === '/api/settings') return {ok:true, json:async () => ({download_dir:'/downloads'})};
        saveRequests++;
        const payload = JSON.parse(options.body);
        check(payload.task_ids.join() === 'menu-test' && payload.dest === '/downloads/edited', 'Edited selection or destination was lost');
        return {ok:false, json:async () => ({error:'Destination is offline'})};
      };
      document.getElementById('edit-tasks-button').click();
      await new Promise(resolve => setTimeout(resolve, 0));
      const dialog = document.getElementById('task-edit-dialog');
      check(dialog.open, 'Edit dialog did not open');
      const storage = document.getElementById('task-edit-storage');
      storage.value = 'local';
      storage.dispatchEvent(new Event('change'));
      const destination = document.getElementById('task-edit-dest');
      destination.value = '/downloads/edited';
      destination.focus();
      destination.setSelectionRange(11, 17);
      for (let progress = 31; progress <= 40; progress++) renderTasks([{...paused, progress}]);
      check(dialog.open && destination.value === '/downloads/edited', 'Background updates discarded the unfinished edit');
      check(document.activeElement === destination && destination.selectionStart === 11 && destination.selectionEnd === 17, 'Background updates lost the editing focus or text selection');
      document.getElementById('task-edit-save').click();
      await new Promise(resolve => setTimeout(resolve, 0));
      check(saveRequests === 1, 'Edit must be submitted exactly once');
      check(dialog.open && destination.value === '/downloads/edited', 'Failed save discarded the unfinished edit');
      check(document.getElementById('task-edit-status').textContent === 'Destination is offline', 'Failed save did not show the server error');
      dialog.querySelector('button[type=button]').click();
      check(!dialog.open, 'User could not close the edit dialog');
      check(document.getElementById('tasks-container').textContent.includes('40%'), 'Closing edit did not show the latest task data');
      const pending = {...task,task_id:'immediate-test',status:'pending'};
      renderTasks([pending]);
      const immediate = [...document.querySelectorAll('#tasks-container button')].find(button=>button.textContent==='立即下載');
      check(immediate && !immediate.disabled, 'Pending task has no immediate-download action');
      let immediateRequests=0, finishImmediate;
      window.fetch=async(url,options)=>{
        check(url==='/api/download/action', 'Wrong immediate-download endpoint');
        const body=JSON.parse(options.body);
        check(body.action==='start_now' && body.task_id===pending.task_id, 'Wrong immediate action or task');
        immediateRequests++;
        await new Promise(resolve=>{finishImmediate=resolve;});
        return {ok:true,json:async()=>({success:true})};
      };
      immediate.click(); immediate.click();
      await new Promise(resolve=>setTimeout(resolve,0));
      check(immediateRequests===1, 'Immediate action submitted twice');
      finishImmediate();await new Promise(resolve=>setTimeout(resolve,0));
      for(const status of ['paused','failed','cancelled'])check(taskSelection.canAction({...pending,status},'start_now'),'Retryable task cannot start immediately');
      for(const status of ['downloading','completed','skipped','pausing'])check(!taskSelection.canAction({...pending,status},'start_now'),'Active or finished task permits immediate action');
      renderTasks([]);
      check(document.getElementById('edit-tasks-button').hidden, 'Removed task remained editable');
      const mixed = [{...task, task_id:'running', status:'downloading'},
        {...task, task_id:'done', status:'completed'}, {...task, task_id:'waiting', status:'pending'}];
      renderTasks(mixed);
      taskSelection.toggleAll();
      let removalRequests = [];
      window.fetch = async (url, options) => {
        if (!options) return {ok:true,json:async()=>({tasks:mixed.filter(task => task.task_id !== 'done')})};
        const payload = JSON.parse(options.body);
        removalRequests.push(payload);
        check(payload.task_ids.join() === 'done', 'Unchecked categories were submitted');
        return {ok:true,json:async()=>({success:true,accepted:[],skipped:['done'],errors:[]})};
      };
      document.getElementById('cancel-tasks-button').click();
      const removal = document.getElementById('task-remove-dialog');
      check(removal.open, 'Removal categories did not open in a real modal');
      check(['running','completed','waiting'].every(group => document.getElementById('task-remove-' + group + '-count').textContent === '1'), 'Removal counts are incorrect');
      removal.querySelector('button[type=button]').click();
      check(!removal.open && removalRequests.length === 0, 'Returning from the modal changed tasks');
      document.getElementById('cancel-tasks-button').click();
      document.getElementById('task-remove-running').click();
      document.getElementById('task-remove-waiting').click();
      removal.querySelector('button[type=submit]').click();
      await new Promise(resolve => setTimeout(resolve, 0));
      check(!removal.open && removalRequests.length === 1, 'Confirmed category was not processed once');
      check(taskSelection.has('running') && taskSelection.has('waiting') && !taskSelection.has('done'), 'Removal changed unchecked selections');
      taskSelection.clearSelection();
      renderTasks([
        {...task, task_id:'slice-a', can_force_merge:true},
        {...task, task_id:'slice-b', status:'failed', can_force_merge:true},
        {...task, task_id:'no-slices', status:'pending'}
      ]);
      const mergeActions = [];
      window.fetch = async (_url, options) => {
        const payload = JSON.parse(options.body);
        mergeActions.push(payload);
        return {ok:true, json:async () => ({success:true, accepted:payload.task_ids, skipped:[]})};
      };
      const mergeDialog = document.getElementById('task-merge-dialog');
      const mergeMenu = document.querySelector('#tasks-container details');
      mergeMenu.querySelector('summary').click();
      mergeMenu.querySelector('button[onclick*=forceMerge]').click();
      check(mergeDialog.open && document.getElementById('task-merge-count').textContent === '1', 'Single merge must confirm one task');
      mergeDialog.querySelector('button[type=button]').click();
      check(!mergeDialog.open && !mergeActions.length, 'Returning must not submit a merge');
      await new Promise(resolve => setTimeout(resolve, 0));
      document.getElementById('select-tasks-button').click();
      const mergeSelected = document.getElementById('force-merge-selected-button');
      check(mergeSelected.textContent.includes('(2)'), 'Selection must count only tasks with segments');
      mergeSelected.click();
      mergeDialog.querySelector('button[type=submit]').click();
      await new Promise(resolve => setTimeout(resolve, 0));
      document.getElementById('force-merge-all-button').click();
      mergeDialog.querySelector('button[type=submit]').click();
      await new Promise(resolve => setTimeout(resolve, 0));
      check(mergeActions.length === 2 && mergeActions.every(payload => payload.action === 'force_merge' &&
        payload.task_ids.join() === 'slice-a,slice-b'), 'Both batch entries must submit exactly the eligible tasks');
      const merging = {...task, status:'merging', progress:95, downloaded_segments:95,
        phase:'強制合併影片片段', phase_done:12, phase_total:40};
      const taskList = document.getElementById('tasks-container');
      renderTasks([merging]);
      const meter = () => taskList.querySelector('progress');
      check(meter()?.value === 30, 'Force merge must show progress for copied segments');
      check(taskList.textContent.includes('12 / 40') && taskList.textContent.includes('30%') &&
        !taskList.textContent.includes('95%'), 'Force merge must show its own count and percentage');
      renderTasks([{...merging, phase_done:24}]);
      check(meter()?.value === 60, 'Force merge progress must follow new snapshots');
      for (const phase of ['等待強制合併', '重新封裝不完整影片', '儲存不完整影片']) {
        renderTasks([{...merging, phase, phase_done:0, phase_total:0}]);
        check(meter()?.matches(':indeterminate') && taskList.textContent.includes(phase),
          'Unmeasured merge phases must show their label and indeterminate progress');
      }
      renderTasks([{...merging, phase:'合併影片片段', phase_done:36, phase_total:40}]);
      check(meter()?.matches(':indeterminate') && !taskList.textContent.includes('90%'),
        'Late progress from the regular download must not be shown as force merge progress');
      renderTasks([{...merging, status:'completed', force_merged_file:'【強制合併】測試.mp4'}]);
      check(!meter() && taskList.textContent.includes('已下載'), 'Completed merge must remove the progress bar');
      const autoMerge = {...task, progress:100, downloaded_segments:100,
        phase:'合併影片片段', phase_done:12, phase_total:40};
      renderTasks([autoMerge]);
      check(meter()?.value === 30 && taskList.textContent.includes('12 / 40') &&
        taskList.textContent.includes('30%') && !taskList.textContent.includes('100%'),
        'Automatic merge must show its own segment progress');
      renderTasks([{...autoMerge, phase_done:24}]);
      check(meter()?.value === 60, 'Automatic merge progress must follow new snapshots');
      for (const phase of ['重新封裝 MP4，讀取及寫回目的地', '儲存合成影片']) {
        renderTasks([{...autoMerge, phase, phase_done:24, phase_total:40}]);
        check(meter()?.matches(':indeterminate') && taskList.textContent.includes(phase) &&
          !taskList.textContent.includes('60%'), 'Unmeasured automatic merge phases must not show stale counts');
      }
      const remux = {...autoMerge, phase:'重新封裝 MP4，讀取及寫回目的地', phase_done:42, phase_total:100};
      renderTasks([remux]);
      check(meter()?.value === 42 && taskList.textContent.includes('約 42%') &&
        !taskList.textContent.includes('42 / 100'), 'Remux must show its estimated percentage');
      check(document.getElementById('backend-work-list').textContent.includes('約 42%'),
        'Backend work summary must show the same estimated percentage');
      renderTasks([{...remux, phase_done:76}]);
      check(meter()?.value === 76, 'Remux progress must advance with incoming snapshots');
      renderTasks([{...autoMerge, phase:'強制合併影片片段', phase_done:36, phase_total:40}]);
      check(!meter() && !taskList.textContent.includes('90%'), 'Force merge counts must not appear during download');
      renderTasks([{...autoMerge, status:'completed'}]);
      check(!meter() && taskList.textContent.includes('已完成'), 'Completed automatic merge must remove the progress bar');
      renderTasks([task]);
      check(!meter() && taskList.textContent.includes('10%'), 'Regular downloads must keep their download progress');
      check(!taskList.textContent.includes('改用最終儲存'), 'Regular downloads must not show the fallback marker');
      renderTasks([{...task, staging_fallback:true}]);
      const fallbackIcon = [...taskList.querySelectorAll('svg')].find(svg => svg.parentNode.textContent.includes('改用最終儲存'));
      check(fallbackIcon?.getAttribute('aria-hidden') === 'true', 'Fallback downloads must show a labeled SVG marker');
      renderTasks([{...task, staging_fallback:true, status:'completed'}]);
      check(!taskList.textContent.includes('改用最終儲存'), 'Completed downloads must clear the active fallback marker');
      const currentStep = () => taskList.querySelector('ol[aria-label="任務流程"] [aria-current="step"]')?.textContent;
      for (const [phase, label] of [['等待暫存空間：空間不足', '等待暫存空間'], ['下載影片片段', '下載片段'],
        ['合併影片片段', '合併片段'], ['重新封裝 MP4，讀取及寫回目的地', '重新封裝'], ['儲存合成影片', '儲存']]) {
        renderTasks([{...task, phase}]);
        check(currentStep()?.includes(label), 'Workflow must identify ' + label);
      }
      renderTasks([merging]);
      check(currentStep()?.includes('強制合併'), 'Force merge must show its own stage');
      renderTasks([{...task, status:'subtitles', subtitles_only:true}]);
      check(currentStep()?.includes('字幕處理') && !taskList.textContent.includes('下載片段'), 'Subtitle-only workflow must omit video stages');
      renderTasks([{...task, status:'publishing', total_segments:0}]);
      check(currentStep()?.includes('儲存') && !taskList.textContent.includes('下載片段'), 'Non-segmented tasks must not imply segment stages');
      for (const status of ['paused', 'failed', 'unknown']) {
        renderTasks([{...task, status, phase:'下載影片片段'}]);
        check(!currentStep(), 'Inactive or unknown tasks must not claim an active step');
      }
      renderTasks([{...task, status:'completed', total_segments:0}]);
      check(currentStep()?.includes('完成') && !taskList.textContent.includes('合併片段'), 'Historical completed tasks must not claim unrecorded stages');
      const waitingTask = {task_id:'waiting-menu', name:'等待任務', status:'pending', phase:'等待暫存空間：空間不足',
        url:'https://example.test/waiting', staging_dir:'/staging/waiting'};
      renderTasks([waitingTask, {...waitingTask, task_id:'waiting-menu-b', name:'第二筆等待任務'}]);
      const waitingRow = document.querySelector('input[data-task-id="waiting-menu"]').closest('.queue-task-row');
      const waitingMenu = waitingRow.querySelector('details');
      waitingMenu.querySelector('summary').click();
      const infoButton = waitingRow.querySelector('button[title="下載資訊"]');
      infoButton.focus();
      renderTasks([{...waitingTask, status:'downloading', phase:'下載影片片段'},
        {...waitingTask, task_id:'waiting-menu-b', status:'downloading', phase:'下載影片片段'}], true);
      check(waitingMenu.open && waitingMenu.isConnected, 'The open menu survives the adjacent state transition');
      check(document.activeElement === infoButton, 'The focused download-info button keeps focus');
      const phaseSlot = waitingRow.querySelector('.task-phase-slot');
      check(!phaseSlot.hidden && phaseSlot.textContent.includes('下載影片片段'), 'The new phase becomes visible while the menu is open');
      renderTasks([{...waitingTask, status:'downloading', phase:''}], true);
      check(phaseSlot.hidden && phaseSlot.innerHTML === '', 'An empty phase returns its slot to hidden');
      renderTasks([{...waitingTask, status:'downloading', phase:'下載影片片段'}], true);
      check(!waitingRow.querySelector('h4[title]').title.includes('等待暫存空間'), 'The native title reflects the downloaded state');
      check(!waitingRow.querySelector('.task-issue-slot').textContent.includes('空間足夠時會自動繼續'), 'The stale capacity promise clears while the menu is open');
      check(waitingRow.querySelector('.task-issue-slot').hidden, 'The empty issue slot stays hidden');
      check(waitingRow.querySelector('.task-info-popup').textContent.includes('階段：下載影片片段') &&
        !waitingRow.querySelector('.task-info-popup').textContent.includes('等待暫存空間'), 'The tooltip follows the downloaded state');
      check(infoButton.getAttribute('aria-label') === waitingRow.querySelector('.task-info-popup').textContent, 'The download-info accessible name follows the tooltip');
      const secondWaitingTask = {...waitingTask, task_id:'waiting-menu-b', name:'第二筆等待任務'};
      renderTasks([waitingTask, {...secondWaitingTask, status:'uploading', phase:'傳送到 NAS'}], true);
      const failedSecondTask = {...secondWaitingTask, status:'failed', error:'儲存寫入錯誤: NAS 寫入失敗', can_force_merge:true};
      renderTasks([waitingTask, failedSecondTask], true);
      const secondRow = document.querySelector('input[data-task-id="waiting-menu-b"]').closest('.queue-task-row');
      const secondIssueSlot = secondRow.querySelector('.task-issue-slot');
      check(waitingMenu.open && waitingMenu.isConnected, 'The first open menu survives the second row failure transition');
      check(!secondIssueSlot.hidden && secondIssueSlot.textContent.includes('儲存寫入失敗'), 'The new storage failure banner is visible while a menu remains open');
      const editButton = [...secondIssueSlot.querySelectorAll('button')].find(button => button.textContent === '設定');
      const mergeButton = [...secondIssueSlot.querySelectorAll('button')].find(button => button.textContent === '強制合併');
      check(editButton && mergeButton, 'The rendered failure banner exposes its eligible actions');
      editButton.click();
      await new Promise(resolve => setTimeout(resolve, 0));
      const editDialog = document.getElementById('task-edit-dialog');
      check(editDialog.open && document.getElementById('task-edit-count').textContent === '1', 'The visible settings action opens a one-task dialog');
      editDialog.close();
      mergeButton.click();
      const secondMergeDialog = document.getElementById('task-merge-dialog');
      check(secondMergeDialog.open && document.getElementById('task-merge-count').textContent === '1', 'The visible force-merge action opens a one-task dialog');
      secondMergeDialog.close();
      check(latestDownloadTasks.length === 2 && latestDownloadTasks[0] === waitingTask && latestDownloadTasks[1] === failedSecondTask,
        'Opening and cancelling the dialogs did not mutate the task snapshots');
      const retryButton = [...secondIssueSlot.querySelectorAll('button')].find(button => button.textContent === '重試');
      check(retryButton, 'The failure banner exposes retry before its reason changes');
      retryButton.focus();
      renderTasks([waitingTask, {...failedSecondTask, error:'HTTP 403，來源拒絕下載'}], true);
      const updatedRetryButton = [...secondIssueSlot.querySelectorAll('button')].find(button => button.textContent === '重試');
      check(secondIssueSlot.textContent.includes('來源拒絕或阻擋'), 'The changed failure reason updates while the menu is open');
      check(document.activeElement === updatedRetryButton && !updatedRetryButton.disabled, 'Keyboard focus remains on the enabled replacement retry action');
      const batchTask = {...waitingTask, task_id:'batch-folder', name:'批次資料夾任務', status:'completed', folder_policy:'folder-policy', dest:'/old/batch'};
      renderTasks([waitingTask, failedSecondTask, batchTask]);
      const batchRow = document.querySelector('input[data-task-id="batch-folder"]').closest('.queue-task-row');
      batchRow.querySelector('details summary').click();
      const batchStoragePath = batchRow.querySelector('.storage-path');
      check(!batchStoragePath.hidden && batchStoragePath.textContent.includes('/old/batch'), 'The completed batch task starts with its visible destination');
      renderTasks([waitingTask, failedSecondTask, {...batchTask, dest:'/new/batch'}], true);
      check(batchStoragePath.textContent.includes('/new/batch') && batchStoragePath.title === '/new/batch', 'The destination text and native title follow the updated task');
      renderTasks([waitingTask, failedSecondTask, {...batchTask, folder_policy:'', dest:'/new/batch'}], true);
      check(batchStoragePath.hidden && !batchStoragePath.textContent.includes('/old/batch') && !batchStoragePath.textContent.includes('/new/batch'),
        'Removing the folder policy hides the old and new destination');
      document.body.innerHTML = '<p>MENU_TEST_PASS</p>';
    })().catch(error => { document.body.innerHTML = '<p>MENU_TEST_FAIL: ' + error.message + '</p>'; });
    </script>`);
  const result = spawnSync(process.env.CHROME_BIN || 'google-chrome', [
    '--headless', '--no-sandbox', '--disable-gpu', '--no-first-run',
    '--user-data-dir=' + path.join(temporary, 'profile'), '--dump-dom',
    '--virtual-time-budget=1500', 'file://' + page,
  ], {encoding:'utf8', timeout:20000, maxBuffer:4 * 1024 * 1024});
  assert.ifError(result.error);
  assert.equal(result.status, 0, result.stderr);
  const output = result.stdout.replace(/<script[\s\S]*?<\/script>/g, '');
  assert.match(output, /<body[^>]*>\s*<p>MENU_TEST_PASS<\/p>/, output.match(/<p>MENU_TEST_FAIL:[^<]*/)?.[0] || 'Browser test did not complete');
  console.log('Task menu, selection and unfinished edits survive progress updates: PASS');
} finally {
  fs.rmSync(temporary, {recursive:true, force:true});
}
