"""AI-assistent: ReShade-effectgenerator.

Beschrijf hoe het spel eruit moet zien; het model kiest uit een KLEINE vaste shader-set (FH6 crashte eerder met een
overvolle preset) en geeft waarden binnen de grenzen van de shader. ModLab bouwt daaruit zelf de ini (het model
schrijft nooit ruwe ini-tekst), controleert hem met de presetcontrole uit reshade_ingame en toont een diff.
Een bestaande preset wordt nooit overschreven: het resultaat is altijd een nieuwe kopie.
"""
from __future__ import annotations

import difflib
import json
import re

from plugins import reshade_ingame as RI

MAX_EFFECTS_DEFAULT = 8
MAX_EFFECTS_HARD = 12

# Kleine, bewezen set (allemaal in de presets van reshade/fh6). Per parameter: (type, min, max, standaard, uitleg).
CATALOG = {
    "Lightroom@qUINT_lightroom.fx": {
        "what": "colour grading: exposure, contrast, white balance, per-colour saturation",
        "params": {
            "LIGHTROOM_GLOBAL_EXPOSURE": ("float", -1.0, 1.0, 0.0, "exposure"),
            "LIGHTROOM_GLOBAL_CONTRAST": ("float", -1.0, 1.0, 0.0, "contrast"),
            "LIGHTROOM_GLOBAL_SATURATION": ("float", -1.0, 1.0, 0.0, "saturation"),
            "LIGHTROOM_GLOBAL_VIBRANCE": ("float", -1.0, 1.0, 0.0, "vibrance"),
            "LIGHTROOM_GLOBAL_TEMPERATURE": ("float", -1.0, 1.0, 0.0, "white balance: warmer = +0.1..+0.3, cooler = negative; best tool for warm/cold"),
            "LIGHTROOM_GLOBAL_TINT": ("float", -1.0, 1.0, 0.0, "magenta(+)/green(-)"),
            "LIGHTROOM_GLOBAL_BLACK_LEVEL": ("float", -1.0, 1.0, 0.0, "black level"),
            "LIGHTROOM_GLOBAL_WHITE_LEVEL": ("float", -1.0, 1.0, 0.0, "white level"),
            "LIGHTROOM_GLOBAL_SHADOWS_CURVE": ("float", -1.0, 1.0, 0.0, "lift shadows(+)"),
            "LIGHTROOM_GLOBAL_HIGHLIGHTS_CURVE": ("float", -1.0, 1.0, 0.0, "highlights"),
        }},
    "Vibrance@Vibrance.fx": {
        "what": "boost weak colours without oversaturating strong ones",
        "params": {"Vibrance": ("float", -1.0, 1.0, 0.15, "strength")}},
    "Colourfulness@Colourfulness.fx": {
        "what": "colour richness",
        "params": {"colourfulness": ("float", -1.0, 2.0, 0.4, "strength")}},
    "ContrastAdaptiveSharpen@CAS.fx": {
        "what": "clean sharpening (AMD CAS)",
        "params": {"Contrast": ("float", 0.0, 1.0, 0.0, "adaptivity"),
                   "Sharpening": ("float", 0.0, 1.0, 1.0, "amount")}},
    "Bloom@qUINT_bloom.fx": {
        "what": "glow around bright lights, with eye adaptation",
        "params": {"BLOOM_INTENSITY": ("float", 0.0, 10.0, 1.2, "glow strength"),
                   "BLOOM_CURVE": ("float", 0.0, 10.0, 1.5, "threshold curve, higher = only brightest"),
                   "BLOOM_SAT": ("float", 0.0, 5.0, 2.0, "glow saturation"),
                   "BLOOM_ADAPT_STRENGTH": ("float", 0.0, 1.0, 0.5, "eye adaptation strength (tunnel blinding)"),
                   "BLOOM_ADAPT_EXPOSURE": ("float", -5.0, 5.0, 0.0, "adaptation exposure"),
                   "BLOOM_ADAPT_SPEED": ("float", 0.5, 10.0, 2.0, "adaptation speed")}},
    "MXAO@qUINT_mxao.fx": {
        "what": "ambient occlusion: contact shadows, depth (needs depth buffer; costs GPU)",
        "params": {"MXAO_SAMPLE_RADIUS": ("float", 0.5, 20.0, 2.5, "radius"),
                   "MXAO_SSAO_AMOUNT": ("float", 0.0, 3.0, 1.0, "strength"),
                   "MXAO_GLOBAL_RENDER_SCALE": ("float", 0.5, 1.0, 1.0, "render scale (lower = faster)")}},
    "AdaptiveFog@AdaptiveFog.fx": {
        "what": "atmospheric depth haze (needs depth buffer)",
        "params": {"FogColor": ("float3", 0.0, 1.0, [0.9, 0.9, 0.9], "fog colour RGB"),
                   "MaxFogFactor": ("float", 0.0, 1.0, 0.8, "max fog"),
                   "FogCurve": ("float", 0.0, 175.0, 1.5, "fog curve"),
                   "FogStart": ("float", 0.0, 1.0, 0.05, "start distance")}},
    "Curves@Curves.fx": {
        "what": "S-curve contrast",
        "params": {"Contrast": ("float", -1.0, 1.0, 0.65, "contrast")}},
    "DPX@DPX.fx": {
        "what": "cinematic film look",
        "params": {"Strength": ("float", 0.0, 1.0, 0.2, "strength"),
                   "Saturation": ("float", 0.0, 8.0, 3.0, "saturation")}},
    "Clarity2@Clarity2.fx": {
        "what": "local contrast / clarity",
        "params": {"ClarityStrengthTwo": ("float", 0.0, 1.5, 0.4, "strength")}},
    "Vignette@Vignette.fx": {
        "what": "darker corners",
        "params": {"Amount": ("float", -2.0, 1.0, -1.0, "darkness (negative = darker)"),
                   "Radius": ("float", -1.0, 3.0, 2.0, "radius")}},
    "LiftGammaGain@LiftGammaGain.fx": {
        "what": "shadows/midtones/highlights colour balance",
        "params": {"RGB_Lift": ("float3", 0.0, 2.0, [1.0, 1.0, 1.0], "shadow colour [R,G,B]; channels must differ to tint"),
                   "RGB_Gamma": ("float3", 0.1, 3.0, [1.0, 1.0, 1.0], "midtone colour [R,G,B]; channels must differ to tint"),
                   "RGB_Gain": ("float3", 0.0, 2.0, [1.0, 1.0, 1.0], "highlight colour [R,G,B]; warm = [1.05,1.0,0.92], cool = [0.94,1.0,1.06]")}},
}
ORDER = ["MXAO@qUINT_mxao.fx", "AdaptiveFog@AdaptiveFog.fx", "Bloom@qUINT_bloom.fx",
         "Lightroom@qUINT_lightroom.fx", "LiftGammaGain@LiftGammaGain.fx", "Curves@Curves.fx", "DPX@DPX.fx",
         "Vibrance@Vibrance.fx", "Colourfulness@Colourfulness.fx", "Clarity2@Clarity2.fx",
         "ContrastAdaptiveSharpen@CAS.fx", "Vignette@Vignette.fx"]
