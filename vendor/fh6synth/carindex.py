"""Auto -> motor-index uit de ModularCars-xml's van FH6 (alleen lezen).

Bron per auto: mediapc/Audio/ModularCars als die bestaat (gemod), anders media/Audio/ModularCars.
"""
import csv
import json
import os
import re

LEVELS = ('Stock', 'Street', 'Sport', 'Race')
CHANNELS = ('Engine', 'Exhaust', 'Intake')
# motornaam: G_V8TTM_European_Sport_9_Exh / G_V8RST_MER_M177_Race_1_Exh / E_E0NM_... / D_I6TM_...
ENG_RE = re.compile(r'^(?P<fuel>[GDE])_(?P<layout>[A-Z]+\d+|E0|R\d)(?P<asp>TT|SC|T|N|RST)?(?P<era>[MCV])?_(?P<rest>.+)_(?P<ch>Eng|Exh|Int|InL|InR)$')
ASP = {'N': 'atmosferisch', 'T': 'turbo', 'TT': 'biturbo', 'SC': 'compressor', 'RST': 'RST-mod'}
ERA = {'M': 'modern', 'C': 'klassiek', 'V': 'vintage'}


def parse_engine_name(name):
    m = ENG_RE.match(name or '')
    if not m:
        return {}
    d = m.groupdict()
    return {'fuel': d['fuel'], 'layout': d['layout'], 'aspiration': ASP.get(d['asp'] or '', d['asp'] or ''),
            'era': ERA.get(d['era'] or '', ''), 'family': d['rest']}


def car_aspiration(parsed, bank_aspiration=''):
    """Aanzuiging van de AUTO volgens de auto-xml, niet volgens de naam van de geluidsbank: FH6 gebruikt dezelfde
    generieke banken voor veel auto's (bv. G_I6TM_... ook voor de atmosferische E36/E46 M3).
    Turbo-kanaal met een Profile = turbo (biturbo als de bank dat zegt), SuperDSC/SuperCSC met een Profile =
    compressor. Heeft de xml wel motor-/uitlaatkanalen maar geen turbo- of compressorprofiel, dan speelt de game
    geen turbogeluid: atmosferisch (een compressor-bank blijft compressor, het gejank zit dan in de bank zelf).
    Zonder bruikbare kanalen in de xml blijft de waarde uit de banknaam staan."""
    ch = (parsed or {}).get('channels') or {}
    prof = lambda n: str((ch.get(n) or {}).get('Profile') or '').strip()  # noqa: E731
    if prof('SuperDSC') or prof('SuperCSC'):
        return 'compressor'
    if prof('Turbo'):
        return bank_aspiration if bank_aspiration in ('turbo', 'biturbo') else 'turbo'
    if bank_aspiration in ('turbo', 'biturbo', 'RST-mod') and any(n in ch for n in ('Engine', 'Exhaust', 'Turbo')):
        return 'atmosferisch'
    return bank_aspiration


FORCED = ('turbo', 'biturbo', 'compressor')


def bank_forced(car):
    """Aanzuiging met turbo of compressor volgens de banknamen van de auto zelf: de eerste bank die er iets over zegt
    (Stock eerst, uitlaat eerst). RST-banken zeggen niets over de aanzuiging en worden overgeslagen. '' als die eerste
    bank atmosferisch is of geen enkele bank iets zegt."""
    for lv in LEVELS:
        for ch in ('Exhaust', 'Engine', 'Intake'):
            a = parse_engine_name((car or {}).get(f'{ch}_{lv}') or '').get('aspiration') or ''
            if a in FORCED:
                return a
            if a == 'atmosferisch':
                return ''
    return ''


def resolve_aspiration(car):
    """Aanzuiging van de auto zoals ModLab die toont (R8-1). Heeft de auto volgens de auto-xml een turbo- of
    compressorprofiel en zegt een bank van de auto zelf turbo, biturbo of compressor, dan wint de bank: de xml kan
    ook profielen van een andere aanzuiging bevatten (Supra RZ '98: compressorprofiel, bank biturbo).
    Atmosferisch volgens de xml blijft atmosferisch (N11: generieke turbobank op een atmosferische auto).
    Werkt ook op een oude index (scan van voor R8-1): daar staat het xml-oordeel in 'aspiration'."""
    asp = (car or {}).get('aspiration') or ''
    if asp in FORCED:
        b = bank_forced(car)
        if b and b != asp:
            return b
    return asp


def _find_dir(root, *names):
    """Hoofdletterongevoelig pad zoeken (SMB/Linux)."""
    cur = root
    for n in names:
        if not os.path.isdir(cur):
            return None
        hit = [e for e in os.listdir(cur) if e.lower() == n.lower()]
        if not hit:
            return None
        cur = os.path.join(cur, hit[0])
    return cur


def parse_car_xml(text):
    out = {'channels': {}, 'props': {}}
    for m in re.finditer(r'<Channel Name="(\w+)"([^>]*)/>', text):
        attrs = dict(re.findall(r'(\w+)="([^"]*)"', m.group(2)))
        out['channels'][m.group(1)] = attrs
    for m in re.finditer(r'<Parameter Name="RPMScalar"([^>]*)/>', text):
        out['rpm_scalar'] = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1)))
    for m in re.finditer(r'<Property Name="(\w+)" Value="([^"]*)"', text):
        out['props'][m.group(1)] = m.group(2)
    out['rst'] = 'RST-FH6-PROVENANCE' in text
    return out


def build_index(game_dir):
    srcs = {}
    for tree in ('media', 'mediapc'):  # mediapc overschrijft media
        d = _find_dir(game_dir, tree, 'Audio', 'ModularCars')
        if not d:
            continue
        for fn in os.listdir(d):
            if fn.endswith('-Engine.xml'):
                srcs[fn[:-len('-Engine.xml')]] = (tree, os.path.join(d, fn))
    cars = []
    for code, (tree, path) in sorted(srcs.items()):
        txt = open(path, encoding='utf-8-sig', errors='replace').read()
        p = parse_car_xml(txt)
        make, _, rest = code.partition('_')
        car = {'code': code, 'make_code': make, 'model_code': rest, 'source': tree, 'rst_mod': p['rst'],
               'rpm_scalar': p.get('rpm_scalar', {}).get('Stock', ''), 'props': p['props']}
        for ch in CHANNELS:
            a = p['channels'].get(ch, {})
            for lv in LEVELS:
                car[f'{ch}_{lv}'] = a.get(lv, '')
        info = parse_engine_name(car['Exhaust_Stock'] or car['Engine_Stock'])
        car.update({k: info.get(k, '') for k in ('fuel', 'layout', 'aspiration', 'era', 'family')})
        car['bank_aspiration'] = car['aspiration']
        car['aspiration'] = car_aspiration(p, car['aspiration'])
        car['xml_aspiration'] = car['aspiration']
        car['aspiration'] = resolve_aspiration(car)
        cars.append(car)
    return cars


def write_index(cars, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    jp = os.path.join(out_dir, 'car_engine_index.json')
    json.dump(cars, open(jp, 'w', encoding='utf-8'), indent=1)
    cp = os.path.join(out_dir, 'car_engine_index.csv')
    cols = ['code', 'make_code', 'model_code', 'source', 'rst_mod', 'fuel', 'layout', 'aspiration', 'era', 'family',
            'rpm_scalar'] + [f'{c}_{l}' for c in CHANNELS for l in LEVELS]
    with open(cp, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, cols, extrasaction='ignore', delimiter=';')
        w.writeheader()
        w.writerows(cars)
    return jp, cp
