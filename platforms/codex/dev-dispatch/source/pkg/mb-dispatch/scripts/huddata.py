# -*- coding: utf-8 -*-
"""huddata — HUD 数据层（工单 #125 A/B 节）：工单视图与工人视图分离。

职责边界：本模块只做数据采集与视图建模，不 import Tk。
- 工单视图 tickets：源=Gitea issues 标签（S-排队/执行中/审查/阻塞/已合/未标）。
- 工单五组制（工单 #326）：看板只出 运行·开发/运行·工具/待审/审核中/排队 五组
  （GROUPS 前五键，顺序固定）——执行中按 dom 域拆两组、S-审查按活跃审查会话
  （review_seat_active：runs <n>-review status=running 且 pid 活）拆 审核中/待审；
  待决/阻塞/未标不再占看板（计数保留在状态行/构成条），不删功能只重排。
- 工人视图 workers：源=runs.json + pid 活性（模型/通道/思考档/时长/活死/分支/sessionId）。
- 工人分区（工单 #170）：workers 只留在跑席+失联/待审（pid 死且工单 open）；
  已完结（runs status ∈ merged/aborted*/zombie-cleaned/delivered-* 或 issue 已 closed）
  归 workers_done，由渲染层收进底部「✓ 已完席 N」折叠行。
- 交叉引用：S-执行中 工单尾挂工人芯片（模型·时长）；pid 死而工单仍 S-执行中按
  退席时刻分级（工单 #172）：退席 < LOST_GRACE_MIN 分钟 → 灰「退席」（中性，
  大概率刚交付等巡检分流）；超时仍 S-执行中且无回执 → lost=琥珀「失联」（巡检
  两轮未接住）。已贴交付回执（issue 最新评论命中交付回执形，#326 REWORK）→
  「已交付·待终裁」中性态不进失联判定（任何时长）——真失联只留给无回执+超时。

线程模型（工单 #125 B.3）：后台 poll 线程调 poll_*() 写入，Tk 渲染线程调
snapshot() 取副本——threading.Lock 内整体交换，渲染线程不持锁做任何 IO。
Gitea 拉取失败时保留旧数据（board_ok=False），防看板闪烁；凭据 fill 两试全败
同通道隔离（#483，CredStall 不退进程，[CRED-STALL] 台账落 hud-cred-stall.log）。

缓存：runs.json/plan_status.json/quota_config.json 按文件 mtime 缓存；
pid_alive 结果缓存 5s（v5 R4 修复的延续，tasklist 不进渲染线程）。
"""
import base64
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import dispatch_mode  # #446 REWORK-1：派单模式配置单源（HUD 模式行数据源；零依赖模块）
import quota_state  # #184：额度真实态账本（池别名归一；本模块只读不写）
import quota_usage  # #287：用量账本聚合器（供应商×模型×角色 token 统计；后台线程专用）
from review_report import T3_REPORT_HEAD, is_review_report

RUNS = Path(r"C:\Github\mb-workers\_dispatch\runs.json")
PLAN = Path(r"C:\Github\mb-workers\_dispatch\plan_status.json")
QUOTA = Path(r"C:\Github\mb-workers\_dispatch\quota_config.json")
QUOTA_STATE = Path(r"C:\Github\mb-workers\_dispatch\quota-state.json")  # #184 运行态
API = "http://192.168.3.2:8418/api/v1/repos/tianshuai/s3d-e3d-modelbridge"
BASE = "http://192.168.3.2:8418/tianshuai/s3d-e3d-modelbridge"
WORKERS = Path(r"C:\Github\mb-workers")

# 已完结判定（工单 #170）：runs status 精确值 + 前缀族，或对应 issue 已 closed
RUN_DONE_EXACT = ("merged", "zombie-cleaned")
RUN_DONE_PREFIX = ("aborted", "delivered-")

# 失联分级宽限（工单 #172）：pid 死 + 工单 open + S-执行中 时，退席后
# LOST_GRACE_MIN 分钟内=灰「退席」（中性：大概率刚交付等巡检分流），超过仍
# S-执行中=琥珀「失联」（真失联）。口径：REVIEW-DUE 巡检 20 分钟一轮，25 分钟
# ≈两轮未接住的保守上界；巡检节奏调整时同步改此值。
LOST_GRACE_MIN = 25

# 工单分组键（#326 五组制：前五键=看板渲染序 运行·开发→运行·工具→待审→审核中→排队；
# blocked/unlabeled/merged 不占看板——计数保留在状态行/构成条/已合 Tab，不删功能只重排）。
# decision=#267 待决 🔔 计数键（counts["decision"]，无独立列表：待决单载体规约恒为
# S-排队，随 queue 组行可见，前缀标题自明）。
GROUPS = ("exec_prod", "exec_tool", "review", "review_live", "queue", "blocked",
          "unlabeled", "merged")
EMPTY_CN = {"exec_prod": "运行·开发", "exec_tool": "运行·工具", "review": "待审",
            "review_live": "审核中", "queue": "排队", "blocked": "阻塞",
            "unlabeled": "未标", "merged": "已合"}

# 产品/工具分区判据（工单 #231，协议 v1.12 席位池 UI 映射）：产品线标签挂 G-sp3d
# （S3D）/G-trackb（TrackB）→研发区；G-gov→工具区；无任何 G- 标签→默认工具区
# （防漏标混入研发区，协调人 2026-08-31 反馈的工具混进研发区问题）。
PROD_LABELS = ("G-sp3d", "G-trackb")
DOM_CN = {"prod": "研发", "tool": "工具"}

# #267 A：待决分组判据——标题前缀【待协调人决策】的 open 单独立成组（决策载体规约
# S-排队+G-gov+T0）。语义收窄（协调人 2026-09-01 裁定「我只决策需求和结果」）：仅
# 需求级/结果级裁决可入队；运营操作（分支合并/排期/流程选择/工具修复取舍）归调度席
# 职权，误升级=违例（协议 R11 v1.13）。前缀口径与 patrol.DECISION_PREFIX 逐字一致
# （huddata 不引 patrol——独立实现同口径先例=domain_of 对 #231 的复制）
DECISION_PREFIX = "【待协调人决策】"

# #289④：巡检心跳——数据源全本地（gate-heartbeat.log+哨兵/巡检台红文件，零 Gitea）。
# 判活口径与 patrol.heartbeat_status 同源独立实现（huddata 不引 patrol 先例同上）：
# 新鲜=末轮轮次标记后有 patrol vX.Y 版本行签名（完整轮才落），不看 mtime
# （机器休眠/事后补写会让 mtime 失真）。红文件任一在册 → HUD 顶红条。
HEARTBEAT_LOG = Path(r"C:\Github\mb-workers\_dispatch\gate-heartbeat.log")
SENTINEL_RED = Path(r"C:\Github\mb-workers\_dispatch\patrol-sentinel-red.txt")
DESK_RED = Path(r"C:\Github\mb-workers\_dispatch\patrol-desk-red.txt")
SENTINEL_LAST = Path(r"C:\Github\mb-workers\_dispatch\patrol-sentinel-last.txt")
HEARTBEAT_STALE_MIN = 60          # 心跳停更阈值（分钟，#289④ 口径 >1h）
HB_ROUND_MARK = "mb-patrol-gate round"
HB_ROUND_TS_RE = re.compile(r"(\d{4}[-/]\d{2}[-/]\d{2})[ ](\d{2}:\d{2}:\d{2})")
HB_VERSION_RE = re.compile(r"patrol v(\d+\.\d+)")


def heartbeat_status(log_path: Path | None = None,
                     *, now: float | None = None) -> dict:
    """#289④：gate 心跳内容判活（state ∈ ok/hung/stale/none，口径详见
    patrol.heartbeat_status——本份为 HUD 渲染线程数据源的独立实现，huddata 不引
    patrol 先例同 domain_of）。返回 {"state", "age_min", "round", "ver"}。"""
    path = log_path or HEARTBEAT_LOG
    now_t = time.time() if now is None else now
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {"state": "none", "age_min": None, "round": "", "ver": ""}
    last_i = -1
    for i in range(len(lines) - 1, -1, -1):
        if HB_ROUND_MARK in lines[i]:
            last_i = i
            break
    if last_i < 0:
        return {"state": "none", "age_min": None, "round": "", "ver": ""}
    m = HB_ROUND_TS_RE.search(lines[last_i])
    ts = None
    if m:
        for fmt in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
            try:
                ts = time.mktime(time.strptime(f"{m.group(1)} {m.group(2)}", fmt))
                break
            except ValueError:
                continue
    if ts is None:
        return {"state": "none", "age_min": None, "round": "", "ver": ""}
    age_min = max(0.0, (now_t - ts) / 60.0)
    round_txt = time.strftime("%m-%d %H:%M", time.localtime(ts))
    vm = HB_VERSION_RE.search("\n".join(lines[last_i + 1:]))
    if age_min > HEARTBEAT_STALE_MIN:
        return {"state": "stale", "age_min": round(age_min, 1),
                "round": round_txt, "ver": vm.group(1) if vm else ""}
    return {"state": "ok" if vm else "hung", "age_min": round(age_min, 1),
            "round": round_txt, "ver": vm.group(1) if vm else ""}


def _file_exists(p: Path) -> bool:
    try:
        p.stat()  # noqa: B018 — stat 仅探存在性
        return True
    except OSError:
        return False


def heartbeat_snapshot(now: float | None = None) -> dict:
    """#289④：HUD 心跳行+顶红条聚合数据（poll 线程 45s 周期调，渲染线程读快照副本）
    ——gate 心跳判定 + 哨兵/巡检台红文件在册 + 哨兵自身停摆分钟数（无落痕=None）。
    alert=True 任一：心跳 stale、哨兵红文件、巡检台红文件。"""
    now_t = time.time() if now is None else now
    hb = heartbeat_status(now=now_t)
    sent_age = None
    try:
        raw = SENTINEL_LAST.read_text(encoding="utf-8").strip()
        ts = time.mktime(time.strptime(raw, "%Y-%m-%d %H:%M:%S"))
        sent_age = round(max(0.0, (now_t - ts) / 60.0), 1)
    except (OSError, ValueError):
        pass
    out = dict(hb)
    out["sentinel_red"] = _file_exists(SENTINEL_RED)
    out["desk_red"] = _file_exists(DESK_RED)
    out["sentinel_age_min"] = sent_age
    out["alert"] = hb["state"] == "stale" or out["sentinel_red"] or out["desk_red"]
    return out


def is_decision_pending(v: dict) -> bool:
    """#267 A：该板面条目是否待协调人决策（open + 标题前缀命中；纯函数供自检）。"""
    return not v.get("closed", False) and (v.get("title") or "").lstrip().startswith(DECISION_PREFIX)


def domain_of(labels) -> str:
    """分区判据（工单 #231，纯函数）：挂产品线标签→"prod"，其余一律 "tool"——
    含 G-gov、未知 G- 标签与无标（宁错进工具区不混研发区）。产品+治理双标并存
    时产品优先（产品线工单不因补挂治理标签沉到工具段）。labels 缺省/None 同无标。"""
    for lb in labels or ():
        if lb in PROD_LABELS:
            return "prod"
    return "tool"

_MT_CACHE: dict[str, tuple[float, object]] = {}
_ALIVE_CACHE: dict[str, tuple[bool | None, float]] = {}
_EXIT_CACHE: dict[str, tuple[float, float]] = {}   # branch -> (退席时刻, 采样时刻)


