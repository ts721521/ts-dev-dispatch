import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_PATH = (
    ROOT / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts/codex_runtime.py"
)
PROFILES_PATH = RUNTIME_PATH.with_name("config_profiles.py")


def load_runtime():
    spec = importlib.util.spec_from_file_location("codex_dispatch_runtime_test", RUNTIME_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def load_profiles(runtime):
    spec = importlib.util.spec_from_file_location("codex_dispatch_profiles_test", PROFILES_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    previous = sys.modules.get("codex_runtime")
    sys.modules["codex_runtime"] = runtime
    try:
        spec.loader.exec_module(module)
    finally:
        if previous is None:
            sys.modules.pop("codex_runtime", None)
        else:
            sys.modules["codex_runtime"] = previous
    return module


class FakeProcess:
    def __init__(self, lines, returncode=0):
        self.stdout = io.StringIO("".join(lines))
        self.returncode = returncode

    def wait(self):
        return self.returncode


class CodexDispatchRuntimeTests(unittest.TestCase):
    def test_classify_error_permissions_are_not_quota(self):
        scripts = ROOT / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"
        sys.path.insert(0, str(scripts))
        import dispatch_telemetry as tele
        self.assertEqual(tele.classify_error("insufficient permissions"), "sandbox_blocked")
        self.assertEqual(tele.classify_error("INSUFFICIENT_QUOTA for model"), "quota_402")
        self.assertEqual(tele.classify_error("insufficient_quota"), "quota_402")


    def setUp(self):
        self.isolated_home = tempfile.TemporaryDirectory()
        self.addCleanup(self.isolated_home.cleanup)
        self.env_patch = mock.patch.dict(
            os.environ, {"CODEX_HOME": self.isolated_home.name}
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.runtime = load_runtime()

    def test_config_is_gpt6_only_and_d_does_not_inherit_old_main_model(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            (home / "config.toml").write_text('model = "gpt-5.6-sol"\n', encoding="utf-8")
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
                self.assertEqual(
                    self.runtime.load_config(),
                    {
                        "fast_model": "gpt-6-luna",
                        "standard_model": "gpt-6.2-sol",
                        "strong_model": "gpt-6.2-astra",
                        "single_model": "gpt-6.2-sol",
                        "modes": {},
                        "sandbox_mode": "workspace-write",
                    },
                )
                saved = self.runtime.save_config({"single_model": "gpt-6-luna"})
                self.assertEqual(saved["single_model"], "gpt-6-luna")
                self.assertTrue((home / "dispatch.json").is_file())

    def test_fresh_mode_defaults_to_golden_triangle_and_preserves_explicit_mode(self):
        spec = importlib.util.spec_from_file_location("dispatch_mode_test", RUNTIME_PATH.with_name("dispatch_mode.py"))
        dispatch_mode = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(dispatch_mode)
        path = Path(self.isolated_home.name) / "dispatch-mode.json"
        for contents in (None, "{broken", '{"mode":"unknown"}'):
            if contents is not None:
                path.write_text(contents, encoding="utf-8")
            mode = dispatch_mode.load_mode(path)["mode"]
            self.assertEqual(mode, "flash-all")
            self.assertEqual(self.runtime.worker_route("T1", mode)[0], "gpt-6-luna")
            self.assertEqual(self.runtime.role_route("coordinator", mode, "T1")[0], "gpt-6.2-sol")
            self.assertEqual(self.runtime.review_route(mode, "T1")[0], "gpt-6.2-astra")
        dispatch_mode.set_mode("tier", path=path)
        self.assertEqual(dispatch_mode.load_mode(path)["mode"], "tier")

    def test_modes_use_codex_models_and_d_never_escalates(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            (home / "dispatch.json").write_text(
                json.dumps({
                    "fast_model": "gpt-6-luna",
                    "strong_model": "gpt-6-astra",
                    "single_model": "gpt-6.1-sol",
                }),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
                self.assertEqual(self.runtime.worker_route("T0", "tier"), ("gpt-6-luna", 60, "low"))
                self.assertEqual(self.runtime.worker_route("T1", "tier"), ("gpt-6.2-sol", 100, "medium"))
                self.assertEqual(self.runtime.worker_route("T2", "tier"), ("gpt-6.2-sol", 160, "high"))
                self.assertEqual(self.runtime.worker_route("T3", "tier"), ("gpt-6-astra", 120, "high"))
                self.assertEqual(self.runtime.worker_route("T3", "flash-all")[0], "gpt-6-luna")
                self.assertEqual(self.runtime.review_route("flash-all")[0], "gpt-6-astra")
                self.assertEqual(self.runtime.review_route("tier", "T2")[0], "gpt-6-astra")
                self.assertEqual(self.runtime.review_route("tier", "T3")[0], "gpt-6-astra")
                self.assertEqual(self.runtime.review_route("flash-everything")[0], "gpt-6-luna")
                self.assertEqual(
                    self.runtime.worker_route("T3", "single-model", escalate=True)[0],
                    "gpt-6.1-sol",
                )
                self.assertEqual(self.runtime.review_route("single-model")[0], "gpt-6.1-sol")
                for mode in self.runtime.MODES:
                    for role in self.runtime.ROLES:
                        for tier in ("T0", "T1", "T2", "T3"):
                            model, _, effort = self.runtime.role_route(role, mode, tier)
                            self.assertIn(model, self.runtime.MODELS)
                            self.assertIn(effort, ("low", "medium", "high"))

    def test_single_model_routes_reviewers_to_single_model_by_default(self):
        config = self.runtime.validate_config({
            "standard_model": "gpt-6.1-sol",
            "strong_model": "gpt-6-astra",
            "single_model": "gpt-6-astra",
        })
        expected = {
            "T0": ("gpt-6-astra", 60, "medium"),
            "T1": ("gpt-6-astra", 100, "medium"),
            "T2": ("gpt-6-astra", 160, "high"),
            "T3": ("gpt-6-astra", 120, "high"),
        }
        for tier, route in expected.items():
            with self.subTest(tier=tier):
                self.assertEqual(
                    self.runtime.role_route("reviewer", "single-model", tier, config=config),
                    route,
                )
        self.assertEqual(
            self.runtime.role_route("worker", "single-model", "T1", config=config),
            ("gpt-6-astra", 100, "medium"),
        )
        self.assertEqual(
            self.runtime.role_route("complex", "single-model", "T3", config=config),
            ("gpt-6-astra", 120, "high"),
        )

    def test_magpie_provider_defaults_catalog_effort_alignment_and_escalation(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            (home / "config.toml").write_text(
                'model_provider = "magpie"\nmodel_catalog_json = "magpie-models.json"\n',
                encoding="utf-8",
            )
            (home / "magpie-models.json").write_text(
                json.dumps({
                    "models": [
                        {
                            "slug": "mac/group/coding-fast",
                            "display_name": "快速编码分组",
                            "visibility": "list",
                            "supported_reasoning_levels": [{"effort": "low"}, {"effort": "medium"}],
                        },
                        {
                            "slug": "mac/group/coding-main",
                            "display_name": "日常主力分组",
                            "visibility": "list",
                            "supported_reasoning_levels": [{"effort": "medium"}, {"effort": "high"}],
                        },
                        {
                            "slug": "mac/group/coding-deep",
                            "display_name": "深度审查分组",
                            "visibility": "list",
                            "supported_reasoning_levels": [{"effort": "high"}, {"effort": "xhigh"}],
                        },
                        {
                            "slug": "deepseek/deepseek-chat",
                            "display_name": "DeepSeek Chat",
                            "visibility": "list",
                        },
                    ]
                }),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
                cfg = self.runtime.load_config()
                self.assertEqual(cfg["fast_model"], "mac/group/coding-fast")
                self.assertEqual(cfg["standard_model"], "mac/group/coding-main")
                self.assertEqual(cfg["strong_model"], "mac/group/coding-deep")
                self.assertEqual(cfg["single_model"], "mac/group/coding-main")
                # T0 on single-model coding-main auto-aligns 'low' -> 'medium'
                self.assertEqual(
                    self.runtime.worker_route("T0", "single-model"),
                    ("mac/group/coding-main", 60, "medium"),
                )
                # Test Golden Triangle routing under Mode B (flash-all):
                # worker=coding-fast, coordinator=coding-main, reviewer(T0-T3)=coding-deep
                self.assertEqual(self.runtime.role_route("coordinator", "flash-all", "T1")[0], "mac/group/coding-main")
                self.assertEqual(self.runtime.worker_route("T1", "flash-all")[0], "mac/group/coding-fast")
                self.assertEqual(self.runtime.review_route("flash-all", "T0")[0], "mac/group/coding-deep")
                self.assertEqual(self.runtime.review_route("flash-all", "T1")[0], "mac/group/coding-deep")
                # Escalation steps through configured Magpie slots
                self.assertEqual(
                    self.runtime.worker_route("T1", "flash-all", True),
                    ("mac/group/coding-main", 100, "high"),
                )
                self.assertEqual(
                    self.runtime.worker_route("T1", "tier", True),
                    ("mac/group/coding-deep", 100, "high"),
                )
                # Custom model from magpie-models.json is accepted
                saved = self.runtime.save_config({"single_model": "deepseek/deepseek-chat"})
                self.assertEqual(saved["single_model"], "deepseek/deepseek-chat")
                cmd = self.runtime.build_command("mac/group/coding-main", "high")
                self.assertIn('model_provider="magpie"', cmd)
                self.assertNotIn('model_provider="openai"', cmd)

    def test_magpie_local_proxy_defaults_and_combo_cli_matrix(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            (home / "config.toml").write_text(
                'openai_base_url = "http://127.0.0.1:3425/backend-api/codex"\n',
                encoding="utf-8",
            )
            (home / "models_cache.json").write_text(
                json.dumps({
                    "fetched_at": "1970-01-01T00:00:00Z",
                    "models": [
                        {"slug": "mac/group/coding-fast", "visibility": "list"},
                        {"slug": "mac/group/coding-main", "visibility": "list"},
                        {"slug": "mac/group/coding-deep", "visibility": "list"},
                        {"slug": "mac/cursor/composer-2.5", "visibility": "list"},
                        {"slug": "mac/auto/claude-sonnet-5-5", "visibility": "list"},
                        {"slug": "mac/auto/gpt-6.2-astra", "visibility": "list"},
                    ],
                }),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
                # Local Magpie proxy should default slots to Magpie coding-* tiers
                cfg = self.runtime.load_config()
                self.assertEqual(cfg["fast_model"], "mac/group/coding-fast")
                self.assertEqual(cfg["standard_model"], "mac/group/coding-main")
                self.assertEqual(cfg["strong_model"], "mac/group/coding-deep")
                combos = {c["id"]: c for c in self.runtime.build_model_combos()}
                self.assertTrue(combos["magpie-triangle"]["available"])
                self.assertTrue(combos["cross-claude-gpt"]["available"])
                rc = self.runtime.main(["config", "set", "--combo", "cross-claude-gpt", "--mode", "single-model"])
                self.assertEqual(rc, 0)
                self.assertEqual(self.runtime.review_route("single-model")[0], "mac/auto/gpt-6.2-astra")
                rc2 = self.runtime.main(["config", "set", "--combo", "magpie-triangle-t3main", "--mode", "flash-all"])
                self.assertEqual(rc2, 0)
                self.assertEqual(self.runtime.worker_route("T1", "flash-all")[0], "mac/group/coding-fast")
                self.assertEqual(self.runtime.worker_route("T3", "flash-all")[0], "mac/group/coding-main")
                self.assertEqual(self.runtime.review_route("flash-all", "T1")[0], "mac/group/coding-deep")

    def test_neon_orchestrator_experimental_combo_keeps_defaults(self):
        """Issue #89: add an experimental Neon-coordinator combo without touching the 9 defaults."""
        # Real local Magpie slugs observed via `magpie models` on 2026-12-04 (no mac/ prefix on this client).
        local_slugs = [
            "group/coding-fast", "group/coding-main", "group/coding-deep",
            "auto/gpt-6.2-sol", "auto/gpt-6.2-astra", "auto/gemini-4-neon",
            "openai/gpt-6.2-sol", "openai/gpt-6.2-astra",
            "codex/gpt-6.2-sol", "codex/gpt-6.2-astra",
            "chatgpt-api/gpt-6.2-sol", "chatgpt-api/gpt-6.2-astra",
            "gs/copilot/gemini-4-neon",
        ]
        cat = {slug: {"efforts": ["low", "medium", "high", "xhigh"]} for slug in local_slugs}
        legacy_ids = [
            "magpie-triangle", "magpie-triangle-t3main", "cross-claude-gpt", "cross-gpt-claude",
            "cn-speed-deep-guard", "glm-kimi-opus", "million-context", "zero-cost-drill", "openai-native",
        ]
        combos = self.runtime.build_model_combos(catalog=cat)
        by_id = {c["id"]: c for c in combos}
        self.assertEqual(len(combos), len(legacy_ids) + 1)
        for legacy in legacy_ids:
            self.assertIn(legacy, by_id)
        neon = by_id["neon-orchestrator"]
        self.assertIn("实验", neon["tag"])
        self.assertIn("实验", neon["name"])
        self.assertTrue(neon["available"])
        self.assertEqual(neon["fast_model"], "auto/gpt-6.2-sol")
        self.assertEqual(neon["standard_model"], "auto/gemini-4-neon")
        self.assertEqual(neon["strong_model"], "auto/gpt-6.2-astra")
        self.assertEqual(neon["single_model"], "auto/gemini-4-neon")
        self.assertEqual(neon["mode_overrides"]["single-model"]["reviewer"]["model"], "auto/gpt-6.2-astra")
        # Default backend slots are untouched by the new combo.
        self.assertEqual(
            self.runtime.default_slot_models("magpie", catalog=cat),
            {
                "fast_model": "group/coding-fast",
                "standard_model": "group/coding-main",
                "strong_model": "group/coding-deep",
                "single_model": "group/coding-main",
            },
        )
        # Default combos keep their curated picks (not hijacked by the Neon combo).
        self.assertEqual(by_id["cross-gpt-claude"]["standard_model"], "auto/gpt-6.2-sol")
        self.assertEqual(by_id["cross-gpt-claude"]["strong_model"], "group/coding-deep")
        self.assertEqual(by_id["cross-claude-gpt"]["strong_model"], "auto/gpt-6.2-astra")
        self.assertEqual(by_id["openai-native"]["fast_model"], self.runtime.DEFAULT_FAST_MODEL)

        # Author-style catalog with mac/ prefixes resolves to the exact preferred slugs.
        mac_cat = {"mac/" + slug: info for slug, info in cat.items()}
        mac_neon = {c["id"]: c for c in self.runtime.build_model_combos(catalog=mac_cat)}["neon-orchestrator"]
        self.assertTrue(mac_neon["available"])
        self.assertEqual(mac_neon["fast_model"], "mac/auto/gpt-6.2-sol")
        self.assertEqual(mac_neon["standard_model"], "mac/auto/gemini-4-neon")
        self.assertEqual(mac_neon["strong_model"], "mac/auto/gpt-6.2-astra")

        # Fallbacks: Neon via Copilot when the auto/ aggregate is absent; Sol via openai/; Astra via chatgpt-api/.
        no_auto_neon = {k: v for k, v in cat.items() if k != "auto/gemini-4-neon"}
        self.assertEqual(
            {c["id"]: c for c in self.runtime.build_model_combos(catalog=no_auto_neon)}["neon-orchestrator"]["standard_model"],
            "gs/copilot/gemini-4-neon",
        )
        only_alt = {
            slug: {"efforts": ["high"]}
            for slug in ("auto/gemini-4-neon", "openai/gpt-6.2-sol", "chatgpt-api/gpt-6.2-astra")
        }
        alt_neon = {c["id"]: c for c in self.runtime.build_model_combos(catalog=only_alt)}["neon-orchestrator"]
        self.assertEqual(alt_neon["fast_model"], "openai/gpt-6.2-sol")
        self.assertEqual(alt_neon["strong_model"], "chatgpt-api/gpt-6.2-astra")
        # Nothing from the Neon stack present: fall back to the Magpie coding-* groups, marked unavailable.
        bare = {slug: {} for slug in ("group/coding-fast", "group/coding-main", "group/coding-deep")}
        bare_neon = {c["id"]: c for c in self.runtime.build_model_combos(catalog=bare)}["neon-orchestrator"]
        self.assertEqual(
            (bare_neon["fast_model"], bare_neon["standard_model"], bare_neon["strong_model"]),
            ("group/coding-fast", "group/coding-main", "group/coding-deep"),
        )
        self.assertFalse(bare_neon["available"])

        # CLI apply works and routes coordinator -> Neon, worker -> Sol, reviewer -> Astra under Mode B.
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            (home / "config.toml").write_text(
                'model_provider = "magpie"\nmodel_catalog_json = "magpie-models.json"\n',
                encoding="utf-8",
            )
            (home / "magpie-models.json").write_text(
                json.dumps({"models": [{"slug": slug, "visibility": "list", **info} for slug, info in cat.items()]}),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
                rc = self.runtime.main(["config", "set", "--combo", "neon-orchestrator", "--mode", "flash-all"])
                self.assertEqual(rc, 0)
                self.assertEqual(self.runtime.role_route("coordinator", "flash-all", "T1")[0], "auto/gemini-4-neon")
                self.assertEqual(self.runtime.worker_route("T1", "flash-all")[0], "auto/gpt-6.2-sol")
                self.assertEqual(self.runtime.review_route("flash-all", "T1")[0], "auto/gpt-6.2-astra")
                applied = self.runtime.load_config()
                self.assertEqual(applied["standard_model"], "auto/gemini-4-neon")
                self.assertEqual(applied["single_model"], "auto/gemini-4-neon")
                # A fresh config (no combo) still defaults to the coding-* tiers, not Neon.
                (home / "dispatch.json").unlink()
                fresh = self.runtime.load_config()
                self.assertEqual(fresh["standard_model"], "group/coding-main")
                self.assertEqual(fresh["fast_model"], "group/coding-fast")

    def test_probe_scheme_models_parses_live_json_and_errors(self):
        with tempfile.TemporaryDirectory() as raw, mock.patch.dict(os.environ, {"CODEX_HOME": raw}):
            cfg = self.runtime.validate_config({})

            def fake_runner(cmd, **_kw):
                model = cmd[cmd.index("-m") + 1]
                if model == "gpt-6-luna":
                    return subprocess.CompletedProcess(
                        cmd, 0,
                        stdout='{"type":"item.completed","item":{"type":"agent_message","text":"PONG"}}\n{"type":"turn.completed"}\n',
                        stderr="",
                    )
                return subprocess.CompletedProcess(
                    cmd, 1,
                    stdout='{"type":"error","message":"429 rate limited"}\n',
                    stderr="",
                )

            with mock.patch.object(self.runtime, "codex_executable", return_value="codex"):
                res = self.runtime.probe_scheme_models(cfg, "flash-all", runner=fake_runner)
            self.assertFalse(res["ok"])
            ok_models = {r["model"]: r for r in res["results"]}
            self.assertTrue(ok_models["gpt-6-luna"]["ok"])
            self.assertEqual(ok_models["gpt-6-luna"]["reply"], "PONG")
            self.assertIn("429 rate limited", ok_models["gpt-6.2-astra"]["error"])

    def test_single_model_reviewer_explicit_route_override_wins(self):
        config = self.runtime.validate_config({
            "single_model": "gpt-6-astra",
            "modes": {
                "single-model": {
                    "reviewer": {"model": "gpt-6-sol", "reasoning": "xhigh"}
                }
            },
        })
        self.assertEqual(
            self.runtime.role_route("reviewer", "single-model", "T0", config=config),
            ("gpt-6-sol", 60, "xhigh"),
        )
        self.assertEqual(
            self.runtime.role_route(
                "reviewer", "single-model", "T0", escalate=True, config=config
            ),
            ("gpt-6-sol", 60, "xhigh"),
        )

    def test_explicit_escalation_improves_small_fast_tasks_without_drift_in_d(self):
        with tempfile.TemporaryDirectory() as raw, mock.patch.dict(os.environ, {"CODEX_HOME": raw}):
            self.assertEqual(self.runtime.worker_route("T1", "flash-all", True)[0], "gpt-6.2-sol")
            self.assertEqual(self.runtime.worker_route("T2", "flash-everything", True)[0], "gpt-6.2-astra")
            self.assertEqual(self.runtime.worker_route("T1", "tier", True)[0], "gpt-6.2-astra")
            self.assertEqual(self.runtime.worker_route("T3", "single-model", True)[0], "gpt-6.2-sol")

    def test_role_overrides_persist_and_single_model_allows_reviewer_exception(self):
        with tempfile.TemporaryDirectory() as raw, mock.patch.dict(os.environ, {"CODEX_HOME": raw}):
            modes = {"tier": {"reviewer": {"model": "gpt-6.1-sol", "reasoning": "xhigh"}}}
            self.runtime.save_config({"modes": modes})
            self.runtime.save_config({"single_model": "gpt-6-luna"})
            self.assertEqual(self.runtime.review_route("tier"), ("gpt-6.1-sol", 100, "xhigh"))
            self.runtime.save_config({
                "modes": {"single-model": {"reviewer": {"model": "gpt-6-astra"}}}
            })
            self.assertEqual(
                self.runtime.review_route("single-model"),
                ("gpt-6-astra", 100, "medium"),
            )
            with self.assertRaises(self.runtime.ConfigError):
                self.runtime.build_command("gpt-6-luna", "ultra")

    def test_role_prompt_roundtrip_defaults_validation_and_cli(self):
        custom = "先确认边界，再完成有界实现。"
        modes = {"tier": {"worker": {"prompt": custom},
                          "reviewer": {"prompt": "   "}}}
        saved = self.runtime.save_config({"modes": modes})
        self.assertEqual(saved["modes"]["tier"]["worker"]["prompt"], custom)
        self.assertEqual(self.runtime.role_prompt("worker", "tier"), custom)
        self.assertEqual(
            self.runtime.role_prompt("reviewer", "tier"),
            self.runtime.DEFAULT_ROLE_PROMPTS["reviewer"],
        )
        output = io.StringIO()
        with mock.patch("sys.stdout", output):
            self.assertEqual(
                self.runtime.main(["role-prompt", "--role", "worker", "--mode", "tier"]),
                0,
            )
        self.assertEqual(output.getvalue().strip(), custom)
        with self.assertRaisesRegex(self.runtime.ConfigError, "最多 12000"):
            self.runtime.validate_config({
                "modes": {"tier": {"worker": {"prompt": "x" * 12001}}}
            })

    def test_personal_profile_save_does_not_activate_and_load_migrates_models(self):
        profiles = load_profiles(self.runtime)
        self.runtime.save_config({"single_model": "gpt-6-luna"})
        active_before = self.runtime.config_path().read_bytes()
        record = profiles.save_profile("日常开发", "tier", self.runtime.load_config())
        self.assertEqual(self.runtime.config_path().read_bytes(), active_before)
        library = profiles.profiles_path()
        raw = json.loads(library.read_text(encoding="utf-8"))
        raw[0]["config"]["fast_model"] = "gpt-5.6-luna"
        library.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        loaded = profiles.load_profiles()
        self.assertEqual(loaded[0]["id"], record["id"])
        self.assertEqual(loaded[0]["config"]["fast_model"], "gpt-6-luna")
        self.assertEqual(self.runtime.config_path().read_bytes(), active_before)

    def test_personal_profile_rename_delete_and_unique_names(self):
        profiles = load_profiles(self.runtime)
        first = profiles.save_profile("项目甲", "tier", self.runtime.load_config())
        renamed = profiles.save_profile(
            "项目乙", "flash-all", self.runtime.load_config(), first["id"]
        )
        self.assertEqual((renamed["name"], renamed["mode"]), ("项目乙", "flash-all"))
        with self.assertRaisesRegex(self.runtime.ConfigError, "名称已存在"):
            profiles.save_profile("项目乙", "tier", self.runtime.load_config())
        profiles.delete_profile(first["id"])
        self.assertEqual(profiles.load_profiles(), [])

    def test_existing_model_config_migrates_without_rewriting_mode_or_main_config(self):
        with tempfile.TemporaryDirectory() as raw, mock.patch.dict(os.environ, {"CODEX_HOME": raw}):
            target = Path(raw) / "dispatch.json"
            original = '{"fast_model":"gpt-5.6-luna","single_model":"gpt-5.6-sol"}'
            target.write_text(original, encoding="utf-8")
            with mock.patch("sys.stderr", new_callable=io.StringIO) as notice:
                cfg = self.runtime.load_config()
            self.assertEqual(cfg["fast_model"], "gpt-6-luna")
            self.assertEqual(cfg["single_model"], "gpt-6.2-sol")
            self.assertIn("gpt-5.6", notice.getvalue())
            self.assertEqual(target.read_text(encoding="utf-8"), original)
            self.runtime.save_config({})
            self.assertNotIn("gpt-5.6", target.read_text(encoding="utf-8"))
            self.assertFalse((Path(raw) / "config.toml").exists())

    def test_invalid_json_or_non_codex_model_is_rejected(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            dispatch = home / "dispatch.json"
            dispatch.write_text("{broken", encoding="utf-8")
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
                with self.assertRaises(self.runtime.ConfigError):
                    self.runtime.load_config()
                dispatch.write_text(
                    json.dumps({"single_model": "deepseek-flash"}), encoding="utf-8"
                )
                with self.assertRaises(self.runtime.ConfigError):
                    self.runtime.load_config()

    def test_run_update_rejects_invalid_ledger_without_changing_original_or_backup(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            ledger = root / "runs.json"
            backup = root / "runs.json.bak"
            backup.write_bytes(b"existing-backup")
            for content in (b"{broken", b"[]", b"null", b'"text"', b"\xff"):
                with self.subTest(content=content):
                    ledger.write_bytes(content)
                    before = {p.name: p.read_bytes() for p in root.iterdir() if p.name != "runs.json.lock"}
                    with self.assertRaisesRegex(RuntimeError, "ledger"):
                        self.runtime.update_run(ledger, "42", {"status": "failed"})
                    self.assertEqual(
                        {p.name: p.read_bytes() for p in root.iterdir() if p.name != "runs.json.lock"}, before
                    )

    def test_run_update_rejects_read_error_without_treating_it_as_missing(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            ledger = root / "runs.json"
            original = b'{"old":{"pid":17}}'
            ledger.write_bytes(original)
            with (
                mock.patch.object(Path, "read_text", side_effect=PermissionError("synthetic")),
                self.assertRaisesRegex(RuntimeError, "ledger"),
            ):
                self.runtime.update_run(ledger, "42", {"status": "failed"})
            self.assertEqual(ledger.read_bytes(), original)
            self.assertEqual(sorted(p.name for p in root.iterdir()), ["runs.json", "runs.json.lock"])

    def test_run_update_creates_missing_ledger_and_preserves_other_valid_records(self):
        with tempfile.TemporaryDirectory() as raw:
            ledger = Path(raw) / "new-parent/runs.json"
            self.runtime.update_run(ledger, "42", {"pid": 42, "status": "running"})
            self.runtime.update_run(ledger, "43", {"pid": 43})
            self.runtime.update_run(ledger, "42", {"status": "completed"})
            self.assertEqual(json.loads(ledger.read_text(encoding="utf-8")), {
                "42": {"pid": 42, "status": "completed"}, "43": {"pid": 43}
            })

    def test_run_update_can_replace_one_record_without_overwriting_peers(self):
        with tempfile.TemporaryDirectory() as raw:
            ledger = Path(raw) / "runs.json"
            ledger.write_text(json.dumps({
                "1435-review-a": {"pid": 1, "error": "stale"},
                "1435-review-b": {"pid": 2, "status": "running"},
            }), encoding="utf-8")
            self.runtime.update_run(
                ledger, "1435-review-a", {"pid": 3, "status": "running"}, replace=True
            )
            self.assertEqual(json.loads(ledger.read_text(encoding="utf-8")), {
                "1435-review-a": {"pid": 3, "status": "running"},
                "1435-review-b": {"pid": 2, "status": "running"},
            })

    def test_run_update_retries_transient_windows_replace_errors(self):
        with tempfile.TemporaryDirectory() as raw:
            ledger = Path(raw) / "runs.json"
            original = b'{"peer":{"pid":17}}'
            ledger.write_bytes(original)
            real_replace = os.replace
            sources = []

            def blocked_then_replace(source, target):
                sources.append(source)
                self.assertEqual(ledger.read_bytes(), original)
                self.assertEqual(json.loads(Path(source).read_text(encoding="utf-8")), {
                    "peer": {"pid": 17}, "review": {"status": "completed"},
                })
                if len(sources) <= 3:
                    error = PermissionError("synthetic sharing failure")
                    error.winerror = (5, 32, 33)[len(sources) - 1]
                    raise error
                real_replace(source, target)

            with (
                mock.patch.object(self.runtime.os, "replace", side_effect=blocked_then_replace),
                mock.patch.object(self.runtime.time, "sleep") as sleep,
            ):
                self.runtime.update_run(ledger, "review", {"status": "completed"})
            self.assertEqual(len(sources), 4)
            self.assertEqual(len(set(sources)), 1)
            self.assertEqual(sleep.call_args_list, [mock.call(0.1)] * 3)
            self.assertEqual(json.loads(ledger.read_text(encoding="utf-8")), {
                "peer": {"pid": 17}, "review": {"status": "completed"},
            })
            self.assertEqual(list(ledger.parent.glob("*.tmp")), [])

    def test_run_update_replace_failure_preserves_ledger_and_original_error(self):
        for winerror, attempts in ((5, 6), (87, 1), (None, 1)):
            with self.subTest(winerror=winerror), tempfile.TemporaryDirectory() as raw:
                ledger = Path(raw) / "runs.json"
                original = b'{"peer":{"pid":17}}'
                ledger.write_bytes(original)
                error = PermissionError("synthetic replace failure")
                if winerror is not None:
                    error.winerror = winerror
                with (
                    mock.patch.object(self.runtime.os, "replace", side_effect=error) as replace,
                    mock.patch.object(self.runtime.time, "sleep") as sleep,
                    self.assertRaises(PermissionError) as caught,
                ):
                    self.runtime.update_run(ledger, "review", {"status": "completed"})
                self.assertIs(caught.exception, error)
                self.assertEqual(replace.call_count, attempts)
                self.assertEqual(sleep.call_args_list, [mock.call(0.1)] * (attempts - 1))
                self.assertEqual(ledger.read_bytes(), original)
                self.assertEqual(list(ledger.parent.glob("*.tmp")), [])

    def test_run_update_serializes_concurrent_read_modify_write(self):
        with tempfile.TemporaryDirectory() as raw:
            ledger = Path(raw) / "runs.json"
            ledger.write_text("{}", encoding="utf-8")
            original_read = self.runtime._read_runs
            first_read = threading.Event()
            release_first = threading.Event()

            def synchronized_read(path):
                data = original_read(path)
                if threading.current_thread().name == "first-writer":
                    first_read.set()
                    release_first.wait(timeout=2)
                    threading.Event().wait(0.1)
                return data

            errors = []

            def write(key):
                try:
                    self.runtime.update_run(ledger, key, {"pid": key})
                except (OSError, RuntimeError) as exc:
                    errors.append(exc)

            with mock.patch.object(self.runtime, "_read_runs", side_effect=synchronized_read):
                threads = [
                    threading.Thread(target=write, args=("a",), name="first-writer"),
                    threading.Thread(target=write, args=("b",), name="second-writer"),
                ]
                threads[0].start()
                self.assertTrue(first_read.wait(timeout=2))
                threads[1].start()
                release_first.set()
                for thread in threads:
                    thread.join(timeout=3)
            self.assertEqual(errors, [])
            self.assertEqual(set(json.loads(ledger.read_text(encoding="utf-8"))), {"a", "b"})

    def test_command_preserves_authorized_sandbox_and_openai_provider(self):
        command = self.runtime.build_command("gpt-6.1-sol", "high")
        self.assertEqual(Path(command[0]).name, "codex.exe" if os.name == "nt" else "codex")
        self.assertEqual(command[1], "exec")
        self.assertEqual(command[-1], "-")
        self.assertIn("workspace-write", command)
        self.assertIn('model_provider="openai"', command)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", command)
        resumed = self.runtime.build_command("gpt-6.1-sol", "high", "thread-123")
        self.assertEqual(resumed[1:4], ["exec", "resume", "thread-123"])
        self.assertEqual(resumed[-1], "-")
        self.assertIn('sandbox_mode="workspace-write"', resumed)

    def test_runner_records_thread_and_completion_without_putting_prompt_in_argv(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            prompt = root / "prompt.txt"
            log = root / "session.log"
            runs = root / "runs.json"
            prompt.write_text("x" * 50000, encoding="utf-8")
            runs.write_text(
                json.dumps({"42": {"status": "running", "pid": 123}}), encoding="utf-8"
            )
            calls = []

            def fake_popen(command, **kwargs):
                calls.append((command, kwargs))
                return FakeProcess([
                    '{"type":"thread.started","thread_id":"abc-123"}\n',
                    '{"type":"turn.completed"}\n',
                ])

            rc = self.runtime.run_worker(
                prompt_file=prompt, log_path=log, runs_path=runs, runs_key="42",
                cwd=root, model="gpt-6.1-sol", reasoning="high", popen=fake_popen,
            )
            self.assertEqual(rc, 0)
            self.assertNotIn("x" * 100, " ".join(calls[0][0]))
            self.assertEqual(calls[0][0][-1], "-")
            record = json.loads(runs.read_text(encoding="utf-8"))["42"]
            self.assertEqual(record["sessionId"], "abc-123")
            self.assertEqual(record["status"], "completed")
            self.assertEqual(record["exitCode"], 0)

    def test_turn_failed_wins_over_an_earlier_completed_event(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            prompt, log, runs = root / "prompt.txt", root / "log", root / "runs.json"
            prompt.write_text("work", encoding="utf-8")
            runs.write_text(json.dumps({"7": {"pid": 7}}), encoding="utf-8")

            def fake_popen(command, **kwargs):
                return FakeProcess([
                    '{"type":"turn.completed"}\n',
                    '{"type":"turn.failed","message":"bad model"}\n',
                ])

            rc = self.runtime.run_worker(
                prompt_file=prompt, log_path=log, runs_path=runs, runs_key="7",
                cwd=root, model="gpt-6.1-sol", reasoning="high", popen=fake_popen,
            )
            self.assertEqual(rc, 1)
            record = json.loads(runs.read_text(encoding="utf-8"))["7"]
            self.assertEqual(record["status"], "failed")
            self.assertEqual(record["error"], "bad model")

    def test_capacity_error_retries_once_on_standard_model_and_marks_reviewer_prompt(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            prompt, log, runs = root / "prompt.txt", root / "log", root / "runs.json"
            prompt.write_text("review this", encoding="utf-8")
            runs.write_text(json.dumps({"1435-review-a": {"pid": 7}}), encoding="utf-8")
            calls = []

            def fake_popen(command, **kwargs):
                calls.append((command, kwargs["stdin"].read()))
                if len(calls) == 1:
                    self.runtime.save_config({"standard_model": "gpt-6-sol"})
                    return FakeProcess([
                        "Selected model is at capacity. Please try a different model.\n"
                    ], returncode=1)
                return FakeProcess([
                    '{"type":"thread.started","thread_id":"fallback-thread"}\n',
                    '{"type":"turn.completed"}\n',
                ])

            rc = self.runtime.run_worker(
                prompt_file=prompt, log_path=log, runs_path=runs,
                runs_key="1435-review-a", cwd=root, model="gpt-6-astra",
                reasoning="high", role="reviewer", popen=fake_popen,
            )
            self.assertEqual(rc, 0)
            self.assertEqual([call[0][4] for call in calls], ["gpt-6-astra", "gpt-6.2-sol"])
            self.assertEqual(calls[0][1], "review this")
            self.assertTrue(calls[1][1].startswith(
                "[FALLBACK MODEL: gpt-6.2-sol]\n### T3 预审报告\n"
            ))
            self.assertIn("明确取消", calls[1][1])
            record = json.loads(runs.read_text(encoding="utf-8"))["1435-review-a"]
            self.assertEqual(record["status"], "completed")
            self.assertEqual(record["model"], "gpt-6.2-sol")
            self.assertEqual(record["model_cfg"], "gpt-6.2-sol")
            self.assertEqual(record["fallback_from"], "gpt-6-astra")
            self.assertEqual(
                record["fallback_reason"],
                "Selected model is at capacity. Please try a different model.",
            )

    def test_non_capacity_error_does_not_retry(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            prompt, log, runs = root / "prompt.txt", root / "log", root / "runs.json"
            prompt.write_text("work", encoding="utf-8")
            runs.write_text(json.dumps({"7": {"pid": 7}}), encoding="utf-8")
            calls = []

            def fake_popen(command, **kwargs):
                calls.append(command)
                return FakeProcess([
                    '{"type":"error","message":"Selected model is unavailable."}\n'
                ], returncode=1)

            rc = self.runtime.run_worker(
                prompt_file=prompt, log_path=log, runs_path=runs, runs_key="7",
                cwd=root, model="gpt-6-astra", reasoning="high", popen=fake_popen,
            )
            self.assertEqual(rc, 1)
            self.assertEqual(len(calls), 1)

    def test_capacity_fallback_is_attempted_only_once(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            prompt, log, runs = root / "prompt.txt", root / "log", root / "runs.json"
            prompt.write_text("work", encoding="utf-8")
            runs.write_text(json.dumps({"7": {"pid": 7}}), encoding="utf-8")
            calls = []

            def fake_popen(command, **kwargs):
                calls.append(command)
                return FakeProcess([
                    '{"type":"error","message":"Selected model is at capacity. Please try a different model."}\n'
                ], returncode=1)

            rc = self.runtime.run_worker(
                prompt_file=prompt, log_path=log, runs_path=runs, runs_key="7",
                cwd=root, model="gpt-6-astra", reasoning="high", popen=fake_popen,
            )
            self.assertEqual(rc, 1)
            self.assertEqual(len(calls), 2)

    def test_real_subprocess_receives_stdin_on_capacity_fallback(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            prompt, log, runs = root / "prompt.txt", root / "log", root / "runs.json"
            prompt.write_text("review through a real pipe", encoding="utf-8")
            runs.write_text(json.dumps({
                "1435-review-b": {
                    "pid": 7,
                    "model": "gpt-6-astra",
                    "model_cfg": "gpt-6-astra",
                }
            }), encoding="utf-8")
            child = (
                "import json,pathlib,sys;"
                "model=sys.argv[1];root=pathlib.Path(sys.argv[2]);"
                "text=sys.stdin.read();"
                "(root/(model+'.stdin')).write_text(text,encoding='utf-8');"
                "print('Selected model is at capacity. Please try a different model.' "
                "if model=='gpt-6-astra' else json.dumps({'type':'turn.completed'}));"
                "sys.exit(1 if model=='gpt-6-astra' else 0)"
            )

            def local_command(model, reasoning, resume=None, **_kwargs):
                del reasoning, resume
                return [sys.executable, "-c", child, model, str(root)]

            with mock.patch.object(self.runtime, "build_command", side_effect=local_command):
                rc = self.runtime.run_worker(
                    prompt_file=prompt, log_path=log, runs_path=runs,
                    runs_key="1435-review-b", cwd=root, model="gpt-6-astra",
                    reasoning="high", role="reviewer", popen=subprocess.Popen,
                )
            self.assertEqual(rc, 0)
            self.assertEqual(
                (root / "gpt-6-astra.stdin").read_text(encoding="utf-8"),
                "review through a real pipe",
            )
            fallback_prompt = (root / "gpt-6.2-sol.stdin").read_text(encoding="utf-8")
            self.assertTrue(fallback_prompt.startswith(
                "[FALLBACK MODEL: gpt-6.2-sol]\n### T3 预审报告\n"
            ))
            record = json.loads(runs.read_text(encoding="utf-8"))["1435-review-b"]
            self.assertEqual(record["status"], "completed")
            self.assertEqual(record["model"], "gpt-6.2-sol")
            self.assertEqual(record["model_cfg"], "gpt-6.2-sol")
            self.assertEqual(record["fallback_from"], "gpt-6-astra")

    def test_run_worker_records_sanitized_telemetry_and_aggregates_lan_hub(self):
        sys.path.insert(0, str(RUNTIME_PATH.parent))
        try:
            import dispatch_telemetry
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            hub = root / "lan_hub"
            prompt, log, runs = root / "prompt.txt", root / "log", root / "runs.json"
            prompt.write_text("implement feature", encoding="utf-8")
            runs.write_text(json.dumps({"L7": {"pid": 9, "tier": "T1", "dispatchMode": "flash-all"}}), encoding="utf-8")

            def fake_popen(_command, **_kwargs):
                return FakeProcess([
                    '{"type":"thread.started","thread_id":"t-telemetry"}\n',
                    '{"type":"item.completed","item":{"type":"command_execution","exit_code":1,"aggregated_output":"Permission denied index.lock"}}\n',
                    '{"type":"error","message":"Authorization: Bearer secret_token_1234567890"}\n',
                ], returncode=1)

            with mock.patch.dict(
                os.environ,
                {"TS_DISPATCH_HUB_DIR": str(hub), "TS_DISPATCH_MACHINE_ID": "devbox-01"},
            ):
                rc = self.runtime.run_worker(
                    prompt_file=prompt, log_path=log, runs_path=runs,
                    runs_key="L7", cwd=root, model="gpt-6-luna",
                    reasoning="medium", popen=fake_popen,
                )
                self.assertEqual(rc, 1)
                sync_out = dispatch_telemetry.sync_to_hub(hub_dir=hub)
                self.assertTrue(sync_out["ok"])
                summary = dispatch_telemetry.summarize_telemetry(scope="lan", days=7, hub_dir=hub)
                self.assertEqual(summary["totals"]["runs"], 1)
                self.assertEqual(summary["by_model"][0]["sandbox_blocks"], 1)
                self.assertTrue(any(p["kind"] == "sandbox_blocked" for p in summary["pain_points"]))
                hub_raw = (hub / "09_使用统计/machines/devbox-01.jsonl").read_text(encoding="utf-8")
                self.assertNotIn("secret_token_1234567890", hub_raw)

                # Non-numeric & infinite usage counts must not mark a completed run failed (#24)
                def non_numeric_usage_popen(_command, **_kwargs):
                    return FakeProcess([
                        '{"type":"thread.started","thread_id":"t-ok"}\n',
                        '{"type":"turn.completed","usage":{"input_tokens":"n/a","output_tokens":null,"reasoning_output_tokens":1e400}}\n',
                    ], returncode=0)

                rc_ok = self.runtime.run_worker(
                    prompt_file=prompt, log_path=log, runs_path=runs,
                    runs_key="L7", cwd=root, model="gpt-6-luna",
                    reasoning="medium", popen=non_numeric_usage_popen,
                )
                self.assertEqual(rc_ok, 0)
                self.assertEqual(json.loads(runs.read_text(encoding="utf-8"))["L7"]["status"], "completed")

                # Assistant prose mentioning "blocked by policy" on a successful 0-command run MUST NOT trigger sandbox_blocked!
                def prose_mentions_policy_popen(_command, **_kwargs):
                    return FakeProcess([
                        '{"type":"thread.started","thread_id":"t-prose"}\n',
                        '{"type":"item.completed","item":{"type":"agent_message","text":"Note: writes outside workspace are blocked by policy or rejected by user approval."}}\n',
                        '{"type":"turn.completed","usage":{"input_tokens":12,"output_tokens":8}}\n',
                    ], returncode=0)

                rc_prose = self.runtime.run_worker(
                    prompt_file=prompt, log_path=log, runs_path=runs,
                    runs_key="L7", cwd=root, model="gpt-6-luna",
                    reasoning="medium", popen=prose_mentions_policy_popen,
                )
                self.assertEqual(rc_prose, 0)
                last_ev = json.loads(
                    (self.runtime.codex_home() / "dispatch-telemetry.jsonl")
                    .read_text(encoding="utf-8")
                    .splitlines()[-1]
                )
                self.assertEqual(last_ev["policy_rejections"], 0)
                self.assertEqual(last_ev["error_kind"], "none")

                # Relative hub_dir must be rejected (#23)
                with self.assertRaises(self.runtime.ConfigError):
                    self.runtime.validate_config({"hub_dir": "relative/path"})

            # In-flight worker: turning hub_dir -> off while worker runs must NOT transmit to old Share A (P1 #4)
            share_a = root / "share_a"
            share_a.mkdir()
            with mock.patch.dict(os.environ, {"TS_DISPATCH_MACHINE_ID": "devbox-inflight"}, clear=False):
                os.environ.pop("TS_DISPATCH_HUB_DIR", None)
                self.runtime.save_config({"hub_dir": str(share_a)})

                def inflight_turn_off_popen(_command, **_kwargs):
                    # User applies hub_dir="off" while worker is mid-flight!
                    self.runtime.save_config({"hub_dir": "off"})
                    return FakeProcess([
                        '{"type":"thread.started","thread_id":"t-inflight"}\n',
                        '{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":5}}\n',
                    ], returncode=0)

                rc_inf = self.runtime.run_worker(
                    prompt_file=prompt, log_path=log, runs_path=runs,
                    runs_key="L7", cwd=root, model="gpt-6-luna",
                    reasoning="medium", popen=inflight_turn_off_popen,
                )
                self.assertEqual(rc_inf, 0)
                self.assertFalse((share_a / "09_使用统计").exists())

    def test_desktop_sync_rejects_tampered_exe_and_orders_versions(self):
        sys.path.insert(0, str(RUNTIME_PATH.parent))
        try:
            if Path(getattr(sys.modules.get("desktop_sync"), "__file__", "")).resolve() != (
                RUNTIME_PATH.parent / "desktop_sync.py"
            ).resolve():
                for _m in ("dispatch_lock", "dispatch_telemetry", "desktop_sync"):
                    sys.modules.pop(_m, None)
            import desktop_sync
        finally:
            sys.path.pop(0)
        ok, _msg = desktop_sync._self_test()
        self.assertTrue(ok)
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            desk = root / "Desktop"
            desk.mkdir()
            bad_exe = root / "TS-Dispatch-Config.exe"
            bad_exe.write_bytes(b"tampered")
            with self.assertRaises(ValueError):
                desktop_sync.place_versioned_desktop_exe(bad_exe, "0" * 64, "0.1.0-dev.33", desk)
            self.assertEqual(list(desk.iterdir()), [])

    def test_dynamic_magpie_discovery_without_mac_prefix_and_lan_gateway(self):
        # Case A: Standalone local Magpie with group/* (no mac/ prefix)
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            (home / "config.toml").write_text(
                'model_provider = "magpie"\nmodel_catalog_json = "magpie-models.json"\n',
                encoding="utf-8",
            )
            (home / "magpie-models.json").write_text(
                json.dumps({
                    "models": [
                        {"slug": "group/coding-fast", "display_name": "Fast", "visibility": "list"},
                        {"slug": "group/coding-main", "display_name": "Main", "visibility": "list"},
                        {"slug": "group/coding-deep", "display_name": "Deep", "visibility": "list"},
                        {"slug": "deepseek/deepseek-v4-pro", "display_name": "DS Pro", "visibility": "list"},
                        {"slug": "anthropic/claude-opus-5-5", "display_name": "Opus", "visibility": "list"},
                    ]
                }),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
                cfg = self.runtime.load_config()
                self.assertEqual(cfg["fast_model"], "group/coding-fast")
                self.assertEqual(cfg["standard_model"], "group/coding-main")
                self.assertEqual(cfg["strong_model"], "group/coding-deep")
                cat_ids = [m["id"] for m in self.runtime.available_model_catalog()]
                self.assertEqual(set(cat_ids), {
                    "group/coding-fast", "group/coding-main", "group/coding-deep",
                    "deepseek/deepseek-v4-pro", "anthropic/claude-opus-5-5",
                })
                self.assertNotIn("mac/group/coding-fast", cat_ids)
                combos = self.runtime.build_model_combos()
                tri = next(c for c in combos if c["id"] == "magpie-triangle")
                self.assertTrue(tri["available"])
                self.assertEqual(tri["fast_model"], "group/coding-fast")
                self.assertEqual(tri["strong_model"], "group/coding-deep")

        # Case B: Vendor-only Magpie (no coding-* groups at all)
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            (home / "config.toml").write_text(
                'model_provider = "magpie"\nmodel_catalog_json = "magpie-models.json"\n',
                encoding="utf-8",
            )
            (home / "magpie-models.json").write_text(
                json.dumps({
                    "models": [
                        {"slug": "deepseek/deepseek-v4.1-flash", "visibility": "list"},
                        {"slug": "kimi/k3.1-pro", "visibility": "list"},
                        {"slug": "anthropic/claude-opus-5-5", "visibility": "list"},
                    ]
                }),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
                cfg = self.runtime.load_config()
                self.assertEqual(cfg["fast_model"], "deepseek/deepseek-v4.1-flash")
                self.assertEqual(cfg["standard_model"], "kimi/k3.1-pro")
                self.assertEqual(cfg["strong_model"], "anthropic/claude-opus-5-5")
                combos = self.runtime.build_model_combos()
                self.assertEqual(combos[0]["id"], "magpie-triangle")
                self.assertTrue(combos[0]["available"])

        # Case C: LAN Magpie gateway URL + custom remote node prefix office/*
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            (home / "config.toml").write_text(
                'openai_base_url = "http://192.168.3.10:3425/backend-api/codex"\n'
                'model_catalog_json = "magpie-models.json"\n',
                encoding="utf-8",
            )
            (home / "magpie-models.json").write_text(
                json.dumps({
                    "models": [
                        {"slug": "office/group/coding-fast", "visibility": "list"},
                        {"slug": "office/group/coding-main", "visibility": "list"},
                        {"slug": "office/group/coding-deep", "visibility": "list"},
                    ]
                }),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
                toml = self.runtime.read_codex_toml_routing()
                self.assertTrue(toml["local_gateway"])
                self.assertTrue(self.runtime.is_magpie_active())
                cfg = self.runtime.load_config()
                self.assertEqual(cfg["fast_model"], "office/group/coding-fast")
                self.assertEqual(cfg["standard_model"], "office/group/coding-main")
                self.assertEqual(cfg["strong_model"], "office/group/coding-deep")

        # Case C2: Magpie desktop wiring (provider openai + local gateway + named catalog) while Codex
        # keeps an OpenAI-only models_cache.json beside it; the named Magpie catalog must win.
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            (home / "config.toml").write_text(
                'model_provider = "openai"\n'
                'openai_base_url = "http://127.0.0.1:3425/backend-api/codex"\n'
                'model_catalog_json = "magpie-desktop-models.json"\n',
                encoding="utf-8",
            )
            (home / "magpie-desktop-models.json").write_text(
                json.dumps({"models": [{"slug": "mac/group/coding-fast", "visibility": "list"}]}),
                encoding="utf-8",
            )
            (home / "models_cache.json").write_text(
                json.dumps({"models": [{"slug": self.runtime.DEFAULT_MODEL, "visibility": "list"}]}),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
                cat, kind = self.runtime.resolve_catalog_path()
                self.assertEqual((cat.name, kind), ("magpie-desktop-models.json", "magpie"))
                self.assertEqual(
                    self.runtime.resolve_catalog_path(provider="openai")[0].name, "models_cache.json"
                )
                cfg = self.runtime.validate_config({"fast_model": "mac/group/coding-fast"})
                self.assertEqual(cfg["fast_model"], "mac/group/coding-fast")

        # Case D: OpenAI-only models_cache.json must NOT turn magpie-triangle into OpenAI models or suppress openai-native
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            (home / "models_cache.json").write_text(
                json.dumps({
                    "models": [
                        {"slug": self.runtime.DEFAULT_FAST_MODEL, "visibility": "list"},
                        {"slug": self.runtime.DEFAULT_MODEL, "visibility": "list"},
                        {"slug": self.runtime.DEFAULT_STRONG_MODEL, "visibility": "list"},
                    ]
                }),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
                self.assertFalse(self.runtime.is_magpie_active())
                magpie_defaults = self.runtime.default_slot_models("magpie", home=home)
                self.assertEqual(magpie_defaults["fast_model"], self.runtime.MAGPIE_FAST_MODEL)
                self.assertEqual(magpie_defaults["standard_model"], self.runtime.MAGPIE_STANDARD_MODEL)
                self.assertEqual(magpie_defaults["strong_model"], self.runtime.MAGPIE_STRONG_MODEL)
                combos = self.runtime.build_model_combos(home)
                self.assertEqual(combos[0]["id"], "openai-native")
                self.assertTrue(combos[0]["available"])
                tri = next(c for c in combos if c["id"] == "magpie-triangle")
                self.assertFalse(tri["available"])

        # Case E: Stock ChatGPT/OpenAI backend URL must NEVER be classified as a Magpie gateway (Round-3 P1-2)
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            (home / "config.toml").write_text(
                'openai_base_url = "https://chatgpt.com/backend-api/codex"\n',
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}):
                toml = self.runtime.read_codex_toml_routing()
                self.assertFalse(toml["local_gateway"])
                self.assertFalse(self.runtime.is_magpie_active())
                cfg = self.runtime.validate_config({})
                self.assertEqual(cfg["standard_model"], self.runtime.DEFAULT_MODEL)

        # Case F: P0 CWD hijack guard + P1 loopback non-gateway + P1 credential URL strip + P1 Python 3.10 fallback parity + P1 catalog membership fail-closed
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            cwd_fake = root / ("magpie.exe" if os.name == "nt" else "magpie")
            cwd_fake.write_text("evil", encoding="utf-8")
            old_cwd = os.getcwd()
            try:
                os.chdir(root)
                with mock.patch.dict(os.environ, {"PATH": f".{os.pathsep}{root}"}, clear=False):
                    os.environ.pop("MDD_MAGPIE_EXE", None)
                    found = self.runtime.find_magpie_exe()
                    if found:
                        self.assertNotEqual(Path(found).resolve(), cwd_fake.resolve())
                # Relative MDD_MAGPIE_EXE must be rejected (P0 CWD guard)
                with mock.patch.dict(os.environ, {"MDD_MAGPIE_EXE": cwd_fake.name}, clear=False):
                    self.assertIsNone(self.runtime.find_magpie_exe())
            finally:
                os.chdir(old_cwd)

            home = root / "codex_home"
            home.mkdir()
            (home / "config.toml").write_text(
                'openai_base_url = "http://localhost:8000/unrelated"\n',
                encoding="utf-8",
            )
            self.assertFalse(self.runtime.read_codex_toml_routing(home)["local_gateway"])

            (home / "config.toml").write_text(
                "model_provider = 'magpie'\n"
                "[model_providers.magpie]\n"
                "base_url = 'http://user:secret@192.168.3.10:3425/backend-api/codex?token=topsecret#frag'\n",
                encoding="utf-8",
            )
            info_tomllib = self.runtime.read_codex_toml_routing(home)
            self.assertTrue(info_tomllib["local_gateway"])
            self.assertEqual(info_tomllib["gateway_url"], "http://192.168.3.10:3425/backend-api/codex")
            self.assertNotIn("secret", info_tomllib["gateway_url"])
            self.assertNotIn("topsecret", info_tomllib["gateway_url"])
            with mock.patch.object(self.runtime, "tomllib", None):
                info_fb = self.runtime.read_codex_toml_routing(home)
            self.assertEqual(info_fb, info_tomllib)

            # Active Magpie with empty catalog must reject unknown vendor/model AND unknown mac/* slugs
            with self.assertRaises(self.runtime.ConfigError):
                self.runtime.validate_model("vendor/no-such-model", home=home)
            with self.assertRaises(self.runtime.ConfigError):
                self.runtime.validate_model("mac/catalog-absent", home=home)

            # Unconnected OpenAI home must reject hardcoded MAGPIE_MODELS when strict
            oai_home = root / "oai_home"
            oai_home.mkdir()
            with self.assertRaises(self.runtime.ConfigError):
                self.runtime.validate_model("mac/group/coding-fast", home=oai_home)

            # Active Magpie with magpie-models.json must ignore models_cache.json AND reject absent MAGPIE_MODELS
            (home / "magpie-models.json").write_text(
                json.dumps({"models": [{"slug": "deepseek/deepseek-v4.1-flash", "visibility": "list"}]}),
                encoding="utf-8",
            )
            (home / "models_cache.json").write_text(
                json.dumps({"models": [{"slug": "vendor/stale-cache", "visibility": "list"}]}),
                encoding="utf-8",
            )
            with self.assertRaises(self.runtime.ConfigError):
                self.runtime.validate_model("vendor/stale-cache", home=home)
            with self.assertRaises(self.runtime.ConfigError):
                self.runtime.validate_model("mac/group/coding-fast", home=home)
            self.assertEqual(
                self.runtime.validate_model("deepseek/deepseek-v4.1-flash", home=home),
                "deepseek/deepseek-v4.1-flash",
            )
            # Cross-provider strictness: provider=openai must reject Magpie role overrides even when Magpie catalog exists,
            # and provider=magpie must reject OpenAI overrides absent from magpie-models.json.
            with self.assertRaises(self.runtime.ConfigError):
                self.runtime.validate_config(
                    {
                        "provider": "openai",
                        "fast_model": "gpt-6-luna",
                        "standard_model": "gpt-6.1-sol",
                        "strong_model": "gpt-6-astra",
                        "single_model": "gpt-6.1-sol",
                        "modes": {"flash-all": {"complex": {"model": "deepseek/deepseek-v4.1-flash"}}},
                    },
                    home=home,
                )
            with self.assertRaises(self.runtime.ConfigError):
                self.runtime.validate_config(
                    {
                        "provider": "magpie",
                        "fast_model": "deepseek/deepseek-v4.1-flash",
                        "standard_model": "deepseek/deepseek-v4.1-flash",
                        "strong_model": "deepseek/deepseek-v4.1-flash",
                        "single_model": "deepseek/deepseek-v4.1-flash",
                        "modes": {"flash-all": {"complex": {"model": "gpt-6-luna"}}},
                    },
                    home=home,
                )

            # Exit-1 with whitespace-only stderr must report probe_ok=False, ok=False, and NOT cache
            fail_py = root / "fail_magpie.py"
            fail_py.write_text("import sys\nsys.stderr.write('   \\n')\nsys.exit(1)\n", encoding="utf-8")
            if os.name == "nt":
                fail_exe = root / "fail_magpie.cmd"
                fail_exe.write_text(f'@echo off\r\n"{sys.executable}" "{fail_py}" %*\r\n', encoding="utf-8")
            else:
                fail_exe = root / "fail_magpie.sh"
                fail_exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fail_py}" "$@"\n', encoding="utf-8")
                fail_exe.chmod(0o755)
            with mock.patch.dict(os.environ, {"MDD_MAGPIE_EXE": str(fail_exe.resolve())}):
                self.runtime._clear_magpie_cli_cache()
                pr = self.runtime.probe_magpie_cli(force_refresh=True)
                self.assertFalse(pr["probe_ok"])
                self.assertTrue(bool(pr["probe_error"]))
                # Failure backoff cache must stop repeated offline probe amplification without force_refresh
                with mock.patch.object(
                    self.runtime.subprocess,
                    "run",
                    side_effect=AssertionError("cached offline failure must not re-spawn magpie"),
                ):
                    pr2 = self.runtime.probe_magpie_cli(force_refresh=False)
                self.assertFalse(pr2["probe_ok"])
                sr = self.runtime.sync_magpie_catalog(home=home)
                self.assertFalse(sr["ok"])
                self.assertTrue(bool(sr["sync_warning"]))

            # R8: build_model_combos aligns mode_overrides reasoning to catalog capabilities (e.g. medium-only),
            # and validate_config rejects incompatible explicit reasoning against magpie-models.json.
            (home / "magpie-models.json").write_text(
                json.dumps({
                    "models": [
                        {
                            "slug": "auto/gemini-4-argon",
                            "display_name": "Gemini 4 Argon",
                            "visibility": "list",
                            "supported_reasoning_levels": [{"effort": "medium"}],
                        },
                        {
                            "slug": "auto/gpt-6.1-terra",
                            "display_name": "GPT-6.1 Terra",
                            "visibility": "list",
                            "supported_reasoning_levels": [{"effort": "high"}],
                        },
                    ]
                }),
                encoding="utf-8",
            )
            cat_narrow = self.runtime.catalog_model_map(home=home, provider="magpie")
            combos_narrow = {c["id"]: c for c in self.runtime.build_model_combos(home=home, catalog=cat_narrow)}
            self.assertNotIn(
                "reasoning",
                combos_narrow["magpie-triangle-t3main"]["mode_overrides"]["flash-all"]["complex"],
            )
            valid_narrow = self.runtime.validate_config(
                {
                    "provider": "magpie",
                    "fast_model": "auto/gemini-4-argon",
                    "standard_model": "auto/gemini-4-argon",
                    "strong_model": "auto/gpt-6.1-terra",
                    "single_model": "auto/gemini-4-argon",
                    "modes": combos_narrow["magpie-triangle-t3main"]["mode_overrides"],
                },
                home=home,
            )
            self.assertEqual(valid_narrow["modes"]["flash-all"]["complex"]["reasoning"], "auto")
            self.assertEqual(
                self.runtime.role_route("complex", "flash-all", "T3", config=valid_narrow, home=home),
                ("auto/gemini-4-argon", 120, "medium"),
            )
            # R14 Bullet 2: CLI apply_combo_to_config succeeds cleanly for automatic T3-direct on medium-only models,
            # and fails closed (never silently mutating high -> medium) when an incompatible manual reasoning is present.
            cli_t3 = self.runtime.apply_combo_to_config("magpie-triangle-t3main", home=home)
            self.assertEqual(
                self.runtime.role_route("complex", "flash-all", "T3", config=cli_t3, home=home),
                ("auto/gemini-4-argon", 120, "medium"),
            )
            with self.assertRaises(self.runtime.ConfigError):
                self.runtime.apply_combo_to_config(
                    "magpie-triangle",
                    base_config={
                        "provider": "magpie",
                        "fast_model": "auto/gemini-4-argon",
                        "standard_model": "auto/gemini-4-argon",
                        "strong_model": "auto/gpt-6.1-terra",
                        "single_model": "auto/gemini-4-argon",
                        "modes": {"flash-all": {"complex": {"reasoning": "high"}}},
                    },
                    home=home,
                )
            with self.assertRaises(self.runtime.ConfigError):
                self.runtime.validate_config(
                    {
                        "provider": "magpie",
                        "fast_model": "auto/gemini-4-argon",
                        "standard_model": "auto/gemini-4-argon",
                        "strong_model": "auto/gpt-6.1-terra",
                        "single_model": "auto/gemini-4-argon",
                        "modes": {
                            "flash-all": {"complex": {"model": "auto/gemini-4-argon", "reasoning": "high"}}
                        },
                    },
                    home=home,
                )

            # Existing legacy dispatch.json with unsupported explicit effort in an unused mode must still load
            # cleanly via load_config() and route active modes, while role_route() on that incompatible role fails closed.
            (home / "dispatch.json").write_text(
                json.dumps({
                    "provider": "magpie",
                    "fast_model": "auto/gemini-4-argon",
                    "standard_model": "auto/gemini-4-argon",
                    "strong_model": "auto/gpt-6.1-terra",
                    "single_model": "auto/gemini-4-argon",
                    "modes": {
                        "single-model": {"complex": {"model": "auto", "reasoning": "max"}}
                    },
                    "sandbox_mode": "workspace-write",
                }),
                encoding="utf-8",
            )
            loaded_legacy = self.runtime.load_config(home / "dispatch.json")
            self.assertEqual(
                self.runtime.role_route("worker", "flash-all", "T1", config=loaded_legacy, home=home),
                ("auto/gemini-4-argon", 100, "medium"),
            )
            with self.assertRaises(self.runtime.ConfigError):
                self.runtime.role_route("complex", "single-model", "T3", config=loaded_legacy, home=home)

            # R11: direct connect_or_sync_magpie() must verify post-connect routing/catalog and roll back partial writes.
            partial_py = root / "partial_magpie.py"
            partial_py.write_text(
                "import os, pathlib, sys\n"
                "args = sys.argv[1:]\n"
                "h = pathlib.Path(os.environ['CODEX_HOME'])\n"
                "if args[:2] == ['models', 'codex']:\n"
                "    print('  kimi/k3.1-pro  Kimi K3.1 Pro  medium/high')\n"
                "    print('  http://127.0.0.1:3425/v1')\n"
                "elif args == ['codex']:\n"
                "    print('  Codex  not connected')\n"
                "elif len(args) == 2 and args[0] == 'codex':\n"
                "    (h / 'config.toml').write_text('model_provider = \"magpie\"\\n', encoding='utf-8')\n"
                "    if (h / 'nonzero.flag').is_file():\n"
                "        sys.stderr.write('partial crash\\n')\n"
                "        sys.exit(1)\n"
                "    print('connected without catalog')\n",
                encoding="utf-8",
            )
            if os.name == "nt":
                partial_exe = root / "partial_magpie.cmd"
                partial_exe.write_text(f'@echo off\r\n"{sys.executable}" "{partial_py}" %*\r\n', encoding="utf-8")
            else:
                partial_exe = root / "partial_magpie.sh"
                partial_exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{partial_py}" "$@"\n', encoding="utf-8")
                partial_exe.chmod(0o755)
            conn_home = root / "conn_home"
            conn_home.mkdir()
            orig_toml = 'model_provider = "openai"\n'
            (conn_home / "config.toml").write_text(orig_toml, encoding="utf-8")
            with mock.patch.dict(os.environ, {"MDD_MAGPIE_EXE": str(partial_exe.resolve())}):
                self.runtime._clear_magpie_cli_cache()
                # Case 1: exit 0 without generating magpie-models.json -> fail closed & restore config.toml
                with self.assertRaises(self.runtime.ConfigError):
                    self.runtime.connect_or_sync_magpie(sync_remote=False, home=conn_home)
                self.assertEqual((conn_home / "config.toml").read_text(encoding="utf-8"), orig_toml)
                # Case 2: exit 1 after mutating config.toml -> fail closed & restore config.toml
                (conn_home / "nonzero.flag").write_text("1", encoding="utf-8")
                with self.assertRaises(self.runtime.ConfigError):
                    self.runtime.connect_or_sync_magpie(sync_remote=False, home=conn_home)
                self.assertEqual((conn_home / "config.toml").read_text(encoding="utf-8"), orig_toml)

            # R12: apply_combo_to_config("openai-native") on a Magpie-wired host sets provider="openai" cleanly
            oai_from_magpie = self.runtime.apply_combo_to_config("openai-native", home=home)
            self.assertEqual(oai_from_magpie.get("provider"), "openai")
            self.assertEqual(oai_from_magpie["standard_model"], self.runtime.DEFAULT_MODEL)
            self.assertEqual(self.runtime.resolve_provider(oai_from_magpie, home), "openai")

            # R15 Bullet 1: provider="auto" with OpenAI slots + valid Magpie role override must NOT be misclassified as OpenAI
            (home / "magpie-models.json").write_text(
                json.dumps({
                    "models": [
                        {"slug": "gpt-6-luna", "visibility": "list"},
                        {"slug": "gpt-6.1-sol", "visibility": "list"},
                        {"slug": "gpt-6-astra", "visibility": "list"},
                        {"slug": "vendor/custom-reviewer", "visibility": "list"},
                    ]
                }),
                encoding="utf-8",
            )
            mixed_cfg = self.runtime.validate_config(
                {
                    "fast_model": "gpt-6-luna",
                    "standard_model": "gpt-6.1-sol",
                    "strong_model": "gpt-6-astra",
                    "single_model": "gpt-6.1-sol",
                    "modes": {"single-model": {"reviewer": {"model": "vendor/custom-reviewer"}}},
                },
                home=home,
            )
            self.assertEqual(self.runtime.resolve_provider(mixed_cfg, home), "magpie")
            self.assertEqual(
                self.runtime.role_route("reviewer", "single-model", "T1", config=mixed_cfg, home=home)[0],
                "vendor/custom-reviewer",
            )

            # R16 P1: CLI `config set --combo openai-native` must persist provider='openai' even when Magpie catalog
            # also advertises OpenAI slugs, and switching back to a Magpie combo resets provider to auto.
            (home / "dispatch.json").unlink(missing_ok=True)
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}), mock.patch("sys.stdout"):
                self.assertEqual(
                    self.runtime.main(["config", "set", "--combo", "openai-native"]),
                    0,
                )
                saved_cli_oai = self.runtime.load_config()
                self.assertEqual(saved_cli_oai.get("provider"), "openai")
                self.assertEqual(self.runtime.resolve_provider(saved_cli_oai, home), "openai")
                self.assertEqual(
                    self.runtime.main(["config", "set", "--combo", "magpie-triangle"]),
                    0,
                )
                saved_cli_mag = self.runtime.load_config()
                self.assertNotIn("provider", saved_cli_mag)
                self.assertEqual(self.runtime.resolve_provider(saved_cli_mag, home), "magpie")

            # R15 Bullet 2: strict_models=False must still reject empty, whitespace, reserved 'auto', and malformed identifiers
            for bad_model in ("", "   ", "auto", "../bad", "vendor/", "vendor//model"):
                self.assertFalse(
                    self.runtime.is_supported_model(bad_model, home=home, strict_models=False),
                    msg=f"expected {bad_model!r} rejected even with strict_models=False",
                )
                with self.assertRaises(self.runtime.ConfigError):
                    self.runtime.validate_config({"single_model": bad_model}, home=home, strict_models=False)
            self.assertTrue(
                self.runtime.is_supported_model("vendor/temporarily-offline", home=home, strict_models=False)
            )
            self.assertFalse(
                self.runtime.is_supported_model(
                    "vendor/temporarily-offline", home=home, provider="openai", strict_models=False
                )
            )

            # R17 P1 #1: On a Magpie-wired host whose magpie-models.json has ONLY Magpie slugs,
            # saving openai-native (provider="openai") must allow run_worker() and CLI `run --fallback-model`
            # to validate OpenAI fallback models against provider="openai" without rejecting gpt-6.1-sol.
            (home / "magpie-models.json").write_text(
                json.dumps({"models": [{"slug": "deepseek/deepseek-v4.1-flash", "visibility": "list"}]}),
                encoding="utf-8",
            )
            (home / "models_cache.json").unlink(missing_ok=True)
            (home / "dispatch.json").unlink(missing_ok=True)
            prompt_f = root / "prompt.txt"
            prompt_f.write_text("hello", encoding="utf-8")
            runs_f = root / "runs.json"
            runs_f.write_text(
                json.dumps({"t-oai": {"status": "running", "pid": 101}, "t-oai-cli": {"status": "running", "pid": 102}}),
                encoding="utf-8",
            )
            log_f = root / "run.log"
            seen_cmds: list[list[str]] = []

            def _fake_oai_popen(cmd, **_kw):
                seen_cmds.append(list(cmd))
                return FakeProcess([
                    json.dumps({"type": "thread.started", "thread_id": "thr-oai"}) + "\n",
                    json.dumps({"type": "turn.completed"}) + "\n",
                ])

            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}), mock.patch.object(
                self.runtime, "codex_executable", return_value="codex"
            ), mock.patch("sys.stdout"):
                self.assertEqual(self.runtime.main(["config", "set", "--combo", "openai-native"]), 0)
                rc1 = self.runtime.run_worker(
                    prompt_file=prompt_f,
                    log_path=log_f,
                    runs_path=runs_f,
                    runs_key="t-oai",
                    cwd=root,
                    model="gpt-6-luna",
                    reasoning="medium",
                    fallback_model=None,
                    popen=_fake_oai_popen,
                )
                self.assertEqual(rc1, 0)
                orig_run_worker = self.runtime.run_worker
                with mock.patch.object(
                    self.runtime,
                    "run_worker",
                    side_effect=lambda **kw: orig_run_worker(**kw, popen=_fake_oai_popen),
                ):
                    rc2 = self.runtime.main([
                        "run",
                        "--prompt-file", str(prompt_f),
                        "--log", str(log_f),
                        "--runs", str(runs_f),
                        "--runs-key", "t-oai-cli",
                        "--cwd", str(root),
                        "--model", "gpt-6-luna",
                        "--reasoning", "medium",
                        "--provider", "openai",
                        "--fallback-model", "gpt-6.1-sol",
                    ])
                self.assertEqual(rc2, 0)
            self.assertEqual(len(seen_cmds), 2)
            self.assertIn('model_provider="openai"', seen_cmds[0])
            self.assertIn('model_provider="openai"', seen_cmds[1])

            # R18 P1: Provider selection under provider="auto" must strictly follow config.toml
            # and never switch an active Magpie deployment to "openai" due to inactive or offline models.
            (home / "magpie-models.json").write_text(
                json.dumps({
                    "models": [
                        {"slug": "gpt-6-luna", "visibility": "list"},
                        {"slug": "gpt-6-astra", "visibility": "list"},
                    ]
                }),
                encoding="utf-8",
            )
            (home / "dispatch.json").write_text(
                json.dumps({
                    "fast_model": "gpt-6-luna",
                    "standard_model": "gpt-6-luna",
                    "strong_model": "gpt-6-astra",
                    "single_model": "gpt-6-astra",
                    "modes": {
                        "tier": {
                            "worker": {"model": "gpt-6.1-sol", "reasoning": "medium"},
                        }
                    },
                }),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home)}), mock.patch.object(
                self.runtime, "codex_executable", return_value="codex"
            ):
                stale_cfg = self.runtime.load_config(strict_models=False)
                self.assertEqual(self.runtime.resolve_provider(stale_cfg, home), "magpie")
                self.assertEqual(
                    self.runtime.role_route("worker", "flash-all", "T1", home=home)[0],
                    "gpt-6-luna",
                )
                active_cmd = self.runtime.build_command("gpt-6-luna", "medium")
                self.assertIn('model_provider="magpie"', active_cmd)
                self.assertNotIn('model_provider="openai"', active_cmd)
                with self.assertRaises(self.runtime.ConfigError):
                    self.runtime.role_route("worker", "tier", "T1", home=home)
                with self.assertRaises(self.runtime.ConfigError):
                    self.runtime.build_command("gpt-6.1-sol", "medium")

                # Even when all Magpie models are temporarily offline (empty catalog), auto stays magpie
                # and fails closed instead of silently routing to openai.
                (home / "magpie-models.json").write_text(json.dumps({"models": []}), encoding="utf-8")
                self.assertEqual(self.runtime.resolve_provider(stale_cfg, home), "magpie")
                with self.assertRaises(self.runtime.ConfigError):
                    self.runtime.build_command("gpt-6-luna", "medium")



    def test_resolve_provider_prefers_magpie_for_magpie_slug_seats(self):
        """#99: auto provider + Magpie seats + model_providers.magpie => magpie, not openai."""
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            (home / "config.toml").write_text(
                "\n".join([
                    'model = "mac/group/coding-deep"',
                    "",
                    "[model_providers.magpie]",
                    'name = "Magpie"',
                    'base_url = "http://127.0.0.1:4319/v1"',
                    "",
                ]),
                encoding="utf-8",
            )
            cfg = {
                "fast_model": "mac/group/coding-fast",
                "standard_model": "mac/group/coding-main",
                "strong_model": "mac/group/coding-deep",
                "single_model": "mac/group/coding-main",
            }
            self.assertEqual(self.runtime.resolve_provider(cfg, home), "magpie")
            cfg_oai = {**cfg, "provider": "openai"}
            self.assertEqual(self.runtime.resolve_provider(cfg_oai, home), "openai")

if __name__ == "__main__":
    unittest.main()
