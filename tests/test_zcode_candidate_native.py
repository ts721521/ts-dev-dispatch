from __future__ import annotations

import ast
import hashlib
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "platforms/zcode/overlays/0.2.0-dev.0/native"
GENERATED = ROOT / "platforms/zcode/mb-dispatch/candidates/0.2.0-dev.0/candidate"
GENERATED_SKILL = GENERATED / "project/.zcode/skills/mb-dispatch"
NOW = datetime(2026, 9, 14, tzinfo=timezone.utc)

_REPO_SRC = str(ROOT / "src")
sys.path.insert(0, _REPO_SRC)
from mb_dispatch_core import identity as _repo_identity  # noqa: E402  # Import after local source-tree path bootstrap.
from mb_dispatch_core import provider_routing as _repo_routing  # noqa: E402  # Import after local source-tree path bootstrap.
from mb_dispatch_core import state as _repo_state  # noqa: E402  # Import after local source-tree path bootstrap.

sys.path.remove(_REPO_SRC)

identity = _repo_identity
routing = _repo_routing
state = _repo_state
appserver = None
dispatch_mode = None
hud = None
huddata = None
patrol = None
quota_state = None
rebuild_runs = None
spawn = None

_NATIVE_MODULE_NAMES = (
    "appserver",
    "dispatch_mode",
    "hud",
    "huddata",
    "patrol",
    "quota_state",
    "rebuild_runs",
    "spawn",
)


def _candidate_module_name(name: str) -> bool:
    return (
        name == "mb_dispatch_core"
        or name.startswith("mb_dispatch_core.")
        or name in _NATIVE_MODULE_NAMES
    )


def namespace() -> identity.ConsumerNamespace:
    site = identity.parse_site_identity(
        "https://example.com/owner/repo", platform="zcode"
    )
    return identity.derive_consumer_namespaces(site, "state-v1")["state"]


def config() -> routing.RoutingConfig:
    data = {
        "schema": routing.CONFIG_SCHEMA,
        "platform": "zcode",
        "pools": [
            {
                "pool_id": "flash-a",
                "lane": "flash",
                "quota_bucket_id": "flash-shared",
                "provider": "provider-a",
                "model": "model-a",
                "api": "https://api-a.example/v1",
                "reasoning_effort": "medium",
                "service_tier": "priority",
                "argv": ["client", "--model", "model-a"],
            },
            {
                "pool_id": "flash-b",
                "lane": "flash",
                "quota_bucket_id": "flash-shared",
                "provider": "provider-b",
                "model": "model-b",
                "api": "https://api-b.example/v1",
                "reasoning_effort": "medium",
                "service_tier": "priority",
                "argv": ["client", "--model", "model-b"],
            },
            {
                "pool_id": "strong-a",
                "lane": "strong",
                "quota_bucket_id": "strong-a",
                "provider": "provider-c",
                "model": "model-c",
                "api": "https://api-c.example/v1",
                "reasoning_effort": "high",
                "service_tier": "priority",
                "argv": ["client", "--model", "model-c"],
            },
        ],
        "lanes": {"flash": ["flash-a", "flash-b"], "strong": ["strong-a"]},
        "transitions": {"flash": "strong"},
        "max_attempts": 3,
        "cooldown_seconds": 60,
        "lease_seconds": 30,
    }
    return routing.load_config(json.dumps(data))


def capabilities(
    route_config: routing.RoutingConfig, ns: identity.ConsumerNamespace
) -> routing.RoutingCapabilityMatrix:
    checks = {}
    for pool_id, pool in route_config.pools.items():
        evidence = routing.CapabilityEvidence.from_observation(
            pool,
            operating_system=routing.CURRENT_OPERATING_SYSTEM,
            site_key=ns.site_key,
            allowed_reasoning_efforts=(pool.reasoning_effort,),
            allowed_service_tiers=(pool.service_tier,),
            observed_at="2026-09-14T00:00:00Z",
            source=f"evidence/{pool_id}.json",
            observation={"probe": "ok"},
        )
        checks[pool_id] = routing.CapabilityCheck("verified", evidence)
    host_checks = {}
    for capability in identity.OS_REQUIRED_CAPABILITIES[
        routing.CURRENT_OPERATING_SYSTEM
    ]:
        evidence = identity.CapabilityEvidence.from_observation(
            capability=capability,
            operating_system=routing.CURRENT_OPERATING_SYSTEM,
            basis="behavior",
            kind="probe",
            observation={"probe": "ok"},
            observed_at="2026-09-14T00:00:00Z",
            source=f"evidence/host-{capability}.json",
        )
        host_checks[capability] = identity.CapabilityCheck("verified", evidence)
    return routing.RoutingCapabilityMatrix(
        routing.CURRENT_OPERATING_SYSTEM,
        ns.site_key,
        checks,
        identity.CapabilityMatrix(routing.CURRENT_OPERATING_SYSTEM, host_checks),
    )


