# Issue 003: read-only activation and crash-consistent pointer switching

This is an isolated ZCode file protocol. It does not inspect or change a live
installation. It has no installer, upgrade, repair, bootstrap, task-registration,
state-migration, or SQLite entry point.

## Qualified layout and reader contract

Every path derives from the Issue 004 `pointer` namespace:

```text
<root>/platform=zcode/schema=<schema>/site=<site-hash>/
  pointer/current.json
  pointer/journal.json
  pointer/site.lock
  releases/<release-id>/RELEASE.json
```

Callers must provision this isolated layout separately. Activation never creates
layout or release directories. A pointer contains schema, platform, full namespace
key, monotonically increasing revision, release identifier, and candidate tree
SHA-256. Its canonical raw bytes are part of the compare-and-swap condition.

The ordinary reader opens and reads `current.json` once, closes its pointer handle,
validates canonical bytes, and resolves one existing release directory. It then holds
a stable OS directory handle until the returned binding is closed. Relative reads use
that handle on POSIX; Windows revalidates the held and visible directory identity
around safe relative opens. A release rename and same-name replacement therefore
continues against the held inode or fails explicitly rather than silently reading the
replacement. `RELEASE.json` binds the same ZCode namespace, release identifier, and
tree hash. Release directories are immutable inputs to this protocol; modifying one
after publication violates the contract and is not repaired by activation.

## Mutation and journal protocol

Before the first possible write, the complete OS-specific Issue 004 capability
matrix must be fresh and behavior-verified. The site lock then covers both revision
and raw-pointer-hash CAS. The new pointer is written to an exclusive random file in
the pointer directory, flushed, and closed before replacement. Replacement calls
`os.replace` without deleting the old pointer first.

The journal binds the ZCode namespace, a random operation identity, old/new revision
and raw hashes, plus the pointer temporary file's exact basename, platform file
identity, byte length, and raw hash. Its complete stage history is append-only within
each canonical journal version. Every event includes `seq`, `prevhash`, and
`eventhash`; parsing recomputes the chain and validates the legal transition.
After the temporary file is durable, its identity is persisted while the history is
still `PREPARED`; only then is the `TEMP_DURABLE` event appended.

The canonical history advances through:

```text
PREPARED -> TEMP_DURABLE -> REPLACE_STARTED -> COMMITTED
                                      \-----> ABORTED (recovery sees old)
```

Before replacement, the temporary file is reopened with a Windows safe handle or a
POSIX parent `dir_fd` and its regular-file type, parent identity, file identity,
length, and raw hash are checked while the site lock remains held. After replacement,
the exact installed pointer raw hash and revision are checked before `COMMITTED`.

Recovery never repeats replacement and always takes one pointer snapshot.
`PREPARED`, `TEMP_DURABLE`, and `ABORTED` accept only the exact old revision and raw
hash. `COMMITTED` accepts only the exact new pair. `REPLACE_STARTED` maps old to
`ABORTED` and new to `COMMITTED`. Any third value, phase contradiction, unknown state,
chain alteration, replayed operation identity inside an event, or skipped transition
fails closed. Failure and recovery may remove only the journal's exact temporary
basename when identity, length, and hash still match; no directory scan or glob is
used.

## OS boundary

Windows uses a `CreateFileW` lock handle with share mode zero and validates reparse
and parent directory identity. Replacement retries only WinError 5, 32, and 33 for a
bounded number of attempts. Exhaustion preserves the old pointer and fails.

macOS uses `flock`, `O_NOFOLLOW`, atomic replacement, and parent-directory `fsync`.
The implementation and synthetic retry tests are present, but real macOS lock,
filesystem, and crash evidence remains pending.

Tests demonstrate process-crash recovery by terminating real children with
`os._exit(91)` after each persisted phase, after pointer replacement, and after the
terminal journal write. They also exercise a real Windows cross-process lock. This is
process-crash evidence only. No power-loss durability claim is made. Windows junction
coverage is capability-dependent and is skipped when the test account cannot create
one; real macOS evidence remains pending.
