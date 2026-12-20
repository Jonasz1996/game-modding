"""Controleronde 20-12: CSRF-bescherming, uploadlimiet en Range 'bytes=-N'.

    python tests/test_controleronde.py
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TMP = Path(tempfile.mkdtemp(prefix="modlab_ctrl_"))
os.environ["MODLAB_DATA"] = str(TMP / "data")
os.environ["MODLAB_TOOL"] = str(ROOT / "vendor" / "fh6synth")
os.environ["MODLAB_MAX_UPLOAD_MB"] = "1"
os.environ["MODLAB_ALLOWED_ORIGINS"] = "https://extra.example"
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
import app as modlab  # noqa: E402

client = TestClient(modlab.app)
fails = []


def check(cond, msg):
    print(("ok  " if cond else "FOUT ") + msg)
    if not cond:
        fails.append(msg)


def up(data=b"x" * 10, name="a.wav", **headers):
    return client.post("/api/uploads", files={"file": (name, data)}, headers=headers)


# ---- CSRF
check(up().status_code == 200, "upload zonder Origin/Sec-Fetch-Site (curl, scripts) mag")
check(up(**{"Sec-Fetch-Site": "same-origin"}).status_code == 200, "same-origin mag")
r = up(**{"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"})
check(r.status_code == 403 and "CSRF" in r.json()["detail"], "cross-site upload geweigerd (403)")
check("content-security-policy" in {k.lower() for k in r.headers}, "403 van de guard heeft ook de security-headers")
check(up(**{"Sec-Fetch-Site": "same-site"}).status_code == 403, "same-site (ander subdomein) geweigerd")
check(up(Origin="https://evil.example").status_code == 403, "Origin van een andere host geweigerd (oude browser)")
check(up(Origin="null").status_code == 403, "Origin null geweigerd")
check(up(Origin="http://testserver").status_code == 200, "Origin = Host mag")
check(up(Origin="https://modlab.example", **{"X-Forwarded-Host": "modlab.example"}).status_code == 200,
      "Origin = X-Forwarded-Host (achter de proxy) mag")
check(up(Origin="https://extra.example", **{"Sec-Fetch-Site": "cross-site"}).status_code == 200,
      "MODLAB_ALLOWED_ORIGINS mag")
r = client.post("/api/jobs", json={"plugin": "x"}, headers={"Sec-Fetch-Site": "cross-site"})
check(r.status_code == 403, "cross-site JSON-POST geweigerd")
check(client.get("/api/health", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 200,
      "GET blijft altijd werken (links, afbeeldingen)")

# ---- uploadlimiet en bestandsnaam
r = up(b"y" * ((1 << 20) + 5))
check(r.status_code == 413, "upload boven MODLAB_MAX_UPLOAD_MB geweigerd (413)")
check(not any(f.is_file() and f.stat().st_size > (1 << 20) for f in (TMP / "data" / "uploads").rglob("*")),
      "te grote upload niet op schijf achtergebleven")
r = up(name="..")
check(r.status_code == 200 and r.json()["name"] not in (".", "..") and Path(r.json()["path"]).is_file(),
      "bestandsnaam '..' wordt een gewone naam")

# ---- Range
r = up(bytes(range(256)) * 4, name="r.bin")
p = Path(r.json()["path"])


class Req:
    def __init__(self, rng):
        self.headers = {"range": rng}


def body(resp):
    out = b""

    async def run():
        nonlocal out
        async for c in resp.body_iterator:
            out += c
    import asyncio
    asyncio.run(run())
    return out


resp = modlab.C.stream(p, Req("bytes=-10"))
check(resp.status_code == 206 and resp.headers["content-range"] == "bytes 1014-1023/1024", "bytes=-10 = laatste 10 bytes")
check(body(resp) == p.read_bytes()[-10:], "inhoud van de laatste 10 bytes klopt")
resp = modlab.C.stream(p, Req("bytes=100-199"))
check(resp.headers["content-range"] == "bytes 100-199/1024" and body(resp) == p.read_bytes()[100:200], "bytes=100-199")
resp = modlab.C.stream(p, Req("bytes=1000-"))
check(resp.headers["content-range"] == "bytes 1000-1023/1024", "bytes=1000- tot het einde")
try:
    modlab.C.stream(p, Req("bytes=5000-"))
    check(False, "start voorbij het einde: 416")
except Exception as e:
    check(getattr(e, "status_code", 0) == 416, "start voorbij het einde: 416")

if fails:
    print(f"\n{len(fails)} fout(en)")
    sys.exit(1)
print("\nalle controleronde-tests geslaagd")
