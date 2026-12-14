"""Plugin: AI-assistent (derde hoofdplugin van ModLab).

Beheer: kies welke plugins AI gebruiken, met per plugin een provider (lokaal Ollama of cloud), een model en een vaste
instructie. De AI zelf draait op de AI-box (192.168.10.151): Ollama voor taal, de ModLab-AI-worker (map upscaler/)
voor GPU-beeldtaken. ModLab zelf heeft geen GPU nodig.

Toepassingen:
  * ReShade-effectgenerator: beschrijving -> nieuwe preset of aangepaste kopie van een bestaande, met diff en
    presetcontrole (plugins/ai_reshade.py);
  * motorgeluid: beschrijving -> zoekopdrachten, opname per rol en mix (plugins/ai_audio.py);
  * textures: AI-opschaling via de worker (ook gebruikt door FH6 Textures, met hetzelfde GPU-venster).

Altijd op een kopie: presets worden als nieuw bestand bewaard, audio-voorstellen als plan, opgeschaalde beelden als
nieuw bestand. Staat de AI-box uit (gamen), dan meldt ModLab 'AI niet bereikbaar' en wacht een taak in de wachtrij.
"""
from __future__ import annotations

import io
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from fastapi import File, Form, HTTPException, UploadFile
from fastapi.responses import Response

ASK_POLL_S = 5  # s tussen pogingen als de GPU bezet is (C.ai.ask)

from plugins import ai_audio, ai_core as A, ai_reshade, ai_settings

ID = "ai_assistant"
NAME = "AI-assistent"
SCRIPT = ""
OPS = []

HERE = Path(__file__).resolve().parent.parent
BUILTIN_RESHADE = HERE / "reshade"

DEFAULT_CFG = {
    "ollama": {"url": A.DEFAULT_OLLAMA, "keep_alive": "5m", "num_ctx": A.DEFAULT_NUM_CTX,
               "num_predict": A.DEFAULT_NUM_PREDICT, "timeout_s": int(A.LLM_TIMEOUT), "share": "wait"},
    "cloud": {"type": "anthropic", "url": "", "model": "", "key_enc": ""},
    "worker": {"url": A.DEFAULT_WORKER, "min_free_mb": 2500},
    "window": {"mode": "minutes", "start": "01:00", "end": "17:00", "minutes": "15-20,35-45", "paused": False},
    "free_vram": True,
    "plugins": {
        "reshade": {"enabled": True, "provider": "ollama", "model": "", "instruction": "", "max_effects": 8},
        "audio": {"enabled": True, "provider": "ollama", "model": "", "instruction": ""},
        "textures": {"enabled": True, "provider": "worker", "model": "", "scale": 4},
        "audio_clean": {"enabled": True, "provider": "worker", "voice": True, "denoise": 0.5},
        "settings": {"enabled": True, "provider": "ollama", "model": "", "instruction": ""},
    },
}
UNREACHABLE = {"nl": "AI niet bereikbaar: de AI-box (.151) staat uit of antwoordt niet. Probeer het later, of zet "
                     "de taak in de wachtrij.",
               "en": "AI not reachable: the AI box (.151) is off or not answering. Try again later, or queue the task."}


