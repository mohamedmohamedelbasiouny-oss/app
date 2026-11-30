"""فصل صوت المطرب بموديلات RoFormer — أدق موديلات فصل مجانية.

- vocals_ft2_bleedless: Kim MelBand FT2 Bleedless (unwa) — الأقل تسريب للآلات في صوت المطرب
  (bleedless 39.3 على MVSEP مقابل 36.8 لـ Kim الأصلي) — الافتراضي.
- vocals_revive2: BS-RoFormer Revive 2 (unwa) — bleedless 40.1، أتقل حوالي 3 مرات.
- "أقصى دقة" = الاتنين مع بعض: لكل تردد بناخد الأقل (min-spec) — نفس طريقة UVR/python-audio-separator
  في preset "vocal_clean"، فاللي بيفضل هو الصوت اللي الموديلين متفقين إنه مطرب.
- vocals_mel_band_roformer: Kim الأصلي (احتياطي لو الجديد مش موجود).

الشبكة نفسها ONNX (tools/export_roformer.py)، والـ STFT واختيار الترددات وتجميع الماسك
بـ numpy زي الكود الأصلي بالظبط. بيشتغل على كارت الشاشة (DirectML/CUDA) لو موجود، وإلا البروسيسور.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

import numpy as np

from .separate_mdx import available_providers, device_label

NAME = "vocals_mel_band_roformer"          # Kim الأصلي
FT2 = "vocals_ft2_bleedless"
REVIVE = "vocals_revive2"
ProgressCB = Callable[[float, str], None]


def model_files(model_dir: str | Path, name: str = NAME) -> tuple[Path, Path] | None:
    d = Path(model_dir)
    meta = d / f"{name}_meta.npz"
    for fn in (f"{name}_int8.onnx", f"{name}.onnx"):
        if (d / fn).exists() and meta.exists():
            return d / fn, meta
    return None


def best_single(model_dir) -> str | None:
    for n in (FT2, NAME):
        if model_files(model_dir, n):
            return n
    return None


class _Net:
    """موديل RoFormer واحد (ONNX) + طريقة اختيار الترددات بتاعته."""

    def __init__(self, model_dir, name, providers, threads):
        import onnxruntime as ort

        files = model_files(model_dir, name)
        if files is None:
            raise FileNotFoundError(f"موديل {name} مش موجود")
        onnx_path, meta_path = files
        with np.load(meta_path, allow_pickle=False) as z:
            self.freq_indices = z["freq_indices"].astype(np.int64)
            self.bands_per_freq = z["num_bands_per_freq"].astype(np.float32)
            self.n_fft, self.hop, self.chunk = int(z["n_fft"]), int(z["hop"]), int(z["chunk"])
        # (f s) بالترتيب ده: f*2 + s — نفس الكود الأصلي
        self.denom = np.repeat(self.bands_per_freq, 2).clip(min=1e-8)[:, None]
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads or max(1, (os.cpu_count() or 2) - 1)
        opts.enable_mem_pattern = False
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        self.providers = providers or available_providers()
        # int8 أسرع على البروسيسور؛ على كارت الشاشة الأفضل fp32 لو موجود
        if self.providers[0] != "CPUExecutionProvider" and (Path(model_dir) / f"{name}.onnx").exists():
            onnx_path = Path(model_dir) / f"{name}.onnx"
        try:
            self.session = ort.InferenceSession(str(onnx_path), sess_options=opts,
                                                providers=self.providers)
        except Exception:
            self.providers = ["CPUExecutionProvider"]
            self.session = ort.InferenceSession(str(onnx_path), sess_options=opts,
                                                providers=self.providers)
        self.model_name = onnx_path.name

    def masked(self, fs: np.ndarray) -> np.ndarray:
        """fs: (F*2, t) complex (f s) → الطيف بعد الماسك (نفس الشكل)."""
        t = fs.shape[1]
        sel = fs[self.freq_indices]                                  # (Fsel, t)
        x = np.stack([sel.real, sel.imag], axis=-1)                  # (Fsel, t, 2)
        x = x.transpose(1, 0, 2).reshape(1, t, -1).astype(np.float32)
        m = self.session.run(None, {"x": x})[0][0]                   # (t, Fsel*2)
        m = m.reshape(t, -1, 2).transpose(1, 0, 2)                   # (Fsel, t, 2)
        mc = (m[..., 0] + 1j * m[..., 1]).astype(np.complex64)
        summed = np.zeros_like(fs)
        np.add.at(summed, self.freq_indices, mc)
        return fs * (summed / self.denom)


class RoformerSeparator:
    def __init__(self, model_dir: str | Path, providers: list[str] | None = None,
                 threads: int | None = None, names: list[str] | None = None):
        names = names or [best_single(model_dir) or NAME]
        self.nets = [_Net(model_dir, n, providers, threads) for n in names]
        a = self.nets[0]
        self.n_fft, self.hop = a.n_fft, a.hop
        self.chunk = a.chunk
        assert all(n.n_fft == self.n_fft and n.hop == self.hop and n.chunk == self.chunk
                   for n in self.nets), "الموديلات لازم يكون ليها نفس طول المقطع"
        self.providers = a.providers
        self.model_name = " + ".join(n.model_name for n in self.nets)
        self.win = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(self.n_fft) / self.n_fft)
                    ).astype(np.float32)

    @property
    def device(self) -> str:
        return device_label(self.providers)

    # ------------------------------------------------------------------ STFT (زي torch)
    def _stft(self, x: np.ndarray) -> np.ndarray:
        """x: (C, T) → complex (C, F, frames)"""
        pad = self.n_fft // 2
        xp = np.pad(x, ((0, 0), (pad, pad)), mode="reflect")
        n = 1 + (xp.shape[1] - self.n_fft) // self.hop
        idx = np.arange(self.n_fft)[None, :] + self.hop * np.arange(n)[:, None]
        spec = np.fft.rfft(xp[:, idx] * self.win, axis=-1)          # (C, frames, F)
        return spec.transpose(0, 2, 1).astype(np.complex64)

    def _istft(self, spec: np.ndarray, length: int) -> np.ndarray:
        C, F, n = spec.shape
        frames = np.fft.irfft(spec.transpose(0, 2, 1), n=self.n_fft, axis=-1) * self.win
        total = self.n_fft + self.hop * (n - 1)
        out = np.zeros((C, total), np.float32)
        wsum = np.zeros(total, np.float32)
        w2 = self.win ** 2
        for f in range(n):
            a = f * self.hop
            out[:, a:a + self.n_fft] += frames[:, f]
            wsum[a:a + self.n_fft] += w2
        pad = self.n_fft // 2
        return out[:, pad:pad + length] / np.maximum(wsum[pad:pad + length], 1e-8)

    def _run(self, chunk: np.ndarray) -> np.ndarray:
        """chunk: (2, L) → vocals (2, L). أكتر من موديل: لكل تردد الأصغر (min-spec)."""
        L = chunk.shape[1]
        spec = self._stft(chunk)                                     # (2, F, t)
        Fb, t = spec.shape[1], spec.shape[2]
        fs = spec.transpose(1, 0, 2).reshape(Fb * 2, t)              # (f s) t
        out = None
        for net in self.nets:
            m = net.masked(fs)
            if out is None:
                out = m
            else:
                out = np.where(np.abs(m) < np.abs(out), m, out)
        out = out.reshape(Fb, 2, t).transpose(1, 0, 2)               # (s, F, t)
        return self._istft(out, L)

    def separate(self, mix: np.ndarray, progress: ProgressCB | None = None,
                 fade_sec: float = 1.0, cancel: Callable[[], bool] | None = None
                 ) -> tuple[np.ndarray, np.ndarray]:
        """mix: (2, n) بـ 44.1 كيلو → (vocals, instrumental).
        المقاطع (8 ثواني) متداخلة ثانية واحدة بس بانتقال ناعم — أسرع مرتين تقريبًا من
        التداخل بالنص، ومن غير تقطيع في الصوت."""
        mix = np.asarray(mix, dtype=np.float32)
        if mix.ndim == 1:
            mix = np.stack([mix, mix])
        n = mix.shape[1]
        C = self.chunk
        F = int(min(max(1, fade_sec * 44100), C // 4))
        step = C - F
        x = np.pad(mix, ((0, 0), (F, C)), mode="constant")
        ramp = np.linspace(0.0, 1.0, F + 2, dtype=np.float32)[1:-1]
        fade = np.ones(C, np.float32)
        fade[:F] = ramp
        fade[-F:] = ramp[::-1]
        starts = list(range(0, n + F, step))
        res = np.zeros_like(x)
        cnt = np.zeros(x.shape[1], np.float32)
        for i, s0 in enumerate(starts):
            if cancel is not None and cancel():
                raise InterruptedError()
            part = x[:, s0:s0 + C]
            if part.shape[1] < C:
                part = np.pad(part, ((0, 0), (0, C - part.shape[1])))
            if np.abs(part).max() < 1e-5:       # سكوت: مافيش داعي نشغّل الموديل
                out = np.zeros_like(part)
            else:
                out = self._run(part)
            L = min(C, x.shape[1] - s0)
            res[:, s0:s0 + L] += out[:, :L] * fade[:L]
            cnt[s0:s0 + L] += fade[:L]
            if progress:
                done = (i + 1) / len(starts)
                progress(done, f"فصل صوت المطرب… {int(done * 100)}%")
        vocals = (res / np.maximum(cnt, 1e-8))[:, F:F + n]
        return vocals.astype(np.float32), (mix - vocals).astype(np.float32)
