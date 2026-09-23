"""Small loopback-only editor for the global Codex dispatch configuration."""
from __future__ import annotations

import argparse
import html
import json
import os
import secrets
import tempfile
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
            disabled: bool = False, recommendation: str = "按任务难度") -> str:
    pairs = [("auto", f"推荐 · {recommendation}")] if auto else []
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


def _recommendations(config: dict, mode: str) -> dict:
    # Resolve through the launcher, without freezing tier-dependent routes.
    automatic = {**config, "modes": {}}
    tiers_by_role = {"coordinator": ("T1",), "worker": ("T0", "T1", "T2"),
                     "complex": ("T3",), "reviewer": ("T1", "T2", "T3")}
    result = {}
    for role, tiers in tiers_by_role.items():
        routes = [codex_runtime.role_route(role, mode, tier=tier, config=automatic) for tier in tiers]
        result[role] = {
            "model": " / ".join(dict.fromkeys(route[0].removeprefix("gpt-6-").upper() for route in routes)),
            "reasoning": " / ".join(dict.fromkeys(route[2].upper() for route in routes)),
        }
    return result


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
                persisted_mode: str | None = None, *, reset_all: bool = False,
                draft_error: bool = False) -> bytes:
    persisted_mode = persisted_mode or mode
    rules = _mode_rules(config, mode)
    recommendations = _recommendations(config, mode)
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
            f'<label>模型{_select(f"{role}_model", "auto" if pin else model, codex_runtime.MODELS, auto=True, disabled=pin, recommendation=recommendations[role]["model"])}</label>'
            f'<label>思考强度{_select(f"{role}_reasoning", reasoning, codex_runtime.EFFORTS, auto=True, recommendation=recommendations[role]["reasoning"])}</label>'
            + f'<small class="single-hint"{"" if pin else " hidden"}>D 模式固定使用上方单模型</small>'
            + "</div>"
        )
    mode_options = "".join(
        f'<option value="{item}"{" selected" if item == mode else ""}>'
        f'{html.escape(MODE_LABELS[item])}</option>' for item in codex_runtime.MODES
    )
    notice = f'<p class="notice{" error" if draft_error else ""}">{html.escape(message)}</p>' if message else ""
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
.secondary{{background:transparent;color:inherit;border:1px solid #8886;padding:8px 12px}}.actions{{display:flex;gap:12px;align-items:center;flex-wrap:wrap}}.role select{{width:100%;min-width:0}}.role{{min-width:0}}
.notice{{background:#16853b22;border:1px solid #16853b66;padding:10px;border-radius:8px}}.error{{background:#b4231822;border-color:#b4231866}}
</style></head><body>
<h1>Codex · dev-dispatch</h1>
<p class="muted">全局配置：{html.escape(str(codex_runtime.config_path()))} · 不按项目覆盖</p>
{notice}
<form method="post" action="/save?token={html.escape(token)}">
<input type="hidden" name="reset_all" value="{int(reset_all)}">
<section><h2>工作模式</h2>
<p class="muted">当前已保存：{html.escape(MODE_LABELS[persisted_mode])}</p>
<label>编辑模式（保存后设为当前）<select name="active_mode" id="active-mode">{mode_options}</select></label></section>
<section><h2>模型分级</h2><div class="grid">{tier_controls}</div></section>
<section><div class="actions"><h2>本模式的角色设置</h2><button class="secondary" type="button" id="recommend">加载本模式推荐</button></div>
<p class="muted">未覆盖的角色自动采用推荐值；多个值按任务难度分配。此按钮仅清除本模式角色覆盖，沿用上方模型分级。</p>
<div class="grid">{''.join(role_controls)}</div></section>
<div class="actions"><button type="submit">保存配置</button><button class="secondary" type="button" id="defaults">恢复全部默认配置</button></div>
<p id="draft-status" role="status" aria-live="polite" class="muted">修改先预览，点击保存才全局生效。</p>
</form>
<section><h2>当前编辑配置的路由预览</h2>
<p class="muted">主协调模型只是推荐值，不能切换当前已经运行的 Codex 主会话。</p>
<table><thead><tr><th>角色/难度</th><th>模型</th><th>思考</th></tr></thead>
<tbody id="route-preview">{_preview(config, mode)}</tbody></table></section>
<script>
const form = document.querySelector('form');
const modeSelect = document.getElementById('active-mode');
let initialMode = modeSelect.value;
const roles = {json.dumps(codex_runtime.ROLES)};
const defaults = {json.dumps(codex_runtime.validate_config({}))};
const status = document.getElementById('draft-status');
let dirty = {str(draft_error).lower()};
let previewRequest = 0;
async function refreshPreview() {{
  const request = ++previewRequest;
  try {{
    const response = await fetch('/preview?token={html.escape(token)}', {{
      method: 'POST', body: new URLSearchParams(new FormData(form))
    }});
    if (!response.ok) throw new Error('preview failed');
    const data = await response.json();
    if (request !== previewRequest) return;
    document.getElementById('route-preview').innerHTML = data.rows;
    roles.forEach(function (role) {{
      ['model', 'reasoning'].forEach(function (kind) {{
        form.elements[role + '_' + kind].querySelector('option[value="auto"]').textContent =
          '推荐 · ' + data.recommendations[role][kind];
      }});
    }});
  }} catch (error) {{
    if (request === previewRequest) {{
      document.getElementById('route-preview').textContent = '预览暂不可用';
      status.textContent = '预览失败，修改尚未保存。请重新打开配置页。';
    }}
  }}
}}
function loadRecommended() {{
  roles.forEach(function (role) {{
    form.elements[role + '_model'].value = 'auto';
    form.elements[role + '_reasoning'].value = 'auto';
    form.elements[role + '_model'].disabled = modeSelect.value === 'single-model';
  }});
  document.querySelectorAll('.single-hint').forEach(function (hint) {{
    hint.hidden = modeSelect.value !== 'single-model';
  }});
  dirty = true;
  refreshPreview();
}}
document.getElementById('recommend').addEventListener('click', function () {{
  loadRecommended();
  status.textContent = form.elements.reset_all.value === '1'
    ? '本模式已加载推荐；全部默认重置仍在草稿中，点击保存才生效。'
    : '本模式已加载推荐角色分配；其他模式及模型分级不变。点击保存生效。';
}});
document.getElementById('defaults').addEventListener('click', function () {{
  Object.keys(defaults).filter(key => key !== 'modes').forEach(function (key) {{
    form.elements[key].value = defaults[key];
  }});
  form.elements.reset_all.value = '1';
  modeSelect.value = initialMode = 'tier';
  loadRecommended();
  status.textContent = '全部默认配置已载入草稿，当前为 A 模式；点击保存才覆盖已保存配置。';
}});
form.querySelectorAll('select:not(#active-mode)').forEach(function (field) {{
  field.addEventListener('change', function () {{
    dirty = true;
    status.textContent = '有未保存的修改，路由预览已跟随当前编辑。';
    refreshPreview();
  }});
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
    reset_all = one("reset_all", "0")
    if reset_all not in ("0", "1"):
        raise ValueError("无效默认恢复选项")
    existing_modes = current.get("modes") if isinstance(current.get("modes"), dict) and reset_all != "1" else {}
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


def _save_configuration(changes: dict, mode: str) -> None:
    """Restore both preference files if an ordinary save fails; not a crash transaction."""
    previous = {}
    for path in (codex_runtime.config_path(), dispatch_mode.MODE_FILE):
        try:
            previous[path] = path.read_bytes()
        except FileNotFoundError:
            previous[path] = None
    try:
        codex_runtime.save_config(changes)
        dispatch_mode.set_mode(mode, note="config-ui")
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
    server_version = "CodexDispatchConfig/1"

    def log_message(self, _format: str, *_args) -> None:
        return

    def _authorized(self) -> bool:
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        token = query.get("token", [""])[0]
        return secrets.compare_digest(token, self.server.token)  # type: ignore[attr-defined]

    def _send(self, status: HTTPStatus, body: bytes, content_type: str = "text/html; charset=utf-8") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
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
            with self.server.config_lock:  # type: ignore[attr-defined]
                cfg = codex_runtime.load_config()
                persisted = dispatch_mode.load_mode()["mode"]
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            requested = query.get("mode", [""])[0]
            mode = requested if requested in codex_runtime.MODES else persisted
            message = "已保存并全局生效" if query.get("saved") == ["1"] else ""
            self._send(HTTPStatus.OK, render_page(
                cfg, mode, self.server.token, message, persisted  # type: ignore[attr-defined]
            ))
        except (OSError, ValueError, codex_runtime.ConfigError) as exc:
            self._send(HTTPStatus.INTERNAL_SERVER_ERROR, html.escape(str(exc)).encode())

    def do_POST(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if path not in ("/save", "/preview") or not self._authorized():
            self._send(HTTPStatus.FORBIDDEN, b"forbidden")
            return
        draft = None
        reset_all = False
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0 or size > 64 * 1024:
                raise ValueError("请求大小无效")
            form = urllib.parse.parse_qs(self.rfile.read(size).decode("utf-8"), keep_blank_values=True)
            with self.server.config_lock:  # type: ignore[attr-defined]
                current = codex_runtime.load_config()
                mode, changes = _parse_changes(form, current)
                draft = {**current, **changes}
                reset_all = form.get("reset_all") == ["1"]
                if path == "/save":
                    _save_configuration(changes, mode)
            if path == "/preview":
                body = json.dumps({"rows": _preview(draft, mode), "recommendations": _recommendations(draft, mode)})
                self._send(HTTPStatus.OK, body.encode("utf-8"), "application/json; charset=utf-8")
                return
            self._redirect(mode)
        except (UnicodeError, OSError, ValueError, codex_runtime.ConfigError) as exc:
            try:
                with self.server.config_lock:  # type: ignore[attr-defined]
                    persisted = dispatch_mode.load_mode()["mode"]
                    cfg = draft if draft is not None else codex_runtime.load_config()
                body = render_page(
                    cfg, mode if draft is not None else persisted, self.server.token,  # type: ignore[attr-defined]
                    f"保存失败：{exc}" + ("。编辑草稿已保留，可重试。" if draft is not None else ""), persisted,
                    reset_all=reset_all, draft_error=draft is not None,
                )
            except (KeyError, OSError, ValueError):
                body = html.escape(str(exc)).encode("utf-8")
            self._send(HTTPStatus.BAD_REQUEST, body)


def make_server(port: int = 0, token: str | None = None) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), ConfigHandler)
    server.token = token or secrets.token_urlsafe(24)  # type: ignore[attr-defined]
    server.config_lock = threading.Lock()  # type: ignore[attr-defined]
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
