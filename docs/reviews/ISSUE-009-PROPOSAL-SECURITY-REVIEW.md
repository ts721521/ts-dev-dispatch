# Issue 009 migration proposal security review

## Decision

**APPROVE** the exact bounded subject identified below.

- Reviewer: independent security reviewer
- Review date: `2026-09-14`

This approval covers the offline proposal validator, synthetic migration model,
closed schemas, tests, and checked evidence. It does not authorize live ZCode
access or any release action.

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

## Security findings and adversarial evidence

The final implementation fails closed across the reviewed trust boundaries:

- Promotion, rollback, and bundle schemas are closed and their exact semantics
  keep `execution_allowed=false`, `promotion_allowed=false`,
  `release_acceptance=blocked`, and `authorization_receipt=null`. The one-way
  plan hashes avoid a cycle while binding both Issue 008 evidence blobs, both
  candidate variants, shared core, and all five schemas.
- Git evidence uses canonical blob bytes through two fixed-argument `git show`
  calls plus one fixed-argument `git merge-base --is-ancestor` call, all with
  `shell=False`. The subject binds the LF blob hashes rather than mutable
  working-tree line endings.
- Strict I-JSON and sensitive-data checks reject duplicate keys, floats,
  non-finite values, unsafe integers, surrogates, non-NFC strings, absolute and
  traversal paths, credential fields and content, PEM material, provider token
  forms, AWS access-key forms, cookies, sessions, authorization headers, and
  `Bearer` values.
- Run, result replay, and artifact replay share one request-binding check. The
  check fixes the base and Issue 008 commits, verified ancestry, bundle hash,
  both candidate tree/archive pairs, the release identity derived from shared
  core, and the complete synthetic old-release and pointer record including
  revision and raw hash.
- The rehearsal performs real isolated operations using a private temporary
  root, SQLite, a fake clock, synthetic lease/actor/task/pointer files, a
  nine-category non-empty snapshot, revision-and-raw-hash CAS, cadence and
  threshold checks, rollback restoration, and an append-only context-bound
  event chain. Snapshot manifest records are reread and checked path by path
  for category, size, and hash.
- Adversarial regression probes reject dangerous booleans and empty required
  inventories even after downstream hashes are recomputed; forged commits,
  release identities, old pointers and revisions, and Bearer-bearing packages;
  duplicate or reordered successes; illegal terminal states; sequence/time
  rollback; recomputed false chains; missing, partial, corrupt, linked,
  incompatible, or credential-bearing snapshots; manifest-name collisions;
  insufficient cadence; unauthorized business opening; post-write rollback;
  result/index replacement; output traversal, links, reparse points, external
  command/network fields, and arbitrary output destinations.

## Verification

The independent security review recorded 32 passing target tests. Ruff lint and
format checks, `py_compile`, all five Draft 2020-12 schema and instance checks,
the proposal validator, the artifact replay validator, and whitespace/diff
checks passed. The artifact replay returned `release blocked`, with
`live_calls=0`.

## Security boundary

The review approves only the exact commit, tree, and blobs above. Real ZCode
loading and discovery, platform-specific deployment-root isolation, macOS
real-machine validation, operational cadence and task inventory, live writer
and direct-resume drain proof, old release and rollback materials, and explicit
live execution authorization remain `pending`. Release acceptance and promotion
remain blocked.
