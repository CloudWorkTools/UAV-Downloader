const frame = document.getElementById('great-wave-frame');
const toggle = document.getElementById('great-wave-toggle');
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
let session;

function syncWave() {
  const active = document.documentElement.dataset.appearance === 'wave'
    && !reduced.matches && !document.hidden;
  if (!active) {
    session?.abort();
    session = undefined;
    return;
  }
  if (session) return;

  session = new AbortController();
  const { signal } = session;
  import('./vendor/wave-parallax.mjs')
    .then(({ mountWave }) => { if (!signal.aborted) return mountWave(frame, toggle, signal); })
    .catch(() => {}); // 圖形資源無法載入時，由原畫接手顯示。
}

document.addEventListener('uav:appearance', syncWave);
document.addEventListener('visibilitychange', syncWave);
reduced.addEventListener('change', syncWave);
syncWave();
