"""تصدير موديلات فصل الصوت RoFormer (MelBand أو BS) لـ ONNX — أداة تطوير/بناء بس.

بنصدّر "قلب" الشبكة بس (من خصائص الطيف للماسك)، والـ STFT والتجميع بيتعملوا في numpy
جوه البرنامج (maqam_app/engine/separate_roformer.py) — زي FCPE.
الاتنين بيتعاملوا بنفس الشكل: BS-RoFormer = MelBand بس كل تردد في باند واحد بالترتيب.

الاستخدام:
  python -I tools/export_roformer.py <ckpt> <yaml> <مجلد الناتج> <الاسم> [--arch mel|bs] [--int8]
محتاج: torch, einops, beartype, rotary-embedding-torch, librosa, onnx, onnxruntime.
الأوزان بتتحمل بـ weights_only=True (من غير تنفيذ أي كود من الملف).
"""
import sys
from pathlib import Path

import numpy as np
import torch
import yaml
from torch import nn


def load(ckpt: Path, cfg_path: Path, arch: str):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    cfg = yaml.safe_load(cfg_path.read_text().replace("!!python/tuple", ""))
    m = dict(cfg["model"])
    for k in ("multi_stft_resolutions_window_sizes", "freqs_per_bands"):
        if k in m:
            m[k] = tuple(m[k])
    if arch == "bs":
        from roformer.bs_roformer import BSRoformer as Net
    else:
        from roformer.mel_band_roformer import MelBandRoformer as Net
    model = Net(**m)
    sd = torch.load(ckpt, map_location="cpu", weights_only=True)
    sd = sd.get("state_dict", sd)
    r = model.load_state_dict(sd, strict=False)
    assert not r.missing_keys and not r.unexpected_keys, r
    return model.eval(), cfg


class Core(nn.Module):
    """x: (B, T, F*2) خصائص الطيف بعد اختيار الترددات → masks (B, T, F*2)."""

    def __init__(self, m, arch):
        super().__init__()
        self.m, self.arch = m, arch

    def forward(self, x):
        from einops import pack, rearrange, unpack

        m = self.m
        x = m.band_split(x)
        for block in m.layers:
            if len(block) == 3:                    # BS: فيه linear transformer قبلهم
                lin, time_t, freq_t = block
                x, ps = pack([x], "b * d")
                x = lin(x)
                (x,) = unpack(x, ps, "b * d")
            else:
                time_t, freq_t = block
            x = rearrange(x, "b t f d -> b f t d")
            x, ps = pack([x], "* t d")
            x = time_t(x)
            (x,) = unpack(x, ps, "* t d")
            x = rearrange(x, "b f t d -> b t f d")
            x, ps = pack([x], "* f d")
            x = freq_t(x)
            (x,) = unpack(x, ps, "* f d")
        if self.arch == "bs":
            x = m.final_norm(x)
        return m.mask_estimators[0](x)


def freq_layout(model, arch, n_freq, channels):
    """أي تردد بيدخل أنهي مكان في الشبكة (MelBand: باندات متداخلة، BS: كله بالترتيب)."""
    if arch == "bs":
        fi = np.arange(n_freq * channels, dtype=np.int64)     # (f s) بالترتيب
        nb = np.ones(n_freq, dtype=np.int64)
        return fi, nb
    return (model.freq_indices.numpy().astype(np.int64),
            model.num_bands_per_freq.numpy().astype(np.int64))


def main(ckpt, cfg_path, out, name, arch="mel", int8=False):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    model, cfg = load(Path(ckpt), Path(cfg_path), arch)
    a = cfg["audio"]
    chunk = int(cfg.get("inference", {}).get("chunk_size") or a["chunk_size"])
    hop, n_fft = int(a["hop_length"]), int(a["n_fft"])
    frames = chunk // hop + 1
    fi, nb = freq_layout(model, arch, n_fft // 2 + 1, 2)
    np.savez(out / f"{name}_meta.npz", freq_indices=fi, num_bands_per_freq=nb,
             n_fft=n_fft, hop=hop, chunk=chunk)
    core = Core(model, arch).eval()
    x = torch.randn(1, frames, len(fi) * 2) * 0.1
    onnx_path = out / f"{name}.onnx"
    with torch.no_grad():
        ref = core(x).numpy()
        torch.onnx.export(core, (x,), str(onnx_path), input_names=["x"], output_names=["mask"],
                          dynamic_axes={"x": {0: "b"}, "mask": {0: "b"}}, opset_version=17,
                          dynamo=False)
    import onnxruntime as ort

    s = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    got = s.run(None, {"x": x.numpy()})[0]
    diff = float(np.abs(got - ref).max())
    print(name, "onnx max abs diff", diff, "frames", frames, "F", len(fi))
    assert diff < 1e-2, diff
    if int8:
        from onnxruntime.quantization import QuantType, quantize_dynamic

        q = out / f"{name}_int8.onnx"
        quantize_dynamic(str(onnx_path), str(q), weight_type=QuantType.QInt8)
        print("int8 written", q.stat().st_size // 2**20, "MB")
        onnx_path.unlink()          # البرنامج بيستخدم نسخة int8 (أسرع مرتين، والفرق في الجودة ~33 dB SNR)


if __name__ == "__main__":
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    arch = "bs" if "--arch=bs" in sys.argv or ("--arch" in sys.argv and
                                                sys.argv[sys.argv.index("--arch") + 1] == "bs") else "mel"
    args = [x for x in args if x not in ("mel", "bs")]
    main(args[0], args[1], args[2], args[3], arch, "--int8" in sys.argv)
