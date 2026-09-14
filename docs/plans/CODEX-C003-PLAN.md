# C003 Codex improvement and independent release plan

Status: planning complete; implementation, installation, activation, and release
remain blocked.

Machine-readable contract:
[improvement-plan.json](../../platforms/codex/improvement-plan.json)

## Accepted evidence boundary

This plan uses only the accepted Codex evidence:

- C001 commit `1e8c57f302048f6dd2627c440742a1942326874b`, observation
  `2026-09-14T01:52:12.062852+00:00`, and evidence digest
  `944ff3ffb58eb022bfad6535e4afdaedc11dbe1f876d69e351f23df14377a1a9`;
- C002 review commit `61261af1d17c717528a8809d23ad1d400465924f`, original
  independent review commit `9f5f26beecfa4fb37ca5688fb330eb59bb23052d`, and review
  file SHA-256 `e8f83eb01a8fca6dec86640a64e9ef6a5c4cb1dd52427de8505771c1f7cf040b`.

No ZCode issue or historical source is treated as a Codex fact. C001 did not
observe a Codex native entry or a safe Codex-only installation target, so both
remain pending and block implementation where required.

## Priorities

### P0: correct the host contract and remove implicit mutation

C002-F1 found that both Codex-advertised descriptors describe ZCode behavior.
A future authorized implementation must create Codex-only descriptors in
isolated candidate roots. Every descriptor and manifest must say `platform=codex`
and identify the native or generic variant. Discovery tests must bind the exact
entry path and hash returned by Codex.

C002-F2 found that the router's `ensure` path performs broad, unpinned writes.
Discovery and ordinary invocation must be read-only. Installation, upgrade, and
repair must be distinct explicit operations requiring an exact Codex version,
externally distributed package SHA-256, reviewed target, and preflight result.
Failure must preserve the previous immutable release and its pointer.

### P1: make containment an atomic generic release boundary

C002-F3 proves that the router contains the payload. The generic package must
therefore version, install, accept, and roll back the complete router-plus-payload
tree as one unit. Two call names do not create two independent deployments.

The Codex native variant remains a separate distribution with its own version,
package, install target, acceptance record, and rollback history. A native action
must never write the generic target, and a generic action must never write a
native target.

### P2: complete link and reparse negative coverage

C002-F4 records a skipped Windows symlink test. A release gate must exercise
POSIX symlink, Windows symlink, and Windows junction rejection on capable
environments. A skip remains pending and cannot satisfy package or installation
acceptance.

## Variant release boundaries

| Boundary | Native `mb-dispatch` | Generic `mb-dispatch-any` |
| --- | --- | --- |
| Version namespace | `codex/mb-dispatch/native/<semver>` | `codex/mb-dispatch-any/generic/<semver>` |
| Candidate | `platforms/codex/mb-dispatch/candidates/<semver>` | `platforms/codex/mb-dispatch-any/candidates/<semver>` |
| Package | `dist/codex/mb-dispatch/native/<semver>/mb-dispatch-native.zip` | `dist/codex/mb-dispatch-any/generic/<semver>/mb-dispatch-any-generic.zip` |
| Install target | Pending verified Codex-only native root | Pending verified Codex-only generic version store; the observed tree is read-only evidence |
| Acceptance | `codex-native/<semver>` | `codex-generic/<semver>` |
| Rollback unit | Complete immutable native release | Complete immutable router-plus-payload release |

Exact semantic versions are assigned only when separately authorized candidates
are created. `version: null` in the Codex catalog remains correct because C003
does not build or publish a version.

Each variant requires provenance, source tree, candidate tree, package tree,
external archive SHA-256, explicit target, discovery result, tests, rollback
rehearsal, and independent review bound to exact hashes. Native cannot advance
until Codex independently reveals and verifies its loading path. Generic cannot
advance until a Codex-only version store and discovery-compatible pointer are
proved without modifying the observed live tree.

## Shared content and cross-platform isolation

Reuse between Codex and ZCode requires compatibility evidence for each consumer,
an immutable shared semantic version and source SHA-256, each consumer's output
tree SHA-256, and separate Codex and ZCode acceptance. Neither platform may
automatically update, promote, or overwrite the other. Unknown compatibility or
an unresolved shared live directory blocks implementation.

## Stop condition

C003 ends with this plan. It does not create an implementation issue, candidate,
package, installer, version, tag, release, pointer, or rollback action. A later
implementation needs separate user authorization and must satisfy the machine
readable gates before any live operation.
