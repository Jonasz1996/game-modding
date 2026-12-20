"""Test voor FH6 Kaart zonder Docker of game: python tests/test_fh6_map.py

Nep-game-map met een kleine Map_Brio-quadtree (85 tegels, verkleind tot 64x64 BC1) en een MiniMapVehicleSheet
(verkleind, BC7). Controleert: tegelnamen/quadtree, stijl (zelfde LUT op elke tegel), eigen kaartbeeld snijden,
voorbeeld-endpoints, klaarzetten via FH6 Textures, installeren als losse bestanden in mediapc met back-up (media/ en
zipmanifest blijven onaangeroerd), weigeren als de game draait, spelersicoon vervangen en alles terugzetten."""
import io
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from plugins import fh6_map as M  # noqa: E402
from plugins import fh6_textures as X  # noqa: E402
from plugins import fh6_textures_format as T  # noqa: E402
from plugins.fh6_cars import LocalFS  # noqa: E402
from test_fh6_textures import swatchbin  # noqa: E402

S = 64          # tegelgrootte in de test
CELL = 16       # sheet-vak in de test (echt 128)


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("ok ", msg)


def _one_mip(img):
    # zelfde opbouw als swatchbin(), maar met 1 mip
    import struct
    import uuid
    w, h = img.size
    lv = T._encode_level(img.convert("RGBA"), 0)
    m = bytearray(T.MIP_TABLE)
    struct.pack_into("<II", m, 0, 0x38, 0x50)
    m[8:24] = uuid.uuid4().bytes
    struct.pack_into("<iiIHBBIII", m, 0x18, w, h, 1, 1, 1, 4, 0, 0, 0)
    struct.pack_into("<I", m, 0x34, 1)
    struct.pack_into("<ii", m, 0x38, 0x40, 0x44)
    struct.pack_into("<i", m, 0x40, 0)
    struct.pack_into("<ii", m, 0x44, 0x4C, -1)
    m += struct.pack("<IIi", len(lv), 0, -1)
    off = T.META_START + len(m)
    head = b"burG" + bytes([1, 1, 0, 0]) + struct.pack("<III", off, off + len(lv), 1)
    head += b"TXCB"[::-1] + bytes([0, 0]) + struct.pack("<HIIII", 1, 0x2C, off, len(lv), len(lv))
    head += b"TXCH"[::-1] + struct.pack("<HH", len(m) << 4, 8)
    return head + bytes(m) + lv


