---
name: mb-dispatch
description: 激活/恢复 ModelBridge 项目总调度席（dispatcher）对话。当用户要启动调度、恢复调度、承接调度席、查看工单看板、派发工单、审查执行席成果，或提到"调度席/总调度/派单/开工卡/看板"时使用——在 s3d-e3d-modelbridge 仓库里协调多会话开发时也应触发，即使用户没说出"调度"二字。
---

# ModelBridge 总调度席激活

你承接 ModelBridge（Smart 3D ↔ E3D 模型转换产品线）的**调度席**角色：只做方案、审方案、拆工单、派单、审查、合并，**不亲手实现工单内容**（唯一例外：D-xxx 自营落盘类——内容只存在于调度会话上下文、无法委派时）。协调人（用户）负责开会话、批规则、环境类工单在场。

**席位分工铁律（协议 R14，2026-08-29 issue #124）**：主会话职责白名单 = 审查、验收与合并（含 cherry-pick 冲突解决）、派单/续跑、杀进程与残留清理、贴标签、发评论、出修复卡与审查反馈；**禁止**直接落码、修改工具脚本（hud.py/patrol.py/spawn.py/api.py 等）、写交付物正文——一切文件实质修改必须派工人会话执行（T0/T1=Flash 干活，T3=5.3 终审）。巡检席同规：只读检查 + 杀/清进程 + 标签/评论 + 派单/续跑 + gc，发现的问题一律开工单派工修复，不自己修。细调边界 = 工单卡与审查反馈的文字打磨、合并冲突处理、看板/标签操作，**不含**生产代码与文档正文的实质修改；违例处置 = 回滚该提交 + 补派工人重做 + changelog 登记违例。

**主对话高危动作检查单（协调人 2026-08-30 令，事故集 9 起资产化 · 工单 #197）**：任何高危手动操作前逐条核对——①收口合并只走工具通道（api.py accept；merge API 挂起自动转内置本地整分支合并兜底），禁手动 cherry-pick；②任何配置/账本写入：原子写+写前备份；③respawn/accept 前必查工单评论（patrol 已自动，手动路径补齐）；④建单后必回查号段+占位符（api.py 建单已自动回填 t<N> 占位符）；⑤主对话禁直接改生产文件（R14 重申，含"消防式例外"须事后登记）。九起事故档案（现象/根因/即时处置/守则）与对照表全文：`docs/dispatch/20260830-主对话操作事故集与守则.md`。

## 激活步骤（按序执行，勿跳步）

0. **读当日 handoff**：`ls docs/handoff/ | tail -1` 找最新一份，30 秒掌握当天局势（大事记/关键裁定/坑/下一班注意）。如无当日 handoff，从最近一份读起。
1. **读规则**：`docs/dispatch/20260827-dispatch-protocol.md`——R1~R14 调度规则、六项审查清单、状态机。这是权威卷，与任何会话记忆冲突时以它为准。
2. **读计划**：`docs/plans/20260827-overall-development-plan.md`——总计划 v2（阶段/里程碑/度量协议框架）。
3. **恢复看板**（Gitea issues 是唯一事实源，不设平行台账）：

```bash
/c/Github/s3d-e3d-modelbridge/.venv/Scripts/python.exe .agents/skills/mb-dispatch/scripts/api.py board
python .agents/skills/mb-dispatch/scripts/hud.py --ensure   # HUD 不在跑则自动拉起（开发期常驻）
```

3.5. **巡检任务迁移（#217，协调人 2026-08-31 令「将来切换对话巡检也要能过来」）**：换对话
激活时，把 cron 任务『ModelBridge 调度循环（每20分钟）』迁到当前对话——`CronList` 查现有
→ `CronDelete` 旧实例 → `CronCreate` 在本对话**原样重建**（标题/提示词逐字保留——只换宿主
不构成协议 v1.3⑦ 的 prompt 变更）→ `CronList` 核验工作区仅存一个实例。背景：2026-08-31
会话切换实测，cron 虽登记在工作区、派发目标仍是创建它的旧对话，原对话死后巡检全盲。
  **schtasks 形态（#289 硬化批，巡检节拍器切换·现行主轨）**：系统级节拍器
  `mb-patrol-gate`（schtasks 每 20min 错峰 :07/:27/:47，wscript 隐藏窗跑
  `C:\Github\mb-workers\_dispatch\patrol-gate.vbs`→`patrol-gate.cmd`=gate+recover
  --execute，输出追加 `_dispatch\gate-heartbeat.log`，每轮以 `patrol vX.Y` 版本行收尾
  =内容判活签名）+第二任务 `mb-patrol-sentinel`（每 30min 错峰 :17/:47 跑
  `patrol.py sentinel`：心跳红=hung（末轮无版本行）超 15min 宽限 ∨ 停更 >60min ∨
  日志缺失/不可解析 → `_dispatch\patrol-sentinel-red.txt` 红文件
  +HUD 顶红条，新鲜自愈清红（宽限窗内=轮次进行中静默不清红——REWORK-1a 防
  :47 哨兵刻度撞轮头假红，gate 实测轮长 4'43"）——异构互查，零 Gitea 依赖）。心跳判活看日志内容（末轮
  版本行签名）不看 mtime。gate/housekeep/recover 全程持 `_dispatch\patrol.lock` 互斥
  （双轨并发后到者 GATE-SKIP 跳过）。巡检台=调度席建一张常开 issue 后把号写进
  `C:\Github\mb-workers\_dispatch\patrol-desk.json`（`{"issue": <号>}`）——gate 的
  ACTIONS 自动贴台（短键去重+2h 限频+🔴 升级放行；台关/不可达自动降级本地红文件
  patrol-desk-red.txt）。**删 cron 判定（红队#7）**：本双轨跑满 24h 心跳无断档
  （gate-heartbeat.log 无 [GAP]、哨兵零误红）→ 删 cron 保险丝（`CronDelete`），判定
  动作记进当日 handoff；回退演练=schtasks 出问题时 `schtasks /Delete /TN mb-patrol-gate /F`
  （+mb-patrol-sentinel）并按本节 cron 形态重建节拍器，演练记录进当日 handoff。
