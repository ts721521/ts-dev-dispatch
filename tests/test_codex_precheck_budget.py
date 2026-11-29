"""The branch being checked selects a bounded whole-gate timeout."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "platforms/codex/dev-dispatch/source"


def load_precheck(path):
    spec = importlib.util.spec_from_file_location("budget_precheck", path)
    module = importlib.util.module_from_spec(spec)
    with patch.object(sys, "stdout"):
        spec.loader.exec_module(module)
    return module


class PrecheckBudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.gate = self.root / "tools/check_gate.py"
        self.gate.parent.mkdir()
        self.gate.write_text("print('[PASS] real child')\n", encoding="utf-8")
        self.config = self.root / ".codex-dispatch.json"
        self.precheck = load_precheck(SOURCE / "pkg/mb-dispatch/scripts/precheck.py")

    def write_config(self, value):
        self.config.write_text(json.dumps(value), encoding="utf-8")

    def test_default_and_explicit_bounded_budgets(self):
        for config, expected in (
            (None, 600), ({}, 600), ({"project_label": "demo"}, 600),
            ({"gate_timeout_seconds": 600}, 600),
            ({"gate_timeout_seconds": 7200}, 7200),
            ({"gate_timeout_seconds": 14400}, 14400),
        ):
            with self.subTest(config=config):
                if config is not None:
                    self.write_config(config)
                with patch.object(self.precheck.gate_job, "run") as run:
                    run.return_value = subprocess.CompletedProcess([], 0, "", "")
                    self.assertTrue(self.precheck._run_gates(self.root)[0])
                self.assertEqual(run.call_args.kwargs["timeout"], expected)
                self.assertEqual(run.call_args.kwargs["cwd"], self.root)
                self.assertEqual(run.call_args.args[0][-1], str(self.gate))
                self.assertEqual(run.call_args.args[0][0], sys.executable)

    def test_invalid_config_fails_before_launch(self):
        invalid = [True, False, None, "7200", 7200.0, 0, -1, 599, 14401, [], {}]
        for value in invalid:
            with self.subTest(value=value):
                self.write_config({"gate_timeout_seconds": value})
                with patch.object(self.precheck.gate_job, "run") as run:
                    ok, note, _tail = self.precheck._run_gates(self.root)
                self.assertFalse(ok)
                self.assertIn("gate_timeout_seconds", note)
                run.assert_not_called()

    def test_malformed_or_non_object_config_fails_closed(self):
        for raw in ('{"gate_timeout_seconds":', "[]", "null", "true"):
            with self.subTest(raw=raw):
                self.config.write_text(raw, encoding="utf-8")
                with patch.object(self.precheck.gate_job, "run") as run:
                    self.assertFalse(self.precheck._run_gates(self.root)[0])
                run.assert_not_called()

    def test_unreadable_config_fails_closed(self):
        self.config.mkdir()
        with patch.object(self.precheck.gate_job, "run") as run:
            self.assertFalse(self.precheck._run_gates(self.root)[0])
        run.assert_not_called()

    def test_real_child_success_and_failure_are_preserved(self):
        self.write_config({"gate_timeout_seconds": 7200})
        self.assertTrue(self.precheck._run_gates(self.root)[0])
        self.gate.write_text("print('[FAIL] 门1/LINT: deliberate')\nraise SystemExit(7)\n", encoding="utf-8")
        ok, note, _tail = self.precheck._run_gates(self.root)
        self.assertFalse(ok)
        self.assertIn("[FAIL] 门1/LINT: deliberate", note)

    def test_timeout_is_not_swallowed(self):
        self.write_config({"gate_timeout_seconds": 7200})
        expired = subprocess.TimeoutExpired(["check_gate.py"], 7200, output="partial")
        with (
            patch.object(self.precheck.gate_job, "run", side_effect=expired) as run,
            self.assertRaises(subprocess.TimeoutExpired) as raised,
        ):
            self.precheck._run_gates(self.root)
        self.assertIs(raised.exception, expired)
        self.assertEqual(run.call_args.kwargs["timeout"], 7200)

    def test_no_gate_keeps_existing_skip_behavior(self):
        self.gate.unlink()
        with patch.object(self.precheck.gate_job, "run") as run:
            self.assertTrue(self.precheck._run_gates(self.root)[0])
        run.assert_not_called()

    def test_gate_profile_auto_standard_and_strict_resolution(self):
        with patch.object(self.precheck, "_IN_SELF_TEST", False):
            # Repo has tools/check_gate.py but no knowledge/ -> auto resolves to standard
            self.assertEqual(self.precheck.resolve_gate_profile(self.root), "standard")
            (self.root / "knowledge").mkdir()
            # Repo has both knowledge/ and tools/check_gate.py -> auto resolves to strict
            self.assertEqual(self.precheck.resolve_gate_profile(self.root), "strict")
            self.write_config({"gate_profile": "standard"})
            self.assertEqual(self.precheck.resolve_gate_profile(self.root), "standard")
            self.write_config({"gate_profile": "invalid"})
            self.assertFalse(self.precheck._run_gates(self.root)[0])


if __name__ == "__main__":
    unittest.main()
