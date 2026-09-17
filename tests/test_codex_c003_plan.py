import hashlib
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLAN_PATH = ROOT / "platforms/codex/improvement-plan.json"


class CodexC003PlanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = json.loads(PLAN_PATH.read_text(encoding="utf-8"))

    def test_plan_binds_accepted_c001_and_c002(self):
        self.assertEqual(
            self.plan["accepted_inputs"]["c001"]["evidence_sha256"],
            "944ff3ffb58eb022bfad6535e4afdaedc11dbe1f876d69e351f23df14377a1a9",
        )
        self.assertEqual(self.plan["accepted_inputs"]["c002"]["disposition"], "PASS")
        self.assertEqual(len(self.plan["accepted_inputs"]["c002"]["review_commit"]), 40)

    def test_catalog_binds_exact_plan_bytes(self):
        catalog = json.loads((ROOT / "platforms/codex/catalog.json").read_text(encoding="utf-8"))
        self.assertEqual(
            catalog["improvement_plan"]["sha256"],
            hashlib.sha256(PLAN_PATH.read_bytes()).hexdigest(),
        )
        release = json.loads((ROOT / catalog["published_release"]).read_text(encoding="utf-8"))
        self.assertEqual(catalog["version"], release["version"])
        self.assertEqual(
            catalog["published_release"],
            f"platforms/codex/releases/{release['version']}/release-manifest.json",
        )
        self.assertTrue(catalog["improvement_plan"]["implementation_authorized"])
        self.assertTrue(catalog["improvement_plan"]["release_authorized"])

    def test_every_review_finding_has_priority_control_and_acceptance(self):
        findings = {finding["id"]: finding for finding in self.plan["findings"]}
        self.assertEqual(set(findings), {"C002-F1", "C002-F2", "C002-F3", "C002-F4"})
        self.assertEqual(findings["C002-F1"]["priority"], "P0")
        self.assertEqual(findings["C002-F2"]["priority"], "P0")
        self.assertEqual(findings["C002-F3"]["priority"], "P1")
        self.assertEqual(findings["C002-F4"]["priority"], "P2")
        for finding in findings.values():
            self.assertTrue(finding["planned_control"])
            self.assertGreaterEqual(len(finding["acceptance"]), 2)

    def test_variants_have_independent_release_boundaries(self):
        native = self.plan["variants"]["native"]
        generic = self.plan["variants"]["generic"]
        for key in ("version_namespace", "package", "live_install_target", "acceptance_namespace", "rollback"):
            self.assertNotEqual(native[key], generic[key])
        self.assertEqual(native["install_state"], "blocked")
        self.assertIn("blocked", generic["install_state"])
        self.assertIsNone(native["current_observed_live_target"])

    def test_cross_platform_updates_and_live_actions_are_blocked(self):
        shared = self.plan["shared_content"]
        self.assertFalse(shared["automatic_cross_platform_update"])
        self.assertFalse(shared["automatic_cross_platform_promotion"])
        self.assertFalse(shared["cross_platform_overwrite"])
        self.assertIn("independent ZCode acceptance", shared["required_binding"])
        self.assertIn("independent Codex acceptance", shared["required_binding"])
        self.assertIn(
            "execute ensure, bootstrap, install, upgrade, repair, activation, or task registration under C003",
            self.plan["prohibited_actions"],
        )


if __name__ == "__main__":
    unittest.main()
