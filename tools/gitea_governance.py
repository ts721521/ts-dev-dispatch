"""Authenticated-AI issue governance and read-back. No installer or patrol entry point.

Credentials stay in memory. Events detect accidental tampering and preserve actor/thread
provenance; they are not a cryptographic identity or shared-account ACL. Release,
deployment, and live-skill mutation are deliberately outside this tool.
"""
import argparse
import base64
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not __debug__:
    raise RuntimeError("Optimized Python is unsupported: validation checks must remain enabled")


def read(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def scope_body_digest(body):
    """Hash visible scope/body text; embedded creation events are checked separately."""
    visible = re.sub(r"<!-- maintenance-event\n.*?\n-->", "", body, flags=re.DOTALL).rstrip()
    return hashlib.sha256(visible.encode()).hexdigest()


def permission_model():
    return read("governance/permission-model.json")


def historical_authority(owner):
    return owner["historical_authority"]


def current_thread_id():
    value = os.environ.get("CODEX_THREAD_ID", "").strip()
    assert value and "\n" not in value and "\r" not in value, "write denied: a real non-empty CODEX_THREAD_ID is required"
    return value


def validate_event_source(entry, comment_actor):
    assert entry["actor"] == comment_actor, "event actor differs from authenticated comment author"


def validate_events(events, owner, permissions):
    historical = historical_authority(owner)
    previous = "0" * 64
    previous_thread = historical["predecessor_thread_id"]
    transition_seen = False
    for seq, original in enumerate(events, 1):
        event = dict(original)
        claimed = event.pop("eventhash")
        assert event["seq"] == seq, "non-contiguous sequence"
        assert event["prevhash"] == previous, "broken event chain"
        assert isinstance(event["actor"], str) and event["actor"].strip(), "missing authenticated actor provenance"
        assert isinstance(event["thread_id"], str) and event["thread_id"].strip(), "missing thread provenance"
        if event["action"] == permissions["event_action"]:
            assert not transition_seen, "duplicate permission-model transition"
            assert event["predecessor_thread_id"] == previous_thread, "permission transition must chain from the preceding thread"
            payload = event["payload"]
            assert payload["authorization_id"] == permissions["authorization_id"], "unexpected permission authorization"
            assert payload["permission_model"] == permissions["permission_model"], "unexpected permission model"
            assert payload["permission_model_sha256"] == digest(permissions), "permission model digest mismatch"
            transition_seen = True
        elif transition_seen:
            assert event["predecessor_thread_id"] == previous_thread, "new event does not chain thread provenance"
        else:
            assert event["thread_id"] == historical["owner_thread_id"], "historical event has unauthorized thread provenance"
            assert event["predecessor_thread_id"] == historical["predecessor_thread_id"], "historical predecessor provenance changed"
        assert digest(event) == claimed, "event hash mismatch"
        previous = claimed
        previous_thread = event["thread_id"]
    assert events, "missing event chain"
    return transition_seen


def parse_events(body):
    return [json.loads(s) for s in re.findall(r"<!-- maintenance-event\n(.*?)\n-->", body or "", re.DOTALL)]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RuntimeError("API redirect refused; credentials were not forwarded")


class API:
    def __init__(self):
        self.config = read("governance/repository.json")
        self.base = self.config["base_url"].rstrip("/")
        self.repo_path = "/repos/" + self.config["owner"] + "/" + self.config["repo"]
        self.opener = urllib.request.build_opener(NoRedirect())
        self.authorization = None
        self.version = self.call("GET", "/version")
        self.spec = self.request("GET", self.config["api_document"])
        assert self.version["version"] == self.spec["info"]["version"] == self.config["verified_api_version"], "API documentation version changed; review before write"
        credential_input = "url=" + self.base + "/" + self.config["owner"] + "/" + self.config["repo"] + ".git\n\n"
        result = subprocess.run(["git", "credential", "fill"], input=credential_input, text=True, capture_output=True, cwd=ROOT, env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}, timeout=30, check=False)
        if result.returncode:
            raise RuntimeError("git credential helper unavailable; no credential output retained")
        values = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        if not values.get("username") or not values.get("password"):
            raise RuntimeError("credential helper returned incomplete authentication")
        self.authorization = "Basic " + base64.b64encode((values["username"] + ":" + values["password"]).encode()).decode()
        del result, values
        self.actor = self.call("GET", "/user")["login"]

    def request(self, method, path, data=None):
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self.authorization:
            headers["Authorization"] = self.authorization
        req = urllib.request.Request(self.base + path, data=None if data is None else canonical(data), headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=30) as response:
                raw = response.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and method == "GET":
                return None
            raise RuntimeError(f"API {method} failed with HTTP {exc.code}; response omitted") from None

    def call(self, method, path, data=None):
        return self.request(method, "/api/v1" + path, data)

    def documented_write(self, method, path, template, definition, data):
        assert method.lower() in self.spec["paths"][template]
        schema = self.spec["definitions"][definition]
        assert set(data) <= set(schema["properties"]), "undocumented request field"
        assert set(schema.get("required", [])) <= set(data)
        return self.call(method, path, data)

    def pages(self, path):
        result = []
        for page in range(1, 101):
            sep = "&" if "?" in path else "?"
            items = self.call("GET", path + f"{sep}limit=50&page={page}")
            assert isinstance(items, list), "expected API list"
            result.extend(items)
            if not items:
                return result
        raise RuntimeError("pagination bound exceeded")


