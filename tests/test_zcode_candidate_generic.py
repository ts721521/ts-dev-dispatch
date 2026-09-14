from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).parents[1]
OVERLAY = ROOT / "platforms/zcode/overlays/0.2.0-dev.0/generic"
GENERATED = ROOT / "platforms/zcode/mb-dispatch-any/candidates/0.2.0-dev.0/candidate"
NOW = datetime(2026, 9, 14, tzinfo=timezone.utc)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def routing_data():
    def pool(pool_id, lane, bucket, model, effort):
        return {
            "pool_id": pool_id,
            "lane": lane,
            "quota_bucket_id": bucket,
            "provider": "provider",
            "model": model,
            "api": "https://api.example/v1",
            "reasoning_effort": effort,
            "service_tier": "priority",
            "argv": ["client"],
        }

    return {
        "schema": "mb-dispatch-provider-routing-v1",
        "platform": "zcode",
        "pools": [
            pool("strong-a", "strong", "shared", "model-a", "high"),
            pool("strong-b", "strong", "shared", "model-b", "high"),
            pool("flash-a", "flash", "flash", "model-c", "low"),
        ],
        "lanes": {"strong": ["strong-a", "strong-b"], "flash": ["flash-a"]},
        "transitions": {"strong": "flash"},
        "max_attempts": 3,
        "cooldown_seconds": 60,
        "lease_seconds": 30,
    }


class GenericOverlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_core_modules = {
            name: module
            for name, module in sys.modules.items()
            if name == "mb_dispatch_core" or name.startswith("mb_dispatch_core.")
        }
        for name in cls.original_core_modules:
            sys.modules.pop(name, None)
        source_root = ROOT / "src"
        sys.path.insert(0, str(source_root))
        try:
            from mb_dispatch_core import identity as preloaded_identity
            from mb_dispatch_core import provider_routing as preloaded_routing
            from mb_dispatch_core import state as preloaded_state

            cls.preloaded_source_modules = (
                preloaded_identity,
                preloaded_routing,
                preloaded_state,
            )
            for module in cls.preloaded_source_modules:
                self_path = Path(module.__file__).resolve()
                assert self_path.is_relative_to(source_root.resolve())
        finally:
            sys.path.remove(str(source_root))
        for name in tuple(sys.modules):
            if name == "mb_dispatch_core" or name.startswith("mb_dispatch_core."):
                sys.modules.pop(name, None)
        cls.temp = tempfile.TemporaryDirectory()
        cls.candidate = Path(cls.temp.name) / "candidate"
        shutil.copytree(GENERATED, cls.candidate)
        manifest = json.loads((OVERLAY / "overlay-manifest.json").read_text("utf-8"))
        for relative, metadata in manifest["business_overlay_files"].items():
            source = OVERLAY / relative
            raw = source.read_bytes()
            assert hashlib.sha256(raw).hexdigest() == metadata["sha256"]
            target = cls.candidate / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        inventory = {
            path.relative_to(cls.candidate).as_posix(): hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
            for path in cls.candidate.rglob("*")
            if path.is_file() and "__pycache__" not in path.parts
        }
        cls.bound_manifest = cls.candidate / "test-candidate-manifest.json"
        cls.bound_manifest.write_text(
            json.dumps(inventory, sort_keys=True, separators=(",", ":")),
            encoding="utf-8",
        )
        cls.scripts = cls.candidate / "payload/mb-dispatch/scripts"
        sys.path.insert(0, str(cls.scripts))
        from mb_dispatch_core import identity, provider_routing, state

        cls.identity, cls.routing, cls.state = identity, provider_routing, state
        vendor_root = (cls.scripts / "mb_dispatch_core").resolve()
        cls.vendor_core_modules = {
            name: module
            for name, module in sys.modules.items()
            if name == "mb_dispatch_core" or name.startswith("mb_dispatch_core.")
        }
        for module in cls.vendor_core_modules.values():
            if getattr(module, "__file__", None) is not None:
                assert Path(module.__file__).resolve().is_relative_to(vendor_root)
        names = (
            "appserver",
            "corpus_auto_merge",
            "dispatch_mode",
            "gc",
            "hud",
            "huddata",
            "patrol",
            "precheck",
            "quota_state",
            "rebuild_runs",
            "spawn",
        )
        cls.modules = {
            name: load(f"generic_{name}", cls.scripts / f"{name}.py") for name in names
        }
        cls.adapt = load("generic_adapt", cls.candidate / "payload/adapt.py")
        cls.router = load("generic_anyinit", cls.candidate / "router-source/anyinit.py")

    @classmethod
    def tearDownClass(cls):
        sys.path.remove(str(cls.scripts))
        for name in tuple(sys.modules):
            if name == "mb_dispatch_core" or name.startswith("mb_dispatch_core."):
                sys.modules.pop(name, None)
        sys.modules.update(cls.original_core_modules)
        cls.temp.cleanup()

    def namespace(self):
        site = self.identity.parse_site_identity(
            "https://example.com/owner/repo", platform="zcode"
        )
        return self.identity.derive_consumer_namespaces(site, "state-v1")["state"]

    def host_matrix(self, status="verified"):
        os_name = self.routing.CURRENT_OPERATING_SYSTEM
        checks = {}
        for capability in self.identity.OS_REQUIRED_CAPABILITIES[os_name]:
            evidence = None
            if status == "verified":
                evidence = self.identity.CapabilityEvidence.from_observation(
                    capability=capability,
                    operating_system=os_name,
                    basis="behavior",
                    kind="probe",
                    observation={"ok": True},
                    observed_at="2026-09-14T00:00:00Z",
                    source=f"evidence/{capability}.json",
                )
            checks[capability] = self.identity.CapabilityCheck(status, evidence)
        return self.identity.CapabilityMatrix(os_name, checks)

    def routing_matrix(self, config, namespace, status="verified"):
        checks = {}
        for pool_id, pool in config.pools.items():
            evidence = None
            if status == "verified":
                evidence = self.routing.CapabilityEvidence.from_observation(
                    pool,
                    operating_system=self.routing.CURRENT_OPERATING_SYSTEM,
                    site_key=namespace.site_key,
                    allowed_reasoning_efforts=(pool.reasoning_effort,),
                    allowed_service_tiers=(pool.service_tier,),
                    observed_at="2026-09-14T00:00:00Z",
                    source=f"evidence/{pool_id}.json",
                    observation={"ok": True},
                )
            checks[pool_id] = self.routing.CapabilityCheck(status, evidence)
        return self.routing.RoutingCapabilityMatrix(
            self.routing.CURRENT_OPERATING_SYSTEM,
            namespace.site_key,
            checks,
            self.host_matrix(),
        )

    def request(self, config, lane="strong"):
        pool = config.pools[config.lanes[lane][0]]
        return self.routing.RouteRequest(
            lane,
            pool.provider,
            pool.model,
            pool.api,
            pool.reasoning_effort,
            pool.service_tier,
        )

    def actual_data(self, spec):
        return {
            name: {"status": "verified", "value": getattr(spec, name)}
            for name in self.modules["appserver"].FIELDS
        }

    def runner_response(
        self,
        spec,
        *,
        success=True,
        status_code=200,
        error_kind="none",
        actual=None,
        session_id="session-1",
    ):
        return {
            "success": success,
            "status_code": status_code,
            "error_kind": error_kind,
            "actual": self.actual_data(spec) if actual is None else actual,
            "session_id": session_id,
        }

    def test_fresh_candidate_is_manifest_bound_and_discovery_unique(self):
        source_root = (ROOT / "src/mb_dispatch_core").resolve()
        vendor_root = (self.scripts / "mb_dispatch_core").resolve()
        self.assertTrue(
            all(
                Path(module.__file__).resolve().is_relative_to(source_root)
                for module in self.preloaded_source_modules
            )
        )
        self.assertTrue(
            all(
                module.__file__ is None
                or Path(module.__file__).resolve().is_relative_to(vendor_root)
                for module in self.vendor_core_modules.values()
            )
        )
        files = json.loads(self.bound_manifest.read_text("utf-8"))
        for relative, digest in files.items():
            self.assertEqual(
                hashlib.sha256((self.candidate / relative).read_bytes()).hexdigest(),
                digest,
            )
        skills = [
            path.relative_to(self.candidate).as_posix()
            for path in self.candidate.rglob("SKILL.md")
        ]
        self.assertEqual(skills, ["scan-root/mb-dispatch-any/SKILL.md"])
        self.assertTrue(
            (self.candidate / "payload/mb-dispatch/SKILL.template.md").is_file()
        )

    def test_adapt_delegates_strict_core_and_roundtrips(self):
        raw = json.dumps(routing_data(), ensure_ascii=False).encode()
        result = self.adapt.adapt(raw)
        self.routing.load_config(result)
        bad = []
        for mutate in (
            lambda data: data.update(transitions={}),
            lambda data: data.update(max_attempts=True),
            lambda data: data.update(max_attempts=2**60),
            lambda data: data["pools"][0].update(pool_id="../id"),
            lambda data: data["pools"][0].update(
                api="https://user:password@api.example/v1"
            ),
            lambda data: data["pools"][0].update(argv=["bad\x00value"]),
            lambda data: data["pools"][0].update(argv=["bad\x7fvalue"]),
        ):
            data = routing_data()
            mutate(data)
            bad.append(json.dumps(data).encode())
        bad.extend((b'{"schema":1,"schema":1}', b"x" * (256 * 1024 + 1)))
        for invalid in bad:
            with (
                self.subTest(invalid=invalid[:20]),
                self.assertRaisesRegex(
                    self.adapt.AdaptError, "^generic adaptation failed$"
                ),
            ):
                self.adapt.adapt(invalid)

    def test_spawn_real_dry_run_and_execute_preserve_worktree(self):
        config = self.modules["spawn"].load_config(
            self.adapt.adapt(json.dumps(routing_data()).encode())
        )
        namespace = self.namespace()
        capabilities = self.routing_matrix(config, namespace)
        with (
            tempfile.TemporaryDirectory() as temporary,
            self.state.StateStore.create(Path(temporary), namespace) as store,
        ):
            request = self.request(config)
            spec = self.routing.dry_run(
                store, config, capabilities, request, now=NOW
            ).resolved
            callback = self.modules["appserver"].attempt_callback(
                spec,
                config,
                capabilities,
                capabilities.host_capabilities,
                lambda candidate: self.runner_response(candidate),
                site_key=namespace.site_key,
                now=NOW,
            )
            with mock.patch.object(
                store, "transaction", side_effect=AssertionError("dry write")
            ):
                dry = self.modules["spawn"].route(
                    config,
                    capabilities,
                    request,
                    store=store,
                    run_id="run-dry",
                    attempt=callback,
                    worktree="t7-work",
                    dry_run=True,
                    now=NOW,
                )
            self.assertEqual(
                (dry.decision.attempt_status, dry.worktree),
                ("not_attempted", "t7-work"),
            )
            done = self.modules["spawn"].route(
                config,
                capabilities,
                request,
                store=store,
                run_id="run-1",
                attempt=callback,
                worktree="t7-work",
                now=NOW,
            )
            self.assertEqual(done.decision.actual.model.value, spec.model)
            self.assertEqual(done.decision.attempted_pools, (spec.pool_id,))

    def test_appserver_capability_actual_resume_and_time_validation(self):
        config = self.routing.load_config(
            self.adapt.adapt(json.dumps(routing_data()).encode())
        )
        namespace = self.namespace()
        good = self.routing_matrix(config, namespace)
        unknown = self.routing_matrix(config, namespace, "unknown")
        pool = config.pools["strong-a"]
        spec = self.routing.AttemptSpec(
            pool.pool_id,
            pool.lane,
            pool.quota_bucket_id,
            pool.provider,
            pool.model,
            pool.api,
            pool.reasoning_effort,
            pool.service_tier,
            pool.argv,
        )
        called = []
        blocked = self.modules["appserver"].attempt_callback(
            spec,
            config,
            unknown,
            unknown.host_capabilities,
            lambda candidate: called.append(candidate),
            site_key=namespace.site_key,
            now=NOW,
        )
        with self.assertRaises(RuntimeError):
            blocked(spec)
        self.assertEqual(called, [])
        stale_calls = []
        stale = self.modules["appserver"].attempt_callback(
            spec,
            config,
            good,
            good.host_capabilities,
            lambda candidate: stale_calls.append(candidate),
            site_key=namespace.site_key,
            now=datetime(2027, 1, 1, tzinfo=timezone.utc),
        )
        with self.assertRaises(RuntimeError):
            stale(spec)
        self.assertEqual(stale_calls, [])
        with self.assertRaises(RuntimeError):
            self.modules["appserver"].attempt_callback(
                spec,
                config,
                good,
                self.host_matrix("unknown"),
                lambda candidate: self.runner_response(candidate),
                site_key=namespace.site_key,
                now=NOW,
            )
        callback = self.modules["appserver"].attempt_callback(
            spec,
            config,
            good,
            good.host_capabilities,
            lambda candidate: self.runner_response(candidate),
            site_key=namespace.site_key,
            now=NOW,
        )
        self.assertTrue(callback(spec).success)
        rate_limited = self.modules["appserver"].attempt_callback(
            spec,
            config,
            good,
            good.host_capabilities,
            lambda candidate: self.runner_response(
                candidate,
                success=False,
                status_code=429,
                error_kind="rate_limit",
                session_id=None,
            ),
            site_key=namespace.site_key,
            now=NOW,
        )(spec)
        self.assertTrue(rate_limited.is_structured_429)
        missing = self.modules["appserver"].attempt_callback(
            spec,
            config,
            good,
            good.host_capabilities,
            lambda _candidate: self.runner_response(spec, actual={}),
            site_key=namespace.site_key,
            now=NOW,
        )(spec)
        self.assertEqual(missing.actual.model.status, "not_reported")
        failed = self.modules["appserver"].attempt_callback(
            spec,
            config,
            good,
            good.host_capabilities,
            lambda candidate: self.runner_response(
                candidate,
                success=False,
                status_code=None,
                error_kind="other",
                session_id=None,
            ),
            site_key=namespace.site_key,
            now=NOW,
        )(spec)
        self.assertEqual((failed.success, failed.error_kind), (False, "other"))
        wrong = self.actual_data(spec)
        wrong["model"] = {"status": "verified", "value": "wrong-model"}
        wrong_callback = self.modules["appserver"].attempt_callback(
            spec,
            config,
            good,
            good.host_capabilities,
            lambda _candidate: self.runner_response(spec, actual=wrong),
            site_key=namespace.site_key,
            now=NOW,
        )
        with self.assertRaises(RuntimeError):
            wrong_callback(spec)
        actual = self.modules["appserver"].actual_report(self.actual_data(spec))
        with (
            tempfile.TemporaryDirectory() as temporary,
            self.state.StateStore.create(Path(temporary), namespace) as store,
        ):
            self.routing.record_managed_binding(
                store,
                config,
                good,
                binding_id="binding-1",
                pool_id="strong-a",
                session_scope="scope-1",
                session_id="session-1",
                actual=actual,
                now=NOW,
            )
            decision = self.routing.resolve_resume(
                store,
                config,
                good,
                binding_id="binding-1",
                target_pool_id="strong-a",
                session_scope="scope-1",
                authoritative_precheck=lambda _value: True,
                interactive=True,
                now=NOW,
            )
            self.assertTrue(decision.resume)
            successor = self.routing.resolve_resume(
                store,
                config,
                good,
                binding_id="binding-1",
                target_pool_id="flash-a",
                session_scope="scope-1",
                authoritative_precheck=lambda _value: True,
                successor_binding_id="binding-2",
                now=NOW,
            )
            self.assertEqual(
                (successor.resume, successor.binding_id, successor.linked_predecessor),
                (False, "binding-2", "binding-1"),
            )
            flash = config.pools["flash-a"]
            flash_spec = self.routing.AttemptSpec(
                flash.pool_id,
                flash.lane,
                flash.quota_bucket_id,
                flash.provider,
                flash.model,
                flash.api,
                flash.reasoning_effort,
                flash.service_tier,
                flash.argv,
            )
            self.routing.attach_successor_session(
                store,
                config,
                good,
                binding_id="binding-2",
                predecessor_binding_id="binding-1",
                session_id="session-2",
                actual=self.modules["appserver"].actual_report(
                    self.actual_data(flash_spec)
                ),
                authoritative_precheck=lambda _value: True,
                now=NOW,
            )
        self.assertEqual(
            self.modules["appserver"].classify_turn({"status": "running"}),
            "running",
        )
        self.assertEqual(
            self.modules["appserver"].classify_turn(
                {"status": "completed", "finishedAt": "2026-01-01T00:00:00Z"}
            ),
            "terminal",
        )
        for invalid in (
            {"status": "completed", "finishedAt": "today"},
            {"status": "running", "finishedAt": "2026-01-01T00:00:00Z"},
        ):
            with self.assertRaises(RuntimeError):
                self.modules["appserver"].classify_turn(invalid)

    def test_modes_merge_review_worktree_and_ledger_algorithms(self):
        mode = self.modules["dispatch_mode"]
        self.assertEqual(
            [mode.normalize(value) for value in mode.MODES],
            ["tier", "flash-all", "flash-everything"],
        )
        self.assertEqual(
            mode.mode_at(
                "2026-09-14T12:00:00Z",
                [
                    {"mode": "flash-everything", "since": "2026-09-14T11:00:00Z"},
                    {"mode": "flash-all", "since": "2026-09-14T09:00:00Z"},
                ],
            ),
            "flash-everything",
        )
        merge = self.modules["corpus_auto_merge"]
        plan = merge.plan(
            ["t1-a", "t2-b"],
            {"t1-a": {"status": "approved", "head": "a"}},
            {
                "t1-a": {"clean": True, "head": "a"},
                "t2-b": {"clean": True, "head": "b"},
            },
        )
        self.assertEqual(plan, [{"branch": "t1-a", "head": "a", "action": "merge"}])
        with self.assertRaises(RuntimeError):
            merge.apply(plan)
        rows = self.modules["gc"].assess(
            [
                {
                    "worktree": "t1-a",
                    "terminal": True,
                    "process": "stopped",
                    "clean": True,
                    "merged": True,
                    "age_hours": 48,
                }
            ],
            minimum_age_hours=24,
        )
        self.assertTrue(rows[0]["reclaim"])
        rebuilt = self.modules["rebuild_runs"].collect(
            [{"number": 7, "labels": ["T2"]}],
            ["t7-feature"],
            ["t7-feature"],
            now="2026-09-14T00:00:00Z",
        )
        self.assertEqual(rebuilt["7"]["worktree"], "t7-feature")
        merged = self.modules["rebuild_runs"].merge_existing(
            {"7": {"status": "running"}}, rebuilt
        )
        self.assertEqual(
            merged["7"],
            {
                "branch": "t7-feature",
                "tier": "T2",
                "status": "running",
                "rebuiltAt": "2026-09-14T00:00:00Z",
                "worktree": "t7-feature",
            },
        )
        board = {
            "1": {"status": "done"},
            "2": {"status": "queued", "depends_on": ["1"]},
            "3": {"status": "review"},
        }
        self.assertEqual(self.modules["patrol"].queued_spawnable(board, {}), ["2"])
        self.assertEqual(self.modules["patrol"].review_pending(board), ["3"])
        quota = self.modules["quota_state"]
        self.assertEqual(
            quota.normalize_aliases(
                {"glm": 1, "zai": 1}, {"glm": "shared", "zai": "shared"}
            ),
            {"shared": 1},
        )
        with self.assertRaises(ValueError):
            quota.normalize_aliases(
                {"glm": 1, "zai": 2}, {"glm": "shared", "zai": "shared"}
            )

    def test_hud_release_once_and_real_state_snapshot(self):
        hud = self.modules["hud"]
        self.assertEqual(
            hud.clamp_position((90, 90), (100, 80), (120, 20)), (0.0, 60.0)
        )
        moved = hud.motion(hud.DragState((0.0, 0.0)), (200, -10), (100, 100), (10, 10))
        namespace = self.namespace()
        with (
            tempfile.TemporaryDirectory() as temporary,
            self.state.StateStore.create(Path(temporary), namespace) as store,
        ):
            released = hud.release(moved, store=store)
            hud.release(released, store=store)
            self.assertEqual(
                self.modules["huddata"].read_metrics(store, hud.HUD_POSITION_KEY),
                {"x": "90", "y": "0"},
            )

    def test_business_entrypoints_share_all_eight_state_domains(self):
        config = self.modules["spawn"].load_config(
            self.adapt.adapt(json.dumps(routing_data()).encode())
        )
        namespace = self.namespace()
        capabilities = self.routing_matrix(config, namespace)
        with (
            tempfile.TemporaryDirectory() as temporary,
            self.state.StateStore.create(Path(temporary), namespace) as store,
        ):
            legacy_json_before = set(Path(temporary).rglob("*.json"))
            self.modules["rebuild_runs"].persist(
                {"7": {"status": "rebuilt"}}, store=store
            )
            self.modules["dispatch_mode"].save(store, "flash-all")
            moved = self.modules["hud"].motion(
                self.modules["hud"].DragState((0.0, 0.0)),
                (25, 30),
                (100, 100),
                (10, 10),
            )
            self.modules["hud"].release(moved, store=store)

            class PatrolAdapter:
                def run(self, plan):
                    return {"observed": plan}

            cycle = self.modules["patrol"].run_cycle(
                store,
                "cycle-1",
                {
                    "1": {"status": "done"},
                    "2": {"status": "queued", "depends_on": ["1"]},
                    "3": {"status": "review"},
                },
                {},
                PatrolAdapter(),
            )
            self.assertEqual(cycle["observed"], {"spawn": ["2"], "review": ["3"]})

            request = self.request(config)
            spec = self.routing.dry_run(
                store, config, capabilities, request, now=NOW
            ).resolved
            callback = self.modules["appserver"].attempt_callback(
                spec,
                config,
                capabilities,
                capabilities.host_capabilities,
                lambda candidate: self.runner_response(candidate),
                site_key=namespace.site_key,
                now=NOW,
            )
            decision = self.modules["spawn"].route(
                config,
                capabilities,
                request,
                store=store,
                run_id="generic-state-wiring",
                attempt=callback,
                worktree="t7-state",
                now=NOW,
            ).decision

            expected = {
                "runs": "generic/rebuilt/7",
                "quota": "provider-routing-v1/bucket/shared",
                "cursor": f"provider-routing-v1/cursor/{decision.resolved.lane}",
                "mode": self.modules["dispatch_mode"].MODE_KEY,
                "metrics": self.modules["hud"].HUD_POSITION_KEY,
                "breaker": "provider-routing-v1/bucket/shared",
                "heartbeat": "generic/patrol/cycle-1",
                "plan": "generic/patrol/cycle-1",
            }
            with store.snapshot() as snapshot:
                for domain, key in expected.items():
                    self.assertIsNotNone(snapshot.get(domain, key), domain)
            self.assertEqual(set(Path(temporary).rglob("*.json")), legacy_json_before)

    def test_legacy_state_writer_functions_are_removed(self):
        scripts = self.candidate / "payload/mb-dispatch/scripts"
        forbidden = {
            "spawn.py": {
                "save_runs",
                "_metrics_upsert",
                "_record_death",
                "_trip_breaker",
                "_review_quota_consume",
            },
            "patrol.py": {
                "save_runs_atomic",
                "heartbeat_status",
                "truncate_heartbeat_log",
                "desk_post",
                "plan_stale_check",
                "plan_drift_check",
                "plan_drain_check",
                "decision_pending_check",
                "_log_history",
            },
            "api.py": {"_runs_terminal"},
            "appserver.py": {"_write_runs"},
            "dispatch_mode.py": {"set_mode"},
            "quota_state.py": {
                "save_state",
                "record_balance",
                "record_429",
                "record_ok",
                "record_output",
                "probe",
                "record_quota",
                "record_breaker",
            },
            "huddata.py": {"record_metric"},
        }
        for filename, names in forbidden.items():
            tree = ast.parse((scripts / filename).read_text(encoding="utf-8"))
            definitions = {
                node.name
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            self.assertFalse(definitions & names, filename)

    def test_precheck_requires_verified_matrix(self):
        self.assertTrue(
            self.modules["precheck"].require_verified(self.host_matrix(), now=NOW)
        )
        with self.assertRaises(RuntimeError):
            self.modules["precheck"].require_verified(
                self.host_matrix("unknown"), now=NOW
            )
        with self.assertRaises(TypeError):
            self.modules["precheck"].require_verified("verified")

    def test_router_cli_read_only_and_mutations_blocked(self):
        namespace = self.identity.ConsumerNamespace(
            "pointer", "zcode", "activation-v1", "1" * 64
        )
        with tempfile.TemporaryDirectory() as temporary:
            site = (
                Path(temporary)
                / "platform=zcode"
                / "schema=activation-v1"
                / f"site={namespace.site_key}"
            )
            (site / "pointer").mkdir(parents=True)
            (site / "releases").mkdir()
            layout = self.router.activation.ActivationLayout.from_root(
                temporary, namespace
            )
            pointer = self.router.activation.PointerRecord(
                1, "r1", "2" * 64, namespace.key
            )

            class Binding:
                def __enter__(self):
                    self.pointer = pointer
                    return self

                def __exit__(self, *_args):
                    return None

            with (
                mock.patch.object(
                    self.router.activation, "read_activation", return_value=Binding()
                ),
                mock.patch("builtins.print") as emit,
            ):
                self.assertEqual(self.router.main(["status"], layout=layout), 0)
                emit.assert_called_once()
        for command in (
            "install",
            "repair",
            "bootstrap",
            "register-tasks",
            "process-control",
        ):
            with self.assertRaisesRegex(RuntimeError, "^router operation blocked$"):
                self.router.main([command])
        with tempfile.TemporaryDirectory() as outside:
            result = subprocess.run(
                [
                    sys.executable,
                    str(self.candidate / "router-source/anyinit.py"),
                    "status",
                ],
                cwd=outside,
                env={**os.environ, "PYTHONPATH": ""},
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            json.loads(result.stdout),
            {
                "mode": "read-only",
                "platform": "zcode",
                "status": "activation-layout-required",
            },
        )
        self.assertEqual(result.stderr, "")

    def test_no_machine_codex_secret_or_process_primitives_and_external_imports(self):
        source_items = {}
        for path in OVERLAY.rglob("*"):
            if (
                not path.is_file()
                or path.name == "overlay-manifest.json"
                or "__pycache__" in path.parts
            ):
                continue
            relative = path.relative_to(OVERLAY).as_posix()
            source_items[relative] = path.read_bytes()
            text = source_items[relative].decode("utf-8", errors="replace")
            self.assertNotRegex(
                text,
                r"(?i)(?:taskkill|schtasks|sys\.path|\.codex|codex_home|[a-z]:[\\/]|/users/[^/\s]+|/home/[^/\s]+)",
            )
        audit = load("generic_source_audit", ROOT / "tools/source_audit.py")
        self.assertEqual(audit.scan_high_confidence_secrets(source_items), [])
        with tempfile.TemporaryDirectory() as temporary:
            environment = {**os.environ, "PYTHONPATH": ""}
            for entry, module in (
                (self.scripts, "spawn"),
                (self.scripts, "appserver"),
                (self.candidate / "router-source", "anyinit"),
            ):
                probe = entry / "_generic_import_probe.py"
                probe.write_text(
                    f"import {module},mb_dispatch_core;print(mb_dispatch_core.__file__)\n",
                    encoding="utf-8",
                )
                try:
                    result = subprocess.run(
                        [sys.executable, str(probe)],
                        cwd=temporary,
                        env=environment,
                        capture_output=True,
                        text=True,
                        check=True,
                    )
                    self.assertIn(str(entry / "mb_dispatch_core"), result.stdout)
                finally:
                    probe.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
