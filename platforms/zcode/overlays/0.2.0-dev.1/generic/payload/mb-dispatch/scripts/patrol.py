"""Pure patrol queue analysis with cached planning and isolated host operations."""
# ruff: noqa: BLE001, TRY004 -- fixed public errors wrap injected provider failures.

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

ERROR = "patrol blocked"
UNCERTAIN = "generic patrol outcome uncertain; inspect cycle before retry"
PATROL_TASK_ID = "zcode.mb-dispatch.patrol"
SENTINEL_TASK_ID = "zcode.mb-dispatch.patrol-sentinel"
HEX = frozenset("0123456789abcdef")


@dataclass(frozen=True, slots=True)
class Generation:
    site_key: str
    config_sha256: str
    release_id: str
    pointer_revision: int
    pointer_sha256: str
    task_sha256: str
    source_sha256: str
    platform: str = "zcode"

    def fingerprint(self):
        hashes = (
            self.site_key,
            self.config_sha256,
            self.pointer_sha256,
            self.task_sha256,
            self.source_sha256,
        )
        if (
            self.platform != "zcode"
            or any(
                not isinstance(v, str) or len(v) != 64 or not set(v) <= HEX
                for v in hashes
            )
            or not self.release_id
            or type(self.pointer_revision) is not int
            or self.pointer_revision < 0
        ):
            raise RuntimeError(ERROR) from None
        raw = {
            "platform": self.platform,
            "site": self.site_key,
            "config": self.config_sha256,
            "release": self.release_id,
            "pointer_revision": self.pointer_revision,
            "pointer": self.pointer_sha256,
            "task": self.task_sha256,
            "source": self.source_sha256,
        }
        return hashlib.sha256(
            json.dumps(raw, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()


def queued_spawnable(board, runs):
    rows = []
    for number, item in board.items():
        dependencies = item.get("depends_on", ())
        if (
            item.get("status") == "queued"
            and all(board.get(dep, {}).get("status") == "done" for dep in dependencies)
            and number not in runs
        ):
            rows.append(number)
    return sorted(rows)


def review_pending(board):
    return sorted(
        number for number, item in board.items() if item.get("status") == "review"
    )


def plan_cycle(board, runs):
    if not isinstance(board, Mapping) or not isinstance(runs, Mapping):
        raise RuntimeError(ERROR)
    return MappingProxyType(
        {
            "spawn": tuple(queued_spawnable(board, runs)),
            "review": tuple(review_pending(board)),
        }
    )


@dataclass(slots=True)
class PlanCache:
    """Build a board plan once for each caller-owned source generation."""

    _generation: object = field(default=None, init=False, repr=False)
    _plan: Mapping[str, object] | None = field(default=None, init=False, repr=False)
    _lock: object = field(default_factory=threading.Lock, init=False, repr=False)

    def get(self, generation, board, runs):
        fingerprint = (
            generation.fingerprint() if isinstance(generation, Generation) else None
        )
        if fingerprint is None:
            raise RuntimeError(ERROR)
        with self._lock:
            if self._plan is None or fingerprint != self._generation:
                self._plan = plan_cycle(board, runs)
                self._generation = fingerprint
            return self._plan


def run_sentinel(store, probe):
    """Run an injected health probe under the stable ZCode sentinel identity."""
    if not callable(probe):
        raise RuntimeError(ERROR)
    try:
        result = probe()
        if not isinstance(result, Mapping) or not isinstance(result.get("status"), str):
            raise RuntimeError(ERROR)
        stored = dict(result)
        with store.transaction() as transaction:
            transaction.put("heartbeat", SENTINEL_TASK_ID, stored)
        return MappingProxyType(stored)
    except Exception as exc:
        raise RuntimeError(ERROR) from exc


def run_cycle(
    store, cycle_id, board, runs, adapter, *, owner_id, generation, current_generation
):
    if (
        not isinstance(cycle_id, str)
        or not cycle_id
        or adapter is None
        or not isinstance(owner_id, str)
        or not owner_id
        or not isinstance(generation, Generation)
        or not callable(current_generation)
    ):
        raise RuntimeError(ERROR)
    plan = plan_cycle(board, runs)
    fingerprint = generation.fingerprint()
    heartbeat_key = f"generic/patrol/{cycle_id}"
    try:
        stored_plan = {key: list(value) for key, value in plan.items()}
        with store.transaction() as transaction:
            if transaction.get("heartbeat", heartbeat_key) is not None:
                raise RuntimeError(ERROR)
            transaction.put(
                "plan", heartbeat_key, {"generation": fingerprint, "plan": stored_plan}
            )
            transaction.put(
                "heartbeat",
                heartbeat_key,
                {"status": "claimed", "owner": owner_id, "generation": fingerprint},
            )
    except Exception:
        raise RuntimeError(ERROR) from None
    try:
        if current_generation().fingerprint() != fingerprint:
            raise RuntimeError(ERROR)
    except Exception:
        raise RuntimeError(ERROR) from None
    try:
        result = adapter.run(stored_plan)
    except Exception:
        raise RuntimeError(UNCERTAIN) from None
    try:
        with store.transaction() as transaction:
            if transaction.get("heartbeat", heartbeat_key) != {
                "status": "claimed",
                "owner": owner_id,
                "generation": fingerprint,
            }:
                raise RuntimeError(ERROR)
            transaction.put(
                "heartbeat",
                heartbeat_key,
                {"status": "completed", "owner": owner_id, "generation": fingerprint},
            )
        return result
    except Exception:
        raise RuntimeError(UNCERTAIN) from None
