"""تصدير موديل التقاط النغمة RMVPE لـ ONNX — أداة تطوير/بناء بس.

الأوزان: model.pt من https://github.com/yxlllc/RMVPE/releases/download/230917/rmvpe.zip
(بتتحمّل بـ weights_only=True — من غير تنفيذ أي كود من الملف). الشبكة: tools/rmvpe (RVC، MIT).
الدخل: log-mel (1, 128, T) و T مضاعف 32 — الخرج: salience (1, T, 360).

الاستخدام: python -I tools/export_rmvpe.py <model.pt> <مجلد الناتج>
"""
import sys
from pathlib import Path

import numpy as np
import torch


def main(src, out):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from rmvpe.rmvpe_model import E2E

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    ck = torch.load(src, map_location="cpu", weights_only=True)
    sd = ck.get("model", ck)
    sd = {k: v for k, v in sd.items() if not k.startswith("unet.tf.")}   # مش مستخدمة في الشبكة
    model = E2E(4, 1, (2, 2))
    r = model.load_state_dict(sd, strict=False)
    assert not r.missing_keys and not r.unexpected_keys, r
    model.eval()
    x = torch.randn(1, 128, 320) * 2 - 6
    p = out / "rmvpe.onnx"
    with torch.no_grad():
        ref = model(x).numpy()
        torch.onnx.export(model, (x,), str(p), input_names=["mel"], output_names=["hidden"],
                          dynamic_axes={"mel": {2: "t"}, "hidden": {1: "t"}}, opset_version=17,
                          dynamo=False)
    import onnxruntime as ort

    s = ort.InferenceSession(str(p), providers=["CPUExecutionProvider"])
    got = s.run(None, {"mel": x.numpy()})[0]
    diff = float(np.abs(got - ref).max())
    print("rmvpe onnx max abs diff", diff, p.stat().st_size // 2**20, "MB")
    assert diff < 1e-3, diff
    # نجرب طول تاني (الطول متغير)
    x2 = torch.randn(1, 128, 96) * 2 - 6
    with torch.no_grad():
        d2 = float(np.abs(s.run(None, {"mel": x2.numpy()})[0] - model(x2).numpy()).max())
    assert d2 < 1e-3, d2


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
