import { daylightAt, seasonAt } from './appearance-daylight.mjs';

const root = document.documentElement;
const seasonSelect = document.getElementById('uav-scene-season');
const seasonKey = 'uav-scene-season';
const toggle = document.getElementById('uav-motion-toggle');
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
let scene;
let generation = 0;
let paused = false;
let downloading = false;
let clock;
if (seasonSelect) {
  try { seasonSelect.value = localStorage.getItem(seasonKey) ?? 'auto'; } catch {}
  if (!seasonSelect.value) seasonSelect.value = 'auto';
  seasonSelect.addEventListener('change', () => {
    try { localStorage.setItem(seasonKey, seasonSelect.value); } catch {}
    updateSeason(new Date());
  });
}

function updateSeason(date) {
  scene?.setSeason(seasonAt(seasonSelect?.value, date));
}

function updateDaylight() {
  const date = new Date();
  updateSeason(date);
  const daylight = daylightAt(date);
  root.style.setProperty('--uav-sky-background', daylight.sky);
  scene?.setDaylight(daylight);
}

function isSceneMode(mode) {
  return mode === 'new' || mode === 'workbench';
}

function syncClock() {
  clearInterval(clock);
  clock = null;
  if (!isSceneMode(root.dataset.appearance)) {
    root.style.removeProperty('--uav-sky-background');
    return;
  }
  if (document.hidden || paused) return;
  updateDaylight();
  if (!reduced.matches) clock = setInterval(updateDaylight, 1000);
}

function syncMotion() {
  syncClock();
  const still = paused || reduced.matches || document.hidden;
  root.dataset.motion = scene ? (still ? 'paused' : 'running') : 'off';
  toggle.disabled = reduced.matches;
  toggle.textContent = reduced.matches ? '已減少動畫' : paused ? '恢復動畫' : '暫停動畫';
  if (scene) {
    if (still) {
      // Stop any delivery performance; resume re-reads current state, never replays.
      scene.stopDelivery();
      // 暫停或背景都收起角色；恢復時只讀取目前狀態，不補播送達。
      scene.setDownloading(false);
      scene.stop();
    } else {
      scene.start();
      scene.setDownloading(downloading);
    }
  }
}

toggle.addEventListener('click', () => { paused = !paused; syncMotion(); });
reduced.addEventListener('change', syncMotion);
document.addEventListener('visibilitychange', syncMotion);
window.addEventListener('uav:video-transfer', event => {
  const {live, active, delivered} = event.detail;
  downloading = live && active;
  if (!live) {
    // 斷線:立刻取消送達並重繪,再收起角色;恢復後只讀取目前狀態,不補播。
    scene?.stopDelivery();
    scene?.setDownloading(downloading);
    return;
  }
  const canAnimate = !paused && !reduced.matches && !document.hidden && isSceneMode(root.dataset.appearance);
  scene?.setDownloading(downloading && canAnimate);
  // One-shot drop: only while the scene can perform now; never queue or replay.
  if (delivered.length && scene && canAnimate) {
    scene.deliver();
  }
});

function removeScene() {
  scene?.destroy();
  scene = null;
  root.style.removeProperty('--uav-motion-icon');
  root.style.removeProperty('--uav-motion-carrier');
  root.removeAttribute('data-motion-courier');
  toggle.hidden = true;
  syncMotion();
}

async function syncAppearance() {
  const mode = root.dataset.appearance;
  const token = ++generation;
  removeScene();
  if (!isSceneMode(mode)) return;

  try {
    const {createScene} = mode === 'new'
      ? await import('./appearance-landscape.mjs')
      : await import('./vendor/storm-scene.mjs');
    if (token !== generation) return;
    let next;
    next = await createScene(() => {
      if (next && scene === next && token === generation) removeScene();
    });
    if (token !== generation) {
      next.destroy();
      return;
    }
    scene = next;
    scene.mount();
    updateDaylight();
    scene.setDownloading(downloading);
    toggle.hidden = false;
    root.style.setProperty('--uav-motion-icon', `url("${scene.icon}")`);
    if (scene.carrier) {
      root.setAttribute('data-motion-courier', '');
      root.style.setProperty('--uav-motion-carrier', `url("${scene.carrier}")`);
    }
    syncMotion();
  } catch (error) {
    if (token !== generation) return;
    console.warn('背景動畫無法載入', error);
    if (scene) removeScene();
  }
}
document.addEventListener('uav:appearance', syncAppearance);
syncAppearance();
