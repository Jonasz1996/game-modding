"""FH6 Lichten: opbouw van DefaultLightControllers.xml uit een 'recept' (pure functies, geen I/O).

Bestand: media/Cars/_library/DefaultLightControllers.xml (los, plat XML, niet versleuteld; een kopie in
mediapc/Cars/_library/ wint). Het bepaalt voor ALLE auto's hoe fel en hoe snel de lampen reageren: per
lichtkanaal (Offset_BrakeLightAmount, Offset_HeadlightAmount, ...) een klein programma met instructies
(mov/mulc/max/lerp/sgc ...) op de invoer van de auto (Brake, BrakeAmount, Headlight, Speed, ...), plus
sequenties voor knipperen (knipperlicht, noodremlicht) en 'slew' (0 = LED, 0.1 = gloeilamp).
De kleur van de lampen staat NIET hier maar per auto (LightPresets.bin en de modelbins in de auto-zip).

Het recept werkt generiek, zodat het ook op een al aangepaste basis (bv. een licht-mod uit Vortex) past:
  - helderheid per groep: verwijzingen naar een invoer (Brake, Headlight, ...) in 'waarde'-instructies worden
    vervangen door een vrije temp die eerst met de factor vermenigvuldigd wordt. Vergelijkingen (sgc/slc/sg/sl)
    blijven op de echte invoer, zodat de logica (bv. dagrijlicht dimmen als de koplampen aan zijn) gelijk blijft;
  - knipperlicht-helderheid: de 'aan'-stappen van sequenties die op IndicatorL/IndicatorR/Hazard reageren;
  - slew: per controller (lampen en knipperlichten apart);
  - knippertijd: de constanten IndicatorOnTime/IndicatorOffTime (SeqIndT1/T2 schalen mee);
  - noodremlicht: Offset_Brakepulse (drempel, minimale snelheid, knippertempo, uit), en optioneel 'op alle
    remlichten': elke controller die Brake leest krijgt dezelfde knipper-sequentie als Offset_Brakepulse.

Alle waarden in de presets zijn eigen keuzes van ModLab (geen bestanden of waarden van anderen overgenomen).
"""
from __future__ import annotations

import copy
import re
import xml.etree.ElementTree as ET

MARK = "ModLab Lichten"

# Groepen die de gebruiker ziet. 'tail' = achterlicht (Headlight/Sidelight in een achterlicht-controller).
GROUPS = {
    "headlight": {"nl": "Dimlicht (koplampen)", "en": "Low beam (headlights)"},
    "highbeam": {"nl": "Grootlicht", "en": "High beam"},
    "drl": {"nl": "Dagrijverlichting", "en": "Daytime running lights"},
    "sidelight": {"nl": "Stadslicht / zijlampen", "en": "Side lights"},
    "tail": {"nl": "Achterlichten", "en": "Tail lights"},
    "brake": {"nl": "Remlichten", "en": "Brake lights"},
    "reverse": {"nl": "Achteruitrijlicht", "en": "Reverse light"},
    "fog": {"nl": "Mistlampen", "en": "Fog lights"},
    "indicator": {"nl": "Knipperlichten", "en": "Indicators"},
}
INPUT_GROUP = {"headlight": "headlight", "highbeam": "highbeam", "daytimerl": "drl", "sidelight": "sidelight",
               "brake": "brake", "reverse": "reverse", "fog": "fog"}
TAIL_WORDS = ("tail", "numberplate")
INDICATOR_INPUTS = {"indicatorl", "indicatorr", "hazard"}
# Welke parameters van een instructie een 'waarde' zijn (vergelijkingen en verhoudingen niet).
VALUE_PARAMS = {"mov": ("p0",), "mul": ("p0", "p1"), "mulc": ("p0",), "max": ("p0", "p1"), "min": ("p0", "p1"),
                "maxc": ("p0",), "minc": ("p0",), "add": ("p0", "p1"), "sub": ("p0", "p1"),
                "madd": ("p0", "p2"), "lerp": ("p0", "p1")}
TEMPS = [f"t{i}" for i in range(8)]
SEQS = [f"seq{i}" for i in range(4)]
PULSE = "Offset_Brakepulse"


class BuildError(ValueError):
    pass


def default_config():
    """'Origineel': niets aanpassen."""
    return {
        "preset": "original",
        "brightness": {g: 1.0 for g in GROUPS},
        "slew": {"lamps": None, "indicator": None},
        "blink": {"on": None, "off": None},
        "brakepulse": {"mode": "original", "threshold": 0.9, "min_speed": 1.0, "period": 0.1},
    }


