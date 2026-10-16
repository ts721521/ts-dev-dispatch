"""Original patrol definitions against synthetic files and fake API/processes only."""
import ast
import contextlib
import io
import json
import os
import re
import shutil
import tempfile
import time
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent
if ROOT.name == "tests":
    ROOT = ROOT.parent
SCRIPTS = ROOT / "mb-dispatch/scripts"
if not SCRIPTS.is_dir():
    SCRIPTS = ROOT / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"


def definitions(*names):
    tree = ast.parse((SCRIPTS / "patrol.py").read_text(encoding="utf-8"))
    env = dict(Path=Path, json=json, os=os, shutil=shutil, tempfile=tempfile,
               time=time, datetime=datetime, re=re, SNAPSHOT_KEEP=48, SNAPSHOT_MIN_INTERVAL=3600.0)
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "<patrol definitions>", "exec"), env)
    return env


class PatrolLedgerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="patrol-ledger-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.env = definitions("_validate_runs", "_read_runs_strict", "load_runs",
                               "save_runs_atomic", "_parse_iso", "_note_recovery",
                               "_spawn_fail_note", "cmd_recover")
        self.runs = self.root / "runs.json"
        self.bak = self.root / "runs.json.bak"
        self.env["RUNS"] = self.runs

    def test_first_create_preserves_existing_backup_and_valid_update_backs_up_raw_bytes(self):
        self.bak.write_bytes(b"previous-good-backup")
        self.env["save_runs_atomic"]({"1": {"pid": 1}})
        self.assertEqual(self.bak.read_bytes(), b"previous-good-backup")
        original = b'{"1": {"pid": 1}, "2": {"status":"merged"}}\r\n'
        self.runs.write_bytes(original)
        self.env["save_runs_atomic"]({"1": {"pid": 2}, "2": {"status": "merged"}})
        self.assertEqual(self.bak.read_bytes(), original)
        self.assertEqual(json.loads(self.runs.read_bytes())["1"]["pid"], 2)

    def test_invalid_current_or_proposed_ledger_keeps_original_backup_and_directory(self):
        for raw in (b"{broken", b"[]", b"null", b'{"1":[]}'):
            with self.subTest(raw=raw):
                self.runs.write_bytes(raw)
                self.bak.write_bytes(b"good")
                before = {p.name: p.read_bytes() for p in self.root.iterdir()}
                with self.assertRaises(ValueError):
                    self.env["save_runs_atomic"]({"1": {"pid": 2}})
                self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir()}, before)
        self.runs.write_text('{"1":{}}', encoding="utf-8")
        for proposed in ([], None, {"1": []}, {1: {}}):
            with self.subTest(proposed=proposed), self.assertRaises(ValueError):
                self.env["save_runs_atomic"](proposed)

    def test_backup_failure_and_current_read_error_do_not_replace_anything(self):
        self.runs.write_bytes(b'{"1":{}}')
        self.bak.write_bytes(b"good")
        original = {p.name: p.read_bytes() for p in self.root.iterdir()}
        replace = os.replace
        def fail_backup(src, dst):
            if Path(dst) == self.bak:
                raise OSError("synthetic backup failure")
            return replace(src, dst)
        with mock.patch.object(os, "replace", side_effect=fail_backup), self.assertRaises(OSError):
            self.env["save_runs_atomic"]({"2": {}})
        self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir()}, original)
        read = Path.read_bytes
        def denied(path):
            if path == self.runs:
                raise PermissionError("synthetic denied")
            return read(path)
        with mock.patch.object(Path, "read_bytes", denied), self.assertRaises(OSError):
            self.env["save_runs_atomic"]({"2": {}})
        self.assertEqual({p.name: p.read_bytes() for p in self.root.iterdir()}, original)

    def recover(self, rc, mutate):
        self.runs.write_text(json.dumps({"1": {"status": "running", "pid": 11},
                                         "2": {"status": "merged", "pid": 22}}), encoding="utf-8")
        self.bak.write_bytes(b"good-backup")
        def spawn(*args, **kwargs):
            mutate()
            return types.SimpleNamespace(returncode=rc, stdout="synthetic refusal" if rc else "", stderr="")
        self.env.update(
            board_state=lambda: {"1": {"state": "S-执行中", "closed": False}},
            HOLD_LABELS=("S-阻塞", "S-审查", "S-废单"), FINAL_LABEL_STATUS={"S-已合": "merged"},
            pid_alive=lambda *a: False, comments_meta=lambda ns: {n: "2000-01-01T00:00:00Z" for n in ns},
            _find_receipt_comment=lambda *a: None, _dispatcher_pause_active=lambda *a: None,
            _machine_handoff=lambda *a: "synthetic", _machine_handoff_dupe=lambda *a: True,
            MAIN_REPO=self.root, CONTINUE_FILE=self.root / "continue.txt",
            sys=types.SimpleNamespace(executable="FAKE"),
            subprocess=types.SimpleNamespace(run=spawn, TimeoutExpired=TimeoutError))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.env["cmd_recover"](True)
        return output.getvalue()

    def test_recover_second_read_corrupt_missing_or_missing_key_refuses_both_spawn_results(self):
        for rc in (0, 4):
            for kind in ("corrupt", "missing", "missing-key", "bad-record"):
                def mutate():
                    if kind == "missing":
                        self.runs.unlink()
                    else:
                        raw = {"corrupt": b"{broken", "missing-key": b'{"2":{}}',
                               "bad-record": b'{"1":[],"2":{}}'}[kind]
                        self.runs.write_bytes(raw)
                with self.subTest(rc=rc, kind=kind):
                    output = self.recover(rc, mutate)
                    self.assertNotIn("已续跑", output)
                    self.assertNotIn("已落账", output)
                    self.assertEqual(self.bak.read_bytes(), b"good-backup")
                    if kind == "missing":
                        self.assertFalse(self.runs.exists())
                    else:
                        self.assertNotIn(b'"pid":', self.runs.read_bytes())

    def test_recover_valid_second_read_keeps_spawn_pid_and_unrelated_record(self):
        for rc in (0, 4):
            def mutate():
                self.runs.write_text('{"1":{"status":"running","pid":99},"2":{"pid":22}}', encoding="utf-8")
            with self.subTest(rc=rc):
                output = self.recover(rc, mutate)
                saved = json.loads(self.runs.read_bytes())
                self.assertEqual(saved["1"]["pid"], 99)
                self.assertEqual(saved["2"], {"pid": 22})
                self.assertEqual("已续跑" in output, rc == 0)
                self.assertEqual(saved["1"].get("recoveries", 0), int(rc == 0))

    def test_recover_initial_missing_or_bad_ledger_does_not_spawn(self):
        for raw in (None, b"{broken", b"[]", b'{"1":[]}'):
            if self.runs.exists():
                self.runs.unlink()
            if raw is not None:
                self.runs.write_bytes(raw)
            self.env.update(board_state=lambda: {}, subprocess=types.SimpleNamespace(
                run=lambda *a, **k: self.fail("must not spawn")))
            with self.subTest(raw=raw), contextlib.redirect_stdout(io.StringIO()):
                self.env["cmd_recover"](True)