def _cached_json(path: Path) -> object:
    """按 mtime 缓存的 JSON 读取（B.4）。返回共享对象，调用方勿原地改。"""
    try:
        m = path.stat().st_mtime
    except OSError:
        return {}
    hit = _MT_CACHE.get(str(path))
    if hit and hit[0] == m:
        return hit[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 — 损坏/半写文件按空处理，下次 mtime 变再试
        data = {}
    _MT_CACHE[str(path)] = (m, data)
    return data


def load_runs() -> dict:
    return _cached_json(RUNS)


def load_plan() -> dict:
    return _cached_json(PLAN)


def load_quota() -> dict:
    return _cached_json(QUOTA)


def load_quota_state() -> dict:
    """#184 C：额度运行态账本（mtime 缓存同其他 _dispatch 文件；45s 同 board 周期轮询）。"""
    return _cached_json(QUOTA_STATE)


def load_usage_ledger() -> dict:
    """#287：用量账本（_dispatch/usage-ledger.json，mtime 缓存）——外部/复算入口；
    HUD 渲染线程不走这里（走 snapshot["usage"] 内存副本，零盘 IO 红线）。"""
    return _cached_json(quota_usage.LEDGER)


def pid_alive(pid) -> bool | None:
    """Only a successful, parseable process table establishes alive/dead."""
    if (isinstance(pid, bool) or not str(pid).isascii() or not str(pid).isdigit()
            or len(str(pid)) > 10 or not 0 < int(pid) <= 0xFFFFFFFF):
        return None
    key = str(int(pid))
    refresh_alive_batch([int(pid)])
    return _ALIVE_CACHE.get(key, (None, 0))[0]


def refresh_alive_batch(pids) -> None:
    """Batch query; unknown replaces stale observations without asserting death."""
    now = time.time()
    fresh = set()
    for pid in pids:
        if (isinstance(pid, bool) or not str(pid).isascii() or not str(pid).isdigit()
            or len(str(pid)) > 10 or not 0 < int(pid) <= 0xFFFFFFFF):
            continue
        key = str(int(pid))
        hit = _ALIVE_CACHE.get(key)
        if not hit or now - hit[1] >= 5:
            fresh.add(key)
    if not fresh:
        return
    alive_pids = None
    try:
        import csv
        import io
        result = subprocess.run(["tasklist", "/FO", "CSV", "/NH"],
                                capture_output=True, text=True, timeout=10,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        rows = list(csv.reader(io.StringIO(result.stdout)))
        if (result.returncode == 0 and rows
                and all(len(row) == 5 and row[1].isdigit() for row in rows)):
            alive_pids = {str(int(row[1])) for row in rows}
    except Exception:  # noqa: BLE001 — query failures are explicitly unknown
        pass
    for key in fresh:
        _ALIVE_CACHE[key] = (None if alive_pids is None else key in alive_pids, now)


def _exit_ep(branch: str, start_ep: float) -> float:
    """退席时刻代理（工单 #172）：session.log mtime——工人死前一直在写日志，
    mtime 即退席时刻；无日志回退 startedAt。5s TTL 与 pid_alive 同款缓存周期
    （#125 性能基线：防每秒 stat 风暴）。两者皆缺返回 0，调用方保守判失联。"""
    now = time.time()
    hit = _EXIT_CACHE.get(branch)
    if hit and now - hit[1] < 5:
        return hit[0]
    try:
        ep = (WORKERS / branch / "session.log").stat().st_mtime
    except OSError:
        ep = 0.0
    ep = ep or start_ep
    _EXIT_CACHE[branch] = (ep, now)
    return ep


# ── 凭据链硬化（工单 #483，移植 patrol v3.45 M-4 同款 #474 fbe3c60）──────────
# 缺陷族：采集线程唯一致命挂点=git credential fill——凭据管理器 GUI 挂起时旧版
# subprocess.run(timeout=5) 在 Windows 下杀掉 git.exe 后还要二次 communicate() 收
# 管道尾，孙进程（凭据管理器）握住管道句柄则收尾永久阻塞，timeout 形同虚设
# （2026-09-05 实锤：旧 HUD pid 25204 冻结数小时）。差异点：HUD 是常驻 UI 进程，
# 不能像 patrol 那样 SystemExit——两试全败抛 CredStall，由 gitea_issues 等 poll 层
# except 兜住 → board_ok=False 既有「同步失败」状态行（本轮保留旧数据），下轮自愈。
CRED_TIMEOUTS = (5, 10)   # 首试/补试超时（s，对齐 patrol M-4：瞬时慢取补试救回）
# [CRED-STALL] 台账：HUD 走 pythonw 启动（hud.py），stdout/stderr=None 黑箱，文件
# 是唯一可靠落痕（patrol M-4 落 gate history 同型）；只记异常类型/消息，凭据零落盘。
STALL_LOG = Path(r"C:\Github\mb-workers\_dispatch\hud-cred-stall.log")


class CredStall(RuntimeError):
    """git credential fill 两试全败（超时/无 password 行）。poll 层可兜的普通异常
    （非 SystemExit——HUD 常驻 UI 不能退进程，patrol M-4 差异点）。"""


def _cred_fill(timeout: float, cmd: list[str] | None = None) -> str:
    """单次 git credential fill → password 行值；超时/失败抛 SubprocessError 族，
    无 password 行抛 StopIteration（与 patrol M-4 同口径）。

    冻结陷阱（本单根因，勿改回 subprocess.run）：Windows 下 run(timeout=…) 超时
    kill 只杀 git.exe，孙进程（凭据管理器 GUI）继承 stdout 管道句柄后，run() 收尾
    的 communicate() 等管道 EOF 永久阻塞——timeout 形同虚设。改 Popen+stdout/
    stderr 落临时文件（无读管道=无 EOF 等待），taskkill /T 树杀（连带关掉挂起的
    凭据弹窗防逐轮堆积），收尾 communicate 有界——全链任何一点 ≤ timeout+常数。
    cmd 形参仅供自检锚点注入慢命令离线验有界性（默认 git credential fill）。
    """
    argv = cmd or ["git", "credential", "fill"]
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with tempfile.TemporaryFile() as fo:
        proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=fo, stderr=fo,
            text=True, encoding="utf-8", errors="replace",
            creationflags=no_window)
        try:
            proc.communicate(
                input="protocol=http\nhost=192.168.3.2:8418\nusername=tianshuai\n",
                timeout=timeout)
        except subprocess.TimeoutExpired:
            try:   # 树杀=git.exe+孙进程凭据管理器一起收；taskkill 不可用兜底 kill 本体
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                               capture_output=True, timeout=5, creationflags=no_window)
            except Exception:  # noqa: BLE001
                proc.kill()
            try:   # 有界收尸：stdout 已落临时文件，无读管道可挂
                proc.communicate(timeout=2)
            except Exception:  # noqa: BLE001 — 收尸失败不改变超时语义
                pass
            raise
        fo.seek(0)
        out = fo.read().decode("utf-8", errors="replace")
    return next(ln.split("=", 1)[1].strip() for ln in out.splitlines()
                if ln.startswith("password="))


def _cred_token(fill_fn=None) -> str:
    """credential fill 两试（CRED_TIMEOUTS 首试+补试，瞬时慢取补试救回整轮——
    patrol v3.45 M-4 同款；2026-09-04/05 凭据挂起四轮实录皆单试即弃）。
    超时与无 password 行同待；两试全败重抛最后一次异常由 _auth 接手落痕。
    fill_fn 可注入供自检（离线桩，patrol run_fn 同型）。"""
    fn = fill_fn or _cred_fill
    last_exc: Exception | None = None
    for t in CRED_TIMEOUTS:
        try:
            return fn(t)
        except (StopIteration, subprocess.SubprocessError) as exc:
            last_exc = exc
    raise last_exc  # type: ignore[misc]


def _cred_stall_trace(exc: Exception) -> None:
    """[CRED-STALL] 可见化（#483）：台账文件为准（pythonw 无 stdout），print 尽力
    而为（pythonw 下 sys.stdout=None 会 AttributeError，吞掉）。只记类型+消息，
    凭据零落盘（红线）。"""
    tries = "+".join(str(t) for t in CRED_TIMEOUTS)
    line = (f"{time.strftime('%Y-%m-%d %H:%M:%S')} pid={os.getpid()} [CRED-STALL] "
            f"credential fill 两试全败（{tries}s）——凭据管理器挂起？本轮采集隔离，"
            f"下轮自愈: {type(exc).__name__}: {exc}")
    try:
        print(line, flush=True)
    except Exception:  # noqa: BLE001 — pythonw stdout=None
        pass
    try:
        with STALL_LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def _auth() -> str:
    """Basic token（#483 硬化）：两试取凭据；全败落 [CRED-STALL] 台账后抛
    CredStall——不 SystemExit（HUD 常驻 UI，patrol M-4 差异点）。gitea_issues/
    nudge/issue_comment_facts 等 poll 层 except 兜住 → board_ok=False「同步失败」
    状态行（既有通道），本轮保留旧数据，下轮 poll 自愈。"""
    try:
        pw = _cred_token()
    except (StopIteration, subprocess.SubprocessError) as exc:
        _cred_stall_trace(exc)
        raise CredStall(
            f"credential fill 两试全败（{'+'.join(str(t) for t in CRED_TIMEOUTS)}s）: "
            f"{type(exc).__name__}: {exc}") from exc
    return base64.b64encode(f"tianshuai:{pw}".encode()).decode()


PAGE_LIMIT = 50    # Gitea 单页条数（服务器默认上限口径）
PAGE_SAFE = 10     # 最多10个数据页，另探测末空页；未结束则不完整失败


def _issue_pages(endpoint: str, *, comments: bool = False) -> list[dict]:
    """Require an explicit empty tail; a short page may be a server-side cap."""
    rows, seen = [], set()
    for page in range(1, PAGE_SAFE + 2):
        join = "&" if "?" in endpoint else "?"
        req = urllib.request.Request(
            f"{API}{endpoint}{join}limit={PAGE_LIMIT}&page={page}")
        req.add_header("Authorization", f"Basic {_auth()}")
        batch = json.load(urllib.request.urlopen(req, timeout=8))
        if not isinstance(batch, list):
            raise ValueError("Unknown issue page shape")
        if not batch:
            return rows
        if page > PAGE_SAFE or len(batch) > PAGE_LIMIT:
            raise ValueError("Issue pagination is incomplete")
        for row in batch:
            if not isinstance(row, dict):
                raise ValueError("Unknown issue row shape")
            identity = row.get("id" if comments else "number")
            if type(identity) is not int or identity <= 0 or identity in seen:
                raise ValueError("Missing or duplicate issue identity")
            if comments:
                if not isinstance(row.get("body"), str):
                    raise ValueError("Unknown comment body")
            elif (not isinstance(row.get("title"), str)
                  or row.get("state") not in ("open", "closed")
                  or not isinstance(row.get("labels"), list)):
                raise ValueError("Unknown issue fields")
            seen.add(identity)
            rows.append(row)
    raise ValueError("Issue pagination is incomplete")


def gitea_issues() -> tuple[dict, bool]:
    """Read a complete, bounded board; failed or incomplete reads keep the old board."""
    out: dict = {}
    try:
        for iss in _issue_pages("/issues?state=all&type=issues"):
            labels = [lb["name"] if isinstance(lb, dict) else lb
                      for lb in iss["labels"]]
            if not all(isinstance(label, str) for label in labels):
                raise ValueError("Unknown issue label")
            st = next((n for n in labels if n.startswith("S-")), "S-未标")
            out[str(iss["number"])] = {"state": st, "title": iss["title"],
                                       "closed": iss["state"] == "closed",
                                       "dom": domain_of(labels)}
        return out, True
    except Exception:  # noqa: BLE001 — incomplete data must never replace the board
        return {}, False


def nudge(num: int) -> None:
    try:
        req = urllib.request.Request(f"{API}/issues/{num}/comments", method="POST")
        req.add_header("Authorization", f"Basic {_auth()}")
        req.add_header("Content-Type", "application/json; charset=utf-8")
        urllib.request.urlopen(req, json.dumps(
            {"body": f"⚡ HUD 催审（{time.strftime('%H:%M')}）：请调度席优先复核本单。"}
        ).encode("utf-8"), timeout=8)
    except Exception:  # noqa: BLE001
        pass


def model_short(model: str) -> str:
    if "/" in model:
        parts = [p for p in model.split("/") if p]
        if parts:
            return parts[-1]
    if model.startswith("gpt-6.1-"):
        return "6.1-" + model[len("gpt-6.1-"):]
    if model.startswith("gpt-6-"):
        return model[len("gpt-6-"):]
    return model.replace("GLM-5.3-Flash", "Flash").replace("GLM-5.3", "5.3")


# 补充卡 G（#195 T3 发现①）：审查链可见性——徽标头/T3 证据包评论头（与 patrol/spawn/precheck 同口径）
def issue_has_t3_report(num: str) -> bool:
    """该单评论是否已贴 `### T3 预审报告`（G 卡徽标「待裁」态判据）。
    查询失败返回 False（徽标缺失只是少一行提示，不误导）。"""
    try:
        req = urllib.request.Request(
            f"{API}/issues/{num}/comments?limit=50")
        req.add_header("Authorization", f"Basic {_auth()}")
        cs = json.load(urllib.request.urlopen(req, timeout=8))
    except Exception:  # noqa: BLE001
        return False
    return any(is_review_report(c.get("body") or "") for c in cs)


# 交付回执形（#326 REWORK 增补）：补充卡 #1 规约+仓库历史实锤的两款标题——
# `## 工单 #N 交付回执` / `## 工单 #N REWORK 回执`（返工重交付；仓内 #305/#312 实锤）。
# #326 REWORK-2 发现一：原 `交付?回执` 的 ? 只辖「付」——返工形无「交」字整体漏配
# （7 个历史 REWORK 回执单全部漏识别，「已交付·待终裁」在返工路径失效）——
# 改整词可选 (?:交付)? 并保守兼容「返工」字样变体。
DELIVERED_RE = re.compile(
    r"^##\s*工单\s*#\d+\s+(?:(?:REWORK|返工)\s*)?(?:交付)?回执")


def issue_comment_facts(num: str) -> tuple[bool, bool]:
    """Only a complete comment stream can establish the latest delivery receipt."""
    try:
        comments = _issue_pages(f"/issues/{num}/comments", comments=True)
        report_check = globals().get("is_review_report")
        any_t3 = any(
            report_check(c["body"]) if report_check else
            c["body"].startswith(T3_REPORT_HEAD)
            for c in comments
        )
        latest = comments[-1]["body"] if comments else ""
        return any_t3, bool(DELIVERED_RE.match(latest.lstrip()))
    except Exception:  # noqa: BLE001 — failure follows the existing conservative contract
        return False, False


