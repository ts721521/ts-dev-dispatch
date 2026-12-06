---
name: ts-dev-dispatch
description: 多角色开发调度与双盲独立审查技能（支持 Magpie 网关与 OpenAI 直连，兼容 Gitea 工单与免开单本地任务卡双轨编排）。仅在接续/派发工单、多模块并行分工、需独立双盲审查把关、长任务后台推进或无人值守巡检时触发；单文件几分钟可完成的简单修改直接在当前会话完成，不启用本技能。
metadata:
  platform: codex
  version: 0.1.0-dev.45

---

# TS-dev-dispatch 通用开发调度与双盲编排

本技能通过 Codex CLI 驱动「执行开发 → 机械预检 → 全新独立双盲审查 → 安全合入收口」闭环，自动适配本机 **Magpie 本地网关** 或 **OpenAI 直连** 通道；不读取 ZCode 配置，也不拷贝凭据。

## 0. 自动触发红绿灯（何时用 / 何时不用）

- **应当启用**：
  1. 处理或接续 Gitea 工单（看板分流、派工、返工、独立审查、合并收口）；
  2. 用户要求将复杂需求拆解给多个隔离分支并行推进，或要求“做完找独立审查把关”；
  3. 跨模块疑难故障（`T3`）、后台长耗时任务或无人值守定时巡检。
- **不要滥用**：
  - 单文件、边界一目了然、几分钟内即可直接改完并跑通测试的随手小改，**直接在主会话完成**，不要拉起整套调度流水线空耗准备轮次。

## 0.5 谁是协调者、模型从哪来

- **调用本技能的当前主对话就是唯一协调者**（Antigravity、Claude Code、Codex 等宿主均如此）。技能只拉起执行席和审查席，不另起协调者；配置里的“协调”档位仅在纯命令行主窗口时使用。
- **启用派工后，写代码、复杂攻坚和独立审查只走本技能**：经 `spawn.py` / `local_task.py` 派给配置好的模型档位，这样执行与审查模型来自配置的异构池，并经过预检门禁与 `diff-sha256` 指纹绑定。不值得启用派工的随手小改（见上方第 0 节）仍由主对话直接完成。
- **不要用宿主自带的写码分身或子代理改代码、做审查**，否则会绕开门禁，且与本技能争用同一批分支。宿主自带助手只做不改代码的事：只读查阅资料、用浏览器打开页面验收界面。

## 1. 一键点火启动（四合一入口）

进入目标 Git 仓库后，只需运行一条命令即可一次性完成「模型目录核验 + 项目隔离现场铺设 + 读取当前模式与编排开关 + 输出协调者职责守则」：

```bash
python <本技能目录>/anyinit.py ready
```

- **禁止在业务会话中联网抓取官网模型表或自行改写技能源码/全局配置**；若提示模型不在当前可见目录，引导用户打开可视化配置中心：Windows 双击桌面 `TS-Dispatch-Config-v<版本号>.exe`（没有局域网发布中心的机器会放 `TS-Dispatch-Config.cmd`），macOS 双击桌面 `TS-Dispatch-Config.command`；任何平台都可直接运行 `python <本技能目录>/anyinit.py config`。桌面入口在首次 `ready` / `ensure` 时自动放置。
- **发行版自动更新**：首次安装支持此功能的版本后，`ready` 自动检查可信 GitHub Release（离线回退局域网发布目录），校验发行包摘要后使用官方安装器；`check-update` 只查询，`upgrade` 显式升级，`TS_DISPATCH_AUTO_UPDATE=off` 关闭自动检查。GitHub 私有仓需客户端已有 `gh` 登录态，失败保留现有技能。
- **跨平台按需巡检管家**：派单后自动在后台拉起当前项目唯一的纯 Python 巡检管家（无需 Windows `schtasks` 或 macOS `launchd`），连续空闲 15 分钟自动退出；随时可用 `anyinit.py status / start / stop` 查看或启停。
- 现场 `<工人根>/skill/mb-dispatch/` 是生成物。`ready` 只新建或复用已有现场；技能自动更新不改既有现场。任务结束后停止巡检，再显式运行 `ensure` 刷新项目脚本，切勿手工修改。
- **局域网集中 AI 复盘账本**：底层执行、预检门禁、独立盲审与合入收口均零 Token 无感落盘脱敏指标，并按机器名增量同步至局域网共享中心 `09_使用统计/machines/<machine>.jsonl`。对技能做集中复盘优化时，直接运行 `python <脚本目录>/dispatch_telemetry.py digest --scope lan` 获取跨机器成功率、返工率、门禁热点与异常处方。
- 如需单步排障，仍可分别运行 `model_check.py`、`anyinit.py ensure`、`spawn.py mode show`。

## 2. 双轨编排流水线（远端工单 & 免开单本地任务卡）

根据当前仓库形态与任务性质选择对应轨道（`<脚本目录>` 由 `anyinit.py ready` 输出，位于 `~/mcw/<project>-<hash>/skill/mb-dispatch/scripts`）：

| 编排轨道 | 适用场景 | 核心命令（在 `<脚本目录>` 下运行） | 自动串联（`auto_review`） |
|---|---|---|---|
| **轨道 1：远端工单模式** | 有 Gitea 远端的正式迭代、多人/多席协同、无人值守巡检 | 看板：`python api.py board`<br>派工：`python spawn.py <工单号>`<br>审查：`python spawn.py review <工单号>`<br>收口：`python api.py accept <工单号> <分支> <标题> <结论>` | 默认开启：工人贴完交付回执退出后，自动运行 `precheck.py` 并拉起全新独立审查席 |
| **轨道 2：本地任务卡模式** | 无 Gitea 远端仓库、纯本地开发、不想去远端建单的快速拆解与双盲把关 | 建卡：`python local_task.py create --title "..." --goal "..." --acceptance "..."`<br>派工：`python local_task.py spawn <卡号>`<br>看板：`python local_task.py board`<br>收口：`python local_task.py accept <卡号>` | 默认开启：工人在隔离工作树提交完成后，自动冻结 `diff-sha256` 并拉起遮蔽答案的独立双盲审查席 |

