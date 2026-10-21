import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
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


if __name__ == "__main__":
    unittest.main()
