"""Unified, site-namespaced SQLite state for the ZCode candidate."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import sqlite3
import stat
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, NoReturn, Self

from mb_dispatch_core.identity import ConsumerNamespace

STATE_ERROR = "state operation failed"
PLATFORM = "zcode"
SCHEMA_USER_VERSION = 1
WRITER_VERSION = 1
WRITER_MIN_VERSION = 1
WRITER_MAX_VERSION = 1
VALUE_VERSION = 1
IMPORT_SCHEMA = "mb-dispatch-legacy-v1"
MAX_IMPORT_BYTES = 4 * 1024 * 1024
MAX_JSON_DEPTH = 64
MAX_SAFE_INTEGER = (1 << 53) - 1
PROOF_MAX_AGE = timedelta(minutes=10)
APP_TABLES = (
    "metadata",
    "writer_compat",
    "ledger",
    "events",
    "import_markers",
)
LEDGER_DOMAINS = (
    "runs",
    "quota",
    "cursor",
    "mode",
    "metrics",
    "breaker",
    "heartbeat",
    "plan",
)

_KEY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}\Z")
_BACKUP_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.sqlite3\Z")
_HEX64_RE = re.compile(r"[0-9a-f]{64}\Z")
_UTC_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)\Z"
)

SCHEMA_SQL = """
CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT;
CREATE TABLE writer_compat(schema_version INTEGER PRIMARY KEY, min_writer_version INTEGER NOT NULL, max_writer_version INTEGER NOT NULL) STRICT;
CREATE TABLE ledger(domain TEXT NOT NULL, item_key TEXT NOT NULL, value_json TEXT NOT NULL, value_version INTEGER NOT NULL, revision INTEGER NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(domain,item_key)) STRICT;
CREATE TABLE events(id INTEGER PRIMARY KEY AUTOINCREMENT, domain TEXT NOT NULL, item_key TEXT NOT NULL, event_type TEXT NOT NULL, payload_json TEXT NOT NULL, payload_version INTEGER NOT NULL, created_at TEXT NOT NULL) STRICT;
CREATE TABLE import_markers(source_hash TEXT PRIMARY KEY, imported_at TEXT NOT NULL) STRICT;
"""


class StateError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(STATE_ERROR)


def _fail() -> NoReturn:
    raise StateError() from None


def _safe_namespace(namespace: ConsumerNamespace) -> ConsumerNamespace:
    if (
        not isinstance(namespace, ConsumerNamespace)
        or namespace.consumer != "state"
        or namespace.platform != PLATFORM
    ):
        _fail()
    return namespace


def database_path(
    base_directory: str | os.PathLike[str], namespace: ConsumerNamespace
) -> Path:
    namespace = _safe_namespace(namespace)
    try:
        base = _validate_base(base_directory)
        target = (
            base
            / f"platform={PLATFORM}"
            / namespace.schema
            / namespace.site_key
            / "state.sqlite3"
        )
        target.relative_to(base)
    except (OSError, TypeError, ValueError):
        _fail()
    return target


def _is_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    attributes = getattr(info, "st_file_attributes", 0)
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return stat.S_ISLNK(info.st_mode) or bool(attributes & reparse)


def _file_identity(info: os.stat_result) -> tuple[int, int, int]:
    return info.st_dev, info.st_ino, info.st_mode


def _validate_base(base_directory: str | os.PathLike[str]) -> Path:
    try:
        raw = Path(base_directory)
        if not raw.is_absolute() or ".." in raw.parts:
            _fail()
        cursor = Path(raw.anchor)
        for part in raw.parts[1:]:
            cursor /= part
            info = cursor.lstat()
            if _is_link(cursor) or not stat.S_ISDIR(info.st_mode):
                _fail()
        base = raw.resolve(strict=True)
        info = base.lstat()
        getuid = getattr(os, "getuid", None)
        if (
            not stat.S_ISDIR(info.st_mode)
            or not os.access(base, os.W_OK)
            or (getuid is not None and info.st_uid != getuid())
        ):
            _fail()
        return base
    except (OSError, TypeError, ValueError):
        _fail()


def _namespace_directories(
    base: Path, namespace: ConsumerNamespace
) -> tuple[Path, ...]:
    return (
        base / f"platform={PLATFORM}",
        base / f"platform={PLATFORM}" / namespace.schema,
        base / f"platform={PLATFORM}" / namespace.schema / namespace.site_key,
    )


def _ensure_namespace_directories(base: Path, namespace: ConsumerNamespace) -> None:
    for directory in _namespace_directories(base, namespace):
        try:
            directory.mkdir(exist_ok=True)
            info = directory.lstat()
        except OSError:
            _fail()
        if _is_link(directory) or not stat.S_ISDIR(info.st_mode):
            _fail()


@dataclass(frozen=True, slots=True)
class _DatabasePathGuard:
    base: Path
    base_identity: tuple[int, int, int]
    path: Path
    namespace: ConsumerNamespace
    directory_identities: tuple[tuple[int, int, int], ...]
    file_identity: tuple[int, int, int]
    resolved_path: Path

    def verify(self) -> None:
        try:
            current_base = _validate_base(self.base)
            directories = _namespace_directories(self.base, self.namespace)
            current_directories = tuple(
                _file_identity(directory.lstat()) for directory in directories
            )
            info = self.path.lstat()
            current_resolved = self.path.resolve(strict=True)
            current_resolved.relative_to(self.base)
        except (OSError, ValueError):
            _fail()
        if (
            current_base != self.base
            or _file_identity(self.base.lstat()) != self.base_identity
            or any(_is_link(directory) for directory in directories)
            or _is_link(self.path)
            or current_directories != self.directory_identities
            or _file_identity(info) != self.file_identity
            or current_resolved != self.resolved_path
            or not stat.S_ISREG(info.st_mode)
        ):
            _fail()


def _guard_database(base: Path, namespace: ConsumerNamespace) -> _DatabasePathGuard:
    path = database_path(base, namespace)
    directories = _namespace_directories(base, namespace)
    try:
        identities = []
        for directory in directories:
            info = directory.lstat()
            if _is_link(directory) or not stat.S_ISDIR(info.st_mode):
                _fail()
            identities.append(_file_identity(info))
        info = path.lstat()
        resolved = path.resolve(strict=True)
        resolved.relative_to(base)
    except (OSError, ValueError):
        _fail()
    if _is_link(path) or not stat.S_ISREG(info.st_mode):
        _fail()
    return _DatabasePathGuard(
        base,
        _file_identity(base.lstat()),
        path,
        namespace,
        tuple(identities),
        _file_identity(info),
        resolved,
    )


def _validate_string(value: str) -> None:
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        _fail()


def _strict_value(
    value: object, *, depth: int = 0, active: set[int] | None = None
) -> object:
    if active is None:
        active = set()
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        _validate_string(value)
        return value
    if isinstance(value, int):
        if not -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER:
            _fail()
        return value
    if isinstance(value, (list, dict)):
        if depth >= MAX_JSON_DEPTH or id(value) in active:
            _fail()
        active.add(id(value))
    if isinstance(value, list):
        try:
            return [
                _strict_value(item, depth=depth + 1, active=active) for item in value
            ]
        finally:
            active.remove(id(value))
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            _fail()
        for key in value:
            _validate_string(key)
        try:
            return {
                key: _strict_value(item, depth=depth + 1, active=active)
                for key, item in value.items()
            }
        finally:
            active.remove(id(value))
    _fail()


def _encode(value: object) -> str:
    try:
        return json.dumps(
            _strict_value(value),
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (RecursionError, TypeError, ValueError):
        _fail()


def _decode(value: str) -> object:
    try:
        parsed = json.loads(
            value,
            object_pairs_hook=_object_pairs,
            parse_constant=lambda _value: _fail(),
        )
        return _strict_value(parsed)
    except (RecursionError, TypeError, ValueError, json.JSONDecodeError):
        _fail()


def _valid_key(value: object) -> str:
    if (
        not isinstance(value, str)
        or not _KEY_RE.fullmatch(value)
        or ".." in value.split("/")
    ):
        _fail()
    return value


def _valid_domain(value: object) -> str:
    if value not in LEDGER_DOMAINS:
        _fail()
    return value


def _utc(value: str) -> tuple[str, datetime]:
    if not isinstance(value, str) or not _UTC_RE.fullmatch(value):
        _fail()
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        _fail()
    return parsed.isoformat().replace("+00:00", "Z"), parsed


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True, slots=True)
class SourceObservation:
    relative_path: str
    source_hash: str
    stat_dev: int
    stat_ino: int
    size: int
    mtime_ns: int

    def __post_init__(self) -> None:
        if (
            not _safe_relative_posix(self.relative_path)
            or not isinstance(self.source_hash, str)
            or not _HEX64_RE.fullmatch(self.source_hash)
            or any(
                type(value) is not int or value < 0
                for value in (self.stat_dev, self.stat_ino, self.size, self.mtime_ns)
            )
        ):
            _fail()

    @property
    def observation_hash(self) -> str:
        return hashlib.sha256(
            _encode(
                {
                    "relative_path": self.relative_path,
                    "source_hash": self.source_hash,
                    # Filesystem identity values are opaque decimal identifiers.
                    # Encoding them as strings keeps the evidence envelope inside
                    # the I-JSON safe-integer contract on every platform.
                    "stat_dev": str(self.stat_dev),
                    "stat_ino": str(self.stat_ino),
                    "size": str(self.size),
                    "mtime_ns": str(self.mtime_ns),
                }
            ).encode()
        ).hexdigest()


@dataclass(frozen=True, slots=True)
class DrainedWritersProof:
    site_key: str
    schema: str
    source_hash: str
    source_relative_path: str
    source_stat_dev: int
    source_stat_ino: int
    source_size: int
    source_mtime_ns: int
    observation_hash: str
    observed_writers: tuple[str, ...]
    observed_at: str
    platform: str = PLATFORM

    def __post_init__(self) -> None:
        if (
            self.platform != PLATFORM
            or not isinstance(self.site_key, str)
            or not _HEX64_RE.fullmatch(self.site_key)
            or not isinstance(self.schema, str)
            or not re.fullmatch(r"[a-z][a-z0-9._-]{0,63}", self.schema)
            or not isinstance(self.source_hash, str)
            or not _HEX64_RE.fullmatch(self.source_hash)
            or not _safe_relative_posix(self.source_relative_path)
            or any(
                type(value) is not int or value < 0
                for value in (
                    self.source_stat_dev,
                    self.source_stat_ino,
                    self.source_size,
                    self.source_mtime_ns,
                )
            )
            or not isinstance(self.observation_hash, str)
            or not _HEX64_RE.fullmatch(self.observation_hash)
            or not isinstance(self.observed_writers, tuple)
            or self.observed_writers
        ):
            _fail()
        normalized, _ = _utc(self.observed_at)
        object.__setattr__(self, "observed_at", normalized)
        if self.observation_hash != self._source_observation().observation_hash:
            _fail()

    def _source_observation(self) -> SourceObservation:
        return SourceObservation(
            self.source_relative_path,
            self.source_hash,
            self.source_stat_dev,
            self.source_stat_ino,
            self.source_size,
            self.source_mtime_ns,
        )

    @classmethod
    def from_observation(
        cls,
        namespace: ConsumerNamespace,
        observation: SourceObservation,
        *,
        observed_writers: tuple[str, ...],
        observed_at: str,
    ) -> DrainedWritersProof:
        _safe_namespace(namespace)
        if not isinstance(observation, SourceObservation):
            _fail()
        return cls(
            site_key=namespace.site_key,
            schema=namespace.schema,
            source_hash=observation.source_hash,
            source_relative_path=observation.relative_path,
            source_stat_dev=observation.stat_dev,
            source_stat_ino=observation.stat_ino,
            source_size=observation.size,
            source_mtime_ns=observation.mtime_ns,
            observation_hash=observation.observation_hash,
            observed_writers=observed_writers,
            observed_at=observed_at,
        )

    def validate(
        self,
        namespace: ConsumerNamespace,
        observation: SourceObservation,
        *,
        now: datetime,
    ) -> None:
        if not isinstance(now, datetime) or now.tzinfo is None:
            _fail()
        _, observed = _utc(self.observed_at)
        current = now.astimezone(timezone.utc)
        if (
            self.site_key != namespace.site_key
            or self.schema != namespace.schema
            or self._source_observation() != observation
            or self.observation_hash != observation.observation_hash
            or not current - PROOF_MAX_AGE <= observed <= current + timedelta(minutes=1)
        ):
            _fail()


def _safe_relative_posix(value: object) -> bool:
    if (
        not isinstance(value, str)
        or not value
        or "\\" in value
        or value.startswith("/")
    ):
        return False
    parts = value.split("/")
    return all(
        part not in {"", ".", ".."} and _KEY_RE.fullmatch(part) is not None
        for part in parts
    )


def _connect(path: Path, *, read_only: bool = False) -> sqlite3.Connection:
    try:
        if read_only:
            connection = sqlite3.connect(
                f"{path.as_uri()}?mode=ro", uri=True, timeout=0, isolation_level=None
            )
        else:
            connection = sqlite3.connect(path, timeout=0, isolation_level=None)
            if (
                connection.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower()
                != "wal"
            ):
                connection.close()
                _fail()
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=0")
        connection.row_factory = sqlite3.Row
        return connection
    except sqlite3.Error:
        _fail()


def _validate_options(
    writer_version: int,
    retry_attempts: int,
    retry_base_seconds: float,
    retry_max_seconds: float,
) -> None:
    if (
        not isinstance(writer_version, int)
        or isinstance(writer_version, bool)
        or not WRITER_MIN_VERSION <= writer_version <= WRITER_MAX_VERSION
        or not isinstance(retry_attempts, int)
        or isinstance(retry_attempts, bool)
        or retry_attempts < 1
        or not isinstance(retry_base_seconds, (int, float))
        or isinstance(retry_base_seconds, bool)
        or not isinstance(retry_max_seconds, (int, float))
        or isinstance(retry_max_seconds, bool)
        or not math.isfinite(retry_base_seconds)
        or not math.isfinite(retry_max_seconds)
        or retry_base_seconds < 0
        or retry_max_seconds < retry_base_seconds
    ):
        _fail()


def _metadata(connection: sqlite3.Connection) -> dict[str, str]:
    try:
        return {
            row[0]: row[1]
            for row in connection.execute("SELECT key, value FROM metadata")
        }
    except sqlite3.Error:
        _fail()


def _schema_fingerprint(connection: sqlite3.Connection) -> str:
    try:
        tables = {}
        expected_tables = set(APP_TABLES) | {"sqlite_schema", "sqlite_sequence"}
        table_rows = connection.execute("PRAGMA main.table_list").fetchall()
        actual_tables = {
            row[1] for row in table_rows if row[0] == "main" and row[2] == "table"
        }
        if actual_tables != expected_tables:
            _fail()
        for name in sorted(expected_tables):
            table_list_row = next(row for row in table_rows if row[1] == name)
            columns = [
                list(row) for row in connection.execute(f"PRAGMA table_xinfo('{name}')")
            ]
            indexes = []
            for index in connection.execute(f"PRAGMA index_list('{name}')"):
                indexes.append(
                    {
                        "row": list(index),
                        "columns": [
                            list(row)
                            for row in connection.execute(
                                f"PRAGMA index_xinfo('{index[1]}')"
                            )
                        ],
                    }
                )
            tables[name] = {
                "table_list": list(table_list_row),
                "sql": (
                    connection.execute(
                        "SELECT sql FROM sqlite_schema WHERE type='table' AND name=?",
                        (name,),
                    ).fetchone()[0]
                    if name in APP_TABLES
                    else None
                ),
                "columns": columns,
                "indexes": indexes,
            }
        triggers = [
            list(row)
            for row in connection.execute(
                "SELECT name,tbl_name,sql FROM sqlite_schema WHERE type='trigger' ORDER BY name"
            )
        ]
        return hashlib.sha256(
            _encode({"tables": tables, "triggers": triggers}).encode()
        ).hexdigest()
    except (StopIteration, sqlite3.Error):
        _fail()


_EXPECTED_SCHEMA_FINGERPRINT: str | None = None


def _expected_schema_fingerprint() -> str:
    global _EXPECTED_SCHEMA_FINGERPRINT
    if _EXPECTED_SCHEMA_FINGERPRINT is None:
        connection = None
        try:
            connection = sqlite3.connect(":memory:")
            connection.row_factory = sqlite3.Row
            connection.executescript(SCHEMA_SQL)
            _EXPECTED_SCHEMA_FINGERPRINT = _schema_fingerprint(connection)
        except sqlite3.Error:
            _fail()
        finally:
            if connection is not None:
                connection.close()
    return _EXPECTED_SCHEMA_FINGERPRINT


def _validate_database(
    connection: sqlite3.Connection,
    namespace: ConsumerNamespace,
    writer_version: int,
    *,
    expected_database_id: str | None = None,
) -> str:
    try:
        if connection.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
            _fail()
        if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            _fail()
        if (
            connection.execute("PRAGMA user_version").fetchone()[0]
            != SCHEMA_USER_VERSION
        ):
            _fail()
        meta = _metadata(connection)
        if set(meta) != {
            "platform",
            "site_key",
            "schema",
            "legacy_writers",
            "database_id",
            "schema_fingerprint",
        }:
            _fail()
        if (
            meta["platform"] != PLATFORM
            or meta["site_key"] != namespace.site_key
            or meta["schema"] != namespace.schema
            or meta["legacy_writers"] != "disabled"
            or not _HEX64_RE.fullmatch(meta["database_id"])
            or meta["schema_fingerprint"] != _expected_schema_fingerprint()
            or _schema_fingerprint(connection) != meta["schema_fingerprint"]
            or (
                expected_database_id is not None
                and meta["database_id"] != expected_database_id
            )
        ):
            _fail()
        rows = connection.execute(
            "SELECT schema_version, min_writer_version, max_writer_version FROM writer_compat"
        ).fetchall()
        if len(rows) != 1 or tuple(rows[0]) != (
            SCHEMA_USER_VERSION,
            WRITER_MIN_VERSION,
            WRITER_MAX_VERSION,
        ):
            _fail()
        if not WRITER_MIN_VERSION <= writer_version <= WRITER_MAX_VERSION:
            _fail()
        for row in connection.execute(
            "SELECT domain,item_key,value_json,value_version,revision,updated_at FROM ledger"
        ):
            _valid_domain(row[0])
            _valid_key(row[1])
            _decode(row[2])
            if type(row[3]) is not int or row[3] != VALUE_VERSION:
                _fail()
            if type(row[4]) is not int or row[4] < 1:
                _fail()
            _utc(row[5])
        for row in connection.execute(
            "SELECT id,domain,item_key,event_type,payload_json,payload_version,created_at FROM events"
        ):
            if type(row[0]) is not int or row[0] < 1:
                _fail()
            _valid_domain(row[1])
            _valid_key(row[2])
            _valid_key(row[3])
            _decode(row[4])
            if type(row[5]) is not int or row[5] != VALUE_VERSION:
                _fail()
            _utc(row[6])
        for row in connection.execute(
            "SELECT source_hash,imported_at FROM import_markers"
        ):
            if not _HEX64_RE.fullmatch(row[0]):
                _fail()
            _utc(row[1])
        return meta["database_id"]
    except (IndexError, sqlite3.Error, TypeError):
        _fail()


def _read_value(connection: sqlite3.Connection, domain: str, key: str) -> object | None:
    domain = _valid_domain(domain)
    key = _valid_key(key)
    try:
        row = connection.execute(
            "SELECT value_json, value_version FROM ledger WHERE domain=? AND item_key=?",
            (domain, key),
        ).fetchone()
    except sqlite3.Error:
        _fail()
    if row is None:
        return None
    if type(row[1]) is not int or row[1] != VALUE_VERSION:
        _fail()
    return _decode(row[0])


class StateTransaction:
    def __init__(self, owner: StateStore, token: object) -> None:
        self._owner = owner
        self._connection = owner._connection
        self._token = token
        self._active = True

    def _require_active(self) -> None:
        if (
            not self._active
            or self._owner._active_token is not self._token
            or self._connection is None
            or not self._connection.in_transaction
        ):
            _fail()
        self._owner._verify_identity()

    def _invalidate(self) -> None:
        self._active = False

    def get(self, domain: str, key: str) -> object | None:
        self._require_active()
        value = _read_value(self._connection, domain, key)
        self._owner._verify_identity()
        return value

    def put(
        self, domain: str, key: str, value: object, *, version: int = VALUE_VERSION
    ) -> int:
        self._require_active()
        domain = _valid_domain(domain)
        key = _valid_key(key)
        if type(version) is not int or version != VALUE_VERSION:
            _fail()
        encoded = _encode(value)
        try:
            self._connection.execute(
                """INSERT INTO ledger(domain,item_key,value_json,value_version,revision,updated_at)
                   VALUES(?,?,?,?,1,?)
                   ON CONFLICT(domain,item_key) DO UPDATE SET
                     value_json=excluded.value_json,
                     value_version=excluded.value_version,
                     revision=ledger.revision+1,
                     updated_at=excluded.updated_at""",
                (domain, key, encoded, version, _now()),
            )
            row = self._connection.execute(
                "SELECT revision FROM ledger WHERE domain=? AND item_key=?",
                (domain, key),
            ).fetchone()
            revision = int(row[0])
            self._owner._verify_identity()
            return revision
        except (sqlite3.Error, TypeError):
            _fail()

    def append(
        self,
        domain: str,
        key: str,
        event_type: str,
        payload: object,
        *,
        version: int = VALUE_VERSION,
    ) -> int:
        self._require_active()
        domain = _valid_domain(domain)
        key = _valid_key(key)
        event_type = _valid_key(event_type)
        if type(version) is not int or version != VALUE_VERSION:
            _fail()
        try:
            cursor = self._connection.execute(
                "INSERT INTO events(domain,item_key,event_type,payload_json,payload_version,created_at) VALUES(?,?,?,?,?,?)",
                (domain, key, event_type, _encode(payload), version, _now()),
            )
            event_id = int(cursor.lastrowid)
            self._owner._verify_identity()
            return event_id
        except (sqlite3.Error, TypeError):
            _fail()


class ReadSnapshot:
    """A read transaction that stays stale until closed."""

    def __init__(
        self,
        base: Path,
        namespace: ConsumerNamespace,
        writer_version: int,
        database_id: str,
    ) -> None:
        guard = _guard_database(base, namespace)
        self._guard = guard
        self._database_id = database_id
        self._connection = _connect(guard.path, read_only=True)
        try:
            _validate_database(
                self._connection,
                namespace,
                writer_version,
                expected_database_id=database_id,
            )
            guard.verify()
        except StateError:
            self._connection.close()
            raise
        try:
            self._connection.execute("BEGIN")
        except sqlite3.Error:
            self._connection.close()
            _fail()

    def get(self, domain: str, key: str) -> object | None:
        if self._connection is None:
            _fail()
        self._verify_identity()
        value = _read_value(self._connection, domain, key)
        self._verify_identity()
        return value

    def _verify_identity(self) -> None:
        if self._connection is None:
            _fail()
        self._guard.verify()
        try:
            row = self._connection.execute(
                "SELECT value FROM metadata WHERE key='database_id'"
            ).fetchone()
        except sqlite3.Error:
            _fail()
        if row is None or row[0] != self._database_id:
            _fail()
        self._guard.verify()

    def close(self) -> None:
        if self._connection is not None:
            try:
                self._connection.rollback()
            finally:
                self._connection.close()
                self._connection = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, _type: object, _value: object, _traceback: object) -> None:
        self.close()


class StateStore:
    def __init__(
        self,
        path: Path,
        base: Path,
        namespace: ConsumerNamespace,
        connection: sqlite3.Connection,
        database_id: str,
        guard: _DatabasePathGuard,
        *,
        writer_version: int,
        retry_attempts: int,
        retry_base_seconds: float,
        retry_max_seconds: float,
    ) -> None:
        self.path = path
        self.base = base
        self.namespace = namespace
        self._connection = connection
        self.database_id = database_id
        self._guard = guard
        self._active_token = None
        self.writer_version = writer_version
        self.retry_attempts = retry_attempts
        self.retry_base_seconds = retry_base_seconds
        self.retry_max_seconds = retry_max_seconds

    @classmethod
    def create(
        cls,
        base_directory: str | os.PathLike[str],
        namespace: ConsumerNamespace,
        *,
        writer_version: int = WRITER_VERSION,
        retry_attempts: int = 30,
        retry_base_seconds: float = 0.005,
        retry_max_seconds: float = 0.1,
    ) -> StateStore:
        _validate_options(
            writer_version, retry_attempts, retry_base_seconds, retry_max_seconds
        )
        base = _validate_base(base_directory)
        path = database_path(base, namespace)
        if path.exists() or _is_link(path):
            _fail()
        connection = None
        try:
            _ensure_namespace_directories(base, namespace)
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(path, flags, 0o600)
            os.close(descriptor)
            guard = _guard_database(base, namespace)
            connection = _connect(path)
            guard.verify()
            connection.executescript(
                f"BEGIN IMMEDIATE;{SCHEMA_SQL}PRAGMA user_version={SCHEMA_USER_VERSION};COMMIT;"
            )
            database_id = secrets.token_hex(32)
            schema_fingerprint = _schema_fingerprint(connection)
            if schema_fingerprint != _expected_schema_fingerprint():
                _fail()
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.executemany(
                    "INSERT INTO metadata(key,value) VALUES(?,?)",
                    (
                        ("platform", PLATFORM),
                        ("site_key", namespace.site_key),
                        ("schema", namespace.schema),
                        ("legacy_writers", "disabled"),
                        ("database_id", database_id),
                        ("schema_fingerprint", schema_fingerprint),
                    ),
                )
                connection.execute(
                    "INSERT INTO writer_compat VALUES(?,?,?)",
                    (SCHEMA_USER_VERSION, WRITER_MIN_VERSION, WRITER_MAX_VERSION),
                )
                connection.commit()
            except sqlite3.Error:
                connection.rollback()
                _fail()
            _validate_database(
                connection,
                namespace,
                writer_version,
                expected_database_id=database_id,
            )
            guard.verify()
            return cls._from_connection(
                path,
                base,
                namespace,
                connection,
                database_id,
                guard,
                writer_version,
                retry_attempts,
                retry_base_seconds,
                retry_max_seconds,
            )
        except (OSError, sqlite3.Error, TypeError, StateError):
            if connection is not None:
                connection.close()
            _fail()

    @classmethod
    def open(
        cls,
        base_directory: str | os.PathLike[str],
        namespace: ConsumerNamespace,
        *,
        writer_version: int = WRITER_VERSION,
        retry_attempts: int = 30,
        retry_base_seconds: float = 0.005,
        retry_max_seconds: float = 0.1,
    ) -> StateStore:
        _validate_options(
            writer_version, retry_attempts, retry_base_seconds, retry_max_seconds
        )
        base = _validate_base(base_directory)
        guard = _guard_database(base, namespace)
        preflight = _connect(guard.path, read_only=True)
        try:
            database_id = _validate_database(preflight, namespace, writer_version)
            guard.verify()
        finally:
            preflight.close()
        connection = _connect(guard.path)
        try:
            _validate_database(
                connection,
                namespace,
                writer_version,
                expected_database_id=database_id,
            )
            guard.verify()
        except StateError:
            connection.close()
            raise
        return cls._from_connection(
            guard.path,
            base,
            namespace,
            connection,
            database_id,
            guard,
            writer_version,
            retry_attempts,
            retry_base_seconds,
            retry_max_seconds,
        )

    @classmethod
    def _from_connection(
        cls,
        path: Path,
        base: Path,
        namespace: ConsumerNamespace,
        connection: sqlite3.Connection,
        database_id: str,
        guard: _DatabasePathGuard,
        writer_version: int,
        retry_attempts: int,
        retry_base_seconds: float,
        retry_max_seconds: float,
    ) -> StateStore:
        return cls(
            path,
            base,
            namespace,
            connection,
            database_id,
            guard,
            writer_version=writer_version,
            retry_attempts=retry_attempts,
            retry_base_seconds=float(retry_base_seconds),
            retry_max_seconds=float(retry_max_seconds),
        )

    def _begin_immediate(self) -> None:
        if self._connection is None or self._active_token is not None:
            _fail()
        self._verify_identity()
        for attempt in range(self.retry_attempts):
            try:
                self._connection.execute("BEGIN IMMEDIATE")
                return
            except sqlite3.OperationalError as error:
                message = str(error).lower()
                if "locked" not in message and "busy" not in message:
                    _fail()
                if attempt + 1 == self.retry_attempts:
                    _fail()
                delay = min(
                    self.retry_max_seconds,
                    self.retry_base_seconds * (2**attempt),
                )
                time.sleep(delay)
            except sqlite3.Error:
                _fail()

    def _verify_identity(self) -> None:
        if self._connection is None:
            _fail()
        self._guard.verify()
        try:
            row = self._connection.execute(
                "SELECT value FROM metadata WHERE key='database_id'"
            ).fetchone()
        except sqlite3.Error:
            _fail()
        if row is None or row[0] != self.database_id:
            _fail()
        self._guard.verify()

    @contextmanager
    def transaction(self) -> Iterator[StateTransaction]:
        self._begin_immediate()
        token = object()
        self._active_token = token
        transaction = StateTransaction(self, token)
        try:
            yield transaction
            self._verify_identity()
            transaction._invalidate()
            self._active_token = None
            try:
                self._connection.commit()
                self._verify_identity()
            except sqlite3.Error:
                _fail()
        except BaseException:  # noqa: BLE001 - every exit must release the transaction
            transaction._invalidate()
            self._active_token = None
            try:
                self._connection.rollback()
            finally:
                raise

    def get(self, domain: str, key: str) -> object | None:
        self._verify_identity()
        value = _read_value(self._connection, domain, key)
        self._verify_identity()
        return value

    def events(self, domain: str, key: str) -> list[dict[str, object]]:
        self._verify_identity()
        domain = _valid_domain(domain)
        key = _valid_key(key)
        try:
            rows = self._connection.execute(
                "SELECT id,event_type,payload_json,payload_version,created_at FROM events WHERE domain=? AND item_key=? ORDER BY id",
                (domain, key),
            ).fetchall()
        except sqlite3.Error:
            _fail()
        result = []
        for row in rows:
            if row[3] != VALUE_VERSION:
                _fail()
            result.append(
                {
                    "id": row[0],
                    "event_type": row[1],
                    "payload": _decode(row[2]),
                    "version": row[3],
                    "created_at": row[4],
                }
            )
        self._verify_identity()
        return result

    def snapshot(self) -> ReadSnapshot:
        self._verify_identity()
        snapshot = ReadSnapshot(
            self.base, self.namespace, self.writer_version, self.database_id
        )
        self._verify_identity()
        return snapshot

    def reject_legacy_writer_token(self, _token: object) -> NoReturn:
        _fail()

    def integrity_check(self) -> bool:
        self._verify_identity()
        _validate_database(
            self._connection,
            self.namespace,
            self.writer_version,
            expected_database_id=self.database_id,
        )
        self._verify_identity()
        return True

    def backup(
        self,
        destination: str | os.PathLike[str],
        *,
        destination_root: str | os.PathLike[str],
    ) -> Path:
        if self._connection is None or self._connection.in_transaction:
            _fail()
        self._verify_identity()
        temporary = None
        temporary_identity = None
        published_identity = None
        try:
            root = _validate_base(destination_root)
            root_identity = _file_identity(root.lstat())
            target = Path(destination)
            if (
                not target.is_absolute()
                or ".." in target.parts
                or target.parent != root
                or not _BACKUP_RE.fullmatch(target.name)
                or target.exists()
                or _is_link(target)
            ):
                _fail()
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=".mb-state-backup-", suffix=".tmp", dir=root
            )
            temporary = Path(temporary_name)
            temporary_identity = _file_identity(os.fstat(descriptor))
            os.close(descriptor)
            destination_connection = _connect(temporary)
            try:
                self._connection.backup(destination_connection)
                _validate_database(
                    destination_connection,
                    self.namespace,
                    self.writer_version,
                    expected_database_id=self.database_id,
                )
            finally:
                destination_connection.close()
            self._verify_identity()
            if (
                _validate_base(root) != root
                or _file_identity(root.lstat()) != root_identity
            ):
                _fail()
            with temporary.open("r+b") as file:
                os.fsync(file.fileno())
            os.link(temporary, target)
            published_identity = _file_identity(target.lstat())
            if published_identity != temporary_identity:
                _fail()
            try:
                temporary.unlink()
            except OSError:
                # The verified inode is already published exclusively. Cleanup
                # failure cannot turn that completed backup into a failed API
                # result that leaves a seemingly partial destination behind.
                pass
            else:
                temporary = None
            return target
        except (OSError, sqlite3.Error, TypeError, ValueError, StateError):
            _fail()
        finally:
            if temporary is not None:
                try:
                    if (
                        temporary.exists()
                        and not _is_link(temporary)
                        and _file_identity(temporary.lstat()) == temporary_identity
                    ):
                        temporary.unlink()
                except OSError:
                    pass

    def import_json(
        self,
        source: str | os.PathLike[str],
        proof: DrainedWritersProof,
        *,
        source_root: str | os.PathLike[str],
        now: datetime | None = None,
    ) -> None:
        if self._connection is None or not isinstance(proof, DrainedWritersProof):
            _fail()
        self._verify_identity()
        _validate_database(
            self._connection,
            self.namespace,
            self.writer_version,
            expected_database_id=self.database_id,
        )
        data, observation = _read_import(source, source_root=source_root)
        self._verify_identity()
        proof.validate(
            self.namespace,
            observation,
            now=now if now is not None else datetime.now(timezone.utc),
        )
        _validate_import(data, self.namespace)
        with self.transaction() as transaction:
            try:
                if any(
                    self._connection.execute(f"SELECT 1 FROM {table}").fetchone()
                    for table in ("ledger", "events", "import_markers")
                ):
                    _fail()
                for domain in LEDGER_DOMAINS:
                    records = data["ledgers"][domain]
                    for key, record in records.items():
                        transaction.put(
                            domain, key, record["value"], version=record["version"]
                        )
                self._connection.execute(
                    "INSERT INTO import_markers(source_hash,imported_at) VALUES(?,?)",
                    (observation.source_hash, _now()),
                )
            except sqlite3.Error:
                _fail()
        self._verify_identity()

    def close(self) -> None:
        if self._connection is not None:
            self._active_token = None
            self._connection.close()
            self._connection = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, _type: object, _value: object, _traceback: object) -> None:
        self.close()


class _DuplicateKey(ValueError):
    pass


def _object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKey
        result[key] = value
    return result


def _read_import(
    source: str | os.PathLike[str], *, source_root: str | os.PathLike[str]
) -> tuple[dict[str, object], SourceObservation]:
    descriptor = None
    try:
        root = _validate_base(source_root)
        path = Path(source)
        if not path.is_absolute() or ".." in path.parts:
            _fail()
        relative = path.relative_to(root)
        resolved = path.resolve(strict=True)
        resolved.relative_to(root)
        directory_paths = [root]
        cursor = root
        for part in relative.parts[:-1]:
            cursor /= part
            directory_paths.append(cursor)
        directory_identities = []
        for directory in directory_paths:
            info = directory.lstat()
            if _is_link(directory) or not stat.S_ISDIR(info.st_mode):
                _fail()
            directory_identities.append(_file_identity(info))
        if _is_link(path):
            _fail()
        info_before = path.stat()
        if (
            not stat.S_ISREG(info_before.st_mode)
            or info_before.st_size > MAX_IMPORT_BYTES
        ):
            _fail()
        descriptor = os.open(
            path,
            os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0),
        )
        raw_first = _read_bounded(descriptor)
        info_middle = os.fstat(descriptor)
        os.lseek(descriptor, 0, os.SEEK_SET)
        raw = _read_bounded(descriptor)
        info_open = os.fstat(descriptor)
        info_after = path.stat()

        def observed(info: os.stat_result) -> tuple[int, int, int, int]:
            return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)

        if (
            raw_first != raw
            or observed(info_before) != observed(info_middle)
            or observed(info_middle) != observed(info_open)
            or observed(info_open) != observed(info_after)
            or _validate_base(root) != root
            or tuple(_file_identity(item.lstat()) for item in directory_paths)
            != tuple(directory_identities)
            or path.resolve(strict=True) != resolved
            or any(_is_link(item) for item in (*directory_paths, path))
        ):
            _fail()
        digest = hashlib.sha256(raw).hexdigest()
        data = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_object_pairs,
            parse_constant=lambda _value: _fail(),
        )
        strict = _strict_value(data)
        if not isinstance(strict, dict):
            _fail()
        observation = SourceObservation(
            relative.as_posix(),
            digest,
            info_open.st_dev,
            info_open.st_ino,
            info_open.st_size,
            info_open.st_mtime_ns,
        )
        return strict, observation
    except (
        OSError,
        UnicodeError,
        ValueError,
        TypeError,
        RecursionError,
        json.JSONDecodeError,
    ):
        _fail()
    finally:
        if descriptor is not None:
            os.close(descriptor)


def observe_import_source(
    source: str | os.PathLike[str], *, source_root: str | os.PathLike[str]
) -> SourceObservation:
    """Read and validate one prospective import without changing SQLite state."""

    _, observation = _read_import(source, source_root=source_root)
    return observation


def _read_bounded(descriptor: int) -> bytes:
    chunks = []
    total = 0
    while True:
        chunk = os.read(descriptor, min(65536, MAX_IMPORT_BYTES + 1 - total))
        if not chunk:
            return b"".join(chunks)
        chunks.append(chunk)
        total += len(chunk)
        if total > MAX_IMPORT_BYTES:
            _fail()


def _validate_import(data: dict[str, object], namespace: ConsumerNamespace) -> None:
    if set(data) != {"schema", "platform", "site_key", "schema_namespace", "ledgers"}:
        _fail()
    if (
        data["schema"] != IMPORT_SCHEMA
        or data["platform"] != PLATFORM
        or data["site_key"] != namespace.site_key
        or data["schema_namespace"] != namespace.schema
        or not isinstance(data["ledgers"], dict)
        or set(data["ledgers"]) != set(LEDGER_DOMAINS)
    ):
        _fail()
    for domain in LEDGER_DOMAINS:
        records = data["ledgers"][domain]
        if not isinstance(records, dict):
            _fail()
        for key, record in records.items():
            _valid_key(key)
            if (
                not isinstance(record, dict)
                or set(record) != {"version", "value"}
                or record["version"] != VALUE_VERSION
            ):
                _fail()