def world(size):
    """Nep-wereld: groen land met een blauwe zee rechts, zodat tegels verschillend zijn."""
    a = np.zeros((size, size, 4), np.uint8)
    yy, xx = np.mgrid[0:size, 0:size]
    a[..., 0] = 60 + (yy * 80 // size)
    a[..., 1] = 140
    a[..., 2] = 50
    sea = xx > size * 0.7
    a[sea] = (30, 80, 160, 255)
    a[..., 3] = 255
    return Image.fromarray(a, "RGBA")


MF0 = ('<?xml version="1.0" encoding="utf-8"?>\r\n<ZipFiles version="1">\r\n'
       '  <Zip version="1" path="game:\\mediapc\\audio\\enginesynth\\iets.zip" priority="80" dirstart="1" dirsize="2" direntries="3" />\r\n'
       '</ZipFiles>\r\n').encode()


def make_game(tmp):
    game = tmp / "share" / "Games" / "FH6"
    d = game / "media" / "UI" / "Textures" / "Data_Bound"
    d.mkdir(parents=True)
    (game / "mediapc").mkdir()
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    (game / "zipmanifest.user.xml").write_bytes(MF0)
    full = world(S * 8)
    for season in ("Summer", "Winter"):
        with zipfile.ZipFile(d / f"Map_Brio_{season}.zip", "w", zipfile.ZIP_DEFLATED) as z:
            for lv, r, c, name in M.tiles():
                n = 2 ** lv
                s = S * 8 // n
                z.writestr(name, _one_mip(full.crop((c * s, r * s, (c + 1) * s, (r + 1) * s)).resize((S, S))))
    sheet = Image.new("RGBA", (CELL * 4, CELL * 5), (0, 0, 0, 0))
    for i in range(20):
        sheet.paste((255, 255, 255, 255), ((i % 4) * CELL + 4, (i // 4) * CELL + 4, (i % 4) * CELL + 12, (i // 4) * CELL + 12))
    with zipfile.ZipFile(d / "Horizon_Map.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("icons/MapIcons/MiniMapVehicleSheet.swatchbin", swatchbin(sheet, enc=9, srgb=False))
        z.writestr("filters/default/all.swatchbin", swatchbin(Image.new("RGBA", (8, 8)), enc=9))
    return game


def main():
    # ---- losse functies
    names = [n for *_, n in M.tiles()]
    check(len(names) == 85 and names[0] == "0-0-0.swatchbin" and names[-1] == "3-7-7.swatchbin" and "2-1-3.swatchbin" in names,
          "quadtree: 85 tegels L-rij-kolom")
    o = M.style_opts({"preset": "satelliet"})
    check(o["saturation"] < 1 and o["contrast"] > 1, "preset satelliet: minder verzadigd, meer contrast")
    check(M.style_opts({"preset": "satelliet", "saturation": 9})["saturation"] == 2, "schuif begrensd")
    try:
        M.style_opts({"preset": "bestaatniet"})
        check(False, "onbekende preset geweigerd")
    except Exception as e:
        check(getattr(e, "status_code", 0) == 400, "onbekende preset geweigerd")
    g = world(64)
    st = M.apply_style(g, o)
    check(st.size == g.size and st.mode == "RGBA", "stijl behoudt grootte en alfa")
    s0 = np.asarray(g.convert("HSV"))[..., 1].mean()
    s1 = np.asarray(st.convert("HSV"))[..., 1].mean()
    check(s1 < s0, "satelliet-stijl verlaagt de verzadiging")
    ref = Image.new("RGB", (32, 32), (200, 180, 120))
    lut = M.match_lut(g, ref)
    a = M.apply_style(g, {**M.PRESETS["origineel"], "ref_strength": 1.0}, lut)
    check(abs(np.asarray(a)[..., 0].mean() - 200) < 25, "referentiebeeld: kleuren schuiven naar de referentie")
    tl = M.apply_style(g.crop((0, 0, 32, 32)), {**M.PRESETS["origineel"], "ref_strength": 1.0}, lut)
    check(np.array_equal(np.asarray(tl), np.asarray(a)[:32, :32]), "zelfde LUT per tegel: tegels sluiten aan")
    cut = M.cut_tiles(world(512))
    check(len(cut) == 85 and cut["3-0-7.swatchbin"].size == (1024, 1024), "eigen kaartbeeld in 85 tegels gesneden")
    check(np.asarray(cut["3-0-7.swatchbin"])[..., 2].mean() > 120, "tegel 3-0-7 (rechtsboven) is zee")
    car = M.demo_car()
    check(car.size == (128, 128) and car.getchannel("A").getbbox() is not None, "getekende auto")
    bg = Image.new("RGBA", (40, 40), (255, 255, 255, 255))
    bg.paste((200, 0, 0, 255), (10, 10, 30, 30))
    k = M.key_background(bg)
    check(k.getpixel((0, 0))[3] == 0 and k.getpixel((20, 20))[3] == 255, "achtergrond transparant, auto blijft")
    f = M.fit_icon(k, 32, 1.0, 90)
    check(f.size == (32, 32) and f.getchannel("A").getbbox() == (0, 0, 32, 32), "icoon bijgesneden en passend")

    # ---- plugin
    tmp = Path(tempfile.mkdtemp())
    game = make_game(tmp)
    data = tmp / "data"
    (data / "uploads").mkdir(parents=True)
    backups = []
    registered = []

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
            if any(not str(r).startswith("mediapc/") and r != "zipmanifest.user.xml" for r in rels):  # zoals Back-up alles
                raise AssertionError(f"gerichte back-up alleen voor mediapc: {rels}")
            backups.append({"label": label, "rels": list(rels)})
            return {"id": f"2026_{len(backups)}", "where": "game-pc"}

        @staticmethod
        def owncopy_register(kind, names, origin, car=None, **extra):
            registered.append((kind, list(names), origin))

    app = FastAPI()
    X.register(app, C)
    M.register(app, C)
    cl = TestClient(app)
    M.TILE, M.FULL, M.CELL = S, S * 8, CELL          # verkleinde game in de test

    info = cl.get("/api/map/info").json()
    found = {s["season"]: s["found"] for s in info["seasons"]}
    check(found == {"Spring": False, "Summer": True, "Autumn": False, "Winter": True} and info["tiles"] == 85,
          "info: seizoenen gevonden, 85 tegels")
    r = cl.get("/api/map/tile.png", params={"season": "Summer", "tile": "0-0-0"})
    check(r.status_code == 200 and Image.open(io.BytesIO(r.content)).size == (S, S), "voorbeeld origineel")
    r = cl.get("/api/map/tile.png", params={"season": "Summer", "tile": "3-2-5", "style": '{"preset":"nacht"}'})
    check(r.status_code == 200 and np.asarray(Image.open(io.BytesIO(r.content)).convert("L")).mean() < 90,
          "voorbeeld met stijl (nacht = donker)")
    check(cl.get("/api/map/tile.png", params={"tile": "../x"}).status_code == 400, "tegelnaam gecontroleerd")
    check(cl.get("/api/map/tile.png", params={"season": "Monsoon"}).status_code == 400, "seizoen gecontroleerd")
    check(cl.get("/api/map/sheet.png").status_code == 200, "sheet-voorbeeld")
    check(cl.post("/api/map/install", json={"what": "map"}).status_code == 400, "installeren zonder klaarzetten geweigerd")

    # kaart klaarzetten
    r = cl.post("/api/map/stage", json={"preset": "satelliet", "seasons": ["Summer"]}).json()
    check(r["started"] and r["tiles"] == 85, "klaarzetten gestart")
    for _ in range(300):
        j = cl.get("/api/map/job").json()
        if not j.get("running"):
            break
        time.sleep(0.1)
    check(j["state"] == "klaar" and j["done"] == 85, f"85 tegels klaargezet ({j.get('error')})")
    check(not (game / "mediapc" / "UI").exists(), "klaarzetten schrijft niets naar de game")
    plan = cl.post("/api/map/install", json={"what": "map", "seasons": ["Summer"], "mode": "loose"}).json()
    check(plan["dry_run"] and plan["files"] == 85, "proefrun: 85 bestanden")
    tgt = plan["results"][0]["files"][0]["target"]
    check(tgt.startswith("mediapc/UI/Textures/Data_Bound/Map_Brio_Summer/"), "doel: losse bestanden onder mediapc")

    # weigeren als de game draait
    import plugins.fh6_gamefiles as G
    real = G.game_running
    G.game_running = lambda fs: True
    check(cl.post("/api/map/install", json={"what": "map", "seasons": ["Summer"], "dry_run": False}).status_code == 409,
          "geweigerd als de game draait")
    G.game_running = real

    orig_zip = (game / "media/UI/Textures/Data_Bound/Map_Brio_Summer.zip").read_bytes()
    r = cl.post("/api/map/install", json={"what": "map", "seasons": ["Summer"], "dry_run": False, "mode": "loose"}).json()
    out = game / "mediapc/UI/Textures/Data_Bound/Map_Brio_Summer"
    check(len(list(out.glob("*.swatchbin"))) == 85 and r["backups"], "85 tegels in mediapc, met back-up")
    ob = data / "map" / "originals" / r["orig_backup"] / "media/UI/Textures/Data_Bound/Map_Brio_Summer.zip"
    check(ob.is_file() and ob.read_bytes() == orig_zip, "eerst back-up van de originele kaart-zip (op de server)")
    st = cl.get("/api/map/info").json()["parts"]
    check(st["map"] == {"staged": ["Summer"], "installed": ["Summer"], "installed_as": {"Summer": "loose"}, "leftovers": []}, "status: kaart klaargezet en geïnstalleerd")
    t = T.parse((out / "2-1-3.swatchbin").read_bytes())
    check((t["width"], t["height"], t["format"], t["mips"]) == (S, S, "BC1", 1), "tegel: zelfde formaat (BC1, 1 mip)")
    check((game / "media/UI/Textures/Data_Bound/Map_Brio_Summer.zip").read_bytes() == orig_zip, "media/ onaangeroerd")
    check((game / "zipmanifest.user.xml").read_bytes() == MF0, "zipmanifest onaangeroerd")
    check(any(k == "texture" and "Map_Brio_Summer" in n[0] for k, n, _ in registered), "gemeld in Mijn eigen kopieën")
    check(not (game / "mediapc/UI/Textures/Data_Bound/Map_Brio_Winter").exists(), "alleen het gekozen seizoen")

    # spelersicoon
    r = cl.post("/api/map/marker/stage", json={"color": "#00ff00", "cell": 0}).json()
    check(r["staged"] == M.SHEET_MEMBER, "spelersicoon klaargezet")
    check(cl.post("/api/map/marker/stage", json={"color": "groen"}).status_code == 400, "kleur gecontroleerd")
    check(cl.post("/api/map/marker/stage", json={"lib": "../../x"}).status_code == 400, "bibliotheek-id gecontroleerd")
    sh = np.asarray(Image.open(io.BytesIO(cl.get("/api/map/sheet.png", params={"staged": True}).content)).convert("RGBA"))
    check(sh[:CELL, :CELL, 1].max() > 200 and sh[:CELL, :CELL, 0][sh[:CELL, :CELL, 3] > 200].mean() < 120,
          "vak 0 is nu een groene auto")
    check(np.array_equal(sh[CELL:2 * CELL, CELL:2 * CELL, 3] > 0, np.asarray(
        Image.open(io.BytesIO(cl.get("/api/map/sheet.png").content)).convert("RGBA"))[CELL:2 * CELL, CELL:2 * CELL, 3] > 0),
        "andere vakken onveranderd")
    up = data / "uploads" / "auto.png"
    bg = Image.new("RGBA", (60, 100), (255, 255, 255, 255))
    bg.paste((0, 0, 255, 255), (15, 10, 45, 90))
    bg.save(up)
    r = cl.post("/api/map/marker/stage", json={"upload": str(up), "key_bg": True, "cell": 0})
    check(r.status_code == 200, "eigen afbeelding als icoon (achtergrond weg)")
    r = cl.post("/api/map/install", json={"what": "marker", "dry_run": False}).json()
    sheet = game / "mediapc/UI/Textures/Data_Bound/Horizon_Map/icons/MapIcons/MiniMapVehicleSheet.swatchbin"
    check(sheet.is_file() and r["files"] == 1, "icoon-sheet in mediapc (alleen dat ene bestand)")
    check(not (game / "mediapc/UI/Textures/Data_Bound/Horizon_Map/filters").exists(), "rest van Horizon_Map niet aangeraakt")

    # terugzetten
    p = cl.post("/api/map/uninstall", json={"what": "marker"}).json()
    check(p["dry_run"] and p["results"][0]["files"][0]["action"] == "remove", "proefrun terugzetten icoon")
    cl.post("/api/map/uninstall", json={"what": "marker", "dry_run": False})
    check(not sheet.exists(), "icoon teruggezet naar origineel")
    cl.post("/api/map/uninstall", json={"what": "map", "seasons": ["Summer"], "dry_run": False})
    check(not list(out.glob("*.swatchbin")), "kaart teruggezet naar origineel")
    st = cl.get("/api/map/info").json()["parts"]
    check(st["map"]["installed"] == [] and st["map"]["staged"] == ["Summer"], "na terugzetten blijft de kopie klaargezet")
    n = len(backups)
    r = cl.post("/api/map/install", json={"what": "map", "seasons": ["Summer"], "dry_run": False, "mode": "loose"}).json()
    check(len(list(out.glob("*.swatchbin"))) == 85 and not r["orig_backup"], "met één klik weer aan, zonder opnieuw te bouwen")
    check(len(list((data / "map" / "originals").iterdir())) == 1, "originelen maar één keer geback-upt")

    # --- kaart als volledige zip (fix zwarte kaart 13-12-2026): losse tegels gaan weg, zip + manifestregel erbij
    zt = game / "mediapc/UI/Textures/Data_Bound/Map_Brio_Summer.zip"
    p = cl.post("/api/map/install", json={"what": "map", "seasons": ["Summer"]}).json()
    check(p["dry_run"] and p["mode"] == "zip" and p["files"][0]["target"] == "mediapc/UI/Textures/Data_Bound/Map_Brio_Summer.zip"
          and p["files"][0]["loose"] == 85 and not zt.exists(), "proefrun zip: doel en losse tegels gemeld, niets geschreven")
    G.game_running = lambda fs: True
    check(cl.post("/api/map/install", json={"what": "map", "seasons": ["Summer"], "dry_run": False}).status_code == 409,
          "zip: geweigerd als de game draait")
    G.game_running = real
    nb = len(backups)
    r = cl.post("/api/map/install", json={"what": "map", "seasons": ["Summer"], "dry_run": False}).json()
    check(zt.is_file() and r["backup"] and "zipmanifest.user.xml" in backups[nb]["rels"]
          and "mediapc/UI/Textures/Data_Bound/Map_Brio_Summer.zip" in backups[nb]["rels"], "zip geschreven, eerst back-up (zip + manifest)")
    check(not list(out.glob("*.swatchbin")) and r["loose_removed"] == 85, "losse tegels weggehaald")
    zo, zn = zipfile.ZipFile(io.BytesIO(orig_zip)), zipfile.ZipFile(zt)
    check([i.filename for i in zn.infolist()] == [i.filename for i in zo.infolist()]
          and all(i.compress_type == zipfile.ZIP_DEFLATED for i in zn.infolist()), "zelfde 85 namen, volgorde en methode")
    staged = data / "textures" / "staged" / "UI/Textures/Data_Bound/Map_Brio_Summer"
    check(all(zn.read(n) == (staged / n).read_bytes() for n in zn.namelist()), "alle tegels zijn de klaargezette")
    check(zn.read("0-0-0.swatchbin") != zo.read("0-0-0.swatchbin"), "tegels verschillen van het origineel")
    mf = (game / "zipmanifest.user.xml").read_bytes()
    path, line = M.manifest_entry(zt.read_bytes(), "mediapc/UI/Textures/Data_Bound/Map_Brio_Summer.zip")
    check(path == "game:\\mediapc\\ui\\textures\\data_bound\\map_brio_summer.zip" and line.encode() in mf
          and mf.startswith(MF0[:-len(b"</ZipFiles>\r\n")]) and mf.endswith(b"</ZipFiles>\r\n") and mf.count(b"<Zip ") == 2,
          "zipmanifest: alleen één regel toegevoegd, rest letterlijk")
    e = zt.read_bytes().rfind(b"PK\x05\x06")
    n_, size_, off_ = __import__("struct").unpack_from("<HII", zt.read_bytes(), e + 10)
    check(f'dirstart="{off_}" dirsize="{size_ + 22}" direntries="{n_}"' in line and n_ == 85, "manifestregel klopt met de zip")
    check((game / "media/UI/Textures/Data_Bound/Map_Brio_Summer.zip").read_bytes() == orig_zip, "media/ onaangeroerd (zip)")
    st = cl.get("/api/map/info").json()["parts"]["map"]
    check(st["installed"] == ["Summer"] and st["installed_as"] == {"Summer": "zip"}, "status: geïnstalleerd als zip")
    r = cl.post("/api/map/install", json={"what": "map", "seasons": ["Summer"], "dry_run": False}).json()
    check((game / "zipmanifest.user.xml").read_bytes().count(b"<Zip ") == 2 and r["manifest_added"] == 0,
          "opnieuw installeren: geen dubbele regel")
    p = cl.post("/api/map/uninstall", json={"what": "map", "seasons": ["Summer"]}).json()
    check(p["dry_run"] and p["results"][0]["files"][0]["action"] == "remove" and zt.exists(), "proefrun terugzetten zip")
    cl.post("/api/map/uninstall", json={"what": "map", "seasons": ["Summer"], "dry_run": False})
    check(not zt.exists() and (game / "zipmanifest.user.xml").read_bytes() == MF0, "zip weg, eigen regel weg, manifest als voorheen")
    try:
        M.build_zip(orig_zip, {"9-9-9.swatchbin": b"x"})
        check(False, "onbekende tegel geweigerd")
    except Exception as ex:
        check(getattr(ex, "status_code", 0) == 400, "onbekende tegel geweigerd")
    html = (ROOT / "ui/fh6-map.html").read_text()
    check("zipmanifest" in html, "pagina legt de zip-manier uit")
    print("\nalle FH6 Kaart-tests geslaagd")


if __name__ == "__main__":
    main()
