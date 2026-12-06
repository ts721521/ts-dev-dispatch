"""Codex 通用开发派单入口。

常用命令：
  python spawn.py <issue号> [--dry-run]
  python spawn.py <issue号> --thought auto|low|medium|high|xhigh|max
  python spawn.py <issue号> --escalate      # 仅已诊断为模型能力瓶颈时，A/B/C 升档
  python spawn.py <issue号> --rework <文件>  # 续接原 Codex 会话处理审查反馈
  python spawn.py review <issue号> [--dry-run] [--rng A..B]
  python spawn.py review <issue号> [--model gpt-6-sol] [--thought high]
  python spawn.py review <issue号> --dual  # strong/standard 两席独立审查
  python spawn.py review <issue号> --repo <本地Git仓路径> --branch <远端分支>
  python spawn.py mode set tier|flash-all|flash-everything|single-model
  python spawn.py mode show
  python spawn.py combos                  # 列出内置多模型黄金组合并标注本机可用性
  python spawn.py status [issue号]
  python spawn.py --self-test

Codex 支持 OpenAI 直连与本机 Magpie 网关模型（随 ~/.codex/config.toml 或全局
~/.codex/dispatch.json 自动识别）。A=均衡分级，B=黄金三角（默认），C=全快速/可显式
升级，D=固定单模型（执行固定单模型，审查默认跟随单模型，也可在方案中单独指定强审模型）。
省略 --thought 与 --thought auto 完全相同，并按目标模型实际支持的思考档位自动对齐。
返工次数、网络错误、Git 或配置故障均不触发模型升级；显式 --escalate 按配置的
快→主力→强三级台阶升档。审查始终使用独立新会话。
"""
import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import codex_runtime
import dispatch_mode  # #446：派单模式配置单源（tier/flash-all/flash-everything；patrol gate 横幅共用，零依赖）
import model_check
import quota_state  # #184：额度真实态账本（池名册/读写/探测/派单观察器）
import review_checkout
import seat_heartbeat
from review_report import is_review_report

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

API = "http://192.168.3.2:8418/api/v1"
REPO = "tianshuai/s3d-e3d-modelbridge"
REPO_URL = "http://tianshuai@192.168.3.2:8418/tianshuai/s3d-e3d-modelbridge.git"
MAIN_REPO = Path(r"C:\Github\s3d-e3d-modelbridge")  # git 锚点（与 patrol/precheck 同源；只读引用/取数）
ZCODE_CJS = r"C:\Users\admin\AppData\Local\Programs\ZCode\resources\glm\zcode.cjs"
V2_CONFIG = r"C:\Users\admin\.zcode\v2\config.json"
# 执行后端（通用包口径，site.json agent_cli 改写）：zcode=GLM 池+node zcode.cjs 无头会话
# （默认，env/app-server 双通道）；claude=Claude Code/Cowork 无头 `claude -p`（CLI 登录态
# 鉴权，不经 GLM 池——Cowork 机器无 ~/.zcode/v2/config.json）；manual=只备现场不拉进程
# （开工卡落工作树，由协调人/Cowork 自行开会话执行，后续流程全走 Gitea 侧）。
AGENT_CLI = "codex"
WORKERS_ROOT = Path(r"C:\Github\mb-workers")
WINDOWS_WORKTREE_PATH_BUDGET = 240
WORKTREE_NESTING_BUDGET = 120
RUNS = WORKERS_ROOT / "_dispatch" / "runs.json"
PROVIDER_STATE = WORKERS_ROOT / "_dispatch" / "provider-state.json"  # #131 轮换游标持久化
TIER = {  # 难度 -> (模型, 最大轮数, 思考档)；协调人策略 2026-08-28：Flash 干活/5.3 仅终审
    "T0": ("GLM-5.3-Flash", 60, "low"),
    "T1": ("GLM-5.3-Flash", 100, "high"),
    "T2": ("GLM-5.3-Flash", 160, "high"),  # T2 也走 Flash（干活）
    "T3": ("GLM-5.3", 120, "max"),         # 仅 T3（终审/架构/深逆向）走 5.3
}
# ---- #446 派单模式（tier=A 现状零变化 / flash-all=B 实验）----
FLASH_ALL_MODEL = codex_runtime.load_config()["single_model"]
# Flash 全灭自动降级模型（空=关；adapt 按 site.json flash_fallback_model 改写）。
# 仅 T0-T2 工人卡生效（T3 终审/预审席永不降级）；触发口径=Flash 泳道全池走尽
# （opencodego 额度尽/不可用）时自动换此模型重解析——落 GLM 池的 glm-5.3-flash，
# 开发不停摆；恢复后游标自然回队。
FLASH_FALLBACK_MODEL = ""  # B 模式全部工人卡（含 T3）统一模型（Flash 泳道）
FLASH_ALL_TURNS = 160              # B 模式统一预算（工单卡「160 轮」口径）
REWORK_ESCALATE_FROM = 3           # 协议 R8（dispatch-protocol.md:54）：返工 ≤2 轮，第 3 轮升级
MODE_METRICS = WORKERS_ROOT / "_dispatch" / "mode-metrics.jsonl"  # #446 度量账本（每单一行）
THOUGHT_LEVELS = ("low", "medium", "high", "xhigh", "max")
MODEL_THOUGHT = {"GLM-5.3": "max", "GLM-5.3-Flash": "max", "GLM-5.2": "无", "GLM-5-Turbo": "enabled"}

# 供应商双泳道（#301 增补 D 2026-09-01 终版调度规则；#325 2026-09-02 协调人分账裁决
# 「5.3 三家轮流吧」+REWORK-1 同口径扩 Flash 泳道，双泳道皆三池轮流；三主力全包月——
# 增补 D 更正「API 亦按月团队席位」，付费殿后旧口径作废）：
#   5.3 泳道（GLM-5.3，T3 审查/强推理单）＝ quota_state.LANE_53 三池轮流
#     Coding Plan→Team1→API 轮转，独立游标 lane53_next 记下次起试位（provider-state.json，
#     与 flash_next 同存储位同持久化；原「固定首选序」撤销——分账实证 GLM-5.3 单 100% 落
#     个人 Coding Plan，根因=恒从首选起扫恒命中第一家）；
#   Flash 泳道（GLM-5.3-Flash，轻量工人单）＝ quota_state.LANE_FLASH 三池轮流
#     Team1→API→Coding Plan 轮转，独立游标 flash_next 记下次起试位（原「Team1↔API 交替
#     +双双不可用才落 Coding Plan 兜底」撤销——三池入轮换后兜底语义被吸收，
#     LANE_FLASH_LASTRESORT 常量删除）。
# 防死循环红线不变：单遍每池至多一命中、全坏 ⛔ SystemExit(2) 清晰报错退出（增补 B）；
# #271 池级熔断/缺位跳过（无凭据/禁用 enabled=false）护栏复用；未来增删主力只改
# quota_state.GLM_POOLS 名册一处。opencodego/DeepSeek 已退场归档（增补 B）。
# #131/#135/#184：游标持久化 _dispatch/provider-state.json（flash_next+#325 lane53_next
# 两独立键，旧 next_idx 键兼容保留不读）；池名单唯一事实源=quota_state（账本/HUD/巡检共用）。
PROVIDER_POOL = quota_state.GLM_POOLS


# #289⑧：峰时停派窗（红队#6）——窗口常量与 #284 patrol.py PEAK_HOURS 对齐
# （（13,30）-（18,0）时,分→分钟粒度）；spawn 侧拒绝是最后一道闸（gate 侧 SPAWN-READY
# 已被 #284 抑制，但手动派单/recover 重派不经 gate）。now 参数可注入供自检。
PEAK_WINDOW = (13 * 60 + 30, 18 * 60)  # 工作日 13:30-18:00（北京时，3x 额度）


def _in_peak_window(now=None) -> bool:
    """历史计费峰时窗计算（工作日 13:30-18:00 北京时，分钟粒度）。"""
    from datetime import datetime, timedelta, timezone
    cst = timezone(timedelta(hours=8))
    dt = datetime.now(cst) if now is None else now
    cur = dt.hour * 60 + dt.minute
    return dt.weekday() < 5 and PEAK_WINDOW[0] <= cur < PEAK_WINDOW[1]


def is_peak(now=None) -> bool:
    """Codex 与 Magpie 通道不使用旧 ZCode 峰时停派规则，全天可正常派单。"""
    if AGENT_CLI == "codex":
        return False
    return _in_peak_window(now)


def _chat_base(url: str) -> str:
    """env 通道 ZCODE_BASE_URL 归一：剥尾部 /models（列表端点≠chat base，#195 根因）。"""
    url = (url or "").rstrip("/")
    return url[: -len("/models")] if url.endswith("/models") else url

# 席位策略（协调人 2026-08-29 裁定）：
#   工单席 ≤3 → 只管 Gitea 工单（S-排队），巡检 gate 的 SPAWN-READY 检测基于此
#   即席任务 → 无上限，用户直接给的任务随时 spawn，不占工单席
#   巡检 digest 分开显示两类


def _load_lane_next(key: str) -> int:
    """泳道游标通用读取（#301 增补 D flash_next 先例；#325 lane53_next 同存储位同持久化）：
    provider-state.json 指定键=下次起试位；文件缺失/损坏视作 0。旧版单游标键 next_idx
    兼容保留不读——双泳道各自独立键，互不互扰。"""
    try:
        return int(json.loads(PROVIDER_STATE.read_text(encoding="utf-8")).get(key, 0))
    except (OSError, ValueError):
        return 0


def _save_lane_next(key: str, idx: int) -> None:
    """泳道游标通用原子写（tmp+replace，防并发撞见半写 JSON）；保留文件内其他键。"""
    try:
        data = json.loads(PROVIDER_STATE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data[key] = int(idx)
    tmp = PROVIDER_STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, PROVIDER_STATE)


def _load_flash_next() -> int:
    """Flash 泳道游标（#301 增补 D：provider-state.json flash_next 键=下次起试位）——
    通用游标 _load_lane_next 的 flash 键薄封装（#325 起 53 泳道 lane53_next 同径）。"""
    return _load_lane_next("flash_next")


def _save_flash_next(idx: int) -> None:
    """Flash 游标落盘（#325 起为 _save_lane_next 的 flash 键薄封装，语义不变）。"""
    _save_lane_next("flash_next", idx)


def _pool_opts(provider: str, v2cfg: dict) -> dict | None:
    """按池名取凭据 options——委托 quota_state.pool_opts 单源（#191：HUD 刷新余额
    要读凭据但禁 import spawn——spawn 顶层 reconfigure stdio 在 pythonw 下炸；
    原键/builtin: 前缀两形态，enabled=false 禁用池如实返回 None）。"""
    return quota_state.pool_opts(provider, v2cfg)


def _pool_usable(provider: str, v2cfg: dict) -> bool:
    return _pool_opts(provider, v2cfg) is not None


def load_v2_providers() -> dict:
    """读 v2 config 的 provider 段（池名→凭据 options）。"""
    return json.load(open(V2_CONFIG, encoding="utf-8"))["provider"]


def resolve_provider(v2cfg: dict, exclude: set[str] | None = None,
                    lane: str = "53") -> tuple[str, bool]:
    """供应商选择唯一入口（#131，env 与 app-server 通道共用；#301 增补 D 双泳道终版；
    #325 2026-09-02 协调人分账裁决「5.3 三家轮流吧」+REWORK-1 同口径扩 Flash 泳道——
    双泳道皆三池轮流）：
    lane="53"（GLM-5.3 等 T3 审查/强推理单）——quota_state.LANE_53 三池轮流：独立游标
    lane53_next（provider-state.json，与 flash_next 同存储位同持久化）记下次起试位，
    Coding Plan→Team1→API 轮转三家均衡出单（原「固定首选序恒从首选起扫」撤销——分账
    实证 GLM-5.3 单 100% 落个人 Coding Plan，根因=恒命中第一家）。
    lane="flash"（GLM-5.3-Flash 轻量工人单）——quota_state.LANE_FLASH 三池轮流：独立游标
    flash_next 记下次起试位，Team1→API→Coding Plan 轮转（原「Team1↔API 交替+双双不可用
    才落 LANE_FLASH_LASTRESORT 兜底」撤销——三池入轮换后兜底语义被吸收，常量删除，
    via_fallback 降级位恒 False 保留接口位）。
    两泳道通用：游标起扫+单遍 len(order) 次（每池至多一命中，绝不循环重试）；跳过语义
    depleted（#184 B 额度真实态 429/余额实锤）→ unstable（#246 fail-closed，恢复探测
    200 回队）→ v2 config enabled=false（#301 pool_disabled 只读判定，如实登记禁用行）
    → 无 apiKey/baseURL → 一律打跳过行顺延（跳过不推游标，坏池恢复自然回队）；
    exclude=调用方排除（#191 C-REWORK2）同语义。
    防死循环红线（增补 B）：全坏终态 ⛔ 清晰报错 SystemExit(2) 拒派，不回环不吊死；
    游标不动，任一池恢复后自然回队。
    返回 (池名, 是否降级路径)——降级位恒 False 保留接口位（#325 REWORK-1 起无降级路径，
    观测兼容旧 runs 字段）；凭据由调用方按池名现读 v2 config，严禁经本函数传递 key/URL。"""
    def _skip_reason(cand: str) -> str | None:
        """通用跳过判定：None=可派；否则打印跳过行并返回原因短码。"""
        if cand in (exclude or set()):
            print(f"[provider] 跳过 {cand}：调用方排除（本单模型不可走该池）")
            return "excluded"
        st = quota_state.state_of(cand)
        if st == "depleted":
            e = quota_state.entry(quota_state.load_state(), cand)
            last429 = e.get("last_429") or ""   # .get 容错：残缺账本条目也走清晰报错不裸栈（#301 实测）
            why = (f"429@{last429[11:16]}" if last429
                   else "余额耗尽(实锤)")   # #191 D：余额 API 数据驱动 depleted 无 429 时刻
            print(f"[provider] 跳过 {cand}：额度耗尽（quota-state depleted，{why}）")
            return "depleted"
        if st == quota_state.UNSTABLE_STATE:
            e = quota_state.entry(quota_state.load_state(), cand)
            pv = (e.get("last_probe") or {}).get("verdict") or "端点异常"
            print(f"[provider] 跳过 {cand}：端点异常（quota-state unstable，probe={pv}"
                  f"@{(e.get('last_fail') or '?')[11:16]}）——半窗探测恢复后自动回队")
            return "unstable"
        if _pool_usable(cand, v2cfg):
            return None
        why = ("v2 config 已禁用（enabled=false，启用=协调人客户端域）"   # #301：如实登记禁用
               if quota_state.pool_disabled(cand, v2cfg) else "v2 config 无 apiKey/baseURL")
        print(f"[provider] 跳过 {cand}：{why}")
        return "no-creds"

    order = quota_state.LANE_FLASH if lane == "flash" else quota_state.LANE_53
    cursor_key = "flash_next" if lane == "flash" else "lane53_next"   # #325：两泳道独立游标
    start = _load_lane_next(cursor_key) % len(order)
    for off in range(len(order)):   # 单遍轮换：每池至多一命中，绝不循环重试（增补 B 红线）
        cand = order[(start + off) % len(order)]
        if _skip_reason(cand) is None:
            _save_lane_next(cursor_key, (start + off + 1) % len(order))   # 指向下一家：轮流前进
            return cand, False
    print(f"[provider] ⛔ lane={lane} 全部 GLM 池单遍走尽且无一可用"
          "（depleted/unstable/禁用/无凭据）——拒绝派单不回环不吊死（#301 增补 B："
          "DeepSeek 备胎已退场，无兜底）；请协调人补充额度/检查 provider；游标未动，"
          "任一池恢复后自然回队")
    raise SystemExit(2)


def _lane_for(model: str | None) -> str:
    """#301 增补 D：请求模型→泳道。flash 档模型（轻量工人单）→flash 泳道
    （Team1→API→Coding Plan 三池轮流）；其余（T3 审查与强推理档）→53 泳道三池
    轮流（#325 起双泳道游标轮换，三家均衡出单）。
    通用包口径：按 TIER 表推导（T0/T1/T2 档=flash 泳道）+模型名含 flash 的兼容
    旧判——任选模型名（如 claude 后端的 sonnet/opus）站点同样成立。"""
    flash_models = {TIER[t][0].lower() for t in ("T0", "T1", "T2")} | {FLASH_ALL_MODEL.lower()}
    m = (model or "").lower()
    return "flash" if (m in flash_models or "flash" in m) else "53"


def worker_route(tier: str, mode: str, escalate: bool = False) -> tuple[str, int, str]:
    """返回执行角色的 ``(model, max_turns, effort)``。

    Codex 路由由 codex_runtime 单源决定；``escalate=True`` 只表示调用方已经诊断出
    模型能力瓶颈。其余分支保留历史后端兼容。"""
    if AGENT_CLI == "codex":
        return codex_runtime.worker_route(tier, mode, escalate)
    model, turns, thought = TIER[tier]
    if mode == "single-model" or (
        mode in ("flash-all", "flash-everything") and not escalate
    ):
        model, turns = FLASH_ALL_MODEL, FLASH_ALL_TURNS
    return model, turns, thought


def review_route(mode: str, tier: str = "T1") -> tuple[str, int, str]:
    """独立审查路由：A 按风险使用 Sol/Astra，B 默认 Sol high、T3 Astra，C 使用
    Luna 且 T2+ high，D 按风险使用 Sol/Astra；审查始终使用 fresh 会话。"""
    if AGENT_CLI == "codex":
        return codex_runtime.review_route(mode, tier)
    if mode in ("flash-everything", "single-model"):
        return FLASH_ALL_MODEL, FLASH_ALL_TURNS, "high"
    return TIER["T3"]


def add_role_prompt(prompt: str, role: str, mode: str) -> str:
    """Put the configured Codex role instruction before the existing work card."""
    if AGENT_CLI != "codex":
        return prompt
    instruction = codex_runtime.role_prompt(role, mode)
    return f"## 角色职责\n{instruction}\n\n{prompt}"


def flash_all_escalate(eff_mode: str, rework: bool, receipts: int | None) -> bool:
    """历史 ZCode B/C 的第三轮返工安全网；Codex 永远返回 False。

    Codex 升档只能来自显式 ``--escalate``，因为返工次数和评论查询故障都不能证明
    模型能力不足。保留此函数只为同一源码树中的非 Codex 后端兼容。"""
    if AGENT_CLI == "codex":
        # 返工次数不是能力诊断：可能来自需求变化、环境故障或审查口径变化。Codex
        # 只响应操作员明确给出的 --escalate，不用次数推断并浪费更强模型。
        return False
    if eff_mode not in ("flash-all", "flash-everything") or not rework:
        return False
    if receipts is None:
        return True
    return receipts + 1 >= REWORK_ESCALATE_FROM


def gitea(method: str, path: str, payload: dict | None = None) -> object:
    out = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=http\nhost=192.168.3.2:8418\nusername=tianshuai\n",
        capture_output=True, text=True, encoding="utf-8", timeout=5).stdout
    pw = next(ln.split("=", 1)[1] for ln in out.splitlines() if ln.startswith("password="))
    auth = __import__("base64").b64encode(f"tianshuai:{pw}".encode()).decode()
    req = urllib.request.Request(f"{API}{path}", method=method)
    req.add_header("Authorization", f"Basic {auth}")
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req.add_header("Content-Type", "application/json; charset=utf-8")
    with urllib.request.urlopen(req, data, timeout=15) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body) if body else {}


def load_runs() -> dict:
    return json.loads(RUNS.read_text(encoding="utf-8")) if RUNS.exists() else {}


