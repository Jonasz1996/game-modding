"""Test: 'Uit' en 'Installeren' van FH6 Kaart ruimen ook kaartbestanden in mediapc op die ModLab niet bijhoudt
(losse tegels, lege tegelmappen, onbekende kaart-zips, manifestregels zonder zip). Zonder game of Docker:
python tests/test_fh6_map_leftovers.py"""
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from plugins import fh6_map as M
from plugins.fh6_cars import LocalFS

tmp = Path(tempfile.mkdtemp()); game = tmp/"game"
D = "UI/Textures/Data_Bound"
def z(p, names):
    p.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(p, "w") as zz:
        for n in names: zz.writestr(n, b"x"*10)
for s in M.SEASONS: z(game/"media"/D/f"Map_Brio_{s}.zip", ["0-0-0.swatchbin"])
loose = game/"mediapc"/D/"Map_Brio_Summer"; loose.mkdir(parents=True)
(loose/"0-0-0.swatchbin").write_bytes(b"a"); (loose/"3-1-1.swatchbin").write_bytes(b"b")
(game/"mediapc"/D/"Map_Brio_Spring").mkdir()          # lege map
z(game/"mediapc"/D/"Map_Brio_Winter.zip", ["0-0-0.swatchbin"])
MF = ('﻿<?xml version="1.0"?>\r\n<ZipFiles version="1">\r\n'
 '  <Zip version="1" path="game:\\mediapc\\audio\\enginesynth\\iets.zip" priority="80" dirstart="1" dirsize="2" direntries="3" />\r\n'
 '  <Zip version="1" path="game:\\mediapc\\ui\\textures\\data_bound\\map_brio_winter.zip" priority="80" dirstart="1" dirsize="2" direntries="1" />\r\n'
 '  <Zip version="1" path="game:\\mediapc\\ui\\textures\\data_bound\\map_brio_autumn.zip" priority="80" dirstart="1" dirsize="2" direntries="1" />\r\n'
 '</ZipFiles>\r\n')
(game/"zipmanifest.user.xml").write_bytes(MF.encode("utf-8"))

routes = {}
class App:
    def _d(self, path):
        def deco(fn): routes[path] = fn; return fn
        return deco
    get = post = _d
class C: pass
C.DATA = tmp/"data"; C.UPLOAD = tmp/"up"
fs = LocalFS(game); C.game_fs = lambda: fs
backups, forgot = [], []
C.backup_to_game = lambda rels, label: backups.append((rels, label)) or {"id": f"b{len(backups)}"}
C.textures_installed = lambda: {}
C.textures_installed_zips = lambda: {}
C.textures_staged_meta = lambda src: {}
C.textures_uninstall = lambda body: {"files": []}
C.textures_forget = forgot.append
C.textures_read = lambda *a: b""
M.register(App(), C)

info = routes["/api/map/info"]()
print("leftovers in info:", info["parts"]["map"]["leftovers"], "installed:", info["parts"]["map"]["installed"])
assert info["parts"]["map"]["leftovers"] == ["Autumn", "Spring", "Summer", "Winter"]

plan = routes["/api/map/uninstall"]({"what": "map"})
files = [x["target"] for r in plan["results"] for x in r["files"]]
print("dry-run plan:", files)
assert any("Map_Brio_Winter.zip" in f for f in files) and sum("Map_Brio_Summer/" in f for f in files) == 2
assert (loose/"0-0-0.swatchbin").exists(), "dry-run mag niets wissen"

r = routes["/api/map/uninstall"]({"what": "map", "dry_run": False})
print("log:", [l for x in r["results"] for l in x.get("log", [])])
assert not loose.exists() and not (game/"mediapc"/D/"Map_Brio_Spring").exists()
assert not (game/"mediapc"/D/"Map_Brio_Winter.zip").exists()
mf = (game/"zipmanifest.user.xml").read_bytes()
assert mf.startswith(b"\xef\xbb\xbf") and b"enginesynth" in mf and b"map_brio" not in mf and b"\r\n" in mf
assert all((game/"media"/D/f"Map_Brio_{s}.zip").exists() for s in M.SEASONS), "media/ blijft"
print("backups:", backups); print("forgot:", forgot)
assert len(backups) == 1 and "zipmanifest.user.xml" in backups[0][0]
assert routes["/api/map/info"]()["parts"]["map"]["leftovers"] == []
r2 = routes["/api/map/uninstall"]({"what": "map", "dry_run": False})
assert not any(x.get("leftovers") for x in r2["results"]), "tweede keer: niets meer"
print("ALLES OK")

