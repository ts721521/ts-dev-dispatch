#!/usr/bin/env python3
"""Build the standalone green Windows configurator (TS-Dispatch-Config.exe) and skill ZIP."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import re
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


@contextmanager
def _output_publish_lock(output_dir: Path, timeout: float = 300.0):
    """Serialize artifact publication per `output_dir` so concurrent builds never interleave files."""
    output_dir.mkdir(parents=True, exist_ok=True)
    lock_path = output_dir / ".build-publish.lock"
    deadline = time.monotonic() + timeout
    with lock_path.open("a+b") as fh:
        fh.seek(0)
        if os.name == "nt":
            import msvcrt

            while True:
                try:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"timed out acquiring build publish lock: {lock_path}")
                    time.sleep(0.05)
            try:
                yield
            finally:
                try:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
        else:
            import fcntl

            while True:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"timed out acquiring build publish lock: {lock_path}")
                    time.sleep(0.05)
            try:
                yield
            finally:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass

CORE_UI_SCRIPTS = (
    "config_ui.py",
    "config_launcher.py",
    "codex_runtime.py",
    "config_profiles.py",
    "dispatch_mode.py",
    "dispatch_lock.py",
)
FEATURE_UI_SCRIPTS = (
    "dispatch_telemetry.py",
    "desktop_sync.py",
)
UI_SCRIPTS = (*CORE_UI_SCRIPTS, *FEATURE_UI_SCRIPTS)
DEPLOY_TOOLS = (
    "codex_generic_deploy.py",
    "codex_release_packaging.py",
)


def _load_builder(repo_root: Path):
    path = repo_root / "tools" / "build_codex_generic.py"
    spec = importlib.util.spec_from_file_location("build_codex_generic_mod", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sha256(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _publish_release_artifacts(
    publish_plan: list[tuple[Path, Path]], backup_dir: Path
) -> None:
    """Transactionally publish all build outputs (`EXE` first) under per-directory lock."""
    out_dir = publish_plan[0][1].parent if publish_plan else backup_dir.parent
    with _output_publish_lock(out_dir):
        # Refuse overwriting an already-published version (including after an interrupted publish where
        # `build-manifest.json` was unlinked) with conflicting bytes so pinned clients are never stranded.
        new_mf_obj = None
        old_mf_obj = None
        for src, dst in publish_plan:
            if dst.name == "build-manifest.json":
                try:
                    new_mf_obj = json.loads(src.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    new_mf_obj = None
                if dst.is_file() and not dst.is_symlink():
                    try:
                        old_mf_obj = json.loads(dst.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        old_mf_obj = None
        new_ver = str(new_mf_obj.get("version") or "").strip() if isinstance(new_mf_obj, dict) else ""
        # Only treat names like v0.1.0 / v0.1.0-dev.41 as version dirs.
        # Plain folders such as "versions" or "vendor" must not be blocked.
        _VERSION_DIR_RE = re.compile(r"^v\d+(?:\.\d+){0,3}(?:[-+][0-9A-Za-z.-]+)?$")
        out_is_version_dir = bool(_VERSION_DIR_RE.fullmatch(out_dir.name))
        if new_ver and out_is_version_dir and out_dir.name != f"v{new_ver}":
            raise RuntimeError(
                f"refusing to publish v{new_ver} into mismatched versioned directory {out_dir.name}"
            )
        is_explicit_version_bump = (
            isinstance(old_mf_obj, dict)
            and isinstance(new_mf_obj, dict)
            and bool(str(old_mf_obj.get("version") or "").strip())
            and bool(new_ver)
            and str(old_mf_obj.get("version") or "").strip() != new_ver
            and not out_is_version_dir
        )
        if isinstance(new_mf_obj, dict) and not is_explicit_version_bump:
            for src, dst in publish_plan:
                if dst.is_file() and not dst.is_symlink():
                    if _sha256(dst) != _sha256(src):
                        raise RuntimeError(
                            f"refusing to overwrite existing published artifact {dst.name} for v{new_mf_obj.get('version')} with conflicting digests; bump version instead"
                        )
        backup_dir.mkdir(parents=True, exist_ok=True)
        prepared: list[tuple[Path, Path, Path | None]] = []
        for idx, (src, dst) in enumerate(publish_plan):
            if dst.is_symlink():
                shutil.rmtree(backup_dir, ignore_errors=True)
                raise RuntimeError(f"refusing to overwrite symlink in output directory: {dst}")
            if dst.exists():
                st_dst = dst.lstat()
                if getattr(st_dst, "st_file_attributes", 0) & 0x400:
                    shutil.rmtree(backup_dir, ignore_errors=True)
                    raise RuntimeError(f"refusing to overwrite reparse point in output directory: {dst}")
                bak = backup_dir / f"bak-{idx}-{dst.name}"
                shutil.copyfile(dst, bak)
                prepared.append((src, dst, bak))
            else:
                prepared.append((src, dst, None))

        completed: list[tuple[Path, Path | None]] = []
        try:
            # Remove any existing `build-manifest.json` before replacing binaries so an abrupt crash
            # mid-republication never leaves an old manifest advertising stale hashes for new binaries.
            for _src, dst, bak in prepared:
                if dst.name == "build-manifest.json" and bak is not None and dst.exists():
                    dst.unlink()
                    completed.append((dst, bak))
            for src, dst, bak in prepared:
                os.replace(src, dst)
                if not any(c_dst == dst for c_dst, _ in completed):
                    completed.append((dst, bak))
        except BaseException as pub_exc:
            rb_errs: list[str] = []
            # Restore non-manifest binaries FIRST; only republish `build-manifest.json` if every binary restored cleanly!
            non_mf = [(d, b) for d, b in reversed(completed) if d.name != "build-manifest.json"]
            mf_only = [(d, b) for d, b in reversed(completed) if d.name == "build-manifest.json"]
            for dst, bak in non_mf:
                try:
                    if bak is not None:
                        os.replace(bak, dst)
                    else:
                        dst.unlink(missing_ok=True)
                except BaseException as rb_exc:  # noqa: BLE001
                    rb_errs.append(f"{dst.name}: {rb_exc}")
            if not rb_errs:
                for dst, bak in mf_only:
                    try:
                        if bak is not None:
                            os.replace(bak, dst)
                        else:
                            dst.unlink(missing_ok=True)
                    except BaseException as rb_exc:  # noqa: BLE001
                        rb_errs.append(f"{dst.name}: {rb_exc}")
            if rb_errs:
                raise RuntimeError(
                    f"{pub_exc}; artifact rollback failed ({', '.join(rb_errs)}; recovery copies preserved in {backup_dir})"
                ) from pub_exc
            shutil.rmtree(backup_dir, ignore_errors=True)
            raise
        shutil.rmtree(backup_dir, ignore_errors=True)


def _git_blob(repo: Path, commit: str, rel_posix: str, *, optional: bool = False) -> bytes | None:
    cp = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "-e", f"{commit}:{rel_posix}"],
        capture_output=True,
        check=False,
    )
    if cp.returncode != 0:
        if optional:
            return None
        raise RuntimeError(f"missing committed file {rel_posix} at {commit}")
    out = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "blob", f"{commit}:{rel_posix}"],
        capture_output=True,
        check=True,
    )
    return out.stdout


def stage_app_bundle(
    repo: Path,
    stage_dir: Path,
    archive_path: Path,
    archive_meta: dict[str, object],
    *,
    source_commit: str | None = None,
) -> Path:
    source_prefix = "platforms/codex/dev-dispatch/source"
    stage_dir.mkdir(parents=True, exist_ok=True)
    staged_assets = stage_dir / "assets"
    staged_assets.mkdir(parents=True, exist_ok=True)

    if source_commit is not None:
        ui_entry_bytes = _git_blob(
            repo, source_commit, f"{source_prefix}/pkg/mb-dispatch/scripts/config_ui.py"
        )
        assert ui_entry_bytes is not None
        (stage_dir / "config_ui.py").write_bytes(ui_entry_bytes)
        for name in CORE_UI_SCRIPTS:
            if name == "config_ui.py":
                continue
            data = _git_blob(repo, source_commit, f"{source_prefix}/pkg/mb-dispatch/scripts/{name}")
            assert data is not None
            (stage_dir / name).write_bytes(data)
        for name in FEATURE_UI_SCRIPTS:
            req_by_ui = name[:-3].encode("utf-8") in ui_entry_bytes
            data = _git_blob(
                repo,
                source_commit,
                f"{source_prefix}/pkg/mb-dispatch/scripts/{name}",
                optional=not req_by_ui,
            )
            if data is not None:
                (stage_dir / name).write_bytes(data)
        for name in DEPLOY_TOOLS:
            data = _git_blob(repo, source_commit, f"tools/{name}")
            assert data is not None
            (stage_dir / name).write_bytes(data)
        rel_bytes = _git_blob(repo, source_commit, f"{source_prefix}/RELEASE.json")
        assert rel_bytes is not None
        rel_info = json.loads(rel_bytes.decode("utf-8"))
        if "version" in rel_info and str(rel_info.get("version") or "") != str(archive_meta.get("version") or ""):
            raise RuntimeError(
                f"RELEASE.json version {rel_info.get('version')!r} at {source_commit} "
                f"does not match requested build version {archive_meta.get('version')!r}"
            )
        (stage_dir / "RELEASE.json").write_bytes(rel_bytes)
        html_bytes = _git_blob(repo, source_commit, f"{source_prefix}/pkg/mb-dispatch/assets/config_ui.html")
        assert html_bytes is not None
        (staged_assets / "config_ui.html").write_bytes(html_bytes)
        for optional_asset in ("logo.svg", "app.ico"):
            opt_bytes = _git_blob(
                repo, source_commit, f"{source_prefix}/pkg/mb-dispatch/assets/{optional_asset}", optional=True
            )
            if opt_bytes is not None:
                (staged_assets / optional_asset).write_bytes(opt_bytes)
    else:
        source_root = repo / "platforms" / "codex" / "dev-dispatch" / "source"
        scripts_dir = source_root / "pkg" / "mb-dispatch" / "scripts"
        assets_dir = source_root / "pkg" / "mb-dispatch" / "assets"
        tools_dir = repo / "tools"
        ui_entry_bytes = (scripts_dir / "config_ui.py").read_bytes()
        for name in CORE_UI_SCRIPTS:
            shutil.copy2(scripts_dir / name, stage_dir / name)
        for name in FEATURE_UI_SCRIPTS:
            src_feat = scripts_dir / name
            if name[:-3].encode("utf-8") in ui_entry_bytes or src_feat.is_file():
                shutil.copy2(src_feat, stage_dir / name)
        for name in DEPLOY_TOOLS:
            shutil.copy2(tools_dir / name, stage_dir / name)
        shutil.copy2(source_root / "RELEASE.json", stage_dir / "RELEASE.json")
        shutil.copy2(assets_dir / "config_ui.html", staged_assets / "config_ui.html")
        for optional_asset in ("logo.svg", "app.ico"):
            src_asset = assets_dir / optional_asset
            if src_asset.is_file():
                shutil.copy2(src_asset, staged_assets / optional_asset)

    bundled = stage_dir / "bundled_release"
    bundled.mkdir(parents=True, exist_ok=True)
    shutil.copy2(archive_path, bundled / "ts-dev-dispatch.zip")
    (bundled / "release-info.json").write_text(
        json.dumps(
            {
                "version": archive_meta["version"],
                "sha256": archive_meta["sha256"],
                "tree_sha256": archive_meta["tree_sha256"],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return stage_dir / "config_ui.py"


def build_green_app(
    repo: Path,
    output_dir: Path,
    *,
    version: str,
    source_commit: str,
    pyinstaller_python: str | None = None,
) -> dict[str, object]:
    repo = repo.resolve(strict=True)
    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    zip_name = f"ts-dev-dispatch-{version}.zip"
    zip_path = output_dir / zip_name
    builder = _load_builder(repo)
    exe_name = "TS-Dispatch-Config.exe" if os.name == "nt" else "TS-Dispatch-Config"
    exe_output = output_dir / exe_name
    python_exe = pyinstaller_python or sys.executable
    sep = ";" if os.name == "nt" else ":"

    with tempfile.TemporaryDirectory(prefix="ts-config-app-build-", dir=output_dir) as raw_tmp:
        tmp = Path(raw_tmp)
        staged_zip = tmp / zip_name
        archive_meta = builder.build(
            repo, staged_zip, version=version, source_commit=source_commit
        )
        stage_dir = tmp / "stage"
        entry = stage_app_bundle(
            repo, stage_dir, staged_zip, archive_meta, source_commit=source_commit
        )
        dist_dir = tmp / "dist"
        work_dir = tmp / "work"
        spec_dir = tmp / "spec"

        cmd = [
            python_exe,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onefile",
            "--windowed",
            "--name",
            "TS-Dispatch-Config",
            "--distpath",
            str(dist_dir),
            "--workpath",
            str(work_dir),
            "--specpath",
            str(spec_dir),
            "--paths",
            str(stage_dir),
            "--add-data",
            f"{stage_dir / 'assets'}{sep}assets",
            "--add-data",
            f"{stage_dir / 'bundled_release'}{sep}bundled_release",
            "--add-data",
            f"{stage_dir / 'RELEASE.json'}{sep}.",
            "--add-data",
            f"{stage_dir / 'codex_generic_deploy.py'}{sep}.",
            "--add-data",
            f"{stage_dir / 'codex_release_packaging.py'}{sep}.",
        ]
        icon_file = stage_dir / "assets" / "app.ico"
        if icon_file.is_file():
            cmd.extend(["--icon", str(icon_file)])
        for mod in (
            "config_launcher",
            "codex_runtime",
            "config_profiles",
            "dispatch_mode",
            "dispatch_lock",
            "dispatch_telemetry",
            "desktop_sync",
            "codex_generic_deploy",
            "codex_release_packaging",
        ):
            cmd.extend(["--hidden-import", mod])

        cmd.append(str(entry))
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"PyInstaller failed (exit {proc.returncode}): {proc.stderr[-1200:]}")

        built_exe = dist_dir / exe_name
        if not built_exe.is_file():
            raise RuntimeError(f"expected built executable missing: {built_exe}")

        smoke_home = tmp / "smoke-codex-home"
        smoke_skills = tmp / "smoke-agents-root"
        smoke_home.mkdir()
        smoke_skills.mkdir()
        smoke_env = {
            **os.environ,
            "CODEX_HOME": str(smoke_home),
            "CODEX_SKILLS_ROOT": str(smoke_skills),
            "TS_DISPATCH_DESKTOP_DIR": "off",
            "TS_DISPATCH_TELEMETRY": "off",
        }
        smoke = subprocess.run(
            [str(built_exe), "--self-check"],
            env=smoke_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )
        if smoke.returncode != 0:
            raise RuntimeError(
                f"portable executable self-check failed (exit {smoke.returncode}): {smoke.stderr}"
            )
        smoke_report = json.loads(smoke.stdout.strip())
        if not smoke_report.get("ok") or not smoke_report.get("skill_install", {}).get("can_install"):
            raise RuntimeError(f"unexpected self-check report: {smoke_report}")

        if (stage_dir / "desktop_sync.py").is_file():
            inst_smoke = subprocess.run(
                [str(built_exe), "--install-skill"],
                env=smoke_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
                check=False,
            )
            if inst_smoke.returncode != 0:
                raise RuntimeError(
                    f"portable executable --install-skill failed (exit {inst_smoke.returncode}): {inst_smoke.stderr}"
                )
            inst_payload = json.loads(inst_smoke.stdout.strip())
            if inst_payload.get("version") != version or not (
                smoke_skills / "skills" / "ts-dev-dispatch" / "SKILL.md"
            ).is_file():
                raise RuntimeError(f"unexpected --install-skill payload: {inst_payload}")

        exe_sha = _sha256(built_exe)
        zip_sha = str(archive_meta["sha256"])
        exe_size = built_exe.stat().st_size
        zip_size = staged_zip.stat().st_size
        manifest = {
            "version": version,
            "source_commit": source_commit,
            "skill_archive": {
                "path": str(zip_path),
                "sha256": zip_sha,
                "tree_sha256": archive_meta["tree_sha256"],
                "size": zip_size,
            },
            "config_app": {
                "path": str(exe_output),
                "sha256": exe_sha,
                "size": exe_size,
                "self_check": smoke_report,
            },
        }
        staged_mf = tmp / "build-manifest.json"
        staged_mf.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        staged_zip_sha = tmp / f"{zip_name}.sha256"
        staged_zip_sha.write_text(f"{zip_sha}  {zip_name}\n", encoding="utf-8")
        staged_exe_sha = tmp / f"{exe_name}.sha256"
        staged_exe_sha.write_text(f"{exe_sha}  {exe_name}\n", encoding="utf-8")

        _publish_release_artifacts(
            [
                (built_exe, exe_output),
                (staged_zip, zip_path),
                (staged_zip_sha, output_dir / f"{zip_name}.sha256"),
                (staged_exe_sha, output_dir / f"{exe_name}.sha256"),
                (staged_mf, output_dir / "build-manifest.json"),
            ],
            output_dir / f".prev-build-backup-{os.getpid()}-{secrets.token_hex(4)}",
        )
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--pyinstaller-python")
    args = parser.parse_args(argv)
    try:
        result = build_green_app(
            args.repo_root,
            args.output_dir,
            version=args.version,
            source_commit=args.source_commit,
            pyinstaller_python=args.pyinstaller_python,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"Config app build failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
