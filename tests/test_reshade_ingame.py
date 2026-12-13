"""Test voor ReShade in-game testen zonder game: python tests/test_reshade_ingame.py

Bouwt een nep-FH6-map (LocalFS) met ReShade.ini, presets, shaders en een screenshotpaar en controleert: ini_set laat
de rest van het bestand intact, de presetcontrole (dubbele technieken, ontbrekende .fx, diepte, beweging, limiet),
de status, het aanzetten van het screenshotpaar (met back-up), het groeperen en tonen van screenshots, importeren,
preset naar de game-pc schrijven (met back-up), de DisplayDepth-testpreset en het weigeren van foute namen/paden."""
import io
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from plugins import reshade_ingame as R  # noqa: E402
from plugins.fh6_cars import LocalFS  # noqa: E402

fails = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FOUT ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        fails.append(name)


def png(color, size=(64, 36)):
    b = io.BytesIO()
    Image.new("RGB", size, color).save(b, "PNG")
    return b.getvalue()


INI = ("[GENERAL]\r\nEffectSearchPaths=.\\reshade-shaders\\Shaders\\**\r\nPresetPath=.\\Mijn.ini\r\n"
       "SkipLoadingDisabledEffects=1\r\n\r\n[INPUT]\r\nKeyReload=121,0,0,0\r\nKeyScreenshot=44,0,0,0\r\n\r\n"
       "[SCREENSHOT]\r\nFileFormat=1\r\n; commentaar blijft\r\n\r\n[OVERLAY]\r\nTutorialProgress=4\r\n")
PRESET = ("PreprocessorDefinitions=RESHADE_DEPTH_INPUT_IS_REVERSED=0,MXAO_TWO_LAYER=1\n"
          "Techniques=MXAO@qUINT_mxao.fx,Vibrance@Vibrance.fx,Ontbreekt@Ontbreekt.fx\n"
          "TechniqueSorting=MXAO@qUINT_mxao.fx,Vibrance@Vibrance.fx,Vibrance@Vibrance.fx\n\n[Vibrance.fx]\nVibrance=0.2\n")

# ---------------------------------------------------------------- pure functies
t = R.ini_set("[A]\nx=1\n; c\n\n[B]\ny=2\n", "A", {"x": "5", "z": "9"})
check("ini_set: bestaande sleutel aangepast", "x=5" in t and "x=1" not in t)
check("ini_set: nieuwe sleutel in de juiste sectie", t.index("z=9") < t.index("[B]"))
check("ini_set: commentaar en andere secties intact", "; c" in t and "[B]\ny=2" in t)
t2 = R.ini_set("[A]\r\nx=1\r\n", "SCREENSHOT", {"SaveBeforeShot": "1"})
check("ini_set: nieuwe sectie, CRLF behouden", "[SCREENSHOT]\r\nSaveBeforeShot=1\r\n" in t2 and "\n[" not in t2.replace("\r\n[", ""))
check("rel_path: relatief", R.rel_path(".\\ReShade-shots\\") == "ReShade-shots")
check("rel_path: absoluut = None", R.rel_path("C:\\Users\\x") is None and R.rel_path("..\\x") is None)

