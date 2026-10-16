# -*- coding: utf-8 -*-
"""quota_state.py — 供应商额度真实态账本（工单 #184「额度真实态」+#191「余额直连 v2」）。

背景（#184 协调人严批）：额度判断不准——耗尽池没报警、HUD 额度页失真、轮换不避坑。
铁证口径：429 与 **余额 API 的耗尽实锤**（#191 D：quota/limit TOKENS_LIMIT percentage
=100）都是耗尽证据；凭据缺失/401/403/超时一律不得判 depleted（宁 unknown 勿误报）。

账本 `_dispatch/quota-state.json`：
  {"<池名>": {"state": "ok|depleted|unknown", "last_429": ts, "last_ok": ts,
              "consec_429": n, "recover_probe_due": ts, "last_probe": {...},
              "last_balance": {...}}}   # #191 B：余额 API 最近一次回包摘要
  ts 均为 "%Y-%m-%d %H:%M:%S" 本地时间串；last_probe 为探测诊断附件（verdict/code）。

写入源（#184 三源 + #191 第四源）：
  1. spawn 派单时：observe_async 拉起 detached 观察器，90s 后扫新 worker 日志——
     命中 429 签名 → depleted+consec+1；有模型输出迹象 → last_ok 更新，且原
     depleted 距 last_429 > HALF_WINDOW_MIN → 恢复 ok（半窗恢复）；
  2. patrol recover 时：续跑同样走 spawn.py，观察器自动覆盖（同口径）；
  3. `spawn.py quota-probe [--provider X]`：轻量 GET 池端点（不耗模型额度），
     200/429/401 分类写账本；#191 D 起 200 还要过余额闸：bigmodel 族拆 quota/limit，
     TOKENS_LIMIT pct>=100 → depleted（修「200 只证连通」的假阳——2026-08-30
     个人套餐已耗尽而探测 ok 的实锤缺陷）；patrol housekeep 半窗探测复用同径；
     #246 起 403/404/5xx/不可达等端点异常 fail-closed 判 unstable（旧口径只记诊断
     不改态——2026-08-31 夜 opencodego models 端点整夜 http_404 账本却 state=ok、
     四次 env 席 11 连击 500 阵亡的实锤漏判），派单自动避开、恢复探测通过再回队；
  4. `refresh_balances()`（#191 B）：余额 API 直调（5min TTL 防打爆），HUD 45s
     poll 周期挂载；fetch_balance 三类池分派，回包摘要入账本 last_balance。

池名册（单一事实源，spawn.PROVIDER_POOL 引用此处；#301 增补 C 2026-09-01 终版三级序）：
  ① bigmodel-coding-plan（个人套餐 GLM Coding Max——实证 status=available，现役主力）；
  ② 346fcdfd-6023-4211-91fe-a2e5a6a5cdcb（Team1 团队套餐，编号 251775——协调人已配 provider）；
  ③ bigmodel（Bigmodel API Key 团队席位——增补 D 更正：亦按月套餐非按量，无成本排序）。
  双泳道调度（增补 D；#325 2026-09-02 协调人分账裁决「5.3 三家轮流吧」+REWORK-1 同口径
  扩 Flash 泳道）：**双泳道皆三池轮流**——5.3 泳道=LANE_53 轮转（独立游标 lane53_next）；
  Flash 泳道=LANE_FLASH 轮转（Team1→API→Coding Plan，独立游标 flash_next；原「Team1↔API
  交替+双双不可用才落 Coding Plan」撤销——三池入轮换后兜底语义被吸收，全坏仍 SystemExit 2）；
  防死循环三保证不变（单遍轮换/每池至多一命中/全坏 SystemExit 2 清晰报错退出）。
  缺位跳过：名册条目无凭据/被禁用（enabled=false）即跳过不留死位——未来增删主力只改
  本名册一处（增补 B）。
  退场归档（增补 B，同 #270 TEAM1/TEAM2 先例）：opencodego（10bc6b0d-…，免费窗口结束
  「已经没有了」）整体移除，DeepSeek 备胎随载体退场（DEEPSEEK_*/模型映射表/
  opencodego_window_note 等常量与分支清理）；POOL_ALIASES 保留 10bc6b0d→opencodego
  映射，quota-state.json 历史账本条目仍可读（entry/state_of 兼容），不迁移不清洗。
  同源去重先例（#270）：team1(d236)/Team2(b7f5) 与 coding-plan 同池双计并入——UUID
  退出名册，别名映射保留历史可读。
消费方：spawn.resolve_provider（双泳道派单避开）、huddata/hud（额度页=POOL_DISPLAY
三主力短名+pool_tooltip 重置窗口，归档池不渲染——增补 E）、
patrol gate（QUOTA-DEPLETED 报警）/housekeep（半窗恢复探测）。
"""
import json
import re
import ssl
import subprocess
import sys
import time
import os
import urllib.error
import urllib.request
from pathlib import Path

# 注意：本模块被 huddata（→hud，真实 HUD 跑在 pythonw 下 sys.stdout=None）导入，
# 严禁在此 reconfigure 全局 stdio——CLI 消费方（spawn/patrol）各自负责自己的编码。

# 账本路径（MB_QUOTA_STATE 供沙箱/测试重定向——detached 观察器经 observe_async
# 显式透传，保证子进程与父进程写同一账本）
PATH = Path(os.environ.get("MB_QUOTA_STATE")
            or r"C:\Github\mb-workers\_dispatch\quota-state.json")

