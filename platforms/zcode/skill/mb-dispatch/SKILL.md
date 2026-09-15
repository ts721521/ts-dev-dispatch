---
name: mb-dispatch
description: Dispatch ZCode work items through isolated worktrees with explicit provider routing and per-site state.
---

# ZCode dispatcher

Use this skill to plan or launch work for a numbered issue. Keep one worktree per issue and record requested, resolved, and actual provider metadata.

Before choosing a model, load the effective dispatcher configuration with `scripts/dispatch_config.py`. Project configuration overrides the user's ZCode default. The four modes are `tier`, `flash-all`, `flash-everything`, and `single-model`; use the configured role order and the first enabled model. Configuration changes affect new work only.

## Workflow

1. Run `python scripts/precheck.py issue ISSUE --skill-root SKILL_ROOT` before managed work. Add a probe command only when that feature needs a direct smoke test.
2. Open the local configuration page with `python scripts/control.py --project-root PROJECT` when the user wants to change modes, models, or order. Save credentials only in the host provider configuration, never in dispatcher JSON.
3. Preview routing with `scripts.spawn.dry_route(...)`. A preview must not write state or advance routing cursors.
4. Launch with `python scripts/spawn.py launch ISSUE ... --from-config --role worker --tier T1`. Explicit provider fields remain available for one-off overrides, but do not mix them with `--from-config`. The worker command must return a final JSON object containing `session_id` and the actual provider/model/API/reasoning/service-tier values.
5. Use `scripts/api.py` for issue reads and updates. Mutations carry deterministic operation keys and reconcile unknown comment outcomes before retrying.

## Boundaries

- Never write Codex's `.agents` skill tree.
- Do not register scheduled tasks or start background patrols merely because the skill was discovered.
- Provider capabilities are validated when dispatch is invoked, not during installation.
- A trusted private-network HTTP origin is allowed only when it is an RFC1918 or loopback IP. Public HTTP origins remain rejected.
- Unsupported legacy commands are absent rather than returning synthetic success.
