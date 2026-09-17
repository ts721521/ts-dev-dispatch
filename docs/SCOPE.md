# Platform and style scope

The active ZCode implementation is `platforms/zcode/skill/mb-dispatch`. Historical
candidate, migration, and evidence trees document prior investigations; they are
not install inputs or runtime gates. The maintained path is native-only and uses
the lean build/install process in [RELEASE.md](RELEASE.md).

Current permission model: all authenticated AIs with real thread provenance may maintain existing issues. The former owner and predecessor IDs remain historical event provenance only.

On 2026-09-13 the user first clarified:

> 正在使用的 mb-dispatch、mb-dispatch-any 在 ZCode 和 Codex 有两个版本，要区别分开；现在建立工单的是 ZCode 里面的。

That correction, committed as `464d6e3`, excluded Codex from the original nine issues. The latest user authorization supersedes only the repository-wide exclusion: this repository now governs both ZCode and Codex platform families. The original issues 001–009 remain ZCode-only, and their definitions, history, milestones M0–M4, and acceptance state must not be mixed with Codex work.

## Two independent dimensions

| Host platform | Native style | Generic/router style |
| --- | --- | --- |
| ZCode | Governed by existing issues 001–009; isolated offline candidates are authorized, while live acceptance remains subject to issue 001 host-attribution and ZCode-only deployment proof | Governed by existing issues 001–009; isolated offline candidates are authorized, while live acceptance remains subject to issue 001 host-attribution and ZCode-only deployment proof |
| Codex | Governed initially by C001–C003; no implementation is authorized | Governed initially by C001–C003; no implementation is authorized |

Host platform and distribution style are independent. Native/generic naming cannot prove ZCode/Codex ownership. An AI operating through a Codex task supplies execution provenance, not source attribution.

Every work item must have exactly one platform label: `platform:zcode`,
`platform:codex`, or `platform:cursor`. A work item cannot cover multiple
platforms. Evidence, candidate trees, versions, packages, tags, manifests,
install targets, acceptance results, pointers, state namespaces, and discovery
checks must name the platform explicitly. Cursor work never closes ZCode or
Codex acceptance.

## ZCode track

Issues 001–009 and milestones M0–M4 remain unchanged in scope and status. Issue 001 must prove the real ZCode loading paths, invocation entry points, link/shared-directory topology, and hashes of resolved files and record the Codex separation boundary. C001 independently owns detailed Codex attribution; issue 001 evidence does not complete C001. The user authorized issues 002–009 to proceed with offline implementation and testing in explicitly isolated repository candidate and synthetic-rehearsal directories from immutable, hash-pinned observed inputs. This authorization does not permit changes to live ZCode or Codex files, ModelBridge, or remote issue, milestone, release, or promotion state.

## Cursor track (orthogonal)

User-authorized addition: Cursor IDE Agent skills may live under
`platforms/cursor/` with label `platform:cursor` when work is tracked. The first
skill is **`cteam`**. It is **not** an `mb-dispatch` or `mb-dispatch-any`
variant, does not inherit ZCode 001–009 or Codex C001–C003 acceptance, and must
not share install/release paths with those platforms. Conceptual reuse of
dispatch ideas (flash/strong lanes, dry_route preview, evidence gates) is
documentation affinity only.

## Codex track

The initial Codex plan contains no source change, installer, activation, or release:

- C001 — read-only inventory of current Codex variants and proof of real loading/source attribution. Milestone: C0 Codex current state and read-only review.
- C002 — independent read-only review of C001 evidence. Depends on C001. Milestone: C0.
- C003 — Codex improvement planning based only on accepted Codex evidence. Depends on C002. Milestone: C1 Codex improvement plan.

Codex work must not inherit ZCode defects, assumptions, acceptance results, or implementation plans merely because names or files look similar.

## Two-stage source and acceptance gate

The host ownership of the historical 56-source set has not been proven. Its `.agents` paths, names, descriptors, and similarity to `mb-dispatch` or `mb-dispatch-any` are insufficient evidence that either platform loads it. Preserve it as historical, capture-time evidence with host attribution `pending`.

No active source, configuration, task, session, or process is accessed or changed by this governance update. In a separately authorized future inventory turn, safe read-only evidence may inspect non-secret load paths, invocation entry points, link or junction metadata, and source bytes only to compute hashes. It must not modify live files or runtime state or read secrets. Facts that cannot be established safely remain `pending`.

The offline-development gate is authorized for ZCode issues 002–009. Work must stay inside declared, non-overlapping maintenance candidate or synthetic-rehearsal roots, use immutable hash-pinned observed inputs, and label every unverified host association `pending`. Offline tests may support implementation evidence but do not establish live ZCode discovery, installation, or macOS behavior.

The live-acceptance gate remains closed until a separately authorized activation. Actual ZCode loading and invocation evidence plus independently verified ZCode-only deployment destinations are mandatory before release acceptance, promotion, or live deployment. Operating-system evidence is scoped to the declared release target: real macOS validation is mandatory for a macOS-targeted release, but it does not block a Windows-only ZCode release. Issue 009 may produce only a proposal and synthetic rehearsal until a separate user authorization permits live execution.

If any source is shared, first create isolated platform-specific candidates and deployment paths. Never modify a shared live file or let work for one platform change the other. Cross-platform reuse requires compatibility evidence and independent acceptance for each platform, with the shared version and SHA-256 pinned by each consumer; it must never auto-update or overwrite the other platform.

## Governance history

The original [ticket definitions](../governance/tickets.json) and their recorded hashes remain unchanged. The earlier scope correction and receipt remain historical records; the latest dual-platform authorization is a successor governance overlay, not a rewrite of past events. `v0.1.0-dev.0` also remains an immutable historical tag and must not move.