class PatrolLabelTests(unittest.TestCase):
    def run_labels(self, pages, current=None):
        writes = []
        env = definitions("set_state_label")
        env["REPO"] = "fake/repo"
        def api(method, path, payload=None):
            if method == "PUT":
                writes.append(payload)
                return {}
            if "/labels?" in path:
                page = int(path.split("page=")[1].split("&")[0]) if "page=" in path else 1
                result = pages[page - 1]
                if isinstance(result, Exception):
                    raise result
                return result
            return {"labels": current if current is not None else [
                {"name": "S-执行中", "id": 1}, {"name": "user-label", "id": 501}]}
        env["api"] = api
        try:
            env["set_state_label"]("1", "S-审查")
        except (ValueError, OSError, KeyError, TypeError):
            pass
        return writes

    def test_paginated_target_preserves_current_nonstate_ids_without_catalog_membership(self):
        for count in (100, 50):
            first = [{"name": f"label-{i}", "id": i + 10} for i in range(count)]
            with self.subTest(server_page_size=count):
                self.assertEqual(self.run_labels([first, [{"name": "S-审查", "id": 2}], []]),
                                 [{"labels": [501, 2]}])

    def test_missing_target_failed_page_or_unknown_label_shape_never_puts(self):
        first = [{"name": f"label-{i}", "id": i + 10} for i in range(100)]
        for pages, current in [([[]], None), ([first, OSError("fake outage")], None),
                               ([first[:50], OSError("fake capped-page outage")], None),
                               ([[{"name": "S-审查", "id": 2}], OSError("fake last-page outage")], None),
                               ([first[:50], {"unknown": "shape"}], None),
                               ([first[:50], first[:50]], None),
                               ([[{"name": "S-审查", "id": 2}]], [{"name": "user"}]),
                               ([[{"name": "S-审查", "id": True}]], None),
                               ([[{"name": "S-审查", "id": 2}]], ["user"]),
                               ([[{"name": "S-审查", "id": 2}, {"name": "S-审查", "id": 3}], []], None)]:
            with self.subTest(pages=pages, current=current):
                self.assertEqual(self.run_labels(pages, current), [])


