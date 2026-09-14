# -*- coding: utf-8 -*-
"""rebuild_runs.py — #195 补充卡 D3：runs.json 可重建性（2026-08-30 _dispatch 清空事故
恢复从手工 30 分钟降到一条命令；事故取证见 docs/dispatch/20260830-incident-dispatch-wipe.md）。

数据源三线收敛（缺一线只降级该字段，不失败）：
  ①Gitea open 工单（S-执行中/S-排队）——单号/分支意图/难度标签；
  ②远端分支 git ls-remote --heads——(codex/)?t<N>-<短名> 命名映射回单号（#720 认
    codex/ 前缀卡），取 head SHA；
  ③本地工作树 C:/Github/mb-workers/t<N>-*——目录在位即记 exists_worktree
    （目录恒为剥前缀平面短键，#713/#720 spawn.worktree_dirname 契约）。

产物：每个可辨认单号一条**惰性骨架**——status="rebuilt"（非 running：gate DEAD-CHECK/
recover/REVIEW-DUE 全部跳过，绝不误续跑；调度席人工核实后手工改回 running 或直接审查）。
pid/sessionId 等进程态不可重建，诚实缺省。原 runs.json 存在时默认合并保留既有字段
（ rebuilt 不覆盖真实账目），--write 才落盘；缺省 dry-run 只打印 diff 审视。

用法：
  python rebuild_runs.py            # dry-run：打印重建骨架与现有 runs.json 的差异审视
  python rebuild_runs.py --write    # 合并写入 runs.json（保留既有键；新键补入）
  python rebuild_runs.py --self-test

stdlib-only + spawn 单源（worktree_dirname 目录短键，#720；spawn 本身亦 stdlib-only）；
凭据经 git credential fill（api 同源），密码严禁打印/落盘。
"""
import json
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import spawn  # #720：分支→工作树目录短键单源（worktree_dirname；codex/ 前缀卡重建）

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

API = "http://192.168.3.2:8418/api/v1"
REPO = "tianshuai/s3d-e3d-modelbridge"
MAIN_REPO = Path(r"C:\Github\s3d-e3d-modelbridge")
WORKERS_ROOT = Path(r"C:\Github\mb-workers")
RUNS = WORKERS_ROOT / "_dispatch" / "runs.json"
# #720：认 codex/ 前缀（跨 AI 卡现行约定，spawn BRANCH_HEALTHY_RE 同形）；group(1)=单号
BRANCH_RE = re.compile(r"^(?:codex/)?t(\d+)-[a-z0-9-]+$")


def _auth() -> str:
    import base64
    out = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=http\nhost=192.168.3.2:8418\nusername=tianshuai\n",
        capture_output=True, text=True, encoding="utf-8", timeout=5).stdout
    pw = next(ln.split("=", 1)[1] for ln in out.splitlines() if ln.startswith("password="))
    return base64.b64encode(f"tianshuai:{pw}".encode()).decode()


def gitea(method: str, path: str, payload: dict | None = None) -> object:
    req = urllib.request.Request(f"{API}{path}", method=method)
    req.add_header("Authorization", f"Basic {_auth()}")
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req.add_header("Content-Type", "application/json; charset=utf-8")
    with urllib.request.urlopen(req, data, timeout=15) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body) if body else {}


def collect(open_issues: list[dict], remote_heads: list[str],
            worker_dirs: list[str], now: str | None = None) -> dict:
    """三线数据源 → 重建骨架（纯函数，供自检注入）。返回 {str(num): entry}。

    分支映射：远端 heads 优先、本地工作树名兜底（t<N>-<短名> 命名回单号）——
    每单取自己的分支名，绝不 first-match 错配；open 单无任何分支痕迹 → 缺省 t<N>-work。
    """
    tier_of: dict[str, str] = {}
    for iss in open_issues:
        names = [lb["name"] if isinstance(lb, dict) else lb for lb in iss.get("labels", [])]
        tier_of[str(iss["number"])] = next(
            (t for t in ("T0", "T1", "T2", "T3") if t in names), "")
    # 防脏数据：open 但已挂终态标签（S-已合/S-废单）的单不入重建
    open_nums = {str(i["number"]) for i in open_issues
                 if not any((lb["name"] if isinstance(lb, dict) else lb)
                            in ("S-已合", "S-废单") for lb in i.get("labels", []))}
    branch_pool = [b for b in remote_heads if BRANCH_RE.match(b)]
    branch_pool += [d for d in worker_dirs
                    if BRANCH_RE.match(d) and d not in branch_pool]
    head_of: dict[str, str] = {}
    for b in branch_pool:  # 远端先入 → 同号本地名不覆盖远端口径
        head_of.setdefault(BRANCH_RE.match(b).group(1), b)
    pool = open_nums | set(head_of)
    rebuilt: dict[str, dict] = {}
    stamp = now or time.strftime("%Y-%m-%d %H:%M:%S")
    for num in sorted(pool, key=int):
        branch = head_of.get(num, f"t{num}-work")
        # #720：codex/ 前缀卡 worktree 探测走剥前缀平面短键（旧码整名比对必 miss
        # → 缺 worktree 字段；目录名绝不携带 codex/ 嵌套，spawn.worktree_dirname 契约）
        wt_name = spawn.worktree_dirname(branch)
        entry = {
            "branch": branch,
            "tier": tier_of.get(num, ""),
            "status": "rebuilt",  # 惰性：gate 全链跳过，绝不误续跑（docstring 口径）
            "rebuiltAt": stamp,
            "note": "rebuild_runs 重建骨架——进程态不可重建；核实后手工置 running 或直接审查",
        }
        if wt_name in worker_dirs:
            entry["worktree"] = str(WORKERS_ROOT / wt_name)
        rebuilt[num] = entry
    return rebuilt


