import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("portable_ci", ROOT / "tools/portable_ci.py")
PORTABLE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(PORTABLE)


class PortableCiTests(unittest.TestCase):
    def test_only_exact_artifact_modules_are_excluded(self):
        self.assertEqual(
            PORTABLE.CLEAN_CLONE_EXCLUDED_TESTS,
            {
                "test_zcode_candidate_build",
                "test_zcode_candidate_discovery",
                "test_zcode_candidate_integration",
                "test_zcode_migration_proposal",
                "test_zcode_migration_rehearsal",
                "test_zcode_migration_rehearsal_faults",
                "test_zcode_offline_uat",
                "test_zcode_offline_uat_faults",
                "test_zcode_release_artifacts",
            },
        )
        discovered = set(PORTABLE.portable_test_targets())
        self.assertIn("tests.test_gitea_pr_flow", discovered)
        self.assertIn(PORTABLE.PORTABLE_RELEASE_TEST, discovered)
        for name in PORTABLE.CLEAN_CLONE_EXCLUDED_TESTS:
            self.assertNotIn(f"tests.{name}", discovered)


if __name__ == "__main__":
    unittest.main()
