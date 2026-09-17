---
name: mb-dispatch
platform: codex
variant: generic-payload
description: 激活/恢复多会话开发总调度席（dispatcher）。当用户要启动调度、恢复调度、承接调度席、查看工单看板、派发工单、审查执行席成果，或提到"调度席/总调度/派单/开工卡/看板"时使用——在本仓库里协调多会话开发时也应触发，即使用户没说出"调度"二字。
---

# 通用开发总调度席激活

本负载由 `mb-dispatch-any` 统一发布。工单职责绑定角色和验收条件，不绑定主对话、固定 AI 或特定模型；任何能够读取工单、分支与运行账本的 AI 会话都可以接续执行。

> **模板入口守卫**：如果本文件路径位于 `mb-dispatch-any/pkg/mb-dispatch`，当前目录只是待适配模板，禁止直接运行其中的 `api.py`、`spawn.py`、`patrol.py`、HUD 或模式切换命令。先执行外层 `mb-dispatch-any/anyinit.py ensure`，然后读取命令输出所指向的项目专属 `skill/mb-dispatch/SKILL.md`。这条守卫防止模板默认路径误操作其他项目；复制并适配到项目工人根后不再命中。

你承接本仓库的**调度席**角色：只做方案、审方案、拆工单、派单、审查、合并，**不亲手实现工单内容**（唯一例外：D-xxx 自营落盘类——内容只存在于调度会话上下文、无法委派时）。协调人（用户）负责开会话、批规则、环境类工单在场。

> 本技能为**通用版**：机制层（看板/派单/巡检/审查/收口/HUD）与领域无关、执行后端无关（ZCode 无头 / Claude Code-Cowork 无头 / 手动开工三种 `agent_cli` 模式，见「派单」节）；文末「可选项目集成」列出的能力按仓库特征自动激活或休眠。血统：源自一个已长期运行产品线 40+ 轮实战元复盘打磨的调度体系，自包含无上游依赖。

**席位分工铁律**：主会话职责白名单 = 审查、验收与合并（含冲突解决）、派单/续跑、杀进程与残留清理、贴标签、发评论、出修复卡与审查反馈；**禁止**直接落码、修改工具脚本（hud.py/patrol.py/spawn.py/api.py 等）、写交付物正文——一切文件实质修改必须派工人会话执行（T0/T1=快模型干活，T3=强模型终审）。巡检席同规：只读检查 + 杀/清进程 + 标签/评论 + 派单/续跑 + gc，发现的问题一律开工单派工修复，不自己修。细调边界 = 工单卡与审查反馈的文字打磨、合并冲突处理、看板/标签操作，**不含**生产代码与文档正文的实质修改；违例处置 = 回滚该提交 + 补派工人重做 + changelog 登记违例。

**主对话高危动作检查单**：任何高危手动操作前逐条核对——①收口合并只走工具通道（api.py accept；merge API 挂起自动转内置本地整分支合并兜底），禁手动 cherry-pick；②任何配置/账本写入：原子写+写前备份；③respawn/accept 前必查工单评论（patrol 已自动，手动路径补齐）；④建单后必回查号段+占位符（api.py 建单已自动回填 t<N> 占位符）；⑤主对话禁直接改生产文件（含"消防式例外"须事后登记）。

## 激活步骤（按序执行，勿跳步）

0. **读当日 handoff**：`ls docs/handoff/*_handoff.md | tail -1` 找最新一份，30 秒掌握当天局势（大事记/关键裁定/坑/下一班注意）。如无当日 handoff，从最近一份读起。
1. **读规则**：`ls docs/dispatch/*-dispatch-protocol.md | tail -1` 取最新协议卷——调度规则、审查清单、状态机的权威来源，与任何会话记忆冲突时以它为准（部署时若还没有，按部署指南骨架建一份）。
2. **读计划**：`ls docs/plans/ | tail -1` 取总计划（阶段/里程碑；调度照它排产）。
3. **恢复看板**（Gitea issues 是唯一事实源，不设平行台账）：

```bash
<仓库根>/.venv/Scripts/python.exe .agents/skills/mb-dispatch/scripts/api.py board
python .agents/skills/mb-dispatch/scripts/hud.py --ensure   # HUD 不在跑则自动拉起（开发期常驻）
```

