"""FH6 Logo's & laadschermen: splash, UI-afbeeldingen (logo's, key-art, iconen) en video's (laadschermen) vervangen
door eigen afbeeldingen, uit een upload of uit een zoekopdracht.

Waar het staat (onderzocht 13-12-2026, allemaal gewone bestanden of Deflate-zips, niets versleuteld):
  - game-root: SplashScreen.png (1920x1080) en AppWindowSplash.bmp (620x300): direct vervangen.
  - media/UI/Textures/**/*.zip (Anthem, Data_Bound/*, HiRes/...): .swatchbin in de zip. Vervangen als los bestand
    in mediapc op het pad binnen de zip (mediapc/UI/Textures/hires/Anthem/x.swatchbin, zoals community-mods doen).
    HiRes/ is dezelfde afbeelding 2x zo groot: ModLab vervangt beide versies. Klaarzetten, installeren en
    terugzetten lopen via de FH6 Textures-plugin (zelfde back-up, lees-lock en bewaarde originelen).
  - media/UI/Videos/*.bk2 en hires/*.bk2 (Bink 2): laadschermen pgc36xx_loading_N enz. ModLab kan geen Bink 2
    maken; upload een zelfgemaakte .bk2 (bv. met RAD Video Tools) of kies een andere video uit de game.
    Installeren = mediapc/UI/Videos/<naam>.bk2 en mediapc/UI/Videos/hires/<naam>.bk2.
Zips met een andere methode dan 0/8 (bv. methode 22, versleuteld) worden geweigerd.
Schrijven naar de game weigert (409) als forzahorizon6.exe draait, en altijd eerst een gerichte back-up.

Zoeken: geen scraping. Openverse en Wikimedia Commons (gratis, met licentie-info) werken zonder sleutel; Google
Programmable Search (stopt 1-1-2027, geen nieuwe klanten) en Brave Search alleen met een eigen sleutel. Sleutels
staan versleuteld (Fernet) in data/branding/keys.enc met de sleutel uit MODLAB_SECRET_KEY of data/branding/.secret.key;
ze worden nooit teruggegeven of gelogd. Gedownloade afbeeldingen blijven in data/branding/library (privégebruik).
"""
from __future__ import annotations

import base64
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import socket
import threading
import time
import uuid
from urllib.parse import urlparse

from fastapi import HTTPException
from fastapi.responses import Response

from plugins import fh6_gamefiles as G
from plugins import fh6_textures_format as T
from plugins.fh6_livery_format import BundleError

ID = "fh6_branding"
NAME = "FH6 Logo's & laadschermen"
OPS = []

UA = "ModLab/1.0 (private game-modding tool; image search)"
UI_TEX = "media/UI/Textures"
UI_ZIP_RE = re.compile(r"media/UI/Textures/([A-Za-z0-9_ .()+-]+/)*[A-Za-z0-9_ .()+-]+\.zip", re.I)
MEMBER_RE = re.compile(r"[A-Za-z0-9_ .()+-]+(/[A-Za-z0-9_ .()+-]+)*\.swatchbin", re.I)
VIDEO_DIR, VIDEO_TARGET = "media/UI/Videos", "mediapc/UI/Videos"
VIDEO_RE = re.compile(r"[A-Za-z0-9_.-]{1,120}")
LIB_RE = re.compile(r"[0-9a-f]{16}")
MAX_DOWNLOAD = 25 << 20
MAX_PIXELS = 8192 * 8192

SPLASH = {
    "splash": {"rel": "SplashScreen.png", "size": (1920, 1080), "fmt": "PNG", "mode": "RGBA",
               "nl": "Opstartscherm (SplashScreen.png)", "en": "Start-up splash (SplashScreen.png)"},
    "window": {"rel": "AppWindowSplash.bmp", "size": (620, 300), "fmt": "BMP", "mode": "RGB",
               "nl": "Venster tijdens het laden (AppWindowSplash.bmp)", "en": "Loading window (AppWindowSplash.bmp)"},
}

# uitgelichte zips (de rest staat ook in de lijst, zonder uitleg)
ZIP_LABELS = {
    "Data_Bound/LoadSaveRouteKeyArt.zip": ("Laadscherm-/opslaan-afbeeldingen (key-art)", "Loading/save screen key art"),
    "Anthem.zip": ("Logo's, iconen, radiologo's, HUD (Anthem)", "Logos, icons, radio logos, HUD (Anthem)"),
    "Data_Bound/Anthem.zip": ("Algemene UI-afbeeldingen", "General UI images"),
    "Data_Bound/PauseMenu_Images.zip": ("Pauzemenu-tegels", "Pause menu tiles"),
    "Data_Bound/Aftermarket_Logos.zip": ("Merklogo's (aftermarket)", "Aftermarket brand logos"),
    "Data_Bound/Badges.zip": ("Badges", "Badges"),
    "Data_Bound/Promo.zip": ("Promo-afbeeldingen", "Promo images"),
    "Data_Bound/EventInfoKeyArt.zip": ("Event key-art", "Event key art"),
    "Data_Bound/Spinner.zip": ("Laad-spinner", "Loading spinner"),
    "Data_Bound/HDRImages.zip": ("HDR-afbeeldingen", "HDR images"),
    "Data_Bound/VideoTiles.zip": ("Videotegels", "Video tiles"),
    "Localized.zip": ("Afbeeldingen met tekst (per taal)", "Images with text (per language)"),
}
VIDEO_LABELS = [
    (re.compile(r"pgc36\d\d_loading_(\d+)", re.I), "Laadscherm {0}", "Loading screen {0}"),
    (re.compile(r"pgc3556_start_screen", re.I), "Startscherm (titel)", "Start screen (title)"),
    (re.compile(r"pgc3555_opening_cinematic", re.I), "Openingsfilm", "Opening cinematic"),
    (re.compile(r"pgc3532_ie_dj_opening_loading", re.I), "Laden na de opening", "Loading after the opening"),
    (re.compile(r"^loading_spinner$", re.I), "Laad-spinner", "Loading spinner"),
    (re.compile(r"seasons?_change_(\w+)", re.I), "Seizoenswissel {0}", "Season change {0}"),
    (re.compile(r"T10_MS_Combined", re.I), "Studio-logo's bij het opstarten", "Studio logos at start-up"),
]