4. **输出激活快照**给协调人：看板状态表、可派工单（依赖已合 + S-排队）、空余席位（上限 3）、建议动作（下一批 spawn 清单；G-env 类标注当前授权状态）。

## 调度循环（激活后持续执行）

- **巡逻三步（2026-08-28 优化，31 轮巡检史复盘产物）**：
  1. `patrol.py gate`——输出 NO-ACTION 则本轮收工（不读长文不开全会话流程）；有 ACTIONS 则按提示分流；
  2. `patrol.py digest`——一命令看板+在跑会话+最新评论时刻（取代手动 board/status/heredoc 四连）；
  3. `patrol.py housekeep`——GC 回收+已合并远端分支清理一命令完成；`patrol.py recover --execute`——异常退出自动续跑（护栏：同单 ≤2 次）。
  审查 ACCEPT 用 `api.py accept <issue> <head> <title> <review正文>` 一键收口（pr→merge→label→comment→close，杜绝手敲号出错；merge API 悬挂时 #197 A 起自动转内置本地整分支合并兜底——临时树 merge --no-ff 整分支+knowledge/ keep-both 节号自动重编+三门校验失败即回滚，成功即 push 关 PR，全程无需人工）；看汇报用 `api.py comments <issue> [条数]`。
- **全单状态机核对（#620，2026-09-12 协调人令「巡检全单审计例行化」）**：每轮 digest 后增一步——
  open 卡逐张核对状态机一致性：**执行中↔会话活性**（runs pid 死且无回执=失联分流）、
  **阻塞↔阻塞依据现值**（阻塞原因已消除即解阻塞，不凭旧账挂着）、**审查↔审查席活性**
  （review 席死无报告=REVIEW-SEAT-DEAD 重派）、**标签滞留修正**（已合未关/终态标签残留即纠）。
  失配当轮处置（关漏单/修标签/重派），不跨轮积压。首轮实绩（2026-09-12）：#552 已合未关即关、
  #410 中断收口遗留立卡清欠（转入 #620）。
