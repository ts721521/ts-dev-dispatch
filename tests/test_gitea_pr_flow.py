import importlib.util
import sys
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))
SPEC = importlib.util.spec_from_file_location("gitea_pr_flow", TOOLS / "gitea_pr_flow.py")
FLOW = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(FLOW)


class PullRequestFlowTests(unittest.TestCase):
    def test_all_codex_branches_are_accepted_without_task_or_thread_binding(self):
        for branch in ("codex/ai-one", "codex/ai-two", "codex/maintenance-fix"):
            FLOW.validate_branch_name(branch)

    def test_non_work_or_unsafe_branch_is_rejected(self):
        for branch in ("main", "feature/x", "codex/", "codex/../main", "codex/x/"):
            with self.subTest(branch=branch), self.assertRaises(AssertionError):
                FLOW.validate_branch_name(branch)
        with self.assertRaises(AssertionError):
            FLOW.validate_branch_name("codex/x", base="develop")

    def test_auto_merge_binds_exact_head_and_deletes_branch(self):
        self.assertEqual(
            FLOW.merge_payload("a" * 40, "merge"),
            {
                "delete_branch_after_merge": True,
                "do": "merge",
                "head_commit_id": "a" * 40,
                "merge_when_checks_succeed": True,
            },
        )

    def test_main_protection_requires_both_checks_without_identity_allowlist(self):
        payload = FLOW.protection_payload()
        self.assertEqual(
            payload["status_check_contexts"],
            ["local/full-suite", "PR verify / portable (pull_request)"],
        )
        self.assertFalse(payload["enable_push"])
        self.assertFalse(payload["enable_force_push"])
        self.assertFalse(payload["enable_merge_whitelist"])
        self.assertFalse(payload["enable_bypass_allowlist"])
        self.assertEqual(payload["required_approvals"], 0)
        self.assertNotIn("thread_id", payload)
        self.assertNotIn("owner", payload)

    def test_protection_is_inactive_without_local_and_actions_contexts(self):
        class Api:
            repo_path = "/repos/example/repo"

            def __init__(self, contexts):
                self.contexts = contexts

            def call(self, method, path):
                self.assertions = (method, path)
                return [
                    {
                        "rule_name": "main",
                        "enable_status_check": True,
                        "status_check_contexts": self.contexts,
                    }
                ]

        self.assertIsNone(FLOW.active_main_protection(Api(["local/full-suite"])))
        self.assertIsNone(FLOW.active_main_protection(Api(["actions/context"])))
        self.assertIsNotNone(
            FLOW.active_main_protection(
                Api(["local/full-suite", "PR verify / portable (pull_request)"])
            )
        )

    def test_latest_statuses_keeps_the_newest_context_entry(self):
        class Api:
            repo_path = "/repos/example/repo"

            def call(self, method, path):
                return [
                    {"context": "actions", "status": "success"},
                    {"context": "actions", "status": "pending"},
                ]

        self.assertEqual(FLOW.latest_statuses(Api(), "a" * 40)["actions"]["status"], "success")

    def test_cleanup_rejects_an_unmerged_merge_commit(self):
        class Api:
            repo_path = "/repos/example/repo"

            def __init__(self):
                self.spec = {
                    "paths": {
                        "/repos/{owner}/{repo}/branches/{branch}": {"delete": {}}
                    }
                }

            def pages(self, path):
                return []

        def fake_git(*args, check=True):
            values = {
                ("status",): "",
                ("rev-parse", "origin/codex/old"): "a" * 40 + "\n",
                ("rev-list", "--merges", "origin/main..origin/codex/old"): "b" * 40 + "\n",
            }
            if args[:3] == ("merge-base", "--is-ancestor", "origin/codex/old"):
                return CompletedProcess(args, 1, "", "")
            return CompletedProcess(args, 0, values.get(args, ""), "")

        with (
            mock.patch.object(FLOW, "git", side_effect=fake_git),
            self.assertRaisesRegex(AssertionError, "unmerged merge commits"),
        ):
            FLOW.cleanup(Api(), ["codex/old"])


if __name__ == "__main__":
    unittest.main()
