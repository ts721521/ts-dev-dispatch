"""Small loopback-only editor for the global Codex dispatch configuration."""
from __future__ import annotations

import argparse
import html
import json
import secrets
import threading
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import codex_runtime
import dispatch_mode

MODE_LABELS = {
    "tier": "A · 均衡分级（推荐）",
    "flash-all": "B · 快速执行、重点审查",
    "flash-everything": "C · 全快速、允许升级",
    "single-model": "D · 固定单模型",
}
ROLE_LABELS = {
    "coordinator": "协调",
    "worker": "执行",
    "complex": "复杂任务",
    "reviewer": "独立审查",
}
TIER_FIELDS = (
    ("fast_model", "快速模型"),
    ("standard_model", "主力模型"),
    ("strong_model", "强模型"),
    ("single_model", "D 模式模型"),
)


def _select(name: str, value: str, choices: tuple[str, ...], *, auto: bool = False,
            disabled: bool = False) -> str:
    pairs = [("auto", "自动")] if auto else []
    pairs.extend((choice, choice.removeprefix("gpt-6-").upper()) for choice in choices)
    rendered = "".join(
        f'<option value="{html.escape(raw)}"{" selected" if raw == value else ""}>'
        f'{html.escape(label)}</option>' for raw, label in pairs
    )
    suffix = " disabled" if disabled else ""
    return f'<select name="{html.escape(name)}"{suffix}>{rendered}</select>'


def _mode_rules(config: dict, mode: str) -> dict:
    modes = config.get("modes") if isinstance(config.get("modes"), dict) else {}
    rules = modes.get(mode) if isinstance(modes.get(mode), dict) else {}
    return rules


def _preview(config: dict, mode: str) -> str:
    requests = [
        ("coordinator", "T1", "主协调（推荐值）"),
        ("worker", "T0", "执行 T0"),
        ("worker", "T1", "执行 T1"),
        ("worker", "T2", "执行 T2"),
        ("complex", "T3", "复杂任务 T3"),
        ("reviewer", "T1", "独立审查 T1"),
        ("reviewer", "T2", "独立审查 T2"),
        ("reviewer", "T3", "独立审查 T3"),
    ]
    rows = []
    for role, tier, label in requests:
        model, _turns, effort = codex_runtime.role_route(
            role, mode, tier=tier, config=config
        )
        rows.append(
            "<tr>"
            f"<td>{html.escape(label)}</td><td>{html.escape(model)}</td>"
            f"<td>{html.escape(effort)}</td>"
            "</tr>"
        )
    return "".join(rows)


def render_page(config: dict, mode: str, token: str, message: str = "",
                persisted_mode: str | None = None) -> bytes:
    persisted_mode = persisted_mode or mode
    rules = _mode_rules(config, mode)
    tier_controls = "".join(
        f'<label>{label}{_select(key, str(config[key]), codex_runtime.MODELS)}</label>'
        for key, label in TIER_FIELDS
    )
    role_controls = []
    for role in codex_runtime.ROLES:
        rule = rules.get(role) if isinstance(rules.get(role), dict) else {}
        model = str(rule.get("model", "auto"))
        reasoning = str(rule.get("reasoning", "auto"))
        pin = mode == "single-model"
        role_controls.append(
            '<div class="role">'
            f'<strong>{ROLE_LABELS.get(role, role)}</strong>'
            f'<label>模型{_select(f"{role}_model", "auto" if pin else model, codex_runtime.MODELS, auto=True, disabled=pin)}</label>'
            f'<label>思考强度{_select(f"{role}_reasoning", reasoning, codex_runtime.EFFORTS, auto=True)}</label>'
            + ("<small>D 模式固定使用上方单模型</small>" if pin else "")
            + "</div>"
        )
    mode_options = "".join(
        f'<option value="{item}"{" selected" if item == mode else ""}>'
        f'{html.escape(MODE_LABELS[item])}</option>' for item in codex_runtime.MODES
    )
    notice = f'<p class="notice">{html.escape(message)}</p>' if message else ""
    page = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Codex dev-dispatch 配置</title>
