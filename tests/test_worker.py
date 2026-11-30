"""التحليل في عملية منفصلة: النتيجة بترجع سليمة، والإلغاء شغال."""
import numpy as np
import pytest
import soundfile as sf

from maqam_app import worker
from maqam_app.maqam_db import MAQAM_BY_KEY
from maqam_app.pipeline import Settings
from synth import SR, maqam_melody, percussion


def _song(tmp_path):
    y = maqam_melody(MAQAM_BY_KEY["rast"].scale, 0, n_phrases=5)
    y = y + percussion("maqsum", 100, len(y) / SR)[: len(y)]
    f = tmp_path / "w.wav"
    sf.write(f, y, SR)
    return str(f)


def test_analysis_in_child_process(tmp_path):
    seen = []
    res = worker.run_analysis(_song(tmp_path), False, Settings(use_demucs=False),
                              progress=lambda f, m: seen.append(f))
    assert res.maqam.global_best.maqam.key == "rast"
    assert len(res.notes) > 10 and np.isfinite(res.tuning.offset_cents)
    assert seen and max(seen) > 0.5


def test_cancel_child_process(tmp_path):
    with pytest.raises(worker.Cancelled):
        worker.run_analysis(_song(tmp_path), False, Settings(use_demucs=False),
                            cancel=lambda: True)
