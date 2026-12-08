window.NasSettings = (() => {
    let readingSpace = false;
    let testedSpace = false;
    let refreshSeconds = 60;
    let pollTimer = null;
    let pollingStarted = false;
    let settingsVersion = 0;
    let connectionTestVersion = 0;
    let savedReading = null;

    function formatSize(bytes) {
      const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
      let unit = 0;
      while (bytes >= 1000 && unit < units.length - 1) { bytes /= 1000; unit++; }
      return bytes.toLocaleString('zh-TW', {minimumFractionDigits: unit ? 2 : 0, maximumFractionDigits: unit ? 2 : 0}) + ' ' + units[unit];
    }

    function renderSpace(result, id) {
      const panel = document.getElementById(id);
      const values = document.getElementById(id + '-values');
      if (!panel || !values) return;
      const space = result.space;
      if (result.enabled === false || !space || ![space.total_bytes, space.free_bytes, space.available_bytes].every(value => Number.isFinite(value) && value >= 0) || !space.total_bytes || space.free_bytes > space.total_bytes || space.available_bytes > space.free_bytes) {
        const unavailable = result.enabled === true && Boolean(result.space_error);
        panel.classList.toggle('hidden', !unavailable);
        values.textContent = unavailable ? '無法取得 NAS 容量' : '';
        return;
      }
      panel.classList.toggle('hidden', false);
      const used = space.total_bytes - space.free_bytes;
      const percent = (used / space.total_bytes * 100).toFixed(1);
      const checked = result.checked_at ? new Date(result.checked_at * 1000).toLocaleTimeString('zh-TW') : '';
      values.innerHTML = `
        <div class="capacity-reading">
          <div><span>剩餘空間</span> <strong class="capacity-value">${formatSize(space.free_bytes)}</strong></div>
          <span>總容量 ${formatSize(space.total_bytes)}</span>
        </div>
        <meter class="capacity-meter" min="0" max="100" value="${percent}" aria-label="NAS 磁碟已使用比例"></meter>
        <div class="capacity-meta"><span>已使用 ${formatSize(used)}（${percent}%）</span><span>${checked ? '回報時間：' + checked : ''}</span></div>
        ${space.available_bytes < space.free_bytes ? `<p class="capacity-note">此帳號可用空間：${formatSize(space.available_bytes)}</p>` : ''}
        ${result.space_error ? '<p class="capacity-note">暫時無法更新，顯示上次成功取得的容量</p>' : ''}`;
    }

    async function refreshSpace({force = false} = {}) {
      if (readingSpace) return;
      readingSpace = true;
      const version = settingsVersion;
      try {
        const body = {action:'nas_space'};
        if (force) body.force = true;
        const response = await fetch('/api/download/action', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
        const result = await response.json();
        if (version !== settingsVersion) return;
        if (!response.ok || !result.success) throw new Error(result.error || 'NAS 容量讀取失敗');
        savedReading = result;
        if (Number.isInteger(result.capacity_refresh_seconds) && result.capacity_refresh_seconds >= 15 && result.capacity_refresh_seconds !== refreshSeconds) {
          refreshSeconds = result.capacity_refresh_seconds;
          schedulePolling();
        }
        renderSpace(result, 'nas-space-queue');
        if (!testedSpace) renderSpace(result, 'nas-space-settings');
      } catch (error) {
        if (version !== settingsVersion) return;
        const result = {...savedReading, space_error:error.message};
        renderSpace(result, 'nas-space-queue');
        if (!testedSpace) renderSpace(result, 'nas-space-settings');
      } finally {
        readingSpace = false;
        if (version !== settingsVersion) refreshSpace();
      }
    }

    function schedulePolling() {
      if (!pollingStarted) return;
      clearTimeout(pollTimer);
      pollTimer = null;
      if (document.hidden || !['queue', 'settings'].includes(document.body?.dataset.currentTab)) return;
      pollTimer = setTimeout(async () => {
        await refreshSpace();
        schedulePolling();
      }, Math.min(refreshSeconds * 1000, 2147483647));
    }

    function startPolling() {
      if (!pollingStarted) {
        pollingStarted = true;
        document.addEventListener('visibilitychange', () => {
          schedulePolling();
          if (!document.hidden && ['queue', 'settings'].includes(document.body?.dataset.currentTab)) refreshSpace();
        });
      }
      schedulePolling();
    }

    function load(settings = {}) {
      settingsVersion++;
      testedSpace = false;
      savedReading = {enabled: settings.enabled};
      renderSpace({}, 'nas-space-queue');
      renderSpace({}, 'nas-space-settings');
      const interval = document.getElementById('nas-capacity-refresh-seconds');
      const sync = document.getElementById('nas-index-sync-hours');
      if (interval) interval.value = settings.capacity_refresh_seconds ?? 60;
      if (sync) sync.value = settings.index_sync_hours ?? 6;
      if (Number.isInteger(settings.capacity_refresh_seconds) && settings.capacity_refresh_seconds >= 15) {
        refreshSeconds = settings.capacity_refresh_seconds;
        schedulePolling();
      }
      document.getElementById('nas-space-settings-label').textContent = '已儲存 NAS 的容量';
      document.getElementById('nas-storage-mode').value = settings.enabled ? (['direct', 'smb'].includes(settings.mode) ? settings.mode : 'upload') : 'local';
      document.getElementById('nas-direct-path').value = settings.direct_path || '';
      updateMode();
      ['host', 'share', 'directory', 'username'].forEach(key => document.getElementById('nas-' + key).value = settings[key] || '');
      document.getElementById('nas-password').value = '';
      document.getElementById('nas-status').textContent = settings.password_saved ? '密碼已保存；留空可沿用。變更 NAS 位址或帳號時請重新輸入密碼。' : '尚未保存 NAS 密碼';
    }
    function payload() {
      const mode = document.getElementById('nas-storage-mode').value;
      const settings = {enabled: mode !== 'local', mode: mode === 'local' ? 'upload' : mode, direct_path: document.getElementById('nas-direct-path').value};
      ['host', 'share', 'directory', 'username', 'password'].forEach(key => settings[key] = document.getElementById('nas-' + key).value);
      const interval = document.getElementById('nas-capacity-refresh-seconds');
      const sync = document.getElementById('nas-index-sync-hours');
      if (interval) settings.capacity_refresh_seconds = Number(interval.value);
      if (sync) settings.index_sync_hours = Number(sync.value);
      return settings;
    }

    function updateMode() {
      const mode = document.getElementById('nas-storage-mode').value;
      connectionTestVersion++;
      const status = document.getElementById('nas-status');
      status.textContent = mode === 'local' ? '' : '設定隨下方儲存按鈕永久保存';
      status.classList.toggle('settings-status-error', false);
      status.classList.toggle('settings-status-success', false);
      if (testedSpace) {
        testedSpace = false;
        document.getElementById('nas-space-settings-label').textContent = '已儲存 NAS 的容量';
        renderSpace({}, 'nas-space-settings');
      }
      document.getElementById('nas-maintenance-fields')?.classList.toggle('hidden', mode === 'local');
      if (mode === 'local') document.getElementById('nas-space-settings')?.classList.toggle('hidden', true);
      document.getElementById('nas-direct-fields').classList.toggle('hidden', mode !== 'direct');
      document.getElementById('nas-upload-fields').classList.toggle('hidden', !['upload', 'smb'].includes(mode));
      document.getElementById('nas-address-help').classList.toggle('hidden', !['upload', 'smb'].includes(mode));
      document.getElementById('nas-credentials').classList.toggle('hidden', !['upload', 'smb'].includes(mode));
      document.getElementById('nas-credentials-help').textContent = mode === 'direct'
        ? '使用系統已掛載的資料夾，不需在此填寫帳密。'
        : mode === 'local' ? '完成檔存到本機資料夾；可另外指定上方暫存區。'
        : '填寫 NAS 位置與帳密後測試連線。設定暫存區後，分段與合成只在暫存區處理；密碼留空沿用。';
      document.getElementById('nas-test-button').disabled = mode === 'local';
      document.getElementById('setting-download-dir').disabled = ['direct', 'smb'].includes(mode);
      const pathFields = document.getElementById('setting-local-path-fields');
      if (pathFields) pathFields.hidden = ['direct', 'smb'].includes(mode);
      const pathLabel = document.getElementById('setting-download-dir-label');
      if (pathLabel) pathLabel.textContent = mode === 'upload' ? '本機副本資料夾' : '本機存放資料夾';
    }

    async function testConnection() {
      const button = document.getElementById('nas-test-button');
      const status = document.getElementById('nas-status');
      const version = ++connectionTestVersion;
      button.disabled = true;
      status.textContent = '連線與寫入測試中…';
      status.classList.toggle('settings-status-error', false);
      status.classList.toggle('settings-status-success', false);
      try {
        const settings = payload();
        if (settings.mode === 'direct' && /^smb:/i.test(settings.direct_path.trim())) {
          throw new Error('請填寫已掛載路徑，例如 /nas。使用 SMB 網址時，請選「NAS（帳密連線）」。');
        }
        const response = await fetch('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({test_nas: true, nas: settings})});
        const result = await response.json();
        if (version !== connectionTestVersion) return;
        if (!response.ok || !result.success) throw new Error(result.error || '測試失敗');
        status.textContent = '連線與寫入成功。請按「儲存所有設定」保留設定。';
        status.classList.toggle('settings-status-success', true);
        testedSpace = true;
        document.getElementById('nas-space-settings-label').textContent = '本次連線測試容量';
        renderSpace(result, 'nas-space-settings');
      } catch (error) {
        if (version !== connectionTestVersion) return;
        status.textContent = `測試失敗：${error.message}`;
        status.classList.toggle('settings-status-error', true);
        testedSpace = true;
        renderSpace({}, 'nas-space-settings');
      } finally {
        if (version === connectionTestVersion) button.disabled = false;
      }
    }

    return {load, payload, updateMode, testConnection, refreshSpace, startPolling, renderSpace, formatSize};
})();
