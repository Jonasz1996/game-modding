"""Kern van de AI-assistent: sleutelopslag, providers (Ollama / cloud), GPU-venster en wachtrij.

Ontwerpregels:
  * ModLab mag nooit vastlopen als de AI-box (192.168.10.151) uit staat: elke aanroep heeft een korte connect-timeout,
    de bereikbaarheid wordt kort gecachet en taken draaien in een eigen thread, nooit in een HTTP-handler.
  * Een cloud-sleutel staat versleuteld op schijf (Fernet), wordt nooit teruggegeven of gelogd: alleen de laatste
    4 tekens zijn zichtbaar.
  * De GPU wordt gedeeld met gamen: GPU-taken (Ollama, worker) wachten in de wachtrij tot het GPU-venster open is,
    niet gepauzeerd is en de AI-box bereikbaar is. Er draait er altijd maar één tegelijk.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

CONNECT_TIMEOUT = float(os.environ.get("MODLAB_AI_CONNECT_S", "1.5"))
DEFAULT_NUM_CTX = 8192
LLM_TIMEOUT = float(os.environ.get("MODLAB_AI_LLM_S", "180"))
DEFAULT_NUM_PREDICT = 1500
HEALTH_TTL = 10.0

DEFAULT_OLLAMA = os.environ.get("MODLAB_OLLAMA_URL", "http://192.168.10.151:11434")
DEFAULT_WORKER = os.environ.get("MODLAB_AI_WORKER_URL", "") or os.environ.get("MODLAB_UPSCALE_URL", "")

PLUGINS = ("reshade", "audio", "textures", "audio_clean", "settings")
URL_RE = re.compile(r"https?://[A-Za-z0-9._:\[\]-]+(/[A-Za-z0-9._/-]*)?")


class AIUnavailable(Exception):
    """De gekozen AI (Ollama, cloud of worker) is nu niet bereikbaar."""


class AITimeout(RuntimeError):
    """De AI is bereikbaar maar antwoordde niet op tijd: de taak mislukt zichtbaar (niet stil herhalen)."""


class AIBusy(Exception):
    """De AI is bereikbaar maar kan nu niet (bv. te weinig vrij VRAM): de taak gaat terug in de wachtrij."""


# ------------------------------------------------------------------ sleutelopslag
class SecretBox:
    """Versleutelt kleine geheimen (API-sleutels) met Fernet.

    De sleutel komt uit MODLAB_SECRET_KEY (aanbevolen: in .env, dan is een kopie van de datamap alleen niet genoeg)
    of uit <data>/ai/secret.key (aangemaakt met rechten 600)."""

    def __init__(self, folder: Path):
        from cryptography.fernet import Fernet
        env = os.environ.get("MODLAB_SECRET_KEY", "").strip()
        self.source = "env" if env else "file"
        if env:
            try:
                self._f = Fernet(env.encode())
                return
            except ValueError:  # ongeldige sleutel: niet crashen, terugvallen op het bestand
                self.source = "file (MODLAB_SECRET_KEY ongeldig)"
        f = folder / "secret.key"
        if not f.is_file():
            folder.mkdir(parents=True, exist_ok=True)
            fd = os.open(str(f), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(Fernet.generate_key())
        key = f.read_bytes().strip()
        self._f = Fernet(key)

    def enc(self, plain: str) -> str:
        return self._f.encrypt(plain.encode()).decode()

    def dec(self, token: str) -> str:
        from cryptography.fernet import InvalidToken
        try:
            return self._f.decrypt(token.encode()).decode()
        except (InvalidToken, ValueError):
            return ""


def last4(s: str) -> str:
    return ("…" + s[-4:]) if s else ""


def scrub(msg: str, *secrets: str) -> str:
    """Haal geheimen uit een foutmelding (voor het geval een server de sleutel terugstuurt)."""
    msg = str(msg)
    for s in secrets:
        if s and len(s) >= 6:
            msg = msg.replace(s, "***")
    return re.sub(r"(sk-[A-Za-z0-9_-]{6})[A-Za-z0-9_-]+", r"\1***", msg)


# ------------------------------------------------------------------ JSON uit een modelantwoord
def extract_json(text: str):
    """Eerste JSON-object uit een antwoord (ook als het model er tekst of ```json omheen zet)."""
    text = (text or "").strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if m:
        try:
            return json.loads(m.group(1))
        except ValueError:
            pass
    start = text.find("{")
    while start >= 0:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                esc = (ch == "\\" and not esc)
                if ch == '"' and not esc:
                    in_str = False
                if ch != "\\":
                    esc = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except ValueError:
                        break
        start = text.find("{", start + 1)
    raise ValueError("het model gaf geen geldige JSON terug")


# ------------------------------------------------------------------ GPU-venster
def _hm(s: str) -> int:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", (s or "").strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ValueError("tijd als UU:MM")
    return int(m.group(1)) * 60 + int(m.group(2))


def parse_minutes(spec: str) -> list[tuple[int, int]]:
    """'15-20,35-45' -> [(15, 20), (35, 45)]: minuten van elk uur, einde niet inbegrepen (60 = tot het volle uur).
    Een bereik mag over het volle uur lopen: '55-5'."""
    out = []
    for part in (spec or "").replace(" ", "").split(","):
        if not part:
            continue
        m = re.fullmatch(r"(\d{1,2})-(\d{1,2})", part)
        if not m:
            raise ValueError("minuten als 15-20,35-45")
        a, b = int(m.group(1)), int(m.group(2))
        if a > 59 or b > 60 or a == b:
            raise ValueError("minuten tussen 0 en 60, begin en einde verschillend")
        out.append((a, b))
    if not out:
        raise ValueError("geef minstens één bereik, bv. 15-20")
    return out


def window_open(win: dict, now: float | None = None) -> tuple[bool, str]:
    """(open?, reden). win = {mode: always|hours|minutes|never, start: 'UU:MM', end: 'UU:MM', minutes: '15-20,35-45',
    paused: bool}. 'hours' mag over middernacht lopen (bv. 01:00-17:00 of 23:00-07:00); 'minutes' geldt elk uur
    (gedeelde GPU met vaste tijdsloten per dienst)."""
    win = win or {}
    if win.get("paused"):
        return False, "paused"
    mode = win.get("mode", "always")
    if mode == "never":
        return False, "never"
    t = time.localtime(now if now is not None else time.time())
    if mode == "minutes":
        try:
            slots = parse_minutes(win.get("minutes", ""))
        except ValueError:
            return False, "outside"
        m = t.tm_min
        inside = any((a <= m < b) if a < b else (m >= a or m < b) for a, b in slots)
        return (True, "") if inside else (False, "outside")
    if mode != "hours":
        return True, ""
    cur = t.tm_hour * 60 + t.tm_min
    try:
        a, b = _hm(win.get("start", "00:00")), _hm(win.get("end", "23:59"))
    except ValueError:
        return True, ""
    inside = (a <= cur < b) if a <= b else (cur >= a or cur < b)
    return (True, "") if inside else (False, "outside")


# ------------------------------------------------------------------ HTTP
def _req():
    import requests
    return requests


def http_json(method, url, *, timeout=None, **kw):
    """HTTP met korte connect-timeout. Gooit AIUnavailable als de host niet antwoordt."""
    rq = _req()
    read_s = timeout or 10
    try:
        r = rq.request(method, url, timeout=(CONNECT_TIMEOUT, read_s), **kw)
    except rq.ReadTimeout:  # wel verbonden, maar geen antwoord op tijd: geen 'niet bereikbaar'
        raise AITimeout(f"geen antwoord binnen {int(read_s)} s") from None
    except (rq.ConnectionError, rq.Timeout) as e:
        raise AIUnavailable(f"{type(e).__name__}") from None
    return r


class Health:
    """Kort gecachete bereikbaarheid per adres, zodat pagina's niet telkens 2,5 s wachten."""

    def __init__(self):
        self._c, self._lock = {}, threading.Lock()

    def get(self, key, fn, fresh=False):
        with self._lock:
            hit = self._c.get(key)
        if hit and not fresh and time.time() - hit[0] < HEALTH_TTL:
            return hit[1]
        try:
            val = fn()
        except AIUnavailable:
            val = {"ok": False, "reachable": False}
        except Exception as e:  # nooit een pagina laten crashen op een statuscheck
            val = {"ok": False, "reachable": False, "error": f"{type(e).__name__}"}
        with self._lock:
            self._c[key] = (time.time(), val)
        return val

    def forget(self, key=None):
        with self._lock:
            if key is None:
                self._c.clear()
            else:
                self._c.pop(key, None)


# ------------------------------------------------------------------ providers
def ollama_health(url):
    r = http_json("GET", url.rstrip("/") + "/api/tags", timeout=5)
    if r.status_code != 200:
        return {"ok": False, "reachable": True, "status": r.status_code}
    models = [m.get("name") for m in (r.json().get("models") or []) if m.get("name")]
    return {"ok": True, "reachable": True, "models": sorted(models)}


def ollama_ps(url):
    r = http_json("GET", url.rstrip("/") + "/api/ps", timeout=5)
    if r.status_code != 200:
        return []
    return [{"name": m.get("name"), "vram": m.get("size_vram"), "until": m.get("expires_at")}
            for m in (r.json().get("models") or [])]


def ollama_unload(url, model):
    r = http_json("POST", url.rstrip("/") + "/api/generate", json={"model": model, "keep_alive": 0}, timeout=30)
    return r.status_code == 200


def ollama_pull(url, model):
    r = http_json("POST", url.rstrip("/") + "/api/pull", json={"model": model, "stream": False}, timeout=3600)
    if r.status_code != 200:
        raise RuntimeError(f"Ollama gaf {r.status_code}: {r.text[:200]}")
    return r.json()


def chat(provider: dict, model: str, system: str, user: str, *, key: str = "", want_json=True,
         temperature=0.3, max_tokens=2500) -> str:
    """Eén chatbeurt. provider = {type: ollama|openai|anthropic, url}. Geeft de tekst van het antwoord."""
    typ = provider.get("type", "ollama")
    url = (provider.get("url") or "").rstrip("/")
    if not model:
        raise ValueError("geen model gekozen")
    if typ == "ollama":
        # num_ctx: Ollama knipt anders af op 2048 tokens (dan valt het JSON-schema weg);
        # think: false: denkmodellen (qwen3.x) zetten hun antwoord anders in message.thinking
        # num_predict: bovengrens op de antwoordlengte, zodat een taak niet minutenlang blijft doorschrijven
        body = {"model": model, "stream": False, "keep_alive": provider.get("keep_alive", "5m"), "think": False,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "options": {"temperature": temperature,
                            "num_ctx": int(provider.get("num_ctx") or DEFAULT_NUM_CTX),
                            "num_predict": int(provider.get("num_predict") or DEFAULT_NUM_PREDICT)}}
        if want_json:
            body["format"] = "json"
        tmo = float(provider.get("timeout_s") or LLM_TIMEOUT)
        try:
            r = http_json("POST", url + "/api/chat", json=body, timeout=tmo)
            if r.status_code == 400 and "think" in r.text.lower():  # oudere Ollama of model zonder denkmodus
                body.pop("think", None)
                r = http_json("POST", url + "/api/chat", json=body, timeout=tmo)
        except AITimeout:
            raise AITimeout(f"Ollama ({model}) antwoordde niet binnen {int(tmo)} s; de taak is afgebroken. "
                            "Probeer een kleiner model, of verhoog de time-out op de AI-pagina.") from None
        if r.status_code != 200:
            raise RuntimeError(f"Ollama gaf {r.status_code}: {r.text[:200]}")
        msg = r.json().get("message") or {}
        return msg.get("content") or msg.get("thinking") or ""
    if not key:
        raise ValueError("geen API-sleutel ingesteld voor de cloud-provider")
    if typ == "anthropic":
        r = http_json("POST", (url or "https://api.anthropic.com") + "/v1/messages",
                      headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                      json={"model": model, "max_tokens": max_tokens, "temperature": temperature, "system": system,
                            "messages": [{"role": "user", "content": user}]}, timeout=LLM_TIMEOUT)
        if r.status_code != 200:
            raise RuntimeError(scrub(f"cloud gaf {r.status_code}: {r.text[:200]}", key))
        return "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
    if typ == "openai":
        body = {"model": model, "temperature": temperature, "max_tokens": max_tokens,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if want_json:
            body["response_format"] = {"type": "json_object"}
        r = http_json("POST", (url or "https://api.openai.com/v1") + "/chat/completions",
                      headers={"Authorization": f"Bearer {key}"}, json=body, timeout=LLM_TIMEOUT)
        if r.status_code != 200:
            raise RuntimeError(scrub(f"cloud gaf {r.status_code}: {r.text[:200]}", key))
        return r.json()["choices"][0]["message"]["content"]
    raise ValueError(f"onbekend providertype {typ}")


def cloud_health(provider: dict, key: str):
    if not key:
        return {"ok": False, "reachable": None, "configured": False}
    typ, url = provider.get("type"), (provider.get("url") or "").rstrip("/")
    if typ == "anthropic":
        r = http_json("GET", (url or "https://api.anthropic.com") + "/v1/models",
                      headers={"x-api-key": key, "anthropic-version": "2023-06-01"}, timeout=8)
    else:
        r = http_json("GET", (url or "https://api.openai.com/v1") + "/models",
                      headers={"Authorization": f"Bearer {key}"}, timeout=8)
    return {"ok": r.status_code == 200, "reachable": True, "configured": True, "status": r.status_code}


def worker_headers():
    """Optionele sleutel voor een worker die met AI_WORKER_TOKEN draait (publieke image). Alleen naar de worker."""
    t = os.environ.get("MODLAB_AI_WORKER_TOKEN", "").strip()
    return {"Authorization": "Bearer " + t} if t else {}


def worker_health(url):
    r = http_json("GET", url.rstrip("/") + "/health", timeout=5, headers=worker_headers())
    info = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    return {"ok": r.status_code == 200 and bool(info.get("ok", True)), "reachable": True, "info": info}


# ------------------------------------------------------------------ wachtrij
class Queue:
    """Eenvoudige wachtrij met één uitvoerder. Taken: {id, kind, label, gpu, status, ...}.

    status: queued -> waiting (venster dicht / AI niet bereikbaar) -> running -> done | failed | cancelled.
    Een taak met gpu=True draait alleen als het GPU-venster open is (of 'now' is gezet) en de host bereikbaar is.
    De toestand staat in <data>/ai/queue.json zodat de lijst een herstart overleeft (lopende taken -> interrupted)."""

    MAX_WAIT = float(os.environ.get("MODLAB_AI_MAX_WAIT_S", str(12 * 3600)))
    POLL = 5.0

    def __init__(self, file: Path, window_fn, ready_fn, handlers: dict):
        self.file, self.window_fn, self.ready_fn, self.handlers = file, window_fn, ready_fn, handlers
        self.lock = threading.RLock()
        self.gpu_lock = threading.Lock()     # ook gebruikt door fh6_textures (AI-opschaling)
        self.wake = threading.Event()
        self.jobs = []
        self._load()
        self._t = None

    # opslag
    def _load(self):
        try:
            self.jobs = json.loads(self.file.read_text())
        except (OSError, ValueError):
            self.jobs = []
        for j in self.jobs:
            if j.get("status") in ("queued", "waiting", "running"):
                j["status"], j["error"] = "interrupted", "ModLab is herstart; start de taak opnieuw."

    def _save(self):
        with self.lock:
            keep = self.jobs[-200:]
            tmp = self.file.with_suffix(".part")
            tmp.write_text(json.dumps(keep, indent=1))
            tmp.replace(self.file)
            self.jobs = keep

    def start(self):
        if self._t is None:
            self._t = threading.Thread(target=self._loop, name="ai-queue", daemon=True)
            self._t.start()

    # bediening
    def add(self, kind, label, params, *, gpu=True, now=False, target=""):
        if kind not in self.handlers:
            raise ValueError(f"onbekende taaksoort {kind}")
        j = {"id": uuid.uuid4().hex[:12], "kind": kind, "label": str(label)[:160], "params": params, "gpu": bool(gpu),
             "target": target, "now": bool(now), "status": "queued", "reason": "", "created": time.time(),
             "started": None, "finished": None, "result": None, "error": None}
        with self.lock:
            self.jobs.append(j)
            self._save()
        self.wake.set()
        return self.public(j)

    def get(self, jid):
        with self.lock:
            return next((j for j in self.jobs if j["id"] == jid), None)

    def public(self, j):
        if j is None:
            return None
        out = {k: v for k, v in j.items() if k != "params"}
        out["position"] = self.position(j["id"])
        return out

    def position(self, jid):
        with self.lock:
            pend = [j["id"] for j in self.jobs if j["status"] in ("queued", "waiting")]
        return pend.index(jid) + 1 if jid in pend else 0

    def list(self):
        with self.lock:
            return [self.public(j) for j in reversed(self.jobs)]

    def cancel(self, jid):
        with self.lock:
            j = self.get(jid)
            if not j or j["status"] not in ("queued", "waiting"):
                return False
            j["status"], j["finished"] = "cancelled", time.time()
            self._save()
        return True

    def run_now(self, jid):
        with self.lock:
            j = self.get(jid)
            if not j or j["status"] not in ("queued", "waiting"):
                return False
            j["now"] = True
            self._save()
        self.wake.set()
        return True

    def clear_finished(self):
        with self.lock:
            self.jobs = [j for j in self.jobs if j["status"] in ("queued", "waiting", "running")]
            self._save()

    # uitvoeren
    def _pick(self):
        """Eerste taak die nu mag draaien; zet de reden bij taken die moeten wachten."""
        changed = False
        with self.lock:
            for j in self.jobs:
                if j["status"] not in ("queued", "waiting"):
                    continue
                if time.time() - j["created"] > self.MAX_WAIT:
                    j["status"], j["error"], j["finished"] = "failed", "te lang gewacht op de AI", time.time()
                    changed = True
                    continue
                reason = ""
                if j["gpu"] and not j.get("now"):
                    ok, why = self.window_fn()
                    if not ok:
                        reason = {"paused": "gepauzeerd", "outside": "buiten GPU-venster",
                                  "never": "GPU-taken staan uit"}.get(why, why)
                if not reason:
                    ok, why = self.ready_fn(j)
                    if not ok:
                        reason = why or "AI niet bereikbaar"
                if reason:
                    if j["status"] != "waiting" or j["reason"] != reason:
                        j["status"], j["reason"] = "waiting", reason
                        changed = True
                    continue
                if changed:
                    self._save()
                return j
            if changed:
                self._save()
        return None

    def run_one(self):
        """Draai hoogstens één taak (ook bruikbaar in tests). -> taak of None."""
        j = self._pick()
        if j is None:
            return None
        with self.lock:
            j["status"], j["reason"], j["started"] = "running", "", time.time()
            self._save()
        try:
            if j["gpu"]:
                with self.gpu_lock:
                    res = self.handlers[j["kind"]](j)
            else:
                res = self.handlers[j["kind"]](j)
            with self.lock:
                j["status"], j["result"] = "done", res
        except AIUnavailable:
            with self.lock:  # host viel weg tijdens de taak: opnieuw in de wachtrij
                j["status"], j["reason"], j["started"] = "waiting", "AI niet bereikbaar", None
        except AIBusy as e:
            with self.lock:
                j["status"], j["reason"], j["started"] = "waiting", str(e)[:200], None
        except Exception as e:
            with self.lock:
                j["status"], j["error"] = "failed", f"{type(e).__name__}: {str(e)[:300]}"
        with self.lock:
            if j["status"] != "waiting":
                j["finished"] = time.time()
            self._save()
        return j

    def _loop(self):
        while True:
            try:
                j = self.run_one()
            except Exception:
                j = None
            if j is None or j["status"] == "waiting":
                self.wake.wait(self.POLL)
                self.wake.clear()