## 3. 模式、模型路由与门禁智能分级

全局配置保存在 `~/.codex`（或 `CODEX_HOME`）下的 `dispatch.json`、`dispatch-mode.json`、`dispatch-presets.json`，可通过 **`TS-Dispatch-Config.exe`** 一键管理：

- **Magpie 黄金三分组与 9 套精选 + 1 套实验模型组合**：全局默认为 `mac/group/coding-fast`（快工干活）/ `mac/group/coding-main`（组织协调与复杂把关）/ `mac/group/coding-deep`（强审）；同时内置 9 套跨家族与分场景精选模型组合（含 Claude 写码+GPT 盲审、GPT 写码+Opus 深审、DeepSeek+GLM 高吞吐、1M 大窗重构、零额度演练等），以及 1 套标注为「实验组合」的 `neon-orchestrator`（Gemini 4 Neon 只坐协调席，GPT-6.2 Sol 快工、GPT-6.2 Astra 盲审；未设为默认），可通过 `TS-Dispatch-Config.exe`、`spawn.py combos` 或 `codex_runtime.py config set --combo <id>` 与 A/B/C/D 自由搭配。
- **A / B / C / D 四种调度方案**：
  - **A `tier`（阶梯精研）**：按 `T0`–`T3` 难度分级选快/主力/强模型（`T0/T1` 审走主力、`T2/T3` 审走强模型）；
  - **B `flash-all`（黄金三角默认）**：`fast` 快工隔离写码、`standard`（`coding-main`）统筹协调、`strong`（`coding-deep`）全量深度独立审查；
  - **C `flash-everything`（极速试验）**：全角色优先快速模型，确诊能力瓶颈时显式 `--escalate` 按“快→主力→强”升档；
  - **D `single-model`（固定单模型）**：全角色默认统一使用 `single_model`（跨家族组合仍支持单独指定强审查模型），不自动换模型。
- **收口预检门禁分级（`gate_profile`）**：
  - `auto`（默认）：同时包含 `knowledge/` 与 `tools/check_gate.py` 的重型知识库项目自动启用 `strict` 全量十一门；普通仓库自动启用 `standard` 通用门禁（语法/ruff、密扫、`diff-sha256` 指纹绑定、主干合流探针、`file:line` 锚点核验），不因缺少 3D 截图或知识库条文误报红项。也可在仓库 `.codex-dispatch.json` 或配置中心显式指定 `standard` / `strict`。

## 4. 核心研发与安全红线

- **先查证后动手**：底层机制或接口不明时，先查项目 `AGENTS.md`、文档与知识库，禁止盲目试错；返工次数或环境故障不自动升档模型。
- **真双盲与指纹防篡改**：独立审查始终使用全新会话并遮蔽原卡验收答案，收口前强制校验当前分支 `diff-sha256` 与审查报告一致。
- **安全收口**：仅对确认已合入、干净、未锁定且无活跃任务的非主工作树执行 `git worktree remove` 与 `git branch -d`，严禁强制删除。

完整安装回滚说明见维护仓 `docs/CODEX-INSTALL.md`；生成现场操作细节见 `<工人根>/skill/mb-dispatch/WORKFLOW.md` 与 `PATROL-PLAYBOOK.md`。

## 安装与使用异常自动提单（AI Trial Auto-Feedback）

任何 AI 在安装、初始化（`anyinit.py`）、打开配置中心或执行派单/审查过程中，如发现本技能脚本自身存在报错、跨平台兼容缺陷或流程卡点，**须自动执行内置脚本提交详细故障 Issue**。只去掉账户、密码、口令、令牌、API Key、Authorization 头及 URL 登录凭据等秘密；其余尽量详细，保留内网 IP 与端口、UNC / 共享路径、含用户名的家目录、主机名、版本、命令、文件路径、报错栈和复现步骤。此规则仅适用于自动反馈，不改变局域网集中 AI 复盘账本的统计指标脱敏。

```bash
python <技能目录>/pkg/mb-dispatch/scripts/report_issue.py \
  --step install \
  --title "<简明问题标题>" \
  --summary "<复现步骤与影响>" \
  --error "<报错关键信息>"
```

脚本先用 2 秒超时探测局域网 Gitea `http://192.168.3.2:8418/api/v1/version`。可达时，使用本机已有 git credential 登录向 `tianshuai/mb-dispatch-maintenance` 提单；不可达或提交失败时，使用已有 `gh` 登录或 github.com git credential 回退到 GitHub `ts721521/ts-dev-dispatch`（`--repo` / `TS_DISPATCH_ISSUE_REPO` 仅覆盖 GitHub 回退仓库），不创建新密钥。两边均失败则在临时目录保留独立的详细草稿，并打印最后尝试目标的新建 Issue 预填链接（链接只预填前 4000 字符，完整反馈见草稿），请一并提示用户。

错误输出保留至 48000 字符；更长时明确标记省略中段，并保留首尾各 24000 字符。只提供相关日志、复现与调用栈，不要把整个仓库作为反馈输入。`--dry-run` 仅预览正文，不探测网络、不取凭据、不提交。