FH6_DEPTH = ("RESHADE_DEPTH_INPUT_IS_REVERSED=1,RESHADE_DEPTH_INPUT_IS_UPSIDE_DOWN=0,"
             "RESHADE_DEPTH_INPUT_IS_LOGARITHMIC=0,RESHADE_DEPTH_LINEARIZATION_FAR_PLANE=1000.0")

DEFAULT_INSTRUCTION = (
    "You are a ReShade preset designer for Forza Horizon 6 (SDR, 4K, 30 fps). Keep the effect set small and the "
    "look natural unless asked otherwise. Never use more than one heavy depth effect. Prefer subtle values.")


def _key_lookup(name: str) -> str | None:
    """'Vibrance', 'vibrance.fx' of 'Vibrance@Vibrance.fx' -> catalogussleutel."""
    n = (name or "").strip().lower()
    for k in CATALOG:
        t, f = k.split("@")
        if n in (k.lower(), t.lower(), f.lower(), f.lower().removesuffix(".fx")):
            return k
    return None


def catalog_prompt(effects=None, defaults=True) -> str:
    """Catalogus voor het model. Bij het bewerken zonder standaardwaarden: anders kopieert het model die terug
    (zo werd MaxFogFactor 0.22 -> 0.8 en FogColor grijs bij 'warmer')."""
    out = {}
    for k in effects or ORDER:
        c = CATALOG[k]
        out[k] = {"what": c["what"], "params": {p: ({"min": v[1], "max": v[2], "default": v[3], "about": v[4]} if defaults
                                                    else {"min": v[1], "max": v[2], "about": v[4]})
                                                for p, v in c["params"].items()}}
    return json.dumps(out, separators=(",", ":"))


