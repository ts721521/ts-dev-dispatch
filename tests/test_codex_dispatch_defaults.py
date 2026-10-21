"""Issue #1382: observable dispatch defaults, with no live service mutations."""
import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.test_codex_spawn_routing import SCRIPTS, load_spawn


def load_api():
    spec = importlib.util.spec_from_file_location("dispatch_defaults_api", SCRIPTS / "api.py")
    module = importlib.util.module_from_spec(spec)
    with mock.patch("subprocess.run", return_value=SimpleNamespace(stdout="password=test-only\n")):
        spec.loader.exec_module(module)
    return module


class DispatchDefaultsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        env = mock.patch.dict(os.environ, {"CODEX_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        self.spawn = load_spawn()
        self.runtime = self.spawn.codex_runtime
        self.api = load_api()
        self.catalog()
        self.issue = {"state": "open", "labels": [{"name": "T1"}],
                      "body": "bounded task; branch `t1382-work`"}

    def catalog(self, age=0, models=None):
        (self.home / "models_cache.json").write_text(json.dumps({
            "fetched_at": (datetime.now(timezone.utc) - timedelta(days=age)).isoformat(),
            "models": [{"slug": m, "visibility": "list"}
                       for m in (self.runtime.MODELS if models is None else models)],
        }), encoding="utf-8")

    def test_sandbox_default_explicit_values_and_resume(self):
        with mock.patch.object(self.runtime, "codex_executable", return_value="codex"):
            for sandbox in ("read-only", "workspace-write", "danger-full-access"):
                self.runtime.save_config({"sandbox_mode": sandbox})
                command = self.runtime.build_command(self.runtime.DEFAULT_MODEL, "medium")
                self.assertEqual(command[command.index("--sandbox") + 1], sandbox)
                resumed = self.runtime.build_command(self.runtime.DEFAULT_MODEL, "medium", "thread")
                self.assertIn(f'sandbox_mode="{sandbox}"', resumed)
            for bad in (None, "full-access", [], 1):
                with self.subTest(bad=bad), self.assertRaises(self.runtime.ConfigError):
                    self.runtime.validate_config({"sandbox_mode": bad})
            self.runtime.save_config({"standard_model": self.runtime.DEFAULT_MODEL})
            self.assertEqual(self.runtime.load_config()["sandbox_mode"], "danger-full-access")

    def test_model_check_rejects_stale_missing_corrupt_and_override(self):
        checker = self.spawn.model_check
        checker.require_models(self.home, self.runtime.DEFAULT_MODEL)
        for raw in ("{}", "{", '{"fetched_at":"2026-10-21","models":[]}'):
            (self.home / "models_cache.json").write_text(raw, encoding="utf-8")
            with self.assertRaises(self.runtime.ConfigError):
                checker.require_models(self.home, self.runtime.DEFAULT_MODEL)
        (self.home / "models_cache.json").unlink()
        with self.assertRaises(self.runtime.ConfigError):
            checker.require_models(self.home, self.runtime.DEFAULT_MODEL)
        self.catalog(age=2)
        with self.assertRaises(self.runtime.ConfigError):
            checker.require_models(self.home, self.runtime.DEFAULT_MODEL)
        # Old Sol is supported but not configured; selecting it must still check visibility.
        self.catalog(models=[m for m in self.runtime.MODELS if m != "gpt-6-sol"])
        with self.assertRaises(self.runtime.ConfigError):
            checker.require_models(self.home, "gpt-6-sol")

    @contextlib.contextmanager
    def launch_fixture(self, review=False):
        work = self.home / "t1382-work"
        work.mkdir(exist_ok=True)
        (self.home / "_dispatch").mkdir(exist_ok=True)
        self.spawn.RUNS = self.home / "runs.json"
        self.spawn.WORKERS_ROOT = self.home
        events = []
        def gitea(method, path, payload=None):
            if path.endswith("comments?limit=50"):
                return [{"id": 1, "body": "## 工单 #1382 交付回执\nevidence"}]
            if path.endswith("labels?limit=100"):
                return [{"id": 1, "name": "S-执行中"}, {"id": 2, "name": "T1"}]
            if method == "PUT":
                events.append(("label", payload))
                return []
            return self.issue
        def launch(*args, **kwargs):
            events.append(("launch", None))
            return SimpleNamespace(pid=12345)
        with contextlib.ExitStack() as stack:
            for name, kwargs in {
                "is_peak": {"return_value": False},
                "gitea": {"side_effect": gitea},
                "prepare_worktree": {"return_value": work},
                "_popen_detached": {"side_effect": launch},
                "_ensure_hud": {},
                "_diff_fingerprint": {"return_value": ("abc", "1 file", "main..branch")},
                "_review_quota_state": {"return_value": {}},
                "_review_quota_consume": {},
                "build_review_prompt": {"return_value": "review"},
            }.items():
                stack.enter_context(mock.patch.object(self.spawn, name, **kwargs))
            stack.enter_context(mock.patch.object(self.spawn.dispatch_mode, "load_mode",
                                                 return_value={"mode": "tier"}))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            yield events

    def test_worker_and_reviewer_mark_only_after_successful_launch(self):
        for review in (False, True):
            with self.subTest(review=review), self.launch_fixture(review) as events:
                if review:
                    self.spawn.cmd_review(1382, False, None)
                else:
                    self.spawn.cmd_spawn(1382, False, None, None, None, None)
                self.assertEqual(events, [("launch", None), ("label", {"labels": [2, 1]})])
                self.spawn.RUNS.unlink()

    def test_catalog_failure_prevents_worker_and_review_side_effects(self):
        self.catalog(age=2)
        for review in (False, True):
            with self.launch_fixture(review) as events, \
                 mock.patch.object(self.spawn, "prepare_worktree") as prepare:
                with self.assertRaises(self.runtime.ConfigError):
                    if review:
                        self.spawn.cmd_review(1382, False, None)
                    else:
                        self.spawn.cmd_spawn(1382, False, None, None, None, None)
                self.assertEqual(events, [])
                prepare.assert_not_called()
                self.assertFalse(self.spawn.RUNS.exists())

    def test_dry_run_and_launch_failure_never_label(self):
        for review in (False, True):
            for dry in (False, True):
                with self.subTest(review=review, dry=dry), self.launch_fixture(review) as events, \
                     mock.patch.object(self.spawn, "_popen_detached", side_effect=OSError("launch")):
                    def invoke(review=review, dry=dry):
                        if review:
                            self.spawn.cmd_review(1382, dry, None)
                        else:
                            self.spawn.cmd_spawn(1382, dry, None, None, None, None)
                    if dry:
                        invoke()
                    else:
                        with self.assertRaises(OSError):
                            invoke()
                    self.assertEqual(events, [])
                    self.spawn.RUNS.unlink(missing_ok=True)

    def test_review_state_is_held_and_label_failure_is_visible(self):
        self.spawn.RUNS = self.home / "runs.json"
        with mock.patch.object(self.spawn, "gitea", side_effect=[
            [{"id": 1, "name": "S-执行中"}], {"labels": [{"name": "S-审查"}]}]) as api:
            self.spawn._mark_dispatched(1382)
            self.assertEqual(api.call_count, 2)
            self.assertEqual(self.spawn.load_runs()["1382"]["labelHeld"], "S-审查")
        out = io.StringIO()
        with mock.patch.object(self.spawn, "_set_state_label", side_effect=OSError("offline")), \
             contextlib.redirect_stdout(out):
            self.spawn._mark_dispatched(1382)
        self.assertIn("WARN", out.getvalue())

    def test_status_handles_review_only_metadata_and_missing_logs(self):
        for log in (None, "", str(self.home / "missing"), str(self.home)):
            entry = {"chain": "全链"}
            if log is not None:
                entry["log"] = log
            out = io.StringIO()
            with mock.patch.object(self.spawn, "load_runs", return_value={"1382": entry}), \
                 mock.patch.object(self.spawn.subprocess, "run", return_value=SimpleNamespace(stdout="")), \
                 contextlib.redirect_stdout(out):
                self.spawn.cmd_status(1382)
            self.assertIn("#1382 [unknown", out.getvalue())

    def test_empty_and_non_json_success_bodies_preserve_http_status(self):
        for body in (b"", b"   ", b"OK"):
            response = mock.MagicMock()
            response.__enter__.return_value.status = 200
            response.__enter__.return_value.read.return_value = body
            with mock.patch.object(self.api.urllib.request, "urlopen", return_value=response):
                status, _ = self.api.api("POST", "/merge", {})
            self.assertEqual(status, 200)

    def merge_fixture(self, statuses, *, merged_on_success=True, mergeable=None):
        posts = []
        def api(method, path, payload=None):
            if method == "GET":
                return 200, {"merged": merged_on_success and posts[-1] == 200,
                             "mergeable": mergeable}
            posts.append(statuses[min(len(posts), len(statuses) - 1)])
            return posts[-1], {}
        return api, posts

    def test_merge_command_retries_405_and_deploys_only_after_merged_readback(self):
        api, posts = self.merge_fixture([405, 405, 405, 200])
        with mock.patch.object(self.api, "api", side_effect=api), \
             mock.patch.object(self.api.time, "sleep") as sleep, \
             mock.patch.object(self.api, "_auto_deploy") as deploy:
            self.api.cmd_merge("1382")
        self.assertEqual(posts, [405, 405, 405, 200])
        self.assertEqual(sleep.call_args_list, [mock.call(15)] * 3)
        deploy.assert_called_once()

    def test_persistent_405_reports_structural_rejection(self):
        for mergeable in (None, False, True):
            api, posts = self.merge_fixture([405], mergeable=mergeable)
            with mock.patch.object(self.api, "api", side_effect=api), \
                 mock.patch.object(self.api.time, "sleep") as sleep, \
                 mock.patch.object(self.api, "_log_merge_fail") as log, \
                 mock.patch.object(self.api, "_auto_deploy") as deploy:
                with self.assertRaisesRegex(self.api.MergeHanging, "结构性拒绝"):
                    self.api.cmd_merge("1382")
                self.assertEqual(len(posts), 4)
                self.assertEqual(sleep.call_args_list, [mock.call(15)] * 3)
                log.assert_called_once()
                deploy.assert_not_called()

    def test_http_200_without_merged_is_not_success_or_reposted(self):
        api, posts = self.merge_fixture([200], merged_on_success=False)
        with mock.patch.object(self.api, "api", side_effect=api), \
             mock.patch.object(self.api, "_log_merge_fail"), \
             mock.patch.object(self.api, "_auto_deploy") as deploy:
            with self.assertRaisesRegex(self.api.MergeHanging, "PR.merged 未确认"):
                self.api.cmd_merge("1382")
            self.assertEqual(posts, [200])
            deploy.assert_not_called()


if __name__ == "__main__":
    unittest.main()
