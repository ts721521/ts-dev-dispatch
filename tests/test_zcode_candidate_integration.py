from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
CANONICAL_ZIP = (
    ROOT.parents[2]
    / ".local-only/baseline/20260913T123720Z-69ca546a/mb-dispatch-generic-20260913.zip"
)
SPEC = importlib.util.spec_from_file_location(
    "zcode_integration_builder", ROOT / "tools/build_zcode_candidates.py"
)
builder = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(builder)


def snapshot(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }


class CandidateIntegrationTests(unittest.TestCase):
    def test_checked_in_candidates_equal_fresh_clean_build(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            builder.build(ROOT, output, CANONICAL_ZIP)
            for skill, count in (("mb-dispatch", 18), ("mb-dispatch-any", 24)):
                fresh = output / skill / "candidates/0.2.0-dev.0"
                checked = ROOT / "platforms/zcode" / skill / "candidates/0.2.0-dev.0"
                self.assertEqual(snapshot(fresh), snapshot(checked))
                manifest = json.loads((fresh / "candidate-manifest.json").read_text())
                provenance = json.loads((fresh / "provenance.json").read_text())
                self.assertEqual(len(manifest["overlay_inventory"]), count)
                self.assertEqual(manifest["blocking_placeholder_count"], 0)
                self.assertTrue(manifest["candidate_clean"])
                self.assertFalse(manifest["deployment_allowed"])
                self.assertEqual(
                    manifest["candidate_commit"],
                    {
                        "status": "bound",
                        "value": "f28f37ebf78b68ee842630a307987198c263712e",
                    },
                )
                self.assertTrue(provenance["audit"]["status"].startswith("pass"))
                self.assertFalse(
                    any(
                        item["transform"] == "blocking-placeholder"
                        for item in provenance["files"]
                    )
                )
                resolved = [
                    item
                    for item in provenance["files"]
                    if item["transform"] == "resolved-by-overlay-v1"
                ]
                self.assertEqual(len(resolved), count)

    def test_overlay_metadata_discovery_and_external_import_contract(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "build"
            builder.build(ROOT, output, CANONICAL_ZIP)
            generic = output / "mb-dispatch-any/candidates/0.2.0-dev.0"
            manifest = json.loads((generic / "candidate-manifest.json").read_text())
            overlay = manifest["overlay_manifest"]
            source = (
                ROOT / "platforms/zcode/overlays/0.2.0-dev.0/generic" / overlay["path"]
            )
            raw = source.read_bytes()
            self.assertEqual(
                (len(raw), hashlib.sha256(raw).hexdigest()),
                (overlay["size"], overlay["sha256"]),
            )
            candidate = generic / "candidate"
            skills = [
                path.relative_to(candidate).as_posix()
                for path in candidate.rglob("SKILL.md")
            ]
            self.assertEqual(skills, ["scan-root/mb-dispatch-any/SKILL.md"])
            self.assertFalse((candidate / "payload/mb-dispatch/SKILL.md").exists())
            environment = {
                **os.environ,
                "PYTHONPATH": "",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            for entry, module in (
                (candidate / "payload/mb-dispatch/scripts", "spawn"),
                (candidate / "router-source", "anyinit"),
            ):
                probe = entry / "_integration_probe.py"
                probe.write_text(
                    f"import {module},mb_dispatch_core;print(mb_dispatch_core.__file__)\n",
                    encoding="utf-8",
                )
                try:
                    result = subprocess.run(
                        [sys.executable, str(probe)],
                        cwd=temporary,
                        env=environment,
                        check=True,
                        capture_output=True,
                        text=True,
                    )
                finally:
                    probe.unlink(missing_ok=True)
                self.assertIn(str(entry / "mb_dispatch_core"), result.stdout)


if __name__ == "__main__":
    unittest.main()
