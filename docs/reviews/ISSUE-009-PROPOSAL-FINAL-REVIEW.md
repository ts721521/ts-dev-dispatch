# Issue 009 migration proposal final independent review

## Decision

**APPROVE** the exact bounded subject identified below.

- Reviewer: second independent final reviewer
- Review date: `2026-09-14`

The final reviewer accepted the proposal after the security review and the
successive blocking findings were repaired and covered by adversarial
regressions. This decision approves repository-local Issue 009 evidence only.

## Subject binding

- Subject commit: `db6a38ba793205752d4f620c01519328754469d2`
- Subject tree: `ed2fbdbc056c5bed39c3a8f642393728d2a01c11`
- Subject parent: `6fadebbb4902fde943a5c68e2cc124f5bc4c4aaf`
- Platform and scope: repository-local ZCode Issue 009 migration proposal and synthetic rehearsal

The SHA-256 values below are calculated from the exact Git blob bytes at the
subject commit. The promotion schema path is
`schemas/zcode-promotion-plan-v1.json`; this corrects the `zrektcode` typo in
the second review transcript.

| Artifact | SHA-256 |
| --- | --- |
| `platforms/zcode/migration/issue-009/promotion-plan.json` | `68e6300dc92915d160d83a038018bde835b55a0cf3122ffe34a692f81df56672` |
| `platforms/zcode/migration/issue-009/rollback-plan.json` | `e03edf2a70b0663453005839cdddf1799612779b55c77ba11df4ddad5145dde0` |
| `platforms/zcode/migration/issue-009/proposal-bundle.json` | `6773c0155ed83e438cf23c0fde9b0ed9761c5d0efac052a7be7a095919be68d9` |
| `schemas/zcode-promotion-plan-v1.json` | `8ae89d5280dbd7ffe73f009ed5a8b851f76eaefaa71f4e915f81bc553d545fa8` |
| `schemas/zcode-rollback-plan-v1.json` | `b75ab47960fdddef91c33b9d87e8d57f8bbcf79bad430b15fe4116eeabde9760` |
| `schemas/zcode-migration-proposal-bundle-v1.json` | `ca07c64fcbcc0317144ae1ccd9b187a34f5516219eebfc5926af106899b16656` |
| `schemas/zcode-migration-rehearsal-input-v1.json` | `553052f9f9d1c75b5000bd90a8a7a569befd8e62d1ec980cdef08f393dc37fd5` |
| `schemas/zcode-migration-rehearsal-result-v1.json` | `29604a20b101e142746e8329d55b928671394d2e3824bbf5c4ad14344f553d0f` |
| `tools/validate_zcode_migration_proposal.py` | `0c64a7b304517c64bc142608d56eaabe547dd3471104f3a5e112f8784f7b5476` |
| `tools/rehearse_zcode_migration.py` | `a7ccba5c33c3ec0f52030ee7777c3a73e0833c2b065629ce71dd35c3f9c8bfd2` |
| `docs/design/ISSUE-009-MIGRATION-PROPOSAL.md` | `c2b4986d95faf6dbba5e2a4956694e35e0a6528ad7595f886f792b2ca88835c9` |
| `tests/test_zcode_migration_proposal.py` | `a81591b410cdb76696eb8800ac27c8bc29d7fa6a7c30732ed8259ff604e2ff43` |
| `tests/test_zcode_migration_rehearsal.py` | `ec3a64c0edef50ce5a400d533c9736292b2c87f91a7d87f55f3b1d6b75676ecd` |
| `tests/test_zcode_migration_rehearsal_faults.py` | `86b5e01cc0baea841ac7557f60b57e632f56153a677dee159054482cac3c83be` |
| `docs/evidence/issue-009/rehearsal-input.json` | `cc44d5418468cc4b6b9f0eea862ba7011a856e890de473fef354f681dba0e3fb` |
| `docs/evidence/issue-009/rehearsal-result.json` | `a435e2112a25fde966950a2507ba42c6f37e18e207996f0de22b304c76c50cb8` |
| `docs/evidence/issue-009/rehearsal-artifacts.json` | `4729d60e3d20e2e05954d67c51aa3f729487834929811ee148295d80686d8c54` |

## Final review evidence

The exact subject satisfies the Issue 009 offline acceptance criteria:

- The promotion plan references only the rollback policy identity; the rollback
  plan binds the promotion blob; and the bundle binds both without a hash cycle.
- The forward state sequence is `PREPARED -> DRAINING -> SNAPSHOTTED ->
  SWITCHED -> CANARY -> COMMITTED`. Failures terminate only in `ROLLED_BACK` or
  `ROLLBACK_BLOCKED`. Business-open rejection is a decision event after
  `COMMITTED`; rollback remains available before the first business write and
  is blocked after that write.
- The 20 scenarios execute from fixture overrides against the synthetic SQLite,
  lease, actor, task, pointer, snapshot, cadence, and rollback model. Success
  reports no fault; all 19 fault scenarios detect their injected condition.
- The evidence chain binds run, bundle, site, lease, input, result, runner,
  validator, base commit, review commit, subject commit, and the fixed complete
  artifact inventory. Exact replay rejects deletion, replacement, mutation,
  reordering, false PASS results, and recomputed forged packages.
- The final corrective pass unified request bindings across run/result/artifact
  validation, fixed old/new release and pointer identities, conservatively
  rejected Bearer values, reserved manifest/control paths, and verified every
  reread manifest mapping against snapshot bytes.

The target suite passed all 32 tests. Ruff lint and formatting, `py_compile`,
the five schemas and their instances, proposal validation, artifact replay,
UTF-8 decoding, and whitespace checks passed. No live adapter, network,
process-control, scheduler, patrol, bootstrap, deployment, or ZCode operation
ran.

## Acceptance boundary

This approval is invalidated by any change to the subject commit, tree, any of
the 17 bound blobs, the Issue 008 bindings, candidates, shared core, schemas,
runner, validator, evidence, or tests. It grants no authority to install,
deploy, promote, activate, drain a live writer, alter a task, access live ZCode
state, or perform a business-open action. All recorded live requirements remain
`pending`; `release_acceptance=blocked`, `promotion_allowed=false`, and
`execution_allowed=false` remain mandatory.
