# Issues 005 and 007 independent final review

## Decision

**APPROVE** the bounded offline results for Issue 005 and Issue 007 at the
following exact commits:

- Implementation (A): `c71bebb4718b3db23b0b22ae8d89e592876d89a8`, tree
  `c6107b70bd8e2e7e17e2a3f971be48440e673891`
- Binding (B): `8da6996840d5bf8f9330da2bb29862c13224b9e7`, tree
  `965e634615bd33378cf3d042d2403fe3e9a20ff5`
- Review date: `2026-09-14`
- Scope: repository-local ZCode state wiring and candidate construction

This review records the independent checks performed against A and B. It does
not authorize live access, legacy-state import, installation, activation,
deployment, promotion, or release. Both candidates remain
`deployment_allowed=false`.

## Issue 005 state wiring

The native and generic candidates exercise real public business entrypoints
for all eight state domains through `StateStore`: runs, quota, cursor, mode,
metrics, breaker, heartbeat, and plan. The paths include run rebuild/persist,
mode save, HUD release, patrol cycle, route/spawn, app-server callback, and
routing decisions. Each test reads the resulting values from the same SQLite
snapshot.

Both variants inventory legacy JSON files before the business calls and prove
that the inventory is unchanged afterward. Removed legacy writer functions are
also checked by name across spawn, patrol, API, app-server, mode, quota, HUD,
and rebuild modules. This establishes real SQLite wiring rather than mirror
writes and finds no continuing JSON writer or dual-write path.

The focused state/native/generic/integration suite ran 51 tests: 50 passed and
the single POSIX-only database-replacement test was skipped on Windows. The
two candidate entrypoint tests independently observed all eight domains and
the absence of new JSON output.

## Issue 007 candidate binding

Both manifests bind `candidate_commit.value` exactly to A and are committed by
B. Their 82 file records were independently reread: all 28 native and 54
generic candidate files matched the recorded SHA-256 and byte size.

| Variant | Candidate tree | Manifest | Provenance |
| --- | --- | --- | --- |
| Native | `9787b4bcc5e2478a7e1b554ae0c1a179ce7cac90bde1440ba6bf66323c09e145` | `3704549b8fcca02fa2e627c51fdd10d3c2afc4c238f44b8e5c8caa660a4c7a40` | `fa6832cc90015a35a6abbd08f6c808363a37d3e44f2812562f9aaefeb07ab063` |
| Generic/router | `1ca4992172d287f527e60486c48fab67369fff6f6134e13f07dde43d2d8f7f06` | `4664181aca14763bd72070c4abf9d39445a5eee0eca888a08a47b1a6b2649006` | `1dbf05a60b9a58cdcb91902b41423513579e5f6a9ac2aba1ab689b954c42753d` |

Fresh clean reconstruction matched both checked-in candidates. The candidate
trees contain no `_dispatch/plan_status.json` reference, old S-state contract,
fixed six-item acceptance rule, or requirement to maintain a separate
three-file status set. The one remaining phrase “三件套” explicitly forbids
using a fixed checklist or PASS/WARN text in place of real acceptance criteria;
it is a rejection of the legacy contradiction rather than a second contract.

Ruff passed over the state implementation, both overlay trees, and the focused
tests. `git diff --check` passed from A's parent through B. Any change to A, B,
the state implementation, public candidate entrypoints, candidate contents,
manifests, provenance, or reconstruction inputs invalidates this review.
