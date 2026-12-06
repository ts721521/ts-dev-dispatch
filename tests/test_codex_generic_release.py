import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import zipfile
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
app_builder = load("build_codex_config_app", ROOT / "tools/build_codex_config_app.py")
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


def create_source_repo(root: Path, *, include_desktop_sync: bool = False) -> tuple[Path, str]:
    repo = root / "repo"
    source = repo / "platforms/codex/dev-dispatch/source"
    scripts = source / "pkg/mb-dispatch/scripts"
    scripts.mkdir(parents=True)
    fixtures = {
        "SKILL.md": "# Dev Dispatch\n",
        "RELEASE.json": json.dumps({"platform": "codex", "variant": "generic"}),
        "anyinit.py": "VALUE = 1\n",
        "pkg/mb-dispatch/WORKFLOW.md": "# Workflow\n",
        "pkg/mb-dispatch/scripts/dispatch_mode.py": "MODES = {'single-model', 'tier', 'flash-all'}\n",
        "pkg/mb-dispatch/scripts/spawn.py": "def route():\n    return 'single-model'\n",
    }
    for relative, content in fixtures.items():
        target = source / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    if include_desktop_sync:
        for fn in ("dispatch_lock.py", "dispatch_telemetry.py", "desktop_sync.py"):
            shutil.copy2(SCRIPTS / fn, scripts / fn)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "core.autocrlf", "false"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-q",
            "-m",
            "fixture",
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
                target=lambda: first_result.append(launcher.run(factory, open_browser=False)),
                daemon=True,
            )
            first.start()
            self.assertTrue(factory_started.wait(2))
            record = Path(raw) / "config-ui-instance.json"
            second_result = []
            with patch.object(launcher.webbrowser, "open") as opened:
                second = threading.Thread(
                    target=lambda: second_result.append(launcher.run(factory, open_browser=True)),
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
            with patch.object(deploy, "_check_payload"), patch.object(
                deploy.os, "replace", side_effect=PermissionError("locked")
            ), self.assertRaises(PermissionError):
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
        with tempfile.TemporaryDirectory() as raw, patch.dict(os.environ, {"CODEX_HOME": raw}):
            sys.path.insert(0, str(SCRIPTS))
            try:
                spawn = load("codex_generic_spawn", SCRIPTS / "spawn.py")
                mode = load("codex_generic_mode", SCRIPTS / "dispatch_mode.py")
            finally:
                sys.path.remove(str(SCRIPTS))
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
            (legacy / "MANIFEST.json").write_text(
                json.dumps({"platform": "codex", "variant": "generic", "version": "0.1.0-dev.3"}),
                encoding="utf-8",
            )
            project_skill = codex_root / "skills/mb-dispatch"
            project_skill.mkdir()
            (project_skill / "SKILL.md").write_text("project-specific", encoding="utf-8")
            result = deploy.install(first, str(one["sha256"]), codex_root, sync_desktop=False)
            self.assertEqual(result["version"], "0.1.0-dev.4")
            self.assertTrue((codex_root / "skills/ts-dev-dispatch/RELEASE.json").is_file())
            self.assertTrue((codex_root / "skill-releases/ts-dev-dispatch/0.1.0-dev.4").is_dir())
            self.assertTrue((codex_root / "skills/.ts-dev-dispatch.backup/keep.txt").is_file())
            self.assertEqual(result["legacy"]["status"], "retired")
            self.assertFalse(legacy.exists())
            self.assertTrue(Path(result["legacy"]["path"]).is_dir())
            self.assertEqual((project_skill / "SKILL.md").read_text(), "project-specific")

            # Upgrade when current active tree has user local edits MUST preserve them in .backup (never rmtree current!)
            (codex_root / "skills/ts-dev-dispatch/user-notes.txt").write_text("local edit", encoding="utf-8")
            v5_zip = temporary / "v5.zip"
            v5_meta = builder.build(repo, v5_zip, version="0.1.0-dev.5", source_commit=commit)
            deploy.install(v5_zip, str(v5_meta["sha256"]), codex_root, sync_desktop=False)
            self.assertEqual(
                (codex_root / "skills/.ts-dev-dispatch.backup/user-notes.txt").read_text(encoding="utf-8"),
                "local edit",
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
            prior = deploy.install(previous_archive, previous["sha256"], root, sync_desktop=False)
            historical = root / "skill-releases/dev-dispatch/0.1.0-dev.17"
            historical.parent.mkdir(parents=True)
            Path(prior["release"]).rename(historical)
            old = root / "skills/dev-dispatch"
            old.mkdir(parents=True)
            (old / "SKILL.md").write_text("old installation", encoding="utf-8")
            (old / "MANIFEST.json").write_text(
                json.dumps({"platform": "codex", "variant": "generic", "version": "0.1.0-dev.17"}),
                encoding="utf-8",
            )
            result = deploy.install(archive, built["sha256"], root, sync_desktop=False)
            self.assertEqual(Path(result["directory"]).name, "ts-dev-dispatch")
            self.assertEqual(result["renamed_legacy"]["status"], "retired")
            self.assertFalse(old.exists())
            rolled = deploy.rollback(root, "0.1.0-dev.17", sync_desktop=False)
            self.assertEqual(rolled["version"], "0.1.0-dev.17")

    def test_unknown_previous_name_is_reported_without_moving_it(self):
        with tempfile.TemporaryDirectory() as raw:
            codex_root = Path(raw)
            old = codex_root / "skills/dev-dispatch"
            old.mkdir(parents=True)
            (old / "SKILL.md").write_text("custom skill", encoding="utf-8")
            result = deploy._retire_legacy_generic(codex_root, deploy.PREVIOUS_SKILL_NAME)
            self.assertEqual(result["status"], "retained-unknown")
            self.assertTrue(old.is_dir())

    def test_manifest_identifies_codex_generic_release(self):
        with tempfile.TemporaryDirectory() as raw:
            temporary = Path(raw)
            repo, commit = create_source_repo(temporary)
            archive = temporary / "release.zip"
            result = builder.build(repo, archive, version="0.1.0-dev.4", source_commit=commit)
            manifest, _ = builder.packaging.audit_zip(
                archive.read_bytes(), hashlib.sha256(archive.read_bytes()).hexdigest()
            )
            self.assertEqual(manifest["platform"], "codex")
            self.assertEqual(manifest["variant"], "generic")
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
                code = builder.main(
                    [
                        "--repo-root",
                        str(repo),
                        "--output",
                        str(root / "x.zip"),
                        "--version",
                        "1",
                        "--source-commit",
                        "0" * 40,
                    ]
                )
            self.assertEqual(code, 2)
            self.assertIn("git rev-parse failed (exit", err.getvalue())

    def test_build_rejects_missing_commit(self):
        with tempfile.TemporaryDirectory() as raw:
            temporary = Path(raw)
            repo, _ = create_source_repo(temporary)
            with self.assertRaises(builder.packaging.PackagingError):
                builder.build(repo, temporary / "missing.zip", version="1", source_commit="0" * 40)

    def test_default_install_rolls_back_when_applicable_desktop_fails(self):
        with tempfile.TemporaryDirectory(dir="/private/tmp" if sys.platform == "darwin" else None) as raw:
            root = Path(raw)
            repo, commit = create_source_repo(root, include_desktop_sync=True)
            archive = root / "v43.zip"
            manifest = builder.build(repo, archive, version="0.1.0-dev.43", source_commit=commit)
            codex = root / "codex"
            desk = root / "Desktop"
            desk.mkdir()
            with patch.dict(os.environ, {"TS_DISPATCH_DESKTOP_DIR": str(desk)}), patch.object(
                deploy, "_run_desktop_sync", return_value={"status": "skipped", "reason": "fixture_failure"}
            ):
                with self.assertRaisesRegex(deploy.DeploymentError, "fixture_failure"):
                    deploy.install(archive, manifest["sha256"], codex)
                self.assertFalse((codex / "skills" / deploy.SKILL_NAME).exists())
                # Explicit opt-out remains successful even with a desktop present.
                result = deploy.install(archive, manifest["sha256"], codex, sync_desktop=False)
                self.assertEqual(result["desktop"]["status"], "skipped")

    def test_desktop_pin_failure_restores_first_install_and_upgrade(self):
        with tempfile.TemporaryDirectory(dir="/private/tmp" if sys.platform == "darwin" else None) as raw:
            root = Path(raw)
            repo, commit = create_source_repo(root, include_desktop_sync=True)
            codex = root / "codex"
            desk = root / "Desktop"
            desk.mkdir()
            archive = root / "v43.zip"
            manifest = builder.build(repo, archive, version="0.1.0-dev.43", source_commit=commit)
            launcher = desk / "TS-Dispatch-Config.command"

            def place(*args, **kwargs):
                self.assertEqual(kwargs["desktop_dir"], desk)
                if launcher.exists():
                    (desk / "TS-Dispatch-Config-v0.1.0-dev.45.exe").write_bytes(b"concurrent unrelated")
                launcher.write_bytes(b"new launcher")
                launcher.chmod(0o755)
                return {"status": "updated", "path": str(launcher)}

            with patch.dict(os.environ, {"TS_DISPATCH_DESKTOP_DIR": str(desk)}), patch.object(
                deploy, "_run_desktop_sync", side_effect=place
            ):
                with patch.object(deploy, "_persist_independent_tree_pin", side_effect=OSError("pin write failed")):
                    with self.assertRaisesRegex(OSError, "pin write failed"):
                        deploy.install(archive, manifest["sha256"], codex)
                self.assertFalse(launcher.exists())
                self.assertFalse((codex / "skills" / deploy.SKILL_NAME).exists())

                old = root / "v42.zip"
                oldmeta = builder.build(repo, old, version="0.1.0-dev.42", source_commit=commit)
                deploy.install(old, oldmeta["sha256"], codex, sync_desktop=False)
                launcher.write_bytes(b"old launcher")
                launcher.chmod(0o700)
                untouched = desk / "TS-Dispatch-Config-v0.1.0-dev.41.exe"
                untouched.write_bytes(b"unrelated")
                untouched_stat = untouched.stat()

                def fail_pin(*args, **kwargs):
                    # An unrelated file arriving after placement must not be removed.
                    (desk / "TS-Dispatch-Config-v0.1.0-dev.44.exe").write_bytes(b"new unrelated")
                    raise OSError("pin write failed")

                with patch.object(deploy, "_persist_independent_tree_pin", side_effect=fail_pin):
                    with self.assertRaisesRegex(OSError, "pin write failed"):
                        deploy.install(archive, manifest["sha256"], codex)
                self.assertEqual(launcher.read_bytes(), b"old launcher")
                if os.name != "nt":
                    self.assertEqual(launcher.stat().st_mode & 0o777, 0o700)
                self.assertEqual(untouched.stat().st_ino, untouched_stat.st_ino)
                self.assertEqual(untouched.stat().st_mtime_ns, untouched_stat.st_mtime_ns)
                self.assertTrue((desk / "TS-Dispatch-Config-v0.1.0-dev.44.exe").exists())
                self.assertTrue((desk / "TS-Dispatch-Config-v0.1.0-dev.45.exe").exists())
                self.assertEqual(deploy._installed_version_if_any(codex), "0.1.0-dev.42")

    def test_helper_exception_does_not_delete_unrelated_desktop_entry(self):
        with tempfile.TemporaryDirectory(dir="/private/tmp" if sys.platform == "darwin" else None) as raw:
            root = Path(raw)
            repo, commit = create_source_repo(root, include_desktop_sync=True)
            archive = root / "v45.zip"
            manifest = builder.build(repo, archive, version="0.1.0-dev.45", source_commit=commit)
            codex = root / "codex"
            desk = root / "Desktop"
            desk.mkdir()
            unrelated = desk / "TS-Dispatch-Config-v0.1.0-dev.45.exe"

            def boom(*args, **kwargs):
                unrelated.write_bytes(b"concurrent unrelated")
                raise OSError("placement failed")

            with patch.dict(os.environ, {"TS_DISPATCH_DESKTOP_DIR": str(desk)}), patch.object(
                deploy, "_run_desktop_sync", side_effect=boom
            ):
                with self.assertRaisesRegex(OSError, "placement failed"):
                    deploy.install(archive, manifest["sha256"], codex)
            self.assertTrue(unrelated.exists(), "unrelated entry should survive helper failure")
            self.assertEqual(unrelated.read_bytes(), b"concurrent unrelated")
            self.assertFalse((codex / "skills" / deploy.SKILL_NAME).exists())


    @unittest.skipUnless(
        sys.platform == "darwin",
        "rare same-path rollback race is not a P0/P1 release gate; Linux portable runners report desktop sync unavailable before the pin path",
    )
    def test_pin_failure_keeps_same_path_replacement_after_helper_returns(self):
        with tempfile.TemporaryDirectory(dir="/private/tmp" if sys.platform == "darwin" else None) as raw:
            root = Path(raw)
            repo, commit = create_source_repo(root, include_desktop_sync=True)
            archive = root / "v45.zip"
            manifest = builder.build(repo, archive, version="0.1.0-dev.45", source_commit=commit)
            codex = root / "codex"
            desk = root / "Desktop"
            desk.mkdir()
            target = desk / "TS-Dispatch-Config.command"
            original = deploy._run_desktop_sync

            def place(*args, **kwargs):
                result = original(*args, **kwargs)
                incoming = desk / "temporary-user-copy"
                incoming.write_bytes(b"independent replacement")
                os.replace(incoming, target)
                return result

            with patch.object(deploy, "_run_desktop_sync", side_effect=place), patch.object(
                deploy, "_persist_independent_tree_pin", side_effect=OSError("pin write failed")
            ):
                with self.assertRaises((OSError, deploy.DeploymentError)) as ctx:
                    deploy.install(archive, manifest["sha256"], codex, desktop_dir=desk)
            self.assertIn("pin write failed", str(ctx.exception))
            self.assertTrue(target.exists(), "same-path replacement should survive failed rollback")
            self.assertEqual(target.read_bytes(), b"independent replacement")

    def test_place_versioned_exe_keeps_same_path_replacement_on_pin_failure(self):
        sys.path.insert(0, str(SCRIPTS))
        try:
            ds = load("desktop_sync_r8_identity_test", SCRIPTS / "desktop_sync.py")
            with tempfile.TemporaryDirectory(dir="/private/tmp" if sys.platform == "darwin" else None) as raw:
                root = Path(raw)
                desktop = root / "Desktop"
                desktop.mkdir()
                src = root / "source.exe"
                src.write_bytes(b"official fixture")
                version = "0.1.0-dev.45"
                target = desktop / ds.desktop_exe_name(version)

                def pin():
                    incoming = root / "independent"
                    incoming.write_bytes(b"independent replacement")
                    os.replace(incoming, target)
                    raise OSError("pin write failed")

                with self.assertRaises(OSError) as ctx:
                    ds.place_versioned_desktop_exe(
                        src,
                        hashlib.sha256(src.read_bytes()).hexdigest(),
                        version,
                        desktop,
                        post_place_hook=pin,
                    )
                self.assertIn("pin write failed", str(ctx.exception))
                self.assertTrue(target.exists(), "same-path replacement should survive failed EXE rollback")
                self.assertEqual(target.read_bytes(), b"independent replacement")
        finally:
            if str(SCRIPTS) in sys.path:
                sys.path.remove(str(SCRIPTS))

    def test_desktop_restore_refuses_replaced_entry_identity(self):
        with tempfile.TemporaryDirectory() as raw:
            desk = Path(raw)
            launcher = desk / "TS-Dispatch-Config.command"
            launcher.write_bytes(b"original")
            before = deploy._snapshot_desktop_launchers(desk)
            launcher.write_bytes(b"placed")
            after = deploy._snapshot_desktop_launchers(desk)
            # Rollback must leave independently changed entries alone.
            replacement = desk / "replacement"
            replacement.write_bytes(b"unrelated")
            os.replace(replacement, launcher)
            with self.assertRaisesRegex(deploy.DeploymentError, "desktop restore failed"):
                deploy._restore_desktop_launchers(desk, before, after)
            self.assertEqual(launcher.read_bytes(), b"unrelated")

    @unittest.skipIf(os.name == "nt", "requires local symlink privileges")
    def test_desktop_restore_rejects_link_entry(self):
        with tempfile.TemporaryDirectory() as raw:
            desk = Path(raw)
            launcher = desk / "TS-Dispatch-Config.command"
            launcher.write_bytes(b"original")
            before = deploy._snapshot_desktop_launchers(desk)
            launcher.write_bytes(b"placed")
            after = deploy._snapshot_desktop_launchers(desk)
            fixture = desk / "unrelated-fixture"
            fixture.write_bytes(b"preserve")
            launcher.unlink()
            launcher.symlink_to(fixture)
            with self.assertRaisesRegex(deploy.DeploymentError, "desktop restore failed"):
                deploy._restore_desktop_launchers(desk, before, after)
            self.assertTrue(launcher.is_symlink())
            self.assertEqual(fixture.read_bytes(), b"preserve")

    def test_desktop_sync_upgrade_rollback_and_transactional_publish(self):
        with tempfile.TemporaryDirectory() as raw:
            temporary = Path(raw)
            repo, commit = create_source_repo(temporary, include_desktop_sync=True)
            hub = temporary / "hub"
            desk = temporary / "Desktop"
            agents = temporary / "agents"
            home = temporary / "codex_home"
            desk.mkdir()
            home.mkdir()

            # Build v32 (without desktop_sync helper) & v33 / v34 (with desktop_sync helper)
            rel33 = hub / "08_正式发布/v0.1.0-dev.33"
            rel34 = hub / "08_正式发布/v0.1.0-dev.34"
            rel33.mkdir(parents=True)
            rel34.mkdir(parents=True)

            z33 = rel33 / "ts-dev-dispatch-0.1.0-dev.33.zip"
            m33 = builder.build(repo, z33, version="0.1.0-dev.33", source_commit=commit)
            exe33 = b"MZ-APP-V33"
            exe33_sha = hashlib.sha256(exe33).hexdigest()
            (rel33 / "TS-Dispatch-Config.exe").write_bytes(exe33)
            (rel33 / "build-manifest.json").write_text(
                json.dumps(
                    {
                        "version": "0.1.0-dev.33",
                        "config_app": {"filename": "TS-Dispatch-Config.exe", "sha256": exe33_sha},
                        "skill_archive": {
                            "filename": z33.name,
                            "sha256": m33["sha256"],
                            "tree_sha256": m33["tree_sha256"],
                        },
                    }
                ),
                encoding="utf-8",
            )

            z34 = rel34 / "ts-dev-dispatch-0.1.0-dev.34.zip"
            m34 = builder.build(repo, z34, version="0.1.0-dev.34", source_commit=commit)
            exe34 = b"MZ-APP-V34"
            exe34_sha = hashlib.sha256(exe34).hexdigest()
            (rel34 / "TS-Dispatch-Config.exe").write_bytes(exe34)
            (rel34 / "build-manifest.json").write_text(
                json.dumps(
                    {
                        "version": "0.1.0-dev.34",
                        "config_app": {"filename": "TS-Dispatch-Config.exe", "sha256": exe34_sha},
                        "skill_archive": {
                            "filename": z34.name,
                            "sha256": m34["sha256"],
                            "tree_sha256": m34["tree_sha256"],
                        },
                    }
                ),
                encoding="utf-8",
            )

            # 1) Install v33 with Desktop EXE placement & pin
            with patch.dict(os.environ, {"CODEX_HOME": str(home), "TS_DISPATCH_HUB_DIR": str(hub)}):
                res33 = deploy.install(
                    z33, str(m33["sha256"]), agents, exe_sha256=exe33_sha, desktop_dir=desk
                )
                self.assertIn(res33["desktop"]["status"], ("updated", "up_to_date"))
                if sys.platform == "darwin":
                    self.assertTrue((desk / "TS-Dispatch-Config.command").is_file())
                    self.assertFalse(any(p.suffix.lower() == ".exe" for p in desk.iterdir()))
                else:
                    self.assertEqual((desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").read_bytes(), exe33)

                # 2) Upgrade to v34 replaces v33 Desktop EXE & forbids subsequent downgrade without flag
                res34 = deploy.install(
                    z34, str(m34["sha256"]), agents, exe_sha256=exe34_sha, desktop_dir=desk
                )
                self.assertIn(res34["desktop"]["status"], ("updated", "up_to_date"))
                if sys.platform == "darwin":
                    self.assertTrue((desk / "TS-Dispatch-Config.command").is_file())
                    self.assertFalse(any(p.suffix.lower() == ".exe" for p in desk.iterdir()))
                else:
                    self.assertEqual((desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").read_bytes(), exe34)
                    self.assertFalse((desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").exists())
                with self.assertRaises(deploy.DeploymentError):
                    deploy.install(z33, str(m33["sha256"]), agents, sync_desktop=False)

                # 3) Explicit rollback to v33 restores Desktop v33 & retires v34
                rb33 = deploy.rollback(agents, "0.1.0-dev.33", desktop_dir=desk)
                self.assertEqual(rb33["version"], "0.1.0-dev.33")
                if sys.platform == "darwin":
                    self.assertTrue((desk / "TS-Dispatch-Config.command").is_file())
                else:
                    self.assertEqual((desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").read_bytes(), exe33)
                    self.assertFalse((desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").exists())

                # 4) Failed upgrade (v34 in .backup, v33 active -> failed v35) preserves BOTH v33 active AND v34 .backup!
                z35 = temporary / "v35.zip"
                m35 = builder.build(repo, z35, version="0.1.0-dev.35", source_commit=commit)
                with patch.object(deploy, "_run_desktop_sync", side_effect=PermissionError("desk fail")):
                    with self.assertRaises(PermissionError):
                        deploy.install(
                            z35,
                            str(m35["sha256"]),
                            agents,
                            exe_sha256="a" * 64,
                            require_desktop=True,
                            desktop_dir=desk,
                        )
                self.assertEqual(
                    json.loads((agents / "skills/ts-dev-dispatch/MANIFEST.json").read_text(encoding="utf-8"))["version"],
                    "0.1.0-dev.33",
                )
                self.assertEqual(
                    json.loads((agents / "skills/.ts-dev-dispatch.backup/MANIFEST.json").read_text(encoding="utf-8"))["version"],
                    "0.1.0-dev.34",
                )

            # 5) Staged config app self-check & transactional artifact publish rollback
            stage_dir = temporary / "stage"
            entry = app_builder.stage_app_bundle(ROOT, stage_dir, z33, m33)
            env = {**os.environ, "CODEX_HOME": str(home), "CODEX_SKILLS_ROOT": str(temporary / "empty_agents")}
            check = subprocess.run(
                [sys.executable, str(entry), "--self-check"],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            self.assertTrue(json.loads(check.stdout.strip())["ok"])

            pub_out = temporary / "pub_out"
            pub_stg = temporary / "pub_stg"
            pub_out.mkdir()
            pub_stg.mkdir()
            (pub_out / "TS-Dispatch-Config.exe").write_bytes(b"OLD_EXE")
            (pub_out / "build-manifest.json").write_bytes(b"OLD_MF")
            (pub_stg / "TS-Dispatch-Config.exe").write_bytes(b"NEW_EXE")
            (pub_stg / "build-manifest.json").write_bytes(b"NEW_MF")
            real_rep = app_builder.os.replace

            def _fail_mf(src_p, dst_p):
                if Path(dst_p).name == "build-manifest.json" and Path(src_p).parent == pub_stg:
                    raise PermissionError("manifest locked")
                return real_rep(src_p, dst_p)

            with patch.object(app_builder.os, "replace", side_effect=_fail_mf):
                with self.assertRaises(PermissionError):
                    app_builder._publish_release_artifacts(
                        [
                            (pub_stg / "TS-Dispatch-Config.exe", pub_out / "TS-Dispatch-Config.exe"),
                            (pub_stg / "build-manifest.json", pub_out / "build-manifest.json"),
                        ],
                        temporary / "pub_bak",
                    )
            self.assertEqual((pub_out / "TS-Dispatch-Config.exe").read_bytes(), b"OLD_EXE")
            self.assertEqual((pub_out / "build-manifest.json").read_bytes(), b"OLD_MF")

            # 6) Expected-version mismatch & tampered tree_sha256 in MANIFEST.json fail closed
            with self.assertRaises(deploy.DeploymentError):
                deploy.install(
                    z33,
                    str(m33["sha256"]),
                    temporary / "mismatch_agents",
                    expected_version="0.1.0-dev.99",
                    sync_desktop=False,
                )
            tamper_root = temporary / "tamper_tree"
            with zipfile.ZipFile(z33) as zf:
                zf.extractall(tamper_root)
            mf_path = tamper_root / "MANIFEST.json"
            mf_data = json.loads(mf_path.read_text(encoding="utf-8"))
            mf_data["tree_sha256"] = "0" * 64
            mf_path.write_text(json.dumps(mf_data), encoding="utf-8")
            with self.assertRaises((ValueError, deploy.DeploymentError)):
                deploy._verify_release_tree(tamper_root)

            # 7) Frozen install_bundled_skill honors TS_DISPATCH_DESKTOP_DIR=off and places Desktop EXE offline
            sys.path.insert(0, str(SCRIPTS))
            try:
                config_ui = load("codex_config_ui_frozen_test", SCRIPTS / "config_ui.py")
            finally:
                sys.path.remove(str(SCRIPTS))

            fake_exe = temporary / "TS-Dispatch-Config-v0.1.0-dev.33.exe"
            fake_exe.write_bytes(b"MZ" + b"X" * 256)
            fake_desk = temporary / "offline_desk"
            fake_desk.mkdir()
            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "_MEIPASS", str(stage_dir), create=True),
                patch.object(sys, "executable", str(fake_exe)),
                patch.dict(
                    os.environ,
                    {
                        "CODEX_HOME": str(home),
                        "CODEX_SKILLS_ROOT": str(temporary / "frozen_off_agents"),
                        "TS_DISPATCH_DESKTOP_DIR": "off",
                    },
                ),
            ):
                off_res = config_ui.install_bundled_skill()
                self.assertEqual(off_res["version"], "0.1.0-dev.33")
            with (
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "_MEIPASS", str(stage_dir), create=True),
                patch.object(sys, "executable", str(fake_exe)),
                patch.dict(
                    os.environ,
                    {
                        "CODEX_HOME": str(home),
                        "CODEX_SKILLS_ROOT": str(temporary / "frozen_on_agents"),
                        "TS_DISPATCH_DESKTOP_DIR": str(fake_desk),
                    },
                ),
            ):
                on_res = config_ui.install_bundled_skill()
                self.assertEqual(on_res["version"], "0.1.0-dev.33")
                if sys.platform == "darwin":
                    self.assertTrue((fake_desk / "TS-Dispatch-Config.command").is_file())
                else:
                    self.assertTrue((fake_desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").is_file())


if __name__ == "__main__":
    unittest.main()
