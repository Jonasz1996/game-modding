"""Test voor plugins/fh6_fsb5.py, plugins/fh6_fmodbank.py en plugins/fh6_fxsounds.py (Effectgeluiden).

    python tests/test_fh6_fxsounds.py

Gebruikt zelfgemaakte banks met dezelfde opbouw als die van de game (geen gamebestanden in de repo).
Met FH6_FMOD_DEVSET=<map met fmod/media/*.assets.bank en fmod/mediapc/*.assets.bank> test hij ook echte banks:
FSB5 lezen + schrijven = byte-identiek, Vorbis afspelen en omzetten naar PCM16."""
import json
import math
import os
import struct
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from plugins import fh6_fsb5 as F  # noqa: E402
from plugins import fh6_fmodbank as M  # noqa: E402


def tone(freq, seconds, rate=48000, amp=0.4):
    n = int(seconds * rate)
    return b"".join(struct.pack("<h", int(amp * 32767 * math.sin(2 * math.pi * freq * i / rate))) for i in range(n))


def chunk(cid, data):
    return cid + struct.pack("<I", len(data)) + data + (b"\0" if len(data) % 2 else b"")


def make_bank(pcms, odd_stbl=True):
    """Kleine .assets.bank zoals die van FH6: RIFF/FEV, LIST PROJ met SNDH, SND met FSB5 op een veelvoud van 32."""
    fsb = F.build(F.Fsb(1, F.PCM16, [F.pcm16_sample(p) for p in pcms], b"\0" * 8 + b"\x11" * 8, b"\x22" * 8))
    proj_items = [chunk(b"BNKI", b"\xab" * 16 + b"\0" * 12 + b"\x05\0\0\0")]
    proj_items += [chunk(b"LIST", n) for n in (b"IBSS", b"EVTS", b"WAVS")]
    sndh_at = None
    body = b"PROJ"
    for c in proj_items:
        body += c
    sndh_at = 12 + 8 + 8 + 8 + len(body)   # RIFF hdr + FMT chunk + LIST hdr + PROJ-inhoud tot hier
    body += chunk(b"SNDH", b"\0" * 12)
    body += chunk(b"STDT", b"")
    body += chunk(b"STBL", b"\x01" * (27 if odd_stbl else 28))
    body += chunk(b"HASH", b"\x01\x00")
    head = b"RIFF\0\0\0\0FEV " + chunk(b"FMT ", struct.pack("<II", 0x92, 0x92)) + chunk(b"LIST", body)
    snd_pos = len(head)
    pad = (-(snd_pos + 8)) % 32
    fsb_pos = snd_pos + 8 + pad
    raw = bytearray(head + b"SND " + struct.pack("<I", pad + len(fsb)) + b"\0" * pad + fsb)
    struct.pack_into("<III", raw, sndh_at + 8, 3, fsb_pos, len(fsb))
    struct.pack_into("<I", raw, 4, len(raw) - 8)
    return bytes(raw)


def test_formats():
    pcms = [tone(200, 0.2), tone(400, 0.31), tone(800, 0.05)]
    raw = make_bank(pcms)
    b = M.parse(raw)
    assert b.fsb.codec == F.PCM16 and len(b.fsb.samples) == 3
    assert [M.sample_pcm(b, i) for i in range(3)] == pcms
    assert M.replace_fsb(b, raw[b.fsb_pos:]) == raw, "zelfde FSB terugzetten = zelfde bank"
    assert F.build(b.fsb) == raw[b.fsb_pos:], "FSB5 lezen + schrijven = identiek"
    assert b.fsb_pos % 32 == 0
    new = M.build_pcm16(b, [tone(100, 0.5), pcms[1], tone(50, 1.0)])
    nb = M.parse(new)
    assert [round(s.seconds, 3) for s in nb.fsb.samples] == [0.5, 0.31, 1.0]
    assert new[:b.sndh_pos + 4][8:] == raw[:b.sndh_pos + 4][8:], "alles vóór de SNDH-waarden blijft gelijk"
    assert new[b.sndh_pos + 12:b.snd_pos + 4] == raw[b.sndh_pos + 12:b.snd_pos + 4], "STBL/HASH blijven gelijk"
    assert nb.guid == b.guid
    try:
        M.build_pcm16(b, [tone(100, 0.1)])
        raise AssertionError("verkeerd aantal geluiden moet weigeren")
    except M.BankError:
        pass
    for bad in (b"", b"RIFF" + b"\0" * 20, raw[:-10]):
        try:
            M.parse(bad)
            raise AssertionError("kapotte bank moet weigeren")
        except M.BankError:
            pass
    meta = make_bank(pcms)[:0] + b"RIFF" + struct.pack("<I", 4 + 16) + b"FEV " + chunk(b"FMT ", b"\x92\0\0\0\x92\0\0\0")
    try:
        M.parse(meta)
        raise AssertionError("metadata-bank zonder SND moet weigeren")
    except M.BankError as e:
        assert "SND" in str(e)
    # 44,1 kHz stereo + naamtabel + loop-chunk: header/opvulling zoals FMOD
    s = F.pcm16_sample(tone(300, 0.1, 44100) * 2, 44100, 2, loop=(0, 100))
    s.name = "sound_0"
    fsb = F.Fsb(1, F.PCM16, [s, F.pcm16_sample(tone(300, 0.1), 22222)])
    out = F.build(fsb)
    back = F.parse(out)
    assert back.samples[0].frequency == 44100 and back.samples[0].channels == 2 and back.samples[0].name == "sound_0"
    assert back.samples[1].frequency == 22222 and (F.HEADER.size + len(out) - F.HEADER.size) % 32 == 0
    assert F.build(back) == out
    # shape: inkorten, versterken, normaliseren
    p = tone(440, 1.0, amp=0.1)
    assert len(M.shape(p, start=0.25, length=0.5)) == 2 * 24000
    import numpy as np
    pk = np.max(np.abs(np.frombuffer(M.shape(p, normalize=True), dtype="<i2")))
    assert 31000 < pk <= 32767
    print("OK   formaten (FSB5, bank, PCM16, shape)")