def preset(name):
    c = default_config()
    c["preset"] = name
    b = c["brightness"]
    if name == "bright":
        for g in b:
            b[g] = 1.5
    elif name == "double":
        for g in b:
            b[g] = 2.0
        b["highbeam"] = 3.0
    elif name == "bulb":
        c["slew"] = {"lamps": 0.12, "indicator": 0.15}
    elif name == "emergency":
        c["brakepulse"] = {"mode": "all", "threshold": 0.85, "min_speed": 8.0, "period": 0.08}
    elif name == "nopulse":
        c["brakepulse"]["mode"] = "off"
    elif name != "original":
        raise BuildError(f"onbekende preset: {name}")
    return c


PRESETS = ["original", "bright", "double", "bulb", "emergency", "nopulse"]


def _num(v, lo, hi, name, allow_none=False):
    if v is None and allow_none:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise BuildError(f"{name}: geen getal")
    if f != f or not lo <= f <= hi:
        raise BuildError(f"{name}: moet tussen {lo} en {hi} liggen")
    return round(f, 4)


def validate(cfg):
    if not isinstance(cfg, dict):
        raise BuildError("recept ontbreekt")
    out = default_config()
    out["preset"] = str(cfg.get("preset") or "custom")[:40]
    br = cfg.get("brightness", {})
    if not isinstance(br, dict):
        raise BuildError("brightness moet een object zijn")
    for g in GROUPS:
        if g in br:
            out["brightness"][g] = _num(br[g], 0, 10, f"helderheid {g}")
    sl = cfg.get("slew") or {}
    for k in ("lamps", "indicator"):
        out["slew"][k] = _num(sl.get(k), 0, 1, f"slew {k}", allow_none=True)
    bl = cfg.get("blink") or {}
    for k in ("on", "off"):
        out["blink"][k] = _num(bl.get(k), 0.05, 2, f"knippertijd {k}", allow_none=True)
    bp = cfg.get("brakepulse") or {}
    mode = bp.get("mode", "original")
    if mode not in ("original", "off", "tune", "all"):
        raise BuildError("noodremlicht: stand moet original, off, tune of all zijn")
    out["brakepulse"] = {"mode": mode,
                         "threshold": _num(bp.get("threshold", 0.9), 0.05, 1.0, "noodremlicht drempel"),
                         "min_speed": _num(bp.get("min_speed", 1.0), 0, 100, "noodremlicht minimale snelheid"),
                         "period": _num(bp.get("period", 0.1), 0.02, 1.0, "noodremlicht knippertempo")}
    return out


# ---------------------------------------------------------------------------------------------------- XML
def parse(text: str):
    try:
        root = ET.fromstring(text, parser=ET.XMLParser(target=ET.TreeBuilder(insert_comments=True)))
    except ET.ParseError as e:
        raise BuildError(f"DefaultLightControllers.xml is geen geldige XML: {e}")
    if root.tag != "LightControllers":
        raise BuildError(f"onverwachte root <{root.tag}> (verwacht LightControllers)")
    return root


def _fmt(v: float) -> str:
    s = f"{v:.4f}".rstrip("0")
    return s + "0" if s.endswith(".") else s


def _f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def controllers(root):
    return [c for c in root if c.tag == "LightController"]


def _is_indicator_seq(seq):
    return any((t.get("input") or "").lower() in INDICATOR_INPUTS for t in seq.findall("Trigger"))


def _group_of(ctrl_name: str, inp: str):
    g = INPUT_GROUP.get(inp.lower())
    if g in ("headlight", "sidelight") and any(w in ctrl_name.lower() for w in TAIL_WORDS):
        return "tail"
    return g


def _used(ctrl, prefix):
    out = set()
    for el in ctrl.iter():
        for k in ("d", "p0", "p1", "p2", "output"):
            v = (el.get(k) or "")
            if v.lower().startswith(prefix):
                out.add(v.lower())
    return out


def _instr(op, d, p0=None, p1=None, p2=None, c=None):
    a = {"op": op, "d": d}
    if p0 is not None:
        a["p0"] = p0
    if p1 is not None:
        a["p1"] = p1
    if p2 is not None:
        a["p2"] = p2
    if c is not None:
        a["c"] = _fmt(c)
    e = ET.Element("Instruction", a)
    return e


