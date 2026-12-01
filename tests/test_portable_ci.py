import importlib.util
import subprocess
import tempfile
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

    def test_expand_target_units_shards_heavy_stateless_modules_into_four_method_chunks(self):
        units = PORTABLE._expand_target_units(["tests.test_codex_spawn_routing", "tests.test_portable_ci"])
        routing_units = [u for u in units if u[0].startswith("tests.test_codex_spawn_routing[")]
        self.assertGreater(len(routing_units), 1)
        for label, methods in routing_units:
            self.assertLessEqual(len(methods), PORTABLE.DEFAULT_SHARD_SIZE)
            for method in methods:
                self.assertTrue(method.startswith("tests.test_codex_spawn_routing."))
        self.assertIn(("tests.test_portable_ci", ["tests.test_portable_ci"]), units)

    def test_discover_shardable_methods_skips_modules_with_class_or_module_fixtures(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_root = Path(tmp)
            tests_dir = fake_root / "tests"
            tests_dir.mkdir()
            (tests_dir / "test_has_cls.py").write_text(
                "import unittest\nclass A(unittest.TestCase):\n"
                "    @classmethod\n    def setUpClass(cls): pass\n"
                "    def test_one(self): pass\n",
                encoding="utf-8",
            )
            (tests_dir / "test_has_mod.py").write_text(
                "import unittest\ndef setUpModule(): pass\n"
                "class A(unittest.TestCase):\n    def test_one(self): pass\n",
                encoding="utf-8",
            )
            with mock.patch.object(PORTABLE, "ROOT", fake_root):
                self.assertIsNone(PORTABLE._discover_shardable_methods("test_has_cls"))
                self.assertIsNone(PORTABLE._discover_shardable_methods("test_has_mod"))

    def test_select_changed_targets_scopes_by_platform_and_falls_back_safely(self):
        codex_targets, touches_codex = PORTABLE.select_changed_targets(
            ["platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts/config_ui.py"]
        )
        self.assertTrue(touches_codex)
        self.assertIn("tests.test_codex_config_ui", codex_targets)
        self.assertFalse(any(t.startswith("tests.test_zcode_") for t in codex_targets))

        zcode_targets, z_touches_codex = PORTABLE.select_changed_targets(
            ["platforms/zcode/mb-dispatch/source/foo.py"]
        )
        self.assertFalse(z_touches_codex)
        self.assertIn("tests.test_zcode_candidate_build", zcode_targets)
        self.assertFalse(any(t.startswith("tests.test_codex_") for t in zcode_targets))

        audit_targets, audit_touches_codex = PORTABLE.select_changed_targets(
            ["tools/source_audit.py"]
        )
        self.assertFalse(audit_touches_codex)
        self.assertIn("tests.test_zcode_candidate_build", audit_targets)
        self.assertIn("tests.test_zcode_candidate_generic", audit_targets)
        self.assertIn("tests.test_zcode_candidate_native", audit_targets)

        ci_targets, ci_touches_codex = PORTABLE.select_changed_targets(["tools/portable_ci.py"])
        self.assertFalse(ci_touches_codex)
        self.assertEqual(ci_targets, ["tests.test_gitea_pr_flow", "tests.test_portable_ci"])

        fallback_targets, fb_touches_codex = PORTABLE.select_changed_targets(["src/mb_dispatch/state.py"])
        self.assertTrue(fb_touches_codex)
        self.assertEqual(set(fallback_targets), set(PORTABLE.all_test_targets()))

        empty_targets, empty_touches_codex = PORTABLE.select_changed_targets(None)
        self.assertTrue(empty_touches_codex)
        self.assertEqual(set(empty_targets), set(PORTABLE.all_test_targets()))


if __name__ == "__main__":
    unittest.main()
