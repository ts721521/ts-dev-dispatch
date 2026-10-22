"""Local, global Codex schemes: editing is separate from applying."""
from __future__ import annotations

import argparse
import json
import os
import secrets
import tempfile
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import codex_runtime
import config_profiles
import dispatch_mode

MODE_LABELS = {"tier": "A · 均衡分级", "flash-all": "B · 快速执行、重点审查",
               "flash-everything": "C · 全快速、允许升级", "single-model": "D · 固定单模型"}
MODE_DESCRIPTIONS = {"tier": "日常开发推荐，按任务难度分配模型。",
                     "flash-all": "执行优先速度，审查使用更强模型。",
                     "flash-everything": "各角色优先快速模型，困难时可升级。",
                     "single-model": "执行侧固定单模型，审查仍按难度分级。"}
ROLE_LABELS = {"coordinator": "协调", "worker": "执行", "complex": "复杂任务", "reviewer": "独立审查"}
TIER_LABELS = {"T0": "简单", "T1": "普通", "T2": "较难", "T3": "复杂"}
TEMPLATE = Path(__file__).resolve().parent.parent / "assets/config_ui.html"


def builtin_profiles() -> list[dict]:
    return [{"id": "builtin:" + mode, "name": MODE_LABELS[mode], "mode": mode,
             "config": codex_runtime.validate_config({}), "builtin": True}
            for mode in codex_runtime.MODES]


def _normalized(config: dict) -> dict:
    result = codex_runtime.validate_config(config)
    result["modes"] = {
        mode: {role: {key: value for key, value in rule.items()
                      if (key != "prompt" and value != "auto") or
                      (key == "prompt" and value.strip() and value != codex_runtime.DEFAULT_ROLE_PROMPTS[role])}
               for role, rule in roles.items()}
        for mode, roles in result["modes"].items()}
    result["modes"] = {mode: {r: rule for r, rule in roles.items() if rule}
                       for mode, roles in result["modes"].items()}
    result["modes"] = {mode: roles for mode, roles in result["modes"].items() if roles}
    return result


