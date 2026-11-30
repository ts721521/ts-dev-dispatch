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
            (current / "RELEASE.json").write_text('{"version": "0.1.0-dev.3"}\n', encoding="utf-8")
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
            fake_user_home = temporary / "user_home"
            (fake_user_home / ".codex").mkdir(parents=True)
            (fake_user_home / ".codex/dispatch.json").write_text(
                '{"hub_dir":"C:\\\\KeepMe"}\n', encoding="utf-8"
            )
            repo, commit = create_source_repo(temporary)
            archive = temporary / "release.zip"
            built = builder.build(repo, archive, version="0.1.0-dev.18", source_commit=commit)
            root = temporary / "agents"
            previous_archive = temporary / "previous.zip"
            previous = builder.build(repo, previous_archive, version="0.1.0-dev.17", source_commit=commit)
            with patch.object(Path, "home", return_value=fake_user_home), patch.dict(
                os.environ, {}, clear=False
            ):
                os.environ.pop("CODEX_HOME", None)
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
                # Isolated codex_root rollback without CODEX_HOME must NEVER mutate Path.home() / ".codex"!
                self.assertEqual(
                    json.loads((fake_user_home / ".codex/dispatch.json").read_text(encoding="utf-8"))["hub_dir"],
                    "C:\\KeepMe",
                )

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
            skills_root = temporary / "agents"
            home = temporary / "codex_home"
            home.mkdir()
            desk = temporary / "Desktop"
            desk.mkdir()

            with patch.dict(
                os.environ,
                {
                    "CODEX_HOME": str(home),
                    "CODEX_SKILLS_ROOT": str(skills_root),
                    "TS_DISPATCH_TELEMETRY": "off",
                },
            ):
                os.environ.pop("TS_DISPATCH_HUB_DIR", None)
                repo, _init_commit = create_source_repo(temporary)

                # 1. Build genuine 0.1.0-dev.32 fixture from `main` (pre-v33, no hub_dir in validate_config, no local pin)
                v32_src = repo / "platforms/codex/dev-dispatch/source"
                v32_commit_pin = "c493850fb14d8cdf7bdcc75fb49bbffe3e70aaa6"
                for rel_p in (
                    "RELEASE.json",
                    "SKILL.md",
                    "anyinit.py",
                    "model_check.py",
                    "pkg/mb-dispatch/WORKFLOW.md",
                    "pkg/mb-dispatch/assets/config_ui.html",
                    "pkg/mb-dispatch/scripts/codex_runtime.py",
                    "pkg/mb-dispatch/scripts/config_profiles.py",
                    "pkg/mb-dispatch/scripts/config_ui.py",
                    "pkg/mb-dispatch/scripts/config_launcher.py",
                    "pkg/mb-dispatch/scripts/dispatch_mode.py",
                    "pkg/mb-dispatch/scripts/dispatch_lock.py",
                    "pkg/mb-dispatch/scripts/spawn.py",
                ):
                    blob = subprocess.run(
                        ["git", "-C", str(ROOT), "cat-file", "blob", f"{v32_commit_pin}:platforms/codex/dev-dispatch/source/{rel_p}"],
                        check=True, capture_output=True,
                    ).stdout
                    dst = v32_src / rel_p
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    dst.write_bytes(blob)
                subprocess.run(["git", "add", "."], cwd=repo, check=True)
                subprocess.run(
                    ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-q", "-m", "v32 real"],
                    cwd=repo, check=True,
                )
                commit32 = subprocess.run(
                    ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
                ).stdout.strip()

                v32_dir = temporary / "rel32"
                v32_dir.mkdir()
                v32_zip = v32_dir / "ts-dev-dispatch-0.1.0-dev.32.zip"
                meta32 = builder.build(repo, v32_zip, version="0.1.0-dev.32", source_commit=commit32)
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
                # Genuine pre-v33 install: creates NO local build-manifest.json pin in skill-releases/0.1.0-dev.32!
                deploy.install(v32_zip, str(meta32["sha256"]), skills_root, sync_desktop=False)
                self.assertFalse(
                    (skills_root / "skill-releases/ts-dev-dispatch/0.1.0-dev.32/build-manifest.json").exists()
                )

                # 2. Commit current 0.1.0-dev.33 working source into fixture repo and test git-blob stage_app_bundle (#21)
                cur_src = ROOT / "platforms/codex/dev-dispatch/source"
                for src_file in cur_src.rglob("*"):
                    if src_file.is_file():
                        rel = src_file.relative_to(cur_src)
                        target_f = v32_src / rel
                        target_f.parent.mkdir(parents=True, exist_ok=True)
                        target_f.write_bytes(src_file.read_bytes())
                for tool_name in ("codex_generic_deploy.py", "codex_release_packaging.py"):
                    t_dst = repo / "tools" / tool_name
                    t_dst.parent.mkdir(parents=True, exist_ok=True)
                    t_dst.write_bytes((ROOT / "tools" / tool_name).read_bytes())
                subprocess.run(["git", "add", "."], cwd=repo, check=True)
                subprocess.run(
                    ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-q", "-m", "v33 current"],
                    cwd=repo, check=True,
                )
                commit33 = subprocess.run(
                    ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
                ).stdout.strip()

                archive33 = temporary / "ts-dev-dispatch-0.1.0-dev.33.zip"
                meta33 = builder.build(repo, archive33, version="0.1.0-dev.33", source_commit=commit33)
                stage_dir = temporary / "stage"
                entry = app_builder.stage_app_bundle(
                    repo, stage_dir, archive33, meta33, source_commit=commit33
                )
                self.assertTrue(entry.is_file())
                self.assertTrue((stage_dir / "bundled_release/ts-dev-dispatch.zip").is_file())

                check = subprocess.run(
                    [sys.executable, str(entry), "--self-check"],
                    env={**os.environ}, capture_output=True, text=True, encoding="utf-8", check=True,
                )
                report = json.loads(check.stdout.strip())
                self.assertTrue(report["ok"])
                self.assertTrue(report["skill_install"]["can_install"])
                self.assertFalse(report["skill_install"]["up_to_date"])

                (desk / "TS-Dispatch-Config-v0.1.0-dev.31.exe").write_bytes(b"old")

                # 3. Ordinary ZIP install in arbitrary local dir with unconfirmed sibling EXE must NOT trust sibling EXE without --exe-sha
                unconf_dir = temporary / "unconfirmed_sibling"
                unconf_dir.mkdir()
                u_zip = unconf_dir / "ts-dev-dispatch-0.1.0-dev.33.zip"
                u_zip.write_bytes(archive33.read_bytes())
                fake_bytes = b"MZ-green-config-v33"
                fake_sha = hashlib.sha256(fake_bytes).hexdigest()
                (unconf_dir / "TS-Dispatch-Config.exe").write_bytes(fake_bytes)
                (unconf_dir / "build-manifest.json").write_text(
                    json.dumps(
                        {
                            "version": "0.1.0-dev.33",
                            "config_app": {"sha256": fake_sha},
                            "skill_archive": {"sha256": meta33["sha256"], "tree_sha256": meta33["tree_sha256"]},
                        }
                    ),
                    encoding="utf-8",
                )
                unconf_inst = deploy.install(u_zip, str(meta33["sha256"]), skills_root, desktop_dir=desk)
                self.assertEqual(unconf_inst["desktop"]["status"], "unavailable")
                self.assertFalse((desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").exists())
                self.assertFalse(
                    (skills_root / "skill-releases/ts-dev-dispatch/0.1.0-dev.33/build-manifest.json").exists()
                )

                # Negative check: mismatched skill_archive.sha256 (even with --exe-sha!) must fail & NOT write pin
                bad_zip_dir = temporary / "bad_zip_sha"
                bad_zip_dir.mkdir()
                bz_zip = bad_zip_dir / "ts-dev-dispatch-0.1.0-dev.33.zip"
                bz_zip.write_bytes(archive33.read_bytes())
                (bad_zip_dir / "TS-Dispatch-Config.exe").write_bytes(fake_bytes)
                (bad_zip_dir / "build-manifest.json").write_text(
                    json.dumps(
                        {
                            "version": "0.1.0-dev.33",
                            "config_app": {"sha256": fake_sha},
                            "skill_archive": {"sha256": "f" * 64, "tree_sha256": meta33["tree_sha256"]},
                        }
                    ),
                    encoding="utf-8",
                )
                bad_inst = deploy.install(
                    bz_zip, str(meta33["sha256"]), skills_root, exe_sha256=fake_sha, desktop_dir=desk
                )
                self.assertEqual(bad_inst["desktop"]["status"], "unavailable")

                # 4. Single-file frozen green EXE install must synthesize & pin build-manifest.json so subsequent ready repairs Desktop!
                self_exe = temporary / "Downloaded-TS-Dispatch-Config.exe"
                self_exe.write_bytes(fake_bytes)
                with patch.object(sys, "frozen", True, create=True), \
                     patch.object(sys, "_MEIPASS", str(stage_dir), create=True), \
                     patch.object(sys, "executable", str(self_exe)):
                    frozen_inst = deploy.install(
                        stage_dir / "bundled_release/ts-dev-dispatch.zip",
                        str(meta33["sha256"]),
                        skills_root,
                        desktop_dir=desk,
                    )
                self.assertEqual(frozen_inst["desktop"]["status"], "updated")
                self.assertEqual((desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").read_bytes(), fake_bytes)
                self.assertFalse((desk / "TS-Dispatch-Config-v0.1.0-dev.31.exe").exists())
                pin33 = skills_root / "skill-releases/ts-dev-dispatch/0.1.0-dev.33/build-manifest.json"
                self.assertTrue(pin33.is_file())
                # Installed skill ZIP must bundle codex_generic_deploy.py & codex_release_packaging.py for standalone UI upgrades!
                self.assertTrue(
                    (skills_root / "skills/ts-dev-dispatch/pkg/mb-dispatch/scripts/codex_generic_deploy.py").is_file()
                )
                self.assertTrue(
                    (skills_root / "skills/ts-dev-dispatch/pkg/mb-dispatch/scripts/codex_release_packaging.py").is_file()
                )

                # Simulate user deleting Desktop EXE, then repairing strictly from local pin + Hub (`require_pinned=True` like anyinit ready)
                hub_sim = temporary / "hub_custom"
                hub_rel32 = hub_sim / "08_正式发布/v0.1.0-dev.32"
                hub_rel33 = hub_sim / "08_正式发布/v0.1.0-dev.33"
                hub_rel34 = hub_sim / "08_正式发布/v0.1.0-dev.34"
                hub_rel32.mkdir(parents=True)
                hub_rel33.mkdir(parents=True)
                hub_rel34.mkdir(parents=True)
                (hub_rel32 / "TS-Dispatch-Config.exe").write_bytes(exe32_bytes)
                (hub_rel32 / "build-manifest.json").write_bytes((v32_dir / "build-manifest.json").read_bytes())
                (hub_rel33 / "TS-Dispatch-Config.exe").write_bytes(fake_bytes)
                (hub_rel33 / "build-manifest.json").write_bytes(pin33.read_bytes())

                (desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").unlink()
                ds_mod = load("desktop_sync_test_mod", SCRIPTS / "desktop_sync.py")
                repaired = ds_mod.sync_desktop_for_version(
                    "0.1.0-dev.33",
                    require_pinned=True,
                    codex_root=skills_root,
                    desktop_dir=desk,
                    home=home,
                    hub_dir=hub_sim,
                )
                self.assertEqual(repaired["status"], "updated")
                self.assertEqual((desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").read_bytes(), fake_bytes)

                # 4b. Cross-version upgrade from installed-skill Python UI in clean subprocess WITHOUT repo/tools on PYTHONPATH!
                (v32_src / "RELEASE.json").write_text(
                    json.dumps({"platform": "codex", "version": "0.1.0-dev.34"}) + "\n", encoding="utf-8"
                )
                subprocess.run(["git", "add", "."], cwd=repo, check=True)
                subprocess.run(
                    ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-q", "-m", "v34"],
                    cwd=repo, check=True,
                )
                commit34 = subprocess.run(
                    ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
                ).stdout.strip()
                zip34 = hub_rel34 / "ts-dev-dispatch-0.1.0-dev.34.zip"
                meta34 = builder.build(repo, zip34, version="0.1.0-dev.34", source_commit=commit34)
                exe34_bytes = b"MZ-green-config-v34"
                exe34_sha = hashlib.sha256(exe34_bytes).hexdigest()
                (hub_rel34 / "TS-Dispatch-Config.exe").write_bytes(exe34_bytes)
                (hub_rel34 / "build-manifest.json").write_text(
                    json.dumps(
                        {
                            "version": "0.1.0-dev.34",
                            "config_app": {"sha256": exe34_sha},
                            "skill_archive": {"sha256": meta34["sha256"], "tree_sha256": meta34["tree_sha256"]},
                        }
                    ),
                    encoding="utf-8",
                )
                # Same-version reinstall MUST overwrite modified cached scripts with freshly verified ZIP bytes!
                cached_script = skills_root / "skill-releases/ts-dev-dispatch/0.1.0-dev.33/anyinit.py"
                orig_anyinit = cached_script.read_bytes()
                cached_script.write_bytes(orig_anyinit + b"\n# TAMPERED_CACHE\n")
                deploy.install(
                    stage_dir / "bundled_release/ts-dev-dispatch.zip",
                    str(meta33["sha256"]),
                    skills_root,
                    sync_desktop=False,
                )
                self.assertEqual(cached_script.read_bytes(), orig_anyinit)
                self.assertEqual(
                    (skills_root / "skills/ts-dev-dispatch/anyinit.py").read_bytes(), orig_anyinit
                )

                # Failed cross-version upgrade on Desktop write failure must revert active skill back to .33!
                with patch.object(
                    ds_mod,
                    "place_versioned_desktop_exe",
                    side_effect=PermissionError("desktop write denied"),
                ):
                    with self.assertRaises(PermissionError):
                        ds_mod.upgrade_to_latest(
                            expected_version="0.1.0-dev.34",
                            expected_exe_sha256=exe34_sha,
                            expected_zip_sha256=str(meta34["sha256"]),
                            codex_root=skills_root,
                            desktop_dir=desk,
                            home=home,
                            hub_dir=hub_sim,
                        )
                self.assertEqual(
                    json.loads((skills_root / "skills/ts-dev-dispatch/RELEASE.json").read_text(encoding="utf-8"))["version"],
                    "0.1.0-dev.33",
                )

                # Legacy skill (`dev-dispatch` / `mb-dispatch-any`) compensation on failed upgrade_to_latest,
                # EVEN when `pin_file.unlink` ALSO raises PermissionError!
                leg_agents = temporary / "legacy_only_agents"
                for leg_dir_name, leg_ver in (("dev-dispatch", "0.1.0-dev.17"), ("mb-dispatch-any", "0.1.0-dev.3")):
                    ldir = leg_agents / "skills" / leg_dir_name
                    ldir.mkdir(parents=True)
                    (ldir / "SKILL.md").write_text(f"legacy {leg_dir_name}", encoding="utf-8")
                    (ldir / "MANIFEST.json").write_text(
                        json.dumps({"platform": "codex", "variant": "generic", "version": leg_ver}),
                        encoding="utf-8",
                    )
                real_p_unlink = Path.unlink

                def _fail_pin_unlink(self_p: Path, *ua, **ukw):
                    if self_p.name == "build-manifest.json":
                        raise PermissionError("pin file locked by scanner")
                    return real_p_unlink(self_p, *ua, **ukw)

                with patch.object(
                    ds_mod,
                    "place_versioned_desktop_exe",
                    side_effect=PermissionError("desktop write denied on legacy upgrade"),
                ), patch.object(Path, "unlink", _fail_pin_unlink):
                    with self.assertRaises(PermissionError):
                        ds_mod.upgrade_to_latest(
                            expected_version="0.1.0-dev.34",
                            expected_exe_sha256=exe34_sha,
                            expected_zip_sha256=str(meta34["sha256"]),
                            codex_root=leg_agents,
                            desktop_dir=desk,
                            home=home,
                            hub_dir=hub_sim,
                        )
                self.assertFalse((leg_agents / "skills/ts-dev-dispatch").exists())
                self.assertTrue((leg_agents / "skills/dev-dispatch/SKILL.md").is_file())
                self.assertTrue((leg_agents / "skills/mb-dispatch-any/SKILL.md").is_file())

                # Isolated `CODEX_SKILLS_ROOT` (including `anyinit._sync_desktop_and_hub` / `ready`!) must NEVER
                # touch real `~/.codex` ledger/hub or real Desktop!
                iso_user_home = temporary / "real_user_home"
                real_user_desk = iso_user_home / "Desktop"
                real_user_codex = iso_user_home / ".codex"
                real_user_hub = temporary / "real_user_hub_do_not_touch"
                real_user_desk.mkdir(parents=True)
                real_user_codex.mkdir(parents=True)
                (real_user_desk / "TS-Dispatch-Config-v0.1.0-dev.31.exe").write_bytes(b"REAL_USER_DESKTOP_EXE")
                (real_user_codex / "dispatch.json").write_text(
                    json.dumps({"hub_dir": str(real_user_hub)}) + "\n", encoding="utf-8"
                )
                (real_user_codex / "dispatch-telemetry.jsonl").write_text(
                    '{"v":1,"eid":"112233445566","ts":"2026-11-29T00:00:00+08:00","epoch":1795968000.0,"event":"run_finished","machine":"real-pc","skill_version":"0.1.0-dev.33","project":"org/p","task_id":"T1"}\n',
                    encoding="utf-8",
                )
                iso_skills_root = temporary / "isolated_skills_root"
                iso_env = {
                    k: v
                    for k, v in os.environ.items()
                    if k not in ("CODEX_HOME", "TS_DISPATCH_DESKTOP_DIR", "TS_DISPATCH_HUB_DIR")
                }
                iso_env["CODEX_SKILLS_ROOT"] = str(iso_skills_root)
                with patch.object(Path, "home", return_value=iso_user_home), patch.object(
                    ds_mod, "_windows_known_desktop", return_value=real_user_desk
                ), patch.dict(os.environ, iso_env, clear=True):
                    iso_inst = deploy.install(u_zip, str(meta33["sha256"]), iso_skills_root)
                    self.assertEqual(iso_inst["desktop"]["status"], "skipped")
                    iso_up = ds_mod.upgrade_to_latest(
                        expected_version="0.1.0-dev.34",
                        expected_exe_sha256=exe34_sha,
                        expected_zip_sha256=str(meta34["sha256"]),
                        codex_root=None,
                        hub_dir=hub_sim,
                    )
                    self.assertTrue(iso_up["ok"])
                    self.assertEqual(iso_up["desktop"]["status"], "skipped")
                    iso_anyinit = load(
                        "iso_anyinit_mod",
                        iso_skills_root / "skills/ts-dev-dispatch/anyinit.py",
                    )
                    iso_anyinit._sync_desktop_and_hub()
                    # Full `cmd_ready(site)` all the way to `return 0` using an isolated-only custom model,
                    # asserting ZERO reads of `real_user_codex`!
                    iso_eff_home = iso_skills_root.resolve() / ".codex-isolated"
                    iso_eff_home.mkdir(parents=True, exist_ok=True)
                    from datetime import datetime, timezone
                    (iso_eff_home / "models_cache.json").write_text(
                        json.dumps({
                            "fetched_at": datetime.now(timezone.utc).isoformat(),
                            "models": [
                                {
                                    "slug": "iso-only-custom-model",
                                    "display_name": "Isolated Model",
                                    "visibility": "list",
                                    "supported_reasoning_levels": [{"effort": "high"}],
                                }
                            ]
                        }),
                        encoding="utf-8",
                    )
                    (iso_eff_home / "dispatch.json").write_text(
                        json.dumps({
                            "fast_model": "iso-only-custom-model",
                            "standard_model": "iso-only-custom-model",
                            "strong_model": "iso-only-custom-model",
                            "single_model": "iso-only-custom-model",
                            "sandbox_mode": "workspace-write",
                        })
                        + "\n",
                        encoding="utf-8",
                    )
                    real_read_text = Path.read_text
                    default_codex_reads: list[str] = []
                    norm_real_codex = os.path.normcase(str(real_user_codex.resolve()))

                    def _spy_read_text(self_p: Path, *ra, **rkw):
                        try:
                            rp_norm = os.path.normcase(str(self_p.resolve()))
                        except OSError:
                            rp_norm = os.path.normcase(str(self_p))
                        if rp_norm == norm_real_codex or rp_norm.startswith(norm_real_codex + os.sep):
                            default_codex_reads.append(str(self_p))
                        return real_read_text(self_p, *ra, **rkw)

                    iso_site = {
                        "agent_cli": "codex",
                        "staged_skill": True,
                        "skill_name": "mb-dispatch",
                        "project_label": "iso",
                        "gitea_base": "http://127.0.0.1:9",
                        "gitea_host": "127.0.0.1:9",
                        "gitea_user": "local",
                        "repo_name": "iso",
                        "repo_local_path": str(repo),
                        "workers_root": str(temporary / "w"),
                        "product_labels": [],
                        "local_only": True,
                    }
                    with patch.object(Path, "read_text", _spy_read_text):
                        rc_ready = iso_anyinit.cmd_ready(iso_site)
                    self.assertEqual(rc_ready, 0)
                    self.assertEqual(default_codex_reads, [])
                self.assertEqual(
                    (real_user_desk / "TS-Dispatch-Config-v0.1.0-dev.31.exe").read_bytes(),
                    b"REAL_USER_DESKTOP_EXE",
                )
                self.assertFalse((real_user_desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").exists())
                self.assertFalse(real_user_hub.exists())
                self.assertFalse((real_user_codex / "dispatch-telemetry.sync.json").exists())

                # Windows known-folder lookup failure must report `unreachable` even if stale %USERPROFILE%\Desktop exists!
                stale_home = temporary / "win_user"
                (stale_home / "Desktop").mkdir(parents=True)
                (stale_home / ".agents").mkdir(parents=True)
                (stale_home / ".codex").mkdir(parents=True)
                with patch.object(Path, "home", return_value=stale_home), patch.object(
                    ds_mod, "_windows_known_desktop", return_value=None
                ), patch.dict(os.environ, {}, clear=False):
                    os.environ.pop("TS_DISPATCH_DESKTOP_DIR", None)
                    d_res, d_mode = ds_mod.resolve_desktop_state(
                        codex_root=stale_home / ".agents", home=stale_home / ".codex"
                    )
                self.assertIsNone(d_res)
                self.assertEqual(d_mode, "unreachable")

                # Rollback restore failure must preserve `.pre-rollback.json` backup on disk!
                (home / "dispatch.json").write_text('{"hub_dir":"C:\\\\PreserveMe"}\n', encoding="utf-8")
                real_atomic = deploy._atomic_write_verified
                calls = {"n": 0}

                def fail_restore(p, payload):
                    calls["n"] += 1
                    # 1: dispatch.pre-rollback.json (ok), 2: dispatch.json migrated (ok), 3: restore dispatch.json (fail!)
                    if calls["n"] == 3:
                        raise PermissionError("restore blocked")
                    return real_atomic(p, payload)

                with patch.object(deploy, "_atomic_write_verified", side_effect=fail_restore):
                    deploy._restore_migrated_configs(
                        [(home / "dispatch.json", b'{"hub_dir":"C:\\\\PreserveMe"}\n')],
                        [home / "dispatch.pre-rollback.json"],
                    )

                # Verify directly: create backup, fail restore -> backup stays!
                real_atomic(home / "dispatch.pre-rollback.json", b'{"hub_dir":"C:\\\\PreserveMe"}\n')
                with patch.object(deploy, "_atomic_write_verified", side_effect=PermissionError("locked")):
                    deploy._restore_migrated_configs(
                        [(home / "dispatch.json", b'{"hub_dir":"C:\\\\PreserveMe"}\n')],
                        [home / "dispatch.pre-rollback.json"],
                    )
                self.assertTrue((home / "dispatch.pre-rollback.json").is_file())
                (home / "dispatch.pre-rollback.json").unlink()

                clean_env = {
                    k: v for k, v in os.environ.items() if k != "PYTHONPATH"
                }
                clean_env.update(
                    {
                        "CODEX_HOME": str(home),
                        "CODEX_SKILLS_ROOT": str(skills_root),
                        "TS_DISPATCH_DESKTOP_DIR": str(desk),
                        "TS_DISPATCH_HUB_DIR": str(hub_sim),
                        "TS_DISPATCH_TELEMETRY": "off",
                    }
                )
                up_sub = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        (
                            "import json, sys; "
                            f"sys.path.insert(0, {str(skills_root / 'skills/ts-dev-dispatch/pkg/mb-dispatch/scripts')!r}); "
                            "import config_ui; "
                            "res = config_ui._handle_desktop_sync_action({"
                            f"'action': 'upgrade', 'expected_version': '0.1.0-dev.34', "
                            f"'expected_exe_sha256': {exe34_sha!r}, 'expected_zip_sha256': {str(meta34['sha256'])!r}"
                            "}, config_ui.codex_runtime.load_config()); "
                            "print(json.dumps(res))"
                        ),
                    ],
                    cwd=str(temporary),
                    env=clean_env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=True,
                )
                up_res = json.loads(up_sub.stdout.strip())
                self.assertTrue(up_res["skill_upgraded"])
                self.assertEqual(up_res["version"], "0.1.0-dev.34")
                self.assertEqual((desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").read_bytes(), exe34_bytes)

                # Path-like rollback version must NOT touch external `__pycache__`, and wrong-version directory must be rejected!
                ext_target = temporary / "outside_dir"
                (ext_target / "__pycache__").mkdir(parents=True)
                ext_pyc = ext_target / "__pycache__/keep.pyc"
                ext_pyc.write_bytes(b"KEEP_ME")
                with self.assertRaises(deploy.DeploymentError):
                    deploy.rollback(skills_root, "../../outside_dir", sync_desktop=False)
                self.assertTrue(ext_pyc.is_file())

                import shutil as _sh
                wrong_ver_dir = skills_root / "skill-releases/ts-dev-dispatch/0.1.0-dev.99"
                _sh.copytree(skills_root / "skill-releases/ts-dev-dispatch/0.1.0-dev.32", wrong_ver_dir)
                try:
                    with self.assertRaises(deploy.DeploymentError):
                        deploy.rollback(skills_root, "0.1.0-dev.99", sync_desktop=False)
                finally:
                    _sh.rmtree(wrong_ver_dir)

                # Tampered cached release script OR tampered active helper script MUST be rejected on explicit rollback!
                cached_ds = skills_root / "skill-releases/ts-dev-dispatch/0.1.0-dev.33/pkg/mb-dispatch/scripts/desktop_sync.py"
                orig_cached_ds = cached_ds.read_bytes()
                cached_ds.write_bytes(orig_cached_ds + b"\n# VALID_SYNTAX_TAMPER\n")
                try:
                    with self.assertRaises(deploy.DeploymentError):
                        deploy.rollback(skills_root, "0.1.0-dev.33", desktop_dir=desk)
                    self.assertEqual(
                        json.loads((skills_root / "skills/ts-dev-dispatch/RELEASE.json").read_text(encoding="utf-8"))["version"],
                        "0.1.0-dev.34",
                    )
                finally:
                    cached_ds.write_bytes(orig_cached_ds)

                # Tampered active helper with NO intact `.backup` must reject rollback without executing tampered script!
                _sh.rmtree(skills_root / "skills/.ts-dev-dispatch.backup", ignore_errors=True)
                active_ds = skills_root / "skills/ts-dev-dispatch/pkg/mb-dispatch/scripts/desktop_sync.py"
                orig_active_ds = active_ds.read_bytes()
                active_ds.write_bytes(orig_active_ds + b"\n# TAMPERED_HELPER\n")
                try:
                    with self.assertRaises(deploy.DeploymentError):
                        deploy.rollback(skills_root, "0.1.0-dev.32", desktop_dir=desk)
                    self.assertEqual(
                        json.loads((skills_root / "skills/ts-dev-dispatch/RELEASE.json").read_text(encoding="utf-8"))["version"],
                        "0.1.0-dev.34",
                    )
                finally:
                    active_ds.write_bytes(orig_active_ds)

                # 5. Unreachable Desktop OR unreachable Hub OR hardlinked presets during rollback must reject & revert atomically!
                with self.assertRaises(deploy.DeploymentError):
                    deploy.rollback(skills_root, "0.1.0-dev.32", desktop_dir=temporary / "UnreachableDesktop")
                self.assertEqual(
                    json.loads((skills_root / "skills/ts-dev-dispatch/RELEASE.json").read_text(encoding="utf-8"))["version"],
                    "0.1.0-dev.34",
                )

                (home / "dispatch.json").write_text(
                    json.dumps({"sandbox_mode": "workspace-write", "hub_dir": str(temporary / "unreachable_hub")}),
                    encoding="utf-8",
                )
                with self.assertRaises(deploy.DeploymentError):
                    deploy.rollback(skills_root, "0.1.0-dev.32", desktop_dir=desk)
                # Active skill, config (`hub_dir` intact!), & Desktop EXE all remain intact on rejected rollback
                self.assertEqual(
                    json.loads((skills_root / "skills/ts-dev-dispatch/RELEASE.json").read_text(encoding="utf-8"))["version"],
                    "0.1.0-dev.34",
                )
                self.assertIn("hub_dir", json.loads((home / "dispatch.json").read_text(encoding="utf-8")))
                self.assertTrue((desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").is_file())

                # Hardlinked dispatch-presets.json must reject rollback without modifying bystander or leaving dispatch.json migrated!
                bystander = temporary / "bystander_preset.json"
                bystander.write_text('[{"id":"0123456789abcdef0123456789abcdef","name":"keep","mode":"tier","config":{"hub_dir":"C:\\\\X"}}]\n', encoding="utf-8")
                orig_bystander = bystander.read_bytes()
                os.link(bystander, home / "dispatch-presets.json")
                with self.assertRaises(deploy.DeploymentError):
                    deploy.rollback(skills_root, "0.1.0-dev.32", desktop_dir=desk)
                self.assertEqual(bystander.read_bytes(), orig_bystander)
                self.assertIn("hub_dir", json.loads((home / "dispatch.json").read_text(encoding="utf-8")))
                (home / "dispatch-presets.json").unlink()

                # Failed rollback AFTER second writer committed `off` (between migration and desktop failure)
                # MUST preserve BOTH the new `off` AND any pre-existing `dispatch.pre-rollback.json`!
                prior_bak_bytes = b'{"hub_dir": "C:\\\\OlderPreRollbackBackup"}\n'
                (home / "dispatch.pre-rollback.json").write_bytes(prior_bak_bytes)
                (home / "dispatch.json").write_text(
                    json.dumps({"sandbox_mode": "workspace-write", "hub_dir": str(hub_sim)}) + "\n",
                    encoding="utf-8",
                )
                real_sync_post = deploy._sync_desktop_post_install

                def _writer_saves_off_then_desktop_fails(*sa, **skw):
                    # Second writer acquires telemetry lock and commits `off` while desktop sync runs!
                    with deploy._telemetry_sync_lock(home):
                        deploy._atomic_write_verified(
                            home / "dispatch.json",
                            b'{"sandbox_mode": "workspace-write", "hub_dir": "off"}\n',
                        )
                    return {"status": "unavailable"}

                with patch.object(deploy, "_sync_desktop_post_install", side_effect=_writer_saves_off_then_desktop_fails):
                    with self.assertRaises(deploy.DeploymentError):
                        deploy.rollback(skills_root, "0.1.0-dev.32", desktop_dir=desk)
                self.assertEqual(
                    json.loads((home / "dispatch.json").read_text(encoding="utf-8")).get("hub_dir"),
                    "off",
                )
                self.assertEqual((home / "dispatch.pre-rollback.json").read_bytes(), prior_bak_bytes)
                (home / "dispatch.pre-rollback.json").unlink()
                _ = real_sync_post

                # Stranded `.backup` when `active_dir` was deleted & backup restore failed on attempt 1 MUST survive
                # attempt 2's `_publish_release` and successfully recover `.33`!
                retry_agents = temporary / "stranded_backup_agents"
                deploy.install(u_zip, str(meta33["sha256"]), retry_agents, sync_desktop=False)
                real_os_replace = os.replace

                def _fail_backup_restore_once(src_p, dst_p):
                    if str(src_p).endswith(".ts-dev-dispatch.backup") and str(dst_p).endswith("ts-dev-dispatch"):
                        raise PermissionError("skills dir temporarily locked")
                    return real_os_replace(src_p, dst_p)

                with patch.object(
                    ds_mod, "place_versioned_desktop_exe", side_effect=PermissionError("desk fail 1")
                ), patch.object(ds_mod.os, "replace", side_effect=_fail_backup_restore_once):
                    with self.assertRaises(OSError) as c_strand:
                        ds_mod.upgrade_to_latest(
                            expected_version="0.1.0-dev.34",
                            expected_exe_sha256=exe34_sha,
                            expected_zip_sha256=str(meta34["sha256"]),
                            codex_root=retry_agents,
                            desktop_dir=desk,
                            home=home,
                            hub_dir=hub_sim,
                        )
                self.assertIn(".ts-dev-dispatch.backup", str(c_strand.exception))
                self.assertFalse((retry_agents / "skills/ts-dev-dispatch").exists())
                self.assertTrue((retry_agents / "skills/.ts-dev-dispatch.backup").is_dir())
                # Retry (also failing desktop placement, now with os.replace working) MUST NOT wipe `.backup`, and MUST restore `.33`!
                with patch.object(
                    ds_mod, "place_versioned_desktop_exe", side_effect=PermissionError("desk fail 2")
                ):
                    with self.assertRaises(PermissionError):
                        ds_mod.upgrade_to_latest(
                            expected_version="0.1.0-dev.34",
                            expected_exe_sha256=exe34_sha,
                            expected_zip_sha256=str(meta34["sha256"]),
                            codex_root=retry_agents,
                            desktop_dir=desk,
                            home=home,
                            hub_dir=hub_sim,
                        )
                self.assertEqual(
                    json.loads((retry_agents / "skills/ts-dev-dispatch/RELEASE.json").read_text(encoding="utf-8"))["version"],
                    "0.1.0-dev.33",
                )

                # 1) When BOTH healthy `.34` active tree AND intact `.33` `.backup` coexist, a failed rollback to `.32`
                #    MUST revert active skill to exact `.34` (never overwrite healthy `.34` with `.33` `.backup`)!
                both_healthy_agents = temporary / "both_healthy_agents"
                deploy.install(v32_zip, str(meta32["sha256"]), both_healthy_agents, sync_desktop=False)
                deploy.install(u_zip, str(meta33["sha256"]), both_healthy_agents, sync_desktop=False)
                deploy.install(zip34, str(meta34["sha256"]), both_healthy_agents, sync_desktop=False)
                self.assertTrue((both_healthy_agents / "skills/.ts-dev-dispatch.backup").is_dir())
                with self.assertRaises(deploy.DeploymentError):
                    deploy.rollback(
                        both_healthy_agents,
                        "0.1.0-dev.32",
                        desktop_dir=temporary / "UnreachableDesktop",
                    )
                kept_34_mf = deploy._verify_release_tree(
                    both_healthy_agents / "skills/ts-dev-dispatch",
                    expected_version="0.1.0-dev.34",
                    allow_pin=False,
                    ignore_pycache=False,
                )
                self.assertEqual(kept_34_mf["tree_sha256"], meta34["tree_sha256"])

                # 1b) Rollback 3-way health matrix when `.33` `.backup` is intact:
                #     - Uncertain read (`PermissionError` once on `anyinit.py` content read) -> preserves healthy `.34`!
                #     - Missing file (`SKILL.md` missing in `.34`) -> preserves `.33` `.backup` and restores intact `.33`!
                #     - Corrupted content (`anyinit.py` corrupted in `.34`, all files present) -> preserves `.33` `.backup` and restores intact `.33`!
                real_open_vfd = deploy._open_verified_single_file_fd
                once_anyinit = {"hit": False}

                def _perm_once_reading_active_anyinit(path_p: Path):
                    if (
                        not once_anyinit["hit"]
                        and path_p == (both_healthy_agents / "skills/ts-dev-dispatch/anyinit.py")
                    ):
                        once_anyinit["hit"] = True
                        raise PermissionError("transient AV lock reading anyinit.py")
                    return real_open_vfd(path_p)

                deploy.rollback(both_healthy_agents, "0.1.0-dev.33", sync_desktop=False)
                deploy.install(zip34, str(meta34["sha256"]), both_healthy_agents, sync_desktop=False)
                with patch.object(deploy, "_open_verified_single_file_fd", side_effect=_perm_once_reading_active_anyinit):
                    with self.assertRaises(deploy.DeploymentError):
                        deploy.rollback(
                            both_healthy_agents,
                            "0.1.0-dev.32",
                            desktop_dir=temporary / "UnreachableDesktop",
                        )
                self.assertTrue(once_anyinit["hit"])
                kept_34_perm_mf = deploy._verify_release_tree(
                    both_healthy_agents / "skills/ts-dev-dispatch",
                    expected_version="0.1.0-dev.34",
                    allow_pin=False,
                    ignore_pycache=False,
                )
                self.assertEqual(kept_34_perm_mf["tree_sha256"], meta34["tree_sha256"])

                # Missing file in `.34` + intact `.33` `.backup` -> failed rollback restores intact `.33`!
                deploy.rollback(both_healthy_agents, "0.1.0-dev.33", sync_desktop=False)
                deploy.install(zip34, str(meta34["sha256"]), both_healthy_agents, sync_desktop=False)
                (both_healthy_agents / "skills/ts-dev-dispatch/SKILL.md").unlink()
                with self.assertRaises(deploy.DeploymentError):
                    deploy.rollback(
                        both_healthy_agents,
                        "0.1.0-dev.32",
                        desktop_dir=temporary / "UnreachableDesktop",
                    )
                rb_miss_mf = deploy._verify_release_tree(
                    both_healthy_agents / "skills/ts-dev-dispatch",
                    expected_version="0.1.0-dev.33",
                    allow_pin=False,
                    ignore_pycache=False,
                )
                self.assertEqual(rb_miss_mf["tree_sha256"], meta33["tree_sha256"])

                # Corrupted content in `.34` (`anyinit.py` corrupted, all files present) + intact `.33` `.backup`
                # -> failed rollback MUST preserve `.33` `.backup` and restore intact `.33`!
                deploy.install(u_zip, str(meta33["sha256"]), both_healthy_agents, sync_desktop=False)
                deploy.install(zip34, str(meta34["sha256"]), both_healthy_agents, sync_desktop=False)
                (both_healthy_agents / "skills/ts-dev-dispatch/anyinit.py").write_text(
                    "# CORRUPTED_ANYINIT\n", encoding="utf-8"
                )
                with self.assertRaises(deploy.DeploymentError):
                    deploy.rollback(
                        both_healthy_agents,
                        "0.1.0-dev.32",
                        desktop_dir=temporary / "UnreachableDesktop",
                    )
                rb_corrupt_mf = deploy._verify_release_tree(
                    both_healthy_agents / "skills/ts-dev-dispatch",
                    expected_version="0.1.0-dev.33",
                    allow_pin=False,
                    ignore_pycache=False,
                )
                self.assertEqual(rb_corrupt_mf["tree_sha256"], meta33["tree_sha256"])

                # Uncertain read on `.backup` (`PermissionError` once reading `.backup/anyinit.py`) while active `.34`
                # is damaged MUST abort BEFORE deleting `.backup`, so retry restores intact `.33`!
                deploy.install(u_zip, str(meta33["sha256"]), both_healthy_agents, sync_desktop=False)
                deploy.install(zip34, str(meta34["sha256"]), both_healthy_agents, sync_desktop=False)
                (both_healthy_agents / "skills/ts-dev-dispatch/anyinit.py").write_text(
                    "# CORRUPTED_ACTIVE_ANYINIT\n", encoding="utf-8"
                )
                once_bak_perm = {"hit": False}

                def _perm_once_reading_backup_anyinit(path_p: Path):
                    if (
                        not once_bak_perm["hit"]
                        and path_p == (both_healthy_agents / "skills/.ts-dev-dispatch.backup/anyinit.py")
                    ):
                        once_bak_perm["hit"] = True
                        raise PermissionError("transient AV lock reading backup anyinit.py")
                    return real_open_vfd(path_p)

                with patch.object(
                    deploy, "_open_verified_single_file_fd", side_effect=_perm_once_reading_backup_anyinit
                ):
                    with self.assertRaises(deploy.DeploymentError):
                        deploy.rollback(
                            both_healthy_agents,
                            "0.1.0-dev.32",
                            desktop_dir=temporary / "UnreachableDesktop",
                        )
                self.assertTrue(once_bak_perm["hit"])
                self.assertTrue((both_healthy_agents / "skills/.ts-dev-dispatch.backup").is_dir())
                # Retry now that `.backup` read lock cleared -> failed desktop step restores intact `.33`!
                with self.assertRaises(deploy.DeploymentError):
                    deploy.rollback(
                        both_healthy_agents,
                        "0.1.0-dev.32",
                        desktop_dir=temporary / "UnreachableDesktop",
                    )
                rb_bak_retry_mf = deploy._verify_release_tree(
                    both_healthy_agents / "skills/ts-dev-dispatch",
                    expected_version="0.1.0-dev.33",
                    allow_pin=False,
                    ignore_pycache=False,
                )
                self.assertEqual(rb_bak_retry_mf["tree_sha256"], meta33["tree_sha256"])

                # Uncertain read on ALREADY-DAMAGED active `.34` (`PermissionError` once reading active `anyinit.py`)
                # while `.33` `.backup` is intact MUST ALSO preserve BOTH trees, so retry restores intact `.33`!
                deploy.install(u_zip, str(meta33["sha256"]), both_healthy_agents, sync_desktop=False)
                deploy.install(zip34, str(meta34["sha256"]), both_healthy_agents, sync_desktop=False)
                orig_any_sz = (both_healthy_agents / "skills/ts-dev-dispatch/anyinit.py").stat().st_size
                (both_healthy_agents / "skills/ts-dev-dispatch/anyinit.py").write_bytes(
                    b"#" + (b"X" * max(0, orig_any_sz - 2)) + b"\n"
                )
                once_dmg_act_perm = {"hit": False}

                def _perm_once_on_damaged_active(path_p: Path):
                    if (
                        not once_dmg_act_perm["hit"]
                        and path_p == (both_healthy_agents / "skills/ts-dev-dispatch/anyinit.py")
                    ):
                        once_dmg_act_perm["hit"] = True
                        raise PermissionError("transient AV lock on damaged active anyinit.py")
                    return real_open_vfd(path_p)

                with patch.object(
                    deploy, "_open_verified_single_file_fd", side_effect=_perm_once_on_damaged_active
                ):
                    with self.assertRaises(deploy.DeploymentError):
                        deploy.rollback(
                            both_healthy_agents,
                            "0.1.0-dev.32",
                            desktop_dir=temporary / "UnreachableDesktop",
                        )
                self.assertTrue(once_dmg_act_perm["hit"])
                self.assertTrue((both_healthy_agents / "skills/ts-dev-dispatch").is_dir())
                self.assertTrue((both_healthy_agents / "skills/.ts-dev-dispatch.backup").is_dir())
                # Once transient read error clears, retry preserves `.backup` and restores intact `.33`!
                with self.assertRaises(deploy.DeploymentError):
                    deploy.rollback(
                        both_healthy_agents,
                        "0.1.0-dev.32",
                        desktop_dir=temporary / "UnreachableDesktop",
                    )
                self.assertEqual(
                    deploy._verify_release_tree(
                        both_healthy_agents / "skills/ts-dev-dispatch",
                        expected_version="0.1.0-dev.33",
                        allow_pin=False,
                        ignore_pycache=False,
                    )["tree_sha256"],
                    meta33["tree_sha256"],
                )

                # 2) If interrupted cleanup of `.34` left partial `.34` (retaining `.34/RELEASE.json`, missing `SKILL.md`)
                #    alongside intact `.33` `.backup`:
                #    - 2a) second desktop failure restores complete `.33`;
                #    - 2b) retry with working desktop repairs and installs complete `.34` (`skill_upgraded=True`)!
                dmg_agents = temporary / "dmg_retry_agents"
                deploy.install(u_zip, str(meta33["sha256"]), dmg_agents, sync_desktop=False)
                deploy.install(zip34, str(meta34["sha256"]), dmg_agents, sync_desktop=False)
                self.assertEqual(
                    json.loads((dmg_agents / "skills/.ts-dev-dispatch.backup/RELEASE.json").read_text(encoding="utf-8"))["version"],
                    "0.1.0-dev.33",
                )
                # Keep real `.34/RELEASE.json` in `skills/ts-dev-dispatch`, delete `SKILL.md` to simulate partial cleanup!
                (dmg_agents / "skills/ts-dev-dispatch/SKILL.md").unlink()
                self.assertEqual(
                    json.loads((dmg_agents / "skills/ts-dev-dispatch/RELEASE.json").read_text(encoding="utf-8"))["version"],
                    "0.1.0-dev.34",
                )
                with patch.object(
                    ds_mod, "place_versioned_desktop_exe", side_effect=PermissionError("desk fail partial")
                ):
                    with self.assertRaises(PermissionError):
                        ds_mod.upgrade_to_latest(
                            expected_version="0.1.0-dev.34",
                            expected_exe_sha256=exe34_sha,
                            expected_zip_sha256=str(meta34["sha256"]),
                            codex_root=dmg_agents,
                            desktop_dir=desk,
                            home=home,
                            hub_dir=hub_sim,
                        )
                recovered_mf = deploy._verify_release_tree(
                    dmg_agents / "skills/ts-dev-dispatch",
                    expected_version="0.1.0-dev.33",
                    allow_pin=False,
                    ignore_pycache=False,
                )
                self.assertEqual(recovered_mf["tree_sha256"], meta33["tree_sha256"])

                # 2b) Re-seed partial `.34` (`RELEASE.json=="0.1.0-dev.34"`, missing `SKILL.md`) + intact `.33` `.backup`,
                #     let retry succeed -> MUST repair to complete `.34` (`skill_upgraded=True`)!
                dmg_ok_agents = temporary / "dmg_retry_ok_agents"
                deploy.install(u_zip, str(meta33["sha256"]), dmg_ok_agents, sync_desktop=False)
                deploy.install(zip34, str(meta34["sha256"]), dmg_ok_agents, sync_desktop=False)
                (dmg_ok_agents / "skills/ts-dev-dispatch/SKILL.md").unlink()
                repaired_up = ds_mod.upgrade_to_latest(
                    expected_version="0.1.0-dev.34",
                    expected_exe_sha256=exe34_sha,
                    expected_zip_sha256=str(meta34["sha256"]),
                    codex_root=dmg_ok_agents,
                    desktop_dir=desk,
                    home=home,
                    hub_dir=hub_sim,
                )
                self.assertTrue(repaired_up["ok"])
                self.assertTrue(repaired_up["skill_upgraded"])
                repaired_34_mf = deploy._verify_release_tree(
                    dmg_ok_agents / "skills/ts-dev-dispatch",
                    expected_version="0.1.0-dev.34",
                    allow_pin=False,
                    ignore_pycache=True,
                )
                self.assertEqual(repaired_34_mf["tree_sha256"], meta34["tree_sha256"])

                # 2c) Config Center UI state -> button action -> `/api/sync-desktop` `upgrade` MUST surface repair
                #     action (`skill_update_available=True`, `desktop_synced=False`) when active `.34` is damaged!
                (dmg_ok_agents / "skills/ts-dev-dispatch/SKILL.md").unlink()
                ui_scripts_src = ROOT / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"
                sys.path.insert(0, str(ui_scripts_src))
                try:
                    for mod_n in (
                        "codex_runtime",
                        "config_profiles",
                        "dispatch_mode",
                        "dispatch_lock",
                        "dispatch_telemetry",
                        "desktop_sync",
                        "config_ui",
                    ):
                        sys.modules.pop(mod_n, None)
                    ui_mod_dmg = load("ui_for_dmg_repair", ui_scripts_src / "config_ui.py")
                    (home / "dispatch.json").write_text(
                        json.dumps({"sandbox_mode": "workspace-write", "hub_dir": str(hub_sim)}) + "\n",
                        encoding="utf-8",
                    )
                    with patch.object(ui_mod_dmg, "codex_skills_root", return_value=dmg_ok_agents), patch.dict(
                        os.environ, {"TS_DISPATCH_DESKTOP_DIR": str(desk)}
                    ):
                        dmg_state = ui_mod_dmg.state(tele_scope="local")
                        ds_ui = dmg_state["desktop_sync"]
                        self.assertTrue(ds_ui["skill_update_available"])
                        self.assertFalse(ds_ui["desktop_synced"])
                        self.assertEqual(ds_ui["hub_latest_version"], "0.1.0-dev.34")
                        # Exact button dispatch rule from `config_ui.html`!
                        btn_payload = (
                            {
                                "action": "upgrade",
                                "expected_version": ds_ui["hub_latest_version"],
                                "expected_exe_sha256": ds_ui["hub_latest_exe_sha256"],
                                "expected_zip_sha256": ds_ui["hub_latest_zip_sha256"],
                            }
                            if (ds_ui["skill_update_available"] and ds_ui["hub_latest_version"])
                            else {"action": "verify"}
                        )
                        self.assertEqual(btn_payload["action"], "upgrade")
                        ui_sync_out = ui_mod_dmg._handle_desktop_sync_action(
                            btn_payload, dmg_state["active"]["config"]
                        )
                        self.assertTrue(ui_sync_out["ok"])
                        self.assertTrue(ui_sync_out["skill_upgraded"])
                        healed_state = ui_mod_dmg.state(tele_scope="local")
                        self.assertFalse(healed_state["desktop_sync"]["skill_update_available"])
                        self.assertTrue(healed_state["desktop_sync"]["desktop_synced"])

                        # 2d) Valid JSON `null` in `MANIFEST.json` OR `RELEASE.json` MUST NOT crash Config Center UI
                        #     (`render_page()` / `state()`), and button `upgrade` MUST repair back to verified `.34`!
                        for null_rel in ("MANIFEST.json", "RELEASE.json"):
                            (dmg_ok_agents / "skills/ts-dev-dispatch" / null_rel).write_text(
                                "null\n", encoding="utf-8"
                            )
                            page_html = ui_mod_dmg.render_page()
                            self.assertIn(b"TS-dev-dispatch", page_html)
                            null_st = ui_mod_dmg.state(tele_scope="local")
                            ds_null = null_st["desktop_sync"]
                            self.assertTrue(ds_null["skill_update_available"])
                            self.assertFalse(ds_null["desktop_synced"])
                            null_payload = {
                                "action": "upgrade",
                                "expected_version": ds_null["hub_latest_version"],
                                "expected_exe_sha256": ds_null["hub_latest_exe_sha256"],
                                "expected_zip_sha256": ds_null["hub_latest_zip_sha256"],
                            }
                            null_out = ui_mod_dmg._handle_desktop_sync_action(
                                null_payload, null_st["active"]["config"]
                            )
                            self.assertTrue(null_out["ok"])
                            self.assertTrue(null_out["skill_upgraded"])
                            null_healed = deploy._verify_release_tree(
                                dmg_ok_agents / "skills/ts-dev-dispatch",
                                expected_version="0.1.0-dev.34",
                                allow_pin=False,
                                ignore_pycache=True,
                            )
                            self.assertEqual(null_healed["tree_sha256"], meta34["tree_sha256"])

                        # 2e) Corrupted metadata field values (truncated `RELEASE.json` `"0.1.0-dev."` OR unhashable
                        #     `MANIFEST.json` `"platform": []`) MUST ALSO repair to `.34` via UI `upgrade`, while
                        #     preserving downgrade protection when `MANIFEST.json` holds a valid higher version!
                        (dmg_ok_agents / "skills/ts-dev-dispatch/RELEASE.json").write_text(
                            '{"version": "0.1.0-dev."}\n', encoding="utf-8"
                        )
                        trunc_st = ui_mod_dmg.state(tele_scope="local")
                        ds_trunc = trunc_st["desktop_sync"]
                        self.assertTrue(ds_trunc["skill_update_available"])
                        trunc_out = ui_mod_dmg._handle_desktop_sync_action(
                            {
                                "action": "upgrade",
                                "expected_version": ds_trunc["hub_latest_version"],
                                "expected_exe_sha256": ds_trunc["hub_latest_exe_sha256"],
                                "expected_zip_sha256": ds_trunc["hub_latest_zip_sha256"],
                            },
                            trunc_st["active"]["config"],
                        )
                        self.assertTrue(trunc_out["ok"] and trunc_out["skill_upgraded"])
                        self.assertEqual(
                            deploy._verify_release_tree(
                                dmg_ok_agents / "skills/ts-dev-dispatch",
                                expected_version="0.1.0-dev.34",
                                allow_pin=False,
                                ignore_pycache=True,
                            )["tree_sha256"],
                            meta34["tree_sha256"],
                        )

                        bad_plat_mf = json.loads(
                            (dmg_ok_agents / "skills/ts-dev-dispatch/MANIFEST.json").read_text(encoding="utf-8")
                        )
                        bad_plat_mf["platform"] = []
                        (dmg_ok_agents / "skills/ts-dev-dispatch/MANIFEST.json").write_text(
                            json.dumps(bad_plat_mf) + "\n", encoding="utf-8"
                        )
                        plat_st = ui_mod_dmg.state(tele_scope="local")
                        ds_plat = plat_st["desktop_sync"]
                        self.assertTrue(ds_plat["skill_update_available"])
                        plat_out = ui_mod_dmg._handle_desktop_sync_action(
                            {
                                "action": "upgrade",
                                "expected_version": ds_plat["hub_latest_version"],
                                "expected_exe_sha256": ds_plat["hub_latest_exe_sha256"],
                                "expected_zip_sha256": ds_plat["hub_latest_zip_sha256"],
                            },
                            plat_st["active"]["config"],
                        )
                        self.assertTrue(plat_out["ok"] and plat_out["skill_upgraded"])
                        self.assertEqual(
                            deploy._verify_release_tree(
                                dmg_ok_agents / "skills/ts-dev-dispatch",
                                expected_version="0.1.0-dev.34",
                                allow_pin=False,
                                ignore_pycache=True,
                            )["tree_sha256"],
                            meta34["tree_sha256"],
                        )

                        # Higher valid version (`0.1.0-dev.35`) in `MANIFEST.json` despite truncated `RELEASE.json`
                        # MUST still preserve downgrade protection against Hub `.34`!
                        higher_agents = temporary / "higher_v35_agents"
                        (higher_agents / "skills/ts-dev-dispatch").mkdir(parents=True)
                        (higher_agents / "skills/ts-dev-dispatch/RELEASE.json").write_text(
                            '{"version": "0.1.0-dev."}\n', encoding="utf-8"
                        )
                        (higher_agents / "skills/ts-dev-dispatch/MANIFEST.json").write_text(
                            '{"version": "0.1.0-dev.35"}\n', encoding="utf-8"
                        )
                        no_dg_res = ui_mod_dmg.desktop_sync.upgrade_to_latest(
                            codex_root=higher_agents,
                            desktop_dir=desk,
                            home=home,
                            hub_dir=hub_sim,
                        )
                        self.assertEqual(no_dg_res["version"], "0.1.0-dev.35")
                        self.assertFalse(no_dg_res["skill_upgraded"])

                        # Valid-SemVer truncation (`0.1.0-dev.35` truncated to valid `"0.1.0-dev.3"` in `RELEASE.json`,
                        # while `MANIFEST.json` retains `"0.1.0-dev.35"`) MUST ALSO block downgrade to Hub `.34`!
                        def _build_fixture_ver(ver_s: str, out_z: Path) -> dict[str, object]:
                            (v32_src / "RELEASE.json").write_text(
                                json.dumps({"platform": "codex", "version": ver_s}) + "\n",
                                encoding="utf-8",
                            )
                            subprocess.run(["git", "add", "."], cwd=repo, check=True)
                            subprocess.run(
                                ["git", "-c", "user.name=T", "-c", "user.email=t@e.invalid", "commit", "-q", "-m", ver_s],
                                cwd=repo,
                                check=True,
                            )
                            c_ver = subprocess.run(
                                ["git", "rev-parse", "HEAD"],
                                cwd=repo,
                                check=True,
                                capture_output=True,
                                text=True,
                            ).stdout.strip()
                            return builder.build(repo, out_z, version=ver_s, source_commit=c_ver)

                        zip35 = temporary / "ts-dev-dispatch-0.1.0-dev.35.zip"
                        meta35 = _build_fixture_ver("0.1.0-dev.35", zip35)
                        valid_trunc_35_agents = temporary / "valid_trunc_35_agents"
                        deploy.install(zip35, str(meta35["sha256"]), valid_trunc_35_agents, sync_desktop=False)
                        (valid_trunc_35_agents / "skills/ts-dev-dispatch/RELEASE.json").write_text(
                            '{"version": "0.1.0-dev.3"}\n', encoding="utf-8"
                        )
                        no_dg_valid = ui_mod_dmg.desktop_sync.upgrade_to_latest(
                            codex_root=valid_trunc_35_agents,
                            desktop_dir=desk,
                            home=home,
                            hub_dir=hub_sim,
                        )
                        self.assertEqual(no_dg_valid["version"], "0.1.0-dev.35")
                        self.assertFalse(no_dg_valid["skill_upgraded"])

                        # Meanwhile, same-version `.34` whose `RELEASE.json` is truncated to valid `"0.1.0-dev.3"`
                        # MUST still be repaired to complete `.34` via UI `upgrade`!
                        (dmg_ok_agents / "skills/ts-dev-dispatch/RELEASE.json").write_text(
                            '{"version": "0.1.0-dev.3"}\n', encoding="utf-8"
                        )
                        vt34_st = ui_mod_dmg.state(tele_scope="local")
                        self.assertTrue(vt34_st["desktop_sync"]["skill_update_available"])
                        vt34_out = ui_mod_dmg._handle_desktop_sync_action(
                            {
                                "action": "upgrade",
                                "expected_version": vt34_st["desktop_sync"]["hub_latest_version"],
                                "expected_exe_sha256": vt34_st["desktop_sync"]["hub_latest_exe_sha256"],
                                "expected_zip_sha256": vt34_st["desktop_sync"]["hub_latest_zip_sha256"],
                            },
                            vt34_st["active"]["config"],
                        )
                        self.assertTrue(vt34_out["ok"] and vt34_out["skill_upgraded"])
                        self.assertEqual(
                            deploy._verify_release_tree(
                                dmg_ok_agents / "skills/ts-dev-dispatch",
                                expected_version="0.1.0-dev.34",
                                allow_pin=False,
                                ignore_pycache=True,
                            )["tree_sha256"],
                            meta34["tree_sha256"],
                        )

                        # Post-install `pin_file.exists()` raising `PermissionError` inside `upgrade_to_latest`
                        # MUST compensate active skill back to `.33`, keep `.33` pin & Desktop EXE untouched!
                        pin_probe_agents = temporary / "pin_probe_agents"
                        pin_probe_desk = temporary / "pin_probe_desk"
                        pin_probe_desk.mkdir()
                        deploy.install(
                            u_zip,
                            str(meta33["sha256"]),
                            pin_probe_agents,
                            exe_sha256=fake_sha,
                            desktop_dir=pin_probe_desk,
                        )
                        orig_pin33_bytes = (
                            pin_probe_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.33/build-manifest.json"
                        ).read_bytes()
                        real_p_exists = Path.exists
                        once_pin_probe = {"hit": False}
                        target_pin34 = (
                            pin_probe_agents.resolve()
                            / "skill-releases/ts-dev-dispatch/0.1.0-dev.34/build-manifest.json"
                        )

                        def _fail_pin34_exists_after_install(self_p: Path, *ea, **ekw):
                            if (
                                not once_pin_probe["hit"]
                                and self_p == target_pin34
                                and (pin_probe_agents / "skills/.ts-dev-dispatch.backup").exists()
                            ):
                                once_pin_probe["hit"] = True
                                raise PermissionError("pin_file.exists permission denied")
                            return real_p_exists(self_p, *ea, **ekw)

                        with patch.object(ui_mod_dmg, "codex_skills_root", return_value=pin_probe_agents), patch.dict(
                            os.environ, {"TS_DISPATCH_DESKTOP_DIR": str(pin_probe_desk)}
                        ), patch.object(Path, "exists", _fail_pin34_exists_after_install):
                            with self.assertRaises(PermissionError):
                                ui_mod_dmg._handle_desktop_sync_action(
                                    {
                                        "action": "upgrade",
                                        "expected_version": "0.1.0-dev.34",
                                        "expected_exe_sha256": exe34_sha,
                                        "expected_zip_sha256": str(meta34["sha256"]),
                                    },
                                    vt34_st["active"]["config"],
                                )
                        self.assertTrue(once_pin_probe["hit"])
                        self.assertEqual(
                            deploy._verify_release_tree(
                                pin_probe_agents / "skills/ts-dev-dispatch",
                                expected_version="0.1.0-dev.33",
                                allow_pin=False,
                                ignore_pycache=True,
                            )["tree_sha256"],
                            meta33["tree_sha256"],
                        )
                        self.assertEqual(
                            (
                                pin_probe_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.33/build-manifest.json"
                            ).read_bytes(),
                            orig_pin33_bytes,
                        )
                        self.assertFalse(target_pin34.exists())
                        self.assertEqual(
                            hashlib.sha256(
                                (pin_probe_desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").read_bytes()
                            ).hexdigest(),
                            fake_sha,
                        )

                        # Build-metadata-only difference (`0.1.0-dev.33+b1` -> `0.1.0-dev.33+b2`, equal SemVer precedence)
                        # MUST upgrade BOTH active skill AND Desktop EXE to `0.1.0-dev.33+b2` (never mix `+b1` & `+b2`)!
                        hub_bmeta = temporary / "hub_bmeta"
                        rel_b1 = hub_bmeta / "08_正式发布/v0.1.0-dev.33+b1"
                        rel_b2 = hub_bmeta / "08_正式发布/v0.1.0-dev.33+b2"
                        rel_b1.mkdir(parents=True)
                        rel_b2.mkdir(parents=True)
                        zip_b1 = rel_b1 / "ts-dev-dispatch-0.1.0-dev.33+b1.zip"
                        zip_b2 = rel_b2 / "ts-dev-dispatch-0.1.0-dev.33+b2.zip"
                        meta_b1 = _build_fixture_ver("0.1.0-dev.33+b1", zip_b1)
                        meta_b2 = _build_fixture_ver("0.1.0-dev.33+b2", zip_b2)
                        exe_b1_bytes = b"MZ-exe-build-b1"
                        exe_b2_bytes = b"MZ-exe-build-b2"
                        exe_b1_sha = hashlib.sha256(exe_b1_bytes).hexdigest()
                        exe_b2_sha = hashlib.sha256(exe_b2_bytes).hexdigest()
                        (rel_b1 / "TS-Dispatch-Config.exe").write_bytes(exe_b1_bytes)
                        (rel_b2 / "TS-Dispatch-Config.exe").write_bytes(exe_b2_bytes)
                        (rel_b1 / "build-manifest.json").write_text(
                            json.dumps(
                                {
                                    "version": "0.1.0-dev.33+b1",
                                    "config_app": {"sha256": exe_b1_sha},
                                    "skill_archive": {"sha256": meta_b1["sha256"], "tree_sha256": meta_b1["tree_sha256"]},
                                }
                            ),
                            encoding="utf-8",
                        )
                        (rel_b2 / "build-manifest.json").write_text(
                            json.dumps(
                                {
                                    "version": "0.1.0-dev.33+b2",
                                    "config_app": {"sha256": exe_b2_sha},
                                    "skill_archive": {"sha256": meta_b2["sha256"], "tree_sha256": meta_b2["tree_sha256"]},
                                }
                            ),
                            encoding="utf-8",
                        )
                        bmeta_agents = temporary / "bmeta_agents"
                        bmeta_desk = temporary / "bmeta_desk"
                        bmeta_desk.mkdir()
                        deploy.install(
                            zip_b1,
                            str(meta_b1["sha256"]),
                            bmeta_agents,
                            exe_sha256=exe_b1_sha,
                            desktop_dir=bmeta_desk,
                        )
                        self.assertTrue((bmeta_desk / "TS-Dispatch-Config-v0.1.0-dev.33+b1.exe").is_file())
                        bmeta_cfg = dict(vt34_st["active"]["config"], hub_dir=str(hub_bmeta))
                        (home / "dispatch.json").write_text(
                            json.dumps({"sandbox_mode": "workspace-write", "hub_dir": str(hub_bmeta)}) + "\n",
                            encoding="utf-8",
                        )
                        with patch.object(ui_mod_dmg, "codex_skills_root", return_value=bmeta_agents), patch.dict(
                            os.environ, {"TS_DISPATCH_DESKTOP_DIR": str(bmeta_desk)}
                        ):
                            bm_st = ui_mod_dmg.state(tele_scope="local")
                            self.assertTrue(bm_st["desktop_sync"]["skill_update_available"])
                            self.assertEqual(bm_st["desktop_sync"]["hub_latest_version"], "0.1.0-dev.33+b2")
                            bm_up = ui_mod_dmg._handle_desktop_sync_action(
                                {
                                    "action": "upgrade",
                                    "expected_version": "0.1.0-dev.33+b2",
                                    "expected_exe_sha256": exe_b2_sha,
                                    "expected_zip_sha256": str(meta_b2["sha256"]),
                                },
                                bmeta_cfg,
                            )
                        self.assertTrue(bm_up["ok"])
                        self.assertTrue(bm_up["skill_upgraded"])
                        self.assertEqual(bm_up["version"], "0.1.0-dev.33+b2")
                        self.assertEqual(
                            deploy._verify_release_tree(
                                bmeta_agents / "skills/ts-dev-dispatch",
                                expected_version="0.1.0-dev.33+b2",
                                allow_pin=False,
                                ignore_pycache=True,
                            )["tree_sha256"],
                            meta_b2["tree_sha256"],
                        )
                        self.assertTrue((bmeta_desk / "TS-Dispatch-Config-v0.1.0-dev.33+b2.exe").is_file())
                        self.assertFalse((bmeta_desk / "TS-Dispatch-Config-v0.1.0-dev.33+b1.exe").exists())
                        (home / "dispatch.json").write_text(
                            json.dumps({"sandbox_mode": "workspace-write", "hub_dir": str(hub_sim)}) + "\n",
                            encoding="utf-8",
                        )

                        # R15 #1: Higher-version `.35` whose `RELEASE.json` is truncated to valid `"0.1.0-dev.3"` AND
                        # whose `MANIFEST.json` (`"0.1.0-dev.35"`) temporarily raises `PermissionError` MUST abort
                        # BOTH `desktop_sync.upgrade_to_latest` AND `codex_generic_deploy.install(forbid_downgrade=True)`,
                        # and once readable again MUST preserve `.35`!
                        r15_1_agents = temporary / "r15_1_agents"
                        r15_1_desk = temporary / "r15_1_desk"
                        r15_1_desk.mkdir()
                        deploy.install(zip35, str(meta35["sha256"]), r15_1_agents, sync_desktop=False)
                        exe35_bytes = b"MZ-exe-v35-keep"
                        (r15_1_desk / "TS-Dispatch-Config-v0.1.0-dev.35.exe").write_bytes(exe35_bytes)
                        (r15_1_agents / "skills/ts-dev-dispatch/RELEASE.json").write_text(
                            '{"version": "0.1.0-dev.3"}\n', encoding="utf-8"
                        )
                        active_mf35 = (r15_1_agents / "skills/ts-dev-dispatch/MANIFEST.json").resolve()
                        real_read_text = Path.read_text

                        def _deny_mf35_read_text(self_p: Path, *rta, **rtkw):
                            if self_p.resolve() == active_mf35:
                                raise PermissionError("transient lock on active MANIFEST.json")
                            return real_read_text(self_p, *rta, **rtkw)

                        with patch.object(Path, "read_text", _deny_mf35_read_text):
                            with self.assertRaises(PermissionError):
                                ui_mod_dmg.desktop_sync.upgrade_to_latest(
                                    codex_root=r15_1_agents,
                                    desktop_dir=r15_1_desk,
                                    home=home,
                                    hub_dir=hub_sim,
                                )

                        real_rvf = deploy._read_verified_single_file

                        def _deny_mf35_rvf(path_p: Path, *rva, **rvkw) -> bytes:
                            if path_p.resolve() == active_mf35:
                                raise PermissionError("transient lock on active MANIFEST.json in deploy")
                            return real_rvf(path_p, *rva, **rvkw)

                        with patch.object(deploy, "_read_verified_single_file", _deny_mf35_rvf):
                            with self.assertRaises(PermissionError):
                                deploy.install(
                                    zip34,
                                    str(meta34["sha256"]),
                                    r15_1_agents,
                                    sync_desktop=False,
                                    forbid_downgrade=True,
                                )

                        r15_1_after = ui_mod_dmg.desktop_sync.upgrade_to_latest(
                            codex_root=r15_1_agents,
                            desktop_dir=r15_1_desk,
                            home=home,
                            hub_dir=hub_sim,
                        )
                        self.assertEqual(r15_1_after["version"], "0.1.0-dev.35")
                        self.assertFalse(r15_1_after["skill_upgraded"])
                        self.assertEqual(
                            json.loads(active_mf35.read_text(encoding="utf-8"))["version"],
                            "0.1.0-dev.35",
                        )
                        self.assertEqual(
                            (r15_1_desk / "TS-Dispatch-Config-v0.1.0-dev.35.exe").read_bytes(),
                            exe35_bytes,
                        )

                        # R15 #2: Post-publish `PermissionError` inside `_retire_legacy_generic` (`skills/mb-dispatch-any`)
                        # before `install()` returns MUST revert active `.33` tree, preserve `.33` pin & Desktop EXE,
                        # and leave no `.34` release/pin!
                        r15_2_agents = temporary / "r15_2_agents"
                        r15_2_desk = temporary / "r15_2_desk"
                        r15_2_desk.mkdir()
                        deploy.install(
                            u_zip,
                            str(meta33["sha256"]),
                            r15_2_agents,
                            exe_sha256=fake_sha,
                            desktop_dir=r15_2_desk,
                        )
                        orig_r15_2_pin33 = (
                            r15_2_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.33/build-manifest.json"
                        ).read_bytes()
                        legacy_entry = (r15_2_agents.resolve() / "skills/mb-dispatch-any")
                        once_leg_perm = {"hit": False}
                        real_exists_r15 = Path.exists

                        def _fail_legacy_exists_once(self_p: Path, *ea, **ekw):
                            if not once_leg_perm["hit"] and self_p == legacy_entry:
                                once_leg_perm["hit"] = True
                                raise PermissionError("PermissionError probing legacy mb-dispatch-any")
                            return real_exists_r15(self_p, *ea, **ekw)

                        with patch.object(ui_mod_dmg, "codex_skills_root", return_value=r15_2_agents), patch.dict(
                            os.environ, {"TS_DISPATCH_DESKTOP_DIR": str(r15_2_desk)}
                        ), patch.object(Path, "exists", _fail_legacy_exists_once):
                            with self.assertRaises(PermissionError):
                                ui_mod_dmg._handle_desktop_sync_action(
                                    {
                                        "action": "upgrade",
                                        "expected_version": "0.1.0-dev.34",
                                        "expected_exe_sha256": exe34_sha,
                                        "expected_zip_sha256": str(meta34["sha256"]),
                                    },
                                    vt34_st["active"]["config"],
                                )
                        self.assertTrue(once_leg_perm["hit"])
                        self.assertEqual(
                            deploy._verify_release_tree(
                                r15_2_agents / "skills/ts-dev-dispatch",
                                expected_version="0.1.0-dev.33",
                                allow_pin=False,
                                ignore_pycache=False,
                            )["tree_sha256"],
                            meta33["tree_sha256"],
                        )
                        self.assertEqual(
                            (
                                r15_2_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.33/build-manifest.json"
                            ).read_bytes(),
                            orig_r15_2_pin33,
                        )
                        self.assertFalse(
                            (r15_2_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.34").exists()
                        )
                        self.assertEqual(
                            hashlib.sha256(
                                (r15_2_desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").read_bytes()
                            ).hexdigest(),
                            fake_sha,
                        )

                        # R15 #3: Pre-existing conflicting `.34` pin temporarily unreadable right before `_atomic_write_pin`
                        # MUST abort upgrade and preserve original `.34` pin byte-for-byte!
                        r15_3_agents = temporary / "r15_3_agents"
                        r15_3_desk = temporary / "r15_3_desk"
                        r15_3_desk.mkdir()
                        deploy.install(
                            u_zip,
                            str(meta33["sha256"]),
                            r15_3_agents,
                            exe_sha256=fake_sha,
                            desktop_dir=r15_3_desk,
                        )
                        r15_3_rel34 = r15_3_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.34"
                        r15_3_rel34.mkdir(parents=True)
                        r15_3_pin34 = r15_3_rel34 / "build-manifest.json"
                        conflict_pin34_bytes = (
                            json.dumps(
                                {
                                    "version": "0.1.0-dev.34",
                                    "config_app": {"sha256": "f" * 64},
                                    "skill_archive": {
                                        "sha256": str(meta34["sha256"]),
                                        "tree_sha256": str(meta34["tree_sha256"]),
                                    },
                                },
                                indent=2,
                                sort_keys=True,
                            )
                            + "\n"
                        ).encode("utf-8")
                        r15_3_pin34.write_bytes(conflict_pin34_bytes)

                        def _stub_install_34(arc_p, sha_s, root_p, **_ikw):
                            act_d = root_p / "skills/ts-dev-dispatch"
                            bak_d = root_p / "skills/.ts-dev-dispatch.backup"
                            if bak_d.exists():
                                shutil.rmtree(bak_d)
                            os.replace(act_d, bak_d)
                            act_d.mkdir(parents=True)
                            (act_d / "RELEASE.json").write_text('{"version": "0.1.0-dev.34"}\n', encoding="utf-8")
                            return {"version": "0.1.0-dev.34", "backup": str(bak_d)}

                        # Control: readable conflicting pin is rejected
                        with patch.dict(sys.modules, {"codex_generic_deploy": deploy}), patch.object(
                            deploy, "install", _stub_install_34
                        ):
                            with self.assertRaises(ValueError):
                                ui_mod_dmg.desktop_sync.upgrade_to_latest(
                                    codex_root=r15_3_agents,
                                    desktop_dir=r15_3_desk,
                                    home=home,
                                    hub_dir=hub_sim,
                                )
                        self.assertEqual(r15_3_pin34.read_bytes(), conflict_pin34_bytes)

                        # Fault: 1-shot `PermissionError` reading existing `.34` pin right before `_atomic_write_pin`
                        real_read_bytes_r15 = Path.read_bytes
                        once_pin34_read = {"hit": False}

                        def _deny_pin34_read_once(self_p: Path, *rba, **rbkw):
                            if not once_pin34_read["hit"] and self_p.resolve() == r15_3_pin34.resolve():
                                once_pin34_read["hit"] = True
                                raise PermissionError("transient lock reading existing .34 build-manifest.json")
                            return real_read_bytes_r15(self_p, *rba, **rbkw)

                        with patch.dict(sys.modules, {"codex_generic_deploy": deploy}), patch.object(
                            deploy, "install", _stub_install_34
                        ), patch.object(
                            Path, "read_bytes", _deny_pin34_read_once
                        ):
                            with self.assertRaises(PermissionError):
                                ui_mod_dmg.desktop_sync.upgrade_to_latest(
                                    codex_root=r15_3_agents,
                                    desktop_dir=r15_3_desk,
                                    home=home,
                                    hub_dir=hub_sim,
                                )
                        self.assertTrue(once_pin34_read["hit"])
                        self.assertEqual(r15_3_pin34.read_bytes(), conflict_pin34_bytes)
                        self.assertEqual(
                            deploy._verify_release_tree(
                                r15_3_agents / "skills/ts-dev-dispatch",
                                expected_version="0.1.0-dev.33",
                                allow_pin=False,
                                ignore_pycache=True,
                            )["tree_sha256"],
                            meta33["tree_sha256"],
                        )
                        self.assertEqual(
                            hashlib.sha256(
                                (r15_3_desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").read_bytes()
                            ).hexdigest(),
                            fake_sha,
                        )

                        # R15 Bonus: Healthy active `.34` with missing `skill-releases/ts-dev-dispatch/0.1.0-dev.34`
                        # directory MUST materialize the pin on BOTH `upgrade` AND explicit `place` so subsequent
                        # `verify` and `only_if_pinned` self-heal succeed!
                        r15_4_agents = temporary / "r15_4_agents"
                        r15_4_desk = temporary / "r15_4_desk"
                        r15_4_desk.mkdir()
                        deploy.install(zip34, str(meta34["sha256"]), r15_4_agents, sync_desktop=False)
                        shutil.rmtree(r15_4_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.34")
                        up_nocache = ui_mod_dmg.desktop_sync.upgrade_to_latest(
                            codex_root=r15_4_agents,
                            desktop_dir=r15_4_desk,
                            home=home,
                            hub_dir=hub_sim,
                        )
                        self.assertTrue(up_nocache["ok"])
                        self.assertTrue(
                            (r15_4_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.34/build-manifest.json").is_file()
                        )
                        ver_nocache_up = ui_mod_dmg.desktop_sync.verify_desktop_only(
                            codex_root=r15_4_agents,
                            desktop_dir=r15_4_desk,
                            home=home,
                            hub_dir=hub_sim,
                        )
                        self.assertTrue(ver_nocache_up["ok"])
                        self.assertEqual(ver_nocache_up["desktop"]["status"], "up_to_date")

                        shutil.rmtree(r15_4_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.34")
                        (r15_4_desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").unlink()
                        pl_nocache = ui_mod_dmg.desktop_sync.place_for_active_skill(
                            expected_version="0.1.0-dev.34",
                            expected_exe_sha256=exe34_sha,
                            codex_root=r15_4_agents,
                            desktop_dir=r15_4_desk,
                            home=home,
                            hub_dir=hub_sim,
                        )
                        self.assertTrue(pl_nocache["ok"])
                        self.assertTrue(
                            (r15_4_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.34/build-manifest.json").is_file()
                        )
                        ver_nocache_pl = ui_mod_dmg.desktop_sync.verify_desktop_only(
                            codex_root=r15_4_agents,
                            desktop_dir=r15_4_desk,
                            home=home,
                            hub_dir=hub_sim,
                        )
                        self.assertTrue(ver_nocache_pl["ok"])
                        self.assertEqual(ver_nocache_pl["desktop"]["status"], "up_to_date")
                        (r15_4_desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").unlink()
                        heal_nocache = ui_mod_dmg.desktop_sync.place_for_active_skill(
                            only_if_pinned=True,
                            codex_root=r15_4_agents,
                            desktop_dir=r15_4_desk,
                            home=home,
                            hub_dir=hub_sim,
                        )
                        self.assertTrue(heal_nocache["ok"])
                        self.assertEqual(heal_nocache["desktop"]["status"], "updated")

                        # R16 #1: One-click install (`config_ui.install_bundled_skill`) encountering a Desktop sync
                        # `PermissionError` MUST abort and roll back active `.34` -> `.33`, restore retired legacy
                        # skills, preserve `.33` pin & `.33` Desktop EXE, and leave no `.34` release/pin!
                        r16_1_agents = temporary / "r16_1_agents"
                        r16_1_desk = temporary / "r16_1_desk"
                        r16_1_desk.mkdir()
                        deploy.install(
                            u_zip,
                            str(meta33["sha256"]),
                            r16_1_agents,
                            exe_sha256=fake_sha,
                            desktop_dir=r16_1_desk,
                        )
                        orig_r16_1_pin33 = (
                            r16_1_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.33/build-manifest.json"
                        ).read_bytes()
                        for leg_d, leg_v in (("dev-dispatch", "0.1.0-dev.17"), ("mb-dispatch-any", "0.1.0-dev.3")):
                            lp = r16_1_agents / "skills" / leg_d
                            lp.mkdir(parents=True)
                            (lp / "SKILL.md").write_text(f"legacy {leg_d}", encoding="utf-8")
                            (lp / "MANIFEST.json").write_text(
                                json.dumps({"platform": "codex", "variant": "generic", "version": leg_v}),
                                encoding="utf-8",
                            )
                        r16_bundle_dir = temporary / "r16_bundled_34"
                        r16_bundle_dir.mkdir()
                        shutil.copy2(zip34, r16_bundle_dir / "ts-dev-dispatch.zip")
                        (r16_bundle_dir / "release-info.json").write_text(
                            json.dumps(
                                {
                                    "version": "0.1.0-dev.34",
                                    "sha256": str(meta34["sha256"]),
                                    "tree_sha256": str(meta34["tree_sha256"]),
                                }
                            )
                            + "\n",
                            encoding="utf-8",
                        )
                        r16_self_exe = temporary / "R16-Bundled-Config-34.exe"
                        r16_self_exe.write_bytes(b"MZ-bundled-34")
                        real_replace_r16 = os.replace
                        real_link_r16 = os.link
                        r16_desk_hit = {"hit": False}

                        def _fail_desk34_replace(src_p, dst_p, *ra, **rkw):
                            if Path(dst_p).name == "TS-Dispatch-Config-v0.1.0-dev.34.exe":
                                r16_desk_hit["hit"] = True
                                raise PermissionError("desktop write blocked during one-click install")
                            return real_replace_r16(src_p, dst_p, *ra, **rkw)

                        def _fail_desk34_link(src_p, dst_p, *la, **lkw):
                            if Path(dst_p).name == "TS-Dispatch-Config-v0.1.0-dev.34.exe":
                                r16_desk_hit["hit"] = True
                                raise PermissionError("desktop write blocked during one-click install")
                            return real_link_r16(src_p, dst_p, *la, **lkw)

                        with patch.object(ui_mod_dmg, "_bundled_release_dir", return_value=r16_bundle_dir), patch.object(
                            ui_mod_dmg, "codex_skills_root", return_value=r16_1_agents
                        ), patch.dict(
                            os.environ, {"TS_DISPATCH_DESKTOP_DIR": str(r16_1_desk)}
                        ), patch.object(sys, "frozen", True, create=True), patch.object(
                            sys, "_MEIPASS", str(r16_bundle_dir.parent), create=True
                        ), patch.object(sys, "executable", str(r16_self_exe)), patch.object(
                            os, "replace", _fail_desk34_replace
                        ), patch.object(os, "link", _fail_desk34_link):
                            (r16_bundle_dir.parent / "bundled_release").mkdir(exist_ok=True)
                            shutil.copy2(
                                r16_bundle_dir / "release-info.json",
                                r16_bundle_dir.parent / "bundled_release/release-info.json",
                            )
                            with self.assertRaises(PermissionError):
                                ui_mod_dmg.install_bundled_skill()

                        self.assertTrue(r16_desk_hit["hit"])
                        self.assertEqual(
                            deploy._verify_release_tree(
                                r16_1_agents / "skills/ts-dev-dispatch",
                                expected_version="0.1.0-dev.33",
                                allow_pin=False,
                                ignore_pycache=False,
                            )["tree_sha256"],
                            meta33["tree_sha256"],
                        )
                        self.assertTrue((r16_1_agents / "skills/dev-dispatch/SKILL.md").is_file())
                        self.assertTrue((r16_1_agents / "skills/mb-dispatch-any/SKILL.md").is_file())
                        self.assertEqual(
                            (
                                r16_1_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.33/build-manifest.json"
                            ).read_bytes(),
                            orig_r16_1_pin33,
                        )
                        self.assertFalse(
                            (r16_1_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.34").exists()
                        )
                        self.assertEqual(
                            hashlib.sha256(
                                (r16_1_desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").read_bytes()
                            ).hexdigest(),
                            fake_sha,
                        )

                        # R16 #2: Same version `"0.1.0-dev.34"` with two distinct trees (Active = Build A, Cache & Hub = Build B)
                        # MUST be rejected by BOTH `upgrade` AND explicit `place`, preserving original pin & Desktop EXE!
                        (v32_src / "SKILL.md").write_text("# Dispatch v34 Build A\n", encoding="utf-8")
                        zip34_a = temporary / "ts-dev-dispatch-0.1.0-dev.34-buildA.zip"
                        meta34_a = _build_fixture_ver("0.1.0-dev.34", zip34_a)
                        self.assertNotEqual(meta34_a["tree_sha256"], meta34["tree_sha256"])

                        r16_2_agents = temporary / "r16_2_agents"
                        r16_2_desk = temporary / "r16_2_desk"
                        r16_2_desk.mkdir()
                        deploy.install(zip34_a, str(meta34_a["sha256"]), r16_2_agents, sync_desktop=False)
                        exe34_a_bytes = b"MZ-exe-34-build-A"
                        (r16_2_desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").write_bytes(exe34_a_bytes)
                        # Replace `skill-releases/ts-dev-dispatch/0.1.0-dev.34` with Build B (same version, no pin yet)
                        rel34_cache_dir = r16_2_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.34"
                        shutil.rmtree(rel34_cache_dir)
                        deploy.packaging.extract_verified_zip(
                            zip34.read_bytes(),
                            str(meta34["sha256"]),
                            r16_2_agents / "skill-releases/ts-dev-dispatch",
                            _name_factory=lambda: "0.1.0-dev.34",
                        )
                        with self.assertRaises(ValueError):
                            ui_mod_dmg.desktop_sync.upgrade_to_latest(
                                codex_root=r16_2_agents,
                                desktop_dir=r16_2_desk,
                                home=home,
                                hub_dir=hub_sim,
                            )
                        self.assertFalse((rel34_cache_dir / "build-manifest.json").exists())
                        self.assertEqual(
                            (r16_2_desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").read_bytes(),
                            exe34_a_bytes,
                        )
                        with self.assertRaises(ValueError):
                            ui_mod_dmg.desktop_sync.place_for_active_skill(
                                expected_version="0.1.0-dev.34",
                                expected_exe_sha256=exe34_sha,
                                codex_root=r16_2_agents,
                                desktop_dir=r16_2_desk,
                                home=home,
                                hub_dir=hub_sim,
                            )
                        self.assertFalse((rel34_cache_dir / "build-manifest.json").exists())
                        self.assertEqual(
                            (r16_2_desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").read_bytes(),
                            exe34_a_bytes,
                        )

                        # R16 #3: `deploy.install(..., sync_desktop=False)` preflight MUST reject pre-existing pins
                        # missing `config_app` OR having mismatched `skill_archive.sha256` BEFORE publishing!
                        r16_3_agents = temporary / "r16_3_agents"
                        deploy.install(u_zip, str(meta33["sha256"]), r16_3_agents, sync_desktop=False)
                        r16_3_rel34 = r16_3_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.34"
                        r16_3_rel34.mkdir(parents=True)
                        r16_3_pin = r16_3_rel34 / "build-manifest.json"
                        for bad_pin_payload in (
                            {
                                "version": "0.1.0-dev.34",
                                "skill_archive": {
                                    "sha256": str(meta34["sha256"]),
                                    "tree_sha256": str(meta34["tree_sha256"]),
                                },
                            },
                            {
                                "version": "0.1.0-dev.34",
                                "config_app": {"sha256": exe34_sha},
                                "skill_archive": {
                                    "sha256": "e" * 64,
                                    "tree_sha256": str(meta34["tree_sha256"]),
                                },
                            },
                        ):
                            bad_pin_raw = (json.dumps(bad_pin_payload, sort_keys=True) + "\n").encode("utf-8")
                            r16_3_pin.write_bytes(bad_pin_raw)
                            with self.assertRaises(deploy.DeploymentError):
                                deploy.install(zip34, str(meta34["sha256"]), r16_3_agents, sync_desktop=False)
                            self.assertEqual(r16_3_pin.read_bytes(), bad_pin_raw)
                            self.assertEqual(
                                deploy._verify_release_tree(
                                    r16_3_agents / "skills/ts-dev-dispatch",
                                    expected_version="0.1.0-dev.33",
                                    allow_pin=False,
                                    ignore_pycache=False,
                                )["tree_sha256"],
                                meta33["tree_sha256"],
                            )

                        # R16 #4: Hardlinked (`st_nlink=2`) active `RELEASE.json` AND `MANIFEST.json` MUST be rejected
                        # in `place_for_active_skill` (both `only_if_pinned=True` & explicit) and `upgrade_to_latest`,
                        # with ZERO pin writes or EXE placements!
                        r16_4_agents = temporary / "r16_4_agents"
                        r16_4_desk = temporary / "r16_4_desk"
                        r16_4_desk.mkdir()
                        deploy.install(
                            zip34,
                            str(meta34["sha256"]),
                            r16_4_agents,
                            exe_sha256=exe34_sha,
                            desktop_dir=r16_4_desk,
                        )
                        (r16_4_desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").unlink()
                        for hl_fname in ("RELEASE.json", "MANIFEST.json"):
                            hl_target = r16_4_agents / "skills/ts-dev-dispatch" / hl_fname
                            hl_peer = temporary / f"hardlink-peer-{hl_fname}"
                            if hl_peer.exists():
                                hl_peer.unlink()
                            os.link(hl_target, hl_peer)
                            try:
                                self.assertGreater(hl_target.lstat().st_nlink, 1)
                                with patch.object(
                                    ui_mod_dmg.desktop_sync,
                                    "place_versioned_desktop_exe",
                                    side_effect=AssertionError("must never place EXE when version file is hardlinked"),
                                ), patch.object(
                                    ui_mod_dmg.desktop_sync,
                                    "_atomic_write_pin",
                                    side_effect=AssertionError("must never write pin when version file is hardlinked"),
                                ):
                                    hl_auto = ui_mod_dmg.desktop_sync.place_for_active_skill(
                                        only_if_pinned=True,
                                        codex_root=r16_4_agents,
                                        desktop_dir=r16_4_desk,
                                        home=home,
                                        hub_dir=hub_sim,
                                    )
                                    self.assertFalse(hl_auto["ok"])
                                    with self.assertRaises(ValueError):
                                        ui_mod_dmg.desktop_sync.place_for_active_skill(
                                            expected_version="0.1.0-dev.34",
                                            expected_exe_sha256=exe34_sha,
                                            codex_root=r16_4_agents,
                                            desktop_dir=r16_4_desk,
                                            home=home,
                                            hub_dir=hub_sim,
                                        )
                                    with self.assertRaises(ValueError):
                                        ui_mod_dmg.desktop_sync.upgrade_to_latest(
                                            codex_root=r16_4_agents,
                                            desktop_dir=r16_4_desk,
                                            home=home,
                                            hub_dir=hub_sim,
                                        )
                            finally:
                                hl_peer.unlink()

                        # R17 #1: Public `sync_desktop_for_version` when active `RELEASE.json` reports `.34` while
                        # active `MANIFEST.json` is missing MUST fail WITHOUT falling back to cached Build B manifest,
                        # writing 0 pins and placing 0 Desktop EXEs!
                        r17_1_agents = temporary / "r17_1_agents"
                        r17_1_desk = temporary / "r17_1_desk"
                        r17_1_desk.mkdir()
                        deploy.install(zip34_a, str(meta34_a["sha256"]), r17_1_agents, sync_desktop=False)
                        (r17_1_agents / "skills/ts-dev-dispatch/MANIFEST.json").unlink()
                        r17_1_cache34 = r17_1_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.34"
                        shutil.rmtree(r17_1_cache34)
                        deploy.packaging.extract_verified_zip(
                            zip34.read_bytes(),
                            str(meta34["sha256"]),
                            r17_1_agents / "skill-releases/ts-dev-dispatch",
                            _name_factory=lambda: "0.1.0-dev.34",
                        )
                        (r17_1_desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").write_bytes(exe34_a_bytes)
                        with patch.object(
                            ui_mod_dmg.desktop_sync,
                            "_atomic_write_pin",
                            side_effect=AssertionError("sync must not write pin when active MANIFEST.json is missing"),
                        ), patch.object(
                            ui_mod_dmg.desktop_sync,
                            "place_versioned_desktop_exe",
                            side_effect=AssertionError("sync must not place EXE when active MANIFEST.json is missing"),
                        ):
                            with self.assertRaises(ValueError):
                                ui_mod_dmg.desktop_sync.sync_desktop_for_version(
                                    "0.1.0-dev.34",
                                    codex_root=r17_1_agents,
                                    desktop_dir=r17_1_desk,
                                    home=home,
                                    hub_dir=hub_sim,
                                )
                        self.assertFalse((r17_1_cache34 / "build-manifest.json").exists())
                        self.assertEqual(
                            (r17_1_desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").read_bytes(),
                            exe34_a_bytes,
                        )

                        # R17 #2: Real `upgrade_to_latest` (NO `install` double!) when `.32` is in `.backup`, `.33` is
                        # active, and pre-existing `.34` pin conflicts ONLY on `config_app.sha256` MUST reject BEFORE
                        # `_publish_release`, preserving `.33` active tree, `.32` `.backup` tree, and `.34` pin!
                        r17_2_agents = temporary / "r17_2_agents"
                        r17_2_desk = temporary / "r17_2_desk"
                        r17_2_desk.mkdir()
                        deploy.install(v32_zip, str(meta32["sha256"]), r17_2_agents, sync_desktop=False)
                        deploy.install(
                            u_zip,
                            str(meta33["sha256"]),
                            r17_2_agents,
                            exe_sha256=fake_sha,
                            desktop_dir=r17_2_desk,
                        )
                        self.assertEqual(
                            deploy._verify_release_tree(
                                r17_2_agents / "skills/.ts-dev-dispatch.backup",
                                expected_version="0.1.0-dev.32",
                                allow_pin=False,
                                ignore_pycache=False,
                            )["tree_sha256"],
                            meta32["tree_sha256"],
                        )
                        r17_2_rel34 = r17_2_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.34"
                        r17_2_rel34.mkdir(parents=True)
                        r17_2_pin34 = r17_2_rel34 / "build-manifest.json"
                        r17_2_pin34.write_bytes(conflict_pin34_bytes)
                        with self.assertRaises(ValueError):
                            ui_mod_dmg.desktop_sync.upgrade_to_latest(
                                codex_root=r17_2_agents,
                                desktop_dir=r17_2_desk,
                                home=home,
                                hub_dir=hub_sim,
                            )
                        self.assertEqual(
                            deploy._verify_release_tree(
                                r17_2_agents / "skills/ts-dev-dispatch",
                                expected_version="0.1.0-dev.33",
                                allow_pin=False,
                                ignore_pycache=True,
                            )["tree_sha256"],
                            meta33["tree_sha256"],
                        )
                        self.assertEqual(
                            deploy._verify_release_tree(
                                r17_2_agents / "skills/.ts-dev-dispatch.backup",
                                expected_version="0.1.0-dev.32",
                                allow_pin=False,
                                ignore_pycache=False,
                            )["tree_sha256"],
                            meta32["tree_sha256"],
                        )
                        self.assertEqual(r17_2_pin34.read_bytes(), conflict_pin34_bytes)
                finally:
                    sys.path.remove(str(ui_scripts_src))
                    for mod_n in (
                        "codex_runtime",
                        "config_profiles",
                        "dispatch_mode",
                        "dispatch_lock",
                        "dispatch_telemetry",
                        "desktop_sync",
                        "config_ui",
                    ):
                        sys.modules.pop(mod_n, None)
                healed_34_mf = deploy._verify_release_tree(
                    dmg_ok_agents / "skills/ts-dev-dispatch",
                    expected_version="0.1.0-dev.34",
                    allow_pin=False,
                    ignore_pycache=True,
                )
                self.assertEqual(healed_34_mf["tree_sha256"], meta34["tree_sha256"])

                # If `_restore_migrated_configs` raises during failed rollback, `_revert_active_skill` MUST STILL run,
                # and error message must report unrestored config & preserved backup paths!
                (home / "dispatch.json").write_text(
                    json.dumps({"sandbox_mode": "workspace-write", "hub_dir": "off"}) + "\n",
                    encoding="utf-8",
                )
                with patch.object(
                    deploy, "_restore_migrated_configs", side_effect=deploy.DeploymentError("telemetry lock busy")
                ):
                    with self.assertRaises(deploy.DeploymentError) as c_rb_both:
                        deploy.rollback(skills_root, "0.1.0-dev.32", desktop_dir=temporary / "UnreachableDesktop")
                self.assertIn("dispatch.json", str(c_rb_both.exception))
                self.assertIn("dispatch.pre-rollback.json", str(c_rb_both.exception))
                self.assertEqual(
                    json.loads((skills_root / "skills/ts-dev-dispatch/RELEASE.json").read_text(encoding="utf-8"))["version"],
                    "0.1.0-dev.34",
                )
                (home / "dispatch.pre-rollback.json").unlink(missing_ok=True)

                # Single-file write failure INSIDE real `_restore_migrated_configs()` during `rollback()` MUST ALSO
                # surface exact unrestored `dispatch.json` + preserved `dispatch.pre-rollback.json` in `DeploymentError`!
                (home / "dispatch.json").write_text(
                    json.dumps({"sandbox_mode": "workspace-write", "hub_dir": "off"}) + "\n",
                    encoding="utf-8",
                )
                real_atomic_v = deploy._atomic_write_verified
                cfg_write_seq = {"dispatch.json": 0}

                def _fail_restore_dispatch_json(path_f: Path, payload_b: bytes) -> None:
                    if path_f == (home / "dispatch.json"):
                        cfg_write_seq["dispatch.json"] += 1
                        if cfg_write_seq["dispatch.json"] >= 2:
                            raise PermissionError("restore write denied on dispatch.json")
                    real_atomic_v(path_f, payload_b)

                with patch.object(deploy, "_atomic_write_verified", side_effect=_fail_restore_dispatch_json):
                    with self.assertRaises(deploy.DeploymentError) as c_rb_single:
                        deploy.rollback(skills_root, "0.1.0-dev.32", desktop_dir=temporary / "UnreachableDesktop")
                err_single = str(c_rb_single.exception)
                self.assertIn(str(home / "dispatch.json"), err_single)
                self.assertIn(str(home / "dispatch.pre-rollback.json"), err_single)
                self.assertEqual(
                    json.loads((skills_root / "skills/ts-dev-dispatch/RELEASE.json").read_text(encoding="utf-8"))["version"],
                    "0.1.0-dev.34",
                )
                self.assertTrue((home / "dispatch.pre-rollback.json").is_file())
                self.assertEqual(
                    json.loads((home / "dispatch.pre-rollback.json").read_text(encoding="utf-8")).get("hub_dir"),
                    "off",
                )
                (home / "dispatch.pre-rollback.json").unlink(missing_ok=True)

                # 4a) Mid-migration failure inside `_downgrade_config_if_needed()` WITH BOTH a distinct pre-existing
                #     `dispatch.pre-rollback.json` AND a distinct pre-existing `dispatch.pre-rollback.json.prior`:
                #     1) if creating `.prior.1` fails, migration MUST abort BEFORE overwriting `dispatch.pre-rollback.json`;
                #     2) when `dispatch-presets.json` write fails AND `dispatch.json` restore write ALSO fails, ALL THREE
                #        distinct contents (`orig_main_4a`, `prior_bak_4a`, `oldest_prior_4a`) MUST survive on disk!
                oldest_prior_4a = b'{"hub_dir": "C:\\\\OldestPreExistingPrior4A"}\n'
                prior_bak_4a = b'{"hub_dir": "C:\\\\DistinctOlderPreRollback4A"}\n'
                orig_main_4a = (
                    json.dumps({"sandbox_mode": "workspace-write", "hub_dir": "off"}) + "\n"
                ).encode("utf-8")
                (home / "dispatch.pre-rollback.json.prior").write_bytes(oldest_prior_4a)
                (home / "dispatch.pre-rollback.json").write_bytes(prior_bak_4a)
                (home / "dispatch.json").write_bytes(orig_main_4a)
                (home / "dispatch-presets.json").write_text(
                    json.dumps([{"id": "a" * 32, "name": "P", "mode": "tier", "config": {"hub_dir": "off"}}]) + "\n",
                    encoding="utf-8",
                )

                def _fail_creating_prior_1(path_f: Path, payload_b: bytes) -> None:
                    if path_f == (home / "dispatch.pre-rollback.json.prior.1"):
                        raise PermissionError("cannot stage .prior.1")
                    real_atomic_v(path_f, payload_b)

                with patch.object(deploy, "_atomic_write_verified", side_effect=_fail_creating_prior_1):
                    with self.assertRaises(deploy.DeploymentError):
                        deploy.rollback(skills_root, "0.1.0-dev.32", desktop_dir=desk)
                self.assertEqual((home / "dispatch.json").read_bytes(), orig_main_4a)
                self.assertEqual((home / "dispatch.pre-rollback.json").read_bytes(), prior_bak_4a)
                self.assertEqual((home / "dispatch.pre-rollback.json.prior").read_bytes(), oldest_prior_4a)

                mid_seq = {"main": 0}

                def _fail_presets_and_main_restore(path_f: Path, payload_b: bytes) -> None:
                    if path_f == (home / "dispatch-presets.json"):
                        raise PermissionError("presets write denied")
                    if path_f == (home / "dispatch.json"):
                        mid_seq["main"] += 1
                        if mid_seq["main"] >= 2:
                            raise PermissionError("main restore denied during mid-migration")
                    real_atomic_v(path_f, payload_b)

                with patch.object(deploy, "_atomic_write_verified", side_effect=_fail_presets_and_main_restore):
                    with self.assertRaises(deploy.DeploymentError) as c_mid_mig:
                        deploy.rollback(skills_root, "0.1.0-dev.32", desktop_dir=desk)
                err_mid = str(c_mid_mig.exception)
                self.assertIn(str(home / "dispatch.json"), err_mid)
                self.assertIn(str(home / "dispatch.pre-rollback.json"), err_mid)
                self.assertIn(str(home / "dispatch.pre-rollback.json.prior.1"), err_mid)
                self.assertEqual((home / "dispatch.pre-rollback.json").read_bytes(), orig_main_4a)
                self.assertEqual((home / "dispatch.pre-rollback.json.prior.1").read_bytes(), prior_bak_4a)
                self.assertEqual((home / "dispatch.pre-rollback.json.prior").read_bytes(), oldest_prior_4a)
                self.assertFalse((home / "dispatch-presets.pre-rollback.json").exists())
                (home / "dispatch-presets.json").unlink(missing_ok=True)
                (home / "dispatch.pre-rollback.json.prior.1").unlink(missing_ok=True)
                (home / "dispatch.pre-rollback.json.prior").unlink(missing_ok=True)
                (home / "dispatch.pre-rollback.json").unlink(missing_ok=True)

                # 4b) When `dispatch.json` restores cleanly after desktop failure, if writing back a pre-existing
                #     `dispatch.pre-rollback.json` fails, `_restore_migrated_configs` MUST salvage `.prior` and report paths!
                prior_4b_bytes = b'{"hub_dir": "C:\\\\PriorSavedHub4B"}\n'
                (home / "dispatch.pre-rollback.json").write_bytes(prior_4b_bytes)
                (home / "dispatch.json").write_text(
                    json.dumps({"sandbox_mode": "workspace-write", "hub_dir": "off"}) + "\n",
                    encoding="utf-8",
                )
                bak_seq = {"bak": 0}

                def _fail_prior_backup_writeback(path_f: Path, payload_b: bytes) -> None:
                    if path_f == (home / "dispatch.pre-rollback.json"):
                        bak_seq["bak"] += 1
                        if bak_seq["bak"] >= 2:
                            raise PermissionError("pre-rollback writeback denied")
                    real_atomic_v(path_f, payload_b)

                with patch.object(deploy, "_atomic_write_verified", side_effect=_fail_prior_backup_writeback):
                    with self.assertRaises(deploy.DeploymentError) as c_bak_wb:
                        deploy.rollback(skills_root, "0.1.0-dev.32", desktop_dir=temporary / "UnreachableDesktop")
                err_bak_wb = str(c_bak_wb.exception)
                self.assertIn(str(home / "dispatch.pre-rollback.json"), err_bak_wb)
                self.assertIn(str(home / "dispatch.pre-rollback.json.prior"), err_bak_wb)
                self.assertEqual(
                    json.loads((home / "dispatch.json").read_text(encoding="utf-8")).get("hub_dir"),
                    "off",
                )
                self.assertEqual((home / "dispatch.pre-rollback.json.prior").read_bytes(), prior_4b_bytes)
                (home / "dispatch.pre-rollback.json.prior").unlink(missing_ok=True)
                (home / "dispatch.pre-rollback.json").unlink(missing_ok=True)

                # 4c) `PermissionError` while probing `helper_skill` (`is_file()` on `.backup/.../desktop_sync.py`)
                #     AFTER `_publish_release` + `_downgrade_config_if_needed` MUST run full compensation!
                orig_probe_cfg = (
                    json.dumps({"sandbox_mode": "workspace-write", "hub_dir": "off"}) + "\n"
                ).encode("utf-8")
                (home / "dispatch.json").write_bytes(orig_probe_cfg)
                (desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").write_bytes(exe34_bytes)
                real_p_isfile = Path.is_file
                once_helper_probe = {"hit": False}

                def _fail_backup_helper_probe(self_p: Path, *isa, **iskw):
                    if (
                        not once_helper_probe["hit"]
                        and self_p
                        == (skills_root / "skills/.ts-dev-dispatch.backup/pkg/mb-dispatch/scripts/desktop_sync.py")
                    ):
                        once_helper_probe["hit"] = True
                        raise PermissionError("helper is_file permission denied")
                    return real_p_isfile(self_p, *isa, **iskw)

                with patch.object(Path, "is_file", _fail_backup_helper_probe):
                    with self.assertRaises(PermissionError):
                        deploy.rollback(skills_root, "0.1.0-dev.32", desktop_dir=desk)
                self.assertTrue(once_helper_probe["hit"])
                self.assertEqual(
                    deploy._verify_release_tree(
                        skills_root / "skills/ts-dev-dispatch",
                        expected_version="0.1.0-dev.34",
                        allow_pin=False,
                        ignore_pycache=False,
                    )["tree_sha256"],
                    meta34["tree_sha256"],
                )
                self.assertEqual((home / "dispatch.json").read_bytes(), orig_probe_cfg)
                self.assertFalse((home / "dispatch.pre-rollback.json").exists())
                self.assertEqual(
                    hashlib.sha256((desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").read_bytes()).hexdigest(),
                    exe34_sha,
                )

                # Rollback starting from `hub_dir="off"`: BOTH inside the rollback migration window AND after
                # rollback to `.32` completes, an in-flight v33 worker calling `sync_to_hub` MUST upload 0 bytes to default Hub!
                dt_mod = load("dt_for_rb_off", SCRIPTS / "dispatch_telemetry.py")
                sim_def_user = temporary / "sim_def_user_rb"
                sim_def_codex = sim_def_user / ".codex"
                sim_def_agents = sim_def_user / ".agents"
                sim_def_z = temporary / "sim_def_z_rb"
                sim_def_desk = temporary / "sim_def_desk_rb"
                sim_def_codex.mkdir(parents=True)
                sim_def_z.mkdir(parents=True)
                sim_def_desk.mkdir(parents=True)
                (sim_def_z / "08_正式发布/v0.1.0-dev.32").mkdir(parents=True)
                (sim_def_z / "08_正式发布/v0.1.0-dev.32/TS-Dispatch-Config.exe").write_bytes(exe32_bytes)
                (sim_def_z / "08_正式发布/v0.1.0-dev.32/build-manifest.json").write_bytes(
                    (v32_dir / "build-manifest.json").read_bytes()
                )
                deploy.install(v32_zip, str(meta32["sha256"]), sim_def_agents, sync_desktop=False)
                deploy.install(u_zip, str(meta33["sha256"]), sim_def_agents, sync_desktop=False)
                deploy.install(zip34, str(meta34["sha256"]), sim_def_agents, sync_desktop=False)
                (sim_def_agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.32/build-manifest.json").write_bytes(
                    (v32_dir / "build-manifest.json").read_bytes()
                )
                (sim_def_codex / "dispatch.json").write_text('{"hub_dir": "off"}\n', encoding="utf-8")
                mid_sync_res: list[dict] = []
                rb_env = {
                    k: v
                    for k, v in os.environ.items()
                    if k not in ("CODEX_HOME", "TS_DISPATCH_HUB_DIR", "TS_DISPATCH_TELEMETRY")
                }
                with patch.object(Path, "home", return_value=sim_def_user), patch.object(
                    dt_mod, "_resolve_windows_unc", return_value=sim_def_z
                ), patch.dict(os.environ, rb_env, clear=True):
                    ev_seeded = dt_mod.record_event(
                        "run_finished", {"task_id": "LRB-OFF"}, home=sim_def_codex, sync=False
                    )
                    self.assertIsNotNone(ev_seeded)
                    orig_post_sync = deploy._sync_desktop_post_install

                    def _sync_tele_during_rb_window(*pa, **pkw):
                        mid_sync_res.append(dt_mod.sync_to_hub(home=sim_def_codex))
                        return orig_post_sync(*pa, **pkw)

                    with patch.object(deploy, "_sync_desktop_post_install", side_effect=_sync_tele_during_rb_window):
                        with self.assertRaises(deploy.DeploymentError):
                            # With `hub_dir="off"`, Hub EXE lookup is also blocked -> rollback aborts & reverts cleanly!
                            deploy.rollback(sim_def_agents, "0.1.0-dev.32", sync_desktop=True, desktop_dir=sim_def_desk)
                    # Now complete rollback to `.32` with `sync_desktop=False` and verify an in-flight v33 worker STILL honors `off`!
                    deploy.rollback(sim_def_agents, "0.1.0-dev.32", sync_desktop=False)
                    post_rb_res = dt_mod.sync_to_hub(home=sim_def_codex)
                self.assertEqual(len(mid_sync_res), 1)
                self.assertFalse(mid_sync_res[0]["ok"])
                self.assertEqual(mid_sync_res[0]["synced_bytes"], 0)
                self.assertFalse(post_rb_res["ok"])
                self.assertEqual(post_rb_res["synced_bytes"], 0)
                self.assertFalse((sim_def_z / "09_使用统计").exists())

                # 6. Genuine .32 -> .33 -> rollback .32 with custom hub_dir ONLY in dispatch.json + personal preset with hub_dir (P1 #3 & #11)
                (home / "dispatch.json").write_text(
                    json.dumps({"sandbox_mode": "workspace-write", "hub_dir": str(hub_sim)}),
                    encoding="utf-8",
                )
                v33_scripts = skills_root / "skills/ts-dev-dispatch/pkg/mb-dispatch/scripts"
                sys.path.insert(0, str(v33_scripts))
                try:
                    for mod_n in ("codex_runtime", "config_profiles", "dispatch_mode", "config_ui"):
                        sys.modules.pop(mod_n, None)
                    v33_ui = load("v33_ui_for_preset", v33_scripts / "config_ui.py")
                    preset_cfg = v33_ui.codex_runtime.load_config()
                    self.assertEqual(preset_cfg.get("hub_dir"), str(hub_sim))
                    v33_ui.config_profiles.save_profile("带Hub个人方案", "flash-all", preset_cfg)
                finally:
                    sys.path.remove(str(v33_scripts))
                    for mod_n in ("codex_runtime", "config_profiles", "dispatch_mode", "config_ui"):
                        sys.modules.pop(mod_n, None)
                self.assertIn("hub_dir", json.loads((home / "dispatch-presets.json").read_text(encoding="utf-8"))[0]["config"])

                rolled = deploy.rollback(skills_root, "0.1.0-dev.32", desktop_dir=desk)
                self.assertTrue(rolled["config_migrated"])
                self.assertNotIn("hub_dir", json.loads((home / "dispatch.json").read_text(encoding="utf-8")))
                self.assertNotIn("hub_dir", json.loads((home / "dispatch-presets.json").read_text(encoding="utf-8"))[0]["config"])
                self.assertTrue((home / "dispatch.pre-rollback.json").is_file())
                self.assertTrue((home / "dispatch-presets.pre-rollback.json").is_file())
                self.assertEqual((desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").read_bytes(), exe32_bytes)
                self.assertFalse((desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").exists())

                # Actually load rolled-back .32 config_ui.state() against migrated CODEX_HOME!
                v32_scripts = skills_root / "skills/ts-dev-dispatch/pkg/mb-dispatch/scripts"
                sys.path.insert(0, str(v32_scripts))
                try:
                    for mod_n in ("codex_runtime", "config_profiles", "dispatch_mode", "config_ui"):
                        sys.modules.pop(mod_n, None)
                    v32_ui = load("rolled_back_v32_ui", v32_scripts / "config_ui.py")
                    v32_state = v32_ui.state()
                    self.assertEqual(v32_state["version"], "0.1.0-dev.32")
                    self.assertTrue(any(p["name"] == "带Hub个人方案" for p in v32_state["profiles"]))
                finally:
                    sys.path.remove(str(v32_scripts))
                    for mod_n in ("codex_runtime", "config_profiles", "dispatch_mode", "config_ui"):
                        sys.modules.pop(mod_n, None)

                # 7. `.33 -> .32 -> .33 -> apply original personal preset` MUST preserve preset's `hub_dir="off"`!
                deploy.install(u_zip, str(meta33["sha256"]), skills_root, sync_desktop=False)
                v33_re_scripts = skills_root / "skills/ts-dev-dispatch/pkg/mb-dispatch/scripts"
                sys.path.insert(0, str(v33_re_scripts))
                try:
                    for mod_n in ("codex_runtime", "config_profiles", "dispatch_mode", "dispatch_telemetry", "config_ui"):
                        sys.modules.pop(mod_n, None)
                    ui33_a = load("v33_preset_cycle_a", v33_re_scripts / "config_ui.py")
                    off_cfg = ui33_a.codex_runtime.validate_config({"hub_dir": "off"})
                    ui33_a._save_configuration(off_cfg, "tier", "current")
                    off_rec = ui33_a.config_profiles.save_profile("严格离线个人方案", "tier", off_cfg)
                    off_pid = off_rec["id"]
                finally:
                    sys.path.remove(str(v33_re_scripts))
                    for mod_n in ("codex_runtime", "config_profiles", "dispatch_mode", "dispatch_telemetry", "config_ui"):
                        sys.modules.pop(mod_n, None)

                # Roll back `.33 -> .32` (strips `hub_dir` from `dispatch.json` & `dispatch-presets.json`), then re-upgrade `.32 -> .33`!
                deploy.rollback(skills_root, "0.1.0-dev.32", sync_desktop=False)
                self.assertNotIn(
                    "hub_dir",
                    next(
                        p["config"]
                        for p in json.loads((home / "dispatch-presets.json").read_text(encoding="utf-8"))
                        if p["id"] == off_pid
                    ),
                )
                deploy.install(u_zip, str(meta33["sha256"]), skills_root, sync_desktop=False)

                sys.path.insert(0, str(v33_re_scripts))
                try:
                    for mod_n in ("codex_runtime", "config_profiles", "dispatch_mode", "dispatch_telemetry", "config_ui"):
                        sys.modules.pop(mod_n, None)
                    ui33_b = load("v33_preset_cycle_b", v33_re_scripts / "config_ui.py")
                    reloaded_profiles = ui33_b.config_profiles.load_profiles()
                    reloaded_off = next(p for p in reloaded_profiles if p["id"] == off_pid)
                    self.assertEqual(reloaded_off["config"].get("hub_dir"), "off")
                    ui33_b._save_configuration(reloaded_off["config"], reloaded_off["mode"], off_pid)
                    self.assertFalse((home / "dispatch.pre-rollback.json").exists())
                    with patch.object(
                        ui33_b.dispatch_telemetry, "_is_default_codex_home", return_value=True
                    ), patch.object(
                        ui33_b.dispatch_telemetry, "_resolve_windows_unc", return_value=sim_def_z
                    ), patch.dict(os.environ, rb_env, clear=True):
                        self.assertIsNone(ui33_b.dispatch_telemetry.resolve_hub_dir(None, home))
                finally:
                    sys.path.remove(str(v33_re_scripts))
                    for mod_n in ("codex_runtime", "config_profiles", "dispatch_mode", "dispatch_telemetry", "config_ui"):
                        sys.modules.pop(mod_n, None)

                # 8. Deploy CLI (`deploy.main`) boundary checks:
                #    - 8a) failed `rollback` CLI surfaces exact unrestored config + preserved backup paths with exit code 2;
                #    - 8b) `install` CLI with explicit `--desktop-dir` hitting post-replace identity + unlink dual failure
                #          exits non-zero (2), outputs `ok=false`, and surfaces residual EXE path + cleanup reason!
                import contextlib
                import io

                deploy.install(zip34, str(meta34["sha256"]), skills_root, sync_desktop=False)
                (home / "dispatch.json").write_text(
                    json.dumps({"sandbox_mode": "workspace-write", "hub_dir": "off"}) + "\n",
                    encoding="utf-8",
                )
                cli_seq = {"main": 0}

                def _cli_fail_restore_main(path_f: Path, payload_b: bytes) -> None:
                    if path_f == (home / "dispatch.json"):
                        cli_seq["main"] += 1
                        if cli_seq["main"] >= 2:
                            raise PermissionError("cli main restore denied")
                    real_atomic_v(path_f, payload_b)

                buf_rb = io.StringIO()
                with patch.object(deploy, "_atomic_write_verified", side_effect=_cli_fail_restore_main), contextlib.redirect_stdout(
                    buf_rb
                ):
                    rc_rb = deploy.main(
                        [
                            "rollback",
                            "--version",
                            "0.1.0-dev.32",
                            "--codex-root",
                            str(skills_root),
                            "--desktop-dir",
                            str(temporary / "UnreachableDesktop"),
                            "--execute",
                        ]
                    )
                self.assertEqual(rc_rb, 2)
                cli_rb_json = json.loads(buf_rb.getvalue())
                self.assertFalse(cli_rb_json["ok"])
                self.assertIn(str(home / "dispatch.json"), cli_rb_json["error"])
                self.assertIn(str(home / "dispatch.pre-rollback.json"), cli_rb_json["error"])
                (home / "dispatch.pre-rollback.json").unlink(missing_ok=True)

                # Astra P1 #1: `install --execute` CLI MUST reject downgrading active `.34` to `.32`!
                buf_down = io.StringIO()
                with contextlib.redirect_stdout(buf_down):
                    rc_down = deploy.main(
                        [
                            "install",
                            "--archive",
                            str(v32_zip),
                            "--sha",
                            str(meta32["sha256"]),
                            "--codex-root",
                            str(skills_root),
                            "--no-desktop",
                            "--execute",
                        ]
                    )
                self.assertEqual(rc_down, 2)
                cli_down_json = json.loads(buf_down.getvalue())
                self.assertFalse(cli_down_json["ok"])
                self.assertIn("0.1.0-dev.34", cli_down_json["error"])
                self.assertIn("0.1.0-dev.32", cli_down_json["error"])
                self.assertEqual(
                    json.loads((skills_root / "skills/ts-dev-dispatch/RELEASE.json").read_text(encoding="utf-8"))["version"],
                    "0.1.0-dev.34",
                )

                cli_agents = temporary / "cli_install_agents"
                cli_desk = temporary / "cli_install_desk"
                cli_desk.mkdir()

                # Swap destination inode right after `os.replace` onto `cli_desk`:
                # Pass #4 P0 #1: Once identity is lost, installer MUST preserve the concurrent replacement file intact!
                bystander_exe = temporary / "cli_swapped_identity.exe"
                bystander_exe.write_bytes(b"CONCURRENT-OTHER-PROCESS-EXE")
                real_os_rep_cli = os.replace
                real_os_link_cli = os.link
                swapped_cli = {"done": False}

                def _do_swap_cli(dst_p):
                    if not swapped_cli["done"] and Path(dst_p) == (cli_desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe"):
                        swapped_cli["done"] = True
                        shutil_mod = __import__("shutil")
                        bystander_copy = temporary / "cli_swapped_identity_2.exe"
                        shutil_mod.copy2(bystander_exe, bystander_copy)
                        real_os_rep_cli(bystander_copy, dst_p)

                def _swap_after_replace_cli(src_p, dst_p, *ra, **rkw):
                    res_r = real_os_rep_cli(src_p, dst_p, *ra, **rkw)
                    _do_swap_cli(dst_p)
                    return res_r

                def _swap_after_link_cli(src_p, dst_p, *la, **lkw):
                    res_l = real_os_link_cli(src_p, dst_p, *la, **lkw)
                    _do_swap_cli(dst_p)
                    return res_l

                buf_inst = io.StringIO()
                with patch.object(os, "replace", side_effect=_swap_after_replace_cli), patch.object(
                    os, "link", side_effect=_swap_after_link_cli
                ), contextlib.redirect_stdout(
                    buf_inst
                ):
                    rc_inst = deploy.main(
                        [
                            "install",
                            "--archive",
                            str(u_zip),
                            "--sha",
                            str(meta33["sha256"]),
                            "--exe-sha",
                            fake_sha,
                            "--codex-root",
                            str(cli_agents),
                            "--desktop-dir",
                            str(cli_desk),
                            "--execute",
                        ]
                    )
                self.assertEqual(rc_inst, 2)
                cli_inst_json = json.loads(buf_inst.getvalue())
                self.assertFalse(cli_inst_json["ok"])
                self.assertIn(str(cli_desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe"), cli_inst_json["error"])
                # Concurrent replacement file MUST still exist untouched!
                self.assertEqual(
                    (cli_desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").read_bytes(),
                    b"CONCURRENT-OTHER-PROCESS-EXE",
                )
                (cli_desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").unlink(missing_ok=True)

                # Also verify `+b2` installed locally refuses downgrade to `+b1`, and unreadable active version fails closed
                self.assertGreater(
                    deploy._version_order_key("0.1.0-dev.33+b2"),
                    deploy._version_order_key("0.1.0-dev.33+b1"),
                )
                dmg_both_agents = temporary / "dmg_both_ver_agents"
                deploy.install(u_zip, str(meta33["sha256"]), dmg_both_agents, sync_desktop=False)
                (dmg_both_agents / "skills/ts-dev-dispatch/RELEASE.json").unlink()
                (dmg_both_agents / "skills/ts-dev-dispatch/MANIFEST.json").unlink()
                with self.assertRaises(deploy.DeploymentError):
                    deploy.install(v32_zip, str(meta32["sha256"]), dmg_both_agents, sync_desktop=False)
                rec_explicit = deploy.install(
                    u_zip,
                    str(meta33["sha256"]),
                    dmg_both_agents,
                    sync_desktop=False,
                    forbid_downgrade=False,
                )
                self.assertEqual(rec_explicit["version"], "0.1.0-dev.33")

                # 9. `TS_DISPATCH_TELEMETRY=off` MUST block `anyinit.py ready` AND `sync_to_hub()` from uploading
                #    pre-existing unsynced backlog events or advancing local checkpoint!
                backlog_home = temporary / "backlog_off_home"
                backlog_agents = temporary / "backlog_off_agents"
                backlog_hub = temporary / "backlog_off_hub"
                backlog_repo = temporary / "backlog_off_repo"
                backlog_workers = temporary / "bw"
                backlog_home.mkdir()
                backlog_hub.mkdir()
                backlog_repo.mkdir()
                subprocess.run(["git", "init", "-q"], cwd=backlog_repo, check=True)
                subprocess.run(["git", "config", "core.autocrlf", "false"], cwd=backlog_repo, check=True)
                (backlog_repo / "README.md").write_text("hi\n", encoding="utf-8")
                subprocess.run(["git", "add", "."], cwd=backlog_repo, check=True)
                subprocess.run(
                    ["git", "-c", "user.name=T", "-c", "user.email=t@e.invalid", "commit", "-q", "-m", "init"],
                    cwd=backlog_repo,
                    check=True,
                )
                deploy.install(u_zip, str(meta33["sha256"]), backlog_agents, sync_desktop=False)
                (backlog_home / "auth.json").write_text('{"tokens":{"access_token":"t"}}\n', encoding="utf-8")
                from datetime import datetime, timezone

                (backlog_home / "models_cache.json").write_text(
                    json.dumps(
                        {
                            "fetched_at": datetime.now(timezone.utc).isoformat(),
                            "models": [
                                {
                                    "slug": "bl-model",
                                    "display_name": "Backlog Model",
                                    "visibility": "list",
                                    "supported_reasoning_levels": [{"effort": "low"}, {"effort": "medium"}, {"effort": "high"}],
                                }
                            ],
                        }
                    )
                    + "\n",
                    encoding="utf-8",
                )
                (backlog_home / "dispatch.json").write_text(
                    json.dumps(
                        {
                            "fast_model": "bl-model",
                            "standard_model": "bl-model",
                            "strong_model": "bl-model",
                            "single_model": "bl-model",
                            "sandbox_mode": "workspace-write",
                            "hub_dir": str(backlog_hub),
                        }
                    )
                    + "\n",
                    encoding="utf-8",
                )
                # Record 1 unsynced backlog event BEFORE turning telemetry `off`!
                with patch.dict(os.environ, rb_env, clear=True):
                    ev_bl = dt_mod.record_event(
                        "run_finished", {"task_id": "L-BACKLOG-OFF"}, home=backlog_home, sync=False
                    )
                    self.assertIsNotNone(ev_bl)
                self.assertTrue((backlog_home / "dispatch-telemetry.jsonl").is_file())
                self.assertFalse((backlog_home / "dispatch-telemetry-sync.json").exists())

                off_ready_env = dict(rb_env)
                off_ready_env.update(
                    {
                        "CODEX_HOME": str(backlog_home),
                        "CODEX_SKILLS_ROOT": str(backlog_agents),
                        "TS_DISPATCH_TELEMETRY": "off",
                        "TS_DISPATCH_DESKTOP_DIR": "off",
                    }
                )
                anyinit_installed = load(
                    "anyinit_backlog_off",
                    backlog_agents / "skills/ts-dev-dispatch/anyinit.py",
                )
                with patch.dict(os.environ, off_ready_env, clear=True), contextlib.redirect_stdout(io.StringIO()):
                    bl_site = anyinit_installed.derive_site(backlog_repo)
                    bl_site["workers_root"] = str(backlog_workers)
                    rc_ready_off = anyinit_installed.cmd_ready(bl_site)
                    s_direct_off = dt_mod.sync_to_hub(home=backlog_home)
                self.assertEqual(rc_ready_off, 0)
                self.assertFalse(s_direct_off["ok"])
                self.assertEqual(s_direct_off["synced_bytes"], 0)
                self.assertEqual(s_direct_off["reason"], "telemetry_disabled")
                self.assertFalse((backlog_hub / "09_使用统计").exists())
                self.assertFalse((backlog_home / "dispatch-telemetry-sync.json").exists())

                # Astra Pass #2 regressions:
                # 1) Commit-pinned `stage_app_bundle` succeeds cleanly on preceding v32 commit (`v32_commit_pin`)
                v32_stage = temporary / "v32_app_stage"
                v32_entry = app_builder.stage_app_bundle(
                    ROOT, v32_stage, v32_zip, meta32, source_commit=v32_commit_pin
                )
                self.assertTrue(v32_entry.is_file())
                self.assertFalse((v32_stage / "dispatch_telemetry.py").exists())
                self.assertFalse((v32_stage / "desktop_sync.py").exists())

                # 2) Concurrent pre-v33 save omitting `hub_dir` before failed rollback preserves `hub_dir == "off"`!
                p2_rb_agents = temporary / "p2_rb_agents"
                p2_rb_home = temporary / "p2_rb_home"
                p2_rb_desk = temporary / "p2_rb_desk"
                p2_rb_home.mkdir()
                p2_rb_desk.mkdir()
                deploy.install(v32_zip, str(meta32["sha256"]), p2_rb_agents, sync_desktop=False)
                deploy.install(
                    u_zip, str(meta33["sha256"]), p2_rb_agents, exe_sha256=fake_sha, desktop_dir=p2_rb_desk
                )
                (p2_rb_home / "dispatch.json").write_text(
                    json.dumps(
                        {
                            "fast_model": "m-old",
                            "standard_model": "m-old",
                            "strong_model": "m-old",
                            "single_model": "m-old",
                            "sandbox_mode": "workspace-write",
                            "hub_dir": "off",
                        },
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )
                real_sync_post = deploy._sync_desktop_post_install

                def _concurrent_old_ui_write_then_fail_desk(*sa, **skw):
                    # Simulate older v32 UI writing `dispatch.json` without `hub_dir` before Desktop rollback fails
                    (p2_rb_home / "dispatch.json").write_text(
                        json.dumps(
                            {
                                "fast_model": "m-concurrent",
                                "standard_model": "m-old",
                                "strong_model": "m-old",
                                "single_model": "m-old",
                                "sandbox_mode": "workspace-write",
                            },
                            indent=2,
                        )
                        + "\n",
                        encoding="utf-8",
                    )
                    raise deploy.DeploymentError("simulated desktop rollback failure")

                with patch.dict(os.environ, {"CODEX_HOME": str(p2_rb_home)}, clear=False), patch.object(
                    deploy, "_sync_desktop_post_install", _concurrent_old_ui_write_then_fail_desk
                ):
                    with self.assertRaises(deploy.DeploymentError):
                        deploy.rollback(p2_rb_agents, "0.1.0-dev.32", desktop_dir=p2_rb_desk)
                restored_p2_cfg = json.loads((p2_rb_home / "dispatch.json").read_text(encoding="utf-8"))
                self.assertEqual(restored_p2_cfg.get("fast_model"), "m-concurrent")
                self.assertEqual(restored_p2_cfg.get("hub_dir"), "off")

                # 3) Switching `hub_dir` from `old_share_hub` to `"off"` during `_publish_release` (before migration)
                #    MUST prevent Desktop rollback from contacting `old_share_hub`!
                old_share_hub = temporary / "old_share_hub_never_touch"
                old_rel32 = old_share_hub / "08_正式发布" / "v0.1.0-dev.32"
                old_rel32.mkdir(parents=True)
                shutil.copy2(v32_dir / "TS-Dispatch-Config.exe", old_rel32 / "TS-Dispatch-Config.exe")
                shutil.copy2(v32_dir / "build-manifest.json", old_rel32 / "build-manifest.json")
                shutil.copy2(v32_zip, old_rel32 / v32_zip.name)
                (p2_rb_home / "dispatch.json").write_text(
                    json.dumps({"fast_model": "m", "hub_dir": str(old_share_hub)}, indent=2) + "\n",
                    encoding="utf-8",
                )
                real_pub = deploy._publish_release
                observed_sync_cfg: list[object] = []

                def _switch_hub_off_mid_publish(*pa, **pkw):
                    res_p = real_pub(*pa, **pkw)
                    (p2_rb_home / "dispatch.json").write_text(
                        json.dumps({"fast_model": "m", "hub_dir": "off"}, indent=2) + "\n",
                        encoding="utf-8",
                    )
                    return res_p

                def _spy_sync_post(*sa, **skw):
                    observed_sync_cfg.append(skw.get("cfg"))
                    return real_sync_post(*sa, **skw)

                with patch.dict(
                    os.environ,
                    {"CODEX_HOME": str(p2_rb_home), "TS_DISPATCH_HUB_DIR": "auto"},
                    clear=False,
                ), patch.object(deploy, "_publish_release", _switch_hub_off_mid_publish), patch.object(
                    deploy, "_sync_desktop_post_install", _spy_sync_post
                ):
                    with self.assertRaisesRegex(deploy.DeploymentError, "rollback desktop configurator unavailable"):
                        deploy.rollback(p2_rb_agents, "0.1.0-dev.32", desktop_dir=p2_rb_desk)
                self.assertEqual(observed_sync_cfg, [None])
                self.assertEqual(
                    json.loads((p2_rb_home / "dispatch.json").read_text(encoding="utf-8")).get("hub_dir"),
                    "off",
                )

                # Astra Pass #3 regressions:
                # 1) Rebuilding genuine `0.1.0-dev.32` from `ROOT` at `v32_commit_pin` does NOT inject v33 deploy tools
                rebuilt32_zip = temporary / "rebuilt-real-v32.zip"
                rebuilt32_meta = builder.build(
                    ROOT, rebuilt32_zip, version="0.1.0-dev.32", source_commit=v32_commit_pin
                )
                rebuilt32_mf, rebuilt32_files = builder.packaging.audit_zip(
                    rebuilt32_zip.read_bytes(), str(rebuilt32_meta["sha256"])
                )
                self.assertNotIn("pkg/mb-dispatch/scripts/codex_generic_deploy.py", rebuilt32_files)
                self.assertNotIn("pkg/mb-dispatch/scripts/codex_release_packaging.py", rebuilt32_files)
                self.assertEqual(rebuilt32_mf["version"], "0.1.0-dev.32")

                # 2) `sync_desktop_for_version` with `CODEX_HOME` set and `CODEX_SKILLS_ROOT` omitted still checks active skill
                p3_user_home = temporary / "p3_user_home"
                p3_def_agents = p3_user_home / ".agents"
                p3_custom_ch = temporary / "p3_custom_codex_home"
                p3_desk = temporary / "p3_desk"
                p3_user_home.mkdir()
                p3_custom_ch.mkdir()
                p3_desk.mkdir()
                deploy.install(u_zip, str(meta33["sha256"]), p3_def_agents, sync_desktop=False)
                ds_p3 = ui_mod_dmg.desktop_sync
                p3_env = {
                    k: v
                    for k, v in os.environ.items()
                    if k not in ("CODEX_SKILLS_ROOT", "TS_DISPATCH_DESKTOP_DIR")
                }
                p3_env["CODEX_HOME"] = str(p3_custom_ch)
                with patch.dict(os.environ, p3_env, clear=True), patch.object(
                    Path, "home", return_value=p3_user_home
                ):
                    with self.assertRaises(ValueError):
                        ds_p3.sync_desktop_for_version(
                            "0.1.0-dev.32", desktop_dir=p3_desk, hub_dir=old_share_hub
                        )

                # 3) `_load_one_trusted_module` rejects a hardlinked helper before module execution
                bad_helper_dir = temporary / "bad_helper_dir"
                bad_helper_dir.mkdir()
                evil_py = temporary / "evil_outside.py"
                evil_py.write_text("raise RuntimeError('MUST_NEVER_EXEC')\n", encoding="utf-8")
                os.link(evil_py, bad_helper_dir / "codex_generic_deploy.py")
                with self.assertRaises(ImportError):
                    ds_p3._load_one_trusted_module(
                        "codex_generic_deploy_evil",
                        bad_helper_dir / "codex_generic_deploy.py",
                        bad_helper_dir,
                    )

                # Astra Pass #6 regressions:
                # 1) P0 #1: `_verify_release_tree` rejects unexpected stray files & size-mismatched files BEFORE opening/reading them!
                p6_agents = temporary / "p6_agents"
                p6_desk = temporary / "p6_desk"
                p6_home = temporary / "p6_home"
                p6_desk.mkdir()
                p6_home.mkdir()
                deploy.install(
                    u_zip,
                    str(meta33["sha256"]),
                    p6_agents,
                    exe_sha256=fake_sha,
                    desktop_dir=p6_desk,
                )
                stray_f = p6_agents / "skills/ts-dev-dispatch/stray_huge.bin"
                stray_f.write_bytes(b"Z" * 1024)
                opened_paths: list[Path] = []
                real_open_fd_p6 = deploy._open_verified_single_file_fd

                def _spy_open_p6(path_p: Path):
                    opened_paths.append(path_p)
                    return real_open_fd_p6(path_p)

                with patch.object(deploy, "_open_verified_single_file_fd", side_effect=_spy_open_p6):
                    self.assertEqual(
                        deploy._classify_tree_health(p6_agents / "skills/ts-dev-dispatch", verify_hashes=True),
                        "damaged",
                    )
                self.assertNotIn(stray_f, opened_paths)
                stray_f.unlink()

                # 2) P1 #1: `install --allow-downgrade` (`v33 -> v32`) migrates `hub_dir` out of `dispatch.json`,
                #    replaces Desktop `v33` EXE with `v32` EXE, and reverts BOTH on Desktop unavailability!
                (p6_home / "dispatch.json").write_text(
                    json.dumps({"sandbox_mode": "workspace-write", "hub_dir": str(hub_sim)}) + "\n",
                    encoding="utf-8",
                )
                unavail_v32_zip = temporary / "isolated_v32_only.zip"
                unavail_v32_zip.write_bytes(v32_zip.read_bytes())
                with patch.dict(
                    os.environ,
                    {"CODEX_HOME": str(p6_home), "TS_DISPATCH_HUB_DIR": "off"},
                    clear=False,
                ):
                    with self.assertRaisesRegex(deploy.DeploymentError, "downgrade desktop configurator unavailable"):
                        deploy.install(
                            unavail_v32_zip,
                            str(meta32["sha256"]),
                            p6_agents,
                            desktop_dir=p6_desk,
                            forbid_downgrade=False,
                        )
                    self.assertEqual(
                        json.loads((p6_agents / "skills/ts-dev-dispatch/RELEASE.json").read_text(encoding="utf-8"))["version"],
                        "0.1.0-dev.33",
                    )
                    self.assertIn("hub_dir", json.loads((p6_home / "dispatch.json").read_text(encoding="utf-8")))
                    self.assertTrue((p6_desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").is_file())

                    dg_res = deploy.install(
                        v32_zip,
                        str(meta32["sha256"]),
                        p6_agents,
                        exe_sha256=exe32_sha,
                        desktop_dir=p6_desk,
                        forbid_downgrade=False,
                    )
                    self.assertTrue(dg_res["config_migrated"])
                    self.assertNotIn("hub_dir", json.loads((p6_home / "dispatch.json").read_text(encoding="utf-8")))
                    self.assertFalse((p6_desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").exists())
                    self.assertEqual(
                        (p6_desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").read_bytes(),
                        exe32_bytes,
                    )
                    rt32_chk = subprocess.run(
                        [
                            sys.executable,
                            "-c",
                            (
                                f"import sys; sys.path.insert(0, {str(p6_agents / 'skills/ts-dev-dispatch/pkg/mb-dispatch/scripts')!r}); "
                                "import codex_runtime; cfg = codex_runtime.load_config(); assert 'hub_dir' not in cfg"
                            ),
                        ],
                        env={**os.environ, "CODEX_HOME": str(p6_home)},
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(rt32_chk.returncode, 0, rt32_chk.stderr)

                # 3) P1 #2: `_publish_release_artifacts` restores ALL pre-existing output files if any replacement fails!
                pub_out = temporary / "pub_out"
                pub_stg = temporary / "pub_stg"
                pub_out.mkdir()
                pub_stg.mkdir()
                for fn, old_b, new_b in (
                    ("TS-Dispatch-Config.exe", b"OLD_EXE", b"NEW_EXE"),
                    ("ts-dev-dispatch-0.1.0-dev.33.zip", b"OLD_ZIP", b"NEW_ZIP"),
                    ("build-manifest.json", b"OLD_MF", b"NEW_MF"),
                ):
                    (pub_out / fn).write_bytes(old_b)
                    (pub_stg / fn).write_bytes(new_b)
                real_os_rep_p6 = app_builder.os.replace

                def _fail_mf_replace(s_p, d_p):
                    if Path(d_p).name == "build-manifest.json" and Path(s_p).parent == pub_stg:
                        raise PermissionError("manifest locked mid-publish")
                    return real_os_rep_p6(s_p, d_p)

                with patch.object(app_builder.os, "replace", side_effect=_fail_mf_replace):
                    with self.assertRaises(PermissionError):
                        app_builder._publish_release_artifacts(
                            [
                                (pub_stg / "TS-Dispatch-Config.exe", pub_out / "TS-Dispatch-Config.exe"),
                                (pub_stg / "ts-dev-dispatch-0.1.0-dev.33.zip", pub_out / "ts-dev-dispatch-0.1.0-dev.33.zip"),
                                (pub_stg / "build-manifest.json", pub_out / "build-manifest.json"),
                            ],
                            temporary / "pub_bak",
                        )
                self.assertEqual((pub_out / "TS-Dispatch-Config.exe").read_bytes(), b"OLD_EXE")
                self.assertEqual((pub_out / "ts-dev-dispatch-0.1.0-dev.33.zip").read_bytes(), b"OLD_ZIP")
                self.assertEqual((pub_out / "build-manifest.json").read_bytes(), b"OLD_MF")

                # 4) Pass #7 P1 #8: If BOTH artifact publish AND rollback of `TS-Dispatch-Config.exe` fail,
                #    `backup_dir` MUST remain preserved on disk with the recovery copy!
                pub_bak_keep = temporary / "pub_bak_keep"
                (pub_stg / "TS-Dispatch-Config.exe").write_bytes(b"NEW_EXE_2")
                (pub_stg / "build-manifest.json").write_bytes(b"NEW_MF_2")

                def _fail_mf_and_exe_rollback(s_p, d_p):
                    if Path(d_p).name == "build-manifest.json" and Path(s_p).parent == pub_stg:
                        raise PermissionError("manifest locked")
                    if Path(d_p).name == "TS-Dispatch-Config.exe" and Path(s_p).parent == pub_bak_keep:
                        raise PermissionError("exe locked during rollback")
                    return real_os_rep_p6(s_p, d_p)

                with patch.object(app_builder.os, "replace", side_effect=_fail_mf_and_exe_rollback):
                    with self.assertRaisesRegex(RuntimeError, "recovery copies preserved"):
                        app_builder._publish_release_artifacts(
                            [
                                (pub_stg / "TS-Dispatch-Config.exe", pub_out / "TS-Dispatch-Config.exe"),
                                (pub_stg / "build-manifest.json", pub_out / "build-manifest.json"),
                            ],
                            pub_bak_keep,
                        )
                self.assertTrue(pub_bak_keep.is_dir())
                saved_exes = list(pub_bak_keep.glob("*TS-Dispatch-Config.exe"))
                self.assertEqual(len(saved_exes), 1)
                self.assertEqual(saved_exes[0].read_bytes(), b"OLD_EXE")

                # 5) Pass #7 P1 #2: Failed upgrade (`v32` in `.backup`, `v33` active -> failed `v34` upgrade)
                #    MUST preserve BOTH `v33` active AND `v32` in `.ts-dev-dispatch.backup`!
                gen_agents = temporary / "gen_preserve_agents"
                deploy.install(v32_zip, str(meta32["sha256"]), gen_agents, sync_desktop=False)
                deploy.install(u_zip, str(meta33["sha256"]), gen_agents, sync_desktop=False)
                self.assertEqual(
                    json.loads((gen_agents / "skills/.ts-dev-dispatch.backup/RELEASE.json").read_text(encoding="utf-8"))["version"],
                    "0.1.0-dev.32",
                )
                with patch.object(
                    ds_p3, "place_versioned_desktop_exe", side_effect=PermissionError("desk fail keep v32 backup")
                ):
                    with self.assertRaises(PermissionError):
                        ds_p3.upgrade_to_latest(
                            expected_version="0.1.0-dev.34",
                            expected_exe_sha256=exe34_sha,
                            expected_zip_sha256=str(meta34["sha256"]),
                            codex_root=gen_agents,
                            desktop_dir=desk,
                            home=home,
                            hub_dir=hub_sim,
                        )
                self.assertEqual(
                    json.loads((gen_agents / "skills/ts-dev-dispatch/RELEASE.json").read_text(encoding="utf-8"))["version"],
                    "0.1.0-dev.33",
                )
                self.assertEqual(
                    json.loads((gen_agents / "skills/.ts-dev-dispatch.backup/RELEASE.json").read_text(encoding="utf-8"))["version"],
                    "0.1.0-dev.32",
                )


if __name__ == "__main__":
    unittest.main()
