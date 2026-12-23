"""Launch the full 8mb.local web application as a native desktop app.

The browser UI, FastAPI routes, worker task functions, and FFmpeg command
construction are shared with Docker.  Only Redis/Celery are replaced by the
in-process runtime when ``LOCAL_RUNTIME=1``.
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import ntpath
import os
import re
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from typing import Any
from pathlib import Path

# Generated from the root VERSION file by scripts/set-version.ps1.
DESKTOP_VERSION = "144.0.1.0"

# Keep native handles alive for the lifetime of the process.
_INSTANCE_LOCK_HANDLE: Any = None
_JOB_OBJECT_HANDLE: Any = None


def _bundle_root() -> Path:
    if getattr(sys, "frozen", False) and getattr(sys, "_MEIPASS", None):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parents[1]


def _default_data_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "8mb.local"
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if base:
        return Path(base) / "8mb.local"
    return Path.home() / ".8mb.local"


def _bind_listen_socket(requested: int | None) -> tuple[socket.socket, int]:
    """Bind a loopback listening socket before starting Uvicorn to avoid hijack races.

    When ``requested`` is omitted (``None``), try port 8001 first and fall back
    to an OS-assigned ephemeral port if 8001 is busy. When ``requested`` is
    explicitly supplied, bind that exact port.
    """
    candidates = [requested] if requested else [8001, 0]
    last_error: OSError | None = None
    for candidate in candidates:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            # Uvicorn normally sets SO_REUSEADDR itself. Because we pre-bind,
            # restore it on POSIX so a quick restart on the same port is not
            # blocked by TIME_WAIT. Never set it on Windows, where it would
            # allow another process to bind the same port.
            if sys.platform != "win32":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", candidate))
            sock.listen(128)
            return sock, int(sock.getsockname()[1])
        except OSError as exc:
            sock.close()
            last_error = exc
    raise OSError(f"Could not bind a local HTTP port: {last_error}")


def _acquire_single_instance_lock(data_dir: Path) -> bool:
    """Enforce a single desktop instance per ``data_dir``.

    Returns True if this process acquired the lock, False if another instance
    already owns ``data_dir``.
    """
    global _INSTANCE_LOCK_HANDLE
    normalized = os.path.normcase(str(data_dir.resolve()))
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]

    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        mutex_name = f"Local\\8mb.local-{digest}"
        handle = kernel32.CreateMutexW(None, False, mutex_name)
        last_error = ctypes.get_last_error()
        if not handle:
            # Fail open rather than blocking launch if mutex creation fails unexpectedly.
            return True
        ERROR_ALREADY_EXISTS = 183
        if last_error == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return False
        _INSTANCE_LOCK_HANDLE = handle
        return True

    try:
        import fcntl

        lock_path = data_dir / ".instance.lock"
        data_dir.mkdir(parents=True, exist_ok=True)
        lock_file = open(lock_path, "a+", encoding="utf-8")
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock_file.close()
            return False
        lock_file.seek(0)
        lock_file.truncate()
        lock_file.write(str(os.getpid()))
        lock_file.flush()
        _INSTANCE_LOCK_HANDLE = lock_file
        return True
    except OSError:
        return True


def _focus_existing_window() -> bool:
    """Attempt to bring an existing 8mb.local desktop window to the foreground on Windows."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        user32.FindWindowW.restype = wintypes.HWND
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        hwnd = user32.FindWindowW(None, "8mb.local")
        if hwnd:
            SW_RESTORE = 9
            user32.ShowWindow(hwnd, SW_RESTORE)
            user32.SetForegroundWindow(hwnd)
            return True
    except Exception:
        pass
    return False


def _attach_kill_on_close_job() -> None:
    """Attach the current process to a Win32 Job Object that kills children on exit.

    Ensures spawned ``ffmpeg.exe``/``ffprobe.exe`` processes terminate cleanly
    if the desktop app crashes or is killed from Task Manager.
    """
    global _JOB_OBJECT_HANDLE
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
        JobObjectExtendedLimitInformation = 9
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(
            job, JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info),
        ):
            kernel32.CloseHandle(job)
            return
        if not kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess()):
            kernel32.CloseHandle(job)
            return
        _JOB_OBJECT_HANDLE = job
    except Exception:
        logging.getLogger(__name__).debug("Could not attach Win32 kill-on-close job object", exc_info=True)


