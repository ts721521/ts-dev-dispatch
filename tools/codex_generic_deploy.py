#!/usr/bin/env python3
"""Install or roll back a versioned Codex dev-dispatch release."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import errno
import hashlib
import json
import os
import re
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
MAX_METADATA_FILE_BYTES = 8 * 1024 * 1024
_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}\Z")
_SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?\Z"
)


def _semver_sort_key(version: str) -> tuple:
    ver = str(version or "").strip()
    if ver.lower().startswith("v") and len(ver) > 1 and ver[1].isdigit():
        ver = ver[1:]
    m = _SEMVER_RE.fullmatch(ver)
    if m is None:
        raise DeploymentError(f"invalid semver version: {version!r}")
    prerelease = m.group(4)
    if not prerelease:
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)), 1, ())
    parts: list[tuple[int, int | str]] = []
    for ident in prerelease.split("."):
        if ident.isdigit():
            if len(ident) > 1 and ident.startswith("0"):
                raise DeploymentError(f"leading zero in numeric prerelease: {version!r}")
            parts.append((0, int(ident)))
        else:
            parts.append((1, ident))
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), 0, tuple(parts))


def _version_order_key(version: str) -> tuple:
    """Total ordering across SemVer precedence + build metadata (`+b1` < `+b2` < `+b10`)."""
    ver = str(version or "").strip()
    if ver.lower().startswith("v") and len(ver) > 1 and ver[1].isdigit():
        ver = ver[1:]
    m = _SEMVER_RE.fullmatch(ver)
    if m is None:
        raise DeploymentError(f"invalid semver version: {version!r}")
    base_key = _semver_sort_key(ver)
    build_meta = m.group(5)
    if not build_meta:
        return (*base_key, 0, ())
    b_parts: list[tuple[int, int | str]] = []
    for seg in build_meta.split("."):
        b_parts.append(
            (
                0 if seg.isdigit() else 1,
                int(seg)
                if seg.isdigit()
                else tuple((0, int(tok)) if tok.isdigit() else (1, tok) for tok in re.findall(r"\d+|\D+", seg)),
            )
        )
    return (*base_key, 1, tuple(b_parts))


def _lstat_if_exists(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno == errno.ENOTDIR:
            return None
        raise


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


def _check_payload(root: Path, *, expected_version: str | None = None) -> None:
    if not (root / "SKILL.md").is_file():
        raise DeploymentError("router descriptor missing")
    if not (root / "pkg/mb-dispatch/WORKFLOW.md").is_file():
        raise DeploymentError("contained workflow missing")
    rel_file = root / "RELEASE.json"
    if expected_version is not None and rel_file.is_file():
        try:
            rel_obj = json.loads(
                _read_verified_single_file(rel_file, max_bytes=MAX_METADATA_FILE_BYTES).decode("utf-8")
            )
        except (OSError, UnicodeDecodeError, ValueError, DeploymentError) as exc:
            raise DeploymentError("payload RELEASE.json unreadable") from exc
        if not isinstance(rel_obj, dict) or (
            "version" in rel_obj and str(rel_obj.get("version") or "").strip() != expected_version
        ):
            raise DeploymentError("payload RELEASE.json version conflicts with archive manifest")
    for relative in (
        "anyinit.py",
        "pkg/mb-dispatch/scripts/dispatch_mode.py",
        "pkg/mb-dispatch/scripts/spawn.py",
    ):
        source = _read_verified_single_file(
            root / relative, max_bytes=MAX_METADATA_FILE_BYTES
        ).decode("utf-8")
        compile(source, str(root / relative), "exec")
    for optional_rel in (
        "pkg/mb-dispatch/scripts/codex_runtime.py",
        "pkg/mb-dispatch/scripts/local_task.py",
        "pkg/mb-dispatch/scripts/dispatch_telemetry.py",
        "pkg/mb-dispatch/scripts/desktop_sync.py",
    ):
        opt_path = root / optional_rel
        if opt_path.is_file():
            opt_src = _read_verified_single_file(
                opt_path, max_bytes=MAX_METADATA_FILE_BYTES
            ).decode("utf-8")
            compile(opt_src, str(opt_path), "exec")


def _read_bounded_archive_bytes(archive: Path, max_bytes: int | None = None) -> bytes:
    limit = max_bytes if max_bytes is not None else packaging.DEFAULT_LIMITS.max_archive_size
    _reject_link(archive)
    with archive.open("rb") as afh:
        st_a = os.fstat(afh.fileno())
        if st_a.st_size > limit:
            raise DeploymentError("archive exceeds maximum allowed size")
        chunks: list[bytes] = []
        total = 0
        while True:
            blk = afh.read(1024 * 1024)
            if not blk:
                break
            total += len(blk)
            if total > limit:
                raise DeploymentError("archive exceeds maximum allowed size")
            chunks.append(blk)
    return b"".join(chunks)


def _manifest_from_release(root: Path) -> dict[str, object]:
    try:
        raw_mf = _read_verified_single_file(
            root / packaging.MANIFEST_NAME, max_bytes=MAX_METADATA_FILE_BYTES
        )
        return json.loads(raw_mf.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, TypeError, DeploymentError) as exc:
        raise DeploymentError("release manifest missing") from exc


def _read_active_version(codex_root: Path) -> str | None:
    active = codex_root / "skills" / SKILL_NAME
    st_active = _lstat_if_exists(active)
    if st_active is None:
        return None
    _reject_link(active)
    if not stat.S_ISDIR(st_active.st_mode):
        raise DeploymentError("active skill path is not a directory")
    valid_versions: list[str] = []
    for fname in ("RELEASE.json", packaging.MANIFEST_NAME):
        fpath = active / fname
        if _lstat_if_exists(fpath) is None:
            continue
        try:
            raw_bytes = _read_verified_single_file(fpath)
        except FileNotFoundError:
            continue
        try:
            data = json.loads(raw_bytes.decode("utf-8"))
            if isinstance(data, dict) and isinstance(data.get("version"), str) and data["version"].strip():
                cand_ver = data["version"].strip()
                _semver_sort_key(cand_ver)
                valid_versions.append(cand_ver)
        except (DeploymentError, UnicodeDecodeError, ValueError, TypeError):
            continue
    if not valid_versions:
        return None
    return max(valid_versions, key=_version_order_key)


def _validate_version_token(version: object) -> str:
    if not isinstance(version, str):
        raise DeploymentError("invalid rollback version")
    ver = version.strip()
    if (
        not ver
        or ver != version
        or "/" in ver
        or "\\" in ver
        or ver in {".", ".."}
        or packaging.VERSION_RE.fullmatch(ver) is None
    ):
        raise DeploymentError("invalid rollback version")
    try:
        packaging._validate_component(ver)
    except packaging.PackagingError as exc:
        raise DeploymentError("invalid rollback version") from exc
    return ver


def _parse_and_verify_pin_bytes(
    raw: bytes,
    *,
    expected_version: str,
    expected_tree_sha256: str,
    expected_archive_sha256: str | None = None,
    expected_exe_sha256: str | None = None,
) -> dict[str, str]:
    try:
        pin_obj = json.loads(raw.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise DeploymentError("corrupted build-manifest pin") from exc
    if not isinstance(pin_obj, dict):
        raise DeploymentError("corrupted build-manifest pin")
    pin_ver = _validate_version_token(pin_obj.get("version"))
    if pin_ver != expected_version:
        raise DeploymentError("pinned build-manifest version mismatch")
    c_app = pin_obj.get("config_app")
    s_arc = pin_obj.get("skill_archive")
    if not isinstance(c_app, dict) or not isinstance(s_arc, dict):
        raise DeploymentError("pinned build-manifest missing config_app or skill_archive")
    pin_exe = str(c_app.get("sha256") or "").strip().lower()
    pin_zip = str(s_arc.get("sha256") or "").strip().lower()
    pin_tree = str(s_arc.get("tree_sha256") or "").strip().lower()
    if not (
        _SHA256_HEX_RE.fullmatch(pin_exe)
        and _SHA256_HEX_RE.fullmatch(pin_zip)
        and _SHA256_HEX_RE.fullmatch(pin_tree)
    ):
        raise DeploymentError("pinned build-manifest contains invalid sha256 digest")
    if pin_tree != expected_tree_sha256.strip().lower():
        raise DeploymentError("pinned build-manifest tree_sha256 conflicts with release")
    if expected_archive_sha256 and pin_zip != expected_archive_sha256.strip().lower():
        raise DeploymentError("pinned build-manifest archive sha256 conflicts with archive")
    if expected_exe_sha256 and pin_exe != expected_exe_sha256.strip().lower():
        raise DeploymentError("pinned build-manifest exe sha256 conflicts with requested exe_sha256")
    return {
        "version": pin_ver,
        "exe_sha256": pin_exe,
        "zip_sha256": pin_zip,
        "tree_sha256": pin_tree,
    }


def _strip_pycache(tree_dir: Path) -> None:
    if not tree_dir.exists() and not tree_dir.is_symlink():
        return
    _reject_link(tree_dir)
    pending = [tree_dir]
    while pending:
        cur = pending.pop()
        _reject_link(cur)
        for entry in list(os.scandir(cur)):
            p = Path(entry.path)
            _reject_link(p)
            st = entry.stat(follow_symlinks=False)
            if stat.S_ISDIR(st.st_mode):
                if entry.name == "__pycache__":
                    shutil.rmtree(p)
                else:
                    pending.append(p)
            elif stat.S_ISREG(st.st_mode) and entry.name.endswith((".pyc", ".pyo")):
                p.unlink()


def _verify_release_tree(
    tree_dir: Path,
    *,
    expected_version: str | None = None,
    allow_pin: bool = True,
    ignore_pycache: bool = False,
) -> dict[str, object]:
    """Read-only re-verification of every file in `tree_dir` against canonical `MANIFEST.json`."""
    _reject_link(tree_dir)
    if not tree_dir.is_dir():
        raise DeploymentError("release tree missing")
    manifest_file = tree_dir / packaging.MANIFEST_NAME
    if not manifest_file.is_file():
        raise DeploymentError("release manifest missing")
    raw_manifest = _read_verified_single_file(manifest_file)
    try:
        parsed = json.loads(raw_manifest.decode("utf-8"), object_pairs_hook=packaging._duplicate_keys)
        manifest = packaging._validate_manifest(parsed)
    except (UnicodeDecodeError, ValueError, TypeError, packaging.PackagingError) as exc:
        raise DeploymentError("release manifest validation failed") from exc
    if raw_manifest != packaging._canonical_json(manifest) + b"\n":
        raise DeploymentError("release manifest is non-canonical")
    if manifest.get("platform") != "codex" or manifest.get("variant") != "generic":
        raise DeploymentError("release has the wrong platform or variant")
    if expected_version is not None and str(manifest.get("version") or "") != expected_version:
        raise DeploymentError("release manifest version does not match requested rollback version")

    expected_files = manifest["files"]
    actual_files: dict[str, tuple[str, int]] = {}
    pending = [(tree_dir, "")]
    while pending:
        cur_dir, prefix = pending.pop()
        _reject_link(cur_dir)
        for entry in sorted(os.scandir(cur_dir), key=lambda e: e.name):
            rel = f"{prefix}/{entry.name}" if prefix else entry.name
            ep = Path(entry.path)
            _reject_link(ep)
            st = entry.stat(follow_symlinks=False)
            if stat.S_ISDIR(st.st_mode):
                if ignore_pycache and entry.name == "__pycache__":
                    continue
                pending.append((ep, rel))
            elif stat.S_ISREG(st.st_mode):
                if rel == packaging.MANIFEST_NAME:
                    continue
                if ignore_pycache and entry.name.endswith((".pyc", ".pyo")):
                    continue
                if allow_pin and rel == "build-manifest.json":
                    raw_pin = _read_verified_single_file(ep, max_bytes=MAX_METADATA_FILE_BYTES)
                    _parse_and_verify_pin_bytes(
                        raw_pin,
                        expected_version=str(manifest["version"]),
                        expected_tree_sha256=str(manifest["tree_sha256"]),
                    )
                    continue
                meta = expected_files.get(rel)
                if meta is None:
                    raise DeploymentError("cached release file set does not match MANIFEST.json")
                exp_size = meta.get("size")
                if not isinstance(exp_size, int) or exp_size < 0 or st.st_size != exp_size:
                    raise DeploymentError(f"cached release file modified: {rel}")
                sha_hex, size = _hash_verified_single_file(ep, expected_size=exp_size)
                if size != exp_size or sha_hex != meta["sha256"]:
                    raise DeploymentError(f"cached release file modified: {rel}")
                actual_files[rel] = (sha_hex, size)
            else:
                raise DeploymentError("unexpected non-regular entry in release tree")

    if set(actual_files) != set(expected_files):
        raise DeploymentError("cached release file set does not match MANIFEST.json")
    return manifest


def _classify_tree_health(tree_dir: Path, *, verify_hashes: bool) -> str:
    """Return `'healthy' | 'damaged' | 'uncertain'`.

    Never classify a transient `OSError` (such as `PermissionError` while scanning an active file)
    as `'damaged'` — uncertain reads must preserve `current` rather than deleting it!
    """
    try:
        st_root = tree_dir.lstat()
    except FileNotFoundError:
        return "damaged"
    except OSError:
        return "uncertain"
    if stat.S_ISLNK(st_root.st_mode) or packaging._is_link_or_reparse(st_root) or not stat.S_ISDIR(st_root.st_mode):
        return "damaged"

    for req_rel in ("SKILL.md", "pkg/mb-dispatch/WORKFLOW.md", "anyinit.py", packaging.MANIFEST_NAME):
        req_p = tree_dir / req_rel
        try:
            st_req = req_p.lstat()
        except FileNotFoundError:
            return "damaged"
        except OSError:
            return "uncertain"
        if stat.S_ISLNK(st_req.st_mode) or packaging._is_link_or_reparse(st_req) or not stat.S_ISREG(st_req.st_mode):
            return "damaged"

    if verify_hashes:
        try:
            _verify_release_tree(tree_dir, allow_pin=False, ignore_pycache=True)
            return "healthy"
        except FileNotFoundError:
            return "damaged"
        except OSError:
            return "uncertain"
        except DeploymentError:
            return "damaged"

    try:
        raw_mf = _read_verified_single_file(tree_dir / packaging.MANIFEST_NAME)
    except FileNotFoundError:
        return "damaged"
    except OSError:
        return "uncertain"
    except DeploymentError:
        return "damaged"
    try:
        manifest = json.loads(raw_mf.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, TypeError):
        return "damaged"
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(files, dict) or not files:
        return "damaged"
    for rel_path in files:
        if not isinstance(rel_path, str):
            return "damaged"
        fp = tree_dir / rel_path
        try:
            st_f = fp.lstat()
        except FileNotFoundError:
            return "damaged"
        except OSError:
            return "uncertain"
        if stat.S_ISLNK(st_f.st_mode) or packaging._is_link_or_reparse(st_f) or not stat.S_ISREG(st_f.st_mode):
            return "damaged"
    return "healthy"


def _is_intact_verified_tree(tree_dir: Path) -> bool:
    return _classify_tree_health(tree_dir, verify_hashes=True) == "healthy"


def _is_incomplete_tree(tree_dir: Path) -> bool:
    """Return True ONLY when `tree_dir` is positively missing/damaged (never on `PermissionError`)."""
    return _classify_tree_health(tree_dir, verify_hashes=False) == "damaged"


def _publish_release(
    release: Path, codex_root: Path, *, _prior_backup_out: list[Path] | None = None
) -> Path | None:
    skills = codex_root / "skills"
    current = skills / SKILL_NAME
    staging = skills / f".{SKILL_NAME}.new"
    backup = skills / f".{SKILL_NAME}.backup"
    for path in (skills, release):
        _reject_link(path)
    if staging.exists():
        raise DeploymentError("Codex staging directory already exists")
    shutil.copytree(
        release,
        staging,
        ignore=shutil.ignore_patterns("build-manifest.json", "__pycache__", "*.pyc", "*.pyo"),
    )
    previous: Path | None = None
    prior_backup: Path | None = None
    published = False
    try:
        _check_payload(staging)
        if current.exists():
            _reject_link(current)
            if backup.exists():
                _reject_link(backup)
                current_state = _classify_tree_health(current, verify_hashes=True)
                if current_state == "uncertain":
                    # Never delete `.backup` when `current` health cannot be verified right now!
                    raise DeploymentError(
                        f"active skill cannot be verified right now; preserving existing backup: {backup}"
                    )
                if current_state == "damaged":
                    backup_state = _classify_tree_health(backup, verify_hashes=True)
                    if backup_state == "uncertain":
                        # Never delete `.backup` when `current` is damaged and `.backup` readability is uncertain!
                        raise DeploymentError(
                            f"active skill is damaged and backup skill cannot be verified right now: {backup}"
                        )
                    if backup_state == "healthy":
                        # `current` is positively damaged while `backup` is verified intact:
                        # discard damaged `current` and preserve intact `backup`!
                        _remove_directory(current, skills)
                        previous = backup
                    else:
                        prior_backup = skills / f".{SKILL_NAME}.backup.prior.{os.getpid()}.{secrets.token_hex(4)}"
                        os.replace(backup, prior_backup)
                        os.replace(current, backup)
                        previous = backup
                else:
                    prior_backup = skills / f".{SKILL_NAME}.backup.prior.{os.getpid()}.{secrets.token_hex(4)}"
                    os.replace(backup, prior_backup)
                    os.replace(current, backup)
                    previous = backup
            else:
                os.replace(current, backup)
                previous = backup
        elif backup.exists():
            # Preserve stranded `.backup` when `current` is absent so retry/compensation can still recover it!
            _reject_link(backup)
            previous = backup
        os.replace(staging, current)
        published = True
        _check_payload(current)
        if prior_backup is not None:
            if _prior_backup_out is not None:
                _prior_backup_out.append(prior_backup)
            else:
                _remove_directory(prior_backup, skills)
        return previous
    except BaseException:
        if published and current.exists():
            _remove_directory(current, skills)
        if previous is not None and previous.exists():
            os.replace(previous, current)
        if prior_backup is not None and prior_backup.exists() and not backup.exists():
            os.replace(prior_backup, backup)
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


def _open_verified_single_file_fd(path: Path) -> tuple[int, os.stat_result]:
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
        return fd, fst
    except BaseException:
        os.close(fd)
        raise


def _read_verified_single_file(path: Path, *, max_bytes: int = MAX_METADATA_FILE_BYTES) -> bytes:
    fd, fst = _open_verified_single_file_fd(path)
    try:
        if fst.st_size > max_bytes:
            raise DeploymentError("file exceeds maximum allowed metadata size")
        chunks: list[bytes] = []
        total = 0
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            while True:
                blk = fh.read(min(1024 * 1024, max_bytes - total + 1))
                if not blk:
                    break
                total += len(blk)
                if total > max_bytes:
                    raise DeploymentError("file exceeds maximum allowed metadata size")
                chunks.append(blk)
        return b"".join(chunks)
    finally:
        if fd >= 0:
            os.close(fd)


def _hash_verified_single_file(path: Path, *, expected_size: int) -> tuple[str, int]:
    """Stream-hash expected release file in `1 MiB` chunks without buffering the full file in RAM."""
    fd, fst = _open_verified_single_file_fd(path)
    try:
        if fst.st_size != expected_size:
            raise DeploymentError("release file size mismatch")
        hasher = hashlib.sha256()
        total = 0
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            while True:
                blk = fh.read(min(1024 * 1024, max(1, expected_size - total + 1)))
                if not blk:
                    break
                total += len(blk)
                if total > expected_size:
                    raise DeploymentError("release file size mismatch")
                hasher.update(blk)
        if total != expected_size:
            raise DeploymentError("release file size mismatch")
        return hasher.hexdigest(), total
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
    _already_deploy_locked: bool = False,
) -> dict[str, object]:
    script = published_skill / "pkg/mb-dispatch/scripts/desktop_sync.py"
    if not script.is_file():
        return {"status": "unavailable"}
    # Verify read-only first against MANIFEST.json BEFORE stripping any bytecode caches!
    _verify_release_tree(published_skill, allow_pin=True, ignore_pycache=True)
    _strip_pycache(published_skill)
    _verify_release_tree(published_skill, allow_pin=True, ignore_pycache=False)
    scripts_dir = str(script.parent)
    added = False
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
        added = True
    saved_mods = {
        m_name: sys.modules.pop(m_name, None)
        for m_name in ("dispatch_lock", "dispatch_telemetry", "desktop_sync")
    }
    try:
        import importlib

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
            _already_deploy_locked=_already_deploy_locked,
        )
    finally:
        for m_name, prev_m in saved_mods.items():
            if prev_m is None:
                sys.modules.pop(m_name, None)
            else:
                sys.modules[m_name] = prev_m
        if added and scripts_dir in sys.path:
            sys.path.remove(scripts_dir)


@contextmanager
def _verified_mutex(lock_path: Path, timeout: float = 300.0):
    _reject_link(lock_path.parent)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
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
            raise DeploymentError("unsafe lock file")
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
                    raise DeploymentError("timed out waiting for lock") from exc
                time.sleep(0.05)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def _deploy_lock(codex_root: Path, timeout: float = 300.0):
    """Serialize all `install` and `rollback` mutations on `codex_root`."""
    _reject_link(codex_root)
    codex_root.mkdir(parents=True, exist_ok=True)
    with _verified_mutex(codex_root / ".deploy.lock", timeout=timeout):
        yield


@contextmanager
def _telemetry_sync_lock(home: Path | None, timeout: float = 300.0):
    if home is None or (not home.exists() and not home.is_symlink()):
        yield
        return
    _reject_link(home)
    with _verified_mutex(home / "dispatch-telemetry-sync.lock", timeout=timeout):
        yield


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


def _backup_path_for_target(target_f: Path) -> Path:
    if target_f.name == "dispatch.json":
        return target_f.parent / "dispatch.pre-rollback.json"
    if target_f.name == "dispatch-presets.json":
        return target_f.parent / "dispatch-presets.pre-rollback.json"
    return target_f.with_suffix(".pre-rollback.json")


def _allocate_unique_prior_backup(bak_f: Path, prev_bak_bytes: bytes) -> Path:
    """Stage `prev_bak_bytes` to a fresh non-existing `<bak_f>.prior[.<n>]` BEFORE overwriting `bak_f`."""
    idx = 0
    while True:
        suffix_name = f"{bak_f.name}.prior" if idx == 0 else f"{bak_f.name}.prior.{idx}"
        cand = bak_f.with_name(suffix_name)
        try:
            os.lstat(cand)
            idx += 1
            continue
        except FileNotFoundError:
            _atomic_write_verified(cand, prev_bak_bytes)
            if _read_verified_single_file(cand) != prev_bak_bytes:
                raise DeploymentError(f"prior backup verification failed: {cand}")
            return cand


def _reinstate_stripped_hub_dir_into_concurrent_write(
    target_f: Path, orig_bytes: bytes, cur_bytes: bytes
) -> bool:
    """If an older concurrent writer saved `target_f` without `hub_dir`, merge original `hub_dir` back in."""
    try:
        orig_obj = json.loads(orig_bytes.decode("utf-8"))
        cur_obj = json.loads(cur_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return False

    if target_f.name == "dispatch.json":
        if not isinstance(orig_obj, dict) or not isinstance(cur_obj, dict):
            return False
        if "hub_dir" not in orig_obj or "hub_dir" in cur_obj:
            return True
        merged = dict(cur_obj)
        merged["hub_dir"] = orig_obj["hub_dir"]
        merged_bytes = (json.dumps(merged, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        _atomic_write_verified(target_f, merged_bytes)
        return _read_verified_single_file(target_f) == merged_bytes

    if target_f.name == "dispatch-presets.json":
        if not isinstance(orig_obj, list) or not isinstance(cur_obj, list):
            return False
        orig_hub_by_id = {
            item["id"]: item["config"]["hub_dir"]
            for item in orig_obj
            if isinstance(item, dict)
            and isinstance(item.get("id"), str)
            and isinstance(item.get("config"), dict)
            and "hub_dir" in item["config"]
        }
        if not orig_hub_by_id:
            return True
        changed = False
        new_list = []
        for item in cur_obj:
            if (
                isinstance(item, dict)
                and isinstance(item.get("id"), str)
                and item["id"] in orig_hub_by_id
                and isinstance(item.get("config"), dict)
                and "hub_dir" not in item["config"]
            ):
                new_cfg = dict(item["config"])
                new_cfg["hub_dir"] = orig_hub_by_id[item["id"]]
                new_item = dict(item)
                new_item["config"] = new_cfg
                new_list.append(new_item)
                changed = True
            else:
                new_list.append(item)
        if not changed:
            return True
        merged_bytes = (json.dumps(new_list, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        _atomic_write_verified(target_f, merged_bytes)
        return _read_verified_single_file(target_f) == merged_bytes

    return True


def _restore_migrated_configs_unlocked(
    restores: list[tuple], created_backups: list
) -> list[tuple[Path, Path]]:
    failed_targets: set[Path] = set()
    for entry in reversed(restores):
        target_f: Path = entry[0]
        orig_bytes: bytes = entry[1]
        written_new_bytes: bytes | None = entry[2] if len(entry) >= 3 else None
        try:
            # If another writer updated target_f after our migration:
            # - keep explicit `hub_dir` updates untouched;
            # - if an older UI saved without `hub_dir`, reinstate original `hub_dir` (or keep `.pre-rollback.json` on failure)!
            if written_new_bytes is not None and (target_f.exists() or target_f.is_symlink()):
                cur_bytes = _read_verified_single_file(target_f)
                if cur_bytes != written_new_bytes:
                    if not _reinstate_stripped_hub_dir_into_concurrent_write(target_f, orig_bytes, cur_bytes):
                        failed_targets.add(target_f)
                    continue
            _atomic_write_verified(target_f, orig_bytes)
            if _read_verified_single_file(target_f) != orig_bytes:
                failed_targets.add(target_f)
        except BaseException:  # noqa: BLE001
            failed_targets.add(target_f)

    failures: list[tuple[Path, Path]] = [
        (tf, _backup_path_for_target(tf)) for tf in sorted(failed_targets, key=str)
    ]
    failed_baks = {_backup_path_for_target(tf) for tf in failed_targets}
    for b_item in reversed(created_backups):
        staged_prior: Path | None = None
        if isinstance(b_item, tuple):
            bak_f = b_item[0]
            prev_bak_bytes = b_item[1] if len(b_item) >= 2 else None
            staged_prior = b_item[2] if len(b_item) >= 3 else None
        else:
            bak_f, prev_bak_bytes = b_item, None
        if bak_f in failed_baks:
            # Keep `bak_f` holding `orig_bytes` when `target_f` could not be restored,
            # AND keep distinct `staged_prior` holding `prev_bak_bytes`!
            if prev_bak_bytes is not None:
                kept_prior = (
                    staged_prior
                    if staged_prior is not None
                    else _allocate_unique_prior_backup(bak_f, prev_bak_bytes)
                )
                failures.append((bak_f, kept_prior))
            continue
        if prev_bak_bytes is None:
            try:
                bak_f.unlink(missing_ok=True)
            except OSError:
                if bak_f.exists() or bak_f.is_symlink():
                    failures.append((bak_f, bak_f))
        else:
            try:
                _atomic_write_verified(bak_f, prev_bak_bytes)
                if _read_verified_single_file(bak_f) != prev_bak_bytes:
                    raise DeploymentError("backup readback mismatch")
                if staged_prior is not None:
                    try:
                        staged_prior.unlink(missing_ok=True)
                    except OSError:
                        pass
            except BaseException:  # noqa: BLE001
                kept_at = (
                    staged_prior
                    if staged_prior is not None
                    else _allocate_unique_prior_backup(bak_f, prev_bak_bytes)
                )
                failures.append((bak_f, kept_at))
    return failures


def _restore_migrated_configs(
    restores: list[tuple], created_backups: list
) -> list[tuple[Path, Path]]:
    """Restore migrated config files under telemetry sync lock, returning `(failed_target, preserved_backup)` pairs."""
    if not restores and not created_backups:
        return []
    first_target = restores[0][0] if restores else None
    first_bak = (
        created_backups[0][0]
        if (created_backups and isinstance(created_backups[0], tuple))
        else (created_backups[0] if created_backups else None)
    )
    lock_home = first_target.parent if isinstance(first_target, Path) else (
        first_bak.parent if isinstance(first_bak, Path) else None
    )
    with _telemetry_sync_lock(lock_home):
        return _restore_migrated_configs_unlocked(restores, created_backups)


def _downgrade_config_if_needed(
    target_release: Path, codex_root: Path
) -> tuple[bool, list[tuple[Path, bytes, bytes]], list[tuple[Path, bytes | None]]]:
    """Transactionally strip v33+ `hub_dir` from `dispatch.json` and `dispatch-presets.json` under telemetry sync lock."""
    if (target_release / "pkg/mb-dispatch/scripts/dispatch_telemetry.py").is_file():
        return False, [], []
    home = _codex_home_dir(codex_root)
    if home is None or (not home.exists() and not home.is_symlink()):
        return False, [], []
    _reject_link(home)

    with _telemetry_sync_lock(home):
        plan_updates: list[tuple[Path, Path, bytes | None, bytes, bytes]] = []

        cfg_file = home / "dispatch.json"
        if cfg_file.exists() or cfg_file.is_symlink():
            raw_cfg = _read_verified_single_file(cfg_file)
            data = json.loads(raw_cfg.decode("utf-8"))
            if isinstance(data, dict) and "hub_dir" in data:
                bak_cfg = home / "dispatch.pre-rollback.json"
                prev_bak_cfg = (
                    _read_verified_single_file(bak_cfg)
                    if (bak_cfg.exists() or bak_cfg.is_symlink())
                    else None
                )
                next_cfg = dict(data)
                next_cfg.pop("hub_dir", None)
                new_cfg_bytes = (json.dumps(next_cfg, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
                plan_updates.append((cfg_file, bak_cfg, prev_bak_cfg, raw_cfg, new_cfg_bytes))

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
                    prev_bak_pr = (
                        _read_verified_single_file(bak_presets)
                        if (bak_presets.exists() or bak_presets.is_symlink())
                        else None
                    )
                    new_presets_bytes = (json.dumps(items, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
                    plan_updates.append((presets_file, bak_presets, prev_bak_pr, raw_presets, new_presets_bytes))

        if not plan_updates:
            return False, [], []

        restores: list[tuple[Path, bytes, bytes]] = []
        backup_records: list[tuple[Path, bytes | None, Path | None]] = []
        try:
            for target_f, bak_f, prev_bak, orig_bytes, new_bytes in plan_updates:
                staged_prior: Path | None = None
                if prev_bak is not None:
                    # Pre-stage existing `prev_bak` to a unique `.prior[.<n>]` BEFORE overwriting `bak_f`!
                    staged_prior = _allocate_unique_prior_backup(bak_f, prev_bak)
                try:
                    _atomic_write_verified(bak_f, orig_bytes)
                except BaseException:
                    if staged_prior is not None:
                        try:
                            staged_prior.unlink(missing_ok=True)
                        except OSError:
                            pass
                    raise
                backup_records.append((bak_f, prev_bak, staged_prior))
                _atomic_write_verified(target_f, new_bytes)
                restores.append((target_f, orig_bytes, new_bytes))
        except BaseException as exc:
            failed_pairs = _restore_migrated_configs_unlocked(restores, backup_records)
            msg = f"config migration failed during rollback: {exc}"
            if failed_pairs:
                unrestored = ", ".join(str(tp[0]) for tp in failed_pairs)
                baks = ", ".join(str(tp[1]) for tp in failed_pairs)
                msg = f"{msg}; config restore failed ({unrestored}; backups kept at {baks})"
            raise DeploymentError(msg) from exc

        return True, restores, backup_records


def _install_unlocked(
    archive: Path,
    sha256: str,
    codex_root: Path,
    *,
    exe_sha256: str | None = None,
    sync_desktop: bool = True,
    require_desktop: bool = False,
    desktop_dir: Path | None = None,
    forbid_downgrade: bool = True,
    _preserve_prior_backup: bool = False,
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
    raw = _read_bounded_archive_bytes(archive)
    archive_sha = hashlib.sha256(raw).hexdigest()
    manifest, _ = packaging.audit_zip(raw, sha256)
    if manifest["platform"] != "codex" or manifest["variant"] != "generic":
        raise DeploymentError("archive is not a Codex generic release")
    version = str(manifest["version"])
    active_dir = skills / SKILL_NAME
    active_existed = _lstat_if_exists(active_dir) is not None
    active_ver = _read_active_version(codex_root) if active_existed else None
    if forbid_downgrade:
        if active_existed:
            if active_ver is None:
                raise DeploymentError(
                    "现有活动技能目录版本元数据缺失或已损坏，为防止静默降级已拒绝直接覆盖；"
                    "请传入 --allow-downgrade 确认恢复安装，或显式使用 rollback"
                )
            if _version_order_key(active_ver) > _version_order_key(version):
                raise DeploymentError(
                    f"本机已安装更高版本技能 v{active_ver}（拒绝由 v{version} 覆盖降级）；"
                    "请使用最新版配置程序，或显式运行 rollback 执行受控回滚"
                )
    strict_downgrade = bool(
        active_ver is not None and _version_order_key(active_ver) > _version_order_key(version)
    )
    is_downgrade = bool(active_existed and (active_ver is None or strict_downgrade))
    release = store / version

    release_existed_before = _lstat_if_exists(release) is not None
    existing_pin_bytes: bytes | None = None
    if release_existed_before:
        _reject_link(release)
        pin_cand = release / "build-manifest.json"
        if _lstat_if_exists(pin_cand) is not None:
            existing_pin_bytes = _read_verified_single_file(pin_cand)
            _parse_and_verify_pin_bytes(
                existing_pin_bytes,
                expected_version=version,
                expected_tree_sha256=str(manifest["tree_sha256"]),
                expected_archive_sha256=archive_sha,
                expected_exe_sha256=exe_sha256,
            )
        if _lstat_if_exists(release / packaging.MANIFEST_NAME) is not None:
            existing = _manifest_from_release(release)
            if existing.get("tree_sha256") != manifest["tree_sha256"]:
                raise DeploymentError("version already exists with different content")
        elif existing_pin_bytes is None:
            raise DeploymentError("release manifest missing")

    # Always extract fresh verified bytes from `raw` so cached scripts are never trusted blindly!
    extract_name = f".{version}.extract.{secrets.token_hex(4)}"
    _, extracted = packaging.extract_verified_zip(
        raw, sha256, store, _name_factory=lambda: extract_name
    )
    try:
        _check_payload(extracted, expected_version=version)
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

    previous: Path | None = None
    prior_baks: list[Path] = []
    published = False
    cfg_migrated = False
    cfg_restores: list[tuple] = []
    created_baks: list = []
    retired: dict[str, object] | None = None
    renamed: dict[str, object] | None = None
    try:
        previous = _publish_release(release, codex_root, _prior_backup_out=prior_baks)
        published = True
        active_skill = skills / SKILL_NAME
        if is_downgrade or not forbid_downgrade:
            _verify_release_tree(active_skill, expected_version=version, allow_pin=False, ignore_pycache=False)
            cfg_migrated, cfg_restores, created_baks = _downgrade_config_if_needed(release, codex_root)
        retired = _retire_legacy_generic(codex_root)
        renamed = _retire_legacy_generic(codex_root, PREVIOUS_SKILL_NAME)
        if not sync_desktop:
            desktop_info: dict[str, object] = {"status": "disabled"}
        elif is_downgrade:
            helper_skill: Path | None = None
            for cand_skill in (active_skill, previous):
                if (
                    cand_skill is not None
                    and (cand_skill / "pkg/mb-dispatch/scripts/desktop_sync.py").is_file()
                    and _is_intact_verified_tree(cand_skill)
                ):
                    helper_skill = cand_skill
                    break
            if helper_skill is None and store.is_dir():
                for entry in sorted(store.iterdir(), key=lambda p: p.name, reverse=True):
                    if (
                        entry.is_dir()
                        and (entry / "pkg/mb-dispatch/scripts/desktop_sync.py").is_file()
                        and _is_intact_verified_tree(entry)
                    ):
                        helper_skill = entry
                        break
            if helper_skill is not None:
                desktop_info = _sync_desktop_post_install(
                    helper_skill,
                    version,
                    codex_root,
                    pinned_exe_sha256=exe_sha256,
                    expected_zip_sha256=archive_sha,
                    expected_tree_sha256=str(manifest["tree_sha256"]),
                    archive=archive,
                    desktop_dir=desktop_dir,
                    allow_downgrade=True,
                    require_pinned=False,
                    cfg=None,
                    _already_deploy_locked=True,
                )
            else:
                desktop_info = {"status": "unavailable"} if require_desktop else {"status": "skipped"}
            has_newer_desktop = False
            # Probe `desktop_dir` ONLY when Desktop was NOT modified (`unavailable`) so post-commit errors never happen!
            if (
                isinstance(desktop_info, dict)
                and desktop_info.get("status") == "unavailable"
                and not strict_downgrade
                and not require_desktop
            ):
                desk_probe = (
                    Path(str(desktop_info["desktop_dir"]))
                    if desktop_info.get("desktop_dir")
                    else desktop_dir
                )
                if desk_probe is not None and desk_probe.is_dir():
                    for d_item in desk_probe.iterdir():
                        m_app = re.match(
                            r"^TS-Dispatch-Config(?:-v([0-9A-Za-z._+-]+))?\.exe\Z",
                            d_item.name,
                            re.IGNORECASE,
                        )
                        if not m_app:
                            continue
                        if m_app.group(1) is None:
                            has_newer_desktop = True
                            break
                        try:
                            if _version_order_key(m_app.group(1)) > _version_order_key(version):
                                has_newer_desktop = True
                                break
                        except DeploymentError:
                            continue
            if require_desktop or (strict_downgrade and desktop_dir is not None):
                allowed_down: tuple[str, ...] = ("updated", "up_to_date")
            elif strict_downgrade or has_newer_desktop:
                allowed_down = ("updated", "up_to_date", "skipped")
            else:
                allowed_down = ("updated", "up_to_date", "skipped", "unavailable")
            if (
                not isinstance(desktop_info, dict)
                or desktop_info.get("status") not in allowed_down
                or desktop_info.get("reason") == "desktop_unreachable"
            ):
                d_reason = (
                    str(desktop_info.get("reason") or desktop_info.get("status"))
                    if isinstance(desktop_info, dict)
                    else "desktop sync failed"
                )
                raise DeploymentError(f"downgrade desktop configurator unavailable: {d_reason}")
        else:
            desktop_info = _sync_desktop_post_install(
                active_skill,
                version,
                codex_root,
                pinned_exe_sha256=exe_sha256,
                expected_zip_sha256=archive_sha,
                expected_tree_sha256=str(manifest["tree_sha256"]),
                archive=archive,
                desktop_dir=desktop_dir,
                _already_deploy_locked=True,
            )
            if isinstance(desktop_info, dict):
                allowed_d = (
                    ("updated", "up_to_date")
                    if (desktop_dir is not None or exe_sha256)
                    else ("updated", "up_to_date", "skipped")
                )
                if (
                    desktop_info.get("status") == "error"
                    or desktop_info.get("reason") == "desktop_unreachable"
                    or (require_desktop and desktop_info.get("status") not in allowed_d)
                ):
                    d_reason = str(desktop_info.get("reason") or desktop_info.get("status") or "desktop sync failed")
                    raise DeploymentError(f"desktop sync failed: {d_reason}")
    except BaseException as post_exc:
        comp_errors: list[str] = []
        active_skill = skills / SKILL_NAME
        backup_slot = skills / f".{SKILL_NAME}.backup"
        if published:
            try:
                if _lstat_if_exists(active_skill) is not None:
                    _remove_directory(active_skill, skills)
                if previous is not None and _lstat_if_exists(previous) is not None:
                    os.replace(previous, active_skill)
                    try:
                        _strip_pycache(active_skill)
                    except (DeploymentError, OSError):
                        pass
                if prior_baks and _lstat_if_exists(prior_baks[0]) is not None and _lstat_if_exists(backup_slot) is None:
                    os.replace(prior_baks[0], backup_slot)
            except BaseException as rev_exc:  # noqa: BLE001
                comp_errors.append(f"active skill revert failed ({previous}): {rev_exc}")
        if cfg_restores or created_baks:
            try:
                failed_pairs = _restore_migrated_configs(cfg_restores, created_baks)
                if failed_pairs:
                    unrestored = ", ".join(str(tp[0]) for tp in failed_pairs)
                    baks = ", ".join(str(tp[1]) for tp in failed_pairs)
                    comp_errors.append(f"config restore failed ({unrestored}; backups kept at {baks})")
            except BaseException as cfg_exc:  # noqa: BLE001
                unrestored = ", ".join(str(r[0]) for r in cfg_restores)
                baks = ", ".join(str(b[0] if isinstance(b, tuple) else b) for b in created_baks)
                comp_errors.append(
                    f"config restore failed ({unrestored}; backups kept at {baks}): {cfg_exc}"
                )
        for leg_info, leg_name in (
            (renamed, PREVIOUS_SKILL_NAME),
            (retired, LEGACY_SKILL_NAME),
        ):
            if isinstance(leg_info, dict) and leg_info.get("status") == "retired" and leg_info.get("path"):
                ret_path = Path(str(leg_info["path"]))
                orig_leg = skills / leg_name
                try:
                    if _lstat_if_exists(ret_path) is not None and _lstat_if_exists(orig_leg) is None:
                        _reject_link(ret_path)
                        os.replace(ret_path, orig_leg)
                except BaseException as leg_exc:  # noqa: BLE001
                    comp_errors.append(f"legacy skill revert failed ({ret_path}): {leg_exc}")
        if not release_existed_before:
            try:
                if _lstat_if_exists(release) is not None:
                    _remove_directory(release, store)
            except BaseException as rel_exc:  # noqa: BLE001
                comp_errors.append(f"release cache cleanup failed ({release}): {rel_exc}")
        else:
            try:
                rel_pin = release / "build-manifest.json"
                if existing_pin_bytes is None:
                    if _lstat_if_exists(rel_pin) is not None:
                        _reject_link(rel_pin)
                        rel_pin.unlink(missing_ok=True)
                elif _lstat_if_exists(release) is not None:
                    _atomic_write_verified(rel_pin, existing_pin_bytes)
            except BaseException as pin_exc:  # noqa: BLE001
                comp_errors.append(f"release pin restore failed ({release / 'build-manifest.json'}): {pin_exc}")
        if comp_errors:
            raise DeploymentError(f"{post_exc}; {'; '.join(comp_errors)}") from post_exc
        raise

    for b_rec in created_baks:
        if isinstance(b_rec, tuple) and len(b_rec) >= 3 and isinstance(b_rec[2], Path):
            try:
                b_rec[2].unlink(missing_ok=True)
            except OSError:
                pass
    if prior_baks and not _preserve_prior_backup:
        try:
            _remove_directory(prior_baks[0], skills)
        except (DeploymentError, OSError):
            pass

    out_payload: dict[str, object] = {
        "version": version,
        "tree_sha256": manifest["tree_sha256"],
        "archive_sha256": archive_sha,
        "directory": str(skills / SKILL_NAME),
        "release": str(release),
        "backup": str(previous) if previous else None,
        "config_migrated": cfg_migrated,
        "legacy": retired,
        "renamed_legacy": renamed,
        "desktop": desktop_info,
    }
    if _preserve_prior_backup and prior_baks:
        out_payload["prior_backup_stash"] = str(prior_baks[0])
    return out_payload


def install(
    archive: Path,
    sha256: str,
    codex_root: Path,
    *,
    exe_sha256: str | None = None,
    sync_desktop: bool = True,
    require_desktop: bool = False,
    desktop_dir: Path | None = None,
    forbid_downgrade: bool = True,
    _already_locked: bool = False,
    _preserve_prior_backup: bool = False,
) -> dict[str, object]:
    codex_root = codex_root.resolve()
    if _already_locked:
        return _install_unlocked(
            archive,
            sha256,
            codex_root,
            exe_sha256=exe_sha256,
            sync_desktop=sync_desktop,
            require_desktop=require_desktop,
            desktop_dir=desktop_dir,
            forbid_downgrade=forbid_downgrade,
            _preserve_prior_backup=_preserve_prior_backup,
        )
    with _deploy_lock(codex_root):
        return _install_unlocked(
            archive,
            sha256,
            codex_root,
            exe_sha256=exe_sha256,
            sync_desktop=sync_desktop,
            require_desktop=require_desktop,
            desktop_dir=desktop_dir,
            forbid_downgrade=forbid_downgrade,
            _preserve_prior_backup=_preserve_prior_backup,
        )


def rollback(
    codex_root: Path,
    version: str,
    *,
    sync_desktop: bool = True,
    desktop_dir: Path | None = None,
) -> dict[str, object]:
    ver = _validate_version_token(version)
    codex_root = codex_root.resolve()
    with _deploy_lock(codex_root):
        release_root = codex_root / "skill-releases"
        _reject_link(release_root)
        release: Path | None = None
        for store_name in (SKILL_NAME, PREVIOUS_SKILL_NAME):
            store_dir = release_root / store_name
            if not store_dir.is_dir():
                continue
            _reject_link(store_dir)
            cand = store_dir / ver
            _reject_link(cand)
            if cand.is_dir() and cand.parent == store_dir and cand.resolve().parent == store_dir.resolve():
                release = cand
                break
        if release is None:
            raise DeploymentError("requested rollback release is unavailable")
        # Read-only verify manifest + exact version + every file SHA-256 BEFORE any filesystem modification!
        manifest = _verify_release_tree(
            release, expected_version=ver, allow_pin=True, ignore_pycache=True
        )

        rb_prior_baks: list[Path] = []
        previous = _publish_release(release, codex_root, _prior_backup_out=rb_prior_baks)
        active_skill = codex_root / "skills" / SKILL_NAME
        skills_dir = codex_root / "skills"
        backup_slot = skills_dir / f".{SKILL_NAME}.backup"

        def _revert_active_skill() -> None:
            if active_skill.exists():
                _remove_directory(active_skill, skills_dir)
            if previous is not None and previous.exists():
                os.replace(previous, active_skill)
                try:
                    _strip_pycache(active_skill)
                except (DeploymentError, OSError):
                    pass
            if rb_prior_baks and _lstat_if_exists(rb_prior_baks[0]) is not None and _lstat_if_exists(backup_slot) is None:
                os.replace(rb_prior_baks[0], backup_slot)

        try:
            _verify_release_tree(active_skill, expected_version=ver, allow_pin=False, ignore_pycache=False)
            cfg_migrated, cfg_restores, created_baks = _downgrade_config_if_needed(release, codex_root)
        except BaseException as mig_exc:
            try:
                _revert_active_skill()
            except BaseException as rev_exc:  # noqa: BLE001
                raise DeploymentError(
                    f"{mig_exc}; active skill revert failed ({previous}): {rev_exc}"
                ) from mig_exc
            raise

        def _revert_skill_and_configs() -> str:
            notes: list[str] = []
            try:
                _revert_active_skill()
            except BaseException as rev_exc:  # noqa: BLE001
                notes.append(f"active skill revert failed ({previous}): {rev_exc}")
            try:
                failed_pairs = _restore_migrated_configs(cfg_restores, created_baks)
                if failed_pairs:
                    unrestored = ", ".join(str(tp[0]) for tp in failed_pairs)
                    baks = ", ".join(str(tp[1]) for tp in failed_pairs)
                    notes.append(
                        f"config restore failed ({unrestored}; backups kept at {baks})"
                    )
            except BaseException as cfg_exc:  # noqa: BLE001
                unrestored = ", ".join(str(r[0]) for r in cfg_restores)
                baks = ", ".join(
                    str(b[0] if isinstance(b, tuple) else b) for b in created_baks
                )
                notes.append(
                    f"config restore failed ({unrestored}; backups kept at {baks}): {cfg_exc}"
                )
            return "; ".join(notes)

        if sync_desktop:
            try:
                helper_skill = (
                    active_skill
                    if (active_skill / "pkg/mb-dispatch/scripts/desktop_sync.py").is_file()
                    else (previous or active_skill)
                )
                if (helper_skill / "pkg/mb-dispatch/scripts/desktop_sync.py").is_file():
                    desktop_info = _sync_desktop_post_install(
                        helper_skill,
                        ver,
                        codex_root,
                        expected_tree_sha256=str(manifest["tree_sha256"]),
                        desktop_dir=desktop_dir,
                        allow_downgrade=True,
                        require_pinned=False,
                        cfg=None,
                        _already_deploy_locked=True,
                    )
                else:
                    desktop_info = {"status": "skipped"}
            except BaseException as exc:
                extra_note = _revert_skill_and_configs()
                if extra_note:
                    raise DeploymentError(f"{exc}; {extra_note}") from exc
                raise
            if desktop_info.get("status") not in ("updated", "up_to_date", "skipped"):
                extra_note = _revert_skill_and_configs()
                msg = "rollback desktop configurator unavailable"
                if desktop_info.get("reason"):
                    msg = f"{msg}: {desktop_info['reason']}"
                if extra_note:
                    msg = f"{msg}; {extra_note}"
                raise DeploymentError(msg)
        else:
            desktop_info = {"status": "disabled"}

        for b_rec in created_baks:
            if isinstance(b_rec, tuple) and len(b_rec) >= 3 and isinstance(b_rec[2], Path):
                try:
                    b_rec[2].unlink(missing_ok=True)
                except OSError:
                    pass
        if rb_prior_baks:
            try:
                _remove_directory(rb_prior_baks[0], skills_dir)
            except (DeploymentError, OSError):
                pass

        return {
            "version": str(manifest["version"]),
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
    install_parser.add_argument("--allow-downgrade", action="store_true")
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
            explicit_desktop = not args.no_desktop and (
                args.desktop_dir is not None or bool(args.exe_sha)
            )
            result = install(
                args.archive,
                args.sha,
                args.codex_root,
                exe_sha256=args.exe_sha,
                sync_desktop=not args.no_desktop,
                require_desktop=explicit_desktop,
                desktop_dir=args.desktop_dir,
                forbid_downgrade=not args.allow_downgrade,
            )
        else:
            result = rollback(
                args.codex_root,
                args.version,
                sync_desktop=not args.no_desktop,
                desktop_dir=args.desktop_dir,
            )
        print(json.dumps({"ok": True, "result": result}, ensure_ascii=False, sort_keys=True))
        return 0
    except (DeploymentError, OSError, ValueError, TypeError, SyntaxError, packaging.PackagingError) as exc:
        detail = str(exc).strip()
        err_msg = (
            f"Codex generic deployment rejected: {detail}"
            if detail
            else "Codex generic deployment rejected"
        )
        print(json.dumps({"ok": False, "error": err_msg}, ensure_ascii=False, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
