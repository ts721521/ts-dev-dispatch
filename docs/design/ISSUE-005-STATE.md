# Issue 005: unified ZCode SQLite state

This candidate replaces fragmented logical ledgers with one standard-library
SQLite API. It is offline code only: no live state, logs, configuration,
credentials, task, or session was read or changed. Tests create every database
and legacy JSON fixture under `TemporaryDirectory`.

## Identity and filesystem boundary

The API accepts the `state` `ConsumerNamespace` produced by Issue 004. The
database path is derived beneath an explicit absolute base directory as:

```
platform=zcode/<schema>/<site-key>/state.sqlite3
```

The platform, schema, and lowercase site hash are validated by
`ConsumerNamespace`; callers cannot supply path components. A namespace for HUD
or another consumer is rejected. The existing owner-controlled base and every
base/platform/schema/site/database component are checked with `lstat`; symlinks
and Windows reparse points are rejected. Directory and database identities plus
resolved containment are checked across create/open/snapshot/import operations.
The database repeats platform, schema, site hash, and
`legacy_writers=disabled` metadata. A random persistent `database_id` binds the
preflight, writer connection, snapshots, imports, integrity checks, and backups
to the same database file. Each opened store retains its original path guard;
public transaction, read, snapshot, backup, import, and integrity boundaries
verify that guard before and after work rather than accepting a replaced path as
a new baseline. Read snapshots retain and recheck their own original guard too.

Backup requires an explicit existing destination root and a new direct child
whose safe filename ends in `.sqlite3`. An active transaction is rejected. The
source and destination roots are identity-checked, SQLite writes to a random
staging file, and the staged database must pass schema and integrity validation.
An exclusive hard-link publish makes an existing target a failure. Before
publication, failure cleanup removes only the exact staging inode. After the
validated inode is published, its staging name is removed on a best-effort basis;
a transient unlink failure is retried by identity during final cleanup and the
completed target is still reported as a successful backup. Repeated
operating-system unlink failure may leave the exact hidden staging hard link for
later cleanup; it does not make the validated published target partial or
ambiguous.

## Schema and transaction contract

SQLite `user_version` is 1. `writer_compat` contains the accepted writer range,
currently exactly writer version 1. Unknown user versions, metadata, compatibility
rows, or writer versions fail with `state operation failed`; opening never
migrates or repairs them. Validation requires the actual journal mode to be WAL
and compares a frozen schema fingerprint over `table_list`, table SQL,
`table_xinfo`, indexes, and triggers. Every stored ledger/event/import row is
scanned for valid domain, key, version, timestamp, and strict JSON; duplicate
JSON object keys fail closed.

Connections enable WAL, foreign keys, zero SQLite busy timeout, and an explicit
application retry policy. Writers use `BEGIN IMMEDIATE`. Only SQLite busy/locked
at transaction acquisition is retried, with a bounded exponential delay; other
errors and retry exhaustion fail immediately. A transaction exposes versioned
KV `get`/`put` and append-only events. Both use value version 1 and strict JSON.
The yielded transaction carries a store-owned active token. Every method checks
that token and SQLite transaction state; the token is invalidated before commit
or rollback, so a retained transaction object cannot write after context exit.
The eight complete logical domains are:

- `runs`
- `quota`
- `cursor`
- `mode`
- `metrics`
- `breaker`
- `heartbeat`
- `plan`

Strict JSON permits string-key dictionaries, lists, strings, booleans, null, and
interoperable integers. It rejects floats, non-string keys, cycles, nesting over
64 containers, unsafe integers, and Unicode surrogates. Keys and event types use
a bounded safe-character grammar.

Read snapshots use a dedicated read-only connection and explicit read
transaction. Once the first read establishes its WAL snapshot, it intentionally
stays stale until close; a new snapshot sees later commits.

## Tracked legacy writer map

This map is migration design evidence from tracked frozen native sources, not a
claim about currently loaded ZCode files. Symbol anchors are authoritative for
review; line numbers are only navigation hints for the frozen bytes. No legacy
implementation is imported or executed.

