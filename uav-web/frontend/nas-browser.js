(() => {
  const el = id => document.getElementById(`nas-browser-${id}`);
  const pageSize = 50;
  let path = [];
  let entries = [];
  let page = 0;
  let request = 0;
  const date = value => Number.isFinite(value) ? new Date(value * 1000).toLocaleString('zh-TW') : '—';

  function render() {
    el('path').textContent = ['NAS 下載目錄', ...path].join(' / ');
    el('up').disabled = !path.length;
    const pages = Math.max(1, Math.ceil(entries.length / pageSize));
    el('page').textContent = `第 ${page + 1} / ${pages} 頁，共 ${entries.length} 項`;
    el('prev').disabled = page === 0;
    el('next').disabled = page + 1 >= pages;
    el('pagination').hidden = pages === 1;
    el('table').hidden = entries.length === 0;
    el('entries').replaceChildren();
    for (const entry of entries.slice(page * pageSize, (page + 1) * pageSize)) {
      const row = document.createElement('tr');
      const name = document.createElement('td');
      const nameContent = document.createElement('div');
      nameContent.className = 'nas-browser-row-name';
      const label = document.createElement(entry.directory ? 'button' : 'span');
      const size = entry.directory ? '—' : NasSettings.formatSize(entry.size);
      const modified = date(entry.modified_at);
      label.textContent = entry.name;
      label.className = 'nas-browser-name';
      nameContent.append(label);
      if (entry.directory) {
        label.type = 'button';
        label.onclick = () => {
          path = [...path, entry.name];
          load({focus: true});
        };
      } else {
        const detail = document.createElement('button');
        detail.type = 'button';
        detail.className = 'nas-browser-detail';
        detail.textContent = '詳細資訊';
        detail.setAttribute('aria-label', `查看 ${entry.name} 的詳細資訊`);
        detail.onclick = () => {
          el('detail-name').textContent = entry.name;
          el('detail-size').textContent = size;
          el('detail-time').textContent = modified;
          el('dialog').showModal();
        };
        nameContent.append(detail);
      }
      name.append(nameContent);
      row.append(name);
      for (const value of [size, modified]) {
        const cell = document.createElement('td');
        cell.textContent = value;
        row.append(cell);
      }
      el('entries').append(row);
    }
  }

  async function load({focus = false} = {}) {
    const token = ++request;
    entries = [];
    page = 0;
    el('settings').hidden = true;
    el('refresh').textContent = '重新整理';
    el('status').textContent = '讀取中…';
    render();
    if (focus) el('path').focus();
    try {
      const response = await fetch('/api/download/action', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({action:'nas_list_files', path})});
      const result = await response.json();
      if (token !== request) return;
      if (!response.ok || !result.success) {
        el('settings').hidden = result.code !== 'disabled';
        if (result.code === 'changed') path = [];
        throw new Error(result.error || '無法讀取 NAS');
      }
      entries = result.entries;
      el('status').textContent = entries.length ? '' : '這個資料夾目前沒有檔案或子資料夾';
      render();
    } catch (error) {
      if (token !== request) return;
      el('status').textContent = error.message === 'Failed to fetch' ? '無法讀取 NAS' : error.message;
      el('refresh').textContent = '重試';
      render();
    }
  }

  function showPage(next) {
    page = next;
    render();
    el('path').focus();
  }

  function invalidate() {
    request++;
    path = [];
    entries = [];
    page = 0;
    if (el('dialog').open) el('dialog').close();
    el('status').textContent = '';
    render();
  }

  el('up').onclick = () => {
    path.pop();
    load({focus: true});
  };
  el('refresh').onclick = () => load();
  el('prev').onclick = () => showPage(page - 1);
  el('next').onclick = () => showPage(page + 1);
  window.nasBrowser = {
    open() {
      invalidate();
      return load();
    },
    invalidate,
  };
})();
