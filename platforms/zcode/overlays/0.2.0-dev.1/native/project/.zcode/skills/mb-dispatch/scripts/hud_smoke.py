"""hud_smoke — HUD 渲染冒烟（工单 #326 REWORK-3 发现四入仓：自检可复跑产物）。

桩快照直灌 Hud.render_side()/render_top()（真 Tk 画布、窗口 withdraw 不闪现，
零网络零真实账本；_balance_refresh 打桩防余额 API 副作用），断言五组制+失联
两态+交付态呈现的画布级锚点。

锚点基线（T3 R1-R8，REWORK-2 冒烟版入仓）+ REWORK-3 新增：
  N1 优先序统一——矛盾输入（lost+delivered 并存）时 delivered 恒胜（发现一）
  N2 顶栏紧凑行同判据（发现一：mark/标题色/右标三处）
  N3 审查组行交付态呈现（发现三：⚠违规徽标不让位）
#446 REWORK-1 新增（2026-09-04）：
  R8a 构成条删除（必修②）/ R8b ⛔未标迁状态行尾缀 / R8c 派单模式常驻行（必修①）
  R8d-e 工人节默认折叠成一行、折叠态无明细（必修②）
  W1-W5 工人节展开态：折叠行反转/明细行/交付态/失联分级（R5/R6/N1 随迁展开态验）
  P1-P5 计划 Tab：id 与 issue 不重叠/右缘不溢出/超宽截断 …+悬停绑定（必修③）
#455 新增（2026-09-04，协调人令「重叠永久解决」）：
  Z 零重叠不变量门——常规快照+对撞夹具（超长中文标题/超长徽标/最大宽度芯片/
    极端续写态）渲染五 Tab（看板/已合/计划/额度/用量）+顶栏，全画布非空 text
    item bbox 两两求交，任意交叠面积>0 即 FAIL——今后任何改动引入重叠=自检红，
    不再靠人眼发现；续写变宽走 _pulse_tick 重测路径后再验一次。
#455 REWORK-1 增补④（2026-09-04）：
  工人节整节删除——R8d-e/W1-W4 工人节锚退役，改 W0 恒否认锚（板面无工人节
  折叠行/明细行）；「已完席 N ▸」升独立节（D1 折叠行/D2 展开明细锚）；
  T1 工单卡 tooltip 断言（_card_tip 含 branch=/sid=，工人节删除后唯一入口）。
#599 新增（2026-09-11，主窗最小化跟随+REWORK-1 取消置顶）：
  F1 跟随状态机四象限（host_follow_action 纯函数）
  F2 退化路径采样（探不到主窗→desktop_visible 落 flag，桌面可见→藏）
  F3 主窗 IsIconic 采样（真实句柄+注入，不真动系统窗口）
  F4 主线程消费 withdraw/deiconify 分支（deiconify 打桩防冒烟闪窗）
  F5 zcode_windows/zcode_rect 枚举单源重构契约（停靠几何不回归）
  F6 需求②取消 always-on-top（构造后 root topmost=0）

用法：python hud_smoke.py（全过 exit 0；任一失败 exit 1 并列 [FAIL] 清单）。
行级定位用画布 tag（r<单号>），点级断言查 oval fill 与 _pulse 注册（静态蓝点
不进脉冲表）。python huddata.py --selftest 仍为数据层自检入口，两者互补。
"""
import json
import sys
import tempfile
import time
from pathlib import Path

import hud
import huddata

_SUPPORTED = all(hasattr(hud, name) for name in ("C_TEXT", "C_AMBER", "C_BLUE", "Hud"))
C_TEXT, C_AMBER, C_BLUE = (getattr(hud, name, "") for name in
                           ("C_TEXT", "C_AMBER", "C_BLUE"))
G = getattr(huddata, "GROUPS", ())

# 计划 Tab 桩（#446 REWORK-1 必修③：短/超长/空 issue 三形态）——经 hud.load_plan 注入
PLAN_STUB = {"phases": [
    {"name": "P1 短行", "items": [
        {"id": "M-1", "status": "done", "issue": "短备注"},
        {"id": "M-2", "status": "running",
         "issue": "超长备注" * 20 + "尾——调度席增补越写越长的历史形态复现"},
    ]},
    {"name": "P2 空备注", "items": [
        {"id": "T-1", "status": "pending", "issue": ""},
    ]},
]}


