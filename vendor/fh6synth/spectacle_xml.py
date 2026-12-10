"""Spektakel per AUTO via <AUTO>-Engine.xml (ModularCars): knallen, anti-lag, burbles, blow-off, turbo, schakelknal.

Raakt geen gedeelde motor: alleen de profielnamen in de xml van die ene auto veranderen.
Alle profielen bestaan al in mediapc/Audio/cars/ModularCarConfig.xml (RST-pack) of in de game.
Dezelfde tabel staat in Tweak-SpectacleSounds.ps1, zodat Jonas hem daar kan bijregelen.
"""
import re

# Categorie = cilinderindeling van de huidige uitlaatmotor (+ diesel/elektrisch).
# Kies hier gerust andere profielen: zie ModularCarConfig.xml (PartLevelTable Backfire/TurboBOV_*/EngineSynthTurbo/GearCrack).
TWEAKS = {
    'V8':  {'Backfire': 'RST_BF_DE_Modern_V8_AMGTT_S3', 'AntiLag': 'RST_BF_US_Modern_V8_RaceExtreme_S1',
            'TurboBOV': 'RST_BOV_Race_Antilag', 'TurboProfile': 'RST_TBO_Big_SportMax', 'BurblesSuffix': 'Race',
            'Description': 'V8 - harde AMG/RS-knallen, anti-lag op Race'},
    'V10': {'Backfire': 'RST_BF_DE_Modern_V10_Modern_S3', 'AntiLag': 'RST_BF_DE_Modern_V10_Race_S1',
            'TurboBOV': 'RST_BOV_Supercar_Psht', 'TurboProfile': 'RST_TBO_Big_SportMax', 'BurblesSuffix': 'Race',
            'Description': 'V10 - R8/Huracan, scherpe crackles'},
    'V12': {'Backfire': 'RST_BF_SportReference_V12', 'AntiLag': 'RST_BF_DE_Modern_V12_AMGDeep_S1',
            'TurboBOV': 'RST_BOV_Supercar_Psht', 'TurboProfile': 'RST_TBO_Big_SportMax', 'BurblesSuffix': 'Race',
            'Description': 'V12 - diepe AMG-dreunen'},
    'V6':  {'Backfire': 'RST_BF_CompetitionSingle_V6', 'AntiLag': 'RST_BF_DE_Modern_V6_Modern_S3',
            'TurboBOV': 'RST_BOV_Race_Antilag', 'TurboProfile': 'RST_TBO_I6V6_Race', 'BurblesSuffix': 'Race',
            'Description': 'V6 biturbo - pops en harde blow-off'},
    'I6':  {'Backfire': 'RST_BF_DE_Modern_I6_BMWBurbleRace_S2', 'AntiLag': 'RST_BF_DE_Modern_I6_Race_S1',
            'TurboBOV': 'RST_BOV_Euro_I6_Psht', 'TurboProfile': 'RST_TBO_I6V6_Race', 'BurblesSuffix': 'Race',
            'Description': 'I6 - burble-tune'},
    'I5':  {'Backfire': 'RST_BF_DE_Modern_I5_PandB_S4', 'AntiLag': 'RST_BF_DE_Classic_I5_Rally_S1',
            'TurboBOV': 'RST_BOV_Rally_Sututu', 'TurboProfile': 'RST_TBO_I4I5_Race', 'BurblesSuffix': 'Rally',
            'Description': 'Audi 5-cilinder - rally-knallen en sututu'},
    'I4':  {'Backfire': 'RST_BF_DE_Modern_I4_Race_S1', 'AntiLag': 'RST_BF_DE_Classic_I4_Rally_S4',
            'TurboBOV': 'RST_BOV_I4_Euro_HotHatch', 'TurboProfile': 'RST_TBO_I4I5_Race', 'BurblesSuffix': 'Race',
            'Description': 'I4 turbo - hot-hatch pops'},
    'I8':  {'Backfire': 'RST_BF_DE_Classic_I8_Race_S1', 'AntiLag': 'RST_BF_DE_Classic_I8_Race_S1',
            'TurboBOV': None, 'TurboProfile': None, 'BurblesSuffix': 'Race',
            'Description': 'I8 klassieke racer'},
    'Diesel': {'Backfire': None, 'AntiLag': None, 'TurboBOV': 'RST_BOV_Diesel_Psht', 'TurboProfile': 'RST_TBO_Diesel',
               'BurblesSuffix': None, 'Description': 'Diesel - alleen luidere turbo/blow-off'},
}


def category(exh_engine):
    m = re.match(r'^([GDE])_([A-Z]+\d+)', exh_engine or '')
    if not m:
        return None
    fuel, layout = m.groups()
    if fuel == 'E':
        return None
    if fuel == 'D':
        return 'Diesel'
    lay = layout[0] + re.sub(r'\D', '', layout)
    lay = {'F4': 'I4', 'F6': 'I6', 'R2': None, 'W12': 'V12', 'W16': 'V12', 'I3': 'I4', 'F12': 'V12'}.get(lay, lay)
    return lay if lay in TWEAKS else None


def _set_prop(t, name, value):
    if value is None:
        return t
    pat = rf'(<Property Name="{name}" Value=")[^"]*(")'
    if re.search(pat, t):
        return re.sub(pat, rf'\g<1>{value}\g<2>', t)
    return t


def apply(text, valid_burbles=None, force_category=None):
    """Geeft (nieuwe tekst, categorie, wijzigingen)."""
    exh = re.search(r'<Channel Name="Exhaust" Stock="([^"]*)"', text)
    cat = force_category or category(exh.group(1) if exh else '')
    if not cat:
        return text, None, []
    tw = TWEAKS[cat]
    changes = []
    old = text
    for prop in ('Backfire', 'AntiLag', 'TurboBOV'):
        if tw.get(prop):
            text = _set_prop(text, prop, tw[prop])
    if tw.get('TurboProfile'):
        text = re.sub(r'(<Channel Name="Turbo" Profile=")[^"]*(")', rf'\g<1>{tw["TurboProfile"]}\g<2>', text)
    b = re.search(r'<Property Name="Burbles" Value="([^"]*)"', text)
    if b and tw.get('BurblesSuffix') and b.group(1) not in ('None', ''):
        cur = b.group(1)
        base = re.match(r'^(Modern|Classic|Vintage)([A-Z]+\d+|Rotary\d)', cur)
        if base:
            cand = base.group(1) + base.group(2) + tw['BurblesSuffix']
            if valid_burbles is None or cand in valid_burbles:
                text = _set_prop(text, 'Burbles', cand)
    for line_old, line_new in zip(old.splitlines(), text.splitlines()):
        if line_old != line_new:
            changes.append(line_new.strip())
    return text, cat, changes
