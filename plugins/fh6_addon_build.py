"""FH6 Addon: bouwt een eigen pauzetab en pauzepagina('s) bovenop de Season Changer-mod.

Werkt op drie platte bestanden in mediapc/ die de Season Changer (D3FEKT) meebrengt:

  Stateflow/pause.xml                 de pauze-flow (state machine). Het pauzemenu stuurt de tegel met
                                      LabyrinthCommand (geen enkele standaardtegel gebruikt die) naar de exit
                                      `labyrinth`; die laten we naar onze eigen pagina wijzen.
  UI/Scenes/Anthem/A_PauseMenu.xaml   het pauzemenu. De exe koppelt elke tabknop PART_GROUP_<X> aan het
                                      tegelraster PART_SCOPE_<X>; de mod voegt X = Seasons toe.
  UI/Scenes/Anthem/A_Placeholder.xaml de enige vrij te tekenen pagina (UIPagePlaceholder). De game geeft die
                                      alleen MenuItems[].Text (exit-id in hoofdletters, '_' -> ' '); de kaart
                                      kiest zijn uiterlijk via MappingConverters op die tekst.

Alles wordt opnieuw opgebouwd vanuit een 'basis' (de bestanden zoals ze waren vóór de eerste installatie), zodat
opnieuw installeren nooit dubbel invoegt. We gebruiken alleen states die al in pause.xml staan: seizoenswissel,
fotomodus (weer & tijd), instellingen, drone, kaart, foto's, garage, claxon, statistieken, terug naar de game.
Niets online: de 'weer blijft staan'-optie geldt alleen buiten een netwerksessie.
"""
from __future__ import annotations

import re
from xml.sax.saxutils import escape

PAUSE = "mediapc/Stateflow/pause.xml"
MENU = "mediapc/UI/Scenes/Anthem/A_PauseMenu.xaml"
PAGE = "mediapc/UI/Scenes/Anthem/A_Placeholder.xaml"
FILES = (PAUSE, MENU, PAGE)
MARK = "ModLab FH6 Addon"

MAX_ITEMS = 9          # + Back = 10 transitions (a..j); andere menu-mods gebruiken er ook zoveel
MAX_PAGES = 6
MAX_TILES = 10
ICONS = ("spring", "summer", "autumn", "winter", "none")
SEASONS = {"season_spring": "Spring", "season_summer": "Summer", "season_autumn": "Autumn",
           "season_winter": "Winter"}

# actie -> doel in pause.xml (alle doelen bestaan in de pauze-flow; 'page:<id>' = eigen subpagina)
PAGE_ACTIONS = {
    "season_spring": None, "season_summer": None, "season_autumn": None, "season_winter": None,
    "season_live": None,
    "weather_time": "_set_global_arui_hidden",          # = pauzemenu-exit photo_mode
    "settings": "_settings.enter",
    "drone": "unpause_and_exit_to_copter",
    "map": "_map_wrapper",
    "photos": "photo_gallery",
    "my_cars": "_car_select_garage_pause_menu.enter",
    "horn": "horn",
    "stats": "stats",
    "back_to_game": "unpause_and_exit_to_hud",
    # weer, tijd en verkeer: eigen knopenreeksen (WORLD hieronder), alleen buiten een netwerksessie
    "weather_clear": None, "weather_cloudy": None, "weather_rain": None, "weather_storm": None,
    "world_live": None, "traffic_off": None, "traffic_on": None, "plates": None,
}
# weer: (atmosferische preset uit media/Weather/Presets.xml, ernst, atmosferische natheid, natte weg, neerslag)
WEATHER = {
    "weather_clear": ("Clear", "Clear", "0", "0", "0"),
    "weather_cloudy": ("CloudyA", "Cloudy", "0", "0", "0"),
    "weather_rain": ("ThreateningStormACloudyB", "Threatening", "0.5", "0.5", "0.4"),
    "weather_storm": ("StormBCloudyB", "Storm", "1", "1", "1"),
}
TIME_RE = re.compile(r"time:([01]\d|2[0-3]):([0-5]\d)")
TIME_CHOICES = ["time:05:30", "time:07:00", "time:09:00", "time:12:00", "time:15:00", "time:18:00",
                "time:19:30", "time:21:00", "time:23:00", "time:02:00"]
TRAFFIC_BLOCKER = "ModLabAddon"
# tegels in de pauzetab -> bestaand commando van de pauzepagina
TILE_ACTIONS = {
    "addon_page": "LabyrinthCommand",
    "weather_time": "PhotoModeCommand",
    "settings": "SettingsCommand",
    "drone": "DroneModeCommand",
    "photos": "PhotosCommand",
    "my_cars": "MyCarsCommand",
    "horn": "HornCommand",
    "stats": "StatsCommand",
}
ICON_SRC = "/ForzaUI;component/Textures/Data_Bound/VideoTiles/TILE_ReturnToGame_{}.png"

LABEL_RE = re.compile(r"[A-Z0-9][A-Z0-9 ]{0,23}")
PAGE_ID_RE = re.compile(r"[a-z][a-z0-9_]{0,15}")
TEXT_RE = re.compile(r"[^<>\"\r\n\t{}]{0,120}")


class BuildError(ValueError):
    """Ongeldige instellingen of een basisbestand waarin een verwacht ankerpunt ontbreekt."""


