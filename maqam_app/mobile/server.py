"""وضع الموبايل: سيرفر صغير جوه البرنامج بيفتح صفحة ويب على الآيفون (Safari).

الموبايل والكمبيوتر لازم يكونوا على نفس الواي فاي (أو على Tailscale من برة البيت).
كل الطلبات محمية بكود سري (token) موجود في الـ QR — اللي مش معاه الكود مش هيقدر يدخل.
التحليل نفسه بيحصل على الكمبيوتر، والموبايل بيعرض النتيجة ويشغّل الصوت.
"""
from __future__ import annotations

import json
import mimetypes
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

from .. import APP_NAME, __version__, paths

WEB = Path(__file__).resolve().parent.parent / "web"     # الواجهة الجديدة (كمبيوتر + موبايل)
_MIME = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png", ".html": "text/html; charset=utf-8",
         ".txt": "text/plain; charset=utf-8", ".woff2": "font/woff2", ".json": "application/json"}
DEFAULT_PORT = 8765
MAX_UPLOAD = 1024 * 1024 * 1024  # 1 جيجا


def _token_file() -> Path:
    return paths.user_data_dir() / "mobile_token.txt"


def load_token() -> str:
    """الكود السري ثابت بين مرات التشغيل عشان اختصار الشاشة الرئيسية يفضل شغال."""
    f = _token_file()
    try:
        t = f.read_text(encoding="utf-8").strip()
        if re.fullmatch(r"[A-Za-z0-9_-]{8,64}", t):
            return t
    except Exception:
        pass
    t = secrets.token_urlsafe(9)
    try:
        f.write_text(t, encoding="utf-8")
    except Exception:
        pass
    return t


def reset_token() -> str:
    try:
        _token_file().unlink()
    except Exception:
        pass
    return load_token()


