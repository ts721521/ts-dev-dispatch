# Issue 001 evidence work — 2026-09-13

Contributor task: `01a09aea-64b5-7fc2-96bd-6951784a5a95`.
Base commit: `5815af1` (independent ZCode/Codex governance). This work began at
`464d6e3`; the owner's concurrent successor was preserved and these changes were
moved into the isolated `codex/zcode-001-evidence-review` worktree before commit.
This is an evidence contribution, not a replacement tracker or issue closure.
Remote issues remain authoritative; the registered owner remains unchanged.

## What has been established

- Fresh remote verification after the governance successor: 12 issues and 7
  milestones remain open; all 12 event chains and platform isolation are valid.
  This contributor changed no issue, milestone, release or promotion state.
- The historical 56-file source freeze remains byte/hash exact. This work did
  not change `sources/`, the canonical capture or any installed skill.
- [Windows observation](issue-001-windows-observation.json) contains 84 successful
  explicit file observations and 2 absent default ZCode descriptors, taken at
  the timestamp inside the artifact. These are records, including repeated paths,
  not a claim of 84 unique files or a complete current discovery inventory.
- Both descriptors named in the current Codex skill catalog identify the same
  filesystem objects as the historical installed router/payload descriptor paths.
  That establishes path identity with Codex catalog entries. It does not establish
  that ZCode currently loads them, or that any skill was invoked.
  The separate Codex C001 attribution gate is not satisfied by this ZCode report.
- ZCode's bundled `zcode-guide-plugin/skills/diagnosing-skills/SKILL.md` documents
  configured roots, user `.zcode/skills`, user `.agents/skills`, workspace roots,
  and plugin roots in discovery order. The observation hashes this vendor file.
  It was read as source evidence, not executed as a repair workflow. Its advice
  to inspect or change configuration was not followed.
- The two explicitly tested user `.zcode/skills` descriptors are absent. This
  does not rule out workspace, plugin or custom roots, disabled skills, or shadows.

## Drift at this observation

Nine previously frozen source paths differ: native `quota_state.py`; installed
`anyinit.py`, `adapt.py`, `quota_state.py`, `spawn.py`; unpacked `VERSION.txt`,
`adapt.py`, `quota_state.py`, `spawn.py`. The two `spawn.py` mismatches were not in
the earlier 13:01 UTC observation. Their content has not been accepted as a fix.

The canonical captured ZIP still has SHA-256
`04149da70d587986ab0bd7ce5e204f3362d0e2c82dc66c520a6ee7316ee5257b`.
The historical live ZIP path now hashes to
`457eeb7d455706e58c540fde496e1eee1bcbdb286d3530a60cf801eeab0e838c`.
Both were stable during their reads; this does not prove future stability. The
old archive and observations were preserved. No live ZIP was promoted to canonical.

Only previously frozen, explicitly listed source paths were hashed. Newly added
files, real config, logs, sessions and credentials were not read. Native Git HEAD
and dirty patches were not resampled by this collector. These gaps remain open.

## Reviewed historical difference proposals

Independent reviewer: native subagent `/root/baseline_delta_review`. The review
used only frozen material. These are proposals for owner acceptance and later
implementation, not permission to modify unidentified/shared live sources.

| Installed difference | Proposal | Evidence and required treatment |
| --- | --- | --- |
| Router `SKILL.md` | `supersede` | Frozen router line 12 mandates `ensure` and automatic upgrades; replace with read-only activation |
| Router `anyinit.py` | `supersede` | Lines 254, 268, 324 rebuild files, write site data and create remote labels; retain isolation requirements, replace mutation-coupled activation |
| Missing `AI-START-HERE.md` | `packaging-only` | Distribution onboarding, not runtime payload; any future inclusion needs fresh review |
| Missing `DEPLOY-GENERIC.md` | `packaging-only` | Human deployment documentation, not runtime payload |
| Missing `VERSION.txt` | `packaging-only` | Distribution version/hash metadata; future external provenance cannot rely on this self-assertion |
| Missing `site.example.json` | `packaging-only` | Example input, not live state; future platform-neutral schema with OS examples |
| Changed `hud.py` | `port` | 9 added/5 removed lines ignoring line endings: hidden Windows process launches and venv HUD detection; isolate Windows behavior and validate macOS separately |
| Changed `huddata.py` | `port` | 4 added/2 removed lines ignoring line endings: two hidden `tasklist` calls; isolate Windows adapter |

