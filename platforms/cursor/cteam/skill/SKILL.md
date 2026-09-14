---
name: cteam
description: >-
  Cursor-native multi-agent team: frontier lead plans and verifies; cheap
  workers implement in parallel via Task/best-of-n-runner. Flash/strong lanes,
  evidence gates, handoffs under .cteam/. Use when the user says /cteam, cteam,
  Cursor team, 指挥干活, 高低模型分工, parallel workers, or wants cost-aware
  swarm execution instead of Claude Code omc-teams/team.
disable-model-invocation: true
---

> **Host: Cursor only.** Maintained under `platforms/cursor/cteam/` in the
> mb-dispatch-maintenance repo. This is **not** `mb-dispatch`, not ZCode, not
> Codex. Install only as a Cursor Agent skill.

# cteam — Cursor Team Orchestrator

Lead（当前会话）用强模型做规划/验收；工人用便宜模型并行落地。运行时只用 Cursor
自带能力：`Task`、`best-of-n-runner`、`TodoWrite`、可选 worktree。不要调用
tmux、`omc team`、Claude Code TeamCreate，也不要假装 Auto Router 已经完成编排。

灵感来源（概念层，非依赖）：`mb-dispatch` 的 flash/strong 分轨与证据门禁、
pilotfish/maestro 的「规划贵、执行便宜」、Cursor Agent Swarm 经济学、本机
`multi-agent-review` 审查门。

## Invocation

```
/cteam <task>
/cteam N <task>
/cteam cost|balance|quality <task>
/cteam N:executor|explore|review <task>
/cteam resume
/cteam cancel
```

| 参数 | 含义 | 默认 |
|------|------|------|
| `N` | 并行工人数（1–8） | 按任务图自动定，通常 2–4 |
| `cost` / `balance` / `quality` | 模型档位策略 | `balance` |
| `executor` / `explore` / `review` | 仅覆盖 **exec** 阶段工人类型 | `executor` |
| `resume` | 从 `.cteam/state.json` 未完成阶段继续 | — |
| `cancel` | 标记取消、保留 handoff | — |

## Lanes（模型分轨）

映射 Cursor Task 的 `model` 参数。Lead 会话本身由用户选模型（建议 Auto Intelligence
或明确前沿模型）；**工人不得默认 inherit**，除非用户强制。

| Lane | 用途 | 推荐 `model` | 对应 mb-dispatch |
|------|------|--------------|------------------|
| **flash** | 探索、机械改码、测跑、文档 | `composer-2.5-fast` | flash |
| **strong** | 架构裁定、安全/正确性复审、堵死验收 | `inherit` 或 `claude-opus-5-thinking-high` / `gpt-5.6-sol-medium` | strong |
| **fast-alt** | flash 限流时的备胎 | `cursor-grok-4.6-high-fast` | fallback |

### Cost modes

| Mode | plan | exec workers | verify |
|------|------|--------------|--------|
| `cost` | Lead 本地轻量拆分；可选 1× flash explore | 全部 flash | 1× flash 自检 + Lead 抽查 |
| `balance`（默认） | Lead 规划；可选 1× flash explore | 全部 flash | `multi-agent-review` 或 ≥2 路 flash/fast-alt，Lead 裁决 |
| `quality` | Lead + 可选 strong architect | flash 执行；复杂子任务可用 strong | 强制 `multi-agent-review`（强模型优先） |

规则：

1. **指挥省不得**：拆任务、定边界、验收裁决永远在 Lead（strong 意图）。
2. **Token 大头走 flash**：搜索、按计划改文件、跑测试。
3. **限流换轨**：某 flash worker 失败则改 `fast-alt` 重派，不得静默跳过。
4. **禁止**用 flash 做最终「可合并」裁决。

可用 slug 以当前 Cursor Task 列表为准；上表是策略，不是硬编码产品承诺。

## Pipeline

```
cteam-plan → cteam-prd? → cteam-exec → cteam-verify → cteam-fix? → done
```

`cteam-prd` 仅在验收标准含糊时进入。`cteam-fix` 最多 3 轮，超限 → `failed` + 证据。

### Stage duties

| Stage | 谁干 | 产出 |
|-------|------|------|
| **plan** | Lead；可选 `explore` flash | `.cteam/plan.md`、任务图、文件所有权 |
| **prd** | Lead | 验收标准列表（可测、可复现） |
| **exec** | N× `Task` 并行（flash） | 代码改动 + 每工人 `.cteam/workers/<id>.md` |
| **verify** | 审查子 Agent + Lead | `.cteam/verify.md`；门禁通过才算完成 |
| **fix** | flash/strong 按缺陷类型 | 修复后回到 verify |

### Dry route（执行前预览）