def scan_issue_facts(data: dict, facts_fn=None) -> tuple[set[str], set[str]]:
    """open 的 执行中/返工/审查 单逐单取评论两事实 → (T3 在册集, 交付回执在册集)。
    #326 REWORK-3 发现二：状态门补 S-返工——返工单重交付贴 REWORK 回执，原
    「扫描门+工人行门双缺 S-返工」把 REWORK-2 的正则双形修复整个架空（返工路径
    交付态失效）。facts_fn 可注入供自检（poll_board 网络路径的纯逻辑抽出）。"""
    fn = facts_fn or issue_comment_facts
    hits: set[str] = set()
    dlvd: set[str] = set()
    for num, b in data.items():
        if b.get("closed"):
            continue
        stt = b.get("state")
        if stt not in ("S-执行中", "S-返工", "S-审查"):
            continue
        has_t3, latest_receipt = fn(num)
        if stt == "S-审查" and has_t3:
            hits.add(num)
        if latest_receipt:
            dlvd.add(num)
    return hits, dlvd


def review_badge(num: str, top: dict, rev: dict | None, has_report: bool,
                 alive_fn=None, now: float | None = None) -> tuple[str, str | None]:
    """G 卡 1（#195）：S-审查 工单行尾审查链徽标 + 计数归类（纯函数，self-test 可注入）。

    优先级：审中（`<n>-review[-a|-b]` 任一会话活着，徽标带模型与耗时）> 违规（全链单无 T3 证据包，
    REVIEW-MANDATORY）> 待裁（证据包已贴等调度席）> 链级绿（precheck 分级中链/免）。
    返回 (徽标|"", 计数键|"running"|"waiting"|"violation"|None)；K=待裁+违规（G 卡 3，
    HUD 审查计数行 K>0 标红）。"""
    # 单参调用（issue #231 REWORK-1）：huddata.pid_alive 只收 pid——照抄 patrol 的
    # 双参形态曾致 poll_workers 在 S-审查+review running 时每轮 TypeError（被
    # _poll 静默吞 → workers 永不更新 → 画布冻结）
    probe = ((alive_fn or pid_alive)(rev.get("pid"))
             if rev and rev.get("status") == "running" else False)
    if probe is None:
        detail = " · 证据包已贴" if has_report else ""
        return "? 审查活性未核实" + detail, None
    if probe is True:
        ts = parse_ts(rev.get("startedAt", ""))
        dur = f"·{dur_txt(max(0, (now if now is not None else time.time()) - ts))}" if ts else ""
        return f"🔬审中·{model_short(rev.get('model', '')) or '?'}{dur}", "running"
    if has_report:
        return "⏳证据包已贴·等我裁决", "waiting"
    chain = (top or {}).get("chain", "")
    if chain == "全链":
        return "⚠全链无T3证据包", "violation"
    if chain in ("中链", "免"):
        return f"链:{chain}✅", None
    return "", None


def review_seat_active(rev: dict | None, alive_fn=None) -> bool:
    """活跃审查会话判定（工单 #326 待审/审核中拆组判据）：runs <n>-review 条目 +
    status=running + pid 活，三条件缺一=「无活跃审查会话」（归待审）。与
    review_badge 审中分支同判据；独立纯函数，alive_fn 可注入供自检（单参桩先例
    =#231 REWORK-1：pid_alive 只收 pid）。"""
    return bool(rev) and rev.get("status") == "running" \
        and (alive_fn or pid_alive)(rev.get("pid")) is True


def pool_short(provider: str) -> str:
    """池名缩写（工单 #170）：UUID 形态池取前 8 位，具名池截 18 字符。"""
    if not provider:
        return ""
    if (len(provider) == 36 and provider[8] == "-" and provider[13] == "-"
            and provider[18] == "-" and provider[23] == "-"):
        return provider[:8]
    return provider[:18]


def dur_txt(sec: int) -> str:
    m = max(0, int(sec)) // 60
    return f"{m // 60}h{m % 60:02d}" if m >= 60 else f"{m}m"


def parse_ts(s: str) -> float:
    try:
        return time.mktime(time.strptime(s, "%Y-%m-%d %H:%M:%S"))
    except (ValueError, TypeError):
        return 0.0


# ── #184 E：模型设置供应商全名单 + 真实用量解析（v2 config/logs/cache 口径）────
# 补充卡（issue #184 评论 12697）：额度页=模型设置供应商全名单一一对应（9 家）；
# 数据源优先级：v2 日志 balance 行（服务端权威 used/remaining，天然含主对话/客户端）
# > coding-plan-cache entitlement 状态 > runs.json 工人聚合兜底 > 未配置；无额度概念
# 的池显示累计用量+「剩余未知」，不猜数字。
V2_DIR = Path(r"C:\Users\admin\.zcode\v2")
V2_CONFIG = V2_DIR / "config.json"
V2_PLAN_CACHE = V2_DIR / "coding-plan-cache.json"
V2_LOGS = V2_DIR / "logs"
USAGE_TTL = 300          # 5min 周期缓存（补充卡禁令：禁止每秒全量重读大日志）
USAGE_MAX_FILES = 2      # 扫今日+昨日两份（balance 为服务端累计，跨日取文件序最新）

BALANCE_MARK = "billing/balance 请求完成 "
_PROV_RE = re.compile(r'"providerId"\s*:\s*"([^"]+)"')

EXTRA_LABELS = {  # v2 config 全名单中 GLM 轮换池/备胎之外的展示名
    "bigmodel-start-plan": "BigModel Start Plan（ZCode 周末套餐）",
    "zai-start-plan": "Z.ai Start Plan",
    "zai-coding-plan": "Z.ai Coding Plan",
    "bigmodel": "BigModel API（按量）",
    "zai": "Z.ai API（按量）",
}

_ROSTER_CACHE: tuple | None = None    # (config mtime, roster)
_ENT_CACHE: tuple | None = None       # (cache mtime, {canon键: 状态})
_USAGE_CACHE: dict = {"files": None, "offset": 0, "data": {}, "done": set(), "ts": 0.0}


def provider_display(key: str) -> str:
    """v2 config provider 键 → 展示名（GLM 轮换池/备胎用账本名册，其余本地映射，
    UUID 裸键缩前 8 位）。"""
    ck = quota_state.canon(key)
    return (quota_state.POOL_LABELS.get(ck) or EXTRA_LABELS.get(ck)
            or (f"{ck[:8]}…" if len(ck) == 36 and ck[8] == "-" else ck))


def provider_roster() -> list[dict]:
    """v2 config provider 段全名单（=模型设置同款，9 家；mtime 缓存）。
    每项 {key 原键, canon 规范键, has_key, base_url}——无 key 的 zai 系也列出（显示
    「未配置」而非隐藏，补充卡硬性要求）。"""
    if quota_state.CODEX_BACKEND:
        return []
    global _ROSTER_CACHE
    try:
        m = V2_CONFIG.stat().st_mtime
    except OSError:
        m = 0.0
    if _ROSTER_CACHE and _ROSTER_CACHE[0] == m:
        return _ROSTER_CACHE[1]
    try:
        cfg = json.loads(V2_CONFIG.read_text(encoding="utf-8")).get("provider", {})
    except (OSError, ValueError):
        cfg = {}
    out = []
    for key, val in cfg.items():
        opts = ((val or {}).get("options", {}) or {})
        out.append({"key": key, "canon": quota_state.canon(key),
                    "has_key": bool(opts.get("apiKey")),
                    "base_url": opts.get("baseURL", "")})
    _ROSTER_CACHE = (m, out)
    return out


def parse_balance_line(line: str) -> tuple[str, list[dict]] | None:
    """单测锚点（--selftest）：解析一行 v2 日志 billing/balance 行 →
    (provider 规范键, [{show_name, total_units, used_units, remaining_units,
    expires_at}])。行结构（2026-08-29 实测）：日志头 …[usage-stats] billing/balance
    请求完成 {JSON，内含 providerId 与 balances[]}；#191 B 起 expires_at 从
    payload.data.balances（秒 epoch，有效期口径）取——顶栏 balances 无此字段，
    按 entitlement_id 对齐、缺配取最大值（“⏳ 有效期至”展示数据源）。
    非 balance 行/坏 JSON/无 providerId → None。"""
    i = line.find(BALANCE_MARK)
    if i < 0:
        return None
    tail = line[i + len(BALANCE_MARK):].strip()
    j = tail.find("{")
    if j < 0:
        return None
    try:
        d = json.loads(tail[j:])
    except ValueError:
        return None
    prov = _PROV_RE.search(line)
    if not prov:
        return None
    # 有效期：payload.data.balances[].expires_at（秒 epoch）按 entitlement_id 对齐
    exp_by_ent: dict[str, int] = {}
    for pb in ((d.get("payload") or {}).get("data") or {}).get("balances") or []:
        if isinstance(pb, dict) and isinstance(pb.get("expires_at"), (int, float)):
            exp_by_ent[pb.get("entitlement_id") or ""] = int(pb["expires_at"])
    fallback_exp = max(exp_by_ent.values(), default=None)
    bals = []
    for b in d.get("balances", []):
        if not isinstance(b, dict):
            continue
        exp = exp_by_ent.get(b.get("entitlement_id") or "", fallback_exp)
        bals.append({"show_name": b.get("show_name", "?"),
                     "total_units": int(b.get("total_units") or 0),
                     "used_units": int(b.get("used_units") or 0),
                     "remaining_units": int(b.get("remaining_units") or 0),
                     "expires_at": time.strftime("%Y-%m-%d", time.localtime(exp))
                     if exp else ""})
    return quota_state.canon(prov.group(1)), bals


def _absorb_balance(line: str, data: dict) -> None:
    r = parse_balance_line(line)
    if r:
        prov, bals = r
        for b in bals:
            data.setdefault(prov, {})[b["show_name"]] = b   # 后行覆盖前行=取最新


def scan_usage_log() -> dict:
    """最近 USAGE_MAX_FILES 份 v2 日志的 billing/balance 增量扫描（5min TTL）。
    增量：最末文件按 offset 续读；旧文件只全量扫一次（done 集）；日滚（文件名列表
    变化）整体重置。返回 {provider 规范键: {show_name: balance dict}}。"""
    if quota_state.CODEX_BACKEND:
        return {}
    now = time.time()
    c = _USAGE_CACHE
    if c["files"] is not None and now - c["ts"] < USAGE_TTL:
        return c["data"]
    try:
        logs = sorted(V2_LOGS.glob("*.log"))[-USAGE_MAX_FILES:]
    except OSError:
        return c["data"]
    names = tuple(p.name for p in logs)
    if c["files"] != names:
        c["files"], c["offset"], c["data"], c["done"] = names, 0, {}, set()
    if not logs:
        c["ts"] = now
        return c["data"]
    try:
        for p in logs[:-1]:
            if p.name not in c["done"]:
                with p.open(encoding="utf-8", errors="replace") as fh:
                    for line in fh:   # 逐行：parse_balance_line 按单行截取行尾 JSON
                        _absorb_balance(line, c["data"])
                c["done"].add(p.name)
        last = logs[-1]
        with last.open(encoding="utf-8", errors="replace") as fh:
            fh.seek(c["offset"])
            for line in fh:
                _absorb_balance(line, c["data"])
            c["offset"] = fh.tell()
    except OSError:
        pass
    c["ts"] = now
    return c["data"]


def plan_entitlement_status() -> dict:
    """coding-plan-cache entryStatus.items → {规范键: available|not_entitled|<reason>}
    （客户端 entitlement 状态，mtime 缓存；cache 无记录的键=无 entitlement 概念）。"""
    if quota_state.CODEX_BACKEND:
        return {}
    global _ENT_CACHE
    try:
        m = V2_PLAN_CACHE.stat().st_mtime
    except OSError:
        return {}
    if _ENT_CACHE and _ENT_CACHE[0] == m:
        return _ENT_CACHE[1]
    try:
        items = json.loads(V2_PLAN_CACHE.read_text(encoding="utf-8")).get(
            "entryStatus", {}).get("items", {})
    except (OSError, ValueError):
        items = {}
    out = {}
    for key, v in items.items():
        v = v or {}
        st = v.get("status", "")
        out[quota_state.canon(key)] = st if st != "unavailable" else (
            v.get("reason") or "unavailable")
    _ENT_CACHE = (m, out)
    return out


def quota_page_pools() -> list[str]:
    """额度页渲染名单（#301 增补 E）：三主力=quota_state.GLM_POOLS，归档池不渲染
    （名册退出=显示退出，E 第 2 条；旧 #184「v2 config 全名单」口径经调度席裁定
    由本卡 E 取代、随后续单修订——#301 REWORK 回执已登记）。"""
    return list(quota_state.GLM_POOLS)


