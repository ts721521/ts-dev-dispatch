# -*- coding: utf-8 -*-
"""gc.py — 执行席工作树空间回收（调度协议 R13 的自动回收条款）。

回收规则（保守多层护栏，任一不满足即跳过）：
 1. 只处理 mb-workers/ 下 `t<数字>-` 命名目录（_dispatch/env-baselines 等永不触碰）；
 2. 对应 issue 必须 closed 且带 S-已合 或 S-废单 标签；
 3. runs.json 必须证明目录归属；关联 worker/reviewer PID 必须均可核实为不活跃；
 4. 工作树分支相对 origin/main 必须无未合并提交（防丢工作）；
 5. 距 issue 关单须 ≥ --min-age-hours（默认 2h，冷静期）；
 6. 必须 clean（含未跟踪文件），fetch/status/归属失败均保留；执行前与归档后重核同一 HEAD/记录；
 7. 删除前把 session.log 尾部+commit 摘要留档到 _dispatch/gc-log/<issue>.md（不是完整备份）。

另：报告已合入 main 的远端分支（仅报告不自动删——删远端分支属删除性操作，须协调人确认）。

用法：
  python gc.py status                    # 报告各工作树大小/可回收性/可删远端分支
  python gc.py run [--min-age-hours N]   # 执行回收
  python gc.py --self-test               # #193 B2：删除范围护栏断言（不触网不删除）
"""
import base64
import csv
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
from urllib.parse import urlsplit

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
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        raise ValueError("PID 未知——保留目录")
    if os.name != "nt":
        try:
            cp = subprocess.run(
                ["ps", "-p", str(pid), "-o", "pid=,stat="],
                capture_output=True, text=True, timeout=15,
            )
        except Exception as exc:  # noqa: BLE001
            raise ValueError("PID 查询失败——保留目录") from exc
        lines = [ln.strip() for ln in (cp.stdout or "").splitlines() if ln.strip()]
        if not lines:
            if cp.returncode in (0, 1):
                return False
            raise ValueError("PID 查询失败——保留目录")
        parts = lines[0].split()
        if len(parts) < 2 or not parts[0].isdigit() or int(parts[0]) != pid:
            raise ValueError("PID 查询结果未知——保留目录")
        return not parts[1].upper().startswith("Z")
    cp = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                        capture_output=True, text=True, timeout=15,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if cp.returncode != 0:
        raise ValueError("PID 查询失败——保留目录")
    output = cp.stdout.strip()
    if output in ("INFO: No tasks are running which match the specified criteria.",
                  "信息: 没有运行的任务匹配指定标准。", "信息: 没有运行的任务匹配指定标准。 "):
        return False
    rows = list(csv.reader(output.splitlines()))
    if not rows or any(len(row) < 2 or not row[1].isdigit() for row in rows):
        raise ValueError("PID 查询结果未知——保留目录")
    if any(int(row[1]) == pid for row in rows):
        return True
    raise ValueError("PID 查询未返回指定进程的明确状态——保留目录")


def dir_size_mb(path: Path) -> float:
    total = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    return total / 1048576


def hours_since(iso: str) -> float:
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - dt).total_seconds() / 3600
    except ValueError:
        raise ValueError("关单时间不可核实——保留目录")


def _plain_path(path: Path) -> Path:
    """Reject redirecting ancestors before resolve; no adoption of legacy paths."""
    absolute = path.absolute()
    for part in [*reversed(absolute.parents), absolute]:
        st = part.lstat()
        if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
            raise ValueError("路径含链接或 reparse point——保留目录")
    return absolute.resolve(strict=True)


def _git(d: Path, *args: str) -> str:
    cp = subprocess.run(["git", "-C", str(d), *args], capture_output=True,
                        text=True, encoding="utf-8", timeout=60)
    if cp.returncode != 0:
        # Do not expose stderr: a remote URL may embed credentials.
        raise ValueError("Git 核验失败——保留目录")
    return cp.stdout.strip()


def _origin_matches(origin: str) -> bool:
    expected = urlsplit(API)
    if re.match(r"^[^/@:]+@[^/:]+:", origin):
        host, path = origin.split("@", 1)[1].split(":", 1)
        return host.lower() == expected.hostname and path.rstrip("/").removesuffix(".git") == REPO
    parsed = urlsplit(origin)
    if parsed.scheme not in ("http", "https", "ssh") or parsed.query or parsed.fragment:
        return False
    if parsed.hostname != expected.hostname:
        return False
    if parsed.scheme in ("http", "https") and parsed.port != expected.port:
        return False
    return parsed.path.strip("/").removesuffix(".git") == REPO


def _record_paths(entry: dict) -> list[Path]:
    paths = []
    for field in ("worktree", "cwd", "log"):
        if field in entry:
            value = entry[field]
            if not isinstance(value, str) or not value:
                raise ValueError("账本路径未知——保留目录")
            raw = Path(value)
            if not raw.is_absolute():
                raise ValueError("账本路径不是绝对路径——保留目录")
            paths.append(raw.parent if field == "log" else raw)
    return paths


