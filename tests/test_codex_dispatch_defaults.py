"""Issue #1382: observable dispatch defaults, with no live service mutations."""
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

from tests.test_codex_spawn_routing import SCRIPTS, load_spawn


def load_api():
    spec = importlib.util.spec_from_file_location("dispatch_defaults_api", SCRIPTS / "api.py")
    module = importlib.util.module_from_spec(spec)
    with mock.patch("subprocess.run", return_value=SimpleNamespace(stdout="password=test-only\n")):
        spec.loader.exec_module(module)
    return module


@contextlib.contextmanager
def patrol_platform_dependencies():
    missing = object()
    original = sys.modules.get("msvcrt", missing)
    try:
        try:
            __import__("msvcrt")
        except ImportError:
            stub = ModuleType("msvcrt")
            stub.LK_NBLCK = 1
            stub.LK_UNLCK = 0

            def unsupported_lock(*_args, **_kwargs):
                raise RuntimeError("Windows-only lock stub cannot perform OS operations")

            stub.locking = unsupported_lock
            sys.modules["msvcrt"] = stub
        yield
    finally:
        if original is missing:
            sys.modules.pop("msvcrt", None)
        else:
            sys.modules["msvcrt"] = original


def load_script(name):
    spec = importlib.util.spec_from_file_location(
        f"dispatch_defaults_{name}", SCRIPTS / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(SCRIPTS))
    try:
        dependencies = (
            patrol_platform_dependencies() if name == "patrol" else contextlib.nullcontext()
        )
        with dependencies:
            spec.loader.exec_module(module)
    finally:
        sys.path.pop(0)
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

    def test_patrol_logic_loads_without_windows_lock_module_and_restores_import_state(self):
        missing = object()
        original = sys.modules.get("msvcrt", missing)
        with mock.patch.dict(sys.modules, {"msvcrt": None}):
            patrol = load_script("patrol")
            self.assertIsNone(sys.modules["msvcrt"])
        self.assertIs(sys.modules.get("msvcrt", missing), original)
        with self.assertRaisesRegex(RuntimeError, "Windows-only lock stub"):
            patrol.msvcrt.locking(1, patrol.msvcrt.LK_NBLCK, 1)

    def test_review_report_header_accepts_only_legacy_or_supported_fallback_shape(self):
        report = load_script("review_report")
        self.assertTrue(report.is_review_report("### T3 预审报告\n正文"))
        self.assertTrue(report.is_review_report("### T3 预审报告（勘误：§2）\n正文"))
        self.assertTrue(report.is_review_report(
            "### T3 预审报告 · 工单 #1435 · reviewer-a\n正文"
        ))
        self.assertTrue(report.is_review_report(
            "[FALLBACK MODEL: gpt-6.1-sol]\n### T3 预审报告\n正文"
        ))
        for body in (
            "前言\n[FALLBACK MODEL: gpt-6.1-sol]\n### T3 预审报告",
            "[FALLBACK MODEL: unknown]\n### T3 预审报告\n正文",
            "[FALLBACK MODEL: gpt-6.1-sol]\n### T3 报告\n正文",
            "[FALLBACK MODEL: gpt-6.1-sol]\n正文含 ### T3 预审报告",
        ):
            with self.subTest(body=body):
                self.assertFalse(report.is_review_report(body))

    def test_fallback_report_satisfies_precheck_enforce_t3_and_other_consumers(self):
        precheck = load_script("precheck")
        patrol = load_script("patrol")
        huddata = load_script("huddata")
        sha = "a" * 64
        body = (
            "[FALLBACK MODEL: gpt-6.1-sol]\n"
            "### T3 预审报告\n"
            f"diff-sha256: {sha}\n"
        )
        comments = [{"body": body}]
        out = {}
        with (
            mock.patch.object(precheck, "_resolve_rng", return_value=("base..head", "test")),
            mock.patch.object(precheck, "_rev_exists", return_value=True),
            mock.patch.object(precheck, "_git", side_effect=lambda _a, *args, **_k: (
                "1" if args[:2] == ("rev-list", "--count") else
                "tools/check_gate.py" if args[:2] == ("diff", "base..head")
                and args[-1] == "--name-only" else ""
            )),
            mock.patch.object(precheck, "_diff_stats", return_value=(10, "1 file", sha)),
            mock.patch.object(precheck, "_extract_branch", return_value={}),
            mock.patch.object(precheck, "_make_indexable"),
            mock.patch.object(precheck, "_ruff_changed", return_value=[]),
            mock.patch.object(precheck, "merge_probe", return_value=(True, [])),
            mock.patch.object(precheck, "_fetch_comments", return_value=comments),
        ):
            rendered, red = precheck.run_precheck(
                1435, "t1431-review-routing", anchor=self.home, gates=False,
                do_fetch=False, receipt_body="", tier="T1", out=out,
                enforce_t3=True, waiver_state="open",
            )
        self.assertFalse(red, rendered)
        self.assertEqual(out["t3_bound"], "match")
        self.assertNotIn("全链单无 T3 证据包", rendered)

        with mock.patch.object(patrol, "api", return_value=comments):
            self.assertTrue(patrol._issue_has_t3_report("1435"))
        receipt = {"body": "## 工单 #1435 交付回执\n证据"}
        with mock.patch.object(patrol, "api", return_value=[receipt, *comments]):
            self.assertEqual(patrol._receipt_scan("1435"), (receipt, True))
            self.assertFalse(patrol.is_receipt(
                body + "工单 #1435 交付回执\n", 1435
            ))
        with mock.patch.object(huddata, "_issue_pages", return_value=comments):
            self.assertEqual(huddata.issue_comment_facts("1435"), (True, False))

    def test_patrol_reports_each_expected_dual_seat_failure_even_with_peer_or_report(self):
        patrol = load_script("patrol")
        board = {"1435": {"state": "S-审查", "tier": "T3", "closed": False}}
        top = {
            "chain": "全链",
            "review_keys": ["1435-review-a", "1435-review-b"],
        }
        runs = {
            "1435": top,
            "1435-review-a": {"status": "running", "pid": 101},
        }
        missing = patrol._review_mandatory_lines(
            board, runs, report_scan=lambda _n: True,
            alive_fn=lambda pid, _started=None: pid == 101,
        )
        self.assertEqual(len(missing), 1)
        self.assertIn("REVIEW-SEAT-MISSING #1435 [1435-review-b]", missing[0])

        runs["1435-review-b"] = {"status": "failed", "pid": 102}
        dead = patrol._review_mandatory_lines(
            board, runs, report_scan=lambda _n: True,
            alive_fn=lambda pid, _started=None: pid == 101,
        )
        self.assertEqual(len(dead), 1)
        self.assertIn("REVIEW-SEAT-DEAD #1435 [1435-review-b]", dead[0])

        runs["1435-review-a"] = {"status": "completed", "pid": 101}
        runs["1435-review-b"] = {"status": "completed", "pid": 102}
        no_report = patrol._review_mandatory_lines(
            board, runs, report_scan=lambda _n: False,
            alive_fn=lambda _pid, _started=None: False,
        )
        self.assertEqual(len(no_report), 1)
        self.assertIn("REVIEW-SEAT-DEAD #1435", no_report[0])

    def test_patrol_desk_keys_and_posts_keep_issue_and_dual_seat_identity(self):
        patrol = load_script("patrol")
        missing_a = (
            "REVIEW-SEAT-MISSING #1435 [1435-review-a]——异构双审预期席缺失"
        )
        missing_other = (
            "REVIEW-SEAT-MISSING #1436 [1436-review-a]——异构双审预期席缺失"
        )
        dead_a = "REVIEW-SEAT-DEAD #1435 [1435-review-a]——异构双审预期席失败"
        dead_b = "REVIEW-SEAT-DEAD #1435 [1435-review-b]——异构双审预期席失败"
        self.assertEqual(
            patrol.desk_key(missing_a), "REVIEW-SEAT-MISSING 1435 1435-review-a"
        )
        self.assertEqual(
            patrol.desk_key(missing_other), "REVIEW-SEAT-MISSING 1436 1436-review-a"
        )
        self.assertEqual(
            patrol.desk_key(dead_a), "REVIEW-SEAT-DEAD 1435 1435-review-a"
        )
        self.assertEqual(
            patrol.desk_key(dead_b), "REVIEW-SEAT-DEAD 1435 1435-review-b"
        )
        self.assertEqual(
            patrol.desk_key("REVIEW-SEAT-DEAD #1435——T3 审查席已死"),
            "REVIEW-SEAT-DEAD 1435",
        )

        cfg = self.home / "desk.json"
        ledger = self.home / "desk-ledger.json"
        red = self.home / "desk-red.txt"
        cfg.write_text(json.dumps({"issue": 999}), encoding="utf-8")
        comment = {}
        writes = []

        def fake_api(method, path, payload=None):
            if path.endswith("/issues/999"):
                return {"state": "open"}
            if method == "GET":
                return [comment] if comment else []
            if method == "POST":
                comment.update({"id": 1, "body": payload["body"]})
                writes.append(payload["body"])
                return comment
            if method == "PATCH":
                comment["body"] = payload["body"]
                writes.append(payload["body"])
                return comment
            raise AssertionError((method, path))

        now = 1_800_000_000.0
        for offset, line in enumerate((missing_a, missing_other, dead_a, dead_b)):
            self.assertEqual(patrol.desk_post(
                [line], api_fn=fake_api, now=now + offset,
                config_file=cfg, ledger_file=ledger, red_file=red,
            ), "")
        self.assertEqual(len(writes), 4)
        self.assertEqual(set(json.loads(ledger.read_text(encoding="utf-8"))), {
            "REVIEW-SEAT-MISSING 1435 1435-review-a",
            "REVIEW-SEAT-MISSING 1436 1436-review-a",
            "REVIEW-SEAT-DEAD 1435 1435-review-a",
            "REVIEW-SEAT-DEAD 1435 1435-review-b",
        })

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
        target_repo = self.home / "target-repo"
        target_repo.mkdir(exist_ok=True)
        (self.home / "_dispatch").mkdir(exist_ok=True)
        self.spawn.RUNS = self.home / "runs.json"
        self.spawn.WORKERS_ROOT = self.home
        target = {
            "repo_path": str(target_repo),
            "repo": "synthetic/repo",
            "repo_url": "https://example.invalid/synthetic/repo.git",
            "branch": "t1382-work",
            "default_branch": "main",
        }
        snapshot = {
            "repo_path": str(target_repo),
            "repo": "synthetic/repo",
            "repo_url": "https://example.invalid/synthetic/repo.git",
            "branch": "t1382-work",
            "base_sha": "a" * 40,
            "head_sha": "b" * 40,
            "diff_rng": f"{'a' * 40}..{'b' * 40}",
            "diff_sha256": "c" * 64,
            "diff_stat": "1 file",
        }
        events = []
        def gitea(method, path, payload=None):
            if "/comments?" in path:
                return [{"id": 1, "body": "## 工单 #1382 交付回执\nevidence"}]
            if path.endswith("labels?limit=100"):
                return [{"id": 1, "name": "S-执行中"}, {"id": 2, "name": "T1"}]
            if method == "PUT":
                events.append(("label", payload))
                return []
            return self.issue
        def launch(*args, **kwargs):
            events.append(("heartbeat" if "--heartbeat" in args[0] else "launch", None))
            return SimpleNamespace(pid=12345)
        with contextlib.ExitStack() as stack:
            for name, kwargs in {
                "is_peak": {"return_value": False},
                "gitea": {"side_effect": gitea},
                "prepare_worktree": {"return_value": work},
                "prepare_review_worktree": {"return_value": work},
                "resolve_review_target": {"return_value": target},
                "_freeze_review_target": {"return_value": snapshot},
                "_popen_detached": {"side_effect": launch},
                "_ensure_hud": {},
                "_review_quota_state": {"return_value": {}},
                "_review_quota_consume": {},
                "build_review_prompt": {"return_value": "review"},
                "_recommend_dual": {},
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
                expected = [("launch", None), ("label", {"labels": [2, 1]})]
                self.assertEqual(events, expected if review else [("heartbeat", None)] + expected)
                self.spawn.RUNS.unlink()

    def test_catalog_failure_prevents_worker_and_review_side_effects(self):
        self.catalog(age=2)
        for review in (False, True):
            prepare_name = "prepare_review_worktree" if review else "prepare_worktree"
            with self.launch_fixture(review) as events, \
                 mock.patch.object(self.spawn, prepare_name) as prepare:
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

    def test_dual_review_entries_satisfy_patrol_and_reconcile_with_main_issue(self):
        patrol = load_script("patrol")
        board = {"1382": {"state": "S-审查", "tier": "T3", "closed": False}}
        runs = {
            "1382": {"chain": "全链"},
            "1382-review-a": {"status": "running", "pid": 101,
                              "startedAt": "2026-10-22 09:00:00"},
            "1382-review-b": {"status": "running", "pid": 102,
                              "startedAt": "2026-10-22 09:00:01"},
        }
        lines = patrol._review_mandatory_lines(
            board, runs, report_scan=lambda _n: False,
            alive_fn=lambda pid, _started=None: pid == 102,
        )
        self.assertEqual(lines, [])

        board["1382"].update({"state": "S-已合", "closed": True})
        runs_path = self.home / "patrol-runs.json"
        runs_path.write_text(json.dumps(runs), encoding="utf-8")
        with mock.patch.object(patrol, "RUNS", runs_path), \
             mock.patch.object(patrol, "pid_alive", return_value=False):
            changed, details = patrol.reconcile_runs(board)
        reconciled = json.loads(runs_path.read_text(encoding="utf-8"))
        self.assertEqual(changed, 2)
        self.assertIn("#1382-review-a→merged", details)
        self.assertEqual(reconciled["1382-review-a"]["status"], "merged")
        self.assertEqual(reconciled["1382-review-b"]["status"], "merged")

    def test_accept_terminalizes_running_dual_review_siblings(self):
        runs_path = self.home / "api-runs.json"
        runs_path.write_text(json.dumps({
            "1382": {"status": "running"},
            "1382-review": {"status": "running"},
            "1382-review-a": {"status": "running"},
            "1382-review-b": {"status": "running"},
            "1382-review-x": {"status": "running"},
        }), encoding="utf-8")
        with mock.patch.object(self.api, "RUNS_JSON", runs_path):
            self.api._runs_terminal("1382")
        runs = json.loads(runs_path.read_text(encoding="utf-8"))
        self.assertEqual(runs["1382"]["status"], "merged")
        self.assertEqual(runs["1382-review"]["status"], "merged")
        self.assertEqual(runs["1382-review-a"]["status"], "merged")
        self.assertEqual(runs["1382-review-b"]["status"], "merged")
        self.assertEqual(runs["1382-review-x"]["status"], "running")

    def test_hud_treats_any_live_dual_reviewer_as_review_in_progress(self):
        hud = load_script("huddata")
        store = hud.Store()
        store._board = {
            "1382": {"state": "S-审查", "chain": "全链", "closed": False,
                     "title": "dual review"},
        }
        runs = {
            "1382": {"chain": "全链"},
            "1382-review-a": {"kind": "t3-review", "status": "running",
                              "pid": 201, "model": "gpt-6-astra"},
            "1382-review-b": {"kind": "t3-review", "status": "running",
                              "pid": 202, "model": "gpt-6.1-sol"},
        }
        with mock.patch.object(hud, "load_runs", return_value=runs), \
             mock.patch.object(hud, "refresh_alive_batch"), \
             mock.patch.object(hud, "pid_alive", side_effect=lambda pid: pid == 202):
            store.poll_workers()
        snapshot = store.snapshot()
        self.assertEqual([row["num"] for row in snapshot["tickets"]["review_live"]],
                         ["1382"])
        self.assertEqual(snapshot["review_stat"]["running"], 1)
        self.assertIn("审中", snapshot["tickets"]["review_live"][0]["badge"])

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

    def test_http_200_without_merged_stops_as_unknown_without_reposting(self):
        api, posts = self.merge_fixture([200], merged_on_success=False)
        with mock.patch.object(self.api, "api", side_effect=api), \
             mock.patch.object(self.api.time, "sleep") as sleep, \
             mock.patch.object(self.api, "_log_merge_fail"), \
             mock.patch.object(self.api, "_auto_deploy") as deploy:
            with self.assertRaisesRegex(SystemExit, "结果未知"):
                self.api.cmd_merge("1382")
            self.assertEqual(posts, [200])
            self.assertEqual(sleep.call_args_list, [mock.call(15)] * 3)
            deploy.assert_not_called()

    def accept_merge_fixture(self, status, states, *, expect_unknown=False):
        calls, reads = [], []

        def api(method, path, payload=None):
            calls.append((method, path))
            if path.endswith("/pulls?state=open&limit=50"):
                return 200, [{"number": 1382, "head": {"ref": "t1382-work"}}]
            if method == "POST" and path.endswith("/merge"):
                return status, {}
            if method == "GET" and path.endswith("/pulls/1382"):
                value = states[min(len(reads), len(states) - 1)]
                reads.append(value)
                if isinstance(value, Exception):
                    raise value
                return value
            return 200, {}

        with mock.patch.dict(sys.modules, {
            "precheck": SimpleNamespace(run_precheck=lambda *a, **k: ("green", False)),
            "patrol": SimpleNamespace(issue_tier=lambda n: "T1"),
        }), mock.patch.object(self.api, "api", side_effect=api), \
             mock.patch.object(self.api.time, "sleep") as sleep, \
             mock.patch.object(self.api, "_log_merge_fail"), \
             mock.patch.object(self.api, "_blind_sample_tick"), \
             mock.patch.object(self.api, "_local_merge_fallback", return_value={}) as fallback, \
             mock.patch.object(self.api, "cmd_label") as label, \
             mock.patch.object(self.api, "_runs_terminal") as terminal, \
             mock.patch.object(self.api, "_auto_deploy") as deploy, \
             contextlib.redirect_stdout(io.StringIO()):
            if expect_unknown:
                with self.assertRaisesRegex(SystemExit, "结果未知"):
                    self.api.cmd_accept("1382", "t1382-work", "title", "review")
                label.assert_not_called()
                terminal.assert_not_called()
                deploy.assert_not_called()
                self.assertFalse(any(method == "PATCH" or path.endswith("/comments")
                                     for method, path in calls))
            else:
                self.api.cmd_accept("1382", "t1382-work", "title", "review")
                deploy.assert_called_once()
            return calls, reads, sleep.call_args_list, fallback.call_count

    def test_accept_2xx_waits_for_merged_without_second_write_path(self):
        cases = (
            (200, [(200, {"merged": True})]),
            (204, [(200, {"merged": False}), (200, {"merged": True})]),
            (202, [(200, {"merged": False})] * 3 + [(200, {"merged": True})]),
            (201, [OSError("read failed"), (503, {}), (200, {"merged": True})]),
            (299, [(200, {"merged": True})]),
        )
        for status, states in cases:
            with self.subTest(status=status):
                calls, reads, sleeps, fallback_count = self.accept_merge_fixture(status, states)
                self.assertEqual(sum(path.endswith("/merge") for _, path in calls), 1)
                self.assertEqual(len(reads), len(states))
                self.assertEqual(sleeps, [mock.call(15)] * (len(states) - 1))
                self.assertEqual(fallback_count, 0)

    def test_accept_unconfirmed_2xx_never_falls_back_or_closes(self):
        cases = ((200, (200, {"merged": False})), (204, (200, {})),
                 (201, (200, [])), (299, (200, {"merged": "true"})),
                 (202, (503, {})), (200, OSError("read failed")),
                 (200, ValueError("invalid readback")))
        for status, state in cases:
            with self.subTest(status=status, state=state):
                calls, reads, sleeps, fallback_count = self.accept_merge_fixture(
                    status, [state], expect_unknown=True,
                )
                self.assertEqual(sum(path.endswith("/merge") for _, path in calls), 1)
                self.assertEqual(len(reads), 4)
                self.assertEqual(sleeps, [mock.call(15)] * 3)
                self.assertEqual(fallback_count, 0)

    def test_accept_explicit_non_2xx_can_still_use_local_fallback(self):
        calls, reads, sleeps, fallback_count = self.accept_merge_fixture(
            405, [(200, {"merged": False})],
        )
        self.assertEqual(sum(path.endswith("/merge") for _, path in calls), 4)
        self.assertEqual(len(reads), 4)
        self.assertEqual(sleeps, [mock.call(15)] * 3)
        self.assertEqual(fallback_count, 1)


if __name__ == "__main__":
    unittest.main()
