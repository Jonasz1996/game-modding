"""Test voor presets en AI-hulp in FH6 Game-instellingen (plugins/fh6_settings_presets.py, plugins/ai_settings.py,
endpoints in plugins/fh6_settings.py en de taak 'settings' in plugins/ai_assistant.py).

    python tests/test_fh6_settings_presets_ai.py

Nep-game-map (MODLAB_GAME_REF) en een nep-Ollama die op de kandidatenlijst antwoordt."""
import json
import os
import re
import socket
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from plugins import ai_settings as AS  # noqa: E402
from plugins import fh6_settings as S  # noqa: E402
from plugins import fh6_settings_info as I  # noqa: E402
from plugins import fh6_settings_presets as PR  # noqa: E402

OK = []


def check(name, cond, extra=""):
    if not cond:
        raise AssertionError(f"{name} {extra}")
    OK.append(name)
    print("OK  ", name)


UC = ('<UserConfig Version="52">\r\n  <settings>\r\n    <ParticleRateScale value="1.000000"/>\r\n'
      '    <HoodFOV value="66.000000"/>\r\n  </settings>\r\n  <selections>\r\n'
      '    <option id="MotionBlurAmount" value="1"/>\r\n    <option id="RTReflectionQuality" value="3"/>\r\n'
      '    <option id="ShadowQuality" value="4"/>\r\n    <option id="CarLOD" value="1"/>\r\n'
      '  </selections>\r\n</UserConfig>')
TOD = ('<TimeOfDay>\n <Time hour="12">\n  <posteffects>\n   <bloom bloomScale="1.0" bloomCutoff="0.8"/>\n'
       '   <lightrays enabled="1" intensity="1.0" lengthScale="1.0"/>\n   <vignette vignettePower="2.0"/>\n'
       '   <contrast value="0.5"/>\n   <desat desaturateAmount="1.0"/>\n  </posteffects>\n </Time>\n'
       ' <Time hour="20">\n  <posteffects>\n   <bloom bloomScale="1.4" bloomCutoff="0.6"/>\n'
       '   <lightrays enabled="1" intensity="0.5" lengthScale="1.0"/>\n   <vignette vignettePower="2.0"/>\n'
       '  </posteffects>\n </Time>\n</TimeOfDay>\n')


def dbfile(name, props):
    rows = "".join(f'    <property id="{k}" value="{v}" />\n' for k, v in props)
    return (f'<DatabaseFile path="">\n  <Data path="{name}.Params" type="X">\n'
            f'   <property id="QualitySettings" type="Y">\n{rows}   </property>\n  </Data>\n</DatabaseFile>\n')


PRES = dbfile("Presentation", [("RainEmissionScale_InteriorDay", "1.0"), ("RainEmissionScale_InteriorNight", "1.0"),
                               ("RainEmissionScale_ExteriorDay", "1.0"), ("DisableWaterOnLensEffects", "false"),
                               ("SimpleWetifyPBR_GlossScale", "2.0")])
CARR = dbfile("CarRendering", [("DisableWindshieldRain", "false"), ("GlossScaleAmount", "0.9")])
GRAIN = dbfile("FilmGrain", [("Enabled", "true"), ("Strength", "0.1")])
LENS = dbfile("LensEffects", [("ChromaticAberrationEnabled", "true"), ("LensDistortionEnabled", "true"),
                              ("StreaksEnabled", "true"), ("FlaresEnabled", "true"), ("Enabled", "true")])


