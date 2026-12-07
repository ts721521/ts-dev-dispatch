# Codex `ts-dev-dispatch` 安装、升级与回滚指南

> 适用版本：以发布中心最新 `v0.1.0-dev.N` 为准（当前维护线 ≥ `0.1.0-dev.46`）
> 目标读者：在其他工作区/机器上使用 Codex（直连或接入 Magpie 网关）的用户与 AI。
> 本技能是开发调度工具，不是 ModelBridge 产品本体；支持远端 Gitea 工单与免开单本地任务卡双轨编排。

## 0. 最简方式：使用绿色配置程序（推荐 · 自动投放带版本号桌面图标）

从本仓 Gitea Releases 或局域网发布中心获取**同版本**技能包与配置程序（Windows：`Z:\10_Projects\mb-dispatch-maintenance\08_正式发布\v<VERSION>\`；macOS 等同路径：`/Volumes/ExchangeData/10_Projects/mb-dispatch-maintenance/08_正式发布/v<VERSION>/`）：
- **Windows**：优先使用同目录 **`TS-Dispatch-Config.exe`**（AI 可直接运行 `"TS-Dispatch-Config.exe" --install-skill`）。安装器与 `anyinit.py ready` / 配置程序「一键升级」会校验 SHA-256，把 **`TS-Dispatch-Config-v<VERSION>.exe`** 投到桌面并清理旧版。若该版本尚未提供 exe，会改投放官方 **`TS-Dispatch-Config.cmd`** 启动器（仍打开已安装技能里的配置界面），不得只升技能而留下旧桌面程序。
- **macOS**：同版本投放/更新桌面 **`TS-Dispatch-Config.command`**（指向已安装的 `ts-dev-dispatch` 配置界面）。不要使用 `--no-desktop` 作为默认安装方式。
- 也可走下方 `codex_generic_deploy.py install`（默认同步桌面配置程序；仅在明确不需要桌面入口时才加 `--no-desktop`）。

操作要点：
1. 双击桌面上的配置程序（Windows 带版本号的 `.exe`，或 macOS 的 `.command`）打开独立窗口；程序会自动读取当前电脑本机 **Magpie** 实时开放的所有模型（不限 `group/`、`auto/`、`deepseek/` 或任意远端节点前缀，不再写死 `mac/`）；若该客户端 Codex 尚未对接本机 Magpie，顶部状态栏会直接显示 **“🔗 一键对接本机 Magpie 到 Codex”**（或在点击“应用此方案”时自动完成对接并刷新 `magpie-models.json`）；若局域网发布中心有更新版本，顶部状态栏会自动提示 **“一键升级至最新版（同步更新技能与桌面程序）”**；
2. 界面默认打开 **🧭 向导模式（三步引导）**：① 先选协同阵型 A/B/C/D（或点顶部懒人快捷直通车）→ ② 选单选模型组合与 **T3 复杂大单直派主力**开关 → ③ 核对带琥珀色「已变更」标记的最终分配，可直接调整角色思考强度与沙箱/自动送审/门禁规则，既可点击 **“💾 存为我的方案”**（支持仅保存或保存并立即应用），也可直接点 **“应用此方案”**；需要更改 Provider 通道或提示词等全量参数时可切换到 **🛠️ 高级模式（全部展开）**；「📊 使用统计与 AI 复盘」支持三档切换局域网共享账本（自动 / 自定义 / 仅本机 off）；
3. 进入任意目标 Git 仓库运行 **`python <技能目录>/anyinit.py ready`**，一条命令即可完成「桌面已装版本程序摘要校验/自愈与新版提示 + 模型核验 + 现场铺设 + 协调者守则输出」；
4. 需要集中复盘全网使用记录优化本技能时，AI 直接运行 **`python <技能脚本目录>/dispatch_telemetry.py digest --scope lan`** 即可读取 `09_使用统计/machines/*.jsonl` 跨机器脱敏汇总与根因处方（共享盘权限建议：`08_正式发布` 仅发布管理员可写、全员只读；`09_使用统计/machines` 允许开发机追加写入各自机器账本）。

## 1. 支持范围与前置条件

当前验证环境：**Windows + Python 3.11/3.12 + Git + Codex CLI（支持 OpenAI 直连与本机 Magpie 网关）+ Gitea**。

- Codex CLI 已安装；若走 Magpie，确保本机 Magpie 网关已启动并连接到 Codex（生成 `~/.codex/magpie-models.json`）；不从 ZCode 配置或旧供应商池读取。
- 有一个实际工作的 Git 产品仓，且 `origin` 是可访问的 Gitea HTTP(S) 远端；本地目录/`file://`/SSH 专用地址不能直接作为 Gitea API 地址。
- 已配置 Git 凭据（执行席通过 `git credential fill` 在内存取用）；**不要把 token、密码或 Cookie 写入技能目录、命令记录、文档或工单**。
- 需要无人值守巡检时才配置机械巡检；普通使用只跑 `anyinit.py ensure` 与按工单派席即可。
- macOS 已支持官方桌面启动器 `TS-Dispatch-Config.command` 与发布中心自动发现；HUD/计划任务等 Windows 专有行为仍以 Windows 验证为准，不得据此宣称所有能力跨平台对等。


`kb-access` 是独立技能/服务，不随本包安装。若使用知识库三层通道，应另按 `~/.agents/skills/kb-access/SKILL.md` 接入；不可用时按规则回退项目 `knowledge/` 检索并如实登记，不能伪造“已查询知识库”。

## 2. 目录约定（先读懂，避免装错）

| 内容 | 位置 |
|---|---|
| 维护源码（只用于审查/构建） | `platforms/codex/dev-dispatch/source` |
| 构建产物 ZIP | 你指定的临时目录，建议 Z 盘或系统临时目录 |
| Codex 安装根（`--codex-root`） | 一个包含 `skills/` 和 `skill-releases/` 的目录；通常是 `~/.agents`，**不是** `~/.codex` |
| 公开技能入口 | `<codex-root>/skills/ts-dev-dispatch` |
| 版本存档与回滚 | `<codex-root>/skill-releases/ts-dev-dispatch/<version>` |
| Codex 模型/模式配置 | `~/.codex/dispatch*.json`（设置 CODEX_HOME 时随之变化），与技能安装根分离 |
| 项目工作现场 | `~/mcw/<project>-<hash>`（由 `anyinit.py` 创建），包括 `skill/mb-dispatch` 与 `_dispatch` |

**不要**把 `platforms/codex/dev-dispatch/source` 直接复制成公开技能，也不要从源码目录直接派工。安装走可复现 ZIP + 部署器，安装后运行 `anyinit.py ensure` 生成项目现场。

## 3. 首次安装

### 3.1 获取并审查源码

```bash
git clone http://192.168.3.2:8418/tianshuai/mb-dispatch-maintenance.git
cd mb-dispatch-maintenance
git switch -c codex/local-skill-install
# 若要使用官方审核版本，直接停在目标 main/commit，不必新建分支
```

私有仓的访问凭据由 Git 凭据管理器处理。禁止在 clone URL 中写用户名密码。

### 3.2 构建可复现 ZIP

```bash
COMMIT=$(git rev-parse HEAD)
VERSION=$(python -c "import json, subprocess; print(json.loads(subprocess.check_output(['git', 'show', f'{subprocess.check_output([\"git\", \"rev-parse\", \"HEAD\"], text=True).strip()}:platforms/codex/dev-dispatch/source/RELEASE.json'], text=True))['version'])")
mkdir -p /z/00_temp/skill-release   # 没有 Z 盘时改用本机临时目录
python tools/build_codex_generic.py \
  --repo-root . \
  --output "/z/00_temp/skill-release/ts-dev-dispatch-${VERSION}.zip" \
  --version "$VERSION" \
  --source-commit "$COMMIT"
```

输出 JSON 中包含 `sha256` 和 `tree_sha256`。保留它们用于发布包身份核验；构建器也会拒绝与 commit 不一致的源码树。

### 3.3 安装到 Codex 技能根

```bash
SHA=<上一步输出的 sha256>
python tools/codex_generic_deploy.py install \
  --archive "/z/00_temp/skill-release/ts-dev-dispatch-${VERSION}.zip" \
  --sha "$SHA" \
  --codex-root /c/Users/<你的用户名>/.agents \
  --execute
```

若需要离线一键同步放置桌面版绿色配置程序（`TS-Dispatch-Config-v<VERSION>.exe`），请将同版本的 `TS-Dispatch-Config.exe` 放在 ZIP 同目录，并传入已核验的可信 EXE 摘要与强校验开关：

```bash
EXE_SHA=<与构建清单一致的 TS-Dispatch-Config.exe sha256>
python tools/codex_generic_deploy.py install \
  --archive "/z/00_temp/skill-release/ts-dev-dispatch-${VERSION}.zip" \
  --sha "$SHA" \
  --exe-sha "$EXE_SHA" \
  --require-desktop \
  --codex-root /c/Users/<你的用户名>/.agents \
  --execute
```

安装器会：

1. 校验 ZIP 内容、路径和摘要；
2. 将版本保存到 `skill-releases/ts-dev-dispatch/<VERSION>`；
3. 原子替换 `skills/ts-dev-dispatch` 并保留上一版备份；
4. 对 `SKILL.md`、workflow 和关键脚本做结构/语法检查；
5. 对确属旧 Codex generic 的 `dev-dispatch` 旧名做退休处理，未知目录不擅自删除。

如果你要让其他 AI 使用不同的根，传入对应的 `--codex-root` 即可；它会得到 `<root>/skills/ts-dev-dispatch`。不必照搬本机 `C:/Users/admin/...` 路径。

### 3.4 创建项目现场

在**实际产品仓**中运行：

```bash
python /c/Users/<你的用户名>/.agents/skills/ts-dev-dispatch/anyinit.py ensure
```

`anyinit.py` 从产品仓 `origin` 解析项目身份、自动创建隔离工人根、适配脚本路径和现场配置。它会输出：

- 项目名与 Gitea 地址；
- 工人根；
- 脚本目录；
- 应阅读的 `skill/mb-dispatch/WORKFLOW.md` 位置。

**现场中的 `skill/` 是 ensure 重铺的生成物；ready 只新建或复用，不自动覆盖已有项目现场。不要手工修改。**

### 3.5 安装后自检

```bash
python /c/Users/<你的用户名>/.agents/skills/ts-dev-dispatch/model_check.py
# 在实际产品仓中：
python /c/Users/<你的用户名>/mcw/<project>-<hash>/skill/mb-dispatch/scripts/spawn.py mode show
# 可选：知识锚点离线检查（用你项目内的真实锚）
python /c/Users/<你的用户名>/mcw/<project>-<hash>/skill/mb-dispatch/scripts/precheck.py --check-anchors --repo . /path/to/回执或审查报告.md
```

预期：模型目录可读、模式可显示、脚本能启动。不要以“能看到 SKILL.md”代替功能检查。

## 4. 其他 AI 如何开始使用

1. 阅读本包 `SKILL.md` 和现场 `pkg/mb-dispatch/WORKFLOW.md`。
2. 阅读完整操作手册 `pkg/mb-dispatch/PATROL-PLAYBOOK.md`。
3. 阅读产品仓 `AGENTS.md` 与 `HANDOFF.md`，确认项目特定验收、知识库和泳道边界。
4. 先跑 `model_check.py`，再读 `spawn.py mode show` 和 `codex_runtime.py role-prompt --role coordinator --mode <当前模式>`。
5. 执行工单时，先读 Gitea 工单、评论、分支和现场记录，不依赖上一位 AI 的对话记忆。
6. 小任务直接做；复杂/底层任务派 fresh 审查席。实现与独立审查分离，accept 当前补丁指纹必须与 T3 一致。

知识不确定时，先查项目 `knowledge/` → kb-access 三层 → 官方文档/反编译 → 受控实验；禁止反复乱测试代替查证。

## 5. 升级

从 dev.44 起，已装新版客户端在 `anyinit.py ready` 时自动查询私有 GitHub 仓 `ts721521/ts-dev-dispatch` 的正式发行包；GitHub 不可用（例如未安装或未登录 `gh`）时尝试已配置的局域网发布中心。只安装更高版本、非草稿发行，复用现有 SHA-256 校验、包清单校验、原子部署和回滚。首次接入需手动安装一次支持自动更新的包；每台机器使用自己的 GitHub 登录态，勿共享 token。不会修改本地模型/模式配置，自动更新不会重铺任何既有项目现场。

```bash
python <技能目录>/anyinit.py check-update   # 只查询，不安装
python <技能目录>/anyinit.py upgrade        # 显式升级已安装技能
```

设置环境变量 `TS_DISPATCH_AUTO_UPDATE=off` 可关闭 `ready` 自动更新，显式 `upgrade` 仍可使用；离线或升级失败保留原版本。升级后的 `ready` 只创建新现场或复用已有现场；已有项目要升级现场脚本时，等待任务结束，停止巡检后显式执行 `ensure`。桌面配置程序的发布/同步仍使用现有机制，本次仅分发技能 ZIP。

### 发布维护者：发布一次，客户端随后自动发现

仅对审核并合入主线的提交发布，版本号不得重复使用。用 `tools/build_codex_generic.py` 从该 commit 构建对应的 `ts-dev-dispatch-<version>.zip`，记录输出 SHA-256 和 tree SHA-256；在 GitHub 上发布对应的 `codex-ts-dev-dispatch-v<version>` 标签（指向该已合入提交），通过 `gh release create <tag> --verify-tag --prerelease <zip> <build-manifest.json> --title <tag>` 上传正式产物。检查发行资产的 `digest` 是构建产物 SHA-256。局域网镜像使用原有 `08_正式发布/v<version>/` 目录，放入同一 ZIP 与 `build-manifest.json`（`version`、`skill_archive.filename`、`skill_archive.sha256`、`skill_archive.tree_sha256`）；先完整写入临时目录再重命名，勿覆盖既有版本。

手工安装仍可依照第 3 节操作。不要在执行中的工作树上直接覆盖 `skill/`。若需要让在飞工作采用新版本，先记录其分支和回执，再安全续派。

## 6. 回滚

```bash
python tools/codex_generic_deploy.py rollback \
  --version <已安装过的旧版本> \
  --codex-root /c/Users/<你的用户名>/.agents \
  --execute
```

回滚只替换公开技能目录并保留回滚前备份；不会删除项目仓分支、Gitea 评论或工作现场。回滚后也要重跑 `anyinit.py ensure` 以让现场与代码一致。

## 7. 隔离验证（建议其他 AI 首次接入时做）

不要拿真实工单做烟测：

1. 在临时目录构建并安装到**空的 codex-root**，不触碰 `~/.agents` 正式技能；
2. 在一个带**虚构/专用测试 Gitea 远端**的临时 Git 仓运行 `anyinit.py ensure`，确保生成的工人根不是生产工人根；
3. 只执行只读命令（model_check、mode show、脚本编译/自检），不派真实执行席、不建 PR、不合并；
4. 验证 `precheck.py` 可读取完整历史 Git 对象，并检查项目内一个真实锚点；
5. 确认无 token、会话数据库、私有日志或本机临时路径进入发布包。

维护者验证应包含：源码语法/定向测试、可复现 ZIP、隔离安装、功能烟测。正式发布还要附 commit、tree SHA、archive SHA 和实际测试输出。

## 8. 常见安装问题

| 现象 | 处理 |
|---|---|
| `anyinit` 报无 origin 或无法解析 | 在产品仓设置可访问的 Gitea HTTP(S) origin；本地路径不是 Gitea API 地址 |
| 装到了 `~/.codex/skills` 而发现不了 | 检查 `--codex-root` 语义：根下应有 `skills/` 与 `skill-releases/`；通常为 `~/.agents` |
| 修改源码后行为没变 | 你改的是维护源码或现场生成物，未重新构建安装/未重铺 ensure |
| 新版本没有 mirror 或历史 blob 仍失败 | 版本过旧；本版必须包含 `PRECHECK_MIRROR` 与全历史门禁逻辑，并保证 mirror 增量 fetch 成功 |
| 模型报错 | 先跑 `model_check.py` 核当前目录与全局配置，不猜型号、不改 ZCode 配置 |
| kb-access 查询失败 | 按故障记录回退项目 knowledge/ grep；它不是本包的安装组成部分，单独接入 |
| 现场被旧配置污染 | 保留项目分支与回执，重建隔离工人根；不要删除在飞工作树或生产现场 |
| 反复安装提示版本已存在但内容不同 | 这是防覆盖保护；提升版本号，不要把不同内容伪装成同版本 |

## 9. 本版验收重点

- 包含 `spawn.py` 依赖的 `review_checkout.py`、`review_report.py`、`model_check.py`；
- `precheck.py` 含全历史 mirror 门禁环境（`PRECHECK_MIRROR` 与 `_run_branch_gates`）；
- T3 报告必须带冻结 HEAD、diff 指纹、真实验证输出和知识锚；
- 写代码/审查遇不明确点必须先查知识库，不允许反复乱试；
- 完整操作说明见 `pkg/mb-dispatch/PATROL-PLAYBOOK.md`，不再只靠 SKILL.md 的片段推断。

本指南只覆盖安装和接入，不授予访问私有仓、私有模型、产品数据或生产合并的权限；这些权限仍由 Codex、Gitea 和项目治理分别控制。
