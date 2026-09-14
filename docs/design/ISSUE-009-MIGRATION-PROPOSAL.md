# Issue 009 ZCode migration proposal and synthetic rehearsal

## Status and boundary

This document describes a ZCode-only proposal. It is not a live migration
procedure and grants no authority to install, deploy, promote, activate, stop a
task, or access a live ZCode source or state location. The machine-readable
plans fix `execution_allowed=false`, `promotion_allowed=false`,
`release_acceptance=blocked`, and `authorization_receipt=null`.

The proposal binds the exact Issue 008 subject result and its later independent
review through Git blob bytes. This avoids platform-dependent line-ending
hashes. It also binds both candidate tree and deterministic archive hashes, the
shared-core version and tree, and all five Issue 009 schemas.

## Plan relationship

The promotion plan refers to `zcode-issue-009-rollback-v1` by policy identity
only. The rollback plan binds the promotion plan SHA-256. The proposal bundle
then binds both plan hashes. This one-way relationship prevents a hash cycle.

The planned forward journal is:

`PREPARED -> DRAINING -> SNAPSHOTTED -> SWITCHED -> CANARY -> COMMITTED`

Every failure ends in `ROLLED_BACK` or `ROLLBACK_BLOCKED`. The first business
write after `COMMITTED` is the irreversible boundary. Business opening is a
separate owner-only final action and remains disabled in this proposal.
The journal records the rejected open decision as a non-state event after
`COMMITTED`; rollback remains available until the first business write.

## Drain, backup, switch, and rollback rules

Dispatch is frozen first. Existing work is allowed to finish naturally; the
proposal never kills workers. Migration cannot continue while a legacy writer,
direct-resume path, changing quiet-period observation, or lost lease remains.
The user's primary conversation is preserved. Old workers may be represented
only as linked successor sessions in a future authorized implementation.
PID or process enumeration may be collected only as supplementary evidence. It
cannot establish that a writer or direct-resume path has stopped, cannot replace
the authoritative drain proof and quiet-period observations, and can never
satisfy the drain gate by itself.

Before a switch, a new namespaced and schema-compatible snapshot must exist.
The non-secret backup inventory includes source, router, payload, pointer, site
metadata, state and schema, task definitions/actions/triggers, worker map, and
native dirty evidence. Credential-bearing material is rejected.

The pointer switch is compare-and-swap against both its expected revision and
raw pointer hash. Task identity, actions, and triggers must also match. Canary
work is isolated and read-only and performs no business dispatch. Rollback
blocks new work, drains writers, restores a compatible snapshot, restores the
old pointer and exact task identity, and records the terminal event. Without a
compatible snapshot or trusted down-migration, online rollback is blocked.

## Rehearsal model

`tools/rehearse_zcode_migration.py` uses only a private temporary directory, a
temporary SQLite journal, a fake monotonic clock, and synthetic pointer, task,
worker, and callback values. It performs no sleep, network call, process
control, task registration, patrol, bootstrap, deploy, or live adapter call.
Its result destination is limited to the fixed Issue 009 evidence directory or
an already-existing private temporary directory, and is created exclusively.

The proposal validator invokes Git read-only with fixed argument vectors and
`shell=False`: two `git show <commit>:<path>` reads and one
`git merge-base --is-ancestor` check. It never accepts Git arguments from the
rehearsal fixture.

Journal event hashes include the run, proposal bundle, synthetic site, and lease
identities in addition to monotonic `seq`, `prevhash`, and `eventhash` values. The
fault matrix covers lease conflict/loss, drain deadline, writer return,
direct-resume activity, quiet-period reset, partial/incompatible/credential
snapshot, pointer CAS and third-value conflict, task identity mismatch, crash
after switching, canary failure/deadline, missing business-open authorization,
post-write rollback blocking, evidence tamper, and isolation escape.

The result validator recreates every scenario from the signed input fixture and
requires byte-equivalent structured outcomes, valid transitions, a terminal
last event, exact scenario order, and matching input, bundle, tool, and commit
bindings. Run, result replay, and artifact replay use the same request-binding
validator. It fixes the synthetic old release, pointer revision and raw hash;
derives the new release identity from the bundle's shared-core version; and
binds both candidate variants and the Git-verified Issue 008 ancestry. The
artifact replay validator requires an externally supplied index digest and the
complete fixed artifact inventory.

Snapshot assets use nine exact categories and reject reserved control names,
case-fold collisions, non-NFC names, traversal, links, and reparse points. The
written manifest is reread and every normalized path, category, size, and hash
is verified against both the fixture and the snapshot bytes.

Only `synthetic_transition_ticks` are reported. They describe the deterministic
fake clock and are not elapsed time. RPO 0 is claimed only before business
opening. Live RTO remains `pending`.

## Pending live gates

The following remain pending: actual ZCode loading and discovery, proven
ZCode-only deployment roots and separation from Codex/shared paths, macOS
real-machine validation, operational cadence and task inventory, live writer
and direct-resume drain proof, old release and rollback materials, and explicit
authorization for live execution. The proposal must be revised and reviewed
against that evidence before any live action.
