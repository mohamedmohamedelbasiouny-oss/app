"""تبطيء/تسريع الصوت من غير ما الطبقة تتغير (للتمرين) — بـ ffmpeg.

الأحسن: فلتر rubberband (نفس المكتبة اللي في برامج الصوت الاحترافية) — ولو مش موجود: atempo.
الناتج بيتحفظ في الكاش، فكل سرعة بتتعمل مرة واحدة بس لكل مسار.
"""
from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path

from . import paths

_filters: dict[str, bool] = {}
_lock = threading.Lock()


def _flags(low: bool = False) -> int:
    # CREATE_NO_WINDOW (+ BELOW_NORMAL_PRIORITY_CLASS للنسخة العالية الجودة اللي بتتعمل في الخلفية)
    if sys.platform != "win32":
        return 0
    return 0x08000000 | (0x00004000 if low else 0)


def _nice():
    import os
    try:
        os.nice(10)
    except Exception:
        pass


def has_filter(name: str) -> bool:
    with _lock:
        if name not in _filters:
            ff = paths.ffmpeg_exe()
            ok = False
            if ff:
                try:
                    r = subprocess.run([ff, "-hide_banner", "-filters"], capture_output=True,
                                       text=True, timeout=20, creationflags=_flags())
                    ok = any(line.split()[1:2] == [name] for line in r.stdout.splitlines()
                             if len(line.split()) > 1)
                except Exception:
                    ok = False
            _filters[name] = ok
        return _filters[name]


def _atempo_chain(rate: float) -> str:
    # atempo بيقبل من 0.5 لـ 100 في المرة الواحدة
    parts = []
    while rate < 0.5:
        parts.append("atempo=0.5")
        rate /= 0.5
    parts.append(f"atempo={rate:.4f}")
    return ",".join(parts)


def stretch_file(src: Path, out: Path, rate: float, hq: bool = True) -> Path:
    """hq: rubberband (أنضف بس أبطأ ~12 ث للمسار) — ولو False: atempo (أقل من ثانية)."""
    ff = paths.ffmpeg_exe()
    if not ff:
        raise RuntimeError("ffmpeg مش موجود")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + f".{threading.get_ident()}.tmp.wav")
    filters = []
    if hq and has_filter("rubberband"):
        # transients=mixed + window=standard: أنضف للغُنا والآلات اللحنية
        filters.append(f"rubberband=tempo={rate:.4f}:pitchq=quality:transients=mixed")
    filters.append(_atempo_chain(rate))
    last = None
    for flt in filters:
        r = subprocess.run([ff, "-y", "-nostdin", "-loglevel", "error", "-i", str(src),
                            "-af", flt, "-c:a", "pcm_s16le", str(tmp)],
                           capture_output=True, creationflags=_flags(low=hq),
                           preexec_fn=_nice if (hq and sys.platform != "win32") else None)
        if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 1000:
            tmp.replace(out)
            return out
        last = r.stderr.decode("utf-8", "ignore")[-300:]
    tmp.unlink(missing_ok=True)
    raise RuntimeError(f"مقدرتش أغير السرعة: {last}")
