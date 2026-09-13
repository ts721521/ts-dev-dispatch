# Issue 008 offline UAT final independent review

## Decision

**APPROVE** the bounded Issue 008 offline UAT implementation at subject commit `43e9a42dfe0099053a571bb661f27db4a37c09ab`, tree `7b027bb2069733090c54780ba363ab6c992402b6`.

- Reviewer: second independent final reviewer
- Review date: `2026-09-14`
- Candidate source and subject parent: `82c477adf5203e8ba595107ac0d29be9ff8adadb`
- Scope: repository-local ZCode offline UAT

The reviewer used an independent random fresh checkout of the exact subject commit. This approval does not authorize release, promotion, deployment, installation, activation, canary execution, or live ZCode access. The reviewed evidence fixes `release_acceptance=blocked` and `deployment_allowed=false`.

## Subject artifact bindings

The schema digests below are SHA-256 digests of the exact Git blobs in the subject commit.

| Artifact | SHA-256 |
| --- | --- |
| `tools/run_zcode_offline_uat.py` | `7f1cd19bda93e5a79639a1fb6654d67b6864fbd1fdc74c9364f90d0b4f59e008` |
| `docs/evidence/issue-008/input-82c477a.json` | `b46419ad92b6c589841d0d82574caa0285db990b7f6f541b5840cf0642ea4c8c` |
| `docs/evidence/issue-008/result-82c477a.json` | `80016c1665a9ae0c78db2e1270673d6ba286fbe6aaed2250dd34e38b37e0b3a3` |
| `schemas/zcode-offline-uat-input-v1.json` | `32f30e3c43af5671e09632558242b2f508eb39c0aea287f11cff9be0ef2f5be5` |
| `schemas/zcode-offline-uat-result-v1.json` | `af855c756e059254dbe32fc99004b8a465787c3f84dee4c2d6943a4c0a21020d` |
| Shared-core tree | `8a45e7b970fbfe945648a759f8602d1e5a4f85b1c9abdb8acc858efe28c17e21` |

| Variant | Candidate tree | Manifest | Provenance | Deterministic archive |
| --- | --- | --- | --- | --- |
| Native | `52e32a7a078f2b7d0c7f5e953ac7b1de4563b545754dbaad99b373dbf3cb488e` | `6376fe27cc7b33d5d0309efc82d81ca897d48713fefbe22bb84b8545f5b6d6ed` | `271230f3c75553d16bf439f124173779ba05ecd94d14a063111f027d8ac9bcbb` | `de870c84c1b18003cd60fd6e449aa3380a924983f62b077586b1524f06d8ee95` |
| Generic/router | `546056e27b91e5c6658db0c729563015c8a84693b838ab4320a67c733f3cb3dd` | `ef06487c82d225559bef2d2102bd121734ba753eec607f0455ad1c82d770307c` | `4db7475604cc5a249d4ae501509114300488e8a3d3433bf4ce7851f182168ae4` | `de871b4964ddc4701873489b31983cf052fc685250db5ae1ce9856f7ab5f1045` |

## Final verification evidence

The second independent final reviewer recorded the following results from the fresh checkout:

- The Issue 008 suite passed all 19 tests in 49.281 seconds.
- The real CLI evidence replay completed all nine ordered gates and returned `zcode offline uat passed (release blocked)`.
- Strict I-JSON probes rejected duplicate keys, NaN and Infinity, unsafe integers, surrogate values and dictionary keys, unknown fields, malformed manifests, and forged or incomplete worker results.
- The seven real candidate fault domains passed: pointer replacement failure, lock contention, transactional writer crash, corrupt legacy import, structured provider 429 failover, malicious package path, and discovery collision.
- Source bytes were copied into a random private snapshot only after pre-copy validation. The source was checked again after copying, the snapshot was checked before use, and each worker checked snapshot bindings before and after candidate execution. Shared-worktree swap-and-restore and snapshot-tamper probes failed closed.
- Compile, unit, selftest, packaging, discovery, and fault execution used only the private snapshot. The safety boundary performed no live ZCode read, network access, deployment, activation, process control, or remote write.
- Fixed workers ran with `python -I -B`, and direct probes disabled bytecode writing. Candidate cache count remained zero without cleanup-based masking.
- Snapshot residue count was zero after both successful and failing paths.
- Both JSON schemas and their evidence instances validated. Ruff formatting and lint, `py_compile`, and repository status checks passed.
- The independent fresh checkout remained clean after verification.

## Acceptance boundary

This review approves only the exact subject commit and tree bound above. Real ZCode isolation and discovery, local fake-provider canary, macOS validation, deployment, and release acceptance remain pending. Any change to the subject commit, tree, driver, input, result, schemas, candidates, manifests, provenance, archives, or shared-core binding invalidates this approval and requires another independent final review.
