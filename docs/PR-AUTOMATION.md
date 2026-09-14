# Pull request and automatic merge flow

`main` is protected. Every repository change uses a short-lived `codex/*` branch and a Gitea pull request. The pull request is merged automatically only after both required commit statuses pass, and Gitea deletes the source branch after the merge.

Any AI authenticated to this private repository may use the flow. No principal AI, task, thread, or conversation owns the right to open or merge a pull request. The checks bind to the exact pushed Git commit. Issue evidence that requires thread provenance remains separate and continues to use `CODEX_THREAD_ID` through `tools/gitea_governance.py`.

## Required checks

- `local/full-suite` runs the complete repository suite on the exact pushed head, including the three tests that require the private canonical ZIP under `.local-only/`.
- The Gitea Actions context observed on the first real PR runs on the online Windows runner from a clean clone with the project's supported Python 3.12 runtime. It compiles source and runs every test that does not require the local private canonical ZIP.

The portable check explicitly excludes only `test_zcode_candidate_build`, `test_zcode_candidate_discovery`, and `test_zcode_candidate_integration`, which require the private canonical ZIP. The local exact-head check covers all three before it publishes success.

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