def tk(num, title, state, dom, **kw):
    d = {"num": num, "title": title, "state": state, "chip": "", "chip_short": "",
         "tier": "", "worker_tip": "", "grace": False, "lost": False,
         "delivered": False, "dir": False, "log": False, "branch": "",
         "badge": "", "badge_warn": False, "dom": dom}
    d.update(kw)
    return d


def wk(num, branch, **kw):
    d = {"num": num, "title": "席", "model": "GLM-5.3-Flash", "ms": "Flash",
         "src": "BM-Plan", "src_full": "BigModel - Coding Plan",
         "chip": "BM-Plan · GLM-5.3-Flash · max", "chip_short": "BM-Plan·Flash·max",
         "worker_tip": "t", "tier": "T1", "review": False, "review_of": num,
         "thought": "max", "channel": "env", "alive": False, "delivered": False,
         "grace": False, "lost": False, "exit_ep": 1.0, "dur": 3600,
         "start_ep": 1.0, "branch": branch, "sid": "s" + num, "status": "running",
         "finished": False, "pool": "BM", "end_ep": 0.0, "end_txt": "",
         "dir": False, "log": False}
    d.update(kw)
    return d


def build_snap():
    tks = {g: [] for g in G}
    tks["exec_prod"].append(tk("320", "产品单（交付回执形·标签滞后）", "S-执行中", "prod",
                               delivered=True, chip="BM-Plan · GLM-5.3-Flash · max",
                               tier="T1"))
    tks["exec_tool"].append(tk("330", "工具单（无回执·真失联）", "S-执行中", "tool",
                               lost=True, chip="BM-Plan · GLM-5.3-Flash · max"))
    # N1 矛盾输入：lost+delivered 并存（防御锚——修后 delivered 恒胜）
    tks["exec_tool"].append(tk("334", "工具单（矛盾输入：lost+delivered）", "S-执行中",
                               "tool", lost=True, delivered=True))
    tks["review"].append(tk("318", "产品单（待审·已贴回执）", "S-审查", "prod",
                            delivered=True, badge="⏳证据包已贴·等我裁决"))
    # N3b ⚠违规徽标不让位：badge_warn 优先于交付态标签
    tks["review"].append(tk("317", "产品单（待审·违规+已贴回执）", "S-审查", "prod",
                            delivered=True, badge="⚠全链无T3证据包", badge_warn=True))
    tks["queue"].append(tk("322", "【待协调人决策】排队单", "S-排队", "tool"))
    workers = [
        wk("330", "t330-work", lost=True, exit_ep=1.0),
        wk("319", "t319-work", delivered=True),   # REWORK 回执形席
        wk("334", "t334-work", delivered=True),
    ]
    counts = {g: len(tks[g]) for g in G}
    # #446 REWORK-1：blocked/unlabeled 非零桩（状态行尾部小字「⛔N · 未标N」锚）
    counts.update({"decision": 1, "blocked": 2, "unlabeled": 1, "merged": 0,
                   "workers_alive": 0, "workers_total": 3, "workers_done": 0})
    return {"sync_t": "12:00:00", "board_ok": True, "tickets": tks,
            "workers": workers, "workers_done": [], "counts": counts,
            "qstate": {}, "usage": {"ok": False, "note": "stub"},
            "review_stat": {"running": 0, "waiting": 0, "violation": 1},
            "heartbeat": {"state": "none"},
            # #446 REWORK-1 必修①：模式行数据源（后台 hud_snap 采集形态桩）
            "dmode": {"mode": "flash-all", "since": "2026-09-04 19:00:00",
                      "label": "Flash 全干（B）· 已跑 1.5h"}}


# ── #455 零重叠不变量门·对撞夹具 ─────────────────────────────────────
LONG_CN = "霉凝黏包魑魅魍魉饕餮" * 24   # 192 全角超长中文标题（协调人 09-04 截图同态）


