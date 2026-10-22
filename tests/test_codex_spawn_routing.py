import contextlib
import importlib.util
import io
import json
import os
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
        validate.assert_not_called()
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
             mock.patch.object(self.spawn, "_diff_fingerprint",
                               return_value=("abc", "1 file changed", "main..branch")), \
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

    @contextlib.contextmanager
    def review_fixture(self, *, paths="", runs=None):
        root = Path(self.isolated_home.name)
        (root / "_dispatch").mkdir(exist_ok=True)
        receipt = {"id": 7, "body": "## 工单 #42 交付回执\ncomplete"}
        output = io.StringIO()

        def prepare(branch, workers_root):
            workdir = workers_root / branch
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
                "_diff_fingerprint": {"return_value": ("abc", "1 file", "main..branch")},
                "_review_quota_state": {"return_value": {}},
                "_review_quota_consume": {}, "_mark_dispatched": {},
                "prepare_worktree": {"side_effect": prepare},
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
            self.assertEqual(cmd[cmd.index("--fallback-model") + 1], "gpt-6.1-sol")
            entry = self.spawn.load_runs()["42-review"]
            self.assertEqual((entry["model"], entry["thought"]), ("gpt-6-sol", "xhigh"))

    def test_review_cli_invalid_and_missing_values_fail_before_any_dispatch(self):
        for args in (("--model", "unknown"), ("--model",), ("--model", "--dry-run"),
                     ("--thought", "ultra"), ("--thought",), ("--typo",),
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
                                 ("gpt-6.1-sol", "medium", "42-review"))
                launches.assert_not_called()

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
            self.assertEqual([e["model"] for e in entries], ["gpt-6-astra", "gpt-6.1-sol"])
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
            self.spawn.codex_runtime.save_config({"standard_model": "gpt-6-astra"})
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


if __name__ == "__main__":
    unittest.main()
