"""التقرير الكامل كصفحة HTML قابلة للطباعة (اطبع ← "حفظ كـ PDF").

من غير Qt: بيتفتح في نافذة البرنامج أو أي متصفح، وفيه النوتة الموسيقية نفسها (SVG).
"""
from __future__ import annotations

import datetime as _dt
import html

from . import __version__
from .organ import KEYS_12, KEYS_12_AR, ORGAN_MODEL, settings_for_all_maqamat


def _fmt(t: float) -> str:
    m = int(t // 60)
    return f"{m}:{t - m * 60:04.1f}"


def build_report_html(res) -> str:
    e = html.escape
    b = res.maqam.global_best
    r = res.rhythm
    org = res.organ
    css = """
    @page { size: A4; margin: 12mm; }
    body { font-family: 'Segoe UI', Tahoma, 'Noto Sans Arabic', sans-serif; color: #1d1d1f;
           font-size: 11pt; margin: 0 auto; max-width: 900px; padding: 18px; background: #fff; }
    h1 { font-size: 22pt; color: #1d4f86; margin: 0 0 4px; }
    h2 { font-size: 14pt; color: #1d4f86; border-bottom: 2px solid #e3e8ef; padding-bottom: 4px;
         margin-top: 22px; }
    table { border-collapse: collapse; width: 100%; margin: 6px 0; }
    th { background: #eef3f9; text-align: right; padding: 5px 8px; border: 1px solid #d7dee8; }
    td { padding: 5px 8px; border: 1px solid #e1e6ee; }
    .dim { color: #6b7280; } .ltr { direction: ltr; unicode-bidi: isolate; }
    .big { font-size: 16pt; font-weight: 700; }
    .score { direction: ltr; background: #fbf7ee; border-radius: 8px; padding: 6px; }
    .score svg { width: 100%; height: auto; }
    .on { background: #fff3c4; font-weight: 700; }
    .noprint { margin: 10px 0 18px; }
    .noprint button { font: inherit; padding: 8px 16px; border-radius: 10px; border: 0;
                      background: #2f6fbe; color: #fff; cursor: pointer; }
    @media print { .noprint { display: none; } body { padding: 0; } }
    """
    o = []
    o.append(f'<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">'
             f'<title>تقرير — {e(res.title)}</title><style>{css}</style></head><body>')
    o.append('<div class="noprint"><button onclick="window.print()">طباعة / حفظ PDF</button></div>')
    o.append(f"<h1>{e(res.title)}</h1>")
    src = res.source_url or str(res.source)
    o.append(f'<div class="dim">المصدر: {e(src)} — {_dt.datetime.now():%Y-%m-%d %H:%M} — '
             f'محلل المقامات {__version__}</div>')

    o.append("<h2>الملخص</h2><table>")
    alts = [c for c in res.maqam.ranking[1:6]
            if not (c.maqam.key == b.maqam.key and c.tonic == b.tonic)][:2]
    rows = [
        ("المقام", f'<span class="big">{e(b.display_name)}</span> '
                   f'<span class="dim">({b.probability * 100:.0f}%)</span>'),
        ("احتمالات تانية", "، ".join(f"{e(c.display_name)} ({c.probability * 100:.0f}%)"
                                     for c in alts) or "—"),
        ("القرار", e(b.tonic_text)),
        ("الأجناس", "<br>".join(e(x) for x in b.ajnas_desc())),
        ("ضبط التسجيل", e(res.tuning.describe())),
        ("الإيقاع", f"{e(r.iqa.name_ar)} ({e(r.meter)}) — <span class='ltr'>{r.bpm:.0f} BPM</span>"),
        ("المدة", _fmt(res.duration)),
    ]
    for k, v in rows:
        o.append(f"<tr><th width='22%'>{k}</th><td>{v}</td></tr>")
    o.append("</table>")
    if res.warnings:
        o.append("<p class='dim'>" + "<br>".join(e(w) for w in res.warnings) + "</p>")

    o.append("<h2>المقاطع والتحويلات</h2><table><tr><th>من</th><th>إلى</th><th>المقام</th>"
             "<th>القرار</th><th>الاحتمال</th></tr>")
    for s in res.maqam.sections:
        c = s.candidate
        o.append(f"<tr><td class='ltr'>{_fmt(s.start)}</td><td class='ltr'>{_fmt(s.end)}</td>"
                 f"<td><b style='color:{c.color}'>■</b> {e(c.display_name)}</td>"
                 f"<td>{e(c.tonic_text)}</td><td>{c.probability * 100:.0f}%</td></tr>")
    o.append("</table>")

    o.append(f"<h2>إعدادات الأورج — {ORGAN_MODEL} (Scale Tune)</h2><table><tr>")
    for k, ar, c in org.table_rows():
        o.append(f"<th style='text-align:center'>{k}<br><span class='dim'>{ar}</span></th>")
    o.append("</tr><tr>")
    for k, ar, c in org.table_rows():
        o.append(f"<td align='center' class='ltr {'on' if c else ''}'>{c:+d}</td>")
    o.append("</tr></table>")
    o.append(f"<p>Master Tune: <b class='ltr'>{org.master_tune_hz:.1f} Hz</b> — Style: "
             f"{e(org.style)} — Tempo: <b class='ltr'>{org.tempo}</b></p>")

    sc = getattr(res, "score", None)
    if sc is not None and sc.svg_pages:
        o.append("<h2>النوتة الموسيقية</h2><div class='score'>" + "".join(sc.svg_pages) + "</div>")

    o.append("<h2>الإيقاع</h2>")
    o.append(f"<p>{e(r.iqa.name_ar)} — {e(r.meter)} — "
             f"{e(r.iqa.pattern.replace('D', 'دم').replace('T', 'تك'))}</p>")

    o.append("<h2>النوتات</h2><table><tr><th>#</th><th>الوقت</th><th>السولفيج</th><th>الغربي</th>"
             "<th>العربي</th><th>الثقة</th></tr>")
    for i, n in enumerate(res.notes, 1):
        conf = f"{n.confidence * 100:.0f}%" if n.clear else "غير واضحة"
        o.append(f"<tr><td>{i}</td><td class='ltr'>{_fmt(n.start)}</td>"
                 f"<td>{e(n.name.solfege)}{' ◆' if n.name.quarter_tone else ''}</td>"
                 f"<td class='ltr'>{e(n.name.western)}</td><td>{e(n.name.arabic)}</td><td>{conf}</td></tr>")
    o.append("</table>")
    o.append("<h2>جدول مرجعي للربع تون</h2><table>")
    for title, txt in settings_for_all_maqamat():
        o.append(f"<tr><td>{e(title)}</td><td class='ltr'>{e(txt)}</td></tr>")
    o.append("</table></body></html>")
    return "".join(o)


def notes_csv(res) -> str:
    import csv
    import io

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["start", "end", "solfege", "western", "arabic", "deviation_cents", "confidence", "clear"])
    for n in res.notes:
        w.writerow([f"{n.start:.3f}", f"{n.end:.3f}", n.name.solfege, n.name.western, n.name.arabic,
                    f"{n.deviation:.1f}", f"{n.confidence:.2f}", "yes" if n.clear else "no"])
    return "﻿" + buf.getvalue()