COLOUR_GUIDE = (
    "Colour rules: 'warmer' means shifting the white balance towards orange: raise red, lower blue "
    "(LIGHTROOM_GLOBAL_TEMPERATURE +0.1..+0.3, or LiftGammaGain RGB_Gain like [1.05,1.0,0.92]). 'Cooler' is the "
    "opposite. NEVER give the three RGB channels the same value to change colour: [1.1,1.1,1.1] only makes the image "
    "brighter and greyer, not warmer. 'More vivid' = Vibrance/Colourfulness, 'more contrast' = Curves or "
    "LIGHTROOM_GLOBAL_CONTRAST, 'sharper' = CAS Sharpening 0.3..0.6, 'less sharp' = lower or remove sharpeners. "
    "Change only what the description asks; keep other values. Examples: "
    "'iets warmer' -> {\"technique\": \"Lightroom@qUINT_lightroom.fx\", \"params\": "
    "{\"LIGHTROOM_GLOBAL_TEMPERATURE\": 0.15}}; "
    "'warme zonsondergang' -> Lightroom TEMPERATURE 0.25 + LiftGammaGain RGB_Gain [1.06,1.0,0.9], RGB_Lift [1.02,1.0,0.97]; "
    "'koel en helder' -> Lightroom TEMPERATURE -0.15, EXPOSURE 0.1. "
    "'zachter' / 'softer' means LESS contrast and LESS sharpening (lower Curves Contrast, LIGHTROOM_GLOBAL_CONTRAST, "
    "CAS Sharpening), never more. 'contrastrijker' / 'more contrast' means raising contrast; it is NOT a reason to "
    "remove effects. Do not touch fog (AdaptiveFog), ambient occlusion (MXAO) or bloom unless the description is "
    "about haze/fog/mist, shadows/depth or glow/lights. Only remove an effect when the description asks for it.")


def build_prompt(description: str, instruction: str, base_text: str | None, max_effects: int) -> tuple[str, str]:
    system = (instruction or DEFAULT_INSTRUCTION) + "\n\n" + COLOUR_GUIDE + "\n\n" + (
        "Answer ONLY with JSON: {\"name\": short file name, \"summary_nl\": Dutch 1-2 sentences, "
        "\"summary_en\": English 1-2 sentences, \"effects\": [{\"technique\": key from the catalogue, "
        "\"params\": {param: value}}], \"remove\": [catalogue keys or technique names to switch off]}. "
        f"Use at most {max_effects} effects, only keys and params from this catalogue, values within min/max. "
        "List effects in the order they should run. Catalogue: " + catalog_prompt(defaults=not base_text))
    if base_text:
        secs = RI.ini_sections(base_text)
        techs = RI.split_list(secs.get("", {}).get("Techniques", ""))
        cur = {t: secs.get(RI.tech_file(t)[1], {}) for t in techs}
        user = ("Change this existing preset. Keep everything that the wanted look does not mention. "
                "Only list effects you add or change in 'effects', and in 'params' ONLY the parameters you change "
                "(never repeat unchanged values). Effects that are not in the catalogue stay as they are: do not "
                "list them. Put an effect in 'remove' only if the wanted look asks to switch it off.\n"
                f"Current effects and values: {json.dumps(cur)}\n\nWanted look: {description}")
    else:
        user = f"Create a new preset. Wanted look: {description}"
    return system, user


def _clamp(typ, lo, hi, v):
    if typ == "float3":
        if not isinstance(v, (list, tuple)):
            v = [v, v, v]
        v = [float(x) for x in list(v)[:3]]
        while len(v) < 3:
            v.append(v[-1])
        return [min(max(x, lo), hi) for x in v]
    return min(max(float(v), lo), hi)


def _fmt(typ, v):
    if typ == "float3":
        return ",".join(f"{x:.6f}" for x in v)
    return f"{v:.6f}"