# =====================================================================================================
# Standaardinstellingen
# =====================================================================================================
def default_config(lang="nl"):
    nl = lang != "en"
    L = (lambda a, b: a if nl else b)
    return {
        "lang": "nl" if nl else "en",
        "tab_title": "ADDON",
        "page_title": "FH6 ADDON",
        "page_subtitle": L("KIES EEN OPTIE", "CHOOSE AN OPTION"),
        "photo_weather": "offline",
        "live_resets_weather": True,
        "tiles": [
            {"action": "addon_page", "heading": "FH6 ADDON", "icon": "autumn",
             "desc": L("Seizoenen, weer en tijd en snelkoppelingen op een pagina.",
                       "Seasons, weather and time and shortcuts on one page.")},
            {"action": "weather_time", "heading": L("WEER & TIJD", "WEATHER & TIME"), "icon": "summer",
             "desc": L("Weer en tijd kiezen in fotomodus. Offline blijft het staan na afsluiten.",
                       "Pick weather and time in photo mode. Offline it stays after you exit.")},
            {"action": "settings", "heading": L("INSTELLINGEN", "SETTINGS"), "icon": "winter",
             "desc": L("Grafisch, geluid, besturing.", "Graphics, audio, controls.")},
        ],
        "pages": [
            {"id": "main", "items": [
                {"label": L("SEIZOENEN", "SEASONS"), "action": "page:seasons", "icon": "spring",
                 "desc": L("Lente, zomer, herfst, winter", "Spring, summer, autumn, winter")},
                {"label": L("WEER", "WEATHER"), "action": "page:weer", "icon": "autumn",
                 "desc": L("Helder tot storm (offline)", "Clear to storm (offline)")},
                {"label": L("TIJD", "TIME"), "action": "page:tijd", "icon": "summer",
                 "desc": L("Tijd van de dag (offline)", "Time of day (offline)")},
                {"label": L("VERKEER UIT", "TRAFFIC OFF"), "action": "traffic_off", "icon": "none",
                 "desc": L("Lege wegen (offline)", "Empty roads (offline)")},
                {"label": L("VERKEER AAN", "TRAFFIC ON"), "action": "traffic_on", "icon": "none",
                 "desc": L("Verkeer terug", "Traffic back")},
                {"label": L("FOTOMODUS", "PHOTO MODE"), "action": "weather_time", "icon": "winter",
                 "desc": L("Weer en tijd fijn instellen", "Fine-tune weather and time")},
                {"label": "DRONE", "action": "drone", "icon": "autumn",
                 "desc": L("Vrije camera", "Free camera")},
                {"label": L("NUMMERPLAAT", "LICENSE PLATE"), "action": "plates", "icon": "none",
                 "desc": L("Plaat aanpassen", "Change the plate")},
                {"label": L("TERUG NAAR GAME", "BACK TO GAME"), "action": "back_to_game", "icon": "none",
                 "desc": L("Pauze sluiten", "Close the pause menu")},
            ]},
            {"id": "weer", "items": [
                {"label": L("HELDER", "CLEAR"), "action": "weather_clear", "icon": "summer",
                 "desc": L("Zon, droge weg", "Sun, dry road")},
                {"label": L("BEWOLKT", "CLOUDY"), "action": "weather_cloudy", "icon": "autumn",
                 "desc": L("Grijze lucht", "Grey sky")},
                {"label": L("REGEN", "RAIN"), "action": "weather_rain", "icon": "spring",
                 "desc": L("Regen of sneeuw", "Rain or snow")},
                {"label": "STORM", "action": "weather_storm", "icon": "winter",
                 "desc": L("Zware storm", "Heavy storm")},
                {"label": L("LIVE WEER", "LIVE WEATHER"), "action": "world_live", "icon": "none",
                 "desc": L("Weer en tijd van de game", "The game's weather and time")},
            ]},
            {"id": "tijd", "items": [
                {"label": L("ZONSOPGANG", "SUNRISE"), "action": "time:05:30", "icon": "spring",
                 "desc": "05:30"},
                {"label": L("MIDDAG", "NOON"), "action": "time:12:00", "icon": "summer", "desc": "12:00"},
                {"label": L("ZONSONDERGANG", "SUNSET"), "action": "time:19:30", "icon": "autumn",
                 "desc": "19:30"},
                {"label": L("NACHT", "NIGHT"), "action": "time:23:00", "icon": "winter", "desc": "23:00"},
                {"label": L("LIVE TIJD", "LIVE TIME"), "action": "world_live", "icon": "none",
                 "desc": L("Tijd loopt weer", "Time runs again")},
            ]},
            {"id": "seasons", "items": [
                {"label": L("LENTE", "SPRING"), "action": "season_spring", "icon": "spring",
                 "desc": L("Nat en modderig", "Wet & muddy")},
                {"label": L("ZOMER", "SUMMER"), "action": "season_summer", "icon": "summer",
                 "desc": L("Warm en droog", "Hot & dry")},
                {"label": L("HERFST", "AUTUMN"), "action": "season_autumn", "icon": "autumn",
                 "desc": L("Fris en winderig", "Cool & windy")},
                {"label": "WINTER", "action": "season_winter", "icon": "winter",
                 "desc": L("Sneeuw en ijs", "Snow & ice")},
                {"label": L("LIVE SEIZOEN", "RESTORE TO LIVE"), "action": "season_live", "icon": "none",
                 "desc": L("Terug naar het geplande seizoen", "Back to the scheduled season")},
            ]},
        ],
    }


