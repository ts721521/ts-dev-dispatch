# -*- coding: utf-8 -*-
"""hud.py v6 — ModelBridge 执行席 HUD：工单/工人双视图分离 + 增量渲染（工单 #125）。

数据分层（A 节）：工单态源自 Gitea 标签、工人态源自 runs.json+pid，两视图独立建模
于 huddata.Store；看板拆「工单」「工人」两节，交叉引用——S-执行中 工单尾挂工人芯片，
pid 死而工单仍执行中按退席时刻分级（#172）：退席 <25min=灰「退席」（中性，大概率
刚交付等巡检分流），超时仍执行中且无回执=琥珀「⚠ 工人失联」（真失联，巡检关键
信号）；已贴交付回执（issue 最新评论命中交付回执形）=灰蓝「已交付·待终裁」，
任何时长不进失联判定（#326 REWORK，协调人 09-02 实看已交付席满屏失联）。
额度 Tab 分层（#184 C）：「运行状态」=quota-state.json 真实态（🟢 ok/🔴 depleted 含
429 时刻/⚪ unknown，45s 同 board 周期）+「计划用量」=quota_config 口径并存；任一
GLM 池 depleted → 额度 Tab 标题红点，全池耗尽 → 红色状态行。
工人视图分区（#170）：默认只列在跑席+失联/待审，已完结工人收进底部
「✓ 已完席 N」折叠行（点击展开最近 20 条，默认收起不持久化）。
工单产品/工具分区（#231，协议 v1.12 席位池 UI 映射）→ 五组制取代（#326）：看板区
只渲染五组（顺序固定）——运行·开发（G-sp3d/G-trackb 执行中）/运行·工具（G-gov/
无标执行中）/待审（S-审查 且无活跃审查会话）/审核中（S-审查 且 review 会话活跃）/
排队（末位），组头中文带计数，组内行沿用现有行格式；活跃审查席行挂其工单行下
（含其审查席行）。待决/阻塞/未标不再占看板——🔔 计数留状态行、⛔/未标/已合计数
留构成条（本单不删功能只重排看板，协调人 09-02「工具单与产品单混排太乱」驱动；
构成条本身后于 #446 REWORK-1 删除，⛔/未标 迁状态行尾部小字）。
#446 REWORK-1（2026-09-04，协调人令）：①状态行下常驻「派单模式：」行（数据源
dispatch_mode.hud_snap 后台采集，与 patrol gate banner 同一 load_mode 单源）；
②工单构成条删除+工人节默认折叠成一行「工人 N 席（跑 N · 失联 N）▸」（点开展开
明细+已完席历史）；③计划 Tab issue 备注右锚定改 id 右定宽截断+悬停全文（#211
组件）——长备注不再压过 id 列。
#455（2026-09-04，协调人令「为什么总是重叠？不能永久解决吗？」——#287→#446→本轮
同类问题第三次冒头，本次全局根治）：①像素排版单源 _fit/_fit_e/_cut_px（#446 的
font.measure 实测法推广到五 Tab 全部行渲染，取代 #211 的字符数估算 _dlen/_cut_units
——CJK 实宽因字体而异，估窄即溢出=#444 执行卡标题乱序叠印根因）；行尾右锚徽标
实测宽先扣进标题像素预算，左右两段构造性零碰撞；②_live_dur/退席时长每秒续写改
「锚定对侧收缩前文」（切头留尾 …）——芯片变宽不再顶溢图标区/右缘；③hud_smoke
新增零重叠不变量门（对撞夹具五 Tab 全画布 text bbox 两两求交，交叠>0 即 FAIL）——
今后任何改动引入重叠=自检红，不再靠人眼发现。
#455 REWORK-1（2026-09-04，调度席增补④·协调人 22:2x 截图实证）：工人节整节删除
——展开明细与工单卡芯片内容重复且混入陈旧死会话垃圾行（工人节渲染函数/折叠开关
字段/调用点整段移除）；失联信息不丢（工单卡 ⚠工人失联 徽标，#172 分级），
branch/sessionId 并入工单卡悬停 tooltip（huddata worker_tip 尾补 branch=/sid=
字段，_card_tip 纯函数单源）；底部「已完席 N ▸」折叠行升独立节（_done_fold
直挂看板底部，side/top 两形态同）。
#599（2026-09-11，协调人令，一体两需）：①主窗最小化跟随——后台 _poll_host 每 2s
纯 Win32 采样只落 flag（#216 跨线程 Tk 教训：UI 操作绝不进后台线程），主线程
_follow_host（after 2000ms 循环）消费：IsIconic→withdraw、还原→deiconify
（_geom 置空强制 _apply_geom 重施 geometry）。主窗句柄三探（find_host_hwnd，
序=优先级）：env HUD_FOLLOW_TARGET 标题子串（可配置目标）> GetConsoleWindow
（控制台拉起场景，pythonw 恒 0）> ZCode 主窗（pythonw 产品形态的「终端/IDE」，
zcode_windows 枚举单源——自 zcode_rect 抽出，停靠几何/跟随句柄两用）；三探皆
空退桌面层监测（desktop_visible）：可见非壳层顶层窗计数 0（全部最小化=桌面
可见）也隐藏。②取消 always-on-top（REWORK-1 补齐，协调人「会挡住其他窗口」）
——root "-topmost" 显式 False：HUD 不再恒浮顶层，被遮挡=正常态；最小化跟随
语义零回退（withdraw/deiconify 与 z 序无关）。
待决区（#267 A，协调人「决策可见性」令）：【待协调人决策】前缀 open 单置顶
独立分组（🔔 琥珀+计数，与产品/工具分区并列），侧栏/顶栏状态条带 🔔N
（>0 琥珀高亮）——协调人打开 HUD 第一眼可见，不依赖对话。

性能（B 节）：渲染线程零 IO（tasklist/文件/Gitea 全在后台 poll 线程）；每秒 tick
先做快照 hash 对比，无变化只对缓存 item id 做 itemconfig 脉冲/时长续写，不重建画布；
已合列表 30 行折叠；geometry 仅在值变化时 set（follow 不再每 800ms 抖动）；
顺带修复 v5 每次点击都多挂一条 1s 渲染循环的 bug（v6 渲染循环只在 __init__ 挂一次）。

视觉（C 节）：设计令牌——4px 间距网格、字号三级（标题10 bold/正文9/辅助8）、
状态色全 UI 唯一（绿=执行/健康 琥珀=待审/失联 灰=排队 红=阻塞 蓝=已合）、
行 hover 高亮、空态文案。保持 stdlib Tk 零依赖；双形态/五 Tab/拖动停靠/右键/
行内操作/滚轮/单击行开工单页功能零回归。
用量 Tab（#287 + REWORK-1 A1/B）：来源×模型×角色三维度调用量与 token 统计，
数据源=quota_usage 聚合器（CLI sqlite 侧车逐请求账→session.log 尾块兜底→runs.json
归属映射，5min TTL+mtime 锚点，后台线程产出 usage-ledger.json 并入 snapshot）——
标题行=今日总 token 摘要，日切换 Today/Yesterday/7d；Provider 节按来源四行分账
（BM-API/BM-Plan/BM-Start/OCG，勿合并同 host）+Model 节+Role 节，标签全英文
（B 显示语言定稿）。
工人行新格式（REWORK-1 A2/B）：`#N Source · Model · thought` 三段全称（如
`#258 BM-Plan · GLM-5.3-Flash · high`），T 档降辅助小字，tooltip=来源全称·模型
全称·reasoning=档·通道；来源缩写表 BM-API/BM-Plan/BM-Start/OCG（v2 config name
口径，quota_usage.source_abbr 单源）。

形态（⇄ 切换，持久化于 _dispatch/hud-pref.json）：
- side 侧栏：贴合 ZCode 右缘；Tab[看板|已合|计划|额度|用量]。
- top  顶栏：横贯上缘；活跃工人横排芯片，尾部工单计数；点 Tab 展开面板。
启动：pythonw hud.py（--ensure=不在则拉起；可选 HUD_PERF=<path> 落渲染性能日志；
主窗跟随可用 env HUD_FOLLOW_TARGET=<标题子串> 指定宿主窗，#599）。
#620（2026-09-12，工单 #620 HUD 更新不生效缺口）：--ensure 版本漂移检测——
launch mark 记录 hud.py+huddata.py+quota_state.py 三模块指纹，与磁盘现状不符=
在跑实例是旧码（#599 实录：合并后 --ensure 见「已在跑」不换码，新功能永不上线），
杀旧实例 bounce 重拉新码；纯新增不改三重存活判定与 backoff，指纹读失败判等不误
bounce。配套 SKILL 条款：HUD 本体变更卡收口时调度席主动 bounce，不等下一轮。
"""
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import traceback
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path

from huddata import (BASE, GROUPS, WORKERS, Store, dur_txt, load_plan,
                     nudge, quota_page_data)
import quota_state  # #184 C：额度运行态账本（池名册/别名归一/缺省条目）
import spawn  # #720：分支→工作树目录短键单源（worktree_dirname；codex/ 前缀卡读侧消歧）


def worker_wd(branch: str) -> Path | None:
    """runs 分支名 → 工作树目录（#720 图标点击派生单点）：codex/ 前缀卡经
    spawn.worktree_dirname 剥前缀得平面短键（WORKERS_ROOT 一级目录寻址契约，#713）；
    legacy 原样；空分支 → None（图标缺席态原语义）。纯路径算术，零 fs 访问。"""
    return WORKERS / spawn.worktree_dirname(branch) if branch else None

PREF = Path(r"C:\Github\mb-workers\_dispatch\hud-pref.json")
LOCK = Path(r"C:\Github\mb-workers\_dispatch\hud.lock")
CRASH_LOG = Path(r"C:\Github\mb-workers\_dispatch\hud-crash.log")
LAUNCH_MARK = Path(r"C:\Github\mb-workers\_dispatch\hud-launch.json")
HUD_MUTEX = "ModelBridgeHUD-singleton"   # 实例互斥体（OS 级防双开，#216）
BACKOFF_SEC = 60                          # 连续闪退重拉退避窗（#216 修法4）
K32 = ctypes.windll.kernel32
_FAULH = None                             # faulthandler 文件句柄（保持打开防 GC）

# ── 设计令牌（C 节）────────────────────────────────────────────────────
SP1, SP2, SP3, SP4 = 4, 8, 12, 16                  # 4px 间距基准网格
FT_TITLE = ("Microsoft YaHei UI", 10, "bold")      # 一级·标题
FT_SECT = ("Microsoft YaHei UI", 9, "bold")        # 分区标题（正文级加粗）
FT_BODY = ("Microsoft YaHei UI", 9)                # 二级·正文
FT_AUX = ("Microsoft YaHei UI", 8)                 # 三级·辅助
FT_MONO = ("Consolas", 9)
C_BG, C_BORDER, C_PANEL = "#0d1117", "#30363d", "#161b22"
C_HOVER = "#1c2128"                                # 行 hover 高亮
C_TEXT, C_MUTED = "#e6edf3", "#8b949e"
# 状态色语义（全 UI 唯一）：绿=执行/健康 琥珀=待审/失联 红=阻塞 蓝=已合
C_GREEN, C_AMBER, C_GRAY, C_RED, C_BLUE = "#3fb950", "#d29922", "#8b949e", "#f85149", "#58a6ff"
C_GREEN_DIM, C_AMBER_DIM = "#238636", "#9e6a03"    # 脉冲暗相
# #267 A：待决=琥珀+🔔（#326 起无独立分组，计数载体在状态行/构成条）；#326 五组制：
# 运行·开发/运行·工具 双绿 ●（分组本身已区分产品/工具，不另设色）；待审 ◌ 琥珀 /
# 审核中 🔬 琥珀（区分靠组头+组内审查席行，不占新色）；状态色语义全 UI 唯一不变
GRP_COLOR = {"decision": C_AMBER, "exec_prod": C_GREEN, "exec_tool": C_GREEN,
             "review": C_AMBER, "review_live": C_AMBER, "blocked": C_RED,
             "queue": C_GRAY, "unlabeled": C_MUTED, "merged": C_BLUE}
GRP_MARK = {"decision": "🔔", "exec_prod": "●", "exec_tool": "●", "review": "◌",
            "review_live": "🔬", "blocked": "⛔", "queue": "◦",
            "unlabeled": "·", "merged": "✓"}
GRP_CN = {"decision": "待决", "exec_prod": "运行·开发", "exec_tool": "运行·工具",
          "review": "待审", "review_live": "审核中", "blocked": "阻塞",
          "queue": "排队", "unlabeled": "未标", "merged": "已合"}
# #184 C：额度运行态徽标（🟢 ok / 🔴 depleted 含 429 时刻 / ⚪ unknown）
QSTATE_MARK = {"ok": ("🟢", C_GREEN), "depleted": ("🔴", C_RED), "unknown": ("⚪", C_MUTED),
               "unstable": ("🟠", C_AMBER)}   # #246：端点异常非 ok（探测 404/5xx/超时在册）
BAR_SEG = (("merged", C_BLUE), ("decision", C_AMBER), ("exec_prod", C_GREEN),
           ("exec_tool", C_GREEN), ("review", C_AMBER), ("review_live", C_AMBER),
           ("queue", "#3d444d"), ("blocked", C_RED), ("unlabeled", "#21262d"))
EMPTY_TXT = {"exec": "队列空闲——暂无执行中工单", "workers": "无工人会话——等待派单"}
MERGED_CAP = 30                                    # 已合折叠行数上限（B.1）
DONE_SEAT_CAP = 20                                 # 已完席展开行数封顶（#170）
C_MAGIC = "#010203"
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:  # noqa: BLE001
    pass
U32 = ctypes.windll.user32
try:
    _DWM = ctypes.windll.dwmapi          # #599：cloaked 幽灵窗探测（缺装降级跳过）
except OSError:
    _DWM = None


def load_pref() -> str:
    try:
        return json.loads(PREF.read_text(encoding="utf-8")).get("mode", "side")
    except Exception:  # noqa: BLE001
        return "side"


