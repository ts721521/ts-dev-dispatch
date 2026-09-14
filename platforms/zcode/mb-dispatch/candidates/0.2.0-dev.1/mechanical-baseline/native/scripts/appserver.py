# -*- coding: utf-8 -*-
"""appserver.py — ZCode app-server 协议客户端（工单 #50 / R-THINK-1）。

zcode.cjs app-server 逆向结论（2026-08-27 实测，证据见 _dispatch/t50-evidence/）：
  帧格式：stdio NDJSON，每行一条 JSON——请求 {id,method,params} / 通知 {method,params} /
          响应 {id,result} / 错误 {id,error{code,message,data}}。
  关键方法：workspace/upsertModelProvider、session/create、session/resume、
          session/subscribe（必须先订才会推 session/event）、session/send、
          session/setThoughtLevel、session/close。
  思考控制：session/create/resume 的 thoughtLevel ∈ {low,high,max}（GLM-5.3 系）。
  ⚠ 生效前提：provider 必须是 openai-compatible 格式（apiFormat=openai-chat-completions，
    baseURL 走 /api/coding/paas/v4），否则 anthropic 适配器丢弃 openaiCompatible 命名空间的
    reasoningEffort（builtin:bigmodel-coding-plan 即 /api/anthropic，档位不上 wire）。
  ⚠ resume 红线：env 注入的 ZCODE_MODEL provider 不落 workspace registry，跨进程
    session/resume 后 send 报 -32031 ZCODE_RUNTIME_MODEL_UNAVAILABLE；必须先
    workspace/upsertModelProvider 再 resume（实测 upsert+resume 记忆/档位恢复正常）。
  #183 workspace 隔离：workspaceKey 改为每次 spawn 独立的合成键 mb-dispatch-<issue>-<ts>
    （workspacePath 仍是真实 cwd，文件操作不受影响）——与客户端/主会话的 workspace
    命名空间彻底解耦。背景结论（2026-08-29 逆向+实测，证据 _dispatch/t183-evidence/）：
    v2 config.json 只有 provider 注册表、无模型选择字段；其唯一写者=桌面客户端主进程
    （enqueueWrite 串行队列）；CLI 侧只有 ~/.zcode/cli/config.json 与工程 .zcode/config.json
    两个写点；协调人「切模型被切回」=客户端会话快照恢复时 modelCurrent 压制 UI modelHint
    （客户端自有行为，与 dispatch 无关——E1b/E2 工人全程实测 config 零写入）。

worker 模式（spawn.py 调用）：
  python appserver.py --cwd <工作树> --model GLM-5.3 --thought max \
      --prompt-file <工单卡> [--resume <sessionId>] --log <session.log> \
      --runs <runs.json> --issue <num> [--provider <池名>]
  流程：upsert provider → create/resume(thoughtLevel) → subscribe → send →
        事件流写日志（脱敏）→ turn.completed 后把实际生效档位/usage 回写 runs.json → 退出。
  退出码：0=回合完成；2=协议/启动失败；3=回合异常结束。
  #131：--provider 指定轮换池（spawn.py resolve_provider 统一选池后传入池名），
    凭据按池名现读 v2 config builtin:<池名>；注册 id 恒为 PROVIDER_ID 不随池变——
    session/resume 时同 id 重新 upsert 即把旧会话重指到本轮池（换池续跑不炸）。
"""
import argparse
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ZCODE_CJS = r"C:\Users\admin\AppData\Local\Programs\ZCode\resources\glm\zcode.cjs"
V2_CONFIG = r"C:\Users\admin\.zcode\v2\config.json"
PROVIDER_ID = "bigmodel-oc"  # 注册 id 恒定：换池续跑时同 id 重 upsert 即重指凭据（#131）
LEVELS = ["low", "high", "max"]
# 模型档位支持（config catalog 实测）：GLM-5.3 / GLM-5.3-Flash 三档；5.2 无思考。
MODEL_LEVELS = {"GLM-5.3": LEVELS, "GLM-5.3-Flash": LEVELS}

REDACT = re.compile(
    r'"(authorization|x-api-key|apikey|api_key)"\s*:\s*"[^"]*"', re.I)
