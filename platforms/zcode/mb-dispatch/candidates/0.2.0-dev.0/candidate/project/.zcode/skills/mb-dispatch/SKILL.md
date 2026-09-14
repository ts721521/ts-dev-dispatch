---
name: mb-dispatch
description: Native ZCode multi-session dispatch with isolated worktrees, audited provider routing, and site-scoped state.
---

# Native ZCode dispatcher

This skill owns the native project workflow: issue-derived branch selection, one isolated worktree per worker, provider routing, run records, quota state, and a read-only HUD projection. It operates only after the caller supplies a verified ZCode site identity, Issue 004 host capability evidence, Issue 006 routing capability evidence, and an Issue 005 `StateStore` for the same site and schema.

## Lifecycle

1. **Discover and verify.** Load this exact skill through the ZCode discovery surface. Verify app-server, configuration schema, resume metadata, provider/model/reasoning/service-tier reporting, and the operating-system atomic pointer capability. Unknown or unsupported required capabilities stop the run.
2. **Plan.** Parse the issue branch with `scripts/spawn.py`. Keep `flash` and `strong` as distinct configured lanes. Preview with `dry_route`; preview reads one snapshot and performs no writes, leases, or cursor movement.
3. **Execute.** Call `execute_route` with an explicit `(provider, model, api)` request and a callback that returns structured actual metadata. Issue 006 owns fallback, quota-bucket breaker leases, cursor updates, and complete requested/resolved/actual run evidence.
4. **Resume.** Resume only a managed binding after an authoritative precheck. A provider, model, API, session-scope, or authoritative-actual change creates a linked successor. Interactive use does not create managed state.
5. **Observe.** `huddata.py` reads a consistent SQLite snapshot. HUD position loads through the `metrics` ledger, is clamped to the current screen, is not written during pointer motion, and is written at most once on release. HUD bounce stamps its direct native scripts and every adjacent vendored-core module from one byte snapshot.
6. **Finish.** App-server records omit `finishedAt` while running and add it only for terminal states. A completed record requires an attempted selected decision with complete verified actual metadata, a session identifier, and consistent requested/resolved/actual model evidence. Unknown or mismatched models are rejected before any state transaction.

## Native boundaries

- `BranchSpec` and `worktree_dirname` preserve the flat native worktree layout.
- All state is namespaced by the Issue 004 ZCode site key and Issue 005 schema. Callers supply base directories; scripts contain no machine-specific absolute path.
- Quota aliases may repeat only when their values are equivalent. Conflicts fail closed without reporting either value.
- Provider rules live in the adjacent vendored `mb_dispatch_core.provider_routing`; native scripts delegate and do not infer lanes or actual metadata from model names.
- The scheduled patrol/task identity adapter has not been reviewed for this candidate. Every task-registration and sentinel entry point is intentionally blocked with a fixed message. Do not install, repair, register, start, or stop scheduled tasks from this candidate.

## Offline candidate status

This overlay is an offline candidate input. Build, review, activation, promotion, and rollback remain separate steps. It does not authorize access to active configuration, logs, credentials, session databases, or processes.
