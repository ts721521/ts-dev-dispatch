# Issue 008 offline UAT independent review

## Decision

**APPROVE** for the bounded Issue 008 offline UAT implementation at subject commit `43e9a42dfe0099053a571bb661f27db4a37c09ab`.

- Reviewer lane: `/root/issue008_review`
- Review date: `2026-09-14`
- Subject parent and candidate source commit: `82c477adf5203e8ba595107ac0d29be9ff8adadb`
- Review scope: repository-local ZCode offline UAT only

This approval does not authorize release, promotion, installation, activation, canary execution, or live ZCode access. The reviewed result keeps `release_acceptance=blocked` and `deployment_allowed=false`.

## Exact bindings

| Artifact | SHA-256 |
| --- | --- |
| `tools/run_zcode_offline_uat.py` | `7f1cd19bda93e5a79639a1fb6654d67b6864fbd1fdc74c9364f90d0b4f59e008` |
| `docs/evidence/issue-008/input-82c477a.json` | `b46419ad92b6c589841d0d82574caa0285db990b7f6f541b5840cf0642ea4c8c` |
| `docs/evidence/issue-008/result-82c477a.json` | `80016c1665a9ae0c78db2e1270673d6ba286fbe6aaed2250dd34e38b37e0b3a3` |
| Shared-core tree | `8a45e7b970fbfe945648a759f8602d1e5a4f85b1c9abdb8acc858efe28c17e21` |

| Variant | Candidate tree | Manifest | Provenance | Deterministic archive |
| --- | --- | --- | --- | --- |
| Native | `52e32a7a078f2b7d0c7f5e953ac7b1de4563b545754dbaad99b373dbf3cb488e` | `6376fe27cc7b33d5d0309efc82d81ca897d48713fefbe22bb84b8545f5b6d6ed` | `271230f3c75553d16bf439f124173779ba05ecd94d14a063111f027d8ac9bcbb` | `de870c84c1b18003cd60fd6e449aa3380a924983f62b077586b1524f06d8ee95` |
| Generic/router | `546056e27b91e5c6658db0c729563015c8a84693b838ab4320a67c733f3cb3dd` | `ef06487c82d225559bef2d2102bd121734ba753eec607f0455ad1c82d770307c` | `4db7475604cc5a249d4ae501509114300488e8a3d3433bf4ce7851f182168ae4` | `de871b4964ddc4701873489b31983cf052fc685250db5ae1ce9856f7ab5f1045` |

The subject commit has parent `82c477adf5203e8ba595107ac0d29be9ff8adadb`. The input records that same value as `candidate_source_commit`, while the runner and final review bind the Issue 008 implementation independently.

## Reviewed behavior

The reviewer approved the following behavior against the exact artifacts above:

- Strict I-JSON parsing and closed contracts reject duplicate keys, NaN and Infinity, unsafe integers, surrogate values and dictionary keys, unknown fields, invalid manifests, and forged worker results.
- Manifest validation binds the candidate source commit, both candidate trees, manifests, provenance records, deterministic archives, shared-core tree, all eight shared-core modules, and writer compatibility evidence.
- After manifest validation, the runner creates a random private snapshot containing only both candidates and their manifest and provenance files. Source bindings are checked before and after copying, snapshot bindings are checked before execution, and workers check the snapshot before and after candidate calls.
- All executable gates use snapshot bytes. A shared-worktree swap and restore cannot substitute executed bytes, and snapshot mutation fails closed. Temporary snapshots are removed on success and failure.
- The nine gates run in the fixed order: manifest, schema compatibility, adapt behavior, compile, unit, selftest, package safety and reproducibility, discovery, and fault UAT.
- Unit and selftest gates call real final-candidate interfaces, including routing, structured actual-provider metadata, state persistence, app-server status, HUD selftest, mode normalization, and the router's exact blocked mutation contract.
- Fault UAT exercises seven real candidate failure domains: pointer replacement, lock contention, transactional writer crash, corrupt legacy import, provider 429 failover, malicious package path, and discovery collision.
- Fixed worker execution uses `python -I -B`; direct probes also disable bytecode writing. Candidate trees remain free of `__pycache__` without cleanup-based masking.
- The runner performs no live ZCode reads, network access, deployment, activation, process control, or remote issue mutation.

## Verification evidence

The approved verification run recorded:

- 19 Issue 008 tests passed.
- The checked-in evidence replay completed all nine gates and printed `zcode offline uat passed (release blocked)`.
- Both input and result instances validated against their Draft 2020-12 schemas.
- Ruff format and lint, Python compilation, and `git diff --check` passed.
- Candidate `__pycache__` count was zero after target tests, direct real-driver execution, evidence replay, and fresh-checkout candidate rebuild verification.
- Private snapshot residue count was zero.
- The subject checkout was clean before this review document was created.

The remaining real ZCode isolation and discovery, local fake-provider canary, macOS validation, and release decision stay pending. Any change to the subject implementation, driver hash, evidence, schemas, candidate bindings, or source commit invalidates this approval and requires another independent review.
