#!/usr/bin/env python3
"""fh6synth - nieuwe motoraudio maken voor Forza Horizon 6 (EngineSynth).

Commando's:
  build <config.json> [--dry-run] [--out MAP]   bouw zip(s) + xml's volgens config
  analyze <audio> --cyl N --rpm-start R [--rpm-end R]   toon toerentalcurve/granules van een opname
  inspect <motor.zip>                            toon inhoud/formaat van een (Deflate) EngineSynth-zip
  extract <motor.zip> <map>                      pak uit en decodeer alle wav's naar PCM16 (om te beluisteren)
  identify <zip|xml>...                          herken onderdeel: Eng/Exh/Int/Trn/Tbo/DSC/CSC
  synth-test <map> [--cyl 8]                     maak een synthetische testmotor (sweeps + idle) + config
  roundtrip <motor.zip> --cyl N [--out MAP]      herbouw een bestaande motor uit zijn eigen sweeps en vergelijk
  ingame <motor.zip>... --cyl N [--xml X] [--out MAP]   bestaande (eigen) mod-zip in-game klaar maken:
                                                 sweep opnieuw opbouwen, loops zonder herhaling, niveau en klank
                                                 zoals RST (zie ingame.py); optioneel de EngineSynth-xml mee
  zoek <groups.json> [--group ID] [--download-previews]   Freesound-kandidaten (CC0/CC-BY, API-key nodig)
  index --game <game-map> [--out MAP] [--make MER]   auto -> motor-index (CSV/JSON) uit ModularCars (alleen lezen)

Schrijft nooit in de game-map: alles gaat naar --out (standaard ./out).
"""
import argparse
import json
import os
import sys
import wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analysis as an  # noqa: E402
import core  # noqa: E402
import channels  # noqa: E402
import msadpcm  # noqa: E402
import carindex  # noqa: E402
import freesound  # noqa: E402
import ziputil  # noqa: E402
import ingame  # noqa: E402

# Uitvoer naar de game-map of een netwerkshare wordt geweigerd (Linux, Windows en UNC-paden).
_BLOCK = ('forza horizon', 'forzahorizon', '/gvfs/', 'smb-share:', '/mnt/smb', '\\\\')


def _guard(path):
    p = os.path.abspath(os.path.expanduser(str(path)))
    low = p.replace('\\', '/').lower()
    raw = str(path)
    if any(b in low for b in _BLOCK[:5]) or raw.startswith(('\\\\', '//')) or p.startswith('\\\\'):
        sys.exit(f'Weigering: uitvoer naar {p} lijkt de game-map of een netwerkshare. Kies een lokale map '
                 f'en kopieer daarna zelf (met back-up).')
    return p


