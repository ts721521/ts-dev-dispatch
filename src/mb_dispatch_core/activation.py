"""Read-only activation and journaled ZCode pointer switching."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import secrets
import stat
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, NoReturn, Self

from mb_dispatch_core.identity import (
    CapabilityError,
    CapabilityMatrix,
    ConsumerNamespace,
)

ERROR = "activation failed"
PLATFORM = "zcode"
POINTER_SCHEMA = 1
JOURNAL_SCHEMA = 1
MAX_FILE_BYTES = 64 * 1024
TERMINAL_STATES = frozenset({"COMMITTED", "ABORTED"})
JOURNAL_STATES = frozenset(
    {"PREPARED", "TEMP_DURABLE", "REPLACE_STARTED", *TERMINAL_STATES}
)
HEX64_RE = re.compile(r"[0-9a-f]{64}\Z")
RELEASE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
REPARSE_POINT = 0x400
WINDOWS_RESERVED = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{number}" for number in range(1, 10)),
    *(f"lpt{number}" for number in range(1, 10)),
}


class ActivationError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(ERROR)


def _fail() -> NoReturn:
    raise ActivationError() from None


def _canonical(value: object) -> bytes:
    try:
        return (
            json.dumps(
                value, ensure_ascii=True, sort_keys=True, separators=(",", ":")
            ).encode("ascii")
            + b"\n"
        )
    except (TypeError, ValueError, UnicodeEncodeError, RecursionError):
        _fail()


def raw_sha256(raw: bytes) -> str:
    if not isinstance(raw, bytes):
        _fail()
    return hashlib.sha256(raw).hexdigest()


def _safe_namespace(namespace: ConsumerNamespace) -> ConsumerNamespace:
    if (
        not isinstance(namespace, ConsumerNamespace)
        or namespace.platform != PLATFORM
        or namespace.consumer != "pointer"
    ):
        _fail()
    return namespace


def _validate_root(root: str | os.PathLike[str]) -> Path:
    try:
        path = Path(root)
        raw = str(path)
        if not path.is_absolute() or ".." in path.parts or os.path.normpath(raw) != raw:
            _fail()
        current = Path(path.anchor)
        for component in path.parts[1:]:
            current /= component
            info = current.lstat()
            if (
                stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & REPARSE_POINT
            ):
                _fail()
        if not stat.S_ISDIR(path.lstat().st_mode):
            _fail()
        return path
    except (OSError, TypeError, ValueError):
        _fail()


@dataclass(frozen=True, slots=True)
class ActivationLayout:
    namespace: ConsumerNamespace
    root: Path
    site_root: Path
    pointer_directory: Path
    pointer: Path
    journal: Path
    lock: Path
    releases: Path

    @classmethod
    def from_root(
        cls, root: str | os.PathLike[str], namespace: ConsumerNamespace
    ) -> ActivationLayout:
        namespace = _safe_namespace(namespace)
        root_path = _validate_root(root)
        site_root = (
            root_path
            / f"platform={PLATFORM}"
            / f"schema={namespace.schema}"
            / f"site={namespace.site_key}"
        )
        pointer_directory = site_root / "pointer"
        releases = site_root / "releases"
        for directory in (site_root, pointer_directory, releases):
            _validate_root(directory)
        return cls(
            namespace=namespace,
            root=root_path,
            site_root=site_root,
            pointer_directory=pointer_directory,
            pointer=pointer_directory / "current.json",
            journal=pointer_directory / "journal.json",
            lock=pointer_directory / "site.lock",
            releases=releases,
        )


@dataclass(frozen=True, slots=True)
class PointerRecord:
    revision: int
    release_id: str
    tree_sha256: str
    namespace_key: str
    platform: str = PLATFORM
    schema: int = POINTER_SCHEMA

    def __post_init__(self) -> None:
        if (
            type(self.revision) is not int
            or self.revision < 0
            or not isinstance(self.release_id, str)
            or RELEASE_RE.fullmatch(self.release_id) is None
            or self.release_id[-1] in {".", " "}
            or self.release_id.split(".", 1)[0].casefold() in WINDOWS_RESERVED
            or not isinstance(self.tree_sha256, str)
            or HEX64_RE.fullmatch(self.tree_sha256) is None
            or not isinstance(self.namespace_key, str)
            or self.platform != PLATFORM
            or self.schema != POINTER_SCHEMA
        ):
            _fail()

    def encoded(self) -> bytes:
        return _canonical(
            {
                "namespace_key": self.namespace_key,
                "platform": self.platform,
                "release_id": self.release_id,
                "revision": self.revision,
                "schema": self.schema,
                "tree_sha256": self.tree_sha256,
            }
        )


class ActivationBinding:
    def __init__(
        self,
        pointer: PointerRecord,
        release_directory: Path,
        pointer_raw_sha256: str,
        release_marker_sha256: str,
        directory_handle: Any,
    ) -> None:
        self.pointer = pointer
        self.release_directory = release_directory
        self.pointer_raw_sha256 = pointer_raw_sha256
        self.release_marker_sha256 = release_marker_sha256
        self.release_directory_identity = directory_handle.identity
        self._directory_handle = directory_handle

    def __enter__(self) -> Self:
        if self._directory_handle is None:
            _fail()
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        del exc_type, exc, traceback
        self.close()

    def close(self) -> None:
        if self._directory_handle is not None:
            try:
                self._directory_handle.close()
            except Exception as exc:
                self._directory_handle = None
                raise ActivationError() from exc
            self._directory_handle = None

    def read_relative(self, relative: str) -> bytes:
        if self._directory_handle is None:
            _fail()
        parts = _relative_parts(relative)
        try:
            return self._directory_handle.read_relative(parts, MAX_FILE_BYTES)
        except (OSError, RuntimeError, ValueError):
            _fail()

    def __del__(self) -> None:
        handle = getattr(self, "_directory_handle", None)
        if handle is not None:
            try:
                handle.close()
            except (OSError, RuntimeError, ValueError):
                return


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            _fail()
        result[key] = value
    return result


def _relative_parts(relative: str) -> tuple[str, ...]:
    if (
        not isinstance(relative, str)
        or not relative
        or relative.startswith("/")
        or "\\" in relative
    ):
        _fail()
    parts = tuple(relative.split("/"))
    if any(
        part in {"", ".", ".."}
        or RELEASE_RE.fullmatch(part) is None
        or part[-1] in {".", " "}
        or part.split(".", 1)[0].casefold() in WINDOWS_RESERVED
        for part in parts
    ):
        _fail()
    return parts


def _parse_pointer(raw: bytes, namespace: ConsumerNamespace) -> PointerRecord:
    try:
        value = json.loads(raw.decode("ascii"), object_pairs_hook=_pairs)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ActivationError):
        _fail()
    if not isinstance(value, dict) or set(value) != {
        "schema",
        "platform",
        "namespace_key",
        "revision",
        "release_id",
        "tree_sha256",
    }:
        _fail()
    try:
        record = PointerRecord(**value)
    except (TypeError, ActivationError):
        _fail()
    if record.namespace_key != namespace.key or raw != record.encoded():
        _fail()
    return record


def _read_once(path: Path) -> bytes:
    try:
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or stat.S_ISLNK(before.st_mode):
            _fail()
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                _fail()
            raw = stream.read(MAX_FILE_BYTES + 1)
        if len(raw) > MAX_FILE_BYTES:
            _fail()
        return raw
    except (OSError, ActivationError):
        _fail()


def _release_marker(record: PointerRecord) -> bytes:
    return _canonical(
        {
            "namespace_key": record.namespace_key,
            "platform": record.platform,
            "release_id": record.release_id,
            "schema": 1,
            "tree_sha256": record.tree_sha256,
        }
    )


def read_activation(layout: ActivationLayout) -> ActivationBinding:
    if not isinstance(layout, ActivationLayout):
        _fail()
    raw = _read_once(layout.pointer)
    record = _parse_pointer(raw, layout.namespace)
    release = layout.releases / record.release_id
    _validate_root(release)
    adapter = _adapter("windows" if os.name == "nt" else "macos")
    try:
        handle = adapter.hold_directory(release)
        marker = handle.read_relative(("RELEASE.json",), MAX_FILE_BYTES)
        if marker != _release_marker(record):
            handle.close()
            _fail()
        return ActivationBinding(
            record, release, raw_sha256(raw), raw_sha256(marker), handle
        )
    except (OSError, RuntimeError, ValueError):
        _fail()


def _adapter(operating_system: str) -> Any:
    if operating_system == "windows":
        from mb_dispatch_core import _activation_windows as adapter
    elif operating_system == "macos":
        from mb_dispatch_core import _activation_macos as adapter
    else:
        _fail()
    if (operating_system == "windows") != (os.name == "nt"):
        _fail()
    if operating_system == "macos" and sys.platform != "darwin":
        _fail()
    return adapter


def _require_matrix(
    matrix: CapabilityMatrix,
    *,
    now: datetime | None,
    max_age: timedelta,
) -> Any:
    if not isinstance(matrix, CapabilityMatrix) or matrix.platform != PLATFORM:
        _fail()
    try:
        matrix.require_verified(now=now, max_age=max_age)
        return _adapter(matrix.operating_system)
    except (CapabilityError, ActivationError):
        _fail()


def _write_temp(directory: Path, prefix: str, raw: bytes) -> Path:
    path = directory / f".{prefix}.{secrets.token_hex(16)}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        return path
    except OSError:
        _fail()


def _write_bound_temp(adapter: Any, path: Path, raw: bytes) -> list[int]:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode):
                _fail()
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        visible = path.lstat()
        confirmed, identity = adapter.read_bound_file(path, MAX_FILE_BYTES)
        if (
            not stat.S_ISREG(visible.st_mode)
            or stat.S_ISLNK(visible.st_mode)
            or visible.st_size != len(raw)
            or confirmed != raw
        ):
            _fail()
        return list(identity)
    except (OSError, RuntimeError, ActivationError):
        _fail()


def _bound_temp_path(layout: ActivationLayout, journal: dict[str, Any]) -> Path:
    basename = journal["temp"]["basename"]
    if not isinstance(basename, str) or RELEASE_RE.fullmatch(basename) is None:
        _fail()
    return layout.pointer_directory / basename


def _verify_bound_temp(
    adapter: Any, layout: ActivationLayout, journal: dict[str, Any], guard: Any
) -> Path:
    identity = journal["temp"]["identity"]
    if identity is None:
        _fail()
    path = _bound_temp_path(layout, journal)
    guard.validate()
    try:
        before = path.lstat()
        raw, opened_identity = adapter.read_bound_file(path, MAX_FILE_BYTES)
        after = path.lstat()
    except (OSError, ActivationError):
        _fail()
    expected_identity = tuple(identity)
    if (
        not stat.S_ISREG(before.st_mode)
        or stat.S_ISLNK(before.st_mode)
        or opened_identity != expected_identity
        or (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino)
        or len(raw) != journal["temp"]["length"]
        or not hmac.compare_digest(raw_sha256(raw), journal["temp"]["raw_sha256"])
    ):
        _fail()
    guard.validate()
    return path


def _cleanup_bound_temp(
    adapter: Any, layout: ActivationLayout, journal: dict[str, Any], guard: Any
) -> None:
    if journal["temp"]["identity"] is None:
        return
    try:
        path = _verify_bound_temp(adapter, layout, journal, guard)
        adapter.delete_bound_file(path, tuple(journal["temp"]["identity"]))
        guard.validate()
    except (OSError, RuntimeError, ValueError):
        return


def _replace_file(
    adapter: Any,
    path: Path,
    raw: bytes,
    attempts: int,
    delay: float,
    guard: Any,
) -> None:
    guard.validate()
    temporary = _write_temp(path.parent, path.name, raw)
    try:
        guard.validate()
        adapter.replace_with_retry(temporary, path, attempts=attempts, delay=delay)
        guard.validate()
        adapter.fsync_directory(path.parent)
    except (OSError, RuntimeError, ValueError):
        _fail()


def _event_hash(event: dict[str, Any]) -> str:
    return raw_sha256(
        _canonical({key: value for key, value in event.items() if key != "eventhash"})
    )


def _append_stage(journal: dict[str, Any], state: str) -> None:
    history = journal["history"]
    previous_state = history[-1]["state"] if history else None
    allowed = {
        None: {"PREPARED"},
        "PREPARED": {"TEMP_DURABLE", "ABORTED"},
        "TEMP_DURABLE": {"REPLACE_STARTED", "ABORTED"},
        "REPLACE_STARTED": {"COMMITTED", "ABORTED"},
        "COMMITTED": set(),
        "ABORTED": set(),
    }
    if state not in allowed[previous_state]:
        _fail()
    event = {
        "operation_id": journal["operation_id"],
        "namespace_key": journal["namespace_key"],
        "prevhash": history[-1]["eventhash"] if history else "0" * 64,
        "seq": len(history) + 1,
        "state": state,
    }
    event["eventhash"] = _event_hash(event)
    history.append(event)


def _new_journal(
    *,
    namespace_key: str,
    operation_id: str,
    expected_revision: int,
    expected_raw_sha256: str,
    new_revision: int,
    new_raw_sha256: str,
    temp_basename: str,
    temp_length: int,
    temp_raw_sha256: str,
) -> dict[str, Any]:
    journal = {
        "expected_raw_sha256": expected_raw_sha256,
        "expected_revision": expected_revision,
        "history": [],
        "namespace_key": namespace_key,
        "new_raw_sha256": new_raw_sha256,
        "new_revision": new_revision,
        "operation_id": operation_id,
        "platform": PLATFORM,
        "schema": JOURNAL_SCHEMA,
        "temp": {
            "basename": temp_basename,
            "identity": None,
            "length": temp_length,
            "raw_sha256": temp_raw_sha256,
        },
    }
    _append_stage(journal, "PREPARED")
    return journal


def _journal_bytes(journal: dict[str, Any]) -> bytes:
    return _canonical(journal)


def _parse_journal(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(raw.decode("ascii"), object_pairs_hook=_pairs)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError, ActivationError):
        _fail()
    required = {
        "schema",
        "platform",
        "namespace_key",
        "operation_id",
        "history",
        "temp",
        "expected_revision",
        "expected_raw_sha256",
        "new_revision",
        "new_raw_sha256",
    }
    if (
        not isinstance(value, dict)
        or set(value) != required
        or value.get("schema") != JOURNAL_SCHEMA
        or value.get("platform") != PLATFORM
        or not isinstance(value.get("namespace_key"), str)
        or not isinstance(value.get("operation_id"), str)
        or RELEASE_RE.fullmatch(value["operation_id"]) is None
        or type(value.get("expected_revision")) is not int
        or type(value.get("new_revision")) is not int
        or value["expected_revision"] < 0
        or value["new_revision"] != value["expected_revision"] + 1
        or not isinstance(value.get("expected_raw_sha256"), str)
        or HEX64_RE.fullmatch(value["expected_raw_sha256"]) is None
        or not isinstance(value.get("new_raw_sha256"), str)
        or HEX64_RE.fullmatch(value["new_raw_sha256"]) is None
        or not isinstance(value.get("temp"), dict)
        or set(value["temp"]) != {"basename", "identity", "length", "raw_sha256"}
        or not isinstance(value["temp"]["basename"], str)
        or RELEASE_RE.fullmatch(value["temp"]["basename"]) is None
        or type(value["temp"]["length"]) is not int
        or value["temp"]["length"] < 0
        or not isinstance(value["temp"]["raw_sha256"], str)
        or HEX64_RE.fullmatch(value["temp"]["raw_sha256"]) is None
        or (
            value["temp"]["identity"] is not None
            and (
                not isinstance(value["temp"]["identity"], list)
                or len(value["temp"]["identity"]) != 2
                or any(
                    type(item) is not int or item < 0
                    for item in value["temp"]["identity"]
                )
            )
        )
        or not isinstance(value.get("history"), list)
        or not value["history"]
    ):
        _fail()
    previous_hash = "0" * 64
    previous_state = None
    allowed = {
        None: {"PREPARED"},
        "PREPARED": {"TEMP_DURABLE", "ABORTED"},
        "TEMP_DURABLE": {"REPLACE_STARTED", "ABORTED"},
        "REPLACE_STARTED": {"COMMITTED", "ABORTED"},
        "COMMITTED": set(),
        "ABORTED": set(),
    }
    for index, event in enumerate(value["history"], 1):
        if (
            not isinstance(event, dict)
            or set(event)
            != {
                "seq",
                "state",
                "prevhash",
                "eventhash",
                "operation_id",
                "namespace_key",
            }
            or event["seq"] != index
            or event["state"] not in allowed[previous_state]
            or event["prevhash"] != previous_hash
            or event["operation_id"] != value["operation_id"]
            or event["namespace_key"] != value["namespace_key"]
            or not isinstance(event["eventhash"], str)
            or not hmac.compare_digest(event["eventhash"], _event_hash(event))
        ):
            _fail()
        previous_state = event["state"]
        previous_hash = event["eventhash"]
    if (
        previous_state in {"TEMP_DURABLE", "REPLACE_STARTED", "COMMITTED"}
        and value["temp"]["identity"] is None
    ):
        _fail()
    if raw != _journal_bytes(value):
        _fail()
    return value


def _write_journal(
    adapter: Any,
    layout: ActivationLayout,
    journal: dict[str, Any],
    attempts: int,
    delay: float,
    guard: Any,
) -> None:
    raw = _journal_bytes(journal)
    _replace_file(adapter, layout.journal, raw, attempts, delay, guard)


def switch_pointer(
    layout: ActivationLayout,
    matrix: CapabilityMatrix,
    new_record: PointerRecord,
    *,
    expected_revision: int,
    expected_raw_sha256: str,
    now: datetime | None = None,
    max_age: timedelta = timedelta(days=30),
    attempts: int = 4,
    delay: float = 0.01,
    _crash_at: str | None = None,
) -> ActivationBinding:
    if not isinstance(layout, ActivationLayout) or not isinstance(
        new_record, PointerRecord
    ):
        _fail()
    if (
        type(attempts) is not int
        or attempts < 1
        or type(delay) not in {int, float}
        or not math.isfinite(delay)
        or delay < 0
    ):
        _fail()
    adapter = _require_matrix(matrix, now=now, max_age=max_age)
    if (
        new_record.namespace_key != layout.namespace.key
        or type(expected_revision) is not int
        or expected_revision < 0
        or not isinstance(expected_raw_sha256, str)
        or HEX64_RE.fullmatch(expected_raw_sha256) is None
        or new_record.revision != expected_revision + 1
    ):
        _fail()
    new_release = layout.releases / new_record.release_id
    _validate_root(new_release)
    if _read_once(new_release / "RELEASE.json") != _release_marker(new_record):
        _fail()
    new_raw = new_record.encoded()
    try:
        with adapter.SiteLock(layout.lock) as site_lock:
            phase = "NONE"
            journal: dict[str, Any] = {}
            try:
                site_lock.validate()
                old_raw = _read_once(layout.pointer)
                old_record = _parse_pointer(old_raw, layout.namespace)
                if old_record.revision != expected_revision or not hmac.compare_digest(
                    raw_sha256(old_raw), expected_raw_sha256
                ):
                    _fail()
                if layout.journal.exists():
                    previous = _parse_journal(_read_once(layout.journal))
                    if previous["history"][-1]["state"] not in TERMINAL_STATES:
                        _fail()
                operation_id = secrets.token_hex(16)
                temp_basename = f"current-{operation_id}.tmp"
                journal = _new_journal(
                    namespace_key=layout.namespace.key,
                    operation_id=operation_id,
                    expected_revision=expected_revision,
                    expected_raw_sha256=expected_raw_sha256,
                    new_revision=new_record.revision,
                    new_raw_sha256=raw_sha256(new_raw),
                    temp_basename=temp_basename,
                    temp_length=len(new_raw),
                    temp_raw_sha256=raw_sha256(new_raw),
                )
                _write_journal(adapter, layout, journal, attempts, delay, site_lock)
                phase = "PREPARED"
                if _crash_at == "PREPARED":
                    os._exit(91)
                site_lock.validate()
                pointer_temp = layout.pointer_directory / temp_basename
                journal["temp"]["identity"] = _write_bound_temp(
                    adapter, pointer_temp, new_raw
                )
                site_lock.validate()
                _write_journal(adapter, layout, journal, attempts, delay, site_lock)
                _append_stage(journal, "TEMP_DURABLE")
                _write_journal(adapter, layout, journal, attempts, delay, site_lock)
                phase = "TEMP_DURABLE"
                if _crash_at == "TEMP_DURABLE":
                    os._exit(91)
                _append_stage(journal, "REPLACE_STARTED")
                _write_journal(adapter, layout, journal, attempts, delay, site_lock)
                phase = "REPLACE_STARTED"
                if _crash_at == "REPLACE_STARTED":
                    os._exit(91)
                site_lock.validate()
                pointer_temp = _verify_bound_temp(adapter, layout, journal, site_lock)
                adapter.replace_with_retry(
                    pointer_temp, layout.pointer, attempts=attempts, delay=delay
                )
                site_lock.validate()
                adapter.fsync_directory(layout.pointer_directory)
                installed_raw = _read_once(layout.pointer)
                installed = _parse_pointer(installed_raw, layout.namespace)
                if installed.revision != new_record.revision or not hmac.compare_digest(
                    raw_sha256(installed_raw), journal["new_raw_sha256"]
                ):
                    _fail()
                if _crash_at == "after-replace":
                    os._exit(91)
                _append_stage(journal, "COMMITTED")
                _write_journal(adapter, layout, journal, attempts, delay, site_lock)
                if _crash_at == "COMMITTED":
                    os._exit(91)
            except (OSError, RuntimeError, ValueError):
                if phase in {"PREPARED", "TEMP_DURABLE"}:
                    try:
                        _append_stage(journal, "ABORTED")
                        _write_journal(
                            adapter, layout, journal, attempts, delay, site_lock
                        )
                        _cleanup_bound_temp(adapter, layout, journal, site_lock)
                    except (OSError, RuntimeError, ValueError):
                        phase = "ABORT_FAILED"
                _fail()
    except (OSError, RuntimeError, ValueError):
        _fail()
    return read_activation(layout)


def recover_pointer(
    layout: ActivationLayout,
    matrix: CapabilityMatrix,
    *,
    now: datetime | None = None,
    max_age: timedelta = timedelta(days=30),
    attempts: int = 4,
    delay: float = 0.01,
) -> str:
    if not isinstance(layout, ActivationLayout):
        _fail()
    if (
        type(attempts) is not int
        or attempts < 1
        or type(delay) not in {int, float}
        or not math.isfinite(delay)
        or delay < 0
    ):
        _fail()
    adapter = _require_matrix(matrix, now=now, max_age=max_age)
    try:
        with adapter.SiteLock(layout.lock) as site_lock:
            site_lock.validate()
            journal = _parse_journal(_read_once(layout.journal))
            if journal["namespace_key"] != layout.namespace.key:
                _fail()
            state = journal["history"][-1]["state"]
            pointer_raw = _read_once(layout.pointer)
            pointer = _parse_pointer(pointer_raw, layout.namespace)
            pointer_hash = raw_sha256(pointer_raw)
            is_old = pointer.revision == journal[
                "expected_revision"
            ] and hmac.compare_digest(pointer_hash, journal["expected_raw_sha256"])
            is_new = pointer.revision == journal[
                "new_revision"
            ] and hmac.compare_digest(pointer_hash, journal["new_raw_sha256"])
            if state in {"PREPARED", "TEMP_DURABLE", "ABORTED"}:
                if not is_old:
                    _fail()
                outcome = "ABORTED"
            elif state == "COMMITTED":
                if not is_new:
                    _fail()
                outcome = "COMMITTED"
            elif state == "REPLACE_STARTED":
                if is_old:
                    outcome = "ABORTED"
                elif is_new:
                    outcome = "COMMITTED"
                else:
                    _fail()
            else:
                _fail()
            if state not in TERMINAL_STATES:
                _append_stage(journal, outcome)
                _write_journal(adapter, layout, journal, attempts, delay, site_lock)
            if outcome == "ABORTED":
                _cleanup_bound_temp(adapter, layout, journal, site_lock)
            return outcome
    except (OSError, RuntimeError, ValueError):
        _fail()
