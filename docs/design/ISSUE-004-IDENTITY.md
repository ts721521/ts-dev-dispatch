# Issue 004: ZCode site identity and capability contract

This standard-library candidate performs only offline data transformations. It
does not read a live ZCode installation, configuration, credential helper,
task, session, or runtime. It does not establish any real capability as
verified.

## Canonical site identity

`parse_site_identity` requires `platform="zcode"`. HTTP(S) remotes contain
exactly `/owner/repository`; SSH accepts both
`ssh://transport-user@host/owner/repository.git` and
`transport-user@host:owner/repository.git`. SSH always requires an explicit
HTTP(S) API origin with the same normalized host. The implementation never
guesses an API endpoint. SSH transport username is validated and discarded; it
does not enter canonical bytes or the identity hash. Passwords and HTTP userinfo
are rejected.

Before URL parsing, C0 controls and DEL are rejected. Scheme and DNS host are
lowercase, Unicode DNS labels use ASCII IDNA form, A-labels must round trip, and
every resulting label must satisfy LDH syntax without a leading or trailing
hyphen. At most one terminal DNS root dot is removed; multiple terminal dots are
rejected. An authority colon must have a port, including after bracketed IPv6.
IP addresses use `ipaddress` canonical form. Numeric dotted hosts must
be strict four-octet IPv4, so shorthand such as `127.1` and leading-zero forms
are rejected. Single-label DNS names, percent escapes, empty path components,
repeated or trailing slashes, queries, fragments, and traversal are rejected.
Every identity failure is the fixed `site identity invalid`; input is never
reflected by the exception.

The canonical record contains only sorted compact JSON fields `scheme`, `host`,
`port`, `owner`, and `repo`. HTTP defaults are explicit (`80` and `443`). The
site key is lowercase SHA-256 of those exact bytes. Owner and repository remain
case-sensitive. Credential-helper username is passed through the separate
`credential_helper_query` interface and cannot alter owner or the site key.

Roots, tasks, locks, pointer, state, and HUD use `ConsumerNamespace`. Direct
construction validates the consumer allowlist, `platform=zcode`, safe schema,
and a lowercase 64-digit site key. Derived keys have one form:

```
platform=zcode/schema=<schema>/site=<sha256>/<consumer>
```

## Strict observation serialization

Capability observations use a strict I-JSON-compatible subset: dictionaries
with string keys, lists, booleans, null, Unicode scalar strings, and integers in
the interoperable range `[-(2^53-1), 2^53-1]`. Floats, tuples, non-string keys,
surrogates, and other Python objects are rejected. Encoding is ASCII JSON with
sorted keys and compact separators. Container nesting is limited to 64 and an
active-container identity set rejects list or dictionary cycles. Any residual
`RecursionError` becomes the fixed capability error. Tests pin golden canonical
bytes and hashes.

## Capability and evidence binding

All evidence binds these fields:

- capability name
- `platform=zcode`
- operating system
- `evidence_schema=capability-evidence-v1`
- basis: `behavior`, `version`, or `build_info`
- evidence kind
- observation hash
- normalized observation time
- safe source identifier

`observation_hash` covers the strict canonical observation. `value_hash` covers
all metadata above plus `observation_hash`. Raw observations are not retained.
The constructor recomputes `value_hash`, so changing metadata invalidates the
evidence. A source is either one safe identifier or a repository-relative POSIX
path of safe segments; drive-qualified, absolute, backslash, empty, and dot
segments are rejected.

A `verified` check requires evidence whose basis is exactly `behavior`.
Renaming a version or build-information evidence kind cannot make its basis
behavioral. Matrix construction requires every key in the operating system's
required set and verifies that each evidence capability, platform, and OS match
that key and matrix.

The common required capabilities are ZCode skill discovery/load, app server,
config schema, resume metadata, and provider/model/reasoning/service-tier
reporting. OS-specific requirements are:

- Windows: `windows_atomic_pointer_replace`
- macOS: `posix_atomic_pointer_replace`

Windows evidence cannot satisfy a macOS matrix, and macOS cannot replace its
atomic-pointer check with the Windows capability. Each status is `verified`,
`unsupported`, or `unknown`; every required non-verified status fails closed.

`observed_at` is strict RFC 3339 UTC using `Z` or `+00:00`, normalized to `Z`.
The verification gate defaults to a 30-day maximum age and five-minute future
clock-skew tolerance. Callers may reduce maximum age; stale evidence or evidence
beyond the future tolerance fails the same fixed
`required capability unavailable` error.
