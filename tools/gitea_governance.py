"""Owner-gated initialization and read-back. No installer or patrol entry point.

Credentials stay in memory. Events detect accidental tampering, not shared-account
impersonation. This tool does not implement future transfer or release promotion.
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


def validate_events(events, owner, actor, predecessor):
    previous = "0" * 64
    for seq, original in enumerate(events, 1):
        event = dict(original)
        claimed = event.pop("eventhash")
        assert event["seq"] == seq, "non-contiguous sequence"
        assert event["prevhash"] == previous, "broken event chain"
        assert event["thread_id"] == owner, "unauthorized thread provenance"
        assert event["actor"] == actor, "unexpected authenticated actor"
        assert event["predecessor_thread_id"] == predecessor, "unexpected predecessor provenance"
        assert digest(event) == claimed, "event hash mismatch"
        previous = claimed
    assert events, "missing event chain"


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


def require_owner():
    owner = read("governance/owner.json")
    assert os.environ.get("CODEX_THREAD_ID") == owner["owner_thread_id"], "write denied: current CODEX_THREAD_ID is not the maintenance owner"
    return owner


def event(owner, actor, issue, action, payload, previous=None):
    value = {"seq": 1 if previous is None else previous["seq"] + 1,
             "prevhash": "0" * 64 if previous is None else previous["eventhash"],
             "actor": actor, "thread_id": os.environ["CODEX_THREAD_ID"],
             "predecessor_thread_id": owner["predecessor_thread_id"],
             "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(),
             "issue_key": issue, "action": action, "payload": payload}
    value["eventhash"] = digest(value)
    return "<!-- maintenance-event\n" + canonical(value).decode() + "\n-->"


def checked_repo(api):
    repo = api.call("GET", api.repo_path)
    if repo:
        assert repo["owner"]["login"] == api.config["owner"]
        assert repo["name"] == api.config["repo"] and repo["private"] is True, "existing repository identity/visibility mismatch; do not overwrite"
    return repo


def inspect(api):
    repo = checked_repo(api)
    print(json.dumps({"api_version": api.version["version"], "actor_matches_owner": api.actor == api.config["owner"], "repository_exists": bool(repo), "repository_empty": None if not repo else repo["empty"], "private": None if not repo else repo["private"]}))


def initialize(api):
    owner = require_owner()
    assert not (ROOT / "governance/platform-plan.json").exists(), "legacy initialization is frozen; platform governance requires its explicit authorized plan"
    assert api.actor == api.config["owner"], "account is not repository owner; creation scope requires review"
    repo = checked_repo(api)
    if not repo:
        repo = api.documented_write("POST", "/user/repos", "/user/repos", "CreateRepoOption", {"name": api.config["repo"], "private": True, "auto_init": False, "default_branch": "main", "description": "Independent mb-dispatch maintenance. Legacy baseline only; no stable release or live activation."})
    existing_issues = api.pages(api.repo_path + "/issues?state=all&type=issues")
    definitions = read("governance/tickets.json")
    allowed_titles = {"[" + t["id"] + "] " + t["title"] for t in definitions["tickets"]}
    assert all(i["title"] in allowed_titles for i in existing_issues), "unrecognized existing issues; preserve and inspect"
    if not repo["empty"]:
        assert (ROOT / "governance/remote-index.json").exists(), "nonempty repository lacks local verified initialization index; inspect manually"
    milestones = api.pages(api.repo_path + "/milestones?state=all")
    assert all(m["title"] in {d["title"] for d in definitions["milestones"]} for m in milestones), "unrecognized milestones; preserve and inspect"
    milestone_map = {}
    for definition in definitions["milestones"]:
        matches = [m for m in milestones if m["title"] == definition["title"]]
        assert len(matches) <= 1, "duplicate milestone"
        value = matches[0] if matches else api.documented_write("POST", api.repo_path + "/milestones", "/repos/{owner}/{repo}/milestones", "CreateMilestoneOption", {"title": definition["title"], "description": definition["description"], "state": "open"})
        milestone_map[definition["key"]] = value
    index = {"schema_version": 1, "authority": "Remote issues and their append-only events; this file maps identifiers only, not current state.", "repository_url": repo["html_url"], "milestones": {}, "issues": {}}
    for key, value in milestone_map.items():
        index["milestones"][key] = {"id": value["id"], "url": repo["html_url"] + "/milestone/" + str(value["id"])}
    for definition in definitions["tickets"]:
        title = "[" + definition["id"] + "] " + definition["title"]
        matches = [i for i in existing_issues if i["title"] == title]
        assert len(matches) <= 1, "duplicate issue"
        body = "## 维护权与授权\n\n唯一维护主任务：`" + owner["owner_thread_id"] + "`\n\n原任务：`" + owner["predecessor_thread_id"] + "`\n\n" + owner["authorization"]
        body += "\n\n禁止现有巡检自动认领；不得使用旧 dispatch 工具操作本仓。子 Agent 只实现/审查，工单及发布晋级由唯一 owner 维护。共享账户只能提供治理约束，不是 AI 身份 ACL。"
        body += "\n\n## 前置依赖\n\n" + (", ".join("[" + key + "]" for key in definition["depends_on"]) or "无")
        body += "\n\n## 验收\n\n" + "\n".join("- [ ] " + item for item in definition["acceptance"])
        body += "\n\n## 状态与变更日志\n\n初始化建票，open；方案审核通过不等于源码、发布或现场验收通过。001仅已验证证据可追加记录；002–008未实现，009仅未来提案。后续变更以owner追加事件评论为准，不改写历史。"
        body += "\n\n" + event(owner, api.actor, definition["id"], "issue-created", {"definition_sha256": digest(definition), "authorization": owner["authorization"], "initial_state": "open"})
        if matches:
            value = matches[0]
            validate_events(parse_events(value["body"]), owner["owner_thread_id"], api.actor, owner["predecessor_thread_id"])
        else:
            value = api.documented_write("POST", api.repo_path + "/issues", "/repos/{owner}/{repo}/issues", "CreateIssueOption", {"title": title, "body": body, "milestone": milestone_map[definition["milestone"]]["id"], "closed": False})
        index["issues"][definition["id"]] = {"number": value["number"], "url": value["html_url"], "milestone": definition["milestone"], "depends_on": definition["depends_on"]}
    (ROOT / "governance/remote-index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    verify(api)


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


def verify(api):
    repo = checked_repo(api)
    assert repo, "repository missing"
    owner = read("governance/owner.json")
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
        for required in (owner["owner_thread_id"], owner["predecessor_thread_id"], owner["authorization"], "禁止现有巡检自动认领", "## 状态与变更日志", "后续变更以owner追加事件评论为准，不改写历史"):
            assert required in value["body"], "fixed issue governance text missing"
        dependency_text = ", ".join("[" + key + "]" for key in definition["depends_on"]) or "无"
        assert "## 前置依赖\n\n" + dependency_text in value["body"]
        events = creation_events(value["body"])
        comments = api.call("GET", api.repo_path + "/issues/" + str(mapped["number"]) + "/comments")
        for comment in comments:
            parsed = parse_events(comment["body"])
            if parsed:
                assert comment["user"]["login"] == api.actor, "event comment author mismatch"
                assert len(parsed) == 1, "one event per comment is required"
                prefix = comment["body"].split("<!-- maintenance-event\n", 1)[0]
                assert prefix.endswith("\n\n"), "missing note separator"
                assert hashlib.sha256(prefix[:-2].encode()).hexdigest() == parsed[0]["payload"]["note_sha256"], "note text changed"
            events.extend(parsed)
        validate_events(events, owner["owner_thread_id"], api.actor, owner["predecessor_thread_id"])
        assert value["state"] == expected_issue_state(events, definition["acceptance"]), "issue state differs from owner acceptance events"
        assert all(e["issue_key"] == definition["id"] for e in events), "cross-issue event"
        assert value["user"]["login"] == api.actor, "issue creator mismatch"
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
    owner = require_owner()
    verify(api)
    index = read("governance/remote-index.json")
    number = index["issues"][key]["number"]
    issue_path = api.repo_path + "/issues/" + str(number)
    issue = api.call("GET", issue_path)
    events = parse_events(issue["body"])
    for comment in api.call("GET", issue_path + "/comments"):
        events.extend(parse_events(comment["body"]))
    validate_events(events, owner["owner_thread_id"], api.actor, owner["predecessor_thread_id"])
    note = Path(note_path).read_text(encoding="utf-8")
    note_hash = hashlib.sha256(note.encode()).hexdigest()
    if any(e["payload"].get("note_sha256") == note_hash for e in events):
        print("Note already recorded; no duplicate event")
        return
    body = note + "\n\n" + event(owner, api.actor, key, "evidence-recorded", {"note_sha256": note_hash}, events[-1])
    api.documented_write("POST", issue_path + "/comments", "/repos/{owner}/{repo}/issues/{index}/comments", "CreateIssueCommentOption", {"body": body})
    verify(api)


def selftest():
    value = {"seq": 1, "prevhash": "0" * 64, "thread_id": "owner", "actor": "actor", "predecessor_thread_id": "predecessor"}
    value["eventhash"] = digest(value)
    validate_events([value], "owner", "actor", "predecessor")
    for field, replacement in [("seq", 2), ("prevhash", "bad"), ("thread_id", "other"), ("actor", "other"), ("predecessor_thread_id", "other"), ("eventhash", "bad")]:
        corrupted = {**value, field: replacement}
        try:
            validate_events([corrupted], "owner", "actor", "predecessor")
        except (AssertionError, KeyError):
            continue
        raise AssertionError("tamper accepted: " + field)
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
    print("PASS: valid event accepted; sequence/hash/provenance/actor tampering rejected")
    print("PASS: six platform-label/scope violations rejected; visible scope hash is bound independently of creation events")
    print("PASS: owner-audited close/reopen states validated; incomplete closure and live/release promotion rejected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["inspect", "initialize", "verify", "note", "selftest"])
    parser.add_argument("--issue")
    parser.add_argument("--note-file")
    args = parser.parse_args()
    if args.command == "selftest":
        selftest()
        return
    if args.command in {"initialize", "note"}:
        require_owner()
    api = API()
    if args.command == "note":
        assert args.issue and args.note_file
        append_note(api, args.issue, args.note_file)
    else:
        {"inspect": inspect, "initialize": initialize, "verify": verify}[args.command](api)


if __name__ == "__main__":
    main()
