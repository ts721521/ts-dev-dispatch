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
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from pathlib import Path

import dispatch_telemetry
from dispatch_lock import file_lock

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
    if not ver or len(ver) > 48 or ".." in ver or not SEMVER_RE.fullmatch(ver):
        raise ValueError(f"非法版本号: {version!r}")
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


def _read_pinned_release_manifest(codex_root: Path | None, version: str) -> dict[str, str] | None:
    if codex_root is None:
        return None
    try:
        ver = validate_version(version)
        mf_path = codex_root / "skill-releases" / "ts-dev-dispatch" / ver / "build-manifest.json"
        if not mf_path.is_file() or _is_link(mf_path):
            return None
        parsed = parse_build_manifest_bytes(mf_path.read_bytes())
        if parsed and parsed["version"] == ver:
            return parsed
    except (OSError, ValueError):
        return None
    return None


def _windows_known_desktop() -> Path:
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
            hr = ctypes.windll.shell32.SHGetKnownFolderPath(
                ctypes.byref(folder_desktop), 0, None, ctypes.byref(ptr)
            )
            if hr == 0 and ptr.value:
                try:
                    return Path(ptr.value)
                finally:
                    ctypes.windll.ole32.CoTaskMemFree(ptr)
        except Exception:  # noqa: BLE001
            pass
    return Path.home() / "Desktop"


def resolve_desktop_dir(
    *,
    explicit_dir: Path | None = None,
    codex_root: Path | None = None,
    home: Path | None = None,
) -> Path | None:
    """Resolve target Desktop folder; check links BEFORE `.resolve()` and keep tests isolated."""
    if explicit_dir is not None:
        raw_p = Path(explicit_dir).expanduser()
        dispatch_telemetry.reject_reparse_chain(raw_p)
        return raw_p.resolve()

    env_val = os.environ.get("TS_DISPATCH_DESKTOP_DIR")
    if env_val is not None:
        trimmed = env_val.strip()
        if not trimmed or trimmed.lower() in ("off", "none", "0", "false"):
            return None
        raw_p = Path(trimmed).expanduser()
        dispatch_telemetry.reject_reparse_chain(raw_p)
        return raw_p.resolve()

    if os.name != "nt":
        return None

    if codex_root is not None:
        try:
            default_agents = (Path.home() / ".agents").resolve()
            if os.path.normcase(str(codex_root.resolve())) != os.path.normcase(str(default_agents)):
                return None
        except OSError:
            return None

    eff_home = dispatch_telemetry._codex_home(home)
    if not dispatch_telemetry._is_default_codex_home(eff_home):
        return None

    desk = _windows_known_desktop()
    try:
        dispatch_telemetry.reject_reparse_chain(desk)
    except ValueError:
        return None
    return desk if desk.is_dir() else None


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
        key=lambda x: version_sort_key(x["version"]) if x["version"] != "unversioned" else (-1, 0, 0, 0, ()),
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
        items.sort(key=lambda x: version_sort_key(str(x["version"])), reverse=True)
        return items
    except (OSError, ValueError):
        return []


