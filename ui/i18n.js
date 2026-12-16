/* ModLab i18n (NL/EN), gedeeld door alle pagina's.
   Gebruik:
     <script src="/i18n.js"></script>
     I18N.add({save:{nl:'Opslaan',en:'Save'}});
     I18N.t('save')                 -> tekst in de gekozen taal
     I18N.pick(nl, en)              -> kies tussen twee teksten (bv. uitleg die de server in beide talen geeft)
     I18N.split('Laag|Low')         -> 'Laag' of 'Low'
     <span data-i18n="save"></span>, <input data-i18n-ph="search">, <b data-i18n-title="tip">
     I18N.switcher()                -> HTML voor de NL | EN-knop; I18N.onchange(fn) om opnieuw te tekenen
     I18N.err(serverfout)          -> serverfout in de gekozen taal (laad i18n.js met data-phrases of data-auto)
   De keuze staat in localStorage 'modlab-lang' en geldt voor alle ModLab-pagina's. */
(function () {
  // webcheck 7: screenshotmodus (?mask=1 / ?mask=0) vóór de paginascripts laden, zie mask.js
  try {
    const mq = new URLSearchParams(location.search).get('mask');
    if (mq === '1') localStorage.setItem('modlab-mask', '1');
    if (mq === '0') localStorage.removeItem('modlab-mask');
    if (localStorage.getItem('modlab-mask') === '1' && !window.ModLabMask && document.readyState === 'loading') {
      document.write('<script src="/mask.js"><\/script>');
    }
  } catch (e) { /* geen localStorage: geen screenshotmodus */ }
  const saved = localStorage.getItem('modlab-lang');
  const I = {
    // testronde 2 punt 4: een verse installatie start in het Engels; NL blijft één klik (keuze wordt bewaard)
    lang: saved === 'en' || saved === 'nl' ? saved : 'en',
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
    // datum/tijd in de paginataal (NL: 13-12-2026 16:05, EN: 13/12/2026, 16:05); t = seconden, milliseconden of Date
    date(t, opts) {
      const d = t instanceof Date ? t : new Date(+t < 1e11 ? +t * 1000 : +t);
      if (isNaN(d)) return '';
      return d.toLocaleString(this.lang === 'en' ? 'en-GB' : 'nl-BE', opts || { dateStyle: 'short', timeStyle: 'short' });
    },
    switcher() {
      return `<span class="i18n-sw"><button data-lang="nl" onclick="I18N.set('nl')">NL</button><button data-lang="en" onclick="I18N.set('en')">EN</button></span>`;
    },
  };
  /* Automatische vertaling voor pagina's zonder eigen I18N.add-teksten:
     <script src="/i18n.js" data-auto></script> laadt /i18n-en.js (Nederlands -> Engels per zin) en
     vertaalt tekst, placeholders, titels en alert/confirm/prompt, ook wat later door de pagina wordt
     ingevoegd. Getallen tellen niet mee bij het opzoeken (sleutel '12 bestanden' = '# bestanden'). */
  const me = document.currentScript;
  const AUTO = !!(me && me.hasAttribute('data-auto'));
  // data-phrases: alleen het woordenboek laden (voor I18N.err), zonder de pagina zelf te vertalen
  // webcheck ronde 2: het woordenboek laadt op elke pagina, zodat serverfouten overal vertaald kunnen worden
  const PHRASES = true;
  const PH = {}, PHL = {}, frags = [], cache = new Map(), orig = new WeakMap(), oattr = new WeakMap();
  let fragRe = null;
  const NUM = /\d+(?:[.,]\d+)?/g;
  const SKIP = new Set(['SCRIPT', 'STYLE', 'TEXTAREA', 'CODE', 'PRE', 'CANVAS', 'SVG']);
  const ATTRS = ['placeholder', 'title', 'aria-label'];
  I.phrases = function (d) {
    for (const [k, v] of Object.entries(d)) {
      PH[k] = v; PHL[k.toLowerCase()] = v;
      if (/\s/.test(k.trim())) frags.push(k);
    }
    frags.sort((a, b) => b.length - a.length);
    const esc = frags.map(f => f.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
    fragRe = esc.length ? new RegExp('(?<![\\wÀ-ÿ])(' + esc.join('|') + ')(?![\\wÀ-ÿ])', 'g') : null;
    cache.clear();
  };
  function look(core) {
    if (core in PH) return PH[core];
    const l = core.toLowerCase();
    if (l in PHL) {
      const v = PHL[l], up = core[0] !== core[0].toLowerCase();
      return (up ? v[0].toUpperCase() : v[0].toLowerCase()) + v.slice(1);
    }
    return null;
  }
  // Vertaal één tekst (één tekstknoop of één regel), of geef null als er niets te vertalen viel.
  I.tr = function (text) {
    if (text == null) return null;
    text = String(text);
    if (cache.has(text)) return cache.get(text);
    let out = null;
    const m = text.match(/^([^A-Za-zÀ-ÿ0-9]*)([\s\S]*?)([\s:.…!?,;·—–\-)\]]*)$/);
    if (m && /[A-Za-zÀ-ÿ]{2}/.test(m[2])) {
      const nums = [];
      const core = m[2].replace(/\s+/g, ' ').replace(NUM, x => { nums.push(x); return '#'; });
      let t = look(core);
      // sleutels mogen hun slot-')' wel of niet hebben: 'Uitlaat (Exh' en 'Map (optioneel)'
      const cl = m[3].match(/^[\s.…]*[)\]]+/);
      if (t == null && cl) { t = look(core + cl[0].trim()); if (t != null) m[3] = m[3].slice(cl[0].length); }
      if (t == null && fragRe) {
        let hit = false;
        const fc = core + (cl ? cl[0].trim() : '');
        t = fc.replace(fragRe, f => { hit = true; return PH[f]; });
        if (!hit) t = null; else if (cl) m[3] = m[3].slice(cl[0].length);
      }
      if (t != null) { let i = 0; out = m[1] + t.replace(/#/g, () => (i < nums.length ? nums[i++] : '#')) + m[3]; }
    }
    if (text.includes('\n') && out == null) {
      const parts = text.split('\n').map(x => I.tr(x) ?? x);
      const j = parts.join('\n');
      out = j !== text ? j : null;
    }
    cache.set(text, out);
    return out;
  };
  function skipEl(el) {
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
      if (SKIP.has(e.tagName.toUpperCase()) || e.isContentEditable || e.hasAttribute('data-no-i18n')) return true;
    }
    return false;
  }
  /* Pagina's met eigen woordenlijsten (I18N.add, zonder data-auto) tonen ook tekst van de server (logs, status,
     uitleg) die Nederlands is. Die vertalen we nu ook, maar alleen als de tekst er Nederlands uitziet en niet
     al een Engelse tekst van de pagina zelf is (anders zou bv. een Engels 'Map' een Nederlandse sleutel raken). */
  const NLW = /(^|[^A-Za-zÀ-ÿ])(de|het|een|niet|geen|voor|naar|wordt|worden|zijn|bij|uit|nog|ook|eerst|alleen|bestand|bestanden|weggehaald|teruggezet|gevonden|ongeldige?|onbekende?|mislukt|bezig|kies|staat|heeft|tegels?|eigen|regels?|geschreven|verwijderd|toegevoegd|opnames?|knipsels?|zoeken|terugzetten|kopie|kopieën|onderdelen|uitlaat|seizoen|seizoenen|lege?|wissen|laden|niets|moet|deze|dit|dat|wat|welke|hier|daar|zonder|tussen|tegen|sluit|klik|zet|vink|gebruik|geldig|geldige|te|kan|wel|maar|als|wagen|auto's|van|game-pc|back-up)(?=$|[^A-Za-zÀ-ÿ])/i;
  const EN_WORDS = new Set(['analyse', 'auto', 'curve', 'gas', 'map', 'moment', 'past', 'in-game', 'rem', 'vast', 'idle']);
  let enVals = null;
  function pageEnglish(v) {
    if (!enVals) {
      enVals = new Set();
      for (const e of Object.values(I.dict)) if (e && typeof e.en === 'string') enVals.add(e.en.trim().toLowerCase());
    }
    return enVals.has(v.trim().toLowerCase());
  }
  I.trSafe = function (v) {
    if (v == null) return null;
    v = String(v);
    if (pageEnglish(v)) return null;
    if (!NLW.test(v)) {
      const m = v.match(/^[^A-Za-zÀ-ÿ0-9]*([A-Za-zÀ-ÿ'-]+)[\s:.…!?,;·—–\-)\]]*$/);   // één woord: alleen exacte sleutel
      // Nederlandse sleutels die ook een gewoon Engels woord zijn (bv. 'Map' = folder) laten we hier met rust
      if (!m || !(m[1].toLowerCase() in PHL) || EN_WORDS.has(m[1].toLowerCase())) return null;
    }
    return I.tr(v);
  };
  const add0 = I.add;
  I.add = function (d) { enVals = null; return add0.call(this, d); };
  function doText(n) {
    const rec = orig.get(n);
    if (rec && n.nodeValue === rec.tr) return;          // al vertaald door ons
    const v = n.nodeValue;
    if (!v || !v.trim() || skipEl(n.parentElement)) return;
    const t = AUTO ? I.tr(v) : I.trSafe(v);
    if (t != null && t !== v) { orig.set(n, { o: v, tr: t }); n.nodeValue = t; }
  }
  function doAttrs(el) {
    if (skipEl(el)) return;
    let rec = oattr.get(el);
    const names = ATTRS.slice();
    if (el.tagName === 'INPUT' && /^(button|submit|reset)$/i.test(el.type)) names.push('value');
    for (const a of names) {
      const v = el.getAttribute(a);
      if (!v || (rec && rec[a] && rec[a].tr === v)) continue;
      const t = AUTO ? I.tr(v) : I.trSafe(v);
      if (t != null && t !== v) { rec = rec || {}; rec[a] = { o: v, tr: t }; oattr.set(el, rec); el.setAttribute(a, t); }
    }
  }
  function walk(root) {
    if (!root) return;
    if (root.nodeType === 3) return doText(root);
    if (root.nodeType !== 1 && root.nodeType !== 9 && root.nodeType !== 11) return;
    if (root.nodeType === 1) doAttrs(root);
    const tw = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
    for (let n = tw.nextNode(); n; n = tw.nextNode()) n.nodeType === 3 ? doText(n) : doAttrs(n);
  }
  function restore(root) {
    const tw = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
    for (let n = tw.nextNode(); n; n = tw.nextNode()) {
      if (n.nodeType === 3) { const r = orig.get(n); if (r && n.nodeValue === r.tr) n.nodeValue = r.o; orig.delete(n); }
      else { const r = oattr.get(n); if (r) { for (const [a, x] of Object.entries(r)) if (n.getAttribute(a) === x.tr) n.setAttribute(a, x.o); oattr.delete(n); } }
    }
  }
  let obs = null, ntitle = null;
  function autoApply() {
    if (!document.body) return;
    if (I.lang === 'en') {
      if (ntitle == null) ntitle = document.title;
      document.title = (AUTO ? I.tr(ntitle) : I.trSafe(ntitle)) || ntitle;
      walk(document.body);
      if (!obs) {
        obs = new MutationObserver(ms => {
          for (const m of ms) {
            if (m.type === 'characterData') doText(m.target);
            else if (m.type === 'attributes') doAttrs(m.target);
            else m.addedNodes.forEach(walk);
          }
        });
        obs.observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTRS.concat('value') });
      }
    } else {
      if (obs) { obs.disconnect(); obs = null; }
      if (ntitle != null) document.title = ntitle;
      restore(document.body);
    }
  }
  // Foutmelding van de server (die is Nederlands) in de gekozen taal.
  I.err = msg => (I.lang === 'en' && msg != null ? (I.tr(String(msg)) ?? String(msg)) : msg);
  let phrasesLoaded;
  const phrasesReady = new Promise(r => { phrasesLoaded = r; });
  // Serverfouten ({"detail": "..."} bij een HTTP-fout) in het Engels, voor elke pagina (ook zonder I18N.err)
  const ofetch = window.fetch.bind(window);
  window.fetch = async (...args) => {
    const r = await ofetch(...args);
    if (r.ok || I.lang !== 'en' || !(r.headers.get('content-type') || '').includes('json')) return r;
    try {
      await Promise.race([phrasesReady, new Promise(ok => setTimeout(ok, 3000))]);
      const j = await r.clone().json();
      if (!j || typeof j !== 'object') return r;
      let changed = false;
      for (const k of ['detail', 'error', 'message']) {
        if (typeof j[k] !== 'string') continue;
        const en = (typeof j[k + '_en'] === 'string' && j[k + '_en']) || I.tr(j[k]);
        if (en && en !== j[k]) { j[k] = en; changed = true; }
      }
      if (!changed) return r;
      const h = new Headers(r.headers); h.delete('content-length');
      return new Response(JSON.stringify(j), { status: r.status, statusText: r.statusText, headers: h });
    } catch (e) { return r; }
  };
  if (PHRASES) {
    const sc = document.createElement('script');
    sc.src = '/i18n-en.js';
    sc.onerror = () => phrasesLoaded();
    sc.onload = () => {
      phrasesLoaded();
      if (document.readyState !== 'loading') autoApply();
      // pagina's met eigen teksten tekenen opnieuw, zodat al getoonde serverfouten ook vertaald worden
      if (!AUTO && I.lang === 'en') I.cbs.forEach(f => { try { f(I.lang); } catch (e) { console.error(e); } });
    };
    document.head.appendChild(sc);
  }
  // alle pagina's: data-auto vertaalt alles, de andere pagina's alleen tekst die er Nederlands uitziet (I18N.trSafe)
  for (const f of ['alert', 'confirm', 'prompt']) {
    const o = window[f].bind(window);
    window[f] = (msg, ...rest) => o(I.lang === 'en' && msg != null ? ((AUTO ? I.tr(String(msg)) : I.trSafe(String(msg))) ?? msg) : msg, ...rest);
  }
  I.onchange(autoApply);
  document.addEventListener('DOMContentLoaded', () => {
    if (AUTO) placeSwitcher();
    autoApply();
  });
  window.I18N = I;
  const st = document.createElement('style');
  st.textContent = '.i18n-sw{display:inline-flex;gap:2px}.i18n-sw button{padding:3px 8px;font-size:12px}.i18n-float{position:absolute;top:8px;right:10px;z-index:9999;background:rgba(20,20,24,.85);border-radius:6px;padding:3px;display:flex;flex-direction:row-reverse;align-items:center;gap:6px}.i18n-ver{font-size:10px;opacity:.55;padding:0 3px;white-space:nowrap}.i18n-sw button.on{background:var(--ac,#ff7a3c);color:#1a1010;border-color:var(--ac,#ff7a3c);font-weight:700}'
    // smal scherm (telefoon): brede tabellen scrollen binnen zichzelf, de pagina zelf niet (webronde 3 punt 10)
    + '@media (max-width:760px){.i18n-float{position:static;display:flex;justify-content:flex-end;background:none}table{display:block;max-width:100%;overflow-x:auto}input,select,textarea,figure,img,canvas,video,iframe{max-width:100%}pre,code{white-space:pre-wrap;overflow-wrap:anywhere}figure{margin-left:0;margin-right:0}details,summary{overflow-wrap:anywhere}.row,.top,.toolbar{flex-wrap:wrap}}';
  document.head.appendChild(st);
  // webcheck 8: de NL/EN-knop staat op elke pagina op dezelfde plek (rechtsboven in de hoek van de pagina)
  function placeSwitcher() {
    if (document.querySelector('.i18n-float')) return;
    const own = document.getElementById('langsw') || document.querySelector('.i18n-sw');
    const d = document.createElement('div');
    d.className = 'i18n-float';
    if (own) d.appendChild(own); else d.innerHTML = I.switcher();
    // webcheck 9: versie/commit naast de taalknop
    const v = document.createElement('small');
    v.className = 'i18n-ver'; v.setAttribute('data-no-i18n', '');
    d.appendChild(v);
    const showVer = () => {
      const ver = I._ver;
      v.textContent = ver === undefined ? '' : ver ? 'v ' + ver : (I.lang === 'en' ? 'version unknown' : 'versie onbekend');
      v.title = I.lang === 'en' ? 'ModLab version (commit)' : 'ModLab-versie (commit)';
    };
    fetch('/api/version').then(r => r.json()).then(j => { I._ver = j.version || null; showVer(); }).catch(() => {});
    I.onchange(showVer);
    document.body.insertBefore(d, document.body.firstChild);
    I.apply();
  }
  I.placeSwitcher = placeSwitcher;
  // Experimental-label (14-12): plugins die nog niet stabiel zijn. Eén lijst voor de kaarten én de pagina zelf.
  I.EXPERIMENTAL = ['/fh6-autoaudio.html', '/fh6-audiosim.html', '/fh6-addon.html', '/fh6-parts.html', '/fh6-radio.html',
    '/fh6-lights.html', '/fh6-weergod.html', '/fh6-fxsounds.html', '/fh6-fxvalues.html', '/fh6-branding.html',
    '/fh6-tirefx.html', '/fh6-quickstart.html', '/fh6-hud.html', '/fh6-map.html', '/fh6-lucht.html',
    '/fh6-telemetry.html', '/ai.html'];
  function markExperimental() {
    const lbl = () => I.lang === 'en' ? 'Experimental' : 'Experimenteel';
    const tip = () => I.lang === 'en'
      ? 'Early stage: this plugin is still experimental. Make a backup of your mods and saves first (FH6 Backup all).'
      : 'Vroeg stadium: deze plugin is nog experimenteel. Maak eerst een back-up van je mods en saves (FH6 Back-up alles).';
    const st2 = document.createElement('style');
    st2.textContent = '.exp-badge{font-size:.68rem;background:#7c4dff;color:#fff;border-radius:9px;padding:1px 7px;margin-left:6px;vertical-align:middle;font-weight:700}.exp-banner{background:rgba(124,77,255,.15);border:1px solid #7c4dff;border-radius:6px;padding:.5rem .8rem;margin:.4rem 0 1rem;font-size:.9rem}';
    document.head.appendChild(st2);
    const paint = () => {
      document.querySelectorAll('.exp-badge').forEach(e => { e.textContent = lbl(); e.title = tip(); });
      const b = document.querySelector('.exp-banner');
      if (b) b.innerHTML = '🧪 <b>' + lbl() + '</b> — ' + tip().replace(/^[^:]*: /, '');
    };
    document.querySelectorAll('a[href]').forEach(a => {
      const h = a.getAttribute('href');
      if (I.EXPERIMENTAL.includes(h) && a.querySelector('h3') && !a.querySelector('.exp-badge')) {
        const sp = document.createElement('span'); sp.className = 'exp-badge'; sp.setAttribute('data-no-i18n', '');
        a.querySelector('h3').appendChild(sp);
      }
    });
    if (I.EXPERIMENTAL.includes(location.pathname) && !document.querySelector('.exp-banner')) {
      const d = document.createElement('div'); d.className = 'exp-banner'; d.setAttribute('data-no-i18n', '');
      const h = document.querySelector('h1');
      const anchor = h ? (h.closest('.top') || h) : null;
      if (anchor && anchor.parentNode) anchor.parentNode.insertBefore(d, anchor.nextSibling);
      else document.body.insertBefore(d, document.body.firstChild);
    }
    paint();
    I.onchange(paint);
  }
  I.markExperimental = markExperimental;
  document.addEventListener('DOMContentLoaded', () => { placeSwitcher(); I.apply(); markExperimental(); });
})();