# C3 修复：inline secret 容器（{"source":"inline","value":"<KEY>"}）与认证头形态（v1 只拦字符串值形态，对象形态穿透）
REDACT2 = re.compile(
    r'("value"\s*:\s*"[^"]{8,}")|(Bearer|Basic)\s+[A-Za-z0-9+/=]{16,}', re.I)


def scrub(s: str) -> str:
    return REDACT2.sub("<REDACTED>", REDACT.sub(r'"\1":"<REDACTED>"', s))


def load_provider_opts(provider: str) -> tuple[str, str]:
    """按池名读 v2 config：返回 (apiKey, openai 兼容 baseURL)。
    查找先试原键再试 builtin: 前缀（#135：池条目裸 UUID 键与 builtin: 名两形态并存）。
    URL 推导：存储端点同主机换 /api/coding/paas/v4——思考档只在 openai-chat-completions
    格式上 wire（见头注）；bigmodel-coding-plan 推导结果与 #131 前的硬编码常量一致。
    凭据只读不落盘、不经 CLI 传递（spawn.py 只传池名）。"""
    cfg = json.load(open(V2_CONFIG, encoding="utf-8"))["provider"]
    opts = next((cfg[k]["options"] for k in (provider, f"builtin:{provider}")
                 if cfg.get(k, {}).get("options", {}).get("apiKey")), None)
    if opts is None:
        raise RuntimeError(f"v2 config 找不到池 {provider} 的凭据（原键与 builtin: 前缀均无/无 apiKey）")
    base = opts.get("baseURL", "https://open.bigmodel.cn/api/anthropic")
    m = re.match(r"(https?://[^/]+)", base)
    return opts["apiKey"], f"{m.group(1) if m else base}/api/coding/paas/v4"


