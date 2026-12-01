(() => {
  const key = 'uav-interface-appearance';
  const root = document.documentElement;
  let initial = 'classic';
  try {
    if (localStorage.getItem(key) === 'new') initial = 'new';
  } catch {}
  root.dataset.ui = initial;

  function choose(value, persist) {
    const next = value === 'new' ? 'new' : 'classic';
    const changed = root.dataset.ui !== next;
    root.dataset.ui = next;
    document.querySelectorAll('input[name="appearance"]').forEach(input => {
      input.checked = input.value === next;
    });
    if (persist) {
      try { localStorage.setItem(key, next); } catch {}
    }
    if (changed) document.dispatchEvent(new Event('uav:appearance'));
  }

  document.addEventListener('DOMContentLoaded', () => {
    choose(root.dataset.ui, false);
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
