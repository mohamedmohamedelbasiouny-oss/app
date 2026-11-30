"""SwiftF0 (MIT — Lars Nieradzik) — متتبع نغمة صغير جدًا (135 كيلو) وسريع وقوي مع الدوشة.

بنستخدمه مع FCPE: الاتنين لازم يتفقوا عشان نعتبر النغمة "مطرب بيغني" — ده بيشيل
الآلات اللي بتهرب في صوت المطرب وغلطات الأوكتاف.
الموديل من مكتبة swift-f0 (data/swiftf0/LICENSE)؛ هنا نسخة صغيرة من طريقة تشغيله
عشان ما نحتاجش مكتبة onnxruntime تانية جنب نسخة DirectML على ويندوز.
"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np

SR = 16000
HOP = 256
FMIN, FMAX = 46.875, 2093.75
WINDOW_FRAMES = 1875     # ~30 ثانية في المرة
LEFT, AHEAD = 11, 10     # سياق الشبكة من الناحيتين (نفس نتيجة التشغيل مرة واحدة)
SILENCE_PEAK = 1e-3


def model_path() -> Path:
    from .. import paths

    return paths.resource_dir() / "maqam_app" / "data" / "swiftf0" / "swiftf0.onnx"


def available() -> bool:
    try:
        import onnxruntime  # noqa: F401
        return model_path().exists()
    except Exception:
        return False


class SwiftF0:
    def __init__(self, threads: int | None = None):
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads or max(1, min(6, (os.cpu_count() or 2) - 1))
        self.session = ort.InferenceSession(str(model_path()), opts,
                                            providers=["CPUExecutionProvider"])

    def _run(self, audio: np.ndarray, fmin: float, fmax: float):
        pitch, conf = self.session.run(["pitch", "confidence"], {
            "audio": audio[None, :].astype(np.float32),
            "fmin": np.asarray(fmin, np.float32), "fmax": np.asarray(fmax, np.float32)})
        pitch, conf = pitch[0].astype(np.float64), conf[0].astype(np.float64)
        n = len(conf)
        hops = audio[: n * HOP]
        if len(hops) == n * HOP and n:
            conf[np.abs(hops.reshape(n, HOP)).max(axis=1) < SILENCE_PEAK] = 0.0
        return pitch, conf

    def track(self, y: np.ndarray, sr: int, fmin: float = 60.0, fmax: float = 1400.0):
        """يرجع (times, f0 Hz, confidence 0..1 — النغمة مسموعة لو >= 0.5)."""
        import librosa

        y = np.asarray(y, dtype=np.float32)
        if y.ndim == 2:
            y = y.mean(axis=0)
        if sr != SR:
            y = librosa.resample(y, orig_sr=sr, target_sr=SR, res_type="soxr_hq")
        fmin, fmax = max(FMIN, fmin), min(FMAX, fmax)
        n = max(1, len(y) // HOP)
        ps, cs = [], []
        for start in range(0, n, WINDOW_FRAMES):
            end = min(start + WINDOW_FRAMES, n)
            left = max(0, start - LEFT)
            seg = y[left * HOP:(end + AHEAD) * HOP] if end < n else y[left * HOP:]
            if len(seg) < 2048:
                seg = np.pad(seg, (0, 2048 - len(seg)))
            p, c = self._run(seg, fmin, fmax)
            ps.append(p[start - left:end - left])
            cs.append(c[start - left:end - left])
        f0, conf = np.concatenate(ps)[:n], np.concatenate(cs)[:n]
        times = np.arange(len(f0)) * HOP / SR
        return times, f0, conf
