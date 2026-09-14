import importlib.util
import sys
import unittest
from pathlib import Path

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
        payload = FLOW.protection_payload(["local/full-suite", "observed/action-context"])
        self.assertEqual(
            payload["status_check_contexts"],
            ["local/full-suite", "observed/action-context"],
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
            FLOW.active_main_protection(Api(["local/full-suite", "actions/context"]))
        )

    def test_protection_payload_rejects_a_single_or_missing_local_context(self):
        for contexts in (["local/full-suite"], ["actions/context"]):
            with self.subTest(contexts=contexts), self.assertRaises(AssertionError):
                FLOW.protection_payload(contexts)


if __name__ == "__main__":
    unittest.main()
