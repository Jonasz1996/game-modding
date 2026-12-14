"""Test voor de AI-assistent zonder echte AI: python tests/test_ai_assistant.py

Start een nep-Ollama/nep-worker/nep-cloud (http.server op 127.0.0.1) en controleert: sleutel versleuteld en nooit
teruggegeven (alleen laatste 4), 'AI niet bereikbaar' snel en zonder vastlopen, wachtrij + GPU-venster (pauze,
uren, 'nu uitvoeren'), ReShade-generator (nieuw en bewerken, kleine shader-set, grenzen, presetcontrole, diff,
origineel onaangeroerd, opslaan als kopie zonder overschrijven), audio-voorstel (rollen, mix begrensd, sessie
onaangeroerd), opschalen via de worker, cloud-aanroep met sleutel in de header (en niet in foutmeldingen),
de haak voor FH6 Textures en het herstarten van de wachtrij."""
import hashlib
import io
import json
import os
import socket
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
    os.environ.pop(k, None)
os.environ.pop("MODLAB_SECRET_KEY", None)


def _skip_if_missing(mods, pip_names):
    """Ontbreken afhankelijkheden (bv. buiten de juiste container), dan overslaan met een duidelijke melding."""
    import importlib.util
    missing = [pip_names.get(m, m) for m in mods if importlib.util.find_spec(m) is None]
    if missing:
        print(f"OVERGESLAGEN {Path(__file__).name}: ontbrekende afhankelijkheden: {', '.join(missing)}\n"
              f"  installeer met: pip install {' '.join(missing)}  (of draai de test in de ModLab-image)")
        sys.exit(0)


_skip_if_missing(["fastapi", "httpx", "PIL", "requests", "cryptography", "multipart"],
                 {"PIL": "pillow", "multipart": "python-multipart"})

from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from plugins import ai_assistant, ai_core as A, ai_reshade  # noqa: E402

fails = []


def check(name, cond, extra=""):
    print(("OK   " if cond else "FOUT ") + name + (f"  ({extra})" if extra and not cond else ""))
    if not cond:
        fails.append(name)


# ---------------------------------------------------------------- nep-AI-server
FAKE = {"chat": "{}", "seen": [], "cloud_status": 200, "vram": 6000, "oom": False}
KEY = "sk-test-ABCDEFGHIJ1234567890wxyz"  # gitleaks:allow (nep-sleutel voor de test)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json", headers=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        FAKE["seen"].append(("GET", self.path, dict(self.headers)))
        if self.path == "/api/tags":
            return self._send(200, {"models": [{"name": "qwen2.5:7b"}, {"name": "llama3.1:8b"}]})
        if self.path == "/api/ps":
            return self._send(200, {"models": [{"name": "llama3.1:8b", "size_vram": 5 << 30},
                                               {"name": "aiverslag-model:7b", "size_vram": 4 << 30}]})
        if self.path == "/health":
            return self._send(200, {"ok": True, "model": "RealESRGAN_x4plus.pth", "device": "cuda", "loaded": False,
                                    "vram_free_mb": FAKE["vram"], "vram_total_mb": 7800})
        if self.path == "/models":
            return self._send(200, {"models": ["RealESRGAN_x4plus.pth"], "current": "RealESRGAN_x4plus.pth"})
        if self.path == "/v1/models":
            return self._send(FAKE["cloud_status"], {"data": []})
        self._send(404, {})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n)
        FAKE["seen"].append(("POST", self.path, dict(self.headers)))
        if self.path == "/api/chat":
            FAKE["last_chat"] = json.loads(body)
            if FAKE.get("delay"):
                time.sleep(FAKE["delay"])
            if FAKE.get("thinking"):  # denkmodel dat het antwoord in 'thinking' zet
                return self._send(200, {"message": {"role": "assistant", "content": "", "thinking": FAKE["chat"]}})
            return self._send(200, {"message": {"role": "assistant", "content": FAKE["chat"]}})
        if self.path == "/api/generate":
            FAKE.setdefault("unloaded", []).append(json.loads(body)["model"])
            return self._send(200, {"done": True})
        if self.path == "/unload":
            return self._send(200, {"loaded": False})
        if self.path == "/v1/messages":
            if FAKE["cloud_status"] != 200:  # foutmelding die de sleutel terugstuurt
                return self._send(401, {"error": "bad key " + self.headers.get("x-api-key", "")})
            return self._send(200, {"content": [{"type": "text", "text": FAKE["chat"]}]})
        if self.path == "/audio/clean":
            FAKE["audio_calls"] = FAKE.get("audio_calls", 0) + 1
            if FAKE.get("audio404"):
                return self._send(404, {"detail": "Not Found"})
            if FAKE["oom"]:
                return self._send(503, {"detail": "CUDA out of memory"})
            from email.parser import BytesParser
            from email.policy import default
            msg = BytesParser(policy=default).parsebytes(
                b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + body)
            form = {p.get_param("name", header="content-disposition"): p.get_payload(decode=True)
                    for p in msg.iter_parts()}
            FAKE["audio_form"] = {k: (v if k == "audio" else v.decode()) for k, v in form.items()}
            return self._send(200, b"CLEAN" + form["audio"], "audio/wav",
                              {"X-Steps": json.dumps(["stemmen eruit (htdemucs)", "ruis eruit 0.5"])})
        if self.path == "/upscale" and FAKE["oom"]:
            return self._send(503, {"detail": "CUDA out of memory: te weinig vrij VRAM"})
        if self.path == "/upscale":
            from email.parser import BytesParser
            from email.policy import default
            msg = BytesParser(policy=default).parsebytes(
                b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + body)
            img, scale = None, 2
            for part in msg.iter_parts():
                name = part.get_param("name", header="content-disposition")
                if name == "image":
                    img = Image.open(io.BytesIO(part.get_payload(decode=True)))
                elif name == "scale":
                    scale = int(part.get_payload(decode=True))
            out = img.resize((img.width * scale, img.height * scale))
            b = io.BytesIO()
            out.save(b, "PNG")
            return self._send(200, b.getvalue(), "image/png")
        self._send(404, {})


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
srv.handle_error = lambda *a: None  # afgebroken verbinding bij de time-outtest
threading.Thread(target=srv.serve_forever, daemon=True).start()
BOX = f"http://127.0.0.1:{srv.server_address[1]}"
s = socket.socket()
s.bind(("127.0.0.1", 0))
DEAD = f"http://127.0.0.1:{s.getsockname()[1]}"  # poort die niemand bedient
s.close()

