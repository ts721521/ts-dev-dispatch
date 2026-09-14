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
- Patrol cycles use a site-bound generation fingerprint and per-action CAS records. A claimed cycle can resume after a deterministic action failure without repeating completed spawn/review/recover actions; unknown outcomes require reconciliation.
- The fixed runner accepts `cycle`, `sentinel`, `business`, and `writer-heartbeat`. `business` loads the native host adapter and requires authenticated T3 evidence plus a current site-bound writer heartbeat. `writer-heartbeat` is the production legacy-writer bridge and records writer identity with a bounded TTL; missing or newly expired state fails closed, while expiry is persisted inactive so it cannot block forever.
- Runner invocation never registers a scheduled task. Task registration, legacy-writer disablement, and process-absence verification remain explicit reviewed deployment steps and are never triggered by discovery.

## Production command contract

- `python scripts/spawn.py launch ISSUE --branch tISSUE-name --worktrees-root ABS --repository-root ABS --site-key 64HEX --provider NAME --model NAME --api NAME --reasoning-effort LEVEL --service-tier TIER --worker-argv-json JSON_ARRAY` runs the worker only in the verified git worktree. `MB_DISPATCH_WORKER_ARGV_JSON` is the documented fallback. The worker must end stdout with JSON containing a non-empty `session_id` and the five exact requested fields.
- `python scripts/precheck.py issue ISSUE --skill-root ABS --probe-argv-json JSON_ARRAY` accepts repeatable bounded probes. Each probe must exit zero and end stdout with `{red:false,chain:"full"|"exempt",t3_bound:true|"not-required"}`.
- `python scripts/hud.py status --pid PID --site-key 64HEX` emits the inspected process identity. Existing `python scripts/hud.py --ensure` and `python scripts/hud_smoke.py --self-test` remain the visual-HUD compatibility entry points.
- Business mode reads `MB_DISPATCH_LAUNCH_ARGV_JSON`, `MB_DISPATCH_REVIEW_ARGV_JSON`, and `MB_DISPATCH_RECOVER_ARGV_JSON` as JSON string arrays. The issue number is appended. A successful command must end stdout with `{action,issue,status:"completed",worktree}` bound to that action, issue, and absolute worktree; spawn also requires `session_id`. Exit zero without this receipt is a failure.

## Offline candidate status

This overlay is an offline candidate input. Build, review, activation, promotion, and rollback remain separate steps. It does not authorize access to active configuration, logs, credentials, session databases, or processes.
