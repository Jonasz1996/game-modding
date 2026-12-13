"""AI-assistent: motorgeluid. Uit een beschrijving ("rauwe V8 met veel uitlaat, stil stationair") stelt het model voor:
  * zoekopdrachten voor YouTube/Freesound (als er nog geen geschikte opname is);
  * welke opname uit de werksessie van FH6 Audio welke rol krijgt (Idle/Acc/Dec per Exh/Eng/Int);
  * de mix (idle luider x, Acc/Dec in dB, piek in dBFS).
Het voorstel is alleen een plan: het wordt als kopie bewaard en verandert de werksessie of de game niet.
"""
from __future__ import annotations

import json
import re

PARTS = ("Exh", "Eng", "Int")
ROLES = ("Idle", "Acc", "Dec")
MIX = {  # sleutel: (min, max, standaard, uitleg)
    "idle_gain": (0.25, 8.0, 2.0, "idle louder factor (x)"),
    "acc_db": (-12.0, 6.0, 0.0, "acceleration loops gain dB"),
    "dec_db": (-12.0, 6.0, -2.0, "deceleration loops gain dB"),
    "peak_db": (-6.0, 0.0, -1.0, "peak normalisation dBFS"),
}
DEFAULT_INSTRUCTION = (
    "You are a sound designer for Forza Horizon 6 engine sound mods. Pick real recordings of the right engine type, "
    "prefer clean onboard or exhaust recordings without music or talking, and keep the mix natural.")


GLOSSARY = ("Terms: 'Acc' = on throttle / accelerating; 'Dec' = off throttle / lift-off / engine braking "
            "(Dutch: 'gas loslaten', 'gas los', 'uitrollen'); 'Idle' = stationary idle (Dutch: 'stationair'); "
            "'knetters'/'ploffen' = crackles/pops (backfire on lift-off). notes_en must be a faithful English "
            "translation of notes_nl.")


def same_car(a: str, b: str) -> bool:
    return bool(a) and bool(b) and a.strip().lower() == b.strip().lower()


def build_prompt(description: str, instruction: str, recs: list, vehicle: str = "", engine: str = "",
                 car: dict | None = None) -> tuple[str, str]:
    system = (instruction or DEFAULT_INSTRUCTION) + "\n\n" + (
        "Answer ONLY with JSON: {\"queries\": {\"youtube\": [up to 4 search strings], \"freesound\": [up to 3]}, "
        "\"assign\": [{\"part\": one of " + "/".join(PARTS) + ", \"role\": one of " + "/".join(ROLES) +
        ", \"rec\": number of a recording from the list, \"why\": short reason}] (only roles that have a fitting recording; never use null), "
        "\"mix\": {" + ", ".join(f"\"{k}\": {v[0]}..{v[1]} ({v[3]})" for k, v in MIX.items()) + "}, "
        "\"notes_nl\": Dutch 1-3 sentences, \"notes_en\": English 1-3 sentences}. "
        "Only assign recordings that fit; leave a role out if nothing fits and add a search query instead. "
        "Search strings: car make, model, engine, and words like 'exhaust', 'revving', 'onboard', 'cold start'. "
        "The search strings MUST be about the chosen car (make and model), never about another car. "
        "Recordings marked other_car=true are of a different car: never assign them. " + GLOSSARY)
    lst = [{"rec": i + 1, "label": r.get("label", ""), "source": (r.get("origin") or {}).get("kind", ""),
            "title": (r.get("origin") or {}).get("title", ""), "channel": (r.get("origin") or {}).get("channel", ""),
            "unused": bool(r.get("unused")), "car": r.get("vehicle") or "unknown",
            "other_car": bool(vehicle and r.get("vehicle") and not same_car(vehicle, r.get("vehicle")))}
           for i, r in enumerate(recs[:40])]
    car = car or {}
    carline = car.get("name") or vehicle or "unknown"
    extra = ", ".join(f"{k}: {car[k]}" for k in ("layout", "aspiration", "family", "fuel") if car.get(k))
    user = (f"Chosen car: {carline}" + (f" (code {vehicle})" if vehicle else "") + (f"; {extra}" if extra else "") +
            f". Engine: {engine or 'unknown'}.\n"
            f"Recordings in the current session: {json.dumps(lst, ensure_ascii=False)}\n\nWanted sound: {description}")
    return system, user


