# Repository operating contract

This repository maintains the `mb-dispatch` skill independently from any product repository.

## Authority

- The user has superseded the exclusive-owner model. Any AI authenticated to the private Gitea repository and recording its real, non-empty thread provenance may claim, implement, review, append evidence, reopen, or complete an existing maintenance issue.
- No principal, main AI, task, or conversation has exclusive maintenance authority. Historical events keep the former owner thread `01a09ac1-5286-77e0-bf98-6e802392de19` and predecessor `01a0530a-57c7-7782-b0f9-ed12254b2b78` only as immutable provenance.
- A status change requires an append-only authenticated event, exact ordered coverage of every immutable acceptance criterion, evidence for each result, and no pending criterion or blocker for closure.
- New scope, issues, milestones, release promotion, deployment, and live changes remain separately gated; permission to maintain existing issues does not grant those actions.
- The private Gitea issue tracker is the source of truth. [governance/remote-index.json](governance/remote-index.json) maps remote identifiers but must not become a second writable tracker.
- Shared account credentials cannot enforce AI identity. These rules are governance controls, not an identity ACL.

## Scope and safety

- This repository governs both ZCode-hosted and Codex-hosted native and generic/router variants. Existing issues 001–009 remain ZCode-only. Codex starts with C001–C003 and separate milestones C0–C1. Read [docs/SCOPE.md](docs/SCOPE.md) and [platforms/README.md](platforms/README.md) before source or release work.
- Host platform (`ZCode` or `Codex`) and distribution style (`native` or `generic/router`) are independent. Running maintenance from Codex does not classify the target source as a Codex skill.
- Every work item must have exactly one platform label, `platform:zcode` or `platform:codex`. Never mix platform acceptance, status, or evidence in one issue.
- The user authorized read-only ZCode skill configuration inspection on 2026-09-13 for baseline alignment and subsequent source checks. Extract only non-secret discovery paths, skill enable/disable state, and relevant plugin skill-root metadata; do not retain full configuration copies or display unrelated values. Do not read logs, session databases, or credential stores. This allowance does not authorize configuration or runtime changes.
- Do not stop, start, install, upgrade, repair, bootstrap, or enable any live ZCode or patrol task unless a later, explicitly authorized activation plan requires it.
- Do not call the legacy `anyinit ensure`, patrol, spawn, bootstrap, or deploy commands while maintaining this baseline.
- Do not modify the ModelBridge product repository, its Git metadata, worktrees, issues, or OMX state.
- The exact canonical ZIP and byte-preserving originals stay in `.local-only/`. The private repository contains audited source-only freezes of the generic ZIP members including its payload, two installed router files, the installed-payload overrides `hud.py` and `huddata.py`, and the native skill. The manifest reconstructs the captured installed tree from the ZIP by deleting its four absent documents, applying the two overrides, adding the two router files, and verifying every result hash. The installed package is not duplicated file-for-file. These freezes may include non-secret machine paths or vendor constants needed for faithful evidence. Treat every freeze as legacy source, not a candidate, fix, or safe stable release.
- A freeze binds only the recorded capture time. Live sources drifted after the current capture; the historical snapshot remains internally consistent, while current-live verification exits non-zero. Issue 001 must reconcile the drift before later baseline work claims current equivalence.
- The historical 56-source set has unproven host attribution. Do not infer ZCode ownership from `.agents` paths, descriptors, or matching names. Issue 001 must prove actual ZCode load paths, invocation entry points, indirection/shared directories, and resolved hashes and record the Codex separation boundary; C001 independently owns detailed Codex attribution. Evidence from one does not satisfy the other. For ZCode issues 002–009, the offline-development gate is authorized: agents may implement and test only in explicitly isolated repository candidate and synthetic-rehearsal directories from immutable, hash-pinned observed inputs. The live-acceptance gate remains closed until actual ZCode loading, independently verified ZCode-only deployment destinations, and required macOS real-machine behavior are proven. Those live facts are mandatory before release acceptance, promotion, or deployment.
- If ZCode and Codex share a file or directory, create platform-specific candidate and deployment isolation before editing. Never modify a shared live file in place or allow ZCode maintenance to affect Codex.
- Do not infer that Codex inherits any ZCode defect, behavior, fix, or release evidence. Cross-platform reuse requires explicit compatibility verification and a pinned version; it must not auto-update or overwrite the other platform.
- Repository initialization does not authorize live scope checks. In a future authorized 001 or C001 turn, safe read-only access to non-secret paths, entry points, link metadata, and source bytes for hashing is allowed; never modify an active skill file, configuration, task, session, process, or shared path, and never read secrets. Record every fact that cannot be safely proven as `pending`.
- Never promote legacy evidence as a generic release without a fresh secret, machine-constant, package-safety, and provenance audit.
- Never stage credentials. Use the Git credential helper only in memory and never print its output.
- Do not add a license or claim open-source rights without confirmed authority.

## Development flow

- `main` contains reviewed governance and releasable baselines. Use short-lived `codex/*` branches for later changes.
- Use Codex native agents for authorized offline implementation and review work. Do not use the disabled legacy spawn, patrol, bootstrap, deployment, or live ZCode task paths. Preserve any independent-review separation required by an issue's acceptance criteria.
- Keep source, tests, review evidence, package manifests, and release metadata tied to exact commits and tree hashes.
- Name the host platform explicitly in candidate trees, packages, tags, manifests, installation targets, pointers, state namespaces, and discovery tests.
- Versioning, packaging, installation, acceptance, promotion, and rollback are independent per platform.
- A non-empty implementation must contain real code changes and tests; documentation-only shells do not qualify.
- Preserve original evidence byte-for-byte in local-only storage. Put discoverable skills only in intentional source or release paths; tracked raw payload members use names such as `SKILL.template.md` to prevent accidental discovery.
- Follow [CONTRIBUTING.md](CONTRIBUTING.md), [docs/PLAN.md](docs/PLAN.md), and [docs/RELEASE.md](docs/RELEASE.md).

## Issue event integrity

Maintenance issue updates use append-only events with `seq`, `prevhash`, `eventhash`, authenticated Gitea `actor`, and real `thread_id` provenance. The initial `prevhash` is 64 zeroes and each later value links to the preceding `eventhash`; after the permission transition, `predecessor_thread_id` links to the preceding event's thread. Never rewrite prior events.

[`tools/gitea_governance.py`](tools/gitea_governance.py) provides read-only `inspect` and `verify`, plus guarded existing-issue authorization, evidence, and status-audit commands. Writes require Gitea authentication and a real non-empty `CODEX_THREAD_ID`; the tool matches every event actor to its comment author and validates the complete chain. This is evidence, not a cryptographic AI identity or shared-account ACL. See [the all-AI permission model](docs/governance/ALL-AI-PERMISSION-MODEL.md).