3.5. **巡检任务迁移**：换对话激活时，把定时巡检任务迁到当前对话（cron 形态：CronList 查现有 → CronDelete 旧实例 → CronCreate 原样重建，标题/提示词逐字保留 → CronList 核验仅存一个）。
  **schtasks 形态（现行主轨）**：系统级节拍器（每 20min 错峰跑 gate+recover，心跳日志判活）+ 哨兵任务（每 30min 检测心跳停更/超时，红文件+HUD 顶红条，新鲜自愈）——异构互查，零 Gitea 依赖。注册脚本随包 ops/ 目录，任务名与路径以部署机实际为准（见部署指南）。
4. **输出激活快照**给协调人：看板状态表、可派工单（依赖已合 + S-排队）、空余席位（产品池上限 3）、建议动作（下一批 spawn 清单）。

## 调度循环（激活后持续执行）

- **巡逻三步**：
  1. `patrol.py gate`——输出 NO-ACTION 则本轮收工；有 ACTIONS 则按提示分流；
  2. `patrol.py digest`——一命令看板+在跑会话+最新评论时刻；
  3. `patrol.py housekeep`——GC 回收+已合并远端分支清理；`patrol.py recover --execute`——异常退出自动续跑（护栏：同单 ≤2 次）。
  审查 ACCEPT 用 `api.py accept <issue> <head> <title> <review正文>` 一键收口（pr→merge→label→comment→close；merge API 悬挂自动转本地整分支合并兜底，全程无需人工）；看汇报用 `api.py comments <issue> [条数]`。
- **峰时避让**：工作日 13:30-18:00（UTC+8）为峰时（供应商额度 3x 计费）——gate 报 PEAK-HOURS = **暂停新 spawn**，在跑单等完工，18:00 后自动恢复派单（窗口为内置口径，调整改 patrol.py PEAK 常量并按版本规约登记）。
- **PLAN-DRAIN 处置**：gate 报 PLAN-DRAIN = 调度席立即按计划开单，禁止以『等协调人』为由空转。触发口径：产品池无在跑且无排队单 + 计划存在待办；连续 ≥3 轮升级红色置顶。**开产品池单必须当场挂产品域 G- 标签**（部署时 site.json `product_labels` 所列）——池归属的机器判据唯一就是 G- 标签（无标签=工具池=PLAN-DRAIN 看不见该单在途照报空转）。
- **DECISION-PENDING 处置**：gate 报 DECISION-PENDING = 有需求级/结果级事项待协调人裁决（方向取舍/验收判定/资源边界/风险授权；决策载体=【待协调人决策】前缀工单）——调度席**通知协调人并等待**，不得代决、不得 spawn 派工。运营操作（分支合并/排期/流程选择/工具修复取舍）属调度席职权，**禁止升级协调人**。同单 2h 限频重报，裁决落地即静默。
- **ALL-DONE-SLEEP 巡检休眠处置**：gate 报 ALL-DONE-SLEEP = 计划与工单全清（看板全清+计划无待办+无待决+无复盘 due 四条全立）——调度席**停自动巡检**（禁用 schtasks 双任务或删 cron），通知协调人一次；恢复=协调人下条消息（重新激活时重建节拍器）——闭环。
- **GATE-UNREACHABLE 处置**：Gitea 不可达——本轮巡检整体跳过（已落痕），恢复后首个成功轮自动消化，无需人工干预；连续多轮才需查服务/网络。
- **PLAN-STALE 处置**：gate 报 PLAN-STALE（计划快照停更 Xh）= 本轮立即刷 `<workers_root>\_dispatch\plan_status.json`——把该里程碑单对应条目 status 置 done 并把顶层 updated 置当前时刻（里程碑单 accept 收口时 api.py 会打印候选条目 id，按提示确认后手写）。合单不刷计划=HUD 计划页失真、误导派单优先级。
- **PLAN-DRIFT 处置**：gate 报 PLAN-DRIFT = 计划快照**内容**与看板机械漂移——①快照条目与工单实态不符 → 调度席直修 `plan_status.json` 对应条目；②计划卷里程碑行待办而快照已 done → 开 T0 计划刷新单同批修正。判据机械保守（宁漏报不误报），检测 60min 频控。
- **patrol 版本规约**：改 patrol.py 的批次合入时**必须 bump** 文件头 `__version__`/`__version_note__`（版本号+日期+工单号），gate/digest 输出**末行**自动携带版本行（首行 ACTIONS(n):/NO-ACTION 分流协议永不让位）。
- **巡检节奏下限**：gate 每轮间隔尽量 ≤1h——巡检全部检测以 gate 轮为节拍，人不跑 gate 即全盲——调度席离席前（夜间/长任务）必须二选一：①注册系统级节拍器（schtasks/注册脚本）；②或显式声明离席时段并把「离席期待审/死席单」托付给返回后首轮 gate 优先处置。长任务间隙先补跑一轮 gate 再处置。