# 池名册（#301 增补 C 2026-09-01 终版三级序；增补 D 更正：三主力全包月团队/个人席位，
# 「API 按量付费殿后」旧口径作废、无成本排序考量——排序只剩泳道语义）
# 键形：v2 config 挂 builtin: 前缀或裸 UUID（pool_opts 原键/前缀两形态都试；账本键=剥前缀 canon）
GLM_POOLS = [
    "bigmodel-coding-plan",                            # 个人套餐 GLM Coding Max（周一 11:30 重置）
    "346fcdfd-6023-4211-91fe-a2e5a6a5cdcb",            # Team1 团队套餐 251775（周二 20:30 重置，v2 config 裸 UUID 键）
    "bigmodel",                                        # Bigmodel API Key 团队席位（周二 20:30 重置）
]
ALL_POOLS = list(GLM_POOLS)   # 探测/恢复队列口径（opencodego 退场后与轮换名册同表）
# 双泳道名册（#301 增补 D 终版调度规则；容量前提已核：三池 v2 config models 均含
# GLM-5.3 与 GLM-5.3-Flash——2026-09-01 实测，5.3/Flash 两泳道均有承载）
LANE_53 = list(GLM_POOLS)     # 5.3 泳道（T3 审查/强推理单）：三池轮流（#325 2026-09-02——
                              # 增补 D「固定首选序」撤销，协调人分账裁决「5.3 三家轮流吧」；
                              # 独立游标 lane53_next 记下次起试位，spawn.resolve_provider 消费）
LANE_FLASH = ["346fcdfd-6023-4211-91fe-a2e5a6a5cdcb", "bigmodel",
              "bigmodel-coding-plan"]   # Flash 泳道（轻量工人单）：三池轮流（#325 REWORK-1——
                              # 增补 D「Team1↔API 交替+双坏落 CP 兜底」撤销，Team1→API→CP 入
                              # flash_next 轮换；与 5.3 泳道三池轮流并存，两游标独立互不扰）
assert set(LANE_53) <= set(GLM_POOLS) and set(LANE_FLASH) <= set(GLM_POOLS)
# 重置窗口（#301 增补 D 卡内登记，供额度感知/tooltip；协调人口径，API 实测时刻以
# last_balance.next_reset 为准——T3 发现 5：服务端实测与协调人窗口不吻合，将来做
# 额度感知前先核实，见 #301 REWORK 回执发现 4/5 节）
POOL_RESET_WINDOWS = {
    "bigmodel-coding-plan": "周一 11:30",
    "346fcdfd-6023-4211-91fe-a2e5a6a5cdcb": "周二 20:30",
    "bigmodel": "周二 20:30",
}
# 退场归档键（增补 B：同 #270 TEAM1/TEAM2 先例——退出轮换名册，仅供历史账本条目人读标注，
# 不参与派单/探测/报警扫描；quota-state.json 旧条目按原键落账，不迁移不清洗）
OC_ARCHIVED_KEY = "opencodego"                   # 原 DeepSeek 备胎载体/免费窗口池（10bc6b0d-…）归档规范键
TEAM1_ARCHIVED_KEY = "d236f9de-2bfa-4edc-b6c4-0eae58eaf86e"   # 原 team1（#270 并入 coding-plan）
TEAM2_ARCHIVED_KEY = "b7f53037-9b82-4171-affb-b1a3f685cc3d"   # 原 Team2（#270 并入 coding-plan）
# 旧口径名 → 账本规范键（huddata/hud 读 quota_config 的 provider 名时归一）；
# opencodego 的 v2 config UUID 键也归一到归档键（历史账本条目按 opencodego 落账可读）。
POOL_ALIASES = {
    "team1": TEAM1_ARCHIVED_KEY,
    "Team2": TEAM2_ARCHIVED_KEY,
    "10bc6b0d-1df8-4a34-8bf5-2a4e60194c39": OC_ARCHIVED_KEY,
}
# HUD 展示名（账本池给人看的短名，gate/报警行口径；其余 v2 config 供应商在 huddata.EXTRA_LABELS）
POOL_LABELS = {
    "bigmodel-coding-plan": "BigModel Coding Plan（GLM Coding Max 个人主力）",
    "346fcdfd-6023-4211-91fe-a2e5a6a5cdcb": "Team1（346fcdfd，团队套餐 251775）",
    "bigmodel": "BigModel API（按月团队席位）",
    OC_ARCHIVED_KEY: "opencodego（已退场归档，#301 增补 B）",
    TEAM1_ARCHIVED_KEY: "team1（d236f9de，已并入 coding-plan）",
    TEAM2_ARCHIVED_KEY: "Team2（b7f53037，已并入 coding-plan）",
}
# 额度页展示名（#301 增补 E：协调人可读短名，HUD 额度页行标签；全称+重置窗口走
# pool_tooltip()——归档池不在额度页渲染名单（名册退出=显示退出，E 第 2 条））
POOL_DISPLAY = {
    "bigmodel-coding-plan": "BM-Max（个人）",
    "346fcdfd-6023-4211-91fe-a2e5a6a5cdcb": "Team1",
    "bigmodel": "BM-API",
}


def pool_tooltip(pool: str) -> str:
    """额度页行 tooltip（#301 增补 E 第 4 条）：全称+重置窗口——
    「BM-Max（个人） · BigModel Coding Plan（GLM Coding Max 个人主力） · 重置 周一 11:30」。"""
    key = canon(pool)
    parts = [POOL_DISPLAY.get(key) or POOL_LABELS.get(key) or key]
    if key in POOL_LABELS and POOL_LABELS[key] != parts[0]:
        parts.append(POOL_LABELS[key])
    win = POOL_RESET_WINDOWS.get(key)
    if win:
        parts.append(f"重置 {win}")
    return " · ".join(parts)

# #191 A：凭据单源——v2 config 池键 → options（apiKey/baseURL）。
# 原 spawn._pool_opts 逻辑上收本模块（HUD 刷新余额要读凭据但禁 import spawn：
# spawn 顶层 reconfigure stdio，在 pythonw HUD 进程 stdout=None 实测炸点）；
# spawn._pool_opts 委托此处。先试原键再试 builtin: 前缀；opencodego 已退场归档
# （canon 把其 UUID 键归一到归档键，v2 config 无对应凭据键→不可用，增补 B）。
V2_CONFIG_PATH = r"C:\Users\admin\.zcode\v2\config.json"
# Codex 版不读取 ZCode provider/额度配置；额度由 Codex 自己的运行界面提供。
CODEX_BACKEND = True