def video_label(name):
    for rx, nl, en in VIDEO_LABELS:
        m = rx.search(name)
        if m:
            g = m.groups()
            return nl.format(*g), en.format(*g)
    return None, None


def pair_src(src):
    """media/UI/Textures/X.zip <-> media/UI/Textures/HiRes/X.zip (zelfde afbeelding, HiRes = 2x)."""
    pre = UI_TEX + "/"
    rest = src[len(pre):]
    if rest.lower().startswith("hires/"):
        return pre + rest[len("hires/"):]
    return pre + "HiRes/" + rest


def fit(img, w, h, mode="cover", px=0.5, py=0.5, bg=None):
    """Afbeelding passend maken op precies w x h. cover = vullen en bijsnijden (px/py = welk deel blijft, 0..1),
    contain = helemaal zichtbaar met randen (bg = '#rrggbb' of leeg = transparant), stretch = uitrekken."""
    from PIL import Image
    img = img.convert("RGBA")
    px, py = min(max(float(px), 0.0), 1.0), min(max(float(py), 0.0), 1.0)
    if mode == "stretch":
        return img.resize((w, h), Image.LANCZOS)
    if mode == "contain":
        s = min(w / img.width, h / img.height)
        nw, nh = max(1, round(img.width * s)), max(1, round(img.height * s))
        fill = (0, 0, 0, 0)
        if bg:
            m = re.fullmatch(r"#?([0-9a-fA-F]{6})", str(bg))
            if not m:
                raise HTTPException(400, "achtergrond als #rrggbb")
            v = int(m.group(1), 16)
            fill = (v >> 16, (v >> 8) & 255, v & 255, 255)
        out = Image.new("RGBA", (w, h), fill)
        out.alpha_composite(img.resize((nw, nh), Image.LANCZOS), (round((w - nw) * px), round((h - nh) * py)))
        return out
    if mode != "cover":
        raise HTTPException(400, "passen: cover, contain of stretch")
    s = max(w / img.width, h / img.height)
    nw, nh = max(w, round(img.width * s)), max(h, round(img.height * s))
    big = img.resize((nw, nh), Image.LANCZOS)
    x, y = round((nw - w) * px), round((nh - h) * py)
    return big.crop((x, y, x + w, y + h))


def strip_html(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(s or ""))).strip()[:200]


def check_public_url(url):
    """Alleen http(s) naar publieke adressen (de server staat online: geen verzoeken naar het eigen netwerk)."""
    u = urlparse(str(url or ""))
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
        raise HTTPException(400, "alleen een gewone http(s)-link naar een afbeelding")
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except OSError:
        raise HTTPException(400, f"{u.hostname} niet gevonden")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            raise HTTPException(400, "links naar het eigen netwerk zijn niet toegestaan")
    return u