def event(actor, issue, action, payload, previous=None):
    value = {"seq": 1 if previous is None else previous["seq"] + 1,
             "prevhash": "0" * 64 if previous is None else previous["eventhash"],
             "actor": actor, "thread_id": current_thread_id(),
             "predecessor_thread_id": read("governance/owner.json")["historical_authority"]["predecessor_thread_id"] if previous is None else previous["thread_id"],
             "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
             "issue_key": issue, "action": action, "payload": payload}
    value["eventhash"] = digest(value)
    return value


def render_event(value):
    return "<!-- maintenance-event\n" + canonical(value).decode() + "\n-->"


def checked_repo(api):
    repo = api.call("GET", api.repo_path)
    if repo:
        assert repo["owner"]["login"] == api.config["owner"]
        assert repo["name"] == api.config["repo"] and repo["private"] is True, "existing repository identity/visibility mismatch; do not overwrite"
    return repo


def inspect(api):
    repo = checked_repo(api)
    print(json.dumps({"api_version": api.version["version"], "authenticated_actor": api.actor, "permission_model": permission_model()["permission_model"], "repository_exists": bool(repo), "repository_empty": None if not repo else repo["empty"], "private": None if not repo else repo["private"]}))


def initialize(api):
    raise AssertionError("legacy initialization is frozen; issue creation requires separate explicit authorization")


def effective_definitions():
    definitions = read("governance/tickets.json")
    plan_path = ROOT / "governance/platform-plan.json"
    platform_plan = read("governance/platform-plan.json") if plan_path.exists() else None
    if platform_plan:
        definitions["tickets"] += platform_plan["additional_tickets"]
        definitions["milestones"] += platform_plan["additional_milestones"]
        assert len(definitions["tickets"]) == 12 and len(definitions["milestones"]) == 7
        keys = {item["id"] for item in definitions["tickets"]}
        assert keys == set(platform_plan["issue_bindings"]), "platform bindings incomplete"
        grouped_keys = [key for registry in platform_plan["platforms"].values() for key in registry["issue_keys"]]
        assert len(grouped_keys) == len(set(grouped_keys)) and set(grouped_keys) == keys, "platform issue groups overlap or omit tickets"
        for platform, registry in platform_plan["platforms"].items():
            for key in registry["issue_keys"]:
                binding = platform_plan["issue_bindings"][key]
                assert binding["host_platform"] == platform
                assert binding["variant_scope"] == ["native", "generic"]
        for item in definitions["tickets"]:
            binding = platform_plan["issue_bindings"][item["id"]]
            assert all(platform_plan["issue_bindings"][dep]["host_platform"] == binding["host_platform"] for dep in item["depends_on"]), "unapproved cross-platform dependency"
            assert item["milestone"] in platform_plan["platforms"][binding["host_platform"]]["milestone_keys"]
    return definitions, platform_plan