def _apply(root, cfg, log):
    br = cfg["brightness"]
    bp = cfg["brakepulse"]
    # constanten: knippertijd
    consts = {(c.get("name") or "").lower(): c for c in root if c.tag == "Constant"}
    on, off = cfg["blink"]["on"], cfg["blink"]["off"]
    if on is not None and "indicatorontime" in consts:
        old_on = _f(consts["indicatorontime"].get("value"), 0.36) or 0.36
        consts["indicatorontime"].set("value", _fmt(on))
        for k in ("seqindt1", "seqindt2"):
            if k in consts:
                consts[k].set("value", _fmt(_f(consts[k].get("value")) * on / old_on))
    if off is not None and "indicatorofftime" in consts:
        consts["indicatorofftime"].set("value", _fmt(off))

    for ctrl in controllers(root):
        name = ctrl.get("output") or ""
        seqs = ctrl.findall("Sequence")
        is_ind = any(_is_indicator_seq(s) for s in seqs)
        # slew
        sl = cfg["slew"]["indicator"] if is_ind else cfg["slew"]["lamps"]
        if sl is not None:
            ctrl.set("slew", _fmt(sl))
        # knipperlicht-helderheid: aan-stappen van knipper-sequenties
        fi = br["indicator"]
        if fi != 1.0:
            for s in seqs:
                if _is_indicator_seq(s):
                    for st in s.findall("Step"):
                        v = _f(st.get("value"))
                        if v > 0:
                            st.set("value", _fmt(v * fi))
        out = ctrl.find("Output")
        if out is None:
            continue
        # noodremlicht zelf
        if name == PULSE and bp["mode"] != "original":
            thr = 1.5 if bp["mode"] == "off" else bp["threshold"]
            for s in seqs:
                for t in s.findall("Trigger"):
                    if (t.get("input") or "").lower() == "brakeamount":
                        t.set("level", _fmt(thr))
                if bp["mode"] != "off":
                    steps = s.findall("Step")
                    if len(steps) == 2 and all(_f(x.get("duration"), -1) > 0 for x in steps):
                        for x in steps:
                            x.set("duration", _fmt(bp["period"]))
            for ins in out.findall("Instruction"):
                if (ins.get("op") or "").lower() == "sgc":
                    p = (ins.get("p0") or "").lower()
                    if p == "brakeamount":
                        ins.set("c", _fmt(thr))
                    elif p == "speed" and bp["mode"] != "off":
                        ins.set("c", _fmt(bp["min_speed"]))
            log.append({"nl": f"{name}: noodremlicht {'uit' if bp['mode'] == 'off' else 'aangepast'}",
                        "en": f"{name}: emergency brake light {'off' if bp['mode'] == 'off' else 'adjusted'}"})
        instrs = out.findall("Instruction")
        # welke invoer moet vervangen worden?
        repl = {}  # invoer (lower) -> (groep, factor)
        reads_brake = False
        for ins in instrs:
            op = (ins.get("op") or "").lower()
            for k in ("p0", "p1", "p2"):
                v = (ins.get(k) or "").lower()
                if v == "brake":
                    reads_brake = True
            for k in VALUE_PARAMS.get(op, ()):
                v = (ins.get(k) or "")
                g = _group_of(name, v)
                if g and br[g] != 1.0:
                    repl[v.lower()] = (g, br[g])
        pulse = bp["mode"] == "all" and reads_brake and name != PULSE
        if not repl and not pulse:
            continue
        free_t = [t for t in reversed(TEMPS) if t not in _used(ctrl, "t")]
        free_s = [s for s in SEQS if s not in _used(ctrl, "seq")]
        if pulse and not free_s:
            log.append({"nl": f"{name}: geen vrije sequentie voor noodremlicht, overgeslagen",
                        "en": f"{name}: no free sequence for the emergency brake light, skipped"})
            pulse = False
        need = len([k for k in repl if not (pulse and k == "brake")]) + (2 if pulse else 0)
        if need > len(free_t):
            log.append({"nl": f"{name}: te weinig vrije registers ({need} nodig), overgeslagen",
                        "en": f"{name}: not enough free registers ({need} needed), skipped"})
            continue
        pre = []
        target = {}
        if pulse:
            sq = free_s[0]
            tb, tc = free_t.pop(0), free_t.pop(0)
            seq = ET.Element("Sequence", {"output": sq, "loop": "true"})
            ET.SubElement(seq, "Trigger", {"input": "BrakeAmount", "level": _fmt(bp["threshold"])})
            ET.SubElement(seq, "Step", {"duration": _fmt(bp["period"]), "value": "1.0"})
            ET.SubElement(seq, "Step", {"duration": _fmt(bp["period"]), "value": "0.0"})
            ctrl.insert(list(ctrl).index(out), seq)
            # tb = lerp(Brake, seq, (BrakeAmount > drempel) * (Speed > minimum))
            pre += [_instr("sgc", tc, "BrakeAmount", c=bp["threshold"]),
                    _instr("sgc", tb, "Speed", c=bp["min_speed"]),
                    _instr("mul", tb, tb, tc),
                    _instr("lerp", tb, "Brake", sq, tb)]
            if "brake" in repl:
                pre.append(_instr("mulc", tb, tb, c=repl.pop("brake")[1]))
            target["brake"] = tb
            log.append({"nl": f"{name}: noodremlicht toegevoegd ({sq})", "en": f"{name}: emergency brake light added ({sq})"})
        for inp, (g, f) in sorted(repl.items()):
            log.append({"nl": f"{name}: {GROUPS[g]['nl'].lower()} × {_fmt(f)}", "en": f"{name}: {GROUPS[g]['en'].lower()} × {_fmt(f)}"})
            t = free_t.pop(0)
            orig = next((ins.get(k) for ins in instrs for k in ("p0", "p1", "p2")
                         if (ins.get(k) or "").lower() == inp), inp)
            pre.append(_instr("mulc", t, orig, c=f))
            target[inp] = t
        for ins in instrs:
            op = (ins.get("op") or "").lower()
            for k in VALUE_PARAMS.get(op, ()):
                v = (ins.get(k) or "").lower()
                if v in target:
                    ins.set(k, target[v])
        for i, e in enumerate(pre):
            out.insert(i, e)