def build_snap2():
    """对撞夹具快照：超长中文标题/超长徽标/最大宽度芯片/极端续写态（999h）/长
    分支名/长 sid——五 Tab 与顶栏渲染全走这份数据验零重叠。#444 卡 worker_tip
    按 huddata 增补④形态（尾补 branch=/sid=）供 T1 tooltip 断言。"""
    tks = {g: [] for g in G}
    tks["exec_prod"].append(tk("444", LONG_CN + "：超长副题段" + LONG_CN, "S-执行中",
                               "prod", delivered=True, dir=True, log=True,
                               chip="BM-Plan · GLM-5.3-Flash · max", tier="T1",
                               branch="t455-hud-pixel-fit-very-long-branch-name",
                               worker_tip=("BigModel - Coding Plan · GLM-5.3-Flash · "
                                           "reasoning=max · env"
                                           " · branch=t455-hud-pixel-fit-very-long-branch-name"
                                           " · sid=sess_t455_collision_fixture_extreme_long")))
    tks["exec_tool"].append(tk("416", LONG_CN, "S-执行中", "tool", lost=True,
                               chip="BM-API · GLM-5.3 · high"))
    tks["review"].append(tk("417", LONG_CN, "S-审查", "prod",
                            badge="⏳超长证据包徽标" * 8))
    tks["review_live"].append(tk("418", LONG_CN + "：审核中超长", "S-审查", "prod"))
    tks["queue"].append(tk("419", LONG_CN, "S-排队", "tool"))
    tks["merged"].append(tk("420", LONG_CN + "：已合超长标题段", "S-已合", "prod"))
    workers = [
        wk("444", "t455-hud-pixel-fit-very-long-branch-name", alive=True,
           start_ep=time.time() - 999 * 3600, dur=999 * 3600,
           sid="sess_t455_collision_fixture_extreme_long"),
        wk("417", "t417-review", review=True, alive=True,
           start_ep=time.time() - 555 * 3600, dur=555 * 3600),
        wk("416", "t416-work", lost=True, exit_ep=1.0),
        wk("421", "t421-work", grace=True,
           exit_ep=time.time() - 777 * 3600),
    ]
    counts = {g: len(tks[g]) for g in G}
    counts.update({"decision": 2, "blocked": 3, "unlabeled": 2,
                   "workers_alive": 2, "workers_total": 4, "workers_done": 1})
    return {"sync_t": "12:00:00", "board_ok": True, "tickets": tks,
            "workers": workers,
            "workers_done": [wk("399", "done-branch-long-name",
                                pool="BM-PLAN-SUPER-LONG-POOL",
                                end_txt="2026-09-04 21:44:55")],
            "counts": counts,
            "qstate": {}, "usage": USAGE2,
            "review_stat": {"running": 1, "waiting": 2, "violation": 1},
            "heartbeat": {"state": "ok", "round": "gate-20260904-2144", "ver": "3.44"},
            "dmode": {"mode": "tier", "since": "2026-09-04 19:00:00",
                      "label": "按难度分（A）· 已跑 2.5h"}}


USAGE2 = {"ok": True, "asOf": "2026-09-04 21:44:00",
          "today": {"total": 987654321, "calls": 4321,
                    "providers": [
                        {"name": "BM-PLAN-SUPER-LONG-SEGMENT-NAME", "tok": 999999999,
                         "calls": 999, "avg": 999999, "cachePct": 88, "issues": 12,
                         "full": "超长来源全称" * 10},
                        {"name": "BM-API", "tok": 123456, "calls": 7, "avg": 17636,
                         "cachePct": 50, "issues": 0, "full": "BigModel API"}],
                    "models": [
                        {"name": "GLM-5.3-WITH-EXTREMELY-LONG-SUFFIX-NAME", "tok": 8e5,
                         "calls": 66, "avg": 12121, "cachePct": 33, "issues": 3},
                        {"name": "GLM-5.3-Flash", "tok": 4e4, "calls": 4, "avg": 1e4,
                         "cachePct": 0, "issues": 0}],
                    "roles": [
                        {"name": "T3-REVIEWER-ULTRA-LONG-ROLE-NAME", "tok": 7e5,
                         "calls": 11, "avg": 63636, "cachePct": 10, "issues": 1},
                        {"name": "T1", "tok": 900, "calls": 1, "avg": 900,
                         "cachePct": 0, "issues": 0}]},
          "yesterday": {"total": 123456789, "calls": 123, "providers": [],
                        "models": [], "roles": []},
          "last7": {"total": 9999999999, "calls": 9999, "providers": [],
                    "models": [], "roles": []}}

