# -*- coding: utf-8 -*-
"""Automatic versioned Desktop configurator placement and LAN release auto-update.

Places `TS-Dispatch-Config-v<version>.exe` onto the user's Windows Desktop, removes
superseded `TS-Dispatch-Config*.exe` files cleanly after SHA-256 verification, and
keeps the local skill + Desktop configurator synchronized with the latest verified
release in `<hub_dir>/08_正式发布/v<version>/`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import dispatch_telemetry

RELEASES_SUBDIR = "08_正式发布"
VERSION_SAFE_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._+-]{0,47}\Z")
DESKTOP_APP_RE = re.compile(
    r"^TS-Dispatch-Config(?:-v([0-9A-Za-z][0-9A-Za-z._+-]{0,47}))?\.exe\Z",
    re.IGNORECASE,
)
SHA256_RE = re.compile(r"\b([0-9a-fA-F]{64})\b")
REPARSE_POINT = 0x400


def _is_link(path: Path) -> bool:
    if not path.exists() and not path.is_symlink():
        return False
    st = path.lstat()
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & REPARSE_POINT)


def validate_version(version: str) -> str:
    ver = str(version or "").strip()
    if ver.lower().startswith("v") and len(ver) > 1 and ver[1].isdigit():
        ver = ver[1:]
    if not ver or ".." in ver or not VERSION_SAFE_RE.fullmatch(ver):
        raise ValueError(f"非法版本号: {version!r}")
    return ver


def version_sort_key(version: str) -> tuple:
    """Order semver + prerelease properly: 0.1.0-dev.9 < 0.1.0-dev.32 < 0.1.0-dev.33 < 0.1.0."""
    ver = validate_version(version)
    base, sep, pre = ver.partition("-")
    nums: list[int] = []
    for part in base.split("."):
        nums.append(int(part) if part.isdigit() else 0)
    while len(nums) < 3:
        nums.append(0)
    if not sep:
        return (*nums[:3], 1, ())
    pre_parts: list[tuple[int, int | str]] = []
    for token in re.split(r"[._-]+", pre):
        if token.isdigit():
            pre_parts.append((1, int(token)))
        else:
            pre_parts.append((0, token.lower()))
    return (*nums[:3], 0, tuple(pre_parts))


def desktop_exe_name(version: str) -> str:
    return f"TS-Dispatch-Config-v{validate_version(version)}.exe"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_expected_sha(artifact: Path, manifest_sha: str | None = None) -> str | None:
    if manifest_sha and SHA256_RE.fullmatch(manifest_sha.strip()):
        return manifest_sha.strip().lower()
    sidecar = Path(str(artifact) + ".sha256")
    if sidecar.is_file():
        try:
            m = SHA256_RE.search(sidecar.read_text(encoding="utf-8", errors="replace"))
            if m:
                return m.group(1).lower()
        except OSError:
            pass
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
    """Resolve target Desktop folder; isolated temp roots in tests return None unless overridden."""
    if explicit_dir is not None:
        return Path(explicit_dir).expanduser().resolve()

    env_val = os.environ.get("TS_DISPATCH_DESKTOP_DIR")
    if env_val is not None:
        trimmed = env_val.strip()
        if not trimmed or trimmed.lower() in ("off", "none", "0", "false"):
            return None
        return Path(trimmed).expanduser().resolve()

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
    return desk if desk.is_dir() else None


def inspect_desktop_apps(desktop_dir: Path | None) -> list[dict[str, str]]:
    if desktop_dir is None or not desktop_dir.is_dir():
        return []
    found: list[dict[str, str]] = []
    try:
        for entry in sorted(desktop_dir.iterdir()):
            if not entry.is_file() or _is_link(entry):
                continue
            m = DESKTOP_APP_RE.match(entry.name)
            if m:
                found.append(
                    {
                        "name": entry.name,
                        "path": str(entry),
                        "version": m.group(1) or "unversioned",
                    }
                )
    except OSError:
        return []
    found.sort(
        key=lambda x: version_sort_key(x["version"]) if x["version"] != "unversioned" else (0, 0, 0, -1, ()),
        reverse=True,
    )
    return found


def _parse_release_dir(rel_dir: Path) -> dict[str, object] | None:
    manifest_file = rel_dir / "build-manifest.json"
    ver: str | None = None
    exe_sha: str | None = None
    zip_sha: str | None = None
    zip_file: Path | None = None

    if manifest_file.is_file():
        try:
            mf = json.loads(manifest_file.read_text(encoding="utf-8"))
            ver = validate_version(str(mf.get("version") or ""))
            c_app = mf.get("config_app") or {}
            s_arc = mf.get("skill_archive") or {}
            exe_sha = _read_expected_sha(rel_dir / "TS-Dispatch-Config.exe", c_app.get("sha256"))
            cand_zip = rel_dir / f"ts-dev-dispatch-{ver}.zip"
            if cand_zip.is_file():
                zip_file = cand_zip
                zip_sha = _read_expected_sha(cand_zip, s_arc.get("sha256"))
        except (OSError, ValueError, TypeError):
            ver = None

    if ver is None:
        dir_name = rel_dir.name
        if not re.match(r"^v?\d+\.\d+", dir_name, re.IGNORECASE):
            return None
        try:
            ver = validate_version(dir_name)
        except ValueError:
            return None

    exe_file = rel_dir / "TS-Dispatch-Config.exe"
    if not exe_file.is_file():
        alt = rel_dir / desktop_exe_name(ver)
        exe_file = alt if alt.is_file() else exe_file
    if not exe_file.is_file():
        return None

    if exe_sha is None:
        exe_sha = _read_expected_sha(exe_file)
    if not exe_sha:
        return None

    if zip_file is None:
        cand_zip = rel_dir / f"ts-dev-dispatch-{ver}.zip"
        if cand_zip.is_file():
            zip_file = cand_zip
            zip_sha = _read_expected_sha(cand_zip)

    return {
        "version": ver,
        "dir": str(rel_dir),
        "exe_path": exe_file,
        "exe_sha256": exe_sha,
        "zip_path": zip_file,
        "zip_sha256": zip_sha,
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
    rel_root = target_hub / RELEASES_SUBDIR
    try:
        if not rel_root.is_dir():
            return []
        items: list[dict[str, object]] = []
        for sub in rel_root.iterdir():
            if sub.is_dir():
                parsed = _parse_release_dir(sub)
                if parsed is not None:
                    items.append(parsed)
        items.sort(key=lambda x: version_sort_key(str(x["version"])), reverse=True)
        return items
    except OSError:
        return []


def find_exe_source(
    version: str,
    *,
    archive_path: Path | None = None,
    cfg: dict | None = None,
    home: Path | None = None,
    hub_dir: Path | None = None,
) -> tuple[Path, str] | None:
    """Locate a SHA-256 verified TS-Dispatch-Config executable for `version`."""
    ver = validate_version(version)

    # 1. Sibling directory next to archive being installed
    if archive_path is not None:
        parent = archive_path.resolve().parent
        parsed = _parse_release_dir(parent)
        if parsed and parsed["version"] == ver:
            exe_p = Path(parsed["exe_path"])  # type: ignore[arg-type]
            exp_sha = str(parsed["exe_sha256"])
            if _sha256_file(exe_p) == exp_sha:
                return exe_p, exp_sha
        elif parsed is None:
            for cand_name in (desktop_exe_name(ver), "TS-Dispatch-Config.exe"):
                cand_exe = parent / cand_name
                if cand_exe.is_file():
                    exp_sha_opt = _read_expected_sha(cand_exe)
                    if exp_sha_opt and _sha256_file(cand_exe) == exp_sha_opt:
                        return cand_exe, exp_sha_opt

    # 2. Currently running frozen green executable (if its bundled version matches)
    if getattr(sys, "frozen", False):
        cur_exe = Path(sys.executable)
        if cur_exe.is_file() and cur_exe.suffix.lower() == ".exe":
            meipass = getattr(sys, "_MEIPASS", None)
            rel_json = (Path(meipass) / "RELEASE.json") if meipass else None
            if rel_json and rel_json.is_file():
                try:
                    b_ver = validate_version(json.loads(rel_json.read_text(encoding="utf-8")).get("version", ""))
                    if b_ver == ver:
                        return cur_exe, _sha256_file(cur_exe)
                except (OSError, ValueError, TypeError):
                    pass

    # 3. LAN Release Hub (`<hub_dir>/08_正式发布/v<ver>/`)
    for rel in discover_hub_releases(cfg=cfg, home=home, hub_dir=hub_dir):
        if rel["version"] == ver:
            exe_p = Path(rel["exe_path"])  # type: ignore[arg-type]
            exp_sha = str(rel["exe_sha256"])
            if _sha256_file(exe_p) == exp_sha:
                return exe_p, exp_sha

    return None


def _schedule_delayed_unlink_windows(old_file: Path, desktop_dir: Path) -> bool:
    """Delete a currently-running old Desktop EXE right after its window closes."""
    if os.name != "nt" or old_file.parent.resolve() != desktop_dir.resolve():
        return False
    if not DESKTOP_APP_RE.match(old_file.name):
        return False
    raw = str(old_file)
    if any(ch in raw for ch in ('"', "&", "|", "<", ">", "\r", "\n", "^")):
        return False
    try:
        subprocess.Popen(
            ["cmd.exe", "/d", "/c", f'ping -n 5 127.0.0.1 >nul & del /f /q "{raw}"'],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return True
    except OSError:
        return False


def place_versioned_desktop_exe(
    source_exe: Path,
    expected_sha256: str,
    version: str,
    desktop_dir: Path,
) -> dict[str, object]:
    """Atomically write `TS-Dispatch-Config-v<version>.exe` to Desktop and remove older copies."""
    ver = validate_version(version)
    exp_sha = expected_sha256.strip().lower()
    if not SHA256_RE.fullmatch(exp_sha):
        raise ValueError("缺少有效的 EXE SHA-256 校验值")
    if _is_link(desktop_dir) or not desktop_dir.is_dir():
        raise ValueError(f"桌面目录不可用: {desktop_dir}")

    target_name = desktop_exe_name(ver)
    target = desktop_dir / target_name
    if _is_link(target):
        raise ValueError("桌面目标路径不能是符号链接")

    copied = False
    if target.is_file() and _sha256_file(target) == exp_sha:
        copied = False
    else:
        actual_src_sha = _sha256_file(source_exe)
        if actual_src_sha != exp_sha:
            raise ValueError("源配置程序 SHA-256 校验失败，拒绝投放桌面")
        tmp = desktop_dir / f".{target_name}.tmp-{os.getpid()}"
        try:
            shutil.copy2(source_exe, tmp)
            if _sha256_file(tmp) != exp_sha:
                raise ValueError("桌面写入后 SHA-256 校验不匹配")
            os.replace(tmp, target)
            copied = True
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    removed: list[str] = []
    deferred: list[str] = []
    for item in desktop_dir.iterdir():
        if item.name.casefold() == target_name.casefold():
            continue
        if not item.is_file() or _is_link(item):
            continue
        if not DESKTOP_APP_RE.match(item.name):
            continue
        try:
            item.unlink()
            removed.append(item.name)
        except PermissionError:
            if _schedule_delayed_unlink_windows(item, desktop_dir):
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


def sync_desktop_for_version(
    version: str,
    *,
    archive_path: Path | None = None,
    codex_root: Path | None = None,
    desktop_dir: Path | None = None,
    cfg: dict | None = None,
    home: Path | None = None,
    hub_dir: Path | None = None,
) -> dict[str, object]:
    desk = resolve_desktop_dir(explicit_dir=desktop_dir, codex_root=codex_root, home=home)
    if desk is None:
        return {"status": "skipped", "reason": "desktop_disabled_or_isolated"}

    ver = validate_version(version)
    target = desk / desktop_exe_name(ver)
    # Fast path when already placed & clean
    existing_apps = inspect_desktop_apps(desk)
    if (
        target.is_file()
        and len(existing_apps) == 1
        and existing_apps[0]["name"].casefold() == target.name.casefold()
    ):
        return {
            "status": "up_to_date",
            "version": ver,
            "path": str(target),
            "name": target.name,
            "removed_old": [],
            "deferred_old": [],
        }

    src = find_exe_source(ver, archive_path=archive_path, cfg=cfg, home=home, hub_dir=hub_dir)
    if src is None:
        return {"status": "unavailable", "version": ver, "desktop_dir": str(desk)}
    exe_path, exe_sha = src
    return place_versioned_desktop_exe(exe_path, exe_sha, ver, desk)


def check_status(
    installed_version: str | None,
    *,
    codex_root: Path | None = None,
    desktop_dir: Path | None = None,
    cfg: dict | None = None,
    home: Path | None = None,
    hub_dir: Path | None = None,
) -> dict[str, object]:
    desk = resolve_desktop_dir(explicit_dir=desktop_dir, codex_root=codex_root, home=home)
    desk_apps = inspect_desktop_apps(desk)
    top_desk = desk_apps[0] if desk_apps else None

    releases = discover_hub_releases(cfg=cfg, home=home, hub_dir=hub_dir)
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
    target_ver = hub_ver or inst_ver
    desk_synced = bool(
        top_desk
        and target_ver
        and top_desk["version"] != "unversioned"
        and version_sort_key(top_desk["version"]) >= version_sort_key(target_ver)
        and len(desk_apps) == 1
    )

    return {
        "installed_version": inst_ver,
        "desktop_dir": str(desk) if desk else None,
        "desktop_app": top_desk,
        "desktop_synced": desk_synced,
        "hub_latest_version": hub_ver,
        "skill_update_available": skill_outdated,
        "can_sync_or_upgrade": bool(latest_hub or (inst_ver and find_exe_source(inst_ver, cfg=cfg, home=home, hub_dir=hub_dir))),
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
    """Upgrade local skill + Desktop versioned EXE to the newest verified Hub release."""
    eff_codex_root = (codex_root or Path(os.environ.get("CODEX_SKILLS_ROOT") or (Path.home() / ".agents"))).resolve()
    releases = discover_hub_releases(cfg=cfg, home=home, hub_dir=hub_dir)

    if not releases:
        if not installed_version:
            raise ValueError("未在局域网发布中心发现可用版本，且本机尚未安装技能")
        desk_res = sync_desktop_for_version(
            installed_version,
            codex_root=eff_codex_root,
            desktop_dir=desktop_dir,
            cfg=cfg,
            home=home,
            hub_dir=hub_dir,
        )
        return {"ok": True, "version": installed_version, "skill_upgraded": False, "desktop": desk_res}

    latest = releases[0]
    latest_ver = str(latest["version"])
    exe_path = Path(latest["exe_path"])  # type: ignore[arg-type]
    exe_sha = str(latest["exe_sha256"])
    zip_path = latest.get("zip_path")
    zip_sha = latest.get("zip_sha256")

    if _sha256_file(exe_path) != exe_sha:
        raise ValueError(f"发布中心 {latest_ver} 配置程序 SHA-256 校验失败")

    skill_upgraded = False
    need_skill = True
    if installed_version:
        try:
            need_skill = version_sort_key(latest_ver) > version_sort_key(installed_version)
        except ValueError:
            need_skill = True

    if need_skill:
        if isinstance(zip_path, Path) and zip_path.is_file() and isinstance(zip_sha, str) and zip_sha:
            if _sha256_file(zip_path) != zip_sha:
                raise ValueError(f"发布中心 {latest_ver} 技能包 SHA-256 校验失败")
            try:
                import codex_generic_deploy

                codex_generic_deploy.install(
                    zip_path, zip_sha, eff_codex_root, sync_desktop=False
                )
                skill_upgraded = True
            except ImportError:
                cp = subprocess.run(
                    [str(exe_path), "--install-skill"],
                    env={
                        **os.environ,
                        "CODEX_SKILLS_ROOT": str(eff_codex_root),
                        "TS_DISPATCH_DESKTOP_DIR": "off",
                    },
                    capture_output=True,
                    text=True,
                    timeout=60,
                    check=False,
                )
                if cp.returncode != 0:
                    raise RuntimeError(f"调用新版配置程序安装技能失败: {cp.stderr or cp.stdout}")
                skill_upgraded = True
        else:
            raise ValueError(f"发布中心 {latest_ver} 缺少经过校验的技能 ZIP 包")

    desk = resolve_desktop_dir(explicit_dir=desktop_dir, codex_root=eff_codex_root, home=home)
    if desk is not None:
        desk_res = place_versioned_desktop_exe(exe_path, exe_sha, latest_ver, desk)
    else:
        desk_res = {"status": "skipped", "reason": "desktop_disabled_or_isolated"}

    return {
        "ok": True,
        "version": latest_ver,
        "skill_upgraded": skill_upgraded,
        "desktop": desk_res,
    }


def _self_test() -> tuple[bool, str]:
    import tempfile

    assert version_sort_key("0.1.0-dev.9") < version_sort_key("0.1.0-dev.32")
    assert version_sort_key("0.1.0-dev.32") < version_sort_key("0.1.0-dev.33")
    assert version_sort_key("0.1.0-dev.33") < version_sort_key("0.1.0")

    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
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
        (rel32 / "TS-Dispatch-Config.exe.sha256").write_text(f"{s32}  TS-Dispatch-Config.exe\n", encoding="utf-8")

        b33 = b"MZ-fake-v33"
        s33 = hashlib.sha256(b33).hexdigest()
        (rel33 / "TS-Dispatch-Config.exe").write_bytes(b33)
        (rel33 / "TS-Dispatch-Config.exe.sha256").write_text(f"{s33}  TS-Dispatch-Config.exe\n", encoding="utf-8")

        # Seed old unversioned + v32 files and an unrelated file on Desktop
        (desk / "TS-Dispatch-Config.exe").write_bytes(b"old")
        (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").write_bytes(b32)
        (desk / "notes.txt").write_text("keep me", encoding="utf-8")

        res = sync_desktop_for_version("0.1.0-dev.33", desktop_dir=desk, hub_dir=hub)
        assert res["status"] == "updated"
        assert (desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").read_bytes() == b33
        assert not (desk / "TS-Dispatch-Config.exe").exists()
        assert not (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").exists()
        assert (desk / "notes.txt").read_text(encoding="utf-8") == "keep me"

        st = check_status("0.1.0-dev.32", desktop_dir=desk, hub_dir=hub)
        assert st["hub_latest_version"] == "0.1.0-dev.33"
        assert st["skill_update_available"] is True
        assert st["desktop_synced"] is True

    return True, "version ordering, SHA-256 verification, atomic Desktop placement, and old-EXE cleanup passed"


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
