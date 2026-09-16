"""Open the global mb-dispatch configuration page."""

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
                config, source, route_errors = dispatch_config.load_for_control()
                self._json(200, {
                    "config": config,
                    "source": source,
                    "catalog_source": "ZCode",
                    "route_errors": route_errors,
                })
            except (dispatch_config.ConfigError, OSError) as exc:
                self._json(400, {"error": str(exc)})
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if not self._authorized() or parsed.path != "/api/config":
            self._json(404, {"error": "not found"})
            return
        try:
            if self.headers.get_content_type() != "application/json":
                raise dispatch_config.ConfigError("JSON required")
            size = int(self.headers.get("Content-Length", "0"))
            if size < 2 or size > 256 * 1024:
                raise dispatch_config.ConfigError("invalid request size")
            body = json.loads(self.rfile.read(size).decode("utf-8"))
            if not isinstance(body, dict):
                raise dispatch_config.ConfigError("JSON object required")
            if body.get("scope") not in (None, "user"):
                raise dispatch_config.ConfigError("only global configuration is supported")
            destination = dispatch_config.save(body["config"])
            self._json(200, {"saved": str(destination)})
        except (KeyError, ValueError, OSError, UnicodeError, dispatch_config.ConfigError) as exc:
            self._json(400, {"error": str(exc)})


def serve(project_root: str | Path | None = None, *, open_browser: bool = True) -> None:
    """Serve global settings; project_root is a deprecated ignored argument."""
    del project_root
    server = ThreadingHTTPServer(("127.0.0.1", 0), ControlHandler)
    server.token = secrets.token_urlsafe(24)
    query = urllib.parse.urlencode({"token": server.token})
    url = f"http://127.0.0.1:{server.server_port}/?{query}"
    if open_browser:
        threading.Timer(0.2, lambda: webbrowser.open(url)).start()
    print(url, flush=True)
    server.serve_forever()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Open the global mb-dispatch configuration page")
    parser.add_argument("--project-root", type=Path, help="deprecated compatibility option; ignored")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    try:
        serve(args.project_root, open_browser=not args.no_browser)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
