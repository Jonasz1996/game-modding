// UI-test webcheck vóór online. Draai via: python tests/test_ui_webcheck.py (verwacht MODLAB_URL met testdata).
const { chromium } = require('playwright');
const BASE = process.env.MODLAB_URL;
const fails = [];
const check = (name, ok, extra = '') => { console.log((ok ? 'OK   ' : 'FOUT ') + name + (!ok && extra ? '  (' + extra + ')' : '')); if (!ok) fails.push(name); };
const sleep = ms => new Promise(r => setTimeout(r, ms));

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1400, height: 900 }, locale: 'nl-BE' });
  await ctx.addInitScript(() => { if (!sessionStorage.getItem('wc')) { sessionStorage.setItem('wc', '1'); localStorage.setItem('modlab-lang', 'nl'); } });
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(page.url() + ': ' + e.message));

  // ---- punt 8 + 9: taalknop en versie op dezelfde plek
  const pos = {};
  for (const p of ['index.html', 'fh6.html', 'fh6-mods.html', 'fh6-backup.html', 'engine-workbench.html', 'ai.html', 'fh6-handling.html', 'fh6-autoaudio.html', 'review.html']) {
    await page.goto(BASE + '/' + p); await sleep(700);
    pos[p] = await page.evaluate(() => {
      const s = document.querySelectorAll('.i18n-sw'), b = s[0] && s[0].getBoundingClientRect(), v = document.querySelector('.i18n-ver');
      return { n: s.length, x: b && Math.round(b.right), y: b && Math.round(b.top), ver: v && v.textContent };
    });
  }
  const vals = Object.values(pos);
  check('8: precies één taalknop per pagina', vals.every(v => v.n === 1), JSON.stringify(pos));
  check('8: taalknop overal op dezelfde plek', new Set(vals.map(v => v.x + ',' + v.y)).size === 1, JSON.stringify(pos));
  check('9: versie naast de taalknop', vals.every(v => v.ver === 'v abc1234-test'), JSON.stringify(pos));
  await page.click('.i18n-sw button[data-lang="en"]'); await sleep(300);
  check('8: taalknop werkt nog na verplaatsen', await page.evaluate(() => I18N.lang === 'en'));
  await page.click('.i18n-sw button[data-lang="nl"]'); await sleep(300);

  // ---- punt 5: oude mislukte jobs verborgen
  await page.goto(BASE + '/index.html'); await sleep(800);
  let ids = await page.$$eval('#jobs tr td:first-child', t => t.map(x => x.textContent));
  check('5: oude mislukte job standaard verborgen, recente zichtbaar', !ids.includes('old00001') && ids.includes('new00001'), ids.join(','));
  check('5: vinkje toont het aantal', /1 mislukte job/.test(await page.textContent('#oldWrap')));
  await page.check('#showOld'); await sleep(500);
  ids = await page.$$eval('#jobs tr td:first-child', t => t.map(x => x.textContent));
  check('5: met vinkje weer zichtbaar', ids.includes('old00001'), ids.join(','));
  await page.uncheck('#showOld');

  // ---- punt 6: uitleg bij de back-upknop
  await page.goto(BASE + '/fh6-backup.html'); await sleep(800);
  const why = await page.textContent('#startWhy'), tit = await page.getAttribute('#startBtn', 'title');
  check('6: uitleg naast de gedimde knop', await page.isDisabled('#startBtn') && /Grootte berekenen/.test(why) && /Grootte berekenen/.test(tit || ''), why + ' / ' + tit);
  await page.click('.i18n-sw button[data-lang="en"]'); await sleep(500);
  check('6: uitleg ook in het Engels', /Calculate size/.test(await page.textContent('#startWhy')), await page.textContent('#startWhy'));
  await page.click('.i18n-sw button[data-lang="nl"]'); await sleep(300);

  // ---- punt 2: gezondheidscheck -> herstel aanbieden op Handling
  await page.goto(BASE + '/fh6-mods.html'); await sleep(800);
  await page.click('#bscan');
  await page.waitForSelector('#hres table', { timeout: 15000 }).catch(() => {});
  const link = await page.$('#hres a[href="/fh6-handling.html?tab=surf"]');
  check('2: kapotte NatalSurfaceTypes.xml met knop naar herstel', !!link, (await page.textContent('#hres')).slice(0, 300) + ' / ' + (await page.textContent('#scanmsg')));
  if (link) {
    await link.click(); await page.waitForLoadState(); await sleep(1000);
    check('2: Handling opent op het tabblad Ondergrond', await page.evaluate(() => !document.getElementById('tab-surf').classList.contains('hidden')));
  }

  // ---- punt 7: screenshotmodus
  await page.goto(BASE + '/ai.html'); await sleep(1000);
  const ipBefore = await page.evaluate(() => [...document.querySelectorAll('input')].some(i => /192\.168\./.test(i.value)));
  await page.goto(BASE + '/ai.html?mask=1'); await sleep(1500);
  const st = await page.evaluate(async () => {
    const vals = [...document.querySelectorAll('input')].map(i => i.value + ' ' + i.placeholder).join(' ') + document.body.innerText;
    let w; try { await fetch('/api/jobs', { method: 'POST', body: '{}' }); w = 'verstuurd'; } catch (e) { w = e.message; }
    return { leak: /192\.168\./.test(vals), doc: /192\.0\.2\./.test(vals), w };
  });
  check('7: interne IP\'s gemaskeerd', !st.leak && (st.doc || !ipBefore), JSON.stringify(st));
  check('7: schrijfacties tegengehouden', /Screenshotmodus/.test(st.w), st.w);
  await page.goto(BASE + '/index.html'); await sleep(500);
  check('7: blijft aan op de volgende pagina', await page.evaluate(() => !!window.ModLabMask));
  await page.goto(BASE + '/index.html?mask=0'); await sleep(500);
  check('7: ?mask=0 zet uit', await page.evaluate(() => !window.ModLabMask && !localStorage.getItem('modlab-mask')));

  // ---- ronde 2: geen pagina breekt door de CSP; serverfouten in het Engels
  const fs = require('fs'), path = require('path');
  const all = fs.readdirSync(path.join(__dirname, '..', 'ui')).filter(f => f.endsWith('.html'));
  await ctx.addInitScript(() => { window.__csp = []; document.addEventListener('securitypolicyviolation', e => window.__csp.push(e.violatedDirective + ' ' + e.blockedURI)); });
  const viol = [];
  for (const pg of all) {
    const p2 = await ctx.newPage(); p2.on('pageerror', e => errors.push(pg + ': ' + e.message));
    await p2.goto(BASE + '/' + pg); await sleep(900);
    const v = await p2.evaluate(() => window.__csp || []); if (v.length) viol.push(pg + ': ' + v.join(','));
    await p2.close();
  }
  check('r2: geen CSP-blokkades op ' + all.length + " pagina's", !viol.length, viol.join(' | '));
  await page.goto(BASE + '/fh6-tirefx.html'); await sleep(500);
  await page.evaluate(() => I18N.set('en')); await sleep(800);
  const d = await page.evaluate(async () => (await (await fetch('/api/handling/surfaces')).json()).detail);
  check('r2: serverfout in het Engels', /not found|required/.test(d) && !/niet gevonden|verplicht/.test(d), d);
  await page.evaluate(() => I18N.set('nl'));

  check('geen JS-fouten', !errors.length, errors.join(' | '));
  await browser.close();
  console.log(fails.length ? `\n${fails.length} FOUT(EN)` : '\nALLES OK');
  process.exit(fails.length ? 1 : 0);
})();
