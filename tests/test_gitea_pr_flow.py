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
    def test_parse_worktrees_preserves_branch_and_safety_flags(self):
        records = FLOW.parse_worktrees(
            "worktree C:/repo\n"
            "HEAD " + "a" * 40 + "\n"
            "branch refs/heads/main\n\n"
            "worktree C:/repo-worker\n"
            "HEAD " + "b" * 40 + "\n"
            "branch refs/heads/codex/done\n"
            "locked cleanup pending\n\n"
        )
        self.assertEqual(records[1]["branch"], "refs/heads/codex/done")
        self.assertEqual(records[1]["locked"], "cleanup pending")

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
                return [{**FLOW.protection_payload(), "status_check_contexts": self.contexts}]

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
                    {"context": "actions", "status": "pending", "id": 1},
                    {"context": "actions", "status": "success", "id": 2},
                ]

        self.assertEqual(FLOW.latest_statuses(Api(), "a" * 40)["actions"]["status"], "success")

    def test_submit_without_complete_protection_never_calls_merge(self):
        class Api:
            def documented_write(self, *args, **kwargs):
                raise AssertionError("merge must not be called")

        with (
            mock.patch.object(FLOW, "require_ready_head", return_value="a" * 40),
            mock.patch.object(FLOW, "post_status"),
            mock.patch.object(FLOW, "run_local_checks"),
            mock.patch.object(
                FLOW,
                "create_or_reuse_pr",
                return_value={"number": 13, "html_url": "https://example/pr/13"},
            ),
            mock.patch.object(FLOW, "active_main_protection", return_value=None),
            mock.patch("builtins.print"),
        ):
            FLOW.submit(Api(), "codex/x", "main", "title", ROOT / "README.md", "merge")

    def test_submit_rejects_a_changed_pr_head_before_merge(self):
        class Api:
            repo_path = "/repos/example/repo"

            def call(self, method, path):
                return {
                    "state": "open",
                    "merged": False,
                    "base": {"ref": "main"},
                    "head": {"ref": "codex/x", "sha": "b" * 40},
                }

            def documented_write(self, *args, **kwargs):
                raise AssertionError("merge must not be called")

        with (
            mock.patch.object(FLOW, "require_ready_head", return_value="a" * 40),
            mock.patch.object(FLOW, "post_status"),
            mock.patch.object(FLOW, "run_local_checks"),
            mock.patch.object(
                FLOW,
                "create_or_reuse_pr",
                return_value={"number": 13, "html_url": "https://example/pr/13"},
            ),
            mock.patch.object(FLOW, "active_main_protection", return_value={}),
            self.assertRaisesRegex(AssertionError, "PR head changed"),
        ):
            FLOW.submit(Api(), "codex/x", "main", "title", ROOT / "README.md", "merge")

    def test_protect_rejects_a_failed_actions_status(self):
        with (
            mock.patch.object(
                FLOW,
                "latest_statuses",
                return_value={
                    FLOW.ACTIONS_STATUS_CONTEXT: {
                        "status": "failure",
                        "target_url": "/actions/runs/1/jobs/1",
                    }
                },
            ),
            self.assertRaisesRegex(AssertionError, "not successful"),
        ):
            FLOW.protect(object(), "a" * 40)

    def test_cleanup_rejects_an_unmerged_merge_commit(self):
        class Api:
            repo_path = "/repos/example/repo"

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

    def test_cleanup_uses_an_atomic_exact_sha_lease(self):
        class Api:
            repo_path = "/repos/example/repo"

            def pages(self, path):
                return []

        calls = []

        def fake_git(*args, check=True):
            calls.append(args)
            if args == ("rev-parse", "origin/codex/old"):
                return CompletedProcess(args, 0, "a" * 40 + "\n", "")
            return CompletedProcess(args, 0, "", "")

        with (
            mock.patch.object(FLOW, "git", side_effect=fake_git),
            mock.patch("builtins.print"),
        ):
            FLOW.cleanup(Api(), ["codex/old"])
        self.assertIn(
            (
                "push",
                "--force-with-lease=refs/heads/codex/old:" + "a" * 40,
                "origin",
                ":refs/heads/codex/old",
            ),
            calls,
        )

    def test_prune_worktrees_removes_only_clean_merged_codex_worktree(self):
        class Api:
            repo_path = "/repos/example/repo"

            def pages(self, path):
                return []

        root = str(FLOW.ROOT.resolve())
        worker = str((FLOW.ROOT.parent / "merged-worker").resolve())
        head = "a" * 40
        calls = []

        def fake_git(*args, check=True):
            calls.append(args)
            values = {
                ("status", "--porcelain"): "",
                ("branch", "--show-current"): "main\n",
                (
                    "worktree",
                    "list",
                    "--porcelain",
                ): f"worktree {root}\nHEAD {'b' * 40}\nbranch refs/heads/main\n\n"
                f"worktree {worker}\nHEAD {head}\nbranch refs/heads/codex/done\n\n",
            }
            return CompletedProcess(args, 0, values.get(args, ""), "")

        def fake_git_at(path, *args, check=True):
            if args == ("rev-parse", "--path-format=absolute", "--git-common-dir"):
                return CompletedProcess(args, 0, str(FLOW.ROOT / ".git") + "\n", "")
            if args == ("status", "--porcelain"):
                return CompletedProcess(args, 0, "", "")
            if args == ("rev-parse", "HEAD"):
                return CompletedProcess(args, 0, head + "\n", "")
            raise AssertionError(args)

        with (
            mock.patch.object(FLOW, "git", side_effect=fake_git),
            mock.patch.object(FLOW, "git_at", side_effect=fake_git_at),
            mock.patch("builtins.print"),
        ):
            FLOW.prune_local_worktrees(Api())

        self.assertIn(("worktree", "remove", worker), calls)
        self.assertIn(("update-ref", "-d", "refs/heads/codex/done", head), calls)
        self.assertIn(("worktree", "prune", "--verbose"), calls)

    def test_prune_worktrees_keeps_dirty_open_or_unmerged_worktrees(self):
        class Api:
            repo_path = "/repos/example/repo"

            def pages(self, path):
                return [{"head": {"ref": "codex/open"}}]

        root = str(FLOW.ROOT.resolve())
        records = [
            ("open", "a" * 40),
            ("dirty", "b" * 40),
            ("unmerged", "c" * 40),
        ]
        listing = f"worktree {root}\nHEAD {'d' * 40}\nbranch refs/heads/main\n\n" + "".join(
            f"worktree {FLOW.ROOT.parent / name}\nHEAD {head}\nbranch refs/heads/codex/{name}\n\n"
            for name, head in records
        )
        calls = []

        def fake_git(*args, check=True):
            calls.append(args)
            values = {
                ("status", "--porcelain"): "",
                ("branch", "--show-current"): "main\n",
                ("worktree", "list", "--porcelain"): listing,
            }
            code = 1 if args[:2] == ("merge-base", "--is-ancestor") else 0
            return CompletedProcess(args, code, values.get(args, ""), "")

        def fake_git_at(path, *args, check=True):
            if args == ("rev-parse", "--path-format=absolute", "--git-common-dir"):
                return CompletedProcess(args, 0, str(FLOW.ROOT / ".git") + "\n", "")
            if args == ("status", "--porcelain"):
                output = "M file\n" if Path(path).name == "dirty" else ""
                return CompletedProcess(args, 0, output, "")
            if args == ("rev-parse", "HEAD"):
                head = dict(records)[Path(path).name]
                return CompletedProcess(args, 0, head + "\n", "")
            raise AssertionError(args)

        with (
            mock.patch.object(FLOW, "git", side_effect=fake_git),
            mock.patch.object(FLOW, "git_at", side_effect=fake_git_at),
            mock.patch("builtins.print"),
        ):
            FLOW.prune_local_worktrees(Api())

        self.assertFalse(any(call[:2] == ("worktree", "remove") for call in calls))

    def test_run_local_checks_uses_parallel_portable_ci_all_tests_and_ruff(self):
        calls = []

        def fake_run(cmd, *, cwd, check):
            calls.append((cmd, cwd, check))
            return CompletedProcess(cmd, 0)

        with (
            mock.patch.object(FLOW, "preferred_local_python", return_value="local-py"),
            mock.patch.object(FLOW, "preferred_ruff", return_value="local-ruff"),
            mock.patch.object(FLOW.subprocess, "run", side_effect=fake_run),
        ):
            FLOW.run_local_checks("main")

        self.assertEqual(len(calls), 2)
        self.assertEqual(
            calls[0][0],
            ["local-py", "-B", "tools/portable_ci.py", "--base", "origin/main", "--all-tests", "--quiet", "--timings"],
        )
        self.assertEqual(
            calls[1][0],
            ["local-ruff", "check", "src", "tools", "tests", "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"],
        )

    def test_preferred_local_python_prefers_e_drive_venv_on_windows(self):
        e_venv = r"E:\MBStage\_cache\pyinstaller-venv\Scripts\python.exe"

        class FakePath:
            def __init__(self, raw: str):
                self._raw = raw

            def is_file(self) -> bool:
                return self._raw == e_venv

            def __str__(self) -> str:
                return self._raw

        with (
            mock.patch.object(FLOW.os, "name", "nt"),
            mock.patch.object(FLOW, "Path", FakePath),
        ):
            self.assertEqual(FLOW.preferred_local_python(), e_venv)


if __name__ == "__main__":
    unittest.main()
