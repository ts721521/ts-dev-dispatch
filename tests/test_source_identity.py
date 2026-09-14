import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("source_identity", Path(__file__).resolve().parents[1] / "tools/source_identity.py")
identity = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(identity)


class SourceIdentityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / "SKILL.md"
        self.source.write_bytes(b"synthetic source\n")

    def manifest(self, *paths):
        return {"schema": 1, "source_roots": [str(self.root)], "files": [
            {"id": str(index), "declared_host": "historical", "style": "native", "path": str(path)}
            for index, path in enumerate(paths or (self.source,))
        ]}

    def test_hashes_do_not_promote_host_or_gate(self):
        report = identity.collect(self.manifest())
        self.assertTrue(report["collection_complete"])
        self.assertEqual(report["files"][0]["sha256"], hashlib.sha256(b"synthetic source\n").hexdigest())
        self.assertEqual(report["source_gate"], "pending")
        self.assertEqual(report["files"][0]["actual_loading"], "pending")

    def test_missing_file_is_incomplete(self):
        report = identity.collect(self.manifest(self.root / "missing.py"))
        self.assertFalse(report["collection_complete"])

    def test_sensitive_paths_rejected_before_open(self):
        for path in (self.root / "config.json", self.root / "logs/source.py", self.root / ".env.txt", self.root / "state/data.py",
                     self.root / ".config/settings.py", self.root / "preferences.md", self.root / "private/token.txt"):
            with self.subTest(path=path), patch.object(identity.os, "open", side_effect=AssertionError("must not open")):
                self.assertFalse(identity.collect(self.manifest(path))["collection_complete"])

    def test_relative_path_and_parent_traversal_rejected(self):
        with self.assertRaises(identity.EvidenceError):
            identity.collect(self.manifest(Path("source.py")))
        self.assertFalse(identity.collect(self.manifest(self.root / ".." / "source.py"))["collection_complete"])

    def test_no_recursive_discovery_or_execution(self):
        script = self.root / "danger.py"
        script.write_text("raise RuntimeError('must not execute')", encoding="utf-8")
        (self.root / "config.json").write_text("private fixture", encoding="utf-8")
        report = identity.collect(self.manifest(script))
        self.assertTrue(report["collection_complete"])
        self.assertEqual(len(report["files"]), 1)

    def test_drift_between_passes_is_incomplete(self):
        original = identity.observe
        calls = 0

        def mutate(path):
            nonlocal calls
            calls += 1
            if calls == 2:
                path.write_bytes(b"changed\n")
            return original(path)

        with patch.object(identity, "observe", side_effect=mutate):
            report = identity.collect(self.manifest())
        self.assertFalse(report["collection_complete"])
        self.assertEqual(report["files"][0]["reason"], "changed-between-passes")
        self.assertNotIn("sha256", report["files"][0])
        self.assertNotIn("topology", report["files"][0])

    def test_link_and_parent_link_are_not_followed(self):
        link = self.root / "linked"
        try:
            link.symlink_to(self.root, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"symlink creation unavailable: {type(exc).__name__}")
        with patch.object(identity.os, "open", side_effect=AssertionError("must not open")):
            report = identity.collect(self.manifest(link / "SKILL.md"))
        self.assertFalse(report["collection_complete"])
        self.assertEqual(report["files"][0]["reason"], "link-or-reparse-target-not-read")

    @unittest.skipUnless(os.name == "nt", "Windows junction test")
    def test_windows_parent_junction_is_not_followed(self):
        link = self.root / "junction"
        # Both paths belong to this test's resolved temporary directory. Remove
        # only the junction itself before TemporaryDirectory cleans up the root.
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             "New-Item -ItemType Junction -Path $env:IDENTITY_TEST_LINK -Target $env:IDENTITY_TEST_ROOT | Out-Null"],
            env={**os.environ, "IDENTITY_TEST_LINK": str(link), "IDENTITY_TEST_ROOT": str(self.root)},
            capture_output=True, timeout=30, check=False,
        )
        self.assertEqual(result.returncode, 0, "synthetic junction creation failed")
        try:
            with patch.object(identity.os, "open", side_effect=AssertionError("must not open")):
                report = identity.collect(self.manifest(link / "SKILL.md"))
                with self.assertRaises(identity.EvidenceError):
                    identity.load_manifest(link / ".local-only/input.json")
            self.assertFalse(report["collection_complete"])
            self.assertEqual(report["files"][0]["reason"], "link-or-reparse-target-not-read")
        finally:
            os.rmdir(link)

    def test_same_size_content_drift_is_detected(self):
        original = identity.observe
        calls = 0

        def mutate(path):
            nonlocal calls
            calls += 1
            if calls == 2:
                info = path.stat()
                path.write_bytes(b"x" * info.st_size)
                os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
            return original(path)

        with patch.object(identity, "observe", side_effect=mutate):
            self.assertFalse(identity.collect(self.manifest())["collection_complete"])

    def test_windows_ctime_api_difference_does_not_reject_stable_bytes(self):
        real_fstat = identity.os.fstat

        def different_ctime(fd):
            from types import SimpleNamespace
            info = real_fstat(fd)
            return SimpleNamespace(**{
                name: getattr(info, name) + (123 if name == "st_ctime_ns" else 0)
                for name in ("st_dev", "st_ino", "st_mode", "st_size", "st_mtime_ns", "st_ctime_ns")
            })

        with patch.object(identity.os, "fstat", side_effect=different_ctime):
            self.assertTrue(identity.collect(self.manifest())["collection_complete"])

    def test_hardlinks_identified_as_same_file(self):
        alias = self.root / "alias.md"
        os.link(self.source, alias)
        report = identity.collect(self.manifest(self.source, alias))
        self.assertEqual(report["same_file_groups"], [["0", "1"]])

    def test_equal_copies_do_not_prove_sharing(self):
        copy = self.root / "copy.md"
        copy.write_bytes(self.source.read_bytes())
        report = identity.collect(self.manifest(self.source, copy))
        self.assertEqual(report["same_file_groups"], [])

    def test_nonregular_file_rejected(self):
        directory = self.root / "directory.py"
        directory.mkdir()
        self.assertFalse(identity.collect(self.manifest(directory))["collection_complete"])

    def test_invalid_manifests_rejected(self):
        duplicate = self.manifest(self.source, self.source)
        duplicate["files"][1]["id"] = "0"
        for manifest in ({"schema": 2, "files": []}, {"schema": 1, "files": []}, duplicate):
            with self.subTest(manifest=manifest), self.assertRaises(identity.EvidenceError):
                identity.collect(manifest)

    def test_source_bytes_unchanged(self):
        before = self.source.read_bytes()
        identity.collect(self.manifest())
        self.assertEqual(self.source.read_bytes(), before)

    def test_supported_extensions_do_not_cause_metadata_false_drift(self):
        for suffix in sorted(identity.SOURCE_SUFFIXES):
            with self.subTest(suffix=suffix):
                source = self.root / ("synthetic" + suffix)
                source.write_bytes(b"synthetic fixture\n")
                self.assertTrue(identity.collect(self.manifest(source))["collection_complete"])

    def test_file_outside_reviewed_roots_rejected(self):
        with self.assertRaises(identity.EvidenceError):
            identity.collect(self.manifest(self.root.parent / "outside.py"))

    def test_home_and_filesystem_roots_are_too_broad(self):
        for root in (Path.home(), Path(self.root.anchor)):
            manifest = self.manifest()
            manifest["source_roots"] = [str(root)]
            with self.assertRaises(identity.EvidenceError):
                identity.collect(manifest)

    def test_manifest_must_be_local_only_regular_json(self):
        folder = self.root / ".local-only"
        folder.mkdir()
        manifest = folder / "input.json"
        manifest.write_text(json.dumps(self.manifest()), encoding="utf-8")
        self.assertEqual(identity.load_manifest(manifest), self.manifest())
        with self.assertRaises(identity.EvidenceError):
            identity.load_manifest(self.root / "config.json")

    def test_manifest_link_is_not_read(self):
        folder = self.root / ".local-only"
        folder.mkdir()
        target = folder / "input.json"
        target.write_text(json.dumps(self.manifest()), encoding="utf-8")
        link = folder / "link.json"
        try:
            link.symlink_to(target)
        except OSError as exc:
            self.skipTest(f"symlink creation unavailable: {type(exc).__name__}")
        with patch.object(identity.os, "open", side_effect=AssertionError("must not open")), self.assertRaises(identity.EvidenceError):
            identity.load_manifest(link)

    def test_cli_success_and_failure_exit_contract(self):
        folder = self.root / ".local-only"
        folder.mkdir()
        manifest = folder / "input.json"
        for data, expected in ((self.manifest(), 0), (self.manifest(self.root / "missing.py"), 2)):
            manifest.write_text(json.dumps(data), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(Path(identity.__file__)), "--manifest", str(manifest)],
                capture_output=True, text=True, timeout=30, check=False,
            )
            self.assertEqual(result.returncode, expected)
            self.assertEqual(json.loads(result.stdout)["source_gate"], "pending")


if __name__ == "__main__":
    unittest.main()