def cmd_rebuild(write: bool) -> int:
    open_issues = gitea("GET", f"/repos/{REPO}/issues?state=open&type=issues&limit=50")
    heads_raw = subprocess.run(["git", "-C", str(MAIN_REPO), "ls-remote", "--heads", "origin"],
                               capture_output=True, text=True, encoding="utf-8",
                               timeout=60, check=False)
    remote_heads = [ln.split("refs/heads/")[-1].strip() for ln in heads_raw.stdout.splitlines()
                    if "refs/heads/" in ln]
    worker_dirs = [d.name for d in WORKERS_ROOT.iterdir()
                   if d.is_dir() and BRANCH_RE.match(d.name)] if WORKERS_ROOT.is_dir() else []
    rebuilt = collect(open_issues or [], remote_heads, worker_dirs)
    current = {}
    if RUNS.is_file():
        try:
            current = json.loads(RUNS.read_text(encoding="utf-8"))
        except ValueError:
            print("[WARN] 现有 runs.json 不可解析——按空账本处理（原文件保留为 .bak）")
            RUNS.rename(RUNS.with_suffix(".json.bak"))
    merged = dict(current)
    for num, entry in rebuilt.items():
        if num in current:
            continue  # 既有账目字段优先——重建只补缺口，绝不覆盖真实账
        merged[num] = entry
    new_keys = sorted(set(merged) - set(current), key=int)
    print(json.dumps({"dry_run": not write, "existing_keys": len(current),
                      "new_keys": new_keys, "merged_total": len(merged)},
                     ensure_ascii=False, indent=2))
    for num in new_keys:
        print(f"  + {num}: {json.dumps(merged[num], ensure_ascii=False)[:160]}")
    if not write:
        print("[DRY-RUN] 未写入——审视以上 diff 后加 --write 落盘")
        return 0
    if new_keys:
        tmp = RUNS.with_suffix(".tmp")
        tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        import os
        os.replace(tmp, RUNS)
        print(f"[WRITTEN] runs.json 补入 {len(new_keys)} 条重建骨架")
    else:
        print("[SKIP] 无缺口可补（runs.json 已覆盖全部可辨认单号）")
    return 0


def self_test() -> tuple[bool, str]:
    """离线自检：三线数据源注入 → 骨架字段/惰性状态/合并保留断言（不触网不动账本）。"""
    checks: list[tuple[str, bool]] = []

    def ck(name: str, ok: bool) -> None:
        checks.append((name, ok))

    issues = [{"number": 195, "labels": ["S-执行中", "T2"]},
              {"number": 196, "labels": ["S-排队"]},
              {"number": 190, "labels": ["S-已合", "T1"]},  # 已合单不在 open 集
              {"number": 683, "labels": ["S-执行中", "T3"]}]  # #720：codex/ 前缀卡
    heads = ["main", "t195-dispatch-thinning", "t196-work", "not-a-branch",
             "codex/t683-language-m18",  # #720：跨 AI 卡现行约定形态
             "codex/feature-not-num"]    # #720：codex/ 形垃圾名仍须拒收
    dirs = ["t195-dispatch-thinning", "_dispatch", "t197-x",
            "t683-language-m18"]  # #720：codex/ 卡目录=剥前缀平面短键（spawn 契约）
    rb = collect(issues, heads, dirs, now="2026-08-30 09:00:00")
    ck("195：分支从远端 heads 映射+worktree 在位+tier 入骨架",
       rb["195"]["branch"] == "t195-dispatch-thinning"
       and rb["195"]["tier"] == "T2" and "worktree" in rb["195"]
       and rb["195"]["status"] == "rebuilt")
    ck("196：t<N>-work 缺省分支+惰性 status（gate 跳过不误续跑）",
       rb["196"]["branch"] == "t196-work" and rb["196"]["status"] == "rebuilt")
    ck("197：仅本地工作树可辨认（无 open 单/无远端分支仍建骨架）",
       "197" in rb and rb["197"]["branch"] == "t197-x")
    ck("已合单 190 不入重建（open 集之外）", "190" not in rb)
    ck("非 t<N>- 命名不误收（not-a-branch/_dispatch）",
       all(v.get("branch") != "not-a-branch" for v in rb.values()))
    ck("骨架不带进程态字段（pid/sessionId 诚实缺省）",
       all("pid" not in v and "sessionId" not in v for v in rb.values()))
    ck("683 #720 codex/ 卡正例：远端分支映射回单号+分支名保真（旧码 BRANCH_RE 不认"
       " codex/ → 落 t683-work 缺省）",
       rb["683"]["branch"] == "codex/t683-language-m18"
       and rb["683"]["tier"] == "T3" and rb["683"]["status"] == "rebuilt")
    ck("683 #720 codex/ 卡正例：worktree 探测走剥前缀平面短键（目录名不带 codex/ 嵌套）",
       rb["683"].get("worktree") == str(WORKERS_ROOT / "t683-language-m18"))
    ck("#720 codex/ 形垃圾名不误收（codex/feature-not-num 无 t<号> 段）",
       all(v.get("branch") != "codex/feature-not-num" for v in rb.values()))
    report = "\n".join(f"  [{'PASS' if ok else 'FAIL'}] {name}" for name, ok in checks)
    return all(ok for _, ok in checks), report


def main() -> int:
    if "--self-test" in sys.argv:
        ok, report = self_test()
        print(report)
        print("SELF-TEST:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    return cmd_rebuild("--write" in sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
