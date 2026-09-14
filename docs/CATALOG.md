# Skill catalog

This catalog is governed by the [platform and style matrix](SCOPE.md) and [platform registry](../platforms/README.md). The nine original issues cover ZCode only; Codex uses the independent C001–C003 chain in the same repository.

| Artifact | Host scope | Intended role | Discovery | Current status |
| --- | --- | --- | --- | --- |
| `mb-dispatch-any` router | ZCode target pending issue 001 proof | Single ZCode generic entry point that resolves a project-specific payload | ZCode namespace only after an approved platform-specific release/install | Legacy installed router source is tracked evidence; host attribution pending |
| Generic payload | ZCode target pending issue 001 proof | Raw, project-adaptable maintenance payload | Tracked under a non-discoverable source path with `SKILL.template.md` | Legacy ZIP members are tracked evidence and unreleased |
| Installed-payload overrides | ZCode target pending issue 001 proof | Reconstruct the captured installed payload from the generic ZIP baseline | Non-discoverable `hud.py` and `huddata.py` overlays plus a hash-verified manifest recipe | Captured legacy delta only; host attribution pending |
| Native `mb-dispatch` freeze | ZCode target pending issue 001 proof | Source-only reconstruction input for the future ZCode native track | Tracked under a non-discoverable legacy source path; any entry file uses `SKILL.template.md` | Audited frozen source is obtainable; host attribution pending and unremediated |
| Candidate generic tree | ZCode | Future maintained ZCode router and generic payload | Platform-specific release package only after gates pass | Not implemented; blocked by issue 001 |
| Candidate native tree | ZCode | Future maintained ZCode native variant | ZCode-local release only after gates pass | Not implemented; blocked by issue 001 |
| Codex native/generic variants | Codex | C001 inventory, C002 independent review, C003 improvement planning | Platform skeletons only; no source or install namespace yet | Governed separately from issues 001–009; no implementation authorized |
| `cteam` Cursor Agent skill | Cursor | Cost-aware Cursor Task team orchestrator (not mb-dispatch) | Install copy under `~/.cursor/skills/cteam/` or `.cursor/skills/cteam/` from `platforms/cursor/cteam/skill/` | Candidate docs; orthogonal to ZCode/Codex issues |

## Acquisition

Authorized collaborators may clone the private repository and inspect or reconstruct the source-relative legacy inputs documented in [../sources/README.md](../sources/README.md) and [BASELINE.md](BASELINE.md). The tracked material includes generic ZIP members including its payload, two installed router files, installed-payload overrides `hud.py` and `huddata.py`, and a native source-only freeze. The installed package is not duplicated file-for-file: its manifest recipe starts from the ZIP, deletes four absent documents, applies two overrides, adds two router files, and verifies the resulting hashes. This allows future native and generic candidate work on another authorized machine. Raw skill entry files are named `SKILL.template.md` to avoid skill discovery. None of these freezes is a candidate or repaired release. Release consumers must use an immutable tagged archive whose commit, candidate tree hashes, manifest, archive SHA-256, tests, and final review are published together. A manifest embedded inside an archive proves contents, not provenance; verify the external trusted digest and tag binding first.

Each freeze identifies one capture time, not the current live source. The current historical snapshot is internally consistent, but the live sources changed afterward and current-live verification exits non-zero. Issue 001 remains open to evaluate and reconcile that drift.

The historical 56-source set has host attribution `pending`. It cannot be classified as either platform merely because it was found under `.agents` or uses familiar names. Issue 001 must prove ZCode resolution and the platform separation boundary; C001 independently proves Codex attribution. Any shared source requires isolated platform-specific candidates and deployments before modification.

ZCode and Codex versions, packages, installation targets, and acceptance records are independent. Compatibility-verified shared components must be pinned to an explicit version and may not automatically replace the copy used by either platform.

The exact canonical ZIP and byte-preserving originals remain in `.local-only/` and are not installable source. Because this repository is private, tracked legacy evidence may retain non-secret machine paths or vendor constants needed to compare behavior. That allowance does not make it safe or stable: a fresh secret and machine-constant audit, explicit classification, and release review remain mandatory.

The authoritative remote mappings are in [../governance/remote-index.json](../governance/remote-index.json). Use `python tools/gitea_governance.py verify` from the repository root for a read-only check of repository visibility, all-open issue and milestone state, and append-only event chains.

## Versioning

The repository uses Semantic Versioning:

- `MAJOR`: incompatible operator or persisted-state contract change after 1.0.
- `MINOR`: backward-compatible capability addition.
- `PATCH`: backward-compatible correction.
- Pre-release suffixes such as `-dev.0`, `-alpha.1`, `-beta.1`, and `-rc.1` mark artifacts that are not stable.

`VERSION.txt`, the tag, changelog, package manifest, and release metadata must agree. The current `0.1.0-dev.0` identifies the governance baseline and is not a stable skill release.