def local_ips() -> list[str]:
    """عناوين الكمبيوتر على الشبكة (واي فاي / كابل / Tailscale)."""
    ips: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))   # مش بيبعت حاجة فعلاً
        ips.append(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    ips = [ip for ip in ips if not ip.startswith("127.") and not ip.startswith("169.254.")]

    def rank(ip):
        if ip.startswith("192.168.") or ip.startswith("10."):
            return 0
        if ip.startswith("172."):
            return 1
        if ip.startswith("100."):    # Tailscale
            return 2
        return 3
    return sorted(ips, key=rank) or ["127.0.0.1"]


def _creation_flags() -> int:
    return 0x08000000 if sys.platform == "win32" else 0


class MobileServer:
    def __init__(self, settings_provider: Callable[[], object] | None = None,
                 on_result: Callable[[object], None] | None = None,
                 is_busy_external: Callable[[], bool] | None = None,
                 gui_call: Callable[[Callable], object] | None = None):
        self.settings_provider = settings_provider
        self.on_result = on_result
        self.is_busy_external = is_busy_external or (lambda: False)
        self.gui_call = gui_call or (lambda fn: fn())
        self.token = load_token()
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.port = 0
        self.lock = threading.RLock()
        self.result = None
        self.result_json: bytes | None = None
        self.version = 0
        self.job = {"state": "idle", "progress": 0.0, "message": "", "error": "",
                    "title": ""}
        self._cancel = False
        self._job_thread: threading.Thread | None = None
        # التحليل في عملية منفصلة (البرنامج الحقيقي)؛ الاختبارات بتشغّله في نفس العملية
        self.use_process = False

    # ------------------------------------------------------------ تشغيل / إيقاف
    @property
    def running(self) -> bool:
        return self.httpd is not None

    def start(self, port: int = DEFAULT_PORT, host: str = "0.0.0.0") -> int:
        if self.httpd:
            return self.port
        last_err = None
        for p in [port] + list(range(port + 1, port + 15)):
            try:
                httpd = ThreadingHTTPServer((host, p), _make_handler(self))
                httpd.daemon_threads = True
                self.httpd = httpd
                self.port = httpd.server_address[1]
                break
            except OSError as e:
                last_err = e
        if not self.httpd:
            raise RuntimeError(f"مش قادر أفتح بورت للموبايل: {last_err}")
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="mobile-server",
                                       daemon=True)
        self.thread.start()
        return self.port

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
        self.httpd = None
        self.thread = None

    def urls(self) -> list[str]:
        return [f"http://{ip}:{self.port}/?t={self.token}" for ip in local_ips()]

    def new_token(self):
        self.token = reset_token()

    # ------------------------------------------------------------ الإعدادات
    def _settings_file(self) -> Path:
        return paths.user_data_dir() / "settings.json"

    def get_settings(self) -> dict:
        d = {"use_ai": True, "sep_model": "best", "pitch_engine": "auto", "melody_source": "auto"}
        try:
            d.update(json.loads(self._settings_file().read_text(encoding="utf-8")))
        except Exception:
            pass
        return d

    def settings_with_device(self) -> dict:
        d = self.get_settings()
        try:
            from ..engine.separate_mdx import available_providers, device_label
            d["device"] = device_label(available_providers())
        except Exception:
            d["device"] = "البروسيسور"
        return d

    def set_settings(self, data: dict) -> dict:
        d = self.get_settings()
        for k in ("use_ai", "sep_model", "pitch_engine", "melody_source"):
            if k in data:
                d[k] = data[k]
        try:
            self._settings_file().write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
        return d

    def current_settings(self):
        from ..pipeline import Settings

        d = self.get_settings()
        return Settings(use_demucs=bool(d.get("use_ai", True)),
                        sep_model=d.get("sep_model") if d.get("sep_model") in ("fast", "max")
                        else "best",
                        pitch_engine=str(d.get("pitch_engine", "auto")),
                        melody_source=str(d.get("melody_source", "auto")))

    def save_export(self, kind: str, dest: str) -> dict:
        """حفظ ملف (MIDI / CSV / تقرير) في المكان اللي المستخدم اختاره من نافذة الحفظ."""
        with self.lock:
            res = self.result
        if res is None or not dest:
            return {"ok": False, "error": "مافيش نتيجة"}
        out = Path(dest)
        try:
            if kind in ("midi", "midi_flat"):
                from ..midi_export import export_midi
                export_midi(res.notes, out, bpm=res.rhythm.bpm, use_pitch_bend=kind == "midi",
                            title=res.title)
            elif kind == "csv":
                from ..report_html import notes_csv
                out.write_text(notes_csv(res), encoding="utf-8")
            elif kind == "report":
                from ..report_html import build_report_html
                out.write_text(build_report_html(res), encoding="utf-8")
            elif kind in ("stems_wav", "stems_mp3"):
                return self._save_stems(res, out, "mp3" if kind == "stems_mp3" else "wav")
            else:
                return {"ok": False, "error": "نوع مش معروف"}
        except Exception as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "path": str(out)}

    STEM_FILE_NAMES = {"vocals": "صوت المطرب", "instruments": "الموسيقى من غير المطرب",
                       "drums": "الإيقاع", "lead_piano": "اللحن - بيانو",
                       "lead_strings": "اللحن - وتريات", "lead_accordion": "اللحن - أكورديون",
                       "band_strings": "الموسيقى - وتريات", "mix": "الأغنية الأصلية"}

    # ------------------------------------------------------------ ملفات الصوت للمشغّل
    RAW_KEYS = ("mix", "instruments", "vocals", "drums", "band_strings",
                "lead_piano", "lead_strings", "lead_accordion")
    _tempo_lock = threading.Lock()

    def _lite(self, src: Path) -> Path:
        """نسخة أخف للأغاني الطويلة جدًا (طرب ساعة): mono 32 كيلو — ربع حجم الذاكرة في المشغّل."""
        out = paths.cache_dir() / f"lite_{src.parent.name}_{src.stem}.wav"
        with self._file_lock(str(out)):
            if not (out.exists() and out.stat().st_mtime >= src.stat().st_mtime):
                ff = paths.ffmpeg_exe()
                tmp = out.with_name(out.stem + f".{threading.get_ident()}.tmp.wav")
                r = subprocess.run([ff, "-y", "-nostdin", "-loglevel", "error", "-i", str(src), "-ac", "1",
                                    "-ar", "32000", "-c:a", "pcm_s16le", str(tmp)],
                                   capture_output=True, creationflags=_creation_flags())
                if r.returncode != 0 or not tmp.exists():
                    tmp.unlink(missing_ok=True)
                    return src
                tmp.replace(out)
        return out

    def raw_audio(self, name: str, rate: float = 1.0, want_hq: bool = False, lite: bool = False):
        """(ملف المسار WAV, جودة) — لو السرعة مش 1: نسخة بنفس الطبقة.

        أول مرة: نسخة سريعة (atempo، أقل من ثانية) عشان التبديل يبقى فوري، وفي نفس الوقت
        النسخة العالية الجودة (rubberband) بتتعمل في الخلفية وبتتحفظ للمرات الجاية.
        want_hq: المشغل بيسأل هل النسخة العالية جهزت (لو لأ بيرجع None).
        """
        with self.lock:
            res = self.result
        if res is None or name not in self.RAW_KEYS:
            return None, ""
        src = res.playback.get(name)
        if not src or not Path(src).exists():
            return None, ""
        src = Path(src)
        if lite:
            src = self._lite(src)
        if abs(rate - 1.0) < 1e-3:
            return src, "hq"
        from ..tempo import stretch_file
        base = paths.cache_dir() / f"tempo_{src.parent.name}_{src.stem}_{int(round(rate * 100))}"
        hq, fast = base.with_suffix(".hq.wav"), base.with_suffix(".fast.wav")
        fresh = lambda f: f.exists() and f.stat().st_mtime >= src.stat().st_mtime  # noqa: E731
        if fresh(hq):
            return hq, "hq"
        self._start_hq(src, hq, rate)
        if want_hq:
            with self._tempo_lock:
                failed = str(hq) in self._hq_failed
            return (None, "failed") if failed else (None, "pending")
        with self._file_lock(str(fast)):          # قفل لكل ملف — طلبات المسارات التانية مش بتستنى
            if not fresh(fast):
                stretch_file(src, fast, rate, hq=False)
        return fast, "fast"

    _hq_jobs: set = set()
    _hq_failed: set = set()
    _hq_sem = threading.Semaphore(1)             # نسخة عالية الجودة واحدة في المرة (ما نتقلش على الجهاز)
    _locks: dict = {}

    def _file_lock(self, key: str) -> threading.Lock:
        with self._tempo_lock:
            return self._locks.setdefault(key, threading.Lock())

    def _start_hq(self, src: Path, out: Path, rate: float):
        from ..tempo import stretch_file
        key = str(out)
        with self._tempo_lock:
            if key in self._hq_jobs or key in self._hq_failed:
                return
            self._hq_jobs.add(key)

        def run():
            ok = False
            try:
                with self._hq_sem:
                    if not (out.exists() and out.stat().st_mtime >= src.stat().st_mtime):
                        stretch_file(src, out, rate, hq=True)
                ok = True
            except Exception:
                pass
            finally:
                with self._tempo_lock:
                    self._hq_jobs.discard(key)
                    if not ok:
                        self._hq_failed.add(key)       # ما نعيدش المحاولة كل شوية
        threading.Thread(target=run, daemon=True).start()

    def _save_stems(self, res, folder: Path, fmt: str) -> dict:
        """كل المسارات (المطرب، الموسيقى، الإيقاع، البيانو…) في فولدر واحد — WAV أو MP3."""
        import shutil

        folder.mkdir(parents=True, exist_ok=True)
        ff = paths.ffmpeg_exe()
        saved = 0
        for key, label in self.STEM_FILE_NAMES.items():
            src = res.playback.get(key)
            if not src or not Path(src).exists():
                continue
            if fmt == "wav" or not ff:
                shutil.copy2(src, folder / f"{label}.wav")
            else:
                r = subprocess.run([ff, "-y", "-nostdin", "-loglevel", "error", "-i", str(src),
                                    "-codec:a", "libmp3lame", "-b:a", "320k",
                                    str(folder / f"{label}.mp3")],
                                   capture_output=True, creationflags=_creation_flags())
                if r.returncode != 0:
                    shutil.copy2(src, folder / f"{label}.wav")
            saved += 1
        if not saved:
            return {"ok": False, "error": "مافيش مسارات محفوظة للأغنية دي"}
        return {"ok": True, "path": str(folder)}

    # ------------------------------------------------------------ تصحيح المقام يدويًا
    def apply_override(self, maqam_key: str, tonic: int) -> dict:
        """المستخدم بيختار المقام والقرار الصح — بنحدّث النوتة وإعدادات الأورج على طول."""
        from ..maqam_db import MAQAM_BY_KEY
        from ..maqam_detect import MaqamCandidate, Section
        from ..organ import organ_settings
        from ..score import build_score

        with self.lock:
            res = self.result
        if res is None or maqam_key not in MAQAM_BY_KEY:
            return {"ok": False, "error": "مقام مش معروف"}
        tonic = int(tonic) % 24
        cand = MaqamCandidate(MAQAM_BY_KEY[maqam_key], tonic, 1.0, 1.0, 1.0)
        if not hasattr(res, "auto_maqam"):
            res.auto_maqam = (res.maqam.global_best, list(res.maqam.sections), res.organ,
                              list(res.section_organ))
        res.maqam.global_best = cand
        res.maqam.ranking = [cand] + [c for c in res.maqam.ranking
                                      if not (c.maqam.key == maqam_key and c.tonic == tonic)]
        res.maqam.sections = [Section(0.0, res.duration, cand, [])]
        res.organ = organ_settings(cand, res.tuning, res.rhythm)
        res.section_organ = [res.organ]
        res.user_override = True
        try:
            res.score = build_score(res)
        except Exception:
            pass
        self.set_result(res)
        return {"ok": True}

    def reset_override(self) -> dict:
        with self.lock:
            res = self.result
        if res is None or not hasattr(res, "auto_maqam"):
            return {"ok": False}
        best, sections, organ, sorg = res.auto_maqam
        res.maqam.global_best, res.maqam.sections, res.organ, res.section_organ = best, sections, organ, sorg
        res.user_override = False
        del res.auto_maqam
        try:
            from ..score import build_score
            res.score = build_score(res)
        except Exception:
            pass
        self.set_result(res)
        return {"ok": True}

    # ------------------------------------------------------------ النتيجة الحالية
    def set_result(self, res):
        """بتتنادى من البرنامج على الكمبيوتر كمان — فالموبايل بيشوف آخر تحليل في الحالتين."""
        from .serialize import result_to_json

        data = json.dumps(result_to_json(res), ensure_ascii=False).encode("utf-8")
        with self.lock:
            self.result = res
            self.result_json = data
            self.version += 1

    def state(self) -> dict:
        with self.lock:
            return {
                "app": APP_NAME, "app_version": __version__,
                "job": dict(self.job), "version": self.version,
                "has_result": self.result is not None,
                "title": self.result.title if self.result is not None else "",
                "busy_external": bool(self.is_busy_external()),
            }

    # ------------------------------------------------------------ التحليل من الموبايل
    def start_job(self, source: str, is_url: bool, title: str = "") -> tuple[bool, str]:
        with self.lock:
            if self.job["state"] == "running":
                return False, "فيه تحليل شغال دلوقتي من الموبايل — استنى لما يخلص."
            if self.is_busy_external():
                return False, "الكمبيوتر بيحلل أغنية تانية دلوقتي — استنى لما يخلص."
            self._cancel = False
            self.job = {"state": "running", "progress": 0.0, "message": "بدء التحليل…",
                        "error": "", "title": title}
        self._job_thread = threading.Thread(target=self._run_job, args=(source, is_url),
                                            daemon=True)
        self._job_thread.start()
        return True, ""

    def cancel_job(self):
        self._cancel = True

    def _run_job(self, source: str, is_url: bool):
        from ..pipeline import Cancelled, Settings, analyze_file, analyze_url

        def progress(f, msg):
            with self.lock:
                self.job["progress"] = float(f)
                self.job["message"] = str(msg)

        settings = self.settings_provider() if self.settings_provider else self.current_settings()
        try:
            if self.use_process:
                from .. import worker
                try:
                    res = worker.run_analysis(source, is_url, settings, progress,
                                              cancel=lambda: self._cancel)
                except worker.Cancelled:
                    raise Cancelled()
                except worker.WorkerError as e:
                    try:
                        with open(paths.user_data_dir() / "errors.log", "a",
                                  encoding="utf-8") as f:
                            f.write("[worker] " + e.tb + "\n" + "-" * 60 + "\n")
                    except Exception:
                        pass
                    raise RuntimeError(str(e)) from None
            elif is_url:
                res = analyze_url(source, settings, progress, cancel=lambda: self._cancel)
            else:
                res = analyze_file(source, settings, progress, cancel=lambda: self._cancel)
            self.set_result(res)
            with self.lock:
                self.job.update(state="done", progress=1.0, message="خلص التحليل",
                                title=res.title)
            if self.on_result:
                try:
                    self.on_result(res)
                except Exception:
                    pass
        except Cancelled:
            with self.lock:
                self.job.update(state="idle", message="اتلغى", progress=0.0)
        except Exception as e:
            try:
                with open(paths.user_data_dir() / "errors.log", "a", encoding="utf-8") as f:
                    f.write("[mobile] " + traceback.format_exc() + "\n" + "-" * 60 + "\n")
            except Exception:
                pass
            with self.lock:
                self.job.update(state="error", error=str(e).split("\n\n")[0])