class AppServerClient:
    """单连接 app-server 客户端：NDJSON 帧收发 + 反向请求自动应答。"""

    def __init__(self, cwd: str, env: dict | None = None):
        self.proc = subprocess.Popen(
            ["node", ZCODE_CJS, "app-server", "--cwd", cwd],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env or os.environ.copy(), cwd=cwd)
        self.q: queue.Queue = queue.Queue()
        self.events: list[dict] = []
        self._id = 0
        self.on_event = None  # 可选回调(msg_dict)
        threading.Thread(target=self._pump, args=(self.proc.stdout,), daemon=True).start()
        threading.Thread(target=self._pump_err, daemon=True).start()

    def _pump(self, stream):
        for raw in stream:
            try:
                self.q.put(json.loads(raw.decode("utf-8", errors="replace")))
            except json.JSONDecodeError:
                pass

    def _pump_err(self):
        # stderr 仅计数，不落内容（防遥测串流里的意外敏感信息）
        for _ in self.proc.stderr:
            pass

    def send(self, method: str, params: dict | None = None) -> int:
        self._id += 1
        msg = {"id": self._id, "method": method}
        if params is not None:
            msg["params"] = params
        self.proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        self.proc.stdin.flush()
        return self._id

    def _autorespond(self, msg: dict) -> None:
        if msg.get("method") == "session/requestRuntimePreferences":
            reply = {"id": msg["id"], "result": {
                "nativeSearchEnhancementsEnabled": True, "memoryEnabled": False,
                "askUserQuestionAutoResolutionEnabled": True,
                "modelContextBudgetStrategy": "preflight-v1"}}
        else:
            reply = {"id": msg["id"],
                     "error": {"code": -32601, "message": "not supported by mb-dispatch client"}}
        self.proc.stdin.write((json.dumps(reply) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def recv(self, timeout: float):
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return None

    def wait_result(self, rid: int, timeout: float = 120):
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = self.recv(max(1, deadline - time.time()))
            if msg is None:
                continue
            if "method" in msg and "id" in msg and isinstance(msg["id"], str):
                self._autorespond(msg)
                continue
            if msg.get("id") == rid and ("result" in msg or "error" in msg):
                return msg
            self._stash(msg)
        return None

    def _stash(self, msg: dict) -> None:
        self.events.append(msg)
        if self.on_event:
            try:
                self.on_event(msg)
            except Exception:  # noqa: BLE001 — 回调异常不阻断收包
                pass

    def wait_turn(self, input_id: str, timeout: float, idle_timeout: float = 900):
        """等到指定 inputId 的 turn.completed；idle_timeout 秒无任何消息则放弃。"""
        deadline = time.time() + timeout
        last_msg = time.time()
        while time.time() < deadline:
            msg = self.recv(5)
            if msg is None:
                if time.time() - last_msg > idle_timeout:
                    return None
                continue
            last_msg = time.time()
            if "method" in msg and "id" in msg and isinstance(msg["id"], str):
                self._autorespond(msg)
                continue
            self._stash(msg)
            if msg.get("method") == "session/event":
                p = msg["params"]
                if p.get("type") == "turn.completed" and \
                        p.get("payload", {}).get("inputId") == input_id:
                    return p["payload"]
                if p.get("type") == "turn.failed":
                    return {"__failed__": True, **p.get("payload", {})}
        return None

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=15)
        except Exception:  # noqa: BLE001
            self.proc.kill()


def workspace_identity(cwd: str, issue: int | None, now: str | None = None,
                       pid: int | None = None) -> dict:
    """#183：每次 spawn 独立的合成 workspaceKey（mb-dispatch-<issue|adhoc>-<ts>-<pid>），
    workspacePath 保持真实 cwd——协议注册与客户端/主会话的 workspace 命名空间解耦，
    复现「切模型被切回」的竞争面被移除（防御性隔离：A 已证明 dispatch 本就不写 config）。
    pid 入键防同秒并发 spawn 撞键；now/pid 可注入（自测用）。"""
    tag = str(issue) if issue else "adhoc"
    ts = now or time.strftime("%Y%m%d-%H%M%S")
    return {"workspacePath": cwd,
            "workspaceKey": f"mb-dispatch-{tag}-{ts}-{pid or os.getpid()}"}


def upsert_provider(app: AppServerClient, ws: dict, api_key: str, base_url: str) -> dict:
    """注册 openai-compatible provider（进程内 registry；含三档 reasoning 映射）。#183 起
    workspace 由调用方传入合成键（workspace_identity），不再用真实 cwd 作注册键。"""
    params = {
        "workspace": ws,
        "provider": {
            "providerId": PROVIDER_ID,
            "kind": "openai-compatible",
            "apiFormat": "openai-chat-completions",
            "label": "BigModel OpenAI 兼容（mb-dispatch）",
            "baseURL": base_url,
            "apiKey": {"source": "inline", "value": api_key},
            "models": [{
                "modelId": mid,
                "label": mid,
                "contextWindow": 1000000,
                "maxOutputTokens": 128000,
                "reasoning": {
                    "enabled": True,
                    "levels": [{"value": lv, "label": lv} for lv in lvls],
                    "defaultLevel": "max",
                    "providerOptionsByLevel": {
                        lv: {"openaiCompatible": {"reasoningEffort": lv}} for lv in lvls},
                },
            } for mid, lvls in MODEL_LEVELS.items()],
        },
    }
    rid = app.send("workspace/upsertModelProvider", params)
    r = app.wait_result(rid, timeout=60)
    if not r or "error" in r:
        raise RuntimeError(f"upsertModelProvider 失败: {scrub(json.dumps(r, ensure_ascii=False))[:300]}")
    return r["result"]


def open_session(app: AppServerClient, ws: dict, model: str, thought: str,
                 resume: str | None):
    """create 或 resume；返回 (sessionId, settings.thoughtLevel, session.model)。#183 起
    workspace 用合成键（同一次 worker 内 upsert/create/resume 三帧共用一个键）。"""
    if resume:
        rid = app.send("session/resume", {"sessionId": resume, "workspace": ws})
    else:
        rid = app.send("session/create", {
            "workspace": ws,
            "model": {"providerId": PROVIDER_ID, "modelId": model},
            "thoughtLevel": thought, "mode": "yolo", "titleGenerationEnabled": False})
    r = app.wait_result(rid, timeout=180)
    if not r or "error" in r:
        raise RuntimeError(f"session/{'resume' if resume else 'create'} 失败: "
                           f"{scrub(json.dumps(r, ensure_ascii=False))[:300]}")
    res = r["result"]
    sess = res.get("sessionId") or res.get("session", {}).get("sessionId")
    settings = res.get("settings", {})
    return sess, settings.get("thoughtLevel", {}), settings.get("model", {})


def worker(args) -> int:
    cwd = str(Path(args.cwd).resolve())
    log_path = Path(args.log)
    prompt = Path(args.prompt_file).read_text(encoding="utf-8")
    api_key, base_url = load_provider_opts(args.provider)
    env = {k: v for k, v in os.environ.items()
           if k not in ("ZCODE_MODEL", "ZCODE_BASE_URL")}  # 防串档：档位只走协议

    thought = args.thought
    if thought not in LEVELS:
        print(f"[appserver] 非法档位 {thought}（可选 {LEVELS}）", flush=True)
        return 2

    log_path.parent.mkdir(parents=True, exist_ok=True)
    lf = log_path.open("w", encoding="utf-8")

    def note(s):
        lf.write(f"[{time.strftime('%H:%M:%S')}] {s}\n")
        lf.flush()

    app = AppServerClient(cwd, env=env)
    ws = workspace_identity(cwd, args.issue)  # #183：合成键，本次 spawn 内三帧共用
    try:
        upsert_provider(app, ws, api_key, base_url)
        note(f"provider upserted: {PROVIDER_ID} <- pool {args.provider} -> {base_url} "
             f"workspaceKey={ws['workspaceKey']}")

        sess, tl, model_now = open_session(app, ws, args.model, thought, args.resume)
        if sess:
            _write_runs(args, sess, tl.get("current"), None, "running")  # C2：会话一建立即落 id
        effective = tl.get("current")
        note(f"session {'resumed' if args.resume else 'created'}: {sess} "
             f"model={model_now.get('providerId')}/{model_now.get('modelId')} "
             f"thoughtLevel={effective} (请求={thought})")
        if effective != thought:
            note(f"⚠ 实际生效档位 {effective} ≠ 请求 {thought}")

        rid = app.send("session/subscribe", {"sessionId": sess, "includeSnapshot": False,
                                             "deliveryKind": "desktop-continuous"})
        app.wait_result(rid)

        def on_event(msg):
            if msg.get("method") == "session/event":
                p = msg["params"]
                t = p.get("type")
                if t == "model.streaming":
                    return  # 增量流不落日志（体量+噪声）
                lf.write(scrub(json.dumps(p, ensure_ascii=False)) + "\n")
                lf.flush()
            elif msg.get("method") == "state.updated":
                lf.write(scrub(json.dumps(msg.get("params", {}), ensure_ascii=False)) + "\n")

        app.on_event = on_event
        input_id = f"mbd-{int(time.time())}"
        rid = app.send("session/send", {"sessionId": sess, "content": prompt, "inputId": input_id})
        r = app.wait_result(rid, timeout=120)
        if not r or "error" in r:
            note(f"send 被拒: {scrub(json.dumps(r, ensure_ascii=False))[:300]}")
            return 2
        note("prompt accepted，等待回合完成……")

        tc = app.wait_turn(input_id, timeout=args.max_seconds, idle_timeout=args.idle_timeout)
        if tc is None:
            note("回合未完成（超时/静默）")
            _write_runs(args, sess, effective, None, "timeout")
            return 3
        if tc.get("__failed__"):
            note(f"回合失败: {scrub(json.dumps(tc, ensure_ascii=False))[:300]}")
            _write_runs(args, sess, effective, tc, "failed")
            return 3
        u = tc.get("usage", {})
        note(f"turn.completed: response前120字={str(tc.get('response'))[:120]!r} "
             f"reasoningTokens={u.get('reasoningTokens')} outputTokens={u.get('outputTokens')} "
             f"totalTokens={u.get('totalTokens')} duration={tc.get('duration')}ms "
             f"resultType={tc.get('resultType')}")
        _write_runs(args, sess, effective, tc, "done")
        try:
            rid_close = app.send("session/close", {"sessionId": sess})
            app.wait_result(rid_close, timeout=5)
        except Exception:  # noqa: BLE001 — 关闭失败不影响交付判定
            pass
        return 0
    finally:
        try:
            lf.close()
        except Exception:  # noqa: BLE001
            pass
        app.close()


def _write_runs(args, sess, effective, turn_payload, status):
    """把实际生效档位与 usage 摘要回写 runs.json（HUD 数据源）。
    #195 A1：--runs-key 指定旁支键（如 "195-review"）——T3 预审席与工人会话账目隔离，
    严禁覆盖工人条目的 sessionId/turnStatus（返工记忆链与 DEAD-CHECK 判据）。"""
    if not args.runs or not args.issue:
        return
    key = getattr(args, "runs_key", None) or str(args.issue)
    p = Path(args.runs)
    try:
        runs = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        e = runs.get(key, {})
        e["sessionId"] = sess
        e["thoughtLevel"] = effective
        e["turnStatus"] = status
        # #718 M-3：finishedAt 只在终态落——C2 创建写（status="running"）早盖完工
        # 时刻，台账出现「finishedAt=创建+3s 而 turnStatus=running」矛盾态且会话
        # 崩溃时永远停在假完工时刻（2026-09-13 窗 650/663/687-review 三条实锤：
        # 台账 +3s/+8s/+9s，日志实证实际跑满 15.5/14.7min 或仍在干活）
        if status != "running":
            e["finishedAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
        if turn_payload:
            u = turn_payload.get("usage", {}) or {}
            e["usage"] = {k: u.get(k) for k in
                          ("inputTokens", "outputTokens", "totalTokens", "reasoningTokens",
                           "cacheReadTokens", "toolCallCount") if k in u}
            if "toolCallCount" in turn_payload:
                e["usage"]["toolCallCount"] = turn_payload.get("toolCallCount")
        runs[key] = e
        p.write_text(json.dumps(runs, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 — 回写失败不掩盖主流程退出码
        print(f"[appserver] runs.json 回写失败: {exc}", flush=True)


def _self_test() -> int:
    """#718 M-3 离线自检（不触网不 spawn）：_write_runs 终态才落 finishedAt。"""
    import tempfile
    ok = True
    with tempfile.TemporaryDirectory(prefix="mb-appserver-selftest-") as td:
        runs = Path(td) / "runs.json"
        ns = argparse.Namespace(runs=str(runs), issue=650, runs_key="650-review")
        _write_runs(ns, "sess_x", "max", None, "running")  # C2 创建写
        d = json.loads(runs.read_text(encoding="utf-8"))["650-review"]
        c1 = "finishedAt" not in d and d["turnStatus"] == "running" and d["sessionId"] == "sess_x"
        print(f"[SELF-TEST] C2 创建写不落 finishedAt（#718 M-3）: {'PASS' if c1 else 'FAIL'}")
        ok &= c1
        _write_runs(ns, "sess_x", "max",
                    {"usage": {"outputTokens": 27955}, "toolCallCount": 55}, "done")
        d = json.loads(runs.read_text(encoding="utf-8"))["650-review"]
        c2 = ("finishedAt" in d and d["turnStatus"] == "done"
              and d.get("usage", {}).get("outputTokens") == 27955)
        print(f"[SELF-TEST] 终态写落 finishedAt+usage（既有行为不回归）: {'PASS' if c2 else 'FAIL'}")
        ok &= c2
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="ZCode app-server 协议客户端/worker")
    ap.add_argument("--cwd",
                    help="工作树（worker 模式必填；--self-test 豁免）")
    ap.add_argument("--model", default="GLM-5.3")
    ap.add_argument("--thought", default="max", choices=LEVELS)
    ap.add_argument("--provider", default="bigmodel-coding-plan",
                    help="轮换池名（spawn.py resolve_provider 统一选池后传入；缺省=原保底池）")
    ap.add_argument("--prompt-file")
    ap.add_argument("--resume")
    ap.add_argument("--log")
    ap.add_argument("--runs")
    ap.add_argument("--issue", type=int)
    ap.add_argument("--runs-key",
                    help="#195 A1：runs.json 键名（缺省=str(--issue)）；预审席等旁支会话"
                         "用独立键（如 195-review），防覆盖工人会话 sessionId/turnStatus")
    ap.add_argument("--max-seconds", type=int, default=6 * 3600)
    ap.add_argument("--idle-timeout", type=int, default=1800)
    ap.add_argument("--self-test", action="store_true",
                    help="#718 M-3：离线自检（_write_runs 终态才落 finishedAt），不触网")
    args = ap.parse_args()
    if args.self_test:
        return _self_test()
    if not args.cwd:
        ap.error("--cwd 必填（worker 模式）")
    if not args.prompt_file:
        ap.error("--prompt-file 必填（worker 模式）")
    return worker(args)


if __name__ == "__main__":
    raise SystemExit(main())
