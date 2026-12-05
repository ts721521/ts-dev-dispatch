# -*- coding: utf-8 -*-
"""dispatch_mode.py — 派单模式配置单源。

支持 A/B/C/D 四种模式。D（single-model）把执行与审查固定到同一个 Codex
模型；模式只改变模型路由，不改变工人、复杂工人和审查角色的职责。

被 spawn.py（派单路由 + mode set/show 子命令 + 度量账本）与 patrol.py（gate 模式横幅）
共用——保持零本地依赖（仅标准库），严禁 import spawn/quota_state（HUD pythonw 链上
spawn 顶层 reconfigure stdio 会炸，同 #191 教训）。

配置文件 _dispatch/dispatch-mode.json：
  {"mode": "tier|flash-all|flash-everything|single-model", "since": "YYYY-MM-DD HH:MM:SS", "note": "...",
   "history": [{"mode": ..., "since": ..., "note": ...}, ...]}
前三键=工单卡规格；history 为追加键（每次异模式切换追加一段），供 mode_at 按 spawn
时刻回算归属（A→B→A 多段实验不串档）。文件缺失/损坏/非法 mode 值 → 缺省 flash-all（黄金三角）。
"""
import json
import os
import time
from pathlib import Path

MODE_FILE = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))) / "dispatch-mode.json"
MODES = ("tier", "flash-all", "flash-everything", "single-model")
DEFAULT_MODE = "flash-all"
HISTORICAL_MODE = "tier"  # Legacy metrics attribution is independent of the dispatch default.
NOTE_MAX = 40  # 横幅 note 截断长（防长 note 撑破 gate 行）


def _now_ts() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def load_mode(path: Path | None = None) -> dict:
    """读当前模式配置：返回 {mode, since, note, history}。文件缺失/损坏/mode 非法
    → 缺省 flash-all（since 空=从未切离默认）。"""
    p = path or MODE_FILE
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(d, dict) and d.get("mode") in MODES:
            hist = [h for h in (d.get("history") or []) if isinstance(h, dict)]
            return {"mode": d["mode"], "since": str(d.get("since") or ""),
                    "note": str(d.get("note") or ""), "history": hist}
    except (OSError, ValueError):
        pass
    return {"mode": DEFAULT_MODE, "since": "", "note": "", "history": []}


def set_mode(mode: str, note: str = "", path: Path | None = None,
             now: str | None = None) -> dict:
    """切模式（#446 验收①：JSON 校验+原子写+幂等）。非法 mode 抛 ValueError；
    同模式重设=只刷 note（since 不动——运行时长不归零，幂等语义）；异模式切换=
    翻 since 并向 history 追加一段（mode_at 归属回算依据）。返回落盘后的完整配置。"""
    if mode not in MODES:
        raise ValueError(f"非法模式 {mode!r}（可选 {'|'.join(MODES)}）")
    p = path or MODE_FILE
    ts = now or _now_ts()
    cur = load_mode(p)
    cfg = {"mode": mode, "since": cur["since"], "note": str(note or ""),
           "history": list(cur["history"])}
    if cur["mode"] != mode:
        cfg["since"] = ts
        cfg["history"].append({"mode": mode, "since": ts, "note": cfg["note"]})
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)
    return cfg


def mode_at(spawn_ts: str, cfg: dict | None = None) -> str:
    """spawn 时刻的模式归属（#446 度量账本回填口径）：history 逆序找 since<=spawn_ts
    的最近一段；早于全部 history（实验前历史单）→ tier（历史 A 基线）。时刻串统一
    %Y-%m-%d %H:%M:%S 形态（字典序=时序），set_mode/mode_at 两端同约定。"""
    cfg = cfg or load_mode()
    ts = str(spawn_ts or "")
    for h in reversed(cfg.get("history") or []):
        since = str(h.get("since") or "")
        if since and since <= ts and h.get("mode") in MODES:
            return h["mode"]
    return HISTORICAL_MODE


def banner(cfg: dict | None = None, now_ep: float | None = None) -> str:
    """gate 模式横幅（#446 验收⑤）：当前模式+自切换起运行时长（防忘记切回）。
    缺省模式同样显示（对称可见）；since 空（从未切离默认）→ 显「缺省」不带时长。
    now_ep 可注入供自检。"""
    cfg = cfg or load_mode()
    since = str(cfg.get("since") or "")
    tail = ""
    if since:
        try:
            ep = time.mktime(time.strptime(since, "%Y-%m-%d %H:%M:%S"))
            hours = max(0.0, ((now_ep if now_ep is not None else time.time()) - ep) / 3600.0)
            tail = f" · 已运行 {hours:.1f}h"
        except ValueError:
            tail = ""
    note = str(cfg.get("note") or "")
    if note:
        note = f" · {note[:NOTE_MAX]}{'…' if len(note) > NOTE_MAX else ''}"
    return f"[MODE] {cfg.get('mode', DEFAULT_MODE)}（自 {since or '缺省'}{tail}）{note}"


# 模式→HUD/gate 中文短标（#446 REWORK-1 必修①增补原文口径：「按难度分（A）/Flash 全干（B）」）
MODE_CN = {"tier": "A · 均衡分级", "flash-all": "B · 黄金三角",
           "flash-everything": "C · 全快速/可升级",
           "single-model": "D · 固定单模型"}


def hud_snap(cfg: dict | None = None, now_ep: float | None = None) -> dict:
    """HUD 模式行数据源（#446 REWORK-1 必修①）：后台线程调用、渲染线程只读摘要。
    与 banner() 同一 load_mode() 单源（禁两处口径）。返回 {"mode", "since", "label"}，
    label 形态「按难度分（A）· 已跑 X.Xh」（未切离默认不带时长段）。"""
    cfg = cfg if isinstance(cfg, dict) and cfg.get("mode") in MODES else load_mode()
    label = MODE_CN.get(cfg["mode"], cfg["mode"])
    since = str(cfg.get("since") or "")
    if since:
        try:
            ep = time.mktime(time.strptime(since, "%Y-%m-%d %H:%M:%S"))
            hours = max(0.0, ((now_ep if now_ep is not None else time.time()) - ep) / 3600.0)
            label += f"· 已跑 {hours:.1f}h"
        except ValueError:
            pass
    return {"mode": cfg["mode"], "since": since, "label": label}