<style>
:root{{color-scheme:light dark;font:15px system-ui,sans-serif}}body{{max-width:1000px;margin:32px auto;padding:0 20px}}
h1{{margin-bottom:4px}}.muted,small{{color:#777}}section{{border:1px solid #8886;border-radius:12px;padding:18px;margin:18px 0}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px}}label{{display:grid;gap:5px}}
select,button{{font:inherit;padding:8px;border-radius:7px;border:1px solid #888}}.role{{display:grid;gap:9px;border:1px solid #8884;padding:12px;border-radius:9px}}
button{{background:#1677ff;color:white;border:0;padding:10px 24px;cursor:pointer}}table{{border-collapse:collapse;width:100%}}th,td{{padding:8px;border-bottom:1px solid #8884;text-align:left}}
.notice{{background:#16853b22;border:1px solid #16853b66;padding:10px;border-radius:8px}}.error{{background:#b4231822;border-color:#b4231866}}
</style></head><body>
<h1>Codex · dev-dispatch</h1>
<p class="muted">全局配置：{html.escape(str(codex_runtime.config_path()))} · 不按项目覆盖</p>
{notice}
<form method="post" action="/save?token={html.escape(token)}">
<section><h2>工作模式</h2>
<p class="muted">当前已保存：{html.escape(MODE_LABELS[persisted_mode])}</p>
<label>编辑模式（保存后设为当前）<select name="active_mode" id="active-mode">{mode_options}</select></label></section>
<section><h2>模型分级</h2><div class="grid">{tier_controls}</div></section>
<section><h2>本模式的角色设置</h2><div class="grid">{''.join(role_controls)}</div></section>
<button type="submit">保存配置</button>
</form>
<section><h2>已保存配置的实际路由预览</h2>
<p class="muted">主协调模型只是推荐值，不能切换当前已经运行的 Codex 主会话。</p>
<table><thead><tr><th>角色/难度</th><th>模型</th><th>思考</th></tr></thead>
<tbody>{_preview(config, mode)}</tbody></table></section>
<script>
const form = document.querySelector('form');
const modeSelect = document.getElementById('active-mode');
const initialMode = modeSelect.value;
let dirty = false;
form.querySelectorAll('select:not(#active-mode)').forEach(function (field) {{
  field.addEventListener('change', function () {{ dirty = true; }});
}});
modeSelect.addEventListener('change', function () {{
  if (dirty && !confirm('切换会放弃尚未保存的修改，继续吗？')) {{
    this.value = initialMode;
    return;
  }}
  dirty = false;
  location.href = '/?token={html.escape(token)}&mode=' + encodeURIComponent(this.value);
}});
form.addEventListener('submit', function () {{ dirty = false; }});
window.addEventListener('beforeunload', function (event) {{
  if (!dirty) return;
  event.preventDefault();
  event.returnValue = '';
}});
</script>
</body></html>"""
    return page.encode("utf-8")


def _parse_changes(form: dict[str, list[str]], current: dict) -> tuple[str, dict]:
    def one(name: str, default: str = "") -> str:
        values = form.get(name, [])
        return str(values[0] if values else default).strip()

    mode = one("active_mode")
    if mode not in codex_runtime.MODES:
        raise ValueError("无效工作模式")
    changes: dict = {}
    for key, _ in TIER_FIELDS:
        value = one(key)
        if value not in codex_runtime.MODELS:
            raise ValueError(f"{key} 不是可用的 GPT-6 模型")
        changes[key] = value
    existing_modes = current.get("modes") if isinstance(current.get("modes"), dict) else {}
    modes = json.loads(json.dumps(existing_modes))
    selected = modes.get(mode) if isinstance(modes.get(mode), dict) else {}
    selected = dict(selected)
    for role in codex_runtime.ROLES:
        model = one(f"{role}_model", "auto")
        reasoning = one(f"{role}_reasoning", "auto")
        if model != "auto" and model not in codex_runtime.MODELS:
            raise ValueError(f"{role} 模型无效")
        if reasoning != "auto" and reasoning not in codex_runtime.EFFORTS:
            raise ValueError(f"{role} 思考强度无效")
        if mode == "single-model" and model != "auto":
            raise ValueError("D 模式的角色模型必须为自动，以保持单模型固定")
        selected[role] = {"model": model, "reasoning": reasoning}
    modes[mode] = selected
    changes["modes"] = modes
    codex_runtime.validate_config({**current, **changes})
    return mode, changes


class ConfigHandler(BaseHTTPRequestHandler):
    server_version = "CodexDispatchConfig/1"

    def log_message(self, _format: str, *_args) -> None:
        return

    def _authorized(self) -> bool:
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        token = query.get("token", [""])[0]
        return secrets.compare_digest(token, self.server.token)  # type: ignore[attr-defined]

    def _send(self, status: HTTPStatus, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, mode: str) -> None:
        query = urllib.parse.urlencode({
            "token": self.server.token, "mode": mode, "saved": "1"  # type: ignore[attr-defined]
        })
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", f"/?{query}")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def do_GET(self) -> None:
        if urllib.parse.urlsplit(self.path).path != "/" or not self._authorized():
            self._send(HTTPStatus.FORBIDDEN, b"forbidden")
            return
        try:
            cfg = codex_runtime.load_config()
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            requested = query.get("mode", [""])[0]
            persisted = dispatch_mode.load_mode()["mode"]
            mode = requested if requested in codex_runtime.MODES else persisted
            message = "已保存并全局生效" if query.get("saved") == ["1"] else ""
            self._send(HTTPStatus.OK, render_page(
                cfg, mode, self.server.token, message, persisted  # type: ignore[attr-defined]
            ))
        except (OSError, ValueError, codex_runtime.ConfigError) as exc:
            self._send(HTTPStatus.INTERNAL_SERVER_ERROR, html.escape(str(exc)).encode())

    def do_POST(self) -> None:
        if urllib.parse.urlsplit(self.path).path != "/save" or not self._authorized():
            self._send(HTTPStatus.FORBIDDEN, b"forbidden")
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0 or size > 64 * 1024:
                raise ValueError("请求大小无效")
            form = urllib.parse.parse_qs(self.rfile.read(size).decode("utf-8"), keep_blank_values=True)
            current = codex_runtime.load_config()
            mode, changes = _parse_changes(form, current)
            codex_runtime.save_config(changes)
            dispatch_mode.set_mode(mode, note="config-ui")
            self._redirect(mode)
        except (UnicodeError, OSError, ValueError, codex_runtime.ConfigError) as exc:
            try:
                cfg = codex_runtime.load_config()
                mode = dispatch_mode.load_mode()["mode"]
                body = render_page(cfg, mode, self.server.token, f"保存失败：{exc}")  # type: ignore[attr-defined]
            except (KeyError, OSError, ValueError):
                body = html.escape(str(exc)).encode("utf-8")
            self._send(HTTPStatus.BAD_REQUEST, body)


def make_server(port: int = 0, token: str | None = None) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), ConfigHandler)
    server.token = token or secrets.token_urlsafe(24)  # type: ignore[attr-defined]
    return server


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Codex dev-dispatch 全局配置")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args(argv)
    server = make_server(args.port)
    host, port = server.server_address
    url = f"http://{host}:{port}/?token={server.token}"  # type: ignore[attr-defined]
    print(url, flush=True)
    if not args.no_browser:
        threading.Timer(0.1, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
