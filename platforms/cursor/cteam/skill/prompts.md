# cteam prompts

子 Agent **看不到**主会话历史。每个 Task 的 `prompt` 必须自包含。

## Explore (flash)

```
subagent_type: explore
model: composer-2.5-fast
description: cteam explore
```

```text
You are cteam worker explore for this repo.
Goal: <goal>
Return ONLY:
1) relevant files/dirs (paths)
2) risks / unknowns
3) suggested file-scoped subtasks (no implementation)
Thoroughness: medium
Do not modify files.
```

## Executor (flash)

```
subagent_type: generalPurpose   # or domain specialist
model: composer-2.5-fast
description: cteam wN implement
```

```text
You are cteam worker-<N> (executor). Lead already decided the plan.

## Task
<subject>

## Allowed paths (ONLY these unless read-only needed)
- <path>...

## Forbidden
- Do not edit outside allowed paths
- Do not commit / push / deploy / change secrets
- Do not expand scope

## Context from lead
<paste handoff + relevant plan slice>

## Done when
1. Implement the task
2. Run: <verify commands>
3. Reply with:
   - changed files
   - commands + exit codes
   - blockers (if any)
   - notes for verify
```

## Isolated executor (worktree)

```
subagent_type: best-of-n-runner
model: composer-2.5-fast
description: cteam wN worktree
```

Same body as executor, plus:

```text
Work on an isolated branch/worktree. Do not merge to the lead branch.
Report branch name and diff summary when done.
```

## Fix worker

Same as executor; title the task `FIX: <defect>` and paste failing evidence from `.cteam/verify.md`.

## Verify — prefer multi-agent-review

If skill `multi-agent-review` applies, run that gate and store the report path in `.cteam/verify.md`.

Otherwise launch ≥2 parallel Task reviewers:

### Correctness

```
subagent_type: Code Reviewer
model: cursor-grok-4.6-high-fast   # or inherit in quality mode
description: cteam verify correctness
```

```text
Review ONLY these changes/paths: <list>
Focus: behavior bugs, regressions, edge cases, broken acceptance criteria:
<criteria>
Verdict: APPROVE | REQUEST CHANGES | COMMENT
List findings with file:line and severity CRITICAL/HIGH/MEDIUM/LOW.
```

### Security (when auth/crypto/uploads/network)

```
subagent_type: Security Engineer
model: ...
description: cteam verify security
```

```text
Security review for paths: <list>
Focus: authn/z, injection, path traversal, secret leakage, unsafe defaults.
Same verdict + severity format as correctness.
```

## Lead aggregation snippet

写入 `.cteam/verify.md`：

```markdown
# Verify

| Lane | Agent | Verdict |
|------|-------|---------|
| correctness | [id](...) | ... |
| security | ... | ... |

## Blocking
- ...

## Non-blocking follow-ups
- ...

## Gate
PASS | FAIL
```

`FAIL` → enter `cteam-fix`；全部 CRITICAL/HIGH 清零且验收命令通过 → 才可 `complete`。
