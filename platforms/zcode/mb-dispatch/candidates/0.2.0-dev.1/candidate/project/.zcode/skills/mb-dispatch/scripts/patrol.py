"""Idempotent ZCode patrol planning and claimed action execution."""
# ruff: noqa: BLE001, TRY004 -- fixed public errors wrap injected provider failures.

from __future__ import annotations

import argparse
import hashlib
import json
import re
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

ERROR = "native patrol operation failed"
UNCERTAIN = "native patrol outcome uncertain; inspect cycle before retry"
PATROL_TASK_ID = "zcode.mb-dispatch.patrol"
SENTINEL_TASK_ID = "zcode.mb-dispatch.patrol-sentinel"
HEX = frozenset("0123456789abcdef")
_DEPENDS = re.compile(r"(?im)^depends_on:\s*([0-9, ]+)$")


def _freeze(plan):
    if not isinstance(plan, Mapping):
        raise RuntimeError(ERROR) from None
    return MappingProxyType(dict(plan))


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
            or not isinstance(self.release_id, str)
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


@dataclass(slots=True)
class PlanCache:
    _generation: str | None = field(default=None, init=False)
    _plan: Mapping | None = field(default=None, init=False)
    _lock: object = field(default_factory=threading.Lock, init=False, repr=False)

    def get(self, generation, build):
        fingerprint = (
            generation.fingerprint() if isinstance(generation, Generation) else None
        )
        if fingerprint is None or not callable(build):
            raise RuntimeError(ERROR) from None
        with self._lock:
            if self._plan is None or fingerprint != self._generation:
                self._plan = _freeze(build())
                self._generation = fingerprint
            return self._plan


def run_sentinel(store, probe):
    if not callable(probe):
        raise RuntimeError(ERROR) from None
    try:
        result = probe()
        if not isinstance(result, Mapping) or not isinstance(result.get("status"), str):
            raise RuntimeError(ERROR)
        with store.transaction() as tx:
            tx.put("heartbeat", SENTINEL_TASK_ID, dict(result))
        return MappingProxyType(dict(result))
    except Exception:
        raise RuntimeError(ERROR) from None


def record_writer_heartbeat(store, writer_id, site_key, ttl_seconds, *, now=None):
    moment = time.time() if now is None else now
    if (not isinstance(writer_id, str) or not writer_id
            or not isinstance(site_key, str) or len(site_key) != 64 or not set(site_key) <= HEX
            or type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 3600
            or not isinstance(moment, (int, float))):
        raise RuntimeError(ERROR) from None
    value = {"status": "active", "writer_id": writer_id, "site_key": site_key,
             "observed_at": float(moment), "expires_at": float(moment + ttl_seconds)}
    try:
        with store.transaction() as tx:
            tx.put("heartbeat", "native/legacy-writer", value)
    except Exception:
        raise RuntimeError(ERROR) from None
    return MappingProxyType(value)


def writer_active(store, site_key, *, now=None):
    moment = time.time() if now is None else now
    try:
        value = store.get("heartbeat", "native/legacy-writer")
        if (not isinstance(value, Mapping) or value.get("site_key") != site_key
                or value.get("status") not in {"active", "inactive"}
                or not isinstance(value.get("writer_id"), str) or not value.get("writer_id")
                or not isinstance(value.get("expires_at"), (int, float))):
            raise RuntimeError(ERROR)
        if value["status"] == "inactive":
            return False
        if float(value["expires_at"]) >= float(moment):
            return True
        expired = dict(value) | {"status": "inactive", "reason": "expired"}
        with store.transaction() as tx:
            if tx.get("heartbeat", "native/legacy-writer") != value:
                raise RuntimeError(ERROR)
            tx.put("heartbeat", "native/legacy-writer", expired)
        raise RuntimeError(ERROR)
    except RuntimeError:
        raise
    except Exception:
        raise RuntimeError(ERROR) from None


def run_cycle(
    store, cycle_id, plan, action, *, owner_id, generation, current_generation
):
    if (
        not isinstance(cycle_id, str)
        or not cycle_id
        or not isinstance(owner_id, str)
        or not owner_id
        or not callable(action)
        or not callable(current_generation)
        or not isinstance(generation, Generation)
    ):
        raise RuntimeError(ERROR) from None
    fingerprint = generation.fingerprint()
    key = f"native/patrol/{cycle_id}"
    try:
        with store.transaction() as tx:
            previous = tx.get("heartbeat", key)
            claim = {"status": "claimed", "owner": owner_id, "generation": fingerprint}
            recorded_plan = tx.get("plan", key)
            if previous is None:
                tx.put("plan", key, {"generation": fingerprint, "plan": dict(plan)})
                tx.put("heartbeat", key, claim)
            elif previous != claim or recorded_plan != {
                    "generation": fingerprint, "plan": dict(plan)}:
                raise RuntimeError(ERROR)
    except Exception:
        raise RuntimeError(ERROR) from None
    try:
        if current_generation().fingerprint() != fingerprint:
            raise RuntimeError(ERROR)
    except Exception:
        raise RuntimeError(ERROR) from None
    try:
        result = action(_freeze(plan))
    except Exception:
        raise RuntimeError(UNCERTAIN) from None
    try:
        with store.transaction() as tx:
            if tx.get("heartbeat", key) != {
                "status": "claimed",
                "owner": owner_id,
                "generation": fingerprint,
            }:
                raise RuntimeError(ERROR)
            tx.put(
                "heartbeat",
                key,
                {"status": "completed", "owner": owner_id, "generation": fingerprint},
            )
        return result
    except Exception:
        raise RuntimeError(UNCERTAIN) from None


