"""ضبط أوزان كشف المقام على أغاني حقيقية معروف مقامها.

الاستخدام: python tools/tune_maqam.py <مجلد فيه labels.json وملفات .pkl من التحليل>
"""
import itertools
import json
import pickle
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import maqam_app.maqam_detect as md  # noqa: E402
from maqam_app.notes import hz_to_cents  # noqa: E402
from maqam_app.transcribe import transcribe  # noqa: E402


def load(D):
    labels = {L["id"]: L for L in json.load(open(Path(D) / "labels.json"))}
    data = []
    for pid, L in labels.items():
        p = Path(D) / f"{pid}.pkl"
        if not p.exists():
            continue
        d = pickle.load(open(p, "rb"))
        raw = hz_to_cents(d["f0"])
        notes_raw = transcribe(d["times"], raw, d["conf"])
        data.append((pid, L, d, raw, notes_raw))
    return data


def evaluate(data, verbose=False):
    top1 = top3 = 0
    rows = []
    for pid, L, d, raw, notes_raw in data:
        off, mk, _ = md.joint_tuning_offset(raw, d["conf"], notes_raw, 0.0)
        cents = raw - off
        notes = transcribe(d["times"], cents, d["conf"])
        rank = md.rank_maqamat(md.fine_histogram(cents, d["conf"]), md.tonic_evidence(notes))
        keys = []
        for c in rank:
            if c.maqam.key not in keys:
                keys.append(c.maqam.key)
        ok1 = keys[0] == L["maqam"]
        ok3 = L["maqam"] in keys[:3]
        top1 += ok1
        top3 += ok3
        rows.append((pid, L["maqam"], keys[:3], rank[0].tonic, round(off, 1)))
    if verbose:
        for r in rows:
            print(("OK " if r[1] == r[2][0] else "-- ") + f"{r[0]:15s} {r[1]:9s} -> {r[2]} tonic={r[3]} off={r[4]}")
    return top1, top3


def main(D):
    data = load(D)
    print("recordings:", len(data))
    base = dict(md.PARAMS), md.NEUTRAL_SHIFT
    print("current:", evaluate(data, verbose=True))
    grid = {
        "NEUTRAL_SHIFT": [-15.0, -8.0, 0.0, 10.0, 20.0],
        "tonic_w": [0.3, 0.45, 0.65],
        "out_penalty": [0.6, 0.9, 1.3],
        "quarter_tonic_pen": [0.0, 0.05, 0.1],
    }
    best = None
    for vals in itertools.product(*grid.values()):
        cfg = dict(zip(grid.keys(), vals))
        md.NEUTRAL_SHIFT = cfg["NEUTRAL_SHIFT"]
        md.PARAMS.update({k: v for k, v in cfg.items() if k != "NEUTRAL_SHIFT"})
        md._TPL_CACHE.clear()
        t1, t3 = evaluate(data)
        key = (t1, t3)
        if best is None or key > best[0]:
            best = (key, cfg)
            print("better:", key, cfg, flush=True)
    md.PARAMS.update(base[0])
    md.NEUTRAL_SHIFT = base[1]
    print("BEST", best)


if __name__ == "__main__":
    main(sys.argv[1])
