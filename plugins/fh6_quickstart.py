"""Plugin: FH6 Snelstart (intro-video's overslaan).

Bij het opstarten speelt Forza Horizon 6 eerst logo-video's (studio's, uitgever, waarschuwingen). Dat zijn Bink 2-
video's (.bk2) in media/UI/Videos (+ hires/). Net als bij FH6 Logo's & laadschermen zet ModLab een vervangende
video als los bestand in mediapc/UI/Videos (en hires/); media/ blijft origineel.

Vervanging:
  - 'leeg filmpje': een heel korte .bk2 (1 frame, zwart) die Jonas één keer maakt met RAD Video Tools (Bink kan niet
    op Linux/ffmpeg gemaakt worden) en hier uploadt; ModLab bewaart hem en gebruikt hem voor alle intro's.
  - of de kortste video uit de game zelf (geen upload nodig; een paar seconden in plaats van een halve minuut).
Een kapot of leeg (0 byte) bestand gebruikt ModLab bewust niet: dan kan de game vastlopen.

Installeren/terugzetten loopt via fh6_branding (zelfde back-up, bewaarde community-bestanden, weigeren als de game
draait) en verschijnt op 'Mijn eigen kopieën' als soort video.

Welke video's intro's zijn, herkent ModLab aan de naam (T10_MS_Combined = studio-logo's, logo/legal/intro/...);
de lijst toont alle video's met lengte, dus Jonas kan zelf bijkiezen.
"""
from __future__ import annotations

import json
import re
import shutil
import struct
import threading
import time

from fastapi import HTTPException

from plugins import fh6_gamefiles as G

ID = "fh6_quickstart"
NAME = "FH6 Snelstart"
OPS = []

VIDEO_DIR = "media/UI/Videos"
INTRO_RX = re.compile(r"T10_MS_Combined|logo|intro|legal|splash|studio|publisher|playground|turn_?10|esrb|pegi|"
                      r"epilep|photosens|disclaimer|warning|boot|startup", re.I)
OPTIONAL_RX = re.compile(r"opening_cinematic", re.I)
NEVER_RX = re.compile(r"loading|spinner|season|start_screen", re.I)
HEADER = 36


def bink_info(head: bytes):
    """Kop van een Bink-video -> {version, frames, width, height, fps, seconds} of None.
    Opbouw (zoals ffmpeg's bink-demuxer): 4 handtekening, 4 grootte-8, 4 frames, 4 grootste frame, 4 -, 4 breedte,
    4 hoogte, 4 fps-teller, 4 fps-noemer."""
    if len(head) < HEADER or head[:3] not in (b"KB2", b"BIK"):
        return None
    frames, _mx, _x, w, h, num, den = struct.unpack_from("<7I", head, 8)
    if not (0 < w <= 16384 and 0 < h <= 16384 and num and den and frames < 10_000_000):
        return {"version": "bink2" if head[:3] == b"KB2" else "bink1", "frames": None, "width": None,
                "height": None, "fps": None, "seconds": None}
    fps = num / den
    return {"version": "bink2" if head[:3] == b"KB2" else "bink1", "frames": frames, "width": w, "height": h,
            "fps": round(fps, 3), "seconds": round(frames / fps, 2) if fps else None}


def is_intro(name):
    return bool(INTRO_RX.search(name)) and not NEVER_RX.search(name)


