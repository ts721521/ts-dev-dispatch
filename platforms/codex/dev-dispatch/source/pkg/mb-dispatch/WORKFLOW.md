# dev-dispatch 项目工作流程

本文件是 `ts-dev-dispatch` 生成现场的内部工作说明，不是另一个公开技能入口。先在目标仓库运行 `anyinit.py ensure` 定位项目工人根与脚本目录，不得从源码模板目录直接派工。

巡检、独立审查、`accept` 收口和常见异常处置的完整操作手册见同目录 `PATROL-PLAYBOOK.md`。接手前应同时阅读项目仓库 `AGENTS.md`、`HANDOFF.md` 与 Gitea 工单实际状态。

## 1. 启动核对与角色职责

1. 先运行 `model_check.py` 核对当前通道（`magpie` 或 `openai`）、本机可见模型目录与全局配置；不在任务会话中爬官网或自行改写技能源码与全局配置。若配置型号不在本机可见目录，提示用户打开绿色配置程序（`TS-Dispatch-Config.exe` 或 `python config_ui.py`）调整。
2. 在本项目脚本目录读取当前模式与协调职责：
   - `python spawn.py mode show`
   - `python codex_runtime.py role-prompt --role coordinator --mode <当前模式>`
3. 协调席负责澄清边界、派单、验收与合并；执行席负责有界实现；复杂席负责跨模块与疑难根因；审查席从全新只读会话独立核查代码差异与验证证据。清晰小改直接完成，不为凑流程拆席。

## 2. 模式与路由规则

配置全局位于 Codex 目录下的 `dispatch.json`、`dispatch-mode.json` 与 `dispatch-presets.json`：
- **通道自动识别**：随 `~/.codex/config.toml` 的 `model_provider`（如 `magpie` 网关或 `openai` 直连）或配置界面显式指定生效；不读取 `.zcode`，无工作日午后峰时停派限制。
- **四种模式**：
  - **A `tier`**：按 T0/T1/T2/T3 难度使用 快速 / 主力 / 强模型 分级（默认推荐）。
  - **B `flash-all`**：执行优先快速模型，独立审查使用主力/强模型。
  - **C `flash-everything`**：全角色优先快速模型，确诊能力瓶颈时可显式 `--escalate`。
  - **D `single-model`**：执行固定使用 `single_model`，审查默认跟随 `single_model`（也可在方案编辑区为审查单独指定强审模型）；忽略 `--escalate` 与临时 `--model`。
- **升档与思考对齐**：返工次数或网络/环境故障不自动升档；确诊能力不足时加 `--escalate` 按配置的“快→主力→强”三级台阶升档。`--thought auto` 与省略相同，自动对齐目标模型实际支持的思考档位。

## 3. 常用命令（在本项目脚本目录执行）

- `python api.py board`：查看工单看板；`python api.py comments <issue>`：读取工单评论。
- `python config_ui.py`（或直接运行独立绿色程序 `TS-Dispatch-Config.exe`）：可视化切换 A/B/C/D 方案、选择 Magpie / OpenAI 模型、管理个人方案与角色提示词。
- `python spawn.py mode show` / `python spawn.py mode set tier|flash-all|flash-everything|single-model`：查看或切换全局模式。
- `python codex_runtime.py config show` / `python codex_runtime.py config set ...`：命令行查看或修改模型配置。
- `python spawn.py <issue> --dry-run`：预检分支、角色、模型、通道与提示词规模。
- `python spawn.py <issue>`：启动执行席；`--rework <反馈文件>`：带审查反馈返工（同通道自动续接会话，跨通道自动新起会话防冲突）。
- `python spawn.py review <issue>`：启动全新会话独立审查（高敏工具链改动支持 `--dual` 异构双审）；`python spawn.py status [issue]`：查看运行状态。
- `python api.py accept <issue> <head> <title> <review正文>`：通过机械门禁与指纹核验后合并收口。
- `python patrol.py digest`：按需汇总进展（定时巡检仅在用户明确要求无人值守时启用）。

## 4. 研发纪律与安全收口

- **先查证后动手**：遇到底层机制、接口契约、字段语义或领域格式不明时，按“项目 `AGENTS.md` / `knowledge/` → `kb-access` 知识库通道 → 官方文档/源码与反编译证据 → 受控实验”顺序查证并附 `file:line` 锚点，禁止盲目试错。
- **比例化验证与审查**：验证范围与改动风险相称；审稿按实际改动复杂度聚焦正确性、回归风险与真实门禁输出，仅在涉及领域黑盒或逆向时核查逆向闭环。
- **合并后清理**：确认分支已合入目标分支、临时工作树干净、未锁定、无活跃任务且非主工作树后，执行 `git worktree remove <exact-path>`、`git worktree prune` 与 `git branch -d <branch>`；任一条件不满足则保留并如实说明原因。