def save_pref(mode: str) -> None:
    try:
        PREF.write_text(json.dumps({"mode": mode}), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def zcode_windows() -> list:
    """可见 ZCode 顶层窗 [(hwnd, (x, y, w, h))] 按面积降序（#599 自 zcode_rect
    抽出枚举单源：停靠几何要矩形、主窗跟随要句柄，同一枚举两用不双跑 tasklist）。"""
    try:
        import csv
        import io
        raw = subprocess.run(["tasklist", "/FI", "IMAGENAME eq ZCode.exe", "/FO", "CSV"],
                             capture_output=True, text=True, timeout=5,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        pids = {int(r[1]) for r in csv.reader(io.StringIO(raw))
                if len(r) > 1 and r[0] == "ZCode.exe" and r[1].isdigit()}
        if not pids:
            return []
        found = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p)
        def cb(hwnd):
            if U32.IsWindowVisible(hwnd) and not U32.IsIconic(hwnd):
                n = U32.GetWindowTextLengthW(hwnd)
                if n:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    U32.GetWindowTextW(hwnd, buf, n + 1)
                    pid = ctypes.c_ulong()
                    U32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    if pid.value in pids:
                        found.append(hwnd)
            return True

        U32.EnumWindows(cb, 0)
        wins = []
        for hwnd in found:
            r = wt.RECT()
            U32.GetWindowRect(hwnd, ctypes.byref(r))
            wins.append((hwnd, (r.left, r.top, r.right - r.left, r.bottom - r.top)))
        wins.sort(key=lambda t: t[1][2] * t[1][3], reverse=True)
        return wins
    except Exception:  # noqa: BLE001
        return []


def zcode_rect():
    w = zcode_windows()
    return w[0][1] if w else None


def zcode_hwnd() -> int:
    w = zcode_windows()
    return w[0][0] if w else 0


_SHELL_CLASSES = {"progman", "workerw", "shell_traywnd", "shell_secondarytraywnd",
                  "windows.ui.core.corewindow"}   # #599 桌面层排除：壳层/任务栏/UWP 宿主


def _titled_visible(hwnd) -> bool:
    """#599 顶层窗「真实在桌」判定：可见+未最小化+有标题+非工具窗+非 DWM
    cloaked（UWP 幽灵窗的可见性假象）。桌面层监测与 env 目标题匹配共用。"""
    if not U32.IsWindowVisible(hwnd) or U32.IsIconic(hwnd):
        return False
    if U32.GetWindowLongW(hwnd, -20) & 0x8:          # GWL_EXSTYLE & WS_EX_TOOLWINDOW
        return False
    if not U32.GetWindowTextLengthW(hwnd):
        return False
    if _DWM is not None:
        cloaked = wt.DWORD()
        if _DWM.DwmGetWindowAttribute(
                hwnd, 14, ctypes.byref(cloaked),     # DWMWA_CLOAKED
                ctypes.sizeof(cloaked)) == 0 and cloaked.value:
            return False
    return True


def find_host_hwnd() -> int:
    """#599 主窗句柄三探（序=优先级）：①env HUD_FOLLOW_TARGET 标题子串（可配置
    目标，大小写不敏感）②GetConsoleWindow 控制台（控制台拉起场景；pythonw 恒 0）
    ③ZCode 主窗（pythonw 产品形态的「终端/IDE」）。探不到返 0——调用方退桌面层
    监测（desktop_visible）。"""
    target = os.environ.get("HUD_FOLLOW_TARGET", "")
    if target:
        hit = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p)
        def cb_t(hwnd):
            if _titled_visible(hwnd):
                n = U32.GetWindowTextLengthW(hwnd)
                buf = ctypes.create_unicode_buffer(n + 1)
                U32.GetWindowTextW(hwnd, buf, n + 1)
                if target.lower() in buf.value.lower():
                    hit.append(hwnd)
            return True

        U32.EnumWindows(cb_t, 0)
        if hit:
            return hit[0]
    con = K32.GetConsoleWindow()
    if con:
        return con
    return zcode_hwnd()


def desktop_visible() -> bool:
    """#599 退化路径（卡片④）：主窗句柄探不到时监测桌面层——可见非最小化、
    非壳层/工具/幽灵窗的顶层窗计数为 0（=所有窗口最小化，桌面可见）→ True。"""
    me = K32.GetCurrentProcessId()
    live = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p)
    def cb(hwnd):
        pid = ctypes.c_ulong()
        U32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value != me:
            cls = ctypes.create_unicode_buffer(64)
            U32.GetClassNameW(hwnd, cls, 64)
            if cls.value.lower() not in _SHELL_CLASSES and _titled_visible(hwnd):
                live.append(hwnd)
        return True

    U32.EnumWindows(cb, 0)
    return not live


def host_follow_action(want_hide: bool, hidden: bool) -> str:
    """#599 跟随状态机单步转移（纯函数供 smoke 断言）：要藏未藏→withdraw；
    已藏而不要藏→deiconify；其余维持空串。异常自愈友好——决策幂等，重试安全。"""
    if want_hide and not hidden:
        return "withdraw"
    if hidden and not want_hide:
        return "deiconify"
    return ""


def _proc_born(pid) -> float:
    """进程创建时刻（epoch 秒；失败返回 0）。与锁内 born 指纹对比防 pid 复用
    误报（2026-08-31 首验实锤：探针实例被杀后 pid 数字很快被无关进程复用）。"""
    h = K32.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return 0.0
    ct, et, kt, ut = wt.FILETIME(), wt.FILETIME(), wt.FILETIME(), wt.FILETIME()
    ok = K32.GetProcessTimes(h, ctypes.byref(ct), ctypes.byref(et),
                             ctypes.byref(kt), ctypes.byref(ut))
    K32.CloseHandle(h)
    if not ok:
        return 0.0
    return (ct.dwLowDateTime | (ct.dwHighDateTime << 32)) / 1e7 - 11644473600.0


def hud_running() -> bool:
    """锁文件+PID 存活判定（2026-08-27 弃 PowerShell CIM——其在无交互后台会挂死且
    subprocess timeout 杀不掉持管道的孙进程，实测卡死 spawn 链）。born 指纹不符
    =pid 已复用给无关进程，判未运行。"""
    try:
        info = json.loads(LOCK.read_text(encoding="utf-8"))
        pid = info.get("pid")
        if not pid:
            return False
        if not _pid_alive(int(pid)):
            return False
        born = info.get("born", 0)
        return not born or abs(_proc_born(int(pid)) - born) < 2.0
    except Exception:  # noqa: BLE001 — 锁丢失/损坏一律视为未运行
        return False


def _crash_log(head: str, text: str) -> None:
    """#216 修法1：闪退可观测——pythonw 无控制台，一切异常落盘追查（追加式）。"""
    try:
        with CRASH_LOG.open("a", encoding="utf-8") as fh:
            fh.write(f"===== {head} {time.strftime('%Y-%m-%d %H:%M:%S')} "
                     f"pid={os.getpid()} =====\n{text}\n")
    except OSError:
        pass


def install_crash_hooks() -> None:
    """#216 修法1：异常全量落 hud-crash.log——①主线程未捕获异常 ②后台线程异常
    ③Tk 回调异常（pythonw 下 stderr 黑箱，v6 _tick 只护渲染帧）。另 faulthandler
    兜 native fatal：2026-08-31 事件日志实锤 2 次 tcl86t.dll 0x80000003（Tcl_Panic
    →abort），native 崩溃 Python 钩子拦不住，faulthandler 尽力 dump 死前 Python 栈。"""

    def _tk(t, v, tb):
        _crash_log("TK-CALLBACK", "".join(traceback.format_exception(t, v, tb)))

    def _main(t, v, tb):
        _crash_log("UNCAUGHT", "".join(traceback.format_exception(t, v, tb)))

    def _thread(a):
        _crash_log(f"THREAD-{getattr(a.thread, 'name', '?')}",
                   "".join(traceback.format_exception(a.exc_type, a.exc_value,
                                                      a.exc_traceback)))

    sys.excepthook = _main
    threading.excepthook = _thread
    tk.Tk.report_callback_exception = _tk
    global _FAULH
    try:
        import faulthandler
        _FAULH = open(CRASH_LOG, "a", encoding="utf-8")   # noqa: SIM115 — 句柄须常开
        faulthandler.enable(file=_FAULH)
    except Exception:  # noqa: BLE001 — 观测层自身失败不阻断 UI
        pass


def _mutex_alive() -> bool:
    """#216 修法2 加固：OS 级实例互斥探测——形态无关（python/pythonw/任何拉起链
    通杀），零子进程零挂死（8-27 CIM 教训的零风险替代）。"""
    h = K32.OpenMutexW(0x100000, False, HUD_MUTEX)        # SYNCHRONIZE
    if h:
        K32.CloseHandle(h)
        return True
    return False


def _acquire_instance_mutex() -> bool:
    """持有实例互斥体；ERROR_ALREADY_EXISTS(183)=已有实例 → False（防双开竞态）。"""
    K32.CreateMutexW(None, False, HUD_MUTEX)
    return K32.GetLastError() != 183


def _pid_alive(pid: int) -> bool:
    """进程活判定（GetExitCodeProcess 即时退出码）。tasklist/CIM 快照对刚终止
    进程均有秒级滞留（2026-08-31 首验踩坑：taskkill 后 3s 两者仍报尸 pid）。"""
    h = K32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = wt.DWORD()
    ok = K32.GetExitCodeProcess(h, ctypes.byref(code))
    K32.CloseHandle(h)
    return bool(ok) and code.value == 259     # STILL_ACTIVE


def _hud_pids() -> list[int]:
    """#620 拆自 _scan_hud_procs：返回存活的 HUD 真身 pid 清单（判据同原函数，
    供 bounce 击杀面复用；三处坑与排除规则见 _scan_hud_procs docstring）。"""
    me = os.getpid()
    tmp = CRASH_LOG.parent / "hud-scan.tmp"
    try:
        # 8-27 教训升级版：subprocess 管道会被 PowerShell 的 WMI 孙系攥住 EOF，
        # timeout 杀主进程后 run 仍卡死（S1 验收实测）——stdout 走文件中转根治。
        with tmp.open("w", encoding="utf-8") as fh:
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 "Get-CimInstance Win32_Process -Filter "
                 "\"Name='python.exe' OR Name='pythonw.exe'\" | "
                 "ForEach-Object { \"$($_.ProcessId)|$($_.CommandLine)\" }"],
                stdout=fh, stderr=subprocess.DEVNULL, timeout=6,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = tmp.read_text(encoding="utf-8", errors="replace")
        return [int(p[0]) for ln in out.splitlines()
                if (p := ln.strip().partition("|"))[0].isdigit()
                and int(p[0]) != me
                and os.path.abspath(__file__).lower().replace("/", "\\")
                in p[2].lower().replace("/", "\\")
                and _pid_alive(int(p[0]))]
    except Exception:  # noqa: BLE001
        return []
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _scan_hud_procs() -> int:
    """#216 修法2：存活的 HUD 真身进程数（命令行含 hud.py 的 python/pythonw）。
    uv venv 的 python.exe/pythonw.exe 是「壳转发」trampoline（#216 实测）：壳=
    venv exe 持调用串、真身=uv base python.exe——壳命令行同样含 hud.py 但它不是
    HUD，故按「cmdline 含 hud.py 且不含 .venv\\scripts」只数真身，壳/父链排除
    整个绕开（父 pid 在 trampoline 下不可靠，NtQueryInformationProcess 实测返 0）。
    三处坑（首验实测）：①`python hud.py --ensure` 的真身自身命令行也含 hud.py，
    排除自身 pid；②CIM 枚举返回已死进程 stale 记录，须过 _pid_alive 内核退出码
    验活；③PowerShell 单次查询带超时（8-27 CIM 后台挂死教训：-NonInteractive+
    CREATE_NO_WINDOW+timeout 双保险），失败返回 0 退化为仅锁+互斥判定。"""
    return len(_hud_pids())


def _launch_state() -> float:
    try:
        return json.loads(LAUNCH_MARK.read_text(encoding="utf-8")).get("ep", 0.0)
    except Exception:  # noqa: BLE001
        return 0.0


def _code_stamp() -> str:
    """#620：HUD 进程实载三模块（hud.py+huddata.py+quota_state.py，import 静态面）
    拼接 sha256 前 16 位——ensure 版本漂移检测基准。任一文件读失败返回空串
    （与 _launch_code 缺值同形 → 判等不误 bounce，fail-soft）。"""
    h = hashlib.sha256()
    try:
        for name in ("hud.py", "huddata.py", "quota_state.py"):
            h.update((Path(__file__).resolve().parent / name).read_bytes())
    except OSError:
        return ""
    return h.hexdigest()[:16]


def _launch_code() -> str:
    try:
        return json.loads(LAUNCH_MARK.read_text(encoding="utf-8")).get("code", "")
    except Exception:  # noqa: BLE001
        return ""


def _code_drift() -> bool:
    """#620：在跑实例是否旧码——launch mark 指纹 ≠ 磁盘三模块指纹（mark 缺
    code 键=旧版格式判漂移，bounce 一次自愈；双空判等不误 bounce）。纯函数，
    hud_smoke V 锚直测。"""
    return _launch_code() != _code_stamp()


def _kill_hud_procs() -> None:
    """#620 bounce 击杀面：锁 pid（born 指纹复核防 pid 复用误杀）∪ 全命令行扫描
    清单，taskkill /F 逐个；至多等 5s 确认真死（互斥体随进程死亡释放，新实例才
    取得到）。全部失败静默——拉起若撞残留互斥体会自退，下轮 --ensure 再试。"""
    pids: set[int] = set(_hud_pids())
    try:
        info = json.loads(LOCK.read_text(encoding="utf-8"))
        pid = int(info.get("pid") or 0)
        born = info.get("born", 0)
        if pid and _pid_alive(pid) and (not born or abs(_proc_born(pid) - born) < 2.0):
            pids.add(pid)
    except Exception:  # noqa: BLE001
        pass
    for pid in pids:
        try:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=6,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:  # noqa: BLE001
            pass
    for _ in range(25):  # 尸态滞留以 _pid_alive 内核退出码为准（tasklist/CIM 有秒级尸）
        if not any(_pid_alive(p) for p in pids):
            break
        time.sleep(0.2)


def _mark_launch() -> None:
    try:
        LAUNCH_MARK.write_text(
            json.dumps({"ep": time.time(), "code": _code_stamp()}), encoding="utf-8")
    except OSError:
        pass


