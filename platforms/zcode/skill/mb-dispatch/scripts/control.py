"""Open the mb-dispatch local configuration page."""

from __future__ import annotations

import argparse
import json
import secrets
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import dispatch_config

ASSET = Path(__file__).resolve().parents[1] / "assets" / "control.html"
MAX_PROJECT_CANDIDATES = 100
MAX_DIRECTORY_ENTRIES = 500


def canonical_project(project: str | None) -> Path | None:
    if not project:
        return None
    try:
        root = Path(project).expanduser().resolve(strict=True)
    except OSError as exc:
        raise dispatch_config.ConfigError(f"项目目录不存在或无法访问：{project}") from exc
    if not root.is_dir():
        raise dispatch_config.ConfigError(f"项目路径必须是目录：{project}")
    return root


def is_git_project(path: Path) -> bool:
    return path.is_dir() and (path / ".git").exists()


def discover_git_projects(root: Path) -> tuple[list[Path], bool]:
    projects: list[Path] = []
    truncated = False
    try:
        entries = root.iterdir()
        for index, child in enumerate(entries):
            if index >= MAX_DIRECTORY_ENTRIES:
                truncated = True
                break
            if child.is_symlink() or not child.is_dir():
                continue
            if is_git_project(child):
                projects.append(child.resolve())
                if len(projects) >= MAX_PROJECT_CANDIDATES:
                    truncated = True
                    break
    except OSError as exc:
        raise dispatch_config.ConfigError(f"无法扫描所选目录：{root}") from exc
    projects.sort(key=lambda path: path.name.casefold())
    return projects, truncated


def choose_project_directory() -> str:
    try:
        import tkinter
        from tkinter import filedialog

        window = tkinter.Tk()
        window.withdraw()
        window.attributes("-topmost", True)
        window.update()
        try:
            return filedialog.askdirectory(
                parent=window,
                title="选择项目或项目集合文件夹",
                mustexist=True,
            )
        finally:
            window.destroy()
    except Exception as exc:
        raise dispatch_config.ConfigError(
            "无法打开系统文件夹选择器，请继续粘贴项目路径。"
        ) from exc


def project_picker_result(selected: str | None) -> dict[str, object]:
    if not selected:
        return {"cancelled": True}
    root = canonical_project(selected)
    assert root is not None
    if is_git_project(root):
        return {"cancelled": False, "project": str(root), "candidates": []}
    candidates, truncated = discover_git_projects(root)
    return {
        "cancelled": False,
        "project": "",
        "selected": str(root),
        "candidates": [str(path) for path in candidates],
        "truncated": truncated,
    }


class ControlHandler(BaseHTTPRequestHandler):
    server_version = "mb-dispatch-control/1"

    def log_message(self, _format: str, *_args: object) -> None:
        return

    def _json(self, status: int, payload: object) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _query(self) -> dict[str, list[str]]:
        return urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)

    def _authorized(self) -> bool:
        return self._query().get("token", [""])[0] == self.server.token

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/" and self._authorized():
            raw = ASSET.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)
            return
        if parsed.path == "/api/config" and self._authorized():
            try:
                project = canonical_project(self._query().get("project", [None])[0])
                config, source = dispatch_config.load(project)
                self._json(200, {
                    "config": config,
                    "source": source,
                    "project": str(project) if project else "",
                })
            except (dispatch_config.ConfigError, OSError) as exc:
                self._json(400, {"error": str(exc)})
            return
        if parsed.path == "/api/default" and self._authorized():
            self._json(200, {"config": dispatch_config.default_config(), "source": "default"})
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if not self._authorized():
            self._json(404, {"error": "not found"})
            return
        if parsed.path == "/api/project-picker":
            try:
                self._json(200, project_picker_result(choose_project_directory()))
            except (dispatch_config.ConfigError, OSError) as exc:
                self._json(400, {"error": str(exc)})
            return
        if parsed.path != "/api/config":
            self._json(404, {"error": "not found"})
            return
        try:
            if self.headers.get_content_type() != "application/json":
                raise dispatch_config.ConfigError("JSON required")
            size = int(self.headers.get("Content-Length", "0"))
            if size < 2 or size > 256 * 1024:
                raise dispatch_config.ConfigError("invalid request size")
            body = json.loads(self.rfile.read(size).decode("utf-8"))
            destination = dispatch_config.save(
                body["config"], scope=body["scope"], project_root=body.get("project")
            )
            self._json(200, {"saved": str(destination)})
        except (KeyError, ValueError, OSError, UnicodeError, dispatch_config.ConfigError) as exc:
            self._json(400, {"error": str(exc)})


def serve(project_root: str | Path | None = None, *, open_browser: bool = True) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), ControlHandler)
    server.token = secrets.token_urlsafe(24)
    query = urllib.parse.urlencode({"token": server.token, "project": str(project_root or "")})
    url = f"http://127.0.0.1:{server.server_port}/?{query}"
    if open_browser:
        threading.Timer(0.2, lambda: webbrowser.open(url)).start()
    print(url, flush=True)
    server.serve_forever()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Open the mb-dispatch configuration page")
    parser.add_argument("--project-root", type=Path)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    try:
        serve(args.project_root, open_browser=not args.no_browser)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