lint = R.lint_preset(PRESET, {"qUINT_mxao.fx".lower(), "vibrance.fx"}, INI)
lv = {i["level"] for i in lint["issues"]}
txt = " ".join(i["nl"] for i in lint["issues"])
check("lint: dubbele techniek = fout", any("Dubbele" in i["nl"] and "Vibrance@Vibrance.fx" in i["items"] for i in lint["issues"]))
check("lint: ontbrekende .fx", any("Ontbreekt.fx" in i["items"] for i in lint["issues"]))
check("lint: diepte-effect gemeld", lint["depth"] == ["MXAO@qUINT_mxao.fx"] and "diepte nodig" in txt)
check("lint: niet in sorting gemeld", any("Ontbreekt@Ontbreekt.fx" in i["items"] for i in lint["issues"] if i["level"] == "info"))
check("lint: ok=False bij fouten", lint["ok"] is False and "error" in lv)
check("lint: Engelse tekst aanwezig", all(i["en"] for i in lint["issues"]))
many = "Techniques=" + ",".join(f"T{i}@F{i}.fx" for i in range(40)) + "\n"
check("lint: limiet technieken", any("actieve technieken" in i["nl"] for i in R.lint_preset(many)["issues"]))
nodepth = R.lint_preset("Techniques=MXAO@qUINT_mxao.fx,MotionBlur@MotionBlur.fx\n")
check("lint: diepte zonder REVERSED = waarschuwing", any("REVERSED" in i["nl"] for i in nodepth["issues"]))
check("lint: beweging gemeld", nodepth["motion"] == ["MotionBlur@MotionBlur.fx"])
check("lint: SkipLoadingDisabledEffects=0 gemeld",
      any("SkipLoading" in i["nl"] for i in R.lint_preset("Techniques=A@A.fx\n", None, "[GENERAL]\n")["issues"]))
dt = R.depth_test_preset({"RESHADE_DEPTH_INPUT_IS_REVERSED": "0", "MXAO_TWO_LAYER": "1"})
check("dieptetest: neemt REVERSED over, geen andere defines", "IS_REVERSED=0" in dt and "MXAO" not in dt
      and "Techniques=DisplayDepth@DisplayDepth.fx" in dt)

# ---------------------------------------------------------------- endpoints
tmp = Path(tempfile.mkdtemp(prefix="modlab_rsg_"))
game = tmp / "game"
(game / "media" / "Audio").mkdir(parents=True)
(game / "forzahorizon6.exe").write_bytes(b"MZ")
(game / "ReShade.ini").write_bytes(INI.encode())
(game / "Mijn.ini").write_text(PRESET)
(game / "steam_emu.ini").write_text("[Settings]\nAppId=123\n")      # geen preset (testronde AI-2 punt 7)
(game / "Overig.ini").write_text("; geen preset\n[Iets]\nx=1\n")
sh = game / "reshade-shaders" / "Shaders" / "qUINT"
sh.mkdir(parents=True)
(sh / "qUINT_mxao.fx").write_text("technique MXAO {}")
(game / "reshade-shaders" / "Shaders" / "Vibrance.fx").write_text("technique Vibrance {}")
(game / "reshade-shaders" / "Shaders" / "DisplayDepth.fx").write_text("technique DisplayDepth {}")


class C:
    DATA = tmp / "data"

    @staticmethod
    def game_fs():
        return LocalFS(game)


(C.DATA / "reshade").mkdir(parents=True)
app = FastAPI()
R.register(app, C)
cl = TestClient(app)

st = cl.get("/api/reshade/game/status").json()
check("status: ReShade.ini gevonden", st["reshade_ini"] == "ReShade.ini")
check("status: actieve preset en presets", st["preset_path"] == "Mijn.ini" and st["presets"] == ["Mijn.ini"])
check("status: steam_emu.ini en andere ini's zonder Techniques niet in de presetlijst",
      "steam_emu.ini" not in st["presets"] and "Overig.ini" not in st["presets"])
check("status: screenshotpaar nog uit", st["screenshot"]["SaveBeforeShot"] is None)
check("status: toetsen gelezen", st["keys"]["KeyScreenshot"] == "44,0,0,0" and st["skip_disabled"] is True)
check("status: lokale bron -> running onbekend", st["running"] is None)

# R6-5: zonder SavePath is de screenshotmap de game-map; andere afbeeldingen daar zijn geen screenshots
(game / "SplashScreen.png").write_bytes(png((1, 2, 3)))
(game / "AppWindowSplash.png").write_bytes(png((1, 2, 3)))
(game / "forzahorizon6 2026-12-13 16-00-00_0.png").write_bytes(png((5, 5, 5)))
j = cl.get("/api/reshade/game/shots").json()
check("R6-5: splash-afbeeldingen in de game-map genegeerd", [x["name"] for x in j["shots"]] ==
      ["forzahorizon6 2026-12-13 16-00-00_0"] and j["root"] is True, j)
