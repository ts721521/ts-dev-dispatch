# -*- coding: utf-8 -*-
"""quota_usage — 用量账本聚合器（工单 #287）：供应商×模型×角色×单号 token 统计。

数据源三层（优先级递减，工单卡口径；2026-09-01 实测取证后落地的口径修正）：
1. zcode CLI 原生日志系——`~/.zcode/cli/db/db.sqlite`（只读打开）：`model_usage`
   表=逐请求账（session/turn/provider/model/五类 token/started_at），`session` 表
   =sessionId→目录/父会话映射，全历史覆盖（2026-08-05 起），**回填天然满足**。
   ★口径修正：工单卡指定的 `zcode-YYYY-MM-DD.jsonl` 逐 turn 事件里 usage 字段全为
   "[Redacted]"（2026-09-01 实测当日 8676 条含 usage 事件 0 条数字），token 真值在
   同目录 sqlite 侧车（同一 CLI 的原生存储，未脱敏）——jsonl 仅可出调用计数。
2. `C:/Github/mb-workers/*/session.log` 尾部 usage 块（会话级累计，provider 口径）：
   兜底补漏——仅统计 db 中缺席的 sessionId，防双计；日归属=文件 mtime。
3. `runs.json`（issue↔branch↔provider↔model↔kind）：只做归属映射不产数字；
   键=<单号>-review 的 kind=t3-review → review 席。

产出 `_dispatch/usage-ledger.json`：按 日×provider×model×role×issue 聚合桶
（calls=模型请求数含重试、turns=桶内去重 turn 数、in/out/rsn/cr/cw/total 五类
token 和，total=in+out 口径=服务端 computed_total，输入含缓存读）。增量=mtime
锚点+5min TTL（db mtime 晚于账本 mtime 即提前重建）；聚合器只允许后台线程调
（HUD 渲染线程经 snapshot 读内存副本，零盘 IO——红线）。

角色归属（单号判定顺序，_resolve_role 纯函数）：
  ① runs.json sessionId 精确命中（kind=t3-review→review，issue=键前缀）；
  ② 会话目录在 mb-workers/<branch> 且 branch/段名含 t<N> → worker/该单（sessionId
     换代的 recover 续跑兜底；复审续跑经此路会计 worker——口径盲区，研报注明）；
  ③ 目录=主仓（s3d-e3d-modelbridge）或 mb-workers/_dispatch 下 → 调度席（含巡检/
     主对话；cron 巡检在调度席会话内执行，turn 账随主会话 sessionId 可辨识）；
  ④ parent_id 上溯 ≤4 代后重走①②③（subagent 会话挂回主会话）；
  ⑤ 其余 → other（非本项目工单会话，如实单列不冒充）。

脱敏红线：账本只存数字与受控枚举键（provider/model/role/issue），不存 sessionId/
路径/prompt；落盘前 `redact_secrets()` 对 JSON 全文再扫一道 Authorization/api-key/
sk- 形态（防未来字段演进带出凭据，self-test 锚点）。

用法：`python quota_usage.py`（构建/刷新账本一次，print 摘要）；`--self-test`
（样例 sqlite+session.log 桩全链断言，不触真实账本）；`--print`（只读现账本打印）。
"""
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

import quota_state  # 池名归一单源（canon/builtin: 剥 prefix/team UUID 别名）
import spawn  # #720：分支→目录短键单源（worktree_dirname；codex/ 卡层2 兜底寻日志）

DB_PATH = Path(os.environ.get("MB_USAGE_DB") or Path.home() / ".zcode/cli/db/db.sqlite")
WORKERS = Path(os.environ.get("MB_USAGE_WORKERS") or r"C:\Github\mb-workers")
LEDGER = Path(os.environ.get("MB_USAGE_LEDGER")
              or r"C:\Github\mb-workers\_dispatch\usage-ledger.json")
