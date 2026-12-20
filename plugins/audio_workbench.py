"""Engine Audio Workbench: ZIP-bankbeheer, vergelijking, templates en build/export."""
from __future__ import annotations

import asyncio
import hashlib
import os
import threading
import json
from contextlib import closing
import re
import shutil
import time
import uuid
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from fastapi import File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

ID = "audio_workbench"
NAME = "Engine Audio Workbench"
SCRIPT = "fh6synth.py"
SAFE = re.compile(r"[^A-Za-z0-9._-]+")




# Spektakellaag (vendor/fh6synth/spectacle.py): 'dec' = alleen plofjes/crackles bij gas los, Acc en idle onveranderd.
SPECTACLE_DEC = {"drive": 1.0, "low_shelf_db": 0, "pop_density": 3.5, "pop_level_db": -3.0, "crackle": 0.5,
                 "idle_pops": 0}


def spectacle_value(v):
    """'dec' | 'mild' | 'race' | dict -> waarde voor channel['spectacle']; '', 'off', None, False -> None."""
    if v in (None, "", False, "off", "uit"):
        return None
    if v is True or v == "dec":
        return dict(SPECTACLE_DEC)
    if v in ("mild", "race"):
        return v
    if isinstance(v, dict):
        out = {}
        for k, lo, hi in (("drive", 1.0, 4.0), ("low_shelf_db", 0, 9), ("pop_density", 0, 12), ("pop_level_db", -24, 6),
                          ("crackle", 0, 1), ("idle_pops", 0, 2)):
            try:
                x = float(v.get(k, SPECTACLE_DEC[k]))
            except (TypeError, ValueError):
                raise HTTPException(400, f"Ongeldige spektakelwaarde {k}")
            if not lo <= x <= hi:
                raise HTTPException(400, f"Spektakel {k} moet tussen {lo} en {hi} liggen")
            out[k] = x
        return out
    raise HTTPException(400, "Spektakel: kies dec, mild, race of uit")

def clean_regions(regions):
    """R6-4: het geknipte stuk per rol van een ruwe opname (tijd in de opname, toerental zoals de build het kreeg),
    bewaard in raw/index.json zodat 'Aanbevolen' in Opname zoeken het later toont. Alleen bekende velden, binnen
    redelijke grenzen; een stuk zonder geldige tijd houdt alleen het toerental."""
    out = []
    for g in (regions or [])[:12] if isinstance(regions, list) else []:
        if not isinstance(g, dict) or not str(g.get("role") or "").strip():
            continue
        reg = {"role": str(g["role"]).strip()[:40]}
        for k, lo, hi in (("start", 0, 36000), ("end", 0, 36000), ("rpm_start", 100, 20000), ("rpm_end", 100, 20000),
                          ("rpm", 100, 20000)):
            try:
                v = float(g.get(k))
            except (TypeError, ValueError):
                continue
            if lo <= v <= hi:
                reg[k] = round(v, 2) if k in ("start", "end") else int(round(v))
        if not ("start" in reg and "end" in reg and reg["end"] > reg["start"]):
            reg.pop("start", None)
            reg.pop("end", None)
        out.append(reg)
    return out

