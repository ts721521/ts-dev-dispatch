"""Deterministic, site-scoped provider routing for the ZCode candidate."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import re
import secrets
import sys
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from types import MappingProxyType
from typing import Any, NoReturn
from urllib.parse import urlsplit, urlunsplit

from mb_dispatch_core import identity, state

ROUTING_ERROR = "provider routing failed"
PLATFORM = "zcode"
CONFIG_SCHEMA = "mb-dispatch-provider-routing-v1"
STATE_SCHEMA = "provider-routing-v1"
CAPABILITY_SCHEMA = "provider-routing-capabilities-v1"
MAX_CONFIG_BYTES = 256 * 1024
MAX_JSON_DEPTH = 32
MAX_ATTEMPTS = 32
MAX_COOLDOWN_SECONDS = 24 * 60 * 60
MAX_LEASE_SECONDS = 10 * 60
ACTUAL_STATUSES = ("verified", "not_reported", "unsupported")
BREAKER_STATES = ("CLOSED", "OPEN", "HALF_OPEN")
CAPABILITY_STATUSES = ("verified", "unsupported", "unknown")
CAPABILITY_BASIS = "behavior"
EVIDENCE_MAX_AGE = timedelta(hours=24)
CURRENT_OPERATING_SYSTEM = (
    "windows"
    if os.name == "nt"
    else "macos"
    if sys.platform == "darwin"
    else "unsupported"
)

_ID_RE = re.compile(r"[a-z][a-z0-9._-]{0,63}\Z")
_SESSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_HEX64_RE = re.compile(r"[0-9a-f]{64}\Z")
_UTC_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)\Z"
)


class RoutingError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(ROUTING_ERROR)


def _fail() -> NoReturn:
    raise RoutingError() from None


def _identifier(value: object) -> str:
    if (
        not isinstance(value, str)
        or unicodedata.normalize("NFC", value) != value
        or not _ID_RE.fullmatch(value)
    ):
        _fail()
    return value


def _session_identifier(value: object) -> str:
    if (
        not isinstance(value, str)
        or unicodedata.normalize("NFC", value) != value
        or not _SESSION_RE.fullmatch(value)
    ):
        _fail()
    return value


def _canonical_api(value: object) -> str:
    try:
        if (
            not isinstance(value, str)
            or unicodedata.normalize("NFC", value) != value
            or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
            or _CONTROL_RE.search(value)
        ):
            _fail()
        parsed = urlsplit(value)
        if (
            parsed.scheme.lower() not in {"http", "https"}
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.hostname is None
            or parsed.netloc.endswith(":")
        ):
            _fail()
        raw_host = parsed.hostname
        if "%" in raw_host:
            _fail()
        try:
            address = ipaddress.ip_address(raw_host)
        except ValueError:
            if raw_host.endswith(".."):
                _fail()
            candidate = raw_host.removesuffix(".")
            labels = candidate.split(".")
            if len(labels) < 2 or any(not label for label in labels):
                _fail()
            if all(label.isascii() and label.isdecimal() for label in labels):
                _fail()
            normalized_labels = []
            for label in labels:
                ascii_label = label.encode("idna").decode("ascii").lower()
                if (
                    len(ascii_label) > 63
                    or ascii_label.startswith("-")
                    or ascii_label.endswith("-")
                    or not re.fullmatch(r"[a-z0-9-]+", ascii_label)
                ):
                    _fail()
                if ascii_label.startswith("xn--"):
                    roundtrip = (
                        ascii_label.encode("ascii").decode("idna").encode("idna")
                    )
                    if roundtrip.decode("ascii").lower() != ascii_label:
                        _fail()
                normalized_labels.append(ascii_label)
            rendered_host = ".".join(normalized_labels)
            if len(rendered_host) > 253:
                _fail()
        else:
            rendered_host = (
                f"[{address.compressed}]" if address.version == 6 else str(address)
            )
        port = parsed.port
        scheme = parsed.scheme.lower()
        if port is None:
            port = 443 if scheme == "https" else 80
        path = parsed.path or "/"
        while "//" in path:
            _fail()
        return urlunsplit((scheme, f"{rendered_host}:{port}", path, "", ""))
    except (UnicodeError, ValueError, TypeError):
        _fail()


def _json_string(value: object) -> str:
    if (
        not isinstance(value, str)
        or _CONTROL_RE.search(value)
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
        or unicodedata.normalize("NFC", value) != value
    ):
        _fail()
    return value


def _strict_json(value: object, *, depth: int = 0) -> object:
    if value is None or type(value) is bool:
        return value
    if isinstance(value, str):
        return _json_string(value)
    if type(value) is int and -(1 << 53) + 1 <= value <= (1 << 53) - 1:
        return value
    if isinstance(value, list):
        if depth >= MAX_JSON_DEPTH:
            _fail()
        return [_strict_json(item, depth=depth + 1) for item in value]
    if isinstance(value, dict):
        if depth >= MAX_JSON_DEPTH:
            _fail()
        return {
            _json_string(key): _strict_json(item, depth=depth + 1)
            for key, item in value.items()
        }
    _fail()


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            _fail()
        result[key] = value
    return result


def _canonical_json(value: object) -> bytes:
    try:
        return json.dumps(
            _strict_json(value),
            ensure_ascii=True,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("ascii")
    except (TypeError, ValueError, RecursionError):
        _fail()


def _observed_at(value: object) -> tuple[str, datetime]:
    if not isinstance(value, str) or not _UTC_RE.fullmatch(value):
        _fail()
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        _fail()
    return parsed.isoformat().replace("+00:00", "Z"), parsed


def _site_key(value: object) -> str:
    if not isinstance(value, str) or not _HEX64_RE.fullmatch(value):
        _fail()
    return value


def _safe_source(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value
        or "\\" in value
        or value.startswith("/")
        or ":" in value
        or any(part in {"", ".", ".."} for part in value.split("/"))
        or _CONTROL_RE.search(value)
        or unicodedata.normalize("NFC", value) != value
    ):
        _fail()
    return value


def _freeze(value: object) -> object:
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


@dataclass(frozen=True, slots=True)
class Pool:
    pool_id: str
    lane: str
    quota_bucket_id: str
    provider: str
    model: str
    api: str
    reasoning_effort: str
    service_tier: str
    argv: tuple[str, ...]

    def __post_init__(self) -> None:
        for value in (
            self.pool_id,
            self.lane,
            self.quota_bucket_id,
            self.provider,
            self.model,
            self.reasoning_effort,
            self.service_tier,
        ):
            _identifier(value)
        if self.api != _canonical_api(self.api):
            _fail()
        if (
            not isinstance(self.argv, tuple)
            or len(self.argv) > 64
            or any(
                not isinstance(argument, str)
                or len(argument) > 4096
                or _CONTROL_RE.search(argument)
                or unicodedata.normalize("NFC", argument) != argument
                for argument in self.argv
            )
        ):
            _fail()


@dataclass(frozen=True, slots=True)
class CapabilityEvidence:
    pool_id: str
    provider: str
    model: str
    api: str
    allowed_reasoning_efforts: tuple[str, ...]
    allowed_service_tiers: tuple[str, ...]
    operating_system: str
    site_key: str
    observed_at: str
    source: str
    observation_hash: str
    value_hash: str
    basis: str = CAPABILITY_BASIS
    platform: str = PLATFORM
    schema: str = CAPABILITY_SCHEMA

    def __post_init__(self) -> None:
        for value in (self.pool_id, self.provider, self.model, self.operating_system):
            _identifier(value)
        if (
            self.api != _canonical_api(self.api)
            or self.operating_system not in {"windows", "macos"}
            or self.platform != PLATFORM
            or self.schema != CAPABILITY_SCHEMA
            or self.basis != CAPABILITY_BASIS
            or not isinstance(self.allowed_reasoning_efforts, tuple)
            or not self.allowed_reasoning_efforts
            or not isinstance(self.allowed_service_tiers, tuple)
            or not self.allowed_service_tiers
            or len(set(self.allowed_reasoning_efforts))
            != len(self.allowed_reasoning_efforts)
            or len(set(self.allowed_service_tiers)) != len(self.allowed_service_tiers)
        ):
            _fail()
        for value in (*self.allowed_reasoning_efforts, *self.allowed_service_tiers):
            _identifier(value)
        _site_key(self.site_key)
        normalized, _ = _observed_at(self.observed_at)
        _safe_source(self.source)
        if (
            not isinstance(self.observation_hash, str)
            or not _HEX64_RE.fullmatch(self.observation_hash)
            or not isinstance(self.value_hash, str)
            or not _HEX64_RE.fullmatch(self.value_hash)
            or self.value_hash != hashlib.sha256(self._envelope()).hexdigest()
        ):
            _fail()
        object.__setattr__(self, "observed_at", normalized)

    def _envelope(self) -> bytes:
        return _canonical_json(
            {
                "schema": self.schema,
                "platform": self.platform,
                "operating_system": self.operating_system,
                "site_key": self.site_key,
                "pool_id": self.pool_id,
                "provider": self.provider,
                "model": self.model,
                "api": self.api,
                "allowed_reasoning_efforts": list(self.allowed_reasoning_efforts),
                "allowed_service_tiers": list(self.allowed_service_tiers),
                "basis": self.basis,
                "observed_at": self.observed_at,
                "source": self.source,
                "observation_hash": self.observation_hash,
            }
        )

    @classmethod
    def from_observation(
        cls,
        pool: Pool,
        *,
        operating_system: str,
        site_key: str,
        allowed_reasoning_efforts: tuple[str, ...],
        allowed_service_tiers: tuple[str, ...],
        observed_at: str,
        source: str,
        observation: object,
    ) -> CapabilityEvidence:
        if not isinstance(pool, Pool):
            _fail()
        observation_hash = hashlib.sha256(_canonical_json(observation)).hexdigest()
        fields = {
            "pool_id": pool.pool_id,
            "provider": pool.provider,
            "model": pool.model,
            "api": pool.api,
            "allowed_reasoning_efforts": allowed_reasoning_efforts,
            "allowed_service_tiers": allowed_service_tiers,
            "operating_system": operating_system,
            "site_key": site_key,
            "observed_at": observed_at,
            "source": source,
            "observation_hash": observation_hash,
        }
        provisional = cls.__new__(cls)
        for name, value in fields.items():
            object.__setattr__(provisional, name, value)
        object.__setattr__(provisional, "basis", CAPABILITY_BASIS)
        object.__setattr__(provisional, "platform", PLATFORM)
        object.__setattr__(provisional, "schema", CAPABILITY_SCHEMA)
        normalized, _ = _observed_at(observed_at)
        object.__setattr__(provisional, "observed_at", normalized)
        fields["observed_at"] = normalized
        fields["value_hash"] = hashlib.sha256(provisional._envelope()).hexdigest()
        return cls(**fields)

    def is_fresh(self, now: datetime) -> bool:
        if not isinstance(now, datetime) or now.tzinfo is None:
            _fail()
        _, observed = _observed_at(self.observed_at)
        current = now.astimezone(timezone.utc)
        return current - EVIDENCE_MAX_AGE <= observed <= current + timedelta(minutes=1)


@dataclass(frozen=True, slots=True)
class CapabilityCheck:
    status: str
    evidence: CapabilityEvidence | None = None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.status, str)
            or self.status not in CAPABILITY_STATUSES
            or (
                self.status == "verified"
                and not isinstance(self.evidence, CapabilityEvidence)
            )
            or (self.status != "verified" and self.evidence is not None)
        ):
            _fail()


@dataclass(frozen=True, slots=True)
class RoutingCapabilityMatrix:
    operating_system: str
    site_key: str
    checks: Mapping[str, CapabilityCheck]
    host_capabilities: identity.CapabilityMatrix
    platform: str = PLATFORM
    schema: str = CAPABILITY_SCHEMA

    def __post_init__(self) -> None:
        _identifier(self.operating_system)
        _site_key(self.site_key)
        if (
            self.operating_system not in {"windows", "macos"}
            or self.platform != PLATFORM
            or self.schema != CAPABILITY_SCHEMA
            or not isinstance(self.host_capabilities, identity.CapabilityMatrix)
            or self.host_capabilities.operating_system != self.operating_system
            or self.host_capabilities.platform != self.platform
            or not isinstance(self.checks, Mapping)
            or any(
                not isinstance(check, CapabilityCheck) for check in self.checks.values()
            )
        ):
            _fail()
        checks = dict(self.checks)
        for pool_id, check in checks.items():
            _identifier(pool_id)
            if check.evidence is not None and (
                check.evidence.pool_id != pool_id
                or check.evidence.operating_system != self.operating_system
                or check.evidence.site_key != self.site_key
                or check.evidence.platform != self.platform
                or check.evidence.schema != self.schema
            ):
                _fail()
        object.__setattr__(self, "checks", MappingProxyType(checks))

    def require(self, config: RoutingConfig, *, site_key: str, now: datetime) -> None:
        if (
            not isinstance(config, RoutingConfig)
            or self.site_key != site_key
            or self.operating_system != CURRENT_OPERATING_SYSTEM
            or set(self.checks) != set(config.pools)
        ):
            _fail()
        try:
            self.host_capabilities.require_verified(now=now)
        except identity.CapabilityError:
            _fail()
        for pool_id, pool in config.pools.items():
            check = self.checks[pool_id]
            evidence = check.evidence
            if (
                check.status != "verified"
                or evidence is None
                or not evidence.is_fresh(now)
                or evidence.provider != pool.provider
                or evidence.model != pool.model
                or evidence.api != pool.api
                or pool.reasoning_effort not in evidence.allowed_reasoning_efforts
                or pool.service_tier not in evidence.allowed_service_tiers
            ):
                _fail()


@dataclass(frozen=True, slots=True)
class RoutingConfig:
    pools: Mapping[str, Pool]
    lanes: Mapping[str, tuple[str, ...]]
    transitions: Mapping[str, str]
    max_attempts: int
    cooldown_seconds: int
    lease_seconds: int
    platform: str = PLATFORM
    schema: str = CONFIG_SCHEMA

    def __post_init__(self) -> None:
        if (
            self.platform != PLATFORM
            or self.schema != CONFIG_SCHEMA
            or not isinstance(self.pools, Mapping)
            or not isinstance(self.lanes, Mapping)
            or not isinstance(self.transitions, Mapping)
            or type(self.max_attempts) is not int
            or not 1 <= self.max_attempts <= MAX_ATTEMPTS
            or type(self.cooldown_seconds) is not int
            or not 1 <= self.cooldown_seconds <= MAX_COOLDOWN_SECONDS
            or type(self.lease_seconds) is not int
            or not 1 <= self.lease_seconds <= MAX_LEASE_SECONDS
        ):
            _fail()
        pools = dict(self.pools)
        lanes = dict(self.lanes)
        transitions = dict(self.transitions)
        if (
            not pools
            or not lanes
            or any(key != pool.pool_id for key, pool in pools.items())
        ):
            _fail()
        seen = set()
        for lane, sequence in lanes.items():
            _identifier(lane)
            if not isinstance(sequence, tuple) or not sequence:
                _fail()
            for pool_id in sequence:
                if (
                    pool_id in seen
                    or pool_id not in pools
                    or pools[pool_id].lane != lane
                ):
                    _fail()
                seen.add(pool_id)
        if seen != set(pools):
            _fail()
        if any(
            _identifier(source) != source
            or _identifier(target) != target
            or source not in lanes
            or target not in lanes
            or source == target
            for source, target in transitions.items()
        ):
            _fail()
        object.__setattr__(self, "pools", MappingProxyType(pools))
        object.__setattr__(self, "lanes", MappingProxyType(lanes))
        object.__setattr__(self, "transitions", MappingProxyType(transitions))


def load_config(raw: bytes | str) -> RoutingConfig:
    try:
        encoded = raw.encode("utf-8") if isinstance(raw, str) else raw
        if not isinstance(encoded, bytes) or len(encoded) > MAX_CONFIG_BYTES:
            _fail()
        data = json.loads(
            encoded.decode("utf-8"),
            object_pairs_hook=_pairs,
            parse_constant=lambda _value: _fail(),
        )
        data = _strict_json(data)
        if not isinstance(data, dict) or set(data) != {
            "schema",
            "platform",
            "pools",
            "lanes",
            "transitions",
            "max_attempts",
            "cooldown_seconds",
            "lease_seconds",
        }:
            _fail()
        raw_pools = data["pools"]
        raw_lanes = data["lanes"]
        raw_transitions = data["transitions"]
        if (
            not isinstance(raw_pools, list)
            or not isinstance(raw_lanes, dict)
            or not isinstance(raw_transitions, dict)
        ):
            _fail()
        pools = {}
        required = {
            "pool_id",
            "lane",
            "quota_bucket_id",
            "provider",
            "model",
            "api",
            "reasoning_effort",
            "service_tier",
            "argv",
        }
        for item in raw_pools:
            if (
                not isinstance(item, dict)
                or set(item) != required
                or not isinstance(item["argv"], list)
            ):
                _fail()
            pool = Pool(
                pool_id=_identifier(item["pool_id"]),
                lane=_identifier(item["lane"]),
                quota_bucket_id=_identifier(item["quota_bucket_id"]),
                provider=_identifier(item["provider"]),
                model=_identifier(item["model"]),
                api=_canonical_api(item["api"]),
                reasoning_effort=_identifier(item["reasoning_effort"]),
                service_tier=_identifier(item["service_tier"]),
                argv=tuple(item["argv"]),
            )
            if pool.pool_id in pools:
                _fail()
            pools[pool.pool_id] = pool
        lanes = {
            _identifier(lane): tuple(_identifier(pool_id) for pool_id in sequence)
            for lane, sequence in raw_lanes.items()
            if isinstance(sequence, list)
        }
        if len(lanes) != len(raw_lanes):
            _fail()
        return RoutingConfig(
            pools,
            lanes,
            {
                _identifier(source): _identifier(target)
                for source, target in raw_transitions.items()
            },
            data["max_attempts"],
            data["cooldown_seconds"],
            data["lease_seconds"],
            platform=data["platform"],
            schema=data["schema"],
        )
    except (UnicodeError, json.JSONDecodeError, TypeError, ValueError, RecursionError):
        _fail()


@dataclass(frozen=True, slots=True)
class ActualField:
    field: str
    status: str
    value: str | None = None

    def __post_init__(self) -> None:
        if (
            self.field
            not in {"provider", "model", "api", "reasoning_effort", "service_tier"}
            or not isinstance(self.status, str)
            or self.status not in ACTUAL_STATUSES
            or (
                self.status == "verified"
                and (not isinstance(self.value, str) or not self.value)
            )
            or (self.status != "verified" and self.value is not None)
        ):
            _fail()


@dataclass(frozen=True, slots=True)
class ActualReport:
    provider: ActualField
    model: ActualField
    api: ActualField
    reasoning_effort: ActualField
    service_tier: ActualField

    def __post_init__(self) -> None:
        if not all(
            isinstance(item, ActualField)
            for item in (
                self.provider,
                self.model,
                self.api,
                self.reasoning_effort,
                self.service_tier,
            )
        ):
            _fail()
        if tuple(
            item.field
            for item in (
                self.provider,
                self.model,
                self.api,
                self.reasoning_effort,
                self.service_tier,
            )
        ) != ("provider", "model", "api", "reasoning_effort", "service_tier"):
            _fail()
        for field in (
            self.provider,
            self.model,
            self.reasoning_effort,
            self.service_tier,
        ):
            if field.status == "verified":
                _identifier(field.value)
        if self.api.status == "verified" and self.api.value != _canonical_api(
            self.api.value
        ):
            _fail()


@dataclass(frozen=True, slots=True)
class AttemptResult:
    success: bool
    status_code: int | None
    error_kind: str
    actual: ActualReport
    session_id: str | None = None

    def __post_init__(self) -> None:
        if (
            type(self.success) is not bool
            or (
                self.status_code is not None
                and (
                    type(self.status_code) is not int
                    or not 100 <= self.status_code <= 599
                )
            )
            or self.error_kind not in {"none", "rate_limit", "other"}
            or not isinstance(self.actual, ActualReport)
            or (
                self.session_id is not None
                and _session_identifier(self.session_id) != self.session_id
            )
            or (self.success and self.error_kind != "none")
            or (not self.success and self.error_kind == "none")
            or (self.error_kind == "rate_limit" and self.status_code != 429)
        ):
            _fail()

    @property
    def is_structured_429(self) -> bool:
        return (
            not self.success
            and self.status_code == 429
            and self.error_kind == "rate_limit"
        )


@dataclass(frozen=True, slots=True)
class AttemptSpec:
    pool_id: str
    lane: str
    quota_bucket_id: str
    provider: str
    model: str
    api: str
    reasoning_effort: str
    service_tier: str
    argv: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RouteRequest:
    lane: str
    provider: str
    model: str
    api: str
    reasoning_effort: str
    service_tier: str

    def __post_init__(self) -> None:
        for value in (
            self.lane,
            self.provider,
            self.model,
            self.reasoning_effort,
            self.service_tier,
        ):
            _identifier(value)
        if self.api != _canonical_api(self.api):
            _fail()


@dataclass(frozen=True, slots=True)
class AttemptRecord:
    resolved: AttemptSpec
    actual: ActualReport
    session_id: str | None
    success: bool
    status_code: int | None
    error_kind: str


@dataclass(frozen=True, slots=True)
class RouteDecision:
    outcome: str
    attempt_status: str
    requested: RouteRequest
    resolved: AttemptSpec | None
    actual: ActualReport | None
    session_id: str | None
    attempted_pools: tuple[str, ...]
    attempts: tuple[AttemptRecord, ...]

    def __post_init__(self) -> None:
        if (
            self.outcome not in {"selected", "all_pools_bad"}
            or self.attempt_status not in {"attempted", "not_attempted"}
            or not isinstance(self.requested, RouteRequest)
            or (
                self.resolved is not None and not isinstance(self.resolved, AttemptSpec)
            )
            or (self.actual is not None and not isinstance(self.actual, ActualReport))
            or (
                self.session_id is not None
                and _session_identifier(self.session_id) != self.session_id
            )
            or not isinstance(self.attempted_pools, tuple)
            or not isinstance(self.attempts, tuple)
            or any(not isinstance(item, AttemptRecord) for item in self.attempts)
            or len(self.attempted_pools) != len(self.attempts)
            or (
                self.attempt_status == "not_attempted"
                and (
                    self.actual is not None
                    or self.session_id is not None
                    or self.attempted_pools
                )
            )
            or (
                self.attempt_status == "attempted"
                and (self.actual is None or not self.attempted_pools)
            )
            or (self.outcome == "selected" and self.resolved is None)
        ):
            _fail()


def _state_key(kind: str, identifier: str) -> str:
    return f"{STATE_SCHEMA}/{kind}/{_identifier(identifier)}"


def _store(store: object) -> state.StateStore:
    if (
        not isinstance(store, state.StateStore)
        or store.namespace.consumer != "state"
        or store.namespace.platform != PLATFORM
    ):
        _fail()
    return store


def _lanes(config: RoutingConfig, requested: RouteRequest) -> tuple[str, ...]:
    if not isinstance(requested, RouteRequest) or requested.lane not in config.lanes:
        _fail()
    baseline = config.pools[config.lanes[requested.lane][0]]
    if (
        requested.provider != baseline.provider
        or requested.model != baseline.model
        or requested.api != baseline.api
        or requested.reasoning_effort != baseline.reasoning_effort
        or requested.service_tier != baseline.service_tier
    ):
        _fail()
    transition = config.transitions.get(requested.lane)
    return (requested.lane,) if transition is None else (requested.lane, transition)


def _ordered(sequence: tuple[str, ...], cursor: object) -> tuple[str, ...]:
    if cursor is None:
        cursor = 0
    elif type(cursor) is not int or cursor < 0:
        _fail()
    offset = cursor % len(sequence)
    return sequence[offset:] + sequence[:offset]


def _breaker(value: object) -> dict[str, object]:
    if value is None:
        return {
            "schema": STATE_SCHEMA,
            "state": "CLOSED",
            "reopen_at": 0,
            "lease_id": None,
            "lease_until": 0,
        }
    if (
        not isinstance(value, dict)
        or set(value) != {"schema", "state", "reopen_at", "lease_id", "lease_until"}
        or value.get("schema") != STATE_SCHEMA
        or value.get("state") not in BREAKER_STATES
        or type(value.get("reopen_at")) is not int
        or value.get("reopen_at") < 0
        or type(value.get("lease_until")) is not int
        or value.get("lease_until") < 0
        or (
            value.get("lease_id") is not None
            and (
                not isinstance(value.get("lease_id"), str)
                or not re.fullmatch(r"[0-9a-f]{32}", value.get("lease_id"))
            )
        )
    ):
        _fail()
    breaker_state = value["state"]
    lease_id = value["lease_id"]
    reopen_at = value["reopen_at"]
    lease_until = value["lease_until"]
    if (
        (
            breaker_state == "CLOSED"
            and (reopen_at != 0 or ((lease_id is None) != (lease_until == 0)))
        )
        or (
            breaker_state == "OPEN"
            and (reopen_at <= 0 or lease_id is not None or lease_until != 0)
        )
        or (
            breaker_state == "HALF_OPEN"
            and (reopen_at <= 0 or lease_id is None or lease_until <= reopen_at)
        )
    ):
        _fail()
    return value


def _eligible(
    value: dict[str, object], now_epoch: int, *, reserve: bool, lease_seconds: int
) -> tuple[bool, dict[str, object]]:
    current = value["state"]
    if current == "CLOSED":
        if value["lease_id"] is not None and now_epoch < value["lease_until"]:
            return False, value
        if not reserve:
            return True, value
        return True, {
            "schema": STATE_SCHEMA,
            "state": "CLOSED",
            "reopen_at": 0,
            "lease_id": secrets.token_hex(16),
            "lease_until": now_epoch + lease_seconds,
        }
    if current == "OPEN" and now_epoch < value["reopen_at"]:
        return False, value
    if current == "HALF_OPEN" and now_epoch < max(
        value["reopen_at"], value["lease_until"]
    ):
        return False, value
    if not reserve:
        return True, value
    lease = {
        "schema": STATE_SCHEMA,
        "state": "HALF_OPEN",
        "reopen_at": value["reopen_at"],
        "lease_id": secrets.token_hex(16),
        "lease_until": now_epoch + lease_seconds,
    }
    return True, lease


def _spec(pool: Pool) -> AttemptSpec:
    return AttemptSpec(
        pool.pool_id,
        pool.lane,
        pool.quota_bucket_id,
        pool.provider,
        pool.model,
        pool.api,
        pool.reasoning_effort,
        pool.service_tier,
        pool.argv,
    )


def _validate_actual(
    report: ActualReport, evidence: CapabilityEvidence, pool: Pool
) -> None:
    if (
        not isinstance(report, ActualReport)
        or not isinstance(evidence, CapabilityEvidence)
        or not isinstance(pool, Pool)
    ):
        _fail()
    for field, expected in (
        (report.provider, pool.provider),
        (report.model, pool.model),
        (report.api, pool.api),
        (report.reasoning_effort, pool.reasoning_effort),
        (report.service_tier, pool.service_tier),
    ):
        if field.status == "verified" and field.value != expected:
            _fail()
    if (
        pool.reasoning_effort not in evidence.allowed_reasoning_efforts
        or pool.service_tier not in evidence.allowed_service_tiers
    ):
        _fail()


def _target(pool: Pool) -> dict[str, str]:
    return {
        "pool_id": pool.pool_id,
        "provider": pool.provider,
        "model": pool.model,
        "api": pool.api,
        "reasoning_effort": pool.reasoning_effort,
        "service_tier": pool.service_tier,
    }


def _request_value(requested: RouteRequest) -> dict[str, str]:
    return {
        "lane": requested.lane,
        "provider": requested.provider,
        "model": requested.model,
        "api": requested.api,
        "reasoning_effort": requested.reasoning_effort,
        "service_tier": requested.service_tier,
    }


def _actual_value(actual: ActualReport) -> dict[str, dict[str, str | None]]:
    return {
        name: {"status": field.status, "value": field.value}
        for name, field in (
            ("provider", actual.provider),
            ("model", actual.model),
            ("api", actual.api),
            ("reasoning_effort", actual.reasoning_effort),
            ("service_tier", actual.service_tier),
        )
    }


def _actual_matches_pool(actual: ActualReport, pool: Pool) -> bool:
    return all(
        field.status == "verified" and field.value == expected
        for field, expected in (
            (actual.provider, pool.provider),
            (actual.model, pool.model),
            (actual.api, pool.api),
            (actual.reasoning_effort, pool.reasoning_effort),
            (actual.service_tier, pool.service_tier),
        )
    )


def _binding(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict) or value.get("managed") is not True:
        return None
    if (
        set(value)
        != {
            "schema",
            "managed",
            "resolved",
            "actual",
            "session_scope",
            "session_id",
            "linked_predecessor",
        }
        or value.get("schema") != STATE_SCHEMA
    ):
        _fail()
    resolved = value.get("resolved")
    if not isinstance(resolved, dict) or set(resolved) != {
        "pool_id",
        "provider",
        "model",
        "api",
        "reasoning_effort",
        "service_tier",
    }:
        _fail()
    for name in (
        "pool_id",
        "provider",
        "model",
        "reasoning_effort",
        "service_tier",
    ):
        _identifier(resolved.get(name))
    if resolved.get("api") != _canonical_api(resolved.get("api")):
        _fail()
    actual = value.get("actual")
    if actual is not None:
        if not isinstance(actual, dict) or set(actual) != {
            "provider",
            "model",
            "api",
            "reasoning_effort",
            "service_tier",
        }:
            _fail()
        for name, item in actual.items():
            if (
                not isinstance(item, dict)
                or set(item) != {"status", "value"}
                or item.get("status") != "verified"
                or item.get("value") != resolved[name]
            ):
                _fail()
    _session_identifier(value.get("session_scope"))
    if value.get("session_id") is not None:
        _session_identifier(value.get("session_id"))
    if value.get("linked_predecessor") is not None:
        _session_identifier(value.get("linked_predecessor"))
    if (value.get("session_id") is None) != (actual is None):
        _fail()
    return value


def _epoch(now: datetime | None) -> int:
    value = now if now is not None else datetime.now(timezone.utc)
    if not isinstance(value, datetime) or value.tzinfo is None:
        _fail()
    result = int(value.astimezone(timezone.utc).timestamp())
    if result < 0:
        _fail()
    return result


def _clock(
    now: datetime | None, clock: Callable[[], datetime] | None
) -> Callable[[], datetime]:
    if now is not None:
        _epoch(now)
        if clock is not None:
            _fail()
        return lambda: now
    source = (lambda: datetime.now(timezone.utc)) if clock is None else clock
    if not callable(source):
        _fail()

    def read() -> datetime:
        try:
            value = source()
        except Exception:  # noqa: BLE001 - clock details stay behind fixed error
            _fail()
        _epoch(value)
        return value

    return read


def dry_run(
    store: state.StateStore,
    config: RoutingConfig,
    capabilities: RoutingCapabilityMatrix,
    requested: RouteRequest,
    *,
    now: datetime | None = None,
) -> RouteDecision:
    store = _store(store)
    current = now if now is not None else datetime.now(timezone.utc)
    if not isinstance(config, RoutingConfig) or not isinstance(
        capabilities, RoutingCapabilityMatrix
    ):
        _fail()
    capabilities.require(config, site_key=store.namespace.site_key, now=current)
    now_epoch = _epoch(current)
    seen_buckets = set()
    try:
        with store.snapshot() as snapshot:
            for lane in _lanes(config, requested):
                cursor = snapshot.get("cursor", _state_key("cursor", lane))
                for pool_id in _ordered(config.lanes[lane], cursor):
                    pool = config.pools[pool_id]
                    if pool.quota_bucket_id in seen_buckets:
                        continue
                    seen_buckets.add(pool.quota_bucket_id)
                    value = _breaker(
                        snapshot.get(
                            "breaker", _state_key("bucket", pool.quota_bucket_id)
                        )
                    )
                    eligible, _ = _eligible(
                        value,
                        now_epoch,
                        reserve=False,
                        lease_seconds=config.lease_seconds,
                    )
                    if eligible:
                        return RouteDecision(
                            "selected",
                            "not_attempted",
                            requested,
                            _spec(pool),
                            None,
                            None,
                            (),
                            (),
                        )
        return RouteDecision(
            "all_pools_bad", "not_attempted", requested, None, None, None, (), ()
        )
    except state.StateError:
        _fail()


def execute(
    store: state.StateStore,
    config: RoutingConfig,
    capabilities: RoutingCapabilityMatrix,
    requested: RouteRequest,
    run_id: str,
    attempt: Callable[[AttemptSpec], AttemptResult],
    *,
    now: datetime | None = None,
    clock: Callable[[], datetime] | None = None,
) -> RouteDecision:
    store = _store(store)
    read_time = _clock(now, clock)
    current_time = read_time()
    run_id = _session_identifier(run_id)
    if (
        not isinstance(config, RoutingConfig)
        or not isinstance(capabilities, RoutingCapabilityMatrix)
        or not callable(attempt)
    ):
        _fail()
    capabilities.require(config, site_key=store.namespace.site_key, now=current_time)
    attempted: list[str] = []
    attempt_records: list[AttemptRecord] = []
    seen_buckets = set()
    last_spec = None
    last_actual = None
    last_session_id = None
    run_key = _state_key("execution", run_id)
    try:
        with store.transaction() as transaction:
            if transaction.get("runs", run_key) is not None:
                _fail()
            candidates = []
            for lane in _lanes(config, requested):
                cursor = transaction.get("cursor", _state_key("cursor", lane))
                candidates.extend(_ordered(config.lanes[lane], cursor))
            transaction.put(
                "runs",
                run_key,
                {
                    "schema": STATE_SCHEMA,
                    "requested": _request_value(requested),
                    "attempts": [],
                    "outcome": "routing",
                },
            )

        for pool_id in candidates:
            if len(attempted) >= config.max_attempts:
                break
            pool = config.pools[pool_id]
            if pool.quota_bucket_id in seen_buckets:
                continue
            seen_buckets.add(pool.quota_bucket_id)
            bucket_key = _state_key("bucket", pool.quota_bucket_id)
            lease_id = None
            reserved_record = None

            with store.transaction() as transaction:
                reserve_epoch = _epoch(read_time())
                current_breaker = _breaker(transaction.get("breaker", bucket_key))
                eligible, reserved = _eligible(
                    current_breaker,
                    reserve_epoch,
                    reserve=True,
                    lease_seconds=config.lease_seconds,
                )
                if not eligible:
                    continue
                transaction.put("breaker", bucket_key, reserved)
                transaction.put(
                    "quota",
                    bucket_key,
                    {
                        "schema": STATE_SCHEMA,
                        "pool_id": pool.pool_id,
                        "status": "reserved",
                        "lease_id": reserved["lease_id"],
                        "updated_at": reserve_epoch,
                    },
                )
                rechecked = _breaker(transaction.get("breaker", bucket_key))
                if rechecked != reserved or not isinstance(reserved["lease_id"], str):
                    _fail()
                lease_id = reserved["lease_id"]
                run = transaction.get("runs", run_key)
                if (
                    not isinstance(run, dict)
                    or run.get("schema") != STATE_SCHEMA
                    or run.get("requested") != _request_value(requested)
                    or not isinstance(run.get("attempts"), list)
                    or run.get("outcome") != "routing"
                ):
                    _fail()
                entries = list(run["attempts"])
                reserved_record = {
                    "lease_id": lease_id,
                    "pool_id": pool.pool_id,
                    "lane": pool.lane,
                    "quota_bucket_id": pool.quota_bucket_id,
                    "resolved": _target(pool),
                    "status": "reserved",
                    "actual": None,
                    "session_id": None,
                    "success": None,
                    "status_code": None,
                    "error_kind": None,
                }
                entries.append(reserved_record)
                transaction.put("runs", run_key, {**run, "attempts": entries})

            spec = _spec(pool)
            result = attempt(spec)
            if not isinstance(result, AttemptResult):
                _fail()
            evidence = capabilities.checks[pool.pool_id].evidence
            if evidence is None:
                _fail()
            actual_mismatch = False
            try:
                _validate_actual(result.actual, evidence, pool)
            except RoutingError:
                actual_mismatch = True

            with store.transaction() as transaction:
                finalize_epoch = _epoch(read_time())
                if finalize_epoch < reserve_epoch:
                    _fail()
                current_breaker = _breaker(transaction.get("breaker", bucket_key))
                if current_breaker != reserved:
                    _fail()
                run = transaction.get("runs", run_key)
                if not isinstance(run, dict) or not isinstance(
                    run.get("attempts"), list
                ):
                    _fail()
                entries = list(run["attempts"])
                if not entries or entries[-1] != reserved_record:
                    _fail()
                if actual_mismatch:
                    entries[-1] = {
                        **entries[-1],
                        "status": "failed_actual_mismatch",
                        "actual": _actual_value(result.actual),
                        "session_id": result.session_id,
                        "success": False,
                        "status_code": result.status_code,
                        "error_kind": "actual_mismatch",
                    }
                    transaction.put("breaker", bucket_key, _breaker(None))
                    transaction.put(
                        "quota",
                        bucket_key,
                        {
                            "schema": STATE_SCHEMA,
                            "pool_id": pool.pool_id,
                            "status": "actual_mismatch",
                            "lease_id": None,
                            "updated_at": finalize_epoch,
                        },
                    )
                    transaction.put(
                        "runs",
                        run_key,
                        {**run, "attempts": entries, "outcome": "actual_mismatch"},
                    )
                    continue_finalize = False
                else:
                    continue_finalize = True
                if continue_finalize:
                    entries[-1] = {
                        **entries[-1],
                        "status": "finalized",
                        "actual": _actual_value(result.actual),
                        "session_id": result.session_id,
                        "success": result.success,
                        "status_code": result.status_code,
                        "error_kind": result.error_kind,
                    }
                    sequence = config.lanes[pool.lane]
                    transaction.put(
                        "cursor",
                        _state_key("cursor", pool.lane),
                        (sequence.index(pool.pool_id) + 1) % len(sequence),
                    )
                    if result.is_structured_429:
                        finalized_breaker = {
                            "schema": STATE_SCHEMA,
                            "state": "OPEN",
                            "reopen_at": finalize_epoch + config.cooldown_seconds,
                            "lease_id": None,
                            "lease_until": 0,
                        }
                    else:
                        finalized_breaker = _breaker(None)
                    transaction.put("breaker", bucket_key, finalized_breaker)
                    transaction.put(
                        "quota",
                        bucket_key,
                        {
                            "schema": STATE_SCHEMA,
                            "pool_id": pool.pool_id,
                            "status": (
                                "rate_limited"
                                if result.is_structured_429
                                else "available"
                            ),
                            "lease_id": None,
                            "updated_at": finalize_epoch,
                        },
                    )
                    transaction.put(
                        "runs",
                        run_key,
                        {
                            **run,
                            "attempts": entries,
                            "outcome": "selected" if result.success else "routing",
                        },
                    )

            if actual_mismatch:
                _fail()

            attempted.append(pool.pool_id)
            last_spec = spec
            last_actual = result.actual
            last_session_id = result.session_id
            attempt_records.append(
                AttemptRecord(
                    spec,
                    result.actual,
                    result.session_id,
                    result.success,
                    result.status_code,
                    result.error_kind,
                )
            )
            if result.success:
                return RouteDecision(
                    "selected",
                    "attempted",
                    requested,
                    spec,
                    result.actual,
                    result.session_id,
                    tuple(attempted),
                    tuple(attempt_records),
                )

        with store.transaction() as transaction:
            run = transaction.get("runs", run_key)
            if not isinstance(run, dict) or run.get("outcome") != "routing":
                _fail()
            transaction.put("runs", run_key, {**run, "outcome": "all_pools_bad"})
        return RouteDecision(
            "all_pools_bad",
            "attempted" if attempted else "not_attempted",
            requested,
            last_spec,
            last_actual,
            last_session_id,
            tuple(attempted),
            tuple(attempt_records),
        )
    except (state.StateError, RoutingError):
        _fail()
    except Exception:  # noqa: BLE001 - callback details must not escape the boundary
        _fail()


@dataclass(frozen=True, slots=True)
class ResumeDecision:
    resume: bool
    reason: str
    binding_id: str | None
    session_id: str | None
    linked_predecessor: str | None


def record_managed_binding(
    store: state.StateStore,
    config: RoutingConfig,
    capabilities: RoutingCapabilityMatrix,
    *,
    binding_id: str,
    pool_id: str,
    session_scope: str,
    session_id: str,
    actual: ActualReport,
    now: datetime | None = None,
) -> None:
    store = _store(store)
    binding_id = _session_identifier(binding_id)
    session_scope = _session_identifier(session_scope)
    session_id = _session_identifier(session_id)
    current = now if now is not None else datetime.now(timezone.utc)
    if (
        not isinstance(config, RoutingConfig)
        or not isinstance(capabilities, RoutingCapabilityMatrix)
        or pool_id not in config.pools
    ):
        _fail()
    capabilities.require(config, site_key=store.namespace.site_key, now=current)
    pool = config.pools[pool_id]
    evidence = capabilities.checks[pool_id].evidence
    if evidence is None:
        _fail()
    _validate_actual(actual, evidence, pool)
    if not _actual_matches_pool(actual, pool):
        _fail()
    value = {
        "schema": STATE_SCHEMA,
        "managed": True,
        "resolved": _target(pool),
        "actual": _actual_value(actual),
        "session_scope": session_scope,
        "session_id": session_id,
        "linked_predecessor": None,
    }
    try:
        with store.transaction() as transaction:
            if transaction.get("runs", _state_key("binding", binding_id)) is not None:
                _fail()
            transaction.put("runs", _state_key("binding", binding_id), value)
    except state.StateError:
        _fail()


def resolve_resume(
    store: state.StateStore,
    config: RoutingConfig,
    capabilities: RoutingCapabilityMatrix,
    *,
    binding_id: str,
    target_pool_id: str,
    session_scope: str,
    authoritative_precheck: Callable[[Mapping[str, object]], bool],
    successor_binding_id: str | None = None,
    interactive: bool = False,
    now: datetime | None = None,
) -> ResumeDecision:
    store = _store(store)
    binding_id = _session_identifier(binding_id)
    session_scope = _session_identifier(session_scope)
    current = now if now is not None else datetime.now(timezone.utc)
    if (
        not isinstance(config, RoutingConfig)
        or not isinstance(capabilities, RoutingCapabilityMatrix)
        or target_pool_id not in config.pools
        or not callable(authoritative_precheck)
        or type(interactive) is not bool
    ):
        _fail()
    capabilities.require(config, site_key=store.namespace.site_key, now=current)
    target = config.pools[target_pool_id]
    key = _state_key("binding", binding_id)

    def decide(binding: object) -> tuple[bool, str]:
        binding = _binding(binding)
        if binding is None:
            return False, "unmanaged"
        try:
            authoritative = authoritative_precheck(_freeze(binding))
        except Exception:  # noqa: BLE001 - precheck details must not escape boundary
            _fail()
        exact = (
            binding.get("resolved") == _target(target)
            and binding.get("actual")
            == _actual_value(
                ActualReport(
                    ActualField("provider", "verified", target.provider),
                    ActualField("model", "verified", target.model),
                    ActualField("api", "verified", target.api),
                    ActualField(
                        "reasoning_effort", "verified", target.reasoning_effort
                    ),
                    ActualField("service_tier", "verified", target.service_tier),
                )
            )
            and binding.get("session_scope") == session_scope
        )
        return (
            (True, "resume")
            if authoritative is True and exact and binding.get("session_id") is not None
            else (False, "successor")
        )

    try:
        if interactive:
            with store.snapshot() as snapshot:
                binding = snapshot.get("runs", key)
                resume, reason = decide(binding)
                return ResumeDecision(
                    resume,
                    reason,
                    binding_id if resume else None,
                    binding.get("session_id") if resume else None,
                    None,
                )
        with store.transaction() as transaction:
            binding = transaction.get("runs", key)
            resume, reason = decide(binding)
            if resume:
                return ResumeDecision(
                    True, reason, binding_id, binding.get("session_id"), None
                )
            if reason == "unmanaged":
                return ResumeDecision(False, reason, None, None, None)
            successor = _session_identifier(successor_binding_id)
            successor_key = _state_key("binding", successor)
            if transaction.get("runs", successor_key) is not None:
                _fail()
            transaction.put(
                "runs",
                successor_key,
                {
                    "schema": STATE_SCHEMA,
                    "managed": True,
                    "resolved": _target(target),
                    "actual": None,
                    "session_scope": session_scope,
                    "session_id": None,
                    "linked_predecessor": binding_id,
                },
            )
            return ResumeDecision(False, reason, successor, None, binding_id)
    except (state.StateError, RoutingError):
        _fail()


def attach_successor_session(
    store: state.StateStore,
    config: RoutingConfig,
    capabilities: RoutingCapabilityMatrix,
    *,
    binding_id: str,
    predecessor_binding_id: str,
    session_id: str,
    actual: ActualReport,
    authoritative_precheck: Callable[[Mapping[str, object]], bool],
    now: datetime | None = None,
) -> None:
    store = _store(store)
    binding_id = _session_identifier(binding_id)
    predecessor_binding_id = _session_identifier(predecessor_binding_id)
    session_id = _session_identifier(session_id)
    current = now if now is not None else datetime.now(timezone.utc)
    if (
        not isinstance(config, RoutingConfig)
        or not isinstance(capabilities, RoutingCapabilityMatrix)
        or not callable(authoritative_precheck)
    ):
        _fail()
    capabilities.require(config, site_key=store.namespace.site_key, now=current)
    try:
        with store.transaction() as transaction:
            successor = _binding(
                transaction.get("runs", _state_key("binding", binding_id))
            )
            predecessor = _binding(
                transaction.get("runs", _state_key("binding", predecessor_binding_id))
            )
            if (
                successor is None
                or predecessor is None
                or successor.get("linked_predecessor") != predecessor_binding_id
                or successor.get("session_id") is not None
                or successor.get("actual") is not None
                or predecessor.get("session_id") is None
            ):
                _fail()
            resolved = successor["resolved"]
            pool_id = resolved["pool_id"]
            if pool_id not in config.pools or resolved != _target(
                config.pools[pool_id]
            ):
                _fail()
            evidence = capabilities.checks[pool_id].evidence
            if evidence is None:
                _fail()
            _validate_actual(actual, evidence, config.pools[pool_id])
            if not _actual_matches_pool(actual, config.pools[pool_id]):
                _fail()
            try:
                authoritative = authoritative_precheck(
                    _freeze(
                        {
                            "predecessor": predecessor,
                            "successor": successor,
                            "actual": _actual_value(actual),
                            "proposed_session_id": session_id,
                        }
                    )
                )
            except Exception:  # noqa: BLE001 - precheck details stay fixed-error
                _fail()
            if authoritative is not True:
                _fail()
            transaction.put(
                "runs",
                _state_key("binding", binding_id),
                {
                    **successor,
                    "actual": _actual_value(actual),
                    "session_id": session_id,
                },
            )
    except (state.StateError, RoutingError):
        _fail()