def state() -> dict:
    config = codex_runtime.load_config()
    saved = dispatch_mode.load_mode()
    profiles = builtin_profiles() + config_profiles.load_profiles()
    requested = saved["note"].removeprefix("profile:") if saved["note"].startswith("profile:") else ""
    matches = [p for p in profiles if p["mode"] == saved["mode"] and _normalized(p["config"]) == _normalized(config)]
    active = next((p for p in matches if p["id"] == requested), matches[0] if matches else None)
    try:
        version = json.loads((Path(__file__).resolve().parents[3] / "RELEASE.json").read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        version = "开发版"
    return {"active": {"id": active["id"] if active else "current",
                       "name": active["name"] if active else "我的当前配置",
                       "mode": saved["mode"], "config": config},
            "profiles": profiles, "models": codex_runtime.MODELS, "efforts": codex_runtime.EFFORTS,
            "modes": MODE_LABELS, "descriptions": MODE_DESCRIPTIONS, "roles": ROLE_LABELS,
            "prompts": codex_runtime.DEFAULT_ROLE_PROMPTS, "version": version,
            "config_path": str(codex_runtime.config_path())}


def preview(config: dict, mode: str) -> dict:
    rows = []
    for role, tiers in (("coordinator", ("T1",)), ("worker", ("T0", "T1", "T2")),
                        ("complex", ("T3",)), ("reviewer", ("T1", "T2", "T3"))):
        for tier in tiers:
            model, _, effort = codex_runtime.role_route(role, mode, tier, config=config)
            rows.append({"role": role, "label": ROLE_LABELS[role], "difficulty": TIER_LABELS[tier],
                         "model": model, "reasoning": effort})
    return {"rows": rows}


def render_page() -> bytes:
    # Saved user text cannot terminate the data script element.
    payload = json.dumps(state(), ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return TEMPLATE.read_text(encoding="utf-8").replace("__INITIAL_STATE__", payload).encode("utf-8")


def _save_configuration(changes: dict, mode: str, profile_id: str = "current") -> None:
    """Restore both preference files after an ordinary save failure."""
    previous = {}
    for path in (codex_runtime.config_path(), dispatch_mode.MODE_FILE):
        try:
            previous[path] = path.read_bytes()
        except FileNotFoundError:
            previous[path] = None
    try:
        codex_runtime.save_config(changes)
        dispatch_mode.set_mode(mode, note="profile:" + profile_id)
    except (OSError, ValueError) as exc:
        failures = []
        for path, data in previous.items():
            temporary = None
            try:
                if data is None:
                    path.unlink(missing_ok=True)
                elif not path.exists() or path.read_bytes() != data:
                    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                        temporary = stream.name
                        stream.write(data)
                    os.replace(temporary, path)
            except OSError:
                failures.append(path.name)
            finally:
                if temporary and os.path.exists(temporary):
                    try:
                        os.unlink(temporary)
                    except OSError:
                        failures.append(path.name + "（临时文件）")
        if failures:
            raise OSError(f"{exc}；原配置恢复未完成：{', '.join(failures)}，请检查文件权限") from exc
        raise


class ConfigHandler(BaseHTTPRequestHandler):
    server_version = "CodexDispatchConfig/2"

    def log_message(self, _format: str, *_args) -> None:
        return

    def _authorized(self) -> bool:
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        return secrets.compare_digest(query.get("token", [""])[0], self.server.token)

    def _send(self, status: HTTPStatus, body: bytes, content_type: str = "application/json; charset=utf-8") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload: dict, status: HTTPStatus = HTTPStatus.OK) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def do_GET(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if not self._authorized():
            self._json({"error": "请从桌面快捷方式重新打开配置界面"}, HTTPStatus.FORBIDDEN)
            return
        try:
            if path == "/health":
                self._json({"app": "codex-dev-dispatch"})
            elif path in ("/", "/api/state"):
                with self.server.config_lock:
                    if path == "/":
                        self._send(HTTPStatus.OK, render_page(), "text/html; charset=utf-8")
                    else:
                        self._json(state())
            else:
                self._json({"error": "页面不存在"}, HTTPStatus.NOT_FOUND)
        except (OSError, ValueError) as exc:
            self._json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if not self._authorized():
            self._json({"error": "请从桌面快捷方式重新打开配置界面"}, HTTPStatus.FORBIDDEN)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 2 * 1024 * 1024:
                raise ValueError("请求大小无效")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise TypeError("配置请求必须是对象")
            with self.server.config_lock:
                if path == "/api/delete":
                    config_profiles.delete_profile(data.get("id"))
                    result = {"state": state()}
                elif path in ("/api/apply", "/api/profiles", "/api/preview"):
                    mode = data.get("mode")
                    if mode not in codex_runtime.MODES:
                        raise ValueError("请选择 A/B/C/D 调度方式")
                    config = codex_runtime.validate_config(data.get("config"))
                    if path == "/api/preview":
                        result = preview(config, mode)
                    elif path == "/api/profiles":
                        record = config_profiles.save_profile(data.get("name"), mode, config, data.get("id"))
                        result = {"profile": record, "state": state()}
                    else:
                        profile_id = data.get("id", "current")
                        allowed = {p["id"] for p in builtin_profiles() + config_profiles.load_profiles()} | {"current"}
                        if not isinstance(profile_id, str) or profile_id not in allowed:
                            raise ValueError("方案已变更，请重新选择")
                        _save_configuration(config, mode, profile_id)
                        result = {"state": state()}
                else:
                    self._json({"error": "操作不存在"}, HTTPStatus.NOT_FOUND)
                    return
            self._json(result)
        except (OSError, ValueError, TypeError) as exc:
            self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)


def make_server(port: int = 0, token: str | None = None) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), ConfigHandler)
    server.token = token or secrets.token_urlsafe(24)
    server.config_lock = threading.Lock()
    return server


def main(argv: list[str] | None = None) -> int:
    import config_launcher
    parser = argparse.ArgumentParser(description="Codex dev-dispatch 全局方案")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args(argv)
    return config_launcher.run(make_server, port=args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    raise SystemExit(main())
