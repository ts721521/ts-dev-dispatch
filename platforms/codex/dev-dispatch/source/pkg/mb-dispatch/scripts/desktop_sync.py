"""Versioned Windows Desktop configurator sync & LAN release upgrade helper.

Keeps Desktop `TS-Dispatch-Config-v<version>.exe` aligned with the installed
`ts-dev-dispatch` skill using local SHA-256 manifest pinning, SemVer 2.0 ordering,
no-downgrade guards, and clean rollback on failure.
"""
from __future__ import annotations

import argparse
import contextvars
from contextlib import nullcontext
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
from typing import Callable

from dispatch_lock import file_lock
import dispatch_telemetry

RELEASES_SUBDIR = "08_正式发布"
DESKTOP_APP_RE = re.compile(r"^TS-Dispatch-Config(?:-v([0-9A-Za-z._+-]+))?\.exe\Z", re.IGNORECASE)
SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?\Z"
)
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}\Z")
REPARSE_POINT = 0x400
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
MAX_PIN_MANIFEST_BYTES = 256 * 1024
MAX_EXE_BYTES = 256 * 1024 * 1024
MAX_ZIP_BYTES = 64 * 1024 * 1024
DesktopMutationLog = dict[str, tuple[int, ...] | None]
_DESKTOP_MUTATIONS: contextvars.ContextVar[DesktopMutationLog | set[str] | None] = contextvars.ContextVar(
    "ts_dispatch_desktop_mutations", default=None
)


def _placement_identity(path: Path) -> tuple[int, ...] | None:
    """Identity of a path immediately after an official write or delete."""
    try:
        info = path.lstat()
    except OSError:
        return None
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _note_desktop_mutation(path: Path | str) -> None:
    acc = _DESKTOP_MUTATIONS.get()
    if acc is None:
        return
    target = Path(path)
    identity = _placement_identity(target)
    if isinstance(acc, dict):
        acc[target.name] = identity
    else:
        acc.add(target.name)


def validate_version(version: str) -> str:
    ver = str(version or "").strip()
    m = SEMVER_RE.fullmatch(ver) if (ver and len(ver) <= 64) else None
    if m is None:
        raise ValueError(f"非法 SemVer 2.0 版本号: {version!r}")
    pre = m.group(4)
    if pre:
        for tok in pre.split("."):
            if tok.isdigit() and len(tok) > 1 and tok.startswith("0"):
                raise ValueError(f"SemVer 预发布数字段不能含前导零: {version!r}")
    return ver


def _semver_parts(version: str) -> tuple[tuple[int, int, int], int, tuple[tuple[int, int, str], ...], str]:
    m = SEMVER_RE.fullmatch(validate_version(version))
    assert m is not None
    core = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    pre = m.group(4)
    build = m.group(5) or ""
    if not pre:
        return core, 1, (), build
    ids = []
    for tok in pre.split("."):
        if tok.isdigit():
            if len(tok) > 1 and tok.startswith("0"):
                raise ValueError(f"SemVer 预发布数字段不能含前导零: {version!r}")
            ids.append((0, int(tok), ""))
        else:
            ids.append((1, 0, tok))
    return core, 0, tuple(ids), build


def version_sort_key(version: str) -> tuple:
    core, is_rel, pre, _ = _semver_parts(version)
    return (core, is_rel, pre)


def version_order_key(version: str) -> tuple:
    core, is_rel, pre, build = _semver_parts(version)
    if not build:
        return (core, is_rel, pre, 0, ())
    b_ids = tuple((0, int(t), "") if t.isdigit() else (1, 0, t) for t in build.split("."))
    return (core, is_rel, pre, 1, b_ids)


def desktop_exe_name(version: str) -> str:
    return f"TS-Dispatch-Config-v{validate_version(version)}.exe"


def _is_link(path: Path) -> bool:
    return dispatch_telemetry._is_link_or_reparse(path)


def _lstat_if_exists(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def _sha256_file(path: Path, *, max_bytes: int = MAX_EXE_BYTES) -> str:
    # Verify the file leaf (not macOS /var temp ancestors).
    dispatch_telemetry.reject_reparse_chain(path, stop_at=path.parent)
    fd = dispatch_telemetry.open_verified_local_fd(path, os.O_RDONLY, stop_at=path.parent)
    h = hashlib.sha256()
    total = 0
    with os.fdopen(fd, "rb") as fh:
        if os.fstat(fh.fileno()).st_size > max_bytes:
            raise ValueError(f"文件体积超出安全上限 ({max_bytes} bytes): {path.name}")
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"文件体积超出安全上限 ({max_bytes} bytes): {path.name}")
            h.update(chunk)
    return h.hexdigest()


def _read_json_bounded(
    path: Path, *, max_bytes: int = MAX_MANIFEST_BYTES, stop_at: Path | None = None
) -> dict:
    dispatch_telemetry.reject_reparse_chain(path, stop_at=stop_at)
    fd = dispatch_telemetry.open_verified_local_fd(path, os.O_RDONLY, stop_at=stop_at)
    with os.fdopen(fd, "rb") as fh:
        if os.fstat(fh.fileno()).st_size > max_bytes:
            raise ValueError(f"JSON 文件超过安全上限: {path}")
        raw = fh.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"JSON 文件超过安全上限: {path}")
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"JSON 内容必须是对象: {path}")
    return data


def _copy_bounded_file(src_path: Path, dst_path: Path, *, max_bytes: int) -> str:
    dispatch_telemetry.reject_reparse_chain(src_path, stop_at=src_path.parent)
    hasher = hashlib.sha256()
    total = 0
    with src_path.open("rb") as sfh:
        if os.fstat(sfh.fileno()).st_size > max_bytes:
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


def _restore_file_atomically(bak_path: Path, target: Path, *, max_bytes: int = MAX_EXE_BYTES) -> None:
    """Restore `target` from `bak_path` via an exclusively created temp handle (never truncates existing files)."""
    dispatch_telemetry.reject_reparse_chain(bak_path, stop_at=bak_path.parent)
    tmp_name = ""
    try:
        total = 0
        with bak_path.open("rb") as sfh:
            if os.fstat(sfh.fileno()).st_size > max_bytes:
                raise ValueError(f"恢复备份体积超出上限: {bak_path.name}")
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=target.parent,
                prefix=f".{target.name}.restore.",
                suffix=".tmp",
                delete=False,
            ) as dfh:
                tmp_name = dfh.name
                for chunk in iter(lambda: sfh.read(1024 * 1024), b""):
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError(f"恢复备份体积超出上限: {bak_path.name}")
                    dfh.write(chunk)
                dfh.flush()
                os.fsync(dfh.fileno())
        os.replace(tmp_name, target)
        tmp_name = ""
    finally:
        if tmp_name:
            try:
                Path(tmp_name).unlink(missing_ok=True)
            except OSError:
                pass


def _canonical_user_skills_dirs(home: Path | None = None) -> set[Path]:
    """Real `skills` directories for the default user Codex/agents layout only.

    Importantly this does NOT treat `~/.agents/skills` itself as canonical when that
    path is a symlink — otherwise a link to an arbitrary `other/skills` would whitelist
    itself. External-disk `~/.codex -> /Volumes/.../codex` is supported when the resolved
    base contains a non-symlink `skills` directory.
    """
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


def _resolve_sync_roots(
    home: Path | None = None, codex_root: Path | None = None
) -> tuple[Path, Path, bool]:
    eff_home = dispatch_telemetry._codex_home(home)
    logical_agents = Path.home() / ".agents"
    if codex_root is not None:
        eff_root = codex_root
    else:
        env_root = os.environ.get("CODEX_SKILLS_ROOT")
        eff_root = Path(env_root).expanduser() if env_root else logical_agents
    # Common Mac layout: ~/.agents/skills -> ~/.codex/skills. Operate on the real
    # skills parent so reject_reparse_chain can read manifests without rejecting the link.
    try:
        home = Path.home()
        default_roots = {(home / ".agents").resolve(), (home / ".codex").resolve()}
        logical_res = Path(eff_root).expanduser().resolve()
        # Only remap the default user install roots — never hijack a custom project root.
        if logical_res in default_roots:
            skills = Path(eff_root).expanduser() / "skills"
            if skills.is_symlink():
                real_skills = skills.resolve()
                if real_skills in _canonical_user_skills_dirs(home) and real_skills.is_dir():
                    eff_root = real_skills.parent
    except OSError:
        pass
    is_default_root = False
    try:
        home = Path.home()
        default_roots = {
            os.path.normcase(str((home / ".agents").resolve())),
            os.path.normcase(str((home / ".codex").resolve())),
        }
        # Only the original user install roots (or their remapped skills parents above)
        # enable personal Desktop placement — never a custom project that merely links skills.
        is_default_root = os.path.normcase(str(eff_root.resolve())) in default_roots or (
            os.path.normcase(str(eff_root.resolve())) == os.path.normcase(str(logical_agents.resolve()))
        )
    except OSError:
        is_default_root = False
    return eff_home, eff_root, is_default_root


def _windows_known_desktop() -> Path | None:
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


def resolve_desktop_dir(
    desktop_dir: Path | None = None,
    *,
    codex_root: Path | None = None,
    home: Path | None = None,
) -> Path | None:
    if desktop_dir is not None:
        # Check the directory itself, not OS temp ancestors (macOS /var -> /private/var).
        dispatch_telemetry.reject_reparse_chain(desktop_dir, stop_at=desktop_dir.parent)
        return desktop_dir if desktop_dir.is_dir() else None
    env_desk = os.environ.get("TS_DISPATCH_DESKTOP_DIR")
    if env_desk is not None:
        trimmed = env_desk.strip()
        if not trimmed or trimmed.lower() in ("off", "none", "0", "false"):
            return None
        p = Path(trimmed).expanduser()
        dispatch_telemetry.reject_reparse_chain(p, stop_at=p.parent)
        return p if p.is_dir() else None
    eff_home, _, is_def_root = _resolve_sync_roots(home, codex_root)
    if not is_def_root or not dispatch_telemetry._is_default_codex_home(eff_home):
        return None
    if os.name == "nt":
        desk = _windows_known_desktop()
    elif sys.platform == "darwin":
        desk = Path.home() / "Desktop"
    else:
        return None
    if desk is None:
        return None
    try:
        dispatch_telemetry.reject_reparse_chain(desk, stop_at=desk.parent)
        return desk if desk.is_dir() else None
    except (OSError, ValueError):
        return None


_LEGACY_VER_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._+-]{0,63}\Z")


def _validate_installed_version(version: str) -> str:
    """Accept SemVer 2.0 or legacy packaging-contract versions (e.g. '1')."""
    ver = str(version or "").strip()
    try:
        return validate_version(ver)
    except ValueError:
        if ver and _LEGACY_VER_RE.fullmatch(ver):
            return ver
        raise


