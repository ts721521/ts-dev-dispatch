"""Canonical ZCode site identity and fail-closed capability checks.

All operations are pure and offline. This module never reads credentials,
configuration, installed skills, tasks, sessions, or a running host.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from urllib.parse import SplitResult, urlsplit

PLATFORM = "zcode"
EVIDENCE_SCHEMA = "capability-evidence-v1"
IDENTITY_ERROR = "site identity invalid"
CAPABILITY_ERROR = "required capability unavailable"
MAX_SAFE_INTEGER = (1 << 53) - 1
MAX_JSON_DEPTH = 64
DEFAULT_EVIDENCE_MAX_AGE = timedelta(days=30)
DEFAULT_FUTURE_TOLERANCE = timedelta(minutes=5)

COMMON_CAPABILITIES = (
    "zcode_skill_discovery_load",
    "app_server",
    "config_schema",
    "resume_metadata",
    "provider_model_reasoning_service_tier_reporting",
)
OS_REQUIRED_CAPABILITIES = MappingProxyType(
    {
        "windows": COMMON_CAPABILITIES + ("windows_atomic_pointer_replace",),
        "macos": COMMON_CAPABILITIES + ("posix_atomic_pointer_replace",),
    }
)
CAPABILITY_NAMES = tuple(
    dict.fromkeys(
        capability
        for names in OS_REQUIRED_CAPABILITIES.values()
        for capability in names
    )
)
CAPABILITY_STATUSES = frozenset({"verified", "unsupported", "unknown"})
EVIDENCE_BASES = frozenset({"behavior", "version", "build_info"})
CONSUMERS = ("roots", "tasks", "locks", "pointer", "state", "hud")

_REPO_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_TRANSPORT_USER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_SCHEMA_RE = re.compile(r"[a-z][a-z0-9._-]{0,63}\Z")
_EVIDENCE_KIND_RE = re.compile(r"[a-z][a-z0-9._-]{0,63}\Z")
_SOURCE_SEGMENT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_HEX64_RE = re.compile(r"[0-9a-f]{64}\Z")
_LDH_RE = re.compile(r"[a-z0-9-]{1,63}\Z")
_RFC3339_UTC_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)\Z"
)
_SCP_REMOTE_RE = re.compile(
    r"(?P<user>[A-Za-z0-9][A-Za-z0-9._-]{0,127})@"
    r"(?P<host>\[[^\]]+\]|[^:/]+):(?P<path>[^?#]+)\Z"
)


class IdentityError(ValueError):
    def __init__(self) -> None:
        super().__init__(IDENTITY_ERROR)


class CapabilityError(ValueError):
    def __init__(self) -> None:
        super().__init__(CAPABILITY_ERROR)


def _invalid_identity() -> None:
    raise IdentityError() from None


def _invalid_capability() -> None:
    raise CapabilityError() from None


def _reject_controls(value: object) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        _invalid_identity()
    if any(ord(character) < 0x20 or ord(character) == 0x7F for character in value):
        _invalid_identity()
    return value


def _validate_json_string(value: str) -> None:
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        _invalid_capability()


def _strict_json_value(
    value: object, *, depth: int = 0, active_containers: set[int] | None = None
) -> object:
    """Return an I-JSON-compatible tree or fail with a fixed error."""

    if active_containers is None:
        active_containers = set()
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        _validate_json_string(value)
        return value
    if isinstance(value, int):
        if not -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER:
            _invalid_capability()
        return value
    if isinstance(value, (list, dict)):
        if depth >= MAX_JSON_DEPTH or id(value) in active_containers:
            _invalid_capability()
        active_containers.add(id(value))
    if isinstance(value, list):
        try:
            return [
                _strict_json_value(
                    item,
                    depth=depth + 1,
                    active_containers=active_containers,
                )
                for item in value
            ]
        finally:
            active_containers.remove(id(value))
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            _invalid_capability()
        for key in value:
            _validate_json_string(key)
        try:
            return {
                key: _strict_json_value(
                    item,
                    depth=depth + 1,
                    active_containers=active_containers,
                )
                for key, item in value.items()
            }
        finally:
            active_containers.remove(id(value))
    _invalid_capability()


def _canonical_json(value: object) -> bytes:
    try:
        strict = _strict_json_value(value)
        return json.dumps(
            strict,
            allow_nan=False,
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("ascii")
    except RecursionError:
        _invalid_capability()


def _normalize_host(host: str | None) -> str:
    if not isinstance(host, str) or not host or "%" in host:
        _invalid_identity()
    if host.endswith(".."):
        _invalid_identity()
    candidate = host.removesuffix(".")
    try:
        return ipaddress.ip_address(candidate).compressed.lower()
    except ValueError:
        pass
    labels = candidate.split(".")
    if len(labels) < 2 or any(not label for label in labels):
        _invalid_identity()
    if all(label.isascii() and label.isdecimal() for label in labels):
        _invalid_identity()
    normalized_labels = []
    try:
        for label in labels:
            ascii_label = label.encode("idna").decode("ascii").lower()
            if (
                not _LDH_RE.fullmatch(ascii_label)
                or ascii_label.startswith("-")
                or ascii_label.endswith("-")
            ):
                _invalid_identity()
            if ascii_label.startswith("xn--"):
                roundtrip = ascii_label.encode("ascii").decode("idna").encode("idna")
                if roundtrip.decode("ascii").lower() != ascii_label:
                    _invalid_identity()
            normalized_labels.append(ascii_label)
    except (UnicodeError, ValueError):
        _invalid_identity()
    normalized = ".".join(normalized_labels)
    if len(normalized) > 253:
        _invalid_identity()
    return normalized


def _normalize_repo_part(value: str) -> str:
    if (
        not isinstance(value, str)
        or not _REPO_NAME_RE.fullmatch(value)
        or value in {".", ".."}
    ):
        _invalid_identity()
    return value


def _path_owner_repo(path: str, *, url_path: bool) -> tuple[str, str]:
    if not isinstance(path, str) or "%" in path or "\\" in path:
        _invalid_identity()
    parts = path.split("/")
    expected = 3 if url_path else 2
    if len(parts) != expected or (url_path and parts[0] != ""):
        _invalid_identity()
    owner, repo = parts[-2:]
    if repo.lower().endswith(".git"):
        repo = repo[:-4]
    return _normalize_repo_part(owner), _normalize_repo_part(repo)


def _split_url(value: str, schemes: frozenset[str]) -> SplitResult:
    value = _reject_controls(value)
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except (UnicodeError, ValueError):
        _invalid_identity()
    if (
        parsed.scheme.lower() not in schemes
        or not parsed.hostname
        or parsed.netloc.endswith(":")
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        _invalid_identity()
    if parsed.scheme.lower() != "ssh" and parsed.username is not None:
        _invalid_identity()
    if parsed.username is not None and not _TRANSPORT_USER_RE.fullmatch(
        parsed.username
    ):
        _invalid_identity()
    if port is not None and not 1 <= port <= 65535:
        _invalid_identity()
    return parsed


def _http_origin(value: str) -> tuple[str, str, int]:
    parsed = _split_url(value, frozenset({"http", "https"}))
    if parsed.path not in {"", "/"}:
        _invalid_identity()
    scheme = parsed.scheme.lower()
    return (
        scheme,
        _normalize_host(parsed.hostname),
        parsed.port or (443 if scheme == "https" else 80),
    )


def _parse_remote(remote: str) -> tuple[str, str, int | None, str, bool]:
    remote = _reject_controls(remote)
    scp = _SCP_REMOTE_RE.fullmatch(remote)
    if scp:
        host = scp.group("host")
        if host.startswith("[") and host.endswith("]"):
            host = host[1:-1]
        return "ssh", _normalize_host(host), None, scp.group("path"), False
    parsed = _split_url(remote, frozenset({"http", "https", "ssh"}))
    return (
        parsed.scheme.lower(),
        _normalize_host(parsed.hostname),
        parsed.port,
        parsed.path,
        True,
    )


@dataclass(frozen=True, slots=True)
class SiteIdentity:
    scheme: str
    host: str
    port: int
    owner: str
    repo: str
    platform: str = PLATFORM

    def __post_init__(self) -> None:
        if (
            self.platform != PLATFORM
            or self.scheme not in {"http", "https"}
            or self.host != _normalize_host(self.host)
            or not isinstance(self.port, int)
            or isinstance(self.port, bool)
            or not 1 <= self.port <= 65535
            or self.owner != _normalize_repo_part(self.owner)
            or self.repo != _normalize_repo_part(self.repo)
        ):
            _invalid_identity()

    @property
    def canonical(self) -> Mapping[str, str | int]:
        return MappingProxyType(
            {
                "host": self.host,
                "owner": self.owner,
                "port": self.port,
                "repo": self.repo,
                "scheme": self.scheme,
            }
        )

    @property
    def canonical_bytes(self) -> bytes:
        return _canonical_json(dict(self.canonical))

    @property
    def canonical_json(self) -> str:
        return self.canonical_bytes.decode("ascii")

    @property
    def site_key(self) -> str:
        return hashlib.sha256(self.canonical_bytes).hexdigest()


def parse_site_identity(
    remote: str,
    *,
    platform: str,
    api_endpoint: str | None = None,
    owner: str | None = None,
    repo: str | None = None,
) -> SiteIdentity:
    """Parse a repository remote into a canonical ZCode API identity."""

    if platform != PLATFORM or (owner is None) != (repo is None):
        _invalid_identity()
    remote_scheme, remote_host, remote_port, path, url_path = _parse_remote(remote)
    path_owner, path_repo = _path_owner_repo(path, url_path=url_path)
    if owner is not None:
        explicit = (_normalize_repo_part(owner), _normalize_repo_part(repo or ""))
        if explicit != (path_owner, path_repo):
            _invalid_identity()
    if remote_scheme in {"http", "https"}:
        if api_endpoint is not None:
            _invalid_identity()
        scheme = remote_scheme
        host = remote_host
        port = remote_port or (443 if scheme == "https" else 80)
    else:
        if api_endpoint is None:
            _invalid_identity()
        scheme, host, port = _http_origin(api_endpoint)
        if host != remote_host:
            _invalid_identity()
    return SiteIdentity(scheme, host, port, path_owner, path_repo)


def credential_helper_query(identity: SiteIdentity, username: str) -> Mapping[str, str]:
    if (
        not isinstance(identity, SiteIdentity)
        or not isinstance(username, str)
        or not _TRANSPORT_USER_RE.fullmatch(username)
    ):
        _invalid_identity()
    host = (
        f"[{identity.host}]:{identity.port}"
        if ":" in identity.host
        else f"{identity.host}:{identity.port}"
    )
    return MappingProxyType(
        {"protocol": identity.scheme, "host": host, "username": username}
    )


@dataclass(frozen=True, slots=True)
class ConsumerNamespace:
    consumer: str
    platform: str
    schema: str
    site_key: str

    def __post_init__(self) -> None:
        if (
            self.consumer not in CONSUMERS
            or self.platform != PLATFORM
            or not isinstance(self.schema, str)
            or not _SCHEMA_RE.fullmatch(self.schema)
            or not isinstance(self.site_key, str)
            or not _HEX64_RE.fullmatch(self.site_key)
        ):
            _invalid_identity()

    @property
    def key(self) -> str:
        return (
            f"platform={self.platform}/schema={self.schema}/"
            f"site={self.site_key}/{self.consumer}"
        )


def derive_consumer_namespaces(
    identity: SiteIdentity, schema: str
) -> Mapping[str, ConsumerNamespace]:
    if not isinstance(identity, SiteIdentity):
        _invalid_identity()
    return MappingProxyType(
        {
            consumer: ConsumerNamespace(consumer, PLATFORM, schema, identity.site_key)
            for consumer in CONSUMERS
        }
    )


def _parse_observed_at(value: str) -> tuple[str, datetime]:
    if not isinstance(value, str) or not _RFC3339_UTC_RE.fullmatch(value):
        _invalid_capability()
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        _invalid_capability()
    return parsed.isoformat().replace("+00:00", "Z"), parsed


def _validate_source(source: str) -> str:
    if not isinstance(source, str) or "\\" in source or source.startswith("/"):
        _invalid_capability()
    parts = source.split("/")
    if not parts or any(
        part in {"", ".", ".."} or not _SOURCE_SEGMENT_RE.fullmatch(part)
        for part in parts
    ):
        _invalid_capability()
    return source


def _validate_capability_name(capability: str) -> str:
    if capability not in CAPABILITY_NAMES:
        _invalid_capability()
    return capability


def _validate_operating_system(operating_system: str) -> str:
    if (
        not isinstance(operating_system, str)
        or operating_system not in OS_REQUIRED_CAPABILITIES
    ):
        _invalid_capability()
    return operating_system


def _evidence_envelope(
    *,
    capability: str,
    operating_system: str,
    basis: str,
    kind: str,
    observation_hash: str,
    observed_at: str,
    source: str,
) -> dict[str, object]:
    return {
        "basis": basis,
        "capability": capability,
        "evidence_schema": EVIDENCE_SCHEMA,
        "kind": kind,
        "observation_hash": observation_hash,
        "observed_at": observed_at,
        "operating_system": operating_system,
        "platform": PLATFORM,
        "source": source,
    }


@dataclass(frozen=True, slots=True)
class CapabilityEvidence:
    capability: str
    operating_system: str
    basis: str
    kind: str
    observation_hash: str
    value_hash: str
    observed_at: str
    source: str
    platform: str = PLATFORM
    evidence_schema: str = EVIDENCE_SCHEMA

    def __post_init__(self) -> None:
        capability = _validate_capability_name(self.capability)
        operating_system = _validate_operating_system(self.operating_system)
        if (
            capability not in OS_REQUIRED_CAPABILITIES[operating_system]
            or self.platform != PLATFORM
            or self.evidence_schema != EVIDENCE_SCHEMA
            or not isinstance(self.basis, str)
            or self.basis not in EVIDENCE_BASES
            or not isinstance(self.kind, str)
            or not _EVIDENCE_KIND_RE.fullmatch(self.kind)
            or not isinstance(self.observation_hash, str)
            or not _HEX64_RE.fullmatch(self.observation_hash)
            or not isinstance(self.value_hash, str)
            or not _HEX64_RE.fullmatch(self.value_hash)
        ):
            _invalid_capability()
        observed_at, _ = _parse_observed_at(self.observed_at)
        source = _validate_source(self.source)
        expected = hashlib.sha256(
            _canonical_json(
                _evidence_envelope(
                    capability=capability,
                    operating_system=operating_system,
                    basis=self.basis,
                    kind=self.kind,
                    observation_hash=self.observation_hash,
                    observed_at=observed_at,
                    source=source,
                )
            )
        ).hexdigest()
        if self.value_hash != expected:
            _invalid_capability()
        object.__setattr__(self, "observed_at", observed_at)

    @classmethod
    def from_observation(
        cls,
        *,
        capability: str,
        operating_system: str,
        basis: str,
        kind: str,
        observation: object,
        observed_at: str,
        source: str,
    ) -> CapabilityEvidence:
        capability = _validate_capability_name(capability)
        operating_system = _validate_operating_system(operating_system)
        if capability not in OS_REQUIRED_CAPABILITIES[operating_system]:
            _invalid_capability()
        if (
            not isinstance(basis, str)
            or basis not in EVIDENCE_BASES
            or not isinstance(kind, str)
            or not _EVIDENCE_KIND_RE.fullmatch(kind)
        ):
            _invalid_capability()
        observed_at, _ = _parse_observed_at(observed_at)
        source = _validate_source(source)
        observation_hash = hashlib.sha256(_canonical_json(observation)).hexdigest()
        value_hash = hashlib.sha256(
            _canonical_json(
                _evidence_envelope(
                    capability=capability,
                    operating_system=operating_system,
                    basis=basis,
                    kind=kind,
                    observation_hash=observation_hash,
                    observed_at=observed_at,
                    source=source,
                )
            )
        ).hexdigest()
        return cls(
            capability=capability,
            operating_system=operating_system,
            basis=basis,
            kind=kind,
            observation_hash=observation_hash,
            value_hash=value_hash,
            observed_at=observed_at,
            source=source,
        )

    def is_fresh(
        self,
        *,
        now: datetime,
        max_age: timedelta = DEFAULT_EVIDENCE_MAX_AGE,
        future_tolerance: timedelta = DEFAULT_FUTURE_TOLERANCE,
    ) -> bool:
        if (
            not isinstance(now, datetime)
            or now.tzinfo is None
            or not isinstance(max_age, timedelta)
            or not isinstance(future_tolerance, timedelta)
            or max_age <= timedelta(0)
            or future_tolerance < timedelta(0)
        ):
            _invalid_capability()
        _, observed = _parse_observed_at(self.observed_at)
        current = now.astimezone(timezone.utc)
        return current - max_age <= observed <= current + future_tolerance


@dataclass(frozen=True, slots=True)
class CapabilityCheck:
    status: str
    evidence: CapabilityEvidence | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.status, str) or self.status not in CAPABILITY_STATUSES:
            _invalid_capability()
        if self.evidence is not None and not isinstance(
            self.evidence, CapabilityEvidence
        ):
            _invalid_capability()
        if self.status == "verified" and (
            self.evidence is None or self.evidence.basis != "behavior"
        ):
            _invalid_capability()


@dataclass(frozen=True, slots=True)
class CapabilityMatrix:
    operating_system: str
    checks: Mapping[str, CapabilityCheck]
    platform: str = PLATFORM

    def __post_init__(self) -> None:
        operating_system = _validate_operating_system(self.operating_system)
        required = OS_REQUIRED_CAPABILITIES[operating_system]
        try:
            valid = (
                self.platform == PLATFORM
                and isinstance(self.checks, Mapping)
                and set(self.checks) == set(required)
                and all(
                    isinstance(check, CapabilityCheck) for check in self.checks.values()
                )
            )
        except TypeError:
            valid = False
        if not valid:
            _invalid_capability()
        ordered = {name: self.checks[name] for name in required}
        for name, check in ordered.items():
            if check.evidence is not None and (
                check.evidence.capability != name
                or check.evidence.operating_system != operating_system
                or check.evidence.platform != self.platform
            ):
                _invalid_capability()
        object.__setattr__(self, "checks", MappingProxyType(ordered))

    def require_verified(
        self,
        *,
        now: datetime | None = None,
        max_age: timedelta = DEFAULT_EVIDENCE_MAX_AGE,
    ) -> None:
        current = now if now is not None else datetime.now(timezone.utc)
        if any(
            check.status != "verified"
            or check.evidence is None
            or not check.evidence.is_fresh(now=current, max_age=max_age)
            for check in self.checks.values()
        ):
            _invalid_capability()


def capability_matrix(
    operating_system: str, checks: Mapping[str, CapabilityCheck]
) -> CapabilityMatrix:
    return CapabilityMatrix(operating_system=operating_system, checks=checks)


def require_capabilities(
    operating_system: str,
    checks: Mapping[str, CapabilityCheck],
    *,
    now: datetime | None = None,
    max_age: timedelta = DEFAULT_EVIDENCE_MAX_AGE,
) -> CapabilityMatrix:
    matrix = capability_matrix(operating_system, checks)
    matrix.require_verified(now=now, max_age=max_age)
    return matrix
