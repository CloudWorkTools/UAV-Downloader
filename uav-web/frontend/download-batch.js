// Decode SMB URL paths for display only; requests retain the original destination.
window.formatStoragePath = value => {
  const path = String(value ?? '');
  if (!path.startsWith('smb://')) return path;
  try { return decodeURIComponent(path); } catch { return path; }
};

window.createDownloadBatch = ({getQuery, getSubtitleRequest, onTasks}) => {
  const dialog = document.getElementById('download-batch-dialog');
  const form = document.getElementById('download-batch-form');
  const field = id => document.getElementById('batch-' + id);
  const preferenceKey = 'uav-download-storage';
  let preferredStorage = 'query';
  try {
    const saved = localStorage.getItem(preferenceKey);
    if (saved === 'settings' || saved === 'query') preferredStorage = saved;
  } catch {}
  let urls = [], resolve, preview, revision = 0, submitting = false, requestId, pendingRequest;
  let duplicateReady = false, duplicateRevision = 0, playbackRevision = 0;
  let completed = false;
  const moveCopies = new Map();
  const groupLabels = {new: '尚未下載', uncertain: '待確認', downloaded: '已下載'};
  let choices = [];
  let groups = [];
  function updateSelectionCount() {
    field('selected-count').textContent = `已選 ${choices.filter(input => input.checked).length} 部`;
    for (const {count, inputs} of groups) {
      count.textContent = `已選 ${inputs.filter(input => input.checked).length}／${inputs.length} 部`;
    }
  }
  function updateMoveHelp() {
    const moving = field('move-duplicates').checked;
    field('move-nas-hint').hidden = !moving || !preview?.move_requires_nas_login;
    for (const hint of field('download-groups').querySelectorAll('[data-move-hint]')) {
      const download = hint.closest('tr').querySelector('input');
      hint.textContent = download.checked ? '重新下載' : moving ? '預定搬移' : '略過';
    }
  }
  async function checkDuplicates() {
    const version = ++duplicateRevision;
    const selected = [...urls];
    const target = field('download-groups');
    const status = field('lookup-status');
    target.hidden = true;
    field('selected-count').hidden = true;
    choices = [];
    groups = [];
    field('move-option').hidden = true;
    moveCopies.clear();
    field('player-status').textContent = '';
    target.replaceChildren();
    status.textContent = '正在檢查下載狀態…';
    try {
      const response = await fetch('/api/duplicates/lookup', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({urls:selected})});
      const data = await response.json();
      if (!response.ok) throw Error(data.error || '查重失敗');
      if (version !== duplicateRevision || !dialog.open) return;
      const sections = new Map(Object.entries(groupLabels).map(([key, title]) => {
        const section = field('group-template').content.firstElementChild.cloneNode(true);
        section.querySelector('.batch-group-title').textContent = title;
        section.querySelector('table').setAttribute('aria-label', title);
        return [key, {section, rows: section.querySelector('tbody'), count: section.querySelector('.batch-group-count'), inputs: []}];
      }));
      for (const url of selected) {
        const result = data.matches[url] || {matches:[], skip:false};
        const matches = result.matches || [];
        const existingCopies = matches.filter(match => match.confirmed && match.source === url);
        const downloaded = result.skip || existingCopies.length > 0;
        const uncertain = matches.length > 0 || result.history;
        const group = sections.get(downloaded ? 'downloaded' : uncertain ? 'uncertain' : 'new');
        const row = group.rows.insertRow();
        const choice = row.insertCell();
        const label = document.createElement('label');
        label.className = 'batch-choice';
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.className = 'h-5 w-5 accent-brand-600';
        checkbox.checked = !result.skip;
        checkbox.dataset.downloadUrl = url;
        checkbox.dataset.duplicateSkip = String(!!result.skip);
        checkbox.setAttribute('aria-label', `${result.skip ? '仍要下載' : '下載'} ${url}`);
        choices.push(checkbox);
        group.inputs.push(checkbox);
        label.append(checkbox);
        choice.append(label);

        const source = row.insertCell();
        source.textContent = url;
        const locations = new Set(existingCopies.filter(match => match.location).map(match => {
          const kind = match.root_id === 'nas' || match.location.startsWith('smb://') ? 'NAS' : '下載空間';
          return `${kind} · ${window.formatStoragePath(match.location)}`;
        }));
        for (const location of locations) {
          const note = document.createElement('small');
          note.className = 'batch-choice-note';
          note.textContent = location;
          source.append(note);
        }
        if (result.skip || (!downloaded && result.history)) {
          const hint = document.createElement('small');
          hint.className = 'batch-choice-note';
          if (result.skip) {
            hint.dataset.moveHint = '';
            moveCopies.set(url, matches.flatMap(match => match.move_key ? [match.move_key] : []));
          } else {
            hint.textContent = '有下載紀錄';
          }
          source.append(hint);
        }
        if (!matches.length) continue;

        const details = document.createElement('details');
        const summary = document.createElement('summary');
        summary.textContent = `檔案明細（${matches.length}）`;
        details.append(summary);
        source.append(details);
        for (const match of matches) {
          const file = document.createElement('div');
          const path = document.createElement('p');
          path.className = 'break-all text-xs text-gray-400';
          path.textContent = `${window.formatStoragePath(match.path)}${match.confirmed ? '' : '（狀態待確認）'}`;
          file.append(path);
          const copy = document.createElement('button');
          copy.type = 'button'; copy.className = 'mr-2 min-h-10 rounded border border-[#3e3e4e] px-3';
          copy.textContent = '複製路徑';
          copy.onclick = () => navigator.clipboard.writeText(window.formatStoragePath(match.path)).catch(error => {field('player-status').textContent = error.message;});
          file.append(copy);
          if (match.confirmed) {
            const play = document.createElement('button');
            play.type = 'button'; play.className = 'min-h-10 rounded border border-[#3e3e4e] px-3'; play.textContent = '播放副本';
            play.onclick = async () => {
              const version = ++playbackRevision;
              try {
                const response = await fetch('/api/duplicates/play', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({id:match.id})});
                const value = await response.json();
                if (!response.ok) throw Error(value.error || '無法播放');
                if (version !== playbackRevision || !dialog.open) return;
                const player = field('player'); player.hidden = false;
                player.src = '/api/subtitles/videos/' + encodeURIComponent(value.video_id) + '/media';
                player.load();
                player.scrollIntoView({block:'nearest'});
                field('player-status').textContent = '瀏覽器若無法播放，可複製路徑至慣用播放器。';
                await player.play();
              } catch (error) { if (version === playbackRevision && dialog.open) field('player-status').textContent = error.message; }
            };
            file.append(play);
          }
          details.append(file);
        }
      }
      groups = Array.from(sections.values()).filter(group => group.inputs.length > 0);
      target.append(...groups.map(group => group.section));
      target.hidden = false;
      field('selected-count').hidden = false;
      updateSelectionCount();
      field('move-option').hidden = !target.querySelector('[data-move-hint]');
      updateMoveHelp();
      status.textContent = '';
      duplicateReady = true;
      if (preview) field('submit').disabled = !preview.can_submit;
    } catch (error) {
      if (version !== duplicateRevision || !dialog.open) return;
      status.textContent = `無法檢查下載狀態：${error.message}。請重新開啟確認視窗。`;
    }
  }
  const settle = success => { ++revision; const done = resolve; resolve = null; if (done) done(success); };
  const storage = () => form.querySelector('input[name="batch-storage"]:checked').value;
  const values = () => ({storage: storage(), name: field('name').value,
    policy: field('policy').value, naming: field('naming').value});
  function updateSubtitleSummary() {
    const summary=document.getElementById('batch-subtitle-summary');
    if (!summary) return;
    if (!field('subtitles').checked) {
      summary.textContent = '沿用既有下載字幕設定。啟用後，會依字幕工作目前選取的階段與設定排入任務。';
      return;
    }
    try {
      const spec = getSubtitleRequest?.();
      if (!spec) {
        summary.textContent = '請先選擇字幕階段。';
        return;
      }
      const profiles = window.subtitleSettings?.state?.profiles || [];
      const stageLabels = {vad: '語音活動偵測', asr: '語音辨識', correction: '原文後矯正', translation: '字幕翻譯'};
      const languageLabels = {ja: '日文', en: '英文', 'zh-TW': '繁體中文'};
      const languageList = values => values.map(code => languageLabels[code] || code).join('、');
      const stages = spec.selected_stages.map(stage => {
        const id = spec.profile_ids?.[stage] || spec.profile_ids?.text;
        const profile = profiles.find(item => item.profile_id === id);
        return `${stageLabels[stage] || '未知階段'}：${profile?.display_name || '設定檔'}（${profile?.provider || '服務未知'}／${profile?.model || '模型未知'}）`;
      });
      summary.textContent = `辨識來源：日文。字幕階段與模型：${stages.join('、')}。翻譯目標：${languageList(spec.target_languages) || '未選擇'}。輸出字幕：${languageList(spec.output_languages) || '無'}。加入下載時會保存目前的設定。`;
    } catch (error) {
      summary.textContent = error.message;
    }
  }
  async function request(body) {
    const response = await fetch('/api/download/batch', {method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(body)});
    const data = await response.json();
    if (!response.ok || !data.success) {
      const error = Error(data.error || '資料夾操作失敗');
      error.status = response.status;
      error.serverRejected = response.status < 500;
      throw error;
    }
    return data;
  }
  async function refresh() {
    const version = ++revision;
    preview = null;
    field('submit').disabled = true;
    field('status').textContent = '正在檢查儲存位置…';
    if (storage() === 'settings' && field('policy').value === 'new') field('policy').value = 'merge';
    field('policy').querySelector('option[value="new"]').disabled = storage() === 'settings';
    const options = values();
    field('name').disabled = options.storage === 'settings';
    try {
      const data = await request({action:'preview', ...options});
      if (version !== revision || !dialog.open) return;
      preview = data;
      updateMoveHelp();
      field('base-destination').textContent = window.formatStoragePath(data.base_destination);
      field('destination').textContent = window.formatStoragePath(data.destination);
      field('conflict').hidden = !data.exists;
      field('naming-row').hidden = options.policy !== 'new' || options.storage === 'settings';
      field('status').textContent = !data.can_submit ? (data.overwrite_busy ? '此資料夾有未完成的覆寫任務，請待任務結束後再追加。' :
        data.busy ? '此資料夾有未完成任務，請使用合併模式或待任務結束後再試。' : '此名稱已存在，請修改名稱。') :
        data.busy ? '將追加至此資料夾，相同影片會略過。' :
        options.policy === 'overwrite' ? `資料夾目前有 ${data.file_count} 個檔案。只覆寫本次產生的同名檔案，其餘保留；實際同名檔案於解析影片後確認，已覆寫的檔案不會因取消而還原。` :
        data.exists ? '已找到同名資料夾，請確認處理方式與儲存位置。' : '確認後才會建立資料夾。';
      field('submit').textContent = options.policy === 'overwrite' ? '覆寫並下載' : '開始下載';
      field('submit').disabled = !data.can_submit || !duplicateReady;
    } catch (error) {
      if (version === revision) field('status').textContent = error.message;
    }
  }
  form.addEventListener('input', event => {
    if (submitting || completed) return;
    if (event.target.dataset.downloadUrl || event.target === field('move-duplicates')) {
      updateSelectionCount();
      updateMoveHelp();
      return;
    }
    if (event.target.name === 'batch-storage') {
      preferredStorage = storage();
      try { localStorage.setItem(preferenceKey, preferredStorage); } catch {}
      field('policy').value = preferredStorage === 'settings' ? 'merge' : 'new';
    }
    if(event.target.id==='batch-subtitles')updateSubtitleSummary();
    refresh();
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (submitting || completed || !preview || field('submit').disabled) return;
    const checked = choices.filter(input => input.checked);
    const moveItems = field('move-duplicates').checked
      ? [...field('duplicates').querySelectorAll('input[data-duplicate-skip="true"]:not(:checked)')]
        .map(input => ({url:input.dataset.downloadUrl, copies:moveCopies.get(input.dataset.downloadUrl)}))
      : [];
    if (!pendingRequest && !checked.length && !moveItems.length) {
      field('status').textContent = '本批全部略過，沒有加入下載。';
      return;
    }
    const selectedUrls = checked.map(input => input.dataset.downloadUrl);
    const forceUrls = checked.filter(input => input.dataset.duplicateSkip === 'true').map(input => input.dataset.downloadUrl);
    submitting = true;
    field('submit').disabled = true;
    field('cancel').disabled = true;
    for (const control of form.querySelectorAll('input, select')) control.disabled = true;
    try {
      if (!pendingRequest) {
        const body = {action:'submit', ...values(), expected_destination:preview.destination,
          urls:selectedUrls, request_id:requestId, force_urls:forceUrls, move_items:moveItems};
        if (field('subtitles').checked && selectedUrls.length) {
          try {
            body.subtitle_request = getSubtitleRequest?.();
            if (!body.subtitle_request) throw Error('請先選擇字幕階段');
          } catch (error) {
            field('status').textContent = error.message;
            field('submit').disabled = false;
            return;
          }
        }
        if (moveItems.length && preview.move_requires_nas_login) {
          if (location.protocol !== 'https:') {
            field('status').textContent = '請改用 HTTPS 登入 NAS，或取消勾選搬移後繼續下載。';
            field('submit').disabled = false;
            return;
          }
          body.move_session = await window.duplicates.authorizeMove(window.formatStoragePath(preview.destination));
          if (!body.move_session) {
            field('submit').disabled = false;
            return;
          }
        }
        pendingRequest = body;
      }
      field('status').textContent = pendingRequest.move_items.length ? '正在處理影片搬移…' : '正在加入下載佇列…';
      const data = await request(pendingRequest);
      pendingRequest = null;
      onTasks(data.tasks);
      if (data.moves?.length) {
        const moved = data.moves.filter(item => item.status === 'moved').length;
        const already = data.moves.filter(item => item.status === 'already').length;
        const errors = data.moves.filter(item => item.error);
        const outcome = field('move-outcome');
        for (const item of errors) {
          const line = document.createElement('p');
          line.textContent = `${item.url}：${item.error}`;
          outcome.append(line);
        }
        outcome.hidden = !errors.length;
        field('status').textContent = `已搬移 ${moved} 部，已在目的地 ${already} 部，未搬移 ${errors.length} 部。${data.tasks.length ? '其他已選影片已送入下載佇列。' : ''}`;
        completed = true;
        if (moved || already || data.tasks.length) dialog.returnValue = 'submitted';
        field('cancel').textContent = '關閉';
        field('submit').hidden = true;
      } else {
        dialog.close('submitted');
        settle(true);
      }
    } catch (error) {
      if (error.serverRejected) {
        if (error.status === 403 && pendingRequest?.move_session) window.duplicates.forgetSession();
        pendingRequest = null;
        await refresh();
        field('status').textContent = error.message + '；請重新確認後再試。';
      } else {
        field('status').textContent = '未收到加入結果，請重試確認同一批任務，避免重複加入。';
        field('submit').disabled = false;
      }
    } finally {
      submitting = false;
      field('cancel').disabled = false;
      if (completed) field('cancel').focus();
      for (const control of form.querySelectorAll('input, select')) control.disabled = completed || !!pendingRequest;
      field('name').disabled = completed || !!pendingRequest || storage() === 'settings';
    }
  });
  const close = () => { dialog.close(); settle(dialog.returnValue === 'submitted'); };
  field('cancel').addEventListener('click', close);
  dialog.addEventListener('cancel', event => {
    event.preventDefault();
    if (!submitting) close();
  });
  dialog.addEventListener('close', () => { ++playbackRevision; field('player').pause(); field('player').removeAttribute('src'); field('player').hidden = true; if (!dialog.open) settle(dialog.returnValue === 'submitted'); });
  return {open(selected) {
    if (dialog.open || !selected.length) return Promise.resolve(false);
    urls = [...selected];
    completed = false;
    duplicateReady = false;
    pendingRequest = null;
    field('cancel').textContent = '取消';
    field('submit').hidden = false;
    field('move-outcome').hidden = true;
    field('move-outcome').replaceChildren();
    for (const control of form.querySelectorAll('input, select')) control.disabled = false;
    requestId = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('');
    form.reset();
    field('storage-' + preferredStorage).checked = true;
    field('base-destination').textContent = '讀取設定中…';
    field('destination').textContent = '';
    field('count').textContent = urls.length;
    const now = new Date();
    const date = `${now.getFullYear()}${String(now.getMonth()+1).padStart(2,'0')}${String(now.getDate()).padStart(2,'0')}`;
    field('name').value = getQuery() || `下載_${date}`;
    updateSubtitleSummary();
    dialog.returnValue = '';
    dialog.showModal();
    refresh();
    checkDuplicates();
    return new Promise(done => { resolve = done; });
  }};
};
