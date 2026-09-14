# Windows source observation — 2026-09-13 14:46:25 UTC

Observed intake only; not a candidate, release, or issue acceptance. This
successor preserves the previous import and the immutable historical baseline.

The opening live check detected further changes: native `scripts/appserver.py`;
installed `SKILL.md`, `anyinit.py`, and `pkg/mb-dispatch/scripts/appserver.py`;
distribution `VERSION.txt` and `mb-dispatch/scripts/appserver.py`. Native HEAD
remains `65c5134ef2b9e9abe606f70e484a8e650eee417f`, with seven dirty skill paths.
Installed and distribution source commits remain unknown.

[manifest.json](manifest.json) binds 54 source records: 49 reuse exact archived
blobs, and five new blobs are stored under `files/`. Descriptors are stored as
`SKILL.template.md` to avoid skill discovery. All referenced bytes were verified;
the manifest recipe reconstructs the 30 installed files exactly. All 33 Python
source records compiled in memory without executing them.

Observed ZIP SHA-256:
`13a67e800ccdaa8770e092b51e3e0afb27eedcce713199cda448f6a77ca6a035`.
CRC, path checks, embedded manifest, ZIP/unpacked equivalence, capture integrity,
secret-pattern review and installed reconstruction passed. The audit returned 1
because this ZIP does not match the immutable historical expected digest. It is
not authenticated or approved for release. Machine constants remain legacy
evidence requiring later review.

[live-verification.json](live-verification.json) records nine successful checks
after capture; later edits may invalidate live equivalence. Configuration was
not reread: the manifest points to the earlier configuration observation, which
does not prove a particular session's loaded path. ZCode/Codex shared-path
isolation and actual macOS evidence remain pending. No live source was written.

See the [incremental review](../../../../../docs/reviews/LIVE-DELTA-144625-REVIEW.md).