def quota_page_data() -> list[dict]:
    """#184 E 额度页聚合视图 → #301 增补 E 改三主力行制：渲染名单=quota_page_pools()
    （GLM_POOLS 三池，BM-Max/Team1/BM-API 短名），每行 label=展示短名、full=tooltip
    （全称+重置窗口，quota_state.pool_tooltip）。数据源优先级在视图里并存：
    usage（v2 日志 balance，服务端权威）→ balance（#191 B 余额 API 回包摘要，
    quota_state.refresh_balances 后台线程挂 45s 周期写入账本）→ runs_used_m（工人
    聚合兜底）→ 未配置；ent=entitlement 状态；run_state/run_detail=#184 A 运行态账本。"""
    usage = scan_usage_log()
    ents = plan_entitlement_status()
    qst = load_quota_state()
    runs_used: dict[str, float] = {}
    for v in load_runs().values():
        t = (v.get("usage") or {}).get("totalTokens", 0)
        if t:
            k = quota_state.canon(v.get("provider", ""))
            runs_used[k] = runs_used.get(k, 0) + t
    v2cfg = {} if quota_state.CODEX_BACKEND else quota_state.load_v2_config()
    out = []
    for ck in quota_page_pools():
        ent = quota_state.entry(qst, ck)
        out.append({
            "key": ck, "canon": ck,
            "label": quota_state.POOL_DISPLAY.get(ck) or provider_display(ck),
            "full": quota_state.pool_tooltip(ck),   # 增补 E 第 4 条：tooltip=全称+重置窗口
            "has_key": quota_state.pool_opts(ck, v2cfg) is not None,
            "ent": ents.get(ck, ""),
            "run_state": ent["state"],
            "run_detail": ent,
            "balance": ent.get("last_balance") or {},   # #191 B：余额 API 真值摘要
            "usage": usage.get(ck, {}),
            "runs_used_m": round(runs_used.get(ck, 0) / 1e6, 1),
        })
    return out


def selftest() -> tuple[bool, list[str]]:
    """#184 E+#191 B 单测锚点：构造样例日志行断言解析（不触网、不读真实 v2 日志）。"""
    ok: list[str] = []
    line = ('[2026-08-29 00:02:08.185] [info] [pid:9624] [main] [host-log] (local-1) [host] '
            '[pid:8444] [usage-stats] billing/balance 请求完成 {"balanceCount":1,'
            '"balances":[{"entitlement_id":"ent_wk_0828_glm_5p3f","show_name":"GLM-5.3-Flash",'
            '"total_units":300000000,"used_units":1893562,"remaining_units":298106438,'
            '"available_units":298106438,"reserved_units":null}],"code":0,"durationMs":108,'
            '"msg":"","payload":{"providerId":"builtin:bigmodel-start-plan","data":{'
            '"server_time":1787932928,"balances":[{"entitlement_id":"ent_wk_0828_glm_5p3f",'
            '"expires_at":1788138000}]}}}')
    r = parse_balance_line(line)
    ok.append(("balance 行解析：provider 归一+三计量字段+expires_at（#191 B）", r == (
        "bigmodel-start-plan",
        [{"show_name": "GLM-5.3-Flash", "total_units": 300000000,
          "used_units": 1893562, "remaining_units": 298106438,
          "expires_at": time.strftime("%Y-%m-%d", time.localtime(1788138000))}])))
    ok.append(("无 payload 有效期的旧行 → expires_at 空串（向后兼容）",
               parse_balance_line(
                   '[usage-stats] billing/balance 请求完成 {"balances":'
                   '[{"show_name":"X","total_units":1,"used_units":0,"remaining_units":1}],'
                   '"payload":{"providerId":"builtin:bigmodel-start-plan"}}')[1][0]["expires_at"] == ""))
    ok.append(("非 balance 行 → None", parse_balance_line("[info] session created ok") is None))
    ok.append(("坏 JSON → None", parse_balance_line(
        "[usage-stats] billing/balance 请求完成 {broken") is None))
    ok.append(("builtin: 前缀归一进 canon", quota_state.canon("builtin:zai-coding-plan")
               == "zai-coding-plan"))
    ok.append(("provider_display：GLM 池用账本名册、UUID 缩写、归档池仍可读（#301）",
               provider_display("builtin:bigmodel-coding-plan")
               == "BigModel Coding Plan（GLM Coding Max 个人主力）"
               and provider_display("builtin:346fcdfd-6023-4211-91fe-a2e5a6a5cdcb")
               == "Team1（346fcdfd，团队套餐 251775）"
               and provider_display("builtin:d236f9de-2bfa-4edc-b6c4-0eae58eaf86e")
               == "team1（d236f9de，已并入 coding-plan）"  # #270 归档池标签仍可读
               and provider_display("builtin:10bc6b0d-1df8-4a34-8bf5-2a4e60194c39")
               == "opencodego（已退场归档，#301 增补 B）"))
    # ---- #301 增补 E：额度页三主力行制（渲染名单/短名/tooltip 重置窗口/归档隐藏）----
    pools_e = quota_page_pools()
    ok.append(("E1 额度页渲染名单=三主力（GLM_POOLS），opencodego/d236/b7f5 不渲染"
               "（名册退出=显示退出）",
               pools_e == ["bigmodel-coding-plan",
                           "346fcdfd-6023-4211-91fe-a2e5a6a5cdcb", "bigmodel"]
               and quota_state.OC_ARCHIVED_KEY not in pools_e
               and quota_state.TEAM1_ARCHIVED_KEY not in pools_e
               and quota_state.TEAM2_ARCHIVED_KEY not in pools_e))
    disp = {ck: quota_state.POOL_DISPLAY.get(ck) for ck in pools_e}
    ok.append(("E4 展示短名 BM-Max（个人）/Team1/BM-API + tooltip 全称与重置窗口",
               disp == {"bigmodel-coding-plan": "BM-Max（个人）",
                        "346fcdfd-6023-4211-91fe-a2e5a6a5cdcb": "Team1",
                        "bigmodel": "BM-API"}
               and quota_state.pool_tooltip("bigmodel-coding-plan")
               == "BM-Max（个人） · BigModel Coding Plan（GLM Coding Max 个人主力）"
                  " · 重置 周一 11:30"
               and quota_state.pool_tooltip("346fcdfd-6023-4211-91fe-a2e5a6a5cdcb")
               .endswith("重置 周二 20:30")
               and quota_state.pool_tooltip("bigmodel").endswith("重置 周二 20:30")))
    return all(o for _, o in ok), [f"[{'PASS' if o else 'FAIL'}] {n}" for n, o in ok]


def selftest_review_badge() -> tuple[bool, list[str]]:
    """补充卡 G（#195 T3 发现①）单测锚点：审查链徽标/计数纯函数四态（不触网）。"""
    ok: list[tuple[str, bool]] = []
    t0 = time.time()
    rev_running = {"status": "running", "pid": 9, "model": "GLM-5.3",
                   "startedAt": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t0 - 120))}
    bd, key = review_badge("195", {"chain": "全链"}, rev_running, False,
                           alive_fn=lambda p, s=None: True, now=t0)
    ok.append(("G1 审中：徽标带模型+耗时、计数 running",
               bd.startswith("🔬审中·5.3·") and key == "running"))
    bd, key = review_badge("195", {"chain": "全链"}, None, True,
                           alive_fn=lambda p, s=None: False, now=t0)
    ok.append(("G1 待裁：证据包已贴等我、计数 waiting",
               bd == "⏳证据包已贴·等我裁决" and key == "waiting"))
    bd, key = review_badge("195", {"chain": "全链"}, None, False,
                           alive_fn=lambda p, s=None: False, now=t0)
    ok.append(("G1 违规：全链无 T3 证据包、计数 violation",
               bd == "⚠全链无T3证据包" and key == "violation"))
    bd, key = review_badge("195", {"chain": "中链"}, None, False,
                           alive_fn=lambda p, s=None: False, now=t0)
    ok.append(("G1 链级绿：中链不计数", bd == "链:中链✅" and key is None))
    bd, _ = review_badge("195", {"chain": "免"}, None, False,
                         alive_fn=lambda p, s=None: False, now=t0)
    ok.append(("G1 链级绿：免", bd == "链:免✅"))
    bd, key = review_badge("195", {"chain": ""}, None, False,
                           alive_fn=lambda p, s=None: False, now=t0)
    ok.append(("G1 未分级单：零徽标零计数", bd == "" and key is None))
    bd, key = review_badge("195", {"chain": "全链"},
                           {"status": "running", "pid": 9}, False,
                           alive_fn=lambda p, s=None: False, now=t0)
    ok.append(("G1 审查席死且无报告 → 不算审中（归违规由上层判）",
               bd == "⚠全链无T3证据包" and key == "violation"))
    return all(o for _, o in ok), [f"[{'PASS' if o else 'FAIL'}] {n}" for n, o in ok]


def selftest_domain() -> tuple[bool, list[str]]:
    """工单 #231 单测锚点：产品/工具分区判据纯函数（不触网）。
    验收门 4 三断言：G-sp3d→产品 / G-gov→工具 / 无标→工具；另加 trackb 与双标优先。"""
    ok: list[tuple[str, bool]] = []
    ok.append(("D1 分区判据 G-sp3d→产品区", domain_of(["G-sp3d"]) == "prod"))
    ok.append(("D2 分区判据 G-trackb→产品区（与 T1 并挂不误判）",
               domain_of(["T1", "G-trackb"]) == "prod"))
    ok.append(("D3 分区判据 G-gov→工具区", domain_of(["G-gov"]) == "tool"))
    ok.append(("D4 分区判据 无 G- 标签→默认工具区（防漏标混入研发区）",
               domain_of([]) == "tool" and domain_of(None) == "tool"
               and domain_of(["T1", "S-执行中"]) == "tool"))
    ok.append(("D5 双标（治理+产品）产品优先", domain_of(["G-gov", "G-sp3d"]) == "prod"))
    return all(o for _, o in ok), [f"[{'PASS' if o else 'FAIL'}] {n}" for n, o in ok]


def selftest_decision() -> tuple[bool, list[str]]:
    """工单 #267 A → #326 五组制单测锚点：待决可见性改走排队组行——前缀 open 单随
    S-排队 落 queue 组（看板仍可见，前缀标题自明），🔔 计数独立保留（状态行/构成条
    载体）；已关前缀单（裁决完毕）落 merged。不触网，桩板直灌 _rebuild。"""
    ok: list[tuple[str, bool]] = []
    ok.append(("J1 判据：前缀+open → 待决计数；已关/无前缀/空白标题不误判",
               is_decision_pending({"state": "S-排队", "closed": False,
                                    "title": "【待协调人决策】corpus sync 分支合并"})
               and not is_decision_pending({"state": "S-已合", "closed": True,
                                            "title": "【待协调人决策】已裁决"})
               and not is_decision_pending({"state": "S-排队", "closed": False,
                                            "title": "普通排队单"})
               and not is_decision_pending({"state": "S-排队", "closed": False,
                                            "title": ""})
               and not is_decision_pending({"state": "S-排队", "closed": False})))
    st = Store()
    st._board = {
        "266": {"state": "S-排队", "closed": False, "dom": "tool",
                "title": "【待协调人决策】corpus sync 分支合并（跨仓动作留协调人）"},
        "270": {"state": "S-排队", "closed": False, "dom": "tool",
                "title": "【待协调人决策】B-M6 验收判定口径"},
        "271": {"state": "S-排队", "closed": False, "dom": "tool", "title": "普通排队单"},
        "260": {"state": "S-已合", "closed": True, "dom": "tool",
                "title": "【待协调人决策】已裁决旧单"},
    }
    st._workers = []
    st._rebuild()
    snap = st.snapshot()
    qnums = [t["num"] for t in snap["tickets"]["queue"]]
    ok.append(("J2 前缀 open 单随 S-排队 落排队组行（#326 五组制看板可见）",
               "266" in qnums and "270" in qnums))
    ok.append(("J3 普通排队单同组行；已关前缀单落 merged（裁决完毕归档）",
               "271" in qnums
               and [t["num"] for t in snap["tickets"]["merged"]] == ["260"]))
    ok.append(("J4 计数：🔔待决=2（状态行载体保留）且 queue 组共 3 行",
               snap["counts"].get("decision") == 2 and len(qnums) == 3))
    ok.append(("J5 decision 不再是看板组（#326 五组制，无独立分组）",
               "decision" not in snap["tickets"]))
    return all(o for _, o in ok), [f"[{'PASS' if o else 'FAIL'}] {n}" for n, o in ok]