def _status(issue):
    labels = issue.get("labels", ()) if isinstance(issue, Mapping) else ()
    names = {item.get("name") if isinstance(item, Mapping) else item for item in labels}
    for value in ("S-审查", "S-排队", "S-执行", "S-已合"):
        if value in names:
            return value
    return ""


def build_business_plan(issues, run_lookup):
    if not isinstance(issues, list) or not callable(run_lookup):
        raise RuntimeError(ERROR) from None
    states = {
        str(item.get("number")): _status(item)
        for item in issues
        if isinstance(item, Mapping)
    }
    plan = {"spawn": [], "review": [], "recover": []}
    for issue in issues:
        if not isinstance(issue, Mapping) or type(issue.get("number")) is not int:
            raise RuntimeError(ERROR) from None
        number = str(issue["number"])
        status = _status(issue)
        body = issue.get("body") or ""
        match = _DEPENDS.search(body) if isinstance(body, str) else None
        deps = (
            []
            if match is None
            else [value.strip() for value in match.group(1).split(",")]
        )
        if status == "S-排队" and all(states.get(dep) == "S-已合" for dep in deps):
            plan["spawn"].append(number)
        elif status == "S-审查":
            plan["review"].append(number)
        elif status == "S-执行" and run_lookup(number) == "crashed":
            plan["recover"].append(number)
    return {key: tuple(values) for key, values in plan.items()}


@dataclass(frozen=True, slots=True)
class BusinessAdapter:
    gitea: object
    repository: str
    launcher: object
    reviewer: object
    recoverer: object
    housekeeper: object
    evidence_validator: object
    writer_active: object
    run_lookup: object
    reconciler: object = None

    def _ready(self):
        return (
            bool(self.repository)
            and all(
                callable(value)
                for value in (
                    self.launcher,
                    self.reviewer,
                    self.recoverer,
                    self.housekeeper,
                    self.evidence_validator,
                    self.writer_active,
                    self.run_lookup,
                )
            )
            and callable(getattr(self.gitea, "get", None))
        )

    def board(self):
        if not self._ready():
            raise RuntimeError(ERROR) from None
        status, body = self.gitea.get(
            f"/repos/{self.repository}/issues?state=all&type=issues&limit=50"
        )
        if status != 200 or not isinstance(body, list):
            raise RuntimeError(ERROR) from None
        return body

    def plan(self):
        return build_business_plan(self.board(), self.run_lookup)

    def _action(self, store, cycle_id, kind, number, invoke):
        if store is None or not cycle_id:
            result = invoke()
            if getattr(result, "returncode", 0) != 0:
                raise RuntimeError(ERROR) from None
            return True
        key = f"native/patrol/action/{cycle_id}/{kind}/{number}"
        try:
            with store.transaction() as tx:
                previous = tx.get("runs", key)
                if isinstance(previous, Mapping) and previous.get("status") == "result":
                    return False
                if isinstance(previous, Mapping) and previous.get("status") == "unknown":
                    issue = int(number) if str(number).isdigit() else 0
                    outcome = self.reconciler(kind, issue) if callable(self.reconciler) else None
                    if outcome == "succeeded":
                        tx.put("runs", key, {"status": "result", "reconciled": True})
                        return False
                    if outcome not in {"failed", "absent"}:
                        raise RuntimeError(UNCERTAIN)
                attempt = int(previous.get("attempt", 0)) + 1 if isinstance(previous, Mapping) else 1
                tx.put("runs", key, {"status": "intent", "attempt": attempt})
        except RuntimeError:
            raise
        except Exception:
            raise RuntimeError(ERROR) from None
        try:
            result = invoke()
        except Exception:
            with store.transaction() as tx:
                tx.put("runs", key, {"status": "unknown", "attempt": attempt})
            raise RuntimeError(UNCERTAIN) from None
        status = "result" if getattr(result, "returncode", 0) == 0 else "failed"
        with store.transaction() as tx:
            if tx.get("runs", key) != {"status": "intent", "attempt": attempt}:
                raise RuntimeError(UNCERTAIN) from None
            tx.put("runs", key, {"status": status, "attempt": attempt})
        if status != "result":
            raise RuntimeError(ERROR) from None
        return True

    def run(self, plan, *, store=None, cycle_id=None):
        if self.writer_active():
            raise RuntimeError(ERROR) from None
        completed = {"spawn": [], "review": [], "recover": [], "housekeep": False}
        for number in plan.get("spawn", ()):
            if self.writer_active():
                raise RuntimeError(ERROR)
            if self._action(store, cycle_id, "spawn", number,
                            lambda number=number: self.launcher(int(number))):
                completed["spawn"].append(number)
        for number in plan.get("review", ()):
            if self.writer_active():
                raise RuntimeError(ERROR)
            status, comments = self.gitea.get(
                f"/repos/{self.repository}/issues/{number}/comments?limit=20"
            )
            if (
                status != 200
                or not isinstance(comments, list)
                or not self.evidence_validator(int(number), comments)
            ):
                raise RuntimeError(ERROR)
            if self._action(store, cycle_id, "review", number,
                            lambda number=number, comments=comments:
                            self.reviewer(int(number), comments)):
                completed["review"].append(number)
        for number in plan.get("recover", ()):
            if self.writer_active():
                raise RuntimeError(ERROR)
            if self._action(store, cycle_id, "recover", number,
                            lambda number=number: self.recoverer(int(number))):
                completed["recover"].append(number)
        if self.writer_active():
            raise RuntimeError(ERROR)
        completed["housekeep"] = self._action(
            store, cycle_id, "housekeep", "all", self.housekeeper)
        return completed


