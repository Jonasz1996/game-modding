"""Test voor FH6 Textures zonder Docker of game: python tests/test_fh6_textures.py

Bouwt zelf .swatchbin-bestanden in de PC-indeling van FH6 (geen game-data) in een nep-game-map en controleert:
header lezen, decoderen, herschrijven op dezelfde grootte en 2x/4x groter (mip-tabel, bundle-groottes), weigeren van
Xbox- en onbekende formaten, en de endpoints: lijst, voorbeeld, klaarzetten (Lanczos, eigen PNG, AI via een nep-
GPU-service), hele auto opschalen, installeren in mediapc met back-up en weer verwijderen."""
import io
import struct
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from plugins import fh6_textures as X  # noqa: E402
from plugins import fh6_textures_format as T  # noqa: E402
from plugins.fh6_cars import LocalFS  # noqa: E402
from plugins.fh6_livery_format import BundleError  # noqa: E402


def swatchbin(img, enc=9, srgb=True, version=0):
    """PIL-afbeelding -> .swatchbin met dezelfde opbouw als FH6 (TXCH op 0x34, mip-tabel vanaf 0x4C)."""
    w, h = img.size
    mips = int(np.log2(max(w, h))) + 1
    levels = [T._encode_level(m, enc) for m in T.mip_chain(img.convert("RGBA"), mips)]
    m = bytearray(T.MIP_TABLE)
    struct.pack_into("<II", m, 0, 0x38, 0x50)
    m[8:24] = uuid.uuid4().bytes
    struct.pack_into("<iiIHBBIII", m, 0x18, w, h, 1, 1, mips, 4, 0, 0, 1 if srgb else 0)
    struct.pack_into("<I", m, 0x34, 1)
    struct.pack_into("<ii", m, 0x38, 0x40, 0x44)
    struct.pack_into("<i", m, 0x40, enc)
    struct.pack_into("<ii", m, 0x44, 0x4C, -1)
    pos = 0
    for i, lv in enumerate(levels):
        m += struct.pack("<IIi", len(lv), pos, -1 if i == mips - 1 else T.MIP_TABLE + 12 * (i + 1) + 4)
        pos += len(lv)
    data = b"".join(levels)
    off = T.META_START + len(m)
    head = b"burG" + bytes([1, 1, 0, 0]) + struct.pack("<III", off, off + len(data), 1)
    head += b"TXCB"[::-1] + bytes([version, 0]) + struct.pack("<HIIII", 1, 0x2C, off, len(data), len(data))
    head += b"TXCH"[::-1] + struct.pack("<HH", len(m) << 4, 8)
    assert len(head) == T.META_START
    return head + bytes(m) + data


