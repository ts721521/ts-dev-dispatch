# Codex platform

This is the governance root for Codex-hosted variants. It does not inherit ZCode findings. Codex work items use label `platform:codex`.

- [Native `mb-dispatch`](mb-dispatch/README.md)
- [Generic/router `mb-dispatch-any`](mb-dispatch-any/README.md)

Initial plan:

- C001 — read-only current-state and real loading/source-attribution inventory. Milestone C0.
- C002 — independent read-only review of C001. Depends on C001. Milestone C0.
- C003 — evidence-based Codex improvement planning. Depends on C002. Milestone C1.

C001 recorded two Codex runtime catalog entries in one generic router/payload tree.
After explicit implementation authorization, the generic router and contained
payload are now maintained together under
[`mb-dispatch-any/source`](mb-dispatch-any/source) and released independently
from ZCode. The Codex native variant remains pending.

C002 independently accepted the bounded inventory and recorded four Codex
findings. [The C003 plan](improvement-plan.json) remains the historical planning
record. Generic implementation is now authorized and versioned; Codex native
implementation remains blocked until its loading path is independently observed.
