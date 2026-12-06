"""Safe, reproducible Codex skill package construction and extraction primitives."""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import math
import os
import re
import secrets
import stat
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

MANIFEST_NAME = "MANIFEST.json"
REPARSE_POINT = 0x400
HASH_RE = re.compile(r"[0-9a-f]{64}\Z")
COMMIT_RE = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
VERSION_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z._+-]*\Z")
WINDOWS_INVALID_CHARS = frozenset('<>"|?*')
WINDOWS_RESERVED = {
    "con", "prn", "aux", "nul",
    *(f"com{number}" for number in range(1, 10)),
    *(f"lpt{number}" for number in range(1, 10)),
    *(f"com{number}" for number in "¹²³"),
    *(f"lpt{number}" for number in "¹²³"),
}
ALLOWED_MODES = {0o644, 0o755}
ZIP_TIMESTAMP = (1980, 1, 1, 0, 0, 0)


class PackagingError(ValueError):
    """A deliberately value-free package rejection."""

    def __init__(self) -> None:
        super().__init__("package rejected")


@dataclass(frozen=True)
class ArchiveLimits:
    max_archive_size: int = 128 * 1024 * 1024
    max_entries: int = 2048
    max_file_size: int = 32 * 1024 * 1024
    max_total_size: int = 256 * 1024 * 1024
    max_compression_ratio: float = 200.0

    def validate(self) -> None:
        if (type(self.max_archive_size) is not int or self.max_archive_size < 1
                or type(self.max_entries) is not int or self.max_entries < 1
                or type(self.max_file_size) is not int or self.max_file_size < 1
                or type(self.max_total_size) is not int or self.max_total_size < 1
                or type(self.max_compression_ratio) not in {int, float}
                or not math.isfinite(self.max_compression_ratio)
                or self.max_compression_ratio < 1):
            raise PackagingError()


DEFAULT_LIMITS = ArchiveLimits()


def _duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise PackagingError()
        result[key] = value
    return result


def _is_link_or_reparse(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & REPARSE_POINT
    )


def _validate_component(component: str) -> None:
    if (not component or unicodedata.normalize("NFC", component) != component
            or component in {".", ".."} or component[-1] in {" ", "."}
            or ":" in component
            or any(char in WINDOWS_INVALID_CHARS for char in component)
            or any(
                ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF
                for char in component
            )
            or component.split(".", 1)[0].casefold() in WINDOWS_RESERVED):
        raise PackagingError()


def validate_archive_path(value: Any) -> str:
    """Return a canonical safe relative POSIX archive path."""
    if not isinstance(value, str) or not value or "\\" in value or value.startswith("/"):
        raise PackagingError()
    if value.endswith("/") or "//" in value:
        raise PackagingError()
    parts = value.split("/")
    for component in parts:
        _validate_component(component)
    if PurePosixPath(value).as_posix() != value:
        raise PackagingError()
    return value


def _structural_path_check(paths: list[str]) -> None:
    folded_paths: set[str] = set()
    folded_files = {path.casefold() for path in paths}
    component_spellings: dict[tuple[str, ...], tuple[str, ...]] = {}
    for path in paths:
        folded = path.casefold()
        if folded in folded_paths:
            raise PackagingError()
        folded_paths.add(folded)
        parts = tuple(path.split("/"))
        for length in range(1, len(parts) + 1):
            prefix = parts[:length]
            folded_prefix = tuple(part.casefold() for part in prefix)
            previous = component_spellings.setdefault(folded_prefix, prefix)
            if previous != prefix:
                raise PackagingError()
        for length in range(1, len(parts)):
            if "/".join(parts[:length]).casefold() in folded_files:
                raise PackagingError()


def _validate_absolute_path(path: Path) -> Path:
    raw = str(path)
    windows_form = raw.replace("/", "\\")
    if windows_form.startswith(("\\\\?\\", "\\\\.\\", "\\??\\")):
        raise PackagingError()
    if not path.is_absolute() or ".." in path.parts or os.path.normpath(raw) != raw:
        raise PackagingError()
    for component in path.parts[1:]:
        _validate_component(component)
    return path