def find_verified_exe_source(
    version: str,
    *,
    expected_tree_sha256: str | None = None,
    pinned_exe_sha256: str | None = None,
    require_pinned: bool = False,
    archive_path: Path | None = None,
    codex_root: Path | None = None,
    cfg: dict | None = None,
    home: Path | None = None,
    hub_dir: Path | None = None,
) -> tuple[Path, str, bytes | None] | None:
    """Return `(exe_path, expected_exe_sha256, manifest_bytes)` bound to `version`."""
    ver = validate_version(version)
    pinned = _read_pinned_release_manifest(codex_root, ver)
    eff_pin_exe = pinned_exe_sha256 or (pinned["exe_sha256"] if pinned else None)
    eff_pin_tree = expected_tree_sha256 or (pinned["tree_sha256"] if pinned else None)
    if require_pinned and not eff_pin_exe:
        return None

    # 1. Sibling directory next to archive being installed (must have matching build-manifest.json)
    if archive_path is not None:
        parent = archive_path.resolve().parent
        parsed = _parse_release_dir(parent)
        if parsed and parsed["version"] == ver:
            if (not eff_pin_tree or parsed["tree_sha256"] == eff_pin_tree) and (
                not eff_pin_exe or parsed["exe_sha256"] == eff_pin_exe
            ):
                return (
                    Path(parsed["exe_path"]),  # type: ignore[arg-type]
                    str(parsed["exe_sha256"]),
                    parsed["manifest_bytes"],  # type: ignore[return-value]
                )

    # 2. Currently running frozen green executable (trusted self binary)
    if getattr(sys, "frozen", False):
        cur_exe = Path(sys.executable)
        if cur_exe.is_file() and not _is_link(cur_exe) and cur_exe.suffix.lower() == ".exe":
            meipass = getattr(sys, "_MEIPASS", None)
            info_json = (Path(meipass) / "bundled_release" / "release-info.json") if meipass else None
            if info_json and info_json.is_file():
                try:
                    info = json.loads(info_json.read_text(encoding="utf-8"))
                    if isinstance(info, dict) and validate_version(str(info.get("version") or "")) == ver:
                        b_tree = str(info.get("tree_sha256") or "").lower()
                        if not eff_pin_tree or b_tree == eff_pin_tree:
                            self_sha = _sha256_file(cur_exe)
                            if not eff_pin_exe or self_sha == eff_pin_exe:
                                return cur_exe, self_sha, None
                except (OSError, ValueError, TypeError):
                    pass

    # 3. LAN Release Hub (`<hub_dir>/08_正式发布/v<ver>/`)
    for rel in discover_hub_releases(cfg=cfg, home=home, hub_dir=hub_dir):
        if rel["version"] == ver:
            if (not eff_pin_tree or rel["tree_sha256"] == eff_pin_tree) and (
                not eff_pin_exe or rel["exe_sha256"] == eff_pin_exe
            ):
                return (
                    Path(rel["exe_path"]),  # type: ignore[arg-type]
                    str(rel["exe_sha256"]),
                    rel["manifest_bytes"],  # type: ignore[return-value]
                )

    return None


def place_versioned_desktop_exe(
    source_exe: Path,
    expected_sha256: str,
    version: str,
    desktop_dir: Path,
    *,
    allow_downgrade: bool = False,
) -> dict[str, object]:
    """Copy `source_exe` via exclusive temp file, verify SHA-256 on written bytes, and prune older versions."""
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

    copied = False
    if target.is_file() and _sha256_file(target) == exp_sha:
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
            if hasher.hexdigest() != exp_sha:
                raise ValueError("源配置程序 SHA-256 校验失败，拒绝投放桌面")
            if _is_link(target):
                raise ValueError("桌面目标路径不能是符号链接")
            os.replace(tmp_path, target)
            tmp_path = None
            copied = True
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    target_key = version_sort_key(ver)
    removed: list[str] = []
    deferred: list[str] = []
    for item in desktop_dir.iterdir():
        if item.name.casefold() == target_name.casefold():
            continue
        if not item.is_file() or _is_link(item):
            continue
        m = DESKTOP_APP_RE.match(item.name)
        if not m:
            continue
        other_raw = m.group(1)
        if other_raw is not None:
            try:
                other_key = version_sort_key(other_raw)
            except ValueError:
                continue
            # Never remove a newer version on ordinary concurrent sync; allow on explicit rollback
            if not allow_downgrade and other_key > target_key:
                continue
        try:
            item.unlink()
            removed.append(item.name)
        except PermissionError:
            deferred.append(item.name)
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


def _installed_tree_sha(codex_root: Path | None, version: str) -> str | None:
    if codex_root is None:
        return None
    for cand in (
        codex_root / "skill-releases" / "ts-dev-dispatch" / version / "MANIFEST.json",
        codex_root / "skills" / "ts-dev-dispatch" / "MANIFEST.json",
    ):
        if cand.is_file() and not _is_link(cand):
            try:
                mf = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(mf, dict) and str(mf.get("version") or "") == version:
                    ts = str(mf.get("tree_sha256") or "").strip().lower()
                    if SHA256_HEX_RE.fullmatch(ts):
                        return ts
            except (OSError, ValueError, TypeError):
                pass
    return None