# ---------------------------------------------------------------------------------------------------- pure functies
def test_pure():
    t = AS.terms("Als het regent zijn mijn ruiten te nat")
    check("synoniemen: regen/ruiten -> rain/windshield", {"rain", "windshield", "wet"} <= set(t) and "het" not in t)
    check("getalopmaak volgt het origineel", PR.fmt_number(0.85, "1.0") == "0.85" and PR.fmt_number(2.5, "2.0") == "2.5"
          and PR.fmt_number(0.54, "0.500000") == "0.540000" and PR.fmt_number(2.6, "3") == "3"
          and PR.fmt_number(1.3, "1.0") == "1.3")
    f = {"value": "true", "kind": "bool"}
    check("aan/uit-regel", PR.new_value(f, {"op": "set", "value": False}) == "false"
          and PR.new_value({"value": "True", "kind": "bool"}, {"op": "set", "value": False}) == "False"
          and PR.new_value(f, {"op": "set", "value": True}) is None)
    n = {"value": "3", "kind": "int"}
    check("atmost verlaagt alleen", PR.new_value(n, {"op": "atmost", "value": 2}) == "2"
          and PR.new_value({"value": "1", "kind": "int"}, {"op": "atmost", "value": 2}) is None)
    check("mul blijft binnen het bekende bereik", PR.new_value({"value": "1.8", "kind": "float"},
                                                               {"op": "mul", "value": 1.3}, {"min": 0, "max": 2}) == "2.0")
    try:
        PR.check_rules([{"name": "x;rm", "op": "set", "value": 1}])
        raise AssertionError("ongeldige naam moet geweigerd worden")
    except ValueError:
        pass
    check("eigen regels gecontroleerd", PR.check_rules([{"name": "bloom.bloomScale", "op": "mul", "value": 1.2}])[0]
          == {"name": "bloom.bloomScale", "op": "mul", "value": 1.2, "file": ""})
    for p in PR.PRESETS:
        PR.check_rules(p["rules"])
        assert p["about_nl"] and p["about_en"] and p["nl"] and p["en"], p["id"]
    check("ingebouwde presets geldig, met uitleg NL/EN", len(PR.PRESETS) >= 5
          and {"realistisch", "spektakel"} <= {p["id"] for p in PR.PRESETS})
    cands = [{"ref": "S1", "name": "DisableWindshieldRain", "kind": "bool"},
             {"ref": "S2", "name": "RainEmissionScale_InteriorDay", "kind": "float", "min": 0, "max": 5},
             {"ref": "S3", "name": "Q", "kind": "int", "choices": {"0": "Off", "1": "Low"}}]
    n = AS.normalize({"changes": [{"ref": "S1", "to": "aan"}, {"ref": "s2", "to": 9}, {"ref": "S9", "to": 1},
                                  {"ref": "S3", "to": 7}, {"ref": "S2", "scale": 0.5}]}, cands)
    check("AI-antwoord gecontroleerd (refs, soort, bereik, menu-keuzes)",
          [(c["ref"], c["mode"], c["value"]) for c in n["changes"]] == [("S1", "to", True), ("S2", "to", 5)]
          and len(n["warnings"]) == 3, n)


