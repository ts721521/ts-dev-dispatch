from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "platforms/zcode/overlays/0.2.0-dev.1"
NATIVE = OVERLAY / "native/project/.zcode/skills/mb-dispatch/scripts"
GENERIC = OVERLAY / "generic/payload/mb-dispatch/scripts"


def purge_external_core() -> None:
    source_root = (ROOT / "src").resolve()
    for name, module in tuple(sys.modules.items()):
        if name != "mb_dispatch_core" and not name.startswith("mb_dispatch_core."):
            continue
        module_file = getattr(module, "__file__", None)
        if module_file is None or not Path(module_file).resolve().is_relative_to(source_root):
            sys.modules.pop(name, None)


def load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def init_git(path: Path, branch: str) -> None:
    subprocess.run(("git", "init", "-b", branch), cwd=path, check=True,
                   text=True, capture_output=True)
    subprocess.run(("git", "remote", "add", "origin",
                    "https://example.com/owner/repo.git"), cwd=path, check=True,
                   text=True, capture_output=True)


class MemoryTransaction:
    def __init__(self, owner): self.owner = owner
    def __enter__(self): return self
    def __exit__(self, *_args): return None
    def get(self, _domain, key): return self.owner.values.get(key)
    def put(self, _domain, key, value): self.owner.values[key] = value
    def append(self, _domain, _key, event, _value): self.owner.events.append(event)


class MemoryStore:
    def __init__(self): self.values, self.events = {}, []
    def get(self, _domain, key): return self.values.get(key)
    def transaction(self): return MemoryTransaction(self)


class ProductionApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.modules = [
            load("zcode_native_prod_api", NATIVE / "api.py"),
            load("zcode_generic_prod_api", GENERIC / "api.py"),
        ]

    def test_reads_are_forwarded_without_mutation_overhead(self) -> None:
        for module in self.modules:
            seen = []
            result = module.request(lambda item, seen=seen: seen.append(item) or (200, {"ok": True}), "get", "/issues")
            self.assertEqual(result, (200, {"ok": True}))
            self.assertEqual(seen[0].method, "GET")
            self.assertIsNone(seen[0].idempotency_key)

    def test_mutation_retry_key_is_stable_and_override_is_preserved(self) -> None:
        for module in self.modules:
            seen = []
            transport = lambda item, seen=seen: seen.append(item) or (201, {})
            module.request(transport, "POST", "/issues/7/comments", payload={"body": "done"})
            module.request(transport, "POST", "/issues/7/comments", payload={"body": "done"})
            self.assertEqual(seen[-2].idempotency_key, seen[-1].idempotency_key)
            self.assertTrue(seen[-1].idempotency_key.startswith("mb-dispatch-"))
            module.request(transport, "DELETE", "/issues/7", idempotency_key="operation-7")
            self.assertEqual(seen[-1].idempotency_key, "operation-7")

    def test_explicit_idempotency_key_cannot_be_reused_for_different_request(self) -> None:
        for module in self.modules:
            store = MemoryStore()
            module.request(lambda _request: (201, {"id": 1}), "POST", "/items",
                payload={"value": 1}, idempotency_key="same-key", store=store,
                reconcile=lambda _operation: None, operation_id="cycle-1")
            reconciles = []
            with self.assertRaisesRegex(RuntimeError, module.ERROR):
                module.request(lambda _request: self.fail("must not execute"), "POST", "/items",
                    payload={"value": 2}, idempotency_key="same-key", store=store,
                    reconcile=lambda operation, sink=reconciles: sink.append(operation),
                    operation_id="cycle-1")
            self.assertEqual(reconciles, [])

    def test_persisted_mutations_require_operation_identity_and_allow_later_cycles(self) -> None:
        for module in self.modules:
            store, effects = MemoryStore(), []
            transport = lambda operation, effects=effects: effects.append(
                operation.idempotency_key) or (201, {})
            with self.assertRaisesRegex(RuntimeError, module.ERROR):
                module.request(transport, "POST", "/issues/7/comments",
                               payload={"body": "same"}, store=store)
            for operation_id in ("cycle-1", "cycle-1", "cycle-2"):
                try:
                    module.request(transport, "POST", "/issues/7/comments",
                                   payload={"body": "same"}, store=store,
                                   reconcile=lambda _operation: (201, {}),
                                   operation_id=operation_id)
                except RuntimeError:
                    self.fail("operation identity should make retry reconcilable")
            self.assertEqual(len(effects), 2)
            self.assertNotEqual(effects[0], effects[1])

    def test_transport_errors_have_stable_public_error(self) -> None:
        for module in self.modules:
            with self.assertRaisesRegex(RuntimeError, module.ERROR) as raised:
                module.request(lambda _item: (_ for _ in ()).throw(OSError("secret")), "GET", "/issues")
            self.assertIsNone(raised.exception.__cause__)
            self.assertIsNone(raised.exception.__context__)

    def test_mutation_unknown_result_reconciles_without_second_side_effect(self) -> None:
        for module in self.modules:
            store, effects = MemoryStore(), []
            def uncertain(operation, effects=effects):
                effects.append(operation.idempotency_key)
                raise OSError("response lost with secret")
            with self.assertRaisesRegex(RuntimeError, module.ERROR):
                module.request(uncertain, "POST", "/issues", payload={"title": "x"}, store=store,
                               operation_id="cycle-1")
            result = module.request(
                uncertain, "POST", "/issues", payload={"title": "x"}, store=store,
                reconcile=lambda operation: (201, {"marker": operation.idempotency_key}),
                operation_id="cycle-1",
            )
            self.assertEqual(result[0], 201)
            self.assertEqual(len(effects), 1)
            self.assertEqual(store.events, ["api-intent", "api-unknown", "api-result"])

    def test_mutation_result_is_reused_from_real_state_store(self) -> None:
        purge_external_core()
        source = str(ROOT / "src")
        sys.path.insert(0, source)
        try:
            from mb_dispatch_core import identity, state
        finally:
            sys.path.remove(source)

        namespace = identity.derive_consumer_namespaces(
            identity.parse_site_identity("https://example.com/owner/repo", platform="zcode"),
            "state-v1",
        )["state"]
        for module in self.modules:
            with tempfile.TemporaryDirectory() as temporary, state.StateStore.create(
                Path(temporary), namespace
            ) as store:
                effects = []
                transport = lambda operation, effects=effects: effects.append(operation.idempotency_key) or (201, {"number": 9})
                first = module.request(transport, "POST", "/issues", payload={"title": "x"}, store=store,
                                       operation_id="cycle-1")
                second = module.request(transport, "POST", "/issues", payload={"title": "x"}, store=store,
                                        reconcile=lambda _operation: (201, {"number": 9}), operation_id="cycle-1")
                self.assertEqual((first, second), ((201, {"number": 9}),) * 2)
                self.assertEqual(len(effects), 1)
                entry = store.get("runs", "api/" + effects[0])
                self.assertNotIn("payload", entry)
                self.assertNotIn("response", entry)

    def test_two_state_store_connections_claim_one_remote_side_effect(self) -> None:
        source = str(ROOT / "src")
        sys.path.insert(0, source)
        try:
            from mb_dispatch_core import identity, state
        finally:
            sys.path.remove(source)

        namespace = identity.derive_consumer_namespaces(
            identity.parse_site_identity("https://example.com/owner/repo", platform="zcode"),
            "state-v1",
        )["state"]
        for module in self.modules:
            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                state.StateStore.create(root, namespace).close()
                entered, release = threading.Event(), threading.Event()
                effects, results, errors = [], [], []

                def transport(_operation, effects=effects, entered=entered, release=release):
                    effects.append(1)
                    entered.set()
                    release.wait(5)
                    return 201, {"number": 11}

                def first(root=root, results=results, module=module, transport=transport):
                    with state.StateStore.open(root, namespace) as store:
                        results.append(module.request(transport, "POST", "/issues",
                            payload={"title": "same"}, store=store, reconcile=lambda _op: None,
                            operation_id="cycle-1"))

                def second(root=root, errors=errors, module=module, transport=transport,
                           entered=entered, release=release):
                    entered.wait(5)
                    try:
                        with state.StateStore.open(root, namespace) as store:
                            module.request(transport, "POST", "/issues", payload={"title": "same"},
                                           store=store, reconcile=lambda _op: None,
                                           operation_id="cycle-1")
                    except RuntimeError as error:
                        errors.append(str(error))
                    finally:
                        release.set()

                left, right = threading.Thread(target=first), threading.Thread(target=second)
                left.start(); right.start(); left.join(10); right.join(10)
                self.assertEqual(effects, [1])
                self.assertEqual(results, [(201, {"number": 11})])
                self.assertEqual(errors, [module.ERROR])

    def test_cli_surface_keeps_common_commands_and_marks_accept_incomplete(self) -> None:
        for module in self.modules:
            calls, output = [], []
            client = module.ApiClient(lambda request, calls=calls: calls.append(request) or (200, []), "owner/repo")
            self.assertEqual(module.main(["comments", "7", "3"], client=client, output=output.append), 0)
            self.assertIn("/issues/7/comments?limit=3", calls[0].path)
            with self.assertRaisesRegex(RuntimeError, module.ERROR):
                module.main(["accept", "7", "t7-work", "title", "review"], client=client, output=output.append)

    def test_issue_and_label_commands_keep_queue_and_non_state_labels(self) -> None:
        for module in self.modules:
            calls = []

            def transport(request, calls=calls):
                calls.append(request)
                if request.path.endswith("/labels?limit=100"):
                    return 200, [{"id": 2, "name": "S-排队"}, {"id": 3, "name": "S-执行"}]
                if request.method == "GET" and request.path.endswith("/issues/7"):
                    return 200, {"labels": [{"id": 8, "name": "platform:zcode"},
                                             {"id": 2, "name": "S-排队"}]}
                return 201, {"number": 7}

            client = module.ApiClient(transport, "owner/repo")
            self.assertEqual(module.main(["issue", "new", "body"], client=client,
                                         output=lambda _value: None), 0)
            issue_request = next(item for item in calls if item.method == "POST")
            self.assertEqual(issue_request.payload["labels"], [2])
            calls.clear()
            self.assertEqual(module.main(["label", "7", "S-执行"], client=client,
                                         output=lambda _value: None), 0)
            label_request = next(item for item in calls if item.method == "PUT")
            self.assertEqual(label_request.payload["labels"], [8, 3])

    def test_generic_cli_matches_legacy_stdout_exit_and_http_sequence(self) -> None:
        module = self.modules[1]
        calls = []

        def transport(request):
            calls.append((request.method, request.path, request.payload))
            if request.path.endswith("/labels?limit=100"):
                return 200, [{"id": 2, "name": "S-排队"}, {"id": 3, "name": "S-执行"}]
            if request.path.endswith("issues?state=all&type=issues&limit=50"):
                return 200, [{"number": 7, "title": "work", "state": "open",
                              "labels": [{"id": 2, "name": "S-排队"}]}]
            if request.method == "GET" and request.path.endswith("/issues/7"):
                return 200, {"labels": [{"id": 8, "name": "platform:zcode"}]}
            if request.path.endswith("/comments?limit=1"):
                return 200, [{"created_at": "2026-09-14T12:34:00Z",
                              "user": {"login": "reviewer"}, "body": "done"}]
            if request.method == "POST" and request.path.endswith("/issues"):
                return 201, {"number": 7, "html_url": "https://gitea.example/issues/7"}
            if request.method == "PUT":
                return 200, [{"name": "platform:zcode"}, {"name": "S-执行"}]
            if request.path.endswith("/pulls"):
                return 201, {"number": 4}
            if request.path.endswith("/merge"):
                return 200, {"message": "merged"}
            return 200, {}

        client = module.ApiClient(transport, "owner/repo")

        def invoke(argv):
            output = []
            calls.clear()
            code = module.main(argv, client=client, output=output.append)
            return code, tuple(output), tuple(calls)

        self.assertEqual(invoke(["comment", "7", "done"])[0:2],
                         (0, ("comment -> #7 (200)",)))
        self.assertEqual(invoke(["close", "7"])[0:2], (0, ("close #7 (200)",)))
        self.assertEqual(invoke(["pr", "t7-work", "title", "body"])[0:2],
                         (0, ("PR #4 (201)",)))
        self.assertEqual(invoke(["merge", "4"])[0:2], (0, ("merge PR #4 (200) merged",)))
        code, output, sequence = invoke(["comments", "7", "1"])
        self.assertEqual((code, output), (0, ("===== [12:34] reviewer =====", "done")))
        self.assertEqual(sequence[0][1], "/repos/owner/repo/issues/7/comments?limit=1")
        code, output, sequence = invoke(["issue", "new", "branch t<N>-work"])
        self.assertEqual(code, 0)
        self.assertEqual(output, ("issue #7 (201) https://gitea.example/issues/7",
                                  "issue #7 body 占位符已回填为 t7（二次 PATCH）"))
        self.assertEqual([item[0] for item in sequence], ["GET", "POST", "PATCH"])
        code, output, sequence = invoke(["label", "7", "S-执行"])
        self.assertEqual((code, output), (0, ("issue #7 labels -> ['platform:zcode', 'S-执行']",)))
        self.assertEqual([item[0] for item in sequence], ["GET", "GET", "PUT"])
        code, output, sequence = invoke(["board"])
        self.assertEqual((code, output), (0, ("\n== S-排队 ==", "  #7 work []")))
        self.assertEqual([item[1] for item in sequence], [
            "/repos/owner/repo/labels?limit=100",
            "/repos/owner/repo/issues?state=all&type=issues&limit=50",
        ])
        failing = module.ApiClient(lambda _request: (500, {}), "owner/repo")
        output = []
        self.assertEqual(module.main(["comment", "7", "x"], client=failing,
                                     output=output.append), 1)
        self.assertEqual(output, ["comment -> #7 (500)"])

    def test_client_close_closes_state_store_and_masks_store_failure(self) -> None:
        for module in self.modules:
            closed = []
            client = module.ApiClient(lambda _request: (200, {}), "owner/repo",
                                      type("Store", (), {"close": lambda _self, closed=closed:
                                          closed.append(1)})())
            client.close()
            self.assertEqual(closed, [1])
            failed = module.ApiClient(lambda _request: (200, {}), "owner/repo",
                                      type("Store", (), {"close": lambda _self: (_ for _ in ()).throw(
                                          OSError("secret"))})())
            with self.assertRaisesRegex(RuntimeError, module.ERROR) as raised:
                failed.close()
            self.assertNotIn("secret", str(raised.exception))

    def test_lint_overlays_preserve_review_behavior_and_fail_closed_hud_smoke(self) -> None:
        pairs = (
            (ROOT / "sources/legacy/native/scripts", NATIVE),
            (ROOT / "sources/legacy/generic-zip/mb-dispatch/scripts", GENERIC),
        )
        for source_root, candidate_root in pairs:
            for name in ("new_meta_review.py",):
                expected = (source_root / name).read_text(encoding="utf-8")
                expected = expected.removeprefix("# -*- coding: utf-8 -*-\n")
                expected = re.sub(r"  # noqa: PLC0415[^\n]*", "", expected)
                if name == "new_meta_review.py":
                    before, separator, after = expected.rpartition(
                        "    header, body_tpl = load_template()"
                    )
                    self.assertTrue(separator)
                    expected = before + "    _header, body_tpl = load_template()" + after
                    if candidate_root == GENERIC:
                        expected = expected.replace(".agents/skills/mb-dispatch/", "")
                self.assertEqual((candidate_root / name).read_text(encoding="utf-8"), expected)
            smoke = (candidate_root / "hud_smoke.py").read_text(encoding="utf-8")
            self.assertIn("HUD visual smoke unsupported by this candidate", smoke)
            self.assertIn("return 2", smoke)

    def test_current_cli_command_inventory_is_accounted_for(self) -> None:
        baseline = ROOT / "platforms/zcode/mb-dispatch/candidates/0.2.0-dev.0/mechanical-baseline/native/scripts/api.py"
        names = {node.name for node in ast.parse(baseline.read_text(encoding="utf-8")).body
                 if isinstance(node, ast.FunctionDef)}
        self.assertTrue({"cmd_board", "cmd_issue", "cmd_label", "cmd_comment", "cmd_comments",
                         "cmd_close", "cmd_pr", "cmd_merge", "cmd_accept"}.issubset(names))
        for module in self.modules:
            output = []
            client = module.ApiClient(lambda _request: (200, {}), "owner/repo")
            with self.assertRaisesRegex(RuntimeError, module.ERROR):
                module.main(["accept", "7", "t7-work", "title", "review"], client=client, output=output.append)

    def test_accept_contract_remote_merge_and_exact_terminal_state(self) -> None:
        for module in self.modules:
            store, calls, output = MemoryStore(), [], []
            def transport(request, calls=calls):
                calls.append((request.method, request.path, request.payload))
                if request.path.endswith("/labels?limit=100"): return 200, [{"id": 1, "name": "S-已合"}]
                if request.method == "GET" and request.path.endswith("/issues/7"): return 200, {"labels": []}
                if "pulls?state=open" in request.path: return 200, []
                if request.path.endswith("/pulls"): return 201, {"number": 4}
                if request.path.endswith("/merge"): return 200, {"sha": "a" * 40}
                return 200, {}
            backend = module.CloseoutBackend(
                lambda _number, _head: {"red": False, "chain": "全链", "t3_bound": "match"},
                lambda _head, _resolves: self.fail("local fallback should not run"),
                lambda number, head, commit: (number, head, commit) == (7, "t7-work", "a" * 40),
            )
            client = module.ApiClient(transport, "owner/repo", store, lambda _op: None, backend,
                                      "accept-7")
            code = module.main(["accept", "7", "t7-work", "title", "> evidence"],
                               client=client, output=output.append)
            self.assertEqual(code, 0)
            self.assertEqual(store.values["accept/7"]["state"], "result")
            self.assertTrue(any(path.endswith("/issues/7/comments") for _, path, _ in calls))

    def test_accept_fallback_and_precheck_failure_are_fail_closed(self) -> None:
        for module in self.modules:
            local_calls = []
            def transport(request):
                if request.path.endswith("/labels?limit=100"): return 200, [{"id": 1, "name": "S-已合"}]
                if request.method == "GET" and request.path.endswith("/issues/8"): return 200, {"labels": []}
                if "pulls?state=open" in request.path: return 200, [{"number": 3, "head": {"ref": "t8-work"}}]
                if request.path.endswith("/merge"): return 405, {}
                return 200, {}
            backend = module.CloseoutBackend(
                lambda _number, _head: {"red": False},
                lambda head, resolves, local_calls=local_calls: local_calls.append((head, resolves)) or {"commit": "b" * 40},
                lambda *_args: True,
            )
            client = module.ApiClient(transport, "owner/repo", MemoryStore(), lambda _op: None,
                                      backend, "accept-8")
            self.assertEqual(module.accept(client, ["8", "t8-work", "title", "review", "--resolve", "x.py=ours"])[1]["method"], "local-merge")
            self.assertEqual(local_calls, [("t8-work", {"x.py": "ours"})])
            denied = module.CloseoutBackend(lambda *_args: {"red": True, "red_items": ["⑥ mismatch"]},
                                             backend.local_merge, backend.verify)
            client = module.ApiClient(transport, "owner/repo", MemoryStore(), lambda _op: None,
                                      denied, "accept-8-denied")
            with self.assertRaisesRegex(RuntimeError, module.ERROR):
                module.accept(client, ["8", "t8-work", "title", "review"])

    def test_accept_does_not_fallback_on_arbitrary_server_failure(self) -> None:
        for module in self.modules:
            local_calls = []
            def transport(request):
                if request.path.endswith("/labels?limit=100"): return 200, [{"id": 1, "name": "S-已合"}]
                if request.method == "GET" and request.path.endswith("/issues/10"): return 200, {"labels": []}
                if "pulls?state=open" in request.path: return 200, [{"number": 5, "head": {"ref": "t10-work"}}]
                if request.path.endswith("/merge"): return 500, {"error_kind": "server_error"}
                return 200, {}
            backend = module.CloseoutBackend(lambda *_args: {"red": False},
                lambda *_args, local_calls=local_calls: local_calls.append(1) or {"commit": "f" * 40}, lambda *_args: True)
            client = module.ApiClient(transport, "owner/repo", MemoryStore(), lambda _op: None,
                                      backend, "accept-10")
            with self.assertRaisesRegex(RuntimeError, module.ERROR):
                module.accept(client, ["10", "t10-work", "title", "review"])
            self.assertEqual(local_calls, [])

    def test_accept_verify_failure_has_no_terminal_issue_side_effects(self) -> None:
        for module in self.modules:
            calls = []
            def transport(request, sink=calls):
                sink.append((request.method, request.path, request.payload))
                if "pulls?state=open" in request.path:
                    return 200, [{"number": 5, "head": {"ref": "t11-work"}}]
                if request.path.endswith("/merge"):
                    return 200, {"sha": "a" * 40}
                return 200, {}
            backend = module.CloseoutBackend(lambda *_args: {"red": False},
                lambda *_args: self.fail("fallback must not run"), lambda *_args: False)
            client = module.ApiClient(transport, "owner/repo", MemoryStore(),
                                      lambda _op: None, backend, "accept-11")
            with self.assertRaisesRegex(RuntimeError, module.ERROR):
                module.accept(client, ["11", "t11-work", "title", "review"])
            terminal = [(method, path) for method, path, _payload in calls
                        if "/issues/11" in path]
            self.assertEqual(terminal, [])


class ProductionSpawnPrecheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        purge_external_core()
        scripts = str(ROOT / "src")
        sys.path.insert(0, scripts)
        cls.native_spawn = load("zcode_native_prod_spawn", NATIVE / "spawn.py")
        cls.generic_spawn = load("zcode_generic_prod_spawn", GENERIC / "spawn.py")
        cls.native_precheck = load("zcode_native_prod_precheck", NATIVE / "precheck.py")
        cls.generic_precheck = load("zcode_generic_prod_precheck", GENERIC / "precheck.py")
        sys.path.remove(scripts)

    def test_native_dispatch_resolves_only_declared_worktree_and_dry_run_does_not_launch(self) -> None:
        launcher_calls = []
        decision = object()
        with tempfile.TemporaryDirectory() as temporary, patch.object(
            self.native_spawn, "dry_route", return_value=decision
        ) as route:
            root = Path(temporary)
            (root / "t12-fast-path").mkdir()
            init_git(root / "t12-fast-path", "t12-fast-path")
            skill = root / "skill"; skill.mkdir()
            result = self.native_spawn.dispatch(
                object(), object(), object(), object(), "run-12",
                lambda spec, context: launcher_calls.append((spec, context)), worktrees_root=temporary,
                issue_number=12, issue_body="分支 `t12-fast-path`", dry_run=True,
                site_key="a" * 64, skill_root=skill,
                repository_root=root / "t12-fast-path",
            )
        self.assertEqual(result.decision, decision)
        self.assertEqual(Path(result.worktree).name, "t12-fast-path")
        self.assertEqual(launcher_calls, [])
        route.assert_called_once()

    def test_generic_dispatch_delegates_without_scanning(self) -> None:
        expected = object()
        with tempfile.TemporaryDirectory() as temporary, patch.object(
            self.generic_spawn, "route", return_value=expected
        ) as route:
            root = Path(temporary); worktree = root / "t1-work"; worktree.mkdir()
            skill = root / "skill"; skill.mkdir()
            actual = self.generic_spawn.dispatch(object(), object(), object(),
                store=object(), run_id="run-1", launcher=lambda _spec, _context: None,
                worktree=str(worktree), worktrees_root=str(root), site_key="b" * 64,
                skill_root=str(skill))
        self.assertIs(actual, expected)
        self.assertEqual(route.call_count, 1)

    def test_native_launcher_receives_verified_cwd_and_zcode_binding(self) -> None:
        captured = []
        decision = object()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); worktree = root / "t3-work"; worktree.mkdir()
            init_git(worktree, "t3-work")
            skill = root / "skill"; skill.mkdir()
            def execute(_store, _config, _capabilities, _request, _run_id, attempt, **_kwargs):
                captured.append(attempt("attempt-spec")); return decision
            with patch.object(self.native_spawn, "execute_route", side_effect=execute):
                result = self.native_spawn.dispatch(object(), object(), object(), object(), "run-3",
                    lambda spec, context: (spec, context), worktrees_root=root, issue_number=3,
                    site_key="d" * 64, skill_root=skill, repository_root=worktree)
        spec, context = captured[0]
        self.assertEqual(spec, "attempt-spec")
        self.assertEqual((context.platform, context.site_key), ("zcode", "d" * 64))
        self.assertEqual(context.worktree, worktree)
        self.assertEqual(context.skill_root, skill)
        self.assertIs(result.decision, decision)

    def test_native_dispatch_reparses_git_identity_and_rejects_wrong_branch(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); worktree = root / "t4-work"; worktree.mkdir()
            init_git(worktree, "t5-other")
            skill = root / "skill"; skill.mkdir()
            with self.assertRaisesRegex(RuntimeError, self.native_spawn.NATIVE_ERROR):
                self.native_spawn.dispatch(
                    object(), object(), object(), object(), "run-4", lambda *_args: None,
                    worktrees_root=root, issue_number=4, site_key="d" * 64,
                    skill_root=skill, dry_run=True,
                    repository_root=worktree,
                )

    def test_generic_rejects_relative_outside_and_cross_platform_worktrees(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); inside = root / "inside"; inside.mkdir()
            skill = root / "skill"; skill.mkdir()
            common = {"config": object(), "capabilities": object(), "request": object(),
                "store": object(), "run_id": "run", "launcher": lambda *_args: None,
                "worktrees_root": str(root), "site_key": "c" * 64,
                "skill_root": str(skill), "dry_run": True}
            for changes in (
                {"worktree": "relative"},
                {"worktree": str(root.parent), "platform": "zcode"},
                {"worktree": str(inside), "platform": "codex"},
            ):
                with self.assertRaisesRegex(RuntimeError, self.generic_spawn.ERROR):
                    self.generic_spawn.dispatch(**(common | changes))

    def test_precheck_runs_each_explicit_probe_once(self) -> None:
        class Matrix:
            def __init__(self) -> None:
                self.calls = 0

            def require_verified(self, *, now=None) -> None:
                self.calls += 1

        matrix = Matrix()
        probe_calls = []
        with patch.object(self.generic_precheck.identity, "CapabilityMatrix", Matrix):
            result = self.generic_precheck.run_precheck(
                matrix, probes=(lambda: probe_calls.append(1) or True,)
            )
        self.assertEqual((result.probes_run, matrix.calls, probe_calls), (1, 1, [1]))

    def test_native_precheck_uses_fixed_inventory_not_recursive_scan(self) -> None:
        class Matrix:
            def require_verified(self, *, now=None) -> None:
                return None

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for relative in self.native_precheck._REQUIRED:
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            with patch.object(self.native_precheck.identity, "CapabilityMatrix", Matrix):
                result = self.native_precheck.run_precheck(Matrix(), root)
        self.assertEqual(result.required_files, self.native_precheck._REQUIRED)
        self.assertEqual(result.probes_run, 0)

    def test_native_spawn_cli_runs_real_child_and_rejects_empty_rc0(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            worktree = root / "t8-worker"
            worktree.mkdir()
            init_git(worktree, "t8-worker")
            expected = {"provider": "p", "model": "m", "api": "a",
                        "reasoning_effort": "high", "service_tier": "t"}
            worker = [sys.executable, "-c",
                "import json;print(json.dumps(" + repr(expected | {"session_id": "s8"}) + "))"]
            base = [sys.executable, str(NATIVE / "spawn.py"), "launch", "8",
                "--branch", "t8-worker", "--worktrees-root", str(root),
                "--repository-root", str(worktree), "--site-key", "a" * 64,
                "--provider", "p", "--model", "m", "--api", "a",
                "--reasoning-effort", "high", "--service-tier", "t"]
            env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
            success = subprocess.run(base + ["--worker-argv-json", json.dumps(worker)],
                text=True, capture_output=True, env=env, check=False)
            empty = subprocess.run(base + ["--worker-argv-json", json.dumps(
                [sys.executable, "-c", "pass"])], text=True, capture_output=True,
                env=env, check=False)
        self.assertEqual(success.returncode, 0, success.stderr)
        receipt = json.loads(success.stdout)
        self.assertEqual((receipt["action"], receipt["issue"], receipt["session_id"]),
                         ("spawn", 8, "s8"))
        self.assertEqual(empty.returncode, 2)
        self.assertEqual(empty.stdout, "")

    def test_precheck_clis_execute_structured_probe_and_fail_closed(self) -> None:
        probe = [sys.executable, "-c",
                 "import json;print(json.dumps({'red':False,'chain':'full','t3_bound':True}))"]
        bad = [sys.executable, "-c", "pass"]
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        for script, required in ((NATIVE / "precheck.py", self.native_precheck._REQUIRED),
                                 (GENERIC / "precheck.py", self.generic_precheck._REQUIRED)):
            with tempfile.TemporaryDirectory() as temporary:
                skill_root = Path(temporary)
                for relative in required:
                    target = skill_root / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.touch()
                base = [sys.executable, str(script), "issue", "9", "--skill-root",
                        str(skill_root), "--probe-argv-json"]
                success = subprocess.run(base + [json.dumps(probe)], text=True,
                    capture_output=True, env=env, check=False)
                failure = subprocess.run(base + [json.dumps(bad)], text=True,
                    capture_output=True, env=env, check=False)
                self.assertEqual(success.returncode, 0, success.stderr)
                self.assertEqual(json.loads(success.stdout)["probes_run"], 1)
                self.assertEqual(failure.returncode, 2)
                self.assertEqual(failure.stdout, "")


if __name__ == "__main__":
    unittest.main()