def register(app, C):
    from plugins import fh6_audio as audio
    from plugins import fh6_owncopy as OC
    core, an, msadpcm, carindex, zipmanifest, _ = audio._import_tool(C)
    import ziputil  # staat in C.TOOL (sys.path via _import_tool)
    import buildsrc
    ROOT = C.DATA / "audio-workbench"
    BANKS, ASSETS = ROOT / "banks", ROOT / "assets"
    BANKS.mkdir(parents=True, exist_ok=True)
    ASSETS.mkdir(parents=True, exist_ok=True)

    def clean(value, fallback="bank"):
        value = SAFE.sub("_", Path(str(value or fallback)).name).strip("._-")
        return value[:100] or fallback

    def vehicle_dir(value, create=True):
        name = clean(value, "default_vehicle")
        folder = ASSETS / name
        if create:
            folder.mkdir(parents=True, exist_ok=True)
        return folder

    def bank_dir(bid):
        if not re.fullmatch(r"[0-9a-f]{12}", bid or ""):
            raise HTTPException(400, "Ongeldig bank-ID.")
        d = BANKS / bid
        if not (d / "meta.json").is_file():
            raise HTTPException(404, "Bank niet gevonden.")
        return d

    CHANNEL_SUFFIX = re.compile(r"_(Exh|Eng|Int|InL|InR)$", re.I)
    PART_CODES = ("Exh", "Eng", "Int")  # onderdelen die fh6synth kan bouwen (channels.CHANNEL_TYPES[..]['build'])
    DERIVED_LABEL = {"Eng": "motorruimte", "Int": "inlaat", "Exh": "uitlaat"}
    DERIVED_HINT = {"Eng": "uit de motorruimte", "Int": "bij de luchtinlaat", "Exh": "achter de auto"}

    def bank_part(meta):
        """Onderdeelcode (Exh/Eng/Int/...) van een bank, uit de zipnaam; standaard Exh."""
        import channels
        return channels.code_from_zip_name(str(meta.get("name") or "")) or "Exh"

    def engine_base(name):
        """G_I5NM_Foo_Stock_1_Exh -> G_I5NM_Foo_Stock_1"""
        return CHANNEL_SUFFIX.sub("", str(name or ""))

    def bank_engine_xml(meta):
        """EngineSynth-xml die bij een bank hoort: de eigen kopie, anders de xml die bij het importeren uit de game
        in data/cars/<auto>/orig/EngineSynth bewaard is (ook voor XML-only banken van versleutelde Eng/Int-zips)."""
        if not meta:
            return None
        p_ = BANKS / str(meta.get("id") or "") / "engine.xml"
        if meta.get("id") and p_.is_file():
            return p_
        veh, nm = str(meta.get("vehicle") or ""), str(meta.get("name") or "")
        if re.fullmatch(r"[A-Za-z0-9_.-]+", veh) and re.fullmatch(r"[A-Za-z0-9_.-]+", nm):
            q = C.DATA / "cars" / veh / "orig" / "EngineSynth" / f"{nm}.xml"
            if q.is_file():
                return q
        return None

    def guess_cyl(*names):
        """Cilinders uit motornamen als G_I5NM_..., D_V6TM_...; None als er niets herkenbaars is."""
        for n in names:
            stem = Path(str(n or "")).stem
            m = re.match(r"^[GDE]_([A-Z]+\d+)", stem)
            if m:
                c = audio.LAYOUT_CYL.get(m.group(1).upper())
                if c:
                    return c
        return None

    def xml_info(data, role):
        """Valideer een upload als <ModularCar> of <EngineSynthParameters> en lees de nuttige velden uit."""
        try:
            root = ET.fromstring(data)
        except ET.ParseError as e:
            raise HTTPException(400, f"Ongeldige XML: {e}")
        expected = "EngineSynthParameters" if role == "engine_xml" else "ModularCar"
        if root.tag != expected:
            hint = {"ModularCar": " (dit lijkt de EngineSynth-XML; zet hem bij het andere veld)",
                    "EngineSynthParameters": " (dit lijkt de ModularCars-XML; zet hem bij het andere veld)"}.get(root.tag, "")
            raise HTTPException(400, f"Verkeerd XML-type: verwacht <{expected}>, gevonden <{root.tag}>.{hint}")
        info = {}
        text = data.decode("utf-8-sig", errors="replace")
        if role == "car_xml":
            ch = carindex.parse_car_xml(text)["channels"]
            names = {k: v.get("Stock") or next((x for x in v.values() if x), "") for k, v in ch.items()}
            info["engines"] = names
            info["exhaust"] = names.get("Exhaust") or names.get("Engine") or ""
            info["cyl"] = guess_cyl(info["exhaust"], names.get("Engine"))
        else:
            node = root.find("Channel")
            if node is not None:
                for key in ("MinRPM", "MaxRPM"):
                    try:
                        info[key.lower()] = int(float(node.attrib.get(key, "")))
                    except ValueError:
                        pass
        return info

    def save_asset(vehicle, role, data, filename, info):
        folder = vehicle_dir(vehicle)
        (folder / f"{role}.xml").write_bytes(data)
        (folder / f"{role}.json").write_text(json.dumps({"name": clean(filename, f"{role}.xml"), "info": info,
                                                         "saved": time.time()}))

    def read_asset(vehicle, role):
        folder = vehicle_dir(vehicle, create=False)
        ok = (folder / f"{role}.xml").is_file()
        meta = {}
        try:
            meta = json.loads((folder / f"{role}.json").read_text())
        except (OSError, ValueError):
            pass
        return {"available": ok, "name": (meta.get("name") or f"{role}.xml") if ok else None,
                "info": meta.get("info") or {}}

    def save_meta(d, meta):
        tmp = d / "meta.json.tmp"
        tmp.write_text(json.dumps(meta, indent=2))
        tmp.replace(d / "meta.json")

    def bank_summary(m, mtime=None):
        loops = [r for r in m["rows"] if r.get("kind") == "loop" and r.get("rpm")
                 and not r["name"].lower().startswith("idle")]
        idle = [r for r in m["rows"] if r["name"].lower().startswith("idle") and r.get("rpm")]
        return {"id": m["id"], "name": m["name"], "cyl": m["cyl"], "vehicle": m.get("vehicle"),
                "review_id": m.get("review_id"), "created": m.get("created") or mtime or 0,
                "samples": len(m["rows"]), "acc": len([r for r in loops if r["group"].lower() == "acc"]),
                "dec": len([r for r in loops if r["group"].lower() == "dec"]),
                "idle_rpm": idle[0]["rpm"] if idle else None,
                "rpm_min": min([r["rpm"] for r in loops], default=None),
                "rpm_max": max([r["rpm"] for r in loops], default=None),
                "errors": len(m.get("errors", [])), "xml_only": bool(m.get("xml_only")),
                "reused": bool(m.get("reused"))}

    # ---------------------------------------------------------- webronde 3 punt 5: geen dubbele banken
    def file_sha(path):
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()

    def bank_metas():
        for f in BANKS.glob("*/meta.json"):
            try:
                yield f.parent, json.loads(f.read_text())
            except (OSError, ValueError):
                continue

    def bank_sha(d, m):
        """sha256 van source.zip: bewaard in meta.json, bij oudere banken één keer berekend en dan bewaard."""
        sha = m.get("source_sha256")
        if sha:
            return sha
        src = d / "source.zip"
        if not src.is_file():
            return None
        sha = file_sha(src)
        m["source_sha256"] = sha
        try:
            save_meta(d, m)
        except OSError:
            pass
        return sha

    def find_same_bank(vehicle, name, sha=None, xml_only=False):
        """Bestaande bank met dezelfde auto, naam en inhoud (zip-sha256; bij 'alleen XML' alleen auto + naam),
        de nieuwste als er al meerdere zijn. Zo maakt elke Automatische audiomod of import uit de game de
        basisbanken niet opnieuw aan."""
        best = None
        for d, m in bank_metas():
            if bool(m.get("xml_only")) != bool(xml_only) or (m.get("vehicle") or None) != (vehicle or None) \
                    or m.get("name") != name:
                continue
            if not xml_only and (not sha or bank_sha(d, m) != sha):
                continue
            if best is None or (m.get("created") or 0) > (best[1].get("created") or 0):
                best = (d, m)
        return best

    def reuse_bank(found, cyl):
        """Hergebruik: telt als nieuwste import (sortering, automatische Eng/Int-keuze bij het bouwen)."""
        d, m = found
        m["created"] = time.time()
        if cyl and int(cyl) != m.get("cyl"):
            m["cyl"], m["cyl_guessed"] = int(cyl), False
        save_meta(d, m)
        if not m.get("xml_only"):
            make_review(m["id"], m)
        return {**m, "reused": True}

    def dir_size(d):
        try:
            return sum(f.stat().st_size for f in Path(d).rglob("*") if f.is_file())
        except OSError:
            return 0

    def make_xml_only_bank(display, cyl, vehicle):
        """Basis zonder samples (bv. als alleen de XML's van een auto leesbaar zijn): de build gebruikt dan
        gelijkmatig verdeelde loops in plaats van de RPM-punten van een referentiebank."""
        same = find_same_bank(vehicle, display, xml_only=True)
        if same:
            return reuse_bank(same, cyl)
        bid = uuid.uuid4().hex[:12]
        d = BANKS / bid
        (d / "audio").mkdir(parents=True)
        meta = {"id": bid, "name": display, "source": None, "rpm_min": None, "rpm_max": None, "manifest_missing": [],
                "files": [], "manifests": [], "dat_files": [], "xml_files": [], "rows": [], "errors": [],
                "cyl": int(cyl) if cyl else 8, "cyl_guessed": not cyl, "vehicle": vehicle, "created": time.time(),
                "review_id": None, "decode_v": 2, "xml_only": True}
        save_meta(d, meta)
        return meta

    def make_review(bid, meta):
        """Maak (of vind) de review-bank die bij deze workbench-bank hoort en bewaar de koppeling op id."""
        if meta.get("xml_only"):
            return None  # geen samples om mee te vergelijken
        rid = meta.get("review_id")
        if rid and re.fullmatch(r"[0-9a-f]{12}", rid) and (C.DATA / "banks" / rid / "meta.json").is_file():
            return rid
        creator = getattr(C, "review_create", None)
        if creator is None:
            raise HTTPException(500, "Review-module niet geladen.")
        made = creator({"name": meta["name"], "cyl": meta["cyl"],
                        "source": {"type": "zip", "path": str(BANKS / bid / "source.zip")}})
        meta["review_id"] = made["id"]
        save_meta(BANKS / bid, meta)
        return made["id"]

    def parse_bank(zpath, bid, display_name, cyl=None, vehicle=None, sha=None):
        d = BANKS / bid
        original = d / "source.zip"
        shutil.move(str(zpath), original)
        try:
            data = core.read_engine_zip(original)
        except ziputil.EncryptedGameZip as e:
            shutil.rmtree(d, ignore_errors=True)
            raise HTTPException(422, str(e))
        except Exception as e:
            shutil.rmtree(d, ignore_errors=True)
            raise HTTPException(400, f"Geen geldige EngineSynth ZIP: {e}")
        meta, cycle_map = {}, {}
        for name, lines in data["txt"].items():
            audio.parse_manifest(lines, Path(name).stem, meta)
            for line in lines:
                parts = [v.strip() for v in line.split(",")]
                if len(parts) >= 4 and parts[0] == "Loop":
                    try:
                        cycle_map[audio.norm_key(parts[2])] = int(parts[3])
                    except ValueError:
                        pass
        rows, errors = [], []
        decoded = d / "audio"
        decoded.mkdir(exist_ok=True)
        for name in data["files"]:
            low = name.lower()
            if low.endswith(".wav"):
                info, source = audio.row_info(meta, name)
                row = {"name": name, **info, "cycles": cycle_map.get(audio.norm_key(name)),
                       "meta_source": source, "bytes": len(data["wav"].get(name, b""))}
                try:
                    raw = data["wav"][name]
                    wav = msadpcm.parse_wav(raw)
                    if wav["fmt"]["tag"] == 2:
                        pcm = msadpcm.decode(raw).astype(np.float64) / 32768.0  # int16 -> -1..1 (anders hard geclipt)
                        audio.write_pcm16(decoded / (Path(name).stem + ".wav"), pcm, wav["fmt"]["rate"])
                        row["metrics"] = audio.wav_metrics(decoded / (Path(name).stem + ".wav"))
                    elif wav["fmt"]["tag"] == 1:
                        (decoded / (Path(name).stem + ".wav")).write_bytes(raw)
                        row["metrics"] = audio.wav_metrics(decoded / (Path(name).stem + ".wav"))
                    else:
                        row["metrics"] = {"playable": False, "error": "Niet ondersteund WAV-formaat"}
                except Exception as e:
                    row["metrics"] = {"playable": False, "error": str(e)}
                    errors.append(f"{name}: {e}")
                rows.append(row)
        xml_files = [n for n in data["files"] if n.lower().endswith(".xml")]
        loop_rows = [r for r in rows if r.get("kind") == "loop" and r.get("rpm") and not r["name"].lower().startswith("idle")]
        referenced = set(meta)
        actual = {audio.norm_key(n) for n in data["wav"]}
        manifest_missing = sorted(referenced - actual)
        meta_out = {
            "id": bid, "name": display_name, "source": original.name,
            "rpm_min": min([r["rpm"] for r in loop_rows], default=None),
            "rpm_max": max([r["rpm"] for r in loop_rows], default=None),
            "manifest_missing": manifest_missing,
            "files": data["files"], "manifests": list(data["txt"]),
            "dat_files": list(data["dat"]), "xml_files": xml_files,
            "rows": rows, "errors": errors,
            "cyl": int(cyl) if cyl else (guess_cyl(display_name, Path(zpath).name) or 8),
            "cyl_guessed": not cyl,
            "vehicle": vehicle, "created": time.time(), "review_id": None, "decode_v": 2,
            "source_sha256": sha or file_sha(original),
        }
        save_meta(d, meta_out)
        return meta_out

    def migrate_banks():
        """Oudere banken zijn met hard geclipte WAV's opgeslagen (decode_v < 2): opnieuw decoderen uit source.zip
        en de bijbehorende review-bank laten opnieuw aanmaken (die bevatte dezelfde geclipte audio)."""
        for f in list(BANKS.glob("*/meta.json")):
            try:
                old = json.loads(f.read_text())
                d = f.parent
                if old.get("decode_v", 1) >= 2 or not (d / "source.zip").is_file():
                    continue
                tmp = d / "_redecode.zip"
                shutil.copyfile(d / "source.zip", tmp)
                shutil.rmtree(d / "audio", ignore_errors=True)
                (d / "audio").mkdir()
                new = parse_bank(tmp, d.name, old.get("name"), old.get("cyl"), old.get("vehicle"))
                new.update(cyl_guessed=old.get("cyl_guessed", new.get("cyl_guessed")), created=old.get("created", new["created"]))
                rid = old.get("review_id") or ""
                if re.fullmatch(r"[0-9a-f]{12}", rid):
                    shutil.rmtree(C.DATA / "banks" / rid, ignore_errors=True)
                new["review_id"] = None
                save_meta(d, new)
            except Exception as e:  # een kapotte bank mag het opstarten niet blokkeren
                print(f"[audio_workbench] migratie bank {f.parent.name} mislukt: {e}")

    migrate_banks()

    async def save_upload_zip(file, d, limit=500 * 1024 * 1024):
        filename = clean(file.filename, "engine.zip")
        if not filename.lower().endswith(".zip"):
            raise HTTPException(400, "Upload een EngineSynth .zip-bestand.")
        tmp = d / filename
        total = 0
        h = hashlib.sha256()
        with tmp.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                total += len(chunk)
                if total > limit:
                    raise HTTPException(413, "ZIP groter dan 500 MB.")
                out.write(chunk)
                h.update(chunk)
        return tmp, h.hexdigest()

    async def import_bank(file, display, cyl, vehicle):
        """ZIP opslaan, uitpakken/analyseren en de review-bank koppelen. Zware stappen draaien in een thread
        zodat de server tijdens het importeren bereikbaar blijft."""
        bid = uuid.uuid4().hex[:12]
        d = BANKS / bid
        d.mkdir(parents=True)
        try:
            tmp, sha = await save_upload_zip(file, d)
            display = (display or tmp.stem).strip()[:120]
            same = await asyncio.to_thread(find_same_bank, vehicle, display, sha)
            if same:  # zelfde auto, naam en zip: bestaande bank (en review) hergebruiken
                shutil.rmtree(d, ignore_errors=True)
                return await asyncio.to_thread(reuse_bank, same, cyl)
            meta = await asyncio.to_thread(parse_bank, tmp, bid, display, cyl, vehicle, sha)
            await asyncio.to_thread(make_review, bid, meta)
            return meta
        except Exception:
            shutil.rmtree(d, ignore_errors=True)
            raise
        finally:
            await file.close()

    def parse_cyl(value):
        try:
            c = int(float(value))
        except (TypeError, ValueError):
            return None
        return c if 1 <= c <= 16 else None

    # ---------------------------------------------------------- werksessie (U4): op de server i.p.v. alleen in de browser
    SESSION = ROOT / "session.json"

    @app.get("/api/workbench/session")
    def wb_session_get():
        """Laatst bewaarde werksessie van de FH6 Audio-pagina (opnames, knipsels, velden), voor elk toestel dezelfde."""
        if not SESSION.is_file():
            return {"saved": 0, "data": None}
        try:
            return json.loads(SESSION.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"saved": 0, "data": None}

    @app.put("/api/workbench/session")
    async def wb_session_put(request: Request):
        raw = await request.body()
        if len(raw) > 3_000_000:
            raise HTTPException(413, "Werksessie te groot (max. 3 MB).")
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            raise HTTPException(400, "Werksessie is geen geldige JSON.")
        if not isinstance(body, dict) or not isinstance(body.get("data"), dict):
            raise HTTPException(400, "Werksessie ontbreekt.")
        try:
            saved = int(body.get("saved") or 0)
        except (TypeError, ValueError):
            saved = 0
        saved = saved or int(time.time() * 1000)
        tmp = SESSION.with_suffix(".tmp")
        tmp.write_text(json.dumps({"saved": saved, "server_time": int(time.time()), "data": body["data"]}), encoding="utf-8")
        tmp.replace(SESSION)
        return {"saved": saved}

    @app.delete("/api/workbench/session")
    def wb_session_delete():
        SESSION.unlink(missing_ok=True)
        return {"ok": True}

    @app.post("/api/workbench/banks")
    async def wb_import(file: UploadFile = File(...), name: str = Form(""), cyl: str = Form(""),
                        vehicle: str = Form("")):
        meta = await import_bank(file, name, parse_cyl(cyl), clean(vehicle, "") if vehicle else None)
        return {**bank_summary(meta), "manifests": meta["manifests"], "errors": meta["errors"]}

    @app.post("/api/workbench/import")
    async def wb_import_all(bank_zip: UploadFile = File(...), car_xml: UploadFile = File(None),
                            engine_xml: UploadFile = File(None), vehicle: str = Form(""),
                            name: str = Form(""), cyl: str = Form("")):
        """Eén stap voor stap 01: ModularCars-XML + EngineSynth-XML + ZIP-bank samen importeren.

        De auto-naam wordt uit de bestanden afgeleid (tenzij opgegeven) zodat de XML's nooit stilzwijgend
        onder de naam van een andere auto terechtkomen."""
        assets = {}
        for role, up in (("car_xml", car_xml), ("engine_xml", engine_xml)):
            if up is None or not getattr(up, "filename", ""):
                continue
            if Path(up.filename).suffix.lower() != ".xml":
                raise HTTPException(400, f"{up.filename}: alleen XML-bestanden zijn toegestaan.")
            data = await up.read(5_000_001)
            await up.close()
            if len(data) > 5_000_000:
                raise HTTPException(413, "XML te groot.")
            assets[role] = (data, up.filename, xml_info(data, role))
        zip_stem = Path(clean(bank_zip.filename, "engine.zip")).stem
        derived = (re.sub(r"-Engine$", "", Path(assets["car_xml"][1]).stem, flags=re.I) if "car_xml" in assets
                   else engine_base(zip_stem))
        veh = clean(vehicle, "") if vehicle.strip() else clean(derived, "")
        if not veh:
            raise HTTPException(400, "Geen autonaam af te leiden; vul het veld 'Auto / voertuigmap' in.")
        cyl_n = (parse_cyl(cyl)
                 or (assets.get("car_xml") and assets["car_xml"][2].get("cyl"))
                 or (assets.get("engine_xml") and guess_cyl(assets["engine_xml"][1]))
                 or guess_cyl(zip_stem, name))
        replaced = [r for r in assets if (vehicle_dir(veh, create=False) / f"{r}.xml").is_file()]
        meta = await import_bank(bank_zip, name.strip() or zip_stem, cyl_n, veh)
        for role, (data, fname, info) in assets.items():
            save_asset(veh, role, data, fname, info)
        if "engine_xml" in assets:  # ook bij de bank bewaren: elk onderdeel (Exh/Eng/Int) heeft zijn eigen VolumeCurves
            (BANKS / meta["id"] / "engine.xml").write_bytes(assets["engine_xml"][0])
        return {"bank": bank_summary(meta), "vehicle": veh, "replaced_assets": replaced,
                "manifests": meta["manifests"], "errors": meta["errors"],
                "assets": {r: read_asset(veh, r) for r in ("car_xml", "engine_xml")}}

    class PathUpload:
        """Laat een bestand op schijf zich gedragen als een UploadFile (voor import_bank)."""
        def __init__(self, path):
            self.filename, self._f = Path(path).name, open(path, "rb")

        async def read(self, n=-1):
            return self._f.read(n)

        async def close(self):
            self._f.close()

    @app.post("/api/workbench/import-car")
    async def wb_import_car(body: dict):
        """Stap 01 vanuit de game-bron: motor van een auto (zip + EngineSynth-xml + auto-xml) als basis.
        body: code, engine (optioneel, standaard Exhaust Stock), tree (optioneel: media | mediapc)."""
        export = getattr(C, "cars_export_for_base", None)
        if export is None:
            raise HTTPException(500, "Game-koppeling niet geladen.")
        got = await asyncio.to_thread(export, str(body.get("code") or ""), body.get("engine") or None,
                                      body.get("tree") or None)
        veh = clean(got["code"], "")
        assets = {}
        for role, key in (("car_xml", "car_xml"), ("engine_xml", "engine_xml")):
            data = Path(got[key]).read_bytes()
            assets[role] = (data, Path(got[key]).name, xml_info(data, role))
        replaced = [r for r in assets if (vehicle_dir(veh, create=False) / f"{r}.xml").is_file()]
        cyl = got.get("cyl") or assets["car_xml"][2].get("cyl")
        note = None
        if got.get("engine_zip"):
            up = PathUpload(got["engine_zip"])
            meta = await import_bank(up, got["engine"], cyl, veh)
            if got.get("zip_tree") == "mediapc" and any(t["tree"] == "media" and t["encrypted"] for t in got["tried"]):
                note = "Zip uit mediapc gebruikt: de media-versie is door de game versleuteld."
        else:
            enc = [t["tree"] for t in got["tried"] if t["encrypted"]]
            meta = make_xml_only_bank(got["engine"], cyl, veh)
            note = ("Alleen de XML's zijn gebruikt: " + ("de zip in " + " en ".join(enc) + " is door de game versleuteld"
                    if enc else "er is geen zip voor deze motor") + ". Er zijn geen referentie-samples; de build verdeelt de loops gelijkmatig.")
        for role, (data, fname, info) in assets.items():
            save_asset(veh, role, data, fname, info)
        # EngineSynth-xml ook bij de bank zelf: bij "Volledige auto" overschrijft elke import de autobrede xml,
        # maar elk onderdeel (Exh/Eng/Int) heeft zijn eigen VolumeCurves en RPM-grenzen.
        (BANKS / meta["id"] / "engine.xml").write_bytes(assets["engine_xml"][0])
        return {"bank": bank_summary(meta), "vehicle": veh, "replaced_assets": replaced, "errors": meta["errors"],
                "suggested_name": got.get("suggested_name"), "engine": got["engine"], "zip_tree": got.get("zip_tree"),
                "xml_tree": got.get("xml_tree"), "xml_only": bool(meta.get("xml_only")), "note": note}

    @app.get("/api/workbench/preview-files")
    def wb_preview_files(job_id: str):
        """Preview-samples van een build per onderdeel (voor het A/B-beluisteren)."""
        if not re.fullmatch(r"[0-9a-f]{12}", job_id or ""):
            raise HTTPException(400, "Ongeldig job-id.")
        base = C.JOBS / job_id / "cfg" / "out" / "preview"
        out = []
        for d in sorted(base.glob("*/")) if base.is_dir() else []:
            part = d.name.rsplit("_", 1)[-1]
            files = []
            for w in sorted(d.glob("*.wav")):
                m = re.match(r"^(Acc|Dec)_\d+_(?:Acc|Dec)_(\d+)\.wav$", w.name, re.I)
                if m:
                    files.append({"name": w.name, "group": m.group(1).capitalize(), "rpm": int(m.group(2)), "path": str(w)})
                elif w.name.lower().startswith("idle"):
                    mi = re.search(r"_(\d{3,5})(?:_ADPCM)?\.wav$", w.name)
                    files.append({"name": w.name, "group": "Idle", "rpm": int(mi.group(1)) if mi else 0, "path": str(w)})
            out.append({"part": part, "dir": d.name, "files": files})
        return out

    @app.get("/api/workbench/build-parts")
    def wb_build_parts():
        """Eerder gebouwde mods waarvan een zip beschikbaar is, om opnieuw als basis te gebruiken (stap 02)."""
        with closing(C.db()) as c:
            rows = [dict(r) for r in c.execute(
                "SELECT * FROM jobs WHERE plugin=? AND op IN ('workbench-build','workbench-clone') AND status='done' "
                "ORDER BY created DESC LIMIT 100", (ID,))]
        out = []
        for r in rows:
            es = C.JOBS / r["id"] / "cfg" / "out" / "mediapc" / "Audio" / "EngineSynth"
            for z in sorted(es.glob("*.zip")) if es.is_dir() else []:
                out.append({"job_id": r["id"], "zip": z.name, "created": r["created"], "size": z.stat().st_size})
        return out

    @app.post("/api/workbench/import-build")
    async def wb_import_build(body: dict):
        """Een eerder gebouwde mod (zip uit een afgeronde build) als basisbank importeren, zodat je er verder op bouwt of vergelijkt."""
        jid = str(body.get("job_id") or "")
        zname = str(body.get("zip") or "")
        if not re.fullmatch(r"[0-9a-f]{12}", jid) or not re.fullmatch(r"[A-Za-z0-9_.-]+\.zip", zname):
            raise HTTPException(400, "Ongeldige build of zip.")
        es = C.JOBS / jid / "cfg" / "out" / "mediapc" / "Audio" / "EngineSynth"
        z = es / zname
        if not z.is_file():
            raise HTTPException(404, "Deze zip bestaat niet (meer) in de build.")
        cyl, veh = None, None
        cf = C.JOBS / jid / "cfg" / "config.json"
        if cf.is_file():
            try:
                cj = json.loads(cf.read_text())
                cyl = cj.get("cylinders")
                veh = clean(cj.get("vehicle") or "", "") or None
            except ValueError:
                pass
        meta = await import_bank(PathUpload(z), z.stem, cyl, veh or clean(engine_base(z.stem), ""))
        xml = z.with_suffix(".xml")
        if xml.is_file():
            (BANKS / meta["id"] / "engine.xml").write_bytes(xml.read_bytes())
        return {"bank": bank_summary(meta), "vehicle": veh, "errors": meta["errors"]}

    @app.post("/api/workbench/clone")
    async def wb_clone(body: dict):
        """Eigen kopie van het originele motoronderdeel van een auto (bij stap 01, naast 'Importeer als basis').

        body: code, engine (optioneel), tree (optioneel), name (nieuwe naam zonder kanaalsuffix).
        Resultaat is een afgeronde 'job' met zip + xml onder de nieuwe naam en de auto-xml die ernaar verwijst,
        zodat je hem in stap 06 net als een build kunt installeren (inclusief zipmanifest.user.xml)."""
        export = getattr(C, "cars_export_for_base", None)
        if export is None:
            raise HTTPException(500, "Game-koppeling niet geladen.")
        name = str(body.get("name") or "").strip()
        got = await asyncio.to_thread(export, str(body.get("code") or ""), body.get("engine") or None,
                                      body.get("tree") or None)
        if not got.get("engine_zip"):
            enc = [t["tree"] for t in got["tried"] if t["encrypted"]]
            raise HTTPException(400, "Klonen kan niet: " + ("de zip in " + " en ".join(enc) + " is door de game versleuteld"
                                if enc else "er is geen zip voor deze motor") + ". Zet eerst een gewone (niet-versleutelde) kopie in "
                                "mediapc/Audio/EngineSynth (de game zelf gebruikt die dan in plaats van de media-versie); ontsleutelen kan ModLab niet.")
        old_part = got["engine"]
        avoid = [engine_base(old_part)]
        exists = getattr(C, "engine_exists", None)
        if exists and name and exists(name):
            avoid.append(name)
        problems, warnings, _ = check_name(name, got.get("cyl"), avoid)
        if problems:
            raise HTTPException(400, "Naam: " + " ".join(problems))
        try:
            code, zname, zdata = await asyncio.to_thread(core.clone_part, got["engine_zip"], name)
        except ValueError as e:
            raise HTTPException(400, str(e))
        new_part = zname[:-4]
        jid = uuid.uuid4().hex[:12]
        cfg = C.JOBS / jid / "cfg"
        es, mc = cfg / "out" / "mediapc" / "Audio" / "EngineSynth", cfg / "out" / "mediapc" / "Audio" / "ModularCars"
        es.mkdir(parents=True); mc.mkdir(parents=True)
        (es / zname).write_bytes(zdata)
        (es / (new_part + ".xml")).write_bytes(Path(got["engine_xml"]).read_bytes())
        car_text = Path(got["car_xml"]).read_text(encoding="utf-8-sig")
        car_new, n_ref = core.retarget_car_xml(car_text, old_part, new_part)
        car_name = clean(Path(got["car_xml"]).name, "auto-Engine.xml")
        (mc / car_name).write_text(car_new, encoding="utf-8", newline="\r\n")
        audio.post_install(cfg)
        log = [f"Kloon van {old_part} ({'zip uit ' + str(got.get('zip_tree'))}) -> {new_part}",
               f"Onderdeel herkend als {code}; {zname} en {new_part}.xml geschreven.",
               f"{car_name}: {n_ref} verwijzing(en) naar {old_part} omgezet naar {new_part}."]
        if not n_ref:
            log.append("! De auto-xml verwees niet naar dit onderdeel; alleen de zip + xml zijn gekloond.")
        log += [f"! {w}" for w in warnings]
        (C.JOBS / jid / "log.txt").write_text("\n".join(log) + "\n")
        C.newjob(jid, ID, "workbench-clone", [name])
        C.setstatus(jid, "done", 0)
        return {"id": jid, "name": new_part, "from": old_part, "channel": code, "car_xml": car_name,
                "references_changed": n_ref, "warnings": warnings, "files": [zname, new_part + ".xml", car_name]}

    @app.get("/api/workbench/banks")
    def wb_banks():
        out = []
        for f in BANKS.glob("*/meta.json"):
            try:
                out.append(bank_summary(json.loads(f.read_text()), f.stat().st_mtime))
            except Exception:
                continue
        return sorted(out, key=lambda x: (-(x["created"] or 0), x["name"].lower()))

    @app.post("/api/workbench/banks/{bid}/review")
    async def wb_bank_review(bid: str):
        """Zorgt dat een (oudere) bank een gekoppelde review-bank heeft."""
        d = bank_dir(bid)
        meta = json.loads((d / "meta.json").read_text())
        rid = await asyncio.to_thread(make_review, bid, meta)
        return {"id": bid, "review_id": rid}

    @app.delete("/api/workbench/banks/{bid}")
    def wb_bank_delete(bid: str):
        d = bank_dir(bid)
        meta = json.loads((d / "meta.json").read_text())
        rid = meta.get("review_id") or ""
        if re.fullmatch(r"[0-9a-f]{12}", rid) and (C.DATA / "banks" / rid / "meta.json").is_file():
            shutil.rmtree(C.DATA / "banks" / rid, ignore_errors=True)
        shutil.rmtree(d, ignore_errors=True)
        return {"deleted": bid, "name": meta.get("name")}

    REVIEW = C.DATA / "banks"

    def review_dir(m):
        rid = str(m.get("review_id") or "")
        return REVIEW / rid if re.fullmatch(r"[0-9a-f]{12}", rid) and (REVIEW / rid / "meta.json").is_file() else None

    def has_patches(rd):
        return bool(rd and (rd / "patch").is_dir() and any((rd / "patch").glob("*.wav")))

    def remap_job_refs(remap):
        """'Vergelijk build met basis' wijst per onderdeel naar een bank-id: naar de bewaarde bank laten wijzen."""
        n = 0
        for cf in C.JOBS.glob("*/cfg/config.json"):
            try:
                cj = json.loads(cf.read_text())
            except (OSError, ValueError):
                continue
            hit = False
            for ch in (cj.get("channels") or {}).values():
                if isinstance(ch, dict) and ch.get("ref_bank") in remap:
                    ch["ref_bank"] = remap[ch["ref_bank"]]
                    hit = True
            if hit:
                tmp = cf.with_suffix(".tmp")
                tmp.write_text(json.dumps(cj, indent=2))
                tmp.replace(cf)
                n += 1
        return n

    @app.post("/api/workbench/banks/cleanup")
    def wb_banks_cleanup(body: dict):
        return dedupe_banks(bool(body.get("dry_run", True)))

    def dedupe_banks(dry=True):
        """Webronde 3 punt 5: dubbele banken opruimen. Dubbel = zelfde auto, naam en inhoud (zelfde zip, of bij
        'alleen XML' dezelfde EngineSynth-xml). Per groep blijft de nieuwste staan; een bank waarvan de review
        eigen fixes (patches) heeft blijft ook. Builds die naar een verwijderde bank wezen, wijzen daarna naar
        de bewaarde. Ook review-banken van al verwijderde banken (zonder patches) gaan weg.
        dry_run (standaard true) telt alleen."""
        groups = {}
        for d, m in bank_metas():
            if m.get("xml_only"):
                x = d / "engine.xml"
                key = (m.get("vehicle") or "", m.get("name") or "", "xml", file_sha(x) if x.is_file() else "")
            else:
                key = (m.get("vehicle") or "", m.get("name") or "", "zip", bank_sha(d, m) or d.name)
            groups.setdefault(key, []).append((d, m))
        remove, remap, kept_patch, dup_groups = [], {}, 0, 0
        for items in groups.values():
            if len(items) < 2:
                continue
            dup_groups += 1
            items.sort(key=lambda x: x[1].get("created") or 0, reverse=True)
            keep = items[0][1]
            for d, m in items[1:]:
                if has_patches(review_dir(m)):
                    kept_patch += 1
                    continue
                remove.append((d, m))
                remap[m["id"]] = keep["id"]
        removed_ids = {m["id"] for _, m in remove}
        removed_reviews = {review_dir(m).name for _, m in remove if review_dir(m)}
        linked = {str(m.get("review_id")) for _, m in bank_metas() if m.get("review_id") and m.get("id") not in removed_ids}
        orphans = []
        for f in REVIEW.glob("*/meta.json") if REVIEW.is_dir() else []:
            try:
                rm = json.loads(f.read_text())
            except (OSError, ValueError):
                continue
            # alleen review-banken die bij een workbench-bank hoorden (bron 'source.zip'), zonder eigen fixes
            if f.parent.name not in linked and f.parent.name not in removed_reviews \
                    and rm.get("srcs") == ["zip:source.zip"] and not has_patches(f.parent):
                orphans.append(f.parent)
        size = sum(dir_size(d) + (dir_size(review_dir(m)) if review_dir(m) else 0) for d, m in remove) \
            + sum(dir_size(o) for o in orphans)
        out = {"dry_run": dry, "groups": dup_groups, "remove": len(remove), "orphan_reviews": len(orphans),
               "kept_with_patches": kept_patch, "bytes": size,
               "names": sorted({str(m.get("name")) for _, m in remove})[:30]}
        if dry:
            return out
        for d, m in remove:
            rd = review_dir(m)
            if rd and rd.name not in linked:  # een review die (ook) bij een bewaarde bank hoort blijft staan
                shutil.rmtree(rd, ignore_errors=True)
            shutil.rmtree(d, ignore_errors=True)
        for o in orphans:
            shutil.rmtree(o, ignore_errors=True)
        # oude id's blijven opvraagbaar (FH6 Audio onthoudt de actieve bank per toestel)
        al = load_aliases()
        al = {k: remap.get(v, v) for k, v in al.items()}
        al.update(remap)
        tmp = ALIASES.with_suffix(".tmp")
        tmp.write_text(json.dumps(al))
        tmp.replace(ALIASES)
        return {**out, "remap": remap, "jobs_updated": remap_job_refs(remap)}

    ALIASES = ROOT / "bank_aliases.json"

    def auto_dedupe():
        """Webcheck 4: dubbels met exact dezelfde inhoud (van vóór PR 79, toen de import ze nog aanmaakte) bij het
        opstarten zelf samenvoegen, zodat niemand eerst op 'Dubbele banken opruimen' moet drukken. Zelfde regels als
        de knop: per auto + naam + inhoud blijft de nieuwste, banken met eigen fixes blijven. MODLAB_AUTO_DEDUPE=0 = uit."""
        if os.environ.get("MODLAB_AUTO_DEDUPE", "1") == "0":
            return
        try:
            r = dedupe_banks(False)
            if r.get("remove") or r.get("orphan_reviews"):
                print(f"[audio_workbench] dubbele banken samengevoegd: {r['remove']} bank(en), "
                      f"{r['orphan_reviews']} losse review(s), {r.get('jobs_updated', 0)} build(s) omgezet")
        except Exception as e:  # mag het opstarten nooit blokkeren
            print(f"[audio_workbench] automatisch samenvoegen mislukt: {e}")

    def load_aliases():
        try:
            a = json.loads(ALIASES.read_text())
            return {str(k): str(v) for k, v in a.items()} if isinstance(a, dict) else {}
        except (OSError, ValueError):
            return {}

    # pas starten als load_aliases bestaat: anders faalde het samenvoegen ná het weghalen van de dubbels
    # (NameError), en kregen de oude id's geen alias (controleronde 20-12)
    threading.Thread(target=auto_dedupe, name="bank-dedupe", daemon=True).start()

    @app.get("/api/workbench/banks/{bid}")
    def wb_bank(bid: str):
        """Bank-meta; een opgeruimde dubbele bank geeft de bewaarde (zelfde inhoud) terug, met zijn eigen id."""
        if re.fullmatch(r"[0-9a-f]{12}", bid or "") and not (BANKS / bid / "meta.json").is_file():
            bid = load_aliases().get(bid, bid)
        m = json.loads((bank_dir(bid) / "meta.json").read_text())
        return m

    @app.get("/api/workbench/banks/{bid}/audio")
    def wb_audio(bid: str, name: str, request: Request):
        d = bank_dir(bid)
        safe = Path(name).name
        p = d / "audio" / (Path(safe).stem + ".wav")
        if not p.is_file():
            raise HTTPException(404, "Sample niet gevonden.")
        return C.stream(p, request, "audio/wav")

    @app.get("/api/workbench/banks/{bid}/source")
    def wb_source(bid: str):
        p = bank_dir(bid) / "source.zip"
        return FileResponse(p, filename="EngineSynth-bank.zip")

    @app.post("/api/workbench/compare")
    def wb_compare(body: dict):
        ids = body.get("banks") or []
        if len(ids) < 2 or len(ids) > 4:
            raise HTTPException(400, "Kies 2 tot 4 banken om te vergelijken.")
        banks = []
        for bid in ids:
            m = json.loads((bank_dir(bid) / "meta.json").read_text())
            loops = [r for r in m["rows"] if r.get("kind") == "loop" and r.get("rpm")
                     and not r["name"].lower().startswith("idle")]
            playable = [r for r in loops if r.get("metrics", {}).get("playable")]
            by_group = {}
            for r in loops:
                by_group.setdefault(r["group"].lower(), []).append(r["rpm"])
            banks.append({"id": bid, "name": m["name"], "cyl": m["cyl"],
                          "sample_count": len(m["rows"]),
                          "acc_rpms": sorted(by_group.get("acc", [])),
                          "dec_rpms": sorted(by_group.get("dec", [])),
                          "rpm_min": min([r["rpm"] for r in loops], default=None),
                          "rpm_max": max([r["rpm"] for r in loops], default=None),
                          "unplayable": [r["name"] for r in m["rows"] if not r.get("metrics", {}).get("playable")],
                          "avg_rms": round(float(np.mean([r["metrics"]["rms"] for r in playable])), 4) if playable else None,
                          "avg_peak": round(float(np.mean([r["metrics"]["peak"] for r in playable])), 4) if playable else None,
                          "samples": [{"name": r["name"], "group": r["group"], "rpm": r["rpm"],
                                       "cycles": r.get("cycles"), "metrics": r.get("metrics")}
                                      for r in loops]})
        return {"banks": banks}

    @app.post("/api/workbench/assets")
    async def wb_asset(role: str = Form(...), vehicle: str = Form("default_vehicle"), file: UploadFile = File(...)):
        if role not in ("engine_xml", "car_xml"):
            raise HTTPException(400, "Rol moet engine_xml of car_xml zijn.")
        suffix = Path(file.filename or "").suffix.lower()
        if suffix != ".xml":
            raise HTTPException(400, "Alleen XML-bestanden zijn toegestaan.")
        data = await file.read(5_000_001)
        await file.close()
        if len(data) > 5_000_000:
            raise HTTPException(413, "XML te groot.")
        info = xml_info(data, role)
        save_asset(vehicle, role, data, file.filename, info)
        return {"role": role, "name": file.filename, "vehicle": clean(vehicle, "default_vehicle"),
                "saved": True, "info": info}

    @app.get("/api/workbench/assets")
    def wb_assets(vehicle: str = "default_vehicle"):
        return {role: read_asset(vehicle, role) for role in ("engine_xml", "car_xml")}

    @app.post("/api/workbench/validate")
    def wb_validate(body: dict):
        bid = body.get("bank_id")
        m = json.loads((bank_dir(bid) / "meta.json").read_text()) if bid else None
        asset_root = vehicle_dir(body.get("vehicle"))
        car_path = asset_root / "car_xml.xml"
        channel = (body.get("channel") or "").strip()
        issues, warnings = [], []
        if not m:
            issues.append("Geen referentiebank geselecteerd.")
        if not (asset_root / "engine_xml.xml").is_file():
            warnings.append("Geen EngineSynth XML-template opgeslagen.")
        if not car_path.is_file():
            warnings.append("Geen ModularCar XML-template opgeslagen.")
        else:
            try:
                root = ET.parse(car_path).getroot()
                refs = []
                for node in root.findall(".//Channel"):
                    refs.extend(v for k, v in node.attrib.items() if k in ("Stock", "Street", "Sport", "Race"))
                if channel and channel not in refs:
                    warnings.append(f"Nieuwe kanaalnaam '{channel}' staat nog niet in de ModularCar XML.")
                if channel and not re.fullmatch(r"[A-Za-z0-9_]+", channel):
                    issues.append("Kanaalnaam bevat ongeldige tekens.")
            except ET.ParseError as e:
                issues.append(f"ModularCar XML is ongeldig: {e}")
        if m:
            engine_path = asset_root / "engine_xml.xml"
            if engine_path.is_file():
                try:
                    engine_root = ET.parse(engine_path).getroot()
                    channel_node = engine_root.find("Channel")
                    xml_max = int(float(channel_node.attrib.get("MaxRPM", "0"))) if channel_node is not None else 0
                    xml_min = int(float(channel_node.attrib.get("MinRPM", "0"))) if channel_node is not None else 0
                    if xml_max and m.get("rpm_max") and m["rpm_max"] < xml_max * 0.9:
                        warnings.append(f"EngineSynth XML MaxRPM is {xml_max}, maar de bank heeft samples tot {m['rpm_max']} RPM.")
                    if xml_min and m.get("rpm_min") and m["rpm_min"] > xml_min * 1.1:
                        warnings.append(f"EngineSynth XML MinRPM is {xml_min}, maar de hoogste ondergrens van samples is {m['rpm_min']} RPM.")
                except (ET.ParseError, ValueError, TypeError):
                    warnings.append("RPM-limieten konden niet uit de EngineSynth XML worden gelezen.")
            if m.get("xml_only"):
                warnings.append("Basis bestaat alleen uit XML's (geen referentie-samples): de loops worden gelijkmatig verdeeld.")
            else:
                for role in ("Acc", "Dec"):
                    if not any(r.get("group", "").lower() == role.lower() and r.get("kind") == "loop" for r in m["rows"]):
                        issues.append(f"Referentiebank mist {role}-loops.")
            if m.get("errors"):
                warnings.append(f"{len(m['errors'])} samples konden niet worden gedecodeerd.")
            if m.get("manifest_missing"):
                issues.append("Manifest verwijst naar ontbrekende WAV-bestanden: " + ", ".join(m["manifest_missing"][:8]))
            if m.get("rpm_min") and m["rpm_min"] > 1500:
                warnings.append("Geen lage RPM-loopdekking; controleer stationair/laag toerental.")
        return {"valid": not issues, "issues": issues, "warnings": warnings,
                "reference": {"name": m["name"], "cyl": m["cyl"]} if m else None}

    # ---------------------------------------------------------- naamgeving
    NAME_FORMAT = re.compile(r"[A-Z]_[A-Z0-9]+_[A-Za-z0-9_]+")

    def suggest_engine_name(vehicle, exhaust=""):
        """Zelfde voorvoegsel als de originele motor (G_V10NM) + auto + _Mod_1, bv. G_V10NM_AUD_R8_Mod_1."""
        m = re.match(r"^([GDE])_([A-Z0-9]+)_", exhaust or "")
        prefix = f"{m.group(1)}_{m.group(2)}" if m else "G_V8NM"
        tail = re.sub(r"[^A-Za-z0-9]+", "_", str(vehicle or "")).strip("_") or "Auto"
        return f"{prefix}_{tail}_Mod_1"[:60]

    def own_name_problems(name, vehicle, levels):
        """'Bouw naar eigen kopie': de naam moet <autocode>[T|S|R] zijn (eerste gekozen level) en mag geen originele
        game-bank zijn die niet door ModLab gemaakt is. -> (expected, problems, notes)"""
        base = getattr(C, "owncopy_base", None)
        if not base:
            return None, ["Eigen kopie per auto is niet geladen."], []
        try:
            expected = base(str(vehicle or ""), levels)
        except ValueError as e:
            return None, [f"Bouw naar eigen kopie: {e}"], []
        problems, notes = [], []
        if name != expected:
            problems.append(f"Bij 'Bouw naar eigen kopie' is de naam {expected} (autocode + letter van het eerste level: "
                            "Stock/Street geen letter, Sport S, Race R).")
        exists = getattr(C, "engine_exists", None)
        created = C.owncopy_created() if getattr(C, "owncopy_created", None) else set()
        for p_ in PART_CODES:
            n_ = f"{expected}_{p_}"
            if exists and exists(n_):
                if n_.lower() in created:
                    notes.append(f"vervangt de inhoud van eigen kopie {n_} (met back-up)")
                else:
                    problems.append(f"{n_} bestaat al in de game en is niet door ModLab gemaakt: kies andere levels.")
        return expected, problems, notes

    def check_name(name, cyl=None, avoid=(), code="Exh", own=False):
        """Controleer een motornaam (zonder kanaalsuffix). -> (problems, warnings, parsed).
        own=True: naam volgens Eigen kopie per auto (<autocode>[T|S|R]); de G_<indeling>-vorm is dan niet nodig."""
        name, problems, warnings = str(name or "").strip(), [], []
        parsed = {}
        if not name:
            return ["Vul een naam in."], warnings, parsed
        if own:
            if not re.fullmatch(r"[A-Za-z0-9_]{1,60}", name):
                problems.append("Alleen letters, cijfers en _ (max. 60 tekens).")
            return problems, warnings, parsed
        if CHANNEL_SUFFIX.search(name):
            problems.append("Laat het kanaal weg (_Exh/_Eng/_Int): dat wordt automatisch toegevoegd.")
        if re.search(r"\s", name):
            problems.append("Geen spaties: gebruik _ (bv. G_V10NM_AudiR8_Mod_1).")
        elif not re.fullmatch(r"[A-Za-z0-9_]+", name):
            problems.append("Alleen letters, cijfers en _ zijn toegestaan.")
        elif not NAME_FORMAT.fullmatch(name):
            problems.append("Formaat: <brandstof G/D/E>_<cilinders+aanzuiging+tijdperk, bv. V10NM>_<naam>, bv. G_V10NM_AudiR8_Mod_1.")
        if len(name) > 60:
            problems.append("Naam is te lang (max. 60 tekens).")
        if not problems:
            info = carindex.parse_engine_name(f"{name}_{code}") or {}
            parsed = {k: info.get(k, "") for k in ("fuel", "layout", "aspiration", "era")}
            if not parsed.get("layout"):
                warnings.append("Het tweede deel (bv. V10NM) wordt niet als motorindeling herkend; de game laadt de motor "
                                "wel, maar de naam volgt niet de gewoonte G_<indeling+aanzuiging+tijdperk>_…")
            else:
                n = audio.LAYOUT_CYL.get(str(parsed["layout"]).upper())
                if n and cyl and int(cyl) != n:
                    warnings.append(f"De naam zegt {parsed['layout']} ({n} cilinders), maar de bank/instelling heeft {cyl} cilinders.")
        low = name.lower()
        if any(low == str(a).lower() for a in avoid if a):
            if re.search(r"_mod_\d+$", low):
                warnings.append("Deze naam is al in gebruik door een eerdere mod (in de game of als bank): installeren "
                                "vervangt die versie (met back-up). Wil je beide houden, verhoog dan het nummer (_Mod_2).")
            else:
                warnings.append("Deze naam is al in gebruik (originele motor of eerdere bank): de build zou die motor overschrijven. Kies een eigen naam.")
        return problems, warnings, parsed

    @app.get("/api/workbench/name-check")
    def wb_name_check(name: str = "", vehicle: str = "", bank_id: str = "", cyl: int = 0, part: str = "",
                      parts: str = "", own: int = 0, levels: str = ""):
        """parts: alle aangevinkte onderdelen (komma's), zodat 'Maakt:' ook de Eng/Int-bestanden noemt."""
        exhaust, avoid, rcyl, code = "", [], cyl or None, part if part in PART_CODES else ""
        if re.fullmatch(r"[0-9a-f]{12}", bank_id or "") and (BANKS / bank_id / "meta.json").is_file():
            m = json.loads((BANKS / bank_id / "meta.json").read_text())
            rcyl = rcyl or m.get("cyl")
            avoid.append(engine_base(m.get("name")))
            code = code or bank_part(m)
        code = code or "Exh"
        if vehicle:
            info = read_asset(vehicle, "car_xml").get("info") or {}
            exhaust = info.get("exhaust") or ""
            avoid += [engine_base(v) for v in (info.get("engines") or {}).values()]
        exists = getattr(C, "engine_exists", None)
        if exists and name and exists(name):
            avoid.append(name)
        lv = [x for x in str(levels or "").split(",") if x in ("Stock", "Street", "Sport", "Race")] or None
        own_name, own_notes = None, []
        if own:
            problems, warnings, parsed = check_name(name, rcyl, avoid, code, own=True)
            own_name, p2, own_notes = own_name_problems((name or "").strip(), vehicle, lv)
            problems += p2
            warnings += own_notes
        else:
            problems, warnings, parsed = check_name(name, rcyl, avoid, code)
        base = (name or "").strip()
        all_parts = [code] + [p_ for p_ in PART_CODES if p_ != code and p_ in str(parts or "").split(",")]
        # hoort de naam bij deze auto? (de webinterface vervangt een naam van een vorige auto door het voorstel)
        tail = re.sub(r"[^A-Za-z0-9]+", "_", str(vehicle or "")).strip("_").lower()
        for_vehicle = (tail in base.lower()) if (tail and base) else None
        return {"valid": not problems, "problems": problems, "warnings": warnings, "parsed": parsed,
                "for_vehicle": True if own else for_vehicle,
                "suggestion": own_name or suggest_engine_name(vehicle, exhaust), "own": bool(own), "own_name": own_name,
                "part": code, "parts": all_parts,
                "files": [f"{base}_{p_}.{ext}" for p_ in all_parts for ext in ("zip", "xml")] if not problems else [],
                "car_xml": (re.sub(r"[^A-Za-z0-9._-]+", "_", vehicle) + "-Engine.xml") if vehicle else None}

    def post_workbench(cfgdir: Path):
        audio.post_install(cfgdir)
        out = cfgdir / "out"
        archive = out / "EngineAudioMod_Install.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            mediapc = out / "mediapc"
            if mediapc.is_dir():
                for item in sorted(mediapc.rglob("*")):
                    if item.is_file():
                        z.write(item, item.relative_to(out).as_posix())
            snippet = out / "zipmanifest_snippet.txt"
            if snippet.is_file():
                z.write(snippet, snippet.name)
            car_files = [Path(f).name for f in (json.loads((cfgdir / "config.json").read_text()).get("car") or {}).values()
                         if isinstance(f, str) and f.lower().endswith(".xml")] if (cfgdir / "config.json").is_file() else []
            for filename in ("config.json", "template.xml", *sorted(x.name for x in cfgdir.glob("template_*.xml")), *car_files):
                source = cfgdir / filename
                if source.is_file():
                    z.write(source, f"config/{filename}")
            installer_file = cfgdir / "install.ps1"
            if installer_file.is_file():
                z.write(installer_file, "install.ps1")

    # ---------------------------------------------------------- review van een build (stap 04)
    PREVIEW_RE = re.compile(r"^(Acc|Dec)_\d+_(?:Acc|Dec)_(\d+)\.wav$", re.I)

    def sample_stats(x, sr, rpm, cyl):
        m = audio.arr_metrics(x, sr)
        f = audio.feats(x, sr, rpm, cyl) if m.get("playable") else {}
        return {**m, **f}

    def band_dist(a, b):
        """Spectrale afstand 0..1 tussen twee bandvectoren (1 - cosinus)."""
        a, b = np.asarray(a, float), np.asarray(b, float)
        n = np.linalg.norm(a) * np.linalg.norm(b)
        return round(float(1 - (a @ b) / n), 4) if n else None

    def neighbor_table(rows):
        """Per groep op RPM gesorteerd: niveau- en spectrumsprong naar de vorige/volgende buur."""
        for grp in {r["group"] for r in rows}:
            g = sorted([r for r in rows if r["group"] == grp and r.get("rpm")], key=lambda r: r["rpm"])
            for i, r in enumerate(g):
                for key, j in (("prev", i - 1), ("next", i + 1)):
                    if 0 <= j < len(g) and r.get("bands") and g[j].get("bands"):
                        r[f"{key}_ddb"] = round(r["db"] - g[j]["db"], 2)
                        r[f"{key}_spec"] = band_dist(r["bands"], g[j]["bands"])
        return rows

    def ref_idle_rel_db(meta):
        """Idle-RMS t.o.v. het gemiddelde van Acc_01-03 in de referentiebank (dB), of None."""
        try:
            def rms_of(name):
                x, _sr = audio.read_pcm16(BANKS / str(meta["id"]) / "audio" / (Path(name).stem + ".wav"))
                x = np.asarray(x, dtype=float)
                x = x - x.mean()
                return float(np.sqrt(np.mean(x * x)) + 1e-12)
            idle = [r["name"] for r in meta["rows"] if r["name"].lower().startswith("idle")]
            acc = [r["name"] for r in meta["rows"] if re.match(r"^Acc_0[1-3]_", r["name"])]
            if not idle or not acc:
                return None
            return round(20 * np.log10(rms_of(idle[0]) / np.mean([rms_of(a) for a in acc])), 1)
        except Exception:
            return None

    def ref_rows(bank_id, cyl):
        meta = json.loads((bank_dir(bank_id) / "meta.json").read_text())
        out = []
        for r in meta["rows"]:
            p = BANKS / bank_id / "audio" / (Path(r["name"]).stem + ".wav")
            if not (r.get("rpm") and r.get("kind") == "loop" and p.is_file()):
                continue
            try:
                x, sr = audio.read_pcm16(p)
            except Exception:
                continue
            out.append({"name": r["name"], "group": r["group"].capitalize(), "rpm": r["rpm"], **sample_stats(x, sr, r["rpm"], cyl)})
        return meta, neighbor_table(out)

    def _joblog(jid):
        try:
            return (C.JOBS / jid / "log.txt").read_text(errors="replace")
        except OSError:
            return ""

    def make_advice(built, refs, sources, log_text="", cyl=None, extra=None, part="Exh", levels_ok=True):
        """Vertaal de vergelijking build <-> origineel naar concrete voorstellen.
        Elk voorstel: {severity: hoog|middel|laag, group, title, detail, fix}. part = het onderdeel waarvan de
        samples vergeleken zijn (Exh/Eng/Int): voorstellen en herbouwknoppen gaan alleen over dat onderdeel.
        levels_ok=False: de referentie is een ander onderdeel, dus geen voorstellen over niveau/klankkleur."""
        part = part if part in ("Exh", "Eng", "Int") else "Exh"
        out = []
        def add(sev, grp, title, detail, fix=None):
            out.append({"severity": sev, "group": grp, "title": title, "detail": detail, "fix": fix})
        med = lambda v: float(np.median(v)) if v else None
        for grp in sorted({r["group"] for r in built}):
            rows = [r for r in built if r["group"] == grp]
            d = [r["d_db"] for r in rows if r.get("d_db") is not None]
            m = med(d)
            if m is not None and abs(m) >= 3:
                if grp == "Idle":
                    f = {"param": "idle.gain", "factor": round(10 ** (-m / 20), 2)}
                    how = f"zet 'Idle luider' op ongeveer x{f['factor']} van de huidige waarde"
                else:
                    f = {"param": grp.lower() + "_db", "value": round(-m, 1), "part": part}
                    how = (f"herbouw met {grp}-niveau {-m:+.1f} dB op {part} (knop hieronder), of kies een "
                           + ("luidere bronopname" if m < 0 else "rustiger bronstuk"))
                add("hoog" if abs(m) >= 6 else "middel", grp,
                    f"{grp} is gemiddeld {abs(m):.1f} dB {'stiller' if m < 0 else 'luider'} dan het origineel",
                    f"Mediaan over {len(d)} punten. Voorstel: {how}.", f)
            bad = [r for r in rows if r.get("d_db") is not None and m is not None and abs(r["d_db"] - m) > 6]
            if bad:
                add("middel", grp, f"{len(bad)} {grp}-punt(en) wijken sterk af van de rest van de groep",
                    "RPM: " + ", ".join(str(r["rpm"]) for r in bad[:8]) +
                    ". Voorstel: ander tijdstip in de bronopname voor deze toerentallen, of minder loops (num_loops).",
                    {"param": "bron_ander_stuk", "rpms": [r["rpm"] for r in bad]})
            clicks = [r for r in rows if "loop-click" in r.get("flags", [])]
            if clicks:
                add("hoog", grp, f"{len(clicks)} {grp}-loop(s) kraken bij het herhalen",
                    "RPM: " + ", ".join(f"{r['rpm']} ({r['loop_click']} vs {r.get('ref_loop_click')})" for r in clicks[:6]) +
                    ". Voorstel: ander stuk bron (stabieler toerental, minder ruis) of een langere loop (meer cycli).",
                    {"param": "bron_ander_stuk", "rpms": [r["rpm"] for r in clicks]})
            spec = [r for r in rows if "klankkleur wijkt af" in r.get("flags", [])]
            if len(spec) >= max(2, len(rows) // 3):
                add("laag", grp, f"Klankkleur van {grp} wijkt af van het origineel ({len(spec)}/{len(rows)} punten)",
                    "Voorstel: spektakel-preset/EQ gebruiken of een bron met vergelijkbare helderheid kiezen.",
                    {"param": "spectacle"})
            jumps = [r for r in rows if any(str(f).startswith("niveausprong") for f in r.get("flags", []))]
            if jumps:
                add("middel", grp, f"Niveausprongen tussen buurpunten in {grp} ({len(jumps)}x)",
                    "Hoorbaar als hapering bij optrekken. Voorstel: bronstukken op elkaar afstemmen of een vloeiendere sweep gebruiken.",
                    {"param": "bron_ander_stuk", "rpms": [r["rpm"] for r in jumps]})
            if any(r.get("clipped") for r in rows):
                add("hoog", grp, f"{grp}: samples clippen", "Voorstel: piekniveau (peak_db) verlagen, bv. -4,5 dBFS.",
                    {"param": "peak_db", "value": -4.5})
        extra = extra or {}
        # 0a) idle t.o.v. de laagste Acc-loops, vergeleken met de verhouding van het origineel
        ib, ir = extra.get("idle_rel_built"), extra.get("idle_rel_ref")
        if ib is not None and ir is not None and abs(ib - ir) >= 6:
            add("hoog", "Idle", f"Idle staat {ib - ir:+.0f} dB t.o.v. het origineel ten opzichte van de laagste Acc-loops",
                f"In de build ligt idle {ib:+.0f} dB t.o.v. Acc_01-03, in het origineel {ir:+.0f} dB. "
                + ("Idle overheerst dan het hele toerentalbereik (klinkt als 'alles is idle'). " if ib > ir else "Idle klinkt daardoor te zacht. ")
                + f"Voorstel: herbouw met 'Idle t.o.v. laagste Acc' = {ir:+.0f} dB.", {"param": "idle_rel_db", "value": ir})
        # 0a2) overgang idle -> eerste Acc-loop en niveau van die eerste loop
        accs = sorted([r for r in built if r["group"] == "Acc" and r.get("rpm")], key=lambda r: r["rpm"])
        irpm = extra.get("idle_rpm")
        if irpm and accs:
            gap = accs[0]["rpm"] - irpm
            if gap > 450:
                add("middel", "Idle", f"Grote sprong van idle ({irpm} rpm) naar de eerste Acc-loop ({accs[0]['rpm']} rpm)",
                    f"{gap} rpm zonder tussenliggend geluid: bij optrekken uit stilstand hoor je een plotselinge klankwissel. "
                    "Voorstel: begin de Acc-selectie in stap 04 lager (dicht bij het idle-toerental) of stel het idle-toerental "
                    "in op wat de RPM-curve van je idle-stuk laat zien.", {"param": "acc_start_lager"})
        if len(accs) >= 4:
            dbs = [r["db"] for r in accs if r.get("db") is not None]
            if len(dbs) >= 4:
                nxt = float(np.median(dbs[1:4]))
                if nxt - dbs[0] >= 8:
                    add("middel", "Acc", f"Eerste Acc-loop ({accs[0]['rpm']} rpm) is {nxt - dbs[0]:.0f} dB zachter dan de volgende",
                        "Hoorbare niveausprong net na idle. Meestal begint de Acc-selectie te vroeg (voor de gasgeef-aanzet) "
                        "of is de eerste loop uit een rustig stuk geknipt. Voorstel: start de Acc-selectie iets later of kies "
                        "een luider stuk voor het laagste toerental.", {"param": "bron_ander_stuk", "rpms": [accs[0]["rpm"]]})
        # 0b) klankkleur moet mee stijgen met het toerental (zoals in het origineel)
        for grp in ("Acc", "Dec"):
            def slope(rows):
                rr = sorted([r for r in rows if r.get("centroid") and r.get("rpm")], key=lambda r: r["rpm"])
                n = len(rr) // 3
                if n < 2:
                    return None
                lo = float(np.median([r["centroid"] for r in rr[:n]])); hi = float(np.median([r["centroid"] for r in rr[-n:]]))
                return hi / max(lo, 1.0), lo, hi
            sb = slope([r for r in built if r["group"] == grp]); sr0 = slope([r for r in refs if r["group"] == grp])
            if levels_ok and sb and sr0 and sr0[0] > 1.5 and sb[0] < 0.6 * sr0[0]:
                add("hoog", grp, f"{grp}: klankkleur stijgt nauwelijks mee met het toerental",
                    f"Zwaartepunt van het spectrum gaat in de build van {sb[1]:.0f} naar {sb[2]:.0f} Hz, in het origineel van {sr0[1]:.0f} naar {sr0[2]:.0f} Hz. "
                    "Er zit waarschijnlijk veel laag, niet-toerentalgebonden geluid (dreun, wind, achtergrond) in de bron; dat klinkt als idle op elk toerental. "
                    + (f"Voorstel: herbouw met een lichte hoogdoorlaat op de uitlaat ({part}, bv. 80-120 Hz; hoger kost de grondtoon "
                       "van de uitlaat), of kies een bron waar de motor schoner te horen is." if part == "Exh" else
                       f"Voorstel: herbouw met een hoogdoorlaat (bv. 200-300 Hz) op {part}, of kies een bron waar de motor "
                       "schoner te horen is."),
                    {"param": "highpass_hz", "value": 100 if part == "Exh" else 250, "part": part})
        # 1) RPM-bereik: klopt het toerental/cilinderaantal nog met het origineel?
        for grp in sorted({r["group"] for r in built}):
            b = [r["rpm"] for r in built if r["group"] == grp and r.get("rpm")]
            q = [r["rpm"] for r in refs if r["group"] == grp and r.get("rpm")]
            if b and q and (max(b) < 0.6 * max(q) or max(b) > 1.6 * max(q)):
                add("hoog", grp, f"{grp}-RPM-bereik ({min(b)}-{max(b)}) wijkt sterk af van het origineel ({min(q)}-{max(q)})",
                    f"Dit wijst op een verkeerd cilinderaantal ({cyl}) of verkeerde begin/eind-RPM in stap 04. "
                    "Controleer 'Cilinders' bij het bouwen en bouw opnieuw met het juiste aantal.",
                    {"param": "cyl"})
        # 2) 'blazende'/ruisachtige loops: klankkleur wijkt veel meer af van beide buren dan gebruikelijk
        for grp in sorted({r["group"] for r in built}):
            rows = [r for r in built if r["group"] == grp]
            vals = [max(r.get("prev_spec") or 0, r.get("next_spec") or 0) for r in rows]
            typ = float(np.median([v for v in vals if v])) if any(vals) else 0
            odd = [r for r, v in zip(rows, vals) if v > max(0.12, 3 * typ)
                   and (r.get("prev_spec") or 0) > 0.08 and (r.get("next_spec") or 0) > 0.08]
            if odd:
                add("hoog", grp, f"{grp}: loop(s) klinken anders dan hun buren (mogelijk ruis/blazend geluid)",
                    "RPM: " + ", ".join(str(r["rpm"]) for r in odd[:8]) +
                    ". Meestal wind/achtergrondruis of te weinig bronmateriaal op dat toerental. Voorstel: ander stuk bron "
                    "(bv. tweede opname) voor dit RPM-gebied, of de bronopname vooraf opschonen (ruis wegfilteren).",
                    {"param": "bron_ander_stuk", "rpms": [r["rpm"] for r in odd]})
        # 3) pitch-correctie uit het buildlog: bron had geen granules dicht bij dit toerental
        import re as _re
        far = [(int(a), int(b), float(c)) for a, b, c in
               _re.findall(r"loop (\d+) rpm: dichtstbijzijnde bron is (\d+) rpm \(pitch-correctie ([\d.]+)x\)", log_text or "")]
        if far:
            add("middel", "Acc/Dec", f"{len(far)} loop(s) zijn met pitch-correctie gemaakt omdat de bron dat toerental mist",
                "RPM: " + ", ".join(f"{a} (bron {b})" for a, b, _c in far[:8]) +
                ". Dit klinkt vaak vreemd. Voorstel: een opname die dat toerentalgebied langzamer doorloopt (of een extra opname voor dat stuk).",
                {"param": "bron_ander_stuk", "rpms": [a for a, _b, _c in far]})
        # 4) algemeen iets luider dan het origineel (voorkeur: +1..+3 dB)
        ad = [r["d_db"] for r in built if r["group"] in ("Acc", "Dec") and r.get("d_db") is not None]
        if ad and -3 < float(np.median(ad)) < 0.5:
            add("laag", "Acc/Dec", f"Mod is {float(np.median(ad)):+.1f} dB t.o.v. het origineel; je wilde iets luider",
                "Voorstel: piekniveau (peak_db) naar -1,5 dBFS of volume in de xml +1..2 dB.",
                {"param": "peak_db", "value": -1.5})
        for sr_ in sources:
            if sr_.get("error") or sr_.get("db") is None or sr_.get("ref_db") is None:
                continue
            dd = sr_["db"] - sr_["ref_db"]
            if abs(dd) >= 8:
                add("laag", sr_["role"], f"Bronopname {sr_['role']} is {abs(dd):.0f} dB {'stiller' if dd < 0 else 'luider'} dan het origineel",
                    "Dit verschil komt deels in de mod terecht (Acc/Dec delen een piekniveau).")
        order = {"hoog": 0, "middel": 1, "laag": 2}
        return sorted(out, key=lambda a: order[a["severity"]])

    @app.post("/api/workbench/review-build")
    def wb_review_build(body: dict):
        """Vergelijk de gebouwde mod (job) met de basisbank: loop-click, niveau/spectrum t.o.v. het originele
        sample op dezelfde RPM en t.o.v. de buren, plus de bronopnames uit stap 02/03."""
        jid = str(body.get("job_id") or "")
        if not re.fullmatch(r"[0-9a-f]{12}", jid):
            raise HTTPException(400, "Ongeldig job-id.")
        pdirs = sorted((C.JOBS / jid / "cfg" / "out" / "preview").glob("*/"))
        if not pdirs:
            raise HTTPException(404, "Deze build heeft geen preview-samples (nog bezig of mislukt).")
        # welk onderdeel: gevraagd, anders het hoofdonderdeel van de build (vroeger: alfabetisch het eerste = Eng)
        by_part = {}
        for d_ in pdirs:
            mp_ = re.search(r"_(Exh|Eng|Int)$", d_.name.rstrip("/"), re.I)
            by_part.setdefault(mp_.group(1).capitalize() if mp_ else "Exh", d_)
        try:
            jcfg = json.loads((C.JOBS / jid / "cfg" / "config.json").read_text())
        except (OSError, ValueError):
            jcfg = {}
        main = jcfg.get("main_part") if jcfg.get("main_part") in by_part else ("Exh" if "Exh" in by_part else next(iter(by_part)))
        want = str(body.get("part") or "")
        if want and want not in by_part:
            raise HTTPException(400, f"Deze build heeft geen onderdeel {want} (wel: {', '.join(by_part)}).")
        part = want or main
        pdir = by_part[part]
        # referentie: de bank van hetzelfde onderdeel (zoals bij het bouwen gekozen), anders de gekozen basisbank
        bank_id = str(body.get("bank_id") or "")
        own_ref = ((jcfg.get("channels") or {}).get(part) or {}).get("ref_bank")
        if own_ref and (BANKS / own_ref / "meta.json").is_file():
            bank_id = own_ref
        ref_meta, refs = ref_rows(bank_id, int(body.get("cyl") or 0) or 8)
        ref_part = bank_part(ref_meta)
        same_part = ref_part == part
        ref_note = None if same_part else (
            f"Er is geen leesbare {part}-bank met samples: vergeleken met de {ref_part}-bank '{ref_meta.get('name')}'. "
            f"Niveau en klankkleur van {part} en {ref_part} verschillen van nature (bv. motorruimte vs uitlaat); "
            "die vergelijking en de voorstellen daarover zijn weggelaten.")
        ref_note_en = None if same_part else (
            f"There is no readable {part} bank with samples: compared with the {ref_part} bank '{ref_meta.get('name')}'. "
            f"Level and tone of {part} and {ref_part} differ by nature (e.g. engine bay vs exhaust); "
            "that comparison and the suggestions about it are left out.")
        cyl = int(body.get("cyl") or ref_meta.get("cyl") or 8)
        built = []
        for w in sorted(pdir.glob("*.wav")):
            m = PREVIEW_RE.match(w.name)
            if not m:
                continue
            try:
                x, sr = audio.read_pcm16(w)
            except Exception:
                continue
            built.append({"name": w.name, "group": m.group(1).capitalize(), "rpm": int(m.group(2)),
                          **sample_stats(x, sr, int(m.group(2)), cyl)})
        neighbor_table(built)
        idle_extra = {}
        try:
            iw = sorted(pdir.glob("Idle*.wav"))
            lows = sorted([r for r in built if r["group"] == "Acc"], key=lambda r: r["rpm"])[:3]
            if iw and lows:
                xi, sri = audio.read_pcm16(iw[0])
                idb = audio.arr_metrics(xi, sri).get("db")
                if idb is not None:
                    idle_extra["idle_rel_built"] = round(idb - float(np.mean([r["db"] for r in lows])), 1)
                    idle_extra["idle_rel_ref"] = ref_idle_rel_db(ref_meta)
                mi = re.search(r"_(\d{3,5})(?:_ADPCM)?\.wav$", iw[0].name)
                if mi:
                    idle_extra["idle_rpm"] = int(mi.group(1))
        except Exception:
            idle_extra = {}
        for r in built:
            same = [q for q in refs if q["group"] == r["group"]]
            near = min(same, key=lambda q: abs(q["rpm"] - r["rpm"]), default=None)
            flags = []
            if near:
                r["ref_name"], r["ref_rpm"] = near["name"], near["rpm"]
                r["ref_loop_click"], r["ref_db"] = near.get("loop_click"), near.get("db")
                r["d_db"] = round(r["db"] - near["db"], 2) if near.get("db") is not None else None
                r["spec_vs_ref"] = band_dist(r["bands"], near["bands"]) if r.get("bands") and near.get("bands") else None
                lim = max(1.0, (near.get("loop_click") or 0) * 1.5)
                if (r.get("loop_click") or 0) > max(1.5, lim):
                    flags.append("loop-click")
                if not same_part:  # ander onderdeel: niveau/klank niet vergelijkbaar
                    r["d_db"] = r["spec_vs_ref"] = None
                if r["d_db"] is not None and abs(r["d_db"]) > 6:
                    flags.append("niveau wijkt af")
                if r["spec_vs_ref"] is not None and r["spec_vs_ref"] > 0.25:
                    flags.append("klankkleur wijkt af")
            if r.get("clipped"):
                flags.append("clipping")
            for k in ("prev", "next"):
                if abs(r.get(f"{k}_ddb") or 0) > 4:
                    flags.append(f"niveausprong naar {k == 'prev' and 'vorige' or 'volgende'} buur")
            r["flags"] = list(dict.fromkeys(flags))
            for q in (r, ):
                q.pop("bands", None)
        for q in refs:
            q.pop("bands", None)
        # referentie-mediaan voor buren: wat is bij het origineel 'normaal'?
        def med(rows, key):
            v = [abs(r[key]) for r in rows if r.get(key) is not None]
            return round(float(np.median(v)), 3) if v else None
        summary = {"built": len(built), "flagged": sum(1 for r in built if r["flags"]),
                   "loop_click_built": med(built, "loop_click"), "loop_click_ref": med(refs, "loop_click"),
                   "neighbor_ddb_built": med(built, "next_ddb"), "neighbor_ddb_ref": med(refs, "next_ddb"),
                   "neighbor_spec_built": med(built, "next_spec"), "neighbor_spec_ref": med(refs, "next_spec")}
        sources = []
        for s in body.get("sources") or []:
            try:
                p = C.safe_path(s["path"])
                x, sr = audio.read_pcm16(p)
                a, b = int(float(s.get("start", 0)) * sr), int(float(s.get("end", 0)) * sr) or x.size
                seg = x[a:b] if b > a else x
                st = audio.feats(seg, sr, None, cyl)
                grp = str(s.get("role") or "").capitalize()
                rr = [q for q in refs if q["group"] == grp]
                sources.append({"role": grp, "dur": round(seg.size / sr, 2), "db": st["db"], "centroid": st["centroid"],
                                "ref_db": round(float(np.mean([q["db"] for q in rr])), 2) if rr else None,
                                "ref_centroid": round(float(np.mean([q["centroid"] for q in rr]))) if rr else None})
            except Exception as e:
                sources.append({"role": s.get("role"), "error": str(e)[:120]})
        if not same_part:
            idle_extra.pop("idle_rel_ref", None)
            for x_ in sources:
                x_["ref_db"] = x_["ref_centroid"] = None
        return {"job": jid, "dir": pdir.name, "part": part, "parts": list(by_part), "main_part": main,
                "ref_bank": ref_meta.get("id"), "ref_name": ref_meta.get("name"), "ref_part": ref_part, "ref_note": ref_note,
                "ref_note_en": ref_note_en,
                "built": built, "reference": refs, "summary": summary, "sources": sources,
                "advice": make_advice(built, refs, sources, _joblog(jid), cyl, idle_extra, part, levels_ok=same_part)}

    def save_raw(jid, raw):
        """Bewaar de ruwe bronopnames (bv. de YouTube-wav's) bij de build, zodat je ze later opnieuw kunt knippen."""
        items = []
        seen = set()
        for i, r_ in enumerate((raw or [])[:8]):
            try:
                src = Path(C.safe_path(str(r_.get("path"))))
            except HTTPException:
                continue
            if src in seen:
                continue
            seen.add(src)
            d = C.JOBS / jid / "raw"
            d.mkdir(parents=True, exist_ok=True)
            fn = f"{i + 1}_{re.sub(r'[^A-Za-z0-9._-]+', '_', src.name)[:80]}"
            shutil.copyfile(src, d / fn)
            ent = {"file": fn, "label": str(r_.get("label") or src.name)[:160]}
            for k_ in ("kind", "url", "title", "channel", "query"):
                v_ = r_.get(k_)
                if isinstance(v_, str) and v_.strip():
                    ent[k_] = v_.strip()[:300]
            if isinstance(r_.get("roles"), list):
                ent["roles"] = [str(x)[:40] for x in r_["roles"][:12]]
            regs = clean_regions(r_.get("regions"))  # R6-4: geknipte stukken per rol
            if regs:
                ent["regions"] = regs
            items.append(ent)
        if items:
            (C.JOBS / jid / "raw" / "index.json").write_text(json.dumps(items, ensure_ascii=False))

    @app.get("/api/workbench/builds")
    def wb_builds():
        """Bewaarde builds met parameters, geknipte bronnen en ruwe opnames (voor het tabblad 'Bewaarde mods')."""
        with closing(C.db()) as c:
            rows = [dict(r) for r in c.execute(
                "SELECT * FROM jobs WHERE plugin=? AND op IN ('workbench-build','workbench-clone') AND status='done' "
                "ORDER BY created DESC LIMIT 150", (ID,))]
        out = []
        for r in rows:
            d = C.JOBS / r["id"]
            try:
                name = json.loads(r["argv"])[0]
            except (ValueError, IndexError, TypeError):
                name = r["id"]
            item = {"id": r["id"], "op": r["op"], "name": name, "created": r["created"], "vehicle": None,
                    "parts": [], "cyl": None, "peak_db": None, "sources": [], "raw": []}
            cf = d / "cfg" / "config.json"
            if cf.is_file():
                try:
                    cfgj = json.loads(cf.read_text())
                except ValueError:
                    cfgj = {}
                car = (cfgj.get("car") or {}).get("engine_xml") or ""
                item.update(vehicle=cfgj.get("vehicle") or re.sub(r"-Engine\.xml$", "", car, flags=re.I) or None,
                            cyl=cfgj.get("cylinders"), peak_db=cfgj.get("peak_db"), parts=list((cfgj.get("channels") or {})),
                            rebuilt_from=cfgj.get("rebuilt_from") if isinstance(cfgj.get("rebuilt_from"), dict) else None)
                for part_, ch in (cfgj.get("channels") or {}).items():
                    for role in ("Acc", "Dec", "Idle"):
                        fn = (ch.get(role) or {}).get("sweep") or (ch.get(role) or {}).get("file")
                        f_ = d / "cfg" / fn if fn else None
                        if f_ and f_.is_file():
                            ent = {"part": part_, "role": role, "path": str(f_), "size": f_.stat().st_size}
                            if role == "Idle":
                                ent["gain"] = ch[role].get("gain")
                                ent["rpm"] = ch[role].get("rpm")
                                ent["rel_db"] = ch[role].get("rel_db")
                            else:
                                ent["rpm_start"] = ch[role].get("rpm_start")
                                ent["rpm_end"] = ch[role].get("rpm_end")
                                ent["loops"] = len(ch[role].get("loops") or [])
                            item["sources"].append(ent)
            ri = d / "raw" / "index.json"
            if ri.is_file():
                try:
                    for e_ in json.loads(ri.read_text()):
                        f_ = d / "raw" / e_["file"]
                        if f_.is_file():
                            item["raw"].append({"path": str(f_), "label": e_.get("label"), "size": f_.stat().st_size,
                                                "kind": e_.get("kind"), "url": e_.get("url"), "title": e_.get("title"),
                                                "channel": e_.get("channel"), "query": e_.get("query"),
                                                "roles": e_.get("roles") or []})
                except (ValueError, KeyError):
                    pass
            if item["op"] == "workbench-clone":
                item["vehicle"] = item["vehicle"] or None
            if not item.get("rebuilt_from"):   # herbouw van voor ronde 9: de eerste logregel noemt de oorspronkelijke build
                try:
                    with open(d / "log.txt", errors="replace") as fh:
                        m = re.match(r"Herbouw van job ([0-9a-f]{12})", fh.readline())
                    if m:
                        item["rebuilt_from"] = {"job": m.group(1), "root": m.group(1), "how": "rebuild", "changes": []}
                except OSError:
                    pass
            out.append(item)
        return out

    REBUILD_KEYS = ("peak_db", "cyl", "ingame", "idle_gain", "idle_rel_db", "highpass_hz", "acc_db", "dec_db",
                    "ingame_opts", "idle_scale", "spectacle", "idle_source")

    def version_link(parent, how, extra=None):
        """Ronde 9: herbouw = nieuwe versie van de oorspronkelijke build (Bewaarde mods toont ze eronder).
        root = de eerste build van de reeks, ook bij een herbouw van een herbouw."""
        if not re.fullmatch(r"[0-9a-f]{12}", str(parent or "")):
            return None
        root = parent
        try:
            prev = json.loads((C.JOBS / parent / "cfg" / "config.json").read_text()).get("rebuilt_from") or {}
            if re.fullmatch(r"[0-9a-f]{12}", str(prev.get("root") or "")):
                root = prev["root"]
        except (OSError, ValueError):
            pass
        how = how if how in ("rebuild", "simulator", "autoaudio", "research") else "rebuild"
        return {"job": parent, "root": root, "how": how, **(extra or {})}

    @app.post("/api/workbench/rebuild")
    async def wb_rebuild(body: dict):
        """Bouw een eerdere build opnieuw met nieuwe instellingen, zonder de video's/knipsels opnieuw te doen.
        De bronopnames (cfg/*.wav) en config.json blijven per job bewaard."""
        jid = str(body.get("job_id") or "")
        if not re.fullmatch(r"[0-9a-f]{12}", jid):
            raise HTTPException(400, "Ongeldig job-id.")
        src = C.JOBS / jid / "cfg"
        if not (src / "config.json").is_file():
            raise HTTPException(404, "Van deze build zijn de bronbestanden niet (meer) bewaard.")
        config = json.loads((src / "config.json").read_text())
        for ch in config.get("channels", {}).values():
            for role in ("Acc", "Dec"):
                f = (ch.get(role) or {}).get("sweep")
                if f and not (src / f).is_file():
                    raise HTTPException(404, f"Bronbestand {f} ontbreekt; deze build kan niet herbouwd worden.")
        if body.get("peak_db") not in (None, ""):
            try:
                pk = float(body["peak_db"])
            except (TypeError, ValueError):
                raise HTTPException(400, "Ongeldig piekniveau.")
            if not -12 <= pk <= -0.1:
                raise HTTPException(400, "Piekniveau moet tussen -12 en -0,1 dBFS liggen.")
            config["peak_db"] = pk
        if body.get("cyl") not in (None, ""):
            cy = int(body["cyl"])
            if not 1 <= cy <= 16:
                raise HTTPException(400, "Cilinders moet tussen 1 en 16 liggen.")
            config["cylinders"] = cy
        if body.get("ingame") in (True, False):
            for ch in config.get("channels", {}).values():
                ch["ingame"] = bool(body["ingame"])
        if body.get("idle_gain") not in (None, ""):
            try:
                g = float(body["idle_gain"])
            except (TypeError, ValueError):
                raise HTTPException(400, "Ongeldige idle-versterking")
            if not 0.25 <= g <= 8:
                raise HTTPException(400, "Idle-versterking moet tussen 0,25 en 8 liggen")
            for ch in config.get("channels", {}).values():
                if ch.get("Idle"):
                    ch["Idle"]["gain"] = g
        if body.get("idle_rel_db") not in (None, ""):
            try:
                rd = float(body["idle_rel_db"])
            except (TypeError, ValueError):
                raise HTTPException(400, "Ongeldige idle-verhouding")
            if not -30 <= rd <= 6:
                raise HTTPException(400, "Idle-verhouding moet tussen -30 en +6 dB liggen")
            only = str(body.get("idle_rel_part") or "")
            for pc, ch in config.get("channels", {}).items():
                if ch.get("Idle") and ((only == pc) if only else pc != "Exh"):
                    ch["Idle"]["rel_db"] = rd
        if body.get("highpass_hz") not in (None, ""):
            try:
                hz = float(body["highpass_hz"])
            except (TypeError, ValueError):
                raise HTTPException(400, "Ongeldige hoogdoorlaat")
            if not 0 <= hz <= 2000:
                raise HTTPException(400, "Hoogdoorlaat moet tussen 0 en 2000 Hz liggen")
            only_hp = str(body.get("highpass_part") or "")
            if only_hp and only_hp not in config.get("channels", {}):
                raise HTTPException(400, f"Deze build heeft geen onderdeel {only_hp}")
            for pc, ch in config.get("channels", {}).items():
                if (pc == only_hp) if only_hp else (pc != "Exh" or body.get("highpass_all")):
                    if hz > 0:
                        ch["eq"] = {**(ch.get("eq") or {}), "highpass": hz}
                    else:
                        (ch.get("eq") or {}).pop("highpass", None)
        only_g = str(body.get("gain_part") or "")
        if only_g and only_g not in config.get("channels", {}):
            raise HTTPException(400, f"Deze build heeft geen onderdeel {only_g}")
        for role, key in (("Acc", "acc_db"), ("Dec", "dec_db")):  # relatief t.o.v. deze build (bv. +6 = 6 dB luider)
            if body.get(key) in (None, ""):
                continue
            try:
                db = float(body[key])
            except (TypeError, ValueError):
                raise HTTPException(400, f"Ongeldig {role}-niveau")
            if not -24 <= db <= 24:
                raise HTTPException(400, f"{role}-niveau moet tussen -24 en +24 dB liggen")
            for pc, ch in config.get("channels", {}).items():
                if only_g and pc != only_g:
                    continue
                g_ = dict(ch.get("gain_db") or {})
                g_[role] = round(float(g_.get(role, 0.0)) + db, 2)
                ch["gain_db"] = g_
        io = body.get("ingame_opts")  # stap 7 (Audiomod-simulator): RELATIEF, opgeteld bij wat er al staat
        if io not in (None, "", {}):
            if not isinstance(io, dict):
                raise HTTPException(400, "ingame_opts moet per onderdeel een object zijn")
            for pc, o in io.items():
                ch = config.get("channels", {}).get(pc)
                if ch is None or not isinstance(o, dict):
                    raise HTTPException(400, f"Deze build heeft geen onderdeel {pc}")
                cur = dict(ch.get("ingame_opts") or {})
                try:
                    te = dict(cur.get("tilt_extra") or {})
                    for k, v in (o.get("tilt_extra") or {}).items():
                        if k not in ("Acc", "Dec", "Idle"):
                            raise HTTPException(400, f"tilt_extra: onbekend {k}")
                        te[k] = round(max(-3.0, min(3.0, float(te.get(k, 0.0)) + float(v))), 2)
                    if te:
                        cur["tilt_extra"] = te
                    if o.get("slope_extra") not in (None, ""):
                        cur["slope_extra"] = round(max(-2.0, min(2.0, float(cur.get("slope_extra") or 0.0)
                                                                 + float(o["slope_extra"]))), 2)
                except (TypeError, ValueError):
                    raise HTTPException(400, "Ongeldige ingame_opts")
                ch["ingame_opts"] = cur
        if body.get("idle_scale") not in (None, ""):  # relatief t.o.v. de bewaarde waarde (bv. 2 = dubbel zo luid)
            try:
                f_ = float(body["idle_scale"])
            except (TypeError, ValueError):
                raise HTTPException(400, "Ongeldige idle-factor")
            for ch in config.get("channels", {}).values():
                if ch.get("Idle"):
                    ch["Idle"]["gain"] = round(min(8.0, max(0.25, float(ch["Idle"].get("gain", 2.0)) * f_)), 3)
        chans = config.get("channels", {})
        if "spectacle" in body:   # spektakellaag (plofjes/crackles bij gas los) op één onderdeel, standaard het hoofdonderdeel
            sp_part = str(body.get("spectacle_part") or config.get("main_part") or "Exh")
            if sp_part not in chans:
                raise HTTPException(400, f"Deze build heeft geen onderdeel {sp_part}")
            sv = spectacle_value(body.get("spectacle"))
            if sv is None:
                chans[sp_part].pop("spectacle", None)
            else:
                chans[sp_part]["spectacle"] = sv
        idle_src = None
        if body.get("idle_source"):   # andere idle-opname (bv. koude start) voor alle onderdelen of één onderdeel
            isrc = body["idle_source"] if isinstance(body["idle_source"], dict) else {"path": body["idle_source"]}
            idle_src = Path(C.safe_path(str(isrc.get("path") or "")))
            if not idle_src.is_file() or idle_src.suffix.lower() != ".wav":
                raise HTTPException(400, "Idle-opname niet gevonden (verwacht een .wav uit Knippen)")
            try:
                irpm = int(float(isrc.get("rpm") or 0))
            except (TypeError, ValueError):
                raise HTTPException(400, "Ongeldig idle-toerental")
            if not 300 <= irpm <= 3000:
                raise HTTPException(400, "Idle-toerental moet tussen 300 en 3000 liggen")
            only_i = str(body.get("idle_part") or "")
            if only_i and only_i not in chans:
                raise HTTPException(400, f"Deze build heeft geen onderdeel {only_i}")
            for pc, ch in chans.items():
                if only_i and pc != only_i:
                    continue
                old_i = ch.get("Idle") or {}
                ch["Idle"] = {**old_i, "file": f"{pc.lower()}_idle.wav", "rpm": irpm,
                              "cycles": int(old_i.get("cycles") or 32), "gain": float(old_i.get("gain") or 2.0)}
        changes = [k for k in REBUILD_KEYS if k in body and body.get(k) not in (None, "", {})]
        config["rebuilt_from"] = version_link(jid, str(body.get("how") or "rebuild"), {"changes": changes})
        new = uuid.uuid4().hex[:12]
        dst = C.JOBS / new / "cfg"
        dst.parent.mkdir(parents=True)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("out"))
        if idle_src is not None:
            for pc, ch in chans.items():
                if not body.get("idle_part") or pc == body.get("idle_part"):
                    shutil.copyfile(idle_src, dst / ch["Idle"]["file"])
        if (C.JOBS / jid / "raw").is_dir():
            shutil.copytree(C.JOBS / jid / "raw", C.JOBS / new / "raw")
        car = config.get("car") if isinstance(config.get("car"), dict) else {}
        lv_notes = []
        if car.get("engine_xml") and config.get("name") and (dst / car["engine_xml"]).is_file():
            # 1.16: de auto-xml van toen kan oud zijn (bv. een eigen Race-motor die er later bij kwam): opnieuw op de
            # huidige auto-xml, met dezelfde levels en dezelfde keuze voor eigen Race-banken
            veh = clean(config.get("vehicle") or re.sub(r"-Engine\.xml$", "", car["engine_xml"], flags=re.I), "")
            config["car"] = {**car, **await car_levels(
                {"levels": car.get("levels"), "levels_by_channel": car.get("levels_by_channel"),
                 "replace_own_race": car.get("replace_own_race")},
                veh, car["engine_xml"], config["name"], list(config.get("channels") or {}), dst / car["engine_xml"],
                lv_notes)}
        (dst / "config.json").write_text(json.dumps(config, indent=2))
        (C.JOBS / new / "out").mkdir(exist_ok=True)
        name = config.get("name") or new
        (C.JOBS / new / "log.txt").write_text(f"Herbouw van job {jid}: {name}\n" + "".join(f"  {n_}\n" for n_ in lv_notes))
        C.newjob(new, ID, "workbench-build", [name])
        import asyncio
        asyncio.create_task(C.run_cli(new, C.TOOL / SCRIPT, ["build", "config.json", "--wav-preview"], dst,
                                      append=True, post=post_workbench))
        return {"id": new, "name": name, "from": jid, "cyl": config.get("cylinders"), "peak_db": config.get("peak_db"),
                "parts": list(config.get("channels", {}))}

    LEVELS4 = ("Stock", "Street", "Sport", "Race")
    PART_CH = {"Exh": "Exhaust", "Eng": "Engine", "Int": "Intake"}

    async def car_levels(body, vehicle, car_name, name, parts, car_copy, notes):
        """1.16: welke levels elk kanaal krijgt. Gekozen levels gelden voor alle kanalen, behalve Race op een kanaal met
        een eigen Race-bank (eigen kopie zoals BMW_M3_21R_Eng, of een bank in mediapc): die blijft staan, tenzij Race
        uitdrukkelijk gekozen is (replace_own_race, of alleen Race aangevinkt). Gemeten op de auto-xml zoals de game
        hem nu leest; die komt ook in de build (de kopie van de import kan oud zijn). Installeren controleert het
        opnieuw op de dan geldende auto-xml."""
        levels = [lv for lv in LEVELS4 if lv in (body.get("levels") or LEVELS4)] or list(LEVELS4)
        explicit = bool(body.get("replace_own_race")) or levels == ["Race"]
        new = {PART_CH[p]: f"{name}_{p}" for p in parts if p in PART_CH}
        want = levels
        lbc = body.get("levels_by_channel")
        if isinstance(lbc, dict):   # automatische audiomod: al per kanaal bepaald
            want = {ch: [lv for lv in levels if lv in (lbc.get(ch) or [])] if isinstance(lbc.get(ch), list) else levels
                    for ch in new}
        got = None
        plan_fn = getattr(C, "cars_level_plan", None)
        if plan_fn and re.fullmatch(r"[A-Za-z0-9_.\-]+", vehicle or ""):
            try:
                got = await asyncio.to_thread(plan_fn, vehicle, car_name, new, want, explicit)
            except Exception:   # game-bron niet bereikbaar: de kopie van de import; installeren controleert opnieuw
                got = None
        if got:
            car_copy.write_bytes(got["raw"])
            plan, kept = got["plan"], got["kept"]
        else:
            try:
                cur = carindex.parse_car_xml(car_copy.read_text(encoding="utf-8-sig", errors="replace"))["channels"]
            except OSError:
                cur = {}
            plan, kept = OC.race_keep(vehicle, cur, new, want, explicit)
            notes.append("auto-xml: de kopie van de import gebruikt (niet gevonden in de game of game-bron niet "
                         "bereikbaar); installeren past de levels toe op de dan geldende auto-xml")
        k_nl, _k_en = OC.kept_text(kept)
        if k_nl:
            notes.append(k_nl + " Vink 'ook eigen Race-bank vervangen' aan om die toch te vervangen.")
        return {"engine_xml": car_name, "levels": levels, "levels_by_channel": plan,
                "replace_own_race": explicit, "race_kept": kept}

    @app.post("/api/workbench/build")
    async def wb_build(body: dict):
        name = (body.get("name") or "").strip()
        own = bool(body.get("own_copy"))
        problems, _w, _p = check_name(name, code=str(body.get("part") or "Exh") if body.get("part") in PART_CODES else "Exh",
                                      own=own)
        if own and not problems:
            _e, p2, _n = own_name_problems(name, body.get("vehicle"), body.get("levels"))
            problems += p2
        if problems:
            raise HTTPException(400, "Motornaam: " + " ".join(problems))
        reference_id = body.get("reference_id")
        if not reference_id:
            raise HTTPException(400, "Kies een referentiebank; de RPM-punten en loopcycli daarvan worden hergebruikt.")
        reference_meta = json.loads((bank_dir(reference_id) / "meta.json").read_text())
        part = str(body.get("part") or "").strip() or bank_part(reference_meta)
        if part not in PART_CODES:
            import channels
            t = channels.CHANNEL_TYPES.get(part)
            raise HTTPException(400, f"Onderdeel {part}{' (' + t['label'] + ')' if t else ''} kan nog niet gebouwd worden; "
                                     f"kies {', '.join(PART_CODES)}.")
        cyl = int(body.get("cyl") or reference_meta.get("cyl") or 8)
        if not 1 <= cyl <= 16:
            raise HTTPException(400, "Cilinders moet tussen 1 en 16 liggen.")
        vehicle = clean(body.get("vehicle") or reference_meta.get("vehicle"), "default_vehicle")
        asset_root = vehicle_dir(vehicle)
        if reference_meta.get("manifest_missing"):
            raise HTTPException(400, "Referentiebank heeft ontbrekende manifest-bestanden; herstel de bank voordat je bouwt.")
        # Onderdelen: het hoofdonderdeel plus optionele extra onderdelen ("parts"), elk met eigen
        # bronopnames (bv. een andere video voor alleen de uitlaat) en eventueel eigen referentiebank.
        specs = [{"part": part, "meta": reference_meta, "own_bank": True, "auto": False, "sources": body.get("sources") or {}}]
        for ex in body.get("parts") or []:
            xp = str(ex.get("part") or "").strip()
            if xp not in PART_CODES:
                raise HTTPException(400, f"Onderdeel {xp or '?'} kan niet gebouwd worden; kies {', '.join(PART_CODES)}.")
            if any(sp["part"] == xp for sp in specs):
                raise HTTPException(400, f"Onderdeel {xp} staat dubbel in de build.")
            xm, auto = None, False
            if ex.get("reference_id"):
                xm = json.loads((bank_dir(ex["reference_id"]) / "meta.json").read_text())
            else:  # zelfde auto, juiste onderdeel: nieuwste bank met die code
                cands = []
                for f_ in BANKS.glob("*/meta.json"):
                    try:
                        m_ = json.loads(f_.read_text())
                    except (OSError, ValueError):
                        continue
                    if (m_.get("vehicle") == reference_meta.get("vehicle") or engine_base(m_.get("name")) == engine_base(reference_meta.get("name"))) \
                            and bank_part(m_) == xp and (m_.get("rows") or (m_.get("xml_only") and bank_engine_xml(m_))):
                        cands.append(m_)
                if cands:  # eerst banken met samples (eigen RPM-punten), dan XML-only; daarbinnen de nieuwste
                    xm, auto = max(cands, key=lambda m_: (bool(m_.get("rows")), m_.get("created", 0))), True
            specs.append({"part": xp, "meta": xm or reference_meta, "own_bank": xm is not None, "auto": auto,
                          "sources": ex.get("sources") or {}})

        def ref_pts(meta, role):
            return [r for r in meta["rows"]
                    if r.get("group", "").lower() == role.lower()
                    and r.get("kind") == "loop" and r.get("rpm")
                    and not r["name"].lower().startswith("idle")]

        for sp in specs:
            for role in ("Acc", "Dec") if not sp["meta"].get("xml_only") else ():
                if len(ref_pts(sp["meta"], role)) < 2:
                    raise HTTPException(400, f"Referentiebank voor {sp['part']} heeft onvoldoende {role}-RPM-punten.")
            for role in ("Acc", "Dec"):
                s_ = sp["sources"].get(role) or {}
                if not s_.get("path"):
                    raise HTTPException(400, f"Bronopname voor {sp['part']} {role} ontbreekt.")
                s_["path"] = C.safe_path(s_["path"])
                s_["rpm_start"] = float(s_.get("rpm_start") or (1500 if role == "Acc" else 7000))
                s_["rpm_end"] = float(s_.get("rpm_end") or (7000 if role == "Acc" else 1300))
                s_["num_loops"] = int(s_.get("num_loops") or 16)
                if s_["rpm_start"] <= 0 or s_["rpm_end"] <= 0 or s_["num_loops"] < 2:
                    raise HTTPException(400, f"Ongeldige {sp['part']} {role}-parameters.")
                try:  # testronde 8: Dec luider (stap 04), bovenop de in-game maatstaf
                    s_["gain_db"] = buildsrc.role_gain_db(s_.get("gain_db"))
                except ValueError as e:
                    raise HTTPException(400, f"{sp['part']} {role}: {e}")
            idle = sp["sources"].get("Idle")
            if idle and idle.get("path") and idle.get("gain") not in (None, ""):
                try:
                    igain = float(idle["gain"])
                except (TypeError, ValueError):
                    raise HTTPException(400, "Ongeldige idle-versterking")
                if not 0.25 <= igain <= 8:
                    raise HTTPException(400, "Idle-versterking moet tussen 0,25 en 8 liggen")
        jid = uuid.uuid4().hex[:12]
        cfg = C.JOBS / jid / "cfg"
        cfg.mkdir(parents=True)
        (C.JOBS / jid / "out").mkdir(exist_ok=True)
        channels_cfg, build_notes = {}, []
        for sp in specs:
            tag, meta, sources = sp["part"].lower(), sp["meta"], sp["sources"]
            channel = {}
            for role in ("Acc", "Dec"):
                s_ = sources[role]
                target = cfg / f"{tag}_{role.lower()}_sweep.wav"
                shutil.copyfile(s_["path"], target)
                channel[role] = {"sweep": target.name, "rpm_start": s_["rpm_start"],
                                 "rpm_end": s_["rpm_end"], "num_loops": s_["num_loops"]}
                g = buildsrc.guide_cfg(s_.get("guide"))
                if g:
                    channel[role]["guide"] = g  # cycli knippen langs dezelfde curve als in stap 03
                try:
                    ex = buildsrc.extra_sweeps(s_.get("extra"), cfg, f"{tag}_{role.lower()}", C.safe_path)
                except ValueError as e:
                    raise HTTPException(400, f"{sp['part']} {role}: {e}")
                if ex:
                    channel[role]["extra_sweeps"] = ex
                if s_.get("gain_db"):
                    channel.setdefault("gain_db", {})[role] = s_["gain_db"]
                pts = ref_pts(meta, role)
                if len(pts) < 2 and meta.get("xml_only") and meta is not reference_meta:
                    # versleutelde Eng/Int-zip: geen eigen samples, wel eigen xml. RPM-punten van het hoofdonderdeel
                    # (zelfde motor), beperkt tot MinRPM..MaxRPM uit de eigen xml
                    lim = {}
                    bx_ = bank_engine_xml(meta)
                    if bx_:
                        try:
                            lim = xml_info(bx_.read_bytes(), "engine_xml")
                        except HTTPException:
                            lim = {}
                    lo_, hi_ = float(lim.get("minrpm") or 0) * 0.9, float(lim.get("maxrpm") or 1e9) * 1.02
                    cand_ = [r for r in ref_pts(reference_meta, role) if lo_ <= float(r["rpm"]) <= hi_]
                    pts = cand_ if len(cand_) >= 2 else ref_pts(reference_meta, role)
                if len(pts) >= 2:
                    channel[role]["loops"] = sorted({int(r["rpm"]) for r in pts}, reverse=(role == "Dec"))
                    channel[role]["cycles"] = {str(int(r["rpm"])): int(r["cycles"]) for r in pts if r.get("cycles")}
            idle = sources.get("Idle")
            if idle and idle.get("path"):
                target = cfg / f"{tag}_idle.wav"
                shutil.copyfile(C.safe_path(idle["path"]), target)
                channel["Idle"] = {"file": target.name, "rpm": int(idle.get("rpm") or 850),
                                   "cycles": int(idle.get("cycles") or 32)}
                if idle.get("gain") not in (None, ""):
                    channel["Idle"]["gain"] = float(idle["gain"])
            channel["min_rpm"] = None
            if body.get("ingame") is False:  # standaard aan: in-game afwerking in fh6synth (ingame.py)
                channel["ingame"] = False
            if channel.get("Idle") and sp["part"] != "Exh":
                # Motor/inlaat: idle volgt de verhouding van het origineel (bv. -9 dB onder de laagste Acc-loops).
                # Origineel niet leesbaar: klassiek -6 dB; in-game afwerking gebruikt dan de RST-standaard per kanaal.
                rel = ref_idle_rel_db(meta)
                if rel is not None or body.get("ingame") is False:
                    channel["Idle"]["rel_db"] = max(-20.0, min(3.0, rel if rel is not None else -6.0))
                    build_notes.append(f"{sp['part']}: idle op {channel['Idle']['rel_db']:+.1f} dB t.o.v. de laagste Acc-loops"
                                       + (" (verhouding van het origineel)" if rel is not None else " (standaard; origineel niet leesbaar)"))
                else:
                    build_notes.append(f"{sp['part']}: idle volgens de RST-standaard voor {sp['part']} (origineel niet leesbaar)")
            hp = body.get("highpass_hz")
            if hp not in (None, "") and sp["part"] != "Exh":
                channel["eq"] = {"highpass": float(hp)}
            if sp["part"] != part:
                bx = bank_engine_xml(meta) if sp["own_bank"] else None
                if bx:
                    shutil.copyfile(bx, cfg / f"template_{tag}.xml")
                    channel["template_xml"] = f"template_{tag}.xml"
                    if meta.get("xml_only"):
                        build_notes.append(f"{sp['part']}: eigen EngineSynth-xml uit '{meta.get('name')}' (MinRPM/MaxRPM, "
                                           f"volumecurves); de {sp['part']}-zip is versleuteld, dus RPM-punten van {part}"
                                           + (" (automatisch gekozen)" if sp["auto"] else ""))
                    else:
                        build_notes.append(f"{sp['part']}: eigen bank '{meta.get('name')}' en eigen EngineSynth-xml gebruikt"
                                           + (" (automatisch gekozen)" if sp["auto"] else ""))
                else:
                    build_notes.append(f"WAARSCHUWING {sp['part']}: geen eigen {sp['part']}-bank met xml gevonden; "
                                       f"RPM-punten en EngineSynth-xml van {part} gebruikt. Importeer de {sp['part']}-zip en -xml "
                                       f"van deze auto in stap 02 (versleuteld mag: dan alleen XML) voor een correcte {sp['part']}-mod.")
                main_src = specs[0]["sources"]
                if all((sources.get(r_) or {}).get("path") == (main_src.get(r_) or {}).get("path") for r_ in ("Acc", "Dec")):
                    # zelfde knipsels als het hoofdonderdeel: anders klinken de kanalen vrijwel gelijk
                    channel["derive_from"] = part
                    build_notes.append(f"{sp['part']}: dezelfde knipsels als {part}; klankprofiel '{DERIVED_LABEL.get(sp['part'], sp['part'])}' "
                                       f"toegepast (benadering). Een eigen opname ({DERIVED_HINT.get(sp['part'], '')}) klinkt echter.")
            if meta.get("id") and meta.get("rows") and (sp["own_bank"] or sp["part"] == part):
                channel["ref_bank"] = meta["id"]  # voor 'vergelijk build met basis' per onderdeel
            channels_cfg[sp["part"]] = channel
        channel = channels_cfg[part]
        # Behoud MinRPM uit de gekozen EngineSynth XML-template; Idle-RPM is samplemetadata,
        # niet automatisch een reden om de bestaande XML-instelling te overschrijven.
        channel["min_rpm"] = None
        sv_ = spectacle_value(body.get("spectacle"))
        if sv_ is not None:
            channels_cfg[part]["spectacle"] = sv_
        config = {"name": name, "cylinders": cyl, "peak_db": float(body.get("peak_db", -3)),
                  "out": "out", "channels": channels_cfg, "main_part": part}
        if own:
            config["own_copy"] = True   # naam volgens Eigen kopie per auto: installeren meldt dat en registreert de namen
        engine_template = asset_root / "engine_xml.xml"
        car_template = asset_root / "car_xml.xml"
        if not engine_template.is_file() or not car_template.is_file():
            raise HTTPException(400, "Upload eerst zowel de EngineSynthParameters XML als de ModularCar XML-template.")
        own_xml = bank_engine_xml(reference_meta)
        if own_xml:  # xml die bij deze bank hoort (de autobrede xml kan door een import van een ander onderdeel vervangen zijn)
            engine_template = own_xml
        if engine_template.is_file():
            shutil.copyfile(engine_template, cfg / "template.xml")
            config["template_xml"] = "template.xml"
        if car_template.is_file():
            # De game zoekt <AUTO>-Engine.xml: behoud de oorspronkelijke bestandsnaam (niet 'car.xml').
            car_name = read_asset(vehicle, "car_xml").get("name") or ""
            if not car_name.lower().endswith("-engine.xml"):
                car_name = clean(vehicle, "auto") + "-Engine.xml"
            car_name = clean(car_name, "auto-Engine.xml")
            shutil.copyfile(car_template, cfg / car_name)
            config["car"] = await car_levels(body, vehicle, car_name, name, [sp["part"] for sp in specs],
                                             cfg / car_name, build_notes)
        config["vehicle"] = vehicle
        rb = body.get("rebuilt_from") if isinstance(body.get("rebuilt_from"), dict) else {}
        link = version_link(rb.get("job"), str(rb.get("how") or "autoaudio"),
                            {"autoaudio": rb["autoaudio"]} if re.fullmatch(r"[0-9a-f]{12}", str(rb.get("autoaudio") or ""))
                            else None) if rb else None
        if link:   # "Herbouwen met huidige versie" (automatische audiomod): versie van de oorspronkelijke build
            config["rebuilt_from"] = link
        (cfg / "config.json").write_text(json.dumps(config, indent=2))
        save_raw(jid, body.get("raw"))
        (cfg / "install.ps1").write_text("param(\n  [string]$SourceDir = (Join-Path $PSScriptRoot 'mediapc'),\n  [string]$GameDir = 'C:\\Games\\Forza Horizon 6',\n  [switch]$DryRun,\n  [string]$Restore\n)\n$ErrorActionPreference = 'Stop'\n$target = Join-Path $GameDir 'mediapc'\nfunction Say($m, $c = 'Gray') { Write-Host $m -ForegroundColor $c }\nif ($Restore) {\n  if (-not (Test-Path $Restore)) { throw \"Back-upmap niet gevonden: $Restore\" }\n  $added = Join-Path $Restore 'added.txt'\n  if (Test-Path $added) { foreach ($rel in Get-Content $added) { $p = Join-Path $target $rel; if (Test-Path $p) { Say \"Verwijder nieuw bestand: $rel\" 'Yellow'; if (-not $DryRun) { Remove-Item $p -Force } } } }\n  $bk = Join-Path $Restore 'mediapc'\n  if (Test-Path $bk) { Get-ChildItem $bk -Recurse -File | ForEach-Object { $rel = $_.FullName.Substring($bk.Length).TrimStart('\\'); $dst = Join-Path $target $rel; Say \"Terugzetten: $rel\" 'Cyan'; if (-not $DryRun) { New-Item -ItemType Directory -Force (Split-Path $dst) | Out-Null; Copy-Item $_.FullName $dst -Force } } }\n  Say ($(if ($DryRun) { 'DRY-RUN: niets gewijzigd.' } else { 'Terugzetten klaar.' })) 'Green'\n  return\n}\nif (-not (Test-Path $SourceDir)) { throw \"SourceDir niet gevonden: $SourceDir\" }\nif (-not (Test-Path (Join-Path $GameDir 'forzahorizon6.exe'))) { throw \"Geen forzahorizon6.exe in $GameDir\" }\nif (-not (Test-Path (Join-Path $GameDir 'wevtapi.dll'))) { Say 'LET OP: wevtapi.dll niet gevonden; custom motornamen worden mogelijk niet geladen.' 'Yellow' }\nif (Get-Process -Name 'forzahorizon6' -ErrorAction SilentlyContinue) { throw 'Sluit eerst de game.' }\n$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'\n$backup = Join-Path (Split-Path $GameDir) \"FH6_audio_backup_$stamp\"\n$files = Get-ChildItem $SourceDir -Recurse -File\nif (-not $files) { throw \"Geen bestanden in $SourceDir\" }\nSay \"Bron: $SourceDir\"; Say \"Doel: $target\"; Say \"Back-up: $backup\"\nif ($DryRun) { Say '*** DRY-RUN: er wordt niets gekopieerd ***' 'Yellow' }\n$added = @()\nforeach ($f in $files) {\n  $rel = $f.FullName.Substring((Resolve-Path $SourceDir).Path.Length).TrimStart('\\')\n  $dst = Join-Path $target $rel\n  if (Test-Path $dst) { Say \"Overschrijf (met back-up): $rel\" 'Cyan'; if (-not $DryRun) { $b = Join-Path (Join-Path $backup 'mediapc') $rel; New-Item -ItemType Directory -Force (Split-Path $b) | Out-Null; Copy-Item $dst $b -Force } }\n  else { Say \"Nieuw: $rel\" 'Green'; $added += $rel }\n  if (-not $DryRun) { New-Item -ItemType Directory -Force (Split-Path $dst) | Out-Null; Copy-Item $f.FullName $dst -Force }\n}\nif (-not $DryRun) { New-Item -ItemType Directory -Force $backup | Out-Null; $added | Set-Content (Join-Path $backup 'added.txt'); Say \"Installatie klaar. Back-up: $backup\" 'Green' }\nelse { Say \"DRY-RUN klaar: $($files.Count) bestanden, $($added.Count) nieuw.\" 'Yellow' }\n", encoding="utf-8")
        (C.JOBS / jid / "log.txt").write_text(f"Engine Audio Workbench build: {name} · onderdelen: {', '.join(sp['part'] for sp in specs)}\n"
                                              + "".join(f"  {n_}\n" for n_ in build_notes))
        C.newjob(jid, ID, "workbench-build", [name])
        import asyncio
        asyncio.create_task(C.run_cli(jid, C.TOOL / SCRIPT,
            ["build", "config.json", "--wav-preview"], cfg, append=True, post=post_workbench))
        return {"id": jid, "name": name, "part": part, "parts": [sp["part"] for sp in specs], "notes": build_notes, "cyl": cyl, "reference": reference_meta["name"],
                "reference_rpm_points": {role: channel[role].get("loops", []) for role in ("Acc", "Dec")},
                "template_xml": engine_template.is_file(), "car_xml": car_template.is_file()}