check("R6-5: status meldt screenshotmap = game-map", cl.get("/api/reshade/game/status").json()["shots_in_root"] is True)
check("naming_regex: eigen FileNaming", R.naming_regex("%PresetName% %Count%").match("Mijn 3") is not None
      and R.naming_regex("vast") is None)
check("naming_regex: BeforeAfter in de naam", R.naming_regex("%AppName%_%BeforeAfter%_%Count%").match("forzahorizon6_Before_2"))
r = cl.post("/api/reshade/game/shotsetup").json()
new = (game / "ReShade.ini").read_text()
sec = R.ini_sections(new)["SCREENSHOT"]
check("shotsetup: paar + preset aan", sec.get("SaveBeforeShot") == "1" and sec.get("SavePresetFile") == "1")
check("shotsetup: SavePath gezet", sec.get("SavePath") == ".\\ReShade-shots\\")
check("shotsetup: rest intact", "; commentaar blijft" in new and "TutorialProgress=4" in new and "KeyReload=121,0,0,0" in new)
check("shotsetup: back-up gemaakt", (game / r["backup"]).read_bytes() == INI.encode())

shots = game / "ReShade-shots"
shots.mkdir()
(shots / "forzahorizon6 2026-12-13 17-00-00_1 Before.png").write_bytes(png((10, 10, 10)))
(shots / "forzahorizon6 2026-12-13 17-00-00_1 After.png").write_bytes(png((200, 10, 10)))
(shots / "forzahorizon6 2026-12-13 17-00-00_1 After.ini").write_text(PRESET)
(shots / "forzahorizon6 2026-12-13 18-00-00_2.png").write_bytes(png((0, 99, 0), (800, 400)))
j = cl.get("/api/reshade/game/shots").json()
check("shots: twee groepen, nieuwste eerst", [s["name"] for s in j["shots"]] ==
      ["forzahorizon6 2026-12-13 18-00-00_2", "forzahorizon6 2026-12-13 17-00-00_1"], j)
g = j["shots"][1]
check("shots: before/after/preset gekoppeld", g["before"].endswith("Before.png") and g["after"].endswith("After.png")
      and g["preset"].endswith("After.ini"))
check("shots: los shot zonder before", j["shots"][0]["before"] is None and j["shots"][0]["after"])
r = cl.get("/api/reshade/game/shot", params={"name": g["after"]})
check("shot: origineel als PNG", r.status_code == 200 and r.headers["content-type"] == "image/png")
r = cl.get("/api/reshade/game/shot", params={"name": j["shots"][0]["after"], "max": 200})
im = Image.open(io.BytesIO(r.content))
check("shot: verkleind JPEG", r.status_code == 200 and im.format == "JPEG" and max(im.size) == 200)
check("shot: ../ geweigerd", cl.get("/api/reshade/game/shot", params={"name": "../ReShade.ini"}).status_code == 400)
check("shot: niet-afbeelding geweigerd", cl.get("/api/reshade/game/shot", params={"name": "x.ini"}).status_code == 400)
r = cl.get("/api/reshade/game/shotpreset", params={"name": g["preset"]}).json()
check("shotpreset: inhoud + controle", "Techniques=" in r["content"] and r["lint"]["techniques"] == 3)
r = cl.post("/api/reshade/game/import", json={"names": [g["before"], g["after"], g["preset"]]}).json()
check("import: naar screenshots/ingame", len(r["imported"]) == 3 and
      (C.DATA / "reshade" / "screenshots" / "ingame" / g["after"]).is_file())