def _load_persisted_environment(data_dir: Path) -> None:
    """Load restart-sensitive values saved by the Settings page."""
    env_path = data_dir / ".env"
    if not env_path.is_file():
        return
    # These values are persisted by the Settings page and must be restored
    # before the native runtime imports its configuration modules.
    allowed = {
        "AUTH_ENABLED", "AUTH_USER", "AUTH_PASS", "WORKER_CONCURRENCY",
        "MEDIA_STORAGE", "MEDIA_MEMORY_LIMIT_GB", "MAX_UPLOAD_SIZE_MB",
        "FILE_RETENTION_HOURS", "HISTORY_ENABLED", "SVTAV1_LP",
        "LOG_LEVEL", "LOG_LEVEL_APP", "LOG_LEVEL_UVICORN",
    }
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or key not in allowed or key in os.environ:
            continue
        os.environ[key] = value.strip().strip('"').strip("'")


def _windows_downloads_dir() -> Path:
    """Return the current user's Downloads directory without prompting."""
    fallback = Path(os.environ.get("USERPROFILE") or Path.home()) / "Downloads"
    if sys.platform != "win32":
        return fallback
    try:
        import ctypes
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        # FOLDERID_Downloads = {374DE290-123F-4565-9164-39C4925E467B}
        folder_id = GUID(
            0x374DE290,
            0x123F,
            0x4565,
            (ctypes.c_ubyte * 8)(0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B),
        )
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p),
        ]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ole32.CoTaskMemFree.restype = None

        path_ptr = ctypes.c_void_p()
        hr = shell32.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(path_ptr))
        try:
            if hr == 0 and path_ptr.value:
                configured = ctypes.wstring_at(path_ptr.value)
                if configured:
                    return Path(configured)
        finally:
            if path_ptr.value:
                ole32.CoTaskMemFree(path_ptr)
    except (OSError, ValueError, AttributeError):
        pass
    return fallback


def _download_target_path(suggested_path: str, downloads_dir: Path | None = None) -> Path:
    """Choose a safe, non-overwriting path in the user's Downloads folder."""
    target_dir = (downloads_dir or _windows_downloads_dir()).expanduser()
    target_dir.mkdir(parents=True, exist_ok=True)

    # WebView2 supplies a full temporary path. Keep only its filename and
    # remove characters Windows cannot use in a filename.
    name = ntpath.basename(str(suggested_path).replace("/", "\\"))
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "download"
    candidate = target_dir / name
    if not candidate.exists():
        return candidate

    stem = candidate.stem or "download"
    suffix = candidate.suffix
    for index in range(2, 10000):
        candidate = target_dir / f"{stem} ({index}){suffix}"
        if not candidate.exists():
            return candidate
    raise OSError("Could not choose a unique Downloads filename")


def _configure_webview_downloads(webview_module: Any) -> None:
    """Enable automatic native downloads and route them to Downloads.

    pywebview's Edge WebView2 backend otherwise opens a SaveFileDialog for
    every download. Replacing only that backend callback keeps the server URL
    and Content-Disposition filename intact while avoiding a modal prompt.
    """
    webview_module.settings["ALLOW_DOWNLOADS"] = True
    if sys.platform != "win32":
        return

    try:
        from webview.platforms import edgechromium
    except Exception as exc:
        logging.getLogger(__name__).debug("WebView2 download hook unavailable: %s", exc)
        return

    def on_download_starting(self, _sender, args) -> None:
        if not webview_module.settings["ALLOW_DOWNLOADS"]:
            args.Cancel = True
            return
        try:
            args.ResultFilePath = str(_download_target_path(str(args.ResultFilePath)))
        except (OSError, TypeError, ValueError):
            logging.getLogger(__name__).exception("Could not choose a Downloads path")
            args.Cancel = True

    edgechromium.EdgeChrome.on_download_starting = on_download_starting


