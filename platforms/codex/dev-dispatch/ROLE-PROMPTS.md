# 角色提示词设计依据

默认文本唯一来源：`source/pkg/mb-dispatch/scripts/codex_runtime.py` 的 `DEFAULT_ROLE_PROMPTS`。它们由当前模式的配置读取，协调者通过 `role-prompt` 加载，执行/复杂任务/审查经 `spawn` 注入。用户非空自定义文本优先；升级不重写用户配置。

## 上游参考（2026-09-24 核对）

以下仓库均为 MIT；本项目提炼原则后自行编写中文职责，没有复制整段角色提示词。星数是检索当日 GitHub API 观察值，仅表示关注度，不证明效果。

| 来源 | 当日星数 | 采用的原则 |
|---|---:|---|
| [Agency Agents](https://github.com/msitarzewski/agency-agents/blob/053ddbbf392a1688fc7043d81529f47ef2cf86c8/specialized/agents-orchestrator.md) | 154,391 | 明确交接、按证据推进、具体问题反馈 |
| [VoltAgent Subagents](https://github.com/VoltAgent/awesome-claude-code-subagents/blob/82b73821baa7a911d5b14cfb6da238b7f0db6b42/categories/09-meta-orchestration/multi-agent-coordinator.md) | 25,288 | 真实能力边界、共享文件单一责任人、按依赖选择并行方式 |
| [Superpowers](https://github.com/obra/superpowers/blob/5bf4e78011075bcfc0dc295f0724994cd123ee71/skills/subagent-driven-development/SKILL.md) | 290,731 | 有界任务简报、独立审查、按目标核验实际差异与运行证据 |

## 本地适配

- 协调：理解项目、接续工单、提供必要上下文与归属；小事直接做，不为凑角色拆任务。
- 执行：最小修改、保护他人改动、针对性验证，报告真实结果和缺口。
- 复杂任务：可证伪假设、最小复现、授权逆向、根因修复与受影响边界验证。
- 审查：需求与质量分开判断；具体位置、影响、证据、最小修正；风格偏好不阻塞。
- 四种角色均知道项目背景和知识检索职责，按问题检索 `s3d-knowledge-corpus`，核对来源/版本/条件。协调者负责将经过确认、可复用、无秘密的发现按库规则写回，避免多角色同时写库；知识库不可用或权限不足时如实报告影响，不伪造检索或写回。
- 未知底层机制需要的是有问题边界的授权逆向/实验，不是所有任务默认启动逆向流程。

当前用户指定的知识库是 [s3d-knowledge-corpus](http://192.168.3.2:8418/tianshuai/s3d-knowledge-corpus)。运行任务从项目说明或任务上下文取得位置，不把内网地址硬编码到需要迁移的通用提示词，也不能将其误当成正在开发的产品仓库。

不引入上游完整阶段流水线、固定重试次数、通用覆盖率阈值、截图门禁、每任务额外账本或强制架构评审。角色文本不取代项目规则和用户授权；模型/思考强度仍由现有路由配置决定。
