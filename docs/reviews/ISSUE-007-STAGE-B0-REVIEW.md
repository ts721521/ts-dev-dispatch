# Issue 007 Stage B0 isolated offline review

- Review date: 2026-09-14
- Independent review disposition: **APPROVE**
- Review scope: deterministic overlay and pinned shared-vendor framework only

## Stage B0 scope

The reviewed framework adds platform-qualified native and generic overlay roots plus one pinned shared-core vendor description. The builder validates overlay inventories, vendors the same transformed shared-core bytes into both candidate styles, and binds those bytes through metadata, manifests, and provenance. Stage B0 supplies the framework for later remediation; both variant overlays are intentionally empty.

## Bound inputs and tooling

| Role | File | SHA-256 |
| --- | --- | --- |
| Builder | [build_zcode_candidates.py](../../tools/build_zcode_candidates.py) | `03a59e669566e75b525b333671e9c4e3fd637e59ab849d358551f49f488840ce` |
| Candidate inputs | [candidate-inputs.json](../../platforms/zcode/candidate-inputs.json) | `0156df89240f72ac4c7a7653d73ccc10f324153d8dde29df2730b674bc4c8189` |
| ZCode catalog | [catalog.json](../../platforms/zcode/catalog.json) | `129b057e3afcef43306c7bf00f526a582a87c639cac9b9f7826d5889fffff95b` |
| Shared-core metadata | [shared-core.json](../../platforms/zcode/overlays/0.2.0-dev.0/_shared/shared-core.json) | `2a705661ddcf876806c6f18d2b51f89f859c73a43e99b645260f9c4fda5006ef` |
| Build tests | [test_zcode_candidate_build.py](../../tests/test_zcode_candidate_build.py) | `7803cd8e5c30b8ed0716a3425be3ce45fe863e08ed18b53149298603d0baca1c` |

## Bound generated evidence

| Variant | Artifact | SHA-256 |
| --- | --- | --- |
| Native | [candidate-manifest.json](../../platforms/zcode/mb-dispatch/candidates/0.2.0-dev.0/candidate-manifest.json) | `ddd6a965eccc148a514cca956c1026e2f41305a5cec312c6466e1c89b13159f5` |
| Native | [provenance.json](../../platforms/zcode/mb-dispatch/candidates/0.2.0-dev.0/provenance.json) | `56339050b4fc76ecc3b78b1c69eae485f48f81385176f87f47d0e27b73177e1d` |
| Generic | [candidate-manifest.json](../../platforms/zcode/mb-dispatch-any/candidates/0.2.0-dev.0/candidate-manifest.json) | `5bda651a6c8e7401a22d81ba72b1febf411927ba4f33bf60e8e8418c95afdf45` |
| Generic | [provenance.json](../../platforms/zcode/mb-dispatch-any/candidates/0.2.0-dev.0/provenance.json) | `127930360a34b18ff5819eeed8189c9d67425f8d90f33302a28ebfa90e0d38a6` |
| Shared vendor | Shared-core tree | `8a45e7b970fbfe945648a759f8602d1e5a4f85b1c9abdb8acc858efe28c17e21` |

The file and shared-tree hashes bind this approval to the exact reviewed Stage B0 bytes. Any bound input, tool, metadata, test, manifest, provenance, or shared-vendor change requires new review evidence and hashes.

## Verification evidence

The implementation evidence records:

- Stage B0 targeted suite: 15 of 15 passed.
- Full repository suite: 166 passed and 5 skipped.
- Ruff check, Ruff format check, and compilation passed.
- A real Windows junction case was exercised and rejected.
- Vendored imports succeeded with an empty `PYTHONPATH` from a working directory outside the repository.
- Five required absolute imports were transformed to package-relative imports and bound by the shared-core metadata.
- Repeated builds and a fresh-root rebuild produced zero file or hash differences.

The independent review issued final **APPROVE** for the overlay/shared-vendor framework. It accepted strict overlay drift and reparse rejection, exact shared metadata validation, identical shared-core vendoring across native and generic candidates, isolated importability, deterministic provenance, and reproducible rebuild behavior.

## Blocking state and pending gates

The native and generic overlay inventories are empty. Both candidates remain `candidate_clean=false` and `deployment_allowed=false`; their unresolved legacy files remain blocking placeholders. Stage B business remediation and Stage C final integration, exact candidate binding, and final review are incomplete.

Actual ZCode loading and discovery, independently verified ZCode-only deployment targets, macOS real-machine behavior, release acceptance, live deployment, and promotion remain `pending`. This Stage B0 review does not close or change the remote issue, milestone, release, or promotion state and does not authorize installation, activation, deployment, or migration.