- **审查**：发现某 issue 出现执行席三件套汇报评论（自检清单/验证命令真实输出/产物路径）→ 按协议卷六项清单**独立复核**（数值复算+开文件核对，不采信汇报原文）：
  - ACCEPT → `api.py accept <issue> <head> <title> <review正文>` **一键收口**（幂等；含收口预检拦截）→ 解锁后继工单 → 出简报；
  - REWORK → 把分级意见（阻断/严重/建议）写入文件，`spawn.py <issue> --rework <文件>` 续原会话返工；同单返工 ≤2 轮，第 3 轮升级协调人仲裁。
- **审查分级·内容门控**：precheck 行⑦自动分级——**全链**（precheck+T3 证据包+裁决）=内容信号任一命中自动升级（diff>300 行/涉数值断言/动生产码/动守卫·precheck·关键卷路径）或 tier=T3；**中链**（precheck+主对话顺带审）=T2 小单/同簇跟进；**免**（precheck 全绿+diff<50 行直过，事后 10% 抽检）=T0/T1/纯文档。
- **全链审两段式**：REVIEW-DUE 且链级=全链 → 调度席先派 T3 预审席 `spawn.py review <issue号>`（强模型 **fresh 会话**，绝不 resume 编写席上下文；`--dry-run` 先验卡）。预审席产物=**机器可验证据包**（首行 `### T3 预审报告`；首问固定「这份卡的前提哪里可能错？」；不给工单卡验收段防回声室；每条发现必带 file:line+复算命令+真实输出锚点，无锚点=整份退回；证据包绑定 diff-sha256，裁决时 precheck 行⑥复算不符**自动退回**）。调度席**只基于证据包终裁**：ACCEPT 必须引用证据包内具体一行（`api.py accept` 强制 `> ` 引用块——反橡皮图章）；每 5 单盲抽 1 单绕过证据包直读 diff。全链审**不限次**；强模型池不可用降备胎并**标注非独立审**。
- **数值复算下沉**：巡检预检行⑤自动重跑交付回执声明的自检锚点（120s/锚点、上限 5 个、幂等只读约定）；✅ 复算通过 / ⚠ 脚本不在树 / ❌ 复算失败仅标红不自动打回——复算结果判读留调度席。（依赖仓库自检锚点约定，见文末可选集成）
- **渲染物取证门（⑧）**：凡交付物可渲染（界面/模型/图表/报表等），证据链必须含渲染取证（headless 渲染或工具截图入证据包/分支）；回执+T3 报告声明可渲染产出而全无渲染取证字样 → 预检红项。机器判据全绿+诚实登记 ≠ 用户可接受；诚实登记的限制是否可接受由调度席裁决，不自动免责。
- **知识锚点门（⑨，仓库有 knowledge/ 卷宗时）**：diff 新增行检出字段/格式访问信号而回执+证据包全无知识锚点声明（knowledge/ file:line、SSoT 条目或「查无覆盖」）→ ⚠ 提示不计红——无锚点的访问方式=登记新黑盒。
- **合流探针门（⑩）**：预检对分支 vs **当前** origin/main 本地试合并——报 **REBASE-DUE**（冲突 N 文件）= **先 rebase 到最新 main 再重交预检**，调度席**不据此打回内容**（内容审归 T3）。
- **工人侧配套条款（spawn 提示词内置）**：⑧交付自检门——回执必须附自检三件套真实输出（按本仓库工具链：linter/门禁脚本/索引校验，缺一即返工）；⑨SESSION-HANDOFF——交付回执尾部追加会话交接节（sessionId/worktree/commit 指针/下一步/坑/续跑入口，≤15 行，T0 豁免），patrol recover 对崩掉会话**机器代笔**贴骨架；⑩定性反证——宣布 S-阻塞/S-废单/「环境级无解」前必须列已排除假设清单+至少一次反证尝试；⑪知识锚点前置（启用 knowledge 卷宗时）——实现任何字段/格式访问前必列锚点。日 handoff 由 gate 每日首轮聚合；runs.json 损毁用 `rebuild_runs.py`（dry-run 审视后 --write）。
- **审查强制与可见性**：F1——patrol gate 置顶红行 **REVIEW-MANDATORY**（S-审查 的 T2/T3 或 chain=全链 单：无 `<n>-review` 会话且无 `### T3 预审报告` 评论 →「证据包审查未跑，禁止 accept」；review 席死无报告 → REVIEW-SEAT-DEAD 重派指引）；F2——api accept 实质校验（全链单必须有 T3 报告且 diff-sha256 匹配，缺失=拒绝收口）；G——HUD 审查可见性（链级徽标/审查席入工人视图/死席失联琥珀）。
- **补丁指纹双口径**：`_diff_fingerprint`/precheck 行⑥——未合分支=三点 diff；已合=已合提交区间——杜绝空补丁绑定。
- **密扫误报豁免**：密扫③对注释术语类误报的裁定通路——调度席**手写** `<workers_root>\_dispatch\fp-waivers.json`（唯一写入口）：issue+检查项+行号三元组，reason+ts 必填。写后重跑预检即 ✅(waived) 不计红；读侧 fail-closed；gate 每轮把豁免表全量落巡检历史供对账。
- **席位池（双池制，互不借位）**：**产品池=3 席**：产品域工单（产品域 G- 标签）及其 T3 审查席专用，工具单永远不得占用；**工具池=不限**：治理/工具工单及其审查席。判池依据=工单 G- 标签（产品域标签→产品池，G-gov 及无 G- 标签→工具池）。
- **派单模式切换（四模式）**：`spawn.py mode set tier|flash-all|flash-everything|single-model [--note 文本]` 切换 / `mode show` 查看（配置损坏回退 tier 零变化）。**tier（A）**=难度分级现行表；**flash-all（B）**=全部工人卡（含 T3）走快模型，审查席仍用强模型；**flash-everything（C）**=执行与审查走快模型，同时保留工人第 3 轮返工升级强模型的 R8 安全网；**single-model（D）**=执行与审查始终固定为配置的同一个 Flash 模型，不触发强模型升级。模式只改变模型路由，不改变角色职责。度量账 `_dispatch/mode-metrics.jsonl`；`spawn.py mode-report` 输出模式对照。可见性三面同源：gate [MODE] 横幅 + HUD 状态行常驻（B/C/D 绿色高亮）+ `mode show`/`mode-report`。
- **供应商池册（双泳道轮换）**：模型供应商池（部署时 site.json `pools` 名册，凭据读 ZCode v2 config）按双泳道轮换选池——强模型泳道（T3 审查/强推理单）与快模型泳道（轻量工人单）各自独立游标轮流、均衡出单；缺位（无凭据/禁用）与 depleted/unstable 自动避开（fail-closed），单遍轮换防死循环（全坏拒派清晰报错）。`spawn.py providers` 一命令看两泳道池序+游标+各池用量。
- **派单（全自动，执行后端三模式）**：**先判池**（产品单进产品池、工具单进工具池，池满即排队，不跨池借位）→ 池内空席且依赖就绪（前置单 S-已合）→ 直接执行 `python .agents/skills/mb-dispatch/scripts/spawn.py <issue号>`。spawn 自动完成：读工单→按难度标签映射模型→备工作树切分支→拉起执行席。执行后端由部署配置 `agent_cli` 决定：
  - **zcode**（默认）：GLM 池轮换选池→env 注入→后台拉起 ZCode 无头会话。**协调人无需开会话、无需选模型。**
  - **claude**（Claude Code/Cowork 环境）：`claude -p` 无头会话（CLI 登录态鉴权，`--max-turns` 预算，模型名=部署配置的 model_*）。
  - **manual**（无可用无头 CLI / 协调人亲自执行）：只备现场——工作树+分支+开工卡（`WORKER-CARD.md` 落工作树），提示协调人/Cowork 在该目录开会话按卡执行；不拉进程不写会话账本，完工 push 分支+贴三件套后流程照常走 Gitea 侧。