def _version_compare_key(version: str) -> tuple:
    """Order SemVer 2.0 releases strictly above legacy non-SemVer versions."""
    ver = str(version or "").strip()
    try:
        return (1, version_order_key(ver))
    except ValueError:
        if not ver or not _LEGACY_VER_RE.fullmatch(ver):
            raise
        parts = tuple((0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.split(r"[._+-]+", ver) if t)
        return (0, parts)


def _detect_installed_version(codex_root: Path, *, strict_io: bool = False) -> str | None:
    skill_dir = codex_root / "skills" / "ts-dev-dispatch"
    if _lstat_if_exists(skill_dir) is None:
        return None
    last_err: Exception | None = None
    for fname in ("MANIFEST.json", "RELEASE.json"):
        p = skill_dir / fname
        try:
            if _lstat_if_exists(p) is None:
                continue
            data = _read_json_bounded(p, stop_at=codex_root)
            ver = str(data.get("version") or "").strip()
            if ver:
                return _validate_installed_version(ver)
            last_err = ValueError(f"版本字段缺失: {p}")
        except (OSError, ValueError) as exc:
            last_err = exc
            continue
    if strict_io and last_err is not None:
        raise last_err
    return None


def _active_skill_tree_sha(codex_root: Path, expected_version: str | None = None) -> tuple[bool, str | None]:
    """Pure read-only verification of active skill manifest, full file inventory, and canonical tree_sha256."""
    import hmac

    skill_dir = codex_root / "skills" / "ts-dev-dispatch"
    mf_path = skill_dir / "MANIFEST.json"
    if not mf_path.is_file() or _is_link(skill_dir) or _is_link(mf_path):
        return False, None
    try:
        mf = _read_json_bounded(mf_path, stop_at=codex_root)
        required = {"schema", "platform", "variant", "source_commit", "tree_sha256", "version", "files"}
        if set(mf.keys()) != required or type(mf.get("schema")) is not int or mf["schema"] != 1:
            return False, None
        if mf.get("platform") != "codex" or mf.get("variant") != "generic":
            return False, None
        ver = _validate_installed_version(str(mf.get("version") or ""))
        if expected_version and ver != _validate_installed_version(expected_version):
            return False, None
        files = mf.get("files")
        if not isinstance(files, dict) or not files:
            return False, None
        ordered_files: dict[str, dict[str, object]] = {}
        for rel in sorted(files.keys()):
            meta = files[rel]
            if (
                not isinstance(rel, str)
                or not rel
                or rel.startswith("/")
                or "\\" in rel
                or ".." in rel.split("/")
                or rel.casefold() == "manifest.json"
                or not isinstance(meta, dict)
                or set(meta.keys()) != {"sha256", "size", "mode"}
                or not isinstance(meta["sha256"], str)
                or not SHA256_HEX_RE.fullmatch(meta["sha256"])
                or type(meta["size"]) is not int
                or meta["size"] < 0
                or meta["mode"] not in (0o644, 0o755)
            ):
                return False, None
            ordered_files[rel] = meta
        # Verify canonical tree_sha256 matches the exact manifest inventory.
        canon = json.dumps(ordered_files, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        calc_tree = hashlib.sha256(canon).hexdigest()
        tsha = str(mf.get("tree_sha256") or "").strip().lower()
        if not SHA256_HEX_RE.fullmatch(tsha) or not hmac.compare_digest(tsha, calc_tree):
            return False, None
        # Walk active tree to verify no extra unmanifested files and every manifested file matches size & sha256.
        seen_rels: set[str] = set()
        for cur_root, dirs, fnames in os.walk(skill_dir):
            cur_p = Path(cur_root)
            if _is_link(cur_p):
                return False, None
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for d in dirs:
                if _is_link(cur_p / d):
                    return False, None
            for fn in fnames:
                fp = cur_p / fn
                if _is_link(fp):
                    return False, None
                rel_p = fp.relative_to(skill_dir).as_posix()
                if rel_p in ("MANIFEST.json", "build-manifest.json"):
                    continue
                if rel_p not in ordered_files:
                    return False, None
                seen_rels.add(rel_p)
                meta = ordered_files[rel_p]
                st_f = fp.lstat()
                if not stat.S_ISREG(st_f.st_mode) or getattr(st_f, "st_nlink", 1) > 1:
                    return False, None
                if st_f.st_size != meta["size"]:
                    return False, None
                if _sha256_file(fp, max_bytes=32 * 1024 * 1024) != meta["sha256"]:
                    return False, None
        if seen_rels != set(ordered_files.keys()):
            return False, None
        return True, tsha
    except (OSError, ValueError):
        return False, None


def _active_skill_is_healthy(codex_root: Path, expected_version: str | None = None) -> bool:
    ok, _ = _active_skill_tree_sha(codex_root, expected_version)
    return ok


def _release_dir_for_pin(codex_root: Path, version: str) -> Path:
    """Return existing release directory containing `MANIFEST.json` so pinning never shadows historical releases."""
    ver = validate_version(version)
    for store_name in ("ts-dev-dispatch", "dev-dispatch"):
        cand = codex_root / "skill-releases" / store_name / ver
        if (cand / "MANIFEST.json").is_file() and not _is_link(cand):
            return cand
    return codex_root / "skill-releases" / "ts-dev-dispatch" / ver


def load_pinned_release_manifest(
    codex_root: Path, version: str, *, strict_io: bool = False
) -> dict | None:
    ver = validate_version(version)
    pref_dir = _release_dir_for_pin(codex_root, ver)
    candidates = [pref_dir / "build-manifest.json"]
    for store_name in ("ts-dev-dispatch", "dev-dispatch"):
        cand = codex_root / "skill-releases" / store_name / ver / "build-manifest.json"
        if cand not in candidates:
            candidates.append(cand)
    preferred_mf: dict | None = None
    seen_exe: str | None = None
    seen_zip: str | None = None
    seen_tree: str | None = None
    for p in candidates:
        try:
            st = _lstat_if_exists(p)
        except OSError as exc:
            if strict_io:
                raise ValueError(f"无法检查本机固定摘要文件 {p}: {exc}") from exc
            continue
        if st is None:
            continue
        try:
            mf = _read_json_bounded(p, max_bytes=MAX_PIN_MANIFEST_BYTES, stop_at=p.parent)
            if str(mf.get("version") or "").strip() != ver:
                if strict_io:
                    raise ValueError(f"本机固定摘要文件版本不匹配: {p}")
                return None
            cfg_app = mf.get("config_app")
            if cfg_app is not None and not isinstance(cfg_app, dict):
                if strict_io:
                    raise ValueError(f"本机固定摘要文件 config_app 格式无效: {p}")
                return None
            exe_h = (
                str(cfg_app.get("sha256") or "").strip().lower()
                if isinstance(cfg_app, dict)
                else ""
            )
            if exe_h and not SHA256_HEX_RE.fullmatch(exe_h):
                if strict_io:
                    raise ValueError(f"本机固定摘要文件 config_app.sha256 无效: {p}")
                return None
            sa = mf.get("skill_archive")
            if sa is not None and not isinstance(sa, dict):
                if strict_io:
                    raise ValueError(f"本机固定摘要文件 skill_archive 格式无效: {p}")
                return None
            zip_h = str((sa or {}).get("sha256") or "").strip().lower()
            tree_h = str((sa or {}).get("tree_sha256") or "").strip().lower()
            # Zip-only / tree-only pins are valid; EXE pin remains optional.
            if not exe_h and not (
                (zip_h and SHA256_HEX_RE.fullmatch(zip_h))
                or (tree_h and SHA256_HEX_RE.fullmatch(tree_h))
            ):
                if strict_io:
                    raise ValueError(f"本机固定摘要文件缺少有效 skill_archive 或 config_app.sha256: {p}")
                return None
            if exe_h and seen_exe is not None and seen_exe != exe_h:
                if strict_io:
                    raise ValueError(f"本机多个发布存储目录中 v{ver} 的固定 EXE 摘要冲突")
                return None
            if zip_h and seen_zip is not None and seen_zip != zip_h:
                if strict_io:
                    raise ValueError(f"本机多个发布存储目录中 v{ver} 的固定技能包摘要冲突")
                return None
            if tree_h and seen_tree is not None and seen_tree != tree_h:
                if strict_io:
                    raise ValueError(f"本机多个发布存储目录中 v{ver} 的固定技能树摘要冲突")
                return None
            if exe_h:
                seen_exe = exe_h
            if zip_h:
                seen_zip = zip_h
            if tree_h:
                seen_tree = tree_h
            if preferred_mf is None:
                preferred_mf = mf
        except (OSError, ValueError) as exc:
            if strict_io:
                raise ValueError(f"本机固定摘要文件不可读或已损坏 {p}: {exc}") from exc
            return None
    if preferred_mf is None:
        return None
    merged = dict(preferred_mf)
    if seen_zip or seen_tree:
        sa_out = dict(merged.get("skill_archive")) if isinstance(merged.get("skill_archive"), dict) else {}
        if seen_zip:
            sa_out["sha256"] = seen_zip
        if seen_tree:
            sa_out["tree_sha256"] = seen_tree
        merged["skill_archive"] = sa_out
    if seen_exe:
        cfg_out = dict(merged.get("config_app")) if isinstance(merged.get("config_app"), dict) else {}
        cfg_out.setdefault("filename", "TS-Dispatch-Config.exe")
        cfg_out["sha256"] = seen_exe
        merged["config_app"] = cfg_out
    return merged


def save_pinned_release_manifest(
    codex_root: Path,
    version: str,
    exe_sha256: str,
    *,
    zip_sha256: str | None = None,
    tree_sha256: str | None = None,
) -> Path:
    ver = validate_version(version)
    exe_h = exe_sha256.strip().lower()
    if not SHA256_HEX_RE.fullmatch(exe_h):
        raise ValueError("无效的 EXE SHA-256")
    rel_dir = _release_dir_for_pin(codex_root, ver)
    pin_path = rel_dir / "build-manifest.json"
    dispatch_telemetry.reject_reparse_chain(pin_path, stop_at=pin_path.parent)
    rel_dir.mkdir(parents=True, exist_ok=True)
    dispatch_telemetry.reject_reparse_chain(pin_path, stop_at=pin_path.parent)
    existing = load_pinned_release_manifest(codex_root, ver, strict_io=True)
    old_zip = ""
    old_tree = ""
    if existing is not None:
        old_exe = str((existing.get("config_app") or {}).get("sha256") or "").strip().lower()
        if old_exe and old_exe != exe_h:
            raise ValueError(f"本机已固定 v{ver} 的不同 EXE 摘要，拒绝覆盖")
        old_sa = existing.get("skill_archive")
        if isinstance(old_sa, dict):
            old_zip = str(old_sa.get("sha256") or "").strip().lower()
            old_tree = str(old_sa.get("tree_sha256") or "").strip().lower()
    new_zip = ""
    if zip_sha256:
        cand_z = zip_sha256.strip().lower()
        if not SHA256_HEX_RE.fullmatch(cand_z):
            raise ValueError("无效的技能包 SHA-256")
        if old_zip and old_zip != cand_z:
            raise ValueError(f"本机已固定 v{ver} 的不同技能包摘要，拒绝覆盖")
        new_zip = cand_z
    new_tree = ""
    if tree_sha256:
        cand_t = tree_sha256.strip().lower()
        if not SHA256_HEX_RE.fullmatch(cand_t):
            raise ValueError("无效的技能树 SHA-256")
        if old_tree and old_tree != cand_t:
            raise ValueError(f"本机已固定 v{ver} 的不同技能树摘要，拒绝覆盖")
        new_tree = cand_t
    payload: dict[str, object] = {
        "version": ver,
        "config_app": {"filename": "TS-Dispatch-Config.exe", "sha256": exe_h},
    }
    sa: dict[str, str] = {}
    eff_zip = new_zip or old_zip
    eff_tree = new_tree or old_tree
    if eff_zip and SHA256_HEX_RE.fullmatch(eff_zip):
        sa["sha256"] = eff_zip
    if eff_tree and SHA256_HEX_RE.fullmatch(eff_tree):
        sa["tree_sha256"] = eff_tree
    if sa:
        payload["skill_archive"] = sa
    raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    tmp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=rel_dir, prefix=".build-manifest.", suffix=".tmp", delete=False
        ) as tf:
            tmp_name = tf.name
            tf.write(raw)
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(tmp_name, pin_path)
        tmp_name = ""
    finally:
        if tmp_name:
            try:
                Path(tmp_name).unlink(missing_ok=True)
            except OSError:
                pass
    return pin_path


def _load_trusted_deploy_modules():
    here = Path(__file__).resolve()
    candidates = [here.parent]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.insert(0, Path(meipass))
    for anc in here.parents:
        tdir = anc / "tools"
        if (anc / ".git").exists() and (tdir / "codex_generic_deploy.py").is_file():
            candidates.append(tdir)
            break
    for base in candidates:
        dep_f = base / "codex_generic_deploy.py"
        pkg_f = base / "codex_release_packaging.py"
        if dep_f.is_file() and pkg_f.is_file() and not _is_link(dep_f) and not _is_link(pkg_f):
            s_base = str(base)
            added = False
            if s_base not in sys.path:
                sys.path.insert(0, s_base)
                added = True
            try:
                import types

                def _exec_verified_source(mod_name: str, src_path: Path):
                    code = compile(src_path.read_bytes(), str(src_path), "exec")
                    mod = types.ModuleType(mod_name)
                    mod.__file__ = str(src_path)
                    mod.__package__ = ""
                    sys.modules[mod_name] = mod
                    exec(code, mod.__dict__)
                    return mod

                mod_p = _exec_verified_source("codex_release_packaging", pkg_f)
                mod_d = _exec_verified_source("codex_generic_deploy", dep_f)
                return mod_d, mod_p
            finally:
                if added and s_base in sys.path:
                    sys.path.remove(s_base)
    raise ValueError("未找到本机可信的技能部署模块 codex_generic_deploy.py")


def find_latest_hub_release(
    *, hub_dir: Path | None = None, cfg: dict | None = None, home: Path | None = None
) -> dict[str, object] | None:
    """Return the newest hub release that has a verified skill ZIP.

    Windows green EXE (`config_app`) is optional: zip-only releases must still be
    discoverable so clients can upgrade the skill and place platform launchers.
    When two folders share the same version (should not happen), prefer the one with EXE.
    """
    target_hub = hub_dir if hub_dir is not None else dispatch_telemetry.resolve_hub_dir(cfg, home)
    if target_hub is None:
        return None
    rel_root = target_hub / RELEASES_SUBDIR
    try:
        # Only refuse reparse points under the hub itself. Walking to filesystem root
        # falsely rejects macOS temp dirs (/var -> /private/var) and some SMB mounts.
        dispatch_telemetry.reject_reparse_chain(rel_root, stop_at=target_hub)
        if not rel_root.is_dir():
            return None
        best: tuple[tuple, dict[str, object]] | None = None
        for entry in rel_root.iterdir():
            if not entry.is_dir() or _is_link(entry) or not entry.name.startswith("v"):
                continue
            mf_path = entry / "build-manifest.json"
            if not mf_path.is_file() or _is_link(mf_path):
                continue
            try:
                mf = _read_json_bounded(mf_path, stop_at=target_hub)
                ver = validate_version(str(mf.get("version") or ""))
                if entry.name != f"v{ver}":
                    continue
                sk_arc = mf.get("skill_archive")
                if not isinstance(sk_arc, dict):
                    continue
                zip_sha = str(sk_arc.get("sha256") or "").strip().lower()
                if not SHA256_HEX_RE.fullmatch(zip_sha):
                    continue
                if "tree_sha256" in sk_arc:
                    tree_raw = sk_arc.get("tree_sha256")
                    if not isinstance(tree_raw, str) or not SHA256_HEX_RE.fullmatch(tree_raw.strip().lower()):
                        continue
                    tree_sha = tree_raw.strip().lower()
                else:
                    tree_sha = ""
                zip_name = str(sk_arc.get("filename") or f"ts-dev-dispatch-{ver}.zip").strip()
                # Only bare filenames inside the trusted version directory.
                if (
                    not zip_name
                    or zip_name != Path(zip_name).name
                    or "/" in zip_name
                    or "\\" in zip_name
                    or zip_name in (".", "..")
                ):
                    continue
                zip_p = entry / zip_name
                try:
                    if os.path.normcase(str(zip_p.resolve().parent)) != os.path.normcase(str(entry.resolve())):
                        continue
                except OSError:
                    continue
                if not (zip_p.is_file() and not _is_link(zip_p)):
                    continue

                has_exe = False
                exe_sha = ""
                exe_path = ""
                cfg_app = mf.get("config_app")
                if isinstance(cfg_app, dict):
                    cand_exe_sha = str(cfg_app.get("sha256") or "").strip().lower()
                    exe_name = str(cfg_app.get("filename") or "TS-Dispatch-Config.exe").strip()
                    if (
                        not exe_name
                        or exe_name != Path(exe_name).name
                        or "/" in exe_name
                        or "\\" in exe_name
                        or exe_name in (".", "..")
                    ):
                        exe_name = ""
                    exe_p = (entry / exe_name) if exe_name else entry / "__missing_exe__"
                    if exe_name:
                        try:
                            if os.path.normcase(str(exe_p.resolve().parent)) != os.path.normcase(str(entry.resolve())):
                                exe_name = ""
                        except OSError:
                            exe_name = ""
                    if (
                        exe_name
                        and SHA256_HEX_RE.fullmatch(cand_exe_sha)
                        and exe_p.is_file()
                        and not _is_link(exe_p)
                    ):
                        has_exe = True
                        exe_sha = cand_exe_sha
                        exe_path = str(exe_p)

                rec: dict[str, object] = {
                    "version": ver,
                    "dir": str(entry),
                    "exe_path": exe_path,
                    "exe_sha256": exe_sha,
                    "has_config_app": has_exe,
                    "zip_path": str(zip_p),
                    "zip_sha256": zip_sha,
                    "tree_sha256": tree_sha if SHA256_HEX_RE.fullmatch(tree_sha) else "",
                }
                # Prefer higher version; at equal version prefer the folder that ships EXE.
                key = (*version_order_key(ver), 1 if has_exe else 0)
                if best is None or key > best[0]:
                    best = (key, rec)
            except (OSError, ValueError, TypeError, AttributeError):
                continue
        return best[1] if best else None
    except (OSError, ValueError):
        return None


def _exe_cache_dir(codex_root: Path) -> Path:
    return codex_root / "skill-releases" / ".desktop-exe-cache"


def _cache_verified_exe_for_rollback(codex_root: Path, source_exe: Path, sha256: str) -> None:
    """Content-address verified Desktop EXE under `.desktop-exe-cache` (max 3 entries) for offline rollback."""
    if not SHA256_HEX_RE.fullmatch(sha256):
        return
    try:
        cdir = _exe_cache_dir(codex_root)
        # Check the cache dir itself (stop_at=parent) so a symlinked cache cannot escape.
        dispatch_telemetry.reject_reparse_chain(cdir, stop_at=cdir.parent)
        cdir.mkdir(parents=True, exist_ok=True)
        dispatch_telemetry.reject_reparse_chain(cdir, stop_at=cdir.parent)
        target = cdir / f"{sha256}.exe"
        dispatch_telemetry.reject_reparse_chain(target, stop_at=cdir)
        wrote = False
        if target.is_file() and not _is_link(target):
            try:
                if _sha256_file(target, max_bytes=MAX_EXE_BYTES) == sha256:
                    os.utime(target, None)
                    wrote = True
            except (OSError, ValueError):
                pass
        if not wrote:
            tmp_p: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="wb", dir=cdir, prefix=".exe-cache.", suffix=".tmp", delete=False
                ) as tf:
                    tmp_p = Path(tf.name)
                if _copy_bounded_file(source_exe, tmp_p, max_bytes=MAX_EXE_BYTES) == sha256:
                    os.replace(tmp_p, target)
                    tmp_p = None
                    wrote = True
            finally:
                if tmp_p is not None:
                    tmp_p.unlink(missing_ok=True)
        # Only prune managed content-addressed names; never delete arbitrary .exe next door.
        entries = [
            p for p in cdir.iterdir()
            if (
                p.is_file()
                and not _is_link(p)
                and p.suffix.lower() == ".exe"
                and SHA256_HEX_RE.fullmatch(p.stem or "")
            )
        ]
        entries.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for stale in entries[3:]:
            stale.unlink(missing_ok=True)
    except (OSError, ValueError):
        pass


