"""FH6 Textures: texturen van auto's (en andere onversleutelde zips) bekijken, vervangen en opschalen.

Leest via de game-bron (SMB of lokaal, ingesteld bij FH6 Audio -> Bron) alleen gewone Deflate-zips, bv.
media/Cars/<auto>.zip en media/WeatherTextures.zip. Versleutelde zips (methode 22) worden geweigerd.
Zips worden niet gekopieerd: zipfile leest via de bron alleen de inhoudsopgave en het gevraagde bestand, en alle
leesacties naar de game-pc lopen na elkaar (de game-pc is een VM die vastloopt onder zware belasting).

Werkwijze: texture kiezen -> eigen PNG of opschalen (Lanczos, of AI via een aparte GPU-container) -> ModLab schrijft
een nieuwe .swatchbin in hetzelfde formaat (BC7/BC5/BC4/BC3/BC1/R8/RGBA8, alle mips opnieuw) en zet hem klaar op de
server -> 'Installeren' zet de klaargezette texturen als losse bestanden in mediapc, op het pad binnen de zip:
  media/WeatherTextures.zip : raindrops/swatches/x.swatchbin -> mediapc/WeatherTextures/raindrops/swatches/x.swatchbin
(zo doen community-mods het; voor auto-zips is dit nog niet in-game getest). Eerst een gerichte back-up op de
game-pc (Back-up alles); weigert als forzahorizon6.exe draait.

AI-opschaling: stel MODLAB_UPSCALE_URL in (of het adres op de pagina). ModLab stuurt POST <url>/upscale met
multipart 'image' (PNG, RGB) en 'scale' (2 of 4) en verwacht een PNG terug; GET <url>/health moet 200 geven.
Een voorbeeld-container staat in upscaler/. Alfa en normal maps schaalt ModLab zelf met Lanczos.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import threading
import time
import zipfile

from fastapi import HTTPException
from fastapi.responses import Response

from plugins import fh6_gamefiles as G
from plugins import fh6_textures_format as T
from plugins.fh6_livery_format import BundleError

ID = "fh6_textures"
NAME = "FH6 Textures"
OPS = []

SRC_RE = re.compile(r"media/[A-Za-z0-9_ .()+-]+(/[A-Za-z0-9_ .()+-]+)*\.zip", re.I)
MEMBER_RE = re.compile(r"[A-Za-z0-9_ .()+-]+(/[A-Za-z0-9_ .()+-]+)*\.swatchbin", re.I)
GUID_RE = re.compile(r"_[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
EXTRA_SOURCES = ["media/WeatherTextures.zip", "media/Livery/Decals.zip"]
KINDS = ("color", "light", "normal", "other")


def kind_of(name: str) -> str:
    """Soort texture uit de naam: color (diffuse, logo's, meters), light (verlichting), normal, other (AO, maskers)."""
    n = GUID_RE.sub("", name.rsplit("/", 1)[-1].rsplit(".", 1)[0]).lower()
    if re.search(r"(nrml|normal|_norm\b|_nrm\b|_n$)", n):
        return "normal"
    if re.search(r"(lite|illum|emis|glow)", n):
        return "light"
    if re.search(r"(diff|albedo|_col\b|color|colour)", n):
        return "color"
    if re.search(r"(_ao\b|_ao_|ao$|mask|glos|gloss|rough|spec|rtnt|height|opac|alpha|reflect)", n):
        return "other"
    return "color"


def short_name(member: str) -> str:
    return GUID_RE.sub("", member.rsplit("/", 1)[-1][:-len(".swatchbin")])


def loose_target(src: str, member: str) -> str:
    """media/Cars/X.zip + Textures/Swatches/a.swatchbin -> mediapc/Cars/X/Textures/Swatches/a.swatchbin"""
    return "mediapc/" + src[len("media/"):-len(".zip")] + "/" + member


def register(app, C):
    root = C.DATA / "textures"
    staged_dir, thumbs_dir = root / "staged", root / "thumbs"
    for d in (staged_dir, thumbs_dir):
        d.mkdir(parents=True, exist_ok=True)
    cfg_file, installed_file = root / "config.json", root / "installed.json"
    io_lock = threading.Lock()       # alle leesacties naar de game-pc na elkaar
    state_lock = threading.Lock()
    BATCH = {"state": "idle"}
    cars_cache = {}

    def fs():
        if not getattr(C, "game_fs", None):
            raise HTTPException(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)")
        return C.game_fs()

    def load_json(p, default):
        try:
            return json.loads(p.read_text())
        except (OSError, ValueError):
            return default

    def save_json(p, data):
        tmp = p.with_suffix(".part")
        tmp.write_text(json.dumps(data, indent=1))
        tmp.replace(p)

    # ------------------------------------------------------------------ AI-opschaling (aparte container)
    def ai_url():
        u = (load_json(cfg_file, {}).get("upscale_url") or os.environ.get("MODLAB_UPSCALE_URL", "")).strip()
        return u.rstrip("/")

    def ai_health(url):
        if not url:
            return {"configured": False}
        import requests
        try:
            r = requests.get(url + "/health", timeout=4)
            ok = r.status_code == 200
            info = r.json() if ok and r.headers.get("content-type", "").startswith("application/json") else {}
            return {"configured": True, "ok": ok, "url": url, "info": info, "status": r.status_code}
        except Exception as e:
            return {"configured": True, "ok": False, "url": url, "error": f"{type(e).__name__}: {str(e)[:160]}"}

    def ai_upscale(img, scale):
        """RGB via de GPU-container, alfa met Lanczos. -> PIL RGBA van precies scale x de grootte."""
        from PIL import Image
        url = ai_url()
        if not url:
            raise HTTPException(400, "AI-opschaling is niet ingesteld (adres van de GPU-container ontbreekt)")
        import requests
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "PNG")
        try:
            r = requests.post(url + "/upscale", files={"image": ("in.png", buf.getvalue(), "image/png")},
                              data={"scale": str(scale)}, timeout=900)
        except Exception as e:
            raise HTTPException(502, f"GPU-container niet bereikbaar: {type(e).__name__}: {str(e)[:160]}")
        if r.status_code != 200:
            raise HTTPException(502, f"GPU-container gaf {r.status_code}: {r.text[:200]}")
        try:
            out = Image.open(io.BytesIO(r.content)).convert("RGB")
        except Exception:
            raise HTTPException(502, "GPU-container gaf geen afbeelding terug")
        size = (img.width * scale, img.height * scale)
        if out.size != size:
            out = out.resize(size, Image.LANCZOS)
        out = out.convert("RGBA")
        out.putalpha(img.getchannel("A").resize(size, Image.LANCZOS))
        return out

    # ------------------------------------------------------------------ bronnen lezen
    def check_src(src):
        src = (src or "").replace("\\", "/").strip("/")
        if not SRC_RE.fullmatch(src) or ".." in src.split("/"):
            raise HTTPException(400, "bron moet een .zip onder media/ zijn")
        return src

    def check_member(member):
        member = (member or "").replace("\\", "/").strip("/")
        if not MEMBER_RE.fullmatch(member) or ".." in member.split("/"):
            raise HTTPException(400, "ongeldig texture-pad")
        return member

    class Src:
        """Open zip op de game-bron (alleen inhoudsopgave + gevraagde bestanden worden gelezen)."""

        def __init__(self, src):
            self.f = fs()
            self.src = src
            self.real = self.f.find(src)
            if not self.real:
                raise HTTPException(404, f"{src} niet gevonden in de game-map")
            self.size = self.f.size(self.real)

        def __enter__(self):
            io_lock.acquire()
            try:
                self.fh = self.f.open(self.real)
                try:
                    self.z = zipfile.ZipFile(self.fh)
                except zipfile.BadZipFile:
                    raise HTTPException(415, f"{self.real} is geen gewone zip")
                bad = [i for i in self.z.infolist() if i.compress_type not in (0, 8)]
                if bad:
                    raise HTTPException(415, f"{self.real} is versleuteld of gebruikt een onbekende zip-methode; "
                                             "ModLab pakt die bewust niet uit")
            except BaseException:
                fh = getattr(self, "fh", None)
                if fh:
                    fh.close()
                io_lock.release()
                raise
            return self

        def __exit__(self, *a):
            try:
                self.z.close()
                self.fh.close()
            finally:
                io_lock.release()

        def info(self, member):
            want = member.lower()
            i = next((x for x in self.z.infolist() if x.filename.lower() == want), None)
            if not i:
                raise HTTPException(404, f"{member} staat niet in {self.src}")
            return i

        def read(self, member):
            return self.z.read(self.info(member))

        def head(self, info, n=4096):
            with self.z.open(info) as fh:
                return fh.read(n)

    def staged_path(src, member):
        key = src[len("media/"):-len(".zip")]
        return staged_dir / key / member

    def staged_meta(src):
        return load_json(staged_dir / (src[len("media/"):-len(".zip")]) / "_staged.json", {})

    def save_staged_meta(src, meta):
        d = staged_dir / src[len("media/"):-len(".zip")]
        d.mkdir(parents=True, exist_ok=True)
        save_json(d / "_staged.json", meta)

    def installed():
        return load_json(installed_file, {})

    @app.get("/api/textures/status")
    def status():
        f = fs()
        present = [s for s in EXTRA_SOURCES if f.find(s)]
        allst = []
        for p in sorted(staged_dir.rglob("_staged.json")):
            src = "media/" + p.parent.relative_to(staged_dir).as_posix() + ".zip"
            m = load_json(p, {})
            if m:
                allst.append({"src": src, "count": len(m), "bytes": sum(v.get("size", 0) for v in m.values())})
        inst = installed()
        return {"source": f.desc, "extra_sources": present, "ai": ai_health(ai_url()), "staged": allst,
                "installed": [{"src": s, "count": len(v)} for s, v in inst.items() if v],
                "game_running": G.game_running(f)}

    @app.post("/api/textures/config")
    def set_config(body: dict):
        url = str(body.get("upscale_url") or "").strip()
        if url and not re.fullmatch(r"https?://[A-Za-z0-9._:-]+(/[A-Za-z0-9._/-]*)?", url):
            raise HTTPException(400, "adres als http://host:poort")
        cfg = load_json(cfg_file, {})
        cfg["upscale_url"] = url
        save_json(cfg_file, cfg)
        return {"ai": ai_health(ai_url())}

    @app.get("/api/textures/cars")
    def cars():
        f = fs()
        real = f.find("media/Cars")
        if not real:
            raise HTTPException(404, "media/Cars niet gevonden")
        with io_lock:
            entries = f.listdir(real)
        out = [{"src": f"media/Cars/{e.name}", "name": e.name[:-4], "size": e.size}
               for e in entries if not e.is_dir and e.name.lower().endswith(".zip")]
        cars_cache["list"] = out
        return out

    @app.get("/api/textures/list")
    def tex_list(src: str):
        src = check_src(src)
        meta = staged_meta(src)
        inst = installed().get(src, {})
        f = fs()
        rows = []
        with Src(src) as s:
            for i in s.z.infolist():
                if not i.filename.lower().endswith(".swatchbin"):
                    continue
                row = {"path": i.filename, "name": short_name(i.filename), "kind": kind_of(i.filename),
                       "bytes": i.file_size, "staged": i.filename in meta, "installed": i.filename in inst}
                try:
                    t = T.parse(_full_head(s, i))
                except BundleError as e:
                    row.update(editable=False, readable=False, reason="header", error=str(e))
                    rows.append(row)
                    continue
                row.update({k: t.get(k) for k in ("width", "height", "mips", "format", "editable", "reason",
                                                    "platform", "srgb")})
                row["readable"] = bool(t.get("readable"))
                if row["staged"]:
                    row["staged_info"] = meta[i.filename]
                rows.append(row)
        target_example = loose_target(src, rows[0]["path"]) if rows else None
        return {"src": src, "real": s.real, "zip_bytes": s.size, "textures": rows, "target_example": target_example,
                "source": f.desc}

    def _full_head(s, i):
        """Header-gedeelte: bundle-kop + TXCH. parse() valideert de mip-tabel tegen de datagrootte, dus we geven
        een buffer met de juiste lengte: de kop echt, de pixeldata als nullen (niet gelezen)."""
        head = s.head(i, 4096)
        return head + bytes(max(0, i.file_size - len(head)))

    # ------------------------------------------------------------------ voorbeelden en downloads
    def thumb_key(src, size, member, mx, mip):
        return hashlib.sha1(f"{src}|{size}|{member}|{mx}|{mip}".encode()).hexdigest()[:20]

    @app.get("/api/textures/tex.png")
    def tex_png(src: str, path: str, max: int = 256, download: bool = False):
        src, member = check_src(src), check_member(path)
        mx = None if download else min(int(max or 256), 2048)
        f = fs()
        real = f.find(src)
        if not real:
            raise HTTPException(404, f"{src} niet gevonden")
        key = thumb_key(src, f.size(real), member, mx, 0)
        cached = thumbs_dir / f"{key}.png"
        if cached.is_file():
            data = cached.read_bytes()
        else:
            with Src(src) as s:
                raw = s.read(member)
            try:
                data = T.png(T.decode(raw), mx)
            except BundleError as e:
                raise HTTPException(422, f"{short_name(member)}: {e}")
            if mx:
                cached.write_bytes(data)
        hdr = {"Cache-Control": "max-age=600"}
        if download:
            hdr["Content-Disposition"] = f'attachment; filename="{short_name(member)}.png"'
        return Response(data, media_type="image/png", headers=hdr)

    @app.get("/api/textures/staged.png")
    def staged_png(src: str, path: str, max: int = 512, download: bool = False):
        src, member = check_src(src), check_member(path)
        p = staged_path(src, member)
        if not p.is_file():
            raise HTTPException(404, "geen klaargezette versie")
        raw = p.read_bytes()
        img = T.decode(raw)
        data = T.png(img, None if download else min(int(max or 512), 2048))
        hdr = {"Cache-Control": "no-store"}
        if download:
            hdr["Content-Disposition"] = f'attachment; filename="{short_name(member)}_{img.width}x{img.height}.png"'
        return Response(data, media_type="image/png", headers=hdr)

    @app.get("/api/textures/staged.swatchbin")
    def staged_bin(src: str, path: str):
        src, member = check_src(src), check_member(path)
        p = staged_path(src, member)
        if not p.is_file():
            raise HTTPException(404, "geen klaargezette versie")
        return Response(p.read_bytes(), media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{member.rsplit("/", 1)[-1]}"'})

    # ------------------------------------------------------------------ nieuwe versie maken
    def make_image(raw, t, method, scale, sharpen, upload, kind):
        from PIL import Image, ImageFilter
        if method == "upload":
            p = C.safe_path(str(upload or ""))
            try:
                img = Image.open(p)
                img.load()
                img = img.convert("RGBA")
            except Exception as e:
                raise HTTPException(400, f"afbeelding niet te openen: {type(e).__name__}: {e}")
            w, h = t["width"] * scale, t["height"] * scale
            if img.size != (w, h):
                if abs(img.width / img.height - w / h) > 0.02:
                    raise HTTPException(400, f"verhouding klopt niet: verwacht {w}x{h} (of dezelfde verhouding)")
                img = img.resize((w, h), Image.LANCZOS)
            return img
        src_img = T.decode(raw, t)
        if scale == 1:
            raise HTTPException(400, "kies 2x of 4x om op te schalen")
        size = (src_img.width * scale, src_img.height * scale)
        if method == "ai" and kind != "normal":
            img = ai_upscale(src_img, scale)
        elif method in ("lanczos", "ai"):
            img = src_img.resize(size, Image.LANCZOS)
        else:
            raise HTTPException(400, "methode: upload, lanczos of ai")
        if sharpen and kind in ("color", "light"):
            rgb = img.convert("RGB").filter(ImageFilter.UnsharpMask(radius=1.2, percent=60, threshold=2))
            rgb = rgb.convert("RGBA")
            rgb.putalpha(img.getchannel("A"))
            img = rgb
        if kind == "normal" and t.get("encoding") == 5:
            import numpy as np
            a = np.array(img).astype(np.float32)
            x, y = a[..., 0] / 127.5 - 1, a[..., 1] / 127.5 - 1
            n = np.sqrt(np.maximum(x * x + y * y, 1.0))
            a[..., 0], a[..., 1] = (x / n + 1) * 127.5, (y / n + 1) * 127.5
            img = Image.fromarray(a.clip(0, 255).astype(np.uint8), "RGBA")
        return img

    def stage_one(s, src, member, method, scale, sharpen, upload=None):
        raw = s.read(member)
        try:
            t = T.parse(raw)
        except BundleError as e:
            raise HTTPException(422, f"{short_name(member)}: {e}")
        if not t["editable"]:
            raise HTTPException(422, f"{short_name(member)}: " + T.REASONS.get(t["reason"], (t["reason"],))[0])
        if max(t["width"], t["height"]) * scale > T.MAX_SIDE:
            raise HTTPException(400, f"{short_name(member)}: groter dan {T.MAX_SIDE} px na opschalen")
        kind = kind_of(member)
        img = make_image(raw, t, method, scale, sharpen, upload, kind)
        try:
            new = T.rebuild(raw, img, t)
        except BundleError as e:
            raise HTTPException(422, f"{short_name(member)}: {e}")
        p = staged_path(src, member)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(new)
        info = {"method": method, "scale": scale, "sharpen": bool(sharpen), "width": img.width, "height": img.height,
                "orig": [t["width"], t["height"]], "format": t["format"], "size": len(new), "orig_size": len(raw),
                "kind": kind, "created": time.time()}
        with state_lock:
            meta = staged_meta(src)
            meta[member] = info
            save_staged_meta(src, meta)
        return info

    def parse_opts(body):
        method = str(body.get("method") or "lanczos")
        if method not in ("upload", "lanczos", "ai"):
            raise HTTPException(400, "methode: upload, lanczos of ai")
        scale = int(body.get("scale") or (1 if method == "upload" else 2))
        if scale not in (1, 2, 4):
            raise HTTPException(400, "schaal: 1, 2 of 4")
        return method, scale, bool(body.get("sharpen", True))

    @app.post("/api/textures/stage")
    def stage(body: dict):
        src, member = check_src(body.get("src")), check_member(body.get("path"))
        method, scale, sharpen = parse_opts(body)
        with Src(src) as s:
            info = stage_one(s, src, member, method, scale, sharpen, body.get("upload"))
        return {"staged": member, **info}

    @app.post("/api/textures/unstage")
    def unstage(body: dict):
        src = check_src(body.get("src"))
        paths = body.get("paths") or ([body.get("path")] if body.get("path") else None)
        with state_lock:
            meta = staged_meta(src)
            todo = list(meta) if body.get("all") else [check_member(p) for p in (paths or [])]
            for m in todo:
                staged_path(src, m).unlink(missing_ok=True)
                meta.pop(m, None)
            save_staged_meta(src, meta)
        return {"removed": len(todo), "staged": len(meta)}

    # ------------------------------------------------------------------ hele bron in één keer
    def set_batch(**kw):
        with state_lock:
            BATCH.update(kw)

    @app.post("/api/textures/batch")
    def batch(body: dict):
        src = check_src(body.get("src"))
        method, scale, sharpen = parse_opts(body)
        if method == "upload":
            raise HTTPException(400, "alles tegelijk kan alleen met opschalen")
        if scale == 1:
            raise HTTPException(400, "kies 2x of 4x")
        kinds = [k for k in (body.get("kinds") or ["color", "light"]) if k in KINDS]
        min_side = int(body.get("min_side") or 64)
        with state_lock:
            if BATCH.get("state") == "running":
                raise HTTPException(409, "er loopt al een opschaal-taak")
            BATCH.clear()
            BATCH.update(state="running", src=src, done=0, total=0, skipped=[], errors=[], started=time.time(),
                         current="", method=method, scale=scale)

        def go():
            try:
                with Src(src) as s:
                    todo = []
                    for i in s.z.infolist():
                        if not i.filename.lower().endswith(".swatchbin") or kind_of(i.filename) not in kinds:
                            continue
                        try:
                            t = T.parse(_full_head(s, i))
                        except BundleError:
                            continue
                        if not t["editable"] or min(t["width"], t["height"]) < min_side:
                            BATCH["skipped"].append(short_name(i.filename))
                            continue
                        if max(t["width"], t["height"]) * scale > T.MAX_SIDE:
                            BATCH["skipped"].append(short_name(i.filename))
                            continue
                        todo.append(i.filename)
                    set_batch(total=len(todo))
                    for n, m in enumerate(todo):
                        set_batch(current=short_name(m))
                        try:
                            stage_one(s, src, m, method, scale, sharpen)
                        except HTTPException as e:
                            BATCH["errors"].append(f"{short_name(m)}: {e.detail}")
                        set_batch(done=n + 1)
                set_batch(state="done", finished=time.time(), current="")
            except HTTPException as e:
                set_batch(state="failed", error=e.detail, finished=time.time())
            except Exception as e:
                set_batch(state="failed", error=f"{type(e).__name__}: {str(e)[:300]}", finished=time.time())
        threading.Thread(target=go, daemon=True).start()
        return dict(BATCH)

    @app.get("/api/textures/batch")
    def batch_status():
        with state_lock:
            return dict(BATCH)

    # ------------------------------------------------------------------ installeren in de game
    def backup(rels, label):
        if getattr(C, "backup_to_game", None):
            return C.backup_to_game(rels, label)["id"], "game-pc"
        raise HTTPException(503, "Back-up alles is niet geladen: ModLab installeert niets zonder back-up")

    @app.post("/api/textures/install")
    def install(body: dict):
        """Zet de klaargezette texturen van één bron als losse bestanden in mediapc. dry_run (standaard) = plan."""
        src = check_src(body.get("src"))
        f = fs()
        meta = staged_meta(src)
        if not meta:
            raise HTTPException(400, "er zijn voor deze bron geen texturen klaargezet")
        files = []
        for m, info in sorted(meta.items()):
            p = staged_path(src, m)
            if not p.is_file():
                continue
            rel = loose_target(src, m)
            real = f.find(rel)
            files.append({"path": m, "name": short_name(m), "target": real or rel, "exists": bool(real),
                          "size": p.stat().st_size, "width": info.get("width"), "height": info.get("height")})
        plan = {"src": src, "files": files, "bytes": sum(x["size"] for x in files), "source": f.desc,
                "game_running": G.game_running(f)}
        if body.get("dry_run", True):
            return {"dry_run": True, **plan}
        if not files:
            raise HTTPException(400, "geen klaargezette bestanden gevonden")
        G.refuse_if_running(f)
        label = f"textures: {src.rsplit('/', 1)[-1]} ({len(files)} bestand(en))"
        bid, where = backup([x["target"] for x in files], label)
        log = [f"back-up ({where}): {bid}"]
        inst = installed()
        done = inst.setdefault(src, {})
        try:
            for x in files:
                data = staged_path(src, x["path"]).read_bytes()
                with io_lock, G.open_write(f, x["target"]) as out:
                    out.write(data)
                if f.size(x["target"]) != len(data):
                    raise HTTPException(502, f"controle mislukt: {x['target']} heeft een andere grootte")
                done[x["path"]] = {"target": x["target"], "size": len(data),
                                   "sha256": hashlib.sha256(data).hexdigest(), "installed": time.time(), "backup": bid}
                log.append(f"geschreven: {x['target']} ({len(data) / 1e6:.2f} MB)")
        except HTTPException as e:
            save_json(installed_file, inst)
            raise HTTPException(e.status_code, f"{e.detail} (terugzetten: back-up {bid})")
        except Exception as e:
            save_json(installed_file, inst)
            raise HTTPException(502, f"schrijven mislukt: {type(e).__name__}: {e} (terugzetten: back-up {bid})")
        save_json(installed_file, inst)
        return {"dry_run": False, **plan, "backup": bid, "where": where, "log": log}

    @app.post("/api/textures/uninstall")
    def uninstall(body: dict):
        """Haal de door ModLab gezette texturen van één bron weer uit mediapc (met back-up)."""
        src = check_src(body.get("src"))
        f = fs()
        inst = installed()
        mine = inst.get(src, {})
        files = []
        for m, x in sorted(mine.items()):
            real = f.find(x["target"])
            files.append({"path": m, "name": short_name(m), "target": real or x["target"], "exists": bool(real)})
        plan = {"src": src, "files": files, "game_running": G.game_running(f)}
        if body.get("dry_run", True):
            return {"dry_run": True, **plan}
        present = [x for x in files if x["exists"]]
        log = []
        if present:
            G.refuse_if_running(f)
            bid, where = backup([x["target"] for x in present], f"textures verwijderd: {src.rsplit('/', 1)[-1]}")
            log.append(f"back-up ({where}): {bid}")
            for x in present:
                with io_lock:
                    f.remove(x["target"])
                log.append(f"verwijderd: {x['target']}")
        inst.pop(src, None)
        save_json(installed_file, inst)
        return {"dry_run": False, **plan, "log": log or ["niets te verwijderen"]}
