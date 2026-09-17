---
name: mb-dispatch
description: Codex 多会话开发调度。接续 Gitea 工单、分配执行与独立审查、合并并清理工作树；使用 Codex 模型。
metadata:
  platform: codex
---

# Codex 调度席

本文件在安装树内是模板。先运行上层 mb-dispatch-any/anyinit.py ensure，从其输出定位当前项目的技能卷；不得从模板目录直接派工。

读项目 AGENTS.md、最近交接记录和 Gitea 工单/评论，以仓库与工单的实际状态决定下一步。任何具备项目上下文的 AI 都能接续，不依赖某个主对话。

## 角色与模式

协调席负责澄清、拆分边界、派单、验收与合并；执行席负责有界实现；复杂席负责难题与根因；审查席从新会话独立核查实现及验证结果。简单修改不为凑角色额外派人。

A 分级、B 快速执行/强审查、C 全快速但可返工升级、D 固定单模型。
配置全局位于 Codex 目录的 dispatch.json 和 dispatch-mode.json，由脚本读取。D 的全部子任务和审查使用 single_model，禁止自动升级或通过 --model 偷换。主会话模型取决于 Codex 当前任务设置，脚本无法改变它；不把“子任务单模型”冒充“主会话也已切换”。

默认模型来自 Codex 配置，模型名必须是 Codex 支持的模型；不读取 .zcode，不调用 zcode.cjs，不使用 GLM 池轮换、峰时计费暂停或 ZCode 额度探测。

## 工作命令

在本项目脚本目录执行：

- python api.py board：读取看板；python api.py comments <issue>：读取进展。
- python spawn.py mode show / mode set tier|flash-all|flash-everything|single-model：全局模式。
- python codex_runtime.py config show / config set --single-model <模型>：全局模型。
- python spawn.py <issue> --dry-run：检查项目、分支、角色、模型和 Codex 执行通道。
- python spawn.py <issue>：启动 Codex 执行席；--rework <反馈文件>：按记录的 Codex thread ID 续跑。
- python spawn.py review <issue>：新会话审查；python spawn.py status <issue>：状态。
- python api.py accept <issue> <head> <title> <review正文>：按工具要求验收并合并。
- python patrol.py digest：按需检查进展。定时巡检只在用户要求无人值守时启用。

Codex 使用自己的 CLI 登录态，权限遵循其 workspace-write 设置。启动失败要返回具体原因，不得换成 ZCode、搬运供应商密钥或自动放宽权限。

## 开发与收口

派工给出目标、文件 ownership、验收和必要上下文。遇到不明底层先查项目知识与 s3d-knowledge-corpus 的相关条目；需要逆向时遵守项目授权范围，验证后的发现按知识库约定回写。不要无差别载入全部知识库。

验证与改动风险相称。工作树、构建结果、提交和审查反馈记录在工单中；失败保留可接续的真实状态，不能把 precheck 通过当成模型执行已成功。额度查看使用 Codex 自己的界面或工具，不展示 GLM 额度假数据。

合并前验证目标提交和必要结果，合并后确认 HEAD 可达目标分支、临时工作树干净/未锁定/无活跃任务且非主/当前工作树，使用 git worktree remove <exact-path>、git worktree prune 和 git branch -d <branch>。任一条件不满足则保留并报告原因。不使用强制删除或 git clean。
