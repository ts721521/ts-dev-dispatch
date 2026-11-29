#!/usr/bin/env python3
"""Install or roll back a versioned Codex dev-dispatch release."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
import secrets
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import codex_release_packaging as packaging


class DeploymentError(RuntimeError):
    pass


SKILL_NAME = "ts-dev-dispatch"
PREVIOUS_SKILL_NAME = "dev-dispatch"
LEGACY_SKILL_NAME = "mb-dispatch-any"


def _reject_link(path: Path) -> None:
    if not path.exists() and not path.is_symlink():
        return
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or packaging._is_link_or_reparse(info):
        raise DeploymentError("Codex deployment path cannot be a link")


def _remove_directory(path: Path, parent: Path) -> None:
    if not path.exists():
        return
    _reject_link(path)
    if path.parent != parent or not path.is_dir():
        raise DeploymentError("Codex cleanup target rejected")
    shutil.rmtree(path)


def _check_payload(root: Path) -> None:
    if not (root / "SKILL.md").is_file():
        raise DeploymentError("router descriptor missing")
    if not (root / "pkg/mb-dispatch/WORKFLOW.md").is_file():
        raise DeploymentError("contained workflow missing")
    for relative in (
        "anyinit.py",
        "pkg/mb-dispatch/scripts/dispatch_mode.py",
        "pkg/mb-dispatch/scripts/spawn.py",
    ):
        source = (root / relative).read_text(encoding="utf-8")
        compile(source, str(root / relative), "exec")
    for optional_rel in (
        "pkg/mb-dispatch/scripts/codex_runtime.py",
        "pkg/mb-dispatch/scripts/local_task.py",
        "pkg/mb-dispatch/scripts/dispatch_telemetry.py",
        "pkg/mb-dispatch/scripts/desktop_sync.py",
    ):
        opt_path = root / optional_rel
        if opt_path.is_file():
            compile(opt_path.read_text(encoding="utf-8"), str(opt_path), "exec")


def _manifest_from_release(root: Path) -> dict[str, object]:
    try:
        return json.loads((root / packaging.MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        raise DeploymentError("release manifest missing") from exc


def _publish_release(release: Path, codex_root: Path) -> Path | None:
    skills = codex_root / "skills"
    current = skills / SKILL_NAME
    staging = skills / f".{SKILL_NAME}.new"
    backup = skills / f".{SKILL_NAME}.backup"
    for path in (skills, release):
        _reject_link(path)
    if staging.exists():
        raise DeploymentError("Codex staging directory already exists")
    shutil.copytree(release, staging)
    previous: Path | None = None
    published = False
    try:
        _check_payload(staging)
        if backup.exists():
            _remove_directory(backup, skills)
        if current.exists():
            _reject_link(current)
            os.replace(current, backup)
            previous = backup
        os.replace(staging, current)
        published = True
        _check_payload(current)
        return previous
    except Exception:
        if published and current.exists():
            _remove_directory(current, skills)
        if previous is not None and previous.exists():
            os.replace(previous, current)
        if staging.exists():
            _remove_directory(staging, skills)
        raise


def _retire_legacy_generic(
    codex_root: Path, skill_name: str = LEGACY_SKILL_NAME
) -> dict[str, object]:
    """Move only a positively identified old Codex generic entry out of discovery."""
    legacy = codex_root / "skills" / skill_name
    if not legacy.exists() and not legacy.is_symlink():
        return {"status": "absent", "path": None}
    try:
        _reject_link(legacy)
        manifest = _manifest_from_release(legacy)
    except (DeploymentError, OSError, ValueError, TypeError):
        return {"status": "retained-unknown", "path": str(legacy)}
    if (
        not isinstance(manifest, dict)
        or manifest.get("platform") != "codex"
        or manifest.get("variant") != "generic"
        or not isinstance(manifest.get("version"), str)
        or packaging.VERSION_RE.fullmatch(manifest["version"]) is None
    ):
        return {"status": "retained-unknown", "path": str(legacy)}

    version = manifest["version"]
    release_root = codex_root / "skill-releases"
    release_root.mkdir(parents=True, exist_ok=True)
    _reject_link(release_root)
    retired_store = release_root / skill_name
    retired_store.mkdir(parents=True, exist_ok=True)
    _reject_link(retired_store)
    target = retired_store / f"retired-{version}"
    suffix = 1
    while target.exists() or target.is_symlink():
        target = retired_store / f"retired-{version}-{suffix}"
        suffix += 1
    if target.parent != retired_store:
        return {"status": "retained-unknown", "path": str(legacy)}
    try:
        os.replace(legacy, target)
    except OSError:
        return {"status": "retained-move-failed", "path": str(legacy)}
    return {"status": "retired", "path": str(target)}


def _read_verified_single_file(path: Path) -> bytes:
    _reject_link(path)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(str(path), flags)
    try:
        fst = os.fstat(fd)
        lst = path.lstat()
        if (
            not stat.S_ISREG(fst.st_mode)
            or not stat.S_ISREG(lst.st_mode)
            or packaging._is_link_or_reparse(fst)
            or packaging._is_link_or_reparse(lst)
            or fst.st_nlink > 1
            or (fst.st_ino and lst.st_ino and (fst.st_dev, fst.st_ino) != (lst.st_dev, lst.st_ino))
        ):
            raise DeploymentError("unsafe config or backup file (link or hardlink)")
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            return fh.read()
    finally:
        if fd >= 0:
            os.close(fd)


def _atomic_write_verified(path: Path, payload: bytes) -> None:
    """Atomically write `payload` via exclusive random temp file after rejecting links and hardlinks."""
    _reject_link(path.parent)
    if path.exists() or path.is_symlink():
        _read_verified_single_file(path)
    tmp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
        ) as tf:
            tmp_name = tf.name
            tf.write(payload)
            tf.flush()
            os.fsync(tf.fileno())
        if path.exists() or path.is_symlink():
            _read_verified_single_file(path)
        os.replace(tmp_name, path)
        tmp_name = ""
    finally:
        if tmp_name:
            try:
                Path(tmp_name).unlink(missing_ok=True)
            except OSError:
                pass


def _sync_desktop_post_install(
    published_skill: Path,
    version: str,
    codex_root: Path,
    *,
    pinned_exe_sha256: str | None = None,
    expected_zip_sha256: str | None = None,
    expected_tree_sha256: str | None = None,
    archive: Path | None = None,
    desktop_dir: Path | None = None,
    allow_downgrade: bool = False,
    require_pinned: bool = False,
    cfg: dict | None = None,
) -> dict[str, object]:
    script = published_skill / "pkg/mb-dispatch/scripts/desktop_sync.py"
    if not script.is_file():
        return {"status": "unavailable"}
    scripts_dir = str(script.parent)
    added = False
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
        added = True
    try:
        import importlib

        for m_name in ("dispatch_lock", "dispatch_telemetry", "desktop_sync"):
            sys.modules.pop(m_name, None)
        mod = importlib.import_module("desktop_sync")
        return mod.sync_desktop_for_version(
            version,
            require_pinned=require_pinned,
            allow_downgrade=allow_downgrade,
            pinned_exe_sha256=pinned_exe_sha256,
            expected_zip_sha256=expected_zip_sha256,
            expected_tree_sha256=expected_tree_sha256,
            archive_path=archive,
            codex_root=codex_root,
            desktop_dir=desktop_dir,
            cfg=cfg,
        )
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "reason": str(exc)[:120]}
    finally:
        if added and scripts_dir in sys.path:
            sys.path.remove(scripts_dir)


@contextmanager
def _deploy_lock(codex_root: Path, timeout: float = 300.0):
    """Serialize all `install` and `rollback` mutations on `codex_root`."""
    _reject_link(codex_root)
    codex_root.mkdir(parents=True, exist_ok=True)
    lock_path = codex_root / ".deploy.lock"
    _reject_link(lock_path)
    flags = os.O_CREAT | os.O_RDWR | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(str(lock_path), flags, 0o600)
    try:
        fst = os.fstat(fd)
        lst = lock_path.lstat()
        if (
            not stat.S_ISREG(fst.st_mode)
            or not stat.S_ISREG(lst.st_mode)
            or packaging._is_link_or_reparse(fst)
            or packaging._is_link_or_reparse(lst)
            or fst.st_nlink > 1
            or (fst.st_ino and lst.st_ino and (fst.st_dev, fst.st_ino) != (lst.st_dev, lst.st_ino))
        ):
            raise DeploymentError("unsafe deploy lock file")
    except BaseException:
        os.close(fd)
        raise

    started = time.monotonic()
    with os.fdopen(fd, "a+b") as handle:
        if os.fstat(handle.fileno()).st_size == 0:
            handle.write(b"\0")
            handle.flush()
        while True:
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (11, 13, 35, 36):
                    raise
                if time.monotonic() - started >= timeout:
                    raise DeploymentError("timed out waiting for deploy lock") from exc
                time.sleep(0.05)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _codex_home_dir(codex_root: Path) -> Path | None:
    home_raw = os.environ.get("CODEX_HOME")
    if home_raw:
        return Path(home_raw).expanduser()
    try:
        default_agents = (Path.home() / ".agents").resolve()
        if os.path.normcase(str(codex_root.resolve())) == os.path.normcase(str(default_agents)):
            return Path.home() / ".codex"
    except OSError:
        return None
    return None


def _read_pre_rollback_cfg(codex_root: Path) -> dict | None:
    home = _codex_home_dir(codex_root)
    if home is None:
        return None
    cfg_file = home / "dispatch.json"
    if not cfg_file.exists() and not cfg_file.is_symlink():
        return None
    raw = _read_verified_single_file(cfg_file)
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise DeploymentError("dispatch.json is corrupted") from exc
    return data if isinstance(data, dict) else None


def _restore_migrated_configs(
    restores: list[tuple[Path, bytes]], created_backups: list[Path]
) -> None:
    """Restore migrated config files; preserve `.pre-rollback.json` backups if ANY restore fails!"""
    all_restored = True
    for target_f, orig_bytes in reversed(restores):
        try:
            _atomic_write_verified(target_f, orig_bytes)
            if _read_verified_single_file(target_f) != orig_bytes:
                all_restored = False
        except BaseException:  # noqa: BLE001
            all_restored = False
    if all_restored:
        for bak_f in created_backups:
            try:
                bak_f.unlink(missing_ok=True)
            except OSError:
                pass


def _downgrade_config_if_needed(
    target_release: Path, codex_root: Path
) -> tuple[bool, list[tuple[Path, bytes]], list[Path]]:
    """Transactionally strip v33+ `hub_dir` from `dispatch.json` and `dispatch-presets.json`."""
    if (target_release / "pkg/mb-dispatch/scripts/dispatch_telemetry.py").is_file():
        return False, [], []
    home = _codex_home_dir(codex_root)
    if home is None or (not home.exists() and not home.is_symlink()):
        return False, [], []
    _reject_link(home)

    plan_updates: list[tuple[Path, Path, bytes, bytes]] = []

    cfg_file = home / "dispatch.json"
    if cfg_file.exists() or cfg_file.is_symlink():
        raw_cfg = _read_verified_single_file(cfg_file)
        data = json.loads(raw_cfg.decode("utf-8"))
        if isinstance(data, dict) and "hub_dir" in data:
            bak_cfg = home / "dispatch.pre-rollback.json"
            if bak_cfg.exists() or bak_cfg.is_symlink():
                _read_verified_single_file(bak_cfg)
            next_cfg = dict(data)
            next_cfg.pop("hub_dir", None)
            new_cfg_bytes = (json.dumps(next_cfg, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            plan_updates.append((cfg_file, bak_cfg, raw_cfg, new_cfg_bytes))

    presets_file = home / "dispatch-presets.json"
    if presets_file.exists() or presets_file.is_symlink():
        raw_presets = _read_verified_single_file(presets_file)
        items = json.loads(raw_presets.decode("utf-8"))
        if isinstance(items, list):
            changed = False
            for item in items:
                if isinstance(item, dict) and isinstance(item.get("config"), dict) and "hub_dir" in item["config"]:
                    item["config"].pop("hub_dir", None)
                    changed = True
            if changed:
                bak_presets = home / "dispatch-presets.pre-rollback.json"
                if bak_presets.exists() or bak_presets.is_symlink():
                    _read_verified_single_file(bak_presets)
                new_presets_bytes = (json.dumps(items, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
                plan_updates.append((presets_file, bak_presets, raw_presets, new_presets_bytes))

    if not plan_updates:
        return False, [], []

    restores: list[tuple[Path, bytes]] = []
    created_backups: list[Path] = []
    try:
        for target_f, bak_f, orig_bytes, new_bytes in plan_updates:
            had_bak = bak_f.exists()
            _atomic_write_verified(bak_f, orig_bytes)
            if not had_bak:
                created_backups.append(bak_f)
            _atomic_write_verified(target_f, new_bytes)
            restores.append((target_f, orig_bytes))
    except BaseException as exc:
        _restore_migrated_configs(restores, created_backups)
        raise DeploymentError("config migration failed during rollback") from exc

    return True, restores, created_backups


def _install_unlocked(
    archive: Path,
    sha256: str,
    codex_root: Path,
    *,
    exe_sha256: str | None = None,
    sync_desktop: bool = True,
    desktop_dir: Path | None = None,
) -> dict[str, object]:
    skills = codex_root / "skills"
    release_root = codex_root / "skill-releases"
    store = release_root / SKILL_NAME
    skills.mkdir(parents=True, exist_ok=True)
    release_root.mkdir(parents=True, exist_ok=True)
    for path in (codex_root, skills, release_root):
        _reject_link(path)
    store.mkdir(parents=True, exist_ok=True)
    _reject_link(store)
    raw = archive.read_bytes()
    archive_sha = hashlib.sha256(raw).hexdigest()
    manifest, _ = packaging.audit_zip(raw, sha256)
    if manifest["platform"] != "codex" or manifest["variant"] != "generic":
        raise DeploymentError("archive is not a Codex generic release")
    version = str(manifest["version"])
    release = store / version

    existing_pin_bytes: bytes | None = None
    if release.exists():
        _reject_link(release)
        existing = _manifest_from_release(release)
        if existing.get("tree_sha256") != manifest["tree_sha256"]:
            raise DeploymentError("version already exists with different content")
        pin_cand = release / "build-manifest.json"
        if pin_cand.is_file():
            existing_pin_bytes = _read_verified_single_file(pin_cand)

    # Always extract fresh verified bytes from `raw` so cached scripts are never trusted blindly!
    extract_name = f".{version}.extract.{secrets.token_hex(4)}"
    _, extracted = packaging.extract_verified_zip(
        raw, sha256, store, _name_factory=lambda: extract_name
    )
    try:
        _check_payload(extracted)
        if existing_pin_bytes is not None:
            _atomic_write_verified(extracted / "build-manifest.json", existing_pin_bytes)
        if release.exists():
            old_rel = store / f".{version}.old.{secrets.token_hex(4)}"
            os.replace(release, old_rel)
            try:
                os.replace(extracted, release)
            except BaseException:
                if not release.exists() and old_rel.exists():
                    os.replace(old_rel, release)
                raise
            _remove_directory(old_rel, store)
        else:
            os.replace(extracted, release)
    finally:
        if extracted.exists():
            _remove_directory(extracted, store)

    previous = _publish_release(release, codex_root)
    retired = _retire_legacy_generic(codex_root)
    renamed = _retire_legacy_generic(codex_root, PREVIOUS_SKILL_NAME)
    desktop_info = (
        _sync_desktop_post_install(
            skills / SKILL_NAME,
            version,
            codex_root,
            pinned_exe_sha256=exe_sha256,
            expected_zip_sha256=archive_sha,
            expected_tree_sha256=str(manifest["tree_sha256"]),
            archive=archive,
            desktop_dir=desktop_dir,
        )
        if sync_desktop
        else {"status": "disabled"}
    )
    return {
        "version": version,
        "tree_sha256": manifest["tree_sha256"],
        "archive_sha256": archive_sha,
        "directory": str(skills / SKILL_NAME),
        "release": str(release),
        "backup": str(previous) if previous else None,
        "legacy": retired,
        "renamed_legacy": renamed,
        "desktop": desktop_info,
    }


def install(
    archive: Path,
    sha256: str,
    codex_root: Path,
    *,
    exe_sha256: str | None = None,
    sync_desktop: bool = True,
    desktop_dir: Path | None = None,
    _already_locked: bool = False,
) -> dict[str, object]:
    codex_root = codex_root.resolve()
    if _already_locked:
        return _install_unlocked(
            archive,
            sha256,
            codex_root,
            exe_sha256=exe_sha256,
            sync_desktop=sync_desktop,
            desktop_dir=desktop_dir,
        )
    with _deploy_lock(codex_root):
        return _install_unlocked(
            archive,
            sha256,
            codex_root,
            exe_sha256=exe_sha256,
            sync_desktop=sync_desktop,
            desktop_dir=desktop_dir,
        )


def rollback(
    codex_root: Path,
    version: str,
    *,
    sync_desktop: bool = True,
    desktop_dir: Path | None = None,
) -> dict[str, object]:
    codex_root = codex_root.resolve()
    with _deploy_lock(codex_root):
        release = codex_root / "skill-releases" / SKILL_NAME / version
        if not release.is_dir():
            release = codex_root / "skill-releases" / PREVIOUS_SKILL_NAME / version
        if not release.is_dir():
            raise DeploymentError("requested rollback release is unavailable")
        manifest = _manifest_from_release(release)
        if manifest.get("platform") != "codex" or manifest.get("variant") != "generic":
            raise DeploymentError("rollback release has the wrong platform")

        pre_rollback_cfg = _read_pre_rollback_cfg(codex_root)
        previous = _publish_release(release, codex_root)
        active_skill = codex_root / "skills" / SKILL_NAME
        skills_dir = codex_root / "skills"

        def _revert_active_skill() -> None:
            if active_skill.exists():
                _remove_directory(active_skill, skills_dir)
            if previous is not None and previous.exists():
                os.replace(previous, active_skill)

        try:
            cfg_migrated, cfg_restores, created_baks = _downgrade_config_if_needed(release, codex_root)
        except BaseException:
            _revert_active_skill()
            raise

        helper_skill = (
            active_skill
            if (active_skill / "pkg/mb-dispatch/scripts/desktop_sync.py").is_file()
            else (previous or active_skill)
        )
        if sync_desktop and (helper_skill / "pkg/mb-dispatch/scripts/desktop_sync.py").is_file():
            desktop_info = _sync_desktop_post_install(
                helper_skill,
                version,
                codex_root,
                expected_tree_sha256=str(manifest["tree_sha256"]),
                desktop_dir=desktop_dir,
                allow_downgrade=True,
                require_pinned=False,
                cfg=pre_rollback_cfg,
            )
            if desktop_info.get("status") not in ("updated", "up_to_date", "skipped"):
                _restore_migrated_configs(cfg_restores, created_baks)
                _revert_active_skill()
                raise DeploymentError("rollback desktop configurator unavailable")
        else:
            desktop_info = {"status": "disabled" if not sync_desktop else "skipped"}

        return {
            "version": version,
            "tree_sha256": manifest["tree_sha256"],
            "directory": str(active_skill),
            "backup": str(previous) if previous else None,
            "config_migrated": cfg_migrated,
            "desktop": desktop_info,
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="operation", required=True)
    install_parser = sub.add_parser("install")
    install_parser.add_argument("--archive", required=True, type=Path)
    install_parser.add_argument("--sha", required=True)
    install_parser.add_argument("--exe-sha")
    install_parser.add_argument("--codex-root", required=True, type=Path)
    install_parser.add_argument("--desktop-dir", type=Path)
    install_parser.add_argument("--no-desktop", action="store_true")
    install_parser.add_argument("--execute", action="store_true")
    rollback_parser = sub.add_parser("rollback")
    rollback_parser.add_argument("--version", required=True)
    rollback_parser.add_argument("--codex-root", required=True, type=Path)
    rollback_parser.add_argument("--desktop-dir", type=Path)
    rollback_parser.add_argument("--no-desktop", action="store_true")
    rollback_parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    try:
        if not args.execute:
            result = {"operation": args.operation, "would_execute": True}
        elif args.operation == "install":
            result = install(
                args.archive,
                args.sha,
                args.codex_root,
                exe_sha256=args.exe_sha,
                sync_desktop=not args.no_desktop,
                desktop_dir=args.desktop_dir,
            )
        else:
            result = rollback(
                args.codex_root,
                args.version,
                sync_desktop=not args.no_desktop,
                desktop_dir=args.desktop_dir,
            )
        print(json.dumps({"ok": True, "result": result}, sort_keys=True))
        return 0
    except (DeploymentError, OSError, ValueError, TypeError, SyntaxError, packaging.PackagingError):
        print(json.dumps({"ok": False, "error": "Codex generic deployment rejected"}, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
