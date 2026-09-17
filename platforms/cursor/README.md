# Cursor platform

This is the governance root for **Cursor IDE**-hosted skills maintained in this
repository. It is a third host platform alongside ZCode and Codex.

- Label (when tracked as work): `platform:cursor`
- Skill in this tree: [`cteam`](cteam/README.md) — Cursor-native multi-agent team orchestrator
- **Not** `mb-dispatch` / `mb-dispatch-any`. Do not reuse ZCode issues 001–009 or Codex C001–C003 for Cursor work.
- Versions, install targets, acceptance, and releases for Cursor skills are independent and must not overwrite ZCode or Codex trees.

## Boundaries

- Runtime is Cursor Agent (`Task`, `best-of-n-runner`, personal/project skills under `~/.cursor/skills` or `.cursor/skills`).
- This directory does not authorize ZCode/Codex live install, patrol, spawn, or ModelBridge changes.
- Conceptual borrowing from `mb-dispatch` (flash/strong lanes, dry_route, evidence gates) is documentation-only affinity, not a shared package or auto-sync dependency.
