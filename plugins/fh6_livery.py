"""FH6 Paint jobs: bibliotheek-browser, vinyl-planner en eigen decals (experimenteel) voor Forza Horizon 6.

Leest via de game-bron (SMB of lokaal, ingesteld bij FH6 Audio -> Bron) de onversleutelde zips in media/Livery:
  - Vinyls.zip       : 1480 vinyl-vormen (.modelbin, 2D-meshes) -> SVG-voorbeelden
  - Decals.zip       : 269 decals (.modelbin + Textures/*.swatchbin, BC7) -> PNG-voorbeelden
  - DecalsHiRes.zip  : hoge-resolutie meshes (alleen geteld)

Vinyl-planner: afbeelding -> vormen (fh6_livery_planner), met SVG, geometrize-JSON en CSV-stappenlijst. Er wordt
niets in de draaiende game gezet: geen geheugen-injectie.

Eigen decals: een eigen afbeelding in plaats van een bestaande decal-textuur. ModLab bouwt een kopie van Decals.zip
met de vervangen textuur (BC3, zelfde grootte) en zet die in mediapc/Livery/Decals.zip, met een regel in
zipmanifest.user.xml (zoals bij audio-mods). Eerst een back-up op de game-pc (Back-up alles) en een kopie van
zipmanifest.user.xml op de server. Weigert als forzahorizon6.exe draait. Niet in-game getest: onbekend of de game
deze override laadt; alleen lokaal zichtbaar.
"""
from __future__ import annotations

import base64
import io
import json
import re
import sys
import threading
import time
import uuid
import zipfile
from pathlib import Path

import numpy as np
from fastapi import HTTPException
from fastapi.responses import Response

from plugins import fh6_gamefiles as G
from plugins import fh6_livery_format as F
from plugins import fh6_livery_planner as P

ID = "fh6_livery"
NAME = "FH6 Paint jobs"
OPS = []

LIB = {"vinyls": "media/Livery/Vinyls.zip", "decals": "media/Livery/Decals.zip",
       "decals_hires": "media/Livery/DecalsHiRes.zip"}
DECAL_DST = "mediapc/Livery/Decals.zip"
MANIFEST = "zipmanifest.user.xml"
NAME_RE = re.compile(r"[A-Za-z0-9_]{1,40}")
PLAN_RE = re.compile(r"[0-9a-f]{12}")
SET_RE = re.compile(r"^([A-Za-z]+)_")
MAX_SHAPES = 3000
# Zijden van de auto in de livery-editor. De laaglimiet per zijde is instelbaar: 3000 is een aanname (FH5-waarde),
# niet officieel bevestigd voor FH6.
SIDES = ["links", "rechts", "motorkap", "dak", "achterkant", "voorkant", "overig"]
MIRROR_OF = {"links": "rechts", "rechts": "links"}
DEFAULT_LAYER_LIMIT = 3000
DECAL_INFO = ("Decals in de game zijn vierkante texturen van 256x256 pixels (enkele 200x200), BC7 (sRGB) zonder "
              "mip-levels. Een eigen afbeelding wordt naar die grootte geschaald; fijne details en kleine tekst gaan "
              "daarbij verloren. Eigen vinyl groups en liveries staan in de versleutelde savegame en online bij Forza, "
              "niet als bestand; ModLab ontsleutelt de save niet (risico op een kapotte save of een ban) en zet niets "
              "in het geheugen van de game. Daarom: decals vervangen (lokaal), of met de vinyl-planner een recept maken "
              "om met de hand in de editor na te bouwen.")


