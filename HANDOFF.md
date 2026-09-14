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

This handoff now records completion of the repository's twelve maintenance issues.
The reviewed ZCode native/generic offline candidates, reproducible development
archives, independent UAT reviews, and controlled migration proposal are present on
`main`. No installation, patrol registration, live migration, release promotion, or
live activation was performed or authorized by those issue closures.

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

The historical 56-source set remains capture-time evidence. A later real ZCode
resolver observation identified the selected user-scoped generic router and the
ModelBridge project-scoped native descriptor, resolved the generic junction to the
actual source identity, and classified all eight installed deltas. Codex attribution
was completed separately in C001–C003. The observation did not read real config,
logs, sessions, credentials, or a running GUI catalog. Custom roots, macOS behavior,
deployment isolation, and live activation remain separate release/live gates.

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
- Reviewed offline candidate tag: `zcode-v0.2.0-dev.0`, pointing to the bound
  development archives. It is not a stable release and keeps deployment blocked.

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

At initialization, 001 still needed source attribution and disposition work,
002–008 were unimplemented, and 009 was solely a future proposal. Those historical
conditions are now superseded: all twelve remote issues are closed with exact
acceptance audits. The ZCode implementation remains an offline candidate and 009
remains a proposal that was rehearsed only with synthetic state.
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
  The successor resolver observation and accepted disposition table closed issue
  001 without rewriting this historical capture.
- Existing non-secret machine paths, internal addresses and provider identifiers
  may be preserved in this private legacy source archive after classified audit.
  They are not evidence of generic portability. Real credentials, configuration,
  logs, state, caches and raw local backups must not be pushed.
- Host attribution is accepted for the controlled resolver profile and remains
  bounded by the recorded observation. No document claims that unobserved custom
  configuration or a running GUI catalog has been inspected.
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
or disable its guard. The completed offline work did not access live ZCode or Codex
skill files, configuration, tasks, sessions, or processes. Executing the issue 009
proposal still requires the user's现场审核.

## Completion evidence

The final task report records the pushed commit and fresh verification results.
[Initialization review](docs/reviews/INITIALIZATION-REVIEW.md) records independent
review of this initialization, distinct from plan or future skill approval.