def _configure_environment(data_dir: Path, bundle_root: Path, port: int) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = data_dir / "uploads" / ".tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "outputs").mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(tmp_dir)

    _load_persisted_environment(data_dir)
    os.environ["LOCAL_RUNTIME"] = "1"
    os.environ.setdefault("AUTH_ENABLED", "false")
    os.environ.setdefault("HISTORY_ENABLED", "true")
    os.environ.setdefault("WORKER_CONCURRENCY", "auto")
    os.environ["BACKEND_HOST"] = "127.0.0.1"
    os.environ["BACKEND_PORT"] = str(port)
    os.environ["APP_DATA_DIR"] = str(data_dir)
    os.environ["UPLOADS_DIR"] = str(data_dir / "uploads")
    os.environ["TMPDIR"] = str(tmp_dir)
    os.environ["OUTPUTS_DIR"] = str(data_dir / "outputs")
    os.environ["ENV_FILE"] = str(data_dir / ".env")
    os.environ["SETTINGS_FILE"] = str(data_dir / "settings.json")
    os.environ["HISTORY_FILE"] = str(data_dir / "history.json")
    os.environ["LOG_FILE"] = str(data_dir / "8mblocal.log")

    # The worker and API invoke FFmpeg by name.  Put the bundled binaries on
    # PATH once so ffprobe, diagnostics, startup probes, and compression all
    # resolve the same version.
    repo_root = Path(__file__).resolve().parents[1]
    if getattr(sys, "frozen", False):
        frontend_dir = bundle_root / "frontend-build"
        bin_dir = bundle_root / "bin"
    else:
        frontend_dir = repo_root / "frontend" / "build"
        bin_dir = Path(__file__).resolve().parent / "ffmpeg" / "bin"
        if not bin_dir.is_dir():
            bin_dir = repo_root / "bin"
    os.environ["FRONTEND_BUILD_DIR"] = str(frontend_dir)
    if bin_dir.is_dir():
        os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")

    # In a source checkout app is under backend-api; PyInstaller embeds it as
    # the top-level ``app`` package.  These paths are harmless in the frozen
    # build and make the launcher easy to run directly during development.
    # Insert in reverse priority because each entry goes to the front.  The
    # backend package must win over ``worker/app`` when both source trees are
    # on sys.path; frozen builds do not have this name collision.
    for path in (repo_root / "worker", repo_root, repo_root / "backend-api"):
        if path.is_dir() and str(path) not in sys.path:
            sys.path.insert(0, str(path))


def _ensure_stdio(data_dir: Path) -> None:
    """Give windowed PyInstaller builds real stdio streams.

    PyInstaller's ``--windowed`` bootloader sets ``sys.stdout`` and
    ``sys.stderr`` to ``None``.  Uvicorn and a few libraries used during
    FastAPI startup still expect file-like streams; without them the frozen
    executable can stop after importing the app, before it binds its port.
    Keep the streams in the per-user data directory so startup diagnostics
    remain available without opening a console window.
    """
    for attr, filename in (("stdout", "desktop.stdout.log"), ("stderr", "desktop.stderr.log")):
        if getattr(sys, attr, None) is None:
            stream = open(data_dir / filename, "a", encoding="utf-8", buffering=1)
            setattr(sys, attr, stream)


def _wait_until_ready(
    url: str,
    timeout: float = 30.0,
    server_thread: threading.Thread | None = None,
) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if server_thread is not None and not server_thread.is_alive():
            return False
        try:
            with urllib.request.urlopen(url + "/healthz", timeout=1) as response:
                if response.status == 200:
                    return True
        except (OSError, urllib.error.URLError):
            if server_thread is not None and not server_thread.is_alive():
                return False
            time.sleep(0.05)
    return False


def _wait_and_open_browser(url: str, timeout: float = 30.0) -> None:
    if _wait_until_ready(url, timeout):
        webbrowser.open(url)
    else:
        # A server that is still starting should remain usable; the log tells
        # the user exactly where to open it if startup takes unusually long.
        print(f"8mb.local is starting at {url}", flush=True)


