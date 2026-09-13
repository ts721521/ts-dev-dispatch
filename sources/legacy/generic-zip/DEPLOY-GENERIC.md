# mb-dispatch 通用部署包 · 全新环境从零部署指南

> 本包是一套**与领域无关的多会话开发调度技能**（ZCode skill）：Gitea 工单看板、自动派单
> （无头 ZCode 工人会话）、巡检（死席检测/额度/待审/空转）、T3 证据包审查、一键收口合并、
> 常驻 HUD——适用于任何软件项目（Web/服务端/App/工具链……）。技能内容为**通用版**
> （机制层与领域解耦；原项目特有的门禁在 SKILL.md「可选项目集成」表里标注了休眠语义）。
>
> **如果你是接手部署的 ZCode/AI：先读 `AI-START-HERE.md`**（你的操作协议：探测→访谈→校验→部署→验证），
> 本文件是人读全景与参考手册。验证一节全绿（或带说明的 ⚠）即部署成功。
> 与「同环境迁移包」（mb-dispatch-skill-*.zip）的差异：迁移包面向源项目本体（原版 SKILL.md、
> 固定 Gitea/路径）；本包面向任意新环境——所有环境耦合点由 `adapt.py` 按 `site.json` 机械改写，
> 并可重命名技能/替换项目显示名，部署方零手工改码。

## 一、这套体系是什么（30 秒）

多会话 AI 开发的调度中枢，Gitea issues 是唯一事实源：

```
调度席（ZCode 会话，本技能） ──派单──▶ 工人会话（spawn.py 拉起的无头 ZCode，按工单干活/push 分支）
   ▲   │◀──三件套汇报评论──────────────────┘
   │   ├──巡检──▶ patrol.py gate（每 20min：死席检测/额度/待审/空转/恢复续跑）
   │   ├──收口──▶ api.py accept（预检→PR→合并→标签→关单一键完成）
   │   └──看板──▶ hud.py（常驻 HUD 窗口）+ api.py board
   └── 状态账本全部落在 <workers_root>\_dispatch\（runs.json 等，永不入库）
```

调度席只做方案/审查/派单/合并，不亲手写工单内容；全部规则见 `mb-dispatch\SKILL.md`（部署后 ZCode 读它上岗）。

## 二、前提（新机器从零清单）

1. **Windows 10/11**——脚本用 msvcrt 文件锁 / schtasks / wscript，Windows-only。
2. **Git**，且 credential helper 已配好（api.py 经 `git credential fill` 取 Gitea 凭据，密码不落盘）。
3. **Python ≥ 3.10**（纯标准库，无需 pip 装包；HUD 需 tkinter，官方安装包自带）。
4. **Node.js + ZCode 桌面版 CLI**——spawn.py 经 `node <zcode.cjs>` 拉起无头工人会话。
5. **ZCode 已配好至少一个模型供应商池**（凭据在 `~/.zcode/v2/config.json` 的 **provider 段（单数）**）。
6. **一台 Gitea**（任意实例、任意地址、http/https 均可），有你可建仓库/标签/issue 的账号。

## 三、包内容

