# Repository contract

This repository maintains `mb-dispatch` separately from product repositories.

## Essential boundaries

- Keep ZCode and Codex source, install roots, and runtime state separate. A ZCode change must never write Codex's `.agents` tree.
- Do not read or stage credentials, real session databases, private logs, or unrelated product configuration.
- Preserve `0.2.0-dev.0` and source freezes as historical evidence. New work uses the maintained source tree and must not duplicate those freezes.
- Live external mutation requires a clear user request. Once requested, ordinary build, install, smoke, and reversible rollback steps do not require additional approval artifacts.
- Use short-lived `codex/*` branches and `tools/gitea_pr_flow.py` for repository changes.
- **Issue-first & full review trail**: Before starting any new feature or bugfix for `ts-dev-dispatch`, open a tracking Issue in `https://github.com/ts721521/ts-dev-dispatch/issues` first. Every independent review round (`codex-astra-review`, whether `ACCEPT`, `REJECT`, or circuit-breaker stop) must pass `--github-issue ts721521/ts-dev-dispatch#<N>` so every round's full redacted report is permanently archived in the issue comments for retrospective review.

## Anti-overengineering contract

- Start with the smallest user-visible workflow that can succeed. Do not design a release platform, policy engine, state machine, router, or compatibility layer for a local skill unless the requested behavior demonstrably needs it.
- Maintain one human-edited source tree. Generate packages and manifests on demand; do not commit copied baselines, candidate trees, or ZIPs unless the user specifically requests those artifacts.
- A control must mitigate a concrete failure at the boundary where it can occur. Do not duplicate user authorization with a self-generated approval file or compile governance prose into a permanent runtime lock.
- Installation checks are limited to integrity, safe paths, platform isolation, atomic replacement, rollback, discovery, and one functional smoke. Validate optional provider, resume, HUD, patrol, or task capabilities only when that feature is invoked.
- Test observable behavior, not scaffolding or blocked code. Run the smallest suite that proves the affected user journey. Full-suite, cross-platform, exhaustive crash, and migration testing belongs only to changes that touch those risks or to an explicitly requested stable release.
- Before adding a second implementation path, an orchestration layer, more than 20 tests for one user journey, or more than 1,000 handwritten lines for one feature, write down the smaller alternative and choose it unless a concrete requirement rules it out.
- Delete unreachable implementations and stale promises. Never implement and extensively test an operation that the public interface unconditionally rejects.
- Stop when the requested outcome works and proportional checks pass. Record optional hardening as follow-up scope instead of expanding the current task.

## Cleanup workflow

For cleanup or refactoring:

1. Name the user-visible behaviors that must remain.
2. Run or add narrow regression tests for those behaviors.
3. Delete dead code, duplication, and misplaced gates one category at a time.
4. Run targeted tests and lint after each material pass.
5. Report deleted code, retained safety boundaries, verification, and remaining functional gaps.

Prefer deletion and existing utilities over new abstractions or dependencies.

## Fast iteration workflow

- Prefer the local SSD Python venv (`E:\MBStage\_cache\pyinstaller-venv\Scripts\python.exe`) over SMB-hosted `python` on `\\192.168.3.4\...` for all tests, CI scripts, and builds.
- Iterate locally in seconds before starting review or packaging: run targeted `unittest` modules, run the one-command pre-review preflight (`python -B tools/portable_ci.py --base main --preflight --quiet --timings`, which runs `compileall`, `ruff check`, diff-scoped parallel tests, governance/whitespace checks, and read-only `config_ui.py --self-check` against real `~/.codex` when Codex files change), and when changing UI/UX let the user preview directly via `config_ui.py --desktop` before running a single final independent review, PR (`tools/gitea_pr_flow.py submit`), and on-demand PyInstaller build.

<!-- WORKTREE-CLEANUP:START -->
## Merged worktree cleanup

After a PR or branch is confirmed merged, preserve required evidence and immediately close out its temporary Git worktree. Remove only the exact non-primary, non-current path when it is clean, unlocked, has no active task, and its `HEAD` is verified reachable from the target branch. Use `git worktree remove <exact-path>` without `--force`, then `git worktree prune`, and delete the merged local branch with `git branch -d`. Never use `git clean`, raw recursive directory deletion, or forced worktree or branch removal. Report `cleanup=removed(<exact-path>)`; otherwise retain it and report `cleanup=retained(<exact-path>: <reason>)`.
<!-- WORKTREE-CLEANUP:END -->
