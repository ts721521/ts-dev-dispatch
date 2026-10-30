"""Real rebase/lock demonstrations plus bounded recovery failure paths."""
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"
sys.path.insert(0, str(SCRIPTS))
from dispatch_lock import file_lock  # noqa: E402
from review_binding import binding  # noqa: E402
from seat_heartbeat import tick, watch  # noqa: E402


def load(name):
    spec = importlib.util.spec_from_file_location(f"t1511_{name}", SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read_metadata(path):
    with path.open("rb") as stream:
        stream.seek(1)  # Windows byte-range locks prohibit reading the locked byte.
        return stream.read()


class FrozenReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.git("init", "-b", "main")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "fixture")
        self.git("config", "core.autocrlf", "false")
        self.git("remote", "add", "origin", "https://example.invalid/fixture.git")
        self.commit("base.md", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-b", "t42-work")
        self.commit("task.md", "task")
        self.git("checkout", "main")
        self.commit("upstream.md", "upstream")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("checkout", "t42-work")
        self.git("rebase", "main")
        self.head = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/remotes/origin/t42-work", "HEAD")
        self.sha = self.digest(f"{self.base}..{self.head}")
        self.runs = self.root / "runs.json"

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), *args],
                                       stderr=subprocess.DEVNULL).decode().strip()

    def commit(self, name, text):
        (self.root / name).write_text(text, encoding="utf-8")
        self.git("add", name)
        self.git("commit", "-m", text)

    def digest(self, rng):
        return hashlib.sha256(subprocess.check_output(
            ["git", "-C", str(self.root), "diff", rng])).hexdigest()

    def bind(self, report):
        return binding(self.root, "t42-work", 42, report, self.runs,
                       lambda root, *args: self.git(*args))

    def test_real_rebase_full_precheck_explicit_and_spawn_baseline(self):
        old = self.digest("origin/main...origin/t42-work")
        self.assertNotEqual(old, self.sha)
        pre = load("precheck")
        report = f"### T3 预审报告\nbase_ref: {self.base}\ndiff-sha256: {self.sha}"
        with patch.object(pre, "RUNS", self.runs):
            meta = {}
            _, red = pre.run_precheck(42, "t42-work", anchor=self.root, gates=False,
                                     do_fetch=False, t3_report=report, comments=[],
                                     receipt_body="", waiver_state="open", out=meta,
                                     enforce_t3=True, tier="T3")
            self.assertFalse(red)
            self.assertEqual(meta["t3_bound"], "match")
        self.runs.write_text(json.dumps({"42-review": {"review_target": {
            "branch": "t42-work", "repo_url": self.git("remote", "get-url", "origin"),
            "base_sha": self.base, "head_sha": self.head, "diff_sha256": self.sha}}}))
        self.assertEqual(self.bind(f"diff-sha256: {self.sha}")[1], self.sha)
        print(f"REBASE old-three-dot={old} frozen={self.sha} E2={meta['t3_bound']}")

    def test_current_head_tampering_cannot_reuse_frozen_right_endpoint(self):
        report = f"diff_rng: {self.base}..{self.head}\ndiff-sha256: {self.sha}"
        self.commit("task.md", "tampered")
        self.git("update-ref", "refs/remotes/origin/t42-work", "HEAD")
        self.assertNotEqual(self.bind(report)[1], self.sha)

    def test_invalid_or_mixed_frozen_metadata_does_not_fallback(self):
        for report in (f"base_ref: main\ndiff-sha256: {self.sha}",
                       f"base_ref: {'0'*40}\ndiff-sha256: {self.sha}",
                       f"diff_rng: main...HEAD\ndiff-sha256: {self.sha}"):
            with self.subTest(report=report), self.assertRaises((ValueError, subprocess.SubprocessError)):
                self.bind(report)
        self.assertIsNone(self.bind(f"diff-sha256: {self.sha}"))

    def test_replaced_spawn_snapshot_cannot_enable_legacy_fallback(self):
        self.runs.write_text(json.dumps({"42-review": {"review_target": {
            "branch": "t42-work", "repo_url": self.git("remote", "get-url", "origin"),
            "base_sha": self.base, "head_sha": self.head, "diff_sha256": "b"*64}}}))
        legacy_sha = self.digest("origin/main...origin/t42-work")
        with self.assertRaisesRegex(ValueError, "stale"):
            self.bind(f"diff-sha256: {legacy_sha}")

    def test_baseline_and_hash_are_from_same_report(self):
        report = (f"### T3 预审报告\ndiff-sha256: {self.sha}\n"
                  f"### T3 预审报告\nbase_ref: {self.base}\ndiff-sha256: {'a'*64}")
        hashes, actual, _ = self.bind(report)
        self.assertNotIn(actual, hashes)


class LockTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def child(self, source):
        env = dict(os.environ, PYTHONPATH=str(SCRIPTS))
        return subprocess.Popen([sys.executable, "-u", "-c", source], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def test_two_processes_different_temp_wait_then_enter(self):
        path = self.root / "gate4c.lock"
        script = ("from pathlib import Path; from dispatch_lock import file_lock; "
                  "import time\n"
                  f"with file_lock(Path({str(path)!r}), poll=.02, announce=print) as waited:\n"
                  " print('acquired', waited, flush=True)\n time.sleep(.25)\n")
        with file_lock(path):
            proc = self.child(script)
            self.assertIn("wait:", proc.stdout.readline())
            self.assertIsNone(proc.poll())
        out, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0, err)
        self.assertIn("acquired", out)
        print("DUAL LOCK wait -> released -> acquired")

    def test_dead_owner_releases_and_stale_pid_is_replaced(self):
        path = self.root / "gate4c.lock"
        proc = self.child("from pathlib import Path; from dispatch_lock import file_lock; import time\n"
                          f"with file_lock(Path({str(path)!r})):\n print('held',flush=True)\n time.sleep(60)")
        try:
            self.assertEqual(proc.stdout.readline().strip(), "held")
            proc.kill()
            proc.communicate(timeout=10)
            with file_lock(path, timeout=.2):
                self.assertEqual(json.loads(read_metadata(path))["pid"], os.getpid())
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
        print("DEAD LOCK kernel released; PID replaced")

    def test_timeout_does_not_steal_live_lock(self):
        path = self.root / "gate4c.lock"
        with file_lock(path):
            with self.assertRaises(TimeoutError):
                with file_lock(path, timeout=.05, poll=.01):
                    self.fail("stole live lock")

    def test_two_formal_prechecks_serialize_full_gate_children(self):
        (self.root / "tools").mkdir()
        events = self.root / "events.txt"
        (self.root / "tools/check_gate.py").write_text(
            "from pathlib import Path\nimport os,time\n"
            f"p=Path({str(events)!r})\n"
            "with p.open('a') as f: f.write(f'enter {os.getpid()}\\n')\n"
            "time.sleep(.4)\n"
            "with p.open('a') as f: f.write(f'exit {os.getpid()}\\n')\n", encoding="utf-8")
        script = ("from pathlib import Path\nimport precheck\n"
                  f"precheck.GATE4C_LOCK=Path({str(self.root / 'gate4c.lock')!r})\n"
                  f"ok,note,_=precheck._run_gates(Path({str(self.root)!r}))\n"
                  "print(note,flush=True)\nraise SystemExit(0 if ok else 1)")
        processes = [self.child(script) for _ in range(2)]
        for proc in processes:
            out, err = proc.communicate(timeout=20)
            self.assertEqual(proc.returncode, 0, err)
            self.assertIn("PASS", out)
        rows = events.read_text().splitlines()
        self.assertEqual([r.split()[0] for r in rows], ["enter", "exit", "enter", "exit"])
        self.assertEqual(rows[0].split()[1], rows[1].split()[1])
        print("FORMAL GATES serialized: " + ", ".join(rows))

    @unittest.skipUnless(os.name == "nt", "Windows Job Object process-tree contract")
    def test_killed_precheck_cannot_leave_a_gate_child_running(self):
        (self.root / "tools").mkdir()
        pidfile = self.root / "child.pid"
        (self.root / "tools/check_gate.py").write_text(
            "from pathlib import Path\nimport os,time\n"
            f"Path({str(pidfile)!r}).write_text(str(os.getpid()))\n"
            "time.sleep(30)\n", encoding="utf-8")
        script = ("from pathlib import Path\nimport precheck\n"
                  f"precheck.GATE4C_LOCK=Path({str(self.root / 'gate4c.lock')!r})\n"
                  f"precheck._run_gates(Path({str(self.root)!r}))")
        proc = self.child(script)
        pre = load("precheck")
        try:
            deadline = time.monotonic() + 15
            while not pidfile.exists() and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue(pidfile.exists())
            child_pid = int(pidfile.read_text())
            self.assertTrue(pre._precheck_pid_alive(child_pid))
            # Kill the actual lock owner, not a Windows venv redirector PID.
            owner_pid = json.loads(read_metadata(self.root / "gate4c.lock"))["pid"]
            os.kill(owner_pid, 15)
            proc.communicate(timeout=10)
            deadline = time.monotonic() + 5
            while pre._precheck_pid_alive(child_pid) and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertFalse(pre._precheck_pid_alive(child_pid))
            with file_lock(self.root / "gate4c.lock", timeout=1):
                self.assertFalse(pre._precheck_pid_alive(child_pid))
            print(f"PARENT CRASH: gate child {child_pid} terminated before next gate")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=10)


class HeartbeatTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.spawn = load("spawn")
        self.spawn.RUNS = self.root / "runs.json"
        self.prompt = self.root / "prompt.txt"
        self.prompt.write_text("original card", encoding="utf-8")
        self.entry = {"pid": 123, "startedAt": "2026-10-30 12:00:00", "status": "running",
                      "sessionId": "test-session", "branch": "t42-work", "model": "gpt-6-astra", "reasoning": "high",
                      "recoveryPrompt": str(self.prompt), "receiptBaselineId": 10}
        self.save()
        self.comments = []
        self.posts = []
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.alive = self.stack.enter_context(patch.object(self.spawn, "_pid_alive", return_value=False))
        self.stack.enter_context(patch.object(self.spawn, "gitea", side_effect=self.api))
        self.spawn_impl = self.spawn._cmd_spawn_locked
        self.launch = self.stack.enter_context(patch.object(self.spawn, "_cmd_spawn_locked"))

    def save(self):
        self.spawn.RUNS.write_text(json.dumps({"42": self.entry}), encoding="utf-8")

    def api(self, method, path, payload=None):
        if method == "POST":
            self.posts.append(payload["body"])
        elif "/comments" in path:
            return self.comments
        else:
            return {"state": "open", "labels": []}

    def tick(self):
        return tick(self.spawn, 42, 123, self.entry["startedAt"])

    def test_death_recovery_once_then_escalate(self):
        self.assertFalse(self.tick())
        self.assertEqual(self.spawn.load_runs()["42"]["status"], "dead")
        self.assertEqual(self.spawn.load_runs()["42"]["autoRecoveries"], 1)
        self.assertTrue(self.launch.call_args.kwargs["recovery"])
        self.tick()
        self.tick()
        self.assertEqual(self.launch.call_count, 1)
        self.assertEqual(len(self.posts), 2)
        print("RECOVERY dead -> resume once -> coordinator escalation")

    def test_receipt_alive_unknown_and_superseded_do_not_launch(self):
        self.comments = [{"id": 11, "body": "## 工单 #42 交付回执\ndone"}]
        self.assertFalse(self.tick())
        self.comments = []
        for alive in (True, None):
            self.save()
            self.alive.return_value = alive
            self.assertTrue(self.tick())
        self.entry["pid"] = 456
        self.save()
        self.assertFalse(self.tick())
        self.launch.assert_not_called()

    def test_live_or_unknown_runtime_or_agent_prevents_both_spawn_paths(self):
        for field in ("runtime", "agent"):
            for state in (True, None):
                self.entry.update({field + "Pid": 456, field + "StartedAt": self.entry["startedAt"]})
                self.save()
                self.alive.side_effect = lambda pid, at, state=state: state if pid == 456 else False
                self.assertTrue(self.tick())
                with patch.object(self.spawn, "is_peak", return_value=False), self.assertRaises(SystemExit):
                    self.spawn_impl(42, True, None, None, None, None)
                self.entry.pop(field + "Pid")
                self.entry.pop(field + "StartedAt")
        self.launch.assert_not_called()

    def test_child_pid_publication_crash_is_unknown_not_dead(self):
        self.entry["agentLaunching"] = True
        self.save()
        self.assertTrue(self.tick())
        with patch.object(self.spawn, "is_peak", return_value=False), self.assertRaises(SystemExit):
            self.spawn_impl(42, True, None, None, None, None)
        self.launch.assert_not_called()

    def test_old_receipt_does_not_suppress_current_rework(self):
        self.comments = [{"id": 9, "body": "## 工单 #42 交付回执\nprevious"}]
        self.tick()
        self.assertEqual(self.launch.call_count, 1)

    def test_api_failure_and_parallel_monitors(self):
        with patch.object(self.spawn, "gitea", side_effect=OSError("offline")):
            with self.assertRaises(OSError):
                self.tick()
        self.launch.assert_not_called()
        threads = [threading.Thread(target=self.tick) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
            self.assertFalse(thread.is_alive())
        self.assertEqual(self.launch.call_count, 1)

    def test_formal_recovery_preserves_prompt_resume_and_budget(self):
        self.spawn.WORKERS_ROOT = self.root
        (self.root / "_dispatch").mkdir()
        self.entry.update(status="dead", autoRecoveries=1)
        self.save()
        # Invoke the production function, bypassing only external worker startup.
        self.stack.close()
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(self.spawn, "gitea", side_effect=lambda method, path, payload=None:
                [] if "/comments" in path else {"state": "open", "labels": [], "body": "updated card"}))
            stack.enter_context(patch.object(self.spawn, "prepare_worktree", return_value=self.root))
            stack.enter_context(patch.object(self.spawn, "_pid_alive", return_value=False))
            stack.enter_context(patch.object(self.spawn, "is_peak", return_value=True))
            stack.enter_context(patch.object(self.spawn, "build_prompt", return_value="changed prompt"))
            stack.enter_context(patch.object(self.spawn, "add_role_prompt", side_effect=lambda p, *a: p))
            stack.enter_context(patch.object(self.spawn.dispatch_mode, "load_mode", return_value={"mode": "single-model"}))
            stack.enter_context(patch.object(self.spawn, "worker_route", return_value=("gpt-6-luna", 100, "low")))
            stack.enter_context(patch.object(self.spawn.model_check, "require_models"))
            stack.enter_context(patch.object(self.spawn.codex_runtime, "load_config", return_value={"standard_model": "gpt-6.1-sol"}))
            stack.enter_context(patch.object(self.spawn, "_mark_dispatched"))
            stack.enter_context(patch.object(self.spawn, "_ensure_hud"))
            worker = stack.enter_context(patch.object(self.spawn, "_popen_detached", return_value=SimpleNamespace(pid=456)))
            self.spawn._cmd_spawn_locked(42, False, None, "gpt-6-astra", "high", None, recovery=True)
        cmd = worker.call_args_list[0].args[0]
        self.assertEqual(cmd[cmd.index("--resume") + 1], "test-session")
        self.assertEqual(cmd[cmd.index("--model") + 1], "gpt-6-astra")
        self.assertEqual(Path(cmd[cmd.index("--prompt-file") + 1]).read_text(encoding="utf-8"), "original card")
        self.assertEqual(worker.call_count, 1)  # Recovery retains the existing guardian.
        self.assertEqual(self.spawn.load_runs()["42"]["autoRecoveries"], 1)

    def test_guardian_follows_replacement_without_launching_second_monitor(self):
        def replace(*args, **kwargs):
            self.spawn.codex_runtime.update_run(self.spawn.RUNS, "42", {
                "pid": 456, "startedAt": "2026-10-30 12:05:00", "status": "running"})
        self.launch.side_effect = replace
        with patch("seat_heartbeat.time.sleep") as sleep:
            watch(self.spawn, 42)
        self.assertEqual(self.launch.call_count, 1)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(self.spawn.load_runs()["42"]["status"], "recovery-escalated")

    def test_launch_failure_escalates_without_second_attempt(self):
        self.launch.side_effect = OSError("launch unavailable")
        self.tick()
        self.tick()
        self.assertEqual(self.launch.call_count, 1)
        self.assertEqual(self.spawn.load_runs()["42"]["status"], "recovery-escalated")


if __name__ == "__main__":
    unittest.main()