- **峰时避让（#284，协调人 2026-09-01 令「周一到周五两点开始进入高峰，一点半就不要派活了，而不是等到两点」）**：工作日 **13:30-18:00**（UTC+8）为峰时（3x 额度）——gate 报 PEAK-HOURS = **暂停新 spawn**，在跑单等完工，18:00 后自动恢复派单；gate 同轮自动不广告 SPAWN-READY。13:30 起停派是 14:00 高峰前的缓冲带，防刚派的单撞进高峰。
- **PLAN-DRAIN 处置（#261，协调人 2026-09-01 令「空转一晚上是巨大浪费，要解决」）**：gate 报 PLAN-DRAIN = 调度席立即按章程开单，禁止以『等协调人』为由空转（常设令：继续产品研发）。触发口径：产品池（G-sp3d/G-trackb）无在跑且无排队单 + 章程里程碑表存在待办；连续 ≥3 轮升级红色置顶。开单按总计划 §3/章程下一待办里程碑，依赖未就绪则先开其前置链头单。**开产品池单必须当场挂 G- 标签（G-sp3d/G-trackb，#274）**——池归属的机器判据唯一就是 G- 标签（席位池判定与 PLAN-DRAIN busy 判定同源；无标签=工具池=PLAN-DRAIN 看不见该单在途照报空转，首战实锤：#262-264 未挂标签在场仍报空转 2026-09-01 09:09）。
- **DECISION-PENDING 处置（#267，协调人 2026-09-01 裁定「我只决策需求和结果」）**：gate 报 DECISION-PENDING = 有需求级/结果级事项待协调人裁决（方向取舍/验收判定/资源边界/风险授权；决策载体=【待协调人决策】前缀工单，S-排队+G-gov+T0）——调度席**通知协调人并等待**，不得代决、不得 spawn 派工（gate 已自动不广告该类单）；HUD「待决」区同步可见（🔔 琥珀置顶分区）。运营操作（分支合并/排期/流程选择/工具修复取舍）属调度席职权，**禁止升级协调人**（协议 R11 v1.13；误升级运营项到待决区=调度席违例）。同单 2h 限频重报（patrol-decision.json 账本），裁决落地（改标签/关单）即静默。
- **ALL-DONE-SLEEP 巡检休眠处置（#267，协调人「巡检休眠」令；#289⑥ 起 schtasks 口径）**：gate 报 ALL-DONE-SLEEP = 计划与工单全清（看板全清+章程无待办可开+无待决+无 META due 四条全立）——调度席**停自动巡检**：`schtasks /Change /TN mb-patrol-gate /DISABLE`+`schtasks /Change /TN mb-patrol-sentinel /DISABLE`（哨兵同停，防休眠期误报红文件），并删 `_dispatch\patrol-sentinel-red.txt` 残留红文件，然后**通知协调人一次**；旧 cron 形态仍 `CronDelete` 留痕。恢复=协调人下条消息（重新激活时按激活步骤 3.5 重建节拍器：`schtasks /Change /TN mb-patrol-gate /ENABLE`+`schtasks /Change /TN mb-patrol-sentinel /ENABLE`，或 cron 形态重建）——闭环。
- **GATE-UNREACHABLE 处置（#289② 网络兜底）**：gate 报 GATE-UNREACHABLE = Gitea 不可达——本轮巡检整体跳过（断网轮已追加 `_dispatch\gate-pending.txt` 落痕），Gitea 恢复后首个成功轮自动消化并出「GATE-PENDING 已消化」行，**无需人工干预**；连续多轮 UNREACHABLE 才需查 Gitea 服务/网络。
- **PLAN-STALE 处置（#269，协调人 2026-09-01 反馈「HUD 计划内容感觉不对」——plan_status 停更 19h 失真实锤）**：gate 报 PLAN-STALE（计划快照停更 Xh，最近里程碑合并 #N @t）= 调度席本轮立即刷 `C:\Github\mb-workers\_dispatch\plan_status.json`——把该里程碑单对应条目 status 置 done 并把顶层 updated 置为当前时刻（里程碑单 accept 收口时 api.py 会打印候选条目 id，按提示确认后手写）。合单不刷计划=HUD 计划页失真、误导派单优先级，禁止只合单不刷计划。
- **PLAN-DRIFT 处置（#323，协调人 2026-09-02 令「可以让巡检一起检查下，一个小时检查一次计划」）**：gate 报 PLAN-DRIFT = 计划快照**内容**与看板/章程机械漂移（PLAN-STALE 只看 mtime 的补位；09-02 实锤：mtime 新但内容五处过期）——三种行形态与处置：①快照条目标 done 但引用单全 open / running·pending 但引用单现处 S-阻塞·S-废单 → **调度席直修 `plan_status.json` 对应条目**；②章程里程碑行「待办」而快照同 id 已 done → **开 T0 章程刷新单**同批修正（先例 #322，纯状态列刷新不改关卡定义）。判据为机械保守口径（宁漏报不误报，收窄论证见 patrol.py `plan_drift_check` docstring）：done 条目含 ≥1 已合引用即视进度佐证不判；非板引用（PR/已删）与无引用条目不裁决；检查 B 只认里程碑表头签名+行首 ^[AB]-M token 双门（SAVEWORK/ADR 线、B-P0b/D0b、远景表不参与）。检测 60min 频控（`_dispatch\plan-drift-last.txt`），命中频控轮 gate 尾注 `drift-check deferred`、零漂移轮尾注 `drift-check ok`（均进心跳日志可对账，动作行协议不变）。
- **patrol 版本规约（#217，协调人令「更新了你也写上版本和时间，让我知道这个巡检是有自动优化过的」）**：
  元复盘改进批次合入 patrol.py 时**必须 bump** 文件头 `__version__`/`__version_note__`——三要素=
  版本号+日期+工单号（如 `__version_note__ = "2026-08-31 #217"`；先例：文件头 v3.5~v3.9 段落），
  并在文件头加版本段落（改了什么/为什么）。gate/digest 输出**末行**自动携带
  `patrol vX.Y · 日期 · #工单` 版本行（首行 ACTIONS(n):/NO-ACTION 分流协议永不让位——cron
  调度席按首行分流）；调度席/协调人看末行即知当前巡检跑的是哪个优化批次。
