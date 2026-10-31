"""Real Git export/checkout regressions for the #1511 archive bottleneck."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"
if not SCRIPTS.exists():
    SCRIPTS = ROOT / ".agents/skills/mb-dispatch/scripts"
sys.path.insert(0, str(SCRIPTS))
import archive_checkout as archive  # noqa: E402

SPEC = importlib.util.spec_from_file_location("t1511_archive_precheck", SCRIPTS / "precheck.py")
PRE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PRE)


class ArchiveCheckoutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="t1511-archive-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-qb", "main")
        self.git("config", "user.name", "fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.frozen = "experiments/demo/output/asm/canonical_t1.json"
        self.write(self.frozen, b'"' + b"x" * (2 * 1024 * 1024) + b'"')
        self.write("tools/check_gate.py", b"from pathlib import Path\n"
                   b"assert Path('keep.txt').read_bytes() == b'ok'\nprint('[PASS] fixture gate')\n")
        self.write("keep.txt", b"ok")
        self.commit()
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("remote", "add", "origin", str(self.repo))
        self.git("checkout", "-qb", "topic")
        self.write("task.txt", b"task")
        self.commit()
        self.git("update-ref", "refs/remotes/origin/topic", "HEAD")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args],
                                       stderr=subprocess.DEVNULL).decode().strip()

    def write(self, name, content):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "fixture")

    def export(self, name, trim="1"):
        dest = self.root / name
        dest.mkdir()
        with patch.dict(os.environ, {"MB_ARCHIVE_TRIM": trim or "0"}):
            return dest, PRE._extract_branch(self.repo, "HEAD", dest)

    def test_trim_disabled_by_default_exports_full_tree(self):
        # 2026-10-31: frozen asm dumps double as gate fixtures referenced through
        # manifests; trimming cost four frozen-input tests in the accept extract.
        # Default (no MB_ARCHIVE_TRIM) must export everything.
        dest, report = self.export("default-full", trim=None)
        self.assertTrue(report["fallback"])
        self.assertIn("trim disabled by default", report["reason"])
        self.assertTrue((dest / self.frozen).exists())

    def test_trimmed_export_and_sparse_gate_keep_conclusion_and_history(self):
        trimmed, small = self.export("small")
        full_policy = {"excluded_paths": [], "fallback": True, "reason": "test full baseline"}
        with patch.object(archive, "selection", return_value=full_policy):
            full, large = self.export("full")
        self.assertLess(small["archive_bytes"], large["archive_bytes"] / 50)
        self.assertFalse((trimmed / self.frozen).exists())
        self.assertEqual((full / self.frozen).stat().st_size, 2 * 1024 * 1024 + 2)
        for dest in (trimmed, full):
            result = subprocess.run([sys.executable, "tools/check_gate.py"], cwd=dest,
                                    capture_output=True, check=True)
            self.assertIn(b"[PASS] fixture gate", result.stdout)
        clone = self.root / "clone"
        with patch.dict(os.environ, {"MB_ARCHIVE_TRIM": "1"}):
            report = PRE._clone_gate_tree(self.repo, "HEAD", clone, mirror=self.root / "mirror.git")
        self.assertFalse((clone / self.frozen).exists())
        self.assertEqual(report["excluded_paths"], [self.frozen])
        subprocess.run([sys.executable, "tools/check_gate.py"], cwd=clone, check=True)
        self.assertEqual(subprocess.check_output(["git", "-C", str(clone), "status", "--porcelain"]), b"")
        size = subprocess.check_output(["git", "-C", str(clone), "cat-file", "-s", f"HEAD:{self.frozen}"])
        self.assertEqual(size.strip(), b"2097154")
        print(f"ARCHIVE full={large['archive_bytes']} trimmed={small['archive_bytes']} "
              f"gate=PASS/PASS sparse_bytes={report['checkout_bytes']}")

    def test_json_directory_is_never_excluded_with_evidence_files(self):
        code = "experiments/demo/output/asm/directory.json/important.py"
        self.write(code, b"critical = True\n")
        self.commit()
        exported, report = self.export("json-directory-export")
        clone = self.root / "json-directory-clone"
        with patch.dict(os.environ, {"MB_ARCHIVE_TRIM": "1"}):
            cloned = PRE._clone_gate_tree(self.repo, "HEAD", clone, mirror=self.root / "dir-mirror.git")
        self.assertFalse(report["fallback"])
        self.assertEqual(cloned["excluded_paths"], report["excluded_paths"])
        self.assertEqual((clone / code).read_bytes(), (exported / code).read_bytes())

    def test_referenced_frozen_fixture_stays_in_export(self):
        # #1511 第二轮：tests/ 按名引用的冻结文件是门禁夹具，不得裁剪（2026-10-30
        # 提取复现：裁掉 asm_manifest/canonical 夹具 → 门4c 五个 frozen-input ERROR）。
        self.write("tests/test_fixtures.py", b"NEED = 'asm/canonical_t1.json'\n")
        self.commit()
        exported, report = self.export("fixture-kept")
        clone = self.root / "fixture-kept-clone"
        with patch.dict(os.environ, {"MB_ARCHIVE_TRIM": "1"}):
            cloned = PRE._clone_gate_tree(self.repo, "HEAD", clone, mirror=self.root / "kept-mirror.git")
        self.assertFalse(report["fallback"])
        self.assertEqual(report["excluded_paths"], [])
        self.assertEqual(report["kept_fixtures"], [self.frozen])
        self.assertTrue((exported / self.frozen).exists())
        self.assertTrue((clone / self.frozen).exists())
        self.assertEqual(cloned["excluded_paths"], report["excluded_paths"])

    def test_changed_deleted_and_renamed_evidence_force_full_export(self):
        for action in ("modify", "delete", "rename"):
            with self.subTest(action=action):
                self.git("reset", "--hard", "origin/topic")
                if action == "modify":
                    self.write(self.frozen, b"changed")
                elif action == "delete":
                    (self.repo / self.frozen).unlink()
                else:
                    self.git("mv", self.frozen, "renamed.json")
                self.commit()
                dest, report = self.export(action)
                self.assertTrue(report["fallback"])
                self.assertEqual(report["excluded_paths"], [])
                self.assertIn(self.frozen, report["changed_excluded_paths"])
                if action == "modify":
                    self.assertEqual((dest / self.frozen).read_bytes(), b"changed")

    def test_report_contains_duration_exclusions_and_actual_bytes(self):
        with patch.object(PRE, "RUNS", self.root / "absent-runs.json"), \
             patch.dict(os.environ, {"MB_ARCHIVE_TRIM": "1"}):
            meta = {}
            body, _ = PRE.run_precheck(1511, "topic", anchor=self.repo, gates=False,
                                      do_fetch=False, t3_report="", receipt_body="",
                                      comments=[], waiver_state="open", out=meta)
        report = meta["archive"]
        self.assertGreaterEqual(report["archive_seconds"], 0)
        self.assertGreater(report["checkout_bytes"], 0)
        for field in ("archive_seconds", "excluded_paths", "fallback", "checkout_bytes"):
            self.assertIn(field, body)
        self.assertIn(self.frozen, body)

    def test_archive_stdout_is_disk_and_timeout_is_configurable(self):
        real = subprocess.run
        calls = []
        def observe(args, **kwargs):
            if "archive" in args:
                self.assertNotEqual(kwargs["stdout"], subprocess.PIPE)
                self.assertGreaterEqual(kwargs["stdout"].fileno(), 0)
                self.assertNotIn("capture_output", kwargs)
                self.assertEqual(kwargs["timeout"], 77)
                calls.append(args)
            return real(args, **kwargs)
        with patch.dict(os.environ, {"MB_ARCHIVE_TIMEOUT": "77"}), patch.object(subprocess, "run", side_effect=observe):
            self.export("streamed")
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