| 路径 | 内容 |
|---|---|
| `AI-START-HERE.md` | **接手部署的 AI 先读**——五阶段操作协议：探测→访谈（只问探测不到的）→校验→部署→验证，含故障剧本与铁律 |
| `bootstrap.py` | 部署引导器：`inspect`（环境探测，`--json` 供 AI 消费）/ `validate`（site.json 机器校验）/ `deploy`（适配→编译门→拷贝（含工人根占用守卫）→文档骨架→venv→标签→自检七步流水线，支持 `--dry-run`）/ `verify`（SHA256 对账）/ `self-test`（18 项离线自检） |
| `mb-dispatch\` | 技能本体（**通用版 SKILL.md** + scripts/ 15 个纯标准库 Python + ops/ 哨兵注册脚本 + 元复盘模板）——包内暂存名恒为 mb-dispatch，部署名由 site.json `skill_name` 决定 |
| `machine-ops\` | 巡检节拍器包装 `patrol-gate.vbs/.cmd`（放工人根 `_dispatch\`，不入库不进仓库） |
| `templates\` | 新仓文档骨架四件：调度协议 / 总计划 / handoff 说明 / 章程里程碑表（表头签名与 patrol 的 PLAN-DRAIN 解析对齐）——deploy 第③步只补缺不覆盖，已存在的仓库零影响 |
| `adapt.py` | 站点适配器：按 site.json 机械改写全部环境耦合点（一律自 *.orig 原始快照重放——同站/换站重跑均收敛；工人提示词 5-8 条同步通用化）；`--scan` 复查 / `--restore` 回滚 / `--self-test` 31 项离线自检（含注入白名单、换站收敛、提示词通用化、互斥体掺名、舞台派生锚点） |
| `site.example.json` | 站点配置模板（复制为 `site.json` 填写） |
| `VERSION.txt` | 版本锚点（源 git commit）+ 全文件 SHA256 清单 |

## 四、site.json 字段说明

先 `copy site.example.json site.json` 再填。路径一律 Windows 形态（`C:\x\y`），JSON 里反斜杠写成 `\\`：

| 字段 | 必填 | 说明 |
|---|---|---|
| `agent_cli` | | 执行后端三模式：`zcode`（默认，GLM 池+node zcode.cjs 无头会话，需 zcode_cjs/v2_config/pools）/ `claude`（**Claude Code/Cowork 环境**：`claude -p` 无头会话走 CLI 登录态，无需 ZCode 安装与 GLM 池；技能部署到 `.claude\skills\`，模型名用 `model_flash`/`model_strong` 填 Claude 模型）/ `manual`（无无头 CLI：只备现场+开工卡，协调人/Cowork 亲自按卡执行，其余流程全走 Gitea 侧） |
| `skill_name` | | 部署后的技能目录名（默认示例 `dispatch`；小写字母开头、2-31 位小写字母/数字/连字符）。改它会把 SKILL.md frontmatter、脚本内路径、schtasks 任务名（`mb-patrol-*`→`<skill_name>-patrol-*`，用完整名）与 HUD 互斥体连坐改写；留空 = 保持 `mb-dispatch` |
| `project_label` | | 项目显示名（HUD 标题、工人提示词里的项目自称）。留空默认取 `repo_name`——原项目名 ModelBridge 不会出现在任何界面 |
| `gitea_base` | ✓ | Gitea 根地址（含协议+端口，无尾斜杠），如 `https://git.acme.io:3000` 或 `http://192.168.1.10:3000` |
| `gitea_host` | | host:port；留空自动取 `gitea_base` 的 netloc |
| `gitea_user` | ✓ | Gitea 用户名（=仓库属主；credential fill 与 API 认证都用它） |
| `repo_name` | ✓ | 目标仓库名（不含属主） |
| `repo_local_path` | | 仓库本地克隆路径；留空默认 `C:\Github\<repo_name>` |
| `workers_root` | | 工人工作树+状态账本根；留空默认 `C:\Github\mb-workers`。建议放非系统盘 |
| `zcode_cjs` | ✓ | 本机 zcode.cjs 实际路径（`bootstrap.py inspect` 自动探测） |
| `zcode_v2_config` | ✓ | 本机 ZCode v2 config 路径（通常 `C:\Users\<你>\.zcode\v2\config.json`） |
| `pools` | ✓ | 供应商池键名册——**从你的 v2 config provider 段抄键名**（看第五节 3 步） |
| `pools_flash` | | Flash 泳道轮换序；留空 = 与 `pools` 同序 |
| `product_labels` | | 产品域 G- 标签列表（如 `["G-core"]`）；空数组 = 纯工具单项目（全走不限量工具池） |
| `model_flash` / `model_strong` | | 轻量/强推理模型名；留空 = 沿用 GLM-5.3-Flash / GLM-5.3 |
| `corpus_repo` / `corpus_clone` / `stage_dir` | | 知识库 corpus 同步（可选，一般项目不配；repo 只填裸仓库名——含 `/` 会被 validate 拒）。不配 = adapt 自动把 corpus 步裁成 housekeep 里一行干净跳过（无告警噪音） |

