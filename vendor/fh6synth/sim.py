"""Stap 7 (optioneel): EngineSynth-bank offline afspelen, vergelijken met de echte opname en bijsturen.

De game-engine zelf is niet beschikbaar; dit is een benadering op basis van FORMAT.md en de kanaal-xml:
  * boven MinRPM speelt de granular-sweep: per motorcyclus de granule met het dichtste toerental
    (rpm = 5 760 000 / lengte), exact op lengte gezet, met een kleine willekeurige wandeling (GranularHoldWalk) en
    een crossfade van GranuleXFade x cycluslengte; Acc en Dec mengen volgens het gas;
  * rond MinRPM de idle-loop (afgespeeld met de rpm-verhouding), met een overgang over RPMBufferZone;
  * VolumeCurves Throttle en NormEngineRPM, MasterVolume;
  * RPMSmoothing als eerste-orde-afvlakking van het toerental (aanname: tijdconstante in ms).
Controle (13/12/2026, 2JZ RST-bank): rpmtrack.curve2 vindt in de render het opgelegde toerental terug
(vlakke sweep 100 % binnen 3 %, rit met schakelen 92,5 %).

Vergelijken gebeurt per toerentalvak (500 rpm) en per stand (Acc / Dec / Idle), zodat opname en render niet in de
tijd gelijk hoeven te lopen:
  * niveau (dB) relatief t.o.v. Acc: helling over het toerental, Dec t.o.v. Acc, idle t.o.v. Acc;
  * klank: 1/3-octaafprofiel 100 Hz-8 kHz, genormaliseerd per vak;
  * orde-spectrum: amplitude van motororde 0,5..12 (stap 0,5) t.o.v. de sterkste orde, per vak.
Bijsturen: coördinaatzoeker over klankhelling Acc/Dec, Dec-niveau, idle-niveau en niveau-helling, binnen grenzen die
in het RST-bereik blijven. Alles wordt op de gedecodeerde bank in het geheugen toegepast (snel); het resultaat wordt
vertaald naar herbouw-instellingen (gain_db, idle, ingame_opts tilt_extra/slope_extra) en de herbouw wordt opnieuw
gemeten. Leest alleen; schrijft niets in de game.
"""
from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
import zipfile

import numpy as np
import msadpcm

SR = 48000
K = 120 * SR
RPM_BIN = 500
ORDERS = np.arange(0.5, 12.01, 0.5)
BANDS = np.array([100 * 2 ** (i / 3) for i in range(19)])          # 100 Hz .. 6,4 kHz (1/3 oct)
# zoekruimte: naam -> (min, max, startstap)
KNOBS = {'tilt_acc': (-2.5, 2.5, 1.0), 'tilt_dec': (-2.5, 2.5, 1.0), 'dec_db': (-6.0, 6.0, 2.0),
         'idle_db': (-8.0, 8.0, 2.0), 'slope': (-1.0, 1.0, 0.5)}
WEIGHTS = {'level': 1.0, 'tone': 1.0, 'orders': 0.8}
SCALES = {'level': 4.0, 'tone': 4.0, 'orders': 8.0}               # dB-afwijking waarbij de deelscore 37 is


# ----------------------------------------------------------------------------- bank
def _curve(el):
    pts = sorted((float(p.get('Key')), float(p.get('Value'))) for p in el.findall('Point')) if el is not None else []
    return pts or [(0.0, 1.0), (1.0, 1.0)]


def read_xml(text):
    """Kanaal-xml -> dict met de instellingen die de emulator gebruikt (ontbrekend = RST-standaard)."""
    out = {'min_rpm': None, 'max_rpm': None, 'xfade': 0.05, 'buffer': 500.0, 'smooth': 10.0, 'master': 1.0,
           'walk': 2, 'vol_thr': [(0, 1.0), (1, 1.0)], 'vol_rpm': [(0, 1.0), (1, 1.0)]}
    if not text:
        return out
    try:
        root = ET.fromstring(text if isinstance(text, str) else text.decode('utf-8', 'replace'))
    except ET.ParseError:
        return out
    ch = root.find('Channel')
    if ch is not None:
        def f(k, d):
            try:
                return float(ch.get(k)) if ch.get(k) not in (None, '') else d
            except ValueError:
                return d
        out.update(min_rpm=f('MinRPM', None), max_rpm=f('MaxRPM', None), xfade=f('GranuleXFade', 0.05),
                   buffer=f('RPMBufferZone', 500.0), smooth=f('RPMSmoothing', 10.0), master=f('MasterVolume', 1.0),
                   walk=int(f('GranularHoldWalkHalfLength', 2)))
    for vc in root.iter('VolumeCurve'):
        if vc.get('InputType') == 'Throttle':
            out['vol_thr'] = _curve(vc)
        elif vc.get('InputType') == 'NormEngineRPM':
            out['vol_rpm'] = _curve(vc)
    return out


