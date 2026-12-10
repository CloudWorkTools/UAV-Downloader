(() => {
  const groups = {
    active: {color: '#65c8ff', statuses: ['preparing', 'downloading', 'merging', 'subtitles', 'publishing', 'uploading', 'pausing', 'cancelling']},
    waiting: {color: '#fbbf24', statuses: ['pending', 'paused']},
    completed: {color: '#6ee7b7', statuses: ['completed']},
    failed: {color: '#fb8ea0', statuses: ['failed']},
  };
  const groupByStatus = new Map(Object.entries(groups).flatMap(([id, group]) =>
    group.statuses.map(status => [status, id])));

  window.queueIssue = task => {
    if (['pending', 'merging'].includes(task.status) && (task.phase || '').startsWith('等待暫存空間'))
      return {reason: '等待暫存空間', actions: ['capacity']};
    if (task.status !== 'failed') return null;
    const error = task.error || '';
    const reason = /Cloudflare|HTTP\s+403\b/i.test(error) ? '來源拒絕或阻擋' :
      error.startsWith('儲存寫入錯誤') ? '儲存寫入失敗' : '下載失敗';
    return {reason, actions: ['retry', ...(!task.subtitles_only ? ['edit'] : []), ...(task.can_force_merge ? ['merge'] : [])]};
  };

  window.createQueueSummary = ({panel, tab, filterBar, onFilterChange}) => {
    const buttons = [...panel.querySelectorAll('[data-queue-group]')];
    const host = panel.querySelector('.queue-summary-chart');
    const connection = panel.querySelector('.queue-summary-connection');
    const chartMessage = panel.querySelector('.queue-summary-message');
    const chartButton = panel.querySelector('#queue-summary-view');
    const filterLabel = filterBar.querySelector('span');
    const issueButton = tab.querySelector('#queue-issues-button');
    const values = Object.keys(groups).map(id => ({count: 0, color: groups[id].color}));
    let filter = '';
    let renderer = null;
    let generation = 0;
    let renderWidth = 0;
    let renderCounts = '';
    let mode = '';
    let connected = false;
    let hasSnapshot = false;
    const buttonsByGroup = new Map(buttons.map(button => [button.dataset.queueGroup, button]));

    function selectFilter(next) {
      filter = next;
      for (const button of buttons) {
        button.setAttribute('aria-pressed', String(button.dataset.queueGroup === filter));
      }
      issueButton.setAttribute('aria-pressed', String(filter === 'issues'));
      onFilterChange();
    }

    issueButton.onclick = () => selectFilter(filter === 'issues' ? '' : 'issues');

    for (const button of buttons) {
      button.style.setProperty('--summary-color', groups[button.dataset.queueGroup].color);
      button.onclick = () => selectFilter(button.dataset.queueGroup === filter ? '' : button.dataset.queueGroup);
    }
    filterBar.querySelector('button').onclick = () => {
      const previous = filter;
      selectFilter('');
      let restored;
      if (previous === 'issues') restored = issueButton;
      else if (panel.hidden) restored = tab.querySelector('#queue-title');
      else restored = buttonsByGroup.get(previous) || buttons[0];
      restored.focus();
    };

    function setConnection(isConnected) {
      connected = isConnected;
      const status = connected ? '' : hasSnapshot ? '連線中斷，保留上次的任務摘要' : '等待任務資料';
      if (connection.textContent !== status) connection.textContent = status;
    }

    function release() {
      generation++;
      const previous = renderer;
      renderer = null;
      previous?.destroy();
      host.hidden = true;
      delete host.dataset.chart;
      renderWidth = 0;
      renderCounts = '';
    }

    function fail() {
      const was3d = mode === '3d';
      release();
      if (was3d) {
        loadChart('2d', '無法顯示 3D，已返回 2D 摘要。');
      } else {
        chartMessage.textContent = '圖表無法顯示，仍可查看上方任務筆數。';
      }
    }

    function draw() {
      if (!renderer) return;
      const width = Math.floor(host.clientWidth);
      const snapshot = values.map(value => value.count).join(',');
      if (!width || (width === renderWidth && snapshot === renderCounts)) return;
      try {
        renderer.render(values, width);
        renderWidth = width;
        renderCounts = snapshot;
      } catch {
        fail();
      }
    }

    async function loadChart(next, notice = '') {
      release();
      mode = next;
      chartButton.textContent = next === '3d' ? '返回 2D 摘要' : '查看 3D 摘要';
      chartMessage.textContent = notice;
      const turn = generation;
      try {
        const module = next === '3d' ? await import('/queue-chart-three.mjs') : await import('/queue-chart-pixi.mjs');
        if (generation !== turn) return;
        const candidate = await module.createQueueChart(() => {
          if (generation === turn) fail();
        });
        if (generation !== turn) {
          candidate.destroy();
          return;
        }
        renderer = candidate;
        host.replaceChildren(candidate.canvas);
        host.hidden = false;
        host.dataset.chart = next;
        draw();
      } catch {
        if (generation === turn) fail();
      }
    }

    chartButton.onclick = () => loadChart(mode === '3d' ? '2d' : '3d');

    function syncVisibility() {
      const ui = document.documentElement.dataset.ui;
      const visible = (ui === 'new' || ui === 'workbench') && !tab.classList.contains('hidden');
      panel.hidden = !visible;
      if (visible && !mode) loadChart('2d');
      else if (!visible && mode) {
        mode = '';
        release();
      }
    }

    if (typeof ResizeObserver !== 'undefined') new ResizeObserver(draw).observe(host);
    document.addEventListener('uav:appearance', syncVisibility);
    syncVisibility();

    return {
      syncVisibility,
      setConnection,
      setTasks(tasks, fromSocket = false) {
        if (!hasSnapshot || fromSocket) {
          hasSnapshot = true;
          setConnection(connected || fromSocket);
        }
        issueButton.textContent = `需要處理（${tasks.filter(window.queueIssue).length}）`;
        const counts = {active: 0, waiting: 0, completed: 0, failed: 0};
        for (const task of tasks) {
          const group = groupByStatus.get(task.status);
          if (group) counts[group]++;
        }
        for (const [index, button] of buttons.entries()) {
          const count = counts[button.dataset.queueGroup];
          if (values[index].count === count) continue;
          values[index].count = count;
          button.querySelector('strong').textContent = count;
        }
        draw();
      },
      visibleTasks(tasks) {
        return filter ? tasks.filter(task => filter === 'issues' ? window.queueIssue(task) : groupByStatus.get(task.status) === filter) : tasks;
      },
      setFilterResult(filtered, total) {
        const active = Boolean(filter);
        const empty = active && filtered.length === 0 && total > 0;
        filterBar.hidden = !active;
        filterBar.toggleAttribute('data-empty', empty);
        const message = active
          ? '篩選：' + (filter === 'issues' ? '需要處理' : buttonsByGroup.get(filter).querySelector('span').textContent) + (empty ? '（無符合任務）' : '')
          : '';
        if (filterLabel.textContent !== message) filterLabel.textContent = message;
        return empty;
      },
    };
  };
})();
