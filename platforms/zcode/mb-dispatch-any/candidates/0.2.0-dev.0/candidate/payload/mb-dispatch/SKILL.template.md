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

Cadence is supplied and validated by the platform task manifest; this document
does not define a second cron or scheduler policy. Self-tests report the exact
executed checks and fail if a required check is absent.

Native and generic candidates have separate manifests, hashes, acceptance, and
release archives. Neither candidate installs, promotes, or activates itself.