def selftest_board_groups() -> tuple[bool, list[str]]:
    """工单 #326 单测锚点：看板五组归类（board+runs 双 fixture 桩注入，不触网）。
    五组固定顺序：运行·开发(exec_prod)→运行·工具(exec_tool)→待审(review)→
    审核中(review_live)→排队(queue)；S-审查 按活跃审查会话拆组（review_seat_active：
    条目在+status=running+pid 活）；待决单落排队行+🔔 计数保留；阻塞/已合计数不断。"""
    import shutil
    import tempfile
    ok: list[tuple[str, bool]] = []
    tmp = Path(tempfile.mkdtemp(prefix="hud326_"))
    t0 = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 60))
    (tmp / "runs.json").write_text(json.dumps({
        "319": {"pid": 4194401, "status": "running", "startedAt": t0,
                "model": "GLM-5.3-Flash", "tier": "T1", "branch": "t319-work"},
        "319-review": {"pid": 4194402, "kind": "t3-review", "status": "running",
                       "startedAt": t0, "model": "GLM-5.3", "tier": "T1",
                       "branch": "t319-work"},
        "317-review": {"pid": 4194403, "kind": "t3-review", "status": "delivered-pass",
                       "startedAt": t0, "model": "GLM-5.3", "tier": "T1",
                       "branch": "t317-work"},
        "316-review": {"pid": 4194404, "kind": "t3-review", "status": "running",
                       "startedAt": t0, "model": "GLM-5.3", "tier": "T1",
                       "branch": "t316-work"},
    }, ensure_ascii=False), encoding="utf-8")
    global RUNS, pid_alive, refresh_alive_batch
    saved = (RUNS, pid_alive, refresh_alive_batch)
    RUNS = tmp / "runs.json"
    pid_alive = lambda p: p in (4194401, 4194402)  # noqa: E731 — 319 主席+319-review 活；316-review pid 死
    refresh_alive_batch = lambda pids: None        # noqa: E731 — 桩内不跑 tasklist
    try:
        st = Store()
        st._board = {
            "320": {"state": "S-执行中", "closed": False, "dom": "prod",
                    "title": "产品单（G-trackb 执行中）"},
            "321": {"state": "S-执行中", "closed": False, "dom": "tool",
                    "title": "工具单（G-gov 执行中）"},
            "319": {"state": "S-审查", "closed": False, "dom": "prod",
                    "title": "产品单（审查会话活跃）"},
            "318": {"state": "S-审查", "closed": False, "dom": "prod",
                    "title": "产品单（无 review 条目）"},
            "317": {"state": "S-审查", "closed": False, "dom": "tool",
                    "title": "工具单（review status 非 running）"},
            "316": {"state": "S-审查", "closed": False, "dom": "tool",
                    "title": "工具单（review pid 死）"},
            "322": {"state": "S-排队", "closed": False, "dom": "tool",
                    "title": "工具排队单"},
            "266": {"state": "S-排队", "closed": False, "dom": "tool",
                    "title": "【待协调人决策】桩决策单"},
            "323": {"state": "S-阻塞", "closed": False, "dom": "tool",
                    "title": "阻塞单"},
            "300": {"state": "S-已合", "closed": True, "dom": "tool",
                    "title": "已合单"},
        }
        st._t3_reports = set()
        st.poll_workers()
        snap = st.snapshot()
    finally:
        RUNS, pid_alive, refresh_alive_batch = saved
        shutil.rmtree(tmp, ignore_errors=True)
    tks, cnt = snap["tickets"], snap["counts"]
    gnum = lambda g: [t["num"] for t in tks[g]]  # noqa: E731
    ok.append(("B1 G-trackb 执行中 → 运行·开发组（exec_prod）", gnum("exec_prod") == ["320"]))
    ok.append(("B2 G-gov 执行中 → 运行·工具组（exec_tool）", gnum("exec_tool") == ["321"]))
    ok.append(("B3 S-审查+review running → 审核中（review_live）",
               gnum("review_live") == ["319"]))
    ok.append(("B4 S-审查+runs 无 review 条目 → 待审（review）", gnum("review") == ["316", "317", "318"]))
    ok.append(("B5 S-审查+review 已死（status 非 running / pid 死）→ 待审",
               "317" in gnum("review") and "316" in gnum("review")))
    ok.append(("B6 S-排队 → 排队组（queue）", "322" in gnum("queue")))
    ok.append(("B7 待决前缀单随 S-排队 落排队行+🔔 计数保留（#267 载体）",
               "266" in gnum("queue") and cnt.get("decision") == 1))
    ok.append(("B8 阻塞/已合不占看板但仍计数（状态行/构成条/已合 Tab 数据源）",
               cnt.get("blocked") == 1 and cnt.get("merged") == 1
               and gnum("merged") == ["300"]))
    ok.append(("B9 五组固定顺序=GROUPS 前五键（渲染序契约）",
               GROUPS[:5] == ("exec_prod", "exec_tool", "review", "review_live", "queue")))
    ok.append(("B10 审核中计数与审查链 running 计数同源对账（review_seat_active 判据）",
               cnt.get("review_live") == 1 and snap["review_stat"]["running"] == 1))
    ok.append(("B11 活跃审查席行数据在 workers 视图可用（319-review 在列、review_of=319）",
               any(w["num"] == "319-review" and w["review_of"] == "319" and w["alive"]
                   for w in snap["workers"])))
    return all(o for _, o in ok), [f"[{'PASS' if o else 'FAIL'}] {n}" for n, o in ok]


def selftest_dead_seat_delivery() -> tuple[bool, list[str]]:
    """#326 REWORK 单测锚点：死席分级在五组键下复活（发现一行级）+ 已交付·待终裁
    双态（增补，协调人「满屏失联」实看驱动）。全桩注入（runs/board/_exit_ep/
    _delivered，不触网不读真实日志）：
    S1 无回执+退席26min（S-执行中）→ lost 琥珀失联（真失联语义只留给这种）；
    S2 退席5min → grace 宽限；S3 有回执+S-审查+退席60min → delivered（不进失联，
    任何时长）；S4 板面行 lost 在 exec_tool 键下复活（发现一回归锚点：旧字面
    g == "exec" 永假死代码）；S5 板面行/工人行 delivered 同源对账；
    S6 S-返工+回执 → delivered（REWORK-3 发现二：工人行状态门补 S-返工）。"""
    import shutil
    import tempfile
    ok: list[tuple[str, bool]] = []
    tmp = Path(tempfile.mkdtemp(prefix="hud326d_"))
    t_start = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 7200))
    (tmp / "runs.json").write_text(json.dumps({
        "330": {"pid": 4194501, "status": "running", "startedAt": t_start,
                "model": "GLM-5.3-Flash", "tier": "T2", "branch": "t330-work"},
        "331": {"pid": 4194502, "status": "running", "startedAt": t_start,
                "model": "GLM-5.3-Flash", "tier": "T1", "branch": "t331-work"},
        "332": {"pid": 4194503, "status": "running", "startedAt": t_start,
                "model": "GLM-5.3-Flash", "tier": "T1", "branch": "t332-work"},
        "333": {"pid": 4194504, "status": "running", "startedAt": t_start,
                "model": "GLM-5.3-Flash", "tier": "T1", "branch": "t333-work"},
    }, ensure_ascii=False), encoding="utf-8")
    global RUNS, pid_alive, refresh_alive_batch, _exit_ep
    now = time.time()
    exits = {"t330-work": now - 26 * 60, "t331-work": now - 5 * 60,
             "t332-work": now - 60 * 60, "t333-work": now - 60 * 60}
    saved = (RUNS, pid_alive, refresh_alive_batch, _exit_ep)
    RUNS = tmp / "runs.json"
    pid_alive = lambda p: False                 # noqa: E731 — 四席全退
    refresh_alive_batch = lambda pids: None     # noqa: E731
    _exit_ep = lambda branch, start_ep=0.0: exits.get(branch, 0.0)  # noqa: E731
    try:
        st = Store()
        st._board = {
            "330": {"state": "S-执行中", "closed": False, "dom": "tool",
                    "title": "无回执退席26min"},
            "331": {"state": "S-执行中", "closed": False, "dom": "tool",
                    "title": "退席5min宽限"},
            "332": {"state": "S-审查", "closed": False, "dom": "prod",
                    "title": "有回执退席60min"},
            "333": {"state": "S-返工", "closed": False, "dom": "tool",
                    "title": "返工单重交付回执（REWORK-3 发现二）"},
        }
        st._t3_reports = set()
        st._delivered = {"332", "333"}   # poll_board 扫描结果直灌（扫描本身需触网）
        st.poll_workers()
        snap = st.snapshot()
    finally:
        RUNS, pid_alive, refresh_alive_batch, _exit_ep = saved
        shutil.rmtree(tmp, ignore_errors=True)
    rows = {w["num"]: w for w in snap["workers"]}
    tks = {t["num"]: t for g in ("exec_tool", "review") for t in snap["tickets"][g]}
    ok.append(("S1 无回执+退席26min（S-执行中）→ 工人行 lost=True（真失联语义保留）",
               rows["330"]["lost"] is True and rows["330"]["grace"] is False
               and rows["330"]["delivered"] is False))
    ok.append(("S2 退席5min → grace 宽限（中性「退席」，不误报失联）",
               rows["331"]["grace"] is True and rows["331"]["lost"] is False
               and rows["331"]["delivered"] is False))
    ok.append(("S3 有回执+S-审查+退席60min → delivered=True（不进失联，任何时长）",
               rows["332"]["delivered"] is True and rows["332"]["lost"] is False
               and rows["332"]["grace"] is False))
    ok.append(("S4 发现一行级：#172 死席分级在 exec_tool 键下复活（板面行 lost=True）",
               tks["330"]["lost"] is True and tks["330"]["grace"] is False))
    ok.append(("S5 板面行/工人行 delivered 同源对账（review 组 332 delivered=True）",
               tks["332"]["delivered"] is True))
    ok.append(("S6 S-返工+回执 → delivered=True（REWORK-3 发现二：工人行状态门补返工）",
               rows["333"]["delivered"] is True and rows["333"]["lost"] is False
               and tks["333"]["delivered"] is True))
    return all(o for _, o in ok), [f"[{'PASS' if o else 'FAIL'}] {n}" for n, o in ok]


def selftest_delivered_receipt() -> tuple[bool, list[str]]:
    """#326 REWORK-2 单测锚点（发现一）：交付回执正则双形+issue_comment_facts
    端到端。R1 交付回执形/R2 REWORK 回执形（本轮严重项：原 交付?回执 的 ? 只辖
    「付」致返工形整体漏配）/R3 返工字样变体/R4 非回执形不误命中（催审/T3 报告/
    中场报告/空体）；F1-F3 单页与多评论取最新语义；F4 分页到末页（>50 条评论的
    单首页末条≠最新）；F5 urlopen 异常 → (False, False) 缺证回落。urlopen/_auth
    全桩（还原于 finally），不触网不读凭据。"""
    import urllib.request
    urllib_request = urllib.request   # 别名：嵌套函数内打全局桩/还原用
    ok: list[tuple[str, bool]] = []

    def hit(body: str) -> bool:
        return bool(DELIVERED_RE.match(body.lstrip()))

    ok.append(("R1 交付回执形命中", hit("## 工单 #195 交付回执")))
    ok.append(("R2 REWORK 回执形命中（REWORK-2 严重项回归锚点）",
               hit("## 工单 #326 REWORK 回执")
               and hit("## 工单 #305 REWORK 回执\n\n正文第二行")))
    ok.append(("R3 返工字样变体命中（保守兼容）", hit("## 工单 #301 返工回执")))
    ok.append(("R4 非回执形不误命中（催审/T3 报告/中场报告/空）",
               not hit("⚡ HUD 催审（12:00）：请调度席优先复核本单。")
               and not hit("### T3 预审报告")
               and not hit("## 工单 #326 中场报告")
               and not hit("")))

    class _FakeResp:
        def __init__(self, payload):
            self._p = payload

        def read(self):
            return json.dumps(self._p).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def run_facts(pages) -> tuple[bool, bool, int]:
        """按调用序返回预制评论页跑 issue_comment_facts（urlopen/_auth 全局桩，
        还原于 finally；json.load 走 resp.read()）。pages=None → urlopen 抛异常。"""
        global _auth
        calls = {"n": 0}

        def _open(req, timeout=8):
            if pages is None:
                raise OSError("network down")
            page = calls["n"]
            p = pages[page] if page < len(pages) else []
            calls["n"] += 1
            return _FakeResp([{"id": page * 50 + i + 1, **row}
                              for i, row in enumerate(p)])

        saved_auth, saved_open = _auth, urllib_request.urlopen
        _auth = lambda: "stub"  # noqa: E731 — 桩内不读凭据
        urllib_request.urlopen = _open
        try:
            has_t3, rc = issue_comment_facts("195")
            return has_t3, rc, calls["n"]
        finally:
            _auth = saved_auth
            urllib_request.urlopen = saved_open

    t3h = "### T3 预审报告"
    ok.append(("F1 单页最新=交付回执 → delivered=True",
               run_facts([[{"body": "开工了"}, {"body": "## 工单 #195 交付回执"}]])[:2]
               == (False, True)))
    ok.append(("F2 T3 报告+REWORK 回执两事实同取", run_facts(
        [[{"body": t3h}, {"body": "## 工单 #195 REWORK 回执"}]])[:2] == (True, True)))
    ok.append(("F3 回执后新评论顶掉最新 → delivered=False（降灰不误报）",
               run_facts([[{"body": "## 工单 #195 交付回执"},
                           {"body": "⚡ HUD 催审"}]])[:2] == (False, False)))
    full = [{"body": f"评论 {i}"} for i in range(50)]
    ok.append(("F4 分页到末页取真最新（>50 条单）", run_facts(
        [full, [{"body": "## 工单 #195 REWORK 回执"}]]) == (False, True, 3)))
    ok.append(("F5 拉取异常 → (False, False) 缺证回落不假绿",
               run_facts(None) == (False, False, 0)))
    return all(o for _, o in ok), [f"[{'PASS' if o else 'FAIL'}] {n}" for n, o in ok]


