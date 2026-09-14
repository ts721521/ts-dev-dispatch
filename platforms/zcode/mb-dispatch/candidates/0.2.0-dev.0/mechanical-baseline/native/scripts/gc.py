# -*- coding: utf-8 -*-
"""gc.py — 执行席工作树空间回收（调度协议 R13 的自动回收条款）。

回收规则（保守多层护栏，任一不满足即跳过）：
 1. 只处理 mb-workers/ 下 `t<数字>-` 命名目录（_dispatch/env-baselines 等永不触碰）；
 2. 对应 issue 必须 closed 且带 S-已合 或 S-废单 标签；
 3. runs.json 中该 issue 若有存活进程（正在返工/执行）→ 跳过；
 4. 工作树分支相对 origin/main 必须无未合并提交（防丢工作）；
 5. 距 issue 关单须 ≥ --min-age-hours（默认 2h，冷静期）；
 6. 删除前把 session.log 尾部+commit 摘要留档到 _dispatch/gc-log/<issue>.md。

另：报告已合入 main 的远端分支（仅报告不自动删——删远端分支属删除性操作，须协调人确认）。

用法：
  python gc.py status                    # 报告各工作树大小/可回收性/可删远端分支
  python gc.py run [--min-age-hours N]   # 执行回收
  python gc.py --self-test               # #193 B2：删除范围护栏断言（不触网不删除）
"""
import base64
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

API = "http://192.168.3.2:8418/api/v1"
REPO = "tianshuai/s3d-e3d-modelbridge"
WORKERS_ROOT = Path(r"C:\Github\mb-workers")
RUNS = WORKERS_ROOT / "_dispatch" / "runs.json"
GC_LOG = WORKERS_ROOT / "_dispatch" / "gc-log"
DIR_RE = re.compile(r"^t(\d+)-")


def gitea(method: str, path: str, payload: dict | None = None) -> object:
    out = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=http\nhost=192.168.3.2:8418\nusername=tianshuai\n",
        capture_output=True, text=True, encoding="utf-8").stdout
    pw = next(ln.split("=", 1)[1] for ln in out.splitlines() if ln.startswith("password="))
    auth = base64.b64encode(f"tianshuai:{pw}".encode()).decode()
    req = urllib.request.Request(f"{API}{path}", method=method)
    req.add_header("Authorization", f"Basic {auth}")
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req.add_header("Content-Type", "application/json; charset=utf-8")
    with urllib.request.urlopen(req, data) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body) if body else {}


def load_runs() -> dict:
    return json.loads(RUNS.read_text(encoding="utf-8")) if RUNS.exists() else {}


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"],
                         capture_output=True, text=True).stdout
    return str(pid) in out


def dir_size_mb(path: Path) -> float:
    total = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    return total / 1048576


def hours_since(iso: str) -> float:
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - dt).total_seconds() / 3600
    except ValueError:
        return 1e9  # 解析失败视为"很久以前"由上层判断——保守起见给大值


