window.createVideoSelection = ({startDownload, startBatch}) => {
    const selectedUrls = new Set();
    let visibleUrls = [];
    let submittingDownloads = false;

    const root = document.documentElement;
    const reduced = typeof matchMedia === 'function' ? matchMedia('(prefers-reduced-motion: reduce)') : null;
    let layer;
    let flight = null;
    let pendingFlight = null;
    let flightFrame = 0;

    function inViewport(rect) {
      return rect.width > 0 && rect.height > 0 && rect.top < window.innerHeight && rect.bottom > 0 &&
        rect.left < window.innerWidth && rect.right > 0;
    }

    function flyAllowed() {
      const ui = root?.dataset?.ui;
      return (ui === 'new' || ui === 'workbench') && document.body?.dataset?.currentTab === 'browse' &&
        !document.hidden && !reduced?.matches && root.dataset.motion !== 'paused';
    }

    function nodePoint(node) {
      if (!node) return null;
      const rect = node.getBoundingClientRect();
      return inViewport(rect) ? {x: rect.left + rect.width / 2, y: rect.top + rect.height / 2} : null;
    }

    function bookPoint() {
      const book = document.getElementById('search-book');
      if (!book) return null;
      const rect = book.getBoundingClientRect();
      const top = Math.max(rect.top, 0);
      const left = Math.max(rect.left, 0);
      const bottom = Math.min(rect.bottom, window.innerHeight);
      const right = Math.min(rect.right, window.innerWidth);
      return bottom > top && right > left ? {x: (left + right) / 2, y: (top + bottom) / 2} : null;
    }

    function sigilPoint() {
      const fab = document.getElementById('mobile-action-fab');
      if (!fab || fab.hidden || !fab.hasAttribute('data-magic')) return null;
      const rect = fab.getBoundingClientRect();
      return inViewport(rect) ? {x: rect.left + rect.width / 2, y: rect.top + rect.height / 2} : null;
    }

    function ensureLayer() {
      if (!layer) {
        layer = document.createElement('div');
        layer.className = 'selection-flight-layer';
        layer.setAttribute('aria-hidden', 'true');
        document.body.appendChild(layer);
      }
      return layer;
    }

    function cancelPendingFlight() {
      if (flightFrame) cancelAnimationFrame(flightFrame);
      flightFrame = 0;
      pendingFlight = null;
    }

    function stopFlight() {
      cancelPendingFlight();
      if (!flight) return;
      // 直接取消已建立的 Animation，避免逐節點 getAnimations() 觸發 style flush。
      flight.animations.forEach(animation => animation.cancel());
      flight.nodes.forEach(node => node.remove());
      flight = null;
    }

    function scheduleFlight(url, node) {
      if (!flyAllowed()) return;
      pendingFlight = {url, node};
      // 量測與 WAAPI 建立留在下一個影格，選取處理函式只更新狀態。
      flightFrame = requestAnimationFrame(() => {
        flightFrame = 0;
        const pending = pendingFlight;
        pendingFlight = null;
        if (!pending || !flyAllowed()) return;
        const start = node ? nodePoint(node) : bookPoint();
        const target = start ? sigilPoint() : null;
        if (start && target) fly(start, target, pending.url);
      });
    }

    function fly(start, target, url) {
      const card = document.createElement('div');
      card.className = 'selection-flight-card';
      ensureLayer().appendChild(card);
      const dx = target.x - start.x;
      const dy = target.y - start.y;
      const animation = card.animate([
        {transform: `translate(${start.x}px, ${start.y}px) scale(1)`, opacity: 1},
        {transform: `translate(${start.x + dx * .5 - dy * .18}px, ${start.y + dy * .5 + dx * .18}px) scale(.7)`, opacity: .95, offset: .5},
        {transform: `translate(${target.x}px, ${target.y}px) scale(.2)`, opacity: 0},
      ], {duration: 380, easing: 'cubic-bezier(.33, .1, .25, 1)'});
      const nodes = [card];
      const animations = [animation];
      flight = {url, nodes, card, dots: [], animations};
      animation.onfinish = () => {
        if (flight?.card !== card) return;
        card.remove();
        flight.card = null;
      };
      for (let i = 0; i < 4; i++) {
        const dot = document.createElement('div');
        dot.className = 'selection-flight-dot';
        ensureLayer().appendChild(dot);
        nodes.push(dot);
        flight.dots.push(dot);
        const angle = (Math.PI / 2) * i + Math.PI / 4;
        const reach = 12 + (i % 2) * 5;
        const dotAnimation = dot.animate([
          {transform: `translate(${target.x}px, ${target.y}px) scale(.3)`, opacity: 1},
          {transform: `translate(${target.x + Math.cos(angle) * reach}px, ${target.y + Math.sin(angle) * reach}px) scale(1)`, opacity: 0},
        ], {duration: 220, delay: 380, easing: 'ease-out', fill: 'none'});
        animations.push(dotAnimation);
        dotAnimation.onfinish = () => {
          dot.remove();
          const at = flight ? flight.dots.indexOf(dot) : -1;
          if (at !== -1) {
            flight.dots.splice(at, 1);
            if (!flight.card && !flight.dots.length) flight = null;
          }
        };
      }
    }

    if (typeof document.addEventListener === 'function' && root?.dataset && typeof MutationObserver === 'function') {
      document.addEventListener('visibilitychange', () => {if (document.hidden) stopFlight();});
      document.addEventListener('uav:appearance', stopFlight);
      reduced?.addEventListener('change', () => stopFlight());
      new MutationObserver(() => {if (root.dataset.motion === 'paused') stopFlight();})
        .observe(root, {attributes: true, attributeFilter: ['data-motion']});
      new MutationObserver(() => {if (document.body?.dataset?.currentTab !== 'browse') stopFlight();})
        .observe(document.body, {attributes: true, attributeFilter: ['data-current-tab']});
      const book = document.getElementById('search-book');
      if (book) new MutationObserver(() => stopFlight()).observe(book, {attributes: true, attributeFilter: ['data-turn']});
    }

    function setVisible(urls) {
      visibleUrls = urls;
      stopFlight();
      update();
    }
    function togglePage() {
      const allSelected = visibleUrls.length > 0 && visibleUrls.every(url => selectedUrls.has(url));
      const shouldFly = flyAllowed() && visibleUrls.length && !allSelected;
      visibleUrls.forEach(url => allSelected ? selectedUrls.delete(url) : selectedUrls.add(url));
      document.querySelectorAll('#video-grid input[type="checkbox"]').forEach(c => c.checked = !allSelected);
      update();
      stopFlight();
      if (shouldFly) scheduleFlight(null, null);
    }

    function toggle(url, checked, node) {
      if (checked) {
        selectedUrls.add(url);
        update();
        stopFlight();
        if (flyAllowed()) scheduleFlight(url, node);
      } else {
        selectedUrls.delete(url);
        update();
        if (pendingFlight?.url === url || flight?.url === url) stopFlight();
      }
    }

    function update() {
      const bar = document.getElementById('selection-bar');
      const countEl = document.getElementById('selected-count');
      countEl.textContent = selectedUrls.size;
      const selectButton = document.getElementById('select-page-button');
      selectButton.disabled = !visibleUrls.length || submittingDownloads;
      selectButton.textContent = visibleUrls.length && visibleUrls.every(url => selectedUrls.has(url)) ? '清除本頁' : '全選本頁';
      const downloadButton = document.getElementById('download-selected-button');
      downloadButton.disabled = !selectedUrls.size || submittingDownloads;
      downloadButton.textContent = submittingDownloads ? '加入中…' : `下載已選 (${selectedUrls.size})`;
      if (selectedUrls.size > 0) bar.classList.remove('hidden');
      else bar.classList.add('hidden');
    }

    function clear() {
      selectedUrls.clear();
      stopFlight();
      update();
      document.querySelectorAll('#video-grid input[type="checkbox"]').forEach(c => c.checked = false);
    }

    async function download() {
      if (submittingDownloads || !selectedUrls.size) return;
      submittingDownloads = true;
      update();
      const urls = Array.from(selectedUrls);
      try {
        if (startBatch) {
          if (await startBatch(urls)) {stopFlight();urls.forEach(url => selectedUrls.delete(url));}
        } else {
          for (const url of urls) {
            if (await startDownload(url)) {stopFlight();selectedUrls.delete(url);}
          }
        }
      } finally {
        submittingDownloads = false;
        document.querySelectorAll('#video-grid input[type="checkbox"]').forEach((c, i) => c.checked = selectedUrls.has(visibleUrls[i]));
        update();
      }
    }

    return {setVisible, has: url => selectedUrls.has(url), togglePage, toggle, clear, download, cancelFlight: stopFlight};
};
