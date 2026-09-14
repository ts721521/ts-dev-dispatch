# Issue 008 UAT independent review A

## Decision

**APPROVE** the first independent Issue 008 offline UAT review for the exact
objects and artifacts recorded below.

- Review date: `2026-09-14`
- Candidate implementation (A): `c71bebb4718b3db23b0b22ae8d89e592876d89a8`
- Candidate binding (B): `8da6996840d5bf8f9330da2bb29862c13224b9e7`
- Release candidate and tag target (C): `a21c49317f8cf751efed1ce81b1f1c139b933442`
- Final UAT subject (E): `77385d007e4f42131ca6eddd88f12732b2ca2d0b`
- Final UAT subject tree: `b1c1e88d83d5467c79d677e971c8f25baa11e8ee`
- Annotated tag: `zcode-v0.2.0-dev.0`
- Tag object: `1788d1074e3a33e14964f73d8001686a774bc2f7`
- Peeled tag target: `a21c49317f8cf751efed1ce81b1f1c139b933442`

A, B, and C are ancestors of E. The annotated tag peels exactly to C. Earlier
UAT subjects and results are historical and are not evidence for this decision.

This decision approves only the repository-local, synthetic ZCode UAT at E. It
does not approve a live run, release, installation, activation, promotion, or
deployment. The reviewed result remains `release_acceptance=blocked` and
`deployment_allowed=false`.

## Artifact bindings

These SHA-256 values were freshly recomputed from the files at E. The reviewed
Git objects also reproduce the same bytes.

| Artifact | SHA-256 |
| --- | --- |
| UAT input `docs/evidence/issue-008/input-a21c493.json` | `bfd98b0ae0da17be4235346a57a148c8710666dec97f83d7a35d11ee5c9b4c9b` |
| UAT result `docs/evidence/issue-008/result-a21c493.json` | `97130034342fdb419170d4f5753c8a8f23a535d927044e9495fd77961e784880` |
| UAT driver `tools/run_zcode_offline_uat.py` | `78a7bcb1ab87dcfebbc27998372fce272784835c7167ce7ec223ae9b77dc9c5a` |
| Input schema | `32f30e3c43af5671e09632558242b2f508eb39c0aea287f11cff9be0ef2f5be5` |
| Result schema | `af855c756e059254dbe32fc99004b8a465787c3f84dee4c2d6943a4c0a21020d` |
| Release manifest | `9ee812810a9e114752569dffa0b15aaa54cbd25f63257627c2d1bc449788a3ca` |
| UAT regression tests | `9f3fe03477d950d60dca8d04bcb96a46b79ee93511bc78601b0ae45bc27ca2c5` |
| UAT fault tests | `4877634bc389c27c375c94c7789dc3576d263150266183dcc47b60e807acaba0` |
| Release artifact tests | `398024b36002fdc5497e76078f8c6248f7b2f275c578f580c8f878dc09c042e0` |
| Current Issue 007/008 release review subject | `413d6e2b7a8b780d562efd510df0fdb89a2be33bfe13a3916a864c1415807895` |

The release manifest binds A and B, version `0.2.0-dev.0`, the annotated tag
name, and the following candidate artifacts. A fresh clean rebuild matched both
checked-in candidates and their archives.

| Variant | Candidate tree | Manifest | Provenance | Deterministic archive |
| --- | --- | --- | --- | --- |
| Native | `9787b4bcc5e2478a7e1b554ae0c1a179ce7cac90bde1440ba6bf66323c09e145` | `3704549b8fcca02fa2e627c51fdd10d3c2afc4c238f44b8e5c8caa660a4c7a40` | `fa6832cc90015a35a6abbd08f6c808363a37d3e44f2812562f9aaefeb07ab063` | `c5d9b6eba676a1635eb5e47c246e98770f68d293ee7d689f25079b7e24d4e1f1` |
| Generic/router | `1ca4992172d287f527e60486c48fab67369fff6f6134e13f07dde43d2d8f7f06` | `4664181aca14763bd72070c4abf9d39445a5eee0eca888a08a47b1a6b2649006` | `1dbf05a60b9a58cdcb91902b41423513579e5f6a9ac2aba1ab689b954c42753d` | `12c0ae06f32e75ccc14c07d643b1c861aa6c76ff0ea6ad58012164915cf12098` |

The four-copy shared-core tree remains bound to
`44108600b22f9584a057bf89ab360097db0778d3f474066dbd013da775723144`.

## Acceptance review

The fixed runner passed all nine gates in the required order:

1. `manifest`
2. `schema_compatibility`
3. `adapt_anchors`
4. `compile`
5. `unit`
6. `selftest`
7. `package_safety_reproducibility`
8. `discovery`
9. `fault_uat`

The fault gate exercised pointer replacement, lock contention, SQLite writer
crash, corrupt legacy import, provider failover, malicious package rejection,
and discovery collision against the real candidate interfaces. Negative tests
confirmed that process crash/nonzero exit, timeout, missing result, and forged
PASS text are hard failures. Additional closed-contract probes rejected wrong
nonces, unknown results, incomplete fault details, zero hashes, and candidate
races before, during, and after worker execution.

All executable gates ran from a hash-checked synthetic snapshot. E creates each
run in its own directory directly under the resolved system temporary root,
keeping the Windows execution path short. A concurrency regression held a
foreign `zcode-uat-snapshot-*` directory plus two nested UAT contexts open at
once: each run removed only its own directory, and the foreign marker and other
active run remained intact. Successful and failing paths verify cleanup of the
owned directory.

The fresh CLI replay returned `status=passed`, all nine gates passed, and the
same bindings and outcomes as the checked-in result after excluding only total
and per-gate duration fields. The targeted verification comprised:

- 22 Issue 008 UAT, fault, and release-artifact tests: passed;
- 2 candidate clean-rebuild and discovery/import tests: passed;
- Ruff on the driver and targeted tests: passed;
- `git diff --check` over A's parent through E: passed.

## Remaining gates

The evidence explicitly leaves real ZCode isolation and discovery, a local
fake-provider canary, macOS real-machine validation, and the second independent
final review pending. The release manifest additionally requires explicit live
execution authorization. No live source, configuration, credential, log,
session, state, process, network, tracker, installation, or activation surface
was accessed or changed during this review.

Any change to A, B, C, E, the annotated tag object or target, the driver, input,
result, schemas, candidate trees, manifests, provenance, archives, shared-core
binding, or reviewed test subjects invalidates this approval and requires a new
independent review.