def assess(min_age_hours: float) -> list[dict]:
    runs = load_runs()
    rows: list[dict] = []
    for d in sorted(WORKERS_ROOT.iterdir()):
        m = DIR_RE.match(d.name)
        if not (m and d.is_dir()):
            continue
        num = m.group(1)
        entry = runs.get(num, {})
        row = {"dir": d.name, "issue": num, "mb": round(dir_size_mb(d), 1),
               "reclaim": False, "reason": ""}
        try:
            iss = gitea("GET", f"/repos/{REPO}/issues/{num}")
            labels = [lb["name"] if isinstance(lb, dict) else lb for lb in iss.get("labels", [])]
            done = iss.get("state") == "closed" and any(x in labels for x in ("S-已合", "S-废单"))
            if not done:
                row["reason"] = f"issue 未关或未标已合/废单（{iss.get('state')}/{'/'.join(labels)}）"
            elif pid_alive(entry.get("pid")):
                row["reason"] = "进程存活（执行/返工中）"
            else:
                git = lambda *a: subprocess.run(  # noqa: E731
                    ["git", "-C", str(d), *a], capture_output=True, text=True, encoding="utf-8")
                git("fetch", "-q", "origin", "main")
                # 补丁等价判定：rebase 合并后原 commit SHA 不在 main 但补丁已在，
                # 必须用 --cherry-pick 排除 patch-equivalent，否则误判"未合提交"
                ahead = git("rev-list", "--left-right", "--cherry-pick", "--count",
                            "origin/main...HEAD")
                if ahead.returncode != 0:
                    # G2 修复：git 校验不可用（残尸/损坏目录）降级为仅报告——
                    # 无法排除"带未合工作且 .git 损坏"的场景，自动删除风险不可控
                    row["reason"] = "git 校验不可用（目录损坏/残尸）——仅报告，人工 --force 处置"
                else:
                    # 输出 "L\tR"：R = HEAD 有而 main 无的提交数（已排除补丁等价）
                    cnt = ahead.stdout.strip().split("\t")[-1] if "\t" in ahead.stdout.strip() else "?"
                    if cnt not in ("0", ""):
                        # 补丁等价在 rebase 上下文变化时失效（patch-id 漂移）。
                        # 回退判据：本地领先提交的 subject 全部已存在于 origin/main → 语义已合。
                        subs = git("log", "--format=%s", "origin/main..HEAD").stdout.splitlines()
                        main_subs = set(git("log", "--format=%s", "-500", "origin/main").stdout.splitlines())
                        if subs and all(s.strip() in main_subs for s in subs if s.strip()):
                            cnt = "SUBJECT-MATCH"  # G2：仅报告，不自动放行（重名假阳性）
                    if cnt != "0":
                        row["reason"] = f"有 {cnt} 个未合入 main 的提交"
                    else:
                        age = hours_since(iss.get("closed_at") or iss.get("updated_at", ""))
                        if age < min_age_hours:
                            row["reason"] = f"冷静期未满（关单 {age:.1f}h < {min_age_hours}h）"
                        else:
                            row["reclaim"] = True
                            row["reason"] = "可回收"
        except Exception as exc:  # noqa: BLE001 — 单目录异常不阻断整体
            row["reason"] = f"评估异常: {exc}"
        rows.append(row)
    return rows


def merged_remote_branches() -> list[str]:
    res = subprocess.run(["git", "branch", "-r", "--merged", "origin/main"],
                         cwd=WORKERS_ROOT.parent / "s3d-e3d-modelbridge",
                         capture_output=True, text=True, encoding="utf-8").stdout
    return [b.strip() for b in res.splitlines()
            if re.search(r"origin/t\d+-", b) and "HEAD" not in b]


def archive_before_delete(d: Path, num: str) -> None:
    GC_LOG.mkdir(parents=True, exist_ok=True)
    log = d / "session.log"
    sid_line = ""
    tail = "(无)"
    if log.exists():
        with log.open("rb") as fh:  # G3：seek 尾部 4KB，不整读数十 MB
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 4096))
            tail = fh.read().decode("utf-8", errors="replace")[-800:]
        m = (re.search(r'"sessionId":\s*"(sess_[0-9a-f-]+)"', tail)
             or re.search(r"session (?:created|resumed): (sess_[0-9a-f-]+)", tail))
        if m:
            sid_line = f"sessionId: {m.group(1)}（尾部命中）"
    commits = subprocess.run(["git", "-C", str(d), "log", "--oneline", "-5"],
                             capture_output=True, text=True, encoding="utf-8").stdout
    (GC_LOG / f"issue-{num}.md").write_text(
        f"# GC 留档 {d.name}（{time.strftime('%Y-%m-%d %H:%M:%S')}）\n\n{sid_line}\n"
        f"## commits\n```\n{commits}```\n## session.log 尾部\n```\n{tail}```\n",
        encoding="utf-8")


def _force_rm(func, path: str, _exc) -> None:  # noqa: ANN001 — shutil onerror 协议
    try:
        if not os.path.exists(path):
            return  # G3：路径已消失（并发删除/半删）——吞掉防中断整轮
        os.chmod(path, stat.S_IWRITE)  # Windows git 对象带只读位，清掉后重试
        func(path)
    except FileNotFoundError:
        pass