class Secrets:
    """API-sleutels versleuteld op schijf. Waarden verlaten deze klasse alleen richting de zoekdienst."""

    def __init__(self, root):
        self.file, self.keyfile = root / "keys.enc", root / ".secret.key"
        self.lock = threading.Lock()

    def _fernet(self):
        from cryptography.fernet import Fernet
        env = os.environ.get("MODLAB_SECRET_KEY", "").strip()
        if env:
            return Fernet(base64.urlsafe_b64encode(hashlib.sha256(env.encode()).digest()))
        if not self.keyfile.is_file():
            k = Fernet.generate_key()
            fd = os.open(self.keyfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(k)
        return Fernet(self.keyfile.read_bytes().strip())

    def load(self):
        if not self.file.is_file():
            return {}
        try:
            return json.loads(self._fernet().decrypt(self.file.read_bytes()))
        except Exception:
            return {}       # andere sleutel of beschadigd: opnieuw invullen

    def save(self, data):
        with self.lock:
            tok = self._fernet().encrypt(json.dumps(data).encode())
            tmp = self.file.with_suffix(".part")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(tok)
            tmp.replace(self.file)


def register(app, C):
    root = C.DATA / "branding"
    lib_dir, staged_dir, orig_dir, fit_dir = root / "library", root / "staged", root / "originals", C.UPLOAD / "branding-fit"
    for d in (lib_dir, staged_dir, orig_dir, fit_dir):
        d.mkdir(parents=True, exist_ok=True)
    installed_file = root / "installed.json"
    secrets = Secrets(root)
    state_lock = threading.Lock()
    io_lock = threading.Lock()          # eigen leesacties naar de game-pc na elkaar (VM loopt vast onder last)

    def fs():
        if not getattr(C, "game_fs", None):
            raise HTTPException(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)")
        return C.game_fs()

    def tex(name):
        fn = getattr(C, "textures_" + name, None)
        if not fn:
            raise HTTPException(503, "FH6 Textures-plugin niet geladen")
        return fn

    def load_json(p, default):
        try:
            return json.loads(p.read_text())
        except (OSError, ValueError):
            return default

    def save_json(p, data):
        tmp = p.with_suffix(".part")
        tmp.write_text(json.dumps(data, indent=1))
        tmp.replace(p)

    def installed():
        return load_json(installed_file, {})

    # ------------------------------------------------------------------ bibliotheek
    def lib_path(iid):
        if not LIB_RE.fullmatch(str(iid or "")):
            raise HTTPException(400, "ongeldige afbeelding")
        p = lib_dir / f"{iid}.png"
        if not p.is_file():
            raise HTTPException(404, "afbeelding niet (meer) in de bibliotheek")
        return p

    def open_image(data):
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = MAX_PIXELS
        try:
            img = Image.open(io.BytesIO(data))
            if img.width * img.height > MAX_PIXELS:
                raise HTTPException(400, "afbeelding is te groot (max 8192x8192)")
            img.load()
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(400, f"geen bruikbare afbeelding: {type(e).__name__}")
        return img.convert("RGBA")

    def add_to_library(img, meta):
        iid = uuid.uuid4().hex[:16]
        buf = io.BytesIO()
        img.save(buf, "PNG")
        (lib_dir / f"{iid}.png").write_bytes(buf.getvalue())
        meta = {k: (str(v)[:400] if isinstance(v, str) else v) for k, v in meta.items()}
        meta.update(id=iid, width=img.width, height=img.height, bytes=len(buf.getvalue()), added=time.time())
        save_json(lib_dir / f"{iid}.json", meta)
        return meta

    @app.get("/api/branding/library")
    def library():
        out = [load_json(p, {}) for p in lib_dir.glob("*.json")]
        out = [m for m in out if m.get("id") and (lib_dir / f"{m['id']}.png").is_file()]
        return sorted(out, key=lambda m: -m.get("added", 0))

    @app.post("/api/branding/library/upload")
    def library_upload(body: dict):
        """body.upload = pad van een bestand IN DE CONTAINER onder de datamap (/data), zoals /api/uploads het teruggeeft.
        Een pad op de host of de game-pc werkt niet: upload het bestand eerst (knop Uploaden op de pagina)."""
        raw = str(body.get("upload") or "").strip()
        base = Path(C.DATA).resolve()
        if not raw:
            raise HTTPException(400, f"upload ontbreekt: geef het pad van een geüpload bestand onder {base}")
        q = Path(raw).resolve()
        if base != q and base not in q.parents:
            raise HTTPException(400, f"pad moet in de container onder {base} liggen (bv. wat /api/uploads teruggeeft); "
                                     f"een pad op de host of de game-pc werkt niet. Gebruik de knop Uploaden.")
        if not q.is_file():
            raise HTTPException(404, f"bestand niet gevonden onder {base}: {q.name}")
        p = str(q)
        with open(p, "rb") as fh:
            data = fh.read(MAX_DOWNLOAD + 1)
        if len(data) > MAX_DOWNLOAD:
            raise HTTPException(400, "bestand groter dan 25 MB")
        img = open_image(data)
        return add_to_library(img, {"title": str(body.get("title") or os.path.basename(p))[:120], "provider": "upload",
                                    "license": "eigen bestand"})

    @app.post("/api/branding/library/delete")
    def library_delete(body: dict):
        p = lib_path(body.get("id"))
        p.unlink(missing_ok=True)
        p.with_suffix(".json").unlink(missing_ok=True)
        return {"deleted": body.get("id")}

    @app.get("/api/branding/library/img")
    def library_img(id: str, max: int = 0):
        from PIL import Image
        p = lib_path(id)
        if not max:
            return Response(p.read_bytes(), media_type="image/png", headers={"Cache-Control": "max-age=3600"})
        img = Image.open(p)
        img.thumbnail((min(int(max), 1024),) * 2, Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return Response(buf.getvalue(), media_type="image/png", headers={"Cache-Control": "max-age=3600"})

    def download(url):
        """Afbeelding van een publieke link ophalen (max 25 MB, redirects opnieuw gecontroleerd)."""
        import requests
        for _ in range(4):
            check_public_url(url)
            try:
                r = requests.get(url, headers={"User-Agent": UA, "Accept": "image/*"}, timeout=20, stream=True,
                                 allow_redirects=False)
            except Exception as e:
                raise HTTPException(502, f"downloaden mislukt: {type(e).__name__}")
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                from urllib.parse import urljoin
                url = urljoin(url, r.headers["location"])
                r.close()
                continue
            if r.status_code != 200:
                raise HTTPException(502, f"de site gaf {r.status_code}")
            ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
            if ctype and not ctype.startswith("image/") and ctype != "application/octet-stream":
                raise HTTPException(415, f"geen afbeelding ({ctype})")
            buf = bytearray()
            for chunk in r.iter_content(1 << 16):
                buf += chunk
                if len(buf) > MAX_DOWNLOAD:
                    r.close()
                    raise HTTPException(413, "afbeelding groter dan 25 MB")
            return bytes(buf)
        raise HTTPException(502, "te veel doorverwijzingen")

    @app.post("/api/branding/library/fetch")
    def library_fetch(body: dict):
        """Zoekresultaat of losse link downloaden naar de bibliotheek, met de licentie-info erbij."""
        url = str(body.get("url") or "").strip()
        img = open_image(download(url))
        meta = {k: body.get(k) for k in ("title", "provider", "license", "license_url", "creator", "page")
                if body.get(k)}
        meta.setdefault("provider", "link")
        meta.setdefault("license", "onbekend: alleen privégebruik")
        meta["url"] = url
        return add_to_library(img, meta)

    # ------------------------------------------------------------------ zoeken (officiële API's)
    def scrub(msg, keys):
        for k in keys:
            if k:
                msg = msg.replace(k, "***")
        return msg

    def search_openverse(q, page):
        import requests
        r = requests.get("https://api.openverse.org/v1/images/", params={"q": q, "page": page, "page_size": 20},
                         headers={"User-Agent": UA}, timeout=15)
        if r.status_code != 200:
            raise HTTPException(502, f"Openverse gaf {r.status_code}")
        out = []
        for x in r.json().get("results", []):
            lic = f"CC {str(x.get('license', '')).upper()} {x.get('license_version') or ''}".strip()
            if str(x.get("license", "")).lower() in ("cc0", "pdm"):
                lic = str(x.get("license")).upper()
            out.append({"title": x.get("title") or "", "url": x.get("url"), "thumb": x.get("thumbnail") or x.get("url"),
                        "width": x.get("width"), "height": x.get("height"), "license": lic,
                        "license_url": x.get("license_url"), "creator": x.get("creator") or "",
                        "page": x.get("foreign_landing_url"), "source": x.get("source") or x.get("provider")})
        return out

    def search_commons(q, page):
        import requests
        params = {"action": "query", "format": "json", "generator": "search", "gsrsearch": f"{q} filetype:bitmap",
                  "gsrnamespace": 6, "gsrlimit": 20, "gsroffset": (page - 1) * 20, "prop": "imageinfo",
                  "iiprop": "url|size|extmetadata", "iiurlwidth": 320,
                  "iiextmetadatafilter": "LicenseShortName|LicenseUrl|Artist|ObjectName"}
        r = requests.get("https://commons.wikimedia.org/w/api.php", params=params, headers={"User-Agent": UA},
                         timeout=15)
        if r.status_code != 200:
            raise HTTPException(502, f"Wikimedia Commons gaf {r.status_code}")
        pages = sorted((r.json().get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
        out = []
        for p in pages:
            ii = (p.get("imageinfo") or [{}])[0]
            em = ii.get("extmetadata") or {}
            val = lambda k: strip_html((em.get(k) or {}).get("value"))  # noqa: E731
            out.append({"title": val("ObjectName") or p.get("title", "").replace("File:", ""), "url": ii.get("url"),
                        "thumb": ii.get("thumburl") or ii.get("url"), "width": ii.get("width"),
                        "height": ii.get("height"), "license": val("LicenseShortName") or "zie bronpagina",
                        "license_url": val("LicenseUrl") or None, "creator": val("Artist"),
                        "page": ii.get("descriptionurl"), "source": "commons.wikimedia.org"})
        return out

    def search_google(q, page, keys):
        import requests
        key, cx = keys.get("google_key"), keys.get("google_cx")
        if not key or not cx:
            raise HTTPException(400, "vul eerst je Google-sleutel en zoekmachine-ID (cx) in")
        try:
            r = requests.get("https://www.googleapis.com/customsearch/v1",
                             params={"key": key, "cx": cx, "q": q, "searchType": "image", "num": 10,
                                     "start": (page - 1) * 10 + 1}, headers={"User-Agent": UA}, timeout=15)
        except Exception as e:
            raise HTTPException(502, f"Google niet bereikbaar: {type(e).__name__}")
        if r.status_code != 200:
            try:
                msg = r.json().get("error", {}).get("message", "")
            except ValueError:
                msg = ""
            raise HTTPException(502, scrub(f"Google gaf {r.status_code}: {msg[:160]}", [key, cx]))
        out = []
        for x in r.json().get("items", []):
            im = x.get("image") or {}
            out.append({"title": x.get("title") or "", "url": x.get("link"), "thumb": im.get("thumbnailLink"),
                        "width": im.get("width"), "height": im.get("height"), "license": "onbekend",
                        "license_url": None, "creator": "", "page": im.get("contextLink"),
                        "source": x.get("displayLink")})
        return out

    def search_brave(q, page, keys):
        import requests
        key = keys.get("brave_key")
        if not key:
            raise HTTPException(400, "vul eerst je Brave Search-sleutel in")
        try:
            r = requests.get("https://api.search.brave.com/res/v1/images/search",
                             params={"q": q, "count": min(20 * page, 200), "safesearch": "strict"},
                             headers={"X-Subscription-Token": key, "Accept": "application/json", "User-Agent": UA},
                             timeout=15)
        except Exception as e:
            raise HTTPException(502, f"Brave niet bereikbaar: {type(e).__name__}")
        if r.status_code != 200:
            raise HTTPException(502, scrub(f"Brave gaf {r.status_code}: {r.text[:160]}", [key]))
        out = []
        for x in r.json().get("results", [])[(page - 1) * 20:]:
            pr, th = x.get("properties") or {}, x.get("thumbnail") or {}
            out.append({"title": x.get("title") or "", "url": pr.get("url"), "thumb": th.get("src"),
                        "width": pr.get("width"), "height": pr.get("height"), "license": "onbekend",
                        "license_url": None, "creator": "", "page": x.get("url"), "source": x.get("source")})
        return out

    @app.get("/api/branding/search")
    def search(q: str, provider: str = "openverse", page: int = 1):
        q = (q or "").strip()[:200]
        if not q:
            raise HTTPException(400, "zoekterm ontbreekt")
        page = min(max(int(page or 1), 1), 10)
        keys = secrets.load()
        try:
            if provider == "openverse":
                res = search_openverse(q, page)
            elif provider == "commons":
                res = search_commons(q, page)
            elif provider == "google":
                res = search_google(q, page, keys)
            elif provider == "brave":
                res = search_brave(q, page, keys)
            else:
                raise HTTPException(400, "bron: openverse, commons, google of brave")
        except HTTPException as e:
            raise HTTPException(e.status_code, scrub(str(e.detail), list(keys.values())))
        except Exception as e:
            raise HTTPException(502, f"zoeken mislukt: {type(e).__name__}")
        return {"provider": provider, "q": q, "page": page, "results": [x for x in res if x.get("url")]}

    @app.get("/api/branding/keys")
    def keys_status():
        k = secrets.load()
        return {"google": bool(k.get("google_key") and k.get("google_cx")), "brave": bool(k.get("brave_key")),
                "env_key": bool(os.environ.get("MODLAB_SECRET_KEY"))}

    @app.post("/api/branding/keys")
    def keys_save(body: dict):
        """Alleen ingevulde velden worden opgeslagen; clear = [namen] wist ze. Geeft nooit sleutels terug."""
        k = secrets.load()
        for name in ("google_key", "google_cx", "brave_key"):
            v = str(body.get(name) or "").strip()
            if v:
                if len(v) > 300 or not re.fullmatch(r"[A-Za-z0-9_:.\-]+", v):
                    raise HTTPException(400, f"{name}: ongeldige tekens")
                k[name] = v
        for name in body.get("clear") or []:
            k.pop(str(name), None)
        secrets.save(k)
        return keys_status()

    # ------------------------------------------------------------------ voorbeeld van het passend maken
    @app.get("/api/branding/preview.png")
    def preview(image: str, w: int, h: int, mode: str = "cover", px: float = 0.5, py: float = 0.5, bg: str = "",
                max: int = 640):
        from PIL import Image
        if not (1 <= w <= 4096 and 1 <= h <= 4096):
            raise HTTPException(400, "grootte buiten bereik")
        img = fit(Image.open(lib_path(image)), w, h, mode, px, py, bg or None)
        return Response(T.png(img, min(int(max or 640), 2048)), media_type="image/png",
                        headers={"Cache-Control": "no-store"})

    # ------------------------------------------------------------------ losse bestanden in de game (splash, video)
    def save_original(f, target, data=None):
        p = orig_dir / target
        p.parent.mkdir(parents=True, exist_ok=True)
        with io_lock:
            p.write_bytes(data if data is not None else f.read_bytes(target))

    def write_loose(entries, label):
        """entries: [{"key", "target", "data" (bytes) of "copy_from" (game-pad)}]. Met back-up; een bestand dat er
        vóór ModLab al stond wordt op de server bewaard en bij terugzetten teruggeschreven."""
        f = fs()
        G.refuse_if_running(f)
        if not getattr(C, "backup_to_game", None):
            raise HTTPException(503, "Back-up alles is niet geladen: ModLab installeert niets zonder back-up")
        with io_lock:
            bid = C.backup_to_game([e["target"] for e in entries], label)["id"]
        log = [f"back-up (game-pc): {bid}"]
        inst = installed()
        try:
            for e in entries:
                prev = inst.get(e["target"])
                real = f.find(e["target"])
                orig = bool(prev and prev.get("original"))
                if real and not prev:
                    save_original(f, real)
                    orig = True
                    log.append(f"bestond al, bewaard om terug te zetten: {real}")
                target = real or e["target"]
                with io_lock:
                    if "data" in e:
                        with G.open_write(f, target) as out:
                            out.write(e["data"])
                        size, sha = f.size(target), hashlib.sha256(e["data"]).hexdigest()
                        if size != len(e["data"]):
                            raise HTTPException(502, f"controle mislukt: {target} heeft een andere grootte")
                    else:
                        size, sha = G.copy(f, e["copy_from"], f, target)
                inst[e["target"]] = {"key": e["key"], "kind": e["kind"], "target": target, "size": size, "sha256": sha,
                                     "original": orig, "installed": time.time(), "backup": bid,
                                     "from": e.get("copy_from") or e.get("from")}
                log.append(f"geschreven: {target} ({size / 1e6:.2f} MB)")
        except HTTPException as ex:
            save_json(installed_file, inst)
            raise HTTPException(ex.status_code, f"{ex.detail} (terugzetten: back-up {bid})")
        except Exception as ex:
            save_json(installed_file, inst)
            raise HTTPException(502, f"schrijven mislukt: {type(ex).__name__}: {ex} (terugzetten: back-up {bid})")
        save_json(installed_file, inst)
        return {"backup": bid, "log": log}

    def remove_loose(targets, label, dry_run=True):
        f = fs()
        inst = installed()
        plan = []
        for t in targets:
            x = inst.get(t)
            if not x:
                continue
            real = f.find(t)
            op = orig_dir / (x.get("target") or t)
            action = "restore" if x.get("original") and op.is_file() else ("remove" if real else "none")
            changed = bool(real) and f.size(real) != x.get("size")
            plan.append({"target": real or t, "key": x.get("key"), "action": action, "changed": changed, "rel": t})
        if dry_run:
            return {"dry_run": True, "files": plan, "game_running": G.game_running(f)}
        todo = [p for p in plan if p["action"] != "none"]
        log = []
        if todo:
            G.refuse_if_running(f)
            with io_lock:
                bid = C.backup_to_game([p["target"] for p in todo], label)["id"]
            log.append(f"back-up (game-pc): {bid}")
            for p in todo:
                with io_lock:
                    if p["action"] == "restore":
                        op = orig_dir / inst[p["rel"]]["target"]
                        with G.open_write(f, p["target"]) as out:
                            with open(op, "rb") as src:
                                while chunk := src.read(1 << 20):
                                    out.write(chunk)
                        op.unlink(missing_ok=True)
                        log.append(f"teruggezet (stond er vóór ModLab): {p['target']}")
                    else:
                        f.remove(p["target"])
                        log.append(f"verwijderd: {p['target']}")
        for p in plan:
            inst.pop(p["rel"], None)
        save_json(installed_file, inst)
        return {"dry_run": False, "files": plan, "log": log or ["niets te doen"]}

    # ------------------------------------------------------------------ splash
    def check_splash(key):
        if key not in SPLASH:
            raise HTTPException(400, "splash: splash of window")
        return SPLASH[key]

    @app.get("/api/branding/splash")
    def splash_list():
        f = fs()
        inst = installed()
        out = []
        for key, s in SPLASH.items():
            with io_lock:
                real = f.find(s["rel"])
                size = f.size(real) if real else None
            st = staged_dir / "splash" / f"{key}.{s['fmt'].lower()}"
            out.append({"key": key, "rel": s["rel"], "width": s["size"][0], "height": s["size"][1], "exists": bool(real),
                        "size": size, "nl": s["nl"], "en": s["en"], "staged": st.is_file(),
                        "installed": s["rel"] in inst})
        return {"items": out, "game_running": G.game_running(f), "source": f.desc}

    @app.get("/api/branding/splash/current.png")
    def splash_current(key: str, max: int = 640):
        s = check_splash(key)
        f = fs()
        with io_lock:
            real = f.find(s["rel"])
            if not real:
                raise HTTPException(404, f"{s['rel']} niet gevonden")
            data = f.read_bytes(real)
        return Response(T.png(open_image(data), min(int(max or 640), 2048)), media_type="image/png",
                        headers={"Cache-Control": "no-store"})

    @app.get("/api/branding/splash/staged.png")
    def splash_staged(key: str, max: int = 640):
        s = check_splash(key)
        p = staged_dir / "splash" / f"{key}.{s['fmt'].lower()}"
        if not p.is_file():
            raise HTTPException(404, "niets klaargezet")
        return Response(T.png(open_image(p.read_bytes()), min(int(max or 640), 2048)), media_type="image/png",
                        headers={"Cache-Control": "no-store"})

    @app.post("/api/branding/splash/stage")
    def splash_stage(body: dict):
        from PIL import Image
        s = check_splash(body.get("key"))
        img = fit(Image.open(lib_path(body.get("image"))), *s["size"], body.get("mode") or "cover",
                  body.get("px", 0.5), body.get("py", 0.5), body.get("bg") or None)
        if s["mode"] == "RGB":
            flat = Image.new("RGB", img.size, (0, 0, 0))
            flat.paste(img, mask=img.getchannel("A"))
            img = flat
        buf = io.BytesIO()
        img.save(buf, s["fmt"])
        p = staged_dir / "splash" / f"{body['key']}.{s['fmt'].lower()}"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(buf.getvalue())
        return {"staged": body["key"], "bytes": len(buf.getvalue()), "width": img.width, "height": img.height}

    @app.post("/api/branding/splash/unstage")
    def splash_unstage(body: dict):
        s = check_splash(body.get("key"))
        (staged_dir / "splash" / f"{body['key']}.{s['fmt'].lower()}").unlink(missing_ok=True)
        return {"unstaged": body["key"]}

    @app.post("/api/branding/splash/install")
    def splash_install(body: dict):
        keys = [k for k in (body.get("keys") or list(SPLASH)) if k in SPLASH]
        entries = []
        for k in keys:
            s = SPLASH[k]
            p = staged_dir / "splash" / f"{k}.{s['fmt'].lower()}"
            if p.is_file():
                entries.append({"key": k, "kind": "splash", "target": s["rel"], "data": p.read_bytes()})
        if not entries:
            raise HTTPException(400, "niets klaargezet")
        plan = {"files": [{"key": e["key"], "target": e["target"], "size": len(e["data"])} for e in entries]}
        if body.get("dry_run", True):
            return {"dry_run": True, **plan, "game_running": G.game_running(fs())}
        return {"dry_run": False, **plan, **write_loose(entries, f"branding: splash ({len(entries)})")}

    @app.post("/api/branding/splash/uninstall")
    def splash_uninstall(body: dict):
        keys = [k for k in (body.get("keys") or list(SPLASH)) if k in SPLASH]
        return remove_loose([SPLASH[k]["rel"] for k in keys], "branding: splash terugzetten", body.get("dry_run", True))

    # ------------------------------------------------------------------ UI-texturen (via FH6 Textures)
    def check_zip(src):
        src = (src or "").replace("\\", "/").strip("/")
        if not UI_ZIP_RE.fullmatch(src) or ".." in src.split("/"):
            raise HTTPException(400, "bron moet een .zip onder media/UI/Textures zijn")
        return src

    def check_member(m):
        m = (m or "").replace("\\", "/").strip("/")
        if not MEMBER_RE.fullmatch(m) or ".." in m.split("/"):
            raise HTTPException(400, "ongeldig texture-pad")
        return m

    ZIPS = {}

    @app.get("/api/branding/zips")
    def zips(fresh: bool = False):
        """Alle UI-zips (4 mappen lezen, geen zips openen), met de HiRes-tegenhanger erbij."""
        if ZIPS.get("list") and not fresh and time.time() - ZIPS["t"] < 600:
            return ZIPS["list"]
        f = fs()
        found = {}
        with io_lock:
            base = f.find(UI_TEX)
            if not base:
                raise HTTPException(404, f"{UI_TEX} niet gevonden")
            for sub in ("", "Data_Bound", "HiRes", "HiRes/Data_Bound"):
                real = f.find(G.join(UI_TEX, sub)) if sub else base
                if not real:
                    continue
                for e in f.listdir(real):
                    if not e.is_dir and e.name.lower().endswith(".zip"):
                        found[f"{UI_TEX}/{sub + '/' if sub else ''}{e.name}"] = e.size
        low = {k.lower(): k for k in found}
        out = []
        for src, size in sorted(found.items()):
            rest = src[len(UI_TEX) + 1:]
            if rest.lower().startswith("hires/"):
                continue
            hi = low.get(pair_src(src).lower())
            lab = ZIP_LABELS.get(rest)
            out.append({"src": src, "name": rest, "size": size, "hires": hi, "hires_size": found.get(hi),
                        "nl": lab[0] if lab else "", "en": lab[1] if lab else "", "featured": bool(lab)})
        out.sort(key=lambda x: (not x["featured"], x["name"].lower()))
        ZIPS.update(list=out, t=time.time())
        return out

    @app.get("/api/branding/zip")
    def zip_list(src: str):
        src = check_zip(src)
        names = tex("names")(src)
        meta = tex("staged_meta")(src)
        inst = set(tex("installed")().get(src, {}))
        inst |= set(getattr(C, "textures_installed_zips", dict)().get(src, {}).get("members", []))
        return {"src": src, "hires": next((z["hires"] for z in zips() if z["src"].lower() == src.lower()), None),
                "textures": [{"path": n, "bytes": s, "staged": n in meta, "installed": n in inst} for n, s in names]}

    @app.get("/api/branding/texinfo")
    def texinfo(src: str, path: str):
        src, member = check_zip(src), check_member(path)
        try:
            t = T.parse(tex("read")(src, member))
        except BundleError as e:
            raise HTTPException(422, str(e))
        return {k: t.get(k) for k in ("width", "height", "mips", "format", "editable", "reason", "platform")}

    def targets_for(src, member, pair=True):
        out = [src]
        if pair:
            hi = pair_src(src)
            z = {x["src"].lower(): x for x in zips()}
            if src.lower() in z and z[src.lower()]["hires"]:
                out.append(z[src.lower()]["hires"])
            elif hi.lower() in z:            # src is zelf de HiRes-versie
                out.append(z[hi.lower()]["src"])
        return out

    @app.post("/api/branding/texture/stage")
    def texture_stage(body: dict):
        """Bibliotheek-afbeelding passend maken op de originele grootte en klaarzetten (ook de HiRes-versie)."""
        from PIL import Image
        src, member = check_zip(body.get("src")), check_member(body.get("path"))
        lib = Image.open(lib_path(body.get("image")))
        done, skipped = [], []
        for s in targets_for(src, member, body.get("pair", True)):
            try:
                raw = tex("read")(s, member)
            except HTTPException as e:
                if s != src and e.status_code == 404:
                    skipped.append({"src": s, "why": "ontbreekt"})
                    continue
                raise
            try:
                t = T.parse(raw)
            except BundleError as e:
                raise HTTPException(422, f"{member}: {e}")
            if not t["editable"]:
                raise HTTPException(422, f"{member}: " + T.REASONS.get(t["reason"], (t["reason"],))[0])
            img = fit(lib, t["width"], t["height"], body.get("mode") or "cover", body.get("px", 0.5),
                      body.get("py", 0.5), body.get("bg") or None)
            p = fit_dir / f"{uuid.uuid4().hex[:12]}.png"
            img.save(p, "PNG")
            try:
                info = tex("stage")(s, member, "upload", 1, False, str(p))
            finally:
                p.unlink(missing_ok=True)
            done.append({"src": s, "width": info["width"], "height": info["height"], "format": info["format"]})
        return {"path": member, "staged": done, "skipped": skipped}

    @app.post("/api/branding/texture/unstage")
    def texture_unstage(body: dict):
        src, member = check_zip(body.get("src")), check_member(body.get("path"))
        for s in targets_for(src, member, body.get("pair", True)):
            if tex("staged_meta")(s).get(member):
                tex("unstage")({"src": s, "path": member})
        return {"unstaged": member}

    def per_src(fn, body):
        src = check_zip(body.get("src"))
        paths = [check_member(p) for p in (body.get("paths") or [])] or None
        res = []
        for s in targets_for(src, None, body.get("pair", True)):
            b = {"src": s, "dry_run": body.get("dry_run", True)}
            if paths:
                b["paths"] = paths
            if body.get("mode"):            # ronde 9: "zip" = hele zip naar mediapc + regel in zipmanifest.user.xml
                b["mode"] = body["mode"]
            try:
                res.append(fn(b))
            except HTTPException as e:
                if s != src and e.status_code == 400:      # niets klaargezet/geïnstalleerd in de HiRes-versie
                    continue
                raise
        return {"dry_run": body.get("dry_run", True), "results": res}

    @app.post("/api/branding/texture/install")
    def texture_install(body: dict):
        return per_src(tex("install"), body)

    @app.post("/api/branding/texture/uninstall")
    def texture_uninstall(body: dict):
        return per_src(tex("uninstall"), body)

    # ------------------------------------------------------------------ video's (Bink 2)
    def check_video(name):
        name = str(name or "")
        if name.lower().endswith(".bk2"):
            name = name[:-4]
        if not VIDEO_RE.fullmatch(name) or name.startswith("."):
            raise HTTPException(400, "ongeldige videonaam")
        return name

    def vtargets(name):
        return [f"{VIDEO_TARGET}/{name}.bk2", f"{VIDEO_TARGET}/hires/{name}.bk2"]

    VCACHE = {}

    @app.get("/api/branding/videos")
    def videos(fresh: bool = False):
        if not VCACHE.get("list") or fresh or time.time() - VCACHE["t"] > 600:
            f = fs()
            items = {}
            with io_lock:
                base = f.find(VIDEO_DIR)
                if not base:
                    raise HTTPException(404, f"{VIDEO_DIR} niet gevonden")
                for e in f.listdir(base):
                    if not e.is_dir and e.name.lower().endswith(".bk2"):
                        items.setdefault(e.name[:-4], {})["size"] = e.size
                hi = f.find(G.join(VIDEO_DIR, "hires"))
                for e in (f.listdir(hi) if hi else []):
                    if not e.is_dir and e.name.lower().endswith(".bk2"):
                        items.setdefault(e.name[:-4], {})["hires_size"] = e.size
            VCACHE.update(list=items, t=time.time())
        inst = installed()
        meta = load_json(staged_dir / "videos" / "_staged.json", {})
        out = []
        for name, v in sorted(VCACHE["list"].items(), key=lambda kv: kv[0].lower()):
            nl, en = video_label(name)
            out.append({"name": name, "size": v.get("size"), "hires_size": v.get("hires_size"), "nl": nl, "en": en,
                        "featured": bool(nl), "staged": meta.get(name),
                        "installed": any(t in inst for t in vtargets(name))})
        out.sort(key=lambda x: (not x["featured"], x["name"].lower()))
        return out

    def vmeta():
        return load_json(staged_dir / "videos" / "_staged.json", {})

    def save_vmeta(m):
        (staged_dir / "videos").mkdir(parents=True, exist_ok=True)
        save_json(staged_dir / "videos" / "_staged.json", m)

    @app.post("/api/branding/video/stage")
    def video_stage(body: dict):
        """upload = eigen .bk2 (Bink 2), of from_game = naam van een andere video uit de game. names = één of
        meer video's die deze vervanging krijgen (bv. alle laadschermen dezelfde)."""
        names = [check_video(n) for n in (body.get("names") or [body.get("name")]) if n]
        if not names:
            raise HTTPException(400, "kies welke video('s) je wilt vervangen")
        if body.get("upload"):
            p = C.safe_path(str(body["upload"]))
            with open(p, "rb") as fh:
                magic = fh.read(4)
            if magic[:3] == b"BIK":
                raise HTTPException(415, "dit is Bink 1 (.bik); FH6 gebruikt Bink 2 (.bk2)")
            if magic[:3] != b"KB2":
                raise HTTPException(415, "geen Bink 2-video (.bk2): maak er eerst een met RAD Video Tools")
            h = hashlib.sha256()
            with open(p, "rb") as fh:
                while chunk := fh.read(1 << 20):
                    h.update(chunk)
            store = staged_dir / "videos" / f"{h.hexdigest()[:16]}.bk2"
            store.parent.mkdir(parents=True, exist_ok=True)
            if not store.is_file():
                shutil.copyfile(p, store)
            entry = {"type": "upload", "file": store.name, "bytes": store.stat().st_size,
                     "title": str(body.get("title") or os.path.basename(p))[:120], "created": time.time()}
        elif body.get("from_game"):
            other = check_video(body["from_game"])
            known = {v["name"].lower(): v for v in videos()}
            if other.lower() not in known:
                raise HTTPException(404, f"{other}.bk2 staat niet in {VIDEO_DIR}")
            v = known[other.lower()]
            entry = {"type": "game", "from": v["name"], "bytes": v.get("hires_size") or v.get("size"),
                     "created": time.time()}
        else:
            raise HTTPException(400, "upload (.bk2) of from_game ontbreekt")
        with state_lock:
            m = vmeta()
            for n in names:
                m[n] = entry
            save_vmeta(m)
            used = {x.get("file") for x in m.values() if x.get("file")}
            for p in (staged_dir / "videos").glob("*.bk2"):
                if p.name not in used:
                    p.unlink(missing_ok=True)
        return {"staged": names, **entry}

    @app.post("/api/branding/video/unstage")
    def video_unstage(body: dict):
        names = [check_video(n) for n in (body.get("names") or [body.get("name")]) if n]
        with state_lock:
            m = vmeta()
            for n in names:
                m.pop(n, None)
            save_vmeta(m)
            used = {x.get("file") for x in m.values() if x.get("file")}
            for p in (staged_dir / "videos").glob("*.bk2"):
                if p.name not in used:
                    p.unlink(missing_ok=True)
        return {"unstaged": names}

    @app.post("/api/branding/video/install")
    def video_install(body: dict):
        m = vmeta()
        names = [check_video(n) for n in (body.get("names") or list(m))]
        f = fs()
        entries = []
        for n in names:
            e = m.get(n)
            if not e:
                continue
            for i, target in enumerate(vtargets(n)):
                if e["type"] == "upload":
                    p = staged_dir / "videos" / e["file"]
                    if not p.is_file():
                        raise HTTPException(404, f"klaargezette video voor {n} ontbreekt")
                    entries.append({"key": n, "kind": "video", "target": target, "data": p.read_bytes(),
                                    "from": e.get("title")})
                else:
                    sub = "hires/" if i else ""
                    src = f.find(f"{VIDEO_DIR}/{sub}{e['from']}.bk2") or f.find(f"{VIDEO_DIR}/{e['from']}.bk2")
                    if not src:
                        raise HTTPException(404, f"{e['from']}.bk2 niet gevonden")
                    entries.append({"key": n, "kind": "video", "target": target, "copy_from": src})
        if not entries:
            raise HTTPException(400, "geen klaargezette video's")
        plan = {"files": [{"key": e["key"], "target": e["target"],
                           "size": len(e["data"]) if "data" in e else None, "from": e.get("copy_from")}
                          for e in entries]}
        if body.get("dry_run", True):
            return {"dry_run": True, **plan, "game_running": G.game_running(f)}
        res = write_loose(entries, f"branding: video's ({len(names)})")
        if getattr(C, "owncopy_register", None):
            C.owncopy_register("video", sorted({e["key"] for e in entries}), body.get("origin") or "logo's & laadschermen")
        return {"dry_run": False, **plan, **res}

    @app.post("/api/branding/video/uninstall")
    def video_uninstall(body: dict):
        inst = installed()
        names = [check_video(n) for n in (body.get("names") or
                                          sorted({x["key"] for x in inst.values() if x.get("kind") == "video"}))]
        return remove_loose([t for n in names for t in vtargets(n)], "branding: video's terugzetten",
                            body.get("dry_run", True))

    # ------------------------------------------------------------------ V3: Mijn eigen kopieën (soort video)
    def oc_list():
        groups = {}
        for x in installed().values():
            if x.get("kind") == "video":
                groups.setdefault(x["key"], []).append(x)
        out = []
        for name, xs in sorted(groups.items(), key=lambda kv: kv[0].lower()):
            nl, _en = video_label(name)
            out.append({"id": name, "name": f"{name}.bk2" + (f" ({nl})" if nl else ""), "names": [name],
                        "files": [x["target"] for x in xs], "size": sum(x.get("size") or 0 for x in xs),
                        "when": max(x.get("installed") or 0 for x in xs), "actions": ["revert"],
                        "note": "terugzetten = de game speelt weer de originele video"})
        return out

    def oc_revert(name, dry_run=True, **_):
        res = video_uninstall({"names": [name], "dry_run": dry_run})
        if not dry_run:
            res["names"] = [name]
        return res

    if getattr(C, "owncopy_handler", None):
        C.owncopy_handler("video", list=oc_list, revert=oc_revert)

    # voor fh6_quickstart (Snelstart) en fh6_hud (HUD- en knop-iconen)
    C.branding_videos = videos
    C.branding_video_stage = video_stage
    C.branding_video_unstage = video_unstage
    C.branding_video_install = video_install
    C.branding_video_uninstall = video_uninstall
    C.branding_installed = installed
    C.branding_zips = zips
    C.branding_targets_for = targets_for
    C.branding_texture_install = texture_install
    C.branding_texture_uninstall = texture_uninstall

    # ------------------------------------------------------------------ overzicht
    @app.get("/api/branding/status")
    def status():
        f = fs()
        inst = installed()
        tinst = getattr(C, "textures_installed", lambda: {})()
        ui = [{"src": s, "count": len(v), "paths": sorted(v)[:50]} for s, v in tinst.items()
              if s.lower().startswith(UI_TEX.lower() + "/") and v]
        ui += [{"src": s, "count": len(z.get("members", [])), "paths": sorted(z.get("members", []))[:50], "mode": "zip"}
               for s, z in getattr(C, "textures_installed_zips", dict)().items()
               if s.lower().startswith(UI_TEX.lower() + "/")]
        return {"source": f.desc, "game_running": G.game_running(f), "loose": list(inst.values()), "ui_textures": ui,
                "keys": keys_status(), "library": len(list(lib_dir.glob("*.png")))}