r = cl.post("/api/reshade/game/push", json={"name": "ModLab_Test.ini", "content": "Techniques=A@A.fx\n"})
check("push: nieuwe preset met CRLF", r.status_code == 200 and (game / "ModLab_Test.ini").read_bytes() == b"Techniques=A@A.fx\r\n")
r = cl.post("/api/reshade/game/push", json={"name": "ModLab_Test.ini", "content": "Techniques=B@B.fx\n"}).json()
check("push: oude versie als back-up", (game / "ModLab_Test.ini.modlab-bak").read_bytes() == b"Techniques=A@A.fx\r\n"
      and r["backup"])
check("push: ReShade.ini geweigerd", cl.post("/api/reshade/game/push", json={"name": "ReShade.ini",
                                             "content": "Techniques=A@A.fx"}).status_code == 400)
check("push: pad in naam geweigerd", cl.post("/api/reshade/game/push", json={"name": "../x.ini",
                                             "content": "Techniques=A@A.fx"}).status_code == 400)
check("push: geen Techniques geweigerd", cl.post("/api/reshade/game/push", json={"name": "y.ini",
                                                 "content": "hallo"}).status_code == 400)
(C.DATA / "reshade" / "presets").mkdir(parents=True, exist_ok=True)
(C.DATA / "reshade" / "presets" / "p.ini").write_text("Techniques=C@C.fx\n")
r = cl.post("/api/reshade/game/push", json={"name": "Van_ModLab.ini", "path": "presets/p.ini"})
check("push: vanuit ModLab-bestand", r.status_code == 200 and b"C@C.fx" in (game / "Van_ModLab.ini").read_bytes())
check("push: ModLab-pad buiten map geweigerd", cl.post("/api/reshade/game/push", json={"name": "z.ini",
                                                       "path": "../../x"}).status_code == 400)

r = cl.post("/api/reshade/game/depthtest", json={}).json()
dt = (game / "ModLab_DepthTest.ini").read_text()
check("depthtest: geschreven met REVERSED van actieve preset", "IS_REVERSED=0" in dt and r["displaydepth_found"])

r = cl.post("/api/reshade/game/lint", json={"game_preset": "Mijn.ini", "check_files": True}).json()
check("lint endpoint: tegen shaders op de game-pc", r["checked_against"] == "game" and
      any("Ontbreekt.fx" in i["items"] for i in r["issues"]) and not any("qUINT_mxao.fx" in i["items"] and "shadermap" in i["nl"]
                                                                          for i in r["issues"]))
r = cl.post("/api/reshade/game/lint", json={"content": "Techniques=A@A.fx,A@A.fx\n"}).json()
check("lint endpoint: tekst zonder game", r["ok"] is False and r["checked_against"] is None)

cl.post("/api/reshade/game/config", json={"dir": "..\\sub/"})
check("config: '..' gefilterd", cl.get("/api/reshade/game/config").json()["dir"] == "sub")
st = cl.get("/api/reshade/game/status").json()
check("status: andere map zonder ReShade.ini", st["reshade_ini"] is None)
cl.post("/api/reshade/game/config", json={"dir": ""})
# PresetPath absoluut (zo schrijft ReShade het soms) -> toch de actieve preset tonen
ini_now = (game / "ReShade.ini").read_text()
(game / "ReShade.ini").write_text(R.ini_set(ini_now, "GENERAL", {"PresetPath": "C:\\Games\\Forza Horizon 6\\Mijn.ini"}))
st = cl.get("/api/reshade/game/status").json()
check("status: absoluut PresetPath -> actieve preset", st["preset_path"] == "Mijn.ini", st.get("preset_path"))
(game / "ReShade.ini").write_text(R.ini_set(ini_now, "GENERAL", {"PresetPath": "D:\\Elders\\Ander.ini"}))
st = cl.get("/api/reshade/game/status").json()
check("status: preset buiten de map -> pad getoond", st["preset_path"] is None and st["preset_external"] == "D:\\Elders\\Ander.ini")
(game / "ReShade.ini").write_text(ini_now)

print()
print("ALLES OK" if not fails else f"{len(fails)} FOUT(EN): {fails}")
sys.exit(1 if fails else 0)
