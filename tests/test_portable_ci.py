import importlib.util
import subprocess
import unittest
from pathlib import Path
from unittest import mock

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
        all_targets = set(PORTABLE.all_test_targets())
        self.assertEqual(all_targets, {f"tests.{m}" for m in discovered_modules})

    def test_run_tests_isolates_codex_home_and_reports_failures_in_parallel(self):
        seen_envs = []

        def fake_run(cmd, *, cwd, env, **_kwargs):
            seen_envs.append((cmd[-1], env.get("CODEX_HOME"), env.get("MDD_MAGPIE_EXE"), env.get("TS_DISPATCH_HUB_DIR")))
            rc = 1 if cmd[-1] == "tests.fake_fail" else 0
            return subprocess.CompletedProcess(cmd, rc, "", "boom\n" if rc else "")

        with (
            mock.patch.object(PORTABLE, "portable_test_targets", return_value=["tests.fake_ok", "tests.fake_fail"]),
            mock.patch.object(PORTABLE.subprocess, "run", side_effect=fake_run),
            mock.patch("sys.stderr"),
            mock.patch("builtins.print"),
        ):
            ok = PORTABLE.run_tests(verbosity=1, jobs=2, report_timings=True)

        self.assertFalse(ok)
        self.assertEqual(len(seen_envs), 2)
        codex_homes = {row[1] for row in seen_envs}
        self.assertEqual(len(codex_homes), 2)
        for _, ch, magpie, hub in seen_envs:
            self.assertTrue(ch)
            self.assertEqual(magpie, "off")
            self.assertEqual(hub, "off")


if __name__ == "__main__":
    unittest.main()
