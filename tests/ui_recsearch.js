// UI-test 'Opname zoeken' (stap 03). Draai via: python tests/test_ui_recsearch.py
// Verwacht MODLAB_URL (draaiende ModLab met lege testdata) en WAV (synthetische motoropname).
const { chromium } = require('playwright');
const fs = require('fs');
const BASE = process.env.MODLAB_URL, WAV = process.env.WAV;
const fails = [];
const check = (name, ok, extra = '') => { console.log((ok ? 'OK   ' : 'FOUT ') + name + (!ok && extra ? '  (' + extra + ')' : '')); if (!ok) fails.push(name); };
const sleep = ms => new Promise(r => setTimeout(r, ms));
const FAKE = { query: 'x', count: 3, results: [
  { id: 'aaaaaaaaaaa', title: 'BMW M3 G80 review vs Mercedes C63', channel: 'Some Reviewer', dur: 1100, url: 'https://www.youtube.com/watch?v=aaaaaaaaaaa' },
  { id: 'O89GPMfQzRw', title: 'BMW M3 G80 Competition - SOUND ACCELERATION & TOP SPEED', channel: 'AutoTopNL', dur: 216, url: 'https://www.youtube.com/watch?v=O89GPMfQzRw' },
  { id: 'bbbbbbbbbbb', title: 'Forza Horizon 6 BMW M3 G80 sound', channel: 'Gamer', dur: 300, url: 'https://www.youtube.com/watch?v=bbbbbbbbbbb' }] };

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ locale: 'nl-BE' });
  await ctx.addInitScript(() => { if (!sessionStorage.getItem('rs')) { sessionStorage.setItem('rs', '1'); localStorage.setItem('modlab-lang', 'nl'); } });
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(String(e)));
  const searches = [];
  await page.route('**/api/youtube/search**', r => { searches.push(new URL(r.request().url()).searchParams.get('q')); r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(FAKE) }); });
  await page.goto(BASE + '/fh6-audio.html');
  await page.waitForFunction(() => typeof RS !== 'undefined' && RS.terms && document.querySelectorAll('#ytTerms button').length, null, { timeout: 20000 });
  check('zoektermen: 9 knoppen (Acc 4, Idle 2, Dec 3)', await page.locator('#ytTerms button').count() === 9);
  check('fly-by heeft een Doppler-waarschuwing', /Doppler/.test(await page.getAttribute('#ytTerms button[data-term-role="Dec"][data-term-i="2"]', 'title') || ''));
  check('aanbevolen zonder auto: uitleg', /Kies of importeer eerst een auto/.test(await page.textContent('#recoCard')));

  // auto kiezen (zoals na de import in stap 02): kaart en model volgen vanzelf
  await page.evaluate(() => { document.getElementById('vehicle').value = 'BMW_M3_21'; });
  await page.waitForFunction(() => document.querySelectorAll('#recoCard .result').length >= 3, null, { timeout: 8000 }).catch(() => {});
  check('aanbevolen: 3 video\'s voor de M3', await page.locator('#recoCard .result').count() === 3);
  check('model ingevuld uit de startlijst', await page.inputValue('#ytModel') === 'BMW M3 G80', await page.inputValue('#ytModel'));
  const card = await page.textContent('#recoCard');
  check('aanbevolen: rollen met oordeel en stuk', /Acc goed 63\.8–66\.7 s/.test(card) && /Dec goed 363\.5–366\.5 s/.test(card), card.slice(0, 400));
  check('aanbevolen: aftermarket-waarschuwing bij de Speedhaus-video', /aftermarket uitlaat/.test(card));
  check('aanbevolen: voorkeurskanalen zichtbaar', /Acc AutoTopNL, Automann-TV/.test(card));

  // zoekterm-knop: model + term + stock, resultaten op voor-score
  await page.click('#ytTerms button[data-term-role="Acc"][data-term-i="0"]');
  await page.waitForFunction(() => document.querySelectorAll('#ytResults .result').length === 3, null, { timeout: 8000 }).catch(() => {});
  check('zoekterm: "BMW M3 G80 acceleration onboard stock"', searches[0] === 'BMW M3 G80 acceleration onboard stock', searches[0]);
  const titles = await page.$$eval('#ytResults .result b', bs => bs.map(b => b.textContent));
  const pre = await page.$$eval('#ytResults .chip.score', cs => cs.map(c => +c.textContent.replace(/\D+/g, '')));
  check('resultaten: bekende AutoTopNL-video eerst, review en game onder 40', /SOUND ACCELERATION/.test(titles[0]) && pre[0] >= 80 && pre[1] < 40 && pre[2] < 40, titles.join(' | ') + ' ' + pre);
  const first = await page.textContent('#ytResults .result');
  check('resultaten: voor-score en badges', /voor-score \d+/.test(first) && /voorkeurskanaal/.test(first) && /eerder beoordeeld/.test(first), first);
  check('resultaten: review krijgt "veel praten?"', /veel praten\?/.test(await page.textContent('#ytResults')));
  await page.check('#ytAfter');
  await page.click('#ytTerms button[data-term-role="Dec"][data-term-i="0"]');
  await sleep(500);
  check('ook aftermarket: zonder "stock"', searches[1] === 'BMW M3 G80 revs', searches[1]);
  await page.uncheck('#ytAfter');

  // voorkeurskanalen aanpassen
  await page.click('#recoPrefsBtn');
  await page.fill('#recoPrefs input[data-pref-role="Acc"]', 'AutoTopNL, Mijn Kanaal');
  await page.click('#recoPrefsSave');
  await page.waitForFunction(() => /Mijn Kanaal/.test(document.getElementById('recoCard').textContent), null, { timeout: 5000 }).catch(() => {});
  check('voorkeurskanalen bewaard', /Acc AutoTopNL, Mijn Kanaal/.test(await page.textContent('#recoCard')));

  // opname laden (alsof het de AutoTopNL-video is): curve, daarna vanzelf de score
  const up = await page.request.post(BASE + '/api/uploads', { multipart: { file: { name: 'motor.wav', mimeType: 'audio/wav', buffer: fs.readFileSync(WAV) } } });
  const path = (await up.json()).path;
  await page.evaluate(p => loadSource(p, 'Testmotor (YouTube)', { kind: 'youtube', url: 'https://www.youtube.com/watch?v=O89GPMfQzRw', title: 'x', channel: 'AutoTopNL' }), path);
  await page.evaluate(() => { const c = recordings[0].root.querySelector('#analysisCyl'); c.value = 8; c.dataset.touched = '1'; });
  await page.evaluate(() => calculateRpm());
  await page.waitForFunction(() => recordings[0] && recordings[0].score && recordings[0].score.roles, null, { timeout: 90000 }).catch(() => {});
  const sc = await page.evaluate(() => recordings[0].score);
  check('score na download berekend', !!(sc && sc.roles), JSON.stringify(sc).slice(0, 200));
  const list = await page.textContent('#sourceList');
  check('bronlijst: "Score: Acc N · Dec N · Idle N"', /Score: Acc \d+ · Dec \d+ · Idle \d+/.test(list), list.slice(0, 300));
  check('bronlijst: voorstel per rol met Toepassen', /Voorstel per rol \(score\)/.test(list) && await page.locator('button[data-rs-apply="all"]').count() === 1);
  await page.click('button[data-rs-apply="all"]');
  const f = await page.evaluate(() => { const g = id => recordings[0].root.querySelector('#' + id); return { as: +g('accStart').value, ae: +g('accEnd').value, is: +g('idleStart').value, ia: g('includeAcc').checked, id: g('includeDec').checked, ii: g('includeIdle').checked, rs: +g('accRpmStart').value }; });
  check('toepassen: Acc-stuk en vinkjes uit de score', Math.abs(f.as - sc.roles.Acc.start) < 0.01 && Math.abs(f.ae - sc.roles.Acc.end) < 0.01
        && f.ia && f.id && f.ii && f.rs === sc.roles.Acc.rpm_start, JSON.stringify(f));
  check('kaart: video staat als geladen, met "Bekende stukken invullen"', /geladen/.test(await page.textContent('#recoCard'))
        && await page.locator('button[data-reco-apply="O89GPMfQzRw"]').count() === 1);
  await page.click('button[data-reco-apply="O89GPMfQzRw"]');
  const k = await page.evaluate(() => ({ s: recordings[0].root.querySelector('#accStart').value, e: recordings[0].root.querySelector('#accEnd').value, r: recordings[0].root.querySelector('#accRpmEnd').value }));
  check('bekende stukken: Acc 63,80-66,68 s, 2486->6847', k.s === '63.80' && k.e === '66.68' && k.r === '6847', JSON.stringify(k));
  check('geen JS-fouten (NL)', errors.length === 0, errors.join(' | '));

  // Engels
  const ctx2 = await browser.newContext({ locale: 'en-GB' });
  await ctx2.addInitScript(() => { localStorage.setItem('modlab-lang', 'en'); });
  const p2 = await ctx2.newPage();
  const err2 = [];
  p2.on('pageerror', e => err2.push(String(e)));
  await p2.goto(BASE + '/fh6-audio.html');
  await p2.waitForFunction(() => typeof RS !== 'undefined' && RS.terms && document.getElementById('recoCard').textContent.length > 10, null, { timeout: 20000 }).catch(() => {});
  const txt = await p2.textContent('#source');
  check('EN: kaart, model, aftermarket en zoektermen vertaald', /Recommended for this car/.test(txt) && /Model \(for the search terms\)/.test(txt)
        && /also aftermarket/.test(txt) && /Search terms per role/.test(txt) && /with 'stock' appended/.test(txt), txt.slice(0, 600));
  check('EN: geen Nederlandse kaarttekst', !/Aanbevolen voor deze auto|Voorkeurskanalen|Kies of importeer/.test(txt));
  check('geen JS-fouten (EN)', err2.length === 0, err2.join(' | '));
  await browser.close();
  console.log(fails.length ? fails.length + ' FOUT(EN)' : 'ALLES OK');
  process.exit(fails.length ? 1 : 0);
})().catch(e => { console.error(e); process.exit(1); });