进入 `cteam-exec` 前，Lead **必须**向用户展示一行预览（不写代码）：

```
dry_route: N=3 mode=balance lane=flash model=composer-2.5-fast
tasks: [auth-types | login-api | session-tests]
isolation: shared-workdir | worktree
```

用户若已说「直接干 / 开搞」，可跳过口头确认，但仍要写入 `.cteam/state.json`。

## Isolation

| 策略 | 何时 | 怎么做 |
|------|------|--------|
| **shared**（默认） | 子任务文件不重叠 | 同 worktree；计划里写死 path ownership |
| **worktree** | 高冲突风险、实验性改动 | `Task` + `subagent_type: best-of-n-runner`，一工人一分支 |

冲突规则：两个 worker 不得写同一文件。共享类型/配置先由 Lead 或 worker-0 完成，再并行。

## State & artifacts

全部落在仓库（或工作区）`.cteam/`（可 gitignore；需要审计时再提交）：

```
.cteam/
  state.json          # 阶段、mode、N、loop、状态
  plan.md
  handoffs/<stage>.md
  workers/<id>.md
  verify.md
  evidence/<stamp>.md
```

`state.json` 最小字段：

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
  "status": "running"
}
```

`status`: `running` | `complete` | `failed` | `cancelled`。

## Evidence gate（借鉴 mb-dispatch）

完成声明前必须有**可复现证据**，禁止用「看起来 PASS」或口头清单替代：

1. 实际执行的命令 + 退出码/摘要  
2. 关键文件路径（或 commit hash，若已提交）  
3. 验收标准逐条对应：`pass` / `fail` / `pending`（有 pending 不得 `complete`）  
4. verify 阶段独立审查结论（可链到 `multi-agent-review` 报告）

合并、推送、发布、改密钥、动生产：**默认禁止**；仅当用户本轮明确授权。

## Lead workflow（逐步执行）

1. **Parse** — 抽出 N、mode、worker 类型、task；`resume`/`cancel` 走特殊路径。  
2. **Init** — 写 `.cteam/state.json`；`TodoWrite` 建阶段级 TODO。  
3. **Plan** — 拆成文件/模块级子任务；写 `plan.md` + handoff。  
4. **Dry route** — 记录预览；需要时征求确认。  
5. **Exec** — **同一条消息里并行**启动 N 个 `Task`（见 [prompts.md](prompts.md)）。每个 prompt 必须自包含：目标、允许路径、禁止路径、验收命令、回报格式。  
6. **Collect** — 读 worker 回报；更新 TODO；写 `workers/*.md`。  
7. **Verify** — `balance`/`quality` 触发审查（优先复用技能 `multi-agent-review`）；写 `verify.md`。  
8. **Fix loop** — 失败则派 flash/strong 修，`fix_loop++`，回到 verify。  
9. **Finish** — 证据齐全 → `status=complete`；向用户给短摘要 + `.cteam/` 路径。用 `[Name](agent-id)` 链到子 Agent。

### Resume / Cancel

- **resume**：读 `state.json` + 最新 handoff，从非终态 `phase` 继续；不要重新随机拆任务。  
- **cancel**：`active=false`，`status=cancelled`；保留 handoffs；尽量不再派新 worker。

## Subagent mapping

| 角色 | `subagent_type` | lane |
|------|-----------------|------|
| 探索 | `explore` | flash |
| 实现 | `generalPurpose` 或 `Senior Developer` / `Frontend Developer` 等按域 | flash |
| 隔离实验 | `best-of-n-runner` | flash |
| 正确性/可维护性审查 | `Code Reviewer` | strong 或 fast-alt |
| 安全审查 | `Security Engineer` | strong 或 fast-alt |
| Shell/测试 | `shell` | flash |

不要为 cteam 再发明 Claude Code 专属 agent 名（`executor` 只是用户参数别名 → 映射到上表）。

## Anti-patterns

- 全程一个强模型又规划又改几千行 → 违背 cteam  
- Worker prompt 依赖「见主会话上文」→ 子 Agent 看不到，必须内联上下文  
- 无 path ownership 的并行写 → 必撞车  
- 跳过 verify 宣称完成  
- 把 OMC/`omc-teams` 指令粘进 Cursor 当可执行步骤  

## Examples

```
/cteam 把登录模块补齐测试并修类型错误
/cteam 3 cost 批量修 src/components 下的 a11y 警告
/cteam 4:executor balance 按 plan.md 实现支付回调
/cteam quality 重构鉴权中间件（要强审查）
/cteam resume
```

## Additional resources

- 状态字段、handoff 模板、验收表：[reference.md](reference.md)
- Worker / 审查 prompt 骨架：[prompts.md](prompts.md)