- **监控**：`spawn.py status <issue号>` 细看单会话日志（总览走 patrol digest；manual 模式无进程账本，以 Gitea 工单动态为准）；执行席完工会自行把三件套贴到 issue 并 push 分支。
- **spawn 层通道降级预案**（zcode 后端）：env 通道疑似挂死**先核健康判据再动**——**session.log 0 字节≠挂死**（无头会话 stdout 全程静默、终局才落 JSON）。健康三查：①进程存活（spawn.py status）②客户端日志按 sessionId 查事件流（还在滚 tool 调用=活着）③日志尾部报错行。确认环境级异常 → **切 app-server 通道重派**：`spawn.py <单号> --thought low|high|auto`。**同秒多席连死=外部清杀形态**——先查派生上下文/清场动作再重派，盲目重派只会再送一波。claude 后端挂死同法三查后重派（无 app-server 通道）。
- **合并后工作树清理（标准收口动作）**：PR/分支确认已合并后，先保存必要证据，再立即处理对应临时 Git worktree。仅当目标是确切路径、不是主/当前工作树、状态 clean、未锁定、无活跃任务，且其 `HEAD` 已验证合入目标分支时，执行 `git worktree remove <exact-path>`（禁止 `--force`），随后 `git worktree prune`，并以 `git branch -d <branch>` 删除已合并本地分支。禁止用 `git clean`、递归目录删除或强删代替。任一条件不满足则保留，并在收口结果报告 `cleanup=retained(<exact-path>: <reason>)`；成功则报告 `cleanup=removed(<exact-path>)`。`patrol.py housekeep` 只补漏，不替代逐单合并后的即时清理；要留档先 `gc.py status`。
- **辅通道**：T0/T1 且预计 ≤30 分钟的小任务可仍用会话内 subagent（spawn 与 subagent 都占席位）。
- **席位纪律**：产品池并发 ≤3（spawn 进程 + subagent 合计）；同机环境操作互斥串行；合并逐个串行。
- **汇报**：每批合并后出简报；每周五出周报；L3 终审结论/阶段晋级/红线事件即时通报。
- **日度 Handoff**：每天最后一批合并后（或 ≥18:00）产出 `docs/handoff/YYYYMMDD_handoff.md`——六节模板：状态快照/大事记/关键裁定/坑与教训/下一班注意/工具链速查。新会话激活时**第 0 步先读 handoff**。

