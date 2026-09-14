#!/usr/bin/env python3
"""Validate the hash-bound, non-executable Issue 009 migration proposal."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Any

import jsonschema

MAX_SAFE_INTEGER = 2**53 - 1
HEX = frozenset("0123456789abcdef")
PLAN_ROOT = Path("platforms/zcode/migration/issue-009")
SCHEMA_NAMES = (
    "zcode-promotion-plan-v1.json",
    "zcode-rollback-plan-v1.json",
    "zcode-migration-proposal-bundle-v1.json",
    "zcode-migration-rehearsal-input-v1.json",
    "zcode-migration-rehearsal-result-v1.json",
)
PENDING = (
    "real_zcode_loading_and_discovery",
    "zcode_only_deployment_roots_and_isolation",
    "macos_real_machine_validation",
    "operational_cadence_and_task_inventory",
    "legacy_writer_and_direct_resume_drain_proof",
    "old_release_and_rollback_materials",
    "explicit_live_execution_authorization",
)
CREDENTIAL_WORDS = (
    "password",
    "secret",
    "token",
    "credential",
    "private_key",
    "api_key",
    "access_key",
    "authorization",
    "bearer",
    "cookie",
    "session",
)
SECRET_CONTENT = re.compile(
    r"(?i)(password|secret|token|credential|private[_-]?key|api[_-]?key|"
    r"access[_-]?key|authorization|bearer|cookie|session)\s*[:=]|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|ghp_[A-Za-z0-9]+|glpat-[A-Za-z0-9_-]+|"
    r"AKIA[0-9A-Z]{16}|\bBearer\s+\S+"
)


class ProposalError(ValueError):
    pass


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise ProposalError("duplicate JSON key")
        result[key] = value
    return result


def _ijson(value: Any, depth: int = 0) -> Any:
    if depth > 64:
        raise ProposalError("JSON nesting rejected")
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        if abs(value) > MAX_SAFE_INTEGER:
            raise ProposalError("unsafe integer")
        return value
    if isinstance(value, float):
        raise ProposalError("floating-point value rejected")
    if isinstance(value, str):
        if any(0xD800 <= ord(char) <= 0xDFFF for char in value):
            raise ProposalError("surrogate rejected")
        if unicodedata.normalize("NFC", value) != value:
            raise ProposalError("non-NFC string")
        return value
    if isinstance(value, list):
        return [_ijson(item, depth + 1) for item in value]
    if isinstance(value, dict):
        checked: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise ProposalError("non-string key")
            checked[_ijson(key, depth + 1)] = _ijson(item, depth + 1)
        return checked
    raise ProposalError("unsupported JSON value")


def read_json(path: Path) -> Any:
    raw = path.read_bytes()
    if not raw or len(raw) > 4 * 1024 * 1024 or raw.startswith(b"\xef\xbb\xbf"):
        raise ProposalError("JSON encoding or size rejected")

    def reject_constant(_: str) -> None:
        raise ProposalError("non-finite number")

    try:
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_pairs,
            parse_constant=reject_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProposalError("invalid JSON") from exc
    return _ijson(value)


def canonical_bytes(value: Any) -> bytes:
    return (
        json.dumps(
            _ijson(value),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
        + "\n"
    ).encode()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha(path: Path) -> str:
    return sha256(path.read_bytes())


def _git_blob(root: Path, commit: str, path: str) -> bytes:
    if len(commit) != 40 or set(commit) > HEX:
        raise ProposalError("invalid bound commit")
    if (
        Path(path).is_absolute()
        or "\\" in path
        or any(p in ("", ".", "..") for p in Path(path).parts)
    ):
        raise ProposalError("unsafe Git path")
    run = subprocess.run(
        ["git", "show", f"{commit}:{path}"],
        cwd=root,
        capture_output=True,
        check=False,
        shell=False,
    )
    if run.returncode:
        raise ProposalError("bound Git blob unavailable")
    return run.stdout


def _closed(value: Any, keys: set[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != keys:
        raise ProposalError(f"invalid {label} fields")
    return value


def _sha(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= HEX


def _safe_relative(value: Any) -> bool:
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        return False
    path = Path(value)
    return not path.is_absolute() and all(
        part not in ("", ".", "..") for part in path.parts
    )


def _reject_sensitive(value: Any) -> None:
    def walk(item: Any) -> None:
        if isinstance(item, dict):
            for key, child in item.items():
                lowered = key.lower()
                if lowered == "authorization_receipt" and child is None:
                    continue
                normalized = lowered.replace("-", "_")
                if lowered not in {"credential_scan"} and any(
                    normalized == word or normalized.endswith(f"_{word}")
                    for word in CREDENTIAL_WORDS
                ):
                    raise ProposalError("credential field rejected")
                walk(child)
        elif isinstance(item, list):
            for child in item:
                walk(child)
        elif isinstance(item, str) and (
            item.startswith(("/", "\\\\"))
            or (len(item) > 2 and item[1:3] in (":/", ":\\"))
        ):
            raise ProposalError("absolute path rejected")
        elif isinstance(item, str) and SECRET_CONTENT.search(item):
            raise ProposalError("credential content rejected")

    walk(value)


def validate(root: Path) -> dict[str, Any]:
    root = root.resolve()
    promotion_path = root / PLAN_ROOT / "promotion-plan.json"
    rollback_path = root / PLAN_ROOT / "rollback-plan.json"
    bundle_path = root / PLAN_ROOT / "proposal-bundle.json"
    promotion = _closed(
        read_json(promotion_path),
        {
            "schema_version",
            "platform",
            "proposal_id",
            "rollback_policy_id",
            "execution_allowed",
            "release_acceptance",
            "promotion_allowed",
            "authorization_receipt",
            "state_machine",
            "lease",
            "drain",
            "snapshot",
            "switch",
            "canary",
            "commit",
            "business_open",
            "backup_inventory",
            "site_requirements",
            "live_requirements",
            "pending",
        },
        "promotion plan",
    )
    rollback = _closed(
        read_json(rollback_path),
        {
            "schema_version",
            "platform",
            "rollback_policy_id",
            "promotion_plan_sha256",
            "execution_allowed",
            "release_acceptance",
            "promotion_allowed",
            "authorization_receipt",
            "entry_states",
            "sequence",
            "online_rollback",
            "rpo",
            "rto",
            "terminal_states",
            "site_requirements",
            "live_requirements",
            "pending",
        },
        "rollback plan",
    )
    bundle = _closed(
        read_json(bundle_path),
        {
            "schema_version",
            "platform",
            "proposal_id",
            "execution_allowed",
            "release_acceptance",
            "promotion_allowed",
            "authorization_receipt",
            "plans",
            "issue_008",
            "candidates",
            "shared_core",
            "schemas",
            "pending",
        },
        "proposal bundle",
    )
    for instance, schema_name in (
        (promotion, "zcode-promotion-plan-v1.json"),
        (rollback, "zcode-rollback-plan-v1.json"),
        (bundle, "zcode-migration-proposal-bundle-v1.json"),
    ):
        try:
            jsonschema.Draft202012Validator(
                read_json(root / "schemas" / schema_name)
            ).validate(instance)
        except jsonschema.ValidationError as exc:
            raise ProposalError("plan schema rejected") from exc
    _reject_sensitive([promotion, rollback, bundle])
    for item in (promotion, rollback, bundle):
        if (
            item["platform"] != "zcode"
            or item["execution_allowed"] is not False
            or item["promotion_allowed"] is not False
        ):
            raise ProposalError("execution boundary violated")
        if (
            item["release_acceptance"] != "blocked"
            or item["authorization_receipt"] is not None
        ):
            raise ProposalError("acceptance boundary violated")
        if tuple(item["pending"]) != PENDING:
            raise ProposalError("pending gates changed")
    expected_states = [
        "PREPARED",
        "DRAINING",
        "SNAPSHOTTED",
        "SWITCHED",
        "CANARY",
        "COMMITTED",
    ]
    expected_site = {
        "identity": "pending",
        "deployment_root": "pending",
        "platform_isolation": "pending",
        "platform": "zcode",
    }
    if promotion["state_machine"] != expected_states or promotion["lease"] != {
        "unique": True,
        "journaled": True,
        "loss_blocks_progress": True,
    }:
        raise ProposalError("invalid state machine")
    if promotion["drain"] != {
        "freeze_dispatch": True,
        "kill_workers": False,
        "legacy_writers_must_stop": True,
        "direct_resume_must_stop": True,
        "legacy_writer_direct_resume_proof_required": True,
        "pid_process_enumeration_role": "supplementary_only",
        "pid_process_enumeration_sufficient": False,
        "preserve_primary_conversation": True,
        "successor_sessions_only": True,
        "quiet_period_required": True,
        "deadline_required": True,
    }:
        raise ProposalError("unsafe drain semantics")
    if promotion["snapshot"] != {
        "new_namespace": True,
        "before_switch": True,
        "schema_compatible": True,
        "non_empty": True,
        "credential_scan": True,
        "manifest_required": True,
    } or promotion["switch"] != {
        "pointer_cas": True,
        "revision_and_raw_hash": True,
        "restore_on_failure": True,
        "task_identity_required": True,
    }:
        raise ProposalError("unsafe snapshot or switch semantics")
    if promotion["canary"] != {
        "isolated": True,
        "read_only": True,
        "business_dispatch": False,
        "cadence_required": True,
        "success_threshold_required": True,
        "deadline_required": True,
    } or promotion["commit"] != {
        "business_opened": False,
        "owner_action_required": True,
        "post_observation_required": True,
    }:
        raise ProposalError("unsafe canary or commit semantics")
    if (
        promotion["business_open"]
        != {
            "allowed": False,
            "owner_final_action_required": True,
            "irreversible_point": "first_business_write_after_COMMITTED",
        }
        or promotion["site_requirements"] != expected_site
        or promotion["live_requirements"] != list(PENDING)
    ):
        raise ProposalError("unsafe live boundary")
    if promotion["backup_inventory"] != [
        "source",
        "router",
        "payload",
        "pointer",
        "site_metadata",
        "non_secret_state_and_schema",
        "task_definitions_actions_triggers",
        "worker_map",
        "native_dirty_evidence",
    ]:
        raise ProposalError("backup inventory mismatch")
    if (
        promotion["rollback_policy_id"] != rollback["rollback_policy_id"]
        or bundle["proposal_id"] != promotion["proposal_id"]
    ):
        raise ProposalError("plan identity mismatch")
    if rollback["promotion_plan_sha256"] != file_sha(promotion_path):
        raise ProposalError("rollback promotion binding mismatch")
    if rollback["terminal_states"] != ["ROLLED_BACK", "ROLLBACK_BLOCKED"]:
        raise ProposalError("invalid rollback terminals")
    if rollback["entry_states"] != [
        "DRAINING",
        "SNAPSHOTTED",
        "SWITCHED",
        "CANARY",
        "COMMITTED",
    ] or rollback["sequence"] != [
        "block_new_work",
        "drain_writers",
        "verify_snapshot_or_down_migration",
        "restore_compatible_snapshot",
        "restore_pointer_revision_and_hash",
        "restore_task_identity_actions_triggers",
        "journal_terminal",
    ]:
        raise ProposalError("invalid rollback sequence")
    if rollback["online_rollback"] != {
        "compatible_snapshot_required": True,
        "trusted_down_migration_required_without_snapshot": True,
        "otherwise": "ROLLBACK_BLOCKED",
    }:
        raise ProposalError("unsafe online rollback")
    if (
        rollback["rpo"] != "RPO_0_only_before_business_open"
        or rollback["rto"] != "live_RTO_pending_measured_authorized_rehearsal"
        or rollback["site_requirements"] != expected_site
        or rollback["live_requirements"] != list(PENDING)
    ):
        raise ProposalError("invalid rollback claims")
    plans = _closed(
        bundle["plans"], {"promotion_sha256", "rollback_sha256"}, "plan bindings"
    )
    if plans != {
        "promotion_sha256": file_sha(promotion_path),
        "rollback_sha256": file_sha(rollback_path),
    }:
        raise ProposalError("bundle plan binding mismatch")
    issue = _closed(
        bundle["issue_008"],
        {
            "subject_commit",
            "review_commit",
            "result_path",
            "result_sha256",
            "final_review_path",
            "final_review_sha256",
        },
        "Issue 008 binding",
    )
    if not _safe_relative(issue["result_path"]) or not _safe_relative(
        issue["final_review_path"]
    ):
        raise ProposalError("unsafe evidence path")
    result_blob = _git_blob(root, issue["subject_commit"], issue["result_path"])
    if issue["result_sha256"] != sha256(result_blob):
        raise ProposalError("Issue 008 result Git blob binding mismatch")
    if issue["final_review_sha256"] != sha256(
        _git_blob(root, issue["review_commit"], issue["final_review_path"])
    ):
        raise ProposalError("Issue 008 review Git blob binding mismatch")
    ancestor = subprocess.run(
        [
            "git",
            "merge-base",
            "--is-ancestor",
            issue["subject_commit"],
            issue["review_commit"],
        ],
        cwd=root,
        capture_output=True,
        check=False,
        shell=False,
    )
    if ancestor.returncode:
        raise ProposalError("Issue 008 commit ancestry mismatch")
    result = json.loads(result_blob.decode())
    if (
        result.get("status") != "passed"
        or result.get("release_acceptance") != "blocked"
        or result.get("deployment_allowed") is not False
    ):
        raise ProposalError("Issue 008 boundary mismatch")
    candidates = _closed(
        bundle["candidates"], {"native", "generic"}, "candidate bindings"
    )
    for name in ("native", "generic"):
        item = _closed(candidates[name], {"tree_sha256", "archive_sha256"}, "candidate")
        expected = result["bindings"]["candidates"][name]
        if item != {
            "tree_sha256": expected["candidate_tree_sha256"],
            "archive_sha256": expected["archive_sha256"],
        }:
            raise ProposalError("candidate binding mismatch")
    shared = _closed(bundle["shared_core"], {"version", "tree_sha256"}, "shared core")
    if shared != {
        "version": "0.2.0-dev.0",
        "tree_sha256": result["bindings"]["shared_core_tree_sha256"],
    }:
        raise ProposalError("shared-core binding mismatch")
    schemas = _closed(bundle["schemas"], set(SCHEMA_NAMES), "schema bindings")
    for name in SCHEMA_NAMES:
        if not _sha(schemas[name]) or schemas[name] != file_sha(
            root / "schemas" / name
        ):
            raise ProposalError("schema binding mismatch")
    if tuple(bundle["pending"]) != PENDING:
        raise ProposalError("pending mismatch")
    return {
        "proposal_bundle_sha256": file_sha(bundle_path),
        "promotion_plan_sha256": file_sha(promotion_path),
        "rollback_plan_sha256": file_sha(rollback_path),
        "status": "valid",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=Path(__file__).parents[1])
    args = parser.parse_args(argv)
    try:
        result = validate(args.repo)
    except (OSError, ProposalError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"zcode migration proposal invalid: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
