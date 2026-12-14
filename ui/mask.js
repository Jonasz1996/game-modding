/* ModLab screenshotmodus (webcheck 7): toont voorbeeldwaarden in plaats van interne IP's, SMB-paden, hostnamen,
   gebruikersnamen in paden en e-mailadressen. Alleen op het scherm: er wordt niets opgeslagen of gewijzigd, en
   zolang de modus aan staat stuurt de pagina geen schrijfacties (POST/PUT/PATCH/DELETE) naar de server, zodat een
   gemaskeerde waarde nooit per ongeluk als echte instelling bewaard wordt.
   Aan: ?mask=1 in de adresbalk, uit: ?mask=0 (bewaard in localStorage 'modlab-mask'). Geladen door i18n.js. */
(function () {
  'use strict';
  const ipMap = new Map();
  const host = (location.hostname || '').toLowerCase();
  const KEEP_IP = /^(127\.|0\.0\.0\.0$|192\.0\.2\.|255\.)/;
  const RULES = [
    // IPv4 -> 192.0.2.x (documentatiebereik), per adres steeds hetzelfde voorbeeld
    [/\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b/g, (m) => {
      if (KEEP_IP.test(m) || m.split('.').some(p => +p > 255)) return m;
      if (!ipMap.has(m)) ipMap.set(m, '192.0.2.' + (10 + ipMap.size));
      return ipMap.get(m);
    }],
    [/\(\.\d{1,3}\)/g, '(.10)'],   // verkorte adressen zoals 'de AI-box (.151)'
    [/smb:\/\/[^\/\s"'<>]+/gi, 'smb://game-pc'],
    [/(server=)[^,\/\s]+/gi, '$1game-pc'],
    [/(user=)[^,\/\s]+/gi, '$1demo'],
    [/\\\\[A-Za-z0-9._-]+\\/g, '\\\\GAME-PC\\'],
    [/(\b[A-Za-z]:[\\\/]Users[\\\/])[^\\\/\s"'<>]+/gi, '$1demo'],
    [/(\/home\/)[^\/\s"'<>]+/g, '$1demo'],
    [/\b[\w.+-]+@[\w-]+(\.[\w-]+)+\b/g, 'demo@example.com'],
    [/\b[a-z0-9-]+(\.[a-z0-9-]+)*\.(lan|local|home|internal|intra)\b/gi, 'server.example.lan'],
  ];
  if (host && !/^(localhost|\d+\.\d+\.\d+\.\d+)$/.test(host)) {
    // de eigen domeinnaam van deze ModLab (en andere hosts in hetzelfde domein)
    const dom = host.split('.').slice(-2).join('.').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    RULES.push([new RegExp('\\b([a-z0-9-]+\\.)*' + dom + '\\b', 'gi'), 'modlab.example.com']);
  }
  function mask(s) {
    if (!s || !/[\d@\\\/.]/.test(s)) return s;
    let o = s;
    for (const [re, to] of RULES) o = o.replace(re, to);
    return o;
  }
  window.ModLabMask = mask;
  const ATTRS = ['title', 'placeholder', 'href', 'aria-label', 'data-tip'];
  const SKIP = new Set(['SCRIPT', 'STYLE']);
  function walk(root) {
    if (!root) return;
    if (root.nodeType === 3) {
      const v = mask(root.nodeValue);
      if (v !== root.nodeValue) root.nodeValue = v;
      return;
    }
    if (root.nodeType !== 1 && root.nodeType !== 9 && root.nodeType !== 11) return;
    if (root.nodeType === 1) {
      if (SKIP.has(root.tagName)) return;
      for (const a of ATTRS) {
        const v = root.getAttribute(a);
        if (v) { const m = mask(v); if (m !== v) root.setAttribute(a, m); }
      }
    }
    const tw = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
    for (let n = tw.nextNode(); n; n = tw.nextNode()) {
      if (n.nodeType === 3) {
        if (n.parentElement && SKIP.has(n.parentElement.tagName)) continue;
        const v = mask(n.nodeValue);
        if (v !== n.nodeValue) n.nodeValue = v;
      } else {
        for (const a of ATTRS) {
          const v = n.getAttribute(a);
          if (v) { const m = mask(v); if (m !== v) n.setAttribute(a, m); }
        }
      }
    }
  }
  function fields() {
    document.querySelectorAll('input:not([type=password]):not([type=file]):not([type=checkbox]):not([type=radio]),textarea,select option').forEach(el => {
      if (el.tagName === 'OPTION') { const t = mask(el.text); if (t !== el.text) el.text = t; return; }
      const v = mask(el.value);
      if (v !== el.value) el.value = v;
    });
  }
  document.title = mask(document.title);
  // schrijfacties tegenhouden: een gemaskeerd veld mag nooit als echte instelling bewaard worden
  const ofetch = window.fetch.bind(window);
  const MSG = 'Screenshotmodus: opslaan, installeren en andere schrijfacties staan uit (zet uit met ?mask=0)';
  window.fetch = (input, init) => {
    const m = String((init && init.method) || (input && input.method) || 'GET').toUpperCase();
    if (m !== 'GET' && m !== 'HEAD') return Promise.reject(new Error(MSG));
    return ofetch(input, init);
  };
  const oopen = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, ...rest) {
    if (!/^(GET|HEAD)$/i.test(String(method))) throw new Error(MSG);
    return oopen.call(this, method, ...rest);
  };
  function start() {
    walk(document.body);
    fields();
    new MutationObserver(ms => {
      for (const m of ms) {
        if (m.type === 'characterData') walk(m.target);
        else if (m.type === 'attributes') walk(m.target);
        else m.addedNodes.forEach(walk);
      }
    }).observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTRS });
    setInterval(fields, 400);
    const b = document.createElement('div');
    b.className = 'modlab-mask-badge';
    b.innerHTML = '<a href="?mask=0" title="">🕶 <span>Screenshotmodus</span></a>';
    b.style.cssText = 'position:fixed;left:8px;bottom:8px;z-index:9999;font-size:11px;opacity:.6;background:rgba(20,20,24,.85);padding:2px 6px;border-radius:5px';
    document.body.appendChild(b);
    b.title = MSG;
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