def self_test() -> bool:
    """#193 B2：删除范围护栏断言——gc 的候选枚举（assess）与删除执行（rmtree 目标
    =WORKERS_ROOT/<row['dir']>，而 row['dir'] 恒出自 DIR_RE 过滤的目录名）双重同源，
    结构上不存在触碰 _dispatch 的旁路；本节把「只碰 t<数字>- 工作树」从口头审计
    固化为机器断言。背景：2026-08-30 07:55 _dispatch 整目录被清空事故——取证结论
    凶手是工人自检 rmtree 地雷而非本工具（docs/dispatch/20260830-incident-dispatch-wipe.md），
    此断言防未来重构引入回归。"""
    checks: list[tuple[str, bool]] = []

    def ck(name: str, ok: bool) -> None:
        checks.append((name, ok))

    for name in ("_dispatch", "env-baselines", "gc-log", "snapshots"):
        ck(f"DIR_RE 不匹配守护目录 {name}", DIR_RE.match(name) is None)
    ck("DIR_RE 锚定行首（路径前缀不可注入）", DIR_RE.match("x-t999-") is None)
    m = DIR_RE.match("t999-selftest")
    ck("DIR_RE 匹配标准工单目录", bool(m) and m.group(1) == "999")

    sand = Path(tempfile.mkdtemp(prefix="mb-gc-selftest-"))
    saved_root, saved_gitea = WORKERS_ROOT, gitea
    try:
        for name in ("_dispatch", "env-baselines", "t999-selftest", "random-dir"):
            (sand / name).mkdir()
        (sand / "_dispatch" / "runs.json").write_text("{}", encoding="utf-8")
        globals()["WORKERS_ROOT"] = sand

        def _no_net(*_a, **_k):
            raise RuntimeError("self-test 不触网")

        globals()["gitea"] = _no_net
        rows = assess(2.0)
        names = [r["dir"] for r in rows]
        ck("assess 只枚举 t<数字>- 目录（沙箱含 _dispatch/env-baselines/杂名）",
           names == ["t999-selftest"])
        ck("守护目录 _dispatch 绝不入候选", "_dispatch" not in names)
    finally:
        globals()["WORKERS_ROOT"], globals()["gitea"] = saved_root, saved_gitea
        shutil.rmtree(sand, ignore_errors=True)

    for name, ok in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}")
    return all(ok for _, ok in checks)


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--self-test":
        ok = self_test()
        print("SELF-TEST:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    do_run = len(sys.argv) > 1 and sys.argv[1] == "run"
    min_age = 2.0
    if "--min-age-hours" in sys.argv:
        min_age = float(sys.argv[sys.argv.index("--min-age-hours") + 1])
    rows = assess(min_age)
    print(f"{'目录':<26}{'MB':>7}  可回收  原因")
    for r in rows:
        print(f"{r['dir']:<26}{r['mb']:>7}  {'✓' if r['reclaim'] else '×':^4}  {r['reason']}")
    freed = sum(r["mb"] for r in rows if r["reclaim"])
    print(f"\n可释放合计: {freed:.1f} MB")
    branches = merged_remote_branches()
    if branches:
        print(f"已合入 main 的远端分支（可删，须协调人确认）: {', '.join(branches)}")
    if do_run:
        for r in rows:
            if r["reclaim"]:
                d = WORKERS_ROOT / r["dir"]
                try:
                    archive_before_delete(d, r["issue"])
                    shutil.rmtree(d, onerror=_force_rm)
                    print(f"[RECLAIMED] {r['dir']} ({r['mb']} MB)")
                except Exception as exc:  # noqa: BLE001 — 单目录失败不中断整轮
                    print(f"[SKIP] {r['dir']}: 删除中断({exc})，下轮 housekeep 自愈")
        print("回收完成")
    else:
        print("（status 模式，未删除；执行: gc.py run）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