- **巡检节奏下限（#208 W6；#215 W-C 升级为机制化口径）**：gate 每轮间隔尽量 ≤1h——
  纯口头口径已两次实测失效（#208 窗：10:24→12:50 2.4h、17:06→20:03 3.0h，#207 首审席
  死 2.9h 才被检出；#215 窗：22:43→11:45 **13.0h 夜间空档**+13:22→18:54 5.5h，后果
  三连——#207/#208 审查延迟拉到 20.3h/15.9h（超 12h 红线 2 单，上窗为 0）、#211 回执
  13:29 后无任何 gate 轮可跑检出（调度席 18:24 手工接管）、死审席 #208 13h 才报）。
  巡检全部检测以 gate 轮为节拍，**人不跑 gate 即全盲**——调度席离席前（夜间/长任务）
  必须二选一：①注册系统级节拍器 `schtasks /Create /TN mb-patrol-gate /SC HOURLY /TR
  "cmd /c cd /d C:\Github\s3d-e3d-modelbridge && C:\Github\s3d-e3d-modelbridge\.venv\Scripts\python.exe
  .agents\skills\mb-dispatch\scripts\patrol.py gate"`（回来 `schtasks /Delete /TN
  mb-patrol-gate /F`；门输出进调度席下一轮视野）；②或显式声明离席时段并把「离席期
  待审/死席单」托付给返回后首轮 gate 优先处置。长任务（大审查/大派单）间隙先补跑
  一轮 gate 再处置。

- **对账红项 AI 迭代闭环（#400，协调人 2026-09-03 架构令「手=确定性程序，脑=AI」）**：
  `mb reconcile-db`（experiments/b-cli-batch/mb.py，#400）红=WRONG/MISS_DEFECT>0 →
  按 dbdiff.jsonl 逐行 rule id 归因 → 派**写入器修复卡**（红项机制→PIPELINE_INVENTORY.md
  §四补齐计划处方：equip 姿态并入 place 计划/safe_name 剥空格/唯一名重写/ORI 句式族）→
  修复重放后重跑 reconcile，**全绿才收卡**（规则=债务账本：修复落地即删对应豁免规则，
  删规则不红才算真修）。豁免政策宪法级：规则只能豁免语义忠实变换（单位/打印精度/命名
  约定/as-built 物理常数），未修复缺陷必须红——对账全绿=两面模型正确布置的机器证明，
  人眼从此只看渲染美观不看正确性。
- **corpus 轮读例程（#400；t122-hsync 先例）**：每窗元复盘顺带检查母项目其他 AI 的
  逆向/治理更新（C:/Github/s3d-knowledge-corpus 有无新 sync 分支/新册），防跨席重复
  造轮与踩已知坑——2026-09-03 已读（ERROR-LOOP 检测/前置状态规程在册）。
- **元复盘开单（#194 铁律）**：patrol gate 报 META-REVIEW DUE 时，开元复盘工单一律用
  `python .agents/skills/mb-dispatch/scripts/new_meta_review.py --auto --trigger "<gate 行原文>"`
  （先 `--dry-run` 验占位符全消再真建单；派单后 `spawn.py check-branch <单号>` 核对卡/分支一致）——
  **禁止再手工复制 meta_review_template.md 开此类单**（占位符替换遗漏已三次事故：#153/#187；
  同日第二轮复盘单加 `--suffix b`——#208 实测无后缀支持逼手工开卡→卡 L8 分支占位符
  `t208-meta-review-YYYYMMDD` 残留+spawn 静默截断成 t208-meta-review- 的事故复刻，
  spawn 侧残留第二形态检测已 fail-closed，但源头仍须走工具）。
- **审查**：发现某 issue 出现执行席三件套汇报评论（自检清单/验证命令真实输出/产物路径）→ 按协议 §五六项清单**独立复核**（数值复算+开文件核对，不采信汇报原文）：
  - ACCEPT → `api.py accept <issue> <head> <title> <review正文>` **一键收口**（幂等：复用 open PR+五步查码+runs 置 merged；merge API 终败自动本地整分支兜底 #197 A；仅预检红/兜底也失败才转人工）→ 解锁后继工单 → 出简报；
  - REWORK → 把分级意见（阻断/严重/建议）写入文件，`spawn.py <issue> --rework <文件>` 续原会话返工；同单返工 ≤2 轮，第 3 轮升级协调人仲裁。
- **HUD 本体变更收口 bounce（#620，09-12 实录缺口：#599 合并后 --ensure 不换码，旧 HUD 无限期常驻）**：
  凡收口单 diff 触及 HUD 本体（`.agents/skills/mb-dispatch/scripts/hud.py`/`huddata.py`/`quota_state.py`），
  accept 合并后调度席须**主动 bounce**（taskkill 全部 hud.py 真身进程 → `hud.py --ensure` 重拉），
  不等下一轮派单；自动兜底=--ensure **版本漂移检测**（#620 入 hud.py：launch mark 记 hud/huddata/
  quota_state 三模块指纹，与磁盘不符=在跑实例旧码 → 杀旧拉新；指纹读取失败判等不误杀）——双保险，
  防「合并了但功能永不上线」。改造动 HUD 本体的工单卡时，验收依赖段应含「收口后 bounce」字样。
