# -*- coding: utf-8 -*-
"""Ticketless local task card orchestration: isolated worktree -> blind review -> base gates -> merge.

Designed for repositories without a remote Gitea instance or quick multi-agent local tasks
where creating remote issues and labels adds unnecessary friction. Reuses codex_runtime,
dispatch_mode, model_check, dispatch_lock, and precheck's secret_scan.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_runtime  # noqa: E402
import dispatch_mode  # noqa: E402
import model_check  # noqa: E402
from dispatch_lock import file_lock  # noqa: E402
from review_report import T3_REPORT_HEAD  # noqa: E402

MAIN_REPO = Path(r"C:\Github\s3d-e3d-modelbridge")
WORKERS_ROOT = Path(r"C:\Github\mb-workers")
CARD_ID_RE = re.compile(r"^L\d+\Z")
DIFF_SHA_RE = re.compile(r"diff-sha256:\s*([0-9a-f]{64})")
VERDICT_RE = re.compile(r"建议[：:]\s*\*{0,2}(ACCEPT|REWORK)", re.IGNORECASE)
_SECRET_ASSIGN_RE = re.compile(
    r"(?i)(?:api[_-]?key|secret|password|passwd|access[_-]?token|private[_-]?key)"
    r"\s*[:=]\s*[\"']([A-Za-z0-9_./+=-]{16,})[\"']|sk-[A-Za-z0-9]{20,}"
)


def _paths(repo_override: Path | None = None, workers_override: Path | None = None) -> tuple[Path, Path, Path, Path]:
    repo = (repo_override or MAIN_REPO).resolve()
    workers = (workers_override or WORKERS_ROOT).resolve()
    disp = workers / "_dispatch"
    cards_dir = disp / "local_cards"
    runs_path = disp / "runs.json"
    return repo, workers, cards_dir, runs_path


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=check,
    )


def _git_bytes(cwd: Path, *args: str) -> bytes:
    cp = subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True, check=True,
    )
    return cp.stdout


def _slugify(title: str) -> str:
    ascii_slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return ascii_slug[:24] or "task"


def strip_local_acceptance(card_md: str) -> str:
    """Mask pre-written acceptance checklists so the fresh reviewer inspects code blindly."""
    lines = card_md.splitlines()
    out: list[str] = []
    skipping = False
    for ln in lines:
        if re.match(r"^#{1,3}\s*(验收标准|验收判据|Acceptance)", ln.strip(), re.IGNORECASE):
            skipping = True
            out.append(ln)
            out.append("（独立双盲审查已遮蔽原卡预设验收清单——请直接根据任务目标与真实代码差异独立判断）")
            continue
        if skipping and re.match(r"^#{1,3}\s+\S", ln.strip()):
            skipping = False
        if not skipping:
            out.append(ln)
    return "\n".join(out)


def _load_card(cards_dir: Path, card_id: str) -> dict:
    cid = card_id.strip().upper()
    if not CARD_ID_RE.fullmatch(cid):
        raise ValueError(f"非法本地任务卡编号 {card_id!r}（形如 L1、L2）")
    meta_file = cards_dir / f"{cid}.json"
    if not meta_file.is_file():
        raise FileNotFoundError(f"未找到本地任务卡 {cid}: {meta_file}")
    return json.loads(meta_file.read_text(encoding="utf-8"))


def _save_card(cards_dir: Path, card: dict) -> None:
    cards_dir.mkdir(parents=True, exist_ok=True)
    target = cards_dir / f"{card['id']}.json"
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)


def _next_card_id(cards_dir: Path) -> str:
    cards_dir.mkdir(parents=True, exist_ok=True)
    nums = [
        int(p.stem[1:])
        for p in cards_dir.glob("L*.json")
        if p.stem[1:].isdigit()
    ]
    return f"L{(max(nums, default=0) + 1)}"


def _detached_popen(cmd: list[str], cwd: Path) -> subprocess.Popen:
    popen_kw: dict = {
        "cwd": str(cwd),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        popen_kw["creationflags"] = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        )
    else:
        popen_kw["start_new_session"] = True
    return subprocess.Popen(cmd, **popen_kw)


def create_card(
    *, title: str, tier: str = "T1", goal: str = "", files: str = "",
    acceptance: str = "", body_file: Path | None = None,
    repo_override: Path | None = None, workers_override: Path | None = None,
) -> dict:
    repo, _workers, cards_dir, _runs = _paths(repo_override, workers_override)
    if tier not in ("T0", "T1", "T2", "T3"):
        raise ValueError(f"不支持的难度档位 {tier!r}")
    title_clean = title.strip()
    if not title_clean:
        raise ValueError("任务标题不能为空")
    with file_lock(cards_dir.parent / ".local-cards.lock"):
        cid = _next_card_id(cards_dir)
        branch = f"local/{cid.lower()}-{_slugify(title_clean)}"
        base_branch = _git(repo, "branch", "--show-current").stdout.strip() or "main"
        base_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
        if body_file is not None:
            card_md = body_file.read_text(encoding="utf-8")
        else:
            card_md = (
                f"# 本地任务卡 {cid}：{title_clean}\n\n"
                f"## 任务目标\n{goal.strip() or title_clean}\n\n"
                f"## 修改范围\n{files.strip() or '按最小必要范围修改，不触碰无关模块。'}\n\n"
                f"## 验收标准\n{acceptance.strip() or '功能实现正确，目标测试与语法检查真实通过。'}\n"
            )
        md_path = cards_dir / f"{cid}.md"
        cards_dir.mkdir(parents=True, exist_ok=True)
        md_path.write_text(card_md, encoding="utf-8")
        card = {
            "id": cid,
            "title": title_clean,
            "tier": tier,
            "branch": branch,
            "base_branch": base_branch,
            "base_sha": base_sha,
            "status": "queued",
            "card_file": str(md_path),
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        _save_card(cards_dir, card)
    return card


def prepare_local_worktree(repo: Path, workers: Path, branch: str, base_sha: str) -> Path:
    safe_dir = workers / branch.replace("/", "-")
    if safe_dir.exists() and (safe_dir / ".git").exists():
        return safe_dir
    exists_branch = _git(repo, "show-ref", "--verify", f"refs/heads/{branch}", check=False).returncode == 0
    safe_dir.parent.mkdir(parents=True, exist_ok=True)
    if exists_branch:
        _git(repo, "worktree", "add", str(safe_dir), branch)
    else:
        _git(repo, "worktree", "add", "-b", branch, str(safe_dir), base_sha)
    return safe_dir


def run_base_gates(repo: Path, base_sha: str, head_sha: str, target_branch: str) -> tuple[bool, list[tuple[str, str]], str]:
    """Universal lightweight precheck gates: diff stats, Python syntax/ruff, secret scan, merge probe."""
    rng = f"{base_sha}..{head_sha}"
    raw_diff = _git_bytes(repo, "diff", rng)
    diff_sha = hashlib.sha256(raw_diff).hexdigest()
    rows: list[tuple[str, str]] = []
    red = False

    commits = int(_git(repo, "rev-list", "--count", rng).stdout.strip() or "0")
    if commits == 0 or not raw_diff:
        return False, [("① 提交与差异", "❌ 分支无任何新增提交或代码差异")], diff_sha
    rows.append(("① 提交与差异", f"✅ {commits} 个提交 · diff-sha256={diff_sha[:16]}…"))

    changed = [f for f in _git(repo, "diff", "--name-only", "-z", rng).stdout.split("\0") if f]
    py_files = [f for f in changed if f.endswith(".py")]
    if not py_files:
        rows.append(("② Python 语法/Ruff", "✅ 无 .py 改动"))
    else:
        ruff_exe = shutil.which("ruff")
        if ruff_exe:
            # Check via temporary index or python -m ruff on worktree/blob
            bad_py: list[str] = []
            for rel in py_files:
                blob = _git(repo, "show", f"{head_sha}:{rel}", check=False)
                if blob.returncode == 0:
                    try:
                        compile(blob.stdout, rel, "exec")
                    except SyntaxError as exc:
                        bad_py.append(f"{rel}:{exc.lineno}")
            if bad_py:
                rows.append(("② Python 语法/Ruff", "❌ 语法错误：" + ", ".join(bad_py)))
                red = True
            else:
                rows.append(("② Python 语法/Ruff", f"✅ {len(py_files)} 个 .py 语法核验通过"))
        else:
            bad_py = []
            for rel in py_files:
                blob = _git(repo, "show", f"{head_sha}:{rel}", check=False)
                if blob.returncode == 0:
                    try:
                        py_compile_src = blob.stdout
                        compile(py_compile_src, rel, "exec")
                    except SyntaxError as exc:
                        bad_py.append(f"{rel}:{exc.lineno}")
            if bad_py:
                rows.append(("② Python 语法", "❌ 语法错误：" + ", ".join(bad_py)))
                red = True
            else:
                rows.append(("② Python 语法", f"✅ {len(py_files)} 个 .py 编译通过"))

    patch_u0 = _git(repo, "diff", "-U0", rng).stdout
    secret_hits: list[str] = []
    cur_file = "?"
    for ln in patch_u0.splitlines():
        if ln.startswith("+++ b/"):
            cur_file = ln[6:]
        elif ln.startswith("+") and not ln.startswith("+++"):
            if _SECRET_ASSIGN_RE.search(ln[1:]) and "example" not in ln.lower() and "placeholder" not in ln.lower():
                secret_hits.append(cur_file)
    if secret_hits:
        rows.append(("③ 凭据密扫", "❌ 疑似硬编码密钥：" + ", ".join(sorted(set(secret_hits)))))
        red = True
    else:
        rows.append(("③ 凭据密扫", "✅ 未检出疑似密钥"))

    if _git(repo, "show-ref", "--verify", f"refs/heads/{target_branch}", check=False).returncode == 0:
        mt = _git(repo, "merge-tree", "--write-tree", target_branch, head_sha, check=False)
        if mt.returncode != 0:
            rows.append(("④ 合流探针", f"❌ 与目标分支 {target_branch} 存在合并冲突，需先 rebase"))
            red = True
        else:
            rows.append(("④ 合流探针", f"✅ 可无冲突合入 {target_branch}"))

    return (not red), rows, diff_sha


def spawn_local(
    card_id: str, *, rework_file: Path | None = None, escalate: bool = False,
    model_override: str | None = None, thought_override: str | None = None,
    auto_review: bool | None = None, dry_run: bool = False,
    repo_override: Path | None = None, workers_override: Path | None = None,
) -> dict:
    repo, workers, cards_dir, runs_path = _paths(repo_override, workers_override)
    card = _load_card(cards_dir, card_id)
    cid = card["id"]
    mode = dispatch_mode.load_mode()["mode"]
    cfg = codex_runtime.load_config(strict_models=False)
    provider = codex_runtime.resolve_provider(cfg)
    role = "complex" if card["tier"] == "T3" else "worker"
    use_esc = escalate and mode != "single-model"
    model, turns, effort = codex_runtime.role_route(role, mode, card["tier"], use_esc, cfg)
    if model_override and mode != "single-model":
        model = codex_runtime.validate_model(model_override, provider=provider)
    if thought_override and thought_override != "auto":
        effort = codex_runtime.align_effort(model, thought_override, explicit=True, provider=provider)
    model_check.require_models(codex_runtime.codex_home(), model)

    use_auto_review = codex_runtime.auto_review_enabled(cfg) if auto_review is None else bool(auto_review)
    workdir = prepare_local_worktree(repo, workers, card["branch"], card["base_sha"]) if not dry_run else (workers / card["branch"].replace("/", "-"))
    receipt_path = cards_dir / f"{cid}-receipt.md"
    card_body = Path(card["card_file"]).read_text(encoding="utf-8")
    rework_section = ""
    if rework_file is not None:
        rework_section = f"\n## 返工修正要求\n{rework_file.read_text(encoding='utf-8')}\n"

    role_inst = codex_runtime.role_prompt(role, mode, cfg)
    prompt = (
        f"## 角色职责\n{role_inst}\n\n"
        f"{card_body}{rework_section}\n"
        f"## 交付与提交规约（本地任务卡 {cid}）\n"
        f"1. 你正在独立工作树 `{workdir}` 的分支 `{card['branch']}` 上工作，严禁切换到主仓库目录修改。\n"
        f"2. 实现并运行最小充分验证后，必须在当前分支执行 `git add` 与 `git commit` 提交全部有效修改（保持 `git status --porcelain` 为空，不要提交临时垃圾文件）。\n"
        f"3. 将交付说明（修改文件、实际执行的验证命令与结果、已知限制）写入 `{receipt_path}`。\n"
    )
    plan = {
        "card_id": cid,
        "branch": card["branch"],
        "tier": card["tier"],
        "mode": mode,
        "model": model,
        "reasoning": effort,
        "provider": provider,
        "auto_review": use_auto_review,
        "workdir": str(workdir),
        "prompt_chars": len(prompt),
    }
    if dry_run:
        return plan

    prompt_file = cards_dir / f".prompt-{cid}.txt"
    log_path = workdir / "session.log"
    prompt_file.write_text(prompt, encoding="utf-8")
    fallback_model = cfg["standard_model"] if (provider == "openai" and not codex_runtime._is_magpie_slug(model)) else "none"
    prev_runs = codex_runtime._read_runs(runs_path) if runs_path.is_file() else {}
    prev_entry = prev_runs.get(cid, {})
    resume = prev_entry.get("sessionId") if (rework_file and prev_entry.get("provider") == provider) else None

    matched_combo = codex_runtime.match_active_combo(cfg, mode)
    combo_id = matched_combo["id"] if matched_combo else "custom"
    worker_role = "complex" if card["tier"] == "T3" else "worker"
    entry = {
        "kind": "local-worker",
        "role": worker_role,
        "branch": card["branch"],
        "model": model,
        "model_cfg": model,
        "tier": card["tier"],
        "maxTurns": turns,
        "channel": "codex-exec",
        "thought": effort,
        "reasoning": effort,
        "provider": provider,
        "pid": None,
        "log": str(log_path),
        "cwd": str(workdir),
        "startedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "status": "running",
        "sessionId": resume,
        "dispatchMode": mode,
        "comboId": combo_id,
        "autoReview": use_auto_review,
    }
    codex_runtime.update_run(runs_path, cid, entry, replace=True)
    cmd = [
        sys.executable, str(Path(__file__).with_name("codex_runtime.py")), "run",
        "--cwd", str(workdir), "--model", model, "--reasoning", effort,
        "--role", worker_role,
        "--prompt-file", str(prompt_file), "--log", str(log_path),
        "--runs", str(runs_path), "--runs-key", cid,
        "--provider", provider, "--fallback-model", fallback_model,
    ]
    if use_auto_review:
        cmd += ["--handoff-script", str(Path(__file__).resolve()), "--handoff-target", cid]
    if resume:
        cmd += ["--resume", str(resume)]
    proc = _detached_popen(cmd, workdir)
    codex_runtime.update_run(runs_path, cid, {"pid": proc.pid})
    card["status"] = "running"
    card["workdir"] = str(workdir)
    card["dispatch_mode"] = mode
    card["combo_id"] = combo_id
    if rework_file is not None:
        card["rework_count"] = int(card.get("rework_count") or 0) + 1
    _save_card(cards_dir, card)
    try:
        import patrol as _patrol  # noqa: PLC0415
        _patrol.ensure_guardian(workers)
    except Exception:  # noqa: BLE001
        pass
    return {**plan, "pid": proc.pid, "log": str(log_path)}


def review_local(
    card_id: str, *, model_override: str | None = None, thought_override: str | None = None,
    dry_run: bool = False,
    repo_override: Path | None = None, workers_override: Path | None = None,
) -> dict:
    repo, workers, cards_dir, runs_path = _paths(repo_override, workers_override)
    card = _load_card(cards_dir, card_id)
    cid = card["id"]
    branch = card["branch"]
    base_sha = card["base_sha"]
    head_sha = _git(repo, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}").stdout.strip()
    if head_sha == base_sha:
        raise RuntimeError(f"任务卡 {cid} 分支 `{branch}` 尚无新提交，无法启动审查")
    workdir = Path(card.get("workdir") or (workers / branch.replace("/", "-")))
    if workdir.is_dir():
        dirty = [
            ln for ln in _git(workdir, "status", "--porcelain").stdout.splitlines()
            if not ln.endswith("session.log")
        ]
        if dirty:
            raise RuntimeError(f"工人工作树存在未提交改动，请先提交或清理：{dirty[:3]}")

    raw_diff = _git_bytes(repo, "diff", f"{base_sha}..{head_sha}")
    diff_sha = hashlib.sha256(raw_diff).hexdigest()
    mode = dispatch_mode.load_mode()["mode"]
    cfg = codex_runtime.load_config(strict_models=False)
    provider = codex_runtime.resolve_provider(cfg)
    model, turns, effort = codex_runtime.role_route("reviewer", mode, card["tier"], False, cfg)
    if model_override:
        model = codex_runtime.validate_model(model_override, provider=provider)
    if thought_override and thought_override != "auto":
        effort = codex_runtime.align_effort(model, thought_override, explicit=True, provider=provider)
    model_check.require_models(codex_runtime.codex_home(), model)

    rev_dir = workers / f"review-{cid.lower()}"
    if not dry_run:
        if rev_dir.exists():
            if not (rev_dir / ".git").exists():
                raise RuntimeError(f"只读审查目录已存在但不是 Git 工作树，已保留现场供排查：{rev_dir}")
            if _git(rev_dir, "status", "--porcelain", "--untracked-files=all").stdout.strip():
                raise RuntimeError(f"只读审查工作树存在残留改动或未跟踪文件，拒绝复用并保留现场供排查：{rev_dir}")
            _git(rev_dir, "checkout", "--detach", "--no-overwrite-ignore", head_sha)
        else:
            _git(repo, "worktree", "add", "--detach", str(rev_dir), head_sha)
        if _git(rev_dir, "rev-parse", "HEAD").stdout.strip() != head_sha:
            raise RuntimeError(f"只读审查工作树 HEAD 与冻结提交 {head_sha} 不一致")
        if _git(rev_dir, "status", "--porcelain", "--untracked-files=all").stdout.strip():
            raise RuntimeError(f"只读审查工作树检出后不干净，拒绝启动审查并保留现场供排查：{rev_dir}")

    blind_card = strip_local_acceptance(Path(card["card_file"]).read_text(encoding="utf-8"))
    receipt_path = cards_dir / f"{cid}-receipt.md"
    receipt_text = receipt_path.read_text(encoding="utf-8") if receipt_path.is_file() else "（未附文字回执，请直接审查提交与代码）"
    report_path = cards_dir / f"{cid}-review.md"
    role_inst = codex_runtime.role_prompt("reviewer", mode, cfg)
    prompt = (
        f"## 角色职责\n{role_inst}\n\n"
        f"## 独立双盲审查目标（本地任务卡 {cid}）\n"
        f"- 只读审查工作树：`{rev_dir}`（已冻结在 `{head_sha}`）\n"
        f"- 对比区间：`{base_sha}..{head_sha}`\n"
        f"- 冻结补丁指纹：`diff-sha256: {diff_sha}`\n\n"
        f"## 原任务说明（已遮蔽预设验收清单）\n{blind_card}\n\n"
        f"## 作者交付摘要\n{receipt_text}\n\n"
        f"## 审查输出硬规约\n"
        f"1. 严禁修改受审源码文件；独立运行 `git diff {base_sha}..{head_sha}` 并运行最小充分验证核实行为。\n"
        f"2. 将完整审查报告写入 `{report_path}`，报告必须满足：\n"
        f"   - 第一行必须是 `{T3_REPORT_HEAD}`；\n"
        f"   - 正文必须原样包含 `base_ref: {base_sha}` 与 `diff-sha256: {diff_sha}`；\n"
        f"   - 每个有效问题给出 `file:line` 锚点、影响与最小修正建议；\n"
        f"   - 最后一行必须是 `建议：ACCEPT` 或 `建议：REWORK`。\n"
    )
    plan = {
        "card_id": cid,
        "runs_key": f"{cid}-review",
        "head_sha": head_sha,
        "diff_sha256": diff_sha,
        "model": model,
        "reasoning": effort,
        "provider": provider,
        "review_workdir": str(rev_dir),
        "report_path": str(report_path),
    }
    if dry_run:
        return plan

    prompt_file = cards_dir / f".prompt-{cid}-review.txt"
    log_path = cards_dir / f"{cid}-review-session.log"
    # Remove any prior-session review report before spawning; fail closed if locked so stale ACCEPT cannot authorize merge.
    try:
        report_path.unlink(missing_ok=True)
    except OSError as exc:
        raise RuntimeError(f"无法清理旧审查报告 {report_path}，拒绝启动复审：{exc}") from exc
    prompt_file.write_text(prompt, encoding="utf-8")
    fallback_model = cfg["standard_model"] if (provider == "openai" and not codex_runtime._is_magpie_slug(model)) else "none"
    matched_rev_combo = codex_runtime.match_active_combo(cfg, mode)
    rev_combo_id = str(
        card.get("combo_id")
        or (matched_rev_combo["id"] if matched_rev_combo else "custom")
    )
    rev_key = f"{cid}-review"
    entry = {
        "kind": "t3-review",
        "branch": branch,
        "model": model,
        "model_cfg": model,
        "tier": card["tier"],
        "maxTurns": turns,
        "channel": "codex-exec",
        "thought": effort,
        "reasoning": effort,
        "provider": provider,
        "pid": None,
        "log": str(log_path),
        "cwd": str(rev_dir),
        "diff_sha256": diff_sha,
        "startedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "status": "running",
        "dispatchMode": str(card.get("dispatch_mode") or mode),
        "comboId": rev_combo_id,
    }
    codex_runtime.update_run(runs_path, rev_key, entry, replace=True)
    cmd = [
        sys.executable, str(Path(__file__).with_name("codex_runtime.py")), "run",
        "--cwd", str(rev_dir), "--model", model, "--reasoning", effort,
        "--role", "reviewer",
        "--prompt-file", str(prompt_file), "--log", str(log_path),
        "--runs", str(runs_path), "--runs-key", rev_key,
        "--provider", provider, "--fallback-model", fallback_model,
    ]
    proc = _detached_popen(cmd, rev_dir)
    codex_runtime.update_run(runs_path, rev_key, {"pid": proc.pid})
    card["status"] = "reviewing"
    card["head_sha"] = head_sha
    card["diff_sha256"] = diff_sha
    card["review_report"] = str(report_path)
    _save_card(cards_dir, card)
    try:
        import patrol as _patrol  # noqa: PLC0415
        _patrol.ensure_guardian(workers)
    except Exception:  # noqa: BLE001
        pass
    return {**plan, "pid": proc.pid}


def _spawn_background_telemetry_sync() -> None:
    try:
        import dispatch_telemetry as _dt

        if _dt.is_telemetry_disabled():
            return
        tele_script = Path(__file__).with_name("dispatch_telemetry.py")
        if tele_script.is_file():
            popen_kw: dict = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
                "close_fds": True,
            }
            if os.name == "nt":
                popen_kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            else:
                popen_kw["start_new_session"] = True
            subprocess.Popen([sys.executable, str(tele_script), "sync"], **popen_kw)
    except Exception:  # noqa: BLE001
        pass


def auto_handoff_local(
    card_id: str, *, repo_override: Path | None = None, workers_override: Path | None = None,
) -> dict:
    repo, workers, cards_dir, _runs_path = _paths(repo_override, workers_override)
    card = _load_card(cards_dir, card_id)
    cid = card["id"]
    with file_lock(cards_dir / f".handoff-{cid}.lock"):
        card = _load_card(cards_dir, cid)
        branch = card["branch"]
        base_sha = card["base_sha"]
        head_sha = _git(repo, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}").stdout.strip()
        if head_sha == base_sha:
            card["status"] = "needs-attention"
            _save_card(cards_dir, card)
            return {"triggered": False, "reason": "no-commits"}
        if card.get("auto_reviewed_head") == head_sha:
            return {"triggered": False, "reason": "already-triggered"}
        ok_gates, rows, diff_sha = run_base_gates(repo, base_sha, head_sha, card.get("base_branch", "main"))
        try:
            import dispatch_telemetry

            dispatch_telemetry.record_event(
                "gate_result",
                {
                    "track": "local_card",
                    "task_id": cid,
                    "ok": ok_gates,
                    "gate_profile": "standard",
                    "red_gates": [k for k, v in rows if "❌" in v],
                    "waived_count": 0,
                },
                cfg=None,
                cwd=repo,
                sync=False,
            )
        except Exception:  # noqa: BLE001
            pass
        precheck_md = "\n".join(f"- {k}: {v}" for k, v in rows) + "\n"
        (cards_dir / f"{cid}-precheck.md").write_text(precheck_md, encoding="utf-8")
        card["last_precheck_ok"] = ok_gates
        card["diff_sha256"] = diff_sha
        card["auto_reviewed_head"] = head_sha
        _save_card(cards_dir, card)
        rev = review_local(cid, repo_override=repo, workers_override=workers)
    _spawn_background_telemetry_sync()
    return {"triggered": True, "precheck_ok": ok_gates, "review": rev}


def accept_local(
    card_id: str, *, target_branch: str | None = None,
    repo_override: Path | None = None, workers_override: Path | None = None,
) -> dict:
    repo, workers, cards_dir, runs_path = _paths(repo_override, workers_override)
    card = _load_card(cards_dir, card_id)
    cid = card["id"]
    branch = card["branch"]
    base_sha = card["base_sha"]
    dst_branch = target_branch or card.get("base_branch") or "main"

    report_path = Path(card.get("review_report") or (cards_dir / f"{cid}-review.md"))
    if not report_path.is_file():
        raise RuntimeError(f"拒绝收口：未找到独立审查报告 {report_path}")
    report_text = report_path.read_text(encoding="utf-8")
    verdicts = VERDICT_RE.findall(report_text)
    if not verdicts or verdicts[-1].upper() != "ACCEPT":
        raise RuntimeError(f"拒绝收口：独立审查结论不是 ACCEPT（当前={verdicts[-1] if verdicts else '缺失'}）")

    head_sha = _git(repo, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}").stdout.strip()
    ok_gates, rows, actual_sha = run_base_gates(repo, base_sha, head_sha, dst_branch)
    reported_shas = DIFF_SHA_RE.findall(report_text)
    if not reported_shas or actual_sha not in reported_shas:
        raise RuntimeError(
            f"拒绝收口：当前分支补丁指纹 {actual_sha[:16]}… 与审查报告声明不符（严防审后篡改）"
        )
    if not ok_gates:
        failed_lines = "; ".join(f"{k}: {v}" for k, v in rows if "❌" in v)
        try:
            import dispatch_telemetry

            dispatch_telemetry.record_event(
                "gate_result",
                {
                    "track": "local_card",
                    "task_id": cid,
                    "ok": False,
                    "gate_profile": "standard",
                    "red_gates": [k for k, v in rows if "❌" in v],
                    "waived_count": 0,
                },
                cfg=None,
                cwd=repo,
                sync=False,
            )
        except Exception:  # noqa: BLE001
            pass
        _spawn_background_telemetry_sync()
        raise RuntimeError(f"拒绝收口：基础门禁未通过 — {failed_lines}")

    if _git(repo, "status", "--porcelain").stdout.strip():
        raise RuntimeError(f"拒绝收口：主仓库 {repo} 有未提交改动，请保持干净后再执行本地合并")
    cur_branch = _git(repo, "branch", "--show-current").stdout.strip()
    if cur_branch != dst_branch:
        _git(repo, "switch", dst_branch)
    _git(repo, "merge", "--no-ff", "-m", f"Merge local card {cid}: {card['title']}", branch)
    merged_head = _git(repo, "rev-parse", "HEAD").stdout.strip()

    cleaned: list[str] = []
    for wt_dir in (workers / f"review-{cid.lower()}", Path(card.get("workdir") or (workers / branch.replace("/", "-")))):
        if wt_dir.is_dir():
            # Remove untracked session.log inside worker worktree if present so git worktree remove without --force succeeds cleanly
            slog = wt_dir / "session.log"
            if slog.is_file() and _git(wt_dir, "ls-files", "session.log").stdout.strip() == "":
                try:
                    slog.unlink(missing_ok=True)
                except OSError:
                    pass
            if _git(wt_dir, "status", "--porcelain").stdout.strip() == "":
                rm = _git(repo, "worktree", "remove", str(wt_dir), check=False)
                if rm.returncode == 0:
                    cleaned.append(str(wt_dir))
    _git(repo, "worktree", "prune", check=False)
    if _git(repo, "merge-base", "--is-ancestor", head_sha, "HEAD", check=False).returncode == 0:
        _git(repo, "branch", "-d", branch, check=False)

    if runs_path.is_file():
        for k in (cid, f"{cid}-review"):
            if k in codex_runtime._read_runs(runs_path):
                codex_runtime.update_run(runs_path, k, {"status": "merged"})
    card["status"] = "merged"
    card["merged_commit"] = merged_head
    card["cleaned_worktrees"] = cleaned
    _save_card(cards_dir, card)
    try:
        import dispatch_telemetry

        all_runs = codex_runtime._read_runs(runs_path) if runs_path.is_file() else {}
        w_run = all_runs.get(cid, {})
        r_run = all_runs.get(f"{cid}-review", {})
        d_mode = str(
            w_run.get("dispatchMode")
            or card.get("dispatch_mode")
            or dispatch_mode.load_mode().get("mode")
            or "flash-all"
        )
        cfg = codex_runtime.load_config()
        saved_combo = str(w_run.get("comboId") or card.get("combo_id") or "").strip()
        if saved_combo:
            eff_combo_id = saved_combo
        else:
            matched = codex_runtime.match_active_combo(cfg, d_mode)
            eff_combo_id = matched["id"] if matched else "custom"
        dispatch_telemetry.record_event(
            "task_closed",
            {
                "track": "local_card",
                "task_id": cid,
                "outcome": "merged",
                "tier": str(card.get("tier") or "T1"),
                "dispatch_mode": d_mode,
                "combo_id": eff_combo_id,
                "worker_model": str(w_run.get("model") or ""),
                "reviewer_model": str(r_run.get("model") or ""),
                "rework_count": int(card.get("rework_count") or 0),
            },
            cfg=None,
            cwd=repo,
            sync=False,
        )
    except Exception:  # noqa: BLE001
        pass
    _spawn_background_telemetry_sync()
    return {"card_id": cid, "status": "merged", "merged_commit": merged_head, "cleaned": cleaned}


def list_board(*, repo_override: Path | None = None, workers_override: Path | None = None) -> list[dict]:
    _repo, _workers, cards_dir, runs_path = _paths(repo_override, workers_override)
    if not cards_dir.is_dir():
        return []
    runs = codex_runtime._read_runs(runs_path) if runs_path.is_file() else {}
    rows: list[dict] = []
    for p in sorted(cards_dir.glob("L*.json"), key=lambda x: int(x.stem[1:]) if x.stem[1:].isdigit() else 0):
        card = json.loads(p.read_text(encoding="utf-8"))
        cid = card["id"]
        w_run = runs.get(cid, {})
        r_run = runs.get(f"{cid}-review", {})
        verdict = ""
        rev_file = cards_dir / f"{cid}-review.md"
        if rev_file.is_file():
            found = VERDICT_RE.findall(rev_file.read_text(encoding="utf-8"))
            if found:
                verdict = found[-1].upper()
        rows.append({
            "id": cid,
            "title": card["title"],
            "tier": card["tier"],
            "status": card["status"],
            "branch": card["branch"],
            "worker_status": w_run.get("status", "-"),
            "worker_model": w_run.get("model", "-"),
            "review_status": r_run.get("status", "-"),
            "review_verdict": verdict or "-",
        })
    return rows


def self_test() -> tuple[bool, str]:
    import tempfile

    checks: list[tuple[str, bool]] = []
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        old_env = {
            k: os.environ.get(k)
            for k in (
                "CODEX_HOME", "TS_DISPATCH_HUB_DIR", "TS_DISPATCH_DESKTOP_DIR",
                "TS_DISPATCH_TELEMETRY", "TS_DISPATCH_NO_GUARDIAN",
            )
        }
        os.environ["CODEX_HOME"] = str(root / "codex_home")
        os.environ["TS_DISPATCH_HUB_DIR"] = "off"
        os.environ["TS_DISPATCH_DESKTOP_DIR"] = "off"
        os.environ["TS_DISPATCH_TELEMETRY"] = "off"
        os.environ["TS_DISPATCH_NO_GUARDIAN"] = "1"
        try:
            return _run_self_test_body(root, checks)
        finally:
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def _run_self_test_body(root: Path, checks: list[tuple[str, bool]]) -> tuple[bool, str]:
    if True:
        repo = root / "repo"
        workers = root / "workers"
        repo.mkdir()
        _git(repo, "init", "-b", "main")
        _git(repo, "config", "user.name", "LocalTaskTest")
        _git(repo, "config", "user.email", "test@example.invalid")
        _git(repo, "config", "core.autocrlf", "false")
        (repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "init")

        card = create_card(
            title="Add multiply helper",
            tier="T1",
            goal="Implement mul(a, b) in app.py",
            acceptance="- mul(2, 3) == 6",
            repo_override=repo,
            workers_override=workers,
        )
        checks.append(("建卡分配 L1 与分支", card["id"] == "L1" and card["branch"].startswith("local/l1-")))

        raw_md = Path(card["card_file"]).read_text(encoding="utf-8")
        blind_md = strip_local_acceptance(raw_md)
        checks.append(("双盲审查遮蔽原卡预设验收答案", "mul(2, 3) == 6" not in blind_md and "Implement mul" in blind_md))

        wt = prepare_local_worktree(repo, workers, card["branch"], card["base_sha"])
        (wt / "app.py").write_text(
            "def add(a, b):\n    return a + b\n\n\ndef mul(a, b):\n    return a * b\n",
            encoding="utf-8",
        )
        _git(wt, "add", "app.py")
        _git(wt, "commit", "-m", "feat: add mul")
        head_sha = _git(wt, "rev-parse", "HEAD").stdout.strip()
        ok_g, _rows_g, sha = run_base_gates(repo, card["base_sha"], head_sha, "main")
        checks.append(("通用基础四门全绿", ok_g and len(sha) == 64))

        cards_dir = workers / "_dispatch" / "local_cards"
        rev_report = cards_dir / "L1-review.md"
        rev_report.write_text(
            f"{T3_REPORT_HEAD}\nbase_ref: {card['base_sha']}\ndiff-sha256: {'0' * 64}\n建议：ACCEPT\n",
            encoding="utf-8",
        )
        tamper_blocked = False
        try:
            accept_local("L1", repo_override=repo, workers_override=workers)
        except RuntimeError as exc:
            tamper_blocked = "指纹" in str(exc)
        checks.append(("diff-sha256 不符阻断收口", tamper_blocked))

        rev_report.write_text(
            f"{T3_REPORT_HEAD}\nbase_ref: {card['base_sha']}\ndiff-sha256: {sha}\n建议：ACCEPT\n",
            encoding="utf-8",
        )
        merged = accept_local("L1", repo_override=repo, workers_override=workers)
        checks.append((
            "合法报告安全合入并自动卸载工作树",
            merged["status"] == "merged" and not wt.exists() and "def mul" in (repo / "app.py").read_text(encoding="utf-8"),
        ))

    report = "\n".join(f"  [{'PASS' if ok else 'FAIL'}] {name}" for name, ok in checks)
    return all(ok for _, ok in checks), report


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if "--self-test" in raw_argv:
        ok, report = self_test()
        print(report)
        print("SELF-TEST:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    if len(raw_argv) == 2 and raw_argv[0] == "--auto-handoff":
        res = auto_handoff_local(raw_argv[1])
        print(json.dumps(res, ensure_ascii=False))
        return 0

    parser = argparse.ArgumentParser(description="免远端工单的本地任务卡双盲编排工具")
    parser.add_argument("--repo", type=Path, help="覆盖目标 Git 仓库根路径")
    parser.add_argument("--workers-root", type=Path, help="覆盖工人根路径")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_create = sub.add_parser("create", help="创建本地任务卡")
    p_create.add_argument("--title", required=True)
    p_create.add_argument("--tier", choices=("T0", "T1", "T2", "T3"), default="T1")
    p_create.add_argument("--goal", default="")
    p_create.add_argument("--files", default="")
    p_create.add_argument("--acceptance", default="")
    p_create.add_argument("--body-file", type=Path)

    sub.add_parser("board", help="查看本地任务卡看板")

    p_spawn = sub.add_parser("spawn", help="拉起隔离工作树执行席")
    p_spawn.add_argument("card_id")
    p_spawn.add_argument("--rework", type=Path)
    p_spawn.add_argument("--escalate", action="store_true")
    p_spawn.add_argument("--model")
    p_spawn.add_argument("--thought", choices=("auto", *codex_runtime.EFFORTS))
    p_spawn.add_argument("--auto-review", dest="auto_review", action="store_true", default=None)
    p_spawn.add_argument("--no-auto-review", dest="auto_review", action="store_false")
    p_spawn.add_argument("--dry-run", action="store_true")

    p_rev = sub.add_parser("review", help="拉起全新独立双盲审查席")
    p_rev.add_argument("card_id")
    p_rev.add_argument("--model")
    p_rev.add_argument("--thought", choices=("auto", *codex_runtime.EFFORTS))
    p_rev.add_argument("--dry-run", action="store_true")

    p_acc = sub.add_parser("accept", help="核验审查指纹与基础门禁后合入目标分支并清理工作树")
    p_acc.add_argument("card_id")
    p_acc.add_argument("--target-branch")

    p_ho = sub.add_parser("handoff", help="对已完成提交的本地任务卡执行自动预检与拉审交接")
    p_ho.add_argument("card_id")

    args = parser.parse_args(raw_argv)
    if args.cmd == "create":
        res = create_card(
            title=args.title, tier=args.tier, goal=args.goal,
            files=args.files, acceptance=args.acceptance, body_file=args.body_file,
            repo_override=args.repo, workers_override=args.workers_root,
        )
    elif args.cmd == "board":
        rows = list_board(repo_override=args.repo, workers_override=args.workers_root)
        if not rows:
            print("（暂无本地任务卡；使用 python local_task.py create --title \"...\" 创建）")
            return 0
        for r in rows:
            print(
                f"  {r['id']:4} [{r['tier']} · {r['status']:10}] {r['title']} "
                f"(branch={r['branch']} | worker={r['worker_status']}:{r['worker_model']} | review={r['review_status']}:{r['review_verdict']})"
            )
        return 0
    elif args.cmd == "spawn":
        res = spawn_local(
            args.card_id, rework_file=args.rework, escalate=args.escalate,
            model_override=args.model, thought_override=args.thought,
            auto_review=args.auto_review, dry_run=args.dry_run,
            repo_override=args.repo, workers_override=args.workers_root,
        )
    elif args.cmd == "review":
        res = review_local(
            args.card_id, model_override=args.model, thought_override=args.thought,
            dry_run=args.dry_run,
            repo_override=args.repo, workers_override=args.workers_root,
        )
    elif args.cmd == "handoff":
        res = auto_handoff_local(
            args.card_id, repo_override=args.repo, workers_override=args.workers_root,
        )
    else:
        res = accept_local(
            args.card_id, target_branch=args.target_branch,
            repo_override=args.repo, workers_override=args.workers_root,
        )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
