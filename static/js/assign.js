/* Assign form: load the scopes for the chosen scope level from /api/scopes.
   Device functions are checkboxes; for Devices, the list shows only devices
   whose function is ticked. Lists are cached per level (+ functions). */
(function () {
  const cache = {};

  function ticked(form) {
    return Array.from(form.querySelectorAll('.js-persona:checked'))
                .map(function (c) { return c.value; });
  }

  async function load(form) {
    const level = form.querySelector('.js-level').value;
    const personas = ticked(form).join(',');
    const sel = form.querySelector('.js-scope');
    const key = level + '|' + (level === 'device' ? personas : '');
    sel.innerHTML = '';
    sel.add(new Option('Loading...', ''));
    sel.disabled = true;
    try {
      if (!cache[key]) {
        const r = await fetch('/api/scopes?level=' + encodeURIComponent(level) +
                              '&persona=' + encodeURIComponent(personas));
        const j = await r.json();
        if (!r.ok) throw new Error(j.error || ('HTTP ' + r.status));
        cache[key] = j.items;
      }
      const items = cache[key];
      sel.innerHTML = '';
      if (!items.length) {
        sel.add(new Option('(none found)', ''));
        return;
      }
      if (items.length > 1) sel.add(new Option('Select...', ''));
      items.forEach(function (i) { sel.add(new Option(i.name, i.scope_id)); });
    } catch (e) {
      sel.innerHTML = '';
      sel.add(new Option('Could not load: ' + e.message, ''));
      delete cache[key];
    } finally {
      sel.disabled = false;
    }
  }

  document.addEventListener('change', function (e) {
    const f = e.target.closest('form.js-assign');
    if (!f) return;
    if (e.target.matches('.js-level')) load(f);
    // Device list depends on the ticked functions.
    if (e.target.matches('.js-persona') &&
        f.querySelector('.js-level').value === 'device') load(f);
  });

  // "All" / "None" links next to the device function checkboxes.
  document.addEventListener('click', function (e) {
    const a = e.target.closest('.js-all, .js-none');
    if (!a) return;
    e.preventDefault();
    const f = a.closest('form.js-assign');
    const on = a.classList.contains('js-all');
    f.querySelectorAll('.js-persona').forEach(function (c) { c.checked = on; });
    if (f.querySelector('.js-level').value === 'device') load(f);
  });

  // Block submit with nothing ticked.
  document.addEventListener('submit', function (e) {
    const f = e.target.closest('form.js-assign');
    if (f && !ticked(f).length) {
      e.preventDefault();
      alert('Tick at least one device function.');
    }
  });

  // Load when an Assign section is first opened ('toggle' doesn't bubble).
  document.addEventListener('toggle', function (e) {
    const d = e.target;
    if (d.tagName === 'DETAILS' && d.open) {
      const f = d.querySelector('form.js-assign');
      if (f && !f.dataset.loaded) { f.dataset.loaded = '1'; load(f); }
    }
  }, true);
})();
