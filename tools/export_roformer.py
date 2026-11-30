"""تصدير موديل فصل الصوت MelBand RoFormer (Kim) لـ ONNX — أداة تطوير/بناء بس.

بنصدّر "قلب" الشبكة بس (من خصائص الطيف للماسك)، والـ STFT والتجميع بيتعملوا في numpy
جوه البرنامج (maqam_app/engine/separate_roformer.py) — زي FCPE.

الاستخدام: python -I tools/export_roformer.py <مجلد فيه الـ ckpt والـ yaml> <مجلد الناتج> [--int8]
محتاج: torch, einops, beartype, rotary-embedding-torch, librosa, audio-separator (للكود بس).
الأوزان بتتحمل بـ weights_only=True (من غير تنفيذ أي كود من الملف).
"""
import sys
from pathlib import Path

import numpy as np
import torch
import yaml
from torch import nn

NAME = "vocals_mel_band_roformer"


def load(src: Path):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from roformer.mel_band_roformer import MelBandRoformer

    cfg = yaml.safe_load((src / f"{NAME}.yaml").read_text().replace("!!python/tuple", ""))
    m = dict(cfg["model"])
    m["multi_stft_resolutions_window_sizes"] = tuple(m["multi_stft_resolutions_window_sizes"])
    model = MelBandRoformer(**m)
    sd = torch.load(src / f"{NAME}.ckpt", map_location="cpu", weights_only=True)
    sd = sd.get("state_dict", sd)
    r = model.load_state_dict(sd, strict=False)
    assert not r.missing_keys and not r.unexpected_keys, r
    return model.eval(), cfg


class Core(nn.Module):
    """x: (B, T, F*2) خصائص الطيف بعد اختيار الترددات → masks (B, T, F*2)."""

    def __init__(self, m):
        super().__init__()
        self.m = m

    def forward(self, x):
        from einops import pack, rearrange, unpack

        m = self.m
        x = m.band_split(x)
        for time_t, freq_t in m.layers:
            x = rearrange(x, "b t f d -> b f t d")
            x, ps = pack([x], "* t d")
            x = time_t(x)
            (x,) = unpack(x, ps, "* t d")
            x = rearrange(x, "b f t d -> b t f d")
            x, ps = pack([x], "* f d")
            x = freq_t(x)
            (x,) = unpack(x, ps, "* f d")
        return m.mask_estimators[0](x)


def main(src, out, int8=False):
    src, out = Path(src), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    model, cfg = load(src)
    a = cfg["audio"]
    chunk, hop = int(cfg["inference"]["chunk_size"]), int(a["hop_length"])
    frames = chunk // hop + 1
    fi = model.freq_indices.numpy().astype(np.int64)
    np.savez(out / f"{NAME}_meta.npz", freq_indices=fi,
             num_bands_per_freq=model.num_bands_per_freq.numpy().astype(np.int64),
             n_fft=a["n_fft"], hop=hop, chunk=chunk)
    core = Core(model).eval()
    x = torch.randn(1, frames, len(fi) * 2) * 0.1
    onnx_path = out / f"{NAME}.onnx"
    with torch.no_grad():
        ref = core(x).numpy()
        torch.onnx.export(core, (x,), str(onnx_path), input_names=["x"], output_names=["mask"],
                          dynamic_axes={"x": {0: "b"}, "mask": {0: "b"}}, opset_version=17,
                          dynamo=False)
    import onnxruntime as ort

    s = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
    got = s.run(None, {"x": x.numpy()})[0]
    print("onnx max abs diff", float(np.abs(got - ref).max()), "frames", frames, "F", len(fi))
    if int8:
        from onnxruntime.quantization import QuantType, quantize_dynamic

        q = out / f"{NAME}_int8.onnx"
        quantize_dynamic(str(onnx_path), str(q), weight_type=QuantType.QInt8)
        print("int8 written", q.stat().st_size // 2**20, "MB")
        onnx_path.unlink()          # البرنامج بيستخدم نسخة int8 بس (أصغر 4 مرات وأسرع على البروسيسور)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], "--int8" in sys.argv)