# ---------------------------------------------------------------- app
tmp = Path(tempfile.mkdtemp())
os.environ["MODLAB_OLLAMA_URL"] = DEAD
A.DEFAULT_OLLAMA = DEAD
ai_assistant.DEFAULT_CFG["ollama"]["url"] = DEAD
ai_assistant.DEFAULT_CFG["worker"]["url"] = ""
(tmp / "reshade").mkdir()
(tmp / "audio-workbench").mkdir()
session = {"saved": 1, "data": {"recs": [
    {"path": str(tmp / "uploads/a/r8_onboard.wav"), "label": "R8 V10 onboard", "origin": {"kind": "youtube", "title": "R8 onboard"}},
    {"path": str(tmp / "uploads/b/r8_idle.wav"), "label": "R8 cold start", "origin": {"kind": "freesound"}}]}}
(tmp / "audio-workbench" / "session.json").write_text(json.dumps(session))
sess_hash = hashlib.sha256((tmp / "audio-workbench" / "session.json").read_bytes()).hexdigest()


class Ctx:
    DATA = tmp

    def safe_path(self, p, must_be_dir=False, base=None):  # zoals app.py
        q = Path(p).resolve()
        try:
            q.relative_to(Path(base or tmp).resolve())
        except ValueError:
            raise HTTPException(400, "pad moet onder de datamap liggen")
        if not q.is_file():
            raise HTTPException(400, "geen bestand")
        return str(q)


C = Ctx()
app = FastAPI()
ai_assistant.register(app, C)
c = TestClient(app)
check("standaard GPU-venster: altijd (verse installatie)",
      c.get("/api/ai/config").json()["window"] == {"mode": "always", "start": "01:00", "end": "17:00",
                                                     "minutes": "15-20,35-45", "paused": False})
c.put("/api/ai/config", json={"window": {"mode": "always"}})


def wait_job(jid, until=("done", "failed", "cancelled"), t=10):
    end = time.time() + t
    while time.time() < end:
        j = c.get(f"/api/ai/queue/{jid}").json()
        if j["status"] in until:
            return j
        time.sleep(0.1)
    return j


# ---------------------------------------------------------------- 1. onbereikbaar: snel en netjes
t0 = time.time()
st = c.get("/api/ai/status?fresh=1").json()
check("status als de AI-server uit staat: snel (< 2,5 s)", time.time() - t0 < 2.5, f"{time.time() - t0:.1f}s")
check("status: Ollama niet bereikbaar", st["ollama"]["reachable"] is False and st["ollama"]["ok"] is False)
r = c.post("/api/ai/reshade/generate", json={"description": "warm en scherp"}).json()
check("genereren zonder AI: 'AI niet bereikbaar' i.p.v. vastlopen", r["ok"] is False and r["unreachable"]
      and "niet bereikbaar" in r["msg_nl"] and "not reachable" in r["msg_en"])
r = c.post("/api/ai/reshade/generate", json={"description": "warm en scherp", "wait": True}).json()
j = wait_job(r["job"]["id"], until=("waiting",))
check("met 'in wachtrij': taak wacht op de AI", j["status"] == "waiting" and j["reason"] == "AI niet bereikbaar", j)
c.post(f"/api/ai/queue/{j['id']}/cancel")
check("annuleren", c.get(f"/api/ai/queue/{j['id']}").json()["status"] == "cancelled")
check("Ollama-info zonder AI", c.get("/api/ai/ollama").json() == {"reachable": False, "models": [], "loaded": []})

# ---------------------------------------------------------------- 2. sleutel
r = c.post("/api/ai/key", json={"key": KEY}).json()
check("sleutel: alleen laatste 4 terug", r == {"key_set": True, "key_last4": "…wxyz"})
cfg_txt = (tmp / "ai" / "config.json").read_text()
check("sleutel versleuteld op schijf", KEY not in cfg_txt and "key_enc" in cfg_txt)
check("secret.key met rechten 600", oct((tmp / "ai" / "secret.key").stat().st_mode & 0o777) == "0o600")
cfg = c.get("/api/ai/config").json()
check("config-API geeft geen sleutel", KEY not in json.dumps(cfg) and "key_enc" not in cfg["cloud"]
      and cfg["cloud"]["key_last4"] == "…wxyz")
check("status geeft geen sleutel", KEY not in json.dumps(c.get("/api/ai/status").json()))
check("ongeldige sleutel geweigerd", c.post("/api/ai/key", json={"key": "a b"}).status_code == 400)

# ---------------------------------------------------------------- 3. Ollama aan
cfg = c.put("/api/ai/config", json={"ollama": {"url": BOX}, "worker": {"url": BOX}}).json()
check("adres opgeslagen", cfg["ollama"]["url"] == BOX)
check("fout adres geweigerd", c.put("/api/ai/config", json={"ollama": {"url": "file:///etc"}}).status_code == 400)
st = c.get("/api/ai/status?fresh=1").json()
check("status: Ollama + worker bereikbaar", st["ollama"]["ok"] and st["worker"]["ok"] and len(st["ollama"]["models"]) == 2)
info = c.get("/api/ai/ollama").json()
check("Ollama: modellen en VRAM", info["reachable"] and info["loaded"][0]["name"] == "llama3.1:8b")

# ---------------------------------------------------------------- 4. ReShade nieuw
FAKE["chat"] = json.dumps({
    "name": "Warm Sunset!", "summary_nl": "Warm en scherp.", "summary_en": "Warm and sharp.",
    "effects": [
        {"technique": "Lightroom@qUINT_lightroom.fx", "params": {"LIGHTROOM_GLOBAL_TEMPERATURE": 0.3,
                                                              "LIGHTROOM_GLOBAL_CONTRAST": 5}},
        {"technique": "CAS", "params": {"Sharpening": 0.5, "Bogus": 1}},
        {"technique": "RTGI@qUINT_rtgi.fx", "params": {}},
        {"technique": "Vibrance", "params": {"Vibrance": 0.2}},
        {"technique": "Vignette", "params": {}}, {"technique": "DPX", "params": {}},
        {"technique": "Curves", "params": {}}, {"technique": "Bloom", "params": {}},
        {"technique": "Colourfulness", "params": {}}, {"technique": "Clarity2", "params": {}}]})
