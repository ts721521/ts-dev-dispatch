# dev-dispatch 项目工作流程

本文件是 `ts-dev-dispatch` 生成现场的内部工作说明，不是另一个公开技能入口。先在目标仓库运行 **`python <技能目录>/anyinit.py ready`** 完成四合一核验与点火就绪，不得从源码模板目录直接派工。

巡检、独立审查、`accept` 收口和异常处置的详细规程见同目录 `PATROL-PLAYBOOK.md`。接手前应同时阅读项目仓库 `AGENTS.md`、`HANDOFF.md`（若有）及实际任务看板。

## 1. 一键点火与角色边界

1. **四合一快速点火**：
   ```bash
   python <技能目录>/anyinit.py ready
   ```
   一次性自动核验本机模型目录（`magpie` 网关或 `openai` 直连）、刷新隔离现场 `~/mcw/<project>-<hash>`、读取当前模式与编排自动化开关，并输出当前模式的协调者职责守则。若提示模型不在可见目录，引导用户打开可视化配置中心（Windows 双击 `TS-Dispatch-Config.exe`，macOS 双击 `TS-Dispatch-Config.command`，或运行 `anyinit.py config`）调整，绝不在业务会话中联网抓表或改写技能源码。后台巡检采用跨平台随派随起纯 Python 管家（空闲 15 分钟自动退出），无需注册系统计划任务。
2. **角色分工**：协调席负责澄清边界、派单、终裁与合并；执行席负责有界实现；复杂席负责跨模块与疑难根因（`T3`）；审查席从全新只读会话独立核查代码差异与验证证据。**单文件几分钟可完成的清晰小改直接在主会话完成，不为凑流程拆席。**

## 2. 双轨编排流水线（在本项目脚本目录执行）

### 轨道 A：远端工单编排（适用于已配 Gitea 远端的仓库）
- `python api.py board` / `python api.py comments <issue>`：查看工单看板与最新评论。
- `python spawn.py <issue> [--dry-run] [--rework <反馈文件>] [--escalate] [--auto-review | --no-auto-review]`：拉起隔离工作树执行席。
  - **自动串联（`auto_review` 默认开启）**：执行席贴完交付回执退出后，后台自动流转 `S-审查`、运行 `precheck.py` 机械预检并拉起全新独立双盲审查席（`review`），无需等待人工轮询或 20 分钟定时任务。
- `python spawn.py review <issue> [--dual]`：手动拉起或补派全新独立审查席（高敏工具链改动支持 `--dual` 异构双审）。
- `python api.py accept <issue> <head> <title> <review正文>`：通过机械预检与 `diff-sha256` 指纹核验后自动合并收口并清理终态。

### 轨道 B：免开单本地任务卡编排（适用于无 Gitea 远端或本地快速并行拆解）
- `python local_task.py create --title "<标题>" [--tier T0|T1|T2|T3] --goal "<目标>" [--files "<范围>"] [--acceptance "<验收判据>"]`：在本地现场创建任务卡（如 `L1`），无需远端建单。
- `python local_task.py spawn <卡号> [--rework <反馈文件>] [--escalate]`：拉起隔离工作树执行席；`auto_review` 开启时完工自动运行基础门禁并拉起遮蔽原卡答案的独立双盲审查席。
- `python local_task.py board` / `python local_task.py review <卡号>`：查看本地任务卡看板或手动触发独立双盲审查。
- `python local_task.py accept <卡号> [--target-branch <分支>]`：校验审查报告 `ACCEPT` 结论与当前分支 `diff-sha256` 指纹一致、跑通通用基础四门后，安全合入主分支并自动卸载临时工作树与分支。

## 3. 模式、路由与门禁智能分级

全局配置位于 `~/.codex/` 下的 `dispatch.json`、`dispatch-mode.json`、`dispatch-presets.json`（推荐通过 **`TS-Dispatch-Config.exe`** 可视化管理，支持 **9 套精选模型组合 + 1 套实验组合 `neon-orchestrator`** 与 **A/B/C/D 阵型**自由搭配；实验组合未设为默认）：
- **A `tier`（阶梯精研）**：按 `T0`–`T3` 难度分级选快速 / 主力 / 强模型（`T2/T3` 审查走强模型）。
- **B `flash-all`（黄金三角）**：执行走 `fast`（`coding-fast`）、协调走 `standard`（`coding-main`）、全部独立审查走 `strong`（`coding-deep`）。
- **C `flash-everything`（极速试验）**：全角色优先快速模型，确诊能力瓶颈时显式 `--escalate` 按“快→主力→强”升档。
- **D `single-model`（固定单模型）**：全角色默认统一使用 `single_model`（可单独覆盖跨家族强审查模型），不自动换模型。
- **快速查/切多模型组合**：`python spawn.py combos` 查看本机可用组合，或 `python codex_runtime.py config set --combo magpie-triangle`（如 `cross-claude-gpt`、`cross-gpt-claude`、`cn-speed-deep-guard`、`million-context` 等）。
- **预检门禁分级（`gate_profile`）**：
  - `auto`（默认）：同时存在 `knowledge/` 与 `tools/check_gate.py` 的重型知识库项目自动启用 `strict` 全量十一门；普通仓库自动使用 `standard` 通用门禁（diff/提交数、语法/ruff、密扫、`diff-sha256` 绑定、合流探针、`file:line` 锚可解析性），不因缺少 3D 截图或知识库条文误报阻断。可通过仓库 `.codex-dispatch.json` 或配置中心显式设定 `standard` / `strict`。

## 4. 研发纪律与安全收口

- **先查证后动手**：底层机制、接口契约或领域格式不明时，按“项目 `AGENTS.md` / 文档 / `knowledge/` → `kb-access` → 官方文档/源码与反编译证据 → 受控实验”顺序查证并附 `file:line` 锚点，禁止盲目试错。
- **安全清理**：确认分支已合入目标分支、临时工作树干净、未锁定、无活跃任务且非主工作树后，执行 `git worktree remove <exact-path>`、`git worktree prune` 与 `git branch -d <branch>`；任一条件不满足则保留并如实说明原因。