def sync_desktop_for_version(
    version: str,
    *,
    require_pinned: bool = False,
    allow_downgrade: bool = False,
    expected_tree_sha256: str | None = None,
    archive_path: Path | None = None,
    codex_root: Path | None = None,
    desktop_dir: Path | None = None,
    cfg: dict | None = None,
    home: Path | None = None,
    hub_dir: Path | None = None,
) -> dict[str, object]:
    eff_home = dispatch_telemetry._codex_home(home)
    desk = resolve_desktop_dir(explicit_dir=desktop_dir, codex_root=codex_root, home=eff_home)
    if desk is None:
        return {"status": "skipped", "reason": "desktop_disabled_or_isolated"}

    ver = validate_version(version)
    eff_home.mkdir(parents=True, exist_ok=True)
    with file_lock(eff_home / "desktop-sync.lock"):
        tree_sha = expected_tree_sha256 or _installed_tree_sha(codex_root, ver)
        src = find_verified_exe_source(
            ver,
            expected_tree_sha256=tree_sha,
            require_pinned=require_pinned,
            archive_path=archive_path,
            codex_root=codex_root,
            cfg=cfg,
            home=eff_home,
            hub_dir=hub_dir,
        )
        if src is None:
            return {"status": "unavailable", "version": ver, "desktop_dir": str(desk)}
        exe_path, exe_sha, mf_bytes = src
        if mf_bytes and codex_root is not None:
            rel_store = codex_root / "skill-releases" / "ts-dev-dispatch" / ver
            if rel_store.is_dir() and not _is_link(rel_store):
                pin_file = rel_store / "build-manifest.json"
                if not pin_file.exists():
                    try:
                        pin_file.write_bytes(mf_bytes)
                    except OSError:
                        pass
        return place_versioned_desktop_exe(
            exe_path, exe_sha, ver, desk, allow_downgrade=allow_downgrade
        )


def check_status(
    installed_version: str | None,
    *,
    codex_root: Path | None = None,
    desktop_dir: Path | None = None,
    cfg: dict | None = None,
    home: Path | None = None,
    hub_dir: Path | None = None,
) -> dict[str, object]:
    eff_home = dispatch_telemetry._codex_home(home)
    desk = resolve_desktop_dir(explicit_dir=desktop_dir, codex_root=codex_root, home=eff_home)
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

    skill_outdated = bool(
        hub_ver and (inst_ver is None or version_sort_key(hub_ver) > version_sort_key(inst_ver))
    )
    if inst_ver and hub_ver:
        target_ver = hub_ver if version_sort_key(hub_ver) >= version_sort_key(inst_ver) else inst_ver
    else:
        target_ver = hub_ver or inst_ver

    expected_sha: str | None = None
    if target_ver:
        src = find_verified_exe_source(
            target_ver,
            expected_tree_sha256=_installed_tree_sha(codex_root, target_ver),
            codex_root=codex_root,
            cfg=cfg,
            home=eff_home,
            hub_dir=hub_dir,
        )
        if src is not None:
            expected_sha = src[1]

    desk_verified = False
    if (
        top_desk
        and target_ver
        and expected_sha
        and top_desk["version"] == target_ver
        and len(desk_apps) == 1
    ):
        try:
            desk_verified = _sha256_file(Path(top_desk["path"])) == expected_sha
        except (OSError, ValueError):
            desk_verified = False

    return {
        "installed_version": inst_ver,
        "desktop_dir": str(desk) if desk else None,
        "desktop_app": top_desk,
        "desktop_synced": desk_verified,
        "desktop_verified": desk_verified,
        "hub_latest_version": hub_ver,
        "skill_update_available": skill_outdated,
        "can_sync_or_upgrade": bool(expected_sha or latest_hub),
    }