def validate_platform_binding(value, platform, expected_label, expected_label_id):
    labels = [label for label in value["labels"] if label["name"].startswith("platform:")]
    assert [(label["name"], label["id"]) for label in labels] == [(expected_label, expected_label_id)], "one exact platform label is required"
    assert f"host_platform: `{platform}`" in value["body"], "platform field missing"
    assert "variant_scope: `native`, `generic`" in value["body"], "variant dimension missing"


def expected_issue_state(events, acceptance):
    """Remote owner events authorize issue state; initialization is not permanent."""
    state = "open"
    for entry in events:
        if entry.get("action") != "issue-status-audited":
            continue
        payload = entry["payload"]
        assert payload["target_state"] in {"open", "closed"}
        assert payload["audit_id"] and payload["evidence_commit"] and payload["acceptance"]
        assert payload["release_acceptance"] == "blocked"
        assert payload["deployment_allowed"] is False
        assert payload["execution_allowed"] is False
        assert [item["criterion"] for item in payload["acceptance"]] == acceptance, "acceptance coverage differs from the immutable definition"
        assert all(item["status"] in {"pass", "pending"} and item["basis"] for item in payload["acceptance"])
        if payload["target_state"] == "closed":
            assert not payload["blockers"], "unresolved blockers cannot close an issue"
            assert all(item["status"] == "pass" for item in payload["acceptance"]), "incomplete acceptance cannot close an issue"
        else:
            assert payload["blockers"], "open audit must explain the remaining work"
        state = payload["target_state"]
    return state


def creation_events(body):
    events = parse_events(body)
    assert len(events) == 1 and events[0]["action"] == "issue-created", "later events must be appended as comments"
    return events


def issue_events(api, value):
    events = creation_events(value["body"])
    validate_event_source(events[0], value["user"]["login"])
    for comment in api.call("GET", api.repo_path + "/issues/" + str(value["number"]) + "/comments"):
        parsed = parse_events(comment["body"])
        if parsed:
            assert len(parsed) == 1, "one event per comment is required"
            validate_event_source(parsed[0], comment["user"]["login"])
            prefix = comment["body"].split("<!-- maintenance-event\n", 1)[0]
            assert prefix.endswith("\n\n"), "missing note separator"
            assert hashlib.sha256(prefix[:-2].encode()).hexdigest() == parsed[0]["payload"]["note_sha256"], "note text changed"
        events.extend(parsed)
    return events


