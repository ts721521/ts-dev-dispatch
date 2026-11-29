import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = load("build_codex_generic", ROOT / "tools/build_codex_generic.py")
deploy = load("codex_generic_deploy", ROOT / "tools/codex_generic_deploy.py")
SCRIPTS = ROOT / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"


def load_launcher():
    sys.path.insert(0, str(SCRIPTS))
    try:
        return load("codex_config_launcher_test", SCRIPTS / "config_launcher.py")
    finally:
        sys.path.remove(str(SCRIPTS))


class LauncherHandler(BaseHTTPRequestHandler):
    def log_message(self, _format, *_args):
        return

    def do_GET(self):
        launcher = self.server.launcher
        expected = f"token={urllib.parse.quote(self.server.token)}"
        if self.path.startswith("/health?") and expected in self.path:
            body = json.dumps({"app": launcher.APP_ID}).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(HTTPStatus.FORBIDDEN)


def create_source_repo(root: Path) -> tuple[Path, str]:
    repo = root / "repo"
    source = repo / "platforms/codex/dev-dispatch/source"
    scripts = source / "pkg/mb-dispatch/scripts"
    scripts.mkdir(parents=True)
    fixtures = {
        "SKILL.md": "# Dev Dispatch\n",
        "RELEASE.json": json.dumps({"platform": "codex", "variant": "generic"}),
        "anyinit.py": "VALUE = 1\n",
        "pkg/mb-dispatch/WORKFLOW.md": "# Workflow\n",
        "pkg/mb-dispatch/scripts/dispatch_mode.py": "MODES = {'single-model'}\n",
        "pkg/mb-dispatch/scripts/spawn.py": "def route():\n    return 'single-model'\n",
    }
    for relative, content in fixtures.items():
        target = source / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "core.autocrlf", "false"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        [
            "git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "-q", "-m", "fixture",
        ],
        cwd=repo,
        check=True,
    )
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()
    return repo, commit


