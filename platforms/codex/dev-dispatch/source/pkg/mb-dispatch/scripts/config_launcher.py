"""Start or reuse the local Codex dispatch configuration service."""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections.abc import Callable
from pathlib import Path

import codex_runtime

APP_ID = "codex-dev-dispatch"
STARTUP_TIMEOUT = 5.0


def _paths() -> tuple[Path, Path]:
    home = codex_runtime.codex_home()
    return home / "config-ui-instance.json", home / "config-ui-instance.lock"


def _try_lock(handle) -> bool:
    handle.seek(0)
    if os.name == "nt":
        import msvcrt

        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    import fcntl

    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _read_record(path: Path) -> tuple[int, str] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("app") != APP_ID:
        return None
    port = data.get("port")
    token = data.get("token")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        return None
    if not isinstance(token, str) or not token or len(token) > 256:
        return None
    return port, token


def _url(port: int, token: str, path: str = "/") -> str:
    query = urllib.parse.urlencode({"token": token})
    return f"http://127.0.0.1:{port}{path}?{query}"


def _healthy(port: int, token: str) -> bool:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(_url(port, token, "/health"), timeout=0.35) as response:
            data = json.loads(response.read().decode("utf-8"))
        return response.status == 200 and data == {"app": APP_ID}
    except (OSError, ValueError, urllib.error.URLError):
        return False


def _existing_url(record_path: Path, timeout: float = STARTUP_TIMEOUT) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        record = _read_record(record_path)
        if record and _healthy(*record):
            return _url(*record)
        time.sleep(0.05)
    raise RuntimeError("配置服务正在启动，但未能在 5 秒内响应；请稍后重新打开快捷方式")


def _write_record(path: Path, port: int, token: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps({"app": APP_ID, "port": port, "token": token}), encoding="utf-8"
    )
    try:
        for attempt in range(20):
            try:
                os.replace(temporary, path)
                return
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.01)
    finally:
        temporary.unlink(missing_ok=True)


def _remove_owned_record(path: Path, token: str) -> None:
    record = _read_record(path)
    if record and record[1] == token:
        for attempt in range(20):
            try:
                path.unlink()
                return
            except FileNotFoundError:
                return
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.01)


def _present(url: str, open_browser: bool) -> None:
    if open_browser:
        webbrowser.open(url)
    else:
        print(url, flush=True)