def load_v2_config() -> dict:
    """读 v2 config provider 段（池名→凭据 options）；损坏/缺失返回 {}。"""
    if CODEX_BACKEND:
        return {}
    try:
        return json.loads(Path(V2_CONFIG_PATH).read_text(encoding="utf-8")).get("provider", {}) or {}
    except (OSError, ValueError):
        return {}


def pool_disabled(pool: str, v2cfg: dict | None = None) -> bool:
    """#301：v2 config 明示 enabled=false 的池（客户端禁用开关=协调人域）——只读判定，
    严禁改写 config。原键/builtin: 前缀任一形态命中即算禁用；键未登记或无 enabled
    字段不算禁用（向后兼容旧 config 与 coding-plan/Team1/bigmodel 的无字段形态）。"""
    v2cfg = load_v2_config() if v2cfg is None else v2cfg
    name = canon(pool)
    return any(((v2cfg.get(key) or {}).get("enabled") is False)
               for key in (name, f"builtin:{name}", pool, f"builtin:{pool}"))


def pool_opts(pool: str, v2cfg: dict | None = None) -> dict | None:
    """按池名取凭据 options——先 canon 归一（含退场归档别名）再试原键/builtin: 前缀
    两形态；#301 起 enabled=false 的条目跳过（客户端禁用=不可用，如实返回 None 不选，
    resolve_provider 据此跳过该池而非误派）。两处皆无、或缺 apiKey/baseURL 同样视作
    不可用返回 None。"""
    v2cfg = load_v2_config() if v2cfg is None else v2cfg
    name = canon(pool)
    # 四键全试：canon 归档别名（如 UUID→opencodego）只改账本口径不改 v2 config 键名——
    # 只查归一名会丢原始键（真机实锤：anyinit 池册含 UUID 时恒报"无凭据"可用=否）
    for key in (name, f"builtin:{name}", pool, f"builtin:{pool}"):
        ent = v2cfg.get(key) or {}
        if ent.get("enabled") is False:
            continue
        opts = ent.get("options", {}) or {}
        if opts.get("apiKey") and opts.get("baseURL"):
            return opts
    return None

HALF_WINDOW_MIN = 30    # 半窗恢复：depleted 池距 last_429 超此分钟且有正常输出 → ok
PROBE_BACKOFF_MIN = 30  # 探测退避：标记 depleted 后至少隔此时长才再探测（recover_probe_due）
# t281 F2：unstable 探测失败的指数退避封顶（30→60→120→240min，consec_fail 计数）——
# 旧口径 unstable 失败不重排（仅空时排 30min），到期即每轮重探；opencodego http_404
# 2026-09-01 实测 02:08-10:52 连挂 25 次/8.7h 无增长。恢复 ok 即清零回常。
PROBE_BACKOFF_MAX_MIN = 240
# #573 M-1：depleted 池按余额重置时刻排程探测——重置到点后再探的服务端生效缓冲，
# 以及 next_reset 过远时的封顶（保提前买额/恢复 ≤24h 内仍可见）。
PROBE_RESET_BUFFER_MIN = 5
PROBE_RESET_MAX_DELAY_MIN = 24 * 60
OBSERVE_DELAY_S = 90    # spawn 派单后延迟观察窗口（工单卡口径）

# #246：第四态 unstable（端点异常非 ok）——探测撞 403/404/5xx/不可达时 fail-closed，
# 与 depleted（额度耗尽）/auth_failed（凭据问题≠端点，不改态）三分而治；
# 派单自动避开（spawn.resolve_provider），恢复探测 200 再回队（housekeep 半窗机制）。
UNSTABLE_STATE = "unstable"


def is_endpoint_fail(verdict: str) -> bool:
    """探测 verdict 是否端点异常（→ unstable）：不可达（超时/TLS 断）或 401 以外
    HTTP 异常码（403 WAF 拦/404 路由丢/5xx 服务端错——#211-review 20:47 TLS 掐断、
    #226/#239/#246 四席 11 连击 500 均属此类）。429/401 不在此列（各有专道）。"""
    return verdict == "unreachable" or (verdict.startswith("http_") and verdict != "http_401")


# 429 唯一铁证：只认结构化 key:value 签名（防工单散文/序号 429 误报——日志里
# "seq": 429、toolCallId 含 429 都是真发生过的事）。首条为 #184 工单卡引述的实录形态。
LOG_429_RE = re.compile(
    r"responseStatus[\"']?\s*[:=]\s*\"?429\b"
    r"|['\"]status(?:Code)?['\"]\s*[:=]\s*\"?429\b"
    r"|['\"]code['\"]\s*[:=]\s*['\"]?429\b"
    r"|\bHTTP[/ ]2(?:\.1)?\s+429\b"
    r"|\b429\s+Too Many Requests\b", re.I)
# 模型输出迹象（#184：正常跑的判据）——回合完成/token 计量/助手消息/工具活动
OUTPUT_SIGNS_RE = re.compile(
    r"turn\.completed|totalTokens[\"']?\s*[:=]|outputTokens[\"']?\s*[:=]"
    r"|assistantMessage|toolCallId|[\"']toolName[\"']", re.I)


def canon(pool: str) -> str:
    """池名归一为账本规范键：剥 builtin: 前缀（v2 config 日志/cache 口径，#184 E）、
    旧口径名（team1/Team2）映射；未知名原样返回——账本容忍新池名。"""
    key = pool[len("builtin:"):] if pool.startswith("builtin:") else pool
    return POOL_ALIASES.get(key, key)


