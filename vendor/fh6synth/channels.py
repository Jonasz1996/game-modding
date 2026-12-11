"""Herkenning van FH6-geluidsonderdelen (kanaaltypes) voor fh6synth.

Een auto bestaat uit meerdere EngineSynth-zips ("kanalen"). Dit bestand beschrijft per type hoe je hem
herkent (zip-naam, bestandsprefix, kanaal-xml, plek in de auto-xml) en wat erin hoort te zitten. Het is
alleen herkenning + beschrijving: bouwen kan nu voor Exh/Eng/Int (core.Channel); de rest is voorbereid zodat
de GUI later per onderdeel een andere bron kan kiezen.

Bronnen: voorbeeldbestanden uit de RST/Revolusound-pack (xml + zip-inhoud). Wat daaruit afgeleid is staat in
CHANNEL_TYPES; twijfelpunten staan in 'notes' en zijn uitdrukkelijk niet geverifieerd in de game.
"""
import re
import xml.etree.ElementTree as ET
import zipfile

# suffix in zipnaam == prefix voor txt-bestanden == kanaalcode in fh6synth-config
CHANNEL_TYPES = {
    'Exh': dict(label='Uitlaat', car_channel='Exhaust', car_mode='levels', zip_suffix='Exh',
                control='EngineRPM', curves=['Throttle', 'NormEngineRPM'], idle=True, dec_loops='many',
                build=True, notes='basis: Acc- en Dec-loops + sweeps + Idle_Dec_<rpm> (laatste Loop-regel in Dec-txt)'),
    'Eng': dict(label='Motorruimte', car_channel='Engine', car_mode='levels', zip_suffix='Eng',
                control='EngineRPM', curves=['Throttle', 'NormEngineRPM'], idle=True, dec_loops='many',
                build=True, notes='zelfde opbouw als Exh'),
    'Int': dict(label='Inlaat', car_channel='Intake', car_mode='levels', zip_suffix='Int',
                control='EngineRPM', curves=['Throttle', 'NormEngineRPM'], idle=True, dec_loops='many',
                build=True, notes='zelfde opbouw als Exh'),
    'Tbo': dict(label='Turbo', car_channel='Turbo', car_mode='profile', zip_suffix='Tbo',
                control='TurboRPM', control_factor=1, max_rpm=30000, curves=['Throttle', 'NormInductionPressure'],
                idle=False, dec_loops='single', build=False,
                notes='alleen Acc-loops (~10, tot 26000) + 1 Dec-loop; Dec-sweep is minimaal. In de auto-xml staat '
                      'Turbo als Profile="..." (geen Stock/Street/Sport/Race); koppeling profielnaam -> zip niet geverifieerd'),
    'DSC': dict(label='Compressor (dsc)', car_channel='SuperDSC', car_mode='profile', zip_suffix='DSC',
                control='EngineRPM', control_factor=5, max_rpm=50000, curves=['Throttle', 'NormInductionPressure'],
                idle=False, dec_loops='none', build=False,
                notes='alleen Acc-loops (~9, tot 35000) + minimale Dec-sweep; Profile="..." in auto-xml'),
    'CSC': dict(label='Compressor (csc)', car_channel='SuperCSC', car_mode='profile', zip_suffix='CSC',
                control='EngineRPM', curves=['Throttle', 'NormInductionPressure'], idle=False, dec_loops='none',
                build=False, notes='NIET geverifieerd: aangenomen identiek aan DSC (alleen de naam SuperCSC en het '
                                   'ontbreken van een voorbeeld zip). Controleer met een echte *_CSC.zip'),
    'Trn': dict(label='Transmissie', car_channel='Transmission', car_mode='profile', zip_suffix='Trn',
                control='TransmissionRPM', control_factor=2, min_rpm=1000, max_rpm=50000,
                curves=['NormTransmissionRPM'], idle=True, dec_loops='many', build=False,
                extra_files=['EngineLoop_Acc_<rpm>_ADPCM.wav'],
                notes='Acc- + Dec-loops tot ~10000 rpm, Idle_Dec_<rpm>, plus een EngineLoop_Acc_<rpm> loop die in '
                      'geen txt staat (?). Volumecurve alleen op NormTransmissionRPM; Profile="..." in auto-xml'),
}
CAR_CHANNEL_TO_CODE = {v['car_channel']: k for k, v in CHANNEL_TYPES.items()}
# kanalen in de auto-xml zonder eigen zip
CAR_UNMAPPED = ('InternalL', 'InternalR')

