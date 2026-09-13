# AI-START-HERE — 接手部署的 AI 先读这一份

> 你（ZCode/AI）收到了 `mb-dispatch-generic` 压缩包并被要求部署它。这是一套**与领域无关的多会话开发调度
> 技能**（看板/自动派单/巡检/审查/收口/HUD），适用于用户的任何软件项目。**本文件是你的操作协议**：
> 五个阶段顺序推进——能自动探测的不要问用户，探测不到的按问卷问，每阶段有硬校验门，门不过不进下一阶段。
> 体系背景与字段含义见 `DEPLOY-GENERIC.md`（人读版全景）；执行以本文件为准。

## 铁律（先记住再动手）

1. **凭据红线**：git credential 与 ZCode config 里的密码/密钥——永不打印到终端、永不写进任何持久文件（包括 site.json、日志、你的汇报）；唯一例外=huddata 凭据探测的匿名临时文件（用后即删）。`bootstrap.py` 已按此实现，你也照做。
2. **不入库清单**：`workers_root\_dispatch\`（运行状态账本）与一切 `*.orig` 备份永不进 git。
3. **问询纪律**：用户只回答探测不到的**决策**（Gitea 地址/账号、仓库名、池选择、产品域标签）；其余一切你自己查。每阶段结束一句话汇报（做了什么/结论/下一步），不贴长日志。
4. **重试纪律**：任何命令失败先查下方故障剧本；同一招不试第三次，卡住就带着现状问用户。

## 阶段 1 · 环境探测（全自动，不问用户）

解压后进入包根目录，依次：

```powershell
python bootstrap.py self-test     # 包自身健康：应 18/18 PASS（不过=包损坏，找发送者）
python bootstrap.py inspect       # 本机环境：python/git/node/zcode.cjs/v2config 池键
```

处理规则：
- `python` 命令不存在或 <3.10 → 引导用户安装 Python ≥3.10（勾选 Add to PATH），装完重跑本阶段。
- git / node 缺失 → 引导安装后重跑。
- `zcode.cjs 未找到` → 问用户 ZCode 装在哪，在安装目录里搜 `zcode.cjs`，记下绝对路径（阶段 3 用）。
- `v2 config 不存在`或无供应商 → 让用户先在 ZCode 里配好至少一个模型供应商再回来。
- 全部 OK（warnings 为空）→ 进阶段 2。**记住 inspect 输出：zcode.cjs 路径、v2 config 路径、供应商池键清单。**

## 阶段 2 · 访谈（只问探测不到的；括号内为默认值，用户说"默认"即采纳）

| # | 问题 | 备注 |
|---|---|---|
| Q1 | Gitea 根地址（`http(s)://主机[:端口]`，无路径） | 探测不到，必问 |
| Q2 | Gitea 用户名（同时是仓库属主） | 必问 |
| Q3 | 目标仓库名；仓库在 Gitea 上建了吗？本地克隆了吗？克隆在哪？ | 已克隆则跑 `python bootstrap.py inspect --repo-dir <路径>` 自动读远端复核 Q1-Q3，向用户**确认**而非重问 |
| Q4 | 仓库本地路径（`C:\Github\<仓库名>`）/ 工人根（`C:\Github\mb-workers`） | 建议非系统盘；两目录不嵌套 |
| Q5 | 供应商池：把阶段 1 列出的池键展示给用户勾选（≥1 个） | 键名必须与列出的完全一致 |
| Q6 | 产品域标签（如 `G-core`）；纯工具型项目可空 | 空数组=全走不限量工具池 |
| Q7 | 模型名（默认 GLM-5.3-Flash / GLM-5.3 不问） | 用户用别的模型才问 |
| Q8 | corpus 知识库同步（默认：不要） | 不配则适配器自动裁成零噪音跳过 |
| Q9 | **本机是否已有其他项目在用这套调度体系（含 mb-dispatch 源部署）？工人根各在哪？** | 必问——同机多项目铁律：workers_root/skill_name/project_label 每项目唯一（DEPLOY-GENERIC.md 第十一节）；已有部署的工人根绝不能复用 |
| — | 技能目录名 / 项目显示名 | 默认 `dispatch` 与仓库名；**同机已有别的部署时必须换名**（schtasks 任务名/HUD 互斥体按它派生） |

Q3 若仓库还没建：指导用户在 Gitea 建空仓库（默认分支 main）并 `git clone` 到 Q4 路径——这步是用户的账号操作，你只给命令。目标仓库**已有内容或全新空仓都支持**：deploy 第③步对已有文档零触碰、对空仓自动落四份骨架（协议/计划/handoff/章程）。

## 阶段 3 · 写 site.json 并校验（自动）

复制 `site.example.json` 为 `site.json`，按访谈结果逐字段填（路径用 Windows 反斜杠，JSON 里写 `\\`）。然后：

```powershell
python bootstrap.py validate --site site.json
```

- `ERR` 必须修到零（字段拼写/路径形态/池键在册/文件存在都有机器校验）。
- `WARN` 用一句话转述给用户，不阻断。
- 校验过了别急着部署——先向用户展示 site.json 内容（脱敏后就是全部字段，本就无凭据）请求一句确认。

## 阶段 4 · 部署（先干跑给用户看，确认后真跑）

```powershell
python bootstrap.py deploy --site site.json --dry-run    # 展示计划：拷贝去向/标签清单/验证项
python bootstrap.py deploy --site site.json              # 真跑
```