def _check_existing_ancestry(path: Path, *, final_may_be_missing: bool) -> None:
    current = Path(path.anchor)
    missing = False
    for component in path.parts[1:]:
        current /= component
        try:
            info = current.lstat()
        except FileNotFoundError:
            missing = True
            break
        except OSError as exc:
            raise PackagingError() from exc
        if _is_link_or_reparse(info) or not stat.S_ISDIR(info.st_mode):
            raise PackagingError()
    if missing and not final_may_be_missing:
        raise PackagingError()


def _mode(info: os.stat_result) -> int:
    return 0o755 if stat.S_IMODE(info.st_mode) & 0o111 else 0o644


def _windows_directory_identity(path: Path) -> tuple[int, int]:
    import ctypes
    from ctypes import wintypes

    class FileInformation(ctypes.Structure):
        _fields_ = [
            ("attributes", wintypes.DWORD),
            ("creation_time", wintypes.FILETIME),
            ("access_time", wintypes.FILETIME),
            ("write_time", wintypes.FILETIME),
            ("volume_serial", wintypes.DWORD),
            ("file_size_high", wintypes.DWORD),
            ("file_size_low", wintypes.DWORD),
            ("number_of_links", wintypes.DWORD),
            ("file_index_high", wintypes.DWORD),
            ("file_index_low", wintypes.DWORD),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel.CreateFileW
    create_file.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    create_file.restype = wintypes.HANDLE
    get_info = kernel.GetFileInformationByHandle
    get_info.argtypes = [wintypes.HANDLE, ctypes.POINTER(FileInformation)]
    get_info.restype = wintypes.BOOL
    handle = create_file(
        str(path), 0x80, 0x1 | 0x2 | 0x4, None, 3, 0x02000000 | 0x00200000, None
    )
    if handle == wintypes.HANDLE(-1).value:
        raise PackagingError()
    try:
        information = FileInformation()
        if not get_info(handle, ctypes.byref(information)):
            raise PackagingError()
        if information.attributes & REPARSE_POINT:
            raise PackagingError()
        file_index = (information.file_index_high << 32) | information.file_index_low
        return information.volume_serial, file_index
    finally:
        kernel.CloseHandle(handle)


def _windows_open_exclusive(path: Path) -> int:
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel.CreateFileW
    create_file.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    create_file.restype = wintypes.HANDLE
    handle = create_file(
        str(path),
        0x40000000 | 0x00010000,
        0x1 | 0x2,
        None,
        1,
        0x80 | 0x00200000,
        None,
    )
    if handle == wintypes.HANDLE(-1).value:
        raise PackagingError()
    try:
        return msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
    except (OSError, ValueError) as exc:
        kernel.CloseHandle(handle)
        raise PackagingError() from exc


def _windows_mark_delete(descriptor: int) -> None:
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class FileDispositionInformation(ctypes.Structure):
        _fields_ = [("delete_file", wintypes.BOOL)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    set_information = kernel.SetFileInformationByHandle
    set_information.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD
    ]
    set_information.restype = wintypes.BOOL
    disposition = FileDispositionInformation(True)
    if not set_information(
        msvcrt.get_osfhandle(descriptor),
        4,
        ctypes.byref(disposition),
        ctypes.sizeof(disposition),
    ):
        raise PackagingError()


def _directory_identity(path: Path) -> tuple[int, int]:
    if os.name == "nt":
        return _windows_directory_identity(path)
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISDIR(info.st_mode):
                raise PackagingError()
            return info.st_dev, info.st_ino
        finally:
            os.close(descriptor)
    except (OSError, PackagingError) as exc:
        raise PackagingError() from exc


def _verify_directory_identities(identities: dict[Path, tuple[int, int]]) -> None:
    for path, expected in identities.items():
        if _directory_identity(path) != expected:
            raise PackagingError()


def _run_hook(hook: Any, stage: str, path: Path) -> None:
    if hook is not None:
        hook(stage, path)


def _read_regular(path: Path) -> tuple[bytes, os.stat_result]:
    try:
        before = path.lstat()
        if _is_link_or_reparse(before) or not stat.S_ISREG(before.st_mode):
            raise PackagingError()
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_dev, opened.st_ino, opened.st_size) != (
                before.st_dev, before.st_ino, before.st_size
            ):
                raise PackagingError()
            data = stream.read()
        after = path.lstat()
        if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) != (
            before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns
        ):
            raise PackagingError()
        return data, before
    except (OSError, PackagingError) as exc:
        raise PackagingError() from exc


