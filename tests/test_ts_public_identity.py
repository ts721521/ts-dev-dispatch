import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class PublicIdentityTests(unittest.TestCase):
    def test_source_identity_and_catalog_keep_publication_separate(self):
        source = ROOT / "platforms/codex/dev-dispatch/source"
        skill = (source / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("\nname: ts-dev-dispatch\n", skill)
        self.assertIn("# TS-dev-dispatch ", skill)
        release = json.loads((source / "RELEASE.json").read_text())
        catalog = json.loads((ROOT / "platforms/codex/catalog.json").read_text())
        current = catalog["skills"][0]
        self.assertEqual(current["name"], "ts-dev-dispatch")
        self.assertEqual(current["public_name"], current["name"])
        self.assertEqual(current["source_version"], release["version"])
        self.assertIn("version: " + release["version"], skill)
        self.assertEqual(release["version"], "0.1.0-dev.45")

        self.assertIsNone(current["loader_path"])
        self.assertTrue(catalog["installation_target"].endswith("skills" + chr(92) + "ts-dev-dispatch"))
        self.assertTrue(current["legacy_loader_path"].endswith("dev-dispatch" + chr(92) + "SKILL.md"))
        self.assertEqual(catalog["version"], "0.1.0-dev.10")
        self.assertEqual(catalog["generic_release"]["version"], catalog["version"])
        self.assertEqual(catalog["historical_skills_c001"][1]["name"], "mb-dispatch-any")
