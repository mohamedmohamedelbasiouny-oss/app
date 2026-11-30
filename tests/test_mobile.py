"""اختبار وضع الموبايل: رفع أغنية من "الآيفون" → تحليل → نتيجة → صوت بـ Range → تصدير."""
import json
import subprocess
import time
import urllib.error
import urllib.request

import numpy as np
import pytest
import soundfile as sf

from maqam_app import paths
from maqam_app.maqam_db import MAQAM_BY_KEY
from maqam_app.mobile.server import MobileServer
from maqam_app.pipeline import Settings
from synth import SR, maqam_melody, percussion


@pytest.fixture(scope="module")
def server():
    srv = MobileServer(settings_provider=lambda: Settings(use_demucs=False,
                                                          pitch_engine="auto"))
    srv.start(port=18765, host="127.0.0.1")
    yield srv
    srv.stop()


def _req(srv, path, data=None, headers=None, token=True, method=None):
    h = dict(headers or {})
    if token:
        h["X-Token"] = srv.token
    r = urllib.request.Request(f"http://127.0.0.1:{srv.port}{path}", data=data, headers=h,
                               method=method)
    return urllib.request.urlopen(r, timeout=120)


def _req_status(srv, path):
    try:
        return _req(srv, path, headers={"Range": "bytes=0-1"}).status
    except urllib.error.HTTPError as e:
        return e.code


_req_status_full = _req_status


def test_requires_token(server):
    with pytest.raises(urllib.error.HTTPError) as e:
        _req(server, "/api/state", token=False)
    assert e.value.code == 403
    with pytest.raises(urllib.error.HTTPError) as e:
        _req(server, "/", token=False)
    assert e.value.code == 403
    page = _req(server, f"/?t={server.token}", token=False)
    assert b"<html" in page.read() and "mt=" in page.headers.get("Set-Cookie", "")


def test_upload_analyze_and_result(server, tmp_path):
    mel = maqam_melody(MAQAM_BY_KEY["hijaz"].scale, 4, n_phrases=7)
    y = mel + percussion("malfuf", 110, len(mel) / SR)[: len(mel)]
    wav = tmp_path / "song.wav"
    sf.write(wav, y, SR)
    m4a = tmp_path / "أغنية تجربة.m4a"      # اسم عربي زي ما بيحصل من الآيفون
    subprocess.run([paths.ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(wav), str(m4a)],
                   check=True)
    body = m4a.read_bytes()
    r = _req(server, "/api/analyze/upload", data=body, method="POST",
             headers={"X-Filename": urllib.request.quote(m4a.name),
                      "Content-Type": "application/octet-stream"})
    assert json.loads(r.read())["ok"]

    for _ in range(240):
        st = json.loads(_req(server, "/api/state").read())
        if st["job"]["state"] in ("done", "error"):
            break
        time.sleep(0.5)
    assert st["job"]["state"] == "done", st
    assert st["has_result"] and st["title"] == "أغنية تجربة"

    res = json.loads(_req(server, "/api/result").read())
    assert res["maqam"]["name"] == "حجاز"
    assert "دوكاه" in res["maqam"]["tonic"]
    assert res["rhythm"]["name"] == "ملفوف"
    assert res["organ"]["offsets"][4] == 0          # الحجاز على ري مافيهوش سيكا
    assert len(res["notes"]) > 30 and len(res["melody"]["t"]) > 100
    assert set(res["bgs"]) >= {"mix", "vocals", "drums"}
    assert set(res["leads"]) == {"piano", "strings", "accordion"}


def test_raw_stems_for_player(server):
    """المشغّل بيحمّل كل مسار WAV لوحده (مرة واحدة) — اللحن بالأصوات التلاتة + المسارات."""
    for name in ("mix", "vocals", "instruments", "lead_piano", "lead_strings", "lead_accordion"):
        r = _req(server, f"/api/audio/raw/{name}.wav", headers={"Range": "bytes=0-11"})
        assert r.status == 206 and r.headers["Content-Type"] == "audio/wav"
        assert r.read()[:4] == b"RIFF"
    assert _req_status(server, "/api/audio/raw/../../etc.wav") in (403, 404)
    # الأغاني الطويلة جدًا: نسخة mono 32 كيلو
    import io
    import soundfile as sf
    info = sf.info(io.BytesIO(_req(server, "/api/audio/raw/mix.wav?lite=1").read()))
    assert info.channels == 1 and info.samplerate == 32000
    assert _req_status(server, "/api/audio/raw/notastem.wav") == 404


