"""Test voor plugins/fh6_hud.py (FH6 HUD- en knop-iconen).

    python tests/test_fh6_hud.py

Nep-game-map uit test_fh6_branding plus een zip met knop- en HUD-texturen (gewoon + HiRes). Controleert: icoon raden
uit de naam, iconen tekenen (grootte, plek van het origineel, kleuren), kleurfilter, herkennen in de zips, klaarzetten
(HiRes mee), installeren in mediapc met back-up, Mijn eigen kopieën (soort texture) en terugzetten."""
import io
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import numpy as np  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from test_fh6_branding import make_game  # noqa: E402
from test_fh6_textures import check, swatchbin  # noqa: E402

from plugins import fh6_branding as B  # noqa: E402
from plugins import fh6_hud as H  # noqa: E402
from plugins import fh6_mycopies as M  # noqa: E402
from plugins import fh6_textures as X  # noqa: E402
from plugins import fh6_textures_format as T  # noqa: E402
from plugins.fh6_cars import LocalFS  # noqa: E402


def disc(n, colour=(40, 200, 60, 255), margin=4):
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    from PIL import ImageDraw
    ImageDraw.Draw(img).ellipse((margin, margin, n - margin - 1, n - margin - 1), fill=colour)
    return img


def main():
    for name, want in (("Buttons/Xbox/XB_A.swatchbin", "cross"), ("Prompts/Button_B_Large", "circle"),
                       ("Glyphs/gamepad_x", "square"), ("btn_Y", "triangle"), ("Icons/Controller/LeftBumper", "L1"),
                       ("Icons/Controller/Right_Trigger", "R2"), ("ButtonPrompts/Xbox_Menu", "options"),
                       ("ButtonPrompts/Xbox_View", "create"), ("Buttons/DPad_Up", "up"), ("Buttons/LS", "L3"),
                       ("HUD/Speedo/needle", None)):
        check(H.guess_glyph(name) == want, f"icoon raden: {name} -> {want}")
    check(H.classify("Buttons/Xbox/XB_A.swatchbin") == "button" and H.classify("HUD/Speedo/Dial.swatchbin") == "hud"
          and H.classify("HUD/RadioLogos/Pulse.swatchbin") is None and H.classify("Badges/x.swatchbin") is None, "soorten")

    ref = disc(64, margin=16)
    g = H.render_glyph("cross", 64, 64, "colour", ref)
    bb = g.getchannel("A").getbbox()
    check(g.size == (64, 64) and bb[0] >= 15 and bb[2] <= 49, "icoon op de plek van het origineel")
    px = [g.getpixel((x, 32)) for x in range(64)]
    check(any(p[3] > 200 and p[2] > p[0] for p in px), "kruis blauwig in stijl colour")
    for gl in H.GLYPHS:
        for st in H.STYLES:
            im = H.render_glyph(gl, 48, 32, st)
            check(im.size == (48, 32) and im.getchannel("A").getbbox(), f"teken {gl}/{st}") if gl in ("L2", "options") else None
    w = H.render_glyph("triangle", 32, 32, "white")
    a = np.array(w)
    check(a[a[..., 3] > 200][:, 1].max() > 200, "wit icoon")

    red = H.apply_tint(disc(32), tint="#ff0000", amount=1.0)
    c = red.getpixel((16, 16))
    check(c[0] > 100 and c[1] == 0 and c[3] == 255, "tint rood")
    dim = H.apply_tint(disc(32), bright=0.5, opacity=0.5)
    check(dim.getpixel((16, 16))[1] < 110 and dim.getpixel((16, 16))[3] == 128 and dim.getpixel((0, 0))[3] == 0,
          "minder fel + dekking, transparant blijft transparant")
    grey = H.apply_tint(disc(32), sat=0.0).getpixel((16, 16))
    check(abs(grey[0] - grey[1]) <= 2, "grijstinten")

    tmp = Path(tempfile.mkdtemp())
    game = make_game(tmp)
    tex = game / "media" / "UI" / "Textures"

    def sb(img):
        return swatchbin(img, enc=13)
    with zipfile.ZipFile(tex / "Data_Bound" / "HUD.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Buttons/Xbox/XB_A.swatchbin", sb(disc(32, margin=4)))
        z.writestr("Buttons/Xbox/XB_LB.swatchbin", sb(disc(32)))
        z.writestr("HUD/Speedo/Dial.swatchbin", sb(disc(64, (255, 255, 255, 255))))
        z.writestr("Badges/Gold.swatchbin", sb(disc(32)))
    with zipfile.ZipFile(tex / "HiRes" / "Data_Bound" / "HUD.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Buttons/Xbox/XB_A.swatchbin", sb(disc(64, margin=8)))
        z.writestr("HUD/Speedo/Dial.swatchbin", sb(disc(128, (255, 255, 255, 255))))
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
            backups.append({"label": label, "rels": list(rels)})
            return {"id": f"2026_{len(backups)}"}

    app = FastAPI()
    for mod in (M, X, B, H):
        mod.register(app, C)
    cl = TestClient(app)

    s = cl.get("/api/hud/scan").json()
    bt = {x["path"]: x for x in s["buttons"]}
    check(set(bt) == {"Buttons/Xbox/XB_A.swatchbin", "Buttons/Xbox/XB_LB.swatchbin"} and
          bt["Buttons/Xbox/XB_A.swatchbin"]["glyph"] == "cross" and bt["Buttons/Xbox/XB_LB.swatchbin"]["glyph"] == "L1",
          "knoppen gevonden en geraden")
    check([x["path"] for x in s["hud"]] == ["HUD/Speedo/Dial.swatchbin"], "HUD gevonden, radiologo's niet")
    check(not s["errors"] and s["encrypted"] == ["media/UI/Textures/Data_Bound/Secret.zip"], f"versleutelde zip overgeslagen {s['errors']}")
    check((data / "hud" / "scan.json").is_file(), "scan bewaard")

    src = "media/UI/Textures/Data_Bound/HUD.zip"
    r = cl.get("/api/hud/button.png", params={"src": src, "path": "Buttons/Xbox/XB_A.swatchbin", "glyph": "cross"})
    check(r.status_code == 200 and Image.open(io.BytesIO(r.content)).size == (32, 32), "voorbeeld knop")
    r = cl.get("/api/hud/tint.png", params={"src": src, "path": "HUD/Speedo/Dial.swatchbin", "tint": "#ff0000", "amount": 1})
    check(r.status_code == 200 and Image.open(io.BytesIO(r.content)).convert("RGBA").getpixel((32, 32))[1] == 0, "voorbeeld tint")
    check(cl.get("/api/hud/glyph.png", params={"glyph": "nope"}).status_code == 400, "onbekend icoon")
    check(cl.post("/api/hud/buttons/stage", json={"items": [{"src": src, "path": "Buttons/Xbox/XB_A.swatchbin"}]}).status_code == 400,
          "zonder icoon geweigerd")

    r = cl.post("/api/hud/buttons/stage", json={"style": "colour", "items": [
        {"src": src, "path": "Buttons/Xbox/XB_A.swatchbin", "glyph": "cross"},
        {"src": src, "path": "Buttons/Xbox/XB_LB.swatchbin", "glyph": "L1"}]}).json()
    check(len(r["staged"]) == 3 and not r["failed"], f"klaargezet: 2 + HiRes van A ({r})")
    hi = [x for x in r["staged"] if "HiRes" in x["src"]]
    check(hi and hi[0]["width"] == 64, "HiRes-versie op eigen grootte")
    r = cl.post("/api/hud/tint/stage", json={"items": [{"src": src, "path": "HUD/Speedo/Dial.swatchbin"}],
                                            "tint": "#2a8cff", "amount": 0.8}).json()
    check(len(r["staged"]) == 2, "tint klaargezet (+HiRes)")
    check(cl.post("/api/hud/tint/stage", json={"items": [{"src": src, "path": "HUD/Speedo/Dial.swatchbin"}],
                                              "opacity": 3}).status_code == 400, "dekking buiten bereik")

    items = [{"src": src, "path": "Buttons/Xbox/XB_A.swatchbin"}, {"src": src, "path": "HUD/Speedo/Dial.swatchbin"}]
    pl = cl.post("/api/hud/install", json={"items": items}).json()
    check(pl["dry_run"] and sum(len(x["files"]) for res in pl["results"] for x in res["results"]) == 4, "plan: 2 x (gewoon+HiRes)")
    r = cl.post("/api/hud/install", json={"items": items, "dry_run": False})
    check(r.status_code == 200, f"installeren: {r.text[:200]}")
    out = game / "mediapc" / "UI" / "Textures" / "Data_Bound" / "HUD" / "Buttons" / "Xbox" / "XB_A.swatchbin"
    hout = game / "mediapc" / "UI" / "Textures" / "HiRes" / "Data_Bound" / "HUD" / "Buttons" / "Xbox" / "XB_A.swatchbin"
    check(out.is_file() and hout.is_file(), "los bestand in mediapc (normaal + HiRes)")
    img = T.decode(out.read_bytes())
    check(img.size == (32, 32) and img.getpixel((16, 16))[3] > 0, "geïnstalleerde knop is een geldige texture")
    check(backups, "back-up vooraf")
    check(not (game / "mediapc" / "UI" / "Textures" / "Data_Bound" / "HUD" / "Buttons" / "Xbox" / "XB_LB.swatchbin").exists(),
          "alleen gekozen texturen")
    mc = [i for i in cl.get("/api/mycopies").json()["items"] if i["kind"] == "texture"]
    check(len(mc) >= 1, "Mijn eigen kopieën: soort texture")
    s = cl.get("/api/hud/scan").json()
    check({x["path"]: x["installed"] for x in s["buttons"]}["Buttons/Xbox/XB_A.swatchbin"], "status: in de game")

    r = cl.post("/api/hud/uninstall", json={"items": items, "dry_run": False})
    check(r.status_code == 200 and not out.exists() and not hout.exists(), "teruggezet")
    cl.post("/api/hud/unstage", json={"items": items + [{"src": src, "path": "Buttons/Xbox/XB_LB.swatchbin"}]})
    s = cl.get("/api/hud/scan").json()
    check(not any(x["staged"] for x in s["buttons"] + s["hud"]), "niets meer klaargezet")
    print("\nalle FH6 HUD- en knop-iconen-tests geslaagd")


if __name__ == "__main__":
    main()