## 五、部署步骤

> AI 部署走 `AI-START-HERE.md` 的五阶段协议（bootstrap.py inspect/validate/deploy 一键引导）。
> 以下分步为**手工等价路径**，供理解与排障；两路径产物一致。

### 1. Gitea 建仓库并本地克隆

Gitea 上建 `<gitea_user>/<repo_name>`（默认分支 main，允许 API/PR），然后：

```powershell
git clone <你的仓库URL> <repo_local_path>
```

### 2. 填 site.json

按第四节逐字段填。**池键查询**（PowerShell）：

```powershell
(Get-Content $env:USERPROFILE\.zcode\v2\config.json -Raw | ConvertFrom-Json).provider.PSObject.Properties.Name
```

命令输出可能带 `builtin:` 前缀（如 `builtin:bigmodel`）——**填 pools 前先剥掉前缀**（validate 只认裸键名；运行时才做双形态匹配）。推荐直接用 `bootstrap.py inspect` 的输出（已剥前缀）。

### 3. 适配 + 复查（在包根目录）

```powershell
python adapt.py --self-test          # 先跑离线自检，应 31/31 PASS
python adapt.py --site site.json     # 执行适配（首次自动留 *.orig 备份）
python adapt.py --scan --site site.json   # 复查，应输出 ✓ 全清
```

想重来：`python adapt.py --restore` 回滚全部改写。

### 4. 放置产物

```powershell
# 技能进仓库（建议随仓库入库分发；ZCode 自动发现工作区技能，无需注册；
# 目录名=site.json 的 skill_name（示例 dispatch）——用 bootstrap.py deploy 则自动完成）
xcopy /E /I mb-dispatch <repo_local_path>\.agents\skills\dispatch

# 机器侧文件进工人根（不入库）
mkdir <workers_root>\_dispatch
copy machine-ops\patrol-gate.vbs  <workers_root>\_dispatch\
copy machine-ops\patrol-gate.cmd  <workers_root>\_dispatch\
copy mb-dispatch\ops\patrol-sentinel.vbs  <workers_root>\_dispatch\
copy mb-dispatch\ops\patrol-sentinel.cmd  <workers_root>\_dispatch\
```