TTL = 300                                   # 5min（工单卡口径；渲染零盘 IO 的前提=后台线程限额）
WORKERS_MARK = "c:\\github\\mb-workers"     # 目录归属前缀指纹（小写比对；self-test 可换桩根）
MAIN_REPO_MARK = "s3d-e3d-modelbridge"      # 调度席/主对话目录指纹
REVIEW_KIND = "t3-review"
# ── 来源映射（REWORK-1 A1：来源三分离，勿合并同 host）────────────────────
# 协调人 2026-09-01 实告「bigmodel 里面有三个来源，不能都合并到一起」——v2 config
# 实况（只读核实）：builtin:bigmodel「Bigmodel - API Key」（open.bigmodel.cn，按量
# key）/ builtin:bigmodel-coding-plan「BigModel - Coding Plan」（同 host，包月）/
# builtin:bigmodel-start-plan「BigModel - Start Plan」（zcode.z.ai）——同 host 不同
# 套餐/账号必须四行分账（+opencodego）。归源按 db provider_id（=CLI 实际 apiKey/
# baseURL 身份）：
#   bigmodel-oc → BM-Plan：app-server 通道的 bigmodel openai-compatible 端点
#     （docs/dispatch/20260827-t50-appserver-protocol-evidence.md §3/§5），同
#     Coding Plan 账号，仅协议端点不同；
#   team1/Team2 归档 UUID → BM-Plan：#270 quota-probe 余额同值=同池双计实证。
SOURCE_ABBR = {
    "bigmodel": "BM-API",
    "bigmodel-coding-plan": "BM-Plan",
    "bigmodel-oc": "BM-Plan",
    "bigmodel-start-plan": "BM-Start",
    quota_state.TEAM1_ARCHIVED_KEY: "BM-Plan",
    quota_state.TEAM2_ARCHIVED_KEY: "BM-Plan",
    "opencodego": "OCG",
}
# HUD 供应商节固定行序（REWORK-1 反馈枚举序：BM-API/BM-Plan/BM-Start/OCG，余者按 tok）
SOURCE_ORDER = ("BM-API", "BM-Plan", "BM-Start", "OCG")
# 来源全称兜底（v2 config name 优先——见 source_full；start-plan 的 config name
# 笔误「BigModel- Coding Plan」经 _CONFIG_NAME_TYPO 拒之入册，实际落此处 A1 原文
# 口径修正值 Start Plan）
_SOURCE_FULL_FALLBACK = {
    "bigmodel": "Bigmodel - API Key",
    "bigmodel-coding-plan": "BigModel - Coding Plan",
    "bigmodel-oc": "BigModel - Coding Plan",
    "bigmodel-start-plan": "BigModel - Start Plan",
    quota_state.TEAM1_ARCHIVED_KEY: "BigModel - Coding Plan",
    quota_state.TEAM2_ARCHIVED_KEY: "BigModel - Coding Plan",
    "opencodego": "opencodego",
}

# B（显示语言定稿）：用量 Tab 全部标签英文
ROLE_ORDER = ("worker", "review", "dispatcher", "other")
ROLE_LABEL = {"worker": "Worker", "review": "Review",
              "dispatcher": "Dispatcher (incl. patrol)", "other": "Other"}
ROLE_CN = ROLE_LABEL  # 兼容旧名（历史调用点语义=展示标签）

# 模型名归一（db 历史大小写混存：GLM-5.3-Flash/glm-5.3-flash 等；纯函数供 self-test）
_MODEL_CANON = {"glm-5.3-flash": "GLM-5.3-Flash", "glm-5.3": "GLM-5.3",
                "glm-5.2": "GLM-5.2", "glm-4.7": "GLM-4.7",
                "deepseek-v4-flash": "DeepSeek-V4-Flash", "deepseek-v4": "DeepSeek-V4"}

# 键值形态：值=引号串 或 "Bearer <值>" 链 或裸 token；sk- 裸键独立匹配。只跑在本
# 聚合器自产 JSON 文本上（桶键皆受控枚举），防御性扫除不伤正常内容。
_SECRET_RE = re.compile(
    r"(?i)((?:authorization|api[-_]?key|secret|password|passwd|token)\s*[:=]\s*"
    r"(?:[\"'][^\"']*[\"']|(?:bearer\s+)?[^\s\"',}]+)|sk-[A-Za-z0-9]{8,})")


def model_norm(model: str) -> str:
    """模型展示名归一：已知族大小写收敛，未知名原样（trim）。"""
    key = (model or "").strip().lower()
    return _MODEL_CANON.get(key, (model or "?").strip() or "?")


def source_abbr(canon_key: str) -> str:
    """供应商来源缩写（A1 四行分账：BM-API/BM-Plan/BM-Start/OCG）；未在册来源
    原样返回（zai 系/local-openai 等不冒充分账，如实单列）。纯函数供 self-test。"""
    return SOURCE_ABBR.get(canon_key, canon_key or "unknown")


_CONFIG_NAMES_CACHE: tuple | None = None   # (v2 config mtime, {canon键: name})

# 已知 config name 笔误黑名单（2026-09-01 只读核实：start-plan 键 name 实为
# 「BigModel- Coding Plan」缺 Start——config 优先会压过内置修正值，T3 REWORK-2 D1）：
# 命中即不进名册，source_full 落回 _SOURCE_FULL_FALLBACK 的 A1 原文口径值；
# config 日后改对（≠笔误值）自动恢复 config 优先。
_CONFIG_NAME_TYPO = {"bigmodel-start-plan": "BigModel- Coding Plan"}