def normalize(plan: dict, max_effects: int, shader_info: dict | None = None, base_techs=None) -> tuple[dict, list]:
    """Model-antwoord -> {effects: [(key, {param: value})], remove: [key], name, summaries}; plus waarschuwingen.
    Onbekende effecten/parameters vallen weg, waarden worden binnen de grenzen gezet."""
    warn = []
    if not isinstance(plan, dict):
        raise ValueError("antwoord is geen JSON-object")
    effects, seen = [], set()
    for e in plan.get("effects") or []:
        if not isinstance(e, dict):
            continue
        name = str(e.get("technique") or e.get("file") or "").strip()
        k = _key_lookup(name)
        if not k:
            low = name.lower()
            in_base = any(low in (t.lower(), t.split("@")[0].lower(), RI.tech_file(t)[1].lower()) for t in base_techs or [])
            if name and low not in ("none", "null") and not in_base:  # effect uit de basis: blijft gewoon staan
                warn.append(f"onbekend effect overgeslagen: {name[:60]}")
            continue
        if k in seen:
            continue
        seen.add(k)
        spec = CATALOG[k]["params"]
        vals = {}
        for p, v in (e.get("params") or {}).items():
            real = next((q for q in spec if q.lower() == str(p).lower()), None)
            if not real:
                warn.append(f"{k}: onbekende parameter {str(p)[:40]} overgeslagen")
                continue
            typ, lo, hi = spec[real][:3]
            info = (shader_info or {}).get((k.split("@")[1], real))
            if info and info.get("min") is not None and info.get("max") is not None:
                lo, hi = max(lo, info["min"]), min(hi, info["max"])
            try:
                cv = _clamp(typ, lo, hi, v)
            except (TypeError, ValueError):
                warn.append(f"{k}: {real} is geen getal")
                continue
            orig = cv if typ == "float3" else float(v)
            if orig != cv:
                warn.append(f"{k}: {real} begrensd tot {lo}..{hi}")
            vals[real] = cv
            if typ == "float3" and len({round(x, 3) for x in cv}) == 1 and abs(cv[0] - 1.0) > 0.005:
                warn.append(f"{k}: {real} heeft drie gelijke kanalen ({cv[0]:g}): dat verandert alleen de helderheid, "
                            "niet de kleur")
        effects.append((k, vals))
    if len(effects) > max_effects:
        warn.append(f"{len(effects)} effecten voorgesteld, beperkt tot {max_effects}")
        effects = effects[:max_effects]
    remove = []
    for r in plan.get("remove") or []:
        k = _key_lookup(str(r))
        remove.append(k or str(r))
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", str(plan.get("name") or "AI_preset")).strip("_")[:48] or "AI_preset"
    return {"effects": effects, "remove": remove, "name": name,
            "summary_nl": str(plan.get("summary_nl") or "")[:600],
            "summary_en": str(plan.get("summary_en") or "")[:600]}, warn


def render_new(norm: dict, description: str) -> str:
    nl = "\r\n"
    techs = [k for k, _ in sorted(norm["effects"], key=lambda e: ORDER.index(e[0]))]
    lines = [f"; ModLab AI-preset: {description[:200].replace(chr(10), ' ')}",
             f"PreprocessorDefinitions={FH6_DEPTH}",
             "Techniques=" + ",".join(techs), "TechniqueSorting=" + ",".join(techs), ""]
    for k, vals in norm["effects"]:
        spec = CATALOG[k]["params"]
        lines.append(f"[{k.split('@')[1]}]")
        merged = {p: _clamp(s[0], s[1], s[2], s[3]) for p, s in spec.items()}
        merged.update(vals)
        for p, v in merged.items():
            lines.append(f"{p}={_fmt(spec[p][0], v)}")
        lines.append("")
    return nl.join(lines) + nl


def _set_list(text: str, key: str, items: list) -> str:
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("["):
            break
        if s.split("=", 1)[0].strip().lower() == key.lower() and "=" in s:
            lines[i] = f"{key}={','.join(items)}"
            return nl.join(lines) + nl
    first = next((i for i, l in enumerate(lines) if l.strip().startswith("[")), len(lines))
    lines.insert(first, f"{key}={','.join(items)}")
    return nl.join(lines) + nl


