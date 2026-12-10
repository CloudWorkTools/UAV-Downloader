const host = document.getElementById('workbench-scene');
if (host) {
  const root = document.documentElement;
  const statusEl = document.getElementById('workbench-status');
  const motionBtn = document.getElementById('workbench-motion');
  const dropBtn = document.getElementById('workbench-drop');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');

  let scene = null;
  let generation = 0;
  let phase = 'off';
  let manualPaused = false;
  let dropId = 0;

  // State machine transitions table
  const transitions = {
    off: { start: 'loading', stop: 'off' },
    loading: { ready: 'running', fail: 'fallback', stop: 'off' },
    running: { pause: 'paused', fail: 'fallback', stop: 'off' },
    paused: { resume: 'running', fail: 'fallback', stop: 'off' },
    fallback: { start: 'loading', stop: 'off' }
  };

  function setPhase(next) {
    phase = next;
    root.dataset.phase = next;
    syncControls();
  }

  function transition(event) {
    const next = transitions[phase]?.[event];
    if (next && next !== phase) {
      setPhase(next);
      return true;
    }
    return false;
  }

  function isManualPaused() {
    return manualPaused || reduced.matches;
  }

  function updateScene() {
    if (!scene) return;
    const motion = !isManualPaused();
    scene.update({ tab: document.body.dataset.currentTab, dropId, motion });
  }

  function syncControls() {
    const running = phase === 'running';
    const paused = phase === 'paused';
    const fallback = phase === 'fallback';

    if (motionBtn) {
      motionBtn.hidden = !(running || paused) || reduced.matches;
      motionBtn.textContent = manualPaused ? '播放粒子' : '暫停粒子';
    }

    if (dropBtn) {
      dropBtn.disabled = !running;
      dropBtn.hidden = !running || reduced.matches;
    }

    if (statusEl) {
      statusEl.textContent = fallback ? '3D 場景載入失敗' : '';
      statusEl.setAttribute('role', 'status');
    }
  }

  async function start() {
    const turn = ++generation;
    transition('start');

    try {
      const mod = await import('/vendor/workbench-scene.mjs');
      if (turn !== generation) return;

      scene = mod.mountWorkbenchScene(host);
      if (!scene) throw new Error('mount failed');

      if (scene.available === false) {
        transition('fail');
        return;
      }

      updateScene();
    } catch {
      if (turn === generation) {
        transition('fail');
      }
    }
  }

  function stop() {
    generation++;
    if (scene) {
      scene.dispose?.();
      scene = null;
    }
    manualPaused = false;
    dropId = 0;
    transition('stop');
  }

  // Event handlers
  motionBtn?.addEventListener('click', () => {
    if (reduced.matches) return;
    if (phase === 'running') {
      manualPaused = true;
      transition('pause');
    } else if (phase === 'paused') {
      manualPaused = false;
      transition('resume');
    }
    updateScene();
  });

  dropBtn?.addEventListener('click', () => {
    if (reduced.matches) return;
    if (phase !== 'running') return;
    dropId++;
    updateScene();
  });

  reduced.addEventListener('change', () => {
    if (reduced.matches) {
      if (phase === 'running') transition('pause');
    } else {
      if (phase === 'paused' && !manualPaused) transition('resume');
    }
    syncControls();
    updateScene();
  });

  // Listen for scene ready from R3F module
  const observer = new MutationObserver((mutations) => {
    for (const m of mutations) {
      if (m.type === 'attributes' && m.attributeName === 'data-scene-ready') {
        if (host.dataset.sceneReady === 'true' && phase === 'loading') {
          transition('ready');
          if (isManualPaused()) transition('pause');
          updateScene();
        } else if (host.dataset.sceneReady !== 'true' && phase !== 'off') {
          // Scene failed or was disposed externally
          transition('fail');
        }
      }
    }
  });
  observer.observe(host, { attributes: true, attributeFilter: ['data-scene-ready'] });

  // Listen for fallback event
  host.addEventListener('uav:workbench-fallback', () => {
    if (phase !== 'off') {
      transition('fail');
    }
  });

  // Listen for collision event
  host.addEventListener('uav:workbench-collision', (e) => {
    const surface = e.detail?.surface || 'unknown';
    const surfaceMap = {
      terrain: '地形',
      rock: '岩石'
    };
    if (statusEl) {
      statusEl.textContent = `碰撞偵測：${surfaceMap[surface] || surface}`;
      statusEl.setAttribute('role', 'status');
    }
  });

  // Single reconcile callback for all state changes
  function reconcile() {
    if (root.dataset.ui !== 'workbench' || document.hidden) {
      if (phase !== 'off') stop();
      return;
    } else if (phase === 'off') {
      start();
    } else {
      updateScene();
    }
  }

  // Observe tab changes, visibility changes, and appearance changes
  new MutationObserver(reconcile).observe(document.body, { attributeFilter: ['data-current-tab'] });
  document.addEventListener('visibilitychange', reconcile);
  document.addEventListener('uav:appearance', reconcile);

  // Initial state
  syncControls();
  reconcile();
}
