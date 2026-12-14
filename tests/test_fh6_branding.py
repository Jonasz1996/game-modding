"""Test voor FH6 Logo's & laadschermen zonder Docker, game of internet: python tests/test_fh6_branding.py

Nep-game-map met SplashScreen.png, AppWindowSplash.bmp, UI-zips (gewone versie + HiRes, één versleuteld) en .bk2-video's.
Controleert: passend maken (cover/contain/stretch), bibliotheek (upload, link met SSRF-weigering), zoeken via nep-API's
(Openverse, Commons, Google, Brave) zonder dat sleutels lekken, versleutelde sleutelopslag, splash klaarzetten/
installeren/terugzetten, UI-texture + HiRes-versie klaarzetten en in mediapc zetten, video's (upload .bk2 en video uit
de game), weigeren als de game draait, en back-up vóór elke schrijfactie."""
import io
import json
import socket
import struct
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

sys.path.insert(0, str(ROOT / "tests"))
from test_fh6_textures import check, pattern, swatchbin  # noqa: E402

from plugins import fh6_branding as B  # noqa: E402
from plugins import fh6_gamefiles as G  # noqa: E402
from plugins import fh6_textures as X  # noqa: E402
from plugins import fh6_textures_format as T  # noqa: E402
from plugins.fh6_cars import LocalFS  # noqa: E402


def png_bytes(img, fmt="PNG"):
    buf = io.BytesIO()
    img.save(buf, fmt)
    return buf.getvalue()


