window.duplicates = (() => {
  const el = id => document.getElementById('duplicate-' + id);
  let timer, playbackRevision = 0, confirmRevision = 0, session = '', sessionExpiry = 0;
  function clearSession() {
    session = '';
    sessionExpiry = 0;
    el('logout').hidden = true;
  }
  function showConfirmationDetail(detail) {
    const content = el('confirm-detail');
    content.textContent = detail;
    content.scrollTop = 0;
    const hint = el('confirm-scroll-hint');
    hint.hidden = content.scrollHeight <= content.clientHeight;
    hint.textContent = hint.hidden ? '' : '向下捲動查看其餘項目';
  }
  function showBatchReview({approved, rejected}) {
    const row = (label, detail, path) => {
      const item = document.createElement('li');
      const name = document.createElement('strong');
      const note = document.createElement('p');
      name.textContent = label;
      note.textContent = detail;
      item.append(name, note);
      if (path) {
        const location = document.createElement('code');
        location.textContent = path;
        item.append(location);
      }
      return item;
    };
    el('batch-approved').replaceChildren(...approved.map(({preview}) => {
      const path = window.formatStoragePath(preview.path);
      const sidecars = preview.sidecars?.join('、') || '無';
      return row(path.split(/[/\\]/).at(-1), '專屬附檔：' + sidecars, path);
    }));
    el('batch-rejected').replaceChildren(...rejected.map(({label, reason}) => row(label, reason)));
    el('batch-approved-section').hidden = !approved.length;
    el('batch-rejected-section').hidden = !rejected.length;
    el('batch-approved-count').hidden = !approved.length;
    el('batch-approved-count').textContent = `將永久刪除 ${approved.length} 項`;
    el('batch-rejected-count').hidden = !rejected.length;
    el('batch-rejected-count').textContent = `略過不刪 ${rejected.length} 項`;
  }
  function confirmOperation(title, detail, action, supported = true, unavailable = '此儲存位置目前不支援安全回收。', onClose, batch) {
    const revision = ++confirmRevision;
    const dialog = el('confirm'), form = dialog.querySelector('form');
    dialog.toggleAttribute('data-batch', !!batch);
    const submit = el('confirm-submit');
    const loginJump = el('login-jump');
    const summary = el('batch-summary'), review = el('batch-review');
    const showBatch = !!batch?.approved;
    summary.hidden = review.hidden = !showBatch;
    el('confirm-detail').hidden = showBatch;
    const isCurrent = () => dialog.open && revision === confirmRevision;
    const fields = el('login-fields'), username = el('username'), password = el('password');
    if (Date.now() >= sessionExpiry) session = '';
    fields.hidden = !supported || !!session || window.location.protocol !== 'https:';
    el('confirm-title').textContent = title;
    el('confirm-submit').hidden = false;
    el('confirm-cancel').removeAttribute('aria-describedby');
    el('confirm-cancel').textContent = '取消';
    submit.textContent = showBatch && batch.approved.length ? `永久刪除 ${batch.approved.length} 項` : title.slice(2);
    el('confirm-submit').classList.toggle('bg-red-700', title === '確認永久刪除');
    el('confirm-submit').classList.toggle('bg-brand-600', title !== '確認永久刪除');
    el('confirm-error').textContent = !supported ? unavailable : window.location.protocol !== 'https:' ? '請透過受信任的 HTTPS 連線登入 NAS。' : '';
    let submitting = false;
    const updateSubmit = () => {
      loginJump.hidden = !showBatch || fields.hidden;
      loginJump.disabled = submitting;
      submit.disabled = submitting || !supported || window.location.protocol !== 'https:' ||
        (!!batch && !fields.hidden && (!username.value.trim() || !password.value));
    };
    password.value = '';
    loginJump.onclick = () => {
      fields.scrollIntoView({block: 'start'});
      (username.value.trim() ? password : username).focus({preventScroll: true});
    };
    updateSubmit();
    form.oninput = batch ? updateSubmit : null;
    if (!dialog.open) {
      dialog.showModal();
      if (title === '確認永久刪除') el('confirm-cancel').focus();
    }
    showConfirmationDetail(detail);
    if (showBatch) showBatchReview(batch);
    let busy = false;
    const close = () => {
      if (!isCurrent() || busy) return;
      ++confirmRevision;
      password.value = '';
      dialog.close();
      onClose?.();
    };
    dialog.oncancel = event => { event.preventDefault(); close(); };
    dialog.onclose = () => {
      if (dialog.open || revision !== confirmRevision) return;
      ++confirmRevision;
      password.value = '';
    };
    form.onsubmit = async event => {
      event.preventDefault();
      if (!isCurrent() || busy || !supported || el('confirm-submit').hidden || el('confirm-submit').disabled) return;
      if (window.location.protocol !== 'https:') return;
      submitting = true;
      updateSubmit();
      try {
        if (!session) {
          const login = await request('login', {username: username.value, password: password.value});
          if (!isCurrent()) return;
          session = login.session;
          sessionExpiry = Date.now() + login.expires_in * 1000;
          el('logout').hidden = false;
        }
        password.value = '';
        busy = true;
        el('confirm-cancel').disabled = true;
        el('confirm-error').textContent = '處理中，請稍候…';
        const result = await action(session);
        if (!isCurrent()) return;
        busy = false;
        if (result) {
          el('confirm-title').textContent = '永久刪除結果';
          summary.hidden = review.hidden = true;
          el('confirm-detail').hidden = false;
          showConfirmationDetail(result);
          el('confirm-error').textContent = '';
          fields.hidden = true;
          el('confirm-submit').hidden = true;
          el('confirm-cancel').textContent = '關閉';
          el('confirm-cancel').disabled = false;
          el('confirm-cancel').setAttribute('aria-describedby', 'duplicate-confirm-detail');
          el('confirm-cancel').focus();
        } else {
          el('confirm-cancel').disabled = false;
          close();
          await refreshGroups();
        }
      } catch (error) {
        if (!isCurrent()) return;
        if (error.status === 403) { clearSession(); fields.hidden = false; }
        const status = el('confirm-error');
        status.textContent = error.message;
        if (showBatch) status.scrollIntoView({block: 'nearest'});
      } finally {
        if (isCurrent()) {
          busy = false;
          password.value = '';
          el('confirm-cancel').disabled = false;
          submitting = false;
          updateSubmit();
        }
      }
    };
    el('confirm-cancel').onclick = close;
    return isCurrent;
  }
  function authorizeMove(destination) {
    return new Promise(resolve => {
      let authorized = null;
      confirmOperation('確認搬移', `搬移到：${destination}\n登入後，符合條件的影片及專屬附檔會從原位置移走。`,
        token => { authorized = token; }, true, undefined, () => resolve(authorized));
    });
  }
  async function deleteTasks(tasks, report) {
    if (el('confirm').open) return;
    const trigger = document.activeElement;
    const isCurrent = confirmOperation('確認永久刪除', '', null, false, '正在確認任務成品…', undefined, {});
    const approved = [];
    const rejected = [];
    for (const task of tasks) {
      if (!isCurrent()) return;
      const label = task.name || task.url || task.task_id;
      if (!task.can_delete_output) {
        rejected.push({label, reason: '目前不符合永久刪除條件'});
        continue;
      }
      try {
        const preview = await request('task-delete/preview', {task_id: task.task_id});
        if (!preview.recycle_supported || !preview.id || !preview.token || !preview.path) {
          rejected.push({label, reason: '無法確認可安全刪除的檔案'});
          continue;
        }
        approved.push({taskId: task.task_id, label, preview});
      } catch (error) {
        rejected.push({label, reason: error.message});
      }
    }
    if (!isCurrent()) return;
    confirmOperation('確認永久刪除', '', async session => {
      const deleted = [];
      const errors = [];
      let unknown = 0;
      let unattempted = 0;
      for (const {taskId, label, preview} of approved) {
        el('confirm-error').textContent = `正在處理第 ${deleted.length + errors.length + 1} / ${approved.length} 項…`;
        try {
          const result = await request('task-delete', {task_id: taskId, id: preview.id, token: preview.token, session});
          if (result.success !== true) throw new Error('未收到刪除確認');
          deleted.push(taskId);
        } catch (error) {
          if (error.status === 400) {
            errors.push(`${label}：${error.message}`);
            continue;
          }
          unattempted = approved.length - deleted.length - errors.length - 1;
          if (error.status === 403) {
            clearSession();
            errors.push(`${label}：NAS 登入或權限失效，請重新預覽並登入。`);
          } else {
            unknown = 1;
            errors.push(`${label}：刪除結果未確認，請核對清單與檔案後重新預覽。`);
          }
          break;
        }
      }
      const failed = errors.length - unknown;
      const message = [
        `已永久刪除 ${deleted.length} 項、失敗 ${failed} 項、結果未確認 ${unknown} 項、未執行 ${unattempted} 項、預覽略過 ${rejected.length} 項。`,
        ...errors,
      ].join('\n');
      const refreshMessage = await report({deleted, refresh: !!unknown});
      if (deleted.length) void refreshGroups();
      return message + refreshMessage;
    }, !!approved.length, '目前沒有可永久刪除的項目。', () => {
      if (trigger && (trigger.disabled || !trigger.isConnected)) {
        document.getElementById('queue-title').focus({preventScroll: true});
      }
    }, {approved, rejected});
  }
  async function request(path, body) {
    const response = await fetch('/api/duplicates/' + path, body === undefined ? {} : {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)
    });
    let data;
    try { data = await response.json(); } catch { data = {}; }
    if (!response.ok) { const error = Error(data.error || (response.status === 403 ? '登入或操作未獲允許，請確認 HTTPS 與 NAS 權限。' : '查重服務無法使用')); error.status = response.status; throw error; }
    return data;
  }
  function button(label, action) {
    const item = document.createElement('button');
    item.type = 'button';
    item.className = 'mr-2 mb-2 min-h-10 rounded border border-[#3e3e4e] px-3 text-sm';
    if (label === '回收這份') item.classList.add('text-amber-300');
    if (label === '永久刪除') item.classList.add('text-red-300', 'border-red-400');
    item.textContent = label;
    item.addEventListener('click', async () => {
      try { await action(); } catch (error) { el('status').textContent = error.message; }
    });
    return item;
  }
  async function previewCopy(id) {
    const revision = confirmRevision;
    const preview = await request('recycle/preview', {id});
    if (!el('confirm').open && revision === confirmRevision) return preview;
  }
  async function refreshGroups() {
    try { await groups(); }
    catch (error) { el('status').textContent = error.message; }
  }
  async function groups(state) {
    const data = await request('groups');
    const target = el('groups');
    target.replaceChildren();
    if (!data.groups.length) {
      target.textContent = state === 'idle' ? '尚未掃描，請選擇範圍。' : '目前沒有找到重複影片。';
      target.className = 'space-y-2 text-sm text-gray-400';
      return;
    }
    for (const group of data.groups) {
      const section = document.createElement('details');
      section.className = 'rounded border border-[#3e3e4e] p-3 text-sm';
      const summary = document.createElement('summary');
      summary.className = 'cursor-pointer break-words font-medium';
      summary.textContent = `${{code:'同番號', sample:'抽樣相符，待確認', sha256:'內容一致'}[group.kind]}${group.kind === 'code' ? '：' + group.key : ''}（${group.files.length} 份）`;
      section.append(summary);
      for (const file of group.files) {
        const sizeText = file.size < 1024 * 1024 ? `${file.size.toLocaleString()} 位元組` : `${(file.size / 1024 / 1024).toFixed(1)} MB`;
        const row = document.createElement('div');
        row.className = 'mt-3 space-y-2 border-t border-[#3e3e4e] pt-3';
        const path = document.createElement('p');
        path.className = 'break-all text-gray-300';
        path.textContent = window.formatStoragePath(file.path);
        const size = document.createElement('p');
        size.className = 'text-xs text-gray-400';
        size.textContent = `${sizeText}${file.duration_seconds == null ? '' : `；片長：${Math.round(file.duration_seconds)} 秒`}${file.width && file.height ? `；解析度：${file.width} × ${file.height}` : ''}`;
        row.append(path, size, button('查看影片資訊', async () => {
          const info = await request('probe', {id: file.id});
          size.textContent = `${sizeText}；片長：${info.duration_seconds == null ? '無法取得' : Math.round(info.duration_seconds) + ' 秒'}；解析度：${info.width && info.height ? info.width + ' × ' + info.height : '無法取得'}`;
        }), button('播放這份', async () => {
          const version = ++playbackRevision;
          const result = await request('play', {id: file.id});
          if (version !== playbackRevision) return;
          const player = el('player');
          player.hidden = false;
          player.src = '/api/subtitles/videos/' + encodeURIComponent(result.video_id) + '/media';
          player.load();
          el('player-status').textContent = '瀏覽器若無法播放，可複製路徑至慣用播放器。';
          await player.play();
        }), button('複製路徑', () => navigator.clipboard.writeText(window.formatStoragePath(file.path))), button('回收這份', async () => {
          const preview = await previewCopy(file.id);
          if (!preview) return;
          const warning = preview.other_copies == null ? '其他副本數無法確認。' : preview.other_copies ? `至少 ${preview.other_copies} 份其他副本已確認。` : '未確認到其他副本，這可能是最後一份。';
          const sidecars = preview.sidecars.length ? `專屬附檔：${preview.sidecars.join('、')}。` : '沒有找到專屬附檔。';
          confirmOperation('確認回收', `${window.formatStoragePath(preview.path)}\n${warning}\n${sidecars}`, async session => {
            await request('recycle', {id: file.id, token: preview.token, session});
          }, preview.recycle_supported);
        }), button('永久刪除', async () => {
          const preview = await previewCopy(file.id);
          if (!preview) return;
          const warning = preview.other_copies == null ? '其他副本數無法確認。' : preview.other_copies ? `至少 ${preview.other_copies} 份其他副本已確認。` : '未確認到其他副本，這可能是最後一份。';
          const sidecars = preview.sidecars.length ? `專屬附檔：${preview.sidecars.join('、')}。` : '沒有找到專屬附檔。';
          confirmOperation('確認永久刪除', `${window.formatStoragePath(preview.path)}\n${warning}\n${sidecars}\n永久刪除後無法還原。`, async session => {
            await request('delete', {id: file.id, token: preview.token, session});
          }, preview.recycle_supported);
        }));
        section.append(row);
      }
      if (group.kind === 'sample') {
        section.append(button('完整比對這些副本', async () => {
          await request('hash', {root: el('root').value, ids: group.files.map(file => file.id)});
          await status();
        }));
      }
      target.append(section);
    }
  }
  async function status() {
    clearTimeout(timer);
    const data = await request('status');
    const running = data.state === 'running';
    el('scan').disabled = running;
    el('cancel').hidden = !running;
    el('status').className = 'break-words text-sm ' + (data.state === 'failed' ? 'text-amber-300' : 'text-gray-300');
    el('status').textContent = running ? `處理中，已檢查 ${data.count} 部影片` :
      data.state === 'failed' ? `掃描失敗：${data.error}。下方為最近已索引資料，掃描期間可能已有部分更新。` :
      data.state === 'cancelled' ? '已取消。下方為最近已索引資料，掃描期間可能已有部分更新。' :
      data.state === 'completed' ? `處理完成，已檢查 ${data.count} 部影片。${data.error || ''}` : '選擇範圍後開始掃描。';
    if (running) timer = setTimeout(() => status().catch(error => { el('status').textContent = error.message; }), 1000);
    else await groups(data.state);
  }
  async function bind() {
    try {
      try {
        const retention = await request('retention');
        el('retention').textContent = retention.days == null ? '回收區：手動清理' : `回收區：完整紀錄保留 ${retention.days} 天後自動清理`;
      } catch { el('retention').textContent = '回收保留設定無法讀取，自動清理已暫停；請聯絡管理者。'; }
      el('logout').addEventListener('click', async () => { try { await request('logout', {session}); } finally { clearSession(); } });
      const data = await request('roots');
      for (const root of data.roots) {
        const option = document.createElement('option');
        option.value = root.id;
        option.textContent = window.formatStoragePath(root.label);
        el('root').append(option);
      }
      const showRoot = () => { el('root-path').textContent = el('root').selectedOptions[0]?.textContent || ''; };
      el('root').addEventListener('change', showRoot);
      showRoot();
      el('scan').addEventListener('click', async () => {
        try {
          const scopes = el('scope').value.split('\n').map(value => value.trim()).filter(Boolean);
          await request('scan', {root: el('root').value, scopes: scopes.length ? scopes : ['']});
          await status();
        }
        catch (error) { el('status').textContent = error.message; }
      });
      el('cancel').addEventListener('click', async () => {
        try { await request('cancel', {}); await status(); }
        catch (error) { el('status').textContent = error.message; }
      });
      el('recovery').addEventListener('click', async () => {
        try {
          const root = el('root').value;
          const data = await request('recovery', {root});
          const list = el('recovery-list');
          list.replaceChildren();
          if (!data.records.length) list.textContent = '沒有可還原的紀錄。';
          for (const record of data.records) {
            const row = document.createElement('div');
            row.className = 'flex flex-wrap items-center gap-2 break-all text-sm';
            const name = document.createElement('span');
            name.textContent = record.relative_path + (record.expires_at ? `；到期：${new Date(record.expires_at).toLocaleString('zh-TW', {timeZone:'Asia/Taipei', year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hour12:false})}（台北時間）` : record.retention_unknown ? '；清理時間待確認' : '；不會自動清理');
            const fullPath = el('root-path').textContent.replace(/\/$/, '') + '/' + record.relative_path;
            const detail = `${fullPath}\n其他副本數無法確認。\n專屬附檔：${record.sidecars?.join('、') || '無'}。`;
            row.append(name, button('還原', () => confirmOperation('確認還原', detail, async session => {
              await request('restore', {root, operation_id: record.operation_id, session});
              row.remove();
            })), button('永久刪除', () => confirmOperation('確認永久刪除', detail + '\n永久刪除後無法還原。', async session => {
              await request('purge', {root, operation_id: record.operation_id, session});
              row.remove();
            })));
            list.append(row);
          }
        } catch (error) { el('status').textContent = error.message; }
      });
      await status();
    } catch (error) { el('status').textContent = error.message; }
  }
  return {bind, deleteTasks, authorizeMove, forgetSession: clearSession};
})();