def _ts(ep: float | None = None) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ep if ep is not None else time.time()))


def _parse_ts(ts: str) -> float:
    try:
        return time.mktime(time.strptime(ts, "%Y-%m-%d %H:%M:%S"))
    except (ValueError, TypeError):
        return 0.0


def load_state() -> dict:
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(st: dict) -> None:
    """原子写（tmp+replace）：派单/巡检/HUD 多读方，防半写 JSON。"""
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, PATH)


def entry(st: dict, pool: str) -> dict:
    """规范键的默认条目（缺省 unknown；不写盘，调用方按需 save_state）。"""
    return st.get(canon(pool)) or {"state": "unknown", "last_429": "", "last_ok": "",
                                   "consec_429": 0, "recover_probe_due": "", "last_fail": "",
                                   "consec_fail": 0}


def state_of(pool: str) -> str:
    return entry(load_state(), pool)["state"]


def record_429(pool: str, ts: str | None = None) -> dict:
    """429 实录 → depleted：consec 累加、排程半窗探测退避。"""
    st = load_state()
    key = canon(pool)
    e = entry(st, key)
    e.update({"state": "depleted", "last_429": ts or _ts(),
              "consec_429": int(e.get("consec_429", 0)) + 1,
              "recover_probe_due": _ts(time.time() + PROBE_BACKOFF_MIN * 60)})
    st[key] = e
    save_state(st)
    return e


def record_ok(pool: str, ts: str | None = None) -> dict:
    """正常证据 → ok：清零 consec、清探测排程。"""
    st = load_state()
    key = canon(pool)
    e = entry(st, key)
    e.update({"state": "ok", "last_ok": ts or _ts(),
              "consec_429": 0, "recover_probe_due": "", "consec_fail": 0})
    st[key] = e
    save_state(st)
    return e


def record_output(pool: str, now_ep: float | None = None) -> dict:
    """#184 A1 口径：观察/恢复路径的正常输出——last_ok 总是更新；仅当原 depleted
    且距 last_429 > 半窗（30min）才恢复 ok（半窗恢复，防 429 后立刻假阳）。
    #191 D：余额 API 实锤（last_balance quota_limit pct>=100）不被输出迹象翻案——
    额度桶空时模型输出不可能发生，迹象多来自旧日志误扫；真相由 5min 余额刷新裁决。
    #246：unstable 被新鲜输出迹象立即翻案（不设半窗）——观察器扫的是派单后 90s 的
    本会话日志，能出活=端点能跑的最强反证；也是探测被 WAF 长期拦时的解锁路径。"""
    now = now_ep if now_ep is not None else time.time()
    st = load_state()
    key = canon(pool)
    e = entry(st, key)
    e["last_ok"] = _ts(now)
    bal = e.get("last_balance") or {}
    bal_exhausted = (bal.get("kind") == "quota_limit"
                     and isinstance(bal.get("tokens_pct"), (int, float))
                     and bal["tokens_pct"] >= 100)
    window_ok = (e["state"] == "depleted" and not bal_exhausted
                 and now - _parse_ts(e.get("last_429", "")) > HALF_WINDOW_MIN * 60)
    unstable_ok = e["state"] == UNSTABLE_STATE and not bal_exhausted
    if window_ok or unstable_ok or e["state"] == "unknown":
        e.update({"state": "ok", "consec_429": 0, "recover_probe_due": "", "consec_fail": 0})
    st[key] = e
    save_state(st)
    return e


def _depleted_probe_due(next_reset: str | None, now_ep: float | None = None) -> str:
    """#573 M-1：depleted 池探测排程单源——next_reset（"MM-DD HH:MM"，_ms_ts 口径，
    无年份按就近年推断）可解析时到期=重置+5min（夹 [5min, 24h]）；解析失败回退
    PROBE_BACKOFF_MIN 半窗（fail-open）。根因：record_balance/record_probe 旧口径
    「仅 due 为空时设一次」，过期永不续期 → due_probe_pools 每轮视作到期 → 每个
    housekeep 对已知重置时刻前的 depleted 池空探（窗 2026-09-07 21:35→09-08 10:45
    实测：两 depleted 池 due 停在 09-07 08:07:42 过期 26h，35/35 个 housekeep 轮
    各携双池 QUOTA-PROBE → depleted 空探行；余额 API 回包本就携 next_reset）。
    #593 年份推断收窄：候选 (year-1, year, year+1) 全试、取 ≥now-1d 的**最近**解释
    ——旧口径只试 (year, year+1) 且同年命中即用，跨年「刚过去」形态（now=2027-01-01
    00:01 + next_reset="12-31 23:55"=6min 前刚重置）被同年解释成 2027-12-31 远未来
    → 误 24h 封顶，正确语义=5min 下限；对称边界 Dec31→Jan1 未来（now=12-31 23:59 +
    "01-01 00:05"）由 year+1 候选覆盖；02-29 非闰年 ValueError 由 break 改 continue
    （换候选年再试，非整体放弃回退）。now_ep 供自检注入时钟（时钟隔离）。"""
    now = time.time() if now_ep is None else now_ep
    delay_s = PROBE_BACKOFF_MIN * 60
    if next_reset:
        year = time.localtime(now).tm_year
        best: float | None = None
        for y in (year - 1, year, year + 1):
            try:
                ep = time.mktime(time.strptime(f"{y}-{next_reset}", "%Y-%m-%d %H:%M"))
            except ValueError:
                continue
            if ep >= now - 86400 and (best is None or ep < best):
                best = ep   # 就近年（含刚过去 <1d 的，防跨年误后移一年）取最近解释
        if best is not None:
            delay_s = min(max(best + PROBE_RESET_BUFFER_MIN * 60 - now,
                              PROBE_RESET_BUFFER_MIN * 60),
                          PROBE_RESET_MAX_DELAY_MIN * 60)
    return _ts(now + delay_s)


