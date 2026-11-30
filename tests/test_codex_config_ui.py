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
        sep = "&" if "?" in path else "?"
        with urllib.request.urlopen(
            f"{self.base}{path}{sep}token=test-token", timeout=3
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

        # Older open Configurator (`bundled=0.1.0-dev.33`, `installed=0.1.0-dev.34`) must disable & reject downgrade,
        # INCLUDING when `.34` finishes installing while `.33` was blocked waiting on `.deploy.lock`!
        with tempfile.TemporaryDirectory() as bundle_raw:
            bdir = Path(bundle_raw)
            fake_agents = Path(self.temp.name) / "fake_agents"
            # Build a genuine minimal .33 archive so install_bundled_skill reaches _deploy_lock -> _install_unlocked!
            _b_spec = importlib.util.spec_from_file_location("build_gen_for_ui_race", ROOT / "tools/build_codex_generic.py")
            assert _b_spec is not None and _b_spec.loader is not None
            build_mod = importlib.util.module_from_spec(_b_spec)
            _b_spec.loader.exec_module(build_mod)
            mini_repo = bdir / "mini_repo"
            mini_src = mini_repo / "platforms/codex/dev-dispatch/source"
            (mini_src / "pkg/mb-dispatch/scripts").mkdir(parents=True)
            for rel_p, body_txt in {
                "SKILL.md": "# Dispatch\n",
                "RELEASE.json": json.dumps({"platform": "codex", "version": "0.1.0-dev.33"}),
                "anyinit.py": "OK = True\n",
                "pkg/mb-dispatch/WORKFLOW.md": "# WF\n",
                "pkg/mb-dispatch/scripts/dispatch_mode.py": "MODES = ('tier',)\n",
                "pkg/mb-dispatch/scripts/spawn.py": "X = 1\n",
            }.items():
                fp = mini_src / rel_p
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text(body_txt, encoding="utf-8")
            for tname in ("codex_generic_deploy.py", "codex_release_packaging.py"):
                td = mini_repo / "tools" / tname
                td.parent.mkdir(parents=True, exist_ok=True)
                td.write_bytes((ROOT / "tools" / tname).read_bytes())
            import subprocess as _sp
            _sp.run(["git", "init", "-q"], cwd=mini_repo, check=True)
            _sp.run(["git", "config", "core.autocrlf", "false"], cwd=mini_repo, check=True)
            _sp.run(["git", "add", "."], cwd=mini_repo, check=True)
            _sp.run(["git", "-c", "user.name=T", "-c", "user.email=t@e.invalid", "commit", "-q", "-m", "m33"], cwd=mini_repo, check=True)
            c_sha = _sp.run(["git", "rev-parse", "HEAD"], cwd=mini_repo, check=True, capture_output=True, text=True).stdout.strip()
            z_path = bdir / "ts-dev-dispatch.zip"
            z_meta = build_mod.build(mini_repo, z_path, version="0.1.0-dev.33", source_commit=c_sha)
            (bdir / "release-info.json").write_text(
                json.dumps({"version": "0.1.0-dev.33", "sha256": z_meta["sha256"], "tree_sha256": z_meta["tree_sha256"]}),
                encoding="utf-8",
            )

            # Start with .32 active so pre-lock check passes, hold `.deploy.lock`, upgrade active to .34, then release lock!
            (fake_agents / "skills/ts-dev-dispatch").mkdir(parents=True)
            (fake_agents / "skills/ts-dev-dispatch/RELEASE.json").write_text(
                json.dumps({"version": "0.1.0-dev.32"}), encoding="utf-8"
            )
            entered_lock_wait = threading.Event()
            release_lock_ev = threading.Event()

            def _hold_deploy_lock():
                with self.ui.codex_runtime.file_lock(fake_agents / ".deploy.lock"):
                    entered_lock_wait.set()
                    release_lock_ev.wait(5.0)
                    (fake_agents / "skills/ts-dev-dispatch/RELEASE.json").write_text(
                        json.dumps({"version": "0.1.0-dev.34"}), encoding="utf-8"
                    )

            holder = threading.Thread(target=_hold_deploy_lock, daemon=True)
            holder.start()
            self.assertTrue(entered_lock_wait.wait(2.0))
            with mock.patch.object(self.ui, "_bundled_release_dir", return_value=bdir), mock.patch.object(
                self.ui, "codex_skills_root", return_value=fake_agents
            ):
                req_err: list[int] = []

                def _call_stale_install():
                    try:
                        self.post_json("/api/install-skill", {})
                    except urllib.error.HTTPError as exc:
                        req_err.append(exc.code)

                t_req = threading.Thread(target=_call_stale_install, daemon=True)
                t_req.start()
                import time as _t
                _t.sleep(0.08)
                release_lock_ev.set()
                holder.join(3.0)
                t_req.join(5.0)
                self.assertEqual(req_err, [400])
                self.assertEqual(
                    json.loads((fake_agents / "skills/ts-dev-dispatch/RELEASE.json").read_text(encoding="utf-8"))["version"],
                    "0.1.0-dev.34",
                )

                # Queued UI `place` for `.34` blocked on `.deploy.lock` while rollback switches active skill to `.33` MUST reject!
                fake_desk = bdir / "FakeDesktop"
                fake_desk.mkdir()
                (fake_desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").write_bytes(b"v34")
                (fake_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.34").mkdir(parents=True)
                (fake_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.34/build-manifest.json").write_text(
                    json.dumps({
                        "version": "0.1.0-dev.34",
                        "config_app": {"sha256": "c" * 64},
                        "skill_archive": {"sha256": "d" * 64, "tree_sha256": "e" * 64},
                    }),
                    encoding="utf-8",
                )
                lock_held_2 = threading.Event()
                rel_lock_2 = threading.Event()

                def _simulate_concurrent_rollback():
                    with self.ui.codex_runtime.file_lock(fake_agents / ".deploy.lock"):
                        lock_held_2.set()
                        rel_lock_2.wait(5.0)
                        (fake_agents / "skills/ts-dev-dispatch/RELEASE.json").write_text(
                            json.dumps({"version": "0.1.0-dev.33"}), encoding="utf-8"
                        )
                        (fake_desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").unlink()
                        (fake_desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").write_bytes(b"v33-rolled-back")

                rb_thread = threading.Thread(target=_simulate_concurrent_rollback, daemon=True)
                rb_thread.start()
                self.assertTrue(lock_held_2.wait(2.0))
                place_err: list[int] = []
                with mock.patch.dict(os.environ, {"TS_DISPATCH_DESKTOP_DIR": str(fake_desk)}):
                    def _call_queued_place():
                        try:
                            self.post_json("/api/sync-desktop", {"action": "place", "expected_version": "0.1.0-dev.34"})
                        except urllib.error.HTTPError as exc:
                            place_err.append(exc.code)

                    tp = threading.Thread(target=_call_queued_place, daemon=True)
                    tp.start()
                    _t.sleep(0.08)
                    rel_lock_2.set()
                    rb_thread.join(3.0)
                    tp.join(5.0)
                self.assertEqual(place_err, [400])
                self.assertTrue((fake_desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").is_file())
                self.assertFalse((fake_desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").exists())

                # Also verify skill_install_status() when already .34 > .33
                (fake_agents / "skills/ts-dev-dispatch/RELEASE.json").write_text(
                    json.dumps({"version": "0.1.0-dev.34"}), encoding="utf-8"
                )
                st_newer = self.ui.skill_install_status()
                self.assertTrue(st_newer["installed_newer"])
                self.assertFalse(st_newer["can_install"])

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

            # If mode save fails AFTER an external writer committed `hub_dir="off"` — INCLUDING right inside
            # `_atomic_write_config` BEFORE `_replace_config_with_bytes` returns! — recovery MUST NOT overwrite `off`!
            self.post_json("/api/apply", {"id": "current", "mode": "tier", "config": cfg_with_hub})
            real_atomic_w = self.ui.codex_runtime._atomic_write_config

            def _atomic_write_then_external_off(target: Path, cfg: dict, **aw_kw) -> bytes:
                written_b = real_atomic_w(target, cfg, **aw_kw)
                target.write_text('{"hub_dir": "off"}\n', encoding="utf-8")
                return written_b

            with mock.patch.object(
                self.ui.codex_runtime, "_atomic_write_config", side_effect=_atomic_write_then_external_off
            ), mock.patch.object(
                self.ui.dispatch_mode, "set_mode", side_effect=OSError("mode file locked")
            ):
                with self.assertRaises(urllib.error.HTTPError) as c_mode_fail:
                    self.post_json("/api/apply", {"id": "current", "mode": "flash-all", "config": cfg_with_hub})
                self.assertEqual(c_mode_fail.exception.code, 400)
            self.assertEqual(self.ui.codex_runtime.load_config().get("hub_dir"), "off")

            # Pre-commit failure (`written_cfg_bytes is None`) AFTER external writer saved `off` MUST ALSO preserve `off`!
            self.post_json("/api/apply", {"id": "current", "mode": "tier", "config": cfg_with_hub})

            def _external_off_before_ui_write_fails(target: Path, _cfg: dict, **_aw_kw) -> bytes:
                target.write_text('{"hub_dir": "off"}\n', encoding="utf-8")
                raise OSError("disk full before replace")

            with mock.patch.object(
                self.ui.codex_runtime, "_atomic_write_config", side_effect=_external_off_before_ui_write_fails
            ):
                with self.assertRaises(urllib.error.HTTPError) as c_pre_fail:
                    self.post_json("/api/apply", {"id": "current", "mode": "flash-all", "config": cfg_with_hub})
                self.assertEqual(c_pre_fail.exception.code, 400)
            self.assertEqual(self.ui.codex_runtime.load_config().get("hub_dir"), "off")

            # Rolled-back `dispatch.json={}` + `dispatch.pre-rollback.json={"hub_dir":"off"}`:
            # 1) failed UI save (`set_mode` raises) MUST NOT delete `dispatch.pre-rollback.json` (`resolve_hub_dir` stays None);
            # 2) if `dispatch.pre-rollback.json` holds `old_hub` and user saves `auto`, unlink failure MUST fail save (400),
            #    and successful save MUST delete backup and select `auto` default Hub!
            cfg_file = self.ui.codex_runtime.config_path()
            pre_rb_file = cfg_file.parent / "dispatch.pre-rollback.json"
            sim_z_hub = Path(hub_a).resolve() / "sim_default_z_hub"
            old_hub = Path(hub_a).resolve() / "old_saved_hub"
            sim_z_hub.mkdir()
            old_hub.mkdir()
            cfg_file.write_text("{}\n", encoding="utf-8")
            pre_rb_file.write_text('{"hub_dir": "off"}\n', encoding="utf-8")
            clean_env = {
                k: v
                for k, v in os.environ.items()
                if k not in ("TS_DISPATCH_HUB_DIR",)
            }
            with mock.patch.object(
                self.ui.dispatch_telemetry, "_is_default_codex_home", return_value=True
            ), mock.patch.object(
                self.ui.dispatch_telemetry, "_resolve_windows_unc", return_value=sim_z_hub
            ), mock.patch.dict(os.environ, clean_env, clear=True):
                self.assertIsNone(self.ui.dispatch_telemetry.resolve_hub_dir(None, cfg_file.parent))
                self.assertEqual(self.ui.codex_runtime.load_config().get("hub_dir"), "off")
                with mock.patch.object(
                    self.ui.dispatch_mode, "set_mode", side_effect=OSError("mode write failed after replace")
                ):
                    with self.assertRaises(urllib.error.HTTPError) as c_rb_off_fail:
                        self.post_json("/api/apply", {"id": "current", "mode": "flash-all", "config": cfg_cleared})
                    self.assertEqual(c_rb_off_fail.exception.code, 400)
                self.assertTrue(pre_rb_file.is_file())
                self.assertIsNone(self.ui.dispatch_telemetry.resolve_hub_dir(None, cfg_file.parent))

                # Reverse direction: `pre-rollback` holds `old_hub`, user explicitly switches to `auto` (`cfg_cleared`)
                cfg_file.write_text("{}\n", encoding="utf-8")
                pre_rb_file.write_text(json.dumps({"hub_dir": str(old_hub)}) + "\n", encoding="utf-8")
                self.assertEqual(self.ui.dispatch_telemetry.resolve_hub_dir(None, cfg_file.parent), old_hub)
                real_unlink_p = Path.unlink

                def _fail_pre_rb_unlink(self_p: Path, *ua, **ukw):
                    if self_p.name == "dispatch.pre-rollback.json":
                        raise PermissionError("pre-rollback locked")
                    return real_unlink_p(self_p, *ua, **ukw)

                with mock.patch.object(Path, "unlink", _fail_pre_rb_unlink):
                    with self.assertRaises(urllib.error.HTTPError) as c_unlk_fail:
                        self.post_json("/api/apply", {"id": "current", "mode": "tier", "config": cfg_cleared})
                    self.assertEqual(c_unlk_fail.exception.code, 400)
                self.assertTrue(pre_rb_file.is_file())
                self.assertEqual(self.ui.dispatch_telemetry.resolve_hub_dir(None, cfg_file.parent), old_hub)

                # Once unlink succeeds, saving `auto` removes `dispatch.pre-rollback.json` and selects `sim_z_hub`!
                self.post_json("/api/apply", {"id": "current", "mode": "tier", "config": cfg_cleared})
                self.assertFalse(pre_rb_file.exists())
                self.assertEqual(self.ui.dispatch_telemetry.resolve_hub_dir(None, cfg_file.parent), sim_z_hub)

                # Config read failures BEFORE first replacement:
                # 3a) `dispatch.json={}` + `dispatch.pre-rollback.json={"hub_dir":"off"}` with `PermissionError` reading
                #     backup MUST abort `save_config`, keeping both files' exact bytes and effective Hub == None!
                cfg_file.write_bytes(b"{}\n")
                pre_rb_file.write_bytes(b'{"hub_dir": "off"}\n')
                real_read_text = Path.read_text

                def _deny_pre_rb_read(self_p: Path, *rta, **rtkw):
                    if self_p.name == "dispatch.pre-rollback.json":
                        raise PermissionError("pre-rollback unreadable")
                    return real_read_text(self_p, *rta, **rtkw)

                with mock.patch.object(Path, "read_text", _deny_pre_rb_read):
                    with self.assertRaises(self.ui.codex_runtime.ConfigError):
                        self.ui.codex_runtime.save_config({"auto_review": False}, path=cfg_file)
                self.assertEqual(cfg_file.read_bytes(), b"{}\n")
                self.assertEqual(pre_rb_file.read_bytes(), b'{"hub_dir": "off"}\n')
                self.assertIsNone(self.ui.dispatch_telemetry.resolve_hub_dir(None, cfg_file.parent))

                # 3b) `replace_config()` hitting `PermissionError` reading existing `dispatch.json` BEFORE first replacement
                #     MUST abort before replacing or unlinking `dispatch.json` (preserving exact bytes & effective Hub == None)!
                orig_main_b = b'{"hub_dir": "off"}\n'
                cfg_file.write_bytes(orig_main_b)
                pre_rb_file.write_bytes(b'{"hub_dir": "off"}\n')
                real_read_bytes = Path.read_bytes

                def _deny_main_read_bytes(self_p: Path, *rba, **rbkw):
                    if self_p.name == "dispatch.json":
                        raise PermissionError("dispatch.json unreadable before replace")
                    return real_read_bytes(self_p, *rba, **rbkw)

                with mock.patch.object(Path, "read_bytes", _deny_main_read_bytes), mock.patch.object(
                    Path, "unlink", _fail_pre_rb_unlink
                ):
                    with self.assertRaises(PermissionError):
                        self.ui.codex_runtime.replace_config({"sandbox_mode": "read-only"}, path=cfg_file)
                self.assertTrue(cfg_file.is_file())
                self.assertEqual(cfg_file.read_bytes(), orig_main_b)
                self.assertEqual(pre_rb_file.read_bytes(), b'{"hub_dir": "off"}\n')
                self.assertIsNone(self.ui.dispatch_telemetry.resolve_hub_dir(None, cfg_file.parent))
                pre_rb_file.unlink()

            # Backup-restore failure from `/api/sync-desktop` MUST deliver JSON HTTP 400 with backup path!
            with mock.patch.object(
                self.ui.desktop_sync,
                "upgrade_to_latest",
                side_effect=OSError("桌面拒绝写入；原技能自动恢复失败（备份已保留于 C:/TestAgents/skills/.ts-dev-dispatch.backup: locked）"),
            ):
                with self.assertRaises(urllib.error.HTTPError) as c_bak_msg:
                    self.post_json(
                        "/api/sync-desktop",
                        {
                            "action": "upgrade",
                            "expected_version": "0.1.0-dev.34",
                            "expected_exe_sha256": "a" * 64,
                            "expected_zip_sha256": "b" * 64,
                        },
                    )
                self.assertEqual(c_bak_msg.exception.code, 400)
                err_payload = json.loads(c_bak_msg.exception.read().decode("utf-8"))
                self.assertIn(".ts-dev-dispatch.backup", err_payload["error"])

            # Astra P1 #8: Summarization error in `/api/telemetry` MUST redact secrets, return `ok=False`,
            # and render an explicit warning in `#tele-pains` (NEVER green healthy message)!
            with mock.patch.object(
                self.ui.dispatch_telemetry,
                "summarize_telemetry",
                side_effect=RuntimeError("Bearer sk-secret9999999999 共享目录读取超时"),
            ):
                tele_err_resp = self.get_json("/api/telemetry?scope=lan")
            self.assertFalse(tele_err_resp["ok"])
            self.assertIn("共享目录读取超时", tele_err_resp["error"])
            self.assertNotIn("sk-secret9999999999", tele_err_resp["error"])

            # R17 #3: Starting from saved `hub_dir="off"`, clicking `#recommended` ("还原推荐配置") -> `#apply` ("应用")
            # MUST preserve `hub_dir="off"` on disk so subsequent `sync_to_hub()` writes ZERO bytes to default Hub!
            off_cfg = self.factory(fast_model="gpt-6-astra", hub_dir="off")
            self.post_json("/api/apply", {"id": "current", "mode": "flash-all", "config": off_cfg})
            self.assertEqual(self.ui.codex_runtime.load_config().get("hub_dir"), "off")

            with urllib.request.urlopen(f"{self.base}/?token=test-token", timeout=3) as page_resp:
                html_text = page_resp.read().decode("utf-8")
            node_bin = __import__("shutil").which("node")
            if node_bin:
                # Execute the real embedded `config_ui.html` script in a minimal DOM harness:
                # click `#recommended`, then click `#apply` against live `self.base`!
                script_start = html_text.rfind("<script>")
                script_end = html_text.rfind("</script>")
                self.assertGreater(script_start, 0)
                js_body = html_text[script_start + len("<script>") : script_end]
                harness_js = (
                    f"const BASE = {json.dumps(self.base)};\n"
                    """
const elems = new Map();
function makeEl(id = '') {
  const listeners = {};
  const children = [];
  const el = {
    id, value: '', textContent: '', innerHTML: '', className: '', title: '', type: '', name: '',
    hidden: false, disabled: false, checked: false, maxLength: 0, placeholder: '',
    dataset: {}, style: {},
    classList: { toggle() {}, add() {}, remove() {} },
    append(...items) { children.push(...items); },
    appendChild(c) { children.push(c); return c; },
    replaceChildren(...items) { el.textContent = ''; children.length = 0; children.push(...items); },
    setAttribute(k, v) { el[k] = v; },
    addEventListener(ev, fn) { (listeners[ev] = listeners[ev] || []).push(fn); },
    querySelectorAll() { return []; },
    click() { for (const fn of (listeners['click'] || [])) fn({ preventDefault() {} }); },
    _listeners: listeners,
    get options() { return children; },
    get _children() { return children; },
  };
  return el;
}
globalThis.location = { search: '?token=test-token' };
globalThis.window = {
  location: globalThis.location,
  addEventListener() {},
};
globalThis.confirm = () => true;
globalThis.document = {
  title: '',
  getElementById(id) {
    if (!elems.has(id)) elems.set(id, makeEl(id));
    return elems.get(id);
  },
  createElement(tag) { return makeEl(tag); },
  querySelectorAll() { return []; },
};
const origFetch = globalThis.fetch;
let applyPromise = Promise.resolve();
globalThis.fetch = (url, opts) => {
  const full = url.startsWith('http') ? url : (BASE + url);
  const p = origFetch(full, opts);
  if (String(url).startsWith('/api/apply')) applyPromise = p;
  return p;
};
"""
                    + js_body
                    + """
;(async () => {
  clearTimeout(timer);
  document.getElementById('recommended').click();
  clearTimeout(timer);
  if (document.getElementById('hub-dir').value !== 'off') {
    throw new Error('hub-dir input lost off after #recommended: ' + document.getElementById('hub-dir').value);
  }
  document.getElementById('apply').click();
  const r = await applyPromise;
  await new Promise(res => setTimeout(res, 60));
  clearTimeout(timer);
  if (!r || !r.ok) throw new Error('apply HTTP failed');
  renderTelemetry({
    ok: false,
    error: '共享目录读取超时',
    scope_requested: 'lan',
    scope_effective: 'local',
    totals: {
      events: 0, runs: 0, ok_rate: null, review_accept_rate: null,
      accept_reviews: 0, rework_reviews: 0, avg_duration_sec: null,
      merged_tasks: 0, machines_count: 0, projects_count: 0
    },
    pain_points: []
  });
  const painsEl = document.getElementById('tele-pains');
  const collectTxt = (node) => (node.textContent || '') + (node._children || []).map(collectTxt).join(' ');
  const painsTxt = collectTxt(painsEl);
  if (painsEl.className.includes('ok') || painsTxt.includes('运行健康') || !painsTxt.includes('共享目录读取超时')) {
    throw new Error('tele error rendered as healthy: class=' + painsEl.className + ' txt=' + painsTxt);
  }
  process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
"""
                )
                cp_node = __import__("subprocess").run(
                    [node_bin, "-"],
                    input=harness_js,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=15,
                    check=False,
                )
                self.assertEqual(cp_node.returncode, 0, msg=cp_node.stderr)
            else:
                self.assertIn("for(const k of ['hub_dir'", html_text)
                st_cur = self.get_json("/api/state")
                rec_cfg = dict(
                    next(p["config"] for p in st_cur["profiles"] if p["id"] == "builtin:flash-all")
                )
                rec_cfg["hub_dir"] = st_cur["active"]["config"]["hub_dir"]
                self.post_json("/api/apply", {"id": "current", "mode": "flash-all", "config": rec_cfg})

            persisted_after_rec = self.ui.codex_runtime.load_config()
            self.assertEqual(persisted_after_rec.get("hub_dir"), "off")
            self.assertEqual(persisted_after_rec.get("fast_model"), "gpt-6-luna")

            # Verify subsequent telemetry sync under default Windows home + reachable default Z: Hub does NOT upload!
            def_home_parent = Path(hub_a).resolve() / "def_win_user"
            def_codex_dir = def_home_parent / ".codex"
            def_codex_dir.mkdir(parents=True, exist_ok=True)
            (def_codex_dir / "dispatch.json").write_bytes(cfg_file.read_bytes())
            self.ui.dispatch_telemetry.record_event(
                "run_finished", {"task_id": "STAY-LOCAL"}, home=def_codex_dir, sync=False
            )
            with mock.patch.dict(os.environ, {}, clear=False), mock.patch.object(
                Path, "home", return_value=def_home_parent
            ), mock.patch.object(
                self.ui.dispatch_telemetry, "_resolve_windows_unc", return_value=sim_z_hub
            ):
                os.environ.pop("CODEX_HOME", None)
                os.environ.pop("TS_DISPATCH_HUB_DIR", None)
                os.environ.pop("TS_DISPATCH_TELEMETRY", None)
                sync_after_rec = self.ui.dispatch_telemetry.sync_to_hub(home=def_codex_dir)
            self.assertFalse(sync_after_rec["ok"])
            self.assertEqual(sync_after_rec["synced_bytes"], 0)
            self.assertFalse((sim_z_hub / "09_使用统计").exists())

            # Astra Pass #2 regressions:
            # 1) `_save_configuration` preserves a concurrent `dispatch-mode.json` write if `pre_rb.unlink()` fails,
            #    while reverting its own `dispatch-mode.json` write when NOT superseded (even with Windows CRLF)!
            cfg_p = self.ui.codex_runtime.config_path()
            pre_rb_p = cfg_p.parent / "dispatch.pre-rollback.json"
            self.ui.dispatch_mode.set_mode("tier", note="before-tx")
            pre_rb_p.write_text('{"hub_dir":"off"}\n', encoding="utf-8")
            real_unlink = Path.unlink

            def _fail_pre_rb_unlink(self_p: Path, *ua, **ukw):
                if os.path.normcase(str(self_p)) == os.path.normcase(str(pre_rb_p)):
                    raise PermissionError("locked pre-rollback")
                return real_unlink(self_p, *ua, **ukw)

            with mock.patch.object(Path, "unlink", _fail_pre_rb_unlink):
                with self.assertRaises(PermissionError):
                    self.ui._save_configuration(
                        {"fast_model": "gpt-6-luna"}, "flash-all", "test-revert"
                    )
            self.assertEqual(self.ui.dispatch_mode.load_mode()["mode"], "tier")

            def _concurrent_mode_then_fail_unlink(self_p: Path, *ua, **ukw):
                if os.path.normcase(str(self_p)) == os.path.normcase(str(pre_rb_p)):
                    self.ui.dispatch_mode.set_mode("single-model", note="external-cli")
                    raise PermissionError("locked pre-rollback after concurrent mode switch")
                return real_unlink(self_p, *ua, **ukw)

            with mock.patch.object(Path, "unlink", _concurrent_mode_then_fail_unlink):
                with self.assertRaises(PermissionError):
                    self.ui._save_configuration(
                        {"fast_model": "gpt-6-luna"}, "flash-all", "test-concurrent"
                    )
            self.assertEqual(self.ui.dispatch_mode.load_mode()["mode"], "single-model")
            pre_rb_p.unlink(missing_ok=True)

            # 2) Dual `pre_rb.unlink()` + target restore `os.replace` failure surfaces restoration error in `OSError`
            pre_rb_p.write_text('{"hub_dir":"off"}\n', encoding="utf-8")
            real_replace = os.replace
            hit_cfg_once = {"n": 0}

            def _fail_second_replace(src, dst):
                if os.path.normcase(str(dst)) == os.path.normcase(str(cfg_p)):
                    hit_cfg_once["n"] += 1
                    if hit_cfg_once["n"] >= 2:
                        raise PermissionError("target restore replace denied")
                return real_replace(src, dst)

            with mock.patch.object(Path, "unlink", _fail_pre_rb_unlink), mock.patch.object(
                os, "replace", _fail_second_replace
            ):
                with self.assertRaises(OSError) as dual_ctx:
                    self.ui.codex_runtime.save_config({"fast_model": "gpt-6-luna"})
            self.assertIn("恢复原配置文件", str(dual_ctx.exception))
            pre_rb_p.unlink(missing_ok=True)

            # 3) `load_profiles` consistent snapshot retries when concurrent writer updates primary & removes `.pre-rollback.json`
            prof_p = self.ui.config_profiles.profiles_path()
            prof_rb_p = prof_p.parent / "dispatch-presets.pre-rollback.json"
            base_cfg_no_hub = dict(
                next(p["config"] for p in self.ui.builtin_profiles() if p["id"] == "builtin:flash-all")
            )
            base_cfg_no_hub.pop("hub_dir", None)
            base_cfg_off = dict(base_cfg_no_hub, hub_dir="off")
            race_id = "a" * 32
            prof_p.write_text(
                json.dumps([{"id": race_id, "name": "并发方案", "mode": "flash-all", "config": base_cfg_no_hub}]) + "\n",
                encoding="utf-8",
            )
            prof_rb_p.write_text(
                json.dumps([{"id": race_id, "name": "并发方案", "mode": "flash-all", "config": base_cfg_off}]) + "\n",
                encoding="utf-8",
            )
            real_inherit = self.ui.config_profiles._inherit_pre_rollback_presets_hub_dir
            swapped_once = {"done": False}

            def _simulate_concurrent_save_before_inherit(target_arg, parsed_arg, home_arg):
                if not swapped_once["done"]:
                    swapped_once["done"] = True
                    prof_p.write_text(
                        json.dumps([{"id": race_id, "name": "并发方案", "mode": "flash-all", "config": base_cfg_off}]) + "\n",
                        encoding="utf-8",
                    )
                    prof_rb_p.unlink(missing_ok=True)
                return real_inherit(target_arg, parsed_arg, home_arg)

            with mock.patch.object(
                self.ui.config_profiles,
                "_inherit_pre_rollback_presets_hub_dir",
                _simulate_concurrent_save_before_inherit,
            ):
                loaded_profs = self.ui.config_profiles.load_profiles()
            self.assertEqual(loaded_profs[0]["config"].get("hub_dir"), "off")


if __name__ == "__main__":
    unittest.main()