def verify(api):
    repo = checked_repo(api)
    assert repo, "repository missing"
    owner = read("governance/owner.json")
    permissions = permission_model()
    historical = historical_authority(owner)
    index = read("governance/remote-index.json")
    definitions, platform_plan = effective_definitions()
    issues = api.pages(api.repo_path + "/issues?state=all&type=issues")
    milestones = api.pages(api.repo_path + "/milestones?state=all")
    assert len(issues) == len(definitions["tickets"])
    assert len(milestones) == len(definitions["milestones"])
    assert {i["number"] for i in issues} == {v["number"] for v in index["issues"].values()}
    assert set(index["issues"]) == {i["id"] for i in definitions["tickets"]}
    assert set(index["milestones"]) == {m["key"] for m in definitions["milestones"]}
    for definition in definitions["milestones"]:
        matches = [m for m in milestones if m["id"] == index["milestones"][definition["key"]]["id"]]
        assert len(matches) == 1, "milestone mapping mismatch"
        assert matches[0]["title"] == definition["title"]
        assert matches[0]["description"] == definition["description"]
    for definition in definitions["tickets"]:
        mapped = index["issues"][definition["id"]]
        value = api.call("GET", api.repo_path + "/issues/" + str(mapped["number"]))
        assert value["html_url"] == mapped["url"]
        assert value["title"] == "[" + definition["id"] + "] " + definition["title"]
        assert value["milestone"]["id"] == index["milestones"][definition["milestone"]]["id"]
        if platform_plan:
            platform = platform_plan["issue_bindings"][definition["id"]]["host_platform"]
            expected_label = platform_plan["platforms"][platform]["label"]
            validate_platform_binding(value, platform, expected_label, index["platform_labels"][expected_label])
            assert index["issues"][definition["id"]]["platform"] == platform
            assert index["milestones"][definition["milestone"]]["platform"] == platform
        for required in (historical["owner_thread_id"], historical["predecessor_thread_id"], historical["authorization"], "禁止现有巡检自动认领", "## 状态与变更日志", "后续变更以owner追加事件评论为准，不改写历史"):
            assert required in value["body"], "fixed issue governance text missing"
        dependency_text = ", ".join("[" + key + "]" for key in definition["depends_on"]) or "无"
        assert "## 前置依赖\n\n" + dependency_text in value["body"]
        events = issue_events(api, value)
        validate_events(events, owner, permissions)
        assert value["state"] == expected_issue_state(events, definition["acceptance"]), "issue state differs from acceptance events"
        assert all(e["issue_key"] == definition["id"] for e in events), "cross-issue event"
        assert events[0]["payload"]["definition_sha256"] == digest(definition)
        assert all(item in value["body"] for item in definition["acceptance"])
        if platform_plan:
            approvals = [e for e in events if e["payload"].get("authorization_id") == platform_plan["authorization_id"]]
            assert len(approvals) == 1, "missing or duplicate dual-platform authorization event"
            approval = approvals[0]
            assert approval["payload"]["platform_plan_sha256"] == digest(platform_plan)
            assert approval["payload"]["host_platform"] == platform
            assert approval["payload"]["scope_body_sha256"] == scope_body_digest(value["body"]), "authorized scope body drift"
            assert approval["action"] == ("user-dual-platform-approved" if definition["id"].isdigit() else "issue-created")
    assert all(m["state"] == "open" for m in milestones)
    print(json.dumps({"verified": True, "issues": len(issues), "milestones": len(milestones), "all_open": all(i["state"] == "open" for i in issues), "open_issues": sorted(i["number"] for i in issues if i["state"] == "open"), "closed_issues": sorted(i["number"] for i in issues if i["state"] == "closed"), "private": repo["private"], "default_branch": repo["default_branch"], "event_chains": len(issues), "platform_isolation": bool(platform_plan)}))


def append_note(api, key, note_path):
    current_thread_id()
    verify(api)
    index = read("governance/remote-index.json")
    number = index["issues"][key]["number"]
    issue_path = api.repo_path + "/issues/" + str(number)
    issue = api.call("GET", issue_path)
    events = issue_events(api, issue)
    assert validate_events(events, read("governance/owner.json"), permission_model()), "permission transition must be recorded before unrestricted writes"
    note = Path(note_path).read_text(encoding="utf-8")
    note_hash = hashlib.sha256(note.encode()).hexdigest()
    if any(e["payload"].get("note_sha256") == note_hash for e in events):
        print("Note already recorded; no duplicate event")
        return
    body = note + "\n\n" + render_event(event(api.actor, key, "evidence-recorded", {"note_sha256": note_hash}, events[-1]))
    api.documented_write("POST", issue_path + "/comments", "/repos/{owner}/{repo}/issues/{index}/comments", "CreateIssueCommentOption", {"body": body})
    verify(api)


def issue_context(api, key):
    index = read("governance/remote-index.json")
    assert key in index["issues"], "unknown issue key"
    issue_path = api.repo_path + "/issues/" + str(index["issues"][key]["number"])
    issue = api.call("GET", issue_path)
    events = issue_events(api, issue)
    validate_events(events, read("governance/owner.json"), permission_model())
    return issue_path, issue, events


