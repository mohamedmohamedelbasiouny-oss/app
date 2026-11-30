"""استخراج اللحن بموديل FCPE (ONNX) — دقيق (±3 سنت في الاختبارات) وسريع جدًا
(حوالي 4 ثواني لأغنية 4 دقايق على البروسيسور)، ومن غير PyTorch.

الـ mel-spectrogram بيتحسب هنا بـ numpy مطابق لـ torchfcpe بالظبط، والشبكة نفسها ONNX.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

import numpy as np

ProgressCB = Callable[[float, str], None]

SR = 16000
N_FFT = 1024
HOP = 160
CLIP = 1e-5
THRESHOLD = 0.006
F0_MIN = 32.7


class FcpePitch:
    def __init__(self, model_dir: str | Path, providers: list[str] | None = None):
        import onnxruntime as ort

        d = Path(model_dir)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, (os.cpu_count() or 2) - 1)
        self.session = ort.InferenceSession(str(d / "fcpe.onnx"), sess_options=opts,
                                            providers=providers or ["CPUExecutionProvider"])
        self.mel_basis = np.load(d / "fcpe_mel_basis.npy").astype(np.float32)   # (128, 513)
        self.cent_table = np.load(d / "fcpe_cent_table.npy").astype(np.float32)  # (360,)
        self.window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N_FFT) / N_FFT)).astype(np.float32)

    def _mel(self, y: np.ndarray) -> np.ndarray:
        """(n,) → (frames, 128) مطابق لـ torchfcpe MelModule (center=False + reflect pad)."""
        pad_l = (N_FFT - HOP) // 2
        pad_r = max((N_FFT - HOP + 1) // 2, N_FFT - len(y) - pad_l)
        mode = "reflect" if pad_r < len(y) else "constant"
        yp = np.pad(y, (pad_l, pad_r), mode=mode)
        n_frames = 1 + (len(yp) - N_FFT) // HOP
        idx = np.arange(N_FFT)[None, :] + HOP * np.arange(n_frames)[:, None]
        spec = np.fft.rfft(yp[idx] * self.window, axis=-1)
        mag = np.sqrt(spec.real ** 2 + spec.imag ** 2 + 1e-9).astype(np.float32)   # (frames, 513)
        mel = mag @ self.mel_basis.T
        return np.log(np.maximum(mel, CLIP)).astype(np.float32)

    def _decode(self, latent: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """local argmax (9 خانات حوالين القمة) → (f0 Hz, confidence)"""
        conf = latent.max(axis=-1)
        idx = latent.argmax(axis=-1)
        offs = np.arange(-4, 5)
        li = np.clip(idx[:, None] + offs[None, :], 0, latent.shape[-1] - 1)
        y = np.take_along_axis(latent, li, axis=-1)
        cents = (self.cent_table[li] * y).sum(-1) / np.maximum(y.sum(-1), 1e-9)
        f0 = 10.0 * 2 ** (cents / 1200.0)
        f0 = np.where((conf > THRESHOLD) & (f0 >= F0_MIN), f0, np.nan)
        return f0.astype(np.float64), conf.astype(np.float64)

    def track(self, y: np.ndarray, sr: int, progress: ProgressCB | None = None,
              chunk_s: float = 60.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """يرجع (times, f0 Hz مع nan للسكوت، confidence) — كل 10 ملي ثانية."""
        import librosa

        y = np.asarray(y, dtype=np.float32)
        if y.ndim == 2:
            y = y.mean(axis=0)
        if sr != SR:
            y = librosa.resample(y, orig_sr=sr, target_sr=SR, res_type="soxr_hq")
        peak = float(np.max(np.abs(y))) if y.size else 0.0
        if peak > 1.0:
            y = y / peak
        mel = self._mel(y)
        # الشبكة على أجزاء (عشان الذاكرة في الأغاني الطويلة) مع تداخل بسيط
        step = int(chunk_s * SR / HOP)
        ctx = 50
        outs = []
        n = mel.shape[0]
        for i, a in enumerate(range(0, n, step)):
            s0, s1 = max(0, a - ctx), min(n, a + step + ctx)
            lat = self.session.run(None, {"mel": mel[None, s0:s1]})[0][0]
            outs.append(lat[a - s0: a - s0 + min(step, n - a)])
            if progress:
                progress(min(1.0, (a + step) / n), "استخراج اللحن (FCPE)…")
        latent = np.concatenate(outs, axis=0) if outs else np.zeros((0, 360), np.float32)
        f0, conf = self._decode(latent)
        times = np.arange(len(f0)) * HOP / SR
        return times, f0, conf
