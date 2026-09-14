# Issue 006 isolated offline implementation review

- Review date: 2026-09-14
- Independent review disposition: **APPROVE**
- Review scope: isolated offline implementation only

## Functional scope

The reviewed implementation provides deterministic ZCode provider, model, API, reasoning-effort, and service-tier routing over the Issue 005 state API. It uses explicit capability evidence, fixed pool and fallback sequences, transactional quota and cursor ledgers, bounded structured-429 failover, and managed-session provenance without contacting a provider or starting a session.

## Bound files

| Role | File | SHA-256 |
| --- | --- | --- |
| Implementation | [provider_routing.py](../../src/mb_dispatch_core/provider_routing.py) | `95fe0791f6ee6a2d1e3b0ec0d6018c9def0e1991db52cfb7f26d79be0ec1f045` |
| Tests | [test_provider_routing.py](../../tests/test_provider_routing.py) | `3cfd02973efe2ca8fa8567ff46338a8ba8c7c525d6435a3509160015d39c5c69` |
| Design | [ISSUE-006-PROVIDER-ROUTING.md](../design/ISSUE-006-PROVIDER-ROUTING.md) | `b28d5a6b37718b5bbc19ebed234d6996364e23d06987fa278d9cc99a7227b08a` |

The approval applies only to these exact file bytes. Any change to a bound file requires new review evidence and hashes.

## Verification evidence

The implementation agent recorded:

- Targeted provider-routing suite: 23 passed.
- Full repository suite: 151 passed and 5 skipped.
- Ruff check, Ruff format check, and compilation passed.

The independent review issued final **APPROVE** after confirming:

- Every operation passes the complete Issue 004 host-capability gate and pool-specific behavior-evidence gate before routing state changes.
- Dry runs remain zero-write and report proposed resolved values without inventing actual execution metadata.
- Execution uses short lease-reservation transactions, runs callbacks outside SQLite transactions, and uses lease compare-and-swap during finalization.
- Injected or real clock handling preserves lease and cooldown ordering; structured 429 results drive bounded breaker opening, cooldown, HALF_OPEN re-entry, and fail-closed `all_pools_bad` behavior.
- Strict JSON and direct API boundaries reject malformed, non-canonical, unsafe, or cross-bound capability and routing data.
- Requested, resolved, and actual provider, model, API, reasoning effort, and service tier remain distinct; verified mismatch evidence for any of the five actual fields is recorded as a failed mismatch without cursor advance or fallback.
- Managed sessions preserve authoritative actual metadata and predecessor provenance; successor session attachment is a one-time compare-and-swap transition.
- Callback crashes leave an observable lease until expiry, and concurrent workers skip a currently leased bucket.

## Pending gates

Live-provider behavior, actual ZCode loading and discovery, macOS real-machine behavior, independently verified ZCode-only deployment targets, live deployment, release acceptance, and promotion remain `pending`. This review does not close or change the remote issue, milestone, release, or promotion state and does not authorize live provider calls, activation, deployment, or migration.