def _open_standalone_window_fallback(url: str) -> None:
    if os.name == "nt":
        import shutil
        import subprocess

        for browser in (
            "msedge.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ):
            exe = browser if Path(browser).is_file() else shutil.which(browser)
            if exe:
                try:
                    subprocess.Popen([exe, f"--app={url}", "--window-size=1120,840"])
                    return
                except OSError:
                    pass
    elif sys.platform == "darwin":
        import subprocess

        for browser in (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        ):
            if Path(browser).is_file():
                try:
                    subprocess.Popen(
                        [browser, f"--app={url}", "--window-size=1120,840"],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                    return
                except OSError:
                    pass
    webbrowser.open(url)


def _pending_mutations(srv) -> int:
    a_lk = getattr(srv, "activity_lock", None)
    if a_lk is not None:
        with a_lk:
            return int(getattr(srv, "active_mutations", 0) or 0)
    return int(getattr(srv, "active_mutations", 0) or 0)


def run_desktop(
    make_server: Callable,
    *,
    port: int = 0,
    title: str = "TS-dev-dispatch 调度配置中心",
) -> int:
    """Open a standalone native desktop window; shut down server on window close."""
    import threading

    record_path, lock_path = _paths()
    server = None
    token = ""
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock = lock_path.open("a+b")
        if lock_path.stat().st_size == 0:
            lock.write(b"\0")
            lock.flush()
        if not _try_lock(lock):
            with lock:
                _open_standalone_window_fallback(_existing_url(record_path))
            return 0
        with lock:
            try:
                server = make_server(port=port)
                host, actual_port = server.server_address[:2]
                if host != "127.0.0.1" or not isinstance(actual_port, int):
                    raise RuntimeError("配置服务必须绑定到 127.0.0.1")
                token = str(server.token)
                if not token or len(token) > 256:
                    raise RuntimeError("配置服务没有生成有效访问令牌")
                _write_record(record_path, actual_port, token)
                desktop_url = _url(actual_port, token) + "&desktop=1"
                server.desktop_mode = True
                server.client_connected = False
                server.last_ping = time.monotonic()
                serve_thread = threading.Thread(target=server.serve_forever, daemon=True)
                serve_thread.start()
                _open_standalone_window_fallback(desktop_url)
                start_ts = time.monotonic()
                while serve_thread.is_alive():
                    serve_thread.join(timeout=1.0)
                    if not serve_thread.is_alive():
                        break
                    # Re-evaluate close/idle predicates and close mutation admission atomically under
                    # activity_lock so a concurrent page reload/heartbeat or staging thread cannot race.
                    act_lock = getattr(server, "activity_lock", None)
                    should_shutdown = False
                    if act_lock is not None:
                        with act_lock:
                            now_ts = time.monotonic()
                            req_close_ts = float(getattr(server, "shutdown_requested_at", 0.0) or 0.0)
                            last_ping_ts = float(getattr(server, "last_ping", 0.0) or 0.0)
                            close_active = req_close_ts > 0.0 and last_ping_ts <= req_close_ts
                            idle_expired = getattr(server, "active_requests", 0) == 0 and (
                                (server.client_connected and now_ts - last_ping_ts > 15.0)
                                or (not server.client_connected and now_ts - start_ts > 45.0)
                            )
                            if (
                                (close_active or idle_expired)
                                and not (close_active and now_ts - req_close_ts < 1.5)
                                and getattr(server, "active_mutations", 0) == 0
                            ):
                                server.closing = True
                                should_shutdown = True
                    else:
                        now_ts = time.monotonic()
                        req_close_ts = float(getattr(server, "shutdown_requested_at", 0.0) or 0.0)
                        last_ping_ts = float(getattr(server, "last_ping", 0.0) or 0.0)
                        close_active = req_close_ts > 0.0 and last_ping_ts <= req_close_ts
                        idle_expired = (
                            server.client_connected and now_ts - last_ping_ts > 15.0
                        ) or (not server.client_connected and now_ts - start_ts > 45.0)
                        if (
                            (close_active or idle_expired)
                            and not (close_active and now_ts - req_close_ts < 1.5)
                            and _pending_mutations(server) == 0
                        ):
                            server.closing = True
                            should_shutdown = True
                    if not should_shutdown:
                        continue
                    server.shutdown()
                    break
            finally:
                if server is not None:
                    act_lock = getattr(server, "activity_lock", None)
                    if act_lock is not None:
                        with act_lock:
                            server.closing = True
                    while _pending_mutations(server) > 0:
                        time.sleep(0.05)
                    server.server_close()
                    server = None
                if token:
                    _remove_owned_record(record_path, token)
                    token = ""
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        _report_error(exc)
        return 1
    finally:
        if server is not None:
            server.server_close()
        if token:
            _remove_owned_record(record_path, token)


def _report_error(exc: BaseException) -> None:
    message = f"Codex Dispatch 配置界面无法启动：{exc}"
    if sys.stderr is not None:
        try:
            print(message, file=sys.stderr, flush=True)
            return
        except OSError:
            pass
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, "Codex Dispatch", 0x10)
        except (AttributeError, OSError):
            pass


def run(
    make_server: Callable, *, port: int = 0, open_browser: bool = True,
) -> int:
    """Serve one configuration UI per Codex home, or reopen the live instance."""
    record_path, lock_path = _paths()
    server = None
    token = ""
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock = lock_path.open("a+b")
        if lock_path.stat().st_size == 0:
            lock.write(b"\0")
            lock.flush()
        if not _try_lock(lock):
            with lock:
                _present(_existing_url(record_path), open_browser)
            return 0
        with lock:
            try:
                server = make_server(port=port)
                host, actual_port = server.server_address[:2]
                if host != "127.0.0.1" or not isinstance(actual_port, int):
                    raise RuntimeError("配置服务必须绑定到 127.0.0.1")
                token = str(server.token)
                if not token or len(token) > 256:
                    raise RuntimeError("配置服务没有生成有效访问令牌")
                _write_record(record_path, actual_port, token)
                url = _url(actual_port, token)
                _present(url, open_browser)
                server.serve_forever()
            finally:
                if server is not None:
                    server.server_close()
                    server = None
                if token:
                    _remove_owned_record(record_path, token)
                    token = ""
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        _report_error(exc)
        return 1
    finally:
        if server is not None:
            server.server_close()
        if token:
            _remove_owned_record(record_path, token)
