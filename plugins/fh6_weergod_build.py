"""Weergod: opbouw van de weerbestanden uit een 'recept' (pure functies, geen I/O).

Bestanden (eigen kopie in mediapc/Weather/, het origineel in media/ blijft staan):
  WeatherManager.ppr   binair (plugins/fh6_ppr.py): weertype-kansen per seizoen, bliksem (kans, frequentie,
                       zichtbare schichten via StrikeParticle, grootte, flits, kleur), regen, wind, kans op
                       een 'speciale storm' per seizoen (Storm.Probability).
  StormEffects.xml     welke camera-effecten tijdens zo'n speciale storm spelen. In FH6 verwijst dit bestand
                       naar effecten die niet (meer) bestaan (WTHR_DustStorm_..., WTHR_TropicalStorm_...); Weergod
                       zet er effecten in die wel in media/PopcornFX.zip staan, per seizoen.

Alle waarden in de presets zijn eigen keuzes van ModLab. De namen van de game-effecten (amb_lightning*.pkfx,
amb_cam_desertcan_blownsand_01.pkfx, ...) komen uit de inhoudsopgave van media/PopcornFX.zip (13-12-2026).
"""
from __future__ import annotations

import copy
import re

from plugins.fh6_ppr import Ppr, PprError, scale_curve

SEASONS = ["Summer", "Autumn", "Winter", "Spring"]
SEASON_NL = {"Summer": "Zomer", "Autumn": "Herfst", "Winter": "Winter", "Spring": "Lente"}
KINDS = ["clear", "cloudy", "threatening", "storm"]
CHANCE_FIELD = {"clear": "Chances.Clear", "cloudy": "Chances.Cloudy", "threatening": "Chances.Threatening",
                "storm": "Chances.Storm"}

# Bliksemeffecten die in media/PopcornFX.zip staan (particles/weather/lightning/*.pkfx)
BOLTS = ["auto", "AMB_Lightning", "AMB_LightningWide", "AMB_LightningStrong", "AMB_LightningStrongWide",
         "AMB_LightningStrongWide_Loop", "Lightning_Fork"]

# Speciale stormen: camera-effecten uit media/PopcornFX.zip, per seizoen
SPECIALS = {
    "sand": {"effects": ["AMB_Cam_DesertCan_BlownSand_01", "CAM_Screen_Dust_01"], "default_seasons": ["Summer"],
             "nl": "Zandstorm", "en": "Sand storm"},
    "snow": {"effects": ["AMB_Cam_IceVol_BlownSnow_01", "CAM_Screen_Snow"], "default_seasons": ["Winter"],
             "nl": "Sneeuw-/ijsstorm", "en": "Snow/ice storm"},
    "sakura": {"effects": ["Cam_Falling_CherryBlossom_01"], "default_seasons": ["Spring"],
               "nl": "Kersenbloesemstorm", "en": "Cherry blossom storm"},
    "leaves": {"effects": ["Cam_Falling_Leaves_01"], "default_seasons": ["Autumn"],
               "nl": "Bladerenstorm", "en": "Leaf storm"},
}
MARK = "ModLab Weergod"


class BuildError(ValueError):
    """Fout met een Nederlandse (str) en een Engelse tekst (.en)."""

    def __init__(self, nl, en=None):
        super().__init__(nl)
        self.en = en or nl


EN_SEASON = {"Summer": "Summer", "Autumn": "Autumn", "Winter": "Winter", "Spring": "Spring"}
KIND_LABEL = {"clear": ("helder", "clear"), "cloudy": ("bewolkt", "cloudy"),
              "threatening": ("dreigend", "threatening"), "storm": ("storm", "storm")}


def _mix(clear, cloudy, threatening, storm):
    return {"clear": clear, "cloudy": cloudy, "threatening": threatening, "storm": storm}


def _special(on=False, seasons=None, chance=0.3):
    return {"on": on, "seasons": seasons, "chance": chance}


def default_config():
    """'Origineel': niets aanpassen."""
    return {
        "preset": "original",
        "mix": {"on": False, "seasons": {s: _mix(90, 5, 5, 0) for s in SEASONS}},
        "lightning": {"mode": "original", "chance": 50, "frequency": 1.0, "size": 1.0, "flash": 1.0,
                      "tint": "", "bolt": "auto", "mask": 2},
        "rain": 1.0,
        "wind": 1.0,
        "specials": {k: _special(False, list(v["default_seasons"])) for k, v in SPECIALS.items()},
        "storm_mode": "replace",
    }


