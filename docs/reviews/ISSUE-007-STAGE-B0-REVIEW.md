# Issue 007 Stage B0 isolated offline review

- Review date: 2026-09-14
- Independent review disposition: **APPROVE**
- Review scope: deterministic overlay and pinned shared-vendor framework only

## Stage B0 scope

The reviewed framework adds platform-qualified native and generic overlay roots plus one pinned shared-core vendor description. The builder validates overlay inventories, places the same transformed shared-core tree beside each of the three supported entry directories, and binds those bytes and placements through metadata, manifests, and provenance. Stage B0 supplies the framework for later remediation; both variant overlays are intentionally empty.

## Bound inputs and tooling

| Role | File | SHA-256 |
| --- | --- | --- |
| Builder | [build_zcode_candidates.py](../../tools/build_zcode_candidates.py) | `2fdb25119cd6ff920554003145e582549f7f1236876dda37335bd7281f15c29b` |
| Candidate inputs | [candidate-inputs.json](../../platforms/zcode/candidate-inputs.json) | `0156df89240f72ac4c7a7653d73ccc10f324153d8dde29df2730b674bc4c8189` |
| ZCode catalog | [catalog.json](../../platforms/zcode/catalog.json) | `129b057e3afcef43306c7bf00f526a582a87c639cac9b9f7826d5889fffff95b` |
| Shared-core metadata | [shared-core.json](../../platforms/zcode/overlays/0.2.0-dev.0/_shared/shared-core.json) | `dac3307cf135f8e3e6a823888f5d72e6ec7e591b41cac5042f09fdc37842bc1f` |
| Build tests | [test_zcode_candidate_build.py](../../tests/test_zcode_candidate_build.py) | `fbb0327ac3af76e617880506391313f4d2bc02cba329467d6333008e692ce05f` |

## Bound generated evidence

| Variant | Artifact | SHA-256 |
| --- | --- | --- |
| Native | [candidate-manifest.json](../../platforms/zcode/mb-dispatch/candidates/0.2.0-dev.0/candidate-manifest.json) | `0a74a76410e1011de030102d44598d1a3105cffbefaba12dbe0c2e9da04218c1` |
| Native | [provenance.json](../../platforms/zcode/mb-dispatch/candidates/0.2.0-dev.0/provenance.json) | `d88201e3fe32d3ae0e839ce110965694cf2fe8a6f3025b850da4902c659a6a8d` |
| Generic | [candidate-manifest.json](../../platforms/zcode/mb-dispatch-any/candidates/0.2.0-dev.0/candidate-manifest.json) | `27d7797ffb10dd562f968f02ec5168fc3c66d3cf36aad93dfa0d0c30e77e4e64` |
| Generic | [provenance.json](../../platforms/zcode/mb-dispatch-any/candidates/0.2.0-dev.0/provenance.json) | `9c048e3736741d20d3ec38587344e2a6358b71e10d6c06cb12226413461dc43b` |
| Shared vendor | Shared-core tree | `8a45e7b970fbfe945648a759f8602d1e5a4f85b1c9abdb8acc858efe28c17e21` |

The file and shared-tree hashes bind this approval to the exact reviewed Stage B0 bytes. Any bound input, tool, metadata, test, manifest, provenance, or shared-vendor change requires new review evidence and hashes.

## Verification evidence

The implementation evidence records:

- Stage B0 targeted suite: 15 of 15 passed.
- Full repository suite: 166 passed and 5 skipped.
- Ruff check, Ruff format check, and compilation passed.
- A real Windows junction case was exercised and rejected.
- The legacy `_vendor` placement count is zero.
- The native script entry, generic payload script entry, and generic router entry each carry the same shared-core tree `8a45e7b970fbfe945648a759f8602d1e5a4f85b1c9abdb8acc858efe28c17e21` in their entry-directory sibling placement.
- All three entry paths imported the shared package from a working directory outside the repository with an empty `PYTHONPATH`.
- Five required absolute imports were transformed to package-relative imports and bound by the shared-core metadata.
- The metadata placement contract binds the native script, generic payload script, and generic router locations and forbids `sys.path` or `PYTHONPATH` injection.
- Repeated builds and a fresh-root rebuild produced zero file or hash differences.

The independent review issued final **APPROVE** for the overlay/shared-vendor framework. It accepted strict overlay drift and reparse rejection, exact shared metadata validation, identical shared-core vendoring across native and generic candidates, isolated importability, deterministic provenance, and reproducible rebuild behavior.

## Blocking state and pending gates

The native and generic overlay inventories are empty. Both candidates remain `candidate_clean=false` and `deployment_allowed=false`; their unresolved legacy files remain blocking placeholders. Stage B business remediation and Stage C final integration, exact candidate binding, and final review are incomplete.

Actual ZCode loading and discovery, independently verified ZCode-only deployment targets, macOS real-machine behavior, release acceptance, live deployment, and promotion remain `pending`. This Stage B0 review does not close or change the remote issue, milestone, release, or promotion state and does not authorize installation, activation, deployment, or migration.