def _config_names() -> dict:
    """v2 config provider name 字段名册（只读 name，绝不触碰 apiKey；mtime 缓存；
    已知笔误值不入册——见 _CONFIG_NAME_TYPO）。"""
    global _CONFIG_NAMES_CACHE
    path = Path(quota_state.V2_CONFIG_PATH)
    try:
        m = path.stat().st_mtime
    except OSError:
        return {}
    if _CONFIG_NAMES_CACHE and _CONFIG_NAMES_CACHE[0] == m:
        return _CONFIG_NAMES_CACHE[1]
    names = {}
    try:
        cfg = json.loads(path.read_text(encoding="utf-8")).get("provider", {}) or {}
        for key, v in cfg.items():
            nm = (v or {}).get("name")
            if nm and str(nm) != _CONFIG_NAME_TYPO.get(quota_state.canon(key)):
                names[quota_state.canon(key)] = str(nm)
    except (OSError, ValueError):
        names = {}
    _CONFIG_NAMES_CACHE = (m, names)
    return names


def source_full(canon_key: str) -> str:
    """来源全称（A2 tooltip 用）：v2 config name 优先（已知笔误值不入册，见
    _CONFIG_NAME_TYPO），内置兜底；未知名=缩写原样。"""
    ab = source_abbr(canon_key)
    return _config_names().get(canon_key) or _SOURCE_FULL_FALLBACK.get(canon_key) or ab


def redact_secrets(text: str) -> str:
    """凭据形态扫除（红线：凭据严禁落账本/日志）——命中形态替换为 [REDACTED]。"""
    return _SECRET_RE.sub("[REDACTED]", text)


def parse_session_log_tail(path: Path) -> dict | None:
    """层2 解析：session.log 尾部 usage 块（会话级累计）。读末 8KB，取最后一个
    "usage" 键做括号配平截 JSON。返回 {sessionId, modelRequestCount, in/out/rsn/
    cr/cw/total}；无块/坏 JSON → None（文件只读，绝不改动原文件——红线）。"""
    try:
        size = path.stat().st_size
        with path.open(encoding="utf-8", errors="replace") as fh:
            fh.seek(max(0, size - 8192))
            tail = fh.read()
    except OSError:
        return None
    j = tail.rfind('"usage"')
    if j < 0:
        return None
    depth, end, start = 0, -1, tail.find("{", j)
    if start < 0:
        return None
    for i in range(start, len(tail)):
        if tail[i] == "{":
            depth += 1
        elif tail[i] == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    if end < 0:
        return None
    try:
        blk = json.loads(tail[start:end])
    except ValueError:
        return None
    if not isinstance(blk, dict):
        return None
    sid_m = re.search(r'"sessionId"\s*:\s*"(sess_[A-Za-z0-9_-]+)"', tail)
    return {
        "sessionId": sid_m.group(1) if sid_m else "",
        "modelRequestCount": int(blk.get("modelRequestCount") or 0),
        "in": int(blk.get("inputTokens") or 0), "out": int(blk.get("outputTokens") or 0),
        "rsn": int(blk.get("reasoningTokens") or 0),
        "cr": int(blk.get("cacheReadTokens") or 0),
        "cw": int(blk.get("cacheWriteTokens") or 0),
        "total": int(blk.get("totalTokens") or 0),
    }


def _resolve_role(sid: str, sess_meta: dict, runs_by_sid: dict, branches: dict) -> tuple[str, str]:
    """角色/单号归属（docstring ①→⑤ 顺序；WORKERS_MARK 可换桩根供 self-test）。"""
    cur, hops = sid, 0
    while cur and hops <= 4:
        hit = runs_by_sid.get(cur)
        if hit:
            key, v = hit
            if v.get("kind") == REVIEW_KIND:
                return "review", key.split("-", 1)[0]
            return "worker", key
        norm = ((sess_meta.get(cur) or {}).get("directory") or "").lower().replace("/", "\\")
        rel = norm[len(WORKERS_MARK):] if norm.startswith(WORKERS_MARK) else ""
        seg = rel.lstrip("\\").split("\\")[0] if rel else ""
        if seg and seg in branches:
            return "worker", branches[seg]
        m = re.match(r"t(\d+)", seg)
        if m:
            return "worker", m.group(1)     # runs.json 已淘汰的历史分支目录兜底
        if seg == "_dispatch" or MAIN_REPO_MARK in norm:
            return "dispatcher", "-"
        cur = (sess_meta.get(cur) or {}).get("parent") or ""
        hops += 1
    return "other", "-"


def _empty_bucket() -> dict:
    return {"c": 0, "t": 0, "in": 0, "out": 0, "rsn": 0, "cr": 0, "cw": 0, "total": 0}