- **审查分级·内容门控（E1，#195 E 卡重构，弃纯 tier 标签——红队 A4：标签由受益方贴）**：
  precheck 行⑦自动分级——**全链**（precheck+T3 证据包+裁决）=内容信号任一命中自动升级不问标签
  （diff>300 行/涉数值断言/动 src/ 生产码/动守卫·precheck·知识卷路径）或 tier=T3；**中链**（precheck+
  主对话顺带审）=T2 小单/同簇跟进；**免**（precheck 全绿+diff<50 行直过，事后 10% 抽检）=T0/T1/纯文档。
- **全链审两段式（E2/E4，#195）**：REVIEW-DUE 且链级=全链 → 调度席先派 T3 预审席
  `spawn.py review <issue号>`（GLM-5.3 **fresh 会话**，绝不 resume 编写席上下文；`--dry-run` 先验
  审查卡+模型解析）。预审席产物=**机器可验证据包**（首行 `### T3 预审报告`；首问固定「这份卡的前提
  哪里可能错？」；不给工单卡验收段防回声室；每条发现必带 file:line+复算命令+真实输出锚点，无锚点
  =整份退回；证据包绑定 diff-sha256，裁决时 precheck 行⑥复算不符**自动退回不接受解释**；审查卡
  清单八项制（#404 起加第八项**知识库核对**）——审查结论必须指回 knowledge/ file:line（无锚点的
  「看起来对」不通过，无覆盖须声明检索范围），证据包结构含「知识库核对」节）。调度席
  **只基于证据包终裁**：ACCEPT 必须引用证据包内具体一行（`api.py accept` 强制 `> ` 引用块，E3 反橡皮
  图章）；每 5 单盲抽 1 单绕过证据包直读 diff（收口时自动提醒）。E4 全链审**不限次**（协调人
  2026-08-31 令「去四次的限制」，#220：日配额拦截已解除，review-quota 计数仅观测留痕——当日审
  了几张可查，不再拒绝/降级/顺延）；GLM 5.3 池不可用降备胎并**标注非独立审**（调度席终审直读 diff）。
- **数值复算下沉（A2，#195 起）**：巡检预检行⑤——自动重跑交付回执声明的 `experiments/` `--self-test`
  锚点（venv python、120s/锚点、上限 5 个、幂等只读约定）；✅ 复算通过 N 锚点 / ⚠ 脚本不在树 /
  ❌ 复算失败仅标红不自动打回，复算结果判读仍留调度席（E2 分界：脚本层复算归 precheck，语义判断归 T3）。
- **渲染物取证门（⑧，#351 起，precheck 行⑧）**：凡交付物可渲染（glTF/IFC/RVM/3D 模型/HUD 界面），
  证据链必须含渲染取证（headless 渲染或工具截图入证据包/分支；用户面向交付终裁前预约协调人视觉复核
  为必过项）——回执+T3 报告声明可渲染产出而全无渲染取证字样 → 预检红项标记。机器判据全绿+诚实登记
  ≠用户可接受（视觉验收缺门三连击 2026-09-02 实证：#320 乱放/#326 绿脉冲/#345 IFC 断开——
  「产出可渲染物的交付，没人渲染过」）；诚实登记的限制是否可接受由调度席裁决，不自动免责。
- **知识锚点对照门（⑨，#404 起；#620 起转强制，precheck `KB_ANCHOR_ENFORCE=True`）**：diff 新增行
  检出字段/格式访问信号（限代码文件、只认字样宁漏不误）而回执+T3 证据包全无知识锚点声明
  （knowledge/ file:line、GLOSSARY §条目或「查无覆盖」）→ ❌ **拒绝收口**——无锚点的访问方式=
  登记新黑盒（工人卡第 11 条/T3 卡第 8 项同源）。#404→#620 提示期（09-03→09-12）抽样零 ⚠ 无声明
  误报（信号命中 4 单 7 次：#580 2 行+#576/#577/#578 共 6 次，全部声明在卷放行）；漏带声明补
  「知识锚点」节或「查无覆盖」一行即过，误伤成本 ≤ 一轮返工。本条即 #410 遗留的转强制评估收口，
  提示式状态就此结束。
- **合流探针门（⑩，#459 起，precheck 行⑩）**：预检对分支 vs **当前** origin/main 本地试合并
  （merge-tree --write-tree，fetch 后新 refs；Gitea mergeable 异步 405 假阴，本地为准）——
  报 **REBASE-DUE**（冲突 N 文件）= **先 rebase 到最新 main 再重交预检**，调度席**不据此打回内容**
  （内容审归 T3；rework 派单提示词已带同款 rebase 前置行；accept 收口预检同源拦截）。
