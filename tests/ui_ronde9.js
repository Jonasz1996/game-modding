// UI-test ronde 9. Draai via: python tests/test_ui_ronde9.py (verwacht MODLAB_URL van een draaiende ModLab).
const { chromium } = require('playwright');
const BASE = process.env.MODLAB_URL;
const fails = [];
const check = (name, ok, extra = '') => { console.log((ok ? 'OK   ' : 'FOUT ') + name + (!ok && extra ? '  (' + extra + ')' : '')); if (!ok) fails.push(name); };

const T0 = 1797200000;
const card = (id, created, extra = {}) => ({ id, op: 'workbench-build', name: 'G_V8NM_Aaa_Mod_1', created, vehicle: 'AAA_Car_20',
  parts: ['Exh'], cyl: 8, peak_db: -3, sources: [], raw: [], rebuilt_from: null, ...extra });
const BUILDS = [   // nieuwste eerst, zoals de server
  card('d4d4d4d4d4d4', T0 + 400, { rebuilt_from: { job: 'b2b2b2b2b2b2', root: 'b2b2b2b2b2b2', how: 'rebuild', changes: [] } }),
  card('c3c3c3c3c3c3', T0 + 300, { rebuilt_from: { job: 'b2b2b2b2b2b2', root: 'a1a1a1a1a1a1', how: 'simulator', changes: ['ingame_opts'] } }),
  card('b2b2b2b2b2b2', T0 + 200, { rebuilt_from: { job: 'a1a1a1a1a1a1', root: 'a1a1a1a1a1a1', how: 'autoaudio', changes: [] } }),
  card('e5e5e5e5e5e5', T0 + 150, { name: 'G_I6TT_Bbb_Mod_1', vehicle: 'BBB_Car_10' }),
  card('f6f6f6f6f6f6', T0 + 120, { name: 'G_I6TT_Bbb_Mod_1', vehicle: 'BBB_Car_10',
    rebuilt_from: { job: '0f0f0f0f0f0f', root: '0f0f0f0f0f0f', how: 'rebuild', changes: ['peak_db', 'dec_db'] } }),
  card('a1a1a1a1a1a1', T0 + 100),
];
const JOB = {
  id: 'abcdefabcdef', code: 'FER_F40_87', state: 'done', step: 'uitleg', steps: ['auto', 'zoeken', 'ophalen', 'knippen', 'basis', 'bouwen', 'controle', 'uitleg'],
  done_steps: ['auto', 'zoeken', 'ophalen', 'knippen', 'basis', 'bouwen', 'controle', 'uitleg'], created: T0, finished: T0 + 600,
  log: [{ t: T0, step: 'auto', nl: 'auto FER_F40_87 opzoeken', en: 'looking up car FER_F40_87' }], ai_used: [], build_job: 'b0b0b0b0b0b0',
  warnings: [{ nl: "'927 HP Ferrari F40' (Acc/Dec) is een variant: mogelijk getuned (927 pk in de titel); er was niets beters, controleer het geluid voor je installeert",
               en: "'927 HP Ferrari F40' (Acc/Dec) is a variant: possibly tuned (927 hp in the title); nothing better was found, check the sound before installing" }],
  summary: { nl: 'Gebouwd voor Ferrari F40. Let op: variant.', en: 'Built for Ferrari F40. Note: variant.' },
  car: { model: 'Ferrari F40', cyl: 8, lines: ['F40'], gen: null, version: null, stock_hp: 478 },
  range: { nl: 'Acc tot 6900 van ~7700 rpm (MaxRPM van de game-bank); daarboven maakt de build de loops uit het hoogste stuk (hoger afgespeeld).',
           en: 'Acc up to 6900 of ~7700 rpm (MaxRPM of the game bank); above that the build makes the loops from the highest piece (played higher).', short: true },
  levels: { nl: 'Eigen geluid op alle uitlaten: Stock, Street, Sport en Race.', en: 'Own sound on every exhaust: Stock, Street, Sport and Race.', race_kept: false },
  dec_fill: { range_before: [3075, 4215], range_after: [2100, 5800], added: [{ title: 'Ferrari F40 downshift', rpm: [2100, 5800], usable: 40 }] },
  high_fill: { top_before: 6400, target: 7700, added: [], not_needed: false },
  cuts: { Acc: { title: 'Ferrari F40 exhaust', start: 10, end: 13, rpm: [1500, 6500], usable: 30, extra: 1 },
          Dec: { title: 'Ferrari F40 exhaust', start: 20, end: 22, rpm: [4215, 3075], usable: 32, extra: 1 },
          Idle: { title: 'Ferrari F40 cold start', start: 6.3, end: 12.3, rpm: 850, measured_rpm: 1250, cold: true, gain: 4, after_start: true } },
  videos: [
    { id: 'tros_______', title: 'Ferrari Testarossa stock exhaust', channel: 'x', total: 0, check: 'weg', reject: 'ander model (geen F40 in de titel)', reject_en: 'another model (no F40 in the title)' },
    { id: 'f40tuned___', title: '927 HP Ferrari F40', channel: 'y', total: 2.9, check: 'variant', version: 'mogelijk getuned (927 pk in de titel)', version_en: 'possibly tuned (927 hp in the title)' },
  ],
  choices: { Idle: 'stuk direct na de startpiek (koude start)' }, opts: { dec_boost: true }, install_plan: { files: [{ rel: 'a' }] },
};

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1400, height: 900 }, locale: 'nl-BE' });
  await ctx.addInitScript(() => { if (!sessionStorage.getItem('r9')) { sessionStorage.setItem('r9', '1'); localStorage.setItem('modlab-lang', 'nl'); } });
  await ctx.route('**/api/workbench/builds', r => r.fulfill({ json: BUILDS }));
  await ctx.route('**/api/autoaudio/jobs/abcdefabcdef', r => r.fulfill({ json: { ...JOB, step_en: {} } }));
  await ctx.route('**/api/autoaudio/jobs', r => r.fulfill({ json: [{ id: JOB.id, code: JOB.code, state: 'done', created: T0, build_job: 'b0b0b0b0b0b0', warn: 1 }] }));
  const errors = [];

  // ------------------------------------------------------------ Bewaarde mods: versies
  const p = await ctx.newPage();
  p.on('pageerror', e => errors.push('fh6-audio: ' + e));
  await p.goto(BASE + '/fh6-audio.html');
  await p.click('.tabs button[data-tab="saved"]');
  await p.waitForFunction(() => document.querySelectorAll('#savedList .savedCard').length >= 6, null, { timeout: 15000 });
  const tree = await p.evaluate(() => [...document.querySelectorAll('#savedList details.savedGroup')].map(g => ({
    title: g.querySelector('summary').textContent,
    tops: [...g.querySelectorAll(':scope > .savedCard')].map(c => ({
      ver: c.querySelector(':scope > .verline') ? c.querySelector(':scope > .verline').textContent : '',
      versions: [...c.querySelectorAll(':scope details.versions > .savedCard')].map(k => k.querySelector('.verline').textContent),
      sum: c.querySelector(':scope details.versions > summary') ? c.querySelector(':scope details.versions > summary').textContent : '' })) })));
  const aaa = tree.find(g => g.title.startsWith('AAA_Car_20')) || { tops: [] };
  check('versies: één kaart voor de oorspronkelijke build, met 3 nieuwere versies eronder', aaa.tops.length === 1 && aaa.tops[0].versions.length === 3,
    JSON.stringify(tree));
  check('versies: groep telt alle builds', aaa.title.includes('4 build(s)'), aaa.title);
  const vs = (aaa.tops[0] || {}).versions || [];
  check('versies: oorspronkelijke = versie 1, nieuwste versie bovenaan (4, 3, 2)', (aaa.tops[0] || {}).ver.includes('versie 1')
    && /versie 4/.test(vs[0] || '') && /versie 3/.test(vs[1] || '') && /versie 2/.test(vs[2] || ''), JSON.stringify(vs));
  check('versies: hoe en wat aangepast', /Audiomod-simulator/.test(vs[1] || '') && /simulatorbijsturing/.test(vs[1] || '')
    && /automatische audiomod \(huidige versie\)/.test(vs[2] || '') && /herbouw/.test(vs[0] || ''), JSON.stringify(vs));
  check('versies: samenvatting "Nieuwere versies (3)"', (aaa.tops[0] || {}).sum === 'Nieuwere versies (3)', (aaa.tops[0] || {}).sum);
  const bbb = tree.find(g => g.title.startsWith('BBB_Car_10')) || { tops: [] };
  check('herbouw waarvan de oorspronkelijke build weg is: apart, met "herbouw van"', bbb.tops.length === 2
    && bbb.tops.some(t => /herbouw van\s*0f0f0f0f0f0f/.test(t.ver) && /piek/.test(t.ver) && /Dec-niveau/.test(t.ver)), JSON.stringify(bbb));
  await p.fill('#savedFilter', 'BBB');
  await p.dispatchEvent('#savedFilter', 'input');
  await p.waitForTimeout(200);
  check('filter werkt nog', await p.locator('#savedList details.savedGroup').count() === 1);
  await p.fill('#savedFilter', '');
  await p.dispatchEvent('#savedFilter', 'input');
  await p.evaluate(() => localStorage.setItem('modlab-lang', 'en'));
  await p.reload();
  await p.click('.tabs button[data-tab="saved"]');
  await p.waitForFunction(() => document.querySelectorAll('#savedList .savedCard').length >= 6, null, { timeout: 15000 });
  await p.waitForTimeout(400);
  const en = await p.textContent('#savedList');
  check('EN: Newer versions / version 2 / changed / rebuild of', /Newer versions \(3\)/.test(en) && /version 2/.test(en) && /changed/.test(en)
    && /rebuild of/.test(en) && /simulator tweaks/.test(en) && /Dec level/.test(en), en.slice(0, 400));
  check('EN: geen Nederlandse versiewoorden', !/Nieuwere versies|versie \d|aangepast|herbouw van/.test(en), en.match(/Nieuwere versies|versie \d|aangepast|herbouw van/));
  await p.evaluate(() => localStorage.setItem('modlab-lang', 'nl'));

  // ------------------------------------------------------------ Automatische audiomod: meldingen en modelcheck
  const q = await ctx.newPage();
  q.on('pageerror', e => errors.push('fh6-autoaudio: ' + e));
  await q.goto(BASE + '/fh6-autoaudio.html?job=abcdefabcdef&code=FER_F40_87');
  await q.waitForFunction(() => document.querySelector('#result') && document.querySelector('#result').textContent.includes('Klaar'), null, { timeout: 15000 });
  const res = await q.textContent('#result');
  check('autoaudio: waarschuwing zichtbaar', await q.locator('#result .warnbox li').count() === 1 && res.includes('is een variant: mogelijk getuned'));
  check('autoaudio: model, fabrieksvermogen', /model F40/.test(res) && /fabriek ~478 pk/.test(res), res.slice(0, 300));
  check('autoaudio: bereik en uitlaten', res.includes('Acc tot 6900 van ~7700 rpm') && res.includes('Eigen geluid op alle uitlaten'));
  check('autoaudio: gas los aangevuld', /4215/.test(res) && /3075/.test(res) && res.includes('Ferrari F40 downshift'), res);
  check('autoaudio: idle na de startpiek', res.includes('direct na de startpiek') && res.includes('1250 rpm gemeten'));
  await q.click('#result details summary');
  const vids = await q.textContent('#result details');
  check('autoaudio: afgewezen video met reden, variant met reden', vids.includes('afgewezen: ander model (geen F40 in de titel)')
    && vids.includes('mogelijk getuned (927 pk in de titel)'), vids);
  check('autoaudio: geschiedenis telt waarschuwingen', (await q.textContent('#hist')).includes('⚠ 1'));
  await q.evaluate(() => localStorage.setItem('modlab-lang', 'en'));
  await q.reload();
  await q.waitForFunction(() => document.querySelector('#result') && /Ready to install/.test(document.querySelector('#result').textContent), null, { timeout: 15000 });
  await q.click('#result details summary');
  const ren = await q.textContent('#result');
  check('autoaudio EN: rejected/possibly tuned/stock hp/range in English', ren.includes('rejected: another model (no F40 in the title)')
    && ren.includes('possibly tuned (927 hp in the title)') && ren.includes('stock ~478 hp') && ren.includes('Acc up to 6900 of ~7700 rpm')
    && ren.includes('is a variant'), ren.slice(0, 600));

  check('geen fouten in de pagina\'s', errors.length === 0, errors.join(' | '));
  await browser.close();
  console.log(fails.length ? `\nFOUT: ${fails.length} controle(s) mislukt` : '\nALLES OK');
  process.exit(fails.length ? 1 : 0);
})().catch(e => { console.error(e); process.exit(1); });