注意：拷进仓库的是**已适配后**的 `mb-dispatch\`（此时包内文件已改写，直接拷即可）；`*.orig` 备份别拷进去。

### 5. 建 venv

```powershell
cd <repo_local_path>
python -m venv .venv
```

### 6. Gitea 标签体系 bootstrap（**必做**——标签不存在时 `api.py label` 会静默跳过）

在仓库 → Issues → Labels 建齐：

| 类 | 标签 | 用途 |
|---|---|---|
| 状态（S- 前缀，互斥） | `S-排队` `S-审查` `S-已合` `S-阻塞` `S-废单` | 工单状态机 |
| 难度 | `T0` `T1` `T2` `T3` | 派单时映射模型与预算 |
| 域 | `G-gov` + 你的产品域标签（同 site.json `product_labels`） | 席位池归属 |

网页手建（共 5+4+1+N 个）或用脚本一键建（改头两行；前提=已对该仓库成功 pull 过一次，凭据已进 credential store，否则 fill 会卡交互提示）：

```powershell
$base = "https://git.acme.io:3000"   # ← 改成你的 Gitea 根地址
$repo = "bob/widget-svc"             # ← 改成 owner/repo
$scheme = if ($base.StartsWith("https")) {"https"} else {"http"}
$host_ = $base -replace "^https?://",""
$cred = "protocol=$scheme`nhost=$host_`n" | git credential fill
$pass = ($cred -split "`n" | Where-Object { $_ -like "password=*" }) -replace "^password=",""
$user = ($cred -split "`n" | Where-Object { $_ -like "username=*" }) -replace "^username=",""
$auth = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes("${user}:${pass}"))
$labels = @("S-排队","S-审查","S-已合","S-阻塞","S-废单","T0","T1","T2","T3","G-gov") # ← 按需追加产品域标签
foreach ($n in $labels) {   # 重跑时已存在的标签会 422 红字，可忽略（幂等）
  Invoke-RestMethod -Method Post -Uri "$base/api/v1/repos/$repo/labels" `
    -Headers @{ Authorization = "Basic $auth" } -ContentType "application/json" `
    -Body (@{ name = $n; color = "8b949e" } | ConvertTo-Json) | Out-Null
  Write-Output "label ok: $n"
}
```

### 7.（可选）巡检台与节拍器

- 巡检台：建一张常开 issue（如「巡检台」），把号写进 `<workers_root>\_dispatch\patrol-desk.json`：`{"issue": 1}`——gate 的报警会自动贴这张单；不配则降级为本地红文件，可用。
- 无人值守节拍器（管理员 PowerShell）：

```powershell
powershell -ExecutionPolicy Bypass -File <repo_local_path>\.agents\skills\<skill_name>\ops\register-patrol-sentinel-task.ps1
schtasks /Create /TN <skill_name>-patrol-gate /SC MINUTE /MO 20 /ST 00:07 /TR "wscript.exe <workers_root>\_dispatch\patrol-gate.vbs"
# （<skill_name>=完整技能目录名，默认 dispatch——dispatch-patrol-gate；与 ps1 注册的哨兵任务同前缀；同机多项目各用不同 skill_name 即不互覆）
```

不注册也能用——调度席会话内手动跑 `patrol.py gate` 即可。

### 8.（可选）三份治理文档

SKILL.md 激活步骤引用仓库内三处文档，新项目需自建（空壳也行，后续再充实）：

- `docs\dispatch\<日期>-dispatch-protocol.md` —— 你的调度规则卷（R1~Rn、审查清单、状态机；可从 SKILL.md 规则摘要起步）
- `docs\plans\<日期>-overall-development-plan.md` —— 总计划（阶段/里程碑；patrol 的 PLAN-DRAIN 依赖里程碑待办）
- `docs\handoff\` —— 日度交接目录（每天一份 `YYYYMMDD_handoff.md`）

## 六、验证（全绿才算部署成功）

```powershell
cd <repo_local_path>
$py = ".venv\Scripts\python.exe"

# 1) 适配器与脚本离线自检（不触网）
python <包路径>\adapt.py --self-test
$py .agents\skills\<skill_name>\scripts\api.py --self-test
$py .agents\skills\<skill_name>\scripts\spawn.py --self-test
$py .agents\skills\<skill_name>\scripts\precheck.py --self-test

# 2) 联网验证（board 能吐看板 = 凭据/网络/Gitea/标签全通）
$py .agents\skills\<skill_name>\scripts\api.py board

# 3) 派单链路（不真派，打印计划即校验池册/凭据/工作树配置）
$py .agents\skills\<skill_name>\scripts\spawn.py providers
# 建第一张测试工单后：spawn.py <issue号> --dry-run