def selftest_scan_issue_facts() -> tuple[bool, list[str]]:
    """#326 REWORK-3 发现二单测锚点：扫描状态门含 S-返工（facts_fn 桩，零网络）。
    G1 返工单+回执 → dlvd 在册（本轮严重项回归锚点）；G2 执行中+回执 → dlvd；
    G3 审查单 T3+回执双入；G4 已关/排队/阻塞/未标不扫（facts 零调用）；
    G5 无回执不误入。"""
    ok: list[tuple[str, bool]] = []
    calls: list[str] = []

    def fake_facts(num: str) -> tuple[bool, bool]:
        calls.append(num)
        return {"319": (True, False)}.get(num, (False, False))   # 319=T3 报告在册

    board = {
        "318": {"state": "S-返工", "closed": False},
        "319": {"state": "S-审查", "closed": False},
        "320": {"state": "S-执行中", "closed": False},
        "321": {"state": "S-排队", "closed": False},
        "322": {"state": "S-阻塞", "closed": False},
        "323": {"state": "S-未标", "closed": False},
        "300": {"state": "S-已合", "closed": True},
    }

    def facts_receipt(num: str) -> tuple[bool, bool]:
        calls.append(num)
        return (False, True)   # 所有被扫到的单都命中回执形——用 calls 断言门

    _, dlvd = scan_issue_facts(board, facts_fn=facts_receipt)
    ok.append(("G1 扫描门含 S-返工（回执在册）", "318" in dlvd))
    ok.append(("G2 扫描门含 S-执行中（回执在册）", "320" in dlvd))
    ok.append(("G3 扫描门含 S-审查（回执在册）", "319" in dlvd))
    ok.append(("G4 已关/排队/阻塞/未标不扫（facts 零调用）",
               sorted(calls) == ["318", "319", "320"]))
    hits, dlvd2 = scan_issue_facts(board, facts_fn=fake_facts)
    ok.append(("G5 审查单 T3 在册入 hits；无回执不误入 dlvd",
               hits == {"319"} and dlvd2 == set()))
    return all(o for _, o in ok), [f"[{'PASS' if o else 'FAIL'}] {n}" for n, o in ok]


def selftest_poll_workers() -> tuple[bool, list[str]]:
    """issue #231 REWORK-1（增补 B2）单测锚点：S-审查 工单+其 running review 席的桩数据
    走通 poll_workers 不抛、workers 列表正常产出——冻结根因回归锚点（旧代码 review_badge
    内双参调 pid_alive 每轮 TypeError 被 _poll 吞 → workers 永不更新）。单参 pid_alive 桩
    即断言本体：旧双参调用对单参桩立即 TypeError。全程桩数据，不触网不读真实 runs/board。"""
    import shutil
    import tempfile
    ok: list[tuple[str, bool]] = []
    tmp = Path(tempfile.mkdtemp(prefix="hud231_"))
    t0 = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 60))
    (tmp / "runs.json").write_text(json.dumps({
        "231": {"pid": 4194301, "status": "running", "startedAt": t0,
                "model": "GLM-5.3-Flash", "tier": "T1", "branch": "t231-work"},
        "231-review": {"pid": 4194302, "kind": "t3-review", "status": "running",
                       "startedAt": t0, "model": "GLM-5.3", "tier": "T1",
                       "branch": "t231-work"},
    }, ensure_ascii=False), encoding="utf-8")
    global RUNS, pid_alive, refresh_alive_batch
    saved = (RUNS, pid_alive, refresh_alive_batch)
    RUNS = tmp / "runs.json"
    pid_alive = lambda p: True            # noqa: E731 — 单参桩=回归锚点（双参即炸）
    refresh_alive_batch = lambda pids: None  # noqa: E731 — 桩内不跑 tasklist
    err = None
    try:
        st = Store()
        st._board = {"231": {"state": "S-审查", "title": "桩单（S-审查+review running）",
                             "closed": False, "dom": "tool"}}
        st._t3_reports = set()
        st.poll_workers()
        snap = st.snapshot()
    except Exception as e:  # noqa: BLE001 — 捕获即锚点失败，err 带回因
        err = e
    finally:
        RUNS, pid_alive, refresh_alive_batch = saved
        shutil.rmtree(tmp, ignore_errors=True)
    wnums = [w["num"] for w in snap.get("workers", [])] if err is None else []
    ok.append(("W1 S-审查+running review 桩走通 poll_workers 不抛（#231 冻结根因回归）",
               err is None))
    ok.append(("W2 workers 列表正常产出（主席 231+审查席 231-review 均在列）",
               err is None and "231" in wnums and "231-review" in wnums))
    ok.append(("W3 G 卡徽标同轮走通：S-审查 行挂 🔬审中、审查计数 running=1"
               "（#326 五组制：该单落 review_live 审核中组）",
               err is None and snap["tickets"]["review_live"][0]["badge"].startswith("🔬审中")
               and snap["review_stat"]["running"] == 1))
    return all(o for _, o in ok), [f"[{'PASS' if o else 'FAIL'}] {n}" for n, o in ok]


def selftest_heartbeat() -> tuple[bool, list[str]]:
    """#289④ 单测锚点：心跳内容判活四态+红文件聚合 alert（全离线桩，不读真实日志）。"""
    import tempfile
    ok: list[tuple[str, bool]] = []
    tmp = Path(tempfile.mkdtemp(prefix="hud289hb-"))
    now = time.mktime(time.strptime("2026-09-01 12:00:00", "%Y-%m-%d %H:%M:%S"))
    log = tmp / "hb.log"

    def round_txt(ep: float, ver: bool = True) -> str:
        head = time.strftime("[%Y/%m/%d %H:%M:%S] ==== mb-patrol-gate round ====",
                             time.localtime(ep))
        return head + ("\n" if ver else "") + \
            ("ACTIONS(1):\npatrol v3.18 · 2026-09-01 · #289\n" if ver else "（进行中）\n")

    log.write_text(round_txt(now - 18 * 60), encoding="utf-8")
    hb = heartbeat_status(log, now=now)
    ok.append(("H1 新鲜完整轮 → ok（末轮版本行签名判活，18m 前仍 ≤60m）",
               hb["state"] == "ok" and hb["ver"] == "3.18" and hb["age_min"] == 18.0))
    log.write_text(round_txt(now - 18 * 60, ver=False), encoding="utf-8")
    ok.append(("H2 末轮无版本行（进行中/中断）→ hung（短窗内不算停摆）",
               heartbeat_status(log, now=now)["state"] == "hung"))
    log.write_text(round_txt(now - 95 * 60), encoding="utf-8")
    ok.append(("H3 末轮 95m 前 → stale（>60m 即停摆，轮次完整性不再影响结论）",
               heartbeat_status(log, now=now)["state"] == "stale"))
    hb = heartbeat_status(tmp / "nope.log", now=now)
    ok.append(("H4 日志缺失 → none（无法判活按不健康上报，宁误报不盲信）",
               hb["state"] == "none"))
    # 聚合：哨兵红文件在册 → alert（心跳 ok 也红——红文件是哨兵的实报）
    # #326 顺手修：HEARTBEAT_LOG 一并入桩——原版漏桩致聚合读真实 gate 心跳日志，
    # 自检结论随巡检实况漂移（2026-09-02 实测：真实心跳 >60min 停更时 H5 环境性 FAIL）
    global SENTINEL_RED, DESK_RED, SENTINEL_LAST, HEARTBEAT_LOG
    saved = (SENTINEL_RED, DESK_RED, SENTINEL_LAST, HEARTBEAT_LOG)
    try:
        HEARTBEAT_LOG = log
        SENTINEL_RED = tmp / "sentinel-red.txt"
        DESK_RED = tmp / "desk-red.txt"
        SENTINEL_LAST = tmp / "sentinel-last.txt"
        SENTINEL_LAST.write_text(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 300)),
                                 encoding="utf-8")
        log.write_text(round_txt(now - 18 * 60), encoding="utf-8")
        agg = heartbeat_snapshot(now=now)
        ok.append(("H5 聚合：心跳 ok+哨兵落痕新鲜（5.0min）+零红文件 → 不 alert",
                   agg["state"] == "ok" and not agg["alert"]
                   and agg["sentinel_age_min"] == 5.0))
        SENTINEL_RED.write_text("红", encoding="utf-8")
        ok.append(("H6 聚合：哨兵红文件在册 → alert（异构互查实报直达 HUD）",
                   heartbeat_snapshot(now=now)["alert"] is True))
    finally:
        SENTINEL_RED, DESK_RED, SENTINEL_LAST, HEARTBEAT_LOG = saved
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
    return all(o for _, o in ok), [f"[{'PASS' if o else 'FAIL'}] {n}" for n, o in ok]


