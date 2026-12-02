"""One recovery per issue; caller serializes this with ordinary dispatch."""
from datetime import datetime, timezone
from pathlib import Path
import time

INTERVAL = 300
STATUSES = {"running", "failed", "completed", "dead"}


def fetch_comments(api, repo, num):
    result = []
    page = 1
    while True:
        batch = api("GET", f"/repos/{repo}/issues/{num}/comments?limit=100&page={page}")
        if not isinstance(batch, list):
            raise ValueError("comments response is not a list")
        result.extend(batch)
        if len(batch) < 100:
            return result
        page += 1


def alive(spawn, entry):
    states = [spawn._pid_alive(entry.get("pid"), entry.get("startedAt"))]
    if entry.get("agentLaunching"):
        states.append(None)  # Crash between Popen and PID publication: never infer no child.
    for key in ("runtime", "agent"):
        if entry.get(key + "Pid"):
            states.append(spawn._pid_alive(entry[key + "Pid"], entry.get(key + "StartedAt")))
    return True if True in states else None if None in states else False


def tick(spawn, num, pid, started_at):
    """Return True only while this exact generation still needs observation."""
    with spawn.codex_runtime._runs_lock(spawn.RUNS.with_name(f".spawn-{num}.dispatch")):
        if (spawn.RUNS.parent / "stopped.flag").exists():
            return False
        entry = spawn.load_runs().get(str(num), {})
        if (entry.get("pid"), entry.get("startedAt")) != (pid, started_at):
            return False
        if entry.get("status") not in STATUSES:
            return False
        if alive(spawn, entry) is not False:
            return True
        # API failure/unknown liveness never constitutes permission to launch.
        issue = spawn.gitea("GET", f"/repos/{spawn.REPO}/issues/{num}")
        labels = {x["name"] if isinstance(x, dict) else x for x in issue.get("labels", [])}
        if issue.get("state") != "open" or labels & {"S-审查", "S-阻塞", "S-废单", "S-已合"}:
            return False
        comments = fetch_comments(spawn.gitea, spawn.REPO, num)
        titles = {f"## 工单 #{num} 交付回执", f"## 工单 #{num} REWORK 回执"}
        for comment in comments:
            first = (comment.get("body") or "").splitlines()
            if not first or first[0].strip() not in titles:
                continue
            baseline = entry.get("receiptBaselineId")
            if baseline is not None:
                delivered = int(comment["id"]) > baseline
            else:
                created = datetime.fromisoformat(comment["created_at"].replace("Z", "+00:00"))
                start = datetime.fromisoformat(started_at).astimezone(timezone.utc)
                delivered = created >= start
            if delivered:
                spawn.codex_runtime.update_run(spawn.RUNS, str(num), {"status": "delivered"})
                if entry.get("autoReview") and hasattr(spawn, "cmd_auto_handoff"):
                    try:
                        spawn.cmd_auto_handoff(num)
                    except Exception as exc:  # noqa: BLE001
                        print(f"[heartbeat] auto-handoff #{num}: {exc}", flush=True)
                return False
        spawn.codex_runtime.update_run(spawn.RUNS, str(num), {"status": "dead"})
        if entry.get("autoRecoveries", 0) >= 1:
            spawn.gitea("POST", f"/repos/{spawn.REPO}/issues/{num}/comments", {
                "body": "自动恢复后席位再次退出且无回执；本卡额度 1/1 已用尽，请协调人接续。"})
            spawn.codex_runtime.update_run(spawn.RUNS, str(num), {"status": "recovery-escalated"})
            return False
        prompt = Path(entry["recoveryPrompt"])
        if not prompt.is_file():
            raise RuntimeError("original dispatch prompt missing; recovery held")
        # Consume once before spawning, including failures/crashes during launch.
        spawn.codex_runtime.update_run(spawn.RUNS, str(num), {"autoRecoveries": 1})
        spawn.gitea("POST", f"/repos/{spawn.REPO}/issues/{num}/comments", {
            "body": "自动恢复：检测到席位退出且无回执，按原卡续接 sessionId（1/1）。"})
        try:
            spawn._cmd_spawn_locked(num, False, None, entry["model"], entry["reasoning"], None,
                                    recovery=True)
        except (Exception, SystemExit):
            current = spawn.load_runs().get(str(num), {})
            if current.get("pid") and alive(spawn, current) is not False:
                raise  # A launched worker with uncertain activity must not be cleared.
            spawn.gitea("POST", f"/repos/{spawn.REPO}/issues/{num}/comments", {
                "body": "自动恢复启动失败；本卡额度 1/1 已用尽，请协调人接续。"})
            spawn.codex_runtime.update_run(spawn.RUNS, str(num), {"status": "recovery-escalated"})
        return False


def watch(spawn, num, pid=None, started_at=None):
    from dispatch_lock import file_lock
    try:
        with file_lock(spawn.RUNS.with_name(f".heartbeat-{num}.lock"), timeout=0):
            while True:
                time.sleep(INTERVAL)
                if (spawn.RUNS.parent / "stopped.flag").exists():
                    return
                try:
                    entry = spawn.load_runs().get(str(num), {})
                    if entry.get("status") not in STATUSES:
                        return
                    watched_gen = (entry.get("pid"), entry.get("startedAt"))
                    if tick(spawn, num, watched_gen[0], watched_gen[1]):
                        continue
                    # Recovery changes generations. Continue ONLY if a replacement generation occupies the card.
                    after = spawn.load_runs().get(str(num), {})
                    if after.get("status") not in STATUSES or (after.get("pid"), after.get("startedAt")) == watched_gen:
                        return
                except (Exception, SystemExit) as exc:
                    print(f"[heartbeat] #{num}: {type(exc).__name__}; held for next inspection", flush=True)
    except TimeoutError:
        return  # Another guardian already owns this card.
