from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
RELEASE = ROOT / "platforms/zcode/releases/0.2.0-dev.0"
SPEC = importlib.util.spec_from_file_location(
    "zcode_release_uat", ROOT / "tools/run_zcode_offline_uat.py"
)
uat = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(uat)


class ZCodeReleaseArtifactTests(unittest.TestCase):
    def test_manifest_binds_commits_trees_manifests_and_reproducible_archives(self):
        release = json.loads((RELEASE / "release-manifest.json").read_text("utf-8"))
        self.assertEqual(release["platform"], "zcode")
        self.assertFalse(release["deployment_allowed"])
        self.assertEqual(release["release_acceptance"], "blocked")
        for commit in (release["candidate_commit"], release["binding_commit"]):
            subprocess.run(
                ["git", "cat-file", "-e", f"{commit}^{{commit}}"],
                cwd=ROOT,
                check=True,
                capture_output=True,
            )

        for variant, skill in (("native", "mb-dispatch"), ("generic", "mb-dispatch-any")):
            record = release["candidates"][variant]
            candidate = ROOT / f"platforms/zcode/{skill}/candidates/0.2.0-dev.0"
            manifest_path = candidate / "candidate-manifest.json"
            provenance_path = candidate / "provenance.json"
            manifest = json.loads(manifest_path.read_text("utf-8"))
            self.assertEqual(
                record["candidate_tree_sha256"], manifest["candidate_tree_sha256"]
            )
            self.assertEqual(
                record["manifest_sha256"],
                hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
            )
            self.assertEqual(
                record["provenance_sha256"],
                hashlib.sha256(provenance_path.read_bytes()).hexdigest(),
            )
            archive = ROOT / record["archive_path"]
            self.assertEqual(record["archive_size"], archive.stat().st_size)
            self.assertEqual(
                record["archive_sha256"], hashlib.sha256(archive.read_bytes()).hexdigest()
            )
            with tempfile.TemporaryDirectory() as temporary:
                rebuilt = Path(temporary) / f"{variant}.zip"
                self.assertEqual(
                    record["archive_sha256"], uat._archive(candidate / "candidate", rebuilt)
                )

    def test_tag_contract_names_an_offline_release_and_keeps_live_gates_pending(self):
        release = json.loads((RELEASE / "release-manifest.json").read_text("utf-8"))
        self.assertEqual(release["release_tag"], "zcode-v0.2.0-dev.0")
        self.assertEqual(release["shared_core"]["version"], release["version"])
        self.assertGreaterEqual(len(release["pending_live_gates"]), 5)


if __name__ == "__main__":
    unittest.main()
