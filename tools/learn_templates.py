"""تعلّم قوالب المقامات من تسجيلات حقيقية (بيانات MaqamNet العامة):
- Maqam-478: تتبع طبقة pYIN لتلاوات (ملفات .npy)
- تقاسيم عود: توزيعات الدرجات (ملفات .npz)

بنقرا الأرقام بس (allow_pickle=False) — من غير أي ملفات pickle.
لكل عائلة مقام: بنحاذي توزيع كل تسجيل على قراره المقدّر من القالب، ونجمّعهم في قالب
"حقيقي" بدقة 10 سنت. الناتج: maqam_app/data/learned_templates.npz

الاستخدام: python -I tools/learn_templates.py /path/to/maqamnet
"""
import csv
import glob
import sys
from pathlib import Path

import numpy as np
from scipy.ndimage import gaussian_filter1d

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import maqam_app.maqam_detect as md  # noqa: E402
from maqam_app.maqam_db import MAQAM_BY_KEY  # noqa: E402

FAM = {"ajam": "ajam", "bayat": "bayati", "bayati": "bayati", "hijaz": "hijaz", "kurd": "kurd",
       "nahawand": "nahawand", "rast": "rast", "saba": "saba", "seka": "sikah", "segah": "sikah",
       "sikah": "sikah"}
NB = md.NB


def hist_from_f0(f0):
    f0 = np.asarray(f0, dtype=float)
    f0 = f0[np.isfinite(f0) & (f0 > 40)]
    if f0.size < 200:
        return None
    return md.fine_histogram(1200 * np.log2(f0 / 440.0))


def hist_from_oud240(h240):
    out = np.zeros(NB)
    for j, v in enumerate(np.asarray(h240, dtype=float)):
        c = (5 * j + 900) % 1200          # مرجع 110 هرتز = لا
        out[int(round(c / 10)) % NB] += v
    out = gaussian_filter1d(out, 0.8, mode="wrap")
    return out / out.sum() if out.sum() > 0 else None


def load(base):
    base = Path(base)
    recs = []
    for f in sorted(glob.glob(str(base / "data/maqam478/pitch_cache/*.npy"))):
        fam = FAM.get(Path(f).name.split("_")[0].lower())
        if not fam:
            continue
        h = hist_from_f0(np.load(f, allow_pickle=False))
        if h is not None:
            recs.append(("m478", fam, h))
    for f in sorted(glob.glob(str(base / "data/arabic_oud/histograms/*.npz"))):
        fam = FAM.get(Path(f).name.split("--")[0].lower())
        if not fam:
            continue
        with np.load(f, allow_pickle=False) as z:
            h = hist_from_oud240(z["pc_hist_240"])
        if h is not None:
            recs.append(("oud", fam, h))
    return recs


def learn(recs, iters=4):
    fams = sorted({r[1] for r in recs})
    T = {f: md.maqam_template(MAQAM_BY_KEY[f])[0] for f in fams}
    for it in range(iters):
        acc = {f: np.zeros(NB) for f in fams}
        cnt = {f: 0 for f in fams}
        for src, fam, h in recs:
            b = int(np.argmax([h @ np.roll(T[fam], k) for k in range(NB)]))
            acc[fam] += np.roll(h, -b)
            cnt[fam] += 1
        for f in fams:
            t = gaussian_filter1d(acc[f] / max(cnt[f], 1), 0.6, mode="wrap")
            T[f] = t / np.linalg.norm(t)
        print("iter", it, cnt)
    return T


if __name__ == "__main__":
    recs = load(sys.argv[1])
    print("recordings:", len(recs), {s: sum(1 for r in recs if r[0] == s) for s in ("m478", "oud")})
    T = learn(recs)
    out = ROOT / "maqam_app" / "data"
    out.mkdir(exist_ok=True)
    np.savez(out / "learned_templates.npz", **T)
    for f, t in T.items():
        pk = [int(i * 10) for i in range(NB)
              if t[i] == t[[(i - 2) % NB, (i - 1) % NB, i, (i + 1) % NB, (i + 2) % NB]].max() and t[i] > 0.04]
        print(f, "peaks (cents above tonic):", pk)
