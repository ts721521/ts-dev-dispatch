# Approved mb-dispatch maintenance plan

> The numbered plan below is historical evidence for the 0.2.0-dev.0
> investigation, not the active release workflow. New ZCode work uses the single
> source, native-only build, atomic install, and proportional checks in
> [RELEASE.md](RELEASE.md). Former pointer, task, capability-matrix, generic
> candidate, and approval gates must not be reintroduced without a concrete need.

Status: plan approved by transferred architecture and code review summaries. Isolated offline implementation and testing for ZCode issues 002–009 are authorized; release acceptance, promotion, and live activation are not. See [reviews/PLAN-REVIEW.md](reviews/PLAN-REVIEW.md) and the [offline-development authorization](reviews/OFFLINE-DEVELOPMENT-PROPOSAL.md).

Completion update (2026-09-14): all ZCode issues 001–009 and Codex issues C001–C003 are closed with exact append-only acceptance audits. The checklist below preserves the approved work definition; current status comes from Gitea and `python tools/gitea_governance.py verify`. The reviewed `zcode-v0.2.0-dev.0` artifacts remain development candidates with release acceptance, deployment, promotion, and live execution blocked.

The user-authorized 2026-09-13 [scope correction](SCOPE.md) first narrowed ambiguous platform language to ZCode for the original issues. A later user authorization expanded repository governance to both ZCode and Codex while preserving issues 001–009 as ZCode-only. Neither change claims the earlier reviewers assessed newly discovered host-path evidence, and the original ticket definition hashes remain unchanged.

Permission model: all authenticated AIs with real thread provenance may maintain existing issues. Former owner thread `01a09ac1-5286-77e0-bf98-6e802392de19` and predecessor `01a0530a-57c7-7782-b0f9-ed12254b2b78` are historical event provenance only.

## Boundaries

This reviewed nine-issue plan maintains the ZCode-hosted `mb-dispatch` and `mb-dispatch-any` variants outside the ModelBridge product repository. Issues 001–009 remain ZCode-only. The repository now also governs Codex through the separate C001–C003 plan below. Host platform and native/generic style are independent dimensions; [SCOPE.md](SCOPE.md) is normative. This plan authorizes isolated offline candidate implementation and synthetic testing for issues 002–009. It does not authorize a new installer product, live installation, patrol activation, live skill repair, or changes to current ZCode or Codex state. Real host configuration, logs, session databases, credentials, live processes, product Git metadata, and product issues are out of scope.

Original inputs are read-only evidence. Exact byte-preserving snapshots and the canonical ZIP stay in local-only storage, excluding runtime state, logs, credentials, caches, and reparse points. After equivalent sensitive-data audit and discovery-safe `SKILL.template.md` renaming, source-only freezes of generic ZIP members including its payload, two installed router files, installed-payload overrides `hud.py` and `huddata.py`, and native skill may be tracked in the private repository so both maintenance tracks can be reconstructed elsewhere. The installed package is not duplicated file-for-file: a hash-verified manifest recipe starts from the ZIP, removes the four documents absent from the captured installation, applies the two overrides, and adds the two router files. Copy operations hash the source before and after capture and fail on drift. These freezes remain legacy, non-candidate, and unremediated. The ZIP and native inputs may contain non-secret machine paths, usernames, or vendor identifiers that still require release-time review.

Freeze identity is capture-time identity. The historical snapshot produced during initialization is internally consistent, while later live sources may differ. Issue 001 closed after a real resolver observation bound the current controlled-profile sources and all installed-delta dispositions without converting the historical snapshot into a current-live equivalence claim.

The accepted ZCode resolver observation proves the selected loading paths, scope, junction identity, and source hashes for its controlled profile; C001–C003 independently record the Codex boundary. `.agents` placement or matching skill names alone remain insufficient proof. The offline candidates derive from immutable, hash-pinned observed inputs. The live-acceptance gate still requires independently verified deployment destinations, a local fake-provider canary, target-OS validation, and explicit authorization before release acceptance, promotion, or deployment. Real macOS behavior gates macOS-targeted releases, not the separately declared Windows-only release. No shared file may be changed; live changes require the separate authorization and staged rollback protocol.

The private Gitea issue tracker is the maintenance source of truth. [../governance/remote-index.json](../governance/remote-index.json) maps remote identifiers; initialization state is historical and current state must be read back. Local documents do not maintain an independent mutable status ledger. Any authenticated AI with real thread provenance may change an existing issue only through the append-only evidence and exact-acceptance protocol. New scope or issues, milestones, releases, promotion, deployment, and live changes remain separately gated.

## Codex governance plan