# ---- installeren als zip ruimt ook onbekende losse tegels op
(game/"mediapc"/D/"Map_Brio_Spring").mkdir()
p = routes["/api/map/uninstall"]({"what": "map"})
assert any(x["target"].endswith("Map_Brio_Spring/") for r in p["results"] for x in r["files"]), "lege map in plan"
routes["/api/map/uninstall"]({"what": "map", "dry_run": False})
loose.mkdir(); (loose/"0-0-0.swatchbin").write_bytes(b"oud")
st = C.DATA/"textures"/"staged"/"UI/Textures/Data_Bound/Map_Brio_Summer"; st.mkdir(parents=True)
(st/"0-0-0.swatchbin").write_bytes(b"NIEUW")
C.textures_staged_meta = lambda src: {"0-0-0.swatchbin": {}} if "Summer" in src else {}
r = routes["/api/map/install"]({"what": "map", "seasons": ["Summer"], "dry_run": False})
print("install log:", r["results"][0]["log"])
assert not loose.exists()
zz = zipfile.ZipFile(game/"mediapc"/D/"Map_Brio_Summer.zip"); assert zz.read("0-0-0.swatchbin") == b"NIEUW"
assert b"map_brio_summer.zip" in (game/"zipmanifest.user.xml").read_bytes()
i = routes["/api/map/info"]()["parts"]["map"]; print(i); assert i["leftovers"] == [] and i["installed"] == ["Summer"]
r = routes["/api/map/uninstall"]({"what": "map", "dry_run": False})
assert not (game/"mediapc"/D/"Map_Brio_Summer.zip").exists() and b"map_brio" not in (game/"zipmanifest.user.xml").read_bytes()
print("INSTALL OK")

# ---- testknoppen: test 1 = originele tegels byte voor byte, test 2 = opnieuw gecodeerd zonder stijl
routes["/api/map/uninstall"]({"what": "map", "dry_run": False})
r = routes["/api/map/install"]({"what": "map", "test": "original", "dry_run": False})
for s in M.SEASONS:
    a = zipfile.ZipFile(game/"media"/D/f"Map_Brio_{s}.zip"); b = zipfile.ZipFile(game/"mediapc"/D/f"Map_Brio_{s}.zip")
    assert [(i.filename, a.read(i)) for i in a.infolist()] == [(i.filename, b.read(i)) for i in b.infolist()], s
i = routes["/api/map/info"]()["parts"]["map"]
assert set(i["installed_as"].values()) == {"test-original"}, i
calls = []
real_parse, real_rebuild, real_decode = M.T.parse, M.T.rebuild, M.T.decode
M.T.parse = lambda d: {"editable": True}
M.T.decode = lambda d, info: "IMG"
M.T.rebuild = lambda d, img, info: calls.append(d) or b"RE:" + d
try:
    r = routes["/api/map/install"]({"what": "map", "test": "reencode", "dry_run": False})
finally:
    M.T.parse, M.T.rebuild, M.T.decode = real_parse, real_rebuild, real_decode
assert len(calls) == 4
assert zipfile.ZipFile(game/"mediapc"/D/"Map_Brio_Summer.zip").read("0-0-0.swatchbin") == b"RE:" + b"x"*10
assert any("TEST 2" in l for l in r["results"][0]["log"])
assert set(routes["/api/map/info"]()["parts"]["map"]["installed_as"].values()) == {"test-reencode"}
routes["/api/map/uninstall"]({"what": "map", "dry_run": False})
assert not list((game/"mediapc"/D).glob("Map_Brio_*")) and b"map_brio" not in (game/"zipmanifest.user.xml").read_bytes()
print("TESTKNOPPEN OK")