QUOTA2 = [
    {"key": "p1", "canon": "p1", "label": "超长池显示名称" * 6, "full": "全称" * 40,
     "has_key": True, "ent": "available", "run_state": "depleted",
     "run_detail": {"last_429": "2026-09-04 12:34:56"},
     "usage": {"GLM-5.3-FLASH-WITH-VERY-LONG-SHOW-NAME": {
         "used_units": 299000000, "total_units": 300000000,
         "remaining_units": 1000000, "expires_at": "2026-09-30"}},
     "balance": {}, "runs_used_m": 999.9},
    {"key": "p2", "canon": "p2", "label": "配额真值池", "full": "f", "has_key": True,
     "ent": "", "run_state": "unknown", "run_detail": {}, "usage": {},
     "balance": {"kind": "quota_limit", "tokens_pct": 85, "next_reset": "05:00"},
     "runs_used_m": 0},
    {"key": "p3", "canon": "p3", "label": "BM-API", "full": "f", "has_key": True,
     "ent": "available", "run_state": "ok", "run_detail": {}, "usage": {},
     "balance": {"kind": "no_plan"}, "runs_used_m": 0},
    {"key": "p4", "canon": "p4", "label": "有效期池", "full": "f", "has_key": True,
     "ent": "available", "run_state": "ok", "run_detail": {}, "usage": {},
     "balance": {"kind": "none", "expires_at": "2026-09-30", "days_left": 26},
     "runs_used_m": 0},
    {"key": "p5", "canon": "p5", "label": "工人聚合池", "full": "f", "has_key": True,
     "ent": "", "run_state": "unstable", "run_detail": {}, "usage": {},
     "balance": {"kind": "none"}, "runs_used_m": 42.5},
    {"key": "p6", "canon": "p6", "label": "未配置池", "full": "f", "has_key": False,
     "ent": "", "run_state": "unknown", "run_detail": {}, "usage": {},
     "balance": {}, "runs_used_m": 0},
    {"key": "p7", "canon": "p7", "label": "零额度池", "full": "f", "has_key": True,
     "ent": "", "run_state": "unknown", "run_detail": {},
     "usage": {"GLM-5.3": {"used_units": 1.5e6, "total_units": 0,
                           "remaining_units": 0, "expires_at": ""}},
     "balance": {}, "runs_used_m": 0},
]


def no_overlap(h, fails, where, v_tol=2):
    """#455 零重叠不变量门：当前画布全部非空 text item bbox 两两求交——同 Tab
    内任意两 text 交叠即 FAIL（单字符标记/图标同样在列——改动挤到它们一样是
    重叠）。容差口径：Tk text bbox=字体行距盒（YaHei 含内部 leading——实测
    FT_AUX 盒高 16px 而既有行距 14px，2px 差为盒空隙而非墨迹重叠），故垂直
    内缩 v_tol 吸收盒空隙=墨迹判定；水平零容差——#444 类叠印（水平相侵且全高
    相交）必红。此后任何引入重叠的改动=自检红，不再靠人眼发现。"""
    cv = h.cv
    bbs = []
    for i in cv.find_all():
        if cv.type(i) != "text":
            continue
        txt = cv.itemcget(i, "text")
        if not txt.strip():
            continue
        bb = cv.bbox(i)
        if bb:
            bbs.append((bb, txt))
    for a in range(len(bbs)):
        (x1, y1, x2, y2), ta = bbs[a]
        for b in range(a + 1, len(bbs)):
            (X1, Y1, X2, Y2), tb = bbs[b]
            ox = min(x2, X2) - max(x1, X1)
            oy = min(y2 - v_tol, Y2 - v_tol) - max(y1 + v_tol, Y1 + v_tol)
            if ox > 0 and oy > 0:
                fails.append(f"Z[{where}] 文字交叠 {ox}x{oy}px：「{ta[:24]}」×「{tb[:24]}」")


def fresh_render(h, top=False):
    """桩路径渲染前清屏——生产 render() 全量分支本就 delete("all")，直调
    render_side/render_top 的桩补齐同款语义（防两次渲染叠加同文本自撞假阳性）。"""
    h.cv.delete("all")
    (h.render_top if top else h.render_side)()