def load_bank(zip_path, xml_text=None):
    """EngineSynth-zip -> {'gran': {'Acc': [(pcm, rpm)], 'Dec': [...]}, 'idle': (pcm, rpm), 'xml': {...}}."""
    z = zipfile.ZipFile(zip_path)
    names = z.namelist()
    bank = {'gran': {}, 'loops': {'Acc': [], 'Dec': []}, 'idle': None, 'xml': read_xml(xml_text)}
    for lvl in ('Acc', 'Dec'):
        txt = [n for n in names if re.match(rf'^[A-Za-z]+_{lvl}_.*\.txt$', n)]
        if not txt:
            raise ValueError(f'geen {lvl}-index in {zip_path}')
        for line in z.read(txt[0]).decode('ascii', 'replace').splitlines():
            p = line.strip().split(',')
            if p[0] == 'Granular' and len(p) >= 3:
                offs = [int(v) for v in z.read(p[1]).decode().split()]
                pcm = msadpcm.decode(z.read(p[2])).astype(np.float32) / 32768
                bank['gran'][lvl] = [(pcm[a:b], K / (b - a)) for a, b in zip(offs[:-1], offs[1:]) if b - a > 16]
            elif p[0] == 'Loop' and len(p) >= 3:
                pcm = msadpcm.decode(z.read(p[2])).astype(np.float32) / 32768
                if p[2].startswith('Idle'):
                    bank['idle'] = (pcm, float(p[1]))
                else:
                    bank['loops'][lvl].append((pcm, float(p[1])))
    if bank['idle'] is None and bank['loops']['Dec']:
        bank['idle'] = min(bank['loops']['Dec'], key=lambda x: x[1])   # RST: laagste Dec-loop = stationair
    if not bank['gran'].get('Acc') or not bank['gran'].get('Dec'):
        raise ValueError('bank zonder Acc- of Dec-sweep')
    if bank['xml']['min_rpm'] is None:
        bank['xml']['min_rpm'] = bank['idle'][1] if bank['idle'] else min(r for _, r in bank['gran']['Dec'])
    bank['rpm'] = {k: np.array([r for _, r in v]) for k, v in bank['gran'].items()}
    return bank


# ----------------------------------------------------------------------------- filters
def tone_gain(n, tilt_db_oct):
    """Helling in dB/oct (scharnier 1 kHz, alleen 100 Hz-8 kHz, daarbuiten vlak), als gain per rfft-bin."""
    f = np.fft.rfftfreq(n, 1 / SR)
    fc = np.clip(np.maximum(f, 1e-3), 100, 8000)
    return 10 ** (tilt_db_oct * np.log2(fc / 1000) / 20)


def apply_tilt(y, tilt):
    if abs(tilt) < 1e-3 or len(y) < 64:
        return y
    n = len(y)
    return np.fft.irfft(np.fft.rfft(y) * tone_gain(n, tilt), n).astype(np.float32)


# ----------------------------------------------------------------------------- emulator
def _interp_curve(pts, x):
    k, v = zip(*pts)
    return float(np.interp(x, k, v))


