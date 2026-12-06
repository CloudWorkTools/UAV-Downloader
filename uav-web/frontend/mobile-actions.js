window.addEventListener('DOMContentLoaded', () => {
  const mobile = matchMedia('(max-width: 639px)');
  const byId = id => document.getElementById(id);
  const fab = document.createElement('button');
  fab.id = 'mobile-action-fab';
  fab.type = 'button';
  fab.setAttribute('aria-label', '開啟功能選單');
  fab.setAttribute('aria-expanded', 'false');
  fab.setAttribute('aria-controls', 'mobile-action-dialog');
  fab.innerHTML = `<img src="/mascot-fab.svg" alt="" width="64" height="64">
    <svg class="magic-sigil" viewBox="0 0 64 64" aria-hidden="true">
      <circle cx="32" cy="32" r="24" fill="none" stroke="currentColor" stroke-opacity=".36" stroke-dasharray="2 5"/>
      <circle cx="32" cy="32" r="19" fill="none" stroke="currentColor" stroke-opacity=".55"/>
      <path d="M32 13c2 11 6 16 18 19-12 3-16 8-18 19-2-11-6-16-18-19 12-3 16-8 18-19Z" fill="currentColor"/>
      <path d="M32 23c1 5 4 8 9 9-5 1-8 4-9 9-1-5-4-8-9-9 5-1 8-4 9-9Z" fill="#553573"/>
      <path d="M48 12v8m-4-4h8M16 45v8m-4-4h8" stroke="currentColor" stroke-linecap="round"/>
    </svg>`;
  const badge = document.createElement('span');
  badge.id = 'mobile-selection-count';
  badge.hidden = true;
  fab.append(badge);
  const dialog = document.createElement('dialog');
  dialog.id = 'mobile-action-dialog';
  dialog.hidden = true;
  dialog.innerHTML = '<svg id="mobile-action-links" viewBox="-256 -256 256 256" aria-hidden="true"></svg><nav id="mobile-action-trail" aria-label="選單路徑"></nav><div id="mobile-action-items"></div>';
  dialog.insertAdjacentHTML('afterbegin', `
    <svg class="magic-orbit" viewBox="-170 -170 200 200" aria-hidden="true">
      <g fill="none" stroke="currentColor">
        <path class="magic-arc" pathLength="1" d="M-140 0A140 140 0 0 1 0-140"/>
        <path opacity=".46" stroke-dasharray="1 6" d="M-153 7A153 153 0 0 1 8-153"/>
        <path opacity=".48" d="M0 0Q-60-18-140 0M0 0Q-16-70 0-140"/>
        <path class="magic-desktop-branch" opacity=".48" d="M0 0Q-42-56-99-99"/>
        <path class="magic-mobile-branch" opacity=".55" d="M0 0Q-102-37-144-152"/>
      </g>
      <path class="magic-stars" fill="currentColor" d="M-120-65l2 5 5 2-5 1-2 6-2-6-5-1 5-2Zm63-71 2 6 6 2-6 2-2 6-2-6-6-2 6-2Zm-21 44 1 4 4 1-4 1-1 4-1-4-4-1 4-1Z"/>
      <circle cx="-82" cy="-36" r="2" fill="currentColor"/>
      <circle cx="-37" cy="-87" r="1.5" fill="currentColor"/>
    </svg>`);
  document.body.append(fab, dialog);
  const selectionActions = ['select-page-button', 'download-selected-button', 'browse-clear-mobile'];
  const groups = {
    browse: ['瀏覽功能', [['影片選取', 'selection'], ['新增網址', 'queue-add-mobile']]],
    queue: ['下載功能', [['新增任務', 'queue-add-mobile'], ['批次處理', 'batch'], ['佇列整理', 'organize']]],
    selection: ['影片選取', [...selectionActions]],
    magicBrowse: ['瀏覽功能', [...selectionActions, ['新增網址', 'queue-add-mobile']]],
    batch: ['批次處理', ['queue-selection-mode', 'select-tasks-button', 'delete-tasks-button', 'pause-tasks-button', 'resume-tasks-button', 'retry-tasks-button', 'force-merge-selected-button', 'edit-tasks-button', 'cancel-tasks-button']],
    organize: ['佇列整理', ['resume-unfinished-button', 'force-merge-all-button', 'remove-duplicate-tasks-button', 'select-force-merged-button', 'clear-completed-button', 'queue-probe-mobile']],
  };
  let stack = [];
  let page;
  let rootGroup;
  const book = byId('search-book');
  const workspace = book.closest('.workspace-scroll');
  let positionFrame;
  function positionMagic() {
    if (!fab.hasAttribute('data-magic') || positionFrame) return;
    positionFrame = requestAnimationFrame(() => {
      positionFrame = undefined;
      if (!fab.hasAttribute('data-magic')) return;
      const bookRect = book.getBoundingClientRect();
      const next = byId('btn-next-page').getBoundingClientRect();
      const activity = byId('backend-activity-panel').getBoundingClientRect();
      const viewport = workspace.getBoundingClientRect();
      const size = fab.offsetWidth;
      const maxTop = innerHeight - size - 16;
      const minTopForPetals = Math.min(160, maxTop);
      const rightEdge = Math.min(innerWidth - 16, bookRect.right - 8);
      const preferredTop = Math.max(minTopForPetals, Math.min(maxTop, bookRect.bottom - 12));
      const petalReach = mobile.matches ? 220 : 140;
      const obstacles = [next, activity]
        .filter(rect => rect.left < rightEdge && rect.right > rightEdge - size - (rect === activity ? petalReach : 0))
        .map(rect => ({top: Math.max(rect.top, viewport.top), bottom: Math.min(rect.bottom, viewport.bottom)}))
        .filter(rect => rect.top < rect.bottom);
      const clearTop = [preferredTop, ...obstacles.flatMap(({top, bottom}) => [top - size - 4, bottom + 4])]
        .filter(top => top >= minTopForPetals && top <= maxTop &&
          obstacles.every(rect => top + size <= rect.top - 4 || top >= rect.bottom + 4))
        .sort((a, b) => Math.abs(a - preferredTop) - Math.abs(b - preferredTop))[0];
      let right = rightEdge;
      if (clearTop === undefined) {
        const activityTop = Math.max(activity.top, viewport.top);
        const activityBottom = Math.min(activity.bottom, viewport.bottom);
        const besideActivity = activity.right + size + petalReach + 4;
        right = activityTop < activityBottom && preferredTop + size > activityTop && preferredTop < activityBottom &&
          besideActivity <= innerWidth - 16 ? besideActivity : Math.min(rightEdge, next.left - 4);
      }
      document.body.style.setProperty('--magic-right', `${innerWidth - right}px`);
      document.body.style.setProperty('--magic-bottom', `${innerHeight - (clearTop ?? preferredTop) - size}px`);
    });
  }
  function close() {
    if (dialog.hidden) return;
    dialog.close();
    dialog.hidden = true;
    document.body.append(fab);
    fab.setAttribute('aria-expanded', 'false');
    syncRows();
    if (!fab.hidden) fab.focus({preventScroll: true});
  }
  function syncRows() {
    dialog.querySelectorAll('[data-mobile-source]').forEach(button => {
      const source = byId(button.dataset.mobileSource);
      button.textContent = source.id === 'browse-clear-mobile' ? '清除全部' : source.textContent;
      button.hidden = source.disabled || source.hidden || (source.id === 'browse-clear-mobile' && byId('selected-count').textContent === '0');
    });
    const count = Number(byId('selected-count').textContent) || 0;
    function hasActions(group) {
      return groups[group][1].some(entry => {
        const id = Array.isArray(entry) ? entry[1] : entry;
        if (id in groups) return hasActions(id);
        const source = byId(id);
        return source && !source.disabled && !source.hidden && (id !== 'browse-clear-mobile' || count > 0);
      });
    }
    dialog.querySelectorAll('[data-mobile-group]').forEach(button => {
      button.hidden = !hasActions(button.dataset.mobileGroup);
    });
    const visible = [...dialog.querySelectorAll('#mobile-action-items button:not([hidden])')];
    dialog.style.setProperty('--menu-height', visible.length > 4 ? '330px' : '270px');
    visible.forEach((button, index) => {
      const outer = visible.length > 4 && index >= 3;
      const ringCount = visible.length > 4 ? (outer ? visible.length - 3 : 3) : visible.length;
      const slot = outer ? index - 3 : index;
      button.style.setProperty('--angle', `${ringCount === 1 ? 45 : slot * 90 / (ringCount - 1)}deg`);
      button.style.setProperty('--radius', `${visible.length > 4 ? (outer ? 192 : 104) : 140}px`);
      button.style.setProperty('--delay', `${index * 25}ms`);
    });
    const ancestors = [...dialog.querySelectorAll('[data-mobile-ancestor]')];
    const radius = visible.length > 4 ? 252 : 212;
    const links = ancestors.map((button, index) => {
      const angle = (ancestors.length === 1 ? 45 : 30 + index * 30 / (ancestors.length - 1)) * Math.PI / 180;
      const x = -Math.cos(angle) * radius;
      const y = -Math.sin(angle) * radius;
      button.style.setProperty('--trail-x', `${x}px`);
      button.style.setProperty('--trail-y', `${y}px`);
      const line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
      line.setAttribute('x1', x);
      line.setAttribute('y1', y);
      line.setAttribute('x2', '0');
      line.setAttribute('y2', '0');
      return line;
    });
    byId('mobile-action-links').replaceChildren(...links);
    badge.textContent = count;
    badge.hidden = !count || page !== 'browse';
    const label = dialog.hidden ? '開啟功能選單' : '關閉功能選單';
    fab.setAttribute('aria-label', count && page === 'browse' ? `${label}，已選 ${count} 部` : label);
  }
  function render(focusGroup) {
    const [title, entries] = groups[stack.at(-1)];
    dialog.setAttribute('aria-label', title);
    byId('mobile-action-trail').replaceChildren(...stack.slice(1).map((group, index) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.dataset.mobileAncestor = group;
      const label = document.createElement('span');
      label.textContent = groups[group][0];
      button.append(label);
      button.setAttribute('aria-label', `${groups[group][0]}，返回${groups[stack[index]][0]}`);
      button.onclick = () => {stack.length = index + 1;render(group);};
      return button;
    }));
    byId('mobile-action-items').replaceChildren(...entries.map(entry => {
      const button = document.createElement('button');
      button.type = 'button';
      if (Array.isArray(entry) && entry[1] in groups) {
        button.textContent = entry[0] + ' ›';
        button.dataset.mobileGroup = entry[1];
        button.onclick = () => {stack.push(entry[1]);render();};
      } else {
        const id = Array.isArray(entry) ? entry[1] : entry;
        button.dataset.mobileSource = id;
        button.onclick = () => {const source = byId(id);if (source.disabled || source.hidden) return;close();source.click();};
      }
      return button;
    }));
    syncRows();
    (dialog.querySelector(`[data-mobile-group="${focusGroup}"]:not([hidden])`) || dialog.querySelector('#mobile-action-items button:not([hidden])') || fab).focus();
  }
  fab.onclick = () => {
    if (!dialog.hidden) {close();return;}
    dialog.append(fab);
    stack = [rootGroup];
    dialog.hidden = false;
    dialog.showModal();
    fab.setAttribute('aria-expanded', 'true');
    fab.setAttribute('aria-label', '關閉功能選單');
    render();
  };
  dialog.addEventListener('cancel', event => {event.preventDefault();close();});
  dialog.addEventListener('click', event => {if (event.target === dialog) {const r = dialog.getBoundingClientRect();if (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom) close();}});
  function syncPage() {
    const next = ['browse', 'queue'].find(id => !byId('tab-' + id).classList.contains('hidden'));
    const magic = next === 'browse' && document.documentElement.dataset.ui === 'new';
    const group = magic ? (mobile.matches ? 'magicBrowse' : 'selection') : mobile.matches ? next : undefined;
    if (group !== rootGroup || magic !== dialog.hasAttribute('data-magic')) close();
    page = next;
    rootGroup = group;
    fab.toggleAttribute('data-magic', magic);
    dialog.toggleAttribute('data-magic', magic);
    fab.hidden = !group;
    positionMagic();
    syncRows();
  }
  const tabObserver = new MutationObserver(syncPage);
  ['browse', 'queue'].forEach(id => tabObserver.observe(byId('tab-' + id), {attributes:true, attributeFilter:['class']}));
  const stateObserver = new MutationObserver(syncRows);
  const sources = new Set(Object.values(groups).flatMap(group => group[1]).filter(entry => typeof entry === 'string'));
  sources.forEach(id => {
    stateObserver.observe(byId(id), {attributes:true, attributeFilter:['disabled','hidden'],childList:true,subtree:true,characterData:true});
  });
  stateObserver.observe(byId('selected-count'), {childList:true, subtree:true, characterData:true});
  const positionObserver = new ResizeObserver(positionMagic);
  positionObserver.observe(book);
  positionObserver.observe(workspace);
  positionObserver.observe(byId('pagination-bar'));
  positionObserver.observe(byId('backend-activity-panel'));
  workspace.addEventListener('scroll', positionMagic, {passive: true});
  window.addEventListener('resize', positionMagic);
  mobile.addEventListener('change', syncPage);
  document.addEventListener('uav:appearance', syncPage);
  syncPage();
});
