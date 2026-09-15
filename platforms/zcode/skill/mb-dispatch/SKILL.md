---
name: mb-dispatch
description: Dispatch ZCode work items through isolated worktrees with explicit provider routing and per-site state.
---

# ZCode dispatcher

Use this skill to plan or launch work for a numbered issue. Keep one worktree per issue and record requested, resolved, and actual provider metadata.

## Workflow

1. Run `python scripts/precheck.py issue ISSUE --skill-root SKILL_ROOT` before managed work. Add a probe command only when that feature needs a direct smoke test.
2. Preview routing with `scripts.spawn.dry_route(...)`. A preview must not write state or advance routing cursors.
3. Launch with `python scripts/spawn.py launch ISSUE ...`. The worker command must return a final JSON object containing `session_id` and the actual provider/model/API/reasoning/service-tier values.
4. Use `scripts/api.py` for issue reads and updates. Mutations carry deterministic operation keys and reconcile unknown comment outcomes before retrying.

## Boundaries

- Never write Codex's `.agents` skill tree.
- Do not register scheduled tasks or start background patrols merely because the skill was discovered.
- Provider capabilities are validated when dispatch is invoked, not during installation.
- A trusted private-network HTTP origin is allowed only when it is an RFC1918 or loopback IP. Public HTTP origins remain rejected.
- Unsupported legacy commands are absent rather than returning synthetic success.
