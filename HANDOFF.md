# Maintenance handoff

## Permission model and stop boundary

The user explicitly superseded the exclusive-owner, main-AI, task, and conversation
binding. Any AI authenticated to the private Gitea repository and recording its
real, non-empty thread provenance may claim, implement, review, append evidence,
reopen, or complete an existing maintenance issue. Historical owner thread
`01a09ac1-5286-77e0-bf98-6e802392de19` and predecessor
`01a0530a-57c7-7782-b0f9-ed12254b2b78` remain only as immutable provenance for
the earlier event prefix. Exact acceptance coverage, evidence, event hashes, and
independent-review requirements remain in force. New scope, issues, milestones,
release promotion, deployment, and live changes remain separately gated.

This handoff completes repository initialization and dual-platform governance. Stop here: no skill repair,
candidate implementation, installation, patrol registration, migration, or live
activation is authorized by this initialization task. Further maintenance proceeds
in this task when the user continues it, on short `codex/*` branches.

## Platform and style scope

The user clarified on 2026-09-13:

> 正在使用的 mb-dispatch、mb-dispatch-any 在 ZCode 和 Codex 有两个版本，要区别分开；现在建立工单的是 ZCode 里面的。

All nine original issues cover only ZCode-hosted `mb-dispatch` and
`mb-dispatch-any`. The latest user authorization expands this repository to govern
Codex through a separate C001–C003 chain without changing the ZCode tickets.
Host platform (`ZCode`/`Codex`) and distribution style (`native`/`generic`) are
independent dimensions; the current owner operating through Codex is execution
provenance, not evidence of source ownership. See
[the normative scope matrix](docs/SCOPE.md) and [platform registry](platforms/README.md).

The historical 56-source set has host attribution `pending`. `.agents` paths,
matching names, and descriptors do not prove what ZCode loads. In a future
authorized maintenance turn, issue 001 may use safe read-only, non-secret evidence
to identify actual ZCode load paths, invocation entry points, links or shared
directories, and resolved file hashes, and must inventory Codex paths separately.
It must not modify live skill files, configuration, tasks, sessions, processes, or
shared paths or read secrets. Facts that cannot be established safely remain
`pending`; repository initialization does not authorize these live checks.
Until that succeeds, all downstream skill modification is
blocked. If any source is shared, platform-specific candidate and deployment
isolation must exist before editing; never modify a shared file in place or let
ZCode work affect Codex.

Codex plan: C001 performs current-state and real loading/source-attribution
inventory; C002 independently reviews C001; C003 produces an evidence-based
improvement plan. C001 → C002 → C003. Milestone C0 covers inventory and review;
C1 covers planning. These items do not authorize Codex source modification,
installation, activation, or release, and must not inherit ZCode findings by name.
Every ZCode issue has only `platform:zcode`; every Codex issue has only
`platform:codex`. No work item may carry both.

## Repository and entry points

- Private repository: <http://192.168.3.2:8418/tianshuai/mb-dispatch-maintenance>
- Local checkout: `C:\Github\mb-dispatch-maintenance`, branch `main`.
- [Source acquisition and reconstruction](sources/README.md): real legacy source,
  with skill descriptors renamed to `SKILL.template.md` to prevent discovery.
  The archive contains ZIP members, the captured installed router, and the native
  frozen source-only tree, all with host attribution pending issue 001 proof.
  Installed payload overrides and a manifest reconstruction
  recipe permit exact reconstruction of the captured installed tree without
  duplicating every unchanged package file. None of these is a skill release.
- [Baseline evidence](docs/BASELINE.md), [approved plan](docs/PLAN.md),
  [platform/style scope](docs/SCOPE.md), and
  [transferred review summary](docs/reviews/PLAN-REVIEW.md).
- [Remote ID and URL mapping](governance/remote-index.json): links only.
- [Release policy](docs/RELEASE.md): no stable skill release currently exists.
- Immutable reference tag: `v0.1.0-dev.0`, matching `VERSION.txt`. This annotated
  development tag marks governance and legacy evidence only; no Gitea release
  entry or stable skill package is created by this initialization.

Codex saved-project enumeration did not contain this checkout. The available
supported tools have no add-project operation; no internal database or configuration
was edited. This is still a projectless Codex task operating explicitly in the
independent checkout, not a claimed saved sidebar project.

## Tracker state at initialization

