# Issue 006: deterministic ZCode provider routing

This offline candidate defines routing and state transitions without contacting
providers, starting sessions, reading live configuration, or executing a command.
The caller supplies an attempt callback; configuration supplies an argument
vector, never shell or generated-code text.

## Configuration and identity

`load_config` accepts bounded UTF-8 strict JSON under schema
`mb-dispatch-provider-routing-v1`. Duplicate keys, extra/missing fields, floats,
unsafe integers, excessive nesting, controls, and malformed values fail with the
fixed `provider routing failed` error. Every JSON key and string value must be
Unicode NFC. Every pool explicitly declares:

- `pool_id` and exactly one `lane`
- `quota_bucket_id`, which may intentionally be shared by pools
- resolved `provider`, `model`, canonical HTTP(S) `api`, `reasoning_effort`, and
  `service_tier`
- an `argv` JSON list whose strings are passed as data without shell parsing

Every pool appears exactly once in its declared lane sequence. A transition map
may add one fallback lane to the requested lane. Routing takes those one or two
sequences as the complete plan: it does not infer a lane from a fallback model,
follow another transition, or return to the first lane. The configured attempt
bound is capped at 32, and one routing execution attempts each quota bucket at
most once.

The router accepts only an open Issue 005 `StateStore` whose namespace is
`consumer=state`, `platform=zcode`. The store already binds the canonical site
key and schema to its isolated SQLite path. Router records add a versioned key
prefix rather than creating another filesystem namespace:

| Ledger | Key | Value |
| --- | --- | --- |
| `quota` | `provider-routing-v1/bucket/<quota_bucket_id>` | breaker state, reopen time, and lease |
| `cursor` | `provider-routing-v1/cursor/<lane>` | next fixed-sequence offset |
| `runs` | `provider-routing-v1/binding/<binding_id>` | managed provider/model/API/session binding |
| `runs` | `provider-routing-v1/execution/<run_id>` | requested route and every reserved/finalized attempt |

All identifiers use bounded non-path grammars. Errors never include a provider
response, configuration bytes, API userinfo, argument payload, local path, or
credential.

## Capability gate

Every dry run, execution, and managed-session operation requires an explicit
`RoutingCapabilityMatrix`. Its evidence schema binds `platform=zcode`, operating
system (`windows` or `macos`), canonical site key, pool ID, provider, model, API,
allowed reasoning efforts and service tiers, source, observation hash, UTC
timestamp, and the fixed `behavior` basis into a metadata hash. Evidence is
fresh for at most 24 hours with one minute future tolerance. The matrix must have
exactly one check for every configured pool. A missing, `unknown`, `unsupported`,
stale, cross-site, cross-OS, non-behavior, mismatched, or hash-invalid required
check fails before routing state changes. Version text cannot satisfy the basis.
The routing matrix also contains an Issue 004 `identity.CapabilityMatrix` for
the same operating system and calls its complete required host gate before any
routing operation. Pool evidence therefore cannot substitute for host evidence
such as skill discovery/load, app-server, configuration schema, resume metadata,
provider/model/reasoning/service-tier reporting, or the OS-specific atomic
pointer operation.

## Selection and execution

`dry_run` opens one read snapshot and reads cursor and breaker records. It never
opens a `StateStore` transaction, advances a cursor, obtains a lease, appends an
event, or writes a ledger row. Its decision reports `attempt_status=not_attempted`
and `actual=None`; the explicit resolved provider/model/API remain proposed
values only. A missing cursor alone means offset zero; a negative, boolean,
string, or otherwise damaged cursor fails closed. CLOSED, OPEN, and HALF_OPEN
records have canonical field invariants, and malformed breaker state is rejected.

`execute` creates the fixed candidate plan and execution ledger in a short
transaction. Each attempt uses another short transaction to reserve and recheck
one opaque bucket lease, then commits before invoking the callback. The callback
runs with no SQLite transaction held. A final short transaction compares the
same `lease_id`, records actual metadata, advances the cursor, and finalizes the
breaker. A callback crash therefore leaves a visible reserved attempt and lease
until expiry; another worker skips it. An expired OPEN breaker becomes HALF_OPEN
under its single lease. Success returns it to CLOSED. Only an `AttemptResult`
with `success=false`, integer HTTP status 429, and `error_kind=rate_limit` opens
the shared quota bucket. Text matching, exceptions, and an unrelated HTTP 429 do
not create quota evidence. When no candidate succeeds or every bucket is
unavailable, the outcome is `all_pools_bad`.