# ---------------------------------------------------------------------------------------------------- nep-Ollama
FAKE = {"mode": "rain"}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/api/tags":
            return self._send(200, {"models": [{"name": "qwen2.5:7b"}]})
        if self.path == "/api/ps":
            return self._send(200, {"models": []})
        self._send(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        if self.path != "/api/chat":
            return self._send(404, {})
        user = body["messages"][1]["content"]
        FAKE["system"] = body["messages"][0]["content"]
        FAKE["user"] = user
        cands = json.loads(user.split("Candidate settings:\n", 1)[1])
        ref = {c["setting"]: c["ref"] for c in cands}
        ans = {"summary_nl": "Minder regen in de cockpit.", "summary_en": "Less rain in the cockpit.",
               "changes": [{"ref": ref["RainEmissionScale_InteriorDay"], "scale": 0.5,
                            "why_nl": "De helft minder druppels op de ruit overdag.", "why_en": "Half the drops by day."},
                           {"ref": ref["DisableWindshieldRain"], "to": True, "why_nl": "Geen druppels op de voorruit.",
                            "why_en": "No drops on the windshield."},
                           {"ref": "S99", "to": 1, "why_nl": "bestaat niet", "why_en": "does not exist"}]}
        self._send(200, {"message": {"role": "assistant", "content": json.dumps(ans)}})


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BOX = f"http://127.0.0.1:{srv.server_address[1]}"
_s = socket.socket()
_s.bind(("127.0.0.1", 0))
DEAD = f"http://127.0.0.1:{_s.getsockname()[1]}"
_s.close()


# ---------------------------------------------------------------------------------------------------- app
def test_app():
    tmp = Path(tempfile.mkdtemp(prefix="modlab_settings_ai_"))
    game = tmp / "game"
    for d in ("media/Audio", "media/TimeOfDay", "media/Weather", "mediapc/Rendering",
              "Users/test/AppData/Local/ForzaHorizon6/LocalStorage_Shared/ForzaUserConfigSelections"):
        (game / d).mkdir(parents=True)
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    uc = game / "Users/test" / S.USERCONFIG_TAIL
    uc.write_text(UC, newline="")
    (game / "media/TimeOfDay/TimeOfDay.xml").write_text(TOD, newline="")
    for name, txt in (("Presentation", PRES), ("CarRendering", CARR), ("FilmGrain", GRAIN), ("LensEffects", LENS)):
        (game / f"mediapc/Rendering/{name}.xml").write_text(txt, newline="")
    (game / "media/Rendering.zip").write_bytes(b"PK\x03\x04encrypted")
    os.environ.update(MODLAB_DATA=str(tmp / "data"), MODLAB_GAME_REF=str(game), MODLAB_TELEMETRY_PORT="0",
                      MODLAB_TOOL=str(ROOT / "vendor" / "fh6synth"), MODLAB_OLLAMA_URL=DEAD,
                      MODLAB_SETTINGS_IDX_PAUSE="0")
    from fastapi.testclient import TestClient
    import app as modlab
    from plugins import ai_assistant, ai_core
    ai_core.DEFAULT_OLLAMA = DEAD
    ai_assistant.DEFAULT_CFG["ollama"]["url"] = DEAD
    c = TestClient(modlab.app)
    c.put("/api/ai/config", json={"window": {"mode": "always"}, "ollama": {"url": DEAD}})

    # ---- presets: lijst en voorbeeld (schrijft niets)
    pl = c.get("/api/settings/presets").json()["presets"]
    check("presets-lijst", [p["id"] for p in pl][:2] == ["realistisch", "spektakel"] and not pl[0]["own"])
    r = c.post("/api/settings/presets/preview", json={"id": "realistisch"})
    assert r.status_code == 200, r.text
    pv = r.json()
    rows = {(r["file"].split("/")[-1], r["name"], r["old"]): r["new"] for r in pv["rows"]}
    check("realistisch: korrel, lens, gloed en vignet", rows.get(("FilmGrain.xml", "Enabled", "true")) == "false"
          and rows.get(("LensEffects.xml", "ChromaticAberrationEnabled", "true")) == "false"
          and rows.get(("TimeOfDay.xml", "bloom.bloomScale", "1.0")) == "0.85"
          and rows.get(("TimeOfDay.xml", "bloom.bloomScale", "1.4")) == "1.19"
          and rows.get(("TimeOfDay.xml", "vignette.vignettePower", "2.0")) == "2.5", pv["rows"])
    check("realistisch: generieke 'Enabled' alleen in FilmGrain",
          not any(r["file"].endswith("LensEffects.xml") and r["name"] == "Enabled" for r in pv["rows"]))
    st = {r["name"]: r["state"] for r in pv["rules"]}
    check("regelstatus: al goed / niet gevonden", st["MotionBlurAmount"] == "same"
          and st["DisplayWaterOnLens"] == "missing" and st["bloom.bloomScale"] == "changed", st)
    tod = next(r for r in pv["rows"] if r["file"].endswith("TimeOfDay.xml"))
    check("TimeOfDay uit media -> eigen kopie in mediapc", tod["origin"] == "media"
          and tod["target"] == "mediapc/TimeOfDay/TimeOfDay.xml")
    check("voorbeeld schrijft niets", not (game / "mediapc/TimeOfDay/TimeOfDay.xml").exists()
          and "true" in (game / "mediapc/Rendering/FilmGrain.xml").read_text())
    d = c.post("/api/settings/plan/preview", json={"plan": pv["plan"]}).json()
    check("diff per bestand", d["n"] == len(pv["rows"]) and all(f["diff"] for f in d["files"])
          and any(f["new_file"] for f in d["files"]))

    # ---- toepassen: één back-up, eigen kopie, media ongemoeid
    before = {p.name: p.read_bytes() for p in (game / "mediapc/Rendering").iterdir()}
    r = c.post("/api/settings/plan/apply", json={"plan": pv["plan"], "label": "preset Realistisch"})
    check("preset toepassen", r.status_code == 200, r.text)
    ap = r.json()
    check("geschreven + media ongemoeid", (game / "mediapc/TimeOfDay/TimeOfDay.xml").exists()
          and 'bloomScale="1.0"' in (game / "media/TimeOfDay/TimeOfDay.xml").read_text()
          and 'bloomScale="0.85"' in (game / "mediapc/TimeOfDay/TimeOfDay.xml").read_text()
          and 'id="Enabled" value="false"' in (game / "mediapc/Rendering/FilmGrain.xml").read_text())
    bak = next(b for b in c.get("/api/settings/backups").json() if b["id"] == ap["backup"])
    check("één back-up met alle bestanden", "preset Realistisch" in bak["label"] and len(bak["files"]) == 2
          and bak["absent"] == ["mediapc/TimeOfDay/TimeOfDay.xml"], bak)
    mc = c.get("/api/mycopies").json()["items"]
    check("eigen kopie geregistreerd", any(i["kind"] == "preset" and i["id"] == "mediapc/TimeOfDay/TimeOfDay.xml"
                                           for i in mc), mc)
    r = c.post("/api/settings/plan/apply", json={"plan": pv["plan"]})
    check("oud plan (andere sha) geweigerd", r.status_code == 409, r.text)
    pv2 = c.post("/api/settings/presets/preview", json={"id": "realistisch"}).json()
    check("index ververst na schrijven: realistisch nu zonder wijzigingen",
          not [x for x in pv2["rows"] if not x["name"].startswith(("bloom", "lightrays", "vignette"))], pv2["rows"])
    r = c.post("/api/settings/restore", json={"id": ap["backup"]})
    check("herstel zet alles terug", r.status_code == 200 and not (game / "mediapc/TimeOfDay/TimeOfDay.xml").exists()
          and all((game / "mediapc/Rendering" / k).read_bytes() == v for k, v in before.items()), r.text)

    # ---- lichter voor de pc: alleen verlagen
    pv = c.post("/api/settings/presets/preview", json={"id": "lichter"}).json()
    rows = {r["name"]: (r["old"], r["new"]) for r in pv["rows"]}
    check("lichter: verlaagt alleen", rows == {"RTReflectionQuality": ("3", "0"), "ShadowQuality": ("4", "2")}, rows)

    # ---- eigen presets
    r = c.post("/api/settings/presets/own", json={"name": "Mijn regen", "rules": [
        {"name": "RainEmissionScale_InteriorDay", "op": "set", "value": 0.3, "file": "Rendering/Presentation.xml"}]})
    check("eigen preset bewaard", r.status_code == 200 and r.json()["own"], r.text)
    pid = r.json()["id"]
    pv = c.post("/api/settings/presets/preview", json={"id": pid}).json()
    check("eigen preset werkt", [(x["name"], x["new"]) for x in pv["rows"]] == [("RainEmissionScale_InteriorDay", "0.3")])
    check("eigen preset met ongeldige regel geweigerd",
          c.post("/api/settings/presets/own", json={"name": "x y", "rules": [{"name": "a", "op": "rm"}]}).status_code == 400)
    check("eigen preset verwijderen", c.delete(f"/api/settings/presets/own/{pid}").status_code == 200
          and c.delete(f"/api/settings/presets/own/{pid}").status_code == 404)

    # ---- AI-hulp: onbereikbaar -> kandidaten zonder AI
    problem = "als het regent zijn mijn ruiten te nat"
    r = c.post("/api/settings/ai/ask", json={"problem": problem}).json()
    names = [x["name"] for x in r["candidates"]]
    check("AI onbereikbaar: netjes gemeld, kandidaten toch getoond", r.get("unreachable")
          and "RainEmissionScale_InteriorDay" in names and "DisableWindshieldRain" in names, r)
    check("kandidaten: weinig bestanden, de share licht", len({x["fid"] for x in r["candidates"]}) <= AS.MAX_FILES)
    check("te korte vraag geweigerd", c.post("/api/settings/ai/ask", json={"problem": "x"}).status_code == 400)

    # ---- AI-hulp met nep-Ollama
    c.put("/api/ai/config", json={"ollama": {"url": BOX}})
    r = c.post("/api/settings/ai/ask", json={"problem": problem}).json()
    check("AI-taak in de wachtrij", r.get("ok") and r["job"]["id"], r)
    jid = r["job"]["id"]
    end = time.time() + 15
    while time.time() < end:
        res = c.get("/api/settings/ai/result", params={"job": jid}).json()
        if res["job"]["status"] in ("done", "failed"):
            break
        time.sleep(0.1)
    check("AI-taak klaar", res["job"]["status"] == "done", res["job"])
    check("prompt bevat probleem, uitleg en regels", problem in FAKE["user"] and "why_nl" in FAKE["system"]
          and "\"about\"" in FAKE["user"])
    rows = {r["name"]: (r["old"], r["new"]) for r in res["rows"]}
    check("advies: van X naar Y met uitleg", rows == {"RainEmissionScale_InteriorDay": ("1.0", "0.5"),
                                                     "DisableWindshieldRain": ("false", "true")}
          and all(r["why_nl"] and r["why_en"] for r in res["rows"]) and res["advice"]["warnings"], res)
    check("niets geschreven vóór bevestiging", 'value="1.0"' in (game / "mediapc/Rendering/Presentation.xml").read_text())
    r = c.post("/api/settings/plan/apply", json={"plan": res["plan"], "label": "AI: " + problem})
    check("AI-advies toepassen", r.status_code == 200 and r.json()["n"] == 2, r.text)
    txt = (game / "mediapc/Rendering/Presentation.xml").read_text()
    check("waarden toegepast, rest ongemoeid", 'RainEmissionScale_InteriorDay" value="0.5"' in txt
          and 'RainEmissionScale_InteriorNight" value="1.0"' in txt
          and 'DisableWindshieldRain" value="true"' in (game / "mediapc/Rendering/CarRendering.xml").read_text())
    bl = c.get("/api/settings/backups").json()
    check("met back-up", bl[0]["id"] == r.json()["backup"] and bl[0]["label"].startswith("AI: als het regent"))
    check("AI-geschiedenis", c.get("/api/settings/ai/history").json()[0]["id"] == jid)
    c.put("/api/ai/config", json={"plugins": {"settings": {"enabled": False}}})
    check("AI uit voor deze plugin -> 409", c.post("/api/settings/ai/ask", json={"problem": problem}).status_code == 409)
    check("AI-pagina kent de plugin", c.get("/api/ai/config").json()["plugins"]["settings"]["enabled"] is False)


if __name__ == "__main__":
    test_pure()
    test_app()
    print(f"alle {len(OK)} controles geslaagd")
