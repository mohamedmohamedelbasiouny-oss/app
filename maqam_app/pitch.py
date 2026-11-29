"""المرحلة 3: استخراج خط اللحن (pitch) بدقة عالية — FCPE (ONNX) أساسي، وpYIN احتياطي.

المحركات:
- FCPE (ONNX) — الأدق والأسرع (±3 سنت، ثواني للأغنية كلها).
- pYIN (librosa) — احتياطي من غير شبكات عصبية.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np
from scipy.ndimage import median_filter

ProgressCB = Callable[[float, str], None]

FMIN = 65.0     # تقريبًا C2
FMAX = 1400.0   # تقريبًا F6


@dataclass
class PitchTrack:
    times: np.ndarray       # ثواني
    f0: np.ndarray          # هرتز (nan لو مافيش صوت)
    confidence: np.ndarray  # 0..1
    engine: str

    @property
    def voiced(self) -> np.ndarray:
        return np.isfinite(self.f0)

    @property
    def hop_s(self) -> float:
        return float(self.times[1] - self.times[0]) if len(self.times) > 1 else 0.01


def _rms_gate(y: np.ndarray, sr: int, hop: int, n_frames: int) -> np.ndarray:
    import librosa

    rms = librosa.feature.rms(y=y, frame_length=2048, hop_length=hop, center=True)[0]
    rms = np.pad(rms, (0, max(0, n_frames - len(rms))))[:n_frames]
    ref = np.percentile(rms[rms > 0], 95) if np.any(rms > 0) else 1.0
    db = 20 * np.log10(np.maximum(rms, 1e-9) / max(ref, 1e-9))
    return db > -40.0


def _clean(f0: np.ndarray, conf: np.ndarray, thr: float) -> np.ndarray:
    f0 = f0.astype(float).copy()
    f0[(conf < thr) | ~np.isfinite(f0) | (f0 <= 0)] = np.nan
    # إزالة قفزات الأوكتاف المنفردة (frame أو اتنين)
    c = 1200 * np.log2(np.where(np.isfinite(f0), f0, 1.0) / 440.0)
    med = median_filter(c, size=5, mode="nearest")
    jump = np.abs(c - med) > 600
    f0[jump & np.isfinite(f0)] = np.nan
    return f0


def track_pyin(y: np.ndarray, sr: int, progress: ProgressCB | None = None) -> PitchTrack:
    import librosa

    hop = 256 if sr <= 22050 else 512
    if progress:
        progress(0.05, "استخراج اللحن (pYIN)…")
    # بنقسم الأغنية أجزاء عشان نقدر نعرض التقدم
    seg_len = sr * 30
    n = int(np.ceil(len(y) / seg_len)) or 1
    f0s, probs = [], []
    for i in range(n):
        seg = y[i * seg_len:(i + 1) * seg_len]
        if len(seg) < 2048:
            pad = np.zeros(2048 - len(seg), dtype=seg.dtype)
            seg = np.concatenate([seg, pad])
        f0, vflag, vprob = librosa.pyin(seg, fmin=FMIN, fmax=FMAX, sr=sr, frame_length=2048,
                                        hop_length=hop, resolution=0.1, center=True)
        expected = int(np.ceil(min(seg_len, len(y) - i * seg_len) / hop))
        f0s.append(f0[:max(expected, 1)])
        probs.append(np.where(vflag, vprob, 0.0)[:max(expected, 1)])
        if progress:
            progress((i + 1) / n, f"استخراج اللحن (pYIN)… {(i + 1) * 100 // n}%")
    f0 = np.concatenate(f0s)
    conf = np.concatenate(probs)
    times = np.arange(len(f0)) * hop / sr
    return PitchTrack(times=times, f0=_clean(f0, conf, 0.3), confidence=conf, engine="pYIN")


def fcpe_available() -> bool:
    try:
        import onnxruntime  # noqa: F401

        from . import paths
        return (paths.models_dir() / "fcpe.onnx").exists()
    except Exception:
        return False


def track_fcpe(y: np.ndarray, sr: int, progress: ProgressCB | None = None) -> PitchTrack:
    from . import paths
    from .engine.pitch_fcpe import FcpePitch

    if progress:
        progress(0.05, "استخراج اللحن (FCPE)…")
    times, f0, conf = FcpePitch(paths.models_dir()).track(y, sr, progress)
    # FCPE بيدي ثقة خام صغيرة؛ بنحوّلها لـ 0..1 عشان باقي المراحل
    conf01 = np.clip(conf / 0.6, 0, 1)
    gate = _rms_gate(librosa_resample_16k(y, sr), 16000, 160, len(f0))
    conf01 = np.where(gate, conf01, 0.0)
    f0 = np.where(gate, f0, np.nan)
    if progress:
        progress(1.0, "خلص استخراج اللحن")
    return PitchTrack(times=times, f0=_clean(f0, conf01, 0.25), confidence=conf01, engine="FCPE")


def librosa_resample_16k(y: np.ndarray, sr: int) -> np.ndarray:
    import librosa

    y = np.asarray(y, dtype=np.float32)
    if y.ndim == 2:
        y = y.mean(axis=0)
    return y if sr == 16000 else librosa.resample(y, orig_sr=sr, target_sr=16000, res_type="soxr_hq")


def track(y: np.ndarray, sr: int, engine: str = "auto",
          progress: ProgressCB | None = None) -> PitchTrack:
    """auto/fcpe = FCPE (الأدق والأسرع)، pyin = احتياطي من غير موديلات."""
    if engine in ("auto", "fcpe", "crepe", "crepe-tiny") and fcpe_available():
        return track_fcpe(y, sr, progress)
    return track_pyin(y, sr, progress)