class StubStore:
    def __init__(self, snap=None):
        self._snap = snap                # #455：对撞夹具快照按实例注入

    def snapshot(self):
        return self._snap if self._snap is not None else SNAP

    def poll_board(self):
        pass

    def poll_workers(self):
        pass

    def poll_usage(self, force=False):
        pass


def texts_of(cv, tag=None):
    items = cv.find_withtag(tag) if tag else cv.find_all()
    return [(cv.type(i), cv.itemcget(i, "text"), cv.itemcget(i, "fill"))
            for i in items if cv.type(i) == "text"]


def all_texts(cv):
    return [t for _, t, _ in texts_of(cv)]


def check_board(h, fails):
    """看板 Tab 常规锚（增补④改版）：R1-R4 基线/R8a-c/W0 工人节已删恒否认/
    N1 交付恒胜（看板卡常画）/N3 审查组交付态/D0 已完席空守卫。"""
    cv = h.cv
    at = all_texts(cv)

    def need(sub, why):
        if not any(sub in t for t in at):
            fails.append(f"{why}: 画布无「{sub}」")

    def deny(sub, tag, why):
        if any(sub in t for _, t, _ in texts_of(cv, tag)):
            fails.append(f"{why}: 行内不应出现「{sub}」")

    # ── R1-R4 基线（组头/排队行）──
    need("运行·开发 1", "R1 组头·运行·开发")
    need("运行·工具 2", "R2 组头·运行·工具（330+334）")
    need("排队 1", "R3 组头·排队")
    need("【待协调人决策】排队单", "R4 待决前缀单落排队组行")
    # R5 双形正则（数据层级，与画布无关）
    if not (huddata.DELIVERED_RE.match("## 工单 #319 交付回执")
            and huddata.DELIVERED_RE.match("## 工单 #319 REWORK 回执")
            and huddata.DELIVERED_RE.match("## 工单 #305 返工回执")):
        fails.append("R5a DELIVERED_RE 双形/返工变体未命中")
    need("⚠ 工人失联", "R7 板面执行卡真失联行（#330）")
    # ── R8 → #446 REWORK-1：构成条删除+状态行尾缀+模式行 ──
    if any("工单构成" in t for t in at):
        fails.append("R8a 构成条应已删除（#446 REWORK-1 必修②）")
    need("⛔2 · 未标1", "R8b ⛔阻塞/未标 迁状态行尾部小字（零计数不显示形态）")
    need("派单模式：Flash 全干（B）· 已跑 1.5h", "R8c 派单模式常驻行（必修①）")
    # ── 增补④：工人节整节删除（W0 恒否认锚——折叠行/明细行/空态全不出现）──
    if any("席（跑" in t for t in at):
        fails.append("W0a 工人节折叠行应已删除（增补④）")
    if any("#330 BM-Plan" in t for t in at):
        fails.append("W0b 工人明细行应不存在（增补④；#330 非审查席）")
    if any("无工人会话" in t for t in at):
        fails.append("W0c 工人节空态文案应随节删除（顶栏薄条空态除外——本态不涉及）")
    if any("已完席" in t for t in at):
        fails.append("D0 已完席折叠行空守卫：无已完席不占位（SNAP workers_done=0）")
    # ── N3 审查组行交付态呈现（发现三；看板区行）──
    if not any("已交付·待终裁" in t for _, t, _ in texts_of(cv, "r318")):
        fails.append("N3 审查组行（#318 已贴回执）应显「已交付·待终裁」")
    if not any("⚠全链无T3证据包" in t for _, t, _ in texts_of(cv, "r317")):
        fails.append("N3b ⚠违规徽标应保留（不让位给交付态标签）")
    deny("已交付·待终裁", "r317", "N3b 违规行交付标签")
    # ── N1 优先序统一（发现一；执行卡 #334 看板常画）──
    n1 = any("已交付·待终裁" in t for _, t, _ in texts_of(cv, "r334"))
    if not n1:
        fails.append("N1 卡内右标应显「已交付·待终裁」")
    deny("⚠ 工人失联", "r334", "N1 右标")
    t334 = [(t, f) for _, t, f in texts_of(cv, "r334") if t.startswith("#334")]
    if not t334 or t334[0][1] == C_AMBER:
        fails.append("N1 标题色应非琥珀（delivered 恒胜）")
    ovals = [i for i in cv.find_withtag("r334") if cv.type(i) == "oval"]
    if not ovals or cv.itemcget(ovals[0], "fill") != C_BLUE:
        fails.append("N1 脉冲点应为静态蓝（delivered）")
    if ovals and ovals[0] in h._pulse:
        fails.append("N1 delivered 点不应注册脉冲")


