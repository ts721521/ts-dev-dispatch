"""Small Gitea API boundary for the ZCode dispatcher."""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass

ERROR = "native API request failed"
_FACTORY = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*:[A-Za-z_][A-Za-z0-9_]*\Z")
_METHODS = frozenset({"GET", "POST", "PATCH", "PUT", "DELETE"})


class NativeApiError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ApiRequest:
    method: str
    path: str
    payload: Mapping[str, object] | None = None
    idempotency_key: str | None = None


def _key(
    method: str, path: str, payload: Mapping[str, object] | None, operation_id: str
) -> str:
    raw = json.dumps(
        {
            "method": method,
            "path": path,
            "payload": payload,
            "operation_id": operation_id,
        },
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return "mb-dispatch-" + hashlib.sha256(raw).hexdigest()


def request(
    transport: Callable[[ApiRequest], tuple[int, object]],
    method: str,
    path: str,
    *,
    payload: Mapping[str, object] | None = None,
    store: object | None = None,
    reconcile: Callable[[ApiRequest], tuple[int, object] | None] | None = None,
    operation_id: str | None = None,
) -> tuple[int, object]:
    """Send one request; repeated mutations reconcile instead of repeating."""
    normalized = method.upper() if isinstance(method, str) else ""
    if (
        not callable(transport)
        or normalized not in _METHODS
        or not isinstance(path, str)
        or not path.startswith("/")
        or "\0" in path
        or (payload is not None and not isinstance(payload, Mapping))
    ):
        raise NativeApiError(ERROR) from None

    mutation_key = None
    if normalized != "GET":
        if not operation_id:
            raise NativeApiError(ERROR) from None
        mutation_key = _key(normalized, path, payload, operation_id)
    operation = ApiRequest(normalized, path, payload, mutation_key)

    try:
        if mutation_key and store is not None:
            record_key = f"api/{mutation_key}"
            with store.transaction() as transaction:
                previous = transaction.get("runs", record_key)
                if previous is None:
                    transaction.put("runs", record_key, {"state": "intent"})
            if previous is not None:
                recovered = reconcile(operation) if callable(reconcile) else None
                if recovered is None:
                    raise NativeApiError(ERROR)
                return _response(recovered)
        response = _response(transport(operation))
        if mutation_key and store is not None:
            with store.transaction() as transaction:
                transaction.put(
                    "runs",
                    f"api/{mutation_key}",
                    {"state": "result", "status": response[0]},
                )
        return response
    except NativeApiError:
        raise
    except Exception:  # noqa: BLE001 - fixed API boundary masks host failures
        raise NativeApiError(ERROR) from None


def _response(value: object) -> tuple[int, object]:
    if (
        not isinstance(value, tuple)
        or len(value) != 2
        or type(value[0]) is not int
        or not 100 <= value[0] <= 599
    ):
        raise NativeApiError(ERROR) from None
    return value


@dataclass(frozen=True, slots=True)
class ApiClient:
    transport: Callable[[ApiRequest], tuple[int, object]]
    repository: str
    operation_id: str
    store: object | None = None
    reconcile: Callable[[ApiRequest], tuple[int, object] | None] | None = None

    def get(self, path: str) -> tuple[int, object]:
        return request(self.transport, "GET", path)

    def mutate(
        self, method: str, path: str, payload: Mapping[str, object] | None = None
    ) -> tuple[int, object]:
        return request(
            self.transport,
            method,
            path,
            payload=payload,
            store=self.store,
            reconcile=self.reconcile,
            operation_id=self.operation_id,
        )

    def label_id(self, name: str) -> int:
        status, labels = self.get(f"/repos/{self.repository}/labels?limit=100")
        value = (
            next(
                (
                    item.get("id")
                    for item in labels
                    if isinstance(item, Mapping) and item.get("name") == name
                ),
                None,
            )
            if status == 200 and isinstance(labels, list)
            else None
        )
        if type(value) is not int:
            raise NativeApiError(ERROR) from None
        return value

    def close(self) -> None:
        closer = getattr(self.store, "close", None)
        if callable(closer):
            closer()


def _load_client() -> ApiClient:
    reference = os.environ.get(
        "MB_DISPATCH_API_FACTORY", "host_adapter:default_api_client"
    )
    if _FACTORY.fullmatch(reference) is None:
        raise NativeApiError(ERROR) from None
    module_name, function_name = reference.split(":", 1)
    try:
        client = getattr(importlib.import_module(module_name), function_name)()
    except Exception:  # noqa: BLE001 - factory boundary masks import and host failures
        raise NativeApiError(ERROR) from None
    if not isinstance(client, ApiClient):
        raise NativeApiError(ERROR) from None
    return client


def main(argv: list[str] | None = None, *, client: ApiClient | None = None) -> int:
    parser = argparse.ArgumentParser(prog="api.py")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("board")
    for name in ("comment", "label"):
        command = commands.add_parser(name)
        command.add_argument("number")
        command.add_argument("value")
    close = commands.add_parser("close")
    close.add_argument("number")
    # Parse before any factory/network load so ``api.py --help`` stays offline (#98).
    args = parser.parse_args(argv)
    active = client
    owned = False
    if active is None:
        active = _load_client()
        owned = True
    try:
        base = f"/repos/{active.repository}"
        if args.command == "board":
            status, body = active.get(f"{base}/issues?state=all&type=issues&limit=50")
        elif args.command == "comment":
            status, body = active.mutate(
                "POST", f"{base}/issues/{args.number}/comments", {"body": args.value}
            )
        elif args.command == "label":
            status, body = active.mutate(
                "PUT",
                f"{base}/issues/{args.number}/labels",
                {"labels": [active.label_id(args.value)]},
            )
        else:
            status, body = active.mutate(
                "PATCH", f"{base}/issues/{args.number}", {"state": "closed"}
            )
        print(json.dumps({"status": status, "body": body}, ensure_ascii=False))
        return 0 if 200 <= status < 300 else 1
    finally:
        if owned:
            active.close()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except NativeApiError:
        print(ERROR, file=sys.stderr)
        raise SystemExit(2) from None