def request(route_config: routing.RoutingConfig) -> routing.RouteRequest:
    pool = route_config.pools["flash-a"]
    return routing.RouteRequest(
        pool.lane,
        pool.provider,
        pool.model,
        pool.api,
        pool.reasoning_effort,
        pool.service_tier,
    )


def actual(pool: routing.Pool) -> routing.ActualReport:
    return routing.ActualReport(
        routing.ActualField("provider", "verified", pool.provider),
        routing.ActualField("model", "verified", pool.model),
        routing.ActualField("api", "verified", pool.api),
        routing.ActualField("reasoning_effort", "verified", pool.reasoning_effort),
        routing.ActualField("service_tier", "verified", pool.service_tier),
    )


class NativeCandidateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name).resolve()
        self.skill = self.base / "assembled/.zcode/skills/mb-dispatch"
        shutil.copytree(GENERATED_SKILL, self.skill)
        self.scripts = self.skill / "scripts"
        self._load_assembled_candidate()
        self.ns = namespace()
        self.store = state.StateStore.create(self.base, self.ns)
        self.addCleanup(self.store.close)
        self.config = config()
        self.capabilities = capabilities(self.config, self.ns)

    def _load_assembled_candidate(self) -> None:
        global appserver, dispatch_mode, hud, huddata, identity
        global patrol, quota_state, rebuild_runs, routing, spawn, state

        saved_modules = {
            name: module
            for name, module in tuple(sys.modules.items())
            if _candidate_module_name(name)
        }
        saved_path = list(sys.path)
        self._saved_candidate_modules = saved_modules
        self._saved_import_path = saved_path
        for name in tuple(sys.modules):
            if _candidate_module_name(name):
                sys.modules.pop(name)
        sys.path.insert(0, str(self.scripts))
        try:
            identity = importlib.import_module("mb_dispatch_core.identity")
            state = importlib.import_module("mb_dispatch_core.state")
            routing = importlib.import_module("mb_dispatch_core.provider_routing")
            spawn = importlib.import_module("spawn")
            dispatch_mode = importlib.import_module("dispatch_mode")
            hud = importlib.import_module("hud")
            huddata = importlib.import_module("huddata")
            patrol = importlib.import_module("patrol")
            quota_state = importlib.import_module("quota_state")
            rebuild_runs = importlib.import_module("rebuild_runs")
            appserver = importlib.import_module("appserver")
            active = {
                name: module
                for name, module in sys.modules.items()
                if _candidate_module_name(name)
            }
            self.assertTrue(active)
            for name, module in active.items():
                module_path = Path(module.__file__).resolve()
                self.assertTrue(
                    module_path.is_relative_to(self.skill),
                    f"{name} loaded outside assembled candidate: {module_path}",
                )
        except Exception:
            self._restore_modules(saved_modules, saved_path)
            raise
        self.addCleanup(self._restore_modules, saved_modules, saved_path)

    @staticmethod
    def _restore_modules(
        saved_modules: dict[str, object], saved_path: list[str]
    ) -> None:
        global appserver, dispatch_mode, hud, huddata, identity
        global patrol, quota_state, rebuild_runs, routing, spawn, state

        for name in tuple(sys.modules):
            if _candidate_module_name(name):
                sys.modules.pop(name)
        sys.modules.update(saved_modules)
        sys.path[:] = saved_path
        identity = _repo_identity
        routing = _repo_routing
        state = _repo_state
        appserver = None
        dispatch_mode = None
        hud = None
        huddata = None
        patrol = None
        quota_state = None
        rebuild_runs = None
        spawn = None

    def stamp_fixture(self) -> Path:
        scripts = self.base / "stamp-scripts"
        shutil.copytree(self.scripts, scripts)
        return scripts

    def test_overlay_replaces_every_current_native_placeholder(self) -> None:
        candidate_root = ROOT / "platforms/zcode/mb-dispatch/candidates/0.2.0-dev.0"
        provenance = json.loads(
            (candidate_root / "provenance.json").read_text(encoding="utf-8")
        )
        manifest = json.loads(
            (candidate_root / "candidate-manifest.json").read_text(encoding="utf-8")
        )
        resolved = {
            item["input_path"]: item
            for item in provenance["files"]
            if item.get("transform") == "resolved-by-overlay-v1"
        }
        inventory = {item["path"]: item for item in provenance["overlay_inventory"]}
        actual_paths = {
            path.relative_to(OVERLAY).as_posix()
            for path in OVERLAY.rglob("*")
            if path.is_file() and "__pycache__" not in path.parts
        }
        self.assertEqual(actual_paths, set(resolved))
        self.assertEqual(actual_paths, set(inventory))
        self.assertEqual(len(actual_paths), 18)
        self.assertFalse(
            any(
                item.get("transform") == "blocking-placeholder"
                for item in provenance["files"]
            )
        )
        self.assertEqual(manifest["blocking_placeholder_count"], 0)
        self.assertTrue(manifest["candidate_clean"])
        for relative in actual_paths:
            overlay_hash = hashlib.sha256((OVERLAY / relative).read_bytes()).hexdigest()
            self.assertEqual(
                resolved[relative]["replaced_transform"], "blocking-placeholder"
            )
            self.assertEqual(
                resolved[relative]["candidate_destination"], f"candidate/{relative}"
            )
            self.assertEqual(resolved[relative]["input_sha256"], overlay_hash)
            self.assertEqual(inventory[relative]["sha256"], overlay_hash)
            self.assertEqual(
                hashlib.sha256((GENERATED / relative).read_bytes()).hexdigest(),
                overlay_hash,
            )
        skill_text = (self.skill / "SKILL.md").read_text(encoding="utf-8")
        for phase in (
            "Discover and verify",
            "Plan",
            "Execute",
            "Resume",
            "Observe",
            "Finish",
        ):
            self.assertIn(phase, skill_text)

    def test_branch_worktree_and_hud_bounce_are_native(self) -> None:
        branch = spawn.branch_from_body("分支 `codex/t7-fix-hud`", 7)
        self.assertEqual(branch, "codex/t7-fix-hud")
        self.assertEqual(spawn.BranchSpec(7, branch).worktree_name, "t7-fix-hud")
        worktree = self.base / "t7-fix-hud"
        worktree.mkdir()
        self.assertEqual(hud.worker_wd(self.base, branch), worktree)
        scripts = self.stamp_fixture()
        stamp = hud._code_stamp(scripts)
        self.assertFalse(hud._code_drift(stamp, scripts))
        killed: list[int] = []
        started: list[str] = []
        with mock.patch.object(hud, "_code_stamp", wraps=hud._code_stamp) as stamped:
            self.assertTrue(
                hud.ensure_hud(
                    "0" * 64,
                    (10,),
                    killed.append,
                    started.append,
                    script_directory=scripts,
                )
            )
        stamped.assert_called_once_with(scripts)
        self.assertEqual(killed, [10])
        self.assertEqual(started, [stamp])
        self.assertTrue(hud.selftest(scripts))

        (scripts / "spawn.py").write_text("# changed\n", encoding="utf-8")
        self.assertTrue(hud._code_drift(stamp, scripts))
        spawn_changed = hud._code_stamp(scripts)
        (scripts / "mb_dispatch_core/provider_routing.py").write_text(
            "# changed core contract\n", encoding="utf-8"
        )
        self.assertTrue(hud._code_drift(spawn_changed, scripts))

    def test_preloaded_repository_core_is_replaced_by_candidate_modules(self) -> None:
        self.assertTrue(
            Path(_repo_identity.__file__).resolve().is_relative_to(ROOT / "src")
        )
        self.assertIsNot(identity, _repo_identity)
        self.assertIsNot(state, _repo_state)
        self.assertIsNot(routing, _repo_routing)
        for module in (
            identity,
            state,
            routing,
            spawn,
            hud,
            huddata,
            quota_state,
            appserver,
        ):
            self.assertTrue(Path(module.__file__).resolve().is_relative_to(self.skill))
        self.assertIs(
            self._saved_candidate_modules["mb_dispatch_core.identity"], _repo_identity
        )
        self.assertIs(
            self._saved_candidate_modules["mb_dispatch_core.state"], _repo_state
        )
        self.assertIs(
            self._saved_candidate_modules["mb_dispatch_core.provider_routing"],
            _repo_routing,
        )

    def test_candidate_module_swap_restores_complete_module_snapshot(self) -> None:
        expected = dict(self._saved_candidate_modules)
        self._restore_modules(expected, self._saved_import_path)
        restored = {
            name: module
            for name, module in sys.modules.items()
            if _candidate_module_name(name)
        }
        self.assertEqual(set(restored), set(expected))
        for name, module in expected.items():
            self.assertIs(restored[name], module)
        self.assertEqual(sys.path, self._saved_import_path)

    def test_hud_kill_validates_all_pids_before_side_effect(self) -> None:
        killed: list[int] = []
        with self.assertRaisesRegex(hud.HudError, "^HUD operation failed$"):
            hud._kill_hud_procs((10, 0, 20), killed.append)
        self.assertEqual(killed, [])

    def test_drag_clamps_and_persists_only_first_release(self) -> None:
        drag = hud.DragController(self.store, 200, 100, 800, 600, (30, 40))
        for point in ((-20, -10), (900, 900), (700, 550)):
            drag.motion(*point)
        self.assertIsNone(self.store.get("metrics", hud.HUD_POSITION_KEY))
        self.assertEqual(drag.release(), (600, 500))
        saved = self.store.get("metrics", hud.HUD_POSITION_KEY)
        self.assertEqual(saved, {"x": 600, "y": 500})
        drag.motion(10, 10)
        drag.release()
        self.assertEqual(self.store.get("metrics", hud.HUD_POSITION_KEY), saved)
        self.assertEqual(
            hud.load_position(
                self.store, width=300, height=300, screen_width=250, screen_height=200
            ),
            (0, 0),
        )

    def test_huddata_uses_one_read_only_snapshot(self) -> None:
        with self.store.transaction() as transaction:
            transaction.put("runs", "native/run/a", {"status": "running"})
        value = huddata.read_snapshot(self.store, {"runs": ("native/run/a",)})
        self.assertEqual(value["runs"]["native/run/a"], {"status": "running"})

    def test_business_entrypoints_share_all_eight_state_domains(self) -> None:
        legacy_json_before = {path.resolve() for path in self.base.rglob("*.json")}
        rebuild_runs.persist(self.store, {"7": {"status": "rebuilt"}})
        dispatch_mode.write_mode(self.store, "patrol")
        cycle_result = patrol.run_cycle(
            self.store,
            "cycle-1",
            {"next": "review"},
            lambda plan: {"accepted": plan["next"]},
        )
        self.assertEqual(cycle_result, {"accepted": "review"})
        controller = hud.DragController(self.store, 10, 10, 100, 100, (0, 0))
        controller.motion(25, 30)
        controller.release()

        decision = spawn.execute_route(
            self.store,
            self.config,
            self.capabilities,
            request(self.config),
            "native-state-wiring",
            lambda spec: routing.AttemptResult(
                True,
                200,
                "none",
                actual(self.config.pools[spec.pool_id]),
                session_id="session-state-wiring",
            ),
            now=NOW,
        )
        keys = {
            "runs": ("native/rebuilt/7",),
            "quota": ("provider-routing-v1/bucket/flash-shared",),
            "cursor": (f"provider-routing-v1/cursor/{decision.resolved.lane}",),
            "mode": (dispatch_mode.MODE_KEY,),
            "metrics": (hud.HUD_POSITION_KEY,),
            "breaker": ("provider-routing-v1/bucket/flash-shared",),
            "heartbeat": ("native/patrol/cycle-1",),
            "plan": ("native/patrol/cycle-1",),
        }
        snapshot = huddata.read_snapshot(self.store, keys)
        for domain, domain_keys in keys.items():
            self.assertIsNotNone(snapshot[domain][domain_keys[0]], domain)
        self.assertEqual(
            {path.resolve() for path in self.base.rglob("*.json")},
            legacy_json_before,
        )

    def test_legacy_state_writer_functions_are_removed(self) -> None:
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
            tree = ast.parse((self.scripts / filename).read_text(encoding="utf-8"))
            definitions = {
                node.name
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            self.assertFalse(definitions & names, filename)

    def test_route_delegation_preserves_lanes_fallback_and_dry_run(self) -> None:
        preview = spawn.dry_route(
            self.store,
            self.config,
            self.capabilities,
            request(self.config),
            now=NOW,
        )
        self.assertEqual(preview.resolved.pool_id, "flash-a")
        self.assertEqual(preview.attempt_status, "not_attempted")
        self.assertIsNone(preview.actual)
        self.assertIsNone(self.store.get("cursor", "provider-routing-v1/cursor/flash"))
        for bucket in ("flash-shared", "strong-a"):
            self.assertIsNone(
                self.store.get("breaker", f"provider-routing-v1/bucket/{bucket}")
            )
        with self.assertRaises(routing.RoutingError):
            routing.RoutingConfig(
                self.config.pools,
                {
                    "flash": ("flash-a", "flash-b"),
                    "strong": ("flash-a", "strong-a"),
                },
                self.config.transitions,
                self.config.max_attempts,
                self.config.cooldown_seconds,
                self.config.lease_seconds,
            )
        attempted = []

        def invoke(spec: routing.AttemptSpec) -> routing.AttemptResult:
            attempted.append((spec.pool_id, spec.lane))
            if spec.pool_id == "flash-a":
                return routing.AttemptResult(
                    False, 429, "rate_limit", actual(self.config.pools[spec.pool_id])
                )
            return routing.AttemptResult(
                True,
                200,
                "none",
                actual(self.config.pools[spec.pool_id]),
                session_id="session-strong",
            )

        decision = spawn.execute_route(
            self.store,
            self.config,
            self.capabilities,
            request(self.config),
            "native-run-1",
            invoke,
            now=NOW,
        )
        self.assertEqual(attempted, [("flash-a", "flash"), ("strong-a", "strong")])
        self.assertEqual(decision.resolved.pool_id, "strong-a")
        self.assertEqual(decision.requested, request(self.config))
        self.assertEqual(
            tuple(
                getattr(decision.actual, field).status
                for field in (
                    "provider",
                    "model",
                    "api",
                    "reasoning_effort",
                    "service_tier",
                )
            ),
            ("verified",) * 5,
        )
        self.assertEqual(decision.actual.provider.value, "provider-c")
        self.assertEqual(decision.session_id, "session-strong")
        self.assertEqual(
            [record.resolved.pool_id for record in decision.attempts],
            ["flash-a", "strong-a"],
        )

    def test_quota_alias_equivalence_and_conflict(self) -> None:
        self.assertEqual(
            quota_state.resolve_aliases(
                {"flash": {"limit": 5}, "fast": {"limit": 5}}, "flash", ("fast",)
            ),
            {"limit": 5},
        )
        with self.assertRaisesRegex(
            quota_state.QuotaConfigError, "^quota configuration invalid$"
        ) as caught:
            quota_state.resolve_aliases(
                {"flash": {"token": "alpha-value"}, "fast": {"token": "beta-value"}},
                "flash",
                ("fast",),
            )
        self.assertNotIn("alpha", str(caught.exception))
        self.assertNotIn("beta", str(caught.exception))
        for aliases in (
            {"flash": ("fast",), "strong": ("fast",)},
            {"flash": ("strong",), "strong": ()},
        ):
            with (
                self.subTest(aliases=aliases),
                self.assertRaisesRegex(
                    quota_state.QuotaConfigError, "^quota configuration invalid$"
                ),
            ):
                quota_state.normalized_pool_options({}, aliases)

    def test_appserver_rejects_unknown_before_write_and_finished_at_is_terminal(
        self,
    ) -> None:
        class NoWrite:
            def transaction(self) -> object:
                self.fail("write attempted")

        with self.assertRaisesRegex(
            appserver.AppServerError, "^app-server operation failed$"
        ):
            appserver.record_status(
                NoWrite(), self.config, "x", model="unknown", status="running"
            )
        appserver.record_status(
            self.store, self.config, "run-a", model="model-a", status="running"
        )
        running = self.store.get("runs", "native/appserver/run-a")
        self.assertNotIn("finishedAt", running)
        appserver.record_status(
            self.store,
            self.config,
            "run-a",
            model="model-a",
            status="completed",
            decision=self._completed_decision(),
            now=NOW,
        )
        terminal = self.store.get("runs", "native/appserver/run-a")
        self.assertEqual(terminal["finishedAt"], "2026-09-14T00:00:00Z")
        self.assertEqual(terminal["decision"]["session_id"], "session-app")
        self.assertEqual(
            terminal["decision"]["actual"]["provider"],
            {"status": "verified", "value": "provider-a"},
        )

    def test_appserver_completed_rejects_dry_or_mismatched_evidence_before_write(
        self,
    ) -> None:
        class NoWrite:
            calls = 0

            def transaction(inner_self) -> object:
                inner_self.calls += 1
                raise AssertionError("write attempted")

        no_write = NoWrite()
        dry = spawn.dry_route(
            self.store,
            self.config,
            self.capabilities,
            request(self.config),
            now=NOW,
        )
        completed = self._completed_decision()
        mismatched_request = replace(
            completed,
            requested=replace(completed.requested, model="model-b"),
        )
        missing_session = replace(completed, session_id=None)
        incomplete_actual = replace(
            completed,
            actual=routing.ActualReport(
                routing.ActualField("provider", "not_reported"),
                routing.ActualField("model", "not_reported"),
                routing.ActualField("api", "unsupported"),
                routing.ActualField("reasoning_effort", "not_reported"),
                routing.ActualField("service_tier", "unsupported"),
            ),
        )
        cases = (
            ("model-a", dry),
            ("model-b", completed),
            ("model-a", mismatched_request),
            ("model-a", missing_session),
            ("model-a", incomplete_actual),
        )
        for model, decision in cases:
            with (
                self.subTest(model=model, status=decision.attempt_status),
                self.assertRaisesRegex(
                    appserver.AppServerError, "^app-server operation failed$"
                ),
            ):
                appserver.record_status(
                    no_write,
                    self.config,
                    "run-rejected",
                    model=model,
                    status="completed",
                    decision=decision,
                    now=NOW,
                )
        self.assertEqual(no_write.calls, 0)

    def _completed_decision(self) -> routing.RouteDecision:
        pool = self.config.pools["flash-a"]
        spec = routing.AttemptSpec(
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
        reported = actual(pool)
        record = routing.AttemptRecord(spec, reported, "session-app", True, 200, "none")
        return routing.RouteDecision(
            "selected",
            "attempted",
            request(self.config),
            spec,
            reported,
            "session-app",
            (pool.pool_id,),
            (record,),
        )

    def test_task_entrypoints_remain_fixed_blocked(self) -> None:
        result = subprocess.run(
            [sys.executable, str(self.scripts / "patrol.py")],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stderr.strip(), "native task operation blocked")
        for path in (self.skill / "ops").iterdir():
            self.assertIn(
                "native task operation blocked", path.read_text(encoding="utf-8")
            )

    def test_overlay_has_no_machine_target_or_secret_and_imports_without_pythonpath(
        self,
    ) -> None:
        from tools import build_zcode_candidates as builder
        from tools import source_audit

        for path in OVERLAY.rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            self.assertFalse(
                any(pattern.search(text) for pattern in builder.MACHINE_PATTERNS), path
            )
            self.assertIsNone(builder.CODEX_TARGET.search(text), path)
        findings = source_audit.scan_high_confidence_secrets(
            {
                path.relative_to(OVERLAY).as_posix(): path.read_bytes()
                for path in OVERLAY.rglob("*")
                if path.is_file() and "__pycache__" not in path.parts
            }
        )
        self.assertEqual(findings, [])

        fixture = self.base / "candidate/.zcode/skills/mb-dispatch"
        shutil.copytree(self.skill, fixture)
        environment = os.environ.copy()
        environment["PYTHONPATH"] = ""
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import spawn,hud,huddata,quota_state,appserver; assert hud.selftest()",
            ],
            cwd=fixture / "scripts",
            env=environment,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
