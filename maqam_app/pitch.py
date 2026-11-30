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


def swift_available() -> bool:
    from .engine import pitch_swift
    return pitch_swift.available()


def _local_median(c: np.ndarray, ok: np.ndarray, win: int) -> np.ndarray:
    """وسيط النغمة حوالين كل frame (من الفريمات المضمونة بس) — مرجع لتصحيح الأوكتاف."""
    idx = np.flatnonzero(ok)
    out = np.full(len(c), np.nan)
    if len(idx) == 0:
        return out
    vals = c[idx]
    # وسيط متحرك على الفريمات المضمونة، وبعدين نمدّه على باقي الفريمات
    k = max(3, min(len(vals), win) | 1)
    med = median_filter(vals, size=k, mode="nearest")
    pos = np.searchsorted(idx, np.arange(len(c))).clip(0, len(idx) - 1)
    return med[pos]


def rmvpe_available() -> bool:
    from .engine import pitch_rmvpe
    return pitch_rmvpe.available()


def _cents(f0, ok):
    with np.errstate(divide="ignore", invalid="ignore"):
        return 1200 * np.log2(np.where(ok, f0, np.nan) / 440.0)


def track_ensemble(y: np.ndarray, sr: int, progress: ProgressCB | None = None) -> PitchTrack:
    """تصويت بين 3 محركات: FCPE + RMVPE + SwiftF0 (أو التنين الأولانيين لو RMVPE مش موجود).

    - اتنين أو أكتر متفقين (أقل من 60 سنت) → النغمة مضمونة (متوسط المتفقين).
    - مختلفين أوكتاف بس → بناخد الأقرب لخط اللحن حواليه.
    - مختلفين بأي شكل تاني → غالبًا آلة هربت في صوت المطرب → بنشيلها.
    - واحد بس سامع نغمة → بناخدها لو ثقته عالية جدًا بس.
    وبعدين: أي نغمة بعيدة عن خط اللحن بأوكتاف بترجع للأوكتاف الصح.
    """
    from . import paths
    from .engine.pitch_fcpe import FcpePitch
    from .engine.pitch_swift import SwiftF0

    use_rm = rmvpe_available()
    names = "FCPE + RMVPE + SwiftF0" if use_rm else "FCPE + SwiftF0"
    if progress:
        progress(0.05, f"استخراج اللحن ({names})…")
    times, f0_f, conf_f = FcpePitch(paths.models_dir()).track(
        y, sr, (lambda f, m: progress(0.05 + 0.3 * f, m)) if progress else None)
    n = len(times)
    gate = _rms_gate(librosa_resample_16k(y, sr), 16000, 160, n)

    def on_grid(t_src, f_src, c_src):
        """أي محرك → نفس توقيتات FCPE (أقرب frame، من غير ما نخلط صوت بسكوت)."""
        if len(t_src) == 0:
            return np.full(n, np.nan), np.zeros(n)
        dt = t_src[1] - t_src[0] if len(t_src) > 1 else 0.01
        j = np.clip(np.round(times / dt).astype(int), 0, len(t_src) - 1)
        return f_src[j], c_src[j]

    cf01 = np.clip(conf_f / 0.6, 0, 1)
    cands = [(_cents(f0_f, gate & np.isfinite(f0_f) & (f0_f > 0) & (cf01 >= 0.25)), cf01, 0.65)]
    if use_rm:
        if progress:
            progress(0.4, "استخراج اللحن — RMVPE…")
        from .engine.pitch_rmvpe import Rmvpe
        tr, fr, cr = Rmvpe().track(y, sr)
        fr, cr = on_grid(tr, fr, cr)
        cands.append((_cents(fr, gate & np.isfinite(fr) & (cr > 0.03)), np.clip(cr, 0, 1), 0.6))
    if progress:
        progress(0.8, "استخراج اللحن — SwiftF0…")
    ts, fs, cs = SwiftF0().track(y, sr, FMIN, FMAX)
    fs, cs = on_grid(ts, fs, cs)
    cands.append((_cents(fs, gate & (cs >= 0.5) & (fs > 0)), cs, 0.85))

    C = np.stack([c for c, _, _ in cands])            # (k, n) سنت أو nan
    Q = np.stack([q for _, q, _ in cands])
    k = len(cands)
    out = np.full(n, np.nan)
    conf = np.zeros(n)
    # كل زوج متفق
    best_cnt = np.zeros(n, int)
    for i in range(k):
        close = np.abs(C - C[i]) < 60                  # (k, n) — nan بيطلع False
        cnt = close.sum(axis=0)
        with np.errstate(invalid="ignore"), __import__("warnings").catch_warnings():
            __import__("warnings").simplefilter("ignore", RuntimeWarning)
            val = np.nanmean(np.where(close, C, np.nan), axis=0)
        better = cnt > best_cnt
        out[better & (cnt >= 2)] = val[better & (cnt >= 2)]
        best_cnt = np.maximum(best_cnt, cnt)
    agree = best_cnt >= 2
    conf[agree] = np.nanmax(np.where(np.isfinite(C), Q, 0), axis=0)[agree]
    # خط اللحن حوالين كل frame (من النغمات المضمونة) — مرجع للأوكتاف
    ref = _local_median(out, agree, win=301)
    voiced_n = np.isfinite(C).sum(axis=0)
    # أوكتاف: محركين أو أكتر سامعين بس مختلفين أوكتاف → الأقرب للخط
    multi = ~agree & (voiced_n >= 2) & np.isfinite(ref)
    if multi.any():
        dist = np.abs(C - ref)
        dist = np.where(np.isfinite(dist), dist, np.inf)
        pick = np.argmin(dist, axis=0)
        val = C[pick, np.arange(n)]
        others_oct = np.zeros(n, bool)
        for i in range(k):
            d = np.abs(np.abs(C[i] - val) - 1200)
            others_oct |= np.isfinite(d) & (d < 90)
        ok = multi & others_oct
        out[ok] = val[ok]
        conf[ok] = 0.55
    # محرك واحد بس — بثقة عالية جدًا
    single = ~np.isfinite(out) & (voiced_n == 1)
    for i, (c, q, thr) in enumerate(cands):
        m = single & np.isfinite(c) & (q >= thr)
        out[m] = c[m]
        conf[m] = 0.7 * q[m]

    # تصحيح الأوكتاف: أي نغمة بعيدة عن خط اللحن حواليها بأكتر من 9 نص تون → أوكتاف صح
    # (القفزات الحقيقية الكبيرة دي نادرة جدًا في الغُنا)
    ok = np.isfinite(out)
    ref2 = _local_median(out, ok & (conf >= 0.5), win=301)
    dd = out - ref2
    far = ok & np.isfinite(ref2) & (np.abs(dd) > 900)
    out[far] -= 1200 * np.round(dd[far] / 1200)
    still = ok & np.isfinite(ref2) & (np.abs(out - ref2) > 1300)
    out[still] = np.nan

    f0 = 440.0 * 2 ** (out / 1200)
    conf = np.where(np.isfinite(f0), conf, 0.0)
    if progress:
        progress(1.0, "خلص استخراج اللحن")
    return PitchTrack(times=times, f0=_clean(f0, conf, 0.2), confidence=conf,
                      engine=names.replace(" ", ""))


def track(y: np.ndarray, sr: int, engine: str = "auto",
          progress: ProgressCB | None = None) -> PitchTrack:
    """auto = FCPE + SwiftF0 مع بعض (الأدق)، fcpe = FCPE لوحده، pyin = احتياطي من غير موديلات."""
    if engine in ("auto", "ensemble") and fcpe_available() and swift_available():
        return track_ensemble(y, sr, progress)
    if engine in ("auto", "fcpe", "ensemble", "crepe", "crepe-tiny") and fcpe_available():
        return track_fcpe(y, sr, progress)
    return track_pyin(y, sr, progress)