# =====================================================================================================
# Controle
# =====================================================================================================
def _text(v, what, maxlen=120, upper=False):
    s = " ".join(str(v or "").split())
    if upper:
        s = s.upper()
    if len(s) > maxlen or not TEXT_RE.fullmatch(s):
        raise BuildError(f"{what}: maximaal {maxlen} tekens, zonder < > \" {{ }} of regeleinden")
    return s


def validate(cfg):
    """Controleer en normaliseer de instellingen. Geeft een nieuwe dict terug of gooit BuildError."""
    if not isinstance(cfg, dict):
        raise BuildError("instellingen ontbreken")
    out = {
        "lang": "en" if cfg.get("lang") == "en" else "nl",
        "tab_title": _text(cfg.get("tab_title") or "ADDON", "naam van de tab", 20, upper=True),
        "page_title": _text(cfg.get("page_title") or "FH6 ADDON", "paginatitel", 30, upper=True),
        "page_subtitle": _text(cfg.get("page_subtitle") or "", "ondertitel", 60, upper=True),
        "photo_weather": cfg.get("photo_weather") if cfg.get("photo_weather") in ("offline", "stock") else "offline",
        "live_resets_weather": bool(cfg.get("live_resets_weather", True)),
    }
    if not out["tab_title"]:
        raise BuildError("de tab heeft een naam nodig")

    tiles = []
    for i, t in enumerate(cfg.get("tiles") or []):
        a = (t or {}).get("action")
        if a not in TILE_ACTIONS:
            raise BuildError(f"tegel {i + 1}: onbekende actie '{a}'")
        icon = t.get("icon") if t.get("icon") in ICONS else "summer"
        tiles.append({"action": a, "icon": icon,
                      "heading": _text(t.get("heading") or a.upper(), f"tegel {i + 1} titel", 40, upper=True),
                      "desc": _text(t.get("desc"), f"tegel {i + 1} uitleg", 120)})
    if not tiles:
        raise BuildError("de tab heeft minstens één tegel nodig")
    if len(tiles) > MAX_TILES:
        raise BuildError(f"maximaal {MAX_TILES} tegels in de tab")
    out["tiles"] = tiles

    pages = cfg.get("pages") or []
    if not pages or len(pages) > MAX_PAGES:
        raise BuildError(f"1 tot {MAX_PAGES} pagina's nodig")
    ids, norm = set(), []
    for p in pages:
        pid = str((p or {}).get("id") or "")
        if not PAGE_ID_RE.fullmatch(pid):
            raise BuildError(f"ongeldige pagina-id '{pid}' (kleine letters, cijfers, _)")
        if pid in ids:
            raise BuildError(f"pagina '{pid}' staat er twee keer")
        ids.add(pid)
        norm.append({"id": pid, "items": list((p or {}).get("items") or [])})
    if norm[0]["id"] != "main":
        raise BuildError("de eerste pagina moet 'main' heten")

    labels = {}        # label -> (soort, icoon, uitleg): de converters zijn gedeeld door alle pagina's
    parent = {"main": None}
    for p in norm:
        items, exits = [], set()
        if not p["items"]:
            raise BuildError(f"pagina '{p['id']}' is leeg")
        if len(p["items"]) > MAX_ITEMS:
            raise BuildError(f"pagina '{p['id']}': maximaal {MAX_ITEMS} kaarten (plus Terug)")
        for j, it in enumerate(p["items"]):
            where = f"pagina '{p['id']}', kaart {j + 1}"
            a = str((it or {}).get("action") or "")
            if a.startswith("page:"):
                sub = a[5:]
                if sub not in ids or sub == "main" or sub == p["id"]:
                    raise BuildError(f"{where}: pagina '{sub}' bestaat niet of verwijst naar zichzelf")
                if sub in parent:
                    raise BuildError(f"{where}: pagina '{sub}' wordt al vanaf een andere kaart geopend")
                parent[sub] = p["id"]
            elif a not in PAGE_ACTIONS and not TIME_RE.fullmatch(a):
                raise BuildError(f"{where}: onbekende actie '{a}'")
            label = " ".join(str(it.get("label") or "").upper().split())
            if not LABEL_RE.fullmatch(label) or label == "BACK":
                raise BuildError(f"{where}: naam '{label}' mag alleen A-Z, 0-9 en spaties bevatten "
                                 f"(max. 24 tekens, niet 'BACK')")
            ex = label.replace(" ", "_")
            if ex in exits:
                raise BuildError(f"{where}: naam '{label}' staat twee keer op deze pagina")
            exits.add(ex)
            icon = it.get("icon") if it.get("icon") in ICONS else "none"
            desc = _text(it.get("desc"), f"{where} uitleg", 40)
            kind = _kind(a)
            prev = labels.get(label)
            if prev and prev != (kind, icon, desc):
                raise BuildError(f"{where}: naam '{label}' wordt elders voor iets anders gebruikt; "
                                 f"kies een andere naam")
            labels[label] = (kind, icon, desc)
            items.append({"label": label, "exit": ex, "action": a, "icon": icon, "desc": desc})
        p["items"] = items
    for p in norm[1:]:
        if p["id"] not in parent:
            raise BuildError(f"pagina '{p['id']}' wordt door geen enkele kaart geopend")
    for p in norm:
        p["parent"] = parent[p["id"]]
    out["pages"] = norm
    return out


