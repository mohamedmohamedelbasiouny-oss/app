"""تجهيز الملفات اللي بتتحط جوه البرنامج قبل PyInstaller:
- موديلات فصل الصوت RoFormer (int8 ONNX، من packaging/models_rof — بتتعمل بـ
  tools/export_roformer.py في GitHub Actions): Kim FT2 Bleedless (الأساسي) + Revive 2 (أقصى دقة)
- موديل التقاط النغمة RMVPE (ONNX، tools/export_rmvpe.py)
- الموديل الأسرع Kim_Vocal_2.onnx (MDX-Net) في packaging/models
- موديل اللحن FCPE (ONNX، متحوّل من torchfcpe ومحفوظ في packaging/models_src)
- ffmpeg و deno في packaging/bin
"""
from __future__ import annotations

import shutil
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
UVR = "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/"
SEPARATION_MODELS = ["Kim_Vocal_2.onnx"]


def main() -> None:
    models = HERE / "models"
    models.mkdir(exist_ok=True)
    for name in SEPARATION_MODELS:
        dest = models / name
        if not dest.exists() or dest.stat().st_size < 1_000_000:
            print("downloading", name)
            urllib.request.urlretrieve(UVR + name, dest)
        print(name, dest.stat().st_size // 1_000_000, "MB")
    rof = HERE / "models_rof"
    if rof.is_dir():
        for f in rof.iterdir():
            shutil.copy2(f, models / f.name)
            print("copied", f.name, f.stat().st_size // 1_000_000, "MB")
    for f in (HERE / "models_src").iterdir():
        shutil.copy2(f, models / f.name)
        print("copied", f.name)

    # تأكيد إن الموديلات بتشتغل
    sys.path.insert(0, str(HERE.parent))
    import numpy as np
    from maqam_app.engine.pitch_fcpe import FcpePitch
    from maqam_app.engine.separate_mdx import MdxSeparator, available_providers

    print("providers:", available_providers())
    t, f0, c = FcpePitch(models).track(np.sin(2 * np.pi * 220 * np.arange(16000) / 16000), 16000)
    print("fcpe ok, median f0:", float(np.nanmedian(f0)))
    v, i = MdxSeparator(models).separate(np.zeros((2, 44100 * 3), np.float32))
    print("mdx ok", v.shape)
    from maqam_app.engine.separate_roformer import FT2, REVIVE, RoformerSeparator, model_files

    for name in (FT2, REVIVE):
        if model_files(models, name) is None:
            raise SystemExit(f"RoFormer model missing: {name} (packaging/models_rof)")
    noise = (0.1 * np.random.default_rng(0).standard_normal((2, 44100 * 3))).astype(np.float32)
    v, i = RoformerSeparator(models, names=[FT2, REVIVE]).separate(noise)
    print("roformer ensemble ok", v.shape)
    from maqam_app.engine import pitch_rmvpe

    if not pitch_rmvpe.available():
        raise SystemExit("RMVPE model missing (packaging/models_rof/rmvpe.onnx)")
    t, f0, c = pitch_rmvpe.Rmvpe().track(np.sin(2 * np.pi * 220 * np.arange(32000) / 16000), 16000)
    print("rmvpe ok, median f0:", float(np.nanmedian(f0)))

    bindir = HERE / "bin"
    bindir.mkdir(exist_ok=True)
    import imageio_ffmpeg

    ff = Path(imageio_ffmpeg.get_ffmpeg_exe())
    shutil.copy2(ff, bindir / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"))
    print("ffmpeg:", ff)
    import deno

    dn = Path(deno.find_deno_bin())
    shutil.copy2(dn, bindir / ("deno.exe" if sys.platform == "win32" else "deno"))
    print("deno:", dn)


if __name__ == "__main__":
    main()