def write_pcm_wav(path, x, sr=48000):
    with wave.open(path, 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(core.to_int16(x).tobytes())


def _build_channel(ch, ccfg, tpl, common):
    """Bouw één kanaal (zip + EngineSynth-xml). Draait in een apart proces als er meerdere onderdelen zijn."""
    name, cyl, es_dir, out = common['name'], common['cyl'], common['es_dir'], common['out']
    pk = common.get('peak_db')
    if ccfg.get('ingame', True) and pk not in (None, '') and float(pk) != -3.0 \
            and 'target_lufs' not in (ccfg.get('ingame_opts') or {}):
        # in-game afwerking normaliseert niet op piek: peak_db telt als niveauverschuiving t.o.v. de standaard -3
        ccfg['ingame_opts'] = {**(ccfg.get('ingame_opts') or {}), 'target_lufs': ingame.TARGET_LUFS + float(pk) + 3.0}
        print(f'  [{ch}] peak_db {float(pk):g} -> luidste Acc-loop {ccfg["ingame_opts"]["target_lufs"]:.1f} LUFS '
              f'(in-game afwerking)')
    chan = core.Channel(name, ch, ccfg, cyl).build()
    zipname = f'{name}_{ch}'
    if common['dry_run']:
        print(f'  zou schrijven: {zipname}.zip met {len(chan.files) + len(chan.pcm)} bestanden:')
        for n in sorted(list(chan.files) + list(chan.pcm)):
            print('     ', n)
        for n, b in chan.files.items():
            if n.endswith('.txt'):
                print(f'   --- {n}\n     ' + b.decode().replace('\r\n', '\n     '))
    else:
        chan.encode(pk)
        os.makedirs(es_dir, exist_ok=True)
        open(os.path.join(es_dir, zipname + '.zip'), 'wb').write(chan.zip_bytes())
        if common['wav_preview']:
            pv = os.path.join(out, 'preview', zipname)
            os.makedirs(pv, exist_ok=True)
            for n, b in chan.files.items():
                if n.endswith('.wav'):
                    write_pcm_wav(os.path.join(pv, n.replace('_ADPCM.wav', '.wav')), msadpcm.decode(b))
    # xml
    if tpl:
        txt = open(tpl, encoding='utf-8-sig').read()
        txt = core.engine_xml(txt, min_rpm=ccfg.get('min_rpm', chan.idle_rpm), master_volume=ccfg.get('master_volume'))
        if getattr(chan, 'ingame_done', False) and ccfg.get('xml_ingame', common['xml_ingame']):
            # min_rpm: null in de config = MinRPM van de template behouden (zoals engine_xml hierboven)
            txt = ingame.xml_ingame(txt, dec_sweep_lo=chan.dec_sweep_lo,
                                    idle_rpm=ccfg.get('min_rpm', chan.idle_rpm), cylinders=cyl, channel=ch,
                                    layout=ingame.layout_of(name))
            if ccfg.get('master_volume'):
                txt = core.engine_xml(txt, master_volume=ccfg['master_volume'])
        if common['dry_run']:
            print(f'  zou schrijven: {zipname}.xml (template {os.path.basename(tpl)}, MinRPM={chan.idle_rpm})')
        else:
            open(os.path.join(es_dir, zipname + '.xml'), 'w', encoding='utf-8', newline='\r\n').write(txt)
    else:
        print(f'  ! geen template_xml voor {ch}: {zipname}.xml niet gemaakt (game heeft er wel één nodig)')
    return zipname


def _build_channel_captured(ch, ccfg, tpl, common):
    """Zelfde als _build_channel, maar met de uitvoer als tekst (zodat de logs van parallelle onderdelen niet
    door elkaar lopen). Fouten komen terug als tekst + traceback i.p.v. het hele proces te laten vallen."""
    import contextlib
    import io
    import time
    import traceback
    buf, t0 = io.StringIO(), time.time()
    with contextlib.redirect_stdout(buf):
        try:
            zipname, err = _build_channel(ch, ccfg, tpl, common), None
        except BaseException as e:  # noqa: BLE001 - doorgeven aan het hoofdproces
            zipname, err = None, f'{type(e).__name__}: {e}\n' + traceback.format_exc()
    return ch, zipname, buf.getvalue(), round(time.time() - t0, 1), err


def build_workers(n_jobs):
    """Aantal parallelle processen: FH6SYNTH_JOBS (1 = na elkaar), anders min(onderdelen, CPU's)."""
    env = os.environ.get('FH6SYNTH_JOBS', '').strip()
    if env.isdigit() and int(env) >= 1:
        return min(n_jobs, int(env))
    return max(1, min(n_jobs, os.cpu_count() or 1))


def _build_all(jobs, common):
    """Bouw alle kanalen; meerdere onderdelen (Eng/Exh/Int) parallel in aparte processen. Geeft [(kanaal, zipnaam)]
    in de volgorde van de config. Valt terug op na elkaar bouwen als processen niet kunnen starten."""
    nw = build_workers(len(jobs))
    if nw <= 1:
        return [(ch, _build_channel(ch, ccfg, tpl, common)) for ch, ccfg, tpl in jobs]
    import concurrent.futures as cf
    import multiprocessing as mp
    print(f'Onderdelen {", ".join(ch for ch, _c, _t in jobs)} parallel bouwen ({nw} processen) ...', flush=True)
    res = {}
    sys.stdout.flush()
    try:
        ctx = mp.get_context('fork') if 'fork' in mp.get_all_start_methods() else None
        with cf.ProcessPoolExecutor(max_workers=nw, mp_context=ctx) as ex:
            futs = [ex.submit(_build_channel_captured, ch, ccfg, tpl, common) for ch, ccfg, tpl in jobs]
            for f in cf.as_completed(futs):
                ch, zipname, text, secs, err = f.result()
                print(f'--- {ch}: {"klaar" if not err else "MISLUKT"} na {secs:g} s ---', flush=True)
                if text:
                    print(text.rstrip('\n'), flush=True)
                if err:
                    raise RuntimeError(f'onderdeel {ch} mislukt: {err}')
                res[ch] = zipname
    except (OSError, cf.process.BrokenProcessPool) as e:
        print(f'  ! parallel bouwen lukt niet ({type(e).__name__}: {e}); de overige onderdelen na elkaar bouwen', flush=True)
        for ch, ccfg, tpl in jobs:
            if ch not in res:
                res[ch] = _build_channel(ch, ccfg, tpl, common)
    return [(ch, res[ch]) for ch, _c, _t in jobs]


# ----------------------------------------------------------------------------- build
def cmd_build(a):
    cfg = json.load(open(a.config, encoding='utf-8'))
    base_dir = os.path.dirname(os.path.abspath(a.config))
    out = _guard(a.out or os.path.join(base_dir, cfg.get('out', 'out')))

    def rel(p):
        return p if os.path.isabs(p) else os.path.join(base_dir, p)

    name, cyl = cfg['name'], int(cfg['cylinders'])
    es_dir = os.path.join(out, 'mediapc', 'Audio', 'EngineSynth')
    mc_dir = os.path.join(out, 'mediapc', 'Audio', 'ModularCars')
    print(f'Motor {name} ({cyl} cil.) -> {es_dir}{"  [DRY-RUN: niets wordt geschreven]" if a.dry_run else ""}')
    jobs = []
    for ch, ccfg in cfg['channels'].items():
        for k in ('Acc', 'Dec'):
            ccfg[k]['sweep'] = rel(ccfg[k]['sweep'])
            ccfg[k]['loops_from'] = {r: rel(p) for r, p in ccfg[k].get('loops_from', {}).items()}
            for e in ccfg[k].get('extra_sweeps') or []:
                e['sweep'] = rel(e['sweep'])
        if 'Idle' in ccfg:
            ccfg['Idle']['file'] = rel(ccfg['Idle']['file'])
        tpl = ccfg.get('template_xml') or cfg.get('template_xml')
        jobs.append((ch, ccfg, rel(tpl) if tpl else None))
    common = {'name': name, 'cyl': cyl, 'peak_db': cfg.get('peak_db', -3.0), 'xml_ingame': cfg.get('xml_ingame', True),
              'es_dir': es_dir, 'out': out, 'dry_run': bool(a.dry_run), 'wav_preview': bool(getattr(a, 'wav_preview', False))}
    made = dict(_build_all(jobs, common))
    # auto-xml patchen (kopie)
    car = cfg.get('car')
    if car:
        src = rel(car['engine_xml'])
        text = open(src, encoding='utf-8-sig').read()
        chmap = {'Eng': 'Engine', 'Exh': 'Exhaust', 'Int': 'Intake'}
        chans = {chmap[c]: z for c, z in made.items() if c in chmap}
        new = core.patch_car_xml(text, chans, car.get('levels', ['Stock', 'Street', 'Sport', 'Race']), car.get('rpm_scalar'))
        dst = os.path.join(mc_dir, os.path.basename(src))
        if a.dry_run:
            print(f'  zou schrijven: {dst}\n' + new)
        else:
            os.makedirs(mc_dir, exist_ok=True)
            open(dst, 'w', encoding='utf-8', newline='\r\n').write(new)
    if not a.dry_run:
        print(f'Klaar. Kopieer de inhoud van {os.path.join(out, "mediapc")} zelf naar de mediapc-map van de game (eerst back-up!).')


# ----------------------------------------------------------------------------- analyze / inspect / extract
def cmd_analyze(a):
    x = core.load_audio(a.audio, a.start, a.end)
    offs, sc = an.segment(x, a.rpm_start, a.rpm_end, cylinders=a.cyl, verbose=True)
    L = np.diff(offs)
    print(f'{len(L)} granules, methode {an.segment.mode}, onzeker {an.segment.weak}')
    for i in range(0, len(L), max(1, len(L) // 25)):
        print(f'  t={offs[i]/48000:6.2f}s  granule {i:4d}  {L[i]:5d} samples  {an.len_to_rpm(L[i]):6.0f} rpm  ncc {sc[i]:.2f}')


def cmd_inspect(a):
    z = core.read_engine_zip(a.zip)
    for n in z['files']:
        if n.endswith('.wav'):
            w = msadpcm.parse_wav(z['wav'][n]); f = w['fmt']
            print(f'  {n:62} tag={f["tag"]} {f["rate"]}Hz ch={f["channels"]} ba={f["blockalign"]} {w["fact"]/48000:6.2f}s')
        else:
            print(f'  {n}')
    for n, ls in z['txt'].items():
        print(f'--- {n}'); print('   ' + '\n   '.join(ls))
    for n, d in z['dat'].items():
        L = np.diff(d)
        print(f'--- {n}: {len(L)} granules, {an.len_to_rpm(L[0]):.0f} -> {an.len_to_rpm(L[-1]):.0f} rpm')


def cmd_extract(a):
    out = _guard(a.dir)
    os.makedirs(out, exist_ok=True)
    zz = ziputil.open_zip(a.zip)
    names = zz.namelist()
    for n in names:
        base = os.path.basename(n.replace('\\', '/'))
        if not base or base in ('.', '..'):
            continue  # mappen of rare namen: nooit buiten de uitvoermap schrijven
        b = zz.read(n)
        if base.lower().endswith('.wav') and msadpcm.parse_wav(b)['fmt']['tag'] == 2:
            write_pcm_wav(os.path.join(out, base.replace('_ADPCM.wav', '.wav')), msadpcm.decode(b))
        else:
            with open(os.path.join(out, base), 'wb') as f:
                f.write(b)
    print(f'{len(names)} bestanden naar {out} (MS-ADPCM-wav als PCM16)')


# ----------------------------------------------------------------------------- synthetische test
def synth_engine(rpm_curve, cyl, seed=1, sr=48000):
    """Simpele motorsimulatie: per ontsteking een uitstervende resonantie + ruis, per cilinder iets anders."""
    rng = np.random.default_rng(seed)
    n = len(rpm_curve)
    phase = np.cumsum(rpm_curve / 60.0 / sr) * 360.0  # krukasgraden
    fire_deg = 720.0 / cyl
    events = np.floor(phase / fire_deg)
    idx = np.nonzero(np.diff(events) > 0)[0] + 1
    amps = 0.6 + 0.4 * rng.random(cyl)
    t = np.arange(int(0.03 * sr)) / sr
    out = np.zeros(n + len(t))
    modes = [(90, 25), (180, 40), (420, 60), (1100, 120)]
    for j, i in enumerate(idx):
        c = int(events[i]) % cyl
        imp = sum(np.sin(2 * np.pi * f * t + c) * np.exp(-d * t) * (1 / (k + 1)) for k, (f, d) in enumerate(modes))
        out[i:i + len(t)] += amps[c] * imp
    out = out[:n] + 0.05 * rng.standard_normal(n)
    return out / np.max(np.abs(out)) * 20000


def cmd_synth_test(a):
    d = _guard(a.dir)
    os.makedirs(d, exist_ok=True)
    sr = 48000
    def curve(r0, r1, sec):
        t = np.linspace(0, 1, int(sec * sr))
        return r0 + (r1 - r0) * (t ** 1.3)
    sets = {'acc_sweep.wav': curve(1500, 7200, 9), 'dec_sweep.wav': curve(7200, 1300, 10),
            'idle.wav': 850 + 8 * np.sin(np.linspace(0, 20, 6 * sr))}
    for fn, rc in sets.items():
        write_pcm_wav(os.path.join(d, fn), synth_engine(rc, a.cyl, seed=sum(fn.encode())))  # vaste seed: elke run hetzelfde
    cfg = {
        "_beschrijving": "Synthetische testmotor om de keten te testen.",
        "name": "G_V8NM_SynthTest_Race_1", "cylinders": a.cyl, "peak_db": -3.0, "out": "out",
        "template_xml": a.template or "",
        "channels": {"Exh": {
            "Acc": {"sweep": "acc_sweep.wav", "rpm_start": 1500, "rpm_end": 7200, "num_loops": 13},
            "Dec": {"sweep": "dec_sweep.wav", "rpm_start": 7200, "rpm_end": 1300, "num_loops": 13},
            "Idle": {"file": "idle.wav", "rpm": 850, "cycles": 32}}}}
    if not a.template:
        del cfg['template_xml']
    json.dump(cfg, open(os.path.join(d, 'config.json'), 'w'), indent=2)
    print(f'Testopnames + config.json in {d}. Ware curve: Acc 1500->7200, Dec 7200->1300, idle 850 rpm.')


# ----------------------------------------------------------------------------- roundtrip
def cmd_roundtrip(a):
    """Herbouw een bestaande motor uit zijn eigen sweeps/idle (zelfde loop-rpm's en cycli) en vergelijk."""
    out = _guard(a.out)
    src = core.read_engine_zip(a.zip)
    tmp = os.path.join(out, 'rt_input'); os.makedirs(tmp, exist_ok=True)
    zname = os.path.splitext(os.path.basename(a.zip))[0]
    ch = zname.rsplit('_', 1)[1]
    base = zname.rsplit('_', 1)[0]
    cfg_ch = {}
    for key in ('Acc', 'Dec'):
        tname = f'{ch}_{key}_{base}.txt'
        ls = [l for l in src['txt'][tname]]
        gran = ls[1].split(',')
        x = msadpcm.decode(src['wav'][gran[2]])
        p = os.path.join(tmp, f'{key}_sweep.wav'); write_pcm_wav(p, x)
        L = np.diff(src['dat'][gran[1]])
        loops = [l.split(',') for l in ls[2:] if not l.split(',')[2].startswith('Idle')]
        cfg_ch[key] = {'sweep': p, 'rpm_start': round(an.len_to_rpm(L[0]) * 1.08),  # opzettelijk 8% fout
                       'rpm_end': round(an.len_to_rpm(L[-1]) * 0.93),
                       'loops': [int(l[1]) for l in loops], 'cycles': {l[1]: int(l[3]) for l in loops}}
        for l in ls[2:]:
            if l.split(',')[2].startswith('Idle'):
                ip = os.path.join(tmp, 'idle.wav'); write_pcm_wav(ip, msadpcm.decode(src['wav'][l.split(',')[2]]))
                cfg_ch['Idle'] = {'file': ip, 'rpm': int(l.split(',')[1]), 'cycles': int(l.split(',')[3]), 'gain': 1.0}
    chan = core.Channel(base, ch, cfg_ch, a.cyl).build().encode(None)
    zb = chan.zip_bytes()
    os.makedirs(out, exist_ok=True)
    zp = os.path.join(out, zname + '.zip'); open(zp, 'wb').write(zb)
    new = core.read_engine_zip(zp)
    print('\n=== Vergelijking origineel vs herbouwd ===')
    so, sn = set(src['files']), set(new['files'])
    print(f'bestanden: orig {len(so)}, nieuw {len(sn)}, gelijk {len(so & sn)}; alleen orig: {sorted(so - sn)}; alleen nieuw: {sorted(sn - so)}')
    for n in src['txt']:
        same = src['txt'][n] == new['txt'].get(n)
        print(f'{n}: {"IDENTIEK" if same else "VERSCHILLEND"}')
        if not same:
            for o, w in zip(src['txt'][n], new['txt'].get(n, [])):
                if o != w: print(f'   orig: {o}\n   nieuw: {w}')
    for n in src['dat']:
        d0, d1 = src['dat'][n], new['dat'][n]
        L0, L1 = np.diff(d0), np.diff(d1)
        mids = (d0[:-1] + d0[1:]) // 2
        idx = np.clip(np.searchsorted(d1, mids) - 1, 0, len(L1) - 1)
        rel = np.abs(L1[idx] - L0) / L0
        print(f'{n}: granules orig {len(L0)} / nieuw {len(L1)}; lengte (= rpm) afwijking mediaan {np.median(rel)*100:.2f}%, p95 {np.percentile(rel,95)*100:.2f}%; '
              f'totale lengte {d0[-1]} / {d1[-1]}; offset-fase verschilt (startpunt cyclus is vrij)')
    print('loops (samples orig / nieuw):')
    for n in sorted(src['wav']):
        if n.endswith('.wav') and 'Sweep' not in n:
            f0 = msadpcm.parse_wav(src['wav'][n])['fact']; f1 = msadpcm.parse_wav(new['wav'][n])['fact'] if n in new['wav'] else None
            print(f'   {n:32} {f0:7} / {f1}  {"OK" if f0 == f1 else "VERSCHIL"}')
    print(f'herbouwde zip: {zp}')


def _ingame_one(zp, a, es_dir):
    """Een EngineSynth-zip herwerken; geeft het rapport. Fouten met een duidelijke melding als IngameError."""
    src = core.read_engine_zip(zp)
    zname = os.path.splitext(os.path.basename(zp))[0]
    base, _, ch = zname.rpartition('_')
    if ch not in ('Exh', 'Eng', 'Int') or not base:
        raise ingame.IngameError(f'{zname}: naam eindigt niet op _Exh, _Eng of _Int (Tbo/DSC/CSC/Trn worden niet herwerkt)')
    print(f'{zname}:')

    def txt_for(key):
        exact = f'{ch}_{key}_{base}.txt'
        if exact in src['txt']:
            return exact
        for n, ls in src['txt'].items():  # andere schrijfwijze: herken aan de eerste regel
            if ls and ls[0].strip().lower() == f'throttlelevel,{key}'.lower():
                return n
        raise ingame.IngameError(f'{zname}: geen {key}-index (.txt) gevonden; bestanden: {sorted(src["txt"])}')

    def wav(fn):
        if fn not in src['wav']:
            raise ingame.IngameError(f'{zname}: {fn} staat in de index maar niet in de zip')
        return msadpcm.decode(src['wav'][fn]).astype(np.float64)

    groups, idle, txt_lines = {}, None, {}
    for key in ('Acc', 'Dec'):
        tname = txt_for(key)
        ls = src['txt'][tname]
        gran = next((l.split(',') for l in ls if l.startswith('Granular,')), None)
        if not gran or len(gran) < 3 or gran[1] not in src['dat']:
            raise ingame.IngameError(f'{zname}: {tname} heeft geen bruikbare Granular-regel (sweep + .dat)')
        x = wav(gran[2])
        offs = src['dat'][gran[1]]
        loops = []
        for l in ls:
            f = l.split(',')
            if f[0] != 'Loop' or len(f) < 4:
                continue
            if f[2].startswith('Idle'):
                iy = wav(f[2])
                idle = {'y': iy - iy.mean(), 'rpm': int(f[1]), 'cycles': int(f[3]), 'fn': f[2], 'rel_db': a.idle_db}
                continue
            loops.append((int(f[1]), int(f[3]), f[2]))
        if not loops:
            raise ingame.IngameError(f'{zname}: {tname} bevat geen loops')
        # bestaande loops als extra bronmateriaal (elke cyclus = een granule op het juiste toerental)
        extra = []
        for r, c, fn in loops:
            ly = wav(fn)
            if len(ly) > c * 32:
                extra.append((ly - ly.mean(), np.round(np.arange(c + 1) * (len(ly) / c)).astype(np.int64)))
        groups[key] = {'x': x - x.mean(), 'offs': offs, 'loops': [(r, c) for r, c, _ in loops], 'names': loops,
                       'gran': gran, 'extra': extra}
        txt_lines[key] = (tname, ls)
    res = ingame.finish(ch, groups, idle, cyl=a.cyl)
    files = {}
    for key in ('Acc', 'Dec'):
        r, g = res[key], groups[key]
        datn, wavn = g['gran'][1], g['gran'][2]
        files[datn] = ('\r\n'.join(str(int(v)) for v in r['dat']) + '\r\n').encode()
        files[wavn] = msadpcm.encode(core.to_int16(r['sweep']))
        ls = [f'ThrottleLevel,{key}', f'Granular,{datn},{wavn}']
        for (rpm, cyc, y, *_), (_, _, fn) in zip(r['loops'], g['names']):
            files[fn] = msadpcm.encode(core.to_int16(y))
            ls.append(f'Loop,{rpm},{fn},{cyc}')
        if key == 'Dec' and idle is not None:
            files[idle['fn']] = msadpcm.encode(core.to_int16(res['idle']))
            ls.append(f"Loop,{idle['rpm']},{idle['fn']},{idle['cycles']}")
        files[txt_lines[key][0]] = ('\r\n'.join(ls) + '\r\n').encode()
    missing = set(src['files']) - set(files)
    if missing:
        print(f'  ! niet herwerkt (ongewijzigd overgenomen): {sorted(missing)}')
        z = ziputil.open_zip(zp)
        for n in missing:
            files[n] = z.read(n)
    open(os.path.join(es_dir, zname + '.zip'), 'wb').write(core.make_zip(files))
    xml = None
    for cand in (a.xml or []):
        if os.path.basename(cand).lower() == (zname + '.xml').lower():
            xml = cand
    if xml is None and os.path.isfile(os.path.splitext(zp)[0] + '.xml'):
        xml = os.path.splitext(zp)[0] + '.xml'
    if xml and not a.keep_xml:
        t = open(xml, encoding='utf-8-sig').read()
        t = ingame.xml_ingame(t, dec_sweep_lo=res['Dec']['rpms'][0], idle_rpm=idle['rpm'] if idle else None,
                              cylinders=a.cyl, channel=ch, layout=ingame.layout_of(zname))
        open(os.path.join(es_dir, zname + '.xml'), 'w', encoding='utf-8', newline='\r\n').write(t)
        print(f'  xml aangepast: {os.path.basename(xml)}')
    return zname, res['report']


def cmd_ingame(a):
    """Herwerk bestaande EngineSynth-zips met de in-game afwerking (bron = hun eigen sweeps)."""
    out = _guard(a.out)
    es_dir = os.path.join(out, 'mediapc', 'Audio', 'EngineSynth')
    os.makedirs(es_dir, exist_ok=True)
    summary, failed = {}, []
    for zp in a.zip:
        try:
            zname, rep = _ingame_one(zp, a, es_dir)
            summary[zname] = rep
        except (ingame.IngameError, ziputil.EncryptedGameZip) as e:
            print(f'  ! overgeslagen: {os.path.basename(zp)}: {e}')
            failed.append(os.path.basename(zp))
    json.dump(summary, open(os.path.join(out, 'ingame_rapport.json'), 'w'), indent=1, default=str)
    print(f'Klaar: {es_dir} (+ ingame_rapport.json). Meet na met refcompare.py; kopieer zelf naar de game (eerst back-up).')
    if failed:
        sys.exit(f'Fout: {len(failed)} zip(s) niet herwerkt: {", ".join(failed)}')


def cmd_identify(a):
    """Herken welk onderdeel (Eng/Exh/Int/Trn/Tbo/DSC/CSC) een zip, kanaal-xml of auto-xml is."""
    for path in a.files:
        kind, r = channels.identify_file(path)
        print(f'=== {os.path.basename(path)}: {kind or "onbekend"}')
        if kind == 'zip':
            if r['channel']:
                t = channels.CHANNEL_TYPES[r['channel']]
                print(f"  onderdeel : {r['channel']} ({r['label']}), motor {r['base']}, auto-xml kanaal {t['car_channel']} ({t['car_mode']})")
                print(f"  Acc-loops : {len(r['loops']['Acc'])}  {r['loops']['Acc'][:1]}..{r['loops']['Acc'][-1:]} rpm")
                print(f"  Dec-loops : {len(r['loops']['Dec'])}  {r['loops']['Dec'][:1]}..{r['loops']['Dec'][-1:]} rpm")
                print(f"  idle      : {r['idle_rpm']}   EngineLoop: {r['engine_loop_rpm']}   sweeps: {len(r['sweeps'])}")
                print(f"  bouwen    : {'ja' if r['build_supported'] else 'nog niet (alleen herkenning)'}")
            for w in r['warnings']:
                print(f'  ! {w}')
        elif kind == 'kanaal-xml':
            print(f"  type      : {r['kind']}   {'; '.join(r['evidence'])}")
            print(f"  MinRPM {r.get('MinRPM')}  MaxRPM {r.get('MaxRPM')}  MasterVolume {r.get('MasterVolume')}  factor {r.get('ControlValueFactor')}")
            if 'throttle_off_vol' in r:
                print(f"  gas dicht {r['throttle_off_vol']:.3f}  vol gas {r['throttle_full_vol']:.3f}  "
                      f"NormEngineRPM bij idle {r.get('norm_rpm_at_idle_vol', '-')}")
        elif kind == 'car-xml':
            for c in r['channels']:
                what = (', '.join(f'{k}={v}' for k, v in c['levels'].items()) if c['levels']
                        else (f"Profile={c['profile']}" if c['profile'] else '-'))
                print(f"  {c['name']:13} {str(c['code'] or ''):4} {c['state']:15} {what}")
            print(f"  RPMScalar {r['rpm_scalar']}   Properties: {len(r['properties'])}")
        else:
            print('  ' + '; '.join(r.get('warnings', [])))


def cmd_index(a):
    """Leest (alleen lezen) alle <AUTO>-Engine.xml in media en mediapc en schrijft een index."""
    out = _guard(a.out)
    cars = carindex.build_index(a.game)
    jp, cp = carindex.write_index(cars, out)
    flt = [c for c in cars if not a.make or c['make_code'].upper() == a.make.upper()]
    print(f'{len(cars)} auto\'s geïndexeerd -> {cp} en {jp}')
    for c in flt if a.make else []:
        print(f"  {c['code']:28} [{c['source']}{', RST' if c['rst_mod'] else ''}] Eng={c['Engine_Stock']}  Exh={c['Exhaust_Stock']}  Int={c['Intake_Stock']}")


def cmd_zoek(a):
    """Zoek per motorgroep kandidaat-opnames op Freesound (CC0/CC-BY)."""
    key = freesound.api_key()
    if not key:
        sys.exit('Geen Freesound API-key. Maak er gratis een aan op https://freesound.org/apiv2/apply en zet hem in\n'
                 '  ~/.config/fh6synth/freesound_key   (of omgevingsvariabele FREESOUND_API_KEY).')
    groups = json.load(open(a.groups, encoding='utf-8'))['groups']
    if a.group:
        groups = [g for g in groups if g['id'] in a.group]
    out = _guard(a.out); os.makedirs(out, exist_ok=True)
    md = ['# Freesound-kandidaten (alleen CC0 / CC-BY)', '']
    rows = []
    for g in groups:
        print(f"[{g['id']}] {g['engine']}")
        res = freesound.search_group(g, key)[:a.top]
        md += [f"## {g['id']}: {g['engine']}", f"Auto's: {', '.join(g['cars'])}", '',
               '| score | id | naam | licentie | auteur | duur | Hz | zoekterm | url |', '|---|---|---|---|---|---|---|---|---|']
        for s in res:
            lic = freesound.license_short(s['license'])
            md.append(f"| {s['_score']} | {s['id']} | {s['name'].replace('|', '/')} | {lic} | {s['username']} | "
                      f"{s['duration']:.1f}s | {s.get('samplerate')} | {s['_query']}{' (generiek)' if s.get('_generic') else ''} | {s['url']} |")
            rows.append({'group': g['id'], 'id': s['id'], 'name': s['name'], 'license': lic, 'license_url': s['license'],
                         'author': s['username'], 'duration': s['duration'], 'samplerate': s.get('samplerate'),
                         'url': s['url'], 'score': s['_score'], 'query': s['_query'], 'generic': s.get('_generic', False)})
            if a.download_previews:
                fn = freesound.download_preview(s, key, os.path.join(out, 'previews', g['id']))
                print(f'   preview: {fn}')
        md.append('')
        print(f'   {len(res)} kandidaten')
    open(os.path.join(out, 'kandidaten.md'), 'w', encoding='utf-8').write('\n'.join(md))
    json.dump(rows, open(os.path.join(out, 'kandidaten.json'), 'w', encoding='utf-8'), indent=1)
    print(f"-> {os.path.join(out, 'kandidaten.md')}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest='cmd', required=True)
    b = s.add_parser('build'); b.add_argument('config'); b.add_argument('--dry-run', action='store_true')
    b.add_argument('--out'); b.add_argument('--wav-preview', action='store_true', help='ook PCM-wav\'s om te beluisteren')
    b.set_defaults(f=cmd_build)
    c = s.add_parser('analyze'); c.add_argument('audio'); c.add_argument('--cyl', type=float, required=True)
    c.add_argument('--rpm-start', type=float, required=True); c.add_argument('--rpm-end', type=float)
    c.add_argument('--start', type=float); c.add_argument('--end', type=float); c.set_defaults(f=cmd_analyze)
    i = s.add_parser('inspect'); i.add_argument('zip'); i.set_defaults(f=cmd_inspect)
    e = s.add_parser('extract'); e.add_argument('zip'); e.add_argument('dir'); e.set_defaults(f=cmd_extract)
    t = s.add_parser('synth-test'); t.add_argument('dir'); t.add_argument('--cyl', type=int, default=8)
    t.add_argument('--template'); t.set_defaults(f=cmd_synth_test)
    r = s.add_parser('roundtrip'); r.add_argument('zip'); r.add_argument('--cyl', type=float, required=True)
    r.add_argument('--out', default='out/roundtrip'); r.set_defaults(f=cmd_roundtrip)
    g = s.add_parser('ingame'); g.add_argument('zip', nargs='+'); g.add_argument('--cyl', type=int, required=True)
    g.add_argument('--out', default='out/ingame'); g.add_argument('--xml', nargs='*', help="EngineSynth-xml('s) met dezelfde naam")
    g.add_argument('--keep-xml', action='store_true', help='xml niet aanpassen')
    g.add_argument('--idle-db', type=float, help='idle t.o.v. laagste Acc-loop (standaard RST-mediaan per kanaal)')
    g.set_defaults(f=cmd_ingame)
    d = s.add_parser('identify'); d.add_argument('files', nargs='+', help='zip, kanaal-xml of auto-xml')
    d.set_defaults(f=cmd_identify)
    x = s.add_parser('index'); x.add_argument('--game', required=True, help='game-map (alleen gelezen)')
    x.add_argument('--out', default='index'); x.add_argument('--make', help='bv. MER: toon alleen dit merk')
    x.set_defaults(f=cmd_index)
    z = s.add_parser('zoek'); z.add_argument('groups', help='json met motorgroepen (bv. mercedes/groups.json)')
    z.add_argument('--out', default='kandidaten'); z.add_argument('--group', nargs='*', help='alleen deze groep-id(s)')
    z.add_argument('--top', type=int, default=15)
    z.add_argument('--download-previews', action='store_true', help='hq-mp3-previews downloaden (128 kbps)')
    z.set_defaults(f=cmd_zoek)
    a = p.parse_args()
    try:
        a.f(a)
    except (ziputil.EncryptedGameZip, ingame.IngameError) as e:
        sys.exit(f'Fout: {e}')


if __name__ == '__main__':
    main()
