# mb-dispatch maintenance

This private repository is the independent maintenance home for the ZCode and Codex platform families of `mb-dispatch` and `mb-dispatch-any`. It separates skill lifecycle work from ModelBridge product development and provides a place to obtain reviewed source, follow maintenance decisions, and report defects.

The existing issues `#1` through `#9` cover only the ZCode-hosted variants. Codex is governed in the same repository through the separate C001–C003 chain. Native versus generic/router is a second, independent dimension; see [platform and style scope](docs/SCOPE.md) and the [platform registry](platforms/README.md). This maintenance task runs in Codex, but that operator environment alone does not establish source ownership.

The private Gitea repository and its governance baseline now exist. All nine ZCode maintenance issues (`#1` through `#9`) and all three Codex governance issues (`#10` through `#12`) are closed with append-only acceptance audits; `python tools/gitea_governance.py verify` reads back an empty open-issue set. The seven milestones remain open as release and live-acceptance containers. Existing native, installed, ZIP, and unpacked inputs remain legacy evidence. No current artifact is advertised as a safe, stable, latest release. Do not install or activate a skill directly from an evidence snapshot.

`v0.1.0-dev.0` is an immutable annotated development tag for this governance and legacy baseline, matching `VERSION.txt`. It has no Gitea release entry, does not satisfy issues 002 through 008, and must never be moved or overwritten. It is not a stable skill release.

`zcode-v0.2.0-dev.0` is the reviewed offline ZCode candidate tag. It binds the native and generic candidate trees and reproducible archives, but its manifest deliberately keeps release acceptance, deployment, promotion, and live execution blocked.

## Start here

- [Codex `ts-dev-dispatch` installation, upgrade and rollback](docs/CODEX-INSTALL.md) — for other AIs installing the current maintained skill
- [Skill catalog and acquisition rules](docs/CATALOG.md)
- [Platform and style scope](docs/SCOPE.md)
- [Platform registry and variant skeletons](platforms/README.md)
- [Cursor platform / `cteam` skill](platforms/cursor/README.md) (Cursor-only; not mb-dispatch)
- [Captured source evidence](sources/README.md)
- [Frozen baseline and trust boundary](docs/BASELINE.md)
- [Approved maintenance plan](docs/PLAN.md)
- [Transferred plan review summary](docs/reviews/PLAN-REVIEW.md)
- [Release, promotion, and rollback policy](docs/RELEASE.md)
- [Remote issue and milestone map](governance/remote-index.json)
- [Maintenance handoff](HANDOFF.md)
- [Gitea governance verifier](tools/gitea_governance.py)
- [Contribution and feedback workflow](CONTRIBUTING.md)
- [Pull request and automatic merge flow](docs/PR-AUTOMATION.md)
- [Change history](CHANGELOG.md)

Authorized consumers may clone the private repository and obtain audited source-only freezes of the generic ZIP members including its payload, the two installed router files, installed-payload overrides `hud.py` and `huddata.py`, and the native skill described in [sources/README.md](sources/README.md). The manifest reconstructs the captured installed tree without duplicating it file-for-file: start from the generic ZIP members, delete the four documents absent from the installed payload, apply the two overrides, add the two router files, then verify the complete hash set. This supports both future native and generic maintenance tracks on another authorized machine. Raw skill entry files use `SKILL.template.md` so the evidence is not discovered as an installed skill. The exact canonical ZIP and byte-preserving originals remain under `.local-only/`. The tracked source may retain non-secret machine paths or vendor constants for faithful maintenance evidence, so every freeze is explicitly legacy, non-candidate, and unremediated; each must pass a fresh audit before release. Within a future ZCode release namespace, the intended generic entry point is `mb-dispatch-any`, while the ZCode native skill remains project-local.

The frozen evidence is bound to its capture time. Live sources changed after capture, so the historical snapshot remains internally consistent without claiming equality with every later live tree. Issue 001 closed after a real ZCode 3.11.2.6792 resolver observation bound the selected native and generic descriptors, source identities, current native Git scope, and all eight installed-delta dispositions while preserving the capture-time distinction.

The accepted observation proves the controlled ZCode resolver profile and ModelBridge project context without modifying active skill files, configuration, tasks, sessions, processes, or shared files. It does not claim the contents or effects of unobserved custom roots, disabled overrides, a running GUI catalog, macOS behavior, deployment isolation, or live activation. Those remain release/live gates rather than open maintenance tickets.

## Governance

The user has replaced the exclusive-owner model. Any AI authenticated to the private Gitea repository and recording its real thread provenance may claim, implement, review, append evidence, update, or complete an existing issue. Historical owner and predecessor IDs remain only inside immutable prior events. Exact acceptance coverage, evidence, hash-chain integrity, and independent review requirements remain mandatory. New issues or scope, releases, promotion, deployment, and live changes remain separately gated.

Run `python tools/gitea_governance.py verify` for a read-only remote consistency check. Existing-issue writes require Gitea authentication and a real non-empty `CODEX_THREAD_ID`; the verifier checks the event actor against the actual comment author. See [the all-AI permission model](docs/governance/ALL-AI-PERMISSION-MODEL.md).

Merged `codex/*` worktrees are local temporary state. From a clean primary `main` checkout, run `python tools/gitea_pr_flow.py prune-worktrees` after merges; it removes only clean, unlocked, closed-PR worktrees whose exact commits are already in `origin/main`, then deletes unchanged local branch refs and prunes stale metadata.

The repository is private by default. It intentionally has no license until rights are confirmed; absence of a license does not grant reuse or redistribution rights.