r = c.post("/api/ai/reshade/generate", json={"description": "warme zonsondergang, scherp", "max_effects": 6}).json()
j = wait_job(r["job"]["id"])
res = j.get("result") or {}
check("ReShade: taak klaar", j["status"] == "done", j.get("error"))
ini = res.get("ini", "")
techs = ai_reshade.RI.split_list(ai_reshade.RI.ini_sections(ini)[""]["Techniques"])
check("ReShade: max. effecten gerespecteerd", len(techs) == 6, techs)
check("ReShade: onbekend effect (RTGI) eruit", "RTGI" not in ini and any("RTGI" in w for w in res["warnings"]))
check("ReShade: waarde begrensd", "LIGHTROOM_GLOBAL_CONTRAST=1.000000" in ini)
check("ReShade: onbekende parameter eruit", "Bogus" not in ini)
check("ReShade: FH6-diepte-instellingen", "RESHADE_DEPTH_INPUT_IS_REVERSED=1" in ini)
check("ReShade: presetcontrole OK", res["lint"]["ok"] and res["lint"]["techniques"] == 6, res["lint"])
check("ReShade: naam opgeschoond", res["name"] == "Warm_Sunset")
check("ReShade: diff tegen leeg", res["diff"].count("\n+") > 10)
check("ReShade: vaste instructie + catalogus in prompt",
      "ReShade preset designer" in FAKE["last_chat"]["messages"][0]["content"]
      and "qUINT_lightroom" in FAKE["last_chat"]["messages"][0]["content"] and FAKE["last_chat"]["format"] == "json")
check("ReShade: eerste Ollama-model als er geen gekozen is", FAKE["last_chat"]["model"] == "llama3.1:8b")
check("AI-1: num_ctx 8192 meegestuurd", FAKE["last_chat"]["options"]["num_ctx"] == 8192)
check("AI-2: think=false meegestuurd", FAKE["last_chat"]["think"] is False)
check("R2-2: num_predict-limiet meegestuurd", FAKE["last_chat"]["options"]["num_predict"] == 1500)
check("AI-6: kleurregels in de prompt", "NEVER give the three RGB channels the same value"
      in FAKE["last_chat"]["messages"][0]["content"])
info = c.get("/api/ai/ollama").json()
check("AI-4: eigen en andere modellen herkend", [m["own"] for m in info["loaded"]] == [True, False], info["loaded"])
FAKE["unloaded"] = []
r = c.post("/api/ai/ollama/unload", json={}).json()
check("AI-4: unload zonder model ontlaadt alleen ModLab-modellen", r["unloaded"] == ["llama3.1:8b"]
      and FAKE["unloaded"] == ["llama3.1:8b"], (r, FAKE["unloaded"]))

s1 = c.post("/api/ai/reshade/save", json={"job": j["id"]}).json()
s2 = c.post("/api/ai/reshade/save", json={"job": j["id"]}).json()
check("opslaan als kopie in presets/AI", s1["path"] == "presets/AI/Warm_Sunset.ini")
check("tweede keer opslaan overschrijft niet", s2["path"] == "presets/AI/Warm_Sunset_2.ini"
      and (tmp / "reshade" / s1["path"]).read_bytes() == ini.encode())

# ---------------------------------------------------------------- R2-5: GPU bezet door een andere dienst
c.put("/api/ai/config", json={"plugins": {"reshade": {"model": "qwen2.5:7b"}}})  # niet geladen; aiverslag wel
r = c.post("/api/ai/reshade/generate", json={"description": "warmer"}).json()
j = wait_job(r["job"]["id"], until=("waiting", "done", "failed"))
check("R2-5: Ollama-taak wacht als een andere dienst de GPU gebruikt", j["status"] == "waiting"
      and j["reason"] == "GPU in gebruik door een andere dienst (aiverslag-model:7b)", j)
check("R2-5: niets van de andere dienst uitgeladen", "aiverslag-model:7b" not in FAKE.get("unloaded", []))
c.put("/api/ai/config", json={"ollama": {"share": "allow"}})
j = wait_job(j["id"], t=12)
check("R2-5: met 'verdringen toegestaan' draait hij", j["status"] == "done", j)
c.put("/api/ai/config", json={"ollama": {"share": "wait"}})
# ---------------------------------------------------------------- R2-3: modellen niet vergeten
c.put("/api/ai/config", json={"plugins": {"reshade": {"model": "qwen3.5:9b"}}})
c.put("/api/ai/config", json={"plugins": {"reshade": {"model": ""}}})
used = json.loads((tmp / "ai" / "used_models.json").read_text())
check("R2-3: eerder ingesteld model blijft 'eigen'", "qwen3.5:9b" in used and "qwen2.5:7b" in used and "llama3.1:8b" in used, used)
# ---------------------------------------------------------------- R2-2: time-out zichtbaar, niet stil herhalen
FAKE["delay"] = 2
try:
    A.chat({"type": "ollama", "url": BOX, "timeout_s": 1}, "llama3.1:8b", "s", "u")
    check("R2-2: time-out geeft AITimeout", False)
except A.AITimeout as e:
    check("R2-2: time-out geeft AITimeout met uitleg", "antwoordde niet binnen 1 s" in str(e), str(e))
except A.AIUnavailable:
    check("R2-2: time-out geeft AITimeout (niet 'niet bereikbaar')", False)
FAKE["delay"] = 0
check("time-out instelbaar en begrensd", c.put("/api/ai/config", json={"ollama": {"timeout_s": 5}}).status_code == 400
      and c.put("/api/ai/config", json={"ollama": {"timeout_s": 240, "num_predict": 800}}).json()["ollama"]["timeout_s"] == 240)
q3 = A.Queue(tmp / "q3.json", lambda: (True, ""), lambda j: (True, ""),
             {"x": lambda j: (_ for _ in ()).throw(A.AITimeout("Ollama (m) antwoordde niet binnen 9 s"))})
q3.add("x", "x", {})
jj = q3.run_one()
check("R2-2: taak met time-out wordt 'mislukt' met melding, niet stil opnieuw", jj["status"] == "failed"
      and "antwoordde niet binnen" in jj["error"], jj)

# ---------------------------------------------------------------- 5. ReShade bestaande preset aanpassen
bases = c.get("/api/ai/reshade/bases").json()["bases"]
base_id = next(b["id"] for b in bases if b["label"].endswith("FH6_Jonas_Clean.ini"))
orig = ROOT / "reshade" / "fh6" / "FH6_Jonas_Clean.ini"
h0 = hashlib.sha256(orig.read_bytes()).hexdigest()
FAKE["chat"] = json.dumps({"name": "Clean_warmer", "effects": [{"technique": "Vibrance", "params": {"Vibrance": 0.35}},
                                                                {"technique": "LiftGammaGain", "params": {"RGB_Gain": [1.05, 1.0, 0.95]}}],
                           "remove": ["Vignette@Vignette.fx", "ImageSharpening"]})