def build_ledger(db_path: Path | None = None, workers: Path | None = None,
                 runs_path: Path | None = None) -> dict:
    """全量重建聚合账本（幂等：同输入同输出；~0.3s/2.4 万行，TTL 内不重跑）。"""
    db_path = db_path or DB_PATH
    workers = workers or WORKERS
    runs_path = runs_path or (workers / "_dispatch" / "runs.json")
    cov = {"dbRequests": 0, "dbSessions": 0, "fallbackLogs": 0, "firstDay": "", "lastDay": ""}
    days: dict[str, dict] = {}
    covered: set[str] = set()
    try:
        runs = json.loads(runs_path.read_text(encoding="utf-8")) if runs_path.exists() else {}
    except (OSError, ValueError):
        runs = {}
    runs_by_sid = {v.get("sessionId"): (k, v) for k, v in runs.items() if v.get("sessionId")}
    worker_br: dict[str, str] = {}
    review_br: dict[str, str] = {}
    for k, v in runs.items():
        br = v.get("branch") or ""
        if not br or not re.search(r"t\d+", br):
            continue
        num = k.split("-", 1)[0] if v.get("kind") == REVIEW_KIND else k
        (review_br if v.get("kind") == REVIEW_KIND else worker_br)[br] = num
    branches = {**review_br, **worker_br}       # worker 登记优先（复审席有精确 sessionId 命中）
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2)
        sess_meta = {r[0]: {"parent": r[1], "directory": r[2] or ""}
                     for r in con.execute("SELECT id, parent_id, directory FROM session")}
        q = ("SELECT m.session_id, m.turn_id, m.provider_id, m.model_id, m.started_at, "
             "m.input_tokens, m.output_tokens, m.reasoning_tokens, "
             "m.cache_creation_input_tokens, m.cache_read_input_tokens, m.computed_total_tokens "
             "FROM model_usage m")
        for sid, turn, prov, model, ms, it, ot, rt, cw, cr, tot in con.execute(q):
            covered.add(sid)
            role, issue = _resolve_role(sid, sess_meta, runs_by_sid, branches)
            day = time.strftime("%Y-%m-%d", time.localtime((ms or 0) / 1000)) if ms else "unknown"
            key = f"{quota_state.canon(prov or '?')}|{model_norm(model)}|{role}|{issue}"
            b = days.setdefault(day, {}).setdefault("buckets", {}).setdefault(key, _empty_bucket())
            b["c"] += 1
            b.setdefault("turnset", set()).add(turn)
            b["in"] += int(it or 0)
            b["out"] += int(ot or 0)
            b["rsn"] += int(rt or 0)
            b["cr"] += int(cr or 0)
            b["cw"] += int(cw or 0)
            b["total"] += int(tot or (it or 0) + (ot or 0))
            cov["dbRequests"] += 1
        cov["dbSessions"] = len(covered)
        con.close()
    except sqlite3.Error:
        pass                    # db 缺席/锁死 → 账本只剩层2兜底；ok 语义由摘要层如实给
    for dd in days.values():    # turn 去重落数（桶内 set→count）
        for b in dd["buckets"].values():
            b["t"] = len(b.pop("turnset", ()))
    # 层2 兜底：runs 登记但 db 缺席的 sessionId → 解析其 session.log 尾部 usage 块
    for k, v in runs.items():
        sid = v.get("sessionId") or ""
        if not sid or sid in covered:
            continue
        # #720：codex/ 前缀卡剥前缀平面短键寻日志（spawn.worktree_dirname 单源；
        # legacy 原样，空分支 → "" 原语义）——旧码嵌套 codex/ 寻址必 miss=额度账漏计
        log = workers / spawn.worktree_dirname(v.get("branch") or "") / "session.log"
        if not log.exists():
            continue
        r = parse_session_log_tail(log)
        if not r or not (r["total"] or r["in"] or r["out"]):
            continue
        role = "review" if v.get("kind") == REVIEW_KIND else "worker"
        issue = k.split("-", 1)[0] if v.get("kind") == REVIEW_KIND else k
        try:
            day = time.strftime("%Y-%m-%d", time.localtime(log.stat().st_mtime))
        except OSError:
            day = "unknown"
        prov = quota_state.canon(v.get("provider") or "?")
        key = f"{prov}|{model_norm(v.get('model') or '?')}|{role}|{issue}"
        b = days.setdefault(day, {}).setdefault("buckets", {}).setdefault(key, _empty_bucket())
        b["c"] += r["modelRequestCount"]
        for src in ("in", "out", "rsn", "cr", "cw", "total"):
            b[src] += r[src]
        cov["fallbackLogs"] += 1
    if days:
        cov["firstDay"] = min(days)
        cov["lastDay"] = max(days)
    return {
        "version": 1,
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "coverage": cov,
        "roles": list(ROLE_ORDER),
        "notes": [
            "token 真值源=CLI sqlite 侧车 model_usage（逐请求）；jsonl 事件 usage 全 [Redacted]（2026-09-01 实测）",
            "total 口径=in+out（服务端 computed_total；输入含缓存读）；缓存读占比=cr/in",
            "calls=模型请求数（含重试/错误行，与供应商计量同口径）；t=桶内去重 turn 数",
            "层2 session.log 兜底仅补 db 缺席会话（防双计），t 恒 0（尾块无 turn 计数）；日归属=session.log mtime",
            "来源四行分账（REWORK-1 A1）：BM-API/BM-Plan/BM-Start/OCG 勿合并同 host——bigmodel-oc（app-server "
            "oc 通道，t50 取证）与 team1/Team2 归档 UUID（#270 同池双计）并入 BM-Plan，按 db provider_id 归源",
            "review 单号=runs 键前缀；调度席=主仓+mb-workers/_dispatch 目录会话（巡检轮随主会话 sessionId 归入）；"
            "recover 续跑换代 sessionId 经分支目录兜底归 worker（复审续跑可能误入 worker 桶——盲区，见研报）",
        ],
        "days": {d: days[d] for d in sorted(days)},
    }