| New domain | Tracked legacy writers/readers mapped into it |
| --- | --- |
| `runs` | `spawn.save_runs` (352), `patrol.save_runs_atomic` (1422), `api._runs_terminal` (279), and `appserver._write_runs` (348) |
| `mode` | `dispatch_mode.load_mode` (32) and `set_mode` (47); spawn self-test also touches this contract |
| `quota` | `quota_state.load_state` (237), `save_state` (245), and `record_balance` (596); `quota_usage.build_summary` (407) maps usage records into the same family |
| `metrics` | `spawn._metrics_upsert` (1763) rewrites its JSONL ledger as a whole |
| `breaker` | `spawn._record_death` (879), `_trip_breaker` (893), and `_review_quota_consume` (1321) map death-ring, breaker, and review-quota records to keyed breaker-family state |
| `cursor` | Sequence/cursor positions previously embedded in file-oriented ledgers become explicit keyed values |
| `heartbeat` | `patrol.heartbeat_status` (3803), `truncate_heartbeat_log` (3939), and `desk_post` (4004) map heartbeat, sentinel/log maintenance, and desk state to heartbeat-family keys/events |
| `plan` | `patrol.plan_stale_check` (1739), `plan_drift_check` (1810), `plan_drain_check` (1905), `decision_pending_check` (1954), and `_log_history` (2758) map plan, drain, decision, and history state to plan-family keys/events; plan-status handling found here is read-only |

The symbol map is frozen against these SHA-256 values:

- `spawn.py`: `e8e822ccd3be82394874fced9266b27a1e5585f71dd2e5168a596ebb53a614a2`
- `patrol.py`: `abff8a2f5277b736e1d9619e081a3730899a352977692628320678c5a205a759`
- `api.py`: `e168d034788075497628739d748a3fd00220c848ebe3aacb1962779702f86f93`
- `appserver.py`: `e537b97f5a1517681707eaa7a86a7439fc35c2cfe7a98246c911e4e3a2f80217`
- `dispatch_mode.py`: `362fbbfd8f5562d6fee490fc3f2c85e3c936e9bc694295f719eebd89baee29a9`
- `quota_state.py`: `4ef9fa1f7bcf23db7ebba2a421cbbeef0645115bb5eccd9605aa3ca6ca1337d1`
- `quota_usage.py`: `278e07920ef64333224665e77aac05bf76de456051526e824d55e67f129f3471`

The tracked native and generic `dispatch_mode.py`/`quota_state.py` pairs have the
same hashes. Their `spawn.py`, `patrol.py`, and `quota_usage.py` variants differ,
so migration adapters must be separately verified before activation.

## Offline candidate writer disposition

The reviewed candidates replace the frozen writer-bearing modules as complete
files. They do not copy the legacy writer functions into the candidate. The
candidate business entry points now use these StateStore paths:

| Domain | Candidate business path |
| --- | --- |
| `runs` | `rebuild_runs.persist` and `spawn.execute_route` / `spawn.route` |
| `mode` | `dispatch_mode.write_mode` / `dispatch_mode.save` |
| `quota` | `provider_routing.execute` reservation and completion transactions |
| `metrics` | native `hud.DragController.release` and generic `hud.release` |
| `breaker` | `provider_routing.execute` lease and circuit-breaker transactions |
| `cursor` | `provider_routing.execute` successful selection transaction |
| `heartbeat` | native and generic `patrol.run_cycle` |
| `plan` | native and generic `patrol.run_cycle` |

Candidate tests invoke those public paths, assert all eight SQLite domains were
changed, assert no JSON file was created, and parse the installed candidate AST
to prove the mapped legacy writer definitions are absent. Activation still
requires a fresh `DrainedWritersProof` from the real host before importing any
legacy JSON.

## Import boundary

The only legacy entry point is read-only `import_json`; there is no JSON write
API. It accepts a regular explicit file inside an explicit source root, rejects
links, duplicate JSON keys, non-UTF-8/non-I-JSON content, depth or size excess,
and reads twice through one descriptor. File identity, size, mtime, and bytes must
remain identical before, between, and after the reads. The source root and every
parent component are also identity-checked, and `O_NOFOLLOW` is requested where
the platform provides it.

Import data binds `platform=zcode`, site hash, schema namespace, import schema,
all eight domains, and version 1 records. `DrainedWritersProof` additionally
binds the same site/schema, safe source-relative POSIX path, SHA-256, device,
inode, size, mtime, and an observation hash over those source facts. It requires
an empty observed-writer tuple and a recent UTC observation. Import occurs in one
`BEGIN IMMEDIATE` transaction. Ledger, events, and import-marker tables must all
be empty in that same transaction; the source marker is committed with imported
records. Re-import and every mixed-state case fail closed. Any legacy writer
token is rejected after SQLite creation. Producing proof that legacy writers are
actually drained remains an activation-time operation and is pending; this
offline candidate only validates a supplied proof.

## Durability boundary

Tests demonstrate concurrent-process serialization, rollback and lock release
after `os._exit`, WAL reader snapshot behavior, and an integral online backup.
These prove process-crash behavior. They do not prove power-loss durability.
WAL requires a local same-machine filesystem with normal SQLite locking; network
filesystems are outside this contract. Windows tests run here. A real macOS
locking, crash, and backup run remains pending and cannot be inferred from the
Windows result.