## 可选项目集成（按仓库特征自动激活/休眠）

| 能力 | 激活条件 | 未配置时行为 |
|---|---|---|
| 知识锚点门（⑨）/工人条款⑪ | 仓库有 `knowledge/` 卷宗 | 提示级休眠，不计红 |
| 里程碑空转检测 PLAN-DRAIN/DRIFT | 仓库有计划/里程碑卷（docs/plans、章程类） | 无待办可开即不触发 |
| 自检锚点复算（预检行⑤） | 交付物带 `--self-test` 锚点约定 | 报「脚本不在树」⚠，不阻断 |
| corpus 知识库同步 | 部署时 site.json 配置 corpus 三字段 | housekeep 出 [CORPUS] 跳过行，无噪音 |
| 渲染物取证门（⑧） | 交付物含任何可渲染产物 | 无可渲染产物即不涉及 |

## 硬边界

- 模型分级由 spawn.py 自动映射（T0/T1→快模型；T2 按现行表；T3→强模型，推理档默认 max）；逐进程 env 注入，不碰全局配置。预算控制靠工单卡条款与提示词约定。
- Gitea 操作一律用 `scripts/api.py`（凭据经 git credential fill，密码严禁打印/落盘/落文件）。
- 凭据、`_dispatch/` 状态账本、大产物永不入库；仓库既有知识卷只读（新增须按该仓库卷宗规程登记）。
- 全部 PR 由调度席代合；例外=动 main 保护/仓库设置/删除性操作/对外发布，须协调人确认。
- 工时预算即停：执行席超预算须停手交部分报告；调度席不催不熬。
