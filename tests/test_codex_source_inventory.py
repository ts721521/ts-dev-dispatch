import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "codex_source_inventory",
    Path(__file__).resolve().parents[1] / "tools/codex_source_inventory.py",
)
inventory = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(inventory)


class CodexSourceInventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.router = self.root / "router"
        self.payload = self.router / "pkg" / "payload"
        self.native = self.root / "native"
        for path, name in ((self.router, "mb-dispatch-any"), (self.payload, "mb-dispatch"), (self.native, "mb-dispatch")):
            path.mkdir(parents=True, exist_ok=True)
            (path / "SKILL.md").write_text(f"---\nname: {name}\n---\n", encoding="utf-8")

    def spec(self):
        return {
            "schema": 1,
            "catalog_surface": "synthetic-runtime-catalog",
            "roots": [
                {"id": "router", "variant": "generic", "path": str(self.router), "entry": "SKILL.md", "runtime_catalog_advertised": True},
                {"id": "payload", "variant": "generic", "path": str(self.payload), "entry": "SKILL.md", "runtime_catalog_advertised": True},
                {"id": "native", "variant": "native", "path": str(self.native), "entry": "SKILL.md", "runtime_catalog_advertised": False},
            ],
        }

    def test_collects_catalog_entries_and_relationships(self):
        report = inventory.collect(self.spec(), observed_at_utc="2026-09-14T00:00:00+00:00")
        self.assertTrue(report["collection_complete"])
        self.assertEqual([root["descriptor_name"] for root in report["roots"]], ["mb-dispatch-any", "mb-dispatch", "mb-dispatch"])
        self.assertEqual(report["relationships"][0]["relation"], "contains")
        self.assertEqual(len(report["evidence_sha256"]), 64)

    def test_tree_hash_detects_content_change(self):
        before = inventory.collect(self.spec(), observed_at_utc="2026-09-14T00:00:00+00:00")
        (self.native / "worker.py").write_text("value = 1\n", encoding="utf-8")
        after = inventory.collect(self.spec(), observed_at_utc="2026-09-14T00:00:00+00:00")
        self.assertNotEqual(before["roots"][2]["tree_sha256"], after["roots"][2]["tree_sha256"])

    def test_evidence_digest_binds_unsigned_report(self):
        report = inventory.collect(self.spec(), observed_at_utc="2026-09-14T00:00:00+00:00")
        unsigned = {key: value for key, value in report.items() if key != "evidence_sha256"}
        self.assertEqual(report["evidence_sha256"], inventory.canonical_sha256(unsigned))
        self.assertEqual(json.loads(json.dumps(report)), report)

    def test_sensitive_directory_is_excluded_without_reading(self):
        hidden = self.router / "credentials"
        hidden.mkdir()
        (hidden / "secret.py").write_text("must not be read", encoding="utf-8")
        report = inventory.collect(self.spec(), observed_at_utc="2026-09-14T00:00:00+00:00")
        router = report["roots"][0]
        self.assertEqual(router["excluded_directory_count"], 1)
        self.assertFalse(any("secret" in record["path"] for record in router["files"]))

    def test_link_is_rejected_without_following(self):
        link = self.native / "linked"
        try:
            link.symlink_to(self.router, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"symlink unavailable: {type(exc).__name__}")
        with self.assertRaisesRegex(inventory.InventoryError, "link-or-reparse-rejected"):
            inventory.collect(self.spec())


if __name__ == "__main__":
    unittest.main()