class Store:
    """工单+工人双视图仓库。poll_* 只允许后台线程调；snapshot 任意线程可调。"""

    WORKER_DEAD_CAP = 12   # 工人视图：失联/待审席最多保留条数（在跑席不限）

    def __init__(self) -> None:
        self._lk = threading.Lock()
        self._board: dict = {}
        self._workers: list[dict] = []
        self._done_workers: list[dict] = []   # 已完结席（#170：折叠行数据源，按结束时间倒序）
        self._tickets: dict[str, list[dict]] = {g: [] for g in GROUPS}
        self._counts: dict = {}
        self._qstate: dict = {}               # #184：额度运行态账本快照（45s 同 board 周期）
        self._heartbeat: dict = {}            # #289④：心跳/红文件聚合快照（45s 周期）
        self._dmode: dict = {}                # #446 REWORK-1：派单模式行摘要（hud_snap，45s 同周期）
        self._usage: dict = {"ok": False, "asOf": "",
                             "note": "Usage ledger not ready (waiting first background build)"}
        self.sync_t = "--:--"
        self.board_ok = True
        self._dur_keep: dict[str, int] = {}   # 工人死后时长冻结在最后已知值
        self._runs_top: dict = {}             # runs 原始数据（G 卡徽标+#326 审查会话判活数据源）
        # 补充卡 G（#195）：审查可见性——T3 证据包扫描结果/徽标/计数（K=待裁+违规）
        self._t3_reports: set[str] = set()
        self._t3_scan_ts = 0.0
        # #326 REWORK：已贴交付回执的 open 单（poll_board 300s 同轮扫描，
        # 死席「已交付·待终裁」中性态判据，防已交付席被误标琥珀失联）
        self._delivered: set[str] = set()
        self._review_badges: dict[str, str] = {}
        self._review_stat: dict = {"running": 0, "waiting": 0, "violation": 0}

    # ── 后台线程入口 ────────────────────────────────────────────────
    def poll_board(self) -> None:
        data, ok = gitea_issues()
        qst = load_quota_state()   # #184 C：运行态账本 45s 轮询（本地文件，失败给旧值语义同 board）
        hb = heartbeat_snapshot()  # #289④：心跳/红文件聚合（全本地读，45s 同 board 周期）
        dm = dispatch_mode.hud_snap()  # #446 REWORK-1：模式行（同源 load_mode，本地读，45s 同周期）
        # G 卡（#195）：S-审查 工单 T3 证据包扫描（300s TTL——待审单通常 0-3 张；
        # 失败保留旧扫描结果，不误导徽标）
        now = time.time()
        if ok and now - self._t3_scan_ts > 300:
            # #326 REWORK-3：单次扫描两事实（T3 在册/交付回执在册），状态门含
            # S-返工（返工重交付回执同要在册，scan_issue_facts 纯函数可注入自检）
            self._t3_reports, self._delivered = scan_issue_facts(data)
            self._t3_scan_ts = now
        with self._lk:
            if ok:
                self._board = data      # B.3：失败时保留旧数据不清空
            if qst:
                self._qstate = qst
            self.board_ok = ok
            self._heartbeat = hb
            self._dmode = dm
            self.sync_t = time.strftime("%H:%M:%S")
            self._rebuild()

    def poll_workers(self) -> None:
        runs = load_runs()
        self._runs_top = runs  # G 卡徽标数据源（runs[n]["chain"]/<n>-review 键）
        now = time.time()
        refresh_alive_batch(v.get("pid") for v in runs.values())
        rows = []
        for num, v in runs.items():
            alive = pid_alive(v.get("pid"))
            start_ep = parse_ts(v.get("startedAt", ""))
            if alive and start_ep:
                dur = int(now - start_ep)
                self._dur_keep[num] = dur
            else:
                dur = self._dur_keep.get(num, int(max(0, now - start_ep))
                                         if start_ep else 0)
            board = self._board.get(num, {})
            channel = v.get("channel", "env")
            status = v.get("status", "")
            end_raw = v.get("finishedAt") or v.get("closedAt") or ""
            branch = v.get("branch", "")
            model = v.get("model", "?")
            ms = model_short(model) or "?"
            # REWORK-1 A2/B：来源缩写/全称（v2 config name 口径）+思考档系统原生值
            # （勿译「思X」）+工人行新格式三段全称 `Source · Model · thought`
            canon_prov = quota_state.canon(v.get("provider", ""))
            src = quota_usage.source_abbr(canon_prov) or "?"
            src_full = quota_usage.source_full(canon_prov)
            thought = (v.get("thoughtLevel") or v.get("thought")
                       or v.get("reasoning") or "?")
            chip = f"{src} · {model} · {thought}"
            chip_short = f"{src}·{ms}·{thought}"
            # REWORK-1 A2/B tooltip 全称行（来源全称·模型·思考档·通道）；
            # #455 增补④：工人节删除后 branch/sessionId 唯一入口=工单卡悬停
            # tooltip——补 branch/sid 字段（板面不再罗列，悬停可查）
            worker_tip = (f"{src_full} · {model} · reasoning={thought} · {channel}"
                          + (f" · branch={branch}" if branch else "")
                          + (f" · sid={v.get('sessionId') or ''}"
                             if v.get("sessionId") else ""))
            is_review = v.get("kind") == "t3-review"  # G 卡 2：T3 审查席（runs <n>-review 键）
            # 失联分级（工单 #172）：pid 死 + 工单 open + S-执行中 时按退席时刻
            # （session.log mtime，缺则 startedAt）分两档；查不到退席时刻保守判失联
            exit_ep = _exit_ep(branch, start_ep) if alive is False else 0.0
            if is_review:
                # 审查席无工单态语义：running 即在岗，死=直接失联琥珀（G 卡 2 同工人）
                exec_dead = alive is False and status == "running"
            else:
                exec_dead = (alive is False and not board.get("closed", False)
                             and board.get("state") == "S-执行中")
            grace = bool(exec_dead and exit_ep
                         and (now - exit_ep) < LOST_GRACE_MIN * 60)
            # 已交付·待终裁（#326 REWORK 增补，协调人 09-02 实看「满屏失联」）：
            # 最新评论=交付回执形 + open + 执行中/返工/审查 → 中性交付态，任何时长
            # 不进失联判定——真失联语义只留给「无回执+退席>超时」（S1 锚点口径）。
            # S-执行中 也入判据：回执已贴而标签翻转滞后的窗口恰是误报重灾区；
            # S-返工 REWORK-3 发现二补入（返工重交付回执，原状态门不放行=架空）
            delivered = (alive is not True and not is_review
                         and not board.get("closed", False)
                         and board.get("state") in ("S-执行中", "S-返工", "S-审查")
                         and num in self._delivered)
            rows.append({
                "num": num,
                "title": board.get("title", v.get("branch", "")),
                "model": model,
                "ms": ms,
                "src": src,
                "src_full": src_full,
                "chip": chip,               # REWORK-1 A2/B：`Source · Model · thought` 全称
                "chip_short": chip_short,   # 紧凑形态（顶栏面板行/芯片）
                "worker_tip": worker_tip,   # 悬停全称行（REWORK-1 A2/B）
                "tier": v.get("tier", "?"),
                "review": is_review,
                "review_of": num.split("-", 1)[0] if is_review else num,
                "thought": thought,
                "channel": channel,
                "alive": alive,
                "probe_unknown": alive is None,
                # grace：退席 <25min 的中性「退席」；lost：超时仍 S-执行中的真失联
                # （已交付席不进失联：delivered 中性态优先，#326 REWORK）
                "grace": grace,
                "lost": bool(exec_dead) and not grace and not delivered,
                "delivered": delivered,
                "exit_ep": exit_ep,
                "dur": dur,
                "start_ep": start_ep,
                "branch": branch,
                "sid": v.get("sessionId") or "",
                "status": status,
                # finished（#170）：runs status 已完结族 或 对应 issue 已 closed
                "finished": status in RUN_DONE_EXACT
                or status.startswith(RUN_DONE_PREFIX) or board.get("closed", False),
                # 折叠行内信息：池名缩写 + 结束时间（finishedAt→closedAt 兜底）
                "pool": pool_short(v.get("provider", "")),
                "end_ep": parse_ts(end_raw),
                "end_txt": end_raw[5:16] if len(end_raw) >= 16 else "",
                "dir": bool(branch) and (WORKERS / branch).exists(),
                "log": bool(branch) and (WORKERS / branch / "session.log").exists(),
            })
        # 分区（#170）：已完结整体进折叠区（pid 复用误活不影响口径）；其余按在跑/失联待审
        active = [r for r in rows if r["alive"] and not r["finished"]]
        unknown = [r for r in rows if r["alive"] is None and not r["finished"]]
        wait = [r for r in rows if r["alive"] is False and not r["finished"]]
        wait.sort(key=lambda r: (-r["start_ep"], str(r["num"])))
        wait = wait[: self.WORKER_DEAD_CAP]
        active.sort(key=lambda r: (-r["start_ep"], str(r["num"])))
        done = sorted((r for r in rows if r["finished"]),
                      key=lambda r: (-r["end_ep"], str(r["num"])))
        # G 卡 1+3（#195）：S-审查 工单徽标 + 审查计数（K=待裁+违规，HUD 标红判据）
        badges: dict[str, str] = {}
        stat = {"running": 0, "waiting": 0, "violation": 0}
        for num, b in self._board.items():
            if b.get("closed") or b.get("state") != "S-审查":
                continue
            reviews = [self._runs_top[key] for key in (
                f"{num}-review", f"{num}-review-a", f"{num}-review-b"
            ) if isinstance(self._runs_top.get(key), dict)]
            rev = next((item for item in reviews if review_seat_active(item)),
                       reviews[0] if reviews else None)
            bd, key = review_badge(num, self._runs_top.get(num) or {},
                                   rev,
                                   num in self._t3_reports, now=now)
            if bd:
                badges[num] = bd
            if key:
                stat[key] += 1
        with self._lk:
            self._workers = active + unknown + wait
            self._done_workers = done
            self._review_badges = badges
            self._review_stat = stat
            self._rebuild(len(active), len(rows), len(done))

    def poll_usage(self, force: bool = False) -> None:
        """#287：用量账本轮询（仅后台线程调）——quota_usage.build_summary 内置
        5min TTL+mtime 锚点与原子落盘；失败保留旧快照（同 board 失败保留语义）。"""
        try:
            summ = quota_usage.build_summary(force=force)
        except Exception:  # noqa: BLE001 — 聚合失败不杀 poll 线程，旧数据续用
            return
        if summ.get("unsupported") is True:
            summ = {**summ, "ok": False}  # replace stale measured data, never report zero as measured
        with self._lk:
            self._usage = summ

    # ── 视图建模（持锁调用）─────────────────────────────────────────
    def _rebuild(self, alive_n=None, total_n=None, done_n=None) -> None:
        by_num = {r["num"]: r for r in self._workers}
        tks: dict[str, list[dict]] = {g: [] for g in GROUPS}
        dec_n = 0
        for num, v in self._board.items():
            st = v.get("state", "S-未标")
            if is_decision_pending(v):
                dec_n += 1
            # #326 五组制归类：执行中按域拆（dom=domain_of 预计算，patrol board_state
            # pool 字段同源口径）；S-审查 按活跃审查会话拆 审核中(review_live)/待审；
            # #267 待决单不再独立成组——随 S-排队 落 queue 组行（看板可见，前缀标题
            # 自明），🔔 计数保留（dec_n→counts，状态行/构成条数据源不断）
            reviews = [(self._runs_top or {}).get(key) for key in (
                f"{num}-review", f"{num}-review-a", f"{num}-review-b"
            )]
            g = ("exec_prod" if st in ("S-执行中", "S-返工") and v.get("dom") == "prod"
                 else "exec_tool" if st in ("S-执行中", "S-返工")
                 else "review_live" if st == "S-审查"
                 and any(review_seat_active(review) for review in reviews)
                 else "review" if st == "S-审查"
                 else "blocked" if st == "S-阻塞"
                 else "queue" if st == "S-排队"
                 else "merged" if st == "S-已合" else "unlabeled")
            w = by_num.get(num)
            # 交叉引用分级（#172，#326 REWORK 发现一：组键改五组制后判据随键迁移——
            # 原字面 g == "exec" 在 exec_prod/exec_tool 下永假成死代码，板面死席
            # 恒绿脉冲）：组内死席——grace=灰退席；lost=琥珀失联
            # （含 S-返工 死席沿用琥珀：其本就不在巡检宽限语义内）
            dead_exec = bool(w and w["alive"] is False) and g in ("exec_prod", "exec_tool")
            badge = self._review_badges.get(num, "")
            tks[g].append({
                "num": num, "title": v.get("title", ""), "state": st,
                # 工人芯片（REWORK-1 A2/B）：`Source · Model · thought` 全称+紧凑形态
                "chip": w["chip"] if w else "",
                "chip_short": w["chip_short"] if w else "",
                "tier": w["tier"] if w else "",
                "worker_tip": w["worker_tip"] if w else "",
                "probe_unknown": bool(w and w.get("probe_unknown")),
                "grace": dead_exec and bool(w["grace"]),
                "lost": dead_exec and not bool(w["grace"]),
                # 已交付·待终裁（#326 REWORK）：最新评论=交付回执形的 open 单（板面
                # 执行卡用它把「⚠工人失联」降级为中性交付态——标签翻转滞后窗口）
                "delivered": num in self._delivered,
                "dir": bool(w and w["dir"]), "log": bool(w and w["log"]),
                "branch": w["branch"] if w else "",
                # G 卡 1（#195）：审查链徽标（S-审查 行尾；⚠=REVIEW-MANDATORY 违规标红）
                "badge": badge, "badge_warn": badge.startswith("⚠"),
                # 产品/工具域（#231）：gitea_issues 已按 domain_of 预计算；
                # 旧板数据/桩缺 dom 时兜底工具区（宁沉工具段不混研发段）
                "dom": v.get("dom", "tool"),
            })
        for g in GROUPS:
            tks[g].sort(key=lambda t: int(t["num"]) if str(t["num"]).isdigit() else 10**9)
        self._tickets = tks
        self._counts = {g: len(tks[g]) for g in GROUPS}
        self._counts["workers_unknown"] = sum(w.get("probe_unknown", False)
                                              for w in self._workers)
        self._counts["decision"] = dec_n   # #267 🔔 计数载体（状态行/构成条/顶栏）
        if alive_n is not None:
            self._counts["workers_alive"] = alive_n
            self._counts["workers_total"] = total_n
        if done_n is not None:
            self._counts["workers_done"] = done_n

    # ── 渲染线程入口 ────────────────────────────────────────────────
    def snapshot(self) -> dict:
        with self._lk:
            return {"sync_t": self.sync_t, "board_ok": self.board_ok,
                    "tickets": {g: list(self._tickets[g]) for g in GROUPS},
                    "workers": list(self._workers),
                    "workers_done": list(self._done_workers),
                    "counts": dict(self._counts),
                    "qstate": dict(self._qstate),       # #184 C：渲染线程读，不持锁做 IO
"usage": dict(self._usage),         # #287：用量投影（后台线程聚合，渲染零盘 IO）
                    "review_stat": dict(self._review_stat),  # G 卡 3：审查计数（K=待裁+违规）
                    "heartbeat": dict(self._heartbeat),  # #289④：心跳行+顶红条数据源
                    "dmode": dict(self._dmode)}  # #446 REWORK-1：HUD 模式行（后台采集，渲染零盘 IO）


def selftest_usage() -> tuple[bool, list[str]]:
    """工单 #287 单测锚点：用量投影经 poll_usage 进 snapshot（聚合器打桩，不触真实
    db/账本）；初始未采集态如实带 note（HUD 空态判据）。"""
    ok: list[tuple[str, bool]] = []
    st = Store()
    ok.append(("U1 初始未采集：snapshot.usage.ok=False 且带 note（HUD 空态可辨）",
               st.snapshot()["usage"].get("ok") is False
               and bool(st.snapshot()["usage"].get("note"))))
    saved = quota_usage.build_summary
    quota_usage.build_summary = lambda force=False: {  # noqa: E731 — 聚合器打桩
        "ok": True, "asOf": "T0", "note": "", "coverage": {}, "notes": [],
        "today": {"total": 1234, "calls": 9, "providers": [], "models": [], "roles": []},
        "yesterday": {}, "last7": {}, "last7Days": []}
    try:
        st.poll_usage()
        u = st.snapshot()["usage"]
    finally:
        quota_usage.build_summary = saved
    ok.append(("U2 poll_usage 后投影进 snapshot：ok=True+今日摘要透传（渲染线程零盘 IO）",
               u.get("ok") is True and u.get("asOf") == "T0"
               and u.get("today", {}).get("total") == 1234))
    return all(o for _, o in ok), [f"[{'PASS' if o else 'FAIL'}] {n}" for n, o in ok]