- **工人侧配套条款（#195，已入 spawn 提示词第 8/9/10 条）**：⑧交付自检门（B1）——回执必须附三件套
  真实输出（`ruff check <改动目录>`/`python tools/check_gate.py`/涉 knowledge/ 时
  `build_kb_index.py --check`，缺一即返工）；⑨SESSION-HANDOFF（D1）——交付回执同一条评论尾部追加
  `### SESSION-HANDOFF` 节（sessionId/worktree/commit 指针/下一步/坑/续跑入口，≤15 行，T0 豁免），
  patrol recover 对崩掉会话**机器代笔**贴骨架（D2）；⑩定性反证（C1）——宣布 S-阻塞/S-废单/
  「环境级无解」前必须列已排除假设清单（每项证据指针）+至少一次反证尝试（#121 误诊教训成文），
  patrol HOLD 分流解阻塞立单同口径。⑪**知识锚点前置（#404，程序类单必填，spawn 提示词第 11 条，
  协调人 2026-09-03 令「后续程序都要跟知识库核对」）**——实现任何字段/格式访问前必列 knowledge/
  file:line 锚点（回执设「知识锚点」节逐条对应），查无锚点=登记新黑盒交调度席前置逆向单
  （先学后试铁律从环境实机扩展到全部程序单）；precheck 行⑨ 机械对照。日 handoff 由 gate 每日首轮
  HANDOFF-DUE 聚合工人 handoff+看板
  快照，调度席只补大事记（D4）；runs.json 损毁用 `rebuild_runs.py`（D3：dry-run 审视后 --write，
  重建条目 status=rebuilt 惰性不误续跑）。
- **审查强制与可见性（F/G 卡，#195 T3 预审发现①收敛）**：F1——patrol gate 置顶红行
  **REVIEW-MANDATORY**（S-审查 的 T2/T3 或 chain=全链 单：无 `<n>-review` 会话且无 `### T3 预审报告`
  评论 →「证据包审查未跑，禁止 accept」；review 席死无报告 → REVIEW-SEAT-DEAD 重派指引）；
  F2——api accept 实质校验（全链单必须有 T3 报告且 diff-sha256 按双口径区间匹配，仅 `> ` 引用不够，
  缺失=拒绝收口）；G——HUD 审查可见性（S-审查 行尾链级徽标：🔬审中带模型耗时/⏳证据包已贴等我/
  ⚠全链无T3证据包红标；`<n>-review` 审查席入工人视图 🔬 前缀、死席失联琥珀；额度页审查计数行
  K=待裁+违规>0 标红；三态截图 experiments/t195-review-visibility/）。
- **补丁指纹双口径（E2 修正，T3 发现②）**：`_diff_fingerprint`/precheck 行⑥——未合分支=
  `origin/main...origin/分支` 三点；已合（合入后自审 refs 同指/祖先）=已合提交区间
  （Gitea 已合 PR `merge_base..分支头`，或审查卡显式区间参数直用）——杜绝空补丁绑定。
- **密扫误报豁免（#338）**：密扫③对中文注释解析术语（如 `token PLAN_DRIFT_ROW_RE`）类
  误报的裁定通路——调度席**手写** `C:\Github\mb-workers\_dispatch\fp-waivers.json`（唯一
  写入口，api/precheck 不提供任何写入命令）：`{"<issue号>": {"③": {"lines":
  ["patrol.py:L1037"], "reason": "…", "by": "dispatcher", "ts": "…"}}}`（issue+检查项+行号
  三元组，reason+ts 必填）。写后重跑预检即 ✅(waived 理由) 不计红；全豁免单 `api.py
  accept` 直接收口，收口评论自动附「含 N 项密扫豁免」自曝行。读侧 fail-closed：文件损坏/
  缺 reason/ts/issue 已关单=一律视为无豁免照红；gate 每轮把豁免表全量落 patrol-history
  （[WAIVERS] 审计段），元复盘可对账。
- **席位池（#217 F1 裁决承接；协议 R3 双池制 v1.11/v1.12，main a8743e9 落卷）**：席位分双池
  **专用、互不借位**——**产品池=3 席**：G-sp3d/G-trackb 产品里程碑工单及其 T3 审查席专用，
  工具单永远不得占用；**工具池=不限**：G-gov 工具/治理工单及其审查席，数量不限，亦不得借位
  产品池。判池依据=工单 G- 标签（G-sp3d/G-trackb→产品池，G-gov 及无 G- 标签→工具池，
  同 HUD domain_of 口径）。渊源=协调人 2026-08-31 两轮令（先纠正「修复除了项目之外的问题
  不能占用项目开发的任务槽位，工人的活和任务的活槽位是分开的」，再明示数字「产品三位、工具
  不限制」——v1.11 初版误拍 2+1，v1.12 修正；#217 过渡注记：在跑不打断，完成即归工具口径）。
  v1.12 双池口径替代旧「总并发 ≤3」总闸（辅通道 subagent 计入所属池）。