def _show_native_error(message: str) -> None:
    """Surface startup failures from the windowed executable."""
    try:
        if sys.platform == "darwin":
            import subprocess

            escaped = message.replace("\\", "\\\\").replace('"', '\\"')
            subprocess.run(
                ["osascript", "-e", f'display alert "8mb.local" message "{escaped}" as critical'],
                check=False,
            )
        else:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, message, "8mb.local", 0x10)
    except Exception:
        logging.getLogger(__name__).error(message)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Launch the local 8mb.local web app")
    parser.add_argument("--data-dir", type=Path, default=None, help="Persistent app-data directory")
    parser.add_argument("--port", type=int, default=None, help="Local HTTP port (default: 8001, or ephemeral if busy)")
    launch_group = parser.add_mutually_exclusive_group()
    launch_group.add_argument("--browser", action="store_true", help="Open in the default browser instead of a native window")
    launch_group.add_argument("--no-browser", action="store_true", help="Run the local server without opening a window")
    parser.add_argument("--version", action="version", version=f"8mb.local v{DESKTOP_VERSION}")
    args = parser.parse_args(argv)

    data_dir = (args.data_dir or _default_data_dir()).expanduser().resolve()
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        _ensure_stdio(data_dir)
        _attach_kill_on_close_job()

        if not _acquire_single_instance_lock(data_dir):
            if not args.no_browser and not _focus_existing_window():
                _show_native_error("8mb.local is already running for this data directory.")
            return 0

        listen_socket, port = _bind_listen_socket(args.port)
        try:
            bundle_root = _bundle_root()
            _configure_environment(data_dir, bundle_root, port)

            # Import only after the runtime environment is complete.  Backend module
            # constants intentionally read these paths once at import time.
            import uvicorn
            from app.main import app

            url = f"http://127.0.0.1:{port}"
            logging.getLogger(__name__).info("Starting desktop app at %s (data=%s)", url, data_dir)
            config = uvicorn.Config(
                app,
                host="127.0.0.1",
                port=port,
                log_level=os.environ.get("LOG_LEVEL", "info").lower(),
                access_log=False,
            )
            server = uvicorn.Server(config)

            if args.no_browser or args.browser:
                if args.browser:
                    threading.Thread(
                        target=_wait_and_open_browser,
                        args=(url,),
                        name="8mblocal-browser",
                        daemon=True,
                    ).start()
                try:
                    server.run(sockets=[listen_socket])
                except KeyboardInterrupt:
                    server.should_exit = True
                return 0

            # Windows uses Edge WebView2; macOS uses the system Cocoa/WebKit backend.
            # The API and frontend remain the same code served by Docker.
            server_thread = threading.Thread(
                target=server.run,
                kwargs={"sockets": [listen_socket]},
                name="8mblocal-server",
                daemon=True,
            )
            server_thread.start()
            if not _wait_until_ready(url, server_thread=server_thread):
                server.should_exit = True
                server_thread.join(timeout=10)
                raise RuntimeError(f"8mb.local did not become ready at {url}")

            try:
                import webview

                _configure_webview_downloads(webview)
                webview_storage = data_dir / "webview"
                webview_storage.mkdir(parents=True, exist_ok=True)
                webview.create_window(
                    "8mb.local",
                    url,
                    width=1200,
                    height=820,
                    min_size=(760, 600),
                    text_select=True,
                )
                webview.start(
                    gui="cocoa" if sys.platform == "darwin" else "edgechromium",
                    debug=False,
                    private_mode=False,
                    storage_path=str(webview_storage),
                )
            except (ImportError, RuntimeError, OSError) as exc:
                # Do not leave an invisible server running indefinitely after an
                # automatic browser fallback. Users who intentionally want browser
                # mode can launch with --browser and manage that server explicitly.
                logging.getLogger(__name__).error("Native window unavailable: %s", exc)
                _show_native_error(
                    "8mb.local could not open its native window. The local server "
                    "has been stopped. Reinstall the system web runtime, or launch "
                    "the app with --browser from a terminal."
                )
            except KeyboardInterrupt:
                pass
            finally:
                server.should_exit = True
                server_thread.join(timeout=10)
            return 0
        finally:
            listen_socket.close()
    except Exception as exc:
        logging.getLogger(__name__).exception("Fatal error starting 8mb.local")
        if not args.no_browser:
            _show_native_error(f"8mb.local failed to start:\n\n{exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