def render_edit(base_text: str, norm: dict) -> str:
    """Pas een bestaande preset aan: technieken aan/uit, waarden zetten. De rest (commentaar, andere secties,
    eigen effecten buiten de catalogus) blijft staan."""
    g = RI.ini_sections(base_text).get("", {})
    techs = RI.split_list(g.get("Techniques", ""))
    sorting = RI.split_list(g.get("TechniqueSorting", "")) or list(techs)
    rm = {r.lower() for r in norm["remove"]} | {r.split("@")[0].lower() for r in norm["remove"]}
    keep = lambda t: t.lower() not in rm and t.split("@")[0].lower() not in rm  # noqa: E731
    techs, sorting = [t for t in techs if keep(t)], [t for t in sorting if keep(t)]
    text = base_text
    for k, vals in norm["effects"]:
        if k.lower() not in {t.lower() for t in techs}:
            techs.append(k)
        if k.lower() not in {t.lower() for t in sorting}:
            # invoegen vóór het eerste effect dat volgens ORDER later komt
            idx = len(sorting)
            for i, t in enumerate(sorting):
                tk = _key_lookup(t)
                if tk and ORDER.index(tk) > ORDER.index(k):
                    idx = i
                    break
            sorting.insert(idx, k)
        spec = CATALOG[k]["params"]
        sec = k.split("@")[1]
        have = RI.ini_sections(text).get(sec)
        if not have:  # nieuw effect: ook de standaardwaarden meegeven
            full = {p: _clamp(s[0], s[1], s[2], s[3]) for p, s in spec.items()}
            full.update(vals)
            vals = full
        if vals:
            text = RI.ini_set(text, sec, {p: _fmt(spec[p][0], v) for p, v in vals.items()})
    text = _set_list(text, "Techniques", techs)
    text = _set_list(text, "TechniqueSorting", sorting)
    return text


SOFT_RE = re.compile(r"zacht|softer|\bsoft\b|minder contrast|less contrast|minder scherp|less sharp|dromerig|dreamy", re.I)
CONTRAST_RE = re.compile(r"contrastrijk|meer contrast|more contrast|punchy|krachtiger", re.I)
WARM_RE = re.compile(r"warm", re.I)
COOL_RE = re.compile(r"koel|koud|\bcool|\bcold|kouder", re.I)
FOG_RE = re.compile(r"mist|fog|haze|nevel|waas|atmosf|diepte|depth", re.I)
AO_RE = re.compile(r"schaduw|shadow|\bao\b|occlusion|diepte|depth", re.I)
BLOOM_RE = re.compile(r"bloom|gloed|glow|licht|light|verblind|blinding|tunnel", re.I)
REMOVE_RE = re.compile(r"zonder|geen|\bweg\b|verwijder|uitzetten|\buit\b|remove|without|\bno\b|minder effecten|fewer effects",
                       re.I)
CONTRAST_P = {("Curves@Curves.fx", "Contrast"), ("Lightroom@qUINT_lightroom.fx", "LIGHTROOM_GLOBAL_CONTRAST")}
SHARP_P = {("ContrastAdaptiveSharpen@CAS.fx", "Sharpening"), ("Clarity2@Clarity2.fx", "ClarityStrengthTwo")}
TEMP_P = ("Lightroom@qUINT_lightroom.fx", "LIGHTROOM_GLOBAL_TEMPERATURE")
MAX_REMOVE_UNASKED = 0


def _base_val(base_secs, k, p):
    v = (base_secs.get(k.split("@")[1]) or {}).get(p)
    if v is None:
        return None
    try:
        nums = [float(x) for x in v.split(",")]
    except ValueError:
        return None
    return nums if len(nums) > 1 else nums[0]


