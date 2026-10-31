"""Isolated #66 boundary tests; never start a backend or read configured state."""
import ast
import contextlib
import io
import os
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import types
import unittest
from pathlib import Path, PurePosixPath, PureWindowsPath
from unittest import mock

ROOT = Path(__file__).resolve().parent
if ROOT.name == "tests":
    ROOT = ROOT.parent
SCRIPTS = ROOT / "mb-dispatch/scripts"
if not SCRIPTS.is_dir():
    SCRIPTS = ROOT / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"


def definitions(filename, *names):
    tree = ast.parse((SCRIPTS / filename).read_text(encoding="utf-8"))
    module = types.SimpleNamespace()
    namespace = {"Path": Path, "PurePosixPath": PurePosixPath,
                 "PureWindowsPath": PureWindowsPath, "stat": stat, "os": os,
                 "re": re, "io": io, "tarfile": tarfile, "subprocess": subprocess}
    namespace.update(module.__dict__)
    if "cmd_spawn" in names:
        names = (*names, "_cmd_spawn_locked", "_liveness_api")
        namespace["seat_heartbeat"] = types.SimpleNamespace(
            STATUSES={"running", "failed", "completed", "dead"},
            alive=lambda api, entry: api._pid_alive(entry.get("pid"), entry.get("startedAt")))
        namespace.update(RUNS=Path("/synthetic-root/runs.json"),
                         codex_runtime=types.SimpleNamespace(
                             _runs_lock=lambda path: contextlib.nullcontext()))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    exec(  # noqa: S102 - isolated source definitions are the boundary under test
        compile(ast.Module(body=nodes, type_ignores=[]), "<boundary definitions>", "exec"), namespace
    )
    return namespace