This successor plan governs Codex separately and authorizes no source change, installer, activation, or release:

```text
C001 Codex current-state and loading/source-attribution inventory (C0)
  └─> C002 Independent read-only review of C001 evidence (C0)
        └─> C003 Evidence-based Codex improvement planning (C1)
```

- C0 — Codex current state and read-only review.
- C1 — Codex improvement plan.

C001 records current Codex variants, real loading paths and entry points, links/shared directories, and resolved hashes using separately authorized safe read-only evidence. C002 independently reviews that evidence. C003 may plan improvements only from evidence accepted by C002. Codex must not inherit ZCode defects or assumptions. All three work items remain governance/read-only/planning work and have exactly one `platform:codex` label.

The original ZCode issues retain exactly one `platform:zcode` label and their M0–M4 milestones. No status, milestone, acceptance, or event history is shared between the two tracks.

## Dependency graph and milestones

```text
001 Baseline capture (M0)
 ├─> 002 Packaging and discovery (M1) ─┐
 └─> 004 Site identity and capability (M1)
                                      └─> 005 Unified SQLite state (M2)
                                           ├─> 003 Read-only activation (M2) ─┐
                                           └─> 006 Model routing (M2) ────────┤
                                                                              └─> 007 Candidate trees (M3)
                                                                                   └─> 008 Integration and UAT (M3)
                                                                                        └─> 009 Controlled migration proposal (M4)
```

Milestones have no invented due dates:

- M0 Repository and baseline
- M1 Isolation and release gate
- M2 State and model repair
- M3 Candidate UAT
- M4 User-reviewed live migration

All listed issues are closed after their implementations, evidence, and required independent reviews were accepted. Issue 009 remains a proposal only and cannot be executed without a separate user-reviewed activation decision. The dependency order below records the completed execution sequence; the seven milestones stay open as release/live-acceptance containers.

## 001 — Freeze and map all baselines

Prerequisites: none. Milestone: M0.

Capture the actual native Git HEAD, dirty patch, untracked files and hashes; installed router and payload; exact generic ZIP; and unpacked generic tree. Recompute evidence rather than copying earlier claims. The known historical observations are native HEAD `65c5134ef2b9e9abe606f70e484a8e650eee417f`, patrol 3.62 / issue 718 lineage, and five dirty skill files, but actual state may have drifted. The generic canonical baseline is the exact ZIP, whose expected handoff digest is `04149DA70D587986AB0BD7CE5E204F3362D0E2C82DC66C520A6EE7316EE5257B`; the implementation must recompute it.

Acceptance criteria:

- [ ] Record native actual HEAD, tracked dirty patch, untracked inventory, and per-file hashes without staging, resetting, or modifying the live tree.
- [ ] Record installed router and raw payload hashes and structure without invoking installation or patrol behavior.
- [ ] Recompute ZIP SHA-256, verify archive CRC, inventory all entries, and compare the unpacked directory to the ZIP in both directions.
- [ ] Build a three-way map across native, installed, and ZIP/unpacked inputs.
- [ ] Classify every installed-only difference as `port`, `supersede`, `packaging-only`, or `reject`.
- [ ] Record `source_commit=unknown` for sources without Git provenance; do not invent commits.
- [ ] Capture source-only backups in `.local-only/`, excluding state, logs, credentials, caches, links, and reparse points.
- [ ] Hash each source before and after capture and reject any drift.
- [ ] In a future authorized turn, prove the real ZCode loading paths, invocation entry points, link/shared-directory topology, and hashes of files ZCode resolves using safe read-only, non-secret evidence; do not modify active skill files, configuration, tasks, sessions, processes, or shared paths or read secrets. Repository initialization does not authorize these live checks.
- [ ] Inventory Codex loading paths and hashes separately, mark every unverified host attribution `pending`, and do not infer host ownership from `.agents` paths or matching names.
- [ ] If any source is shared across ZCode and Codex, preserve isolated platform-specific candidates and verify ZCode-only deployment paths before release acceptance, promotion, or deployment; never modify the shared live source.
- [ ] Record known upstream omissions `#620`, `#713`, `#720`, and `t718` without claiming they are fixed.

## 002 — Define release source, safe extraction, and single global entry point

Acceptance prerequisite: 001, now accepted. Milestone: M1.

Within the ZCode platform namespace, only the ZCode `mb-dispatch-any` variant may be the generic discoverable entry. Its raw payload must remain outside ZCode skill scanning, while the ZCode native variant stays project-local. No Codex discovery or installation behavior is part of this issue.

Acceptance criteria:

