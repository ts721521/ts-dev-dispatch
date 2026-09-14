# cteam reference

## state.json schema

| Field | Type | Notes |
|-------|------|-------|
| `active` | bool | Team mode on/off |
| `phase` | string | `cteam-plan` \| `cteam-prd` \| `cteam-exec` \| `cteam-verify` \| `cteam-fix` |
| `mode` | string | `cost` \| `balance` \| `quality` |
| `n` | number | Worker count 1–8 |
| `task` | string | Original user task |
| `fix_loop` | number | Current fix iteration |
| `max_fix_loops` | number | Default 3 |
| `isolation` | string | `shared` \| `worktree` |
| `status` | string | `running` \| `complete` \| `failed` \| `cancelled` |
| `dry_route` | object | Last preview: `{n, mode, lane, model, tasks[], isolation}` |
| `workers` | array | `{id, subagent_type, model, paths[], status}` |
| `updated_at` | string | ISO-8601 |

## Handoff template

Write to `.cteam/handoffs/<from>-to-<to>.md` (≤20 lines):

```markdown
## Handoff: <from> → <to>

- **Decided**:
- **Rejected**:
- **Risks**:
- **Files**:
- **Ownership**: worker-1 → pathA; worker-2 → pathB
- **Remaining**:
- **Verify commands**:
```

Lead **must** paste the prior handoff into the next stage's Task prompts.

## Acceptance / evidence template

`.cteam/evidence/<YYYYMMDD-HHMM>.md`:

```markdown
# Evidence

## Commands
- `...` → exit 0; summary: ...

## Criteria
| # | Criterion | Result | Basis |
|---|-----------|--------|-------|
| 1 | ... | pass \| fail \| pending | file/cmd/hash |

## Reviews
- Link or paste multi-agent-review / verify verdict

## Boundaries
- merge/push/deploy authorized? yes/no (default no)
```

No criterion may stay `pending` when `status=complete`.

## plan.md skeleton

```markdown
# Plan

## Goal
## Constraints
## Subtasks
| id | owner | paths | depends_on | acceptance |
|----|-------|-------|------------|------------|
| t1 | w1 | src/a/ | — | `pnpm test a` |

## Parallel groups
- Group A (parallel): t1, t2
- Group B (after A): t3

## Out of scope
```

## Mapping from mb-dispatch concepts

| mb-dispatch | cteam |
|-------------|--------|
| flash / strong lanes | Task `model` flash vs strong |
| `dry_route` | Pre-exec preview block in state + chat |
| worktree per worker | `best-of-n-runner` or explicit git worktree |
| evidence / acceptance coverage | `.cteam/evidence` + criteria table |
| no fake PASS | Require commands + exit / hashes |
| quota breaker / provider pool | Manual failover to `fast-alt` on rate limit |
| SQLite StateStore | `.cteam/state.json` (good enough for Cursor chat) |
| Gitea issue governance | Out of scope — do not port |

## When NOT to use cteam

- Single-file typo / one-liner → Lead alone or Auto
- User only wants model routing → Cursor Auto，不要开 team
- Need Claude Code tmux CLI swarm → `/omc-teams`，不是 cteam