真跑输出七步状态行（✓/⚠/·/✗）：①适配+编译门 ②放置文件（含工人根占用守卫）③文档骨架（新仓补齐/旧仓跳过）④venv ⑤Gitea 标签 ⑥收口提示 ⑦脚本自检。
- ⚠ = 降级不阻断，两种已知形态（都会在 ⑦ 行标明原因）：
  - `⑤Gitea 标签 WARN` —— 取不到凭据/网络不通 → 按输出清单在 Gitea 网页手工建标签（幂等，可重跑 deploy 确认 ✓）。
  - `⑦ api.py:WARN(凭据未就绪)` —— api.py 在模块加载期做 credential fill，本机还没存该 Gitea 域凭据；让用户对仓库 `git pull` 成功一次后重跑 deploy，应转 PASS。
  - `⑦ spawn.py:WARN(池名册夹具)` —— spawn 自检的池轮换断言按源项目三池名册编写，自选池名册必不成立；这是上游夹具假设，**不是**部署缺陷——派单链路正确性以阶段 5 的 `spawn.py providers` 与首张单 `--dry-run` 实测为准。
- ✗ = 硬失败 → 查故障剧本，修完**整条重跑**（deploy 各步均幂等；adapt 一律从原始快照重放——改了 site.json 也直接重跑 deploy，产物自动收敛，无需手工 restore）。
- `②✗ 工人根已被项目 X 登记` —— 同机多项目撞根：给本项目换独立 workers_root（mb-workers-<项目名>）再跑；铁律见 DEPLOY-GENERIC.md 第十一节。

## 阶段 5 · 收尾、验证、交付（自动）

1. 提交技能进仓库（目录名=site.json 的 skill_name，默认 dispatch）：
   `git add .agents/skills/<skill_name> && git commit -m "add dispatch skill" && git push`
2. 联网验证（在仓库目录；`$py = ".venv\Scripts\python.exe"` 后逐条，完整命令见 DEPLOY-GENERIC.md 第六节）：
   - `$py .agents\skills\<skill_name>\scripts\api.py board` —— 能吐看板 = 凭据/网络/标签全通
   - `$py .agents\skills\<skill_name>\scripts\patrol.py gate` —— 巡检引擎首轮
   - `$py .agents\skills\<skill_name>\scripts\hud.py --ensure` —— 常驻看板拉起
3. （可选，用户要无人值守才做）注册节拍器：`DEPLOY-GENERIC.md` 第五节 7。
4. 向用户交付激活说明：**在 ZCode 里打开该仓库的新会话，说「激活调度席」**——技能自动触发，按 SKILL.md 激活步骤上岗。此时你的部署任务完成，交接一句：后续一切调度规则以仓库内 `mb-dispatch\SKILL.md` 为准。

## 故障剧本（按现象查，修完整段重跑）

| 现象 | 处置 |
|---|---|
| inspect：zcode.cjs 找不到 | 问用户 ZCode 安装目录；搜 `zcode.cjs` 拿绝对路径填 site.json |
| validate：池键不在册 | 键名必须与 inspect 列出的完全一致（区分大小写；不填 `builtin:` 前缀） |
| validate：zcode_v2_config 不存在 | 阶段 1 探测到的路径为准；用户名不同的机器注意 `%USERPROFILE%` 展开 |
| deploy ①编译门 ✗ | `python adapt.py --restore` 回滚包内文件 → 检查 site.json 路径字段（盘符大写、无双引号/空格尾巴）→ 重跑 |
| deploy ⑤标签 ⚠ | 在 Gitea 网页手工建（清单=REQUIRED_LABELS+产品域标签，见 DEPLOY-GENERIC.md 第五节 6 表）；建完重跑 deploy 确认 ✓ |
| board 报凭据错 | 让用户对仓库手动 `git pull` 一次（凭据进 credential store）再跑；仍败查 credential helper 配置 |
| board 连接超时 | Q1 地址/端口错或网络不通；用户浏览器能开 Gitea 网页才算地址对 |
| gate/HUD 报池全坏 | 池凭据在 ZCode v2 config 里缺失或 `enabled:false`——回 ZCode 检查供应商，非本包问题 |
| 手动跑 patrol.py --self-test 报 IndexError | 上游夹具假定池名册 ≥2 家（GLM_POOLS[1]）；单池站点跳过该自检属已知夹具假设，deploy 验证三件套不受影响 |
| 要改 site.json 重配 | 直接重跑 deploy（adapt 自原始快照重放，自动收敛）；旧部署清理（旧技能目录/旧工人根/旧 schtasks 任务）见 DEPLOY-GENERIC.md 第十节 |
| 收包时想验完整性 | `python bootstrap.py verify`——对 VERSION.txt 清单双向 SHA256 核验（口径：排除 __pycache__/VERSION.txt 自身/site.json/*.orig） |
| spawn providers 报 ZCODE_CJS 无效 | site.json 的 zcode_cjs 与实际不符（改过 ZCode 安装位置）→ 改 site.json 重跑阶段 4 |

## 你不该做的事

- 不要手工改 `mb-dispatch\scripts\*.py` 里的常量——一切走 site.json + adapt.py（手改会在下次适配重放时被覆盖或漂移）。
- 不要把 site.json、任何日志、`_dispatch\` 内容提交进 git。
- 不要替用户决定 Gitea 地址/账号/产品域标签——这些是问出来的。
- 不要跳过 dry-run 直接真跑 deploy（用户确认是一道门）。
