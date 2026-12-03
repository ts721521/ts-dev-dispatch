"""Synthetic preservation regressions; no real workers, sessions, Git or API."""
import ast
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent
if ROOT.name == "tests":
    ROOT = ROOT.parent
SCRIPTS = ROOT / "mb-dispatch/scripts"
if not SCRIPTS.is_dir():
    SCRIPTS = ROOT / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"


def load_definitions(name):
    path = SCRIPTS / (name + ".py")
    tree = ast.parse(path.read_text(encoding="utf-8"))
    # Omit top-level stdout reconfiguration and __main__ execution only.
    nodes = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom,
             ast.Assign, ast.FunctionDef))]
    module = types.ModuleType("preservation_" + name)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), module.__dict__)
    return module


class PreservationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="dispatch-preserve-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.worker = self.root / "t123-synthetic"
        self.worker.mkdir()
        (self.worker / ".git").mkdir()
        self.gc = load_definitions("gc")
        self.gc.WORKERS_ROOT = self.root
        self.head = "a" * 40
        self.status = ""
        self.fail = None
        self.runs = {"123": {"branch": self.worker.name, "pid": 101,
                             "log": str(self.worker / "session.log")}}
        self.gc.load_runs = lambda: self.runs
        self.alive = set()
        self.gc.pid_alive = lambda pid: self.pid_probe(pid)
        self.gc.gitea = lambda *args: {"state": "closed", "labels": ["S-已合"],
                                       "closed_at": "2020-01-01T00:00:00Z"}
        self.gc.merged_remote_branches = lambda: []
        self.gc._git = self.git
        self.deleted = []
        self.archived = []
        self.gc.archive_before_delete = lambda *args: self.archived.append(args)

    def pid_probe(self, pid):
        if not isinstance(pid, int) or pid <= 0:
            raise ValueError("unknown PID")
        return pid in self.alive

    def git(self, candidate, *args):
        if self.fail and args[0] == self.fail:
            raise ValueError("synthetic command failure")
        values = {("rev-parse", "--show-toplevel"): str(self.worker),
                  ("config", "--get", "remote.origin.url"):
                      "http://192.168.3.2:8418/tianshuai/s3d-e3d-modelbridge.git",
                  ("symbolic-ref", "--short", "HEAD"): self.worker.name,
                  ("rev-parse", "HEAD"): self.head,
                  ("status", "--porcelain", "--untracked-files=all"): self.status,
                  ("fetch", "-q", "origin", "main"): "",
                  ("rev-list", "--left-right", "--cherry-pick", "--count",
                   "origin/main...HEAD"): "0\t0"}
        return values[args]

    def row(self):
        return self.gc.assess(2.0)[0]

    def run_gc(self):
        with mock.patch.object(sys, "argv", ["gc.py", "run"]), \
             mock.patch.object(self.gc.shutil, "rmtree", side_effect=lambda p, **kw: self.deleted.append(p)), \
             contextlib.redirect_stdout(io.StringIO()):
            return self.gc.main()

    def test_clean_owned_inactive_merged_clone_is_reclaimed(self):
        self.assertEqual(self.run_gc(), 0)
        self.assertEqual(self.deleted, [self.worker])
        self.assertEqual(len(self.archived), 1)

    def test_dirty_untracked_and_failed_git_are_retained(self):
        for status, fail in [(" M tracked.py", None), ("?? local.txt", None),
                             ("", "status"), ("", "fetch"), ("", "rev-parse")]:
            with self.subTest(status=status, fail=fail):
                self.status, self.fail = status, fail
                self.run_gc()
                self.assertEqual(self.deleted, [])

    def test_worker_dead_but_reviewer_active_is_retained(self):
        self.runs["123-review"] = {"branch": self.worker.name, "pid": 202,
                                    "log": str(self.worker / "review-session.log")}
        self.alive.add(202)
        self.run_gc()
        self.assertEqual(self.deleted, [])

    def test_missing_unknown_or_conflicting_record_is_retained(self):
        original = dict(self.runs["123"])
        for update, remove in [({}, ["log"]), ({"pid": None}, []),
                                ({"cwd": str(self.root)}, []),
                                ({"branch": "t123-other"}, [])]:
            with self.subTest(update=update, remove=remove):
                self.runs["123"] = {**original, **update}
                for key in remove:
                    self.runs["123"].pop(key)
                self.assertFalse(self.row()["reclaim"])
        self.runs.clear()
        self.assertFalse(self.row()["reclaim"])

    def test_source_identity_and_unknown_timestamp_are_retained(self):
        with mock.patch.object(self.gc, "_origin_matches", return_value=False):
            self.assertFalse(self.row()["reclaim"])
        self.gc.gitea = lambda *args: {"state": "closed", "labels": ["S-已合"],
                                       "closed_at": "not-a-date"}
        self.assertFalse(self.row()["reclaim"])

    def test_head_changed_after_assess_is_retained(self):
        original = self.gc.assess
        def assess(*args):
            rows = original(*args)
            self.head = "b" * 40
            return rows
        self.gc.assess = assess
        self.run_gc()
        self.assertEqual(self.deleted, [])
        self.assertEqual(self.archived, [])

    def test_dirty_record_or_head_changed_during_archive_is_retained(self):
        for change in ("status", "record", "head", "error"):
            with self.subTest(change=change):
                self.status = ""
                self.runs["123"].pop("extra", None)
                def archive(*args):
                    if change == "status":
                        self.status = "?? late.txt"
                    elif change == "record":
                        self.runs["123"]["extra"] = "changed"
                    elif change == "head":
                        self.head = "c" * 40
                    else:
                        raise OSError("fake archive failure")
                self.gc.archive_before_delete = archive
                self.run_gc()
                self.assertEqual(self.deleted, [])

    def test_path_guard_rejects_redirecting_ancestor(self):
        real = self.worker.lstat()
        linked = types.SimpleNamespace(st_mode=real.st_mode, st_file_attributes=0x400)
        original = Path.lstat
        with mock.patch.object(Path, "lstat", autospec=True,
                               side_effect=lambda p: linked if p == self.worker else original(p)):
            self.assertFalse(self.row()["reclaim"])

    def test_real_pid_parser_rejects_failure_unknown_and_other_pid(self):
        module = load_definitions("gc")
        with mock.patch.object(module.os, "name", "nt"):
            for rc, output in [(1, ""), (0, ""), (0, "unknown"),
                               (0, '\"other.exe\",\"999\",\"Console\"')]:
                with self.subTest(rc=rc, output=output), mock.patch.object(
                        module.subprocess, "run", return_value=subprocess.CompletedProcess([], rc, output)):
                    with self.assertRaises(ValueError):
                        module.pid_alive(101)
            for output, expected in [("INFO: No tasks are running which match the specified criteria.", False),
                                      ('\"worker.exe\",\"101\",\"Console\"', True)]:
                with mock.patch.object(module.subprocess, "run",
                                       return_value=subprocess.CompletedProcess([], 0, output)):
                    self.assertEqual(module.pid_alive(101), expected)
        with mock.patch.object(module.os, "name", "posix"):
            with mock.patch.object(module.subprocess, "run",
                                   return_value=subprocess.CompletedProcess([], 0, "101 S\n")):
                self.assertTrue(module.pid_alive(101))
            with mock.patch.object(module.subprocess, "run",
                                   return_value=subprocess.CompletedProcess([], 1, "")):
                self.assertFalse(module.pid_alive(101))

    def test_origin_equivalent_transports_keep_repository_boundary(self):
        for url in ("git@192.168.3.2:tianshuai/s3d-e3d-modelbridge.git",
                    "ssh://git@192.168.3.2/tianshuai/s3d-e3d-modelbridge.git"):
            self.assertTrue(self.gc._origin_matches(url))
        self.assertFalse(self.gc._origin_matches("http://192.168.3.2:8418/other/repo.git"))

    def rebuild(self, payload, write):
        module = load_definitions("rebuild_runs")
        module.WORKERS_ROOT = self.root
        module.MAIN_REPO = self.root
        module.RUNS = self.root / "runs.json"
        module.RUNS.write_bytes(payload)
        backup = module.RUNS.with_suffix(".json.bak")
        backup.write_bytes(b"old backup must survive")
        module.gitea = lambda *args: []
        module.collect = lambda *args: {"124": {"branch": "t124-fake", "status": "rebuilt"}}
        with mock.patch.object(module.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 0, "")), \
             contextlib.redirect_stdout(io.StringIO()):
            rc = module.cmd_rebuild(write)
        return rc, module.RUNS.read_bytes(), backup.read_bytes()

    def test_malformed_or_nonobject_ledger_never_changes_original_or_backup(self):
        for payload in (b"{broken", b"[]", b"null"):
            for write in (False, True):
                with self.subTest(payload=payload, write=write):
                    rc, actual, backup = self.rebuild(payload, write)
                    self.assertNotEqual(rc, 0)
                    self.assertEqual(actual, payload)
                    self.assertEqual(backup, b"old backup must survive")

    def test_valid_ledger_merge_preserves_existing_fields(self):
        rc, actual, backup = self.rebuild(b'{"123":{"note":"keep"}}', True)
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(actual)["123"], {"note": "keep"})
        self.assertIn("124", json.loads(actual))
        self.assertEqual(backup, b"old backup must survive")


if __name__ == "__main__":
    unittest.main()
