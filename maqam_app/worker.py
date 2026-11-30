"""التحليل في عملية (process) منفصلة، عشان شباك البرنامج مايهنّجش أبدًا وهو بيحلل.

العملية دي أولويتها أقل من العادي، فالكمبيوتر والبرنامج يفضلوا سريعين.
"""
from __future__ import annotations

import multiprocessing as mp
import os
import queue
import sys
import traceback
from typing import Callable


def _lower_priority():
    try:
        if sys.platform == "win32":
            import ctypes
            BELOW_NORMAL = 0x00004000
            ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(),
                                                    BELOW_NORMAL)
        else:
            os.nice(5)
    except Exception:
        pass


def _child(source: str, is_url: bool, settings, q, cancel_ev):
    # البرنامج من غير كونسول: stdout/stderr ممكن يبقوا None
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    _lower_priority()
    try:
        from . import paths
        paths.setup_runtime_env()
        from .pipeline import Cancelled, analyze_file, analyze_url

        def progress(f, msg):
            q.put(("p", float(f), str(msg)))

        cancel = cancel_ev.is_set
        try:
            if is_url:
                res = analyze_url(source, settings, progress, cancel=cancel)
            else:
                res = analyze_file(source, settings, progress, cancel=cancel)
            q.put(("ok", res))
        except Cancelled:
            q.put(("cancel",))
    except Exception as e:
        q.put(("err", str(e).split("\n\n")[0], traceback.format_exc()))


class Cancelled(Exception):
    pass


class WorkerError(Exception):
    def __init__(self, msg: str, tb: str):
        super().__init__(msg)
        self.tb = tb


def run_analysis(source: str, is_url: bool, settings,
                 progress: Callable[[float, str], None] | None = None,
                 cancel: Callable[[], bool] | None = None):
    """بيشغّل التحليل في عملية منفصلة وبيرجّع النتيجة (AnalysisResult)."""
    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    ev = ctx.Event()
    p = ctx.Process(target=_child, args=(source, is_url, settings, q, ev), daemon=True,
                    name="maqam-analysis")
    p.start()
    try:
        while True:
            if cancel is not None and cancel() and not ev.is_set():
                ev.set()
            try:
                msg = q.get(timeout=0.25)
            except queue.Empty:
                if not p.is_alive():
                    # آخر رسالة ممكن تكون لسه في الطريق
                    try:
                        msg = q.get(timeout=2.0)
                    except queue.Empty:
                        raise WorkerError("عملية التحليل وقفت فجأة (ممكن الذاكرة خلصت).",
                                          f"exitcode={p.exitcode}")
                else:
                    continue
            kind = msg[0]
            if kind == "p":
                if progress:
                    progress(msg[1], msg[2])
            elif kind == "ok":
                return msg[1]
            elif kind == "cancel":
                raise Cancelled()
            elif kind == "err":
                raise WorkerError(msg[1], msg[2])
    finally:
        p.join(timeout=5)
        if p.is_alive():
            p.terminate()
