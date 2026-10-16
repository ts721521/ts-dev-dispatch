import json
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from mb_dispatch_core import identity, state  # noqa: E402  # Import after local source-tree path bootstrap.
from mb_dispatch_core import provider_routing as routing  # noqa: E402  # Import after local source-tree path bootstrap.

NOW = datetime(2026, 9, 14, 0, 0, tzinfo=timezone.utc)


def _namespace():
    site = identity.parse_site_identity(
        "https://example.com/owner/repo", platform="zcode"
    )
    return identity.derive_consumer_namespaces(site, "state-v1")["state"]


def _config_data(argv=None):
    return {
        "schema": routing.CONFIG_SCHEMA,
        "platform": "zcode",
        "pools": [
            {
                "pool_id": "primary-a",
                "lane": "primary",
                "quota_bucket_id": "shared-a",
                "provider": "provider-a",
                "model": "model-a",
                "api": "https://api-a.example/v1",
                "reasoning_effort": "high",
                "service_tier": "priority",
                "argv": ["client", "--prompt", "plain"] if argv is None else argv,
            },
            {
                "pool_id": "primary-b",
                "lane": "primary",
                "quota_bucket_id": "shared-a",
                "provider": "provider-b",
                "model": "model-b",
                "api": "https://api-b.example/v1",
                "reasoning_effort": "medium",
                "service_tier": "standard",
                "argv": ["client", "--model", "model-b"],
            },
            {
                "pool_id": "secondary-a",
                "lane": "secondary",
                "quota_bucket_id": "secondary-a",
                "provider": "provider-c",
                "model": "model-b",
                "api": "https://api-c.example/v2",
                "reasoning_effort": "high",
                "service_tier": "priority",
                "argv": ["client", "--model", "model-b"],
            },
        ],
        "lanes": {
            "primary": ["primary-a", "primary-b"],
            "secondary": ["secondary-a"],
        },
        "transitions": {"primary": "secondary", "secondary": "primary"},
        "max_attempts": 3,
        "cooldown_seconds": 60,
        "lease_seconds": 30,
    }


def _config(argv=None):
    return routing.load_config(json.dumps(_config_data(argv), separators=(",", ":")))


def _not_reported():
    return routing.ActualReport(
        routing.ActualField("provider", "not_reported"),
        routing.ActualField("model", "unsupported"),
        routing.ActualField("api", "not_reported"),
        routing.ActualField("reasoning_effort", "not_reported"),
        routing.ActualField("service_tier", "unsupported"),
    )


def _verified(pool):
    return routing.ActualReport(
        routing.ActualField("provider", "verified", pool.provider),
        routing.ActualField("model", "verified", pool.model),
        routing.ActualField("api", "verified", pool.api),
        routing.ActualField("reasoning_effort", "verified", pool.reasoning_effort),
        routing.ActualField("service_tier", "verified", pool.service_tier),
    )


def _request(config):
    pool = config.pools[config.lanes["primary"][0]]
    return routing.RouteRequest(
        "primary",
        pool.provider,
        pool.model,
        pool.api,
        pool.reasoning_effort,
        pool.service_tier,
    )


def _capabilities(config, namespace, *, status="verified", os_name=None):
    os_name = routing.CURRENT_OPERATING_SYSTEM if os_name is None else os_name
    checks = {}
    for pool_id, pool in config.pools.items():
        evidence = None
        if status == "verified":
            evidence = routing.CapabilityEvidence.from_observation(
                pool,
                operating_system=os_name,
                site_key=namespace.site_key,
                allowed_reasoning_efforts=(pool.reasoning_effort,),
                allowed_service_tiers=(pool.service_tier,),
                observed_at="2026-09-14T00:00:00Z",
                source=f"evidence/{pool_id}.json",
                observation={"probe": "ok", "pool": pool_id},
            )
        checks[pool_id] = routing.CapabilityCheck(status, evidence)
    host_checks = {}
    for capability in identity.OS_REQUIRED_CAPABILITIES[os_name]:
        host_evidence = identity.CapabilityEvidence.from_observation(
            capability=capability,
            operating_system=os_name,
            basis="behavior",
            kind="probe",
            observation={"probe": "ok", "capability": capability},
            observed_at="2026-09-14T00:00:00Z",
            source=f"evidence/host-{capability}.json",
        )
        host_checks[capability] = identity.CapabilityCheck("verified", host_evidence)
    host_capabilities = identity.CapabilityMatrix(os_name, host_checks)
    return routing.RoutingCapabilityMatrix(
        os_name, namespace.site_key, checks, host_capabilities
    )


class ProviderRoutingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.namespace = _namespace()
        self.store = state.StateStore.create(self.root, self.namespace)
        self.addCleanup(self.store.close)
        self.config = _config()
        self.capabilities = _capabilities(self.config, self.namespace)
        self.request = _request(self.config)
        self.run_number = 0

    def execute(self, attempt, *, store=None, config=None):
        config = self.config if config is None else config
        self.run_number += 1
        return routing.execute(
            self.store if store is None else store,
            config,
            _capabilities(config, self.namespace),
            _request(config),
            f"execution-{self.run_number}",
            attempt,
            now=NOW,
        )

    def test_config_rejects_pool_lane_contamination_and_duplicate_json(self):
        data = _config_data()
        data["lanes"]["secondary"].append("primary-a")
        with self.assertRaisesRegex(routing.RoutingError, "^provider routing failed$"):
            routing.load_config(json.dumps(data))
        with self.assertRaises(routing.RoutingError):
            routing.load_config('{"schema":"x","schema":"y"}')
        data = _config_data()
        data["pools"][0]["argv"] = "client --unsafe"
        with self.assertRaises(routing.RoutingError):
            routing.load_config(json.dumps(data))
        data = _config_data()
        data["pools"][0]["argv"] = ["e\u0301"]
        with self.assertRaises(routing.RoutingError):
            routing.load_config(json.dumps(data, ensure_ascii=False))

    def test_capabilities_bind_site_os_schema_basis_hash_and_freshness(self):
        for status in ("unknown", "unsupported"):
            with self.subTest(status=status), self.assertRaises(routing.RoutingError):
                routing.dry_run(
                    self.store,
                    self.config,
                    _capabilities(self.config, self.namespace, status=status),
                    self.request,
                    now=NOW,
                )
        evidence = self.capabilities.checks["primary-a"].evidence
        with self.assertRaises(routing.RoutingError):
            replace(evidence, value_hash="0" * 64)
        with self.assertRaises(routing.RoutingError):
            replace(evidence, basis="version")
        for unsafe_key in ("line\nbreak", "delete\x7fkey", "surrogate\ud800"):
            with (
                self.subTest(unsafe_key=repr(unsafe_key)),
                self.assertRaisesRegex(
                    routing.RoutingError, "^provider routing failed$"
                ),
            ):
                routing.CapabilityEvidence.from_observation(
                    self.config.pools["primary-a"],
                    operating_system=routing.CURRENT_OPERATING_SYSTEM,
                    site_key=self.namespace.site_key,
                    allowed_reasoning_efforts=("high",),
                    allowed_service_tiers=("priority",),
                    observed_at="2026-09-14T00:00:00Z",
                    source="evidence/unsafe-key.json",
                    observation={unsafe_key: "value"},
                )
        stale_checks = dict(self.capabilities.checks)
        stale_checks["primary-a"] = routing.CapabilityCheck(
            "verified",
            routing.CapabilityEvidence.from_observation(
                self.config.pools["primary-a"],
                operating_system=routing.CURRENT_OPERATING_SYSTEM,
                site_key=self.namespace.site_key,
                allowed_reasoning_efforts=("high",),
                allowed_service_tiers=("priority",),
                observed_at="2026-09-12T00:00:00Z",
                source="evidence/stale.json",
                observation={"probe": "ok"},
            ),
        )
        stale = routing.RoutingCapabilityMatrix(
            routing.CURRENT_OPERATING_SYSTEM,
            self.namespace.site_key,
            stale_checks,
            self.capabilities.host_capabilities,
        )
        with self.assertRaises(routing.RoutingError):
            routing.dry_run(self.store, self.config, stale, self.request, now=NOW)
        other_os = (
            "macos" if routing.CURRENT_OPERATING_SYSTEM == "windows" else "windows"
        )
        with self.assertRaises(routing.RoutingError):
            routing.RoutingCapabilityMatrix(
                other_os,
                self.namespace.site_key,
                self.capabilities.checks,
                self.capabilities.host_capabilities,
            )
        host_checks = dict(self.capabilities.host_capabilities.checks)
        host_checks["resume_metadata"] = identity.CapabilityCheck("unknown")
        missing_host_gate = replace(
            self.capabilities,
            host_capabilities=identity.CapabilityMatrix(
                routing.CURRENT_OPERATING_SYSTEM, host_checks
            ),
        )
        with self.assertRaises(routing.RoutingError):
            routing.dry_run(
                self.store, self.config, missing_host_gate, self.request, now=NOW
            )
        before = self.store._connection.total_changes
        called = False

        def forbidden(_spec):
            nonlocal called
            called = True
            return routing.AttemptResult(True, 200, "none", _not_reported())

        with self.assertRaises(routing.RoutingError):
            routing.execute(
                self.store,
                self.config,
                _capabilities(self.config, self.namespace, status="unknown"),
                self.request,
                "capability-rejected",
                forbidden,
                now=NOW,
            )
        self.assertFalse(called)
        self.assertEqual(self.store._connection.total_changes, before)
        with self.assertRaises(routing.RoutingError):
            routing.execute(
                self.store,
                self.config,
                missing_host_gate,
                self.request,
                "host-capability-rejected",
                forbidden,
                now=NOW,
            )
        self.assertFalse(called)
        self.assertEqual(self.store._connection.total_changes, before)

    def test_fallback_keeps_original_sequences_and_transitions_only_once(self):
        seen = []

        def fail(spec):
            seen.append((spec.pool_id, spec.lane, spec.model))
            return routing.AttemptResult(False, 503, "other", _not_reported())

        decision = self.execute(fail)
        self.assertEqual(
            seen,
            [
                ("primary-a", "primary", "model-a"),
                ("secondary-a", "secondary", "model-b"),
            ],
        )
        self.assertEqual(decision.outcome, "all_pools_bad")
        self.assertEqual(decision.attempted_pools, ("primary-a", "secondary-a"))
        self.assertNotEqual(seen[-1][1], "primary")

    def test_attempt_bound_stops_before_lane_transition(self):
        data = _config_data()
        data["max_attempts"] = 1
        config = routing.load_config(json.dumps(data))
        seen = []
        decision = self.execute(
            lambda spec: (
                seen.append(spec.pool_id)
                or routing.AttemptResult(False, 503, "other", _not_reported())
            ),
            config=config,
        )
        self.assertEqual(seen, ["primary-a"])
        self.assertEqual(decision.outcome, "all_pools_bad")

    def test_dry_run_is_snapshot_only_and_actual_is_not_attempted_null(self):
        before = tuple(
            self.store._connection.execute(
                "SELECT (SELECT count(*) FROM ledger),(SELECT count(*) FROM events)"
            ).fetchone()
        )
        decision = routing.dry_run(
            self.store,
            self.config,
            self.capabilities,
            self.request,
            now=NOW,
        )
        after = tuple(
            self.store._connection.execute(
                "SELECT (SELECT count(*) FROM ledger),(SELECT count(*) FROM events)"
            ).fetchone()
        )
        self.assertEqual(before, after)
        self.assertEqual(decision.attempt_status, "not_attempted")
        self.assertIsNone(decision.actual)
        self.assertEqual(decision.resolved.provider, "provider-a")
        self.assertEqual(decision.resolved.model, "model-a")
        self.assertEqual(decision.resolved.api, "https://api-a.example:443/v1")
        self.assertEqual(decision.requested.reasoning_effort, "high")
        self.assertEqual(decision.resolved.service_tier, "priority")

    def test_execute_reserves_rechecks_and_never_backfills_actual(self):
        report = _not_reported()
        decision = self.execute(
            lambda _spec: routing.AttemptResult(True, 200, "none", report, "session-1"),
        )
        self.assertEqual(decision.outcome, "selected")
        self.assertIs(decision.actual, report)
        self.assertIsNone(decision.actual.provider.value)
        self.assertNotEqual(decision.resolved.provider, decision.actual.provider.value)
        self.assertEqual(decision.session_id, "session-1")
        self.assertEqual(decision.attempts[0].session_id, "session-1")
        run = self.store.get("runs", routing._state_key("execution", "execution-1"))
        self.assertEqual(run["attempts"][0]["session_id"], "session-1")
        breaker = self.store.get("breaker", routing._state_key("bucket", "shared-a"))
        self.assertEqual(breaker["state"], "CLOSED")
        self.assertIsNone(breaker["lease_id"])
        quota = self.store.get("quota", routing._state_key("bucket", "shared-a"))
        self.assertEqual(quota["pool_id"], "primary-a")
        self.assertEqual(quota["status"], "available")
        self.assertIsNone(quota["lease_id"])

    def test_actual_reasoning_and_api_must_match_capability_contract(self):
        bad_reasoning = routing.ActualReport(
            routing.ActualField("provider", "not_reported"),
            routing.ActualField("model", "not_reported"),
            routing.ActualField("api", "not_reported"),
            routing.ActualField("reasoning_effort", "verified", "ultra"),
            routing.ActualField("service_tier", "not_reported"),
        )
        with self.assertRaises(routing.RoutingError):
            routing.execute(
                self.store,
                self.config,
                self.capabilities,
                self.request,
                "bad-actual-reasoning",
                lambda _spec: routing.AttemptResult(True, 200, "none", bad_reasoning),
                now=NOW,
            )
        with self.assertRaises(routing.RoutingError):
            routing.ActualReport(
                routing.ActualField("provider", "not_reported"),
                routing.ActualField("model", "not_reported"),
                routing.ActualField("api", "verified", "https://EXAMPLE.com/v1"),
                routing.ActualField("reasoning_effort", "not_reported"),
                routing.ActualField("service_tier", "not_reported"),
            )
        decomposed_api = "https://e\u0301xample.com:443/v1"
        with self.assertRaises(routing.RoutingError):
            replace(self.config.pools["primary-a"], api=decomposed_api)
        with self.assertRaises(routing.RoutingError):
            replace(
                self.capabilities.checks["primary-a"].evidence,
                api=decomposed_api,
            )
        with self.assertRaises(routing.RoutingError):
            routing.ActualReport(
                routing.ActualField("provider", "not_reported"),
                routing.ActualField("model", "not_reported"),
                routing.ActualField("api", "verified", decomposed_api),
                routing.ActualField("reasoning_effort", "not_reported"),
                routing.ActualField("service_tier", "not_reported"),
            )
        with self.assertRaises(routing.RoutingError):
            replace(self.config.pools["primary-a"], api="https://\ud800:443/v1")

    def test_verified_actual_mismatch_is_persisted_and_never_selected(self):
        pool = self.config.pools["primary-a"]
        widened_evidence = routing.CapabilityEvidence.from_observation(
            pool,
            operating_system=routing.CURRENT_OPERATING_SYSTEM,
            site_key=self.namespace.site_key,
            allowed_reasoning_efforts=(pool.reasoning_effort, "medium"),
            allowed_service_tiers=(pool.service_tier, "standard"),
            observed_at="2026-09-14T00:00:00Z",
            source="evidence/widened-actual.json",
            observation={"probe": "ok"},
        )
        checks = dict(self.capabilities.checks)
        checks[pool.pool_id] = routing.CapabilityCheck("verified", widened_evidence)
        capabilities = routing.RoutingCapabilityMatrix(
            routing.CURRENT_OPERATING_SYSTEM,
            self.namespace.site_key,
            checks,
            self.capabilities.host_capabilities,
        )
        mismatches = {
            "provider": "provider-b",
            "model": "model-b",
            "api": "https://api-b.example:443/v1",
            "reasoning_effort": "medium",
            "service_tier": "standard",
        }
        for field_name, mismatch in mismatches.items():
            with self.subTest(field=field_name):
                root = self.root / f"actual-mismatch-{field_name}"
                root.mkdir()
                with state.StateStore.create(root, self.namespace) as store:
                    fields = {
                        "provider": routing.ActualField("provider", "not_reported"),
                        "model": routing.ActualField("model", "not_reported"),
                        "api": routing.ActualField("api", "not_reported"),
                        "reasoning_effort": routing.ActualField(
                            "reasoning_effort", "not_reported"
                        ),
                        "service_tier": routing.ActualField(
                            "service_tier", "not_reported"
                        ),
                    }
                    fields[field_name] = routing.ActualField(
                        field_name, "verified", mismatch
                    )
                    report = routing.ActualReport(**fields)
                    with self.assertRaisesRegex(
                        routing.RoutingError, "^provider routing failed$"
                    ):
                        routing.execute(
                            store,
                            self.config,
                            capabilities,
                            self.request,
                            f"mismatch-{field_name}",
                            lambda _spec, report=report: routing.AttemptResult(
                                True, 200, "none", report, "mismatch-session"
                            ),
                            now=NOW,
                        )
                    run = store.get(
                        "runs",
                        routing._state_key("execution", f"mismatch-{field_name}"),
                    )
                    self.assertEqual(run["outcome"], "actual_mismatch")
                    self.assertEqual(
                        run["attempts"][0]["status"], "failed_actual_mismatch"
                    )
                    self.assertEqual(
                        run["attempts"][0]["actual"][field_name]["value"], mismatch
                    )
                    self.assertEqual(
                        run["attempts"][0]["session_id"], "mismatch-session"
                    )
                    self.assertFalse(run["attempts"][0]["success"])
                    self.assertEqual(
                        run["attempts"][0]["error_kind"], "actual_mismatch"
                    )
                    self.assertIsNone(
                        store.get("cursor", routing._state_key("cursor", "primary"))
                    )
                    self.assertEqual(
                        store.get("breaker", routing._state_key("bucket", "shared-a"))[
                            "state"
                        ],
                        "CLOSED",
                    )

    def test_all_api_boundaries_reject_invalid_dns_and_ipv6_zone_hosts(self):
        long_host = ".".join(("a" * 63,) * 4 + ("example",))
        invalid_apis = (
            "https://xn--a.example:443/v1",
            f"https://{long_host}:443/v1",
            "https://[fe80::1%eth0]:443/v1",
            "https://[fe80::1%25eth0]:443/v1",
        )
        evidence = self.capabilities.checks["primary-a"].evidence
        for invalid_api in invalid_apis:
            with self.subTest(api=invalid_api):
                data = _config_data()
                data["pools"][0]["api"] = invalid_api
                with self.assertRaises(routing.RoutingError):
                    routing.load_config(json.dumps(data))
                with self.assertRaises(routing.RoutingError):
                    replace(self.config.pools["primary-a"], api=invalid_api)
                with self.assertRaises(routing.RoutingError):
                    replace(evidence, api=invalid_api)
                with self.assertRaises(routing.RoutingError):
                    routing.ActualReport(
                        routing.ActualField("provider", "not_reported"),
                        routing.ActualField("model", "not_reported"),
                        routing.ActualField("api", "verified", invalid_api),
                        routing.ActualField("reasoning_effort", "not_reported"),
                        routing.ActualField("service_tier", "not_reported"),
                    )

    def test_callback_is_outside_transaction_and_all_attempts_are_in_runs(self):
        seen = []

        def attempt(spec):
            self.assertFalse(self.store._connection.in_transaction)
            seen.append(spec.pool_id)
            if len(seen) == 1:
                return routing.AttemptResult(False, 503, "other", _not_reported())
            return routing.AttemptResult(True, 200, "none", _not_reported())

        decision = routing.execute(
            self.store,
            self.config,
            self.capabilities,
            self.request,
            "multi-attempt",
            attempt,
            now=NOW,
        )
        self.assertEqual(len(decision.attempts), 2)
        run = self.store.get("runs", routing._state_key("execution", "multi-attempt"))
        self.assertEqual(
            [entry["status"] for entry in run["attempts"]], ["finalized"] * 2
        )
        self.assertEqual(
            set(run["attempts"][0]["resolved"]),
            {
                "pool_id",
                "provider",
                "model",
                "api",
                "reasoning_effort",
                "service_tier",
            },
        )
        self.assertEqual(
            run["attempts"][0]["actual"]["provider"]["status"],
            "not_reported",
        )

    def test_callback_crash_leaves_lease_and_finalize_uses_lease_cas(self):
        def crash(_spec):
            raise RuntimeError("sensitive callback failure")

        with self.assertRaisesRegex(routing.RoutingError, "^provider routing failed$"):
            routing.execute(
                self.store,
                self.config,
                self.capabilities,
                self.request,
                "crashed-attempt",
                crash,
                now=NOW,
            )
        leased = self.store.get("breaker", routing._state_key("bucket", "shared-a"))
        self.assertIsNotNone(leased["lease_id"])
        run = self.store.get("runs", routing._state_key("execution", "crashed-attempt"))
        self.assertEqual(run["attempts"][-1]["status"], "reserved")

        same = state.StateStore.open(self.root, self.namespace)
        self.addCleanup(same.close)

        def tamper_same(spec):
            with same.transaction() as transaction:
                key = routing._state_key("bucket", spec.quota_bucket_id)
                transaction.put(
                    "breaker",
                    key,
                    {**transaction.get("breaker", key), "lease_id": "f" * 32},
                )
            return routing.AttemptResult(True, 200, "none", _not_reported())

        with self.assertRaises(routing.RoutingError):
            routing.execute(
                self.store,
                self.config,
                self.capabilities,
                self.request,
                "cas-tamper",
                tamper_same,
                now=NOW,
            )

    def test_structured_429_opens_shared_bucket_and_unstructured_does_not(self):
        seen = []

        def structured(spec):
            seen.append(spec.pool_id)
            if spec.pool_id == "primary-a":
                return routing.AttemptResult(False, 429, "rate_limit", _not_reported())
            return routing.AttemptResult(True, 200, "none", _not_reported())

        decision = self.execute(structured)
        self.assertEqual(seen, ["primary-a", "secondary-a"])
        self.assertEqual(decision.resolved.pool_id, "secondary-a")
        opened = self.store.get("breaker", routing._state_key("bucket", "shared-a"))
        self.assertEqual(opened["state"], "OPEN")

        other_root = self.root / "other"
        other_root.mkdir()
        with state.StateStore.create(other_root, self.namespace) as other:
            self.execute(
                lambda _spec: routing.AttemptResult(
                    False, 429, "other", _not_reported()
                ),
                store=other,
            )
            closed = other.get("breaker", routing._state_key("bucket", "shared-a"))
            self.assertEqual(closed["state"], "CLOSED")

    def test_callback_completion_time_starts_cooldown_and_next_half_open_lease(self):
        clock_now = [NOW]

        def first_attempt(spec):
            if spec.pool_id == "primary-a":
                clock_now[0] = NOW + timedelta(seconds=120)
                return routing.AttemptResult(
                    False, 429, "rate_limit", _not_reported(), "failed-session"
                )
            return routing.AttemptResult(True, 200, "none", _not_reported())

        decision = routing.execute(
            self.store,
            self.config,
            self.capabilities,
            self.request,
            "delayed-result",
            first_attempt,
            clock=lambda: clock_now[0],
        )
        self.assertEqual(decision.attempts[0].session_id, "failed-session")
        delayed_run = self.store.get(
            "runs", routing._state_key("execution", "delayed-result")
        )
        self.assertEqual(delayed_run["attempts"][0]["session_id"], "failed-session")
        opened = self.store.get("breaker", routing._state_key("bucket", "shared-a"))
        self.assertEqual(
            opened["reopen_at"],
            int((NOW + timedelta(seconds=180)).timestamp()),
        )
        immediate = routing.dry_run(
            self.store,
            self.config,
            self.capabilities,
            self.request,
            now=clock_now[0],
        )
        self.assertEqual(immediate.resolved.pool_id, "secondary-a")

        clock_now[0] = NOW + timedelta(seconds=181)
        observed_lease = []

        def after_cooldown(_spec):
            observed_lease.append(
                self.store.get("breaker", routing._state_key("bucket", "shared-a"))
            )
            return routing.AttemptResult(True, 200, "none", _not_reported())

        routing.execute(
            self.store,
            self.config,
            self.capabilities,
            self.request,
            "after-cooldown",
            after_cooldown,
            clock=lambda: clock_now[0],
        )
        self.assertEqual(observed_lease[0]["state"], "HALF_OPEN")
        self.assertGreater(
            observed_lease[0]["lease_until"], observed_lease[0]["reopen_at"]
        )
        self.assertEqual(
            observed_lease[0]["lease_until"],
            int((NOW + timedelta(seconds=211)).timestamp()),
        )

    def test_clock_rollback_cannot_finalize_or_expire_reserved_lease_early(self):
        times = iter((NOW, NOW + timedelta(seconds=120), NOW))
        called = []

        def completed(_spec):
            called.append(True)
            return routing.AttemptResult(
                False, 429, "rate_limit", _not_reported(), "rollback-session"
            )

        with self.assertRaisesRegex(routing.RoutingError, "^provider routing failed$"):
            routing.execute(
                self.store,
                self.config,
                self.capabilities,
                self.request,
                "clock-rollback",
                completed,
                clock=lambda: next(times),
            )
        self.assertEqual(called, [True])
        breaker = self.store.get("breaker", routing._state_key("bucket", "shared-a"))
        self.assertEqual(breaker["state"], "CLOSED")
        self.assertEqual(
            breaker["lease_until"],
            int((NOW + timedelta(seconds=150)).timestamp()),
        )
        self.assertIsNotNone(breaker["lease_id"])
        run = self.store.get("runs", routing._state_key("execution", "clock-rollback"))
        self.assertEqual(run["attempts"][0]["status"], "reserved")
        self.assertIsNone(run["attempts"][0]["session_id"])

    def test_all_open_or_duplicate_buckets_reports_all_pools_bad(self):
        config = _config()
        open_value = {
            "schema": routing.STATE_SCHEMA,
            "state": "OPEN",
            "reopen_at": int(NOW.timestamp()) + 60,
            "lease_id": None,
            "lease_until": 0,
        }
        with self.store.transaction() as transaction:
            transaction.put(
                "breaker", routing._state_key("bucket", "shared-a"), open_value
            )
            transaction.put(
                "breaker", routing._state_key("bucket", "secondary-a"), open_value
            )
        decision = self.execute(
            lambda _spec: self.fail("open pool must not be attempted"),
            config=config,
        )
        self.assertEqual(decision.outcome, "all_pools_bad")
        self.assertEqual(decision.attempt_status, "not_attempted")

    def test_closed_bucket_with_active_lease_is_not_attempted(self):
        with self.store.transaction() as transaction:
            transaction.put(
                "breaker",
                routing._state_key("bucket", "shared-a"),
                {
                    "schema": routing.STATE_SCHEMA,
                    "state": "CLOSED",
                    "reopen_at": 0,
                    "lease_id": "a" * 32,
                    "lease_until": int(NOW.timestamp()) + 30,
                },
            )
        decision = routing.dry_run(
            self.store,
            self.config,
            self.capabilities,
            self.request,
            now=NOW,
        )
        self.assertEqual(decision.resolved.pool_id, "secondary-a")

    def test_corrupt_cursor_and_noncanonical_breakers_fail_closed(self):
        for cursor in (-1, "0", True):
            with self.subTest(cursor=cursor):
                with self.store.transaction() as transaction:
                    transaction.put(
                        "cursor", routing._state_key("cursor", "primary"), cursor
                    )
                with self.assertRaises(routing.RoutingError):
                    routing.dry_run(
                        self.store,
                        self.config,
                        self.capabilities,
                        self.request,
                        now=NOW,
                    )
        invalid = (
            {"state": "CLOSED", "reopen_at": 1, "lease_id": None, "lease_until": 0},
            {"state": "OPEN", "reopen_at": 1, "lease_id": "a" * 32, "lease_until": 2},
            {"state": "HALF_OPEN", "reopen_at": 1, "lease_id": None, "lease_until": 0},
            {
                "state": "HALF_OPEN",
                "reopen_at": 2,
                "lease_id": "a" * 32,
                "lease_until": 2,
            },
            {
                "state": "HALF_OPEN",
                "reopen_at": 3,
                "lease_id": "a" * 32,
                "lease_until": 2,
            },
        )
        for value in invalid:
            with self.subTest(state=value["state"]):
                with self.store.transaction() as transaction:
                    transaction.put(
                        "cursor", routing._state_key("cursor", "primary"), 0
                    )
                    transaction.put(
                        "breaker",
                        routing._state_key("bucket", "shared-a"),
                        {"schema": routing.STATE_SCHEMA, **value},
                    )
                with self.assertRaises(routing.RoutingError):
                    routing.dry_run(
                        self.store,
                        self.config,
                        self.capabilities,
                        self.request,
                        now=NOW,
                    )

    def test_breaker_concurrency_allows_one_shared_bucket_attempt(self):
        with self.store.transaction() as transaction:
            transaction.put(
                "breaker",
                routing._state_key("bucket", "shared-a"),
                {
                    "schema": routing.STATE_SCHEMA,
                    "state": "OPEN",
                    "reopen_at": int(NOW.timestamp()) - 1,
                    "lease_id": None,
                    "lease_until": 0,
                },
            )
        count = 0
        count_lock = threading.Lock()
        barrier = threading.Barrier(2)
        outcomes = []

        def worker():
            nonlocal count
            with state.StateStore.open(self.root, self.namespace) as store:
                barrier.wait(5)

                def attempt(_spec):
                    nonlocal count
                    with count_lock:
                        count += 1
                    time.sleep(0.05)
                    return routing.AttemptResult(
                        False, 429, "rate_limit", _not_reported()
                    )

                outcomes.append(
                    routing.execute(
                        store,
                        self.config,
                        self.capabilities,
                        self.request,
                        f"thread-{threading.get_ident()}",
                        attempt,
                        now=NOW,
                    )
                )

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
            self.assertFalse(thread.is_alive())
        self.assertEqual(count, 2)
        self.assertEqual(
            sum("primary-a" in result.attempted_pools for result in outcomes), 1
        )
        self.assertEqual(
            sum("secondary-a" in result.attempted_pools for result in outcomes), 1
        )

    def test_resume_requires_managed_exact_binding_and_authoritative_precheck(self):
        config = _config()
        routing.record_managed_binding(
            self.store,
            config,
            _capabilities(config, self.namespace),
            binding_id="run-1",
            pool_id="primary-a",
            session_scope="repo-main",
            session_id="session-1",
            actual=_verified(config.pools["primary-a"]),
            now=NOW,
        )
        resumed = routing.resolve_resume(
            self.store,
            config,
            _capabilities(config, self.namespace),
            binding_id="run-1",
            target_pool_id="primary-a",
            session_scope="repo-main",
            authoritative_precheck=lambda binding: binding["session_id"] == "session-1",
            now=NOW,
        )
        self.assertTrue(resumed.resume)
        self.assertEqual(resumed.session_id, "session-1")
        with self.assertRaises(routing.RoutingError):
            routing.record_managed_binding(
                self.store,
                config,
                _capabilities(config, self.namespace),
                binding_id="run-1",
                pool_id="primary-a",
                session_scope="repo-main",
                session_id="replacement",
                actual=_verified(config.pools["primary-a"]),
                now=NOW,
            )

        successor = routing.resolve_resume(
            self.store,
            config,
            _capabilities(config, self.namespace),
            binding_id="run-1",
            target_pool_id="secondary-a",
            session_scope="repo-other",
            authoritative_precheck=lambda _binding: True,
            successor_binding_id="run-2",
            now=NOW,
        )
        self.assertFalse(successor.resume)
        self.assertEqual(successor.linked_predecessor, "run-1")
        linked = self.store.get("runs", routing._state_key("binding", "run-2"))
        self.assertEqual(linked["resolved"]["provider"], "provider-c")
        self.assertIsNone(linked["session_id"])
        actual = _verified(config.pools["secondary-a"])
        with self.assertRaises(routing.RoutingError):
            routing.attach_successor_session(
                self.store,
                config,
                _capabilities(config, self.namespace),
                binding_id="run-2",
                predecessor_binding_id="wrong-predecessor",
                session_id="session-2",
                actual=actual,
                authoritative_precheck=lambda _metadata: True,
                now=NOW,
            )
        with self.assertRaises(routing.RoutingError):
            routing.attach_successor_session(
                self.store,
                config,
                _capabilities(config, self.namespace),
                binding_id="run-2",
                predecessor_binding_id="run-1",
                session_id="session-2",
                actual=_verified(config.pools["primary-a"]),
                authoritative_precheck=lambda _metadata: True,
                now=NOW,
            )
        observed_session_ids = []
        with self.assertRaises(routing.RoutingError):
            routing.attach_successor_session(
                self.store,
                config,
                _capabilities(config, self.namespace),
                binding_id="run-2",
                predecessor_binding_id="run-1",
                session_id="substitute-session",
                actual=actual,
                authoritative_precheck=lambda metadata: (
                    observed_session_ids.append(metadata["proposed_session_id"])
                    or metadata["proposed_session_id"] == "session-2"
                ),
                now=NOW,
            )
        self.assertEqual(observed_session_ids, ["substitute-session"])
        pending = self.store.get("runs", routing._state_key("binding", "run-2"))
        self.assertIsNone(pending["session_id"])
        routing.attach_successor_session(
            self.store,
            config,
            _capabilities(config, self.namespace),
            binding_id="run-2",
            predecessor_binding_id="run-1",
            session_id="session-2",
            actual=actual,
            authoritative_precheck=lambda metadata: (
                metadata["predecessor"]["session_id"] == "session-1"
                and metadata["successor"]["resolved"]["pool_id"] == "secondary-a"
                and metadata["actual"]["api"]["value"] == "https://api-c.example:443/v2"
                and metadata["proposed_session_id"] == "session-2"
            ),
            now=NOW,
        )
        attached = self.store.get("runs", routing._state_key("binding", "run-2"))
        self.assertEqual(attached["session_id"], "session-2")
        with self.assertRaises(routing.RoutingError):
            routing.attach_successor_session(
                self.store,
                config,
                _capabilities(config, self.namespace),
                binding_id="run-2",
                predecessor_binding_id="run-1",
                session_id="session-replaced",
                actual=actual,
                authoritative_precheck=lambda _metadata: True,
                now=NOW,
            )

    def test_each_resume_binding_change_or_failed_precheck_creates_successor(self):
        base = _config_data()
        config = routing.load_config(json.dumps(base))
        routing.record_managed_binding(
            self.store,
            config,
            _capabilities(config, self.namespace),
            binding_id="run-base",
            pool_id="primary-a",
            session_scope="repo-main",
            session_id="session-1",
            actual=_verified(config.pools["primary-a"]),
            now=NOW,
        )
        changes = (
            ("provider", "provider-changed", "repo-main"),
            ("model", "model-changed", "repo-main"),
            ("api", "https://changed.example/v1", "repo-main"),
            (None, None, "repo-changed"),
        )
        for index, (field, value, scope) in enumerate(changes):
            with self.subTest(field=field or "scope"):
                changed = _config_data()
                if field is not None:
                    changed["pools"][0][field] = value
                changed_config = routing.load_config(json.dumps(changed))
                successor_id = f"successor-{index}"
                decision = routing.resolve_resume(
                    self.store,
                    changed_config,
                    _capabilities(changed_config, self.namespace),
                    binding_id="run-base",
                    target_pool_id="primary-a",
                    session_scope=scope,
                    authoritative_precheck=lambda _binding: True,
                    successor_binding_id=successor_id,
                    now=NOW,
                )
                self.assertFalse(decision.resume)
                self.assertEqual(decision.binding_id, successor_id)

        failed = routing.resolve_resume(
            self.store,
            config,
            _capabilities(config, self.namespace),
            binding_id="run-base",
            target_pool_id="primary-a",
            session_scope="repo-main",
            authoritative_precheck=lambda _binding: False,
            successor_binding_id="precheck-failed",
            now=NOW,
        )
        self.assertFalse(failed.resume)
        self.assertEqual(failed.binding_id, "precheck-failed")

    def test_interactive_resume_mismatch_writes_nothing(self):
        config = _config()
        routing.record_managed_binding(
            self.store,
            config,
            _capabilities(config, self.namespace),
            binding_id="run-1",
            pool_id="primary-a",
            session_scope="repo-main",
            session_id="session-1",
            actual=_verified(config.pools["primary-a"]),
            now=NOW,
        )
        before = self.store._connection.total_changes
        decision = routing.resolve_resume(
            self.store,
            config,
            _capabilities(config, self.namespace),
            binding_id="run-1",
            target_pool_id="secondary-a",
            session_scope="repo-other",
            authoritative_precheck=lambda _binding: True,
            successor_binding_id="unused",
            interactive=True,
            now=NOW,
        )
        self.assertFalse(decision.resume)
        self.assertIsNone(decision.binding_id)
        self.assertEqual(self.store._connection.total_changes, before)
        self.assertIsNone(
            self.store.get("runs", routing._state_key("binding", "unused"))
        )

    def test_argv_injection_payload_is_passed_as_data_without_execution(self):
        marker = self.root / "must-not-exist"
        payload = f"$(New-Item '{marker}') ; & calc.exe"
        config = _config(["client", "--prompt", payload])
        observed = []

        def attempt(spec):
            observed.append(spec.argv)
            return routing.AttemptResult(True, 200, "none", _not_reported())

        self.execute(attempt, config=config)
        self.assertEqual(observed[0][2], payload)
        self.assertFalse(marker.exists())

    def test_invalid_actual_and_secret_input_use_fixed_error(self):
        with self.assertRaisesRegex(routing.RoutingError, "^provider routing failed$"):
            routing.ActualField("provider", "verified", None)
        secret = "https://user:top-secret@example.com/v1"
        data = _config_data()
        data["pools"][0]["api"] = secret
        try:
            routing.load_config(json.dumps(data))
        except routing.RoutingError as error:
            self.assertEqual(str(error), routing.ROUTING_ERROR)
            self.assertNotIn("top-secret", str(error))
        else:
            self.fail("credential API was accepted")


if __name__ == "__main__":
    unittest.main()
