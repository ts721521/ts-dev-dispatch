"""Pure run-ledger reconstruction with isolated persistence."""

ERROR = "run rebuild blocked"


def collect(open_issues, remote_heads, worker_dirs, *, now):
    if not isinstance(now, str) or not now:
        raise ValueError(ERROR)
    heads = {}
    for branch in (*remote_heads, *worker_dirs):
        if isinstance(branch, str) and branch.startswith("t") and "-" in branch:
            number = branch[1:].split("-", 1)[0]
            if number.isdecimal():
                heads.setdefault(number, branch)
    open_rows = {}
    for issue in open_issues:
        number = str(issue.get("number", ""))
        labels = {
            item.get("name") if isinstance(item, dict) else item
            for item in issue.get("labels", ())
        }
        if number.isdecimal() and not labels.intersection({"S-已合", "S-废单"}):
            open_rows[number] = next(
                (tier for tier in ("T0", "T1", "T2", "T3") if tier in labels), ""
            )
    result = {}
    for number in sorted(set(open_rows) | set(heads), key=int):
        branch = heads.get(number, f"t{number}-work")
        row = {
            "branch": branch,
            "tier": open_rows.get(number, ""),
            "status": "rebuilt",
            "rebuiltAt": now,
        }
        if branch in worker_dirs:
            row["worktree"] = branch
        result[number] = row
    return result


def merge_existing(existing, rebuilt):
    if not isinstance(existing, dict) or not isinstance(rebuilt, dict):
        raise TypeError(ERROR)
    result = {run_id: dict(value) for run_id, value in rebuilt.items()}
    for run_id, current in existing.items():
        if not isinstance(current, dict):
            raise TypeError(ERROR)
        result[run_id] = {**result.get(run_id, {}), **current}
    return result


def persist(ledger, *, store, prefix="generic/rebuilt"):
    if not isinstance(ledger, dict) or not isinstance(prefix, str) or not prefix:
        raise RuntimeError(ERROR)
    try:
        with store.transaction() as transaction:
            for run_id, value in sorted(ledger.items()):
                transaction.put("runs", f"{prefix}/{run_id}", value)
    except Exception as exc:
        raise RuntimeError(ERROR) from exc