def ensure_hud() -> None:
    """#216 修法2+4：锁 pid→互斥体→全命令行扫描 三重存活判定，任一命中不拉
    （防双实例跳动）；全死且 60s 内刚拉过 → backoff 跳过（闪退循环止血——
    巡检每轮 gate 都跑 --ensure，不再无限重拉）。各分支打印原因（pythonw 下
    stdout=None 安全吞掉；spawn.py 的 WARN 捕获链可见）。
    #620 版本漂移检测：launch mark 记录的模块指纹与磁盘现状不符（含旧版 mark
    无 code 键 → 首轮判漂移 bounce 一次自愈）=在跑实例是旧码（#599 实录：合并后
    --ensure 见「已在跑」不换码）→ 杀旧实例换新码重拉；指纹读取失败双空判等
    不误 bounce，三重存活判定与 backoff 语义零变化。"""

    def _say(msg):
        try:
            print(msg)
        except Exception:  # noqa: BLE001
            pass

    drift = _code_drift()
    if hud_running():
        if not drift:
            _say("HUD 已在跑（锁 pid 存活）")
            return
        _say("HUD 已在跑（锁 pid 存活）但代码版本漂移——bounce 换新码（#620）")
        _kill_hud_procs()
    elif _mutex_alive():
        if not drift:
            _say("HUD 已在跑（实例互斥体在）")
            return
        _say("HUD 已在跑（实例互斥体在）但代码版本漂移——bounce 换新码（#620）")
        _kill_hud_procs()
    else:
        n = _scan_hud_procs()
        if n:
            if not drift:
                _say(f"HUD 已在跑（扫描到 {n} 个 hud.py 存活进程）")
                return
            _say(f"HUD 已在跑（扫描到 {n} 个 hud.py 存活进程）但代码版本漂移"
                 "——bounce 换新码（#620）")
            _kill_hud_procs()
    if time.time() - _launch_state() < BACKOFF_SEC:
        _say("HUD 连续闪退，见 hud-crash.log（本轮跳过拉起，60s backoff）")
        return
    subprocess.Popen(
        [str(Path(sys.executable).with_name("pythonw.exe")), str(Path(__file__).resolve())],
        cwd=str(Path(__file__).resolve().parent),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                       | getattr(subprocess, "CREATE_NO_WINDOW", 0)), close_fds=True)
    # std 三流 DEVNULL：新实例若继承调用方管道句柄，调用方（spawn/巡检）会因
    # EOF 永不到来而卡死（quota_state observe 同款教训）
    _mark_launch()
    _say("HUD 不在，已拉起新实例")


def _peak_now() -> bool:
    cst = timezone(timedelta(hours=8))
    now = datetime.now(cst)
    # #284：与 patrol.PEAK_HOURS 同一窗口常量的复制（13:30-18:00），改窗两处同步
    return now.weekday() < 5 and (13, 30) <= (now.hour, now.minute) < (18, 0)


def hb_alert(snap) -> bool:
    """#289④：顶红条判定（模块级纯函数供自检）——心跳 stale/哨兵红文件/巡检台红
    文件任一在册（huddata.heartbeat_snapshot 的 alert 字段）。"""
    return bool((snap.get("heartbeat") or {}).get("alert"))


def hb_row_text(hb: dict) -> tuple[str, str]:
    """#289④：巡检心跳行文案与颜色（纯函数供自检）——内容判活四态：
    ok=绿「♥巡检 <末轮> · v<版本> · Nm 前」/ hung=琥珀（末轮进行中或中断）/
    stale=红（停更 >60min）/ none=灰（无日志）。红文件在册追加旗标。"""
    state = (hb or {}).get("state", "none")
    age = (hb or {}).get("age_min") or 0
    if state == "ok":
        txt = f"♥巡检 {hb.get('round', '')} · v{hb.get('ver') or '?'} · {age:.0f}m 前"
        col = C_GREEN
    elif state == "hung":
        txt = f"♥巡检 {hb.get('round', '')} · 末轮进行中/中断"
        col = C_AMBER
    elif state == "stale":
        txt = f"♥巡检 停更 {age:.0f}min——查 mb-patrol-gate"
        col = C_RED
    else:
        txt = "♥巡检 无心跳记录（哨兵未部署/日志缺失）"
        col = C_MUTED
    if (hb or {}).get("sentinel_red"):
        txt += " ·哨兵红"
    if (hb or {}).get("desk_red"):
        txt += " ·台红"
    return txt, col