def find_verified_exe_source(
    version: str,
    *,
    expected_exe_sha256: str | None = None,
    expected_zip_sha256: str | None = None,
    expected_tree_sha256: str | None = None,
    archive_path: Path | None = None,
    codex_root: Path | None = None,
    desktop_dir: Path | None = None,
    hub_dir: Path | None = None,
    cfg: dict | None = None,
    home: Path | None = None,
) -> tuple[Path, str] | None:
    ver = validate_version(version)
    exp = expected_exe_sha256.strip().lower() if expected_exe_sha256 else None
    if exp and not SHA256_HEX_RE.fullmatch(exp):
        raise ValueError("无效的预期 EXE SHA-256")
    exp_zip = expected_zip_sha256.strip().lower() if expected_zip_sha256 else None
    exp_tree = expected_tree_sha256.strip().lower() if expected_tree_sha256 else None

    local_candidates: list[tuple[Path, str | None]] = []
    if getattr(sys, "frozen", False):
        self_exe = Path(sys.executable)
        if self_exe.is_file() and not _is_link(self_exe):
            local_candidates.append((self_exe, exp))
    if desktop_dir is not None and exp is not None:
        desk_exe = desktop_dir / desktop_exe_name(ver)
        if desk_exe.is_file() and not _is_link(desk_exe):
            local_candidates.append((desk_exe, exp))
    if codex_root is not None and exp is not None:
        cached = _exe_cache_dir(codex_root) / f"{exp}.exe"
        if cached.is_file() and not _is_link(cached):
            local_candidates.append((cached, exp))
    if archive_path is not None and exp is not None:
        sib_exe = archive_path.parent / "TS-Dispatch-Config.exe"
        if sib_exe.is_file() and not _is_link(sib_exe):
            local_candidates.append((sib_exe, exp))

    # Verify all local candidates BEFORE probing any SMB hub so offline/permission-denied shares
    # never abort rollback or repair when a verified local/Desktop/cached copy is already available!
    for cand_path, cand_exp in local_candidates:
        if not cand_exp:
            continue
        try:
            actual = _sha256_file(cand_path, max_bytes=MAX_EXE_BYTES)
            if actual == cand_exp:
                return cand_path, actual
        except (OSError, ValueError):
            continue

    target_hub = hub_dir if hub_dir is not None else dispatch_telemetry.resolve_hub_dir(cfg, home)
    if target_hub is not None:
        try:
            rel_dir = target_hub / RELEASES_SUBDIR / f"v{ver}"
            hub_exe = rel_dir / "TS-Dispatch-Config.exe"
            hub_mf = rel_dir / "build-manifest.json"
            hub_sha = exp
            hub_build_matches = True
            if (hub_sha is None or exp_zip or exp_tree) and hub_mf.is_file() and not _is_link(hub_mf):
                try:
                    mf = _read_json_bounded(hub_mf, stop_at=target_hub)
                    if str(mf.get("version") or "").strip() != ver:
                        hub_build_matches = False
                    else:
                        sa = mf.get("skill_archive") if isinstance(mf.get("skill_archive"), dict) else {}
                        sa_zip = str(sa.get("sha256") or "").strip().lower()
                        sa_tree = str(sa.get("tree_sha256") or "").strip().lower()
                        if exp_zip and sa_zip != exp_zip:
                            hub_build_matches = False
                        elif exp_tree and sa_tree != exp_tree:
                            hub_build_matches = False
                        if hub_build_matches and hub_sha is None:
                            cand_h = str((mf.get("config_app") or {}).get("sha256") or "").strip().lower()
                            if SHA256_HEX_RE.fullmatch(cand_h):
                                hub_sha = cand_h
                except (OSError, ValueError):
                    hub_build_matches = False
            elif (exp_zip or exp_tree) and not hub_mf.is_file():
                hub_build_matches = False
            if hub_build_matches and hub_sha and hub_exe.is_file() and not _is_link(hub_exe):
                actual = _sha256_file(hub_exe, max_bytes=MAX_EXE_BYTES)
                if actual == hub_sha:
                    return hub_exe, actual
        except (OSError, ValueError):
            return None
    return None


