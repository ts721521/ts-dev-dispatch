# Pull request and automatic merge flow

`main` is protected. Every repository change uses a short-lived `codex/*` branch and a Gitea pull request. The pull request is merged automatically only after both required commit statuses pass, and Gitea deletes the source branch after the merge.

Any AI authenticated to this private repository may use the flow. No principal AI, task, thread, or conversation owns the right to open or merge a pull request. The checks bind to the exact pushed Git commit. Issue evidence that requires thread provenance remains separate and continues to use `CODEX_THREAD_ID` through `tools/gitea_governance.py`.

## Required checks

- `local/full-suite` runs the complete repository suite on the exact pushed head, including the three tests that require the private canonical ZIP under `.local-only/`.
- The Gitea Actions context observed on the first real PR runs on either available Linux runner from a clean clone. It compiles source and runs a fixed cross-platform contract using the runner's bundled Python 3.10 environment. It does not import or emulate platform-specific candidate runtime code.

The portable suite explicitly classifies every test module. It runs governance, platform-plan, source-inventory, identity, isolation, packaging, PR-flow, source-identity, and release tag/live-gate checks. Platform adapters and modules that require Python 3.12 child processes, `jsonschema`, the private canonical ZIP, or the exact release toolchain are classified local-only and covered by `local/full-suite`. Adding an unclassified `test_*.py` module fails CI instead of silently skipping it.

The workflow resolves `actions/checkout` from the server's public `actions/checkout` mirror and pins commit `11d5960a326750d5838078e36cf38b85af677262`. CI does not depend on GitHub being reachable.

## Submit a change

1. Create a `codex/*` branch from current `origin/main`, commit the change, and push that exact head.
2. Prepare the PR description from `.gitea/PULL_REQUEST_TEMPLATE.md`.
3. Run:

   ```powershell
   python tools/gitea_pr_flow.py submit --head codex/example --title "Describe the result" --body-file .local-only/pr-body.md
   ```

The command refuses a dirty tree, a non-`codex/*` branch, an unpushed head, or a branch that does not contain current `origin/main`. It posts a pending status, runs the full local suite plus Ruff and portable checks, publishes success or failure for the exact SHA, and creates or reuses the PR. When `main` protection requires both the local status and an observed Actions status, it schedules merge with `merge_when_checks_succeed=true` and `delete_branch_after_merge=true`. During the one-time bootstrap it leaves the first PR open until the actual Actions context has been observed and protected.

## Administration and inspection

Apply or repair the `main` protection rule with:

```powershell
python tools/gitea_pr_flow.py protect --head-sha "<full SHA of the first PR head>"
```

Inspect PR, branch, and protection state with:

```powershell
python tools/gitea_pr_flow.py inspect --head-sha "<optional full PR head SHA>"
```

Delete stale remote branches only after Git proves that their tips are ancestors of `origin/main`, or that every non-merge commit is patch-equivalent with no unmerged merge commit, and no open PR uses them. Deletion uses an atomic Git `force-with-lease` bound to the verified remote SHA, so a concurrent push makes the command fail instead of deleting the changed branch:

```powershell
python tools/gitea_pr_flow.py cleanup codex/old-branch
```

After merged PR branches have been deleted remotely, return to the clean primary `main` checkout and remove local worktrees that no longer carry active work:

```powershell
git switch main
git pull --ff-only origin main
python tools/gitea_pr_flow.py prune-worktrees
```

This command removes only unlocked and clean `codex/*` worktrees with no open PR whose exact HEAD is already an ancestor of `origin/main`. It verifies that every path belongs to this repository, re-reads status and HEAD immediately before removal, deletes the unchanged local branch ref atomically, and runs `git worktree prune`. Dirty, locked, detached, non-`codex/*`, open-PR, changed-HEAD, and unmerged worktrees are retained and reported. A maintenance change is not complete while a safely removable stale worktree remains.
