"""FH6 'Mijn eigen kopieën' (V3): één gedeelde laag voor alles wat ModLab als eigen kopie in mediapc/ zet.

Principe (Jonas, testronde 5): elke plugin past de game aan via een eigen kopie (media/ blijft origineel, de kopie
staat in mediapc/ en wint), en nieuwe functies bouwen daarop verder. Deze laag houdt bij welke kopieën er zijn,
waar ze vandaan komen en laat ze vanaf één pagina terugzetten of verwijderen.

Voor plugins:
  C.owncopy_register(kind, names, origin, car=None, **extra)
      meldt dat een plugin eigen kopieën (names) heeft gemaakt of bijgewerkt. kind: audio, texture, decal, wheel,
      preset, video, mod (community-mod via Modbeheer), sky (Lucht & tijd), fxsound (FMOD-effectgeluid),
      effect (PopcornFX). origin: korte omschrijving ('eigen kopie per auto', 'build <job>', 'textures: Cars/X.zip', ...).
      Oude vorm C.owncopy_register(names, job, car) (Bouw naar eigen kopie) werkt nog: kind audio.
  C.owncopy_handler(kind, list=fn, revert=fn, delete=fn, on_register=fn)
      list() -> [{id, name, car, names, files, size, when, in_game, actions, note}]
      revert(id, dry_run) / delete(id, dry_run) -> {log: [...], ...}; dry_run toont alleen wat er zou gebeuren.

'Terug naar origineel' = de game gebruikt weer wat er vóór ModLab stond; de kopie blijft bewaard waar dat kan
(audio: banken blijven, opnieuw te gebruiken via Eigen kopie per auto; texturen: klaargezet op de server).
'Verwijder kopie' = terug naar origineel en de kopie zelf weg. Alles met back-up en geweigerd als de game draait
(dat doet de plugin zelf)."""
from __future__ import annotations

import json
import os
import threading
import time

from fastapi import HTTPException, Request

ID = "fh6_mycopies"
NAME = "Mijn eigen kopieën"
OPS = []

KINDS = ("audio", "texture", "decal", "wheel", "preset", "video", "mod", "sky", "fxsound", "effect", "lights")
HISTORY_MAX = 10
REVERTED = "teruggezet naar origineel"