r = c.post("/api/ai/reshade/generate", json={"description": "iets warmer, minder scherp, geen vignet", "base": base_id}).json()
j = wait_job(r["job"]["id"])
res = j.get("result") or {}
ini = res.get("ini", "")
g = ai_reshade.RI.ini_sections(ini)
tl = ai_reshade.RI.split_list(g[""]["Techniques"])
check("bewerken: klaar", j["status"] == "done", j.get("error"))
check("bewerken: vignet + extra scherper eruit", not any("Vignette" in t or "ImageSharpening" in t for t in tl))
check("bewerken: nieuw effect erbij met standaardwaarden", "LiftGammaGain@LiftGammaGain.fx" in tl
      and g["LiftGammaGain.fx"]["RGB_Gain"].startswith("1.050000") and "RGB_Lift" in g["LiftGammaGain.fx"])
check("bewerken: waarde aangepast", g["Vibrance.fx"]["Vibrance"] == "0.350000")
check("bewerken: andere effecten en waarden blijven", g["qUINT_mxao.fx"]["MXAO_SSAO_AMOUNT"] == "0.850000"
      and "PD80_01B_RT_Correct_Color.fx" in g)
check("bewerken: geen dubbele technieken", res["lint"]["ok"], res["lint"]["issues"])
check("bewerken: diff toont - en +", "-Vibrance=" in res["diff"] and "+Vibrance=0.350000" in res["diff"])
check("bewerken: kopregel met bron", ini.startswith("; ModLab AI-kopie van fh6/FH6_Jonas_Clean.ini"))
check("origineel onaangeroerd", hashlib.sha256(orig.read_bytes()).hexdigest() == h0)
check("basis buiten de map geweigerd", c.get("/api/ai/reshade/base", params={"id": "builtin:../app.py"}).status_code in (400, 404))

# ---------------------------------------------------------------- R2-6: ReShade-kwaliteit
FAKE["chat"] = json.dumps({"name": "warmer", "effects": [
    {"technique": "AdaptiveFog", "params": {"FogColor": [0.9, 0.9, 0.9], "MaxFogFactor": 0.8}},
    {"technique": "Lightroom", "params": {"LIGHTROOM_GLOBAL_TEMPERATURE": 0.2, "LIGHTROOM_GLOBAL_EXPOSURE": 0.0}},
    {"technique": "prod80_01B_RT_Correct_Color@PD80_01B_RT_Correct_Color.fx", "params": {}},
    {"technique": None, "params": {}}],
    "remove": ["Deband", "CMAA_2", "Vignette", "DPX", "Clarity2", "Colors", "AdaptiveSharpen", "ImageSharpening",
               "Colourfulness", "MXAO"]})
r = c.post("/api/ai/reshade/generate", json={"description": "iets warmer", "base": base_id}).json()
j = wait_job(r["job"]["id"])
res = j.get("result") or {}
g = ai_reshade.RI.ini_sections(res.get("ini", ""))
tl = ai_reshade.RI.split_list(g.get("", {}).get("Techniques", ""))
check("R2-6: klaar", j["status"] == "done", j.get("error"))
check("R2-6: 'warmer' laat de mist ongemoeid", g["AdaptiveFog.fx"]["MaxFogFactor"] == "0.220000"
      and g["AdaptiveFog.fx"]["FogColor"] == "0.780000,0.820000,0.870000", g.get("AdaptiveFog.fx"))
check("R2-6: temperatuur wel aangepast", g["qUINT_lightroom.fx"]["LIGHTROOM_GLOBAL_TEMPERATURE"] == "0.200000")
check("R2-6: geen 'onbekend effect' voor effecten uit de basis of None",
      not any("onbekend effect" in w for w in res["warnings"]), res["warnings"])
check("R2-6: ongevraagd schrappen tegengehouden met waarschuwing", len(tl) == 17
      and any("uitzetten zonder dat de beschrijving" in w for w in res["warnings"]), (len(tl), res["warnings"]))
FAKE["chat"] = json.dumps({"name": "zacht", "effects": [{"technique": "Curves", "params": {"Contrast": 0.5}},
                                                         {"technique": "CAS", "params": {"Sharpening": 0.2}}]})
r = c.post("/api/ai/reshade/generate", json={"description": "zachter beeld", "base": base_id}).json()
j = wait_job(r["job"]["id"])
res = j.get("result") or {}
g = ai_reshade.RI.ini_sections(res.get("ini", ""))
check("R2-6: 'zachter' verhoogt het contrast niet", g["Curves.fx"]["Contrast"] == "0.200000"
      and any("zachter" in w for w in res["warnings"]), (g.get("Curves.fx"), res.get("warnings")))
check("R2-6: 'zachter' mag wel minder scherpte", g["CAS.fx"]["Sharpening"] == "0.200000", g.get("CAS.fx"))

# ---------------------------------------------------------------- 6. GPU-venster en wachtrij
c.post("/api/ai/window/pause", json={"paused": True})
r = c.post("/api/ai/reshade/generate", json={"description": "koel en helder"}).json()
j = wait_job(r["job"]["id"], until=("waiting",))
check("gepauzeerd: taak wacht", j["status"] == "waiting" and j["reason"] == "gepauzeerd", j)
c.post(f"/api/ai/queue/{j['id']}/now")
j = wait_job(j["id"])
check("'nu uitvoeren' gaat over het venster", j["status"] == "done", j)
c.post("/api/ai/window/pause", json={"paused": False})
now = time.localtime()
start = f"{(now.tm_hour + 2) % 24:02d}:00"
end = f"{(now.tm_hour + 3) % 24:02d}:00"
c.put("/api/ai/config", json={"window": {"mode": "hours", "start": start, "end": end}})
r = c.post("/api/ai/reshade/generate", json={"description": "koel"}).json()
j = wait_job(r["job"]["id"], until=("waiting",))
check("buiten de uren: taak wacht", j["reason"] == "buiten GPU-venster", j)
check("window_open over middernacht", A.window_open({"mode": "hours", "start": "23:00", "end": "07:00"},
                                                    time.mktime((2026, 12, 13, 2, 0, 0, 0, 0, -1)))[0]
      and not A.window_open({"mode": "hours", "start": "23:00", "end": "07:00"},
                            time.mktime((2026, 12, 13, 12, 0, 0, 0, 0, -1)))[0])