def guard(norm: dict, base_text: str | None, description: str) -> list:
    """Houd het model bij de beschrijving: geen teruggekopieerde standaardwaarden, geen effecten die de beschrijving
    niet noemt (mist/AO/bloom), richting van contrast/scherpte/temperatuur, geen ongevraagd schrappen.
    Past norm ter plaatse aan en geeft waarschuwingen terug."""
    warn = []
    d = description or ""
    base_secs = RI.ini_sections(base_text) if base_text else {}
    base_techs = RI.split_list(base_secs.get("", {}).get("Techniques", "")) if base_text else []
    in_base = {_key_lookup(t) for t in base_techs} - {None}
    untouched = []
    if not FOG_RE.search(d):
        untouched.append("AdaptiveFog@AdaptiveFog.fx")
    if not AO_RE.search(d):
        untouched.append("MXAO@qUINT_mxao.fx")
    if not BLOOM_RE.search(d):
        untouched.append("Bloom@qUINT_bloom.fx")
    out = []
    for k, vals in norm["effects"]:
        spec = CATALOG[k]["params"]
        if k in untouched and (k in in_base or base_text):
            if vals:
                warn.append(f"{k.split('@')[0]}: niet aangepast (de beschrijving gaat niet over "
                            f"{'mist' if 'Fog' in k else 'schaduw/diepte' if 'MXAO' in k else 'gloed/licht'})")
            continue
        keep = {}
        for p, v in vals.items():
            bv = _base_val(base_secs, k, p) if k in in_base else None
            dflt = spec[p][3]
            if bv is not None and v == dflt and bv != dflt:
                continue  # standaardwaarde teruggekopieerd i.p.v. een echte wijziging
            ref = bv if bv is not None else dflt
            if not isinstance(ref, list) and not isinstance(v, list):
                up, down = v > ref + 1e-6, v < ref - 1e-6
                if SOFT_RE.search(d) and up and ((k, p) in CONTRAST_P or (k, p) in SHARP_P):
                    warn.append(f"{p}: niet verhoogd ({ref:g} -> {v:g}), want 'zachter' = minder contrast/scherpte")
                    continue
                if CONTRAST_RE.search(d) and down and (k, p) in CONTRAST_P:
                    warn.append(f"{p}: niet verlaagd ({ref:g} -> {v:g}), want 'contrastrijker'")
                    continue
                if (k, p) == TEMP_P and ((WARM_RE.search(d) and down) or (COOL_RE.search(d) and up)):
                    warn.append(f"{p}: verkeerde richting ({ref:g} -> {v:g}) genegeerd")
                    continue
            keep[p] = v
        if k in in_base and not keep:
            continue
        out.append((k, keep))
    norm["effects"] = out
    if base_text and norm["remove"]:
        present = [r for r in norm["remove"] if any(r.lower() in (t.lower(), t.split("@")[0].lower()) for t in base_techs)]
        if not REMOVE_RE.search(d) and len(present) > MAX_REMOVE_UNASKED:
            warn.append(f"het model wilde {len(present)} effect(en) uitzetten zonder dat de beschrijving daarom vraagt; "
                        "die blijven staan: " + ", ".join(p.split("@")[0] for p in present[:12]))
            norm["remove"] = []
        elif present:
            warn.append("uitgezet: " + ", ".join(p.split("@")[0] for p in present))
            norm["remove"] = present
        else:
            norm["remove"] = []
    return warn


def unified(a: str, b: str, name_a="origineel", name_b="AI-kopie") -> str:
    return "".join(difflib.unified_diff(a.replace("\r\n", "\n").splitlines(True),
                                        b.replace("\r\n", "\n").splitlines(True), name_a, name_b, n=2))


def generate(llm, description: str, instruction: str, base_text: str | None = None,
             max_effects: int = MAX_EFFECTS_DEFAULT, shader_files: set | None = None,
             shader_info: dict | None = None) -> dict:
    """llm(system, user) -> tekst. Geeft {ini, diff, lint, name, summaries, warnings}."""
    max_effects = max(1, min(int(max_effects or MAX_EFFECTS_DEFAULT), MAX_EFFECTS_HARD))
    system, user = build_prompt(description, instruction, base_text, max_effects)
    from plugins.ai_core import extract_json
    raw = llm(system, user)
    base_techs = RI.split_list(RI.ini_sections(base_text).get("", {}).get("Techniques", "")) if base_text else None
    norm, warn = normalize(extract_json(raw), max_effects, shader_info, base_techs)
    warn += guard(norm, base_text, description)
    if not norm["effects"] and not norm["remove"]:
        raise ValueError("het model stelde geen bruikbare effecten voor; probeer een andere beschrijving of model")
    ini = render_edit(base_text, norm) if base_text else render_new(norm, description)
    lint = RI.lint_preset(ini, shader_files, None)
    n_techs = lint["techniques"]
    if n_techs > MAX_EFFECTS_HARD and not base_text:
        warn.append(f"{n_techs} technieken: meer dan {MAX_EFFECTS_HARD}")
    return {"ini": ini, "diff": unified(base_text or "", ini), "lint": lint, "name": norm["name"],
            "summary_nl": norm["summary_nl"], "summary_en": norm["summary_en"], "warnings": warn,
            "effects": [k for k, _ in norm["effects"]], "removed": norm["remove"]}