def save_runs(runs: dict) -> None:
    """原子写（tmp+replace）：防并发读方撞见半截 JSON。"""
    tmp = RUNS.with_suffix(".tmp")
    tmp.write_text(json.dumps(runs, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, RUNS)


def worktree_path_within_budget(workdir: Path) -> bool:
    """Leave room for repository paths below a worker checkout on Windows."""
    return len(str(workdir)) + WORKTREE_NESTING_BUDGET <= WINDOWS_WORKTREE_PATH_BUDGET


def prepare_worktree(branch: str, workers_root: Path) -> Path:
    workdir = workers_root / branch
    if os.name == "nt" and not worktree_path_within_budget(workdir):
        raise RuntimeError(
            f"worktree path exceeds Windows {WINDOWS_WORKTREE_PATH_BUDGET}-character budget: {workdir}; "
            "use a shorter workers_root"
        )
    if not (workdir / ".git").exists():
        subprocess.run(["git", "clone", REPO_URL, str(workdir)], check=True,
                       capture_output=True, text=True, encoding="utf-8")
    subprocess.run(["git", "fetch", "-q", "origin"], cwd=workdir, check=True,
                   capture_output=True, text=True, encoding="utf-8")
    # 基线选择（S1 修复：工人未推提交绝不丢）——优先级：本地分支 > 远端同名 > origin/main。
    # 本地分支存在时直接 switch（不 -C 不重置）；这正是 recover 救 push 失败单的关键。
    local = subprocess.run(["git", "rev-parse", "--verify", "-q", branch],
                           cwd=workdir, capture_output=True, text=True, encoding="utf-8")
    if local.returncode == 0:
        subprocess.run(["git", "switch", branch], cwd=workdir, check=True,
                       capture_output=True, text=True, encoding="utf-8")
    else:
        heads = subprocess.run(["git", "ls-remote", "--heads", "origin", branch],
                               cwd=workdir, check=True, capture_output=True,
                               text=True, encoding="utf-8")  # check=True：网络失败宁中止派单
        base = f"origin/{branch}" if heads.stdout.strip() else "origin/main"
        subprocess.run(["git", "switch", "-C", branch, base], cwd=workdir, check=True,
                       capture_output=True, text=True, encoding="utf-8")
    subprocess.run(["git", "config", "user.name", "AI GLM"], cwd=workdir, check=True)
    subprocess.run(["git", "config", "user.email", "ai-glm@local.invalid"], cwd=workdir, check=True)
    return workdir


def build_prompt(issue: dict, num: int, branch: str, turns: int, rework: str | None) -> str:
    del turns  # Codex 执行不设虚拟轮数吓阻；按实际边界与门禁推进。
    framing = (
        f"你是 ModelBridge 的执行席（工单 #{num}）。"
        f"工作树已就绪：仓库已准备到当前目录并切好分支 `{branch}`——"
        "**跳过工单卡里的 clone 步骤**，直接执行目标任务。\n\n"
        f"===== 工单卡（issue #{num} 正文原文）=====\n{issue['body']}\n===== 工单卡结束 =====\n\n"
        "执行与交付铁律（优先级高于卡片原文，冲突时以本节为准）：\n"
        f"1. **交付回执（硬性格式）**：完成后把三件套（自检清单 / 验证命令与真实输出 / 改动文件+commit hash）贴为 issue #{num} 的评论。"
        f"**评论首行必须是 `## 工单 #{num} 交付回执`（返工重交付用 `## 工单 #{num} REWORK 回执`）**——"
        "巡检与收口按此标题识别交付，切勿自拟变体标题。"
        f"方法：`git credential fill` 取凭据后调用 `POST {API}/repos/{REPO}/issues/{num}/comments`（Basic 认证），"
        "凭据严禁写入任何文件、日志或终端输出。\n"
        "2. **范围与环境边界**：只处理本工单约定范围；禁止修改全局 git 配置、禁止触碰 C:/Github/s3d-e3d-modelbridge 主工作树、"
        "禁止递归调用调度技能；push 分支即交付，PR 由调度席统一处理。\n"
        "3. **先查证后动手，禁止盲试**：遇到底层机制、接口契约、字段语义或专用格式不明确时，严格按顺序查证："
        "①本仓 `AGENTS.md` / `README` / `docs` / `knowledge/`（按条目检索并引 `file:line` 锚点，不整库盲读）→ "
        "②项目已接入的 `kb-access` 知识库通道（若不可用则如实登记并回退本地检索）→ "
        "③官方文档 / 源码或授权反编译证据 → ④仍无覆盖时在回执声明「已检索 N 处无覆盖」后再做受控实验。"
        "**连续 2 次出现同类型报错必须立即停止盲试**，转读完整错误日志分析根因或上报阻塞。"
        "产出经实证、可复用且无秘密的新领域事实时，按本仓 `knowledge/` 或知识库规程回写并注明出处。\n"
        "4. **交付自检门**：回执必须附本仓工具链自检的**真实输出**（工单卡 / `AGENTS.md` / `README` 声明的 linter、门禁脚本、针对性测试或索引校验；"
        "未配置的项标明「脚本不在树」）；未实际执行的检查严禁报通过。\n"
        "5. **续跑交接（`### SESSION-HANDOFF`）**：回执评论尾部追加 ≤15 行交接节（worktree 路径 / commit 指针 / 下一步 ≤3 条 / 本单踩坑）；T0 微任务可豁免。\n"
        "6. **定性反证纪律**：宣布 `S-阻塞` / `S-废单` 或「环境无解」前，必须列出已排除假设清单（附文件/命令/日志证据指针）与至少一次反证记录；"
        "未完成反证前仅标「疑似+待验证」，严禁凭单次表象定生死。\n"
    )
    if rework:
        framing = (
            "调度席对你上一轮交付的审查结论为 REWORK。逐条处理以下反馈，修正后重新完整交付"
            "（汇报协议同下）。**重交付前分支须确认合流无冲突（若提示 REBASE-DUE："
            "`git fetch origin && git rebase origin/main` 解掉冲突再推）**：\n\n"
            f"===== 审查反馈 =====\n{rework}\n===== 反馈结束 =====\n\n" + framing
        )
    return framing


def _pick_provider(provider_override: str | None, v2cfg: dict,
                   thought: str | None,
                   model: str | None = None) -> tuple[str, bool, str | None]:
    """供应商选择单源（#195 A1 自 cmd_spawn 抽取：派单与 T3 预审席共用）——
    --provider 校验直达（跳过泳道，#135 语义不变）/ 无指定则按请求模型分泳道
    （#301 增补 D：_lane_for——GLM-5.3-Flash→flash 三池轮流 #325 REWORK-1，
    其余→53 三池轮流）。
    返回 (provider, via_fallback, thought)；凭据不经此处传递，调用方按池名现读。"""
    if provider_override:
        if not _pool_usable(provider_override, v2cfg):
            print(f"[provider] --provider {provider_override} 不可用："
                  f"v2 config 无此键/已禁用或缺 apiKey/baseURL，拒绝派单")
            raise SystemExit(2)
        provider = provider_override
        via_fallback = False
    else:
        # 能力感知排除：池条目声明了 models 清单且不含本模型 → 排除（防 DeepSeek
        # 轮到 GLM 池空放一单；无 models 清单的池视为全能，向后兼容）
        exclude = {pool for pool in quota_state.GLM_POOLS
                   if _pool_lacks_model(pool, model, v2cfg)}
        provider, via_fallback = resolve_provider(v2cfg, exclude=exclude or None,
                                                  lane=_lane_for(model))
    return provider, via_fallback, thought

def _pool_lacks_model(pool: str, model: str | None, v2cfg: dict) -> bool:
    """池能力判定：v2 config 该池条目带 models 字典且不含请求模型（大小写不敏感）
    → True（不供此模型）。无 models 字典=视为全能（open.bigmodel.cn 类端点）。"""
    if not model:
        return False
    for key in (pool, f"builtin:{pool}", quota_state.canon(pool),
                f"builtin:{quota_state.canon(pool)}"):
        ent = v2cfg.get(key) or {}
        models = ent.get("models")
        if isinstance(models, dict) and models:
            return model.lower() not in {m.lower() for m in models}
    return False


RECEIPT_HEADING_RE = re.compile(r"^#{1,6}\s.*回执")  # 同源 patrol.py RECEIPT_HEADING_RE（#226，改一处须同步另一处）
REWORK_RECEIPT_RE = re.compile(r"^#{1,6}\s.*REWORK 回执")  # #446：返工轮计数锚（R8 安全网+度量账本）


def latest_receipt(comments: list[dict]) -> dict | None:
    """#195 A1：取最近一条交付回执评论（末尾倒查 10 条；预检/预审头部评论跳过）。
    无回执返回 None——T3 预审以回执为审查对象，拒绝空审。
    #226：命中条件从「前 200 字符含交付/回执关键词」升级为「回执形态」——仅首行
    为含「回执」的标题行才命中（同源 patrol.is_receipt 保守哲学：宁可漏判有
    REFUSE 兜底，不可误判）。#215 实证：调度席「### T3 预审顺延登记」正文首段
    含「交付回执+预检已收」散文被关键词误中（id=13265 比真回执 13254 新，新→旧
    倒查首选即中），T3 预审卡回执指针随之扑空——散文非标题行，形态判据天然排除；
    特意不设关键词回退路径：顺延登记类散文可含「交付回执」全要素，任何关键词
    路径都会重蹈误中。"""
    for c in reversed(comments[-10:]):
        head = (c.get("body") or "").strip()[:200]
        if not head:
            continue
        first = head.splitlines()[0]
        if first.startswith("### 巡检预检") or is_review_report(head):
            continue
        if RECEIPT_HEADING_RE.match(first):
            return c
    return None


def _rework_receipts(num: int) -> int | None:
    """已交付返工轮数（#446：R8 安全网判定源+度量账本 rework_rounds 同源）——issue
    评论首行 REWORK 回执标题计数（结构化锚点，形态判据同 latest_receipt 保守哲学）。
    查询失败 → None（flash_all_escalate 按需升级处理：安全网宁强不弱）。
    limit=50 与 _comment_meta 同口径（返工轮极少触顶，超出部分不参与计数）。"""
    try:
        cs = gitea("GET", f"/repos/{REPO}/issues/{num}/comments?limit=50") or []
    except Exception:  # noqa: BLE001 — 网络失败交 flash_all_escalate 宁强处理
        return None
    n = 0
    for c in cs:
        if not isinstance(c, dict):
            continue
        lines = (c.get("body") or "").strip().splitlines()
        if lines and REWORK_RECEIPT_RE.match(lines[0]):
            n += 1
    return n


def build_review_prompt(issue: dict, num: int, branch: str, workdir: Path, turns: int,
                        receipt: dict, diff_sha: str = "", diff_stat: str = "",
                        degraded: bool = False, diff_rng: str = "",
                        target: dict | None = None) -> str:
    """独立审查卡：fresh 只读会话 + 剥离验收回声室 + diff-sha256 指纹绑定 + 按风险聚焦。"""
    del turns
    user = (receipt.get("user") or {}).get("login", "?")
    rid = receipt.get("id", "?")
    at = receipt.get("created_at", "?")
    target = target or {}
    degraded_note = (
        "**【非独立审标注】当前由备用模型执行——按「非独立审」处理，调度席终裁须自行直读 diff 复核。**\n\n"
        if degraded else ""
    )
    return (
        degraded_note
        + f"你是 ModelBridge 的独立预审席（工单 #{num}）。"
        "你是全新独立会话，与编写席无任何共享上下文，只依据冻结代码与实际验证证据独立复核。\n\n"
        f"被审工单：#{num} {issue.get('title', '')}\n"
        f"审查源仓库：`{target.get('repo', REPO)}`；分支：`{branch}`\n"
        f"base_ref: {target.get('base_sha', '')}\nhead_ref: {target.get('head_sha', '')}\n"
        f"本次冻结 HEAD：`{target.get('head_sha', '')}`；本地工作树 `{workdir}` 已按该提交 detached checkout。\n"
        "先核对 `git rev-parse HEAD`；仅在该工作树按下列不可变区间复算 diff，不要切到移动的远端引用。\n"
        f"**补丁指纹（必原样抄录）**：diff-sha256: `{diff_sha}`\n"
        f"（=区间 `{diff_rng or ('origin/main...origin/' + branch)}` 全补丁 sha256；裁决时按同区间复算不符自动退回）\n"
        "补丁概要：\n```\n" + (diff_stat or "（空 diff）") + "\n```\n"
        f"交付回执指针：issue #{num} 评论 id={rid}（作者 {user}，{at}）；"
        f"可用 `python .agents/skills/mb-dispatch/scripts/api.py comments {num} 5` 读取近 5 条评论。\n\n"
        f"===== 工单卡（仅目标——验收/自检段已剥离，防照单打勾）=====\n"
        f"{strip_card_acceptance(issue.get('body') or '')}\n===== 工单卡结束 =====\n\n"
        "**首问（必答，置于报告首位）**：这份卡的前提哪里可能错？\n\n"
        "===== 审查核对要点（按改动复杂度与风险相称执行，不硬凑无关项）=====\n"
        "1. **范围与正确性**：改动是否贴合目标、无越界顺手改动，边界/异常/兼容性与安全边界是否成立。\n"
        "2. **真实门禁复核**：本席在只读工作树复跑本仓相关门禁/自检命令（未配置的项如实标「脚本不在树」），不盲信作者自称通过。\n"
        "3. **红线与分支卫生**：无凭据/私有日志/大体积临时件入库，`knowledge/` 只读快照未被篡改。\n"
        "4. **证据锚点规格**：每条有效发现必须附 `file:line` + 复算命令 + 真实输出；无问题就直报「无发现」，风格偏好不作阻塞项。\n"
        "5. **领域知识与逆向核对（按需触发）**：仅当工单涉及底层机制、领域接口/二进制结构或逆向交付时，"
        "核查逆向闭环与本仓 `knowledge/` 或 `kb-access` 知识锚点（无覆盖写明「已检索 N 处无覆盖」）；"
        "常规局部小改或通用功能单简要声明「不涉领域黑盒」即可，无需套用重型逆向八股。\n\n"
        f"汇报（硬性格式）：完成后把报告贴为 issue #{num} 的评论"
        f"（`git credential fill` 取凭据 → `POST {API}/repos/{REPO}/issues/{num}/comments`，"
        "Basic 认证；密码严禁写入任何文件或终端输出）。**首行必须是**：\n"
        "```\n### T3 预审报告\n```\n"
        "结构：首问回答 → 知识/适用范围说明 → 逐条发现（带锚点，或写无发现）→ 门禁复跑摘要 → "
        f"独立一行 `diff-sha256: {diff_sha}` → 末行结论 **建议：ACCEPT** 或 **建议：REWORK**"
        "（分级：阻断/严重/建议 + 理由）。\n"
        "纪律：审查全程只读——禁止 merge / accept / 打标签 / 关单 / push / 修改被审代码。\n"
    )


CARD_STRIP_RE = re.compile(r"(?ms)^#{1,6}[^\n]*(?:自检|验收)[^\n]*$.*?(?=^#{1,6}|\Z)")


def strip_card_acceptance(body: str) -> str:
    """#195 E2（红队 A1 回声室防护）：剥工单卡「自检/验收」段——预审席只看目标，
    不得把卡上验收口径当放行依据（#121 误诊会照单放行的教训）。"""
    return CARD_STRIP_RE.sub("", body or "").strip()


def _pid_alive(pid, started_at: str | None = None) -> bool | None:
    """Duplicate dispatch guard: unknown activity is not proof of a dead seat."""
    if isinstance(pid, bool) or not str(pid).isdigit() or int(pid) <= 0:
        return None
    try:
        from patrol import pid_alive  # noqa: PLC0415 — same-directory delayed import
        state = pid_alive(pid, started_at)
        return state if isinstance(state, bool) else None
    except Exception:  # noqa: BLE001 — retain unknown instead of spawning over it
        return None


# 分支行解析单源（#194）：派单（cmd_spawn）与核对（cmd_check_branch）共用同一正则，
# 杜绝两处口径漂移。占位符事故链：卡上残留 `t<issue号>`（#153/#187 手工复制模板
# 替换遗漏）→ 正则取不到数字 → 静默回退 t<N>-work，预检 404 才暴露。
BRANCH_RE = re.compile(r"分支 `?(t\d+-[a-z0-9-]+)`?")
# 分支行残留形态（#194 收口）：只认「分支 `t<issue号>`」这一事故形态——#194 卡的叙述
# 文字曾引用 `t<issue号>` 字面量（描述事故本身），全文裸查会误伤叙述行。
BRANCH_LINE_RESIDUE_RE = re.compile(r"分支 `?t<issue号>")
# 工单卡「元信息」节行首 T<N> 难度解析（#195 A1）——与 patrol.TIER_META_RE 同口径
# （近月工单普遍未挂 T 标签，标签-only 会让两段式范围判定失真；行首锚定防叙述误命中）
TIER_META_RE = re.compile(r"(?m)^T([0-3])\s*[；;，,：:]")


def branch_from_body(body: str | None, num: int) -> str:
    """工单卡分支行解析：命中「分支 `t<数字>-…`」取之；否则回退 t{num}-work（含
    占位符残留与无分支行两种形态——回退只是兜底，健康路径靠 new_meta_review.py
    写出可解析的分支行，check-branch 兜底核对）。"""
    m = BRANCH_RE.search(body or "")
    return m.group(1) if m else f"t{num}-work"


# 分支行残留第二形态（#208 实测）：`分支 \`t208-meta-review-YYYYMMDD\``——手工开单
# 把日期占位符留在已编号分支里，BRANCH_RE 字符类不含大写 → 静默截断成
# t208-meta-review-（尾横杠、无日期），而 check-branch 两端正则同源反而判「一致
# PASS」。健康分支名恒为小写 [a-z0-9] 以 - 分段（含 gc 清理正则 t\d+- 同约定）；
# token 内出现任何健康字符集外字符（大写/尖括号/点/下划线）或尾横杠即残留。
BRANCH_TOKEN_RE = re.compile(r"分支 `?(t\d+-[^`\s]+)`?")
BRANCH_HEALTHY_RE = re.compile(r"t\d+(?:-[a-z0-9]+)+")


def branch_residue_line(body: str | None) -> str | None:
    """分支行残留第二形态检测（#208）：返回首个「分支 token 不合健康分支名」的行；
    无残留返回 None。「分支 + t<issue号> 字面量」第一形态由 BRANCH_LINE_RESIDUE_RE
    负责（无 t<数字> 前缀，token 正则不覆盖，两检测互补不重复）。"""
    for ln in (body or "").splitlines():
        m = BRANCH_TOKEN_RE.search(ln)
        if m and BRANCH_HEALTHY_RE.fullmatch(m.group(1)) is None:
            return ln
    return None


def cmd_check_branch(num: int) -> None:
    """#194：核对工单卡分支行 vs runs.json branch 字段，防「卡上分支≠实际分支」
    第三次。退出码：0=一致；1=不一致或卡上占位符残留（事故形态）；2=无法核对
    （runs 无该单记录/拉取失败）。占位符残留检查先行——runs 一致也判红（卡本身
    已坏，回退分支只是恰好同名）。"""
    try:
        issue = gitea("GET", f"/repos/{REPO}/issues/{num}")
    except Exception as exc:  # noqa: BLE001 — 网络/权限失败按「无法核对」处理
        print(f"[FAIL] issue #{num} 拉取失败: {exc!r}")
        raise SystemExit(2)
    body = issue.get("body") or ""
    card_branch = branch_from_body(body, num)
    residue_line = next((ln for ln in body.splitlines() if BRANCH_LINE_RESIDUE_RE.search(ln)), None)
    if residue_line is None:  # #208：第二形态（日期占位符留在已编号分支里）同判红
        residue_line = branch_residue_line(body)
    if residue_line is not None:
        print(f"[FAIL] #{num} 工单卡分支行占位符未替换：{residue_line.strip()[:100]}"
              f"（#153/#187 同款事故形态；spawn 侧回退为 {card_branch}）——"
              "开元复盘单一律用 new_meta_review.py；手工卡请改正分支行后重派")
        raise SystemExit(1)
    entry = load_runs().get(str(num))
    if entry is None:
        print(f"[无法核对] #{num} runs.json 无记录（未派单或已 GC）；卡上分支={card_branch}")
        raise SystemExit(2)
    runs_branch = entry.get("branch")
    if card_branch == runs_branch:
        print(f"[PASS] #{num} 卡上分支 = runs.branch = {runs_branch}")
        return
    print(f"[FAIL] #{num} 卡上分支 {card_branch} ≠ runs.branch {runs_branch}——"
          "以实际工作树为准：改正工单卡分支行，或清理 runs 该条后重派")
    raise SystemExit(1)


def validate_spawn_target(issue: dict, num: int) -> None:
    """#197 B 派单前号段校验：目标必须是**存在且 open 的工单 issue（非 PR）**。

    #126 派错号事故（runs 残留 aborted-wrong-issue 条目）成文化防线：Gitea 的
    issues/{n} 端点对 PR 同样返回 200（带 pull_request 字段），只看 200 会把 PR
    正文当工单卡拉起；已关单同理不该再派。拒绝一律 exit 2（与 --provider 拒绝同码）。
    """
    if issue.get("pull_request") is not None:
        print(f"[REFUSE] #{num} 是 PR 不是工单（pull_request 字段在）——拒绝派单（#126 号段教训）")
        raise SystemExit(2)
    if issue.get("state") != "open":
        print(f"[REFUSE] #{num} state={issue.get('state')} 非 open——拒绝派单（#197 B 号段校验）")
        raise SystemExit(2)


def _detach_flags() -> int:
    """分离式旗标单源（#359）：CREATE_NEW_PROCESS_GROUP（历史配方，Ctrl+C 隔离）
    | CREATE_NO_WINDOW（不继承调用方控制台——父控制台被关闭/清场时 worker 不被
    连带；对齐 quota_state.observe_async 在产配方）。自检锚断言此函数返回值。"""
    return (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _popen_detached(cmd: list[str], cwd: Path, stdout=None,
                    env: dict | None = None):
    """后台拉起 worker 进程（新进程组）。stdout 必须重定向：不重定向时 worker 继承
    调用方管道句柄，`spawn.py N | tail` 会等 worker 结束才 EOF（#19 派单实测卡 3 分钟）。

    #359 旗标批（2026-09-02 事故修复）：
      · stderr 在 stdout 给定时合流进同一日志——env 通道 zcode --json 的 stdout 全程
        静默、终局才落一个 JSON（对照矩阵 A 格实测：5s 时 0 字节+进程活，15s 终局
        647B+rc=0），stderr 合流是会话生命周期内唯一的活信号通道，模型报错
        （#246 取证的 429/500×11）经它实时可见，严禁改回 DEVNULL；
        #474 元复盘补注（2026-09-05）：stderr 合流≠活性判据——挂死判定看产物与
        CPU 增量（20min 无产物+CPU 增量近零=挂死须重启，patrol v3.45 LIVENESS
        探针），日志体积两态（0 字节健康/挂死皆有）都不可单用；
      · 加 CREATE_NO_WINDOW（对齐 quota_state.observe_async 在产配方）——子进程
        不再继承调用方控制台：父控制台被关闭/清场时 worker 不被连带。#359 事故窗
        env 会话被同秒外部清杀（#353/#346 客户端日志同一秒戛然而止、无 OOM 无
        WER 崩溃事件），控制台清场是其可能形态之一；矩阵 A/B 对照实测加与不加
        对启动/完成零差异（experiments/t359-gov-spawn-matrix）；探针另实证分离式
        子进程可跨工具调用边界长期存活。
      · 明确不加 CREATE_BREAKAWAY_FROM_JOB：在不允许 breakaway 的 Job 里会让
        CreateProcess 直接失败（派单反而炸）；且矩阵已证旗标非病灶，不值得冒险。"""
    popen_kw: dict = {
        "cwd": str(cwd),
        "stdin": subprocess.DEVNULL,
        "stdout": stdout or subprocess.DEVNULL,
        "stderr": subprocess.STDOUT if stdout else subprocess.DEVNULL,
        "env": env,
        "close_fds": True,
    }
    if os.name == "nt":
        popen_kw["creationflags"] = _detach_flags()
    else:
        popen_kw["start_new_session"] = True
    return subprocess.Popen(cmd, **popen_kw)


# ---- #271 早期死亡自动重试（防风暴六护栏）——常量与账本文件 ----
EARLY_DEATH_SECS = 300        # 早期死亡窗：拉起 <5min 且零产物即死才够格自动重试
AUTO_RETRY_CAP = 1            # 护栏1：单票自动重试 ≤1 次
LIFETIME_SPAWN_CAP = 3        # 护栏1：与 patrol recover(≤2) 合计全生命周期拉起 ≤3 次
RETRY_BACKOFF_SECS = 60       # 护栏3：重试退避 ≥60s
BREAKER_WINDOW_SECS = 600     # 护栏4：死亡滚动窗 10min
BREAKER_THRESHOLD = 3         # 护栏4：窗内 ≥3 席死亡（含重试失败）→ 熔断
BREAKER_COOLDOWN_SECS = 1800  # 护栏4：熔断持续 30min（期间禁一切自动重试，仅报警）
RETRY_WATCH_POLL_SECS = 10    # 监视轮询间隔
# 护栏6：一行账（每次重试/拒绝一行；监视进程 stdout 亦追加落此文件，死因链一卷可考）
RETRY_LOG = WORKERS_ROOT / "_dispatch" / "spawn-retry.log"
DEATH_RING = WORKERS_ROOT / "_dispatch" / "spawn-death-ring.json"  # 护栏4：死亡滚动环
BREAKER_FILE = WORKERS_ROOT / "_dispatch" / "spawn-breaker.json"   # 护栏4：熔断标记
_NOW = time.time     # 可注入时钟（自检钉死时刻线，不真等 5min）
_SLEEP = time.sleep  # 可注入退避（自检零真实等待）


def _ts_now(ep: float | None = None) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ep if ep is not None else time.time()))


