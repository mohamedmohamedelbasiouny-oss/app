"""المرحلة 2: فصل الصوت — المطرب / الموسيقى / الإيقاع.

الأساس: موديل MelBand RoFormer (Kim) بصيغة ONNX — أدق موديل مجاني لفصل صوت المطرب
  (احتياطي/أسرع: MDX-Net Kim Vocal 2). شغالين على أي جهاز:
  كارت شاشة (NVIDIA / AMD / Intel عن طريق DirectML) لو موجود، أو البروسيسور.
  الموسيقى = الأغنية − صوت المطرب، فكل الآلات اللي تحت صوت المطرب بتفضل موجودة.
  الإيقاع = الجزء الإيقاعي (HPSS) من الموسيقى.
احتياطي: لو الموديل مش موجود، فصل HPSS + REPET-SIM من librosa (أقل دقة).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np

from . import paths
from .audio_io import AudioData, write_wav

ProgressCB = Callable[[float, str], None]

STEM_LABELS = {
    "mix": "الأغنية الأصلية",
    "vocals": "صوت المطرب",
    "instruments": "الآلات",
    "drums": "الإيقاع (طبلة ورق)",
    "lead_piano": "اللحن على البيانو",
    "lead_strings": "اللحن بالوتريات",
    "lead_accordion": "اللحن بالأكورديون",
    "band_strings": "الموسيقى بالوتريات",
}


@dataclass
class Stems:
    sr: int
    vocals: np.ndarray          # (ch, n)
    instruments: np.ndarray
    drums: np.ndarray
    method: str                 # "mdx" أو "hpss"
    device: str = "البروسيسور"
    files: dict[str, Path] = field(default_factory=dict)

    def mono(self, name: str) -> np.ndarray:
        a = getattr(self, name)
        return a.mean(axis=0) if a.ndim == 2 else a


def mdx_available() -> bool:
    try:
        import onnxruntime  # noqa: F401

        from . import paths
        return (paths.models_dir() / "Kim_Vocal_2.onnx").exists()
    except Exception:
        return False


def _percussive(y: np.ndarray, sr: int) -> np.ndarray:
    """الجزء الإيقاعي (طبلة/رق) من الموسيقى — HPSS سريع على كل قناة."""
    import librosa

    out = []
    for ch in range(y.shape[0]):
        S = librosa.stft(y[ch], n_fft=2048, hop_length=512)
        _, P = librosa.decompose.hpss(S, margin=(1.0, 2.0))
        out.append(librosa.istft(P, hop_length=512, length=y.shape[1]))
    return np.array(out, dtype=np.float32)


def roformer_available() -> bool:
    """فيه أي موديل RoFormer (FT2 Bleedless أو Kim)؟"""
    try:
        import onnxruntime  # noqa: F401

        from .engine.separate_roformer import best_single
        return best_single(paths.models_dir()) is not None
    except Exception:
        return False


def roformer_names(model: str = "best") -> list[str] | None:
    """الموديلات اللي هتشتغل: best = FT2 Bleedless (أو Kim)، max = FT2 + Revive 2 مع بعض."""
    from . import paths
    from .engine.separate_roformer import FT2, REVIVE, best_single, model_files

    d = paths.models_dir()
    if model == "max" and model_files(d, FT2) and model_files(d, REVIVE):
        return [FT2, REVIVE]
    one = best_single(d)
    return [one] if one else None


def variant_tag(model: str = "best") -> str:
    """بيدخل في اسم الكاش — عشان ما نستخدمش فصل قديم بموديل تاني."""
    if ai_method(model) != "roformer":
        return ""
    names = roformer_names(model) or []
    short = {"vocals_ft2_bleedless": "f", "vocals_revive2": "v"}
    return "".join(short.get(n, "k") for n in names)


def ai_method(model: str = "best") -> str | None:
    """الموديل اللي هيتستخدم فعلًا: roformer / mdx / None (مافيش موديل)."""
    if model != "fast" and roformer_available():
        return "roformer"
    if mdx_available():
        return "mdx"
    if roformer_available():
        return "roformer"
    return None


def separate_mdx(audio: AudioData, progress: ProgressCB | None = None,
                 cancel=None, model: str = "best") -> Stems:
    from . import paths
    from .engine.separate_mdx import MdxSeparator
    from .engine.separate_roformer import RoformerSeparator

    y = audio.y
    if audio.sr != 44100:
        import librosa

        y = librosa.resample(y, orig_sr=audio.sr, target_sr=44100)
    if y.shape[0] == 1:
        y = np.repeat(y, 2, axis=0)
    method = ai_method(model)
    sep = (RoformerSeparator(paths.models_dir(), names=roformer_names(model))
           if method == "roformer" else MdxSeparator(paths.models_dir()))
    if progress:
        progress(0.0, f"فصل صوت المطرب على {sep.device}…")
    vocals, instrumental = sep.separate(
        y[:2], lambda f, m: progress(0.92 * f, f"{m} ({sep.device})") if progress else None,
        cancel=cancel)
    if progress:
        progress(0.95, "فصل الإيقاع من الموسيقى…")
    drums = _percussive(instrumental, 44100)
    if progress:
        progress(1.0, "خلص فصل الصوت")
    st = Stems(sr=44100, vocals=vocals, instruments=instrumental, drums=drums, method=method)
    st.device = sep.device
    return st


def separate_hpss(audio: AudioData, progress: ProgressCB | None = None) -> Stems:
    """فصل احتياطي بدون ذكاء اصطناعي: HPSS للإيقاع، و REPET-SIM لصوت المطرب."""
    import librosa

    n_fft, hop = 2048, 512
    y_mono = audio.mono()
    if progress:
        progress(0.05, "فصل الإيقاع عن اللحن (HPSS)…")
    S_m = librosa.stft(y_mono, n_fft=n_fft, hop_length=hop)
    H_m, P_m = librosa.decompose.hpss(S_m, margin=(1.0, 2.0))
    mag = np.abs(H_m)
    mask_p = np.abs(P_m) / (np.abs(P_m) + mag + 1e-9)

    # REPET-SIM على أجزاء 30 ثانية (أسرع بكتير من الأغنية كلها مرة واحدة)
    block = int(librosa.time_to_frames(30.0, sr=audio.sr, hop_length=hop))
    mask_v = np.zeros_like(mag)
    n = mag.shape[1]
    for i, a in enumerate(range(0, n, block)):
        if progress:
            progress(0.2 + 0.7 * a / max(n, 1), "عزل صوت المطرب (REPET-SIM)…")
        m = mag[:, a:a + block]
        width = max(3, min(int(librosa.time_to_frames(2.0, sr=audio.sr, hop_length=hop)),
                           m.shape[1] // 2 - 1))
        try:
            filt = librosa.decompose.nn_filter(m, aggregate=np.median, metric="cosine",
                                               width=width)
        except Exception:
            filt = m
        filt = np.minimum(m, filt)
        mask_v[:, a:a + block] = librosa.util.softmask(m - filt, 10 * filt, power=2)

    chans_v, chans_h, chans_p = [], [], []
    for ch in range(audio.y.shape[0]):
        y = audio.y[ch]
        S = librosa.stft(y, n_fft=n_fft, hop_length=hop)
        P = S * mask_p
        H = S - P
        V = H * mask_v
        chans_v.append(librosa.istft(V, hop_length=hop, length=len(y)))
        chans_h.append(librosa.istft(H - V, hop_length=hop, length=len(y)))
        chans_p.append(librosa.istft(P, hop_length=hop, length=len(y)))
    if progress:
        progress(1.0, "خلص الفصل")
    return Stems(sr=audio.sr, vocals=np.array(chans_v, dtype=np.float32),
                 instruments=np.array(chans_h, dtype=np.float32),
                 drums=np.array(chans_p, dtype=np.float32), method="hpss")


def separate(audio: AudioData, use_ai: bool = True,
             progress: ProgressCB | None = None, cancel=None,
             model: str = "best") -> tuple[Stems, str | None]:
    """يرجع (المسارات، رسالة تحذير لو رجعنا للطريقة الاحتياطية)."""
    warning = None
    if use_ai and ai_method(model):
        try:
            return separate_mdx(audio, progress, cancel, model), None
        except InterruptedError:
            raise
        except Exception as e:
            warning = f"فصل الصوت بالذكاء الاصطناعي فشل ({e}) — استخدمت الفصل الاحتياطي."
    elif use_ai:
        warning = "موديل فصل الصوت مش موجود — استخدمت الفصل الاحتياطي (أقل دقة)."
    return separate_hpss(audio, progress), warning


def save_stems(stems: Stems, out_dir: Path) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {}
    for name in ("vocals", "instruments", "drums"):
        files[name] = write_wav(out_dir / f"{name}.wav", getattr(stems, name), stems.sr)
    stems.files = files
    return files
