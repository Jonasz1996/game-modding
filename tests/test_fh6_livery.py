"""Test voor de FH6 Paint jobs-plugin zonder Docker of game: python tests/test_fh6_livery.py

Bouwt zelf kleine Grub-bundles (een vierkante vinyl-vorm en een 8x8 BC3-decal, geen game-data) in een nep-game-map en
controleert: bundle-parsing, SVG/PNG, BC3-encoder, de bibliotheek-endpoints, de vinyl-planner en het klaarzetten,
installeren (met back-up en zipmanifest-regel) en weer verwijderen van een eigen decal."""
import io
import struct
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from plugins import fh6_livery as L  # noqa: E402
from plugins import fh6_livery_format as F  # noqa: E402
from plugins.fh6_cars import LocalFS  # noqa: E402


def tag(s):
    return s.encode()[::-1]


def bundle(blobs):
    """blobs = [(tag, (maj, min), data, [(metatag, data)])] -> bytes in Grub 1.1-indeling."""
    n = len(blobs)
    head = 0x14 + n * 0x18
    meta_area = bytearray()
    meta_offs = []
    for _, _, _, metas in blobs:
        start = head + len(meta_area)
        meta_offs.append(start)
        items = bytearray()
        payload = bytearray()
        for j, (mt, md) in enumerate(metas):
            rel = len(metas) * 8 - j * 8 + len(payload)
            items += tag(mt) + struct.pack("<HH", len(md) << 4, rel)
            payload += md
        meta_area += items + payload
    while (head + len(meta_area)) % 4:
        meta_area += b"\0"
    hs = head + len(meta_area)
    data_area = bytearray()
    entries = bytearray()
    for i, (t, ver, data, metas) in enumerate(blobs):
        off = hs + len(data_area)
        data_area += data
        while len(data_area) % 4:
            data_area += b"\0"
        entries += tag(t) + bytes(ver) + struct.pack("<HIIII", len(metas), meta_offs[i], off, len(data), len(data))
    total = hs + len(data_area)
    return b"burG" + bytes([1, 1]) + b"\0\0" + struct.pack("<III", hs, total, n) + bytes(entries) + bytes(meta_area) + bytes(data_area)


def buf(count, width, fmt, raw):
    return struct.pack("<IIHBBi", count, count * width, width, 1, 0, fmt) + raw


def square_modelbin():
    verts = [(32767, 32767), (-32767, -32767), (-32767, 32767), (32767, -32767)]
    vb = b"".join(struct.pack("<hhhh", x, y, 0, 0) for x, y in verts)
    ib = struct.pack("<6H", 0, 1, 2, 1, 0, 3)
    mesh = b"\0" * 64 + struct.pack("<4f", 0.25, 0.25, 1, 0) + struct.pack("<4f", 0, 0, 0, 0)
    return bundle([("Mesh", (1, 12), mesh, [("Name", b"A_01")]),
                   ("IndB", (1, 0), buf(6, 2, 57, ib), []),
                   ("VerB", (1, 1), buf(4, 8, 13, vb), [])])


def decal_swatchbin(color=(255, 0, 0, 255), w=8, h=8):
    rgba = np.zeros((h, w, 4), np.uint8)
    rgba[:] = color
    data = F.bc3_encode(rgba)
    # TXCH: offset1=0x38 (parameterketen), offset2=0x50; guid; w, h, depth, slices, mips, bits, trans, cp2, cp
    m = bytearray(0x58)
    struct.pack_into("<II", m, 0, 0x38, 0x50)
    struct.pack_into("<iiIHBBIII", m, 24, w, h, 1, 1, 1, 0, 0, 0, 1)
    struct.pack_into("<ii", m, 0x38, 0x40, 0x44)            # waarde 0 op 0x40, volgende item op 0x44
    struct.pack_into("<i", m, 0x40, F.ENC_BC7)               # doet zich voor als BC7 (zoals de game)
    struct.pack_into("<ii", m, 0x44, 0x4C, -1)
    struct.pack_into("<i", m, 0x4C, len(data))
    struct.pack_into("<i", m, 0x50, -1)
    # data is BC3, gelabeld als BC7: voor de vervang-test maakt de inhoud niet uit, alleen grootte en label
    return bundle([("TXCB", (0, 0), data, [("TXCH", bytes(m))])]), data