def render(bank, t_ctl, rpm_ctl, thr_ctl, adj=None, seed=0):
    """Speel de bank af over een traject (t in s, rpm, gas 0..1). Geeft (y, info) met y float32 op 48 kHz.

    adj: bijsturing {'tilt_acc', 'tilt_dec', 'dec_db', 'idle_db', 'slope'} (zie KNOBS); niveau en helling worden per
    stroom (Acc/Dec/Idle) toegepast, klankhelling op de stromen afzonderlijk."""
    adj = adj or {}
    x = bank['xml']
    rng = np.random.default_rng(seed)
    t_ctl, rpm_ctl, thr_ctl = (np.asarray(a, float) for a in (t_ctl, rpm_ctl, thr_ctl))
    dur = float(t_ctl[-1])
    n_out = int(dur * SR)
    streams = {k: np.zeros(n_out + SR, np.float32) for k in ('Acc', 'Dec', 'Idle')}
    min_rpm, max_rpm = float(x['min_rpm']), float(x['max_rpm'] or max(bank['rpm']['Acc'].max(), bank['rpm']['Dec'].max()))
    # idle-loop tot MinRPM, daarboven overvloeien naar de granules tot de laagste granule (of MinRPM + buffer)
    g_lo = max(min(bank['rpm']['Acc'].min(), bank['rpm']['Dec'].min()), min_rpm + 50.0)
    g_lo = min(g_lo, min_rpm + max(100.0, float(x['buffer'])))
    tau = max(1.0, float(x['smooth'])) / 1000.0
    walk = max(0, int(x['walk']))
    idle_pcm, idle_rpm = bank['idle'] if bank['idle'] else (None, min_rpm)
    ipos, pos, r_s = 0.0, 0, float(rpm_ctl[0])
    slope = float(adj.get('slope', 0.0))
    ref_k = (min_rpm + max_rpm) / 2000.0
    while pos < n_out:
        tt = pos / SR
        r_t = float(np.interp(tt, t_ctl, rpm_ctl))
        th = float(np.clip(np.interp(tt, t_ctl, thr_ctl), 0, 1))
        n0 = int(round(K / max(r_s, 200.0)))
        # afvlakking: RPMSmoothing opgevat als tijdconstante in ms (aanname; RST gebruikt 10 -> nauwelijks vertraging)
        r_s += (1 - math.exp(-(n0 / SR) / tau)) * (r_t - r_s)
        r = r_s
        n0 = int(round(K / max(r, 200.0)))
        xf = max(8, int(x['xfade'] * n0))
        n = n0 + xf
        w_idle = float(np.clip((g_lo - r) / max(50.0, g_lo - min_rpm), 0, 1)) if idle_pcm is not None else 0.0
        vol = _interp_curve(x['vol_thr'], th) * _interp_curve(x['vol_rpm'], (r - min_rpm) / max(1.0, max_rpm - min_rpm))
        vol *= float(x['master']) * 10 ** (slope * (r / 1000.0 - ref_k) / 20)
        ramp = np.linspace(0, 1, xf, dtype=np.float32)
        for key, w in (('Acc', th * (1 - w_idle)), ('Dec', (1 - th) * (1 - w_idle)), ('Idle', w_idle)):
            if w < 1e-3:
                continue
            if key == 'Idle':
                step = r / idle_rpm
                idx = (ipos + np.arange(n) * step) % len(idle_pcm)
                seg = np.interp(idx, np.arange(len(idle_pcm)), idle_pcm).astype(np.float32)
                g = 10 ** (adj.get('idle_db', 0.0) / 20)
            else:
                rr = bank['rpm'][key]
                i = int(np.argmin(np.abs(rr - r)))
                if walk:
                    i = int(np.clip(i + rng.integers(-walk, walk + 1), 0, len(rr) - 1))
                src = bank['gran'][key][i][0]   # granule ligt al dicht bij r: lineair herbemonsteren volstaat
                gpcm = np.interp(np.arange(n0) * (len(src) / n0), np.arange(len(src)), src).astype(np.float32)
                seg = np.concatenate([gpcm, gpcm[:xf]])
                g = 10 ** (adj.get('dec_db', 0.0) / 20) if key == 'Dec' else 1.0
            seg = seg * (w * vol * g)
            s = streams[key]
            if pos >= xf:
                s[pos - xf:pos] = s[pos - xf:pos] * (1 - ramp) + seg[:xf] * ramp
                s[pos:pos + n - xf] += seg[xf:]
            else:
                s[pos:pos + n] += seg
        if idle_pcm is not None:
            ipos = (ipos + n0 * r / idle_rpm) % len(idle_pcm)
        pos += n0
    y = (apply_tilt(streams['Acc'][:n_out], adj.get('tilt_acc', 0.0))
         + apply_tilt(streams['Dec'][:n_out], adj.get('tilt_dec', 0.0))
         + apply_tilt(streams['Idle'][:n_out], adj.get('tilt_dec', 0.0)))
    return y.astype(np.float32)