def preset(name):
    c = default_config()
    c["preset"] = name
    if name == "original":
        return c
    if name == "lively":       # af en toe onweer met zichtbare schichten
        c["mix"] = {"on": True, "seasons": {s: _mix(62, 18, 13, 7) for s in SEASONS}}
        c["lightning"].update(mode="visible", chance=55, frequency=1.0, size=1.15, flash=0.4)
        c["rain"], c["wind"] = 1.2, 1.2
    elif name == "thunder":    # onweerseizoen
        c["mix"] = {"on": True, "seasons": {s: _mix(40, 20, 22, 18) for s in SEASONS}}
        c["lightning"].update(mode="visible", chance=85, frequency=1.7, size=1.4, flash=0.5)
        c["rain"], c["wind"] = 1.6, 1.6
    elif name == "god":        # alles wat kan
        c["mix"] = {"on": True, "seasons": {s: _mix(30, 20, 22, 28) for s in SEASONS}}
        c["lightning"].update(mode="visible", chance=100, frequency=2.4, size=1.8, flash=0.6, tint="#d9d4ff")
        c["rain"], c["wind"] = 2.0, 2.2
        for k in SPECIALS:
            c["specials"][k]["on"] = True
            c["specials"][k]["chance"] = 0.45
    else:
        raise BuildError(f"onbekende preset: {name}", f"unknown preset: {name}")
    return c


PRESETS = ["original", "lively", "thunder", "god"]


def _num(v, lo, hi, label):
    """label = (nl, en)."""
    nl, en = label
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise BuildError(f"{nl}: geen getal", f"{en}: not a number")
    if x != x or not lo <= x <= hi:
        raise BuildError(f"{nl}: moet tussen {lo} en {hi} liggen", f"{en}: must be between {lo} and {hi}")
    return x


STORM_MODES = ("replace", "add")


def validate(cfg):
    if not isinstance(cfg, dict):
        raise BuildError("recept ontbreekt", "recipe missing")
    base = default_config()
    out = copy.deepcopy(base)
    out["preset"] = str(cfg.get("preset") or "custom")[:20]
    m = cfg.get("mix") or {}
    out["mix"]["on"] = bool(m.get("on"))
    for s in SEASONS:
        src = (m.get("seasons") or {}).get(s) or base["mix"]["seasons"][s]
        out["mix"]["seasons"][s] = {k: _num(src.get(k, 0), 0, 100, (f"{SEASON_NL[s]} {KIND_LABEL[k][0]}",
                                                                    f"{EN_SEASON[s]} {KIND_LABEL[k][1]}")) for k in KINDS}
        if out["mix"]["on"] and sum(out["mix"]["seasons"][s].values()) <= 0:
            raise BuildError(f"{SEASON_NL[s]}: de kansen mogen niet allemaal 0 zijn",
                             f"{EN_SEASON[s]}: the chances cannot all be 0")
    li = cfg.get("lightning") or {}
    L = out["lightning"]
    L["mode"] = li.get("mode", L["mode"])
    if L["mode"] not in ("original", "off", "flash", "visible"):
        raise BuildError("bliksem: onbekende stand", "lightning: unknown mode")
    L["chance"] = _num(li.get("chance", L["chance"]), 0, 100, ("bliksem: kans", "lightning: chance"))
    L["frequency"] = _num(li.get("frequency", L["frequency"]), 0.25, 4, ("bliksem: frequentie", "lightning: frequency"))
    L["size"] = _num(li.get("size", L["size"]), 0.3, 3, ("bliksem: grootte", "lightning: size"))
    L["flash"] = _num(li.get("flash", L["flash"]), 0, 2, ("bliksem: flits", "lightning: flash"))
    tint = str(li.get("tint") or "")
    if tint and not re.fullmatch(r"#[0-9a-fA-F]{6}", tint):
        raise BuildError("bliksem: kleur moet #rrggbb zijn", "lightning: colour must be #rrggbb")
    L["tint"] = tint.lower()
    L["bolt"] = li.get("bolt", "auto")
    if L["bolt"] not in BOLTS:
        raise BuildError("bliksem: onbekend effect", "lightning: unknown effect")
    L["mask"] = int(_num(li.get("mask", 2), 0, 2, ("bliksem: masker", "lightning: sky mask")))
    out["rain"] = _num(cfg.get("rain", 1.0), 0.3, 3, ("regen", "rain"))
    out["wind"] = _num(cfg.get("wind", 1.0), 0.3, 3, ("wind", "wind"))
    out["storm_mode"] = cfg.get("storm_mode", "replace")
    if out["storm_mode"] not in STORM_MODES:
        raise BuildError("stormen: onbekende manier (vervangen of toevoegen)", "storms: unknown mode (replace or add)")
    sp = cfg.get("specials") or {}
    if not isinstance(sp, dict):
        raise BuildError("speciale stormen: ongeldige lijst", "special storms: invalid list")
    unknown = sorted(set(sp) - set(SPECIALS))
    if unknown:
        raise BuildError("onbekende speciale storm: " + ", ".join(map(str, unknown)) + " (kan: " + ", ".join(SPECIALS) + ")",
                         "unknown special storm: " + ", ".join(map(str, unknown)) + " (allowed: " + ", ".join(SPECIALS) + ")")
    for k in SPECIALS:
        src = sp.get(k) or {}
        nl, en = SPECIALS[k]["nl"], SPECIALS[k]["en"]
        seasons = src.get("seasons", out["specials"][k]["seasons"])
        if not isinstance(seasons, list) or any(s not in SEASONS for s in seasons):
            raise BuildError(f"{nl}: onbekend seizoen", f"{en}: unknown season")
        out["specials"][k] = {"on": bool(src.get("on")), "seasons": [s for s in SEASONS if s in seasons],
                              "chance": _num(src.get("chance", 0.3), 0, 1, (f"{nl}: kans", f"{en}: chance"))}
        if out["specials"][k]["on"] and not out["specials"][k]["seasons"]:
            raise BuildError(f"{nl}: kies minstens één seizoen", f"{en}: pick at least one season")
    return out