def run_business_cycle(
    store, cycle_id, adapter, *, owner_id, generation, current_generation
):
    if not isinstance(adapter, BusinessAdapter):
        raise RuntimeError(ERROR) from None
    plan = adapter.plan()
    return run_cycle(
        store,
        cycle_id,
        plan,
        lambda plan: adapter.run(plan, store=store, cycle_id=cycle_id),
        owner_id=owner_id,
        generation=generation,
        current_generation=current_generation,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(prog="patrol.py")
    parser.add_argument(
        "--runner", choices=("cycle", "sentinel", "business", "writer-heartbeat"), required=True
    )
    parser.add_argument("--skill-root", type=Path, required=True)
    parser.add_argument("--state-root", type=Path, required=True)
    parser.add_argument("--site-url", required=True)
    parser.add_argument("--release-id", required=True)
    parser.add_argument("--pointer-revision", type=int, required=True)
    for name in ("config-sha256", "pointer-sha256", "task-sha256", "source-sha256"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--cycle-id")
    parser.add_argument("--owner-id")
    parser.add_argument("--writer-id")
    parser.add_argument("--writer-ttl", type=int, default=60)
    parser.add_argument("--plan-json", default="{}")
    args = parser.parse_args(argv)
    skill = Path(args.skill_root).resolve(strict=True)
    if (
        skill != Path(__file__).resolve().parents[1]
        or not args.state_root.is_absolute()
    ):
        raise RuntimeError(ERROR) from None
    from mb_dispatch_core import identity, state

    site = identity.parse_site_identity(args.site_url, platform="zcode")
    namespace = identity.derive_consumer_namespaces(site, "state-v1")["state"]
    gen = Generation(
        site.site_key,
        args.config_sha256,
        args.release_id,
        args.pointer_revision,
        args.pointer_sha256,
        args.task_sha256,
        args.source_sha256,
    )
    store = state.StateStore.open(args.state_root, namespace)
    try:
        if args.runner == "writer-heartbeat":
            result = record_writer_heartbeat(store, args.writer_id, site.site_key,
                                             args.writer_ttl)
        elif args.runner == "sentinel":
            result = run_sentinel(
                store, lambda: {"status": "healthy", "generation": gen.fingerprint()}
            )
        elif args.runner == "business":
            if not args.cycle_id or not args.owner_id:
                raise RuntimeError(ERROR)
            import host_adapter

            adapter = host_adapter.default_business_adapter(store, args.cycle_id)
            result = run_business_cycle(
                store,
                args.cycle_id,
                adapter,
                owner_id=args.owner_id,
                generation=gen,
                current_generation=host_adapter.current_generation,
            )
        else:
            if not args.cycle_id or not args.owner_id:
                raise RuntimeError(ERROR)
            plan = json.loads(args.plan_json)
            result = run_cycle(
                store,
                args.cycle_id,
                plan,
                lambda value: {"command": "observe", "plan": dict(value)},
                owner_id=args.owner_id,
                generation=gen,
                current_generation=lambda: gen,
            )
        print(json.dumps(dict(result), sort_keys=True, separators=(",", ":")))
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