def append_permission_change(api, key):
    current_thread_id()
    issue_path, issue, events = issue_context(api, key)
    permissions = permission_model()
    existing = [entry for entry in events if entry["action"] == permissions["event_action"]]
    if existing:
        assert len(existing) == 1
        print(json.dumps({"issue": key, "url": issue["html_url"], "permission_event": "already-recorded"}))
        return
    note = "权限模型已按用户明确授权更新：任何经 Gitea 认证并记录真实线程来源的 AI 均可处理现有工单；完整验收、证据、哈希链及发布/部署门保持不变。"
    payload = {"authorization_id": permissions["authorization_id"], "permission_model": permissions["permission_model"], "permission_model_sha256": digest(permissions), "note_sha256": hashlib.sha256(note.encode()).hexdigest(), "issue_state_unchanged": issue["state"]}
    body = note + "\n\n" + render_event(event(api.actor, key, permissions["event_action"], payload, events[-1]))
    comment = api.documented_write("POST", issue_path + "/comments", "/repos/{owner}/{repo}/issues/{index}/comments", "CreateIssueCommentOption", {"body": body})
    verify(api)
    print(json.dumps({"issue": key, "url": comment["html_url"], "permission_event": "recorded"}))


def append_status_audit(api, key, audit_path):
    current_thread_id()
    issue_path, _, events = issue_context(api, key)
    assert any(entry["action"] == permission_model()["event_action"] for entry in events), "permission transition must be recorded before unrestricted writes"
    document = json.loads(Path(audit_path).read_text(encoding="utf-8"))
    assert set(document) == {"note", "payload"} and isinstance(document["note"], str) and document["note"].strip()
    definitions, _ = effective_definitions()
    definition = next(item for item in definitions["tickets"] if item["id"] == key)
    payload = dict(document["payload"])
    payload["note_sha256"] = hashlib.sha256(document["note"].encode()).hexdigest()
    proposed = event(api.actor, key, "issue-status-audited", payload, events[-1])
    target_state = expected_issue_state(events + [proposed], definition["acceptance"])
    body = document["note"] + "\n\n" + render_event(proposed)
    api.documented_write("POST", issue_path + "/comments", "/repos/{owner}/{repo}/issues/{index}/comments", "CreateIssueCommentOption", {"body": body})
    api.documented_write("PATCH", issue_path, "/repos/{owner}/{repo}/issues/{index}", "EditIssueOption", {"state": target_state})
    verify(api)