def register(app, C):
    D = C.DATA / "owncopy"
    D.mkdir(parents=True, exist_ok=True)
    REG = D / "registry.json"
    lock = threading.Lock()
    HANDLERS = {}

    def load():
        try:
            return json.loads(REG.read_text())
        except (OSError, ValueError):
            return {}

    def save(r):
        tmp = REG.with_suffix(".tmp")
        tmp.write_text(json.dumps(r, indent=1))
        os.replace(tmp, REG)

    def key(kind, name):
        return f"{kind}:{str(name).lower()}"

    def note(reg, kind, names, origin, car=None, **extra):
        now = time.time()
        for n in names:
            r = reg.setdefault(key(kind, n), {"kind": kind, "name": n, "created": now, "history": []})
            r.update({k: v for k, v in extra.items() if v is not None})
            if car:
                r["car"] = car
            r["origin"], r["updated"] = origin, now
            r["history"] = (r.get("history", []) + [{"origin": origin, "when": now}])[-HISTORY_MAX:]

    def owncopy_register(kind, names=None, origin=None, car=None, **extra):
        if isinstance(kind, (list, tuple, set)):   # oude vorm: (names, job, car) van Bouw naar eigen kopie
            kind, names, origin, car = "audio", list(kind), f"build {names}" if names else "build", origin
        if kind not in KINDS:
            raise ValueError(f"onbekende soort eigen kopie: {kind}")
        names = [str(n) for n in (names or []) if n]
        if not names:
            return
        origin = str(origin or kind)
        with lock:
            reg = load()
            note(reg, kind, names, origin, car, **extra)
            save(reg)
        hook = HANDLERS.get(kind, {}).get("on_register")
        if hook:
            hook(names, origin, car, extra)

    def owncopy_handler(kind, **fns):
        if kind not in KINDS:
            raise ValueError(f"onbekende soort eigen kopie: {kind}")
        HANDLERS.setdefault(kind, {}).update({k: v for k, v in fns.items() if v})

    def owncopy_records(kind):
        """Wat er via owncopy_register gemeld is voor deze soort (voor plugins zonder eigen administratie)."""
        return [r for r in load().values() if r.get("kind") == kind]

    C.owncopy_register = owncopy_register
    C.owncopy_handler = owncopy_handler
    C.owncopy_records = owncopy_records

    MSG = {  # R7-5: eigen meldingen van deze laag ook in het Engels (lang in de body of Accept-Language)
        "kind": ("onbekende soort eigen kopie", "unknown kind of own copy"),
        "id": ("geen kopie gekozen", "no copy chosen"),
        "cant": ("dit kan niet voor deze soort eigen kopie ({k})", "this is not possible for this kind of own copy ({k})"),
        "to": ("to moet source of media zijn", "to must be source or media"),
    }

    def lang_of(body, request):
        lg = str((body or {}).get("lang") or "").lower()
        if lg in ("nl", "en"):
            return lg
        al = (request.headers.get("accept-language") or "") if request is not None else ""
        return "en" if al.lower().startswith("en") else "nl"

    def fail(code, msg, lang, **kw):
        nl, en = MSG[msg]
        raise HTTPException(code, (en if lang == "en" else nl).format(**kw))

    def handler(kind, what, lang="nl"):
        h = HANDLERS.get(kind, {}).get(what)
        if not h:
            fail(400, "cant", lang, k=kind)
        return h

    def err_text(e):
        return str(getattr(e, "detail", None) or e)[:300]

    def merged_history(recs, own=()):
        hist = sorted([h for r in recs for h in r.get("history", [])] + [h for h in own if h.get("when")],
                      key=lambda h: h["when"])
        out = []
        for h in hist:   # dezelfde gebeurtenis uit het register en uit de plugin (created.json) maar één keer
            if out and abs(out[-1]["when"] - h["when"]) < 120 and (
                    out[-1]["origin"].startswith(h["origin"]) or h["origin"].startswith(out[-1]["origin"])):
                if len(h["origin"]) > len(out[-1]["origin"]):   # de uitgebreidste omschrijving houden
                    out[-1] = h
                continue
            out.append(h)
        return out[-HISTORY_MAX:]

    def made_by(hist, fallback):
        made = [h for h in hist if h["origin"] != REVERTED]
        return made[-1]["origin"] if made else fallback

    @app.get("/api/mycopies")
    def listing():
        reg = load()
        items, errors = [], {}
        for kind in KINDS:
            fn = HANDLERS.get(kind, {}).get("list")
            if not fn:
                continue
            try:
                found = fn() or []
            except Exception as e:   # bv. game-bron niet bereikbaar: de andere soorten wel tonen
                errors[kind] = err_text(e)
                continue
            for it in found:
                names = it.get("names") or [it.get("name")]
                recs = [reg[key(kind, n)] for n in names if n and key(kind, n) in reg]
                own = it.get("history") or ([{"origin": it["origin"], "when": it["when"]}]
                                            if it.get("origin") and it.get("when") else [])
                hist = merged_history(recs, own)
                it = {"kind": kind, "car": None, "size": 0, "when": None, "in_game": True,
                      "actions": ["revert", "delete"], **it}
                it["origin"] = made_by(hist, it.get("origin"))
                it["history"] = hist
                if recs and not it.get("when"):
                    it["when"] = max(r.get("updated") or 0 for r in recs) or None
                for p in it.get("parts") or []:   # per kopie (R7-3): eigen herkomst en geschiedenis
                    pr = [reg[key(kind, p["name"])]] if key(kind, p["name"]) in reg else []
                    ph = merged_history(pr, [{"origin": p["origin"], "when": p["when"]}] if p.get("when") else [])
                    p["history"], p["origin"] = ph, made_by(ph, p.get("origin"))
                items.append(it)
        items.sort(key=lambda x: ((x.get("car") or "~").lower(), KINDS.index(x["kind"]), str(x.get("name")).lower()))
        return {"items": items, "kinds": list(KINDS), "errors": errors}

    def act(what, body, request):
        lang = lang_of(body, request)
        kind, cid = str(body.get("kind") or ""), str(body.get("id") or "")
        if kind not in KINDS:
            fail(400, "kind", lang)
        if not cid:
            fail(400, "id", lang)
        dry = bool(body.get("dry_run", True))
        opts = {}
        if body.get("to") is not None:
            if body["to"] not in ("source", "media"):
                fail(400, "to", lang)
            opts["to"] = body["to"]
        if body.get("names"):
            opts["names"] = [str(n) for n in body["names"]][:50]
        res = handler(kind, what, lang)(cid, dry, **opts) or {}
        if not dry:
            names = res.pop("names", None)
            if names is None:
                names = [cid]
            with lock:
                reg = load()
                if what == "delete":
                    for n in names:
                        reg.pop(key(kind, n), None)
                elif names:
                    note(reg, kind, names, REVERTED)
                save(reg)
        return {"kind": kind, "id": cid, "dry_run": dry, **res}

    def owncopy_act(what, kind, cid, dry_run=True, **opts):
        """Voor plugins: hetzelfde als POST /api/mycopies/revert|delete (incl. bijwerken van het register)."""
        return act(what, {"kind": kind, "id": cid, "dry_run": dry_run, **opts}, None)
    C.owncopy_act = owncopy_act

    @app.post("/api/mycopies/revert")
    def revert(body: dict, request: Request):
        return act("revert", body, request)

    @app.post("/api/mycopies/delete")
    def delete(body: dict, request: Request):
        return act("delete", body, request)