def _kind(action):
    if action in SEASONS:
        return action
    if action == "season_live":
        return "live"
    return "generic"


# =====================================================================================================
# pause.xml
# =====================================================================================================
def _season_nodes(prefix, forced, resets):
    intro = ('blackout_before_switch="true" intro_state="seasons.internal_season_switch_intro_loading_screen" '
             'outro_state="seasons.internal_season_switch_outro_loading_screen"')
    if forced:
        return [f'<node id="{prefix}" state="pause_cinematic_exit"><exit target="{prefix}_go" /></node>',
                f'<node id="{prefix}_go" state="seasons.transition_to_season" forced="{forced}" {intro}>'
                f'<exit target="unpause_and_exit_to_hud" /></node>']
    first = f"{prefix}_wx_a" if resets else f"{prefix}_go"
    out = [f'<node id="{prefix}" state="pause_cinematic_exit"><exit target="{first}" /></node>']
    if resets:   # zelfde volgorde als de fotomodus-afsluiting: preset wissen, dan het weerschema hervatten
        out += [f'<node id="{prefix}_wx_a" state="global.clear_sky_preset" />',
                f'<node id="{prefix}_wx_b" state="global.module_method_call" module_id="WeatherModule" '
                f'method="ResumeWeatherScript"><exit target="{prefix}_go" /></node>']
    out.append(f'<node id="{prefix}_go" state="seasons.transition_to_timetabled_season" {intro}>'
               f'<exit target="unpause_and_exit_to_hud" /></node>')
    return out


def _chain(prefix, states, last="unpause_and_exit_to_hud"):
    """Knopen die elkaar met een expliciete exit opvolgen: [(state, attributen), ...]."""
    out = []
    for i, (st, attrs) in enumerate(states):
        nxt = f"{prefix}_{i + 1}" if i + 1 < len(states) else last
        a = "".join(f' {k}="{v}"' for k, v in attrs)
        out.append(f'<node id="{prefix}_{i}" state="{st}"{a}><exit target="{nxt}" /></node>')
    return out


def _world_nodes(action, prefix):
    """Weer, tijd, verkeer of nummerplaat. Eerst de pauze verlaten (zoals bij de seizoenen), dan alleen offline
    de wereld aanpassen; in een netwerksessie gebeurt er niets."""
    out = [f'<node id="{prefix}" state="pause_cinematic_exit"><exit target="{prefix}_net" /></node>',
           f'<node id="{prefix}_net" state="network.is_in_network_session">'
           f'<exit id="in_network_session" target="unpause_and_exit_to_hud" />'
           f'<exit id="not_in_network_session" target="{prefix}_0" /></node>']
    detach = [("global.end_time_of_day_network_sync", []),
              ("destination_hub.set_weather_universe", [("universe_id", "Invalid")]),
              ("global.module_method_call", [("module_id", "WeatherModule"), ("method", "PauseWeatherScript")])]
    m = TIME_RE.fullmatch(action)
    if action in WEATHER:
        pr, sev, aw, ew, prec = WEATHER[action]
        steps = detach + [("ml_weather_control", [("enable", "true"), ("preset", pr), ("severity", sev),
                                                  ("atmospheric_wetness", aw), ("environmental_wetness", ew),
                                                  ("precipitation", prec)]),
                          ("global.wait_for_weather_ready", [("reason", "ml_addon_weather")])]
    elif m:
        steps = detach + [("global.stop_time", []), ("global.pause_weather", []),
                          ("global.clear_target_time_of_day", []),
                          ("global.set_time_of_day", [("hours", str(int(m.group(1)))), ("minutes", str(int(m.group(2))))]),
                          ("global.stop_time", [])]
    elif action == "world_live":
        steps = [("ml_weather_control", [("enable", "false")]),
                 ("global.module_method_call", [("module_id", "WeatherModule"), ("method", "EndControlOfWeather")]),
                 ("global.clear_sky_preset", []), ("global.clear_sky", []), ("global.unpause_weather", []),
                 ("global.module_method_call", [("module_id", "WeatherModule"), ("method", "ResumeWeatherScript")]),
                 ("global.start_time", []),
                 ("network.jump_to_weather_universe", [("universe", "OnlineFreeroam")]),
                 ("global.wait_for_weather_ready", [("reason", "ml_addon_live")])]
    elif action == "traffic_off":
        steps = [("global.unload_traffic_cars", []),
                 ("global.ai_spawning_disable_traffic", [("blocker_id", TRAFFIC_BLOCKER)])]
    elif action == "traffic_on":
        steps = [("global.ai_spawning_unblock_traffic", [("blocker_id", TRAFFIC_BLOCKER)]),
                 ("global.request_load_all_traffic", [("max_wait_time", "0.0")]),
                 ("global.start_load_all_traffic", []), ("global.ai_spawning_instant_spawn_traffic", [])]
    elif action == "plates":
        out[1] = out[1].replace(f'target="{prefix}_0"', f'target="{prefix}_show"')
        out.append(f'<node id="{prefix}_show" state="ui_screens.show_license_plate_customisation">'
                   f'<exit id="back" target="unpause_and_exit_to_hud" /></node>')
        return out
    else:
        raise BuildError(f"onbekende actie {action}")
    return out + _chain(prefix, steps)