def check_plan(h, fails):
    """#446 REWORK-1 必修③：计划 Tab——id 与 issue 不重叠/右缘不溢出/超宽截断+悬停。"""
    cv = h.cv
    right_lim = h.W - hud.SP3

    def row_items(tag):
        return {cv.itemcget(i, "text"): cv.bbox(i)
                for i in cv.find_withtag(tag) if cv.type(i) == "text"}

    for tag, idtxt, trunc in (("pl0_0", "M-1", False), ("pl0_1", "M-2", True)):
        items = row_items(tag)
        idbb = items.get(idtxt)
        if idbb is None:
            fails.append(f"P1 {tag} 缺 id 文本")
            continue
        icons = ("🟢", "✅", "⛔", "⏳", "❓", idtxt)
        iss = [t for t in items if t not in icons]
        if trunc:
            if not iss or not iss[0].endswith("…"):
                fails.append(f"P2 {tag} 超长 issue 应以 … 截断（实测：{iss}）")
                continue
            if items[iss[0]][2] > right_lim:
                fails.append(f"P2 {tag} 截断后仍溢出右缘（{items[iss[0]][2]}>{right_lim}）")
        if iss:
            if items[iss[0]][0] < idbb[2] + 7:   # 8px 间距（1px 容差）
                fails.append(f"P3 {tag} issue 左缘压过 id 列（{items[iss[0]][0]}"
                             f"<{idbb[2] + 7}）——重叠回归")
            if items[iss[0]][2] > right_lim:
                fails.append(f"P3 {tag} issue 右缘溢出（{items[iss[0]][2]}>{right_lim}）")
    # 空备注行：无 issue 文本、无异常
    if any("None" in t for t in all_texts(cv)):
        fails.append("P4 空备注不应渲染出 None 文本")
    # 悬停全文绑定（#211 组件：_hover_row+_tip_bind 都挂行 tag）
    for tag in ("pl0_0", "pl0_1"):
        if not cv.tag_bind(tag):
            fails.append(f"P5 {tag} 行悬停绑定缺失（截断不丢信息）")


def check_top(h, fails):
    """N2 顶栏紧凑行同判据（发现一：mark/标题色/右标）。"""
    cv = h.cv

    def need(sub, why):
        if not any(sub in t for t in all_texts(cv)):
            fails.append(f"{why}: 顶栏画布无「{sub}」")

    def deny(sub, tag, why):
        if any(sub in t for _, t, _ in texts_of(cv, tag)):
            fails.append(f"{why}: 顶栏行内不应出现「{sub}」")

    need("⚠工人失联", "N2 顶栏真失联行（#330）")
    need("已交付·待终裁", "N2 顶栏矛盾输入行→已交付（#334）")
    deny("⚠工人失联", "r334", "N2 右标")
    marks = [(t, f) for _, t, f in texts_of(cv, "r334") if t == "●"]
    if not marks or marks[0][1] != C_BLUE:
        fails.append("N2 顶栏 mark 应为蓝●（delivered）")


