from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).parents[1]
CANONICAL_ZIP = (
    ROOT.parents[2]
    / ".local-only/baseline/20260913T123720Z-69ca546a/mb-dispatch-generic-20260913.zip"
)
SPEC = importlib.util.spec_from_file_location(
    "build_zcode_candidates", ROOT / "tools/build_zcode_candidates.py"
)
builder = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(builder)


class CandidateDiscoveryTests(unittest.TestCase):
    def test_mechanical_evidence_is_not_discoverable_and_candidate_layout_is_qualified(
        self,
    ) -> None:
        with TemporaryDirectory() as temporary:
            output = Path(temporary)
            builder.build(ROOT, output, CANONICAL_ZIP)
            native = output / "mb-dispatch/candidates/0.2.0-dev.0"
            generic = output / "mb-dispatch-any/candidates/0.2.0-dev.0"
            baseline_skills = list((native / "mechanical-baseline").rglob("SKILL.md"))
            baseline_skills += list((generic / "mechanical-baseline").rglob("SKILL.md"))
            self.assertEqual(baseline_skills, [])
            self.assertTrue(
                (
                    native / "candidate/project/.zcode/skills/mb-dispatch/SKILL.md"
                ).is_file()
            )
            scan_root = generic / "candidate/scan-root"
            scan_files = sorted(
                path.relative_to(scan_root).as_posix()
                for path in scan_root.rglob("*")
                if path.is_file()
            )
            self.assertEqual(scan_files, ["mb-dispatch-any/SKILL.md"])
            self.assertTrue(
                (generic / "candidate/payload/mb-dispatch/SKILL.template.md").is_file()
            )
            self.assertFalse(
                (generic / "candidate/payload/mb-dispatch/SKILL.md").exists()
            )
            self.assertTrue((generic / "candidate/router-source/anyinit.py").is_file())


if __name__ == "__main__":
    unittest.main()