WEATHER_STATE = """  <!-- {mark}: weer instellen (gedrag SetWeatherControl van de game) -->
  <private_state id="ml_weather_control">
    <parameter id="enable" type="bool" value="true" />
    <parameter id="preset" type="string" value="Clear" />
    <parameter id="severity" type="string" value="Clear" />
    <parameter id="atmospheric_wetness" type="float" value="0" />
    <parameter id="environmental_wetness" type="float" value="0" />
    <parameter id="precipitation" type="float" value="0" />
    <behavior id="SetWeatherControl" enable="{{enable}}" atmospheric_preset="{{preset}}" atmospheric_severity="{{severity}}" atmospheric_wetness="{{atmospheric_wetness}}" environmental_wetness="{{environmental_wetness}}" precipitation_level="{{precipitation}}" />
  </private_state>
"""


def _flow_block(cfg, ind="    "):
    lines = [f"<!-- {MARK} begin (plugins/fh6_addon.py); niet met de hand aanpassen -->"]
    actions, world = [], []
    for p in cfg["pages"]:
        pid = f"ml_page_{p['id']}"
        lines.append(f'<node id="{pid}" state="{pid}_page">')
        for it in p["items"]:
            a = it["action"]
            if a.startswith("page:"):
                target = f"ml_page_{a[5:]}"
            elif a in SEASONS or a == "season_live":
                target = f"ml_ss_{a[7:]}"
                if target not in actions:
                    actions.append(target)
            elif a in WEATHER or a in ("world_live", "traffic_off", "traffic_on", "plates") or TIME_RE.fullmatch(a):
                target = "ml_w_" + re.sub(r"[^a-z0-9]", "", a.replace(":", "_"))
                if (a, target) not in world:
                    world.append((a, target))
            else:
                target = PAGE_ACTIONS[a]
            lines.append(f'  <exit id="{it["exit"]}" target="{target}" />')
        back = "pause_menu.enterback" if not p["parent"] else f"ml_page_{p['parent']}"
        lines.append(f'  <exit id="Back" target="{back}" />')
        lines.append("</node>")
    for t in actions:
        s = t[len("ml_ss_"):]
        lines += _season_nodes(t, SEASONS.get("season_" + s), cfg["live_resets_weather"])
    for a, t in world:
        lines += _world_nodes(a, t)
    lines.append(f"<!-- {MARK} end -->")
    return "".join(f"{ind}{x}\n" for x in lines)


def _page_states(cfg):
    out = [f"  <!-- {MARK}: pagina's (UIPagePlaceholder = A_Placeholder.xaml) -->"]
    for p in cfg["pages"]:
        pid = f"ml_page_{p['id']}"
        exits = [it["exit"] for it in p["items"]] + ["Back"]
        out.append(f'  <private_state id="{pid}_page">')
        out += [f'    <exit id="{e}" />' for e in exits]
        out.append(f'    <node state="{pid}_selector">')
        out += [f'      <exit id="{e}" target=".{e}" />' for e in exits]
        out += ["    </node>", "  </private_state>", f'  <private_state id="{pid}_selector">',
                '    <entry target="." />']
        out += [f'    <exit id="{e}" />' for e in exits]
        out.append('    <behavior id="UIPagePlaceholder">')
        out += [f'      <transition id="{chr(97 + i)}" target=".{e}" />' for i, e in enumerate(exits)]
        out.append("    </behavior>")
        for btn in ("INPUTCMD_UI_CANCEL_PRESS", "INPUTCMD_UI_BACK_PRESS"):
            out += [f'    <behavior id="WaitForButtonPressUnsafe" button="{btn}" context="INPUTCONTEXT_UI">',
                    '      <transition id="onReady" target=".Back" />', "    </behavior>"]
        out.append("  </private_state>")
    out.append(f"  <!-- {MARK} end -->")
    return "\n".join(out) + "\n" + WEATHER_STATE.format(mark=MARK)


def _one(rx, text, what, flags=re.S):
    m = list(re.finditer(rx, text, flags))
    if len(m) != 1:
        raise BuildError(f"{what}: verwacht 1 keer, gevonden {len(m)} keer. Is dit het bestand van de "
                         f"Season Changer-mod?")
    return m[0]


def build_pause(base, cfg):
    if MARK in base:
        raise BuildError("pause.xml bevat al een ModLab-addon: de basis moet de versie van vóór de addon zijn")
    t = base
    # 1. tegel LabyrinthCommand -> onze hoofdpagina
    m = _one(r'(<exit id="labyrinth" target=")([^"]*)(")', t, "pause.xml: exit 'labyrinth' in het pauzemenu")
    t = t[:m.start(2)] + "ml_page_main" + t[m.end(2):]
    # 2. weer na fotomodus: offline laten staan of standaard terugzetten
    m = _one(r'<node id="_should_manipulate_photomode_weather"[^>]*>\s*<exit id="yes" target="([^"]*)"',
             t, "pause.xml: knoop _should_manipulate_photomode_weather")
    if cfg["photo_weather"] == "offline":
        t = t[:m.start(1)] + "ml_keep_weather_check" + t[m.end(1):]
        end = t.index("</node>", m.end()) + len("</node>")
        ind = "\n    "
        node = (f'{ind}<!-- {MARK}: weer en tijd uit fotomodus blijven staan, alleen buiten een netwerksessie -->'
                f'{ind}<node id="ml_keep_weather_check" state="network.is_in_network_session">'
                f'{ind}  <exit id="in_network_session" target="_clear_sky_preset" />'
                f'{ind}  <exit id="not_in_network_session" target="release_cars" />'
                f'{ind}</node>')
        t = t[:end] + node + t[end:]
    else:
        t = t[:m.start(1)] + "_clear_sky_preset" + t[m.end(1):]
    for need in ('id="_clear_sky_preset"', 'id="release_cars"', 'id="stats"', 'id="unpause_and_exit_to_hud"'):
        if need not in t:
            raise BuildError(f"pause.xml: {need} ontbreekt")
    # 3. knopen na de 'stats'-knoop (die eindigt met een eigen exit, dus niets valt in ons blok)
    m = _one(r'[ \t]*<node id="stats" state="ui_screens\.stats">.*?</node>[ \t]*\n', t, "pause.xml: knoop 'stats'")
    t = t[:m.end()] + "\n" + _flow_block(cfg) + t[m.end():]
    # 4. pagina-states vlak voor de laatste </stategroup>
    i = t.rfind("</stategroup>")
    if i < 0:
        raise BuildError("pause.xml: </stategroup> ontbreekt")
    t = t[:i] + _page_states(cfg) + t[i:]
    return t