def _merge(base, over):
    out = dict(base)
    for k, v in (over or {}).items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def register(app, C):
    root = C.DATA / "ai"
    (root / "audio").mkdir(parents=True, exist_ok=True)
    (root / "images").mkdir(parents=True, exist_ok=True)
    cfg_file = root / "config.json"
    lock = threading.RLock()
    box = A.SecretBox(root)
    health = A.Health()

    # ---------------------------------------------------------------- configuratie
    def load():
        try:
            raw = json.loads(cfg_file.read_text())
        except (OSError, ValueError):
            raw = {}
        return _merge(DEFAULT_CFG, raw)

    def save(cfg):
        with lock:
            tmp = cfg_file.with_suffix(".part")
            tmp.write_text(json.dumps(cfg, indent=1))
            tmp.replace(cfg_file)
        health.forget()

    def key():
        return box.dec(load()["cloud"].get("key_enc") or "")

    def public_cfg(cfg=None):
        cfg = json.loads(json.dumps(cfg or load()))
        k = box.dec(cfg["cloud"].pop("key_enc", "") or "")
        cfg["cloud"]["key_set"] = bool(k)
        cfg["cloud"]["key_last4"] = A.last4(k)
        return cfg

    def window():
        return A.window_open(load()["window"])

    # ---------------------------------------------------------------- bereikbaarheid
    def h_ollama(fresh=False):
        url = load()["ollama"]["url"]
        return health.get("ollama:" + url, lambda: A.ollama_health(url), fresh) if url else {"ok": False, "reachable": False}

    def h_worker(fresh=False):
        url = load()["worker"]["url"].rstrip("/")
        if not url:
            return {"ok": False, "reachable": False, "configured": False}
        return {"configured": True, **health.get("worker:" + url, lambda: A.worker_health(url), fresh)}

    def h_cloud(fresh=False):
        c = load()["cloud"]
        k = key()
        if not k:
            return {"ok": False, "configured": False}
        return health.get("cloud:" + c["type"] + c.get("url", ""), lambda: A.cloud_health(c, k), fresh)

    def provider_for(plugin):
        p = load()["plugins"][plugin]
        return p.get("provider") or "ollama"

    def vram_check(fresh=True):
        """(genoeg vrij VRAM?, reden). Kijkt naar het vrije VRAM van de hele GPU zoals de worker het ziet (ook wat
        Ollama van andere diensten vasthoudt). Te weinig: eerst ModLabs eigen Ollama-modellen uitladen (als dat aan
        staat), nooit die van andere diensten; dan wachten."""
        need_mb = int(load()["worker"].get("min_free_mb") or 0)
        if need_mb <= 0:
            return True, ""
        info = h_worker(fresh).get("info") or {}
        free = info.get("vram_free_mb")
        if free is None or info.get("loaded"):  # geen GPU-info, of model zit al in het VRAM: niet tegenhouden
            return True, ""
        if free >= need_mb:
            return True, ""
        if load().get("free_vram"):
            free_ollama()
            info = h_worker(True).get("info") or {}
            free = info.get("vram_free_mb", free)
            if free >= need_mb:
                return True, ""
        return False, f"te weinig vrij VRAM ({free} MB vrij, {need_mb} MB nodig)"

    def ollama_gpu_check(plugin):
        """(mag het?, reden). De GPU (8 GB) past maar één model. Zit er een model van een andere dienst in het VRAM
        en is ons model nog niet geladen, dan zou Ollama dat andere model verdringen: dan wachten (instelling
        'share' = 'wait'). ModLab laadt zelf nooit modellen van andere diensten uit."""
        cfg = load()
        if cfg["ollama"].get("share", "wait") != "wait":
            return True, ""
        url = cfg["ollama"]["url"]
        model = ollama_model(plugin)
        try:
            loaded = A.ollama_ps(url)
        except A.AIUnavailable:
            return False, "AI niet bereikbaar"
        if any(_same(m["name"], model) for m in loaded):
            return True, ""
        mine = own_models() | {model}
        others = [m for m in loaded if not any(_same(m["name"], o) for o in mine) and (m.get("vram") or 0) > 0]
        if not others:
            return True, ""
        names = ", ".join(m["name"] for m in others)
        return False, f"GPU in gebruik door een andere dienst ({names})"

    def ready(job):
        prov = job.get("target") or "ollama"
        if prov == "ollama":
            h = h_ollama()
            if h.get("ok") and job.get("kind") in ("reshade", "audio", "settings"):
                ok, why = ollama_gpu_check(job["kind"])
                if not ok:
                    return False, why
        elif prov == "worker":
            h = h_worker()
            if h.get("ok") and job.get("kind") in ("upscale", "audioclean"):
                ok, why = vram_check()
                if not ok:
                    return False, why
        elif prov == "cloud":
            return (bool(key()), "geen cloud-sleutel ingesteld")
        else:
            return True, ""
        return (bool(h.get("ok")), "" if h.get("ok") else "AI niet bereikbaar")

    # ---------------------------------------------------------------- VRAM delen (3060 Ti / 3080 Ti)
    used_file = root / "used_models.json"

    def own_models():
        """Modellen die ModLab zelf gebruikt (ingesteld of ooit door ModLab geladen). Alleen die worden uitgeladen:
        andere diensten op .151 (AI-verslag, media) houden hun modellen."""
        try:
            used = set(json.loads(used_file.read_text()))
        except (OSError, ValueError):
            used = set()
        cfg = load()
        used |= {p.get("model") for p in cfg["plugins"].values() if p.get("provider") == "ollama" and p.get("model")}
        return {m for m in used if m}

    def mark_used(*models):
        """Onthoud elk model dat ModLab gebruikt of instelt, ook nadat de instelling weer verandert."""
        with lock:
            try:
                used = set(json.loads(used_file.read_text()))
            except (OSError, ValueError):
                used = set()
            new = used | {m for m in models if m}
            if new != used:
                used_file.write_text(json.dumps(sorted(new)))

    def _same(a, b):  # 'qwen2.5' en 'qwen2.5:latest' zijn hetzelfde model
        n = lambda x: x if ":" in x else x + ":latest"  # noqa: E731
        return n(a) == n(b)

    def own_loaded(url):
        mine = own_models()
        return [m["name"] for m in A.ollama_ps(url) if any(_same(m["name"], o) for o in mine)]

    def free_ollama():
        url = load()["ollama"]["url"]
        try:
            for name in own_loaded(url):
                A.ollama_unload(url, name)
        except Exception:
            pass

    def free_worker():
        url = load()["worker"]["url"].rstrip("/")
        if url:
            try:
                A.http_json("POST", url + "/unload", timeout=20, headers=A.worker_headers())
            except Exception:
                pass

    # ---------------------------------------------------------------- LLM
    def ollama_model(plugin):
        model = load()["plugins"][plugin].get("model")
        if not model:
            models = (h_ollama().get("models") or [])
            model = models[0] if models else ""
        return model

    def llm_for(plugin):
        cfg = load()
        p = cfg["plugins"][plugin]
        prov = p.get("provider") or "ollama"
        if prov == "cloud":
            c = cfg["cloud"]
            model = p.get("model") or c.get("model")
            return lambda s, u: A.chat({"type": c["type"], "url": c.get("url", "")}, model, s, u, key=key())
        model = ollama_model(plugin)
        if cfg.get("free_vram"):
            free_worker()
        mark_used(model)
        o = cfg["ollama"]
        return lambda s, u: A.chat({"type": "ollama", "url": o["url"], "keep_alive": o.get("keep_alive", "5m"),
                                    "num_ctx": o.get("num_ctx") or A.DEFAULT_NUM_CTX,
                                    "num_predict": o.get("num_predict") or A.DEFAULT_NUM_PREDICT,
                                    "timeout_s": o.get("timeout_s") or A.LLM_TIMEOUT}, model, s, u)

    # ---------------------------------------------------------------- taken
    def t_reshade(job):
        prm = job["params"]
        cfg = load()["plugins"]["reshade"]
        base_text = prm.get("base_text")
        files, info = shader_meta()
        res = ai_reshade.generate(llm_for("reshade"), prm["description"], cfg.get("instruction", ""),
                                  base_text, prm.get("max_effects") or cfg.get("max_effects", 8), files, info)
        if base_text:
            head = f"; ModLab AI-kopie van {prm.get('base_label') or 'preset'}: {prm['description'][:160]}"
            res["ini"] = head.replace("\n", " ") + ("\r\n" if "\r\n" in base_text else "\n") + res["ini"]
            res["diff"] = ai_reshade.unified(base_text, res["ini"])
        res["base"] = prm.get("base_label") or ""
        return res

    def t_settings(job):
        """FH6 Game-instellingen: probleem -> advies (welke instelling van X naar Y). Alleen een voorstel; toepassen
        gebeurt in fh6_settings na bevestiging, met back-up."""
        prm = job["params"]
        cfg = load()["plugins"]["settings"]
        return ai_settings.advise(llm_for("settings"), prm["problem"], prm.get("cands") or [],
                                  cfg.get("instruction", ""))

    def t_audio(job):
        prm = job["params"]
        cfg = load()["plugins"]["audio"]
        recs = session_recs()
        res = ai_audio.generate(llm_for("audio"), prm["description"], cfg.get("instruction", ""), recs,
                                prm.get("vehicle", ""), prm.get("engine", ""), car=car_info(prm.get("vehicle")))
        res.update({"description": prm["description"], "vehicle": prm.get("vehicle", ""), "created": time.time(),
                    "id": job["id"]})
        (root / "audio" / f"{job['id']}.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
        return res

    def t_upscale(job):
        prm = job["params"]
        src = root / "images" / f"{job['id']}-in.png"
        out = root / "images" / f"{job['id']}-out.png"
        if load().get("free_vram"):
            free_ollama()
        url = load()["worker"]["url"].rstrip("/")
        r = A.http_json("POST", url + "/upscale", timeout=900, headers=A.worker_headers(),
                        files={"image": ("in.png", src.read_bytes(), "image/png")}, data={"scale": str(prm["scale"])})
        if r.status_code in (500, 503) and "out of memory" in r.text.lower():
            raise A.AIBusy("te weinig vrij VRAM (CUDA out of memory); de taak wacht en probeert het opnieuw")
        if r.status_code != 200:
            raise RuntimeError(f"worker gaf {r.status_code}: {r.text[:200]}")
        out.write_bytes(r.content)
        from PIL import Image
        with Image.open(out) as im:
            size = im.size
        return {"size": list(size), "scale": prm["scale"]}

    clean_dir = root / "audio-clean"
    clean_dir.mkdir(exist_ok=True)

    def clean_key(path, voice, denoise):
        import hashlib
        st = Path(path).stat()
        raw = f"{Path(path).resolve()}|{st.st_size}|{int(st.st_mtime)}|{int(bool(voice))}|{float(denoise):.2f}"
        return hashlib.sha1(raw.encode()).hexdigest()[:20]

    def clean_target(path, voice, denoise):
        return clean_dir / f"{Path(path).stem[:40]}_ai_{clean_key(path, voice, denoise)}.wav"

    def t_audioclean(job):
        """Elke opname via de worker opschonen; resultaat als NIEUWE wav (cache), het origineel blijft staan."""
        prm = job["params"]
        url = load()["worker"]["url"].rstrip("/")
        if load().get("free_vram"):
            free_ollama()
        out, steps = {}, {}
        for p in prm["paths"]:
            dest = clean_target(p, prm["voice"], prm["denoise"])
            if not dest.is_file():
                with open(p, "rb") as fh:
                    r = A.http_json("POST", url + "/audio/clean", timeout=900, headers=A.worker_headers(),
                                    files={"audio": (Path(p).name, fh.read(), "audio/wav")},
                                    data={"voice": "1" if prm["voice"] else "0", "denoise": str(prm["denoise"])})
                if r.status_code == 404:
                    raise RuntimeError("de AI-worker kent /audio/clean nog niet: bouw de worker op .151 opnieuw "
                                       "(docker compose ... up -d --build)")
                if r.status_code in (500, 503) and "out of memory" in r.text.lower():
                    raise A.AIBusy("te weinig vrij VRAM (CUDA out of memory); de taak wacht en probeert het opnieuw")
                if r.status_code != 200:
                    raise RuntimeError(f"worker gaf {r.status_code}: {r.text[:200]}")
                tmp = dest.with_suffix(".part")
                tmp.write_bytes(r.content)
                tmp.replace(dest)
                try:
                    steps[p] = json.loads(r.headers.get("X-Steps") or "[]")
                except ValueError:
                    steps[p] = []
            else:
                steps[p] = ["al opgeschoond (uit de cache)"]
            out[p] = str(dest)
        return {"map": out, "steps": steps, "voice": prm["voice"], "denoise": prm["denoise"]}

    def t_pull(job):
        A.ollama_pull(load()["ollama"]["url"], job["params"]["model"])
        health.forget()
        return {"pulled": job["params"]["model"]}

    Q = A.Queue(root / "queue.json", window, ready,
                {"reshade": t_reshade, "audio": t_audio, "upscale": t_upscale, "pull": t_pull,
                 "audioclean": t_audioclean, "settings": t_settings})
    Q.start()

    def enqueue(kind, plugin, label, params, wait=False, gpu=None, target=None):
        target = target or provider_for(plugin)
        gpu = (target != "cloud") if gpu is None else gpu
        ok, _ = ready({"target": target})
        if not ok and not wait:
            return {"ok": False, "unreachable": True, "msg_nl": UNREACHABLE["nl"], "msg_en": UNREACHABLE["en"]}
        job = Q.add(kind, label, params, gpu=gpu, target=target)
        return {"ok": True, "job": job, "window": dict(zip(("open", "reason"), window()))}

    # ---------------------------------------------------------------- hulp voor andere plugins (fh6_textures)
    class Hook:
        @staticmethod
        def worker_url():
            cfg = load()
            return cfg["worker"]["url"].rstrip("/") if cfg["plugins"]["textures"].get("enabled") else ""

        @staticmethod
        @contextmanager
        def gpu_gate(label="textures", timeout=600, ollama_plugin=None):
            ok, why = window()
            if not ok:
                msg = {"paused": "AI is gepauzeerd (gamen)", "outside": "buiten het GPU-venster",
                       "never": "GPU-taken staan uit"}.get(why, why)
                raise HTTPException(503, f"AI-GPU nu niet beschikbaar: {msg}. Pas het venster aan op de AI-pagina.")
            if not Q.gpu_lock.acquire(timeout=timeout):
                raise HTTPException(503, "AI-GPU is bezig met een andere taak; probeer het zo opnieuw.")
            try:
                if ollama_plugin:
                    # Ollama-vraag: de VRAM-drempel van de worker geldt niet (ons eigen geladen model telt niet als
                    # bezet); alleen wachten als een model van een andere dienst verdrongen zou worden.
                    ok, why = ollama_gpu_check(ollama_plugin)
                    if not ok:
                        raise HTTPException(503, f"AI nu niet beschikbaar: {why}.")
                else:
                    ok, why = vram_check()
                    if not ok:
                        raise HTTPException(503, f"AI-worker kan nu niet: {why}. Andere diensten op de AI-box houden "
                                                 "het videogeheugen vast; probeer het later of zet de taak in de "
                                                 "wachtrij op de AI-pagina.")
                yield
            finally:
                Q.gpu_lock.release()

    def ask(plugin, system, user, timeout=300, wait_s=90):
        """Voor andere plugins (fh6_autoaudio): één LLM-vraag via dezelfde GPU-poort als de wachtrij (venster,
        VRAM-check, één taak tegelijk). Is de GPU bezet (model van een andere dienst geladen, of een andere AI-taak
        loopt), dan wacht hij tot wait_s seconden en probeert opnieuw. Gooit HTTPException(503) als AI nu niet kan;
        bij 'bezet' begint de melding met 'AI bezet:'. De aanroeper valt dan terug op regels."""
        p = load()["plugins"].get(plugin) or {}
        if not p.get("enabled", True):
            raise HTTPException(503, "AI staat uit voor " + plugin)
        cloud = (p.get("provider") or "ollama") == "cloud"
        if cloud:
            if not key():
                raise HTTPException(503, "geen cloud-sleutel ingesteld")
            return llm_for(plugin)(system, user)
        if not h_ollama().get("ok"):
            raise HTTPException(503, "AI niet bereikbaar (Ollama op de AI-box antwoordt niet)")
        # echte reden doorgeven (venster, GPU bij een andere dienst, bezig), niet altijd 'niet bereikbaar'
        deadline = time.time() + max(0, wait_s or 0)
        while True:
            try:
                with Hook.gpu_gate(plugin, timeout=max(1.0, min(timeout, deadline - time.time())),
                                   ollama_plugin=plugin):
                    return llm_for(plugin)(system, user)
            except HTTPException as e:
                d = str(e.detail)
                busy = e.status_code == 503 and ("andere dienst" in d or "bezig met een andere taak" in d)
                if not busy:
                    raise
                if time.time() + ASK_POLL_S > deadline:
                    waited = f" (na {int(wait_s)} s wachten)" if wait_s else ""
                    raise HTTPException(503, f"AI bezet{waited}: {d}") from None
                time.sleep(ASK_POLL_S)

    def hook_enqueue(kind, plugin, label, params, wait=False):
        """Voor andere plugins (fh6_settings): taak in de AI-wachtrij, met dezelfde regels als de AI-pagina."""
        need(plugin)
        return enqueue(kind, plugin, label, params, wait=wait)

    Hook.ask = staticmethod(ask)
    Hook.enqueue = staticmethod(hook_enqueue)
    Hook.queue = Q
    C.ai = Hook()

    # ---------------------------------------------------------------- shaders / presets
    def shader_meta():
        from plugins import reshade as R
        sd = C.DATA / "reshade" / "shaders"
        if not sd.is_dir() or not any(sd.rglob("*.fx")):
            return None, None
        info = {}
        for e in R.scan(sd):
            for u in e["uniforms"]:
                info[(e["file"], u["name"])] = {"min": u["min"], "max": u["max"]}
        return {p.name.lower() for p in sd.rglob("*.fx")}, info

    def bases():
        out = []
        for p in sorted(BUILTIN_RESHADE.glob("*/*.ini")):
            if p.name.lower() != "reshade.ini":
                out.append({"id": "builtin:" + p.relative_to(BUILTIN_RESHADE).as_posix(),
                            "label": p.relative_to(BUILTIN_RESHADE).as_posix(), "builtin": True})
        rd = C.DATA / "reshade"
        if rd.is_dir():
            for p in sorted(rd.rglob("*.ini")):
                rel = p.relative_to(rd)
                if p.name.lower() == "reshade.ini" or rel.parts[0] in ("shaders", "screenshots"):
                    continue
                out.append({"id": "data:" + rel.as_posix(), "label": rel.as_posix(), "builtin": False})
        return out

    def read_base(bid):
        kind, _, rel = (bid or "").partition(":")
        b = {"builtin": BUILTIN_RESHADE, "data": C.DATA / "reshade"}.get(kind)
        if not b:
            raise HTTPException(400, "onbekende basis-preset")
        f = (b / rel).resolve()
        if b.resolve() not in f.parents or not f.is_file() or f.suffix.lower() != ".ini":
            raise HTTPException(404, "basis-preset niet gevonden")
        return f.read_text(encoding="utf-8-sig", errors="replace")

    def session_recs():
        f = C.DATA / "audio-workbench" / "session.json"
        try:
            d = json.loads(f.read_text(encoding="utf-8")).get("data") or {}
        except (OSError, ValueError):
            return []
        return [{"path": r.get("path"), "label": r.get("label", ""), "origin": r.get("origin") or {},
                 "unused": bool(r.get("unused")), "vehicle": str(r.get("vehicle") or "")}
                for r in (d.get("recs") or []) if isinstance(r, dict) and r.get("path")]

    def car_info(code):
        """Autocode (FER_458Speciale_15) -> {code, name: 'Ferrari 458 Speciale 2015', layout, aspiration, family}."""
        code = str(code or "").strip()
        if not code:
            return {}
        from plugins.fh6_cars import MAKES
        parts = code.split("_")
        make = MAKES.get(parts[0].upper(), parts[0])
        model = " ".join(re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Za-z])(?=\d{3,})", " ", p) for p in parts[1:-1] or parts[1:])
        year = parts[-1] if len(parts) > 2 and re.fullmatch(r"\d{2}", parts[-1]) else ""
        yr = ("20" if year and int(year) < 50 else "19") + year if year else ""
        info = {"code": code, "name": " ".join(x for x in (make, model, yr) if x)}
        try:
            idx = json.loads((C.DATA / "cars" / "index.json").read_text())
            c = next((c for c in idx.get("cars", []) if c.get("code", "").lower() == code.lower()), None)
            if c:
                info.update({k: c.get(k, "") for k in ("layout", "aspiration", "family", "fuel")})
        except (OSError, ValueError):
            pass
        return info

    # ---------------------------------------------------------------- endpoints: status & beheer
    @app.get("/api/ai/status")
    def status(fresh: bool = False):
        cfg = load()
        with ThreadPoolExecutor(3) as ex:  # parallel: hoogstens ~2,5 s als alles uit staat
            fo, fw, fc = ex.submit(h_ollama, fresh), ex.submit(h_worker, fresh), ex.submit(h_cloud, fresh)
            o, w, c = fo.result(), fw.result(), fc.result()
        ok, why = window()
        jobs = Q.list()
        return {"ollama": {**o, "url": cfg["ollama"]["url"]},
                "worker": {**w, "url": cfg["worker"]["url"]},
                "cloud": {**c, "type": cfg["cloud"]["type"], "key_last4": A.last4(key())},
                "window": {"open": ok, "reason": why, **cfg["window"]},
                "queue": {"pending": sum(j["status"] in ("queued", "waiting") for j in jobs),
                          "running": sum(j["status"] == "running" for j in jobs)},
                "plugins": {k: {"enabled": v.get("enabled"), "provider": v.get("provider")}
                            for k, v in cfg["plugins"].items()}}

    @app.get("/api/ai/config")
    def cfg_get():
        return public_cfg()

    @app.put("/api/ai/config")
    def cfg_put(body: dict):
        cfg = load()
        for sec in ("ollama", "worker"):
            if sec in body:
                url = str((body[sec] or {}).get("url", cfg[sec]["url"])).strip().rstrip("/")
                if url and not A.URL_RE.fullmatch(url):
                    raise HTTPException(400, f"{sec}: adres als http://host:poort")
                cfg[sec]["url"] = url
                if sec == "ollama" and body[sec].get("keep_alive"):
                    ka = str(body[sec]["keep_alive"]).strip()
                    if not re.fullmatch(r"-?\d+[smh]?|0", ka):
                        raise HTTPException(400, "keep_alive als 5m, 1h of 0")
                    cfg[sec]["keep_alive"] = ka
                if sec == "ollama" and body[sec].get("num_ctx") not in (None, ""):
                    try:
                        n = int(body[sec]["num_ctx"])
                    except (TypeError, ValueError):
                        raise HTTPException(400, "contextlengte (num_ctx) moet een getal zijn")
                    if not 1024 <= n <= 131072:
                        raise HTTPException(400, "contextlengte (num_ctx) tussen 1024 en 131072")
                    cfg[sec]["num_ctx"] = n
                for k, lo, hi, label in (("num_predict", 64, 16384, "max. antwoordlengte (num_predict)"),
                                         ("timeout_s", 20, 1800, "time-out (s)")):
                    if sec == "ollama" and body[sec].get(k) not in (None, ""):
                        try:
                            n = int(body[sec][k])
                        except (TypeError, ValueError):
                            raise HTTPException(400, f"{label} moet een getal zijn")
                        if not lo <= n <= hi:
                            raise HTTPException(400, f"{label} tussen {lo} en {hi}")
                        cfg[sec][k] = n
                if sec == "ollama" and body[sec].get("share"):
                    if body[sec]["share"] not in ("wait", "allow"):
                        raise HTTPException(400, "share: wait of allow")
                    cfg[sec]["share"] = body[sec]["share"]
        if body.get("worker") and body["worker"].get("min_free_mb") not in (None, ""):
            try:
                mf = int(body["worker"]["min_free_mb"])
            except (TypeError, ValueError):
                raise HTTPException(400, "minimaal vrij VRAM moet een getal (MB) zijn")
            if not 0 <= mf <= 48000:
                raise HTTPException(400, "minimaal vrij VRAM tussen 0 en 48000 MB")
            cfg["worker"]["min_free_mb"] = mf
        if "cloud" in body:
            c = body["cloud"] or {}
            if c.get("type") and c["type"] not in ("anthropic", "openai"):
                raise HTTPException(400, "cloud-type: anthropic of openai (of een OpenAI-compatibele dienst)")
            url = str(c.get("url", cfg["cloud"]["url"]) or "").strip().rstrip("/")
            if url and not A.URL_RE.fullmatch(url):
                raise HTTPException(400, "cloud: adres als https://host/pad")
            cfg["cloud"].update({"type": c.get("type") or cfg["cloud"]["type"], "url": url,
                                 "model": str(c.get("model", cfg["cloud"]["model"]) or "")[:120]})
        if "window" in body:
            w = body["window"] or {}
            mode = w.get("mode", cfg["window"]["mode"])
            if mode not in ("always", "hours", "minutes", "never"):
                raise HTTPException(400, "venster: always, hours, minutes of never")
            if "minutes" in w or mode == "minutes":
                try:
                    A.parse_minutes(w.get("minutes", cfg["window"].get("minutes", "")))
                except ValueError as e:
                    raise HTTPException(400, str(e))
                if "minutes" in w:
                    cfg["window"]["minutes"] = str(w["minutes"]).replace(" ", "")
            for k in ("start", "end"):
                if k in w:
                    try:
                        A._hm(w[k])
                    except ValueError:
                        raise HTTPException(400, "tijd als UU:MM")
            cfg["window"].update({"mode": mode, **{k: w[k] for k in ("start", "end") if k in w}})
            if "paused" in w:
                cfg["window"]["paused"] = bool(w["paused"])
        if "free_vram" in body:
            cfg["free_vram"] = bool(body["free_vram"])
        for name, p in (body.get("plugins") or {}).items():
            if name not in A.PLUGINS:
                raise HTTPException(400, f"onbekende plugin {name}")
            cur = cfg["plugins"][name]
            if "provider" in p:
                allowed = ("worker",) if name in ("textures", "audio_clean") else ("ollama", "cloud")
                if p["provider"] not in allowed:
                    raise HTTPException(400, f"{name}: provider moet {' of '.join(allowed)} zijn")
                cur["provider"] = p["provider"]
            if "enabled" in p:
                cur["enabled"] = bool(p["enabled"])
            if "model" in p:
                cur["model"] = str(p["model"] or "").strip()[:120]
            if "instruction" in p:
                cur["instruction"] = str(p["instruction"] or "")[:4000]
            if "max_effects" in p:
                cur["max_effects"] = max(1, min(int(p["max_effects"] or 8), ai_reshade.MAX_EFFECTS_HARD))
            if "voice" in p:
                cur["voice"] = bool(p["voice"])
            if "denoise" in p:
                try:
                    dn = float(p["denoise"])
                except (TypeError, ValueError):
                    raise HTTPException(400, "ruisonderdrukking: getal tussen 0 en 1")
                if not 0 <= dn <= 1:
                    raise HTTPException(400, "ruisonderdrukking: getal tussen 0 en 1")
                cur["denoise"] = round(dn, 2)
            if "scale" in p:
                if int(p["scale"]) not in (2, 4):
                    raise HTTPException(400, "schaal 2 of 4")
                cur["scale"] = int(p["scale"])
        save(cfg)
        mark_used(*[p.get("model") for p in cfg["plugins"].values() if p.get("provider") == "ollama"])
        Q.wake.set()
        return public_cfg(cfg)

    @app.post("/api/ai/key")
    def set_key(body: dict):
        """Cloud-API-sleutel instellen (versleuteld bewaard) of wissen met een lege sleutel. Geeft alleen …1234 terug."""
        k = str(body.get("key") or "").strip()
        if k and (len(k) < 8 or len(k) > 400 or re.search(r"\s", k)):
            raise HTTPException(400, "dit lijkt geen geldige API-sleutel")
        cfg = load()
        cfg["cloud"]["key_enc"] = box.enc(k) if k else ""
        save(cfg)
        return {"key_set": bool(k), "key_last4": A.last4(k)}

    @app.post("/api/ai/window/pause")
    def pause(body: dict):
        cfg = load()
        cfg["window"]["paused"] = bool(body.get("paused"))
        save(cfg)
        Q.wake.set()
        ok, why = window()
        return {"open": ok, "reason": why, "paused": cfg["window"]["paused"]}

    @app.get("/api/ai/ollama")
    def ollama_info():
        h = h_ollama(fresh=True)
        if not h.get("ok"):
            return {"reachable": False, "models": [], "loaded": []}
        try:
            loaded = A.ollama_ps(load()["ollama"]["url"])
        except A.AIUnavailable:
            loaded = []
        mine = own_models()
        for m in loaded:
            m["own"] = any(_same(m["name"], o) for o in mine)
        return {"reachable": True, "models": h.get("models", []), "loaded": loaded}

    @app.post("/api/ai/ollama/unload")
    def ollama_unload(body: dict):
        try:
            url = load()["ollama"]["url"]
            names = [body["model"]] if body.get("model") else own_loaded(url)  # nooit modellen van andere diensten
            for n in names:
                A.ollama_unload(url, n)
        except A.AIUnavailable:
            return {"ok": False, "unreachable": True, "msg_nl": UNREACHABLE["nl"], "msg_en": UNREACHABLE["en"]}
        return {"ok": True, "unloaded": names}

    @app.post("/api/ai/ollama/pull")
    def ollama_pull(body: dict):
        m = str(body.get("model") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9._:/-]{1,120}", m):
            raise HTTPException(400, "modelnaam zoals llama3.1:8b")
        return enqueue("pull", "reshade", f"Ollama: {m} downloaden", {"model": m}, wait=bool(body.get("wait")),
                       gpu=False, target="ollama")

    @app.get("/api/ai/worker")
    def worker_info():
        h = h_worker(fresh=True)
        if not h.get("ok"):
            return {"reachable": False, "configured": h.get("configured", False)}
        models = []
        try:
            r = A.http_json("GET", load()["worker"]["url"].rstrip("/") + "/models", timeout=5, headers=A.worker_headers())
            if r.status_code == 200:
                models = r.json().get("models", [])
        except A.AIUnavailable:
            pass
        return {"reachable": True, "configured": True, "info": h.get("info", {}), "models": models}

    @app.post("/api/ai/worker/{action}")
    def worker_action(action: str, body: dict | None = None):
        if action not in ("unload", "model"):
            raise HTTPException(404)
        url = load()["worker"]["url"].rstrip("/")
        if not url:
            raise HTTPException(400, "worker-adres niet ingesteld")
        try:
            r = A.http_json("POST", url + "/" + action, json=body or {}, timeout=60, headers=A.worker_headers())
        except A.AIUnavailable:
            return {"ok": False, "unreachable": True, "msg_nl": UNREACHABLE["nl"], "msg_en": UNREACHABLE["en"]}
        health.forget()
        if r.status_code != 200:
            raise HTTPException(502, f"worker gaf {r.status_code}: {r.text[:200]}")
        return {"ok": True, **(r.json() if r.headers.get("content-type", "").startswith("application/json") else {})}

    # ---------------------------------------------------------------- wachtrij
    @app.get("/api/ai/queue")
    def queue_list():
        return Q.list()

    @app.get("/api/ai/queue/{jid}")
    def queue_get(jid: str):
        j = Q.public(Q.get(jid))
        if not j:
            raise HTTPException(404, "taak niet gevonden")
        return j

    @app.post("/api/ai/queue/{jid}/{action}")
    def queue_action(jid: str, action: str):
        if action == "cancel":
            return {"ok": Q.cancel(jid)}
        if action == "now":
            return {"ok": Q.run_now(jid)}
        raise HTTPException(404)

    @app.delete("/api/ai/queue")
    def queue_clear():
        Q.clear_finished()
        return {"ok": True}

    # ---------------------------------------------------------------- ReShade
    def need(plugin):
        if not load()["plugins"][plugin].get("enabled"):
            raise HTTPException(409, f"AI staat uit voor {plugin}: zet hem aan op de AI-pagina")

    @app.get("/api/ai/reshade/bases")
    def reshade_bases():
        return {"bases": bases(), "catalog": list(ai_reshade.ORDER), "max_hard": ai_reshade.MAX_EFFECTS_HARD}

    @app.get("/api/ai/reshade/base")
    def reshade_base(id: str):  # noqa: A002
        return {"id": id, "text": read_base(id)}

    @app.post("/api/ai/reshade/generate")
    def reshade_generate(body: dict):
        """Dry-run: maakt alleen een voorstel (ini + diff + presetcontrole). Opslaan als kopie is een aparte stap."""
        need("reshade")
        desc = str(body.get("description") or "").strip()
        if len(desc) < 3:
            raise HTTPException(400, "beschrijf hoe het spel eruit moet zien")
        params = {"description": desc[:1500], "max_effects": body.get("max_effects")}
        if body.get("base"):
            params["base_text"], params["base_label"] = read_base(body["base"]), body["base"].split(":", 1)[1]
        elif body.get("base_text"):
            params["base_text"], params["base_label"] = str(body["base_text"])[:200000], "geplakte preset"
        return enqueue("reshade", "reshade", "ReShade: " + desc[:80], params, wait=bool(body.get("wait")))

    @app.post("/api/ai/reshade/save")
    def reshade_save(body: dict):
        """Bewaar het voorstel van een taak als NIEUW bestand in data/reshade/presets/AI (nooit overschrijven)."""
        j = Q.get(str(body.get("job") or ""))
        if not j or j["kind"] != "reshade" or j["status"] != "done":
            raise HTTPException(404, "geen afgewerkt ReShade-voorstel met dit id")
        name = re.sub(r"[^A-Za-z0-9_-]+", "_", str(body.get("name") or j["result"]["name"])).strip("_")[:48] or "AI_preset"
        d = C.DATA / "reshade" / "presets" / "AI"
        d.mkdir(parents=True, exist_ok=True)
        f, n = d / f"{name}.ini", 2
        while f.exists():
            f, n = d / f"{name}_{n}.ini", n + 1
        f.write_text(j["result"]["ini"], encoding="utf-8")
        return {"path": f.relative_to(C.DATA / "reshade").as_posix(), "name": f.name}

    # ---------------------------------------------------------------- audio
    @app.get("/api/ai/audio/session")
    def audio_session():
        return {"recs": session_recs()}

    @app.post("/api/ai/audio/plan")
    def audio_plan(body: dict):
        need("audio")
        desc = str(body.get("description") or "").strip()
        if len(desc) < 3:
            raise HTTPException(400, "beschrijf het gewenste geluid")
        params = {"description": desc[:1500], "vehicle": str(body.get("vehicle") or "")[:80],
                  "engine": str(body.get("engine") or "")[:80]}
        return enqueue("audio", "audio", "Audio: " + desc[:80], params, wait=bool(body.get("wait")))

    @app.get("/api/ai/audio/plans")
    def audio_plans():
        out = []
        for f in sorted((root / "audio").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:30]:
            try:
                d = json.loads(f.read_text())
                out.append({"id": f.stem, "description": d.get("description"), "vehicle": d.get("vehicle"),
                            "created": d.get("created")})
            except (OSError, ValueError):
                pass
        return out

    @app.get("/api/ai/audio/plans/{pid}")
    def audio_plan_get(pid: str):
        if not re.fullmatch(r"[0-9a-f]{12}", pid):
            raise HTTPException(400, "id")
        f = root / "audio" / f"{pid}.json"
        if not f.is_file():
            raise HTTPException(404, "voorstel niet gevonden")
        return json.loads(f.read_text())

    # ---------------------------------------------------------------- opnames opschonen (FH6 Audio: vinkje AI-bewerking)
    @app.post("/api/ai/audio/clean")
    def audio_clean(body: dict):
        """body: paths (wav's onder de datamap), voice/denoise (leeg = instelling op de AI-pagina), wait.
        Alles al in de cache -> meteen {done, map}; anders een taak in de GPU-wachtrij (resultaat: result.map).
        Opgeschoonde opnames zijn nieuwe bestanden met dezelfde lengte en samplerate."""
        need("audio_clean")
        cfg = load()["plugins"]["audio_clean"]
        voice = bool(cfg.get("voice", True) if body.get("voice") is None else body["voice"])
        try:
            denoise = float(cfg.get("denoise", 0.5) if body.get("denoise") is None else body["denoise"])
        except (TypeError, ValueError):
            raise HTTPException(400, "ruisonderdrukking: getal tussen 0 en 1")
        if not 0 <= denoise <= 1:
            raise HTTPException(400, "ruisonderdrukking: getal tussen 0 en 1")
        if not voice and denoise == 0:
            raise HTTPException(400, "zet stemmen verwijderen of ruisonderdrukking aan")
        raw = [str(x) for x in (body.get("paths") or []) if x]
        if not raw or len(raw) > 40:
            raise HTTPException(400, "geef 1 tot 40 opnames")
        paths = list(dict.fromkeys(C.safe_path(p) for p in raw))
        for p in paths:
            if Path(p).suffix.lower() not in (".wav", ".flac"):
                raise HTTPException(400, f"alleen wav/flac: {Path(p).name}")
        done = {p: str(clean_target(p, voice, denoise)) for p in paths}
        if all(Path(v).is_file() for v in done.values()):
            return {"ok": True, "done": True, "map": done, "voice": voice, "denoise": denoise}
        res = enqueue("audioclean", "audio_clean", f"Opnames opschonen ({len(paths)})",
                      {"paths": paths, "voice": voice, "denoise": round(denoise, 2)}, wait=bool(body.get("wait")),
                      target="worker")
        res.update({"voice": voice, "denoise": denoise})
        return res

    # ---------------------------------------------------------------- textures / beelden
    @app.post("/api/ai/textures/upscale")
    async def tex_upscale(image: UploadFile = File(...), scale: int = Form(0), wait: bool = Form(False)):
        need("textures")
        scale = scale or load()["plugins"]["textures"].get("scale", 4)
        if scale not in (2, 4):
            raise HTTPException(400, "schaal 2 of 4")
        data = await image.read()
        if len(data) > 40_000_000:
            raise HTTPException(413, "afbeelding te groot (max. 40 MB)")
        from PIL import Image
        try:
            im = Image.open(io.BytesIO(data))
            im.load()
        except Exception:
            raise HTTPException(400, "geen geldige afbeelding")
        if max(im.size) > 2048:
            raise HTTPException(400, "maximaal 2048 px per zijde")
        res = enqueue("upscale", "textures", f"Opschalen {image.filename or 'afbeelding'} {scale}x",
                      {"scale": scale}, wait=wait, target="worker")
        if res.get("ok"):
            buf = io.BytesIO()
            im.convert("RGB").save(buf, "PNG")
            (root / "images" / f"{res['job']['id']}-in.png").write_bytes(buf.getvalue())
        return res

    @app.get("/api/ai/textures/result/{jid}.png")
    def tex_result(jid: str, which: str = "out"):
        if not re.fullmatch(r"[0-9a-f]{12}", jid) or which not in ("in", "out"):
            raise HTTPException(400, "id")
        f = root / "images" / f"{jid}-{which}.png"
        if not f.is_file():
            raise HTTPException(404, "nog geen resultaat")
        return Response(f.read_bytes(), media_type="image/png", headers={"Cache-Control": "no-store"})
