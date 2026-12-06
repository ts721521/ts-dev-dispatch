import contextlib
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"
SPAWN_PATH = SCRIPTS / "spawn.py"


def load_spawn():
    spec = importlib.util.spec_from_file_location("codex_spawn_routing_test", SPAWN_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.path.insert(0, str(SCRIPTS))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(SCRIPTS))
    return module


def printed_plan(output: str) -> dict:
    start = output.find("{")
    if start < 0:
        raise AssertionError(f"no JSON plan in output: {output!r}")
    return json.loads(output[start:])


def review_snapshot(root: Path) -> dict:
    return {"repo_path": str(root), "repo": "fixtures/review", "repo_url": "synthetic-origin",
            "branch": "t42-gpt6-routing", "base_sha": "a" * 40, "head_sha": "b" * 40,
            "diff_sha256": "abc", "diff_stat": "1 file", "diff_rng": "main..branch"}


class CodexSpawnRoutingTests(unittest.TestCase):
    def setUp(self):
        self.isolated_home = tempfile.TemporaryDirectory()
        self.addCleanup(self.isolated_home.cleanup)
        self.env_patch = mock.patch.dict(
            os.environ, {"CODEX_HOME": self.isolated_home.name}
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.spawn = load_spawn()
        (Path(self.isolated_home.name) / "models_cache.json").write_text(json.dumps({
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "models": [{"slug": model, "visibility": "list"}
                       for model in self.spawn.codex_runtime.MODELS],
        }), encoding="utf-8")
        self.issue = {
            "state": "open",
            "labels": [{"name": "T1"}],
            "body": "目标：做一项有界修改。\n分支 `t42-gpt6-routing`\n",
        }

    def test_mode_report_preserves_legacy_attribution_across_default_change(self):
        rows = [
            {"issue": 1, "spawn_ts": "2026-12-01 10:00:00"},
            {"issue": 2, "spawn_ts": "2026-12-01 11:00:00", "mode": "invalid"},
            {"issue": 3, "mode": "tier"},
            {"issue": 4, "mode": "flash-all"},
        ]
        reports = []
        for default in ("tier", self.spawn.dispatch_mode.DEFAULT_MODE):
            output = io.StringIO()
            with mock.patch.object(self.spawn.dispatch_mode, "DEFAULT_MODE", default), \
                 mock.patch.object(self.spawn, "_metrics_load", return_value=rows), \
                 mock.patch.object(self.spawn, "load_runs", return_value={}), \
                 contextlib.redirect_stdout(output):
                self.spawn.cmd_mode_report()
            reports.append(output.getvalue())
        self.assertEqual(reports[0], reports[1])
        self.assertIn(f"  {'tier':16} 样本 3", reports[1])
        self.assertIn(f"  {'flash-all':16} 样本 1", reports[1])

    def spawn_dry(self, *, mode="tier", thought=None, rework_file=None,
                  model=None, explicit_escalate=False, route=None):
        route = route or (lambda tier, selected_mode, escalate: (
            "gpt-6-astra" if escalate else "gpt-6-sol", 100,
            "high" if escalate else "medium",
        ))
        output = io.StringIO()
        with mock.patch.object(self.spawn, "is_peak", return_value=False), \
             mock.patch.object(self.spawn, "load_runs", return_value={}), \
             mock.patch.object(self.spawn, "gitea", return_value=self.issue), \
             mock.patch.object(self.spawn.dispatch_mode, "load_mode",
                               return_value={"mode": mode}), \
             mock.patch.object(self.spawn, "worker_route", side_effect=route), \
             contextlib.redirect_stdout(output):
            self.spawn.cmd_spawn(
                42, True, rework_file, model, thought, None, explicit_escalate
            )
        return printed_plan(output.getvalue()), output.getvalue()

    def test_omitted_and_auto_effort_use_the_same_codex_route(self):
        omitted, _ = self.spawn_dry(thought=None)
        automatic, _ = self.spawn_dry(thought="auto")
        self.assertEqual(omitted["model"], "gpt-6-sol")
        self.assertEqual(omitted["thought"], "medium")
        self.assertEqual(automatic["model"], omitted["model"])
        self.assertEqual(automatic["thought"], omitted["thought"])

    def test_explicit_escalation_transports_astra_and_high_effort(self):
        calls = []

        def route(tier, mode, escalate):
            calls.append((tier, mode, escalate))
            return "gpt-6-astra", 120, "high"

        plan, _ = self.spawn_dry(
            mode="flash-all", explicit_escalate=True, route=route
        )
        self.assertEqual(calls, [("T1", "flash-all", True)])
        self.assertEqual((plan["model"], plan["thought"]), ("gpt-6-astra", "high"))
        self.assertTrue(plan["escalated"])

    def test_codex_rework_does_not_query_comments_or_infer_escalation(self):
        calls = []

        def route(tier, mode, escalate):
            calls.append(escalate)
            return "gpt-6-luna", 160, "medium"

        with tempfile.TemporaryDirectory() as raw:
            feedback = Path(raw) / "rework.md"
            feedback.write_text("fix the diagnosed issue", encoding="utf-8")
            with mock.patch.object(self.spawn, "_rework_receipts") as receipts:
                plan, _ = self.spawn_dry(
                    mode="flash-all", rework_file=str(feedback), route=route
                )
        receipts.assert_not_called()
        self.assertEqual(calls, [False])
        self.assertEqual(plan["model"], "gpt-6-luna")
        self.assertNotIn("escalated", plan)
        self.assertFalse(self.spawn.flash_all_escalate("flash-all", True, 2))
        self.assertFalse(self.spawn.flash_all_escalate("flash-all", True, None))

    def test_single_model_ignores_model_and_escalation_overrides(self):
        calls = []

        def route(tier, mode, escalate):
            calls.append(escalate)
            return "gpt-6-sol", 160, "medium"

        with mock.patch.object(self.spawn.codex_runtime, "validate_model") as validate:
            plan, output = self.spawn_dry(
                mode="single-model", model="gpt-6-astra",
                explicit_escalate=True, route=route,
            )
        # #99 parent gate validates the final routed model once; override must still be ignored.
        validate.assert_called_once_with("gpt-6-sol", provider="openai")
        self.assertEqual(calls, [False])
        self.assertEqual((plan["model"], plan["thought"]), ("gpt-6-sol", "medium"))
        self.assertIn("忽略 --escalate", output)
        self.assertIn("忽略 --model", output)

    def test_single_model_self_test_reads_saved_model_and_role_efforts(self):
        runtime = self.spawn.codex_runtime
        for model in runtime.MODELS:
            for roles in ({}, {
                "worker": {"reasoning": "high"},
                "complex": {"reasoning": "max"},
                "reviewer": {"reasoning": "medium"},
            }, {"worker": {"reasoning": "auto"}}):
                with self.subTest(model=model, roles=roles):
                    runtime.save_config({
                        "single_model": model, "modes": {"single-model": roles},
                    })
                    cfg = runtime.load_config()
                    self.assertTrue(self.spawn._single_model_routes_match_config(cfg))

    def test_single_model_self_test_still_rejects_incorrect_routes(self):
        cfg = self.spawn.codex_runtime.load_config()
        model = cfg["single_model"]
        other_model = next(m for m in self.spawn.codex_runtime.MODELS if m != model)
        for route in ((other_model, 60, "low"), (model, 61, "low"),
                      (model, 60, "max")):
            with self.subTest(route=route), mock.patch.object(
                self.spawn, "worker_route", return_value=route,
            ):
                self.assertFalse(self.spawn._single_model_routes_match_config(cfg))
        with mock.patch.object(self.spawn, "review_route", return_value=(other_model, 120, "high")):
            self.assertFalse(self.spawn._single_model_routes_match_config(cfg))
        with mock.patch.object(self.spawn, "flash_all_escalate", return_value=True):
            self.assertFalse(self.spawn._single_model_routes_match_config(cfg))

    def test_custom_worker_and_complex_prompts_are_in_actual_spawn_framing(self):
        self.spawn.codex_runtime.save_config({"modes": {"tier": {
            "worker": {"prompt": "自定义执行职责"},
            "complex": {"prompt": "自定义复杂职责"},
        }}})
        with mock.patch.object(self.spawn, "build_prompt", return_value="WORKCARD"):
            worker, _ = self.spawn_dry()
            self.issue["labels"] = [{"name": "T3"}]
            complex_plan, _ = self.spawn_dry()
        self.assertEqual(
            worker["prompt_chars"],
            len("## 角色职责\n自定义执行职责\n\nWORKCARD"),
        )
        self.assertEqual(
            complex_plan["prompt_chars"],
            len("## 角色职责\n自定义复杂职责\n\nWORKCARD"),
        )

    def test_invalid_override_is_rejected_before_worktree_creation(self):
        with mock.patch.object(self.spawn, "is_peak", return_value=False), \
             mock.patch.object(self.spawn, "load_runs", return_value={}), \
             mock.patch.object(self.spawn, "gitea", return_value=self.issue), \
             mock.patch.object(self.spawn.dispatch_mode, "load_mode",
                               return_value={"mode": "tier"}), \
             mock.patch.object(self.spawn, "worker_route",
                               return_value=("gpt-6-sol", 100, "medium")), \
             mock.patch.object(self.spawn.codex_runtime, "validate_model",
                               side_effect=ValueError("not GPT-6")), \
             mock.patch.object(self.spawn, "prepare_worktree") as prepare, \
             self.assertRaisesRegex(ValueError, "not GPT-6"):
            self.spawn.cmd_spawn(
                42, False, None, "gpt-5.6-sol", None, None
            )
        prepare.assert_not_called()

    def test_review_routes_with_issue_tier_and_transports_model_effort(self):
        issue = {**self.issue, "labels": [{"name": "T3"}]}
        receipt = {
            "id": 7,
            "created_at": "2026-09-23T00:00:00Z",
            "user": {"login": "worker"},
            "body": "### 交付回执\ncomplete",
        }
        calls = []

        def fake_gitea(method, path):
            return [receipt] if path.endswith("comments?limit=50") else issue

        def route(mode, tier):
            calls.append((mode, tier))
            return "gpt-6-astra", 120, "high"

        self.spawn.codex_runtime.save_config({"modes": {
            "tier": {"reviewer": {"prompt": "自定义独立审查职责"}}
        }})
        output = io.StringIO()
        with mock.patch.object(self.spawn, "load_runs",
                               return_value={"42": {"branch": "t42-gpt6-routing"}}), \
             mock.patch.object(self.spawn, "gitea", side_effect=fake_gitea), \
             mock.patch.object(self.spawn, "_freeze_review_target",
                               return_value=review_snapshot(Path(self.isolated_home.name))), \
             mock.patch.object(self.spawn, "_recommend_dual"), \
             mock.patch.object(self.spawn, "_review_quota_state", return_value={"count": 0}), \
             mock.patch.object(self.spawn.dispatch_mode, "load_mode",
                               return_value={"mode": "tier"}), \
             mock.patch.object(self.spawn, "review_route", side_effect=route), \
             mock.patch.object(self.spawn, "build_review_prompt", return_value="REVIEWCARD"), \
             contextlib.redirect_stdout(output):
            self.spawn.cmd_review(42, True, None)
        plan = printed_plan(output.getvalue())
        self.assertEqual(calls, [("tier", "T3")])
        self.assertEqual((plan["model"], plan["thought"]), ("gpt-6-astra", "high"))
        self.assertEqual(
            plan["prompt_chars"],
            len("## 角色职责\n自定义独立审查职责\n\nREVIEWCARD"),
        )

    def test_supported_manual_effort_levels_include_medium_and_xhigh(self):
        self.assertEqual(
            self.spawn.THOUGHT_LEVELS,
            ("low", "medium", "high", "xhigh", "max"),
        )

    def test_auto_handoff_runs_precheck_and_launches_fresh_reviewer_on_new_receipt(self):
        root = Path(self.isolated_home.name).resolve()
        runs_path = root / "runs.json"
        runs_path.write_text(json.dumps({
            "42": {
                "branch": "t42-gpt6-routing",
                "status": "completed",
                "autoReview": True,
                "receiptBaselineId": 5,
            }
        }), encoding="utf-8")
        comments = [{"id": 6, "body": "## 工单 #42 交付回执\nall passed"}]
        with mock.patch.object(self.spawn, "RUNS", runs_path), \
             mock.patch.object(self.spawn, "MAIN_REPO", root), \
             mock.patch.object(self.spawn, "gitea", side_effect=lambda method, path, payload=None: (
                 comments if "/comments" in path else self.issue
             )), \
             mock.patch.object(self.spawn.subprocess, "run") as subproc, \
             mock.patch.object(self.spawn, "cmd_review") as review, \
             contextlib.redirect_stdout(io.StringIO()):
            first = self.spawn.cmd_auto_handoff(42)
            second = self.spawn.cmd_auto_handoff(42)
        self.assertTrue(first["triggered"])
        self.assertFalse(second["triggered"])
        self.assertEqual(second["reason"], "already-triggered")
        self.assertEqual(subproc.call_count, 2)
        review.assert_called_once_with(42, False, None)

    @contextlib.contextmanager
    def review_fixture(self, *, paths="", runs=None):
        root = Path(self.isolated_home.name).resolve()
        (root / "_dispatch").mkdir(exist_ok=True)
        receipt = {"id": 7, "body": "## 工单 #42 交付回执\ncomplete"}
        output = io.StringIO()

        def prepare(target, workers_root):
            workdir = workers_root / target["branch"]
            workdir.mkdir(parents=True, exist_ok=True)
            return workdir

        with contextlib.ExitStack() as stack:
            for name, value in (("WORKERS_ROOT", root), ("RUNS", root / "runs.json"),
                                ("MAIN_REPO", root)):
                stack.enter_context(mock.patch.object(self.spawn, name, value))
            if runs is not None:
                self.spawn.RUNS.write_text(json.dumps(runs), encoding="utf-8")
            stack.enter_context(mock.patch.object(
                self.spawn, "gitea", side_effect=lambda method, path:
                [receipt] if path.endswith("comments?limit=50") else self.issue,
            ))
            for name, options in {
                "_freeze_review_target": {"return_value": review_snapshot(root)},
                "_review_quota_state": {"return_value": {}},
                "_review_quota_consume": {}, "_mark_dispatched": {},
                "prepare_review_worktree": {"side_effect": prepare},
            }.items():
                stack.enter_context(mock.patch.object(self.spawn, name, **options))
            stack.enter_context(mock.patch.object(self.spawn.dispatch_mode, "load_mode",
                                                 return_value={"mode": "single-model"}))
            stack.enter_context(mock.patch.object(self.spawn.subprocess, "run",
                                                 return_value=SimpleNamespace(stdout=paths)))
            launches = stack.enter_context(mock.patch.object(
                self.spawn, "_popen_detached", side_effect=[SimpleNamespace(pid=123),
                                                          SimpleNamespace(pid=456)],
            ))
            stack.enter_context(contextlib.redirect_stdout(output))
            yield output, launches

    def review_cli(self, *options):
        with mock.patch.object(sys, "argv", ["spawn.py", "review", "42", *options]):
            return self.spawn.main()

    def test_golden_triangle_review_example_uses_configured_magpie_group(self):
        home = Path(self.isolated_home.name)
        (home / "config.toml").write_text(
            'model_provider = "magpie"\nmodel_catalog_json = "magpie-models.json"\n',
            encoding="utf-8",
        )
        (home / "magpie-models.json").write_text(json.dumps({
            "models": [{"slug": f"group/coding-{slot}", "visibility": "list"}
                       for slot in ("fast", "main", "deep")],
        }), encoding="utf-8")
        with mock.patch.dict(os.environ, {"MDD_MAGPIE_EXE": "off"}), \
             self.review_fixture() as (output, launches), \
             mock.patch.object(self.spawn.dispatch_mode, "load_mode",
                               return_value={"mode": "flash-all"}):
            self.review_cli("--thought", "high", "--dry-run")
            plan = printed_plan(output.getvalue())
            self.assertEqual((plan["model"], plan["thought"]), ("group/coding-deep", "high"))
            launches.assert_not_called()

    def test_review_cli_overrides_single_model_and_configured_reviewer(self):
        self.spawn.codex_runtime.save_config({
            "single_model": "gpt-6-astra",
            "modes": {"single-model": {"reviewer": {"model": "gpt-6-luna", "reasoning": "max"}}},
        })
        with self.review_fixture() as (_, launches):
            self.assertEqual(self.review_cli("--model", "gpt-6-sol", "--thought", "xhigh"), 0)
            cmd = launches.call_args.args[0]
            self.assertEqual(cmd[cmd.index("--model") + 1], "gpt-6-sol")
            self.assertEqual(cmd[cmd.index("--reasoning") + 1], "xhigh")
            self.assertEqual(cmd[cmd.index("--role") + 1], "reviewer")
            self.assertEqual(cmd[cmd.index("--fallback-model") + 1], "gpt-6.2-sol")
            entry = self.spawn.load_runs()["42-review"]
            self.assertEqual((entry["model"], entry["thought"]), ("gpt-6-sol", "xhigh"))

    def test_review_cli_invalid_and_missing_values_fail_before_any_dispatch(self):
        for args in (("--model", "unknown"), ("--model",), ("--model", "--dry-run"),
                     ("--thought", "ultra"), ("--thought",), ("--typo",),
                     ("--repo",), ("--branch",),
                     ("--dual", "--model", "gpt-6-sol"), ("--dual", "--thought", "low")):
            with self.subTest(args=args), mock.patch.object(self.spawn, "cmd_review") as review, \
                 contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                self.review_cli(*args)
            self.assertEqual(error.exception.code, 2)
            review.assert_not_called()

    def test_review_auto_and_omitted_effort_have_same_default_single_seat(self):
        for options in ((), ("--thought", "auto")):
            with self.subTest(options=options), self.review_fixture() as (output, launches):
                self.review_cli("--dry-run", *options)
                plan = printed_plan(output.getvalue())
                self.assertEqual((plan["model"], plan["thought"], plan["runs_key"]),
                                 ("gpt-6.2-sol", "medium", "42-review"))
                launches.assert_not_called()

    def test_review_cli_forwards_explicit_source_repo_and_branch(self):
        with mock.patch.object(self.spawn, "cmd_review") as review:
            self.review_cli("--repo", "/synthetic/repo", "--branch", "t42-source")
        self.assertEqual(review.call_args.args[-2:], ("/synthetic/repo", "t42-source"))

    def test_saved_reviewer_sol_pin_passes_real_review_preflight(self):
        self.spawn.codex_runtime.save_config({
            "single_model": "gpt-6-astra", "modes": {
                "single-model": {"reviewer": {"model": "gpt-6-sol"}},
            },
        })
        with self.review_fixture() as (_, launches):
            self.review_cli()
            command = launches.call_args.args[0]
            self.assertEqual(command[command.index("--model") + 1], "gpt-6-sol")

    def test_fallback_report_is_counted_by_metrics_and_never_selected_as_receipt(self):
        receipt = {"id": 1, "body": "## 工单 #42 交付回执", "created_at": "2026-10-22T00:00:00Z"}
        fallback = {"id": 2, "body": "[FALLBACK MODEL: gpt-6.1-sol]\n### T3 预审报告\n建议：ACCEPT"}
        self.assertEqual(self.spawn.latest_receipt([receipt, fallback]), receipt)
        with mock.patch.object(self.spawn, "gitea", return_value=[receipt, fallback]):
            self.assertEqual(self.spawn._comment_scan(42)["t3_verdict"], "ACCEPT")

    def test_dual_launches_isolated_fresh_reviewers_with_independent_reports(self):
        worker = {"branch": "t42-gpt6-routing", "sessionId": "author", "pid": 77}
        with self.review_fixture(runs={"42": worker}) as (_, launches):
            self.review_cli("--dual")
            self.assertEqual(launches.call_count, 2)
            records = self.spawn.load_runs()
            entries = [records[f"42-review-{seat}"] for seat in ("a", "b")]
            self.assertEqual([e["model"] for e in entries], ["gpt-6.2-astra", "gpt-6.2-sol"])
            self.assertEqual([e["thought"] for e in entries], ["high", "high"])
            self.assertEqual(len({e["log"] for e in entries}), 2)
            self.assertEqual(len({c.args[1] for c in launches.call_args_list}), 2)
            prompts = []
            for seat, call in zip(("a", "b"), launches.call_args_list):
                cmd = call.args[0]
                self.assertEqual(cmd[cmd.index("--runs-key") + 1], f"42-review-{seat}")
                self.assertNotIn("--resume", cmd)
                prompt_file = Path(cmd[cmd.index("--prompt-file") + 1])
                prompts.append(prompt_file)
                prompt = prompt_file.read_text(encoding="utf-8")
                self.assertIn("### T3 预审报告", prompt)
                self.assertIn("issue #42", prompt)
                self.assertIn(f"审查席 {seat}", prompt)
                self.assertIn("双报告", prompt)
            self.assertEqual(len(set(prompts)), 2)
            self.assertEqual(records["42"]["sessionId"], "author")
            self.assertEqual(records["42"]["pid"], 77)
            self.assertNotIn("42-review", records)

    def test_dual_preflights_both_models_and_existing_reviewers_before_launch(self):
        for key in ("42-review", "42-review-a", "42-review-b"):
            with self.subTest(key=key), self.review_fixture(
                runs={key: {"status": "running", "pid": 789}}
            ) as (_, launches), mock.patch.object(self.spawn, "_pid_alive", return_value=True):
                with self.assertRaises(SystemExit):
                    self.review_cli("--dual")
                launches.assert_not_called()
        with self.review_fixture(runs={}) as (_, launches):
            self.spawn.codex_runtime.save_config({"standard_model": "gpt-6.2-astra"})
            with self.assertRaises((ValueError, SystemExit)):
                self.review_cli("--dual")
            launches.assert_not_called()

    def test_sensitive_diff_recommends_dual_without_launching_extra_seat(self):
        for path in (".agents/skills/mb-dispatch/scripts/spawn.py", "tools/check_gate.py",
                     "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts/spawn.py"):
            with self.subTest(path=path), self.review_fixture(paths=path + "\0") as (output, launches):
                self.review_cli("--dry-run")
                self.assertIn("DUAL-RECOMMENDED: " + path, output.getvalue())
                self.assertEqual(printed_plan(output.getvalue())["runs_key"], "42-review")
                self.spawn.subprocess.run.assert_called_once()
                command = self.spawn.subprocess.run.call_args.args[0]
                self.assertIn("--no-renames", command)
                self.assertIn("main..branch", command)
                launches.assert_not_called()
        with self.review_fixture(paths="src/product.py\0docs/check_gate.py\0") as (output, _):
            self.review_cli("--dry-run")
            self.assertNotIn("DUAL-RECOMMENDED:", output.getvalue())

    def test_dual_retries_only_failed_seat_without_overwriting_live_peer(self):
        with self.review_fixture() as (_, launches):
            launches.side_effect = [SimpleNamespace(pid=123), OSError("injected launch failure")]
            with self.assertRaisesRegex(OSError, "injected launch failure"):
                self.review_cli("--dual")
            before = self.spawn.load_runs()
            self.assertEqual(before["42-review-b"]["status"], "failed")
            self.assertIsNone(before["42-review-b"]["pid"])
            launches.reset_mock(side_effect=True)
            launches.return_value = SimpleNamespace(pid=456)
            with mock.patch.object(self.spawn, "_pid_alive", return_value=True):
                self.review_cli("--dual")
            launches.assert_called_once()
            cmd = launches.call_args.args[0]
            self.assertEqual(cmd[cmd.index("--runs-key") + 1], "42-review-b")
            self.assertEqual(self.spawn.load_runs()["42-review-a"], before["42-review-a"])

    def test_concurrent_dual_requests_launch_only_one_pair(self):
        with self.review_fixture() as (_, launches):
            original_load = self.spawn.load_runs
            first_read = threading.Event()
            release_first = threading.Event()
            second_read = threading.Event()
            outcomes = []

            def paused_load():
                records = original_load()
                if threading.current_thread().name == "first-request" and not first_read.is_set():
                    first_read.set()
                    release_first.wait(timeout=3)
                elif threading.current_thread().name == "second-request":
                    second_read.set()
                return records

            def request():
                try:
                    self.spawn.cmd_review(42, False, None, dual=True)
                    outcomes.append(0)
                except SystemExit as exc:
                    outcomes.append(exc.code)
                except Exception as exc:
                    outcomes.append(type(exc).__name__)

            launches.side_effect = lambda *args: SimpleNamespace(pid=100 + launches.call_count)
            with mock.patch.object(self.spawn, "load_runs", side_effect=paused_load), \
                 mock.patch.object(self.spawn, "_pid_alive", return_value=True):
                first = threading.Thread(target=request, name="first-request")
                second = threading.Thread(target=request, name="second-request")
                first.start()
                self.assertTrue(first_read.wait(timeout=3))
                second.start()
                second_read.wait(timeout=0.2)
                release_first.set()
                first.join(timeout=5)
                second.join(timeout=5)
            self.assertFalse(first.is_alive() or second.is_alive())
            self.assertEqual(launches.call_count, 2)
            self.assertCountEqual(outcomes, [0, 3])
            self.assertEqual({original_load()[f"42-review-{seat}"]["pid"] for seat in "ab"},
                             {101, 102})


class ReviewGitCheckoutTests(unittest.TestCase):
    """Real Git objects/checkouts; only the service and model process are synthetic."""

    def git(self, root, *args):
        result = subprocess.run(
            ["git", "-C", str(root), *args], check=False, capture_output=True,
            text=True, encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def setUp(self):
        CodexSpawnRoutingTests.setUp(self)
        root = Path(self.isolated_home.name).resolve()
        self.origin, self.author, self.anchor = (root / name for name in ("origin.git", "author", "anchor"))
        self.author.mkdir()
        self.git(root, "init", "--bare", "--initial-branch=main", str(self.origin))
        self.git(self.author, "init", "-b", "main")
        self.git(self.author, "config", "user.name", "Review test")
        self.git(self.author, "config", "user.email", "review@example.invalid")
        self.git(self.author, "config", "core.autocrlf", "false")
        self.git(self.author, "remote", "add", "origin", str(self.origin))
        (self.author / "sample.txt").write_text("base\n", encoding="utf-8")
        self.git(self.author, "add", ".")
        self.git(self.author, "commit", "-m", "base")
        self.base = self.git(self.author, "rev-parse", "HEAD")
        self.git(self.author, "push", "origin", "main")
        self.branch = "t42-real-review"
        self.git(self.author, "switch", "-c", self.branch)
        self.first = self.advance("first")
        self.git(root, "clone", str(self.origin), str(self.anchor))
        self.workers = root / "seats"
        self.workers.mkdir()
        self.issue["body"] = f"分支 `{self.branch}`"
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        for name, value in (("MAIN_REPO", self.anchor), ("REPO_URL", str(self.origin)),
                            ("WORKERS_ROOT", self.workers), ("RUNS", self.workers / "runs.json")):
            self.stack.enter_context(mock.patch.object(self.spawn, name, value))
        self.stack.enter_context(mock.patch.object(self.spawn, "gitea", side_effect=lambda method, path:
            [{"id": 1, "body": "## 工单 #42 交付回执"}] if "/comments?" in path else self.issue))
        for name in ("_review_quota_consume", "_mark_dispatched"):
            self.stack.enter_context(mock.patch.object(self.spawn, name))
        self.stack.enter_context(mock.patch.object(self.spawn, "_review_quota_state", return_value={}))
        self.stack.enter_context(mock.patch.object(self.spawn.dispatch_mode, "load_mode",
                                                  return_value={"mode": "single-model"}))
        self.launch = self.stack.enter_context(mock.patch.object(
            self.spawn, "_popen_detached", return_value=SimpleNamespace(pid=123)))
        self.output = io.StringIO()
        self.stack.enter_context(contextlib.redirect_stdout(self.output))

    def advance(self, content):
        (self.author / "sample.txt").write_text(content + "\n", encoding="utf-8")
        self.git(self.author, "add", ".")
        self.git(self.author, "commit", "-m", content)
        self.git(self.author, "push", "origin", self.branch)
        return self.git(self.author, "rev-parse", "HEAD")

    def dispatch(self, **kwargs):
        self.spawn.cmd_review(42, False, None, **kwargs)
        workdir = self.launch.call_args.args[1]
        self.spawn.codex_runtime.update_run(self.spawn.RUNS, "42-review", {"status": "completed"})
        return workdir

    def test_second_review_checks_out_advanced_remote_commit(self):
        workdir = self.dispatch()
        self.assertEqual(self.git(workdir, "rev-parse", "HEAD"), self.first)
        log = Path(self.spawn.load_runs()["42-review"]["log"])
        self.assertNotEqual(log.parent, workdir)
        log.write_text("previous review evidence", encoding="utf-8")
        second = self.advance("second")
        self.assertEqual(self.dispatch(), workdir)
        self.assertEqual(self.git(workdir, "rev-parse", "HEAD"), second)
        self.assertEqual((workdir / "sample.txt").read_text(encoding="utf-8"), "second\n")
        self.assertEqual(self.git(workdir, "status", "--porcelain"), "")
        archived = list(log.parent.glob("review-session-*.log"))
        self.assertEqual(len(archived), 1)
        self.assertEqual(archived[0].read_text(encoding="utf-8"), "previous review evidence")
        self.assertEqual(self.launch.call_count, 2)

    def test_dirty_review_is_refused_without_overwriting_files_or_starting_a_seat(self):
        workdir = self.dispatch()
        dirty = workdir / "untracked-evidence.txt"
        dirty.write_text("keep this evidence", encoding="utf-8")
        self.advance("second")
        with self.assertRaises(RuntimeError):
            self.dispatch()
        self.assertEqual(dirty.read_text(encoding="utf-8"), "keep this evidence")
        self.assertEqual(self.git(workdir, "rev-parse", "HEAD"), self.first)
        self.assertEqual(self.launch.call_count, 1)
        dirty.unlink()
        (workdir / "sample.txt").write_text("local tracked edits", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "脏文件"):
            self.dispatch()
        self.assertEqual((workdir / "sample.txt").read_text(encoding="utf-8"), "local tracked edits")
        self.assertEqual(self.launch.call_count, 1)

    def test_rebinding_section_overrides_product_branch_and_freezes_incremental_range(self):
        self.issue["body"] = (
            "分支 `t42-product-work`\n\n## 审查目标重绑定（调度席）\n"
            f"- 仓库：`fixtures/review`（本地 `{self.anchor.as_posix()}`）。\n"
            f"- 分支：`{self.branch}`，head `{self.first}`。\n"
            f"- 本单增量区间 `{self.base}..{self.first}`：历史证据。\n"
        )
        second = self.advance("second")
        self.spawn.codex_runtime.update_run(self.spawn.RUNS, "42", {"branch": "t42-product-work"})
        workdir = self.dispatch()
        self.assertEqual(self.git(workdir, "rev-parse", "HEAD"), second)
        entry = self.spawn.load_runs()["42-review"]
        self.assertEqual(entry["branch"], self.branch)
        self.assertEqual(entry["diff_rng"], f"{self.base}..{second}")
        patch = subprocess.run(["git", "-C", str(workdir), "diff", entry["diff_rng"]],
                               check=True, capture_output=True).stdout
        self.assertEqual(entry["diff_sha256"], hashlib.sha256(patch).hexdigest())
        self.assertEqual(entry["review_target"]["head_sha"], second)
        prompt_cmd = self.launch.call_args.args[0]
        prompt = Path(prompt_cmd[prompt_cmd.index("--prompt-file") + 1]).read_text(encoding="utf-8")
        self.assertIn("fixtures/review", prompt)
        self.assertIn(second, prompt)
        self.assertIn(f"/repos/{self.spawn.REPO}/issues/42/comments", prompt)

    def test_missing_remote_branch_is_rejected_even_when_stale_ref_exists(self):
        self.dispatch()
        self.git(self.author, "push", "origin", "--delete", self.branch)
        with self.assertRaises((RuntimeError, subprocess.CalledProcessError)):
            self.dispatch()
        self.assertEqual(self.launch.call_count, 1)

    def test_frozen_checkout_survives_remote_advance_before_preparation(self):
        target = self.spawn.resolve_review_target(self.issue["body"], self.branch)
        frozen = self.spawn._freeze_review_target(target)
        self.advance("second")
        workdir = self.spawn.prepare_review_worktree(frozen, self.workers / "frozen")
        self.assertEqual(self.git(workdir, "rev-parse", "HEAD"), self.first)
        self.assertEqual((workdir / "sample.txt").read_text(encoding="utf-8"), "first\n")

    def test_explicit_source_overrides_card_and_stale_range_fails_closed(self):
        self.issue["body"] = "分支 `t42-product`\n## 审查目标重绑定\n- 仓库：`missing/repo`\n"
        second = self.advance("second")
        overrides = {"repo_override": str(self.anchor), "branch_override": self.branch}
        with self.assertRaisesRegex(RuntimeError, "右端不是"):
            self.dispatch(rng=f"{self.base}..{self.first}", **overrides)
        self.launch.assert_not_called()
        workdir = self.dispatch(**overrides)
        self.assertEqual(self.git(workdir, "rev-parse", "HEAD"), second)
        with self.assertRaisesRegex(RuntimeError, "补丁为空"):
            self.spawn._freeze_review_target(
                self.spawn.resolve_review_target("", self.branch), f"{second}..{second}")

    def test_worker_recovery_still_keeps_unpushed_local_commit(self):
        workdir = self.spawn.prepare_worktree(self.branch, self.workers)
        (workdir / "sample.txt").write_text("unpushed worker evidence\n", encoding="utf-8")
        self.git(workdir, "add", ".")
        self.git(workdir, "commit", "-m", "unpublished work")
        local_head = self.git(workdir, "rev-parse", "HEAD")
        self.advance("second")
        self.assertEqual(self.spawn.prepare_worktree(self.branch, self.workers), workdir)
        self.assertEqual(self.git(workdir, "rev-parse", "HEAD"), local_head)

    def test_reused_review_fetches_both_explicit_range_endpoints(self):
        workdir = self.dispatch()
        self.git(self.author, "switch", "-c", "alternate", "main")
        (self.author / "alternate.txt").write_text("separate baseline\n", encoding="utf-8")
        self.git(self.author, "add", ".")
        self.git(self.author, "commit", "-m", "new independent baseline")
        alternate = self.git(self.author, "rev-parse", "HEAD")
        self.git(self.anchor, "fetch", str(self.author), "alternate")
        self.assertEqual(self.dispatch(rng=f"{alternate}..{self.first}"), workdir)
        entry = self.spawn.load_runs()["42-review"]
        patch = subprocess.run(["git", "-C", str(workdir), "diff", entry["diff_rng"]],
                               capture_output=True, check=False)
        self.assertEqual(patch.returncode, 0, patch.stderr.decode())
        self.assertEqual(hashlib.sha256(patch.stdout).hexdigest(), entry["diff_sha256"])


if __name__ == "__main__":
    unittest.main()
