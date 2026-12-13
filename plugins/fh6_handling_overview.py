"""FH6 Handling-overzicht: wat staat er per auto en globaal als eigen versie in mediapc/ op de game-pc.

Alleen lezen. Per auto: eigen car-zip in mediapc/Cars (met .bak's van eerdere versies) en of er een eigen
motor-xml in mediapc/Audio/ModularCars staat. Globaal: ondergrond-, banden-effect- en FFB-overrides.
De echte rij-eigenschappen per auto staan in de versleutelde media/Stripped/gamedbRC.slt en zijn hier dus niet
te zien of te bewerken (bewust: geen ontsleuteling).
"""
from __future__ import annotations

import json
import re

from fastapi import HTTPException

from plugins import fh6_gamefiles as G

ID = "fh6_handling_overview"
NAME = "FH6 Handling-overzicht"
OPS = []

GLOBAL = [
    ("mediapc/Physics/NatalSurfaceTypes.xml", "media/Physics/NatalSurfaceTypes.xml", "Grip en stuurgevoel per ondergrond"),
    ("mediapc/Physics/TireEffectsDefinitions.xml", "media/Physics/TireEffectsDefinitions.xml", "Banden-effecten (rook, sporen)"),
    ("mediapc/ControllerFFB.ini", "media/ControllerFFB.ini", "Force feedback (standaard)"),
    ("mediapc/Cars/_library/GlobalCarAttributes.xml", None, "Schade, regen op de ruit e.d. (alle auto's)"),
]
BAK_RE = re.compile(r"^(?P<code>.+?)\.zip\.bak(\.\d+)?$", re.I)


def register(app, C):
    def game():
        if not getattr(C, "game_fs", None):
            raise HTTPException(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)")
        return C.game_fs()

    def entries(g, rel):
        real = g.find(rel)
        if not real:
            return None, []
        return real, g.listdir(real)

    @app.get("/api/handling/overview")
    def overview():
        g = game()
        try:
            cars_dir, cars = entries(g, "mediapc/Cars")
            mc_dir, mc = entries(g, "mediapc/Audio/ModularCars")
            _, wheel = entries(g, "mediapc/wheeltunablesettingspc")
            glob = []
            for rel, orig, label in GLOBAL:
                real = g.find(rel)
                glob.append({"path": real or rel, "label": label, "override": bool(real),
                             "size": g.size(real) if real else None, "original": orig})
            glob.append({"path": "mediapc/wheeltunablesettingspc/", "label": "Force feedback per stuurmodel",
                         "override": bool(wheel), "count": sum(1 for e in wheel if not e.is_dir), "original": None})
            running = G.game_running(g)
        except HTTPException:
            raise
        except Exception as e:
            from plugins.fh6_cars import fs_error
            raise fs_error(e)
        zips, baks = {}, {}
        for e in cars:
            if e.is_dir:
                continue
            m = BAK_RE.match(e.name)
            if m:
                baks[m.group("code").lower()] = baks.get(m.group("code").lower(), 0) + 1
            elif e.name.lower().endswith(".zip"):
                zips[e.name[:-4].lower()] = {"name": e.name, "size": e.size}
        audio = {e.name[:-len("-Engine.xml")].lower() for e in mc if not e.is_dir and e.name.endswith("-Engine.xml")}
        try:
            idx = json.loads((C.DATA / "cars" / "index.json").read_text())
            codes = [c["code"] for c in idx.get("cars", [])]
        except (OSError, ValueError):
            codes = []
        known = {c.lower() for c in codes}
        codes += sorted(z["name"][:-4] for k, z in zips.items() if k not in known)
        rows = []
        for code in codes:
            k = code.lower()
            rows.append({"code": code, "car_zip": zips.get(k), "baks": baks.get(k, 0), "audio_xml": k in audio,
                         "in_index": k in known})
        vortex = any(e.name == "__folder_managed_by_vortex" for e in cars + mc)
        return {"source": g.desc, "game_running": running, "vortex": vortex, "global": glob, "cars": rows,
                "car_zips": len(zips), "audio_xmls": len(audio), "indexed": bool(known),
                "note": "Rij-eigenschappen per auto (vermogen, gewicht, banden, overbrenging) staan in de "
                        "versleutelde gamedbRC.slt en worden niet gelezen. Gebruik het tuning-blad voor de "
                        "instellingen in het tuningmenu van de game."}
