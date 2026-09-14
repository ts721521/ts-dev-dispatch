# 2026-09-13 offline dispatch protocol

## Authority and roles

This dated protocol predates the current permission overlay. The user has removed exclusive owner, main-AI, task, and conversation binding. Any authenticated AI with real thread provenance may claim, implement, review, append evidence, and update or complete an existing issue under its full acceptance gates. Historical owner provenance remains immutable. New issues or scope, milestones, release promotion, deployment, and live changes remain separately gated; legacy spawn and patrol paths remain disabled.

## Gates

The offline-development gate is authorized for ZCode issues 002–009. Work must use isolated repository candidate or synthetic-rehearsal roots and immutable, hash-pinned observed inputs. Unverified host attribution remains `pending`.

The live-acceptance gate remains closed until actual ZCode loading and invocation, independently verified ZCode-only deployment destinations, and required macOS real-machine behavior are proven. Offline results cannot satisfy those gates by implication.

## Dispatch sequence

1. Keep issue 001 evidence pending while independent offline work proceeds.
2. Dispatch 002 and 004 in parallel.
3. After their offline outputs integrate, dispatch 005.
4. After 005 integrates, dispatch 003 and 006 in parallel.
5. Dispatch 007, then 008, then the 009 proposal and synthetic rehearsal.

No step authorizes live ZCode or Codex writes, ModelBridge changes, promotion, deployment, or 009 live execution. A remote status change requires a valid append-only audit event with exact ordered acceptance coverage and evidence; local completion alone is insufficient.
