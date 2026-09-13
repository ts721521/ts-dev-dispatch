# Contributing

This repository accepts evidence, implementation proposals, tests, reviews, and defect reports from authorized collaborators with repository access.

## Before working

1. Read [AGENTS.md](AGENTS.md), [docs/SCOPE.md](docs/SCOPE.md), [docs/PLAN.md](docs/PLAN.md), and the linked remote issue.
2. Confirm the issue is open and that its prerequisites are satisfied.
3. Work on a short-lived `codex/*` branch and keep the change within the assigned acceptance criteria.
4. Do not install or activate the skill, modify a live ZCode environment, or write to ModelBridge product state.

The nine existing work items are ZCode-hosted skill work only. Codex work uses C001–C003 and must not be added to a ZCode issue even when names or source files appear identical. Native/generic style does not imply host platform. Every issue requires exactly one `platform:zcode` or `platform:codex` label. Issue 001 proves ZCode attribution and the separation boundary; C001 independently proves Codex attribution. Do not modify a platform's skill source until its own evidence gate passes.

Only owner thread `01a09ac1-5286-77e0-bf98-6e802392de19` maintains issue and milestone state. Other agents must return evidence or feedback through their assigned task to the owner rather than creating, editing, commenting on, closing, claiming, or reprioritizing tickets. Users may provide feedback directly, but feedback does not transfer maintenance authority. The remote tracker is authoritative; [governance/remote-index.json](governance/remote-index.json) is an identifier map only.

## Required change evidence

A pull request should identify the issue, exact base and head commits, affected candidate tree, tests, package or archive hashes when relevant, and security-sensitive assumptions. Implementation reviews and validation reviews are separate. Any change after final review invalidates the prior reviewed hashes and requires a new review.

Do not include credentials, real ZCode configuration, logs, session databases, runtime state, caches, locks, or reparse targets. Exact originals and the canonical ZIP belong in `.local-only/`. Audited source-only freezes may track the generic ZIP members including its payload, two installed router files, installed-payload overrides `hud.py` and `huddata.py`, and the native skill. The installed tree is reconstructed by the manifest from the ZIP, four documented deletions, two overrides, and two router additions, with complete hash verification; it is not duplicated file-for-file. This lets authorized collaborators reconstruct both maintenance tracks, including non-secret machine paths or vendor constants needed for faithful evidence. All tracked freezes must remain labeled legacy, non-candidate, and unremediated until separately audited and promoted through the release gates.

Never describe a capture as the current live source without a fresh drift check. The present frozen snapshot is internally consistent at its recorded capture time, but live sources later drifted and current-live verification exits non-zero; return that evidence to issue 001.

In a future authorized issue 001 turn, safe read-only access may inspect non-secret paths, entry points, link metadata, and source bytes for hashing. It must not modify shared files, active skill files, configurations, tasks, sessions, or processes or read secrets. If issue 001 finds shared source, first establish isolated candidate and deployment paths. Mark facts that cannot be safely proven as `pending` rather than inferring them from `.agents` paths or names.

Treat platform versions, packages, installation targets, acceptance results, and releases independently. Shared components require platform-to-platform compatibility evidence and a pinned version; they must never auto-update or overwrite the other platform. Codex findings must be established from Codex evidence rather than copied from ZCode tickets.

## Issue event record

Owner-authored state changes append an event in this form:

```json
{
  "seq": 1,
  "prevhash": "0000000000000000000000000000000000000000000000000000000000000000",
  "actor": "<authenticated-gitea-login>",
  "thread_id": "01a09ac1-5286-77e0-bf98-6e802392de19",
  "predecessor_thread_id": "01a0530a-57c7-7782-b0f9-ed12254b2b78",
  "timestamp": "RFC3339",
  "issue_key": "001",
  "action": "evidence-recorded",
  "payload": {},
  "eventhash": "<computed-canonical-event-hash>"
}
```

Events are append-only. `eventhash` is the lowercase SHA-256 of canonical JSON after removing `eventhash`; `prevhash` links to the preceding accepted event. The authenticated Gitea `actor` and owner `thread_id` are checked independently. `python tools/gitea_governance.py verify` reads and verifies all remote chains. Write commands also check `CODEX_THREAD_ID`, which is an accidental-use guard rather than identity ACL enforcement.

## Review expectations

- Verify changed behavior with targeted tests, then run compile, unit, self-test, package safety, reproducibility, discovery, and fault UAT gates when applicable.
- Report unavailable real-environment capabilities as pending. Do not convert missing evidence into a warning-only pass.
- Preserve source hashes and fail on drift, fuzzy patches, or three-way patch application.
- Do not add dependencies, public visibility, or licensing terms without owner and user authorization.
