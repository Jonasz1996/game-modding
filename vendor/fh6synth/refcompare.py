"""Meet EngineSynth-zips en vergelijk een eigen mod met referentiemotoren (bv. leesbare RST-zips).

Gebruik:
    python refcompare.py --ref rst/*.zip --test mod/*.zip --xml-dir xmls/ --out rapport/

Per zip worden alle loops, de idle en de granular-sweeps gemeten:
  * niveau: RMS, piek, crest en loudness (BS.1770 K-weging, LUFS zonder gating) per loop;
  * niveaucurve over het toerental (dB per 1000 rpm), Acc t.o.v. Dec, idle t.o.v. de laagste Acc-loops;
  * klankkleur: spectraal zwaartepunt, helling (dB/octaaf, 100 Hz-8 kHz), aandeel <80 Hz en >8 kHz,
    1/3-octaafprofiel;
  * structuur: aantal loops, rpm-afstanden, cycli per loop, lengte klopt met cycli x cycluslengte;
  * herhaling binnen een loop: correlatie tussen motorcycli op afstand 1..12 (een loop die uit een paar
    granules is opgebouwd, herhaalt zich hoorbaar met een vaste periode);
  * naad: sprong bij het herhalen van de loop;
  * sweep: aantal granules, rpm-bereik, oplopend, regelmaat van de granulelengtes, klikken op granulegrenzen.
EngineSynth-xml's (zelfde naam als de zip) worden plat gelezen zodat parameters naast elkaar staan.

Uitvoer: rapport.json (alles) en rapport.md (samenvatting + afwijkingen van de test-zips t.o.v. de referentie).
Alleen lezen: de zips worden niet uitgepakt naar schijf.
"""
import argparse
import glob
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
import zipfile

import numpy as np
from scipy.signal import lfilter, welch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import msadpcm  # noqa: E402

SR = 48000
K = 120 * SR  # samples per motorcyclus = K / rpm
FS = 32768.0

# 1/3-octaafbanden 31.5 Hz .. 16 kHz
BANDS = [31.5 * 2 ** (i / 3) for i in range(28)]
BAND_EDGES = [(f / 2 ** (1 / 6), f * 2 ** (1 / 6)) for f in BANDS]


# ----------------------------------------------------------------------------- basis
def kweight(x):
    """BS.1770 K-weging (48 kHz): high-shelf + high-pass."""
    b1 = [1.53512485958697, -2.69169618940638, 1.19839281085285]
    a1 = [1.0, -1.69065929318241, 0.73248077421585]
    b2 = [1.0, -2.0, 1.0]
    a2 = [1.0, -1.99004745483398, 0.99007225036621]
    return lfilter(b2, a2, lfilter(b1, a1, x))


def db(v):
    return float(20 * np.log10(max(float(v), 1e-12)))


def lufs(x):
    """Loudness zonder gating. Loops worden 2x achter elkaar gezet zodat het filter ingeschommeld is."""
    y = kweight(np.concatenate([x, x]))[len(x):]
    return float(-0.691 + 10 * np.log10(max(float(np.mean(y * y)), 1e-20)))


