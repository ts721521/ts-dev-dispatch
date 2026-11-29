from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"


def load_ui():
    names = (
        "codex_runtime",
        "config_profiles",
        "dispatch_mode",
        "dispatch_lock",
        "dispatch_telemetry",
        "desktop_sync",
    )
    missing = object()
    previous = {name: sys.modules.get(name, missing) for name in names}
    sys.path.insert(0, str(SCRIPTS))
    try:
        for name in names:
            sys.modules.pop(name, None)
        spec = importlib.util.spec_from_file_location(
            "codex_config_ui_test", SCRIPTS / "config_ui.py"
        )
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module
    finally:
        for name, prior in previous.items():
            if prior is missing:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = prior
        sys.path.pop(0)


class CodexConfigUiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"CODEX_HOME": self.temp.name})
        self.env.start()
        self.ui = load_ui()
        self.server = self.ui.make_server(token="test-token")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.env.stop()
        self.temp.cleanup()

    def get_json(self, path):
        with urllib.request.urlopen(
            f"{self.base}{path}?token=test-token", timeout=3
        ) as response:
            return json.load(response)

    def post_json(self, path, payload):
        request = urllib.request.Request(
            f"{self.base}{path}?token=test-token",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            return json.load(response)

    def factory(self, **changes):
        config = self.ui.codex_runtime.validate_config({})
        config.update(changes)
        return config

    def preference_paths(self):
        home = Path(self.temp.name)
        return home / "dispatch.json", home / "dispatch-mode.json"

    def test_load_ui_restores_shared_module_identity(self):
        names = (
            "codex_runtime",
            "config_profiles",
            "dispatch_mode",
            "dispatch_lock",
            "dispatch_telemetry",
            "desktop_sync",
        )
        before = {name: sys.modules.get(name) for name in names}
        loaded = load_ui()
        self.assertTrue(hasattr(loaded.codex_runtime, "ConfigError"))
        for name in names:
            with self.subTest(name=name):
                self.assertIs(sys.modules.get(name), before[name])

    def test_health_state_and_page_require_token_without_creating_preferences(self):
        self.assertEqual(
            self.get_json("/health"), {"app": "codex-dev-dispatch"}
        )
        state = self.get_json("/api/state")
        self.assertEqual(state["active"]["mode"], "tier")
        self.assertEqual([item["id"] for item in state["profiles"][:4]], [
            "builtin:tier", "builtin:flash-all",
            "builtin:flash-everything", "builtin:single-model",
        ])
        with urllib.request.urlopen(
            f"{self.base}/?token=test-token", timeout=3
        ) as response:
            page = response.read().decode("utf-8")
        self.assertIn("选择适合这次工作的方案", page)
        self.assertTrue(all(not path.exists() for path in self.preference_paths()))
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(f"{self.base}/api/state", timeout=3)
        self.assertEqual(caught.exception.code, 403)

    def test_saving_and_editing_personal_profile_does_not_activate_until_apply(self):
        first = self.factory(standard_model="gpt-6-astra")
        saved = self.post_json("/api/profiles", {
            "name": "我的后端方案", "mode": "flash-all", "config": first,
        })["profile"]
        config_path, mode_path = self.preference_paths()
        self.assertFalse(config_path.exists())
        self.assertFalse(mode_path.exists())
        self.assertEqual(self.get_json("/api/state")["active"]["mode"], "tier")

        applied = self.post_json("/api/apply", {
            "id": saved["id"], "mode": saved["mode"], "config": saved["config"],
        })["state"]
        self.assertEqual(applied["active"]["id"], saved["id"])
        self.assertEqual(applied["active"]["mode"], "flash-all")
        active_bytes = (config_path.read_bytes(), mode_path.read_bytes())

        edited = self.factory(strong_model="gpt-6-sol")
        result = self.post_json("/api/profiles", {
            "id": saved["id"], "name": "我的后端方案 2",
            "mode": "single-model", "config": edited,
        })
        self.assertEqual(active_bytes, (config_path.read_bytes(), mode_path.read_bytes()))
        self.assertEqual(result["state"]["active"]["name"], "我的当前配置")
        self.assertEqual(result["state"]["active"]["mode"], "flash-all")
        self.assertEqual(result["profile"]["name"], "我的后端方案 2")

    def test_builtin_defaults_are_complete_and_restoring_them_keeps_personal_library(self):
        saved = self.post_json("/api/profiles", {
            "name": "保留的方案", "mode": "single-model",
            "config": self.factory(single_model="gpt-6-astra"),
        })["profile"]
        self.post_json("/api/apply", {
            "id": saved["id"], "mode": saved["mode"], "config": saved["config"],
        })

        state = self.get_json("/api/state")
        builtins = [item for item in state["profiles"] if item.get("builtin")]
        expected_slots = {
            "fast_model", "standard_model", "strong_model", "single_model", "modes", "sandbox_mode",
        }
        self.assertEqual(len(builtins), 4)
        self.assertTrue(all(set(item["config"]) == expected_slots for item in builtins))
        default = next(item for item in builtins if item["id"] == "builtin:tier")
        restored = self.post_json("/api/apply", {
            "id": default["id"], "mode": default["mode"], "config": default["config"],
        })["state"]
        self.assertEqual(restored["active"]["id"], "builtin:tier")
        self.assertEqual(restored["active"]["config"], self.factory())
        self.assertIn(saved["id"], {item["id"] for item in restored["profiles"]})

    def test_custom_prompt_round_trips_and_d_preview_keeps_reviewer_tiered(self):
        prompt = "只实现明确范围；完成后列出验证证据。"
        roles = ("coordinator", "worker", "complex", "reviewer")
        config = self.factory(
            single_model="gpt-6-astra",
            modes={"single-model": {
                role: {
                    "model": "auto",
                    "reasoning": "high",
                    **({"prompt": prompt} if role == "worker" else {}),
                }
                for role in roles
            }},
        )
        preview = self.post_json("/api/preview", {
            "mode": "single-model", "config": config,
        })
        self.assertEqual(
            {row["model"] for row in preview["rows"]},
            {"gpt-6-astra"},
        )
        self.assertEqual({row["reasoning"] for row in preview["rows"]}, {"high"})
        self.assertIn(
            {"role": "worker", "label": "执行", "difficulty": "简单",
             "model": "gpt-6-astra", "reasoning": "high"},
            preview["rows"],
        )
        saved = self.post_json("/api/profiles", {
            "name": "带提示词", "mode": "single-model", "config": config,
        })["profile"]
        self.assertEqual(self.get_json("/api/state")["active"]["mode"], "tier")
        for role in roles:
            self.assertEqual(
                saved["config"]["modes"]["single-model"][role]["reasoning"],
                "high",
            )
        self.post_json("/api/apply", {
            "id": saved["id"], "mode": saved["mode"], "config": saved["config"],
        })
        self.assertEqual(
            self.ui.codex_runtime.role_prompt("worker", "single-model"), prompt
        )

    def test_single_model_page_keeps_reviewer_model_override_editable_and_collectable(self):
        with urllib.request.urlopen(
            f"{self.base}/?token=test-token", timeout=3
        ) as response:
            page = response.read().decode("utf-8")

        self.assertIn("const editableModel=role==='reviewer'||!pin", page)
        self.assertIn("if(pin&&role!=='reviewer')$(role+'-model').value='auto'", page)
        self.assertIn(
            "const model=oldMode==='single-model'&&role!=='reviewer'"
            "?'auto':$(role+'-model').value",
            page,
        )
        self.assertIn("审查模型仍可单独覆盖", page)

        config = self.factory(
            single_model="gpt-6-astra",
            modes={"single-model": {
                "reviewer": {"model": "gpt-6-sol", "reasoning": "high"},
            }},
        )
        saved = self.post_json("/api/profiles", {
            "name": "审查覆盖", "mode": "single-model", "config": config,
        })["profile"]
        self.assertEqual(
            saved["config"]["modes"]["single-model"]["reviewer"]["model"],
            "gpt-6-sol",
        )
        preview = self.post_json("/api/preview", {
            "mode": "single-model", "config": saved["config"],
        })
        reviewer_models = {
            row["model"] for row in preview["rows"] if row["role"] == "reviewer"
        }
        self.assertEqual(reviewer_models, {"gpt-6-sol"})

    def test_invalid_request_does_not_write_any_configuration_file(self):
        invalid = self.factory()
        invalid["standard_model"] = "deepseek-flash"
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post_json("/api/apply", {
                "id": "current", "mode": "tier", "config": invalid,
            })
        self.assertEqual(caught.exception.code, 400)
        self.assertTrue(all(not path.exists() for path in self.preference_paths()))
        self.assertFalse((Path(self.temp.name) / "dispatch-presets.json").exists())

    def test_failed_apply_restores_both_existing_preference_files(self):
        initial = self.factory(fast_model="gpt-6-sol")
        self.post_json("/api/apply", {
            "id": "current", "mode": "flash-all", "config": initial,
        })
        paths = self.preference_paths()
        before = tuple(path.read_bytes() for path in paths)
        with mock.patch.object(
            self.ui.dispatch_mode, "set_mode", side_effect=OSError("mode file locked")
        ), self.assertRaises(urllib.error.HTTPError) as caught:
            self.post_json("/api/apply", {
                "id": "current", "mode": "single-model",
                "config": self.factory(single_model="gpt-6-astra"),
            })
        self.assertEqual(caught.exception.code, 400)
        self.assertEqual(before, tuple(path.read_bytes() for path in paths))

    def test_failed_first_apply_removes_partially_created_preferences(self):
        paths = self.preference_paths()
        with mock.patch.object(
            self.ui.dispatch_mode, "set_mode", side_effect=OSError("mode file locked")
        ), self.assertRaises(urllib.error.HTTPError):
            self.post_json("/api/apply", {
                "id": "current", "mode": "single-model", "config": self.factory(),
            })
        self.assertTrue(all(not path.exists() for path in paths))

    def test_saved_user_text_is_escaped_in_embedded_page_state(self):
        unsafe = "</script><script>globalThis.pwned=true</script>&"
        self.post_json("/api/profiles", {
            "name": unsafe, "mode": "tier", "config": self.factory(),
        })
        with urllib.request.urlopen(
            f"{self.base}/?token=test-token", timeout=3
        ) as response:
            page = response.read().decode("utf-8")
        self.assertNotIn(unsafe, page)
        self.assertIn("\\u003c/script\\u003e", page)
        self.assertIn("\\u0026", page)

    def test_magpie_models_and_one_click_skill_install_endpoint(self):
        home = Path(self.temp.name)
        (home / "config.toml").write_text(
            'model_provider = "magpie"\nmodel_catalog_json = "magpie-models.json"\n',
            encoding="utf-8",
        )
        (home / "magpie-models.json").write_text(
            json.dumps({
                "models": [
                    {"slug": "mac/group/coding-fast", "display_name": "Fast Group", "visibility": "list"},
                    {"slug": "mac/group/coding-main", "display_name": "Main Group", "visibility": "list"},
                    {"slug": "mac/group/coding-deep", "display_name": "Deep Group", "visibility": "list"},
                ]
            }),
            encoding="utf-8",
        )
        state = self.get_json("/api/state")
        self.assertEqual(state["channel"]["effective_provider"], "magpie")
        self.assertIn("mac/group/coding-main", state["models"])

        applied = self.post_json("/api/apply", {
            "id": "current",
            "mode": "tier",
            "config": {
                "provider": "magpie",
                "auto_review": False,
                "default_gate_profile": "standard",
                "fast_model": "mac/group/coding-fast",
                "standard_model": "mac/group/coding-main",
                "strong_model": "mac/group/coding-deep",
                "single_model": "mac/group/coding-main",
                "modes": {},
                "sandbox_mode": "workspace-write",
            },
        })["state"]
        self.assertEqual(applied["active"]["config"]["standard_model"], "mac/group/coding-main")
        self.assertFalse(applied["orchestration"]["auto_review"])
        self.assertEqual(applied["orchestration"]["default_gate_profile"], "standard")

        with mock.patch.object(
            self.ui, "install_bundled_skill",
            return_value={"version": "0.1.0-dev.33", "directory": str(home / "agents/skills/ts-dev-dispatch")},
        ):
            installed = self.post_json("/api/install-skill", {})
        self.assertEqual(installed["installed"]["version"], "0.1.0-dev.33")

    def test_state_exposes_model_combos_and_golden_triangle_preview(self):
        state = self.get_json("/api/state")
        combo_ids = [c["id"] for c in state.get("combos", [])]
        self.assertIn("magpie-triangle", combo_ids)
        self.assertIn("cross-claude-gpt", combo_ids)
        self.assertGreaterEqual(len(combo_ids), 9)
        self.assertIn("active_routes", state["active"])
        self.assertEqual(len(state["active"]["active_routes"]), 4)
        self.assertGreaterEqual(len(state.get("quick_scenes", [])), 5)
        tri = next(c for c in state["combos"] if c["id"] == "magpie-triangle")
        cfg = self.factory(
            fast_model=tri["fast_model"],
            standard_model=tri["standard_model"],
            strong_model=tri["strong_model"],
            single_model=tri["single_model"],
        )
        rows = self.post_json("/api/preview", {"mode": "flash-all", "config": cfg})["rows"]
        by_role = {row["role"]: {r["model"] for r in rows if r["role"] == row["role"]} for row in rows}
        self.assertEqual(by_role["coordinator"], {"mac/group/coding-main"})
        self.assertEqual(by_role["worker"], {"mac/group/coding-fast"})
        self.assertEqual(by_role["reviewer"], {"mac/group/coding-deep"})

    def test_logo_assets_and_probe_endpoint(self):
        for path, marker in (("/logo.svg", b"<svg"), ("/favicon.ico", b"\x00\x00\x01\x00")):
            with urllib.request.urlopen(f"{self.base}{path}", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
                body = resp.read()
                self.assertTrue(body.startswith(marker) or marker in body[:128])
        with mock.patch.object(
            self.ui.codex_runtime,
            "probe_scheme_models",
            return_value={"mode": "flash-all", "ok": True, "results": [{"roles": ["协调"], "model": "gpt-6.1-sol", "effort": "medium", "ok": True, "seconds": 1.2, "reply": "PONG", "error": ""}]},
        ):
            probed = self.post_json("/api/probe", {"mode": "flash-all", "config": self.factory()})
        self.assertTrue(probed["ok"])
        self.assertEqual(probed["results"][0]["reply"], "PONG")

    def test_telemetry_api_and_desktop_sync_endpoint(self):
        with tempfile.TemporaryDirectory() as hub_raw:
            hub = Path(hub_raw)
            with mock.patch.dict(
                os.environ,
                {"TS_DISPATCH_HUB_DIR": str(hub), "TS_DISPATCH_MACHINE_ID": "test-node"},
            ):
                self.ui.dispatch_telemetry.record_event(
                    "run_finished",
                    {
                        "project": "org/demo",
                        "task_id": "L9",
                        "role": "worker",
                        "dispatch_mode": "flash-all",
                        "combo_id": "magpie-triangle",
                        "model_actual": "mac/group/coding-fast",
                        "status": "completed",
                        "exit_code": 0,
                        "duration_sec": 18.2,
                        "output_tokens": 250,
                        "error_kind": "none",
                    },
                )
                with urllib.request.urlopen(
                    f"{self.base}/api/telemetry?scope=lan&days=7&token=test-token", timeout=3
                ) as resp:
                    tele = json.load(resp)
                self.assertEqual(tele["scope_effective"], "lan")
                self.assertEqual(tele["totals"]["runs"], 1)
                self.assertEqual(tele["by_model"][0]["model"], "mac/group/coding-fast")

        # Missing action or unconfirmed upgrade digests must be rejected (400)
        with self.assertRaises(urllib.error.HTTPError) as c1:
            self.post_json("/api/sync-desktop", {"tele_scope": "local"})
        self.assertEqual(c1.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as c2:
            self.post_json(
                "/api/sync-desktop",
                {"action": "upgrade", "expected_version": "0.1.0-dev.33"},
            )
        self.assertEqual(c2.exception.code, 400)

        # Read-only verify must never invoke upgrade_to_latest even if Hub has a new version (P1 #1)
        with mock.patch.object(
            self.ui.desktop_sync,
            "verify_desktop_only",
            return_value={
                "ok": True,
                "version": "0.1.0-dev.33",
                "skill_upgraded": False,
                "desktop": {"status": "update_available", "name": "TS-Dispatch-Config-v0.1.0-dev.33.exe", "hub_latest_version": "0.1.0-dev.34"},
            },
        ) as verify_mock, mock.patch.object(
            self.ui.desktop_sync,
            "upgrade_to_latest",
            side_effect=AssertionError("verify must never call upgrade_to_latest"),
        ):
            verified = self.post_json("/api/sync-desktop", {"action": "verify", "tele_scope": "local"})
        verify_mock.assert_called_once()
        self.assertEqual(verified["sync"]["desktop"]["status"], "update_available")
        self.assertEqual(verified["state"]["telemetry"]["scope_requested"], "local")

        # Unpinned `place` without confirmed expected_version + expected_exe_sha256 must be rejected (400)
        with mock.patch.object(
            self.ui.desktop_sync, "_detect_installed_version", return_value="0.1.0-dev.33"
        ), mock.patch.object(
            self.ui.desktop_sync, "_read_pinned_release_manifest", return_value=None
        ):
            with self.assertRaises(urllib.error.HTTPError) as c_unpinned_place:
                self.post_json("/api/sync-desktop", {"action": "place"})
            self.assertEqual(c_unpinned_place.exception.code, 400)

        # Older open Configurator (`bundled=0.1.0-dev.33`, `installed=0.1.0-dev.34`) must disable & reject downgrade!
        with tempfile.TemporaryDirectory() as bundle_raw:
            bdir = Path(bundle_raw)
            (bdir / "release-info.json").write_text(
                json.dumps({"version": "0.1.0-dev.33", "sha256": "a" * 64, "tree_sha256": "b" * 64}),
                encoding="utf-8",
            )
            fake_agents = Path(self.temp.name) / "fake_agents"
            (fake_agents / "skills/ts-dev-dispatch").mkdir(parents=True)
            (fake_agents / "skills/ts-dev-dispatch/RELEASE.json").write_text(
                json.dumps({"version": "0.1.0-dev.34"}), encoding="utf-8"
            )
            with mock.patch.object(self.ui, "_bundled_release_dir", return_value=bdir), mock.patch.object(
                self.ui, "codex_skills_root", return_value=fake_agents
            ):
                st_newer = self.ui.skill_install_status()
                self.assertTrue(st_newer["installed_newer"])
                self.assertFalse(st_newer["can_install"])
                with self.assertRaises(urllib.error.HTTPError) as c_down:
                    self.post_json("/api/install-skill", {})
                self.assertEqual(c_down.exception.code, 400)

        # Confirmed upgrade passes exact version + EXE/ZIP digests to upgrade_to_latest
        with mock.patch.object(
            self.ui.desktop_sync,
            "upgrade_to_latest",
            return_value={"ok": True, "version": "0.1.0-dev.34", "skill_upgraded": True, "desktop": {"status": "updated", "name": "TS-Dispatch-Config-v0.1.0-dev.34.exe", "path": "C:/Desktop/TS-Dispatch-Config-v0.1.0-dev.34.exe"}},
        ) as up_mock:
            synced = self.post_json(
                "/api/sync-desktop",
                {
                    "action": "upgrade",
                    "expected_version": "0.1.0-dev.34",
                    "expected_exe_sha256": "a" * 64,
                    "expected_zip_sha256": "b" * 64,
                    "tele_scope": "local",
                },
            )
        self.assertEqual(up_mock.call_args.kwargs["expected_version"], "0.1.0-dev.34")
        self.assertEqual(up_mock.call_args.kwargs["expected_exe_sha256"], "a" * 64)
        self.assertEqual(up_mock.call_args.kwargs["expected_zip_sha256"], "b" * 64)
        self.assertEqual(synced["sync"]["version"], "0.1.0-dev.34")
        self.assertEqual(synced["state"]["telemetry"]["scope_requested"], "local")

        # Set hub_dir -> apply -> clear hub_dir -> apply -> verify removed from disk (#8)
        with tempfile.TemporaryDirectory() as hub_a:
            cfg_with_hub = self.factory(hub_dir=str(Path(hub_a).resolve()))
            self.post_json("/api/apply", {"id": "current", "mode": "tier", "config": cfg_with_hub})
            self.assertEqual(self.ui.codex_runtime.load_config().get("hub_dir"), str(Path(hub_a).resolve()))

            cfg_cleared = self.factory()
            self.assertNotIn("hub_dir", cfg_cleared)
            self.post_json("/api/apply", {"id": "current", "mode": "tier", "config": cfg_cleared})
            self.assertNotIn("hub_dir", self.ui.codex_runtime.load_config())


if __name__ == "__main__":
    unittest.main()