def record_probe(pool: str, verdict: str, code: int | None = None,
                 extra: dict | None = None) -> dict:
    """探测结果入账本：200→ok（探测通过即恢复）、429→depleted（续期退避）、
    #191 D depleted（200 但余额=0）→ depleted 不动 consec、401/403/其他→不改状态
    （凭据/路由问题≠额度耗尽），只记 last_probe 诊断。
    #246 口径收紧：403/404/5xx/不可达等端点异常→unstable（非 ok fail-closed），
    派单避开+排程半窗恢复探测；仅 auth_failed（401/体码鉴权失败）维持不改态
    （凭据问题≠端点不稳，误避让会让可用的池白白轮空）。"""
    if verdict == "ok":
        e = record_ok(pool)
    elif verdict == "rate_limited":
        e = record_429(pool)
    elif verdict == "depleted":
        st = load_state()
        e = entry(st, pool)
        e["state"] = "depleted"   # 余额实锤耗尽：consec_429 不动（非 429 证据）
        # #573 M-1：next_reset 对表+每次 depleted 判定都续期（旧口径仅空时设一次，
        # 过期永不续期=每 housekeep 空探，见 _depleted_probe_due docstring）
        e["recover_probe_due"] = _depleted_probe_due(
            ((extra or {}).get("balance") or {}).get("next_reset"))
        st[canon(pool)] = e
        save_state(st)
    elif is_endpoint_fail(verdict):
        st = load_state()
        e = entry(st, pool)
        e.update({"state": UNSTABLE_STATE, "last_fail": _ts()})
        # t281 F2：失败即续期探测排程（指数退避 30→60→120→240min 封顶，consec_fail
        # 计数，恢复 ok 清零）——旧口径仅空时排程，失败后 due 时刻停在过去=每轮重探
        # （opencodego http_404 实测 8.7h 连探 25 次）。depleted/429 半窗语义不变。
        cf = int(e.get("consec_fail") or 0) + 1
        delay = min(PROBE_BACKOFF_MIN * (2 ** min(cf - 1, 3)), PROBE_BACKOFF_MAX_MIN)
        e["consec_fail"] = cf
        e["recover_probe_due"] = _ts(time.time() + delay * 60)
        st[canon(pool)] = e
        save_state(st)
    else:
        st = load_state()
        e = entry(st, pool)
        st[canon(pool)] = e
        save_state(st)
    st = load_state()
    e = st[canon(pool)]
    e["last_probe"] = {"ts": _ts(), "verdict": verdict, "code": code, **(extra or {})}
    save_state(st)
    return e


# ── 写入源 3：轻量探测（不耗模型额度）────────────────────────────────
def _ssl_context() -> tuple[str, ssl.SSLContext]:
    """TLS 上下文：默认根不够时回退 Git 发行版 CA 包（2026-08-29 实测：本机 Python
    默认根验证不了 open.bigmodel.cn 链，Git mingw64 ca-bundle 150 根可过；baidu 可
    过=栈本身无恙）。解析结果缓存；MB_CA_BUNDLE 可显式指定。"""
    global _TLS_CTX
    if _TLS_CTX is not None:
        return _TLS_CTX
    import shutil
    dflt = ssl.create_default_context()
    cands = [os.environ.get("MB_CA_BUNDLE")]
    g = shutil.which("git")
    if g:
        cands.append(str(Path(g).resolve().parents[1] / "etc" / "ssl" / "certs" / "ca-bundle.crt"))
    cands.append(r"C:\Tools\PortableGit\mingw64\etc\ssl\certs\ca-bundle.crt")
    picked = ("default", dflt)
    for c in cands:
        if c and Path(c).exists():
            try:
                bctx = ssl.create_default_context(cafile=c)
                if len(bctx.get_ca_certs()) > len(dflt.get_ca_certs()):
                    picked = ("git-ca-bundle", bctx)
            except Exception:  # noqa: BLE001 — 坏包忽略，用默认
                pass
            break
    _TLS_CTX = picked
    return _TLS_CTX


_TLS_CTX: tuple[str, object] | None = None


