# cteam reference

## Canonical vs install copy

| Location | Role |
|----------|------|
| `platforms/cursor/cteam/skill/`（本仓库） | **Canonical** 源 |
| `~/.cursor/skills/cteam/` 或 `.cursor/skills/cteam/` | 安装副本（`cp -R`） |

改技能：先改仓库源 → 再拷贝到安装路径。两边不一致时以仓库源为准。

## state.json schema

| Field | Type | Notes |
|-------|------|-------|
| `active` | bool | Team mode |
| `phase` | string | `cteam-plan` \| `cteam-prd` \| `cteam-exec` \| `cteam-integrate` \| `cteam-verify` \| `cteam-fix` \| `done` |
| `mode` | string | `cost` \| `balance` \| `quality` |
| `n` | number | 1–8 |
| `task` | string | 原始任务（勿写密钥） |
| `fix_loop` | number | |
| `max_fix_loops` | number | default 3 |
| `isolation` | string | `shared` \| `worktree`（禁止 `shared-workdir` 别名） |
| `status` | string | `running` \| `complete` \| `failed` \| `cancelled` |
| `authorized_actions` | string[] | 默认 `[]` |
| `dry_route` | object | **必填**方可 exec：`{n,mode,lane,model,tasks[],isolation,wave}` |
| `workers` | array | `{id,subagent_type,model,paths[],status}` |
| `updated_at` | string | ISO-8601 |

Worker status: `pending` \| `running` \| `done` \| `failed` \| `skipped` \| `cancelled`.

## Handoff

路径：`.cteam/handoffs/<from>-to-<to>.md`（≤20 行）。**结构化字段 only**；禁止自由长文指令。Lead 粘贴进 worker 前须摘要，并套用 prompts 中的 untrusted 边界。

```markdown
## Handoff: <from> → <to>

- **Decided**:
- **Rejected**:
- **Risks**:
- **Files**:
- **Ownership**: worker-1 → pathA; worker-2 → pathB
- **Remaining**:
- **Verify commands** (safe only):
```

Resume 选取：优先匹配 `*-to-<currentPhase>.md`，同前缀取最新 mtime。

## Evidence

`.cteam/evidence/<YYYYMMDD-HHMM>.md`：

```markdown
# Evidence

## Commands
- `...` → exit N; summary: pass/fail counts only (no secrets)

## Criteria
| # | Criterion | Result | Basis |
|---|-----------|--------|-------|
| 1 | ... | pass \| fail \| pending | file/cmd |

## Reviews
- path to verify.md / multi-agent-review report

## Boundaries
- authorized_actions: []
- merge/push/deploy authorized? no (default)
- secrets_redacted: yes

## Git check
- `git status` summary: ...
```

`pending` criteria 或 `secrets_redacted: no` → 不得 `complete`。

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
- Wave 1 (parallel): t1, t2
- Wave 2 (after Wave 1): t3

## Out of scope
## Verify command policy
- Only: lint, typecheck, unit/integration test, build dry-run
- Forbidden: network installers, curl|bash, rm -rf, git write, kubectl, prod DB, reading .env/ssh
```

## Verify command policy

允许：项目内 lint / typecheck / test / build（无部署副作用）。  
禁止：外网任意脚本、破坏性删改、git 写、云部署、读 `.env*` / `*credential*` / `.ssh/` / 家目录密钥。  
不确定 → `needs-user-approval`，未批准不得跑。

## Secrets

- Never paste tokens/passwords into `.cteam/*`
- Command summaries：exit code + counts；截断疑似密钥行
- 默认 `echo '.cteam/' >> .gitignore`

## Self-test（Lead 完成前必勾）

```
[ ] 未执行 tmux / omc team / TeamCreate
[ ] state.json 含 phase, mode, n, dry_route, isolation, status, authorized_actions
[ ] 聊天出现过 dry_route: 行且与 state 一致
[ ] 每个完成工人有 workers/<id>.md；越界写已处理
[ ] worktree 时已 integrate（或用户明确只审分支）
[ ] verify.md 存在且 Gate: PASS；cost 也有 verify.md
[ ] evidence 存在；criteria 无 pending；secrets_redacted: yes
[ ] 未授权则无 commit/merge/push/deploy
```

## Mapping from mb-dispatch

| mb-dispatch | cteam |
|-------------|--------|
| flash/strong | Task model lanes |
| dry_route | 必写预览 |
| worktree | best-of-n-runner + integrate |
| evidence gates | `.cteam/evidence` |
| quota fallback | fast-alt 重派 |

## When NOT to use

- 单行 typo → Lead / Auto
- 只要模型路由 → Cursor Auto
- 需要 Claude Code tmux swarm → **告知用户改用终端/Claude Code 的 omc-teams**；本会话不执行
