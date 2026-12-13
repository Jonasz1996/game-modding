// UI-test FH6 Audio (testronde 2: S1, S3, U4, U8, U10). Draai via: python tests/test_ui_testronde2.py
// Verwacht MODLAB_URL (draaiende ModLab met lege testdata) en WAV (pad naar een korte testopname).
const { chromium } = require('playwright');
const URL = process.env.MODLAB_URL, WAV = process.env.WAV;
const fails = [];
const check = (name, ok, extra = '') => { console.log((ok ? 'OK   ' : 'FOUT ') + name + (!ok && extra ? '  (' + extra + ')' : '')); if (!ok) fails.push(name); };
const sleep = ms => new Promise(r => setTimeout(r, ms));

(async () => {
  const browser = await chromium.launch();
  const nl = c => c.addInitScript(() => { if (!sessionStorage.getItem('t2')) { sessionStorage.setItem('t2', '1'); localStorage.setItem('modlab-lang', 'nl'); } });
  const ctx = await browser.newContext({ locale: 'nl-BE' });
  await nl(ctx);
  const page = await ctx.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(String(e)));
  const curveReqs = [];
  page.on('request', r => { if (r.url().includes('/api/audio/rpm-curve')) curveReqs.push(r.url()); });
  await page.goto(URL + '/fh6-audio.html');
  await page.waitForFunction(() => typeof sessReady !== 'undefined' && sessReady === true, null, { timeout: 15000 });

  // S1: na het toevoegen van een opname start de RPM-curve meteen op de achtergrond
  const fs = require('fs');
  const up = await page.request.post(URL + '/api/uploads', { multipart: { file: { name: 'test.wav', mimeType: 'audio/wav', buffer: fs.readFileSync(WAV) } } });
  const path = (await up.json()).path;
  check('upload', !!path);
  await page.evaluate(p => loadSource(p, 'Testopname', { kind: 'upload', title: 'test.wav' }), path);
  await sleep(500);
  check('S1: curve start vanzelf na het toevoegen', curveReqs.length === 1, String(curveReqs.length));
  await page.waitForFunction(() => recordings[0] && recordings[0].rpmResult, null, { timeout: 60000 }).catch(() => {});
  check('S1: curve klaar zonder klik', await page.evaluate(() => !!(recordings[0].rpmResult || rpmResult)));

  // U10: als ongebruikt markeren
  await page.click('button[data-rec-unused]');
  const st = await page.evaluate(() => ({ hidden: document.querySelector('.recBody').style.display === 'none', badge: document.querySelector('.recBadge').textContent, unused: recordings[0].unused, bulk: !!document.querySelector('button[data-rec-delunused]') }));
  check('U10: editor ingeklapt en gemarkeerd', st.hidden && /ongebruikt/.test(st.badge) && st.unused && st.bulk, JSON.stringify(st));
  check('U10: knipsels van ongebruikte opname tellen niet mee', await page.evaluate(() => { cuts.push({ id: 'c1', role: 'Acc', recPath: recordings[0].path, path: '/x' }); const r = latestCut('Acc'); cuts.pop(); return r === null; }));

  // U4: sessie staat op de server; een ander toestel (nieuwe browsercontext) krijgt hem terug
  await sleep(4000);
  const srv = await (await page.request.get(URL + '/api/workbench/session')).json();
  check('U4: sessie op de server', srv.data && srv.data.recs && srv.data.recs.length === 1 && srv.data.recs[0].unused === true, JSON.stringify(srv).slice(0, 200));
  const ctx2 = await browser.newContext({ locale: 'nl-BE' });
  await nl(ctx2);
  const p2 = await ctx2.newPage();
  await p2.goto(URL + '/fh6-audio.html');
  await p2.waitForFunction(() => sessReady === true && recordings.length === 1, null, { timeout: 20000 }).catch(() => {});
  const r2 = await p2.evaluate(() => ({ n: recordings.length, unused: recordings[0] && recordings[0].unused, msg: document.getElementById('sourceState').textContent }));
  check('U4: ander toestel krijgt de opname terug', r2.n === 1 && r2.unused === true && /server/.test(r2.msg), JSON.stringify(r2));
  await ctx2.close();

  // S3: duidelijke eindstatus
  await page.route('**/api/jobs/abcabcabcabc', r => r.fulfill({ json: { id: 'abcabcabcabc', status: 'done', log: 'Engine Audio Workbench build: X · onderdelen: Exh, Eng\nKlaar.', artifacts: [] } }));
  await page.evaluate(() => pollJob('abcabcabcabc'));
  await page.waitForFunction(() => /Klaar/.test(document.getElementById('buildState').textContent), null, { timeout: 5000 }).catch(() => {});
  const bs = await page.evaluate(() => ({ t: document.getElementById('buildState').textContent, c: document.getElementById('buildState').className }));
  check('S3: eindstatus Klaar (groen) met onderdelen', /✅ Klaar/.test(bs.t) && /Exh, Eng/.test(bs.t) && /ok/.test(bs.c), JSON.stringify(bs));
  await page.route('**/api/jobs/defdefdefdef', r => r.fulfill({ json: { id: 'defdefdefdef', status: 'failed', log: 'x\nFout: iets', artifacts: [] } }));
  await page.evaluate(() => pollJob('defdefdefdef'));
  await page.waitForFunction(() => /mislukt/.test(document.getElementById('buildState').textContent), null, { timeout: 5000 }).catch(() => {});
  check('S3: mislukte build duidelijk rood', await page.evaluate(() => /❌/.test(document.getElementById('buildState').textContent) && /bad/.test(document.getElementById('buildState').className)));

  // U8: volledige auto (Exh versleuteld -> Eng leesbaar wordt de referentie)
  const parts = ['Eng', 'Exh', 'Int'].map(c => ({ name: 'G_V8_Tst_' + c, channels: [{ Eng: 'Engine', Exh: 'Exhaust', Int: 'Intake' }[c]], levels: ['Stock', 'Street'], zip: { media: {} } }));
  const banks = parts.map((p, i) => ({ id: 'b0000000000' + i, name: p.name, cyl: 8, samples: p.name.endsWith('Exh') ? 0 : 40, acc: 8, dec: 8, xml_only: p.name.endsWith('Exh'), vehicle: 'TST' }));
  await page.route('**/api/cars/TST', r => r.fulfill({ json: { code: 'TST', parts, Engine_Stock: 'G_V8_Tst_Eng', Exhaust_Stock: 'G_V8_Tst_Exh', Intake_Stock: 'G_V8_Tst_Int' } }));
  const imported = [];
  await page.route('**/api/workbench/import-car', r => { const b = JSON.parse(r.request().postData()); imported.push(b.engine); const bk = banks.find(x => x.name === b.engine); r.fulfill({ json: { bank: bk, vehicle: 'TST', engine: b.engine, xml_only: bk.xml_only, zip_tree: bk.xml_only ? null : 'mediapc', errors: [] } }); });
  await page.route('**/api/workbench/banks', r => r.request().method() === 'GET' ? r.fulfill({ json: banks }) : r.continue());
  const res = await page.evaluate(async () => { try { const r = await importFullCar('TST', 'Stock', ''); return { main: r.main.engine, boxes: [...document.querySelectorAll('#buildParts input')].filter(x => x.checked).map(x => x.value).sort(), part: document.getElementById('buildPart').value, msg: document.getElementById('baseState').textContent }; } catch (e) { return { err: String(e) }; } });
  check('U8: alle drie de onderdelen geïmporteerd', imported.length === 3, imported.join(','));
  check('U8: leesbare referentie gekozen (Eng, want Exh is versleuteld)', res.main === 'G_V8_Tst_Eng' && res.part === 'Eng', JSON.stringify(res));
  check('U8: Eng/Exh/Int aangevinkt', JSON.stringify(res.boxes) === JSON.stringify(['Eng', 'Exh', 'Int']), JSON.stringify(res));
  check('U8: melding noemt referentie', /Referentie: G_V8_Tst_Eng/.test(res.msg || ''), res.msg);

  check('R3-8: datum in NL (dag eerst)', await page.evaluate(() => /^13\/12\/2026/.test(I18N.date(Date.UTC(2026, 11, 13, 15, 5) / 1000))));
  // K5: bruikbaarheid per rol en beste bron per rol
  const k5 = await page.evaluate(() => {
    recordings[0].unused = false;
    const mk = (label, accDur, sure) => ({ label, path: '/x/' + label, unused: false, rpmResult: { octave_confidence: sure ? 'zeker' : 'onzeker', regions: { idle: { start: 0, end: 2, rpm_start: 900, rpm_end: 900 }, acc_all: [{ start: 2, end: 2 + accDur, rpm_start: 1500, rpm_end: 7000 }], dec_all: [{ start: 9, end: 12, rpm_start: 7000, rpm_end: 1500 }] } } });
    const a = mk('blips', 0.8, true), b = mk('sweep', 4.0, true), c = mk('onzeker', 5.0, false);
    const fa = roleFit(a), fb = roleFit(b), fc = roleFit(c);
    const save = recordings.slice(); recordings.length = 0; recordings.push(a, b, c);
    const best = bestPerRole(); const html = bestSummary();
    recordings.length = 0; recordings.push(...save);
    return { a: fa.Acc.ok, aw: fa.Acc.why, b: fb.Acc.ok, c: fc.Acc.ok, cdec: fc.Dec.ok, best: best.Acc && best.Acc.label, html };
  });
  check('K5: gasstoten niet bruikbaar voor Acc', k5.a === false && /gasstoten/.test(k5.aw), JSON.stringify(k5));
  check('K5: sweep >= 2,5 s met zekere schaal wel', k5.b === true && k5.c === false && k5.cdec === false, JSON.stringify(k5));
  check('K5: beste bron per rol = de sweep', k5.best === 'sweep' && /Beste bron per rol/.test(k5.html), JSON.stringify(k5));
  // R4-8: herkenbare eindstatus als data-attribuut
  check('R4-8: #buildState data-state', await page.evaluate(() => document.getElementById('buildState').dataset.state) === 'failed');
  // R4-6: opnames/knipsels van een vorige auto
  const r46 = await page.evaluate(() => {
    const r = recordings[0]; r.unused = false; r.vehicle = 'BMW_OLD';
    cuts.push({ id: 'cx', role: 'Dec', recPath: r.path, path: '/x.wav', label: 'oude Dec', dur: 3 });
    document.getElementById('vehicle').value = 'MER_NEW'; renderMatrix();
    const before = document.getElementById('srcMatrix') ? document.getElementById('srcMatrix').textContent : '';
    const pickedBefore = !!pickedCut('Exh', 'Dec');
    const oc = window.confirm; window.confirm = () => true; offerCleanup('MER_NEW'); window.confirm = oc;
    const after = { unused: r.unused, picked: pickedCut('Exh', 'Dec') };
    cuts.pop(); r.vehicle = ''; r.unused = true; renderRecordings(); renderMatrix();
    return { before, pickedBefore, unused: after.unused, pickedAfter: after.picked };
  });
  check('R4-6: matrix toont gebruikte kandidaat met vorige auto', r46.pickedBefore && /gebruikt: .*vorige auto: BMW_OLD/.test(r46.before), r46.before.slice(0, 200));
  check('R4-6: opruimen markeert ongebruikt en de kandidaat valt weg', r46.unused === true && r46.pickedAfter === null, JSON.stringify(r46).slice(0, 200));
  // R5-4: opname verwijderen haalt ook haar knipsels uit de bronmatrix
  const r54 = await page.evaluate(() => {
    const fake = { path: '/tmp/fake.wav', label: 'weg', root: document.createElement('div'), unused: false };
    recordings.push(fake);
    cuts.push({ id: 'k54', role: 'Dec', recPath: fake.path, path: '/tmp/fake_dec.wav', label: 'weg Dec', dur: 2 });
    (matrix.Exh = matrix.Exh || {}).Dec = 'k54';
    const before = pickedCut('Exh', 'Dec') && pickedCut('Exh', 'Dec').id;
    removeRecording(fake.path, true);
    return { before, left: cuts.filter(c => c.recPath === fake.path).length, mx: (matrix.Exh || {}).Dec || null, picked: pickedCut('Exh', 'Dec') };
  });
  check('R5-4: knipsels en matrixkeuze weg na verwijderen', r54.before === 'k54' && r54.left === 0 && r54.mx === null && r54.picked === null, JSON.stringify(r54));
  // EN: nieuwe teksten vertaald
  await page.evaluate(() => I18N.set('en'));
  await page.evaluate(() => pollJob('abcabcabcabc'));
  await page.waitForFunction(() => /Done · build/.test(document.getElementById('buildState').textContent), null, { timeout: 5000 }).catch(() => {});
  const en = await page.evaluate(() => ({ bs: document.getElementById('buildState').textContent, btn: document.querySelector('button[data-rec-unused]').textContent, bulk: document.querySelector('button[data-rec-delunused]').textContent }));
  check('EN: eindstatus en knoppen vertaald', /Done · build .* finished after/.test(en.bs) && /You can now compare or install/.test(en.bs) && en.btn === 'Use anyway' && /Remove all unused recordings/.test(en.bulk), JSON.stringify(en));
  check('R3-8: datum in EN (dag eerst, geen VS-formaat)', await page.evaluate(() => /^13\/12\/2026/.test(I18N.date(Date.UTC(2026, 11, 13, 15, 5) / 1000))));
  await page.request.post(URL + '/api/jobs', { data: { plugin: 'fh6_audio', op: 'inspect', params: { zip: path } } });
  const home = await ctx.newPage();
  await home.goto(URL + '/');
  await home.waitForFunction(() => /\d{4}/.test(document.getElementById('jobs').textContent), null, { timeout: 8000 }).catch(() => {});
  const jt = await home.evaluate(() => document.getElementById('jobs').textContent);
  check('R3-8: startpagina toont datum dag-eerst', /\d{2}\/\d{2}\/\d{4}/.test(jt) && !/(AM|PM)/.test(jt), jt.slice(0, 160));
  check('geen JavaScript-fouten op de pagina', !errors.length, errors.join(' | '));
  await browser.close();
  console.log(fails.length ? fails.length + ' FOUT: ' + fails.join(', ') : 'Alles OK');
  process.exit(fails.length ? 1 : 0);
})().catch(e => { console.error(e); process.exit(2); });