_TXT = re.compile(r'^(?P<ch>[A-Za-z]{3})_(?P<thr>Acc|Dec)_(?P<base>.+)\.txt$')
_ZIP_SUFFIX = re.compile(r'_(?P<ch>[A-Za-z]{3})(?:\.zip)?$')
_LOOP = re.compile(r'^(?P<kind>Acc|Dec|Idle|EngineLoop)(?:_(?P<n>\d+))?_(?:Acc|Dec)_(?P<rpm>\d+)_ADPCM\.wav$', re.I)


def code_from_zip_name(name):
    """'Transmission_F6NM_European_Race_1_Trn.zip' -> 'Trn' (None bij onbekend)."""
    m = _ZIP_SUFFIX.search(name.replace('\\', '/').split('/')[-1])
    return m.group('ch') if m and m.group('ch') in CHANNEL_TYPES else None


def identify_names(names, zip_name=None):
    """Herken een EngineSynth-zip aan de bestandsnamen erin (zip_name is optioneel extra bewijs).

    Geeft dict: channel, label, base, loops {Acc:[rpm..], Dec:[..]}, idle_rpm, engine_loop_rpm, extra, warnings,
    evidence. channel is None als niets past.
    """
    res = dict(channel=None, label=None, base=None, loops={'Acc': [], 'Dec': []}, idle_rpm=None,
               engine_loop_rpm=None, sweeps=[], warnings=[], evidence=[], build_supported=False)
    codes = {}
    for n in names:
        m = _TXT.match(n)
        if m and m.group('ch') in CHANNEL_TYPES:
            codes.setdefault(m.group('ch'), []).append(m.group('base'))
    if len(codes) > 1:
        res['warnings'].append(f'meerdere kanaalprefixen in één zip: {sorted(codes)}')
    code = next(iter(codes), None)
    zcode = code_from_zip_name(zip_name) if zip_name else None
    if code:
        res['evidence'].append(f'txt-prefix {code}_')
    if zcode:
        res['evidence'].append(f'zipnaam eindigt op _{zcode}')
    if code and zcode and code != zcode:
        res['warnings'].append(f'zipnaam zegt {zcode}, txt-bestanden zeggen {code}; txt wint')
    code = code or zcode
    if not code:
        res['warnings'].append('geen <Kanaal>_Acc/Dec_*.txt gevonden: geen EngineSynth-zip?')
        return res
    t = CHANNEL_TYPES[code]
    res.update(channel=code, label=t['label'], build_supported=t['build'],
               base=(codes.get(code) or [None])[0])
    for n in names:
        m = _LOOP.match(n)
        if m:
            kind, rpm = m.group('kind').capitalize(), int(m.group('rpm'))
            if kind == 'Idle':
                res['idle_rpm'] = rpm
            elif kind == 'Engineloop':
                res['engine_loop_rpm'] = rpm
            else:
                res['loops'][kind].append(rpm)
        elif 'Sweep' in n and n.endswith('.wav'):
            res['sweeps'].append(n)
    res['loops']['Acc'].sort()
    res['loops']['Dec'].sort(reverse=True)
    if t['idle'] and res['idle_rpm'] is None:
        res['warnings'].append('geen Idle_Dec_<rpm> loop (wel verwacht voor dit type)')
    if not t['idle'] and res['idle_rpm'] is not None:
        res['warnings'].append(f'idle-loop gevonden, maar {code} heeft die normaal niet')
    nd = len(res['loops']['Dec'])
    if t['dec_loops'] == 'single' and nd > 1:
        res['warnings'].append(f'{nd} Dec-loops, {code} heeft er normaal één')
    if t['dec_loops'] == 'none' and nd:
        res['warnings'].append(f'{nd} Dec-loops, {code} heeft er normaal geen')
    return res