def make_game(tmp):
    game = tmp / "share" / "Games" / "FH6"
    tex = game / "media" / "UI" / "Textures"
    (tex / "Data_Bound").mkdir(parents=True)
    (tex / "HiRes" / "Data_Bound").mkdir(parents=True)
    (game / "media" / "UI" / "Videos" / "hires").mkdir(parents=True)
    (game / "mediapc").mkdir()
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    (game / "zipmanifest.user.xml").write_bytes(b"<?xml version=\"1.0\"?>\r\n<ZipFiles>\r\n</ZipFiles>\r\n")
    (game / "SplashScreen.png").write_bytes(png_bytes(Image.new("RGBA", (1920, 1080), (10, 20, 30, 255))))
    (game / "AppWindowSplash.bmp").write_bytes(png_bytes(Image.new("RGB", (620, 300), (1, 2, 3)), "BMP"))
    with zipfile.ZipFile(tex / "Data_Bound" / "LoadSaveRouteKeyArt.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("DefaultLarge.swatchbin", swatchbin(pattern(64, 16), enc=9))
        z.writestr("ExpansionOneLarge.swatchbin", swatchbin(pattern(64, 16), enc=9))
    with zipfile.ZipFile(tex / "HiRes" / "Data_Bound" / "LoadSaveRouteKeyArt.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("DefaultLarge.swatchbin", swatchbin(pattern(128, 32), enc=9))
        z.writestr("ExpansionOneLarge.swatchbin", swatchbin(pattern(128, 32), enc=9))
    with zipfile.ZipFile(tex / "Anthem.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("HUD/RadioLogos/Horizon_Pulse.swatchbin", swatchbin(pattern(32, 32), enc=13))
        z.writestr("HDR_Forza_Logo.swatchbin", swatchbin(pattern(64, 32), enc=9))
    # versleuteld (methode 22)
    p = tex / "Data_Bound" / "Secret.zip"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_STORED) as z:
        z.writestr("a.swatchbin", b"x" * 32)
    raw = bytearray(p.read_bytes())
    struct.pack_into("<H", raw, raw.rfind(b"PK\x01\x02") + 10, 22)
    struct.pack_into("<H", raw, 8, 22)
    p.write_bytes(bytes(raw))
    vid = game / "media" / "UI" / "Videos"
    for n in ("pgc3600_loading_1", "pgc3601_loading_2", "pgc3595_season_change_spring", "Blue_Stamp"):
        (vid / f"{n}.bk2").write_bytes(b"KB2j" + n.encode() + b"\0" * 64)
        (vid / "hires" / f"{n}.bk2").write_bytes(b"KB2j" + n.encode() + b"-hires" + b"\0" * 64)
    return game


class Resp:
    def __init__(self, status=200, data=None, content=b"", headers=None):
        self.status_code, self._data, self.content = status, data, content
        self.headers = headers or {"content-type": "application/json"}
        self.text = json.dumps(data) if data is not None else ""

    def json(self):
        return self._data

    def iter_content(self, n):
        for i in range(0, len(self.content), n):
            yield self.content[i:i + n]

    def close(self):
        pass


def main():
    # ---- passend maken
    src = pattern(200, 100)
    for mode in ("cover", "contain", "stretch"):
        out = B.fit(src, 64, 64, mode)
        check(out.size == (64, 64), f"fit {mode} -> precies 64x64")
    c = B.fit(Image.new("RGBA", (100, 50), (255, 0, 0, 255)), 50, 50, "contain")
    check(c.getpixel((25, 2))[3] == 0 and c.getpixel((25, 25))[3] == 255, "contain: transparante randen")
    c = B.fit(Image.new("RGBA", (100, 50), (255, 0, 0, 255)), 50, 50, "contain", bg="#00ff00")
    check(c.getpixel((25, 2)) == (0, 255, 0, 255), "contain: randkleur")
    left = B.fit(src, 50, 100, "cover", px=0.0)
    right = B.fit(src, 50, 100, "cover", px=1.0)
    check(left.getpixel((0, 50))[0] < right.getpixel((49, 50))[0], "cover: px kiest welk deel zichtbaar blijft")
    check(B.pair_src("media/UI/Textures/Data_Bound/X.zip") == "media/UI/Textures/HiRes/Data_Bound/X.zip"
          and B.pair_src("media/UI/Textures/HiRes/Anthem.zip") == "media/UI/Textures/Anthem.zip", "HiRes-paar")
    check(B.video_label("pgc3602_loading_3")[0] == "Laadscherm 3", "videolabel")

    # ---- plugin
    tmp = Path(tempfile.mkdtemp())
    game = make_game(tmp)
    data = tmp / "data"
    (data / "uploads").mkdir(parents=True)
    backups = []

    class C:
        DATA = data
        UPLOAD = data / "uploads"
        game_fs = staticmethod(lambda: LocalFS(game))

        @staticmethod
        def safe_path(p, must_be_dir=False, base=None):
            q = Path(p).resolve()
            q.relative_to(data.resolve())
            if not q.is_file():
                raise FileNotFoundError(p)
            return str(q)

        @staticmethod
        def backup_to_game(rels, label):
            g = LocalFS(game)
            saved = {r: g.read_bytes(g.find(r)) for r in rels if g.find(r)}
            backups.append({"label": label, "files": saved, "rels": list(rels)})
            return {"id": f"2026_{len(backups)}"}

    app = FastAPI()
    X.register(app, C)
    B.register(app, C)
    cl = TestClient(app)

    # bibliotheek: upload
    up = data / "uploads" / "a" / "mijnlogo.png"
    up.parent.mkdir()
    up.write_bytes(png_bytes(pattern(300, 150)))
    m = cl.post("/api/branding/library/upload", json={"upload": str(up), "title": "mijnlogo.png"}).json()
    check(len(m["id"]) == 16 and m["width"] == 300 and m["provider"] == "upload", "upload in bibliotheek")
    img_id = m["id"]
    lib = cl.get("/api/branding/library").json()
    check(len(lib) == 1 and lib[0]["id"] == img_id, "bibliotheek-lijst")
    r = cl.get("/api/branding/library/img", params={"id": img_id, "max": 64})
    check(r.status_code == 200 and Image.open(io.BytesIO(r.content)).width == 64, "miniatuur")
    check(cl.get("/api/branding/library/img", params={"id": "../../etc/passwd"}).status_code == 400, "id-pad geweigerd")
    bad = data / "uploads" / "a" / "kapot.png"
    bad.write_bytes(b"geen afbeelding")
    check(cl.post("/api/branding/library/upload", json={"upload": str(bad)}).status_code == 400, "kapot bestand geweigerd")

    # link: eigen netwerk geweigerd, publieke link via nep-requests
    for u in ("http://127.0.0.1/x.png", "http://192.168.10.101/x.png", "file:///etc/passwd", "http://user:pw@example.com/x"):
        check(cl.post("/api/branding/library/fetch", json={"url": u}).status_code == 400, f"geweigerd: {u}")
    import requests
    real_get, real_gai = requests.get, socket.getaddrinfo
    calls = []
    logo = png_bytes(pattern(80, 40))

    def fake_get(url, params=None, headers=None, timeout=None, stream=False, allow_redirects=True):
        calls.append({"url": url, "params": params or {}, "headers": headers or {}})
        if url == "https://img.example.org/redirect":
            return Resp(302, headers={"location": "http://10.0.0.5/x.png"})
        if url == "https://img.example.org/logo.png":
            return Resp(200, content=logo, headers={"content-type": "image/png"})
        if url == "https://img.example.org/page.html":
            return Resp(200, content=b"<html>", headers={"content-type": "text/html"})
        if url.startswith("https://api.openverse.org/"):
            return Resp(200, {"results": [{"title": "Neon", "url": "https://img.example.org/logo.png", "thumbnail": "https://t/1",
                                           "license": "by-sa", "license_version": "4.0", "license_url": "https://cc/by-sa",
                                           "creator": "Ann", "foreign_landing_url": "https://src/1", "width": 80, "height": 40}]})
        if url.startswith("https://commons.wikimedia.org/"):
            return Resp(200, {"query": {"pages": {"5": {"index": 1, "title": "File:Road.jpg", "imageinfo": [{
                "url": "https://img.example.org/logo.png", "thumburl": "https://t/2", "width": 80, "height": 40,
                "descriptionurl": "https://commons/Road", "extmetadata": {"LicenseShortName": {"value": "CC BY 4.0"},
                                                                         "Artist": {"value": "<a href='x'>Bob</a>"}}}]}}}})
        if url.startswith("https://www.googleapis.com/"):
            if params.get("key") != "GKEY123":
                return Resp(400, {"error": {"message": f"API key not valid: {params.get('key')}"}})
            return Resp(200, {"items": [{"title": "G", "link": "https://img.example.org/logo.png", "displayLink": "ex.org",
                                         "image": {"thumbnailLink": "https://t/3", "contextLink": "https://ex.org/p"}}]})
        if url.startswith("https://api.search.brave.com/"):
            return Resp(200, {"results": [{"title": "B", "url": "https://ex.org/p", "source": "ex.org",
                                           "thumbnail": {"src": "https://t/4"},
                                           "properties": {"url": "https://img.example.org/logo.png"}}]})
        raise AssertionError(f"onverwachte url {url}")

    requests.get = fake_get
    B.socket.getaddrinfo = lambda host, port, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]
    try:
        m2 = cl.post("/api/branding/library/fetch", json={"url": "https://img.example.org/logo.png", "title": "Neon",
                                                          "license": "CC BY-SA 4.0", "creator": "Ann"}).json()
        check(m2.get("width") == 80 and m2["license"] == "CC BY-SA 4.0" and m2["url"].endswith("logo.png"),
              "link gedownload met licentie-info")
        check(calls[-1]["headers"].get("User-Agent", "").startswith("ModLab/"), "eigen User-Agent")
        check(cl.post("/api/branding/library/fetch", json={"url": "https://img.example.org/page.html"}).status_code == 415,
              "html geweigerd")
        B.socket.getaddrinfo = lambda host, port, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                                                          ("10.0.0.5" if host == "10.0.0.5" else "93.184.216.34", port))]
        check(cl.post("/api/branding/library/fetch", json={"url": "https://img.example.org/redirect"}).status_code == 400,
              "redirect naar eigen netwerk geweigerd")

        o = cl.get("/api/branding/search", params={"q": "neon", "provider": "openverse"}).json()
        check(o["results"][0]["license"] == "CC BY-SA 4.0" and o["results"][0]["creator"] == "Ann", "Openverse + licentie")
        cm = cl.get("/api/branding/search", params={"q": "road", "provider": "commons"}).json()
        check(cm["results"][0]["creator"] == "Bob" and cm["results"][0]["license"] == "CC BY 4.0", "Commons + licentie, html weg")
        check(cl.get("/api/branding/search", params={"q": "x", "provider": "google"}).status_code == 400, "Google zonder sleutel")
        check(cl.get("/api/branding/keys").json() == {"google": False, "brave": False, "env_key": False}, "geen sleutels")
        k = cl.post("/api/branding/keys", json={"google_key": "WRONGKEY9", "google_cx": "CX1", "brave_key": "BRAVE77"}).json()
        check(k["google"] and k["brave"] and "WRONGKEY9" not in json.dumps(k), "sleutels opgeslagen, niet teruggegeven")
        enc = (data / "branding" / "keys.enc").read_bytes()
        check(b"WRONGKEY9" not in enc and b"BRAVE77" not in enc, "sleutels versleuteld op schijf")
        r = cl.get("/api/branding/search", params={"q": "x", "provider": "google"})
        check(r.status_code == 502 and "WRONGKEY9" not in r.text, "foutmelding van Google zonder de sleutel")
        cl.post("/api/branding/keys", json={"google_key": "GKEY123"})
        g = cl.get("/api/branding/search", params={"q": "x", "provider": "google"}).json()
        check(g["results"][0]["url"].endswith("logo.png") and g["results"][0]["license"] == "onbekend", "Google-resultaat")
        br = cl.get("/api/branding/search", params={"q": "x", "provider": "brave"}).json()
        check(br["results"][0]["url"].endswith("logo.png"), "Brave-resultaat")
        check(calls[-1]["headers"].get("X-Subscription-Token") == "BRAVE77", "Brave-sleutel in de header")
        check(cl.post("/api/branding/keys", json={"google_key": "bad key<>"}).status_code == 400, "rare tekens geweigerd")
        cl.post("/api/branding/keys", json={"clear": ["brave_key"]})
        check(cl.get("/api/branding/keys").json()["brave"] is False, "sleutel gewist")
    finally:
        requests.get, B.socket.getaddrinfo = real_get, real_gai

    # ---- splash
    s = cl.get("/api/branding/splash").json()
    check([x["key"] for x in s["items"]] == ["splash", "window"] and all(x["exists"] for x in s["items"]), "splash-lijst")
    check(cl.get("/api/branding/splash/current.png", params={"key": "splash"}).status_code == 200, "huidige splash")
    st = cl.post("/api/branding/splash/stage", json={"key": "splash", "image": img_id, "mode": "cover"}).json()
    check(st["width"] == 1920 and st["height"] == 1080, "splash klaargezet op 1920x1080")
    cl.post("/api/branding/splash/stage", json={"key": "window", "image": img_id, "mode": "contain", "bg": "#112233"})
    orig_splash = (game / "SplashScreen.png").read_bytes()
    p = cl.post("/api/branding/splash/install", json={"dry_run": True}).json()
    check(p["dry_run"] and len(p["files"]) == 2 and (game / "SplashScreen.png").read_bytes() == orig_splash, "plan schrijft niets")
    real_running = G.game_running
    G.game_running = lambda f: True
    try:
        r = cl.post("/api/branding/splash/install", json={"dry_run": False})
        check(r.status_code == 409 and (game / "SplashScreen.png").read_bytes() == orig_splash, "weigert als de game draait")
    finally:
        G.game_running = real_running
    r = cl.post("/api/branding/splash/install", json={"dry_run": False}).json()
    check(backups[-1]["files"].get("SplashScreen.png") == orig_splash, "back-up vóór splash")
    check(Image.open(game / "SplashScreen.png").size == (1920, 1080) and (game / "SplashScreen.png").read_bytes() != orig_splash,
          "splash vervangen")
    w = Image.open(game / "AppWindowSplash.bmp")
    check(w.format == "BMP" and w.size == (620, 300) and w.mode == "RGB", "venster-splash als BMP 620x300")
    check(any("bewaard" in x for x in r["log"]), "origineel bewaard")
    u = cl.post("/api/branding/splash/uninstall", json={"dry_run": True}).json()
    check(all(x["action"] == "restore" for x in u["files"]), "terugzet-plan")
    cl.post("/api/branding/splash/uninstall", json={"dry_run": False})
    check((game / "SplashScreen.png").read_bytes() == orig_splash, "origineel splash teruggezet")

    # ---- UI-texturen
    zs = cl.get("/api/branding/zips").json()
    names = [z["name"] for z in zs]
    check(names[0] in ("Anthem.zip", "Data_Bound/LoadSaveRouteKeyArt.zip") and "HiRes/Anthem.zip" not in names, "zips, uitgelicht eerst")
    ks = next(z for z in zs if z["name"] == "Data_Bound/LoadSaveRouteKeyArt.zip")
    check(ks["hires"] == "media/UI/Textures/HiRes/Data_Bound/LoadSaveRouteKeyArt.zip", "HiRes-tegenhanger gevonden")
    ksrc = ks["src"]
    zl = cl.get("/api/branding/zip", params={"src": ksrc}).json()
    check([t["path"] for t in zl["textures"]] == ["DefaultLarge.swatchbin", "ExpansionOneLarge.swatchbin"], "inhoud zip")
    check(cl.get("/api/branding/zip", params={"src": "media/UI/Textures/Data_Bound/Secret.zip"}).status_code == 415,
          "versleutelde zip (methode 22) geweigerd")
    check(cl.get("/api/branding/zip", params={"src": "media/Cars/x.zip"}).status_code == 400, "alleen UI-zips")
    ti = cl.get("/api/branding/texinfo", params={"src": ksrc, "path": "DefaultLarge.swatchbin"}).json()
    check(ti["width"] == 64 and ti["height"] == 16 and ti["editable"], "texture-info")
    pv = cl.get("/api/branding/preview.png", params={"image": img_id, "w": 64, "h": 16, "mode": "cover"})
    check(pv.status_code == 200 and Image.open(io.BytesIO(pv.content)).size == (64, 16), "voorbeeld")
    st = cl.post("/api/branding/texture/stage", json={"src": ksrc, "path": "DefaultLarge.swatchbin", "image": img_id}).json()
    check([(x["width"], x["height"]) for x in st["staged"]] == [(64, 16), (128, 32)], "klaargezet + HiRes op eigen grootte")
    check(not list((data / "uploads" / "branding-fit").iterdir()), "tijdelijke bestanden opgeruimd")
    pl = cl.post("/api/branding/texture/install", json={"src": ksrc, "dry_run": True}).json()
    targets = sorted(f["target"] for x in pl["results"] for f in x["files"])
    check(targets == ["mediapc/UI/Textures/Data_Bound/LoadSaveRouteKeyArt/DefaultLarge.swatchbin",
                      "mediapc/UI/Textures/HiRes/Data_Bound/LoadSaveRouteKeyArt/DefaultLarge.swatchbin"], "doelpaden in mediapc")
    cl.post("/api/branding/texture/install", json={"src": ksrc, "dry_run": False})
    hi = game / "mediapc/UI/Textures/HiRes/Data_Bound/LoadSaveRouteKeyArt/DefaultLarge.swatchbin"
    t = T.parse(hi.read_bytes())
    check(hi.is_file() and (t["width"], t["height"]) == (128, 32), "HiRes-versie in de game")
    img = T.decode(hi.read_bytes())
    exp = B.fit(pattern(300, 150), 128, 32, "cover")
    check(abs(img.getpixel((64, 16))[0] - exp.getpixel((64, 16))[0]) < 40, "inhoud = jouw afbeelding")
    an = "media/UI/Textures/Anthem.zip"
    st = cl.post("/api/branding/texture/stage", json={"src": an, "path": "HUD/RadioLogos/Horizon_Pulse.swatchbin",
                                                      "image": img_id, "mode": "contain"}).json()
    check(len(st["staged"]) == 1 and st["staged"][0]["format"] == "RGBA8", "RGBA8-logo zonder HiRes-versie")
    st = cl.get("/api/branding/status").json()
    check(any(x["src"] == ksrc for x in st["ui_textures"]), "overzicht toont UI-texturen")
    cl.post("/api/branding/texture/uninstall", json={"src": ksrc, "dry_run": False})
    check(not hi.exists(), "UI-texturen weer uit de game")
    # ronde 9 (2.1): zelfde als zip (met manifest), ook voor de HiRes-zip
    pz = cl.post("/api/branding/texture/install", json={"src": ksrc, "mode": "zip", "dry_run": True}).json()
    check(sorted(x["target"] for x in pz["results"]) == [
        "mediapc/UI/Textures/Data_Bound/LoadSaveRouteKeyArt.zip",
        "mediapc/UI/Textures/HiRes/Data_Bound/LoadSaveRouteKeyArt.zip"] and all(x["mode"] == "zip" for x in pz["results"]),
        f"zip-plan branding {[x.get('target') for x in pz['results']]}")
    cl.post("/api/branding/texture/install", json={"src": ksrc, "mode": "zip", "dry_run": False})
    hz = game / "mediapc/UI/Textures/HiRes/Data_Bound/LoadSaveRouteKeyArt.zip"
    with zipfile.ZipFile(hz) as z:
        t = T.parse(z.read("DefaultLarge.swatchbin"))
    mt = (game / "zipmanifest.user.xml").read_text()
    check((t["width"], t["height"]) == (128, 32) and mt.count("loadsaveroutekeyart.zip") == 2, "branding als zip + 2 manifest-regels")
    zl = cl.get("/api/branding/zip", params={"src": ksrc}).json()
    check(any(x["installed"] for x in zl["textures"]), "lijst toont zip-installatie")
    check(any(x.get("mode") == "zip" for x in cl.get("/api/branding/status").json()["ui_textures"]), "overzicht: als zip")
    cl.post("/api/branding/texture/uninstall", json={"src": ksrc, "dry_run": False})
    check(not hz.exists() and "loadsaveroutekeyart" not in (game / "zipmanifest.user.xml").read_text(), "zip + regels weer weg")

    # ---- video's
    vs = cl.get("/api/branding/videos").json()
    names = [v["name"] for v in vs]
    check(names[:3] == ["pgc3600_loading_1", "pgc3601_loading_2", "pgc3595_season_change_spring"] or
          set(names[:3]) == {"pgc3600_loading_1", "pgc3601_loading_2", "pgc3595_season_change_spring"}, "laadschermen eerst")
    bik = data / "uploads" / "a" / "oud.bik"
    bik.write_bytes(b"BIKi" + b"\0" * 32)
    check(cl.post("/api/branding/video/stage", json={"names": ["pgc3600_loading_1"], "upload": str(bik)}).status_code == 415,
          "Bink 1 geweigerd")
    mp4 = data / "uploads" / "a" / "film.mp4"
    mp4.write_bytes(b"\0\0\0\x18ftypmp42" + b"\0" * 32)
    check(cl.post("/api/branding/video/stage", json={"names": ["pgc3600_loading_1"], "upload": str(mp4)}).status_code == 415,
          "mp4 geweigerd")
    mine = data / "uploads" / "a" / "mijn.bk2"
    mine.write_bytes(b"KB2j" + b"mijnvideo" * 100)
    r = cl.post("/api/branding/video/stage", json={"names": ["pgc3600_loading_1", "pgc3601_loading_2"],
                                                   "upload": str(mine), "title": "mijn.bk2"}).json()
    check(r["type"] == "upload" and r["staged"] == ["pgc3600_loading_1", "pgc3601_loading_2"], "eigen .bk2 voor 2 laadschermen")
    check(len(list((data / "branding" / "staged" / "videos").glob("*.bk2"))) == 1, "één kopie op de server")
    cl.post("/api/branding/video/stage", json={"names": ["Blue_Stamp"], "from_game": "pgc3595_season_change_spring"})
    vd = game / "mediapc" / "UI" / "Videos"
    vd.mkdir(parents=True)
    (vd / "pgc3601_loading_2.bk2").write_bytes(b"KB2jcommunity")
    pl = cl.post("/api/branding/video/install", json={"dry_run": True}).json()
    check(len(pl["files"]) == 6 and not (vd / "pgc3600_loading_1.bk2").exists(), "video-plan: 3 video's x 2 versies")
    cl.post("/api/branding/video/install", json={"dry_run": False})
    check((vd / "pgc3600_loading_1.bk2").read_bytes() == mine.read_bytes()
          and (vd / "hires" / "pgc3600_loading_1.bk2").read_bytes() == mine.read_bytes(), "eigen video normaal + hires")
    check((vd / "hires" / "Blue_Stamp.bk2").read_bytes().endswith(b"\0") and
          b"season_change_spring-hires" in (vd / "hires" / "Blue_Stamp.bk2").read_bytes(), "game-video gekopieerd (hires uit hires)")
    check("mediapc/UI/Videos/pgc3601_loading_2.bk2" in backups[-1]["files"], "back-up vóór video's")
    vs = cl.get("/api/branding/videos").json()
    check(next(v for v in vs if v["name"] == "pgc3600_loading_1")["installed"], "status: in de game")
    u = cl.post("/api/branding/video/uninstall", json={"names": ["pgc3601_loading_2"], "dry_run": True}).json()
    check(sorted(x["action"] for x in u["files"]) == ["remove", "restore"], "community-video terugzetten, hires verwijderen")
    cl.post("/api/branding/video/uninstall", json={"dry_run": False})
    check((vd / "pgc3601_loading_2.bk2").read_bytes() == b"KB2jcommunity" and not (vd / "pgc3600_loading_1.bk2").exists()
          and not (vd / "hires" / "Blue_Stamp.bk2").exists(), "video's teruggezet/verwijderd")
    check(cl.post("/api/branding/video/stage", json={"names": ["../x"], "from_game": "Blue_Stamp"}).status_code == 400,
          "videonaam met pad geweigerd")
    check(cl.get("/api/branding/status").json()["loose"] == [], "niets meer van ModLab in de game")
    print("\nalle FH6 Logo's & laadschermen-tests geslaagd")


if __name__ == "__main__":
    main()
