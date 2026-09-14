# C002 independent read-only review of Codex C001

## Binding and independence

- C001 commit: `1e8c57f302048f6dd2627c440742a1942326874b`
- C001 branch observed: `origin/codex/codex-finish`
- Observation time: `2026-09-14T01:52:12.062852+00:00`
- Evidence digest: `944ff3ffb58eb022bfad6535e4afdaedc11dbe1f876d69e351f23df14377a1a9`
- Evidence file: [CODEX-C001-OBSERVATION.json](../evidence/CODEX-C001-OBSERVATION.json)
- Reviewed spec: [CODEX-C001-SPEC.json](../evidence/CODEX-C001-SPEC.json)

The C002 reviewer did not participate in C001 collection or implementation. This
review used the exact commit and digest above. It read only the three explicit
source roots in the C001 spec and did not access configuration, credentials,
logs, session databases, tasks, processes, or runtime state. It did not execute a
skill, router, initializer, installer, repair, upgrade, or activation path and did
not modify any live source or remote tracker state.

## Disposition

**C002 review result: PASS, with Codex implementation and live-action gates still
blocked.** C001 is reproducible and internally consistent for its narrow,
point-in-time claim: the named Codex runtime catalog advertised two entries in one
generic router/payload tree, while the named native comparison root was separate
and was not advertised. C001 does not establish a Codex native installation,
cross-task discovery, live-action safety, filesystem ACL safety, or ZCode
attribution. Those facts remain pending and must not be filled by inference.

## Findings

### C002-F1 — High — advertised Codex entries carry an explicit ZCode host contract

The fresh hash verification matched C001, so the reviewed live descriptors are
the files bound by the observation. The advertised generic router descriptor
names `mb-dispatch-any` but says it is a user-level skill for ZCode projects and
directs activation through `anyinit.py ensure`. The advertised payload descriptor
names `mb-dispatch` and includes ZCode-oriented activation/HUD behavior. The
initializer docstring also states that it is installed for ZCode and reads ZCode
provider configuration when deriving a site.

This is Codex evidence: the inconsistency is between the Codex runtime-provided
catalog membership recorded by C001 and the content of those exact advertised
files. It is not inherited from a ZCode ticket. Invoking the router in Codex could
enter a host-specific mutating path, so no Codex activation or installation may
be approved until C003 specifies a platform-correct, isolated contract and a later
authorized implementation proves it.

Evidence: C001 roots `codex-generic-router` and `codex-generic-payload`; router
`SKILL.md` lines 2–3 and 15–19; payload `SKILL.md` lines 2–3 and 25; `anyinit.py`
lines 2–27 and 104–115 at the bound source hashes.

### C002-F2 — High — the unexecuted router path performs broad writes without a release pin

Static review shows `ensure` removes and recopies generated skill and machine-op
trees, writes site and manifest data, adapts scripts, changes task names, and calls
Gitea label and documentation scaffold steps. The source tree has no accepted
Codex version or release: [the Codex catalog](../../platforms/codex/catalog.json)
records `version: null`, `published_release: null`, and no installation target.
The generated tree is explicitly replaced on each `ensure`; the operation is not
bound to an accepted Codex package digest in the reviewed behavior.

C001 correctly did not execute this path and did not call it safe. C002 likewise
did not execute it. Dynamic write targets, permissions, rollback behavior, and
failure behavior therefore remain unverified. Activation, initialization, and
upgrade stay blocked.

Evidence: `anyinit.py` lines 227–367, especially the remove/copy/adapt/write and
bootstrap calls; router `SKILL.md` lines 15–19 and 42; Codex catalog release fields.

### C002-F3 — Medium — both Codex catalog entries share one physical generic tree

C001 proves that the `mb-dispatch` payload root is contained inside the
`mb-dispatch-any` router root. The two call names therefore do not provide file,
upgrade, or rollback isolation. Replacing the router tree can replace the payload
entry as part of the same operation. Any later package plan must model this
containment explicitly, provide an immutable version and package digest, and avoid
claiming independent deployment merely because two catalog entries exist.

Evidence: C001 `relationships[0] == "contains"`; router tree digest
`38bdfc937c5828878c267971d861e3c61904cac08c3d6805208cdcab42a9ccaa`;
payload tree digest
`f83a7a154c98e8e4dc7eb48556003a305f0a3b2d1dab5331387380ae234d5d87`.

### C002-F4 — Low — link rejection test was unavailable on this Windows account

The collector checks every explicit path component and traversed directory with
`lstat`, rejects links/reparse points, uses `followlinks=False`, opens regular
files read-only, and compares file identity/size/time before, during, and after
each read. The actual three-root verification completed and recorded ordinary
roots. The synthetic symlink negative test was skipped because this Windows
account could not create the test symlink. The implementation was inspected, but
that negative path did not receive a fresh dynamic test in C002.

This does not invalidate the observed ordinary-root result. A future portable
test environment should exercise both symlink and junction rejection.

## Verified facts and pending boundaries

The fresh review verified all 30 source files in the router root, all 20 source
files in the contained payload root, and all 20 source files in the native-named
comparison root. Outside explicitly excluded sensitive/runtime directory names,
every observed file had a collector-supported source suffix. Two complete passes
matched the saved per-file and tree hashes. The evidence digest independently
recomputed to the bound value.

The following remain unverified and blocking where relevant:

- filesystem ACLs, effective write permissions, and privilege transitions;
- behavior and side effects of the unexecuted initializer, bootstrap, task, HUD,
  patrol, stop, and start paths;
- whether any other Codex task or catalog advertises additional roots;
- whether a Codex native variant exists or is loaded anywhere;
- ZCode loading/ownership of the native-named comparison root or any other root;
- cross-platform compatibility and safe sharing beyond the physical relationships
  observed here;
- an accepted Codex version, package, install target, release, rollback target, or
  live deployment boundary.

No historical 56-source content was treated as a Codex version. No ZCode defect
list was imported. A matching name or `.agents` path was not used as host proof.

## C002 acceptance coverage

1. **Exact C001 scope binding and platform evidence — PASS.** The review binds the
   stated commit, evidence digest, and observation time; cites the actual Codex
   catalog evidence; preserves all attribution gaps as pending; and does not use
   ZCode issues as Codex facts.
2. **Independent read-only discovery/router/permission/shared/version review —
   PASS.** Descriptor discovery, router containment and static write behavior,
   path/reparse controls, permission evidence limits, and version/release behavior
   were reviewed without executing or changing runtime state. Missing dynamic and
   ACL evidence is stated rather than inferred.
3. **Reproducible findings with severity and unverified items — PASS.** Findings
   include severity, exact source/evidence locations, hashes where material, and a
   separate pending list. The review is bound to platform `codex` and the C001
   source hashes.

## Fresh verification

At C002 review time:

- `python -B -m unittest tests.test_codex_source_inventory -v` — 4 passed, 1
  skipped because Windows symlink creation was unavailable;
- `python -B tools/codex_source_inventory.py --spec
  docs/evidence/CODEX-C001-SPEC.json --verify
  docs/evidence/CODEX-C001-OBSERVATION.json` — exit 0, `verified: true`, exact
  evidence digest matched;
- independent canonical JSON SHA-256 recomputation — matched
  `944ff3ffb58eb022bfad6535e4afdaedc11dbe1f876d69e351f23df14377a1a9`;
- `ruff check --no-cache tools/codex_source_inventory.py
  tests/test_codex_source_inventory.py` — passed.

This C002 PASS accepts the independent review deliverable. It does not accept a
Codex implementation, version, package, release, installation, activation, or
deployment and does not authorize C003 implementation work.
