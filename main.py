"""محلل المقامات — نقطة التشغيل.

البرنامج = سيرفر صغير محلي (التحليل كله على الجهاز) + نافذة ويندوز بتعرض الواجهة
(Edge WebView2 الموجود في ويندوز 10/11). نفس الواجهة هتفتح على الآيفون بعدين.
"""
from __future__ import annotations

import multiprocessing
import os
import sys
import traceback


def _log_error(msg: str) -> None:
    try:
        from maqam_app import paths
        with open(paths.user_data_dir() / "errors.log", "a", encoding="utf-8") as f:
            f.write(msg + "\n" + "-" * 60 + "\n")
    except Exception:
        pass


class DesktopApi:
    """دوال الويندوز اللي الواجهة بتناديها (فتح/حفظ ملفات)."""

    def __init__(self, base_url: str, token: str):
        self.base_url = base_url
        self.token = token
        self.window = None

    # ملحوظة: مابنستخدمش create_file_dialog بتاع pywebview — الدوال دي بتشتغل على خيط
    # غير خيط الشباك، ونافذة ويندوز (OpenFileDialog) من خيط تاني بتهنّج البرنامج.
    # فتح الملفات بقى من الصفحة نفسها (<input type=file>)، والحفظ في مجلد التنزيلات.

    def save_file(self, name: str):
        """مسار جديد في مجلد التنزيلات (من غير ما نكتب فوق ملف موجود)."""
        from pathlib import Path

        safe = "".join(ch for ch in (name or "song") if ch not in '\\/:*?"<>|').strip() or "song"
        folder = Path.home() / "Downloads"
        if not folder.is_dir():
            folder = Path.home()
        stem, dot, ext = safe.rpartition(".")
        if not dot:
            stem, ext = safe, ""
        p = folder / safe
        n = 2
        while p.exists():
            p = folder / (f"{stem} ({n}).{ext}" if ext else f"{stem} ({n})")
            n += 1
        return str(p)

    def save_folder(self, name: str):
        """فولدر جديد في التنزيلات (للمسارات)."""
        from pathlib import Path

        safe = "".join(ch for ch in (name or "song") if ch not in '\\/:*?"<>|').strip() or "song"
        folder = Path.home() / "Downloads"
        if not folder.is_dir():
            folder = Path.home()
        p, n = folder / safe, 2
        while p.exists():
            p, n = folder / f"{safe} ({n})", n + 1
        return str(p)

    def show_file(self, path: str):
        """يفتح مجلد الملف في Explorer والملف متعلّم."""
        import subprocess

        try:
            if sys.platform == "win32":
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        except Exception:
            pass
        return True

    def open_report(self):
        import webbrowser

        webbrowser.open(f"{self.base_url}/api/report.html?t={self.token}")
        return True


def main() -> int:
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    from maqam_app import paths

    paths.setup_runtime_env()

    if "--selftest" in sys.argv:
        from maqam_app.selftest import run

        i = sys.argv.index("--selftest")
        out = sys.argv[i + 1] if len(sys.argv) > i + 1 else None
        return run(out)

    sys.excepthook = lambda t, e, tb: _log_error("".join(traceback.format_exception(t, e, tb)))

    from maqam_app import APP_NAME
    from maqam_app.mobile.server import MobileServer

    srv = MobileServer()
    srv.use_process = True          # التحليل في عملية لوحده عشان الشباك مايهنّجش
    port = srv.start(port=8765, host="127.0.0.1")
    base = f"http://127.0.0.1:{port}"
    url = f"{base}/?t={srv.token}"

    # لو اتفتح بملف (مثلاً "فتح باستخدام") نبدأ تحليله على طول
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if args:
        if args[0].startswith("http"):
            srv.start_job(args[0], True, "تحميل من اللينك…")
        elif os.path.isfile(args[0]):
            srv.start_job(args[0], False, os.path.splitext(os.path.basename(args[0]))[0])

    try:
        import webview

        api = DesktopApi(base, srv.token)
        win = webview.create_window(APP_NAME, url, js_api=api, width=1440, height=900,
                                    min_size=(980, 640), background_color="#141416",
                                    text_select=True)
        api.window = win
        webview.start(private_mode=False, storage_path=str(paths.user_data_dir() / "webview"))
    except Exception:
        # مافيش WebView2 لأي سبب: نفتح الواجهة في المتصفح
        _log_error("webview failed:\n" + traceback.format_exc())
        import time
        import webbrowser

        webbrowser.open(url)
        while True:
            time.sleep(3600)
    finally:
        srv.stop()
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
