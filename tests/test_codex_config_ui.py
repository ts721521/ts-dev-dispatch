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

    def post_json(self, path, payload, timeout=3):
        request = urllib.request.Request(
            f"{self.base}{path}?token=test-token",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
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
        self.assertEqual(state["active"]["mode"], "flash-all")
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
        self.assertEqual(self.get_json("/api/state")["active"]["mode"], "flash-all")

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
        default = next(item for item in builtins if item["id"] == "builtin:flash-all")
        restored = self.post_json("/api/apply", {
            "id": default["id"], "mode": default["mode"], "config": default["config"],
        })["state"]
        self.assertEqual(restored["active"]["id"], "builtin:flash-all")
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
        self.assertEqual(self.get_json("/api/state")["active"]["mode"], "flash-all")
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
            self.ui.desktop_sync, "load_pinned_release_manifest", return_value=None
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

                # Also verify skill_install_status() when installed version is newer than bundled skill
                (fake_agents / "skills/ts-dev-dispatch/RELEASE.json").write_text(
                    json.dumps({"version": "0.1.0-dev.99"}), encoding="utf-8"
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

        # Set hub_dir -> apply -> clear hub_dir -> apply -> verify dispatch-hub.json & v32-compatible dispatch.json
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as hub_a:
            cfg_with_hub = self.factory(hub_dir=str(Path(hub_a).resolve()))
            self.post_json("/api/apply", {"id": "current", "mode": "tier", "config": cfg_with_hub})
            self.assertEqual(self.ui.codex_runtime.load_config().get("hub_dir"), str(Path(hub_a).resolve()))
            raw_dispatch_on_disk = json.loads(self.ui.codex_runtime.config_path().read_text(encoding="utf-8"))
            self.assertNotIn("hub_dir", raw_dispatch_on_disk)

            # Unrelated model-only apply without hub_dir_edited preserves saved hub_dir sidecar
            cfg_model_only = self.factory(fast_model="gpt-6.1-sol")
            self.post_json("/api/apply", {"id": "current", "mode": "tier", "config": cfg_model_only, "hub_dir_edited": False})
            self.assertEqual(self.ui.codex_runtime.load_config().get("hub_dir"), str(Path(hub_a).resolve()))

            # Explicit hub_dir_edited=True clears dispatch-hub.json back to auto
            cfg_cleared = self.factory()
            self.assertNotIn("hub_dir", cfg_cleared)
            self.post_json("/api/apply", {"id": "current", "mode": "tier", "config": cfg_cleared, "hub_dir_edited": True})
            self.assertNotIn("hub_dir", self.ui.codex_runtime.load_config())

            cfg_file = self.ui.codex_runtime.config_path()
            sim_z_hub = Path(hub_a).resolve() / "sim_default_z_hub"
            sim_z_hub.mkdir()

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
            hub_cfg_file = self.ui.codex_runtime.hub_config_path(cfg_file.parent)
            if hub_cfg_file.is_file():
                (def_codex_dir / "dispatch-hub.json").write_bytes(hub_cfg_file.read_bytes())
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

    def test_wizard_advanced_tabs_single_selection_and_t3_toggle_in_node(self):
        node_bin = __import__("shutil").which("node")
        if not node_bin:
            self.skipTest("node runtime unavailable")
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
        self.post_json("/api/apply", {
            "id": "current",
            "mode": "flash-all",
            "config": {
                "provider": "magpie",
                "fast_model": "mac/group/coding-fast",
                "standard_model": "mac/group/coding-main",
                "strong_model": "mac/group/coding-deep",
                "single_model": "mac/group/coding-main",
                "modes": {},
                "sandbox_mode": "workspace-write",
            },
        })
        with urllib.request.urlopen(f"{self.base}/?token=test-token", timeout=3) as resp:
            html_text = resp.read().decode("utf-8")
        s_start = html_text.rfind("<script>")
        s_end = html_text.rfind("</script>")
        self.assertGreater(s_start, 0)
        js_body = html_text[s_start + len("<script>") : s_end]
        custom_hub = r"Z:\MyCustomHub" if os.name == "nt" else "/tmp/my-custom-hub"
        harness = (
            f"const BASE = {json.dumps(self.base)};\n"
            f"const CUSTOM_HUB = {json.dumps(custom_hub)};\n"
            """
const elems = new Map();
function makeClassList(el) {
  const set = new Set(String(el.className || '').split(/\\s+/).filter(Boolean));
  const sync = () => { el.className = [...set].join(' '); };
  return {
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) set.delete(c); else set.add(c);
      } else if (force) set.add(c); else set.delete(c);
      sync();
    },
    add(c) { set.add(c); sync(); },
    remove(c) { set.delete(c); sync(); },
    contains(c) { return set.has(c); },
  };
}
const editorControlIds = [
  'name', 'mode', 'provider', 'sandbox-mode', 'auto-review', 'gate-profile',
  'hub-mode', 'hub-dir', 'fast_model', 'standard_model', 'strong_model', 'single-model',
  ...['coordinator', 'worker', 'complex', 'reviewer'].flatMap(r => [r + '-model', r + '-reasoning', r + '-prompt']),
];
function makeEl(id = '', tag = '') {
  const listeners = {};
  const children = [];
  let _cls = '';
  const inferredTag = tag ? String(tag).toUpperCase() : ((id === 'name' || id === 'hub-dir') ? 'INPUT' : (String(id).endsWith('-prompt') ? 'TEXTAREA' : 'SELECT'));
  const el = {
    id, tagName: inferredTag, value: '', textContent: '', innerHTML: '', title: '', type: '', name: '',
    hidden: false, disabled: false, checked: false, open: false, maxLength: 0, placeholder: '',
    dataset: {}, style: {},
    get className() { return _cls; },
    set className(v) { _cls = String(v || ''); },
    append(...items) { children.push(...items); },
    appendChild(c) { children.push(c); return c; },
    replaceChildren(...items) { el.textContent = ''; children.length = 0; children.push(...items); },
    setAttribute(k, v) { el[k] = v; },
    addEventListener(ev, fn) { (listeners[ev] = listeners[ev] || []).push(fn); },
    querySelectorAll() { return id === 'editor' ? editorControlIds.map(k => document.getElementById(k)) : []; },
    click() { for (const fn of (listeners['click'] || [])) fn({ preventDefault() {} }); },
    dispatch(ev) { for (const fn of (listeners[ev] || [])) fn({ preventDefault() {} }); },
    _listeners: listeners,
    get options() { return children; },
    get _children() { return children; },
  };
  el.classList = makeClassList(el);
  return el;
}
globalThis.location = { search: '?token=test-token&tele_scope=local' };
globalThis.window = { location: globalThis.location, addEventListener() {} };
globalThis.confirm = () => true;
globalThis.document = {
  title: '',
  getElementById(id) {
    if (!elems.has(id)) elems.set(id, makeEl(id));
    return elems.get(id);
  },
  createElement(tag) { return makeEl('', tag); },
  querySelectorAll() { return []; },
};
const origFetch = globalThis.fetch;
globalThis.fetch = (url, opts) => origFetch(url.startsWith('http') ? url : (BASE + url), opts);
"""
            + js_body
            + """
;(async () => {
  clearTimeout(timer);
  const assert = (cond, msg) => { if (!cond) throw new Error(msg); };
  assert(teleScope === 'local', 'teleScope did not respect URL query');
  assert(viewMode === 'wizard' && wizStep === 1, 'default must be wizard step 1');
  assert(!document.getElementById('wiz-step-1').hidden, 'step 1 must be visible');
  assert(document.getElementById('wiz-step-2').hidden, 'step 2 must be hidden in wizard step 1');
  assert(document.getElementById('wiz-step-3').hidden, 'step 3 must be hidden in wizard step 1');
  assert(document.getElementById('editor').hidden, 'editor must be hidden in wizard mode');

  // Strict single-selection on combos (never double-highlight magpie-triangle + t3main)
  const activeCombos = document.getElementById('combos')._children.filter(c => c.className.includes('active-combo'));
  assert(activeCombos.length === 1, 'expected strictly 1 active combo, got ' + activeCombos.length);

  // Strict single-selection on quick scenes, and clicking T3-direct activates ONLY hard-t3-direct and jumps to Step 3
  const qBefore = document.getElementById('quick-pills')._children;
  assert(qBefore.filter(b => b.className.includes('qactive')).length === 1, 'expected 1 active quick pill initially');
  assert(qBefore[0].className.includes('qactive'), 'expected daily-golden active initially');
  qBefore[1].click();
  clearTimeout(timer);
  assert(wizStep === 3, 'clicking quick scene should jump to step 3 in wizard mode');
  assert(document.getElementById('t3-direct-toggle').checked === true, 'hard-t3-direct should check t3 toggle');
  assert(draft.config.modes['flash-all'].complex.model === 'mac/group/coding-main', 'T3 complex model should be standard_model');
  const qAfterT3 = document.getElementById('quick-pills')._children;
  assert(qAfterT3.filter(b => b.className.includes('qactive')).length === 1, 'expected strictly 1 active quick pill after T3');
  assert(qAfterT3[1].className.includes('qactive'), 'expected hard-t3-direct pill active');

  // Unchecking T3 toggle clears complex override and restores daily-golden active pill
  document.getElementById('t3-direct-toggle').checked = false;
  document.getElementById('t3-direct-toggle').dispatch('change');
  clearTimeout(timer);
  assert(!draft.config.modes['flash-all'], 'unchecking T3 toggle should clear flash-all override');
  assert(document.getElementById('quick-pills')._children[0].className.includes('qactive'), 'expected daily-golden restored');

  // Advanced mode reveals everything and opens editor
  document.getElementById('view-advanced').click();
  assert(viewMode === 'advanced', 'view-advanced should switch viewMode');
  assert(!document.getElementById('wiz-step-1').hidden && !document.getElementById('wiz-step-2').hidden && !document.getElementById('wiz-step-3').hidden, 'all steps visible in advanced mode');
  assert(!document.getElementById('editor').hidden && document.getElementById('editor').open === true, 'editor visible and expanded in advanced mode');

  // Telemetry tab switches cleanly
  document.getElementById('tab-telemetry').click();
  assert(document.getElementById('panel-config').hidden && !document.getElementById('panel-telemetry').hidden, 'telemetry tab toggle failed');
  document.getElementById('tab-config').click();
  assert(!document.getElementById('panel-config').hidden && document.getElementById('panel-telemetry').hidden, 'config tab restore failed');

  // T3 preview diff must highlight ONLY complex (never false-positive on worker T0/T1/T2!)
  const rSame = await (await fetch('/api/preview?token=test-token', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({mode: 'flash-all', config: state.active.config})
  })).json();
  renderPreview(rSame.rows);
  assert(document.getElementById('routes')._children.filter(c => c.className.includes('route-changed')).length === 0, 'identical config must have 0 changed routes');
  const t3Cfg = clone(state.active.config);
  t3Cfg.modes = {'flash-all': {complex: {model: 'mac/group/coding-main', reasoning: 'high'}}};
  const rT3 = await (await fetch('/api/preview?token=test-token', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({mode: 'flash-all', config: t3Cfg})
  })).json();
  renderPreview(rT3.rows);
  const chRoutes = document.getElementById('routes')._children.filter(c => c.className.includes('route-changed'));
  assert(chRoutes.length === 1, 'T3-direct must change strictly 1 route, got ' + chRoutes.length);

  // desktop_app string path must display filename, NEVER undefined
  state.desktop_sync = {
    installed_version: '0.1.0-dev.36',
    desktop_dir: 'C:\\\\Users\\\\admin\\\\Desktop',
    desktop_app: 'C:\\\\Users\\\\admin\\\\Desktop\\\\TS-Dispatch-Config-v0.1.0-dev.36.exe',
    desktop_synced: true,
    can_sync_or_upgrade: false,
  };
  renderSkillBar();
  assert(!document.getElementById('skill-detail').textContent.includes('undefined'), 'desktop_app rendered undefined!');
  assert(document.getElementById('skill-detail').textContent.includes('TS-Dispatch-Config-v0.1.0-dev.36.exe'), 'desktop exe filename missing');
  assert(!document.getElementById('sync-desktop').hidden, 'verify desktop button should stay accessible');

  // v35 Wizard Save Only -> stays in wizard Step 3, creates personal profile & shows toast
  const waitIdle = async () => {
    const start = Date.now();
    while (busy) {
      if (Date.now() - start > 4000) throw new Error('timed out waiting for busy=false; status=' + document.getElementById('status').textContent);
      await new Promise(r => setTimeout(r, 25));
    }
  };
  document.getElementById('view-wizard').click();
  setWizardStep(3);
  document.getElementById('wiz-save-btn').click();
  assert(!document.getElementById('save-box').hidden, 'wiz-save-btn must open inline save-box');
  document.getElementById('quick-save-name').value = '我的快速验证方案';
  document.getElementById('quick-save-only').click();
  await waitIdle();
  clearTimeout(timer);
  const savedProf = state.profiles.find(p => !p.builtin && p.name === '我的快速验证方案');
  assert(!!savedProf, 'quick-save-only must persist profile to state.profiles; status=' + document.getElementById('status').textContent);
  assert(selected === savedProf.id && viewMode === 'wizard' && wizStep === 3, 'quick-save-only must stay in wizard Step 3 on saved profile');
  assert(!document.getElementById('quick-save-update').hidden && !document.getElementById('quick-delete').hidden, 'personal controls must reveal after save');
  assert(!document.getElementById('toast').hidden && document.getElementById('toast').textContent.includes('我的快速验证方案'), 'floating toast must appear after save');

  // v35 Quick-scene click must NOT mutate personal profile draft
  const beforePersonalMode = drafts.get(savedProf.id).mode;
  document.getElementById('quick-pills')._children[1].click();
  clearTimeout(timer);
  assert(selected === 'builtin:flash-all', 'quick scene must switch selected to builtin:flash-all');
  assert(drafts.get(savedProf.id).mode === beforePersonalMode, 'quick scene must never mutate personal draft');

  // v35 Step 3 runtime controls two-way sync + Save & Apply
  choose(savedProf.id);
  clearTimeout(timer);
  document.getElementById('wiz-sandbox-mode').value = 'danger-full-access';
  document.getElementById('wiz-sandbox-mode').dispatch('change');
  document.getElementById('wiz-auto-review').value = 'off';
  document.getElementById('wiz-auto-review').dispatch('change');
  document.getElementById('wiz-gate-profile').value = 'strict';
  document.getElementById('wiz-gate-profile').dispatch('change');
  clearTimeout(timer);
  assert(document.getElementById('sandbox-mode').value === 'danger-full-access', 'wiz-sandbox-mode must sync to advanced');
  assert(document.getElementById('auto-review').value === 'off', 'wiz-auto-review must sync to advanced');
  assert(document.getElementById('gate-profile').value === 'strict', 'wiz-gate-profile must sync to advanced');
  document.getElementById('wiz-save-btn').click();
  document.getElementById('quick-save-and-apply').click();
  await waitIdle();
  clearTimeout(timer);
  assert(state.active.config.sandbox_mode === 'danger-full-access' && state.active.config.auto_review === false && state.active.config.default_gate_profile === 'strict', 'save-and-apply must activate runtime choices; status=' + document.getElementById('status').textContent);

  // v35 P2-19: Custom non-standard T3 model label (must update #selected-name via live change event too)
  choose('builtin:flash-all');
  clearTimeout(timer);
  document.getElementById('complex-model').value = 'gpt-6-astra';
  document.getElementById('complex-model').dispatch('change');
  clearTimeout(timer);
  assert(document.getElementById('selected-name').textContent.includes('已自定义 T3 模型'), 'P2-19: custom T3 title suffix missing on change');
  const activeTag = document.getElementById('combos')._children.find(c => c.className.includes('active-combo'))._children[0]._children[1].textContent;
  assert(activeTag === '自定义 T3', 'P2-19: expected 自定义 T3 tag, got ' + activeTag);

  // v35 P2-20: Disabling T3-direct preserves manually configured complex.reasoning === 'high'
  choose('builtin:flash-all');
  drafts.delete('builtin:flash-all');
  choose('builtin:flash-all');
  clearTimeout(timer);
  draft.config.modes = {'flash-all': {complex: {reasoning: 'high'}}};
  fill();
  document.getElementById('t3-direct-toggle').checked = true;
  document.getElementById('t3-direct-toggle').dispatch('change');
  assert(draft.config.modes['flash-all'].complex.model === draft.config.standard_model, 'enabling T3 direct must set standard_model');
  document.getElementById('t3-direct-toggle').checked = false;
  document.getElementById('t3-direct-toggle').dispatch('change');
  clearTimeout(timer);
  assert(draft.config.modes['flash-all'] && draft.config.modes['flash-all'].complex && draft.config.modes['flash-all'].complex.reasoning === 'high', 'P2-20: disabling T3 direct must preserve manual complex.reasoning=high');

  // v35 3-way Hub switch in Telemetry tab AND Advanced #hub-mode=custom -> path -> apply (P1-1 regression)
  document.getElementById('tele-hub-mode').value = 'off';
  document.getElementById('tele-hub-mode').dispatch('change');
  document.getElementById('tele-hub-apply').click();
  await waitIdle();
  clearTimeout(timer);
  assert(state.active.config.hub_dir === 'off', 'tele-hub-apply off must persist hub_dir=off; status=' + document.getElementById('status').textContent);

  document.getElementById('tele-hub-mode').value = 'auto';
  document.getElementById('tele-hub-mode').dispatch('change');
  document.getElementById('tele-hub-apply').click();
  await waitIdle();
  clearTimeout(timer);
  assert(!state.active.config.hub_dir, 'tele-hub-apply auto must clear hub_dir');

  document.getElementById('view-advanced').click();
  document.getElementById('hub-mode').value = 'custom';
  document.getElementById('hub-mode').dispatch('change');
  clearTimeout(timer);
  assert(document.getElementById('hub-mode').value === 'custom', 'P1-1: Advanced hub-mode=custom must not snap back to auto');
  assert(!document.getElementById('hub-dir-field').hidden, 'P1-1: Advanced hub-dir-field must be visible when custom selected');
  document.getElementById('hub-dir').value = CUSTOM_HUB;
  document.getElementById('hub-dir').dispatch('input');
  clearTimeout(timer);
  document.getElementById('apply').click();
  await waitIdle();
  clearTimeout(timer);
  assert(state.active.config.hub_dir === CUSTOM_HUB, 'P1-1: applying custom hub-dir must persist; status=' + document.getElementById('status').textContent);

  // R12 P1: OpenAI preset & openai-native combo must set provider='openai', while Magpie preset/combo clears it
  document.getElementById('preset-openai').click();
  clearTimeout(timer);
  assert(draft.config.provider === 'openai', 'R12: #preset-openai must set provider=openai');
  document.getElementById('preset-magpie').click();
  clearTimeout(timer);
  assert(!draft.config.provider, 'R12: #preset-magpie must clear provider back to auto');
  const oaiCombo = (state.combos || []).find(c => c.id === 'openai-native');
  const magCombo = (state.combos || []).find(c => c.id === 'magpie-triangle');
  assert(oaiCombo && magCombo, 'expected openai-native and magpie-triangle combos');
  applyCombo(oaiCombo);
  clearTimeout(timer);
  assert(draft.config.provider === 'openai', 'R12: openai-native combo must set provider=openai');
  applyCombo(magCombo);
  clearTimeout(timer);
  assert(!draft.config.provider, 'R12: magpie-triangle combo must clear provider back to auto');

  // R13/R14 P1: Automatic T3-direct keeps reasoning implicit (auto, resolved to high/medium in role_route)
  // so switching to a medium-only combo stays valid, while saved manual 'high' survives profile reload + toggle/combo switch.
  state.model_catalog.push({id: 'vendor/medium-only', label: 'Medium Only', provider: 'magpie', efforts: ['low', 'medium']});
  state.models.push('vendor/medium-only');
  drafts.delete('builtin:flash-all');
  choose('builtin:flash-all', {silent: true});
  applyCombo(magCombo);
  document.getElementById('t3-direct-toggle').checked = true;
  document.getElementById('t3-direct-toggle').dispatch('change');
  clearTimeout(timer);
  assert(!draft.config.modes['flash-all'].complex.reasoning, 'R14: auto T3-direct must not inject synthetic explicit reasoning');
  const medCombo = {
    id: 'synthetic-medium',
    name: 'Medium Combo',
    fast_model: magCombo.fast_model,
    standard_model: 'vendor/medium-only',
    strong_model: magCombo.strong_model,
    single_model: 'vendor/medium-only',
    mode_overrides: {},
  };
  applyCombo(medCombo);
  clearTimeout(timer);
  assert(draft.config.modes['flash-all'].complex.model === 'vendor/medium-only', 'R14: T3 direct model should follow new standard_model');
  assert(!draft.config.modes['flash-all'].complex.reasoning, 'R14: auto T3 effort must remain implicit across combo switch');

  // R14 Bullet 1 reload test: save manual high + T3-direct profile, clear drafts, reload via choose(), then toggle off & switch combo
  const manualProfRes = await api('/api/profiles', {
    name: 'R14 Manual T3 High',
    mode: 'flash-all',
    config: {
      fast_model: magCombo.fast_model,
      standard_model: magCombo.standard_model,
      strong_model: magCombo.strong_model,
      single_model: magCombo.single_model,
      modes: {'flash-all': {complex: {model: magCombo.standard_model, reasoning: 'high'}}},
    },
  });
  state = manualProfRes.state;
  state.model_catalog.push({id: 'vendor/medium-only', label: 'Medium Only', provider: 'magpie', efforts: ['low', 'medium']});
  state.models.push('vendor/medium-only');
  const manualPid = manualProfRes.profile.id;
  drafts.clear();
  choose(manualPid, {silent: true});
  clearTimeout(timer);
  document.getElementById('t3-direct-toggle').checked = false;
  document.getElementById('t3-direct-toggle').dispatch('change');
  clearTimeout(timer);
  assert(
    draft.config.modes['flash-all'] && draft.config.modes['flash-all'].complex && draft.config.modes['flash-all'].complex.reasoning === 'high',
    'R14 reload: disabling T3 direct after reloading saved profile must preserve manual high'
  );
  document.getElementById('t3-direct-toggle').checked = true;
  document.getElementById('t3-direct-toggle').dispatch('change');
  applyCombo(medCombo);
  clearTimeout(timer);
  assert(
    draft.config.modes['flash-all'].complex.reasoning === 'high',
    'R14 reload: combo switch after reload must not overwrite manual high to medium'
  );
  // v37: Effort dropdown for medium-only target filters out unsupported efforts while keeping active out-of-range 'high' visible as unsupported,
  // and switching combo reconciles unsupported 'max' in inactive mode ('single-model').
  const compOpts = document.getElementById('complex-reasoning').options.map(o => o.value);
  assert(
    compOpts.includes('auto') && compOpts.includes('low') && compOpts.includes('medium') && compOpts.includes('high') && !compOpts.includes('max'),
    'v37: expected filtered effort options with out-of-range high fallback, got ' + JSON.stringify(compOpts)
  );
  const hiOpt = document.getElementById('complex-reasoning').options.find(o => o.value === 'high');
  assert(hiOpt && hiOpt.textContent.includes('当前模型不支持'), 'v37: out-of-range manual effort must be marked unsupported');
  draft.config.modes['single-model'] = {complex: {reasoning: 'max'}};
  applyCombo(medCombo);
  clearTimeout(timer);
  assert(
    draft.config.modes['single-model'].complex.reasoning === 'medium',
    'v37: combo switch must reconcile unsupported inactive-mode effort (max -> medium)'
  );
  document.getElementById('complex-reasoning').value = 'auto';
  document.getElementById('complex-reasoning').dispatch('change');
  clearTimeout(timer);
  const compAutoOpts = document.getElementById('complex-reasoning').options.map(o => o.value);
  assert(
    JSON.stringify(compAutoOpts) === JSON.stringify(['auto', 'low', 'medium']),
    'v37: filtered effort options without out-of-range selection must only offer auto/low/medium, got ' + JSON.stringify(compAutoOpts)
  );
  await api('/api/delete', {id: manualPid});
  process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
"""
        )
        cp = __import__("subprocess").run(
            [node_bin, "-"],
            input=harness,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
            check=False,
        )
        self.assertEqual(cp.returncode, 0, msg=cp.stderr)

    def test_live_magpie_cli_discovery_and_one_click_connect_endpoint(self):
        home = Path(self.temp.name)
        fake_py = home / "fake_magpie.py"
        fake_py.write_text(
            "import json, os, pathlib, sys\n"
            "args = sys.argv[1:]\n"
            "home = pathlib.Path(os.environ['CODEX_HOME'])\n"
            "if args[:2] == ['models', 'codex']:\n"
            "    print('  Routing groups')\n"
            "    print('  deepseek/deepseek-v4.1-flash  DeepSeek Flash  low/medium/high')\n"
            "    print('  kimi/k3.1-pro  Kimi K3.1 Pro  medium/high')\n"
            "    print('  anthropic/claude-opus-5-5  Claude Opus 5.5  high/xhigh')\n"
            "    print('  http://127.0.0.1:3425/v1')\n"
            "elif args[:1] == ['sync']:\n"
            "    print('synced')\n"
            "elif args == ['codex']:\n"
            "    if (home / 'config.toml').is_file():\n"
            "        print('  Codex  kimi/k3.1-pro  ·  effort high  ~/.codex/config.toml')\n"
            "    else:\n"
            "        print('  Codex  not connected')\n"
            "elif len(args) == 2 and args[0] == 'codex':\n"
            "    (home / 'config.toml').write_text('model_provider = \"magpie\"\\nmodel_catalog_json = \"magpie-models.json\"\\n', encoding='utf-8')\n"
            "    if (home / 'empty_catalog.flag').is_file():\n"
            "        (home / 'magpie-models.json').write_text(json.dumps({'models': []}), encoding='utf-8')\n"
            "        print('connected empty')\n"
            "        sys.exit(0)\n"
            "    kimi_effs = [{'effort': 'low'}, {'effort': 'medium'}] if (home / 'narrow_kimi.flag').is_file() else [{'effort': 'medium'}, {'effort': 'high'}]\n"
            "    (home / 'magpie-models.json').write_text(json.dumps({'models': [\n"
            "        {'slug': 'deepseek/deepseek-v4.1-flash', 'display_name': 'DeepSeek Flash', 'visibility': 'list', 'supported_reasoning_levels': [{'effort': 'low'}, {'effort': 'medium'}, {'effort': 'high'}]},\n"
            "        {'slug': 'kimi/k3.1-pro', 'display_name': 'Kimi K3.1 Pro', 'visibility': 'list', 'supported_reasoning_levels': kimi_effs},\n"
            "        {'slug': 'anthropic/claude-opus-5-5', 'display_name': 'Claude Opus 5.5', 'visibility': 'list', 'supported_reasoning_levels': [{'effort': 'high'}, {'effort': 'xhigh'}]},\n"
            "    ]}), encoding='utf-8')\n"
            "    print('connected', args[1])\n",
            encoding="utf-8",
        )
        if os.name == "nt":
            wrapper = home / "fake_magpie.cmd"
            wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{fake_py}" %*\r\n', encoding="utf-8")
        else:
            wrapper = home / "fake_magpie.sh"
            wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fake_py}" "$@"\n', encoding="utf-8")
            wrapper.chmod(0o755)

        with mock.patch.dict(os.environ, {"MDD_MAGPIE_EXE": str(wrapper)}):
            self.ui.codex_runtime._clear_magpie_cli_cache()
            with urllib.request.urlopen(f"{self.base}/api/state?token=test-token", timeout=15) as resp:
                st = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(st["channel"]["magpie_cli_installed"])
            self.assertFalse(st["channel"]["magpie_codex_connected"])
            # P1-1: Unconnected Magpie CLI must NOT mark Codex as routed to Magpie or inject Magpie slugs into defaults.
            self.assertFalse(st["channel"]["magpie_active"])
            self.assertEqual(
                self.ui.codex_runtime.validate_config({})["standard_model"],
                self.ui.codex_runtime.default_slot_models("openai")["standard_model"],
            )
            self.assertEqual(st["channel"]["discovered_count"], 3)
            self.assertEqual(st["channel"]["magpie_gateway_url"], "http://127.0.0.1:3425/v1")
            self.assertTrue(
                {"deepseek/deepseek-v4.1-flash", "kimi/k3.1-pro", "anthropic/claude-opus-5-5"}.issubset(
                    set(st["models"])
                )
            )
            self.assertNotIn("mac/group/coding-fast", st["models"])
            self.assertEqual(st["presets"]["magpie"]["fast_model"], "deepseek/deepseek-v4.1-flash")
            self.assertEqual(st["presets"]["magpie"]["standard_model"], "kimi/k3.1-pro")
            self.assertEqual(st["presets"]["magpie"]["strong_model"], "anthropic/claude-opus-5-5")

            # Round-3 P1-1: CLI/dispatch validation must fail closed on unconnected CLI-only slugs (never auto-probe CLI),
            # while UI /api/preview can preview live-discovered Magpie models before connecting.
            with self.assertRaises(self.ui.codex_runtime.ConfigError):
                self.ui.codex_runtime.validate_model("kimi/k3.1-pro")
            req_prev = urllib.request.Request(
                f"{self.base}/api/preview?token=test-token",
                data=json.dumps({
                    "mode": "flash-all",
                    "config": {
                        "fast_model": "deepseek/deepseek-v4.1-flash",
                        "standard_model": "kimi/k3.1-pro",
                        "strong_model": "anthropic/claude-opus-5-5",
                        "single_model": "kimi/k3.1-pro",
                    },
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_prev, timeout=20) as resp:
                prev_data = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(any(r["model"] == "kimi/k3.1-pro" for r in prev_data["rows"]))

            # R8 Bullet 1: Pre-connect /api/preview must align auto efforts to CLI-advertised capabilities
            # (anthropic/claude-opus-5-5 only advertises high/xhigh) and reject incompatible explicit efforts.
            prev_single = self.post_json(
                "/api/preview",
                {
                    "mode": "single-model",
                    "config": {
                        "fast_model": "deepseek/deepseek-v4.1-flash",
                        "standard_model": "kimi/k3.1-pro",
                        "strong_model": "anthropic/claude-opus-5-5",
                        "single_model": "anthropic/claude-opus-5-5",
                    },
                },
                timeout=20,
            )
            self.assertEqual({r["reasoning"] for r in prev_single["rows"]}, {"high"})
            with self.assertRaises(urllib.error.HTTPError) as bad_prev:
                self.post_json(
                    "/api/preview",
                    {
                        "mode": "single-model",
                        "config": {
                            "fast_model": "deepseek/deepseek-v4.1-flash",
                            "standard_model": "kimi/k3.1-pro",
                            "strong_model": "anthropic/claude-opus-5-5",
                            "single_model": "anthropic/claude-opus-5-5",
                            "modes": {"single-model": {"coordinator": {"reasoning": "low"}}},
                        },
                    },
                    timeout=20,
                )
            self.assertEqual(bad_prev.exception.code, 400)
            bad_prev.exception.close()

            # P1-2: Refreshing models (even if stale magpie-models.json exists) MUST NOT silently write config.toml.
            (home / "magpie-models.json").write_text(json.dumps({"models": []}), encoding="utf-8")
            req_ref = urllib.request.Request(
                f"{self.base}/api/refresh-models?token=test-token",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_ref, timeout=20) as resp:
                ref = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(ref["magpie_sync"]["ok"])
            self.assertFalse((home / "config.toml").exists())

            req = urllib.request.Request(
                f"{self.base}/api/connect-magpie?token=test-token",
                data=json.dumps({"sync": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                conn = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(conn["connected"]["ok"])
            self.assertEqual(conn["connected"]["target_model"], "kimi/k3.1-pro")
            self.assertTrue(conn["state"]["channel"]["magpie_active"])
            self.assertTrue(conn["state"]["channel"]["magpie_codex_connected"])
            self.assertEqual(
                set(conn["state"]["models"]),
                {"deepseek/deepseek-v4.1-flash", "kimi/k3.1-pro", "anthropic/claude-opus-5-5"},
            )
            self.assertEqual(self.ui.codex_runtime.validate_config({})["standard_model"], "kimi/k3.1-pro")
            self.assertTrue((home / "config.toml").is_file())
            self.assertTrue((home / "magpie-models.json").is_file())

            # P1-2: Refreshing after connect also MUST preserve user's config.toml untouched.
            (home / "config.toml").write_text(
                'model_provider = "magpie"\nmodel = "custom-pinned"\nmodel_catalog_json = "magpie-models.json"\n',
                encoding="utf-8",
            )
            with urllib.request.urlopen(req_ref, timeout=20) as resp:
                _ref2 = json.loads(resp.read().decode("utf-8"))
            self.assertIn('model = "custom-pinned"', (home / "config.toml").read_text(encoding="utf-8"))

            # P1-5: Saving a personal preset with a CLI/catalog model must remain readable & deletable even if model later disappears.
            saved_p = self.post_json(
                "/api/profiles",
                {
                    "name": "临时 Magpie 方案",
                    "mode": "flash-all",
                    "config": {
                        "fast_model": "deepseek/deepseek-v4.1-flash",
                        "standard_model": "kimi/k3.1-pro",
                        "strong_model": "anthropic/claude-opus-5-5",
                        "single_model": "kimi/k3.1-pro",
                    },
                },
            )
            pid = saved_p["profile"]["id"]
            (home / "magpie-models.json").unlink()
            (home / "config.toml").unlink()
        # With MDD_MAGPIE_EXE unset and Magpie offline, UI state & delete must still work cleanly!
        # Also verify offline active vendor model in dispatch.json does NOT 500 GET /api/state (P1-5).
        (home / "dispatch.json").write_text(
            json.dumps({
                "fast_model": "deepseek/deepseek-v4.1-flash",
                "standard_model": "kimi/k3.1-pro",
                "strong_model": "anthropic/claude-opus-5-5",
                "single_model": "kimi/k3.1-pro",
                "modes": {},
                "sandbox_mode": "workspace-write",
            }),
            encoding="utf-8",
        )
        self.ui.codex_runtime._clear_magpie_cli_cache()
        st_offline = self.get_json("/api/state")
        self.assertEqual(st_offline["active"]["config"]["standard_model"], "kimi/k3.1-pro")
        self.assertTrue(any(p["id"] == pid for p in st_offline["profiles"]))
        self.post_json("/api/delete", {"id": pid})
        st_deleted = self.get_json("/api/state")
        self.assertFalse(any(p["id"] == pid for p in st_deleted["profiles"]))

        # Unconnected single-model Apply connects Codex using single_model
        with mock.patch.dict(os.environ, {"MDD_MAGPIE_EXE": str(wrapper.resolve())}):
            self.ui.codex_runtime._clear_magpie_cli_cache()
            req_apply = urllib.request.Request(
                f"{self.base}/api/apply?token=test-token",
                data=json.dumps({
                    "id": "current",
                    "mode": "single-model",
                    "config": {
                        "fast_model": "deepseek/deepseek-v4.1-flash",
                        "standard_model": "kimi/k3.1-pro",
                        "strong_model": "anthropic/claude-opus-5-5",
                        "single_model": "anthropic/claude-opus-5-5",
                    },
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_apply, timeout=20) as resp:
                ap = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(ap["magpie_connected"]["target_model"], "anthropic/claude-opus-5-5")
            self.assertEqual(ap["state"]["active"]["config"]["single_model"], "anthropic/claude-opus-5-5")

            # Already-wired stale-catalog Apply refreshes magpie-models.json while preserving config.toml byte-for-byte
            pinned_toml = (
                'model_provider = "magpie"\n'
                'model = "kimi/k3.1-pro"\n'
                'model_catalog_json = "magpie-models.json"\n'
                '# keep-my-comment\n'
            )
            (home / "config.toml").write_text(pinned_toml, encoding="utf-8")
            (home / "magpie-models.json").write_text(
                json.dumps({"models": [{"slug": "deepseek/deepseek-v4.1-flash", "visibility": "list"}]}),
                encoding="utf-8",
            )
            self.ui.codex_runtime._clear_magpie_cli_cache()
            with urllib.request.urlopen(req_apply, timeout=20) as resp:
                ap_refresh = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(ap_refresh["state"]["active"]["config"]["single_model"], "anthropic/claude-opus-5-5")
            self.assertEqual((home / "config.toml").read_text(encoding="utf-8"), pinned_toml)

            # R8 Bullet 2: Stale-catalog Apply with explicit combo reasoning ('high') when refreshed magpie-models.json
            # narrows kimi/k3.1-pro to ['low', 'medium'] must reconcile to 'medium', preserve config.toml, and route cleanly.
            (home / "narrow_kimi.flag").write_text("1", encoding="utf-8")
            (home / "magpie-models.json").write_text(
                json.dumps({"models": [{"slug": "deepseek/deepseek-v4.1-flash", "visibility": "list"}]}),
                encoding="utf-8",
            )
            self.ui.codex_runtime._clear_magpie_cli_cache()
            ap_narrow = self.post_json(
                "/api/apply",
                {
                    "id": "current",
                    "mode": "flash-all",
                    "config": {
                        "fast_model": "deepseek/deepseek-v4.1-flash",
                        "standard_model": "kimi/k3.1-pro",
                        "strong_model": "anthropic/claude-opus-5-5",
                        "single_model": "kimi/k3.1-pro",
                        "modes": {
                            "flash-all": {"complex": {"model": "kimi/k3.1-pro", "reasoning": "high"}},
                            "single-model": {"reviewer": {"model": "anthropic/claude-opus-5-5", "reasoning": "high"}},
                        },
                    },
                },
                timeout=20,
            )
            self.assertEqual(
                ap_narrow["state"]["active"]["config"]["modes"]["flash-all"]["complex"]["reasoning"],
                "medium",
            )
            self.assertEqual((home / "config.toml").read_text(encoding="utf-8"), pinned_toml)
            self.assertEqual(
                self.ui.codex_runtime.role_route("complex", "flash-all", "T3", config=self.ui.codex_runtime.load_config()),
                ("kimi/k3.1-pro", 120, "medium"),
            )
            (home / "narrow_kimi.flag").unlink(missing_ok=True)

            # R8 Bullet 3: Already-connected Apply with incompatible explicit effort in a non-active mode
            # must fail closed (HTTP 400) and never persist an unusable dispatch.json.
            before_dispatch = (home / "dispatch.json").read_text(encoding="utf-8")
            with self.assertRaises(urllib.error.HTTPError) as bad_apply:
                self.post_json(
                    "/api/apply",
                    {
                        "id": "current",
                        "mode": "tier",
                        "config": {
                            "fast_model": "deepseek/deepseek-v4.1-flash",
                            "standard_model": "kimi/k3.1-pro",
                            "strong_model": "anthropic/claude-opus-5-5",
                            "single_model": "kimi/k3.1-pro",
                            "modes": {
                                "single-model": {
                                    "reviewer": {"model": "anthropic/claude-opus-5-5", "reasoning": "low"}
                                }
                            },
                        },
                    },
                    timeout=20,
                )
            self.assertEqual(bad_apply.exception.code, 400)
            bad_apply.exception.close()
            self.assertEqual((home / "dispatch.json").read_text(encoding="utf-8"), before_dispatch)

            # R9/R10 P1: If rollback of config.toml/magpie-models.json fails with OSError (including temp cleanup)
            # after a failed Apply, /api/apply must surface both target and temporary-file failures explicitly.
            (home / "magpie-models.json").write_text(
                json.dumps({"models": [{"slug": "deepseek/deepseek-v4.1-flash", "visibility": "list"}]}),
                encoding="utf-8",
            )
            self.ui.codex_runtime._clear_magpie_cli_cache()
            real_replace = self.ui.os.replace
            real_unlink = self.ui.os.unlink
            fail_restore_state = {"after_save_err": False}
            leaked_tmps: list[Path] = []

            def _flaky_replace(src, dst):
                if fail_restore_state["after_save_err"] and Path(dst).name in ("config.toml", "magpie-models.json"):
                    raise PermissionError("locked during rollback")
                return real_replace(src, dst)

            def _flaky_unlink(path_obj):
                p = Path(path_obj)
                if fail_restore_state["after_save_err"] and p.name.endswith(".tmp"):
                    leaked_tmps.append(p)
                    raise PermissionError("locked temp during rollback")
                return real_unlink(path_obj)

            def _boom_save(*_a, **_kw):
                fail_restore_state["after_save_err"] = True
                raise OSError("disk full on save")

            try:
                with mock.patch.object(self.ui, "_save_configuration", side_effect=_boom_save), mock.patch.object(
                    self.ui.os, "replace", side_effect=_flaky_replace
                ), mock.patch.object(self.ui.os, "unlink", side_effect=_flaky_unlink):
                    with self.assertRaises(urllib.error.HTTPError) as rb_err:
                        self.post_json(
                            "/api/apply",
                            {
                                "id": "current",
                                "mode": "single-model",
                                "config": {
                                    "fast_model": "deepseek/deepseek-v4.1-flash",
                                    "standard_model": "kimi/k3.1-pro",
                                    "strong_model": "anthropic/claude-opus-5-5",
                                    "single_model": "anthropic/claude-opus-5-5",
                                },
                            },
                            timeout=20,
                        )
                    self.assertEqual(rb_err.exception.code, 400)
                    rb_body = json.loads(rb_err.exception.read().decode("utf-8"))
                    rb_err.exception.close()
            finally:
                for lp in leaked_tmps:
                    lp.unlink(missing_ok=True)
            self.assertIn("原路由配置恢复未完成", rb_body["error"])
            self.assertIn("magpie-models.json", rb_body["error"])
            self.assertIn("config.toml（临时文件）", rb_body["error"])
            self.assertIn("magpie-models.json（临时文件）", rb_body["error"])
            (home / "config.toml").write_text(pinned_toml, encoding="utf-8")

            # R11 P1: /api/connect-magpie must fail closed and roll back config.toml & magpie-models.json
            # both when `magpie codex` exits 0 with an empty catalog AND when _local_state fails post-connect.
            (home / "config.toml").unlink(missing_ok=True)
            (home / "magpie-models.json").unlink(missing_ok=True)
            (home / "empty_catalog.flag").write_text("1", encoding="utf-8")
            self.ui.codex_runtime._clear_magpie_cli_cache()
            with self.assertRaises(urllib.error.HTTPError) as empty_conn_err:
                self.post_json("/api/connect-magpie", {"sync": False}, timeout=20)
            self.assertEqual(empty_conn_err.exception.code, 400)
            empty_conn_err.exception.close()
            self.assertFalse((home / "config.toml").exists())
            self.assertFalse((home / "magpie-models.json").exists())
            (home / "empty_catalog.flag").unlink(missing_ok=True)

            (home / "config.toml").write_text('model_provider = "openai"\n', encoding="utf-8")
            self.ui.codex_runtime._clear_magpie_cli_cache()
            with mock.patch.object(self.ui, "_local_state", side_effect=RuntimeError("unreadable profiles")):
                with self.assertRaises(urllib.error.HTTPError) as state_conn_err:
                    self.post_json("/api/connect-magpie", {"sync": False}, timeout=20)
                self.assertEqual(state_conn_err.exception.code, 400)
                state_conn_err.exception.close()
            self.assertEqual((home / "config.toml").read_text(encoding="utf-8"), 'model_provider = "openai"\n')
            self.assertFalse((home / "magpie-models.json").exists())
            (home / "config.toml").write_text(pinned_toml, encoding="utf-8")

            # Proxy-mode (openai_base_url + models_cache.json) Apply must recognize active models_cache.json,
            # preserve config.toml without invoking connect_or_sync_magpie, and fail closed if models_cache.json is stale!
            proxy_toml = (
                'openai_base_url = "http://127.0.0.1:3425/backend-api/codex"\n'
                'model = "kimi/k3.1-pro"\n'
            )
            (home / "config.toml").write_text(proxy_toml, encoding="utf-8")
            (home / "magpie-models.json").unlink(missing_ok=True)
            (home / "models_cache.json").write_text(
                json.dumps({
                    "fetched_at": "1970-01-01T00:00:00Z",
                    "models": [
                        {"slug": "deepseek/deepseek-v4.1-flash", "visibility": "list"},
                        {"slug": "kimi/k3.1-pro", "visibility": "list"},
                        {"slug": "anthropic/claude-opus-5-5", "visibility": "list"},
                    ],
                }),
                encoding="utf-8",
            )
            with mock.patch.object(
                self.ui.codex_runtime,
                "connect_or_sync_magpie",
                side_effect=AssertionError("proxy-mode with active models_cache.json must not call connect"),
            ):
                with urllib.request.urlopen(req_apply, timeout=20) as resp:
                    ap_proxy = json.loads(resp.read().decode("utf-8"))
            self.assertNotIn("magpie_connected", ap_proxy)
            self.assertEqual((home / "config.toml").read_text(encoding="utf-8"), proxy_toml)
            self.assertFalse((home / "magpie-models.json").exists())

            # Divergent stale models_cache.json + extra magpie-models.json must fail closed (matching model_check)
            (home / "models_cache.json").write_text(
                json.dumps({
                    "fetched_at": "1970-01-01T00:00:00Z",
                    "models": [{"slug": "deepseek/deepseek-v4.1-flash", "visibility": "list"}],
                }),
                encoding="utf-8",
            )
            (home / "magpie-models.json").write_text(
                json.dumps({"models": [{"slug": "anthropic/claude-opus-5-5", "visibility": "list"}]}),
                encoding="utf-8",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx_err:
                urllib.request.urlopen(req_apply, timeout=20)
            self.assertEqual(ctx_err.exception.code, 400)
            ctx_err.exception.close()
            self.assertEqual((home / "config.toml").read_text(encoding="utf-8"), proxy_toml)
            (home / "models_cache.json").unlink(missing_ok=True)
            (home / "magpie-models.json").unlink(missing_ok=True)

            # All-OpenAI Apply (including explicit provider=openai with a retained Magpie complex override)
            # must NOT trigger connect_or_sync_magpie AND must clear the incompatible Magpie override cleanly!
            (home / "models_cache.json").write_text(
                json.dumps({
                    "fetched_at": "2099-01-01T00:00:00Z",
                    "models": [
                        {"slug": "gpt-6-luna", "visibility": "list"},
                        {"slug": "gpt-6.1-sol", "visibility": "list"},
                        {"slug": "gpt-6-astra", "visibility": "list"},
                    ],
                }),
                encoding="utf-8",
            )
            with mock.patch.object(
                self.ui.codex_runtime,
                "connect_or_sync_magpie",
                side_effect=AssertionError("must not connect Magpie for all-OpenAI routes"),
            ):
                ap_oai = self.post_json(
                    "/api/apply",
                    {
                        "id": "current",
                        "mode": "flash-everything",
                        "config": {
                            "provider": "openai",
                            "fast_model": "gpt-6-luna",
                            "standard_model": "gpt-6.1-sol",
                            "strong_model": "gpt-6-astra",
                            "single_model": "gpt-6.1-sol",
                            "modes": {
                                "flash-all": {
                                    "complex": {"model": "kimi/k3.1-pro", "reasoning": "high"},
                                }
                            },
                        },
                    },
                )
            self.assertNotIn("magpie_connected", ap_oai)
            saved_oai_cfg = self.ui.codex_runtime.load_config()
            self.assertEqual(saved_oai_cfg.get("provider"), "openai")
            self.assertEqual(
                saved_oai_cfg["modes"]["flash-all"]["complex"]["model"],
                "auto",
            )
            self.assertEqual(
                saved_oai_cfg["modes"]["flash-all"]["complex"]["reasoning"],
                "high",
            )
            # R12 P1: Applying OpenAI preset on an already-connected Magpie host must route build_command
            # and resolve_catalog_path to provider='openai' (both with explicit provider='openai' and omitted provider).
            (home / "config.toml").write_text(
                'model_provider = "magpie"\nmodel_catalog_json = "magpie-models.json"\n',
                encoding="utf-8",
            )
            (home / "magpie-models.json").write_text(
                json.dumps({"models": [{"slug": "kimi/k3.1-pro", "visibility": "list"}]}),
                encoding="utf-8",
            )
            with mock.patch.object(
                self.ui.codex_runtime, "codex_executable", return_value="codex"
            ):
                self.assertEqual(self.ui.codex_runtime.resolve_provider(saved_oai_cfg), "openai")
                oai_cmd = self.ui.codex_runtime.build_command("gpt-6.1-sol", "medium")
                self.assertIn('model_provider="openai"', oai_cmd)
                self.assertNotIn('model_provider="magpie"', oai_cmd)
                # R12 + R18: Omitting explicit provider (provider="auto") on a Magpie-wired host whose
                # magpie-models.json lacks gpt-6* must fail closed instead of persisting an ambiguous config.
                with self.assertRaises(urllib.error.HTTPError) as auto_oai_err:
                    self.post_json(
                        "/api/apply",
                        {
                            "id": "current",
                            "mode": "tier",
                            "config": {
                                "fast_model": "gpt-6-luna",
                                "standard_model": "gpt-6.1-sol",
                                "strong_model": "gpt-6-astra",
                                "single_model": "gpt-6.1-sol",
                            },
                        },
                        timeout=20,
                    )
                self.assertEqual(auto_oai_err.exception.code, 400)
                auto_oai_err.exception.close()
                # R18 P1: When Magpie serves OpenAI-named models (gpt-6-luna, gpt-6-astra) and an unused
                # mode has a stale gpt-6.1-sol override absent from magpie-models.json, provider="auto"
                # must stay pinned to "magpie" rather than silently bypassing Magpie to "openai".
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
                        "modes": {"tier": {"worker": {"model": "gpt-6.1-sol", "reasoning": "medium"}}},
                    }),
                    encoding="utf-8",
                )
                stale_mag_cfg = self.ui.codex_runtime.load_config(strict_models=False)
                self.assertEqual(self.ui.codex_runtime.resolve_provider(stale_mag_cfg), "magpie")
                mag_cmd_auto = self.ui.codex_runtime.build_command("gpt-6-luna", "medium")
                self.assertIn('model_provider="magpie"', mag_cmd_auto)
                self.assertNotIn('model_provider="openai"', mag_cmd_auto)
            (home / "models_cache.json").unlink(missing_ok=True)
            cat_oai, kind_oai = self.ui.codex_runtime.resolve_catalog_path(provider="openai")
            self.assertEqual(cat_oai.name, "models_cache.json")
            self.assertEqual(kind_oai, "openai")

            # R17 P1 #2: Custom model_catalog_json + CLI-only model in an inactive slot (strong_model while
            # mode=flash-everything) must still trigger catalog refresh, update custom-magpie.json, preserve
            # config.toml byte-for-byte, and clean up stray magpie-models.json.
            custom_toml = (
                'model_provider = "magpie"\n'
                'model_catalog_json = "custom-magpie.json"\n'
                'model = "kimi/k3.1-pro"\n'
                '# keep-custom-catalog-comment\n'
            )
            (home / "config.toml").write_text(custom_toml, encoding="utf-8")
            (home / "magpie-models.json").unlink(missing_ok=True)
            (home / "custom-magpie.json").write_text(
                json.dumps({
                    "models": [
                        {"slug": "deepseek/deepseek-v4.1-flash", "visibility": "list"},
                        {"slug": "kimi/k3.1-pro", "visibility": "list"},
                    ]
                }),
                encoding="utf-8",
            )
            self.ui.codex_runtime._clear_magpie_cli_cache()
            ap_custom_cat = self.post_json(
                "/api/apply",
                {
                    "id": "current",
                    "mode": "flash-everything",
                    "config": {
                        "fast_model": "deepseek/deepseek-v4.1-flash",
                        "standard_model": "kimi/k3.1-pro",
                        "strong_model": "anthropic/claude-opus-5-5",
                        "single_model": "kimi/k3.1-pro",
                    },
                },
                timeout=20,
            )
            self.assertEqual(
                ap_custom_cat["state"]["active"]["config"]["strong_model"],
                "anthropic/claude-opus-5-5",
            )
            self.assertEqual((home / "config.toml").read_text(encoding="utf-8"), custom_toml)
            self.assertFalse((home / "magpie-models.json").exists())
            refreshed_custom = json.loads((home / "custom-magpie.json").read_text(encoding="utf-8"))
            self.assertIn(
                "anthropic/claude-opus-5-5",
                [m["slug"] for m in refreshed_custom.get("models", [])],
            )

            # R17 P0: Post-save _local_state() failure during /api/apply must roll back dispatch.json,
            # dispatch-mode.json, dispatch-hub.json, AND config.toml byte-for-byte.
            (home / "dispatch-hub.json").write_text(
                json.dumps({"hub_dir": "off"}, ensure_ascii=False), encoding="utf-8"
            )
            orig_dispatch = (home / "dispatch.json").read_bytes()
            orig_mode = self.ui.dispatch_mode.MODE_FILE.read_bytes()
            orig_hub = (home / "dispatch-hub.json").read_bytes()
            orig_toml = (home / "config.toml").read_bytes()
            with mock.patch.object(self.ui, "_local_state", side_effect=RuntimeError("post-save boom")):
                with self.assertRaises(urllib.error.HTTPError) as post_err:
                    self.post_json(
                        "/api/apply",
                        {
                            "id": "current",
                            "mode": "tier",
                            "hub_dir_edited": True,
                            "config": {
                                "provider": "openai",
                                "fast_model": "gpt-6-luna",
                                "standard_model": "gpt-6.1-sol",
                                "strong_model": "gpt-6-astra",
                                "single_model": "gpt-6.1-sol",
                                "hub_dir": "",
                            },
                        },
                        timeout=20,
                    )
                self.assertEqual(post_err.exception.code, 400)
                post_err.exception.close()
            self.assertEqual((home / "dispatch.json").read_bytes(), orig_dispatch)
            self.assertEqual(self.ui.dispatch_mode.MODE_FILE.read_bytes(), orig_mode)
            self.assertEqual((home / "dispatch-hub.json").read_bytes(), orig_hub)
            self.assertEqual((home / "config.toml").read_bytes(), orig_toml)

        # Offline dynamic Magpie override (MDD_MAGPIE_EXE unset, config.toml & magpie-models.json absent)
        # must STILL be cleared to auto when applying provider=openai while preserving reasoning & prompt!
        (home / "config.toml").unlink(missing_ok=True)
        (home / "magpie-models.json").unlink(missing_ok=True)
        self.ui.codex_runtime._clear_magpie_cli_cache()
        ap_offline_oai = self.post_json(
            "/api/apply",
            {
                "id": "current",
                "mode": "tier",
                "config": {
                    "provider": "openai",
                    "fast_model": "gpt-6-luna",
                    "standard_model": "gpt-6.1-sol",
                    "strong_model": "gpt-6-astra",
                    "single_model": "gpt-6.1-sol",
                    "modes": {
                        "flash-all": {
                            "complex": {
                                "model": "kimi/k3.1-pro",
                                "reasoning": "high",
                                "prompt": "keep prompt",
                            },
                        }
                    },
                },
            },
        )
        self.assertEqual(ap_offline_oai["state"]["active"]["config"]["provider"], "openai")
        saved_offline_oai = self.ui.codex_runtime.load_config()
        self.assertEqual(saved_offline_oai["modes"]["flash-all"]["complex"]["model"], "auto")
        self.assertEqual(saved_offline_oai["modes"]["flash-all"]["complex"]["reasoning"], "high")
        self.assertEqual(saved_offline_oai["modes"]["flash-all"]["complex"]["prompt"], "keep prompt")

    def test_legacy_persisted_max_effort_reconciles_on_load_and_preview_scopes_to_active_mode(self):
        home = Path(self.temp.name)
        (home / "config.toml").write_text(
            'model_provider = "magpie"\nmodel_catalog_json = "magpie-models.json"\n',
            encoding="utf-8",
        )
        (home / "magpie-models.json").write_text(
            json.dumps({
                "models": [
                    {
                        "slug": "mac/group/coding-fast",
                        "display_name": "Fast",
                        "visibility": "list",
                        "supported_reasoning_levels": [
                            {"effort": "low"},
                            {"effort": "medium"},
                            {"effort": "high"},
                            {"effort": "xhigh"},
                            {"effort": "max"},
                        ],
                    },
                    {
                        "slug": "mac/group/coding-main",
                        "display_name": "Main",
                        "visibility": "list",
                        "supported_reasoning_levels": [{"effort": "medium"}, {"effort": "high"}],
                    },
                    {
                        "slug": "mac/group/coding-deep",
                        "display_name": "Deep",
                        "visibility": "list",
                        "supported_reasoning_levels": [{"effort": "low"}, {"effort": "high"}, {"effort": "max"}],
                    },
                ]
            }),
            encoding="utf-8",
        )
        # Reproduce real host dispatch.json: mode=tier with legacy single-model.complex.reasoning='max' on coding-main
        (home / "dispatch.json").write_text(
            json.dumps({
                "fast_model": "mac/group/coding-fast",
                "standard_model": "mac/group/coding-main",
                "strong_model": "mac/group/coding-deep",
                "single_model": "mac/group/coding-main",
                "modes": {
                    "single-model": {
                        "worker": {"model": "auto", "reasoning": "high"},
                        "complex": {"model": "auto", "reasoning": "max"},
                        "reviewer": {"model": "mac/group/coding-deep", "reasoning": "high"},
                    }
                },
                "sandbox_mode": "workspace-write",
            }),
            encoding="utf-8",
        )
        self.ui.dispatch_mode.set_mode("tier", note="profile:current")
        # Also seed a personal preset with legacy 'max' on coding-main AND a second preset combining
        # a legacy model alias (gpt-5.6-sol -> gpt-6.2-sol) with an out-of-range effort ('high' when
        # models_cache.json advertises only low/medium for gpt-6.2-sol).
        (home / "models_cache.json").write_text(
            json.dumps({
                "fetched_at": "2026-12-01T00:00:00Z",
                "models": [
                    {
                        "slug": "gpt-6-luna",
                        "visibility": "list",
                        "supported_reasoning_levels": [{"effort": "low"}, {"effort": "medium"}],
                    },
                    {
                        "slug": "gpt-6.2-sol",
                        "visibility": "list",
                        "supported_reasoning_levels": [{"effort": "low"}, {"effort": "medium"}],
                    },
                    {
                        "slug": "gpt-6-astra",
                        "visibility": "list",
                        "supported_reasoning_levels": [{"effort": "medium"}, {"effort": "high"}],
                    },
                ],
            }),
            encoding="utf-8",
        )
        (home / "dispatch-presets.json").write_text(
            json.dumps([
                {
                    "id": "a" * 32,
                    "name": "旧版单模型拉满",
                    "mode": "single-model",
                    "config": {
                        "fast_model": "mac/group/coding-fast",
                        "standard_model": "mac/group/coding-main",
                        "strong_model": "mac/group/coding-deep",
                        "single_model": "mac/group/coding-main",
                        "modes": {
                            "single-model": {
                                "complex": {"model": "auto", "reasoning": "max"},
                                "worker": {"model": "auto", "reasoning": "high"},
                            }
                        },
                        "sandbox_mode": "workspace-write",
                    },
                },
                {
                    "id": "b" * 32,
                    "name": "旧版别名加超限思考",
                    "mode": "single-model",
                    "config": {
                        "provider": "openai",
                        "fast_model": "gpt-5.6-luna",
                        "standard_model": "gpt-5.6-sol",
                        "strong_model": "gpt-6-astra",
                        "single_model": "gpt-5.6-sol",
                        "modes": {
                            "single-model": {
                                "complex": {"model": "auto", "reasoning": "high"},
                            }
                        },
                        "sandbox_mode": "workspace-write",
                    },
                },
            ]),
            encoding="utf-8",
        )

        st = self.get_json("/api/state")
        active_cfg = st["active"]["config"]
        self.assertEqual(active_cfg["modes"]["single-model"]["complex"]["reasoning"], "high")
        self.assertEqual(active_cfg["modes"]["single-model"]["worker"]["reasoning"], "high")
        pers = next(p for p in st["profiles"] if p["id"] == "a" * 32)
        self.assertEqual(pers["config"]["modes"]["single-model"]["complex"]["reasoning"], "high")
        self.assertEqual(pers["config"]["modes"]["single-model"]["worker"]["reasoning"], "high")
        pers_alias = next(p for p in st["profiles"] if p["id"] == "b" * 32)
        self.assertEqual(pers_alias["config"]["single_model"], "gpt-6.2-sol")
        self.assertEqual(pers_alias["config"]["modes"]["single-model"]["complex"]["reasoning"], "medium")
        ap_alias = self.post_json(
            "/api/apply",
            {"id": "b" * 32, "mode": "single-model", "config": pers_alias["config"]},
        )
        self.assertEqual(
            ap_alias["state"]["active"]["config"]["modes"]["single-model"]["complex"]["reasoning"],
            "medium",
        )

        # Startup /api/preview for both active 'tier' and 'single-model' must succeed cleanly
        prev_tier = self.post_json("/api/preview", {"mode": "tier", "config": active_cfg})
        self.assertTrue(prev_tier["rows"])
        prev_single = self.post_json("/api/preview", {"mode": "single-model", "config": active_cfg})
        self.assertTrue(prev_single["rows"])

        # Applying reconciled state persists valid 'high' cleanly
        ap = self.post_json("/api/apply", {"id": "current", "mode": "tier", "config": active_cfg})
        self.assertEqual(ap["state"]["active"]["config"]["modes"]["single-model"]["complex"]["reasoning"], "high")
        self.assertEqual(
            self.ui.codex_runtime.load_config()["modes"]["single-model"]["complex"]["reasoning"],
            "high",
        )

        # Direct /api/preview scopes strict effort checks to the previewed mode only,
        # while /api/preview on the invalid mode AND /api/apply across any mode still fail closed (400).
        bad_inactive_cfg = {
            "fast_model": "mac/group/coding-fast",
            "standard_model": "mac/group/coding-main",
            "strong_model": "mac/group/coding-deep",
            "single_model": "mac/group/coding-main",
            "modes": {"single-model": {"complex": {"model": "auto", "reasoning": "max"}}},
        }
        prev_scoped = self.post_json("/api/preview", {"mode": "tier", "config": bad_inactive_cfg})
        self.assertTrue(prev_scoped["rows"])
        with self.assertRaises(urllib.error.HTTPError) as bad_prev_err:
            self.post_json("/api/preview", {"mode": "single-model", "config": bad_inactive_cfg})
        self.assertEqual(bad_prev_err.exception.code, 400)
        bad_prev_err.exception.close()
        with self.assertRaises(urllib.error.HTTPError) as bad_apply_err:
            self.post_json("/api/apply", {"id": "current", "mode": "tier", "config": bad_inactive_cfg})
        self.assertEqual(bad_apply_err.exception.code, 400)
        bad_apply_body = json.loads(bad_apply_err.exception.read().decode("utf-8"))
        bad_apply_err.exception.close()
        self.assertIn("single-model/complex", bad_apply_body["error"])


if __name__ == "__main__":
    unittest.main()
