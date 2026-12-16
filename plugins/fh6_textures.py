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
from contextlib import nullcontext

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


SINGLE_CHANNEL = {"BC4", "BC4 signed", "R8", "A8"}
MASK_NAMES = re.compile(r"^(back|front|left|right|top|bottom|wing|roof|hood|bonnet|trunk|glass(_\w+)?|side\w*)$")


def kind_of(name: str, fmt: str | None = None) -> str:
    """Soort texture uit naam en formaat: color (diffuse, logo's, meters), light (verlichting), normal, other (AO,
    maskers). Eén-kanaals formaten (BC4, R8) en livery-maskers (back, front, glass_*, …) zijn nooit 'color'."""
    n = GUID_RE.sub("", name.rsplit("/", 1)[-1].rsplit(".", 1)[0]).lower()
    if fmt in SINGLE_CHANNEL or MASK_NAMES.match(n):
        return "other"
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
    zips_file = root / "installed_zips.json"   # mode "zip": src -> {target, manifest_path, prior_line, members, ...}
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
        if not u and getattr(C, "ai", None):  # anders de worker van de AI-assistent (beheer op /ai.html)
            u = C.ai.worker_url()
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
        from plugins.ai_core import worker_headers
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "PNG")
        gate = C.ai.gpu_gate("textures") if getattr(C, "ai", None) else nullcontext()
        try:
            with gate:  # zelfde GPU-venster en wachtrij-slot als de AI-assistent
                r = requests.post(url + "/upscale", files={"image": ("in.png", buf.getvalue(), "image/png")},
                                  data={"scale": str(scale)}, timeout=900, headers=worker_headers())
        except HTTPException:
            raise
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

    class PrioLock:
        """Eén lezer tegelijk naar de game-pc; wie 'high' vraagt (grote preview, klaarzetten) gaat vóór de
        miniaturen die nog wachten."""

        def __init__(self):
            self.cv = threading.Condition()
            self.busy = False
            self.high_waiting = 0

        def acquire(self, high=False):
            with self.cv:
                if high:
                    self.high_waiting += 1
                try:
                    while self.busy or (not high and self.high_waiting):
                        self.cv.wait()
                finally:
                    if high:
                        self.high_waiting -= 1
                self.busy = True

        def release(self):
            with self.cv:
                self.busy = False
                self.cv.notify_all()

    game_io = PrioLock()
    OPEN = {}            # src -> {"sig", "fh", "z", "used"}: zips blijven even open (geen nieuwe inhoudsopgave per miniatuur)
    OPEN_IDLE, OPEN_MAX = 120, 3

    def close_open(src):
        e = OPEN.pop(src, None)
        if e:
            for x in (e["z"], e["fh"]):
                try:
                    x.close()
                except Exception:
                    pass

    RESOLVE = {}         # src -> (echt pad, grootte, tijd): find() leest per padstuk een map (media/Cars = 700 items)

    def resolve(src, fresh=False):
        hit = RESOLVE.get(src)
        if hit and not fresh and time.time() - hit[2] < 60:
            return hit[0], hit[1]
        f = fs()
        real = f.find(src)
        if not real:
            RESOLVE.pop(src, None)
            raise HTTPException(404, f"{src} niet gevonden in de game-map")
        size = f.size(real)
        RESOLVE[src] = (real, size, time.time())
        return real, size

    class Src:
        """Open zip op de game-bron (alleen inhoudsopgave + gevraagde bestanden worden gelezen). De zip blijft
        maximaal OPEN_IDLE seconden open zodat opvolgende miniaturen geen nieuwe inhoudsopgave hoeven te lezen."""

        def __init__(self, src, high=True):
            self.f = fs()
            self.src = src
            self.high = high
            self.real, self.size = resolve(src)

        def __enter__(self):
            game_io.acquire(self.high)
            try:
                now = time.time()
                for k in [k for k, e in OPEN.items() if now - e["used"] > OPEN_IDLE]:
                    close_open(k)
                e = OPEN.get(self.src)
                if e and e["sig"] != (self.real, self.size):
                    close_open(self.src)
                    e = None
                if not e:
                    while len(OPEN) >= OPEN_MAX:
                        close_open(min(OPEN, key=lambda k: OPEN[k]["used"]))
                    fh = self.f.open(self.real)
                    try:
                        try:
                            z = zipfile.ZipFile(fh)
                        except zipfile.BadZipFile:
                            raise HTTPException(415, f"{self.real} is geen gewone zip")
                        if any(i.compress_type not in (0, 8) for i in z.infolist()):
                            raise HTTPException(415, f"{self.real} is versleuteld of gebruikt een onbekende "
                                                     "zip-methode; ModLab pakt die bewust niet uit")
                    except BaseException:
                        fh.close()
                        raise
                    e = OPEN[self.src] = {"sig": (self.real, self.size), "fh": fh, "z": z, "used": now}
                self.z = e["z"]
            except BaseException:
                game_io.release()
                raise
            return self

        def __exit__(self, exc_type, exc, tb):
            try:
                if exc_type and not issubclass(exc_type, HTTPException):
                    close_open(self.src)        # bv. verbroken SMB-verbinding: volgende keer opnieuw openen
                elif self.src in OPEN:
                    OPEN[self.src]["used"] = time.time()
            finally:
                game_io.release()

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

    def read_member(src, member, high=True):
        with Src(src, high) as s:
            return s.read(member)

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

    def installed_zips():
        return load_json(zips_file, {})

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
                "installed": [{"src": s, "count": len(v)} for s, v in inst.items() if v]
                + [{"src": s, "count": len(z.get("members", [])), "mode": "zip"} for s, z in installed_zips().items()],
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
        game_io.acquire(True)
        try:
            entries = f.listdir(real)
        finally:
            game_io.release()
        out = [{"src": f"media/Cars/{e.name}", "name": e.name[:-4], "size": e.size}
               for e in entries if not e.is_dir and e.name.lower().endswith(".zip")]
        cars_cache["list"] = out
        return out

    @app.get("/api/textures/list")
    def tex_list(src: str):
        src = check_src(src)
        meta = staged_meta(src)
        inst = installed().get(src, {})
        zinst = set(installed_zips().get(src, {}).get("members", []))
        f = fs()
        resolve(src, fresh=True)
        rows = []
        with Src(src) as s:
            for i in s.z.infolist():
                if not i.filename.lower().endswith(".swatchbin"):
                    continue
                row = {"path": i.filename, "name": short_name(i.filename), "kind": kind_of(i.filename, None),
                       "bytes": i.file_size, "staged": i.filename in meta,
                       "installed": i.filename in inst or i.filename in zinst,
                       "installed_mode": "zip" if i.filename in zinst else ("loose" if i.filename in inst else None)}
                try:
                    t = T.parse(_full_head(s, i))
                except BundleError as e:
                    row.update(editable=False, readable=False, reason="header", error=str(e))
                    rows.append(row)
                    continue
                row.update({k: t.get(k) for k in ("width", "height", "mips", "format", "editable", "reason",
                                                    "platform", "srgb")})
                row["readable"] = bool(t.get("readable"))
                row["kind"] = kind_of(i.filename, t.get("format"))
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
        _real, size = resolve(src)
        key = thumb_key(src, size, member, mx, 0)
        cached = thumbs_dir / f"{key}.png"
        if cached.is_file():
            data = cached.read_bytes()
        else:
            raw = read_member(src, member, high=mx is None or mx > 256)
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

    def stage_one(src, member, method, scale, sharpen, upload=None):
        raw = read_member(src, member)            # lezen onder de game-lock, rekenen erbuiten
        try:
            t = T.parse(raw)
        except BundleError as e:
            raise HTTPException(422, f"{short_name(member)}: {e}")
        if not t["editable"]:
            raise HTTPException(422, f"{short_name(member)}: " + T.REASONS.get(t["reason"], (t["reason"],))[0])
        if max(t["width"], t["height"]) * scale > T.MAX_SIDE:
            raise HTTPException(400, f"{short_name(member)}: groter dan {T.MAX_SIDE} px na opschalen")
        kind = kind_of(member, t.get("format"))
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
        info = stage_one(src, member, method, scale, sharpen, body.get("upload"))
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

    def batch_plan(src, kinds, scale, min_side):
        """Welke texturen 'alles opschalen' zou doen, met grootte nu en daarna (= ruwe schatting van het extra
        videogeheugen: BC-texturen staan in de GPU ongeveer even groot als in het bestand)."""
        todo, skipped = [], []
        with Src(src) as s:
            for i in s.z.infolist():
                if not i.filename.lower().endswith(".swatchbin"):
                    continue
                try:
                    t = T.parse(_full_head(s, i))
                except BundleError:
                    continue
                k = kind_of(i.filename, t.get("format"))
                if k not in kinds:
                    continue
                name = short_name(i.filename)
                if not t["editable"]:
                    skipped.append({"name": name, "why": t["reason"]})
                elif min(t["width"], t["height"]) < min_side:
                    skipped.append({"name": name, "why": "small"})
                elif max(t["width"], t["height"]) * scale > T.MAX_SIDE:
                    skipped.append({"name": name, "why": "max"})
                else:
                    todo.append({"path": i.filename, "name": name, "kind": k, "format": t["format"],
                                 "width": t["width"], "height": t["height"], "bytes": t["data_size"],
                                 "new_width": t["width"] * scale, "new_height": t["height"] * scale,
                                 "new_bytes": t["data_size"] * scale * scale})
        now = sum(x["bytes"] for x in todo)
        after = sum(x["new_bytes"] for x in todo)
        return {"src": src, "scale": scale, "kinds": kinds, "files": todo, "skipped": skipped, "count": len(todo),
                "bytes_now": now, "bytes_after": after, "vram_extra": after - now}

    @app.post("/api/textures/batch")
    def batch(body: dict):
        """dry_run=true (standaard): alleen het plan. dry_run=false: klaarzetten op de achtergrond."""
        src = check_src(body.get("src"))
        method, scale, sharpen = parse_opts(body)
        if method == "upload":
            raise HTTPException(400, "alles tegelijk kan alleen met opschalen")
        if scale == 1:
            raise HTTPException(400, "kies 2x of 4x")
        kinds = [k for k in (body.get("kinds") or ["color", "light"]) if k in KINDS]
        min_side = int(body.get("min_side") or 64)
        plan = batch_plan(src, kinds, scale, min_side)
        if body.get("dry_run", True):
            return {"dry_run": True, **plan}
        with state_lock:
            if BATCH.get("state") == "running":
                raise HTTPException(409, "er loopt al een opschaal-taak")
            BATCH.clear()
            BATCH.update(state="running", src=src, done=0, total=plan["count"], skipped=[x["name"] for x in plan["skipped"]],
                         errors=[], started=time.time(), current="", method=method, scale=scale)

        def go():
            try:
                for n, x in enumerate(plan["files"]):
                    set_batch(current=x["name"])
                    try:
                        stage_one(src, x["path"], method, scale, sharpen)   # per texture de lock: previews kunnen tussendoor
                    except HTTPException as e:
                        BATCH["errors"].append(f"{x['name']}: {e.detail}")
                    set_batch(done=n + 1)
                set_batch(state="done", finished=time.time(), current="")
            except Exception as e:
                set_batch(state="failed", error=f"{type(e).__name__}: {str(e)[:300]}", finished=time.time())
        threading.Thread(target=go, daemon=True).start()
        return {"dry_run": False, **dict(BATCH)}

    @app.get("/api/textures/batch")
    def batch_status():
        with state_lock:
            return dict(BATCH)

    # ------------------------------------------------------------------ installeren in de game
    def backup(rels, label):
        if getattr(C, "backup_to_game", None):
            return C.backup_to_game(rels, label)["id"], "game-pc"
        raise HTTPException(503, "Back-up alles is niet geladen: ModLab installeert niets zonder back-up")

    def originals_path(src, member):
        return root / "originals" / src[len("media/"):-len(".zip")] / member

    def locked_io(fn, *a):
        game_io.acquire(True)
        try:
            return fn(*a)
        finally:
            game_io.release()

    def pick(body, keys):
        paths = body.get("paths")
        if not paths:
            return keys
        want = {check_member(p) for p in paths}
        return [k for k in keys if k in want]

    @app.post("/api/textures/install")
    def install(body: dict):
        """Zet de klaargezette texturen van één bron als losse bestanden in mediapc. dry_run (standaard) = plan.
        paths = alleen deze texturen (bv. één als proef). Stond er al een bestand (bv. een community-mod), dan
        bewaart ModLab dat op de server en zet het bij 'Verwijderen' terug."""
        src = check_src(body.get("src"))
        mode = str(body.get("mode") or "loose")
        if mode not in ("loose", "zip"):
            raise HTTPException(400, "mode: loose of zip")
        if mode == "zip":
            return install_zip(src, body)
        f = fs()
        meta = staged_meta(src)
        if not meta:
            raise HTTPException(400, "er zijn voor deze bron geen texturen klaargezet")
        mine = installed().get(src, {})
        files = []
        for m in pick(body, sorted(meta)):
            info = meta[m]
            p = staged_path(src, m)
            if not p.is_file():
                continue
            rel = loose_target(src, m)
            real = f.find(rel)
            files.append({"path": m, "name": short_name(m), "target": real or rel, "exists": bool(real),
                          "foreign": bool(real) and m not in mine,
                          "size": p.stat().st_size, "width": info.get("width"), "height": info.get("height")})
        plan = {"src": src, "mode": "loose", "files": files, "bytes": sum(x["size"] for x in files), "source": f.desc,
                "game_running": G.game_running(f)}
        if src in installed_zips():
            plan["note"] = "zip"   # er staat al een eigen zip van deze bron in mediapc: die wint mogelijk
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
                prev = done.get(x["path"], {})
                orig = prev.get("original", False)
                if x["foreign"]:
                    old = locked_io(f.read_bytes, x["target"])
                    op = originals_path(src, x["path"])
                    op.parent.mkdir(parents=True, exist_ok=True)
                    op.write_bytes(old)
                    orig = True
                    log.append(f"bestond al, bewaard om terug te zetten: {x['target']}")
                data = staged_path(src, x["path"]).read_bytes()

                def write(target=x["target"], data=data):
                    with G.open_write(f, target) as out:
                        out.write(data)
                    return f.size(target)
                if locked_io(write) != len(data):
                    raise HTTPException(502, f"controle mislukt: {x['target']} heeft een andere grootte")
                done[x["path"]] = {"target": x["target"], "size": len(data), "original": orig,
                                   "sha256": hashlib.sha256(data).hexdigest(), "installed": time.time(), "backup": bid}
                log.append(f"geschreven: {x['target']} ({len(data) / 1e6:.2f} MB)")
        except HTTPException as e:
            save_json(installed_file, inst)
            raise HTTPException(e.status_code, f"{e.detail} (terugzetten: back-up {bid})")
        except Exception as e:
            save_json(installed_file, inst)
            raise HTTPException(502, f"schrijven mislukt: {type(e).__name__}: {e} (terugzetten: back-up {bid})")
        save_json(installed_file, inst)
        if getattr(C, "owncopy_register", None):
            C.owncopy_register("texture", [src], f"texturen: {len(files)} bestand(en)", car=car_of(src))
        return {"dry_run": False, **plan, "backup": bid, "where": where, "log": log}

    @app.post("/api/textures/uninstall")
    def uninstall(body: dict):
        """Haal de door ModLab gezette texturen van één bron weer uit mediapc (met back-up). Een bestand dat er vóór
        de installatie al stond wordt teruggezet in plaats van verwijderd. paths = alleen deze texturen."""
        src = check_src(body.get("src"))
        if src in installed_zips() and not body.get("_loose"):
            if body.get("paths"):
                raise HTTPException(400, "deze bron staat als zip in de game: die gaat alleen als geheel terug")
            zr = uninstall_zip(src, bool(body.get("dry_run", True)))
            if not installed().get(src):
                return zr
            lr = uninstall({**body, "src": src, "_loose": True})
            return {**lr, "files": zr["files"] + lr["files"], "log": zr.get("log", []) + lr.get("log", [])}
        f = fs()
        inst = installed()
        mine = inst.get(src, {})
        files = []
        for m in pick(body, sorted(mine)):
            x = mine[m]
            real = f.find(x["target"])
            has_orig = bool(x.get("original")) and originals_path(src, m).is_file()
            changed = bool(real) and f.size(real) != x.get("size")
            files.append({"path": m, "name": short_name(m), "target": real or x["target"], "exists": bool(real),
                          "action": "restore" if has_orig else ("remove" if real else "none"), "changed": changed})
        plan = {"src": src, "files": files, "game_running": G.game_running(f)}
        if body.get("dry_run", True):
            return {"dry_run": True, **plan}
        todo = [x for x in files if x["action"] != "none"]
        log = []
        if todo:
            G.refuse_if_running(f)
            bid, where = backup([x["target"] for x in todo], f"textures verwijderd: {src.rsplit('/', 1)[-1]}")
            log.append(f"back-up ({where}): {bid}")
            for x in todo:
                if x["action"] == "restore":
                    data = originals_path(src, x["path"]).read_bytes()

                    def write(target=x["target"], data=data):
                        with G.open_write(f, target) as out:
                            out.write(data)
                    locked_io(write)
                    originals_path(src, x["path"]).unlink(missing_ok=True)
                    log.append(f"teruggezet (stond er al vóór ModLab): {x['target']}")
                else:
                    locked_io(f.remove, x["target"])
                    log.append(f"verwijderd: {x['target']}")
        for x in files:
            mine.pop(x["path"], None)
        if not mine:
            inst.pop(src, None)
        save_json(installed_file, inst)
        return {"dry_run": False, **plan, "log": log or ["niets te verwijderen"]}

    # ------------------------------------------------------------------ installeren als zip (met manifest)
    # Ronde 9 (2.1): losse texturen in mediapc werden voor de kaart niet geladen, een volledige zip met een regel in
    # zipmanifest.user.xml wel. Mode "zip" doet dat voor elke bron: kopie van de zip (zelfde namen, volgorde en
    # methode), alleen de klaargezette texturen vervangen, als mediapc/<pad>.zip + regel in zipmanifest.user.xml.
    # Stond daar al een zip (bv. een community-automod), dan is die de basis en bewaart ModLab hem om terug te zetten.
    def zip_target(src):
        return "mediapc/" + src[len("media/"):]

    def zip_original_path(src):
        return root / "zip-originals" / src[len("media/"):]

    def install_zip(src, body):
        from plugins import fh6_map as M      # zelfde zip-bouw en manifest-regels als de kaart (PR 82)
        f = fs()
        meta = staged_meta(src)
        if not meta:
            raise HTTPException(400, "er zijn voor deze bron geen texturen klaargezet")
        zst = installed_zips()
        prev = zst.get(src, {})
        members = sorted(set(pick(body, sorted(meta))) | set(m for m in prev.get("members", []) if m in meta))
        members = [m for m in members if staged_path(src, m).is_file()]
        if not members:
            raise HTTPException(400, "geen klaargezette bestanden gevonden")
        tgt = zip_target(src)
        treal = f.find(tgt)
        foreign = bool(treal) and not prev
        base = "mediapc" if (foreign or prev.get("base") == "mediapc") else "media"
        mreal = f.find(M.MANIFEST)
        files = [{"path": m, "name": short_name(m), "target": f"{tgt} → {m}", "size": staged_path(src, m).stat().st_size,
                  "width": meta[m].get("width"), "height": meta[m].get("height")} for m in members]
        plan = {"src": src, "mode": "zip", "target": treal or tgt, "base": base, "foreign": foreign,
                "files": files, "bytes": sum(x["size"] for x in files), "manifest": M.MANIFEST if mreal else None,
                "loose": len(installed().get(src, {})), "source": f.desc, "game_running": G.game_running(f)}
        if body.get("dry_run", True):
            return {"dry_run": True, **plan}
        if not mreal:
            raise HTTPException(404, f"{M.MANIFEST} niet gevonden in de game-map: zonder die regel laadt de game de zip niet")
        G.refuse_if_running(f)
        loose = installed().get(src, {})
        rels = [tgt, M.MANIFEST] + [x["target"] for x in loose.values()]
        bid, where = backup(rels, f"textures als zip: {src.rsplit('/', 1)[-1]} ({len(members)} texture(s))")
        log = [f"back-up ({where}): {bid}"]
        # basis-zip: de bestaande mod-zip (eerste keer bewaard op de server) of het origineel uit media/
        if base == "mediapc":
            op = zip_original_path(src)
            if foreign:
                data = locked_io(f.read_bytes, treal)
                if len(data) != f.size(treal):
                    raise HTTPException(502, f"{treal} onvolledig gelezen")
                op.parent.mkdir(parents=True, exist_ok=True)
                op.write_bytes(data)
                log.append(f"bestaande zip bewaard om terug te zetten: {treal}")
            orig = op.read_bytes()
        else:
            real, size = resolve(src, fresh=True)
            orig = locked_io(f.read_bytes, real)
            if len(orig) != size:
                raise HTTPException(502, f"{src} onvolledig gelezen")
        try:
            zipfile.ZipFile(io.BytesIO(orig))
        except zipfile.BadZipFile:
            raise HTTPException(415, "de basis-zip is geen gewone zip")
        data = M.build_zip(orig, {m: staged_path(src, m).read_bytes() for m in members})
        path, line = M.manifest_entry(data, tgt)
        raw = locked_io(f.read_bytes, mreal)            # vers gelezen, vlak voor het schrijven
        (root / "manifest-copies").mkdir(exist_ok=True)
        (root / "manifest-copies" / f"zipmanifest_{bid}.xml").write_bytes(raw)
        prior = prev.get("prior_line") if prev else next(
            (l for l in raw.decode("utf-8-sig").splitlines() if f'path="{path}"' in l), None)
        new, added, changed = M.manifest_add(raw, [(path, line)])

        def write(rel, b):
            with G.open_write(f, rel) as out:
                out.write(b)
            if f.size(rel) != len(b):
                raise HTTPException(502, f"controle mislukt: {rel} heeft na het schrijven een andere grootte")
        try:
            locked_io(write, treal or tgt, data)
            log.append(f"geschreven: {treal or tgt} ({len(data) / 1e6:.1f} MB, {len(members)} texture(s) vervangen)")
            if added or changed:
                locked_io(write, mreal, new)
            log.append(f"{M.MANIFEST}: " + ("regel toegevoegd" if added else "regel bijgewerkt" if changed else "al correct"))
        except HTTPException as e:
            raise HTTPException(e.status_code, f"{e.detail} (terugzetten: back-up {bid})")
        zst[src] = {"target": treal or tgt, "manifest_path": path, "prior_line": prior, "base": base,
                    "members": members, "size": len(data), "backup": bid, "installed": time.time()}
        save_json(zips_file, zst)
        if loose:      # losse bestanden van een eerdere installatie weghalen (zitten in de back-up)
            log += uninstall_loose(src).get("log", [])
        if getattr(C, "owncopy_register", None):
            C.owncopy_register("texture", [src], f"texturen als zip: {len(members)} bestand(en)", car=car_of(src))
        return {"dry_run": False, **plan, "backup": bid, "where": where, "log": log}

    def uninstall_loose(src):
        """Alleen de losse bestanden van deze bron terugzetten/weghalen (zonder de zip aan te raken)."""
        return uninstall({"src": src, "dry_run": False, "_loose": True})

    def uninstall_zip(src, dry):
        from plugins import fh6_map as M
        f = fs()
        zst = installed_zips()
        z = zst.get(src)
        if not z:
            return {"dry_run": dry, "src": src, "files": [], "log": []}
        real = f.find(z["target"])
        op = zip_original_path(src)
        restore = z.get("base") == "mediapc" and op.is_file()
        files = [{"path": z["target"], "name": z["target"].rsplit("/", 1)[-1], "target": real or z["target"],
                  "exists": bool(real), "action": "restore" if restore else ("remove" if real else "none"),
                  "changed": bool(real) and f.size(real) != z.get("size"), "mode": "zip"}]
        plan = {"src": src, "mode": "zip", "files": files, "game_running": G.game_running(f)}
        if dry:
            return {"dry_run": True, **plan}
        G.refuse_if_running(f)
        mreal = f.find(M.MANIFEST)
        bid, where = backup([z["target"]] + ([M.MANIFEST] if mreal else []), f"textures-zip terug: {src.rsplit('/', 1)[-1]}")
        log = [f"back-up ({where}): {bid}"]

        def write(rel, b):
            with G.open_write(f, rel) as out:
                out.write(b)
        if restore:
            locked_io(write, z["target"], op.read_bytes())
            op.unlink(missing_ok=True)
            log.append(f"teruggezet (stond er al vóór ModLab): {z['target']}")
        elif real:
            locked_io(f.remove, real)
            log.append(f"verwijderd: {real}")
        if mreal:
            raw = locked_io(f.read_bytes, mreal)
            if z.get("prior_line"):
                new, _a, _c = M.manifest_add(raw, [(z["manifest_path"], z["prior_line"])])
                note = "oude regel teruggezet"
            else:
                new = M.manifest_drop(raw, [z["manifest_path"]])
                note = "eigen regel weggehaald"
            if new != raw:
                locked_io(write, mreal, new)
            log.append(f"{M.MANIFEST}: {note}")
        zst.pop(src, None)
        save_json(zips_file, zst)
        return {"dry_run": False, **plan, "backup": bid, "log": log}

    # voor fh6_branding (logo's/laadschermen): zelfde lees-lock, klaarzetten, installeren en terugzetten
    C.textures_read = read_member
    C.textures_stage = stage_one
    C.textures_install = install
    C.textures_uninstall = uninstall
    C.textures_staged_meta = staged_meta
    C.textures_installed = installed
    C.textures_installed_zips = installed_zips
    C.textures_unstage = unstage

    def forget(src):
        """Registratie van een bron vergeten nadat een andere plugin (fh6_map: restanten opruimen) de bestanden zelf
        heeft weggehaald. Raakt de game niet aan."""
        inst = installed()
        if inst.pop(src, None) is not None:
            save_json(installed_file, inst)
        zst = installed_zips()
        if zst.pop(src, None) is not None:
            save_json(zips_file, zst)
            zip_original_path(src).unlink(missing_ok=True)
    C.textures_forget = forget

    # ------------------------------------------------------------------ V3: Mijn eigen kopieën (soort texture)
    def car_of(src):
        m = re.fullmatch(r"media/Cars/([^/]+)\.zip", src, re.I)
        return m.group(1) if m else None

    def oc_list():
        out = []
        for src, files in installed().items():
            if not files:
                continue
            out.append({"id": src, "name": src[len("media/"):], "car": car_of(src), "names": [src],
                        "files": [x.get("target") for x in files.values()], "count": len(files),
                        "size": sum(int(x.get("size") or 0) for x in files.values()),
                        "when": max((x.get("installed") or 0) for x in files.values()) or None,
                        "actions": ["revert", "delete"], "origin": f"texturen: {len(files)} bestand(en)",
                        "note": "terugzetten laat de klaargezette texturen op de server staan; verwijderen ook die"})
        seen = {o["id"]: o for o in out}
        for src, z in installed_zips().items():
            row = {"id": src, "name": src[len("media/"):] + " (zip)", "car": car_of(src), "names": [src],
                   "files": [z.get("target"), "zipmanifest.user.xml"], "count": len(z.get("members", [])),
                   "size": int(z.get("size") or 0), "when": z.get("installed"), "actions": ["revert", "delete"],
                   "origin": f"texturen als zip: {len(z.get('members', []))} bestand(en)",
                   "note": "terugzetten haalt de zip en de manifest-regel weg (of zet de vorige mod-zip terug)"}
            if src in seen:     # zowel los als zip: één rij
                o = seen[src]
                o["files"] = row["files"] + o["files"]
                o["count"] += row["count"]
                o["size"] += row["size"]
                o["name"] = row["name"]
            else:
                out.append(row)
        return out

    def oc_revert(src, dry_run=True, **_):
        r = uninstall({"src": src, "dry_run": dry_run})
        return {"files": r.get("files", []), "game_running": r.get("game_running"), "log": r.get("log", [])}

    def oc_delete(src, dry_run=True, **_):
        r = oc_revert(src, dry_run)
        if not dry_run:
            n = unstage({"src": src, "all": True})["removed"]
            r["log"].append(f"klaargezette texturen op de server verwijderd: {n}")
        return r

    if getattr(C, "owncopy_handler", None):
        C.owncopy_handler("texture", list=oc_list, revert=oc_revert, delete=oc_delete)

    def list_names(src, high=True):
        """Alleen de inhoudsopgave (naam, grootte) van een zip: één leesactie, geen headers per texture."""
        src = check_src(src)
        with Src(src, high) as s:
            return [(i.filename, i.file_size) for i in s.z.infolist() if i.filename.lower().endswith(".swatchbin")]
    C.textures_names = list_names