def normalize(plan: dict, recs: list, vehicle: str = "", car: dict | None = None) -> tuple[dict, list]:
    warn = []
    if not isinstance(plan, dict):
        raise ValueError("antwoord is geen JSON-object")
    q = plan.get("queries") or {}
    queries = {"youtube": [str(x)[:120] for x in (q.get("youtube") or []) if str(x).strip()][:4],
               "freesound": [str(x)[:120] for x in (q.get("freesound") or []) if str(x).strip()][:3]}
    assign, seen = [], set()
    for a in plan.get("assign") or []:
        if not isinstance(a, dict):
            continue
        if a.get("rec") in (None, "", 0, "0") or str(a.get("rec")).strip().lower() in ("null", "none"):
            continue  # model laat een rol bewust leeg: geen waarschuwing
        part = next((p for p in PARTS if p.lower() == str(a.get("part", "Exh")).lower()[:3]), None)
        role = next((r for r in ROLES if r.lower() == str(a.get("role", "")).lower()), None)
        try:
            idx = int(a.get("rec")) - 1
        except (TypeError, ValueError):
            idx = -1
        if not part or not role:
            warn.append(f"onbekend onderdeel/rol overgeslagen: {a.get('part')}/{a.get('role')}")
            continue
        if not 0 <= idx < len(recs):
            warn.append(f"{part} {role}: opname {a.get('rec')} bestaat niet in de sessie")
            continue
        if (part, role) in seen:
            continue
        r = recs[idx]
        if vehicle and r.get("vehicle") and not same_car(vehicle, r["vehicle"]):
            warn.append(f"{part} {role}: '{r.get('label', '')}' is een opname van {r['vehicle']}, niet van {vehicle}: "
                        "overgeslagen")
            continue
        seen.add((part, role))
        assign.append({"part": part, "role": role, "path": r.get("path"), "label": r.get("label", ""),
                       "why": str(a.get("why") or "")[:200]})
    name = (car or {}).get("name") or ""
    toks = name.split()
    words = [w.lower() for w in toks[:1] + [t for t in toks[1:] if not re.fullmatch(r"(19|20)\d\d", t)]] if name else []
    if name and len(words) > 1:  # merk + minstens één modelwoord bekend
        def about_car(q):
            ql = q.lower().replace("-", " ")
            return any(w in ql for w in words)
        dropped = [q for k in queries for q in queries[k] if not about_car(q)]
        for k in queries:
            queries[k] = [q for q in queries[k] if about_car(q)]
        if dropped:
            warn.append("zoekopdrachten over een andere auto weggelaten: " + "; ".join(dropped[:4]))
        base = " ".join(t for t in toks if not re.fullmatch(r"(19|20)\d\d", t))
        if not queries["youtube"]:
            queries["youtube"] = [f"{base} exhaust sound onboard", f"{base} revving cold start"]
        if not queries["freesound"]:
            queries["freesound"] = [f"{base} engine"]
    mix = {}
    for k, (lo, hi, dflt, _) in MIX.items():
        v = (plan.get("mix") or {}).get(k, dflt)
        try:
            fv = float(v)
        except (TypeError, ValueError):
            fv = dflt
        cv = min(max(fv, lo), hi)
        if cv != fv:
            warn.append(f"mix {k} begrensd tot {lo}..{hi}")
        mix[k] = round(cv, 2)
    missing = [f"{p} {r}" for p in ("Exh",) for r in ROLES if (p, r) not in seen]
    if missing and not queries["youtube"] and not queries["freesound"]:
        warn.append("geen opname voor " + ", ".join(missing) + " en geen zoekopdracht voorgesteld")
    return {"queries": queries, "assign": assign, "mix": mix, "missing": missing,
            "notes_nl": str(plan.get("notes_nl") or "")[:800], "notes_en": str(plan.get("notes_en") or "")[:800]}, warn


def generate(llm, description, instruction, recs, vehicle="", engine="", car=None) -> dict:
    from plugins.ai_core import extract_json
    system, user = build_prompt(description, instruction, recs, vehicle, engine, car)
    norm, warn = normalize(extract_json(llm(system, user)), recs, vehicle, car)
    norm["car"] = (car or {}).get("name", "")
    norm["warnings"] = warn
    return norm
