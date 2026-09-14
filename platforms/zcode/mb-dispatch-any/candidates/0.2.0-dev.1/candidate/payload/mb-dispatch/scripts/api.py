"""Small injectable API boundary for the ZCode dispatcher."""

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

ERROR = "generic API request failed"
_METHODS = frozenset({"GET", "POST", "PATCH", "PUT", "DELETE"})


class GenericApiError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ApiRequest:
    method: str
    path: str
    payload: Mapping[str, object] | None
    idempotency_key: str | None


Transport = Callable[[ApiRequest], tuple[int, object]]
Reconcile = Callable[[ApiRequest], tuple[int, object] | None]
_FACTORY = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*:[A-Za-z_][A-Za-z0-9_]*\Z")


@dataclass(frozen=True, slots=True)
class CloseoutBackend:
    precheck: Callable[[int, str], Mapping[str, object]]
    local_merge: Callable[[str, Mapping[str, str]], Mapping[str, object]]
    verify: Callable[[int, str, str], bool]


def _mutation_key(method: str, path: str, payload: Mapping[str, object] | None,
                  operation_id: str) -> str:
    encoded = json.dumps(
        {"method": method, "path": path, "payload": payload, "operation_id": operation_id},
        ensure_ascii=True,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("ascii")
    return "mb-dispatch-" + hashlib.sha256(encoded).hexdigest()


def _request(
    transport: Transport,
    method: str,
    path: str,
    *,
    payload: Mapping[str, object] | None = None,
    idempotency_key: str | None = None,
    store: object | None = None,
    reconcile: Reconcile | None = None,
    operation_id: str | None = None,
) -> tuple[int, object]:
    """Execute through an authenticated host transport.

    Mutations receive a deterministic retry key; reads skip hashing entirely.
    """
    normalized = method.upper() if isinstance(method, str) else ""
    if (
        not callable(transport)
        or normalized not in _METHODS
        or not isinstance(path, str)
        or not path.startswith("/")
        or "\x00" in path
        or (payload is not None and not isinstance(payload, Mapping))
        or (idempotency_key is not None and (not isinstance(idempotency_key, str) or not idempotency_key))
    ):
        raise GenericApiError(ERROR) from None
    if normalized != "GET" and store is not None and (
            not isinstance(operation_id, str) or not operation_id):
        raise GenericApiError(ERROR) from None
    if normalized != "GET" and idempotency_key is None:
        try:
            idempotency_key = _mutation_key(normalized, path, payload, operation_id or "untracked")
        except (TypeError, ValueError, RecursionError):
            raise GenericApiError(ERROR) from None
    operation = ApiRequest(normalized, path, payload, idempotency_key)
    key = f"api/{idempotency_key}" if idempotency_key else None
    if key is not None and store is not None:
        try:
            with store.transaction() as transaction:
                previous = transaction.get("runs", key)
                if previous is None:
                    intent = _journal("intent", operation)
                    transaction.put("runs", key, intent)
                    transaction.append("runs", key, "api-intent", intent)
        except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
            raise GenericApiError(ERROR) from None
        if previous is not None:
            expected_digest = _journal("intent", operation)["request_sha256"]
            if (not isinstance(previous, Mapping)
                    or previous.get("request_sha256") != expected_digest):
                raise GenericApiError(ERROR) from None
            if not callable(reconcile):
                raise GenericApiError(ERROR) from None
            try:
                recovered = reconcile(operation)
            except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
                raise GenericApiError(ERROR) from None
            if recovered is not None:
                response = _valid_response(recovered)
                _record(store, key, "api-result", _journal("result", operation, response))
                return response
            # Another process owns this intent.  An absent remote marker is an
            # unresolved outcome, never permission to repeat the side effect.
            raise GenericApiError(ERROR) from None
    try:
        response = transport(operation)
    except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
        if key is not None and store is not None:
            _record(store, key, "api-unknown", _journal("unknown", operation))
        raise GenericApiError(ERROR) from None
    if (
        not isinstance(response, tuple)
        or len(response) != 2
        or type(response[0]) is not int
        or not 100 <= response[0] <= 599
    ):
        raise GenericApiError(ERROR) from None
    response = _valid_response(response)
    if key is not None and store is not None:
        _record(store, key, "api-result", _journal("result", operation, response))
    return response


def request(*args: object, **kwargs: object) -> tuple[int, object]:
    """Public boundary that never retains a transport/store exception context."""
    try:
        return _request(*args, **kwargs)
    except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
        failed = True
    if failed:
        raise GenericApiError(ERROR) from None
    raise GenericApiError(ERROR) from None


def _valid_response(response: object) -> tuple[int, object]:
    if (not isinstance(response, tuple) or len(response) != 2
            or type(response[0]) is not int or not 100 <= response[0] <= 599):
        raise GenericApiError(ERROR) from None
    return response


def _journal(state: str, operation: ApiRequest,
             response: tuple[int, object] | None = None) -> dict[str, object]:
    digest = hashlib.sha256(json.dumps({"method": operation.method, "path": operation.path,
        "payload": operation.payload}, ensure_ascii=True, allow_nan=False, sort_keys=True,
        separators=(",", ":")).encode("ascii")).hexdigest()
    value: dict[str, object] = {"state": state, "request_sha256": digest,
                                "remote_marker": operation.idempotency_key}
    if response is not None:
        value["status"] = response[0]
        body = response[1]
        if isinstance(body, Mapping):
            remote_id = body.get("id", body.get("number", body.get("sha")))
            if isinstance(remote_id, (str, int)) and not isinstance(remote_id, bool):
                value["remote_id"] = remote_id
    return value


def _record(store: object, key: str, event: str, value: dict[str, object]) -> None:
    try:
        with store.transaction() as transaction:
            transaction.put("runs", key, value)
            transaction.append("runs", key, event, value)
    except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
        raise GenericApiError(ERROR) from None


@dataclass(frozen=True, slots=True)
class ApiClient:
    transport: Transport
    repository: str = ""
    store: object | None = None
    reconcile: Reconcile | None = None
    closeout: CloseoutBackend | None = None
    operation_id: str | None = None

    def get(self, path: str) -> tuple[int, object]:
        return request(self.transport, "GET", path)

    def mutate(
        self,
        method: str,
        path: str,
        payload: Mapping[str, object] | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> tuple[int, object]:
        return request(
            self.transport, method, path, payload=payload,
            idempotency_key=idempotency_key, store=self.store,
            reconcile=self.reconcile,
            operation_id=self.operation_id,
        )

    def close(self) -> None:
        closer = getattr(self.store, "close", None)
        if callable(closer):
            try:
                closer()
            except Exception:  # noqa: BLE001 - close boundary redacts store details
                raise GenericApiError(ERROR) from None

    def label_id(self, name: str) -> int:
        status, labels = self.get(f"/repos/{self.repository}/labels?limit=100")
        if status != 200 or not isinstance(labels, list):
            raise GenericApiError(ERROR) from None
        value = next((item.get("id") for item in labels
                      if isinstance(item, Mapping) and item.get("name") == name), None)
        if type(value) is not int:
            raise GenericApiError(ERROR) from None
        return value

    def set_state_label(self, number: int | str, name: str) -> tuple[int, object]:
        wanted = self.label_id(name)
        status, issue = self.get(f"/repos/{self.repository}/issues/{number}")
        if status != 200 or not isinstance(issue, Mapping) or not isinstance(issue.get("labels"), list):
            raise GenericApiError(ERROR) from None
        kept = [item.get("id") for item in issue["labels"]
                if isinstance(item, Mapping) and not str(item.get("name", "")).startswith("S-")
                and type(item.get("id")) is int]
        return self.mutate("PUT", f"/repos/{self.repository}/issues/{number}/labels",
                           {"labels": [*kept, wanted]})


def _accept_args(values: list[str]) -> tuple[int, str, str, str, dict[str, str], str]:
    positional, resolves, adjudication = [], {}, ""
    index = 0
    while index < len(values):
        item = values[index]
        if item in {"--resolve", "--adjudicate"}:
            if index + 1 >= len(values) or "=" not in values[index + 1]:
                raise GenericApiError(ERROR) from None
            key, value = values[index + 1].split("=", 1)
            if item == "--resolve":
                if not key or value not in {"ours", "theirs", "keep-both"}:
                    raise GenericApiError(ERROR) from None
                resolves[key] = value
            elif key not in {"8", "⑧"} or not value:
                raise GenericApiError(ERROR) from None
            else:
                adjudication = value
            index += 2
        else:
            positional.append(item); index += 1
    if len(positional) != 4 or not positional[0].isdigit() or int(positional[0]) < 1:
        raise GenericApiError(ERROR) from None
    return int(positional[0]), positional[1], positional[2], positional[3], resolves, adjudication


def accept(client: ApiClient, values: list[str]) -> tuple[int, object]:
    """Minimal closeout state machine preserving the legacy observable contract."""
    number, head, title, review, resolves, adjudication = _accept_args(values)
    if client.store is None or client.reconcile is None or client.closeout is None:
        raise GenericApiError(ERROR) from None
    try:
        meta = client.closeout.precheck(number, head)
    except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
        raise GenericApiError(ERROR) from None
    red_items = meta.get("red_items") if isinstance(meta, Mapping) else None
    red = bool(meta.get("red")) if isinstance(meta, Mapping) else True
    adjudicated = red and bool(adjudication) and isinstance(red_items, (list, tuple)) and bool(red_items) and all(
        str(item).startswith("⑧") for item in red_items)
    if red and not adjudicated:
        raise GenericApiError(ERROR) from None
    if meta.get("chain") == "全链" and (meta.get("t3_bound") != "match" or not any(
            line.lstrip().startswith(">") for line in review.splitlines())):
        raise GenericApiError(ERROR) from None
    binding = {"head": head, "title": title, "review_sha256": hashlib.sha256(review.encode()).hexdigest()}
    state_key = f"accept/{number}"
    try:
        with client.store.transaction() as transaction:
            previous = transaction.get("runs", state_key)
            if previous is not None and previous.get("binding") != binding:
                raise GenericApiError(ERROR) from None
            transaction.put("runs", state_key, {"state": "intent", "binding": binding})
            transaction.append("runs", state_key, "accept-intent", binding)
    except GenericApiError:
        raise
    except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
        raise GenericApiError(ERROR) from None
    base = f"/repos/{client.repository}"
    status, pulls = client.get(f"{base}/pulls?state=open&limit=50")
    if status != 200 or not isinstance(pulls, list):
        raise GenericApiError(ERROR) from None
    pull = next((item for item in pulls if isinstance(item, dict) and
                 isinstance(item.get("head"), dict) and item["head"].get("ref") == head), None)
    if pull is None:
        status, pull = client.mutate("POST", f"{base}/pulls",
            {"head": head, "base": "main", "title": title, "body": review})
    if status not in {200, 201} or not isinstance(pull, dict) or type(pull.get("number")) is not int:
        raise GenericApiError(ERROR) from None
    pull_number = pull["number"]
    merge_status, merge_body = client.mutate("POST", f"{base}/pulls/{pull_number}/merge", {"Do": "rebase"})
    method, commit = "rebase", str(merge_body.get("sha", "")) if isinstance(merge_body, dict) else ""
    fallback_codes = {405, 409, 422}
    conflict_kinds = {"not_mergeable", "merge_conflict", "conflict"}
    fallback = merge_status in fallback_codes and (
        merge_status in {405, 409} or isinstance(merge_body, Mapping)
        and merge_body.get("error_kind") in conflict_kinds)
    if merge_status not in {200, 201} and not fallback:
        raise GenericApiError(ERROR) from None
    if fallback:
        try:
            local = client.closeout.local_merge(head, resolves)
        except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
            raise GenericApiError(ERROR) from None
        method, commit = "local-merge", str(local.get("commit", ""))
    if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        raise GenericApiError(ERROR) from None
    try:
        verified = client.closeout.verify(number, head, commit)
    except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
        raise GenericApiError(ERROR) from None
    if verified is not True:
        raise GenericApiError(ERROR) from None
    closing = review + f"\n\n（审查 ACCEPT，PR #{pull_number} 已以 {method} 方式合入 main。本单关闭。）"
    if adjudicated:
        closing += f"\n\n⚠ ⑧ 渲染物取证经调度席 inline 裁定放行（--adjudicate 8={adjudication}）"
    for response in (
        client.set_state_label(number, "S-已合"),
        client.mutate("POST", f"{base}/issues/{number}/comments", {"body": closing}),
        client.mutate("PATCH", f"{base}/issues/{number}", {"state": "closed"}),
    ):
        if response[0] not in {200, 201}:
            raise GenericApiError(ERROR) from None
    result = {"issue": number, "pull": pull_number, "method": method, "commit": commit}
    _record(client.store, state_key, "accept-result", {"state": "result", "binding": binding, "result": result})
    return 200, result


def _load_client() -> ApiClient:
    reference = os.environ.get("MB_DISPATCH_API_FACTORY", "")
    if not reference:
        reference = "host_adapter:default_api_client"
    if _FACTORY.fullmatch(reference) is None:
        raise GenericApiError(ERROR) from None
    module_name, function_name = reference.split(":", 1)
    try:
        client = getattr(importlib.import_module(module_name), function_name)()
    except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
        raise GenericApiError(ERROR) from None
    if (not callable(getattr(client, "get", None)) or not callable(getattr(client, "mutate", None))
            or not isinstance(getattr(client, "repository", None), str)):
        raise GenericApiError(ERROR) from None
    return client


def main(argv: list[str] | None = None, *, client: ApiClient | None = None,
         output: Callable[[str], None] = print) -> int:
    parser = argparse.ArgumentParser(prog="api.py")
    sub = parser.add_subparsers(dest="command", required=True); sub.add_parser("board")
    issue = sub.add_parser("issue"); issue.add_argument("title"); issue.add_argument("body")
    for name in ("comment", "label"):
        command = sub.add_parser(name); command.add_argument("number"); command.add_argument("value")
    for name in ("close", "merge"):
        command = sub.add_parser(name); command.add_argument("number")
    comments = sub.add_parser("comments"); comments.add_argument("number"); comments.add_argument("count", nargs="?", type=int, default=2)
    pr = sub.add_parser("pr"); pr.add_argument("head"); pr.add_argument("title"); pr.add_argument("body")
    accept_parser = sub.add_parser("accept")
    for field in ("number", "head", "title", "review"):
        accept_parser.add_argument(field)
    accept_parser.add_argument("--resolve", action="append", default=[])
    accept_parser.add_argument("--adjudicate", action="append", default=[])
    args = parser.parse_args(argv)
    if client is None:
        client = _load_client()
    if not client.repository:
        raise GenericApiError(ERROR) from None
    if args.command == "accept":
        values = [args.number, args.head, args.title, args.review]
        for value in args.resolve:
            values.extend(("--resolve", value))
        for value in args.adjudicate:
            values.extend(("--adjudicate", value))
        response = accept(client, values)
        output(f"issue #{args.number} closed")
        return 0
    base = f"/repos/{client.repository}"
    if args.command == "board":
        label_status, labels = client.get(f"{base}/labels?limit=100")
        response = client.get(f"{base}/issues?state=all&type=issues&limit=50")
        if label_status != 200 or not isinstance(labels, list) or not isinstance(response[1], list):
            raise GenericApiError(ERROR) from None
        names = {item["id"]: item["name"] for item in labels if isinstance(item, Mapping)}
        groups: dict[str, list[str]] = {}
        for issue_item in response[1]:
            issue_labels = [item.get("name") if isinstance(item, Mapping) else names.get(item, str(item))
                            for item in issue_item.get("labels", [])]
            state_name = next((item for item in issue_labels if str(item).startswith("S-")), "S-未标")
            groups.setdefault(str(state_name), []).append(
                f"#{issue_item['number']} {issue_item['title']} "
                f"[{'/'.join(str(item) for item in issue_labels if not str(item).startswith('S-'))}]"
                f"{' [CLOSED]' if issue_item.get('state') != 'open' else ''}")
        for state_name in sorted(groups):
            output(f"\n== {state_name} ==")
            for line in groups[state_name]: output("  " + line)
    elif args.command == "issue":
        response = client.mutate("POST", f"{base}/issues", {"title": args.title, "body": args.body, "labels": [client.label_id("S-排队")]})
        number = response[1].get("number") if isinstance(response[1], Mapping) else None
        output(f"issue #{number} ({response[0]}) {response[1].get('html_url', '') if isinstance(response[1], Mapping) else ''}")
        if isinstance(number, int) and response[0] in {200, 201}:
            filled = args.body
            for token in ("t<issue号>", "t<本单号>", "t<N>"):
                filled = filled.replace(token, f"t{number}")
            if filled != args.body:
                client.mutate("PATCH", f"{base}/issues/{number}", {"body": filled})
                output(f"issue #{number} body 占位符已回填为 t{number}（二次 PATCH）")
    elif args.command == "comment": response = client.mutate("POST", f"{base}/issues/{args.number}/comments", {"body": args.value})
    elif args.command == "label": response = client.set_state_label(args.number, args.value)
    elif args.command == "close": response = client.mutate("PATCH", f"{base}/issues/{args.number}", {"state": "closed"})
    elif args.command == "comments": response = client.get(f"{base}/issues/{args.number}/comments?limit={args.count}")
    elif args.command == "pr": response = client.mutate("POST", f"{base}/pulls", {"head": args.head, "base": "main", "title": args.title, "body": args.body})
    else: response = client.mutate("POST", f"{base}/pulls/{args.number}/merge", {"Do": "rebase"})
    if args.command == "comment": output(f"comment -> #{args.number} ({response[0]})")
    elif args.command == "close": output(f"close #{args.number} ({response[0]})")
    elif args.command == "pr": output(f"PR #{response[1].get('number') if isinstance(response[1], Mapping) else None} ({response[0]})")
    elif args.command == "merge":
        message = response[1].get("message", "") if isinstance(response[1], Mapping) else ""
        output(f"merge PR #{args.number} ({response[0]}) {message}")
    elif args.command == "label":
        values = [item.get("name") for item in response[1]] if isinstance(response[1], list) else response[1]
        output(f"issue #{args.number} labels -> {values}")
    elif args.command == "comments":
        shown = response[1][-max(args.count, 1):] if isinstance(response[1], list) else []
        for item in shown:
            output(f"===== [{str(item.get('created_at', ''))[11:16]}] {item.get('user', {}).get('login', '')} =====")
            output(str(item.get("body", ""))[:700])
        if not shown: output("（无评论）")
    return 0 if 200 <= response[0] < 300 else 1


if __name__ == "__main__":
    if any(value in {"-h", "--help"} for value in sys.argv[1:]):
        raise SystemExit(main())
    active_client = None
    try:
        active_client = _load_client()
        raise SystemExit(main(client=active_client))
    except GenericApiError:
        print(ERROR, file=sys.stderr)
        raise SystemExit(2) from None
    finally:
        if active_client is not None:
            active_client.close()