def spectrum(x):
    n = min(8192, 1 << int(np.log2(max(256, len(x)))))
    f, p = welch(x, fs=SR, nperseg=n, noverlap=n // 2)
    return f, p + 1e-24


def spec_feats(x):
    f, p = spectrum(x)
    tot = float(p.sum())
    bands = []
    for lo, hi in BAND_EDGES:
        m = (f >= lo) & (f < hi)
        bands.append(10 * np.log10(float(p[m].sum()) / tot + 1e-12) if m.any() else -120.0)
    bands = np.array(bands)
    sel = [(i, b) for i, b in enumerate(bands) if 100 <= BANDS[i] <= 8000]
    xs = np.log2([BANDS[i] for i, _ in sel])
    tilt = float(np.polyfit(xs, [b for _, b in sel], 1)[0]) if len(sel) > 3 else None
    return {
        'centroid': round(float((f * p).sum() / tot)),
        'tilt_db_oct': round(tilt, 2) if tilt is not None else None,
        'lf_pct': round(100 * float(p[f < 80].sum()) / tot, 1),
        'hf_pct': round(100 * float(p[f > 8000].sum()) / tot, 2),
        'bands': [round(float(b), 1) for b in bands],
    }


def cycle_repetition(x, cycles, maxlag=12):
    """Correlatie tussen motorcycli in een loop, per afstand (lag) 1..maxlag.

    Echte opnames: elke cyclus is anders, de correlatie is op alle afstanden ongeveer gelijk.
    Opgebouwd uit k granules die herhaald worden: op afstand k (en veelvouden) bijna 1.
    """
    if cycles < 4 or len(x) < cycles * 32:
        return None
    lc = len(x) / cycles
    n = int(lc)
    y = x - np.mean(x)
    cyc = np.stack([y[int(round(i * lc)):int(round(i * lc)) + n] for i in range(cycles)
                    if int(round(i * lc)) + n <= len(y)])
    cyc = cyc - cyc.mean(axis=1, keepdims=True)
    nrm = np.linalg.norm(cyc, axis=1)
    nrm[nrm == 0] = 1
    cyc = cyc / nrm[:, None]
    m = len(cyc)
    lags = {}
    for lag in range(1, min(maxlag, m - 1) + 1):
        c = [float(cyc[i] @ cyc[(i + lag) % m]) for i in range(m)]
        lags[lag] = round(float(np.mean(c)), 3)
    if not lags:
        return None
    adj = lags[1]
    later = {k: v for k, v in lags.items() if k >= 2}
    peak_lag = max(later, key=later.get) if later else None
    corr = cyc @ cyc.T
    iu = np.triu_indices(m, 1)
    return {'adj': adj, 'lags': lags,
            'peak_lag': peak_lag, 'peak': lags.get(peak_lag) if peak_lag else None,
            'excess': round((lags[peak_lag] - adj), 3) if peak_lag else None,  # >0.15 = hoorbare herhaling
            'near_identical_pct': round(100 * float(np.mean(corr[iu] > 0.97)), 1)}


def pitch_error_cents(x, rpm):
    """Wijkt de echte cyclusperiode af van wat het rpm-label zegt? (autocorrelatie rond K/rpm)"""
    lc = K / rpm
    lo, hi = int(lc * 0.95), int(lc * 1.05) + 1
    if len(x) < 2 * hi:
        return None
    y = x - np.mean(x)
    nfft = 1 << int(np.ceil(np.log2(2 * len(y))))
    Y = np.fft.rfft(y, nfft)
    ac = np.fft.irfft(Y * np.conj(Y), nfft)[:hi + 1]
    seg = ac[lo:hi + 1]
    if not len(seg):
        return None
    best = lo + int(np.argmax(seg))
    return round(1200 * float(np.log2(lc / best)), 1)


def loop_metrics(pcm, rpm=None, cycles=None):
    x = pcm.astype(np.float64) / FS
    if len(x) < 64:
        return {'samples': len(x)}
    rms = float(np.sqrt(np.mean((x - x.mean()) ** 2)))
    peak = float(np.max(np.abs(x)))
    d = {'samples': len(x), 'sec': round(len(x) / SR, 3), 'rms_db': round(db(rms), 2),
         'peak_db': round(db(peak), 2), 'crest_db': round(db(peak / max(rms, 1e-12)), 2),
         'lufs': round(lufs(x), 2), 'dc': round(float(x.mean()), 5),
         'seam': round(abs(float(x[0] - x[-1])) / max(rms, 1e-12), 2),
         'clipped_pct': round(100 * float(np.mean(np.abs(x) > 0.999)), 3)}
    d.update(spec_feats(x))
    if rpm and cycles:
        exp = cycles * K / rpm
        d['len_err_pct'] = round(100 * (len(x) - exp) / exp, 2)
        d['rep'] = cycle_repetition(x, int(cycles))
    if rpm:
        d['pitch_err_cents'] = pitch_error_cents(x, rpm)
    return d


# ----------------------------------------------------------------------------- zip
LAYOUT_RE = re.compile(r'^[A-Z]_(?P<layout>[VIWFR]\d+)')


def parse_txt(lines):
    """-> {'Acc': {'granular': (dat, wav), 'loops': [(rpm, wav, cycles)]}, 'Dec': ...}"""
    out, cur = {}, None
    for ln in lines:
        p = [s.strip() for s in ln.split(',')]
        if not p or not p[0]:
            continue
        if p[0] == 'ThrottleLevel' and len(p) > 1:
            cur = out.setdefault(p[1], {'granular': None, 'loops': []})
        elif p[0] == 'Granular' and len(p) >= 3 and cur is not None:
            cur['granular'] = (p[1], p[2])
        elif p[0] == 'Loop' and len(p) >= 3 and cur is not None:
            try:
                rpm = int(float(p[1]))
            except ValueError:
                continue
            cyc = int(p[3]) if len(p) > 3 and p[3].isdigit() else None
            cur['loops'].append((rpm, p[2], cyc))
    return out


def slope_db_per_krpm(rows, key='lufs'):
    pts = [(r['rpm'], r[key]) for r in rows if r.get('rpm') and r.get(key) is not None]
    if len(pts) < 3:
        return None
    a = np.array(pts, float)
    return round(float(np.polyfit(a[:, 0] / 1000.0, a[:, 1], 1)[0]), 2)


def roughness(rows, key):
    """Hoe grillig is de curve? mediaan |verschil met het gemiddelde van de buren| (dB of Hz)."""
    v = [r[key] for r in sorted(rows, key=lambda r: r['rpm']) if r.get(key) is not None]
    if len(v) < 3:
        return None
    dev = [abs(v[i] - (v[i - 1] + v[i + 1]) / 2) for i in range(1, len(v) - 1)]
    return round(float(np.median(dev)), 2)


def sweep_metrics(z, names, dat_name, wav_name):
    if dat_name not in names or wav_name not in names:
        return {'missing': True}
    try:
        offs = np.array([int(v) for v in z.read(dat_name).split()])
        pcm = msadpcm.decode(z.read(wav_name)).astype(np.float64) / FS
    except Exception as e:  # noqa: BLE001
        return {'error': f'{type(e).__name__}: {e}'}
    L = np.diff(offs)
    L = L[L > 0]
    if len(L) < 3:
        return {'granules': int(len(L))}
    r = K / L
    jit = np.abs(np.diff(np.log(L)))
    rms_g = []
    clicks = []
    for a, b in zip(offs[:-1], offs[1:]):
        if b <= a or b > len(pcm):
            continue
        g = pcm[a:b]
        rms_g.append(db(np.sqrt(np.mean(g * g))))
        if 1 < b < len(pcm) - 1:
            loc = pcm[max(0, b - 64):b + 64]
            s = float(np.std(np.diff(loc))) or 1e-9
            clicks.append(abs(float(pcm[b] - pcm[b - 1])) / s)
    n = min(len(rms_g), len(r))
    rows = [{'rpm': float(r[i]), 'db': rms_g[i]} for i in range(n)]
    return {'granules': int(len(L)), 'sec': round(len(pcm) / SR, 2),
            'rpm_first': round(float(r[0])), 'rpm_last': round(float(r[-1])),
            'rpm_min': round(float(r.min())), 'rpm_max': round(float(r.max())),
            'ascending_pct': round(100 * float(np.mean(np.diff(r) > 0)), 1),
            'jitter_pct': round(100 * float(np.median(jit)), 2),
            'jitter_p95_pct': round(100 * float(np.percentile(jit, 95)), 2),
            'dat_matches_wav': bool(offs[-1] <= len(pcm) and offs[-1] >= len(pcm) - 512),
            'db_slope_krpm': slope_db_per_krpm(rows, 'db'),
            'db_range': round(float(np.percentile(rms_g, 95) - np.percentile(rms_g, 5)), 1) if rms_g else None,
            'boundary_click_p95': round(float(np.percentile(clicks, 95)), 2) if clicks else None}


def zip_profile(path):
    name = os.path.basename(path)
    stem = os.path.splitext(name)[0]
    m = re.search(r'_([A-Za-z]{3})$', stem)
    code = m.group(1) if m else '?'
    lm = LAYOUT_RE.match(stem)
    prof = {'zip': name, 'path': os.path.abspath(path), 'channel': code,
            'layout': lm.group('layout') if lm else None, 'bytes': os.path.getsize(path)}
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile as e:
        prof['error'] = f'geen zip: {e}'
        return prof
    infos = z.infolist()
    prof['methods'] = sorted({i.compress_type for i in infos})
    if 22 in prof['methods']:
        prof['error'] = 'methode 22 (Forza-versleuteld): niet te meten'
        return prof
    names = set(z.namelist())
    prof['files'] = len(names)
    txts = sorted(n for n in names if n.lower().endswith('.txt'))
    groups = {}
    for t in txts:
        lines = z.read(t).decode('latin1').replace('\r', '').split('\n')
        for k, v in parse_txt(lines).items():
            g = groups.setdefault(k, {'granular': None, 'loops': []})
            g['granular'] = g['granular'] or v['granular']
            g['loops'] += v['loops']
    fmt = None
    rows, idle = [], None
    listed = set()
    for grp, g in groups.items():
        for rpm, wav, cyc in g['loops']:
            listed.add(wav)
            if wav not in names:
                rows.append({'group': grp, 'rpm': rpm, 'wav': wav, 'missing': True})
                continue
            data = z.read(wav)
            w = msadpcm.parse_wav(data)
            f = w['fmt']
            fmt = fmt or {k: f.get(k) for k in ('tag', 'rate', 'channels', 'blockalign', 'samples_per_block')}
            pcm = msadpcm.decode(data) if f['tag'] == 2 else np.frombuffer(w['data'], '<i2')
            r = {'group': grp, 'rpm': rpm, 'wav': wav, 'cycles': cyc, **loop_metrics(pcm, rpm, cyc)}
            if wav.lower().startswith('idle'):
                r['group'] = 'Idle'
                idle = r
            rows.append(r)
    prof['fmt'] = fmt
    prof['unlisted_files'] = sorted(n for n in names - listed
                                    if not n.lower().endswith(('.txt', '.dat')) and 'sweep' not in n.lower())
    prof['loops'] = rows
    prof['sweeps'] = {grp: sweep_metrics(z, names, *g['granular']) for grp, g in groups.items() if g['granular']}
    # samenvatting
    s = {}
    for grp in ('Acc', 'Dec'):
        rr = sorted([r for r in rows if r['group'] == grp and 'lufs' in r], key=lambda r: r['rpm'])
        if not rr:
            continue
        rp = [r['rpm'] for r in rr]
        reps = [r['rep'] for r in rr if r.get('rep')]
        s[grp] = {'n': len(rr), 'rpm_lo': rp[0], 'rpm_hi': rp[-1],
                  'rpm_step_med': round(float(np.median(np.diff(rp)))) if len(rp) > 1 else None,
                  'cycles_lo': rr[0].get('cycles'), 'cycles_hi': rr[-1].get('cycles'),
                  'sec_lo': rr[0]['sec'], 'sec_hi': rr[-1]['sec'],
                  'lufs_max': round(max(r['lufs'] for r in rr), 1),
                  'lufs_slope_krpm': slope_db_per_krpm(rr),
                  'lufs_rough': roughness(rr, 'lufs'),
                  'peak_max_db': round(max(r['peak_db'] for r in rr), 1),
                  'crest_med': round(float(np.median([r['crest_db'] for r in rr])), 1),
                  'centroid_lo': int(np.median([r['centroid'] for r in rr[:max(1, len(rr) // 3)]])),
                  'centroid_hi': int(np.median([r['centroid'] for r in rr[-max(1, len(rr) // 3):]])),
                  'centroid_rough': roughness(rr, 'centroid'),
                  'tilt_med': round(float(np.median([r['tilt_db_oct'] for r in rr if r.get('tilt_db_oct') is not None])), 2),
                  'lf_pct_med': round(float(np.median([r['lf_pct'] for r in rr])), 1),
                  'hf_pct_med': round(float(np.median([r['hf_pct'] for r in rr])), 2),
                  'seam_max': round(max(r['seam'] for r in rr), 2),
                  'pitch_err_abs_med': round(float(np.median([abs(r['pitch_err_cents']) for r in rr
                                                               if r.get('pitch_err_cents') is not None] or [0])), 1),
                  'rep_adj_med': round(float(np.median([q['adj'] for q in reps])), 3) if reps else None,
                  'rep_excess_med': round(float(np.median([q['excess'] for q in reps if q['excess'] is not None])), 3) if reps else None,
                  'rep_excess_max': round(float(max(q['excess'] for q in reps if q['excess'] is not None)), 3) if reps else None,
                  'rep_peak_lag_mode': (int(np.bincount([q['peak_lag'] for q in reps if q['peak_lag']]).argmax())
                                        if reps else None),
                  'near_identical_med': round(float(np.median([q['near_identical_pct'] for q in reps])), 1) if reps else None}
    if 'Acc' in s and 'Dec' in s:
        acc = {r['rpm']: r['lufs'] for r in rows if r['group'] == 'Acc' and 'lufs' in r}
        dec = [r for r in rows if r['group'] == 'Dec' and 'lufs' in r]
        if acc and dec:
            ar = np.array(sorted(acc))
            diffs = [d['lufs'] - acc[int(ar[np.argmin(np.abs(ar - d['rpm']))])] for d in dec]
            s['dec_minus_acc_db'] = round(float(np.median(diffs)), 1)
    if idle and 'lufs' in idle:
        s['idle'] = {'rpm': idle['rpm'], 'cycles': idle.get('cycles'), 'sec': idle['sec'], 'lufs': idle['lufs'],
                     'rep_excess': (idle.get('rep') or {}).get('excess'), 'centroid': idle['centroid']}
        lows = sorted([r for r in rows if r['group'] == 'Acc' and 'lufs' in r], key=lambda r: r['rpm'])[:3]
        if lows:
            s['idle']['rel_acc_low_db'] = round(idle['lufs'] - float(np.mean([r['lufs'] for r in lows])), 1)
            s['idle']['gap_rpm'] = lows[0]['rpm'] - idle['rpm']
    prof['summary'] = s
    return prof


# ----------------------------------------------------------------------------- xml
def flat_xml(path):
    """Alle attributen van een xml plat: 'Pad/Tag[Name]@attr' -> waarde."""
    try:
        root = ET.parse(path).getroot()
    except Exception as e:  # noqa: BLE001
        return {'_error': f'{type(e).__name__}: {e}'}
    out = {}

    def walk(el, prefix):
        nm = el.get('Name') or el.get('name')
        key = f'{prefix}/{el.tag}' + (f'[{nm}]' if nm else '')
        base, i = key, 2
        while any(k.startswith(key + '@') for k in out):
            key = f'{base}#{i}'
            i += 1
        for a, v in el.attrib.items():
            if a.lower() != 'name':
                out[f'{key}@{a}'] = v
        for c in el:
            walk(c, key)
    walk(root, '')
    return out


# ----------------------------------------------------------------------------- vergelijking
SUMMARY_KEYS = ['n', 'rpm_lo', 'rpm_hi', 'rpm_step_med', 'cycles_lo', 'cycles_hi', 'sec_lo', 'sec_hi', 'lufs_max',
                'lufs_slope_krpm', 'lufs_rough', 'peak_max_db', 'crest_med', 'centroid_lo', 'centroid_hi',
                'centroid_rough', 'tilt_med', 'lf_pct_med', 'hf_pct_med', 'seam_max', 'pitch_err_abs_med',
                'rep_adj_med', 'rep_excess_med', 'rep_excess_max', 'rep_peak_lag_mode', 'near_identical_med']


def ref_stats(profiles, grp, key):
    v = [p['summary'][grp][key] for p in profiles if grp in p.get('summary', {}) and p['summary'][grp].get(key) is not None]
    if not v:
        return None
    a = np.array(v, float)
    return {'med': round(float(np.median(a)), 3), 'p10': round(float(np.percentile(a, 10)), 3),
            'p90': round(float(np.percentile(a, 90)), 3), 'n': len(v)}


def compare(test, refs):
    """Afwijkingen van één test-zip t.o.v. de verdeling in de referenties (zelfde kanaaltype als het kan)."""
    same = [r for r in refs if r.get('channel') == test.get('channel') and 'summary' in r] or \
           [r for r in refs if 'summary' in r]
    out = []
    for grp in ('Acc', 'Dec'):
        if grp not in test.get('summary', {}):
            continue
        for key in SUMMARY_KEYS:
            v = test['summary'][grp].get(key)
            st = ref_stats(same, grp, key)
            if v is None or not st:
                continue
            span = max(st['p90'] - st['p10'], 1e-9)
            outside = v < st['p10'] - 0.25 * span or v > st['p90'] + 0.25 * span
            out.append({'group': grp, 'key': key, 'value': v, 'ref_med': st['med'], 'ref_p10': st['p10'],
                        'ref_p90': st['p90'], 'outside': bool(outside)})
    for key in ('dec_minus_acc_db',):
        v = test.get('summary', {}).get(key)
        vals = [r['summary'].get(key) for r in same if r['summary'].get(key) is not None]
        if v is not None and vals:
            a = np.array(vals, float)
            p10, p90 = np.percentile(a, [10, 90])
            out.append({'group': '-', 'key': key, 'value': v, 'ref_med': round(float(np.median(a)), 2),
                        'ref_p10': round(float(p10), 2), 'ref_p90': round(float(p90), 2),
                        'outside': bool(v < p10 - 1 or v > p90 + 1)})
    ti = test.get('summary', {}).get('idle')
    if ti:
        for key in ('rel_acc_low_db', 'gap_rpm', 'cycles', 'sec', 'rep_excess'):
            vals = [r['summary']['idle'].get(key) for r in same if r['summary'].get('idle') and
                    r['summary']['idle'].get(key) is not None]
            v = ti.get(key)
            if v is not None and vals:
                a = np.array(vals, float)
                p10, p90 = np.percentile(a, [10, 90])
                span = max(p90 - p10, 1e-9)
                out.append({'group': 'Idle', 'key': key, 'value': v, 'ref_med': round(float(np.median(a)), 2),
                            'ref_p10': round(float(p10), 2), 'ref_p90': round(float(p90), 2),
                            'outside': bool(v < p10 - 0.25 * span or v > p90 + 0.25 * span)})
    return out


def engine_base(zipname):
    return re.sub(r'_[A-Za-z]{3}\.zip$', '', zipname)


def channel_balance(profiles):
    """Voor motoren met meerdere kanalen (Exh/Eng/Int): loudness van elk kanaal t.o.v. Exh."""
    by = {}
    for p in profiles:
        if 'summary' in p and 'Acc' in p['summary']:
            by.setdefault(engine_base(p['zip']), {})[p['channel']] = p['summary']['Acc']['lufs_max']
    out = {}
    for eng, d in by.items():
        if 'Exh' in d and len(d) > 1:
            out[eng] = {ch: round(v - d['Exh'], 1) for ch, v in d.items() if ch != 'Exh'}
            out[eng]['Exh_lufs_max'] = d['Exh']
    return out


def xml_diff(test_xml, ref_xmls):
    """Parameters waarin de test-xml afwijkt van de meest voorkomende waarde in de referenties."""
    from collections import Counter
    t = flat_xml(test_xml)
    refs = [flat_xml(r) for r in ref_xmls]
    keys = set(t) | set().union(*[set(r) for r in refs]) if refs else set(t)
    out = []
    for k in sorted(keys):
        vals = [r.get(k) for r in refs if k in r]
        if not vals:
            out.append({'key': k, 'test': t.get(k), 'ref_common': None, 'ref_n': 0})
            continue
        common, cnt = Counter(vals).most_common(1)[0]
        if t.get(k) != common:
            nums = []
            for v in vals:
                try:
                    nums.append(float(v))
                except (TypeError, ValueError):
                    pass
            out.append({'key': k, 'test': t.get(k), 'ref_common': common, 'ref_share': f'{cnt}/{len(vals)}',
                        'ref_range': [min(nums), max(nums)] if len(nums) == len(vals) and nums else None})
    return out


# ----------------------------------------------------------------------------- rapport
def fmt_row(p):
    s = p.get('summary', {})
    a = s.get('Acc', {})
    d = s.get('Dec', {})
    i = s.get('idle', {})
    return (f"| {p['zip']} | {p.get('channel')} | {a.get('n', '')}/{d.get('n', '')} | "
            f"{a.get('rpm_lo', '')}-{a.get('rpm_hi', '')} | {a.get('cycles_lo', '')}-{a.get('cycles_hi', '')} | "
            f"{a.get('lufs_max', '')} | {a.get('lufs_slope_krpm', '')} | {a.get('lufs_rough', '')} | "
            f"{s.get('dec_minus_acc_db', '')} | {i.get('rpm', '')} / {i.get('rel_acc_low_db', '')} | "
            f"{a.get('centroid_lo', '')}->{a.get('centroid_hi', '')} | {a.get('tilt_med', '')} | {a.get('lf_pct_med', '')} | "
            f"{a.get('rep_adj_med', '')} / {a.get('rep_excess_med', '')} (lag {a.get('rep_peak_lag_mode', '')}) | "
            f"{a.get('seam_max', '')} | {a.get('pitch_err_abs_med', '')} |")


HEAD = ("| zip | kan. | loops A/D | Acc rpm | cycli | Acc LUFS max | dB/krpm | grilligheid dB | Dec-Acc dB | "
        "idle rpm / t.o.v. Acc | zwaartepunt Hz | helling dB/oct | <80 Hz % | herhaling adj / extra (lag) | naad | "
        "pitchfout ct |\n|" + "---|" * 16)


def write_report(refs, tests, xml_dir, out):
    os.makedirs(out, exist_ok=True)
    rep = {'refs': refs, 'tests': tests, 'compare': {}, 'balance_refs': channel_balance(refs),
           'balance_tests': channel_balance(tests), 'xml': {}}
    md = ['# Vergelijking EngineSynth-zips', '',
          'LUFS = loudness per loop (K-gewogen, zonder gating). "dB/krpm" = hoeveel luider per 1000 rpm. '
          '"grilligheid" = mediane sprong t.o.v. de buren (hoe hoger, hoe meer het volume op en neer gaat bij optrekken). '
          '"herhaling": correlatie tussen opeenvolgende motorcycli (adj) en hoeveel hoger de correlatie op een latere afstand is '
          '(extra > 0,15 = hoorbaar repeterend patroon met die periode). "naad" = sprong bij het herhalen (in RMS-eenheden). '
          '"pitchfout" = afwijking van de echte cyclusperiode t.o.v. het rpm-label (cent).', '']
    md += ['## Referenties', '', HEAD] + [fmt_row(p) for p in refs if 'summary' in p]
    bad = [p for p in refs if 'error' in p]
    if bad:
        md += ['', 'Niet gemeten: ' + ', '.join(f"{p['zip']} ({p['error']})" for p in bad)]
    md += ['', '## Te testen', '', HEAD] + [fmt_row(p) for p in tests if 'summary' in p]
    bad = [p for p in tests if 'error' in p]
    if bad:
        md += ['', 'Niet gemeten: ' + ', '.join(f"{p['zip']} ({p['error']})" for p in bad)]
    md += ['', '## Kanaalbalans (Acc LUFS max t.o.v. Exh, dB)', '']
    for title, bal in (('referenties', rep['balance_refs']), ('test', rep['balance_tests'])):
        md.append(f'**{title}**: ' + ('; '.join(f'{k}: ' + ', '.join(f'{c} {v:+.1f}' for c, v in d.items() if c != 'Exh_lufs_max')
                                               for k, d in bal.items()) or 'geen motoren met meerdere kanalen'))
    md += ['', '## Afwijkingen per test-zip (buiten p10-p90 van de referenties, met marge)', '']
    for t in tests:
        if 'summary' not in t:
            continue
        c = compare(t, refs)
        rep['compare'][t['zip']] = c
        outs = [x for x in c if x['outside']]
        md.append(f"### {t['zip']}")
        md += ([f"- {x['group']} {x['key']}: {x['value']} (referentie mediaan {x['ref_med']}, p10-p90 {x['ref_p10']}..{x['ref_p90']})"
                for x in outs] or ['- geen opvallende afwijkingen'])
        md.append('')
    if xml_dir:
        xmls = {os.path.basename(f).lower(): f for f in glob.glob(os.path.join(xml_dir, '**', '*.xml'), recursive=True)}
        ref_x = [xmls[(os.path.splitext(p['zip'])[0] + '.xml').lower()] for p in refs
                 if (os.path.splitext(p['zip'])[0] + '.xml').lower() in xmls]
        md += ['## EngineSynth-xml: parameters die afwijken van de meest voorkomende referentiewaarde', '']
        for t in tests:
            tx = xmls.get((os.path.splitext(t['zip'])[0] + '.xml').lower())
            if not tx:
                continue
            same = [xmls[(os.path.splitext(p['zip'])[0] + '.xml').lower()] for p in refs
                    if p.get('channel') == t.get('channel') and (os.path.splitext(p['zip'])[0] + '.xml').lower() in xmls] or ref_x
            diff = xml_diff(tx, same)
            rep['xml'][t['zip']] = diff
            md.append(f"### {os.path.basename(tx)} ({len(diff)} verschillen t.o.v. {len(same)} referentie-xml's)")
            md += [f"- `{d['key']}`: {d['test']} (ref meestal {d['ref_common']}"
                   + (f", {d.get('ref_share')}" if d.get('ref_share') else '')
                   + (f", bereik {d['ref_range'][0]:g}..{d['ref_range'][1]:g}" if d.get('ref_range') else '') + ')'
                   for d in diff[:80]]
            md.append('')
    with open(os.path.join(out, 'rapport.json'), 'w', encoding='utf-8') as f:
        json.dump(rep, f, indent=1, default=lambda o: o.item() if hasattr(o, 'item') else str(o))
    with open(os.path.join(out, 'rapport.md'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(md) + '\n')
    return rep


def expand(patterns):
    out = []
    for p in patterns or []:
        hits = sorted(glob.glob(p, recursive=True))
        out += hits if hits else ([p] if os.path.exists(p) else [])
    return [p for p in out if p.lower().endswith('.zip')]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--ref', nargs='+', required=True, help='referentie-zips (glob mag)')
    ap.add_argument('--test', nargs='*', default=[], help='eigen zips om te vergelijken')
    ap.add_argument('--xml-dir', help='map met EngineSynth-xml\'s (zelfde naam als de zips)')
    ap.add_argument('--out', default='refcompare_out')
    a = ap.parse_args(argv)
    refs, tests = [], []
    for lst, paths in ((refs, expand(a.ref)), (tests, expand(a.test))):
        for p in paths:
            print(f'meten: {os.path.basename(p)}', flush=True)
            try:
                lst.append(zip_profile(p))
            except Exception as e:  # noqa: BLE001
                lst.append({'zip': os.path.basename(p), 'error': f'{type(e).__name__}: {e}'})
    write_report(refs, tests, a.xml_dir, a.out)
    print(f"-> {os.path.join(a.out, 'rapport.md')}")


if __name__ == '__main__':
    main()