def test_devset():
    d = os.environ.get("FH6_FMOD_DEVSET")
    if not d:
        print("--   echte banks overgeslagen (zet FH6_FMOD_DEVSET)")
        return
    files = sorted(Path(d).glob("fmod/*/*.assets.bank"))
    assert files, "geen banks gevonden"
    for f in files:
        raw = f.read_bytes()
        b = M.parse(raw)
        assert F.build(b.fsb) == raw[b.fsb_pos:b.fsb_pos + b.fsb_size], f"{f.name}: FSB5 niet identiek"
        if b.fsb.codec in (F.PCM16, F.VORBIS):
            pcms = [M.sample_pcm(b, i) for i in range(len(b.fsb.samples))]
            for s, p in zip(b.fsb.samples, pcms):
                assert abs(len(p) / 2 / 48000 - s.seconds) < 0.01, f.name
            nb = M.parse(M.build_pcm16(b, pcms))
            assert len(nb.fsb.samples) == len(b.fsb.samples) and nb.fsb.codec == F.PCM16
        print(f"OK   {f.parent.name}/{f.name}: {b.fsb.codec_name}, {len(b.fsb.samples)} geluid(en)")


def test_app():
    tmp = Path(tempfile.mkdtemp(prefix="modlab_fxs_"))
    game = tmp / "game"
    for dd in ("media/Audio/FMODBanks", "mediapc/Audio"):
        (game / dd).mkdir(parents=True)
    (game / "forzahorizon6.exe").write_bytes(b"MZ")
    fb = game / "media/Audio/FMODBanks"
    orig = make_bank([tone(300 + 50 * i, 0.2) for i in range(4)])
    (fb / "Backfire_V8.assets.bank").write_bytes(orig)
    (fb / "Backfire_V8.bank").write_bytes(b"RIFFmeta")
    horn = make_bank([tone(523, 1.0)])
    (fb / "Horn_Musical_Test.assets.bank").write_bytes(horn)
    (fb / "Horn_Musical_Test.bank").write_bytes(b"RIFFmeta2")
    (fb / "GLB_Horns.bank").write_bytes(b"x")   # geen effectbank: niet in de lijst
    os.environ.update(MODLAB_DATA=str(tmp / "data"), MODLAB_GAME_REF=str(game), MODLAB_TELEMETRY_PORT="0",
                      MODLAB_TOOL=str(ROOT / "vendor" / "fh6synth"))
    from fastapi.testclient import TestClient
    import app as modlab
    c = TestClient(modlab.app)

    ls = c.get("/api/fxsounds/list").json()
    names = {b["name"]: b for b in ls["banks"]}
    assert set(names) == {"Backfire_V8", "Horn_Musical_Test"}, names
    assert names["Backfire_V8"]["state"] == "original" and names["Horn_Musical_Test"]["cat"] == "horn_musical"
    info = c.get("/api/fxsounds/bank", params={"name": "Backfire_V8"}).json()
    assert info["count"] == 4 and info["codec"] == "PCM16" and info["playable"] and info["origin"] == "media"
    r = c.get("/api/fxsounds/play", params={"name": "Backfire_V8", "i": 1})
    assert r.status_code == 200 and r.content[:4] == b"RIFF" and r.headers["content-type"] == "audio/wav"
    assert c.get("/api/fxsounds/bank", params={"name": "../evil"}).status_code == 400
    assert c.get("/api/fxsounds/bank", params={"name": "GLB_Horns"}).status_code == 400

    up = c.post("/api/fxsounds/upload", files={"file": ("knal.wav", M.wav_bytes(tone(90, 0.4)))}).json()
    assert len(up["upload"]) == 16 and abs(up["seconds"] - 0.4) < 0.01, up
    assert c.post("/api/fxsounds/upload", files={"file": ("x.wav", b"geen audio")}).status_code == 400
    recipe = {"base": "media", "slots": [{"mode": "upload", "upload": up["upload"], "gain": -6},
                                         {"mode": "keep"},
                                         {"mode": "bank", "bank": "Horn_Musical_Test", "i": 0, "length": 0.3},
                                         {"mode": "keep"}]}
    pv = c.post("/api/fxsounds/preview", json={"name": "Backfire_V8", "i": 2, "slot": recipe["slots"][2]})
    assert pv.status_code == 200 and abs((len(pv.content) - 44) / 2 / 48000 - 0.3) < 0.002
    nothing = {"base": "media", "slots": [{"mode": "keep"}] * 4}
    assert c.post("/api/fxsounds/install", json={"name": "Backfire_V8", "recipe": nothing}).status_code == 400
    assert c.post("/api/fxsounds/install", json={"name": "Backfire_V8", "recipe": {"slots": recipe["slots"][:2]}}).status_code == 400
    dl = c.post("/api/fxsounds/build", json={"name": "Backfire_V8", "recipe": recipe})
    assert dl.status_code == 200 and M.parse(dl.content).fsb.codec == F.PCM16
    assert not (game / "mediapc/Audio/FMODBanks").exists(), "downloaden schrijft niets in de game"

    r = c.post("/api/fxsounds/install", json={"name": "Backfire_V8", "recipe": recipe})
    assert r.status_code == 200, r.text
    own = game / "mediapc/Audio/FMODBanks/Backfire_V8.assets.bank"
    nb = M.parse(own.read_bytes())
    assert [round(s.seconds, 2) for s in nb.fsb.samples] == [0.4, 0.2, 0.3, 0.2]
    assert M.sample_pcm(nb, 1) == M.sample_pcm(M.parse(orig), 1), "origineel geluid ongewijzigd overgenomen"
    assert (game / "mediapc/Audio/FMODBanks/Backfire_V8.bank").read_bytes() == b"RIFFmeta", ".bank mee gekopieerd"
    assert (fb / "Backfire_V8.assets.bank").read_bytes() == orig, "media blijft origineel"
    state = lambda: {b["name"]: b["state"] for b in c.get("/api/fxsounds/list").json()["banks"]}["Backfire_V8"]
    assert state() == "modlab"
    assert c.get("/api/fxsounds/bank", params={"name": "Backfire_V8"}).json()["origin"] == "mediapc"

    # eigen kopieën
    mc = c.get("/api/mycopies").json()
    it = [i for i in mc["items"] if i["kind"] == "fxsound"]
    assert len(it) == 1 and it[0]["id"] == "Backfire_V8", mc
    dry = c.post("/api/mycopies/revert", json={"kind": "fxsound", "id": "Backfire_V8"}).json()
    assert dry["dry_run"] and own.exists()

    # opnieuw installeren met basis = huidige (ModLab-versie) en dan terug: de basis van vóór ModLab komt terug
    recipe2 = {"base": "current", "slots": [{"mode": "keep"}, {"mode": "upload", "upload": up["upload"]},
                                             {"mode": "keep"}, {"mode": "keep"}]}
    r = c.post("/api/fxsounds/install", json={"name": "Backfire_V8", "recipe": recipe2})
    assert r.status_code == 200, r.text
    assert [round(s.seconds, 2) for s in M.parse(own.read_bytes()).fsb.samples] == [0.4, 0.4, 0.3, 0.2]
    r = c.post("/api/mycopies/revert", json={"kind": "fxsound", "id": "Backfire_V8", "dry_run": False})
    assert r.status_code == 200, r.text
    assert not own.exists() and not (game / "mediapc/Audio/FMODBanks/Backfire_V8.bank").exists()
    assert state() == "original"

    # andere mod (RST) in mediapc: back-up en terugzetten brengt die terug
    rst = make_bank([tone(1000, 0.1)] * 4)
    own.write_bytes(rst)
    assert state() == "mod"
    r = c.post("/api/fxsounds/install", json={"name": "Backfire_V8", "recipe": recipe})
    assert r.status_code == 200, r.text
    assert own.read_bytes() != rst
    r = c.post("/api/fxsounds/revert", json={"name": "Backfire_V8"})
    assert r.status_code == 200, r.text
    assert own.read_bytes() == rst, "RST-versie terug"
    assert c.post("/api/fxsounds/revert", json={"name": "Backfire_V8"}).status_code == 404
    print("OK   app (lijst, afspelen, upload, voorbeeld, installeren, eigen kopie, terugzetten)")


if __name__ == "__main__":
    test_formats()
    test_devset()
    test_app()
    print("alle effectgeluiden-tests geslaagd")