The frozen `huddata.py` override equals the frozen native file by SHA-256; that
does not prove a clean source commit. Installed router, payload overrides and ZIP
still have unknown Git provenance. The original `installed-delta.tsv` remains
unchanged pending acceptance. See [source reconstruction](../../sources/README.md).

## Collector and reproduction

[source_identity.py](../../tools/source_identity.py) takes an explicit JSON list:

```json
{
  "schema": 1,
  "source_roots": ["<absolute reviewed source directory>"],
  "files": [
    {
      "id": "local-source-descriptor",
      "declared_host": "historical",
      "style": "generic",
      "path": "<absolute reviewed source directory>/SKILL.md"
    }
  ]
}
```

Review the explicit roots and files as source-only before running: filename
filters cannot identify secrets disguised as source code. Broad filesystem/home
roots and paths outside the listed roots are rejected. Prepare paths locally;
do not infer ZCode ownership from a filename. Run from the
maintenance checkout with an input and output under `.local-only/`:

```text
python tools/source_identity.py --manifest .local-only/identity-input.json
python -m unittest discover -v
ruff check --no-cache tools/source_identity.py tests/test_source_identity.py
```

The collector requires a regular JSON manifest under `.local-only/` and checks
manifest ancestry for links/reparse components as well. It prints JSON; redirect
it to a fresh local-only file if needed.
It never executes skill code or enumerates a directory recursively. Unsupported
source types, sensitive/runtime paths, links/reparse components, nonregular files,
missing files and observed drift produce pending records and exit 2. Exit 0 means
only that all listed reads succeeded, not that issue 001 or a release gate passed.
The tool always reports source/host attribution as pending. Full observation
paths and filesystem identifiers remain local-only; the tracked JSON omits them.

Validation currently ran on Windows. Real Windows junction rejection is covered
for source and manifest paths. Symbolic-link creation is unavailable on this
Windows host, so those tests are explicitly skipped. macOS and POSIX symlink
execution remain pending; see the final review for exact validation counts.

## Prerequisites still required

1. Non-secret evidence of actual ZCode-selected paths and invocation entries,
   including enabled state, configured-root precedence and project context.
2. macOS ZCode installation/source materials and real macOS execution evidence.
3. Complete approved-source inventory, drift disposition and source provenance
   after attribution; shared-path resolution and isolated candidate/deployment
   boundaries wherever cross-host use is established.
4. Owner acceptance and append-only tracker updates. This contributor cannot
   impersonate the registered owner or close tickets under another thread ID.

Until these prerequisites are met, issue 001 remains incomplete and issues
002–009 cannot proceed to skill modifications. The accepted cross-platform
direction is recorded in [PLATFORM-DESIGN.md](../PLATFORM-DESIGN.md).

## 2026-09-14 resolver successor

The later [real resolver observation](ZCODE-RESOLVER-OBSERVATION-20260914.md)
supersedes the earlier host-attribution gap for the two target descriptors. The
installed ZCode 3.11.2.6792 resolver selected the ModelBridge native descriptor as
project-scoped and the generic router as user-scoped; outside ModelBridge it did
not discover the nested payload as a global native skill. The eight installed
differences now have explicit dispositions in
[installed-delta-dispositions.tsv](../../sources/installed-delta-dispositions.tsv).

The successor does not read real configuration, logs, session databases, or
credentials and does not authorize release, deployment, or live activation.
Custom-root/override drift, macOS real-machine evidence, and live GUI session
catalog state remain separate gates rather than unrecorded assumptions.