def _ledger(action: str, num: int, reason: str, pool: str, attempt: int, detail: str = "") -> None:
    """护栏6：每次重试/拒绝重试落一行账（工单/原因/池/第几次），追加写不断链。"""
    line = (f"{_ts_now()} | #{num} | {action} | reason={reason} | "
            f"pool={pool} | attempt={attempt}/{AUTO_RETRY_CAP}")
    if detail:
        line += f" | {detail}"
    try:
        with open(RETRY_LOG, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass  # 账本故障不阻断主流程（worker 生命周期不受影响）


def _breaker_active(now: float | None = None) -> bool:
    """护栏4：熔断标记是否在效（until_ep 未到即活；文件缺失/损坏=未熔断）。"""
    try:
        d = json.loads(BREAKER_FILE.read_text(encoding="utf-8"))
        return float(d.get("until_ep", 0)) > (now if now is not None else _NOW())
    except (OSError, ValueError, TypeError):
        return False


def _ring_events() -> list[dict]:
    try:
        d = json.loads(DEATH_RING.read_text(encoding="utf-8"))
        ev = d.get("events") if isinstance(d, dict) else None
        return ev if isinstance(ev, list) else []
    except (OSError, ValueError):
        return []


def _ring_count(now: float | None = None) -> int:
    """护栏4：10min 滚动窗内的席死亡数（滚动=逐次读时裁剪）。"""
    ep = now if now is not None else _NOW()
    return sum(1 for e in _ring_events() if float(e.get("ep", 0)) >= ep - BREAKER_WINDOW_SECS)


def _record_death(num: int, pool: str, now: float | None = None) -> int:
    """席死亡事件入环（含重试失败/rework 会话死亡——护栏4口径「≥3 席死亡」不分死法；
    #351 M-A 起正常交付退出经 _delivered_exit 豁免不入环——熔断防的是环境级连杀，
    不是快速交付），裁剪窗外旧事件后返回窗内计数。环文件只落 时刻/工单/池名，零凭据。"""
    ep = now if now is not None else _NOW()
    ev = [e for e in _ring_events() if float(e.get("ep", 0)) >= ep - BREAKER_WINDOW_SECS]
    ev.append({"ep": ep, "ts": _ts_now(ep), "issue": num, "pool": pool})
    try:
        DEATH_RING.write_text(json.dumps({"events": ev}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass  # 环写失败=熔断统计降级，不阻断决策主流程
    return len(ev)


def _trip_breaker(num: int, pool: str, now: float | None = None) -> None:
    """护栏4：开熔断——30min 内禁一切自动重试仅报警；标记落 _dispatch 可审计（零凭据）。"""
    ep = now if now is not None else _NOW()
    until = ep + BREAKER_COOLDOWN_SECS
    try:
        BREAKER_FILE.write_text(json.dumps(
            {"openedAt": _ts_now(ep), "until": _ts_now(until), "until_ep": until,
             "triggerIssue": num, "pool": pool, "windowEvents": BREAKER_THRESHOLD,
             "note": f"护栏4：{BREAKER_WINDOW_SECS // 60}min 窗内 ≥{BREAKER_THRESHOLD} 席死亡"
                     f"→ {BREAKER_COOLDOWN_SECS // 60}min 禁一切自动重试"},
            ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    _ledger("BREAKER-OPEN", num, "breaker-trip(护栏4)", pool, 0,
            f"窗内{BREAKER_THRESHOLD}席死亡 → 熔断至 {_ts_now(until)}（仅报警，禁自动重试）")
    print(f"[retry-watch] 🔔 熔断开启：{BREAKER_WINDOW_SECS // 60} 分钟窗内 ≥{BREAKER_THRESHOLD} 席死亡"
          f" → 至 {_ts_now(until)} 禁一切自动重试（仅报警）")


def _watch_pid_alive(pid, started_at: str | None) -> bool | None:
    """监视用存活三态（复用 patrol.pid_alive 含 PID 复用核验）：True 活 / False 死 /
    None 查询失败。None 与导入故障一律按活处理——误判死=双席风暴，宁漏 retry 不冒进。"""
    try:
        from patrol import pid_alive  # noqa: PLC0415 — 同目录延迟导入
        return pid_alive(pid, started_at)
    except Exception:  # noqa: BLE001 — 监控故障按存活处理
        return True


def _comment_meta(num: int) -> tuple[int, int] | None:
    """issue 评论基线（条数, 最大id）；查询失败返回 None（调用方按不可判定处理）。
    注：limit=50 首页口径，>50 评论的老单新增评论可能不可见——交付必 push/commit，
    提交检测兜底，评论仅是早期信号。"""
    try:
        cs = gitea("GET", f"/repos/{REPO}/issues/{num}/comments?limit=50") or []
        ids = [int(c.get("id", 0)) for c in cs if isinstance(c, dict)]
        return len(cs), (max(ids) if ids else 0)
    except Exception:  # noqa: BLE001 — 网络失败按不可判定（fail-safe 不冒进）
        return None


def _has_new_commits(workdir: str | Path, base_head: str) -> bool | str:
    """工作树 HEAD 是否已离开派单时基点（新提交/push 皆有产物）。git 失败或基点缺失
    → "unknown"（按有产物处理：内容问题归 patrol recover，不冒进重试）。"""
    if not base_head:
        return "unknown"
    try:
        out = subprocess.run(["git", "-C", str(workdir), "rev-parse", "HEAD"],
                             capture_output=True, text=True, encoding="utf-8",
                             timeout=30, check=True).stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return "unknown"
    return out != base_head


def _death_artifacts(num: int, workdir: str | Path, base_head: str,
                     baseline: tuple[int, int] | None) -> tuple[bool | str, str]:
    """零产物判定（#271 触发面核心）：返回 (状态, 证据描述)——
    True=有产物 / False=零产物（零评论零提交）/ "unknown"=不可判定（按有产物处理）。
    卡面口径：零产物（零评论零提交零 push）即死才算基础设施嫌疑。"""
    commits = _has_new_commits(workdir, base_head)
    if commits is True:
        return True, "工作树 HEAD 已离开基点（有提交/push）"
    meta = _comment_meta(num)
    if baseline is None or meta is None:
        return "unknown", "评论基线不可判定（查询失败，fail-safe）"
    if meta[0] > baseline[0] or meta[1] > baseline[1]:
        return True, f"issue 有新评论（基线{baseline}→现{meta}）"
    if commits == "unknown":
        return "unknown", "git HEAD 不可判定（fail-safe）"
    return False, "零评论零提交（零产物）"


def _delivered_exit(num: int, baseline: tuple[int, int] | None, entry: dict,
                    *, fetch=None) -> bool:
    """#351 M-A：正常交付退出判定——交付退出≠死亡，不入死亡环不占熔断计数。

    #320 实证（2026-09-02 12:50:51）：会话 12:50:24 贴 REWORK 回执后正常退出，仍在
    5min 监视窗内 → 被记死亡环（spawn-death-ring.json 事件在案），本窗元复盘触发语
    「#320R2 早死」即此误记的下游误读；且护栏4 口径「≥3 席死亡熔断」原意是环境级
    连杀，窗内 3 席快速交付即可假触发 30min 熔断，挡住真早死的合法自动重试。
    判定：app-server 通道 turnStatus=done 直接成立；env 通道零 turnStatus，以
    「基线之后新增了本单回执评论」为准（latest_receipt 形态守卫同源——标题行形态
    才命中，散文不误中；回执新于监视基线=本席产物而非前轮遗留）。取数失败/基线
    缺失 → False 按死亡入环（保守：宁熔断不漏报）。fetch 可注入供自检。"""
    if entry.get("turnStatus") == "done":
        return True
    if baseline is None:
        return False
    try:
        if fetch is None:
            def fetch(n, _b=baseline):  # 基线后新增评论（id 过滤）
                return [c for c in (gitea("GET",
                        f"/repos/{REPO}/issues/{n}/comments?limit=50") or [])
                        if int(c.get("id") or 0) > int(_b[1])]
        return latest_receipt(fetch(num)) is not None
    except Exception:  # noqa: BLE001 — 判定失败按死亡处理（保守）
        return False


def _delivered_before_spawn(num: int, *, fetch=None) -> bool:
    """#509 M-3：拉起前本单已交付判定（绝对口径）——_delivered_exit 的基线是「本次
    拉起时」的评论账，若本次拉起本身发生在回执之后（误派），基线已含回执，增量
    判定天然失明：误派早死 → 被当真死亡入环（污染熔断计数）+ auto-retry 放行再
    烧一席（#491 实证：回执 17:39:43 在册，17:47 前后误派早死零产物，17:52:09
    auto-retry 放行，17:54:44 二次重试才被 retry-cap 拦住）。本判定取绝对口径：
    issue 末 10 条评论末条命中回执形态（latest_receipt 同源守卫，标题行形态才
    命中，散文不误中）即已交付。取数失败 → False 按未交付处理（保守：既有死亡/
    重试路径照旧，不新增漏重试）。fetch 可注入供自检。"""
    try:
        if fetch is None:
            def fetch(n, _n=num):
                return gitea("GET",
                             f"/repos/{REPO}/issues/{_n}/comments?limit=50") or []
        return latest_receipt(fetch(num)) is not None
    except Exception:  # noqa: BLE001 — 判定失败按未交付处理（保守）
        return False


def _retry_decision(num: int, entry: dict, rework: bool, has_art: bool | str,
                    pool: str) -> tuple[str, str, int]:
    """六护栏决策单源（#271）：返回 (action, reason, attempt)——
    action="retry" 或 "refuse"；attempt=本次若重试是第几次（账面口径 attempt/上限）。
    判定序=⑤审查席 → 已交付 → rework 续跑 → ④熔断中 → 产物 → ①双上限 → ②死因池
    → ④熔断触发 → 放行（③退避在调用方）。"""
    attempt = int(entry.get("autoRetries", 0)) + 1
    if entry.get("kind") == "t3-review":
        return "refuse", "review-seat(护栏5审查席永不自动重试)", attempt
    if entry.get("turnStatus") == "done":
        return "refuse", "delivered(turnStatus=done 正常交付非死亡)", attempt
    if rework:
        return "refuse", "rework-session(续跑会话归patrol recover,防丢审查反馈链)", attempt
    if _breaker_active():
        return "refuse", "breaker-active(护栏4熔断中禁一切自动重试,仅报警)", attempt
    if has_art is True:
        return "refuse", "has-artifacts(非零产物=非基础设施嫌疑)", attempt
    if has_art == "unknown":
        return "refuse", "artifact-unknown(不可判定fail-safe不冒进)", attempt
    if int(entry.get("autoRetries", 0)) >= AUTO_RETRY_CAP:
        return "refuse", f"retry-cap(护栏1单票自动重试≤{AUTO_RETRY_CAP}次)", attempt
    auto_r, recov = int(entry.get("autoRetries", 0)), int(entry.get("recoveries", 0))
    if 1 + auto_r + recov + 1 > LIFETIME_SPAWN_CAP:
        return "refuse", f"lifetime-cap(护栏1全生命周期拉起≤{LIFETIME_SPAWN_CAP}次)", attempt
    st = quota_state.state_of(pool)
    if st in ("depleted", quota_state.UNSTABLE_STATE):
        return "refuse", f"pool-{st}(护栏2死因池在册不自动重试,留patrol recover换池)", attempt
    if _ring_count() >= BREAKER_THRESHOLD:
        _trip_breaker(num, pool)  # 本次死亡是压垮窗的第三席 → 开熔断，本单亦不重试
        return "refuse", "breaker-trip(护栏4窗内≥3席死亡,熔断30min)", attempt
    return "retry", "early-death-zero-artifact", attempt


def _launch_retry(num: int) -> bool:
    """执行自动重试（护栏1计数先行，失败回滚）：归档死会话日志（#208 W7 同款，
    重试会截断 session.log，死因可考）→ runs.autoRetries+1 → 原路径重派（游标已
    前进自然换下一池）。重派被拒（SystemExit）→ 回滚计数并落拒绝账。"""
    runs = load_runs()
    prev = dict(runs.get(str(num)) or {})
    log = Path(prev["log"]) if prev.get("log") else None
    if log is not None:
        try:
            _archive_old_review_log(log)
        except OSError as exc:
            print(f"[retry-watch] #{num} 死会话日志归档失败（继续重试）: {exc}")
    prev["autoRetries"] = int(prev.get("autoRetries", 0)) + 1
    prev["autoRetryAt"] = _ts_now()
    runs[str(num)] = prev
    save_runs(runs)
    try:
        cmd_spawn(num, False, None, None, None, None)
        return True
    except (SystemExit, Exception) as exc:  # noqa: BLE001 — 重派失败必须回滚计数
        rc = getattr(exc, "code", None)
        print(f"[retry-watch] #{num} 重试派单被拒/失败(rc={rc}): {exc!r}")
        runs = load_runs()
        cur = dict(runs.get(str(num)) or {})
        cur["autoRetries"] = max(0, int(cur.get("autoRetries", 1)) - 1)  # 回滚消耗
        cur.pop("autoRetryAt", None)
        runs[str(num)] = cur
        save_runs(runs)
        return False


def cmd_retry_watch(num: int, pid, started_at: str, provider: str, workdir: str,
                    base_head: str, rework: bool) -> None:
    """#271 监视进程主体（cmd_spawn 派单时 detached 拉起，勿手工调用）：
    轮询 <5min 窗 → pid 确认死且零产物 → 死亡入环 → 六护栏决策 →
    放行则退避 60s（再查熔断）→ 重派一次；其余一律落拒绝账退出。"""
    try:
        started_ep = time.mktime(time.strptime(started_at, "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        print(f"[retry-watch] #{num} started_at 不可解析（{started_at!r}）——监控放弃")
        return
    deadline = started_ep + EARLY_DEATH_SECS
    baseline = _comment_meta(num)
    while True:
        if _NOW() >= deadline:
            print(f"[retry-watch] #{num} 拉起满 {EARLY_DEATH_SECS}s 存活（pid={pid}）"
                  "——渡过脆弱窗，监控退出零动作")
            return
        alive = _watch_pid_alive(pid, started_at)
        if alive is not False:  # True 活 / None 查询失败——都不当死
            _SLEEP(RETRY_WATCH_POLL_SECS)
            continue
        break  # False：确认死亡（检测时刻仍在窗内 ⇒ 死于 <5min）
    entry = (load_runs() or {}).get(str(num)) or {}
    has_art, art_detail = _death_artifacts(num, workdir, base_head, baseline)
    if _delivered_before_spawn(num):  # #509 M-3：拉起前回执已在=误派（绝对口径守卫）
        print(f"[retry-watch] #{num} 本单在本次拉起前已交付（回执已在册）——"
              "误派死亡不入环不重试")
        _ledger("REFUSE", num, "already-delivered(拉起前回执已在——误派不重试不入环)",
                provider, int(entry.get("autoRetries", 0)) + 1, art_detail)
        return
    if not _delivered_exit(num, baseline, entry):  # #351 M-A：交付退出不入环
        _record_death(num, provider)
    action, reason, attempt = _retry_decision(num, entry, rework, has_art, provider)
    if action != "retry":
        print(f"[retry-watch] #{num} 早期死亡确认但拒绝自动重试：{reason}（{art_detail}）")
        _ledger("REFUSE", num, reason, provider, attempt, art_detail)
        return
    print(f"[retry-watch] #{num} 早期死亡（{art_detail}，池={provider}）→ 退避 "
          f"{RETRY_BACKOFF_SECS}s 后自动重试（第 {attempt}/{AUTO_RETRY_CAP} 次）")
    _SLEEP(RETRY_BACKOFF_SECS)  # 护栏3
    if _breaker_active():  # 退避期间他席死亡可能已触发熔断——落地前再查一道
        _ledger("REFUSE", num, "breaker-active(退避后复查命中熔断,仅报警)", provider,
                attempt, art_detail)
        return
    if _launch_retry(num):
        _ledger("RETRY", num, "early-death-zero-artifact(护栏1-6全过)", provider,
                attempt, art_detail)
    else:
        _ledger("REFUSE", num, "retry-launch-failed(重派被拒,计数已回滚)", provider,
                attempt, art_detail)


def _clear_spawn_liveness(rec: dict) -> dict:
    """#509 M-1：会话换代即清活挂基线——spawn 落账为合并保留式（recoveries 等账务
    字段必须跨代存活），但 liveness/livenessNagged 是「本代进程」的采样态：跨代
    存活后 liveness_scan 拿新进程首采样对旧代基线做差，Δcpu 必为负（新进程累计
    << 旧进程累计）且 Δt 跨代 ≥20min → 对健康新会话误报「活挂嫌疑——挂死须重启」
    （#486 @14:28 Δt=179min、#489 @18:05 Δt=297min 实证，两会话分别于 14:25:19/
    17:48:03 才重派，实际年龄 3min/17min）。换代三路径（正常派单/--rework/
    _launch_retry）最终都经 cmd_spawn 落账，单点清理全覆盖。"""
    rec.pop("liveness", None)
    rec.pop("livenessNagged", None)
    for key in ("runtimePid", "runtimeStartedAt", "agentPid", "agentStartedAt", "agentLaunching"):
        rec.pop(key, None)
    return rec


def _liveness_api():
    from types import SimpleNamespace
    return SimpleNamespace(_pid_alive=_pid_alive)


def cmd_spawn(num: int, dry: bool, rework_file: str | None, model_override: str | None,
              thought: str | None, provider_override: str | None,
              explicit_escalate: bool = False, *, auto_review: bool | None = None) -> None:
    with codex_runtime._runs_lock(RUNS.with_name(f".spawn-{num}.dispatch")):
        return _cmd_spawn_locked(num, dry, rework_file, model_override, thought,
                                 provider_override, explicit_escalate, auto_review=auto_review)


def _cmd_spawn_locked(num: int, dry: bool, rework_file: str | None, model_override: str | None,
              thought: str | None, provider_override: str | None,
              explicit_escalate: bool = False, *, recovery: bool = False,
              auto_review: bool | None = None) -> None:
    # #289⑧：峰时停派守卫（红队#6 兜底）——gate 侧 #284 已抑制 SPAWN-READY 广告，
    # 手动派单/recover 重派不经 gate，spawn 侧最后一道闸。在跑单不受影响（只拒新派）；
    # patrol recover 撞峰被拒=spawn 失败不计数不置 running（下轮非峰时自然重试）。
    if is_peak() and not recovery:
        print(f"[REFUSE] #{num} 峰时停派（工作日 13:30-18:00 3x 额度，#289⑧ 与 #284 同窗）"
              "——18:00 后重派；在跑单不受影响")
        raise SystemExit(4)
    # #187 B1：double-spawn 拒绝守卫——runs 该单 status=running 且 pid 确认活 → 拒绝。
    # #183 窗口实测：spawn 标签失败滞留 S-排队被 SPAWN-READY 误广告，一旦照单重派
    # 就是同工作树双 worker+runs 覆盖（旧 pid 成孤儿）。patrol 侧排队过滤（A 项）之外
    # 的最后防线。确要重派：先清理/更正 runs 该条再 spawn。
    prev = (load_runs() or {}).get(str(num)) or {}
    if (prev.get("status") in seat_heartbeat.STATUSES
            and seat_heartbeat.alive(_liveness_api(), prev) is not False):
        print(f"[REFUSE] #{num} 已有在跑或状态未核实的会话 pid={prev.get('pid')}（起={prev.get('startedAt')}）"
              "——拒绝 double-spawn（#187 B1 守卫）；确要重派先清理 runs 该条")
        raise SystemExit(3)
    issue = gitea("GET", f"/repos/{REPO}/issues/{num}")
    validate_spawn_target(issue, num)  # #197 B：非 PR 且 open 才放行（号段校验）
    labels = [lb["name"] if isinstance(lb, dict) else lb for lb in issue["labels"]]
    tier = next((t for t in ("T0", "T1", "T2", "T3") if t in labels), "T1")
    model, turns, tier_thought = TIER[tier]
    # Codex 的 auto 与省略 --thought 必须同义，都使用当前模式路由出的 effort；不能泄漏
    # 旧 ZCode TIER 表（例如 T1=high）。非 Codex 后端维持历史行为。
    if thought == "auto":
        thought = None if AGENT_CLI == "codex" else tier_thought
    branch = prev["branch"] if recovery else branch_from_body(issue["body"], num)
    if not branch.startswith(f"t{num}-"):  # #243 W-C：卡面分支号段≠工单号——
        # #194/#216 两例成族（卡面误写他单号段，误号工位 spawn 落地后才发现、
        # 终止重来）。residue 检测只防占位符残留，防不了「健康的他单分支名」。
        print(f"[REFUSE] #{num} 卡面分支 `{branch}` 号段≠t{num}-*（#194/#216 号段笔误族）"
              "——请调度席改正工单卡分支行后重派")
        raise SystemExit(2)
    if branch_residue_line(issue.get("body")):  # #208 W2：残留第二形态 fail-closed——
        # BRANCH_RE 会把 `t208-meta-review-YYYYMMDD` 静默截断成 t208-meta-review- 再建树
        print(f"[REFUSE] #{num} 工单卡分支行占位符残留（#208 事故形态，解析只会得到截断"
              f"分支 `{branch}`）——请调度席改正工单卡分支行后重派")
        raise SystemExit(2)
    rework = Path(rework_file).read_text(encoding="utf-8") if rework_file else None
    # Codex 模式路由：A 按难度，B/C 常态快速，D 固定单模型。只有显式
    # --escalate 表示已诊断的模型能力瓶颈；Codex 不查询返工评论来推断升档。
    mode_cfg = dispatch_mode.load_mode()
    receipts = (_rework_receipts(num)
                if (AGENT_CLI != "codex"
                    and mode_cfg["mode"] in ("flash-all", "flash-everything")
                    and rework) else 0)
    repeated_rework_escalate = flash_all_escalate(
        mode_cfg["mode"], bool(rework), receipts
    )
    if explicit_escalate and mode_cfg["mode"] == "single-model":
        print("[MODE] D 单模型模式不自动换模型；忽略 --escalate，仅按任务难度调整思考强度")
    escalate = repeated_rework_escalate or (
        explicit_escalate and mode_cfg["mode"] != "single-model"
    )
    resolved_prov = None
    if AGENT_CLI == "codex":
        codex_cfg = codex_runtime.load_config(strict_models=False)
        resolved_prov = provider_override or codex_runtime.resolve_provider(codex_cfg)
        if not codex_runtime._SAFE_PROVIDER_RE.fullmatch(resolved_prov):
            print(f"[REFUSE] 非法 Codex provider 标识: {resolved_prov!r}")
            raise SystemExit(2)
    model, turns, routed_thought = worker_route(tier, mode_cfg["mode"], escalate)
    if AGENT_CLI == "codex" and thought is None:
        thought = routed_thought
    if recovery:
        model = codex_runtime.validate_model(prev["model"], provider=resolved_prov)
    elif model_override and mode_cfg["mode"] == "single-model":
        print(f"[MODE] D 单模型固定为 {model}；忽略 --model {model_override}")
    elif model_override:
        # 在创建工作树/启动进程之前拒绝非 GPT-6 Codex 覆盖，避免留下半成品现场。
        model = codex_runtime.validate_model(model_override, provider=resolved_prov) \
            if AGENT_CLI == "codex" else model_override
    if AGENT_CLI == "codex":
        model_check.require_models(codex_runtime.codex_home(), model)
    workdir = prepare_worktree(branch, WORKERS_ROOT) if not dry else WORKERS_ROOT / branch
    log = workdir / "session.log"

    # 供应商选择（#131 轮换 + #135 显式选池）：dry-run 也走解析——游标推进即自检项；
    # 两通道共用同一游标与跳过逻辑（#195 A1 起逻辑单源 _pick_provider，与 review 共用）。
    # 通用包口径：claude/manual 后端不经 GLM 池（Cowork 机无 v2 config，硬走会全池拒派）。
    v2cfg = load_v2_providers() if AGENT_CLI == "zcode" else {}
    model_fell_back = False
    if AGENT_CLI == "codex":
        provider, via_fallback = resolved_prov, False
    elif AGENT_CLI == "zcode":
        try:
            provider, via_fallback, thought = _pick_provider(provider_override, v2cfg, thought,
                                                             model=model)   # 增补 D：按模型分泳道
        except SystemExit:
            # Flash 全灭自动降级（协调人 2026-09-13 令「任何一个模型不行，其他的都要能正常开发」）：
            # 仅 T0-T2 工人卡、配了 FLASH_FALLBACK_MODEL、当前模型落 Flash 泳道 → 换降级模型
            # 重解析（落 GLM 池 glm-5.3-flash）；T3 档（含 B/C 模式的 T3 工人卡）与
            # --provider 直达**永不降级**——终审质量红线。
            if (FLASH_FALLBACK_MODEL and tier in ("T0", "T1", "T2")
                    and not provider_override and _lane_for(model) == "flash"):
                print(f"[provider] ⚠ Flash 泳道全池走尽——自动降级 {model} → "
                      f"{FLASH_FALLBACK_MODEL}（仅本单；T3 终审永不降级，额度恢复后游标自然回队）")
                model = FLASH_FALLBACK_MODEL
                model_fell_back = True
                provider, via_fallback, thought = _pick_provider(None, v2cfg, thought,
                                                                 model=model)
            else:
                raise
    else:
        provider, via_fallback, thought = f"agent:{AGENT_CLI}", False, None
    # #301 增补 B：opencodego 模型映射与 DeepSeek 降级换模分支随备胎退场删除——
    # 三级 GLM 池皆经 v2 config 原生承接工单档位模型，无映射无降级
    run_model = model
    model_cfg = run_model   # 账本对账字段：v2 config 档位 id
    # #99: fail in the parent (incl. --dry-run) before detaching a silent worker.
    if AGENT_CLI == "codex":
        try:
            run_model = codex_runtime.validate_model(run_model, provider=provider)
            model_cfg = run_model
            # Also dry-run the exact command builder so ConfigError cannot hide in the child.
            codex_runtime.build_command(
                run_model,
                thought or routed_thought or "medium",
                None,
                provider=provider,
            )
        except codex_runtime.ConfigError as exc:
            print(f"[REFUSE] Codex 模型/通道校验失败：{exc}")
            raise SystemExit(2) from exc

    framing = add_role_prompt(
        build_prompt(issue, num, branch, turns, rework),
        "complex" if tier == "T3" else "worker",
        mode_cfg["mode"],
    )
    if recovery:
        framing = Path(prev["recoveryPrompt"]).read_text(encoding="utf-8")
    plan = {"issue": num, "branch": branch, "tier": tier, "model": run_model,
            "model_cfg": model_cfg,
            "max_turns": turns, "channel": ("codex-exec" if AGENT_CLI == "codex"
                                                  else ("app-server" if thought else "env")),
            "thought": thought, "provider": provider,
            "dispatch_mode": mode_cfg["mode"],
            "fallback": via_fallback, "cwd": str(workdir),
            "log": str(log), "rework": bool(rework), "prompt_chars": len(framing)}
    if escalate:
        plan["escalated"] = True
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    if dry:
        return
    # #271：零产物判定基点——派单时工作树 HEAD（重试时 HEAD≠此=有提交，不冒进）
    base_head = subprocess.run(["git", "-C", str(workdir), "rev-parse", "HEAD"],
                               capture_output=True, text=True, encoding="utf-8"
                               ).stdout.strip()
    runs = load_runs()
    resume = runs.get(str(num), {}).get("sessionId")
    if AGENT_CLI == "manual":
        # 手动模式（Cowork/协调人亲自执行）：现场已备（工作树/分支/开工卡），不拉进程
        # 不写 runs（机器会话监控不适用）；完工 push 分支+贴三件套后流程全走 Gitea 侧。
        card = workdir / "WORKER-CARD.md"
        card.write_text(framing, encoding="utf-8")
        print(f"[manual] 现场已备：workdir={workdir}")
        print(f"[manual] 开工卡：{card}")
        print(f"[manual] 在该目录开会话按卡执行；完工 push 分支 {branch} 并把三件套贴回 issue #{num}")
        return
    if AGENT_CLI == "claude":
        # Claude Code/Cowork 无头通道：CLI 登录态鉴权（不注入 GLM 池 env）；预算 --max-turns
        cmd = ["claude", "-p", framing, "--output-format", "json", "--verbose",
               "--max-turns", str(turns), "--model", run_model,
               "--dangerously-skip-permissions"]
        if (rework or recovery) and resume:
            cmd += ["--resume", resume]
        with log.open("w", encoding="utf-8") as fh:
            proc = _popen_detached(cmd, workdir, stdout=fh)
        runs[str(num)] = {"branch": branch, "model": run_model, "model_cfg": model_cfg,
                          "tier": tier, "maxTurns": turns, "channel": "claude",
                          "provider": provider, "reasoning": "n/a", "pid": proc.pid,
                          "log": str(log), "startedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
                          "status": "running", "sessionId": resume,
                          "dispatchMode": mode_cfg["mode"]}
        if escalate:
            runs[str(num)]["escalated"] = True
        save_runs(runs)
        print(f"[claude] worker 已拉起 pid={proc.pid} log={log}")
        return

    if AGENT_CLI == "codex":
        prev_entry = runs.get(str(num), {})
        prev_prov = prev_entry.get("provider")
        session_prov = prev_entry.get("sessionProvider") or prev_prov
        if resume and prev_prov and prev_prov != provider:
            print(f"[INFO] 通道已从 {prev_prov} 切换为 {provider}；本次返工改用新会话启动，避免跨通道 resume 冲突")
            resume = None
        elif resume and session_prov and session_prov != provider:
            # #100: ledger provider may match while the saved thread was created under another provider.
            print(f"[INFO] 原会话实际通道为 {session_prov}，与本次 {provider} 不一致；保留工作树与审查反馈，改用新会话续作")
            resume = None
        prompt_file = WORKERS_ROOT / "_dispatch" / f".mb-prompt-{num}.txt"
        comments = seat_heartbeat.fetch_comments(gitea, REPO, num)
        baseline = max((int(c["id"]) for c in comments), default=0)
        prompt_file.write_text(framing, encoding="utf-8")
        codex_cfg_run = codex_runtime.load_config()
        matched_spawn_combo = codex_runtime.match_active_combo(codex_cfg_run, mode_cfg["mode"])
        spawn_combo_id = matched_spawn_combo["id"] if matched_spawn_combo else "custom"
        fallback_model = codex_cfg_run["standard_model"] if provider == "openai" else "none"
        use_auto_review = (
            prev_entry.get("autoReview", bool(codex_cfg_run.get("auto_review", True)))
            if recovery
            else (bool(codex_cfg_run.get("auto_review", True)) if auto_review is None else bool(auto_review))
        )
        entry = {"branch": branch, "model": run_model, "model_cfg": model_cfg,
                 "tier": tier, "role": "complex" if tier == "T3" else "worker",
                 "maxTurns": turns, "channel": "codex-exec",
                 "thought": thought or routed_thought, "provider": provider,
                 "sessionProvider": (provider if not resume else (session_prov or provider)),
                 "reasoning": thought or routed_thought, "pid": None,
                 "log": str(log), "startedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "status": "running", "sessionId": resume if ((rework or recovery) and resume) else None,
                 "dispatchMode": mode_cfg["mode"], "comboId": spawn_combo_id, "fallback_model": fallback_model,
                 "recoveryPrompt": str(prompt_file), "receiptBaselineId": baseline,
                 "autoReview": use_auto_review}
        prev_rework_count = int(prev_entry.get("reworkCount") or 0)
        if escalate:
            entry["escalated"] = True
        entry = _clear_spawn_liveness({**prev_entry, **entry})
        for key in ("fallback_from", "fallback_reason", "error", "autoReviewTriggered"):
            entry.pop(key, None)
        codex_runtime.update_run(RUNS, str(num), entry, replace=True)
        cmd = [sys.executable, str(Path(__file__).with_name("codex_runtime.py")), "run",
               "--cwd", str(workdir), "--model", run_model,
               "--reasoning", thought or routed_thought,
               "--role", entry["role"],
               "--prompt-file", str(prompt_file), "--log", str(log),
               "--runs", str(RUNS), "--runs-key", str(num),
               "--provider", provider,
               "--fallback-model", fallback_model]
        if use_auto_review:
            cmd += ["--handoff-script", str(Path(__file__).resolve()), "--handoff-target", str(num)]
        if (rework or recovery) and resume:
            cmd += ["--resume", str(resume)]
        # Launch the single-card guardian before any worker can exist unobserved.
        try:
            if not recovery:
                with (RUNS.parent / "heartbeat.log").open("a", encoding="utf-8") as watch_log:
                    _popen_detached([sys.executable, str(Path(__file__).resolve()), "--heartbeat",
                                     str(num), "0", entry["startedAt"]], WORKERS_ROOT, stdout=watch_log)
            proc = _popen_detached(cmd, workdir)
        except BaseException:
            codex_runtime.update_run(RUNS, str(num), {"status": "spawn-failed"})
            raise
        entry["pid"] = proc.pid
        post_updates: dict[str, object] = {"pid": proc.pid}
        if rework:
            new_rc = prev_rework_count + 1
            entry["reworkCount"] = new_rc
            post_updates["reworkCount"] = new_rc
        codex_runtime.update_run(RUNS, str(num), post_updates)
        if rework:
            try:
                import dispatch_telemetry as _dt

                _prev_mode = str(prev_entry.get("dispatchMode") or mode_cfg["mode"])
                _prev_combo_id = str(prev_entry.get("comboId") or "").strip()
                if not _prev_combo_id:
                    _matched_c = codex_runtime.match_active_combo(codex_cfg_run, _prev_mode)
                    _prev_combo_id = _matched_c["id"] if _matched_c else "custom"
                _all_r = codex_runtime._read_runs(RUNS) if RUNS.is_file() else {}
                _cur_rkeys = (
                    prev_entry.get("review_keys")
                    if isinstance(prev_entry.get("review_keys"), list) and prev_entry.get("review_keys")
                    else [f"{num}-review", f"{num}-review-a", f"{num}-review-b"]
                )
                _prev_diff = str(prev_entry.get("diff_sha256") or "").strip()
                _prev_rev = {}
                if _prev_diff:
                    for _rk in _cur_rkeys:
                        _cand = _all_r.get(str(_rk))
                        if not (isinstance(_cand, dict) and _cand.get("status") == "completed" and bool(_cand.get("model"))):
                            continue
                        _c_diff = str(_cand.get("diff_sha256") or "").strip()
                        if _c_diff != _prev_diff:
                            continue
                        _prev_rev = _cand
                        break
                if _prev_rev:
                    _rev_anchor = _prev_diff.lower()[:16]
                    _dt.record_event(
                        "review_verdict",
                        {
                            "track": "gitea",
                            "task_id": str(num),
                            "tier": tier,
                            "dispatch_mode": _prev_mode,
                            "combo_id": _prev_combo_id,
                            "verdict": "REWORK",
                            "worker_model": str(prev_entry.get("model") or run_model),
                            "worker_role": str(prev_entry.get("role") or ("complex" if tier == "T3" else "worker")),
                            "reviewer_model": str(_prev_rev.get("model") or ""),
                            "anchor_count": len(re.findall(r"[A-Za-z0-9_./-]+:\d+", rework or "")),
                            "round_key": _rev_anchor,
                        },
                        cfg=None,
                        cwd=workdir,
                        sync=False,
                        eid_seed=f"verdict|gitea|{num}|REWORK|{_rev_anchor}",
                    )
            except Exception:  # noqa: BLE001
                pass
    elif thought:
        # ── app-server 通道（#50）：思考档经协议下推，实际生效值由 worker 回写 ──
        prompt_file = WORKERS_ROOT / "_dispatch" / f".mb-prompt-{num}.txt"  # S5：移出工作树防入 PR
        prompt_file.write_text(framing, encoding="utf-8")
        cmd = [sys.executable, str(Path(__file__).with_name("appserver.py")),
               "--cwd", str(workdir), "--model", run_model, "--thought", thought,
               "--provider", provider,
               "--prompt-file", str(prompt_file), "--log", str(log),
               "--runs", str(RUNS), "--issue", str(num)]
        if (rework or recovery) and resume:
            cmd += ["--resume", resume]
        proc = _popen_detached(cmd, workdir)
        entry = {"branch": branch, "model": run_model, "model_cfg": model_cfg,
                 "tier": tier, "maxTurns": turns,
                 "channel": "app-server", "thought": thought, "provider": provider,
                 "reasoning": thought, "pid": proc.pid,
                 "log": str(log), "startedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "status": "running", "sessionId": resume if ((rework or recovery) and resume) else None}
    else:
        # ── env 通道（原配方，回退保底；#131 起供应商经 resolve_provider 持久化轮换）──
        # 每个供应商用各自的 baseURL（CodingPlan/Team1=open.bigmodel.cn，API 池同端点）；
        # resolve_provider/--provider 已确保选中池的 apiKey/baseURL 在（无凭据池已被跳过或拒绝）
        opts = _pool_opts(provider, v2cfg)
        if opts is None:
            print(f"[provider] 池 {provider} 在 v2 config 无可用凭据，拒绝派单")
            raise SystemExit(2)
        key = opts["apiKey"]
        base_url = opts.get("baseURL", "https://open.bigmodel.cn/api/anthropic")
        env = {**os.environ,
               "ZCODE_MODEL": f"{provider}/{model}",
               "ZCODE_BASE_URL": base_url,
               "ZCODE_API_KEY": key}
        cmd = ["node", ZCODE_CJS, "--cwd", str(workdir),
               "--prompt", framing,
               "--json", "--mode", "yolo"]
        if (rework or recovery) and resume:
            cmd += ["--resume", resume]
        with log.open("w", encoding="utf-8") as fh:
            proc = _popen_detached(cmd, workdir, stdout=fh, env=env)
        entry = {"branch": branch, "model": run_model, "model_cfg": model_cfg,
                 "tier": tier, "maxTurns": turns,
                 "channel": "env", "provider": provider,
                 "reasoning": MODEL_THOUGHT.get(run_model, "max"), "pid": proc.pid,
                 "log": str(log), "startedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "status": "running", "sessionId": resume}
    if AGENT_CLI != "codex":
        entry["dispatchMode"] = mode_cfg["mode"]  # #446：度量账本归属数据源（mode-record 优先读此）
        if escalate:
            entry["escalated"] = True
        if model_fell_back:
            entry["flashFallback"] = True  # 本单 Flash 全灭自动降级（HUD/复盘可对账）
        runs[str(num)] = _clear_spawn_liveness(
            {**runs.get(str(num), {}), **entry})  # S3：合并保留 recoveries 等账务字段；#509 M-1 换代清活挂基线
        save_runs(runs)
    if AGENT_CLI != "codex" and not quota_state.observe_async(provider, log):  # #184 A1/A2：90s 后扫日志定真实态
        print("[WARN] quota 观察器拉起失败(不影响 worker)——本轮派单额度态不自动更新")
    _mark_dispatched(num)
    try:
        _ensure_hud()
    except Exception as exc:  # noqa: BLE001 — HUD 故障不阻断派单（worker 已在跑）
        print(f"[WARN] ensure_hud 失败(不影响 worker): {exc}")
    try:
        from patrol import ensure_guardian  # noqa: PLC0415
        ensure_guardian(WORKERS_ROOT)
    except Exception as exc:  # noqa: BLE001 — 管家拉起失败不阻断派单
        print(f"[WARN] ensure_guardian 失败(不影响 worker): {exc}")
    if AGENT_CLI == "codex":
        print(f"[SPAWNED] issue #{num} pid={proc.pid} channel=codex-exec "
              f"model={run_model} reasoning={entry['reasoning']} "
              f"dispatch_mode={mode_cfg['mode']} log={log}")
        return
    # #271：早期死亡自动重试监视（护栏1-6）——detached 盯 <5min×零产物窗，死亡才决策；
    # 审查席（cmd_review）不挂监视=护栏5的结构性保证；监视进程 stdout 落 RETRY_LOG 可审计
    try:
        watch_out = open(RETRY_LOG, "a", encoding="utf-8")
        _popen_detached(
            [sys.executable, str(Path(__file__).resolve()), "--retry-watch",
             "--issue", str(num), "--pid", str(proc.pid),
             "--started-at", entry["startedAt"], "--provider", provider,
             "--workdir", str(workdir), "--base-head", base_head]
            + (["--rework", "1"] if rework else []),
            WORKERS_ROOT, stdout=watch_out)
        watch_out.close()
    except Exception as exc:  # noqa: BLE001 — 监视拉起失败不阻断派单（worker 已在跑）
        print(f"[WARN] retry-watch 监视进程拉起失败(不影响 worker，本单无自动重试): {exc!r}")
    print(f"[SPAWNED] issue #{num} pid={proc.pid} channel={entry['channel']} "
          f"model={run_model} thought={thought or '(env默认)'} "
          f"dispatch_mode={mode_cfg['mode']}{' escalated(按原tier落)' if escalate else ''} log={log}")


REVIEW_QUOTA_FILE = WORKERS_ROOT / "_dispatch" / "review-quota.json"
REVIEW_DAILY_LIMIT = 4  # E4 旧日配额常量，仅历史兼容/自检引用（patrol 自检 range() 引用）——
                        # 日配额拦截已解除（协调人 2026-08-31 令，#220），不再参与任何判定


def _review_quota_state() -> dict:
    """读当日全链审观测计数（跨日自动归零；文件缺失/损坏视作 0）。"""
    try:
        d = json.loads(REVIEW_QUOTA_FILE.read_text(encoding="utf-8"))
        if d.get("date") == time.strftime("%Y-%m-%d"):
            return d
    except (OSError, ValueError):
        pass
    return {"date": time.strftime("%Y-%m-%d"), "count": 0}


def _review_quota_consume(num: int) -> bool:
    """E4 观测计数（协调人 2026-08-31 令解除日配额拦截）：恒放行返回 True——
    不再超额拒绝/不再写 quota-deferred，count 仅供 HUD/审计看今天审了几张。
    口径（2026-08-30 修正沿袭）：按**单**计非按审次——同单返工复审/重派不重复计数
    （tickets 字段记已计单号；当日该单已计则免计直过）。原子写沿旧。"""
    st = _review_quota_state()
    tickets = set(st.get("tickets") or [])
    if str(num) not in tickets:
        st["count"] = st.get("count", 0) + 1
        tickets.add(str(num))
        st["tickets"] = sorted(tickets)
        tmp = REVIEW_QUOTA_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, REVIEW_QUOTA_FILE)
    return True


def _pr_merged_range(branch: str, repo: str = REPO) -> tuple[str, str]:
    """查已合 PR 的 (merge_base, merged_commit_sha)——远端分支仍存在时的基线来源。
    查不到返回 ("", "")。只读 Gitea PR 列表（凭据 gitea() 同源）。"""
    try:
        prs = gitea("GET", f"/repos/{repo}/pulls?state=all&limit=50") or []
        for p in prs:
            if isinstance(p, dict) and (p.get("head") or {}).get("ref") == branch \
                    and p.get("merged"):
                return p.get("merge_base") or "", p.get("merge_commit_sha") or ""
    except Exception:  # noqa: BLE001 — 调用方在基线缺失/空补丁时拒绝派审
        pass
    return "", ""


def resolve_review_target(body: str, branch: str, repo_override: str | None = None,
                          branch_override: str | None = None) -> dict:
    return review_checkout.resolve_target(body, branch, MAIN_REPO, REPO,
                                          repo_override, branch_override)


def _freeze_review_target(target: dict, rng: str | None = None) -> dict:
    return review_checkout.freeze_target(target, rng, merged_lookup=_pr_merged_range)


def prepare_review_worktree(target: dict, review_root: Path) -> Path:
    workdir = review_root / target["branch"]
    if os.name == "nt" and not worktree_path_within_budget(workdir):
        raise RuntimeError(f"review worktree path exceeds Windows budget: {workdir}; use a shorter workers_root")
    return review_checkout.prepare_checkout(target, review_root)


def _archive_old_review_log(log: Path) -> Path | None:
    """#208 W7：重派审查席前归档旧 review-session.log——appserver 以 "w" 截断写，
    本窗 #204/#207 两次首审席死亡无产出后日志均被重派覆盖，死因不可考。返回归档
    路径；无旧日志返回 None。"""
    if not log.is_file():
        return None
    archive = log.with_name(f"{log.stem}-{time.strftime('%Y%m%d_%H%M%S')}{log.suffix}")
    log.replace(archive)
    return archive


def _recommend_dual(diff_rng: str, anchor: Path) -> None:
    """Inspect the fingerprint's exact range, including removed/renamed tools."""
    try:
        changed = subprocess.run(
            ["git", "-C", str(anchor), "diff", "--name-only", "--no-renames", "-z", diff_rng, "--"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120, check=True,
        ).stdout.split("\0")
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"[WARN] 双审建议扫描失败：{exc}")
        return
    prefixes = (".agents/skills/mb-dispatch/", ".agents/skills/ts-dev-dispatch/",
                "platforms/codex/dev-dispatch/source/", "platforms/zcode/skill/mb-dispatch/")
    hits = sorted(path for path in changed if path == "tools/check_gate.py" or path.startswith(prefixes))
    if hits:
        print("DUAL-RECOMMENDED: " + ", ".join(hits))


def cmd_review(num: int, dry: bool, provider_override: str | None,
               rng: str | None = None, model_override: str | None = None,
               thought_override: str | None = None, dual: bool = False,
               repo_override: str | None = None, branch_override: str | None = None) -> None:
    # Keep duplicate checks and both launches together across CLI processes.
    # This identity is distinct from the ledger lock taken by update_run().
    with codex_runtime._runs_lock(RUNS.with_name(f".review-{num}.dispatch")):
        _cmd_review_locked(num, dry, provider_override, rng, model_override,
                           thought_override, dual, repo_override, branch_override)


def _cmd_review_locked(num: int, dry: bool, provider_override: str | None,
                       rng: str | None, model_override: str | None,
                       thought_override: str | None, dual: bool,
                       repo_override: str | None, branch_override: str | None) -> None:
    """#195 A1（E 卡重构版）：`spawn.py review <n>` —— E1 全链审派 T3 预审席
    （强模型档；模式 C=flash-everything 时为 Flash 档——fresh 会话，绝不 --resume 编写席
    上下文/R10）按固定审查卡独立复核，
    产物=机器可验证据包（E2：锚点三件套+diff-sha256 绑定+首问反前提），以
    `### T3 预审报告` 贴回 issue；调度席只基于证据包终裁（accept/rework）。
    E4：日配额拦截已解除（协调人 2026-08-31 令）——review-quota.json 仅按单观测计数；
    GLM 5.3 池不可用时降备胎模型并标注「非独立审」。
    runs 记账走独立键 `<n>-review`（appserver --runs-key），不污染工人会话账目
    （sessionId/turnStatus 是返工记忆链与 DEAD-CHECK 的判据，严禁覆盖）。"""
    if thought_override not in (None, "auto", *THOUGHT_LEVELS):
        raise codex_runtime.ConfigError(f"非法 --thought 值：{thought_override!r}")
    if AGENT_CLI == "codex" and model_override is not None:
        rev_prov = provider_override or codex_runtime.resolve_provider(
            codex_runtime.load_config(strict_models=False)
        )
        model_override = codex_runtime.validate_model(model_override, provider=rev_prov)
    if dual and (AGENT_CLI != "codex" or model_override is not None
                 or thought_override not in (None, "auto", "high")):
        raise codex_runtime.ConfigError("--dual 仅支持 Codex 的 strong/standard high 双席；不能指定 --model 或其他深度")
    runs = load_runs()
    dual_keys = (f"{num}-review-a", f"{num}-review-b")
    resume_dual = dual and any(
        not runs.get(key) or runs[key].get("status") == "failed"
        or (runs[key].get("status") == "running"
            and _pid_alive(runs[key].get("pid"), runs[key].get("startedAt")) is False)
        for key in dual_keys
    )
    for key in (f"{num}-review", f"{num}-review-a", f"{num}-review-b"):
        rev = runs.get(key) or {}
        if rev.get("status") == "running" and _pid_alive(rev.get("pid"), rev.get("startedAt")) is not False:
            if resume_dual and key in dual_keys:
                continue  # Validate the live peer against this exact review below.
            print(f"[REFUSE] #{num} 已有在跑或状态未核实的 T3 预审席 key={key} pid={rev.get('pid')}"
                  f"（起={rev.get('startedAt')}）——拒绝重复派审；确要重派先清理 runs 该条")
            raise SystemExit(3)
    issue = gitea("GET", f"/repos/{REPO}/issues/{num}")
    labels = [lb["name"] if isinstance(lb, dict) else lb for lb in issue["labels"]]
    tier = next((t for t in ("T0", "T1", "T2", "T3") if t in labels), "")
    if not tier:  # 无 T 标签回退元信息节解析（与 patrol.issue_tier 同口径）
        m = TIER_META_RE.search(issue.get("body") or "")
        tier = f"T{m.group(1)}" if m else "T1"
    branch = runs.get(str(num), {}).get("branch") \
        or branch_from_body(issue.get("body"), num)
    comments = gitea("GET", f"/repos/{REPO}/issues/{num}/comments?limit=50") or []
    receipt = latest_receipt(comments)
    if receipt is None:
        print(f"[REFUSE] #{num} 近 10 条评论无交付回执——预审对象缺失，拒绝空审")
        raise SystemExit(2)
    target = resolve_review_target(issue.get("body") or "", branch, repo_override, branch_override)
    target = _freeze_review_target(target, rng)
    branch = target["branch"]
    diff_sha, diff_stat, diff_rng = (target[key] for key in ("diff_sha256", "diff_stat", "diff_rng"))
    _recommend_dual(diff_rng, Path(target["repo_path"]))
    mode = dispatch_mode.load_mode()["mode"]
    model, turns, thought = review_route(mode, tier)
    model = model_override if model_override is not None else model
    thought = thought_override if thought_override not in (None, "auto") else thought
    routes = [("", model, thought)]
    if dual:
        cfg = codex_runtime.load_config()
        if cfg["strong_model"] == cfg["standard_model"]:
            raise codex_runtime.ConfigError("--dual 要求 strong_model 与 standard_model 不同")
        routes = [("a", cfg["strong_model"], "high"), ("b", cfg["standard_model"], "high")]
    if AGENT_CLI == "codex":
        for _, selected_model, _ in routes:
            model_check.require_models(codex_runtime.codex_home(), selected_model)
    codex_cfg = codex_runtime.load_config() if AGENT_CLI == "codex" else {}
    v2cfg = load_v2_providers() if AGENT_CLI == "zcode" else {}
    if AGENT_CLI == "codex":
        resolved_prov = provider_override or codex_runtime.resolve_provider(codex_cfg)
        if not codex_runtime._SAFE_PROVIDER_RE.fullmatch(resolved_prov):
            print(f"[REFUSE] 非法 Codex provider 标识: {resolved_prov!r}")
            raise SystemExit(2)
        provider, via_fallback = resolved_prov, False
    elif AGENT_CLI == "zcode":
        provider, via_fallback, thought = _pick_provider(provider_override, v2cfg, thought,
                                                         model=model)  # GLM-5.3 → 53 泳道三池轮流
    else:  # 通用包口径：claude/manual 后端不经 GLM 池
        provider, via_fallback, thought = f"agent:{AGENT_CLI}", False, None
    fallback_model = (
        (codex_cfg["standard_model"] if provider == "openai" else "none")
        if AGENT_CLI == "codex"
        else None
    )
    # #301 增补 B：DeepSeek 备胎退场——非独立审路径（备胎顶审）随之消亡，degraded 恒否；
    # 三级 GLM 池皆独立审，review 恒 T3 档 GLM-5.3 经 v2 config 原生承接
    degraded = False
    if resume_dual:
        pending = []
        for seat, run_model, run_thought in routes:
            key = f"{num}-review-{seat}"
            rev = runs.get(key) or {}
            probe = (_pid_alive(rev.get("pid"), rev.get("startedAt"))
                     if rev.get("status") == "running" else False)
            matches = (bool(diff_sha) and rev.get("diff_sha256") == diff_sha
                       and rev.get("branch") == branch
                       and rev.get("review_target") == target
                       and (rev.get("fallback_from") or rev.get("model")) == run_model
                       and rev.get("thought") == run_thought)
            if matches and (probe is True or rev.get("status") == "completed"):
                print(f"[REVIEW-REUSED] {key} 同补丁审查席保留，status={rev['status']}")
                continue
            if probe is not False:
                print(f"[REFUSE] {key} 在跑席与当前补丁/路由不符，拒绝覆盖")
                raise SystemExit(3)
            pending.append((seat, run_model, run_thought))
        routes = pending
    for seat, run_model, run_thought in routes:
        _dispatch_review(num, dry, issue, branch, tier, receipt, mode,
                         run_model, turns, run_thought if AGENT_CLI == "codex" else thought,
                         provider, via_fallback, degraded, diff_sha, diff_stat, diff_rng,
                         v2cfg, seat, fallback_model, target)


def _dispatch_review(num: int, dry: bool, issue: dict, branch: str, tier: str,
                     receipt: dict, mode: str, model: str, turns: int, thought: str | None,
                     provider: str, via_fallback: bool, degraded: bool,
                     diff_sha: str, diff_stat: str, diff_rng: str, v2cfg: dict,
                     seat: str, fallback_model: str | None, target: dict) -> None:
    runs_key = f"{num}-review" + (f"-{seat}" if seat else "")
    review_root = WORKERS_ROOT / (f"t{num}-review" + (f"-{seat}" if seat else ""))
    runs = load_runs()
    run_model = model
    model_cfg = run_model
    workdir = review_root / branch
    log = review_root / "review-session.log"  # Keep runtime artifacts outside the clean checkout.
    prompt = add_role_prompt(
        build_review_prompt(issue, num, branch, workdir, turns, receipt,
                            diff_sha=diff_sha, diff_stat=diff_stat,
                            degraded=degraded, diff_rng=diff_rng, target=target),
        "reviewer", mode,
    )
    if seat:
        prompt += (f"\n本席为异构双审的审查席 {seat}，模型 {run_model}；独立贴一份 T3 报告，"
                   f"在标题下一行注明审查席 {seat} 与模型；调度席收到双报告后终裁。\n")
    quota = _review_quota_state()
    plan = {"issue": num, "mode": "t3-review", "branch": branch, "tier": tier,
            "model": run_model, "model_cfg": model_cfg, "max_turns": turns,
            "channel": ("codex-exec" if AGENT_CLI == "codex"
                         else ("app-server" if thought else "env")),
            "thought": thought, "provider": provider, "fallback": via_fallback,
            "degraded_non_independent": degraded,
            "quota": {"used": quota.get("count", 0), "limit": None},  # #220 不限次：limit 恒 null，used 仅观测
            "diff_sha256": diff_sha, "diff_rng": diff_rng, "review_target": target,
            "cwd": str(workdir), "log": str(log),
            "runs_key": runs_key, "prompt_chars": len(prompt),
            "receipt": {"id": receipt.get("id"), "at": receipt.get("created_at"),
                        "user": (receipt.get("user") or {}).get("login", "?")}}
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    if dry:
        return
    workdir = prepare_review_worktree(target, review_root)
    _review_quota_consume(num)  # #220：恒放行——仅观测计数（按单），不再拒绝/留痕顺延
    archived = _archive_old_review_log(log)  # #208 W7：覆盖前归档（死因可考）
    if archived:
        print(f"[ARCHIVE] 首审日志归档 → {archived.name}（重派覆盖=审查席死因不可考）")
    if AGENT_CLI == "manual":
        # 手动模式：审查卡置于 checkout 外，由协调人/Cowork 自行开会话执行。
        card = review_root / "REVIEW-CARD.md"
        card.write_text(prompt, encoding="utf-8")
        print(f"[manual] T3 预审现场已备：workdir={workdir}")
        print(f"[manual] 审查卡：{card}")
        print(f"[manual] 审查产物=机器可验证据包，以「### T3 预审报告」为题贴回 issue #{num}")
        return
    if AGENT_CLI == "claude":
        # Claude Code/Cowork 无头通道（T3 预审席同款）
        cmd = ["claude", "-p", prompt, "--output-format", "json", "--verbose",
               "--max-turns", str(turns), "--model", run_model,
               "--dangerously-skip-permissions"]
        with log.open("w", encoding="utf-8") as fh:
            proc = _popen_detached(cmd, workdir, stdout=fh)
        runs[f"{num}-review"] = {"branch": branch, "model": run_model, "model_cfg": model_cfg,
                                 "tier": "T3", "kind": "t3-review", "maxTurns": turns,
                                 "channel": "claude", "thought": None, "provider": provider,
                                 "reasoning": "n/a", "pid": proc.pid, "degraded": degraded,
                                 "diff_sha256": diff_sha, "log": str(log),
                                 "startedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
                                 "status": "running", "sessionId": None}
        save_runs(runs)
        print(f"[claude] T3 预审席已拉起 pid={proc.pid} log={log}")
        return
    if AGENT_CLI == "codex":
        prompt_file = WORKERS_ROOT / "_dispatch" / (f".mb-review-{num}" + (f"-{seat}" if seat else "") + ".txt")
        prompt_file.parent.mkdir(parents=True, exist_ok=True)
        prompt_file.write_text(prompt, encoding="utf-8")
        prev_w_entry = runs.get(str(num), {})
        rev_cfg_now = codex_runtime.load_config()
        rev_matched_c = codex_runtime.match_active_combo(rev_cfg_now, mode) if mode in codex_runtime.MODES else None
        rev_combo_id = str(
            prev_w_entry.get("comboId")
            or (rev_matched_c["id"] if rev_matched_c else "custom")
        )
        sess = {"branch": branch, "model": run_model, "model_cfg": model_cfg,
                "tier": tier, "kind": "t3-review", "maxTurns": turns,
                "channel": "codex-exec", "thought": thought,
                "provider": provider, "reasoning": thought, "pid": None,
                "degraded": degraded, "diff_sha256": diff_sha,
                "repo": REPO,
                "log": str(log), "startedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
                "status": "running", "sessionId": None,
                "dispatchMode": str(prev_w_entry.get("dispatchMode") or mode),
                "comboId": rev_combo_id}
        sess["fallback_model"] = fallback_model
        sess.update({"diff_rng": diff_rng, "review_target": target})
        if seat:
            sess["review_seat"] = seat
        codex_runtime.update_run(RUNS, runs_key, sess, replace=True)
        cmd = [sys.executable, str(Path(__file__).with_name("codex_runtime.py")), "run",
               "--cwd", str(workdir), "--model", run_model,
               "--reasoning", thought, "--prompt-file", str(prompt_file),
               "--log", str(log), "--runs", str(RUNS),
               "--runs-key", runs_key, "--role", "reviewer",
               "--provider", provider,
               "--fallback-model", fallback_model]
        try:
            proc = _popen_detached(cmd, workdir)
        except OSError as exc:
            codex_runtime.update_run(RUNS, runs_key, {
                "status": "failed", "error": f"launch failed: {exc}",
                "finishedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
            })
            raise
        codex_runtime.update_run(RUNS, runs_key, {"pid": proc.pid})
        top_updates = {"chain": "全链", "review_target": target, "review_keys": (
            [f"{num}-review-a", f"{num}-review-b"] if seat else [runs_key]
        )}
        if diff_sha:
            top_updates.update({"diff_sha256": diff_sha, "diff_rng": diff_rng})
        codex_runtime.update_run(RUNS, str(num), top_updates)
        _mark_dispatched(num)
        try:
            from patrol import ensure_guardian  # noqa: PLC0415
            ensure_guardian(WORKERS_ROOT)
        except Exception:  # noqa: BLE001
            pass
        print(f"[REVIEW-SPAWNED] issue #{num} T3 预审席 pid={proc.pid} channel=codex-exec "
              f"model={run_model} log={log}\n"
              f"  报告将以 `### T3 预审报告` 贴回 issue（六项逐项+建议 ACCEPT|REWORK）——"
              f"调度席只基于报告终裁（A1 两段式）")
        return
    elif thought:
        prompt_file = WORKERS_ROOT / "_dispatch" / f".mb-review-{num}.txt"  # 移出工作树防入 PR
        prompt_file.write_text(prompt, encoding="utf-8")
        cmd = [sys.executable, str(Path(__file__).with_name("appserver.py")),
               "--cwd", str(workdir), "--model", run_model, "--thought", thought,
               "--provider", provider, "--prompt-file", str(prompt_file),
               "--log", str(log), "--runs", str(RUNS), "--issue", str(num),
               "--runs-key", f"{num}-review"]
        proc = _popen_detached(cmd, workdir)
        sess = {"branch": branch, "model": run_model, "model_cfg": model_cfg,
                "tier": "T3", "kind": "t3-review",
                "maxTurns": turns, "channel": "app-server", "thought": thought,
                "provider": provider, "reasoning": thought, "pid": proc.pid,
                "degraded": degraded, "diff_sha256": diff_sha,
                "log": str(log), "startedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
                "status": "running", "sessionId": None}
    else:
        opts = _pool_opts(provider, v2cfg)
        if opts is None:
            print(f"[provider] 池 {provider} 在 v2 config 无可用凭据，拒绝派审")
            raise SystemExit(2)
        env = {**os.environ,
               "ZCODE_MODEL": f"{provider}/{model}",
               "ZCODE_BASE_URL": _chat_base(
                   opts.get("baseURL", "https://open.bigmodel.cn/api/anthropic")),
               "ZCODE_API_KEY": opts["apiKey"]}
        cmd = ["node", ZCODE_CJS, "--cwd", str(workdir), "--prompt", prompt,
               "--json", "--mode", "yolo"]
        with log.open("w", encoding="utf-8") as fh:
            proc = _popen_detached(cmd, workdir, stdout=fh, env=env)
        sess = {"branch": branch, "model": run_model, "model_cfg": model_cfg,
                "tier": "T3", "kind": "t3-review",
                "maxTurns": turns, "channel": "env", "provider": provider,
                "reasoning": MODEL_THOUGHT.get(run_model, "max"), "pid": proc.pid,
                "degraded": degraded, "diff_sha256": diff_sha,
                "log": str(log), "startedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
                "status": "running", "sessionId": None}
    runs = load_runs()  # 重读合并（P2 同口径：绝不覆盖并发写入）
    runs[f"{num}-review"] = sess
    # F1/G 卡数据源：全链标记+指纹口径落账（HUD 徽标与 REVIEW-MANDATORY 判据读 runs[n]）
    top = runs.get(str(num)) or {}
    top["chain"] = "全链"
    if diff_sha:
        top["diff_sha256"] = diff_sha
        top["diff_rng"] = diff_rng
    runs[str(num)] = top
    save_runs(runs)
    if AGENT_CLI != "codex" and not quota_state.observe_async(provider, log):  # 预审席同样耗模型额度，429 扫描同径
        print("[WARN] quota 观察器拉起失败(不影响预审席)")
    print(f"[REVIEW-SPAWNED] issue #{num} T3 预审席 pid={proc.pid} channel={sess['channel']} "
          f"model={run_model} log={log}\n"
          f"  报告将以 `### T3 预审报告` 贴回 issue（六项逐项+建议 ACCEPT|REWORK）——"
          f"调度席只基于报告终裁（A1 两段式）")


def _ensure_hud() -> None:
    """派单时保障 HUD 常驻（Windows 专属悬浮窗；Mac/Linux 静默跳过）。"""
    if os.name != "nt":
        return
    import hud
    hud.ensure_hud()


def _mark_dispatched(num: int) -> None:
    """Publish launch state without rolling back a running review."""
    try:
        if _set_state_label(num, "S-执行中"):  # #256 W-B：S-审查 持有 → 落注记
            if AGENT_CLI == "codex":
                codex_runtime.update_run(RUNS, str(num), {"labelHeld": "S-审查"})
            else:
                latest_runs = load_runs()
                latest_runs.setdefault(str(num), {})["labelHeld"] = "S-审查"
                save_runs(latest_runs)
    except Exception as exc:  # noqa: BLE001 — #183 根因：此处异常曾让 worker 照跑但标签
        # 永久滞留 S-排队（REVIEW-DUE 漏检+SPAWN-READY 误广告整链起源），必须显式暴露
        print(f"[WARN] #{num} 打 S-执行中 失败({exc!r})——worker 已在跑不阻断；"
              "请手工补标，否则 REVIEW-DUE 漏检且该单被 SPAWN-READY 误广告")


def _set_state_label(num: int, state: str) -> bool:
    """打 S-标签；返回 True=打标被 R2 只前进守卫持有（S-审查 在场不回拨），
    False=已正常打标。#256 W-B：持有态上抛给调用方落 labelHeld 注记——patrol
    REVIEW-DUE 据此对 REWORK 重交付回诊（#242 实证：持有态无注记 → 重交付后
    patrol 全静默，重审查只能靠调度席人工接管）。"""
    labels = gitea("GET", f"/repos/{REPO}/labels?limit=100")
    ids = {lb["name"]: lb["id"] for lb in labels}
    cur = gitea("GET", f"/repos/{REPO}/issues/{num}")
    names = [lb["name"] if isinstance(lb, dict) else lb for lb in cur["labels"]]
    if state == "S-执行中" and "S-审查" in names:
        return True  # R2：状态只前进不回拨——审查中的单不被续跑派单打回
    keep = [ids[n] for n in names if not n.startswith("S-") and n in ids]
    if state in ids:
        keep.append(ids[state])
    gitea("PUT", f"/repos/{REPO}/issues/{num}/labels", {"labels": keep})
    return False


def cmd_status(num: int | None) -> None:
    runs = load_runs()
    for k, v in runs.items():
        if num is not None:
            # #195 A1：<n>-review 旁支键在按单查询时一并显示；裸非数字键跳过防 int 崩
            if k.isdigit():
                if int(k) != num:
                    continue
            elif k not in (f"{num}-review", f"{num}-review-a", f"{num}-review-b"):
                continue
        elif not k.isdigit() and v.get("kind") != "t3-review":
            continue
        alive = _pid_alive(v.get("pid"), v.get("startedAt")) is True
        tail = ""
        log = Path(v["log"]) if v.get("log") else None
        if log is not None and log.is_file():
            try:
                tail = log.read_text(encoding="utf-8", errors="replace")[-400:]
            except OSError as exc:
                tail = f"日志不可读: {exc}"
        elif log is None:
            tail = "未记录日志路径"
        thought = v.get("thoughtLevel") or v.get("thought") or v.get("reasoning", "?")
        print(f"#{k} [{v.get('status', 'unknown')}{'/进程活着' if alive else '/进程已退出'}] "
              f"{v.get('model', '?')} 通道={v.get('channel', 'env')} 思考={thought} "
              f"pid={v.get('pid', '?')} 起={v.get('startedAt', '?')} 会话={v.get('sessionId')}\n  日志尾: {tail[:280]}\n")


def cmd_providers() -> None:
    """打印双泳道池序+两泳道游标+各池最近使用（读 runs 统计）——巡检 digest/HUD 额度
    归因后用（#131；#301 增补 D 起按泳道展示；#325 起 5.3 泳道三池轮流带 lane53_next
    游标，Flash 交替不变——分账对账入口）。"""
    if AGENT_CLI == "codex":
        cfg = codex_runtime.load_config()
        prov = codex_runtime.resolve_provider(cfg)
        _, cat_kind = codex_runtime.resolve_catalog_path(provider=cfg.get("provider", "auto"))
        print(f"Codex 模型路由（通道={cat_kind}/{prov}；配置 {codex_runtime.config_path()}）：")
        print(f"  fast_model     = {cfg['fast_model']}")
        print(f"  standard_model = {cfg['standard_model']}")
        print(f"  strong_model   = {cfg['strong_model']}")
        print(f"  single_model   = {cfg['single_model']}")
        print(f"  auto_review    = {codex_runtime.auto_review_enabled(cfg)}")
        print(f"  gate_profile   = {codex_runtime.default_gate_profile(cfg)}")
        return
    v2cfg = load_v2_providers()
    lane53_next = _load_lane_next("lane53_next") % max(len(quota_state.LANE_53), 1)
    flash_next = _load_flash_next() % max(len(quota_state.LANE_FLASH), 1)
    stats: dict[str, list[dict]] = {}
    for v in load_runs().values():
        if isinstance(v, dict) and v.get("provider"):
            stats.setdefault(v["provider"], []).append(v)

    def _fmt(name: str) -> str:
        used = stats.get(name, [])
        latest = max((u.get("startedAt", "") for u in used), default="-")
        return (f"    {quota_state.POOL_DISPLAY.get(name, name):14} 可用="
                f"{'是' if _pool_usable(name, v2cfg) else '否'} runs 记录={len(used)} 次"
                f"  最近={latest}")

    print("供应商双泳道（#301 增补 D+#325 双泳道三池轮流；可用=v2 config 有 apiKey+baseURL 且未禁用）：")
    print("  5.3 泳道（GLM-5.3/T3 审查——三池轮流，#325 协调人分账裁决）：")
    for i, name in enumerate(quota_state.LANE_53):
        print(_fmt(name) + ("  ← 下次先试" if i == lane53_next else ""))
    print(f"  （5.3 游标：provider-state.json lane53_next={_load_lane_next('lane53_next')}）")
    print("  Flash 泳道（GLM-5.3-Flash/轻量单——Team1→API→Coding Plan 三池轮流，#325 REWORK-1）：")
    for i, name in enumerate(quota_state.LANE_FLASH):
        print(_fmt(name) + ("  ← 下次先试" if i == flash_next else ""))
    print(f"  （Flash 游标：provider-state.json flash_next={_load_flash_next()}）")
    outside = sorted(k for k in stats if k not in PROVIDER_POOL)
    if outside:
        print(f"池外 provider 记录（DeepSeek/历史回退等）：{', '.join(outside)}")


def cmd_quota_probe(provider: str | None) -> None:
    """#184 A3：手动/巡检探测——轻量 GET 池 models 端点（不耗模型额度），区分
    200/429/401 写账本；#191 D 起 bigmodel 族 200 过余额闸（quota/limit pct>=100
    → depleted）；#191 B 顺带 fetch_balance 回包摘要入账本并打印。缺省探全部池；
    --provider 接受账本键或旧口径名（team1/Team2/opencodego；team1/Team2/opencodego 自
    #270/#301 增补 B 归档退出轮换，仅历史账本可读；缺省全池探测不再含 opencodego）。"""
    if AGENT_CLI == "codex":
        print("Codex 使用本机登录态；此命令不读取 ZCode provider 或额度池。")
        return
    v2cfg = load_v2_providers()
    pools = [quota_state.canon(provider)] if provider else list(quota_state.ALL_POOLS)
    print("额度探测（GET models 端点，不耗模型额度）→ _dispatch/quota-state.json：")
    for p in pools:
        opts = quota_state.pool_opts(p, v2cfg)
        label = quota_state.POOL_LABELS.get(p, p)
        if opts is None:
            print(f"  {label:24} no-creds（v2 config 无凭据——不探测不改状态）")
            continue
        verdict = quota_state.probe_pool(p, opts["apiKey"], opts["baseURL"])
        e = quota_state.entry(quota_state.load_state(), p)
        print(f"  {label:24} {verdict:14} → state={e['state']}"
              f" consec_429={e['consec_429']} last_429={e['last_429'] or '—'}"
              f" last_ok={e['last_ok'] or '—'}")
        bal = quota_state.fetch_balance(p, v2cfg=v2cfg)  # 5min TTL；与探测回包同源入账
        quota_state.record_balance(bal)
        e = quota_state.entry(quota_state.load_state(), p)
        lb = e.get("last_balance") or {}
        if bal.get("kind") == "quota_limit":
            print(f"    └ 余额(quota/limit)：TOKENS pct={lb.get('tokens_pct')}%"
                  f" 重置={lb.get('next_reset') or '—'} level={lb.get('level') or '—'}")
        elif bal.get("kind") == "units":
            um = bal.get("used_units", 0) / 1e6
            tm = bal.get("total_units", 0) / 1e6
            rm = bal.get("remaining_units", 0) / 1e6
            print(f"    └ 余额(billing/balance)：{um:.1f}M/{tm:.0f}M 余{rm:.0f}M"
                  f" 至={lb.get('expires_at') or '—'}")
        else:
            print(f"    └ 余额：不可用（{bal.get('note') or bal.get('kind')}）"
                  + (f"；窗口至 {bal.get('expires_at')}" if bal.get("expires_at") else ""))


# ---- #446 度量账本与对照报告（_dispatch/mode-metrics.jsonl，每单一行）----
# 规格（工单卡）：{issue,mode,tier,provider,spawn_ts,deliver_ts,rework_rounds,
# t3_verdict,t3_severe_count,quota_429s}。数据源=runs.json（mode/tier/provider/
# startedAt/log）+issue 评论结构化锚点（交付/REWORK 回执、T3 预审报告）+会话日志
# 429 扫描。口径：deliver_ts=首次交付回执时刻（首交付延迟；返工维度由 rework_rounds
# 承载）；t3_verdict/severe=最近一份 T3 预审报告的「建议：ACCEPT|REWORK」与
# 阻断|严重 词频（分级启发式）；quota_429s=会话日志中 429 词边界命中数。
T3_REPORT_MARK = "### T3 预审报告"
T3_VERDICT_RE = re.compile(r"建议[：:]\s*\*{0,2}(ACCEPT|REWORK)", re.IGNORECASE)
METRIC_SEVERE_RE = re.compile(r"阻断|严重")
METRIC_429_RE = re.compile(r"(?<!\d)429(?!\d)")  # 词边界：14293 之类数字不误计
METRIC_TS_FMT = "%Y-%m-%d %H:%M:%S"


def _iso_to_local(ts: str) -> str:
    """Gitea created_at（ISO8601）→ 北京时 %Y-%m-%d %H:%M:%S（与 runs.startedAt 同
    形态，时长两脚可减；无时区按北京时理解，与 is_peak 同口径）。解析失败空串。"""
    from datetime import datetime, timedelta, timezone
    try:
        dt = datetime.fromisoformat((ts or "").replace("Z", "+00:00"))
        cst = timezone(timedelta(hours=8))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=cst)
        return dt.astimezone(cst).strftime(METRIC_TS_FMT)
    except ValueError:
        return ""


def _comment_scan(num: int) -> dict:
    """#446 度量账本数据源②：issue 评论结构化锚点扫描（评论时间升序遍历）。
    deliver_ts=最早一条交付/REWORK 回执 created_at（归一北京时）；rework_rounds=
    REWORK 回执条数；t3_verdict/t3_severe_count=最近一份 T3 预审报告结论与严重词频。
    查询失败 → 全空值（账行照落，重跑 mode-record 补全——账本尽力而为口径）。"""
    out = {"deliver_ts": "", "rework_rounds": 0, "t3_verdict": "", "t3_severe_count": 0}
    try:
        cs = gitea("GET", f"/repos/{REPO}/issues/{num}/comments?limit=50") or []
    except Exception:  # noqa: BLE001 — 网络失败按空锚点落账
        return out
    for c in cs:
        if not isinstance(c, dict):
            continue
        body = (c.get("body") or "").strip()
        if not body:
            continue
        first = body.splitlines()[0]
        if RECEIPT_HEADING_RE.match(first):
            if not out["deliver_ts"]:  # 首次交付时刻（升序首个回执）
                out["deliver_ts"] = _iso_to_local(c.get("created_at") or "")
            if REWORK_RECEIPT_RE.match(first):
                out["rework_rounds"] += 1
        if is_review_report(body):  # 报告可能多份：以最后一份（最新）为准
            v = T3_VERDICT_RE.search(body)
            if v:
                out["t3_verdict"] = v.group(1).upper()
                out["t3_severe_count"] = len(METRIC_SEVERE_RE.findall(body))
    return out


def _log_429s(entry: dict) -> int:
    """#446 度量账本数据源③：会话日志 429 命中数（词边界，防 14293 之类误计）。
    日志缺失/不可读 → 0（配额观察器 quota-state 另有池级账，此处只做单级观测）。"""
    log = entry.get("log") or ""
    if not log:
        return 0
    try:
        txt = Path(log).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    return len(METRIC_429_RE.findall(txt))


def _metrics_load(path: Path | None = None) -> list[dict]:
    """读度量账本全部行（jsonl；坏行/空行跳过——账本尽力而为口径）。"""
    p = path or MODE_METRICS
    try:
        raw = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for ln in raw:
        ln = ln.strip()
        if not ln:
            continue
        try:
            rec = json.loads(ln)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _metrics_upsert(line: dict, path: Path | None = None) -> None:
    """按 issue 去重更新（#446「每单一行」口径，重跑刷新不重复）+原子写（tmp+replace）。"""
    p = path or MODE_METRICS
    lines = [rec for rec in _metrics_load(p) if rec.get("issue") != line["issue"]]
    lines.append(line)
    lines.sort(key=lambda rec: int(rec.get("issue") or 0))
    tmp = p.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(rec, ensure_ascii=False) + "\n" for rec in lines),
                   encoding="utf-8")
    os.replace(tmp, p)


def cmd_mode_record(num: int) -> dict:
    """`spawn.py mode-record <n>`（#446 验收③）：为单号计算并落/刷一行度量账。
    模式归属优先 runs.dispatchMode（flash-all 起每单直记），无则 mode_at 按 history
    回算（历史单=实验前 tier A 基线）。返回账行（mode-report 回填同走此单源）。"""
    entry = load_runs().get(str(num)) or {}
    spawn_ts = str(entry.get("startedAt") or "")
    mode = entry.get("dispatchMode") if entry.get("dispatchMode") in dispatch_mode.MODES \
        else dispatch_mode.mode_at(spawn_ts)
    scan = _comment_scan(num)
    line = {"issue": int(num), "mode": mode, "tier": entry.get("tier") or "",
            "provider": entry.get("provider") or "", "spawn_ts": spawn_ts,
            "deliver_ts": scan["deliver_ts"], "rework_rounds": scan["rework_rounds"],
            "t3_verdict": scan["t3_verdict"],
            "t3_severe_count": scan["t3_severe_count"],
            "quota_429s": _log_429s(entry)}
    _metrics_upsert(line)
    print(json.dumps(line, ensure_ascii=False))
    return line


def _dur_min(line: dict) -> float | None:
    """首交付时长（分钟，deliver_ts-spawn_ts）。两端缺或不可解析 → None。负值=跨轮次
    样本（spawn_ts 是 runs 末次拉起时刻，可晚于更早轮次的首次交付——跨轮不可比），
    如实返回负数，由 cmd_mode_report 剔除并注明剔除数（不钳 0——钳 0 会把中位数
    拉成假 0min，#446 首版真实回填 72 单实证）。"""
    s, d = str(line.get("spawn_ts") or ""), str(line.get("deliver_ts") or "")
    try:
        t0 = time.mktime(time.strptime(s, METRIC_TS_FMT))
        t1 = time.mktime(time.strptime(d, METRIC_TS_FMT))
    except ValueError:
        return None
    return (t1 - t0) / 60.0


def cmd_mode_report(min_confident: int = 10) -> None:
    """`spawn.py mode-report`（#446 验收④）：模式分组对照——一次通过率/平均
    返工轮/中位交付时长/严重项密度/429 命中率+样本量；样本 <min_confident 单/模式
    标注「置信不足」。报告前先回填：runs.json 数字键缺账单一律补记（幂等 upsert，
    mode-record 单源）。统计口径：一次通过率/中位交付时长按已交付单（有交付回执）；
    平均返工轮/429 命中率按全样本；严重项密度按有 T3 报告单（审查覆盖口径）。"""
    known: set[int] = set()
    for rec in _metrics_load():
        try:
            known.add(int(rec.get("issue")))
        except (TypeError, ValueError):
            continue
    runs = load_runs()
    for k in sorted((k for k in runs if k.isdigit()), key=int):
        v = runs.get(k)
        if not isinstance(v, dict) or not v.get("startedAt") or int(k) in known:
            continue
        print(f"[backfill] #{k} 缺账 → 补记")
        cmd_mode_record(int(k))
    lines = _metrics_load()
    groups: dict[str, list[dict]] = {}
    for rec in lines:
        mode = rec.get("mode") if rec.get("mode") in dispatch_mode.MODES else dispatch_mode.HISTORICAL_MODE
        groups.setdefault(mode, []).append(rec)
    print(f"\n派单模式对照报告（#446 · 账本 {MODE_METRICS} · 总 {len(lines)} 单）")
    print("口径：一次通过率/中位交付时长按已交付单（时长剔除跨轮负样本） · "
          "平均返工轮/429 命中率按全样本 · 严重项密度按有 T3 报告单")
    for mode in dispatch_mode.MODES:
        g = groups.get(mode) or []
        delivered = [rec for rec in g if rec.get("deliver_ts")]
        onepass = [rec for rec in delivered if not rec.get("rework_rounds")]
        all_durs = [d for d in (_dur_min(rec) for rec in delivered) if d is not None]
        durs = [d for d in all_durs if d >= 0]
        cross = len(all_durs) - len(durs)
        med = f"{statistics.median(durs):.0f}min" if durs else "—"
        if cross:
            med += f"（剔除跨轮 {cross} 单）"
        avg_rw = (sum(int(rec.get("rework_rounds") or 0) for rec in g) / len(g)) if g else None
        reviewed = [rec for rec in g if rec.get("t3_verdict")]
        sev = (sum(int(rec.get("t3_severe_count") or 0) for rec in reviewed) / len(reviewed)) \
            if reviewed else None
        hit = sum(1 for rec in g if int(rec.get("quota_429s") or 0) > 0)
        conf = ("置信充分" if len(g) >= min_confident
                else f"⚠ 置信不足（<{min_confident} 单/模式）")
        rate = f"{len(onepass) * 100 // len(delivered)}%" if delivered else "—"
        parts = [f"一次通过率 {rate}（{len(onepass)}/{len(delivered)} 交付单）",
                 f"平均返工轮 {avg_rw:.2f}" if avg_rw is not None else "平均返工轮 —",
                 f"中位交付时长 {med}",
                 (f"严重项密度 {sev:.2f}/审查单（n={len(reviewed)}）"
                  if sev is not None else "严重项密度 —"),
                 f"429 命中率 {hit}/{len(g)}"]
        print(f"  {mode:16} 样本 {len(g)}（{conf}）")
        print("    " + " · ".join(parts))


def _single_model_routes_match_config(cfg: dict) -> bool:
    """Check D routing against saved choices and the existing default budgets."""
    roles = cfg.get("modes", {}).get("single-model", {})

    def effort(role: str, default: str) -> str:
        selected = roles.get(role, {}).get("reasoning", "auto")
        return default if selected == "auto" else selected

    prov = codex_runtime.resolve_provider(cfg)
    model = cfg["single_model"]
    rev_model = (
        model if roles.get("reviewer", {}).get("model", "auto") == "auto"
        else roles["reviewer"]["model"]
    )
    return (
        worker_route("T0", "single-model") == (
            model, 60, codex_runtime.align_effort(model, effort("worker", "low"), explicit=roles.get("worker", {}).get("reasoning", "auto") != "auto", provider=prov)
        )
        and worker_route("T3", "single-model") == (
            model, 120, codex_runtime.align_effort(model, effort("complex", "high"), explicit=roles.get("complex", {}).get("reasoning", "auto") != "auto", provider=prov)
        )
        and worker_route("T3", "single-model", escalate=True) == (
            model, 120, codex_runtime.align_effort(model, effort("complex", "high"), explicit=roles.get("complex", {}).get("reasoning", "auto") != "auto", provider=prov)
        )
        and all(review_route("single-model", tier) == (
            rev_model,
            turns,
            codex_runtime.align_effort(
                rev_model,
                effort("reviewer", "high" if tier in ("T2", "T3") else "medium"),
                explicit=roles.get("reviewer", {}).get("reasoning", "auto") != "auto",
                provider=prov,
            ),
        ) for tier, turns in (("T0", 60), ("T1", 100), ("T2", 160), ("T3", 120)))
        and flash_all_escalate("single-model", True, 2) is False
    )


def self_test() -> tuple[bool, str]:
    """#197 B 离线自检（不触网）：号段校验三态（open 工单放行 / PR 拒绝 / closed 拒绝）
    + 分支行解析回归（branch_from_body 与 new_meta_review 写读两端契约，#194）。"""
    checks: list[tuple[str, bool]] = []

    def ck(name: str, ok: bool) -> None:
        checks.append((name, ok))

    try:
        validate_spawn_target({"state": "open", "labels": ["T1"]}, 197)
        ck("号段校验：open 工单放行（不抛）", True)
    except SystemExit:
        ck("号段校验：open 工单放行（不抛）", False)
    for name, issue in (
        ("号段校验：PR（pull_request 字段在）拒绝 exit 2",
         {"state": "open", "pull_request": {"url": "http://x/pr/1"}}),
        ("号段校验：closed 工单拒绝 exit 2", {"state": "closed"}),
    ):
        try:
            validate_spawn_target(issue, 126)
            ck(name, False)
        except SystemExit as exc:
            ck(name, exc.code == 2)
    ck("分支行解析回归：正常卡行取真名",
       branch_from_body("分支 `t197-cmd-safety`", 197) == "t197-cmd-safety")
    ck("Windows 工作树路径预算：短根通过、深根创建前拒绝",
       worktree_path_within_budget(Path.home() / "mbw" / "widget-12345678" / "t197-work")
       and not worktree_path_within_budget(Path("C:\\" + "x" * 130)))
    ck("分支行解析回归：占位符残留回退 t197-work（#153/#187 事故形态）",
       branch_from_body("分支 `t<issue号>-meta-review-20260830`", 197) == "t197-work")
    # ---- #208 W2：分支行残留第二形态（日期占位符留在已编号分支里）----
    ck("残留第二形态：`t208-meta-review-YYYYMMDD` 检出（#208 实测卡 L8）",
       branch_residue_line("分支 `t208-meta-review-YYYYMMDD`") is not None)
    ck("残留第二形态：截断后果复现——branch_from_body 静默取 t208-meta-review-（尾横杠）",
       branch_from_body("分支 `t208-meta-review-YYYYMMDD`", 208) == "t208-meta-review-")
    ck("残留第二形态：健康分支/无分支行不误报，尾横杠 token 判残留",
       branch_residue_line("分支 `t208-meta-review-20260830`") is None
       and branch_residue_line("正文无分支行") is None
       and branch_residue_line("分支 `t208-meta-review-`") is not None)
    # ---- #289⑧：峰时停派守卫（窗口与 #284 对齐 13:30-18:00；now 注入离线断言）----
    def _dt289(day: int, h: int, m: int):
        from datetime import datetime, timedelta, timezone
        return datetime(2026, 9, day, h, m, tzinfo=timezone(timedelta(hours=8)))
    ck("峰时判定：日历自证（2026-09-04=周五/09-05=周六，防内联日期错档假绿）",
       _dt289(4, 0, 0).weekday() == 4 and _dt289(5, 0, 0).weekday() == 5)
    ck("峰时判定：Codex 默认全天放行；_in_peak_window 分钟粒度保留",
       not is_peak(_dt289(4, 13, 30))
       and not _in_peak_window(_dt289(4, 13, 29))
       and _in_peak_window(_dt289(4, 13, 30))
       and _in_peak_window(_dt289(4, 17, 59))
       and not _in_peak_window(_dt289(4, 18, 0))
       and not _in_peak_window(_dt289(5, 14, 0)))
    _saved_peak289 = globals()["is_peak"]
    try:
        globals()["is_peak"] = lambda: True
        cmd_spawn(999999, False, None, None, None, None)
        ck("峰时守卫：cmd_spawn 峰时拒派 SystemExit(4)", False)
    except SystemExit as exc:
        ck("峰时守卫：cmd_spawn 峰时拒派 SystemExit(4)（先于 double-spawn/网络守卫，"
           "recover 撞峰=失败不计数不置 running）", exc.code == 4)
    finally:
        globals()["is_peak"] = _saved_peak289
    # ---- #256 W-B：S-审查 只前进守卫持有态上抛（labelHeld 注记的源头）----
    _orig_gitea = globals().get("gitea")

    def fake_gitea_wb(method, path, payload=None):
        if method == "GET" and path.endswith("/labels?limit=100"):
            return [{"name": "S-执行中", "id": 1}, {"name": "S-审查", "id": 2}]
        if method == "GET" and path.endswith("/issues/941"):
            return {"labels": [{"name": "S-审查"}]}  # 审查中单（R2 守卫命中）
        if method == "GET" and path.endswith("/issues/942"):
            return {"labels": [{"name": "S-排队"}]}  # 排队单（正常打标）
        return {}

    try:
        globals()["gitea"] = fake_gitea_wb
        ck("W-B：S-审查 在场打标被持有（返回 True，不 PUT 回拨）",
           _set_state_label(941, "S-执行中") is True)
        ck("W-B：无 S-审查 正常打标（返回 False）",
           _set_state_label(942, "S-执行中") is False)
    finally:
        globals()["gitea"] = _orig_gitea
    # ---- #208 W7：审查日志覆盖前归档 ----
    import tempfile
    tmp_log = Path(tempfile.mkdtemp(prefix="mb-spawn-selftest-arch-")) / "review-session.log"
    try:
        tmp_log.write_text("首审日志（死亡无产出）", encoding="utf-8")
        arch = _archive_old_review_log(tmp_log)
        ck("审查日志归档：存在 → 时间戳改名、原位清空",
           arch is not None and arch.is_file() and "review-session-" in arch.name
           and not tmp_log.exists())
        ck("审查日志归档：无日志 → None（零噪音）",
           _archive_old_review_log(tmp_log) is None)
    finally:
        import shutil
        shutil.rmtree(tmp_log.parent, ignore_errors=True)
    # ---- #220：E4 日配额拦截解除——满额恒放行+观测计数（协调人 2026-08-31 令）----
    global REVIEW_QUOTA_FILE
    qfile = Path(tempfile.mkdtemp(prefix="mb-spawn-selftest-q-")) / "rq.json"
    qfile.write_text(json.dumps({"date": time.strftime("%Y-%m-%d"), "count": 4,
                                 "tickets": ["207", "208", "211", "214"]},
                                ensure_ascii=False), encoding="utf-8")
    orig_qf = REVIEW_QUOTA_FILE
    REVIEW_QUOTA_FILE = qfile
    try:
        over = _review_quota_consume(215)  # 满额(4/4)后新单 → 仍放行（旧口径返回 False）
        over_state = json.loads(qfile.read_text(encoding="utf-8"))
        again = _review_quota_consume(215)  # 同单重入 → 免计
        again_state = json.loads(qfile.read_text(encoding="utf-8"))
    finally:
        REVIEW_QUOTA_FILE = orig_qf
        shutil.rmtree(qfile.parent, ignore_errors=True)
    ck("E4 拦截解除：满额第 5 单恒放行且观测计数 +1（#220）",
       over and over_state.get("count") == 5 and "215" in (over_state.get("tickets") or []))
    ck("E4 按单计：同单重入免计（count/tickets 均不变，#220 观测口径）",
       again and again_state.get("count") == 5
       and again_state.get("tickets") == over_state.get("tickets"))
    # ---- #325：双泳道池册（REWORK-1：双泳道皆三池轮流，双游标独立）+ 三级名册 + opencodego/
    # DeepSeek 退场归档 + 防死循环三保证（离线注入：游标文件与额度态全打桩，不触真账本/真游标）----
    import contextlib
    import io
    global PROVIDER_STATE
    orig_provider_state = PROVIDER_STATE
    orig_state_of = quota_state.state_of
    tmp_cursor = Path(tempfile.mkdtemp(prefix="mb-spawn-selftest-pool-")) / "cursor.json"
    fake_v2 = {p: {"options": {"apiKey": "selftest-key", "baseURL": "http://selftest.invalid"}}
               for p in PROVIDER_POOL}
    try:
        PROVIDER_STATE = tmp_cursor
        quota_state.state_of = lambda pool: "ok"
        ck("三级序名册：GLM_POOLS=[coding-plan, Team1(346fcdfd), bigmodel]，"
           "opencodego/10bc6b0d/d236/b7f5 全部退册（#301 增补 C）",
           PROVIDER_POOL == ["bigmodel-coding-plan",
                             "346fcdfd-6023-4211-91fe-a2e5a6a5cdcb", "bigmodel"]
           and quota_state.OC_ARCHIVED_KEY not in PROVIDER_POOL
           and quota_state.TEAM1_ARCHIVED_KEY not in PROVIDER_POOL
           and quota_state.TEAM2_ARCHIVED_KEY not in PROVIDER_POOL)
        ck("双泳道名册（#325 REWORK-1）：LANE_53=LANE_FLASH=GLM_POOLS 三池轮流、"
           "LANE_FLASH_LASTRESORT 常量已删（兜底语义被吸收）；重置窗口/展示名三主力齐"
           "（#301 增补 D/E）",
           quota_state.LANE_53 == PROVIDER_POOL
           and quota_state.LANE_FLASH == ["346fcdfd-6023-4211-91fe-a2e5a6a5cdcb",
                                          "bigmodel", "bigmodel-coding-plan"]
           and set(quota_state.LANE_FLASH) <= set(quota_state.GLM_POOLS)
           and not hasattr(quota_state, "LANE_FLASH_LASTRESORT")
           and quota_state.POOL_RESET_WINDOWS == {
               "bigmodel-coding-plan": "周一 11:30",
               "346fcdfd-6023-4211-91fe-a2e5a6a5cdcb": "周二 20:30", "bigmodel": "周二 20:30"}
           and quota_state.POOL_DISPLAY["bigmodel-coding-plan"] == "BM-Max（个人）"
           and quota_state.POOL_DISPLAY["346fcdfd-6023-4211-91fe-a2e5a6a5cdcb"] == "Team1"
           and quota_state.POOL_DISPLAY["bigmodel"] == "BM-API"
           and "重置 周二 20:30" in quota_state.pool_tooltip("bigmodel")
           and "按月团队席位" in quota_state.POOL_LABELS["bigmodel"])
        ck("退场归档：DEEPSEEK_*/模型映射表/窗口提醒常量已清理，opencodego UUID→归档键"
           "别名保留历史账本可读（#301 增补 B，同 #270 TEAM 先例）",
           not any(n in globals() for n in ("DEEPSEEK_FALLBACK", "DEEPSEEK_PROVIDER",
                                            "DEEPSEEK_MODEL", "DEEPSEEK_BASE_URL",
                                            "OPENCODEGO_MODEL_MAP", "opencodego_request_model"))
           and not hasattr(quota_state, "DEEPSEEK_KEY")
           and not hasattr(quota_state, "opencodego_window_note")
           and not hasattr(quota_state, "OPENCODEGO_EXPIRES")
           and quota_state.canon("10bc6b0d-1df8-4a34-8bf5-2a4e60194c39")
           == quota_state.OC_ARCHIVED_KEY
           and quota_state.canon("opencodego") == quota_state.OC_ARCHIVED_KEY
           and quota_state.entry({quota_state.OC_ARCHIVED_KEY: {"state": "ok"}},
                                 "opencodego")["state"] == "ok"
           and "已退场归档" in quota_state.POOL_LABELS[quota_state.OC_ARCHIVED_KEY])
        ck("归档语义：team1/Team2 旧键 canon→原 UUID，entry() 对旧账本条目兼容不炸",
           quota_state.canon("team1") == quota_state.TEAM1_ARCHIVED_KEY
           and quota_state.canon("Team2") == quota_state.TEAM2_ARCHIVED_KEY
           and quota_state.entry({quota_state.TEAM1_ARCHIVED_KEY:
                                  {"state": "depleted", "consec_429": 2}}, "team1")
           ["state"] == "depleted"
           and quota_state.entry({quota_state.TEAM2_ARCHIVED_KEY: {"state": "unknown"}},
                                 "Team2")["state"] == "unknown"
           and quota_state.entry({}, "team1")["state"] == "unknown")
        # ---- #246：unstable（端点异常）池派单自动避开——fail-closed 回归锚点 ----
        quota_state.state_of = lambda pool: ("unstable" if pool == "bigmodel-coding-plan" else "ok")
        tmp_cursor.write_text(json.dumps({"next_idx": 0}), encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            unst_pool, unst_fb = resolve_provider(fake_v2)
        ck("unstable 避开：游标指向 coding-plan+端点异常在册 → 返回他池+跳过行带 probe verdict（#246）",
           unst_pool == PROVIDER_POOL[1] and unst_fb is False
           and "端点异常（quota-state unstable" in buf.getvalue()
           and "半窗探测恢复后自动回队" in buf.getvalue())
        # 防死循环保证①（协调人红线，增补 B 三级形态）：三级全坏 → 单遍后 ⛔ 清晰报错
        # SystemExit(2) 拒派——不回环不吊死，每池恰命中一次（跳过行数=池数，无重复），游标未动
        quota_state.state_of = lambda pool: "depleted"
        tmp_cursor.write_text(json.dumps({"next_idx": 0}), encoding="utf-8")
        buf = io.StringIO()
        exited301 = None
        try:
            with contextlib.redirect_stdout(buf):
                resolve_provider(fake_v2)
        except SystemExit as exc:
            exited301 = exc.code
        dead_log = buf.getvalue()
        # #325 REWORK-1：Flash 泳道三池全坏同口径拒派（兜底删除后无第二终态）
        exited_flash = None
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                resolve_provider(fake_v2, lane="flash")
        except SystemExit as exc:
            exited_flash = exc.code
        ck("防死循环①：三级全坏 → 单遍后 ⛔ 报错退出 SystemExit(2)，不回环不吊死（增补 B；"
           "53/Flash 双泳道同口径）——每池恰跳过一次、跳过行数=池数、两泳道游标均未动",
           exited301 == 2 and exited_flash == 2
           and sum(1 for ln in dead_log.splitlines() if ln.startswith("[provider] 跳过"))
           == len(PROVIDER_POOL)
           and all(dead_log.count(f"跳过 {p}：") == 1 for p in PROVIDER_POOL)
           and "全部 GLM 池单遍走尽" in dead_log
           and _load_flash_next() == 0 and _load_lane_next("lane53_next") == 0)
        # 轮换实锤（#325 核心断言，替代增补 D「固定首选序恒落首选」旧锚点）：
        # healthy 下连派 3 次 → 三家各一；第 4 次回绕首选（lane53_next 游标轮转闭环）
        quota_state.state_of = lambda pool: "ok"
        tmp_cursor.write_text(json.dumps({"lane53_next": 0}), encoding="utf-8")
        seq53 = []
        for _ in range(4):
            with contextlib.redirect_stdout(io.StringIO()):
                seq53.append(resolve_provider(fake_v2)[0])
        ck("53 轮换（#325 核心断言）：healthy 连派 4 次 → 三家各一严格轮转、第 4 次回绕首选"
           "（lane53_next 逐次前进、flash_next 不受扰）",
           seq53 == quota_state.LANE_53 + quota_state.LANE_53[:1]
           and len(set(seq53[:3])) == 3
           and _load_lane_next("lane53_next") == 1 and _load_flash_next() == 0)
        # A 坏跳 B：coding-plan 耗尽 → 次位 Team1 接住（互为 fallback）
        quota_state.state_of = lambda pool: ("depleted" if pool == "bigmodel-coding-plan" else "ok")
        tmp_cursor.write_text(json.dumps({"next_idx": 0}), encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            ab_pool, ab_fb = resolve_provider(fake_v2)
        ck("A 坏跳 B：coding-plan 耗尽 → 跳过行落日志、次位 Team1 接住（#301 三级序顺延）",
           ab_pool == PROVIDER_POOL[1] and ab_fb is False
           and "跳过 bigmodel-coding-plan：额度耗尽" in buf.getvalue())
        # 缺位跳过落 API（增补 B「无则跳过不留死位」；#325 轮换语义=从游标位单遍顺延）：
        # 首选 depleted+Team1 缺 config 条目 → 顺延 bigmodel 接住
        quota_state.state_of = lambda pool: ("depleted" if pool == "bigmodel-coding-plan" else "ok")
        fake_v2_paid = {"builtin:bigmodel-coding-plan": fake_v2["bigmodel-coding-plan"],
                        "builtin:bigmodel": fake_v2["bigmodel"]}   # Team1 缺位=config 无条目形态
        tmp_cursor.write_text(json.dumps({"lane53_next": 0}), encoding="utf-8")   # 从首选起扫
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            paid_pool, paid_fb = resolve_provider(fake_v2_paid)
        ck("缺位跳过落 API：首选 depleted+Team1 config 无条目 → 5.3 泳道顺延 bigmodel 接住"
           "（非降级路径）",
           paid_pool == "bigmodel" and paid_fb is False
           and buf.getvalue().count("[provider] 跳过") == 2
           and "跳过 346fcdfd-6023-4211-91fe-a2e5a6a5cdcb：v2 config 无 apiKey/baseURL"
           in buf.getvalue())
        # enabled=false 如实跳过（#301 pool_disabled 只读判定）：Team1 被客户端禁用 → API 接住
        fake_v2_dis = dict(fake_v2)
        fake_v2_dis["346fcdfd-6023-4211-91fe-a2e5a6a5cdcb"] = {
            "enabled": False,
            "options": {"apiKey": "selftest-key", "baseURL": "http://selftest.invalid"}}
        ck("enabled 判定：enabled=false 池 pool_opts 拒绝（有 key 也不用）、pool_disabled 如实为真；"
           "无字段池（coding-plan）不受累",
           quota_state.pool_opts("346fcdfd-6023-4211-91fe-a2e5a6a5cdcb", fake_v2_dis) is None
           and quota_state.pool_disabled("346fcdfd-6023-4211-91fe-a2e5a6a5cdcb", fake_v2_dis) is True
           and quota_state.pool_disabled("bigmodel-coding-plan", fake_v2_dis) is False
           and quota_state.pool_opts("bigmodel-coding-plan", fake_v2_dis) is not None)
        quota_state.state_of = lambda pool: ("depleted" if pool == "bigmodel-coding-plan" else "ok")
        tmp_cursor.write_text(json.dumps({"lane53_next": 0}), encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            dis_pool, dis_fb = resolve_provider(fake_v2_dis)
        ck("禁用池跳过：首选 depleted+Team1 enabled=false → 登记禁用行并顺延 bigmodel 接住",
           dis_pool == "bigmodel" and dis_fb is False
           and "v2 config 已禁用" in buf.getvalue())
        # exclude 机制回归（#191 C-REWORK2 语义沿泳道延续）
        tmp_cursor.write_text(json.dumps({"lane53_next": 0}), encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            ex_pool, ex_fb = resolve_provider(fake_v2, exclude={"bigmodel-coding-plan"})
        ck("exclude 生效：53 泳道首选被调用方排除 → 返回 Team1，日志含跳过行",
           ex_pool == PROVIDER_POOL[1] and ex_fb is False
           and "跳过 bigmodel-coding-plan：调用方排除" in buf.getvalue())
        # ---- 增补 D Flash 泳道→#325 REWORK-1 三池轮流：独立游标+全池入换 ----
        quota_state.state_of = lambda pool: "ok"
        tmp_cursor.write_text(json.dumps({"flash_next": 0}), encoding="utf-8")
        seq_flash = []
        for _ in range(4):
            with contextlib.redirect_stdout(io.StringIO()):
                p_f, fb_f = resolve_provider(fake_v2, lane="flash")
            seq_flash.append(p_f)
        ck("Flash 轮换（#325 REWORK-1 核心断言）：healthy 连派 4 次 → Team1→API→CP 三家各一"
           "严格轮流、第 4 次回绕 Team1，分布三池齐，游标逐次前进",
           seq_flash == quota_state.LANE_FLASH + quota_state.LANE_FLASH[:1]
           and len(set(seq_flash[:3])) == 3 and fb_f is False
           and _load_flash_next() == 1)
        ck("_lane_for：GLM-5.3-Flash→flash（大小写不敏感）、GLM-5.3→53（增补 D 分流单源）",
           _lane_for("GLM-5.3-Flash") == "flash" and _lane_for("glm-5.3-flash") == "flash"
           and _lane_for("GLM-5.3") == "53" and _lane_for(None) == "53")
        # Flash 单坏：API depleted → 游标位跳过顺延 CP、再落 Team1（无死锁无跳空）；
        # 恢复后游标扫到 API 位即回队
        quota_state.state_of = lambda pool: ("depleted" if pool == "bigmodel" else "ok")
        tmp_cursor.write_text(json.dumps({"flash_next": 1}), encoding="utf-8")   # 下次先试 API 位
        one_bad = []
        for _ in range(2):
            with contextlib.redirect_stdout(io.StringIO()):
                one_bad.append(resolve_provider(fake_v2, lane="flash")[0])
        quota_state.state_of = lambda pool: "ok"   # bigmodel 恢复
        with contextlib.redirect_stdout(io.StringIO()):
            rec_pool = resolve_provider(fake_v2, lane="flash")[0]
        ck("Flash 单坏：API 耗尽 → 顺延 CP→Team1 接住（跳过不推游标语义保持轮转完整）；"
           "恢复后下一派即轮到 API（游标记位恢复回队）",
           one_bad == ["bigmodel-coding-plan",
                       "346fcdfd-6023-4211-91fe-a2e5a6a5cdcb"] and rec_pool == "bigmodel")
        # coding-plan depleted 桩（原「双坏落 CP 兜底」锚点改写，REWORK-1）：CP 在册耗尽
        # → Flash 在余两家间轮流不断档；恢复后游标扫到 CP 位即回队（无降级路径，恒 False）
        quota_state.state_of = lambda pool: ("depleted" if pool == "bigmodel-coding-plan" else "ok")
        tmp_cursor.write_text(json.dumps({"flash_next": 2}), encoding="utf-8")   # 下次先试 CP 位
        cp_bad = []
        for _ in range(4):
            with contextlib.redirect_stdout(io.StringIO()):
                cp_bad.append(resolve_provider(fake_v2, lane="flash"))
        quota_state.state_of = lambda pool: "ok"   # coding-plan 恢复
        with contextlib.redirect_stdout(io.StringIO()):
            rec_cp_a = resolve_provider(fake_v2, lane="flash")[0]
        with contextlib.redirect_stdout(io.StringIO()):
            rec_cp_b, rec_cp_fb = resolve_provider(fake_v2, lane="flash")
        ck("Flash CP 坏（#325 REWORK-1）：coding-plan 耗尽 → 余两家 Team1↔API 严格轮流不断档"
           "（4 派零 CP、无死锁无跳空），恢复后游标扫到 CP 位即回队；降级位恒 False",
           cp_bad == [("346fcdfd-6023-4211-91fe-a2e5a6a5cdcb", False),
                      ("bigmodel", False)] * 2
           and rec_cp_a == "bigmodel-coding-plan"
           and rec_cp_b == "346fcdfd-6023-4211-91fe-a2e5a6a5cdcb"
           and rec_cp_fb is False)
        # Flash 游标持久化：跨进程（新读文件）语义——选定后 flash_next 落盘
        quota_state.state_of = lambda pool: "ok"
        tmp_cursor.write_text(json.dumps({"flash_next": 1, "next_idx": 280}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            first_f = resolve_provider(fake_v2, lane="flash")[0]
        persisted = json.loads(tmp_cursor.read_text(encoding="utf-8"))
        with contextlib.redirect_stdout(io.StringIO()):
            second_f = resolve_provider(fake_v2, lane="flash")[0]
        ck("Flash 游标持久化：flash_next 原子落盘（旧 next_idx 键兼容保留），跨调用读回按位轮转",
           first_f == "bigmodel" and persisted.get("flash_next") == 2
           and persisted.get("next_idx") == 280
           and second_f == "bigmodel-coding-plan")
        # ---- #325 53 泳道轮换补充锚点：中池坏轮流/两泳道游标独立/lane53_next 持久化 ----
        # 中池（Team1）depleted 桩 → 在余两家间轮流不断档；恢复后自然回队（无死锁无跳空）
        quota_state.state_of = lambda pool: ("depleted" if pool == PROVIDER_POOL[1] else "ok")
        tmp_cursor.write_text(json.dumps({"lane53_next": 0}), encoding="utf-8")
        mid_bad = []
        for _ in range(4):
            with contextlib.redirect_stdout(io.StringIO()):
                mid_bad.append(resolve_provider(fake_v2)[0])
        quota_state.state_of = lambda pool: "ok"   # Team1 恢复
        with contextlib.redirect_stdout(io.StringIO()):
            rec_a = resolve_provider(fake_v2)[0]
        with contextlib.redirect_stdout(io.StringIO()):
            rec_b = resolve_provider(fake_v2)[0]
        ck("53 中池坏（#325）：Team1 耗尽 → 余两家 CP↔BM 严格轮流（4 派无死锁无跳空、分布 2/2），"
           "恢复后游标扫到 Team1 位即回队",
           mid_bad == ["bigmodel-coding-plan", "bigmodel"] * 2
           and mid_bad.count("bigmodel-coding-plan") == 2 and mid_bad.count("bigmodel") == 2
           and rec_a == "bigmodel-coding-plan" and rec_b == PROVIDER_POOL[1])
        # 两泳道游标独立回归（#325）：交叉派单各走各序，互不互扰（53 取池不推 flash 游标）
        quota_state.state_of = lambda pool: "ok"
        tmp_cursor.write_text(json.dumps({"lane53_next": 0, "flash_next": 0}), encoding="utf-8")
        inter = []
        for _ in range(2):
            with contextlib.redirect_stdout(io.StringIO()):
                inter.append(resolve_provider(fake_v2)[0])                 # 53 泳道
            with contextlib.redirect_stdout(io.StringIO()):
                inter.append(resolve_provider(fake_v2, lane="flash")[0])   # Flash 泳道
        ck("游标独立回归（#325）：53/Flash 交叉派单各走各序（53=CP→T1、Flash=T1→BM 各按自己"
           "游标前进），两游标终值互不污染",
           inter == ["bigmodel-coding-plan", "346fcdfd-6023-4211-91fe-a2e5a6a5cdcb",
                     "346fcdfd-6023-4211-91fe-a2e5a6a5cdcb", "bigmodel"]
           and _load_lane_next("lane53_next") == 2 and _load_flash_next() == 2)
        # lane53_next 持久化：跨进程（新读文件）语义——选定后 lane53_next 原子落盘
        quota_state.state_of = lambda pool: "ok"
        tmp_cursor.write_text(json.dumps({"lane53_next": 2, "next_idx": 280}), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            first53 = resolve_provider(fake_v2)[0]
        persisted53 = json.loads(tmp_cursor.read_text(encoding="utf-8"))
        with contextlib.redirect_stdout(io.StringIO()):
            second53 = resolve_provider(fake_v2)[0]
        ck("53 游标持久化（#325）：lane53_next 原子落盘（与 flash_next 同存储位，旧 next_idx "
           "键兼容保留），跨调用读回按位轮转",
           first53 == "bigmodel" and persisted53.get("lane53_next") == 0
           and persisted53.get("next_idx") == 280
           and second53 == "bigmodel-coding-plan")
    finally:
        PROVIDER_STATE = orig_provider_state
        quota_state.state_of = orig_state_of
        shutil.rmtree(tmp_cursor.parent, ignore_errors=True)
    # ---- #226：latest_receipt 回执形态判据——调度席散文提及回执不误中（#215 实证序列复现）----
    seq215 = [
        {"id": 13254, "body": "## 工单 #215 交付回执（元复盘 patrol-20260831）\n\n"
                              "**结论一句话**：本窗守卫检测零误报零回归，但审查响应链断裂……"},
        {"id": 13262, "body": "### 巡检预检（自动）\n\n工单 #215 · 分支 `t215-meta-review-20260831` · "
                              "机械项自动化（#130 B 节）……"},
        {"id": 13265, "body": "### T3 预审顺延登记（调度席 2026-08-31，E4 池保护）\n\n"
                              "交付回执+预检已收（机械项全绿，链级=全链：动守卫/precheck 路径、"
                              "diff 369 行>300）。\n\n**全链审日配额 4/4 已满**……"},
    ]
    ck("latest_receipt #215 复现单：顺延登记散文不误中，真回执 13254 胜出（#226）",
       (latest_receipt(seq215) or {}).get("id") == 13254)
    ck("latest_receipt 反例：调度席散文含「交付回执」无标题行形态 → 宁漏不误（#226）",
       latest_receipt([{"id": 1, "body": "### T3 预审顺延登记\n\n交付回执+预检已收（机械项全绿）。"}]) is None)
    ck("latest_receipt 形态：REWORK 回执标题命中（返工重交付可识别，#226）",
       (latest_receipt([{"id": 2, "body": "## 工单 #226 REWORK 回执\n三件套"}]) or {}).get("id") == 2)
    ck("latest_receipt 回归：普通汇报（无标题行无回执）仍 None（#195 A1）",
       latest_receipt([{"id": 1, "body": "普通进展汇报"}]) is None)
    # ---- #271：早期死亡自动重试（防风暴六护栏）——验收五场景+护栏锚点 ----
    # 离线零触网：时钟/休眠/存活/评论/git/派单全打桩，账本文件重定向临时目录，零真派零真等。
    tmp271 = Path(tempfile.mkdtemp(prefix="mb-spawn-selftest-rw-"))
    global RUNS, RETRY_LOG, DEATH_RING, BREAKER_FILE, _NOW, _SLEEP
    global _watch_pid_alive, _comment_meta, _has_new_commits, _launch_retry
    global _delivered_exit
    orig271 = {n: globals()[n] for n in ("RUNS", "RETRY_LOG", "DEATH_RING", "BREAKER_FILE",
                                         "_NOW", "_SLEEP", "_watch_pid_alive", "_comment_meta",
                                         "_has_new_commits", "_launch_retry", "cmd_spawn", "gitea",
                                         "_delivered_exit")}
    orig_state271 = quota_state.state_of
    clock = {"t": 1_800_000_000.0}
    launches: list[int] = []
    sleeps: list[float] = []
    alive271 = [False]           # 监视用存活三态桩（False=确认死）
    commit271: list[bool | str] = [False]
    meta271: list[tuple[int, int]] = []

    def fake_now271() -> float:
        return clock["t"]

    def fake_sleep271(secs: float) -> None:
        sleeps.append(secs)
        clock["t"] += secs

    def fake_alive271(pid, started_at=None) -> bool:
        return alive271[0]

    def fake_meta271(num: int) -> tuple[int, int]:
        return meta271.pop(0)  # 首调=基线，次调=死亡时刻

    def fake_commits271(workdir, base_head):
        return commit271[0]

    def fake_launch271(num: int) -> bool:
        launches.append(num)
        return True

    def ledger271() -> list[str]:
        return RETRY_LOG.read_text(encoding="utf-8").splitlines() if RETRY_LOG.exists() else []

    def reset271() -> None:
        for f in (DEATH_RING, BREAKER_FILE):
            f.unlink(missing_ok=True)

    def run_watch271(num: int, entry: dict, rework: bool = False,
                     provider: str = "bigmodel-coding-plan") -> None:
        RUNS.write_text(json.dumps({str(num): dict(entry)}, ensure_ascii=False),
                        encoding="utf-8")
        cmd_retry_watch(num, 0, _ts_now(clock["t"]), provider, str(tmp271 / "wt"),
                        "a" * 40, rework)

    try:
        RUNS = tmp271 / "runs.json"
        RETRY_LOG = tmp271 / "spawn-retry.log"
        DEATH_RING = tmp271 / "spawn-death-ring.json"
        BREAKER_FILE = tmp271 / "spawn-breaker.json"
        _NOW = fake_now271
        _SLEEP = fake_sleep271
        _watch_pid_alive = fake_alive271
        _comment_meta = fake_meta271
        _has_new_commits = fake_commits271
        _launch_retry = fake_launch271
        deliver271 = [False]  # #351 M-A 桩：False=非交付死亡（既有场景全保持）

        def fake_delivered271(num, baseline, entry, **k):
            return deliver271[0]
        _delivered_exit = fake_delivered271
        globals()["gitea"] = lambda m, p: []  # #509 M-3 缺省零评论桩：既有场景拉起前零回执
        # → 绝对口径守卫不触发、行为不变（真触网桩会读到真 #271 单的在册回执致全场景误判）
        quota_state.state_of = lambda pool: "ok"
        ck("#271 常量锚点：<5min窗/退避≥60s/单票≤1/合计拉起≤3/熔断10min×3席×30min",
           EARLY_DEATH_SECS == 300 and RETRY_BACKOFF_SECS >= 60 and AUTO_RETRY_CAP == 1
           and LIFETIME_SPAWN_CAP == 3 and BREAKER_WINDOW_SECS == 600
           and BREAKER_THRESHOLD == 3 and BREAKER_COOLDOWN_SECS == 1800)
        # 验收① 早期死→自动重试 1 次：零产物+池健康+无熔断 → 退避 60s → 重派恰 1 次
        alive271[0] = False
        commit271[0] = False
        meta271[:] = [(0, 0), (0, 0)]
        reset271()
        n0 = len(ledger271())
        run_watch271(271, {"status": "running", "autoRetries": 0, "recoveries": 0})
        ck("#271 验收①早期死：恰重试 1 次 + 退避恰为 RETRY_BACKOFF_SECS(≥60s)",
           launches == [271] and len(sleeps) == 1 and sleeps[0] >= RETRY_BACKOFF_SECS)
        new = ledger271()[n0:]
        ck("#271 验收①RETRY 账行：一行账含 工单/RETRY/原因/池/第几次（护栏6格式）",
           len(new) == 1 and "#271" in new[0] and "RETRY" in new[0] and "reason=" in new[0]
           and "pool=bigmodel-coding-plan" in new[0] and "attempt=1/1" in new[0])
        # 验收上限簇：单票 ≤1 / 全生命周期 ≤3（unit 直调决策单源）
        reset271()
        act, rsn, att = _retry_decision(271, {"autoRetries": 1, "recoveries": 0},
                                        False, False, "bigmodel-coding-plan")
        ck("#271 护栏1：已自动重试 1 次 → 拒绝 retry-cap（单票≤1，attempt=2/1）",
           act == "refuse" and "retry-cap" in rsn and att == 2)
        act, rsn, _ = _retry_decision(271, {"autoRetries": 0, "recoveries": 2},
                                      False, False, "bigmodel-coding-plan")
        ck("#271 护栏1：patrol 已 recover 2 次（合计拉起 3 已满）→ 拒绝 lifetime-cap",
           act == "refuse" and "lifetime-cap" in rsn)
        act, rsn, att = _retry_decision(271, {"autoRetries": 1, "recoveries": 1},
                                        False, False, "bigmodel-coding-plan")
        ck("#271 护栏1：retry1+recover1（合计拉起 3 已满）→ 拒绝（拒绝序：单票上限先判）",
           act == "refuse" and "retry-cap" in rsn and att == 2)
        act, rsn, att = _retry_decision(271, {"autoRetries": 0, "recoveries": 0},
                                        False, False, "bigmodel-coding-plan")
        ck("#271 决策放行口径：全护栏绿 → (retry, attempt=1)",
           act == "retry" and rsn == "early-death-zero-artifact" and att == 1)
        # 验收② 带产物死→不重试（提交/评论/不可判定 三形态）
        launches.clear()
        sleeps.clear()
        meta271[:] = [(0, 0), (0, 0)]
        reset271()
        commit271[0] = True
        n0 = len(ledger271())
        run_watch271(272, {"status": "running", "autoRetries": 0, "recoveries": 0})
        ck("#271 验收②带产物死（有提交/push）→ 拒绝不重试零派单",
           launches == [] and "has-artifacts" in "".join(ledger271()[n0:]))
        commit271[0] = False
        meta271[:] = [(0, 0), (1, 99)]
        reset271()
        n0 = len(ledger271())
        run_watch271(272, {"status": "running", "autoRetries": 0, "recoveries": 0})
        ck("#271 验收②带产物死（issue 有新评论）→ 拒绝（评论基线检测生效）",
           launches == [] and "has-artifacts" in "".join(ledger271()[n0:]))
        meta271[:] = [(0, 0), (0, 0)]
        commit271[0] = "unknown"
        reset271()
        n0 = len(ledger271())
        run_watch271(272, {"status": "running", "autoRetries": 0, "recoveries": 0})
        ck("#271 产物不可判定（git/评论查询失败）→ fail-safe 拒绝不冒进",
           launches == [] and "artifact-unknown" in "".join(ledger271()[n0:]))
        commit271[0] = False
        # 验收②死因池 unstable/depleted → 不自动重试（护栏2，留 patrol recover 换池）
        meta271[:] = [(0, 0), (0, 0)]
        quota_state.state_of = lambda pool: "unstable"
        reset271()
        n0 = len(ledger271())
        run_watch271(273, {"status": "running", "autoRetries": 0, "recoveries": 0})
        ck("#271 验收②死因池 unstable → 拒绝（防同池连撞）",
           launches == [] and "pool-unstable" in "".join(ledger271()[n0:]))
        quota_state.state_of = lambda pool: "depleted"
        act, rsn, _ = _retry_decision(273, {"autoRetries": 0, "recoveries": 0},
                                      False, False, "bigmodel-coding-plan")
        ck("#271 护栏2：死因池 depleted → 同口径拒绝",
           act == "refuse" and "pool-depleted" in rsn)
        quota_state.state_of = lambda pool: "ok"
        # 验收②审查席→永不自动重试（护栏5；结构性保证：cmd_review 不挂监视进程）
        meta271[:] = [(0, 0), (0, 0)]
        reset271()
        n0 = len(ledger271())
        run_watch271(274, {"kind": "t3-review", "status": "running"})
        ck("#271 验收②审查席（t3-review）→ 永不自动重试",
           launches == [] and "review-seat" in "".join(ledger271()[n0:]))
        # rework 续跑会话（patrol recover 产物）不入自动重试 + 已交付不重试
        meta271[:] = [(0, 0), (0, 0)]
        reset271()
        n0 = len(ledger271())
        run_watch271(275, {"status": "running"}, rework=True)
        ck("#271 rework 续跑会话死亡 → 拒绝（归 patrol recover，防丢审查反馈链）",
           launches == [] and "rework-session" in "".join(ledger271()[n0:]))
        act, rsn, _ = _retry_decision(276, {"turnStatus": "done"}, False, False, "bigmodel-coding-plan")
        ck("#271 turnStatus=done（正常交付）→ 拒绝，不把交付当死亡",
           act == "refuse" and "delivered" in rsn)
        # ---- #351 M-A：交付退出不入环（watch 集成 + 判定单源单元） ----
        # 集成：env 通道交付退出（#320 12:50:51 实证形态：回执已贴、进程窗内退出）
        meta271[:] = [(0, 0), (1, 15312)]
        reset271()
        deliver271[0] = True  # 交付退出桩
        n0 = len(ledger271())
        run_watch271(320, {"status": "running", "autoRetries": 0, "recoveries": 0})
        ck("#351 M-A 验收①交付退出不入环：环零事件+has-artifacts 拒绝+零派单",
           not DEATH_RING.exists() and launches == []
           and "has-artifacts" in "".join(ledger271()[n0:]))
        # 对照：非交付死亡照旧入环（豁免只限交付退出，熔断防线不削弱）
        deliver271[0] = False
        meta271[:] = [(0, 0), (1, 15312)]
        reset271()
        n0 = len(ledger271())
        run_watch271(320, {"status": "running", "autoRetries": 0, "recoveries": 0})
        ck("#351 M-A 对照：非交付死亡照旧入环（窗内计数=1）",
           _ring_count() == 1 and "has-artifacts" in "".join(ledger271()[n0:]))
        # 单元：判定单源（fetch 注入；turnStatus 直判/基线过滤/散文不误中/失败保守）
        rx351 = orig271["_delivered_exit"]
        ck("#351 M-A 判定：turnStatus=done 直判交付（不取数）",
           rx351(320, None, {"turnStatus": "done"}) is True)
        ck("#351 M-A 判定：基线后新增回执（id>基线）→ 交付",
           rx351(320, (0, 0), {}, fetch=lambda n: [
               {"id": 15246, "body": "【调度席纠违留痕】12:03 手动 spawn 误占第 4 产品席"},
               {"id": 15312, "body": "## 工单 #320 REWORK 回执\n四修全落"}]) is True)
        ck("#351 M-A 判定：基线后仅调度席散文（非回执形态）→ 按死亡",
           rx351(320, (0, 0), {}, fetch=lambda n: [
               {"id": 15304, "body": "【调度席严重缺陷登记 · REWORK-2 排队】单位分裂"}]) is False)
        ck("#351 M-A 判定：旧回执（id≤基线=前轮遗留）被过滤 → 按死亡",
           rx351(320, (3, 15299), {}, fetch=lambda n: []) is False)
        def _boom351(n):
            raise OSError("net down")
        ck("#351 M-A 判定：取数失败 → 按死亡（保守宁熔断不漏报）",
           rx351(320, (0, 0), {}, fetch=_boom351) is False)
        ck("#351 M-A 判定：基线缺失（监视起时查询失败）→ 按死亡",
           rx351(320, None, {}) is False)
        # ---- #509 M-3：误派（拉起前回执已在）→ 不入环+拒绝重试（绝对口径守卫） ----
        # 单元：判定单源（fetch 注入；末条回执形态/散文不误中/失败保守）
        ck("#509 M-3 判定：末条=回执形态 → 已交付（绝对口径）",
           _delivered_before_spawn(
               509, fetch=lambda n: [{"id": 9, "body": "## 工单 #509 交付回执\n三件套"}])
           is True)
        ck("#509 M-3 判定：末条=散文（非标题形态）→ 未交付不误中",
           _delivered_before_spawn(509, fetch=lambda n: [
               {"id": 9, "body": "【调度席登记】散文含交付回执字样但非标题行"}]) is False)
        ck("#509 M-3 判定：取数失败 → 按未交付（保守不阻断既有路径）",
           _delivered_before_spawn(509, fetch=_boom351) is False)
        # 集成：误派早死 → 死亡不入环（不占熔断）+拒绝重试+台账留痕
        _sv509g = globals()["gitea"]
        try:
            globals()["gitea"] = lambda m, p: [
                {"id": 9, "body": "## 工单 #509 交付回执\n三件套"},
                {"id": 8, "body": "进展汇报"}]
            deliver271[0] = False  # 增量判定失明形态（基线已含回执，#491 17:52 同型）
            meta271[:] = [(5, 9), (5, 9)]
            launches.clear()
            sleeps.clear()
            reset271()
            n0 = len(ledger271())
            run_watch271(509, {"status": "running", "autoRetries": 0, "recoveries": 0})
            led509 = "".join(ledger271()[n0:])
            ck("#509 M-3 误派早死：不入环+零重派+台账 REFUSE already-delivered",
               not DEATH_RING.exists() and launches == []
               and "already-delivered" in led509 and "REFUSE" in led509)
            # 对照：拉起前无回执 → 既有路径不变（非交付死亡照旧入环走六护栏重派）
            globals()["gitea"] = lambda m, p: [{"id": 8, "body": "进展汇报，还在干"}]
            meta271[:] = [(5, 9), (5, 9)]
            reset271()
            n0 = len(ledger271())
            run_watch271(510, {"status": "running", "autoRetries": 0, "recoveries": 0})
            ck("#509 M-3 对照：拉起前无回执 → 既有路径照旧（入环+重派）",
               _ring_count() == 1 and launches == [510])
        finally:
            globals()["gitea"] = _sv509g
            deliver271[0] = False
            launches.clear()  # 对照场景重派留痕会污染下游 launches==[] 断言
            sleeps.clear()
        # 验收②熔断窗→全静默+报警：先测在效标记拦截，再测第 3 席死亡当场触发
        meta271[:] = [(0, 0), (0, 0)]
        reset271()
        BREAKER_FILE.write_text(json.dumps({"until_ep": clock["t"] + 600},
                                           ensure_ascii=False), encoding="utf-8")
        n0 = len(ledger271())
        run_watch271(277, {"status": "running"})
        led = "".join(ledger271()[n0:])
        ck("#271 验收②熔断在效 → 拒绝+报警账行、零派单",
           launches == [] and "breaker-active" in led and "REFUSE" in led)
        bjson = json.loads(BREAKER_FILE.read_text(encoding="utf-8"))
        ck("#271 熔断标记零凭据（仅时刻/工单/池/计数，红线：不落任何凭据字段）",
           set(bjson) <= {"openedAt", "until", "until_ep", "triggerIssue", "pool",
                          "windowEvents", "note"}
           and not any(s in BREAKER_FILE.read_text(encoding="utf-8")
                       for s in ("apiKey", "password", "token", "secret")))
        reset271()
        DEATH_RING.write_text(json.dumps(
            {"events": [{"ep": clock["t"] - 60, "ts": "-", "issue": 900, "pool": "bigmodel-coding-plan"},
                        {"ep": clock["t"] - 30, "ts": "-", "issue": 901, "pool": "bigmodel-coding-plan"}]},
            ensure_ascii=False), encoding="utf-8")
        meta271[:] = [(0, 0), (0, 0)]
        launches.clear()
        n0 = len(ledger271())
        run_watch271(278, {"status": "running"})
        led = "".join(ledger271()[n0:])
        bjson = json.loads(BREAKER_FILE.read_text(encoding="utf-8"))
        ck("#271 验收②熔断触发：窗内第 3 席死亡 → 当场开熔断(30min)+拒绝本单+零派单",
           launches == [] and "breaker-trip" in led and "BREAKER-OPEN" in led
           and abs(bjson["until_ep"] - (clock["t"] + BREAKER_COOLDOWN_SECS)) < 1)
        ck("#271 死亡滚动环：本次死亡入环 → 窗内计数=3（2 预置+本席）",
           _ring_count(clock["t"]) == 3)
        # 存活满窗 → 静默退出零动作（不是重试也不是拒绝，账零增）
        alive271[0] = True
        meta271[:] = [(0, 0)]
        reset271()
        launches.clear()
        sleeps.clear()
        n0 = len(ledger271())
        run_watch271(279, {"status": "running"})
        ck("#271 存活满 5min 窗 → 静默退出（零派单/零账行/轮询间隔=10s）",
           launches == [] and ledger271()[n0:] == [] and len(sleeps) == 30
           and set(sleeps) == {RETRY_WATCH_POLL_SECS})
        # ---- 单元：环裁剪 / 评论基线 / git 提交检测 / _launch_retry 计数与回滚 ----
        reset271()
        DEATH_RING.write_text(json.dumps(
            {"events": [{"ep": clock["t"] - 99999, "ts": "-", "issue": 1, "pool": "x"},
                        {"ep": clock["t"] - 60, "ts": "-", "issue": 2, "pool": "x"}]},
            ensure_ascii=False), encoding="utf-8")
        ck("#271 环写入：窗外旧事件被裁剪、本次死亡入环 → 窗内计数=2",
           _record_death(280, "bigmodel-coding-plan") == 2 and _ring_count() == 2)
        def ok_gitea(method, path, payload=None):
            return [{"id": 5}, {"id": 9}]

        def boom_gitea(method, path, payload=None):
            raise OSError("net down")
        globals()["gitea"] = ok_gitea
        m_ok = orig271["_comment_meta"](1)
        globals()["gitea"] = boom_gitea
        m_err = orig271["_comment_meta"](1)
        globals()["gitea"] = orig271["gitea"]
        ck("#271 评论基线：（条数,最大id）口径 + 查询失败返 None（不误判零评论）",
           m_ok == (2, 9) and m_err is None)
        gdir = tmp271 / "wt-git"
        for cmd in (["git", "init", "-q", str(gdir)],
                    ["git", "-C", str(gdir), "config", "user.email", "t@t.invalid"],
                    ["git", "-C", str(gdir), "config", "user.name", "t"]):
            subprocess.run(cmd, check=True, capture_output=True)
        (gdir / "f.txt").write_text("1", encoding="utf-8")
        subprocess.run(["git", "-C", str(gdir), "add", "-A"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(gdir), "commit", "-q", "-m", "base"],
                       check=True, capture_output=True)
        base271 = subprocess.run(["git", "-C", str(gdir), "rev-parse", "HEAD"], check=True,
                                 capture_output=True, text=True).stdout.strip()
        no_commit = orig271["_has_new_commits"](gdir, base271)
        (gdir / "f.txt").write_text("2", encoding="utf-8")
        subprocess.run(["git", "-C", str(gdir), "add", "-A"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(gdir), "commit", "-q", "-m", "w"],
                       check=True, capture_output=True)
        has_commit = orig271["_has_new_commits"](gdir, base271)
        not_git = orig271["_has_new_commits"](tmp271, base271)
        ck("#271 提交检测（真 git 仓）：基点未动=False / 新提交=True / 非git仓=unknown",
           no_commit is False and has_commit is True and not_git == "unknown")
        calls271: list[tuple[int, bool]] = []

        def ok_cmd_spawn(num, dry, *a):
            calls271.append((num, dry))

        RUNS.write_text(json.dumps(
            {"281": {"status": "running", "autoRetries": 0, "recoveries": 0,
                     "log": str(tmp271 / "session.log")}}, ensure_ascii=False),
            encoding="utf-8")
        (tmp271 / "session.log").write_text("死会话日志（死因可考）", encoding="utf-8")
        globals()["cmd_spawn"] = ok_cmd_spawn
        ok_launch = orig271["_launch_retry"](281)
        entry281 = json.loads(RUNS.read_text(encoding="utf-8"))["281"]
        archived = list(tmp271.glob("session-*.log"))
        ck("#271 _launch_retry：成功路径 autoRetries+1/autoRetryAt 落痕/日志归档/原样重派",
           ok_launch and entry281["autoRetries"] == 1 and "autoRetryAt" in entry281
           and calls271 == [(281, False)] and len(archived) == 1
           and "死因可考" in archived[0].read_text(encoding="utf-8"))

        def fail_cmd_spawn(num, dry, *a):
            raise SystemExit(2)
        globals()["cmd_spawn"] = fail_cmd_spawn
        bad_launch = orig271["_launch_retry"](281)
        entry281 = json.loads(RUNS.read_text(encoding="utf-8"))["281"]
        ck("#271 _launch_retry：重派被拒 → 不消耗名额（回滚至上次成功水平）+返回 False",
           bad_launch is False and entry281["autoRetries"] == 1
           and "autoRetryAt" not in entry281)
    finally:
        RUNS, RETRY_LOG, DEATH_RING, BREAKER_FILE = (orig271["RUNS"], orig271["RETRY_LOG"],
                                                     orig271["DEATH_RING"], orig271["BREAKER_FILE"])
        _NOW, _SLEEP = orig271["_NOW"], orig271["_SLEEP"]
        _watch_pid_alive = orig271["_watch_pid_alive"]
        _comment_meta = orig271["_comment_meta"]
        _has_new_commits = orig271["_has_new_commits"]
        _launch_retry = orig271["_launch_retry"]
        _delivered_exit = orig271["_delivered_exit"]
        globals()["cmd_spawn"] = orig271["cmd_spawn"]
        globals()["gitea"] = orig271["gitea"]
        quota_state.state_of = orig_state271
        shutil.rmtree(tmp271, ignore_errors=True)
    # ---- #359：env 通道分离式启动锚——60s 内日志非空（写句柄继承+旗标契约）----
    # 矩阵实证（experiments/t359-gov-spawn-matrix）：zcode --json stdout 终局才落盘，
    # 健康会话大半生 0 字节——「0 字节=挂死」是事故误读（#474 元复盘补下半句：
    # 但挂死判定也不看日志体积——看产物与 CPU 增量，patrol v3.45 LIVENESS 探针）。
    # 本锚用桩进程验证
    # _popen_detached 自身的契约：分离式子进程能经继承句柄写进重定向日志、
    # CREATE_NO_WINDOW 加入后启动不被阻断。离线零触网零模型调用。
    tmp359 = Path(tempfile.mkdtemp(prefix="mb-spawn-selftest-t359-"))
    try:
        log359 = tmp359 / "session.log"
        fh359 = log359.open("w", encoding="utf-8")
        proc359 = _popen_detached(
            [sys.executable, "-c", "import sys; print('boot ok'); sys.stdout.flush()"],
            tmp359, stdout=fh359)
        fh359.close()  # spawn.py 同款：父侧句柄即关，子侧持继承副本
        deadline = time.time() + 60
        nonempty = False
        while time.time() < deadline:
            if log359.stat().st_size > 0:
                nonempty = True
                break
            time.sleep(0.5)
        ck("#359 分离式启动锚：子进程 60s 内经继承句柄写进重定向日志（非空）",
           nonempty)
        if os.name == "nt":
            ck("#359 旗标锚：_detach_flags() 含 CREATE_NEW_PROCESS_GROUP|CREATE_NO_WINDOW"
               "（清杀防御，#359）+ 桩正常退出码",
               (_detach_flags() & getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)) != 0
               and (_detach_flags() & getattr(subprocess, "CREATE_NO_WINDOW", 0)) != 0
               and proc359.poll() in (0, None))
        else:
            ck("#359 POSIX 脱离锚：start_new_session 独立会话/进程组 + 桩正常退出码",
               proc359.poll() in (0, None))
        try:
            proc359.wait(timeout=15)  # 清目录前收尸（桩退出后 tmp359 才可删）
        except subprocess.TimeoutExpired:
            proc359.kill()
    finally:
        shutil.rmtree(tmp359, ignore_errors=True)
    # ---- #446：派单模式 tier/flash-all/flash-everything——路由锚+R8 安全网+模式文件幂等+账本/报告回填 ----
    # 离线零触网：模式文件/账本/RUNS 重定向临时目录、gitea 打桩（零真派零真网）。
    global MODE_METRICS
    tmp446 = Path(tempfile.mkdtemp(prefix="mb-spawn-selftest-t446-"))
    orig_mm446, orig_mf446 = MODE_METRICS, dispatch_mode.MODE_FILE
    orig_runs446, orig_gitea446 = RUNS, globals()["gitea"]
    dispatch_mode.MODE_FILE = tmp446 / "dispatch-mode.json"
    MODE_METRICS = tmp446 / "mode-metrics.jsonl"
    RUNS = tmp446 / "runs.json"

    def fake_gitea446(method, path, payload=None):
        if path.endswith("/issues/4461/comments?limit=50"):
            return [
                {"id": 1, "created_at": "2026-09-04T19:05:00+08:00", "body": "普通进展汇报"},
                {"id": 2, "created_at": "2026-09-04T20:00:00+08:00",
                 "body": "## 工单 #4461 交付回执\n三件套"},
                {"id": 3, "created_at": "2026-09-05T02:00:00+08:00",
                 "body": "### T3 预审报告\n发现1（严重）\n发现2（阻断）\n\n末行结论 **建议：REWORK**"},
                {"id": 4, "created_at": "2026-09-05T03:00:00+08:00",
                 "body": "## 工单 #4461 REWORK 回执\n四修全落"},
            ]
        return []

    try:
        codex_cfg446 = codex_runtime.load_config()
        ck("#446 Codex GPT-6 路由锚：A 按难度 Luna→Sol→Astra；B 工人常态 Luna",
           worker_route("T0", "tier") == (codex_cfg446["fast_model"], 60, "low")
           and worker_route("T1", "tier") == (codex_cfg446["standard_model"], 100, "medium")
           and worker_route("T2", "tier") == (codex_cfg446["standard_model"], 160, "high")
           and worker_route("T3", "tier") == (codex_cfg446["strong_model"], 120, "high")
           and worker_route("T0", "flash-all") == (codex_cfg446["fast_model"], 60, "low")
           and worker_route("T3", "flash-all") == (codex_cfg446["fast_model"], 120, "medium"))
        ck("#446 GPT-6 B 路由：普通任务 Luna；确诊能力瓶颈才显式升档",
           worker_route("T1", "flash-all") == (codex_cfg446["fast_model"], 100, "medium")
           and worker_route("T2", "flash-all") == (codex_cfg446["fast_model"], 160, "medium")
           and worker_route("T3", "flash-all", escalate=True)
               == (codex_cfg446["strong_model"], 120, "high"))
        ck("#446 Codex 升档不按返工次数推断：已有多轮或评论查询失败均不升级",
           flash_all_escalate("flash-all", True, 2) is False
           and flash_all_escalate("flash-all", True, 1) is False
           and flash_all_escalate("flash-all", True, 0) is False
           and flash_all_escalate("tier", True, 5) is False
           and flash_all_escalate("flash-all", False, 5) is False
           and flash_all_escalate("flash-all", True, None) is False
           and REWORK_ESCALATE_FROM == 3)
        ck("#446C 工人路由：常态全 Luna；确诊能力瓶颈可升 Astra",
           worker_route("T0", "flash-everything")
               == (codex_cfg446["fast_model"], 60, "low")
           and worker_route("T3", "flash-everything")[:2]
               == (codex_cfg446["fast_model"], 120)
           and worker_route("T3", "flash-everything", escalate=True)
               == (codex_cfg446["strong_model"], 120, "high"))
        ck("#446C 审查路由：C 走 Luna；A 按风险使用 Sol/Astra；B 全量强审",
           review_route("flash-everything", "T1")
               == (codex_cfg446["fast_model"], 100, "medium")
           and review_route("tier", "T1")
               == (codex_cfg446["standard_model"], 100, "medium")
           and review_route("tier", "T3")
               == (codex_cfg446["strong_model"], 120, "high")
           and review_route("flash-all", "T1")
               == (codex_cfg446["strong_model"], 100, "high"))
        ck("D 单模型路由：型号与思考强度读取 dispatch.json；auto 按风险分级",
           _single_model_routes_match_config(codex_cfg446))
        ck("#446C 同样只允许显式 --escalate，不按返工次数自动升级",
           flash_all_escalate("flash-everything", True, 2) is False
           and flash_all_escalate("flash-everything", True, 0) is False)
        _src446c = Path(__file__).read_text(encoding="utf-8", errors="replace")
        _old446c = '== "flash-all" and rework) else ' + "0"   # 拼接防自指
        ck("#446C Codex 不查询返工评论推断升级（省远端请求并避免误升档）",
           'AGENT_CLI != "codex"' in _src446c and _old446c not in _src446c)
        ck("#446C 审查思考档锚：普通 C 审查 medium，T2+ 为 high",
           review_route("flash-everything", "T1")[2] == "medium"
           and review_route("flash-everything", "T2")[2] == "high")
        dispatch_mode.MODE_FILE.unlink(missing_ok=True)
        ck("#446 缺省回退①：文件缺失 → flash-all",
           dispatch_mode.load_mode()["mode"] == "flash-all")
        dispatch_mode.MODE_FILE.write_text("{broken", encoding="utf-8")
        ck("#446 缺省回退②：JSON 损坏 → flash-all",
           dispatch_mode.load_mode()["mode"] == "flash-all")
        dispatch_mode.MODE_FILE.write_text(json.dumps({"mode": "yolo"}), encoding="utf-8")
        ck("#446 缺省回退③：非法 mode 值 → flash-all（JSON 校验）",
           dispatch_mode.load_mode()["mode"] == "flash-all")
        dispatch_mode.MODE_FILE.write_text(json.dumps({"mode": "tier"}), encoding="utf-8")
        cfg_a = dispatch_mode.set_mode("flash-all", "实验开跑", now="2026-09-04 19:00:00")
        ck("#446 set：flash-all 落盘（mode/since/note 三键齐）+history 起账",
           cfg_a["mode"] == "flash-all" and cfg_a["since"] == "2026-09-04 19:00:00"
           and cfg_a["note"] == "实验开跑" and len(cfg_a["history"]) == 1
           and json.loads(dispatch_mode.MODE_FILE.read_text(encoding="utf-8"))["mode"]
           == "flash-all")
        cfg_b = dispatch_mode.set_mode("flash-all", "续跑", now="2026-09-04 20:00:00")
        ck("#446 set 幂等（验收①）：同模式重设 since 不动（运行时长不归零）、note 刷新、"
           "history 不涨",
           cfg_b["since"] == "2026-09-04 19:00:00" and cfg_b["note"] == "续跑"
           and len(cfg_b["history"]) == 1)
        cfg_c = dispatch_mode.set_mode("tier", "回 A 对照", now="2026-09-05 09:00:00")
        ck("#446 切回：tier 翻 since+history 增至 2（多段实验归属回算依据）",
           cfg_c["mode"] == "tier" and cfg_c["since"] == "2026-09-05 09:00:00"
           and len(cfg_c["history"]) == 2)
        ck("#446 mode_at 归属：实验前历史单→tier（A 基线）；A→B 窗内→flash-all；切回后→tier；"
           "空时刻→tier",
           dispatch_mode.mode_at("2026-09-04 18:00:00", cfg_c) == "tier"
           and dispatch_mode.mode_at("2026-09-04 19:30:00", cfg_c) == "flash-all"
           and dispatch_mode.mode_at("2026-09-05 10:00:00", cfg_c) == "tier"
           and dispatch_mode.mode_at("", cfg_c) == "tier")
        try:
            dispatch_mode.set_mode("yolo")
            ck("#446 set 非法值：ValueError 拒绝（不落盘）", False)
        except ValueError:
            ck("#446 set 非法值：ValueError 拒绝（不落盘）", True)
        ck("#446 banner（验收⑤）：模式+自+已运行时长（now 注入）；未切离默认显「缺省」无时长段",
           dispatch_mode.banner({"mode": "flash-all", "since": "2026-09-04 19:00:00",
                                 "note": "实验", "history": []},
                                now_ep=time.mktime(time.strptime(
                                    "2026-09-04 20:30:00", "%Y-%m-%d %H:%M:%S")))
           == "[MODE] flash-all（自 2026-09-04 19:00:00 · 已运行 1.5h） · 实验"
           and dispatch_mode.banner({"mode": "tier", "since": "", "note": "",
                                     "history": []}) == "[MODE] tier（自 缺省）")
        ck("#446 时长口径：负值（跨轮：末次拉起晚于首交付）如实返回负数由报告层剔除，"
           "不钳 0（首版 72 单真实回填钳 0 实证中位数假 0min）",
           _dur_min({"spawn_ts": "2026-09-04 19:00:00",
                     "deliver_ts": "2026-09-04 18:00:00"}) == -60.0
           and _dur_min({"spawn_ts": "2026-09-04 19:00:00",
                         "deliver_ts": "2026-09-04 20:00:00"}) == 60.0
           and _dur_min({"spawn_ts": "", "deliver_ts": ""}) is None)
        ck("#446 hud_snap：HUD 模式行使用 A/B/C/D 新名称；未切离默认不带时长段",
           dispatch_mode.hud_snap({"mode": "flash-all", "since": "2026-09-04 19:00:00",
                                   "note": "", "history": []},
                                  now_ep=time.mktime(time.strptime(
                                      "2026-09-04 20:30:00", "%Y-%m-%d %H:%M:%S")))
           == {"mode": "flash-all", "since": "2026-09-04 19:00:00",
               "label": "B · 黄金三角· 已跑 1.5h"}
           and dispatch_mode.hud_snap({"mode": "tier", "since": "", "note": "",
                                       "history": []})["label"] == "A · 均衡分级")
        globals()["gitea"] = fake_gitea446
        log446 = tmp446 / "s4461.log"
        log446.write_text("HTTP/1.1 429 Too Many Requests\nretry after 429s\nreq id=14293",
                          encoding="utf-8")
        RUNS.write_text(json.dumps(
            {"4461": {"branch": "t4461-x", "tier": "T1", "provider": "bigmodel",
                      "startedAt": "2026-09-04 19:00:00", "log": str(log446),
                      "dispatchMode": "flash-all"},
             "4462": {"branch": "t4462-y", "tier": "T2", "provider": "bigmodel",
                      "startedAt": "2026-09-03 10:00:00"}},
            ensure_ascii=False), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            line446 = cmd_mode_record(4461)
        ck("#446 账本行（验收③）：规格十字段齐+归属读 dispatchMode+评论锚点（首次交付时刻/"
           "REWORK 轮数/T3 裁决与严重数）+日志 429 词边界数（14293 不误计）",
           set(line446) == {"issue", "mode", "tier", "provider", "spawn_ts", "deliver_ts",
                            "rework_rounds", "t3_verdict", "t3_severe_count", "quota_429s"}
           and line446["mode"] == "flash-all" and line446["tier"] == "T1"
           and line446["spawn_ts"] == "2026-09-04 19:00:00"
           and line446["deliver_ts"] == "2026-09-04 20:00:00"
           and line446["rework_rounds"] == 1 and line446["t3_verdict"] == "REWORK"
           and line446["t3_severe_count"] == 2 and line446["quota_429s"] == 2)
        with contextlib.redirect_stdout(io.StringIO()):
            cmd_mode_record(4461)  # 重跑
        ck("#446 账本每单一行：重跑 upsert 刷新不重复",
           len(_metrics_load()) == 1)
        buf446 = io.StringIO()
        with contextlib.redirect_stdout(buf446):
            cmd_mode_report()
        out446 = buf446.getvalue()
        led446 = _metrics_load()
        ck("#446 报告回填（验收④）：runs 缺账单自动补记且无 dispatchMode 的历史单按 mode_at "
           "归属 tier（A 基线）",
           len(led446) == 2
           and any(rec.get("issue") == 4462 and rec.get("mode") == "tier" for rec in led446))
        ck("#446 报告内容（验收④）：模式分组+样本量+置信不足标注+五指标口径齐",
           "tier" in out446 and "flash-all" in out446 and "置信不足" in out446
           and "一次通过率" in out446 and "平均返工轮" in out446
           and "中位交付时长" in out446 and "严重项密度" in out446 and "429 命中率" in out446
           and "样本 1" in out446)
    finally:
        MODE_METRICS = orig_mm446
        RUNS = orig_runs446
        dispatch_mode.MODE_FILE = orig_mf446
        globals()["gitea"] = orig_gitea446
        shutil.rmtree(tmp446, ignore_errors=True)
    # ---- #509 M-1：换代清活挂基线（单源 helper 单元，离线零触网） ----
    _rec509 = {"liveness": {"ts": 1.0, "cpu": 100.0}, "livenessNagged": True,
               "recoveries": 2, "status": "running"}
    _out509 = _clear_spawn_liveness(dict(_rec509))
    ck("#509 M-1 换代清基线：liveness/livenessNagged 移除、账务字段（recoveries）保留",
       "liveness" not in _out509 and "livenessNagged" not in _out509
       and _out509.get("recoveries") == 2 and _out509.get("status") == "running")
    ck("#509 M-1 幂等：无键记录清理零新增键",
       _clear_spawn_liveness({}) == {})
    report = "\n".join(f"  [{'PASS' if ok else 'FAIL'}] {name}" for name, ok in checks)
    return all(ok for _, ok in checks), report


def cmd_auto_handoff(num: int) -> dict:
    """Automatically run mechanical precheck and launch a fresh blind reviewer upon worker delivery."""
    from dispatch_lock import file_lock

    with file_lock(RUNS.with_name(f".handoff-{num}.lock")):
        runs = load_runs() or {}
        entry = runs.get(str(num)) or {}
        if not entry.get("autoReview"):
            return {"triggered": False, "reason": "auto-review-disabled"}
        if entry.get("autoReviewTriggered"):
            return {"triggered": False, "reason": "already-triggered"}
        for rkey in (f"{num}-review", f"{num}-review-a", f"{num}-review-b"):
            rev_entry = runs.get(rkey)
            if isinstance(rev_entry, dict) and rev_entry.get("status") == "running":
                if seat_heartbeat.alive(_liveness_api(), rev_entry) is not False:
                    return {"triggered": False, "reason": "reviewer-already-running"}

        issue = gitea("GET", f"/repos/{REPO}/issues/{num}")
        labels = {x["name"] if isinstance(x, dict) else x for x in issue.get("labels", [])}
        if issue.get("state") != "open" or (labels & {"S-阻塞", "S-废单", "S-已合"}):
            return {"triggered": False, "reason": "issue-closed-or-blocked"}

        comments = seat_heartbeat.fetch_comments(gitea, REPO, num)
        baseline = int(entry.get("receiptBaselineId") or 0)
        titles = {f"## 工单 #{num} 交付回执", f"## 工单 #{num} REWORK 回执"}
        has_new_receipt = any(
            int(c.get("id") or 0) > baseline
            and bool((c.get("body") or "").splitlines())
            and (c.get("body") or "").splitlines()[0].strip() in titles
            for c in comments
        )
        if not has_new_receipt:
            return {"triggered": False, "reason": "no-new-receipt"}

        codex_runtime.update_run(RUNS, str(num), {"status": "delivered", "autoReviewTriggered": True})
        scripts_dir = Path(__file__).resolve().parent
        subprocess.run(
            [sys.executable, str(scripts_dir / "api.py"), "label", str(num), "S-审查"],
            cwd=str(MAIN_REPO), capture_output=True, text=True, check=False, timeout=30,
        )
        subprocess.run(
            [sys.executable, str(scripts_dir / "precheck.py"), str(num)],
            cwd=str(MAIN_REPO), capture_output=True, text=True, check=False, timeout=900,
        )
        cmd_review(num, False, None)
        print(f"[AUTO-HANDOFF] #{num} 已自动完成机械预检并拉起全新独立审查席")
        return {"triggered": True, "issue": num}


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    if sys.argv[1] == "--self-test":  # #197 B：号段校验/分支解析离线自检
        ok, report = self_test()
        print(report)
        print("SELF-TEST:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    if sys.argv[1] == "--heartbeat":
        from seat_heartbeat import watch
        watch(sys.modules[__name__], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4])
        return 0
    if sys.argv[1] == "--auto-handoff":
        res = cmd_auto_handoff(int(sys.argv[2]))
        print(json.dumps(res, ensure_ascii=False))
        return 0
    if sys.argv[1] == "status":
        cmd_status(int(sys.argv[2]) if len(sys.argv) > 2 else None)
        return 0
    if sys.argv[1] == "providers":
        cmd_providers()
        return 0
    if sys.argv[1] == "combos":
        print(json.dumps(codex_runtime.build_model_combos(), ensure_ascii=False, indent=2))
        return 0
    if sys.argv[1] == "mode":  # 派单模式切换/查看（A/B/C/D）
        sub = sys.argv[2] if len(sys.argv) > 2 else ""
        if sub == "show":
            cfg = dispatch_mode.load_mode()
            print(json.dumps(cfg, ensure_ascii=False, indent=2))
            print(dispatch_mode.banner(cfg))
            return 0
        if sub == "set" and len(sys.argv) > 3:
            if sys.argv[3] not in dispatch_mode.MODES:
                print(f"非法模式 {sys.argv[3]!r}（可选 {'|'.join(dispatch_mode.MODES)}）"
                      "——JSON 校验拒绝（#446 验收①）")
                return 2
            note = sys.argv[sys.argv.index("--note") + 1] if "--note" in sys.argv else ""
            cfg = dispatch_mode.set_mode(sys.argv[3], note)
            print(f"[MODE] 当前模式：{cfg['mode']}（自 {cfg['since'] or '缺省，未切离默认'}）"
                  + (f" · {cfg['note']}" if cfg["note"] else ""))
            print("即时生效（下次 spawn 起）；在途单不迁移；A 阶梯精研选快/主力/强模型，"
                  "B 黄金三角（fast 干活 + coding-main 协调 + coding-deep 全量严审），"
                  "C 常态全快速且仅显式 --escalate 按三级台阶升档，"
                  "D 全角色默认统一单模型（审查可单独覆盖异构模型）；兼容 Magpie 网关与 OpenAI 直连。"
                  "查看可用多模型组合：spawn.py combos · 切换：codex_runtime.py config set --combo <id>")
            return 0
        print(__doc__)
        return 2
    if sys.argv[1] == "mode-record":  # #446：单号度量账落/刷一行（每单一行幂等 upsert）
        if len(sys.argv) < 3 or not sys.argv[2].isdigit():
            print(__doc__)
            return 2
        cmd_mode_record(int(sys.argv[2]))
        return 0
    if sys.argv[1] == "mode-report":  # #446：模式对照报告（先自动回填 runs 缺账单）
        cmd_mode_report()
        return 0
    if sys.argv[1] == "check-branch":  # #194：卡上分支 vs runs.branch 核对
        if len(sys.argv) < 3 or not sys.argv[2].isdigit():
            print(__doc__)
            return 2
        cmd_check_branch(int(sys.argv[2]))
        return 0
    if sys.argv[1] == "review":  # #195 A1：T3 预审席（两段式审查下沉）
        parser = argparse.ArgumentParser(prog="spawn.py review")
        parser.add_argument("issue", type=int)
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--provider")
        parser.add_argument("--rng")
        parser.add_argument("--repo", help="审查源的本地 Git 仓路径，覆盖卡内重绑定仓库")
        parser.add_argument("--branch", help="审查源远端分支，覆盖卡内重绑定分支")
        parser.add_argument(
            "--model",
            type=codex_runtime._model_arg if AGENT_CLI == "codex" else None,
        )
        parser.add_argument("--thought", choices=("auto", *THOUGHT_LEVELS))
        parser.add_argument("--dual", action="store_true")
        args = parser.parse_args(sys.argv[2:])
        if args.dual and (args.model is not None or args.thought not in (None, "auto", "high")):
            parser.error("--dual 固定 strong/standard high 双席，不能指定 --model 或其他深度")
        try:
            cmd_review(args.issue, args.dry_run, args.provider, args.rng,
                       args.model, args.thought, args.dual, args.repo, args.branch)
        except (codex_runtime.ConfigError, RuntimeError) as exc:
            parser.error(str(exc))
        return 0
    if sys.argv[1] == "quota-probe":  # #184 A3：额度真实态手动探测
        prov = sys.argv[sys.argv.index("--provider") + 1] if "--provider" in sys.argv else None
        cmd_quota_probe(prov)
        return 0
    if sys.argv[1] == "--retry-watch":  # #271：早期死亡自动重试监视进程（cmd_spawn 拉起）
        def argv_val(flag: str, default: str = "") -> str:
            return sys.argv[sys.argv.index(flag) + 1] if flag in sys.argv else default
        cmd_retry_watch(int(argv_val("--issue", "0")), argv_val("--pid"),
                        argv_val("--started-at"), argv_val("--provider"),
                        argv_val("--workdir"), argv_val("--base-head"),
                        argv_val("--rework") == "1")
        return 0
    num = int(sys.argv[1])
    dry = "--dry-run" in sys.argv
    rework = None
    if "--rework" in sys.argv:
        rework = sys.argv[sys.argv.index("--rework") + 1]
    model = None
    if "--model" in sys.argv:
        model = sys.argv[sys.argv.index("--model") + 1]
    thought = None
    if "--thought" in sys.argv:
        thought = sys.argv[sys.argv.index("--thought") + 1]
        if thought != "auto" and thought not in THOUGHT_LEVELS:
            print(f"非法 --thought 值：{thought}（可选 auto/{'/'.join(THOUGHT_LEVELS)}）")
            return 2
    provider = None
    if "--provider" in sys.argv:
        provider = sys.argv[sys.argv.index("--provider") + 1]
    auto_rev_arg: bool | None = None
    if "--auto-review" in sys.argv:
        auto_rev_arg = True
    elif "--no-auto-review" in sys.argv:
        auto_rev_arg = False
    cmd_spawn(
        num, dry, rework, model, thought, provider,
        "--escalate" in sys.argv, auto_review=auto_rev_arg,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