m = now.tm_min
c.put("/api/ai/config", json={"window": {"mode": "minutes", "minutes": f"{(m + 5) % 60}-{(m + 10) % 60 or 60}"}})
st = c.get("/api/ai/status").json()["window"]
check("AI-5: minuten-venster dicht buiten de minuten", st["open"] is False and st["reason"] == "outside", st)
check("AI-5: minuten-venster open binnen de minuten", A.window_open({"mode": "minutes", "minutes": "15-20,35-45"},
      time.mktime((2026, 12, 13, 14, 37, 0, 0, 0, -1)))[0]
      and not A.window_open({"mode": "minutes", "minutes": "15-20,35-45"}, time.mktime((2026, 12, 13, 14, 20, 0, 0, 0, -1)))[0]
      and A.window_open({"mode": "minutes", "minutes": "55-5"}, time.mktime((2026, 12, 13, 14, 2, 0, 0, 0, -1)))[0]
      and A.window_open({"mode": "minutes", "minutes": "45-60"}, time.mktime((2026, 12, 13, 14, 59, 0, 0, 0, -1)))[0])
check("AI-5: fout minutenbereik geweigerd",
      c.put("/api/ai/config", json={"window": {"mode": "minutes", "minutes": "15-70"}}).status_code == 400)
c.put("/api/ai/config", json={"window": {"mode": "always"}})
j = wait_job(j["id"], t=12)
check("venster weer open: taak draait vanzelf", j["status"] == "done", j)
check("fout venster geweigerd", c.put("/api/ai/config", json={"window": {"mode": "hours", "start": "25:00"}}).status_code == 400)

# ---------------------------------------------------------------- 6b. denkmodel + num_ctx instelbaar
c.put("/api/ai/config", json={"ollama": {"num_ctx": 16384}})
FAKE["thinking"] = True
FAKE["chat"] = json.dumps({"name": "Think", "effects": [{"technique": "Lightroom", "params": {"LIGHTROOM_GLOBAL_TEMPERATURE": 0.15}},
                                                         {"technique": "LiftGammaGain", "params": {"RGB_Gain": [1.1, 1.1, 1.1]}}]})
r = c.post("/api/ai/reshade/generate", json={"description": "iets warmer"}).json()
j = wait_job(r["job"]["id"])
FAKE["thinking"] = False
check("AI-2: antwoord in 'thinking' toch gelezen", j["status"] == "done", j.get("error"))
check("AI-1: num_ctx instelbaar", FAKE["last_chat"]["options"]["num_ctx"] == 16384)
check("AI-6: gelijke RGB-kanalen gemeld", any("drie gelijke kanalen" in w for w in j["result"]["warnings"]), j["result"]["warnings"])
check("num_ctx buiten bereik geweigerd", c.put("/api/ai/config", json={"ollama": {"num_ctx": 100}}).status_code == 400)

# ---------------------------------------------------------------- 7. audio
FAKE["chat"] = "Hier is mijn voorstel:\n```json\n" + json.dumps({
    "queries": {"youtube": ["audi r8 v10 exhaust onboard"], "freesound": ["v10 rev"]},
    "assign": [{"part": "Exh", "role": "Acc", "rec": 1, "why": "onboard trekken"},
               {"part": "Exhaust", "role": "Idle", "rec": 2, "why": "koude start"},
               {"part": "Exh", "role": "Dec", "rec": 7}, {"part": "Turbo", "role": "Acc", "rec": 1},
               {"part": "Eng", "role": "Acc", "rec": None}, {"part": "Int", "role": "Idle", "rec": "null"}],
    "mix": {"idle_gain": 20, "acc_db": 1.5, "dec_db": "x"}, "notes_nl": "Klinkt rauw.", "notes_en": "Sounds raw."}) + "\n```"
check("audio: sessie zichtbaar", len(c.get("/api/ai/audio/session").json()["recs"]) == 2)
r = c.post("/api/ai/audio/plan", json={"description": "rauwe V10, rustig stationair", "vehicle": "AUD_R8"}).json()
j = wait_job(r["job"]["id"])
res = j.get("result") or {}
check("audio: klaar (JSON in ```-blok gelezen)", j["status"] == "done", j.get("error"))
check("audio: rollen toegewezen", [(a["part"], a["role"], a["label"]) for a in res["assign"]] ==
      [("Exh", "Acc", "R8 V10 onboard"), ("Exh", "Idle", "R8 cold start")], res.get("assign"))
check("audio: onbestaande opname/onderdeel gemeld", any("opname 7" in w for w in res["warnings"])
      and any("Turbo" in w for w in res["warnings"]))
check("AI-3: rol met rec=null stil weggelaten", not any("None" in w or "null" in w for w in res["warnings"])
      and len(res["assign"]) == 2, res["warnings"])
check("audio: mix begrensd", res["mix"] == {"idle_gain": 8.0, "acc_db": 1.5, "dec_db": -2.0, "peak_db": -1.0}, res["mix"])
check("audio: zoekopdrachten", res["queries"]["youtube"] == ["audi r8 v10 exhaust onboard"])
check("audio: opnames in de prompt", "R8 cold start" in FAKE["last_chat"]["messages"][1]["content"])
check("audio: voorstel als kopie bewaard", c.get(f"/api/ai/audio/plans/{j['id']}").json()["vehicle"] == "AUD_R8"
      and c.get("/api/ai/audio/plans").json()[0]["id"] == j["id"])
check("audio: werksessie onaangeroerd",
      hashlib.sha256((tmp / "audio-workbench" / "session.json").read_bytes()).hexdigest() == sess_hash)

# ---------------------------------------------------------------- R2-1: audio volgt de gekozen auto
session2 = {"saved": 2, "data": {"recs": [
    {"path": str(tmp / "uploads/c/c63.wav"), "label": "C63 AMG onboard", "origin": {"kind": "youtube"}, "vehicle": "MER_C63AMG_12"},
    {"path": str(tmp / "uploads/d/458.wav"), "label": "458 Speciale flyby", "origin": {"kind": "youtube"}, "vehicle": "FER_458Speciale_15"}]}}
