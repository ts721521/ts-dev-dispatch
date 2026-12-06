"""Discover official skill releases; reuse the existing verified atomic installer."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import desktop_sync as ds
import dispatch_telemetry as telemetry

REPO = "ts721521/ts-dev-dispatch"
TAG_PREFIX = "codex-ts-dev-dispatch-v"


def auto_enabled() -> bool:
    return os.environ.get("TS_DISPATCH_AUTO_UPDATE", "1").strip().lower() not in {
        "0", "off", "false", "no",
    }


def _github_cli() -> str | None:
    name = "gh.exe" if os.name == "nt" else "gh"
    cwd = Path.cwd().resolve()
    project = next((p for p in (cwd, *cwd.parents) if (p / ".git").exists()), cwd)
    for entry in os.get_exec_path():
        directory = Path(entry)
        if not directory.is_absolute():
            continue
        directory = directory.resolve()
        if directory == project or project in directory.parents:
            continue
        executable = (directory / name).resolve()
        if project in executable.parents:
            continue
        if executable.is_file() and os.access(executable, os.X_OK):
            return str(executable)
    return None


def github_release() -> dict | None:
    gh = _github_cli()
    if not gh:
        return None
    try:
        result = subprocess.run(
            [gh, "api", "--hostname", "github.com", f"repos/{REPO}/releases?per_page=30"],
            capture_output=True, check=True, timeout=8,
        )
        releases = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if not isinstance(releases, list):
        return None
    candidates = []
    for release in releases:
        if not isinstance(release, dict):
            continue
        tag = release.get("tag_name", "")
        if release.get("draft") or not isinstance(tag, str) or not tag.startswith(TAG_PREFIX):
            continue
        try:
            version = ds.validate_version(tag[len(TAG_PREFIX):])
        except ValueError:
            continue
        name = f"ts-dev-dispatch-{version}.zip"
        assets = [a for a in (release.get("assets") or []) if isinstance(a, dict) and a.get("name") == name]
        # Require GitHub's asset digest; never install an incomplete release.
        if len(assets) != 1:
            continue
        asset = assets[0]
        digest = str(asset.get("digest") or "")
        if not digest.startswith("sha256:"):
            continue
        digest = digest.removeprefix("sha256:")
        size = asset.get("size")
        if not ds.SHA256_HEX_RE.fullmatch(digest) or type(size) is not int or not 0 < size <= ds.MAX_ZIP_BYTES:
            continue
        candidates.append({"source": "github", "version": version, "tag": tag,
                           "sha256": digest, "size": size, "name": name, "gh": gh})
    return max(candidates, key=lambda c: ds.version_order_key(c["version"]), default=None)


def lan_release(home: Path) -> dict | None:
    """Read the same hub manifest format; a ZIP-only release is sufficient."""
    hub = telemetry.resolve_hub_dir(home=home)
    if hub is None:
        return None
    root = hub / ds.RELEASES_SUBDIR
    candidates = []
    try:
        telemetry.reject_reparse_chain(root)
        for folder in root.iterdir():
            try:
                if not folder.is_dir() or ds._is_link(folder) or not folder.name.startswith("v"):
                    continue
                version = ds.validate_version(folder.name[1:])
                mf = ds._read_json_bounded(folder / "build-manifest.json")
                name = f"ts-dev-dispatch-{version}.zip"
                asset = mf.get("skill_archive", {})
                sha = asset.get("sha256", "")
                tree_sha = asset.get("tree_sha256", "")
                if tree_sha and not ds.SHA256_HEX_RE.fullmatch(tree_sha):
                    continue
                path = folder / name
                if (mf.get("version") == version and asset.get("filename", name) == name
                        and ds.SHA256_HEX_RE.fullmatch(sha) and path.is_file() and not ds._is_link(path)):
                    candidates.append({"source": "hub", "version": version, "sha256": sha,
                                       "tree_sha256": tree_sha, "name": name, "path": path})
            except (OSError, ValueError, TypeError, AttributeError):
                continue
    except (OSError, ValueError):
        return None
    return max(candidates, key=lambda c: ds.version_order_key(c["version"]), default=None)


def _prepare(installed: str, home: Path, tmp: Path, check: bool) -> dict:
    candidate = github_release() or lan_release(home)
    while candidate is not None:
        version = candidate["version"]
        if ds.version_order_key(version) <= ds.version_order_key(installed):
            return {"status": "current", "installed": installed, "latest": version}
        result = {"status": "available", "installed": installed, "latest": version,
                  "source": candidate["source"]}
        if check:
            return result
        archive = tmp / candidate["name"]
        if candidate["source"] == "github":
            try:
                subprocess.run([candidate["gh"], "release", "download", candidate["tag"],
                                "--repo", f"github.com/{REPO}", "--pattern", candidate["name"],
                                "--dir", str(tmp)], check=True, timeout=20, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError):
                archive.unlink(missing_ok=True)
                fallback = lan_release(home)
                if fallback and fallback["version"] == version and fallback["sha256"] != candidate["sha256"]:
                    raise ValueError("局域网同版本发行包与 GitHub 摘要不一致")
                candidate = fallback
                continue
            if archive.stat().st_size != candidate["size"]:
                raise ValueError("GitHub 发行包大小不匹配")
        else:
            ds._copy_bounded_file(candidate["path"], archive, max_bytes=ds.MAX_ZIP_BYTES)
        return {**result, "sha256": candidate["sha256"], "tree_sha256": candidate.get("tree_sha256", "")}
    return {"status": "unavailable", "installed": installed}


def update(root: Path, home: Path, *, check: bool = False, bounded: bool = False) -> dict:
    """Bound network/share I/O separately from the atomic installation."""
    import codex_generic_deploy as deploy
    import codex_release_packaging as packaging

    installed = ds._detect_installed_version(root, strict_io=True)
    if installed is None:
        raise ValueError("没有已安装技能；请先使用官方安装器")
    with tempfile.TemporaryDirectory(prefix="ts-skill-update-") as raw:
        tmp = Path(raw)
        if bounded:
            # Only discovery and download may time out; never kill an in-progress deploy.
            proc = subprocess.run([sys.executable, str(Path(__file__).resolve()), installed,
                                   str(home), str(tmp), "1" if check else "0"],
                                  capture_output=True, check=True, timeout=45)
            result = json.loads(proc.stdout)
        else:
            result = _prepare(installed, home, tmp, check)
        if check or result["status"] != "available":
            return result
        version = ds.validate_version(result["latest"])
        archive = tmp / f"ts-dev-dispatch-{version}.zip"
        if archive.stat().st_size > ds.MAX_ZIP_BYTES:
            raise ValueError("发行包超出大小上限")
        manifest, _ = packaging.audit_zip(archive.read_bytes(), result["sha256"])
        if manifest["version"] != version or manifest["platform"] != "codex" or manifest["variant"] != "generic":
            raise ValueError("发行包清单与发布版本不符")
        if result.get("tree_sha256") and manifest["tree_sha256"] != result["tree_sha256"]:
            raise ValueError("发行包文件树摘要不匹配")
        # Reuse the installed deployer, not Python extracted from a downloaded ZIP.
        with deploy._deploy_lock(root):
            current = ds._detect_installed_version(root, strict_io=True)
            if current and ds.version_order_key(current) >= ds.version_order_key(version):
                return {"status": "current", "installed": current, "latest": version}
            deploy.install(archive, result["sha256"], root, expected_version=version,
                           sync_desktop=False, forbid_downgrade=True, _already_locked=True)
    return {**result, "status": "updated"}


if __name__ == "__main__":
    print(json.dumps(_prepare(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4] == "1")))