def probe_pool(pool: str, api_key: str, base_url: str, timeout: int = 15) -> str:
    """GET 池端点分类（#184：能区分三态且不耗额度）。GLM anthropic 端点打 /v1/models；
    opencodego 的 baseURL 本身是 models 端点（直接用）。#191 D 口径收紧：**200 不再
    无条件 ok**——bigmodel 族拆 quota/limit 余额：TOKENS_LIMIT pct>=100 → depleted
    （修「200 只证连通非余额」假阳，2026-08-30 个人套餐已耗尽而探测 ok 的实锤）；
    opencodego 无余额接口，200 维持 ok（连通性口径）。请求带浏览器 UA（2026-08-30
    实测：无 UA 被 opencode.ai Cloudflare 1010 拦 403——#184 遗留问题的修复）。
    200 响应体甄别：bigmodel 鉴权失败不回 401 而回 200+success:false（实测体码
    1001），须拆包防假阳性 ok。返回 verdict：ok / rate_limited / auth_failed /
    depleted / http_<n> / unreachable。结果经 record_probe 入账本（#246 起
    http_<n>/unreachable 端点异常判 unstable，fail-closed 派单避开）。"""
    key = canon(pool)
    url = base_url.rstrip("/")
    if not url.endswith("/models"):
        url += "/v1/models"
    req = urllib.request.Request(url, headers={"User-Agent": PROBE_UA})
    req.add_header("Authorization", f"Bearer {api_key}")       # OpenAI/网关形态
    req.add_header("x-api-key", api_key)                       # anthropic 形态
    req.add_header("anthropic-version", "2023-06-01")
    tls_tag, ctx = _ssl_context()
    verdict, code, extra = "unreachable", None, {"tls": tls_tag}
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            code = resp.status
            verdict = "ok" if code == 200 else f"http_{code}"
            if code == 200:
                try:
                    payload = json.loads(resp.read()[:262144])
                    if payload.get("success") is False:
                        verdict = "auth_failed"
                        extra["body_code"] = payload.get("code")
                except ValueError:
                    pass
    except urllib.error.HTTPError as exc:
        code = exc.code
        verdict = {429: "rate_limited", 401: "auth_failed"}.get(code, f"http_{code}")
    except Exception:  # noqa: BLE001 — 网络不可达/TLS 失败不改状态，只记诊断
        pass
    # #191 D：bigmodel 族 200 过余额闸（quota/limit TOKENS_LIMIT pct>=100 → depleted）
    if verdict == "ok" and "bigmodel" in (base_url or "").lower():
        bal = _quota_limit(api_key, timeout=timeout)
        extra["balance"] = {k: bal.get(k) for k in
                            ("kind", "tokens_pct", "next_reset", "msg") if bal.get(k) is not None}
        if bal.get("kind") == "quota_limit":
            pct = bal.get("tokens_pct")
            if pct is not None and pct >= 100:
                verdict = "depleted"
            elif pct is not None:
                verdict = "ok"
            else:
                verdict = "balance_unknown"
        elif bal.get("kind") == "auth_failed":
            verdict = "auth_failed"   # quota/limit 侧鉴权失败优先于连通性 ok
        elif bal.get("kind") != "no_plan":
            # Models 200 proves connectivity, not remaining quota. Unknown
            # balance must not clear earlier depleted evidence or its schedule.
            verdict = "balance_unknown"
        # Explicit no_plan retains the existing connectivity-only policy.
    record_probe(key, verdict, code, extra)
    return verdict


# ── #191 A/B：余额 API 直连 + 账本入账 ────────────────────────────────
# 端点证据（2026-08-30 实测，app.asar 反证 + 直调回包）：
#   bigmodel 族  GET https://bigmodel.cn/api/monitor/usage/quota/limit（Bearer apiKey）
#     → 200 {code:200,data:{limits:[{type:TOKENS_LIMIT,percentage,nextResetTime?},...],level}}
#     / {code:500,msg:"当前用户不存在coding plan"}（team2 实测=确定性无套餐）
#   start-plan   GET https://zcode.z.ai/api/v1/zcode-plan/billing/balance?app_version=…
#     （Bearer JWT；config 内 JWT 已失效 400——客户端凭据库存新 token 且应用层加密，
#      余额权威源=客户端日志轮询 billing/balance 行，huddata.scan_usage_log 收）
#   opencodego   无余额接口（/zen/go/v1/{quota,usage,limits} 404 实测）；11 天窗口
#     提醒已随池退场删除（#301 增补 B，原 OPENCODEGO_EXPIRES 锚点一并撤销）
QUOTA_LIMIT_URL = "https://bigmodel.cn/api/monitor/usage/quota/limit"
START_PLAN_BALANCE_URL = ("https://zcode.z.ai/api/v1/zcode-plan/billing/balance"
                          "?app_version=3.10.1")
PROBE_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
BALANCE_TTL = 300                    # 5min 缓存（#191 B：挂 45s 周期防打爆）
_BAL_CACHE: dict[str, tuple[float, dict]] = {}


def _ms_ts(ms) -> str | None:
    """毫秒 epoch → "MM-DD HH:MM" 本地串（quota/limit nextResetTime 口径）。"""
    try:
        return time.strftime("%m-%d %H:%M", time.localtime(float(ms) / 1000))
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _quota_limit(api_key: str, timeout: int = 15) -> dict:
    """GET bigmodel quota/limit（Bearer apiKey）→ 解析 dict（不抛异常）：
    {kind: quota_limit|no_plan|auth_failed|rate_limited|http_<n>|unreachable,
     tokens_pct（TOKENS_LIMIT 最大百分比，None=无 limits）, next_reset, level, msg}。"""
    req = urllib.request.Request(QUOTA_LIMIT_URL,
                                 headers={"Authorization": f"Bearer {api_key}",
                                          "User-Agent": PROBE_UA})
    tls_tag, ctx = _ssl_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            body = json.loads(resp.read()[:262144])
    except urllib.error.HTTPError as exc:
        return {"kind": {429: "rate_limited", 401: "auth_failed"}.get(exc.code, f"http_{exc.code}")}
    except Exception:  # noqa: BLE001 — 网络/TLS 失败按 unreachable
        return {"kind": "unreachable", "url_host": "bigmodel.cn"}
    code = body.get("code")
    if code == 500 or body.get("success") is False:
        return {"kind": "no_plan" if "不存在coding plan" in (body.get("msg") or "")
                else ("auth_failed" if code in (401, 403) else "http_body"),
                "msg": (body.get("msg") or "")[:80]}
    limits = (body.get("data") or {}).get("limits") or []
    tokens = [lim for lim in limits if isinstance(lim, dict) and lim.get("type") == "TOKENS_LIMIT"]
    pct = max((int(lim.get("percentage") or 0) for lim in tokens), default=None)
    reset = next((_ms_ts(lim.get("nextResetTime")) for lim in tokens
                  if lim.get("nextResetTime")), None)
    return {"kind": "quota_limit", "tokens_pct": pct, "next_reset": reset,
            "level": (body.get("data") or {}).get("level")}


