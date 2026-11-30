"""RMVPE — موديل التقاط نغمة الغُنا اتعمل مخصوص للأغاني اللي فيها موسيقى (Wei et al. 2023).

الوزن من yxlllc/RMVPE، والشبكة من RVC (MIT)، متحوّلة لـ ONNX (tools/export_rmvpe.py).
هنا الـ mel spectrogram وفك الناتج بـ numpy — نفس كود RVC بالظبط:
16 كيلو، n_fft=win=1024، hop=160 (10 ملي)، 128 mel (30–8000 هرتز، htk)، log(clamp 1e-5)،
والنغمة = متوسط موزون لـ 9 خانات حوالين الأعلى (كل خانة 20 سنت).
"""
from __future__ import annotations

import os
from pathlib import Path

import numpy as np

SR = 16000
N_FFT = 1024
HOP = 160
CENTS = 20 * np.arange(360) + 1997.3794084376191      # سنت بالنسبة لـ 10 هرتز


def model_path() -> Path:
    from .. import paths

    return paths.models_dir() / "rmvpe.onnx"


def available() -> bool:
    try:
        import onnxruntime  # noqa: F401
        return model_path().exists()
    except Exception:
        return False


class Rmvpe:
    def __init__(self, threads: int | None = None):
        import librosa
        import onnxruntime as ort

        from .separate_mdx import available_providers

        self.mel_basis = librosa.filters.mel(sr=SR, n_fft=N_FFT, n_mels=128, fmin=30, fmax=8000,
                                             htk=True).astype(np.float32)
        self.win = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N_FFT) / N_FFT)).astype(np.float32)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads or max(1, (os.cpu_count() or 2) - 1)
        opts.enable_mem_pattern = False
        providers = available_providers()
        try:
            self.session = ort.InferenceSession(str(model_path()), opts, providers=providers)
        except Exception:
            self.session = ort.InferenceSession(str(model_path()), opts,
                                                providers=["CPUExecutionProvider"])

    def mel(self, y: np.ndarray) -> np.ndarray:
        """y بـ 16 كيلو → log-mel (128, frames) زي torch.stft(center=True)."""
        pad = N_FFT // 2
        if len(y) <= pad:                                   # مقطع قصير جدًا: reflect محتاج طول أكبر
            y = np.pad(y, (0, pad + 1 - len(y)))
        yp = np.pad(y, (pad, pad), mode="reflect")
        n = 1 + (len(yp) - N_FFT) // HOP
        out = np.empty((self.mel_basis.shape[0], n), np.float32)
        # على أجزاء (حوالي دقيقة في المرة) عشان الأغاني الطويلة جدًا ما تاكلش الذاكرة
        for a in range(0, n, 6000):
            b = min(n, a + 6000)
            idx = np.arange(N_FFT)[None, :] + HOP * np.arange(a, b)[:, None]
            mag = np.abs(np.fft.rfft(yp[idx] * self.win, axis=-1)).astype(np.float32)   # (k, 513)
            out[:, a:b] = self.mel_basis @ mag.T
        return np.log(np.maximum(out, 1e-5))

    def hidden(self, mel: np.ndarray, chunk: int = 3200, ctx: int = 64) -> np.ndarray:
        """الشبكة على أجزاء (عشان الذاكرة) مع سياق من الناحيتين."""
        T = mel.shape[1]
        out = np.zeros((T, 360), np.float32)
        for a in range(0, T, chunk):
            s0, s1 = max(0, a - ctx), min(T, a + chunk + ctx)
            m = mel[:, s0:s1]
            n = m.shape[1]
            padn = 32 * ((n - 1) // 32 + 1) - n
            if padn:
                m = np.pad(m, ((0, 0), (0, padn)))           # زي RVC: أصفار في الآخر
            h = self.session.run(None, {"mel": m[None]})[0][0][:n]
            out[a:min(T, a + chunk)] = h[a - s0:a - s0 + min(chunk, T - a)]
        return out

    @staticmethod
    def decode(hidden: np.ndarray, thr: float = 0.03):
        center = np.argmax(hidden, axis=1)
        sal = np.pad(hidden, ((0, 0), (4, 4)))
        cm = np.pad(CENTS, (4, 4))
        idx = center[:, None] + np.arange(9)[None, :]
        w = np.take_along_axis(sal, idx, axis=1)
        c = np.sum(w * cm[idx], axis=1) / np.maximum(np.sum(w, axis=1), 1e-9)
        conf = hidden.max(axis=1)
        f0 = 10 * 2 ** (c / 1200)
        f0[conf <= thr] = np.nan
        return f0, conf

    def track(self, y: np.ndarray, sr: int):
        """→ (times, f0 Hz مع nan للسكوت، confidence 0..1) كل 10 ملي."""
        import librosa

        y = np.asarray(y, dtype=np.float32)
        if y.ndim == 2:
            y = y.mean(axis=0)
        if sr != SR:
            y = librosa.resample(y, orig_sr=sr, target_sr=SR, res_type="soxr_hq")
        f0, conf = self.decode(self.hidden(self.mel(y)))
        return np.arange(len(f0)) * HOP / SR, f0, conf
