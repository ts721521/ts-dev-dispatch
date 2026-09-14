# Windows live-source import — 2026-09-13 14:17:23 UTC

State: **observed live baseline**, not a skill candidate, tested release or
issue-completion record. The user authorized this source alignment and relevant
read-only configuration inspection in task `01a09aea-64b5-7fc2-96bd-6951784a5a95`.

## Source identity and scope

- Native source: product-local skill, 20 files; recorded HEAD
  `65c5134ef2b9e9abe606f70e484a8e650eee417f`, six dirty paths, no untracked skill files.
- Installed router and payload: 30 files; Git provenance unknown.
- Distribution ZIP and unpacked directory: 32 regular entries, exact agreement;
  Git provenance unknown. Observed ZIP SHA-256:
  `08c82eea0feb88fb50e9ebed8b0d976e157cb656486f52b50055f6a31a5bce8d`.
- Historical ZIP `04149da7...` and historical `sources/legacy` are unchanged.
- The configuration projection found no explicit skill/plugin overrides in the
  inspected user configuration and no project configuration at either documented
  path. Together with bundled ZCode discovery documentation, this supports
  default-discovery association. It does not prove a specific session invocation,
  absence of CLI overrides, or exclusive ownership by ZCode.
- The global source is also exposed to Codex. It must not be overwritten by a
  ZCode deployment. macOS is not observed by this Windows capture.

## Representation

[manifest.json](manifest.json) contains 54 original-path records. Each points to
an immutable source file within this repository and binds SHA-256 and byte size.
45 unchanged records reuse historical source blobs; 9 changed files are under
`files/`. That directory preserves original bytes with `.gitattributes -text`.
No discoverable `SKILL.md` is added: unchanged descriptors reference historical
`SKILL.template.md` files.

To rebuild the observed installed tree in memory, load and hash every referenced
source; copy `generic-zip/` members beneath `pkg/`; remove the four distribution
documents listed in `installed_rebuild.remove_paths`; apply any listed overrides;
add the two `installed-router/` files. Compare the result with installed entries
in [hash-map.tsv](hash-map.tsv). This import has no payload overrides: the new ZIP
already includes the observed installed HUD files. Old override evidence remains
in the historical archive.

## Historical changes

Relative to the initial capture, native changed `hud.py` and `quota_state.py`.
Installed changed `anyinit.py`, `adapt.py`, `hud.py`, `quota_state.py` and `spawn.py`.
The unpacked distribution changed its version file plus `adapt.py`, `hud.py`,
`quota_state.py` and `spawn.py`. No files were added or removed in these live trees.
These are distinct views, not twelve distinct functional changes.

The old review's two HUD `port` proposals must now be reconciled against this
newer ZIP rather than blindly applied again. Intake preserves the latest bytes;
behavioral acceptance is recorded separately after review and relevant tests.

## Validation limits

All before/copy/after hashes and the subsequent full live recheck passed. CRC,
archive paths, embedded manifest, source integrity, known secret-pattern
classification and installed reconstruction passed. The source audit returned 2
because its immutable historical expected ZIP digest differs from this new
observation; it did not report this as historical identity or release authenticity.
Machine-specific constants remain in this private evidence and require later
release adaptation. Raw configuration and exact original ZIP bytes stay local-only.

The capture is repeatable evidence, not protection against future ZCode AI edits.
See the [iteration workflow](../../../../../docs/LIVE-ITERATION.md).
