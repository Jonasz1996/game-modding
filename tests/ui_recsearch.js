// UI-test 'Opname zoeken' (stap 03). Draai via: python tests/test_ui_recsearch.py
// Verwacht MODLAB_URL (draaiende ModLab met lege testdata) en WAV (synthetische motoropname).
const { chromium } = require('playwright');
const fs = require('fs');
const BASE = process.env.MODLAB_URL, WAV = process.env.WAV, WAV_TURBO = process.env.WAV_TURBO, WAV_GENTLE = process.env.WAV_GENTLE;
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
  check('geen JS-fouten (R5-9)', err3.length === 0, err3.join(' | '));
  await browser.close();
  console.log(fails.length ? fails.length + ' FOUT(EN)' : 'ALLES OK');
  process.exit(fails.length ? 1 : 0);
})().catch(e => { console.error(e); process.exit(1); });