def _source_inventory(
    source: Path, *, retain: bool, _hook: Any = None
) -> tuple[dict[str, dict[str, Any]], dict[str, bytes]]:
    source = _validate_absolute_path(source)
    _check_existing_ancestry(source, final_may_be_missing=False)
    try:
        info = source.lstat()
    except OSError as exc:
        raise PackagingError() from exc
    if _is_link_or_reparse(info) or not stat.S_ISDIR(info.st_mode):
        raise PackagingError()

    files: dict[str, dict[str, Any]] = {}
    contents: dict[str, bytes] = {}
    directory_identities = {source: _directory_identity(source)}
    pending = [(source, "")]
    while pending:
        directory, prefix = pending.pop()
        _verify_directory_identities(directory_identities)
        try:
            entries = sorted(os.scandir(directory), key=lambda entry: entry.name)
        except OSError as exc:
            raise PackagingError() from exc
        for entry in entries:
            _verify_directory_identities(directory_identities)
            rel = f"{prefix}/{entry.name}" if prefix else entry.name
            validate_archive_path(rel)
            if rel.casefold() == MANIFEST_NAME.casefold():
                raise PackagingError()
            try:
                entry_info = entry.stat(follow_symlinks=False)
            except OSError as exc:
                raise PackagingError() from exc
            if _is_link_or_reparse(entry_info):
                raise PackagingError()
            if stat.S_ISDIR(entry_info.st_mode):
                child = Path(entry.path)
                directory_identities[child] = _directory_identity(child)
                pending.append((child, rel))
            elif stat.S_ISREG(entry_info.st_mode):
                data, stable_info = _read_regular(Path(entry.path))
                _run_hook(_hook, "after-source-file-read", Path(entry.path))
                _verify_directory_identities(directory_identities)
                confirmed_data, confirmed_info = _read_regular(Path(entry.path))
                if (confirmed_data != data
                        or (confirmed_info.st_dev, confirmed_info.st_ino)
                        != (stable_info.st_dev, stable_info.st_ino)):
                    raise PackagingError()
                files[rel] = {
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "size": len(data),
                    "mode": _mode(stable_info),
                }
                if retain:
                    contents[rel] = data
            else:
                raise PackagingError()
    _verify_directory_identities(directory_identities)
    files = dict(sorted(files.items()))
    _structural_path_check(list(files))
    return files, contents


def _canonical_json(value: Any) -> bytes:
    try:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError, RecursionError) as exc:
        raise PackagingError() from exc


def _tree_sha256(files: dict[str, dict[str, Any]]) -> str:
    return hashlib.sha256(_canonical_json(files)).hexdigest()