When `now` is supplied, it is the fixed deterministic time for the operation.
Otherwise every reservation and finalization reads a fresh UTC time from the
system clock or injected test clock. Lease expiry starts at reservation; a
structured-429 cooldown starts when its callback result is finalized. Canonical
HALF_OPEN state requires `lease_until > reopen_at`, so an equal or inverted
interval fails closed. Each attempt also binds its reservation epoch. If the UTC
clock moves backward before finalization, finalization fails closed and leaves
the already committed lease and reserved ledger entry intact until the original
lease deadline. A backward wall-clock step therefore cannot publish an earlier
cooldown or make another concurrent worker acquire the bucket early.

Requested, resolved, and actual provider/model/API/reasoning-effort/service-tier
data remain separate through configuration, attempt specs, decisions, and the
runs ledger. Every actual field is named and requires exactly one status:
`verified`, `not_reported`, or `unsupported`. Only `verified` carries a value;
provider/model syntax and canonical API are validated, while verified reasoning
and tier values must be allowed by the pool's capability evidence. The router
never copies requested or resolved values into actual fields or infers a lane
from model text.
Every field reported as `verified` must also equal this attempt's resolved pool;
an allowed-value list does not authorize a silent provider adjustment. After a
callback returns mismatched actual metadata, the lease-CAS finalization
transaction records the normalized original actual report and session metadata
with `failed_actual_mismatch`, releases the lease, and marks the run
`actual_mismatch`. The API then raises its fixed error without selecting the
attempt, advancing its cursor, attaching a managed session, or trying fallback.
API validation at every direct object boundary requires Unicode scalar text in
NFC before canonical URL processing; direct `Pool`, capability evidence, or
`ActualReport` construction cannot bypass that contract. DNS hosts use the same
label grammar and IDNA A-label round-trip rule as Issue 004 and cannot exceed
253 ASCII characters. IPv6 literals are compressed and bracketed; raw or encoded
zone identifiers are outside this routing schema and are rejected.
Strict JSON applies the same Unicode-scalar, NFC, and C0/DEL rejection to every
dictionary key as to string values. Capability observation hashes therefore
cannot admit unsafe keys through direct construction.

An attempt may report a validated session ID on either success or failure when
the provider actually created or identified a session. A missing report remains
`None`; the router never derives it. Every finalized runs-ledger attempt,
`AttemptRecord`, and `RouteDecision` carries that value, allowing a successful
decision to feed managed-binding creation without losing actual session metadata.

## Resume boundary

`record_managed_binding` creates an immutable managed binding for one explicit
pool, authoritative verified five-field actual report, and session scope.
`resolve_resume` accepts only that exact schema and calls an authoritative
precheck before resuming. Resume requires the stored resolved binding, verified
actual metadata, session scope, and non-null session ID all to match and the
precheck to return literal `True`.

Any provider, model, API, or scope change, failed precheck, or missing session ID
prevents resume. A non-interactive request creates a separately named managed
successor linked to the predecessor, with no session ID until an external session
creation step records one. Interactive resolution uses a read snapshot and
creates no successor or other SQLite write. Missing or unmanaged state is never
treated as resumable.

`attach_successor_session` is the only successor finalization API. In one write
transaction it checks the named predecessor, exact linked-predecessor relation,
configured resolved pool, capability evidence, authoritative verified actual
metadata, and literal-true precheck. The deeply frozen precheck envelope includes
the normalized proposed session ID alongside predecessor, successor, and actual
metadata, so the authority evaluates the exact ID that would be committed. It
permits one compare-and-set transition from `session_id=None, actual=None` to that
supplied real session and actual report. Reattachment, a wrong predecessor, a
session ID rejected by the authority, a changed resolved binding, or
non-authoritative actual metadata fails closed.

## Verification boundary

Tests use only `TemporaryDirectory` SQLite databases and inert callbacks. They
cover cross-lane pool contamination, cyclic transition configuration, shared
bucket de-duplication, dry-run row counts, strict cursor/breaker corruption,
capability cross-binding and freshness, strict five-field actual reporting,
structured 429 classification, callback-outside-transaction behavior, crash-held
leases, lease-CAS tampering, concurrent HALF_OPEN leases, complete multi-attempt
runs records, managed resume mismatches, one-time successor attachment,
interactive zero-write behavior, NFC rejection, and shell-shaped argument
payloads remaining literal data. No test invokes a provider client or shell.
