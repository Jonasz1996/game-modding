"""Plugin: ReShade. Leest .fx-shaders van de server, bouwt preset-INI's, beheert bestanden."""
from __future__ import annotations

import configparser
import re
import shutil
from pathlib import Path

from fastapi import File, HTTPException, Request, UploadFile

ID = "reshade"
NAME = "ReShade Presets"
SCRIPT = ""
OPS = []

UNIFORM_RE = re.compile(
    r'uniform\s+(?P<type>bool|int|uint|float|float2|float3|float4)\s+(?P<name>\w+)\s*'
    r'(?:<(?P<ann>[^>]*)>\s*)?=\s*(?P<init>[^;]+);', re.S)
TECH_RE = re.compile(r'\btechnique\s+(?P<name>\w+)\s*(?:<[^>]*>)?\s*\{')
_cache = {}


def strip_comments(s: str) -> str:
    s = re.sub(r'/\*.*?\*/', '', s, flags=re.S)
    return re.sub(r'//[^\n]*', '', s)


def _parse_ann(ann: str) -> dict:
    out = {}
    if not ann:
        return out
    for part in ann.split(';'):
        if '=' not in part:
            continue
        k, _, v = part.partition('=')
        k, v = k.strip(), v.strip()
        if v.startswith('"') and v.endswith('"'):
            v = v[1:-1]
        out[k] = v
    return out


def _nums(s: str):
    return [float(x) for x in re.findall(r'-?\d+\.?\d*(?:[eE][-+]?\d+)?', s)]


def _parse_init(typ: str, init: str):
    init = init.strip()
    try:
        if typ == 'bool':
            return init.lower() in ('true', '1')
        if typ in ('int', 'uint'):
            return int(float(_nums(init)[0]))
        if typ == 'float':
            return float(_nums(init)[0])
        v = _nums(init)
        n = int(typ[-1])
        while len(v) < n:
            v.append(v[-1] if v else 0.0)
        return v[:n]
    except Exception:
        return None


def parse_fx(path: Path) -> dict:
    key = (str(path), path.stat().st_mtime, path.stat().st_size)
    if key in _cache:
        return _cache[key]
    src = strip_comments(path.read_text(errors="replace"))
    techs = [m.group('name') for m in TECH_RE.finditer(src)]
    uniforms = []
    for m in UNIFORM_RE.finditer(src):
        ann = _parse_ann(m.group('ann') or '')
        if ann.get('ui_hidden', '').lower() in ('true', '1'):
            continue
        typ = m.group('type')
        default = _parse_init(typ, m.group('init'))
        if default is None:
            continue
        items = []
        if 'ui_items' in ann:
            items = [i for i in ann['ui_items'].replace('\\0', '|').split('|') if i]
        uniforms.append({
            "name": m.group('name'), "type": typ, "default": default,
            "label": ann.get('ui_label') or m.group('name'),
            "category": ann.get('ui_category') or '',
            "min": float(ann['ui_min']) if 'ui_min' in ann else None,
            "max": float(ann['ui_max']) if 'ui_max' in ann else None,
            "step": float(ann['ui_step']) if 'ui_step' in ann else None,
            "items": items})
    res = {"file": path.name, "techniques": techs, "uniforms": uniforms}
    _cache[key] = res
    return res


def scan(root: Path):
    out = []
    if not root.is_dir():
        return out
    for pack in sorted(p for p in root.iterdir() if p.is_dir()):
        for fx in sorted(pack.rglob("*.fx")):
            try:
                e = parse_fx(fx)
            except Exception:
                continue
            if e["techniques"]:
                out.append({"pack": pack.name, "rel": str(fx.relative_to(pack)), **e})
    return out


def _fmt(typ, v):
    if typ == 'bool':
        return '1' if v else '0'
    if typ in ('int', 'uint'):
        return str(int(v))
    if isinstance(v, (list, tuple)):
        return ",".join(f"{float(x):.6f}" for x in v)
    return f"{float(v):.6f}"


