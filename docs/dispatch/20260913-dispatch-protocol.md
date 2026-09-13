# 2026-09-13 offline dispatch protocol

## Authority and roles

The maintenance owner remains Codex thread `01a09ac1-5286-77e0-bf98-6e802392de19`. Only that owner may change remote issue, milestone, release, or promotion state. The owner session dispatches bounded work, reviews evidence, accepts results, and merges. Codex native agents implement and test assigned offline slices and report evidence; legacy spawn and patrol paths remain disabled.

## Gates

The offline-development gate is authorized for ZCode issues 002–009. Work must use isolated repository candidate or synthetic-rehearsal roots and immutable, hash-pinned observed inputs. Unverified host attribution remains `pending`.

The live-acceptance gate remains closed until actual ZCode loading and invocation, independently verified ZCode-only deployment destinations, and required macOS real-machine behavior are proven. Offline results cannot satisfy those gates by implication.

## Dispatch sequence

1. Keep issue 001 evidence pending while independent offline work proceeds.
2. Dispatch 002 and 004 in parallel.
3. After their offline outputs integrate, dispatch 005.
4. After 005 integrates, dispatch 003 and 006 in parallel.
5. Dispatch 007, then 008, then the 009 proposal and synthetic rehearsal.

No step authorizes live ZCode or Codex writes, ModelBridge changes, promotion, deployment, or 009 live execution. Remote status changes remain owner-only and are not implied by local completion.