def pattern(w, h):
    a = np.zeros((h, w, 4), np.uint8)
    yy, xx = np.mgrid[0:h, 0:w]
    a[..., 0] = (xx * 255 // max(1, w - 1))
    a[..., 1] = (yy * 255 // max(1, h - 1))
    a[..., 2] = ((xx // 8 + yy // 8) % 2) * 255
    a[..., 3] = 255
    return Image.fromarray(a, "RGBA")


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("ok ", msg)


def make_game(tmp):
    game = tmp / "share" / "Games" / "FH6"
    (game / "media" / "Cars").mkdir(parents=True)
    (game / "mediapc").mkdir()
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    (game / "zipmanifest.user.xml").write_bytes(b'<?xml version="1.0"?>\r\n<ZipFiles>\r\n</ZipFiles>\r\n')
    with zipfile.ZipFile(game / "media" / "Cars" / "TST_Car_24.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("TST_Car_24.carbin", b"\0" * 16)
        z.writestr("Textures/Swatches/TST_Gauges_DIFF_cbb561e6-bc79-42f6-9317-6d80b35cc135.swatchbin",
                   swatchbin(pattern(64, 32)))
        z.writestr("Textures/Swatches/TST_interior_LITE_29145ccc-9cf3-4ae1-8d56-71297610ac59.swatchbin",
                   swatchbin(pattern(64, 64), enc=2, srgb=False))
        z.writestr("Textures/Swatches/TST_Body_NRML_0cb29a55-42f5-4818-8b26-f84e8f746b88.swatchbin",
                   swatchbin(pattern(64, 64), enc=5, srgb=False))
        z.writestr("Textures/Swatches/TST_Body_AO_0337d64d-5e4a-4857-b53a-c939758ed455.swatchbin",
                   swatchbin(pattern(32, 32), enc=19, srgb=False))
        z.writestr("Textures/Swatches/TST_Xbox_DIFF_aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee.swatchbin",
                   swatchbin(pattern(16, 16), version=2))
    # versleuteld (methode 22): central directory met een onbekende methode
    with zipfile.ZipFile(game / "media" / "Cars" / "ENC_Car_01.zip", "w", zipfile.ZIP_STORED) as z:
        z.writestr("Textures/Swatches/a.swatchbin", b"x" * 32)
    raw = bytearray((game / "media" / "Cars" / "ENC_Car_01.zip").read_bytes())
    cd = raw.rfind(b"PK\x01\x02")
    struct.pack_into("<H", raw, cd + 10, 22)
    struct.pack_into("<H", raw, 8, 22)
    (game / "media" / "Cars" / "ENC_Car_01.zip").write_bytes(bytes(raw))
    with zipfile.ZipFile(game / "media" / "WeatherTextures.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("raindrops/swatches/rain_nrml_5938fd52-7850-4fad-9f31-8c439f2e314b.swatchbin",
                   swatchbin(pattern(32, 32), enc=0))
    return game


class FakeGpu(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok": true, "device": "fake"}')

    def do_POST(self):
        n = int(self.headers["Content-Length"])
        body = self.rfile.read(n)
        s = body.find(b"\x89PNG")
        e = body.find(b"IEND", s) + 8
        img = Image.open(io.BytesIO(body[s:e]))
        scale = 4 if b'name="scale"\r\n\r\n4' in body else 2
        FakeGpu.calls.append((img.mode, img.size, scale))
        out = img.resize((img.width * scale, img.height * scale), Image.NEAREST)
        buf = io.BytesIO()
        out.save(buf, "PNG")
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.end_headers()
        self.wfile.write(buf.getvalue())


def main():
    # ---- formaat
    src = pattern(64, 32)
    sb = swatchbin(src)
    t = T.parse(sb)
    check((t["width"], t["height"], t["mips"], t["format"], t["editable"]) == (64, 32, 7, "BC7", True),
          "PC-header gelezen: 64x32 BC7, 7 mips, bewerkbaar")
    back = np.array(T.decode(sb, t)).astype(int)
    check(np.abs(back - np.array(src).astype(int)).mean() < 6, "BC7 decodeert terug naar het origineel")
    same = T.rebuild(sb, src, t)
    check(same[:t["data_off"]] == sb[:t["data_off"]] and len(same) == len(sb), "zelfde grootte: header identiek")
    big = T.rebuild(sb, src.resize((128, 64), Image.LANCZOS), t)
    tb = T.parse(big)
    check((tb["width"], tb["height"], tb["mips"], tb["editable"]) == (128, 64, 8, True), "2x: 128x64, 8 mips, geldig")
    check(struct.unpack_from("<II", big, 8) == (tb["data_off"], len(big)), "2x: bundle-groottes kloppen")
    check(tb["data_off"] == t["data_off"] + 12, "2x: header 12 bytes langer (één mip-record erbij)")
    check(T.decode(big, tb, mip=1).size == (64, 32), "2x: mip 1 heeft de oude grootte")
    b4 = T.parse(T.rebuild(sb, src.resize((256, 128)), t))
    check((b4["width"], b4["mips"]) == (256, 9), "4x: 256 breed, 9 mips")
    for bad in ((100, 50), (128, 128), (32, 16)):
        try:
            T.rebuild(sb, src.resize(bad), t)
            check(False, f"{bad} geweigerd")
        except BundleError:
            check(True, f"verkeerde grootte {bad} geweigerd")
    for enc, name in ((0, "BC1"), (2, "BC3"), (3, "BC4"), (5, "BC5"), (13, "RGBA8"), (19, "R8")):
        s2 = swatchbin(pattern(16, 16), enc=enc)
        n2 = T.rebuild(s2, pattern(32, 32))
        t2 = T.parse(n2)
        check(t2["editable"] and t2["format"] == name and t2["width"] == 32 and T.decode(n2, t2).size == (32, 32),
              f"{name}: 2x herschreven en leesbaar")
    xb = T.parse(swatchbin(pattern(16, 16), version=2))
    check(not xb["editable"] and xb["reason"] == "xbox", "Xbox-header herkend en niet bewerkbaar")
    odd = bytearray(swatchbin(pattern(16, 16), enc=9))
    struct.pack_into("<i", odd, T.META_START + 0x40, 7)          # zelfde blokgrootte, gelabeld als BC6H
    check(T.parse(bytes(odd))["reason"] == "format", "BC6H niet bewerkbaar")
    check(X.kind_of("Textures/Swatches/BUS_Gauges_DIFF_cbb561e6-bc79-42f6-9317-6d80b35cc135.swatchbin") == "color"
          and X.kind_of("A_NRML_0cb29a55-42f5-4818-8b26-f84e8f746b88.swatchbin") == "normal"
          and X.kind_of("BUS_TOUR_14_AO_exterior.swatchbin") == "other"
          and X.kind_of("x_interior_LITE_29145ccc-9cf3-4ae1-8d56-71297610ac59.swatchbin") == "light", "soort uit de naam")
    check(X.kind_of("Textures/glass_front.swatchbin", "BC4") == "other" and X.kind_of("back.swatchbin") == "other"
          and X.kind_of("Body_DIFF.swatchbin", "R8") == "other" and X.kind_of("Body_DIFF.swatchbin", "BC7") == "color",
          "maskers en één-kanaals texturen zijn nooit 'kleur'")
    check(X.loose_target("media/Cars/TST_Car_24.zip", "Textures/Swatches/a.swatchbin")
          == "mediapc/Cars/TST_Car_24/Textures/Swatches/a.swatchbin", "doelpad in mediapc")

    # ---- plugin
    tmp = Path(tempfile.mkdtemp())
    game = make_game(tmp)
    (tmp / "data" / "uploads").mkdir(parents=True)
    backups = []

    class C:
        DATA = tmp / "data"
        game_fs = staticmethod(lambda: LocalFS(game))

        @staticmethod
        def safe_path(p, must_be_dir=False, base=None):
            q = Path(p).resolve()
            q.relative_to((tmp / "data").resolve())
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
    from plugins import fh6_mycopies
    fh6_mycopies.register(app, C)   # V3: Mijn eigen kopieën
    X.register(app, C)
    c = TestClient(app)
    car = "media/Cars/TST_Car_24.zip"

    st = c.get("/api/textures/status").json()
    check(st["extra_sources"] == ["media/WeatherTextures.zip"] and not st["ai"]["configured"], "status: bronnen, geen AI")
    cars = c.get("/api/textures/cars").json()
    check(sorted(x["name"] for x in cars) == ["ENC_Car_01", "TST_Car_24"], "auto-zips gevonden")
    r = c.get("/api/textures/list", params={"src": "media/Cars/ENC_Car_01.zip"})
    check(r.status_code == 415, "versleutelde zip geweigerd")
    check(c.get("/api/textures/list", params={"src": "media/../x.zip"}).status_code == 400, "padnamen geweigerd")
    lst = c.get("/api/textures/list", params={"src": car}).json()
    rows = {x["name"]: x for x in lst["textures"]}
    check(len(rows) == 5 and rows["TST_Gauges_DIFF"]["width"] == 64 and rows["TST_Gauges_DIFF"]["editable"],
          "lijst: 5 texturen, maten en status")
    check(not rows["TST_Xbox_DIFF"]["editable"] and rows["TST_Xbox_DIFF"]["reason"] == "xbox", "lijst: Xbox gemarkeerd")
    check(rows["TST_Body_NRML"]["kind"] == "normal" and rows["TST_Body_AO"]["format"] == "R8", "lijst: soort en formaat")
    gp = rows["TST_Gauges_DIFF"]["path"]
    p = c.get("/api/textures/tex.png", params={"src": car, "path": gp, "max": 32})
    check(p.status_code == 200 and Image.open(io.BytesIO(p.content)).size == (32, 16), "voorbeeld verkleind als PNG")
    p = c.get("/api/textures/tex.png", params={"src": car, "path": gp, "download": 1})
    check(Image.open(io.BytesIO(p.content)).size == (64, 32) and "attachment" in p.headers["content-disposition"],
          "volledige PNG te downloaden")

    r = c.post("/api/textures/stage", json={"src": car, "path": gp, "method": "lanczos", "scale": 2}).json()
    check(r["width"] == 128 and r["height"] == 64 and r["format"] == "BC7", "klaargezet: Lanczos 2x")
    p = c.get("/api/textures/staged.png", params={"src": car, "path": gp, "download": 1})
    check(Image.open(io.BytesIO(p.content)).size == (128, 64), "klaargezette versie als PNG")
    up = tmp / "data" / "uploads" / "mine.png"
    pattern(128, 128).save(up)
    lp = rows["TST_interior_LITE"]["path"]
    r = c.post("/api/textures/stage", json={"src": car, "path": lp, "method": "upload", "upload": str(up), "scale": 2})
    check(r.status_code == 200 and r.json()["width"] == 128, "eigen PNG op 2x klaargezet (BC3)")
    pattern(100, 40).save(up)
    r = c.post("/api/textures/stage", json={"src": car, "path": lp, "method": "upload", "upload": str(up), "scale": 1})
    check(r.status_code == 400, "PNG met verkeerde verhouding geweigerd")
    r = c.post("/api/textures/stage", json={"src": car, "path": rows["TST_Xbox_DIFF"]["path"], "method": "lanczos"})
    check(r.status_code == 422, "Xbox-texture niet klaar te zetten")
    r = c.post("/api/textures/stage", json={"src": car, "path": gp, "method": "ai", "scale": 2})
    check(r.status_code == 400, "AI zonder adres geweigerd")

    # nep-GPU-container
    srv = HTTPServer(("127.0.0.1", 0), FakeGpu)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}"
    st = c.post("/api/textures/config", json={"upscale_url": url}).json()
    check(st["ai"]["ok"], "AI-adres opgeslagen en bereikbaar")
    r = c.post("/api/textures/stage", json={"src": car, "path": gp, "method": "ai", "scale": 4}).json()
    check(r["width"] == 256 and FakeGpu.calls[-1] == ("RGB", (64, 32), 4), "AI 4x: RGB naar de GPU-service, 256 breed")
    n_calls = len(FakeGpu.calls)
    np_ = rows["TST_Body_NRML"]["path"]
    r = c.post("/api/textures/stage", json={"src": car, "path": np_, "method": "ai", "scale": 2}).json()
    check(r["width"] == 128 and len(FakeGpu.calls) == n_calls, "normal map: altijd Lanczos, niet naar de AI")
    srv.shutdown()

    # hele auto: eerst het plan, dan uitvoeren
    c.post("/api/textures/unstage", json={"src": car, "all": True})
    opts = {"src": car, "method": "lanczos", "scale": 2, "kinds": ["color", "light"], "min_side": 16}
    pl = c.post("/api/textures/batch", json=opts).json()
    check(pl["dry_run"] and pl["count"] == 2 and pl["bytes_after"] == 4 * pl["bytes_now"]
          and pl["vram_extra"] == 3 * pl["bytes_now"], "batch-plan: 2 texturen, MB en extra VRAM")
    check(any(x["name"] == "TST_Body_AO" for x in c.post("/api/textures/batch", json={**opts, "kinds": ["other"]}
                                                           ).json()["files"]), "AO (R8) valt onder 'overige'")
    check(c.get("/api/textures/batch").json()["state"] == "idle", "plan start niets")
    c.post("/api/textures/batch", json={**opts, "dry_run": False})
    for _ in range(200):
        b = c.get("/api/textures/batch").json()
        if b["state"] != "running":
            break
        time.sleep(0.05)
    check(b["state"] == "done" and b["done"] == 2 and not b["errors"], "hele auto: 2 texturen (kleur + verlichting)")
    lst = c.get("/api/textures/list", params={"src": car}).json()
    check(sum(x["staged"] for x in lst["textures"]) == 2, "lijst toont klaargezette texturen")

    # installeren: eerst een proef met één texture, waar al een community-bestand staat
    plan = c.post("/api/textures/install", json={"src": car}).json()
    check(plan["dry_run"] and len(plan["files"]) == 2 and plan["game_running"] is None, "installatieplan: 2 bestanden")
    tgt = plan["files"][0]["target"]
    check(tgt.startswith("mediapc/Cars/TST_Car_24/Textures/Swatches/") and not (game / tgt).exists(),
          "plan schrijft nog niets")
    (game / tgt).parent.mkdir(parents=True, exist_ok=True)
    (game / tgt).write_bytes(b"community-mod")
    first = plan["files"][0]["path"]
    pr = c.post("/api/textures/install", json={"src": car, "paths": [first]}).json()
    check(len(pr["files"]) == 1 and pr["files"][0]["foreign"], "proef-plan: 1 texture, bestaand bestand gemeld")
    r = c.post("/api/textures/install", json={"src": car, "paths": [first], "dry_run": False}).json()
    other = game / plan["files"][1]["target"]
    check((game / tgt).read_bytes() != b"community-mod" and not other.exists(), "proef: alleen die ene texture gezet")
    check(any("bewaard" in x for x in r["log"]), "bestaand bestand bewaard")
    r = c.post("/api/textures/install", json={"src": car, "dry_run": False}).json()
    check(all((game / f["target"]).is_file() for f in plan["files"]), "geïnstalleerd in mediapc")
    check(len(backups) == 2 and len(backups[0]["rels"]) == 1 and backups[0]["files"], "back-up vóór het schrijven")
    on_disk = (game / tgt).read_bytes()
    check(T.parse(on_disk)["width"] == 128, "bestand in mediapc is de 2x-versie")
    lst = c.get("/api/textures/list", params={"src": car}).json()
    check(sum(x["installed"] for x in lst["textures"]) == 2, "lijst toont geïnstalleerde texturen")
    un = c.post("/api/textures/uninstall", json={"src": car}).json()
    acts = {f["path"]: f["action"] for f in un["files"]}
    check(un["dry_run"] and acts[first] == "restore" and list(acts.values()).count("remove") == 1,
          "verwijder-plan: community-bestand terugzetten, eigen bestand verwijderen")
    mc = c.get("/api/mycopies").json()["items"]
    check(len(mc) == 1 and mc[0]["kind"] == "texture" and mc[0]["car"] == "TST_Car_24" and mc[0]["count"] == 2
          and mc[0]["size"] > 0 and mc[0]["actions"] == ["revert", "delete"], f"Mijn eigen kopieën: texturen {mc}")
    r = c.post("/api/mycopies/revert", json={"kind": "texture", "id": car, "dry_run": False}).json()
    check(not c.get("/api/mycopies").json()["items"] and c.get("/api/textures/status").json()["staged"],
          "terug naar origineel: weg uit de lijst, klaargezette texturen blijven")
    check((game / tgt).read_bytes() == b"community-mod" and not other.exists(), "community-bestand teruggezet")
    check(len(backups) == 3 and len(backups[2]["files"]) == 2, "back-up vóór het verwijderen")
    check(c.post("/api/textures/uninstall", json={"src": car}).json()["files"] == [], "daarna niets meer te doen")

    # ronde 9 (2.1): installeren als zip (met manifest), eerst met een losse proef die de zip moet opruimen
    c.post("/api/textures/install", json={"src": car, "paths": [plan["files"][1]["path"]], "dry_run": False})
    check(other.is_file(), "losse proef staat")
    mani = game / "zipmanifest.user.xml"
    zp = c.post("/api/textures/install", json={"src": car, "mode": "zip"}).json()
    check(zp["dry_run"] and zp["mode"] == "zip" and zp["target"] == "mediapc/Cars/TST_Car_24.zip"
          and zp["base"] == "media" and not zp["foreign"] and zp["loose"] == 1 and len(zp["files"]) == 2
          and zp["manifest"] == "zipmanifest.user.xml", f"zip-plan {zp}")
    check(not (game / "mediapc/Cars/TST_Car_24.zip").exists(), "zip-plan schrijft niets")
    nb = len(backups)
    r = c.post("/api/textures/install", json={"src": car, "mode": "zip", "dry_run": False}).json()
    zf = game / "mediapc/Cars/TST_Car_24.zip"
    orig_z = zipfile.ZipFile(game / "media/Cars/TST_Car_24.zip")
    with zipfile.ZipFile(zf) as z:
        check(z.namelist() == orig_z.namelist(), "zip: zelfde leden in dezelfde volgorde")
        for f in plan["files"]:
            check(T.parse(z.read(f["path"]))["width"] == 2 * T.parse(orig_z.read(f["path"]))["width"],
                  f"zip bevat de 2x-versie van {f['name']}")
        check(z.read("TST_Car_24.carbin") == orig_z.read("TST_Car_24.carbin"), "overige leden ongewijzigd")
    mt = mani.read_text()
    check('path="game:\\mediapc\\cars\\tst_car_24.zip"' in mt and "<ZipFiles>" in mt, f"manifest-regel {mt}")
    check(len(backups) >= nb + 1 and "zipmanifest.user.xml" in backups[nb]["rels"]
          and "mediapc/Cars/TST_Car_24.zip" in backups[nb]["rels"], "back-up van zip + manifest vóór het schrijven")
    check(not other.exists() and (game / tgt).read_bytes() == b"community-mod", "losse bestanden opgeruimd")
    lst = c.get("/api/textures/list", params={"src": car}).json()
    check(sorted(x["installed_mode"] or "" for x in lst["textures"] if x["staged"]) == ["zip", "zip"],
          "lijst toont 'als zip'")
    mc = c.get("/api/mycopies").json()["items"]
    check(len(mc) == 1 and mc[0]["kind"] == "texture" and "(zip)" in mc[0]["name"], f"Mijn eigen kopieën: zip {mc}")
    check(c.post("/api/textures/uninstall", json={"src": car, "paths": [first]}).status_code == 400,
          "zip gaat alleen als geheel terug")
    un = c.post("/api/textures/uninstall", json={"src": car}).json()
    check(un["dry_run"] and [f["action"] for f in un["files"]] == ["remove"], f"zip verwijder-plan {un}")
    c.post("/api/mycopies/revert", json={"kind": "texture", "id": car, "dry_run": False})
    check(not zf.exists() and "tst_car_24" not in mani.read_text() and "</ZipFiles>" in mani.read_text(),
          "zip en manifest-regel weg")
    check(not c.get("/api/mycopies").json()["items"], "niets meer in Mijn eigen kopieën")

    # bestaande community-zip met eigen manifest-regel: die is de basis en komt terug
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for i in orig_z.infolist():
            z.writestr(i, b"COMMUNITY" if i.filename.endswith(".carbin") else orig_z.read(i))
    zf.write_bytes(buf.getvalue())
    old_line = '  <Zip version="1" path="game:\\mediapc\\cars\\tst_car_24.zip" priority="50" dirstart="1" dirsize="2" direntries="3" />'
    before = '<?xml version="1.0"?>\r\n<ZipFiles>\r\n' + old_line + '\r\n</ZipFiles>\r\n'
    mani.write_bytes(before.encode())
    zp = c.post("/api/textures/install", json={"src": car, "mode": "zip"}).json()
    check(zp["base"] == "mediapc" and zp["foreign"], "plan: bestaande zip is de basis")
    c.post("/api/textures/install", json={"src": car, "mode": "zip", "dry_run": False})
    with zipfile.ZipFile(zf) as z:
        check(z.read("TST_Car_24.carbin") == b"COMMUNITY" and T.parse(z.read(first))["width"] == 128,
              "community-zip + eigen texturen")
    check(old_line not in mani.read_text() and mani.read_text().count("tst_car_24") == 1, "manifest-regel bijgewerkt")
    # nog een keer installeren: basis blijft de bewaarde community-zip
    zp = c.post("/api/textures/install", json={"src": car, "mode": "zip"}).json()
    check(zp["base"] == "mediapc" and not zp["foreign"], "herinstallatie: basis blijft community-zip")
    un = c.post("/api/textures/uninstall", json={"src": car}).json()
    check([f["action"] for f in un["files"]] == ["restore"], "verwijder-plan: community-zip terugzetten")
    c.post("/api/textures/uninstall", json={"src": car, "dry_run": False})
    check(zf.read_bytes() == buf.getvalue() and mani.read_bytes() == before.encode(),
          "community-zip en oude manifest-regel letterlijk terug")
    zf.unlink()

    # weertexture (BC1) -> zelfde pad als community-mods
    wsrc = "media/WeatherTextures.zip"
    wl = c.get("/api/textures/list", params={"src": wsrc}).json()
    check(wl["target_example"].startswith("mediapc/WeatherTextures/raindrops/swatches/"), "weertexture -> mediapc-pad")
    print("\nalle FH6 Textures-tests geslaagd")


if __name__ == "__main__":
    main()
