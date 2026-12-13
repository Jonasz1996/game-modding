// UI-test webronde 3 (audio-pagina's). Draai via: python tests/test_ui_webronde3.py
// Verwacht MODLAB_URL (draaiende ModLab met testdata), WAV (motoropname met lange naam), BANKZIP en DATA (datamap).
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');
const BASE = process.env.MODLAB_URL, WAV = process.env.WAV, DATA = process.env.DATA;
const fails = [];
const check = (name, ok, extra = '') => { console.log((ok ? 'OK   ' : 'FOUT ') + name + (!ok && extra ? '  (' + extra + ')' : '')); if (!ok) fails.push(name); };
const sleep = ms => new Promise(r => setTimeout(r, ms));

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1400, height: 900 }, locale: 'nl-BE' });
  await ctx.addInitScript(() => { if (!sessionStorage.getItem('w3')) { sessionStorage.setItem('w3', '1'); localStorage.setItem('modlab-lang', 'nl'); } });
  const errors = [];

  // ------------------------------------------------------------ punt 5: banken (via de API + een 'oude' dubbele kopie)
  const req = ctx.request;
  const imp = await req.post(BASE + '/api/workbench/banks', { multipart: { file: { name: 'G_V8NM_Tst_Stock_1_Exh.zip', mimeType: 'application/zip', buffer: fs.readFileSync(process.env.BANKZIP) }, name: 'G_V8NM_Tst_Stock_1_Exh', vehicle: 'TST_Car_20', cyl: '8' } });
  const bid = (await imp.json()).id;
  const BK = path.join(DATA, 'audio-workbench', 'banks');
  const dup = 'd0d0d0d0d0d0';
  fs.cpSync(path.join(BK, bid), path.join(BK, dup), { recursive: true });
  const dm = JSON.parse(fs.readFileSync(path.join(BK, dup, 'meta.json'), 'utf8'));
  Object.assign(dm, { id: dup, created: dm.created - 3600, review_id: null }); delete dm.source_sha256;
  fs.writeFileSync(path.join(BK, dup, 'meta.json'), JSON.stringify(dm));
  const xo = 'e0e0e0e0e0e0';
  fs.mkdirSync(path.join(BK, xo, 'audio'), { recursive: true });
  fs.writeFileSync(path.join(BK, xo, 'meta.json'), JSON.stringify({ id: xo, name: 'G_V8NM_Tst_Stock_1_Eng', rows: [], errors: [], cyl: 8, vehicle: 'TST_Car_20', created: Date.now() / 1000, xml_only: true }));

  const p = await ctx.newPage();
  p.on('pageerror', e => errors.push('workbench: ' + e));
  p.on('dialog', d => d.accept());
  // FH6 Audio onthield de dubbele bank als actieve basis
  await p.goto(BASE + '/engine-workbench.html');
  await p.evaluate(dup => localStorage.setItem('fh6.activeBank', dup), dup);
  await p.reload();
  await p.waitForFunction(() => document.querySelectorAll('#banks .bank').length > 0, null, { timeout: 15000 });
  check('14: Motorgeluid-werkbank heet zo in het Nederlands', (await p.textContent('h1')).includes('Motorgeluid-werkbank') && (await p.title()).includes('Motorgeluid-werkbank'));
  check('14: link terug naar de FH6-hub', await p.locator('a[href="/fh6.html"]').count() === 1);
  let cards = await p.locator('#banks .bank').count();
  check('5: bank met alleen XML standaard verborgen (2 kaarten met samples)', cards === 2, String(cards));
  check('5: teller noemt de bank met alleen XML', /3 banken, waarvan 1 met alleen XML/.test(await p.textContent('#bankTools')), await p.textContent('#bankTools'));
  await p.check('#xmlToggle');
  await p.waitForFunction(() => document.querySelectorAll('#banks .bank').length === 3);
  const xcard = await p.locator('#banks .bank', { hasText: 'G_V8NM_Tst_Stock_1_Eng' }).textContent();
  check('5: kaart zegt "alleen XML (geen samples)" i.p.v. null–null RPM', /alleen XML \(geen samples\)/.test(xcard) && !/null/.test(xcard), xcard);
  check('5: geen vergelijk-vinkje of download bij alleen XML', await p.locator('#banks .bank', { hasText: 'G_V8NM_Tst_Stock_1_Eng' }).locator('input.cmp, a').count() === 0);
  check('5: keuzelijst referentiebank markeert alleen XML', /alleen XML/.test(await p.textContent('#reference')));
  await p.click('text=Dubbele banken opruimen');
  await p.waitForFunction(() => /Opgeruimd/.test(document.getElementById('msg').textContent), null, { timeout: 15000 });
  check('5: opruimen meldt 1 dubbele bank', /Opgeruimd: 1 dubbele bank\(en\)/.test(await p.textContent('#msg')), await p.textContent('#msg'));
  check('5: actieve bank van FH6 Audio wijst naar de bewaarde bank', await p.evaluate(() => localStorage.getItem('fh6.activeBank')) === bid);
  check('5: daarna 2 banken (1 met samples, 1 alleen XML)', /2 banken, waarvan 1 met alleen XML/.test(await p.textContent('#bankTools')), await p.textContent('#bankTools'));
  await p.evaluate(() => localStorage.setItem('ew.showXmlOnly', '0'));

  // ------------------------------------------------------------ punt 8: FH6 Audio op 1400 px, sessie alleen bij een wijziging
  const a = await ctx.newPage();
  a.on('pageerror', e => errors.push('fh6-audio: ' + e));
  await a.goto(BASE + '/fh6-audio.html');
  await a.waitForFunction(() => typeof sessReady !== 'undefined' && sessReady, null, { timeout: 20000 });
  check('5: FH6 Audio kiest de bewaarde bank', await a.evaluate(() => activeId) === bid, await a.evaluate(() => activeId));
  const up = await (await a.request.post(BASE + '/api/uploads', { multipart: { file: { name: path.basename(WAV), mimeType: 'audio/wav', buffer: fs.readFileSync(WAV) } } })).json();
  await a.evaluate(pp => loadSource(pp, pp.split('/').pop(), { kind: 'upload' }), up.path);
  await a.evaluate(() => { const r = recordings[0]; activate(r); const c = r.root.querySelector('#analysisCyl'); c.value = 8; c.dataset.touched = '1'; });
  await a.evaluate(() => detectRegions());
  await a.waitForFunction(() => recordings[0].score && recordings[0].score.roles && !recordings[0].score.quick, null, { timeout: 120000 }).catch(() => {});
  for (const k of ['Idle', 'Acc', 'Dec']) { try { await a.evaluate(k => analyzeSegment(k), k); } catch (e) { } }
  await a.evaluate(() => splitSource());
  await a.evaluate(() => { renderSourceList(); renderMatrix(); renderReady(); });
  await sleep(800);
  const w = await a.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth, document.querySelectorAll('#srcMatrix select').length, cuts.length]);
  check('8: FH6 Audio past op 1400 px met een lange bestandsnaam (bronmatrix + klaar-om-te-bouwen)', w[0] <= w[1] && w[2] >= 3 && w[3] >= 3, JSON.stringify(w));
  await sleep(3500);  // eerste werk mag bewaard worden
  const b = await ctx.newPage();
  const puts = [];
  b.on('request', q => { if (q.method() === 'PUT' && q.url().includes('/api/workbench/session')) puts.push(q.url()); });
  b.on('pageerror', e => errors.push('fh6-audio 2: ' + e));
  await b.goto(BASE + '/fh6-audio.html');
  await b.waitForFunction(() => typeof sessReady !== 'undefined' && sessReady && recordings.length > 0, null, { timeout: 30000 });
  await sleep(1500);
  await b.mouse.click(700, 120);
  await sleep(4500);
  check('8: opnieuw openen zonder wijziging bewaart de sessie niet', puts.length === 0, String(puts.length));
  check('8: ook na herstel past de pagina op 1400 px', await b.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth));
  await b.fill('#buildName', 'G_V8NM_Webronde3_Test_1');
  await sleep(4500);
  check('8: een echte wijziging wordt wel bewaard', puts.length >= 1, String(puts.length));

  // ------------------------------------------------------------ punt 6: Geluid per auto
  const s = await ctx.newPage();
  s.on('pageerror', e => errors.push('fh6-sounds: ' + e));
  await s.goto(BASE + '/fh6-sounds.html');
  await s.waitForFunction(() => /met een mod in mediapc/.test(document.getElementById('info').textContent), null, { timeout: 15000 });
  const info = await s.textContent('#info');
  check('6: mods in mediapc apart geteld', /1 met een mod in mediapc/.test(info) && /0 met een geplande wijziging \(nog niet toegepast\)/.test(info), info);
  await s.waitForFunction(() => document.getElementById('refreshOut') && document.getElementById('refreshOut').textContent.length > 0, null, { timeout: 15000 });
  check('6: bij openen wordt de game-map gecontroleerd (hier zonder bron: nette melding)', /Game-map niet gecontroleerd/.test(await s.textContent('#refreshOut')), await s.textContent('#refreshOut'));
  await s.check('#fMod');
  const rows = await s.locator('#rows tr').count();
  check('6: filter "alleen met mod" toont alleen de auto met een mod', rows === 1 && /TST_Car_20/.test(await s.textContent('#rows')), String(rows));

  // ------------------------------------------------------------ punt 14: hub en oudere pagina's in NL en EN
  const h = await ctx.newPage();
  h.on('pageerror', e => errors.push('fh6: ' + e));
  await h.goto(BASE + '/fh6.html');
  for (const href of ['/engine-workbench.html', '/review.html', '/automod.html', '/audio-library.html'])
    check('14: hub linkt naar ' + href, await h.locator(`a.plugin-card[href="${href}"]`).count() === 1);
  check('14: hub-sectie in het Nederlands', /Meer audiotools \(ouder\)/.test(await h.textContent('body')));
  const NL = { '/review.html': 'Bank nakijken', '/automod.html': 'Auto-mod: zoeken, knippen, bouwen', '/audio-library.html': 'Audiobibliotheek' };
  for (const [u, t] of Object.entries(NL)) {
    const q = await ctx.newPage(); q.on('pageerror', e => errors.push(u + ': ' + e));
    await q.goto(BASE + u); await sleep(600);
    check('14: ' + u + ' Nederlands en met link naar de hub', (await q.textContent('h1')).includes(t) && await q.locator('a[href="/fh6.html"]').count() === 1, await q.textContent('h1'));
    await q.close();
  }
  // Engels
  const en = await browser.newContext({ viewport: { width: 1400, height: 900 } });
  await en.addInitScript(() => localStorage.setItem('modlab-lang', 'en'));
  const EN = { '/engine-workbench.html': ['h1', 'Engine audio workbench'], '/review.html': ['h1', 'Bank review'],
    '/automod.html': ['h1', 'Auto-mod: search, cut, build'], '/audio-library.html': ['button.primary', 'Upload file'],
    '/fh6.html': ['h2.more', 'More audio tools (older)'] };
  for (const [u, [sel, t]] of Object.entries(EN)) {
    const q = await en.newPage(); q.on('pageerror', e => errors.push('EN ' + u + ': ' + e));
    await q.goto(BASE + u); await sleep(900);
    check('14: ' + u + ' in het Engels', (await q.textContent(sel)).includes(t), await q.textContent(sel));
    await q.close();
  }
  const qe = await en.newPage();
  await qe.goto(BASE + '/engine-workbench.html');
  await qe.waitForFunction(() => document.querySelectorAll('#banks .bank').length > 0, null, { timeout: 15000 });
  await sleep(500);
  const tools = await qe.textContent('#bankTools');
  check('5/14: werkbank-knoppen in het Engels', /Clean up duplicate banks/.test(tools) && /2 banks, 1 of them XML only/.test(tools), tools);
  const qs = await en.newPage();
  await qs.goto(BASE + '/fh6-sounds.html');
  await qs.waitForFunction(() => /mediapc/.test(document.getElementById('info').textContent), null, { timeout: 15000 });
  await sleep(800);
  const ie = await qs.textContent('#info');
  check('6/14: Geluid per auto-teller in het Engels', /1 with a mod in mediapc/.test(ie) && /with a planned change/.test(ie) && /scanned/.test(ie), ie);
  check('geen JS-fouten', errors.length === 0, errors.join(' | '));
  await browser.close();
  console.log(fails.length ? fails.length + ' FOUT(EN)' : 'ALLES OK');
  process.exit(fails.length ? 1 : 0);
})().catch(e => { console.error(e); process.exit(1); });