# ============================================================================== WeatherManager.ppr
def season_block(doc: Ppr, season: str):
    if season == "Summer":
        return doc.block("Summer", "WeatherManager")
    return doc.block(season, "WeatherGeneralSeasonOverride")


def lightning_blocks(doc: Ppr):
    return doc.blocks_of("LightningRumble")


def auto_bolt(name: str) -> str:
    strong, wide = "Strong" in name, ("Wide" in name or "C2C" in name)
    return ("AMB_LightningStrongWide" if strong and wide else "AMB_LightningStrong" if strong
            else "AMB_LightningWide" if wide else "AMB_Lightning")


def _scale_vec(v, f):
    return [x * f for x in v]


def build_manager(basis: bytes, cfg: dict) -> bytes:
    """Nieuwe WeatherManager.ppr uit de basis + recept. Bij 'origineel' komt de basis ongewijzigd terug."""
    doc = Ppr.parse(basis)
    try:
        _apply(doc, cfg)
    except PprError as e:
        raise BuildError(f"WeatherManager.ppr heeft een onverwachte opbouw: {e}", f"WeatherManager.ppr has an unexpected layout: {e}")
    out = doc.dump()
    return basis if out == basis else out


def _apply(doc: Ppr, cfg: dict):
    summer = season_block(doc, "Summer")
    # ---- weertype-kansen per seizoen
    if cfg["mix"]["on"]:
        for s in SEASONS:
            blk = season_block(doc, s)
            for k in KINDS:
                if doc.has(blk, CHANCE_FIELD[k]):
                    doc.set(blk, CHANCE_FIELD[k], cfg["mix"]["seasons"][s][k])
    # ---- speciale storm per seizoen
    for s in SEASONS:
        ps = [v["chance"] for v in cfg["specials"].values() if v["on"] and s in v["seasons"]]
        if ps:
            doc.set(season_block(doc, s), "Storm.Probability", max(ps))
    # ---- regen en wind
    if cfg["rain"] != 1.0:
        for s in SEASONS:
            blk = season_block(doc, s)
            for fname in ("Rain.ParticleEmissionRate", "Rain.MistOpacity"):
                if doc.has(blk, fname):
                    doc.set(blk, fname, scale_curve(doc.get(blk, fname), cfg["rain"], lo=0))
            if doc.has(blk, "Rain.ParticleOpacity") and cfg["rain"] < 1:
                doc.set(blk, "Rain.ParticleOpacity", scale_curve(doc.get(blk, "Rain.ParticleOpacity"), cfg["rain"], lo=0))
    if cfg["wind"] != 1.0:
        w = cfg["wind"]
        for fname, hi in (("WindField.GustNoise.Intensities", 1.5), ("WindField.GlobalNoise.Ranges", 1.5),
                          ("WindField.PerlinNoise.Intensity", 2.0)):
            doc.set(summer, fname, scale_curve(doc.get(summer, fname), w, lo=0, hi=hi))
        doc.set(summer, "WindField.GlobalNoise.Speed", scale_curve(doc.get(summer, "WindField.GlobalNoise.Speed"),
                                                                   min(w, 2.0), lo=0))
    # ---- bliksem
    L = cfg["lightning"]
    if L["mode"] == "original":
        return
    if L["mode"] == "off":
        for k, v in (("None", 100), ("Light", 0), ("Moderate", 0), ("Severe", 0)):
            doc.set(summer, f"Lightning.Chances.{k}", v)
        return
    c = L["chance"]
    for k, v in (("None", 100 - c), ("Light", c * 0.40), ("Moderate", c * 0.35), ("Severe", c * 0.25)):
        doc.set(summer, f"Lightning.Chances.{k}", round(v, 3))
    f = L["frequency"]
    if f != 1.0:
        for t in ("Lightning.StrikeTimer", "Lightning.RumbleTimer"):
            doc.set(summer, t + ".TriggerDelay", scale_curve(doc.get(summer, t + ".TriggerDelay"), 1 / f, lo=0))
            doc.set(summer, t + ".DelayBetweenSpawns",
                    scale_curve(doc.get(summer, t + ".DelayBetweenSpawns"), 1 / f, lo=0))
            ch = doc.get(summer, t + ".NumberSpawned")
            for c_ in ch:
                for key in c_["keys"]:
                    key[1] = float(min(12, round(key[1] * f)))
            doc.set(summer, t + ".NumberSpawned", ch)
    tint = None
    if L["tint"]:
        tint = [int(L["tint"][i:i + 2], 16) / 255 for i in (1, 3, 5)]
    for blk in lightning_blocks(doc):
        name = doc.s(blk.name)
        strike = name.startswith("Strike")
        if L["size"] != 1.0 and doc.has(blk, "Size"):
            doc.set(blk, "Size", _scale_vec(doc.get(blk, "Size"), L["size"]))
        if L["flash"] != 1.0:
            for fname in ("FogLightIntensity", "DiffuseLightIntensity"):
                if doc.has(blk, fname):
                    doc.set(blk, fname, _scale_vec(doc.get(blk, fname), L["flash"]))
            if doc.has(blk, "SkyIntensity"):
                doc.set(blk, "SkyIntensity", scale_curve(doc.get(blk, "SkyIntensity"), L["flash"], lo=0))
        if tint:
            for fname in ("Tint", "LightingTint"):
                if doc.has(blk, fname):
                    a = doc.get(blk, fname)
                    doc.set(blk, fname, tint + a[3:])
        if L["mode"] == "visible" and strike:
            doc.set(blk, "StrikeParticle", auto_bolt(name) if L["bolt"] == "auto" else L["bolt"])
            if doc.has(blk, "Mask"):
                doc.set(blk, "Mask", L["mask"])