# 4) 巡检与 HUD
$py .agents\skills\<skill_name>\scripts\patrol.py gate
$py .agents\skills\<skill_name>\scripts\hud.py --ensure
```

`board` 报凭据错误 → 先让 `git credential fill` 能取到该 Gitea 域凭据（对仓库成功 pull 一次即可记住）。

## 七、部署完成后怎么用

在 ZCode 里打开 `<repo_local_path>` 仓库会话，说「**激活调度席**」/「恢复调度」或提到看板、派单——技能自动触发，按 SKILL.md 激活步骤执行（读 handoff → 读协议 → 恢复看板 → 输出激活快照）。之后调度循环、审查分级、T3 证据包、收口合并全部按 SKILL.md 运转。

## 八、适配器覆盖不到的语义点（人工决策项）

1. **TIER 预算表**（spawn.py）：T0-T3 的轮数/思考档是源项目策略口径，新项目可自行调整；`model_flash/model_strong` 只换模型名不换预算。
2. **池展示名与重置窗**（quota_state.py `POOL_LABELS`/`POOL_RESET_WINDOWS`）：旧池条目对你的新池不命中，只影响 HUD 显示为裸键名，不影响功能；讲究可手工补。
3. **corpus 同步**：site.json 不配 corpus 三字段时，adapt 自动把 corpus 步裁成 housekeep 里一行 `[CORPUS] 未配置——跳过`（零噪音）；要用就配齐三字段（裁剪自动还原为原 fail-closed 行为）。
4. **SKILL.md 项目史语境**：文内大量 issue 号、协调人裁定、ModelBridge 术语是历史背景，不影响机制运转；建议运行一两周后按你的项目实际精简一份自己的 SKILL.md。
5. **仓库侧检查门**：工人交付自检引用 `ruff` / `tools\check_gate.py` / `build_kb_index.py`（源仓库配套）。新仓库没有它们时预检会标「脚本不在树」，属降级不属故障；想要同款门禁就从源仓库移植这三个工具。
6. **额度账本**：quota 配置（`<workers_root>\_dispatch\quota_config.json`）首跑自动初始化，池名册以你 site.json 的 `pools` 为准。
7. **上游自检夹具假设**：spawn/patrol 的离线自检各有按源项目三池名册编写的断言——单池站点跑它们会报错/降级（deploy 的验证三件套已按签名分级处理，不受影响）；池名册 ≥2 家时体验最佳。
8. **源项目语境残留（已披露取舍）**：脚本注释/文档字符串层仍含源项目历史语境（工单号 #N、AVEVA/3D 术语等）——功能零影响、不进任何运行时输出；适配器已中性化**硬标识**（内网 NAS IP、源机池 UUID、内部订阅号），注释层的叙事性历史按最小改动原则保留。要彻底洗白注释层需对上游脚本做语义级改写，回归面大，不在本包承诺内。
9. **凭据落盘口径**：「密码永不落盘」的完整口径=不落任何持久文件；huddata 的凭据探测经**匿名临时文件**（用后即删，Windows 孙进程挂死对策）属唯一例外，与内存等价。

## 九、升级与对账

- 包内 `VERSION.txt` 记录快照源 commit 与全文件 SHA256——部署后可对账。
- 上游（源仓库 main）更新后：拿新版技能目录放回本包 `mb-dispatch\`（保持原始未适配形态），`adapt.py --restore` 清掉旧改写再重新 `--site site.json` 即可重放全部适配。
- adapt.py 自身有 31 项离线自检锚点矩阵（含注入白名单/换站收敛/中性化/提示词通用化锚点）；升级 Python 版本或改规则后先跑 `--self-test`。


## 十、重配与旧部署清理（runbook）

**改 site.json 重配**（v3 起无需手工 restore）：直接 `python bootstrap.py deploy --site site.json` 重跑——
adapt 一律从 `*.orig` 原始快照重放，产物自动收敛到新配置（旧配置值零残留）。包内技能文件是生成物，
手工改动会在下次 deploy 被覆盖。

**旧部署清理**（换仓库名/技能名/工人根时，deploy 不会自动清旧现场，按需手工）：

1. 旧技能目录：`rmdir /s /q <旧repo_local_path>\.agents\skills\<旧skill_name>`（旧仓库废弃才需要）
2. 旧工人根：`rmdir /s /q <旧workers_root>`（runs.json 等状态账本随目录走，换根即弃）
3. 旧节拍器任务：`schtasks /Delete /TN <旧前缀>-patrol-gate /F` + `schtasks /Delete /TN <旧前缀>-patrol-sentinel /F`
   （旧前缀=旧 skill_name 首段；忘了名字用 `schtasks /Query | findstr patrol` 查）
4. Gitea 旧标签体系：一般复用（标签是仓库级），换仓库才涉及

## 十一、同机多项目并存（铁律）

一套调度体系 = 一个项目一份独立现场。同机装第二个项目（无论新仓还是已有仓库）前，逐条核对：

1. **workers_root 每项目唯一**（如 `C:\Github\mb-workers-<项目名>`）——runs.json 按工单号扁平键、patrol 互斥锁、工人工作树全在此根下，两项目共用必撞。三层防线（诚实口径：防误配，非对抗性安全边界——手工删登记可绕过）：
   - validate 硬错拒绝源项目原生根 `C:\Github\mb-workers`（大小写/小写盘符/尾斜杠/短名等价形态同拦）；
   - deploy 落位前查 `workers_root\_dispatch\site-manifest.json` 占用登记——已被**别的项目**登记即拒绝；登记缺 repo 标识=占用方不明拒绝（同项目重跑幂等放行）；
   - 无登记但 `_dispatch` 有调度现场痕迹（runs.json/心跳日志/巡检包装——源项目老流程现场天然无登记）同样拒绝，防静默共享账本。
2. **skill_name 每项目唯一且必须显式设置**（留空 validate 会 WARN）——它连坐两处机器级全局命名：
   - schtasks 任务名 = `<skill_name>-patrol-gate/-sentinel`（**用完整 skill_name**；注册带 -Force 同名会静默覆盖对方节拍器）；
   - HUD 互斥体 = `<skill_name>-<project_label>HUD-singleton`（掺技能名后 project_label 留空退化仓库名也不会跨项目撞）。
3. **project_label 不同**——HUD 标题/工人提示词里的项目自称一眼可辨。
4. **corpus 同步**：`stage_dir` 留空时自动派生 `<workers_root>\_dispatch\corpus-stage`（不用机器级全局 `C:\MBStage\...`——两项目并发会互删临时树）。
5. **Gitea 凭据/供应商池**可共享（凭据无冲突）；但同一池的账号额度是共享资源——各项目的 quota-state 独立记账，A 打干额度时 B 不感知、会自己撞一次 429 才标记。
6. **已知边界（披露）**：HUD 停靠窗口按全机最大 ZCode 主窗选取——双项目双主窗并开时两个 HUD 都跟随同一窗口（降级为摆位错误不崩溃）；HUD 进程查活已按本项目脚本路径过滤（他项目 HUD 在跑不再误挡 `--ensure`）。

换电脑场景天然成立：以上隔离全部基于 site.json 配置值（路径/命名），不依赖任何特定机器——新机器上各项目各自 `deploy` 即重建各自现场。

## 十二、目标项目两种形态都支持

- **已存在的仓库**：deploy 第③步检测 `docs/dispatch|plans|handoff|charter` 已有文档即跳过（零触碰）；只有技能目录是新增物。
- **全新空仓库**：第③步自动落四份骨架（协议/计划/handoff/章程里程碑表）——SKILL.md 激活步骤引用的文档当天可用；章程表的 `|ID|内容|关卡|状态|` 签名与 patrol 的 PLAN-DRAIN 解析对齐，待办行直接进入空转检测。

## 十三、Cowork / Claude Code 环境（agent_cli=claude 或 manual）

在 Claude Cowork / Claude Code 里使用本调度体系，与 ZCode 部署只差配置一项：

1. `site.json` 设 `"agent_cli": "claude"`——前提：机器装有 **Claude Code CLI**（`claude --version` 可用）并已 `claude login`；`model_flash`/`model_strong` 填 Claude 侧模型名（如 `sonnet` / `opus`，spawn 的 TIER 映射会被改写成它们）。
2. deploy 后技能落在 **`.claude\skills\<skill_name>\`**（Claude 系的技能发现路径），其余（venv/工人根/标签/骨架/巡检）与 ZCode 完全同构。
3. 派单时 spawn 用 `claude -p --max-turns <预算> --model <模型> --dangerously-skip-permissions` 拉起无头工人会话；T3 预审席同款。审查/收口/巡检/HUD 全部不变。
4. **没有 Claude Code CLI 的纯 Cowork 桌面环境**：`"agent_cli": "manual"`——spawn 只备现场（工作树+分支+开工卡 `WORKER-CARD.md`），你或 Cowork 亲自在工作树目录开会话按卡执行；完工 push 分支+贴三件套，看板/审查/收口/巡检照常机器化。
5. 同机可与 ZCode 部署并存（多项目铁律同第十一节）；claude 与 zcode 后端的项目各用各的 workers_root/skill_name。
