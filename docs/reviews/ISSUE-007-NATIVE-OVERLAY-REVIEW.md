# Issue 007 native overlay pre-integration review

- Review date: 2026-09-14
- Independent review disposition: **APPROVE**
- Review scope: isolated native overlay before candidate integration

## Reviewed scope

The reviewed 18-file native overlay preserves the selected native behavior while adapting the candidate scripts to the shared Issue 003–006 core. It is a pre-integration source tree only: the overlay has not yet been registered in candidate inputs, applied by the candidate builder, or bound into final candidate manifests and provenance.

## Bound bytes

| Role | Artifact | SHA-256 |
| --- | --- | --- |
| Native overlay | [18-file overlay tree](../../platforms/zcode/overlays/0.2.0-dev.0/native) | `2e758bcc62e2bc83b805a194fc1366e4034d1c97c97abbf10f5da8291c0c0f6c` |
| Overlay tests | [test_zcode_candidate_native.py](../../tests/test_zcode_candidate_native.py) | `e4101f535d9b742ebc23929325a73999d64b9efe671d87c327f57ba08d81fdcc` |
| HUD implementation | [hud.py](../../platforms/zcode/overlays/0.2.0-dev.0/native/project/.zcode/skills/mb-dispatch/scripts/hud.py) | `d659fd79d5b32bbb9b6078fdc50a50e2190cce92597631994ac80407c3dd1171` |
| App-server implementation | [appserver.py](../../platforms/zcode/overlays/0.2.0-dev.0/native/project/.zcode/skills/mb-dispatch/scripts/appserver.py) | `4bff55f0b804de90bd65d736a6c369a07bfce86e48bf5c7d00e4a69c71514b3c` |
| Quota implementation | [quota_state.py](../../platforms/zcode/overlays/0.2.0-dev.0/native/project/.zcode/skills/mb-dispatch/scripts/quota_state.py) | `06c034d7dd33b63e86efd0779b3d48cb048c84f44db758501281b26eb7800e99` |

The tree and file hashes bind this approval to the exact reviewed pre-integration bytes. Any overlay or test change requires new review evidence and hashes.

The final staged tree differs from the previously approved tree only by removing one redundant trailing LF from `meta_review_template.md` and the three files under `ops/`. Exhaustive four-file reconstruction produced the prior tree hash in exactly one combination; all other overlay bytes and the native test hash are unchanged.

## Verification evidence

The implementation evidence records:

- Native overlay targeted suite: 11 of 11 passed.
- Related offline suites: 87 passed and 1 skipped.
- Ruff check, Ruff format check, and compilation passed.

The independent review issued final **APPROVE** after confirming that all four proof-of-concept groups were closed. The accepted coverage includes native branch/worktree and HUD code-drift behavior; fail-closed HUD process control, position persistence, and read-only HUD data; strong/flash routing, fallback, dry-run, and quota-alias behavior; and app-server state transitions plus actual-evidence validation before writes. Fixed-blocked live entry points, secret and machine-target scanning, and importability without repository `PYTHONPATH` were also verified.

## Pending integration and gates

Candidate-input registration, builder generation, manifest and provenance rebinding, reproducible rebuild, and final Stage B/C integration remain `pending`. This approval does not mark either candidate clean and does not permit deployment.

Actual ZCode loading and discovery, independently verified ZCode-only deployment targets, macOS real-machine behavior, release acceptance, live deployment, and promotion remain `pending`. This review does not close or change the remote issue, milestone, release, or promotion state and does not authorize installation, activation, deployment, or migration.