def _start_plan_balance(api_key: str, timeout: int = 15) -> dict:
    """GET zcode.z.ai billing/balance（Bearer JWT）。2026-08-30 实测：config 内 JWT
    （iat 08-05）已失效回 400 code=3001——失败也是确定性结论（note 注明权威源改走
    客户端日志轮询）；客户端若刷新 config JWT 后本函数自动恢复直调。"""
    req = urllib.request.Request(START_PLAN_BALANCE_URL,
                                 headers={"Authorization": f"Bearer {api_key}",
                                          "User-Agent": PROBE_UA})
    tls_tag, ctx = _ssl_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            body = json.loads(resp.read()[:262144])
    except urllib.error.HTTPError as exc:
        note = f"直调 HTTP {exc.code}（config 内 JWT 失效即 400/3001 实测形态）"
        return {"kind": "stale_jwt" if exc.code == 400 else f"http_{exc.code}",
                "note": note, "source_hint": "client_log"}
    except Exception:  # noqa: BLE001
        return {"kind": "unreachable", "note": "网络不可达", "source_hint": "client_log"}
    if body.get("code") != 0:
        return {"kind": "http_body", "note": f"体码 {body.get('code')}",
                "source_hint": "client_log"}
    bals = body.get("balances") or []
    units = bals[0] if bals else {}
    return {"kind": "units", "total_units": int(units.get("total_units") or 0),
            "used_units": int(units.get("used_units") or 0),
            "remaining_units": int(units.get("remaining_units") or 0),
            "expires_at": _ms_ts((units.get("expires_at") or 0) * 1000)}


def fetch_balance(provider: str, v2cfg: dict | None = None,
                  timeout: int = 15, force: bool = False) -> dict:
    """#191 A：三类池余额直连（5min TTL 缓存；不抛异常）。返回摘要 dict：
    {pool, ts, kind, tokens_pct?, next_reset?, expires_at?, note?, source}。
    分派：opencodego→无接口常量（不空耗请求）；bigmodel 族→_quota_limit；
    start-plan→_start_plan_balance（失败回退客户端日志源）。其余池按 baseURL
    归入 bigmodel 族（team1/team2 同端点实测 200）。"""
    key = canon(provider)
    if CODEX_BACKEND:
        return {"pool": key, "ts": _ts(), "kind": "unsupported",
                "note": "Codex 后端不读取 ZCode 额度；请在 Codex 查看额度"}
    now = time.time()
    hit = _BAL_CACHE.get(key)
    if not force and hit and now - hit[0] < BALANCE_TTL:
        return hit[1]
    opts = pool_opts(key, v2cfg)
    if opts is None:
        out = {"pool": key, "ts": _ts(), "kind": "none", "note": "v2 config 无凭据"}
    elif "start-plan" in key:
        bal = _start_plan_balance(opts["apiKey"], timeout=timeout)
        out = {"pool": key, "ts": _ts(), "source": "api", **bal}
        if bal.get("kind") != "units":
            out.setdefault("note", "余额权威源=客户端日志轮询（huddata.scan_usage_log）")
    else:
        bal = _quota_limit(opts["apiKey"], timeout=timeout)
        out = {"pool": key, "ts": _ts(), "source": "api", **bal}
        if bal.get("kind") == "no_plan":
            out["note"] = bal.get("msg") or "该账号无 coding plan"
    _BAL_CACHE[key] = (now, out)
    return out


def record_balance(bal: dict) -> dict:
    """#191 B：余额证据入账本（fetch_balance 回包 → last_balance 摘要 + 状态裁决）：
    quota_limit pct>=100 → depleted（数据驱动徽标，不靠 429 事后）；0<=pct<100 → ok；
    其余 kind 不改状态（宁 unknown 勿误报）。返回账本条目。"""
    key = canon(bal["pool"])
    st = load_state()
    e = entry(st, key)
    e["last_balance"] = {k: bal.get(k) for k in
                         ("ts", "kind", "tokens_pct", "next_reset", "expires_at",
                          "days_left", "total_units", "used_units", "remaining_units",
                          "level", "note") if bal.get(k) is not None}
    pct = bal.get("tokens_pct") if bal.get("kind") == "quota_limit" else None
    if pct is not None and pct >= 100:
        e["state"] = "depleted"
        # #573 M-1：next_reset 对表。#593 收紧：due 单调不推迟——本函数挂在 HUD
        # 45s poll/5min TTL 余额轮询上高频入账，而 _depleted_probe_due 以 now 为
        # 基准（缺 reset 回退 30min/远期 reset 24h 封顶），M-1 首版「每次判定都
        # 续期」无条件复写 = 每 5min 重算把 due 永远推在未来 30min/24h 处（永不到
        # 期），且 record_429 排下的 30min 半窗被远期 reset 复写成 24h。新口径：仅
        # 旧 due 空/无效或新值**更早**时写（next_reset 提前/首判照常生效）；推迟
        # 只允许发生在真正探测路径 record_probe（探测退避续期），余额轮询永不推迟
        # 恢复探测——相同余额每 5min 重复入账，到 30min/24h 仍进 due_probe_pools。
        new_due = _depleted_probe_due(bal.get("next_reset"))
        old_due = _parse_ts(e.get("recover_probe_due") or "")
        if old_due <= 0 or _parse_ts(new_due) < old_due:
            e["recover_probe_due"] = new_due
    elif pct is not None:
        e.update({"state": "ok", "last_ok": _ts(), "consec_429": 0,
                  "recover_probe_due": ""})
    st[key] = e
    save_state(st)
    return e


def refresh_balances(pools: list[str] | None = None, v2cfg: dict | None = None,
                     force: bool = False) -> list[str]:
    """#191 B：轮询刷新（HUD 45s poll 线程/spawn quota-probe 调）——逐池
    fetch_balance+record_balance。返回人读动作行（状态被余额证据改写的池才出行，
    零变化零噪音）。本函数做网络 IO：只允许后台线程调。"""
    if CODEX_BACKEND:
        return ["BALANCE unavailable（Codex 后端请在 Codex 查看额度）"]
    lines = []
    for p in (pools if pools is not None else GLM_POOLS):
        try:
            before = entry(load_state(), p)["state"]
            e = record_balance(fetch_balance(p, v2cfg=v2cfg, force=force))
            if e["state"] != before:
                mark = "🔴 depleted" if e["state"] == "depleted" else "🟢 ok"
                lines.append(f"BALANCE {POOL_LABELS.get(p, p)} → {mark}"
                             f"（余额 API 数据驱动）")
        except Exception as exc:  # noqa: BLE001 — 单池失败不阻断其余池
            lines.append(f"BALANCE {POOL_LABELS.get(p, p)} 异常: {exc!r}")
    return lines


