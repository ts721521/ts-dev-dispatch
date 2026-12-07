"""Hub discovery + desktop configurator auto-update for zip-only and Mac layouts."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"
sys.path.insert(0, str(SCRIPTS))

import desktop_sync as ds  # noqa: E402
import dispatch_telemetry as dt  # noqa: E402


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_release(hub: Path, ver: str, *, zip_bytes: bytes, exe_bytes: bytes | None = None) -> None:
    rel = hub / "08_正式发布" / f"v{ver}"
    rel.mkdir(parents=True, exist_ok=True)
    zip_name = f"ts-dev-dispatch-{ver}.zip"
    (rel / zip_name).write_bytes(zip_bytes)
    mf: dict = {
        "version": ver,
        "source_commit": "a" * 40,
        "skill_archive": {
            "filename": zip_name,
            "sha256": _sha(zip_bytes),
            "size": len(zip_bytes),
            "tree_sha256": "b" * 64,
        },
    }
    if exe_bytes is not None:
        (rel / "TS-Dispatch-Config.exe").write_bytes(exe_bytes)
        mf["config_app"] = {
            "filename": "TS-Dispatch-Config.exe",
            "sha256": _sha(exe_bytes),
            "size": len(exe_bytes),
        }
    (rel / "build-manifest.json").write_text(json.dumps(mf), encoding="utf-8")


class HubDiscoveryTests(unittest.TestCase):
    def test_find_latest_prefers_newer_zip_only_over_older_complete(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hub-zip-") as raw:
            hub = Path(raw)
            _write_release(hub, "0.1.0-dev.37", zip_bytes=b"ZIP37", exe_bytes=b"EXE37")
            _write_release(hub, "0.1.0-dev.41", zip_bytes=b"ZIP41")
            latest = ds.find_latest_hub_release(hub_dir=hub)
            self.assertIsNotNone(latest)
            assert latest is not None
            self.assertEqual(latest["version"], "0.1.0-dev.41")
            self.assertFalse(latest["has_config_app"])
            self.assertEqual(latest["exe_sha256"], "")
            self.assertEqual(latest["zip_sha256"], _sha(b"ZIP41"))

    def test_mac_auto_default_hub_intent_and_resolve(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mac-hub-") as raw:
            home = Path(raw) / "codex"
            home.mkdir()
            hub = Path(raw) / "ExchangeData" / "10_Projects" / "mb-dispatch-maintenance"
            (hub / "08_正式发布").mkdir(parents=True)
            env = {"TS_DISPATCH_HUB_DIR": "auto"}
            with mock.patch.object(dt, "_is_default_codex_home", return_value=True), mock.patch.object(
                dt, "DEFAULT_MAC_HUB_CANDIDATES", (str(hub),)
            ), mock.patch.object(sys, "platform", "darwin"), mock.patch.object(
                os, "name", "posix"
            ), mock.patch.dict(os.environ, env, clear=False):
                intent, _, err = dt._read_local_hub_intent(home)
                self.assertEqual(intent, "auto_default")
                self.assertIsNone(err)
                resolved = dt.resolve_hub_dir(home=home)
                self.assertEqual(resolved, hub)

    def test_hub_dir_off_disables_auto_default(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mac-hub-off-") as raw:
            home = Path(raw) / "codex"
            home.mkdir()
            with mock.patch.object(dt, "_is_default_codex_home", return_value=True), mock.patch.dict(
                os.environ, {"TS_DISPATCH_HUB_DIR": "off"}, clear=False
            ), mock.patch.object(sys, "platform", "darwin"):
                intent, _, err = dt._read_local_hub_intent(home)
                self.assertEqual(intent, "disabled")

    def test_agents_skills_symlink_resolves_installed_version_and_desktop(self) -> None:
        if sys.platform != "darwin":
            self.skipTest("symlink layout check is macOS-oriented")
        with tempfile.TemporaryDirectory(prefix="agents-link-") as raw:
            root = Path(raw)
            real_codex = root / ".codex"
            agents = root / ".agents"
            desk = root / "Desktop"
            for p in (real_codex / "skills", agents, desk):
                p.mkdir(parents=True)
            skill = real_codex / "skills" / "ts-dev-dispatch"
            skill.mkdir()
            (skill / "RELEASE.json").write_text(
                json.dumps({"platform": "codex", "variant": "generic", "version": "0.1.0-dev.42"}),
                encoding="utf-8",
            )
            (agents / "skills").symlink_to(real_codex / "skills")
            env = {k: v for k, v in os.environ.items() if k != "CODEX_SKILLS_ROOT"}
            real_reject = dt.reject_reparse_chain

            def _reject(path: Path, *, stop_at=None):  # type: ignore[no-untyped-def]
                # Temp dirs on macOS sit under /var -> /private/var; allow fixtures under root.
                try:
                    Path(path).resolve().relative_to(root.resolve())
                    return None
                except ValueError:
                    return real_reject(path, stop_at=stop_at)

            with mock.patch.object(Path, "home", return_value=root), mock.patch.dict(
                os.environ, env, clear=True
            ), mock.patch.object(dt, "reject_reparse_chain", side_effect=_reject), mock.patch.object(
                ds.dispatch_telemetry, "reject_reparse_chain", side_effect=_reject
            ):
                eff_home, eff_root, is_def = ds._resolve_sync_roots(home=real_codex, codex_root=None)
                self.assertTrue(is_def)
                self.assertEqual(eff_root.resolve(), real_codex.resolve())
                self.assertEqual(ds._detect_installed_version(eff_root), "0.1.0-dev.42")
                placed = ds.place_macos_desktop_launcher(
                    codex_root=eff_root, desktop_dir=desk, home=real_codex
                )
                self.assertIn(placed.get("status"), ("updated", "up_to_date"))
                self.assertTrue((desk / "TS-Dispatch-Config.command").is_file())



class ReworkRegressionTests(unittest.TestCase):
    def test_mac_sync_prefers_command_even_when_exe_present(self) -> None:
        if sys.platform != "darwin":
            self.skipTest("macOS launcher preference")
        with tempfile.TemporaryDirectory(prefix="mac-exe-") as raw:
            root = Path(raw)
            home = root / ".codex"
            desk = root / "Desktop"
            skills = home / "skills" / "ts-dev-dispatch" / "pkg" / "mb-dispatch" / "scripts"
            skills.mkdir(parents=True)
            (skills / "config_ui.py").write_text("# config_ui.py fixture\n", encoding="utf-8")
            (home / "skills" / "ts-dev-dispatch" / "RELEASE.json").write_text(
                json.dumps({"platform": "codex", "variant": "generic", "version": "0.1.0-dev.42"}),
                encoding="utf-8",
            )
            desk.mkdir()
            hub = root / "hub"
            _write_release(hub, "0.1.0-dev.42", zip_bytes=b"ZIP42", exe_bytes=b"EXE42")
            real_reject = dt.reject_reparse_chain

            def _reject(path: Path, *, stop_at=None):  # type: ignore[no-untyped-def]
                try:
                    Path(path).resolve().relative_to(root.resolve())
                    return None
                except ValueError:
                    return real_reject(path, stop_at=stop_at)

            with mock.patch.object(dt, "reject_reparse_chain", side_effect=_reject), mock.patch.object(
                ds.dispatch_telemetry, "reject_reparse_chain", side_effect=_reject
            ):
                out = ds.sync_desktop_for_version(
                    "0.1.0-dev.42",
                    codex_root=home,
                    desktop_dir=desk,
                    home=home,
                    hub_dir=hub,
                )
            self.assertIn(out.get("status"), ("updated", "up_to_date"))
            names = sorted(p.name for p in desk.iterdir())
            self.assertIn("TS-Dispatch-Config.command", names)
            self.assertFalse(any(n.endswith(".exe") for n in names))

    def test_windows_cmd_not_blocked_by_stale_exe(self) -> None:
        with tempfile.TemporaryDirectory(prefix="win-cmd-") as raw:
            root = Path(raw)
            home = root / ".codex"
            desk = root / "Desktop"
            scripts = home / "skills" / "ts-dev-dispatch" / "pkg" / "mb-dispatch" / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "config_ui.py").write_text("# config_ui.py\n", encoding="utf-8")
            (home / "skills" / "ts-dev-dispatch" / "RELEASE.json").write_text(
                json.dumps({"platform": "codex", "variant": "generic", "version": "0.1.0-dev.42"}),
                encoding="utf-8",
            )
            desk.mkdir()
            (desk / "TS-Dispatch-Config-v0.1.0-dev.37.exe").write_bytes(b"OLD")
            real_reject = dt.reject_reparse_chain

            def _reject(path: Path, *, stop_at=None):  # type: ignore[no-untyped-def]
                try:
                    Path(path).resolve().relative_to(root.resolve())
                    return None
                except ValueError:
                    return real_reject(path, stop_at=stop_at)

            with mock.patch.object(Path, "home", return_value=root), mock.patch.object(
                dt, "reject_reparse_chain", side_effect=_reject
            ), mock.patch.object(
                ds.dispatch_telemetry, "reject_reparse_chain", side_effect=_reject
            ), mock.patch.object(sys, "platform", "win32"):
                placed = ds.place_windows_cmd_launcher(codex_root=home, desktop_dir=desk, home=home)
                self.assertIn(placed.get("status"), ("updated", "up_to_date"))
                self.assertTrue((desk / "TS-Dispatch-Config.cmd").is_file())
                st = ds.check_status(codex_root=home, desktop_dir=desk, home=home, hub_dir=root / "nohub")
            self.assertTrue(st["desktop_synced"])
            self.assertTrue(str(st["desktop_app"]).endswith("TS-Dispatch-Config.cmd"))

    def test_inert_windows_cmd_with_path_only_in_comment_is_not_synced(self) -> None:
        with tempfile.TemporaryDirectory(prefix="inert-cmd-") as raw:
            root = Path(raw)
            home = root / ".codex"
            desk = root / "Desktop"
            scripts = home / "skills" / "ts-dev-dispatch" / "pkg" / "mb-dispatch" / "scripts"
            scripts.mkdir(parents=True)
            script = scripts / "config_ui.py"
            script.write_text("# config_ui.py\n", encoding="utf-8")
            (home / "skills" / "ts-dev-dispatch" / "RELEASE.json").write_text(
                json.dumps({"platform": "codex", "variant": "generic", "version": "0.1.0-dev.46"}),
                encoding="utf-8",
            )
            desk.mkdir()
            inert = desk / "TS-Dispatch-Config.cmd"
            inert.write_text(
                "@echo off\r\n"
                f"rem SCRIPT={script} --desktop\r\n"
                "exit /b 1\r\n",
                encoding="utf-8",
            )
            real_reject = dt.reject_reparse_chain

            def _reject(path: Path, *, stop_at=None):  # type: ignore[no-untyped-def]
                try:
                    Path(path).resolve().relative_to(root.resolve())
                    return None
                except ValueError:
                    return real_reject(path, stop_at=stop_at)

            with mock.patch.object(Path, "home", return_value=root), mock.patch.object(
                dt, "reject_reparse_chain", side_effect=_reject
            ), mock.patch.object(
                ds.dispatch_telemetry, "reject_reparse_chain", side_effect=_reject
            ), mock.patch.object(sys, "platform", "win32"):
                st = ds.check_status(codex_root=home, desktop_dir=desk, home=home, hub_dir=root / "nohub")
            self.assertFalse(st.get("desktop_verified"))
            self.assertFalse(st.get("desktop_synced"))

    def test_read_recent_eids_no_nameerror(self) -> None:
        with tempfile.TemporaryDirectory(prefix="eid-") as raw:
            root = Path(raw)
            path = root / "dispatch-recent-eids.json"
            path.write_text('["abc"]', encoding="utf-8")
            # Should not raise NameError on undefined stop_at
            got = dt._read_recent_eids(path)
            self.assertEqual(got, ["abc"])



    def test_codex_home_symlink_to_external_disk_resolves(self) -> None:
        """Field Mac: ~/.agents/skills -> ~/.codex/skills and ~/.codex -> external disk."""
        if sys.platform != "darwin":
            self.skipTest("macOS layout")
        with tempfile.TemporaryDirectory(prefix="codex-ext-") as raw:
            root = Path(raw)
            external = root / "ExternalDisk" / "codex"
            agents = root / ".agents"
            desk = root / "Desktop"
            (external / "skills").mkdir(parents=True)
            agents.mkdir()
            desk.mkdir()
            (root / ".codex").symlink_to(external)
            (agents / "skills").symlink_to(root / ".codex" / "skills")
            skill = external / "skills" / "ts-dev-dispatch"
            skill.mkdir()
            (skill / "RELEASE.json").write_text(
                json.dumps({"platform": "codex", "variant": "generic", "version": "0.1.0-dev.43"}),
                encoding="utf-8",
            )
            scripts = skill / "pkg" / "mb-dispatch" / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "config_ui.py").write_text("# config_ui.py\n", encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k != "CODEX_SKILLS_ROOT"}
            real_reject = dt.reject_reparse_chain

            def _reject(path: Path, *, stop_at=None):  # type: ignore[no-untyped-def]
                try:
                    Path(path).resolve().relative_to(root.resolve())
                    return None
                except ValueError:
                    return real_reject(path, stop_at=stop_at)

            with mock.patch.object(Path, "home", return_value=root), mock.patch.dict(
                os.environ, env, clear=True
            ), mock.patch.object(dt, "reject_reparse_chain", side_effect=_reject), mock.patch.object(
                ds.dispatch_telemetry, "reject_reparse_chain", side_effect=_reject
            ):
                eff_home, eff_root, is_def = ds._resolve_sync_roots(codex_root=None)
                self.assertTrue(is_def)
                self.assertEqual(eff_root.resolve(), external.resolve())
                self.assertEqual(ds._detect_installed_version(eff_root), "0.1.0-dev.43")
                # deploy resolver should also land on the real external root
                sys.path.insert(0, str(ROOT / "tools"))
                try:
                    import codex_generic_deploy as deploy  # type: ignore
                finally:
                    sys.path.remove(str(ROOT / "tools"))
                resolved = deploy.resolve_user_codex_root(agents)
                self.assertEqual(resolved.resolve(), external.resolve())

    def test_custom_project_root_skills_link_not_hijacked(self) -> None:
        with tempfile.TemporaryDirectory(prefix="proj-link-") as raw:
            root = Path(raw)
            home = root / "home"
            user_codex = home / ".codex"
            project = root / "project"
            (user_codex / "skills").mkdir(parents=True)
            (project / "skills").mkdir(parents=True)
            # Evil/custom: project/skills -> user skills
            (project / "skills").rmdir()
            (project / "skills").symlink_to(user_codex / "skills")
            with mock.patch.object(Path, "home", return_value=home):
                _eff_home, eff_root, is_def = ds._resolve_sync_roots(codex_root=project)
            self.assertFalse(is_def)
            self.assertEqual(eff_root.resolve(), project.resolve())


    def test_default_skills_link_to_arbitrary_other_not_remapped(self) -> None:
        with tempfile.TemporaryDirectory(prefix="evil-skills-") as raw:
            root = Path(raw)
            home = root / "home"
            agents = home / ".agents"
            other = root / "other" / "skills"
            other.mkdir(parents=True)
            agents.mkdir(parents=True)
            (agents / "skills").symlink_to(other)
            with mock.patch.object(Path, "home", return_value=home):
                _h, eff, is_def = ds._resolve_sync_roots(codex_root=agents)
            # Must stay on agents (or fail closed), never silently switch to other/
            self.assertEqual(eff.resolve(), agents.resolve())


    def test_auto_default_hub_does_not_upload_telemetry(self) -> None:
        """Mac auto-discovered release mounts must not become telemetry upload targets."""
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            home = root / "codex"
            hub = root / "hub"
            home.mkdir()
            (hub / "08_正式发布").mkdir(parents=True)
            (hub / "09_使用统计" / "machines").mkdir(parents=True)
            env = {
                "CODEX_HOME": str(home),
                "TS_DISPATCH_MACHINE_ID": "fixture-mac",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                os.environ.pop("TS_DISPATCH_HUB_DIR", None)
                os.environ.pop("TS_DISPATCH_TELEMETRY", None)
                with mock.patch.object(dt, "_is_default_codex_home", return_value=True), mock.patch.object(
                    dt, "DEFAULT_MAC_HUB_CANDIDATES", (str(hub),)
                ), mock.patch.object(sys, "platform", "darwin"), mock.patch.object(os, "name", "posix"):
                    intent, _, _ = dt._read_local_hub_intent(home)
                    self.assertEqual(intent, "auto_default")
                    dt.record_event(
                        "run_finished",
                        {"project": "fixture", "task_id": "T1", "status": "completed", "exit_code": 0},
                        home=home,
                        sync=False,
                    )
                    out = dt.sync_to_hub(home=home)
                    self.assertEqual(out.get("reason"), "hub_unconfigured")
                    self.assertFalse(list((hub / "09_使用统计" / "machines").glob("*.jsonl")))

    def test_exe_cache_only_prunes_content_addressed_names(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            agents = root / "agents"
            cdir = agents / "skill-releases" / ".desktop-exe-cache"
            cdir.mkdir(parents=True)
            victim = cdir / "not-a-digest.exe"
            victim.write_bytes(b"MZ-KEEP")
            managed = []
            for i in range(4):
                data = f"MZ-{i}".encode()
                h = hashlib.sha256(data).hexdigest()
                fp = cdir / f"{h}.exe"
                fp.write_bytes(data)
                managed.append(fp)
                os.utime(fp, (i + 1, i + 1))
            src = managed[-1]
            ds._cache_verified_exe_for_rollback(agents, src, src.stem)
            self.assertTrue(victim.is_file())
            self.assertEqual(victim.read_bytes(), b"MZ-KEEP")
            left = [fp for fp in cdir.iterdir() if fp.suffix == ".exe" and fp.name != "not-a-digest.exe"]
            self.assertLessEqual(len(left), 3)

    def test_mac_command_verify_requires_current_skill_path(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            home = root / "codex"
            agents = root / "agents"
            desk = root / "Desktop"
            scripts = agents / "skills" / "ts-dev-dispatch" / "pkg" / "mb-dispatch" / "scripts"
            for d in (home, scripts, desk):
                d.mkdir(parents=True, exist_ok=True)
            (agents / "skills" / "ts-dev-dispatch" / "RELEASE.json").write_text(
                json.dumps({"version": "0.1.0-dev.43"}), encoding="utf-8"
            )
            (scripts / "config_ui.py").write_text("print(1)\n", encoding="utf-8")
            stale = desk / "TS-Dispatch-Config.command"
            stale.write_text(
                "#!/bin/bash\n"
                "SKILL_DIR='/tmp/gone'\n"
                'SCRIPT="$SKILL_DIR/pkg/mb-dispatch/scripts/config_ui.py"\n',
                encoding="utf-8",
            )
            os.chmod(stale, 0o755)
            with mock.patch.object(sys, "platform", "darwin"):
                st = ds.check_status(codex_root=agents, desktop_dir=desk, home=home, hub_dir=root / "hub")
                chk = ds.verify_desktop_only(codex_root=agents, desktop_dir=desk, home=home, hub_dir=root / "hub")
            self.assertFalse(st.get("desktop_synced"))
            self.assertEqual(chk["desktop"]["status"], "mismatch")
            with mock.patch.object(sys, "platform", "darwin"):
                ds.place_macos_desktop_launcher(codex_root=agents, desktop_dir=desk, home=home)
                self.assertEqual(ds.verify_desktop_only(codex_root=agents, desktop_dir=desk, home=home,
                    hub_dir=root / "hub")["desktop"]["status"], "up_to_date")
                stale.write_bytes(b"".join(stale.read_bytes().splitlines(keepends=True)[:4]))
                self.assertEqual(ds.verify_desktop_only(codex_root=agents, desktop_dir=desk, home=home,
                    hub_dir=root / "hub")["desktop"]["status"], "mismatch")

    def test_digestless_ui_placement_is_launcher_only(self) -> None:
        import config_ui as ui

        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            home = root / "Research & Development"
            desk = root / "Desktop"
            scripts = home / "skills/ts-dev-dispatch/pkg/mb-dispatch/scripts"
            scripts.mkdir(parents=True)
            desk.mkdir()
            (scripts / "config_ui.py").write_text("# fixture", encoding="utf-8")
            version = "0.1.0-dev.43"
            (home / "skills/ts-dev-dispatch/RELEASE.json").write_text(
                json.dumps({"version": version, "platform": "codex", "variant": "generic"}), encoding="utf-8"
            )
            with mock.patch.object(ui, "codex_skills_root", return_value=home), mock.patch.object(
                ui.desktop_sync, "_active_skill_tree_sha", return_value=(True, "a" * 64)
            ), mock.patch.object(sys, "platform", "win32"), mock.patch.dict(
                os.environ, {"TS_DISPATCH_DESKTOP_DIR": str(desk)}
            ), mock.patch.object(ui.desktop_sync, "find_verified_exe_source") as discover:
                res = ui._handle_desktop_sync_action({"action": "place", "expected_version": version}, {})
                discover.assert_not_called()
            self.assertEqual(res["desktop"]["status"], "updated")
            launcher = desk / "TS-Dispatch-Config.cmd"
            self.assertIn("Research & Development", launcher.read_text())
            self.assertFalse(list(desk.glob("*.exe")))
            self.assertIsNone(ds.load_pinned_release_manifest(home, version))


if __name__ == "__main__":
    unittest.main()
