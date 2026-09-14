# Pull request and automatic merge flow

`main` is protected. Every repository change uses a short-lived `codex/*` branch and a Gitea pull request. The pull request is merged automatically only after both required commit statuses pass, and Gitea deletes the source branch after the merge.

Any AI authenticated to this private repository may use the flow. No principal AI, task, thread, or conversation owns the right to open or merge a pull request. The checks bind to the exact pushed Git commit. Issue evidence that requires thread provenance remains separate and continues to use `CODEX_THREAD_ID` through `tools/gitea_governance.py`.

## Required checks

- `local/full-suite` runs the complete repository suite on the exact pushed head, including the three tests that require the private canonical ZIP under `.local-only/`.
- The Gitea Actions context observed on the first real PR runs on an online Linux runner from a clean clone. It compiles source and runs every test that does not require local exact artifacts or the Python 3.12 candidate runtime.

The portable check explicitly excludes `test_zcode_candidate_build`, `test_zcode_candidate_discovery`, and `test_zcode_candidate_integration`, which require the private canonical ZIP. It excludes `test_zcode_release_artifacts`, whose byte-for-byte archive comparison is bound to the release toolchain, plus `test_zcode_offline_uat` and `test_zcode_offline_uat_faults`, which execute the Python 3.12 candidate on a runner whose bundled interpreter is Python 3.10. The local exact-head check covers all six before it publishes success.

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
python tools/gitea_pr_flow.py protect --context local/full-suite --context "<context read from the first PR head status>"
```

Inspect PR, branch, and protection state with:

```powershell
python tools/gitea_pr_flow.py inspect
```

Delete stale remote branches only after Git proves that all their commits are merged or patch-equivalent to `origin/main` and no open PR uses them:

```powershell
python tools/gitea_pr_flow.py cleanup codex/old-branch
```