# ----------------------------------------------------------------------------- kenmerken
def features(y, t_ctl, rpm_ctl, mode, frame=4096, hop=2048):
    """Kenmerken per (stand, toerentalvak). mode: 'Acc' | 'Dec' | 'Idle' (vast per stuk) of array per t_ctl."""
    y = np.asarray(y, np.float32)
    if len(y) < frame:
        return {}
    win = np.hanning(frame).astype(np.float32)
    f = np.fft.rfftfreq(frame, 1 / SR)
    edges = [(b / 2 ** (1 / 6), b * 2 ** (1 / 6)) for b in BANDS]
    band_idx = [(np.searchsorted(f, lo), max(np.searchsorted(f, lo) + 1, np.searchsorted(f, hi))) for lo, hi in edges]
    acc = {}
    for st in range(0, len(y) - frame, hop):
        tc = (st + frame / 2) / SR
        r = float(np.interp(tc, t_ctl, rpm_ctl))
        m = mode if isinstance(mode, str) else ('Acc', 'Dec', 'Idle')[int(np.interp(tc, t_ctl, mode) + 0.5)]
        seg = y[st:st + frame]
        rms = float(np.sqrt(np.mean(seg ** 2)))
        if rms < 1e-5 or r < 300:
            continue
        S = np.abs(np.fft.rfft(seg * win)) + 1e-9
        P = S ** 2
        bands = np.array([10 * np.log10(P[a:b].sum() + 1e-12) for a, b in band_idx])
        f_rot = r / 60.0
        ords = []
        for o in ORDERS:
            k = o * f_rot * frame / SR
            k0 = int(round(k))
            if k0 + 2 >= len(S):
                ords.append(np.nan)
                continue
            ords.append(20 * np.log10(S[max(1, k0 - 1):k0 + 2].max()))
        key = (m, int(r // RPM_BIN) * RPM_BIN)
        d = acc.setdefault(key, {'n': 0, 'level': 0.0, 'bands': np.zeros(len(BANDS)), 'orders': np.zeros(len(ORDERS))})
        d['n'] += 1
        d['level'] += 20 * np.log10(rms)
        d['bands'] += bands
        d['orders'] += np.nan_to_num(np.asarray(ords), nan=-120.0)
    out = {}
    for key, d in acc.items():
        if d['n'] < 2:
            continue
        out[key] = {'n': d['n'], 'level': d['level'] / d['n'], 'bands': d['bands'] / d['n'], 'orders': d['orders'] / d['n']}
    return out


def merge_features(parts):
    """Kenmerken van meerdere stukken samenvoegen (gewogen gemiddelde per vak)."""
    out = {}
    for p in parts:
        for key, d in p.items():
            o = out.get(key)
            if o is None:
                out[key] = {k: (v.copy() if isinstance(v, np.ndarray) else v) for k, v in d.items()}
                continue
            n = o['n'] + d['n']
            for k in ('level', 'bands', 'orders'):
                o[k] = (o[k] * o['n'] + d[k] * d['n']) / n
            o['n'] = n
    return out


def _norm(v):
    return v - np.mean(v)


def compare(ref, sim):
    """Afstanden (dB) tussen opname en render per onderdeel + score 0-100. Niveau is relatief (offset op Acc)."""
    common = [k for k in ref if k in sim]
    if not common:
        return {'score': 0.0, 'bins': 0, 'detail': {}, 'note': 'geen gemeenschappelijke toerentalvakken'}
    acc = [k for k in common if k[0] == 'Acc'] or common
    off = float(np.median([sim[k]['level'] - ref[k]['level'] for k in acc]))
    det = {}
    for k in common:
        r, s = ref[k], sim[k]
        w = min(r['n'], s['n'])
        lv = abs((s['level'] - off) - r['level'])
        tn = float(np.mean(np.abs(_norm(s['bands']) - _norm(r['bands']))))
        ro = np.maximum(r['orders'] - r['orders'].max(), -40)
        so = np.maximum(s['orders'] - s['orders'].max(), -40)
        od = float(np.mean(np.abs(so - ro)))
        det[k] = {'w': w, 'level': lv, 'tone': tn, 'orders': od,
                  'level_signed': (s['level'] - off) - r['level'],
                  'tilt_diff': float(np.polyfit(np.log2(BANDS / 1000), _norm(s['bands']) - _norm(r['bands']), 1)[0])}
    tot = {}
    for part in ('level', 'tone', 'orders'):
        ws = sum(d['w'] for d in det.values())
        tot[part] = sum(d[part] * d['w'] for d in det.values()) / ws
    sub = {p: 100 * math.exp(-tot[p] / SCALES[p]) for p in tot}
    score = sum(sub[p] * WEIGHTS[p] for p in sub) / sum(WEIGHTS.values())
    by_mode = {}
    for m in ('Acc', 'Dec', 'Idle'):
        ks = [k for k in det if k[0] == m]
        if ks:
            ws = sum(det[k]['w'] for k in ks)
            by_mode[m] = {p: round(sum(det[k][p] * det[k]['w'] for k in ks) / ws, 2)
                          for p in ('level', 'tone', 'orders', 'level_signed', 'tilt_diff')}
    return {'score': round(score, 1), 'sub': {p: round(v, 1) for p, v in sub.items()},
            'dist_db': {p: round(v, 2) for p, v in tot.items()}, 'by_mode': by_mode, 'bins': len(common)}


# ----------------------------------------------------------------------------- referentie
def track_segment(y, cyl, rpm_lo, rpm_hi, engine='petrol', tracker=None):
    """Toerental over de tijd van een opnamestuk. Valt terug op een rechte lijn als de herkenning onzeker is."""
    n = len(y)
    dur = n / SR
    lin_t = np.array([0.0, dur])
    lin_r = np.array([float(rpm_lo), float(rpm_hi)])
    if tracker is not None:
        try:
            c = tracker(y, cyl, engine, max(rpm_lo, rpm_hi) * 1.15)
            t = np.asarray(c['times'], float)
            r = np.asarray(c['rpms'], float)
            lo, hi = min(rpm_lo, rpm_hi) * 0.8, max(rpm_lo, rpm_hi) * 1.2
            ok = np.isfinite(r) & (r > lo) & (r < hi)
            if ok.sum() >= max(5, 0.6 * len(r)):
                lin = np.interp(t, lin_t, lin_r)
                r = np.where(ok, r, lin)
                return np.concatenate([[0.0], t, [dur]]), np.concatenate([[r[0]], r, [r[-1]]]), 'herkend'
        except Exception:  # noqa: BLE001 - herkenning mag nooit de vergelijking breken
            pass
    return lin_t, lin_r, 'lineair'


def reference(segments, cyl, engine='petrol', tracker=None):
    """segments: [{'y': pcm float, 'mode': 'Acc'|'Dec'|'Idle', 'rpm_start', 'rpm_end' (of 'rpm')}].
    Geeft (features, trajecten) waarbij elk traject de render voor datzelfde stuk aanstuurt."""
    feats, trajs = [], []
    for s in segments:
        y = np.asarray(s['y'], np.float32)
        if s['mode'] == 'Idle':
            t, r, how = np.array([0.0, len(y) / SR]), np.array([float(s['rpm'])] * 2), 'vast'
        else:
            t, r, how = track_segment(y, cyl, s['rpm_start'], s['rpm_end'], engine, tracker)
        thr = {'Acc': 1.0, 'Dec': 0.0, 'Idle': 0.0}[s['mode']]
        feats.append(features(y, t, r, s['mode']))
        trajs.append({'mode': s['mode'], 't': t, 'rpm': r, 'thr': np.full_like(t, thr), 'how': how})
    return merge_features(feats), trajs


def simulate(bank, trajs, adj=None, seed=0, keep_audio=False):
    feats, audio = [], []
    for k, tr in enumerate(trajs):
        y = render(bank, tr['t'], tr['rpm'], tr['thr'], adj, seed=seed + k)
        feats.append(features(y, tr['t'], tr['rpm'], tr['mode']))
        if keep_audio:
            audio.append(y)
    return merge_features(feats), audio


# ----------------------------------------------------------------------------- bijsturen
def penalty(adj):
    """Kleine straf voor afwijken van de standaardbouw (RST-normen), zodat alleen echte winst telt."""
    return 0.4 * (abs(adj.get('tilt_acc', 0)) + abs(adj.get('tilt_dec', 0))) + 0.15 * (
        abs(adj.get('dec_db', 0)) + abs(adj.get('idle_db', 0))) + 0.8 * abs(adj.get('slope', 0))


def optimize(bank, ref_feats, trajs, max_evals=80, log=print, knobs=None):
    """Coördinaatzoeker. Geeft {'adj', 'before', 'after', 'evals', 'history'}."""
    knobs = knobs or KNOBS
    has_idle = any(k[0] == 'Idle' for k in ref_feats)
    names = [k for k in knobs if has_idle or k != 'idle_db']
    adj = {k: 0.0 for k in names}
    cache = {}

    def ev(a):
        key = tuple(round(a[k], 3) for k in names)
        if key not in cache:
            sim, _ = simulate(bank, trajs, a)
            cache[key] = compare(ref_feats, sim)
        c = cache[key]
        return c['score'] - penalty(a), c

    best_obj, before = ev(adj)
    history = [{'adj': dict(adj), 'score': before['score']}]
    log(f'  start: score {before["score"]} (niveau {before["sub"].get("level")}, klank {before["sub"].get("tone")}, '
        f'ordes {before["sub"].get("orders")})')
    steps = {k: knobs[k][2] for k in names}
    while len(cache) < max_evals and max(steps.values()) > 0.1:
        improved = False
        for k in names:
            lo, hi, _ = knobs[k]
            for sgn in (1, -1):
                cand = dict(adj)
                cand[k] = float(np.clip(adj[k] + sgn * steps[k], lo, hi))
                if cand[k] == adj[k]:
                    continue
                obj, c = ev(cand)
                if obj > best_obj + 0.05:
                    best_obj, adj, improved = obj, cand, True
                    history.append({'adj': dict(adj), 'score': c['score']})
                    log(f'  {k} {adj[k]:+.2f}: score {c["score"]}')
                    break
                if len(cache) >= max_evals:
                    break
        if not improved:
            steps = {k: v / 2 for k, v in steps.items()}
    _, after = ev(adj)
    return {'adj': {k: round(v, 2) for k, v in adj.items()}, 'before': before, 'after': after,
            'evals': len(cache), 'history': history}


def to_rebuild(adj, part='Exh'):
    """Bijsturing -> body-velden voor /api/workbench/rebuild (alleen wat er echt verandert)."""
    body, opts = {}, {}
    if abs(adj.get('dec_db', 0)) >= 0.25:
        body['dec_db'] = round(adj['dec_db'], 2)
        body['gain_part'] = part
    if abs(adj.get('idle_db', 0)) >= 0.25:
        body['idle_scale'] = round(10 ** (adj['idle_db'] / 20), 3)
    te = {k: round(adj.get(f'tilt_{k.lower()}', 0), 2) for k in ('Acc', 'Dec') if abs(adj.get(f'tilt_{k.lower()}', 0)) >= 0.1}
    if te:
        if 'Dec' in te:
            te['Idle'] = te['Dec']
        opts['tilt_extra'] = te
    if abs(adj.get('slope', 0)) >= 0.1:
        opts['slope_extra'] = round(adj['slope'], 2)
    if opts:
        body['ingame_opts'] = {part: opts}
    return body


def explain(cmp_before, cmp_after, adj, lang='nl'):
    """Korte uitleg zonder AI (regels)."""
    nl, en = [], []
    d = cmp_after['score'] - cmp_before['score']
    nl.append(f"Gelijkenis met de opname: {cmp_before['score']} -> {cmp_after['score']} ({d:+.1f}).")
    en.append(f"Similarity to the recording: {cmp_before['score']} -> {cmp_after['score']} ({d:+.1f}).")
    words = {'tilt_acc': ('klank vol gas', 'tone on throttle', 'helderder', 'brighter', 'doffer', 'darker', 'dB/oct'),
             'tilt_dec': ('klank gas los', 'tone off throttle', 'helderder', 'brighter', 'doffer', 'darker', 'dB/oct'),
             'dec_db': ('gas los', 'off throttle', 'luider', 'louder', 'zachter', 'quieter', 'dB'),
             'idle_db': ('stationair', 'idle', 'luider', 'louder', 'zachter', 'quieter', 'dB'),
             'slope': ('niveau over het toerental', 'level over rpm', 'stijgt meer', 'rises more', 'stijgt minder',
                       'rises less', 'dB/1000 rpm')}
    for k, v in adj.items():
        if abs(v) < 0.1 or k not in words:
            continue
        w = words[k]
        nl.append(f"{w[0]} {w[2] if v > 0 else w[4]} ({v:+.1f} {w[6]})")
        en.append(f"{w[1]} {w[3] if v > 0 else w[5]} ({v:+.1f} {w[6]})")
    if len(nl) == 1:
        nl.append('geen aanpassing nodig: de standaardbouw zit al het dichtst bij de opname')
        en.append('no change needed: the standard build is already closest to the recording')
    om = (cmp_after.get('by_mode') or {})
    worst = max(om.items(), key=lambda kv: kv[1]['orders'], default=None)
    if worst and worst[1]['orders'] > 10:
        nl.append(f"{worst[0]}: de harmonischen wijken nog sterk af; dat ligt aan de opname (andere video helpt meer)")
        en.append(f"{worst[0]}: harmonics still differ a lot; that is the recording (another video helps more)")
    return {'nl': ' · '.join(nl), 'en': ' · '.join(en)}