def _local_snapshot(d: Path, num: str) -> dict:
    root = _plain_path(WORKERS_ROOT)
    candidate = _plain_path(d)
    if candidate.parent != root or candidate == root:
        raise ValueError("目录不在受管根直属范围——保留目录")
    gitdir = _plain_path(candidate / ".git")
    if not gitdir.is_dir() or gitdir.parent != candidate:
        raise ValueError("不是本工具的独立 clone——保留目录")
    if _plain_path(Path(_git(candidate, "rev-parse", "--show-toplevel"))) != candidate:
        raise ValueError("Git 根不符——保留目录")
    if not _origin_matches(_git(candidate, "config", "--get", "remote.origin.url")):
        raise ValueError("来源仓身份不符——保留目录")
    if _git(candidate, "symbolic-ref", "--short", "HEAD") != d.name:
        raise ValueError("分支与目录不符——保留目录")
    runs = load_runs()
    if not isinstance(runs, dict) or not isinstance(runs.get(num), dict):
        raise ValueError("缺少原运行归属——保留目录")
    related = {}
    for key, entry in runs.items():
        if not isinstance(entry, dict):
            if key == num or key.startswith(num + "-"):
                raise ValueError("关联运行记录不完整——保留目录")
            continue
        is_related = key == num or key.startswith(num + "-") or entry.get("branch") == d.name
        paths = _record_paths(entry) if is_related else []
        # Include records under other keys when their explicit path points here.
        if not is_related:
            for field in ("worktree", "cwd", "log"):
                value = entry.get(field)
                if isinstance(value, str) and value:
                    raw = Path(value).parent if field == "log" else Path(value)
                    if raw.is_absolute() and raw.absolute() == candidate:
                        is_related = True
                        paths = _record_paths(entry)
                        break
        if not is_related:
            continue
        if entry.get("branch") != d.name or not paths or any(_plain_path(p) != candidate for p in paths):
            raise ValueError("关联运行路径/分支归属不符——保留目录")
        if pid_alive(entry.get("pid")):
            raise ValueError("关联 worker/reviewer 进程存活——保留目录")
        related[key] = entry
    head = _git(candidate, "rev-parse", "HEAD")
    if not re.fullmatch(r"[0-9a-fA-F]{40,64}", head):
        raise ValueError("HEAD 不可核实——保留目录")
    if _git(candidate, "status", "--porcelain", "--untracked-files=all"):
        raise ValueError("存在未提交或未跟踪工作——保留目录")
    st, gst = candidate.stat(), gitdir.stat()
    return {"path": str(candidate), "head": head, "branch": d.name,
            "identity": (st.st_dev, st.st_ino, gst.st_dev, gst.st_ino),
            "records": json.dumps(related, sort_keys=True, ensure_ascii=False)}


def _assess_candidate(d: Path, num: str, min_age_hours: float) -> dict:
    before = _local_snapshot(d, num)
    iss = gitea("GET", f"/repos/{REPO}/issues/{num}")
    labels = [lb["name"] if isinstance(lb, dict) else lb for lb in iss.get("labels", [])]
    if iss.get("state") != "closed" or not any(x in labels for x in ("S-已合", "S-废单")):
        raise ValueError("issue 未关或未标已合/废单")
    if hours_since(iss.get("closed_at") or iss.get("updated_at", "")) < min_age_hours:
        raise ValueError("关单冷静期未满")
    _git(d, "fetch", "-q", "origin", "main")
    counts = _git(d, "rev-list", "--left-right", "--cherry-pick", "--count", "origin/main...HEAD").split()
    if len(counts) != 2 or not all(c.isdigit() for c in counts) or counts[1] != "0":
        raise ValueError("存在未合入 main 的提交或合入证据未知")
    after = _local_snapshot(d, num)
    if before != after:
        raise ValueError("核验期间工作目录/运行记录已变化——保留目录")
    return after


def assess(min_age_hours: float) -> list[dict]:
    rows = []
    _plain_path(WORKERS_ROOT)
    for d in sorted(WORKERS_ROOT.iterdir()):
        m = DIR_RE.match(d.name)
        if not (m and d.is_dir()):
            continue
        row = {"dir": d.name, "issue": m.group(1), "mb": 0,
               "reclaim": False, "reason": ""}
        try:
            row["snapshot"] = _assess_candidate(d, m.group(1), min_age_hours)
            row["mb"] = round(dir_size_mb(d), 1)
            row["reclaim"] = True
            row["reason"] = "可回收"
        except Exception:  # noqa: BLE001 — fail closed; never leak remote/config values
            row["reason"] = "归属/状态/合入证据不可确认——保留目录"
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
                    fresh = _assess_candidate(d, r["issue"], min_age)
                    if fresh != r["snapshot"]:
                        raise ValueError("评估后 HEAD/运行归属变化")
                    archive_before_delete(d, r["issue"])
                    if _local_snapshot(d, r["issue"]) != fresh:
                        raise ValueError("归档后工作目录/运行归属变化")
                    shutil.rmtree(d, onerror=_force_rm)
                    print(f"[RECLAIMED] {r['dir']} ({r['mb']} MB)")
                except Exception:  # noqa: BLE001 — 单目录失败不中断整轮
                    print(f"[SKIP] {r['dir']}: 核验或删除未完成，保留待检查")
        print("回收完成")
    else:
        print("（status 模式，未删除；执行: gc.py run）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
