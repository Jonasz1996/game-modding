"""FH6 'Mijn eigen kopieën' (V3): één gedeelde laag voor alles wat ModLab als eigen kopie in mediapc/ zet.

Principe (Jonas, testronde 5): elke plugin past de game aan via een eigen kopie (media/ blijft origineel, de kopie
staat in mediapc/ en wint), en nieuwe functies bouwen daarop verder. Deze laag houdt bij welke kopieën er zijn,
waar ze vandaan komen en laat ze vanaf één pagina terugzetten of verwijderen.

Voor plugins:
  C.owncopy_register(kind, names, origin, car=None, **extra)
      meldt dat een plugin eigen kopieën (names) heeft gemaakt of bijgewerkt. kind: audio, texture, decal, wheel,
      preset. origin: korte omschrijving ('eigen kopie per auto', 'build <job>', 'textures: Cars/X.zip', ...).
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

from fastapi import HTTPException

ID = "fh6_mycopies"
NAME = "Mijn eigen kopieën"
OPS = []

KINDS = ("audio", "texture", "decal", "wheel", "preset")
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

    def handler(kind, what):
        h = HANDLERS.get(kind, {}).get(what)
        if not h:
            raise HTTPException(400 if kind in KINDS else 404, f"dit kan niet voor deze soort eigen kopie ({kind})")
        return h

    def err_text(e):
        return str(getattr(e, "detail", None) or e)[:300]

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
                hist = sorted((h for r in recs for h in r.get("history", [])), key=lambda h: h["when"])[-HISTORY_MAX:]
                made = [h for h in hist if h["origin"] != REVERTED]
                it = {"kind": kind, "car": None, "size": 0, "when": None, "in_game": True,
                      "actions": ["revert", "delete"], **it}
                it["origin"] = made[-1]["origin"] if made else it.get("origin")
                it["history"] = hist
                if recs and not it.get("when"):
                    it["when"] = max(r.get("updated") or 0 for r in recs) or None
                items.append(it)
        items.sort(key=lambda x: ((x.get("car") or "~").lower(), KINDS.index(x["kind"]), str(x.get("name")).lower()))
        return {"items": items, "kinds": list(KINDS), "errors": errors}

    def act(what, body):
        kind, cid = str(body.get("kind") or ""), str(body.get("id") or "")
        if kind not in KINDS:
            raise HTTPException(400, "onbekende soort eigen kopie")
        if not cid:
            raise HTTPException(400, "geen kopie gekozen")
        dry = bool(body.get("dry_run", True))
        res = handler(kind, what)(cid, dry) or {}
        if not dry:
            names = res.pop("names", None) or [cid]
            with lock:
                reg = load()
                if what == "delete":
                    for n in names:
                        reg.pop(key(kind, n), None)
                else:
                    note(reg, kind, names, REVERTED)
                save(reg)
        return {"kind": kind, "id": cid, "dry_run": dry, **res}

    @app.post("/api/mycopies/revert")
    def revert(body: dict):
        return act("revert", body)

    @app.post("/api/mycopies/delete")
    def delete(body: dict):
        return act("delete", body)
