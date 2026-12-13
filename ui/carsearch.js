/* ModLab: gedeelde autozoeker voor alle autolijsten.
   <script src="/carsearch.js"></script>
   CarSearch.attach(input, onChange)   zet een 🔍- en ✕-knop naast het zoekveld; Enter zoekt, Esc wist
   CarSearch.test(q, code, extra)      true als elk woord van q in de code, de merknaam (AUD -> Audi) of extra staat
   De merknamen komen van /api/cars/makes (zelfde lijst als de server); daarna wordt onChange nog eens aangeroepen. */
(function () {
  const S = {
    makes: {}, cbs: [],
    brand(code) { return this.makes[String(code || '').split('_')[0].toUpperCase()] || ''; },
    test(q, code, extra) {
      const words = String(q || '').toLowerCase().split(/\s+/).filter(Boolean);
      if (!words.length) return true;
      const c = String(code || '');
      const hay = (c + ' ' + c.replace(/_/g, ' ') + ' ' + this.brand(c) + ' ' + (extra || '')).toLowerCase();
      return words.every(w => hay.includes(w));
    },
    attach(input, onChange) {
      if (typeof input === 'string') input = document.getElementById(input);
      if (!input || input.dataset.carsearch) return;
      input.dataset.carsearch = '1';
      const L = (nl, en) => (window.I18N && I18N.lang === 'en') ? en : nl;
      const wrap = document.createElement('span');
      wrap.className = 'carsearch';
      wrap.style.cssText = 'display:inline-flex;gap:4px;align-items:center;flex-wrap:nowrap';
      input.parentNode.insertBefore(wrap, input);
      wrap.appendChild(input);
      if (input.style.width === '100%') { wrap.style.display = 'flex'; wrap.style.width = '100%'; input.style.width = 'auto'; input.style.flex = '1'; input.style.minWidth = '0'; }
      const mk = (txt, nl, en) => {
        const b = document.createElement('button');
        b.type = 'button'; b.textContent = txt; b.dataset.nl = nl; b.dataset.en = en; b.title = L(nl, en);
        b.style.cssText = 'padding:4px 8px;cursor:pointer';
        wrap.appendChild(b);
        return b;
      };
      const go = mk('🔍', 'Zoeken (ook op merk, bv. audi r8)', 'Search (also by make, e.g. audi r8)');
      const clr = mk('✕', 'Zoekveld wissen', 'Clear search');
      if (!input.placeholder || /^zoek/i.test(input.placeholder)) input.placeholder = L('zoek auto of merk (bv. audi r8)', 'search car or make (e.g. audi r8)');
      const fire = () => { clr.style.visibility = input.value ? 'visible' : 'hidden'; onChange && onChange(); };
      go.onclick = () => { fire(); input.focus(); };
      clr.onclick = () => { input.value = ''; fire(); input.focus(); };
      input.addEventListener('keydown', e => {
        if (e.key === 'Enter') { e.preventDefault(); fire(); }
        if (e.key === 'Escape') { input.value = ''; fire(); }
      });
      input.addEventListener('input', () => { clr.style.visibility = input.value ? 'visible' : 'hidden'; });
      clr.style.visibility = input.value ? 'visible' : 'hidden';
      if (window.I18N && I18N.onchange) I18N.onchange(() => wrap.querySelectorAll('button').forEach(b => { b.title = L(b.dataset.nl, b.dataset.en); }));
      this.cbs.push(() => onChange && onChange());
    },
  };
  fetch('/api/cars/makes').then(r => r.ok ? r.json() : {}).then(m => {
    S.makes = m || {};
    S.cbs.forEach(f => { try { f(); } catch (e) { console.error(e); } });
  }).catch(() => {});
  window.CarSearch = S;
})();
