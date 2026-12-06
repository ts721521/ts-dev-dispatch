"""ZCode host wiring; machine-specific values enter through environment variables."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
import sys

def _ensure_import_paths() -> None:
    """Make sibling scripts (and repo src) importable under ``python -I`` (#96)."""
    scripts = Path(__file__).resolve().parent
    ordered: list[Path] = [scripts]
    for parent in scripts.parents:
        candidate = parent / "src"
        if (candidate / "mb_dispatch_core").is_dir():
            ordered.append(candidate)
            break
    for path in ordered:
        text = str(path)
        if text not in sys.path:
            sys.path.insert(0, text)


_ensure_import_paths()

import api  # noqa: E402

ERROR = "native host adapter failed"
_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")


class HostAdapterError(RuntimeError):
    pass


def _required(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise HostAdapterError(ERROR) from None
    return value


def _trusted_origin(value: str) -> bool:
    parsed = urllib.parse.urlsplit(value)
    if parsed.username or parsed.password or not parsed.hostname:
        return False
    if parsed.scheme == "https":
        return True
    if parsed.scheme != "http":
        return False
    try:
        address = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        return False
    return address.is_private or address.is_loopback


@dataclass(frozen=True, slots=True)
class SiteTransport:
    base_url: str
    token: str
    opener: object = urllib.request.urlopen

    def __post_init__(self) -> None:
        if (
            not _trusted_origin(self.base_url)
            or not self.token
            or not callable(self.opener)
        ):
            raise HostAdapterError(ERROR) from None

    def __call__(self, operation: api.ApiRequest) -> tuple[int, object]:
        payload = dict(operation.payload) if operation.payload is not None else None
        if (
            payload is not None
            and operation.idempotency_key
            and isinstance(payload.get("body"), str)
        ):
            payload["body"] += f"\n\n<!-- mb-dispatch:{operation.idempotency_key} -->"
        data = None if payload is None else json.dumps(payload).encode()
        request = urllib.request.Request(
            self.base_url.rstrip("/") + operation.path,
            data=data,
            method=operation.method,
            headers={
                "Authorization": "token " + self.token,
                "Accept": "application/json",
            },
        )
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with self.opener(request, timeout=30) as response:
                raw = response.read()
                return response.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as failure:
            raw = failure.read()
            return failure.code, json.loads(raw) if raw else {}
        except Exception:  # noqa: BLE001 - transport boundary masks network failures
            raise HostAdapterError(ERROR) from None

    def reconcile(self, operation: api.ApiRequest) -> tuple[int, object] | None:
        if operation.method != "POST" or not operation.path.endswith("/comments"):
            return None
        marker = f"<!-- mb-dispatch:{operation.idempotency_key} -->"
        status, body = self(api.ApiRequest("GET", operation.path + "?limit=50"))
        if status != 200 or not isinstance(body, list):
            return None
        found = next(
            (item for item in body if marker in str(item.get("body", ""))), None
        )
        return (200, found) if found is not None else None


def default_api_client() -> api.ApiClient:
    from mb_dispatch_core import identity, state

    base = _required("MB_DISPATCH_API_BASE")
    site_url = _required("MB_DISPATCH_SITE_URL")
    repository = _required("MB_DISPATCH_REPO")
    if _REPO.fullmatch(repository) is None or not _trusted_origin(site_url):
        raise HostAdapterError(ERROR) from None
    if urllib.parse.urlsplit(base).netloc != urllib.parse.urlsplit(site_url).netloc:
        raise HostAdapterError(ERROR) from None
    site = identity.parse_site_identity(site_url, platform="zcode")
    namespace = identity.derive_consumer_namespaces(site, "state-v1")["state"]
    state_root = Path(_required("MB_DISPATCH_STATE_ROOT"))
    if not state_root.is_absolute():
        raise HostAdapterError(ERROR) from None
    store = state.StateStore.open(state_root, namespace)
    transport = SiteTransport(base, _required("MB_DISPATCH_TOKEN"))
    return api.ApiClient(
        transport,
        repository,
        _required("MB_DISPATCH_OPERATION_ID"),
        store,
        transport.reconcile,
    )


def route_launcher(spec: object, context: object) -> object:
    from mb_dispatch_core import provider_routing

    if (
        not isinstance(spec, provider_routing.AttemptSpec)
        or getattr(context, "platform", None) != "zcode"
        or not isinstance(getattr(context, "worktree", None), Path)
    ):
        raise HostAdapterError(ERROR) from None
    try:
        completed = subprocess.run(
            spec.argv,
            cwd=context.worktree,
            text=True,
            capture_output=True,
            timeout=3600,
            check=False,
            env={
                **os.environ,
                "MB_DISPATCH_PLATFORM": "zcode",
                "MB_DISPATCH_SITE_KEY": context.site_key,
            },
        )
        reported = json.loads(completed.stdout.splitlines()[-1])
    except Exception:  # noqa: BLE001 - worker output is an untrusted process boundary
        reported = {}

    def field(name: str) -> provider_routing.ActualField:
        value = reported.get(name) if isinstance(reported, dict) else None
        if value == getattr(spec, name):
            return provider_routing.ActualField(name, "verified", value)
        return provider_routing.ActualField(name, "not_reported")

    names = ("provider", "model", "api", "reasoning_effort", "service_tier")
    actual = provider_routing.ActualReport(*(field(name) for name in names))
    session_id = reported.get("session_id") if isinstance(reported, dict) else None
    success = (
        completed.returncode == 0
        and isinstance(session_id, str)
        and all(getattr(actual, name).status == "verified" for name in names)
    )
    return provider_routing.AttemptResult(
        success,
        200 if success else 500,
        "none" if success else "other",
        actual,
        session_id if isinstance(session_id, str) else None,
    )
