# -*- coding: utf-8 -*-
"""Automatic versioned Desktop configurator placement and TOCTOU-free LAN release sync.

Security & consistency invariants:
1. Strict SemVer 2.0 validation & ordering (`0.1.0-dev.9 < 0.1.0-dev.32 < 0.1.0-dev.33 < 0.1.0`,
   `1.0.0-1 < 1.0.0-alpha`, build metadata `+...` ignored for precedence).
2. Version-bound `build-manifest.json` required: never trusts loose unversioned `.exe` files;
   automated paths (`anyinit.py`, `rollback`) trust only locally pinned `build-manifest.json`
   recorded inside `skill-releases/ts-dev-dispatch/<version>/` at install time.
3. Zero shell calls, zero external EXE execution, & zero SMB TOCTOU: all artifacts are copied
   into a private local temporary directory before SHA-256 + `MANIFEST.json` verification,
   written to Desktop via exclusive random temp files (`NamedTemporaryFile`), and serialized
   across processes with `desktop-sync.lock`.
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import importlib.util
import json
import os
import re
import secrets
import shutil
import stat
import sys
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
import tempfile
from pathlib import Path

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import dispatch_telemetry  # noqa: E402
from dispatch_lock import file_lock, open_verified_local_fd  # noqa: E402

RELEASES_SUBDIR = "08_正式发布"
SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?\Z"
)
DESKTOP_APP_RE = re.compile(
    r"^TS-Dispatch-Config(?:-v([0-9A-Za-z._+-]{1,48}))?\.exe\Z",
    re.IGNORECASE,
)
SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}\Z")
REPARSE_POINT = 0x400


def _lstat_if_exists(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno == errno.ENOTDIR:
            return None
        raise


def _is_link(path: Path) -> bool:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & REPARSE_POINT)


def validate_version(version: str) -> str:
    ver = str(version or "").strip()
    if ver.lower().startswith("v") and len(ver) > 1 and ver[1].isdigit():
        ver = ver[1:]
    m = SEMVER_RE.fullmatch(ver) if (ver and len(ver) <= 48 and ".." not in ver) else None
    if m is None:
        raise ValueError(f"非法版本号: {version!r}")
    prerelease = m.group(4)
    if prerelease:
        for ident in prerelease.split("."):
            if ident.isdigit() and len(ident) > 1 and ident.startswith("0"):
                raise ValueError(f"非法版本号（数字预发布标识含前导零）: {version!r}")
    return ver


def version_sort_key(version: str) -> tuple:
    """SemVer 2.0 precedence: 1.0.0-1 < 1.0.0-alpha < 1.0.0-dev.9 < 1.0.0-dev.33 < 1.0.0 == 1.0.0+b1."""
    ver = validate_version(version)
    m = SEMVER_RE.fullmatch(ver)
    assert m is not None
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    prerelease = m.group(4)
    if not prerelease:
        return (major, minor, patch, 1, ())
    pre_parts: list[tuple[int, int | str]] = []
    for ident in prerelease.split("."):
        if ident.isdigit():
            pre_parts.append((0, int(ident)))
        else:
            pre_parts.append((1, ident))
    return (major, minor, patch, 0, tuple(pre_parts))


def version_order_key(version: str) -> tuple:
    """Unified total ordering across SemVer precedence + build metadata (`+b1` < `+b2` < `+b10`)."""
    ver = validate_version(version)
    m = SEMVER_RE.fullmatch(ver)
    assert m is not None
    base_key = version_sort_key(ver)
    build_meta = m.group(5)
    if not build_meta:
        return (*base_key, 0, ())
    b_parts: list[tuple[int, int | tuple]] = []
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


def desktop_exe_name(version: str) -> str:
    return f"TS-Dispatch-Config-v{validate_version(version)}.exe"


def _sha256_file(path: Path) -> str:
    dispatch_telemetry.reject_reparse_chain(path)
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_build_manifest_bytes(raw: bytes) -> dict[str, str] | None:
    """Validate `build-manifest.json` binding version + skill_archive + config_app digests."""
    try:
        mf = json.loads(raw.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(mf, dict):
        return None
    try:
        ver = validate_version(str(mf.get("version") or ""))
    except ValueError:
        return None
    c_app = mf.get("config_app")
    s_arc = mf.get("skill_archive")
    if not isinstance(c_app, dict) or not isinstance(s_arc, dict):
        return None
    exe_sha = str(c_app.get("sha256") or "").strip().lower()
    zip_sha = str(s_arc.get("sha256") or "").strip().lower()
    tree_sha = str(s_arc.get("tree_sha256") or "").strip().lower()
    if not (
        SHA256_HEX_RE.fullmatch(exe_sha)
        and SHA256_HEX_RE.fullmatch(zip_sha)
        and SHA256_HEX_RE.fullmatch(tree_sha)
    ):
        return None
    return {
        "version": ver,
        "exe_sha256": exe_sha,
        "zip_sha256": zip_sha,
        "tree_sha256": tree_sha,
    }


def _synthesize_manifest_bytes(
    version: str, exe_sha256: str, zip_sha256: str, tree_sha256: str
) -> bytes | None:
    raw = (
        json.dumps(
            {
                "version": version,
                "config_app": {"sha256": exe_sha256.lower()},
                "skill_archive": {
                    "sha256": zip_sha256.lower(),
                    "tree_sha256": tree_sha256.lower(),
                },
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")
    return raw if parse_build_manifest_bytes(raw) is not None else None


def _read_pinned_release_manifest(
    codex_root: Path | None, version: str, *, strict_io: bool = False
) -> dict[str, str] | None:
    if codex_root is None:
        return None
    try:
        ver = validate_version(version)
    except ValueError:
        if strict_io:
            raise
        return None
    mf_path = codex_root / "skill-releases" / "ts-dev-dispatch" / ver / "build-manifest.json"
    try:
        st = _lstat_if_exists(mf_path)
    except OSError:
        if strict_io:
            raise
        return None
    if st is None:
        return None
    if (
        stat.S_ISLNK(st.st_mode)
        or bool(getattr(st, "st_file_attributes", 0) & REPARSE_POINT)
        or not stat.S_ISREG(st.st_mode)
        or st.st_nlink > 1
        or st.st_size > 8 * 1024 * 1024
    ):
        if strict_io:
            raise ValueError(f"本机固定摘要文件不安全或体积超限: {mf_path}")
        return None
    try:
        dispatch_telemetry.reject_reparse_chain(mf_path)
        raw = mf_path.read_bytes()
    except (OSError, ValueError):
        if strict_io:
            raise
        return None
    parsed = parse_build_manifest_bytes(raw)
    if parsed is not None and parsed["version"] == ver:
        return parsed
    if strict_io:
        raise ValueError(f"本机已有固定摘要 {mf_path} 内容损坏或版本不匹配，拒绝覆盖")
    return None


def _preflight_pin_write(
    codex_root: Path | None, version: str, mf_bytes: bytes | None
) -> dict[str, str] | None:
    """Read-only validation before Desktop EXE publication so failed placement never leaves a new pin."""
    if codex_root is None or not mf_bytes:
        return None
    parsed = parse_build_manifest_bytes(mf_bytes)
    if parsed is None:
        raise ValueError("待固定的构建清单格式或摘要无效")
    ver = validate_version(version)
    if parsed["version"] != ver:
        raise ValueError(f"待固定的构建清单版本 ({parsed['version']}) 与目标版本 ({ver}) 不一致")
    rel_store = codex_root / "skill-releases" / "ts-dev-dispatch" / ver
    dispatch_telemetry.reject_reparse_chain(rel_store)
    st_rel = _lstat_if_exists(rel_store)
    if st_rel is not None and (
        stat.S_ISLNK(st_rel.st_mode)
        or bool(getattr(st_rel, "st_file_attributes", 0) & REPARSE_POINT)
        or not stat.S_ISDIR(st_rel.st_mode)
    ):
        raise ValueError(f"本机技能版本缓存路径异常（符号链接或非目录）: {rel_store}")
    existing = _read_pinned_release_manifest(codex_root, ver, strict_io=True)
    if existing is not None and existing != parsed:
        raise ValueError(f"版本 {ver} 的本机固定摘要与新清单冲突，拒绝覆盖")
    pin_file = rel_store / "build-manifest.json"
    st_pin = _lstat_if_exists(pin_file)
    if st_pin is not None and (
        stat.S_ISLNK(st_pin.st_mode)
        or bool(getattr(st_pin, "st_file_attributes", 0) & REPARSE_POINT)
        or not stat.S_ISREG(st_pin.st_mode)
        or st_pin.st_nlink > 1
    ):
        raise ValueError("本机固定摘要路径不能是符号链接、硬链接或非常规文件")
    return parsed


def _atomic_write_pin(codex_root: Path | None, version: str, mf_bytes: bytes | None) -> bool:
    """Atomically write `build-manifest.json` pin after verifying no conflicting/unreadable pin exists."""
    parsed = _preflight_pin_write(codex_root, version, mf_bytes)
    if codex_root is None or not mf_bytes or parsed is None:
        return False
    ver = parsed["version"]
    existing = _read_pinned_release_manifest(codex_root, ver, strict_io=True)
    if existing is not None:
        return True
    rel_store = codex_root / "skill-releases" / "ts-dev-dispatch" / ver
    st_rel = _lstat_if_exists(rel_store)
    created_rel_store = st_rel is None
    if created_rel_store:
        rel_store.mkdir(parents=True, exist_ok=True)
        dispatch_telemetry.reject_reparse_chain(rel_store)
    pin_file = rel_store / "build-manifest.json"
    tmp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=rel_store, prefix=".build-manifest.", suffix=".tmp", delete=False
        ) as tf:
            tmp_name = tf.name
            tf.write(mf_bytes)
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(tmp_name, pin_file)
        tmp_name = ""
        return True
    except BaseException:
        if tmp_name:
            try:
                Path(tmp_name).unlink(missing_ok=True)
            except OSError:
                pass
        if created_rel_store:
            try:
                if rel_store.is_dir() and not _is_link(rel_store) and not any(rel_store.iterdir()):
                    rel_store.rmdir()
            except OSError:
                pass
        raise


def _detect_installed_version(
    codex_root: Path | None, *, strict_io: bool = False
) -> str | None:
    if codex_root is None:
        return None
    active = codex_root / "skills" / "ts-dev-dispatch"
    try:
        st_active = _lstat_if_exists(active)
    except OSError:
        if strict_io:
            raise
        return None
    if st_active is None:
        return None
    if (
        stat.S_ISLNK(st_active.st_mode)
        or bool(getattr(st_active, "st_file_attributes", 0) & REPARSE_POINT)
        or not stat.S_ISDIR(st_active.st_mode)
    ):
        if strict_io:
            raise ValueError(f"本机活动技能路径异常（符号链接或非目录）: {active}")
        return None
    valid_versions: list[str] = []
    for fname in ("RELEASE.json", "MANIFEST.json"):
        fpath = active / fname
        try:
            st_f = _lstat_if_exists(fpath)
        except OSError:
            if strict_io:
                raise
            return None
        if st_f is None:
            continue
        if (
            stat.S_ISLNK(st_f.st_mode)
            or bool(getattr(st_f, "st_file_attributes", 0) & REPARSE_POINT)
            or not stat.S_ISREG(st_f.st_mode)
            or st_f.st_nlink > 1
        ):
            if strict_io:
                raise ValueError(f"活动技能版本文件异常（符号链接、硬链接或非常规文件）: {fpath}")
            return None
        if st_f.st_size > 8 * 1024 * 1024:
            continue
        try:
            raw_text = fpath.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        except OSError:
            if strict_io:
                raise
            return None
        try:
            data = json.loads(raw_text)
            if isinstance(data, dict) and isinstance(data.get("version"), str) and data["version"].strip():
                valid_versions.append(validate_version(data["version"].strip()))
        except (ValueError, TypeError):
            continue
    if not valid_versions:
        return None
    return max(valid_versions, key=version_order_key)


def _resolve_sync_roots(
    home: Path | None, codex_root: Path | None
) -> tuple[Path, Path | None, bool]:
    """Resolve `(eff_home, eff_codex_root, isolated_without_home)`.

    When `codex_root` or `CODEX_SKILLS_ROOT` targets a non-default skills root while neither
    `home` nor `CODEX_HOME` was explicitly set, isolate `eff_home` under `eff_codex_root` so
    real `~/.codex` and real Windows Desktop are never touched.
    """
    eff_codex_root: Path | None
    if codex_root is not None:
        eff_codex_root = Path(codex_root).expanduser().resolve()
    elif os.environ.get("CODEX_SKILLS_ROOT"):
        eff_codex_root = Path(os.environ["CODEX_SKILLS_ROOT"]).expanduser().resolve()
    elif home is None and not os.environ.get("CODEX_HOME"):
        eff_codex_root = (Path.home() / ".agents").resolve()
    else:
        eff_codex_root = None

    is_nondefault_root = False
    if eff_codex_root is not None:
        try:
            default_agents = (Path.home() / ".agents").resolve()
            is_nondefault_root = os.path.normcase(str(eff_codex_root)) != os.path.normcase(
                str(default_agents)
            )
        except OSError:
            is_nondefault_root = True

    explicit_home = home is not None or bool(os.environ.get("CODEX_HOME"))
    if home is not None:
        eff_home = Path(home).expanduser()
    elif os.environ.get("CODEX_HOME"):
        eff_home = Path(os.environ["CODEX_HOME"]).expanduser()
    elif is_nondefault_root and eff_codex_root is not None:
        eff_home = eff_codex_root / ".codex-isolated"
    else:
        eff_home = Path.home() / ".codex"
    return eff_home, eff_codex_root, bool(is_nondefault_root and not explicit_home)


@contextmanager
def _desktop_sync_locks(
    eff_home: Path,
    desk: Path | None,
    *,
    lock_base_dir: Path | None = None,
):
    """Serialize across `CODEX_HOME` (or isolated `codex_root`) and target `Desktop`."""
    base = lock_base_dir if lock_base_dir is not None else eff_home
    base.mkdir(parents=True, exist_ok=True)
    lock_name = ".desktop-sync.lock" if lock_base_dir is not None else "desktop-sync.lock"
    lock_paths = [base / lock_name]
    if desk is not None:
        desk_key = hashlib.sha256(os.path.normcase(str(desk)).encode("utf-8")).hexdigest()[:16]
        parent = desk.parent if desk.parent != desk else desk
        if os.path.normcase(str(parent)) != os.path.normcase(str(base)):
            lock_paths.append(parent / f".ts-dispatch-desk-{desk_key}.lock")
    with ExitStack() as stack:
        for lp in lock_paths:
            stack.enter_context(file_lock(lp))
        yield


def _windows_known_desktop() -> Path | None:
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [
                    ("Data1", wintypes.DWORD),
                    ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8),
                ]

            folder_desktop = GUID(
                0xB4BFCC3A,
                0xDB2C,
                0x424C,
                (ctypes.c_ubyte * 8)(0xB0, 0x29, 0x7F, 0xE9, 0x9A, 0x87, 0xC6, 0x41),
            )
            ptr = ctypes.c_wchar_p()
            # KF_FLAG_DONT_VERIFY (0x4000): return configured redirected path even if network target is offline
            hr = ctypes.windll.shell32.SHGetKnownFolderPath(
                ctypes.byref(folder_desktop), 0x00004000, None, ctypes.byref(ptr)
            )
            if hr == 0 and ptr.value:
                try:
                    return Path(ptr.value)
                finally:
                    ctypes.windll.ole32.CoTaskMemFree(ptr)
        except Exception:  # noqa: BLE001
            return None
        return None
    return Path.home() / "Desktop"


def resolve_desktop_state(
    *,
    explicit_dir: Path | None = None,
    codex_root: Path | None = None,
    home: Path | None = None,
) -> tuple[Path | None, str]:
    """Return `(desktop_path, mode)` where mode is `'active' | 'disabled' | 'unreachable'`."""
    if explicit_dir is not None:
        raw_p = Path(explicit_dir).expanduser()
        try:
            dispatch_telemetry.reject_reparse_chain(raw_p)
            resolved = raw_p.resolve()
            is_ok = resolved.is_dir()
        except (OSError, ValueError):
            return None, "unreachable"
        return (resolved, "active") if is_ok else (None, "unreachable")

    env_val = os.environ.get("TS_DISPATCH_DESKTOP_DIR")
    if env_val is not None:
        trimmed = env_val.strip()
        if not trimmed or trimmed.lower() in ("off", "none", "0", "false"):
            return None, "disabled"
        raw_p = Path(trimmed).expanduser()
        try:
            dispatch_telemetry.reject_reparse_chain(raw_p)
            resolved = raw_p.resolve()
            is_ok = resolved.is_dir()
        except (OSError, ValueError):
            return None, "unreachable"
        return (resolved, "active") if is_ok else (None, "unreachable")

    if os.name != "nt":
        return None, "disabled"

    if codex_root is not None:
        try:
            default_agents = (Path.home() / ".agents").resolve()
            if os.path.normcase(str(codex_root.resolve())) != os.path.normcase(str(default_agents)):
                return None, "disabled"
        except OSError:
            return None, "disabled"

    eff_home = dispatch_telemetry._codex_home(home)
    if not dispatch_telemetry._is_default_codex_home(eff_home):
        return None, "disabled"

    desk = _windows_known_desktop()
    if desk is None:
        return None, "unreachable"
    try:
        dispatch_telemetry.reject_reparse_chain(desk)
        is_desk_dir = desk.is_dir()
    except (OSError, ValueError):
        return None, "unreachable"
    return (desk, "active") if is_desk_dir else (None, "unreachable")


def resolve_desktop_dir(
    *,
    explicit_dir: Path | None = None,
    codex_root: Path | None = None,
    home: Path | None = None,
) -> Path | None:
    return resolve_desktop_state(explicit_dir=explicit_dir, codex_root=codex_root, home=home)[0]


def inspect_desktop_apps(desktop_dir: Path | None) -> list[dict[str, str]]:
    if desktop_dir is None:
        return []
    try:
        dispatch_telemetry.reject_reparse_chain(desktop_dir)
        if not desktop_dir.is_dir():
            return []
    except (OSError, ValueError):
        return []

    found: list[dict[str, str]] = []
    try:
        for entry in sorted(desktop_dir.iterdir()):
            if not entry.is_file() or _is_link(entry):
                continue
            m = DESKTOP_APP_RE.match(entry.name)
            if not m:
                continue
            raw_ver = m.group(1)
            if raw_ver is None:
                ver_tag = "unversioned"
            else:
                try:
                    ver_tag = validate_version(raw_ver)
                except ValueError:
                    continue
            found.append({"name": entry.name, "path": str(entry), "version": ver_tag})
    except OSError:
        return []

    found.sort(
        key=lambda x: (
            version_order_key(x["version"]) if x["version"] != "unversioned" else (-1, 0, 0, 0, (), 0, ()),
            x["version"],
        ),
        reverse=True,
    )
    return found


def _parse_release_dir(rel_dir: Path) -> dict[str, object] | None:
    """Require a valid `build-manifest.json` binding version + EXE + ZIP digests."""
    if _is_link(rel_dir) or not rel_dir.is_dir():
        return None
    manifest_file = rel_dir / "build-manifest.json"
    if not manifest_file.is_file() or _is_link(manifest_file):
        return None
    try:
        if manifest_file.lstat().st_size > 8 * 1024 * 1024:
            return None
        mf_bytes = manifest_file.read_bytes()
    except OSError:
        return None
    parsed = parse_build_manifest_bytes(mf_bytes)
    if parsed is None:
        return None
    ver = parsed["version"]

    exe_file = rel_dir / "TS-Dispatch-Config.exe"
    if not exe_file.is_file() or _is_link(exe_file):
        alt = rel_dir / desktop_exe_name(ver)
        if alt.is_file() and not _is_link(alt):
            exe_file = alt
        else:
            return None

    cand_zip = rel_dir / f"ts-dev-dispatch-{ver}.zip"
    zip_file = cand_zip if (cand_zip.is_file() and not _is_link(cand_zip)) else None

    return {
        "version": ver,
        "dir": str(rel_dir),
        "manifest_bytes": mf_bytes,
        "exe_path": exe_file,
        "exe_sha256": parsed["exe_sha256"],
        "zip_path": zip_file,
        "zip_sha256": parsed["zip_sha256"],
        "tree_sha256": parsed["tree_sha256"],
    }


def discover_hub_releases(
    *,
    cfg: dict | None = None,
    home: Path | None = None,
    hub_dir: Path | None = None,
) -> list[dict[str, object]]:
    target_hub = hub_dir if hub_dir is not None else dispatch_telemetry.resolve_hub_dir(cfg, home)
    if target_hub is None:
        return []
    try:
        dispatch_telemetry.reject_reparse_chain(target_hub)
        rel_root = target_hub / RELEASES_SUBDIR
        if not rel_root.is_dir() or _is_link(rel_root):
            return []
        items: list[dict[str, object]] = []
        for sub in rel_root.iterdir():
            if sub.is_dir() and not _is_link(sub):
                parsed = _parse_release_dir(sub)
                if parsed is not None:
                    items.append(parsed)
        items.sort(
            key=lambda x: version_order_key(str(x["version"])),
            reverse=True,
        )
        return items
    except (OSError, ValueError):
        return []


def _is_inside_controlled_hub(candidate_dir: Path, target_hub: Path | None) -> bool:
    if target_hub is None:
        return False
    try:
        rel_root = (target_hub / RELEASES_SUBDIR).resolve()
        cand_res = candidate_dir.resolve()
        return cand_res.parent == rel_root or cand_res == rel_root
    except OSError:
        return False


_REPO_SOURCE_SUFFIX = (
    "platforms",
    "codex",
    "dev-dispatch",
    "source",
    "pkg",
    "mb-dispatch",
    "scripts",
    "desktop_sync.py",
)


def _has_trusted_deploy_files(cand_dir: Path) -> bool:
    for helper_name in ("codex_generic_deploy.py", "codex_release_packaging.py"):
        hp = cand_dir / helper_name
        st_h = _lstat_if_exists(hp)
        if (
            st_h is None
            or stat.S_ISLNK(st_h.st_mode)
            or bool(getattr(st_h, "st_file_attributes", 0) & REPARSE_POINT)
            or not stat.S_ISREG(st_h.st_mode)
        ):
            return False
    return True


def _resolve_trusted_deploy_dir(script_file: Path | None = None) -> Path:
    """Resolve trusted directory for `codex_generic_deploy.py` & `codex_release_packaging.py` without `sys.path` search."""
    if script_file is None:
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            raw_mp = Path(meipass)
            dispatch_telemetry.reject_reparse_chain(raw_mp)
            mp = raw_mp.resolve()
            if _has_trusted_deploy_files(mp):
                return mp
    raw_here = script_file or Path(__file__)
    dispatch_telemetry.reject_reparse_chain(raw_here)
    here = raw_here.resolve()
    bundled = here.parent
    dispatch_telemetry.reject_reparse_chain(bundled)
    if _has_trusted_deploy_files(bundled):
        return bundled
    if (
        len(here.parents) >= 8
        and tuple(p.lower() for p in here.parts[-8:]) == _REPO_SOURCE_SUFFIX
    ):
        raw_tools = here.parents[7] / "tools"
        dispatch_telemetry.reject_reparse_chain(raw_tools)
        repo_tools = raw_tools.resolve()
        if _has_trusted_deploy_files(repo_tools):
            return repo_tools
    raise ImportError("未找到受信任的部署校验模块")


def _load_one_trusted_module(mod_name: str, file_path: Path, trusted_dir: Path | None = None):
    if trusted_dir is not None:
        dispatch_telemetry.reject_reparse_chain(trusted_dir)
    dispatch_telemetry.reject_reparse_chain(file_path)
    st_raw = _lstat_if_exists(file_path)
    if (
        st_raw is None
        or stat.S_ISLNK(st_raw.st_mode)
        or bool(getattr(st_raw, "st_file_attributes", 0) & REPARSE_POINT)
        or not stat.S_ISREG(st_raw.st_mode)
        or st_raw.st_nlink > 1
    ):
        raise ImportError(f"受信任部署模块路径异常: {file_path}")
    target_file = file_path.resolve()
    if trusted_dir is not None and os.path.normcase(str(target_file.parent)) != os.path.normcase(
        str(trusted_dir.resolve())
    ):
        raise ImportError(f"受信任部署模块超出受控目录: {file_path}")
    existing = sys.modules.get(mod_name)
    if existing is not None:
        ex_file = getattr(existing, "__file__", None)
        if ex_file:
            try:
                if os.path.normcase(str(Path(ex_file).resolve())) == os.path.normcase(str(target_file)):
                    return existing
            except OSError:
                pass
    spec_key = f"_trusted_{mod_name}_{hashlib.sha256(os.path.normcase(str(target_file)).encode('utf-8')).hexdigest()[:12]}"
    cached_trusted = sys.modules.get(spec_key)
    if cached_trusted is not None:
        return cached_trusted
    try:
        vfd = open_verified_local_fd(file_path, os.O_RDONLY)
        with os.fdopen(vfd, "rb") as mfh:
            if os.fstat(mfh.fileno()).st_size > 8 * 1024 * 1024:
                raise ValueError("部署模块体积超出安全上限")
            src_bytes = mfh.read(8 * 1024 * 1024 + 1)
            if len(src_bytes) > 8 * 1024 * 1024:
                raise ValueError("部署模块体积超出安全上限")
    except (OSError, ValueError) as exc:
        raise ImportError(f"无法安全读取部署模块 {file_path}: {exc}") from exc
    spec = importlib.util.spec_from_file_location(spec_key, target_file)
    if spec is None:
        raise ImportError(f"无法创建部署模块规范: {target_file}")
    mod = importlib.util.module_from_spec(spec)
    mod.__file__ = str(target_file)
    sys.modules[spec_key] = mod
    saved_path = list(sys.path)
    try:
        exec(compile(src_bytes, str(target_file), "exec"), mod.__dict__)
    except BaseException:
        sys.modules.pop(spec_key, None)
        raise
    finally:
        sys.path[:] = saved_path
    return mod


def _load_trusted_deploy_modules(script_file: Path | None = None):
    """Load `(codex_generic_deploy, codex_release_packaging)` strictly by verified path."""
    trusted_dir = _resolve_trusted_deploy_dir(script_file)
    pkg_mod = _load_one_trusted_module(
        "codex_release_packaging", trusted_dir / "codex_release_packaging.py", trusted_dir
    )
    prev_pkg = sys.modules.get("codex_release_packaging")
    sys.modules["codex_release_packaging"] = pkg_mod
    try:
        dep_mod = _load_one_trusted_module(
            "codex_generic_deploy", trusted_dir / "codex_generic_deploy.py", trusted_dir
        )
    finally:
        if prev_pkg is None:
            sys.modules.pop("codex_release_packaging", None)
        else:
            sys.modules["codex_release_packaging"] = prev_pkg
    return dep_mod, pkg_mod


def find_verified_exe_source(
    version: str,
    *,
    expected_zip_sha256: str | None = None,
    expected_tree_sha256: str | None = None,
    pinned_exe_sha256: str | None = None,
    require_pinned: bool = False,
    strict_io: bool = False,
    archive_path: Path | None = None,
    codex_root: Path | None = None,
    cfg: dict | None = None,
    home: Path | None = None,
    hub_dir: Path | None = None,
) -> tuple[Path, str, bytes | None] | None:
    """Return `(exe_path, expected_exe_sha256, manifest_bytes)` bound to `version`."""
    ver = validate_version(version)
    pinned = _read_pinned_release_manifest(codex_root, ver, strict_io=strict_io)
    eff_pin_exe = (pinned_exe_sha256.strip().lower() if pinned_exe_sha256 else None) or (
        pinned["exe_sha256"] if pinned else None
    )
    eff_pin_zip = (expected_zip_sha256.strip().lower() if expected_zip_sha256 else None) or (
        pinned["zip_sha256"] if pinned else None
    )
    eff_pin_tree = (expected_tree_sha256.strip().lower() if expected_tree_sha256 else None) or (
        pinned["tree_sha256"] if pinned else None
    )
    if require_pinned and not eff_pin_exe:
        return None

    target_hub = hub_dir if hub_dir is not None else dispatch_telemetry.resolve_hub_dir(cfg, home)

    # 1. Sibling directory next to archive: trusted ONLY when EXE digest is explicitly confirmed/pinned
    #    OR the archive directory is itself inside ACL-controlled `<hub_dir>/08_正式发布/`!
    if archive_path is not None:
        parent = archive_path.resolve().parent
        if eff_pin_exe or _is_inside_controlled_hub(parent, target_hub):
            parsed = _parse_release_dir(parent)
            if parsed and parsed["version"] == ver:
                if (
                    (not eff_pin_zip or parsed["zip_sha256"] == eff_pin_zip)
                    and (not eff_pin_tree or parsed["tree_sha256"] == eff_pin_tree)
                    and (not eff_pin_exe or parsed["exe_sha256"] == eff_pin_exe)
                ):
                    return (
                        Path(parsed["exe_path"]),  # type: ignore[arg-type]
                        str(parsed["exe_sha256"]),
                        parsed["manifest_bytes"],  # type: ignore[return-value]
                    )

    # 2. Currently running frozen green executable (synthesizes complete manifest bytes for local pinning)
    if getattr(sys, "frozen", False):
        cur_exe = Path(sys.executable)
        if cur_exe.is_file() and not _is_link(cur_exe) and cur_exe.suffix.lower() == ".exe":
            meipass = getattr(sys, "_MEIPASS", None)
            info_json = (Path(meipass) / "bundled_release" / "release-info.json") if meipass else None
            if info_json and info_json.is_file():
                try:
                    info = json.loads(info_json.read_text(encoding="utf-8"))
                    if isinstance(info, dict) and validate_version(str(info.get("version") or "")) == ver:
                        b_zip = str(info.get("sha256") or "").strip().lower()
                        b_tree = str(info.get("tree_sha256") or "").strip().lower()
                        if (not eff_pin_zip or b_zip == eff_pin_zip) and (
                            not eff_pin_tree or b_tree == eff_pin_tree
                        ):
                            self_sha = _sha256_file(cur_exe)
                            if not eff_pin_exe or self_sha == eff_pin_exe:
                                synth_mf = _synthesize_manifest_bytes(ver, self_sha, b_zip, b_tree)
                                if synth_mf is not None:
                                    return cur_exe, self_sha, synth_mf
                except (OSError, ValueError, TypeError):
                    pass

    # 3. LAN Release Hub (`<hub_dir>/08_正式发布/v<ver>/`)
    for rel in discover_hub_releases(cfg=cfg, home=home, hub_dir=target_hub):
        if rel["version"] == ver:
            if (
                (not eff_pin_zip or rel["zip_sha256"] == eff_pin_zip)
                and (not eff_pin_tree or rel["tree_sha256"] == eff_pin_tree)
                and (not eff_pin_exe or rel["exe_sha256"] == eff_pin_exe)
            ):
                return (
                    Path(rel["exe_path"]),  # type: ignore[arg-type]
                    str(rel["exe_sha256"]),
                    rel["manifest_bytes"],  # type: ignore[return-value]
                )

    return None


def _stream_verified_backup_file(
    src_path: Path, backup_dir: Path
) -> tuple[Path, str, tuple[int, int], tuple[int, int] | None]:
    """Stream `src_path` via verified single-link fd in `1 MiB` chunks to a disk backup, returning `(bak_path, sha256, dev_ino, win_id)`."""
    fd = open_verified_local_fd(src_path, os.O_RDONLY)
    hasher = hashlib.sha256()
    bname = ""
    try:
        with os.fdopen(fd, "rb") as sfh, tempfile.NamedTemporaryFile(
            mode="wb", dir=backup_dir, prefix=f".bak-{src_path.name}.", suffix=".tmp", delete=False
        ) as bfh:
            bname = bfh.name
            fst = os.fstat(sfh.fileno())
            dev_ino = (fst.st_dev, fst.st_ino)
            win_id = _win32_fd_identity(sfh.fileno())
            for chunk in iter(lambda: sfh.read(1024 * 1024), b""):
                bfh.write(chunk)
                hasher.update(chunk)
            bfh.flush()
            os.fsync(bfh.fileno())
        return Path(bname), hasher.hexdigest(), dev_ino, win_id
    except BaseException:
        if bname:
            try:
                Path(bname).unlink(missing_ok=True)
            except OSError:
                pass
        raise


def _restore_retired_exclusively(
    old_path: Path, backup_file: Path, retired_tmp: Path | None = None
) -> str | None:
    """Restore retired `old_path` via private sibling staging WITHOUT ever unlinking `old_path`."""
    if retired_tmp is not None and retired_tmp.exists() and not _is_link(retired_tmp):
        try:
            st_ret_s = retired_tmp.lstat()
            r_dev_ino = (st_ret_s.st_dev, st_ret_s.st_ino)
        except OSError:
            r_dev_ino = None
        r_win_id: tuple[int, int] | None = None
        if os.name == "nt":
            try:
                with retired_tmp.open("rb") as rtfh:
                    r_win_id = _win32_fd_identity(rtfh.fileno())
            except OSError:
                r_win_id = None
        r_st, r_err = _place_restored_file_exclusively(retired_tmp, old_path)
        if r_st == "ok":
            return None
        if r_st == "occupied":
            return "目标路径已被其他进程新建占用，已保留新文件未覆盖"
        if r_st == "published_dirty_tmp":
            _vacate_owned_target_exclusively(
                old_path,
                placed_dev_ino=r_dev_ino,
                placed_win_id=r_win_id,
                allow_sibling_link=retired_tmp,
            )

    rname = ""
    try:
        with backup_file.open("rb") as bfh, tempfile.NamedTemporaryFile(
            mode="wb",
            dir=old_path.parent,
            prefix=f".{old_path.name}.rest.",
            suffix=".tmp",
            delete=False,
        ) as rf:
            rname = rf.name
            for chunk in iter(lambda: bfh.read(1024 * 1024), b""):
                rf.write(chunk)
            rf.flush()
            os.fsync(rf.fileno())
            st_rf = os.fstat(rf.fileno())
            win_rf = _win32_fd_identity(rf.fileno())
        p_st, p_err = _place_restored_file_exclusively(Path(rname), old_path)
        if p_st == "ok":
            rname = ""
            if retired_tmp is not None:
                try:
                    retired_tmp.unlink(missing_ok=True)
                except OSError:
                    pass
            return None
        if p_st == "published_dirty_tmp":
            _vacate_owned_target_exclusively(
                old_path,
                placed_dev_ino=(st_rf.st_dev, st_rf.st_ino),
                placed_win_id=win_rf,
                allow_sibling_link=Path(rname),
            )
            return f"恢复临时文件清理失败: {p_err}"
        if p_st == "occupied":
            return "目标路径已被其他进程新建占用，已保留新文件未覆盖"
        return p_err or "恢复目标文件失败"
    except OSError as exc:
        return str(exc)
    finally:
        if rname:
            try:
                Path(rname).unlink(missing_ok=True)
            except OSError:
                pass


def _copy_bounded_file(src_path: Path, dst_path: Path, *, max_bytes: int) -> str:
    """Stream-copy `src_path -> dst_path` enforcing `max_bytes` BEFORE and DURING copy, returning sha256."""
    dispatch_telemetry.reject_reparse_chain(src_path)
    hasher = hashlib.sha256()
    total = 0
    with src_path.open("rb") as sfh:
        st_s = os.fstat(sfh.fileno())
        if st_s.st_size > max_bytes:
            raise ValueError(f"文件体积超出安全上限 ({max_bytes} bytes): {src_path.name}")
        with dst_path.open("wb") as dfh:
            for chunk in iter(lambda: sfh.read(1024 * 1024), b""):
                total += len(chunk)
                if total > max_bytes:
                    raise ValueError(f"文件体积超出安全上限 ({max_bytes} bytes): {src_path.name}")
                dfh.write(chunk)
                hasher.update(chunk)
            dfh.flush()
            os.fsync(dfh.fileno())
    return hasher.hexdigest()


def _win32_extended_path(path: Path) -> str:
    raw = os.path.abspath(str(path))
    if raw.startswith("\\\\?\\"):
        return raw
    if raw.startswith("\\\\"):
        return "\\\\?\\UNC\\" + raw[2:]
    return "\\\\?\\" + raw


def _win32_handle_identity(handle_val: int) -> tuple[tuple[int, int] | None, int, bool]:
    """Return `((vol_serial, file_index) | None, nlinks, is_unsafe)` for an open Win32 HANDLE."""
    if os.name != "nt":
        return None, 0, True
    import ctypes
    from ctypes import wintypes

    class _BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("dwFileAttributes", wintypes.DWORD),
            ("ftCreationTime", wintypes.FILETIME),
            ("ftLastAccessTime", wintypes.FILETIME),
            ("ftLastWriteTime", wintypes.FILETIME),
            ("dwVolumeSerialNumber", wintypes.DWORD),
            ("nFileSizeHigh", wintypes.DWORD),
            ("nFileSizeLow", wintypes.DWORD),
            ("nNumberOfLinks", wintypes.DWORD),
            ("nFileIndexHigh", wintypes.DWORD),
            ("nFileIndexLow", wintypes.DWORD),
        ]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    k32.GetFileInformationByHandle.restype = wintypes.BOOL
    info = _BY_HANDLE_FILE_INFORMATION()
    if not k32.GetFileInformationByHandle(wintypes.HANDLE(handle_val), ctypes.byref(info)):
        return None, 0, True
    is_reparse = bool(info.dwFileAttributes & REPARSE_POINT)
    is_dir = bool(info.dwFileAttributes & 0x10)
    f_idx = (int(info.nFileIndexHigh) << 32) | int(info.nFileIndexLow)
    if is_reparse or is_dir or f_idx == 0:
        return None, int(info.nNumberOfLinks), True
    return (int(info.dwVolumeSerialNumber), f_idx), int(info.nNumberOfLinks), False


def _win32_fd_identity(fd: int) -> tuple[int, int] | None:
    if os.name != "nt":
        return None
    import msvcrt

    ident, nlinks, unsafe = _win32_handle_identity(msvcrt.get_osfhandle(fd))
    if unsafe or nlinks != 1:
        return None
    return ident


def _vacate_owned_target_exclusively(
    target: Path,
    *,
    placed_dev_ino: tuple[int, int] | None,
    placed_win_id: tuple[int, int] | None,
    keep_vacated_at: Path | None = None,
    allow_sibling_link: Path | None = None,
) -> tuple[str, str | None]:
    """Vacate `target` ONLY if it still has our expected file identity; never touch a concurrent file."""
    sibling_verified = False
    if allow_sibling_link is not None:
        try:
            st_sib = allow_sibling_link.lstat()
            if not stat.S_ISLNK(st_sib.st_mode) and stat.S_ISREG(st_sib.st_mode):
                if os.name == "nt" and placed_win_id is not None:
                    with allow_sibling_link.open("rb") as sfh:
                        import msvcrt

                        sib_id, _, sib_unsafe = _win32_handle_identity(
                            msvcrt.get_osfhandle(sfh.fileno())
                        )
                        sibling_verified = (not sib_unsafe) and (sib_id == placed_win_id)
                elif placed_dev_ino is not None and placed_dev_ino[1]:
                    sibling_verified = (st_sib.st_dev, st_sib.st_ino) == placed_dev_ino
        except OSError:
            sibling_verified = False

    if os.name == "nt":
        if placed_win_id is None:
            return "uncertain", "missing Windows file identity"
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.SetFileInformationByHandle.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        k32.SetFileInformationByHandle.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL

        invalid_handle = ctypes.c_void_p(-1).value
        # DELETE (0x10000) | FILE_READ_ATTRIBUTES (0x80), share R|W|D (7), OPEN_EXISTING (3), OPEN_REPARSE_POINT (0x200000)
        h = k32.CreateFileW(str(target), 0x00010080, 7, None, 3, 0x00200000, None)
        if h is None or h in (0, -1, invalid_handle):
            err = ctypes.get_last_error()
            if err in (2, 3):
                return "absent", None
            if err in (5, 32):
                return "locked", str(ctypes.WinError(err))
            return "uncertain", str(ctypes.WinError(err))

        vacate_tmp = (
            keep_vacated_at
            if keep_vacated_at is not None
            else (target.parent / f".{target.name}.vacate.{os.getpid()}.{secrets.token_hex(4)}.tmp")
        )
        try:
            vacate_tmp.unlink(missing_ok=True)
        except OSError:
            pass
        renamed_ok = False
        try:
            cur_id, nlinks, unsafe = _win32_handle_identity(h)
            if unsafe or cur_id is None:
                return "foreign", None
            if cur_id != placed_win_id:
                return "foreign", None
            allowed_links = (1, 2) if sibling_verified else (1,)
            if nlinks not in allowed_links:
                return "uncertain", "unexpected hardlink count on desktop target"

            dst_nt = _win32_extended_path(vacate_tmp)
            name_bytes = dst_nt.encode("utf-16-le")
            off_len = ctypes.sizeof(ctypes.c_void_p) * 2
            hdr_size = off_len + ctypes.sizeof(wintypes.DWORD)
            buf = ctypes.create_string_buffer(hdr_size + len(name_bytes) + 2)
            ctypes.memset(buf, 0, len(buf))
            wintypes.DWORD.from_buffer(buf, off_len).value = len(name_bytes)
            ctypes.memmove(ctypes.addressof(buf) + hdr_size, name_bytes, len(name_bytes))
            if not k32.SetFileInformationByHandle(wintypes.HANDLE(h), 3, ctypes.byref(buf), len(buf)):
                err = ctypes.get_last_error()
                if err in (5, 32):
                    return "locked", str(ctypes.WinError(err))
                return "uncertain", str(ctypes.WinError(err))
            renamed_ok = True
        finally:
            k32.CloseHandle(wintypes.HANDLE(h))
        if renamed_ok and keep_vacated_at is None:
            try:
                vacate_tmp.unlink(missing_ok=True)
            except OSError:
                pass
        return "vacated", None

    if placed_dev_ino is None or not placed_dev_ino[1]:
        return "uncertain", "missing placed file identity"
    claim_tmp = (
        keep_vacated_at
        if keep_vacated_at is not None
        else (target.parent / f".{target.name}.claim.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    )
    kept_claim = False
    try:
        claim_tmp.unlink(missing_ok=True)
        os.replace(target, claim_tmp)
    except FileNotFoundError:
        return "absent", None
    except PermissionError as exc:
        return "locked", str(exc)
    except OSError as exc:
        return "uncertain", str(exc)
    try:
        st_c = claim_tmp.lstat()
        allowed_posix_links = (1, 2) if sibling_verified else (1,)
        if (
            not stat.S_ISLNK(st_c.st_mode)
            and (st_c.st_dev, st_c.st_ino) == placed_dev_ino
            and st_c.st_nlink in allowed_posix_links
        ):
            kept_claim = keep_vacated_at is not None
            return "vacated", None
        if not stat.S_ISLNK(st_c.st_mode):
            r_st, _ = _place_restored_file_exclusively(claim_tmp, target)
            if r_st == "ok":
                kept_claim = False
                return "foreign", None
        kept_claim = True
        return "uncertain", f"unexpected target preserved at {claim_tmp}"
    except PermissionError as exc:
        kept_claim = True
        return "locked", str(exc)
    except OSError as exc:
        kept_claim = True
        return "uncertain", str(exc)
    finally:
        if not kept_claim:
            try:
                claim_tmp.unlink(missing_ok=True)
            except OSError:
                pass


def _place_restored_file_exclusively(restore_tmp: Path, target: Path) -> tuple[str, str | None]:
    """Place `restore_tmp` at `target` WITHOUT overwriting any concurrent file (`'ok' | 'occupied' | 'permission' | 'published_dirty_tmp' | 'error'`)."""
    try:
        os.link(restore_tmp, target)
    except FileExistsError:
        return "occupied", None
    except PermissionError as perm_exc:
        return "permission", str(perm_exc)
    except OSError as link_exc:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.MoveFileExW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
            k32.MoveFileExW.restype = wintypes.BOOL
            # Flags = 0 (NO MOVEFILE_REPLACE_EXISTING): never overwrites an existing target!
            if k32.MoveFileExW(str(restore_tmp), str(target), 0):
                return "ok", None
            err = ctypes.get_last_error()
            if err in (80, 183):
                return "occupied", None
            if err in (5, 32):
                return "permission", str(ctypes.WinError(err))
            return "error", str(ctypes.WinError(err))
        return "error", str(link_exc)

    # `target` IS now published via `os.link`; handle temporary-name cleanup separately!
    last_unlk_err: OSError | None = None
    for _ in range(3):
        try:
            restore_tmp.unlink(missing_ok=True)
            return "ok", None
        except OSError as unlk_exc:
            last_unlk_err = unlk_exc
    return "published_dirty_tmp", str(last_unlk_err)


def _compensate_placed_target(
    target: Path,
    backup_file: Path | None,
    *,
    placed_dev_ino: tuple[int, int] | None,
    placed_win_id: tuple[int, int] | None,
    desktop_dir: Path | None,
    prior_vacate: Path | None = None,
) -> str | None:
    """Restore or remove `target` establishing ownership AT the destructive step and never clobbering concurrent files."""
    rname = ""
    try:
        v_state, v_err = _vacate_owned_target_exclusively(
            target, placed_dev_ino=placed_dev_ino, placed_win_id=placed_win_id
        )
        if v_state == "foreign":
            if backup_file is not None:
                src_hint = _stage_desktop_salvage_from_file(target.name, backup_file, desktop_dir)
                return (
                    f"桌面目标文件 {target} 已被其他进程替换，已保留该新文件并将原备份另存于：{src_hint}"
                )
            return None
        if v_state in ("uncertain", "locked"):
            if backup_file is not None:
                src_hint = _stage_desktop_salvage_from_file(target.name, backup_file, desktop_dir)
                return (
                    f"原桌面文件 {target} 归属无法确认，已保留当前文件未覆盖（{v_err}；可用恢复来源：{src_hint}）"
                )
            return f"未完成投放的桌面文件 {target} 回退清理失败（{v_err}）"

        if backup_file is None and prior_vacate is None:
            return None

        if prior_vacate is not None and prior_vacate.exists() and not _is_link(prior_vacate):
            try:
                st_pv = prior_vacate.lstat()
                pv_dev_ino: tuple[int, int] | None = (st_pv.st_dev, st_pv.st_ino)
            except OSError:
                pv_dev_ino = None
            pv_win_id: tuple[int, int] | None = None
            if os.name == "nt":
                try:
                    with prior_vacate.open("rb") as pvfh:
                        pv_win_id = _win32_fd_identity(pvfh.fileno())
                except OSError:
                    pv_win_id = None
            pv_state, pv_err = _place_restored_file_exclusively(prior_vacate, target)
            if pv_state == "ok":
                return None
            if pv_state == "occupied":
                if backup_file is not None:
                    src_hint = _stage_desktop_salvage_from_file(target.name, backup_file, desktop_dir)
                    return (
                        f"桌面目标路径 {target} 已被其他进程并发新建占用，已保留该新文件并将原备份另存于：{src_hint}"
                    )
                return f"桌面目标路径 {target} 已被其他进程并发新建占用"
            if pv_state == "published_dirty_tmp":
                _vacate_owned_target_exclusively(
                    target,
                    placed_dev_ino=pv_dev_ino,
                    placed_win_id=pv_win_id,
                    allow_sibling_link=prior_vacate,
                )

        if backup_file is None:
            return f"原桌面文件 {target} 恢复失败"

        with backup_file.open("rb") as bfh, tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.restore.",
            suffix=".tmp",
            delete=False,
        ) as rf:
            rname = rf.name
            for chunk in iter(lambda: bfh.read(1024 * 1024), b""):
                rf.write(chunk)
            rf.flush()
            os.fsync(rf.fileno())
            st_rf_c = os.fstat(rf.fileno())
            win_rf_c = _win32_fd_identity(rf.fileno())

        p_state, p_err = _place_restored_file_exclusively(Path(rname), target)
        if p_state == "ok":
            rname = ""
            return None
        if p_state == "published_dirty_tmp":
            _vacate_owned_target_exclusively(
                target,
                placed_dev_ino=(st_rf_c.st_dev, st_rf_c.st_ino),
                placed_win_id=win_rf_c,
                allow_sibling_link=Path(rname),
            )
        src_hint = _stage_desktop_salvage_from_file(target.name, backup_file, desktop_dir)
        if p_state == "occupied":
            return (
                f"桌面目标路径 {target} 已被其他进程并发新建占用，已保留该新文件并将原备份另存于：{src_hint}"
            )
        return f"原桌面文件 {target} 恢复失败（{p_err}；可用恢复来源：{src_hint}）"
    except OSError as exc:
        if backup_file is not None:
            src_hint = _stage_desktop_salvage_from_file(target.name, backup_file, desktop_dir)
            return f"原桌面文件 {target} 恢复失败（{exc}；可用恢复来源：{src_hint}）"
        return f"未完成投放的桌面文件 {target} 回退清理失败（{exc}）"
    finally:
        if rname:
            try:
                Path(rname).unlink(missing_ok=True)
            except OSError:
                pass


def _stage_desktop_salvage_from_file(
    name: str, backup_file: Path, desktop_dir: Path | None = None
) -> str:
    m = DESKTOP_APP_RE.match(name)
    ver_hint = m.group(1) if (m and m.group(1)) else "latest"
    cmd_hint = f"08_正式发布/v{ver_hint}/TS-Dispatch-Config.exe（或运行 desktop_sync.py sync --version {ver_hint}）"
    cand_dirs: list[Path] = []
    if desktop_dir is not None and desktop_dir.parent != desktop_dir:
        cand_dirs.append(desktop_dir.parent / ".ts-dispatch-salvage")
    if os.environ.get("CODEX_HOME"):
        cand_dirs.append(Path(os.environ["CODEX_HOME"]).expanduser() / "desktop-salvage")
    cand_dirs.append(Path(tempfile.gettempdir()))
    for s_dir in cand_dirs:
        sname = ""
        try:
            s_dir.mkdir(parents=True, exist_ok=True)
            with backup_file.open("rb") as bfh, tempfile.NamedTemporaryFile(
                mode="wb", dir=s_dir, prefix=f"salvage-{name}-", suffix=".exe", delete=False
            ) as sf:
                sname = sf.name
                for chunk in iter(lambda: bfh.read(1024 * 1024), b""):
                    sf.write(chunk)
                sf.flush()
                os.fsync(sf.fileno())
            return f"{sname} 或 {cmd_hint}"
        except OSError:
            if sname:
                try:
                    Path(sname).unlink(missing_ok=True)
                except OSError:
                    pass
            continue
    return cmd_hint


def place_versioned_desktop_exe(
    source_exe: Path,
    expected_sha256: str,
    version: str,
    desktop_dir: Path,
    *,
    allow_downgrade: bool = False,
    post_place_hook: Callable[[], None] | None = None,
) -> dict[str, object]:
    """Stream-copy `source_exe` via exclusive temp file, prune older versions with disk-backed backups, and run `post_place_hook`."""
    ver = validate_version(version)
    exp_sha = expected_sha256.strip().lower()
    if not SHA256_HEX_RE.fullmatch(exp_sha):
        raise ValueError("缺少有效的 EXE SHA-256 校验值")
    dispatch_telemetry.reject_reparse_chain(desktop_dir)
    if not desktop_dir.is_dir():
        raise ValueError(f"桌面目录不可用: {desktop_dir}")
    dispatch_telemetry.reject_reparse_chain(source_exe)

    target_name = desktop_exe_name(ver)
    target = desktop_dir / target_name
    if _is_link(target):
        raise ValueError("桌面目标路径不能是符号链接")

    with tempfile.TemporaryDirectory(prefix="ts-desk-rb-") as rb_raw:
        rb_dir = Path(rb_raw)
        target_bak_file: Path | None = None
        orig_tgt_dev_ino: tuple[int, int] | None = None
        orig_tgt_win_id: tuple[int, int] | None = None
        st_tgt_init = _lstat_if_exists(target)
        if st_tgt_init is not None:
            if (
                stat.S_ISLNK(st_tgt_init.st_mode)
                or bool(getattr(st_tgt_init, "st_file_attributes", 0) & REPARSE_POINT)
                or not stat.S_ISREG(st_tgt_init.st_mode)
            ):
                raise ValueError("桌面目标路径不能是符号链接或非常规文件")
            (
                target_bak_file,
                existing_sha,
                orig_tgt_dev_ino,
                orig_tgt_win_id,
            ) = _stream_verified_backup_file(target, rb_dir)
        else:
            existing_sha = ""

        copied = False
        placed_dev_ino: tuple[int, int] | None = None
        placed_win_id: tuple[int, int] | None = None
        prior_vacate: Path | None = None
        try:
            if target_bak_file is not None and existing_sha == exp_sha:
                copied = False
            else:
                tmp_path: Path | None = None
                try:
                    hasher = hashlib.sha256()
                    with source_exe.open("rb") as src_fh, tempfile.NamedTemporaryFile(
                        mode="wb",
                        dir=desktop_dir,
                        prefix=f".{target_name}.",
                        suffix=".tmp",
                        delete=False,
                    ) as tmp_fh:
                        tmp_path = Path(tmp_fh.name)
                        for chunk in iter(lambda: src_fh.read(1024 * 1024), b""):
                            tmp_fh.write(chunk)
                            hasher.update(chunk)
                        tmp_fh.flush()
                        os.fsync(tmp_fh.fileno())
                        tmp_st = os.fstat(tmp_fh.fileno())
                        tmp_win_id = _win32_fd_identity(tmp_fh.fileno())
                    if hasher.hexdigest() != exp_sha:
                        raise ValueError("源配置程序 SHA-256 校验失败，拒绝投放桌面")
                    if _is_link(target):
                        raise ValueError("桌面目标路径不能是符号链接")

                    if target_bak_file is None:
                        p_st, p_err = _place_restored_file_exclusively(tmp_path, target)
                        if p_st == "ok":
                            tmp_path = None
                        elif p_st == "published_dirty_tmp":
                            v_dirty_st, v_dirty_err = _vacate_owned_target_exclusively(
                                target,
                                placed_dev_ino=(tmp_st.st_dev, tmp_st.st_ino),
                                placed_win_id=tmp_win_id,
                                allow_sibling_link=tmp_path,
                            )
                            if v_dirty_st not in ("vacated", "absent", "foreign"):
                                raise OSError(
                                    f"桌面临时文件清理失败（{p_err}），且回退未完成目标文件失败（{v_dirty_err}）"
                                )
                            raise PermissionError(f"桌面临时文件清理无权限，已撤回未完成投放: {p_err}")
                        elif p_st == "occupied":
                            raise ValueError(
                                f"桌面目标文件 {target} 在投放期间被其他进程并发创建，已保留该新文件未覆盖"
                            )
                        elif p_st == "permission":
                            raise PermissionError(f"桌面目标文件投放无权限: {p_err}")
                        else:
                            raise OSError(f"桌面目标文件投放失败: {p_err}")
                    else:
                        prior_vacate = (
                            desktop_dir
                            / f".{target_name}.prior.{os.getpid()}.{secrets.token_hex(4)}.tmp"
                        )
                        v_st, v_err = _vacate_owned_target_exclusively(
                            target,
                            placed_dev_ino=orig_tgt_dev_ino,
                            placed_win_id=orig_tgt_win_id,
                            keep_vacated_at=prior_vacate,
                        )
                        if v_st in ("foreign", "absent"):
                            prior_vacate = None
                            raise ValueError(
                                f"桌面目标文件 {target} 在备份后被其他进程修改或替换，已中止覆盖并保留当前文件"
                            )
                        if v_st == "locked":
                            prior_vacate = None
                            raise PermissionError(
                                f"桌面配置程序 {target.name} 正在运行或被占用，请先关闭后再更新（{v_err}）"
                            )
                        if v_st != "vacated":
                            prior_vacate = None
                            raise OSError(f"桌面目标文件 {target} 状态无法确认，已中止覆盖: {v_err}")

                        p_st, p_err = _place_restored_file_exclusively(tmp_path, target)
                        if p_st == "ok":
                            tmp_path = None
                            # Keep `prior_vacate` parked until placement verification AND `post_place_hook` commit!
                        elif p_st == "published_dirty_tmp":
                            _vacate_owned_target_exclusively(
                                target,
                                placed_dev_ino=(tmp_st.st_dev, tmp_st.st_ino),
                                placed_win_id=tmp_win_id,
                                allow_sibling_link=tmp_path,
                            )
                            r_st, _ = _place_restored_file_exclusively(prior_vacate, target)
                            if r_st == "ok":
                                prior_vacate = None
                                raise PermissionError(f"桌面临时文件清理失败，已恢复原桌面文件: {p_err}")
                            src_hint = _stage_desktop_salvage_from_file(
                                target.name, target_bak_file, desktop_dir
                            )
                            raise OSError(
                                f"桌面临时文件清理失败（{p_err}；可用恢复来源：{src_hint}）"
                            )
                        elif p_st == "occupied":
                            src_hint = _stage_desktop_salvage_from_file(
                                target.name, target_bak_file, desktop_dir
                            )
                            raise ValueError(
                                f"桌面目标路径 {target} 已被其他进程并发占用，已保留该新文件并将原备份另存于：{src_hint}"
                            )
                        else:
                            r_st, _ = _place_restored_file_exclusively(prior_vacate, target)
                            if r_st == "ok":
                                prior_vacate = None
                                if p_st == "permission":
                                    raise PermissionError(f"桌面目标文件替换无权限，已恢复原文件: {p_err}")
                                raise OSError(f"桌面目标文件替换失败，已恢复原文件: {p_err}")
                            src_hint = _stage_desktop_salvage_from_file(
                                target.name, target_bak_file, desktop_dir
                            )
                            raise OSError(
                                f"桌面目标文件替换失败（{p_err}；可用恢复来源：{src_hint}）"
                            )

                    try:
                        ver_fd = open_verified_local_fd(target, os.O_RDONLY)
                        try:
                            tgt_st = os.fstat(ver_fd)
                            tgt_win_id = _win32_fd_identity(ver_fd)
                            if (
                                (
                                    tmp_st.st_ino
                                    and tgt_st.st_ino
                                    and (tmp_st.st_dev, tmp_st.st_ino) != (tgt_st.st_dev, tgt_st.st_ino)
                                )
                                or (tmp_win_id is not None and tgt_win_id != tmp_win_id)
                            ):
                                raise ValueError("桌面目标文件身份发生变化，拒绝继续")
                            placed_dev_ino = (tgt_st.st_dev, tgt_st.st_ino)
                            placed_win_id = tgt_win_id
                        finally:
                            os.close(ver_fd)
                    except BaseException as id_exc:
                        # Once identity is lost, `target` belongs to another concurrent process — NEVER unlink or overwrite it!
                        if target_bak_file is not None:
                            src_hint = _stage_desktop_salvage_from_file(target.name, target_bak_file, desktop_dir)
                            raise ValueError(
                                f"{id_exc}（已保留桌面当前并发替换文件 {target} 未覆盖；原版本备份已另存于：{src_hint}）"
                            ) from id_exc
                        raise ValueError(
                            f"{id_exc}（已保留桌面当前并发替换文件 {target} 未删除）"
                        ) from id_exc
                    copied = True
                finally:
                    if tmp_path is not None:
                        try:
                            tmp_path.unlink(missing_ok=True)
                        except OSError:
                            pass

            target_key = version_order_key(ver)
            removed: list[str] = []
            removed_backups: list[tuple[Path, Path, Path | None]] = []
            deferred: list[str] = []

            def _revert_desktop_changes() -> list[str]:
                failures: list[str] = []
                if copied:
                    err_tgt = _compensate_placed_target(
                        target,
                        target_bak_file,
                        placed_dev_ino=placed_dev_ino,
                        placed_win_id=placed_win_id,
                        desktop_dir=desktop_dir,
                        prior_vacate=prior_vacate,
                    )
                    if err_tgt is not None:
                        failures.append(err_tgt)
                for old_path, old_bak_file, ret_tmp in reversed(removed_backups):
                    err_old = _restore_retired_exclusively(old_path, old_bak_file, ret_tmp)
                    if ret_tmp is not None:
                        try:
                            ret_tmp.unlink(missing_ok=True)
                        except OSError:
                            pass
                    if err_old is not None:
                        src_hint = _stage_desktop_salvage_from_file(old_path.name, old_bak_file, desktop_dir)
                        failures.append(f"已删除桌面程序 {old_path} 补偿恢复失败（{err_old}；可用恢复来源：{src_hint}）")
                return failures

            try:
                for item in sorted(desktop_dir.iterdir(), key=lambda p: p.name.casefold()):
                    if item.name.casefold() == target_name.casefold():
                        continue
                    # Filter by filename regex FIRST so unrelated Desktop entries never get stat()ed!
                    m = DESKTOP_APP_RE.match(item.name)
                    if not m:
                        continue
                    other_raw = m.group(1)
                    is_newer = False
                    if other_raw is not None:
                        try:
                            other_key = version_order_key(other_raw)
                        except ValueError:
                            continue
                        is_newer = other_key > target_key
                        # Never remove a newer version on ordinary concurrent sync; allow on explicit rollback
                        if not allow_downgrade and is_newer:
                            continue
                    try:
                        st_item = item.lstat()
                    except FileNotFoundError:
                        continue
                    except OSError as exc:
                        if allow_downgrade and is_newer:
                            raise OSError(f"无法读取高版本桌面程序状态 {item.name}: {exc}") from exc
                        deferred.append(item.name)
                        continue
                    if (
                        stat.S_ISLNK(st_item.st_mode)
                        or (getattr(st_item, "st_file_attributes", 0) & 0x400)
                        or not stat.S_ISREG(st_item.st_mode)
                    ):
                        continue
                    # NEVER retire `item` without first persisting a verified disk backup AND handle-verified vacate!
                    try:
                        item_bak_file, _, item_dev_ino, item_win_id = _stream_verified_backup_file(item, rb_dir)
                    except (OSError, ValueError) as exc:
                        if allow_downgrade and is_newer:
                            raise type(exc)(f"无法核验或备份高版本桌面程序 {item.name}: {exc}") from exc
                        deferred.append(item.name)
                        continue
                    ret_tmp = desktop_dir / f".retired-{item.name}.{os.getpid()}.{len(removed_backups)}.tmp"
                    v_item_st, v_item_err = _vacate_owned_target_exclusively(
                        item,
                        placed_dev_ino=item_dev_ino,
                        placed_win_id=item_win_id,
                        keep_vacated_at=ret_tmp,
                    )
                    if v_item_st == "vacated":
                        removed.append(item.name)
                        removed_backups.append((item, item_bak_file, ret_tmp))
                    elif v_item_st == "absent":
                        try:
                            ret_tmp.unlink(missing_ok=True)
                            item_bak_file.unlink(missing_ok=True)
                        except OSError:
                            pass
                    elif v_item_st == "foreign":
                        try:
                            ret_tmp.unlink(missing_ok=True)
                            item_bak_file.unlink(missing_ok=True)
                        except OSError:
                            pass
                        if allow_downgrade and is_newer:
                            raise ValueError(f"高版本桌面程序 {item.name} 在备份后被其他进程替换，已中止回滚")
                        deferred.append(item.name)
                    elif v_item_st == "locked":
                        try:
                            ret_tmp.unlink(missing_ok=True)
                            item_bak_file.unlink(missing_ok=True)
                        except OSError:
                            pass
                        if allow_downgrade and is_newer:
                            raise PermissionError(
                                f"高版本桌面程序 {item.name} 正在运行或被占用，请先关闭后再回滚（{v_item_err}）"
                            )
                        deferred.append(item.name)
                    else:
                        try:
                            ret_tmp.unlink(missing_ok=True)
                            item_bak_file.unlink(missing_ok=True)
                        except OSError:
                            pass
                        if allow_downgrade and is_newer:
                            raise OSError(f"无法移除高版本桌面程序 {item.name}: {v_item_err}")
                        deferred.append(item.name)

                if post_place_hook is not None:
                    post_place_hook()
            except BaseException as cleanup_exc:
                rev_failures = _revert_desktop_changes()
                if rev_failures:
                    raise OSError(f"{cleanup_exc}；{'; '.join(rev_failures)}") from cleanup_exc
                raise

            # Post-commit best-effort cleanup: pin and placement are already committed!
            for _, _, ret_done in removed_backups:
                if ret_done is not None:
                    try:
                        ret_done.unlink(missing_ok=True)
                    except OSError:
                        pass
        finally:
            if prior_vacate is not None:
                try:
                    prior_vacate.unlink(missing_ok=True)
                except OSError:
                    pass

        return {
            "status": "updated" if copied else "up_to_date",
            "version": ver,
            "path": str(target),
            "name": target_name,
            "sha256": exp_sha,
            "removed_old": removed,
            "deferred_old": deferred,
        }


def _verified_active_skill_state(
    codex_root: Path | None, expected_version: str | None = None
) -> tuple[str, str | None]:
    """Return `('healthy', verified_tree_sha256) | ('damaged', None) | ('uncertain', None)`."""
    if codex_root is None:
        return "damaged", None
    active_dir = codex_root / "skills" / "ts-dev-dispatch"
    try:
        dispatch_telemetry.reject_reparse_chain(active_dir)
        st_act = _lstat_if_exists(active_dir)
    except ValueError:
        return "damaged", None
    except OSError:
        return "uncertain", None
    if st_act is None:
        return "damaged", None
    if (
        stat.S_ISLNK(st_act.st_mode)
        or bool(getattr(st_act, "st_file_attributes", 0) & REPARSE_POINT)
        or not stat.S_ISDIR(st_act.st_mode)
    ):
        return "damaged", None
    try:
        codex_generic_deploy, _ = _load_trusted_deploy_modules()
        mf = codex_generic_deploy._verify_release_tree(
            active_dir,
            expected_version=expected_version,
            allow_pin=False,
            ignore_pycache=True,
        )
        t_sha = str(mf.get("tree_sha256") or "").strip().lower()
        if not SHA256_HEX_RE.fullmatch(t_sha):
            return "damaged", None
        return "healthy", t_sha
    except FileNotFoundError:
        return "damaged", None
    except OSError:
        return "uncertain", None
    except Exception:  # noqa: BLE001
        return "damaged", None


def _classify_active_skill_health(
    codex_root: Path | None, expected_version: str | None = None
) -> str:
    """Return `'healthy' | 'damaged' | 'uncertain'` for `skills/ts-dev-dispatch`."""
    return _verified_active_skill_state(codex_root, expected_version)[0]


def _active_skill_is_healthy(
    codex_root: Path | None, expected_version: str | None = None
) -> bool:
    """Verify `skills/ts-dev-dispatch` is a complete, unmodified release tree matching `expected_version`."""
    return _verified_active_skill_state(codex_root, expected_version)[0] == "healthy"


def _installed_tree_sha(
    codex_root: Path | None, version: str, *, strict_io: bool = False
) -> str | None:
    if codex_root is None:
        return None
    active_dir = codex_root / "skills" / "ts-dev-dispatch"
    try:
        active_present = _lstat_if_exists(active_dir) is not None
    except OSError:
        if strict_io:
            raise
        return None

    def _read_one_mf_tree(cand: Path, *, required: bool) -> str | None:
        try:
            st_c = _lstat_if_exists(cand)
        except OSError:
            if strict_io:
                raise
            return None
        if st_c is None:
            if required and strict_io:
                raise ValueError(f"活动技能缺少清单文件: {cand}")
            return None
        if (
            stat.S_ISLNK(st_c.st_mode)
            or bool(getattr(st_c, "st_file_attributes", 0) & REPARSE_POINT)
            or not stat.S_ISREG(st_c.st_mode)
            or st_c.st_nlink > 1
            or st_c.st_size > 8 * 1024 * 1024
        ):
            if strict_io:
                raise ValueError(f"技能清单文件异常或体积超限: {cand}")
            return None
        try:
            raw_mf = cand.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            if required and strict_io:
                raise ValueError(f"活动技能清单编码损坏: {cand}") from exc
            return None
        except OSError:
            if strict_io:
                raise
            return None
        try:
            mf = json.loads(raw_mf)
            if isinstance(mf, dict) and str(mf.get("version") or "") == version:
                ts = str(mf.get("tree_sha256") or "").strip().lower()
                if SHA256_HEX_RE.fullmatch(ts):
                    return ts
        except (ValueError, TypeError) as exc:
            if required and strict_io:
                raise ValueError(f"活动技能清单内容损坏: {cand}") from exc
            return None
        if required and strict_io:
            raise ValueError(f"活动技能清单缺少匹配版本 {version} 的有效 tree_sha256: {cand}")
        return None

    cache_mf = codex_root / "skill-releases" / "ts-dev-dispatch" / version / "MANIFEST.json"
    if active_present:
        # When `skills/ts-dev-dispatch` exists, NEVER fall back to `skill-releases` if active `MANIFEST.json` is missing/damaged!
        act_ts = _read_one_mf_tree(active_dir / "MANIFEST.json", required=True)
        if not act_ts:
            return None
        cache_ts = _read_one_mf_tree(cache_mf, required=False)
        if cache_ts and cache_ts != act_ts:
            if strict_io:
                raise ValueError(f"版本 {version} 的活动技能清单与本地缓存清单 tree_sha256 冲突")
            return None
        return act_ts

    return _read_one_mf_tree(cache_mf, required=False)


def _sync_desktop_locked(
    ver: str,
    *,
    desk: Path | None,
    eff_home: Path,
    eff_codex_root: Path | None,
    require_pinned: bool,
    allow_downgrade: bool,
    pinned_exe_sha256: str | None,
    expected_zip_sha256: str | None,
    expected_tree_sha256: str | None,
    archive_path: Path | None,
    cfg: dict | None,
    hub_dir: Path | None,
) -> dict[str, object]:
    tree_sha = expected_tree_sha256 or _installed_tree_sha(eff_codex_root, ver, strict_io=True)
    src = find_verified_exe_source(
        ver,
        expected_zip_sha256=expected_zip_sha256,
        expected_tree_sha256=tree_sha,
        pinned_exe_sha256=pinned_exe_sha256,
        require_pinned=require_pinned,
        strict_io=True,
        archive_path=archive_path,
        codex_root=eff_codex_root,
        cfg=cfg,
        home=eff_home,
        hub_dir=hub_dir,
    )
    if desk is None:
        if src is not None and eff_codex_root is not None and src[2]:
            exe_path, exe_sha, mf_bytes = src
            if _sha256_file(exe_path) == exe_sha:
                if not _atomic_write_pin(eff_codex_root, ver, mf_bytes):
                    raise OSError(f"无法写入版本 {ver} 的本机固定摘要")
        return {"status": "skipped", "reason": "desktop_disabled_or_isolated"}

    if src is None:
        return {"status": "unavailable", "version": ver, "desktop_dir": str(desk)}
    exe_path, exe_sha, mf_bytes = src
    if _sha256_file(exe_path) != exe_sha:
        raise ValueError("源配置程序 SHA-256 校验失败")
    if eff_codex_root is not None and not mf_bytes:
        raise ValueError("缺少可固定的版本构建清单摘要")

    # Read-only preflight check BEFORE touching Desktop; write pin inside `post_place_hook` AFTER
    # Desktop EXE placement & cleanup succeed, so pin failure stream-reverts Desktop from disk backups!
    if mf_bytes and eff_codex_root is not None:
        _preflight_pin_write(eff_codex_root, ver, mf_bytes)

    def _pin_hook() -> None:
        if mf_bytes and eff_codex_root is not None:
            if not _atomic_write_pin(eff_codex_root, ver, mf_bytes):
                raise OSError(f"无法写入版本 {ver} 的本机固定摘要")

    return place_versioned_desktop_exe(
        exe_path,
        exe_sha,
        ver,
        desk,
        allow_downgrade=allow_downgrade,
        post_place_hook=_pin_hook if (mf_bytes and eff_codex_root is not None) else None,
    )


def sync_desktop_for_version(
    version: str,
    *,
    require_pinned: bool = False,
    allow_downgrade: bool = False,
    require_active_match: bool = False,
    pinned_exe_sha256: str | None = None,
    expected_zip_sha256: str | None = None,
    expected_tree_sha256: str | None = None,
    archive_path: Path | None = None,
    codex_root: Path | None = None,
    desktop_dir: Path | None = None,
    cfg: dict | None = None,
    home: Path | None = None,
    hub_dir: Path | None = None,
    _already_deploy_locked: bool = False,
) -> dict[str, object]:
    eff_home, eff_codex_root, isolated_no_home = _resolve_sync_roots(home, codex_root)
    if eff_codex_root is None:
        eff_codex_root = (Path.home() / ".agents").resolve()
    desk, desk_mode = resolve_desktop_state(
        explicit_dir=desktop_dir, codex_root=eff_codex_root, home=eff_home
    )
    ver = validate_version(version)
    if desk_mode == "unreachable":
        return {"status": "unavailable", "version": ver, "reason": "desktop_unreachable"}
    if desk_mode == "disabled" and pinned_exe_sha256 is None and not getattr(sys, "frozen", False):
        return {"status": "skipped", "reason": "desktop_disabled_or_isolated"}

    lock_base = eff_codex_root if isolated_no_home else None
    with ExitStack() as lock_stack:
        if eff_codex_root is not None and not _already_deploy_locked:
            eff_codex_root.mkdir(parents=True, exist_ok=True)
            lock_stack.enter_context(file_lock(eff_codex_root / ".deploy.lock"))
        lock_stack.enter_context(_desktop_sync_locks(eff_home, desk, lock_base_dir=lock_base))
        if eff_codex_root is not None and not allow_downgrade:
            active_dir_path = eff_codex_root / "skills" / "ts-dev-dispatch"
            active_dir_exists = _lstat_if_exists(active_dir_path) is not None
            active_ver = _detect_installed_version(eff_codex_root, strict_io=True)
            if require_active_match and active_ver != ver:
                raise ValueError(
                    f"本机活动技能版本已变更为 v{active_ver or '未安装'}，请先刷新界面确认后再投放"
                )
            if active_ver is not None and active_ver != ver:
                raise ValueError(
                    f"本机活动技能版本为 v{active_ver}，与请求投放版本 v{ver} 不一致"
                )
            if active_dir_exists:
                act_st, act_tr = _verified_active_skill_state(eff_codex_root, ver)
                if act_st == "uncertain":
                    raise OSError("本机活动技能文件当前无法读取，已中止桌面投放")
                if act_st != "healthy" or not act_tr:
                    raise ValueError("本机活动技能目录不完整或缺少有效 MANIFEST.json，拒绝投放桌面程序")
                _installed_tree_sha(eff_codex_root, ver, strict_io=True)
                if expected_tree_sha256 and expected_tree_sha256.strip().lower() != act_tr:
                    raise ValueError("请求投放的目录树摘要与本机已验证活动技能不一致")
                expected_tree_sha256 = act_tr
        return _sync_desktop_locked(
            ver,
            desk=desk,
            eff_home=eff_home,
            eff_codex_root=eff_codex_root,
            require_pinned=require_pinned,
            allow_downgrade=allow_downgrade,
            pinned_exe_sha256=pinned_exe_sha256,
            expected_zip_sha256=expected_zip_sha256,
            expected_tree_sha256=expected_tree_sha256,
            archive_path=archive_path,
            cfg=cfg,
            hub_dir=hub_dir,
        )


def place_for_active_skill(
    *,
    expected_version: str | None = None,
    expected_exe_sha256: str | None = None,
    only_if_pinned: bool = False,
    codex_root: Path | None = None,
    desktop_dir: Path | None = None,
    cfg: dict | None = None,
    home: Path | None = None,
    hub_dir: Path | None = None,
) -> dict[str, object]:
    """Read active skill version & pin strictly inside `.deploy.lock` + desktop locks."""
    eff_home, eff_codex_root, isolated_no_home = _resolve_sync_roots(home, codex_root)
    if eff_codex_root is None:
        eff_codex_root = (Path.home() / ".agents").resolve()
    desk, desk_mode = resolve_desktop_state(
        explicit_dir=desktop_dir, codex_root=eff_codex_root, home=eff_home
    )
    if desk_mode == "unreachable":
        if only_if_pinned:
            return {"ok": False, "version": None, "skill_upgraded": False, "desktop": {"status": "unavailable"}}
        raise ValueError("桌面目录当前不可达，请恢复桌面连接后再试")
    if desk_mode == "disabled" and only_if_pinned:
        return {
            "ok": True,
            "version": None,
            "skill_upgraded": False,
            "desktop": {"status": "skipped", "reason": "desktop_disabled_or_isolated"},
        }

    eff_codex_root.mkdir(parents=True, exist_ok=True)
    lock_base = eff_codex_root if isolated_no_home else None
    with file_lock(eff_codex_root / ".deploy.lock"), _desktop_sync_locks(
        eff_home, desk, lock_base_dir=lock_base
    ):
        try:
            inst_ver = _detect_installed_version(eff_codex_root, strict_io=True)
        except (OSError, ValueError):
            if only_if_pinned:
                return {"ok": False, "version": None, "skill_upgraded": False, "desktop": {"status": "unavailable"}}
            raise
        if not inst_ver:
            if only_if_pinned:
                return {"ok": False, "version": None, "skill_upgraded": False, "desktop": {"status": "unpinned"}}
            raise ValueError("请先安装本机技能后再放置对应版本的桌面程序")
        if expected_version is not None and expected_version.strip():
            if validate_version(expected_version) != inst_ver:
                raise ValueError(
                    f"本机活动技能版本已变更为 v{inst_ver}，请先刷新界面确认后再投放桌面程序"
                )
        try:
            pinned = _read_pinned_release_manifest(eff_codex_root, inst_ver, strict_io=True)
        except (OSError, ValueError):
            if only_if_pinned:
                return {"ok": False, "version": inst_ver, "skill_upgraded": False, "desktop": {"status": "unavailable"}}
            raise
        if pinned is None and only_if_pinned:
            return {"ok": False, "version": inst_ver, "skill_upgraded": False, "desktop": {"status": "unpinned"}}
        if pinned is None:
            exp_ver = (expected_version or "").strip()
            exp_exe = (expected_exe_sha256 or "").strip().lower()
            if not exp_ver or validate_version(exp_ver) != inst_ver or not SHA256_HEX_RE.fullmatch(exp_exe):
                raise ValueError("首次固定桌面程序需确认当前版本与完整 EXE 校验摘要，请刷新界面确认后重试")
        elif expected_exe_sha256 and expected_exe_sha256.strip().lower() != pinned["exe_sha256"]:
            raise ValueError("桌面程序校验摘要与本机固定摘要不一致，请刷新界面确认后重试")

        act_state, act_tree_sha = _verified_active_skill_state(eff_codex_root, inst_ver)
        if act_state == "uncertain":
            if only_if_pinned:
                return {"ok": False, "version": inst_ver, "skill_upgraded": False, "desktop": {"status": "unavailable"}}
            raise OSError("本机活动技能文件当前无法读取，已中止桌面程序投放")
        if act_state != "healthy" or not act_tree_sha:
            if only_if_pinned:
                return {"ok": False, "version": inst_ver, "skill_upgraded": False, "desktop": {"status": "unavailable"}}
            raise ValueError("本机活动技能目录不完整或校验未通过，请先修复或重装技能后再投放桌面程序")
        try:
            cache_or_act_tree = _installed_tree_sha(eff_codex_root, inst_ver, strict_io=True)
            if cache_or_act_tree and cache_or_act_tree != act_tree_sha:
                raise ValueError("本机缓存清单与已验证活动技能树摘要冲突，拒绝投放桌面程序")
            if pinned is not None and pinned["tree_sha256"] != act_tree_sha:
                raise ValueError("本机固定摘要与已验证活动技能树摘要冲突，拒绝投放桌面程序")
        except (OSError, ValueError):
            if only_if_pinned:
                return {"ok": False, "version": inst_ver, "skill_upgraded": False, "desktop": {"status": "unavailable"}}
            raise

        if pinned is not None:
            desk_res = _sync_desktop_locked(
                inst_ver,
                desk=desk,
                eff_home=eff_home,
                eff_codex_root=eff_codex_root,
                require_pinned=True,
                allow_downgrade=False,
                pinned_exe_sha256=None,
                expected_zip_sha256=None,
                expected_tree_sha256=act_tree_sha,
                archive_path=None,
                cfg=cfg,
                hub_dir=hub_dir,
            )
        else:
            exp_exe = (expected_exe_sha256 or "").strip().lower()
            desk_res = _sync_desktop_locked(
                inst_ver,
                desk=desk,
                eff_home=eff_home,
                eff_codex_root=eff_codex_root,
                require_pinned=False,
                allow_downgrade=False,
                pinned_exe_sha256=exp_exe,
                expected_zip_sha256=None,
                expected_tree_sha256=act_tree_sha,
                archive_path=None,
                cfg=cfg,
                hub_dir=hub_dir,
            )
            if desk_res.get("status") == "unavailable":
                target_hub = hub_dir if hub_dir is not None else dispatch_telemetry.resolve_hub_dir(cfg, eff_home)
                for h_rel in discover_hub_releases(cfg=cfg, home=eff_home, hub_dir=target_hub):
                    if h_rel["version"] == inst_ver and h_rel["tree_sha256"] != act_tree_sha:
                        raise ValueError("发布中心同版本构建清单与本机已验证活动技能树摘要冲突，拒绝投放桌面程序")
        return {
            "ok": desk_res.get("status") in ("updated", "up_to_date", "skipped"),
            "version": inst_ver,
            "skill_upgraded": False,
            "desktop": desk_res,
        }


def check_status(
    installed_version: str | None = None,
    *,
    codex_root: Path | None = None,
    desktop_dir: Path | None = None,
    cfg: dict | None = None,
    home: Path | None = None,
    hub_dir: Path | None = None,
) -> dict[str, object]:
    eff_home, eff_codex_root, _ = _resolve_sync_roots(home, codex_root)
    desk, _desk_mode = resolve_desktop_state(
        explicit_dir=desktop_dir, codex_root=eff_codex_root, home=eff_home
    )
    desk_apps = inspect_desktop_apps(desk)
    top_desk = desk_apps[0] if desk_apps else None

    releases = discover_hub_releases(cfg=cfg, home=eff_home, hub_dir=hub_dir)
    latest_hub = releases[0] if releases else None
    hub_ver = str(latest_hub["version"]) if latest_hub else None

    inst_ver: str | None = None
    if installed_version:
        try:
            inst_ver = validate_version(installed_version)
        except ValueError:
            inst_ver = None
    if inst_ver is None:
        inst_ver = _detect_installed_version(eff_codex_root)

    active_dir_present = bool(
        eff_codex_root is not None and (eff_codex_root / "skills" / "ts-dev-dispatch").exists()
    )
    if active_dir_present and inst_ver:
        act_st_chk, act_tree_chk = _verified_active_skill_state(eff_codex_root, inst_ver)
        active_healthy = act_st_chk == "healthy"
    else:
        active_healthy = not active_dir_present
        act_tree_chk = None
    active_unhealthy_for_hub = bool(
        active_dir_present
        and not active_healthy
        and hub_ver
        and (inst_ver is None or version_order_key(hub_ver) >= version_order_key(inst_ver))
    )
    skill_outdated = bool(
        active_unhealthy_for_hub
        or (hub_ver and (inst_ver is None or version_order_key(hub_ver) > version_order_key(inst_ver)))
    )

    pinned = _read_pinned_release_manifest(eff_codex_root, inst_ver) if inst_ver else None
    if pinned is not None and act_tree_chk and pinned["tree_sha256"] != act_tree_chk:
        pinned = None
    expected_inst_sha: str | None = pinned["exe_sha256"] if pinned else None
    if expected_inst_sha is None and inst_ver and (not active_dir_present or (active_healthy and act_tree_chk)):
        cand_tree = act_tree_chk if active_dir_present else _installed_tree_sha(eff_codex_root, inst_ver)
        src = find_verified_exe_source(
            inst_ver,
            expected_tree_sha256=cand_tree,
            codex_root=eff_codex_root,
            cfg=cfg,
            home=eff_home,
            hub_dir=hub_dir,
        )
        if src is not None:
            expected_inst_sha = src[1]

    inst_desk_verified = False
    if (
        top_desk
        and inst_ver
        and expected_inst_sha
        and top_desk["version"] == inst_ver
        and len(desk_apps) == 1
    ):
        try:
            inst_desk_verified = _sha256_file(Path(top_desk["path"])) == expected_inst_sha
        except (OSError, ValueError):
            inst_desk_verified = False

    # Require healthy active tree + local pin (`pinned is not None`) before declaring `desktop_synced = True`!
    desk_synced = bool(
        not skill_outdated and active_healthy and inst_ver and pinned is not None and inst_desk_verified
    )
    return {
        "installed_version": inst_ver,
        "pinned_exe_sha256": pinned["exe_sha256"] if pinned else None,
        "candidate_exe_sha256": expected_inst_sha,
        "desktop_dir": str(desk) if desk else None,
        "desktop_app": top_desk,
        "desktop_synced": desk_synced,
        "desktop_verified": bool(pinned is not None and inst_desk_verified),
        "hub_latest_version": hub_ver,
        "hub_latest_exe_sha256": str(latest_hub["exe_sha256"]) if latest_hub else None,
        "hub_latest_zip_sha256": str(latest_hub["zip_sha256"]) if latest_hub else None,
        "hub_latest_tree_sha256": str(latest_hub["tree_sha256"]) if latest_hub else None,
        "skill_update_available": skill_outdated,
        "can_sync_or_upgrade": bool(expected_inst_sha or latest_hub),
    }


def verify_desktop_only(
    *,
    installed_version: str | None = None,
    codex_root: Path | None = None,
    desktop_dir: Path | None = None,
    cfg: dict | None = None,
    home: Path | None = None,
    hub_dir: Path | None = None,
) -> dict[str, object]:
    """Strictly read-only verification against local pinned digest (never installs or overwrites pins)."""
    eff_home, eff_codex_root, isolated_no_home = _resolve_sync_roots(home, codex_root)
    if eff_codex_root is None:
        eff_codex_root = (Path.home() / ".agents").resolve()
    desk, desk_mode = resolve_desktop_state(
        explicit_dir=desktop_dir, codex_root=eff_codex_root, home=eff_home
    )
    if desk_mode == "unreachable":
        return {"ok": False, "version": None, "skill_upgraded": False, "desktop": {"status": "unavailable"}}

    lock_base = eff_codex_root if isolated_no_home else None
    with _desktop_sync_locks(eff_home, desk, lock_base_dir=lock_base):
        try:
            inst_ver = (
                validate_version(installed_version)
                if installed_version
                else _detect_installed_version(eff_codex_root, strict_io=True)
            )
        except (OSError, ValueError):
            return {"ok": False, "version": None, "skill_upgraded": False, "desktop": {"status": "unavailable"}}
        if not inst_ver:
            return {"ok": False, "version": None, "skill_upgraded": False, "desktop": {"status": "unpinned"}}

        try:
            pinned = _read_pinned_release_manifest(eff_codex_root, inst_ver, strict_io=True)
        except (OSError, ValueError):
            return {"ok": False, "version": inst_ver, "skill_upgraded": False, "desktop": {"status": "unavailable"}}
        if pinned is None:
            return {"ok": False, "version": inst_ver, "skill_upgraded": False, "desktop": {"status": "unpinned"}}
        if (eff_codex_root / "skills" / "ts-dev-dispatch").exists():
            v_act_st, v_act_tree = _verified_active_skill_state(eff_codex_root, inst_ver)
            if v_act_st == "uncertain":
                return {"ok": False, "version": inst_ver, "skill_upgraded": False, "desktop": {"status": "unavailable"}}
            if v_act_st != "healthy" or not v_act_tree or pinned["tree_sha256"] != v_act_tree:
                return {"ok": False, "version": inst_ver, "skill_upgraded": False, "desktop": {"status": "mismatch"}}

        if desk is None:
            return {"ok": True, "version": inst_ver, "skill_upgraded": False, "desktop": {"status": "skipped"}}

        apps = inspect_desktop_apps(desk)
        target_name = desktop_exe_name(inst_ver)
        target = desk / target_name
        matched = (
            len(apps) == 1
            and apps[0]["version"] == inst_ver
            and target.is_file()
            and not _is_link(target)
            and _sha256_file(target) == pinned["exe_sha256"]
        )
        releases = discover_hub_releases(cfg=cfg, home=eff_home, hub_dir=hub_dir)
        latest_hub = releases[0] if releases else None
        hub_newer = bool(
            latest_hub and version_order_key(str(latest_hub["version"])) > version_order_key(inst_ver)
        )
        if not matched:
            return {
                "ok": False,
                "version": inst_ver,
                "skill_upgraded": False,
                "desktop": {"status": "mismatch", "name": target_name},
            }
        if hub_newer:
            return {
                "ok": True,
                "version": inst_ver,
                "skill_upgraded": False,
                "desktop": {
                    "status": "update_available",
                    "name": target_name,
                    "hub_latest_version": str(latest_hub["version"]),  # type: ignore[index]
                },
            }
        return {
            "ok": True,
            "version": inst_ver,
            "skill_upgraded": False,
            "desktop": {"status": "up_to_date", "name": target_name, "path": str(target)},
        }


def upgrade_to_latest(
    *,
    installed_version: str | None = None,
    expected_version: str | None = None,
    expected_exe_sha256: str | None = None,
    expected_zip_sha256: str | None = None,
    codex_root: Path | None = None,
    desktop_dir: Path | None = None,
    cfg: dict | None = None,
    home: Path | None = None,
    hub_dir: Path | None = None,
) -> dict[str, object]:
    """Copy latest Hub artifacts locally first (zero TOCTOU), verify confirmed digests, never downgrade."""
    eff_home, eff_codex_root, isolated_no_home = _resolve_sync_roots(home, codex_root)
    if eff_codex_root is None:
        eff_codex_root = (Path.home() / ".agents").resolve()
    desk, desk_mode = resolve_desktop_state(
        explicit_dir=desktop_dir, codex_root=eff_codex_root, home=eff_home
    )
    if desk_mode == "unreachable":
        raise ValueError("桌面目录当前不可达，请恢复桌面连接后再执行升级")

    eff_codex_root.mkdir(parents=True, exist_ok=True)
    lock_base = eff_codex_root if isolated_no_home else None
    with file_lock(eff_codex_root / ".deploy.lock"), _desktop_sync_locks(
        eff_home, desk, lock_base_dir=lock_base
    ):
        # Always trust the active version read on disk inside `.deploy.lock` over a potentially stale caller hint!
        detected_ver = _detect_installed_version(eff_codex_root, strict_io=True)
        inst_ver: str | None = (
            detected_ver
            if detected_ver is not None
            else (validate_version(installed_version) if installed_version else None)
        )
        releases = discover_hub_releases(cfg=cfg, home=eff_home, hub_dir=hub_dir)
        latest = releases[0] if releases else None

        if expected_version is not None:
            exp_ver = validate_version(expected_version)
            if latest is None or str(latest["version"]) != exp_ver:
                raise ValueError("局域网发布中心最新版本已变化，请先刷新界面确认后再升级")

        # Do not downgrade Desktop EXE when local installed version leads Hub (#16, including build metadata `+b2` > `+b1`)
        if latest is None or (
            inst_ver and version_order_key(inst_ver) > version_order_key(str(latest["version"]))
        ):
            if not inst_ver:
                raise ValueError("未在局域网发布中心发现经过校验的可用版本")
            if _lstat_if_exists(eff_codex_root / "skills" / "ts-dev-dispatch") is not None:
                lead_st, tree_sha = _verified_active_skill_state(eff_codex_root, inst_ver)
                if lead_st == "uncertain":
                    raise OSError("本机活动技能文件当前无法读取，已中止升级")
                if lead_st != "healthy" or not tree_sha:
                    return {
                        "ok": False,
                        "version": inst_ver,
                        "skill_upgraded": False,
                        "desktop": {"status": "unavailable", "version": inst_ver},
                    }
                _installed_tree_sha(eff_codex_root, inst_ver, strict_io=True)
            else:
                tree_sha = _installed_tree_sha(eff_codex_root, inst_ver, strict_io=True)
            src = find_verified_exe_source(
                inst_ver,
                expected_tree_sha256=tree_sha,
                strict_io=True,
                codex_root=eff_codex_root,
                cfg=cfg,
                home=eff_home,
                hub_dir=hub_dir,
            )
            if desk is None:
                desk_res: dict[str, object] = {"status": "skipped", "reason": "desktop_disabled_or_isolated"}
            elif src is None:
                desk_res = {"status": "unavailable", "version": inst_ver, "desktop_dir": str(desk)}
            else:
                if _sha256_file(src[0]) != src[1]:
                    raise ValueError("源配置程序 SHA-256 校验失败")
                if src[2]:
                    _preflight_pin_write(eff_codex_root, inst_ver, src[2])

                def _lead_pin_hook() -> None:
                    if src[2] and not _atomic_write_pin(eff_codex_root, inst_ver, src[2]):
                        raise OSError(f"无法写入版本 {inst_ver} 的本机固定摘要")

                desk_res = place_versioned_desktop_exe(
                    src[0],
                    src[1],
                    inst_ver,
                    desk,
                    post_place_hook=_lead_pin_hook if src[2] else None,
                )
            return {
                "ok": desk_res.get("status") in ("updated", "up_to_date", "skipped"),
                "version": inst_ver,
                "skill_upgraded": False,
                "desktop": desk_res,
            }

        with tempfile.TemporaryDirectory(prefix=".hub-stage-", dir=eff_codex_root) as stage_raw:
            stage = Path(stage_raw)
            rel_dir = Path(str(latest["dir"]))
            dispatch_telemetry.reject_reparse_chain(rel_dir)

            mf_src = rel_dir / "build-manifest.json"
            staged_mf = stage / "build-manifest.json"
            shutil.copy2(mf_src, staged_mf)
            staged_mf_bytes = staged_mf.read_bytes()
            parsed = parse_build_manifest_bytes(staged_mf_bytes)
            if parsed is None:
                raise ValueError("发布中心 build-manifest.json 格式或摘要无效")
            latest_ver = parsed["version"]
            exe_sha = parsed["exe_sha256"]
            zip_sha = parsed["zip_sha256"]
            tree_sha = parsed["tree_sha256"]

            if expected_exe_sha256 and exe_sha != expected_exe_sha256.strip().lower():
                raise ValueError("发布中心配置程序摘要已变化，请先刷新界面确认后再升级")
            if expected_zip_sha256 and zip_sha != expected_zip_sha256.strip().lower():
                raise ValueError("发布中心技能包摘要已变化，请先刷新界面确认后再升级")

            staged_exe = stage / "TS-Dispatch-Config.exe"
            if _copy_bounded_file(Path(latest["exe_path"]), staged_exe, max_bytes=256 * 1024 * 1024) != exe_sha:  # type: ignore[arg-type]
                raise ValueError(f"发布中心 {latest_ver} 配置程序本地副本 SHA-256 校验失败")

            same_exact_version = inst_ver == latest_ver
            verified_act_tree: str | None = None
            if same_exact_version:
                act_state, verified_act_tree = _verified_active_skill_state(eff_codex_root, latest_ver)
                if act_state == "uncertain":
                    raise OSError("本机活动技能文件当前无法读取，已中止升级以保护现有安装与回滚备份")
                active_healthy = act_state == "healthy"
            else:
                active_healthy = False
            need_skill = (
                inst_ver is None
                or not same_exact_version
                or not active_healthy
                or version_order_key(latest_ver) > version_order_key(inst_ver)
            )
            # Read-only pin check BEFORE skill publish or Desktop EXE placement!
            _preflight_pin_write(eff_codex_root, latest_ver, staged_mf_bytes)

            skill_upgraded = False
            installed_backup: Path | None = None
            prior_backup_stash: Path | None = None
            installed_info: dict[str, object] | None = None
            rel_ver_dir = eff_codex_root / "skill-releases" / "ts-dev-dispatch" / latest_ver
            had_rel_ver_dir = rel_ver_dir.exists()
            pin_file = rel_ver_dir / "build-manifest.json"
            had_pin: bool | None = None
            try:
                if need_skill:
                    zip_src = latest.get("zip_path")
                    if not isinstance(zip_src, Path) or not zip_src.is_file():
                        raise ValueError(f"发布中心 {latest_ver} 缺少技能包 ts-dev-dispatch-{latest_ver}.zip")
                    staged_zip = stage / f"ts-dev-dispatch-{latest_ver}.zip"
                    codex_generic_deploy, packaging = _load_trusted_deploy_modules()
                    max_zip_sz = packaging.DEFAULT_LIMITS.max_archive_size
                    if _copy_bounded_file(zip_src, staged_zip, max_bytes=max_zip_sz) != zip_sha:
                        raise ValueError(f"发布中心 {latest_ver} 技能包本地副本 SHA-256 校验失败")

                    zip_raw = codex_generic_deploy._read_bounded_archive_bytes(staged_zip, max_zip_sz)
                    zip_mf, _ = packaging.audit_zip(zip_raw, zip_sha)
                    if (
                        str(zip_mf.get("version") or "") != latest_ver
                        or str(zip_mf.get("tree_sha256") or "") != tree_sha
                    ):
                        raise ValueError("发布中心技能包内部版本或目录树摘要与 build-manifest.json 不一致")

                    try:
                        installed_info = codex_generic_deploy.install(
                            staged_zip,
                            zip_sha,
                            eff_codex_root,
                            exe_sha256=exe_sha,
                            sync_desktop=False,
                            forbid_downgrade=True,
                            _already_locked=True,
                            _preserve_prior_backup=True,
                        )
                    except codex_generic_deploy.DeploymentError as dep_exc:
                        raise ValueError(str(dep_exc)) from dep_exc
                    bak_str = installed_info.get("backup") if isinstance(installed_info, dict) else None
                    installed_backup = Path(str(bak_str)) if bak_str else None
                    prior_str = (
                        installed_info.get("prior_backup_stash")
                        if isinstance(installed_info, dict)
                        else None
                    )
                    prior_backup_stash = Path(str(prior_str)) if prior_str else None
                    skill_upgraded = True
                    if str(installed_info.get("version") or "") != latest_ver:
                        raise ValueError("技能安装后版本号核对不一致")
                else:
                    if not verified_act_tree or verified_act_tree != tree_sha:
                        raise ValueError("发布中心清单 tree_sha256 与本机已验证活动技能不一致，拒绝覆盖桌面程序")
                    local_tree = _installed_tree_sha(eff_codex_root, latest_ver, strict_io=True)
                    if not local_tree or local_tree != verified_act_tree:
                        raise ValueError("本机缓存清单与已验证活动技能 tree_sha256 冲突，拒绝覆盖桌面程序")

                # Place Desktop EXE BEFORE writing the local pin (inside `post_place_hook` so pin failure
                # stream-reverts Desktop EXE & any unlinked older EXEs from disk backups without RAM bloat)!
                had_pin = pin_file.exists()

                def _upg_pin_hook() -> None:
                    if not _atomic_write_pin(eff_codex_root, latest_ver, staged_mf_bytes):
                        raise OSError(f"无法写入版本 {latest_ver} 的本机固定摘要")

                if desk is not None:
                    desk_res = place_versioned_desktop_exe(
                        staged_exe, exe_sha, latest_ver, desk, post_place_hook=_upg_pin_hook
                    )
                else:
                    desk_res = {"status": "skipped", "reason": "desktop_disabled_or_isolated"}
                    _upg_pin_hook()
            except BaseException as orig_exc:
                restore_errors: list[str] = []
                if had_pin is False:
                    try:
                        if _lstat_if_exists(pin_file) is not None:
                            if _is_link(pin_file):
                                raise OSError(f"固定摘要路径异常为符号链接: {pin_file}")
                            pin_file.unlink(missing_ok=True)
                    except OSError as pin_rm_exc:
                        restore_errors.append(f"残留固定摘要 {pin_file} 清理失败: {pin_rm_exc}")
                if skill_upgraded:
                    active_dir = eff_codex_root / "skills" / "ts-dev-dispatch"
                    try:
                        if active_dir.is_dir() and not _is_link(active_dir):
                            shutil.rmtree(active_dir, ignore_errors=True)
                            if active_dir.exists():
                                try:
                                    os.replace(
                                        active_dir,
                                        eff_codex_root / "skills" / f".ts-dev-dispatch.aborted.{os.getpid()}",
                                    )
                                except OSError as move_exc:
                                    restore_errors.append(f"新目录清理受阻: {move_exc}")
                    except OSError as act_exc:
                        restore_errors.append(f"新目录检查失败: {act_exc}")
                    try:
                        if installed_backup is not None and installed_backup.is_dir() and not _is_link(installed_backup):
                            os.replace(installed_backup, active_dir)
                            for pyc_d in list(active_dir.rglob("__pycache__")):
                                if pyc_d.is_dir() and not _is_link(pyc_d):
                                    shutil.rmtree(pyc_d, ignore_errors=True)
                        backup_slot = eff_codex_root / "skills" / ".ts-dev-dispatch.backup"
                        if (
                            prior_backup_stash is not None
                            and prior_backup_stash.is_dir()
                            and not _is_link(prior_backup_stash)
                            and _lstat_if_exists(backup_slot) is None
                        ):
                            os.replace(prior_backup_stash, backup_slot)
                    except OSError as bak_exc:
                        restore_errors.append(
                            f"原技能自动恢复失败（备份已保留于 {installed_backup}: {bak_exc}）"
                        )
                    if isinstance(installed_info, dict):
                        for info_key, legacy_name in (
                            ("legacy", "mb-dispatch-any"),
                            ("renamed_legacy", "dev-dispatch"),
                        ):
                            leg = installed_info.get(info_key)
                            if isinstance(leg, dict) and leg.get("status") == "retired" and leg.get("path"):
                                retired_path = Path(str(leg["path"]))
                                orig_legacy = eff_codex_root / "skills" / legacy_name
                                try:
                                    if (
                                        retired_path.is_dir()
                                        and not _is_link(retired_path)
                                        and not orig_legacy.exists()
                                        and not orig_legacy.is_symlink()
                                    ):
                                        os.replace(retired_path, orig_legacy)
                                except OSError as leg_exc:
                                    restore_errors.append(
                                        f"旧名技能恢复失败（归档保留于 {retired_path}: {leg_exc}）"
                                    )
                    if not had_rel_ver_dir:
                        try:
                            if _lstat_if_exists(rel_ver_dir) is not None:
                                if _is_link(rel_ver_dir):
                                    raise OSError(f"新版本缓存目录异常为符号链接: {rel_ver_dir}")
                                shutil.rmtree(rel_ver_dir)
                        except OSError as rm_rel_exc:
                            restore_errors.append(f"新版本缓存目录 {rel_ver_dir} 清理失败: {rm_rel_exc}")
                elif not had_rel_ver_dir:
                    try:
                        if rel_ver_dir.is_dir() and not _is_link(rel_ver_dir) and not any(rel_ver_dir.iterdir()):
                            rel_ver_dir.rmdir()
                    except OSError as rm_empty_exc:
                        restore_errors.append(f"空版本缓存目录 {rel_ver_dir} 清理失败: {rm_empty_exc}")
                if restore_errors:
                    raise OSError(f"{orig_exc}；{'; '.join(restore_errors)}") from orig_exc
                raise

            if prior_backup_stash is not None and prior_backup_stash.is_dir() and not _is_link(prior_backup_stash):
                shutil.rmtree(prior_backup_stash, ignore_errors=True)

            return {
                "ok": desk_res.get("status") in ("updated", "up_to_date", "skipped"),
                "version": latest_ver,
                "skill_upgraded": skill_upgraded,
                "desktop": desk_res,
            }


def _self_test() -> tuple[bool, str]:
    assert version_sort_key("1.0.0-1") < version_sort_key("1.0.0-alpha")
    assert version_sort_key("0.1.0-dev.9") < version_sort_key("0.1.0-dev.32")
    assert version_sort_key("0.1.0-dev.32") < version_sort_key("0.1.0-dev.33")
    assert version_sort_key("0.1.0-dev.33") < version_sort_key("0.1.0")
    assert version_sort_key("1.2.3+build.1") == version_sort_key("1.2.3")
    for invalid_ver in ("1.0.0-01", "0.1.0-dev.09"):
        try:
            validate_version(invalid_ver)
            raise AssertionError(f"should reject leading zero prerelease: {invalid_ver}")
        except ValueError:
            pass

    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        fake_home = root / "codex_home"
        fake_home.mkdir()
        agents = root / "agents"
        (agents / "skill-releases" / "ts-dev-dispatch" / "0.1.0-dev.33").mkdir(parents=True)
        desk = root / "Desktop"
        desk.mkdir()
        hub = root / "hub"
        rel32 = hub / RELEASES_SUBDIR / "v0.1.0-dev.32"
        rel33 = hub / RELEASES_SUBDIR / "v0.1.0-dev.33"
        rel32.mkdir(parents=True)
        rel33.mkdir(parents=True)

        b32 = b"MZ-fake-v32"
        s32 = hashlib.sha256(b32).hexdigest()
        (rel32 / "TS-Dispatch-Config.exe").write_bytes(b32)
        (rel32 / "build-manifest.json").write_text(
            json.dumps(
                {
                    "version": "0.1.0-dev.32",
                    "config_app": {"sha256": s32},
                    "skill_archive": {"sha256": "a" * 64, "tree_sha256": "b" * 64},
                }
            ),
            encoding="utf-8",
        )

        b33 = b"MZ-fake-v33"
        s33 = hashlib.sha256(b33).hexdigest()
        (rel33 / "TS-Dispatch-Config.exe").write_bytes(b33)
        (rel33 / "build-manifest.json").write_text(
            json.dumps(
                {
                    "version": "0.1.0-dev.33",
                    "config_app": {"sha256": s33},
                    "skill_archive": {"sha256": "c" * 64, "tree_sha256": "d" * 64},
                }
            ),
            encoding="utf-8",
        )

        # Seed old unversioned + v32 + newer v0.2.0 + unrelated file on Desktop
        (desk / "TS-Dispatch-Config.exe").write_bytes(b"old")
        (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").write_bytes(b32)
        (desk / "TS-Dispatch-Config-v0.2.0.exe").write_bytes(b"newer")
        (desk / "notes.txt").write_text("keep me", encoding="utf-8")

        res = sync_desktop_for_version(
            "0.1.0-dev.33", codex_root=agents, desktop_dir=desk, home=fake_home, hub_dir=hub
        )
        assert res["status"] == "updated"
        assert (desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").read_bytes() == b33
        assert (agents / "skill-releases/ts-dev-dispatch/0.1.0-dev.33/build-manifest.json").is_file()
        assert not (desk / "TS-Dispatch-Config.exe").exists()
        assert not (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").exists()
        assert (desk / "TS-Dispatch-Config-v0.2.0.exe").read_bytes() == b"newer"
        (desk / "TS-Dispatch-Config-v0.2.0.exe").unlink()
        assert (desk / "notes.txt").read_text(encoding="utf-8") == "keep me"

        # Offline verification via local pin alone (hub_dir=root/"offline" does not exist!)
        st_offline = check_status(
            "0.1.0-dev.33", codex_root=agents, desktop_dir=desk, home=fake_home, hub_dir=root / "offline"
        )
        assert st_offline["desktop_synced"] is True
        v_ro = verify_desktop_only(
            installed_version="0.1.0-dev.33",
            codex_root=agents,
            desktop_dir=desk,
            home=fake_home,
            hub_dir=root / "offline",
        )
        assert v_ro["ok"] is True and v_ro["desktop"]["status"] == "up_to_date"

        # Corrupting the Desktop file must report desktop_synced=False and get repaired on sync!
        (desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").write_bytes(b"truncated")
        st_bad = check_status("0.1.0-dev.33", codex_root=agents, desktop_dir=desk, home=fake_home, hub_dir=hub)
        assert st_bad["desktop_synced"] is False
        repaired = sync_desktop_for_version(
            "0.1.0-dev.33", codex_root=agents, desktop_dir=desk, home=fake_home, hub_dir=hub
        )
        assert repaired["status"] == "updated"

        # CLI-style omitted OR stale `--installed-version` must trust RELEASE.json inside lock over stale hint!
        (agents / "skills" / "ts-dev-dispatch").mkdir(parents=True)
        (agents / "skills" / "ts-dev-dispatch" / "RELEASE.json").write_text(
            json.dumps({"version": "0.1.0-dev.34"}), encoding="utf-8"
        )
        no_down = upgrade_to_latest(
            installed_version="0.1.0-dev.32",
            codex_root=agents,
            desktop_dir=desk,
            home=fake_home,
            hub_dir=hub,
        )
        assert no_down["version"] == "0.1.0-dev.34"
        assert no_down["skill_upgraded"] is False
        shutil.rmtree(agents / "skills")

        # Partial Desktop cleanup failure during rollback (.33 & .34 deleted first, then .35 locked) MUST restore .33 & .34!
        b34 = b"MZ-fake-v34"
        (desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").write_bytes(b34)
        (desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").write_bytes(b33)
        (desk / "TS-Dispatch-Config-v0.1.0-dev.35.exe").write_bytes(b"MZ-v35-locked")
        src32_exe = rel32 / "TS-Dispatch-Config.exe"
        real_vacate_item = globals()["_vacate_owned_target_exclusively"]

        def _vacate_34_ok_35_locked(tgt_p: Path, **vkw):
            if tgt_p.name == "TS-Dispatch-Config-v0.1.0-dev.35.exe":
                return "locked", "v35 running"
            return real_vacate_item(tgt_p, **vkw)

        globals()["_vacate_owned_target_exclusively"] = _vacate_34_ok_35_locked
        try:
            try:
                place_versioned_desktop_exe(src32_exe, s32, "0.1.0-dev.32", desk, allow_downgrade=True)
                raise AssertionError("should raise PermissionError when v35 is locked")
            except PermissionError:
                pass
        finally:
            globals()["_vacate_owned_target_exclusively"] = real_vacate_item
        assert (desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").read_bytes() == b33
        assert (desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").read_bytes() == b34
        assert not (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").exists()
        (desk / "TS-Dispatch-Config-v0.1.0-dev.35.exe").unlink()

        # If `.34` was already deleted when `.35` blocks downgrade AND restoring `.34` onto Desktop ALSO fails,
        # `place_versioned_desktop_exe` MUST raise `OSError` listing missing `.34` EXE + salvage recovery source!
        (desk / "TS-Dispatch-Config-v0.1.0-dev.35.exe").write_bytes(b"MZ-v35-locked")
        real_restore_excl = globals()["_restore_retired_exclusively"]

        def _deny_restore_34(old_p: Path, bak_p: Path, ret_p: Path | None = None) -> str | None:
            if old_p.name == "TS-Dispatch-Config-v0.1.0-dev.34.exe":
                return "desktop ACL blocked restore of v34"
            return real_restore_excl(old_p, bak_p, ret_p)

        globals()["_vacate_owned_target_exclusively"] = _vacate_34_ok_35_locked
        globals()["_restore_retired_exclusively"] = _deny_restore_34
        try:
            try:
                place_versioned_desktop_exe(src32_exe, s32, "0.1.0-dev.32", desk, allow_downgrade=True)
                raise AssertionError("should raise OSError when both cleanup and restore fail")
            except OSError as rev_err:
                err_txt = str(rev_err)
                assert "TS-Dispatch-Config-v0.1.0-dev.34.exe" in err_txt
                assert "可用恢复来源" in err_txt
                assert "08_正式发布/v0.1.0-dev.34/TS-Dispatch-Config.exe" in err_txt
        finally:
            globals()["_vacate_owned_target_exclusively"] = real_vacate_item
            globals()["_restore_retired_exclusively"] = real_restore_excl
        salvage_files = list((root / ".ts-dispatch-salvage").glob("salvage-*0.1.0-dev.34*.exe")) + list(
            (fake_home / "desktop-salvage").glob("salvage-*0.1.0-dev.34*.exe")
        )
        assert salvage_files and salvage_files[0].read_bytes() == b34
        (desk / "TS-Dispatch-Config-v0.1.0-dev.35.exe").unlink()
        (desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").write_bytes(b34)

        # Pass #7 P0 #1: Forward publication AND retirement MUST both preserve concurrent sync-client replacements!
        p7_desk = root / "p7_desk"
        p7_desk.mkdir()
        p7_tgt = p7_desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe"
        p7_tgt.write_bytes(b"INITIAL-STALE-V32")

        def _sync_replaces_target_mid_copy(tgt_p: Path, **vkw):
            if tgt_p == p7_tgt:
                rep_f = p7_desk / ".sync-pub.tmp"
                rep_f.write_bytes(b"SYNC-CLIENT-NEW-V32")
                os.replace(rep_f, p7_tgt)
            return real_vacate_item(tgt_p, **vkw)

        globals()["_vacate_owned_target_exclusively"] = _sync_replaces_target_mid_copy
        try:
            try:
                place_versioned_desktop_exe(src32_exe, s32, "0.1.0-dev.32", p7_desk)
                raise AssertionError("should abort overwrite when target replaced during copy")
            except ValueError:
                pass
        finally:
            globals()["_vacate_owned_target_exclusively"] = real_vacate_item
        assert p7_tgt.read_bytes() == b"SYNC-CLIENT-NEW-V32"

        p7_old = p7_desk / "TS-Dispatch-Config-v0.1.0-dev.31.exe"
        p7_old.write_bytes(b"OLD-RETIRE-V31")

        def _sync_replaces_retired_mid_backup(tgt_p: Path, **vkw):
            if tgt_p == p7_old:
                rep_f = p7_desk / ".sync-ret.tmp"
                rep_f.write_bytes(b"SYNC-CLIENT-NEW-V31")
                os.replace(rep_f, p7_old)
            return real_vacate_item(tgt_p, **vkw)

        globals()["_vacate_owned_target_exclusively"] = _sync_replaces_retired_mid_backup
        try:
            res_p7_ret = place_versioned_desktop_exe(rel33 / "TS-Dispatch-Config.exe", s33, "0.1.0-dev.33", p7_desk)
            assert p7_old.name in res_p7_ret["deferred_old"]
        finally:
            globals()["_vacate_owned_target_exclusively"] = real_vacate_item
        assert p7_old.read_bytes() == b"SYNC-CLIENT-NEW-V31"

        # Hardlink/identity `ValueError` on .35 after .33 & .34 were already deleted MUST also restore .33 & .34!
        hl_src = root / "hl_bystander.bin"
        hl_src.write_bytes(b"MZ-hardlinked-v35")
        os.link(hl_src, desk / "TS-Dispatch-Config-v0.1.0-dev.35.exe")
        try:
            place_versioned_desktop_exe(src32_exe, s32, "0.1.0-dev.32", desk, allow_downgrade=True)
            raise AssertionError("should raise ValueError on hardlinked newer EXE")
        except ValueError:
            pass
        assert (desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").read_bytes() == b33
        assert (desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").read_bytes() == b34
        assert not (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").exists()

        # Post-replace identity mismatch MUST preserve concurrent replacement untouched (never unlinking or overwriting it)
        # AND stage prior backup separately on reinstall!
        real_open_ver_fd = open_verified_local_fd
        post_rep_phase = {"armed": False}

        def _fail_post_replace_identity(path_p: Path, flags: int, *ofa, **ofkw) -> int:
            if post_rep_phase["armed"] and Path(path_p) == (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe"):
                raise ValueError("post-replace identity mismatch")
            return real_open_ver_fd(path_p, flags, *ofa, **ofkw)

        globals()["open_verified_local_fd"] = _fail_post_replace_identity
        try:
            post_rep_phase["armed"] = True
            try:
                place_versioned_desktop_exe(src32_exe, s32, "0.1.0-dev.32", desk)
                raise AssertionError("should raise ValueError on post-replace identity mismatch")
            except ValueError as id_err:
                assert str(desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe") in str(id_err)
                assert (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").is_file()

            # Reinstall case: initial backup succeeds, post-replace identity fails -> replacement kept & backup salvaged!
            (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").write_bytes(b"PRIOR-BACKUP-V32")
            seen_32_opens = {"n": 0}

            def _fail_second_open_32(path_p: Path, flags: int, *ofa, **ofkw) -> int:
                if Path(path_p) == (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe"):
                    seen_32_opens["n"] += 1
                    if seen_32_opens["n"] >= 2:
                        raise ValueError("reinstall post-replace identity mismatch")
                return real_open_ver_fd(path_p, flags, *ofa, **ofkw)

            globals()["open_verified_local_fd"] = _fail_second_open_32
            try:
                place_versioned_desktop_exe(src32_exe, s32, "0.1.0-dev.32", desk)
                raise AssertionError("should raise ValueError on reinstall identity mismatch")
            except ValueError as id_re_err:
                assert "原版本备份已另存于" in str(id_re_err)
                assert (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").is_file()
        finally:
            globals()["open_verified_local_fd"] = real_open_ver_fd
        (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").unlink(missing_ok=True)

        # Ordinary upgrade (`.32 -> .33`, `allow_downgrade=False`):
        # 3a) Unrelated Desktop entry raising `PermissionError` on `lstat`/`is_file` is never stat()ed -> succeeds!
        # 3b) If a later cleanup exception aborts ordinary upgrade AFTER `.32` was unlinked, `.32` is restored with exact `s32`!
        (desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").unlink(missing_ok=True)
        (desk / "TS-Dispatch-Config-v0.1.0-dev.34.exe").unlink(missing_ok=True)
        (desk / "TS-Dispatch-Config-v0.1.0-dev.35.exe").unlink(missing_ok=True)
        (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").write_bytes(b32)
        (desk / "zz-unrelated-locked.docx").write_bytes(b"locked-doc")
        src33_exe = rel33 / "TS-Dispatch-Config.exe"
        real_lstat_ds = Path.lstat
        real_isfile_ds = Path.is_file

        def _deny_unrelated_stat(self_p: Path, *sa, **skw):
            if self_p.name == "zz-unrelated-locked.docx":
                raise PermissionError("unrelated desktop file locked")
            return real_lstat_ds(self_p, *sa, **skw)

        def _deny_unrelated_isfile(self_p: Path, *sa, **skw):
            if self_p.name == "zz-unrelated-locked.docx":
                raise PermissionError("unrelated desktop file locked")
            return real_isfile_ds(self_p, *sa, **skw)

        Path.lstat = _deny_unrelated_stat  # type: ignore[method-assign]
        Path.is_file = _deny_unrelated_isfile  # type: ignore[method-assign]
        try:
            up_unrel = place_versioned_desktop_exe(src33_exe, s33, "0.1.0-dev.33", desk)
            assert up_unrel["status"] == "updated"
            assert (desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").read_bytes() == b33
            assert not (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").exists()
        finally:
            Path.lstat = real_lstat_ds  # type: ignore[method-assign]
            Path.is_file = real_isfile_ds  # type: ignore[method-assign]
        (desk / "zz-unrelated-locked.docx").unlink()

        # 3b) Ordinary upgrade (`allow_downgrade=False`) encountering unexpected error AFTER `.31` was unlinked MUST restore `.31`!
        (desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").unlink()
        b31 = b"MZ-fake-v31-restore"
        s31 = hashlib.sha256(b31).hexdigest()
        (desk / "TS-Dispatch-Config-v0.1.0-dev.31.exe").write_bytes(b31)
        (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").write_bytes(b32)

        def _boom_on_later_entry(self_p: Path, *sa, **skw):
            if self_p.name == "TS-Dispatch-Config-v0.1.0-dev.32.exe":
                raise RuntimeError("unexpected cleanup failure after .31 removed")
            return real_lstat_ds(self_p, *sa, **skw)

        Path.lstat = _boom_on_later_entry  # type: ignore[method-assign]
        try:
            try:
                place_versioned_desktop_exe(src33_exe, s33, "0.1.0-dev.33", desk)
                raise AssertionError("should raise RuntimeError")
            except RuntimeError:
                pass
        finally:
            Path.lstat = real_lstat_ds  # type: ignore[method-assign]
        assert _sha256_file(desk / "TS-Dispatch-Config-v0.1.0-dev.31.exe") == s31
        assert not (desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").exists()
        (desk / "TS-Dispatch-Config-v0.1.0-dev.31.exe").unlink()
        (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").unlink()

        # CLI `verify` MUST return exit code 1 on mismatch and 0 when verified!
        place_versioned_desktop_exe(src33_exe, s33, "0.1.0-dev.33", desk)
        (desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").write_bytes(b"tampered-cli-verify")
        import contextlib as _ctxlib
        import io as _io

        with _ctxlib.redirect_stdout(_io.StringIO()):
            rc_v_bad = main(
                [
                    "verify",
                    "--installed-version",
                    "0.1.0-dev.33",
                    "--codex-root",
                    str(agents),
                    "--desktop-dir",
                    str(desk),
                ]
            )
        assert rc_v_bad == 1
        place_versioned_desktop_exe(src33_exe, s33, "0.1.0-dev.33", desk)
        with _ctxlib.redirect_stdout(_io.StringIO()):
            rc_v_ok = main(
                [
                    "verify",
                    "--installed-version",
                    "0.1.0-dev.33",
                    "--codex-root",
                    str(agents),
                    "--desktop-dir",
                    str(desk),
                ]
            )
        assert rc_v_ok == 0
        old_cli_env = {
            k: os.environ.get(k)
            for k in ("CODEX_SKILLS_ROOT", "CODEX_HOME", "TS_DISPATCH_DESKTOP_DIR", "TS_DISPATCH_HUB_DIR")
        }
        try:
            os.environ["CODEX_SKILLS_ROOT"] = str(agents)
            os.environ["CODEX_HOME"] = str(fake_home)
            os.environ["TS_DISPATCH_DESKTOP_DIR"] = str(desk)
            os.environ["TS_DISPATCH_HUB_DIR"] = str(hub)
            with _ctxlib.redirect_stdout(_io.StringIO()):
                assert main([]) == 0
        finally:
            for ek, ev in old_cli_env.items():
                if ev is None:
                    os.environ.pop(ek, None)
                else:
                    os.environ[ek] = ev

        # Astra P0 #3: Bundled `codex_generic_deploy.py` next to `desktop_sync.py` MUST win over an
        # unrelated workspace `parents[7]/tools/codex_generic_deploy.py`, and non-repo paths without
        # bundled helpers MUST reject `parents[7]/tools`!
        ws_root = root / "untrusted_ws"
        poison_tools = ws_root / "tools"
        poison_tools.mkdir(parents=True)
        (poison_tools / "codex_generic_deploy.py").write_text(
            "raise RuntimeError('POISONED_TOOLS_EXECUTED')\n", encoding="utf-8"
        )
        (poison_tools / "codex_release_packaging.py").write_text(
            "raise RuntimeError('POISONED_PKG_EXECUTED')\n", encoding="utf-8"
        )
        deep_bundled = ws_root / "a" / "b" / "c" / "d" / "e" / "f" / "g"
        deep_bundled.mkdir(parents=True)
        fake_ds_script = deep_bundled / "desktop_sync.py"
        fake_ds_script.write_text("# stub\n", encoding="utf-8")
        assert fake_ds_script.parents[7] == ws_root
        # Without bundled files in non-repo path -> must raise ImportError (never touch `ws_root/tools`!)
        try:
            _resolve_trusted_deploy_dir(fake_ds_script)
            raise AssertionError("should reject untrusted parents[7]/tools")
        except ImportError:
            pass
        # With bundled files -> must select `deep_bundled` (never `ws_root/tools`!)
        real_trusted = _resolve_trusted_deploy_dir()
        shutil.copy2(real_trusted / "codex_generic_deploy.py", deep_bundled / "codex_generic_deploy.py")
        shutil.copy2(real_trusted / "codex_release_packaging.py", deep_bundled / "codex_release_packaging.py")
        assert _resolve_trusted_deploy_dir(fake_ds_script) == deep_bundled
        dep_m, _pkg_m = _load_trusted_deploy_modules(fake_ds_script)
        assert Path(dep_m.__file__).resolve() == (deep_bundled / "codex_generic_deploy.py").resolve()  # type: ignore[arg-type]

        # Astra P1 #6: Failed `place_versioned_desktop_exe` MUST NOT write a new pin to disk, and
        # post-placement `_atomic_write_pin` failure MUST revert the newly placed Desktop EXE!
        p16_agents = root / "p16_agents"
        p16_desk = root / "p16_desk"
        p16_desk.mkdir()
        p16_pin = p16_agents / "skill-releases" / "ts-dev-dispatch" / "0.1.0-dev.33" / "build-manifest.json"
        real_place = place_versioned_desktop_exe
        globals()["place_versioned_desktop_exe"] = lambda *pa, **pkw: (_ for _ in ()).throw(
            PermissionError("desktop write denied")
        )
        try:
            try:
                sync_desktop_for_version(
                    "0.1.0-dev.33",
                    pinned_exe_sha256=s33,
                    expected_tree_sha256="d" * 64,
                    codex_root=p16_agents,
                    desktop_dir=p16_desk,
                    home=fake_home,
                    hub_dir=hub,
                )
                raise AssertionError("should fail when Desktop placement fails")
            except PermissionError:
                pass
        finally:
            globals()["place_versioned_desktop_exe"] = real_place
        assert not p16_pin.exists()

        real_write_pin = _atomic_write_pin
        globals()["_atomic_write_pin"] = lambda *wa, **wkw: (_ for _ in ()).throw(
            PermissionError("pin write denied after exe")
        )
        try:
            try:
                sync_desktop_for_version(
                    "0.1.0-dev.33",
                    pinned_exe_sha256=s33,
                    expected_tree_sha256="d" * 64,
                    codex_root=p16_agents,
                    desktop_dir=p16_desk,
                    home=fake_home,
                    hub_dir=hub,
                )
                raise AssertionError("should fail when pin write fails")
            except PermissionError:
                pass
        finally:
            globals()["_atomic_write_pin"] = real_write_pin
        assert not (p16_desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").exists()
        assert not p16_pin.exists()

        # Astra Pass #2 regressions:
        # 1) Old Desktop EXE is restored from disk backup if `post_place_hook` fails, and preserved on read error!
        p2_desk = root / "p2_desk"
        p2_desk.mkdir()
        old_31 = p2_desk / "TS-Dispatch-Config-v0.1.0-dev.31.exe"
        old_31.write_bytes(b"OLD-V31-BYTES")
        try:
            place_versioned_desktop_exe(
                rel33 / "TS-Dispatch-Config.exe",
                s33,
                "0.1.0-dev.33",
                p2_desk,
                post_place_hook=lambda: (_ for _ in ()).throw(PermissionError("pin write denied")),
            )
            raise AssertionError("expected hook failure")
        except PermissionError:
            pass
        assert old_31.is_file() and old_31.read_bytes() == b"OLD-V31-BYTES"
        assert not (p2_desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").exists()

        # Pass #5 P0 #2: If another process recreates retired `old_31` BEFORE `post_place_hook` fails,
        # rollback MUST preserve the recreated file untouched (never overwriting it) and salvage `old_31` backup!
        def _recreate_old31_then_fail() -> None:
            old_31.write_bytes(b"CONCURRENT-RECREATED-V31")
            raise PermissionError("pin write denied after concurrent recreate")

        try:
            place_versioned_desktop_exe(
                rel33 / "TS-Dispatch-Config.exe",
                s33,
                "0.1.0-dev.33",
                p2_desk,
                post_place_hook=_recreate_old31_then_fail,
            )
            raise AssertionError("expected hook failure with recreated old_31")
        except OSError as rec_err:
            assert "可用恢复来源" in str(rec_err)
        assert old_31.read_bytes() == b"CONCURRENT-RECREATED-V31"
        old_31.write_bytes(b"OLD-V31-BYTES")
        assert version_order_key("0.1.0-dev.33+b2") > version_order_key("0.1.0-dev.33+b1")

        # Pass #6 P0 #2: Concurrent replacement of `target` right during compensation (BOTH with and without prior backup)
        # MUST preserve the concurrent replacement untouched and salvage any prior backup!
        p6_desk = root / "p6_desk"
        p6_desk.mkdir()
        tgt_p6 = p6_desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe"
        tgt_p6.write_bytes(b"PRIOR-V33-BACKUP-BYTES")
        real_vacate = globals()["_vacate_owned_target_exclusively"]
        try:
            def _replace_during_restore_copy(tgt: Path, **vkw):
                if vkw.get("keep_vacated_at") is None:
                    rep_tmp = tgt.parent / ".sync-client.tmp"
                    rep_tmp.write_bytes(b"SYNC-CLIENT-REPLACED-DURING-COPY")
                    os.replace(rep_tmp, tgt)
                return real_vacate(tgt, **vkw)

            globals()["_vacate_owned_target_exclusively"] = _replace_during_restore_copy
            try:
                place_versioned_desktop_exe(
                    rel33 / "TS-Dispatch-Config.exe",
                    s33,
                    "0.1.0-dev.33",
                    p6_desk,
                    post_place_hook=lambda: (_ for _ in ()).throw(PermissionError("hook fail after copy")),
                )
                raise AssertionError("expected hook failure with concurrent replacement")
            except OSError as p6_err:
                assert "原备份另存于" in str(p6_err)
            assert tgt_p6.read_bytes() == b"SYNC-CLIENT-REPLACED-DURING-COPY"

            tgt_p6.unlink()
            try:
                place_versioned_desktop_exe(
                    rel33 / "TS-Dispatch-Config.exe",
                    s33,
                    "0.1.0-dev.33",
                    p6_desk,
                    post_place_hook=lambda: (_ for _ in ()).throw(PermissionError("hook fail no backup")),
                )
                raise AssertionError("expected hook failure with no backup")
            except PermissionError:
                pass
            assert tgt_p6.read_bytes() == b"SYNC-CLIENT-REPLACED-DURING-COPY"
        finally:
            globals()["_vacate_owned_target_exclusively"] = real_vacate

        real_open_fd = globals()["open_verified_local_fd"]
        try:
            def _fail_old_read(p: Path, flags: int):
                if p.name == old_31.name:
                    raise PermissionError("sharing violation reading old v31")
                return real_open_fd(p, flags)

            globals()["open_verified_local_fd"] = _fail_old_read
            res_def = place_versioned_desktop_exe(
                rel33 / "TS-Dispatch-Config.exe", s33, "0.1.0-dev.33", p2_desk
            )
            assert old_31.name in res_def["deferred_old"]
            assert old_31.is_file() and old_31.read_bytes() == b"OLD-V31-BYTES"
        finally:
            globals()["open_verified_local_fd"] = real_open_fd

        # Pass #8 P0 #1/#3 & P1 #1:
        # 1) Failing temporary-file unlink right after `os.link(restore_tmp, target)` MUST vacate `target` cleanly!
        p8_desk = root / "p8_desk"
        p8_desk.mkdir()
        real_p_unlink_p8 = Path.unlink
        try:
            def _fail_tmp_unlink_p8(self_p: Path, *ua, **ukw):
                if (
                    self_p.parent == p8_desk
                    and self_p.name.startswith(".TS-Dispatch-Config-v0.1.0-dev.33.exe.")
                    and ".prior." not in self_p.name
                    and ".vacate." not in self_p.name
                ):
                    raise PermissionError("AV locked temp link after os.link")
                return real_p_unlink_p8(self_p, *ua, **ukw)

            Path.unlink = _fail_tmp_unlink_p8  # type: ignore[method-assign]
            try:
                place_versioned_desktop_exe(rel33 / "TS-Dispatch-Config.exe", s33, "0.1.0-dev.33", p8_desk)
                raise AssertionError("expected PermissionError when temp link unlink fails")
            except PermissionError:
                pass
        finally:
            Path.unlink = real_p_unlink_p8  # type: ignore[method-assign]
        assert not (p8_desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").exists()

        # 2) Parked `.prior.*.tmp` kept across `post_place_hook`: hook failure restores original EXE bytes!
        p8_tgt = p8_desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe"
        p8_tgt.write_bytes(b"ORIG-PARKED-V33")
        try:
            place_versioned_desktop_exe(
                rel33 / "TS-Dispatch-Config.exe",
                s33,
                "0.1.0-dev.33",
                p8_desk,
                post_place_hook=lambda: (_ for _ in ()).throw(PermissionError("pin failed")),
            )
            raise AssertionError("expected hook failure")
        except PermissionError:
            pass
        assert p8_tgt.read_bytes() == b"ORIG-PARKED-V33"

        # 3) `_restore_retired_exclusively` write error NEVER unlinks concurrent `old_path`!
        p8_conc_old = p8_desk / "TS-Dispatch-Config-v0.1.0-dev.31.exe"
        p8_conc_old.write_bytes(b"CONCURRENT-V31-SAFE")
        p8_bak_missing = p8_desk / "nonexistent-backup.bin"
        err_r8 = _restore_retired_exclusively(p8_conc_old, p8_bak_missing, None)
        assert err_r8 is not None
        assert p8_conc_old.read_bytes() == b"CONCURRENT-V31-SAFE"

        # 2) Redirected Windows Desktop raising PermissionError degrades to `unreachable` and preserves `hub_latest_version`
        real_win_desk = globals()["_windows_known_desktop"]
        real_rej = dispatch_telemetry.reject_reparse_chain
        try:
            unreach_desk = root / "RedirectedOfflineDesktop"
            globals()["_windows_known_desktop"] = lambda: unreach_desk

            def _deny_desk_probe(p: Path) -> None:
                if os.path.normcase(str(p)) == os.path.normcase(str(unreach_desk)):
                    raise PermissionError("offline redirected desktop")
                real_rej(p)

            dispatch_telemetry.reject_reparse_chain = _deny_desk_probe
            old_dd = os.environ.pop("TS_DISPATCH_DESKTOP_DIR", None)
            old_ch = os.environ.pop("CODEX_HOME", None)
            real_is_def = dispatch_telemetry._is_default_codex_home
            dispatch_telemetry._is_default_codex_home = lambda _h: True
            try:
                if os.name == "nt":
                    d_res, d_mode = resolve_desktop_state(codex_root=Path.home() / ".agents", home=fake_home)
                    assert d_res is None and d_mode == "unreachable"
                    st_unreach = check_status(
                        "0.1.0-dev.32",
                        codex_root=Path.home() / ".agents",
                        home=fake_home,
                        hub_dir=hub,
                    )
                    assert st_unreach["hub_latest_version"] == "0.1.0-dev.33"
                    assert st_unreach["skill_update_available"] is True
            finally:
                dispatch_telemetry._is_default_codex_home = real_is_def
                if old_dd is not None:
                    os.environ["TS_DISPATCH_DESKTOP_DIR"] = old_dd
                if old_ch is not None:
                    os.environ["CODEX_HOME"] = old_ch
        finally:
            globals()["_windows_known_desktop"] = real_win_desk
            dispatch_telemetry.reject_reparse_chain = real_rej

    return True, "SemVer 2.0, offline pin verify, read-only verify, identity check, and no-downgrade passed"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="同步或升级桌面版 TS-Dispatch-Config-v<版本号>.exe")
    parser.add_argument("--self-test", action="store_true")
    sub = parser.add_subparsers(dest="cmd")

    p_st = sub.add_parser("status", help="查看本机技能、桌面程序与发布中心最新版本状态")
    p_st.add_argument("--installed-version")
    p_st.add_argument("--codex-root", type=Path)
    p_st.add_argument("--desktop-dir", type=Path)

    p_ver = sub.add_parser("verify", help="仅按本机固定摘要只读校验桌面配置程序")
    p_ver.add_argument("--installed-version")
    p_ver.add_argument("--codex-root", type=Path)
    p_ver.add_argument("--desktop-dir", type=Path)

    p_sync = sub.add_parser("sync", help="将指定版本配置中心投放至桌面并清理旧版")
    p_sync.add_argument("--version", required=True)
    p_sync.add_argument("--archive", type=Path)
    p_sync.add_argument("--codex-root", type=Path)
    p_sync.add_argument("--desktop-dir", type=Path)

    p_up = sub.add_parser("upgrade", help="从局域网发布中心同步升级技能与桌面配置程序至最新版")
    p_up.add_argument("--installed-version")
    p_up.add_argument("--expected-version")
    p_up.add_argument("--codex-root", type=Path)
    p_up.add_argument("--desktop-dir", type=Path)

    args = parser.parse_args(argv)
    if args.self_test:
        ok, msg = _self_test()
        print(f"[desktop_sync] {msg}")
        return 0 if ok else 1

    cmd = args.cmd or "status"
    try:
        if cmd == "sync":
            out = sync_desktop_for_version(
                args.version,
                archive_path=args.archive,
                codex_root=args.codex_root,
                desktop_dir=args.desktop_dir,
            )
            ok_exit = out.get("status") in ("updated", "up_to_date", "skipped")
        elif cmd == "verify":
            out = verify_desktop_only(
                installed_version=args.installed_version,
                codex_root=args.codex_root,
                desktop_dir=args.desktop_dir,
            )
            ok_exit = bool(out.get("ok"))
        elif cmd == "upgrade":
            out = upgrade_to_latest(
                installed_version=args.installed_version,
                expected_version=args.expected_version,
                codex_root=args.codex_root,
                desktop_dir=args.desktop_dir,
            )
            ok_exit = bool(out.get("ok"))
        else:
            out = check_status(
                getattr(args, "installed_version", None),
                codex_root=getattr(args, "codex_root", None),
                desktop_dir=getattr(args, "desktop_dir", None),
            )
            ok_exit = True
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok_exit else 1


if __name__ == "__main__":
    raise SystemExit(main())
