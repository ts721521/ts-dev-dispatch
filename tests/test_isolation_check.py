import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "isolation_check", Path(__file__).resolve().parents[1] / "tools/isolation_check.py"
)
isolation = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(isolation)


class IsolationCheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def manifest(self, **overrides):
        data = {
            "schema": 1,
            "platform": "zcode",
            "candidate_roots": [str(self.root / "candidate" / "native")],
            "deployment_roots": [str(self.root / "deployment" / "native")],
            "codex_roots": [str(self.root / "codex")],
            "live_source_roots": [str(self.root / "live")],
            "skill_scan_roots": [str(self.root / "scan")],
        }
        data.update(overrides)
        return data

    def test_isolated_nonexistent_suffixes_are_valid_without_creation(self):
        before = set(self.root.iterdir())
        report = isolation.check(self.manifest(), "0" * 64)
        self.assertTrue(report["isolated"])
        self.assertTrue(report["declared_evidence_present"])
        self.assertEqual(report["discovery_evidence"], "pending")
        self.assertEqual(report["host_attribution"], "pending")
        self.assertFalse(report["deployment_allowed"])
        self.assertIn("does not prove that ZCode loads", report["comparison_scope"])
        self.assertEqual(set(self.root.iterdir()), before)

    def test_protected_and_controlled_overlaps_are_blocked(self):
        cases = [
            {"candidate_roots": [str(self.root / "codex" / "candidate")]},
            {"deployment_roots": [str(self.root / "live")]},
            {"candidate_roots": [str(self.root / "scan")]},
            {
                "candidate_roots": [str(self.root / "shared")],
                "deployment_roots": [str(self.root / "shared" / "release")],
            },
        ]
        for overrides in cases:
            with self.subTest(overrides=overrides):
                report = isolation.check(self.manifest(**overrides))
                self.assertFalse(report["isolated"])
                self.assertGreater(report["finding_count"], 0)

    def test_empty_evidence_is_incomplete(self):
        for field in isolation.EVIDENCE_FIELDS:
            with self.subTest(field=field):
                report = isolation.check(self.manifest(**{field: []}))
                self.assertFalse(report["declared_evidence_present"])
                self.assertFalse(report["isolated"])
                self.assertIn(
                    {"kind": "missing-evidence", "root_group": field}, report["findings"]
                )

    def test_invalid_schema_platform_fields_and_paths(self):
        invalid = [
            self.manifest(schema=2),
            self.manifest(platform="codex"),
            self.manifest(candidate_roots=[]),
            self.manifest(deployment_roots=[]),
            self.manifest(codex_roots="not-a-list"),
            self.manifest(candidate_roots=["relative/path"]),
            self.manifest(candidate_roots=[str(self.root / "a" / ".." / "b")]),
            self.manifest(candidate_roots=[str(self.root / "a") + os.sep]),
            self.manifest(candidate_roots=[str(self.root / "alias.")]),
            self.manifest(candidate_roots=[str(self.root / "alias ")]),
            self.manifest(candidate_roots=[str(self.root / "file:stream")]),
            self.manifest(candidate_roots=[str(self.root / "CON")]),
            self.manifest(candidate_roots=[str(self.root / "com¹.txt")]),
            self.manifest(candidate_roots=[str(self.root / "bad?name")]),
            self.manifest(candidate_roots=[r"\\?\C:\candidate"]),
            self.manifest(candidate_roots=[r"\\.\C:\candidate"]),
        ]
        for data in invalid:
            with self.subTest(data=data), self.assertRaises(isolation.IsolationError):
                isolation.check(data)

    def test_parent_symlink_is_blocked_but_not_followed(self):
        target = self.root / "target"
        target.mkdir()
        link = self.root / "link"
        try:
            link.symlink_to(target, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"symlink creation unavailable: {type(exc).__name__}")
        report = isolation.check(
            self.manifest(candidate_roots=[str(link / "uncreated")])
        )
        self.assertIn(
            {"index": 0, "kind": "link-or-reparse", "root_group": "candidate_roots"},
            report["findings"],
        )

    @unittest.skipUnless(os.name == "nt", "Windows junction test")
    def test_parent_junction_is_blocked(self):
        target = self.root / "junction-target"
        target.mkdir()
        junction = self.root / "junction"
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             "New-Item -ItemType Junction -Path $env:ISO_LINK -Target $env:ISO_TARGET | Out-Null"],
            env={**os.environ, "ISO_LINK": str(junction), "ISO_TARGET": str(target)},
            capture_output=True, text=True, timeout=30, check=False,
        )
        self.assertEqual(result.returncode, 0)
        try:
            report = isolation.check(
                self.manifest(deployment_roots=[str(junction / "uncreated")])
            )
            self.assertIn(
                {"index": 0, "kind": "link-or-reparse", "root_group": "deployment_roots"},
                report["findings"],
            )
        finally:
            os.rmdir(junction)

    @unittest.skipUnless(os.name == "nt", "Windows junction test")
    def test_manifest_parent_junction_is_not_read(self):
        target = self.root / "manifest-target"
        target.mkdir()
        manifest = target / "input.json"
        manifest.write_text(json.dumps(self.manifest()), encoding="utf-8")
        junction = self.root / "manifest-junction"
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             "New-Item -ItemType Junction -Path $env:ISO_LINK -Target $env:ISO_TARGET | Out-Null"],
            env={**os.environ, "ISO_LINK": str(junction), "ISO_TARGET": str(target)},
            capture_output=True, text=True, timeout=30, check=False,
        )
        self.assertEqual(result.returncode, 0)
        try:
            blocked = self.run_cli(junction / "input.json")
            self.assertEqual(blocked.returncode, 2)
            self.assertEqual(blocked.stdout, "")
            self.assertEqual(blocked.stderr.strip(), "isolation check invalid")
        finally:
            os.rmdir(junction)

    def write_manifest(self, name, data):
        path = self.root / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def run_cli(self, path, *extra):
        return subprocess.run(
            [sys.executable, str(Path(isolation.__file__)), "--manifest", str(path), *extra],
            capture_output=True, text=True, timeout=30, check=False,
        )

    def test_cli_exit_contract_and_fixed_errors(self):
        valid = self.write_manifest("valid.json", self.manifest())
        success = self.run_cli(valid)
        self.assertEqual(success.returncode, 0)
        self.assertTrue(json.loads(success.stdout)["isolated"])

        incomplete = self.write_manifest(
            "incomplete.json", self.manifest(codex_roots=[])
        )
        self.assertEqual(self.run_cli(incomplete).returncode, 1)

        sentinel = "SECRET_ARGUMENT_SENTINEL"
        invalid = self.run_cli(valid, "--unknown", sentinel)
        self.assertEqual(invalid.returncode, 2)
        self.assertEqual(invalid.stdout, "")
        self.assertEqual(invalid.stderr.strip(), "isolation check invalid")
        self.assertNotIn(sentinel, invalid.stderr)

    def test_duplicate_json_key_exits_two(self):
        duplicate = self.root / "duplicate.json"
        duplicate.write_text(
            '{"schema":1,"schema":1,"platform":"zcode"}', encoding="utf-8"
        )
        result = self.run_cli(duplicate)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.strip(), "isolation check invalid")


if __name__ == "__main__":
    unittest.main()