def generate_ini(active: list, type_map: dict) -> str:
    techs = []
    for a in active:
        techs += a.get("techniques") or []
    lines = ["PreprocessorDefinitions=",
             "Techniques=" + ",".join(techs),
             "TechniqueSorting=" + ",".join(techs), ""]
    for a in active:
        lines.append(f"[{a['file']}]")
        for k, v in (a.get("params") or {}).items():
            typ = type_map.get((a['file'], k), 'float')
            lines.append(f"{k}={_fmt(typ, v)}")
        lines.append("")
    return "\n".join(lines)


def parse_ini(text: str) -> dict:
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str
    cp.read_string("[GLOBAL]\n" + text)
    out = {"global": dict(cp["GLOBAL"]), "sections": {}}
    for sec in cp.sections():
        out["sections"][sec] = dict(cp[sec])
    return out


def register(app, C):
    base = (C.DATA / "reshade").resolve()
    for sub in ("shaders", "presets", "screenshots"):
        (base / sub).mkdir(parents=True, exist_ok=True)

    def _resolve(rel: str, must_dir=False, kind=None):
        """kind: None = bestand (of map bij must_dir), 'any' = bestaand bestand of map, 'new' = mag nog niet bestaan."""
        q = (base / (rel or "")).resolve()
        try:
            q.relative_to(base)
        except ValueError:
            raise HTTPException(400, "pad buiten reshade-map")
        if kind == "new":
            return q
        if kind == "any":
            if q == base or not q.exists():
                raise HTTPException(404, "niet gevonden")
            return q
        if must_dir and not q.is_dir():
            raise HTTPException(400, "geen map")
        if not must_dir and not q.is_file():
            raise HTTPException(404, "bestand niet gevonden")
        return q

    @app.get("/api/reshade/packs")
    def packs():
        return [p.name for p in sorted(base.glob("*/")) if p.is_dir()]

    @app.get("/api/reshade/effects")
    def effects():
        return scan(base / "shaders")

    @app.post("/api/reshade/generate")
    def generate(body: dict):
        known = {(e["file"], u["name"]): u["type"]
                 for e in scan(base / "shaders") for u in e["uniforms"]}
        return {"ini": generate_ini(body.get("active", []), known)}

    @app.post("/api/reshade/parseini")
    def parse(body: dict):
        return parse_ini(body.get("text", ""))

    @app.get("/api/reshade/files")
    def files(path: str = ""):
        t = _resolve(path, must_dir=True) if path else base
        items = [{"name": p.name, "path": str(p.relative_to(base)), "is_dir": p.is_dir(),
                  "size": p.stat().st_size if p.is_file() else 0}
                 for p in sorted(t.iterdir())]
        return {"path": str(t.relative_to(base)), "items": items}

    @app.post("/api/reshade/mkdir")
    def mkdir(body: dict):
        _resolve(body.get("path", ""), kind="new").mkdir(parents=True, exist_ok=True)  # map bestaat nog niet
        return {"ok": True}

    @app.post("/api/reshade/upload")
    async def upload(path: str = "", file: UploadFile = File(...)):
        d = _resolve(path, must_dir=True) if path else base
        name = re.sub(r"[^A-Za-z0-9._-]", "_", file.filename or "upload.bin")
        with (d / name).open("wb") as f:
            while chunk := await file.read(1 << 20):
                f.write(chunk)
        return {"path": str((d / name).relative_to(base)), "name": name}

    @app.get("/api/reshade/download")
    def download(path: str, request: Request):
        f = _resolve(path)
        mime = "image/png" if f.suffix.lower() == ".png" else (
               "image/jpeg" if f.suffix.lower() in (".jpg", ".jpeg") else "application/octet-stream")
        return C.stream(f, request, mime)

    @app.delete("/api/reshade/file")
    def delete(path: str):
        t = _resolve(path, kind="any")  # bestanden én mappen
        if t.is_dir():
            shutil.rmtree(t)
        else:
            t.unlink()
        return {"deleted": path}

    @app.get("/api/reshade/ini")
    def read_ini(path: str):
        return {"path": path, "content": _resolve(path).read_text(errors="replace")}

    @app.post("/api/reshade/ini")
    def write_ini(body: dict):
        f = _resolve(body.get("path", ""), kind="new")
        if f.is_dir() or not f.name:
            raise HTTPException(400, "geef een bestandsnaam op")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body.get("content", ""), encoding="utf-8")
        return {"path": body["path"]}
