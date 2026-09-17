---
name: dev-dispatch
description: 在 Codex 中为当前 Git 项目接续工单、派单、独立审查、合并和清理。通用开发调度，使用 Codex 模型，支持包括 ModelBridge 在内的项目。
metadata:
  platform: codex
  version: 0.1.0-dev.4
---

# dev-dispatch 通用开发调度

本技能只启动 Codex，模型和登录态由 Codex 提供。不得读取 ZCode 配置、调用 ZCode CLI 或把供应商池作为 Codex 的模型来源。

在目标仓库运行本技能目录内的初始化器：
python <本技能目录>/anyinit.py ensure

读取输出的项目名、仓库路径和脚本目录，再读取 <工人根>/skill/mb-dispatch/WORKFLOW.md。内部工作说明不是第二个技能入口，模板目录不是可执行的项目现场。
工人根为 ~/mcw/<project>-<hash>，与其他平台隔离。已有现场和未完成分支保持原样；首次切换平台先核查 Gitea 工单和已有分支，避免重复派工。

模型配置：~/.codex/dispatch.json。
模式配置：~/.codex/dispatch-mode.json。
设置了 CODEX_HOME 时使用该目录。两份配置全局生效，不读取仓库内的模型或模式覆盖，不改变已启动的任务。

| 模式 | 执行 | 协调/审查 | 返工升级 |
|---|---|---|---|
| A tier | 按任务难度选择 Codex 快/强模型 | 强模型 | 按难度 |
| B flash-all | Codex 快模型 | 强模型 | 允许强模型 |
| C flash-everything | Codex 快模型 | 快模型 | 允许强模型 |
| D single-model | 选定的 Codex 单模型 | 同一模型 | 不自动换模型 |

这里的 flash 是旧模式标识，应称“快速模型”，不意味着 DeepSeek/GLM。
单模型仍保留协调、执行、复杂任务和独立审查角色。审查使用新会话，不复用编写者上下文。
主会话模型由 Codex 当前任务设置决定；脚本不能把已运行的主会话切换成另一模型。若 D 模式配置与主会话不同，应如实提示此差异。

从输出的项目脚本目录使用：

- python spawn.py mode show 或 python spawn.py mode set single-model
- python codex_runtime.py config show
- python codex_runtime.py config set --fast-model <Codex模型> --strong-model <Codex模型> --single-model <Codex模型>

无需为改模型重新生成项目技能。缺省单模型读取 Codex 的默认模型；失效配置明确报错，不回退到另一个平台。
项目元信息（例如 product_labels/project_label）可放在 ~/.codex/dispatch/site.json 或仓库 .codex-dispatch.json，它们不能覆盖全局模型选择。

工单不绑定主对话或某个 AI。新会话先读取 Gitea 工单、评论、分支和项目账本后再接续。收口只清理已验证合并、干净、无活跃任务的临时工作树，使用 git worktree remove 和 git branch -d，不强删。

所有项目均使用上述入口，包括 s3d-e3d-modelbridge。项目知识库、构建、真机验收等特殊要求读取项目 AGENTS.md 和相关文档，不把项目专属规则复制成通用限制。

mb-dispatch 名称留给 ModelBridge 原有项目专属技能；dev-dispatch 不调用或覆盖它，也不导入它的模型、运行状态或巡检任务。已有专属任务仍按原状态接续，新派工前核对工单和分支，避免重复执行。旧 mb-dispatch-any 已由本入口接替。
