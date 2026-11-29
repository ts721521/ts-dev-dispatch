import importlib.util
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "platforms/codex/dev-dispatch/source"
spec = importlib.util.spec_from_file_location("dispatch_model_check_test", SOURCE / "model_check.py")
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


class CodexModelCheckTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.now = datetime(2026, 10, 19, tzinfo=timezone.utc)

    def catalog(self, models=None, fetched=None):
        data = {
            "fetched_at": (fetched or self.now).isoformat(),
            "models": [{"slug": m, "visibility": "list"}
                       for m in (checker.runtime.MODELS if models is None else models)],
        }
        (self.home / "models_cache.json").write_text(json.dumps(data), encoding="utf-8")

    def test_current_catalog_still_requires_official_check_and_ignores_known_legacy(self):
        self.catalog([*checker.runtime.MODELS, *checker.runtime.LEGACY_MODELS])
        result = checker.inspect_models(self.home, self.now)
        self.assertEqual(result["status"], "local-catalog-checked")
        self.assertTrue(result["official_check_required"])
        self.assertEqual(result["unreviewed_models"], [])

    def test_missing_corrupt_and_stale_catalogs_are_not_reported_current(self):
        self.assertEqual(checker.inspect_models(self.home, self.now)["status"], "needs-review")
        (self.home / "models_cache.json").write_text("{bad", encoding="utf-8")
        self.assertEqual(checker.inspect_models(self.home, self.now)["status"], "needs-review")
        self.catalog(fetched=self.now - timedelta(days=2))
        self.assertEqual(checker.inspect_models(self.home, self.now)["status"], "needs-review")

    def test_unknown_and_unavailable_models_require_review_without_mutating_pins(self):
        self.catalog(["gpt-7-new"])
        path = self.home / "dispatch.json"
        raw = json.dumps({"standard_model": "gpt-6-sol", "single_model": "gpt-6-astra"})
        path.write_text(raw, encoding="utf-8")
        result = checker.inspect_models(self.home, self.now)
        self.assertEqual(result["unreviewed_models"], ["gpt-7-new"])
        self.assertEqual(result["status"], "needs-review")
        self.assertTrue(any("gpt-6-sol" in note for note in result["notes"]))
        self.assertEqual(path.read_text(encoding="utf-8"), raw)
        self.assertEqual(result["configured_models"]["single_model"], "gpt-6-astra")

    def test_legacy_sol_remains_an_explicit_pin_with_monotonic_escalation(self):
        runtime = checker.runtime
        config = runtime.validate_config({"standard_model": "gpt-6-sol"})
        self.assertEqual(runtime.role_route("worker", "tier", "T1", config=config)[0], "gpt-6-sol")
        self.assertEqual(runtime.role_route("worker", "tier", "T1", True, config)[0], "gpt-6-astra")

    def test_magpie_catalog_checks_without_fetched_at_and_gates_visibility(self):
        (self.home / "config.toml").write_text(
            'model_provider = "magpie"\nmodel_catalog_json = "magpie-models.json"\n',
            encoding="utf-8",
        )
        (self.home / "magpie-models.json").write_text(
            json.dumps({
                "models": [
                    {"slug": "mac/group/coding-fast", "visibility": "list"},
                    {"slug": "mac/group/coding-main", "visibility": "list"},
                    {"slug": "mac/group/coding-deep", "visibility": "list"},
                    {"slug": "anthropic/claude-sonnet-4-5", "visibility": "list"},
                ]
            }),
            encoding="utf-8",
        )
        result = checker.inspect_models(self.home, self.now)
        self.assertEqual(result["provider"], "magpie")
        self.assertEqual(result["catalog_kind"], "magpie")
        self.assertEqual(result["status"], "local-catalog-checked")
        self.assertFalse(result["official_check_required"])
        checked = checker.require_models(self.home, "anthropic/claude-sonnet-4-5")
        self.assertIn("anthropic/claude-sonnet-4-5", checked["visible_models"])
        with self.assertRaises(checker.runtime.ConfigError):
            checker.require_models(self.home, "missing/model")

    def test_magpie_epoch_sentinel_in_models_cache_passes_without_staleness_warning(self):
        (self.home / "config.toml").write_text(
            'openai_base_url = "http://127.0.0.1:3425/backend-api/codex"\n',
            encoding="utf-8",
        )
        (self.home / "models_cache.json").write_text(
            json.dumps({
                "fetched_at": "1970-01-01T00:00:00Z",
                "models": [
                    {"slug": "mac/group/coding-fast", "visibility": "list"},
                    {"slug": "mac/group/coding-main", "visibility": "list"},
                    {"slug": "mac/group/coding-deep", "visibility": "list"},
                    {"slug": "mac/cursor/claude-opus-5-5@1m", "visibility": "list"},
                    {"slug": "gpt-6-luna", "visibility": "list"},
                    {"slug": "gpt-6.1-sol", "visibility": "list"},
                    {"slug": "gpt-6-astra", "visibility": "list"},
                ],
            }),
            encoding="utf-8",
        )
        result = checker.inspect_models(self.home, self.now)
        self.assertEqual(result["provider"], "openai")
        self.assertEqual(result["catalog_kind"], "magpie")
        self.assertEqual(result["status"], "local-catalog-checked")
        self.assertEqual(result["warnings"], [])
        self.assertNotEqual(result["catalog_fetched_at"], "1970-01-01T00:00:00Z")
        checked = checker.require_models(self.home, "mac/cursor/claude-opus-5-5@1m")
        self.assertIn("mac/cursor/claude-opus-5-5@1m", checked["visible_models"])

    def test_explicit_reviewer_sol_is_advisory_and_visible_catalog_still_gates(self):
        runtime = checker.runtime
        now = datetime.now(timezone.utc)
        self.catalog(fetched=now)
        runtime.save_config({
            "modes": {"single-model": {
                "reviewer": {"model": "gpt-6-sol", "reasoning": "high"},
            }},
        }, self.home / "dispatch.json")

        result = checker.require_models(self.home, "gpt-6-sol")
        self.assertEqual(result["status"], "local-catalog-checked")
        self.assertEqual(result["warnings"], [])
        self.assertTrue(any("gpt-6-sol" in note for note in result["notes"]))

        for catalog in (
            None,
            "{bad",
            json.dumps({"fetched_at": (now - timedelta(days=2)).isoformat(),
                        "models": [{"slug": model, "visibility": "list"}
                                   for model in runtime.MODELS]}),
            json.dumps({"fetched_at": now.isoformat(),
                        "models": [{"slug": "gpt-6-astra", "visibility": "list"}]}),
        ):
            with self.subTest(catalog=catalog):
                path = self.home / "models_cache.json"
                if catalog is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_text(catalog, encoding="utf-8")
                with self.assertRaises(runtime.ConfigError):
                    checker.require_models(self.home, "gpt-6-sol")


if __name__ == "__main__":
    unittest.main()
