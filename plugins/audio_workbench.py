"""Engine Audio Workbench: ZIP-bankbeheer, vergelijking, templates en build/export."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import uuid
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
from fastapi import File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

ID = "fh6_audio"
NAME = "Engine Audio Workbench"
SCRIPT = "fh6synth.py"
SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def register(app, C):
    from plugins import fh6_audio as audio
    core, an, msadpcm, carindex, zipmanifest, _ = audio._import_tool(C)
    ROOT = C.DATA / "audio-workbench"
    BANKS, ASSETS = ROOT / "banks", ROOT / "assets"
    BANKS.mkdir(parents=True, exist_ok=True)
    ASSETS.mkdir(parents=True, exist_ok=True)

    def clean(value, fallback="bank"):
        value = SAFE.sub("_", Path(str(value or fallback)).name).strip("._-")
        return value[:100] or fallback

    def bank_dir(bid):
        if not re.fullmatch(r"[0-9a-f]{12}", bid or ""):
            raise HTTPException(400, "Ongeldig bank-ID.")
        d = BANKS / bid
        if not (d / "meta.json").is_file():
            raise HTTPException(404, "Bank niet gevonden.")
        return d

    def parse_bank(zpath, bid, display_name):
        d = BANKS / bid
        original = d / "source.zip"
        shutil.copyfile(zpath, original)
        try:
            data = core.read_engine_zip(original)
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
                        pcm = msadpcm.decode(raw).astype(np.float64)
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
            "cyl": 5 if re.search(r"(?:I5|5.?cyl|sport.?quattro)", display_name, re.I) else 8
        }
        (d / "meta.json").write_text(json.dumps(meta_out, indent=2))
        return meta_out

    @app.post("/api/workbench/banks")
    async def wb_import(file: UploadFile = File(...), name: str = Form("")):
        filename = clean(file.filename, "engine.zip")
        if not filename.lower().endswith(".zip"):
            raise HTTPException(400, "Upload een EngineSynth .zip-bestand.")
        bid = uuid.uuid4().hex[:12]
        d = BANKS / bid
        d.mkdir(parents=True)
        tmp = d / filename
        try:
            with tmp.open("wb") as out:
                total = 0
                while chunk := await file.read(1024 * 1024):
                    total += len(chunk)
                    if total > 500 * 1024 * 1024:
                        raise HTTPException(413, "ZIP groter dan 500 MB.")
                    out.write(chunk)
            display = (name or Path(filename).stem).strip()[:120]
            result = parse_bank(tmp, bid, display)
            tmp.unlink(missing_ok=True)
            return {"id": bid, "name": display, "samples": len(result["rows"]),
                    "manifests": result["manifests"], "errors": result["errors"]}
        except Exception:
            shutil.rmtree(d, ignore_errors=True)
            raise
        finally:
            await file.close()

    @app.post("/api/workbench/banks/from-library")
    def wb_import_library(body: dict):
        kind = str(body.get("kind") or "")
        group = str(body.get("group") or "").strip()
        filename = Path(str(body.get("name") or "")).name
        if kind not in ("original", "modded"):
            raise HTTPException(400, "Kies origineel of gemod.")
        if not group or Path(group).name != group or group in (".", ".."):
            raise HTTPException(400, "Ongeldige bibliotheekgroep.")
        if not filename.lower().endswith(".zip"):
            raise HTTPException(400, "Selecteer een EngineSynth ZIP uit de bibliotheek.")
        library_root = (C.DATA / "audio-library" / kind).resolve()
        folder = (library_root / group).resolve()
        source = (folder / filename).resolve()
        if folder.parent != library_root or source.parent != folder or not source.is_file():
            raise HTTPException(404, "ZIP niet gevonden in de audiobibliotheek.")
        bid = uuid.uuid4().hex[:12]
        (BANKS / bid).mkdir(parents=True)
        display = f"{group} · {filename}"
        try:
            result = parse_bank(source, bid, display)
            return {"id": bid, "name": display, "samples": len(result["rows"]),
                    "manifests": result["manifests"], "errors": result["errors"]}
        except Exception:
            shutil.rmtree(BANKS / bid, ignore_errors=True)
            raise

    @app.get("/api/workbench/banks")
    def wb_banks():
        out = []
        for f in BANKS.glob("*/meta.json"):
            try:
                m = json.loads(f.read_text())
                loops = [r for r in m["rows"] if r.get("kind") == "loop" and r.get("rpm")
                         and not r["name"].lower().startswith("idle")]
                idle = [r for r in m["rows"] if r["name"].lower().startswith("idle") and r.get("rpm")]
                out.append({"id": m["id"], "name": m["name"], "cyl": m["cyl"],
                            "samples": len(m["rows"]), "acc": len([r for r in loops if r["group"].lower() == "acc"]),
                            "dec": len([r for r in loops if r["group"].lower() == "dec"]),
                            "idle_rpm": idle[0]["rpm"] if idle else None,
                            "rpm_min": min([r["rpm"] for r in loops], default=None),
                            "rpm_max": max([r["rpm"] for r in loops], default=None),
                            "errors": len(m.get("errors", []))})
            except Exception:
                continue
        return sorted(out, key=lambda x: x["name"].lower())

    @app.get("/api/workbench/banks/{bid}")
    def wb_bank(bid: str):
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
    async def wb_asset(role: str = Form(...), file: UploadFile = File(...)):
        if role not in ("engine_xml", "car_xml"):
            raise HTTPException(400, "Rol moet engine_xml of car_xml zijn.")
        suffix = Path(file.filename or "").suffix.lower()
        if suffix != ".xml":
            raise HTTPException(400, "Alleen XML-bestanden zijn toegestaan.")
        target = ASSETS / f"{role}.xml"
        data = await file.read(5_000_001)
        await file.close()
        if len(data) > 5_000_000:
            raise HTTPException(413, "XML te groot.")
        try:
            root = ET.fromstring(data)
            expected = "EngineSynthParameters" if role == "engine_xml" else "ModularCar"
            if root.tag != expected:
                raise HTTPException(400, f"Verkeerd XML-type: verwacht <{expected}>, gevonden <{root.tag}>.")
        except ET.ParseError as e:
            raise HTTPException(400, f"Ongeldige XML: {e}")
        target.write_bytes(data)
        return {"role": role, "name": file.filename, "saved": True}

    @app.get("/api/workbench/assets")
    def wb_assets():
        return {role: {"available": (ASSETS / f"{role}.xml").is_file(),
                       "name": f"{role}.xml" if (ASSETS / f"{role}.xml").is_file() else None}
                for role in ("engine_xml", "car_xml")}

    @app.post("/api/workbench/validate")
    def wb_validate(body: dict):
        bid = body.get("bank_id")
        m = json.loads((bank_dir(bid) / "meta.json").read_text()) if bid else None
        car_path = ASSETS / "car_xml.xml"
        channel = (body.get("channel") or "").strip()
        issues, warnings = [], []
        if not m:
            issues.append("Geen referentiebank geselecteerd.")
        if not (ASSETS / "engine_xml.xml").is_file():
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
            engine_path = ASSETS / "engine_xml.xml"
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

    @app.post("/api/workbench/build")
    async def wb_build(body: dict):
        name = (body.get("name") or "").strip()
        if not re.fullmatch(r"[A-Z]_[A-Z0-9]+_[A-Za-z0-9_]+", name):
            raise HTTPException(400, "Motornaam formaat: G_I5_Audi_SportQuattro_86R.")
        cyl = int(body.get("cyl") or 5)
        if not 1 <= cyl <= 16:
            raise HTTPException(400, "Cilinders moet tussen 1 en 16 liggen.")
        reference_id = body.get("reference_id")
        if not reference_id:
            raise HTTPException(400, "Kies een referentiebank; de RPM-punten en loopcycli daarvan worden hergebruikt.")
        reference_meta = json.loads((bank_dir(reference_id) / "meta.json").read_text())
        if reference_meta.get("manifest_missing"):
            raise HTTPException(400, "Referentiebank heeft ontbrekende manifest-bestanden; herstel de bank voordat je bouwt.")
        for role in ("Acc", "Dec"):
            points = [r for r in reference_meta["rows"]
                      if r.get("group", "").lower() == role.lower()
                      and r.get("kind") == "loop" and r.get("rpm")
                      and not r["name"].lower().startswith("idle")]
            if len(points) < 2:
                raise HTTPException(400, f"Referentiebank heeft onvoldoende {role}-RPM-punten.")
        sources = body.get("sources") or {}
        for role in ("Acc", "Dec"):
            s = sources.get(role) or {}
            if not s.get("path"):
                raise HTTPException(400, f"Bronopname voor {role} ontbreekt.")
            s["path"] = C.safe_path(s["path"])
            s["rpm_start"] = float(s.get("rpm_start") or (1500 if role == "Acc" else 7000))
            s["rpm_end"] = float(s.get("rpm_end") or (7000 if role == "Acc" else 1300))
            s["num_loops"] = int(s.get("num_loops") or 16)
            if s["rpm_start"] <= 0 or s["rpm_end"] <= 0 or s["num_loops"] < 2:
                raise HTTPException(400, f"Ongeldige {role}-parameters.")
        jid = uuid.uuid4().hex[:12]
        cfg = C.JOBS / jid / "cfg"
        cfg.mkdir(parents=True)
        (C.JOBS / jid / "out").mkdir(exist_ok=True)
        channel = {}
        for role in ("Acc", "Dec"):
            s = sources[role]
            target = cfg / f"{role.lower()}_sweep.wav"
            shutil.copyfile(s["path"], target)
            channel[role] = {"sweep": target.name, "rpm_start": s["rpm_start"],
                             "rpm_end": s["rpm_end"], "num_loops": s["num_loops"]}
            ref_points = [r for r in reference_meta["rows"]
                          if r.get("group", "").lower() == role.lower()
                          and r.get("kind") == "loop" and r.get("rpm")
                          and not r["name"].lower().startswith("idle")]
            if len(ref_points) >= 2:
                channel[role]["loops"] = sorted({int(r["rpm"]) for r in ref_points},
                                                reverse=(role == "Dec"))
                channel[role]["cycles"] = {str(int(r["rpm"])): int(r["cycles"])
                                           for r in ref_points if r.get("cycles")}
        idle = sources.get("Idle")
        if idle and idle.get("path"):
            target = cfg / "idle.wav"
            shutil.copyfile(C.safe_path(idle["path"]), target)
            channel["Idle"] = {"file": target.name, "rpm": int(idle.get("rpm") or 850),
                               "cycles": int(idle.get("cycles") or 32)}
        # Behoud MinRPM uit de gekozen EngineSynth XML-template; Idle-RPM is samplemetadata,
        # niet automatisch een reden om de bestaande XML-instelling te overschrijven.
        channel["min_rpm"] = None
        config = {"name": name, "cylinders": cyl, "peak_db": float(body.get("peak_db", -3)),
                  "out": "out", "channels": {"Exh": channel}}
        engine_template = ASSETS / "engine_xml.xml"
        car_template = ASSETS / "car_xml.xml"
        if not engine_template.is_file() or not car_template.is_file():
            raise HTTPException(400, "Upload eerst zowel de EngineSynthParameters XML als de ModularCar XML-template.")
        if engine_template.is_file():
            shutil.copyfile(engine_template, cfg / "template.xml")
            config["template_xml"] = "template.xml"
        if car_template.is_file():
            shutil.copyfile(car_template, cfg / "car.xml")
            config["car"] = {"engine_xml": "car.xml",
                             "levels": body.get("levels") or ["Stock", "Street", "Sport", "Race"]}
        (cfg / "config.json").write_text(json.dumps(config, indent=2))
        (C.JOBS / jid / "log.txt").write_text(f"Engine Audio Workbench build: {name}\n")
        C.newjob(jid, ID, "workbench-build", [name])
        import asyncio
        asyncio.create_task(C.run_cli(jid, C.TOOL / SCRIPT,
            ["build", "config.json", "--wav-preview"], cfg, append=True, post=post_workbench))
        return {"id": jid, "name": name, "cyl": cyl, "reference": reference_meta["name"],
                "reference_rpm_points": {role: channel[role].get("loops", []) for role in ("Acc", "Dec")},
                "template_xml": engine_template.is_file(), "car_xml": car_template.is_file()}