def _known_pinned_exe_shas(
    codex_root: Path | None,
    *,
    max_version: str | None = None,
    extra_target_sha: str | None = None,
) -> set[str]:
    """Return SHA-256 digests of pinned releases <= `max_version` (excluding any hash pinned by a newer version)."""
    older_or_eq: set[str] = set()
    newer: set[str] = set()
    if extra_target_sha and SHA256_HEX_RE.fullmatch(extra_target_sha.strip().lower()):
        older_or_eq.add(extra_target_sha.strip().lower())
    if codex_root is None:
        return older_or_eq
    max_key = version_order_key(validate_version(max_version)) if max_version else None
    for store_name in ("ts-dev-dispatch", "dev-dispatch"):
        sdir = codex_root / "skill-releases" / store_name
        try:
            if not sdir.is_dir() or _is_link(sdir):
                continue
            for vdir in sdir.iterdir():
                mf_p = vdir / "build-manifest.json"
                if not mf_p.is_file() or _is_link(mf_p):
                    continue
                try:
                    mf = _read_json_bounded(mf_p, max_bytes=MAX_PIN_MANIFEST_BYTES)
                    cfg_app = mf.get("config_app")
                    if not isinstance(cfg_app, dict):
                        continue
                    h = str(cfg_app.get("sha256") or "").strip().lower()
                    if not SHA256_HEX_RE.fullmatch(h):
                        continue
                    if max_key is not None:
                        ver_raw = str(mf.get("version") or vdir.name).strip()
                        vkey = version_order_key(validate_version(ver_raw))
                        if vkey > max_key:
                            newer.add(h)
                            continue
                    older_or_eq.add(h)
                except (OSError, ValueError):
                    continue
        except OSError:
            continue
    return older_or_eq - newer


def place_versioned_desktop_exe(
    source_exe: Path,
    expected_sha256: str,
    version: str,
    desktop_dir: Path,
    *,
    allow_downgrade: bool = False,
    post_place_hook: Callable[[], None] | None = None,
    managed_unversioned_shas: set[str] | None = None,
) -> dict[str, object]:
    """Atomically place verified `TS-Dispatch-Config-v<ver>.exe` on Desktop and prune older copies."""
    ver = validate_version(version)
    exp_sha = expected_sha256.strip().lower()
    if not SHA256_HEX_RE.fullmatch(exp_sha):
        raise ValueError("缺少有效的 EXE SHA-256 校验值")
    dispatch_telemetry.reject_reparse_chain(desktop_dir, stop_at=desktop_dir.parent)
    if not desktop_dir.is_dir():
        raise ValueError(f"桌面目录不可用: {desktop_dir}")
    dispatch_telemetry.reject_reparse_chain(source_exe, stop_at=source_exe.parent)

    target_name = desktop_exe_name(ver)
    target = desktop_dir / target_name
    if _is_link(target):
        raise ValueError("桌面目标路径不能是符号链接")

    rb_dir = Path(tempfile.mkdtemp(prefix="ts-desk-rb-"))
    preserve_rb = False
    target_bak: Path | None = None
    copied = False
    tmp_path: Path | None = None
    placed_identity: tuple[int, ...] | None = None
    try:
        existing_sha = ""
        if _lstat_if_exists(target) is not None:
            st_t = target.lstat()
            if stat.S_ISLNK(st_t.st_mode) or (getattr(st_t, "st_file_attributes", 0) & REPARSE_POINT) or not stat.S_ISREG(st_t.st_mode):
                raise ValueError("桌面目标路径不能是符号链接或非常规文件")
            target_bak = rb_dir / "target.bak"
            existing_sha = _copy_bounded_file(target, target_bak, max_bytes=MAX_EXE_BYTES)

        if target_bak is not None and existing_sha == exp_sha:
            copied = False
            # Re-verify target is still present with expected digest before committing hook/retirement
            if _lstat_if_exists(target) is None or _sha256_file(target) != exp_sha:
                raise OSError(f"桌面目标文件 {target.name} 在校验期间被移除或修改")
        else:
            dispatch_telemetry.reject_reparse_chain(source_exe, stop_at=source_exe.parent)
            hasher = hashlib.sha256()
            total_b = 0
            with source_exe.open("rb") as sfh:
                if os.fstat(sfh.fileno()).st_size > MAX_EXE_BYTES:
                    raise ValueError(f"文件体积超出安全上限 ({MAX_EXE_BYTES} bytes): {source_exe.name}")
                with tempfile.NamedTemporaryFile(
                    mode="wb", dir=desktop_dir, prefix=f".{target_name}.", suffix=".tmp", delete=False
                ) as tf:
                    tmp_path = Path(tf.name)
                    for chunk in iter(lambda: sfh.read(1024 * 1024), b""):
                        total_b += len(chunk)
                        if total_b > MAX_EXE_BYTES:
                            raise ValueError(f"文件体积超出安全上限 ({MAX_EXE_BYTES} bytes): {source_exe.name}")
                        tf.write(chunk)
                        hasher.update(chunk)
                    tf.flush()
                    os.fsync(tf.fileno())
            actual_sha = hasher.hexdigest()
            if actual_sha != exp_sha:
                raise ValueError("源配置程序 SHA-256 校验失败，拒绝投放桌面")
            if _is_link(target):
                raise ValueError("桌面目标路径不能是符号链接")
            os.replace(tmp_path, target)
            tmp_path = None
            copied = True
            placed_identity = _placement_identity(target)
            _note_desktop_mutation(target)

        target_key = version_order_key(ver)
        removed: list[str] = []
        deferred: list[str] = []
        retired_newer_baks: list[tuple[Path, Path]] = []

        try:
            # On explicit downgrade, retire newer EXEs BEFORE pinning so any lock/error rolls back atomically!
            if allow_downgrade:
                for item in sorted(desktop_dir.iterdir(), key=lambda p: p.name.casefold()):
                    if item.name.casefold() == target_name.casefold():
                        continue
                    m = DESKTOP_APP_RE.match(item.name)
                    if not m or m.group(1) is None:
                        continue
                    try:
                        if version_order_key(m.group(1)) <= target_key:
                            continue
                    except ValueError:
                        continue
                    st_item = _lstat_if_exists(item)
                    if st_item is None or stat.S_ISLNK(st_item.st_mode) or (getattr(st_item, "st_file_attributes", 0) & REPARSE_POINT) or not stat.S_ISREG(st_item.st_mode):
                        continue
                    bak_new = rb_dir / f"newer-{len(retired_newer_baks)}.bak"
                    _copy_bounded_file(item, bak_new, max_bytes=MAX_EXE_BYTES)
                    try:
                        item.unlink()
                        _note_desktop_mutation(item)
                    except PermissionError as exc:
                        raise PermissionError(
                            f"高版本桌面程序 {item.name} 正在运行或被占用，请先关闭后再回滚"
                        ) from exc
                    removed.append(item.name)
                    retired_newer_baks.append((item, bak_new))

            if post_place_hook is not None:
                post_place_hook()
        except BaseException as orig_exc:
            comp_errors: list[str] = []
            for old_item, bak_item in reversed(retired_newer_baks):
                try:
                    _restore_file_atomically(bak_item, old_item, max_bytes=MAX_EXE_BYTES)
                except OSError as exc:
                    preserve_rb = True
                    comp_errors.append(f"restore {old_item.name}: {exc}")
            if copied:
                current_identity = _placement_identity(target)
                if placed_identity is not None and current_identity != placed_identity:
                    # Same-path replacement is not the official write; leave it in place.
                    pass
                elif target_bak is not None and target_bak.is_file():
                    try:
                        if _placement_identity(target) == placed_identity or placed_identity is None:
                            _restore_file_atomically(target_bak, target, max_bytes=MAX_EXE_BYTES)
                    except OSError as exc:
                        preserve_rb = True
                        comp_errors.append(f"restore {target.name}: {exc}")
                else:
                    try:
                        if placed_identity is None or _placement_identity(target) == placed_identity:
                            target.unlink(missing_ok=True)
                    except OSError as exc:
                        comp_errors.append(f"remove uncommitted {target}: {exc}")
            if comp_errors:
                raise RuntimeError(
                    f"桌面部署失败且回滚补偿不完整（残留文件未清理: {'; '.join(comp_errors)}）: {orig_exc}"
                ) from orig_exc
            raise

        # Post-commit best-effort retirement of older/known-managed unversioned EXEs
        allowed_unver = set(managed_unversioned_shas) if managed_unversioned_shas is not None else {exp_sha}
        try:
            items = sorted(desktop_dir.iterdir(), key=lambda p: p.name.casefold())
        except OSError:
            items = []
        for item in items:
            if item.name.casefold() == target_name.casefold():
                continue
            m = DESKTOP_APP_RE.match(item.name)
            if not m:
                continue
            other_raw = m.group(1)
            if other_raw is not None:
                try:
                    if version_order_key(other_raw) > target_key:
                        continue
                except ValueError:
                    continue
            try:
                st_item = _lstat_if_exists(item)
                if st_item is None or stat.S_ISLNK(st_item.st_mode) or (getattr(st_item, "st_file_attributes", 0) & REPARSE_POINT) or not stat.S_ISREG(st_item.st_mode):
                    continue
                if other_raw is None:
                    # Only retire unversioned `TS-Dispatch-Config.exe` when its digest matches a known managed EXE.
                    if _sha256_file(item, max_bytes=MAX_EXE_BYTES) not in allowed_unver:
                        continue
                item.unlink()
                _note_desktop_mutation(item)
                removed.append(item.name)
            except (OSError, ValueError):
                deferred.append(item.name)

        return {
            "status": "updated" if copied else "up_to_date",
            "version": ver,
            "path": str(target),
            "name": target_name,
            "sha256": exp_sha,
            "removed_old": removed,
            "deferred_old": deferred,
        }
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        # Preserve recovery copies when rollback restoration itself failed; otherwise remove temp backup dir.
        if not preserve_rb:
            shutil.rmtree(rb_dir, ignore_errors=True)