def main():
    if not _SUPPORTED:
        print("HUD visual smoke unsupported by this candidate", file=sys.stderr)
        return 2
    global SNAP
    SNAP = build_snap()
    hud.Hud._balance_refresh = lambda self: None   # 冒烟零副作用（不打余额 API）
    hud.Store = StubStore
    real_find_host = hud.find_host_hwnd     # #599：F5 契约锚用真探针（先存后桩）
    hud.find_host_hwnd = lambda: 0          # #599：冒烟零环境依赖（不探真主窗）
    hud.desktop_visible = lambda: False
    fails: list[str] = []

    # ── 侧栏·看板 Tab：常规快照（增补④：工人节已删·已完席独立节空守卫）──
    h = hud.Hud()
    h.root.withdraw()
    h._snap = SNAP
    fresh_render(h)
    check_board(h, fails)
    no_overlap(h, fails, "side/board")             # #455 Z 门（常规快照同验）
    h.root.destroy()

    # ── 侧栏·计划 Tab：必修③ 截断/不重叠/悬停 ──
    orig_load_plan = hud.load_plan
    hud.load_plan = lambda: PLAN_STUB
    h3 = hud.Hud()
    h3.root.withdraw()
    h3._snap = SNAP
    h3.tab = hud.Hud.TAB_PLAN
    fresh_render(h3)
    check_plan(h3, fails)
    no_overlap(h3, fails, "side/plan")
    h3.root.destroy()

    # ── 顶栏形态（N2）──
    h2 = hud.Hud()   # 顶栏形态独立实例（N2）
    h2.root.withdraw()
    h2._snap = SNAP
    h2.mode, h2.tab, h2.top_expanded, h2.W = "top", hud.Hud.TAB_BOARD, True, 900
    fresh_render(h2, top=True)
    check_top(h2, fails)
    no_overlap(h2, fails, "top/n2")
    h2.root.destroy()

    # ── #455 Z 门：对撞夹具五 Tab + 极端续写态 + 顶栏 ──
    SNAP2 = build_snap2()
    hud.quota_page_data = lambda: QUOTA2           # 额度 Tab 零 IO 桩
    hud.Store = lambda: StubStore(SNAP2)
    h4 = hud.Hud()
    h4.root.withdraw()
    h4.done_open = True                            # 已完席独立节展开态（增补④保留项）
    for tab, name in ((hud.Hud.TAB_BOARD, "board"), (hud.Hud.TAB_DONE, "done"),
                      (hud.Hud.TAB_PLAN, "plan"), (hud.Hud.TAB_QUOTA, "quota"),
                      (hud.Hud.TAB_USAGE, "usage")):
        h4.tab = tab
        fresh_render(h4)
        no_overlap(h4, fails, f"side2/{name}")
        if tab == hud.Hud.TAB_BOARD:
            at = all_texts(h4.cv)
            if not any("已完席 1" in t for t in at):
                fails.append("D1 已完席独立节折叠行缺失（增补④保留项）")
            if not any("#399 · BM-PLAN-SUPER-LONG-POOL" in t for t in at):
                fails.append("D2 已完席展开明细行缺失（点击展开信息不丢）")
            tip = h4._card_tip("444", SNAP2["tickets"]["exec_prod"][0])
            if not ("branch=t455-hud-pixel-fit-very-long-branch-name" in tip
                    and "sid=sess_t455_collision_fixture_extreme_long" in tip):
                fails.append("T1 工单卡 tooltip 缺 branch/sid 字段（增补④）")
            if not h4.cv.tag_bind("r444"):
                fails.append("T2 工单卡行悬停绑定缺失（截断不丢信息兜底）")
    # 极端续写态：时长暴涨走 _pulse_tick 重测路径（首帧已过，纯 itemconfig 收缩）
    SNAP2["workers"][0]["start_ep"] = time.time() - 99999 * 3600
    h4.tab = hud.Hud.TAB_BOARD
    fresh_render(h4)
    h4._pulse_tick()
    no_overlap(h4, fails, "side2/board+growth")
    h4.root.destroy()
    hud.load_plan = orig_load_plan

    # ── #455 Z 门：顶栏形态对撞（展开面板+收起薄条两态）──
    h5 = hud.Hud()
    h5.root.withdraw()
    h5.mode, h5.tab, h5.W = "top", hud.Hud.TAB_BOARD, 900
    h5.top_expanded = True
    fresh_render(h5, top=True)
    no_overlap(h5, fails, "top2/panel")
    h5.top_expanded = False
    fresh_render(h5, top=True)
    no_overlap(h5, fails, "top2/bar")
    h5.root.destroy()

    # ── #599 主窗最小化跟随 ──
    h6 = hud.Hud()
    h6.root.withdraw()
    # 需求②（REWORK-1）：取消 always-on-top——构造后 root 即非置顶
    # （Tk 查询返 int 0/falsey——实测 2026-09-11；真值判定兼容 "0"/0 全形态）
    if h6.root.attributes("-topmost"):
        fails.append("F6 需求②未落地：HUD root 仍为 topmost（应为 False）")
    if (hud.host_follow_action(True, False) != "withdraw"
            or hud.host_follow_action(False, True) != "deiconify"
            or hud.host_follow_action(True, True) != ""
            or hud.host_follow_action(False, False) != ""):
        fails.append("F1 host_follow_action 四象限转移不符")
    hud.find_host_hwnd = lambda: 0
    hud.desktop_visible = lambda: True
    h6._poll_host()
    if h6.host_hwnd or not h6.host_want_hide:
        fails.append("F2a 探不到主窗且桌面可见（全最小化）应采样隐藏")
    hud.desktop_visible = lambda: False
    h6._poll_host()
    if h6.host_want_hide:
        fails.append("F2b 桌面有可见窗时应采样不隐藏")
    h6.host_hwnd = h6.root.winfo_id()   # 真实有效句柄（本进程 Tk 窗）
    h6._poll_host()
    if h6.host_want_hide:
        fails.append("F3a 有效主窗未最小化应采样不隐藏")
    orig_iconic = hud.U32.IsIconic
    hud.U32.IsIconic = lambda hwnd: 1   # 注入最小化态（不真动系统窗口）
    h6._poll_host()
    hud.U32.IsIconic = orig_iconic
    if not h6.host_want_hide:
        fails.append("F3b IsIconic=1 应采样隐藏")
    h6._follow_host()
    if not h6.host_hidden or h6.root.state() != "withdrawn":
        fails.append("F4a 主窗最小化应 withdraw HUD")
    shown: list[int] = []
    h6.root.deiconify = lambda: shown.append(1)   # 打桩防冒烟闪窗
    h6.host_want_hide = False
    h6._follow_host()
    if h6.host_hidden or not shown:
        fails.append("F4b 主窗还原应 deiconify HUD")
    h6.root.destroy()
    hud.find_host_hwnd = real_find_host
    r = hud.zcode_rect()
    if r is not None and (len(r) != 4 or r[2] <= 0 or r[3] <= 0):
        fails.append("F5a zcode_rect 契约破坏（#599 枚举单源重构回归）")
    if not isinstance(hud.find_host_hwnd(), int):
        fails.append("F5b find_host_hwnd 应返 int 句柄（0=探不到）")

    # ── #620 版本漂移检测（--ensure 换码兜底；纯函数锚，零进程零生产态副作用）──
    with tempfile.TemporaryDirectory() as td620:
        orig_mark = hud.LAUNCH_MARK
        hud.LAUNCH_MARK = Path(td620) / "hud-launch.json"
        stamp = hud._code_stamp()
        if len(stamp) != 16 or stamp != hud._code_stamp():
            fails.append("V1 模块指纹应为 16 位 hex 且两次调用稳定")
        if hud._launch_code() != "" or not hud._code_drift():
            fails.append("V2a mark 缺失应返空串并判漂移（首轮 bounce 自愈）")
        hud.LAUNCH_MARK.write_text('{"ep": 1.0}', encoding="utf-8")
        if hud._launch_code() != "" or not hud._code_drift():
            fails.append("V2b 旧版 mark（无 code 键）应返空串并判漂移")
        hud._mark_launch()
        rec = json.loads(hud.LAUNCH_MARK.read_text(encoding="utf-8"))
        if rec.get("code") != stamp or "ep" not in rec:
            fails.append("V3 _mark_launch 应持久化 ep+当前模块指纹")
        if hud._code_drift():
            fails.append("V3b 指纹一致不应判漂移（不误 bounce）")
        hud.LAUNCH_MARK = orig_mark

    if fails:
        print("HUD SMOKE FAIL:")
        for f in fails:
            print("  [FAIL]", f)
        return 1
    print("HUD SMOKE: PASS（R1-R7 基线 + N1-N3 + R8a-c 模式行·构成条删 + W0 工人节已删"
          "[增补④] + D0-D2 已完席独立节 + T1-T2 tooltip branch/sid + P1-P5 计划截断"
          " + Z 零重叠门[常规+对撞五 Tab+续写态+顶栏] + F1-F6 主窗最小化跟随+取消置顶"
          "[#599] + V1-V3 版本漂移检测[#620] 全命中）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
