(() => {
  const key = 'uav-interface-appearance';
  const root = document.documentElement;
  const normalize = value => ['new', 'workbench', 'wave'].includes(value) ? value : 'classic';
  let initial = 'classic';
  try {
    initial = normalize(localStorage.getItem(key));
  } catch {}
  function applyAppearance(value) {
    root.dataset.appearance = value;
    root.dataset.ui = value === 'wave' ? 'new' : value;
  }
  applyAppearance(initial);

  function choose(value, persist) {
    const next = normalize(value);
    const changed = root.dataset.appearance !== next;
    applyAppearance(next);
    document.querySelectorAll('input[name="appearance"]').forEach(input => {
      input.checked = input.value === next;
    });
    if (persist) {
      try { localStorage.setItem(key, next); } catch {}
    }
    if (changed) document.dispatchEvent(new Event('uav:appearance'));
  }

  function bindBookTurnSound() {
    if (!window.AudioContext) return;
    const book = document.getElementById('search-book');
    const isBookBrowse = () => root.dataset.ui !== 'classic' && document.body.dataset.currentTab === 'browse' && !document.hidden;
    let audio;
    let sound;
    let prepared;
    let playing;
    document.getElementById('pagination-bar').addEventListener('click', event => {
      if (!event.isTrusted || !isBookBrowse() || !event.target.closest('#btn-prev-page, #btn-next-page')) return;
      try {
        audio ??= new window.AudioContext();
        sound ??= fetch('/book-turn.wav')
          .then(response => response.arrayBuffer())
          .then(buffer => audio.decodeAudioData(buffer))
          .catch(() => { sound = undefined; });
        prepared = Promise.all([audio.resume(), sound]).then(([, buffer]) => buffer, () => undefined);
      } catch {
        prepared = undefined;
      }
    });
    new MutationObserver(() => {
      const turn = book.dataset.turn;
      if ((turn !== 'next' && turn !== 'previous') || !isBookBrowse() || !book.querySelector('#video-grid article')) return;
      const pending = prepared;
      const deadline = performance.now() + 180;
      pending?.then(buffer => {
        if (pending !== prepared) return;
        prepared = undefined;
        if (!buffer || !isBookBrowse() || book.dataset.turn !== turn || performance.now() > deadline) return;
        playing?.stop();
        const source = audio.createBufferSource();
        source.buffer = buffer;
        source.connect(audio.destination);
        source.onended = () => { if (playing === source) playing = undefined; };
        source.start();
        playing = source;
      }).catch(() => {});
    }).observe(book, {attributeFilter: ['data-turn']});
    const stopWhenInactive = () => {
      if (isBookBrowse()) return;
      prepared = undefined;
      playing?.stop();
      playing = undefined;
    };
    new MutationObserver(stopWhenInactive).observe(document.body, {attributeFilter: ['data-current-tab']});
    document.addEventListener('uav:appearance', stopWhenInactive);
    document.addEventListener('visibilitychange', stopWhenInactive);
  }

  document.addEventListener('DOMContentLoaded', () => {
    choose(root.dataset.appearance, false);
    bindBookTurnSound();
    document.querySelectorAll('input[name="appearance"]').forEach(input => {
      input.addEventListener('change', () => {
        if (input.checked) choose(input.value, true);
      });
    });
  });
  window.addEventListener('storage', event => {
    if (event.key === key || event.key === null) choose(event.newValue, false);
  });
})();