def check_status(
    installed_version: str | None = None,
    *,
    codex_root: Path | None = None,
    desktop_dir: Path | None = None,
    cfg: dict | None = None,
    home: Path | None = None,
    hub_dir: Path | None = None,
) -> dict[str, object]:
    eff_home, eff_root, _ = _resolve_sync_roots(home, codex_root)
    inst_ver = _validate_installed_version(installed_version) if installed_version else _detect_installed_version(eff_root)
    inst_is_semver = False
    if inst_ver:
        try:
            validate_version(inst_ver)
            inst_is_semver = True
        except ValueError:
            inst_is_semver = False
    desk = resolve_desktop_dir(desktop_dir, codex_root=eff_root, home=eff_home)
    pinned = load_pinned_release_manifest(eff_root, inst_ver) if (inst_ver and inst_is_semver) else None
    pinned_exe_sha = (
        str((pinned.get("config_app") or {}).get("sha256") or "").strip().lower()
        if isinstance(pinned, dict)
        else ""
    )

    desktop_app: str | None = None
    desktop_synced = False
    desktop_verified = False
    is_mac = sys.platform == "darwin"
    if desk is not None and inst_ver and inst_is_semver:
        if is_mac:
            mac_cmd = desk / "TS-Dispatch-Config.command"
            if mac_cmd.is_file() and not _is_link(mac_cmd):
                desktop_app = str(mac_cmd)
                try:
                    expected_script = eff_root / "skills/ts-dev-dispatch/pkg/mb-dispatch/scripts/config_ui.py"
                    desktop_verified = (
                        bool(mac_cmd.stat().st_mode & stat.S_IXUSR)
                        and mac_cmd.read_bytes() == _macos_launcher_content(eff_root).encode("utf-8")
                        and expected_script.is_file()
                    )
                    desktop_synced = desktop_verified
                except OSError:
                    desktop_verified = False
        else:
            expected_path = desk / desktop_exe_name(inst_ver)
            exe_ok = False
            if expected_path.is_file() and not _is_link(expected_path) and pinned_exe_sha:
                try:
                    exe_ok = _sha256_file(expected_path) == pinned_exe_sha
                except (OSError, ValueError):
                    exe_ok = False
            if exe_ok:
                desktop_app = str(expected_path)
                desktop_verified = True
                desktop_synced = True
            else:
                win_cmd = desk / "TS-Dispatch-Config.cmd"
                if win_cmd.is_file() and not _is_link(win_cmd):
                    desktop_app = str(win_cmd)
                    try:
                        desktop_verified = _windows_cmd_matches_official(win_cmd, eff_root)
                    except OSError:
                        desktop_verified = False
                    desktop_synced = bool(desktop_verified and not pinned_exe_sha)

    latest = find_latest_hub_release(hub_dir=hub_dir, cfg=cfg, home=eff_home)
    hub_ver = str(latest["version"]) if latest else None
    skill_healthy, skill_tree_sha = _active_skill_tree_sha(eff_root, inst_ver) if (inst_ver and inst_is_semver) else (False, None)
    if skill_healthy and skill_tree_sha:
        pin_sa = pinned.get("skill_archive") if isinstance(pinned, dict) else None
        pin_tree = str(pin_sa.get("tree_sha256") or "").strip().lower() if isinstance(pin_sa, dict) else ""
        hub_same_tree = (
            str(latest.get("tree_sha256") or "").strip().lower()
            if (latest and hub_ver == inst_ver)
            else ""
        )
        if (pin_tree and skill_tree_sha != pin_tree) or (hub_same_tree and skill_tree_sha != hub_same_tree):
            skill_healthy = False
    update_avail = False
    if latest and hub_ver:
        if not inst_ver:
            update_avail = True
        elif _version_compare_key(hub_ver) > _version_compare_key(inst_ver):
            update_avail = True
        elif hub_ver == inst_ver and not skill_healthy:
            update_avail = True

    cand_exe_sha = ""
    if inst_ver and inst_is_semver and skill_healthy and not pinned_exe_sha:
        src = find_verified_exe_source(
            inst_ver,
            expected_tree_sha256=skill_tree_sha,
            codex_root=eff_root,
            hub_dir=hub_dir,
            cfg=cfg,
            home=eff_home,
        )
        if src:
            cand_exe_sha = src[1]

    if (
        not is_mac
        and desktop_app
        and str(desktop_app).lower().endswith(".cmd")
        and (pinned_exe_sha or cand_exe_sha)
    ):
        desktop_synced = False

    return {
        "installed_version": inst_ver,
        "desktop_kind": "macos_command" if is_mac else "windows_exe",
        "desktop_dir": str(desk) if desk else None,
        "desktop_app": desktop_app,
        "desktop_synced": desktop_synced,
        "desktop_verified": desktop_verified,
        "pinned_exe_sha256": pinned_exe_sha or None,
        "candidate_exe_sha256": cand_exe_sha or None,
        "hub_latest_version": hub_ver,
        "hub_latest_exe_sha256": (str(latest["exe_sha256"]) or None) if latest else None,
        "hub_latest_zip_sha256": str(latest["zip_sha256"]) if latest else None,
        "hub_latest_has_config_app": bool(latest.get("has_config_app")) if latest else False,
        "skill_update_available": update_avail,
        "can_sync_or_upgrade": bool(update_avail or (desk is not None and inst_ver and not desktop_synced)),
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
    st = check_status(
        installed_version,
        codex_root=codex_root,
        desktop_dir=desktop_dir,
        cfg=cfg,
        home=home,
        hub_dir=hub_dir,
    )
    if desktop_dir is not None and not st.get("desktop_dir"):
        raise ValueError(f"指定的桌面目录不可用: {desktop_dir}")
    inst_ver = st.get("installed_version")
    is_mac = st.get("desktop_kind") == "macos_command"
    if not st.get("desktop_dir"):
        d_status = "skipped"
    elif is_mac:
        if st.get("desktop_verified"):
            d_status = "update_available" if st.get("skill_update_available") else "up_to_date"
        else:
            d_status = "mismatch"
    else:
        app = str(st.get("desktop_app") or "")
        if app.lower().endswith(".cmd"):
            # When a pinned/candidate EXE is expected, CMD alone is not "up_to_date".
            if st.get("pinned_exe_sha256") or st.get("candidate_exe_sha256"):
                d_status = "mismatch"
            elif st.get("desktop_verified"):
                d_status = "update_available" if st.get("skill_update_available") else "up_to_date"
            else:
                d_status = "mismatch"
        elif not st.get("pinned_exe_sha256"):
            d_status = "unpinned"
        elif st.get("desktop_verified"):
            d_status = "update_available" if st.get("skill_update_available") else "up_to_date"
        else:
            d_status = "mismatch"
    exe_label: str | None = "TS-Dispatch-Config.command" if is_mac else None
    if not is_mac and inst_ver:
        app = str(st.get("desktop_app") or "")
        if app.lower().endswith(".cmd"):
            exe_label = "TS-Dispatch-Config.cmd"
        else:
            try:
                exe_label = desktop_exe_name(str(inst_ver))
            except ValueError:
                exe_label = Path(app).name if app else None
    return {
        "ok": d_status in ("up_to_date", "update_available", "skipped"),
        "version": inst_ver,
        "desktop": {
            "status": d_status,
            "name": exe_label,
            "path": st.get("desktop_app"),
            "hub_latest_version": st.get("hub_latest_version"),
        },
    }


def sync_desktop_for_version(
    version: str,
    *,
    require_pinned: bool = False,
    allow_downgrade: bool = False,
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
    on_local_mutation: Callable[[], object] | None = None,
) -> dict[str, object]:
    eff_home, eff_root, _ = _resolve_sync_roots(home, codex_root)
    desk = resolve_desktop_dir(desktop_dir, codex_root=eff_root, home=eff_home)
    if desk is None:
        return {"status": "skipped", "version": str(version or "").strip(), "reason": "desktop_unavailable"}
    try:
        ver = validate_version(version)
    except ValueError:
        if not require_pinned and not pinned_exe_sha256:
            return {"status": "skipped", "version": str(version or "").strip(), "reason": "non_semver_legacy"}
        raise

    pinned = load_pinned_release_manifest(eff_root, ver, strict_io=True)
    pin_sha = (
        str((pinned.get("config_app") or {}).get("sha256") or "").strip().lower()
        if isinstance(pinned, dict)
        else ""
    )
    eff_exp = (pinned_exe_sha256 or "").strip().lower() or pin_sha
    if require_pinned and not pin_sha:
        return {"status": "unavailable", "version": ver, "reason": "unpinned"}
    if pin_sha and eff_exp and pin_sha != eff_exp:
        raise ValueError(f"v{ver} 预期 EXE 摘要与本机固定摘要不一致")

    # Mac desktop entry is always the official .command launcher — never drop a Windows EXE here.
    if sys.platform == "darwin":
        return place_macos_desktop_launcher(codex_root=eff_root, desktop_dir=desk, home=eff_home)

    src = find_verified_exe_source(
        ver,
        expected_exe_sha256=eff_exp or None,
        expected_zip_sha256=expected_zip_sha256,
        expected_tree_sha256=expected_tree_sha256,
        archive_path=archive_path,
        codex_root=eff_root,
        desktop_dir=desk,
        hub_dir=hub_dir,
        cfg=cfg,
        home=eff_home,
    )
    if src is None:
        if eff_exp:
            return {
                "status": "unavailable",
                "version": ver,
                "desktop_dir": str(desk),
                "reason": "expected_exe_missing",
            }
        # No verified green EXE for this version: still place the official platform launcher
        # so AI install/upgrade never leaves the desktop on a stale or missing configurator.
        if os.name == "nt":
            return place_windows_cmd_launcher(codex_root=eff_root, desktop_dir=desk, home=eff_home)
        return {"status": "unavailable", "version": ver, "desktop_dir": str(desk)}
    src_path, actual_sha = src
    # Stage verified EXE bytes locally BEFORE entering the local mutation guard or Desktop lock
    # so a stalled SMB share on the second read can never hold active_mutations or locks open.
    stg_dir = Path(tempfile.mkdtemp(prefix="ts-desk-stg-"))
    try:
        local_src = stg_dir / "TS-Dispatch-Config.exe"
        if _copy_bounded_file(src_path, local_src, max_bytes=MAX_EXE_BYTES) != actual_sha:
            raise ValueError("源配置程序在本地暂存期间发生变更或校验失败，拒绝投放桌面")

        def _pin_hook() -> None:
            save_pinned_release_manifest(
                eff_root,
                ver,
                actual_sha,
                zip_sha256=expected_zip_sha256,
                tree_sha256=expected_tree_sha256,
            )
            _cache_verified_exe_for_rollback(eff_root, local_src, actual_sha)

        managed_shas = _known_pinned_exe_shas(eff_root, max_version=ver, extra_target_sha=actual_sha)
        lock_path = desk / ".ts-dispatch-desktop.lock"
        mut_ctx = on_local_mutation() if on_local_mutation is not None else nullcontext()
        with mut_ctx, file_lock(lock_path):
            return place_versioned_desktop_exe(
                local_src,
                actual_sha,
                ver,
                desk,
                allow_downgrade=allow_downgrade,
                post_place_hook=_pin_hook,
                managed_unversioned_shas=managed_shas,
            )
    finally:
        shutil.rmtree(stg_dir, ignore_errors=True)


def retire_superseded_desktop_exes(
    version: str,
    *,
    codex_root: Path | None = None,
    desktop_dir: Path | None = None,
    home: Path | None = None,
) -> list[str]:
    """Best-effort retry removing older/known-managed unversioned Desktop EXEs once `version` is synced."""
    ver = validate_version(version)
    eff_home, eff_root, _ = _resolve_sync_roots(home, codex_root)
    desk = resolve_desktop_dir(desktop_dir, codex_root=eff_root, home=eff_home)
    if desk is None or not desk.is_dir():
        return []
    target_name = desktop_exe_name(ver)
    target_key = version_order_key(ver)
    managed_shas = _known_pinned_exe_shas(eff_root, max_version=ver)
    removed: list[str] = []
    try:
        dispatch_telemetry.reject_reparse_chain(desk, stop_at=desk.parent)
        with file_lock(desk / ".ts-dispatch-desktop.lock"):
            if not (desk / target_name).is_file():
                return []
            for item in sorted(desk.iterdir(), key=lambda p: p.name.casefold()):
                if item.name.casefold() == target_name.casefold():
                    continue
                m = DESKTOP_APP_RE.match(item.name)
                if not m:
                    continue
                other_raw = m.group(1)
                if other_raw is not None:
                    try:
                        if version_order_key(other_raw) > target_key:
                            continue
                    except ValueError:
                        continue
                try:
                    st_item = _lstat_if_exists(item)
                    if st_item is None or stat.S_ISLNK(st_item.st_mode) or (getattr(st_item, "st_file_attributes", 0) & REPARSE_POINT) or not stat.S_ISREG(st_item.st_mode):
                        continue
                    if other_raw is None and _sha256_file(item, max_bytes=MAX_EXE_BYTES) not in managed_shas:
                        continue
                    item.unlink()
                    removed.append(item.name)
                except (OSError, ValueError):
                    continue
    except (OSError, ValueError):
        pass
    return removed


def retire_newer_desktop_exes(
    version: str,
    *,
    codex_root: Path | None = None,
    desktop_dir: Path | None = None,
    home: Path | None = None,
) -> dict[str, object]:
    """Retire Desktop EXEs strictly newer than legacy pre-desktop `version` during rollback."""
    eff_home, eff_root, _ = _resolve_sync_roots(home, codex_root)
    desk = resolve_desktop_dir(desktop_dir, codex_root=eff_root, home=eff_home)
    if desk is None:
        return {"status": "skipped", "version": str(version or "").strip(), "reason": "desktop_unavailable"}
    dispatch_telemetry.reject_reparse_chain(desk, stop_at=desk.parent)
    if not desk.is_dir():
        raise ValueError(f"桌面目录不可用: {desk}")
    try:
        ver = validate_version(version)
        target_key: tuple | None = version_order_key(ver)
    except ValueError:
        ver = str(version or "").strip()
        target_key = None
    removed: list[str] = []
    rb_dir = Path(tempfile.mkdtemp(prefix="ts-desk-legacy-rb-"))
    preserve_rb = False
    retired_baks: list[tuple[Path, Path]] = []
    try:
        with file_lock(desk / ".ts-dispatch-desktop.lock"):
            try:
                for item in sorted(desk.iterdir(), key=lambda p: p.name.casefold()):
                    m = DESKTOP_APP_RE.match(item.name)
                    if not m or m.group(1) is None:
                        continue
                    try:
                        cand_key = version_order_key(m.group(1))
                    except ValueError:
                        continue
                    if target_key is not None and cand_key <= target_key:
                        continue
                    st_item = _lstat_if_exists(item)
                    if st_item is None or stat.S_ISLNK(st_item.st_mode) or (getattr(st_item, "st_file_attributes", 0) & REPARSE_POINT) or not stat.S_ISREG(st_item.st_mode):
                        continue
                    bak_p = rb_dir / f"newer-{len(retired_baks)}.bak"
                    _copy_bounded_file(item, bak_p, max_bytes=MAX_EXE_BYTES)
                    try:
                        item.unlink()
                    except PermissionError as exc:
                        raise PermissionError(
                            f"高版本桌面程序 {item.name} 正在运行或被占用，请先关闭后再回滚至 v{ver}"
                        ) from exc
                    removed.append(item.name)
                    retired_baks.append((item, bak_p))
            except BaseException as orig_exc:
                comp_errors: list[str] = []
                for old_item, bak_item in reversed(retired_baks):
                    try:
                        _restore_file_atomically(bak_item, old_item, max_bytes=MAX_EXE_BYTES)
                    except OSError as exc:
                        preserve_rb = True
                        comp_errors.append(f"restore {old_item.name}: {exc}")
                if comp_errors:
                    raise RuntimeError(
                        f"旧版回滚清理失败且恢复补偿不完整（{'; '.join(comp_errors)}）: {orig_exc}"
                    ) from orig_exc
                raise
        return {"status": "retired_for_legacy", "version": ver, "removed_newer": removed}
    finally:
        if not preserve_rb:
            shutil.rmtree(rb_dir, ignore_errors=True)


def place_for_active_skill(
    *,
    expected_version: str | None = None,
    expected_exe_sha256: str | None = None,
    archive_path: Path | None = None,
    only_if_pinned: bool = False,
    launcher_only: bool = False,
    codex_root: Path | None = None,
    desktop_dir: Path | None = None,
    cfg: dict | None = None,
    home: Path | None = None,
    hub_dir: Path | None = None,
    on_local_mutation: Callable[[], object] | None = None,
) -> dict[str, object]:
    eff_home, eff_root, _ = _resolve_sync_roots(home, codex_root)
    # Phase 1 (unlocked): verify current skill, discover and stage remote/local EXE bytes to local SSD
    # so a stalled SMB share NEVER holds `.deploy.lock` or `active_mutations`.
    inst_ver = _detect_installed_version(eff_root, strict_io=True)
    if not inst_ver:
        raise ValueError("尚未安装本机 ts-dev-dispatch 技能")
    if expected_version and validate_version(expected_version) != inst_ver:
        raise ValueError(f"本机当前技能版本已变更为 v{inst_ver}，与请求版本 v{expected_version} 不符")
    healthy, tree_sha = _active_skill_tree_sha(eff_root, inst_ver)
    if not healthy:
        raise ValueError(f"本机技能 v{inst_ver} 文件完整性校验未通过")
    desk = resolve_desktop_dir(desktop_dir, codex_root=eff_root, home=eff_home)
    if desk is None:
        if desktop_dir is not None:
            raise ValueError(f"指定的桌面目录不可用: {desktop_dir}")
        return {
            "ok": True,
            "version": inst_ver,
            "skill_upgraded": False,
            "desktop": {"status": "skipped", "version": inst_ver, "reason": "desktop_unavailable"},
        }
    ver = validate_version(inst_ver)
    pinned = load_pinned_release_manifest(eff_root, ver, strict_io=True)
    pin_sha = (
        str((pinned.get("config_app") or {}).get("sha256") or "").strip().lower()
        if isinstance(pinned, dict)
        else ""
    )
    eff_exp = (expected_exe_sha256 or "").strip().lower() or pin_sha
    if only_if_pinned and not pin_sha:
        return {
            "ok": False,
            "version": inst_ver,
            "skill_upgraded": False,
            "desktop": {"status": "unavailable", "version": ver, "reason": "unpinned"},
        }
    if pin_sha and eff_exp and pin_sha != eff_exp:
        raise ValueError(f"v{ver} 预期 EXE 摘要与本机固定摘要不一致")

    if sys.platform == "darwin":
        dres = place_macos_desktop_launcher(codex_root=eff_root, desktop_dir=desk, home=eff_home)
        return {
            "ok": dres.get("status") in ("updated", "up_to_date"),
            "version": inst_ver,
            "skill_upgraded": False,
            "desktop": dres,
        }

    if launcher_only:
        mut_ctx = on_local_mutation() if on_local_mutation is not None else nullcontext()
        with mut_ctx, file_lock(eff_root / ".deploy.lock"):
            if _detect_installed_version(eff_root, strict_io=True) != inst_ver:
                raise ValueError("本机技能版本已变更，请刷新后重试")
            if _active_skill_tree_sha(eff_root, inst_ver) != (healthy, tree_sha):
                raise ValueError("本机技能文件完整性校验未通过")
            dres = place_windows_cmd_launcher(
                codex_root=eff_root, desktop_dir=desk, home=eff_home, launcher_only=True
            )
        return {
            "ok": dres.get("status") in ("updated", "up_to_date"),
            "version": inst_ver,
            "skill_upgraded": False,
            "desktop": dres,
        }

    src = find_verified_exe_source(
        ver,
        expected_exe_sha256=eff_exp or None,
        expected_tree_sha256=tree_sha,
        archive_path=archive_path,
        codex_root=eff_root,
        desktop_dir=desk,
        hub_dir=hub_dir,
        cfg=cfg,
        home=eff_home,
    )
    if src is None:
        if eff_exp:
            return {
                "ok": False,
                "version": inst_ver,
                "skill_upgraded": False,
                "desktop": {
                    "status": "unavailable",
                    "version": ver,
                    "desktop_dir": str(desk),
                    "reason": "expected_exe_missing",
                },
            }
        if os.name == "nt":
            dres = place_windows_cmd_launcher(codex_root=eff_root, desktop_dir=desk, home=eff_home)
            return {
                "ok": dres.get("status") in ("updated", "up_to_date"),
                "version": inst_ver,
                "skill_upgraded": False,
                "desktop": dres,
            }
        return {
            "ok": False,
            "version": inst_ver,
            "skill_upgraded": False,
            "desktop": {"status": "unavailable", "version": ver, "desktop_dir": str(desk)},
        }
    src_path, actual_sha = src
    stg_dir = Path(tempfile.mkdtemp(prefix="ts-place-stg-"))
    try:
        local_src = stg_dir / "TS-Dispatch-Config.exe"
        if _copy_bounded_file(src_path, local_src, max_bytes=MAX_EXE_BYTES) != actual_sha:
            raise ValueError("源配置程序在本地暂存期间发生变更或校验失败，拒绝投放桌面")

        # Phase 2 (fast local-only): acquire `.deploy.lock`, revalidate active skill/pin, and commit locally.
        mut_ctx = on_local_mutation() if on_local_mutation is not None else nullcontext()
        with mut_ctx, file_lock(eff_root / ".deploy.lock"):
            inst_ver2 = _detect_installed_version(eff_root, strict_io=True)
            if not inst_ver2 or inst_ver2 != inst_ver:
                raise ValueError(f"本机技能版本已变更为 v{inst_ver2 or 'none'}，请刷新后重试")
            healthy2, tree_sha2 = _active_skill_tree_sha(eff_root, inst_ver2)
            if not healthy2 or tree_sha2 != tree_sha:
                raise ValueError(f"本机技能 v{inst_ver2} 文件完整性校验未通过")
            pinned2 = load_pinned_release_manifest(eff_root, ver, strict_io=True)
            pin_sha2 = (
                str((pinned2.get("config_app") or {}).get("sha256") or "").strip().lower()
                if isinstance(pinned2, dict)
                else ""
            )
            if only_if_pinned and not pin_sha2:
                return {
                    "ok": False,
                    "version": inst_ver2,
                    "skill_upgraded": False,
                    "desktop": {"status": "unavailable", "version": ver, "reason": "unpinned"},
                }
            if pin_sha2 and pin_sha2 != actual_sha:
                raise ValueError(f"v{ver} 预期 EXE 摘要与本机固定摘要不一致")

            def _pin_hook() -> None:
                save_pinned_release_manifest(
                    eff_root,
                    ver,
                    actual_sha,
                    tree_sha256=tree_sha2,
                )
                _cache_verified_exe_for_rollback(eff_root, local_src, actual_sha)

            managed_shas = _known_pinned_exe_shas(eff_root, max_version=ver, extra_target_sha=actual_sha)
            with file_lock(desk / ".ts-dispatch-desktop.lock"):
                dres = place_versioned_desktop_exe(
                    local_src,
                    actual_sha,
                    ver,
                    desk,
                    allow_downgrade=False,
                    post_place_hook=_pin_hook,
                    managed_unversioned_shas=managed_shas,
                )
            return {
                "ok": dres.get("status") in ("updated", "up_to_date", "skipped"),
                "version": inst_ver2,
                "skill_upgraded": False,
                "desktop": dres,
            }
    finally:
        shutil.rmtree(stg_dir, ignore_errors=True)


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
    on_local_mutation: Callable[[], object] | None = None,
) -> dict[str, object]:
    eff_home, eff_root, _ = _resolve_sync_roots(home, codex_root)
    desk = resolve_desktop_dir(desktop_dir, codex_root=eff_root, home=eff_home)
    if desktop_dir is not None and desk is None:
        raise ValueError(f"指定的桌面目录不可用: {desktop_dir}")
    latest = find_latest_hub_release(hub_dir=hub_dir, cfg=cfg, home=eff_home)
    if not latest:
        raise ValueError("未连接局域网发布中心或未找到有效发布版本")
    latest_ver = str(latest["version"])
    latest_exe_sha = str(latest.get("exe_sha256") or "").strip().lower()
    latest_zip_sha = str(latest["zip_sha256"])
    # Mac only uses the .command launcher; do not stage/require the Windows EXE artifact.
    hub_has_exe = bool(latest.get("has_config_app") and latest_exe_sha and latest.get("exe_path"))
    has_exe = bool(hub_has_exe and sys.platform != "darwin")
    expected_hub_tree = str(latest.get("tree_sha256") or "").strip().lower()

    if expected_version and validate_version(expected_version) != latest_ver:
        raise ValueError(f"发布中心最新版本已变更为 v{latest_ver}，请刷新确认")
    if has_exe:
        if not expected_exe_sha256:
            raise ValueError("发布中心最新版含配置程序 EXE，请刷新确认摘要后再升级")
        if expected_exe_sha256.strip().lower() != latest_exe_sha:
            raise ValueError("发布中心 EXE 摘要与确认值不符")
    elif expected_exe_sha256 and sys.platform != "darwin":
        raise ValueError("发布中心最新版尚未提供配置程序 EXE，与确认值不符")
    if expected_zip_sha256 and expected_zip_sha256.strip().lower() != latest_zip_sha:
        raise ValueError("发布中心技能包摘要与确认值不符")

    codex_generic_deploy, codex_release_packaging = _load_trusted_deploy_modules()
    # Stage and verify remote artifacts BEFORE entering the local mutation window so a stalled SMB
    # read cannot hold the configurator shutdown guard open.
    stg_dir = Path(tempfile.mkdtemp(prefix="ts-upgrade-stg-"))
    try:
        stg_zip = stg_dir / Path(str(latest["zip_path"])).name
        if _copy_bounded_file(Path(str(latest["zip_path"])), stg_zip, max_bytes=MAX_ZIP_BYTES) != latest_zip_sha:
            raise ValueError("发布中心技能包 SHA-256 校验失败")
        if has_exe:
            stg_exe = stg_dir / "TS-Dispatch-Config.exe"
            if _copy_bounded_file(Path(str(latest["exe_path"])), stg_exe, max_bytes=MAX_EXE_BYTES) != latest_exe_sha:
                raise ValueError("发布中心桌面程序 SHA-256 校验失败")
        if expected_hub_tree:
            zip_mf, _ = codex_release_packaging.audit_zip(stg_zip.read_bytes(), latest_zip_sha)
            actual_zip_tree = str(zip_mf.get("tree_sha256") or "").strip().lower()
            if actual_zip_tree != expected_hub_tree:
                raise ValueError("发布中心技能包内部 tree_sha256 与发布清单不一致，拒绝升级/修复")

        mut_ctx = on_local_mutation() if on_local_mutation is not None else nullcontext()
        with mut_ctx, file_lock(eff_root / ".deploy.lock"):
            cur_ver = _detect_installed_version(eff_root, strict_io=True)
            if cur_ver and _version_compare_key(cur_ver) > _version_compare_key(latest_ver):
                raise ValueError(f"本机技能版本 v{cur_ver} 高于发布中心版本 v{latest_ver}，拒绝降级")

            desk = resolve_desktop_dir(desktop_dir, codex_root=eff_root, home=eff_home)
            if desktop_dir is not None and desk is None:
                raise ValueError(f"指定的桌面目录不可用: {desktop_dir}")
            try:
                inst_res = codex_generic_deploy.install(
                    stg_zip,
                    latest_zip_sha,
                    eff_root,
                    expected_version=latest_ver,
                    exe_sha256=latest_exe_sha if has_exe else None,
                    sync_desktop=desk is not None,
                    # Desktop applicable => platform launcher (EXE/.command/.cmd) must succeed,
                    # otherwise install rolls the skill back (including first-install empty restore).
                    require_desktop=bool(desk is not None),
                    desktop_dir=desk,
                    forbid_downgrade=True,
                    _already_locked=True,
                )
            except codex_generic_deploy.DeploymentError as exc:
                raise ValueError(str(exc)) from exc
            desktop_info = inst_res.get("desktop") if isinstance(inst_res.get("desktop"), dict) else {"status": "skipped"}
            # Zip-only hub release: install already falls back to platform launchers via
            # sync_desktop_for_version; reinforce here if desktop still missing.
            if desk is not None and desktop_info.get("status") in (None, "skipped", "unavailable", "no_exe_source"):
                if sys.platform == "darwin":
                    desktop_info = place_macos_desktop_launcher(codex_root=eff_root, desktop_dir=desk, home=eff_home)
                elif os.name == "nt":
                    desktop_info = place_windows_cmd_launcher(codex_root=eff_root, desktop_dir=desk, home=eff_home)
            desktop_info = desktop_info or {"status": "skipped"}
            if desk is not None:
                desk_st = str(desktop_info.get("status") or "")
                if desk_st not in ("updated", "up_to_date", "retired_for_legacy"):
                    prev_ver = None
                    try:
                        bak_rel = eff_root / "skills" / ".ts-dev-dispatch.backup" / "RELEASE.json"
                        if bak_rel.is_file() and not bak_rel.is_symlink():
                            prev_ver = str(json.loads(bak_rel.read_text(encoding="utf-8")).get("version") or "").strip() or None
                    except (OSError, ValueError, TypeError):
                        prev_ver = None
                    if not prev_ver:
                        # First install: restore empty skill state (install should already have
                        # rolled back when require_desktop=True; this is a last-resort cleanup).
                        try:
                            active = eff_root / "skills" / "ts-dev-dispatch"
                            bak = eff_root / "skills" / ".ts-dev-dispatch.backup"
                            if active.exists() and not _is_link(active):
                                shutil.rmtree(active, ignore_errors=True)
                            if bak.exists() and not _is_link(bak):
                                shutil.rmtree(bak, ignore_errors=True)
                        except OSError:
                            pass
                        raise ValueError(
                            f"技能安装已撤销：桌面入口未就绪"
                            f"（{desk_st}{(' / ' + str(desktop_info.get('reason'))) if desktop_info.get('reason') else ''}）"
                        )
                    try:
                        codex_generic_deploy.rollback(
                            eff_root, prev_ver, sync_desktop=False, _already_locked=True
                        )
                    except TypeError:
                        codex_generic_deploy.rollback(eff_root, prev_ver, sync_desktop=False)
                    raise ValueError(
                        f"技能升级已回滚至 v{prev_ver}：桌面入口未就绪（{desk_st}"
                        f"{(' / ' + str(desktop_info.get('reason'))) if desktop_info.get('reason') else ''}）"
                    )
            return {
                "ok": True,
                "version": latest_ver,
                "skill_upgraded": True,
                "desktop": desktop_info,
                "hub_has_config_app": has_exe,
            }
    finally:
        shutil.rmtree(stg_dir, ignore_errors=True)