def _validate_manifest(manifest: Any) -> dict[str, Any]:
    required = {
        "schema", "platform", "variant", "source_commit", "tree_sha256", "version", "files"
    }
    if not isinstance(manifest, dict) or set(manifest) != required:
        raise PackagingError()
    if type(manifest["schema"]) is not int or manifest["schema"] != 1:
        raise PackagingError()
    if (
        not isinstance(manifest["platform"], str)
        or manifest["platform"] not in {"zcode", "codex"}
        or not isinstance(manifest["variant"], str)
        or manifest["variant"] not in {"native", "generic"}
    ):
        raise PackagingError()
    if not isinstance(manifest["source_commit"], str) or not COMMIT_RE.fullmatch(
        manifest["source_commit"]
    ):
        raise PackagingError()
    if not isinstance(manifest["version"], str) or not VERSION_RE.fullmatch(manifest["version"]):
        raise PackagingError()
    files = manifest["files"]
    if not isinstance(files, dict):
        raise PackagingError()
    for path, metadata in files.items():
        if not isinstance(path, str):
            raise PackagingError()
        validate_archive_path(path)
        if path.casefold() == MANIFEST_NAME.casefold():
            raise PackagingError()
        if (not isinstance(metadata, dict) or set(metadata) != {"sha256", "size", "mode"}
                or not isinstance(metadata["sha256"], str)
                or HASH_RE.fullmatch(metadata["sha256"]) is None
                or type(metadata["size"]) is not int or metadata["size"] < 0
                or type(metadata["mode"]) is not int or metadata["mode"] not in ALLOWED_MODES):
            raise PackagingError()
    ordered_files = dict(sorted(files.items()))
    _structural_path_check(list(ordered_files))
    if (not isinstance(manifest["tree_sha256"], str)
            or not HASH_RE.fullmatch(manifest["tree_sha256"])
            or not hmac.compare_digest(manifest["tree_sha256"], _tree_sha256(ordered_files))):
        raise PackagingError()
    return {**manifest, "files": ordered_files}


def build_manifest(
    source: Path, *, variant: str, source_commit: str, version: str,
    platform: str = "zcode", _hook: Any = None
) -> dict[str, Any]:
    files, _ = _source_inventory(source, retain=False, _hook=_hook)
    manifest = {
        "schema": 1,
        "platform": platform,
        "variant": variant,
        "source_commit": source_commit,
        "tree_sha256": _tree_sha256(files),
        "version": version,
        "files": files,
    }
    return _validate_manifest(manifest)


def _zip_info(path: str, mode: int) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(path, ZIP_TIMESTAMP)
    info.create_system = 3
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = (stat.S_IFREG | mode) << 16
    info.flag_bits = 0
    return info


def _build_zip_bytes(entries: dict[str, tuple[int, bytes]]) -> bytes:
    output = io.BytesIO()
    try:
        with zipfile.ZipFile(
            output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
        ) as archive:
            for path in sorted(entries):
                mode, data = entries[path]
                archive.writestr(_zip_info(path, mode), data)
    except (OSError, RuntimeError, ValueError, zipfile.BadZipFile) as exc:
        raise PackagingError() from exc
    return output.getvalue()


def build_reproducible_zip(
    source: Path, manifest: dict[str, Any], *, _hook: Any = None
) -> bytes:
    manifest = _validate_manifest(manifest)
    files, contents = _source_inventory(source, retain=True, _hook=_hook)
    if files != manifest["files"]:
        raise PackagingError()
    manifest_bytes = _canonical_json(manifest) + b"\n"
    entries = {
        MANIFEST_NAME: (0o644, manifest_bytes),
        **{
            path: (manifest["files"][path]["mode"], contents[path])
            for path in contents
        },
    }
    return _build_zip_bytes(entries)


def archive_sha256(archive: bytes) -> str:
    if not isinstance(archive, bytes):
        raise PackagingError()
    return hashlib.sha256(archive).hexdigest()


def verify_trusted_digest(archive: bytes, trusted_sha256: str) -> None:
    if (not isinstance(trusted_sha256, str) or HASH_RE.fullmatch(trusted_sha256) is None
            or not hmac.compare_digest(archive_sha256(archive), trusted_sha256)):
        raise PackagingError()


def _read_zip_member(
    archive: zipfile.ZipFile, info: zipfile.ZipInfo, limits: ArchiveLimits
) -> bytes:
    digest = bytearray()
    total = 0
    try:
        with archive.open(info, "r") as stream:
            while block := stream.read(1024 * 1024):
                total += len(block)
                if total > limits.max_file_size or total > info.file_size:
                    raise PackagingError()
                digest.extend(block)
    except (OSError, RuntimeError, zipfile.BadZipFile, EOFError, PackagingError) as exc:
        raise PackagingError() from exc
    if total != info.file_size:
        raise PackagingError()
    return bytes(digest)