Gitea 1.27.2 was checked against its own `/swagger.v1.json` before API writes.
The target did not exist, and a private repository was created under the verified
owner. Nine issues (#1–#9) and five milestones (M0–M4, IDs 14–18) were created
and read back. All remain open; no dates were invented. These counts describe the
original ZCode initialization. The successor dual-platform authorization adds the
separately governed Codex C001–C003 plan and C0–C1 milestones. Current remote
identifiers and state must be read from Gitea and the owner-maintained governance
mapping rather than inferred from this historical handoff.

001 has source-freeze evidence, but its difference disposition work remains open.
It must also prove actual ZCode loading and invocation paths, links/shared paths,
resolved hashes, and separate Codex attribution before issues 002–009 modify skill
source. The remote source archive is historical evidence and must not be treated
as proven ZCode-loaded code until that gate passes.
002–008 are unimplemented. 009 is solely a future controlled-activation proposal.
The dependency order is `001 -> (002,004) -> 005 -> (003,006) -> 007 -> 008 -> 009`.
Do not attach legacy product-dispatch labels or allow an existing patrol to claim
these tickets. No dispatch runtime or scheduled task is enabled in this checkout.

The original [ticket definitions](governance/tickets.json) and their definition
hashes are unchanged. [scope-correction.json](governance/scope-correction.json) is
the user-authorized narrowing overlay, while
[scope-correction-receipt.json](governance/scope-correction-receipt.json) records
the append-only remote event read-back. Those records and commit `464d6e3` remain
historical. The latest dual-platform authorization is a successor governance
overlay: it expands repository scope but leaves all nine ZCode issues unchanged.

## Baselines and restrictions

- Local-only byte-preserving capture:
  `.local-only/baseline/20260913T123720Z-69ca546a`.
- Native HEAD: `65c5134ef2b9e9abe606f70e484a8e650eee417f`;
  five modified skill files, no untracked skill files at the capture timestamp.
- Exact ZIP SHA256:
  `04149da70d587986ab0bd7ce5e204f3362d0e2c82dc66c520a6ee7316ee5257b`.
  The ZIP is canonical for generic; its Git source commit remains `unknown`.
- ZIP contains version and onboarding files. Its 32 regular entries, CRC and
  embedded bidirectional manifest were checked. The unpacked directory differs
  in `hud.py` and `huddata.py`; it must not replace the ZIP canonical baseline.
- Installed package also differs from canonical ZIP in those two files. The
  initial audit incorrectly compared against unpacked; independent review caught
  this and the regenerated maps now use ZIP hashes. Issue #1 event seq=3 explicitly
  corrects the inaccurate part of seq=2 without rewriting history.
- **Post-capture live drift:** later read-only checks detected changes in the
  native, installed and unpacked live inputs, including an additional native
  `quota_state.py` modification. The frozen snapshot copies remain intact, but
  the original live ZIP path was subsequently replaced too: the 13:01 UTC
  observation records SHA256 `ca8e64c6b5e9581f05d5dd4112535b2ead3f604929ccf3b513aee842a5888278`.
  Only the ZIP inside the capture retains the canonical `04149da7...` identity.
  `capture_baseline.py --verify-snapshot` now correctly returns non-zero against
  those live inputs. See [timestamped drift evidence](sources/live-drift-observation.json).
  Earlier successful checks describe their own time only. This task did not edit
  those live sources, and did not overwrite or recapture the frozen baseline.
  Issue 001 must reassess drift before any later candidate work; it remains open.
- Existing non-secret machine paths, internal addresses and provider identifiers
  may be preserved in this private legacy source archive after classified audit.
  They are not evidence of generic portability. Real credentials, configuration,
  logs, state, caches and raw local backups must not be pushed.
- Host attribution for the 56 historical source entries remains pending. No current
  document claims that the frozen paths equal ZCode's real loading paths or that
  current Codex and ZCode variants are separate or shared; issue 001 must prove it.
- Platform versions, packages, install targets, acceptance, and releases are
  independent. A shared component may be reused only after compatibility is
  verified and its version pinned; it must not auto-update or overwrite either
  platform.
- Legacy fork/omission claims are provenance statements, not repairs:
  fork `bfc200ee` plus four generic rounds; known omissions #620/#713/#720/t718.

## Safe next-session checks

Run commands with this checkout as working directory. Read this handoff, AGENTS,
the plan, source audit and the current remote issues before changing anything.

```powershell
git status --short --branch
git log -1 --format=fuller
python tools/gitea_governance.py selftest
python tools/gitea_governance.py verify
```

`verify` only reads the remote. Existing-issue writes require Gitea authentication,
a real non-empty `CODEX_THREAD_ID`, and a recorded `permission-model-changed`
transition for that issue. Do not fabricate provenance. The local ticket definitions
are the initial plan, not an editable second status ledger. Event comments contain
`seq`, `prevhash`, `eventhash`, `actor`, and `thread_id`; validation checks sequence,
hashes, authenticated authors and note text. These checks detect inconsistency,
not malicious rewriting by an account that controls the entire repository.

Do not run legacy `anyinit ensure`, `patrol`, `spawn`, `bootstrap` or deploy
commands. Do not read real ZCode config/log/session DB, modify product Git metadata,
or disable its guard. Repository initialization must not access live ZCode or Codex
skill files, configuration, tasks, sessions, or processes. Future issue 001 has only
the bounded read-only evidence allowance described above. Future issue 009 still
requires the user's现场审核.

## Completion evidence

The final task report records the pushed commit and fresh verification results.
[Initialization review](docs/reviews/INITIALIZATION-REVIEW.md) records independent
review of this initialization, distinct from plan or future skill approval.
