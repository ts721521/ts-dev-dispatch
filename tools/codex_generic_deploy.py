#!/usr/bin/env python3
"""Install or roll back a versioned Codex dev-dispatch release."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))

import codex_release_packaging as packaging

_HELPER_IMPORT_LOCK = threading.Lock()


def _read_bounded_bytes(path: Path, max_bytes: int = 256 * 1024) -> bytes:
    """Read a regular, non-link local file strictly bounded on the opened handle (no lstat-to-read TOCTOU)."""
    _reject_link(path)
    with path.open("rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode) or getattr(st, "st_nlink", 1) > 1 or st.st_size > max_bytes:
            raise DeploymentError(f"unsafe or oversized metadata file: {path}")
        data = fh.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise DeploymentError(f"metadata file exceeded {max_bytes} bytes: {path}")
    return data


class DeploymentError(RuntimeError):
    pass


SKILL_NAME = "ts-dev-dispatch"
PREVIOUS_SKILL_NAME = "dev-dispatch"
LEGACY_SKILL_NAME = "mb-dispatch-any"
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}\Z")
SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?\Z"
)


def _version_order_key(version: str) -> tuple:
    ver = str(version or "").strip()
    m = SEMVER_RE.fullmatch(ver)
    if not m:
        if not ver or packaging.VERSION_RE.fullmatch(ver) is None:
            raise DeploymentError(f"invalid version: {version!r}")
        # Accept legacy packaging-contract versions (e.g. "1") strictly below SemVer 2.0 releases.
        parts = tuple((0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.split(r"[._+-]+", ver) if t)
        return (0, parts)
    core = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    pre = m.group(4)
    build = m.group(5) or ""
    if not pre:
        pre_flag, pre_ids = 1, ()
    else:
        ids = []
        for tok in pre.split("."):
            if tok.isdigit():
                if len(tok) > 1 and tok.startswith("0"):
                    raise DeploymentError(f"invalid version prerelease: {version!r}")
                ids.append((0, int(tok), ""))
            else:
                ids.append((1, 0, tok))
        pre_flag, pre_ids = 0, tuple(ids)
    if not build:
        return (1, core, pre_flag, pre_ids, 0, ())
    b_ids = tuple((0, int(t), "") if t.isdigit() else (1, 0, t) for t in build.split("."))
    return (1, core, pre_flag, pre_ids, 1, b_ids)


def _canonical_user_skills_dirs(home: Path | None = None) -> set[Path]:
    home = Path.home() if home is None else home
    out: set[Path] = set()
    for name in (".codex", ".agents"):
        base = home / name
        try:
            skills = base / "skills"
            if skills.is_dir() and not skills.is_symlink():
                out.add(skills.resolve())
                continue
            if base.exists():
                real_base = base.resolve()
                real_skills = real_base / "skills"
                if real_skills.is_dir() and not real_skills.is_symlink():
                    out.add(real_skills.resolve())
        except OSError:
            continue
    return out


def resolve_user_codex_root(codex_root: Path) -> Path:
    """Allow the known ~/.agents/skills -> ~/.codex/skills layout.

    When `codex_root/skills` is a symlink whose target is a real `skills` directory
    under `.codex` or `.agents`, operate on that parent so install/status/deploy share
    one root. Other link layouts remain rejected by `_reject_link`.
    """
    root = Path(codex_root)
    skills = root / "skills"
    try:
        home = Path.home()
        default_roots = {(home / ".agents").resolve(), (home / ".codex").resolve()}
        if root.expanduser().resolve() in default_roots and skills.is_symlink():
            real = skills.resolve()
            if real in _canonical_user_skills_dirs(home) and real.is_dir():
                return real.parent
    except OSError:
        pass
    return root


def _reject_link(path: Path) -> None:
    if not path.exists() and not path.is_symlink():
        return
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or packaging._is_link_or_reparse(info):
        raise DeploymentError("Codex deployment path cannot be a link")


def _lstat_if_exists(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def _remove_directory(path: Path, parent: Path) -> None:
    if not path.exists():
        return
    _reject_link(path)
    if path.parent != parent or not path.is_dir():
        raise DeploymentError("Codex cleanup target rejected")
    shutil.rmtree(path)


def _strip_pycache(root: Path) -> None:
    for pyc in list(root.rglob("__pycache__")):
        if pyc.is_dir() and not pyc.is_symlink():
            shutil.rmtree(pyc, ignore_errors=True)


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
        data = json.loads((root / packaging.MANIFEST_NAME).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("manifest must be object")
        return data
    except (OSError, ValueError, TypeError) as exc:
        raise DeploymentError("release manifest missing") from exc


def _hash_single_file(path: Path) -> str:
    _reject_link(path)
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or getattr(st, "st_nlink", 1) > 1:
        raise DeploymentError(f"unsafe release file: {path.name}")
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _verify_release_tree(
    root: Path,
    *,
    expected_version: str | None = None,
    allow_pin: bool = False,
    ignore_pycache: bool = False,
) -> dict[str, object]:
    _reject_link(root)
    if not root.is_dir():
        raise DeploymentError(f"release tree missing: {root}")
    manifest = _manifest_from_release(root)
    try:
        manifest = packaging._validate_manifest(manifest)
    except packaging.PackagingError as exc:
        raise DeploymentError("release manifest canonical validation failed") from exc
    ver = str(manifest.get("version") or "").strip()
    if not ver or packaging.VERSION_RE.fullmatch(ver) is None:
        raise DeploymentError("invalid release version in manifest")
    if expected_version and ver != expected_version:
        raise DeploymentError(f"release version mismatch: expected {expected_version}, got {ver}")
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise DeploymentError("release manifest files missing")
    allowed_extra = {packaging.MANIFEST_NAME}
    if allow_pin:
        allowed_extra.add("build-manifest.json")

    actual_files: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(root):
        dpath = Path(dirpath)
        _reject_link(dpath)
        if ignore_pycache:
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for d in dirnames:
            _reject_link(dpath / d)
        for fn in filenames:
            if ignore_pycache and fn.endswith((".pyc", ".pyo")):
                continue
            fp = dpath / fn
            rel = fp.relative_to(root).as_posix()
            actual_files.add(rel)

    expected_set = set(files.keys())
    stray = actual_files - expected_set - allowed_extra
    if stray:
        raise DeploymentError(f"unexpected files in release tree: {sorted(stray)[:5]}")
    missing = expected_set - actual_files
    if missing:
        raise DeploymentError(f"missing files in release tree: {sorted(missing)[:5]}")

    for rel, meta in files.items():
        if isinstance(meta, dict):
            exp_hash = meta.get("sha256")
            exp_size = meta.get("size")
        else:
            exp_hash = meta
            exp_size = None
        fp = root / rel
        if not isinstance(exp_hash, str):
            raise DeploymentError(f"invalid manifest file entry: {rel}")
        if isinstance(exp_size, int) and fp.lstat().st_size != exp_size:
            raise DeploymentError(f"release file size mismatch: {rel}")
        if _hash_single_file(fp) != exp_hash:
            raise DeploymentError(f"release file hash mismatch: {rel}")
    return manifest


@contextmanager
def _deploy_lock(codex_root: Path, timeout: float = 300.0):
    codex_root.mkdir(parents=True, exist_ok=True)
    lock_path = codex_root / ".deploy.lock"
    _reject_link(lock_path)
    deadline = time.monotonic() + timeout
    with lock_path.open("a+b") as handle:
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
            except OSError:
                if time.monotonic() >= deadline:
                    raise DeploymentError(f"timed out acquiring deploy lock: {lock_path}")
                time.sleep(0.05)
        try:
            yield
        finally:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass


def _publish_release(
    release: Path, codex_root: Path, *, _prior_backup_out: list[Path] | None = None
) -> Path | None:
    """Atomically switch `skills/ts-dev-dispatch`, ALWAYS preserving prior `current` in `.backup`."""
    skills = codex_root / "skills"
    current = skills / SKILL_NAME
    staging = skills / f".{SKILL_NAME}.new"
    backup = skills / f".{SKILL_NAME}.backup"
    for path in (skills, release):
        _reject_link(path)
    if staging.exists():
        raise DeploymentError("Codex staging directory already exists")
    def _stage_ignore(src: str, names: list[str]) -> list[str]:
        ignored = [n for n in names if n == "__pycache__" or n.endswith((".pyc", ".pyo"))]
        if Path(src) == release and "build-manifest.json" in names:
            ignored.append("build-manifest.json")
        return ignored

    shutil.copytree(release, staging, ignore=_stage_ignore)
    previous: Path | None = None
    prior_backup: Path | None = None
    published = False
    try:
        _check_payload(staging)
        if _lstat_if_exists(current) is not None:
            _reject_link(current)
            if _lstat_if_exists(backup) is not None:
                _reject_link(backup)
                prior_backup = skills / f".{SKILL_NAME}.backup.prior.{os.getpid()}.{secrets.token_hex(4)}"
                os.replace(backup, prior_backup)
            os.replace(current, backup)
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
    except BaseException as orig_exc:
        if published:
            _restore_active_skill_after_failure(
                skills,
                current,
                previous,
                backup,
                [prior_backup] if prior_backup is not None else [],
                orig_exc,
            )
        else:
            if previous is not None and _lstat_if_exists(previous) is not None and _lstat_if_exists(current) is None:
                os.replace(previous, current)
            if prior_backup is not None and _lstat_if_exists(prior_backup) is not None and _lstat_if_exists(backup) is None:
                os.replace(prior_backup, backup)
        if _lstat_if_exists(staging) is not None:
            try:
                _remove_directory(staging, skills)
            except (DeploymentError, OSError):
                pass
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
    try:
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
        os.replace(legacy, target)
    except (OSError, DeploymentError):
        return {"status": "retained-move-failed", "path": str(legacy)}
    return {"status": "retired", "path": str(target)}


def _find_verified_desktop_helper(
    codex_root: Path,
    *preferred_trees: Path | None,
    trusted_tree: Path | None = None,
) -> Path | None:
    """Locate a verified `desktop_sync.py` in active/previous trees or cached skill-releases."""
    candidates: list[Path] = [p for p in preferred_trees if p is not None and p.is_dir()]
    store = codex_root / "skill-releases" / SKILL_NAME
    if store.is_dir() and not store.is_symlink():
        vers: list[tuple[tuple, Path]] = []
        for entry in store.iterdir():
            if not entry.is_dir() or entry.is_symlink() or not (entry / "pkg/mb-dispatch/scripts/desktop_sync.py").is_file():
                continue
            try:
                vers.append((_version_order_key(entry.name), entry))
            except DeploymentError:
                continue
        vers.sort(key=lambda item: item[0], reverse=True)
        candidates.extend(p for _, p in vers)

    for tree in candidates:
        script = tree / "pkg/mb-dispatch/scripts/desktop_sync.py"
        if not script.is_file():
            continue
        try:
            mf = _verify_release_tree(tree, allow_pin=True, ignore_pycache=True)
            is_trusted = trusted_tree is not None and tree == trusted_tree
            _verify_release_pins(
                codex_root,
                str(mf["version"]),
                str(mf["tree_sha256"]),
                require_tree_pin=not is_trusted,
            )
            return tree
        except (DeploymentError, OSError):
            continue
    return None


def _load_maintained_desktop_sync(helper_tree: Path | None = None):
    """Load desktop_sync from the maintained repo source (next to this deploy tool)."""
    try:
        scripts = (
            Path(__file__).resolve().parents[1]
            / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"
        )
        path = scripts / "desktop_sync.py"
        if not path.is_file() and helper_tree is not None:
            scripts = helper_tree / "pkg/mb-dispatch/scripts"
            path = scripts / "desktop_sync.py"
        if not path.is_file():
            return None
        import types
        for name in ("dispatch_lock", "dispatch_telemetry", "desktop_sync"):
            # Keep import local to avoid clobbering helper-loaded modules permanently.
            pass
        # Lightweight: exec into a throwaway module namespace.
        src = path.read_bytes()
        mod = types.ModuleType("_maintained_desktop_sync")
        mod.__file__ = str(path)
        # Ensure sibling imports resolve
        scripts_s = str(scripts)
        added = False
        if scripts_s not in sys.path:
            sys.path.insert(0, scripts_s)
            added = True
        try:
            exec(compile(src, str(path), "exec"), mod.__dict__)
            return mod
        finally:
            if added and scripts_s in sys.path:
                sys.path.remove(scripts_s)
    except Exception:
        return None


def _run_desktop_sync(
    helper_tree: Path,
    version: str,
    *,
    archive: Path | None,
    codex_root: Path,
    desktop_dir: Path | None,
    pinned_exe_sha256: str | None = None,
    expected_zip_sha256: str | None = None,
    expected_tree_sha256: str | None = None,
    allow_downgrade: bool = False,
    require_pinned: bool = False,
    retire_newer_only: bool = False,
    mutation_log: set[str] | dict[str, tuple[int, ...] | None] | None = None,
) -> dict[str, object]:
    script = helper_tree / "pkg/mb-dispatch/scripts/desktop_sync.py"
    if not script.is_file():
        return {"status": "unavailable"}
    scripts_dir = str(script.parent)
    with _HELPER_IMPORT_LOCK:
        added = False
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
            added = True
        saved_mods = {m: sys.modules.pop(m, None) for m in ("dispatch_lock", "dispatch_telemetry", "desktop_sync")}
        prev_dont_write = sys.dont_write_bytecode
        try:
            # Compile and exec verified `.py` source bytes directly (never reads `__pycache__/*.pyc`).
            sys.dont_write_bytecode = True
            import types

            for mod_name in ("dispatch_lock", "dispatch_telemetry", "desktop_sync"):
                mod_path = script.parent / f"{mod_name}.py"
                if not mod_path.is_file():
                    continue
                src_bytes = mod_path.read_bytes()
                code = compile(src_bytes, str(mod_path), "exec")
                loaded = types.ModuleType(mod_name)
                loaded.__file__ = str(mod_path)
                loaded.__package__ = ""
                sys.modules[mod_name] = loaded
                exec(code, loaded.__dict__)
            mod = sys.modules["desktop_sync"]
            return _invoke_desktop_sync_helper(
                mod,
                version,
                archive=archive,
                codex_root=codex_root,
                desktop_dir=desktop_dir,
                pinned_exe_sha256=pinned_exe_sha256,
                expected_zip_sha256=expected_zip_sha256,
                expected_tree_sha256=expected_tree_sha256,
                allow_downgrade=allow_downgrade,
                require_pinned=require_pinned,
                retire_newer_only=retire_newer_only,
                mutation_log=mutation_log,
            )
        finally:
            sys.dont_write_bytecode = prev_dont_write
            for m, prev in saved_mods.items():
                if prev is None:
                    sys.modules.pop(m, None)
                else:
                    sys.modules[m] = prev
            if added and scripts_dir in sys.path:
                sys.path.remove(scripts_dir)


def _bind_desktop_mutation_log(mod, mutation_log) -> object | None:
    if mutation_log is None or not hasattr(mod, "_DESKTOP_MUTATIONS"):
        return None
    return mod._DESKTOP_MUTATIONS.set(mutation_log)


def _desktop_entry_identity(entry) -> tuple[int, ...] | None:
    if entry is None:
        return None
    if isinstance(entry, tuple) and entry and isinstance(entry[0], tuple):
        return entry[0]
    if isinstance(entry, tuple) and entry and isinstance(entry[0], int):
        return entry
    return None


def _same_desktop_entry(current, placed) -> bool:
    return _desktop_entry_identity(current) == _desktop_entry_identity(placed)


def _is_nonregular_desktop_entry(entry) -> bool:
    return (
        isinstance(entry, tuple)
        and len(entry) == 2
        and isinstance(entry[0], tuple)
        and entry[1] is None
    )


def _invoke_desktop_sync_helper(
    mod,
    version: str,
    *,
    archive: Path | None,
    codex_root: Path,
    desktop_dir: Path | None,
    pinned_exe_sha256: str | None,
    expected_zip_sha256: str | None,
    expected_tree_sha256: str | None,
    allow_downgrade: bool,
    require_pinned: bool,
    retire_newer_only: bool,
    mutation_log: set[str] | dict[str, tuple[int, ...] | None] | None = None,
) -> dict[str, object]:
    cur_mod = mod if retire_newer_only else (_load_maintained_desktop_sync() or mod)
    tokens = []
    seen: list = []
    for item in (mod, cur_mod):
        if item is None or item in seen:
            continue
        seen.append(item)
        token = _bind_desktop_mutation_log(item, mutation_log)
        if token is not None:
            tokens.append((item, token))
    try:
        if retire_newer_only:
            return mod.retire_newer_desktop_exes(
                version,
                codex_root=codex_root,
                desktop_dir=desktop_dir,
            )
    # Mac: never run historical Windows EXE placement — go straight to .command.
        if sys.platform == "darwin" and hasattr(cur_mod, "place_macos_desktop_launcher"):
            return cur_mod.place_macos_desktop_launcher(codex_root=codex_root, desktop_dir=desktop_dir)
        res = cur_mod.sync_desktop_for_version(
            version,
            require_pinned=require_pinned,
            allow_downgrade=allow_downgrade,
            pinned_exe_sha256=pinned_exe_sha256,
            expected_zip_sha256=expected_zip_sha256,
            expected_tree_sha256=expected_tree_sha256,
            archive_path=archive,
            codex_root=codex_root,
            desktop_dir=desktop_dir,
            _already_deploy_locked=True,
        )
        # CMD fallback only for zip-only installs (no required/pinned EXE digest).
        if (
            os.name == "nt"
            and not pinned_exe_sha256
            and not require_pinned
            and res.get("status") in ("skipped", "unavailable", "no_exe_source")
            and hasattr(cur_mod, "place_windows_cmd_launcher")
        ):
            return cur_mod.place_windows_cmd_launcher(codex_root=codex_root, desktop_dir=desktop_dir)
        return res
    finally:
        for item, token in reversed(tokens):
            item._DESKTOP_MUTATIONS.reset(token)


def _file_identity(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _desktop_entry(path: Path) -> tuple[tuple[int, ...], bytes | None] | None:
    info = _lstat_if_exists(path)
    if info is None:
        return None
    identity = _file_identity(info)
    if packaging._is_link_or_reparse(info) or not stat.S_ISREG(info.st_mode):
        return identity, None
    with path.open("rb") as fh:
        if _file_identity(os.fstat(fh.fileno())) != identity:
            raise DeploymentError(f"desktop entry changed during snapshot: {path}")
        payload = fh.read()
    if _file_identity(path.lstat()) != identity:
        raise DeploymentError(f"desktop entry changed during snapshot: {path}")
    return identity, payload


def _snapshot_desktop_launchers(desktop_dir: Path) -> tuple[tuple[int, int], dict]:
    """Capture identity, bytes and permissions of managed desktop entries."""
    _reject_link(desktop_dir)
    info = desktop_dir.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise DeploymentError(f"desktop is not a directory: {desktop_dir}")
    entries = {
        path.name: _desktop_entry(path)
        for path in desktop_dir.iterdir()
        if _is_managed_desktop_launcher_name(path.name)
    }
    return (info.st_dev, info.st_ino), entries


def _is_managed_desktop_launcher_name(name: str) -> bool:
    if name in {"TS-Dispatch-Config.command", "TS-Dispatch-Config.cmd", "TS-Dispatch-Config.exe"}:
        return True
    return bool(re.fullmatch(r"TS-Dispatch-Config-v[0-9A-Za-z._+-]+\.exe", name, flags=re.IGNORECASE))


def _restore_desktop_launchers(desktop_dir: Path, before: tuple, after: tuple) -> None:
    """Undo only entries changed by placement, without following replacement links."""
    desk_id, old = before
    after_id, new = after

    def check_directory() -> None:
        _reject_link(desktop_dir)
        info = desktop_dir.lstat()
        if not stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) != desk_id or after_id != desk_id:
            raise DeploymentError(f"desktop identity changed: {desktop_dir}")

    try:
        check_directory()
    except (OSError, DeploymentError) as exc:
        raise DeploymentError(f"desktop restore failed: {exc}") from exc
    failures = []
    for name in sorted(old.keys() | new.keys()):
        prior, placed = old.get(name), new.get(name)
        if _same_desktop_entry(prior, placed):
            continue
        path = desktop_dir / name
        tmp_name = None
        try:
            check_directory()
            if _is_nonregular_desktop_entry(prior) or _is_nonregular_desktop_entry(placed):
                raise DeploymentError("refusing to restore a non-regular desktop entry")
            if not _same_desktop_entry(_desktop_entry(path), placed):
                raise DeploymentError("desktop entry identity changed after placement")
            if prior is None:
                path.unlink()
            else:
                fd, tmp_name = tempfile.mkstemp(prefix=".TS-Dispatch-restore.", suffix=".tmp", dir=desktop_dir)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(prior[1])
                    fh.flush()
                    os.fsync(fh.fileno())
                os.chmod(tmp_name, stat.S_IMODE(prior[0][2]))
                check_directory()
                if not _same_desktop_entry(_desktop_entry(path), placed):
                    raise DeploymentError("desktop entry identity changed during restore")
                os.replace(tmp_name, path)
        except (OSError, DeploymentError) as exc:
            failures.append(f"{name}: {exc}")
        finally:
            if tmp_name is not None:
                try:
                    Path(tmp_name).unlink(missing_ok=True)
                except OSError as exc:
                    failures.append(f"{name}: temporary file cleanup failed: {exc}")
    if failures:
        raise DeploymentError("desktop restore failed: " + "; ".join(failures))


def _persist_independent_tree_pin(
    codex_root: Path,
    version: str,
    *,
    tree_sha256: str,
    archive_sha256: str,
    archive_name: str | None = None,
) -> None:
    """Record an independent skill tree pin under skill-releases (ZIP-only safe)."""
    tree_h = tree_sha256.strip().lower()
    zip_h = archive_sha256.strip().lower()
    if not SHA256_HEX_RE.fullmatch(tree_h) or not SHA256_HEX_RE.fullmatch(zip_h):
        raise DeploymentError("invalid tree/archive sha256 for independent pin")
    rel_dir = codex_root / "skill-releases" / SKILL_NAME / version
    pin_path = rel_dir / "build-manifest.json"
    if rel_dir.exists():
        _reject_link(rel_dir)
    rel_dir.mkdir(parents=True, exist_ok=True)
    _reject_link(rel_dir)
    if pin_path.exists():
        _reject_link(pin_path)
    existing: dict | None = None
    if pin_path.is_file():
        try:
            existing = json.loads(_read_bounded_bytes(pin_path, 256 * 1024).decode("utf-8"))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise DeploymentError(f"corrupt build-manifest.json in {rel_dir}: {exc}") from exc
        if not isinstance(existing, dict) or str(existing.get("version") or "").strip() != version:
            raise DeploymentError(f"pinned build-manifest.json version mismatch: {pin_path}")
        sa_old = existing.get("skill_archive") if isinstance(existing.get("skill_archive"), dict) else {}
        old_tree = str(sa_old.get("tree_sha256") or "").strip().lower()
        old_zip = str(sa_old.get("sha256") or "").strip().lower()
        if old_tree and old_tree != tree_h:
            raise DeploymentError(f"existing tree pin conflicts for v{version}")
        if old_zip and old_zip != zip_h:
            raise DeploymentError(f"existing archive pin conflicts for v{version}")
    payload: dict[str, object] = dict(existing) if isinstance(existing, dict) else {"version": version}
    payload["version"] = version
    sa: dict[str, str] = {}
    if isinstance(payload.get("skill_archive"), dict):
        sa.update({k: str(v) for k, v in payload["skill_archive"].items() if isinstance(v, str)})
    sa["sha256"] = zip_h
    sa["tree_sha256"] = tree_h
    if archive_name:
        sa["filename"] = archive_name
    payload["skill_archive"] = sa
    raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    tmp = rel_dir / f".build-manifest.{os.getpid()}.tmp"
    try:
        tmp.write_bytes(raw)
        os.replace(tmp, pin_path)
    finally:
        tmp.unlink(missing_ok=True)


def _verify_release_pins(
    codex_root: Path,
    version: str,
    tree_sha256: str,
    *,
    archive_sha256: str | None = None,
    require_tree_pin: bool = False,
) -> str | None:
    """Verify locally pinned `build-manifest.json` files for `version` before caching, publishing, or running helpers."""
    expected_tree = tree_sha256.strip().lower()
    expected_zip = archive_sha256.strip().lower() if archive_sha256 else None
    seen_exe_sha: str | None = None
    seen_zip_sha: str | None = None
    seen_tree_pin = False
    for store_name in (SKILL_NAME, PREVIOUS_SKILL_NAME):
        pin_path = codex_root / "skill-releases" / store_name / version / "build-manifest.json"
        if _lstat_if_exists(pin_path) is None:
            continue
        try:
            pin_obj = json.loads(_read_bounded_bytes(pin_path, 256 * 1024).decode("utf-8"))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            raise DeploymentError(f"corrupt build-manifest.json in {pin_path.parent}: {exc}") from exc
        if not isinstance(pin_obj, dict) or str(pin_obj.get("version") or "").strip() != version:
            raise DeploymentError(f"pinned build-manifest.json version mismatch: {pin_path}")
        cfg_app = pin_obj.get("config_app")
        if cfg_app is not None:
            if not isinstance(cfg_app, dict):
                raise DeploymentError(f"invalid config_app in pinned build-manifest.json: {pin_path}")
            pin_exe = str(cfg_app.get("sha256") or "").strip().lower()
            if pin_exe:
                if not SHA256_HEX_RE.fullmatch(pin_exe):
                    raise DeploymentError(f"invalid config_app.sha256 in pinned build-manifest.json: {pin_path}")
                if seen_exe_sha is not None and seen_exe_sha != pin_exe:
                    raise DeploymentError(
                        f"conflicting pinned config_app.sha256 across release stores for v{version}"
                    )
                seen_exe_sha = pin_exe
        sa = pin_obj.get("skill_archive")
        if sa is not None:
            if not isinstance(sa, dict):
                raise DeploymentError(f"invalid skill_archive in pinned build-manifest.json: {pin_path}")
            pin_zip = str(sa.get("sha256") or "").strip().lower()
            if pin_zip:
                if not SHA256_HEX_RE.fullmatch(pin_zip):
                    raise DeploymentError(f"invalid skill_archive.sha256 in pinned build-manifest.json: {pin_path}")
                if seen_zip_sha is not None and seen_zip_sha != pin_zip:
                    raise DeploymentError(
                        f"conflicting pinned skill_archive.sha256 across release stores for v{version}"
                    )
                seen_zip_sha = pin_zip
                if expected_zip and pin_zip != expected_zip:
                    raise DeploymentError(
                        f"release archive sha256 conflicts with pinned build-manifest.json ({pin_path})"
                    )
            pin_tree = str(sa.get("tree_sha256") or "").strip().lower()
            if pin_tree:
                if pin_tree != expected_tree:
                    raise DeploymentError(
                        f"release tree_sha256 conflicts with pinned build-manifest.json ({pin_path})"
                    )
                seen_tree_pin = True
    if require_tree_pin and not seen_tree_pin:
        raise DeploymentError(f"fallback helper v{version} lacks independently pinned tree_sha256")
    return seen_exe_sha


def _installed_version_if_any(codex_root: Path, *, strict: bool = False) -> str | None:
    found_versions: list[str] = []
    for name in (SKILL_NAME, PREVIOUS_SKILL_NAME):
        active = codex_root / "skills" / name
        if _lstat_if_exists(active) is None:
            continue
        saw_error = False
        found_for_dir: str | None = None
        is_previous_name = name == PREVIOUS_SKILL_NAME
        meta_files = (packaging.MANIFEST_NAME,) if is_previous_name else (packaging.MANIFEST_NAME, "RELEASE.json")
        for fname in meta_files:
            fp = active / fname
            if _lstat_if_exists(fp) is None:
                continue
            try:
                data = json.loads(_read_bounded_bytes(fp, 256 * 1024).decode("utf-8"))
                if is_previous_name and (
                    not isinstance(data, dict)
                    or data.get("platform") != "codex"
                    or data.get("variant") != "generic"
                ):
                    continue
                ver = str(data.get("version") or "").strip() if isinstance(data, dict) else ""
                if ver:
                    _version_order_key(ver)
                    found_for_dir = ver
                    break
                saw_error = True
            except (DeploymentError, OSError, UnicodeDecodeError, ValueError):
                if not is_previous_name or (active / "pkg/mb-dispatch/WORKFLOW.md").is_file():
                    saw_error = True
                continue
        if found_for_dir is not None:
            found_versions.append(found_for_dir)
            continue
        # Fail closed if an existing managed installation is missing both MANIFEST.json and RELEASE.json,
        # while still permitting first-time adoption of a placeholder or an unrelated skill under the former name.
        if is_previous_name:
            managed_present = (active / "pkg/mb-dispatch/WORKFLOW.md").is_file()
        else:
            managed_present = (
                (active / "SKILL.md").is_file()
                or (active / "pkg").is_dir()
                or (active / "anyinit.py").is_file()
            )
        if strict and (saw_error or managed_present):
            raise DeploymentError(
                "active installation version metadata is missing or unreadable; pass --allow-downgrade to override"
            )
    if found_versions:
        return max(found_versions, key=_version_order_key)
    return None


def _restore_active_skill_after_failure(
    skills_dir: Path,
    active_skill: Path,
    previous: Path | None,
    backup_slot: Path,
    prior_baks: list[Path],
    orig_exc: BaseException,
) -> None:
    """Move failed active tree aside BEFORE cleanup so locked files never block restoring `previous`."""
    failed_slot: Path | None = None
    try:
        if _lstat_if_exists(active_skill) is not None:
            failed_slot = skills_dir / f".{SKILL_NAME}.failed.{os.getpid()}.{secrets.token_hex(4)}"
            os.replace(active_skill, failed_slot)
        if previous is not None and _lstat_if_exists(previous) is not None:
            os.replace(previous, active_skill)
            _strip_pycache(active_skill)
        if prior_baks and _lstat_if_exists(prior_baks[0]) is not None and _lstat_if_exists(backup_slot) is None:
            os.replace(prior_baks[0], backup_slot)
    except (DeploymentError, OSError) as rb_exc:
        raise DeploymentError(
            f"skill restore failed after {orig_exc}; active={active_skill}, backup={previous}, failed_tree={failed_slot}: {rb_exc}"
        ) from orig_exc
    if failed_slot is not None and _lstat_if_exists(failed_slot) is not None:
        try:
            _remove_directory(failed_slot, skills_dir)
        except (DeploymentError, OSError):
            pass


def _restore_pin_only_release(
    store: Path, version: str, release: Path, pin_only_manifest: bytes
) -> None:
    """Atomically restore an intact pin-only directory from in-memory bytes without losing `build-manifest.json`."""
    restored_pin = store / f".{version}.restorepin.{os.getpid()}"
    failed_rel = store / f".{version}.failedrel.{os.getpid()}"
    if _lstat_if_exists(restored_pin) is not None:
        _remove_directory(restored_pin, store)
    if _lstat_if_exists(failed_rel) is not None:
        _remove_directory(failed_rel, store)
    restored_pin.mkdir(parents=True, exist_ok=True)
    (restored_pin / "build-manifest.json").write_bytes(pin_only_manifest)
    os.replace(release, failed_rel)
    try:
        os.replace(restored_pin, release)
    except BaseException:
        if _lstat_if_exists(release) is None and _lstat_if_exists(failed_rel) is not None:
            os.replace(failed_rel, release)
        raise
    try:
        _remove_directory(failed_rel, store)
    except (DeploymentError, OSError):
        pass


def _install_unlocked(
    archive: Path,
    sha256: str,
    codex_root: Path,
    *,
    expected_version: str | None = None,
    exe_sha256: str | None = None,
    sync_desktop: bool = True,
    require_desktop: bool = False,
    desktop_dir: Path | None = None,
    forbid_downgrade: bool = True,
) -> dict[str, object]:
    codex_root = resolve_user_codex_root(codex_root)
    skills = codex_root / "skills"
    release_root = codex_root / "skill-releases"
    store = release_root / SKILL_NAME
    skills.mkdir(parents=True, exist_ok=True)
    release_root.mkdir(parents=True, exist_ok=True)
    for path in (codex_root, skills, release_root):
        _reject_link(path)
    store.mkdir(parents=True, exist_ok=True)
    _reject_link(store)

    if exe_sha256 is not None and not SHA256_HEX_RE.fullmatch(exe_sha256.strip().lower()):
        raise DeploymentError("invalid exe sha256")

    raw = archive.read_bytes()
    manifest, _ = packaging.audit_zip(raw, sha256)
    if manifest["platform"] != "codex" or manifest["variant"] != "generic":
        raise DeploymentError("archive is not a Codex generic release")
    version = str(manifest["version"])
    if expected_version is not None and version != expected_version:
        raise DeploymentError(f"archive version mismatch: expected {expected_version}, got {version}")
    archive_sha = hashlib.sha256(raw).hexdigest()

    cur_ver = _installed_version_if_any(codex_root, strict=forbid_downgrade)
    is_downgrade = bool(cur_ver and _version_order_key(cur_ver) > _version_order_key(version))
    if forbid_downgrade and is_downgrade:
        raise DeploymentError(
            f"refusing downgrade from {cur_ver} to {version} (pass --allow-downgrade to override)"
        )

    release = store / version
    pin_only_manifest: bytes | None = None
    _verify_release_pins(codex_root, version, str(manifest["tree_sha256"]), archive_sha256=archive_sha)
    if release.exists():
        if (release / packaging.MANIFEST_NAME).is_file():
            existing = _verify_release_tree(release, expected_version=version, allow_pin=True, ignore_pycache=True)
            if existing.get("tree_sha256") != manifest["tree_sha256"]:
                raise DeploymentError("version already exists with different content")
        else:
            # Handle a pin-only directory created by standalone `desktop_sync.py sync --version` before install.
            entries = [p.name for p in release.iterdir()] if release.is_dir() and not release.is_symlink() else []
            pin_file = release / "build-manifest.json"
            if entries != ["build-manifest.json"] or not pin_file.is_file() or pin_file.is_symlink():
                raise DeploymentError("version directory exists without a valid manifest")
            try:
                pin_raw = _read_bounded_bytes(pin_file, 256 * 1024)
                pin_obj = json.loads(pin_raw.decode("utf-8"))
            except (OSError, UnicodeDecodeError, ValueError) as exc:
                raise DeploymentError(f"corrupt build-manifest.json in {release}: {exc}") from exc
            if not isinstance(pin_obj, dict) or str(pin_obj.get("version") or "").strip() != version:
                raise DeploymentError("pinned build-manifest.json version mismatch")
            sa = pin_obj.get("skill_archive") if isinstance(pin_obj.get("skill_archive"), dict) else {}
            if sa.get("sha256") and str(sa["sha256"]).strip().lower() != archive_sha:
                raise DeploymentError("archive sha256 conflicts with existing pin")
            if sa.get("tree_sha256") and str(sa["tree_sha256"]).strip().lower() != str(manifest["tree_sha256"]).lower():
                raise DeploymentError("archive tree_sha256 conflicts with existing pin")
            pin_only_manifest = pin_raw

    created_new_release = False
    replaced_pin_only = False
    if not release.exists() or pin_only_manifest is not None:
        was_absent = not release.exists()
        extracted = store / f".{version}.extract.{os.getpid()}"
        if extracted.exists():
            _remove_directory(extracted, store)
        _, extracted = packaging.extract_verified_zip(
            raw, sha256, store, _name_factory=lambda: extracted.name
        )
        try:
            _check_payload(extracted)
            if pin_only_manifest is not None:
                (extracted / "build-manifest.json").write_bytes(pin_only_manifest)
                old_pin_dir = store / f".{version}.pinonly.{os.getpid()}"
                if old_pin_dir.exists():
                    _remove_directory(old_pin_dir, store)
                os.replace(release, old_pin_dir)
                try:
                    os.replace(extracted, release)
                    replaced_pin_only = True
                except BaseException:
                    if not release.exists() and old_pin_dir.exists():
                        os.replace(old_pin_dir, release)
                    raise
                try:
                    _remove_directory(old_pin_dir, store)
                except BaseException:
                    if _lstat_if_exists(release) is not None:
                        _restore_pin_only_release(store, version, release, pin_only_manifest)
                    raise
            else:
                os.replace(extracted, release)
                created_new_release = was_absent
        except BaseException:
            if extracted.exists():
                _remove_directory(extracted, store)
            raise

    prior_baks: list[Path] = []
    previous: Path | None = None
    published = False
    eff_desk: Path | None = None
    desk_snap = desk_after = None
    desktop_changes: dict[str, tuple[int, ...] | None] | set[str] | None = None
    try:
        previous = _publish_release(release, codex_root, _prior_backup_out=prior_baks)
        published = True
        active_skill = skills / SKILL_NAME

        desktop_info: dict[str, object] = {"status": "skipped"}
        if sync_desktop or require_desktop:
            target_has_desktop_sync = (active_skill / "pkg/mb-dispatch/scripts/desktop_sync.py").is_file()
            helper = _find_verified_desktop_helper(
                codex_root, active_skill, previous, trusted_tree=active_skill
            )
            # Resolve once using the maintained or verified bundled helper. Explicit
            # desktop requests must not silently succeed when the directory is invalid.
            cur = _load_maintained_desktop_sync(helper)
            if cur is not None and hasattr(cur, "resolve_desktop_dir"):
                eff_desk = cur.resolve_desktop_dir(desktop_dir, codex_root=codex_root)
            elif desktop_dir is not None and desktop_dir.is_dir():
                eff_desk = desktop_dir
            elif helper is not None and cur is None:
                raise DeploymentError("desktop resolver unavailable")
            if desktop_dir is not None and eff_desk is None:
                raise DeploymentError(f"desktop directory unavailable: {desktop_dir}")
            if eff_desk is None:
                desktop_info = {"status": "skipped", "reason": "desktop_unavailable"}
            else:
                desk_snap = _snapshot_desktop_launchers(eff_desk)
                desktop_changes: dict[str, tuple[int, ...] | None] = {}
                try:
                    if helper is not None:
                        desktop_info = _run_desktop_sync(
                            helper,
                            version,
                            archive=archive,
                            codex_root=codex_root,
                            desktop_dir=eff_desk,
                            pinned_exe_sha256=exe_sha256,
                            expected_zip_sha256=archive_sha,
                            expected_tree_sha256=str(manifest["tree_sha256"]),
                            allow_downgrade=is_downgrade or not forbid_downgrade,
                            retire_newer_only=is_downgrade and not target_has_desktop_sync,
                            mutation_log=desktop_changes,
                        )
                    else:
                        desktop_info = {"status": "unavailable", "reason": "no_verified_helper"}
                    # Official helpers record writes as they happen, including file
                    # identity. Names reported only in the success payload are recorded
                    # immediately as a fallback for helpers that do not journal, and
                    # never overwrite an identity already captured at write time.
                    if isinstance(desktop_changes, dict) and desktop_info.get("status") in (
                        "updated", "up_to_date", "retired_for_legacy"
                    ):
                        fallback_names: list[str] = []
                        if desktop_info.get("path"):
                            fallback_names.append(Path(str(desktop_info["path"])).name)
                        for key in ("removed_old", "removed_newer"):
                            fallback_names.extend(str(name) for name in desktop_info.get(key, []))
                        for name in fallback_names:
                            if name in desktop_changes:
                                continue
                            desktop_changes[name] = _desktop_entry_identity(_desktop_entry(eff_desk / name))
                finally:
                    desk_after = _snapshot_desktop_launchers(eff_desk)
            if (require_desktop or eff_desk is not None) and desktop_info.get("status") not in (
                "updated", "up_to_date", "retired_for_legacy"
            ):
                raise DeploymentError(f"desktop sync failed or unavailable: {desktop_info}")
        # Write independent tree pin only after desktop step succeeds (or is skipped),
        # so historical in-package desktop_sync readers that require EXE pins are not broken mid-install.
        _persist_independent_tree_pin(
            codex_root,
            version,
            tree_sha256=str(manifest["tree_sha256"]),
            archive_sha256=archive_sha,
            archive_name=Path(archive).name,
        )
    except BaseException as orig_exc:
        active_skill = skills / SKILL_NAME
        backup_slot = skills / f".{SKILL_NAME}.backup"
        skill_restore_error = None
        if published:
            try:
                _restore_active_skill_after_failure(
                    skills, active_skill, previous, backup_slot, prior_baks, orig_exc
                )
            except (DeploymentError, OSError) as rb_exc:
                skill_restore_error = rb_exc
        desktop_restore_error = None
        if eff_desk is not None and desk_snap is not None:
            try:
                if desk_after is None:
                    raise DeploymentError("desktop restore failed: placement snapshot unavailable")
                if desktop_changes is not None:
                    # Compare only names the helper actually reported mutating,
                    # using the identity recorded at write time when available.
                    names = set(desktop_changes)
                    desk_snap = (desk_snap[0], {k: v for k, v in desk_snap[1].items() if k in names})
                    if isinstance(desktop_changes, dict):
                        placed = {
                            name: identity
                            for name, identity in desktop_changes.items()
                            if identity is not None
                        }
                        desk_after = (desk_after[0], placed)
                    else:
                        desk_after = (desk_after[0], {k: v for k, v in desk_after[1].items() if k in names})
                _restore_desktop_launchers(eff_desk, desk_snap, desk_after)
            except (DeploymentError, OSError) as rb_exc:
                desktop_restore_error = rb_exc
        if skill_restore_error is not None:
            if desktop_restore_error is not None:
                raise DeploymentError(f"{skill_restore_error}; {desktop_restore_error}") from orig_exc
            raise skill_restore_error from orig_exc
        if created_new_release and _lstat_if_exists(release) is not None:
            try:
                _remove_directory(release, store)
            except (DeploymentError, OSError):
                pass
        elif replaced_pin_only and pin_only_manifest is not None and _lstat_if_exists(release) is not None:
            _restore_pin_only_release(store, version, release, pin_only_manifest)
        if desktop_restore_error is not None:
            raise DeploymentError(f"{orig_exc}; {desktop_restore_error}") from orig_exc
        raise

    # Post-commit cleanup: legacy retirement and stale backup deletion never roll back a committed install.
    retired = _retire_legacy_generic(codex_root)
    renamed = _retire_legacy_generic(codex_root, PREVIOUS_SKILL_NAME)
    if prior_baks:
        try:
            _remove_directory(prior_baks[0], skills)
        except (DeploymentError, OSError):
            pass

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
    expected_version: str | None = None,
    exe_sha256: str | None = None,
    sync_desktop: bool = True,
    require_desktop: bool = False,
    desktop_dir: Path | None = None,
    forbid_downgrade: bool = True,
    _already_locked: bool = False,
) -> dict[str, object]:
    codex_root = resolve_user_codex_root(codex_root).resolve()
    if _already_locked:
        return _install_unlocked(
            archive,
            sha256,
            codex_root,
            expected_version=expected_version,
            exe_sha256=exe_sha256,
            sync_desktop=sync_desktop,
            require_desktop=require_desktop,
            desktop_dir=desktop_dir,
            forbid_downgrade=forbid_downgrade,
        )
    with _deploy_lock(codex_root):
        return _install_unlocked(
            archive,
            sha256,
            codex_root,
            expected_version=expected_version,
            exe_sha256=exe_sha256,
            sync_desktop=sync_desktop,
            require_desktop=require_desktop,
            desktop_dir=desktop_dir,
            forbid_downgrade=forbid_downgrade,
        )


def _default_windows_desktop_dir() -> Path | None:
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        folder_id = _GUID(0xB4BFCC3A, 0xDB2C, 0x424C, (ctypes.c_ubyte * 8)(0xB0, 0x29, 0x7F, 0xE9, 0x9A, 0x87, 0xC6, 0x41))
        p_out = ctypes.c_wchar_p()
        rc = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(p_out))
        if rc == 0 and p_out.value:
            val = Path(p_out.value)
            ctypes.windll.ole32.CoTaskMemFree(p_out)
            return val
    except Exception:  # noqa: BLE001
        pass
    return Path.home() / "Desktop"


def _reject_reparse_chain(path: Path) -> None:
    """Reject any symlink or Windows reparse point along `path` or its ancestors (matches desktop_sync)."""
    cur = path
    seen: set[str] = set()
    while True:
        key = os.path.normcase(str(cur))
        if key in seen:
            break
        seen.add(key)
        st = _lstat_if_exists(cur)
        if st is not None and (stat.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & 0x400)):
            raise DeploymentError(f"unsafe link or reparse path: {cur}")
        parent = cur.parent
        if parent == cur:
            break
        cur = parent


def _is_desktop_applicable(codex_root: Path, desktop_dir: Path | None) -> bool:
    """Match desktop_sync.resolve_desktop_dir directory resolution before requiring a Desktop EXE pin."""
    if desktop_dir is not None:
        return True
    env_desk = os.environ.get("TS_DISPATCH_DESKTOP_DIR")
    if env_desk is not None:
        trimmed = env_desk.strip()
        if not trimmed or trimmed.lower() in ("off", "none", "false", "0"):
            return False
        p = Path(trimmed).expanduser()
        try:
            _reject_reparse_chain(p)
            return p.is_dir()
        except (DeploymentError, OSError):
            return False
    if os.name != "nt":
        return False
    try:
        is_def_root = os.path.normcase(str(codex_root.resolve())) == os.path.normcase(
            str((Path.home() / ".agents").resolve())
        )
        raw_ch = os.environ.get("CODEX_HOME", "").strip()
        is_def_home = (not raw_ch) or (
            os.path.normcase(str(Path(raw_ch).expanduser().resolve()))
            == os.path.normcase(str((Path.home() / ".codex").resolve()))
        )
        if not (is_def_root and is_def_home):
            return False
        desk = _default_windows_desktop_dir()
        if desk is None:
            return False
        _reject_reparse_chain(desk)
        return desk.is_dir()
    except (DeploymentError, OSError):
        return False


def rollback(
    codex_root: Path,
    version: str,
    *,
    sync_desktop: bool = True,
    desktop_dir: Path | None = None,
    _already_locked: bool = False,
) -> dict[str, object]:
    codex_root = resolve_user_codex_root(codex_root).resolve()
    if _already_locked:
        return _rollback_unlocked(
            codex_root, version, sync_desktop=sync_desktop, desktop_dir=desktop_dir
        )
    with _deploy_lock(codex_root):
        return _rollback_unlocked(
            codex_root, version, sync_desktop=sync_desktop, desktop_dir=desktop_dir
        )


def _rollback_unlocked(
    codex_root: Path,
    version: str,
    *,
    sync_desktop: bool = True,
    desktop_dir: Path | None = None,
) -> dict[str, object]:
    release: Path | None = None
    for store_name in (SKILL_NAME, PREVIOUS_SKILL_NAME):
        cand = codex_root / "skill-releases" / store_name / version
        if cand.is_dir() and (cand / packaging.MANIFEST_NAME).is_file():
            release = cand
            break
    if release is None:
        raise DeploymentError("requested rollback release is unavailable")
    manifest = _verify_release_tree(release, expected_version=version, allow_pin=True, ignore_pycache=True)
    if manifest.get("platform") != "codex" or manifest.get("variant") != "generic":
        raise DeploymentError("rollback release has the wrong platform")
    pinned_exe_sha = _verify_release_pins(codex_root, version, str(manifest["tree_sha256"]))
    target_has_desktop_sync = (release / "pkg/mb-dispatch/scripts/desktop_sync.py").is_file()
    desktop_enabled = bool(sync_desktop and _is_desktop_applicable(codex_root, desktop_dir))
    # Zip-only / launcher-only releases may lack an EXE pin; still allow platform launcher sync.
    require_pinned_exe = bool(desktop_enabled and target_has_desktop_sync and pinned_exe_sha)

    skills_dir = codex_root / "skills"
    active_skill = skills_dir / SKILL_NAME
    backup_slot = skills_dir / f".{SKILL_NAME}.backup"
    rb_prior_baks: list[Path] = []
    previous = _publish_release(release, codex_root, _prior_backup_out=rb_prior_baks)
    try:
        desktop_info: dict[str, object] = {"status": "skipped"}
        if desktop_enabled:
            retire_only = not target_has_desktop_sync
            # Never skip independent tree_sha256 checks on rollback helpers.
            # The just-published active tree may be zip-only history without a pin.
            helper = _find_verified_desktop_helper(
                codex_root, active_skill, previous, trusted_tree=None
            )
            if helper is not None:
                desktop_info = _run_desktop_sync(
                    helper,
                    version,
                    archive=None,
                    codex_root=codex_root,
                    desktop_dir=desktop_dir,
                    pinned_exe_sha256=pinned_exe_sha,
                    expected_tree_sha256=str(manifest["tree_sha256"]),
                    allow_downgrade=True,
                    require_pinned=require_pinned_exe,
                    retire_newer_only=retire_only,
                )
            elif desktop_dir is not None or target_has_desktop_sync:
                raise DeploymentError("no verified desktop_sync helper available for Desktop rollback")
            allowed_statuses = (
                ("retired_for_legacy", "skipped")
                if retire_only
                else ("updated", "up_to_date", "skipped")
            )
            if desktop_info.get("status") not in allowed_statuses:
                raise DeploymentError(f"desktop rollback failed: {desktop_info}")
            if desktop_info.get("status") == "skipped":
                if desktop_dir is not None or (
                    target_has_desktop_sync and desktop_info.get("reason") != "desktop_unavailable"
                ):
                    raise DeploymentError(f"desktop rollback failed: {desktop_info}")
    except BaseException as orig_exc:
        _restore_active_skill_after_failure(
            skills_dir, active_skill, previous, backup_slot, rb_prior_baks, orig_exc
        )
        raise

    if rb_prior_baks:
        try:
            _remove_directory(rb_prior_baks[0], skills_dir)
        except (DeploymentError, OSError):
            pass
    return {
        "version": version,
        "tree_sha256": manifest["tree_sha256"],
        "directory": str(active_skill),
        "backup": str(previous) if previous else None,
        "desktop": desktop_info,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="operation", required=True)
    install_parser = sub.add_parser("install")
    install_parser.add_argument("--archive", required=True, type=Path)
    install_parser.add_argument("--sha", required=True)
    install_parser.add_argument("--exe-sha", default=None)
    install_parser.add_argument("--codex-root", required=True, type=Path)
    install_parser.add_argument("--desktop-dir", type=Path, default=None)
    install_parser.add_argument("--no-desktop", action="store_true")
    install_parser.add_argument("--require-desktop", action="store_true")
    install_parser.add_argument("--allow-downgrade", action="store_true")
    install_parser.add_argument("--execute", action="store_true")

    rollback_parser = sub.add_parser("rollback")
    rollback_parser.add_argument("--version", required=True)
    rollback_parser.add_argument("--codex-root", required=True, type=Path)
    rollback_parser.add_argument("--desktop-dir", type=Path, default=None)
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
                require_desktop=bool(args.require_desktop),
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
        print(json.dumps({"ok": True, "result": result}, sort_keys=True))
        return 0
    except (DeploymentError, OSError, ValueError, TypeError, SyntaxError, packaging.PackagingError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
