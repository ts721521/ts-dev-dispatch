---
name: cteam
description: >-
  Cursor-native multi-agent team: frontier lead plans and verifies; cheap
  workers implement in parallel via Task/best-of-n-runner. Flash/strong lanes,
  evidence gates, handoffs under .cteam/. Use when the user says /cteam, cteam,
  Cursor team, 指挥干活, 高低模型分工, parallel workers, or wants cost-aware
  swarm execution. In Cursor, never re-route to omc-teams/tmux/Claude Team.
disable-model-invocation: true
---

> **Host: Cursor only.** Canonical source: `platforms/cursor/cteam/skill/` in
> mb-dispatch-maintenance. **Not** mb-dispatch / ZCode / Codex. Install copy:
> `~/.cursor/skills/cteam/` or `.cursor/skills/cteam/`.

# cteam — Cursor Team Orchestrator

Lead（当前会话）规划与验收；工人用便宜模型并行落地。只用 Cursor：`Task`、
`best-of-n-runner`、`TodoWrite`、读写 `.cteam/`。禁止 `tmux`、`omc team`、
Claude TeamCreate；不要把 Auto Router 当成编排。

概念亲和（非依赖）：mb-dispatch 分轨/dry_route/证据门、pilotfish/maestro、
Cursor Agent Swarm、本机 `multi-agent-review`。

## Invocation grammar

```
/cteam resume
/cteam cancel
/cteam [<n>][:<workerType>] [<mode>] <task...>
```

| Token | Values | Default |
|-------|--------|---------|
| `n` | 1–8（首 token 为纯数字才算 N；任务若以数字开头须写成 `/cteam -- <task>` 或先给 mode） | 按任务图，通常 2–4 |
| `workerType` | `executor` \| `explore` \| `review` | `executor`（**仅覆盖 exec 工人**；`review`≠跳过实现） |
| `mode` | `cost` \| `balance` \| `quality` | `balance` |

`resume` / `cancel` 忽略其余 token。组合例：`/cteam 3:executor cost 修类型错误`。

## Lanes

| Lane | 用途 | Task `model`（显式 slug） |
|------|------|---------------------------|
| **flash** | 探索、改码、测跑、文档 | `composer-2.5-fast` |
| **strong** | 架构/验收复审 | `claude-opus-5-thinking-high` 或 `gpt-5.6-sol-medium` |
| **fast-alt** | flash 限流/失败备胎 | `cursor-grok-4.6-high-fast` |

规则：Lead 会话模型由用户选；**Task 工人禁止默认 `inherit`**（用户强制除外）。
slug 以当前 Task 列表为准。调用 `multi-agent-review` 时以其流程为准，但其过期
slug 应用本表 fast-alt/strong 替换。

### Cost modes

| Mode | plan | exec | verify（**所有 mode 必做**） |
|------|------|------|------------------------------|
| `cost` | Lead 轻量拆分 | 全 flash | 必写 `verify.md`：1× flash 审查 + Lead 抽查；**敏感域仍强制加 Security 路** |
| `balance` | Lead + 可选 explore | 全 flash | `multi-agent-review`（≥3 路）或 prompts 三路 fallback |
| `quality` | Lead + 可选 strong | flash；复杂子任务可 strong | 强制 `multi-agent-review`（strong/fast-alt） |

触碰 auth/crypto/上传/网络 → verify **必须**含 Security 路（**cost 不豁免**；或直接升 `balance`）。

## Pipeline

```
cteam-plan → cteam-prd? → cteam-exec (waves) → cteam-integrate? → cteam-verify → cteam-fix? → done
```