class CodexGenericReleaseTests(unittest.TestCase):
    def test_config_launcher_reuses_concurrent_instance(self):
        launcher = load_launcher()
        with tempfile.TemporaryDirectory() as raw, patch.dict(os.environ, {"CODEX_HOME": raw}):
            servers = []
            factory_started = threading.Event()
            allow_factory = threading.Event()

            def factory(*, port=0):
                factory_started.set()
                self.assertTrue(allow_factory.wait(2))
                server = ThreadingHTTPServer(("127.0.0.1", port), LauncherHandler)
                server.token = "shared-token"
                server.launcher = launcher
                servers.append(server)
                return server

            first_result = []
            first = threading.Thread(
                target=lambda: first_result.append(
                    launcher.run(factory, open_browser=False)
                ),
                daemon=True,
            )
            first.start()
            self.assertTrue(factory_started.wait(2))
            record = Path(raw) / "config-ui-instance.json"
            second_result = []
            with patch.object(launcher.webbrowser, "open") as opened:
                second = threading.Thread(
                    target=lambda: second_result.append(
                        launcher.run(factory, open_browser=True)
                    ),
                    daemon=True,
                )
                second.start()
                time.sleep(0.05)
                self.assertTrue(second.is_alive())
                allow_factory.set()
                second.join(2)
            self.assertEqual(second_result, [0])
            self.assertEqual(len(servers), 1)
            opened.assert_called_once()
            self.assertIn("127.0.0.1", opened.call_args.args[0])
            self.assertIn("shared-token", opened.call_args.args[0])
            servers[0].shutdown()
            first.join(2)
            self.assertEqual(first_result, [0])
            self.assertFalse(record.exists())

    def test_config_launcher_recovers_stale_record_when_lock_is_free(self):
        launcher = load_launcher()
        with tempfile.TemporaryDirectory() as raw, patch.dict(os.environ, {"CODEX_HOME": raw}):
            record = Path(raw) / "config-ui-instance.json"
            record.write_text(
                json.dumps({"app": launcher.APP_ID, "port": 9, "token": "stale"}),
                encoding="utf-8",
            )
            servers = []

            def factory(*, port=0):
                server = ThreadingHTTPServer(("127.0.0.1", port), LauncherHandler)
                server.token = "fresh-token"
                server.launcher = launcher
                servers.append(server)
                return server

            result = []
            thread = threading.Thread(
                target=lambda: result.append(launcher.run(factory, open_browser=False)),
                daemon=True,
            )
            thread.start()
            deadline = time.monotonic() + 2
            current = None
            while time.monotonic() < deadline:
                try:
                    current = json.loads(record.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    current = None
                if current and current.get("token") == "fresh-token":
                    break
                time.sleep(0.01)
            self.assertEqual(current["token"], "fresh-token")
            servers[0].shutdown()
            thread.join(2)
            self.assertEqual(result, [0])
            self.assertFalse(record.exists())

    def test_locked_current_install_is_preserved(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            current = root / "skills/ts-dev-dispatch"
            current.mkdir(parents=True)
            marker = current / "keep.txt"
            marker.write_text("existing installation")
            release = root / "release"
            release.mkdir()
            with patch.object(deploy, "_check_payload"), \
                 patch.object(deploy.os, "replace", side_effect=PermissionError("locked")), \
                 self.assertRaises(PermissionError):
                deploy._publish_release(release, root)
            self.assertEqual(marker.read_text(), "existing installation")

    def test_catalog_binds_published_generic_release(self):
        catalog = json.loads((ROOT / "platforms/codex/catalog.json").read_text(encoding="utf-8"))
        release_path = ROOT / catalog["published_release"]
        release = json.loads(release_path.read_text(encoding="utf-8"))
        self.assertEqual(catalog["version"], release["version"])
        self.assertEqual(catalog["generic_release"]["tree_sha256"], release["tree_sha256"])
        self.assertEqual(catalog["generic_release"]["archive_sha256"], release["archive_sha256"])

    def test_d_mode_pins_workers_and_keeps_reviewers_tiered(self):
        scripts = ROOT / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"
        with tempfile.TemporaryDirectory() as raw, patch.dict(
            os.environ, {"CODEX_HOME": raw}
        ):
            sys.path.insert(0, str(scripts))
            try:
                spawn = load("codex_generic_spawn", scripts / "spawn.py")
                mode = load("codex_generic_mode", scripts / "dispatch_mode.py")
            finally:
                sys.path.remove(str(scripts))
            self.assertIn("single-model", mode.MODES)
            config = spawn.codex_runtime.load_config()
            for tier in ("T0", "T1", "T2", "T3"):
                self.assertEqual(
                    spawn.worker_route(tier, "single-model", escalate=True)[0],
                    config["single_model"],
                )
            for tier, model, effort in (
                ("T0", config["single_model"], "medium"),
                ("T1", config["single_model"], "medium"),
                ("T2", config["single_model"], "high"),
                ("T3", config["single_model"], "high"),
            ):
                route = spawn.review_route("single-model", tier)
                self.assertEqual((route[0], route[2]), (model, effort))
            self.assertFalse(spawn.flash_all_escalate("single-model", True, 2))

    def test_build_is_reproducible_and_install_is_atomic(self):
        with tempfile.TemporaryDirectory() as raw:
            temporary = Path(raw)
            repo, commit = create_source_repo(temporary)
            first = temporary / "first.zip"
            second = temporary / "second.zip"
            one = builder.build(repo, first, version="0.1.0-dev.4", source_commit=commit)
            two = builder.build(repo, second, version="0.1.0-dev.4", source_commit=commit)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            self.assertEqual(one["sha256"], two["sha256"])

            codex_root = temporary / "codex"
            current = codex_root / "skills/ts-dev-dispatch"
            current.mkdir(parents=True)
            (current / "keep.txt").write_text("previous dev-dispatch", encoding="utf-8")
            legacy = codex_root / "skills/mb-dispatch-any"
            legacy.mkdir(parents=True)
            (legacy / "SKILL.md").write_text("legacy router", encoding="utf-8")
            (legacy / "MANIFEST.json").write_text(json.dumps({
                "platform": "codex", "variant": "generic", "version": "0.1.0-dev.3"
            }), encoding="utf-8")
            project_skill = codex_root / "skills/mb-dispatch"
            project_skill.mkdir()
            (project_skill / "SKILL.md").write_text("project-specific", encoding="utf-8")
            result = deploy.install(first, str(one["sha256"]), codex_root)
            self.assertEqual(result["version"], "0.1.0-dev.4")
            self.assertTrue((codex_root / "skills/ts-dev-dispatch/RELEASE.json").is_file())
            self.assertTrue((codex_root / "skill-releases/ts-dev-dispatch/0.1.0-dev.4").is_dir())
            self.assertTrue((codex_root / "skills/.ts-dev-dispatch.backup/keep.txt").is_file())
            self.assertEqual(result["legacy"]["status"], "retired")
            self.assertFalse(legacy.exists())
            self.assertTrue(Path(result["legacy"]["path"]).is_dir())
            self.assertEqual((project_skill / "SKILL.md").read_text(), "project-specific")
            self.assertEqual(
                [path.relative_to(codex_root / "skills/ts-dev-dispatch").as_posix()
                 for path in (codex_root / "skills/ts-dev-dispatch").rglob("SKILL.md")],
                ["SKILL.md"],
            )

    def test_unknown_legacy_entry_is_retained(self):
        with tempfile.TemporaryDirectory() as raw:
            codex_root = Path(raw)
            legacy = codex_root / "skills/mb-dispatch-any"
            legacy.mkdir(parents=True)
            (legacy / "SKILL.md").write_text("unknown package", encoding="utf-8")
            result = deploy._retire_legacy_generic(codex_root)
            self.assertEqual(result["status"], "retained-unknown")
            self.assertTrue(legacy.is_dir())

    def test_upgrade_retires_previous_name_and_rollback_keeps_ts_name(self):
        with tempfile.TemporaryDirectory() as raw:
            temporary = Path(raw)
            repo, commit = create_source_repo(temporary)
            archive = temporary / "release.zip"
            built = builder.build(repo, archive, version="0.1.0-dev.18", source_commit=commit)
            root = temporary / "agents"
            previous_archive = temporary / "previous.zip"
            previous = builder.build(repo, previous_archive, version="0.1.0-dev.17", source_commit=commit)
            prior = deploy.install(previous_archive, previous["sha256"], root)
            historical = root / "skill-releases/dev-dispatch/0.1.0-dev.17"
            historical.parent.mkdir(parents=True)
            Path(prior["release"]).rename(historical)
            old = root / "skills/dev-dispatch"
            old.mkdir(parents=True)
            (old / "SKILL.md").write_text("old installation", encoding="utf-8")
            (old / "MANIFEST.json").write_text(json.dumps({
                "platform": "codex", "variant": "generic", "version": "0.1.0-dev.17"
            }), encoding="utf-8")
            result = deploy.install(archive, built["sha256"], root)
            self.assertEqual(Path(result["directory"]).name, "ts-dev-dispatch")
            self.assertEqual(result["renamed_legacy"]["status"], "retired")
            self.assertFalse(old.exists())
            retired = Path(result["renamed_legacy"]["path"])
            self.assertEqual((retired / "SKILL.md").read_text(), "old installation")
            rolled = deploy.rollback(root, "0.1.0-dev.18")
            self.assertEqual(Path(rolled["directory"]).name, "ts-dev-dispatch")
            self.assertFalse(old.exists())
            rolled = deploy.rollback(root, "0.1.0-dev.17")
            self.assertEqual(Path(rolled["directory"]).name, "ts-dev-dispatch")
            self.assertFalse(old.exists())

    def test_unknown_previous_name_is_reported_without_moving_it(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            old = root / "skills/dev-dispatch"
            old.mkdir(parents=True)
            (old / "SKILL.md").write_text("user-owned entry", encoding="utf-8")
            result = deploy._retire_legacy_generic(root, deploy.PREVIOUS_SKILL_NAME)
            self.assertEqual(result["status"], "retained-unknown")
            self.assertTrue(old.is_dir())

    def test_manifest_identifies_codex_generic_release(self):
        with tempfile.TemporaryDirectory() as raw:
            temporary = Path(raw)
            repo, commit = create_source_repo(temporary)
            archive = temporary / "release.zip"
            result = builder.build(
                repo, archive, version="0.1.0-dev.4", source_commit=commit
            )
            manifest, _ = builder.packaging.audit_zip(
                archive.read_bytes(), hashlib.sha256(archive.read_bytes()).hexdigest()
            )
            self.assertEqual(manifest["platform"], "codex")
            self.assertEqual(manifest["variant"], "generic")
            release = json.loads(
                (repo / "platforms/codex/dev-dispatch/source/RELEASE.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(release["platform"], manifest["platform"])
            self.assertEqual(result["version"], "0.1.0-dev.4")

    def test_build_uses_commit_despite_crlf_and_uncommitted_changes(self):
        with tempfile.TemporaryDirectory() as raw:
            temporary = Path(raw)
            repo, commit = create_source_repo(temporary)
            source = repo / "platforms/codex/dev-dispatch/source"
            skill = source / "SKILL.md"
            original = skill.read_bytes()
            baseline = builder.build(repo, temporary / "base.zip", version="1", source_commit=commit)
            skill.write_bytes(original.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
            crlf = builder.build(repo, temporary / "crlf.zip", version="1", source_commit=commit)
            self.assertEqual(crlf["sha256"], baseline["sha256"])
            skill.write_text("modified\n", encoding="utf-8")
            (source / "extra.txt").write_text("untracked package file\n", encoding="utf-8")
            changed = builder.build(repo, temporary / "changed.zip", version="1", source_commit=commit)
            self.assertEqual(changed["sha256"], baseline["sha256"])
            # Publication must still reject tampering of the materialized staging tree.
            with self.assertRaisesRegex(builder.packaging.PackagingError, "staged package bytes"):
                builder._verify_staged_source(repo, source, commit)

    def test_cli_failure_explains_git_stage_without_dumping_source(self):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            repo, _ = create_source_repo(root)
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = builder.main(["--repo-root", str(repo), "--output", str(root / "x.zip"),
                                     "--version", "1", "--source-commit", "0" * 40])
            self.assertEqual(code, 2)
            self.assertIn("git rev-parse failed (exit", err.getvalue())

    def test_build_rejects_missing_commit(self):
        with tempfile.TemporaryDirectory() as raw:
            temporary = Path(raw)
            repo, _commit = create_source_repo(temporary)
            with self.assertRaises(builder.packaging.PackagingError):
                builder.build(
                    repo,
                    temporary / "missing.zip",
                    version="1",
                    source_commit="0" * 40,
                )

    def test_staged_config_app_bundle_supports_one_click_skill_install(self):
        app_builder = load("build_codex_config_app", ROOT / "tools/build_codex_config_app.py")
        with tempfile.TemporaryDirectory() as raw:
            temporary = Path(raw)
            repo, commit = create_source_repo(temporary)
            archive = temporary / "ts-dev-dispatch-0.1.0-dev.33.zip"
            meta = builder.build(repo, archive, version="0.1.0-dev.33", source_commit=commit)
            stage_dir = temporary / "stage"
            entry = app_builder.stage_app_bundle(ROOT, stage_dir, archive, meta)
            self.assertTrue(entry.is_file())
            self.assertTrue((stage_dir / "bundled_release/ts-dev-dispatch.zip").is_file())

            skills_root = temporary / "agents"
            home = temporary / "codex_home"
            home.mkdir()
            env = {
                **os.environ,
                "CODEX_HOME": str(home),
                "CODEX_SKILLS_ROOT": str(skills_root),
            }
            check = subprocess.run(
                [sys.executable, str(entry), "--self-check"],
                env=env, capture_output=True, text=True, encoding="utf-8", check=True,
            )
            report = json.loads(check.stdout.strip())
            self.assertTrue(report["ok"])
            self.assertTrue(report["skill_install"]["can_install"])
            self.assertFalse(report["skill_install"]["up_to_date"])

            desk = temporary / "Desktop"
            desk.mkdir()
            (desk / "TS-Dispatch-Config-v0.1.0-dev.31.exe").write_bytes(b"old")

            # Build pre-v33 (0.1.0-dev.32) package WITHOUT dispatch_telemetry.py first for rollback verification
            v32_dir = temporary / "rel32"
            v32_dir.mkdir()
            v32_zip = v32_dir / "ts-dev-dispatch-0.1.0-dev.32.zip"
            meta32 = builder.build(repo, v32_zip, version="0.1.0-dev.32", source_commit=commit)
            exe32_bytes = b"MZ-green-config-v32"
            exe32_sha = hashlib.sha256(exe32_bytes).hexdigest()
            (v32_dir / "TS-Dispatch-Config.exe").write_bytes(exe32_bytes)
            (v32_dir / "build-manifest.json").write_text(
                json.dumps(
                    {
                        "version": "0.1.0-dev.32",
                        "config_app": {"sha256": exe32_sha},
                        "skill_archive": {"sha256": meta32["sha256"], "tree_sha256": meta32["tree_sha256"]},
                    }
                ),
                encoding="utf-8",
            )
            deploy.install(v32_zip, str(meta32["sha256"]), skills_root, sync_desktop=False)

            # Copy real desktop_sync + dispatch_telemetry + dispatch_lock into fixture repo for 0.1.0-dev.33
            for mod_name in ("dispatch_lock.py", "dispatch_telemetry.py", "desktop_sync.py"):
                (repo / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts" / mod_name).write_text(
                    (SCRIPTS / mod_name).read_text(encoding="utf-8"), encoding="utf-8"
                )
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(
                ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-q", "-m", "add sync"],
                cwd=repo, check=True,
            )
            commit2 = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
            ).stdout.strip()

            # Negative check (#6): mixing v32 manifest/EXE alongside v33 ZIP must NOT place v32 EXE as v33!
            mixed_dir = temporary / "mixed"
            mixed_dir.mkdir()
            mixed_zip = mixed_dir / "ts-dev-dispatch-0.1.0-dev.33.zip"
            meta33 = builder.build(repo, mixed_zip, version="0.1.0-dev.33", source_commit=commit2)
            (mixed_dir / "TS-Dispatch-Config.exe").write_bytes(exe32_bytes)
            (mixed_dir / "build-manifest.json").write_text(
                (v32_dir / "build-manifest.json").read_text(encoding="utf-8"), encoding="utf-8"
            )
            mixed_inst = deploy.install(mixed_zip, str(meta33["sha256"]), skills_root, desktop_dir=desk)
            self.assertEqual(mixed_inst["desktop"]["status"], "unavailable")
            self.assertFalse((desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").exists())

            # Valid v33 manifest binding version + zip + tree + exe
            v33_dir = temporary / "rel33"
            v33_dir.mkdir()
            real_zip = v33_dir / "ts-dev-dispatch-0.1.0-dev.33.zip"
            real_zip.write_bytes(mixed_zip.read_bytes())
            fake_bytes = b"MZ-green-config-v33"
            fake_sha = hashlib.sha256(fake_bytes).hexdigest()
            (v33_dir / "TS-Dispatch-Config.exe").write_bytes(fake_bytes)
            (v33_dir / "build-manifest.json").write_text(
                json.dumps(
                    {
                        "version": "0.1.0-dev.33",
                        "config_app": {"sha256": fake_sha},
                        "skill_archive": {"sha256": meta33["sha256"], "tree_sha256": meta33["tree_sha256"]},
                    }
                ),
                encoding="utf-8",
            )
            # Pin v32 manifest in release store as well so rollback can restore v32 EXE
            (skills_root / "skill-releases/ts-dev-dispatch/0.1.0-dev.32/build-manifest.json").write_bytes(
                (v32_dir / "build-manifest.json").read_bytes()
            )
            hub_sim = temporary / "hub"
            hub_rel32 = hub_sim / "08_正式发布/v0.1.0-dev.32"
            hub_rel32.mkdir(parents=True)
            (hub_rel32 / "TS-Dispatch-Config.exe").write_bytes(exe32_bytes)
            (hub_rel32 / "build-manifest.json").write_bytes((v32_dir / "build-manifest.json").read_bytes())

            installed = deploy.install(real_zip, str(meta33["sha256"]), skills_root, desktop_dir=desk)
            self.assertEqual(installed["desktop"]["status"], "updated")
            self.assertEqual((desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").read_bytes(), fake_bytes)
            self.assertFalse((desk / "TS-Dispatch-Config-v0.1.0-dev.31.exe").exists())

            # Rollback .33 -> .32 strips incompatible hub_dir and restores v32 Desktop EXE (#11)
            (home / "dispatch.json").write_text(
                json.dumps({"sandbox_mode": "workspace-write", "hub_dir": str(hub_sim)}),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"CODEX_HOME": str(home), "TS_DISPATCH_HUB_DIR": str(hub_sim)}):
                rolled = deploy.rollback(skills_root, "0.1.0-dev.32", desktop_dir=desk)
            self.assertTrue(rolled["config_migrated"])
            self.assertNotIn("hub_dir", json.loads((home / "dispatch.json").read_text(encoding="utf-8")))
            self.assertTrue((home / "dispatch.pre-rollback.json").is_file())
            self.assertEqual((desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").read_bytes(), exe32_bytes)
            self.assertFalse((desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").exists())


if __name__ == "__main__":
    unittest.main()