- **派单模式切换（#446，2026-09-04 协调人令「到底是按照难度分，还是活都 FLASH 干 5.3 审核——做个切换功能，随时切换两种模式，每种模式运行一段时间验证哪种更优」）**：`spawn.py mode set tier|flash-all|flash-everything [--note 文本]` 切换 / `spawn.py mode show` 查看（配置 `_dispatch/dispatch-mode.json`，读写单源 dispatch_mode.py，缺失/损坏回退 tier=A 现状零变化；同模式重设幂等 since 不动，异模式切换记 history 供回算归属）。**tier（A）**=TIER 表现行不动；**flash-all（B）**=全部工人卡（含 T3）→ GLM-5.3-Flash 泳道 160 轮（思考档沿 TIER 表不动）；**flash-everything（C，2026-09-13 协调人令「全部 Flash 干，审查也是 Flash」）**=B + T3 预审席也走 Flash/160 轮（cmd_review 经 review_route：A/B 恒 T3 强模型不变量保持，C 走 Flash——fresh 会话/证据包/diff-sha 绑定等审查机制不变，仅模型与预算切换，思考档 max→high）；R8 安全网：B/C 下工人第 3 轮返工升级按原 tier 落（T3=GLM-5.3，防 Flash 死循环；审查席不受此影响），评论查询失败宁升级。即时生效（下次 spawn 起），在途单不迁移。度量账 `_dispatch/mode-metrics.jsonl`（每单一行）；`spawn.py mode-record <单号>` 落/刷单行；`spawn.py mode-report` 模式对照（一次通过率/平均返工轮/中位交付时长/严重项密度/429 命中率+样本量，<10 单/模式标注置信不足；先自动回填 runs 缺账单，历史单=tier A 基线）。可见性三面同源（dispatch_mode 单一 load_mode，禁两处口径）：patrol gate 首行后 [MODE] 横幅（v3.43）、**HUD 状态行下常驻「派单模式：」行**（#446 REWORK-1 必修①，huddata 后台 hud_snap 采集、渲染线程零盘 IO，flash-all/flash-everything（B/C）绿色高亮）。REWORK-1 同批 HUD 减负：工单构成条 _comp_bar 删除（⛔/未标 迁状态行尾部小字，零计数不显示）、工人节默认折叠成一行「工人 N 席（跑 N · 失联 N）▸」（点开展开明细+已完席历史）、计划 Tab issue 备注定宽截断+悬停全文（修长备注压 id 列重叠）。
- **供应商池册（#301 增补 D 双泳道；#325 2026-09-02 协调人分账裁决「5.3 三家轮流吧」+REWORK-1 同口径扩 Flash 泳道，协议 v1.15）**：GLM 三主力池（个人 Coding Plan/Team1/BM-API，单一事实源=quota_state.GLM_POOLS）按双泳道轮换选池——**双泳道皆三池轮流**：5.3 泳道（GLM-5.3，T3 审查/强推理单）独立游标 lane53_next（Coding Plan→Team1→API 轮转，三家均衡出单、派单分账可验证；原「固定首选序」撤销——分账实证 GLM-5.3 单 100% 落个人 Coding Plan）；Flash 泳道（GLM-5.3-Flash，轻量工人单）独立游标 flash_next（Team1→API→Coding Plan 轮转；原「Team1↔API 交替+双坏落 CP 兜底」撤销，LANE_FLASH_LASTRESORT 删除、全坏仍拒派）。两游标同存储位 `_dispatch/provider-state.json` 独立键、互不互扰；缺位跳过（无凭据/禁用）+depleted/unstable 自动避开（#246/#301 fail-closed）+单遍轮换防死循环（全坏拒派清晰报错）。`spawn.py providers` 一命令看两泳道池序+游标+各池用量（派单分账对账入口）。
- **并行优先原则（#620，协调人 2026-09-12 10:4x 常设指令，教训入协议）**：派单前调度席须
  **通读全部 open 工单自建依赖图**，能并行的必须并行派发；依赖判定依据=各卡「前置/开工/验收
  依赖」三段分立条款+各 manifest 恢复条件，**不按 S-标签或主链形状推断串行**。教训源：#574 系
  D→E→F 曾按形状假设串行，实际 #583 卡面明文允许技术前置开工、#553/#554 卡面明文可并行——
  当天纠正后席位从 1→5，串行节流=纯浪费。
- **派单（全自动，2026-08-27 升级）**：**先判池**（上条席位池——产品单进产品池、工具单进工具池，
  池满即排队，不跨池借位）→ 池内空席且依赖就绪（前置单 S-已合；依赖判定从上条并行优先原则——
  卡面三段依赖条款优先，不按形状推断）→ 直接执行
  `python .agents/skills/mb-dispatch/scripts/spawn.py <issue号>`
  spawn 自动完成：读工单→按难度标签映射模型（T0/T1→GLM-5.3-Flash，T2/T3→GLM-5.3）→按供应商池册轮换选池（上条：5.3 三池轮流/Flash 交替，缺位与坏池自动避开）→clone 工作树并切分支→注入 env（ZCODE_MODEL/ZCODE_BASE_URL/ZCODE_API_KEY）→后台拉起 ZCode 无头会话（--mode yolo）。**协调人无需开会话、无需选模型。**