- **prd**：plan 后无可测 acceptance（无命令/无 pass-fail 条）→ 必须进入；否则 `plan→exec`。
- **exec waves**：按 `plan.md` 的 `Parallel groups` / `depends_on` **分轮**并行；同轮无依赖。禁止无视依赖一次开齐。
- **integrate**：`isolation=worktree` 时 **强制**；把各 worker 分支合入 Lead 工作树（默认需用户授权，见 `authorized_actions`），再 verify。
- **verify**：任何 mode 都进入；缺 `verify.md` 或 `Gate: PASS` 不得 `complete`。
- **fix**：最多 `max_fix_loops`（默认 3）；超限 → `status=failed` + evidence。

### Dry route（不可省略写入）

进入任一 exec wave 前，Lead **必须**在聊天展示并写入 `state.json.dry_route`：

```
dry_route: N=3 mode=balance lane=flash model=composer-2.5-fast
tasks: [auth-types | login-api | session-tests]
isolation: shared | worktree
wave: 1/2
```

用户说「直接干」可跳过**口头确认**，**不可**跳过展示与落盘。`dry_route` 缺失 → **禁止**启动 Task。

## Isolation & ownership

| 策略 | 何时 |
|------|------|
| `shared`（默认） | 路径不重叠 |
| `worktree` | 高冲突 / 实验；用 `best-of-n-runner` |

同文件禁止双写。共享类型先串行。每 wave Collect 后：`git diff --name-only` 对照 ownership；越界 → 该 worker `failed`，不得进 verify。

## Forbidden & authorization

默认禁止（工人 + Lead，除非用户本轮明确授权并写入 state）：

`commit` · `merge` · `push` · `force-push` · `pr-create` · `deploy` · `publish` · `secrets-edit` · `prod-change`

```json
"authorized_actions": []
```

仅用户明确指令时由 Lead 追加。Finish 前跑 `git status`（及如有提交则 `git log origin..HEAD`），写入 evidence。

## State (`.cteam/`)

```
.cteam/
  state.json
  plan.md
  handoffs/<from>-to-<to>.md
  workers/<id>.md
  verify.md
  evidence/<stamp>.md
```

Init 时确保工作区 `.gitignore` 含 `.cteam/`（已有则跳过）。默认不提交产物。

最小 `state.json`：

```json
{
  "active": true,
  "phase": "cteam-exec",
  "mode": "balance",
  "n": 3,
  "task": "...",
  "fix_loop": 0,
  "max_fix_loops": 3,
  "isolation": "shared",
  "status": "running",
  "authorized_actions": [],
  "dry_route": {
    "n": 3,
    "mode": "balance",
    "lane": "flash",
    "model": "composer-2.5-fast",
    "tasks": ["auth-types", "login-api"],
    "isolation": "shared",
    "wave": "1/1"
  },
  "workers": [
    {"id": "w1", "subagent_type": "generalPurpose", "model": "composer-2.5-fast", "paths": ["src/a/"], "status": "pending"}
  ],
  "updated_at": "2026-09-14T14:00:00Z"
}
```

`phase`：`cteam-plan` \| `cteam-prd` \| `cteam-exec` \| `cteam-integrate` \| `cteam-verify` \| `cteam-fix` \| `done`  
`status`：`running` \| `complete` \| `failed` \| `cancelled`  
worker `status`：`pending` \| `running` \| `done` \| `failed` \| `skipped` \| `cancelled`

终态：`status=complete|failed|cancelled` 且 `phase=done`（或保留最后阶段但 status 终态；**resume 仅当 `status=running`**）。

## Evidence gate

`complete` 前必须同时有：

1. `verify.md` 且 `Gate: PASS`（CRITICAL/HIGH 清零）  
2. `evidence/<stamp>.md`：命令+退出码、criteria 无 `pending`、审查链接、`authorized_actions` 核对  
3. 无密钥原文（redact）；默认 evidence **不含** commit hash（除非已授权 `commit`）

## Lead workflow

### Fresh run

