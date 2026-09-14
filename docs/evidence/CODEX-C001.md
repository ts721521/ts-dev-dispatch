# C001 Codex skill loading and source-attribution observation

Observation time: `2026-09-14T01:52:12.062852+00:00`

Machine-readable evidence: [CODEX-C001-OBSERVATION.json](CODEX-C001-OBSERVATION.json)

Reviewed collection input: [CODEX-C001-SPEC.json](CODEX-C001-SPEC.json)

Evidence SHA-256: `944ff3ffb58eb022bfad6535e4afdaedc11dbe1f876d69e351f23df14377a1a9`

## Scope and method

This observation is limited to the two `mb-dispatch` entries advertised by the
Codex runtime for the current task and one explicitly named native comparison
source. The runtime catalog supplied the entry paths; filesystem names were not
used to infer Codex ownership. `tools/codex_source_inventory.py` then inspected
only those explicit source roots, rejected links and reparse points, excluded
sensitive/runtime directory names, and performed two complete source-hash passes.

No configuration, credential store, log, session database, task, process, or
runtime state was read. No skill, router, bootstrap, installer, or task command
was executed. The installed skill files and comparison source were not changed.

The spec preserves the exact explicit paths and catalog-membership observation
needed to re-run the filesystem check. Its `runtime_catalog_advertised` values
are observations from the named Codex task's runtime-provided catalog; the tool
does not independently discover or reconstruct that runtime catalog. Reverify
the saved point-in-time evidence without changing it:

```powershell
python tools/codex_source_inventory.py `
  --spec docs/evidence/CODEX-C001-SPEC.json `
  --verify docs/evidence/CODEX-C001-OBSERVATION.json
```

Exit 0 proves that the current explicit roots still match the saved evidence.
Any source or topology drift returns non-zero; it does not update the snapshot.

## Codex runtime entries

| Catalog name and call entry | Distribution style | Resolved entry | Entry SHA-256 | Source tree |
| --- | --- | --- | --- | --- |
| `mb-dispatch-any` / `$mb-dispatch-any` | generic router | `C:\Users\admin\.agents\skills\mb-dispatch-any\SKILL.md` | `b87cfcac6e13dd5bd5111ecd64ce8401d7d9c2abe3d2dd797157247b6480bc7c` | 30 files; `38bdfc937c5828878c267971d861e3c61904cac08c3d6805208cdcab42a9ccaa` |
| `mb-dispatch` / `$mb-dispatch` | generic payload | `C:\Users\admin\.agents\skills\mb-dispatch-any\pkg\mb-dispatch\SKILL.md` | `cecf94477cde3108f802c36f72b78916ed2716a4fb0eba708eaefada18fb3dfe` | 20 files; `f83a7a154c98e8e4dc7eb48556003a305f0a3b2d1dab5331387380ae234d5d87` |

Both resolved roots are ordinary directories. No root or traversed source
directory is a symlink, junction, or other reparse point. The `mb-dispatch`
payload root is physically contained by the `mb-dispatch-any` root, so these two
Codex catalog entries share one generic installation tree. The tree digest is
SHA-256 over sorted records encoded as `relative-path NUL file-sha256 NUL size LF`.

The current C001 turn loaded the `mb-dispatch` instructions from its advertised
entry to follow the applicable workflow. The mutating router activation path was
not invoked. Catalog presence and entry descriptors establish the call entries;
they do not prove the behavior of an unexecuted initializer.

## Native comparison and platform boundary

The explicitly named comparison source
`C:\Github\s3d-e3d-modelbridge\.agents\skills\mb-dispatch` is an ordinary,
separate directory with 20 source files. Its `SKILL.md` SHA-256 is
`7da17a053fd8b8b2a9c5a98ea838137f621d6db550ce4267f3bfdc2607cdb8f0` and its tree
SHA-256 is `605dc34320611f0fd84f8b89c98bd77ccc8d122fe46f7b87c4e58d07e7a7d1d9`.

That root is not contained by, does not contain, and is not linked to either
Codex catalog root. It was not advertised as a Codex runtime entry in this
observation. Therefore:

- the observed Codex entries share files with each other through the generic
  router/payload containment described above;
- no physical file or directory sharing with the native comparison root was
  observed;
- the comparison root's ZCode loading and host ownership remain `pending`,
  because C001 did not inspect ZCode loading evidence;
- a Codex-hosted native variant was not observed and remains `pending`; absence
  from one task's catalog is not proof that no other Codex scope can load it.

The historical 56-source freeze was not copied or treated as a Codex release.

## C001 disposition and isolation prerequisites

C001 has complete point-in-time evidence for the two Codex runtime catalog
entries, their invocation names, resolved paths, source hashes, and their shared
generic-tree relationship. Unknown cross-task discovery and native attribution
remain explicitly pending and block source modification or installation into
those locations.

Before any Codex implementation, installation, or release:

1. create platform-specific candidate and installation roots outside every
   observed live source root;
2. bind native and generic candidates to independent versions, package hashes,
   acceptance records, and rollback targets;
3. rerun the read-only inventory and fail on path, topology, or source drift;
4. require a separate authorization before changing live files or invoking an
   initializer;
5. if a component is proposed for ZCode reuse, require a fixed shared version and
   SHA-256 plus independent compatibility and acceptance evidence for both hosts.

C002 must independently review the JSON evidence at its exact digest, the C001
commit, and the observation time. C001 evidence alone does not establish a C002
finding or authorize C003 implementation.
