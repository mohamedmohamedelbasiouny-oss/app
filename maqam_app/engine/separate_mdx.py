"""فصل صوت المطرب بموديل MDX-Net (ONNX) — من غير PyTorch.

- بيشتغل على أي كارت شاشة على ويندوز عن طريق DirectML (NVIDIA / AMD / Intel)،
  ولو مافيش كارت بيشتغل على البروسيسور عادي.
- الأغنية بتتقسم أجزاء (chunks) متداخلة بتتفصل جزء جزء وبتتجمع في الآخر،
  فالأغاني الطويلة مش بتاخد ذاكرة زيادة.
- الموسيقى = الأغنية الأصلية − صوت المطرب، فكل الآلات اللي تحت صوت المطرب
  (كمان، ناي، قانون...) بتفضل موجودة.

الإعدادات مطابقة لـ UVR / python-audio-separator لنفس الموديلات.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

ProgressCB = Callable[[float, str], None]


@dataclass(frozen=True)
class MdxModel:
    filename: str
    n_fft: int
    dim_f: int
    dim_t: int
    compensate: float
    primary: str             # "Vocals" أو "Instrumental"


MODELS = {
    "Kim_Vocal_2": MdxModel("Kim_Vocal_2.onnx", 7680, 3072, 256, 1.009, "Vocals"),
    "UVR-MDX-NET-Voc_FT": MdxModel("UVR-MDX-NET-Voc_FT.onnx", 7680, 3072, 256, 1.021, "Vocals"),
    "UVR-MDX-NET-Inst_HQ_4": MdxModel("UVR-MDX-NET-Inst_HQ_4.onnx", 5120, 2560, 256, 1.019,
                                      "Instrumental"),
}
DEFAULT_MODEL = "Kim_Vocal_2"
HOP = 1024
SR = 44100


def available_providers() -> list[str]:
    """أحسن طريقة تشغيل متاحة على الجهاز (كارت شاشة الأول، وبعدين البروسيسور)."""
    import onnxruntime as ort

    have = ort.get_available_providers()
    order = ["CUDAExecutionProvider", "DmlExecutionProvider", "CoreMLExecutionProvider",
             "CPUExecutionProvider"]
    return [p for p in order if p in have] or ["CPUExecutionProvider"]


def device_label(providers: list[str]) -> str:
    p = providers[0] if providers else "CPUExecutionProvider"
    return {"CUDAExecutionProvider": "كارت NVIDIA (CUDA)",
            "DmlExecutionProvider": "كارت الشاشة (DirectML)",
            "CoreMLExecutionProvider": "Apple Neural Engine"}.get(p, "البروسيسور")


class _Stft:
    """STFT/iSTFT مطابقين لـ torch.stft(center=True, hann periodic) اللي اتدرب عليه الموديل."""

    def __init__(self, n_fft: int, hop: int, dim_f: int):
        self.n_fft, self.hop, self.dim_f = n_fft, hop, dim_f
        self.win = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(n_fft) / n_fft)).astype(np.float32)

    def forward(self, x: np.ndarray) -> np.ndarray:
        """x: (B, 2, T) → (B, 4, dim_f, frames) [L real, L imag, R real, R imag]"""
        B, C, T = x.shape
        pad = self.n_fft // 2
        xp = np.pad(x.reshape(B * C, T), ((0, 0), (pad, pad)), mode="reflect")
        n_frames = 1 + (xp.shape[1] - self.n_fft) // self.hop
        idx = np.arange(self.n_fft)[None, :] + self.hop * np.arange(n_frames)[:, None]
        frames = xp[:, idx] * self.win                       # (BC, frames, n_fft)
        spec = np.fft.rfft(frames, axis=-1)[..., : self.dim_f]  # (BC, frames, dim_f)
        spec = spec.transpose(0, 2, 1)                        # (BC, dim_f, frames)
        out = np.stack([spec.real, spec.imag], axis=1)        # (BC, 2, dim_f, frames)
        return out.reshape(B, C * 2, self.dim_f, n_frames).astype(np.float32)

    def inverse(self, s: np.ndarray, length: int) -> np.ndarray:
        """s: (B, 4, dim_f, frames) → (B, 2, length)"""
        B, _, F, n_frames = s.shape
        n_bins = self.n_fft // 2 + 1
        s = s.reshape(B * 2, 2, F, n_frames)
        spec = np.zeros((B * 2, n_bins, n_frames), dtype=np.complex64)
        spec[:, :F, :] = s[:, 0] + 1j * s[:, 1]
        frames = np.fft.irfft(spec.transpose(0, 2, 1), n=self.n_fft, axis=-1) * self.win
        total = self.n_fft + self.hop * (n_frames - 1)
        out = np.zeros((B * 2, total), dtype=np.float32)
        wsum = np.zeros(total, dtype=np.float32)
        w2 = self.win ** 2
        for f in range(n_frames):
            a = f * self.hop
            out[:, a:a + self.n_fft] += frames[:, f]
            wsum[a:a + self.n_fft] += w2
        pad = self.n_fft // 2
        out = out[:, pad:pad + length] / np.maximum(wsum[pad:pad + length], 1e-8)
        return out.reshape(B, 2, length)


class MdxSeparator:
    def __init__(self, model_dir: str | Path, model_name: str = DEFAULT_MODEL,
                 providers: list[str] | None = None, threads: int | None = None):
        import onnxruntime as ort

        self.cfg = MODELS[model_name]
        path = Path(model_dir) / self.cfg.filename
        if not path.exists():
            raise FileNotFoundError(f"موديل الفصل مش موجود: {path}")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads or max(1, (os.cpu_count() or 2) - 1)
        # DirectML لازمله الإعدادين دول، وإلا ممكن يفشل أو يبقى بطيء جدًا
        opts.enable_mem_pattern = False
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.providers = providers or available_providers()
        try:
            self.session = ort.InferenceSession(str(path), sess_options=opts,
                                                providers=self.providers)
        except Exception:
            # لو كارت الشاشة فشل لأي سبب، نرجع للبروسيسور
            self.providers = ["CPUExecutionProvider"]
            self.session = ort.InferenceSession(str(path), sess_options=opts,
                                                providers=self.providers)
        self.input_name = self.session.get_inputs()[0].name
        self.stft = _Stft(self.cfg.n_fft, HOP, self.cfg.dim_f)
        self.chunk = HOP * (self.cfg.dim_t - 1)
        self.trim = self.cfg.n_fft // 2

    @property
    def device(self) -> str:
        return device_label(self.providers)

    def _run(self, wave: np.ndarray) -> np.ndarray:
        """wave: (B, 2, chunk) → (B, 2, chunk)"""
        spec = self.stft.forward(wave)
        spec[:, :, :3, :] = 0.0
        pred = self.session.run(None, {self.input_name: spec})[0]
        return self.stft.inverse(pred, wave.shape[-1])

    def separate(self, mix: np.ndarray, progress: ProgressCB | None = None,
                 overlap: float = 0.25, batch: int = 2,
                 cancel: Callable[[], bool] | None = None) -> tuple[np.ndarray, np.ndarray]:
        """mix: (2, n) بـ 44.1 كيلو → (vocals, instrumental) كل واحد (2, n)."""
        mix = np.asarray(mix, dtype=np.float32)
        if mix.ndim == 1:
            mix = np.stack([mix, mix])
        n = mix.shape[1]
        chunk, trim = self.chunk, self.trim
        gen = chunk - 2 * trim
        pad = gen + trim - (n % gen)
        mixture = np.concatenate([np.zeros((2, trim), np.float32), mix,
                                  np.zeros((2, pad), np.float32)], axis=1)
        step = max(1, int((1 - overlap) * chunk))
        total_len = mixture.shape[1]
        starts = list(range(0, total_len, step))
        result = np.zeros((2, total_len), np.float32)
        divider = np.zeros((2, total_len), np.float32)
        for bi in range(0, len(starts), batch):
            if cancel is not None and cancel():
                raise InterruptedError()
            group = starts[bi:bi + batch]
            waves = np.zeros((len(group), 2, chunk), np.float32)
            for k, s in enumerate(group):
                part = mixture[:, s:s + chunk]
                waves[k, :, : part.shape[1]] = part
            out = self._run(waves)
            for k, s in enumerate(group):
                e = min(s + chunk, total_len)
                L = e - s
                w = np.hanning(L).astype(np.float32) if overlap > 0 else np.ones(L, np.float32)
                result[:, s:e] += out[k, :, :L] * w
                divider[:, s:e] += w
            if progress:
                done = min(1.0, (bi + len(group)) / len(starts))
                progress(done, f"فصل صوت المطرب… {int(done * 100)}%")
        primary = (result / np.maximum(divider, 1e-8))[:, trim:trim + n]
        if self.cfg.primary == "Vocals":
            vocals = primary * self.cfg.compensate
            instrumental = mix - vocals          # كل الموسيقى، حتى اللي تحت صوت المطرب
        else:
            instrumental = primary * self.cfg.compensate
            vocals = mix - instrumental
        return vocals.astype(np.float32), instrumental.astype(np.float32)
