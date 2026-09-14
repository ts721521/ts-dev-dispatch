# Issue 007 Stage A isolated offline review

- Review date: 2026-09-14
- Independent review disposition: **APPROVE**
- Review scope: Stage A mechanical baselines and fail-closed candidate skeletons only

## Stage A scope

The reviewed builder reconstructs ZCode-qualified native and generic mechanical baselines from pinned observed inputs, emits deterministic candidate skeletons and provenance, and blocks every unresolved remediation site with an explicit placeholder. Stage A establishes reproducible mechanical evidence and discovery-safe layout; it does not claim a clean candidate or complete the business-remediation and final-integration stages.

## Bound inputs and tooling

| Role | File | SHA-256 |
| --- | --- | --- |
| Line-ending policy | [.gitattributes](../../.gitattributes) | `6ef620e2e8b25e4f884b696169eee8f73b1a932b2cb7192e2eb2cf8354fbf6b7` |
| Builder | [build_zcode_candidates.py](../../tools/build_zcode_candidates.py) | `0a4fe666a4a94082c4dad3387059bd9b80b7b6f2a428a743b6d429839ba231d7` |
| Pinned inputs | [candidate-inputs.json](../../platforms/zcode/candidate-inputs.json) | `6797bd141d2c7feba1dde65bb9945cf8f24d657d075da952caaa5e6a09efb229` |
| ZCode catalog | [catalog.json](../../platforms/zcode/catalog.json) | `1c706b1384533b31859ccda5dbe88dbc24fd23f65a9c9281217d1645a35f99f7` |
| Build tests | [test_zcode_candidate_build.py](../../tests/test_zcode_candidate_build.py) | `d9515cb3df0581942e9bf7ab6b3c648d75c0523b5ccdd060e3e9b41bfaf8d7ed` |
| Discovery tests | [test_zcode_candidate_discovery.py](../../tests/test_zcode_candidate_discovery.py) | `e5773ea58c62224adfec400ecd2a74968eafaa7271b6712923fc4b4bfcbc3ec8` |

## Bound generated evidence

| Variant | Artifact | SHA-256 |
| --- | --- | --- |
| Native | [candidate-manifest.json](../../platforms/zcode/mb-dispatch/candidates/0.2.0-dev.0/candidate-manifest.json) | `a5cbfebbc1069e7536fca70e70bfb6d27668c5769dd16e7cdc2a3cd964f0d682` |
| Native | [provenance.json](../../platforms/zcode/mb-dispatch/candidates/0.2.0-dev.0/provenance.json) | `852b1fc01195d257804dcbf8bc683a0b8593bfacb16f7e808ceb896b2ab71057` |
| Native | [complete generated tree](../../platforms/zcode/mb-dispatch/candidates/0.2.0-dev.0) | `996902ffa8b1f52268c82afb852ed41c1463f8ad244cb0c76cd5deb0efe6519e` |
| Generic | [candidate-manifest.json](../../platforms/zcode/mb-dispatch-any/candidates/0.2.0-dev.0/candidate-manifest.json) | `4b6ecd6174b4bc0dd963998943f57b1805b15dcc5a67637bdfbf128c962569fb` |
| Generic | [provenance.json](../../platforms/zcode/mb-dispatch-any/candidates/0.2.0-dev.0/provenance.json) | `83996dea096d70c5eaf5e08067e451b3750d799abc13c966782ff15ff7e6df74` |
| Generic | [complete generated tree](../../platforms/zcode/mb-dispatch-any/candidates/0.2.0-dev.0) | `9707f56d947e1f0ddf7946a9868b5d02eb6390b5c1ecdd737f8d9b5ed039f787` |

The file hashes and complete-tree hashes bind this approval to the exact reviewed Stage A bytes. Any bound input, tool, test, manifest, provenance record, or generated-tree change requires new review evidence and hashes.

## Verification evidence

The implementation evidence records:

- Stage A targeted suite: 11 of 11 passed.
- Full repository suite, run in bounded segments: 162 passed and 5 skipped.
- Ruff check, Ruff format check, and compilation passed.
- A real Windows junction case was exercised and rejected.
- All 104 candidate files resolve with Git attribute `text` unset and `whitespace=cr-at-eol`.
- Diff checks across every Stage A file reported zero errors; a negative fixture with a real space before carriage return exited 2.
- All 104 governed files had zero byte differences between Git-filtered and no-filter extraction.
- A fresh clone under `core.autocrlf=true` had zero hash mismatches.
- A complete candidate rebuild had zero file or hash mismatches against the bound generated trees.

The independent review issued final **APPROVE** for the mechanical baselines and fail-closed skeletons. Deterministic rebuild, pinned-source drift rejection, provenance and manifest verification, strict path handling, secret and machine-constant gating, and native-versus-generic discovery separation were accepted for Stage A.

## Blocking state and pending gates

Both manifests intentionally record `candidate_clean=false` and `deployment_allowed=false`. The native skeleton contains 18 blocking placeholders and the generic skeleton contains 23. Stage B business remediation and Stage C final integration, exact candidate binding, and final review are incomplete.

Actual ZCode loading and discovery, independently verified ZCode-only deployment targets, macOS real-machine behavior, release acceptance, live deployment, and promotion remain `pending`. This Stage A review does not close or change the remote issue, milestone, release, or promotion state and does not authorize installation, activation, deployment, or migration.