CTRL_RE = re.compile(r'<LightController\b[^>]*\boutput="([^"]*)"[^>]*>.*?</LightController>', re.S)
CONST_RE = re.compile(r'(<Constant\b[^>]*\bname="([^"]*)"[^>]*\bvalue=")([^"]*)(")')
MARK_RE = re.compile(r'[ \t]*<!--\s*' + re.escape(MARK) + r'.*?-->[ \t]*\r?\n?', re.S)


def _ser(el, indent, nl):
    e = copy.deepcopy(el)
    e.tail = None
    ET.indent(e, space="    ", level=0)
    txt = ET.tostring(e, encoding="unicode", short_empty_elements=True)
    return txt.replace("\n", nl + indent)


def build(basis_text: str, cfg: dict) -> str:
    """Nieuwe tekst van DefaultLightControllers.xml. Alleen de controllers en constanten die echt veranderen worden
    herschreven; de rest (commentaar, lege regels, opmaak) blijft letterlijk staan. Bij een recept dat niets
    verandert: basis_text zelf."""
    cfg = validate(cfg)
    if cfg == {**default_config(), "preset": cfg["preset"]}:
        return basis_text
    nl = "\r\n" if "\r\n" in basis_text else "\n"
    text = MARK_RE.sub("", basis_text)          # een eerdere ModLab-markering niet stapelen
    before = parse(text)
    after = copy.deepcopy(before)
    log = []
    _apply(after, cfg, log)
    old = {c.get("output"): c for c in controllers(before)}
    new = {c.get("output"): c for c in controllers(after)}

    def sub_ctrl(m):
        name = m.group(1)
        o, n = old.get(name), new.get(name)
        if o is None or n is None or ET.tostring(o) == ET.tostring(n):
            return m.group(0)
        line_start = text.rfind("\n", 0, m.start()) + 1
        indent = re.match(r"[ \t]*", text[line_start:m.start()]).group(0)
        return _ser(n, indent, nl)

    out = CTRL_RE.sub(sub_ctrl, text)
    consts = {(c.get("name") or ""): c.get("value") for c in after if c.tag == "Constant"}
    out = CONST_RE.sub(lambda m: m.group(1) + (consts.get(m.group(2), m.group(3)) or m.group(3)) + m.group(4), out)
    i = out.find(">", out.find("<LightControllers")) + 1
    mark = f"{nl}    <!-- {MARK}: preset {cfg['preset']} (gebouwd vanuit de basis; media/ is het origineel) -->"
    out = out[:i] + mark + out[i:]
    parse(out)
    return out


def build_log(basis_text: str, cfg: dict):
    cfg = validate(cfg)
    root = parse(basis_text)
    log = []
    _apply(root, cfg, log)
    return log