def register(app, C):
    root = C.DATA / "livery"
    cache_dir, plans_dir, custom_dir, mbak_dir = root / "cache", root / "plans", root / "custom", root / "manifest-backups"
    for d in (cache_dir, plans_dir, custom_dir, mbak_dir):
        d.mkdir(parents=True, exist_ok=True)
    lock = threading.Lock()
    zips = {}            # key -> (bron-sleutel, ZipFile)
    svg_cache, png_cache = {}, {}
    PLANS = {}           # id -> status (lopende en afgeronde plannen in dit proces)

    def fs():
        if not getattr(C, "game_fs", None):
            raise HTTPException(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)")
        return C.game_fs()

    # ------------------------------------------------------------------ bibliotheek lezen (met cache)
    def lib_zip(key):
        """ZipFile van een bibliotheek-zip uit de game. Gecachet op naam+grootte (in data/livery/cache)."""
        f = fs()
        real = f.find(LIB[key])
        if not real:
            raise HTTPException(404, f"{LIB[key]} niet gevonden in de game-map")
        size = f.size(real)
        sig = f"{key}-{size}"
        with lock:
            hit = zips.get(key)
            if hit and hit[0] == sig:
                return hit[1]
        local = cache_dir / f"{sig}.zip"
        if not local.is_file():
            try:
                data = f.read_bytes(real)
            except Exception as e:
                raise HTTPException(502, f"lezen mislukt: {real}: {type(e).__name__}: {e}")
            for old in cache_dir.glob(f"{key}-*.zip"):
                old.unlink(missing_ok=True)
            tmp = local.with_suffix(".part")
            tmp.write_bytes(data)
            tmp.replace(local)
        try:
            z = zipfile.ZipFile(local)
        except zipfile.BadZipFile:
            local.unlink(missing_ok=True)
            raise HTTPException(502, f"{real} is geen gewone zip")
        bad = [i.filename for i in z.infolist() if i.compress_type not in (0, 8)]
        if bad:
            raise HTTPException(415, f"{real} gebruikt een onbekende zip-methode (bv. Forza-versleuteling); "
                                     "ModLab pakt die bewust niet uit")
        with lock:
            zips[key] = (sig, z)
            if key == "vinyls":
                svg_cache.clear()
            elif key == "decals":
                png_cache.clear()
        return z

    names_file = root / "decal_names.json"
    try:
        builtin_names = json.loads((Path(__file__).with_name("fh6_livery_decalnames.json")).read_text("utf-8"))
    except (OSError, ValueError):
        builtin_names = {}

    def decal_names():
        """{decal: {"nl", "en", "custom"}}: ingebouwde namen (op zicht bepaald) + eigen namen uit data/livery."""
        try:
            own = json.loads(names_file.read_text("utf-8"))
        except (OSError, ValueError):
            own = {}
        out = {}
        for k in set(builtin_names) | set(own):
            b = builtin_names.get(k)
            nl, en = (b.get("nl"), b.get("en")) if isinstance(b, dict) else (b, b)
            if k in own:
                out[k] = {"nl": own[k], "en": own[k], "custom": True}
            elif nl:
                out[k] = {"nl": nl, "en": en or nl, "custom": False}
        return out

    @app.post("/api/livery/decal/name")
    def decal_set_name(body: dict):
        """Eigen naam voor een decal (leeg = terug naar de ingebouwde naam)."""
        name = str(body.get("decal") or "")
        if not NAME_RE.fullmatch(name):
            raise HTTPException(400, "ongeldige naam")
        label = re.sub(r"[\x00-\x1f<>]", "", str(body.get("name") or "")).strip()[:60]
        try:
            own = json.loads(names_file.read_text("utf-8"))
        except (OSError, ValueError):
            own = {}
        if label:
            own[name] = label
        else:
            own.pop(name, None)
        names_file.write_text(json.dumps(own, ensure_ascii=False, indent=1), "utf-8")
        return {"decal": name, "names": decal_names().get(name)}

    def names(z, ext, prefix=""):
        out = []
        for i in z.infolist():
            n = i.filename
            if n.lower().startswith(prefix.lower()) and n.lower().endswith(ext):
                out.append(n[len(prefix):-len(ext)])
        return sorted(out, key=lambda s: (SET_RE.match(s).group(1) if SET_RE.match(s) else s, s))

    def member(z, name, ext, prefix=""):
        if not NAME_RE.fullmatch(name or ""):
            raise HTTPException(400, "ongeldige naam")
        want = f"{prefix}{name}{ext}".lower()
        info = next((i for i in z.infolist() if i.filename.lower() == want), None)
        if not info:
            raise HTTPException(404, f"{name} niet gevonden")
        return z.read(info)

    @app.get("/api/livery/library")
    def library():
        f = fs()
        out = {"source": f.desc, "vinyls": [], "sets": [], "decals": [], "hires": 0, "errors": []}
        try:
            v = lib_zip("vinyls")
            out["vinyls"] = names(v, ".modelbin")
            sets = {}
            for n in out["vinyls"]:
                m = SET_RE.match(n)
                k = m.group(1) if m else "?"
                sets[k] = sets.get(k, 0) + 1
            out["sets"] = [{"set": k, "count": c} for k, c in sets.items()]
        except HTTPException as e:
            out["errors"].append(e.detail)
        try:
            d = lib_zip("decals")
            out["decals"] = names(d, ".swatchbin", "Textures/")
        except HTTPException as e:
            out["errors"].append(e.detail)
        try:
            out["hires"] = len(names(lib_zip("decals_hires"), ".modelbin"))
        except HTTPException:
            pass
        out["custom"] = sorted(p.stem for p in custom_dir.glob("*.png"))
        out["decal_names"] = decal_names()
        out["installed"] = bool(f.find(DECAL_DST))
        out["installed_decals"] = sorted(installed_decals()[1]) if out["installed"] else []
        return out

    @app.get("/api/livery/vinyl/{name}.svg")
    def vinyl_svg(name: str, color: str = "e8e6ef", download: bool = False):
        if not re.fullmatch(r"[0-9a-fA-F]{6}", color):
            raise HTTPException(400, "kleur als 6 hex-tekens")
        key = (name.lower(), color.lower())
        svg = svg_cache.get(key)
        if svg is None:
            raw = member(lib_zip("vinyls"), name, ".modelbin")
            try:
                svg = F.vinyl_svg(raw, "#" + color)
            except F.BundleError as e:
                raise HTTPException(422, f"{name}: {e}")
            if len(svg_cache) > 4000:
                svg_cache.clear()
            svg_cache[key] = svg
        hdr = {"Cache-Control": "max-age=3600"}
        if download:
            hdr["Content-Disposition"] = f'attachment; filename="{name}.svg"'
        return Response(svg, media_type="image/svg+xml", headers=hdr)

    def decal_raw(name):
        return member(lib_zip("decals"), name, ".swatchbin", "Textures/")

    inst = {"sig": None, "zip": None, "names": set()}

    def installed_decals():
        """(ZipFile, {decal}) van mediapc/Livery/Decals.zip: decals waarvan de textuur afwijkt van het origineel.
        Gecachet op de grootte van de zip."""
        f = fs()
        real = f.find(DECAL_DST)
        if not real:
            return None, set()
        size = f.size(real)
        with lock:
            if inst["sig"] == (real, size):
                return inst["zip"], set(inst["names"])
        try:
            z = zipfile.ZipFile(io.BytesIO(f.read_bytes(real)))
            orig = lib_zip("decals")
            on = {i.filename.lower(): i for i in orig.infolist()}
            changed = set()
            for i in z.infolist():
                n = i.filename
                if n.lower().startswith("textures/") and n.lower().endswith(".swatchbin"):
                    o = on.get(n.lower())
                    if o is None or o.CRC != i.CRC or o.file_size != i.file_size:
                        changed.add(n[9:-10])
        except (zipfile.BadZipFile, OSError, HTTPException):
            return None, set()
        with lock:
            inst.update(sig=(real, size), zip=z, names=changed)
        return z, set(changed)

    @app.get("/api/livery/decal/{name}.png")
    def decal_png(name: str, download: bool = False, custom: bool = False):
        if custom:
            # eigen versie: eerst de klaargezette afbeelding, anders de versie die in mediapc/Livery/Decals.zip staat
            p = custom_dir / f"{name}.png"
            if not NAME_RE.fullmatch(name):
                raise HTTPException(400, "ongeldige naam")
            if p.is_file():
                png = p.read_bytes()
            else:
                z, names_in = installed_decals()
                hit = next((n for n in names_in if n.lower() == name.lower()), None)
                if not z or not hit:
                    raise HTTPException(404, "geen eigen versie van deze decal")
                try:
                    png = F.texture_png(z.read(f"Textures/{hit}.swatchbin"))
                except (F.BundleError, KeyError) as e:
                    raise HTTPException(422, f"{name}: {e}")
        else:
            png = png_cache.get(name.lower())
            if png is None:
                try:
                    png = F.texture_png(decal_raw(name))
                except F.BundleError as e:
                    raise HTTPException(422, f"{name}: {e}")
                if len(png_cache) > 600:
                    png_cache.clear()
                png_cache[name.lower()] = png
        hdr = {"Cache-Control": "no-store" if custom else "max-age=3600"}
        if download:
            hdr["Content-Disposition"] = f'attachment; filename="{name}.png"'
        return Response(png, media_type="image/png", headers=hdr)

    @app.get("/api/livery/decal/{name}/info")
    def decal_info(name: str):
        t = F.texture_info(decal_raw(name))
        return {k: v for k, v in t.items() if k not in ("data",)} | {"custom": (custom_dir / f"{name}.png").is_file(),
                                                                    "names": decal_names().get(name)}

    # ------------------------------------------------------------------ vinyl-planner
    def set_plan(pid, **kw):
        with lock:
            PLANS.setdefault(pid, {}).update(kw)

    def plan_dir(pid):
        if not PLAN_RE.fullmatch(pid or ""):
            raise HTTPException(400, "ongeldig plan-id")
        d = plans_dir / pid
        if not d.is_dir():
            raise HTTPException(404, "plan niet gevonden")
        return d

    def check_plan_opts(body, meta=None):
        """Zijde, laaglimiet en spiegelkopie uit body (met meta als standaard)."""
        meta = meta or {}
        car_side = body.get("side", meta.get("side")) or None
        if car_side is not None and car_side not in SIDES:
            raise HTTPException(400, "zijde: " + ", ".join(SIDES))
        lim = int(body.get("layer_limit") or meta.get("layer_limit") or DEFAULT_LAYER_LIMIT)
        if not 10 <= lim <= 10000:
            raise HTTPException(400, "laaglimiet tussen 10 en 10000")
        mc = bool(body.get("mirror_copy", meta.get("mirror_copy", False)))
        if mc and car_side not in MIRROR_OF:
            mc = False
        return car_side, lim, mc

    @app.post("/api/livery/plan")
    def plan_start(body: dict):
        src = C.safe_path(str(body.get("path") or ""))
        car_side, lim, mc = check_plan_opts(body)
        n = int(body.get("shapes") or min(300, lim - 1))
        if not 1 <= n <= MAX_SHAPES:
            raise HTTPException(400, f"aantal vormen tussen 1 en {MAX_SHAPES}")
        if n + 1 > lim:
            raise HTTPException(400, f"{n} vormen + achtergrond is meer dan de laaglimiet van {lim}")
        side = int(body.get("size") or 128)
        if side not in (64, 96, 128, 160, 200, 256):
            raise HTTPException(400, "werkgrootte: 64, 96, 128, 160, 200 of 256")
        kinds = [k for k in (body.get("kinds") or [P.ELLIPSE, P.RECT]) if k in (P.ELLIPSE, P.RECT)]
        if not kinds:
            raise HTTPException(400, "kies minstens één vorm")
        alpha = float(body.get("alpha") or 1.0)
        if not 0.1 <= alpha <= 1.0:
            raise HTTPException(400, "dekking tussen 0.1 en 1")
        quality = str(body.get("quality") or "normaal")
        cand, mut = {"snel": (40, 30), "normaal": (80, 60), "fijn": (160, 120)}.get(quality, (80, 60))
        try:
            target, orig = P.load_image(src, side)
        except Exception as e:
            raise HTTPException(400, f"afbeelding niet te openen: {type(e).__name__}: {e}")
        pid = uuid.uuid4().hex[:12]
        d = plans_dir / pid
        d.mkdir(parents=True)
        from PIL import Image
        Image.open(src).convert("RGBA").save(d / "source.png")
        meta = {"id": pid, "name": str(body.get("name") or "")[:80] or src.rsplit("/", 1)[-1], "created": time.time(),
                "shapes": n, "size": side, "kinds": kinds, "alpha": alpha, "quality": quality, "orig": orig,
                "side": car_side, "layer_limit": lim, "mirror_copy": mc}
        (d / "meta.json").write_text(json.dumps(meta, indent=1))
        set_plan(pid, state="running", done=0, total=n, error=None, rmse=None)

        def go():
            try:
                pl = P.Planner(target, kinds=kinds, alpha=alpha, seed=1, candidates=cand, mutations=mut)

                def prog(i, err):
                    set_plan(pid, done=i, rmse=round(err, 4))
                pl.run(n, prog)
                ex = P.export(pl, orig, alpha)
                (d / "preview.svg").write_text(ex["svg"])
                (d / "geometrize.json").write_text(P.to_json(ex["geometrize"]))
                (d / "steps.csv").write_text(P.steps_csv(ex["steps"]), newline="")
                meta.update(result_shapes=len(pl.shapes), rmse=round(pl.error(), 4), finished=time.time())
                (d / "meta.json").write_text(json.dumps(meta, indent=1))
                set_plan(pid, state="done", done=len(pl.shapes), rmse=meta["rmse"])
            except Exception as e:
                set_plan(pid, state="failed", error=f"{type(e).__name__}: {e}")
        threading.Thread(target=go, daemon=True).start()
        return {"id": pid, **meta}

    @app.get("/api/livery/plans")
    def plan_list():
        out = []
        for m in sorted(plans_dir.glob("*/meta.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:50]:
            try:
                j = json.loads(m.read_text())
            except (OSError, ValueError):
                continue
            st = PLANS.get(j["id"]) or {"state": "done" if (m.parent / "preview.svg").is_file() else "failed"}
            out.append({**j, **st})
        return out

    @app.get("/api/livery/plans/{pid}")
    def plan_get(pid: str):
        d = plan_dir(pid)
        meta = json.loads((d / "meta.json").read_text())
        st = PLANS.get(pid) or {"state": "done" if (d / "preview.svg").is_file() else "failed",
                                "done": meta.get("result_shapes", 0), "total": meta.get("shapes"),
                                "error": None if (d / "preview.svg").is_file() else "onderbroken (server herstart?)"}
        out = {**meta, **st}
        if (d / "steps.csv").is_file():
            rows = (d / "steps.csv").read_text().splitlines()
            out["steps_head"] = [r.split(";") for r in rows[:31]]
        return out

    @app.post("/api/livery/plans/{pid}")
    def plan_update(pid: str, body: dict):
        """Zijde, laaglimiet of spiegelkopie van een bestaand plan aanpassen."""
        d = plan_dir(pid)
        meta = json.loads((d / "meta.json").read_text())
        car_side, lim, mc = check_plan_opts(body, meta)
        if "name" in body:
            meta["name"] = str(body.get("name") or meta["name"])[:80]
        meta.update(side=car_side, layer_limit=lim, mirror_copy=mc)
        (d / "meta.json").write_text(json.dumps(meta, indent=1))
        return meta

    PLAN_FILES = {"source.png": "image/png", "preview.svg": "image/svg+xml", "geometrize.json": "application/json",
                  "steps.csv": "text/csv"}

    def plan_geo(d):
        meta = json.loads((d / "meta.json").read_text())
        try:
            geo = json.loads((d / "geometrize.json").read_text())
        except (OSError, ValueError):
            raise HTTPException(404, "plan heeft (nog) geen resultaat")
        return meta, geo

    def plan_variant(d, fname, mirror=False, upto=None, lang="nl"):
        """Bytes van een planbestand, eventueel gespiegeld of tot en met stap 'upto' (alleen preview.svg)."""
        if fname == "source.png" or (not mirror and upto is None):
            data = (d / fname).read_bytes()
        else:
            meta, geo = plan_geo(d)
            w, h = meta["orig"]
            if mirror:
                geo = P.geo_mirror(geo, w)
            if fname == "preview.svg":
                data = P.geo_svg(geo, w, h, upto).encode()
            elif fname == "geometrize.json":
                data = P.to_json(geo).encode()
            else:
                data = P.steps_csv(P.geo_steps(geo, w, h)).encode()
        if fname == "steps.csv" and lang == "en":
            data = P.csv_to_english(data.decode("utf-8")).encode("utf-8")
        return data

    @app.get("/api/livery/plans/{pid}/steps")
    def plan_steps(pid: str, mirror: bool = False):
        """Alle stappen als JSON (checklistmodus)."""
        meta, geo = plan_geo(plan_dir(pid))
        w, h = meta["orig"]
        if mirror:
            geo = P.geo_mirror(geo, w)
        return {"id": pid, "side": meta.get("side"), "mirror": mirror, "steps": P.geo_steps(geo, w, h)}

    @app.get("/api/livery/plans/{pid}/{fname}")
    def plan_file(pid: str, fname: str, download: bool = False, lang: str = "nl", mirror: bool = False,
                  upto: int | None = None):
        d = plan_dir(pid)
        if fname not in PLAN_FILES or not (d / fname).is_file():
            raise HTTPException(404)
        hdr = {"Cache-Control": "no-store"}
        if download:
            hdr["Content-Disposition"] = f'attachment; filename="plan_{pid}{"_gespiegeld" if mirror else ""}_{fname}"'
        return Response(plan_variant(d, fname, mirror, upto, lang), media_type=PLAN_FILES[fname], headers=hdr)

    @app.get("/api/livery/sides")
    def sides_overview():
        """Per zijde: plannen (klaar), lagen en of de laaglimiet gehaald wordt. Spiegelkopieën tellen mee bij de
        andere zijde."""
        per = {s: {"side": s, "plans": [], "layers": 0, "limits": []} for s in SIDES}
        for m in sorted(plans_dir.glob("*/meta.json")):
            try:
                j = json.loads(m.read_text())
            except (OSError, ValueError):
                continue
            if not j.get("side") or not (m.parent / "geometrize.json").is_file():
                continue
            layers = int(j.get("result_shapes", 0)) + 1
            targets = [(j["side"], False)] + ([(MIRROR_OF[j["side"]], True)] if j.get("mirror_copy") else [])
            for sd, mir in targets:
                e = per[sd]
                e["plans"].append({"id": j["id"], "name": j.get("name"), "layers": layers, "mirror": mir})
                e["layers"] += layers
                e["limits"].append(int(j.get("layer_limit") or DEFAULT_LAYER_LIMIT))
        out = list(per.values())
        for e in out:
            e["limit"] = min(e.pop("limits") or [DEFAULT_LAYER_LIMIT])     # strengste limiet telt
            e["over"] = e["layers"] > e["limit"]
        return {"sides": out, "default_limit": DEFAULT_LAYER_LIMIT}

    @app.get("/api/livery/sides/export.zip")
    def sides_export(lang: str = "nl"):
        """Zip met per zijde een map: per plan preview.svg, steps.csv, geometrize.json (spiegelkopie gespiegeld)."""
        ov = sides_overview()["sides"]
        if not any(e["plans"] for e in ov):
            raise HTTPException(400, "nog geen plannen met een zijde")
        buf = io.BytesIO()
        lines = ["Vinyl-planner: overzicht per zijde" if lang != "en" else "Vinyl planner: overview per side", ""]
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for e in ov:
                if not e["plans"]:
                    continue
                flag = (" (TE VEEL)" if lang != "en" else " (TOO MANY)") if e["over"] else ""
                lines.append(f"{e['side']}: {e['layers']} / {e['limit']}{flag}")
                for p in e["plans"]:
                    d = plans_dir / p["id"]
                    safe = re.sub(r"[^A-Za-z0-9._-]", "_", p["name"] or p["id"])[:40]
                    folder = f"{e['side']}/{safe}_{p['id']}{'_gespiegeld' if p['mirror'] else ''}"
                    for fn in ("preview.svg", "steps.csv", "geometrize.json"):
                        z.writestr(f"{folder}/{fn}", plan_variant(d, fn, p["mirror"], None, lang))
                    lines.append(f"  - {p['name']}: {p['layers']}" + (" (gespiegeld)" if p["mirror"] else ""))
            z.writestr("overzicht.txt" if lang != "en" else "overview.txt", "\r\n".join(lines) + "\r\n")
        return Response(buf.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="vinyl_per_zijde.zip"'})

    @app.delete("/api/livery/plans/{pid}")
    def plan_delete(pid: str):
        d = plan_dir(pid)
        if (PLANS.get(pid) or {}).get("state") == "running":
            raise HTTPException(409, "plan is nog bezig")
        import shutil
        shutil.rmtree(d)
        PLANS.pop(pid, None)
        return {"deleted": pid}

    # ------------------------------------------------------------------ eigen decals
    def prepare(src, w, h, fit, key_bg, tol):
        """Afbeelding -> RGBA uint8 met exact w x h. fit = contain (passend, rest transparant) | cover | stretch."""
        from PIL import Image
        img = Image.open(src)
        img.load()
        img = img.convert("RGBA")
        if key_bg:
            a = np.array(img)
            ref = a[0, 0, :3].astype(int)
            far = np.abs(a[:, :, :3].astype(int) - ref).max(2) > tol
            a[:, :, 3] = np.where(far, a[:, :, 3], 0)
            img = Image.fromarray(a, "RGBA")
        if fit == "stretch":
            out = img.resize((w, h), Image.LANCZOS)
        elif fit == "cover":
            s = max(w / img.width, h / img.height)
            r = img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))), Image.LANCZOS)
            x, y = (r.width - w) // 2, (r.height - h) // 2
            out = r.crop((x, y, x + w, y + h))
        else:
            s = min(w / img.width, h / img.height)
            r = img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))), Image.LANCZOS)
            out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            out.alpha_composite(r, ((w - r.width) // 2, (h - r.height) // 2))
        return np.array(out, dtype=np.uint8)

    def png_bytes(arr):
        from PIL import Image
        buf = io.BytesIO()
        Image.fromarray(arr, "RGBA").save(buf, "PNG")
        return buf.getvalue()

    def decal_from_body(body):
        name = str(body.get("decal") or "")
        raw = decal_raw(name)
        t = F.texture_info(raw)
        src = C.safe_path(str(body.get("path") or ""))
        fit = body.get("fit") if body.get("fit") in ("contain", "cover", "stretch") else "contain"
        try:
            arr = prepare(src, t["width"], t["height"], fit, bool(body.get("key_bg")), int(body.get("tolerance") or 24))
        except Exception as e:
            raise HTTPException(400, f"afbeelding niet te verwerken: {type(e).__name__}: {e}")
        return name, raw, t, arr

    @app.post("/api/livery/decal/preview")
    def decal_preview(body: dict):
        """Voorbeeld van de eigen decal zoals hij na BC3-compressie in de game zou staan."""
        name, raw, t, arr = decal_from_body(body)
        try:
            new = F.replace_texture(raw, arr)
            back = np.array(F.decode_texture(new))
        except F.BundleError as e:
            raise HTTPException(422, str(e))
        return {"decal": name, "width": t["width"], "height": t["height"], "from": t["format"], "to": "BC3",
                "png": "data:image/png;base64," + base64.b64encode(png_bytes(back)).decode()}

    @app.get("/api/livery/info")
    def livery_info():
        return {"decal_info": DECAL_INFO, "sides": SIDES, "default_layer_limit": DEFAULT_LAYER_LIMIT}

    def test_pattern(name, w, h):
        """Opvallend testbeeld: dambord-rand, diagonaal, 'MODLAB TEST' + decalnaam en een pijl naar boven."""
        from PIL import Image, ImageDraw, ImageFont
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        dr = ImageDraw.Draw(img)
        cell = max(1, min(w, h) // 16)
        for y in range(0, h, cell):
            for x in range(0, w, cell):
                if x < cell or y < cell or x >= w - cell or y >= h - cell:
                    dr.rectangle([x, y, x + cell - 1, y + cell - 1],
                                 fill=(255, 0, 255, 255) if (x // cell + y // cell) % 2 else (0, 255, 0, 255))
        dr.rectangle([cell, cell, w - cell - 1, h - cell - 1], fill=(255, 230, 0, 255))
        dr.line([cell, h - cell, w - cell, cell], fill=(0, 120, 255, 255), width=max(2, w // 40))
        try:
            big, small = ImageFont.load_default(size=max(10, w // 7)), ImageFont.load_default(size=max(8, w // 12))
        except TypeError:
            big = small = ImageFont.load_default()
        dr.polygon([(w / 2, cell * 1.5), (w / 2 - cell * 1.5, cell * 3.5), (w / 2 + cell * 1.5, cell * 3.5)],
                   fill=(200, 0, 0, 255))
        for txt, font, yy in (("MODLAB", big, h * 0.36), ("TEST", big, h * 0.55), (name, small, h * 0.74)):
            tw = dr.textlength(txt, font=font)
            dr.text(((w - tw) / 2, yy), txt, font=font, fill=(0, 0, 0, 255))
        return np.array(img, dtype=np.uint8)

    @app.post("/api/livery/decal/testpattern")
    def decal_testpattern(body: dict):
        """P1 decal-test: zet een herkenbaar testbeeld klaar op de gekozen decal (daarna 'In de game zetten')."""
        name = str(body.get("decal") or "")
        raw = decal_raw(name)
        t = F.texture_info(raw)
        arr = test_pattern(name, t["width"], t["height"])
        try:
            F.replace_texture(raw, arr)
        except F.BundleError as e:
            raise HTTPException(422, str(e))
        (custom_dir / f"{name}.png").write_bytes(png_bytes(arr))
        return {"staged": name, "custom": sorted(p.stem for p in custom_dir.glob("*.png")),
                "png": "data:image/png;base64," + base64.b64encode(png_bytes(arr)).decode()}

    @app.post("/api/livery/decal/stage")
    def decal_stage(body: dict):
        """Bewaar de eigen versie van een decal op de server (nog niet in de game)."""
        name, raw, t, arr = decal_from_body(body)
        try:
            F.replace_texture(raw, arr)
        except F.BundleError as e:
            raise HTTPException(422, str(e))
        (custom_dir / f"{name}.png").write_bytes(png_bytes(arr))
        return {"staged": name, "custom": sorted(p.stem for p in custom_dir.glob("*.png"))}

    @app.post("/api/livery/decal/unstage")
    def decal_unstage(body: dict):
        name = str(body.get("decal") or "")
        if not NAME_RE.fullmatch(name):
            raise HTTPException(400, "ongeldige naam")
        (custom_dir / f"{name}.png").unlink(missing_ok=True)
        return {"custom": sorted(p.stem for p in custom_dir.glob("*.png"))}

    def build_decals_zip():
        """Kopie van de originele Decals.zip met alle eigen texturen erin. -> (bytes, [vervangen namen])"""
        from PIL import Image
        z = lib_zip("decals")
        custom = {p.stem.lower(): p for p in custom_dir.glob("*.png")}
        if not custom:
            raise HTTPException(400, "er zijn geen eigen decals klaargezet")
        done, buf = [], io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as out:
            for i in z.infolist():
                data = z.read(i)
                n = i.filename
                if n.lower().startswith("textures/") and n.lower().endswith(".swatchbin"):
                    stem = n[9:-10].lower()
                    if stem in custom:
                        arr = np.array(Image.open(custom[stem]).convert("RGBA"), dtype=np.uint8)
                        try:
                            data = F.replace_texture(data, arr)
                        except F.BundleError as e:
                            raise HTTPException(422, f"{stem}: {e}")
                        done.append(n[9:-10])
                out.writestr(i.filename, data, compress_type=zipfile.ZIP_DEFLATED)
        missing = sorted(set(custom) - {d.lower() for d in done})
        if missing:
            raise HTTPException(400, "deze decals staan niet in Decals.zip: " + ", ".join(missing))
        return buf.getvalue(), sorted(done)

    def manifest_tool():
        tool = str(C.TOOL)
        if tool not in sys.path:
            sys.path.insert(0, tool)
        import zipmanifest
        return zipmanifest

    def save_manifest_copy(f, real, label):
        stamp = time.strftime("%Y%m%d_%H%M%S")
        d = mbak_dir / stamp
        n = 1
        while d.exists():
            n += 1
            d = mbak_dir / f"{stamp}_{n}"
        d.mkdir(parents=True)
        (d / MANIFEST).write_bytes(f.read_bytes(real))
        (d / "info.json").write_text(json.dumps({"label": label, "source": f.desc, "created": time.time()}))
        return d.name

    def backup_targets(f, rels, label):
        """Back-up op de game-pc als 'Back-up alles' geladen is; anders op de server."""
        if getattr(C, "backup_to_game", None):
            return C.backup_to_game(rels, label)["id"], "game-pc"
        stamp = time.strftime("%Y%m%d_%H%M%S")
        d = root / "backups" / stamp
        n = 1
        while d.exists():
            n += 1
            d = root / "backups" / f"{stamp}_{n}"
        d.mkdir(parents=True)
        for r in rels:
            real = f.find(r)
            if real:
                (d / real.replace("/", "__")).write_bytes(f.read_bytes(real))
        return d.name, "server"

    @app.post("/api/livery/decal/install")
    def decal_install(body: dict):
        """Zet mediapc/Livery/Decals.zip met de eigen decals in de game + regel in zipmanifest.user.xml.
        dry_run (standaard true) toont alleen het plan."""
        f = fs()
        data, done = build_decals_zip()
        target = f.find(DECAL_DST) or DECAL_DST
        mreal = f.find(MANIFEST)
        path, line = F.zip_entry_line(data, "mediapc/livery/decals.zip")
        plan = {"target": target, "exists": bool(f.find(DECAL_DST)), "size": len(data), "decals": done,
                "manifest": mreal or None, "manifest_line": line.strip(), "game_running": G.game_running(f),
                "source": f.desc}
        if not mreal:
            plan["warning"] = (f"{MANIFEST} niet gevonden in de game-map: de zip wordt dan waarschijnlijk niet geladen "
                               "(de ZipLoader leest alleen zips die daarin staan)")
        if body.get("dry_run", True):
            return {"dry_run": True, **plan}
        G.refuse_if_running(f)
        inst.update(sig=None)
        log = []
        label = "paint jobs: eigen decals " + ", ".join(done[:8]) + ("…" if len(done) > 8 else "")
        bid, where = backup_targets(f, [DECAL_DST], label)
        log.append(f"back-up ({where}): {bid}")
        if mreal:
            log.append(f"kopie van {MANIFEST} op de server: {save_manifest_copy(f, mreal, label)}")
        try:
            with G.open_write(f, target) as out:
                out.write(data)
            if f.size(target) != len(data):
                raise HTTPException(502, f"controle mislukt: {target} heeft na het schrijven een andere grootte")
            log.append(f"geschreven: {target} ({len(data) / 1e6:.1f} MB, {len(done)} decal(s))")
            if mreal:
                zm = manifest_tool()
                new, added, changed = zm.apply_bytes(f.read_bytes(mreal), [(path, line)])
                with G.open_write(f, mreal) as out:
                    out.write(new)
                log.append(f"{MANIFEST}: " + ("regel toegevoegd" if added else "regel bijgewerkt" if changed else "al correct"))
        except HTTPException as e:
            raise HTTPException(e.status_code, f"{e.detail} (terugzetten: back-up {bid})")
        except Exception as e:
            raise HTTPException(502, f"schrijven mislukt: {type(e).__name__}: {e} (terugzetten: back-up {bid})")
        if getattr(C, "owncopy_register", None):
            C.owncopy_register("decal", ["Decals"], f"paint jobs: {len(done)} eigen decal(s)", decals=done)
        return {"dry_run": False, **plan, "backup": bid, "where": where, "log": log}

    @app.post("/api/livery/decal/uninstall")
    def decal_uninstall(body: dict):
        """Haal mediapc/Livery/Decals.zip weg (met back-up) en de regel uit zipmanifest.user.xml."""
        f = fs()
        real = f.find(DECAL_DST)
        mreal = f.find(MANIFEST)
        path = "game:\\mediapc\\livery\\decals.zip"
        in_manifest = bool(mreal) and path.encode() in f.read_bytes(mreal).lower()
        plan = {"target": real, "manifest": mreal, "in_manifest": in_manifest, "game_running": G.game_running(f)}
        if body.get("dry_run", True):
            return {"dry_run": True, **plan}
        if not real and not in_manifest:
            return {"dry_run": False, **plan, "log": ["niets te doen: er staat geen eigen Decals.zip in mediapc"]}
        G.refuse_if_running(f)
        inst.update(sig=None)
        log = []
        if real:
            bid, where = backup_targets(f, [real], "paint jobs: eigen decals verwijderd")
            log.append(f"back-up ({where}): {bid}")
            f.remove(real)
            log.append(f"verwijderd: {real}")
        if in_manifest:
            log.append(f"kopie van {MANIFEST} op de server: {save_manifest_copy(f, mreal, 'paint jobs: verwijderen')}")
            raw = f.read_bytes(mreal)
            bom = raw.startswith(b"\xef\xbb\xbf")
            zm = manifest_tool()
            txt = zm.remove(raw.decode("utf-8-sig"), [path]).encode("utf-8")
            with G.open_write(f, mreal) as out:
                out.write((b"\xef\xbb\xbf" if bom else b"") + txt)
            log.append(f"{MANIFEST}: regel verwijderd")
        return {"dry_run": False, **plan, "log": log}

    # ------------------------------------------------------------------ V3: Mijn eigen kopieën (soort decal)
    def oc_list():
        f = fs()
        real = f.find(DECAL_DST)
        if not real:
            return []
        mine = sorted(x.stem for x in custom_dir.glob("*.png"))
        return [{"id": "Decals", "name": "Livery/Decals.zip", "names": ["Decals"], "files": [real],
                 "size": f.size(real) or 0, "actions": ["revert"],
                 "origin": "paint jobs: eigen decals" + (f" ({', '.join(mine[:8])})" if mine else ""),
                 "note": "je eigen decals blijven in Paint jobs staan en kun je opnieuw installeren"}]

    def oc_revert(_id, dry_run=True, **_):
        r = decal_uninstall({"dry_run": dry_run})
        return {"files": [r["target"]] if r.get("target") else [], "game_running": r.get("game_running"),
                "log": r.get("log", [])}

    if getattr(C, "owncopy_handler", None):
        C.owncopy_handler("decal", list=oc_list, revert=oc_revert)
