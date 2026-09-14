# Issue 009 independent final review

## Decision

**APPROVE** the repository-local Issue 009 proposal and synthetic rehearsal at
subject commit `216b15c434bb8d852aca284a5bce586dddd58e3b`, tree
`93faa69b4ddfe1e4b9f4855ed52b6f8c888e43a8`.

- Review date: `2026-09-14`
- Subject parent: `0cd5c6ee5b8ac8d16d2fe91419406fdf209fd6b4`
- Rehearsal base and Issue 008 review commit:
  `9a2b022521f487d252cd4b5a48a1a666b872715a`
- Issue 008 UAT subject: `77385d007e4f42131ca6eddd88f12732b2ca2d0b`
- Scope: ZCode migration proposal and synthetic-only rehearsal

This approval covers only the exact proposal evidence below. It does not
authorize live access, installation, activation, dispatch or task changes,
writer drain, migration, rollback, promotion, deployment, or release. The
reviewed objects retain `execution_allowed=false`, `promotion_allowed=false`,
`release_acceptance=blocked`, `authorization_receipt=null`, and all live gates
as pending. Any future live action requires the separate user-reviewed field
decision specified by the Issue 009 plan.

## Exact bindings

The following SHA-256 values were freshly recomputed at the subject commit.

| Artifact | SHA-256 |
| --- | --- |
| Proposal bundle | `5b8e8b54e73578ffb49b688f5ee2921eb6ddec78870dbc69068abd3b69c23e6b` |
| Promotion plan | `eb1a70f98cc63b58667e6626d25c99f051fe3ab0e026883a5b9dc06a2025eafd` |
| Rollback plan | `0fd3fb8e4613b98620046f4a73954adbff2c546a2e2d89f3940246ea1d392d58` |
| Rehearsal input | `e5e331c1212d09134a4bacc86061a477c615d80d2ab4de270d8a7ff3ab0c4750` |
| Rehearsal result | `345915295e4bee5b089ba5fd89dd90f510ad80a060d1dbbea00205f7d309b659` |
| Artifact index | `003d83a9074fa80c45d9bcdbc4444a31487c26ccd47bd705f5f6c8d92398100b` |
| Rehearsal runner | `573f933b00526681e82d514a58f35f7fc77fc9cdc5bc9ab1527ecbc0f0e440d5` |
| Proposal validator | `c88c053ace71d92e690a205264f7ba31838e8b6683d74c963fca83bc3119a6dd` |
| Proposal design | `e5bce0da5020b66458731a26db43a173bc4c43672cddaef606f91a5c5a4ce995` |
| Promotion schema | `24ffae73332b05a321b96a8582d13646566126712e58dc8c62b07e010e0816ad` |
| Rollback schema | `ab7ed5c488b464ca1fd04af79d1f7d464b5983dd6c96b9f9f1171a067c81a159` |
| Bundle schema | `b9c24e67fb6cc726598963433948d81258bb223455314353e144306e210cf575` |
| Proposal tests | `5fc01bf5e8d9930ffd5a5f61c9eb4d48234f62853e6dd3a6c7ea2fe7408af350` |
| Rehearsal tests | `ec3a64c0edef50ce5a400d533c9736292b2c87f91a7d87f55f3b1d6b75676ecd` |
| Rehearsal fault tests | `86b5e01cc0baea841ac7557f60b57e632f56153a677dee159054482cac3c83be` |

The artifact index contains the fixed complete set of 16 files. Every indexed
file matched its recorded size and SHA-256. The proposal validator independently
returned the same promotion, rollback, and bundle hashes. A fresh CLI rehearsal
produced the checked-in result byte for byte, and artifact replay with the
externally supplied index digest returned `release blocked`.

The rehearsal base contains both required independent Issue 008 reviews:

| Review in base `9a2b022...` | Git blob SHA-256 |
| --- | --- |
| `docs/reviews/ISSUE-008-UAT-INDEPENDENT-A.md` | `72fef44b93cc10a9a8ec78cfd310740b6eba188b182f9dc7d0965cf213f9cd04` |
| `docs/reviews/ISSUE-008-UAT-INDEPENDENT-B.md` | `c6943c96f7bca5c007879e3f05904ceb8566765c8e0520c8864bc28da2c258d9` |

