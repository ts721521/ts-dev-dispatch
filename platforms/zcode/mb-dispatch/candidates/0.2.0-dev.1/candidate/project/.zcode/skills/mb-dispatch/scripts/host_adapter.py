"""Native production host wiring; all site-specific values enter via environment."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import api
import spawn

from mb_dispatch_core import identity, provider_routing, state

ERROR = "native host adapter failed"
_REPO = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
_CRITERION = re.compile(r"^\s*-\s*\[[ xX]\]\s+(.+?)\s*$")


class HostAdapterError(RuntimeError):
    pass


def _required(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise HostAdapterError(ERROR) from None
    return value


def _root(name: str) -> Path:
    value = Path(_required(name))
    if not value.is_absolute() or not value.is_dir():
        raise HostAdapterError(ERROR) from None
    return value.resolve(strict=True)


@dataclass(frozen=True, slots=True)
class HttpsTransport:
    base_url: str
    token: str
    opener: object = urllib.request.urlopen

    def __post_init__(self) -> None:
        if not self.base_url.startswith("https:" + "//") or not self.token or not callable(self.opener):
            raise HostAdapterError(ERROR) from None

    def __call__(self, operation: api.ApiRequest) -> tuple[int, object]:
        payload = dict(operation.payload) if operation.payload is not None else None
        if payload is not None and operation.idempotency_key and isinstance(payload.get("body"), str):
            payload["body"] += f"\n\n<!-- mb-dispatch:{operation.idempotency_key} -->"
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(self.base_url.rstrip("/") + operation.path,
            data=data, method=operation.method)
        request.add_header("Authorization", "token " + self.token)
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json; charset=utf-8")
        if operation.idempotency_key:
            request.add_header("Idempotency-Key", operation.idempotency_key)
        try:
            with self.opener(request, timeout=30) as response:
                raw = response.read()
                return response.status, json.loads(raw.decode("utf-8")) if raw else {}
        except urllib.error.HTTPError as failure:
            try:
                raw = failure.read()
                return failure.code, json.loads(raw.decode("utf-8")) if raw else {}
            except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
                return failure.code, {}
        except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
            raise HostAdapterError(ERROR) from None

    def reconcile(self, operation: api.ApiRequest) -> tuple[int, object] | None:
        """Resolve an unknown mutation by its marker or observable remote state."""
        try:
            if operation.method == "POST" and operation.path.endswith("/merge"):
                status, body = self(api.ApiRequest("GET", operation.path.removesuffix("/merge"), None, None))
                if status == 200 and isinstance(body, dict) and body.get("merged") is True:
                    return 200, {"sha": body.get("merge_commit_sha", "")}
                return None
            if operation.method in {"PATCH", "PUT"} and "/issues/" in operation.path:
                target = operation.path.removesuffix("/labels")
                status, body = self(api.ApiRequest("GET", target, None, None))
                labels = body.get("labels") if isinstance(body, dict) else None
                remote_label_ids = sorted(item.get("id") for item in labels
                                          if isinstance(item, dict) and type(item.get("id")) is int) \
                    if isinstance(labels, list) else None
                expected_labels = operation.payload.get("labels") if operation.payload else None
                state_matches = (operation.payload and "state" in operation.payload
                                 and operation.payload.get("state") == body.get("state"))
                labels_match = (isinstance(expected_labels, list)
                                and sorted(expected_labels) == remote_label_ids)
                if status == 200 and isinstance(body, dict) and (state_matches or labels_match):
                    return 200, body
                return None
            if operation.method == "POST" and operation.idempotency_key:
                collection = operation.path
                if collection.endswith("/comments"):
                    marker = f"<!-- mb-dispatch:{operation.idempotency_key} -->"
                    status, body = self(api.ApiRequest("GET", collection + "?limit=50", None, None))
                    if status == 200 and isinstance(body, list):
                        found = next((item for item in body if marker in str(item.get("body", ""))), None)
                        return (200, found) if found is not None else None
                if collection.endswith("/pulls") and operation.payload:
                    marker = f"<!-- mb-dispatch:{operation.idempotency_key} -->"
                    status, body = self(api.ApiRequest("GET", collection + "?state=all&limit=50", None, None))
                    if status == 200 and isinstance(body, list):
                        found = next((item for item in body if isinstance(item, dict) and
                                      item.get("head", {}).get("ref") == operation.payload.get("head") and
                                      item.get("title") == operation.payload.get("title") and
                                      marker in str(item.get("body", ""))), None)
                        return (200, found) if found is not None else None
                if collection.endswith("/issues") and operation.payload:
                    marker = f"<!-- mb-dispatch:{operation.idempotency_key} -->"
                    status, body = self(api.ApiRequest("GET", collection + "?state=all&limit=50", None, None))
                    if status == 200 and isinstance(body, list):
                        found = next((item for item in body if isinstance(item, dict)
                                      and item.get("title") == operation.payload.get("title")
                                      and marker in str(item.get("body", ""))), None)
                        return (200, found) if found is not None else None
        except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
            raise HostAdapterError(ERROR) from None
        return None


@dataclass(frozen=True, slots=True)
class GitBackend:
    repository_url: str
    repository_root: Path
    worktrees_root: Path
    token: str
    precheck_commands: tuple[tuple[str, ...], ...]
    issue_fetch: object | None = None

    def _issue_binding(self, number: int, head: str) -> tuple[str, ...]:
        if type(number) is not int or number < 1 or not callable(self.issue_fetch):
            raise HostAdapterError(ERROR) from None
        try:
            status, issue = self.issue_fetch(number)
            body = issue.get("body") if status == 200 and isinstance(issue, dict) else None
            if spawn.branch_from_body(body, number) != head:
                raise HostAdapterError(ERROR)
            criteria = tuple(match.group(1) for line in str(body).splitlines()
                             if (match := _CRITERION.fullmatch(line)))
            if not criteria:
                raise HostAdapterError(ERROR)
            return criteria
        except HostAdapterError:
            raise
        except Exception:  # noqa: BLE001 - remote issue details stay redacted
            raise HostAdapterError(ERROR) from None

    def _env(self) -> dict[str, str]:
        environment = os.environ.copy()
        header = base64.b64encode(("token:" + self.token).encode()).decode()
        environment.update({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraHeader",
                            "GIT_CONFIG_VALUE_0": "Authorization: Basic " + header,
                            "GIT_AUTHOR_NAME": "mb-dispatch", "GIT_AUTHOR_EMAIL": "mb-dispatch@localhost",
                            "GIT_COMMITTER_NAME": "mb-dispatch", "GIT_COMMITTER_EMAIL": "mb-dispatch@localhost"})
        return environment

    def _git(self, cwd: Path, *arguments: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(("git", *arguments), cwd=cwd, env=self._env(), text=True,
                capture_output=True, check=check, timeout=120)
        except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
            raise HostAdapterError(ERROR) from None

    def precheck(self, _number: int, head: str) -> dict[str, object]:
        if not re.fullmatch(r"t[1-9][0-9]*-[a-z0-9]+(?:-[a-z0-9]+)*", head):
            raise HostAdapterError(ERROR) from None
        criteria = self._issue_binding(_number, head)
        temporary = Path(tempfile.mkdtemp(prefix="mb-dispatch-precheck-", dir=self.worktrees_root))
        try:
            self._git(temporary, "clone", "--no-checkout", self.repository_url, ".")
            self._git(temporary, "fetch", "origin", "main", head)
            self._git(temporary, "checkout", "--detach", f"origin/{head}")
            results = []
            for command in self.precheck_commands:
                completed = subprocess.run(command, cwd=temporary, text=True, capture_output=True,
                    check=True, timeout=120, env={**os.environ, "MB_DISPATCH_PLATFORM": "zcode",
                    "MB_DISPATCH_ISSUE_NUMBER": str(_number),
                    "MB_DISPATCH_ISSUE_CRITERIA_JSON": json.dumps(criteria)})
                result = json.loads(completed.stdout.splitlines()[-1])
                if (not isinstance(result, dict) or type(result.get("red")) is not bool
                        or result.get("chain") not in {"全链", "中链", "免"}
                        or result.get("t3_bound") not in {"match", "not-required"}
                        or not isinstance(result.get("red_items"), list)):
                    raise HostAdapterError(ERROR) from None
                results.append(result)
            return {"red": any(item["red"] for item in results),
                    "chain": "全链" if any(item["chain"] == "全链" for item in results) else results[-1]["chain"],
                    "t3_bound": "match" if all(item["t3_bound"] in {"match", "not-required"} for item in results) else "mismatch",
                    "red_items": [red for item in results for red in item["red_items"]]}
        except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
            raise HostAdapterError(ERROR) from None
        finally:
            _remove_tree(temporary)

    def local_merge(self, head: str, resolves: dict[str, str]) -> dict[str, object]:
        temporary = Path(tempfile.mkdtemp(prefix="mb-dispatch-merge-", dir=self.worktrees_root))
        try:
            self._git(temporary, "clone", "--no-checkout", self.repository_url, ".")
            self._git(temporary, "fetch", "origin", "main", head)
            base_commit = self._git(temporary, "rev-parse", "origin/main").stdout.strip()
            self._git(temporary, "checkout", "--detach", "origin/main")
            merge = self._git(temporary, "merge", "--no-ff", "--no-edit", f"origin/{head}", check=False)
            if merge.returncode:
                conflicts = self._git(temporary, "diff", "--name-only", "--diff-filter=U").stdout.splitlines()
                if not conflicts or any(path not in resolves for path in conflicts):
                    self._git(temporary, "merge", "--abort", check=False)
                    raise HostAdapterError(ERROR) from None
                for relative in conflicts:
                    side = resolves[relative]
                    if side in {"ours", "theirs"}:
                        self._git(temporary, "checkout", f"--{side}", "--", relative)
                    elif side == "keep-both":
                        ours = self._git(temporary, "show", f":2:{relative}").stdout
                        theirs = self._git(temporary, "show", f":3:{relative}").stdout
                        (temporary / relative).write_text(ours + "\n" + theirs, encoding="utf-8")
                    else:
                        raise HostAdapterError(ERROR) from None
                    self._git(temporary, "add", "--", relative)
                self._git(temporary, "commit", "--no-edit")
            for command in self.precheck_commands:
                subprocess.run(command, cwd=temporary, check=True, text=True, capture_output=True,
                    timeout=120, env={**os.environ, "MB_DISPATCH_PLATFORM": "zcode"})
            commit = self._git(temporary, "rev-parse", "HEAD").stdout.strip()
            self._git(temporary, "push", f"--force-with-lease=refs/heads/main:{base_commit}",
                      "origin", "HEAD:main")
            return {"commit": commit}
        except HostAdapterError:
            raise
        except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
            raise HostAdapterError(ERROR) from None
        finally:
            _remove_tree(temporary)

    def verify(self, _number: int, head: str, commit: str) -> bool:
        if not re.fullmatch(r"[0-9a-f]{40,64}", commit):
            return False
        criteria = self._issue_binding(_number, head)
        self._git(self.repository_root, "fetch", "origin", "main", head)
        return bool(criteria) and self._git(self.repository_root, "merge-base", "--is-ancestor",
            commit, "origin/main", check=False).returncode == 0


def _commands() -> tuple[tuple[str, ...], ...]:
    try:
        value = json.loads(_required("MB_DISPATCH_PRECHECK_COMMANDS_JSON"))
        commands = tuple(tuple(item) for item in value)
    except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
        raise HostAdapterError(ERROR) from None
    if not commands or any(not command or any(not isinstance(arg, str) or not arg for arg in command) for command in commands):
        raise HostAdapterError(ERROR) from None
    return commands


def _assert_git_origin(repository_root: Path, repository_url: str) -> None:
    try:
        completed = subprocess.run(("git", "remote", "get-url", "origin"),
                                   cwd=repository_root, text=True, capture_output=True,
                                   check=True, timeout=30)
        if completed.stdout.strip().rstrip("/") != repository_url.rstrip("/"):
            raise HostAdapterError(ERROR) from None
    except HostAdapterError:
        raise
    except Exception:  # noqa: BLE001 - boundary redacts repository details
        raise HostAdapterError(ERROR) from None


def default_api_client(store: object | None = None, operation_id: str | None = None) -> api.ApiClient:
    base, repo, token = _required("MB_DISPATCH_API_BASE"), _required("MB_DISPATCH_REPO"), _required("MB_DISPATCH_TOKEN")
    if _REPO.fullmatch(repo) is None:
        raise HostAdapterError(ERROR) from None
    repository_url = _required("MB_DISPATCH_REPOSITORY_URL")
    if not repository_url.startswith("https:" + "//"):
        raise HostAdapterError(ERROR) from None
    site_url = _required("MB_DISPATCH_SITE_URL")
    origins = {urllib.parse.urlsplit(value).netloc.lower() for value in (base, repository_url, site_url)}
    repository_path = urllib.parse.urlsplit(repository_url).path.rstrip("/")
    if (len(origins) != 1 or not urllib.parse.urlsplit(site_url).path.rstrip("/").endswith("/" + repo)
            or not repository_path.endswith("/" + repo + ".git")):
        raise HostAdapterError(ERROR) from None
    repository_root = _root("MB_DISPATCH_REPOSITORY_ROOT")
    _assert_git_origin(repository_root, repository_url)
    transport = HttpsTransport(base, token)
    backend = GitBackend(repository_url, repository_root,
        _root("MB_DISPATCH_WORKTREES_ROOT"), token, _commands(),
        lambda number: transport(api.ApiRequest(
            "GET", f"/repos/{repo}/issues/{number}", None, None)))
    site = identity.parse_site_identity(site_url, platform="zcode")
    namespace = identity.derive_consumer_namespaces(site, "state-v1")["state"]
    if store is None:
        store = state.StateStore.open(_root("MB_DISPATCH_STATE_ROOT"), namespace)
    elif getattr(store, "namespace", None) != namespace:
        raise HostAdapterError(ERROR) from None
    return api.ApiClient(transport, repo, store, transport.reconcile,
                         api.CloseoutBackend(backend.precheck, backend.local_merge,
                                             backend.verify),
                         operation_id or _required("MB_DISPATCH_OPERATION_ID"))


def run_bound(argv: tuple[str, ...], *, cwd: Path, site_key: str,
              action_id: str | None = None) -> subprocess.CompletedProcess[str]:
    if not cwd.is_absolute() or not cwd.is_dir() or re.fullmatch(r"[0-9a-f]{64}", site_key) is None:
        raise HostAdapterError(ERROR) from None
    try:
        environment = {**os.environ, "MB_DISPATCH_PLATFORM": "zcode",
                       "MB_DISPATCH_SITE_KEY": site_key}
        if action_id:
            environment["MB_DISPATCH_ACTION_ID"] = action_id
        return subprocess.run(argv, cwd=cwd, text=True, capture_output=True, timeout=3600,
            env=environment, check=False)
    except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
        raise HostAdapterError(ERROR) from None


def _remove_tree(path: Path) -> None:
    def writable_remove(function, target, _error):
        os.chmod(target, stat.S_IWRITE)
        function(target)
    shutil.rmtree(path, onerror=writable_remove)


def route_launcher(spec: provider_routing.AttemptSpec, context: object) -> provider_routing.AttemptResult:
    if (not isinstance(spec, provider_routing.AttemptSpec) or getattr(context, "platform", None) != "zcode"
            or not isinstance(getattr(context, "worktree", None), Path)
            or not isinstance(getattr(context, "site_key", None), str)):
        raise HostAdapterError(ERROR) from None
    completed = run_bound(spec.argv, cwd=context.worktree, site_key=context.site_key)
    try:
        reported = json.loads(completed.stdout.splitlines()[-1]) if completed.stdout.splitlines() else {}
    except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
        reported = {}
    def field(name: str) -> provider_routing.ActualField:
        value = reported.get(name) if isinstance(reported, dict) else None
        return provider_routing.ActualField(name, "verified", value) if value == getattr(spec, name) else provider_routing.ActualField(name, "not_reported")
    actual = provider_routing.ActualReport(*(field(name) for name in
        ("provider", "model", "api", "reasoning_effort", "service_tier")))
    session_id = reported.get("session_id") if isinstance(reported, dict) and isinstance(reported.get("session_id"), str) else None
    success = completed.returncode == 0 and session_id is not None and all(
        getattr(actual, name).status == "verified" for name in
        ("provider", "model", "api", "reasoning_effort", "service_tier"))
    return provider_routing.AttemptResult(success, 200 if success else 500,
        "none" if success else "other", actual, session_id)


def business_command(action: str, issue: int, argv: tuple[str, ...], cwd: Path,
                     site_key: str, action_id: str | None = None):
    """Run one configured action and reject rc0 commands without a bound receipt."""
    completed = run_bound(argv + (str(issue),), cwd=cwd, site_key=site_key,
                          action_id=action_id)
    try:
        lines = completed.stdout.splitlines()
        receipt = json.loads(lines[-1]) if lines else None
    except Exception:  # noqa: BLE001 - arbitrary child output stays redacted
        receipt = None
    try:
        receipt_worktree = Path(str(receipt.get("worktree", ""))).resolve(strict=True)
    except (AttributeError, OSError, RuntimeError):
        receipt_worktree = None
    valid = (completed.returncode == 0 and isinstance(receipt, dict)
             and receipt.get("action") == action and receipt.get("issue") == issue
             and receipt.get("status") == "completed"
             and receipt_worktree == cwd.resolve(strict=True))
    if valid and action == "spawn":
        valid = isinstance(receipt.get("session_id"), str) and bool(receipt["session_id"])
    if valid and action_id:
        valid = (receipt.get("operation_id") == action_id
                 and isinstance(receipt.get("remote_effect_id"), str)
                 and bool(receipt["remote_effect_id"]))
    if valid:
        return completed
    return subprocess.CompletedProcess(completed.args, 70, completed.stdout, ERROR)


def launcher(issue: int, argv: tuple[str, ...], cwd: Path, site_key: str,
             action_id: str | None = None):
    return business_command("spawn", issue, argv, cwd, site_key, action_id)


def reviewer(issue: int, argv: tuple[str, ...], cwd: Path, site_key: str,
             action_id: str | None = None):
    return business_command("review", issue, argv, cwd, site_key, action_id)


def recoverer(issue: int, argv: tuple[str, ...], cwd: Path, site_key: str,
              action_id: str | None = None):
    return business_command("recover", issue, argv, cwd, site_key, action_id)


def housekeeper(worktrees_root: Path, candidates: tuple[Path, ...],
                repository_root: Path) -> tuple[str, ...]:
    removed = []
    root = worktrees_root.resolve(strict=True)
    repository = repository_root.resolve(strict=True)
    repository_common = subprocess.run(("git", "rev-parse", "--path-format=absolute",
        "--git-common-dir"), cwd=repository, text=True, capture_output=True,
        check=True).stdout.strip()
    repository_origin = subprocess.run(("git", "remote", "get-url", "origin"),
        cwd=repository, text=True, capture_output=True, check=True).stdout.strip().rstrip("/")
    for candidate in candidates:
        path = candidate.resolve(strict=True)
        if path == root or path.parent != root:
            raise HostAdapterError(ERROR) from None
        try:
            path.relative_to(root)
        except ValueError:
            raise HostAdapterError(ERROR) from None
        top = subprocess.run(("git", "rev-parse", "--show-toplevel"), cwd=path, text=True,
                             capture_output=True, check=True).stdout.strip()
        if Path(top).resolve(strict=True) != path:
            raise HostAdapterError(ERROR) from None
        common = subprocess.run(("git", "rev-parse", "--path-format=absolute",
            "--git-common-dir"), cwd=path, text=True, capture_output=True,
            check=True).stdout.strip()
        origin = subprocess.run(("git", "remote", "get-url", "origin"), cwd=path,
            text=True, capture_output=True, check=True).stdout.strip().rstrip("/")
        if (Path(common).resolve(strict=True) != Path(repository_common).resolve(strict=True)
                or not origin or origin != repository_origin):
            raise HostAdapterError(ERROR) from None
        status = subprocess.run(("git", "status", "--porcelain"), cwd=path, text=True,
                                capture_output=True, check=True).stdout
        branch = subprocess.run(("git", "branch", "--show-current"), cwd=path, text=True,
                                capture_output=True, check=True).stdout.strip()
        subprocess.run(("git", "fetch", "origin", "main"), cwd=path, text=True,
                       capture_output=True, check=True)
        merged = subprocess.run(("git", "merge-base", "--is-ancestor", "HEAD", "origin/main"),
                                cwd=path, text=True, capture_output=True, check=False).returncode == 0
        if status or not re.fullmatch(r"t[1-9][0-9]*-[a-z0-9]+(?:-[a-z0-9]+)*", branch) or not merged:
            continue
        subprocess.run(("git", "worktree", "remove", str(path)), cwd=repository,
                       text=True, capture_output=True, check=True)
        subprocess.run(("git", "worktree", "prune"), cwd=repository,
                       text=True, capture_output=True, check=True)
        removed.append(str(path))
    return tuple(removed)


def current_generation():
    import patrol

    paths = {name: Path(_required(f"MB_DISPATCH_{name.upper()}_FILE"))
             for name in ("config", "pointer", "task", "source")}
    if any(not path.is_absolute() or not path.is_file() for path in paths.values()):
        raise HostAdapterError(ERROR) from None
    try:
        pointer = json.loads(paths["pointer"].read_text(encoding="utf-8"))
        revision = pointer["revision"]
        release_id = pointer["release_id"]
    except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
        raise HostAdapterError(ERROR) from None
    site = identity.parse_site_identity(_required("MB_DISPATCH_SITE_URL"), platform="zcode")
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    return patrol.Generation(site.site_key, digest(paths["config"]), release_id, revision,
        digest(paths["pointer"]), digest(paths["task"]), digest(paths["source"]))


def _review_binding(cwd: Path, criteria: list[str]) -> tuple[str, str, str, str]:
    if not criteria or any(not isinstance(item, str) or not item for item in criteria):
        raise HostAdapterError(ERROR) from None
    try:
        head = subprocess.run(("git", "rev-parse", "HEAD"), cwd=cwd, text=True,
            capture_output=True, check=True).stdout.strip()
        diff = subprocess.run(("git", "diff", "--binary", "origin/main...HEAD"),
            cwd=cwd, capture_output=True, check=True).stdout
        ordered = json.dumps(criteria, ensure_ascii=False, separators=(",", ":"))
        return head, hashlib.sha256(diff).hexdigest(), ordered, hashlib.sha256(
            ordered.encode("utf-8")).hexdigest()
    except Exception:  # noqa: BLE001 - boundary redacts git and evidence details
        raise HostAdapterError(ERROR) from None


def default_business_adapter(store: object, operation_id: str | None = None):
    import patrol

    client = default_api_client(store, operation_id)
    worktrees_root = _root("MB_DISPATCH_WORKTREES_ROOT")
    repository_root = _root("MB_DISPATCH_REPOSITORY_ROOT")
    site_key = identity.parse_site_identity(_required("MB_DISPATCH_SITE_URL"), platform="zcode").site_key
    try:
        launch_argv = tuple(json.loads(_required("MB_DISPATCH_LAUNCH_ARGV_JSON")))
        review_argv = tuple(json.loads(_required("MB_DISPATCH_REVIEW_ARGV_JSON")))
        recover_argv = tuple(json.loads(_required("MB_DISPATCH_RECOVER_ARGV_JSON")))
    except Exception:  # noqa: BLE001 - boundary redacts arbitrary adapter failures
        raise HostAdapterError(ERROR) from None
    actor = _required("MB_DISPATCH_REVIEW_ACTOR")
    def issue_record(number: int) -> dict[str, object]:
        status, value = client.get(f"/repos/{client.repository}/issues/{number}")
        if status != 200 or not isinstance(value, dict):
            raise HostAdapterError(ERROR) from None
        return value
    def issue_worktree(number: int) -> Path:
        issue = issue_record(number)
        branch = spawn.branch_from_body(issue.get("body"), number)
        return spawn.verified_worktree(worktrees_root, spawn.BranchSpec(number, branch),
                                       repository_root)
    def callback(function, argv, kind):
        def invoke(number, *_unused):
            action_id = f"{operation_id}:{kind}:{number}" if operation_id else None
            completed = function(number, argv, issue_worktree(number), site_key, action_id)
            if completed.returncode == 0 and action_id:
                receipt = json.loads(completed.stdout.splitlines()[-1])
                with store.transaction() as transaction:
                    transaction.put("runs", f"native/action-receipt/{action_id}", {
                        "action_id": action_id, "remote_effect_id": receipt["remote_effect_id"],
                        "status": "succeeded"})
            return completed
        return invoke
    def run_record(number: str) -> dict[str, object]:
        value = store.get("runs", f"native/appserver/{number}")
        return value if isinstance(value, dict) else {}
    def lookup(number: str) -> str:
        return str(run_record(number).get("status", ""))
    def evidence(number: int, comments: list[dict[str, object]]) -> bool:
        issue = issue_record(number)
        criteria = [match.group(1) for line in str(issue.get("body", "")).splitlines()
                    if (match := _CRITERION.fullmatch(line))]
        head, diff_sha256, criteria_order, criteria_sha256 = _review_binding(
            issue_worktree(number), criteria)
        expected = {f"issue: #{number}", f"head: {head}", f"diff-sha256: {diff_sha256}",
                    f"criteria-sha256: {criteria_sha256}",
                    f"criteria-order: {criteria_order}"}
        return any(isinstance(item, dict) and isinstance(item.get("user"), dict)
                   and item["user"].get("login") == actor
                   and str(item.get("body", "")).startswith("### T3 预审报告")
                   and expected <= set(str(item.get("body", "")).splitlines())
                   for item in comments)
    def writer_active() -> bool:
        return patrol.writer_active(store, site_key)
    try:
        raw_candidates = json.loads(os.environ.get("MB_DISPATCH_HOUSEKEEP_CANDIDATES_JSON", "[]"))
        candidates = tuple(Path(value) for value in raw_candidates)
    except Exception:  # noqa: BLE001 - boundary redacts environment details
        raise HostAdapterError(ERROR) from None
    if any(not path.is_absolute() for path in candidates):
        raise HostAdapterError(ERROR) from None
    def reconcile(kind: str, number: int) -> str:
        marker = f"{operation_id}:{kind}:{number}" if operation_id else ""
        receipt = store.get("runs", f"native/action-receipt/{marker}") if marker else None
        if (isinstance(receipt, dict) and receipt.get("action_id") == marker
                and isinstance(receipt.get("remote_effect_id"), str)
                and receipt["remote_effect_id"] and receipt.get("status") == "succeeded"):
            return "succeeded"
        if kind in {"spawn", "recover"}:
            record = run_record(str(number))
            if (marker and record.get("action_id") == marker
                    and isinstance(record.get("remote_effect_id"), str)
                    and record["remote_effect_id"]):
                status = str(record.get("status", ""))
                if kind == "spawn" and status in {"running", "completed", "crashed"}:
                    return "succeeded"
                if kind == "recover" and status in {"running", "completed"}:
                    return "succeeded"
                if kind == "recover" and status == "crashed":
                    return "absent"
            return "unknown"
        if kind == "review":
            issue = issue_record(number)
            status, comments = client.get(
                f"/repos/{client.repository}/issues/{number}/comments?limit=20")
            correlated = status == 200 and isinstance(comments, list) and any(
                isinstance(item, dict) and f"<!-- mb-dispatch-action:{marker} -->" in
                str(item.get("body", "")) for item in comments)
            if correlated and str(issue.get("state", "")) == "closed":
                return "succeeded"
            return "unknown"
        if kind == "housekeep":
            receipt = store.get("runs", f"native/housekeep/{marker}") if marker else None
            if isinstance(receipt, dict) and receipt.get("action_id") == marker:
                return "succeeded" if all(not path.exists() for path in candidates) else "failed"
            return "unknown"
        raise HostAdapterError(ERROR) from None
    return patrol.BusinessAdapter(client, client.repository,
        callback(launcher, launch_argv, "spawn"),
        callback(reviewer, review_argv, "review"),
        callback(recoverer, recover_argv, "recover"),
        lambda: housekeeper(_root("MB_DISPATCH_WORKTREES_ROOT"), candidates,
                            _root("MB_DISPATCH_REPOSITORY_ROOT")),
        evidence, writer_active, lookup, reconcile)
