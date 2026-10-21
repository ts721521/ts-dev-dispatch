import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_PATH = (
    ROOT / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts/codex_runtime.py"
)
PROFILES_PATH = RUNTIME_PATH.with_name("config_profiles.py")


def load_runtime():
    spec = importlib.util.spec_from_file_location("codex_dispatch_runtime_test", RUNTIME_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def load_profiles(runtime):
    spec = importlib.util.spec_from_file_location("codex_dispatch_profiles_test", PROFILES_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    previous = sys.modules.get("codex_runtime")
    sys.modules["codex_runtime"] = runtime
    try:
        spec.loader.exec_module(module)
    finally:
        if previous is None:
            sys.modules.pop("codex_runtime", None)
        else:
            sys.modules["codex_runtime"] = previous
    return module


class FakeProcess:
    def __init__(self, lines, returncode=0):
        self.stdout = io.StringIO("".join(lines))
        self.returncode = returncode

    def wait(self):
        return self.returncode


class CodexDispatchRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.isolated_home = tempfile.TemporaryDirectory()
        self.addCleanup(self.isolated_home.cleanup)
        self.env_patch = mock.patch.dict(
            os.environ, {"CODEX_HOME": self.isolated_home.name}
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.runtime = load_runtime()

    def test_config_is_gpt6_only_and_d_does_not_inherit_old_main_model(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            (home / "config.toml").write_text('model = "gpt-5.6-sol"\n', encoding="utf-8")
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
                self.assertEqual(
                    self.runtime.load_config(),
                    {
                        "fast_model": "gpt-6-luna",
                        "standard_model": "gpt-6.1-sol",
                        "strong_model": "gpt-6-astra",
                        "single_model": "gpt-6.1-sol",
                        "modes": {},
                        "sandbox_mode": "workspace-write",
                    },
                )
                saved = self.runtime.save_config({"single_model": "gpt-6-luna"})
                self.assertEqual(saved["single_model"], "gpt-6-luna")
                self.assertTrue((home / "dispatch.json").is_file())

    def test_modes_use_codex_models_and_d_never_escalates(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            (home / "dispatch.json").write_text(
                json.dumps({
                    "fast_model": "gpt-6-luna",
                    "strong_model": "gpt-6-astra",
                    "single_model": "gpt-6.1-sol",
                }),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
                self.assertEqual(self.runtime.worker_route("T0", "tier"), ("gpt-6-luna", 60, "low"))
                self.assertEqual(self.runtime.worker_route("T1", "tier"), ("gpt-6.1-sol", 100, "medium"))
                self.assertEqual(self.runtime.worker_route("T2", "tier"), ("gpt-6.1-sol", 160, "high"))
                self.assertEqual(self.runtime.worker_route("T3", "tier"), ("gpt-6-astra", 120, "high"))
                self.assertEqual(self.runtime.worker_route("T3", "flash-all")[0], "gpt-6-luna")
                self.assertEqual(self.runtime.review_route("flash-all")[0], "gpt-6.1-sol")
                self.assertEqual(self.runtime.review_route("tier", "T3")[0], "gpt-6-astra")
                self.assertEqual(self.runtime.review_route("flash-everything")[0], "gpt-6-luna")
                self.assertEqual(
                    self.runtime.worker_route("T3", "single-model", escalate=True)[0],
                    "gpt-6.1-sol",
                )
                self.assertEqual(self.runtime.review_route("single-model")[0], "gpt-6.1-sol")
                for mode in self.runtime.MODES:
                    for role in self.runtime.ROLES:
                        for tier in ("T0", "T1", "T2", "T3"):
                            model, _, effort = self.runtime.role_route(role, mode, tier)
                            self.assertIn(model, self.runtime.MODELS)
                            self.assertIn(effort, ("low", "medium", "high"))

    def test_explicit_escalation_improves_small_fast_tasks_without_drift_in_d(self):
        with tempfile.TemporaryDirectory() as raw, mock.patch.dict(os.environ, {"CODEX_HOME": raw}):
            self.assertEqual(self.runtime.worker_route("T1", "flash-all", True)[0], "gpt-6.1-sol")
            self.assertEqual(self.runtime.worker_route("T2", "flash-everything", True)[0], "gpt-6-astra")
            self.assertEqual(self.runtime.worker_route("T1", "tier", True)[0], "gpt-6-astra")
            self.assertEqual(self.runtime.worker_route("T3", "single-model", True)[0], "gpt-6.1-sol")

    def test_role_overrides_persist_and_d_remains_single_model(self):
        with tempfile.TemporaryDirectory() as raw, mock.patch.dict(os.environ, {"CODEX_HOME": raw}):
            modes = {"tier": {"reviewer": {"model": "gpt-6.1-sol", "reasoning": "xhigh"}}}
            self.runtime.save_config({"modes": modes})
            self.runtime.save_config({"single_model": "gpt-6-luna"})
            self.assertEqual(self.runtime.review_route("tier"), ("gpt-6.1-sol", 100, "xhigh"))
            before = self.runtime.config_path().read_bytes()
            with self.assertRaises(self.runtime.ConfigError):
                self.runtime.save_config({"modes": {"single-model": {"reviewer": {"model": "gpt-6-astra"}}}})
            self.assertEqual(before, self.runtime.config_path().read_bytes())
            with self.assertRaises(self.runtime.ConfigError):
                self.runtime.build_command("gpt-6-luna", "ultra")

    def test_role_prompt_roundtrip_defaults_validation_and_cli(self):
        custom = "先确认边界，再完成有界实现。"
        modes = {"tier": {"worker": {"prompt": custom},
                          "reviewer": {"prompt": "   "}}}
        saved = self.runtime.save_config({"modes": modes})
        self.assertEqual(saved["modes"]["tier"]["worker"]["prompt"], custom)
        self.assertEqual(self.runtime.role_prompt("worker", "tier"), custom)
        self.assertEqual(
            self.runtime.role_prompt("reviewer", "tier"),
            self.runtime.DEFAULT_ROLE_PROMPTS["reviewer"],
        )
        output = io.StringIO()
        with mock.patch("sys.stdout", output):
            self.assertEqual(
                self.runtime.main(["role-prompt", "--role", "worker", "--mode", "tier"]),
                0,
            )
        self.assertEqual(output.getvalue().strip(), custom)
        with self.assertRaisesRegex(self.runtime.ConfigError, "最多 12000"):
            self.runtime.validate_config({
                "modes": {"tier": {"worker": {"prompt": "x" * 12001}}}
            })

    def test_personal_profile_save_does_not_activate_and_load_migrates_models(self):
        profiles = load_profiles(self.runtime)
        self.runtime.save_config({"single_model": "gpt-6-luna"})
        active_before = self.runtime.config_path().read_bytes()
        record = profiles.save_profile("日常开发", "tier", self.runtime.load_config())
        self.assertEqual(self.runtime.config_path().read_bytes(), active_before)
        library = profiles.profiles_path()
        raw = json.loads(library.read_text(encoding="utf-8"))
        raw[0]["config"]["fast_model"] = "gpt-5.6-luna"
        library.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        loaded = profiles.load_profiles()
        self.assertEqual(loaded[0]["id"], record["id"])
        self.assertEqual(loaded[0]["config"]["fast_model"], "gpt-6-luna")
        self.assertEqual(self.runtime.config_path().read_bytes(), active_before)

    def test_personal_profile_rename_delete_and_unique_names(self):
        profiles = load_profiles(self.runtime)
        first = profiles.save_profile("项目甲", "tier", self.runtime.load_config())
        renamed = profiles.save_profile(
            "项目乙", "flash-all", self.runtime.load_config(), first["id"]
        )
        self.assertEqual((renamed["name"], renamed["mode"]), ("项目乙", "flash-all"))
        with self.assertRaisesRegex(self.runtime.ConfigError, "名称已存在"):
            profiles.save_profile("项目乙", "tier", self.runtime.load_config())
        profiles.delete_profile(first["id"])
        self.assertEqual(profiles.load_profiles(), [])

    def test_existing_model_config_migrates_without_rewriting_mode_or_main_config(self):
        with tempfile.TemporaryDirectory() as raw, mock.patch.dict(os.environ, {"CODEX_HOME": raw}):
            target = Path(raw) / "dispatch.json"
            original = '{"fast_model":"gpt-5.6-luna","single_model":"gpt-5.6-sol"}'
            target.write_text(original, encoding="utf-8")
            with mock.patch("sys.stderr", new_callable=io.StringIO) as notice:
                cfg = self.runtime.load_config()
            self.assertEqual(cfg["fast_model"], "gpt-6-luna")
            self.assertEqual(cfg["single_model"], "gpt-6.1-sol")
            self.assertIn("gpt-5.6", notice.getvalue())
            self.assertEqual(target.read_text(encoding="utf-8"), original)
            self.runtime.save_config({})
            self.assertNotIn("gpt-5.6", target.read_text(encoding="utf-8"))
            self.assertFalse((Path(raw) / "config.toml").exists())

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

    def test_run_update_rejects_invalid_ledger_without_changing_original_or_backup(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            ledger = root / "runs.json"
            backup = root / "runs.json.bak"
            backup.write_bytes(b"existing-backup")
            for content in (b"{broken", b"[]", b"null", b'"text"', b"\xff"):
                with self.subTest(content=content):
                    ledger.write_bytes(content)
                    before = {p.name: p.read_bytes() for p in root.iterdir()}
                    with self.assertRaisesRegex(RuntimeError, "ledger"):
                        self.runtime.update_run(ledger, "42", {"status": "failed"})
                    self.assertEqual(
                        {p.name: p.read_bytes() for p in root.iterdir()}, before
                    )

    def test_run_update_rejects_read_error_without_treating_it_as_missing(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            ledger = root / "runs.json"
            original = b'{"old":{"pid":17}}'
            ledger.write_bytes(original)
            with mock.patch.object(Path, "read_text", side_effect=PermissionError("synthetic")):
                with self.assertRaisesRegex(RuntimeError, "ledger"):
                    self.runtime.update_run(ledger, "42", {"status": "failed"})
            self.assertEqual(ledger.read_bytes(), original)
            self.assertEqual([p.name for p in root.iterdir()], ["runs.json"])

    def test_run_update_creates_missing_ledger_and_preserves_other_valid_records(self):
        with tempfile.TemporaryDirectory() as raw:
            ledger = Path(raw) / "new-parent/runs.json"
            self.runtime.update_run(ledger, "42", {"pid": 42, "status": "running"})
            self.runtime.update_run(ledger, "43", {"pid": 43})
            self.runtime.update_run(ledger, "42", {"status": "completed"})
            self.assertEqual(json.loads(ledger.read_text(encoding="utf-8")), {
                "42": {"pid": 42, "status": "completed"}, "43": {"pid": 43}
            })

    def test_command_preserves_authorized_sandbox_and_openai_provider(self):
        command = self.runtime.build_command("gpt-6.1-sol", "high")
        self.assertEqual(Path(command[0]).name, "codex.exe" if os.name == "nt" else "codex")
        self.assertEqual(command[1], "exec")
        self.assertEqual(command[-1], "-")
        self.assertIn("workspace-write", command)
        self.assertIn('model_provider="openai"', command)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", command)
        resumed = self.runtime.build_command("gpt-6.1-sol", "high", "thread-123")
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
                cwd=root, model="gpt-6.1-sol", reasoning="high", popen=fake_popen,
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
                cwd=root, model="gpt-6.1-sol", reasoning="high", popen=fake_popen,
            )
            self.assertEqual(rc, 1)
            record = json.loads(runs.read_text(encoding="utf-8"))["7"]
            self.assertEqual(record["status"], "failed")
            self.assertEqual(record["error"], "bad model")


if __name__ == "__main__":
    unittest.main()
