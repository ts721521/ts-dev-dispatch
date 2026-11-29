---
name: ts-dev-dispatch
description: 在 Codex 中为当前 Git 项目接续工单、派单、独立审查、合并和清理。通用开发调度，支持 Magpie 网关模型与 OpenAI 直连，适用于包括 ModelBridge 在内的各项目。
metadata:
  platform: codex
  version: 0.1.0-dev.28
---

# TS-dev-dispatch 通用开发调度

本技能通过 Codex CLI 驱动多角色开发与独立审查，自动适配本机 **Magpie 网关（`magpie`）** 或 **OpenAI 直连（`openai`）** 通道；不读取 ZCode 配置，也不拷贝凭据。

## 1. 快速启用与核对

1. **检查本机模型目录（只读）**：
   ```bash
   python <本技能目录>/model_check.py
   ```
   确认当前生效通道（`magpie` 或 `openai`）、可见模型目录及全局配置状态。
   - **不要在业务会话中联网抓取官网模型表或自行改写技能源码/全局配置**；若配置中的模型不在当前本机可见目录，如实报告并提示用户通过配置程序（`TS-Dispatch-Config.exe` 或 `python config_ui.py`）调整。
2. **初始化当前项目现场**：
   在目标 Git 产品仓库中运行：
   ```bash
   python <本技能目录>/anyinit.py ensure
   ```
   从输出读取项目工人根 `~/mcw/<project>-<hash>` 与脚本目录，再按 `<工人根>/skill/mb-dispatch/WORKFLOW.md` 执行。现场 `skill/` 是生成物，不要手工修改。
3. **加载协调者职责**：
   每次开始新调度，在项目脚本目录运行：
   ```bash
   python spawn.py mode show
   python codex_runtime.py role-prompt --role coordinator --mode <当前模式>
   ```
   `worker`、`complex`、`reviewer` 的职责提示词由 `spawn.py` 自动注入任务卡。

## 2. 模式与模型路由（Magpie & OpenAI）

全局配置保存在 Codex 目录（默认 `~/.codex`，或 `CODEX_HOME`）：
- 模型与角色配置：`dispatch.json`
- 当前激活模式：`dispatch-mode.json`
- 个人方案库：`dispatch-presets.json`

当本机 `~/.codex/config.toml` 连接了 Magpie（`model_provider = "magpie"`）或在配置中指定 `magpie` 时，推荐三档默认对应 Magpie 路由分组：
- 快速模型：`mac/group/coding-fast`
- 主力模型：`mac/group/coding-main`
- 强模型：`mac/group/coding-deep`
（也可在配置程序中自由选择 `magpie-models.json` 中的任意具体模型，思考强度按模型支持档位自动对齐。）
当使用 OpenAI 直连时，默认对应 `gpt-6-luna` / `gpt-6.1-sol` / `gpt-6-astra`。

| 模式 | 执行路由 | 协调 / 独立审查路由 | 能力升档（`--escalate`） |
|---|---|---|---|
| **A `tier`**（推荐） | T0 快速/low；T1 主力/medium；T2 主力/high；T3 强模型/high | 协调 主力/medium；普通审查 主力/medium（T2 high），T3 强模型/high | 按 快→主力→强 台阶升档 |
| **B `flash-all`** | 快速模型（T0 low，其余 medium） | 协调 主力/medium；普通审查 主力/high，T3 强模型/high | 按 快→主力→强 台阶升档 |
| **C `flash-everything`** | 快速模型（T0 low，其余 medium） | 协调 快速/medium；审查 快速/medium（T2/T3 high） | 按 快→主力→强 台阶升档 |
| **D `single-model`** | 固定使用 `single_model` | 默认跟随 `single_model`；审查也可在方案中单独指定强审模型 | 不自动换模型 |

主会话自身的模型和思考强度由当前 Codex 会话设置决定，脚本不会篡改运行中的主会话。

## 3. 核心调度原则

- **小事直接做，大事严分工**：边界清晰的小改动直接完成，不为凑角色拆多 Agent；复杂根因/架构问题直接标 `T3`。
- **先查证后动手**：遇到底层机制、接口契约或专用格式不明时，先查项目 `AGENTS.md`、`knowledge/` 与 `kb-access` 通道，再查官方文档或反编译证据，禁止盲目试错代替查证。
- **执行与独立审查分离**：审查始终使用全新独立会话，绑定冻结提交与 `diff-sha256` 指纹；返工次数、网络或环境报错不自动触发模型升档，仅在确诊能力瓶颈时显式 `--escalate`。
- **安全收口**：仅对已确认合并、干净、未锁定且无活跃任务的临时工作树执行 `git worktree remove` 与 `git branch -d`，严禁强删。

完整安装、升级、回滚说明见维护仓 `docs/CODEX-INSTALL.md`；无人值守巡检与异常收口手册见 `pkg/mb-dispatch/PATROL-PLAYBOOK.md`；历史版本演进见维护仓 `CHANGELOG.md`。