def selftest():
    owner = {"historical_authority": {"owner_thread_id": "owner", "predecessor_thread_id": "predecessor"}}
    permissions = {"authorization_id": "all-ai", "event_action": "permission-model-changed", "permission_model": "all_authenticated_ai"}

    def chained(seq, previous, thread, predecessor, actor="actor", action="evidence-recorded", payload=None):
        value = {"seq": seq, "prevhash": "0" * 64 if previous is None else previous["eventhash"], "thread_id": thread, "actor": actor, "predecessor_thread_id": predecessor, "issue_key": "001", "action": action, "payload": payload or {}}
        value["eventhash"] = digest(value)
        return value

    historical = chained(1, None, "owner", "predecessor")
    validate_events([historical], owner, permissions)
    transition_payload = {"authorization_id": "all-ai", "permission_model": "all_authenticated_ai", "permission_model_sha256": digest(permissions)}
    transition = chained(2, historical, "new-thread", "owner", actor="new-actor", action="permission-model-changed", payload=transition_payload)
    later = chained(3, transition, "review-thread", "new-thread", actor="reviewer")
    assert validate_events([historical, transition, later], owner, permissions)
    validate_event_source(later, "reviewer")
    for field, replacement in [("seq", 2), ("prevhash", "bad"), ("thread_id", "other"), ("predecessor_thread_id", "other"), ("eventhash", "bad")]:
        corrupted = {**historical, field: replacement}
        try:
            validate_events([corrupted], owner, permissions)
        except (AssertionError, KeyError):
            continue
        raise AssertionError("tamper accepted: " + field)
    invalid_chains = [
        [historical, {**transition, "payload": {**transition_payload, "permission_model_sha256": "bad"}}],
        [historical, transition, {**later, "predecessor_thread_id": "wrong"}],
        [historical, transition, {**later, "actor": ""}],
        [historical, transition, {**later, "thread_id": ""}],
        [historical, transition, {**transition, "seq": 3, "prevhash": transition["eventhash"]}],
    ]
    for changed in invalid_chains:
        try:
            validate_events(changed, owner, permissions)
        except (AssertionError, KeyError):
            continue
        raise AssertionError("invalid permission transition/provenance accepted")
    try:
        validate_event_source(later, "other-account")
    except AssertionError:
        pass
    else:
        raise AssertionError("event actor/comment author mismatch accepted")
    body = "host_platform: `zcode`\nvariant_scope: `native`, `generic`"
    valid = {"body": body, "labels": [{"name": "platform:zcode", "id": 1}]}
    validate_platform_binding(valid, "zcode", "platform:zcode", 1)
    invalid = [
        {**valid, "labels": []},
        {**valid, "labels": [{"name": "platform:codex", "id": 2}]},
        {**valid, "labels": valid["labels"] + [{"name": "platform:codex", "id": 2}]},
        {**valid, "labels": [{"name": "platform:zcode", "id": 99}]},
        {**valid, "body": body.replace("zcode", "codex")},
        {**valid, "body": "host_platform: `zcode`"},
    ]
    for changed in invalid:
        try:
            validate_platform_binding(changed, "zcode", "platform:zcode", 1)
        except AssertionError:
            continue
        raise AssertionError("platform isolation violation accepted")
    assert scope_body_digest(body) == scope_body_digest(body + '\n\n<!-- maintenance-event\n{}\n-->')
    assert scope_body_digest(body) != scope_body_digest(body.replace("zcode", "codex"))
    criteria = ["first criterion", "second criterion"]
    assert expected_issue_state([], criteria) == "open"
    payload = {"audit_id": "test", "evidence_commit": "test-commit", "target_state": "closed", "acceptance": [{"criterion": criterion, "status": "pass", "basis": "test evidence"} for criterion in criteria], "release_acceptance": "blocked", "deployment_allowed": False, "execution_allowed": False, "blockers": []}
    accepted = {"action": "issue-status-audited", "payload": payload}
    assert expected_issue_state([accepted], criteria) == "closed"
    reopened = {"action": "issue-status-audited", "payload": {**payload, "target_state": "open", "blockers": ["new evidence gap"]}}
    assert expected_issue_state([accepted, reopened], criteria) == "open"
    for replacement in [{"acceptance": [{**item, "status": "pending"} for item in payload["acceptance"]]}, {"acceptance": payload["acceptance"][:1]}, {"acceptance": payload["acceptance"][:1] * 2}, {"acceptance": [{**item, "criterion": "arbitrary"} for item in payload["acceptance"]]}, {"blockers": ["unresolved"]}, {"release_acceptance": "passed"}, {"deployment_allowed": True}, {"execution_allowed": True}, {"target_state": "open", "blockers": []}]:
        try:
            expected_issue_state([{**accepted, "payload": {**payload, **replacement}}], criteria)
        except AssertionError:
            continue
        raise AssertionError("invalid status acceptance was accepted")
    creation = '<!-- maintenance-event\n{"action":"issue-created"}\n-->'
    assert len(creation_events(creation)) == 1
    try:
        creation_events(creation + '\n<!-- maintenance-event\n{"action":"issue-status-audited"}\n-->')
    except AssertionError:
        pass
    else:
        raise AssertionError("body status event was accepted")
    print("PASS: historical owner chain and all-authenticated-AI transition accepted; malformed transition, chain, and source provenance rejected")
    print("PASS: six platform-label/scope violations rejected; visible scope hash is bound independently of creation events")
    print("PASS: evidence-audited close/reopen states validated; incomplete closure and live/release promotion rejected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["inspect", "initialize", "verify", "authorize-issue", "note", "audit", "selftest"])
    parser.add_argument("--issue")
    parser.add_argument("--note-file")
    parser.add_argument("--audit-file")
    args = parser.parse_args()
    if args.command == "selftest":
        selftest()
        return
    api = API()
    if args.command == "authorize-issue":
        assert args.issue
        append_permission_change(api, args.issue)
    elif args.command == "note":
        assert args.issue and args.note_file
        append_note(api, args.issue, args.note_file)
    elif args.command == "audit":
        assert args.issue and args.audit_file
        append_status_audit(api, args.issue, args.audit_file)
    else:
        {"inspect": inspect, "initialize": initialize, "verify": verify}[args.command](api)


if __name__ == "__main__":
    main()
