# Skill catalog

| Artifact | Intended role | Discovery | Current status |
| --- | --- | --- | --- |
| `mb-dispatch-any` router | Single global entry point that resolves a project-specific payload | Globally discoverable only after an approved release/install | Legacy installed router source is tracked evidence; candidate not implemented |
| Generic payload | Raw, project-adaptable maintenance payload | Tracked under a non-discoverable source path with `SKILL.template.md` | Legacy ZIP members are tracked evidence and unreleased |
| Installed-payload overrides | Reconstruct the captured installed payload from the generic ZIP baseline | Non-discoverable `hud.py` and `huddata.py` overlays plus a hash-verified manifest recipe | Captured legacy delta only; not a candidate |
| Native `mb-dispatch` freeze | Source-only reconstruction input for the future native track | Tracked under a non-discoverable legacy source path; any entry file uses `SKILL.template.md` | Audited frozen source is obtainable from the private repository; it is not a candidate and remains unremediated |
| Candidate generic tree | Future maintained router and generic payload | Release package only after gates pass | Not implemented |
| Candidate native tree | Future maintained native variant | Project-local release after gates pass | Not implemented |

## Acquisition

Authorized collaborators may clone the private repository and inspect or reconstruct the source-relative legacy inputs documented in [../sources/README.md](../sources/README.md) and [BASELINE.md](BASELINE.md). The tracked material includes generic ZIP members including its payload, two installed router files, installed-payload overrides `hud.py` and `huddata.py`, and a native source-only freeze. The installed package is not duplicated file-for-file: its manifest recipe starts from the ZIP, deletes four absent documents, applies two overrides, adds two router files, and verifies the resulting hashes. This allows future native and generic candidate work on another authorized machine. Raw skill entry files are named `SKILL.template.md` to avoid skill discovery. None of these freezes is a candidate or repaired release. Release consumers must use an immutable tagged archive whose commit, candidate tree hashes, manifest, archive SHA-256, tests, and final review are published together. A manifest embedded inside an archive proves contents, not provenance; verify the external trusted digest and tag binding first.

Each freeze identifies one capture time, not the current live source. The current historical snapshot is internally consistent, but the live sources changed afterward and current-live verification exits non-zero. Issue 001 remains open to evaluate and reconcile that drift.

The exact canonical ZIP and byte-preserving originals remain in `.local-only/` and are not installable source. Because this repository is private, tracked legacy evidence may retain non-secret machine paths or vendor constants needed to compare behavior. That allowance does not make it safe or stable: a fresh secret and machine-constant audit, explicit classification, and release review remain mandatory.

The authoritative remote mappings are in [../governance/remote-index.json](../governance/remote-index.json). Use `python tools/gitea_governance.py verify` from the repository root for a read-only check of repository visibility, all-open issue and milestone state, and append-only event chains.

## Versioning

The repository uses Semantic Versioning:

- `MAJOR`: incompatible operator or persisted-state contract change after 1.0.
- `MINOR`: backward-compatible capability addition.
- `PATCH`: backward-compatible correction.
- Pre-release suffixes such as `-dev.0`, `-alpha.1`, `-beta.1`, and `-rc.1` mark artifacts that are not stable.

`VERSION.txt`, the tag, changelog, package manifest, and release metadata must agree. The current `0.1.0-dev.0` identifies the governance baseline and is not a stable skill release.