class DispatchBoundaryTests(unittest.TestCase):
    @staticmethod
    def review_target():
        return {
            "repo_path": "/synthetic-source",
            "repo": "synthetic/source",
            "repo_url": "https://synthetic.invalid/source.git",
            "branch": "t123-work",
        }

    @classmethod
    def review_snapshot(cls):
        return {
            **cls.review_target(),
            "base_sha": "1" * 40,
            "head_sha": "2" * 40,
            "diff_rng": f"{'1' * 40}..{'2' * 40}",
            "diff_sha256": "a" * 64,
            "diff_stat": "1 file changed",
        }

    @staticmethod
    def review_environment(env, backend):
        env.update(
            AGENT_CLI=backend,
            THOUGHT_LEVELS=("low", "medium", "high", "xhigh", "max"),
            RUNS=Path("/synthetic-root/runs.json"),
            codex_runtime=types.SimpleNamespace(
                ConfigError=ValueError,
                _runs_lock=lambda _path: contextlib.nullcontext(),
            ),
            _recommend_dual=lambda _rng, _anchor: None,
        )
        return env

    def test_pid_probe_preserves_three_states_and_errors(self):
        env = definitions("spawn.py", "_pid_alive")
        patrol = types.ModuleType("patrol")
        for state in (True, False, None):
            patrol.pid_alive = lambda *args, state=state: state
            with mock.patch.dict(sys.modules, {"patrol": patrol}):
                self.assertIs(env["_pid_alive"](123, "time"), state)
        def failed(*args):
            raise OSError("synthetic query failure")
        patrol.pid_alive = failed
        with mock.patch.dict(sys.modules, {"patrol": patrol}):
            self.assertIsNone(env["_pid_alive"](123))
        for pid in (None, 0, -1, True, "unknown"):
            self.assertIsNone(env["_pid_alive"](pid))

    def test_running_worker_and_reviewer_require_conclusive_death(self):
        class NextStep(Exception):
            pass
        for command, key in (("cmd_spawn", "123"), ("cmd_review", "123-review")):
            names = ((command,) if command == "cmd_spawn" else
                     ("cmd_review", "_cmd_review_locked", "_dispatch_review"))
            env = definitions("spawn.py", *names)
            env.update(is_peak=lambda: False, REPO="synthetic/repo",
                       load_runs=lambda key=key: {key: {"status": "running", "pid": 7}},
                       gitea=lambda *args: (_ for _ in ()).throw(NextStep()))
            if command == "cmd_review":
                self.review_environment(env, "manual")
            for state in (True, None, False):
                env["_pid_alive"] = lambda *args, state=state: state
                with self.subTest(command=command, state=state), contextlib.redirect_stdout(io.StringIO()):
                    if state is False:
                        with self.assertRaises(NextStep):
                            if command == "cmd_spawn":
                                env[command](123, True, None, None, None, None)
                            else:
                                env[command](123, True, None)
                    else:
                        with self.assertRaises(SystemExit) as caught:
                            if command == "cmd_spawn":
                                env[command](123, True, None, None, None, None)
                            else:
                                env[command](123, True, None)
                        self.assertEqual(caught.exception.code, 3)

    def config_environment(self, backend):
        env = definitions("spawn.py", "cmd_spawn", "cmd_review",
                          "_cmd_review_locked", "_dispatch_review")
        env.update(AGENT_CLI=backend, is_peak=lambda: False, load_runs=dict,
                   gitea=lambda *a: {"labels": [], "body": "synthetic"},
                   REPO="synthetic/repo", validate_spawn_target=lambda *a: None,
                   TIER={"T1": ("model", 1, "high")},
                   branch_from_body=lambda *a: "t123-work", branch_residue_line=lambda *a: None,
                   dispatch_mode=types.SimpleNamespace(load_mode=lambda: {"mode": "tier"}),
                   flash_all_escalate=lambda *a: False,
                   worker_route=lambda *a: ("model", 1, "high"),
                   WORKERS_ROOT=Path("/synthetic-root"),
                   add_role_prompt=lambda prompt, *a: prompt, build_prompt=lambda *a: "prompt",
                   TIER_META_RE=re.compile(r"never-match"), latest_receipt=lambda *a: {"id": 1},
                   resolve_review_target=lambda body, default_branch, repo_override, branch_override:
                       self.review_target(),
                   _freeze_review_target=lambda target, rng: self.review_snapshot(),
                   review_route=lambda *a: ("model", 1, "high"),
                   build_review_prompt=lambda *a, **k: "review prompt",
                   _review_quota_state=lambda: {"count": 0}, json=__import__("json"))
        return self.review_environment(env, backend)

    def test_claude_and_manual_worker_review_never_load_zcode_config(self):
        for backend in ("claude", "manual"):
            env = self.config_environment(backend)
            env["load_v2_providers"] = lambda: self.fail("unneeded ZCode config read")
            with self.subTest(backend=backend), contextlib.redirect_stdout(io.StringIO()):
                env["cmd_spawn"](123, True, None, None, None, None)
                env["cmd_review"](123, True, None)

    def test_zcode_still_loads_and_uses_provider_config(self):
        env = self.config_environment("zcode")
        config = {"synthetic": "options"}
        loads = []
        env["load_v2_providers"] = lambda: loads.append("load") or config
        def select(override, received, thought, **kwargs):
            self.assertIs(received, config)
            return "provider", False, thought
        env["_pick_provider"] = select
        with contextlib.redirect_stdout(io.StringIO()):
            env["cmd_spawn"](123, True, None, None, None, None)
            env["cmd_review"](123, True, None)
        self.assertEqual(loads, ["load", "load"])


class ArchiveBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="precheck-boundary-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        sys.path.insert(0, str(SCRIPTS))
        import archive_checkout
        sys.path.pop(0)
        self.archive_checkout = archive_checkout
        self.env = definitions("precheck.py", "_plain_archive_path",
                               "_validated_archive_members", "_extract_branch")
        self.env["archive_checkout"] = self.archive_checkout

    def extract(self, entries):
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode="w") as archive:
            for name, kind, content in entries:
                member = tarfile.TarInfo(name)
                member.type = kind
                member.mode = 0o755 if kind == tarfile.DIRTYPE else 0o644
                if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                    member.linkname = content.decode()
                elif kind == tarfile.REGTYPE:
                    member.size = len(content)
                archive.addfile(member, io.BytesIO(content) if kind == tarfile.REGTYPE else None)
        def write_tar(args, **kwargs):
            kwargs["stdout"].write(raw.getvalue())
            return subprocess.CompletedProcess(args, 0)
        with mock.patch.object(self.archive_checkout, "selection", return_value={"excluded_paths": []}), \
                mock.patch.object(subprocess, "run", side_effect=write_tar):
            self.env["_extract_branch"](Path("/synthetic-anchor"), "fixed-ref", self.root)

    def test_regular_tree_roundtrips_exact_bytes_and_parent_directories(self):
        self.extract([("tools/", tarfile.DIRTYPE, b""),
                      ("tools/plain.bin", tarfile.REGTYPE, b"\x00\xff\r\n"),
                      ("notes.txt", tarfile.REGTYPE, b"plain\n")])
        self.assertEqual((self.root / "tools/plain.bin").read_bytes(), b"\x00\xff\r\n")
        self.assertEqual((self.root / "notes.txt").read_bytes(), b"plain\n")

    def test_link_and_special_members_fail_before_any_write(self):
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.extract([("safe.txt", tarfile.REGTYPE, b"safe"),
                              ("tools/check_gate.py", kind, b"../../outside")])
            self.assertEqual(list(self.root.iterdir()), [])

    def test_cross_platform_unsafe_names_fail_before_any_write(self):
        for name in ("/outside", "../outside", "C:/outside", "C:outside", "//host/share/x",
                     "dir\\outside", "dir/file:stream", "dir/file.", "dir/file ", "CON.txt",
                     "LPT1", "dir/../outside", "dir//file", "./file", "dir/\x01file", ".git/hooks/x"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.extract([("safe.txt", tarfile.REGTYPE, b"safe"),
                              (name, tarfile.REGTYPE, b"x")])
            self.assertEqual(list(self.root.iterdir()), [])

    def test_duplicate_case_and_file_prefix_conflicts_fail_before_any_write(self):
        for entries in [
            [("a", tarfile.REGTYPE, b"x"), ("a", tarfile.REGTYPE, b"y")],
            [("A", tarfile.REGTYPE, b"x"), ("a", tarfile.REGTYPE, b"y")],
            [("a", tarfile.REGTYPE, b"x"), ("a/b", tarfile.REGTYPE, b"y")],
            [("a/b", tarfile.REGTYPE, b"x"), ("a", tarfile.REGTYPE, b"y")],
            [("Dir/", tarfile.DIRTYPE, b""), ("dir/b", tarfile.REGTYPE, b"y")],
        ]:
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                self.extract(entries)
            self.assertEqual(list(self.root.iterdir()), [])

    def test_existing_reparse_parent_or_target_refuses_without_overwriting(self):
        marker = self.root / "existing.txt"
        marker.write_bytes(b"keep")
        with self.assertRaises(ValueError):
            self.extract([("existing.txt", tarfile.REGTYPE, b"replace")])
        self.assertEqual(marker.read_bytes(), b"keep")
        marker.unlink()
        (self.root / "dir").mkdir()
        original = Path.lstat
        linked = types.SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
        with mock.patch.object(
            Path, "lstat", autospec=True,
            side_effect=lambda p: linked if p == self.root / "dir" else original(p),
        ), self.assertRaises(ValueError):
            self.extract([("safe.txt", tarfile.REGTYPE, b"safe"),
                          ("dir/file", tarfile.REGTYPE, b"x")])
        self.assertFalse((self.root / "safe.txt").exists())
        self.assertEqual(list((self.root / "dir").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