(tmp / "audio-workbench" / "session.json").write_text(json.dumps(session2))
FAKE["chat"] = json.dumps({"queries": {"youtube": ["mercedes c63 amg v8 exhaust", "ferrari 458 speciale onboard"]},
                           "assign": [{"part": "Exh", "role": "Acc", "rec": 1}, {"part": "Exh", "role": "Dec", "rec": 2}],
                           "mix": {}, "notes_nl": "Gas loslaten knettert.", "notes_en": "Lift-off crackles."})
r = c.post("/api/ai/audio/plan", json={"description": "schreeuwende V8, knetters bij gas loslaten",
                                       "vehicle": "FER_458Speciale_15"}).json()
j = wait_job(r["job"]["id"])
res = j.get("result") or {}
prompt = FAKE["last_chat"]["messages"][1]["content"]
check("R2-1: autonaam in de prompt", "Ferrari 458 Speciale 2015" in prompt, prompt[:200])
check("R2-1: opname van een andere auto gemarkeerd", '"other_car": true' in prompt)
check("R2-1: opname van de C63 niet toegewezen", [a["label"] for a in res["assign"]] == ["458 Speciale flyby"]
      and any("MER_C63AMG_12" in w for w in res["warnings"]), (res.get("assign"), res.get("warnings")))
check("R2-1: zoekopdracht over een andere auto weggelaten", res["queries"]["youtube"] == ["ferrari 458 speciale onboard"],
      res["queries"])
check("R2-1: woordenlijst gas loslaten = lift-off in de prompt", "gas loslaten" in FAKE["last_chat"]["messages"][0]["content"])
FAKE["chat"] = json.dumps({"queries": {"youtube": ["bmw m3 e46"]}, "assign": [], "mix": {}})
j = wait_job(c.post("/api/ai/audio/plan", json={"description": "rauw", "vehicle": "FER_458Speciale_15"}).json()["job"]["id"])
check("R2-1: zonder passende zoekopdracht een standaardzoekopdracht voor de auto",
      j["result"]["queries"]["youtube"][0] == "Ferrari 458 Speciale exhaust sound onboard", j["result"]["queries"])
(tmp / "audio-workbench" / "session.json").write_text(json.dumps(session))

# ---------------------------------------------------------------- 8. opschalen via de worker
b = io.BytesIO()
Image.new("RGBA", (32, 16), (200, 30, 30, 128)).save(b, "PNG")
FAKE["seen"].clear()
FAKE["unloaded"] = []
r = c.post("/api/ai/textures/upscale", files={"image": ("t.png", b.getvalue(), "image/png")}, data={"scale": "2"}).json()
j = wait_job(r["job"]["id"])
check("opschalen: klaar", j["status"] == "done" and j["result"]["size"] == [64, 32], j)
out = c.get(f"/api/ai/textures/result/{j['id']}.png")
check("opschalen: resultaat-PNG", out.status_code == 200 and Image.open(io.BytesIO(out.content)).size == (64, 32))
check("opschalen: invoer bewaard", c.get(f"/api/ai/textures/result/{j['id']}.png?which=in").status_code == 200)
check("VRAM vrijmaken: alleen het eigen Ollama-model eerst uitgeladen", FAKE["unloaded"][-1:] == ["llama3.1:8b"]
      and "aiverslag-model:7b" not in FAKE["unloaded"], FAKE["unloaded"])
big = io.BytesIO()
Image.new("RGB", (3000, 10)).save(big, "PNG")
check("opschalen: te groot geweigerd",
      c.post("/api/ai/textures/upscale", files={"image": ("x.png", big.getvalue(), "image/png")}).status_code == 400)
# B-2: te weinig vrij VRAM (Ollama van een andere dienst houdt het vast) -> wachten, niet falen
FAKE["vram"], FAKE["unloaded"] = 300, []
r = c.post("/api/ai/textures/upscale", files={"image": ("t.png", b.getvalue(), "image/png")}, data={"scale": "2"}).json()
j = wait_job(r["job"]["id"], until=("waiting", "done", "failed"))
check("B-2: te weinig VRAM -> taak wacht met reden", j["status"] == "waiting" and "te weinig vrij VRAM (300 MB vrij"
      in j["reason"], j)
check("B-2: alleen eigen model uitgeladen, nooit dat van een andere dienst", "aiverslag-model:7b" not in FAKE["unloaded"],
      FAKE["unloaded"])
FAKE["vram"] = 6000
c.post(f"/api/ai/queue/{j['id']}/now")  # wekt de wachtrij; venster stond al open
j = wait_job(j["id"], t=12)
check("B-2: genoeg VRAM -> taak draait vanzelf", j["status"] == "done", j)
FAKE["oom"] = True
r = c.post("/api/ai/textures/upscale", files={"image": ("t.png", b.getvalue(), "image/png")}, data={"scale": "2"}).json()
j = wait_job(r["job"]["id"], until=("waiting", "done", "failed"))
check("B-2: CUDA out of memory van de worker -> wachten i.p.v. mislukt", j["status"] == "waiting"
      and "out of memory" in j["reason"], j)
FAKE["oom"] = False
c.post(f"/api/ai/queue/{j['id']}/cancel")
check("B-2: minimaal vrij VRAM instelbaar", c.put("/api/ai/config", json={"worker": {"min_free_mb": 3000}}).json()
      ["worker"]["min_free_mb"] == 3000 and c.put("/api/ai/config", json={"worker": {"min_free_mb": -1}}).status_code == 400)
wi = c.get("/api/ai/worker").json()
check("worker-beheer: status en modellen", wi["reachable"] and wi["models"] == ["RealESRGAN_x4plus.pth"])
check("worker: VRAM vrijgeven", c.post("/api/ai/worker/unload", json={}).json()["ok"])

# ---------------------------------------------------------------- 8b. opnames opschonen (FH6 Audio: vinkje AI-bewerking)
cut = tmp / "audio-workbench" / "cuts" / "yt_acc.wav"
cut.parent.mkdir(parents=True, exist_ok=True)
cut.write_bytes(b"RIFFfakewav")
cut2 = tmp / "audio-workbench" / "cuts" / "yt_dec.wav"
cut2.write_bytes(b"RIFFdec")
cfg = c.get("/api/ai/config").json()
check("audio_clean: standaard aan, provider worker, stemmen + ruis 0.5",
      cfg["plugins"]["audio_clean"] == {"enabled": True, "provider": "worker", "voice": True, "denoise": 0.5},
      cfg["plugins"].get("audio_clean"))
r = c.post("/api/ai/audio/clean", json={"paths": [str(cut), str(cut2), str(cut)]}).json()
check("audio_clean: taak in de GPU-wachtrij (target worker)", r["ok"] and r["job"]["target"] == "worker"
      and r["job"]["gpu"] is True, r)
