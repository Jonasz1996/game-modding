"""Test voor plugins/fh6_quickstart.py (FH6 Snelstart: intro-video's overslaan).

    python tests/test_fh6_quickstart.py

Nep-game-map uit test_fh6_branding plus intro-video's met een echte Bink-kop. Controleert: kop lezen (lengte),
intro's herkennen, leeg filmpje uploaden (Bink 1/te lang/geen video geweigerd), toepassen met leeg filmpje en met
een korte video uit de game (normaal + hires, back-up), Mijn eigen kopieën (soort video) en alles terugzetten."""
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from test_fh6_branding import make_game  # noqa: E402
from test_fh6_textures import check  # noqa: E402

from plugins import fh6_branding as B  # noqa: E402
from plugins import fh6_mycopies as M  # noqa: E402
from plugins import fh6_quickstart as Q  # noqa: E402
from plugins import fh6_textures as X  # noqa: E402
from plugins.fh6_cars import LocalFS  # noqa: E402


def bk2(frames, w=1920, h=1080, num=30, den=1, sig=b"KB2j", tag=b""):
    body = struct.pack("<7I", frames, 1000, 0, w, h, num, den) + tag + b"\0" * 32
    return sig + struct.pack("<I", len(body) + 4) + body


def main():
    check(Q.bink_info(bk2(900))["seconds"] == 30.0, "kop: 900 frames / 30 fps = 30 s")
    check(Q.bink_info(bk2(1, num=30000, den=1001))["frames"] == 1, "kop: 1 frame")
    check(Q.bink_info(b"RIFF" + b"\0" * 40) is None, "geen Bink")
    check(Q.is_intro("T10_MS_Combined") and Q.is_intro("Legal_Screen") and not Q.is_intro("pgc3600_loading_1")
          and not Q.is_intro("pgc3556_start_screen"), "intro's herkennen")

    tmp = Path(tempfile.mkdtemp())
    game = make_game(tmp)
    vid = game / "media" / "UI" / "Videos"
    for n, fr in (("T10_MS_Combined", 900), ("Legal_Screen", 240), ("pgc3555_opening_cinematic", 3600)):
        (vid / f"{n}.bk2").write_bytes(bk2(fr, tag=n.encode()))
        (vid / "hires" / f"{n}.bk2").write_bytes(bk2(fr, w=3840, h=2160, tag=n.encode() + b"-hires"))
    (vid / "Blue_Stamp.bk2").write_bytes(bk2(45, tag=b"stamp"))
    (vid / "hires" / "Blue_Stamp.bk2").write_bytes(bk2(45, tag=b"stamp-hires"))
    data = tmp / "data"
    (data / "uploads" / "a").mkdir(parents=True)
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
            backups.append({"label": label, "rels": list(rels), "files": {r: g.read_bytes(g.find(r)) for r in rels if g.find(r)}})
            return {"id": f"2026_{len(backups)}"}

    app = FastAPI()
    for mod in (M, X, B, Q):
        mod.register(app, C)
    cl = TestClient(app)

    st = cl.get("/api/quickstart/status").json()
    v = {x["name"]: x for x in st["videos"]}
    check(v["T10_MS_Combined"]["intro"] and v["T10_MS_Combined"]["seconds"] == 30.0, "studio-logo's: intro, 30 s")
    check(v["Legal_Screen"]["intro"] and not v["pgc3555_opening_cinematic"]["intro"]
          and v["pgc3555_opening_cinematic"]["optional"], "openingsfilm is optioneel")
    check(st["shortest"][0]["name"] == "Blue_Stamp" and not st["blank"]["present"], "kortste game-video voorgesteld")

    # leeg filmpje
    up = data / "uploads" / "a"
    (up / "oud.bik").write_bytes(b"BIKi" + b"\0" * 40)
    (up / "lang.bk2").write_bytes(bk2(600))
    (up / "niks.bk2").write_bytes(b"hallo" * 10)
    (up / "leeg.bk2").write_bytes(bk2(1, tag=b"BLANK"))
    check(cl.post("/api/quickstart/blank", json={"upload": str(up / "oud.bik")}).status_code == 415, "Bink 1 geweigerd")
    check(cl.post("/api/quickstart/blank", json={"upload": str(up / "niks.bk2")}).status_code == 415, "geen video geweigerd")
    check(cl.post("/api/quickstart/blank", json={"upload": str(up / "lang.bk2")}).status_code == 400, "20 s te lang")
    check(cl.post("/api/quickstart/apply", json={"source": "blank"}).status_code == 400, "zonder leeg filmpje: uitleg")
    b = cl.post("/api/quickstart/blank", json={"upload": str(up / "leeg.bk2"), "title": "leeg.bk2"}).json()
    check(b["present"] and b["frames"] == 1, "leeg filmpje bewaard")

    # voorbeeld schrijft niets; standaard alle intro's (niet de openingsfilm)
    pl = cl.post("/api/quickstart/apply", json={"source": "blank"}).json()
    check(pl["dry_run"] and sorted(pl["names"]) == ["Legal_Screen", "T10_MS_Combined"] and len(pl["targets"]) == 4,
          "plan: 2 intro's x normaal+hires")
    vd = game / "mediapc" / "UI" / "Videos"
    check(not (vd / "T10_MS_Combined.bk2").exists(), "voorbeeld schrijft niets")
    r = cl.post("/api/quickstart/apply", json={"source": "blank", "dry_run": False})
    check(r.status_code == 200, f"toepassen: {r.text[:200]}")
    check((vd / "T10_MS_Combined.bk2").read_bytes() == (up / "leeg.bk2").read_bytes()
          and (vd / "hires" / "Legal_Screen.bk2").read_bytes() == (up / "leeg.bk2").read_bytes(), "leeg filmpje in mediapc")
    check(backups and "mediapc/UI/Videos/T10_MS_Combined.bk2" in backups[-1]["rels"], "back-up vooraf")
    check((vid / "T10_MS_Combined.bk2").read_bytes().endswith(b"\0"), "media ongemoeid")

    # openingsfilm met de kortste game-video
    check(cl.post("/api/quickstart/apply", json={"source": "game", "from_game": "Blue_Stamp",
                                                 "names": ["Blue_Stamp"]}).status_code == 400, "zichzelf geweigerd")
    check(cl.post("/api/quickstart/apply", json={"source": "game", "from_game": "../x",
                                                 "names": ["pgc3555_opening_cinematic"]}).status_code == 404, "onbekende bron")
    r = cl.post("/api/quickstart/apply", json={"source": "game", "from_game": "Blue_Stamp",
                                               "names": ["pgc3555_opening_cinematic"], "dry_run": False})
    check(r.status_code == 200 and b"stamp-hires" in (vd / "hires" / "pgc3555_opening_cinematic.bk2").read_bytes(),
          "openingsfilm vervangen door korte game-video (hires uit hires)")

    mc = [i for i in cl.get("/api/mycopies").json()["items"] if i["kind"] == "video"]
    check(sorted(i["id"] for i in mc) == ["Legal_Screen", "T10_MS_Combined", "pgc3555_opening_cinematic"],
          "Mijn eigen kopieën: soort video")
    st = cl.get("/api/quickstart/status").json()
    check(all(x["installed"] for x in st["videos"] if x["by_quickstart"]) and len(st["applied"]["names"]) == 3, "status")

    # één terug via Mijn eigen kopieën, de rest via Snelstart
    r = cl.post("/api/mycopies/revert", json={"kind": "video", "id": "Legal_Screen", "dry_run": False})
    check(r.status_code == 200 and not (vd / "Legal_Screen.bk2").exists(), "terug via Mijn eigen kopieën")
    u = cl.post("/api/quickstart/undo", json={}).json()
    check(u["dry_run"] and (vd / "T10_MS_Combined.bk2").exists(), "terugzetten: eerst plan")
    r = cl.post("/api/quickstart/undo", json={"dry_run": False})
    check(r.status_code == 200 and not (vd / "T10_MS_Combined.bk2").exists()
          and not (vd / "hires" / "pgc3555_opening_cinematic.bk2").exists(), f"alles terug: {r.text[:200]}")
    check(cl.get("/api/quickstart/status").json()["applied"]["names"] == [], "niets meer toegepast")
    check([i for i in cl.get("/api/mycopies").json()["items"] if i["kind"] == "video"] == [], "geen video-kopieën meer")
    print("\nalle FH6 Snelstart-tests geslaagd")


if __name__ == "__main__":
    main()
