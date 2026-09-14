# mb-dispatch generic payload

This payload is loaded only through the platform-qualified `mb-dispatch-any`
router and its immutable release pointer. Direct payload discovery is unsupported.

The candidate uses one Issue 005 SQLite state API for runs, quota, cursor, mode,
metrics, breaker, heartbeat, and plan state. JSON writers are migration inputs
only and cannot run alongside SQLite writers.

Scheduling, task registration, process control, merge, and deployment are explicit
host-adapter operations. A missing capability, failed validation, unavailable
result, timeout, or non-zero exit blocks the operation. No warning text or printed
`PASS` token overrides a failed gate.

Patrol cycles use a site-bound generation fingerprint and an atomic action claim,
so one cycle identifier cannot execute twice. The fixed runner accepts only
`cycle` or `sentinel`; discovery never registers or starts a task.

Cadence is supplied and validated by the platform task manifest; this document
does not define a second cron or scheduler policy. Self-tests report the exact
executed checks and fail if a required check is absent.

Native and generic candidates have separate manifests, hashes, acceptance, and
release archives. Neither candidate installs, promotes, or activates itself.

Production subprocess entry points are explicit: `python scripts/spawn.py launch`
requires absolute `--worktree`, `--worktrees-root`, and `--skill-root`, a 64-hex
site key, all five provider fields, and `--worker-argv-json JSON_ARRAY` (or the
documented `MB_DISPATCH_WORKER_ARGV_JSON` fallback). The worker's final stdout
line must report a non-empty `session_id` and the exact provider fields.
`python scripts/precheck.py issue ISSUE --skill-root ABS --probe-argv-json
JSON_ARRAY` runs each bounded probe once; its final JSON must report
`red:false`, `chain:full|exempt`, and `t3_bound:true|not-required`.