j = wait_job(r["job"]["id"])
m = (j.get("result") or {}).get("map") or {}
check("audio_clean: klaar, dubbele paden één keer", j["status"] == "done" and len(m) == 2, j)
outp = Path(m.get(str(cut), "/x"))
check("audio_clean: nieuw bestand in ai/audio-clean, origineel ongewijzigd",
      outp.parent == tmp / "ai" / "audio-clean" and outp.read_bytes() == b"CLEANRIFFfakewav"
      and cut.read_bytes() == b"RIFFfakewav", str(outp))
check("audio_clean: instellingen naar de worker", FAKE["audio_form"]["voice"] == "1"
      and FAKE["audio_form"]["denoise"] == "0.5", FAKE["audio_form"])
check("audio_clean: stappen van de worker in het resultaat", "stemmen eruit (htdemucs)" in j["result"]["steps"][str(cut)])
calls = FAKE["audio_calls"]
r = c.post("/api/ai/audio/clean", json={"paths": [str(cut)]}).json()
check("audio_clean: tweede keer meteen uit de cache (geen worker-aanroep)", r["done"] and r["map"][str(cut)] == str(outp)
      and FAKE["audio_calls"] == calls, r)
r = c.post("/api/ai/audio/clean", json={"paths": [str(cut)], "voice": False, "denoise": 0.8}).json()
j = wait_job(r["job"]["id"])
check("audio_clean: andere instelling = nieuwe kopie", j["status"] == "done" and j["result"]["map"][str(cut)] != str(outp)
      and FAKE["audio_form"]["voice"] == "0", j)
check("audio_clean: pad buiten de datamap geweigerd",
      c.post("/api/ai/audio/clean", json={"paths": ["/etc/passwd"]}).status_code == 400)
(tmp / "x.mp3").write_bytes(b"x")
check("audio_clean: alleen wav/flac", c.post("/api/ai/audio/clean", json={"paths": [str(tmp / "x.mp3")]}).status_code == 400)
check("audio_clean: lege lijst geweigerd", c.post("/api/ai/audio/clean", json={"paths": []}).status_code == 400)
check("audio_clean: ruis buiten 0-1 geweigerd",
      c.post("/api/ai/audio/clean", json={"paths": [str(cut)], "denoise": 2}).status_code == 400)
check("audio_clean: niets aan geweigerd",
      c.post("/api/ai/audio/clean", json={"paths": [str(cut)], "voice": False, "denoise": 0}).status_code == 400)
cut.write_bytes(b"RIFFnieuw!")  # opname gewijzigd -> cache niet meer geldig
FAKE["audio404"] = True
r = c.post("/api/ai/audio/clean", json={"paths": [str(cut)]}).json()
j = wait_job(r["job"]["id"])
check("audio_clean: oude worker (404) -> mislukt met 'bouw de worker opnieuw'", j["status"] == "failed"
      and "opnieuw" in (j.get("error") or ""), j)
FAKE["audio404"] = False
FAKE["oom"] = True
r = c.post("/api/ai/audio/clean", json={"paths": [str(cut)]}).json()
j = wait_job(r["job"]["id"], until=("waiting", "done", "failed"))
check("audio_clean: CUDA out of memory -> wachten", j["status"] == "waiting" and "VRAM" in j["reason"], j)
FAKE["oom"] = False
c.post(f"/api/ai/queue/{j['id']}/now")
j = wait_job(j["id"], t=12)
check("audio_clean: daarna vanzelf klaar", j["status"] == "done", j)
FAKE["vram"] = 300
r = c.post("/api/ai/audio/clean", json={"paths": [str(cut2)], "denoise": 0.3}).json()
j = wait_job(r["job"]["id"], until=("waiting", "done", "failed"))
check("audio_clean: te weinig vrij VRAM -> wacht (andermans modellen niet uitgeladen)", j["status"] == "waiting"
      and "aiverslag-model:7b" not in FAKE.get("unloaded", []), j)
FAKE["vram"] = 6000
c.post(f"/api/ai/queue/{j['id']}/cancel")
cfg = c.put("/api/ai/config", json={"plugins": {"audio_clean": {"voice": False, "denoise": "0.7", "provider": "worker"}}}).json()
check("audio_clean: instellingen opslaan", cfg["plugins"]["audio_clean"]["voice"] is False
      and cfg["plugins"]["audio_clean"]["denoise"] == 0.7)
check("audio_clean: provider ollama geweigerd",
      c.put("/api/ai/config", json={"plugins": {"audio_clean": {"provider": "ollama"}}}).status_code == 400)
c.put("/api/ai/config", json={"plugins": {"audio_clean": {"enabled": False}}})
check("audio_clean: uit -> 409", c.post("/api/ai/audio/clean", json={"paths": [str(cut)]}).status_code == 409)
c.put("/api/ai/config", json={"plugins": {"audio_clean": {"enabled": True, "voice": True, "denoise": 0.5}}})

# ---------------------------------------------------------------- 9. haak voor FH6 Textures
check("haak: worker-adres", C.ai.worker_url() == BOX)
c.post("/api/ai/window/pause", json={"paused": True})
try:
    with C.ai.gpu_gate():
        pass
    check("haak: gepauzeerd -> 503", False)
except HTTPException as e:
    check("haak: gepauzeerd -> 503", e.status_code == 503 and "gepauzeerd" in e.detail)
c.post("/api/ai/window/pause", json={"paused": False})
FAKE["vram"] = 500
try:
    with C.ai.gpu_gate():
        pass
    check("B-2: FH6 Textures-AI met te weinig VRAM -> duidelijke 503", False)
except HTTPException as e:
    check("B-2: FH6 Textures-AI met te weinig VRAM -> duidelijke 503", e.status_code == 503 and "VRAM" in e.detail, e.detail)
FAKE["vram"] = 6000
with C.ai.gpu_gate():
    held = not C.ai.queue.gpu_lock.acquire(blocking=False)
check("haak: GPU-slot bezet tijdens opschalen (zelfde slot als de wachtrij)", held)
c.put("/api/ai/config", json={"plugins": {"textures": {"enabled": False}}})
check("haak: textures-AI uit -> geen worker", C.ai.worker_url() == "")
r = c.post("/api/ai/textures/upscale", files={"image": ("t.png", b.getvalue(), "image/png")})
check("plugin uit -> 409", r.status_code == 409)
c.put("/api/ai/config", json={"plugins": {"textures": {"enabled": True}}})