class Hud:
    SIDE_W = 340
    TAB_BOARD, TAB_DONE, TAB_PLAN, TAB_QUOTA, TAB_USAGE = (
        "board", "done", "plan", "quota", "usage")
    BAR_H = 56                       # 顶栏收起高度

    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        # #599 需求②：取消 always-on-top（协调人 13:07「HUD 不要总是最上面，会挡住
        # 其他窗口」）——HUD 不再恒浮顶层，被遮挡=正常态；tooltip（_tip）仍临时
        # 置顶：瞬时提示浮层非常驻窗，语义不同不在需求②范围
        self.root.attributes("-topmost", False, "-transparentcolor", C_MAGIC)
        self.cv = tk.Canvas(self.root, width=self.SIDE_W, height=400, bg=C_MAGIC,
                            highlightthickness=0)
        self.cv.pack(fill=tk.BOTH, expand=True)
        self.store = Store()
        self.tab, self.mode = self.TAB_BOARD, load_pref()
        self.top_expanded, self.docked = False, True
        self.top_h = self.BAR_H
        self.zr = None                   # ZCode 窗矩形（poll 线程每 2s 刷新，B.2）
        self.host_hwnd = 0               # #599 主窗句柄（0=未探到→桌面层监测；_poll_host 维护）
        self.host_want_hide = False      # #599 主窗最小化/桌面可见采样 flag（后台线程只落 flag）
        self.host_hidden = False         # #599 因跟随而 withdraw 的当前态
        self.W = self.SIDE_W
        self.drag_off, self.nudged = None, set()
        self.done_all = False            # 已合折叠展开态
        self.done_open = False           # 已完席折叠展开态（#170：默认收起，不持久化）
        self._fms: dict = {}             # 字体实测缓存（#455 像素排版单源，见 _fm）
        self.usage_day = "today"         # #287 用量 Tab 日切换态（today|yesterday|last7）
        self._force, self._hash = True, None
        self._pulse: dict[int, tuple] = {}          # iid -> (亮相, 暗相)
        self._live: dict[int, tuple] = {}           # iid -> (前缀, 工单号) 时长续写
        self._exit_live: dict[int, tuple] = {}      # iid -> (退席时刻, 像素预算)（#172+#455）
        self._live_txt: dict[int, str] = {}
        self._sync_iid = None
        self._tip = None                 # 悬停全名 tooltip（#211）：Toplevel|None
        self._tip_row = None
        self._tip_after = None           # 待弹 show 定时器
        self._tip_hide_after = None      # 待收 hide 定时器
        self._geom = None                # 最近一次实际 apply 的 geometry 串（B.2）
        self._screen = (self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        self._click_t0 = None
        self._snap = self.store.snapshot()
        self.perf = {"full": 0, "pulse": 0, "ms_sum": 0.0, "n": 0, "t0": time.time()}
        self.perf_path = os.environ.get("HUD_PERF", "")
        self.menu = tk.Menu(self.root, tearoff=0, bg=C_PANEL, fg=C_TEXT,
                            activebackground=C_BORDER, activeforeground=C_TEXT)
        self.cv.bind("<MouseWheel>",
                     lambda e: self.cv.yview_scroll(-3 * int(e.delta / 120), "units"))
        self.cv.bind("<Button-1>", self._press)
        self.cv.bind("<B1-Motion>", self._drag)
        self.cv.bind("<ButtonRelease-1>", lambda e: setattr(self, "drag_off", None))
        threading.Thread(target=self._poll, daemon=True).start()
        self.root.after(200, self._tick)     # 渲染循环仅此一条（v5 点击累积循环 bug 不再）
        self.root.after(400, self.follow)
        self.root.after(2000, self._follow_host)   # #599：主窗最小化跟随（主线程消费）

    # ── 后台轮询：所有 IO 不进渲染线程（B.1/B.3）────────────────────────
    def _balance_refresh(self) -> None:
        """#191 B：余额 API 轮询（quota_state 内 5min TTL 防打爆；独立守护线程，
        网络最长 4×15s 不阻塞 poll 主循环；故障静默——余额是尽力而为数据）。"""
        def job():
            try:
                quota_state.refresh_balances()
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=job, daemon=True).start()

    def _poll(self) -> None:
        i = 0
        try:
            self.store.poll_board()
            self.store.poll_workers()
        except Exception:  # noqa: BLE001
            pass
        self._balance_refresh()   # #191 B：首采即拉余额（其后 5min TTL 决定实效）
        self.store.poll_usage()   # #287：用量账本首采（TTL 内复用账本文件，不重扫 db）
        while True:
            time.sleep(1)
            i += 1
            try:
                if i % 2 == 0:
                    self.zr = zcode_rect() if self.docked else self.zr
                    self._poll_host()   # #599：主窗态采样（纯 Win32 只落 flag）
                if i % 5 == 0:
                    self.store.poll_workers()
                if i % 45 == 0:
                    self.store.poll_board()
                if i % 300 == 0:
                    self._balance_refresh()   # 5min 周期（与 BALANCE_TTL 同频）
                if i % 300 == 150:            # #287：用量 5min 周期（错开余额轮，读写盘均后台线程）
                    self.store.poll_usage()
            except Exception:  # noqa: BLE001
                pass

    def _poll_host(self) -> None:
        """#599：主窗态采样（后台 poll 线程每 2s，纯 Win32 零 Tk——#216 跨线程
        Tk 调用=闪退根因嫌疑，UI 操作绝不进后台线程，这里只落 flag 供主线程
        _follow_host 消费）。句柄失效（主窗已关）即重探；探不到=桌面层监测。"""
        try:
            if self.host_hwnd and not U32.IsWindow(self.host_hwnd):
                self.host_hwnd = 0
            if self.host_hwnd:
                self.host_want_hide = bool(U32.IsIconic(self.host_hwnd))
            else:
                self.host_hwnd = find_host_hwnd()
                if not self.host_hwnd:
                    self.host_want_hide = desktop_visible()
        except Exception:  # noqa: BLE001 — 采样失败维持上态（跟随是尽力而为）
            pass

    def force(self) -> None:
        """手动刷新：后台线程只做 IO+置 _force，重绘由 _tick 下秒自然吃。
        #216 步骤5 就地修：原实现后台线程调 root.after 是跨线程 Tk 调用——Tcl
        状态损坏→tcl86t.dll Tcl_Panic 0x80000003 闪退的最可疑触发（事件日志
        2026-08-30/08-31 两单同签名实锤），改纯 flag 后全 UI 仅主线程触碰。"""

        def job():
            self.store.poll_board()
            self.store.poll_workers()
            self.store.poll_usage(force=True)   # #287：手动刷新强制重建账本（绕 TTL）
            self._force = True
        threading.Thread(target=job, daemon=True).start()

    # ── 绘制原语 ────────────────────────────────────────────────────────
    def _rr(self, x1, y1, x2, y2, r, **kw):
        p = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2,
             x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return self.cv.create_polygon(p, smooth=True, **kw)

    def _t(self, x, y, s, **kw):
        kw.setdefault("font", FT_BODY)
        kw.setdefault("fill", C_TEXT)
        return self.cv.create_text(x, y, text=s, anchor=kw.pop("anchor", "w"), **kw)

    def _w(self, item) -> int:
        bb = self.cv.bbox(item)
        return (bb[2] - bb[0]) if bb else 60

    def _hover_row(self, x1, y1, x2, y2, tag) -> None:
        """行 hover 底色：底 rect + 整行 tag Enter/Leave（C 节）。"""
        r = self.cv.create_rectangle(x1, y1, x2, y2, fill=C_BG, outline="", tags=(tag,))
        self.cv.tag_bind(tag, "<Enter>", lambda e, r=r: self.cv.itemconfig(r, fill=C_HOVER))
        self.cv.tag_bind(tag, "<Leave>", lambda e, r=r: self.cv.itemconfig(r, fill=C_BG))

    def _tip_destroy(self) -> None:
        if self._tip_after is not None:
            self.root.after_cancel(self._tip_after)
            self._tip_after = None
        if self._tip_hide_after is not None:
            self.root.after_cancel(self._tip_hide_after)
            self._tip_hide_after = None
        if self._tip is not None:
            self._tip.destroy()
            self._tip, self._tip_row = None, None

    def _tip_bind(self, tag, text) -> None:
        """行悬停看全名兜底（#211）：停 500ms 弹 tooltip 全文——即使截断也不丢信息。
        行内跨 item 的 Leave/Enter 抖动视为未离行（同 tag 撤回隐藏/不重弹）；
        离行 150ms 或全量重绘即收（render full 分支调 _tip_destroy）。
        返工 D1：add="+" 追加而非替换——同 tag 上 _hover_row 的 Enter/Leave 底色
        高亮（替换语义，先绑）与本绑定（后追加）共存；每帧重绘 _hover_row 的
        替换先清旧、本绑定再追加 1 份，跨帧不累积（依赖三处调用点先 _hover_row
        后 _tip_bind 的顺序）。"""
        cv = self.cv

        def show():
            self._tip_after = None
            if self._tip is not None and self._tip_row != tag:
                self._tip.destroy()
                self._tip = None
            if self._tip is None:
                self._tip_row = tag
                self._tip = tk.Toplevel(self.root)
                self._tip.wm_overrideredirect(True)
                self._tip.attributes("-topmost", True)
                x = min(cv.winfo_pointerx() + 14, cv.winfo_screenwidth() - 580)
                tk.Label(self._tip, text=text, bg=C_PANEL, fg=C_TEXT, bd=1,
                         relief="solid", font=FT_AUX, justify="left",
                         wraplength=540).pack()
                self._tip.wm_geometry(f"+{x}+{cv.winfo_pointery() + 16}")

        def enter(_):
            if self._tip_hide_after is not None:      # 行内抖动——撤回隐藏
                self.root.after_cancel(self._tip_hide_after)
                self._tip_hide_after = None
            if self._tip is not None and self._tip_row == tag:
                return                                # 已在本行显示
            if self._tip_after is None:
                self._tip_after = self.root.after(500, show)

        def leave(_):
            if self._tip_after is not None:
                self.root.after_cancel(self._tip_after)
                self._tip_after = None
            if (self._tip is not None and self._tip_row == tag
                    and self._tip_hide_after is None):
                self._tip_hide_after = self.root.after(150, self._tip_destroy)

        cv.tag_bind(tag, "<Enter>", enter, add="+")
        cv.tag_bind(tag, "<Leave>", leave, add="+")

    def _pulse_dot(self, x, y, kind, row_tag) -> None:
        """脉冲圆点：kind=alive 绿脉冲 / lost 琥珀脉冲 / delivered 静态蓝（已交付
        ·待终裁，#326 REWORK）/ else 静态灰。"""
        cv = self.cv
        if kind == "alive":
            iid = cv.create_oval(x, y - 4, x + 8, y + 4, fill=C_GREEN, outline="",
                                 tags=(row_tag,))
            self._pulse[iid] = (C_GREEN, C_GREEN_DIM)
        elif kind == "lost":
            iid = cv.create_oval(x, y - 4, x + 8, y + 4, fill=C_AMBER, outline="",
                                 tags=(row_tag,))
            self._pulse[iid] = (C_AMBER, C_AMBER_DIM)
        elif kind == "delivered":
            cv.create_oval(x, y - 4, x + 8, y + 4, fill=C_BLUE, outline="",
                           tags=(row_tag,))
        else:
            cv.create_oval(x, y - 4, x + 8, y + 4, fill="#484f58", outline="",
                           tags=(row_tag,))

    def _live_dur(self, x, y, prefix, num, fill, row_tag="", font=FT_MONO, anchor="w",
                  x_right=None, x_left=None):
        """创建时长文本（首帧即含完整时长并按像素预算收缩——#455）并登记每秒
        itemconfig 续写（B.1：不重建只改字）。像素预算：anchor=w 为 [x, x_right]
        （缺省 W-SP3）；anchor=e 为 [x_left, x]（缺省 SP3）——续写变宽时按
        _fit_e 切头留尾收缩前文（时长在尾恒可见），不再顶溢图标区/右缘/相邻
        芯片（#455 卡内根因 3）。"""
        if anchor == "w":
            lo, hi = x, (self.W - SP3 if x_right is None else x_right)
        else:
            lo, hi = (SP3 if x_left is None else x_left), x
        iid = self._t(x, y, self._fit_e(prefix + self._dur_str(num), lo, hi, font),
                      font=font, fill=fill, anchor=anchor,
                      tags=(row_tag,) if row_tag else ())
        self._live[iid] = (prefix, str(num), lo, hi, font)
        return iid

    def _icons(self, y, n, kinds, branch="", right_edge=None) -> None:
        edge = right_edge if right_edge is not None else self.W - SP3 - 2
        x = edge - 19 * len(kinds)
        wd = worker_wd(branch)   # #720：codex/ 前缀卡剥前缀平面短键（旧码嵌套必缺席）
        for kind in kinds:
            tag = f"a{kind}{n}"
            self._t(x, y, {"issue": "📄", "dir": "📁", "log": "📜", "nudge": "⚡"}[kind],
                    fill=C_MUTED, tags=(tag,))
            if kind == "issue":
                self.cv.tag_bind(tag, "<Button-1>", lambda e, k=n:
                                 webbrowser.open(f"{BASE}/issues/{k}"))
            elif kind == "nudge":
                self.cv.tag_bind(tag, "<Button-1>", lambda e, k=n: self._nudge(k))
            elif kind == "dir" and wd and wd.exists():
                self.cv.tag_bind(tag, "<Button-1>", lambda e, p=wd:
                                 subprocess.Popen(["explorer", str(p)]))
            elif kind == "log" and wd and (wd / "session.log").exists():
                self.cv.tag_bind(tag, "<Button-1>", lambda e, p=wd / "session.log":
                                 subprocess.Popen(["notepad", str(p)]))
            x += 19

    def _bind_row(self, n) -> None:
        self.cv.tag_bind(f"i{n}", "<Button-1>",
                         lambda e, k=n: webbrowser.open(f"{BASE}/issues/{k}"))

        def popup(e, k=n):
            self.menu.delete(0, "end")
            self.menu.add_command(label=f"打开工单 #{k}", command=lambda:
                                  webbrowser.open(f"{BASE}/issues/{k}"))
            self.menu.add_command(label="复制工单号", command=lambda: (
                self.root.clipboard_clear(), self.root.clipboard_append(k)))
            self.menu.tk_popup(e.x_root, e.y_root)

        self.cv.tag_bind(f"i{n}", "<Button-3>", popup)

    def _nudge(self, n) -> None:
        if n not in self.nudged:
            self.nudged.add(n)
            threading.Thread(target=nudge, args=(int(n),), daemon=True).start()

    def _short(self, title, limit) -> str:
        return str(title).split("：", 1)[0].split(":", 1)[0][:limit]

    # ── 像素排版单源（#455）：font.measure 实测，取代字符数估算 ──────────
    def _fm(self, font):
        """tkfont.Font 按 font 元组缓存（measure 为 Tcl 调用，渲染帧内复用）。"""
        fm = self._fms.get(font)
        if fm is None:
            fm = tkfont.Font(font=font)
            self._fms[font] = fm
        return fm

    def _cut_px(self, s, px, font=FT_BODY):
        """像素宽切一刀（#455，取代按字符单位的 _cut_units）→（放入段, 余段），
        放入段 measure ≤ px（二分，O(log n) 次 Tcl 调用）。"""
        fm = self._fm(font)
        if fm.measure(s) <= px:
            return s, ""
        lo, hi = 0, len(s)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if fm.measure(s[:mid]) <= px:
                lo = mid
            else:
                hi = mid - 1
        return s[:lo], s[lo:]

    def _fit(self, s, x_left, x_right, font=FT_BODY) -> str:
        """左起排版截断（#455 单源）：实测超宽截断尾加「…」，渲染于 x_left 的
        文本右缘保证 ≤ x_right；预算 ≤0 返空串。五 Tab 全部行渲染经此定宽
        （单字符标记/图标除外）。"""
        s = str(s)
        avail = x_right - x_left
        if avail <= 0:
            return ""
        fm = self._fm(font)
        if fm.measure(s) <= avail:
            return s
        head, _ = self._cut_px(s, avail - fm.measure("…"), font)
        return head + "…" if head else ""

    def _fit_e(self, s, x_left, x_right, font=FT_AUX) -> str:
        """右锚定/续写收缩版（#455）：文本右缘固定 x_right（anchor="e" 与
        _live_dur 续写共用），超宽切头留尾（头加「…」——右端状态/时长语义
        保留），不越 x_left。"""
        s = str(s)
        avail = x_right - x_left
        if avail <= 0:
            return ""
        fm = self._fm(font)
        if fm.measure(s) <= avail:
            return s
        lo, hi = 1, len(s)                # 二分最小保留起点：…+s[k:] ≤ avail
        while lo < hi:
            mid = (lo + hi) // 2
            if fm.measure("…" + s[mid:]) <= avail:
                hi = mid
            else:
                lo = mid + 1
        return ("…" + s[lo:]) if fm.measure("…" + s[lo:]) <= avail else ""

    def _tcols(self, right_px=0) -> int:
        """顶栏紧凑行字符上限与极窄双行模式开关（#211/#455 后仅此用途——只是
        预截断与模式阈值，宽度保证一律由 _fit 像素实测兜底）。"""
        return max(10, (self.W - SP2 * 2 - 60 - right_px) // 7)

    def _wrap_title(self, title, width_px, font=FT_BODY, max_lines=2):
        """长标题换行（#211 语义不变；#455 行宽判定改像素）：按 ：/: 切主副题
        ——主题整行放得下→副题进第二行；放不下→主题续行；max_lines 用尽仍有
        余部（或副题被挤掉）→尾「…」。width_px=像素预算（#455：字符数估算因
        CJK 实宽因字体而异致估窄溢出，已废）。返回 1~max_lines 行列表，每行
        实测宽 ≤ width_px。"""
        s = str(title)
        main, sep, sub = s.partition("：")
        if not sep:
            main, sep, sub = s.partition(":")
        main, sub = main.strip(), sub.strip()
        ell_px = self._fm(font).measure("…")
        lines = []
        for _ in range(max_lines - 1):
            if not main:
                break
            head, main = self._cut_px(main, width_px, font)
            lines.append(head)
        if main:                                  # 行数用尽仍溢出——截断+省略号
            head, rest = self._cut_px(main, width_px - ell_px, font)
            lines.append(head + ("…" if rest or sub else ""))
        elif sub and len(lines) < max_lines:      # 主题放下了——副题进次行
            head, rest = self._cut_px(sub, width_px - ell_px, font)
            lines.append(head + ("…" if rest else ""))
        return lines or [s]

    def _buttons(self, y=18) -> None:
        """右侧通用操作钮（含 ⇄ 形态切换）。"""
        cv = self.cv
        spec = (("mode", "⇄"), ("sync", "⟳"), ("board", "🗂"),
                ("pin", "🧲" if self.docked else "✋"), ("close", "✕"))
        x = self.W - 10
        for tag, label in spec:
            self._t(x, y, label, fill=C_MUTED, anchor="e", tags=(tag,))
            x -= 28
        cv.tag_bind("mode", "<Button-1>", lambda e: self.toggle_mode())
        cv.tag_bind("sync", "<Button-1>", lambda e: self.force())
        cv.tag_bind("board", "<Button-1>",
                    lambda e: webbrowser.open(f"{BASE}/issues?type=issues&state=all"))
        cv.tag_bind("pin", "<Button-1>", lambda e: self.toggle_pin())
        cv.tag_bind("close", "<Button-1>", lambda e: self.root.destroy())

    def _sect(self, y, name, color, count) -> int:
        self._t(SP3, y, f"{name} {count}", font=FT_SECT, fill=color)
        self.cv.create_line(SP3, y + 10, self.W - SP3, y + 10, fill=C_BORDER)
        return y + 24

    def _empty(self, y, msg) -> int:
        self._t(SP3 + SP2, y, msg, fill=C_MUTED, font=FT_AUX)
        return y + 20

    # ── 计划 / 额度 Tab（数据经 mtime 缓存读取）─────────────────────────
    def _plan_data(self):
        plan = load_plan()
        out = []
        for phase in plan.get("phases", []):
            items = phase.get("items", [])
            done_ct = sum(1 for i in items if i.get("status") == "done")
            out.append((phase.get("name", "?"), done_ct, len(items), items))
        return out

    def _render_plan(self, y) -> int:
        rows = self._plan_data()
        if not rows:
            self._t(SP3, y, "plan_status.json 读取失败", fill=C_RED)
            return y + 20
        icon_map = {"done": ("✅", C_GREEN), "running": ("🟢", C_GREEN),
                    "blocked": ("⛔", C_RED), "pending": ("⏳", C_MUTED)}
        for pi, (name, done_ct, total_ct, items) in enumerate(rows):
            color = C_GREEN if done_ct == total_ct else C_AMBER if done_ct > 0 else C_MUTED
            y = self._sect(y, f"{name} ({done_ct}/{total_ct})", color, total_ct)
            for ii, item in enumerate(items):
                icon, ic = icon_map.get(item.get("status"), ("❓", C_MUTED))
                tag = f"pl{pi}_{ii}"
                # #446 REWORK-1 必修③：整行 hover+悬停全文（#211 组件，额度 Tab 同款
                # 接线）——先 _hover_row 后 _tip_bind 的追加顺序契约（_tip_bind 注释）
                self._hover_row(SP3, y - 9, self.W - SP3, y + 11, tag)
                self._t(SP3, y, icon, fill=ic, tags=(tag,))   # 12：emoji 实宽~16px，SP3+SP1 会侵 id 列（#455 Z 门）
                iid = self._t(SP3 + 18, y, item.get("id", "?"),
                              fill=C_TEXT if item.get("status") == "done" else C_MUTED,
                              font=FT_AUX, tags=(tag,))
                x0 = SP3 + 18 + self._w(iid) + 8   # issue 起排：id 右 + 8px（增补③修法）
                full = str(item.get("issue", "") or "")
                # #455：#446 的 font.measure 截断并入像素单源 _fit（含 id 右 8px 起点）
                txt = self._fit(full, x0, self.W - SP3, FT_AUX)
                if txt:   # 右锚定改左排定宽截断——长备注不再向左压过 id 列
                    self._t(x0, y, txt, fill=C_MUTED, font=FT_AUX, tags=(tag,))
                self._tip_bind(tag, f"{item.get('id', '?')} · {full}" if full
                               else str(item.get("id", "?")))
                y += 18
            y += SP1
        return y

    def _any_depleted(self) -> bool:
        qs = self._snap.get("qstate", {})
        return any(quota_state.entry(qs, p)["state"] == "depleted" for p in quota_state.GLM_POOLS)

    def _all_depleted(self) -> bool:
        qs = self._snap.get("qstate", {})
        return all(quota_state.entry(qs, p)["state"] == "depleted" for p in quota_state.GLM_POOLS)

    def _render_quota(self, y) -> int:
        """额度 Tab（#184 C+E + #191 B → #301 增补 E 三主力行制）：只渲染 GLM 三主力
        （BM-Max/Team1/BM-API，quota_page_pools=GLM_POOLS——归档池名册退出=显示退出），
        每行=运行态徽标+短名（悬停 tooltip=全称+重置窗口，_tip_bind）+右侧重置窗口/
        entitlement/运行态 + 用量 pct/余额 API 实测重置时刻子行；探不到余额接口的池
        如实标注不猜数（E 第 3 条）。渲染线程零盘 IO/零网络（余额 API 在后台线程
        5min TTL 刷新）。任一 GLM 池 depleted → Tab 标题红点；全池耗尽 → 红色状态行。"""
        rows = quota_page_data()
        y = self._sect(y, "供应商额度（三主力 · 增补 E）", C_BLUE, len(rows))
        # G 卡 3（#195）：审查计数行——K=待裁+违规，K>0 标红（协调人一眼判「该审没审/等我」）
        st = self.store.snapshot().get("review_stat") or {}
        k = st.get("waiting", 0) + st.get("violation", 0)
        self._t(SP3 + SP1, y, "审查链", fill=C_MUTED)
        # #455：K 串超宽截断（不溢右缘）
        ktxt = (f"🔬审中 {st.get('running', 0)} · ⏳待裁 {st.get('waiting', 0)}"
                f" · ⚠违规 {st.get('violation', 0)}——K={k}")
        self._t(110, y, self._fit(ktxt, 110, self.W - SP3, FT_AUX),
                fill=C_RED if k > 0 else C_MUTED, font=FT_AUX)
        y += 18
        for i, r in enumerate(rows):
            mark, mcol = QSTATE_MARK.get(r["run_state"], QSTATE_MARK["unknown"])
            tag = f"q{i}"   # 增补 E：全行悬停 tooltip=全称+重置窗口（#287 D2 同款接线；
            self._hover_row(SP3, y - 2, self.W - SP3, y + 16, tag)   # rect 先建——后建者居上会盖没文字）
            self._t(SP3 + SP1, y, mark, fill=mcol)
            # 右侧状态串先组装并按预算截断（#455：池名至少保 80px，互不越界）
            win = quota_state.POOL_RESET_WINDOWS.get(r["canon"], "")
            right = f"⟳ {win}" if win else ""
            if not r["has_key"]:
                right = (right + " · " if right else "") + "未配置"
            elif r["ent"] == "available":
                right = (right + " · " if right else "") + "已授权"
            elif r["ent"]:
                right = (right + " · " if right else "") + "未授权"
            rcol = C_MUTED
            if r["run_state"] == "depleted":
                last429 = r['run_detail'].get('last_429') or ""
                src = f"429@{last429[11:16]}" if last429 else "余额耗尽(实锤)"
                right = (right + " · " if right else "") + src
                rcol = C_RED
            right = self._fit_e(right, 40 + 80, self.W - SP3, FT_AUX)
            lbl_font = FT_SECT if r["run_state"] == "depleted" else FT_BODY
            label = self._fit(r["label"], 40,
                              self.W - SP3 - self._fm(FT_AUX).measure(right) - SP2,
                              lbl_font)
            self._t(40, y, label, fill=C_TEXT if r["has_key"] else C_MUTED,
                    font=lbl_font)
            self._tip_bind(tag, r["full"])
            if right:
                self._t(self.W - SP3, y, right, fill=rcol, font=FT_AUX, anchor="e")
            y += 16
            bal = r.get("balance") or {}
            shown = False
            if r["usage"]:
                for show, b in sorted(r["usage"].items()):
                    um = b["used_units"] / 1e6
                    if b["total_units"] > 0:
                        tm, rm = b["total_units"] / 1e6, b["remaining_units"] / 1e6
                        pct = min(b["used_units"] / b["total_units"] * 100, 100)
                        bar = C_GREEN if pct < 50 else C_AMBER if pct < 80 else C_RED
                        val = self._fit_e(f"{um:.1f}M/{tm:.0f}M 余{rm:.0f}M",
                                          112, self.W - SP3, FT_MONO)
                        self._t(self.W - SP3, y, val, fill=bar, font=FT_MONO, anchor="e")
                    else:
                        val = self._fit_e(f"已用 {um:.1f}M · 剩余未知", 112,
                                          self.W - SP3, FT_AUX)
                        self._t(self.W - SP3, y, val, fill=C_MUTED, font=FT_AUX,
                                anchor="e")
                    # #455：左标签按右侧值的实测宽截断（右侧值先定，标签让位）
                    self._t(52, y, self._fit(f"├ {show}", 52, self.W - SP3
                                             - self._fm(FT_MONO).measure(val) - SP2,
                                             FT_AUX),
                            fill=C_MUTED, font=FT_AUX)
                    y += 14
                    if b.get("expires_at"):   # #191 B：有效期独立子行（340 宽右叠不开）
                        self._t(52, y, self._fit(f"├ ⏳ 有效期至 {b['expires_at']}",
                                                 52, self.W - SP3, FT_AUX),
                                fill=C_AMBER, font=FT_AUX)
                        y += 14
                shown = True
            elif bal.get("kind") == "quota_limit":
                pct = bal.get("tokens_pct")
                self._t(52, y, self._fit("├ 配额真值（余额 API）", 52, 170, FT_AUX),
                        fill=C_MUTED, font=FT_AUX)
                if pct is None:
                    self._t(self.W - SP3, y, self._fit_e("无 TOKENS 限额数据", 180,
                                                         self.W - SP3, FT_AUX),
                            fill=C_MUTED, font=FT_AUX, anchor="e")
                else:
                    bar = C_RED if pct >= 80 else C_AMBER if pct >= 50 else C_GREEN
                    reset = f" · 重置{bal['next_reset']}" if bal.get("next_reset") else ""
                    self._t(self.W - SP3, y,
                            self._fit_e(f"已耗 {pct}%{reset}", 180, self.W - SP3, FT_MONO),
                            fill=bar, font=FT_MONO, anchor="e")
                y += 14
                shown = True
            elif bal.get("kind") == "no_plan":
                # 增补 E 第 3 条：探不到余额的池如实标注不猜数（BM-API 按月席位实测形态）
                self._t(52, y, self._fit("├ 无余额接口（余额 API 确认无 coding plan）",
                                         52, 258, FT_AUX),
                        fill=C_MUTED, font=FT_AUX)
                self._t(self.W - SP3, y, self._fit_e("无套餐数据", 266, self.W - SP3,
                                                     FT_AUX),
                        fill=C_MUTED, font=FT_AUX, anchor="e")
                y += 14
                shown = True
            elif bal.get("kind") == "none" and bal.get("expires_at"):
                self._t(52, y, self._fit("├ 余额接口不可用", 52, 168, FT_AUX),
                        fill=C_MUTED, font=FT_AUX)
                days = bal.get("days_left")
                dtxt = f"剩 {days} 天" if isinstance(days, int) else "有效期"
                self._t(self.W - SP3, y,
                        self._fit_e(f"⏳ {dtxt}（至 {bal['expires_at']}）", 176,
                                    self.W - SP3, FT_AUX),
                        fill=C_AMBER, font=FT_AUX, anchor="e")
                y += 14
                shown = True
            if not shown:
                if r["runs_used_m"] > 0:
                    self._t(52, y, self._fit("├ 工人聚合（runs 口径兜底）", 52, 218,
                                             FT_AUX),
                            fill=C_MUTED, font=FT_AUX)
                    self._t(self.W - SP3, y,
                            self._fit_e(f"已用 {r['runs_used_m']}M · 剩余未知", 226,
                                        self.W - SP3, FT_AUX),
                            fill=C_MUTED, font=FT_AUX, anchor="e")
                    y += 14
                elif not r["has_key"]:
                    self._t(52, y, self._fit("├ 未配置（v2 config 无 apiKey）", 52,
                                             self.W - SP3, FT_AUX),
                            fill=C_MUTED, font=FT_AUX)
                    y += 14
                else:
                    self._t(52, y, self._fit("├ 近两日无用量记录", 52, self.W - SP3,
                                             FT_AUX),
                            fill=C_MUTED, font=FT_AUX)
                    y += 14
            y += 4
        if self._all_depleted():
            self._t(SP3 + SP1, y, self._fit("⛔ 全池额度耗尽——派单将失败（无备胎，#301 增补 B）",
                                            SP3 + SP1, self.W - SP3, FT_AUX),
                    fill=C_RED, font=FT_AUX)
            y += 16
        peak = _peak_now()
        self._t(SP3 + SP1, y,
                self._fit("⛔ 峰时（3x 额度）——暂停新 spawn" if peak
                          else "✅ 非峰时（1x 额度）", SP3 + SP1, self.W - SP3, FT_AUX),
                fill=C_RED if peak else C_GREEN, font=FT_AUX)
        return y + 20

    # ── 用量 Tab（#287：供应商×模型×角色 token 统计）────────────────────
    @staticmethod
    def _fmt_tok(n) -> str:
        try:
            n = int(n or 0)
        except (TypeError, ValueError):
            return "?"
        if n >= 1e9:
            return f"{n / 1e9:.2f}G"
        if n >= 1e6:
            return f"{n / 1e6:.1f}M"
        if n >= 1e3:
            return f"{n / 1e3:.0f}k"
        return str(n)

    @staticmethod
    def _tier_txt(tier) -> str:
        """T 档显示（REWORK-1 A2 辅助小字）：runs 值已带 T 前缀（T1/T2）原样用，
        裸数字补 T——防 TT2 双前缀。"""
        t = str(tier or "?").strip()
        return t if t.upper().startswith("T") else f"T{t}"

    def _usage_row(self, y, r, tag=None) -> int:
        """用量行两行式（REWORK-1 B 英文定稿）：名+总 token / calls·avg·cache%·issues。
        #455：右缘 token 实测先定，名按余量截断（互不越界）；aux 行走 _fit。
        tag=Provider 行悬停行 tag（REWORK-2 D2，文字项带同 tag——悬停命中含文字
        本体，同工人行 A 节模式；canvas 事件只达栈顶项，文字不带 tag 则 rect
        的 Enter/Leave 在字上不触发）。"""
        kw = {"tags": (tag,)} if tag else {}
        tok = self._fmt_tok(r["tok"])
        name = self._fit(r["name"], SP3 + SP1,
                         self.W - SP3 - self._fm(FT_MONO).measure(tok) - SP2, FT_BODY)
        self._t(SP3 + SP1, y, name, **kw)
        self._t(self.W - SP3, y, tok, font=FT_MONO, anchor="e", **kw)
        y += 15
        aux = f"{r['calls']} calls · avg {self._fmt_tok(r['avg'])} · cache {r['cachePct']}%"
        if r.get("issues"):
            aux += f" · {r['issues']} issues"
        self._t(SP3 + 18, y, self._fit(aux, SP3 + 18, self.W - SP3, FT_AUX),
                fill=C_MUTED, font=FT_AUX, **kw)
        return y + 17

    def _usage_sect(self, y, title, rows) -> int:
        y = self._sect(y, title, C_BLUE, len(rows))
        if not rows:
            return self._empty(y, "No usage recorded in this period")  # REWORK-2 D3 英文
        for i, r in enumerate(rows):
            tag = None
            if r.get("full"):   # REWORK-2 D2：Provider 行接通来源全称悬停（缩写·全称）
                tag = f"usg_{title.lower()}{i}"
                self._hover_row(SP2, y - 2, self.W - SP2, y + 16, tag)  # rect 先建（文字下层）
                self._tip_bind(tag, f"{r['name']} · {r['full']}")
            y = self._usage_row(y, r, tag)
        return y + SP1

    def _render_usage(self, y) -> int:
        """用量 Tab（#287 + REWORK-1 A1/B）：标题行=今日总 token 摘要；日切换
        Today/Yesterday/7d；Provider 节=A1 四来源分账（BM-API/BM-Plan/BM-Start/OCG
        各一行，行悬停显来源全称）+Model 节+Role 节——数据全部来自 snapshot["usage"]
        内存副本（后台 poll 线程 5min TTL 聚合），渲染线程零盘 IO/零网络。
        标签全英文（REWORK-1 B 显示语言定稿）。"""
        u = self._snap.get("usage") or {}
        today = u.get("today") or {}
        asof = f"as of {u['asOf'][11:16]}" if u.get("asOf") else ""
        # #455：标题摘要按 as of 实测宽截断（互不越界）
        self._t(SP3, y, self._fit(f"Today {self._fmt_tok(today.get('total'))} tok · "
                                  f"{today.get('calls', 0)} calls", SP3,
                                  self.W - SP3 - self._fm(FT_AUX).measure(asof) - SP2,
                                  FT_SECT),
                font=FT_SECT)
        if asof:
            self._t(self.W - SP3, y, asof, fill=C_MUTED, font=FT_AUX, anchor="e")
        y += 24
        x = SP3 + SP1
        for tag, key, label in (("usl_t", "today", "Today"), ("usl_y", "yesterday", "Yesterday"),
                                ("usl_w", "last7", "7d")):
            active = self.usage_day == key
            iid = self._t(x, y, label, font=FT_SECT if active else FT_AUX,
                          fill=C_TEXT if active else C_MUTED, tags=(tag,))
            self.cv.tag_bind(tag, "<Button-1>",
                             lambda e, k=key: self._usage_switch(k))
            x += self._w(iid) + 14
        y += 20
        if not u.get("ok"):
            return self._empty(y, u.get("note") or "Usage ledger unavailable")
        view = u.get(self.usage_day) or {}
        for title, rows in (("Provider", view.get("providers", [])),
                            ("Model", view.get("models", [])),
                            ("Role", view.get("roles", []))):
            y = self._usage_sect(y, title, rows)
        return y

    def _usage_switch(self, key) -> None:
        if self.usage_day != key:
            self.usage_day = key
            self.render()   # Tk 主线程事件回调，就地重绘（hash 含 usage_day 变化）

    # ── 行绘制：工单 / 工人 ────────────────────────────────────────────
    def _wmap(self) -> dict:
        return {w["num"]: w for w in self._snap["workers"]}

    @staticmethod
    def _exec_state(t) -> str:
        """执行行状态门（#326 REWORK-3 发现一）：delivered > lost > grace > alive
        优先序唯一——板面执行卡/顶栏紧凑行 的 脉冲点/标题色/右标 三处共用本判据，
        矛盾输入（lost+delivered 并存）时 delivered 恒胜，杜绝「已交付」标签与
        琥珀失联同屏互斥。"""
        if t.get("delivered"):
            return "delivered"
        if t["lost"]:
            return "lost"
        if t["grace"]:
            return "grace"
        return "alive"

    @staticmethod
    def _card_tip(n, t) -> str:
        """工单卡悬停 tooltip（#455 增补④：工人节删除后 branch/sessionId 唯一
        入口=huddata worker_tip 尾补的 branch=/sid= 字段；纯函数供 smoke 断言）。"""
        tip = f"#{n} {t['title']}"
        if t.get("worker_tip"):
            tip += f"\n{t['worker_tip']}"
        return tip

    def _card_exec(self, y, t) -> int:
        """执行中工单卡：脉冲点 + 工人芯片（模型·时长）；死席分级（#172）——
        退席<25min=灰中性标记，超时=琥珀失联高亮；已贴交付回执（#326 REWORK）=
        静态蓝点+灰蓝「已交付·待终裁」，不进失联判定（任何时长）。三处状态门
        统一走 _exec_state（REWORK-3 发现一）。标题双行换行（#211 语义，#455
        行宽改像素且预扣右徽标实测宽——#444 标题×右锚徽标叠印根除）；芯片行
        像素预算至图标区左缘，续写变宽收缩前文（#455）。"""
        n = t["num"]
        state = self._exec_state(t)
        lost, dlvd, grace = (state == "lost", state == "delivered",
                             state == "grace")
        col = C_AMBER if lost else C_TEXT
        kinds = ["issue"] + (["dir"] if t["dir"] else []) + (["log"] if t["log"] else [])
        icons_left = self.W - SP3 - 2 - 19 * len(kinds)     # 行尾图标区左缘
        right = ("已交付·待终裁" if dlvd else "⚠ 工人失联" if lost
                 else "· 工人退席" if grace else "")
        # #455：标题像素预算=行宽-右徽标实测宽-`#N ↩`前缀实测宽-间距
        # （前缀进预算而非画后补截——双行续接语义不被误加省略号）
        right_w = self._fm(FT_AUX).measure(right) if right else 0
        mark = "↩ " if t["state"] == "S-返工" else ""
        pref_w = self._fm(FT_BODY).measure(f"#{n} {mark}")
        title_r = self.W - SP3 - right_w - SP2
        lines = self._wrap_title(t["title"], title_r - 30 - pref_w, FT_BODY)
        h2 = 16 * (len(lines) - 1)               # 标题第二行增量（#211）
        self._hover_row(SP2, y - 10, self.W - SP2, y + 24 + h2, f"r{n}")
        # REWORK-1 A2/B：tooltip 追加工人链全称行（来源全称·模型·思考档·通道；
        # 增补④起含 branch=/sid=——工人节删除后的唯一分支/会话入口）
        self._tip_bind(f"r{n}", self._card_tip(n, t))
        self._pulse_dot(14, y, "gray" if grace else state, f"r{n}")
        self._t(30, y, f"#{n} {mark}{lines[0]}", fill=col,
                tags=(f"i{n}", f"r{n}"))
        if len(lines) > 1:
            self._t(30, y + 16, lines[1], fill=col, tags=(f"i{n}", f"r{n}"))
        if dlvd:
            self._t(self.W - SP3, y, "已交付·待终裁", fill=C_BLUE, font=FT_AUX,
                    anchor="e", tags=(f"i{n}", f"r{n}"))
        elif lost:
            self._t(self.W - SP3, y, "⚠ 工人失联", fill=C_AMBER, font=FT_AUX, anchor="e",
                    tags=(f"i{n}", f"r{n}"))
        elif grace:
            self._t(self.W - SP3, y, "· 工人退席", fill=C_MUTED, font=FT_AUX, anchor="e",
                    tags=(f"i{n}", f"r{n}"))
        y2 = y + 16 + h2
        if t["chip"]:
            # REWORK-1 A2/B：芯片=三段全称 `Source · Model · thought`；T 档降辅助
            # 小字置前（时长走 itemconfig 每秒续写会变宽，置前免重叠）
            x2 = SP3 + 18
            if t.get("tier"):
                tid = self._t(x2, y2, self._tier_txt(t["tier"]), fill=C_MUTED,
                              font=FT_AUX, tags=(f"r{n}",))
                x2 += self._w(tid) + 8
            self._live_dur(x2, y2, f"{t['chip']} · ", n, C_AMBER if lost else C_MUTED,
                           row_tag=f"r{n}", x_right=icons_left - SP2)
        else:
            self._t(SP3 + 18, y2, self._fit("（无本地工人会话）", SP3 + 18,
                                            icons_left - SP2, FT_AUX),
                    fill=C_MUTED, font=FT_AUX, tags=(f"r{n}",))
        self._icons(y2, n, tuple(kinds), t.get("branch", ""))
        self._bind_row(n)
        return y + 36 + h2

    def _row_ticket(self, y, t, col, mark, kinds=("issue",), right="") -> int:
        """工单行（审查/阻塞/排队/未标/已合）。标题双行换行（#211 语义，#455
        行宽判定改像素）：右锚徽标/行尾长标签实测宽先扣进标题像素预算，右文本
        超宽时压右文本（保标题最小 60px）——行尾贴/溢图标区（#416-review）根除；
        返回值 y+20+h2 带走增量——调用方 _sect 均按返回值续排，无硬编码间距。"""
        n = t["num"]
        badge = t.get("badge") or ""  # G 卡 1（#195）：审查链徽标（S-审查 行尾）
        # #326 REWORK-3 发现三：审查组行交付态呈现——已贴回执的单行尾灰蓝
        # 「已交付·待终裁」；⚠违规徽标（badge_warn）优先保留（合规警报不让位）
        if not right and t.get("delivered") and not t.get("badge_warn"):
            right, rcol = "已交付·待终裁", C_BLUE
        else:
            rcol = C_MUTED
        rtxt = right or badge
        r_edge = self.W - SP3 - 19 * len(kinds) - SP2    # 右锚文本右缘（图标区左留白）
        pref_w = self._fm(FT_BODY).measure(f"#{n} ")
        r_fitted, r_w = "", 0
        if rtxt:
            r_cap = r_edge - 30 - pref_w - 60 - SP2      # 右文本最大可用（保标题 60px）
            r_fitted = self._fit_e(rtxt, r_edge - min(self._fm(FT_AUX).measure(rtxt),
                                                      r_cap), r_edge, FT_AUX)
            r_w = self._fm(FT_AUX).measure(r_fitted)
        lines = self._wrap_title(t["title"], r_edge - r_w - SP2 - 30 - pref_w, FT_BODY)
        h2 = 14 * (len(lines) - 1)
        self._hover_row(SP2, y - 10, self.W - SP2, y + 10 + h2, f"r{n}")
        self._tip_bind(f"r{n}", f"#{n} {t['title']}")
        self._t(12, y, mark, fill=col, tags=(f"r{n}",))   # 12：emoji 徽标实宽~16px，14 会侵 30px 标题列（#455 Z 门）
        self._t(30, y, f"#{n} {lines[0]}", fill=col,
                tags=(f"i{n}", f"r{n}"))
        if len(lines) > 1:
            self._t(30, y + 14, lines[1], fill=col, tags=(f"i{n}", f"r{n}"))
        if right:
            self._t(r_edge, y, r_fitted, fill=rcol, font=FT_AUX, anchor="e",
                    tags=(f"r{n}",))
        elif badge:
            self._t(r_edge, y, r_fitted,
                    fill=C_RED if t.get("badge_warn") else C_MUTED,
                    font=FT_AUX, anchor="e", tags=(f"r{n}",))
        self._icons(y, n, kinds, t.get("branch", ""))
        self._bind_row(n)
        return y + 20 + h2

    def _row_worker(self, y, w) -> int:
        """工人一行（#172 分级 + #326 REWORK 交付态；#455 增补④起仅渲染活跃审查
        席行——挂其工单行下（_ticket_zone seats），独立工人节已整节删除）：活=绿
        脉冲；已贴交付回执=静态蓝点+灰蓝「已交付·待终裁」（任何时长不进失联）；
        无回执退席<25min=灰「退席 Xm」（中性）；无回执超时=琥珀「⚠失联」；
        其余死席=灰 ✖ 时长。#455：右侧状态/时长实测宽先扣进主行像素预算，续写
        时长向左收缩不压主行；aux 行同走 _fit。"""
        n = w["num"]
        if w["alive"]:
            kind = "alive"
        elif w.get("delivered"):
            kind = "delivered"
        elif w["lost"]:
            kind = "lost"
        elif w["grace"]:
            kind = "grace"
        else:
            kind = "dead"
        col = {"alive": C_GREEN, "lost": C_AMBER}.get(kind, C_MUTED)
        tag = f"w{n}"
        self._hover_row(SP2, y - 10, self.W - SP2, y + 22, tag)
        # REWORK-1 A2/B：行格式定稿 `#N Source · Model · thought`（三段全称英文），
        # T 档降 aux 行；悬停 tooltip=来源全称·模型全称·reasoning=档·通道
        self._tip_bind(tag, f"#{n} {w.get('src_full', '?')} · {w['model']} · "
                            f"reasoning={w['thought']} · {w['channel']}")
        self._pulse_dot(14, y, kind, tag)
        pref = "🔬" if w.get("review") else ""  # G 卡 2（#195）：T3 审查席与干活席区分
        right = ""                               # 右侧状态/时长（#455 先实测预扣）
        if kind == "alive":
            right = dur_txt(w["dur"]) if w.get("review") else self._dur_str(n)
        elif kind == "delivered":
            right = "已交付·待终裁"
        elif kind == "lost":
            right = "⚠失联"
        elif kind == "grace":
            right = f"退席 {dur_txt(max(0, time.time() - w['exit_ep']))}"
        else:
            right = f"✖ {dur_txt(w['dur'])}"
        main = self._fit(f"{pref}#{n} {w['src']} · {w['model']} · {w['thought']}",
                         30, self.W - SP3 - self._fm(FT_MONO).measure(right) - SP2,
                         FT_BODY)
        self._t(30, y, main, fill=C_TEXT if w["alive"] else C_MUTED, tags=(f"i{n}", tag))
        main_r = 30 + self._fm(FT_BODY).measure(main) + SP2   # 主行实宽右+间距
        if kind == "alive":
            if w.get("review"):
                # 审查席时长静态文本（_live_dur 的续写键按工单号寻址，旁支键不适用）
                self._t(self.W - SP3, y, right, fill=col, font=FT_MONO,
                        anchor="e", tags=(tag,))
            else:
                self._live_dur(self.W - SP3, y, "", n, col, row_tag=tag, anchor="e",
                               x_left=main_r)
        elif kind == "delivered":
            # #326 REWORK：已交付·待终裁——灰蓝中性（蓝=已合族语义：交付完成待终裁）
            self._t(self.W - SP3, y, "已交付·待终裁", fill=C_BLUE, font=FT_MONO,
                    anchor="e", tags=(tag,))
        elif kind == "lost":
            self._t(self.W - SP3, y, "⚠失联", fill=C_AMBER, font=FT_MONO, anchor="e",
                    tags=(tag,))
        elif kind == "grace":
            iid = self._t(self.W - SP3, y, self._fit_e(right, main_r, self.W - SP3,
                                                       FT_MONO),
                          fill=C_MUTED, font=FT_MONO, anchor="e", tags=(tag,))
            self._exit_live[iid] = (w["exit_ep"], main_r, self.W - SP3, FT_MONO)
        else:
            self._t(self.W - SP3, y, right, fill=C_MUTED, font=FT_MONO, anchor="e",
                    tags=(tag,))
        sid = w["sid"]
        # REWORK-1 A2：T 档降辅助小字（aux 行首）
        aux = f"{self._tier_txt(w['tier'])} · {w['channel']} · {w['branch']}" + \
              (f" · {sid[:13]}…" if len(sid) > 13 else f" · {sid}" if sid else "")
        self._t(30, y + 14, self._fit(aux, 30, self.W - SP3, FT_AUX), fill=C_MUTED,
                font=FT_AUX, tags=(tag,))
        if not w.get("review"):  # 审查席旁支键不绑催办（催办对象是工单工人）
            self._bind_row(n)
        return y + 32

    # 工单 #326：看板五组（顺序固定）——看板区只渲染这五组+组内行（去杂）；
    # 待决/阻塞/未标不占看板：🔔/⛔/已合/未标 载工单区组头（:1195 head），⛔/未标
    # 另载状态行尾部小字（#446 REWORK-1 必修②起，构成条已删）
    BOARD_GROUPS = ("exec_prod", "exec_tool", "review", "review_live", "queue")

    def _ticket_zone(self, y, compact=False) -> int:
        """工单区（A 节 → #326 五组制）：源=Gitea。看板只出五组（BOARD_GROUPS 序），
        组头中文带计数，组内行沿用现有行格式（执行中=卡/紧凑行，其余=工单行）；
        S-审查 按审查会话活性拆 审核中/待审（huddata._rebuild 归类），活跃审查席行
        挂其工单行下（#326「含其审查席行」，工人区照旧不删）。组头串只载不占看板的
        计数（🔔 待决/⛔ 阻塞/✓ 已合/·未标）。"""
        snap = self._snap
        tks, cnt = snap["tickets"], snap["counts"]
        head = f"🔔{cnt['decision']} ⛔{cnt['blocked']} ✓{cnt['merged']}" + \
               (f" ·{cnt['unlabeled']}" if cnt["unlabeled"] else "")
        y = self._sect(y, "工单", C_TEXT, head)
        # 活跃审查席索引（#326「含其审查席行」）：review 席行挂其工单行下
        seats: dict[str, dict] = {}
        for w in snap["workers"]:
            if w["review"] and w["alive"]:
                seats.setdefault(w["review_of"], w)
        if not tks["exec_prod"] and not tks["exec_tool"]:
            y = self._empty(y, EMPTY_TXT["exec"])
        # 返工 D2（#211）：顶栏行字符上限随 W 动态算——普通宽度（W≥466px）40 行为
        # 不变；变窄则缩短，<16（<298px）触发极窄双行分支。
        limit = min(40, self._tcols(110)) if compact else 20

        def row_exec(yy, t, _limit=limit):
            return self._row_ticket_exec(yy, t, _limit) if compact \
                else self._card_exec(yy, t)

        for g in self.BOARD_GROUPS:
            rows = tks[g]
            if not rows:
                continue
            y = self._sect(y, GRP_CN[g], GRP_COLOR[g], cnt[g])
            kinds = ("issue", "nudge") if g in ("review", "review_live") else ("issue",)
            for t in rows:
                if g in ("exec_prod", "exec_tool"):
                    y = row_exec(y, t)
                else:
                    y = self._row_ticket(y, t, GRP_COLOR[g], GRP_MARK[g], kinds, "")
                seat = seats.get(t["num"])
                if seat is not None:
                    y = self._row_worker(y, seat)
        # #446 REWORK-1 必修②：_comp_bar 工单构成条整条删除（协调人令「构成信息没用了」；
        # #303 设计定稿既列项）——独有计数（⛔阻塞/未标）已迁状态行尾部小字
        return y

    def _row_ticket_exec(self, y, t, limit) -> int:
        """顶栏面板用的执行中紧凑行（右挂工人芯片；死席分级同 #172）。
        #211：仅极窄顶栏（limit<16）才双行，常规宽度维持单行截断——全名进
        行悬停 tooltip 兜底。#455：行宽判定改像素——右徽标/工人芯片实测宽先扣
        进标题预算（芯片续写变宽向左收缩，不压标题）；右文本超宽保标题 60px。
        状态门三处（mark/标题色/右标）统一走 _exec_state（#326 REWORK-3 发现一）。"""
        n = t["num"]
        state = self._exec_state(t)
        lost, dlvd, grace = (state == "lost", state == "delivered",
                             state == "grace")
        col = C_AMBER if lost else (C_MUTED if grace else C_TEXT)
        kinds = ("issue", "dir") if t["dir"] else ("issue",)
        edge = self.W - SP3 - 19 * len(kinds) - SP2     # 右锚区右缘
        right = ("已交付·待终裁" if dlvd else "⚠工人失联" if lost
                 else "·退席" if grace else "")
        chip = "" if (right or not t["chip"]) else f"{t['chip']} · "
        r_txt = right or (chip + self._dur_str(n) if chip else "")
        pref_w = self._fm(FT_BODY).measure(f"#{n} ")
        r_fitted, r_w = "", 0
        if r_txt:
            r_cap = edge - 30 - pref_w - 60 - SP2       # 右文本最大可用（保标题 60px）
            r_fitted = self._fit_e(r_txt, edge - min(self._fm(FT_AUX).measure(r_txt),
                                                     r_cap), edge, FT_AUX)
            r_w = self._fm(FT_AUX).measure(r_fitted)
        title_r = edge - r_w - SP2
        if limit < 16:   # 极窄顶栏双行（#211 语义不变，#455 预算改像素）
            lines = self._wrap_title(t["title"], title_r - 30 - pref_w, FT_BODY)
            lines[0] = f"#{n} {lines[0]}"
        else:
            lines = [self._fit(f"#{n} {self._short(t['title'], limit)}", 30, title_r,
                               FT_BODY)]
        h2 = 14 * (len(lines) - 1)
        self._hover_row(SP2, y - 10, self.W - SP2, y + 10 + h2, f"r{n}")
        self._tip_bind(f"r{n}", f"#{n} {t['title']}")
        mark = {"delivered": "●", "lost": "⚠", "grace": "·", "alive": "●"}[state]
        mark_col = C_BLUE if dlvd else (C_AMBER if lost
                                        else (C_MUTED if grace else C_TEXT))
        self._t(12, y, mark, fill=mark_col, tags=(f"r{n}",))   # 12：同 _row_ticket（#455 Z 门）
        self._t(30, y, lines[0], fill=col,
                tags=(f"i{n}", f"r{n}"))
        if len(lines) > 1:
            self._t(30, y + 14, lines[1], fill=col, tags=(f"i{n}", f"r{n}"))
        if right:
            self._t(edge, y, r_fitted, fill=C_BLUE if dlvd else C_AMBER if lost
                    else C_MUTED, font=FT_AUX, anchor="e", tags=(f"r{n}",))
        elif t["chip"]:
            # REWORK-1 A2/B：顶栏面板行宽裕，用三段全称芯片（与工人行同格式）；
            # #455：续写变宽向左收缩（左界=标题实宽+间距），不压标题
            self._live_dur(edge, y, chip, n, C_GREEN, row_tag=f"r{n}",
                           font=FT_AUX, anchor="e",
                           x_left=30 + self._fm(FT_BODY).measure(lines[0]) + SP2)
        self._icons(y, n, kinds, t.get("branch", ""))
        self._bind_row(n)
        return y + 20 + h2

    def _done_fold(self, y) -> int:
        """已完席折叠行（#170，增补④起为看板底部独立节——工人节整节删除后唯一
        工人历史载体）：无已完席不占位；沿用已合「…还有 N 单」同款 tag_bind 模式。"""
        done = self._snap["workers_done"]
        if not done:
            return y
        n = len(done)
        label = (f"▴ 已完席 {n}（点击收起）" if self.done_open
                 else f"✓ 已完席 {n} ▸")
        self._hover_row(SP2, y - 8, self.W - SP2, y + 12, "donefold")
        self._t(self.W // 2, y, label, fill=C_BLUE, font=FT_AUX, anchor="c",
                tags=("donefold",))
        self.cv.tag_bind("donefold", "<Button-1>", lambda e: self._toggle_done_fold())
        y += 20
        if self.done_open:
            for w in done[:DONE_SEAT_CAP]:
                y = self._row_worker_done(y, w)
            if n > DONE_SEAT_CAP:
                self._t(self.W // 2, y, f"（共 {n}，仅列最近 {DONE_SEAT_CAP}）",
                        fill=C_MUTED, font=FT_AUX, anchor="c")
                y += 16
        return y

    def _row_worker_done(self, y, w) -> int:
        """已完席行（#170）：#单号 · 池名缩写 · 结束时间——不显示耗时等活席字段。"""
        n = w["num"]
        tag = f"wd{n}"
        self._hover_row(SP2, y - 9, self.W - SP2, y + 11, tag)
        self._t(14, y, "✓", fill=C_BLUE, tags=(tag,))
        self._t(30, y, self._fit(f"#{n} · {w['pool'] or '—'} · {w['end_txt'] or '时间未知'}",
                                 30, self.W - SP3, FT_AUX),
                fill=C_MUTED, font=FT_AUX, tags=(f"i{n}", tag))
        self._bind_row(n)
        return y + 18

    # （_comp_bar 工单构成条已删——#446 REWORK-1 必修②，协调人令「构成信息没用了」；
    #   c727104 引入、#326 REWORK 发现二修正双计，#303 设计定稿既列删除项。
    #   独有计数 ⛔阻塞/未标 迁状态行尾部小字；分组色标 BAR_SEG/GRP_CN 常量保留供
    #   看板组头与潜在复用，勿在此复活构成条。）

    def _merged_zone(self, y) -> int:
        """已合列表（B.1：>30 行折叠，行可点击展开/收起）。"""
        merged = self._snap["tickets"]["merged"]
        y = self._sect(y, "已合", C_BLUE, len(merged))
        if not merged:
            return self._empty(y, "暂无已合工单")
        rows = merged if self.done_all else merged[:MERGED_CAP]
        for t in rows:
            y = self._row_ticket(y, t, C_MUTED, "✓")
        if len(merged) > MERGED_CAP:
            label = (f"▴ 收起（已展开全部 {len(merged)} 单）" if self.done_all
                     else f"…还有 {len(merged) - MERGED_CAP} 单 ▸ 点击展开")
            self._t(self.W // 2, y, label, fill=C_BLUE, font=FT_AUX, anchor="c",
                    tags=("fold",))
            self.cv.tag_bind("fold", "<Button-1>", lambda e: self._toggle_fold())
            y += 20
        return y

    # ── 侧栏形态 ────────────────────────────────────────────────────────
    def render_side(self) -> None:
        cv = self.cv
        snap = self._snap
        cnt = snap["counts"]
        self._rr(0, 0, self.W, 10 ** 6, 10, fill=C_BG, outline=C_BORDER)
        self._t(SP4, 18, "ModelBridge 执行席", font=FT_TITLE)
        self._buttons()
        # #267 A：待决计数独立位（>0 琥珀高亮——协调人第一眼可见），其余状态行灰；
        # ◌待审=S-审查 总数（待审+审核中，#326 拆组后保持旧口径不变）
        dec_iid = self._t(SP4, 38, f"🔔待决 {cnt['decision']}",
                          fill=C_AMBER if cnt['decision'] else C_MUTED, font=FT_AUX)
        # #446 REWORK-1 必修②：⛔阻塞/未标 自删掉的构成条迁来状态行尾部小字
        # （「⛔N · 未标N」零计数不显示；构成条 _comp_bar 整条删除=增补②第 1 条）
        tail_bits = [b for b, c in ((f"⛔{cnt.get('blocked', 0)}", cnt.get('blocked', 0)),
                                    (f"未标{cnt.get('unlabeled', 0)}",
                                     cnt.get('unlabeled', 0))) if c]
        # #455：状态行尾缀超宽截断（不溢右缘）
        self._t(SP4 + self._w(dec_iid) + 14, 38,
                self._fit(f"●工人 {cnt.get('workers_alive', 0)}   "
                          f"◌待审 {cnt['review'] + cnt['review_live']}   "
                          f"◦排队 {cnt['queue']}"
                          + (("   " + " · ".join(tail_bits)) if tail_bits else ""),
                          SP4 + self._w(dec_iid) + 14, self.W - SP3, FT_AUX),
                fill=C_MUTED, font=FT_AUX)
        on = self.tab == self.TAB_BOARD
        # #289④：巡检心跳行（内容判活：末轮版本行签名非 mtime）——状态行下专用一行；
        # 顶红条=心跳 stale/哨兵红文件/巡检台红文件任一在册
        hb_txt, hb_col = hb_row_text(snap.get("heartbeat"))
        self._t(SP4, 52, hb_txt, fill=hb_col, font=FT_AUX)
        if hb_alert(snap):
            self._rr(0, 0, self.W, 6, 2, fill=C_RED)
        # #446 REWORK-1 必修①：派单模式常驻行（数据源=后台线程经 dispatch_mode.hud_snap
        # 采集进 snapshot["dmode"]，与 patrol gate banner 同一 load_mode() 单源，禁两处口径；
        # flash-all/flash-everything（B/C）绿色高亮，tier 缺省灰）
        dm = snap.get("dmode") or {}
        self._t(SP4, 66, "派单模式：" + (dm.get("label") or "按难度分（A）"),
                fill=C_GREEN if dm.get("mode") in ("flash-all", "flash-everything") else C_MUTED,
                font=FT_AUX)
        self._t(SP4, 86, "看板", font=FT_SECT if on else FT_BODY,
                fill=C_TEXT if on else C_MUTED, tags=("tabb",))
        self._t(70, 86, f"已合 {cnt['merged']}", font=FT_SECT if self.tab == self.TAB_DONE
                else FT_BODY,
                fill=C_TEXT if self.tab == self.TAB_DONE else C_MUTED, tags=("tabd",))
        self._t(146, 86, "计划", font=FT_SECT if self.tab == self.TAB_PLAN else FT_BODY,
                fill=C_TEXT if self.tab == self.TAB_PLAN else C_MUTED, tags=("tabp",))
        qtab = self._t(206, 86, "额度", font=FT_SECT if self.tab == self.TAB_QUOTA else FT_BODY,
                       fill=C_TEXT if self.tab == self.TAB_QUOTA else C_MUTED, tags=("tabq",))
        if self._any_depleted():   # #184 C：任一池 depleted → 额度 Tab 红点
            self._t(206 + self._w(qtab) + 2, 86, "●", fill=C_RED, font=FT_SECT, tags=("tabq",))
        self._t(262, 86, "用量", font=FT_SECT if self.tab == self.TAB_USAGE else FT_BODY,
                fill=C_TEXT if self.tab == self.TAB_USAGE else C_MUTED, tags=("tabu",))
        cv.tag_bind("tabb", "<Button-1>", lambda e: self._switch(self.TAB_BOARD))
        cv.tag_bind("tabd", "<Button-1>", lambda e: self._switch(self.TAB_DONE))
        cv.tag_bind("tabp", "<Button-1>", lambda e: self._switch(self.TAB_PLAN))
        cv.tag_bind("tabq", "<Button-1>", lambda e: self._switch(self.TAB_QUOTA))
        cv.tag_bind("tabu", "<Button-1>", lambda e: self._switch(self.TAB_USAGE))
        cv.create_line(1, 96, self.W - 1, 96, fill=C_BORDER)
        y = 108
        if self.tab == self.TAB_PLAN:
            y = self._render_plan(y)
        elif self.tab == self.TAB_QUOTA:
            y = self._render_quota(y)
        elif self.tab == self.TAB_USAGE:
            y = self._render_usage(y)
        elif self.tab == self.TAB_BOARD:
            y = self._ticket_zone(y)
            y = self._done_fold(y)   # 已完席独立节（增补④：工人节删除后直挂看板底部）
        else:
            y = self._merged_zone(y)
        y += 6
        self._sync_iid = self._t(self.W // 2, y, self._sync_str(), fill=C_MUTED,
                                 font=FT_AUX, anchor="c")
        y += 20
        cv.configure(scrollregion=(0, 0, self.W, y))

    # ── 顶栏形态 ────────────────────────────────────────────────────────
    def render_top(self) -> None:
        cv = self.cv
        snap = self._snap
        cnt = snap["counts"]
        self._rr(0, 0, self.W, 10 ** 6, 10, fill=C_BG, outline=C_BORDER)
        ttl = self._t(SP4, 20, "ModelBridge 执行席", font=FT_SECT)
        # Tab（点开=展开对应面板，再点=收起）
        on = self.top_expanded
        x = SP4 + self._w(ttl) + 16
        for tag, label, tab in (("tabb", "看板", self.TAB_BOARD),
                                ("tabd", f"已合 {cnt['merged']}", self.TAB_DONE),
                                ("tabp", "计划", self.TAB_PLAN),
                                ("tabq", "额度", self.TAB_QUOTA),
                                ("tabu", "用量", self.TAB_USAGE)):
            active = on and self.tab == tab
            disp = ("▾" if active else "") + label
            iid = self._t(x, 20, disp, font=FT_SECT if active else FT_BODY,
                          fill=C_TEXT if active else C_MUTED, tags=(tag,))
            if tag == "tabq" and self._any_depleted():   # #184 C：顶栏额度 Tab 红点
                self._t(x + self._w(iid) + 2, 20, "●", fill=C_RED, font=FT_SECT, tags=(tag,))
            x += self._w(iid) + 16
        cv.tag_bind("tabb", "<Button-1>", lambda e: self._top_tab(self.TAB_BOARD))
        cv.tag_bind("tabd", "<Button-1>", lambda e: self._top_tab(self.TAB_DONE))
        cv.tag_bind("tabp", "<Button-1>", lambda e: self._top_tab(self.TAB_PLAN))
        cv.tag_bind("tabq", "<Button-1>", lambda e: self._top_tab(self.TAB_QUOTA))
        cv.tag_bind("tabu", "<Button-1>", lambda e: self._top_tab(self.TAB_USAGE))
        self._buttons(y=20)
        if hb_alert(snap):   # #289④：顶红条（顶栏形态同享，红条压最上缘）
            self._rr(0, 0, self.W, 6, 2, fill=C_RED)
        # 活跃工人芯片（A 节：顶栏活跃区=工人，芯片=模型·时长）；超宽折叠「+N 更多」
        alive = [w for w in snap["workers"] if w["alive"]]
        # #289④：尾部状态串加巡检心跳 chip（ok=♥HH:MM 绿；stale/alert 红；其余琥珀）
        hb = snap.get("heartbeat") or {}
        hb_chip = (f"♥{hb.get('round', '')[6:]}" if hb.get("state") == "ok"
                   else "♥✗巡检")
        hb_col = C_GREEN if hb.get("state") == "ok" else (
            C_RED if hb.get("state") == "stale" or hb.get("alert") else C_AMBER)
        # ◌待审=S-审查 总数（待审+审核中，#326 拆组后保持旧口径不变）
        tail = (f"🔔待决{cnt['decision']}  ◌待审{cnt['review'] + cnt['review_live']}  "
                f"◦排队{cnt['queue']}  ⛔阻塞{cnt['blocked']}  ✓已合{cnt['merged']}  ")
        # #455：右侧状态簇（tail◀心跳◀同步时刻）自右缘按实测宽起排——tail_x=簇左缘
        # 动态得出（旧 tail_x=W-300 定宽，tail 与 sync/hb 在中宽窗口叠印根除）；
        # 簇放不下（窄窗）退化为 tail 就地截断，永不让 text 相互越界
        fm_aux = self._fm(FT_AUX)
        tail_x = (self.W - SP3 - fm_aux.measure(tail) - SP2
                  - fm_aux.measure(hb_chip) - SP2 - fm_aux.measure(snap["sync_t"]))
        if tail_x < SP4 + 150:
            tail_x = SP4 + 150
            tail = self._fit(tail, tail_x,
                             self.W - SP3 - fm_aux.measure(hb_chip) - SP2
                             - fm_aux.measure(snap["sync_t"]) - SP2, FT_AUX)
        cx = SP4
        for i, w in enumerate(alive):
            if cx + 170 > tail_x - SP2:
                self._t(cx + SP1, 40, f"+{len(alive) - i} 更多…", fill=C_MUTED, font=FT_AUX)
                break
            n = w["num"]
            self._pulse_dot(cx, 40, "alive", f"i{n}")
            # REWORK-1 A2/B：薄条芯片用紧凑形态（面板行/工人行才用全称），tooltip 全称兜底
            prefix = f"#{n} {w['chip_short']}·"
            self._tip_bind(f"i{n}", f"#{n} {w.get('src_full', '?')} · {w['model']} · "
                                    f"reasoning={w['thought']} · {w['channel']}")
            # #455：芯片续写预算=本槽位（初宽+间隙；有图标时到图标区左缘）——变宽
            # 收缩前文，不顶溢下一芯片/图标/tail
            w0 = self._fm(FT_MONO).measure(prefix + self._dur_str(n))
            kinds = (["dir"] if w["dir"] else []) + (["log"] if w["log"] else [])
            slot_r = ((cx + 16 + w0 + SP2 - SP1) if kinds
                      else (cx + 22 + w0 + SP3 - SP1))
            iid = self._live_dur(cx + 14, 40, prefix, n, C_TEXT, row_tag=f"i{n}",
                                 font=FT_MONO, x_right=min(slot_r, tail_x - SP2))
            self._bind_row(n)
            if kinds:
                self._icons(40, n, tuple(kinds), w["branch"],
                            right_edge=cx + 16 + self._w(iid) + SP2 + 19 * len(kinds))
            cx += 22 + self._w(iid) + SP3
        if not alive:
            self._t(cx, 40, EMPTY_TXT["workers"], fill=C_MUTED, font=FT_AUX)
        tail_iid = self._t(tail_x, 40, tail, fill=C_MUTED, font=FT_AUX)
        self._t(tail_x + self._w(tail_iid), 40, hb_chip, fill=hb_col, font=FT_AUX)
        self._t(self.W - SP3, 40, snap["sync_t"], fill=C_MUTED, font=FT_AUX, anchor="e")
        cv.create_line(1, 52, self.W - 1, 52, fill=C_BORDER)
        if self.top_expanded:
            y = 66
            if self.tab == self.TAB_BOARD:
                y = self._ticket_zone(y, compact=True)
                y = self._done_fold(y)   # 已完席独立节（增补④同行）
            elif self.tab == self.TAB_DONE:
                y = self._merged_zone(y)
            elif self.tab == self.TAB_PLAN:
                y = self._render_plan(y)
            elif self.tab == self.TAB_USAGE:
                y = self._render_usage(y)
            else:
                y = self._render_quota(y)
            y += 6
        else:
            y = self.BAR_H
        cv.configure(scrollregion=(0, 0, self.W, y))
        self.top_h = y if self.top_expanded else self.BAR_H

    def _top_tab(self, tab) -> None:
        self._click_t0 = time.perf_counter()
        if self.top_expanded and self.tab == tab:
            self.top_expanded = False
        else:
            self.top_expanded, self.tab = True, tab
        self.render()

    # ── 主循环 / 窗口 ───────────────────────────────────────────────────
    def _sync_str(self) -> str:
        snap = self._snap
        if not snap["board_ok"]:
            return f"— 同步失败 {snap['sync_t']}（保留旧数据）—"
        return f"— 同步 {snap['sync_t']} —"

    def _want_w(self) -> int:
        if self.mode == "top":
            return (self.zr[2] - 12) if self.zr else self._screen[0] - 16
        return self.SIDE_W

    def _hash_vm(self, snap) -> str:
        """参与重绘判定的视图模型：结构+状态；时长/同步时刻等易变字段不进 hash
        （时长走 itemconfig 每秒续写，故无变化期间可 0 全量重绘）。"""
        vm = {
            "tab": self.tab, "mode": self.mode, "exp": self.top_expanded,
            "W": self._want_w(), "docked": self.docked, "done_all": self.done_all,
            "dopen": self.done_open,
            "ok": snap["board_ok"], "c": snap["counts"],
            "t": {g: [(t["num"], t["title"], t["state"], t["chip"], t["chip_short"],
                       t["tier"], t.get("worker_tip", ""), t["lost"],
                       t["grace"], t.get("delivered", False),
                       t["dir"], t["log"], t.get("dom", "tool"))
                      for t in snap["tickets"][g]]
                  for g in GROUPS},
            "w": [(w["num"], w["ms"], w["model"], w["src"], w["tier"], w["thought"],
                   w["channel"], w["alive"], w.get("delivered", False),
                   w["lost"], w["grace"], w["dur"] // 600, w["branch"], w["sid"][:13],
                   w["dir"], w["log"]) for w in snap["workers"]],
            # 已完席：仅哈希折叠行实际要画的 20 条（num/池/结束时间均稳定，不扰动重绘判定）
            "wd": [(w["num"], w["pool"], w["end_txt"])
                   for w in snap["workers_done"][:DONE_SEAT_CAP]],
            # #184 C：额度运行态进 hash——Tab 红点/额度页徽标不依赖激活 Tab，任何变化即全量重绘
            "qsum": [(p, (lambda e: (e["state"], e["last_429"][11:16],
                                     e.get("consec_429", 0)))(quota_state.entry(snap.get("qstate", {}), p)))
                     for p in quota_state.ALL_POOLS],
            # #289④：心跳态进 hash——行文案/红条随心跳变化即全量重绘（快照内存读，零盘 IO）
            "hb": tuple((snap.get("heartbeat") or {}).get(k) for k in
                        ("state", "round", "ver", "alert", "sentinel_red", "desk_red")),
            # #287：用量投影进 hash——日切换态+采集时刻+今日摘要（账本重建即全量重绘；
            # 数据源为 snapshot 内存副本，hash 构造零盘 IO）
            "u": (snap.get("usage", {}).get("ok"), snap.get("usage", {}).get("asOf"),
                  self.usage_day,
                  (snap.get("usage", {}).get(self.usage_day) or {}).get("total"),
                  (snap.get("usage", {}).get(self.usage_day) or {}).get("calls"),
                  (snap.get("usage", {}).get("today") or {}).get("total")),
        }
        if self.tab == self.TAB_PLAN:
            vm["plan"] = [(name, done, total, [(i.get("id"), i.get("status"),
                                               i.get("issue")) for i in items])
                          for name, done, total, items in self._plan_data()]
        elif self.tab == self.TAB_QUOTA:
            # #184 E + #191 B：全名单摘要进 hash——用量/授权/运行态/余额 API 任一变化
            # 即全量重绘（quota_page_data 内部全缓存读：roster/entitlement 走 mtime、
            # usage 走 5min TTL 增量、balance 走账本文件 mtime 缓存，每秒 hash 不碰盘/网）
            def _bal(r):
                b = r.get("balance") or {}
                return (b.get("kind"), b.get("tokens_pct"), b.get("next_reset"),
                        b.get("expires_at"), b.get("days_left"))
            vm["quota"] = [(r["label"], r["has_key"], r["ent"], r["run_state"],
                            r["run_detail"]["last_429"][11:16],
                            tuple(sorted((s, b["used_units"], b["remaining_units"])
                                         for s, b in r["usage"].items())),
                            r["runs_used_m"], _bal(r))
                           for r in quota_page_data()]
            vm["peak"] = _peak_now()
        return json.dumps(vm, sort_keys=True, ensure_ascii=False, default=str)

    def _tick(self) -> None:
        try:
            self.render()
        except Exception:  # noqa: BLE001 — 单帧异常不杀渲染循环
            pass
        self.root.after(1000, self._tick)

    def render(self) -> None:
        t0 = time.perf_counter()
        snap = self.store.snapshot()
        self._snap = snap
        hv = self._hash_vm(snap)
        full = self._force or hv != self._hash
        why = ""
        if full:
            if self._force:
                why = "force"
            elif self._hash is None:
                why = "init"
            else:
                a, b = json.loads(self._hash), json.loads(hv)
                why = ",".join(k for k in set(a) | set(b) if a.get(k) != b.get(k))
        if full:
            self.cv.delete("all")
            self._tip_destroy()   # 画布项已重建——tooltip 一并收（#211）
            self.W = self._want_w()
            self._pulse, self._live, self._live_txt, self._exit_live = {}, {}, {}, {}
            self._sync_iid = None
            (self.render_top if self.mode == "top" else self.render_side)()
            self._hash = hv
            self._force = False
            self.perf["full"] += 1
        else:
            self._pulse_tick()
            self.perf["pulse"] += 1
        self._apply_geom()
        self._perf_log(t0, full, why)

    def _dur_str(self, num, wmap=None) -> str:
        if wmap is None:
            wmap = self._wmap()
        w = wmap.get(str(num))
        if not w:
            return "?"
        if w["alive"] and w["start_ep"]:
            return dur_txt(time.time() - w["start_ep"])
        return dur_txt(w["dur"])

    def _pulse_tick(self) -> None:
        """秒级动画：只 itemconfig 缓存 item id，不重建画布（B.1）。"""
        cv = self.cv
        on = int(time.time()) % 2 == 0
        for iid, (hi, lo) in self._pulse.items():
            cv.itemconfig(iid, fill=hi if on else lo)
        wmap = self._wmap()
        for iid, (prefix, num, lo, hi, fnt) in self._live.items():
            # #455：续写重测——变宽即按登记的像素预算切头留尾，不顶溢
            txt = self._fit_e(prefix + self._dur_str(num, wmap), lo, hi, fnt)
            if self._live_txt.get(iid) != txt:
                self._live_txt[iid] = txt
                cv.itemconfig(iid, text=txt)
        for iid, (ep, lo, hi, fnt) in self._exit_live.items():   # 退席时长每秒续写（#172）
            txt = self._fit_e(f"退席 {dur_txt(max(0, time.time() - ep))}", lo, hi, fnt)
            if self._live_txt.get(iid) != txt:
                self._live_txt[iid] = txt
                cv.itemconfig(iid, text=txt)
        if self._sync_iid is not None:
            cv.itemconfig(self._sync_iid, text=self._sync_str())

    def _perf_log(self, t0, full, why="") -> None:
        ms = (time.perf_counter() - t0) * 1000
        self.perf["ms_sum"] += ms
        self.perf["n"] += 1
        lag = None
        if self._click_t0 is not None:
            lag = (t0 - self._click_t0) * 1000
            self._click_t0 = None
        if self.perf_path:
            try:
                with open(self.perf_path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({
                        "t": round(time.time(), 3), "ev": "render", "full": bool(full),
                        "items": len(self.cv.find_all()), "ms": round(ms, 2),
                        "why": why,
                        "click_lag_ms": None if lag is None else round(lag, 1)}) + "\n")
            except OSError:
                pass

    def toggle_mode(self) -> None:
        self._click_t0 = time.perf_counter()
        self.mode = "top" if self.mode == "side" else "side"
        save_pref(self.mode)
        self.top_expanded = False
        self._geom = None
        self.render()
        self._apply_geom()

    def toggle_pin(self) -> None:
        self.docked = not self.docked
        self._geom = None

    def _press(self, e) -> None:
        if not self.docked and e.y < 30 and e.x < self.W - 160:
            self.drag_off = (e.x, e.y)

    def _drag(self, e) -> None:
        if self.drag_off and not self.docked:
            self.root.geometry(f"+{self.root.winfo_x() + e.x - self.drag_off[0]}"
                               f"+{self.root.winfo_y() + e.y - self.drag_off[1]}")
            self._geom = None

    def _apply_geom(self) -> None:
        """geometry 仅在目标值变化时 set（B.2）；winfo 只在 init 查过屏幕尺寸。"""
        zr = self.zr
        sw, sh = self._screen
        w = self._want_w()
        if self.mode == "top":
            h = self.top_h if self.top_expanded else self.BAR_H
        else:
            h = zr[3] if zr else sh - 80
        if self.docked:
            if zr:
                x, yy = ((zr[0] + 6, max(0, zr[1] - h - 6)) if self.mode == "top"
                         else (zr[0] + zr[2] + 6, zr[1]))
            else:  # 停靠但找不到 ZCode 窗口——沿用 v5 回落位
                x, yy = (8, 8) if self.mode == "top" else (sw - w - 8, 40)
            g = f"{w}x{h}+{x}+{yy}"
        else:
            g = f"{w}x{h}"       # 自由模式不动位置，拖拽由 _drag 直接 +x+y
        if g != self._geom:
            self.root.geometry(g)
            self._geom = g

    def follow(self) -> None:
        self._apply_geom()
        self.root.after(800, self.follow)

    def _follow_host(self) -> None:
        """#599：主窗最小化跟随——after 2000ms 主线程消费后台采样 flag：主窗
        IsIconic→withdraw（消失）、还原→deiconify（复现）；探不到主窗时 flag
        由桌面层监测落（全部最小化=桌面可见→隐藏）。deiconify 后 _geom 置空并
        就地重施 geometry（overrideredirect 窗 remap 后位置确定性复位）。决策走
        纯函数 host_follow_action（幂等——单步异常下一周期自愈重试）。"""
        act = host_follow_action(self.host_want_hide, self.host_hidden)
        try:
            if act == "withdraw":
                self.root.withdraw()
                self.host_hidden = True
            elif act == "deiconify":
                self.root.deiconify()
                self._geom = None
                self._apply_geom()
                self.host_hidden = False
        except Exception:  # noqa: BLE001 — 单步异常不杀跟随循环
            pass
        self.root.after(2000, self._follow_host)

    def _switch(self, tab) -> None:
        self._click_t0 = time.perf_counter()
        self.tab = tab
        self.render()

    def _toggle_fold(self) -> None:
        self._click_t0 = time.perf_counter()
        self.done_all = not self.done_all
        self.render()

    def _toggle_done_fold(self) -> None:
        self._click_t0 = time.perf_counter()
        self.done_open = not self.done_open
        self.render()

    def run(self) -> None:
        self.root.mainloop()


def _selftest() -> bool:
    """#720 离线自检（零 GUI 零 fs 访问）：图标目录派生单点 worker_wd 的 codex/
    正例 + legacy 负例 + 空分支缺席态。与 huddata selftest_codex_dirkey（K 组）
    互为数据面/交互面两层锚。"""
    checks: list[tuple[str, bool]] = [
        ("H1 #720 codex/ 正例：剥前缀平面短键（WORKERS_ROOT 一级寻址契约）",
         worker_wd("codex/t683-language-m18") == WORKERS / "t683-language-m18"),
        ("H2 #720 legacy 负例：t<N>- 卡寻址不变",
         worker_wd("t258-legacy-seat") == WORKERS / "t258-legacy-seat"),
        ("H3 空分支 → None（图标缺席态原语义）", worker_wd("") is None),
    ]
    for name, ok in checks:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    all_ok = all(o for _, o in checks)
    print("HUD SELFTEST:", "PASS" if all_ok else "FAIL")
    return all_ok


if __name__ == "__main__":
    if "--self-test" in sys.argv or "--selftest" in sys.argv:  # #720：先于 GUI 链路
        raise SystemExit(0 if _selftest() else 1)
    install_crash_hooks()
    if "--demo-crash" in sys.argv:   # #216 验收锚点：构造未捕获异常演示 crash.log
        raise RuntimeError("hud-crash.log 机制演示（#216 验收）")
    if "--ensure" in sys.argv:
        ensure_hud()
    else:
        if not _acquire_instance_mutex():   # 已有实例——静默退出（#216 防双开跳动）
            sys.exit(0)
        hud = Hud()      # 修法3：Tk 初始化成功才落锁——闪退实例不留脏锁
        try:
            LOCK.write_text(json.dumps(
                {"pid": os.getpid(), "born": _proc_born(os.getpid()),
                 "ts": time.strftime("%Y-%m-%d %H:%M:%S")}),
                encoding="utf-8")
        except Exception:  # noqa: BLE001 — 锁写失败不阻断 UI
            pass
        hud.run()
