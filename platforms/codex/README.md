# Codex platform

This is the governance root for Codex-hosted variants. It does not inherit ZCode findings. Codex work items use label `platform:codex`.

- [Native `mb-dispatch`](mb-dispatch/README.md)
- [Generic/router `mb-dispatch-any`](mb-dispatch-any/README.md)

Initial plan:

- C001 — read-only current-state and real loading/source-attribution inventory. Milestone C0.
- C002 — independent read-only review of C001. Depends on C001. Milestone C0.
- C003 — evidence-based Codex improvement planning. Depends on C002. Milestone C1.

C001 records two Codex runtime catalog entries in one generic router/payload tree;
the Codex native variant remains pending. See
[the C001 observation](../../docs/evidence/CODEX-C001.md). No implementation,
installer, activation, source import, or release is authorized.

C002 independently accepted the bounded inventory and recorded four Codex
findings. [The C003 plan](improvement-plan.json) assigns their priorities and
defines independent native/generic version, package, install, acceptance, and
rollback boundaries. Planning is complete; all implementation remains blocked
pending separate authorization and the plan's evidence gates.
