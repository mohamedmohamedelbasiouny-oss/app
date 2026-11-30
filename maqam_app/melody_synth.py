"""أصوات بتعزف اللحن (نفس النوتة المكتوبة) — بيانو، وتريات، أكورديون — والربع تون بيتعزف بالظبط.

- اللحن (صوت المطرب والمردّات): بيانو أو وتريات أو أكورديون.
- الموسيقى: النوتات بتتطلع من مسار الموسيقى (Basic Pitch) وبتتعزف وتريات،
  وكل نوتة بتتظبط على درجات المقام (يعني مي بتبقى مي نص بيمول في الراست مثلًا).
كل صوت بيتعمل بجدول موجة (wavetable) + فيبراتو + غلاف صوت — سريع ومن غير أي ملفات أصوات.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .notes import cents_to_hz, qt_index_to_cents

SR = 44100
TABLE_N = 4096
LEADS = ("piano", "strings", "accordion")


def _table(amps: list[float]) -> np.ndarray:
    ph = np.arange(TABLE_N) / TABLE_N
    w = np.zeros(TABLE_N)
    for k, a in enumerate(amps, start=1):
        w += a * np.sin(2 * np.pi * k * ph)
    return (w / (np.max(np.abs(w)) or 1.0)).astype(np.float32)


# وتريات: سنّ المنشار (هارمونيكس 1/k) بتخفت شوية في العالي — صوت كمان دافي
_STRINGS = _table([1.0 / k ** 1.15 for k in range(1, 15)])
# أكورديون: ريشة — هارمونيكس كتير والفردي أقوى شوية
_ACCORD = _table([(1.0 if k % 2 else 0.62) / k ** 0.75 for k in range(1, 15)])


def _osc(table: np.ndarray, hz: np.ndarray) -> np.ndarray:
    """تردد متغير (فيبراتو) → موجة من الجدول بتداخل خطي."""
    ph = np.cumsum(hz / SR) % 1.0
    x = ph * TABLE_N
    i = x.astype(np.int64)
    f = (x - i).astype(np.float32)
    return table[i % TABLE_N] * (1 - f) + table[(i + 1) % TABLE_N] * f


def _env(n: int, dur: float, attack: float, release: float) -> np.ndarray:
    t = np.arange(n) / SR
    a = np.minimum(1.0, t / max(attack, 1e-3))
    r = np.where(t > dur, np.exp(-(t - dur) / max(release, 1e-3)), 1.0)
    return (a * r).astype(np.float32)


def _piano_note(hz: float, dur: float, vel: float = 0.8) -> np.ndarray:
    tail = 0.35
    n = int((dur + tail) * SR)
    t = np.arange(n) / SR
    y = np.zeros(n)
    B = 0.0004   # inharmonicity خفيفة زي البيانو
    for k in range(1, 9):
        f = hz * k * np.sqrt(1 + B * k * k)
        if f > SR / 2 - 500:
            break
        decay = 1.6 + 0.9 * k
        y += (0.55 ** (k - 1)) * np.sin(2 * np.pi * f * t) * np.exp(-t * decay)
    attack = np.minimum(1.0, t / 0.004)
    release = np.where(t > dur, np.exp(-(t - dur) / 0.08), 1.0)
    hammer = np.exp(-t * 60) * 0.15 * np.sin(2 * np.pi * hz * 7.1 * t)
    return (vel * (y + hammer) * attack * release).astype(np.float32)


def _strings_note(hz: float, dur: float, vel: float = 0.8, rng=None) -> np.ndarray:
    """3 كمنجات متزحزحين سنتات قليلة (صوت مجموعة) + فيبراتو بيبدأ بعد شوية."""
    rel = 0.28
    n = int((dur + rel) * SR)
    t = np.arange(n) / SR
    rng = rng or np.random.default_rng(0)
    out = np.zeros(n, np.float32)
    vib_amt = np.clip((t - 0.18) / 0.35, 0, 1) * 0.0065          # ~11 سنت
    for det in (-6.0, 0.0, 6.0):
        rate = 5.3 + rng.uniform(-0.4, 0.4)
        vib = 1 + vib_amt * np.sin(2 * np.pi * rate * t + rng.uniform(0, 6.28))
        out += _osc(_STRINGS, hz * 2 ** (det / 1200) * vib)
    attack = 0.09 if dur > 0.25 else 0.03
    return (vel * out / 3 * _env(n, dur, attack, rel)).astype(np.float32)


def _accordion_note(hz: float, dur: float, vel: float = 0.8, rng=None) -> np.ndarray:
    """ريشتين متزحزحين شوية (رعشة الأكورديون) + نَفَس المنفاخ."""
    rel = 0.07
    n = int((dur + rel) * SR)
    t = np.arange(n) / SR
    rng = rng or np.random.default_rng(0)
    a = _osc(_ACCORD, np.full(n, hz))
    b = _osc(_ACCORD, np.full(n, hz * 2 ** (7.0 / 1200)))
    bellows = 1 + 0.04 * np.sin(2 * np.pi * 0.7 * t + rng.uniform(0, 6.28))
    return (vel * 0.5 * (a + b) * bellows * _env(n, dur, 0.025, rel)).astype(np.float32)


_VOICES = {"piano": _piano_note, "strings": _strings_note, "accordion": _accordion_note}


def _render(events, duration: float, voice: str, legato: float = 0.0) -> np.ndarray:
    """events: [(start, end, hz, vel)] → mono float32 بطول الأغنية."""
    out = np.zeros(int((duration + 1.5) * SR), np.float32)
    fn = _VOICES[voice]
    rng = np.random.default_rng(7)
    for s, e, hz, vel in events:
        dur = max(0.08, e - s + legato)
        seg = fn(hz, dur, vel) if voice == "piano" else fn(hz, dur, vel, rng)
        a = int(max(0.0, s) * SR)
        b = min(len(out), a + len(seg))
        if b > a:
            out[a:b] += seg[: b - a]
    return out[: int(duration * SR)]


def _normalize(y: np.ndarray, peak: float = 0.6) -> np.ndarray:
    m = float(np.max(np.abs(y))) if y.size else 0.0
    return (y / m * peak).astype(np.float32) if m > 0 else y


def melody_events(score_notes, ref_hz: float = 440.0):
    return [(n.start, n.end, float(cents_to_hz(qt_index_to_cents(n.index), ref_hz)), 0.85)
            for n in score_notes if n.index is not None]


def render_melody(score_notes, duration: float, ref_hz: float = 440.0,
                  voice: str = "piano") -> np.ndarray:
    """mono float32 بطول الأغنية — الضبط على نفس ضبط التسجيل عشان يركب على الأغنية."""
    legato = {"piano": 0.0, "strings": 0.05, "accordion": 0.02}[voice]
    return _normalize(_render(melody_events(score_notes, ref_hz), duration, voice, legato))


# ---------------------------------------------------------------- الموسيقى → وتريات

def _scale_at(res, t: float):
    secs = getattr(res.maqam, "sections", None) or []
    for s in secs:
        if s.start <= t < s.end:
            return s.candidate.scale_pcs()
    return res.maqam.global_best.scale_pcs()


def snap_to_maqam(midi: int, pcs) -> float:
    """نوتة MIDI (نص تون) → أقرب درجة من درجات المقام بالربع تون (بالسنت من A4)."""
    qt = (midi - 60) * 2                       # ربع تون من دو الوسطى
    pcs = set(int(p) % 24 for p in pcs)
    if qt % 24 not in pcs:
        for d in (1, -1):
            if (qt + d) % 24 in pcs:
                qt += d
                break
    return qt * 50.0 - 900.0                   # سنت بالنسبة لـ لا = 440


def band_events(res, notes, ref_hz: float = 440.0):
    ev = []
    for s, e, midi, amp in notes:
        c = snap_to_maqam(midi, _scale_at(res, s))
        hz = float(ref_hz * 2 ** (c / 1200))
        ev.append((s, e, hz, float(np.clip(0.35 + amp, 0.3, 1.0))))
    return ev


def render_band(res, y_instr: np.ndarray, sr: int, progress=None, cancel=None) -> np.ndarray | None:
    from .engine import notes_basicpitch as bp

    if not bp.available():
        return None
    notes = bp.transcribe(y_instr, sr, progress, cancel)
    if not notes:
        return None
    y = _render(band_events(res, notes, res.tuning.reference_hz), res.duration, "strings", 0.04)
    return _normalize(y, 0.5)


# ---------------------------------------------------------------- الملفات

def write_practice_stems(score, res, out_dir: Path, progress=None, cancel=None) -> dict[str, Path]:
    """اللحن بـ 3 أصوات (بيانو، وتريات، أكورديون) + الموسيقى بوتريات — كل واحد ملف mono.

    الخلطات (اللحن فوق الأغنية / فوق الموسيقى ...) بتتعمل وقت الطلب في السيرفر.
    """
    import soundfile as sf

    out_dir.mkdir(parents=True, exist_ok=True)
    files = {}
    for v in LEADS:
        f = out_dir / f"lead_{v}.wav"
        if not f.exists():
            y = render_melody(score.notes, res.duration, res.tuning.reference_hz, v)
            sf.write(str(f), y, SR, subtype="PCM_16")
        files[f"lead_{v}"] = f
    f = out_dir / "band_strings.wav"
    if not f.exists():
        src = res.playback.get("instruments")
        try:
            if src and Path(src).exists():
                x, sr = sf.read(str(src), dtype="float32", always_2d=True)
                y = render_band(res, x.T, sr, progress, cancel)
                if y is not None:
                    sf.write(str(f), y, SR, subtype="PCM_16")
        except InterruptedError:
            raise
        except Exception as e:
            if type(e).__name__ == "Cancelled":
                raise
            # الوتريات للموسيقى إضافة — مش لازم توقف حاجة
    if f.exists():
        files["band_strings"] = f
    return files


def mix_tracks(parts: list[tuple[Path, float]], out: Path, sr_out: int = SR) -> Path:
    """خلط كذا ملف (كل واحد بمستوى صوت) في ملف واحد stereo — للتشغيل."""
    import librosa
    import soundfile as sf

    acc = None
    for path, gain in parts:
        y, sr = sf.read(str(path), dtype="float32", always_2d=True)
        if sr != sr_out:
            y = librosa.resample(y.T, orig_sr=sr, target_sr=sr_out).T
        if y.shape[1] == 1:
            y = np.repeat(y, 2, axis=1)
        y = y[:, :2] / (float(np.max(np.abs(y))) or 1.0) * gain
        if acc is None:
            acc = y
        else:
            L = max(len(acc), len(y))
            acc = np.pad(acc, ((0, L - len(acc)), (0, 0))) + np.pad(y, ((0, L - len(y)), (0, 0)))
    acc = acc / max(1.0, float(np.max(np.abs(acc))) / 0.95)
    tmp = out.with_suffix(".tmp.wav")
    sf.write(str(tmp), acc, sr_out, subtype="PCM_16")
    tmp.replace(out)
    return out
