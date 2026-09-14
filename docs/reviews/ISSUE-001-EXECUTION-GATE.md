# Issue 001 execution boundary review

Review date: 2026-09-13. Independent reviewer: `/root/identity_review`.
This is an evidence review, not a writable issue tracker or owner acceptance.
Remote verification found 12 open issues, 7 open milestones, and valid event chains.

The user's current request authorizes implementation work. However, the specific
source attribution and isolation requirements in [SCOPE.md](../SCOPE.md) remain
unsatisfied. The review accepts continued source intake and auxiliary tools;
it does not accept closing 001 or editing 002–009 skill behavior.

## Evidence still required

1. ZCode-generated read-only discovery/resolver evidence tied to the intended
   project or session, separately for native and generic: enabled state, active
   roots and priorities, plugin roots, CLI/session overrides, shadow candidates,
   selected descriptor and invocation entry point. Bind resolved paths, link or
   junction ancestry, and source hashes to that observation.
2. Verified platform-specific candidate and deployment locations. Current
   generic `.agents` sources are also exposed to Codex; the catalogs still have
   no verified isolated installation target. A proposed path alone is not proof
   of what ZCode will load or what Codex cannot see.
3. Owner acceptance of installed-delta disposition proposals and the observed
   archive's role. The changed ZIP is not the immutable authenticated historical
   ZIP. Do not replace the expected digest just to make its audit pass.
4. Actual macOS evidence remains separate and pending. The Windows capture and
   portable synthetic tests cannot claim macOS execution coverage. Codex C001
   remains independent.

The configuration projection proves only that the inspected configuration
locations contained no explicit overrides at that time. It does not prove a
particular resolver result. Reading further unrelated configuration or session
databases would not legitimately fill that gap.

## Work completed within this boundary

The 14:46:25 UTC successor observation preserves five changed source blobs and
49 references, with exact 30-file installed reconstruction. Nine subsequent
live/copy/Git verification checks passed at their recorded observation time.
This supersedes the prior observation's live-equivalence timestamp, not its
immutable evidence. Regression dispositions are in the
[incremental source review](LIVE-DELTA-144625-REVIEW.md).

The new `tools/alignment_plan.py` implements manifest-only three-way comparison
with regression tests. It does not edit skills, merge source, deploy, prove host
attribution, or grant issue acceptance. The remaining gate must be satisfied
before downstream work. No source, configuration, process, issue or milestone
was changed to bypass it.