# ---------------------------------------------------------------- R3-2/R3-9: LLM-vraag voor andere plugins (automatische audiomod)
c.put("/api/ai/config", json={"plugins": {"audio": {"provider": "ollama", "model": "llama3.1:8b"}}})
FAKE["chat"] = '{"ok": 1}'
FAKE["vram"] = 300   # eigen llama-model zit in het VRAM -> worker ziet weinig vrij; geldt niet voor Ollama
try:
    out = C.ai.ask("audio", "sys", "user")
    check("R3-2: Ollama-vraag met eigen geladen model gaat door ondanks lage worker-VRAM", out.strip() == '{"ok": 1}', out)
except HTTPException as e:
    check("R3-2: Ollama-vraag met eigen geladen model gaat door ondanks lage worker-VRAM", False, e.detail)
FAKE["vram"] = 6000
c.put("/api/ai/config", json={"plugins": {"audio": {"model": "qwen2.5:7b"}}})  # niet geladen; andere dienst wel
try:
    C.ai.ask("audio", "sys", "user", wait_s=0)
    check("R3-9: GPU bij andere dienst -> echte reden, niet 'niet bereikbaar'", False)
except HTTPException as e:
    check("R3-9: GPU bij andere dienst -> echte reden, niet 'niet bereikbaar'", e.status_code == 503
          and "andere dienst" in e.detail and "niet bereikbaar" not in e.detail, e.detail)
c.post("/api/ai/window/pause", json={"paused": True})
try:
    C.ai.ask("audio", "sys", "user", wait_s=0)
    check("R3-9: gepauzeerd -> reden 'gepauzeerd'", False)
except HTTPException as e:
    check("R3-9: gepauzeerd -> reden 'gepauzeerd'", "gepauzeerd" in e.detail, e.detail)
c.post("/api/ai/window/pause", json={"paused": False})
# R9-1.12A: bezet -> kort wachten en opnieuw proberen; blijft het bezet: 'AI bezet (na .. s wachten)'
ai_assistant.ASK_POLL_S = 0.2
t0 = time.time()
try:
    C.ai.ask("audio", "sys", "user", wait_s=1)
    check("R9: bezet blijft bezet -> 'AI bezet' na wachten", False)
except HTTPException as e:
    check("R9: bezet blijft bezet -> 'AI bezet' na wachten", e.detail.startswith("AI bezet (na 1 s wachten)")
          and "andere dienst" in e.detail and 0.7 < time.time() - t0 < 5, (e.detail, time.time() - t0))
threading.Timer(0.6, lambda: c.put("/api/ai/config", json={"plugins": {"audio": {"model": "llama3.1:8b"}}})).start()
t0 = time.time()
try:
    out = C.ai.ask("audio", "sys", "user", wait_s=10)
    check("R9: GPU komt vrij tijdens het wachten -> vraag gaat alsnog door", out.strip() == '{"ok": 1}'
          and time.time() - t0 < 5, time.time() - t0)
except HTTPException as e:
    check("R9: GPU komt vrij tijdens het wachten -> vraag gaat alsnog door", False, e.detail)
ai_assistant.ASK_POLL_S = 5
c.put("/api/ai/config", json={"plugins": {"audio": {"model": "llama3.1:8b"}}})

# ---------------------------------------------------------------- 10. cloud
c.put("/api/ai/config", json={"cloud": {"type": "anthropic", "url": BOX, "model": "claude-test"},
                              "plugins": {"reshade": {"provider": "cloud"}}})
FAKE["chat"] = json.dumps({"name": "Cloudy", "effects": [{"technique": "Vibrance", "params": {"Vibrance": 0.1}}]})
FAKE["seen"].clear()
r = c.post("/api/ai/reshade/generate", json={"description": "subtiel"}).json()
j = wait_job(r["job"]["id"])
hdr = next((h for m, p, h in FAKE["seen"] if p == "/v1/messages"), {})
check("cloud: klaar, sleutel in header", j["status"] == "done" and hdr.get("x-api-key") == KEY, j)
check("cloud: geen GPU-taak", j["gpu"] is False)
FAKE["cloud_status"] = 401
r = c.post("/api/ai/reshade/generate", json={"description": "subtiel"}).json()
j = wait_job(r["job"]["id"])
qtxt = (tmp / "ai" / "queue.json").read_text()
check("cloud-fout: sleutel niet in foutmelding of wachtrij", j["status"] == "failed" and KEY not in (j["error"] or "")
      and KEY not in qtxt and "401" in j["error"], j.get("error"))
FAKE["cloud_status"] = 200
c.post("/api/ai/key", json={"key": ""})
check("sleutel wissen", c.get("/api/ai/config").json()["cloud"]["key_set"] is False)
r = c.post("/api/ai/reshade/generate", json={"description": "subtiel"}).json()
check("cloud zonder sleutel: nette melding", r["ok"] is False)
check("verkeerde provider voor textures geweigerd",
      c.put("/api/ai/config", json={"plugins": {"textures": {"provider": "ollama"}}}).status_code == 400)

# ---------------------------------------------------------------- 11. pure helpers
check("extract_json: tekst eromheen", A.extract_json('Zeker! {"a": {"b": "}"}} klaar') == {"a": {"b": "}"}})
try:
    A.extract_json("geen json")
    check("extract_json: fout bij geen JSON", False)
except ValueError:
    check("extract_json: fout bij geen JSON", True)
check("scrub: sk-sleutel gemaskeerd", "ABCDEFGHIJ" not in A.scrub("fout sk-abcdefABCDEFGHIJ"))

# ---------------------------------------------------------------- 12. herstart
qf = tmp / "ai" / "queue.json"
data = json.loads(qf.read_text())
data.append({"id": "aaaaaaaaaaaa", "kind": "reshade", "label": "x", "params": {}, "gpu": True, "target": "ollama",
             "now": False, "status": "running", "reason": "", "created": time.time(), "started": time.time(),
             "finished": None, "result": None, "error": None})
qf.write_text(json.dumps(data))
q2 = A.Queue(qf, lambda: (True, ""), lambda j: (True, ""), {"reshade": lambda j: {}})
check("herstart: lopende taak -> interrupted", q2.get("aaaaaaaaaaaa")["status"] == "interrupted")

print()
print("ALLES OK" if not fails else f"{len(fails)} FOUT(EN): {fails}")
sys.exit(1 if fails else 0)
