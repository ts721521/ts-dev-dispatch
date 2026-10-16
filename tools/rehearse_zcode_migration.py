#!/usr/bin/env python3
"""Deterministic, isolated Issue 009 migration model and replay validator."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).parent))
import validate_zcode_migration_proposal as proposal  # noqa: E402  # Import after local source-tree path bootstrap.

REPO_ROOT = Path(__file__).resolve().parents[1]
STATE_DB_FIXTURE = REPO_ROOT / "tests/fixtures/rehearsal-non-secret-state.sqlite"
STATE_DB_INCOMPATIBLE_FIXTURE = (
    REPO_ROOT / "tests/fixtures/rehearsal-non-secret-state-incompatible.sqlite"
)

SCENARIOS = (
    "success",
    "lease_conflict",
    "lease_loss",
    "drain_timeout",
    "writer_reappears",
    "direct_resume_active",
    "snapshot_partial",
    "incompatible_snapshot",
    "snapshot_credentials",
    "cas_conflict",
    "pointer_third_value",
    "task_identity_mismatch",
    "crash_after_switch",
    "canary_failure",
    "canary_timeout",
    "business_open_rejected",
    "post_write_rollback_blocked",
    "quiet_period_reset",
    "evidence_tamper",
    "isolation_escape",
)
TERMINALS = {"COMMITTED", "ROLLED_BACK", "ROLLBACK_BLOCKED"}
HARD_TERMINALS = {"ROLLED_BACK", "ROLLBACK_BLOCKED"}
TRANSITIONS = {
    None: {"PREPARED"},
    "PREPARED": {"DRAINING", "ROLLED_BACK", "ROLLBACK_BLOCKED"},
    "DRAINING": {"SNAPSHOTTED", "ROLLED_BACK", "ROLLBACK_BLOCKED"},
    "SNAPSHOTTED": {"SWITCHED", "ROLLED_BACK", "ROLLBACK_BLOCKED"},
    "SWITCHED": {"CANARY", "ROLLED_BACK", "ROLLBACK_BLOCKED"},
    "CANARY": {"COMMITTED", "ROLLED_BACK", "ROLLBACK_BLOCKED"},
    "COMMITTED": {"ROLLED_BACK", "ROLLBACK_BLOCKED"},
}
OVERRIDE_KEYS = {
    "lease_conflict",
    "lease_loss_phase",
    "writer_reappears_at",
    "direct_resume_active",
    "snapshot_fault",
    "pointer_fault",
    "task_fault",
    "crash_phase",
    "canary_results",
    "request_business_open",
    "post_write_observed",
    "evidence_tamper",
    "isolation_escape",
    "drain_delay_ticks",
}
DETAIL_CODES = {
    "prepared",
    "lease_conflict",
    "isolation_escape",
    "evidence_tamper",
    "draining",
    "lease_loss",
    "drain_deadline",
    "writer_reappeared",
    "direct_resume_active",
    "quiet_period_reset",
    "snapshot_partial",
    "snapshot_incompatible",
    "snapshot_credentials",
    "snapshotted",
    "pointer_conflict",
    "pointer_third_value",
    "task_identity_mismatch",
    "switched",
    "crash_recovered",
    "canary",
    "canary_failed",
    "canary_deadline",
    "post_write_boundary",
    "committed",
    "business_open_rejected",
    "first_business_write",
}
REPARSE_POINT = 0x400
EVIDENCE_BASE_COMMIT = "9a2b022521f487d252cd4b5a48a1a666b872715a"
OLD_RELEASE = {
    "release_id": "zcode-old-0.1.0",
    "tree_sha256": "1" * 64,
    "archive_sha256": "2" * 64,
}
OLD_POINTER_REVISION = 7
BACKUP_CATEGORIES = (
    "source",
    "router",
    "payload",
    "pointer",
    "site_metadata",
    "non_secret_state_and_schema",
    "task_definitions_actions_triggers",
    "worker_map",
    "native_dirty_evidence",
)
WINDOWS_RESERVED = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}
RESERVED_ASSET_BASENAMES = {
    "manifest.json",
    "journal.sqlite3",
    "task.json",
    "evidence.bin",
    ".rehearsal-control",
}
ARTIFACT_PATHS = {
    "platforms/zcode/migration/issue-009/promotion-plan.json",
    "platforms/zcode/migration/issue-009/rollback-plan.json",
    "platforms/zcode/migration/issue-009/proposal-bundle.json",
    "schemas/zcode-promotion-plan-v1.json",
    "schemas/zcode-rollback-plan-v1.json",
    "schemas/zcode-migration-proposal-bundle-v1.json",
    "schemas/zcode-migration-rehearsal-input-v1.json",
    "schemas/zcode-migration-rehearsal-result-v1.json",
    "tools/validate_zcode_migration_proposal.py",
    "tools/rehearse_zcode_migration.py",
    "docs/design/ISSUE-009-MIGRATION-PROPOSAL.md",
    "tests/test_zcode_migration_proposal.py",
    "tests/test_zcode_migration_rehearsal.py",
    "tests/test_zcode_migration_rehearsal_faults.py",
    "docs/evidence/issue-009/rehearsal-input.json",
    "docs/evidence/issue-009/rehearsal-result.json",
}


class FakeClock:
    def __init__(self, tick: int):
        self.tick = tick

    def advance(self, amount: int) -> int:
        self.tick += amount
        return self.tick


def _closed(value: Any, keys: set[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != keys:
        raise proposal.ProposalError(f"invalid {label} fields")
    return value


def _contained(root: Path, relative: str, *, existing: bool = False) -> Path:
    if not _safe_asset_path(relative):
        raise proposal.ProposalError("unsafe rehearsal path")
    root = root.resolve()
    path = root / relative
    current = root
    for part in Path(relative).parts:
        current = current / part
        if current.exists() or current.is_symlink():
            info = current.lstat()
            if (
                current.is_symlink()
                or getattr(info, "st_file_attributes", 0) & REPARSE_POINT
            ):
                raise proposal.ProposalError("link or reparse point rejected")
    resolved = path.resolve(strict=existing)
    if resolved != root and root not in resolved.parents:
        raise proposal.ProposalError("rehearsal containment rejected")
    return resolved


def _safe_asset_path(value: Any) -> bool:
    if (
        not proposal._safe_relative(value)
        or proposal.unicodedata.normalize("NFC", value) != value
    ):
        return False
    for part in Path(value).parts:
        if (
            part.rstrip(" .") != part
            or part.split(".", 1)[0].casefold() in WINDOWS_RESERVED
        ):
            return False
    return True


def _safe_snapshot_asset_path(value: Any) -> bool:
    if not _safe_asset_path(value):
        return False
    for part in Path(value).parts:
        folded = part.casefold()
        if folded in RESERVED_ASSET_BASENAMES or folded.endswith(
            ("-journal", "-wal", "-shm")
        ):
            return False
    return True


def _raw_pointer(release_id: str, revision: int) -> bytes:
    return proposal.canonical_bytes({"release_id": release_id, "revision": revision})


def _pointer_record(release_id: str, revision: int) -> dict[str, Any]:
    return {
        "release_id": release_id,
        "revision": revision,
        "raw_sha256": proposal.sha256(_raw_pointer(release_id, revision)),
        "state": "active",
    }


def _validate_override(value: Any) -> dict[str, Any]:
    value = _closed(value, OVERRIDE_KEYS, "scenario override")
    enums = {
        "lease_loss_phase": {"none", "DRAINING", "SWITCHED"},
        "snapshot_fault": {
            "none",
            "partial",
            "missing",
            "symlink",
            "incompatible",
            "credentials",
            "corrupt",
        },
        "pointer_fault": {"none", "revision", "raw_hash", "third_value"},
        "task_fault": {"none", "identity", "actions", "triggers"},
        "crash_phase": {"none", "SWITCHED"},
    }
    for key, allowed in enums.items():
        if value[key] not in allowed:
            raise proposal.ProposalError(f"invalid {key}")
    for key in (
        "lease_conflict",
        "direct_resume_active",
        "request_business_open",
        "post_write_observed",
        "evidence_tamper",
        "isolation_escape",
    ):
        if not isinstance(value[key], bool):
            raise proposal.ProposalError(f"invalid {key}")
    observation = value["writer_reappears_at"]
    if observation is not None and (
        not isinstance(observation, int)
        or isinstance(observation, bool)
        or observation < 1
    ):
        raise proposal.ProposalError("invalid writer observation")
    if (
        not isinstance(value["drain_delay_ticks"], int)
        or isinstance(value["drain_delay_ticks"], bool)
        or value["drain_delay_ticks"] < 0
    ):
        raise proposal.ProposalError("invalid drain delay")
    if not isinstance(value["canary_results"], list) or not all(
        isinstance(x, bool) for x in value["canary_results"]
    ):
        raise proposal.ProposalError("invalid canary results")
    return value


def validate_input(value: Any) -> dict[str, Any]:
    keys = {
        "schema_version",
        "platform",
        "execution_profile",
        "run_id",
        "base_commit",
        "review_commit",
        "issue_008_subject_commit",
        "proposal_bundle_sha256",
        "synthetic_site",
        "fake_timing",
        "releases",
        "pointer",
        "task",
        "migration",
        "snapshot",
        "scenarios",
    }
    value = _closed(value, keys, "rehearsal input")
    proposal._reject_sensitive(value)
    if (value["schema_version"], value["platform"], value["execution_profile"]) != (
        1,
        "zcode",
        "synthetic-only",
    ):
        raise proposal.ProposalError("invalid rehearsal identity")
    uuid.UUID(value["run_id"])
    for key in ("base_commit", "review_commit", "issue_008_subject_commit"):
        if (
            not isinstance(value[key], str)
            or len(value[key]) != 40
            or set(value[key]) > proposal.HEX
        ):
            raise proposal.ProposalError("invalid commit binding")
    if _closed(
        value["synthetic_site"], {"site_id", "platform", "root_kind"}, "synthetic site"
    ) != {
        "site_id": "zcode-synthetic-site-009",
        "platform": "zcode",
        "root_kind": "private-temp",
    }:
        raise proposal.ProposalError("invalid synthetic site")
    timing = _closed(
        value["fake_timing"],
        {
            "start_tick",
            "cadence_ticks",
            "quiet_required_observations",
            "drain_deadline_ticks",
            "canary_required_successes",
            "canary_max_observations",
            "post_commit_observations",
        },
        "fake timing",
    )
    if any(
        not isinstance(v, int) or isinstance(v, bool) or v < 1 for v in timing.values()
    ):
        raise proposal.ProposalError("invalid fake timing")
    if (
        timing["canary_required_successes"] < 2
        or timing["canary_max_observations"] < 2
        or timing["post_commit_observations"] < 2
    ):
        raise proposal.ProposalError("insufficient cadence evidence")
    if (
        timing["quiet_required_observations"] * timing["cadence_ticks"]
        >= timing["drain_deadline_ticks"]
    ):
        raise proposal.ProposalError("quiet period exceeds deadline")
    releases = _closed(value["releases"], {"old", "new"}, "releases")
    new_releases = _closed(releases["new"], {"native", "generic"}, "new releases")
    for item in (releases["old"], *new_releases.values()):
        _closed(item, {"release_id", "tree_sha256", "archive_sha256"}, "release")
        if not proposal._sha(item["tree_sha256"]) or not proposal._sha(
            item["archive_sha256"]
        ):
            raise proposal.ProposalError("invalid release hash")
    if new_releases["native"]["release_id"] != new_releases["generic"]["release_id"]:
        raise proposal.ProposalError("new release-set identity mismatch")
    pointer = _closed(
        value["pointer"], {"release_id", "revision", "raw_sha256", "state"}, "pointer"
    )
    if pointer != _pointer_record(pointer["release_id"], pointer["revision"]):
        raise proposal.ProposalError("invalid pointer fixture")
    if pointer["release_id"] != releases["old"]["release_id"]:
        raise proposal.ProposalError("pointer does not select synthetic old release")
    task = _closed(value["task"], {"identity", "actions", "triggers"}, "task")
    if not task["identity"] or not task["actions"] or not task["triggers"]:
        raise proposal.ProposalError("empty task identity")
    migration = _closed(
        value["migration"],
        {"legacy_writers", "direct_resume_paths", "workers", "successors"},
        "migration",
    )
    if not all(isinstance(x, list) and x for x in migration.values()):
        raise proposal.ProposalError("empty migration inventory")
    if not all(_safe_asset_path(path) for path in migration["direct_resume_paths"]):
        raise proposal.ProposalError("invalid direct-resume path")
    snapshot = _closed(value["snapshot"], {"schema_version", "assets"}, "snapshot")
    if (
        snapshot["schema_version"] != 1
        or not isinstance(snapshot["assets"], list)
        or not snapshot["assets"]
    ):
        raise proposal.ProposalError("invalid snapshot fixture")
    if [
        item.get("category") for item in snapshot["assets"] if isinstance(item, dict)
    ] != list(BACKUP_CATEGORIES):
        raise proposal.ProposalError("snapshot categories mismatch")
    folded: set[str] = set()
    for asset in snapshot["assets"]:
        _closed(asset, {"category", "path", "content"}, "snapshot asset")
        if (
            not _safe_snapshot_asset_path(asset["path"])
            or not isinstance(asset["content"], str)
            or not asset["content"]
        ):
            raise proposal.ProposalError("invalid snapshot asset")
        normalized = asset["path"].casefold()
        if normalized in folded:
            raise proposal.ProposalError("snapshot path collision")
        folded.add(normalized)
    scenarios = value["scenarios"]
    if not isinstance(scenarios, list) or [
        x.get("name") if isinstance(x, dict) else None for x in scenarios
    ] != list(SCENARIOS):
        raise proposal.ProposalError("scenario order mismatch")
    for index, scenario in enumerate(scenarios):
        _closed(
            scenario,
            {"name", "expected_terminal", "fault_expected", "override"},
            "scenario",
        )
        if scenario["expected_terminal"] not in TERMINALS or not isinstance(
            scenario["fault_expected"], bool
        ):
            raise proposal.ProposalError("invalid scenario expectation")
        if index == 0 and (
            scenario["fault_expected"] or scenario["expected_terminal"] != "COMMITTED"
        ):
            raise proposal.ProposalError("invalid success expectation")
        if index and not scenario["fault_expected"]:
            raise proposal.ProposalError("fault scenario marked clean")
        _validate_override(scenario["override"])
    return value


def _event_hash(
    context: dict[str, str],
    seq: int,
    tick: int,
    state: str,
    detail: dict[str, Any],
    prevhash: str,
    event_kind: str = "state",
) -> str:
    return proposal.sha256(
        proposal.canonical_bytes(
            {
                **context,
                "seq": seq,
                "tick": tick,
                "state": state,
                "event_kind": event_kind,
                "detail": detail,
                "prevhash": prevhash,
            }
        )
    )


def _append(
    connection: sqlite3.Connection,
    clock: FakeClock,
    context: dict[str, str],
    state: str,
    code: str,
    data: dict[str, Any],
    *,
    event_kind: str = "state",
) -> None:
    if code not in DETAIL_CODES or not isinstance(data, dict):
        raise proposal.ProposalError("invalid journal detail")
    previous = connection.execute(
        "SELECT seq,state,eventhash FROM journal ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    prior = None if previous is None else previous[1]
    if prior in HARD_TERMINALS:
        raise proposal.ProposalError("event after hard terminal")
    if event_kind == "decision":
        if prior != "COMMITTED" or state != "COMMITTED":
            raise proposal.ProposalError("invalid decision event")
    elif event_kind != "state" or state not in TRANSITIONS.get(prior, set()):
        raise proposal.ProposalError("illegal state transition")
    seq = 1 if previous is None else previous[0] + 1
    prev = "0" * 64 if previous is None else previous[2]
    tick = clock.advance(1)
    detail = {"code": code, "data": data}
    eventhash = _event_hash(context, seq, tick, state, detail, prev, event_kind)
    connection.execute(
        "INSERT INTO journal VALUES(?,?,?,?,?,?,?)",
        (
            seq,
            tick,
            state,
            event_kind,
            json.dumps(detail, sort_keys=True, separators=(",", ":")),
            prev,
            eventhash,
        ),
    )


def _journal_rows(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    return [
        {
            "seq": r[0],
            "tick": r[1],
            "state": r[2],
            "event_kind": r[3],
            "detail": json.loads(r[4]),
            "prevhash": r[5],
            "eventhash": r[6],
        }
        for r in connection.execute(
            "SELECT seq,tick,state,event_kind,detail,prevhash,eventhash FROM journal ORDER BY seq"
        )
    ]


def _chain_valid(journal: list[dict[str, Any]], context: dict[str, str]) -> bool:
    prior = None
    for index, row in enumerate(journal):
        if (
            set(row)
            != {"seq", "tick", "state", "event_kind", "detail", "prevhash", "eventhash"}
            or row["seq"] != index + 1
            or (index and row["tick"] <= journal[index - 1]["tick"])
        ):
            return False
        if prior in HARD_TERMINALS:
            return False
        if row["event_kind"] == "decision":
            if prior != "COMMITTED" or row["state"] != "COMMITTED":
                return False
        elif row["event_kind"] != "state" or row["state"] not in TRANSITIONS.get(
            prior, set()
        ):
            return False
        prev = "0" * 64 if index == 0 else journal[index - 1]["eventhash"]
        if (
            row["prevhash"] != prev
            or not isinstance(row["detail"], dict)
            or set(row["detail"]) != {"code", "data"}
            or row["detail"]["code"] not in DETAIL_CODES
            or not isinstance(row["detail"]["data"], dict)
        ):
            return False
        if row["eventhash"] != _event_hash(
            context,
            row["seq"],
            row["tick"],
            row["state"],
            row["detail"],
            row["prevhash"],
            row["event_kind"],
        ):
            return False
        prior = row["state"]
    return (
        bool(journal)
        and journal[-1]["state"] in TERMINALS
        and journal[-1]["event_kind"] == "state"
    )


def _write_asset(root: Path, relative: str, content: bytes) -> dict[str, Any]:
    path = _contained(root, relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return {"path": relative, "sha256": proposal.file_sha(path), "size": len(content)}


def _make_snapshot(root: Path, request: dict[str, Any], fault: str) -> dict[str, Any]:
    snapshot_root = _contained(root, "snapshot")
    snapshot_root.mkdir()
    assets: list[dict[str, Any]] = []
    state: Path | None = None
    for index, fixture in enumerate(request["snapshot"]["assets"]):
        if (
            fault in {"partial", "missing"}
            and index == len(request["snapshot"]["assets"]) - 1
        ):
            continue
        if fixture["category"] == "non_secret_state_and_schema":
            state = _contained(snapshot_root, fixture["path"])
            state.parent.mkdir(parents=True, exist_ok=True)
            # Copy a checked-in SQLite blob so macOS/Windows share identical
            # snapshot hashes (live sqlite3.create produces platform-local bytes).
            source = (
                STATE_DB_INCOMPATIBLE_FIXTURE
                if fault == "incompatible"
                else STATE_DB_FIXTURE
            )
            if not source.is_file():
                raise proposal.ProposalError("snapshot state fixture missing")
            shutil.copyfile(source, state)
            asset = {
                "path": fixture["path"],
                "sha256": proposal.file_sha(state),
                "size": state.stat().st_size,
            }
        else:
            content = fixture["content"].encode()
            if fault == "credentials" and index == 0:
                content = b"authorization: Bearer forbidden"
            asset = _write_asset(snapshot_root, fixture["path"], content)
        asset["category"] = fixture["category"]
        assets.append(asset)
    if state is None:
        raise proposal.ProposalError("snapshot state missing")
    if fault == "symlink":
        target = root / "outside"
        target.write_text("outside")
        link = snapshot_root / "linked"
        try:
            link.symlink_to(target)
        except OSError as exc:
            raise proposal.ProposalError("snapshot symlink probe unavailable") from exc
    if fault in {"partial", "missing"} or len(assets) != len(BACKUP_CATEGORIES):
        raise proposal.ProposalError("snapshot inventory incomplete")
    if fault == "corrupt":
        first = snapshot_root / assets[0]["path"]
        first.write_bytes(first.read_bytes() + b"corrupt")
    for asset in assets:
        path = _contained(snapshot_root, asset["path"], existing=True)
        proposal._reject_sensitive(
            {"content": path.read_bytes().decode("utf-8", "ignore")}
        )
        if (
            proposal.file_sha(path) != asset["sha256"]
            or path.stat().st_size != asset["size"]
        ):
            raise proposal.ProposalError("snapshot artifact hash mismatch")
    check = sqlite3.connect(state)
    row = check.execute("SELECT schema_version,marker FROM metadata").fetchone()
    check.close()
    if row != (1, "non-empty"):
        raise proposal.ProposalError("snapshot schema incompatible")
    manifest = {"schema_version": 1, "assets": assets}
    data = proposal.canonical_bytes(manifest)
    manifest_path = snapshot_root / "manifest.json"
    manifest_path.write_bytes(data)
    reread = proposal.read_json(manifest_path)
    expected_records = {asset["path"].casefold(): asset for asset in assets}
    observed_records = {
        asset["path"].casefold(): asset for asset in reread.get("assets", [])
    }
    if reread.get("schema_version") != 1 or observed_records != expected_records:
        raise proposal.ProposalError("snapshot manifest record mismatch")
    for normalized, record in observed_records.items():
        path = _contained(snapshot_root, record["path"], existing=True)
        expected_record = expected_records[normalized]
        if record != expected_record or record != {
            "path": expected_record["path"],
            "sha256": proposal.file_sha(path),
            "size": path.stat().st_size,
            "category": expected_record["category"],
        }:
            raise proposal.ProposalError("snapshot manifest record verification failed")
    expected = {asset["path"].casefold() for asset in assets} | {"manifest.json"}
    actual: set[str] = set()
    for path in snapshot_root.rglob("*"):
        if path.is_dir():
            continue
        relative = path.relative_to(snapshot_root).as_posix()
        _contained(snapshot_root, relative, existing=True)
        actual.add(relative.casefold())
    if actual != expected:
        raise proposal.ProposalError("snapshot manifest is not bidirectional")
    return {
        "status": "verified",
        "manifest_sha256": proposal.sha256(data),
        "artifact_tree_sha256": proposal.sha256(proposal.canonical_bytes(assets)),
        "asset_count": len(assets),
    }


def _rollback(
    pointer: dict[str, Any],
    before: dict[str, Any],
    task_ok: bool,
    post_write: bool,
    pointer_path: Path,
    task_path: Path,
    expected_task: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    if post_write or not task_ok:
        return pointer, "blocked"
    restored = dict(before)
    pointer_path.write_bytes(proposal.canonical_bytes(restored))
    task_path.write_bytes(proposal.canonical_bytes(expected_task))
    if (
        proposal.read_json(pointer_path) != restored
        or proposal.read_json(task_path) != expected_task
    ):
        raise proposal.ProposalError("rollback restoration verification failed")
    return restored, "restored"


def _run_scenario(
    request: dict[str, Any], fixture: dict[str, Any], index: int, root: Path
) -> dict[str, Any]:
    o = fixture["override"]
    t = request["fake_timing"]
    clock = FakeClock(t["start_tick"] + index * 1000)
    lease = f"{request['synthetic_site']['site_id']}:{request['run_id']}:{index:02d}"
    context = {
        "run_id": request["run_id"],
        "bundle_sha256": request["proposal_bundle_sha256"],
        "site_id": request["synthetic_site"]["site_id"],
        "lease_id": lease,
    }
    db = sqlite3.connect(_contained(root, "journal.sqlite3"))
    db.executescript(
        "CREATE TABLE lease(id TEXT PRIMARY KEY);"
        "CREATE TABLE actors(kind TEXT,id TEXT,active INTEGER,CHECK(active IN(0,1)));"
        "CREATE TABLE journal(seq INTEGER PRIMARY KEY,tick INTEGER,state TEXT,event_kind TEXT,detail TEXT,prevhash TEXT,eventhash TEXT);"
    )
    db.execute("INSERT INTO lease VALUES(?)", (lease,))
    for kind, values in (
        ("legacy_writer", request["migration"]["legacy_writers"]),
        ("direct_resume", request["migration"]["direct_resume_paths"]),
        ("worker", request["migration"]["workers"]),
    ):
        db.executemany(
            "INSERT INTO actors VALUES(?,?,1)", ((kind, value) for value in values)
        )
    task_path = _contained(root, "task.json")
    task_path.write_bytes(proposal.canonical_bytes(request["task"]))
    pointer_path = _contained(root, "pointer.json")
    before = dict(request["pointer"])
    pointer = dict(before)
    pointer_path.write_bytes(proposal.canonical_bytes(before))
    task_ok = True
    snapshot = {
        "status": "not_created",
        "manifest_sha256": None,
        "artifact_tree_sha256": None,
        "asset_count": 0,
    }
    rollback = "not_required"
    switched = False
    business_opened = False
    observations = successes = quiet = 0
    detected = False
    terminal = None
    _append(db, clock, context, "PREPARED", "prepared", {"lease_id": lease})
    if o["lease_conflict"]:
        try:
            db.execute("INSERT INTO lease VALUES(?)", (lease,))
        except sqlite3.IntegrityError:
            detected = True
        else:
            raise proposal.ProposalError("lease conflict accepted")
        terminal = "ROLLED_BACK"
        _append(db, clock, context, terminal, "lease_conflict", {})
    elif o["isolation_escape"]:
        try:
            _contained(root, "../escape")
        except proposal.ProposalError:
            detected = True
        else:
            raise proposal.ProposalError("isolation escape accepted")
        terminal = "ROLLBACK_BLOCKED"
        _append(db, clock, context, terminal, "isolation_escape", {})
    elif o["evidence_tamper"]:
        artifact = _write_asset(root, "evidence.bin", b"trusted")
        (root / "evidence.bin").write_bytes(b"tampered")
        detected = proposal.file_sha(root / "evidence.bin") != artifact["sha256"]
        terminal = "ROLLBACK_BLOCKED"
        _append(db, clock, context, terminal, "evidence_tamper", {"detected": detected})
    else:
        _append(
            db,
            clock,
            context,
            "DRAINING",
            "draining",
            {"deadline_ticks": t["drain_deadline_ticks"]},
        )
        drain_started = clock.tick
        clock.advance(o["drain_delay_ticks"])
        db.execute("UPDATE actors SET active=0")
        if o["lease_loss_phase"] == "DRAINING":
            db.execute("DELETE FROM lease WHERE id=?", (lease,))
            if db.execute("SELECT COUNT(*) FROM lease WHERE id=?", (lease,)).fetchone()[
                0
            ]:
                raise proposal.ProposalError("lease loss not observed")
            terminal = "ROLLED_BACK"
            detected = True
            _append(db, clock, context, terminal, "lease_loss", {"phase": "DRAINING"})
        else:
            for obs in range(1, t["quiet_required_observations"] + 1):
                observations += 1
                clock.advance(t["cadence_ticks"])
                quiet = 0 if o["writer_reappears_at"] == obs else quiet + 1
                detected |= o["writer_reappears_at"] == obs
                if o["writer_reappears_at"] == obs:
                    db.execute("UPDATE actors SET active=1 WHERE kind='legacy_writer'")
            if o["direct_resume_active"]:
                db.execute("UPDATE actors SET active=1 WHERE kind='direct_resume'")
                if not db.execute(
                    "SELECT COUNT(*) FROM actors WHERE kind='direct_resume' AND active=1"
                ).fetchone()[0]:
                    raise proposal.ProposalError("direct resume fault not observed")
                terminal = "ROLLED_BACK"
                detected = True
                _append(db, clock, context, terminal, "direct_resume_active", {})
            elif o["writer_reappears_at"] is not None:
                terminal = "ROLLED_BACK"
                _append(
                    db,
                    clock,
                    context,
                    terminal,
                    "quiet_period_reset"
                    if o["writer_reappears_at"] == t["quiet_required_observations"]
                    else "writer_reappeared",
                    {"observation": o["writer_reappears_at"]},
                )
            elif clock.tick - drain_started >= t["drain_deadline_ticks"]:
                terminal = "ROLLED_BACK"
                detected = True
                _append(
                    db,
                    clock,
                    context,
                    terminal,
                    "drain_deadline",
                    {"observations": observations},
                )
            else:
                try:
                    snapshot = _make_snapshot(root, request, o["snapshot_fault"])
                except proposal.ProposalError:
                    detected = True
                    terminal = "ROLLBACK_BLOCKED"
                    code = {
                        "partial": "snapshot_partial",
                        "missing": "snapshot_partial",
                        "symlink": "snapshot_partial",
                        "incompatible": "snapshot_incompatible",
                        "credentials": "snapshot_credentials",
                        "corrupt": "snapshot_partial",
                    }[o["snapshot_fault"]]
                    _append(db, clock, context, terminal, code, {})
                if terminal is None:
                    _append(
                        db,
                        clock,
                        context,
                        "SNAPSHOTTED",
                        "snapshotted",
                        {"manifest_sha256": snapshot["manifest_sha256"]},
                    )
                    actual = dict(pointer)
                    if o["pointer_fault"] == "revision":
                        actual["revision"] += 1
                    elif o["pointer_fault"] == "raw_hash":
                        actual["raw_sha256"] = "0" * 64
                    elif o["pointer_fault"] == "third_value":
                        actual = _pointer_record("third-release", 99)
                    if actual != before:
                        detected = True
                        terminal = "ROLLED_BACK"
                        _append(
                            db,
                            clock,
                            context,
                            terminal,
                            "pointer_third_value"
                            if o["pointer_fault"] == "third_value"
                            else "pointer_conflict",
                            {"actual": actual},
                        )
                    elif o["task_fault"] != "none":
                        observed = json.loads(task_path.read_text())
                        field = o["task_fault"]
                        observed[field] = (
                            "changed" if field == "identity" else ["changed"]
                        )
                        task_ok = observed == request["task"]
                        detected = True
                        terminal = "ROLLED_BACK"
                        _append(
                            db,
                            clock,
                            context,
                            terminal,
                            "task_identity_mismatch",
                            {"field": o["task_fault"]},
                        )
                    else:
                        pointer = _pointer_record(
                            request["releases"]["new"]["native"]["release_id"],
                            before["revision"] + 1,
                        )
                        switched = True
                        _contained(root, "pointer.json").write_bytes(
                            proposal.canonical_bytes(pointer)
                        )
                        _append(
                            db,
                            clock,
                            context,
                            "SWITCHED",
                            "switched",
                            {"before": before, "after": pointer},
                        )
                        if o["lease_loss_phase"] == "SWITCHED":
                            db.execute("DELETE FROM lease WHERE id=?", (lease,))
                            detected = True
                            pointer, rollback = _rollback(
                                pointer,
                                before,
                                task_ok,
                                False,
                                pointer_path,
                                task_path,
                                request["task"],
                            )
                            terminal = "ROLLED_BACK"
                            _append(
                                db,
                                clock,
                                context,
                                terminal,
                                "lease_loss",
                                {"phase": "SWITCHED"},
                            )
                        elif o["crash_phase"] == "SWITCHED":
                            detected = True
                            pointer, rollback = _rollback(
                                pointer,
                                before,
                                task_ok,
                                False,
                                pointer_path,
                                task_path,
                                request["task"],
                            )
                            terminal = "ROLLED_BACK"
                            _append(db, clock, context, terminal, "crash_recovered", {})
                        else:
                            _append(
                                db,
                                clock,
                                context,
                                "CANARY",
                                "canary",
                                {"required": t["canary_required_successes"]},
                            )
                            for observation in range(t["canary_max_observations"]):
                                observations += 1
                                clock.advance(t["cadence_ticks"])
                                if observation < len(o["canary_results"]):
                                    successes += int(o["canary_results"][observation])
                                if successes >= t["canary_required_successes"]:
                                    break
                            if successes < t["canary_required_successes"]:
                                detected = True
                                pointer, rollback = _rollback(
                                    pointer,
                                    before,
                                    task_ok,
                                    False,
                                    pointer_path,
                                    task_path,
                                    request["task"],
                                )
                                terminal = "ROLLED_BACK"
                                _append(
                                    db,
                                    clock,
                                    context,
                                    terminal,
                                    "canary_failed"
                                    if o["canary_results"]
                                    else "canary_deadline",
                                    {"successes": successes},
                                )
                            else:
                                clock.advance(
                                    t["post_commit_observations"] * t["cadence_ticks"]
                                )
                                _append(
                                    db,
                                    clock,
                                    context,
                                    "COMMITTED",
                                    "committed",
                                    {
                                        "post_observations": t[
                                            "post_commit_observations"
                                        ]
                                    },
                                )
                                if o["request_business_open"]:
                                    detected = True
                                    _append(
                                        db,
                                        clock,
                                        context,
                                        "COMMITTED",
                                        "business_open_rejected",
                                        {"authorization_receipt": None},
                                        event_kind="decision",
                                    )
                                    pointer, rollback = _rollback(
                                        pointer,
                                        before,
                                        task_ok,
                                        False,
                                        pointer_path,
                                        task_path,
                                        request["task"],
                                    )
                                    terminal = "ROLLED_BACK"
                                    _append(
                                        db,
                                        clock,
                                        context,
                                        terminal,
                                        "post_write_boundary",
                                        {"business_write": False},
                                    )
                                elif o["post_write_observed"]:
                                    detected = True
                                    business_opened = True
                                    _append(
                                        db,
                                        clock,
                                        context,
                                        "COMMITTED",
                                        "first_business_write",
                                        {"business_write": True},
                                        event_kind="decision",
                                    )
                                    pointer, rollback = _rollback(
                                        pointer,
                                        before,
                                        task_ok,
                                        True,
                                        pointer_path,
                                        task_path,
                                        request["task"],
                                    )
                                    terminal = "ROLLBACK_BLOCKED"
                                    _append(
                                        db,
                                        clock,
                                        context,
                                        terminal,
                                        "post_write_boundary",
                                        {"business_write": True},
                                    )
                                else:
                                    terminal = "COMMITTED"
    if (
        terminal in {"ROLLED_BACK", "ROLLBACK_BLOCKED"}
        and rollback == "not_required"
        and switched
    ):
        pointer, rollback = _rollback(
            pointer,
            before,
            task_ok,
            o["post_write_observed"],
            pointer_path,
            task_path,
            request["task"],
        )
    db.commit()
    journal = _journal_rows(db)
    db.close()
    result = {
        "name": fixture["name"],
        "expected_terminal": fixture["expected_terminal"],
        "terminal_state": terminal,
        "fault_expected": fixture["fault_expected"],
        "fault_detected": detected,
        "lease_id": lease,
        "journal": journal,
        "snapshot": snapshot,
        "pointer_before": before,
        "pointer_after": pointer,
        "rollback_result": rollback,
        "task_restore": "verified"
        if rollback == "restored"
        else ("blocked" if rollback == "blocked" else "not_required"),
        "cadence": {
            "observations": observations,
            "successes": successes,
            "quiet_observations": quiet,
            "transition_ticks": journal[-1]["tick"] - journal[0]["tick"],
        },
        "business_opened": business_opened,
    }
    validate_scenario(result, context, fixture)
    return result


def validate_scenario(
    result: dict[str, Any], context: dict[str, str], fixture: dict[str, Any]
) -> None:
    _closed(
        result,
        {
            "name",
            "expected_terminal",
            "terminal_state",
            "fault_expected",
            "fault_detected",
            "lease_id",
            "journal",
            "snapshot",
            "pointer_before",
            "pointer_after",
            "rollback_result",
            "task_restore",
            "cadence",
            "business_opened",
        },
        "scenario result",
    )
    if (
        result["name"] != fixture["name"]
        or result["expected_terminal"] != fixture["expected_terminal"]
        or result["terminal_state"] != fixture["expected_terminal"]
    ):
        raise proposal.ProposalError("scenario terminal mismatch")
    if (
        result["fault_expected"] != fixture["fault_expected"]
        or result["fault_detected"] != fixture["fault_expected"]
    ):
        raise proposal.ProposalError("fault detection mismatch")
    if result["journal"][-1]["state"] != result["terminal_state"] or not _chain_valid(
        result["journal"], context
    ):
        raise proposal.ProposalError("invalid journal result")
    before = result["pointer_before"]
    after = result["pointer_after"]
    if result["terminal_state"] == "COMMITTED" and (
        result["business_opened"]
        or after == before
        or result["rollback_result"] != "not_required"
    ):
        raise proposal.ProposalError("inconsistent committed result")
    if result["terminal_state"] == "ROLLED_BACK" and (
        result["business_opened"]
        or after != before
        or result["rollback_result"] not in {"not_required", "restored"}
    ):
        raise proposal.ProposalError("inconsistent rollback result")
    if result["terminal_state"] == "ROLLBACK_BLOCKED" and result["business_opened"] != (
        result["rollback_result"] == "blocked"
    ):
        raise proposal.ProposalError("inconsistent blocked rollback")


def _bundle(repo: Path) -> dict[str, Any]:
    return proposal.read_json(
        repo / "platforms/zcode/migration/issue-009/proposal-bundle.json"
    )


def _validate_request_bindings(
    repo: Path, request: dict[str, Any], proposal_binding: dict[str, Any]
) -> None:
    bundle_path = repo / "platforms/zcode/migration/issue-009/proposal-bundle.json"
    bundle = _bundle(repo)
    issue = bundle["issue_008"]
    bundle_sha256 = proposal.file_sha(bundle_path)
    if (
        proposal_binding.get("status") != "valid"
        or proposal_binding.get("proposal_bundle_sha256") != bundle_sha256
        or request["proposal_bundle_sha256"] != bundle_sha256
    ):
        raise proposal.ProposalError("proposal bundle binding mismatch")
    if (
        request["base_commit"] != EVIDENCE_BASE_COMMIT
        or request["review_commit"] != issue["review_commit"]
        or request["issue_008_subject_commit"] != issue["subject_commit"]
        or issue["review_commit"] != EVIDENCE_BASE_COMMIT
    ):
        raise proposal.ProposalError("input commit binding mismatch")
    expected_release_id = f"zcode-candidate-{bundle['shared_core']['version']}"
    for variant in ("native", "generic"):
        release = request["releases"]["new"][variant]
        candidate = bundle["candidates"][variant]
        if release != {
            "release_id": expected_release_id,
            "tree_sha256": candidate["tree_sha256"],
            "archive_sha256": candidate["archive_sha256"],
        }:
            raise proposal.ProposalError("input release binding mismatch")
    if request["releases"]["old"] != OLD_RELEASE or request[
        "pointer"
    ] != _pointer_record(OLD_RELEASE["release_id"], OLD_POINTER_REVISION):
        raise proposal.ProposalError("synthetic old release or pointer mismatch")


def _bindings(repo: Path, request: dict[str, Any], input_path: Path) -> dict[str, Any]:
    bundle = _bundle(repo)
    return {
        "input_sha256": proposal.file_sha(input_path),
        "proposal_bundle_sha256": proposal.file_sha(
            repo / "platforms/zcode/migration/issue-009/proposal-bundle.json"
        ),
        "runner_sha256": proposal.file_sha(Path(__file__)),
        "validator_sha256": proposal.file_sha(Path(proposal.__file__)),
        "base_commit": EVIDENCE_BASE_COMMIT,
        "review_commit": bundle["issue_008"]["review_commit"],
        "issue_008_subject_commit": bundle["issue_008"]["subject_commit"],
    }


def _validate_output_destination(repo: Path, output_path: Path) -> Path:
    candidate = output_path if output_path.is_absolute() else repo / output_path
    if not _safe_asset_path(candidate.name):
        raise proposal.ProposalError("unsafe output filename")
    if candidate.exists() or candidate.is_symlink():
        raise FileExistsError(candidate)
    parent = candidate.parent
    if not parent.exists() or not parent.is_dir():
        raise proposal.ProposalError("output parent must already exist")
    current = parent
    while True:
        info = current.lstat()
        if (
            current.is_symlink()
            or getattr(info, "st_file_attributes", 0) & REPARSE_POINT
        ):
            raise proposal.ProposalError("output link or reparse point rejected")
        if current.parent == current:
            break
        current = current.parent
    parent = parent.resolve(strict=True)
    evidence = (repo / "docs/evidence/issue-009").resolve(strict=True)
    private_temp = Path(tempfile.gettempdir()).resolve(strict=True)
    if (
        parent != evidence
        and evidence not in parent.parents
        and parent != private_temp
        and private_temp not in parent.parents
    ):
        raise proposal.ProposalError("output destination is not authorized")
    return parent / output_path.name


def validate_result(
    repo: Path,
    request: dict[str, Any],
    input_path: Path,
    result: Any,
    proposal_binding: dict[str, Any] | None = None,
) -> dict[str, Any]:
    proposal_binding = proposal_binding or proposal.validate(repo)
    _validate_request_bindings(repo, request, proposal_binding)
    try:
        proposal.jsonschema.Draft202012Validator(
            proposal.read_json(
                repo / "schemas/zcode-migration-rehearsal-result-v1.json"
            ),
            format_checker=proposal.jsonschema.FormatChecker(),
        ).validate(result)
    except proposal.jsonschema.ValidationError as exc:
        raise proposal.ProposalError("result schema rejected") from exc
    result = _closed(
        result,
        {
            "schema_version",
            "platform",
            "execution_profile",
            "run_id",
            "status",
            "execution_allowed",
            "release_acceptance",
            "promotion_allowed",
            "authorization_receipt",
            "bindings",
            "scenarios",
            "synthetic_transition_ticks",
            "live_rto",
            "live_calls",
            "pending",
        },
        "rehearsal result",
    )
    if (
        result["schema_version"],
        result["platform"],
        result["execution_profile"],
        result["run_id"],
    ) != (1, "zcode", "synthetic-only", request["run_id"]):
        raise proposal.ProposalError("result identity mismatch")
    if (
        result["execution_allowed"] is not False
        or result["promotion_allowed"] is not False
        or result["release_acceptance"] != "blocked"
        or result["authorization_receipt"] is not None
        or result["live_calls"] != 0
        or result["live_rto"] != "pending"
    ):
        raise proposal.ProposalError("result boundary violated")
    if result["bindings"] != _bindings(repo, request, input_path) or [
        x.get("name") for x in result["scenarios"]
    ] != list(SCENARIOS):
        raise proposal.ProposalError("result bindings or order mismatch")
    total = 0
    for index, (scenario, fixture) in enumerate(
        zip(result["scenarios"], request["scenarios"], strict=True)
    ):
        context = {
            "run_id": request["run_id"],
            "bundle_sha256": request["proposal_bundle_sha256"],
            "site_id": request["synthetic_site"]["site_id"],
            "lease_id": scenario["lease_id"],
        }
        validate_scenario(scenario, context, fixture)
        total += scenario["cadence"]["transition_ticks"]
        with tempfile.TemporaryDirectory(prefix="zcode-009-replay-") as temporary:
            replay_root = Path(temporary).resolve()
            expected = _run_scenario(request, fixture, index, replay_root)
        if scenario != expected:
            raise proposal.ProposalError("scenario replay mismatch")
    if (
        result["synthetic_transition_ticks"] != total
        or result["status"] != "passed"
        or tuple(result["pending"]) != proposal.PENDING
    ):
        raise proposal.ProposalError("result invariant mismatch")
    proposal._reject_sensitive(result)
    return result


def run(repo: Path, input_path: Path, output_path: Path) -> dict[str, Any]:
    repo = repo.resolve()
    binding = proposal.validate(repo)
    output_path = _validate_output_destination(repo, output_path)
    raw_request = proposal.read_json(input_path)
    try:
        proposal.jsonschema.Draft202012Validator(
            proposal.read_json(
                repo / "schemas/zcode-migration-rehearsal-input-v1.json"
            ),
            format_checker=proposal.jsonschema.FormatChecker(),
        ).validate(raw_request)
    except proposal.jsonschema.ValidationError as exc:
        raise proposal.ProposalError("input schema rejected") from exc
    request = validate_input(raw_request)
    _validate_request_bindings(repo, request, binding)
    with tempfile.TemporaryDirectory(prefix="zcode-009-private-") as temporary:
        private = Path(temporary).resolve()
        scenarios = []
        for index, fixture in enumerate(request["scenarios"]):
            root = _contained(private, f"scenario-{index:02d}")
            root.mkdir()
            scenarios.append(_run_scenario(request, fixture, index, root))
    result = {
        "schema_version": 1,
        "platform": "zcode",
        "execution_profile": "synthetic-only",
        "run_id": request["run_id"],
        "status": "passed",
        "execution_allowed": False,
        "release_acceptance": "blocked",
        "promotion_allowed": False,
        "authorization_receipt": None,
        "bindings": _bindings(repo, request, input_path),
        "scenarios": scenarios,
        "synthetic_transition_ticks": sum(
            x["cadence"]["transition_ticks"] for x in scenarios
        ),
        "live_rto": "pending",
        "live_calls": 0,
        "pending": list(proposal.PENDING),
    }
    validate_result(repo, request, input_path, result, binding)
    with output_path.open("xb") as handle:
        handle.write(proposal.canonical_bytes(result))
        handle.flush()
        os.fsync(handle.fileno())
    return result


def validate_artifacts(repo: Path, path: Path, expected_sha256: str) -> dict[str, Any]:
    if proposal.file_sha(path) != expected_sha256:
        raise proposal.ProposalError("artifact index digest mismatch")
    value = _closed(
        proposal.read_json(path),
        {
            "schema_version",
            "platform",
            "kind",
            "execution_allowed",
            "release_acceptance",
            "promotion_allowed",
            "authorization_receipt",
            "bindings",
            "artifacts",
            "live_calls",
            "pending",
        },
        "artifact index",
    )
    if (
        value["schema_version"],
        value["platform"],
        value["kind"],
        value["execution_allowed"],
        value["promotion_allowed"],
        value["release_acceptance"],
        value["authorization_receipt"],
        value["live_calls"],
    ) != (
        1,
        "zcode",
        "issue-009-synthetic-rehearsal-artifacts",
        False,
        False,
        "blocked",
        None,
        0,
    ):
        raise proposal.ProposalError("artifact boundary mismatch")
    if set(value["artifacts"]) != ARTIFACT_PATHS:
        raise proposal.ProposalError("artifact inventory mismatch")
    for relative, binding in value["artifacts"].items():
        file = _contained(repo.resolve(), relative, existing=True)
        _closed(binding, {"sha256", "size"}, "artifact binding")
        if binding != {"sha256": proposal.file_sha(file), "size": file.stat().st_size}:
            raise proposal.ProposalError("artifact binding mismatch")
    proposal._reject_sensitive(value)
    bindings = _closed(
        value["bindings"],
        {
            "input_path",
            "input_sha256",
            "result_path",
            "result_sha256",
            "proposal_bundle_sha256",
            "runner_sha256",
            "validator_sha256",
            "base_commit",
            "review_commit",
            "issue_008_subject_commit",
        },
        "artifact replay bindings",
    )
    if (
        bindings["input_path"] != "docs/evidence/issue-009/rehearsal-input.json"
        or bindings["result_path"] != "docs/evidence/issue-009/rehearsal-result.json"
    ):
        raise proposal.ProposalError("artifact evidence path mismatch")
    request = validate_input(proposal.read_json(repo / bindings["input_path"]))
    proposal_binding = proposal.validate(repo)
    _validate_request_bindings(repo, request, proposal_binding)
    result = proposal.read_json(repo / bindings["result_path"])
    validate_result(
        repo, request, repo / bindings["input_path"], result, proposal_binding
    )
    expected = _bindings(repo, request, repo / bindings["input_path"])
    if bindings != {
        "input_path": bindings["input_path"],
        "result_path": bindings["result_path"],
        "result_sha256": proposal.file_sha(repo / bindings["result_path"]),
        **expected,
    }:
        raise proposal.ProposalError("artifact replay binding mismatch")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path(__file__).parents[1])
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--artifacts", type=Path)
    parser.add_argument("--expected-artifacts-sha256")
    args = parser.parse_args(argv)
    try:
        if args.artifacts:
            if not args.expected_artifacts_sha256:
                raise proposal.ProposalError("expected artifact digest required")
            validate_artifacts(
                args.repo.resolve(),
                args.artifacts.resolve(),
                args.expected_artifacts_sha256,
            )
            print("zcode migration rehearsal evidence valid (release blocked)")
        else:
            if not args.input or not args.output:
                raise proposal.ProposalError("input and output required")
            run(args.repo.resolve(), args.input.resolve(), args.output.resolve())
            print("zcode migration rehearsal passed (release blocked)")
    except (
        OSError,
        proposal.ProposalError,
        sqlite3.Error,
        ValueError,
        KeyError,
        TypeError,
    ) as exc:
        print(f"zcode migration rehearsal invalid: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
