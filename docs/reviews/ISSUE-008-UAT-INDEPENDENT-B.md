# Issue 008 offline UAT second independent review

## Decision

**APPROVE** the bounded Issue 008 offline UAT evidence at subject commit
`77385d007e4f42131ca6eddd88f12732b2ca2d0b`, tree
`b1c1e88d83d5467c79d677e971c8f25baa11e8ee`.

- Reviewer: second independent UAT reviewer
- Review date: `2026-09-14`
- Scope: repository-local ZCode offline UAT and release-artifact verification
- Result: all nine ordered gates passed; release acceptance remains blocked

This approval does not authorize installation, activation, deployment, promotion,
live ZCode access, process control, network access, or remote writes.

## Commit and tag chain

| Role | Object |
| --- | --- |
| Candidate commit A | `c71bebb4718b3db23b0b22ae8d89e592876d89a8` |
| Binding commit B | `8da6996840d5bf8f9330da2bb29862c13224b9e7` |
| Release commit C | `a21c49317f8cf751efed1ce81b1f1c139b933442` |
| Annotated tag object | `1788d1074e3a33e14964f73d8001686a774bc2f7` |
| Tag name and peeled target | `zcode-v0.2.0-dev.0` -> `a21c49317f8cf751efed1ce81b1f1c139b933442` |
| UAT subject commit E | `77385d007e4f42131ca6eddd88f12732b2ca2d0b` |

Git ancestry checks accepted A -> B -> C -> E. The annotated tag carries the
neutral `Maintenance AI <maintenance-ai@localhost>` identity and the message
`ZCode offline candidate release 0.2.0-dev.0`.

## Exact evidence bindings

| Artifact | SHA-256 |
| --- | --- |
| `docs/evidence/issue-008/input-a21c493.json` | `bfd98b0ae0da17be4235346a57a148c8710666dec97f83d7a35d11ee5c9b4c9b` |
| `docs/evidence/issue-008/result-a21c493.json` | `97130034342fdb419170d4f5753c8a8f23a535d927044e9495fd77961e784880` |
| `tools/run_zcode_offline_uat.py` | `78a7bcb1ab87dcfebbc27998372fce272784835c7167ce7ec223ae9b77dc9c5a` |
| `tests/test_zcode_offline_uat.py` | `9f3fe03477d950d60dca8d04bcb96a46b79ee93511bc78601b0ae45bc27ca2c5` |
| Input schema | `32f30e3c43af5671e09632558242b2f508eb39c0aea287f11cff9be0ef2f5be5` |
| Result schema | `af855c756e059254dbe32fc99004b8a465787c3f84dee4c2d6943a4c0a21020d` |
| Release manifest | `9ee812810a9e114752569dffa0b15aaa54cbd25f63257627c2d1bc449788a3ca` |
| Shared-core tree | `44108600b22f9584a057bf89ab360097db0778d3f474066dbd013da775723144` |

| Variant | Candidate tree | Manifest | Provenance | Archive SHA-256 | Size |
| --- | --- | --- | --- | --- | ---: |
| Native | `9787b4bcc5e2478a7e1b554ae0c1a179ce7cac90bde1440ba6bf66323c09e145` | `3704549b8fcca02fa2e627c51fdd10d3c2afc4c238f44b8e5c8caa660a4c7a40` | `fa6832cc90015a35a6abbd08f6c808363a37d3e44f2812562f9aaefeb07ab063` | `c5d9b6eba676a1635eb5e47c246e98770f68d293ee7d689f25079b7e24d4e1f1` | 74,324 |
| Generic/router | `1ca4992172d287f527e60486c48fab67369fff6f6134e13f07dde43d2d8f7f06` | `4664181aca14763bd72070c4abf9d39445a5eee0eca888a08a47b1a6b2649006` | `1dbf05a60b9a58cdcb91902b41423513579e5f6a9ac2aba1ab689b954c42753d` | `12c0ae06f32e75ccc14c07d643b1c861aa6c76ff0ea6ad58012164915cf12098` | 164,418 |

## Independent verification

The committed result and a fresh CLI replay both returned `status=passed`,
`release_acceptance=blocked`, and `deployment_allowed=false`. The replay passed
the ordered manifest, schema compatibility, adapt anchors, compile, unit,
selftest, package safety and reproducibility, discovery, and fault-UAT gates.
Its structured result matched the committed evidence exactly except for the
expected total and per-gate `duration_ms` observations.

All seven fault domains passed: pointer replacement, lock contention,
transactional SQLite writer crash, corrupt legacy import, structured provider
failover, malicious package rejection, and discovery collision. Snapshot tamper,
source swap, synchronized shared-core tamper, binding mismatch, wrong-location
discovery, malformed I-JSON, and arbitrary router-error probes failed closed.

The 13-test Issue 008 suite passed in 71.292 seconds. It includes the E regression
that uses a short run-scoped snapshot root, leaves foreign concurrent scratch
directories untouched, and removes only its own snapshot on success and failure.
The broader 48-test release, fresh candidate rebuild, source/overlay drift,
manifest/provenance tamper, strict three-way alignment, reproducible archive, and
malicious ZIP suite passed in 113.620 seconds. Ruff reported no findings for the
driver and the targeted tests.

Independent archive inspection found 28 native and 54 generic regular entries,
no unsafe or duplicate path condition, no symlink entry, and no CRC failure.
Fresh extraction reproduced each candidate tree hash, and fresh archive creation
reproduced each archive SHA-256 exactly. The generic candidate contained zero
occurrences of the obsolete `_dispatch/plan_status.json` literal.

## Acceptance boundary

The result keeps these gates pending: real ZCode isolation and discovery, local
fake-provider canary, macOS real-machine validation, and independent final
review. This document satisfies the independent-review item only for the exact
objects and hashes above. Any change to the bound commits, tag target, driver,
input, result, schemas, candidates, manifests, provenance, archives, or shared
core requires new independent evidence.
