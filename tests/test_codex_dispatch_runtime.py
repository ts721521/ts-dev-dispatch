import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_PATH = (
    ROOT / "platforms/codex/mb-dispatch-any/source/pkg/mb-dispatch/scripts/codex_runtime.py"
)


def load_runtime():
    spec = importlib.util.spec_from_file_location("codex_dispatch_runtime_test", RUNTIME_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class FakeProcess:
    def __init__(self, lines, returncode=0):
        self.stdout = io.StringIO("".join(lines))
        self.returncode = returncode

    def wait(self):
        return self.returncode


class CodexDispatchRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.runtime = load_runtime()

    def test_config_is_codex_only_and_defaults_single_to_codex_config(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            (home / "config.toml").write_text('model = "gpt-5.6-sol"\n', encoding="utf-8")
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
                self.assertEqual(
                    self.runtime.load_config(),
                    {
                        "fast_model": "gpt-5.6-luna",
                        "strong_model": "gpt-6-astra",
                        "single_model": "gpt-5.6-sol",
                    },
                )
                saved = self.runtime.save_config({"single_model": "gpt-5.5"})
                self.assertEqual(saved["single_model"], "gpt-5.5")
                self.assertTrue((home / "dispatch.json").is_file())

    def test_modes_use_codex_models_and_d_never_escalates(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            (home / "dispatch.json").write_text(
                json.dumps({
                    "fast_model": "gpt-fast-codex",
                    "strong_model": "gpt-strong-codex",
                    "single_model": "gpt-one-codex",
                }),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
                self.assertEqual(self.runtime.worker_route("T0", "tier")[0], "gpt-fast-codex")
                self.assertEqual(self.runtime.worker_route("T3", "tier")[0], "gpt-strong-codex")
                self.assertEqual(self.runtime.worker_route("T3", "flash-all")[0], "gpt-fast-codex")
                self.assertEqual(self.runtime.review_route("flash-all")[0], "gpt-strong-codex")
                self.assertEqual(self.runtime.review_route("flash-everything")[0], "gpt-fast-codex")
                self.assertEqual(
                    self.runtime.worker_route("T3", "single-model", escalate=True)[0],
                    "gpt-one-codex",
                )
                self.assertEqual(self.runtime.review_route("single-model")[0], "gpt-one-codex")

    def test_invalid_json_or_non_codex_model_is_rejected(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            dispatch = home / "dispatch.json"
            dispatch.write_text("{broken", encoding="utf-8")
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
                with self.assertRaises(self.runtime.ConfigError):
                    self.runtime.load_config()
                dispatch.write_text(
                    json.dumps({"single_model": "deepseek-flash"}), encoding="utf-8"
                )
                with self.assertRaises(self.runtime.ConfigError):
                    self.runtime.load_config()

    def test_command_uses_stdin_safe_sandbox_and_openai_provider(self):
        command = self.runtime.build_command("gpt-5.6-sol", "high")
        self.assertEqual(Path(command[0]).name, "codex.exe" if os.name == "nt" else "codex")
        self.assertEqual(command[1], "exec")
        self.assertEqual(command[-1], "-")
        self.assertIn("workspace-write", command)
        self.assertIn('model_provider="openai"', command)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", command)
        resumed = self.runtime.build_command("gpt-5.6-sol", "high", "thread-123")
        self.assertEqual(resumed[1:4], ["exec", "resume", "thread-123"])
        self.assertEqual(resumed[-1], "-")
        self.assertIn('sandbox_mode="workspace-write"', resumed)

    def test_runner_records_thread_and_completion_without_putting_prompt_in_argv(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            prompt = root / "prompt.txt"
            log = root / "session.log"
            runs = root / "runs.json"
            prompt.write_text("x" * 50000, encoding="utf-8")
            runs.write_text(
                json.dumps({"42": {"status": "running", "pid": 123}}), encoding="utf-8"
            )
            calls = []

            def fake_popen(command, **kwargs):
                calls.append((command, kwargs))
                return FakeProcess([
                    '{"type":"thread.started","thread_id":"abc-123"}\n',
                    '{"type":"turn.completed"}\n',
                ])

            rc = self.runtime.run_worker(
                prompt_file=prompt, log_path=log, runs_path=runs, runs_key="42",
                cwd=root, model="gpt-5.6-sol", reasoning="high", popen=fake_popen,
            )
            self.assertEqual(rc, 0)
            self.assertNotIn("x" * 100, " ".join(calls[0][0]))
            self.assertEqual(calls[0][0][-1], "-")
            record = json.loads(runs.read_text(encoding="utf-8"))["42"]
            self.assertEqual(record["sessionId"], "abc-123")
            self.assertEqual(record["status"], "completed")
            self.assertEqual(record["exitCode"], 0)

    def test_turn_failed_wins_over_an_earlier_completed_event(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            prompt, log, runs = root / "prompt.txt", root / "log", root / "runs.json"
            prompt.write_text("work", encoding="utf-8")
            runs.write_text(json.dumps({"7": {"pid": 7}}), encoding="utf-8")

            def fake_popen(command, **kwargs):
                return FakeProcess([
                    '{"type":"turn.completed"}\n',
                    '{"type":"turn.failed","message":"bad model"}\n',
                ])

            rc = self.runtime.run_worker(
                prompt_file=prompt, log_path=log, runs_path=runs, runs_key="7",
                cwd=root, model="gpt-5.6-sol", reasoning="high", popen=fake_popen,
            )
            self.assertEqual(rc, 1)
            record = json.loads(runs.read_text(encoding="utf-8"))["7"]
            self.assertEqual(record["status"], "failed")
            self.assertEqual(record["error"], "bad model")


if __name__ == "__main__":
    unittest.main()