def make_game(tmp):
    game = tmp / "share" / "Games" / "FH6"
    (game / "media" / "Livery").mkdir(parents=True)
    (game / "mediapc").mkdir()
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    (game / "zipmanifest.user.xml").write_bytes(
        b'\xef\xbb\xbf<?xml version="1.0"?>\r\n<ZipFiles>\r\n  <Zip version="1" path="game:\\mediapc\\audio\\x.zip" />\r\n</ZipFiles>\r\n')
    with zipfile.ZipFile(game / "media" / "Livery" / "Vinyls.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("A_01.modelbin", square_modelbin())
        z.writestr("KK_02.modelbin", square_modelbin())
    sw, _ = decal_swatchbin()
    with zipfile.ZipFile(game / "media" / "Livery" / "Decals.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("decal001.modelbin", square_modelbin())
        z.writestr("Textures/decal001.swatchbin", sw)
        z.writestr("Textures/decal002.swatchbin", sw)
    with zipfile.ZipFile(game / "media" / "Livery" / "DecalsHiRes.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("decal001.modelbin", square_modelbin())
    return game


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)
    print("ok ", msg)


def main():
    # ---- formaat
    pos, tri = F.vinyl_mesh(square_modelbin())
    check(pos.shape == (4, 2) and tri.shape == (2, 3), "vinyl-mesh: 4 punten, 2 driehoeken")
    check(abs(float(pos.max()) - 0.25) < 1e-3, "schaal uit de Mesh-blob toegepast")
    svg = F.vinyl_svg(square_modelbin())
    check(svg.startswith("<svg") and svg.count("Z") == 2, "SVG met 2 driehoeken")
    sw, _ = decal_swatchbin((0, 128, 255, 255))
    info = F.texture_info(sw)
    check((info["width"], info["height"], info["format"]) == (8, 8, "BC7"), "TXCH-header gelezen")
    rgba = np.zeros((8, 8, 4), np.uint8)
    rgba[:4] = (255, 255, 0, 255)
    rgba[4:] = (0, 0, 255, 0)
    new = F.replace_texture(sw, rgba)
    check(len(new) == len(sw) and F.texture_info(new)["format"] == "BC3", "textuur vervangen: zelfde grootte, BC3")
    back = np.array(F.decode_texture(new)).astype(int)
    check(np.abs(back[:4] - rgba[:4]).max() <= 8 and back[4:, :, 3].max() == 0, "BC3 terug te lezen (kleur + alfa)")
    try:
        F.replace_texture(sw, np.zeros((4, 4, 4), np.uint8))
        check(False, "verkeerde grootte geweigerd")
    except F.BundleError:
        check(True, "verkeerde grootte geweigerd")
    try:
        F.parse_bundle(b"PK\x03\x04" + b"\0" * 40)
        check(False, "geen bundle geweigerd")
    except F.BundleError:
        check(True, "geen bundle geweigerd")

    # ---- plugin
    tmp = Path(tempfile.mkdtemp())
    game = make_game(tmp)
    (tmp / "data" / "uploads").mkdir(parents=True)
    img = Image.new("RGBA", (40, 30), (255, 255, 255, 255))
    for x in range(10, 30):
        for y in range(5, 25):
            img.putpixel((x, y), (200, 20, 20, 255))
    up = tmp / "data" / "uploads" / "logo.png"
    img.save(up)
    backups = []

    class C:
        DATA = tmp / "data"
        TOOL = ROOT / "vendor" / "fh6synth"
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
            backups.append({"label": label, "files": saved, "rels": rels})
            return {"id": f"2026_{len(backups)}"}

    app = FastAPI()
    from plugins import fh6_mycopies
    fh6_mycopies.register(app, C)   # V3: Mijn eigen kopieën
    L.register(app, C)
    c = TestClient(app)

    r = c.get("/api/livery/library").json()
    check(r["vinyls"] == ["A_01", "KK_02"] and r["decals"] == ["decal001", "decal002"] and r["hires"] == 1,
          "bibliotheek: vormen, decals en hi-res geteld")
    check({s["set"] for s in r["sets"]} == {"A", "KK"} and not r["errors"], "sets afgeleid uit de namen")
    dn = r["decal_names"]
    check(dn["decal020"]["nl"] == "AP Racing" and not dn["decal020"]["custom"], "ingebouwde decalnaam")
    nm = c.post("/api/livery/decal/name", json={"decal": "decal002", "name": "Mijn <b>logo</b>"}).json()
    check(nm["names"]["nl"] == "Mijn blogo/b" and nm["names"]["custom"], "eigen decalnaam (zonder < >)")
    check(c.get("/api/livery/decal/decal002/info").json()["names"]["custom"], "eigen naam in decal-info")
    c.post("/api/livery/decal/name", json={"decal": "decal002", "name": ""})
    check("decal002" not in c.get("/api/livery/library").json()["decal_names"] or
          not c.get("/api/livery/library").json()["decal_names"]["decal002"]["custom"], "eigen naam weer weg")
    check(c.post("/api/livery/decal/name", json={"decal": "../x", "name": "a"}).status_code == 400, "ongeldige decal geweigerd")
    import json as _j
    allnames = _j.loads((ROOT / "plugins" / "fh6_livery_decalnames.json").read_text("utf-8"))
    check(len(allnames) == 269 and allnames["decal020"] == "AP Racing", "namenlijst: 269 decals, decal020 = AP Racing")
    s = c.get("/api/livery/vinyl/A_01.svg?color=ff0000")
    check(s.status_code == 200 and 'fill="#ff0000"' in s.text, "vinyl als SVG met kleur")
    check(c.get("/api/livery/vinyl/..%2Fx.svg").status_code in (400, 404), "padnamen geweigerd")
    p = c.get("/api/livery/decal/decal001.png")
    check(p.status_code == 200 and p.content[:4] == b"\x89PNG", "decal als PNG")
    check(c.get("/api/livery/decal/decal001/info").json()["format"] == "BC7", "decal-info")

    # planner
    j = c.post("/api/livery/plan", json={"path": str(up), "shapes": 30, "size": 64, "quality": "snel"}).json()
    pid = j["id"]
    for _ in range(200):
        st = c.get(f"/api/livery/plans/{pid}").json()
        if st["state"] != "running":
            break
        time.sleep(0.05)
    check(st["state"] == "done" and st["result_shapes"] > 0, f"planner klaar: {st.get('result_shapes')} vormen")
    geo = c.get(f"/api/livery/plans/{pid}/geometrize.json").json()
    check(geo["shapes"][0]["type"] == 0 and len(geo["shapes"]) == st["result_shapes"] + 1, "geometrize-json met achtergrond")
    reds = [x for x in geo["shapes"][1:] if x["color"][0] > 150 and x["color"][1] < 90]
    check(len(reds) > 0, "planner vindt het rode vlak")
    csv = c.get(f"/api/livery/plans/{pid}/steps.csv").text
    check(csv.startswith("nr;vorm;") and csv.count("\r\n") == st["result_shapes"] + 2, "stappenlijst als CSV")
    en = c.get(f"/api/livery/plans/{pid}/steps.csv?lang=en").text
    check(en.startswith("no,shape,x_pct") and "square (background)" in en, "stappenlijst in het Engels")
    check(c.get(f"/api/livery/plans/{pid}/../../x").status_code == 404, "alleen bekende plan-bestanden")
    check(len(c.get("/api/livery/plans").json()) == 1, "planlijst")

    # planner op maat (P3): zijde, laaglimiet, spiegelen, checklist, export per zijde
    check(c.post("/api/livery/plan", json={"path": str(up), "shapes": 50, "layer_limit": 20}).status_code == 400,
          "vormen boven de laaglimiet geweigerd")
    check(c.post("/api/livery/plan", json={"path": str(up), "side": "wiel"}).status_code == 400, "onbekende zijde geweigerd")
    up2 = c.post(f"/api/livery/plans/{pid}", json={"side": "links", "mirror_copy": True, "layer_limit": 25}).json()
    check(up2["side"] == "links" and up2["mirror_copy"] and up2["layer_limit"] == 25, "zijde/spiegelkopie/limiet aangepast")
    st_n = c.get(f"/api/livery/plans/{pid}/steps").json()["steps"]
    st_m = c.get(f"/api/livery/plans/{pid}/steps?mirror=true").json()["steps"]
    check(len(st_n) == st["result_shapes"] + 1 and st_n[0]["vorm"] == "vierkant (achtergrond)", "stappen als JSON")
    k = next(i for i, x in enumerate(st_n) if abs(x["x_pct"] - 50) > 5)
    check(abs(st_m[k]["x_pct"] - (100 - st_n[k]["x_pct"])) < 0.05 and st_m[k]["y_pct"] == st_n[k]["y_pct"],
          "gespiegeld: x -> 100 - x, y gelijk")
    check(abs((st_m[k]["rotatie_graden"] + st_n[k]["rotatie_graden"]) % 180) < 0.2 or
          abs((st_m[k]["rotatie_graden"] + st_n[k]["rotatie_graden"]) % 180 - 180) < 0.2, "gespiegeld: rotatie omgekeerd")
    sv = c.get(f"/api/livery/plans/{pid}/preview.svg?upto=3").text
    check(sv.count("<ellipse") + sv.count("<rect") == 4, "voorbeeld tot en met stap 3 (checklist)")
    ov = {x["side"]: x for x in c.get("/api/livery/sides").json()["sides"]}
    lay = st["result_shapes"] + 1
    check(ov["links"]["layers"] == lay and ov["rechts"]["layers"] == lay and ov["rechts"]["plans"][0]["mirror"],
          "per zijde: links + gespiegelde kopie rechts")
    check(ov["links"]["over"] == (lay > 25) and ov["links"]["limit"] == 25, "laaglimiet per zijde bewaakt")
    zx = zipfile.ZipFile(io.BytesIO(c.get("/api/livery/sides/export.zip?lang=en").content))
    zn = zx.namelist()
    check("overview.txt" in zn and any(n.startswith("links/") and n.endswith("steps.csv") for n in zn)
          and any(n.startswith("rechts/") and "_gespiegeld/" in n for n in zn), "export per zijde (zip)")
    check(zx.read([n for n in zn if n.startswith("links/") and n.endswith("steps.csv")][0]).startswith(b"no,shape"),
          "export in het Engels")
    check(c.post("/api/livery/plan", json={"path": str(up), "shapes": 99999}).status_code == 400, "te veel vormen geweigerd")

    # uitleg + decal-test (R5-7, P1)
    info = c.get("/api/livery/info").json()
    check("256x256" in info["decal_info"] and "savegame" in info["decal_info"], "uitleg 256 px en savegame")
    tp = c.post("/api/livery/decal/testpattern", json={"decal": "decal001"}).json()
    check(tp["staged"] == "decal001" and tp["png"].startswith("data:image/png"), "testbeeld klaargezet")
    tim = np.array(Image.open(tmp / "data" / "livery" / "custom" / "decal001.png"))
    check(tim.shape == (8, 8, 4) and tim[:, :, 3].max() == 255, "testbeeld op de decalgrootte")
    c.post("/api/livery/decal/unstage", json={"decal": "decal001"})

    # eigen decals
    body = {"decal": "decal002", "path": str(up), "fit": "contain", "key_bg": True}
    pv = c.post("/api/livery/decal/preview", json=body).json()
    check(pv["png"].startswith("data:image/png;base64,") and pv["to"] == "BC3", "decal-voorbeeld")
    check(c.post("/api/livery/decal/install", json={"dry_run": True}).status_code == 400, "installeren zonder klaargezette decal geweigerd")
    check(c.post("/api/livery/decal/stage", json=body).json()["custom"] == ["decal002"], "decal klaargezet")
    plan = c.post("/api/livery/decal/install", json={"dry_run": True}).json()
    check(plan["dry_run"] and plan["decals"] == ["decal002"] and not plan["exists"], "plan: nieuwe mediapc/Livery/Decals.zip")
    check(not (game / "mediapc" / "Livery" / "Decals.zip").exists(), "dry-run schrijft niets")
    res = c.post("/api/livery/decal/install", json={"dry_run": False}).json()
    out = game / "mediapc" / "Livery" / "Decals.zip"
    check(out.is_file() and res["backup"] == "2026_1", "Decals.zip geschreven na back-up")
    with zipfile.ZipFile(out) as z:
        names = sorted(z.namelist())
        t2 = F.texture_info(z.read("Textures/decal002.swatchbin"))
        t1 = F.texture_info(z.read("Textures/decal001.swatchbin"))
    check(names == ["Textures/decal001.swatchbin", "Textures/decal002.swatchbin", "decal001.modelbin"], "alle originele bestanden mee")
    check(t2["format"] == "BC3" and t1["format"] == "BC7", "alleen de gekozen decal vervangen")
    man = (game / "zipmanifest.user.xml").read_bytes()
    check(man.startswith(b"\xef\xbb\xbf") and b'path="game:\\mediapc\\livery\\decals.zip"' in man and b"x.zip" in man,
          "zipmanifest: regel toegevoegd, BOM en bestaande regels behouden")
    check(any((tmp / "data" / "livery" / "manifest-backups").glob("*/zipmanifest.user.xml")), "kopie van zipmanifest op de server")
    lib2 = c.get("/api/livery/library").json()
    check(lib2["installed_decals"] == ["decal002"], "eigen versie in de game herkend (alleen de gewijzigde decal)")
    (tmp / "data" / "livery" / "custom" / "decal002.png").rename(tmp / "decal002.bak.png")
    cp = c.get("/api/livery/decal/decal002.png?custom=true")
    check(cp.status_code == 200 and cp.content[:4] == b"\x89PNG", "miniatuur van de eigen versie uit mediapc")
    check(c.get("/api/livery/decal/decal001.png?custom=true").status_code == 404, "geen eigen versie = 404")
    (tmp / "decal002.bak.png").rename(tmp / "data" / "livery" / "custom" / "decal002.png")
    res2 = c.post("/api/livery/decal/install", json={"dry_run": False}).json()
    check(len(backups) == 2 and "mediapc/Livery/Decals.zip" in backups[1]["files"], "tweede keer: bestaande zip eerst in back-up")
    check(any("al correct" in x for x in res2["log"]), "zipmanifest niet dubbel")
    mc = c.get("/api/mycopies").json()["items"]
    check(len(mc) == 1 and mc[0]["kind"] == "decal" and mc[0]["actions"] == ["revert"] and mc[0]["size"] > 0
          and mc[0]["origin"].startswith("paint jobs: 1 eigen decal"), f"Mijn eigen kopieën: decals {mc}")
    un = c.post("/api/mycopies/revert", json={"kind": "decal", "id": "Decals", "dry_run": False}).json()
    man = (game / "zipmanifest.user.xml").read_bytes()
    check(not out.exists() and b"livery" not in man and b"x.zip" in man, "verwijderen: zip weg, regel weg, rest blijft")
    check(c.get("/api/livery/library").json()["installed_decals"] == [], "na verwijderen geen eigen versie in de game")
    check(len(un["log"]) >= 3, "verwijder-log")
    check(not c.get("/api/mycopies").json()["items"], "Mijn eigen kopieën: decals weg na terugzetten")
    check(c.post("/api/livery/decal/unstage", json={"decal": "decal002"}).json()["custom"] == [], "klaargezette decal weg")
    print("\nalle controles geslaagd")


if __name__ == "__main__":
    main()
