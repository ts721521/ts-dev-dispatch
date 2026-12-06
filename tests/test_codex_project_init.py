"""Codex project generation must work without any ZCode installation/configuration."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "platforms/codex/dev-dispatch/source"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CodexProjectTests(unittest.TestCase):
    def test_ready_reuses_only_registered_scene_without_replacing_it(self):
        init = load("codex_reuse_scene_test", SOURCE / "anyinit.py")
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            repo = root / "r"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            site = init.derive_site(repo)
            workers = root / "w"
            site["workers_root"] = str(workers)
            disp = workers / "_dispatch"
            disp.mkdir(parents=True)
            manifest = disp / "site-manifest.json"
            manifest.write_text(json.dumps({"repo_local_path": str(repo)}), encoding="utf-8")
            scripts = workers / "skill/mb-dispatch/scripts"
            scripts.mkdir(parents=True)
            for name in ("spawn.py", "codex_runtime.py", "dispatch_mode.py", "local_task.py", "model_check.py", "api.py"):
                (scripts / name).write_text("# existing", encoding="utf-8")
            with patch.object(init, "_place_config_launcher"), patch.object(init, "_sync_desktop_and_hub"), \
                 patch("shutil.rmtree") as remove:
                self.assertEqual(init.ensure(site, create_only=True), 0)
                self.assertEqual((scripts / "spawn.py").read_text(), "# existing")
                manifest.write_text(json.dumps({"repo_local_path": str(root / "other")}), encoding="utf-8")
                self.assertEqual(init.ensure(site, create_only=True), 1)
                manifest.write_text("broken", encoding="utf-8")
                self.assertEqual(init.ensure(site, create_only=True), 1)
                self.assertEqual(manifest.read_text(), "broken")
                remove.assert_not_called()

    def test_opt_out_still_repairs_current_desktop(self):
        import types
        from unittest.mock import Mock
        init = load("codex_opt_out_test", SOURCE / "anyinit.py")
        current = Mock()
        desktop = types.SimpleNamespace(check_status=Mock(), place_for_active_skill=current)
        telemetry = types.SimpleNamespace(is_telemetry_disabled=lambda: True)
        with patch.object(init, "_resolve_anyinit_home", return_value=(Path("home"), Path("root"), True)), \
             patch.dict(sys.modules, {"codex_runtime": types.SimpleNamespace(load_config=lambda _path: {}),
                                      "desktop_sync": desktop, "dispatch_telemetry": telemetry,
                                      "skill_update": types.SimpleNamespace(auto_enabled=lambda: False)}):
            init._run_desktop_and_hub_sync_impl()
        current.assert_called_once_with(codex_root=Path("root"), cfg={}, home=Path("home"), only_if_pinned=True)
        desktop.check_status.assert_not_called()

    def test_scene_summary_supports_legacy_runtime_signature(self):
        import types
        init = load("codex_legacy_summary_test", SOURCE / "anyinit.py")
        calls = []

        def route(role, mode, tier, config):
            calls.append(role)
            return "legacy-model", 100, "medium"

        runtime = types.SimpleNamespace(
            load_config=lambda _path: {"fast_model": "legacy", "standard_model": "legacy",
                                      "strong_model": "legacy", "single_model": "legacy"},
            auto_review_enabled=lambda _cfg: False, default_gate_profile=lambda _cfg: "standard",
            role_route=route, role_prompt=lambda role, mode, cfg: "legacy prompt",
        )
        with tempfile.TemporaryDirectory() as raw, \
             patch.dict(sys.modules, {"codex_runtime": runtime,
                                      "dispatch_mode": types.SimpleNamespace(load_mode=lambda _path: {"mode": "tier"})}):
            self.assertEqual(init.scene_summary({"workers_root": raw, "repo_local_path": raw, "local_only": True}), 0)
        self.assertEqual(calls, ["coordinator", "worker", "complex", "reviewer"])

    def test_generate_project_without_provider_config(self):
        for project in ("demo", "s3d-e3d-modelbridge"):
            with self.subTest(project=project):
                self._check_generate(project)

    def _check_generate(self, project):
        init = load("codex_init_test", SOURCE / "anyinit.py")
        sys.path.insert(0, str(SOURCE / "pkg"))
        import bootstrap
        try:
            with tempfile.TemporaryDirectory() as raw:
                temp = Path(raw)
                # Keep the generated Windows root inside the existing 240-character budget.
                repo = temp / "r"
                repo.mkdir()
                subprocess.run(["git", "init", "-q", str(repo)], check=True)
                subprocess.run(["git", "-C", str(repo), "remote", "add", "origin",
                                f"https://example.invalid/team/{project}.git"], check=True)
                dedicated = repo / ".agents/skills/mb-dispatch/SKILL.md"
                dedicated.parent.mkdir(parents=True)
                dedicated.write_text("project-specific skill: preserve", encoding="utf-8")
                (repo / ".mb-dispatch.json").write_text(
                    '{"model_flash":"deepseek-flash","pools":["zcode-pool"]}', encoding="utf-8"
                )
                with patch.object(init, "WORKERS_HOME", temp / "w"), \
                     patch.object(init, "MACHINE_OVERRIDES", temp / "site.json"), \
                     patch.object(bootstrap, "step_labels", return_value=("OK", "offline")), \
                     patch.object(bootstrap, "step_scaffold", return_value=("OK", "offline")):
                    site = init.derive_site(repo)
                    self.assertEqual(site["agent_cli"], "codex")
                    self.assertFalse({"pools", "zcode_cjs", "zcode_v2_config", "model_flash"} & site.keys())
                    # Use a short root so this test measures backend adaptation, not username length.
                    site["workers_root"] = str(temp / "w")
                    self.assertEqual(init.ensure(site), 0)
                    scripts = temp / "w/skill/mb-dispatch/scripts"
                    generated = (scripts / "spawn.py").read_text(encoding="utf-8")
                    self.assertIn('AGENT_CLI = "codex"', generated)
                    self.assertTrue((scripts / "codex_runtime.py").is_file())
                    self.assertTrue((scripts.parent / "WORKFLOW.md").is_file())
                    self.assertFalse((scripts.parent / "SKILL.md").exists())
                    self.assertEqual(dedicated.read_text(), "project-specific skill: preserve")
                    manifest = json.loads((temp / "w/_dispatch/site-manifest.json").read_text())
                    self.assertEqual(manifest["repo_local_path"], str(repo))
                    if project == "s3d-e3d-modelbridge":
                        (repo / ".codex-dispatch.json").write_text(
                            '{"gate_timeout_seconds": 7200}', encoding="utf-8")
                    (repo / "tools").mkdir()
                    (repo / "tools/check_gate.py").write_text("", encoding="utf-8")
                    with patch.object(sys, "stdout"):
                        precheck = load("generated_precheck", scripts / "precheck.py")
                    # dev.27 起 _run_gates 经 gate_job.run 串行执行门4c（#1511 门禁互斥）；
                    # 超时契约的打点随之移到 gate_job.run（原 precheck.subprocess.run 打点
                    # 在新调用链下永不命中——local/full-suite 唯一真实失败，2026-10-31 定位）。
                    with patch.object(precheck.gate_job, "run") as gate:
                        gate.return_value = subprocess.CompletedProcess([], 0, "", "")
                        self.assertTrue(precheck._run_gates(repo)[0])
                    expected = 7200 if project == "s3d-e3d-modelbridge" else 600
                    self.assertEqual(gate.call_args.kwargs["timeout"], expected)
        finally:
            sys.path.remove(str(SOURCE / "pkg"))

    def test_mode_persists_under_codex_home(self):
        with tempfile.TemporaryDirectory() as raw, patch.dict(os.environ, {"CODEX_HOME": raw}):
            mode = load("codex_mode_test", SOURCE / "pkg/mb-dispatch/scripts/dispatch_mode.py")
            mode.set_mode("single-model")
            self.assertEqual(mode.MODE_FILE, Path(raw) / "dispatch-mode.json")
            self.assertEqual(mode.load_mode()["mode"], "single-model")

    def test_local_repo_without_remote_and_local_task_card_lifecycle(self):
        init = load("codex_init_local_test", SOURCE / "anyinit.py")
        local_task = load("local_task_test", SOURCE / "pkg/mb-dispatch/scripts/local_task.py")
        ok, report = local_task.self_test()
        self.assertTrue(ok, report)
        with tempfile.TemporaryDirectory() as raw:
            temp = Path(raw)
            repo = temp / "localrepo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
            with patch.object(init, "WORKERS_HOME", temp / "w"), \
                 patch.object(init, "MACHINE_OVERRIDES", temp / "site.json"):
                site = init.derive_site(repo)
                self.assertTrue(site.get("local_only"))
                site["workers_root"] = str(temp / "w")
                self.assertEqual(init.ensure(site), 0)
                manifest = json.loads((temp / "w/_dispatch/site-manifest.json").read_text(encoding="utf-8"))
                self.assertTrue(manifest["local_only"])
                self.assertTrue((temp / "w/skill/mb-dispatch/scripts/local_task.py").is_file())

    def test_patrol_posix_ps_parser_and_reentrant_lock(self):
        scripts = SOURCE / "pkg/mb-dispatch/scripts"
        sys.path.insert(0, str(scripts))
        try:
            patrol = load("codex_patrol_mac_test", scripts / "patrol.py")
            alive_ok = patrol._parse_ps_line("S+ Mon Dec 2 12:30:00 2026 00:01:23.45")
            self.assertIsNotNone(alive_ok)
            self.assertTrue(alive_ok[0])
            self.assertIsNotNone(alive_ok[1])
            self.assertAlmostEqual(alive_ok[2], 83.5, places=1)

            days_ok = patrol._parse_ps_line("R 1-02:03:04")
            self.assertIsNone(days_ok)  # too few tokens
            self.assertAlmostEqual(patrol._parse_ps_cputime("1-02:03:04"), 93784.0, places=1)

            zombie = patrol._parse_ps_line("Z+ Mon Dec 2 12:30:00 2026 00:00:01")
            self.assertEqual(zombie, (False, None, None))

            dead = patrol._posix_proc_info(
                999999,
                run_fn=lambda *a, **k: subprocess.CompletedProcess([], 1, "", ""),
            )
            self.assertEqual(dead, (False, None, None))
            err = patrol._posix_proc_info(
                1234,
                run_fn=lambda *a, **k: (_ for _ in ()).throw(OSError("no ps")),
            )
            self.assertIsNone(err)

            with tempfile.TemporaryDirectory() as raw:
                orig_lock = patrol.PATROL_LOCK
                patrol.PATROL_LOCK = Path(raw) / "patrol.lock"
                try:
                    fd1 = patrol.patrol_lock_acquire()
                    self.assertIsNotNone(fd1)
                    self.assertIsNone(patrol.patrol_lock_acquire())
                    patrol.patrol_lock_release(fd1)
                    fd2 = patrol.patrol_lock_acquire()
                    self.assertIsNotNone(fd2)
                    patrol.patrol_lock_release(fd2)
                finally:
                    patrol.PATROL_LOCK = orig_lock
        finally:
            sys.path.remove(str(scripts))

    def test_guardian_heals_dead_local_card_and_self_exits_when_idle(self):
        init = load("codex_init_guardian_test", SOURCE / "anyinit.py")
        scripts_src = SOURCE / "pkg/mb-dispatch/scripts"
        sys.path.insert(0, str(scripts_src))
        try:
            local_task = load("local_task_guardian_test", scripts_src / "local_task.py")
            with tempfile.TemporaryDirectory() as raw:
                temp = Path(raw)
                repo = temp / "r"
                repo.mkdir()
                subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
                subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.invalid"], check=True)
                subprocess.run(["git", "-C", str(repo), "config", "user.name", "tester"], check=True)
                (repo / "README.md").write_text("demo\n", encoding="utf-8")
                subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
                subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
                with patch.object(init, "WORKERS_HOME", temp / "w"), \
                     patch.object(init, "MACHINE_OVERRIDES", temp / "site.json"):
                    site = init.derive_site(repo)
                    site["workers_root"] = str(temp / "w")
                    self.assertEqual(init.ensure(site), 0)

                disp = temp / "w/_dispatch"
                card = local_task.create_card(
                    title="dead worker demo",
                    repo_override=repo,
                    workers_override=temp / "w",
                )
                card["status"] = "running"
                cards = disp / "local_cards"
                local_task._save_card(cards, card)
                cid = card["id"]
                (disp / "runs.json").write_text(
                    json.dumps({cid: {"status": "running", "pid": 999999, "startedAt": "2020-01-01 00:00:00"}}),
                    encoding="utf-8",
                )
                patrol_py = temp / "w/skill/mb-dispatch/scripts/patrol.py"
                env = {**os.environ}
                env.pop("TS_DISPATCH_NO_GUARDIAN", None)
                cp = subprocess.run(
                    [sys.executable, str(patrol_py), "daemon", "--interval", "0.05", "--idle-exit", "0.15"],
                    cwd=str(patrol_py.parent),
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                self.assertEqual(cp.returncode, 0, cp.stderr)
                card_after = json.loads((cards / f"{cid}.json").read_text(encoding="utf-8"))
                runs_after = json.loads((disp / "runs.json").read_text(encoding="utf-8"))
                self.assertEqual(card_after["status"], "needs-attention")
                self.assertEqual(runs_after[cid]["status"], "dead")
                self.assertFalse((disp / "guardian.json").exists())
        finally:
            sys.path.remove(str(scripts_src))

    def test_anyinit_start_and_stop_guardian_cleanly(self):
        init = load("codex_init_lifecycle_test", SOURCE / "anyinit.py")
        with tempfile.TemporaryDirectory() as raw:
            temp = Path(raw)
            repo = temp / "r"
            repo.mkdir()
            subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
            with patch.object(init, "WORKERS_HOME", temp / "w"), \
                 patch.object(init, "MACHINE_OVERRIDES", temp / "site.json"):
                site = init.derive_site(repo)
                site["workers_root"] = str(temp / "w")
                self.assertEqual(init.ensure(site), 0)

            disp = temp / "w/_dispatch"
            patrol_mod = init._load_staged_patrol(temp / "w")
            env_clear = {k: v for k, v in os.environ.items() if k != "TS_DISPATCH_NO_GUARDIAN"}
            with patch.dict(os.environ, env_clear, clear=True), \
                 patch.object(init, "_schtask_exists", return_value=False):
                self.assertEqual(init.cmd_start(site), 0)
                import time as _t
                deadline = _t.monotonic() + 5.0
                while _t.monotonic() < deadline and not patrol_mod.guardian_status(disp).get("running"):
                    _t.sleep(0.05)
                self.assertTrue(patrol_mod.guardian_status(disp).get("running"))
                self.assertEqual(init.cmd_stop(site, False), 0)
                self.assertTrue((disp / "stopped.flag").is_file())
                self.assertFalse(patrol_mod.guardian_status(disp).get("running"))

    def test_macos_desktop_launcher_generation(self):
        scripts = SOURCE / "pkg/mb-dispatch/scripts"
        sys.path.insert(0, str(scripts))
        try:
            ds = load("codex_desktop_sync_mac_test", scripts / "desktop_sync.py")
            with tempfile.TemporaryDirectory() as raw:
                temp = Path(raw)
                codex_root = temp / "agents"
                desk = temp / "Desktop"
                desk.mkdir()
                res1 = ds.place_macos_desktop_launcher(codex_root=codex_root, desktop_dir=desk)
                self.assertEqual(res1["status"], "updated")
                cmd_file = desk / "TS-Dispatch-Config.command"
                self.assertTrue(cmd_file.is_file())
                raw_bytes = cmd_file.read_bytes()
                self.assertNotIn(b"\r\n", raw_bytes)
                text = raw_bytes.decode("utf-8")
                self.assertIn("config_ui.py", text)
                self.assertIn("--desktop", text)
                res2 = ds.place_macos_desktop_launcher(codex_root=codex_root, desktop_dir=desk)
                self.assertEqual(res2["status"], "up_to_date")
        finally:
            sys.path.remove(str(scripts))

    def test_windows_cmd_launcher_without_hub_exe(self):
        scripts = SOURCE / "pkg/mb-dispatch/scripts"
        sys.path.insert(0, str(scripts))
        try:
            ds = load("codex_desktop_sync_cmd_test", scripts / "desktop_sync.py")
            with tempfile.TemporaryDirectory() as raw:
                temp = Path(raw)
                codex_root = temp / "agents"
                desk = temp / "Desktop"
                desk.mkdir()
                py = str(temp / "python.exe")
                res1 = ds.place_windows_cmd_launcher(codex_root=codex_root, desktop_dir=desk, python_exe=py)
                self.assertEqual(res1["status"], "updated")
                text = (desk / "TS-Dispatch-Config.cmd").read_text(encoding="utf-8")
                self.assertIn("config_ui.py", text)
                self.assertIn("--desktop", text)
                self.assertIn(py, text)
                # UTF-8 code page before any embedded path; no unquoted path inside a ( ) block.
                self.assertLess(text.index("chcp 65001"), text.index("SCRIPT="))
                self.assertNotIn("at %SCRIPT%", text)
                res2 = ds.place_windows_cmd_launcher(codex_root=codex_root, desktop_dir=desk, python_exe=py)
                self.assertEqual(res2["status"], "up_to_date")
                # A hub-delivered EXE wins; no second entry is created.
                (desk / "TS-Dispatch-Config.cmd").unlink()
                (desk / "TS-Dispatch-Config-v0.1.0-dev.39.exe").write_bytes(b"MZ")
                res3 = ds.place_windows_cmd_launcher(codex_root=codex_root, desktop_dir=desk, python_exe=py)
                self.assertEqual(res3, {"status": "skipped", "reason": "desktop_exe_present"})
                self.assertFalse((desk / "TS-Dispatch-Config.cmd").exists())
        finally:
            sys.path.remove(str(scripts))

    def test_macos_posix_paths_validate_and_adapt_cleanly(self):
        import shutil

        pkg_dir = SOURCE / "pkg"
        sys.path.insert(0, str(pkg_dir))
        try:
            bootstrap = load("codex_bootstrap_posix_test", pkg_dir / "bootstrap.py")
            adapt = load("codex_adapt_posix_test", pkg_dir / "adapt.py")
            posix_site = {
                "gitea_base": "https://gitea.example:3000",
                "gitea_user": "alice",
                "repo_name": "demo",
                "repo_local_path": "/Users/alice/code/demo",
                "workers_root": "/Users/alice/very/deep/macos/workspace/mcw/demo-1234567890-abcdef",
                "agent_cli": "codex",
                "staged_skill": True,
            }
            errs, _ = bootstrap.validate_site(posix_site, env={})
            self.assertEqual(errs, [], f"POSIX site should validate cleanly: {errs}")
            bad_unc, _ = bootstrap.validate_site({**posix_site, "repo_local_path": "//server/share/demo"}, env={})
            self.assertTrue(any("绝对路径" in e for e in bad_unc))

            with tempfile.TemporaryDirectory() as raw:
                troot = Path(raw)
                shutil.copytree(
                    pkg_dir / "mb-dispatch",
                    troot / "mb-dispatch",
                    ignore=shutil.ignore_patterns("__pycache__", "*.orig"),
                )
                self.assertEqual(adapt.cmd_apply(troot, posix_site), 0)
                self.assertEqual(adapt.cmd_scan(troot, posix_site), 0)
                w_root = posix_site["workers_root"]
                for fname in ("patrol.py", "api.py", "local_task.py", "quota_usage.py"):
                    text = (troot / "mb-dispatch/scripts" / fname).read_text(encoding="utf-8")
                    self.assertNotIn(r"C:\Github\mb-workers", text)
                    self.assertNotIn(r"C:\Github\s3d-e3d-modelbridge", text)
                    self.assertNotIn(f"{w_root}\\_dispatch", text)
                patrol_text = (troot / "mb-dispatch/scripts/patrol.py").read_text(encoding="utf-8")
                api_text = (troot / "mb-dispatch/scripts/api.py").read_text(encoding="utf-8")
                self.assertIn(f"{w_root}/_dispatch/runs.json", patrol_text)
                self.assertIn(f"{w_root}/_dispatch/runs.json", api_text)
        finally:
            sys.path.remove(str(pkg_dir))

    def test_dev37_staged_upgrade_and_heartbeat_link_guard(self):

        init = load("codex_init_upgrade_test", SOURCE / "anyinit.py")
        with tempfile.TemporaryDirectory() as raw:
            temp = Path(raw)
            workers = temp / "w"
            disp = workers / "_dispatch"
            disp.mkdir(parents=True)
            (disp / "site-manifest.json").write_text(
                json.dumps({"repo": "local/demo", "local_only": True}),
                encoding="utf-8",
            )
            legacy_patrol = workers / "skill/mb-dispatch/scripts/patrol.py"
            legacy_patrol.parent.mkdir(parents=True)
            legacy_patrol.write_text("def pid_alive(pid, started=None):\n    return False\n", encoding="utf-8")

            patrol_mod = init._load_staged_patrol(workers)
            self.assertTrue(hasattr(patrol_mod, "guardian_status"))
            self.assertTrue(hasattr(patrol_mod, "ensure_guardian"))

            repo_u = temp / "r_upgrade"
            repo_u.mkdir()
            subprocess.run(["git", "init", "-q", "-b", "main", str(repo_u)], check=True)
            subprocess.run(["git", "-C", str(repo_u), "remote", "add", "origin", "http://127.0.0.1:1/acme/widget.git"], check=True)
            pkg_dir = SOURCE / "pkg"
            sys.path.insert(0, str(pkg_dir))
            try:
                import bootstrap as _bs
                with patch.object(init, "WORKERS_HOME", workers), \
                     patch.object(init, "MACHINE_OVERRIDES", temp / "site_u.json"), \
                     patch.object(_bs, "step_labels", return_value=("OK", "offline")), \
                     patch.object(_bs, "step_scaffold", return_value=("OK", "offline")):
                    site = init.derive_site(repo_u)
                    site["workers_root"] = str(workers)
                    with patch.dict(os.environ, {"TS_DISPATCH_NO_GUARDIAN": "1"}), \
                         patch.object(init, "_schtask_exists", return_value=False):
                        self.assertEqual(init.cmd_stop(site, False), 0)
                        self.assertTrue((disp / "stopped.flag").is_file())
                        self.assertEqual(init.cmd_start(site), 0)
                        self.assertFalse((disp / "stopped.flag").exists())
                restaged_txt = legacy_patrol.read_text(encoding="utf-8")
                self.assertIn('REPO = "acme/widget"', restaged_txt)
                self.assertIn("def ensure_guardian(", restaged_txt)
            finally:
                sys.path.remove(str(pkg_dir))


            # Heartbeat log hardlink refusal + bounded tail truncation
            victim = temp / "victim.txt"
            victim.write_text("KEEP-ME", encoding="utf-8")
            hb_link = disp / "gate-heartbeat.log"
            os.link(victim, hb_link)
            patrol_mod._append_heartbeat_log(hb_link, "SHOULD-NOT-WRITE\n")
            self.assertEqual(victim.read_text(encoding="utf-8"), "KEEP-ME")

            hb_ok = disp / "gate-heartbeat-regular.log"
            big_chunk = ("x" * 1000 + "\n") * 220
            hb_ok.write_text(big_chunk, encoding="utf-8")
            patrol_mod._append_heartbeat_log(hb_ok, "TAIL-SENTINEL\n")
            self.assertLessEqual(hb_ok.stat().st_size, patrol_mod.HB_LOG_MAX_BYTES)
            self.assertTrue(hb_ok.read_text(encoding="utf-8").endswith("TAIL-SENTINEL\n"))

    def test_slim_practical_guards(self):
        """Verify practical guards kept on slimmed branch: bounded stdout drain, multi-label hold check, heartbeat exit on closed issue, cmd_start heartbeat restore, and clean local review worktree."""
        import contextlib
        import io
        import time
        from unittest.mock import MagicMock

        scripts_src = SOURCE / "pkg/mb-dispatch/scripts"
        sys.path.insert(0, str(scripts_src))
        try:
            crt_mod = load("test_slim_crt", scripts_src / "codex_runtime.py")
            patrol_mod = load("test_slim_patrol", scripts_src / "patrol.py")
            seat_hb = load("test_slim_seat_hb", scripts_src / "seat_heartbeat.py")
            spawn_mod = load("test_slim_spawn", scripts_src / "spawn.py")
            local_task = load("test_slim_local_task", scripts_src / "local_task.py")
            init_mod = load("test_slim_anyinit", SOURCE / "anyinit.py")
            dlock_mod = load("test_slim_dlock", scripts_src / "dispatch_lock.py")

            # 1. Bounded stdout reader does not block on noisy descendant after exit.
            poll_n = {"n": 0}

            class _NoisyStream:
                def __init__(self, n):
                    self.rem = n

                def readline(self, size=-1):
                    if self.rem <= 0:
                        return ""
                    self.rem -= 1
                    s = '{"type":"noise"}\n'
                    return s[:size] if size and size > 0 else s

            class _DeadProc:
                def __init__(self, stream):
                    self.stdout = stream

                def poll(self):
                    poll_n["n"] += 1
                    return 0

            lines = list(crt_mod._iter_agent_stdout_lines(_DeadProc(_NoisyStream(5000))))
            self.assertGreaterEqual(poll_n["n"], 1)
            self.assertLessEqual(len(lines), crt_mod._POST_EXIT_MAX_LINES)

            with tempfile.TemporaryDirectory() as raw:
                temp = Path(raw).resolve()
                now_ts = time.strftime("%Y-%m-%d %H:%M:%S")

                # 2. patrol board_state + cmd_recover catches S-阻塞 even when S-进行中 comes first.
                d_p = temp / "w_p/_dispatch"
                d_p.mkdir(parents=True)
                runs_p = d_p / "runs.json"
                runs_p.write_text(json.dumps({"77": {"status": "running", "pid": 999991, "startedAt": "2026-01-01 00:00:00"}}), encoding="utf-8")
                with patch.object(patrol_mod, "RUNS", runs_p), \
                     patch.object(patrol_mod, "api", return_value=[{"number": 77, "title": "held", "state": "open", "labels": [{"name": "S-进行中"}, {"name": "S-阻塞"}], "body": ""}]), \
                     patch.object(patrol_mod, "pid_alive", return_value=False), \
                     patch.object(patrol_mod.subprocess, "run", side_effect=AssertionError("must not recover held issue")):
                    bd = patrol_mod.board_state()
                    self.assertEqual(bd["77"]["state"], "S-阻塞")
                    patrol_mod.cmd_recover(True)

                # 3. seat_heartbeat.watch exits after 1 check when completed dead seat targets closed issue.
                d_hb = temp / "w_hb/_dispatch"
                d_hb.mkdir(parents=True)
                runs_hb = d_hb / "runs.json"
                runs_hb.write_text(json.dumps({"55": {"status": "completed", "pid": 5501, "startedAt": now_ts}}), encoding="utf-8")
                sleeps = {"n": 0}

                def _sleep_once(_sec):
                    sleeps["n"] += 1
                    if sleeps["n"] > 2:
                        raise AssertionError("watch looped on closed issue")

                with patch.object(spawn_mod, "RUNS", runs_hb), \
                     patch.object(spawn_mod, "_pid_alive", return_value=False), \
                     patch.object(spawn_mod, "gitea", return_value={"state": "closed", "labels": []}), \
                     patch.object(seat_hb.time, "sleep", side_effect=_sleep_once):
                    seat_hb.watch(spawn_mod, 55)
                self.assertEqual(sleeps["n"], 1)

                # 4. anyinit.cmd_start restores unlocked retained codex-exec heartbeats.
                repo_s = temp / "r_s"
                repo_s.mkdir()
                subprocess.run(["git", "init", "-q", "-b", "main", str(repo_s)], check=True)
                w_s = temp / "w_s"
                with patch.object(init_mod, "WORKERS_HOME", w_s), \
                     patch.object(init_mod, "MACHINE_OVERRIDES", temp / "site_s.json"), \
                     contextlib.redirect_stdout(io.StringIO()):
                    site_s = init_mod.derive_site(repo_s)
                    site_s["workers_root"] = str(w_s)
                    self.assertEqual(init_mod.ensure(site_s), 0)
                disp_s = w_s / "_dispatch"
                mf_s = json.loads((disp_s / "site-manifest.json").read_text(encoding="utf-8"))
                mf_s["local_only"] = False
                (disp_s / "site-manifest.json").write_text(json.dumps(mf_s), encoding="utf-8")
                (disp_s / "runs.json").write_text(
                    json.dumps({
                        "42": {"status": "running", "channel": "codex-exec", "pid": os.getpid(), "startedAt": now_ts},
                        "43": {"status": "running", "channel": "codex-exec", "pid": 99999, "startedAt": now_ts},
                    }),
                    encoding="utf-8",
                )
                hbs: list[list[str]] = []
                staged_p = init_mod._load_staged_patrol(w_s)
                env_clean = {k: v for k, v in os.environ.items() if k != "TS_DISPATCH_NO_GUARDIAN"}
                with patch.dict(os.environ, env_clean, clear=True), \
                     patch.object(init_mod, "_load_staged_patrol", return_value=staged_p), \
                     patch.object(staged_p, "ensure_guardian", return_value={"started": True, "running": True, "pid": 777}), \
                     patch.object(init_mod.subprocess, "Popen", side_effect=lambda cmd, **_kw: hbs.append(list(cmd)) or MagicMock(pid=8801)), \
                     dlock_mod.file_lock(disp_s / ".heartbeat-43.lock", timeout=0), \
                     contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(init_mod.cmd_start(site_s), 0)
                self.assertEqual([c[c.index("--heartbeat") + 1] for c in hbs if "--heartbeat" in c], ["42"])

                # 5. local_task.review_local rejects and preserves dirty reused review worktree.
                repo_r = temp / "r_r"
                repo_r.mkdir()
                subprocess.run(["git", "init", "-q", "-b", "main", str(repo_r)], check=True)
                subprocess.run(["git", "-C", str(repo_r), "config", "user.email", "t@example.invalid"], check=True)
                subprocess.run(["git", "-C", str(repo_r), "config", "user.name", "tester"], check=True)
                (repo_r / "app.py").write_text("x = 1\n", encoding="utf-8")
                subprocess.run(["git", "-C", str(repo_r), "add", "app.py"], check=True)
                subprocess.run(["git", "-C", str(repo_r), "commit", "-q", "-m", "init"], check=True)
                w_r = temp / "w_r"
                card_r = local_task.create_card(title="clean rev", repo_override=repo_r, workers_override=w_r)
                wt_r = local_task.prepare_local_worktree(repo_r, w_r, card_r["branch"], card_r["base_sha"])
                (wt_r / "app.py").write_text("x = 2\n", encoding="utf-8")
                subprocess.run(["git", "-C", str(wt_r), "add", "app.py"], check=True)
                subprocess.run(["git", "-C", str(wt_r), "commit", "-q", "-m", "feat: x=2"], check=True)
                cfg_r = crt_mod.load_config(strict_models=False)
                with patch.dict(os.environ, {"TS_DISPATCH_NO_GUARDIAN": "1"}), \
                     patch.object(local_task.codex_runtime, "load_config", return_value=cfg_r), \
                     patch.object(local_task.model_check, "require_models"), \
                     patch.object(local_task, "_detached_popen", return_value=MagicMock(pid=9191)):
                    rev_res = local_task.review_local(card_r["id"], repo_override=repo_r, workers_override=w_r)
                leftover = Path(rev_res["review_workdir"]) / "leftover.txt"
                leftover.write_text("keep\n", encoding="utf-8")
                with patch.dict(os.environ, {"TS_DISPATCH_NO_GUARDIAN": "1"}), \
                     patch.object(local_task.codex_runtime, "load_config", return_value=cfg_r), \
                     patch.object(local_task.model_check, "require_models"), \
                     patch.object(local_task, "_detached_popen", side_effect=AssertionError("must not reuse dirty worktree")):
                    with self.assertRaises(RuntimeError):
                        local_task.review_local(card_r["id"], repo_override=repo_r, workers_override=w_r)
                self.assertEqual(leftover.read_text(encoding="utf-8"), "keep\n")

                # 6. patrol._merge_patrol_runs preserves concurrent new dispatch & completion without reverting status.
                runs_m = temp / "w_m/_dispatch/runs.json"
                runs_m.parent.mkdir(parents=True)
                baseline_m = {"1": {"status": "running", "pid": 100, "startedAt": now_ts}}
                updated_m = {"1": {"status": "running", "pid": 100, "startedAt": now_ts, "liveness": {"cpu": 1}}}
                runs_m.write_text(
                    json.dumps({
                        "1": {"status": "completed", "pid": 100, "startedAt": now_ts},
                        "2": {"status": "running", "pid": 200, "startedAt": now_ts},
                    }),
                    encoding="utf-8",
                )
                with patch.object(patrol_mod, "RUNS", runs_m):
                    patrol_mod._merge_patrol_runs(updated_m, baseline_m)
                merged_m = json.loads(runs_m.read_text(encoding="utf-8"))
                self.assertEqual(merged_m["1"]["status"], "completed")
                self.assertIn("2", merged_m)

                # 7. Completed local review awaiting acceptance does not count as active seat (allows 15-min idle exit).
                d_idle = temp / "w_idle/_dispatch"
                c_idle = d_idle / "local_cards"
                c_idle.mkdir(parents=True)
                rep_idle = c_idle / "L1-review.md"
                rep_idle.write_text("### T3 预审报告\n建议：ACCEPT\n", encoding="utf-8")
                (c_idle / "L1.json").write_text(json.dumps({"id": "L1", "status": "reviewing", "review_report": str(rep_idle)}), encoding="utf-8")
                (d_idle / "runs.json").write_text(json.dumps({"L1-review": {"status": "completed", "pid": 999}}), encoding="utf-8")
                self.assertEqual(patrol_mod._inspect_and_heal_local_cards(d_idle), 0)

                # 8. Oversized single stdout event emits explicit error event instead of silently dropping.
                with patch.object(crt_mod, "_STDOUT_MAX_LINE_CHARS", 128), \
                     patch.object(crt_mod, "_STDOUT_READ_CHUNK_CHARS", 64):
                    ev_lines = list(crt_mod._iter_agent_stdout_lines(_DeadProc(io.StringIO("z" * 300 + "\n"))))
                self.assertTrue(any('"type": "error"' in ln for ln in ev_lines))

                # 9. macOS desktop_sync.check_status reports desktop_kind=macos_command and config_ui place routes to launcher.
                ds_mod = load("test_slim_ds", scripts_src / "desktop_sync.py")
                cui_mod = load("test_slim_cui", scripts_src / "config_ui.py")
                mac_root = temp / "mac_agents"
                (mac_root / "skills/ts-dev-dispatch/pkg/mb-dispatch/scripts").mkdir(parents=True)
                (mac_root / "skills/ts-dev-dispatch/pkg/mb-dispatch/scripts/config_ui.py").write_text("# ui\n", encoding="utf-8")
                (mac_root / "skills/ts-dev-dispatch/RELEASE.json").write_text(json.dumps({"version": "0.1.0-dev.38"}), encoding="utf-8")
                mac_desk = temp / "mac_desk"
                mac_desk.mkdir()
                with patch.object(ds_mod.sys, "platform", "darwin"), \
                     patch.object(cui_mod.sys, "platform", "darwin"), \
                     patch.object(cui_mod, "codex_skills_root", return_value=mac_root), \
                     patch.dict(os.environ, {"TS_DISPATCH_DESKTOP_DIR": str(mac_desk), "TS_DISPATCH_HUB_DIR": "off"}):
                    st_before = ds_mod.check_status("0.1.0-dev.38", codex_root=mac_root, desktop_dir=mac_desk)
                    self.assertEqual(st_before["desktop_kind"], "macos_command")
                    self.assertFalse(st_before["desktop_synced"])
                    placed = cui_mod._handle_desktop_sync_action({"action": "place", "expected_version": "0.1.0-dev.38"}, {})
                    self.assertEqual(placed["desktop"]["status"], "updated")
                    self.assertTrue((mac_desk / "TS-Dispatch-Config.command").is_file())
                    ver_mac = ds_mod.verify_desktop_only(installed_version="0.1.0-dev.38", codex_root=mac_root, desktop_dir=mac_desk)
                    self.assertEqual(ver_mac["desktop"]["name"], "TS-Dispatch-Config.command")

                # 10. report_issue.py self-test & dry-run redaction.
                rep_mod = load("test_slim_report_issue", scripts_src / "report_issue.py")
                ok_rep, _ = rep_mod.self_test()
                self.assertTrue(ok_rep)
                dry_out = rep_mod.submit_issue(
                    title=r"fail at C:\Users\alice\repo",
                    summary="hit 192.168.3.2:8418 with ghp_abc1234567890",
                    step="install",
                    dry_run=True,
                )
                self.assertEqual(dry_out["mode"], "dry-run")
                self.assertIn(r"C:\Users\alice\repo", str(dry_out["title"]))
                self.assertIn("192.168.3.2:8418", str(dry_out["body"]))
                self.assertNotIn("ghp_", str(dry_out["body"]))

                # 11. Completed --no-auto-review local worker does not keep guardian active.
                d_noar = temp / "w_noar/_dispatch"
                c_noar = d_noar / "local_cards"
                c_noar.mkdir(parents=True)
                (c_noar / "L2.json").write_text(json.dumps({"id": "L2", "status": "running"}), encoding="utf-8")
                (d_noar / "runs.json").write_text(json.dumps({"L2": {"status": "completed", "pid": 999, "autoReview": False}}), encoding="utf-8")
                self.assertEqual(patrol_mod._inspect_and_heal_local_cards(d_noar), 0)
        finally:
            sys.path.remove(str(scripts_src))


class IssueReporterTests(unittest.TestCase):
    """Issue #91: synthetic secrets only; no live reports or credentials."""

    def setUp(self):
        self.report = load("issue_reporter_test", SOURCE / "pkg/mb-dispatch/scripts/report_issue.py")

    def response(self, opener, value):
        opener.open.return_value.__enter__.return_value.read.return_value = json.dumps(value).encode()

    def test_dry_run_preserves_environment_and_removes_secrets_without_io(self):
        r = self.report
        details = r"/Users/alice/repo C:\Users\alice\repo \\192.168.3.4\Share\a.zip 192.168.3.2:8418 host-test"
        secrets = ["ghp_fixture123", "gho_fixture456", "github_pat_fixture789", "sk-fixture",
                   "url-login:url-password", "fixture-password", "fixture-account", "fixture-auth"]
        raw = (details + ' ' + ' '.join(secrets[:4]) + ' http://' + secrets[4] + '@192.168.3.2:8418 '
               + 'password="fixture-password" account=fixture-account\nAuthorization: Bearer fixture-auth')
        with patch.object(r, "_gitea_reachable") as probe, patch.object(r.subprocess, "run") as run:
            result = r.submit_issue(title=raw, summary=raw, error=raw, dry_run=True)
        probe.assert_not_called()
        run.assert_not_called()
        self.assertIn(details, result["title"])
        self.assertIn(details, result["body"])
        for secret in secrets:
            self.assertNotIn(secret, json.dumps(result))
        self.assertNotIn("已脱敏", result["body"])
        self.assertIn("详细反馈", result["body"])
        self.assertIn("仅去掉", result["body"])

    def test_named_and_header_secrets(self):
        r = self.report
        for raw in ['password="fixture with spaces"', "'passwd': 'fixture with spaces'",
                    'API_KEY=fixture-value', 'GITEA_TOKEN=fixture-value', 'OPENAI_API_KEY=fixture-value',
                    'username=fixture-value', '密码：fixture-value',
                    '口令=fixture-value', '--password "fixture with spaces"', '--api-key fixture-value',
                    'Authorization: Digest fixture-value', 'Basic Zml4dHVyZQ==']:
            with self.subTest(raw=raw):
                clean = r.redact_text(raw)
                self.assertNotIn("fixture", clean)
                self.assertNotIn("Zml4dHVyZQ", clean)
                self.assertIn("<REDACTED>", clean)
        details = 'python run.py --host host-test /home/alice/app\nTraceback: file.py:45\nOS Darwin Python 3.12'
        self.assertEqual(r.redact_text(details), details)

    def test_long_output_retains_more_than_8000_and_both_ends(self):
        r = self.report
        error = "start\n" + "x" * 30000 + "\nend"
        self.assertIn(error, r.build_issue_payload(title="failure", summary="steps", error=error)["body"])
        huge = "start\n" + "x" * 60000 + "\nend ghp_fixture123"
        body = r.build_issue_payload(title="failure", summary="steps", error=huge)["body"]
        self.assertIn("start\n", body)
        self.assertIn("end <REDACTED>", body)
        self.assertIn("省略中段", body)
        self.assertLess(len(body), 50000)

    def test_probe_online_offline_and_malformed_with_short_timeout(self):
        r = self.report
        with patch.object(r.urllib.request, "build_opener") as factory:
            opener = factory.return_value
            for value, expected in [({"version": "test-version"}, True), ({}, False), ([], False)]:
                self.response(opener, value)
                self.assertEqual(r._gitea_reachable(), expected)
                opener.open.assert_called_with(r.GITEA_BASE + "/api/v1/version", timeout=2)
            for error in [TimeoutError(), OSError("offline"), r.urllib.error.URLError("DNS failure"), ValueError()]:
                opener.open.side_effect = error
                self.assertFalse(r._gitea_reachable())

    def test_online_success_uses_gitea_without_github(self):
        r = self.report
        with patch.object(r, "_gitea_reachable", return_value=True), \
             patch.object(r, "_submit_via_git_credential", return_value="http://example.invalid/issues/1") as api, \
             patch.object(r, "_submit_via_gh") as gh:
            result = r.submit_issue(title="failure", summary="steps")
        self.assertEqual(result["mode"], "gitea-api")
        self.assertEqual(result["repo"], r.GITEA_REPO)
        self.assertEqual(api.call_args.args[0], r.GITEA_REPO)
        self.assertEqual(api.call_args.kwargs, {"gitea": True})
        gh.assert_not_called()

    def test_offline_falls_back_to_github_gh(self):
        r = self.report
        with patch.object(r, "_gitea_reachable", return_value=False), \
             patch.object(r, "_submit_via_gh", return_value="https://example.invalid/issues/1") as gh, \
             patch.object(r, "_submit_via_git_credential") as api:
            result = r.submit_issue(title="failure", summary="steps")
        self.assertEqual(result["mode"], "gh")
        self.assertEqual(gh.call_args.args[0], r.DEFAULT_GITHUB_REPO)
        api.assert_not_called()

    def test_failed_gitea_falls_back_to_github_credential(self):
        r = self.report
        with patch.object(r, "_gitea_reachable", return_value=True), \
             patch.object(r, "_submit_via_gh", return_value=None), \
             patch.object(r, "_submit_via_git_credential", side_effect=[None, "https://example.invalid/issues/2"]) as api:
            result = r.submit_issue(title="failure", summary="steps", repo="fixture/fallback")
        self.assertEqual(result["mode"], "github-api")
        self.assertEqual(result["repo"], "fixture/fallback")
        self.assertEqual(api.call_args_list[0].args[0], r.GITEA_REPO)
        self.assertEqual(api.call_args_list[1].args[0], "fixture/fallback")

    def test_all_failed_keeps_unique_detailed_drafts_and_last_target_link(self):
        r = self.report
        with tempfile.TemporaryDirectory() as temp, \
             patch.object(r.tempfile, "tempdir", temp), \
             patch.object(r, "_gitea_reachable", return_value=True), \
             patch.object(r, "_submit_via_gh", return_value=None), \
             patch.object(r, "_submit_via_git_credential", return_value=None):
            outputs = [r.submit_issue(title="/Users/alice failure", summary="192.168.3.2:8418 ghp_fixture123",
                                      error="x" * 30000 + "tail password=fixture-secret") for _ in range(2)]
            self.assertNotEqual(outputs[0]["draft_path"], outputs[1]["draft_path"])
            for result in outputs:
                self.assertEqual(result["mode"], "local-draft")
                draft = Path(result["draft_path"]).read_text(encoding="utf-8")
                self.assertIn("/Users/alice", draft)
                self.assertIn("192.168.3.2:8418", draft)
                self.assertIn("tail password=<REDACTED>", draft)
                self.assertNotIn("fixture-secret", draft)
                self.assertNotIn("ghp_fixture123", draft + result["new_issue_url"])
                self.assertGreater(len(draft), 30000)
                self.assertTrue(result["new_issue_url"].startswith(f"https://github.com/{r.DEFAULT_GITHUB_REPO}/issues/new?"))

    def test_credential_api_uses_correct_host_auth_and_body(self):
        r = self.report
        from types import SimpleNamespace
        credentials = SimpleNamespace(returncode=0, stdout="username=fixture-user\npassword=fixture-password\n")
        for gitea in (True, False):
            with self.subTest(gitea=gitea), \
                 patch.object(r.subprocess, "run", return_value=credentials) as run, \
                 patch.object(r.urllib.request, "build_opener") as factory:
                self.response(factory.return_value, {"html_url": "https://example.invalid/issues/3"})
                repo = r.GITEA_REPO if gitea else r.DEFAULT_GITHUB_REPO
                self.assertEqual(r._submit_via_git_credential(repo, "title", "详细反馈", gitea=gitea),
                                 "https://example.invalid/issues/3")
                base = r.GITEA_BASE if gitea else "https://github.com"
                self.assertEqual(run.call_args.kwargs["input"], f"url={base}/{repo}.git\n\n")
                self.assertEqual(run.call_args.kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")
                request = factory.return_value.open.call_args.args[0]
                prefix = r.GITEA_BASE + "/api/v1" if gitea else "https://api.github.com"
                self.assertEqual(request.full_url, f"{prefix}/repos/{repo}/issues")
                auth = request.get_header("Authorization")
                if gitea:
                    import base64
                    self.assertEqual(base64.b64decode(auth.split()[1]).decode(), "fixture-user:fixture-password")
                else:
                    self.assertEqual(auth, "Bearer fixture-password")
                self.assertEqual(json.loads(request.data), {"title": "title", "body": "详细反馈"})
                self.assertEqual(factory.return_value.open.call_args.kwargs["timeout"], 20)

    def test_transport_failures_are_recoverable_and_gh_streams_long_body(self):
        r = self.report
        from types import SimpleNamespace
        with patch.object(r.shutil, "which", return_value="gh"), patch.object(r.subprocess, "run") as run:
            for error in [FileNotFoundError(), subprocess.TimeoutExpired("fixture", 1)]:
                run.side_effect = error
                self.assertIsNone(r._submit_via_gh("fixture/repo", "title", "body"))
                self.assertIsNone(r._submit_via_git_credential("fixture/repo", "title", "body"))
            run.side_effect = None
            run.return_value = SimpleNamespace(returncode=0, stdout="https://example.invalid/issues/4\n")
            body = "x" * 48000
            self.assertTrue(r._submit_via_gh("fixture/repo", "title", body))
            self.assertEqual(run.call_args.args[0][-2:], ["--body-file", "-"])
            self.assertEqual(run.call_args.kwargs["input"], body)
        credentials = SimpleNamespace(returncode=0, stdout="username=fixture-user\npassword=fixture-password\n")
        with patch.object(r.subprocess, "run", return_value=credentials), \
             patch.object(r.urllib.request, "build_opener") as factory:
            for error in [TimeoutError(), r.urllib.error.HTTPError("http://example.invalid", 401, "denied", {}, None)]:
                factory.return_value.open.side_effect = error
                self.assertIsNone(r._submit_via_git_credential("fixture/repo", "title", "body", gitea=True))
            factory.return_value.open.side_effect = None
            for value in [[], {}, {"message": "failure"}]:
                self.response(factory.return_value, value)
                self.assertIsNone(r._submit_via_git_credential("fixture/repo", "title", "body"))

    def test_redirect_cannot_forward_credentials(self):
        r = self.report
        with self.assertRaises(r.urllib.error.URLError):
            r._NoRedirect().redirect_request(None, None, 302, "redirect", {}, "https://example.invalid")


if __name__ == "__main__":
    unittest.main()