def _pivot(sel: dict, pred) -> dict:
    """桶透视：pred(prov, model, role, issue)→分面键。返回 {facet: 合并行}。"""
    out: dict[str, dict] = {}
    for dd in sel.values():
        for key, b in (dd.get("buckets") or {}).items():
            prov, model, role, issue = key.split("|", 3)
            facet = pred(prov, model, role, issue)
            if not facet:
                continue
            r = out.setdefault(facet, _empty_bucket())
            for f in ("c", "in", "out", "rsn", "cr", "cw", "total"):
                r[f] += b[f]
            if issue not in ("-", "?"):
                r.setdefault("issues", set()).add(issue)
    for r in out.values():
        r["n_issues"] = len(r.pop("issues", ()))
    return out


def _rows(piv: dict, labeler) -> list[dict]:
    rows = []
    for facet, r in piv.items():
        rows.append({"name": labeler(facet), "calls": r["c"], "tok": r["total"],
                     "avg": int(r["total"] / (r["c"] or 1)),
                     "cachePct": round(r["cr"] / r["in"] * 100) if r["in"] else 0,
                     "issues": r.get("n_issues", 0)})
    rows.sort(key=lambda x: -x["tok"])
    return rows


def _view(ledger: dict, dayset: list[str]) -> dict:
    """渲染投影：dayset 日期集 → total/calls + 来源/模型/角色三组行（tok 降序）。
    供应商节=A1 四来源分账（BM-API/BM-Plan/BM-Start/OCG 各一行，勿合并同 host），
    行带 full=来源全称（tooltip 用）；未在册来源（zai 系等）原名单列不冒充。"""
    days = ledger.get("days") or {}
    sel = {d: days[d] for d in dayset if d in days}
    tot = sum(b["total"] for dd in sel.values() for b in dd["buckets"].values())
    calls = sum(b["c"] for dd in sel.values() for b in dd["buckets"].values())
    src = _pivot(sel, lambda p, m, r, i: source_abbr(p))
    mdl = _pivot(sel, lambda p, m, r, i: m)
    rol = _pivot(sel, lambda p, m, r, i: r if r in ROLE_ORDER else "other")
    src_rows = _rows(src, lambda f: f)
    by_name = {r["name"]: r for r in src_rows}
    for r in src_rows:
        canon_key = next((k for k, ab in SOURCE_ABBR.items() if ab == r["name"]), None)
        r["full"] = source_full(canon_key) if canon_key else r["name"]
    ordered = [by_name[n] for n in SOURCE_ORDER if n in by_name]
    ordered += [r for r in src_rows if r["name"] not in SOURCE_ORDER]
    return {"total": tot, "calls": calls, "providers": ordered,
            "models": _rows(mdl, lambda m: m), "roles": _rows(rol, lambda r: ROLE_LABEL.get(r, r))}


def _summarize(ledger: dict) -> dict:
    """账本 → HUD 投影：今日/昨日/7 日三视图（日期键由本机时钟决定）。"""
    days = ledger.get("days") or {}
    today = time.strftime("%Y-%m-%d")
    yest = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
    last7 = sorted(d for d in days if d >= time.strftime(
        "%Y-%m-%d", time.localtime(time.time() - 6 * 86400)) and d != "unknown")
    return {"ok": bool(days), "asOf": ledger.get("generatedAt", ""),
            "coverage": ledger.get("coverage", {}), "notes": ledger.get("notes", []),
            "today": _view(ledger, [today]), "yesterday": _view(ledger, [yest]),
            "last7": _view(ledger, last7), "last7Days": last7}


