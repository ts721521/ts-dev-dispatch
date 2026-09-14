from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "platforms/zcode/overlays/0.2.0-dev.1/native/project/.zcode/skills/mb-dispatch/scripts"


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class Response:
    status = 201
    def __enter__(self): return self
    def __exit__(self, *_args): return None
    def read(self): return b'{"number":7}'


class HostAdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = str(ROOT / "src"); sys.path.insert(0, source)
        cls.api = load("api", SCRIPTS / "api.py")
        cls.patrol = load("patrol", SCRIPTS / "patrol.py")
        load("spawn", SCRIPTS / "spawn.py")
        cls.host = load("zcode_host_adapter", SCRIPTS / "host_adapter.py")
        cls.huddata = load("zcode_host_huddata", SCRIPTS / "huddata.py")
        sys.path.remove(source)

    def test_https_transport_authenticates_and_embeds_remote_marker(self):
        seen = []
        transport = self.host.HttpsTransport(
            "https://gitea.example/api/v1", "test-token",
            lambda request, timeout: seen.append((request, timeout)) or Response(),
        )
        status, body = transport(self.api.ApiRequest("POST", "/repos/o/r/issues/7/comments",
            {"body": "review"}, "marker-7"))
        request = seen[0][0]
        self.assertEqual((status, body), (201, {"number": 7}))
        self.assertEqual(request.get_header("Authorization"), "token test-token")
        self.assertEqual(request.get_header("Idempotency-key"), "marker-7")
        self.assertIn(b"mb-dispatch:marker-7", request.data)

    def test_https_transport_rejects_plain_http_and_masks_failure(self):
        with self.assertRaisesRegex(RuntimeError, self.host.ERROR):
            self.host.HttpsTransport("http://gitea.example", "token")
        transport = self.host.HttpsTransport("https://gitea.example", "token",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("secret")))
        with self.assertRaisesRegex(RuntimeError, self.host.ERROR) as raised:
            transport(self.api.ApiRequest("GET", "/x", None, None))
        self.assertNotIn("secret", str(raised.exception))

    def test_https_reconcile_covers_issue_creation_and_label_replacement(self):
        marker = "operation-7"

        class JsonResponse:
            status = 200

            def __init__(self, value): self.value = value
            def __enter__(self): return self
            def __exit__(self, *_args): return None
            def read(self): return json.dumps(self.value).encode()

        def opener(request, timeout):
            self.assertEqual(timeout, 30)
            if request.full_url.endswith("/issues?state=all&limit=50"):
                return JsonResponse([{"number": 7, "title": "new", "body": f"<!-- mb-dispatch:{marker} -->"}])
            if request.full_url.endswith("/issues/7/comments?limit=50"):
                return JsonResponse([{"id": 8, "body": f"<!-- mb-dispatch:{marker} -->"}])
            if request.full_url.endswith("/pulls?state=all&limit=50"):
                return JsonResponse([{"number": 4, "title": "new", "head": {"ref": "t7-new"},
                                      "body": f"<!-- mb-dispatch:{marker} -->"}])
            if request.full_url.endswith("/pulls/4"):
                return JsonResponse({"merged": True, "merge_commit_sha": "a" * 40})
            return JsonResponse({"state": "closed", "labels": [{"id": 2}, {"id": 9}]})

        transport = self.host.HttpsTransport("https://gitea.example/api/v1", "token", opener)
        created = transport.reconcile(self.api.ApiRequest(
            "POST", "/repos/owner/repo/issues", {"title": "new", "body": "body"}, marker))
        labelled = transport.reconcile(self.api.ApiRequest(
            "PATCH", "/repos/owner/repo/issues/7", {"labels": [9, 2]}, marker))
        closed = transport.reconcile(self.api.ApiRequest(
            "PATCH", "/repos/owner/repo/issues/7", {"state": "closed"}, marker))
        commented = transport.reconcile(self.api.ApiRequest(
            "POST", "/repos/owner/repo/issues/7/comments", {"body": "done"}, marker))
        pulled = transport.reconcile(self.api.ApiRequest(
            "POST", "/repos/owner/repo/pulls", {"head": "t7-new", "title": "new"}, marker))
        merged = transport.reconcile(self.api.ApiRequest(
            "POST", "/repos/owner/repo/pulls/4/merge", {"Do": "rebase"}, marker))
        self.assertEqual(created[1]["number"], 7)
        self.assertEqual(labelled[0], 200)
        self.assertEqual(closed[1]["state"], "closed")
        self.assertEqual(commented[1]["id"], 8)
        self.assertEqual(pulled[1]["number"], 4)
        self.assertEqual(merged, (200, {"sha": "a" * 40}))

    def test_pull_reconcile_requires_operation_marker_in_remote_body(self):
        class PullResponse:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *_args): return None
            def read(self): return json.dumps([{"number": 4, "title": "new",
                "head": {"ref": "t7-new"}, "body": "unrelated"}]).encode()
        def opener(_request, timeout):
            self.assertEqual(timeout, 30)
            return PullResponse()
        transport = self.host.HttpsTransport("https://gitea.example/api/v1", "token", opener)
        recovered = transport.reconcile(self.api.ApiRequest(
            "POST", "/repos/owner/repo/pulls", {"head": "t7-new", "title": "new"},
            "operation-marker"))
        self.assertIsNone(recovered)

    def test_repository_origin_binding_is_exact_and_redacted(self):
        root = Path.cwd()
        with patch.object(self.host.subprocess, "run", return_value=SimpleNamespace(
            stdout="https://gitea.example/owner/repo.git\n")):
            self.host._assert_git_origin(root, "https://gitea.example/owner/repo.git")
        with patch.object(self.host.subprocess, "run", return_value=SimpleNamespace(
            stdout="https://other.example/owner/repo.git\n")), self.assertRaisesRegex(
                RuntimeError, self.host.ERROR
        ) as raised:
            self.host._assert_git_origin(root, "https://gitea.example/owner/repo.git")
        self.assertNotIn("other.example", str(raised.exception))

    def test_bare_git_local_merge_pushes_whole_branch_and_cleans_temporary_tree(self):
        def git(cwd, *args):
            return subprocess.run(("git", *args), cwd=cwd, text=True, capture_output=True,
                                  check=True).stdout.strip()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); bare = root / "remote.git"; source = root / "source"; worktrees = root / "worktrees"
            bare.mkdir(); source.mkdir(); worktrees.mkdir()
            git(bare, "init", "--bare"); git(source, "init", "-b", "main")
            git(source, "config", "user.name", "test"); git(source, "config", "user.email", "test@example.com")
            (source / "base.txt").write_text("base", encoding="utf-8"); git(source, "add", "."); git(source, "commit", "-m", "base")
            git(source, "remote", "add", "origin", str(bare)); git(source, "push", "-u", "origin", "main")
            git(source, "checkout", "-b", "t9-feature"); (source / "feature.txt").write_text("feature", encoding="utf-8")
            git(source, "add", "."); git(source, "commit", "-m", "feature"); git(source, "push", "origin", "t9-feature")
            backend = self.host.GitBackend(str(bare), source, worktrees, "token",
                ((sys.executable, "-c", "import json; print(json.dumps({'red':False,'chain':'全链','t3_bound':'match','red_items':[]}))"),),
                lambda number: (200, {"body": f"分支 `t{number}-feature`\n- [ ] criterion"}))
            self.assertFalse(backend.precheck(9, "t9-feature")["red"])
            result = backend.local_merge("t9-feature", {})
            git(source, "fetch", "origin", "main")
            self.assertEqual(git(source, "show", "origin/main:feature.txt"), "feature")
            self.assertTrue(backend.verify(9, "t9-feature", result["commit"]))
            self.assertEqual(list(worktrees.iterdir()), [])

    def test_git_backend_rejects_issue_branch_mismatch_before_fetch_or_probe(self):
        calls = []
        backend = self.host.GitBackend("https://example/repo.git", Path.cwd(), Path.cwd(),
            "token", (("probe",),), lambda _number: (
                200, {"body": "分支 `t12-other`\n- [ ] issue criterion"}))
        with patch.object(self.host.GitBackend, "_git",
                          side_effect=lambda *_args, **_kwargs: calls.append(1)), \
                self.assertRaisesRegex(RuntimeError, self.host.ERROR):
            backend.precheck(11, "t11-head")
        self.assertEqual(calls, [])

    def test_route_launcher_requires_verified_actual_report_and_bound_cwd(self):
        routing = self.host.provider_routing
        report = {"provider": "p", "model": "m", "api": "https://api.example:443/v1",
                  "reasoning_effort": "high", "service_tier": "default", "session_id": "session-1"}
        with tempfile.TemporaryDirectory() as temporary:
            cwd = Path(temporary)
            spec = routing.AttemptSpec("pool", "strong", "bucket", "p", "m",
                "https://api.example:443/v1", "high", "default",
                (sys.executable, "-c", f"import json; print(json.dumps({report!r}))"))
            result = self.host.route_launcher(spec, SimpleNamespace(
                platform="zcode", site_key="e" * 64, worktree=cwd))
        self.assertTrue(result.success)
        self.assertEqual(result.session_id, "session-1")
        self.assertEqual(result.actual.model.value, "m")

    def test_current_generation_rehashes_actual_files_and_hud_reads_same_store(self):
        from mb_dispatch_core import identity, state

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files = {name: root / f"{name}.json" for name in ("config", "pointer", "task", "source")}
            files["config"].write_text("{}", encoding="utf-8")
            files["pointer"].write_text('{"revision":3,"release_id":"dev.1"}', encoding="utf-8")
            files["task"].write_text("task", encoding="utf-8")
            files["source"].write_text("source", encoding="utf-8")
            environment = {f"MB_DISPATCH_{name.upper()}_FILE": str(path) for name, path in files.items()}
            environment["MB_DISPATCH_SITE_URL"] = "https://gitea.example/owner/repo"
            with patch.dict(self.host.os.environ, environment, clear=False):
                first = self.host.current_generation()
                files["task"].write_text("changed", encoding="utf-8")
                second = self.host.current_generation()
            self.assertNotEqual(first.task_sha256, second.task_sha256)
            namespace = identity.derive_consumer_namespaces(
                identity.parse_site_identity(environment["MB_DISPATCH_SITE_URL"], platform="zcode"), "state-v1")["state"]
            state_root = root / "state"; state_root.mkdir()
            with state.StateStore.create(state_root, namespace) as store:
                with store.transaction() as transaction:
                    transaction.put("runs", "native/appserver/7", {"status": "completed"})
                view = self.huddata.read_snapshot(store, {"runs": ("native/appserver/7",)})
            self.assertEqual(view["runs"]["native/appserver/7"]["status"], "completed")

    def test_business_adapter_rejects_nonzero_launcher_before_completed(self):
        adapter = self.patrol.BusinessAdapter(
            object(), "owner/repo", lambda _number: SimpleNamespace(returncode=7),
            lambda *_args: SimpleNamespace(returncode=0),
            lambda *_args: SimpleNamespace(returncode=0), lambda: (),
            lambda *_args: True, lambda: False, lambda _number: "",
        )
        with self.assertRaisesRegex(RuntimeError, self.patrol.ERROR):
            adapter.run({"spawn": ("7",), "review": (), "recover": ()})

    def test_housekeeper_quarantines_only_clean_merged_t_branch_and_rejects_root(self):
        def git(cwd, *args):
            return subprocess.run(("git", *args), cwd=cwd, text=True, capture_output=True,
                                  check=True).stdout.strip()

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); bare = root / "remote.git"; source = root / "source"
            worktrees = root / "worktrees"; candidate = worktrees / "t2-clean"
            bare.mkdir(); source.mkdir(); worktrees.mkdir()
            git(bare, "init", "--bare"); git(source, "init", "-b", "main")
            git(source, "config", "user.name", "test")
            git(source, "config", "user.email", "test@example.com")
            (source / "base.txt").write_text("base", encoding="utf-8")
            git(source, "add", "."); git(source, "commit", "-m", "base")
            git(source, "remote", "add", "origin", str(bare)); git(source, "push", "origin", "main")
            git(source, "branch", "t2-clean"); git(source, "push", "origin", "t2-clean")
            git(source, "worktree", "add", str(candidate), "t2-clean")
            moved = self.host.housekeeper(worktrees, (candidate,), source)
            self.assertEqual(Path(moved[0]), candidate)
            self.assertFalse(candidate.exists())
            with self.assertRaisesRegex(RuntimeError, self.host.ERROR):
                self.host.housekeeper(worktrees, (worktrees,), source)

    def test_default_business_wiring_uses_real_writer_heartbeat_and_t3_evidence(self):
        class Store:
            namespace = "namespace"
            def __init__(self): self.values = {}

            def get(self, domain, key):
                return {"status": "active", "writer_id": "legacy", "site_key": "f" * 64,
                        "expires_at": 9999999999.0} if (domain, key) == (
                    "heartbeat", "native/legacy-writer") else None

        client = SimpleNamespace(repository="owner/repo", get=lambda _path: (
            200, {"body": "分支 `t3-work`", "state": "open", "labels": [{"name": "S-审查"}]}))
        environment = {
            "MB_DISPATCH_SITE_URL": "https://gitea.example/owner/repo",
            "MB_DISPATCH_LAUNCH_ARGV_JSON": '["launch"]',
            "MB_DISPATCH_REVIEW_ARGV_JSON": '["review"]',
            "MB_DISPATCH_RECOVER_ARGV_JSON": '["recover"]',
            "MB_DISPATCH_HOUSEKEEP_CANDIDATES_JSON": "[]",
            "MB_DISPATCH_REVIEW_ACTOR": "reviewer",
            "MB_DISPATCH_T3_CRITERIA_JSON": '["one","two"]',
        }
        with tempfile.TemporaryDirectory() as temporary, patch.dict(
            self.host.os.environ, environment, clear=False
        ), patch.object(self.host, "default_api_client", return_value=client), patch.object(
            self.host, "_root", return_value=Path(temporary)
        ), patch.object(self.host.identity, "parse_site_identity", return_value=SimpleNamespace(
            site_key="f" * 64)), patch.object(self.host.spawn, "verified_worktree",
            return_value=Path(temporary)), patch.object(self.host, "_review_binding", return_value=(
                "b" * 40, "a" * 64, '["one","two"]', "c" * 64)):
            adapter = self.host.default_business_adapter(Store())
            self.assertTrue(adapter.writer_active())
            self.assertTrue(adapter.evidence_validator(3, [{
                "user": {"login": "reviewer"},
                "body": "\n".join(("### T3 预审报告", "issue: #3", "head: " + "b" * 40,
                    "diff-sha256: " + "a" * 64, "criteria-sha256: " + "c" * 64,
                    'criteria-order: ["one","two"]')),
            }]))
            self.assertFalse(adapter.evidence_validator(3, [{"body": "delivery receipt"}]))

    def test_business_adapter_binds_each_issue_to_its_own_worktree_and_evidence(self):
        class Store:
            namespace = "namespace"
            def __init__(self): self.values = {}

            def get(self, domain, key):
                if (domain, key) == ("heartbeat", "native/legacy-writer"):
                    return {"status": "active", "writer_id": "legacy", "site_key": "f" * 64,
                            "expires_at": 9999999999.0}
                return self.values.get((domain, key))
            def transaction(self): return self
            def __enter__(self): return self
            def __exit__(self, *_args): return None
            def put(self, domain, key, value): self.values[(domain, key)] = value

        issues = {
            2: {"body": "分支 `t2-two`\n- [ ] one", "state": "open", "labels": [{"name": "S-排队"}]},
            3: {"body": "分支 `t3-three`\n- [ ] one", "state": "open", "labels": [{"name": "S-审查"}]},
        }
        client = SimpleNamespace(repository="owner/repo", get=lambda path: (
            200, issues[int(path.rsplit("/", 1)[-1])]))
        environment = {
            "MB_DISPATCH_SITE_URL": "https://gitea.example/owner/repo",
            "MB_DISPATCH_LAUNCH_ARGV_JSON": '["launch"]',
            "MB_DISPATCH_REVIEW_ARGV_JSON": '["review"]',
            "MB_DISPATCH_RECOVER_ARGV_JSON": '["recover"]',
            "MB_DISPATCH_HOUSEKEEP_CANDIDATES_JSON": "[]",
            "MB_DISPATCH_REVIEW_ACTOR": "reviewer",
            "MB_DISPATCH_T3_CRITERIA_JSON": '["one"]',
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = {2: root / "t2-two", 3: root / "t3-three"}
            for path in paths.values(): path.mkdir()
            launches = []
            def verified(_worktrees, spec, _repository): return paths[spec.issue_number]
            def binding(cwd, _criteria):
                number = 2 if cwd.name == "t2-two" else 3
                return str(number) * 40, str(number) * 64, '["one"]', str(number + 3) * 64
            store = Store()
            def completed(number, argv, cwd, site_key, action_id):
                launches.append((number, argv, cwd, site_key))
                return SimpleNamespace(returncode=0, stdout=json.dumps({
                    "operation_id": action_id, "remote_effect_id": f"effect-{number}"}))
            with patch.dict(self.host.os.environ, environment, clear=False), patch.object(
                self.host, "default_api_client", return_value=client
            ), patch.object(self.host, "_root", return_value=root), patch.object(
                self.host.identity, "parse_site_identity", return_value=SimpleNamespace(
                    site_key="f" * 64)), patch.object(
                self.host.spawn, "verified_worktree", side_effect=verified), patch.object(
                self.host, "_review_binding", side_effect=binding), patch.object(
                self.host, "launcher", side_effect=completed), patch.object(
                self.host, "reviewer", side_effect=completed):
                adapter = self.host.default_business_adapter(store, "cycle-1")
                threads = (threading.Thread(target=adapter.launcher, args=(2,)),
                           threading.Thread(target=adapter.reviewer, args=(3, [])))
                for thread in threads: thread.start()
                for thread in threads: thread.join()
                body = "\n".join(("### T3 预审报告", "issue: #3", "head: " + "3" * 40,
                    "diff-sha256: " + "3" * 64, "criteria-sha256: " + "6" * 64,
                    'criteria-order: ["one"]'))
                self.assertTrue(adapter.evidence_validator(3, [{
                    "user": {"login": "reviewer"}, "body": body}]))
            self.assertEqual([item[2].name for item in launches], ["t2-two", "t3-three"])
            self.assertEqual(adapter.reconciler("spawn", 2), "succeeded")


    def test_business_command_rejects_empty_rc0_and_accepts_bound_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            cwd = Path(temporary).resolve()
            receipt = json.dumps({"action": "review", "issue": 7,
                                  "status": "completed", "worktree": str(cwd)})
            rejected = self.host.business_command(
                "review", 7, (sys.executable, "-c", "pass"), cwd, "a" * 64)
            accepted = self.host.business_command(
                "review", 7, (sys.executable, "-c", f"print({receipt!r})"),
                cwd, "a" * 64)
        self.assertEqual(rejected.returncode, 70)
        self.assertEqual(accepted.returncode, 0)

    def test_business_command_produces_bound_operation_marker_from_environment(self):
        with tempfile.TemporaryDirectory() as temporary:
            cwd = Path(temporary).resolve()
            child = (sys.executable, "-c", (
                "import json,os;print(json.dumps({'action':'recover','issue':9,"
                "'status':'completed','worktree':os.getcwd(),'operation_id':"
                "os.environ['MB_DISPATCH_ACTION_ID'],'remote_effect_id':'remote-9'}))"))
            result = self.host.business_command(
                "recover", 9, child, cwd, "a" * 64, "cycle-9:recover:9")
        self.assertEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