def identify_zip(path):
    with zipfile.ZipFile(path) as z:
        return identify_names(z.namelist(), zip_name=path)


def identify_engine_xml(text):
    """Herken een kanaal-xml (<EngineSynthParameters>) aan ControlParameter en curve-ingangen.

    Eng/Exh/Int zijn in de xml niet van elkaar te onderscheiden (zelfde structuur): dan komt 'EngineFamily'.
    """
    root = ET.fromstring(text.lstrip('﻿').encode('utf-8'))
    if root.tag != 'EngineSynthParameters':
        return dict(kind=None, warnings=[f'root is {root.tag}, geen EngineSynthParameters'])
    ch = root.find('Channel')
    ctl = ch.get('ControlParameter') if ch is not None else None
    curves = [c.get('InputType') for c in root.iter('VolumeCurve')]
    kind, ev = None, [f'ControlParameter={ctl}', f'curves={curves}']
    if ctl == 'TurboRPM':
        kind = 'Tbo'
    elif ctl == 'TransmissionRPM':
        kind = 'Trn'
    elif ctl == 'EngineRPM' and 'NormInductionPressure' in curves:
        kind = 'DSC/CSC'  # supercharger: dsc en csc zijn aan de xml niet te scheiden
    elif ctl == 'EngineRPM':
        kind = 'EngineFamily'  # Eng, Exh of Int
    out = dict(kind=kind, evidence=ev, warnings=[])
    if ch is not None:
        for k in ('MinRPM', 'MaxRPM', 'MasterVolume', 'ControlValueFactor'):
            out[k] = ch.get(k)
    # volume bij gas dicht / laagste toeren, handig voor idle-controle
    for c in root.iter('VolumeCurve'):
        pts = [(float(p.get('Key')), float(p.get('Value'))) for p in c.findall('Point')]
        if c.get('InputType') == 'Throttle' and pts:
            out['throttle_off_vol'], out['throttle_full_vol'] = pts[0][1], pts[-1][1]
        if c.get('InputType') == 'NormEngineRPM' and pts:
            out['norm_rpm_at_idle_vol'] = pts[0][1]
    return out


def identify_car_xml(text):
    """Leest een <AUTO>-Engine.xml: per kanaal welke zip(s) of welk profiel erin staat, plus het type."""
    root = ET.fromstring(text.lstrip('﻿').encode('utf-8'))
    ge = root.find('GranularEngine')
    rows = []
    for c in (ge.findall('Channel') if ge is not None else []):
        name = c.get('Name')
        levels = {k: v for k, v in c.attrib.items() if k in ('Stock', 'Street', 'Sport', 'Race')}
        row = dict(name=name, code=CAR_CHANNEL_TO_CODE.get(name), levels=levels, profile=c.get('Profile'))
        if name in CAR_UNMAPPED and not levels and not row['profile']:
            row['state'] = 'leeg'
        elif levels:
            row['state'] = 'zips per niveau'
            row['zip_codes'] = {lv: code_from_zip_name(z) for lv, z in levels.items()}
            row['single_zip'] = len(set(levels.values())) == 1
        elif row['profile']:
            row['state'] = 'profiel'
        else:
            row['state'] = 'onbekend'
        rows.append(row)
    props = {p.get('Name'): p.get('Value') for p in root.iter('Property')}
    scalar = None
    for p in (ge.findall('Parameter') if ge is not None else []):
        if p.get('Name') == 'RPMScalar':
            scalar = {k: v for k, v in p.attrib.items() if k != 'Name'}
    return dict(channels=rows, properties=props, rpm_scalar=scalar)


def identify_file(path):
    """Eén ingang voor de CLI: zip, kanaal-xml of auto-xml."""
    low = path.lower()
    if low.endswith('.zip'):
        return 'zip', identify_zip(path)
    text = open(path, encoding='utf-8-sig').read()
    if '<ModularCar' in text:
        return 'car-xml', identify_car_xml(text)
    if '<EngineSynthParameters' in text:
        return 'kanaal-xml', identify_engine_xml(text)
    return None, {'warnings': ['onbekend bestandstype']}
