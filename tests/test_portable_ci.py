import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("portable_ci", ROOT / "tools/portable_ci.py")
PORTABLE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(PORTABLE)


class PortableCiTests(unittest.TestCase):
    def test_every_module_is_explicitly_portable_or_local_only(self):
        discovered_modules = {
            path.stem for path in (ROOT / "tests").glob("test_*.py")
        }
        self.assertEqual(
            discovered_modules,
            set(PORTABLE.PORTABLE_TEST_MODULES)
            | set(PORTABLE.LOCAL_ONLY_TEST_MODULES),
        )
        discovered = set(PORTABLE.portable_test_targets())
        self.assertIn("tests.test_gitea_pr_flow", discovered)
        self.assertIn(PORTABLE.PORTABLE_RELEASE_TEST, discovered)
        for name in PORTABLE.LOCAL_ONLY_TEST_MODULES:
            self.assertNotIn(f"tests.{name}", discovered)


if __name__ == "__main__":
    unittest.main()
