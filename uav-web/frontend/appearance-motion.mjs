import { daylightAt, seasonAt } from './appearance-daylight.mjs';

const root = document.documentElement;
const seasonSelect = document.getElementById('uav-scene-season');
const toggle = document.getElementById('uav-motion-toggle');
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
let scene;
let loading = false;
let paused = false;
let downloading = false;
let clock;
let seasonPreference = 'auto';
try {
  const stored = localStorage.getItem('uav-scene-season');
  if (['auto', 'spring', 'summer', 'autumn', 'winter'].includes(stored)) seasonPreference = stored;
} catch {}
if (seasonSelect) {
  seasonSelect.value = seasonPreference;
  seasonSelect.addEventListener('change', () => {
    seasonPreference = ['auto', 'spring', 'summer', 'autumn', 'winter'].includes(seasonSelect.value)
      ? seasonSelect.value : 'auto';
    try { localStorage.setItem('uav-scene-season', seasonPreference); } catch {}
    updateSeason();
  });
}

function updateSeason() {
  scene?.setSeason(seasonAt(seasonPreference, new Date()));
}

function updateDaylight() {
  updateSeason();
  const daylight = daylightAt(new Date());
  root.style.setProperty('--uav-sky-background', daylight.sky);
  scene?.setDaylight(daylight);
}

function syncClock() {
  clearInterval(clock);
  clock = null;
  if (root.dataset.ui !== 'new') {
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
    if (still) scene.stop();
    else scene.start();
  }
}

toggle.addEventListener('click', () => { paused = !paused; syncMotion(); });
reduced.addEventListener('change', syncMotion);
document.addEventListener('visibilitychange', syncMotion);
window.addEventListener('uav:video-transfer', event => {
  downloading = event.detail;
  scene?.setDownloading(downloading);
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
  if (root.dataset.ui !== 'new') {
    removeScene();
    return;
  }
  if (loading || scene) return;

  loading = true;
  try {
    syncClock();
    const {createScene} = await import('./appearance-scene.mjs');
    if (root.dataset.ui !== 'new') return;
    const next = await createScene(removeScene);
    if (root.dataset.ui !== 'new') {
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
    console.warn('背景動畫無法載入', error);
  } finally {
    loading = false;
  }
}
document.addEventListener('uav:appearance', syncAppearance);
syncAppearance();