def build_summary(force: bool = False, db_path: Path | None = None,
                  workers: Path | None = None, ledger_path: Path | None = None) -> dict:
    """TTL 入口（后台线程专用）：账本 mtime 5min 内且 db 未更新 → 复用现账本；
    否则重建并原子落盘（tmp+rename），返回 HUD 投影。"""
    ledger_path = ledger_path or LEDGER
    db_path = db_path or DB_PATH
    try:
        lm = ledger_path.stat().st_mtime
        age = time.time() - lm
        dbm = db_path.stat().st_mtime
    except OSError:
        lm, age, dbm = 0.0, 1e18, 0.0
    if not force and age < TTL and dbm <= lm:
        try:
            return _summarize(json.loads(ledger_path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    ledger = build_ledger(db_path=db_path, workers=workers)
    text = redact_secrets(json.dumps(ledger, ensure_ascii=False, sort_keys=True))
    try:
        ledger_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = ledger_path.with_suffix(".json.tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, ledger_path)
    except OSError:
        pass
    return _summarize(ledger)


# ── self-test（工单验收门1：样例解析/聚合正确/增量幂等 ≥3 锚点，全程桩不触真实账本）──
def selftest() -> tuple[bool, list[str]]:
    ok: list[tuple[str, bool]] = []
    import shutil
    import tempfile
    tmp = Path(tempfile.mkdtemp(prefix="quota_usage_st_"))
    global WORKERS_MARK, _CONFIG_NAMES_CACHE
    saved_mark = WORKERS_MARK
    WORKERS_MARK = str(tmp).lower()             # 目录归属换桩根（生产=mb-workers 前缀）
    db = tmp / "db.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE session (id TEXT PRIMARY KEY, parent_id TEXT, directory TEXT)")
    con.execute("CREATE TABLE model_usage (session_id TEXT, turn_id TEXT, provider_id TEXT, "
                "model_id TEXT, started_at INTEGER, input_tokens INT, output_tokens INT, "
                "reasoning_tokens INT, cache_creation_input_tokens INT, "
                "cache_read_input_tokens INT, computed_total_tokens INT)")
    day0 = int(time.mktime(time.strptime(time.strftime("%Y-%m-%d"), "%Y-%m-%d"))) * 1000
    rows = [
        # 工人席 #284：bigmodel 主力池 GLM-5.3-Flash 两天两请求（含小写变体）
        ("sess_w1", "turn_a", "builtin:bigmodel-coding-plan", "GLM-5.3-Flash", day0,
         1000, 100, 0, 0, 800, 1100),
        ("sess_w1", "turn_b", "builtin:bigmodel-coding-plan", "glm-5.3-flash", day0 - 86400000,
         2000, 200, 0, 0, 1600, 2200),
        # 审查席 #284-review：opencodego UUID 池
        ("sess_r1", "turn_c", "10bc6b0d-1df8-4a34-8bf5-2a4e60194c39", "GLM-5.3", day0,
         500, 50, 0, 0, 400, 550),
        # 调度席（主仓目录会话）+ 其 subagent（parent 挂回）+ 同 turn 双请求（turn 去重锚）
        ("sess_d1", "turn_d", "bigmodel-oc", "GLM-5.3", day0, 300, 30, 0, 0, 0, 330),
        ("sess_sub1", "turn_e", "builtin:bigmodel-coding-plan", "GLM-5.3", day0, 700, 70, 70, 0, 600, 770),
        ("sess_d1", "turn_d", "bigmodel-oc", "GLM-5.3", day0, 1, 1, 0, 0, 0, 2),
        # 无主会话（other）+ 历史分支目录（runs 无登记，目录段 t<N> 兜底）
        ("sess_x", "turn_f", "zai-coding-plan", "GLM-5.3", day0, 10, 1, 0, 0, 0, 11),
        ("sess_l1", "turn_g", "bigmodel-coding-plan", "GLM-5.3", day0, 90, 9, 0, 0, 0, 99),
    ]
    con.execute("INSERT INTO session VALUES ('sess_w1', NULL, ?)", (str(tmp / "t284-work") + os.sep,))
    con.execute("INSERT INTO session VALUES ('sess_r1', NULL, ?)", (str(tmp / "t284-work") + os.sep,))
    con.execute("INSERT INTO session VALUES ('sess_d1', NULL, 'C:\\Github\\s3d-e3d-modelbridge')")
    con.execute("INSERT INTO session VALUES ('sess_sub1', 'sess_d1', 'C:\\Github\\s3d-e3d-modelbridge')")
    con.execute("INSERT INTO session VALUES ('sess_x', NULL, 'C:\\elsewhere')")
    con.execute("INSERT INTO session VALUES ('sess_l1', NULL, ?)", (str(tmp / "t777-legacy") + os.sep,))
    con.executemany("INSERT INTO model_usage VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    con.commit()
    con.close()
    # 层2 兜底桩：runs 登记但 db 缺席的会话（sess_w2）→ session.log 尾块补账
    w2 = tmp / "t999-stub"
    w2.mkdir()
    (w2 / "session.log").write_text(json.dumps({
        "sessionId": "sess_w2", "response": "x",
        "usage": {"source": "provider", "modelRequestCount": 3, "inputTokens": 400,
                  "outputTokens": 40, "totalTokens": 440, "cacheReadTokens": 300,
                  "cacheWriteTokens": 0, "reasoningTokens": 5}}, ensure_ascii=False),
        encoding="utf-8")
    # 层2 兜底桩 2（#720）：codex/ 前缀卡——runs.branch 带 codex/ 前缀，目录恒为剥
    # 前缀平面短键（旧码嵌套 codex/ 寻址必 miss=漏计，本桩即正例回归锚夹具）
    cx = tmp / "t888-codex-seat"
    cx.mkdir()
    (cx / "session.log").write_text(json.dumps({
        "sessionId": "sess_c1", "response": "x",
        "usage": {"source": "provider", "modelRequestCount": 2, "inputTokens": 200,
                  "outputTokens": 20, "totalTokens": 220, "cacheReadTokens": 100,
                  "cacheWriteTokens": 0, "reasoningTokens": 3}}, ensure_ascii=False),
        encoding="utf-8")
    runs = tmp / "runs.json"
    runs.write_text(json.dumps({
        "284": {"branch": "t284-work", "sessionId": "sess_w1", "provider": "bigmodel-coding-plan"},
        "284-review": {"branch": "t284-work", "kind": "t3-review", "sessionId": "sess_r1"},
        "999": {"branch": "t999-stub", "sessionId": "sess_w2", "provider": "opencodego",
                "model": "GLM-5.3-Flash"},
        "888": {"branch": "codex/t888-codex-seat", "sessionId": "sess_c1",
                "provider": "opencodego", "model": "GLM-5.3-Flash"},
    }, ensure_ascii=False), encoding="utf-8")
    led = build_ledger(db_path=db, workers=tmp, runs_path=runs)
    bk = led["days"][time.strftime("%Y-%m-%d")]["buckets"]
    ok.append(("A1 聚合正确：工人席 #284 归 worker|284 桶（canon 剥 builtin:）",
               bk.get("bigmodel-coding-plan|GLM-5.3-Flash|worker|284", {}).get("in") == 1000
               and bk["bigmodel-coding-plan|GLM-5.3-Flash|worker|284"]["cr"] == 800))
    ok.append(("A2 聚合正确：审查席 kind=t3-review → review|284；opencodego UUID 归一",
               bk.get("opencodego|GLM-5.3|review|284", {}).get("total") == 550))
    ok.append(("A3 聚合正确：调度席目录会话+subagent parent 上溯同归 dispatcher；turn 去重",
               bk.get("bigmodel-oc|GLM-5.3|dispatcher|-", {}).get("total") == 332
               and bk.get("bigmodel-coding-plan|GLM-5.3|dispatcher|-", {}).get("t") == 1
               and bk["bigmodel-oc|GLM-5.3|dispatcher|-"]["t"] == 1))
    ok.append(("A4 聚合正确：无主会话归 other；模型大小写收敛 glm-5.3-flash→GLM-5.3-Flash",
               bk.get("zai-coding-plan|GLM-5.3|other|-", {}).get("total") == 11
               and "glm-5.3-flash" not in "|".join(bk)))
    ok.append(("A5 分支目录兜底：runs 已淘汰的 t777-legacy 目录会话归 worker|777",
               bk.get("bigmodel-coding-plan|GLM-5.3|worker|777", {}).get("total") == 99))
    ok.append(("A6 日期拆分：同会话跨两日两桶（历史回填口径）",
               led["days"].get(time.strftime("%Y-%m-%d", time.localtime(day0 / 1000 - 86400)), {})
               .get("buckets", {}).get(
                   "bigmodel-coding-plan|GLM-5.3-Flash|worker|284", {}).get("total") == 2200))
    ok.append(("A7 层2 兜底：db 缺席会话经 session.log 尾块补账（db 在册不补=防双计）",
               any(b.get("total") == 440 and k.endswith("worker|999") for k, b in bk.items())
               and led["coverage"]["fallbackLogs"] == 2))  # #720 起=legacy+codex 桩各一
    led2 = build_ledger(db_path=db, workers=tmp, runs_path=runs)
    ok.append(("A8 增量幂等：两次全量重建桶逐字节一致",
               json.dumps(led["days"], sort_keys=True) == json.dumps(led2["days"], sort_keys=True)))
    v = _summarize({**led, "generatedAt": "T"})
    ok.append(("A9 视图透视：A1 四来源分账（BM-Plan 含 oc/777 兜底共 5 请求，zai 不并列）+角色行英文",
               any(r["name"] == "BM-Plan" and r["calls"] == 5 and r.get("full")
                   for r in v["today"]["providers"])
               and not any("归档池" in r["name"] or r["name"] == "bigmodel"
                           for r in v["today"]["providers"])
               and any(r["name"] == "zai-coding-plan" for r in v["today"]["providers"])
               and any(r["name"] == "Dispatcher (incl. patrol)" for r in v["today"]["roles"])))
    ok.append(("A10 脱敏：redact_secrets 命中 authorization/api-key/token/sk- 四形态",
               (lambda r: r.count("[REDACTED]") == 4 and "abc123" not in r
                and "xyz" not in r and "sk-abcdef123456" not in r)(
                   redact_secrets('authorization: Bearer abc123 api_key="xyz" '
                                  'token: sk-abcdef123456 Authorization=x'))))
    r = parse_session_log_tail(w2 / "session.log")
    ok.append(("A11 session.log 尾块解析：括号配平截 JSON+sessionId 抓取",
               bool(r) and r["sessionId"] == "sess_w2" and r["total"] == 440
               and r["modelRequestCount"] == 3))
    ok.append(("A12 纯函数：model_norm 已知族收敛",
               model_norm(" glm-5.3 ") == "GLM-5.3" and model_norm("deepseek-v4-flash")
               == "DeepSeek-V4-Flash"))
    # A13/A14（REWORK-1 验收补充：来源映射断言）——v2 config 换桩根（含假 apiKey，
    # 断言其绝不进名册），全程不读真实 config
    cfg = tmp / "v2config.json"
    cfg.write_text(json.dumps({"provider": {
        "builtin:bigmodel-coding-plan": {
            "name": "BigModel - Coding Plan",
            "options": {"apiKey": "sk-SECRETKEY123", "baseURL": "https://open.bigmodel.cn/api/anthropic"}},
        "builtin:bigmodel": {"name": "Bigmodel - API Key"},
        # start-plan 真实形态键（2026-09-01 实测 config name 笔误原文）：断言笔误
        # 不入册、全称出 A1 原文修正值——REWORK-2 D1 桩假绿修补
        "builtin:bigmodel-start-plan": {"name": "BigModel- Coding Plan"},
        "10bc6b0d-1df8-4a34-8bf5-2a4e60194c39": {"name": "opencodego"},
    }}), encoding="utf-8")
    saved_cfg = quota_state.V2_CONFIG_PATH
    saved_cache = _CONFIG_NAMES_CACHE
    quota_state.V2_CONFIG_PATH = str(cfg)
    _CONFIG_NAMES_CACHE = None
    try:
        ok.append(("A13 来源映射：四来源分账+oc/team 归 BM-Plan+未知源原样（勿合并同 host）",
                   source_abbr("bigmodel") == "BM-API"
                   and source_abbr("bigmodel-coding-plan") == "BM-Plan"
                   and source_abbr("bigmodel-oc") == "BM-Plan"
                   and source_abbr(quota_state.TEAM1_ARCHIVED_KEY) == "BM-Plan"
                   and source_abbr("bigmodel-start-plan") == "BM-Start"
                   and source_abbr("opencodego") == "OCG"
                   and source_abbr("zai-coding-plan") == "zai-coding-plan"))
        names = _config_names()
        ok.append(("A14 来源全称：v2 config name 优先+桩 config 生效+start-plan 笔误入册即拒+apiKey 永不进名册",
                   source_full("bigmodel-coding-plan") == "BigModel - Coding Plan"
                   and source_full("bigmodel") == "Bigmodel - API Key"
                   and source_full("bigmodel-start-plan") == "BigModel - Start Plan"
                   and "bigmodel-start-plan" not in names
                   and "sk-SECRETKEY123" not in json.dumps(names)
                   and source_full("unknown-src") == "unknown-src"))
    finally:
        quota_state.V2_CONFIG_PATH = saved_cfg
        _CONFIG_NAMES_CACHE = saved_cache
    # A15（#720 验收锚）：codex/ 前缀卡层2 兜底不再漏计——runs.branch=codex/t888-codex-seat
    # 经 spawn.worktree_dirname 剥前缀命中平面短键目录（旧码嵌套寻址必 miss=额度账缺）
    ok.append(("A15 #720 codex/ 卡层2 兜底：剥前缀命中平面 session.log 补账不漏计",
               any(b.get("total") == 220 and k.endswith("worker|888") for k, b in bk.items())
               and led["coverage"]["fallbackLogs"] == 2))
    WORKERS_MARK = saved_mark
    shutil.rmtree(tmp, ignore_errors=True)
    return all(o for _, o in ok), [f"[{'PASS' if o else 'FAIL'}] {n}" for n, o in ok]


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # CLI 中文安全（huddata 先例）
    except AttributeError:
        pass
    if "--self-test" in sys.argv or "--selftest" in sys.argv:
        _ok, _lines = selftest()
        print("\n".join(_lines))
        print("QUOTA USAGE SELFTEST:", "PASS" if _ok else "FAIL")
        sys.exit(0 if _ok else 1)
    if "--print" in sys.argv:
        cached = json.loads(LEDGER.read_text(encoding="utf-8"))
        print(json.dumps(_summarize(cached), ensure_ascii=False, indent=1)[:3000])
        sys.exit(0)
    summ = build_summary(force=True)
    print(json.dumps({"ok": summ["ok"], "asOf": summ["asOf"], "coverage": summ["coverage"],
                      "today": summ["today"]["total"], "last7": summ["last7"]["total"]},
                     ensure_ascii=False, indent=1))
    print(f"ledger → {LEDGER}")