def audit_zip(
    archive_bytes: bytes, trusted_sha256: str, limits: ArchiveLimits = DEFAULT_LIMITS
) -> tuple[dict[str, Any], dict[str, zipfile.ZipInfo]]:
    limits.validate()
    if not isinstance(archive_bytes, bytes) or len(archive_bytes) > limits.max_archive_size:
        raise PackagingError()
    verify_trusted_digest(archive_bytes, trusted_sha256)
    eocd = archive_bytes.rfind(b"PK\x05\x06")
    if eocd < 0 or eocd + 22 > len(archive_bytes):
        raise PackagingError()
    comment_size = int.from_bytes(archive_bytes[eocd + 20:eocd + 22], "little")
    if comment_size != 0 or eocd + 22 != len(archive_bytes):
        raise PackagingError()
    try:
        with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as archive:
            infos = archive.infolist()
            if not infos or len(infos) > limits.max_entries:
                raise PackagingError()
            if archive.comment or min(info.header_offset for info in infos) != 0:
                raise PackagingError()
            names = [info.filename for info in infos]
            if names != sorted(names) or len(set(names)) != len(names):
                raise PackagingError()
            for name in names:
                validate_archive_path(name)
            _structural_path_check(names)
            total_size = 0
            by_name: dict[str, zipfile.ZipInfo] = {}
            for info in infos:
                mode = (info.external_attr >> 16) & 0xFFFF
                if (info.is_dir() or info.create_system != 3 or stat.S_IFMT(mode) != stat.S_IFREG
                        or info.compress_type != zipfile.ZIP_DEFLATED
                        or info.date_time != ZIP_TIMESTAMP or info.extra or info.comment
                        or info.flag_bits & ~0x800 or info.file_size > limits.max_file_size):
                    raise PackagingError()
                total_size += info.file_size
                if total_size > limits.max_total_size:
                    raise PackagingError()
                ratio = info.file_size / max(info.compress_size, 1)
                if not math.isfinite(ratio) or ratio > limits.max_compression_ratio:
                    raise PackagingError()
                by_name[info.filename] = info
            if MANIFEST_NAME not in by_name:
                raise PackagingError()
            raw_manifest = _read_zip_member(archive, by_name[MANIFEST_NAME], limits)
            try:
                parsed = json.loads(raw_manifest.decode("utf-8"), object_pairs_hook=_duplicate_keys)
            except (
                UnicodeDecodeError, json.JSONDecodeError, PackagingError, RecursionError
            ) as exc:
                raise PackagingError() from exc
            manifest = _validate_manifest(parsed)
            if raw_manifest != _canonical_json(manifest) + b"\n":
                raise PackagingError()
            expected = {MANIFEST_NAME, *manifest["files"]}
            if set(by_name) != expected:
                raise PackagingError()
            if stat.S_IMODE((by_name[MANIFEST_NAME].external_attr >> 16) & 0xFFFF) != 0o644:
                raise PackagingError()
            member_data = {MANIFEST_NAME: raw_manifest}
            for path, metadata in manifest["files"].items():
                info = by_name[path]
                if (info.file_size != metadata["size"]
                        or stat.S_IMODE((info.external_attr >> 16) & 0xFFFF) != metadata["mode"]):
                    raise PackagingError()
                data = _read_zip_member(archive, info, limits)
                if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), metadata["sha256"]):
                    raise PackagingError()
                member_data[path] = data
            canonical_entries = {
                MANIFEST_NAME: (0o644, raw_manifest),
                **{
                    path: (manifest["files"][path]["mode"], member_data[path])
                    for path in manifest["files"]
                },
            }
            if not hmac.compare_digest(archive_bytes, _build_zip_bytes(canonical_entries)):
                raise PackagingError()
            return manifest, by_name
    except (OSError, RuntimeError, ValueError, zipfile.BadZipFile, PackagingError) as exc:
        raise PackagingError() from exc


