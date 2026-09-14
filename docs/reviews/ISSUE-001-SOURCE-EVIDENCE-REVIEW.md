# Issue 001 source evidence review

Date: 2026-09-13.
Independent reviewer: Codex native subagent `/root/identity_review`.
Record transcribed by contributor task `01a09aea-64b5-7fc2-96bd-6951784a5a95`.
Disposition: **COMMENT — suitable to preserve as incomplete evidence only.**

This reviews six new files, not a skill candidate or release. No remaining code,
security or artifact consistency findings were reported after the fixes below.
Issue 001 remains incomplete; issues 002–009 remain gated.

Base commit: `5815af1290aa1438b5b8dce76dcb03ec8865c982`.
Reviewed six-file index tree (before adding this review record): `d15d4e3e78dbc3cb6f4395855b50f078181ff18b`.

## Review and fixes

- Replaced overbroad no-configuration claims with a reviewed source-manifest
  contract, explicit source-root containment and defensive path filters. File
  names cannot prove content is non-secret; input review remains required.
- Added manifest regular-file and no-link/reparse ancestry checks, local-only
  location and size limits.
- Cleared stale observational hashes/metadata when the second pass detects drift.
- Made the tests discoverable by default `unittest discover`.
- Corrected Windows stat/fstat ctime and executable-bit comparisons without
  dropping same-API stability checks.

## Validation

- Windows Python 3.12.13: 21 tests discovered, 19 passed, 2 explicitly skipped
  because symlink creation was unavailable. Real Windows junction rejection
  passed for source and manifest paths.
- Ruff, py_compile, staged diff whitespace check and local document links passed.
- 86 observation records: 84 observed, 2 FileNotFound pending. Nine source
  mismatches match the progress document. No stale hash appears on pending rows.
- `collection_complete=false`; source gate, actual loading and host attribution
  stay pending. The collector hash in the observation equals the implementation.
- No LSP/type checker is installed. macOS/POSIX execution is pending. These gaps
  were not converted into passes, and this review does not approve issue closure.
- The observation JSON was normalized from CRLF to repository-required LF before
  commit; its data is unchanged. The table binds the LF representation.

## Exact reviewed hashes

| File | SHA-256 |
| --- | --- |
| `tools/source_identity.py` | `2a897f329931601d1b24090296487cc47afee9660aec015ff1c37335b22942d9` |
| `tests/test_source_identity.py` | `742dd7f72e6137d98cbebae6bee42ec7f7b9f9407293b2ce6f8df4c4dad82067` |
| `tests/__init__.py` | `080a6d2575423ff71728adef1234fb6b8a59384bb966f7cd6bdfa5afa671eb55` |
| `docs/PLATFORM-DESIGN.md` | `3bb48bfbf2bd75bca4fc74648dcac765b6164ecade9bb0f9b19b6ec3021005f7` |
| `docs/evidence/ISSUE-001-PROGRESS.md` | `1526cdd06539028bf8d47b5ca4dd73384cf0e2be54cb84621b836138600ac3cb` |
| `docs/evidence/issue-001-windows-observation.json` | `65a21061c2fe9b503a66ea1978fccdf56eb7eb8e6599fd12ad125106e87efb69` |

The original source freeze, canonical ZIP, governance, active skills and runtime
state were not modified by this contribution. The parent checkout was left clean;
changes live in the isolated `codex/zcode-001-evidence-review` worktree.