- [ ] Define authoritative source commit, candidate tree SHA, tag, externally trusted archive digest, and release evidence for every package.
- [ ] Encode `zcode` explicitly in package, tag, manifest, installation, pointer, state namespace, and discovery identity; reject an unqualified or Codex target.
- [ ] Produce a bidirectional manifest that rejects missing and unexpected files and supports a reproducible archive build.
- [ ] Treat an archive's embedded manifest as content evidence only, never as provenance authentication.
- [ ] Reject absolute paths, parent traversal, symbolic links, junctions and reparse points, case collisions, Windows reserved names, alternate data streams, and archive bombs before extraction.
- [ ] Extract into a fresh bounded directory without following links and verify the result against the manifest.
- [ ] Verify discovery exposes only the intended global router and never the raw payload.
- [ ] Scan release candidates for secrets, private paths, usernames, internal hostnames, vendor IDs, and machine constants.
- [ ] Keep legacy ZIP and native snapshots classified as unreleased evidence until sanitized.

## 004 — Canonical site identity and required capability matrix

Acceptance prerequisite: 001, now accepted. Milestone: M1.

Site identity is a hash of canonical `scheme`, `host`, `port`, `owner`, and `repo`. Root directories, tasks, locks, pointers, state namespaces, and HUD data must use the same identity key.

Acceptance criteria:

- [ ] Normalize scheme and host casing, explicit/default port, owner, and repository into one documented canonical form.
- [ ] Strip and redact URL user information before display, logging, hashing, or error reporting.
- [ ] Keep repository owner separate from credential-helper username.
- [ ] For SSH remotes, require an explicit compatible API endpoint rather than guessing one.
- [ ] Use the same identity hash for all roots, tasks, locks, pointers, state, and HUD consumers.
- [ ] Define and test a capability matrix for ZCode, app server, config schema, resume metadata, provider/model/tier reporting, and Windows pointer replacement.
- [ ] Reject operation when any required capability is unknown; do not infer capabilities from version strings alone.

## 005 — Unify all state writers on namespaced SQLite

Prerequisites: 002 and 004. Milestone: M2.

Every state writer moves to Python standard-library SQLite. Each site and schema gets an independent namespace.

Acceptance criteria:

- [ ] Route runs, quota, cursor, mode, metrics, breaker, heartbeat, and plan entry points through the same state API.
- [ ] Enable WAL transactions, a configured busy timeout, bounded retry, `user_version`, writer compatibility checks, integrity checks, and a backup API.
- [ ] Separate state by canonical site identity and schema namespace.
- [ ] Make the old JSON importer read-only and run it only after old writers are drained.
- [ ] Import from one consistent snapshot and forbid mixed JSON/SQLite writers against the same logical ledger.
- [ ] Test real multi-process writes, crash recovery, lock-owner death, contention exhaustion, and stale-read behavior.
- [ ] Fail closed on unknown schema or writer compatibility rather than silently repairing live state.

## 003 — Read-only activation and crash-consistent pointer switching

Prerequisites: 005. Milestone: M2.

Ordinary activation is read-only. Install, upgrade, repair, and remote bootstrap are separate explicit operations.

Acceptance criteria:

- [ ] Prove normal activation performs no install, upgrade, repair, remote bootstrap, task registration, or state migration.
- [ ] Serialize mutations with a Windows site lock and check revision/hash CAS while holding that lock.
- [ ] Create the new pointer as a unique temporary file in the same directory and volume, flush it, close its handle, then use `os.replace` without first deleting the old pointer.
- [ ] Have readers open and read the pointer once, close the handle, and bind to an immutable release directory.
- [ ] Apply bounded retry for old-handle or antivirus replacement blocking, then fail hard while preserving the old pointer.
- [ ] Journal expected revision and crash point; recovery follows recorded evidence and rejects unknown state.
- [ ] Test process-crash consistency and describe it accurately without claiming unproven power-loss durability.

## 006 — Verifiable provider, model, reasoning, and failover behavior

Prerequisites: 005. Milestone: M2.

Strong and flash overrides must affect real provider/model selection. Interactive user sessions remain unchanged.

Acceptance criteria:

- [ ] Resolve selection against an explicit provider × model × API capability matrix.
- [ ] Record requested, resolved, and actual provider/model plus verifiable reasoning effort and service tier throughout the metadata chain.
- [ ] Do not invent actual values when an API omits or cannot verify a field.
- [ ] Verify authoritative resume metadata before resume and actual execution metadata afterward.
- [ ] When changing provider or model pool, create a new linked session with predecessor provenance instead of mutating a resumed session.
- [ ] Implement bounded 429 failover, cooldown, controlled re-entry, and a clear all-pools-bad rejection.
- [ ] Preserve interactive session model configuration.
- [ ] Test strong/flash overrides, unknown capability rejection, resume mismatch, provider change, cooldown recovery, and total pool failure.