1. **Parse** grammar → n/mode/workerType/task  
2. **Init** — 写 state；gitignore `.cteam/`；TodoWrite（含未关闭 verify 项）  
3. **Plan** — 文件级子任务 + ownership + parallel groups；handoff  
4. **prd?** — 若需要  
5. **Dry route** — 展示+写入；缺字段 stop  
6. **Exec waves** — 每波并行 Task（prompts 自包含）；Collect → 更新 workers；失败分类（下表）  
7. **Integrate?** — worktree 时合流（需授权）  
8. **Verify** — **所有 mode**；优先 `multi-agent-review`；否则 prompts 三路；写 `verify.md`  
9. **Fix?** — `phase=cteam-fix`，`fix_loop++`；累计 diff 不得超出 plan paths；回 verify  
10. **Finish** — evidence + `phase=done`，`status=complete`；链 `[Name](agent-id)`

### Resume

若 `state.json` 存在且 `active=true` 且 `status=running`：

- **禁止**重写 Init/Plan/随机拆任务  
- 读最新 handoff：优先 `handoffs/*-to-<phase>.md` 按 mtime  
- 从当前 `phase` 续跑；exec 中只重派 `failed`/`pending`，`done` 跳过  
- 禁止重写 Init/Plan/任务拆分；续跑中可更新 `workers`/`phase`/`dry_route.wave`；每次写盘 bump `updated_at`

`status` 已是 `failed|cancelled|complete` → 不 resume，要求新任务或用户明确重开。

### Cancel

`active=false`，`status=cancelled`，`phase=done`；不再派新 Task；in-flight 回报只写入 handoff，**不推进 phase**；workers 标 `cancelled`；关闭 Todo。

Cancel 后 **不得**把 in-flight 结果当完成物：`shared` 下对 cancel 期间写入做 `git diff` 审计，必要时 `git checkout -- <paths>` / revert 半成品，或整体保持脏树并告知用户手工处理；**禁止** cancel 后直接 verify/complete。worktree 分支保留不删，除非用户授权清理。

### Collect 失败分类

| 类 | 处理 |
|----|------|
| 限流 / 空结果可重试 | 同波换 `fast-alt` 重派（≤2） |
| 超时 / crash | 标 `failed`；重派一次；仍失败则该子任务进 fix 或整体 `failed` |
| blockers / 越界写 | 标 `failed`；不进 verify |
| 部分成功 | 只重派未完成；全部 done 才进 integrate/verify |

## Subagent mapping

| 用户/角色 | `subagent_type` | lane |
|-----------|-----------------|------|
| `executor`（别名） | `generalPurpose`；缺失域专家时同此 | flash |
| `review`（exec 覆盖） | 仍先实现；额外派 `Code Reviewer` 作 wave 内自检，**不替代** cteam-verify | flash |
| 域实现 | `Senior Developer` / `Frontend Developer` 等；**不可用则回退 `generalPurpose`** | flash |
| 探索 | `explore` | flash |
| 隔离 | `best-of-n-runner` | flash |
| 正确性/可维护性 | `Code Reviewer` | strong / fast-alt |
| 安全 | `Security Engineer` | strong / fast-alt |
| Shell/测试 | `shell`（须用 Shell 模板 Forbidden） | flash |

## Anti-patterns

- 无视 parallel groups 一次并行全部  
- worktree 未 integrate 就 verify/complete  
- `cost` 跳过 `verify.md`  
- dry_route 未写入就 Task  
- worker prompt 依赖「见上文」  
- 跳过 verify 宣称完成  
- 本会话执行 `omc-teams` / tmux  

## Examples

```
/cteam 把登录模块补齐测试并修类型错误
/cteam 3 cost 批量修 src/components 下的 a11y 警告
/cteam 4:executor balance 按 plan.md 实现支付回调
/cteam quality 重构鉴权中间件
/cteam resume
/cteam cancel
```

## Additional resources

- Schema、self-test、红线：[reference.md](reference.md)
- Prompt 骨架（含注入防护）：[prompts.md](prompts.md)
