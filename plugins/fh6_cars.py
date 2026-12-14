"""FH6 autolijst: game-bron via SMB (smbprotocol) of een lokale map, scan van de ModularCars,
originele onderdelen downloaden/kopiëren en Freesound-kandidaten per auto voorstellen.

Lezen is altijd veilig. Schrijven naar de game-map gebeurt ALLEEN via /api/game/install (en /restore):
alleen mediapc/Audio/EngineSynth en mediapc/Audio/ModularCars, met back-up van elk overschreven bestand
op de server (data/backups), zodat alles terug te zetten is.
Wordt geregistreerd vanuit fh6_audio.register().
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import Response, StreamingResponse

from plugins import fh6_gamefiles as G
from plugins import fh6_owncopy as OC

LEVELS = ("Stock", "Street", "Sport", "Race")
CHANNELS = ("Engine", "Exhaust", "Intake")
TREES = ("media", "mediapc")          # mediapc overschrijft media (zoals carindex)
# ronde 9 (1.11): kanalen met een profiel uit ModularCarConfig.xml (versleutelde EngineSynth-zips in de game)
PROFILE_CHANNELS = ("Turbo", "SuperCSC", "SuperDSC", "Transmission")
NAME_OK = re.compile(r"[A-Za-z0-9_.\-]+")

# Best-effort merkcodes -> zoeknaam. Onbekende codes worden gewoon als zoekwoord gebruikt.
MAKES = {
    "AUD": "Audi", "BMW": "BMW", "MER": "Mercedes", "POR": "Porsche", "VOL": "Volkswagen", "VW": "Volkswagen",
    "FOR": "Ford", "CHE": "Chevrolet", "CHV": "Chevrolet", "DOD": "Dodge", "LAM": "Lamborghini",
    "FER": "Ferrari", "MCL": "McLaren", "NIS": "Nissan", "TOY": "Toyota", "HON": "Honda", "SUB": "Subaru",
    "MAZ": "Mazda", "MIT": "Mitsubishi", "ACU": "Acura", "LEX": "Lexus", "JAG": "Jaguar", "ALF": "Alfa Romeo",
    "ASM": "Aston Martin", "AST": "Aston Martin", "BEN": "Bentley", "BUG": "Bugatti", "KOE": "Koenigsegg",
    "LOT": "Lotus", "MAS": "Maserati", "PAG": "Pagani", "REN": "Renault", "PEU": "Peugeot", "VAU": "Vauxhall",
    "OPE": "Opel", "HYU": "Hyundai", "KIA": "Kia", "VOLVO": "Volvo", "SAA": "Saab", "ABA": "Abarth",
    "MIN": "Mini", "RAM": "Ram", "JEE": "Jeep", "TES": "Tesla", "CAD": "Cadillac", "BUI": "Buick",
    "PON": "Pontiac", "PLY": "Plymouth", "SHE": "Shelby", "HEN": "Hennessey", "RUF": "RUF", "NOB": "Noble",
}


def car_matches(q, code, extra=""):
    """Zoeken op auto: elk woord van q moet voorkomen in de code (ook met spaties i.p.v. _), de merknaam
    (AUD -> Audi) of extra (bv. motornamen). 'audi r8' vindt AUD_R8_..."""
    words = (q or "").lower().split()
    if not words:
        return True
    make = MAKES.get(code.partition("_")[0].upper(), "")
    hay = f"{code} {code.replace('_', ' ')} {make} {extra}".lower()
    return all(w in hay for w in words)


ASP_EN = {"atmosferisch": "naturally aspirated", "turbo": "turbo", "biturbo": "twin turbo",
          "compressor": "supercharged", "RST-mod": ""}


# ------------------------------------------------------------------ bronnen (SMB / lokaal)
@dataclass
class Entry:
    name: str
    is_dir: bool
    size: int = 0


def _parts(rel):
    parts = [p for p in re.split(r"[\\/]+", rel or "") if p and p != "."]
    if any(p == ".." for p in parts):
        raise HTTPException(400, "ongeldig pad")
    return parts


class GameFS:
    """Alleen-lezen bestandssysteem; paden zijn relatief en met '/'."""
    desc = ""

    def listdir(self, rel):
        raise NotImplementedError

    def open(self, rel):
        raise NotImplementedError

    def size(self, rel):
        raise NotImplementedError

    def read_bytes(self, rel):
        with self.open(rel) as f:
            return f.read()

    def write_bytes(self, rel, data):
        raise HTTPException(400, "schrijven wordt door deze bron niet ondersteund")

    def remove(self, rel):
        raise HTTPException(400, "verwijderen wordt door deze bron niet ondersteund")

    def rename(self, rel, new_rel):
        raise HTTPException(400, "hernoemen wordt door deze bron niet ondersteund")

    def find(self, rel):
        """Hoofdletterongevoelig pad opzoeken; geeft het echte pad terug of None."""
        cur = []
        for want in _parts(rel):
            try:
                names = {e.name.lower(): e.name for e in self.listdir("/".join(cur))}
            except Exception:
                return None
            real = names.get(want.lower())
            if real is None:
                return None
            cur.append(real)
        return "/".join(cur)


class LocalFS(GameFS):
    def __init__(self, root):
        self.root = Path(root)
        self.desc = f"lokaal: {root}"

    def _p(self, rel):
        return self.root.joinpath(*_parts(rel))

    def listdir(self, rel):
        out = []
        with os.scandir(self._p(rel)) as it:
            for e in it:
                try:
                    d = e.is_dir()
                    out.append(Entry(e.name, d, 0 if d else e.stat().st_size))
                except OSError:
                    continue
        return sorted(out, key=lambda e: e.name.lower())

    def open(self, rel):
        return open(self._p(rel), "rb")

    def size(self, rel):
        try:
            return self._p(rel).stat().st_size
        except OSError:
            return None

    def write_bytes(self, rel, data):
        p = self._p(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".modlab-part")
        tmp.write_bytes(data)
        os.replace(tmp, p)

    def remove(self, rel):
        self._p(rel).unlink()

    def rename(self, rel, new_rel):
        os.rename(self._p(rel), self._p(new_rel))


class SmbFS(GameFS):
    """SMB2/3 via smbprotocol (pure Python): geen mount nodig, werkt ook in een onbevoorrechte LXC."""

    def __init__(self, server, share, user, password, base="", port=445):
        if not server or not share:
            raise HTTPException(400, "server en share zijn verplicht")
        self.server, self.share = server.strip(), share.strip().strip("\\/")
        self.user, self.password = user or None, password or None
        self.base = _parts(base)
        self.port = int(port or 445)
        self.desc = f"smb://{self.server}/{self.share}" + ("/" + "/".join(self.base) if self.base else "")
        self._sm = None

    def _smb(self):
        if self._sm is None:
            try:
                import smbclient
            except ImportError:
                raise HTTPException(500, "smbprotocol ontbreekt in de container: voeg 'smbprotocol' toe aan "
                                         "requirements.txt en bouw opnieuw (docker compose up -d --build)")
            smbclient.register_session(self.server, username=self.user, password=self.password,
                                       port=self.port, connection_timeout=15)
            self._sm = smbclient
        return self._sm

    def _kw(self):
        return {"port": self.port} if self.port != 445 else {}

    def _unc(self, rel):
        return "\\\\" + self.server + "\\" + "\\".join([self.share] + self.base + _parts(rel))

    def listdir(self, rel):
        sm, out = self._smb(), []
        for e in sm.scandir(self._unc(rel), **self._kw()):
            if e.name in (".", ".."):
                continue
            try:
                d = e.is_dir()
                # grootte staat al in het mapoverzicht (end_of_file); e.stat() kost per bestand een extra
                # SMB-rondreis: bij mediapc/Cars met 700+ zips was dat ruim 10 s
                info = getattr(e, "smb_info", None)
                size = 0 if d else (int(info.end_of_file) if info is not None else e.stat().st_size)
                out.append(Entry(e.name, d, size))
            except Exception:  # OSError, maar ook SMBLinkRedirectionError (bv. Users/All Users -> C:\ProgramData)
                continue
        return sorted(out, key=lambda e: e.name.lower())

    def open(self, rel):
        return self._smb().open_file(self._unc(rel), mode="rb", **self._kw())

    def size(self, rel):
        try:
            return self._smb().stat(self._unc(rel), **self._kw()).st_size
        except OSError:
            return None


def _smb_write(self, rel, data):
    sm = self._smb()
    parent = "\\\\" + self.server + "\\" + "\\".join([self.share] + self.base + _parts(rel)[:-1])
    sm.makedirs(parent, exist_ok=True, **self._kw())
    tmp = self._unc(rel) + ".modlab-part"
    with sm.open_file(tmp, mode="wb", **self._kw()) as f:
        f.write(data)
    final = self._unc(rel)
    try:
        sm.remove(final, **self._kw())
    except OSError:
        pass
    sm.rename(tmp, final, **self._kw())


def _smb_remove(self, rel):
    self._smb().remove(self._unc(rel), **self._kw())


def _smb_rename(self, rel, new_rel):
    self._smb().rename(self._unc(rel), self._unc(new_rel), **self._kw())


SmbFS.write_bytes = _smb_write
SmbFS.remove = _smb_remove
SmbFS.rename = _smb_rename


def reset_smb_sessions():
    try:
        import smbclient
        smbclient.reset_connection_cache(fail_on_error=False)
    except Exception:
        pass


def fs_error(e):
    """Vertaal een bron-fout naar een leesbare HTTP-fout."""
    if isinstance(e, HTTPException):
        return e
    name = type(e).__name__
    msg = str(e) or name
    hint = ""
    low = (name + msg).lower()
    if any(k in low for k in ("failed to connect", "no route to host", "errno 113", "errno 111", "errno 110",
                              "network is unreachable", "host is down", "connection refused")):
        import re as _re
        m = _re.search(r"'([^']+:\d+)'", msg)
        where = f" ({m.group(1)})" if m else ""
        return HTTPException(502, f"Game-pc niet bereikbaar via SMB{where}: staat de pc aan en is hij in het netwerk? "
                                  f"Controleer ook het IP-adres en de Windows-firewall (poort 445). [{name}: {msg[:160]}]")
    if "logon" in low or "authentication" in low or "access_denied" in low or "accessdenied" in low:
        hint = " (controleer gebruikersnaam/wachtwoord en of de gebruiker leesrechten op de share heeft)"
    elif "timed out" in low or "timeout" in low or "refused" in low or "unreachable" in low or "gaierror" in low:
        hint = " (server onbereikbaar: controleer IP, poort 445 en de Windows-firewall)"
    elif "bad_network_name" in low or "no such file" in low or "not_found" in low or "object_name" in low:
        hint = " (share of map niet gevonden)"
    return HTTPException(502, f"{name}: {msg[:300]}{hint}")


# ------------------------------------------------------------------ plugin
def register(app, C, carindex, fsmod):
    CARS = C.DATA / "cars"
    CARS.mkdir(parents=True, exist_ok=True)
    CFG_FILE, IDX_FILE = C.DATA / "source.json", CARS / "index.json"
    lock = threading.Lock()
    SCAN = {"state": "idle", "done": 0, "total": 0, "error": None, "started": None, "finished": None,
            "errors": [], "message": ""}
    IDX = {"mtime": None, "data": None}
    # R8-1 (fh6synth carindex); een oudere fh6synth via MODLAB_TOOL kent dit nog niet: dan het xml-oordeel
    resolve_asp = getattr(carindex, "resolve_aspiration", None) or (lambda c: c.get("aspiration") or "")

    # ---------------------------------------------------------- config
    def load_cfg():
        try:
            return json.loads(CFG_FILE.read_text())
        except (OSError, ValueError):
            return {}

    def save_cfg(cfg):
        tmp = CFG_FILE.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # wachtwoord: alleen eigenaar
        with os.fdopen(fd, "w") as f:
            json.dump(cfg, f, indent=1)
        os.replace(tmp, CFG_FILE)

    def public_cfg(cfg):
        out = {k: v for k, v in cfg.items() if k != "password"}
        out["has_password"] = bool(cfg.get("password"))
        out.setdefault("mode", "smb")
        out.setdefault("port", 445)
        return out

    def merged(body):
        """Opgeslagen config + velden uit het formulier (leeg wachtwoord = opgeslagen houden)."""
        eff = dict(load_cfg())
        for k in ("mode", "server", "port", "share", "username", "game_path", "local_path"):
            if k in body and (body[k] not in (None, "") or k in ("game_path", "local_path")):
                eff[k] = body[k]
        if body.get("password"):
            eff["password"] = body["password"]
        return eff

    def make_fs(cfg, base=None):
        mode = cfg.get("mode") or ("local" if (C.GAME_REF or (C.DATA / "ref").is_dir()) else "smb")
        if mode == "local":
            p = cfg.get("local_path") or C.GAME_REF or str(C.DATA / "ref")
            q = Path(p).resolve()
            ok = [C.DATA.resolve()] + ([Path(C.GAME_REF).resolve()] if C.GAME_REF else [])
            if not any(q == r or r in q.parents for r in ok):
                raise HTTPException(400, f"lokaal pad moet onder {C.DATA} (of MODLAB_GAME_REF) liggen")
            if not q.is_dir():
                raise HTTPException(400, f"map bestaat niet: {q}")
            return LocalFS(q)
        gp = cfg.get("game_path", "") if base is None else base
        return SmbFS(cfg.get("server"), cfg.get("share"), cfg.get("username"), cfg.get("password"),
                     gp, cfg.get("port") or 445)

    def is_game(fs):
        return bool(fs.find("media/Audio") or fs.find("mediapc/Audio"))

    # ---------------------------------------------------------- bron-endpoints
    @app.get("/api/source")
    def source_get():
        cfg = load_cfg()
        if not cfg and (C.GAME_REF or (C.DATA / "ref").is_dir()):
            cfg = {"mode": "local", "local_path": C.GAME_REF or str(C.DATA / "ref")}
        return public_cfg(cfg)

    @app.post("/api/source")
    def source_set(body: dict):
        cfg = merged(body)
        if cfg.get("mode") not in ("smb", "local"):
            cfg["mode"] = "smb"
        cfg["port"] = int(cfg.get("port") or 445)
        cfg["game_path"] = "/".join(_parts(cfg.get("game_path", "")))
        save_cfg(cfg)
        reset_smb_sessions()
        return public_cfg(cfg)

    @app.post("/api/source/test")
    def source_test(body: dict):
        cfg = merged(body)
        try:
            fs = make_fs(cfg)
            names = [e.name for e in fs.listdir("")][:40]
            return {"ok": True, "desc": fs.desc, "entries": names, "is_game": is_game(fs)}
        except Exception as e:
            raise fs_error(e)

    @app.post("/api/source/browse")
    def source_browse(body: dict):
        """Mappen op de share bekijken om de game-map te kiezen (vanaf de share-root)."""
        cfg = merged(body)
        if cfg.get("mode") == "local":
            raise HTTPException(400, "bladeren is alleen voor SMB; vul bij 'lokaal' het pad in")
        path = "/".join(_parts(body.get("path", "")))
        try:
            fs = make_fs(cfg, base="")
            ents = fs.listdir(path)
            sub = "/".join(_parts(path))
            here = SmbFS(cfg.get("server"), cfg.get("share"), cfg.get("username"), cfg.get("password"),
                         sub, cfg.get("port") or 445)
            return {"path": sub, "parent": "/".join(_parts(path)[:-1]) if path else None,
                    "dirs": [e.name for e in ents if e.is_dir and not e.name.startswith("$")],
                    "files": sum(1 for e in ents if not e.is_dir), "is_game": is_game(here)}
        except Exception as e:
            raise fs_error(e)

    # ---------------------------------------------------------- scan
    def build_record(code, tree, rel, fs, size=None):
        raw = fs.read_bytes(rel)
        txt = raw.decode("utf-8-sig", errors="replace")
        p = carindex.parse_car_xml(txt)
        make, _, rest = code.partition("_")
        car = {"code": code, "make_code": make, "model_code": rest, "source": tree, "xml_rel": rel,
               # webronde 3 punt 6: grootte zoals in de maplijst, zodat /api/cars/refresh wijzigingen ziet zonder te lezen
               "xml_size": size if size is not None else len(raw),
               "rst_mod": p["rst"], "rpm_scalar": p.get("rpm_scalar", {}).get("Stock", ""), "props": p["props"],
               "profiles": {n: p["channels"][n]["Profile"] for n in PROFILE_CHANNELS
                            if (p["channels"].get(n) or {}).get("Profile")}}
        parts = {}
        for ch in CHANNELS:
            a = p["channels"].get(ch, {})
            for lv in LEVELS:
                eng = a.get(lv, "")
                car[f"{ch}_{lv}"] = eng
                if eng:
                    e = parts.setdefault(eng, {"name": eng, "channels": [], "levels": []})
                    if ch not in e["channels"]:
                        e["channels"].append(ch)
                    if lv not in e["levels"]:
                        e["levels"].append(lv)
        info = carindex.parse_engine_name(car["Exhaust_Stock"] or car["Engine_Stock"])
        car.update({k: info.get(k, "") for k in ("fuel", "layout", "aspiration", "era", "family")})
        # aanzuiging van de auto zelf (Turbo-/compressorprofiel in de auto-xml), niet van de generieke geluidsbank
        car["bank_aspiration"] = car["aspiration"]
        car["aspiration"] = carindex.car_aspiration(p, car["aspiration"])
        # R8-1: zegt de xml turbo/compressor, dan beslist de bank van de auto welke (Supra RZ: xml compressor, bank biturbo)
        car["xml_aspiration"] = car["aspiration"]
        car["aspiration"] = resolve_asp(car)
        car["parts"] = list(parts.values())
        return car

    def run_scan(cfg):
        try:
            fs = make_fs(cfg)
            if not is_game(fs):
                raise HTTPException(400, "geen FH6-map: media/Audio of mediapc/Audio niet gevonden "
                                         "(kies de map die 'media' en 'mediapc' bevat)")
            dirs, xmls, eng = {}, {}, {}
            for tree in TREES:
                dirs[tree] = {"cars": fs.find(f"{tree}/Audio/ModularCars"),
                              "engsynth": fs.find(f"{tree}/Audio/EngineSynth")}
            for tree in TREES:
                d = dirs[tree]["cars"]
                if d:
                    for e in fs.listdir(d):
                        if not e.is_dir and e.name.endswith("-Engine.xml"):
                            xmls[e.name[:-len("-Engine.xml")]] = (tree, f"{d}/{e.name}", e.size)
            for tree in TREES:
                d = dirs[tree]["engsynth"]
                if not d:
                    continue
                for e in fs.listdir(d):
                    low = e.name.lower()
                    if e.is_dir or not (low.endswith(".zip") or low.endswith(".xml")):
                        continue
                    ent = eng.setdefault(e.name[:-4].lower(), {"name": e.name[:-4]})
                    ent.setdefault(low[-3:], {})[tree] = {"file": e.name, "size": e.size}
            with lock:
                SCAN.update(total=len(xmls), done=0, message="auto-xml's lezen")
            cars, errs = [], []
            for i, (code, (tree, rel, size)) in enumerate(sorted(xmls.items())):
                try:
                    cars.append(build_record(code, tree, rel, fs, size))
                except Exception as e:
                    errs.append(f"{code}: {type(e).__name__}: {str(e)[:120]}")
                with lock:
                    SCAN["done"] = i + 1
            data = {"scanned": time.time(), "source": fs.desc, "dirs": dirs, "cars": cars, "engsynth": eng}
            tmp = IDX_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(data))
            os.replace(tmp, IDX_FILE)
            with lock:
                SCAN.update(state="done", finished=time.time(), errors=errs[:20],
                            message=f"{len(cars)} auto's, {len(eng)} motorbestanden"
                                    + (f", {len(errs)} xml's overgeslagen" if errs else ""))
        except Exception as e:
            with lock:
                SCAN.update(state="error", finished=time.time(), error=fs_error(e).detail)

    @app.post("/api/cars/scan")
    def scan_start():
        cfg = load_cfg()
        with lock:
            if SCAN["state"] == "running":
                raise HTTPException(409, "scan loopt al")
            SCAN.update(state="running", done=0, total=0, error=None, errors=[], message="verbinden",
                        started=time.time(), finished=None)
        threading.Thread(target=run_scan, args=(cfg,), daemon=True).start()
        return {"started": True}

    @app.get("/api/cars/scan")
    def scan_status():
        with lock:
            out = dict(SCAN)
        out["indexed"] = IDX_FILE.is_file()
        if out["indexed"]:
            d = load_index()
            out.update(cars=len(d["cars"]), scanned=d.get("scanned"), source=d.get("source"))
        return out

    # ---------------------------------------------------------- index
    def load_index():
        try:
            mt = IDX_FILE.stat().st_mtime
        except OSError:
            raise HTTPException(404, "nog geen autolijst: klik eerst op 'Scan autolijst'")
        if IDX["mtime"] != mt:
            data = json.loads(IDX_FILE.read_text())
            for c in data.get("cars") or []:  # R8-1: ook een autolijst van voor R8-1 zonder nieuwe scan
                if isinstance(c, dict):
                    c.setdefault("xml_aspiration", c.get("aspiration") or "")
                    c["aspiration"] = resolve_asp(c)
            IDX.update(mtime=mt, data=data)
        return IDX["data"]

    def get_car(code):
        if not NAME_OK.fullmatch(code or ""):
            raise HTTPException(400, "ongeldige autocode")
        d = load_index()
        car = next((c for c in d["cars"] if c["code"] == code), None)
        if not car:
            raise HTTPException(404, "auto niet gevonden")
        return d, car

    def part_files(d, name):
        """Beschikbare bestanden van een motor: {'zip': {tree: {...}}, 'xml': {...}}."""
        e = d["engsynth"].get(name.lower()) or {}
        return {"zip": e.get("zip", {}), "xml": e.get("xml", {})}

    def pick_tree(avail, want=None):
        if want in avail:
            return want
        for t in TREES:           # origineel (media) heeft voorrang, dan mediapc
            if t in avail:
                return t
        return None

    def slim(d, c):
        return {"code": c["code"], "make_code": c["make_code"], "model_code": c["model_code"],
                "layout": c["layout"], "aspiration": c["aspiration"], "era": c["era"], "family": c["family"],
                "fuel": c["fuel"], "source": c["source"], "rst_mod": c["rst_mod"],
                "exhaust": c["Exhaust_Stock"], "engines": len(c["parts"]),
                "missing": sum(1 for p in c["parts"] if not part_files(d, p["name"])["zip"])}

    @app.get("/api/cars/makes")
    def cars_makes():
        """Merkcodes -> merknaam, voor het zoekveld op alle autolijsten (ui/carsearch.js)."""
        return MAKES

    @app.get("/api/cars")
    def cars_list(q: str = "", make: str = "", layout: str = "", asp: str = "", page: int = 1, limit: int = 50):
        d = load_index()
        ql = q.strip().lower()
        out = []
        for c in d["cars"]:
            if make and c["make_code"] != make:
                continue
            if layout and c["layout"] != layout:
                continue
            if asp and c["aspiration"] != asp:
                continue
            if ql and not car_matches(ql, c["code"], c["family"] + " " + " ".join(p["name"] for p in c["parts"])):
                continue
            out.append(c)
        limit = max(1, min(int(limit), 200))
        page = max(1, int(page))
        facets = {"makes": sorted({c["make_code"] for c in d["cars"]}),
                  "layouts": sorted({c["layout"] for c in d["cars"] if c["layout"]}),
                  "aspirations": sorted({c["aspiration"] for c in d["cars"] if c["aspiration"]})}
        return {"total": len(out), "page": page, "limit": limit, "facets": facets,
                "items": [slim(d, c) for c in out[(page - 1) * limit: page * limit]]}

    @app.get("/api/cars/export")
    def cars_export(fmt: str = "csv"):
        d = load_index()
        cols = ["code", "make_code", "model_code", "source", "rst_mod", "fuel", "layout", "aspiration", "era",
                "family", "rpm_scalar"] + [f"{c}_{l}" for c in CHANNELS for l in LEVELS]
        if fmt == "json":
            body = json.dumps(d["cars"], indent=1)
            return Response(body, media_type="application/json",
                            headers={"Content-Disposition": 'attachment; filename="car_engine_index.json"'})
        buf = io.StringIO()
        w = csv.DictWriter(buf, cols, extrasaction="ignore", delimiter=";")
        w.writeheader()
        w.writerows(d["cars"])
        return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="car_engine_index.csv"'})

    # ---------------------------------------------------------- voorstellen
    def cyl_of(c):
        m = re.search(r"(\d+)", c.get("layout") or "")
        n = int(m.group(1)) if m else 0
        return n if n >= 2 else None

    def suggest_name(c):
        base = c["Exhaust_Stock"] or c["Engine_Stock"] or ""
        m = re.match(r"^([GDE])_([A-Z0-9]+)_", base)
        pre = f"{m.group(1)}_{m.group(2)}" if m else "G_V8NM"
        tail = re.sub(r"[^A-Za-z0-9]+", "_", c["code"]).strip("_")
        return f"{pre}_Mod_{tail}"

    def suggest_queries(c):
        make = MAKES.get(c["make_code"].upper(), c["make_code"])
        lay = c.get("layout") or ""
        asp = ASP_EN.get(c.get("aspiration") or "", c.get("aspiration") or "")
        code = next((t for t in re.split(r"[_\s]+", c.get("family") or "")
                     if re.fullmatch(r"[A-Z]{1,3}\d{2,4}[A-Z]?", t)), "")
        model = " ".join(t for t in re.split(r"[_\s]+", c["model_code"]) if t and not re.fullmatch(r"\d{4}", t))
        specific = []
        if model:
            specific.append(f"{make} {model} exhaust")
        if code:
            specific.append(f"{make} {code} engine exhaust")
        specific += [f"{make} {lay} {asp} exhaust rev".replace("  ", " ").strip(),
                     f"{lay} {asp} engine rev onboard".replace("  ", " ").strip()]
        generic = [f"{lay} engine revving", f"{lay} exhaust acceleration"] if lay else ["engine revving"]
        return {"queries": [q for q in dict.fromkeys(specific) if q.strip()], "generic": generic,
                "terms": [t for t in (make, code, lay, asp) if t]}

    @app.get("/api/cars/{code}")
    def car_get(code: str):
        d, c = get_car(code)
        parts = []
        for p in c["parts"]:
            f = part_files(d, p["name"])
            parts.append({**p, "zip": f["zip"], "xml": f["xml"]})
        return {**{k: v for k, v in c.items() if k not in ("parts", "props")}, "props": c["props"],
                "parts": parts, "cyl": cyl_of(c), "suggested_name": suggest_name(c),
                "suggestions": suggest_queries(c)}

    # ---------------------------------------------------------- onderdelen
    def source_fs():
        try:
            return make_fs(load_cfg())
        except Exception as e:
            raise fs_error(e)

    def car_xml_rel(c, fs=None):
        """Pad van de auto-xml zoals de game hem nu leest: mediapc wint van media. 1.16: vers opgezocht (de autolijst
        kan achterlopen, bv. na een eigen kopie of een handmatige wijziging), anders het pad uit de autolijst."""
        if fs is not None:
            try:
                for tree in ("mediapc", "media"):
                    real = fs.find(f"{tree}/Audio/ModularCars/{c['code']}-Engine.xml")
                    if real:
                        return real
            except Exception:
                pass
        return c["xml_rel"]

    def engine_rel(d, name, kind, tree=None):
        avail = part_files(d, name)[kind]
        t = pick_tree(avail, tree)
        if not t:
            raise HTTPException(404, f"{name}.{kind} niet gevonden in de game-map")
        folder = d["dirs"][t]["engsynth"]
        return f"{folder}/{avail[t]['file']}", t, avail[t]["size"]

    def check_part(c, name):
        if not NAME_OK.fullmatch(name or "") or name not in {p["name"] for p in c["parts"]}:
            raise HTTPException(400, "onbekend onderdeel voor deze auto")

    def stream_fs(fs, rel, filename, size):
        def it():
            try:
                with fs.open(rel) as f:
                    while True:
                        b = f.read(1 << 20)
                        if not b:
                            break
                        yield b
            except Exception:
                return
        headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
        if size:
            headers["Content-Length"] = str(size)
        return StreamingResponse(it(), media_type="application/octet-stream", headers=headers)

    @app.get("/api/cars/{code}/file")
    def car_file(code: str, kind: str, name: str = "", tree: str = ""):
        """Download rechtstreeks van de bron naar de browser. kind: car_xml | engine_zip | engine_xml."""
        d, c = get_car(code)
        fs = source_fs()
        if kind == "car_xml":
            rel = car_xml_rel(c, fs)
            return stream_fs(fs, rel, f"{c['code']}-Engine.xml", fs.size(rel))
        if kind in ("engine_zip", "engine_xml"):
            check_part(c, name)
            rel, t, size = engine_rel(d, name, kind[-3:], tree or None)
            return stream_fs(fs, rel, f"{name}.{kind[-3:]}", size)
        raise HTTPException(400, "kind moet car_xml, engine_zip of engine_xml zijn")

    def copy_out(fs, rel, dest: Path, size=None):
        dest.parent.mkdir(parents=True, exist_ok=True)
        if size is not None and dest.is_file() and dest.stat().st_size == size:
            return dest
        tmp = dest.with_suffix(dest.suffix + ".part")
        try:
            with fs.open(rel) as src, open(tmp, "wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
            os.replace(tmp, dest)
        finally:
            if tmp.exists():
                tmp.unlink()
        return dest

    def do_export(d, c, names):
        fs = source_fs()
        base = CARS / c["code"] / "orig"
        res = {"dir": str(base), "files": []}
        try:
            rel = car_xml_rel(c, fs)
            p = copy_out(fs, rel, base / f"{c['code']}-Engine.xml")   # 1.16: altijd vers (zelfde grootte != zelfde inhoud)
            res["car_xml"] = str(p)
            res["files"].append({"name": p.name, "path": str(p), "size": p.stat().st_size})
            for n in names:
                check_part(c, n)
                res.setdefault("engines", {})[n] = {}
                for kind in ("zip", "xml"):
                    if not part_files(d, n)[kind]:
                        continue
                    rel, t, size = engine_rel(d, n, kind)
                    p = copy_out(fs, rel, base / "EngineSynth" / f"{n}.{kind}", size)
                    res["engines"][n][kind] = str(p)
                    res["files"].append({"name": p.name, "path": str(p), "size": p.stat().st_size, "tree": t})
        except Exception as e:
            raise fs_error(e)
        return res

    @app.post("/api/cars/{code}/export")
    def car_export(code: str, body: dict):
        """Kopieer auto-xml + gekozen motoren van de bron naar de server (data/cars/<code>/orig)."""
        d, c = get_car(code)
        names = body.get("engines")
        if names in (None, "all"):
            names = [p["name"] for p in c["parts"]]
        return do_export(d, c, names)

    @app.post("/api/cars/{code}/stage")
    def car_stage(code: str, body: dict):
        """Zet de originele onderdelen klaar voor automod: sjabloon-xml + auto-xml (+ zip) van één motor."""
        d, c = get_car(code)
        ch = body.get("channel") or "Exhaust"
        lv = body.get("level") or "Stock"
        eng = c.get(f"{ch}_{lv}") or c["Exhaust_Stock"] or c["Engine_Stock"]
        if not eng:
            raise HTTPException(404, f"{ch}/{lv} heeft geen motor in de auto-xml")
        res = do_export(d, c, [eng])
        e = res["engines"][eng]
        return {"code": c["code"], "engine": eng, "channel": ch, "level": lv,
                "template_xml": e.get("xml"), "car_xml": res["car_xml"], "engine_zip": e.get("zip"),
                "name": suggest_name(c), "cyl": cyl_of(c), "layout": c["layout"], "aspiration": c["aspiration"]}

    # ---------------------------------------------------------- kandidaten
    @app.post("/api/cars/{code}/candidates")
    def car_candidates(code: str, body: dict):
        d, c = get_car(code)
        key = fsmod.api_key()
        if not key:
            raise HTTPException(400, "FREESOUND_API_KEY ontbreekt in de container")
        sg = suggest_queries(c)
        queries = [q.strip() for q in (body.get("queries") or sg["queries"]) if str(q).strip()][:5]
        group = {"queries": queries, "generic": [] if body.get("queries") else sg["generic"][:1],
                 "terms": sg["terms"]}
        try:
            hits = fsmod.search_group(group, key, log=lambda *a, **k: None)
        except Exception as e:
            raise HTTPException(502, f"{type(e).__name__}: {e}")
        top = max(1, min(int(body.get("top") or 15), 40))
        return {"queries": queries, "results": [
            {"id": s["id"], "name": s.get("name"), "license": fsmod.license_short(s.get("license")),
             "user": s.get("username"), "url": s.get("url"), "dur": round(s.get("duration") or 0, 2),
             "sr": s.get("samplerate"), "score": s["_score"], "query": s["_query"],
             "generic": s.get("_generic", False),
             "preview": (s.get("previews") or {}).get("preview-hq-mp3")} for s in hits[:top]]}

    # ---------------------------------------------------------- installeren in de game (schrijven)
    BACKUPS = C.DATA / "backups"
    ALLOWED = ("mediapc/Audio/EngineSynth", "mediapc/Audio/ModularCars")
    MANIFEST = "zipmanifest.user.xml"  # in de game-root: de ZipLoader laadt alleen zips die hierin staan

    def job_files(jid):
        if not re.fullmatch(r"[0-9a-f]{12}", jid or ""):
            raise HTTPException(400, "ongeldig job-id")
        root = C.JOBS / jid / "cfg" / "out" / "mediapc"
        if not root.is_dir():
            raise HTTPException(404, "deze build heeft geen mediapc-uitvoer (mislukt of nog bezig)")
        out = []
        for f in sorted(root.rglob("*")):
            if not f.is_file():
                continue
            rel = "mediapc/" + f.relative_to(root).as_posix()
            folder = rel.rsplit("/", 1)[0]
            if folder not in ALLOWED or not NAME_OK.fullmatch(f.name) or f.suffix.lower() not in (".zip", ".xml"):
                continue
            out.append((rel, f))
        if not out:
            raise HTTPException(400, "geen installeerbare bestanden in de build")
        return out

    def real_rel(fs, rel):
        """Bestaand pad (hoofdletterongevoelig) of het gevraagde pad als het nog niet bestaat."""
        found = fs.find(rel)
        if found:
            return found, True
        folder = rel.rsplit("/", 1)[0]
        base = fs.find(folder) or folder
        return base + "/" + rel.rsplit("/", 1)[1], False

    def game_fs():
        cfg = load_cfg()
        try:
            fs = make_fs(cfg)
            if not is_game(fs):
                raise HTTPException(400, "geen FH6-map: kies in 'Bron' de map die 'media' en 'mediapc' bevat")
            return fs
        except Exception as e:
            raise fs_error(e)

    C.game_fs = game_fs  # ook gebruikt door fh6_handling (zelfde bron-instellingen)

    def share_fs():
        """Zelfde bron, maar vanaf de root van de share (SMB) of de lokale map: voor bronmappen buiten de game."""
        try:
            return make_fs(load_cfg(), base="")
        except Exception as e:
            raise fs_error(e)

    C.share_fs = share_fs
    C.game_path = lambda: "/".join(_parts(load_cfg().get("game_path", "")))

    CHANNEL_NAMES = {"Exh": "uitlaat (Exhaust)", "Eng": "motor (Engine)", "Int": "inlaat (Intake)"}

    PART_CH = {"Exh": "Exhaust", "Eng": "Engine", "Int": "Intake"}

    CHANNEL_EN = {"Exh": "exhaust", "Eng": "engine", "Int": "intake"}

    def own_copy_warnings(cfg, plan, parts, fs, cur=None):
        """R4-2: wat er met eigen kopieën (Eigen kopie per auto) gebeurt: inhoud vervangen of niet meer gebruikt.
        plan = {kanaal: levels} (1.16: per kanaal, na het beschermen van eigen Race-banken). Geeft (nl, en)."""
        car = cfg.get("car") or {}
        code = str(cfg.get("vehicle") or car.get("engine_xml", "")[:-len("-Engine.xml")])
        is_own = getattr(C, "owncopy_is_own", None)
        if not (is_own and code):
            return [], []
        if cur is None:
            if not fs:
                return [], []
            try:
                rel = fs.find(f"mediapc/Audio/ModularCars/{car['engine_xml']}") or fs.find(f"media/Audio/ModularCars/{car['engine_xml']}")
                cur = carindex.parse_car_xml(fs.read_bytes(rel).decode("utf-8-sig", errors="replace"))["channels"] if rel else {}
            except Exception:
                return [], []
        out, out_en, seen = [], [], set()
        for p_ in parts:
            new = f"{cfg['name']}_{p_}"
            levels = (plan or {}).get(PART_CH[p_]) or []
            for lv in levels:
                old = (cur.get(PART_CH[p_]) or {}).get(lv, "")
                if not old or not is_own(code, old) or (old, new) in seen:
                    continue
                seen.add((old, new))
                lvs = ", ".join(x for x in levels if (cur.get(PART_CH[p_]) or {}).get(x, "") == old)
                if old.lower() == new.lower():
                    out.append(f"vervangt de inhoud van eigen kopie {old} ({lvs}); de vorige inhoud gaat in de back-up")
                    out_en.append(f"replaces the content of own copy {old} ({lvs}); the previous content goes into the backup")
                else:
                    out.append(f"eigen kopie {old} ({lvs}) wordt vervangen door {new}; {old} blijft in de game "
                               f"staan maar wordt op die levels niet meer gebruikt")
                    out_en.append(f"own copy {old} ({lvs}) is replaced by {new}; {old} stays in the game "
                                  f"but is no longer used on those levels")
        return out, out_en

    def mediapc_banks(fs):
        """Lui: set van zipnamen (lowercase, zonder .zip) in mediapc/Audio/EngineSynth (één maplijst)."""
        box = {}

        def has(name):
            if "s" not in box:
                try:
                    es = fs.find("mediapc/Audio/EngineSynth")
                    box["s"] = {e.name[:-4].lower() for e in fs.listdir(es) if e.name.lower().endswith(".zip")} if es else set()
                except Exception:
                    box["s"] = set()
            return str(name or "").lower() in box["s"]
        return has

    def level_plan(fs, code, engine_xml, new_names, levels, explicit=False):
        """1.16: plan op de auto-xml zoals de game hem NU leest (mediapc wint van media): per kanaal de levels die de
        nieuwe banken krijgen; eigen Race-banken blijven staan tenzij explicit. None als de auto-xml niet bestaat."""
        rel = fs.find(f"mediapc/Audio/ModularCars/{engine_xml}") or fs.find(f"media/Audio/ModularCars/{engine_xml}")
        if not rel:
            return None
        raw = fs.read_bytes(rel)
        cur = carindex.parse_car_xml(raw.decode("utf-8-sig", errors="replace"))["channels"]
        plan, kept = OC.race_keep(code, cur, new_names, levels, explicit, mediapc_banks(fs))
        data, changed = OC.apply_levels_bytes(raw, new_names, plan)
        return {"rel": rel, "tree": rel.split("/", 1)[0].lower(), "raw": raw, "cur": cur, "plan": plan, "kept": kept,
                "data": data, "changed": changed}

    def cars_level_plan(code, engine_xml, new_names, levels, explicit=False):
        """Voor de werkbank (bouwen): level_plan op de game-bron; None als de bron of de auto-xml er niet is."""
        if not (NAME_OK.fullmatch(code or "") and NAME_OK.fullmatch(engine_xml or "")):
            return None
        return level_plan(game_fs(), code, engine_xml, new_names, levels, explicit)

    C.cars_level_plan = cars_level_plan

    def car_merge(cfg, fs, replace_race=False):
        """1.16: wat installeren met de auto-xml doet. De auto-xml in de build is een kopie van toen; die wordt niet meer
        in zijn geheel geschreven. Alleen de levels van de gebouwde kanalen gaan naar de nieuwe banken, op de huidige
        auto-xml in de game. Zo blijft alles wat sindsdien veranderde staan (een eigen Race-motor, Geluid per auto,
        een andere mod). Een eigen Race-bank blijft staan, tenzij uitdrukkelijk gekozen (car.replace_own_race in de
        build of replace_race bij installeren). None als de build geen auto-xml raakt."""
        car = cfg.get("car") or {}
        name = cfg.get("name")
        if not car.get("engine_xml") or not name:
            return None
        parts = [p for p in (cfg.get("channels") or {}) if p in PART_CH]
        if not parts:
            return None
        code = str(cfg.get("vehicle") or car["engine_xml"][:-len("-Engine.xml")])
        new = {PART_CH[p]: f"{name}_{p}" for p in parts}
        lv_all = [lv for lv in LEVELS if lv in (car.get("levels") or LEVELS)]
        lbc = car.get("levels_by_channel") if isinstance(car.get("levels_by_channel"), dict) else {}
        want = {ch: [lv for lv in LEVELS if lv in (lbc[ch] if isinstance(lbc.get(ch), list) else lv_all)] for ch in new}
        explicit = bool(car.get("replace_own_race")) or bool(replace_race)
        out = {"code": code, "parts": parts, "new": new, "plan": want, "kept": [], "explicit": explicit, "rel": None,
               "data": None, "cur": None, "changed": []}
        if fs is not None and NAME_OK.fullmatch(car["engine_xml"]):
            got = level_plan(fs, code, car["engine_xml"], new, want, explicit)
            if got:
                out.update(got)
        return out

    def lv_text(levels, en=False):
        if len(levels) == 4:
            return f"{'all' if en else 'alle'} 4 levels ({', '.join(levels)})"
        return ("level " if len(levels) == 1 else "levels ") + ", ".join(levels)

    def install_effect(jid, fs=None, mg=None, replace_race=False):
        """Wat de build in de auto-xml verandert, in gewone woorden (welk kanaal, welke levels, welke motor).
        1.16: per kanaal; eigen Race-banken die blijven staan worden genoemd."""
        try:
            cfg = json.loads((C.JOBS / jid / "cfg" / "config.json").read_text())
        except (OSError, ValueError):
            return None
        if mg is None:
            try:
                mg = car_merge(cfg, fs, replace_race)
            except Exception:
                mg = car_merge(cfg, None, replace_race)
        if not mg:
            return None
        car, parts, plan = cfg["car"], mg["parts"], mg["plan"]
        levels = [lv for lv in LEVELS if any(lv in (plan.get(PART_CH[p]) or []) for p in parts)]
        if not levels and not mg.get("kept"):
            return None
        same = all((plan.get(PART_CH[p]) or []) == (plan.get(PART_CH[parts[0]]) or []) for p in parts)
        if not levels:   # alleen Race gekozen en dat is een eigen Race-bank die blijft staan
            what, what_en = "geen enkel level krijgt deze build", "no level gets this build"
        elif same:
            what = "; ".join(f"{CHANNEL_NAMES[p]} -> {cfg['name']}_{p}" for p in parts) + f", op {lv_text(levels)}"
            what_en = "; ".join(f"{CHANNEL_EN[p]} -> {cfg['name']}_{p}" for p in parts) + f", on {lv_text(levels, True)}"
        else:
            what = "; ".join(f"{CHANNEL_NAMES[p]} -> {cfg['name']}_{p} op {lv_text(plan.get(PART_CH[p]) or [])}"
                             for p in parts if plan.get(PART_CH[p]))
            what_en = "; ".join(f"{CHANNEL_EN[p]} -> {cfg['name']}_{p} on {lv_text(plan.get(PART_CH[p]) or [], True)}"
                                for p in parts if plan.get(PART_CH[p]))
        txt, txt_en = f"{car['engine_xml']}: {what}.", f"{car['engine_xml']}: {what_en}."
        if any(x in levels for x in ("Sport", "Race")):
            if {"Sport", "Race"} <= set(levels):
                txt += " Ook de Sport- en Race-upgrades in de game krijgen dit geluid."
                txt_en += " The Sport and Race upgrades in the game get this sound too."
            else:
                up = [x for x in ("Sport", "Race") if x in levels]
                txt += f" Ook de {' en '.join(up)}-upgrade krijgt dit geluid."
                txt_en += f" The {' and '.join(up)} upgrade gets this sound too."
        k_nl, k_en = OC.kept_text(mg.get("kept"))
        if k_nl:
            txt += " " + k_nl + " Vink 'ook eigen Race-bank vervangen' aan om die toch te vervangen."
            txt_en += " " + k_en + " Tick 'also replace own Race bank' to replace it anyway."
        if mg.get("rel"):
            txt += (f" Alleen deze levels worden aangepast in de huidige auto-xml van de game ({mg['tree']}); "
                    "de rest blijft zoals het nu is.")
            txt_en += (f" Only these levels are changed in the game's current car XML ({mg['tree']}); "
                       "everything else stays as it is now.")
        warn, warn_en = own_copy_warnings(cfg, plan, parts, fs, mg.get("cur"))
        if warn:
            txt += " Eigen kopie: " + "; ".join(warn) + "."
            txt_en += " Own copy: " + "; ".join(warn_en) + "."
        return {"text": txt, "text_en": txt_en, "levels": levels, "levels_by_channel": plan, "parts": parts,
                "car_xml": car["engine_xml"], "vehicle": cfg.get("vehicle"), "engine": cfg["name"],
                "own_copy": bool(cfg.get("own_copy")), "own_copy_warnings": warn, "own_copy_warnings_en": warn_en,
                "race_kept": mg.get("kept") or [], "replace_own_race": bool(mg.get("explicit")),
                "merged": bool(mg.get("rel"))}

    def reindex_paths(fs, rels):
        """Autolijst bijwerken voor gewijzigde game-bestanden (na installeren of terugzetten): auto-records van
        gewijzigde ModularCars-xml's en de mediapc-bestanden in EngineSynth. Zo tonen FH6 Audio, Geluid per auto en
        Eigen kopie per auto meteen de echte toestand, zonder 'Scan autolijst'."""
        try:
            d = json.loads(IDX_FILE.read_text())
        except (OSError, ValueError):
            return False
        changed = False
        eng = d.setdefault("engsynth", {})
        codes = set()
        for t in rels:
            norm = t.replace("\\", "/")
            low = norm.lower()
            name = norm.rsplit("/", 1)[-1]
            if low.startswith("mediapc/audio/enginesynth/") and low.endswith((".zip", ".xml")):
                ext, key = low[-3:], name[:-4].lower()
                real = fs.find(norm)
                if real:
                    ent = eng.setdefault(key, {"name": name[:-4]})
                    ent.setdefault(ext, {})["mediapc"] = {"file": real.rsplit("/", 1)[-1], "size": fs.size(real) or 0}
                elif key in eng and ext in eng[key]:
                    eng[key][ext].pop("mediapc", None)
                    if not eng[key][ext]:
                        eng[key].pop(ext)
                    if set(eng[key]) <= {"name"}:
                        eng.pop(key)
                changed = True
            elif "/audio/modularcars/" in low and low.endswith("-engine.xml"):
                codes.add(name[:-len("-Engine.xml")])
        for code in codes:
            rec = None
            for tree in ("mediapc", "media"):
                real = fs.find(f"{tree}/Audio/ModularCars/{code}-Engine.xml")
                if real:
                    try:
                        rec = build_record(code, tree, real, fs)
                    except Exception:
                        rec = None
                    break
            for k, c in enumerate(d.get("cars") or []):
                if rec and c.get("code", "").lower() == code.lower():
                    d["cars"][k] = {**c, **rec}
                    changed = True
                    break
        if changed:
            d["updated"] = time.time()  # webronde 3: 'bijgewerkt' naast 'gescand' tonen
            with lock:
                tmp = IDX_FILE.with_suffix(".tmp")
                tmp.write_text(json.dumps(d))
                os.replace(tmp, IDX_FILE)
        return changed

    C.reindex_paths = reindex_paths
    refresh_lock = threading.Lock()

    def refresh_index(fs):
        """Webronde 3 punt 6: snelle controle zonder volledige scan. Twee maplijsten (mediapc ModularCars en
        EngineSynth) tegen de autolijst: auto-xml's en motorbestanden die erbij kwamen, verdwenen of een andere
        grootte hebben (installaties, Vortex, met de hand) worden opnieuw gelezen via reindex_paths."""
        try:
            d = json.loads(IDX_FILE.read_text())
        except (OSError, ValueError):
            raise HTTPException(404, "nog geen autolijst: klik eerst op 'Scan autolijst'")
        now = {}
        mc = fs.find("mediapc/Audio/ModularCars")
        for e in fs.listdir(mc) if mc else []:
            if not e.is_dir and e.name.endswith("-Engine.xml"):
                now[e.name[:-len("-Engine.xml")].lower()] = (f"{mc}/{e.name}", e.size)
        cars_rels = []
        for c in d.get("cars") or []:
            code = str(c.get("code") or "")
            got = now.get(code.lower())
            if c.get("source") == "mediapc":
                if not got:  # niet meer in mediapc: de auto gebruikt weer de media-versie
                    cars_rels.append(f"mediapc/Audio/ModularCars/{code}-Engine.xml")
                elif c.get("xml_size") != got[1]:
                    cars_rels.append(got[0])
            elif got:
                cars_rels.append(got[0])
        eng_rels = []
        eng = d.get("engsynth") or {}
        have = {}
        es = fs.find("mediapc/Audio/EngineSynth")
        for e in fs.listdir(es) if es else []:
            low = e.name.lower()
            if not e.is_dir and low.endswith((".zip", ".xml")):
                have[(low[:-4], low[-3:])] = (f"{es}/{e.name}", e.size)
        for (key, ext), (rel, size) in have.items():
            if ((((eng.get(key) or {}).get(ext)) or {}).get("mediapc") or {}).get("size") != size:
                eng_rels.append(rel)
        for key, ent in eng.items():
            for ext in ("zip", "xml"):
                if "mediapc" in (ent.get(ext) or {}) and (key, ext) not in have:
                    eng_rels.append(f"mediapc/Audio/EngineSynth/{ent.get('name') or key}.{ext}")
        if cars_rels or eng_rels:
            reindex_paths(fs, cars_rels + eng_rels)
        return {"changed_cars": len(cars_rels), "changed_files": len(eng_rels), "checked": time.time(),
                "mediapc_cars": len(now)}

    @app.post("/api/cars/refresh")
    def cars_refresh():
        if not IDX_FILE.is_file():
            raise HTTPException(404, "nog geen autolijst: klik eerst op 'Scan autolijst'")
        with lock:
            if SCAN["state"] == "running":
                return {"skipped": True, "changed_cars": 0, "changed_files": 0}
        if not refresh_lock.acquire(blocking=False):
            return {"skipped": True, "changed_cars": 0, "changed_files": 0}
        try:
            fs = game_fs()
            try:
                return refresh_index(fs)
            except HTTPException:
                raise
            except Exception as e:
                raise fs_error(e)
        finally:
            refresh_lock.release()

    @app.post("/api/game/install")
    def game_install(body: dict):
        """Schrijf de bestanden van een build naar <game>/mediapc/Audio/{EngineSynth,ModularCars}.
        dry_run=true toont alleen wat er zou gebeuren. Overschreven bestanden worden eerst op de server bewaard."""
        jid = str(body.get("job_id") or "")
        files = job_files(jid)
        dry = bool(body.get("dry_run", True))
        fs = game_fs()
        plan = []
        try:
            for rel, f in files:
                target, exists = real_rel(fs, rel)
                plan.append({"rel": rel, "target": target, "exists": exists, "size": f.stat().st_size,
                             "old_size": fs.size(target) if exists else None, "local": f})
        except Exception as e:
            raise fs_error(e)
        # 1.16: de auto-xml van de build is een kopie van toen. Niet die schrijven, maar alleen de levels van deze build
        # toepassen op de huidige auto-xml in de game: wat sindsdien veranderde (een eigen Race-motor, Geluid per
        # auto, een andere mod) blijft staan, en een eigen Race-bank alleen vervangen als dat gekozen is.
        try:
            cfg = json.loads((C.JOBS / jid / "cfg" / "config.json").read_text())
        except (OSError, ValueError):
            cfg = {}
        try:
            mg = car_merge(cfg, fs, body.get("replace_own_race"))
        except HTTPException:
            raise
        except Exception as e:
            raise fs_error(e)
        if mg and mg.get("data") is not None:
            want_rel = f"mediapc/Audio/ModularCars/{cfg['car']['engine_xml']}"
            row = next((p for p in plan if p["rel"].lower() == want_rel.lower()), None)
            if row is None:   # build zonder auto-xml in de uitvoer: toch de levels zetten
                try:
                    target, exists = real_rel(fs, want_rel)
                    row = {"rel": want_rel, "target": target, "exists": exists, "size": 0,
                           "old_size": fs.size(target) if exists else None, "local": None}
                except Exception as e:
                    raise fs_error(e)
                plan.append(row)
            row["data"], row["size"] = mg["data"], len(mg["data"])
            kn, ke = OC.kept_text(mg.get("kept"))
            nch = len(mg["changed"])
            row["note"] = ("alleen de levels van deze build aangepast in de huidige auto-xml"
                           + (f" ({nch} wijziging{'en' if nch != 1 else ''})" if nch else " (verandert niets)")
                           + (f"; {kn[:-1]}" if kn else ""))
            row["note_en"] = ("only this build's levels changed in the current car XML"
                              + (f" ({nch} change{'s' if nch != 1 else ''})" if nch else " (changes nothing)")
                              + (f"; {ke[:-1]}" if ke else ""))
        # zipmanifest.user.xml: nieuwe/gewijzigde zips moeten erin staan (path, directory-offset, grootte)
        mf, mf_note = None, None
        zips = [p for p in plan if p["rel"].startswith("mediapc/Audio/EngineSynth/") and p["rel"].lower().endswith(".zip")]
        if zips and body.get("manifest", True):
            try:
                import zipmanifest
                ents = [zipmanifest.entry(str(p["local"]), "mediapc/audio/enginesynth/" + p["local"].name) for p in zips]
                real = fs.find(MANIFEST)
                if real:
                    raw = fs.read_bytes(real)
                    new, added, changed = zipmanifest.apply_bytes(raw, ents)
                    mf = {"target": real, "raw": raw, "new": new, "added": added, "changed": changed}
                else:
                    mf_note = MANIFEST + " niet gevonden in de game-map: niet bijgewerkt (de zips worden dan mogelijk niet geladen)"
            except HTTPException:
                raise
            except Exception as e:
                raise fs_error(e)
        view = [{k: v for k, v in p.items() if k not in ("local", "data")} for p in plan]
        if mf:
            todo = mf["added"] + mf["changed"]
            view.append({"rel": MANIFEST, "target": mf["target"], "exists": True, "size": len(mf["new"]),
                         "old_size": len(mf["raw"]),
                         "note": (f"{mf['added']} zip(s) toevoegen, {mf['changed']} bijwerken" if todo else "al correct, ongewijzigd")})
        effect = install_effect(jid, fs, mg)
        if dry:
            try:
                running = G.game_running(fs)
            except Exception:  # alleen informatie bij een proefrun
                running = None
            return {"dry_run": True, "source": fs.desc, "files": view, "manifest_note": mf_note, "effect": effect,
                    "game_running": running}
        G.refuse_if_running(fs)  # de game houdt zips open en leest de xml's bij het laden: eerst afsluiten
        stamp = time.strftime("%Y%m%d_%H%M%S")
        n = 1
        while (BACKUPS / stamp).exists():  # zelfde seconde als een andere back-up: niet overschrijven
            n += 1
            stamp = time.strftime("%Y%m%d_%H%M%S") + f"_{n}"
        bdir = BACKUPS / stamp
        (bdir / "files").mkdir(parents=True, exist_ok=True)
        manifest = {"id": stamp, "job": body.get("job_id"), "source": fs.desc, "created": time.time(),
                    "backed_up": [], "added": [], "written": []}
        try:
            for p in plan:
                if p["exists"]:
                    dst = bdir / "files" / p["target"]
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    copy_out(fs, p["target"], dst)
                    manifest["backed_up"].append(p["target"])
                data = p["data"] if p.get("data") is not None else p["local"].read_bytes()
                fs.write_bytes(p["target"], data)
                if fs.size(p["target"]) != len(data):
                    raise HTTPException(502, f"controle mislukt: {p['target']} heeft na het schrijven een andere grootte")
                (manifest["written"] if p["exists"] else manifest["added"]).append(p["target"])
                (bdir / "manifest.json").write_text(json.dumps(manifest, indent=1))
            if mf and (mf["added"] or mf["changed"]):
                dst = bdir / "files" / mf["target"]
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_bytes(mf["raw"])
                manifest["backed_up"].append(mf["target"])
                fs.write_bytes(mf["target"], mf["new"])
                if fs.size(mf["target"]) != len(mf["new"]):
                    raise HTTPException(502, f"controle mislukt: {mf['target']} heeft na het schrijven een andere grootte")
                manifest["written"].append(mf["target"])
        except Exception as e:
            (bdir / "manifest.json").write_text(json.dumps({**manifest, "error": str(e)[:300]}, indent=1))
            raise fs_error(e)
        (bdir / "manifest.json").write_text(json.dumps(manifest, indent=1))
        try:
            reindex_paths(fs, manifest["written"] + manifest["added"])
        except Exception:
            pass  # alleen gemak: 'Scan autolijst' blijft werken
        if effect and effect.get("own_copy") and getattr(C, "owncopy_register", None):
            C.owncopy_register("audio", [f"{effect['engine']}_{p_}" for p_ in effect["parts"]], f"build {body.get('job_id')}",
                               car=effect.get("vehicle"))
        return {"dry_run": False, "backup": stamp, "files": view, "source": fs.desc, "manifest_note": mf_note,
                "written": len(manifest["written"]) + len(manifest["added"]), "effect": effect}

    def read_manifest(bid):
        if not re.fullmatch(r"\d{8}_\d{6}(_\d{1,3})?", bid or ""):
            raise HTTPException(400, "ongeldig back-up-id")
        try:
            return BACKUPS / bid, json.loads((BACKUPS / bid / "manifest.json").read_text())
        except (OSError, ValueError):
            raise HTTPException(404, "back-up niet gevonden")

    @app.get("/api/game/backups")
    def game_backups():
        out = []
        for m in sorted(BACKUPS.glob("*/manifest.json"), reverse=True):
            try:
                j = json.loads(m.read_text())
                out.append({"id": j["id"], "job": j.get("job"), "label": j.get("label"), "source": j.get("source"),
                            "overwritten": len(j.get("backed_up", [])), "added": len(j.get("added", [])),
                            "restored": bool(j.get("restored")), "error": j.get("error")})
            except (OSError, ValueError, KeyError):
                continue
        return out

    @app.post("/api/game/restore")
    def game_restore(body: dict):
        """Zet een installatie terug: originelen terugschrijven, nieuw toegevoegde bestanden verwijderen."""
        bdir, man = read_manifest(str(body.get("id") or ""))
        fs = game_fs()
        G.refuse_if_running(fs)
        done = []
        try:
            for rel in man.get("backed_up", []):
                if rel.lower() == MANIFEST.lower():
                    # 1.15: nooit het hele manifest van toen terugzetten (dan verdwijnen later geïnstalleerde mods):
                    # alleen de regels van de zips die deze installatie schreef/toevoegde
                    keys = {G.manifest_key(r) for r in man.get("added", []) + man.get("written", []) + man.get("backed_up", [])
                            if r.lower().endswith(".zip")}
                    real = fs.find(rel)
                    if not real:   # manifest is weg: niets van andere mods te verliezen
                        fs.write_bytes(rel, (bdir / "files" / rel).read_bytes())
                        done.append("terug: " + rel)
                        continue
                    if not keys:
                        continue
                    cur = fs.read_bytes(real)
                    new, ch = G.manifest_restore_lines(cur, (bdir / "files" / rel).read_bytes(), lambda k: k in keys)
                    if new != cur:
                        fs.write_bytes(real, new)
                        done.append(f"zipmanifest: {len(ch)} regel(s) van deze installatie teruggezet, de rest ongemoeid")
                    continue
                if rel.rsplit("/", 1)[0] not in ALLOWED_REAL(man):
                    continue
                fs.write_bytes(rel, (bdir / "files" / rel).read_bytes())
                done.append("terug: " + rel)
            for rel in man.get("added", []):
                if rel.rsplit("/", 1)[0] not in ALLOWED_REAL(man):
                    continue
                if fs.find(rel):
                    fs.remove(fs.find(rel))
                    done.append("verwijderd: " + rel)
        except Exception as e:
            raise fs_error(e)
        man["restored"] = time.time()
        (bdir / "manifest.json").write_text(json.dumps(man, indent=1))
        try:
            reindex_paths(fs, [a.split(": ", 1)[1] for a in done if not a.startswith("zipmanifest:")])
        except Exception:
            pass
        back = [a[len("terug: "):] for a in done if a.startswith("terug: ")] + \
            [MANIFEST for a in done if a.startswith("zipmanifest:")]
        gone = [a[len("verwijderd: "):] for a in done if a.startswith("verwijderd: ")]
        baks = [g for g in gone if g.lower().endswith(".bak")]
        return {"restored": True, "actions": done, "files_restored": len(back),
                "files_removed": len(gone) - len(baks), "bak_removed": len(baks), "summary": restore_summary(back, gone)}

    def restore_summary(back, gone):
        """'1 bestand teruggezet (…-Engine.xml), .bak opgeruimd' i.p.v. '2 acties'."""
        baks = [g for g in gone if g.lower().endswith(".bak")]
        new = [g for g in gone if not g.lower().endswith(".bak")]
        name = lambda p: p.rsplit("/", 1)[-1]
        parts = []
        if back:
            parts.append(f"{len(back)} bestand{'en' if len(back) != 1 else ''} teruggezet naar de vorige versie"
                         + (f" ({', '.join(name(b) for b in back[:3])}{', …' if len(back) > 3 else ''})" if back else ""))
        if new:
            parts.append(f"{len(new)} toegevoegd bestand{'en' if len(new) != 1 else ''} verwijderd"
                         + f" ({', '.join(name(n) for n in new[:3])}{', …' if len(new) > 3 else ''})")
        if baks:
            parts.append(f"{len(baks)} .bak-kopie{'ën' if len(baks) != 1 else ''} opgeruimd")
        return "; ".join(parts) or "niets te doen (alles stond al terug)"

    def ALLOWED_REAL(man):
        # mappen in de back-up kunnen met andere hoofdletters zijn opgeslagen: vergelijk hoofdletterongevoelig
        return {r.rsplit("/", 1)[0] for r in (man.get("backed_up", []) + man.get("added", []))
                if r.rsplit("/", 1)[0].lower() in {a.lower() for a in ALLOWED}}

    # ---------------------------------------------------------- hook voor audio_workbench: auto als basis
    def export_for_base(code, engine=None, tree=None):
        """Kopieer auto-xml + gekozen motor (zip + EngineSynth-xml) naar de server als basis.

        Originele game-zips in 'media' zijn door de game versleuteld (zip-methode 22) en niet te lezen. 'mediapc'
        bevat gewone zips en wint in de game toch van 'media'; daarom wordt de eerste leesbare zip gebruikt
        (mediapc eerst, tenzij een tree is gekozen). Is geen enkele zip leesbaar, dan komt engine_zip leeg terug
        en kan de basis alleen uit de XML's bestaan."""
        try:
            import ziputil
        except ImportError:
            ziputil = None
        d, c = get_car(code)
        eng = engine or c["Exhaust_Stock"] or c["Engine_Stock"]
        if not eng:
            raise HTTPException(404, "deze auto heeft geen Stock-motor in de auto-xml")
        check_part(c, eng)
        if tree and tree not in TREES:
            raise HTTPException(400, "tree moet media of mediapc zijn")
        fs = source_fs()
        base = CARS / c["code"] / "orig"
        out = {"code": c["code"], "engine": eng, "cyl": cyl_of(c), "suggested_name": suggest_name(c),
               "engine_zip": None, "zip_tree": None, "xml_tree": None, "tried": []}
        try:
            rel = car_xml_rel(c, fs)
            # 1.16: de auto-xml altijd vers: met een cache op grootte kon een oude versie (bv. Race nog naar een
            # andere bank) als basis dienen; installeren zette die dan terug
            out["car_xml"] = str(copy_out(fs, rel, base / f"{c['code']}-Engine.xml"))
            zips = part_files(d, eng)["zip"]
            for t in ([tree] if tree else ["mediapc", "media"]):
                if t not in zips:
                    continue
                rel, _, size = engine_rel(d, eng, "zip", t)
                zp = copy_out(fs, rel, base / "EngineSynth" / f"{eng}.{t}.zip", size)
                enc = bool(ziputil and ziputil.is_game_encrypted(zp))
                out["tried"].append({"tree": t, "encrypted": enc})
                if not enc:
                    shutil.copyfile(zp, base / "EngineSynth" / f"{eng}.zip")
                    out["engine_zip"], out["zip_tree"] = str(base / "EngineSynth" / f"{eng}.zip"), t
                    break
            xmls = part_files(d, eng)["xml"]
            xt = out["zip_tree"] if out["zip_tree"] in xmls else pick_tree(xmls, tree)
            if not xt:
                raise HTTPException(404, f"{eng}: EngineSynth-xml ontbreekt in de game-map")
            rel, _, size = engine_rel(d, eng, "xml", xt)
            out["engine_xml"], out["xml_tree"] = str(copy_out(fs, rel, base / "EngineSynth" / f"{eng}.xml", size)), xt
        except HTTPException:
            raise
        except Exception as e:
            raise fs_error(e)
        return out

    C.cars_export_for_base = export_for_base

    def engine_rpm(code, engine=None):
        """MinRPM/MaxRPM uit de EngineSynth-xml van een motor van de auto (standaard Exhaust Stock), zoals de game die
        leest (mediapc wint van media): het toerentalbereik van die bank. Ronde 9 (1.3): doel voor 'hoog toerental
        aanvullen' en 'Acc tot X van Y rpm'. Leest alleen de kleine xml (gecachet naast de basis-export)."""
        d, c = get_car(code)
        eng = engine or c["Exhaust_Stock"] or c["Engine_Stock"]
        if not eng:
            raise HTTPException(404, "deze auto heeft geen Stock-motor in de auto-xml")
        check_part(c, eng)
        xmls = part_files(d, eng)["xml"]
        xt = pick_tree(xmls, "mediapc")
        if not xt:
            raise HTTPException(404, f"{eng}: EngineSynth-xml ontbreekt in de game-map")
        rel, _, size = engine_rel(d, eng, "xml", xt)
        try:
            p = copy_out(source_fs(), rel, CARS / c["code"] / "orig" / "EngineSynth" / f"{eng}.{xt}.xml", size)
            text = p.read_bytes().decode("utf-8-sig", errors="replace")
        except HTTPException:
            raise
        except Exception as e:
            raise fs_error(e)
        out = {"engine": eng, "tree": xt, "min": None, "max": None}
        for key in ("MinRPM", "MaxRPM"):
            m = re.search(r"\b" + key + r"""\s*=\s*["']\s*([\d.]+)""", text)
            if m:
                out[key[:3].lower()] = int(float(m.group(1)))
        return out

    @app.get("/api/cars/{code}/engine-rpm")
    def car_engine_rpm(code: str, engine: str = ""):
        return engine_rpm(code, engine or None)

    def engine_exists(name):
        try:
            d = load_index()
        except HTTPException:
            return False
        low = name.lower()
        return low in d["engsynth"] or any((low + sfx) in d["engsynth"] for sfx in ("_exh", "_eng", "_int"))

    C.engine_exists = engine_exists