def test_tempo_versions_same_pitch(server):
    """السرعة الأبطأ: نسخة سريعة على طول، والنسخة الأنضف بتجهز في الخلفية."""
    import time

    import numpy as np
    import soundfile as sf
    import io
    r = _req(server, "/api/audio/raw/lead_piano.wav?r=0.75")
    assert r.headers["X-Quality"] in ("fast", "hq")
    slow = r.read()
    full = _req(server, "/api/audio/raw/lead_piano.wav").read()
    a, sr = sf.read(io.BytesIO(full))
    b, _ = sf.read(io.BytesIO(slow))
    assert abs(len(b) / len(a) - 1 / 0.75) < 0.02
    # الطبقة ما اتغيرتش: أقوى تردد في الطيف تقريبًا هو هو
    mono = lambda x: x.mean(axis=-1) if x.ndim > 1 else x  # noqa: E731
    a, b = mono(a), mono(b)
    # نفس الجزء من الأغنية (3 ثواني أصلية = 4 ثواني بعد التبطيء) → أقوى تردد بالهرتز هو هو
    pa, pb = a[: sr * 3], b[: sr * 4]
    ha = np.argmax(np.abs(np.fft.rfft(pa))) * sr / len(pa)
    hb = np.argmax(np.abs(np.fft.rfft(pb))) * sr / len(pb)
    assert abs(1200 * np.log2(hb / ha)) < 30
    for _ in range(60):
        rr = _req_status_full(server, "/api/audio/raw/lead_piano.wav?r=0.75&hq=1")
        if rr == 200 or rr == 206:
            break
        time.sleep(1)
    assert rr in (200, 206)


def test_save_all_stems(server, tmp_path):
    for kind, ext in (("stems_wav", ".wav"), ("stems_mp3", ".mp3")):
        dest = tmp_path / kind
        r = _req(server, "/api/export/save", data=json.dumps({"kind": kind, "path": str(dest)}).encode(),
                 method="POST", headers={"Content-Type": "application/json"})
        assert json.loads(r.read())["ok"]
        names = {p.name for p in dest.iterdir()}
        assert "صوت المطرب" + ext in names and "الموسيقى من غير المطرب" + ext in names


def test_audio_range_requests(server):
    full = _req(server, "/api/audio/raw/mix.wav")
    assert full.status == 200 and full.headers["Accept-Ranges"] == "bytes"
    data = full.read()
    part = _req(server, "/api/audio/raw/mix.wav", headers={"Range": "bytes=0-1"})
    assert part.status == 206 and part.read() == data[:2]
    assert part.headers["Content-Range"] == f"bytes 0-1/{len(data)}"
    tail = _req(server, "/api/audio/raw/mix.wav", headers={"Range": "bytes=100-"})
    assert tail.read() == data[100:]


def test_exports(server):
    mid = _req(server, "/api/export/melody.mid?bend=1").read()
    assert mid[:4] == b"MThd"
    rep = _req(server, "/api/report.html").read().decode("utf-8")
    assert rep.startswith("<!doctype html>") and "<svg" in rep
    csv = _req(server, "/api/export/notes.csv").read().decode("utf-8-sig")
    assert csv.startswith("start,end")
    page = _req(server, "/static/app.js", token=False).read()
    assert b"requestAnimationFrame" in page
    man = json.loads(_req(server, "/manifest.webmanifest", token=False).read())
    assert server.token in man["start_url"]


def test_bad_url_rejected(server):
    with pytest.raises(urllib.error.HTTPError) as e:
        _req(server, "/api/analyze/url", data=json.dumps({"url": "مش لينك"}).encode(),
             method="POST", headers={"Content-Type": "application/json"})
    assert e.value.code == 400


def test_manual_maqam_override(server):
    before = json.loads(_req(server, "/api/result").read())
    r = _req(server, "/api/override", data=json.dumps({"maqam": "bayati", "tonic": 4}).encode(),
             method="POST", headers={"Content-Type": "application/json"})
    assert json.loads(r.read())["ok"]
    after = json.loads(_req(server, "/api/result").read())
    assert after["override"] and after["maqam"]["key"] == "bayati"
    assert "دوكاه" in after["maqam"]["tonic"]
    assert after["organ"]["offsets"][4] == -50          # البياتي على ري: مي −50
    assert len(after["sections"]) == 1 and after["score"]["pages"] >= 1
    r = _req(server, "/api/override", data=json.dumps({"reset": True}).encode(), method="POST",
             headers={"Content-Type": "application/json"})
    back = json.loads(_req(server, "/api/result").read())
    assert not back["override"] and back["maqam"]["key"] == before["maqam"]["key"]
