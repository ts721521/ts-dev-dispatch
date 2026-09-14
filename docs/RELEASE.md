# Release and rollback policy

The immutable annotated tag `v0.1.0-dev.0` is a governance and legacy-baseline development reference whose version matches `VERSION.txt`. It has no Gitea release entry, is not stable, and does not represent completion of issues 002 through 008. Never move, overwrite, or reuse the tag; later skill releases must still pass every gate below.

This repository governs both ZCode-hosted and Codex-hosted variants, but each platform has an independent release lifecycle. Existing issues 001–009 and their gates apply only to ZCode. C001–C003 authorize Codex inventory, review, and planning only; they do not authorize a Codex package or release. Native/generic style does not identify the host. Every candidate tree, package, tag, manifest, install target, pointer, state namespace, and discovery result must state `zcode` or `codex` explicitly; reject an ambiguous artifact.

## Promotion states

`development -> alpha -> beta -> release candidate -> stable`

Promotion remains a separately authorized action. Permission to maintain existing issues does not authorize a release, and a passing build does not promote itself. Stable ZCode release requires issues 001 through 008 to meet acceptance, two-agent review, user-visible release evidence, and no unresolved required capability. Issue 001 must first prove actual ZCode loading paths and file identity and establish platform isolation for any shared source. Issue 009 remains a separate, user-approved ZCode live activation proposal.

The authorization to implement and test issues 002–009 in isolated repository candidates permits development evidence only. It does not satisfy actual ZCode loading or discovery or independently verified ZCode-only deployment destinations. Operating-system acceptance follows the release target: Windows evidence gates a Windows-only release, while real macOS evidence remains mandatory before any macOS-targeted release or cross-platform qualification. Evidence for an unrelated operating system is not a promotion gate.

A development candidate may be installed only as an explicitly declared `side-by-side-nondiscoverable-canary` while `activation_allowed=false`. That operation may populate a ZCode-only immutable version store, but it must not write a discoverable skill root, switch the live pointer, register or change tasks, or be described as production deployment. Live activation requires the complete public CLI and side-effect compatibility matrix to pass.

## Required release evidence

Each release binds one repository tag to an exact repository commit, native candidate tree SHA, generic candidate tree SHA, shared-module version, source hashes, test results, final review record, manifest, and archive SHA-256. The package must be rebuilt in a fresh temporary directory from exact inputs and be reproducible.

No release or installation may write a file shared with the other platform. If inventory finds shared paths, platform-specific candidate and deployment isolation is a prerequisite. Unknown loading or sharing facts remain `pending` and block promotion.

Version numbers, packages, installation targets, acceptance results, promotion, and rollback are independent per platform. Cross-platform shared components require compatibility verification and independent acceptance for each platform, with a fixed version and SHA-256 recorded by both platform manifests. They must never auto-update, auto-promote, or overwrite the other platform.

The safety gate rejects absolute or parent-traversal paths, links and reparse points, case collisions, Windows reserved names, alternate data streams, archive bombs, manifest asymmetry, source drift, fuzzy patches, and three-way patch application. It also scans for secrets, private paths, usernames, internal hostnames, and vendor identifiers. An internal manifest does not authenticate the archive; publish a separately trusted digest.

Gate order is mandatory:

1. manifest and source identity
2. schema and writer compatibility
3. required-anchor adaptation
4. compile
5. unit tests
6. self-test
7. package safety and reproducibility
8. discovery behavior
9. fault UAT
10. final review bound to exact hashes

A crash, timeout, non-zero exit, missing result, synthetic `PASS` text, or unavailable required capability is a failure. Required gates cannot be downgraded to warnings.

## Rollback

Before stable promotion, rollback means selecting the previous immutable tag and verified archive. Never overwrite an existing tag or release asset.

Live rollback is governed only by issue 009. It must first block new work and wait for writers to stop, then restore a schema-compatible snapshot, the previous pointer, and the previous tasks. If a trusted down-migration or matching snapshot is unavailable, online rollback is blocked. Credentials are never captured in backup material.

The first business write after `COMMITTED` is the irreversible boundary. RPO 0 applies only while business work has not been opened. RTO must be measured in rehearsal and must not be promised before evidence exists.