def describe_manager(data: bytes):
    """Korte samenvatting voor de UI (huidige waarden)."""
    doc = Ppr.parse(data)
    summer = season_block(doc, "Summer")
    out = {"seasons": {}, "lightning": {}, "bolts": {}}
    for s in SEASONS:
        blk = season_block(doc, s)
        out["seasons"][s] = {k: round(doc.get(blk, CHANCE_FIELD[k]), 2) for k in KINDS if doc.has(blk, CHANCE_FIELD[k])}
        out["seasons"][s]["special"] = round(doc.get(blk, "Storm.Probability"), 3)
    out["lightning"] = {k: round(doc.get(summer, f"Lightning.Chances.{k}"), 2)
                        for k in ("None", "Light", "Moderate", "Severe")}
    for blk in lightning_blocks(doc):
        if doc.has(blk, "StrikeParticle") and doc.get(blk, "StrikeParticle"):
            out["bolts"][doc.s(blk.name)] = doc.get(blk, "StrikeParticle")
    return out


# ============================================================================== StormEffects.xml
BUNDLE_RE = re.compile(r"(<EffectBundle\b[^>]*>)(.*?)(</EffectBundle>)", re.S)


def effects_xml(cfg, indent="        ", nl="\n"):
    lines = [f"{indent}<!-- {MARK} -->"]
    for k, sp in cfg["specials"].items():
        if not sp["on"]:
            continue
        for eff in SPECIALS[k]["effects"]:
            lines.append(f'{indent}<Effect Name="{eff}">')
            lines.append(f'{indent}    <Conditions>')
            lines.append(f'{indent}       <Seasons Allow="{",".join(sp["seasons"])}" />')
            lines.append(f'{indent}    </Conditions>')
            lines.append(f'{indent}</Effect>')
    return nl.join(lines)


def build_storm(basis_text: str, cfg: dict) -> str:
    """Vervang de inhoud van elke EffectBundle door de gekozen effecten, of voeg ze toe (storm_mode 'add'), alleen
    als er een speciale storm aan staat.
    Commentaar en opmaak buiten de bundels blijven staan."""
    if not any(v["on"] for v in cfg["specials"].values()):
        return basis_text
    nl = "\r\n" if "\r\n" in basis_text else "\n"
    if not BUNDLE_RE.search(basis_text):
        raise BuildError("StormEffects.xml bevat geen EffectBundle", "StormEffects.xml contains no EffectBundle")
    body = effects_xml(cfg, nl=nl)
    if cfg.get("storm_mode") == "add":
        # bestaande effecten (bv. van een Vortex-mod) blijven staan; de onze komen achteraan in elke bundel
        return BUNDLE_RE.sub(lambda m: m.group(1) + m.group(2).rstrip() + nl + body + nl + "    " + m.group(3),
                             basis_text)
    return BUNDLE_RE.sub(lambda m: m.group(1) + nl + body + nl + "    " + m.group(3), basis_text)
