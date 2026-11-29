"""المراحل 5 و 6 و 7: القرار، المقام، والتحويلات بين المقامات.

الطريقة:
1. توزيع النوتات على 24 درجة (pitch histogram) لكل مقطع زمني.
2. احتمال القرار لكل درجة: النوتات اللي الجمل بتقفل عليها + المدة + المنطقة الواطية.
3. لكل مقام ولكل قرار محتمل: مقارنة الأجناس (الجنس الأساسي أهم) بالتوزيع،
   وعقاب على النوتات اللي برة السلم.
4. تقسيم الأغنية لمقاطع وتحديد المقام في كل مقطع، مع Viterbi عشان
   ما يقلبش كل شوية من غير سبب (التحويلات الحقيقية بس هي اللي تظهر).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .maqam_db import AJNAS, MAQAMAT, Maqam, maqam_color
from .notes import tonic_label, pc_label
from .transcribe import NoteEvent, pitch_class_histogram


@dataclass
class MaqamCandidate:
    maqam: Maqam
    tonic: int              # 0..23
    score: float
    fit: float              # نسبة النوتات اللي جوه السلم
    probability: float = 0.0

    @property
    def name(self) -> str:
        return self.maqam.name_ar

    @property
    def tonic_text(self) -> str:
        return tonic_label(self.tonic)

    @property
    def color(self) -> str:
        return maqam_color(self.maqam.key)

    @property
    def display_name(self) -> str:
        """اسم المقام، ولو متصوّر على قرار غير التقليدي بنقول عليه."""
        from .maqam_db import TRANSPOSED_NAMES
        from .notes import tonic_label as _tl

        special = TRANSPOSED_NAMES.get((self.maqam.key, self.tonic))
        if special:
            return special
        if self.tonic == self.maqam.default_tonic:
            return self.maqam.name_ar
        return f"{self.maqam.name_ar} على {_tl(self.tonic).split(' = ')[0]}"

    def title(self) -> str:
        return f"{self.display_name} — القرار: {tonic_label(self.tonic)}"

    def ajnas_desc(self) -> list[str]:
        out = []
        for jk, off in self.maqam.ajnas:
            j = AJNAS[jk]
            root = (self.tonic + off) % 24
            out.append(f"جنس {j.name_ar} {j.kind} على {pc_label(root)}")
        return out

    def scale_pcs(self) -> list[int]:
        return [(self.tonic + s) % 24 for s in self.maqam.scale]


@dataclass
class Section:
    start: float
    end: float
    candidate: MaqamCandidate
    alternatives: list[MaqamCandidate] = field(default_factory=list)

    @property
    def duration(self) -> float:
        return self.end - self.start


@dataclass
class MaqamResult:
    global_best: MaqamCandidate
    ranking: list[MaqamCandidate]
    sections: list[Section]
    histogram: np.ndarray
    tonic_probs: np.ndarray


# ---------------------------------------------------------------- القرار

def tonic_evidence(notes: list[NoteEvent], phrase_gap: float = 0.25) -> np.ndarray:
    """احتمال إن كل درجة (0..23) تكون القرار."""
    end_w = np.zeros(24)
    dur_w = np.zeros(24)
    low_w = np.zeros(24)
    clear = [n for n in notes if n.confidence >= 0.35]
    if not clear:
        return np.full(24, 1 / 24)
    lows = np.array([n.cents for n in clear])
    lo_thr = np.percentile(lows, 35)
    for i, n in enumerate(clear):
        pc = n.pc24
        d = min(n.duration, 1.5) * n.confidence
        dur_w[pc] += d
        nxt = clear[i + 1] if i + 1 < len(clear) else None
        is_end = nxt is None or (nxt.start - n.end) >= phrase_gap
        if is_end:
            end_w[pc] += max(d, 0.15) * (2.5 if nxt is None else 1.0)
        if n.cents <= lo_thr:
            low_w[pc] += d

    def norm(v):
        s = v.sum()
        return v / s if s > 0 else np.full(24, 1 / 24)

    t = 0.55 * norm(end_w) + 0.30 * norm(dur_w) + 0.15 * norm(low_w)
    return norm(t)


# ---------------------------------------------------------------- مقارنة المقامات

# ---------------- قوالب "ناعمة" بدقة 10 سنت (مبنية على البحث) ----------------
# - الدرجات مش نقط على شبكة ثابتة: كل درجة "جرس" (Gaussian) حوالين مكانها.
# - التلوين المصري: الدرجات الربع تون (السيكا، الأوج، ثانية البياتي...) أوطى شوية من
#   النص بالظبط (مثلاً ثالثة الراست ≈ 342–345 سنت بدل 350، وثانية البياتي ≈ 140).
# - الجنس الأساسي والقرار والغماز ليهم وزن أكبر.
BIN_C = 10                      # سنت لكل خانة
NB = 1200 // BIN_C              # 120 خانة في الأوكتاف
NEUTRAL_SHIFT = -10.0           # كام سنت الربع تون المصري أوطى من النص بالظبط (اتقاس: ثالثة الراست ≈ 340)
# أوزان المقارنة — متظبطة على أغاني مصرية حقيقية (شوف tools/tune_maqam.py)
PARAMS = {
    "out_penalty": 0.6,      # عقاب النوتات اللي برة السلم
    "tonic_w": 0.3,          # وزن دليل القرار (نهايات الجمل/المدة/الواطي)
    "prior_w": 1.0,          # وزن شهرة المقام
    "alt_w": 0.2,            # وزن الدرجات البديلة
    "quarter_tonic_pen": 0.0,  # عقاب تفسير الأغنية كمقام قراره ربع تون (سيكاه/هزام/عراق)
    "sigma_n": 16.0,         # عرض الدرجة العادية (سنت)
    "sigma_q": 22.0,         # عرض الدرجة الربع تون (سنت)
}
_TPL_CACHE: dict[str, tuple[np.ndarray, np.ndarray]] = {}


def _circ_gauss(center_c: float, sigma_c: float) -> np.ndarray:
    pos = np.arange(NB) * BIN_C
    d = (pos - center_c + 600) % 1200 - 600
    return np.exp(-0.5 * (d / sigma_c) ** 2)


LEARNED_W = 0.15                # نسبة القالب المتعلّم (0.4 بوّظ البياتي الصناعي، و0 بوّظ الحسيني؛ الدقة على الأغاني مش بتتغير)
_LEARNED: dict[str, np.ndarray] | None = None


def learned_templates() -> dict[str, np.ndarray]:
    """قوالب العائلات المتعلّمة من 574 تسجيل عربي حقيقي (tools/learn_templates.py)."""
    global _LEARNED
    if _LEARNED is None:
        from pathlib import Path
        f = Path(__file__).resolve().parent / "data" / "learned_templates.npz"
        _LEARNED = {}
        if f.exists():
            with np.load(f, allow_pickle=False) as z:
                _LEARNED = {k: z[k].astype(float) for k in z.files}
    return _LEARNED


def maqam_template(m: Maqam) -> tuple[np.ndarray, np.ndarray]:
    """(القالب، قناع "جوه السلم") — نسبة للقرار عند الخانة 0.
    القالب = خليط من القالب المتعلّم لعائلة المقام (تلوين وأوزان حقيقية) والقالب النظري
    للمقام نفسه (عشان نفرّق بين مقامات نفس العائلة، زي البياتي والحسيني والشوري)."""
    if m.key in _TPL_CACHE:
        return _TPL_CACHE[m.key]
    tpl, inside = _theory_template(m)
    # القالب المتعلّم بيوصف العائلة الأساسية بس (راست، بياتي، صبا...)؛ الفروع (سوزناك، حسيني،
    # صبا زمزم...) بتفضل نظري عشان الفرق بينها وبين الأصل يفضل واضح
    fam = learned_templates().get(m.family) if m.key == m.family else None
    if fam is not None and LEARNED_W > 0:
        mix = LEARNED_W * fam / (np.linalg.norm(fam) + 1e-12) + (1 - LEARNED_W) * tpl
        tpl = mix / (np.linalg.norm(mix) + 1e-12)
    _TPL_CACHE[m.key] = (tpl, inside)
    return tpl, inside


def _theory_template(m: Maqam) -> tuple[np.ndarray, np.ndarray]:
    lower = {s % 24 for s in m.lower_notes()}
    gh = m.ghammaz_pos() % 24
    tpl = np.zeros(NB)
    inside = np.zeros(NB)
    degs = [(d % 24, 1.0) for d in m.scale] + [(a % 24, PARAMS["alt_w"]) for a in m.alternates]
    for d, base_w in degs:
        neutral = d % 2 == 1
        c = d * 50.0 + (NEUTRAL_SHIFT if neutral else 0.0)
        w = base_w
        if d == 0:
            w *= 1.6
        elif d in lower:
            w *= 1.25
        if d == gh:
            w *= 1.2
        tpl += w * _circ_gauss(c, PARAMS["sigma_q"] if neutral else PARAMS["sigma_n"])
        inside = np.maximum(inside, _circ_gauss(c, 30.0))
    tpl /= np.linalg.norm(tpl) + 1e-12
    return tpl, inside


def fine_histogram(cents: np.ndarray, weights: np.ndarray | None = None) -> np.ndarray:
    """توزيع الدرجات بدقة 10 سنت (120 خانة) — الخانة 0 = دو، ومنعّم."""
    from scipy.ndimage import gaussian_filter1d

    finite = np.isfinite(cents)
    c = cents[finite]
    h = np.zeros(NB)
    if c.size == 0:
        return h
    w = np.ones_like(c) if weights is None else np.asarray(weights, dtype=float)[finite]
    pos = np.mod((c + 900.0) / BIN_C, NB)
    lo = np.floor(pos).astype(int) % NB
    fr = pos - np.floor(pos)
    np.add.at(h, lo, w * (1 - fr))
    np.add.at(h, (lo + 1) % NB, w * fr)
    h = gaussian_filter1d(h, 0.8, mode="wrap")
    s = h.sum()
    return h / s if s > 0 else h


def fine_to_24(hf: np.ndarray) -> np.ndarray:
    """تجميع الـ 120 خانة لـ 24 درجة (لكل درجة ±25 سنت حواليها)."""
    out = np.zeros(24)
    for k in range(24):
        idx = (np.arange(-2, 3) + k * 5) % NB
        out[k] = hf[idx].sum()
    s = out.sum()
    return out / s if s > 0 else out


def _score(m: Maqam, tonic: int, hf: np.ndarray, tonic_rel: np.ndarray) -> tuple[float, float]:
    """tonic: درجة ربع تون (0..23)، hf: توزيع 120 خانة."""
    tpl, inside = maqam_template(m)
    shift = (tonic * 5) % NB
    T = np.roll(tpl, shift)
    I = np.roll(inside, shift)
    cos = float(hf @ T / (np.linalg.norm(hf) + 1e-12))
    fit = float((hf * I).sum())
    out = max(0.0, 1.0 - fit)
    score = (cos - PARAMS["out_penalty"] * out + PARAMS["tonic_w"] * float(tonic_rel[tonic % 24])
             + PARAMS["prior_w"] * m.prior)
    return score, fit


def rank_maqamat(h: np.ndarray, tonic_probs: np.ndarray,
                 tonic_candidates: int = 8) -> list[MaqamCandidate]:
    tonic_rel = tonic_probs / (tonic_probs.max() + 1e-12)
    h24 = fine_to_24(h) if len(h) == NB else h
    # بنجرب القرارات الأكتر احتمالاً بس (أسرع وأدق)
    tonics = set(np.argsort(tonic_probs)[::-1][:tonic_candidates].tolist())
    tonics |= set(np.argsort(h24)[::-1][:6].tolist())
    cands = []
    for m in MAQAMAT:
        for t in tonics:
            if h24[t] < 0.01:
                continue
            s, fit = _score(m, t, h, tonic_rel)
            cands.append(MaqamCandidate(m, int(t), s, fit))
    if not cands:
        m = MAQAMAT[0]
        return [MaqamCandidate(m, m.default_tonic, 0.0, 0.0, 1.0)]
    cands.sort(key=lambda c: c.score, reverse=True)
    scores = np.array([c.score for c in cands])
    p = np.exp((scores - scores.max()) / 0.04)
    p /= p.sum()
    for c, pi in zip(cands, p):
        c.probability = float(pi)
    return cands


# ---------------------------------------------------------------- المقاطع والتحويلات

def _window_hist(times, cents, conf, t0, t1):
    m = (times >= t0) & (times < t1)
    return fine_histogram(cents[m], conf[m]), int(np.isfinite(cents[m]).sum())


def detect(times: np.ndarray, cents: np.ndarray, conf: np.ndarray,
           notes: list[NoteEvent], duration: float,
           window: float = 16.0, hop: float = 4.0,
           switch_penalty: float = 0.35) -> MaqamResult:
    h_global = fine_histogram(cents, conf)
    t_global = tonic_evidence(notes)
    ranking = rank_maqamat(h_global, t_global)
    best = ranking[0]

    # نوافذ زمنية متداخلة
    starts = np.arange(0.0, max(duration - window * 0.5, 0.0) + 1e-9, hop)
    if len(starts) == 0:
        starts = np.array([0.0])
    win_data = []
    for s in starts:
        e = min(s + window, duration)
        h, n_voiced = _window_hist(times, cents, conf, s, e)
        win_notes = [n for n in notes if s <= n.start < e]
        win_data.append((s, e, h, n_voiced, win_notes))

    # الحالات المرشحة = أحسن 4 في كل نافذة + أحسن 6 على مستوى الأغنية
    state_keys: dict[tuple[str, int], MaqamCandidate] = {}
    for c in ranking[:6]:
        state_keys[(c.maqam.key, c.tonic)] = c
    win_rank = []
    min_frames = 0.8 / max(float(times[1] - times[0]), 1e-3) if len(times) > 1 else 50
    for (s, e, h, nv, wn) in win_data:
        if nv < min_frames:
            win_rank.append(None)
            continue
        # بنخلط شوية من التوزيع العام عشان النوافذ القصيرة ما تتلخبطش
        hw = 0.8 * h + 0.2 * h_global
        tw = 0.75 * tonic_evidence(wn) + 0.25 * t_global
        r = rank_maqamat(hw, tw)
        win_rank.append(r)
        for c in r[:4]:
            state_keys.setdefault((c.maqam.key, c.tonic), c)

    states = list(state_keys.keys())
    S, W = len(states), len(win_data)
    if W == 0 or S == 0:
        return MaqamResult(best, ranking, [Section(0.0, duration, best, ranking[1:4])],
                           fine_to_24(h_global), t_global)

    from .maqam_db import MAQAM_BY_KEY

    emis = np.zeros((W, S))
    for w, (s, e, h, nv, wn) in enumerate(win_data):
        if win_rank[w] is None:
            continue  # نافذة صامتة: كل الحالات متساوية
        hw = 0.8 * h + 0.2 * h_global
        tw = 0.75 * tonic_evidence(wn) + 0.25 * t_global
        trel = tw / (tw.max() + 1e-12)
        for k, (mk, t) in enumerate(states):
            emis[w, k], _ = _score(MAQAM_BY_KEY[mk], t, hw, trel)

    # Viterbi: البقاء في نفس المقام مجاني، والتحويل عليه غرامة
    dp = np.zeros((W, S))
    bp = np.zeros((W, S), dtype=int)
    dp[0] = emis[0]
    for w in range(1, W):
        stay = dp[w - 1]
        best_prev = int(np.argmax(dp[w - 1]))
        switch = dp[w - 1, best_prev] - switch_penalty
        for k in range(S):
            if stay[k] >= switch:
                dp[w, k] = stay[k] + emis[w, k]
                bp[w, k] = k
            else:
                dp[w, k] = switch + emis[w, k]
                bp[w, k] = best_prev
    path = [int(np.argmax(dp[-1]))]
    for w in range(W - 1, 0, -1):
        path.append(int(bp[w, path[-1]]))
    path.reverse()

    # تحويل المسار لمقاطع (حدود المقطع في نص المسافة بين النوافذ)
    sections: list[Section] = []
    ctx = (times, cents, conf, notes, h_global, t_global)
    centers = [(s + e) / 2 for (s, e, *_r) in win_data]
    cur = path[0]
    seg_start = 0.0
    for w in range(1, W):
        if path[w] != cur:
            boundary = (centers[w - 1] + centers[w]) / 2
            sections.append(_make_section(seg_start, boundary, states[cur], ctx))
            seg_start = boundary
            cur = path[w]
    sections.append(_make_section(seg_start, duration, states[cur], ctx))

    # لو المقطع قصير جدًا (أقل من 8 ثواني) ندمجه مع اللي قبله
    merged: list[Section] = []
    for sec in sections:
        if merged and sec.duration < 8.0:
            merged[-1].end = sec.end
            continue
        if merged and (merged[-1].candidate.maqam.key, merged[-1].candidate.tonic) == \
                (sec.candidate.maqam.key, sec.candidate.tonic):
            merged[-1].end = sec.end
            continue
        merged.append(sec)
    if len(merged) > 1 and merged[0].duration < 8.0:
        merged[1].start = merged[0].start
        merged.pop(0)
    return MaqamResult(best, ranking, merged, fine_to_24(h_global), t_global)


def _make_section(t0, t1, state, ctx) -> Section:
    from .maqam_db import MAQAM_BY_KEY

    times, cents, conf, notes, h_global, t_global = ctx
    # نعيد التقييم على المقطع كله عشان الاحتمالات والبدائل
    h, _ = _window_hist(times, cents, conf, t0, t1)
    notes_in = [n for n in notes if t0 <= n.start < t1]
    tw = tonic_evidence(notes_in) if notes_in else t_global
    ranking = rank_maqamat(0.85 * h + 0.15 * h_global, 0.75 * tw + 0.25 * t_global)
    mk, t = state
    chosen = next((c for c in ranking if c.maqam.key == mk and c.tonic == t), None)
    if chosen is None:
        chosen = MaqamCandidate(MAQAM_BY_KEY[mk], t, 0.0, 0.0, 0.0)
    alts = [c for c in ranking if c is not chosen][:3]
    return Section(float(t0), float(t1), chosen, alts)


# ---------------------------------------------------------------- الضبط من المقام نفسه

def tonic_evidence_fine(notes: list[NoteEvent], phrase_gap: float = 0.25) -> np.ndarray:
    """زي tonic_evidence بس بدقة 10 سنت ومن غير شبكة (للبحث المشترك قبل معرفة الضبط)."""
    from scipy.ndimage import gaussian_filter1d

    h = np.zeros(NB)
    clear = [n for n in notes if n.confidence >= 0.35]
    if not clear:
        return np.full(NB, 1 / NB)
    lows = np.array([n.cents for n in clear])
    lo_thr = np.percentile(lows, 35)
    for i, n in enumerate(clear):
        b = int(round((n.cents + 900.0) / BIN_C)) % NB
        d = min(n.duration, 1.5) * n.confidence
        nxt = clear[i + 1] if i + 1 < len(clear) else None
        w = 0.30 * d
        if nxt is None or (nxt.start - n.end) >= phrase_gap:
            w += 0.55 * max(d, 0.15) * (2.5 if nxt is None else 1.0)
        if n.cents <= lo_thr:
            w += 0.15 * d
        h[b] += w
    h = gaussian_filter1d(h, 1.5, mode="wrap")
    return h / (h.sum() + 1e-12)


def joint_tuning_offset(raw_cents: np.ndarray, conf: np.ndarray, raw_notes: list[NoteEvent],
                        base_offset: float) -> tuple[float, str, float]:
    """بحث مشترك عن (المقام، القرار) على كل الإزاحات بدقة 10 سنت، من غير ما نفترض الضبط.

    الإزاحة اللي بتطلع = انحراف التسجيل عن 440، والفرع (+50 ولا −50) بيتحدد من المقام
    بدل التخمين. base_offset (من الطيف/اللحن) بيستخدم للدقة الأعلى من 10 سنت.
    يرجع (الإزاحة بالسنت، مفتاح المقام الأفضل، هامش الثقة).
    """
    hf = fine_histogram(raw_cents, conf)
    if hf.sum() <= 0:
        return base_offset, "", 0.0
    te = tonic_evidence_fine(raw_notes)
    te_rel = te / (te.max() + 1e-12)
    hn = hf / (np.linalg.norm(hf) + 1e-12)
    results = []
    for m in MAQAMAT:
        tpl, inside = maqam_template(m)
        for b in range(NB):
            T = np.roll(tpl, b)
            fit = float((hf * np.roll(inside, b)).sum())
            sc = (float(hn @ T) - PARAMS["out_penalty"] * max(0.0, 1 - fit)
                  + PARAMS["tonic_w"] * float(te_rel[b]) + PARAMS["prior_w"] * m.prior
                  - (PARAMS["quarter_tonic_pen"] if m.default_tonic % 2 == 1 else 0.0))
            results.append((sc, m, b))
    results.sort(key=lambda r: r[0], reverse=True)
    sc, m, b = results[0]
    tonic_c = b * BIN_C                                   # سنت فوق دو
    quarter_tonic = m.default_tonic % 2 == 1
    if quarter_tonic:                                     # سيكاه/هزام/عراق قرارهم ربع تون
        grid = np.arange(50, 1200, 100)
    else:
        grid = np.arange(0, 1200, 100)
    d = (tonic_c - grid + 600) % 1200 - 600
    off = float(d[np.argmin(np.abs(d))])                  # −50..+50
    # دقة أعلى: نستخدم التقدير الطيفي لو قريب من نفس الفرع
    cand = base_offset + 100 * np.round((off - base_offset) / 100)
    if abs(cand - off) <= 15:
        off = float(cand)
    second = next((r[0] for r in results[1:] if r[1].key != m.key), sc)
    return off, m.key, float(sc - second)
