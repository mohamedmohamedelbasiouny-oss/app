"""Basic Pitch (Spotify — Apache 2.0) — بيطلّع نوتات الموسيقى كلها (أكتر من نوتة في نفس الوقت).

بنستخدمه عشان نعيد عزف الموسيقى (من غير المطرب) بصوت وتريات. الموديل ONNX صغير
(230 كيلو) — data/basicpitch/LICENSE. فك النوتات هنا نسخة مبسطة من note_creation.py
بتاعهم (من غير خطوة melodia البطيئة).
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import numpy as np

SR = 22050
HOP = 256
N_SAMPLES = SR * 2 - HOP          # طول الشباك اللي الموديل اتدرب عليه
ANNOT_FPS = SR // HOP             # 86
ANNOT_N_FRAMES = ANNOT_FPS * 2
OLAP_FRAMES = 30
MIDI_OFFSET = 21


def model_path() -> Path:
    from .. import paths

    return paths.resource_dir() / "maqam_app" / "data" / "basicpitch" / "nmp.onnx"


def available() -> bool:
    try:
        import onnxruntime  # noqa: F401
        return model_path().exists()
    except Exception:
        return False


def _frames_to_time(n: int) -> np.ndarray:
    t = np.arange(n) * HOP / SR
    win = np.floor(np.arange(n) / ANNOT_N_FRAMES)
    off = (HOP / SR) * (ANNOT_N_FRAMES - (N_SAMPLES / HOP)) + 0.0018
    return t - off * win


def predict(y: np.ndarray, sr: int, progress: Callable[[float, str], None] | None = None,
            cancel: Callable[[], bool] | None = None, batch: int = 8):
    """يرجع (note, onset) — مصفوفات (frames, 88)."""
    import librosa
    import onnxruntime as ort

    y = np.asarray(y, dtype=np.float32)
    if y.ndim == 2:
        y = y.mean(axis=0)
    if sr != SR:
        y = librosa.resample(y, orig_sr=sr, target_sr=SR, res_type="soxr_hq")
    n_orig = len(y)
    olap = OLAP_FRAMES * HOP
    hop = N_SAMPLES - olap
    y = np.concatenate([np.zeros(olap // 2, np.float32), y])
    starts = list(range(0, len(y), hop))
    opts = ort.SessionOptions()
    sess = ort.InferenceSession(str(model_path()), opts, providers=["CPUExecutionProvider"])
    notes, onsets = [], []
    for b in range(0, len(starts), batch):
        if cancel is not None and cancel():
            raise InterruptedError()
        wins = np.zeros((len(starts[b:b + batch]), N_SAMPLES, 1), np.float32)
        for k, s in enumerate(starts[b:b + batch]):
            w = y[s:s + N_SAMPLES]
            wins[k, :len(w), 0] = w
        out = sess.run(["StatefulPartitionedCall:1", "StatefulPartitionedCall:2"],
                       {"serving_default_input_2:0": wins})
        notes.append(out[0])
        onsets.append(out[1])
        if progress:
            progress(min(1.0, (b + batch) / len(starts)), "كتابة نوتات الموسيقى…")
    n_out = int(np.floor(n_orig * ANNOT_FPS / SR))

    def unwrap(a):
        a = np.concatenate(a)[:, OLAP_FRAMES // 2:-(OLAP_FRAMES // 2), :]
        return a.reshape(-1, a.shape[-1])[:n_out]

    return unwrap(notes), unwrap(onsets)


def to_notes(frames: np.ndarray, onsets: np.ndarray, onset_thresh: float = 0.5,
             frame_thresh: float = 0.3, min_len: int = 11, energy_tol: int = 11,
             min_midi: int = 36, max_midi: int = 96, max_poly: int = 4):
    """[(start_s, end_s, midi, amplitude)] — أقوى max_poly نوتات في نفس الوقت بس (عشان الصوت يبقى نضيف)."""
    import scipy.signal

    frames = frames.copy()
    onsets = onsets.copy()
    lo, hi = min_midi - MIDI_OFFSET, max_midi - MIDI_OFFSET
    frames[:, :lo] = frames[:, hi:] = 0
    onsets[:, :lo] = onsets[:, hi:] = 0
    # بدايات إضافية من القفزات الكبيرة في الطاقة (زي الأصل)
    d1 = np.vstack([np.zeros((1, 88)), np.diff(frames, axis=0)])
    d2 = np.vstack([np.zeros((2, 88)), frames[2:] - frames[:-2]])
    fd = np.minimum(d1, d2).clip(0)
    fd[:2] = 0
    if fd.max() > 0:
        fd = fd * (onsets.max() / fd.max())
    onsets = np.maximum(onsets, fd)
    peaks = np.zeros_like(onsets)
    pk = scipy.signal.argrelmax(onsets, axis=0)
    peaks[pk] = onsets[pk]
    ti, fi = np.where(peaks >= onset_thresh)
    order = np.argsort(-ti)
    energy = frames.copy()
    n = len(frames)
    events = []
    for t0, f in zip(ti[order], fi[order]):
        if t0 >= n - 1:
            continue
        i, k = t0 + 1, 0
        while i < n - 1 and k < energy_tol:
            k = k + 1 if energy[i, f] < frame_thresh else 0
            i += 1
        i -= k
        if i - t0 <= min_len:
            continue
        energy[t0:i, max(0, f - 1):f + 2] = 0
        events.append((t0, i, f + MIDI_OFFSET, float(np.mean(frames[t0:i, f]))))
    # أقصى عدد نوتات في نفس الوقت (الأقوى)
    events.sort(key=lambda e: -e[3])
    busy = np.zeros(n, np.int16)
    kept = []
    for e in events:
        if busy[e[0]:e[1]].max(initial=0) >= max_poly:
            continue
        busy[e[0]:e[1]] += 1
        kept.append(e)
    kept.sort(key=lambda e: e[0])
    times = _frames_to_time(n + 1)
    return [(float(times[a]), float(times[b]), int(m), amp) for a, b, m, amp in kept]


def transcribe(y: np.ndarray, sr: int, progress=None, cancel=None):
    fr, on = predict(y, sr, progress, cancel)
    return to_notes(fr, on)