def _inventory_destination(destination: Path) -> dict[str, dict[str, Any]]:
    files: dict[str, dict[str, Any]] = {}
    pending = [(destination, "")]
    while pending:
        directory, prefix = pending.pop()
        try:
            entries = sorted(os.scandir(directory), key=lambda entry: entry.name)
        except OSError as exc:
            raise PackagingError() from exc
        for entry in entries:
            rel = f"{prefix}/{entry.name}" if prefix else entry.name
            info = entry.stat(follow_symlinks=False)
            if _is_link_or_reparse(info):
                raise PackagingError()
            if stat.S_ISDIR(info.st_mode):
                pending.append((Path(entry.path), rel))
            elif stat.S_ISREG(info.st_mode):
                data, _ = _read_regular(Path(entry.path))
                files[rel] = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
            else:
                raise PackagingError()
    return dict(sorted(files.items()))


def _expected_extracted(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    expected = {
        path: {"sha256": metadata["sha256"], "size": metadata["size"]}
        for path, metadata in manifest["files"].items()
    }
    manifest_bytes = _canonical_json(manifest) + b"\n"
    expected[MANIFEST_NAME] = {
        "sha256": hashlib.sha256(manifest_bytes).hexdigest(), "size": len(manifest_bytes)
    }
    return dict(sorted(expected.items()))


def _destination_name(factory: Any) -> str:
    name = factory() if factory is not None else "zcode-" + secrets.token_hex(16)
    if not isinstance(name, str) or "/" in name or "\\" in name:
        raise PackagingError()
    _validate_component(name)
    return name


def _write_stream(source: Any, output: Any, expected_size: int, limits: ArchiveLimits) -> None:
    total = 0
    while block := source.read(1024 * 1024):
        total += len(block)
        if total > limits.max_file_size or total > expected_size:
            raise PackagingError()
        output.write(block)
    if total != expected_size:
        raise PackagingError()


def _extract_windows(
    archive_bytes: bytes,
    manifest: dict[str, Any],
    infos: dict[str, zipfile.ZipInfo],
    staging_root: Path,
    destination: Path,
    limits: ArchiveLimits,
    hook: Any,
) -> None:
    identities = {staging_root: _directory_identity(staging_root)}
    try:
        destination.mkdir()
        identities[destination] = _directory_identity(destination)
        _run_hook(hook, "after-destination-created", destination)
        _verify_directory_identities(identities)
        with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as archive:
            for path in sorted(infos):
                _verify_directory_identities(identities)
                parts = PurePosixPath(path).parts
                parent = destination
                for component in parts[:-1]:
                    child = parent / component
                    if child not in identities:
                        try:
                            child.mkdir()
                        except FileExistsError:
                            pass
                        identities[child] = _directory_identity(child)
                    parent = child
                    _verify_directory_identities(identities)
                target = parent / parts[-1]
                _run_hook(hook, "before-file-open", target)
                _verify_directory_identities(identities)
                descriptor = _windows_open_exclusive(target)
                try:
                    _run_hook(hook, "after-file-open", target)
                    _verify_directory_identities(identities)
                    opened = os.fstat(descriptor)
                    current = target.lstat()
                    if (_is_link_or_reparse(current) or not stat.S_ISREG(current.st_mode)
                            or (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino)):
                        raise PackagingError()
                    with (
                        os.fdopen(descriptor, "wb") as output,
                        archive.open(path, "r") as source,
                    ):
                        descriptor = -1
                        _write_stream(source, output, infos[path].file_size, limits)
                        output.flush()
                        os.fsync(output.fileno())
                        _verify_directory_identities(identities)
                        current = target.lstat()
                        if (opened.st_dev, opened.st_ino) != (
                            current.st_dev, current.st_ino
                        ):
                            raise PackagingError()
                except Exception:
                    if descriptor >= 0:
                        _windows_mark_delete(descriptor)
                    raise
                finally:
                    if descriptor >= 0:
                        os.close(descriptor)
                _run_hook(hook, "after-file-write", target)
                _verify_directory_identities(identities)
        _run_hook(hook, "before-final-verify", destination)
        _verify_directory_identities(identities)
        if _inventory_destination(destination) != _expected_extracted(manifest):
            raise PackagingError()
        _verify_directory_identities(identities)
    except Exception:
        _run_hook(hook, "before-cleanup", destination)
        # Windows has no openat-style recursive removal. Retain a failed random
        # child for an owner-controlled, identity-aware cleanup pass rather than
        # risk deleting a replacement swapped in after any path identity check.
        raise


def _extract_posix(
    archive_bytes: bytes,
    manifest: dict[str, Any],
    infos: dict[str, zipfile.ZipInfo],
    staging_root: Path,
    destination_name: str,
    limits: ArchiveLimits,
    hook: Any,
) -> None:
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    staging_fd = os.open(staging_root, directory_flags)
    destination_fd = -1
    directories: dict[tuple[str, ...], int] = {}
    created_directories: list[tuple[int, str, int]] = []
    created_files: list[tuple[int, str]] = []
    try:
        os.mkdir(destination_name, mode=0o700, dir_fd=staging_fd)
        destination_fd = os.open(destination_name, directory_flags, dir_fd=staging_fd)
        destination_identity = os.fstat(destination_fd)
        directories[()] = destination_fd
        _run_hook(hook, "after-destination-created", staging_root / destination_name)
        with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as archive:
            for path in sorted(infos):
                parts = PurePosixPath(path).parts
                parent_key: tuple[str, ...] = ()
                for component in parts[:-1]:
                    child_key = (*parent_key, component)
                    if child_key not in directories:
                        parent_fd = directories[parent_key]
                        os.mkdir(component, mode=0o700, dir_fd=parent_fd)
                        child_fd = os.open(component, directory_flags, dir_fd=parent_fd)
                        directories[child_key] = child_fd
                        created_directories.append((parent_fd, component, child_fd))
                    parent_key = child_key
                parent_fd = directories[parent_key]
                target = staging_root / destination_name / Path(*parts)
                _run_hook(hook, "before-file-open", target)
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                file_fd = os.open(parts[-1], flags, 0o600, dir_fd=parent_fd)
                created_files.append((parent_fd, parts[-1]))
                with os.fdopen(file_fd, "wb") as output, archive.open(path, "r") as source:
                    _write_stream(source, output, infos[path].file_size, limits)
                    output.flush()
                    os.fsync(output.fileno())
                mode = 0o644 if path == MANIFEST_NAME else manifest["files"][path]["mode"]
                os.chmod(parts[-1], mode, dir_fd=parent_fd, follow_symlinks=False)
                if stat.S_IMODE(os.stat(
                    parts[-1], dir_fd=parent_fd, follow_symlinks=False
                ).st_mode) != mode:
                    raise PackagingError()
                _run_hook(hook, "after-file-write", target)
        _run_hook(hook, "before-final-verify", staging_root / destination_name)
        visible = os.stat(destination_name, dir_fd=staging_fd, follow_symlinks=False)
        if (visible.st_dev, visible.st_ino) != (
            destination_identity.st_dev, destination_identity.st_ino
        ):
            raise PackagingError()
        if _inventory_destination(staging_root / destination_name) != _expected_extracted(manifest):
            raise PackagingError()
        visible_after = os.stat(destination_name, dir_fd=staging_fd, follow_symlinks=False)
        if (visible_after.st_dev, visible_after.st_ino) != (
            destination_identity.st_dev, destination_identity.st_ino
        ):
            raise PackagingError()
    except Exception:
        _run_hook(hook, "before-cleanup", staging_root / destination_name)
        for parent_fd, name in reversed(created_files):
            try:
                os.unlink(name, dir_fd=parent_fd)
            except OSError:
                pass
        for parent_fd, name, _child_fd in reversed(created_directories):
            try:
                os.rmdir(name, dir_fd=parent_fd)
            except OSError:
                pass
        if destination_fd >= 0:
            try:
                visible = os.stat(destination_name, dir_fd=staging_fd, follow_symlinks=False)
                held = os.fstat(destination_fd)
                if (visible.st_dev, visible.st_ino) == (held.st_dev, held.st_ino):
                    os.rmdir(destination_name, dir_fd=staging_fd)
            except OSError:
                pass
        raise
    finally:
        for _, _, child_fd in reversed(created_directories):
            try:
                os.close(child_fd)
            except OSError:
                pass
        if destination_fd >= 0:
            try:
                os.close(destination_fd)
            except OSError:
                pass
        os.close(staging_fd)


def extract_verified_zip(
    archive_bytes: bytes,
    trusted_sha256: str,
    staging_root: Path,
    limits: ArchiveLimits = DEFAULT_LIMITS,
    *,
    _name_factory: Any = None,
    _hook: Any = None,
) -> tuple[dict[str, Any], Path]:
    manifest, infos = audit_zip(archive_bytes, trusted_sha256, limits)
    staging_root = _validate_absolute_path(staging_root)
    _check_existing_ancestry(staging_root, final_may_be_missing=False)
    try:
        if not stat.S_ISDIR(staging_root.lstat().st_mode):
            raise PackagingError()
        name = _destination_name(_name_factory)
        destination = staging_root / name
        if destination.exists() or destination.is_symlink():
            raise PackagingError()
        if os.name == "nt":
            _extract_windows(
                archive_bytes, manifest, infos, staging_root, destination, limits, _hook
            )
        else:
            _extract_posix(
                archive_bytes, manifest, infos, staging_root, name, limits, _hook
            )
        return manifest, destination
    except PackagingError:
        raise
    except Exception as exc:
        raise PackagingError() from exc


def _path_parts(path: Path) -> tuple[str, ...]:
    return tuple(part.casefold() for part in path.parts)


def _contains(left: Path, right: Path) -> bool:
    left_parts = _path_parts(left)
    right_parts = _path_parts(right)
    return len(left_parts) <= len(right_parts) and right_parts[:len(left_parts)] == left_parts


def validate_discovery_layout(
    manifest: dict[str, Any],
    *,
    scan_root: Path,
    scan_roots: list[Path],
    discovered_skills: list[Path],
    payload_root: Path,
    router_skill: Path | None = None,
    project_root: Path | None = None,
) -> dict[str, Any]:
    manifest = _validate_manifest(manifest)
    if manifest["platform"] != "zcode":
        raise PackagingError()
    scan_root = _validate_absolute_path(scan_root)
    payload_root = _validate_absolute_path(payload_root)
    scan_roots = [_validate_absolute_path(path) for path in scan_roots]
    discovered_skills = [_validate_absolute_path(path) for path in discovered_skills]
    if not scan_roots or scan_root not in scan_roots:
        raise PackagingError()
    if any(_contains(payload_root, root) or _contains(root, payload_root) for root in scan_roots):
        raise PackagingError()
    if len(discovered_skills) != 1 or discovered_skills[0].name != "SKILL.md":
        raise PackagingError()

    if manifest["variant"] == "generic":
        if router_skill is None:
            raise PackagingError()
        router_skill = _validate_absolute_path(router_skill)
        if (router_skill != discovered_skills[0] or router_skill.parent.parent != scan_root
                or router_skill.parent == payload_root):
            raise PackagingError()
    else:
        if router_skill is not None or project_root is None:
            raise PackagingError()
        project_root = _validate_absolute_path(project_root)
        if (not _contains(project_root, scan_root)
                or discovered_skills[0].parent.parent != scan_root):
            raise PackagingError()

    return {
        "schema": 1,
        "platform": "zcode",
        "variant": manifest["variant"],
        "discoverable_skill_count": 1,
        "payload_outside_scan_roots": True,
        "deployment_allowed": False,
    }
