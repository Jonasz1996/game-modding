// UI-test 'Opname zoeken' (stap 03). Draai via: python tests/test_ui_recsearch.py
// Verwacht MODLAB_URL (draaiende ModLab met lege testdata) en WAV (synthetische motoropname).
const { chromium } = require('playwright');
const fs = require('fs');
const BASE = process.env.MODLAB_URL, WAV = process.env.WAV, WAV_TURBO = process.env.WAV_TURBO, WAV_GENTLE = process.env.WAV_GENTLE, WAV_LONG = process.env.WAV_LONG;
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
  // R6-2: aparte nep-resultaten voor de tuning-test
  const FAKE_TUNE = { results: [
    { id: 'tuned000001', title: 'BMW M3 G80 750 HP Stage 2 acceleration onboard', channel: 'X', dur: 200, url: 'https://www.youtube.com/watch?v=tuned000001' },
    { id: 'stock000001', title: 'BMW M3 G80 acceleration onboard', channel: 'X', dur: 200, url: 'https://www.youtube.com/watch?v=stock000001' }] };
  await page.route('**/api/youtube/search**', r => { const q = new URL(r.request().url()).searchParams.get('q'); searches.push(q); r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(/tuningtest/.test(q) ? FAKE_TUNE : FAKE) }); });
  await page.goto(BASE + '/fh6-audio.html');
  await page.waitForFunction(() => typeof RS !== 'undefined' && RS.terms && document.querySelectorAll('#ytTerms button').length, null, { timeout: 20000 });
  check('zoektermen: 10 knoppen (Acc 5, Idle 2, Dec 3)', await page.locator('#ytTerms button').count() === 10);
  check('fly-by heeft een Doppler-waarschuwing', /Doppler/.test(await page.getAttribute('#ytTerms button[data-term-role="Dec"][data-term-i="2"]', 'title') || ''));
  check('aanbevolen zonder auto: uitleg', /Kies of importeer eerst een auto/.test(await page.textContent('#recoCard')));

  // auto kiezen (zoals na de import in stap 02): kaart en model volgen vanzelf
  await page.evaluate(() => { document.getElementById('vehicle').value = 'BMW_M3_21'; });
  await page.waitForFunction(() => document.querySelectorAll('#recoCard .result').length >= 3, null, { timeout: 8000 }).catch(() => {});
  check('aanbevolen: 3 video\'s voor de M3', await page.locator('#recoCard .result').count() === 3);
  check('model ingevuld uit de startlijst', await page.inputValue('#ytModel') === 'BMW M3 G80', await page.inputValue('#ytModel'));
  check('R6-1: fabriekswaarde 503 pk uit de startlijst, met herkomst', await page.inputValue('#ytHp') === '503'
        && /Modelnaam uit de startlijst · pk uit de startlijst/.test(await page.textContent('#ytModelSrc')), await page.textContent('#ytModelSrc'));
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

  // R6-1: eigen modelnaam per auto (bewaard op de server), en terug naar de standaard
  await page.fill('#ytModel', 'BMW M3 Competition G80');
  await page.dispatchEvent('#ytModel', 'change');
  await page.waitForFunction(() => /eigen naam/.test(document.getElementById('ytModelSrc').textContent), null, { timeout: 5000 }).catch(() => {});
  const rcar = await (await page.request.get(BASE + '/api/recsearch/recommended?vehicle=BMW_M3_21')).json();
  check('R6-1: eigen modelnaam bewaard voor de auto', rcar.model === 'BMW M3 Competition G80' && rcar.model_src === 'eigen'
        && /eigen naam/.test(await page.textContent('#ytModelSrc')) && /BMW M3 Competition G80/.test(await page.textContent('#recoCard')), JSON.stringify(rcar.model));
  await page.reload();
  await page.waitForFunction(() => typeof RS !== 'undefined' && RS.reco && RS.reco.model, null, { timeout: 20000 }).catch(() => {});
  await page.evaluate(() => { document.getElementById('vehicle').value = 'BMW_M3_21'; });
  await page.waitForFunction(() => RS.veh === 'BMW_M3_21' && document.getElementById('ytModel').value, null, { timeout: 8000 }).catch(() => {});
  check('R6-1: na herladen staat de eigen naam er weer', await page.inputValue('#ytModel') === 'BMW M3 Competition G80', await page.inputValue('#ytModel'));
  await page.click('#ytCarReset');
  await page.waitForFunction(() => document.getElementById('ytModel').value === 'BMW M3 G80', null, { timeout: 5000 }).catch(() => {});
  check('R6-1: "standaard herstellen" zet de naam uit de startlijst terug', await page.inputValue('#ytModel') === 'BMW M3 G80'
        && /Modelnaam uit de startlijst/.test(await page.textContent('#ytModelSrc')) && await page.locator('#ytCarReset').count() === 0);
  // R6-2: getunede video onder de standaardvideo, met badge
  await page.fill('#ytQuery', 'BMW M3 G80 tuningtest');
  await page.click('button[onclick="searchYoutube()"]');
  await page.waitForFunction(() => document.querySelectorAll('#ytResults .result').length === 2, null, { timeout: 8000 }).catch(() => {});
  const tt = await page.$$eval('#ytResults .result', rs => rs.map(r => r.textContent));
  check('R6-2: getunede video (750 HP, Stage 2) onder de standaardvideo met "getuned?"', tt.length === 2 && /acceleration onboard/.test(tt[0])
        && !/750 HP/.test(tt[0]) && /750 HP/.test(tt[1]) && /getuned\?/.test(tt[1]), tt.join(' | '));

  // opname laden (alsof het de AutoTopNL-video is): curve, daarna vanzelf de score
  const up = await page.request.post(BASE + '/api/uploads', { multipart: { file: { name: 'motor.wav', mimeType: 'audio/wav', buffer: fs.readFileSync(WAV) } } });
  const path = (await up.json()).path;
  await page.evaluate(p => loadSource(p, 'Testmotor (YouTube)', { kind: 'youtube', url: 'https://www.youtube.com/watch?v=O89GPMfQzRw', title: 'x', channel: 'AutoTopNL' }), path);
  await page.evaluate(() => { const c = recordings[0].root.querySelector('#analysisCyl'); c.value = 8; c.dataset.touched = '1'; });
  await page.evaluate(() => calculateRpm());
  await page.waitForFunction(() => recordings[0] && recordings[0].score && recordings[0].score.roles, null, { timeout: 90000 }).catch(() => {});
  const sc = await page.evaluate(() => recordings[0].score);
  check('score na download berekend', !!(sc && sc.roles), JSON.stringify(sc).slice(0, 200));
  // R6-9: ruwe RPM-gegevens ingeklapt, geen dubbel id, pas opgebouwd bij openklappen
  const rd0 = await page.evaluate(() => { const r = recordings[0].root, d = r.querySelector('.rpmDataBox'), pre = r.querySelector('.rpmData');
    return { ids: document.querySelectorAll('#rpmData').length, open: d && d.open, len: pre ? pre.textContent.length : -1 }; });
  check('R6-9: RPM-gegevens ingeklapt en leeg tot je ze openklapt (geen id rpmData)', rd0.ids === 0 && rd0.open === false && rd0.len === 0, JSON.stringify(rd0));
  await page.evaluate(() => { recordings[0].root.querySelector('.rpmDataBox').open = true; });
  await page.waitForFunction(() => recordings[0].root.querySelector('.rpmData').textContent.length > 1000, null, { timeout: 3000 }).catch(() => {});
  const rd1 = await page.evaluate(() => recordings[0].root.querySelector('.rpmData').textContent);
  check('R6-9: openklappen toont de JSON', rd1.length > 1000 && rd1.trim().startsWith('{') && /"rpms"/.test(rd1), rd1.slice(0, 80));
  await page.evaluate(() => { recordings[0].root.querySelector('.rpmDataBox').open = false; });
  await page.waitForFunction(() => recordings[0].root.querySelector('.rpmData').textContent.length === 0, null, { timeout: 3000 }).catch(() => {});
  check('R6-9: dichtklappen maakt hem weer leeg', await page.evaluate(() => recordings[0].root.querySelector('.rpmData').textContent.length) === 0);
  const list = await page.textContent('#sourceList');
  check('bronlijst: "Score: Acc N (bereik) · Dec N · Idle N"', /Score: Acc \d+ \(\d+–\d+ rpm\) · Dec \d+ · Idle \d+/.test(list), list.slice(0, 300));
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
  check('EN: kaart, model, aftermarket en zoektermen vertaald', /Recommended for this car/.test(txt) && /Model name \(per car\)/.test(txt) && /Factory power \(hp\)/.test(txt)
        && /also aftermarket/.test(txt) && /Search terms per role/.test(txt) && /with 'stock' appended/.test(txt), txt.slice(0, 600));
  check('EN: geen Nederlandse kaarttekst', !/Aanbevolen voor deze auto|Voorkeurskanalen|Kies of importeer/.test(txt));
  check('EN: knop "gentle pull 1000–3500 rpm"', /gentle pull 1000–3500 rpm/.test(await p2.textContent('#ytTerms')));
  // R6-8: analyse in stap 04 volledig Engels (ook de uitleg van de server)
  const up2 = await p2.request.post(BASE + '/api/uploads', { multipart: { file: { name: 'motor_en.wav', mimeType: 'audio/wav', buffer: fs.readFileSync(WAV) } } });
  const path2 = (await up2.json()).path;
  await p2.evaluate(pp => loadSource(pp, 'Engine EN', { kind: 'upload', title: 'Engine EN' }), path2);
  await p2.evaluate(pp => { const r = recordings.find(x => x.path === pp); activate(r); const c = r.root.querySelector('#analysisCyl'); c.value = 8; c.dataset.touched = '1'; }, path2);
  await p2.evaluate(() => calculateRpm());
  await p2.waitForFunction(pp => { const r = recordings.find(x => x.path === pp); return r && r.rpmResult; }, path2, { timeout: 90000 }).catch(() => {});
  await p2.evaluate(() => detectRegions());
  await sleep(500);
  const sum2 = await p2.evaluate(pp => recordings.find(x => x.path === pp).root.querySelector('#rpmSummary').textContent, path2);
  const DUTCH = /RPM-schaal|lijnenpatroon|ordespectrum|Gevonden|Ook herkend|ander[e]? (Acc|Dec)|zeker\)|onzeker|marge|stukken/;
  check('R6-8: detectie-uitleg in het Engels (schaal, zekerheid, servertekst)', /Found: /.test(sum2) && /RPM scale × 1 \((certain|uncertain)\)/.test(sum2)
        && /line pattern|order spectrum|lines per window/.test(sum2) && !DUTCH.test(sum2), sum2.slice(0, 500));
  await p2.evaluate(() => analyzeSegment('Acc'));
  await p2.waitForFunction(pp => /Detected|failed/.test(recordings.find(x => x.path === pp).root.querySelector('#accAnalysis').textContent), path2, { timeout: 30000 }).catch(() => {});
  const acc2 = await p2.evaluate(pp => recordings.find(x => x.path === pp).root.querySelector('#accAnalysis').textContent, path2);
  check('R6-8: segmentanalyse in het Engels', /Detected \(same curve as above\)/.test(acc2) && /cycles/.test(acc2) && !/cycli|Gedetecteerd|bruikbaar/.test(acc2), acc2);
  const btns = await p2.$$eval('#sourceList button, #recCards button', bs => bs.map(b => b.textContent.trim()));
  check('R6-8: knop "Remove" in plaats van "Verwijderen"', btns.includes('Remove') && !btns.includes('Verwijderen'), btns.join(' | '));
  check('geen JS-fouten (EN)', err2.length === 0, err2.join(' | '));
  await ctx.close();
  await ctx2.close();

  // ---------------- R5-9: rustig optrekken 1000-3500 rpm (turbo)
  const ctx3 = await browser.newContext({ locale: 'nl-BE' });
  await ctx3.request.delete(BASE + '/api/workbench/session');
  await ctx3.addInitScript(() => { localStorage.setItem('modlab-lang', 'nl'); });
  const p3 = await ctx3.newPage();
  const err3 = [], s3 = [];
  p3.on('pageerror', e => err3.push(String(e)));
  const yt = (id, title, channel, dur) => ({ id, title, channel, dur, url: 'https://www.youtube.com/watch?v=' + id });
  const LOW = { results: [yt('launch00001', 'Mercedes-AMG C63 S launch control 0-300 km/h', 'X', 200), yt('lowrpm00001', 'Mercedes-AMG C63 S Coupe low rpm acceleration sound', 'X', 240)] };
  const POV = { results: [yt('povdrive001', 'Mercedes-AMG C63 S Coupe POV drive | pure sound', 'Y', 620), yt('lowrpm00001', 'Mercedes-AMG C63 S Coupe low rpm acceleration sound', 'X', 240)] };
  await p3.route('**/api/youtube/search**', r => { const q = new URL(r.request().url()).searchParams.get('q'); s3.push(q); r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(/POV drive/.test(q) ? POV : LOW) }); });
  await p3.goto(BASE + '/fh6-audio.html');
  await p3.waitForFunction(() => typeof RS !== 'undefined' && RS.terms && document.querySelectorAll('#ytTerms button').length, null, { timeout: 20000 });
  const lowSel = '#ytTerms button[data-term-role="Acc"][data-term-i="4"]';
  check('R5-9: knop "rustig optrekken 1000–3500 rpm" bij Acc', /rustig optrekken 1000–3500 rpm/.test(await p3.textContent(lowSel)));
  check('R5-9: zonder auto niet uitgelicht', !/\bhl\b/.test(await p3.getAttribute(lowSel, 'class') || ''));
  await p3.evaluate(() => { document.getElementById('vehicle').value = 'MER_C63AMGCoupe_16'; });
  await p3.waitForFunction(() => document.querySelector('#ytTerms button.hl') && /C63/.test(document.getElementById('recoCard').textContent), null, { timeout: 8000 }).catch(() => {});
  const tip = await p3.getAttribute(lowSel, 'title') || '';
  check('R5-9: turbo uit de autolijst: knop uitgelicht (★) met uitleg', /\bhl\b/.test(await p3.getAttribute(lowSel, 'class') || '') && /★/.test(await p3.textContent(lowSel))
        && /3700 rpm/.test(tip) && /turbo/.test(tip) && /Mercedes-AMG C63 S Coupe POV drive/.test(tip), tip);
  check('R5-9: model uit de startlijst', await p3.inputValue('#ytModel') === 'Mercedes-AMG C63 S Coupe', await p3.inputValue('#ytModel'));
  check('R5-9: kaart toont het bruikbare bereik van de C63-Acc', /bruikbaar 3697–6598 rpm/.test(await p3.textContent('#recoCard')));
  await p3.click(lowSel);
  await p3.waitForFunction(() => document.querySelectorAll('#ytResults .result').length === 3, null, { timeout: 8000 }).catch(() => {});
  check('R5-9: zoekt "… low rpm acceleration stock" en "… POV drive stock"', s3.includes('Mercedes-AMG C63 S Coupe low rpm acceleration stock')
        && s3.includes('Mercedes-AMG C63 S Coupe POV drive stock'), s3.join(' | '));
  const t3 = await p3.$$eval('#ytResults .result b', bs => bs.map(b => b.textContent));
  const res3 = await p3.textContent('#ytResults');
  check('R5-9: resultaten samen (dubbele eruit), rustig boven launch', t3.length === 3 && /launch/.test(t3[2]) && /laag toerental/.test(res3)
        && /vooral hoog toerental\?/.test(res3) && /Ook gezocht/.test(res3) && /voor Acc \(laag toerental\)/.test(res3), t3.join(' | '));
  // twee opnames: eerst alleen de volgas-opname -> melding dat het lage stuk ontbreekt
  const upl = async f => (await (await p3.request.post(BASE + '/api/uploads', { multipart: { file: { name: require('path').basename(f), mimeType: 'audio/wav', buffer: fs.readFileSync(f) } } })).json()).path;
  const pt = await upl(WAV_TURBO), pg = await upl(WAV_GENTLE);
  const loadCalc = async (pth, label) => { await p3.evaluate(([p, l]) => loadSource(p, l, { kind: 'upload', title: l }), [pth, label]);
    await p3.evaluate(p => { const r = recordings.find(x => x.path === p); activate(r); const c = r.root.querySelector('#analysisCyl'); c.value = 8; c.dataset.touched = '1'; }, pth);
    await p3.evaluate(() => calculateRpm());
    await p3.waitForFunction(p => { const r = recordings.find(x => x.path === p); return r && r.score && r.score.roles; }, pth, { timeout: 90000 }).catch(() => {}); };
  await loadCalc(pt, 'Turbo volgas');
  let l3 = await p3.textContent('#sourceList');
  check('R5-9: alleen volgas -> "Acc laag: geen opname, pas vanaf ~3700 rpm" met zoekknop', /Acc laag \(1000–3500 rpm\) → geen opname: het Acc-stuk is pas vanaf 3[3-9]\d\d rpm bruikbaar/.test(l3)
        && await p3.locator('button[data-rs-lowsearch]').count() === 1, l3.slice(0, 400));
  const before = s3.length;
  await p3.click('button[data-rs-lowsearch]');
  await p3.waitForFunction(n => window.__n === undefined && document.querySelectorAll('#ytResults .result').length === 3, before, { timeout: 5000 }).catch(() => {});
  await sleep(300);
  check('R5-9: zoekknop in het voorstel start de zoektocht', s3.length === before + 2, s3.slice(before).join(' | '));
  await loadCalc(pg, 'Rustig optrekken');
  l3 = await p3.textContent('#sourceList');
  const best = await p3.evaluate(() => { const b = bestByScore(), p = lowProposal(b.Acc); return { acc: b.Acc && b.Acc.r.label, low: p && p.b && p.b.r.label }; });
  check('R5-9: voorstel Acc = volgas, Acc laag = rustige optrekker', best.acc === 'Turbo volgas' && best.low === 'Rustig optrekken'
        && /Acc laag \(1000–3500 rpm\) → Rustig optrekken \d+ \(5\.\d–13\.\d s, 1\d{3}–3\d{3} rpm\)/.test(l3) && await p3.locator('button[data-rs-apply="AccLow"]').count() === 1, JSON.stringify(best) + ' ' + l3.slice(0, 300));
  await p3.click('button[data-rs-apply="all"]');
  const fl = await p3.evaluate(([a, b]) => { const g = (p, id) => recordings.find(x => x.path === p).root.querySelector('#' + id); return { ta: g(a, 'includeAcc').checked, tl: g(a, 'accLow').checked, ga: g(b, 'includeAcc').checked, gl: g(b, 'accLow').checked, gs: +g(b, 'accStart').value }; }, [pt, pg]);
  check('R5-9: toepassen: volgas houdt Acc, rustige opname Acc + vinkje "laag toerental"', fl.ta && !fl.tl && fl.ga && fl.gl && fl.gs >= 4 && fl.gs <= 6.5, JSON.stringify(fl));
  for (const pth of [pt, pg]) await p3.evaluate(p => { activate(recordings.find(x => x.path === p)); return splitSource(); }, pth);
  const src3 = await p3.evaluate(([a, b]) => { const s = sourcesFor('Exh'), ca = cuts.find(c => c.role === 'Acc' && c.recPath === a), cb = cuts.find(c => c.role === 'Acc' && c.recPath === b);
    return { ok: !!(s && ca && cb), main: s && ca && s.Acc.path === ca.path, low: s && cb && s.Acc.extra[0] && s.Acc.extra[0].path === cb.path, r0: s && s.Acc.extra[0] && s.Acc.extra[0].rpm_start, n: s && s.Acc.extra.length }; }, [pt, pg]);
  check('R5-9: build: Acc uit de volgas-opname, rustige optrekker als eerste extra Acc-stuk', src3.ok && src3.main && src3.low && src3.r0 > 0 && src3.n <= 4, JSON.stringify(src3));
  check('R5-9: bronmatrix toont "+ laag toerental: Rustig optrekken"', /\+ laag toerental: Rustig optrekken/.test(await p3.textContent('#srcMatrix')));
  // R6-4: de build krijgt per ruwe opname het geknipte stuk per rol mee (voor 'Aanbevolen' later)
  const raw4 = await p3.evaluate(([a, b]) => { const R = buildRaw(['Exh']), A = R.find(x => x.path === a), B = R.find(x => x.path === b), g = (x, role) => (x && x.regions || []).find(y => y.role === role) || {};
    const ra = recordings.find(x => x.path === a).root, rb = recordings.find(x => x.path === b).root;
    const D = R.find(x => x.roles.includes('Exh Dec'));
    return { n: R.length, aroles: A && A.roles, broles: B && B.roles, acc: g(A, 'Exh Acc'), low: g(B, 'Exh AccLow'), dec: g(D, 'Exh Dec'),
             as: +ra.querySelector('#accStart').value, ae: +ra.querySelector('#accEnd').value, bs: +rb.querySelector('#accStart').value, brs: +rb.querySelector('#accRpmStart').value }; }, [pt, pg]);
  check('R6-4: ruwe opnames met hun geknipte stukken (tijd + toerental) per rol', raw4.n === 2 && raw4.broles.includes('Exh AccLow') && raw4.aroles.includes('Exh Acc')
        && Math.abs(raw4.acc.start - raw4.as) < 0.01 && Math.abs(raw4.acc.end - raw4.ae) < 0.01 && raw4.acc.rpm_start > 0 && raw4.acc.rpm_end > 0
        && Math.abs(raw4.low.start - raw4.bs) < 0.01 && raw4.low.rpm_start === raw4.brs && raw4.dec.start > 0 && raw4.dec.end > raw4.dec.start, JSON.stringify(raw4));
  // R8-1: Supra: alias uit de startlijst, auto-xml zegt compressor maar de bank biturbo -> turbo (★)
  await p3.evaluate(() => { document.getElementById('vehicle').value = 'TOY_SupraRZHE_98'; });
  await p3.waitForFunction(() => document.getElementById('ytModel').value === 'Toyota Supra MK4 RZ 2JZ-GTE' && /Supra/.test(document.getElementById('recoCard').textContent), null, { timeout: 8000 }).catch(() => {});
  const src8 = await p3.textContent('#ytModelSrc'), reco8 = await p3.textContent('#recoCard');
  check('R8-1: Supra: alias als modelnaam, 320 pk, aanzuiging biturbo volgens de bank', await p3.inputValue('#ytModel') === 'Toyota Supra MK4 RZ 2JZ-GTE'
        && await p3.inputValue('#ytHp') === '320' && /aanzuiging: biturbo \(volgens de bank; de auto-xml zegt compressor\)/.test(src8), src8);
  check('R8-1: Supra: turbo-zoekterm uitgelicht (★) en een aanbevolen video', /\bhl\b/.test(await p3.getAttribute(lowSel, 'class') || '')
        && /Toyota Supra RZ '98 \(AutoTopNL\)/.test(reco8) && /Acc gebruikt/.test(reco8), reco8.slice(0, 300));
  check('geen JS-fouten (R5-9)', err3.length === 0, err3.join(' | '));
  await ctx3.close();

  // ---------------- R6-3: score als achtergrondtaak (voortgangsbalk, eerst een voorlopige score); V2: toepassen en knippen
  const ctx4 = await browser.newContext({ locale: 'nl-BE' });
  await ctx4.request.delete(BASE + '/api/workbench/session');
  await ctx4.addInitScript(() => { localStorage.setItem('modlab-lang', 'nl'); });
  const p4 = await ctx4.newPage();
  const err4 = [];
  p4.on('pageerror', e => err4.push(String(e)));
  await p4.goto(BASE + '/fh6-audio.html');
  await p4.waitForFunction(() => typeof sessReady !== 'undefined' && sessReady && typeof RS !== 'undefined' && RS.terms, null, { timeout: 20000 }).catch(() => {});
  const pl = (await (await p4.request.post(BASE + '/api/uploads', { multipart: { file: { name: 'lang.wav', mimeType: 'audio/wav', buffer: fs.readFileSync(WAV_LONG) } } })).json()).path;
  await p4.evaluate(p => loadSource(p, 'Lange opname', { kind: 'upload', title: 'Lange opname' }), pl);
  await p4.waitForSelector('#sourceList progress.scoreBar', { timeout: 10000 }).catch(() => {});
  check('R6-3: voortgangsbalk in de opnamelijst meteen na het laden', await p4.locator('#sourceList progress.scoreBar').count() === 1);
  await p4.waitForFunction(() => recordings[0] && recordings[0].score && recordings[0].score.quick, null, { timeout: 60000 }).catch(() => {});
  const l4q = await p4.textContent('#sourceList');
  check('R6-3: eerst een voorlopige score, de balk loopt door naar de volledige', /Voorlopige score: Acc \d+/.test(l4q) && /Voorstel per rol \(score\) · voorlopig/.test(l4q)
        && await p4.locator('#sourceList progress.scoreBar').count() === 1 && /volledige score/.test(l4q), l4q.slice(0, 400));
  check('V2: "Toepassen en knippen" wacht op de volledige score', await p4.locator('button[data-rs-applycut]').isDisabled());
  await p4.waitForFunction(() => /achtergrond berekend[^%]*: \d+ %/.test(recordings[0].root.querySelector('#rpmSummary').textContent), null, { timeout: 30000 }).catch(() => {});
  check('R6-3: stap 04 toont hoe ver de RPM-curve is', /achtergrond berekend[^%]*: \d+ %/.test(await p4.evaluate(() => recordings[0].root.querySelector('#rpmSummary').textContent)));
  await p4.waitForFunction(() => recordings[0].score && recordings[0].score.roles && !recordings[0].score.quick && recordings[0].rpmResult, null, { timeout: 180000 }).catch(() => {});
  const l4 = await p4.textContent('#sourceList');
  check('R6-3: daarna de volledige score, zonder balk', /Score: Acc \d+/.test(l4) && !/Voorlopige|voorlopig/.test(l4)
        && await p4.locator('#sourceList progress.scoreBar').count() === 0, l4.slice(0, 300));
  const sc4 = await p4.evaluate(() => recordings[0].score.roles);
  check('V2: knop actief met de volledige score', !(await p4.locator('button[data-rs-applycut]').isDisabled()));
  // R8-3: staat er in de editor een ander stuk dan de score kiest, dan meteen 'Gebruik het stuk van de score'
  await p4.evaluate(() => { const r = recordings[0]; activate(r); r.root.querySelector('#accStart').value = '0.50'; r.root.querySelector('#accEnd').value = '2.00'; refreshSegUI(); });
  const pk = await p4.evaluate(() => recordings[0].root.querySelector('#accScorePick').textContent);
  check('R8-3: ander Acc-stuk in de editor -> aanbod met het stuk en de score', /De score stelt een ander stuk voor: \d+\.\d–\d+\.\d s/.test(pk) && /Gebruik het stuk van de score/.test(pk), pk);
  await p4.click('#accScorePick button[data-score-pick="Acc"]');
  const ap = await p4.evaluate(() => { const r = recordings[0].root; return { s: +r.querySelector('#accStart').value, e: +r.querySelector('#accEnd').value, t: r.querySelector('#accScorePick').textContent, st: r.querySelector('#splitState').textContent, inc: r.querySelector('#includeAcc').checked }; });
  check('R8-3: klik zet het stuk van de score en toont ✓', Math.abs(ap.s - sc4.Acc.start) < 0.01 && Math.abs(ap.e - sc4.Acc.end) < 0.01 && ap.inc
        && /✓ stuk van de score/.test(ap.t) && /Stuk van de score gezet \(Acc/.test(ap.st), JSON.stringify(ap));
  await p4.click('button[data-rs-applycut]');
  await p4.waitForFunction(() => /geknipt/.test(document.getElementById('sourceState').textContent), null, { timeout: 30000 }).catch(() => {});
  const c4 = await p4.evaluate(() => cuts.map(c => ({ role: c.role, start: c.start, end: c.end })));
  const near = (c, v) => c && v && Math.abs(c.start - v.start) < 0.01 && Math.abs(c.end - v.end) < 0.01;
  check('V2: één klik = Acc, Dec en Idle geknipt op de stukken uit de score', c4.length === 3 && ['Acc', 'Dec', 'Idle'].every(k => near(c4.find(c => c.role === k), sc4[k])),
        JSON.stringify(c4) + ' ' + JSON.stringify({ Acc: [sc4.Acc.start, sc4.Acc.end], Dec: [sc4.Dec.start, sc4.Dec.end], Idle: [sc4.Idle.start, sc4.Idle.end] }));
  const st4 = await p4.textContent('#sourceState');
  check('V2: melding "Voorstel toegepast en geknipt: Lange opname: …"', /Voorstel toegepast en geknipt: Lange opname: Acc, Dec, Idle/.test(st4), st4);
  check('V2: bronmatrix kent de knipsels', /Lange opname|lang/.test(await p4.textContent('#srcMatrix')));
  // testronde 8: 'Dec luider (dB)' (standaard +6) gaat met de Dec-bron mee naar de build
  const g4 = await p4.evaluate(() => { const e = recordings[0].root.querySelector('#decGainDb'), a = sourcesFor('Exh').Dec.gain_db; e.value = '3'; const b = sourcesFor('Exh').Dec.gain_db;
    e.value = ''; const c = sourcesFor('Exh').Dec.gain_db; e.value = '6'; return [a, b, c]; });
  check('T8: Dec luider standaard +6 dB, aanpasbaar, leeg = maatstaf', JSON.stringify(g4) === '[6,3,null]', JSON.stringify(g4));
  // R6-8 rest: in het Engels geen 'cycli' of 'van' meer in de bronmatrix en 'Klaar om te bouwen?' (Idle: '· 32 cycles')
  await p4.evaluate(() => { I18N.set('en'); renderMatrix(); renderSourceList(); renderReady(); });
  await sleep(300);
  const m4 = (await p4.textContent('#srcMatrix')) + ' | ' + (await p4.textContent('#readyCheck'));
  check('R6-8: bronmatrix en "Ready to build?" in het Engels', !/(^|[^A-Za-zÀ-ÿ])(cycli|van|gebruikt|nieuwste|gekozen|het|knipsel)([^A-Za-zÀ-ÿ]|$)/.test(m4)
        && /\d+ cycles/.test(m4) && /used: /.test(m4), m4.slice(0, 600));
  const lbl4 = await p4.evaluate(() => { const e = recordings[0].root.querySelector('#decGainDb'); return [e.closest('.field').querySelector('label').textContent, e.title]; });
  check('T8: Dec-veld in het Engels', lbl4[0] === 'Dec louder (dB)' && /^Extra level for lift-off/.test(lbl4[1]) && /Default \+6/.test(lbl4[1]), JSON.stringify(lbl4));
  await p4.evaluate(() => I18N.set('nl'));
  check('geen JS-fouten (R6-3/V2)', err4.length === 0, err4.join(' | '));
  await browser.close();
  console.log(fails.length ? fails.length + ' FOUT(EN)' : 'ALLES OK');
  process.exit(fails.length ? 1 : 0);
})().catch(e => { console.error(e); process.exit(1); });