## 007 — Build real native and generic candidate trees

Prerequisites: 003 and 006. Milestone: M3.

Create non-empty platform-qualified ZCode native and generic candidate trees. The ZCode router belongs to the generic candidate. Both tracks keep distinct baseline, implementation, and release commits and evidence. Codex candidates are excluded from issue 007 and require a future Codex plan after C003.

Acceptance criteria:

- [ ] Record baseline, implementation, and release commit plus tree SHA, tests, and review for each track.
- [ ] Bind tags to the repository commit, both candidate tree SHAs, and a fixed version for shared modules.
- [ ] Reject a code-change issue satisfied only by a shell, placeholder, or README.
- [ ] Rebuild every patch in a strict fresh temporary directory from exact source hashes.
- [ ] Fail on source drift, fuzzy application, or three-way patching.
- [ ] Preserve native labels, evidence, review behavior, HUD, worktree behavior, `flash-everything`, and other documented business behavior.
- [ ] Resolve documentation contradictions concerning concurrency, merge behavior, cron/cadence, self-test counts, and warning fixtures.
- [ ] Keep raw generic templates outside skill discovery while shipping one intentional global router.

## 008 — Offline integration, two-agent review, and fault UAT

Prerequisites: 007. Milestone: M3.

Validation uses synthetic ZCode roots and must not touch any current ZCode or Codex installation, configuration, task, session, process, source, or live state.

Acceptance criteria:

- [ ] Run the mandatory gate sequence: manifest, schema/compatibility, required adaptation anchors, compile, unit, self-test, package safety/reproducibility, discovery, and fault UAT.
- [ ] Treat crash, timeout, non-zero exit, missing result, or fake `PASS` text as hard failures.
- [ ] Forbid warning exemptions for required gates.
- [ ] Obtain separate implementation and review agents and record their real provenance.
- [ ] Bind final review to exact commit, candidate tree hashes, and archive SHA-256; any later edit requires a new review.
- [ ] Exercise failure injection for pointer replacement, locks, SQLite writers, import, failover, packaging, and discovery.
- [ ] Use synthetic roots exclusively for offline validation.
- [ ] Mark real ZCode isolation/discovery and a local fake-provider canary as pending before issue 009 when capabilities cannot be verified offline.
- [ ] Do not claim offline testing proves unavailable real-environment behavior.

## 009 — Controlled live activation proposal only

Proposal prerequisite: 008. Live execution requires separate user review and authorization. Milestone: M4.

This issue may prepare a ZCode-only proposal and synthetic rehearsal evidence. It must not execute live migration under the current plan and must not alter Codex skills, shared files, or any live ZCode target.

Acceptance criteria for a future proposal:

- [ ] Default to drain-first: freeze dispatch, preserve historical sessions, and allow in-flight work to finish naturally without killing it.
- [ ] Disable old patrol dispatch during the window; treat PID enumeration as supporting evidence only.
- [ ] Block migration if any legacy writer or direct-resume path cannot be proven stopped.
- [ ] Resume old workers only as linked successor sessions; never migrate the user's primary conversation.
- [ ] Implement the journaled state machine `PREPARED -> DRAINING -> SNAPSHOTTED -> SWITCHED -> CANARY -> COMMITTED`, with failure transition to `ROLLED_BACK`.
- [ ] Hold one unique migration lease and journal each phase.
- [ ] Snapshot and import into a new namespace before switching.
- [ ] Restrict canary to read-only or isolated probes with no business dispatch.
- [ ] Open business work only after `COMMITTED`.
- [ ] Back up source, router, payload, pointer, site metadata, non-secret state/schema, task definitions/actions/triggers, worker map, and native dirty evidence; exclude credentials.
- [ ] Roll back by first blocking new work and waiting for writers to stop, then restore a matching-schema snapshot, old pointer, and old tasks.
- [ ] Block online rollback without a trustworthy down-migration or compatible snapshot.
- [ ] Define the irreversible point as the first business write after `COMMITTED`.
- [ ] Claim RPO 0 only before business opening and publish RTO only after a measured rehearsal.
- [ ] Require a new explicit user authorization before any live execution.

## Stop condition

Authorized work stops at verified isolated offline candidates, tests, review evidence, and a 009 proposal. It must not claim live ZCode or macOS acceptance, promote a package, install or deploy it, execute migration, change Codex or ModelBridge, or mutate remote issue, milestone, release, or promotion state without the separately required authority and evidence.