# ---------------------------------------------------------------------------------------------------- lezen
def simulate(root, name, inputs, seq_values=None):
    """Reken de uitvoer van één controller uit (zonder slew/tijd) voor een invoer-dict, voor tests en de
    'wat doet dit'-tabel. seq_values: {seqN: waarde} (standaard: de eerste stap van elke sequentie)."""
    consts = {(c.get("name") or ""): _f(c.get("value")) for c in root if c.tag == "Constant"}
    ctrl = next((c for c in controllers(root) if c.get("output") == name), None)
    if ctrl is None:
        raise BuildError(f"controller {name} niet gevonden")
    reg = {k.lower(): float(v) for k, v in inputs.items()}
    for s in ctrl.findall("Sequence"):
        steps = s.findall("Step")
        trig = any(reg.get((t.get("input") or "").lower(), 0) > _f(t.get("level"), 0.0) for t in s.findall("Trigger"))
        v = _f(steps[0].get("value")) if steps and trig else 0.0
        reg[(s.get("output") or "").lower()] = (seq_values or {}).get(s.get("output"), v)

    def g(x):
        if x is None:
            return 0.0
        return reg.get(x.lower(), 0.0)

    for ins in ctrl.find("Output").findall("Instruction"):
        op = ins.get("op").lower()
        p0, p1, p2 = g(ins.get("p0")), g(ins.get("p1")), g(ins.get("p2"))
        c = consts.get(ins.get("c"), _f(ins.get("c")))
        r = {"mov": p0, "movc": c, "mul": p0 * p1, "mulc": p0 * c, "max": max(p0, p1), "min": min(p0, p1),
             "maxc": max(p0, c), "minc": min(p0, c), "add": p0 + p1, "sub": p0 - p1, "madd": p0 * p1 + p2,
             "lerp": p0 + (p1 - p0) * p2, "sgc": 1.0 if p0 > c else 0.0, "slc": 1.0 if p0 < c else 0.0,
             "sg": 1.0 if p0 > p1 else 0.0, "sl": 1.0 if p0 < p1 else 0.0,
             "sat": min(1.0, max(0.0, p0)), "frac": p0 % 1.0}.get(op)
        if r is None:
            raise BuildError(f"onbekende instructie {op}")
        reg[ins.get("d").lower()] = r
    return reg.get("output", 0.0)


def describe(text: str):
    """Korte samenvatting van een DefaultLightControllers.xml voor de statuspagina."""
    try:
        root = parse(text)
    except BuildError as e:
        return {"error": str(e)}
    cs = controllers(root)
    consts = {(c.get("name") or ""): c.get("value") for c in root if c.tag == "Constant"}
    slews = sorted({c.get("slew") or "0.0" for c in cs}, key=_f)
    pulse = next((c for c in cs if c.get("output") == PULSE), None)
    thr = None
    if pulse is not None:
        for ins in pulse.iter("Instruction"):
            if (ins.get("op") or "").lower() == "sgc" and (ins.get("p0") or "").lower() == "brakeamount":
                thr = _f(ins.get("c"))
    full = {"Brake": 1, "BrakeAmount": 1, "Headlight": 1, "Highbeam": 1, "DayTimeRL": 1, "Sidelight": 1,
            "Reverse": 1, "Fog": 1, "Speed": 30}
    levels = {}
    for key, ctrl in (("brake", "Offset_BrakeLightAmount"), ("headlight", "Offset_HeadlightAmount"),
                      ("highbeam", "Offset_HighBeamAmount"), ("tail", "Offset_TaillightAmount"),
                      ("reverse", "Offset_ReverseLightAmount"), ("fog", "Offset_FogLightAmount"),
                      ("drl", "Offset_DayTimeRLAmount"), ("sidelight", "Offset_SidelightAmount")):
        try:
            levels[key] = round(simulate(root, ctrl, {**full, "BrakeAmount": 0.5}), 3)
        except (BuildError, AttributeError, TypeError):
            pass
    pulsing_all = sum(1 for c in cs if c.get("output") != PULSE and any(
        (t.get("input") or "").lower() == "brakeamount" for s in c.findall("Sequence") for t in s.findall("Trigger")))
    return {"controllers": len(cs), "slew": slews, "indicator_on": consts.get("IndicatorOnTime"),
            "indicator_off": consts.get("IndicatorOffTime"),
            "pulse_threshold": thr, "pulse_works": thr is not None and thr < 1.0,
            "pulse_everywhere": pulsing_all, "levels": levels,
            "modlab": any(c.tag is ET.Comment and MARK in (c.text or "") for c in root)}