def _self_test() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory(prefix="ts-desk-test-") as raw_tmp:
        root = Path(raw_tmp)
        desk = root / "Desktop"
        hub = root / "hub"
        agents = root / "agents"
        desk.mkdir()
        rel32 = hub / RELEASES_SUBDIR / "v0.1.0-dev.32"
        rel33 = hub / RELEASES_SUBDIR / "v0.1.0-dev.33"
        rel32.mkdir(parents=True)
        rel33.mkdir(parents=True)
        b32 = b"MZ-FAKE-CONFIG-APP-V32"
        b33 = b"MZ-FAKE-CONFIG-APP-V33"
        s32 = hashlib.sha256(b32).hexdigest()
        s33 = hashlib.sha256(b33).hexdigest()
        (rel32 / "TS-Dispatch-Config.exe").write_bytes(b32)
        (rel33 / "TS-Dispatch-Config.exe").write_bytes(b33)
        (rel33 / "ts-dev-dispatch-0.1.0-dev.33.zip").write_bytes(b"PK-FAKE")
        (rel33 / "build-manifest.json").write_text(
            json.dumps(
                {
                    "version": "0.1.0-dev.33",
                    "config_app": {"filename": "TS-Dispatch-Config.exe", "sha256": s33},
                    "skill_archive": {
                        "filename": "ts-dev-dispatch-0.1.0-dev.33.zip",
                        "sha256": hashlib.sha256(b"PK-FAKE").hexdigest(),
                    },
                }
            ),
            encoding="utf-8",
        )

        # 1) SemVer 2.0 ordering & build metadata
        assert version_sort_key("0.1.0-dev.33") > version_sort_key("0.1.0-dev.32")
        assert version_sort_key("0.1.0") > version_sort_key("0.1.0-dev.99")
        assert version_order_key("0.1.0-dev.33+b2") > version_order_key("0.1.0-dev.33+b1")

        # 2) Place v32, upgrade to v33 prunes v32, refuses tampered sha
        r32 = place_versioned_desktop_exe(rel32 / "TS-Dispatch-Config.exe", s32, "0.1.0-dev.32", desk)
        assert r32["status"] == "updated" and (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").read_bytes() == b32
        r33 = place_versioned_desktop_exe(rel33 / "TS-Dispatch-Config.exe", s33, "0.1.0-dev.33", desk)
        assert r33["status"] == "updated" and not (desk / "TS-Dispatch-Config-v0.1.0-dev.32.exe").exists()
        assert (desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").read_bytes() == b33

        # 3) Hook failure rolls back replacement cleanly
        (desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").write_bytes(b"OLD-V33-ORIG")
        try:
            place_versioned_desktop_exe(
                rel33 / "TS-Dispatch-Config.exe",
                s33,
                "0.1.0-dev.33",
                desk,
                post_place_hook=lambda: (_ for _ in ()).throw(PermissionError("pin write blocked")),
            )
            raise AssertionError("expected hook failure")
        except PermissionError:
            pass
        assert (desk / "TS-Dispatch-Config-v0.1.0-dev.33.exe").read_bytes() == b"OLD-V33-ORIG"

        # 4) Legacy dev-dispatch release dir is preferred for pinning so ts-dev-dispatch never shadows it
        leg_rel = agents / "skill-releases" / "dev-dispatch" / "0.1.0-dev.32"
        leg_rel.mkdir(parents=True)
        (leg_rel / "MANIFEST.json").write_text('{"version":"0.1.0-dev.32"}\n', encoding="utf-8")
        pin_p = save_pinned_release_manifest(agents, "0.1.0-dev.32", s32)
        assert pin_p.parent == leg_rel
        assert not (agents / "skill-releases" / "ts-dev-dispatch" / "0.1.0-dev.32").exists()

    return True, "SemVer 2.0, atomic placement, rollback, and pin isolation passed"


def _macos_launcher_content(eff_root: Path) -> str:
    skill_dir = eff_root / "skills" / "ts-dev-dispatch"
    skill_posix = skill_dir.as_posix().replace("'", "'\"'\"'")
    return (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        f"SKILL_DIR='{skill_posix}'\n"
        'SCRIPT="$SKILL_DIR/pkg/mb-dispatch/scripts/config_ui.py"\n'
        'if [[ ! -f "$SCRIPT" ]]; then\n'
        '  echo "TS-dev-dispatch not found at $SCRIPT" >&2\n'
        "  exit 1\n"
        "fi\n"
        'for py in /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.13 '
        "/opt/homebrew/bin/python3 /usr/local/bin/python3 python3.12 python3.13 python3; do\n"
        '  if command -v "$py" >/dev/null 2>&1; then\n'
        '    if "$py" -c \'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)\' 2>/dev/null; then\n'
        '      exec "$py" "$SCRIPT" --desktop\n'
        "    fi\n"
        "  fi\n"
        "done\n"
        'echo "Python 3.11+ is required (brew install python@3.12)." >&2\n'
        "exit 1\n"
    )


def place_macos_desktop_launcher(
    codex_root: Path | None = None,
    *,
    desktop_dir: Path | None = None,
    home: Path | None = None,
) -> dict[str, object]:
    """Generate a double-clickable macOS `TS-Dispatch-Config.command` launcher atomically."""
    eff_home, eff_root, is_def_root = _resolve_sync_roots(home, codex_root)
    target_desk: Path | None = None
    if desktop_dir is not None:
        dispatch_telemetry.reject_reparse_chain(desktop_dir, stop_at=desktop_dir.parent)
        target_desk = desktop_dir if desktop_dir.is_dir() else None
    else:
        env_desk = os.environ.get("TS_DISPATCH_DESKTOP_DIR")
        if env_desk is not None:
            trimmed = env_desk.strip()
            if trimmed and trimmed.lower() not in ("off", "none", "0", "false"):
                p = Path(trimmed).expanduser()
                dispatch_telemetry.reject_reparse_chain(p, stop_at=p.parent)
                target_desk = p if p.is_dir() else None
        elif sys.platform == "darwin" and is_def_root and dispatch_telemetry._is_default_codex_home(eff_home):
            cand = Path.home() / "Desktop"
            dispatch_telemetry.reject_reparse_chain(cand, stop_at=cand.parent)
            target_desk = cand if cand.is_dir() else None
    if target_desk is None:
        return {"status": "skipped", "reason": "desktop_not_applicable"}

    launcher_path = target_desk / "TS-Dispatch-Config.command"
    dispatch_telemetry.reject_reparse_chain(launcher_path, stop_at=target_desk)
    content = _macos_launcher_content(eff_root)
    if launcher_path.is_file():
        try:
            existing = launcher_path.read_bytes()
        except OSError:
            existing = b""
        if existing == content.encode("utf-8"):
            if stat.S_IMODE(launcher_path.stat().st_mode) != 0o755:
                os.chmod(launcher_path, 0o755)
            return {"status": "up_to_date", "path": str(launcher_path)}

    fd, tmp_name = tempfile.mkstemp(prefix=".TS-Dispatch-Config.", suffix=".tmp", dir=str(target_desk))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_name, 0o755)
        os.replace(tmp_name, launcher_path)
        _note_desktop_mutation(launcher_path)
    except BaseException:
        try:
            Path(tmp_name).unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return {"status": "updated", "path": str(launcher_path)}


def _windows_cmd_script_path(eff_root: Path) -> Path:
    return eff_root / "skills" / "ts-dev-dispatch" / "pkg" / "mb-dispatch" / "scripts" / "config_ui.py"


def _windows_cmd_python(python_exe: str | None = None) -> str | None:
    py = python_exe or sys.executable
    py_name = Path(str(py)).name
    # Only reject frozen/desktop configurator EXEs — never ordinary python.exe / py.exe.
    if python_exe is None and (
        getattr(sys, "frozen", False) or bool(DESKTOP_APP_RE.match(py_name))
    ):
        import shutil as _shutil

        found = _shutil.which("python") or _shutil.which("python3") or _shutil.which("py")
        if not found:
            return None
        py = found
    return str(py)


def _windows_cmd_launcher_content(eff_root: Path, python_exe: str) -> str | None:
    script = _windows_cmd_script_path(eff_root)
    # Quoted paths can contain ampersands and carets; percent expansion is
    # still rejected and delayed expansion disabled for literal exclamation marks.
    if any(ch in f"{python_exe}{script}" for ch in '"%|<>\r\n'):
        return None
    return (
        "@echo off\r\n"
        "setlocal DisableDelayedExpansion\r\n"
        "chcp 65001 >nul\r\n"
        f'set "SCRIPT={script}"\r\n'
        'if not exist "%SCRIPT%" (echo TS-dev-dispatch config_ui.py not found. & pause & exit /b 1)\r\n'
        f'if exist "{python_exe}" ("{python_exe}" "%SCRIPT%" --desktop) else (python "%SCRIPT%" --desktop)\r\n'
        "if errorlevel 1 pause\r\n"
    )


def _windows_cmd_matches_official(win_cmd: Path, eff_root: Path, python_exe: str | None = None) -> bool:
    py = _windows_cmd_python(python_exe)
    if not py:
        return False
    content = _windows_cmd_launcher_content(eff_root, py)
    if content is None:
        return False
    script = _windows_cmd_script_path(eff_root)
    try:
        return script.is_file() and (not _is_link(win_cmd)) and win_cmd.read_bytes() == content.encode("utf-8")
    except OSError:
        return False


def place_windows_cmd_launcher(
    codex_root: Path | None = None,
    *,
    desktop_dir: Path | None = None,
    home: Path | None = None,
    python_exe: str | None = None,
    launcher_only: bool = False,
) -> dict[str, object]:
    """Place a `TS-Dispatch-Config.cmd` that runs the Python config UI when no Desktop EXE exists.

    The packaged EXE is only distributed through the LAN release hub; machines without
    that hub still get a working double-click entry point.
    """
    _, eff_root, _ = _resolve_sync_roots(home, codex_root)
    target_desk = resolve_desktop_dir(desktop_dir, codex_root=codex_root, home=home)
    if target_desk is None:
        return {"status": "skipped", "reason": "desktop_not_applicable"}
    # Only a verified same-version EXE satisfies the desktop entry; stale/other EXEs must not block CMD.
    inst_ver = _detect_installed_version(eff_root)
    if inst_ver and not launcher_only:
        try:
            ver = validate_version(inst_ver)
            expected = target_desk / desktop_exe_name(ver)
            pinned = load_pinned_release_manifest(eff_root, ver)
            pin_sha = (
                str((pinned.get("config_app") or {}).get("sha256") or "").strip().lower()
                if isinstance(pinned, dict)
                else ""
            )
            if expected.is_file() and not _is_link(expected) and pin_sha:
                if _sha256_file(expected) == pin_sha:
                    return {"status": "up_to_date", "reason": "desktop_exe_present", "path": str(expected)}
        except (OSError, ValueError):
            pass
    launcher_path = target_desk / "TS-Dispatch-Config.cmd"
    dispatch_telemetry.reject_reparse_chain(launcher_path, stop_at=target_desk)
    py = _windows_cmd_python(python_exe)
    if not py:
        return {"status": "skipped", "reason": "no_python_interpreter"}
    content = _windows_cmd_launcher_content(eff_root, py)
    if content is None:
        return {"status": "skipped", "reason": "unsafe_path"}
    try:
        if launcher_path.read_bytes() == content.encode("utf-8"):
            return {"status": "up_to_date", "path": str(launcher_path)}
    except OSError:
        pass
    fd, tmp_name = tempfile.mkstemp(prefix=".TS-Dispatch-Config.", suffix=".tmp", dir=str(target_desk))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(content)
        os.replace(tmp_name, launcher_path)
        _note_desktop_mutation(launcher_path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise
    return {"status": "updated", "path": str(launcher_path)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="同步或升级桌面版 TS-Dispatch-Config-v<版本号>.exe")
    parser.add_argument("--self-test", action="store_true")
    sub = parser.add_subparsers(dest="cmd")

    for name, hlp in (
        ("status", "查看本机技能、桌面程序与发布中心最新版本状态"),
        ("verify", "按本机固定摘要只读校验桌面配置程序"),
        ("sync", "将指定版本配置中心投放至桌面并清理旧版"),
        ("upgrade", "从局域网发布中心升级技能与桌面配置程序至最新版"),
    ):
        sp = sub.add_parser(name, help=hlp)
        if name == "sync":
            sp.add_argument("--version", required=True)
            sp.add_argument("--archive", type=Path)
        else:
            sp.add_argument("--installed-version")
            if name == "upgrade":
                sp.add_argument("--expected-version")
                sp.add_argument("--expected-zip-sha256")
                sp.add_argument("--expected-exe-sha256")
        sp.add_argument("--codex-root", type=Path)
        sp.add_argument("--desktop-dir", type=Path)

    args = parser.parse_args(argv)
    if args.self_test:
        ok, msg = _self_test()
        print(f"[desktop_sync] {msg}")
        return 0 if ok else 1

    cmd = args.cmd or "status"
    try:
        if cmd == "sync":
            out = place_for_active_skill(
                expected_version=args.version,
                archive_path=args.archive,
                codex_root=args.codex_root,
                desktop_dir=args.desktop_dir,
            )
            ok_exit = bool(out.get("ok"))
        elif cmd == "verify":
            out = verify_desktop_only(
                installed_version=args.installed_version, codex_root=args.codex_root, desktop_dir=args.desktop_dir
            )
            ok_exit = bool(out.get("ok"))
        elif cmd == "upgrade":
            exp_ver = args.expected_version
            exp_zip = (args.expected_zip_sha256 or "").strip().lower() or None
            exp_exe = (args.expected_exe_sha256 or "").strip().lower() or None
            eff_home, _eff_root, _ = _resolve_sync_roots(None, args.codex_root)
            latest = find_latest_hub_release(home=eff_home)
            if not latest:
                raise ValueError("未连接局域网发布中心或未找到有效发布版本")
            if exp_ver:
                if str(latest.get("version")) != validate_version(exp_ver):
                    raise ValueError("发布中心最新版本与 --expected-version 不一致，请刷新后重试")
            else:
                exp_ver = str(latest["version"])
            if exp_zip is None:
                exp_zip = str(latest["zip_sha256"]).strip().lower()
            elif exp_zip != str(latest["zip_sha256"]).strip().lower():
                raise ValueError("发布中心技能包摘要与确认值不符")
            if latest.get("has_config_app"):
                hub_exe = str(latest.get("exe_sha256") or "").strip().lower()
                if exp_exe is None:
                    exp_exe = hub_exe or None
                elif exp_exe != hub_exe:
                    raise ValueError("发布中心 EXE 摘要与确认值不符")
            elif exp_exe:
                raise ValueError("发布中心最新版尚未提供配置程序 EXE，与确认值不符")
            out = upgrade_to_latest(
                installed_version=args.installed_version,
                expected_version=exp_ver,
                expected_zip_sha256=exp_zip,
                expected_exe_sha256=exp_exe,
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