def upgrade_to_latest(
    *,
    installed_version: str | None = None,
    codex_root: Path | None = None,
    desktop_dir: Path | None = None,
    cfg: dict | None = None,
    home: Path | None = None,
    hub_dir: Path | None = None,
) -> dict[str, object]:
    """Copy latest Hub artifacts locally first (zero TOCTOU), verify digests, never downgrade."""
    eff_home = dispatch_telemetry._codex_home(home)
    eff_codex_root = (
        codex_root or Path(os.environ.get("CODEX_SKILLS_ROOT") or (Path.home() / ".agents"))
    ).resolve()
    eff_home.mkdir(parents=True, exist_ok=True)

    inst_ver: str | None = None
    if installed_version:
        inst_ver = validate_version(installed_version)

    releases = discover_hub_releases(cfg=cfg, home=eff_home, hub_dir=hub_dir)
    latest = releases[0] if releases else None

    # Do not downgrade Desktop EXE when local installed version leads Hub (#16)
    if latest is None or (
        inst_ver and version_sort_key(inst_ver) > version_sort_key(str(latest["version"]))
    ):
        if not inst_ver:
            raise ValueError("未在局域网发布中心发现经过校验的可用版本")
        desk_res = sync_desktop_for_version(
            inst_ver,
            codex_root=eff_codex_root,
            desktop_dir=desktop_dir,
            cfg=cfg,
            home=eff_home,
            hub_dir=hub_dir,
        )
        return {
            "ok": desk_res.get("status") in ("updated", "up_to_date"),
            "version": inst_ver,
            "skill_upgraded": False,
            "desktop": desk_res,
        }

    with file_lock(eff_home / "desktop-sync.lock"):
        eff_codex_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".hub-stage-", dir=eff_codex_root) as stage_raw:
            stage = Path(stage_raw)
            rel_dir = Path(str(latest["dir"]))
            dispatch_telemetry.reject_reparse_chain(rel_dir)

            mf_src = rel_dir / "build-manifest.json"
            staged_mf = stage / "build-manifest.json"
            shutil.copy2(mf_src, staged_mf)
            parsed = parse_build_manifest_bytes(staged_mf.read_bytes())
            if parsed is None:
                raise ValueError("发布中心 build-manifest.json 格式或摘要无效")
            latest_ver = parsed["version"]
            exe_sha = parsed["exe_sha256"]
            zip_sha = parsed["zip_sha256"]
            tree_sha = parsed["tree_sha256"]

            staged_exe = stage / "TS-Dispatch-Config.exe"
            shutil.copy2(Path(latest["exe_path"]), staged_exe)  # type: ignore[arg-type]
            if _sha256_file(staged_exe) != exe_sha:
                raise ValueError(f"发布中心 {latest_ver} 配置程序本地副本 SHA-256 校验失败")

            need_skill = inst_ver is None or version_sort_key(latest_ver) > version_sort_key(inst_ver)
            skill_upgraded = False
            if need_skill:
                zip_src = latest.get("zip_path")
                if not isinstance(zip_src, Path) or not zip_src.is_file():
                    raise ValueError(f"发布中心 {latest_ver} 缺少技能包 ts-dev-dispatch-{latest_ver}.zip")
                staged_zip = stage / f"ts-dev-dispatch-{latest_ver}.zip"
                shutil.copy2(zip_src, staged_zip)
                if _sha256_file(staged_zip) != zip_sha:
                    raise ValueError(f"发布中心 {latest_ver} 技能包本地副本 SHA-256 校验失败")

                import codex_generic_deploy
                import codex_release_packaging as packaging

                zip_mf, _ = packaging.audit_zip(staged_zip.read_bytes(), zip_sha)
                if str(zip_mf.get("version") or "") != latest_ver or str(zip_mf.get("tree_sha256") or "") != tree_sha:
                    raise ValueError("发布中心技能包内部版本或目录树摘要与 build-manifest.json 不一致")

                installed = codex_generic_deploy.install(
                    staged_zip, zip_sha, eff_codex_root, sync_desktop=False
                )
                if str(installed.get("version") or "") != latest_ver:
                    raise ValueError("技能安装后版本号核对不一致")
                skill_upgraded = True
            else:
                local_tree = _installed_tree_sha(eff_codex_root, latest_ver)
                if local_tree and local_tree != tree_sha:
                    raise ValueError("发布中心清单 tree_sha256 与本机已装版本不一致，拒绝覆盖桌面程序")

            rel_store = eff_codex_root / "skill-releases" / "ts-dev-dispatch" / latest_ver
            if rel_store.is_dir() and not _is_link(rel_store):
                shutil.copy2(staged_mf, rel_store / "build-manifest.json")

            desk = resolve_desktop_dir(explicit_dir=desktop_dir, codex_root=eff_codex_root, home=eff_home)
            if desk is not None:
                desk_res = place_versioned_desktop_exe(staged_exe, exe_sha, latest_ver, desk)
            else:
                desk_res = {"status": "skipped", "reason": "desktop_disabled_or_isolated"}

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

    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        fake_home = root / "codex_home"
        fake_home.mkdir()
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

        res = sync_desktop_for_version("0.1.0-dev.33", desktop_dir=desk, home=fake_home, hub_dir=hub)
        assert res["status"] == "updated"
        assert (desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").read_bytes() == b33
        assert not (desk / "TS-Dispatch-Config.exe").exists()
        assert not (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").exists()
        # Newer v0.2.0 must NOT be deleted when placing v0.1.0-dev.33!
        assert (desk / "TS-Dispatch-Config-v0.2.0.exe").read_bytes() == b"newer"
        (desk / "TS-Dispatch-Config-v0.2.0.exe").unlink()
        assert (desk / "notes.txt").read_text(encoding="utf-8") == "keep me"

        # Corrupting the Desktop file must report desktop_synced=False and get repaired on sync!
        (desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").write_bytes(b"truncated")
        st_bad = check_status("0.1.0-dev.33", desktop_dir=desk, home=fake_home, hub_dir=hub)
        assert st_bad["desktop_synced"] is False
        repaired = sync_desktop_for_version("0.1.0-dev.33", desktop_dir=desk, home=fake_home, hub_dir=hub)
        assert repaired["status"] == "updated"
        st_ok = check_status("0.1.0-dev.33", desktop_dir=desk, home=fake_home, hub_dir=hub)
        assert st_ok["desktop_synced"] is True

        # Local v0.1.0-dev.34 > Hub v0.1.0-dev.33 must NOT downgrade v0.1.0-dev.33/v34
        no_down = upgrade_to_latest(
            installed_version="0.1.0-dev.34",
            codex_root=root / "agents",
            desktop_dir=desk,
            home=fake_home,
            hub_dir=hub,
        )
        assert no_down["version"] == "0.1.0-dev.34"
        assert no_down["skill_upgraded"] is False

    return True, "SemVer 2.0, manifest binding, corruption repair, race-safe cleanup, and no-downgrade passed"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="同步或升级桌面版 TS-Dispatch-Config-v<版本号>.exe")
    parser.add_argument("--self-test", action="store_true")
    sub = parser.add_subparsers(dest="cmd")

    p_st = sub.add_parser("status", help="查看本机技能、桌面程序与发布中心最新版本状态")
    p_st.add_argument("--installed-version")
    p_st.add_argument("--desktop-dir", type=Path)

    p_sync = sub.add_parser("sync", help="将指定版本配置中心投放至桌面并清理旧版")
    p_sync.add_argument("--version", required=True)
    p_sync.add_argument("--archive", type=Path)
    p_sync.add_argument("--desktop-dir", type=Path)

    p_up = sub.add_parser("upgrade", help="从局域网发布中心同步升级技能与桌面配置程序至最新版")
    p_up.add_argument("--installed-version")
    p_up.add_argument("--codex-root", type=Path)
    p_up.add_argument("--desktop-dir", type=Path)

    args = parser.parse_args(argv)
    if args.self_test:
        ok, msg = _self_test()
        print(f"[desktop_sync] {msg}")
        return 0 if ok else 1

    cmd = args.cmd or "status"
    if cmd == "sync":
        out = sync_desktop_for_version(
            args.version, archive_path=args.archive, desktop_dir=args.desktop_dir
        )
    elif cmd == "upgrade":
        out = upgrade_to_latest(
            installed_version=args.installed_version,
            codex_root=args.codex_root,
            desktop_dir=args.desktop_dir,
        )
    else:
        out = check_status(args.installed_version, desktop_dir=args.desktop_dir)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