def selftest_worker_row() -> tuple[bool, list[str]]:
    """REWORK-1 A2/B 单测锚点：工人行新格式 `Source · Model · thought` 全称+
    来源映射（BM-Plan/OCG 两真实来源，v2 config 换桩根确定性断言）+思考档原生值
    （env 通道也用系统原生值，勿「env默认/思X」）。"""
    import shutil
    import tempfile
    ok: list[tuple[str, bool]] = []
    tmp = Path(tempfile.mkdtemp(prefix="hud287_"))
    (tmp / "runs.json").write_text(json.dumps({
        "258": {"pid": 4194305, "status": "running", "model": "GLM-5.3-Flash",
                "tier": "T2", "branch": "t258-work", "channel": "env",
                "sessionId": "sess_t258_demo0123456789",
                "provider": "builtin:bigmodel-coding-plan", "reasoning": "max",
                "startedAt": time.strftime("%Y-%m-%d %H:%M:%S",
                                           time.localtime(time.time() - 60))},
        "260": {"pid": 4194306, "status": "running", "model": "GLM-5.3",
                "tier": "T1", "branch": "t260-work", "channel": "app-server",
                "provider": "10bc6b0d-1df8-4a34-8bf5-2a4e60194c39",
                "thoughtLevel": "high",
                "startedAt": time.strftime("%Y-%m-%d %H:%M:%S",
                                           time.localtime(time.time() - 60))},
    }, ensure_ascii=False), encoding="utf-8")
    cfg = tmp / "v2config.json"
    cfg.write_text(json.dumps({"provider": {
        "builtin:bigmodel-coding-plan": {"name": "BigModel - Coding Plan"},
    }}), encoding="utf-8")
    global RUNS, pid_alive, refresh_alive_batch, quota_state
    saved = (RUNS, pid_alive, refresh_alive_batch, quota_state.V2_CONFIG_PATH)
    RUNS = tmp / "runs.json"
    pid_alive = lambda p: True            # noqa: E731
    refresh_alive_batch = lambda pids: None  # noqa: E731
    quota_state.V2_CONFIG_PATH = str(cfg)
    quota_usage._CONFIG_NAMES_CACHE = None   # 名册缓存换桩后失效
    err = None
    try:
        st = Store()
        st._board = {}
        st.poll_workers()
        rows = {w["num"]: w for w in st.snapshot()["workers"]}
    except Exception as e:  # noqa: BLE001
        err = e
        rows = {}
    finally:
        RUNS, pid_alive, refresh_alive_batch, quota_state.V2_CONFIG_PATH = saved
        shutil.rmtree(tmp, ignore_errors=True)
    w258, w260 = rows.get("258", {}), rows.get("260", {})
    ok.append(("F1 行格式三段全称：`BM-Plan · GLM-5.3-Flash · max`（chip 字段）",
               err is None and w258.get("chip") == "BM-Plan · GLM-5.3-Flash · max"))
    ok.append(("F2 来源映射：coding-plan→BM-Plan；opencodego UUID→OCG",
               w258.get("src") == "BM-Plan" and w260.get("src") == "OCG"))
    ok.append(("F3 来源全称（v2 config name）+思考档原生值（env 通道不译不换）",
               w258.get("src_full") == "BigModel - Coding Plan"
               and w258.get("thought") == "max" and w260.get("thought") == "high"))
    ok.append(("F4 紧凑形态 chip_short 供顶栏面板行",
               w258.get("chip_short") == "BM-Plan·Flash·max"))
    ok.append(("F5 #455 增补④：worker_tip 补 branch/sid（工人节删除后悬停唯一入口）",
               "branch=t258-work" in w258.get("worker_tip", "")
               and "sid=sess_t258_demo0123456789" in w258.get("worker_tip", "")))
    return all(o for _, o in ok), [f"[{'PASS' if o else 'FAIL'}] {n}" for n, o in ok]


def selftest_cred_stall() -> tuple[bool, list[str]]:
    """工单 #483 单测锚点：凭据链硬化（两试+CRED-STALL 可见化+poll 级失败隔离）。
    C1 首试即成不再补试 / C2 首败 10s 补试成功（瞬时慢取救回）/ C3 两试全败抛
    SubprocessError（patrol M-4 同型）/ C4 _auth 全败抛 CredStall（非 SystemExit
    ——HUD 常驻差异点）+[CRED-STALL] 台账行落盘且零凭据（红线）/ C5 gitea_issues
    全败 → ({}, False) 不抛（poll 层兜住）/ C6 poll_board 全败不崩：board_ok=False
    +旧数据保留（本轮跳过）/ C7 凭据恢复后下轮自愈 board_ok=True+新数据进板 /
    C8 _cred_fill 真进程慢命令 1s 有界超时（改回 subprocess.run 收尾悬挂即红）。
    全离线：fill_fn/_cred_token/_cred_fill/STALL_LOG/urlopen 桩注入还原于 finally，
    不触网不读真实凭据。"""
    import contextlib
    import io
    import shutil
    import tempfile
    global _cred_token, _cred_fill, STALL_LOG
    ok: list[tuple[str, bool]] = []
    tmp = Path(tempfile.mkdtemp(prefix="hud483_"))
    stall_log = tmp / "cred-stall.log"

    def _save():
        return (_cred_token, _cred_fill, STALL_LOG)

    def _load(saved) -> None:
        global _cred_token, _cred_fill, STALL_LOG
        _cred_token, _cred_fill, STALL_LOG = saved

    # ---- C1-C3：_cred_token 两试语义（fill_fn 注入，零进程）----
    calls: list[float] = []

    def _fill_ok(t):
        calls.append(t)
        return "pw483"

    ok.append(("C1 credential 首试即成不再补试（单试 5s，patrol M-4 同型）",
               _cred_token(fill_fn=_fill_ok) == "pw483" and calls == [5]))

    def _fill_flaky(t):
        calls.append(t)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(["git"], t)
        return "pw483"

    calls.clear()
    ok.append(("C2 首败 10s 补试成功（瞬时慢取救回整轮）",
               _cred_token(fill_fn=_fill_flaky) == "pw483" and calls == [5, 10]))

    def _fill_dead(t):
        calls.append(t)
        raise subprocess.TimeoutExpired(["git"], t)

    calls.clear()
    try:
        _cred_token(fill_fn=_fill_dead)
        c3 = False
    except subprocess.SubprocessError:
        c3 = calls == [5, 10]
    ok.append(("C3 两试全败重抛最后一次 SubprocessError（超时/无 password 行同待）", c3))

    # ---- C4：_auth 全败 → CredStall+台账（HUD 不退进程差异点+凭据零落盘红线）----
    def _tok_dead(fill_fn=None):
        raise subprocess.TimeoutExpired(["git"], 5)

    saved = _save()
    STALL_LOG = stall_log
    _cred_token = _tok_dead
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                _auth()
                c4 = False
            except CredStall as exc:
                lines = stall_log.read_text(encoding="utf-8").splitlines()
                c4 = (issubclass(CredStall, Exception)
                      and not issubclass(CredStall, SystemExit)
                      and len(lines) == 1 and "[CRED-STALL]" in lines[0]
                      and "password" not in lines[0]
                      and "5+10" in lines[0] and "两试全败" in str(exc))
    finally:
        _load(saved)
    ok.append(("C4 _auth 全败抛 CredStall（非 SystemExit）+[CRED-STALL] 台账行零凭据", c4))

    # ---- C5：gitea_issues 全败 → ({}, False)（真实全链到 _cred_fill 桩，poll 层兜）----
    saved = _save()
    STALL_LOG = stall_log
    _cred_fill = _fill_dead
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            data, gok = gitea_issues()
        ok.append(("C5 gitea_issues 全败 → ({}, False) 不抛（CredStall 被 poll 层兜住）",
                   data == {} and gok is False))
    finally:
        _load(saved)

    # ---- C6/C7：poll_board 全败不崩+旧数据保留 → 桩恢复下轮自愈 ----
    st = Store()
    st._board = {"888": {"state": "S-执行中", "closed": False, "dom": "tool",
                         "title": "旧数据（本轮保留）"}}
    st._t3_reports = set()
    saved = _save()
    STALL_LOG = stall_log
    _cred_fill = _fill_dead
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            st.poll_board()
        snap = st.snapshot()
        c6 = (snap["board_ok"] is False
              and snap["counts"].get("exec_tool") == 1
              and snap["tickets"]["exec_tool"][0]["num"] == "888")
    finally:
        _load(saved)
    ok.append(("C6 poll_board 全败不崩：board_ok=False+旧数据保留（本轮跳过，#483 核心）", c6))

    class _Resp:
        def __init__(self, payload):
            self._p = payload

        def read(self):
            return json.dumps(self._p).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def _open(req, timeout=8):
        if "page=1" not in req.full_url:
            return _Resp([])
        return _Resp([{"number": 999, "state": "open", "title": "新数据（桩 Gitea）",
                       "labels": ["S-排队", "G-gov"]}])

    saved = _save()
    STALL_LOG = stall_log
    _cred_fill = lambda t, cmd=None: "pw483"  # noqa: E731 — 桩内不读凭据
    saved_open = urllib.request.urlopen
    urllib.request.urlopen = _open
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            st.poll_board()
        snap = st.snapshot()
        c7 = (snap["board_ok"] is True and snap["counts"].get("queue") == 1
              and snap["tickets"]["queue"][0]["num"] == "999"
              and stall_log.read_text(encoding="utf-8").count("[CRED-STALL]") >= 1)
    finally:
        urllib.request.urlopen = saved_open
        _load(saved)
    ok.append(("C7 凭据恢复后下轮 poll 自愈：board_ok=True+新数据进板（不退进程持续服务）", c7))

    # ---- C8：_cred_fill 有界超时真进程回归锚（冻结陷阱：收尾悬挂即红）----
    t0 = time.monotonic()
    try:
        _cred_fill(1.0, cmd=["cmd", "/c", "ping", "-n", "9", "127.0.0.1"])
        c8 = False   # 慢命令不该成功
    except subprocess.TimeoutExpired:
        c8 = (time.monotonic() - t0) < 6.5
    except Exception:  # noqa: BLE001
        c8 = False
    ok.append(("C8 _cred_fill 慢命令 1s 超时 <6.5s 有界返回（subprocess.run 收尾悬挂回归即红）",
               c8))
    shutil.rmtree(tmp, ignore_errors=True)
    return all(o for _, o in ok), [f"[{'PASS' if o else 'FAIL'}] {n}" for n, o in ok]


if __name__ == "__main__":  # #184 E：单测锚点入口（python huddata.py --selftest）
    import sys
    _ok, _lines = selftest()
    _ok2, _lines2 = selftest_review_badge()
    _ok3, _lines3 = selftest_domain()   # 工单 #231：分区判据
    _ok4, _lines4 = selftest_decision()  # 工单 #267 A→#326：待决可见性（五组制）
    _ok5, _lines5 = selftest_poll_workers()  # 工单 #231 REWORK-1：冻结根因回归
    _ok6, _lines6 = selftest_heartbeat()  # 工单 #289④：心跳内容判活+红文件聚合
    _ok7, _lines7 = selftest_usage()     # 工单 #287：用量投影进 snapshot
    _ok8, _lines8 = selftest_worker_row()  # 工单 #287 REWORK-1：工人行新格式
    _ok9, _lines9 = selftest_board_groups()  # 工单 #326：看板五组归类（board+runs 双桩）
    _ok10, _lines10 = selftest_dead_seat_delivery()  # #326 REWORK：死席分级+已交付·待终裁
    _ok11, _lines11 = selftest_delivered_receipt()  # #326 REWORK-2：回执正则双形+facts 桩
    _ok12, _lines12 = selftest_scan_issue_facts()  # #326 REWORK-3 发现二：扫描门含 S-返工
    _ok13, _lines13 = selftest_cred_stall()  # 工单 #483：凭据/网络超时硬化（两试+隔离+自愈）
    print("\n".join(_lines + _lines2 + _lines3 + _lines4 + _lines5 + _lines6
                    + _lines7 + _lines8 + _lines9 + _lines10 + _lines11 + _lines12
                    + _lines13))
    _all = (_ok and _ok2 and _ok3 and _ok4 and _ok5 and _ok6 and _ok7 and _ok8
            and _ok9 and _ok10 and _ok11 and _ok12 and _ok13)
    print("HUD DATA SELFTEST:", "PASS" if _all else "FAIL")
    sys.exit(0 if _all else 1)