The bundle binds the second review, the Issue 008 result Git blob, and their
ancestry. The validator reads immutable Git blobs through fixed-argument
commands, so checkout line endings cannot alter the evidence hash. The LF/CRLF
fixture verifies the working copy normalizes to the committed LF bytes.

## Acceptance criteria

### Drain and successor boundary

The plan freezes new dispatch before drain, preserves the primary conversation,
allows existing work to finish naturally, and fixes `kill_workers=false`. It
requires a quiet period and hard-blocks progress while a legacy writer or
direct-resume path remains active. Old workers may appear only as linked
successor sessions in a later authorized implementation, never as a migrated
user conversation.

The prior review blocker is closed in machine-verifiable form. The plan,
closed schema, and validator all require:

- `pid_process_enumeration_role="supplementary_only"`;
- `pid_process_enumeration_sufficient=false`;
- `legacy_writer_direct_resume_proof_required=true`.

The negative regression changes each rule independently, recomputes the
promotion, rollback, and bundle hashes, and still requires validation to fail.
PID or process enumeration therefore cannot satisfy the authoritative drain
proof. The rehearsal separately covers drain timeout, writer reappearance,
direct-resume activity, and quiet-period reset.

### Phase, lease, namespace, and canary boundary

The forward machine is exactly `PREPARED -> DRAINING -> SNAPSHOTTED ->
SWITCHED -> CANARY -> COMMITTED`; failures end in `ROLLED_BACK` or
`ROLLBACK_BLOCKED`. A unique migration lease is journaled, and lease conflict
or loss blocks progress. Every journal row has monotonic `seq`, `prevhash`, and
`eventhash` values bound to the run, bundle, site, and lease identities.

Snapshot/import targets a new namespace before pointer switching. Canary work
is isolated and read-only, requires cadence, deadline, and success threshold,
and dispatches no business work. Business opening is a separate action after
`COMMITTED`; without authorization it is rejected and rolled back. Only the
explicit post-write fault crosses the irreversible boundary, after which
rollback is correctly blocked.

### Backup and no-live boundary

The complete future backup inventory is source, router, payload, pointer, site
metadata, non-secret state and schema, task definitions/actions/triggers,
worker map, and native dirty evidence. The synthetic snapshot contains one
non-empty asset in each of those nine categories. Credential fields and
content, authorization headers, Bearer strings, provider tokens, cloud access
keys, cookies, sessions, and private-key material fail closed. Snapshot paths
also reject traversal, links, reparse points, reserved names, non-NFC names,
and case-fold collisions.

The saved and fresh results record `execution_profile=synthetic-only` and
`live_calls=0`. The implementation has no injectable external command,
network, or live adapter surface and uses a private temporary root, synthetic
pointer/task/worker records, SQLite, and a fake clock.

### Rollback and recovery boundary

Rollback order is fixed as: block new work, drain writers, verify a compatible
snapshot or trusted down-migration, restore the compatible snapshot, restore
the old pointer revision and raw hash, restore exact task identity/actions/
triggers, then journal the terminal state. Missing, partial, corrupt,
credential-bearing, or schema-incompatible snapshots block rollback when no
trusted down-migration exists.

The first business write after `COMMITTED` is the irreversible point. RPO 0 is
claimed only before business opening. The result reports deterministic
synthetic ticks and keeps live RTO `pending`; a measured authorized field
rehearsal is required before any live RTO claim. This remains a proposal and
was not executed against a live system.

## Verification

- 33 proposal, rehearsal, replay, and fault tests passed.
- All 20 ordered scenarios ran; success had no fault and all 19 negative
  scenarios detected their injected fault.
- Fresh result generation was byte-identical to the bound result.
- Proposal validation and complete artifact replay passed with `live_calls=0`.
- Ruff passed for both tools and all three targeted test modules.
- `git diff --check` passed from the two-review base through the subject.

Any change to the subject commit or tree, base, Issue 008 reviews or result,
plans, bundle, schemas, runner, validator, fixture, result, artifact index, or
tests invalidates this approval and requires another independent review.