# =====================================================================================================
# A_PauseMenu.xaml: de tab
# =====================================================================================================
def _spans(n):
    """Verdeel 5 kolommen over n tegels."""
    base, extra = divmod(5, n)
    return [base + (1 if i < extra else 0) for i in range(n)]


def _tab_xaml(cfg, ind):
    tiles = cfg["tiles"]
    rows = [tiles] if len(tiles) <= 5 else [tiles[:(len(tiles) + 1) // 2], tiles[(len(tiles) + 1) // 2:]]
    rspan = 8 // len(rows)
    out = [f"<!-- {MARK}: tab (plugins/fh6_addon.py). De exe koppelt tabknop en raster via de naam: PART_GROUP_ en PART_SCOPE_ + Seasons. -->",
           '<Grid', '    Style="{StaticResource H_Style_Grid_5TileMenu}"', '    x:Name="PART_SCOPE_Seasons">',
           '    <Grid.ColumnDefinitions>'] + ['        <ColumnDefinition Width="*" />'] * 5 + [
           '    </Grid.ColumnDefinitions>', '    <Grid.RowDefinitions>'] + [
           '        <RowDefinition Height="*" />'] * 8 + ['    </Grid.RowDefinitions>']
    n = 0
    for r, row in enumerate(rows):
        col = 0
        for t, span in zip(row, _spans(len(row))):
            n += 1
            icon = t["icon"] if t["icon"] != "none" else "summer"
            out += ['', '    <FZButton',
                    f'        x:Name="PART_Button_Seasons_ML{n}"',
                    '        Style="{StaticResource H_Style_ImageTile}"',
                    '        TileMenuNavigationManager.TextColorScheme="{Static TextColorScheme.Light}"',
                    f'        Grid.Column="{col}"', f'        Grid.Row="{r * rspan}"',
                    f'        Grid.ColumnSpan="{span}"', f'        Grid.RowSpan="{rspan}"',
                    f'        Command="{{Binding {TILE_ACTIONS[t["action"]]}, '
                    'RelativeSource={RelativeSource AncestorType=Page}}">',
                    '        <FZButton.DataContext>', '            <TileMenuDataItem',
                    f'                Heading="{escape(t["heading"], {chr(34): "&quot;"})}"',
                    f'                Description="{escape(t["desc"], {chr(34): "&quot;"})}"',
                    f'                Icon="{ICON_SRC.format(icon.capitalize())}"/>',
                    '        </FZButton.DataContext>', '    </FZButton>']
            col += span
    out.append('</Grid>')
    return "\n".join(ind + x if x else "" for x in out)


def _grid_end(text, start):
    """Index na de </Grid> die bij de <Grid op 'start' hoort."""
    depth = 0
    for m in re.finditer(r"<Grid(?=[\s>])|</Grid>", text[start:]):
        if m.group(0) == "</Grid>":
            depth -= 1
            if depth == 0:
                return start + m.end()
        else:
            depth += 1
    raise BuildError("A_PauseMenu.xaml: einde van het tegelraster niet gevonden")


def build_menu(base, cfg):
    if MARK in base:
        raise BuildError("A_PauseMenu.xaml bevat al een ModLab-addon: de basis moet de versie van vóór de addon zijn")
    t = base
    title = escape(cfg["tab_title"])
    btn = re.search(r'[ \t]*<FZButton(?:(?!<FZButton|>).)*?x:Name="PART_GROUP_Seasons"\s*/>', t, re.S)
    if btn:
        ind = re.match(r"[ \t]*", btn.group(0)).group(0)
        new = (f'{ind}<FZButton\n{ind}    Content="{title}"\n{ind}    Style="{{StaticResource H_Style_TabButton}}"\n'
               f'{ind}    x:Name="PART_GROUP_Seasons" />')
        t = t[:btn.start()] + new + t[btn.end():]
    else:
        m = _one(r"([ \t]*)</FZTabButtonsSelector>", t, "A_PauseMenu.xaml: </FZTabButtonsSelector>")
        ind = m.group(1) + "    "
        new = (f'{ind}<FZButton\n{ind}    Content="{title}"\n{ind}    Style="{{StaticResource H_Style_TabButton}}"\n'
               f'{ind}    x:Name="PART_GROUP_Seasons" />\n')
        t = t[:m.start()] + new + t[m.start():]

    scope = re.search(r'<Grid(?:(?!<Grid|>).)*?x:Name="PART_SCOPE_Seasons"', t, re.S)
    if scope:
        start = scope.start()
        ls = t.rfind("\n", 0, start) + 1
        ind = t[ls:start]
        end = _grid_end(t, start)
        # het commentaar van de mod direct erboven mag mee weg
        before = t[:ls]
        cm = re.search(r"[ \t]*<!--(?:(?!-->).)*-->\s*$", before, re.S)
        if cm and "SEASONS" in cm.group(0).upper():
            ls = cm.start()
        t = t[:ls] + _tab_xaml(cfg, ind).lstrip("\n") + t[end:]
    else:
        m = _one(r'x:Name="PART_MenuContent"', t, "A_PauseMenu.xaml: PART_MenuContent")
        rd = t.index("</Grid.RowDefinitions>", m.end()) + len("</Grid.RowDefinitions>")
        ls = t.rfind("\n", 0, rd) + 1
        ind = re.match(r"[ \t]*", t[ls:]).group(0)
        t = t[:rd] + "\n" + _tab_xaml(cfg, ind) + t[rd:]
    return t


# =====================================================================================================
# A_Placeholder.xaml: de pagina
# =====================================================================================================
def _conv(key, default, entries, ind):
    out = [f'{ind}<local:MappingConverter x:Key="{key}" Default="{escape(default)}">']
    out += [f'{ind}    <local:MappingConverterEntry Key="{escape(k)}" Value="{escape(v, {chr(34): "&quot;"})}" />'
            for k, v in entries]
    out.append(f"{ind}</local:MappingConverter>")
    return out


def _converters(cfg, ind):
    labels = {}
    for p in cfg["pages"]:
        for it in p["items"]:
            labels[it["label"]] = (_kind(it["action"]), it["icon"], it["desc"])
    by = lambda k: [l for l, v in labels.items() if v[0] == k]   # noqa: E731
    seasons = [l for l, v in labels.items() if v[0] in SEASONS]
    generic = by("generic")
    V = "Visible"
    out = [f"{ind}<!-- {MARK}: kaarten per naam (plugins/fh6_addon.py) -->"]
    out += _conv("SS_ItemVis", "Visible", [("BACK", "Collapsed")], ind)
    out += _conv("SS_Season", "Collapsed", [(l, V) for l in seasons], ind)
    out += _conv("SS_Live", "Collapsed", [(l, V) for l in by("live")], ind)
    for a, name in SEASONS.items():
        out += _conv(f"SS_{name}", "Collapsed", [(l, V) for l in by(a)], ind)
    out += _conv("SS_Name", "", [(l, l) for l in seasons], ind)
    out += _conv("SS_Sub", "", [(l, v[2]) for l, v in labels.items()], ind)
    out += _conv("ML_Generic", "Collapsed", [(l, V) for l in generic], ind)
    for ic in ICONS[:4]:
        out += _conv(f"ML_Img_{ic.capitalize()}", "Collapsed",
                     [(l, V) for l in generic if labels[l][1] == ic], ind)
    return "\n".join(out)


GENERIC_CARD = """<!-- ================= {mark}: algemene kaart (320 x 520) ================= -->
<Grid Width="320" Height="520" Margin="0,0,14,0" Visibility="{{Binding Text, Converter={{StaticResource ML_Generic}}}}">
    <Grid>
        <Grid.Clip>
            <RectangleGeometry Rect="0,0,320,520" RadiusX="6" RadiusY="6"/>
        </Grid.Clip>
        <Rectangle>
            <Rectangle.Fill>
                <LinearGradientBrush StartPoint="0,0" EndPoint="0,1">
                    <LinearGradientBrush.GradientStops>
                        <GradientStopCollection>
                            <GradientStop Color="#FF3A2C5A" Offset="0.0"/>
                            <GradientStop Color="#FF1C1530" Offset="1.0"/>
                        </GradientStopCollection>
                    </LinearGradientBrush.GradientStops>
                </LinearGradientBrush>
            </Rectangle.Fill>
        </Rectangle>
{images}
        <Rectangle>
            <Rectangle.Fill>
                <LinearGradientBrush StartPoint="0,0" EndPoint="0,1">
                    <LinearGradientBrush.GradientStops>
                        <GradientStopCollection>
                            <GradientStop Color="#10000000" Offset="0.0"/>
                            <GradientStop Color="#A0000000" Offset="1.0"/>
                        </GradientStopCollection>
                    </LinearGradientBrush.GradientStops>
                </LinearGradientBrush>
            </Rectangle.Fill>
        </Rectangle>
    </Grid>
    <!-- tekst buiten de Clip: in FH6 stopt een Effect binnen een Clip het tekenen van de rest -->
    <TextBlock Style="{{StaticResource SS_Text}}" FontSize="44" HorizontalAlignment="Center" TextAlignment="Center"
               Width="296" TextWrapping="Wrap" Margin="0,170,0,0" Effect="{{StaticResource SS_TitleShadow}}"
               Text="{{Binding Text}}"/>
    <Border VerticalAlignment="Bottom" Height="62" CornerRadius="0,0,6,6" Background="#C8302A33">
        <TextBlock Style="{{StaticResource SS_Text}}" FontSize="24" FontWeight="Normal"
                   HorizontalAlignment="Center" VerticalAlignment="Center"
                   Text="{{Binding Text, Converter={{StaticResource SS_Sub}}}}"/>
    </Border>
    <Border CornerRadius="6" BorderThickness="3" BorderBrush="#E6FFFFFF"/>
    <Grid Opacity="{{Binding Opacity, ElementName=CursorLayer}}">
        <Border CornerRadius="9" BorderThickness="6" Margin="-5" BorderBrush="{{StaticResource SS_Accent}}"
                Effect="{{StaticResource SS_FocusGlow}}"/>
    </Grid>
</Grid>
<!-- {mark} end -->
"""


def build_page(base, cfg):
    if MARK in base:
        raise BuildError("A_Placeholder.xaml bevat al een ModLab-addon: de basis moet de versie van vóór de addon zijn")
    t = base
    # 1. converters vervangen (van SS_ItemVis t/m SS_Sub)
    m = _one(r'([ \t]*)<local:MappingConverter x:Key="SS_ItemVis".*?<local:MappingConverter x:Key="SS_Sub".*?'
             r'</local:MappingConverter>', t, "A_Placeholder.xaml: converters SS_ItemVis..SS_Sub "
                                               "(Season Selector-skin)")
    t = t[:m.start()] + _converters(cfg, m.group(1)) + t[m.end():]
    # 2. algemene kaart vóór de live-kaart
    m = _one(r"([ \t]*)<!-- =+ live season card", t, "A_Placeholder.xaml: live-seizoenkaart")
    ind = m.group(1)
    imgs = "\n".join(
        f'        <Image Stretch="UniformToFill" Visibility="{{Binding Text, Converter={{StaticResource '
        f'ML_Img_{ic.capitalize()}}}}}"\n               Source="{ICON_SRC.format(ic.capitalize())}"/>'
        for ic in ICONS[:4])
    card = GENERIC_CARD.format(mark=MARK, images=imgs)
    t = t[:m.start()] + "".join(ind + x + "\n" if x else "\n" for x in card.splitlines()) + t[m.start():]
    # 3. titel en balken
    m = _one(r'Text="SEASON SELECTOR"', t, "A_Placeholder.xaml: titel SEASON SELECTOR")
    t = t[:m.start()] + f'Text="{escape(cfg["page_title"])}"' + t[m.end():]
    m = _one(r'<Grid HorizontalAlignment="Left" VerticalAlignment="Top" Margin="96,262,0,0" Width="1322"'
             r'(?:(?!</Grid>).)*?Text="CHOOSE A SEASON"', t, "A_Placeholder.xaml: balk CHOOSE A SEASON")
    seg = m.group(0).replace('Width="1322"', 'Width="1742"').replace(
        'Text="CHOOSE A SEASON"', f'Text="{escape(cfg["page_subtitle"])}"')
    t = t[:m.start()] + seg + t[m.end():]
    m = re.search(r'[ \t]*<Grid HorizontalAlignment="Left" VerticalAlignment="Top" Margin="1458,262,0,0"'
                  r'(?:(?!</Grid>).)*?Text="RESTORE LIVE SEASON"(?:(?!</Grid>).)*?</Grid>[ \t]*\n', t, re.S)
    if m:
        t = t[:m.start()] + t[m.end():]
    # 4. kaartenrij in een Viewbox: tot 5 kaarten op ware grootte, meer kaarten worden kleiner zodat alles past
    m = _one(r'<ListBox x:Name="PART_List"[^>]*?/>', t, "A_Placeholder.xaml: ListBox PART_List")
    lb = m.group(0)
    pos = re.search(r'\s*HorizontalAlignment="Left" VerticalAlignment="Top" Margin="96,320,0,0"', lb)
    if not pos:
        raise BuildError("A_Placeholder.xaml: positie van PART_List niet gevonden")
    lb = lb[:pos.start()] + lb[pos.end():]
    t = (t[:m.start()] + f'<Viewbox HorizontalAlignment="Left" VerticalAlignment="Top" Margin="96,320,0,0" '
         f'Width="1742" Height="540" Stretch="Uniform" StretchDirection="DownOnly"><!-- {MARK} -->\n'
         + lb + "\n</Viewbox>" + t[m.end():])
    return t


def build_all(bases, cfg):
    """bases = {PAUSE: tekst, MENU: tekst, PAGE: tekst} -> zelfde sleutels met de nieuwe tekst."""
    cfg = validate(cfg)
    return {PAUSE: build_pause(bases[PAUSE], cfg), MENU: build_menu(bases[MENU], cfg),
            PAGE: build_page(bases[PAGE], cfg)}


def detect(texts):
    """Wat staat er nu in mediapc? texts = {bestand: tekst of None}."""
    p, m, g = texts.get(PAUSE), texts.get(MENU), texts.get(PAGE)
    return {
        "season_changer": bool(p and "dm_seasons" in p) or bool(m and "PART_GROUP_Seasons" in m),
        "addon_installed": any(x and MARK in x for x in (p, m, g)),
        "weather_tweak": bool(p and re.search(r'<exit id="yes" target="(dm|ml)_keep_weather_check"', p)),
        "skin": bool(g and 'x:Key="SS_ItemVis"' in g),
        "foreign_menu": bool(p and "_dvs_" in p) or bool(g and "DM_DEVMENU_SKIN" in g),
    }