class PatrolHousekeepTests(unittest.TestCase):
    def test_tracking_candidate_full_path_is_reported_without_any_delete_even_on_query_failure(self):
        for rc in (0, 1):
            env = definitions("cmd_housekeep")
            calls = []
            def run(args, **kwargs):
                calls.append(args)
                return types.SimpleNamespace(returncode=rc if args[:3] == ["git", "branch", "-r"] else 0,
                                             stdout=" origin/t123-topic/nested\n", stderr="fake")
            env.update(snapshot_ledgers=lambda: "", truncate_heartbeat_log=lambda: "",
                       quota_recover_probes=lambda: [], reconcile_runs=lambda: (0, ""),
                       version_lag_lines=lambda: [], _log_history=lambda *a: None,
                       subprocess=types.SimpleNamespace(run=run, TimeoutExpired=TimeoutError),
                       MAIN_REPO=Path("/fake"), sys=types.SimpleNamespace(executable="FAKE"))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                env["cmd_housekeep"]()
            self.assertFalse(any(c[:2] == ["git", "push"] for c in calls))
            self.assertNotIn("已删已合并远端分支", output.getvalue())
            self.assertIn("t123-topic/nested" if rc == 0 else "WARN", output.getvalue())


class PatrolSnapshotTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="patrol-snapshot-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.src = self.root / "source"
        self.src.mkdir()
        self.dst = self.root / "snapshots"
        self.dst.mkdir()
        self.names = ("runs.json", "patrol-history.jsonl", "quota-state.json", "plan_status.json",
                      "patrol-meta-last.txt", "patrol-decision.json", "patrol-desk-ledger.json")
        for name in self.names:
            (self.src / name).write_bytes(b'{"synthetic":{}}\r\n')
        self.old = []
        for i in range(2):
            path = self.dst / (datetime(2020, 1, 1) + timedelta(hours=i)).strftime("%Y%m%d_%H%M%S")
            path.mkdir()
            (path / "good.json").write_bytes(b"keep")
            self.old.append(path)
        self.env = definitions("_validate_runs", "snapshot_ledgers")
        self.env.update(SNAPSHOT_FILES=self.names, SNAPSHOT_KEEP=48,
                        SNAPSHOT_MIN_INTERVAL=3600.0, SNAPSHOTS=self.dst,
                        _SNAPSHOT_DIR_RE=re.compile(r"^\d{8}_\d{6}$"))

    def snapshot(self):
        return self.env["snapshot_ledgers"](now=datetime(2020, 1, 5).timestamp(),
                                           src_dir=self.src, snap_dir=self.dst, keep=2)

    def assert_old_retained(self):
        for path in self.old:
            self.assertEqual((path / "good.json").read_bytes(), b"keep")

    def test_complete_snapshot_copies_exact_bytes_then_prunes(self):
        line = self.snapshot()
        completed = self.dst / "20200105_000000"
        self.assertIn("7", line)
        for name in self.names:
            self.assertEqual((completed / name).read_bytes(), (self.src / name).read_bytes())
        self.assertFalse(self.old[0].exists())
        self.assertTrue(self.old[1].exists())

    def test_empty_or_one_missing_source_keeps_previous_backups(self):
        for count in (1, 7):
            for name in self.names[:count]:
                (self.src / name).unlink(missing_ok=True)
            with self.subTest(missing=count):
                self.assertIn("PARTIAL", self.snapshot())
                self.assert_old_retained()
                self.assertFalse((self.dst / "20200105_000000").exists())

    def test_invalid_runs_or_unreadable_json_jsonl_never_prunes_good_backup(self):
        for name, raw in [("runs.json", b"{broken"), ("runs.json", b"[]"),
                          ("runs.json", b'{"synthetic":[]}'),
                          ("quota-state.json", b"{broken"),
                          ("patrol-history.jsonl", b'{}\n{broken')]:
            original = (self.src / name).read_bytes()
            (self.src / name).write_bytes(raw)
            with self.subTest(name=name, raw=raw):
                self.assertIn("PARTIAL", self.snapshot())
                self.assert_old_retained()
                self.assertFalse((self.dst / "20200105_000000").exists())
            (self.src / name).write_bytes(original)

    def test_copy_failure_changed_source_or_wrong_copy_is_partial_without_pruning(self):
        original = shutil.copy2
        for mode in ("fail", "source-change", "copy-change"):
            for name in self.names:
                (self.src / name).write_bytes(b'{"synthetic":{}}\r\n')
            def copy(src, dst):
                if mode == "fail":
                    raise OSError("synthetic copy failure")
                original(src, dst)
                if mode == "source-change":
                    Path(src).write_bytes(b"changed")
                else:
                    Path(dst).write_bytes(b"wrong copy")
            with self.subTest(mode=mode), mock.patch.object(shutil, "copy2", side_effect=copy):
                self.assertIn("PARTIAL", self.snapshot())
            self.assert_old_retained()
            self.assertFalse((self.dst / "20200105_000000").exists())

    def test_existing_completion_is_never_overwritten(self):
        existing = self.dst / "20200105_000000"
        existing.mkdir()
        (existing / "keep").write_bytes(b"unchanged")
        result = self.env["snapshot_ledgers"](now=datetime(2020, 1, 5).timestamp(),
                                              src_dir=self.src, snap_dir=self.dst, keep=2, min_interval=0)
        self.assertIn("PARTIAL", result)
        self.assertEqual((existing / "keep").read_bytes(), b"unchanged")
        self.assert_old_retained()


if __name__ == "__main__":
    unittest.main()