def register(app, C):
    root = C.DATA / "quickstart"
    root.mkdir(parents=True, exist_ok=True)
    blank = root / "blank.bk2"
    meta_file, applied_file, cache_file = root / "blank.json", root / "applied.json", root / "headers.json"
    lock = threading.Lock()

    def need(name):
        fn = getattr(C, "branding_" + name, None)
        if not fn:
            raise HTTPException(503, "FH6 Logo's & laadschermen-plugin niet geladen")
        return fn

    def fs():
        if not getattr(C, "game_fs", None):
            raise HTTPException(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)")
        return C.game_fs()

    def load(p, default):
        try:
            return json.loads(p.read_text())
        except (OSError, ValueError):
            return default

    def save(p, data):
        tmp = p.with_suffix(".part")
        tmp.write_text(json.dumps(data, indent=1))
        tmp.replace(p)

    def headers(vids):
        """Bink-kop van elke video (36 bytes per video), bewaard per naam+grootte zodat de game-pc niet steeds
        opnieuw gelezen wordt."""
        cache = load(cache_file, {})
        f = None
        changed = False
        for v in vids:
            k = f"{v['name']}|{v.get('size')}"
            if k in cache:
                continue
            f = f or fs()
            real = f.find(f"{VIDEO_DIR}/{v['name']}.bk2")
            info = None
            if real:
                try:
                    with f.open(real) as fh:
                        info = bink_info(fh.read(HEADER))
                except Exception:
                    info = None
            cache[k] = info
            changed = True
        if changed:
            save(cache_file, cache)
        return cache

    def blank_info():
        m = load(meta_file, {})
        if not blank.is_file():
            return {"present": False}
        return {"present": True, "bytes": blank.stat().st_size, **m}

    @app.get("/api/quickstart/status")
    def status(fresh: bool = False):
        vids = need("videos")(fresh)
        cache = headers(vids)
        applied = load(applied_file, {})
        out = []
        for v in vids:
            info = cache.get(f"{v['name']}|{v.get('size')}") or {}
            out.append({**{k: v.get(k) for k in ("name", "nl", "en", "size", "hires_size", "installed", "staged")},
                        "intro": is_intro(v["name"]), "optional": bool(OPTIONAL_RX.search(v["name"])),
                        "seconds": info.get("seconds"), "frames": info.get("frames"),
                        "width": info.get("width"), "height": info.get("height"),
                        "by_quickstart": v["name"] in applied.get("names", [])})
        shortest = sorted((x for x in out if x["seconds"] and not x["intro"] and not x["optional"]),
                          key=lambda x: x["seconds"])[:5]
        try:
            running = G.game_running(fs())
        except HTTPException:
            running = None
        return {"videos": out, "blank": blank_info(), "applied": applied, "game_running": running,
                "shortest": [{"name": x["name"], "seconds": x["seconds"]} for x in shortest]}

    @app.post("/api/quickstart/blank")
    def blank_upload(body: dict):
        p = C.safe_path(str(body.get("upload") or ""))
        with open(p, "rb") as fh:
            head = fh.read(HEADER)
        if head[:3] == b"BIK":
            raise HTTPException(415, "dit is Bink 1 (.bik); FH6 gebruikt Bink 2 (.bk2)")
        info = bink_info(head)
        if not info or info["version"] != "bink2":
            raise HTTPException(415, "geen Bink 2-video (.bk2): maak er eerst een met RAD Video Tools")
        if info.get("seconds") and info["seconds"] > 5:
            raise HTTPException(400, f"deze video duurt {info['seconds']} s; voor snelstart hoort hij zo kort "
                                     "mogelijk te zijn (1 frame, hooguit een paar seconden)")
        with lock:
            shutil.copyfile(p, blank)
            save(meta_file, {**info, "title": str(body.get("title") or "")[:120], "added": time.time()})
        return blank_info()

    @app.post("/api/quickstart/blank/delete")
    def blank_delete():
        blank.unlink(missing_ok=True)
        meta_file.unlink(missing_ok=True)
        return blank_info()

    @app.post("/api/quickstart/apply")
    def apply(body: dict):
        """{names: [video's], source: 'blank' | 'game', from_game: naam (bij game), dry_run (standaard true)}"""
        vids = {v["name"].lower(): v for v in need("videos")()}
        names = body.get("names")
        if not names:
            names = [v["name"] for v in vids.values() if is_intro(v["name"])]
        names = [str(n) for n in names]
        unknown = [n for n in names if n.lower() not in vids]
        if unknown:
            raise HTTPException(404, f"video('s) niet gevonden in {VIDEO_DIR}: {', '.join(unknown)}")
        if not names:
            raise HTTPException(400, "geen intro-video's gevonden; kies ze zelf in de lijst")
        names = [vids[n.lower()]["name"] for n in names]
        source = str(body.get("source") or "blank")
        if source == "blank":
            if not blank.is_file():
                raise HTTPException(400, "upload eerst een leeg filmpje (.bk2), of kies een korte video uit de game")
            stage = {"names": names, "upload": str(blank), "title": "snelstart: leeg filmpje"}
            what = "leeg filmpje (" + (load(meta_file, {}).get("title") or "blank.bk2") + ")"
        elif source == "game":
            other = str(body.get("from_game") or "")
            if other.lower() not in vids:
                raise HTTPException(404, f"{other}.bk2 staat niet in {VIDEO_DIR}")
            if other.lower() in {n.lower() for n in names}:
                raise HTTPException(400, "een video kan zichzelf niet vervangen")
            stage = {"names": names, "from_game": vids[other.lower()]["name"]}
            what = f"video uit de game: {vids[other.lower()]['name']}"
        else:
            raise HTTPException(400, "bron: blank of game")
        targets = [f"mediapc/UI/Videos/{sub}{n}.bk2" for n in names for sub in ("", "hires/")]
        if body.get("dry_run", True):
            try:
                running = G.game_running(fs())
            except HTTPException:
                running = None
            return {"dry_run": True, "names": names, "source": what, "targets": targets, "game_running": running}
        need("video_stage")(stage)
        res = need("video_install")({"names": names, "dry_run": False, "origin": "snelstart"})
        with lock:
            a = load(applied_file, {})
            a["names"] = sorted(set(a.get("names", [])) | set(names))
            a.update(source=what, when=time.time())
            save(applied_file, a)
        return {**res, "names": names, "source": what}

    @app.post("/api/quickstart/undo")
    def undo(body: dict):
        """Alle door Snelstart vervangen video's terug naar het origineel (of naar wat er vóór ModLab stond)."""
        a = load(applied_file, {})
        names = [str(n) for n in (body.get("names") or a.get("names") or [])]
        if not names:
            return {"dry_run": body.get("dry_run", True), "files": [], "log": ["niets te doen"]}
        dry = body.get("dry_run", True)
        if dry or not getattr(C, "owncopy_act", None):
            res = need("video_uninstall")({"names": names, "dry_run": dry})
        else:   # via Mijn eigen kopieën, zodat ook daar 'teruggezet naar origineel' komt te staan
            G.refuse_if_running(fs())
            res = {"dry_run": False, "files": [], "log": []}
            for n in names:
                r = C.owncopy_act("revert", "video", n, False)
                res["files"] += r.get("files", [])
                res["log"] += r.get("log", [])
        if not dry:
            need("video_unstage")({"names": names})
            with lock:
                a["names"] = [n for n in a.get("names", []) if n not in names]
                save(applied_file, a)
        return {**res, "names": names}
