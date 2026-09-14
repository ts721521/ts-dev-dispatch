# Contributing

This repository accepts evidence, implementation proposals, tests, reviews, and defect reports from authorized collaborators with repository access.

## Before working

1. Read [AGENTS.md](AGENTS.md), [docs/SCOPE.md](docs/SCOPE.md), [docs/PLAN.md](docs/PLAN.md), and the linked remote issue.
2. Confirm the issue is open and that its prerequisites are satisfied.
3. Work on a short-lived `codex/*` branch and keep the change within the assigned acceptance criteria. Submit it with `python tools/gitea_pr_flow.py submit`; direct pushes to `main` are blocked. After merge, return to the clean primary `main` checkout and run `python tools/gitea_pr_flow.py prune-worktrees` so merged local worktrees and their branch refs do not consume space.

On macOS, do **not** use `/usr/bin/python3` (often 3.9). Bootstrap a 3.12+ venv first:

```bash
bash tools/bootstrap_dev_env.sh
source .venv/bin/activate
export PYTHONPATH=src TMPDIR="${TMPDIR:-/tmp}"
# or one-shot:
./tools/with_dev_python.sh python tools/gitea_pr_flow.py submit --head codex/example --title "..." --body-file .local-only/pr-body.md
```

Full suite needs the canonical ZIP under
`.local-only/baseline/20260913T123720Z-69ca546a/`. On developer machines without
the historical Windows capture, `tools/materialize_canonical_zip.py` rebuilds a
deterministic ZIP from tracked `sources/legacy` members (same file digests;
outer ZIP digest differs and is marked via `REBUILT.json`). Always export
`TMPDIR` to the sibling directory `../.mb-dispatch-pytest-tmp` (outside the
repo; not macOS `/private/var/folders`) via `./tools/with_dev_python.sh`.
4. Do not install or activate the skill, modify a live ZCode environment, or write to ModelBridge product state.

The nine existing work items are ZCode-hosted skill work only. Codex work uses C001–C003 and must not be added to a ZCode issue even when names or source files appear identical. Native/generic style does not imply host platform. Every issue requires exactly one `platform:zcode` or `platform:codex` label. Issue 001 proves ZCode attribution and the separation boundary; C001 independently proves Codex attribution. Do not modify a platform's skill source until its own evidence gate passes.

Any AI authenticated to the private Gitea repository and recording its real thread provenance may claim, implement, review, append evidence, reopen, or complete an existing issue. A closure event must cover every immutable acceptance criterion in order with evidence and no pending result or blocker. New issues, milestones, scope, release promotion, deployment, and live changes remain separately gated. The remote tracker is authoritative; [governance/remote-index.json](governance/remote-index.json) is an identifier map only.

## Required change evidence

A pull request should identify the issue, exact base and head commits, affected candidate tree, tests, package or archive hashes when relevant, and security-sensitive assumptions. Implementation reviews and validation reviews are separate. Any change after final review invalidates the prior reviewed hashes and requires a new review. The required local and Gitea Actions statuses, automatic merge, and branch cleanup are documented in [docs/PR-AUTOMATION.md](docs/PR-AUTOMATION.md).

Do not include credentials, real ZCode configuration, logs, session databases, runtime state, caches, locks, or reparse targets. Exact originals and the canonical ZIP belong in `.local-only/`. Audited source-only freezes may track the generic ZIP members including its payload, two installed router files, installed-payload overrides `hud.py` and `huddata.py`, and the native skill. The installed tree is reconstructed by the manifest from the ZIP, four documented deletions, two overrides, and two router additions, with complete hash verification; it is not duplicated file-for-file. This lets authorized collaborators reconstruct both maintenance tracks, including non-secret machine paths or vendor constants needed for faithful evidence. All tracked freezes must remain labeled legacy, non-candidate, and unremediated until separately audited and promoted through the release gates.

Never describe a capture as the current live source without a fresh drift check. The present frozen snapshot is internally consistent at its recorded capture time, but live sources later drifted and current-live verification exits non-zero; return that evidence to issue 001.

In a future authorized issue 001 turn, safe read-only access may inspect non-secret paths, entry points, link metadata, and source bytes for hashing. It must not modify shared files, active skill files, configurations, tasks, sessions, or processes or read secrets. If issue 001 finds shared source, first establish isolated candidate and deployment paths. Mark facts that cannot be safely proven as `pending` rather than inferring them from `.agents` paths or names.

Treat platform versions, packages, installation targets, acceptance results, and releases independently. Shared components require platform-to-platform compatibility evidence and a pinned version; they must never auto-update or overwrite the other platform. Codex findings must be established from Codex evidence rather than copied from ZCode tickets.

## Issue event record

Authenticated-AI changes append an event in this form:

```json
{
  "seq": 1,
  "prevhash": "0000000000000000000000000000000000000000000000000000000000000000",
  "actor": "<authenticated-gitea-login>",
  "thread_id": "<real-current-thread-id>",
  "predecessor_thread_id": "<preceding-event-thread-id>",
  "timestamp": "RFC3339",
  "issue_key": "001",
  "action": "evidence-recorded",
  "payload": {},
  "eventhash": "<computed-canonical-event-hash>"
}
```

Events are append-only. `eventhash` is the lowercase SHA-256 of canonical JSON after removing `eventhash`; `prevhash` links to the preceding accepted event. The authenticated Gitea comment author must equal `actor`; a real non-empty `CODEX_THREAD_ID` supplies thread provenance. Historical owner-bound events retain their original validation, while new events chain `predecessor_thread_id` to the preceding event's thread. `python tools/gitea_governance.py verify` validates every remote chain.

## Review expectations

- Verify changed behavior with targeted tests, then run compile, unit, self-test, package safety, reproducibility, discovery, and fault UAT gates when applicable.
- Report unavailable real-environment capabilities as pending. Do not convert missing evidence into a warning-only pass.
- Preserve source hashes and fail on drift, fuzzy patches, or three-way patch application.
- Do not add dependencies, public visibility, or licensing terms without explicit authorization.
