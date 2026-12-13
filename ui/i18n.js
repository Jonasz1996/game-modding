/* ModLab i18n (NL/EN), gedeeld door alle pagina's.
   Gebruik:
     <script src="/i18n.js"></script>
     I18N.add({save:{nl:'Opslaan',en:'Save'}});
     I18N.t('save')                 -> tekst in de gekozen taal
     I18N.pick(nl, en)              -> kies tussen twee teksten (bv. uitleg die de server in beide talen geeft)
     I18N.split('Laag|Low')         -> 'Laag' of 'Low'
     <span data-i18n="save"></span>, <input data-i18n-ph="search">, <b data-i18n-title="tip">
     I18N.switcher()                -> HTML voor de NL | EN-knop; I18N.onchange(fn) om opnieuw te tekenen
   De keuze staat in localStorage 'modlab-lang' en geldt voor alle ModLab-pagina's. */
(function () {
  const saved = localStorage.getItem('modlab-lang');
  const I = {
    lang: saved === 'en' || saved === 'nl' ? saved : ((navigator.language || 'nl').toLowerCase().startsWith('nl') ? 'nl' : 'en'),
    dict: {}, cbs: [],
    add(d) { Object.assign(this.dict, d); },
    t(k, vars) {
      const e = this.dict[k];
      let s = e ? (e[this.lang] ?? e.nl ?? k) : k;
      if (vars) for (const [a, b] of Object.entries(vars)) s = s.split('{' + a + '}').join(b);
      return s;
    },
    pick(nl, en) { return this.lang === 'en' ? (en || nl || '') : (nl || en || ''); },
    split(s) { s = String(s ?? ''); const i = s.indexOf('|'); return i < 0 ? s : (this.lang === 'en' ? s.slice(i + 1) : s.slice(0, i)); },
    apply(root) {
      root = root || document;
      root.querySelectorAll('[data-i18n]').forEach(el => { el.textContent = this.t(el.dataset.i18n); });
      root.querySelectorAll('[data-i18n-html]').forEach(el => { el.innerHTML = this.t(el.dataset.i18nHtml); });
      root.querySelectorAll('[data-i18n-ph]').forEach(el => { el.placeholder = this.t(el.dataset.i18nPh); });
      root.querySelectorAll('[data-i18n-title]').forEach(el => { el.title = this.t(el.dataset.i18nTitle); });
      document.documentElement.lang = this.lang;
      document.querySelectorAll('.i18n-sw button').forEach(b => b.classList.toggle('on', b.dataset.lang === this.lang));
    },
    set(l) {
      if (l !== 'nl' && l !== 'en') return;
      this.lang = l; localStorage.setItem('modlab-lang', l); this.apply(); this.cbs.forEach(f => { try { f(l); } catch (e) { console.error(e); } });
    },
    onchange(f) { this.cbs.push(f); },
    switcher() {
      return `<span class="i18n-sw"><button data-lang="nl" onclick="I18N.set('nl')">NL</button><button data-lang="en" onclick="I18N.set('en')">EN</button></span>`;
    },
  };
  window.I18N = I;
  const st = document.createElement('style');
  st.textContent = '.i18n-sw{display:inline-flex;gap:2px}.i18n-sw button{padding:3px 8px;font-size:12px}.i18n-sw button.on{background:var(--ac,#ff7a3c);color:#1a1010;border-color:var(--ac,#ff7a3c);font-weight:700}';
  document.head.appendChild(st);
  document.addEventListener('DOMContentLoaded', () => I.apply());
})();
