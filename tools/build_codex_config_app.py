#!/usr/bin/env python3
"""Build the standalone green Windows configurator (TS-Dispatch-Config.exe) and skill ZIP."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

UI_SCRIPTS = (
    "config_ui.py",
    "config_launcher.py",
    "codex_runtime.py",
    "config_profiles.py",
    "dispatch_mode.py",
    "dispatch_lock.py",
    "dispatch_telemetry.py",
    "desktop_sync.py",
)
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
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stage_app_bundle(
    repo: Path,
    stage_dir: Path,
    archive_path: Path,
    archive_meta: dict[str, object],
) -> Path:
    source_root = repo / "platforms" / "codex" / "dev-dispatch" / "source"
    scripts_dir = source_root / "pkg" / "mb-dispatch" / "scripts"
    assets_dir = source_root / "pkg" / "mb-dispatch" / "assets"
    tools_dir = repo / "tools"

    stage_dir.mkdir(parents=True, exist_ok=True)
    for name in UI_SCRIPTS:
        shutil.copy2(scripts_dir / name, stage_dir / name)
    for name in DEPLOY_TOOLS:
        shutil.copy2(tools_dir / name, stage_dir / name)
    shutil.copy2(source_root / "RELEASE.json", stage_dir / "RELEASE.json")

    staged_assets = stage_dir / "assets"
    staged_assets.mkdir(parents=True, exist_ok=True)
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

    zip_path = output_dir / f"ts-dev-dispatch-{version}.zip"
    builder = _load_builder(repo)
    archive_meta = builder.build(
        repo, zip_path, version=version, source_commit=source_commit
    )

    exe_name = "TS-Dispatch-Config.exe" if os.name == "nt" else "TS-Dispatch-Config"
    exe_output = output_dir / exe_name
    python_exe = pyinstaller_python or sys.executable
    sep = ";" if os.name == "nt" else ":"

    with tempfile.TemporaryDirectory(prefix="ts-config-app-build-", dir=output_dir) as raw_tmp:
        tmp = Path(raw_tmp)
        stage_dir = tmp / "stage"
        entry = stage_app_bundle(repo, stage_dir, zip_path, archive_meta)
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
        shutil.copy2(built_exe, exe_output)

        smoke_home = tmp / "smoke-codex-home"
        smoke_skills = tmp / "smoke-agents-root"
        smoke_home.mkdir()
        smoke_skills.mkdir()
        smoke_env = {
            **os.environ,
            "CODEX_HOME": str(smoke_home),
            "CODEX_SKILLS_ROOT": str(smoke_skills),
        }
        smoke = subprocess.run(
            [str(exe_output), "--self-check"],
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

    exe_sha = _sha256(exe_output)
    return {
        "version": version,
        "source_commit": source_commit,
        "skill_archive": {
            "path": str(zip_path),
            "sha256": archive_meta["sha256"],
            "tree_sha256": archive_meta["tree_sha256"],
            "size": zip_path.stat().st_size,
        },
        "config_app": {
            "path": str(exe_output),
            "sha256": exe_sha,
            "size": exe_output.stat().st_size,
            "self_check": smoke_report,
        },
    }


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
