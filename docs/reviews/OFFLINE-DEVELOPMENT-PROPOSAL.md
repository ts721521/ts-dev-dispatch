# Authorized separation of development and live acceptance

State: authorized by the user's instruction to continue all work items on 2026-09-13.
Authorization task: Codex task `01a09aea-64b5-7fc2-96bd-6951784a5a95`.
This authorization changes only the offline-development gate. It does not change issue, milestone, release, or promotion state.

## Prepared isolation evidence

`tools/isolation_check.py` and its tests verify declared directory separation
without creating directories or reading their contents. Use an absolute path
for `--manifest`. The [proposed layout](../evidence/zcode-offline-layout.json)
contains two maintenance candidate roots and two **synthetic deployment rehearsal**
roots; the latter are not actual ZCode installation destinations. The
[check result](../evidence/zcode-offline-layout-check.json) has zero overlap or
link findings against the declared Codex, live-source and scanning roots.
It does not establish that the declarations enumerate every runtime discovery
root, and both discovery evidence and host attribution remain pending.

Nine tests ran: eight passed and one symlink-capability test was skipped on this
Windows host. The real Windows junction and manifest-parent junction tests
passed. Ruff and compilation passed. No macOS execution is claimed.

## Exact scope adjustment

Replace the requirement that incomplete source attribution blocks all downstream
ZCode skill-source development with this narrower requirement:

> Offline implementation for ZCode issues 002–009 may proceed in explicitly
> isolated maintenance candidate directories from immutable, hash-pinned observed
> inputs. Every unverified host association remains pending. Actual ZCode loading
> evidence and independently verified ZCode-only installation destinations are
> mandatory before release acceptance, promotion, or live deployment. Required
> macOS real-machine behavior must also pass before those stages. Offline tests
> never establish live or macOS acceptance by implication.

The user authorized this adjustment only. The existing owner retains
issue/milestone/release mutation authority. No live source, configuration,
task, process, user conversation, or ModelBridge repository may be changed.
Issue 009 remains a proposal and synthetic rehearsal; it does not authorize live
migration. Codex implementation is outside this adjustment.

## Authorized offline implementation sequence

1. Pin native and generic observations; verify distinct maintenance candidate
   paths and proposed deployment paths. Keep original evidence immutable.
2. Implement 002 package manifests, safe bounded extraction, reproducible builds,
   and one generic router outside raw payload discovery. In parallel, implement
   004 canonical site identity and explicit fail-closed capabilities.
3. Implement 005 the shared SQLite state API and migrate all candidate writers;
   verify process contention, crashes, backups and read-only snapshot import.
4. Implement 003 read-only activation and journaled pointer CAS; implement 006
   provider/model selection, metadata and bounded failover against synthetic
   providers. Integrate them into both actual candidate trees.
5. Complete 007 native/generic candidates, preserving native behavior and fixing
   reviewed regressions through exact-source reconstruction and regression tests.
6. Run 008 offline integration, package/discovery and fault tests with separate
   implementation/review evidence. Record exact commits and source/archive hashes.
7. Prepare 009 drain-first migration and rollback proposal with an isolated
   rehearsal. Report unavailable live/macOS checks explicitly rather than closing
   acceptance items or inventing passing results.

Execution stops for a genuine missing external capability only where that
capability is necessary. It does not stop all independent offline implementation
merely because release or deployment acceptance remains pending.

## Why the current diagnostic command cannot close the gate immediately

Static inspection of the installed vendor `zcode.cjs` found the command
`skills list`. Its call chain goes through `listZCodeSkills`,
`createSkillDiscovery`, plugin resolution, and official-plugin seeding. The
seeding routine can create directories, write files, change modes and replace
plugin caches. Plugin discovery can also generate command files. Thus running
that command against live configuration is not established as read-only and
was not executed. This is a concrete runtime boundary, not a filesystem-access
denial. A future bounded diagnostic must isolate these writes or use an existing
read-only client surface and accurately describe what invocation it proves.
The [static evidence record](../evidence/zcode-skills-list-static.json) binds
the inspected vendor bundle's SHA-256 and symbol offsets.
