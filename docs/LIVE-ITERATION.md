# Fast ZCode iteration with a tracked live baseline

User direction, 2026-09-13: ZCode AI may continue changing live skills frequently.
Before maintenance work, inspect the latest live source and either build on it or
select reviewed improvements. Align the baseline now. Later, prefer discussing
requirements in this maintenance task and deploying reviewed changes to ZCode.

## Practical workflow

1. **Check live first.** Compare current file hashes with `last_import`. This is
   a fast read-only check, not a full test run. Read only necessary skill discovery
   settings; no raw configuration, credentials, logs or sessions enter Git.
2. **Import what changed.** Capture source with before/copy/after hash checks,
   preserve an immutable observation and record one Git intake commit. New live
   code is traceable immediately; being newest does not make it tested.
3. **Develop from a reconciled baseline.** Compare `last_import` (base), Git work
   (ours), and current live source (theirs). If only live changed, import it first.
   If both changed, preserve both and merge into the Git candidate; overlapping
   edits or delete/modify conflicts need an explicit resolution. Never overwrite
   newer live code to make it match an old repository.
4. **Test to the change.** Intake checks file integrity, sensitive-data patterns
   and syntax. Code changes run relevant regression tests. Full package,
   compatibility and Windows/macOS gates belong to release/promotion, not every
   hash check or documentation edit. Existing required release gates remain.
5. **Deploy a reviewed version.** Before a future deployment, compare live hashes
   with the exact expected pre-deployment manifest. If anything changed, stop that
   deployment and reconcile. Preserve a versioned backup, deploy to the approved
   platform target, verify and record `last_deploy` separately from `last_import`.

This supports both ways of working: quick ZCode experiments can be imported;
routine requirements can be implemented and reviewed here. Over time, make Git
the normal development source and ZCode the running environment. Do not use a
shared writable symlink as a shortcut: it would expose running sessions and the
other host to unreviewed edits.

## Current implementation versus future work

Current tools support source capture, hash checks, source audit and immutable
imports. [last-import.json](../sources/observed/zcode/windows/last-import.json)
records the observed Windows baseline. Its per-target `last_managed_deploy` is
null because this workflow has not deployed a release.

Automatic three-way integration, release promotion, compare-and-swap deployment
and rollback adapters are **proposed future work**, not implemented by this
baseline-alignment turn. This document does not authorize executing issue 009.

The current generic source path is also exposed in Codex's skill catalog. It is
an import source, not an acceptable ZCode-only deployment destination. Establish
an independently verified ZCode discovery/install root before deploying. The
native source is inside the ModelBridge product repo: source capture is read-only,
and this repository must not stage or commit changes in that product repo.

Windows and macOS get separate observations and deployment receipts. ZCode and
Codex get separate acceptance and versions. Portable Python logic may be shared
only through pinned, independently accepted versions. No Windows import implies
a macOS test result or a Codex release approval.

## This alignment

The 2026-09-13 14:17:23 UTC capture contains 20 native files, 30 installed files
and 32 distribution files. The original historical baseline is preserved. The
new manifest references 45 unchanged archived files and stores 9 changed files;
54 source records reconstruct all 30 installed files without duplicating the
entire package. See the [import record](../sources/observed/zcode/windows/20260913T141723Z-3e0e90d7/README.md).

The live ZIP is an observed input, not the historical canonical ZIP or a tested
release. The audit's historical expected-digest check remains false by design;
it is not bypassed or relabeled as a pass. CRC, entry safety, embedded manifest,
source capture, secret-pattern classification and reconstruction checks passed.

Read-only revalidation against the live inputs passed after capture. The result
binds that observation time; live edits after it will become the next intake.
This aligns source history without changing any installed source or running task.