def due_probe_pools(st: dict | None = None, now: float | None = None) -> list[str]:
    """半窗探测到期名单：depleted/unstable 且 recover_probe_due <= now（未排程视作
    到期）——#246 起 unstable 池同样进恢复探测队列，探测 200 即回队。"""
    now = now if now is not None else time.time()
    st = st if st is not None else load_state()
    return [p for p in ALL_POOLS
            if (st.get(p) or {}).get("state") in ("depleted", UNSTABLE_STATE)
            and _parse_ts((st.get(p) or {}).get("recover_probe_due", "")) <= now]


def quota_gate_actions(st: dict | None = None) -> tuple[list[str], list[str]]:
    """#184 D：gate 报警行。返回 (urgent, normal)——全池耗尽进 urgent（调用方置顶），
    单池 depleted/unstable 进 normal 追加；零耗尽且零端点异常返回两个空表（零噪音）。
    #301 增补 B：DeepSeek 备胎退场——全部 GLM 池耗尽即「派单将失败」直达（无兜底可
    言，请协调人补额度/查 provider）；#246：unstable（端点异常）单列 normal 提示行
    （🟠），不计入 depleted 语义——端点不稳≠额度耗尽，误报污染额度页与协调人告警。"""
    st = st if st is not None else load_state()
    depleted = [p for p in GLM_POOLS if (st.get(p) or {}).get("state") == "depleted"]
    unstable = [p for p in GLM_POOLS if (st.get(p) or {}).get("state") == UNSTABLE_STATE]
    normal = []
    if depleted:
        detail = "; ".join(f"{POOL_LABELS.get(p, p)} 429@{(st.get(p) or {}).get('last_429', '?')[11:16]}"
                           f"(连{(st.get(p) or {}).get('consec_429', 0)}次)" for p in depleted)
        if len(depleted) == len(GLM_POOLS):
            return ([f"🔴 QUOTA-DEPLETED: 全部 GLM 池额度耗尽 [{detail}]——"
                     "派单将失败，请协调人补充额度/检查 provider"
                     "（#301 增补 B：DeepSeek 备胎已退场，无兜底）"], [])
        normal.append(f"QUOTA-DEPLETED: 池耗尽 [{detail}]——spawn 已自动避开，housekeep 半窗探测恢复")
    for p in unstable:
        e = st.get(p) or {}
        pv = (e.get("last_probe") or {}).get("verdict") or "端点异常"
        normal.append(f"🟠 POOL-UNSTABLE: {POOL_LABELS.get(p, p)} 端点异常（probe {pv}"
                      f"@{(e.get('last_fail') or '?')[11:16]}）——spawn 已自动避开，"
                      f"半窗探测恢复后自动回队")
    return [], normal


# ── #191 C：opencodego 11 天窗口倒计时提醒 ─────────────────────────────
#（#301 增补 B 作废移除：opencodego/DeepSeek 退场——OPENCODEGO_EXPIRES/WINDOW_WARN_DAYS/
# opencodego_days_left/opencodego_window_note 整块删除；patrol gate 同步撤该提醒行）


# ── 写入源 1/2：spawn/recover 派单观察器 ───────────────────────────────
def observe_async(pool: str, log_path: Path, delay: int = OBSERVE_DELAY_S) -> bool:
    """派单后拉起 detached 观察器（pythonw 无窗；失败只报 False 不阻断派单）。
    子进程环境透传当前账本路径（MB_QUOTA_STATE）——父进程若被沙箱重定向，
    子进程写同一账本而非落回真实路径。"""
    exe = Path(sys.executable).with_name("pythonw.exe")
    if not exe.exists():
        exe = Path(sys.executable)
    env = {**os.environ, "MB_QUOTA_STATE": str(PATH)}
    try:
        subprocess.Popen(
            [str(exe), str(Path(__file__).resolve()), "observe", canon(pool), str(log_path),
             "--delay", str(delay)],
            env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return True
    except OSError:
        return False


def scan_log(log_text: str) -> tuple[str, bool]:
    """日志判读：返回 (判定, 是否有证据)——429 签名优先（铁证），其次模型输出迹象；
    两者皆无=证据不足（调用方不动状态）。"""
    if LOG_429_RE.search(log_text):
        return "depleted", True
    if OUTPUT_SIGNS_RE.search(log_text):
        return "output", True
    return "silent", False


def cmd_observe(pool: str, log_path: str, delay: int) -> None:
    """观察器入口（detached 子进程）：睡到 delay 后扫本会话日志并落账本。
    任何异常静默退出——观察是尽力而为，绝不反过来杀伤派单主流程。"""
    try:
        time.sleep(max(0, delay))
        text = Path(log_path).read_text(encoding="utf-8", errors="replace")[:2_000_000]
        verdict, _ = scan_log(text)
        if verdict == "depleted":
            record_429(pool)
        elif verdict == "output":
            record_output(pool)
    except Exception:  # noqa: BLE001 — 尽力而为
        pass


def main() -> int:
    if len(sys.argv) >= 4 and sys.argv[1] == "observe":
        delay = int(sys.argv[sys.argv.index("--delay") + 1]) if "--delay" in sys.argv else OBSERVE_DELAY_S
        cmd_observe(sys.argv[2], sys.argv[3], delay)
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
