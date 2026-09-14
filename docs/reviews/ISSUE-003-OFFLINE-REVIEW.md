# Issue 003 isolated offline implementation review

- Review date: 2026-09-14
- Independent review disposition: **PASS / APPROVE**
- Review scope: isolated offline implementation only

## Functional scope

The reviewed implementation provides ordinary read-only activation, immutable release binding, locked revision-and-raw-hash pointer compare-and-swap, bounded platform-specific replacement retry, append-only crash journal validation, and recovery classification for isolated ZCode candidate roots. It contains no installer, upgrade, repair, bootstrap, task-registration, state-migration, or live ZCode entry point.

## Bound files

| Role | File | SHA-256 |
| --- | --- | --- |
| Core implementation | [activation.py](../../src/mb_dispatch_core/activation.py) | `cfb2806590b8129be4525ec0590ee39cc149842d6951824f5e0e33a54d3065a1` |
| Windows implementation | [_activation_windows.py](../../src/mb_dispatch_core/_activation_windows.py) | `7051275997c62088012cb61ee0a0bb91e023efdcb7af6f4e0c4958e93326047e` |
| macOS implementation | [_activation_macos.py](../../src/mb_dispatch_core/_activation_macos.py) | `e4bde89c0abb85b998f836ccf35bf55c8fea894e4ed4ee30ed8a0f45baff50f7` |
| Core tests | [test_activation.py](../../tests/test_activation.py) | `29ea40d7dc82e2645e972e6b983cda7d53f95f3d43842c15deb89b2196a7b78b` |
| Windows tests | [test_activation_windows.py](../../tests/test_activation_windows.py) | `74c4dcd7ca684c4b302b8008ee262b506ca538209d9ff3b55c0f08e5f0a6a224` |
| macOS tests | [test_activation_macos.py](../../tests/test_activation_macos.py) | `8878f8c3fa08cdd7323fbeb35cab6825bc70732d8660b125fdf3c295b78ba082` |
| Design | [ISSUE-003-ACTIVATION.md](../design/ISSUE-003-ACTIVATION.md) | `77c95cb49566b5804f89856f8c712f844a6ed4c129140c7a83d2d14fcd808fcd` |

The approval applies only to these exact file bytes. Any change to a bound file requires new review evidence and hashes.

## Verification evidence

The implementation agent recorded:

- Targeted activation suite: 23 passed and one macOS-only test skipped on Windows.
- Full repository suite: 142 passed and 5 skipped.
- Ruff check, Ruff format check, compilation, and diff check passed.

The independent review issued final **PASS / APPROVE** and confirmed that all five review findings were fixed. The final evidence covers Windows junction rejection, a real two-process lock exclusion test, bounded retry with old-pointer preservation, parent-directory ABA detection or prevention, and real child-process termination at all five journal crash checkpoints. It also verifies exact old/new recovery classification, journal-chain integrity, immutable release identity binding, and fail-closed handling of contradictory or unknown state.

## Pending gates

macOS real-machine filesystem, lock, replacement, and crash behavior remains `pending`. Actual ZCode loading and discovery, independently verified ZCode-only deployment targets, live deployment, release acceptance, and promotion also remain `pending`. This review does not close or change the remote issue, milestone, release, or promotion state and does not authorize live activation, deployment, or migration.