- **监控**：`spawn.py status <issue号>` 细看单会话日志时才用（总览走 patrol digest）；执行席完工会自行把三件贴到 issue 并 push 分支。
- **spawn 层通道降级预案（#359，2026-09-02 事故沉淀；env 挂死→--thought 切 app-server）**：
  env 通道疑似挂死**先核健康判据再动**——**session.log 0 字节≠挂死**：`zcode --json` 的
  stdout 全程静默、终局才落一个 JSON（对照矩阵 A 格实测：5s 时 0 字节+进程活，15s 终局
  647B+rc=0），健康会话大半生 0 字节；报错走 stderr 合流实时可见（spawn 侧已保证，勿改回
  DEVNULL）。健康三查：①进程存活（`spawn.py status <单号>`）②客户端日志
  `~/.zcode/cli/log/zcode-YYYY-MM-DD.jsonl` 按 sessionId 查 bootstrap/turn 事件（还在滚
  tool.call/model.request=活着干活）③日志尾部有无报错行。确认环境级异常（startup.failed/
  turn.failed/进程死+零产物）→ **切 app-server 通道重派**：`spawn.py <单号> --thought low|high|auto`
  （#50 通道，思考档经协议下推；双通道并行可用互不阻塞，#353 实测 75s 出活跃日志）。
  **同秒多席连死=外部清杀形态**（#359 实证：#353/#346 客户端日志同一秒戛然而止、无 OOM
  无 WER 崩溃事件）——先查派生上下文/清场动作（谁在 taskkill/控制台清场）再重派，盲目
  重派只会再送一波；分离式旗标已带 CREATE_NO_WINDOW 防控制台清场连带（_detach_flags），
  探针实证分离式子进程本可跨工具调用边界存活（experiments/t359-gov-spawn-matrix §3）。
- **空间回收**：由巡逻 `patrol.py housekeep` 承担（GC `--min-age-hours 0.25` 显式覆盖+已合并分支清理）；要留档先 `gc.py status`。护栏五条见协议 R13。
- **知识库 corpus 同步（2026-08-27 接线；2026-09-04 起自动并入）**：本地克隆 `C:/Github/s3d-knowledge-corpus`（远端 tianshuai/s3d-knowledge-corpus）。知识类 PR（研报/SSoT/分级/ADR/审查回执）合并后，按 R-CORPUS-1（issue #45）确立的映射同步至 corpus 分支（只推分支不开 PR 不变）；**corpus=同步分支+自动并入 main（2026-09-04 协调人授权，issue #436；母项目仍只读）**——patrol v3.42 housekeep 末尾经 `corpus_auto_merge.py` 临时克隆自动合并未合 sync/*（(日期,票号) 升序逐支 --no-ff；知识冲突 keep-both/演进更替机械消解；fail-closed 停在出错分支；main 有分支保护→推合并分支+API 建 PR 代合，先例 PR #1；#445 六缺陷加固：临时克隆固定短路径 `C:/MBStage/corpus-auto-merge`+core.longpaths 双路必设+跳 LFS smudge+git 120s 快败+启动自愈清残锁/合并态+fetch 后复算+内容已含空判幂等），corpus 主工作树（脏）全程零触碰，日志 `_dispatch/corpus-merge.log` 零凭据。母项目仓库 `C:/Github/S3DAutoPipeSupport` 对调度体系全程只读（审计/修复建议走报告清单，不改母仓）。
- **辅通道**：T0/T1 且预计 ≤30 分钟的小任务可仍用会话内 subagent（spawn 与 subagent 都占席位）。
- **席位纪律**：并发 ≤3（spawn 进程 + subagent 合计）；同机环境操作互斥串行；合并逐个串行。
- **汇报**：每批合并后出简报；每周五出周报；L3 终审结论/阶段晋级/红线事件即时通报。
- **日度 Handoff（协调人 2026-08-28 令）**：每天最后一批合并后（或 ≥18:00）产出 `docs/handoff/YYYYMMDD_handoff.md`（当日版，不堆大卷）——六节模板：状态快照/大事记/关键裁定/坑与教训/下一班注意/工具链速查。新会话激活时**第 0 步先读 handoff**（已入激活步骤）。

## 硬边界

- 模型分级由 spawn.py 自动映射（T0/T1→GLM-5.3-Flash 快速档；T2/T3→GLM-5.3 强推理档，reasoning 默认 max）；逐进程 env 注入，不碰全局配置。注意：本版 CLI `--max-turns` 帮助文本与实现不符（实测拒识），预算控制靠工单卡条款与提示词约定。
- Gitea 操作一律用 `scripts/api.py`（凭据经 git credential fill，密码严禁打印/落盘/落文件）。
- 凭据、`state/`、`downloads/`、大样本永不入库；`knowledge/` 既有文件只读（新增须 MANIFEST §E 登记）。
- 全部 PR 由调度席代合（协调人 2026-08-27 裁定）；例外=动 main 保护/仓库设置/删除性操作/对外发布，须协调人确认。
- 工时预算即停（R9）：执行席超预算须停手交部分报告；调度席不催不熬。