# ====================================================================== HTTP

def _prune_uploads(keep: int = 3) -> None:
    """الملفات المرفوعة بتتنسخ في مجلد البرنامج — نسيب آخر كام واحد بس عشان المساحة."""
    import shutil

    root = paths.user_data_dir() / "uploads"
    try:
        dirs = sorted((d for d in root.iterdir() if d.is_dir() and d.name.isdigit()),
                      key=lambda d: int(d.name))
    except OSError:
        return
    for d in dirs[:-keep] if keep > 0 else dirs:
        shutil.rmtree(d, ignore_errors=True)


def _make_handler(srv: MobileServer):
    class Handler(BaseHTTPRequestHandler):
        server_version = "MMB-piano"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # من غير كتابة على الكونسول
            pass

        # -------------------------------------------------- أدوات
        def _query(self):
            return urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)

        def _path(self):
            return urllib.parse.urlsplit(self.path).path

        def _authorized(self) -> bool:
            tok = (self._query().get("t") or [""])[0] or self.headers.get("X-Token", "")
            if not tok:
                m = re.search(r"(?:^|;\s*)mt=([^;]+)", self.headers.get("Cookie", ""))
                tok = m.group(1) if m else ""
            return bool(tok) and secrets.compare_digest(tok, srv.token)

        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, obj, code: int = 200):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _forbidden(self):
            body = ("<html dir='rtl'><body style='background:#161618;color:#eee;font-family:"
                    "-apple-system,sans-serif;padding:40px;text-align:center'>"
                    "<h2>محتاج الكود السري</h2><p>افتح الصفحة من الـ QR اللي في البرنامج على "
                    "الكمبيوتر (زرار الموبايل).</p></body></html>").encode("utf-8")
            self._send(403, body, "text/html; charset=utf-8")

        def _read_body(self, limit: int) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            if n > limit:
                raise ValueError("الملف كبير أوي")
            return self.rfile.read(n) if n else b""

        def _send_file(self, path: Path, ctype: str | None = None, download: str | None = None,
                       headers: dict | None = None):
            size = path.stat().st_size
            ctype = ctype or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
            start, end = 0, size - 1
            rng = self.headers.get("Range")
            code = 200
            if rng:
                m = re.match(r"bytes=(\d*)-(\d*)", rng.strip())
                if m:
                    if m.group(1):
                        start = int(m.group(1))
                        if m.group(2):
                            end = min(int(m.group(2)), size - 1)
                    elif m.group(2):  # آخر N بايت
                        start = max(0, size - int(m.group(2)))
                    if start > end or start >= size:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    code = 206
            length = end - start + 1
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-cache")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            if code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            if download:
                q = urllib.parse.quote(download)
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{q}")
            self.end_headers()
            if self.command == "HEAD":
                return
            with open(path, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    chunk = f.read(min(256 * 1024, left))
                    if not chunk:
                        break
                    try:
                        self.wfile.write(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        return
                    left -= len(chunk)

        # -------------------------------------------------- GET
        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            try:
                self._route_get()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:
                try:
                    with open(paths.user_data_dir() / "errors.log", "a", encoding="utf-8") as f:
                        f.write(f"[mobile GET {self.path.split('?')[0]}] " + traceback.format_exc()
                                + "\n" + "-" * 60 + "\n")
                except Exception:
                    pass
                try:
                    self._json({"error": str(e)}, 500)
                except Exception:
                    pass

        def _route_get(self):
            p = self._path()
            if p in ("/", "/index.html"):
                if not self._authorized():
                    return self._forbidden()
                html = (WEB / "index.html").read_bytes()
                return self._send(200, html, "text/html; charset=utf-8", {
                    "Set-Cookie": f"mt={srv.token}; Max-Age=31536000; Path=/; SameSite=Lax"})
            if p.startswith("/static/"):
                rel = p[len("/static/"):]
                f = (WEB / rel).resolve()
                if WEB.resolve() not in f.parents or not f.is_file():
                    return self._send(404, b"", "text/plain")
                return self._send(200, f.read_bytes(), _MIME.get(f.suffix, "application/octet-stream"))
            if p == "/manifest.webmanifest":
                man = {
                    "name": APP_NAME, "short_name": "MMB-piano", "dir": "rtl", "lang": "ar",
                    "start_url": f"/?t={srv.token}", "display": "standalone",
                    "background_color": "#0b0b0c", "theme_color": "#0b0b0c",
                    "icons": [{"src": "/icon.png", "sizes": "512x512", "type": "image/png"}],
                }
                return self._send(200, json.dumps(man, ensure_ascii=False).encode("utf-8"),
                                  "application/manifest+json")
            if p == "/logo.png":
                lg = paths.resource_dir() / "packaging" / "logo_mark.png"
                if lg.exists():
                    return self._send_file(lg, "image/png")
                return self._send(404, b"", "text/plain")
            if p in ("/icon.png", "/apple-touch-icon.png"):
                ic = paths.resource_dir() / "packaging" / "icon.png"
                if ic.exists():
                    return self._send_file(ic, "image/png")
                return self._send(404, b"", "text/plain")
            if not self._authorized():
                return self._json({"error": "unauthorized"}, 403)
            if p == "/api/state":
                return self._json(srv.state())
            if p == "/api/result":
                with srv.lock:
                    data = srv.result_json
                if data is None:
                    return self._json({"error": "no result"}, 404)
                return self._send(200, data, "application/json; charset=utf-8")
            if p == "/api/score/lines.svg":
                # كل سطور التمرين في رد واحد (مفصولة بتعليق) — طلب واحد بدل عشرات
                with srv.lock:
                    sc = getattr(srv.result, "score", None) if srv.result is not None else None
                if sc is None or not getattr(sc, "line_svgs", None):
                    return self._json({"error": "no score"}, 404)
                return self._send(200, "\n<!--LINE-->\n".join(sc.line_svgs).encode("utf-8"),
                                  "image/svg+xml")
            m = re.fullmatch(r"/api/score/(\d+)\.svg", p)
            if m:
                with srv.lock:
                    sc = getattr(srv.result, "score", None) if srv.result is not None else None
                k = int(m.group(1))
                if sc is None or not (0 <= k < len(sc.svg_pages)):
                    return self._json({"error": "no score"}, 404)
                return self._send(200, sc.svg_pages[k].encode("utf-8"), "image/svg+xml")
            m = re.fullmatch(r"/api/audio/raw/([a-z_]+)\.wav", p)
            if m:
                try:
                    rate = float(self._query().get("r", ["1"])[0])
                except (ValueError, TypeError):
                    rate = 1.0
                if not 0.25 <= rate <= 2.0:
                    return self._json({"error": "bad rate"}, 400)
                want_hq = "hq" in self._query()
                f, q = srv.raw_audio(m.group(1), rate, want_hq, lite="lite" in self._query())
                if not f:
                    return self._json({"pending": q == "pending"}, 202 if q == "pending" else 404)
                return self._send_file(f, "audio/wav", headers={"X-Quality": q})
            if p == "/api/export/melody.mid":
                return self._export_midi()
            if p == "/api/settings":
                return self._json(srv.settings_with_device())
            if p == "/api/report.html":
                from ..report_html import build_report_html
                with srv.lock:
                    res = srv.result
                if res is None:
                    return self._json({"error": "no result"}, 404)
                return self._send(200, build_report_html(res).encode("utf-8"), "text/html; charset=utf-8")
            if p == "/api/export/notes.csv":
                from ..report_html import notes_csv
                with srv.lock:
                    res = srv.result
                if res is None:
                    return self._json({"error": "no result"}, 404)
                return self._send(200, notes_csv(res).encode("utf-8"), "text/csv; charset=utf-8",
                                  {"Content-Disposition": "attachment; filename*=UTF-8''"
                                   + urllib.parse.quote(self._safe_title() + ".csv")})
            return self._json({"error": "not found"}, 404)

        def _safe_title(self) -> str:
            with srv.lock:
                t = srv.result.title if srv.result is not None else "song"
            return "".join(ch for ch in t if ch not in '\\/:*?"<>|').strip() or "song"

        def _export_midi(self):
            from ..midi_export import export_midi

            with srv.lock:
                res = srv.result
            if res is None:
                return self._json({"error": "no result"}, 404)
            bend = (self._query().get("bend") or ["1"])[0] != "0"
            out = paths.cache_dir() / f"mobile_{int(time.time() * 1000)}.mid"
            export_midi(res.notes, out, bpm=res.rhythm.bpm, use_pitch_bend=bend, title=res.title)
            self._send_file(out, "audio/midi", download=f"{self._safe_title()}.mid")

        # -------------------------------------------------- POST
        def do_POST(self):
            try:
                if not self._authorized():
                    return self._json({"error": "unauthorized"}, 403)
                p = self._path()
                if p == "/api/analyze/url":
                    body = json.loads(self._read_body(64 * 1024) or b"{}")
                    from ..youtube import is_url, normalize_url

                    url = normalize_url(str(body.get("url", "")))
                    if not is_url(url):
                        return self._json({"ok": False, "error": "اللينك مش صحيح"}, 400)
                    ok, err = srv.start_job(url, True, "تحميل من اللينك…")
                    return self._json({"ok": ok, "error": err}, 200 if ok else 409)
                if p == "/api/analyze/upload":
                    name = urllib.parse.unquote(self.headers.get("X-Filename", "song"))
                    name = Path(name).name or "song"
                    name = re.sub(r'[\\/:*?"<>|]', "_", name)[-120:]
                    if srv.job["state"] == "running" or srv.is_busy_external():
                        return self._json({"ok": False, "error": "فيه تحليل شغال دلوقتي"}, 409)
                    n = int(self.headers.get("Content-Length") or 0)
                    if n <= 0 or n > MAX_UPLOAD:
                        return self._json({"ok": False, "error": "حجم الملف مش مقبول"}, 413)
                    _prune_uploads(keep=3)
                    up = paths.user_data_dir() / "uploads" / str(int(time.time() * 1000))
                    up.mkdir(parents=True, exist_ok=True)
                    dest = up / name   # الاسم الأصلي = عنوان الأغنية
                    left = n
                    with open(dest, "wb") as f:
                        while left > 0:
                            chunk = self.rfile.read(min(1024 * 1024, left))
                            if not chunk:
                                break
                            f.write(chunk)
                            left -= len(chunk)
                    if left > 0:
                        dest.unlink(missing_ok=True)
                        return self._json({"ok": False, "error": "الرفع اتقطع"}, 400)
                    ok, err = srv.start_job(str(dest), False, Path(name).stem)
                    return self._json({"ok": ok, "error": err}, 200 if ok else 409)
                if p == "/api/settings":
                    body = json.loads(self._read_body(64 * 1024) or b"{}")
                    return self._json(srv.set_settings(body))
                if p == "/api/override":
                    body = json.loads(self._read_body(64 * 1024) or b"{}")
                    if body.get("reset"):
                        return self._json(srv.reset_override())
                    return self._json(srv.apply_override(str(body.get("maqam", "")),
                                                         int(body.get("tonic", 0))))
                if p == "/api/analyze/path":
                    # بس من نفس الجهاز (نافذة البرنامج) — مش من الموبايل
                    if self.client_address[0] not in ("127.0.0.1", "::1"):
                        return self._json({"ok": False, "error": "مش مسموح"}, 403)
                    body = json.loads(self._read_body(64 * 1024) or b"{}")
                    fp = Path(str(body.get("path", "")))
                    if not fp.is_file():
                        return self._json({"ok": False, "error": "الملف مش موجود"}, 400)
                    ok, err = srv.start_job(str(fp), False, fp.stem)
                    return self._json({"ok": ok, "error": err}, 200 if ok else 409)
                if p == "/api/export/save":
                    if self.client_address[0] not in ("127.0.0.1", "::1"):
                        return self._json({"ok": False, "error": "مش مسموح"}, 403)
                    body = json.loads(self._read_body(64 * 1024) or b"{}")
                    return self._json(srv.save_export(str(body.get("kind", "")),
                                                      str(body.get("path", ""))))
                if p == "/api/cancel":
                    self._read_body(1024)
                    srv.cancel_job()
                    return self._json({"ok": True})
                return self._json({"error": "not found"}, 404)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:
                try:
                    self._json({"ok": False, "error": str(e)}, 500)
                except Exception:
                    pass

    return Handler
