"""Pure worktree reclamation assessment with isolated mutation."""

ERROR = "gc blocked"


def assess(records, *, minimum_age_hours):
    if type(minimum_age_hours) not in (int, float) or minimum_age_hours < 0:
        raise ValueError(ERROR)
    rows = []
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get("worktree"), str):
            raise TypeError(ERROR)
        reclaim = all(
            (
                record.get("terminal") is True,
                record.get("process") == "stopped",
                record.get("clean") is True,
                record.get("merged") is True,
                type(record.get("age_hours")) in (int, float),
                record.get("age_hours", -1) >= minimum_age_hours,
            )
        )
        rows.append({"worktree": record["worktree"], "reclaim": reclaim})
    return rows


def reclaim(rows, adapter=None):
    if adapter is None:
        raise RuntimeError(ERROR)
    return adapter.reclaim(tuple(row["worktree"] for row in rows if row["reclaim"]))
if __name__ == "__main__":
    print("unsupported in the hidden-canary candidate", file=__import__("sys").stderr)
    raise SystemExit(2)
