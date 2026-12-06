# 巡检与交付收口操作手册

> 版本：2026-11-29（兼容通用双轨编排 `0.1.0-dev.33` 与重型项目巡检模板 v4.2–v4.6；§15 为历史活模板摘要）
> 用途：交给 AI 调度席复用巡检、派单、独立审查、收口和异常处置规程。
> **通用说明（0.1.0-dev.33）**：
> 1. 日常项目启动优先运行 `anyinit.py ready` 一键完成核验、输出四角色分工矩阵并点火；
> 2. 在 B（黄金三角）阵型下默认实现「`coding-fast` 隔离执行 → `coding-main` 统筹协调 → `coding-deep` 全量独立盲审」；A/B/C/D 均可通过配置中心或 `--combo` 切换 9 套精选异构/同构模型组合（另有 1 套实验组合 `neon-orchestrator`，未设为默认）；
> 3. 默认开启 `auto_review`（工人交卷退出后自动触发 `precheck.py` 与全新独立审查席），无需依赖 20 分钟 Windows 计划任务即可自动串联到待终裁态；定时巡检（`patrol-gate`）仅在无人值守大盘推进时按需启用；
> 4. 无 Gitea 远端或免建单场景直接使用 `local_task.py` 本地任务卡完成“隔离分支执行 → 双盲独立审查 → 指纹核验合入”；
> 5. 普通仓库在 `gate_profile=auto/standard` 下默认启用通用核心门禁（①②③⑥⑦⑩⑪），仅在重型知识库项目（含 `knowledge/` + `tools/check_gate.py` 或显式 `strict`）下强制启用 ⑧ 渲染截图取证与 ⑨ 知识锚点红门。下文保留重型项目全量操作参考。

## 1. 这套方法解决什么问题

它不是“定时看看有没有报错”，而是一条**有证据的交付生产线**：

```text
巡检发现工作
  → Gitea 工单明确目标与验收口径
  → Codex 执行席实现并回执
  → fresh Codex T3 独立审查
  → 调度席终裁
  → accept 机械预检 + CI
  → 合并 PR + 关闭工单 + 部署
  → 清理工作树 + 证据归档 + 三行简报
```

基本原则：

1. **先工单，后分支；先证据，后结论。**
2. **执行与审查分离。** 实现者不能自己当最终审查者，T3 必须是新的独立 Codex 审查席。
3. **正常入口验证软件。** 脚本通过、Git 提交存在、样本包生成，都不能单独证明“正式程序已修复”。
4. **机械项自动化，判断项不自动放行。** precheck 报红只标记，最终由调度席裁决，不能人工绕过合并。
5. **可复算优于可相信。** 数字要能复算，结构要能定位 `file:line`，完成要有产物或日志。
6. **事实分两类陈述：**“样本产物已修复”与“正式程序已接入并验证”必须分开写；只有后者完成，才能关闭软件缺陷。

## 2. 角色、泳道和边界

### 2.1 调度席做什么

- 读机械巡检面并分流，不替代机械层重复扫描。
- 开卡、派席、补证、协调依赖、裁决 ACCEPT/REWORK。
- 复核 T3 报告和 accept 预检，执行合并、关闭、部署和清偿。
- 汇报真实状态，包括失败、未完成、环境限制和未验证范围。

### 2.2 调度席不做什么

- 不直接修改仓库产品代码；实现与修复走 Codex 席分支 + PR。调度工具链维护件按工具链自己的先例处理。
- 不用 Zcode 子代理代替 Codex T3 审查。
- 不改只读 `knowledge/` 快照；新事实走研报/SSoT/corpus 的既定闭环。
- 不代签用户验收（如 #696/#704/#711 类）。
- 不删除活动席工作树，不中断正常在飞构建。
- 不把凭据写进日志、评论、回执、工单或文件。
- 不越界操作其他泳道：UE/E3D=`automation-b9e0bcc2`，S3D R44=`automation-5596b601`，其台账、锁、记忆和派席互不代管。
- 停工必须有协调人当日明令。

### 2.3 席位类型

| 席位 | 调用方式 | 责任 |
|---|---|---|
| 执行席 | `spawn.py N` | 实现、修复、真实验证、交付回执 |
| 返工席 | `spawn.py N --rework <note.md>` | 只处理 T3/调度席指出的缺口，或指定的补证/rebase/勘误 |
| T3 审查席 | `spawn.py review N` | fresh 独立预审，给出 ACCEPT/REWORK 建议，不替调度席终裁 |
| 小取证席 | 同返工席，但任务限为取证 | 门 4c 终态、截图、哈希、回读等；不借取证偷改实现 |

一个工单一份独立审查，不拿别的工单的 T3 结论套用。返工后通常仍需 fresh T3；若补丁指纹变化，必须重新绑定，不能沿用旧报告。

## 3. 运行坐标与常用入口

| 项目 | 位置/命令 |
|---|---|
| 仓库根 | `C:/Github/s3d-e3d-modelbridge` |
| 解释器 | `C:/Github/s3d-e3d-modelbridge/.venv/Scripts/python.exe -X utf8` |
| 巡检脚本 | 仓内 `.agents/skills/mb-dispatch/scripts/` |
| 状态面 | `C:/Github/mb-workers/_dispatch/` |
| 执行/返工派席 | `C:/Users/admin/.agents/skills/ts-dev-dispatch/pkg/mb-dispatch/scripts/spawn.py` |
| 审查派席 | 同上，`spawn.py review N` |
| accept 工作树 | `C:/Github/mb-dispatch-main`（detached，钉在 origin/main） |
| 活模板 | `C:/Github/mb-workers/_dispatch/patrol-prompt.md` |
| Gitea | `http://192.168.3.2:8418`，`tianshuai/s3d-e3d-modelbridge` |
| 返工说明 | `C:/Github/mb-workers/_dispatch/t{N}_rework*.md` |
| 运行台账 | `C:/Github/mb-workers/_dispatch/runs.json` |
| 机械层心跳 | `C:/Github/mb-workers/_dispatch/gate-heartbeat.log` |

派 Codex 席前 PATH 前缀：

```bash
export PATH="/c/Tools/Node/node_modules/@openai/codex/node_modules/@openai/codex-win32-x64/vendor/x86_64-pc-windows-msvc/bin:/c/Tools/Node:$PATH"
```

每轮开始核模型目录：

```bash
C:/Github/s3d-e3d-modelbridge/.venv/Scripts/python.exe -X utf8 \
  C:/Users/admin/.agents/skills/ts-dev-dispatch/model_check.py
```

执行席模型以实时目录为准，不硬编码。**B 模式（黄金三角）通用派审：`spawn.py review N --thought high`，不指定 `--model`，审查席跟随当前配置的强审路由（Magpie 默认 `group/coding-deep`，或目录实际提供的带前缀写法）。** 仅在显式 OpenAI 直连且目录确认可用时，才可使用 `spawn.py review N --model gpt-6.2-astra --thought high`。

重型项目历史实录（2026-10-27 用户令，仅适用于当时该项目）：禁止以标准档派审，已按标准档在途的审查席就地停掉重派；GLM-5.3 仅作为 Codex 配额/通道整体耗尽时的 fallback，卡上留痕，恢复即切回。此历史指令不构成通用停止或重派授权。另两条每轮前置核查（v4.2 实录）：**ts-dev-dispatch 升级/换装后必查 `dispatch.json` 的 `sandbox_mode` 与实际启动参数一致**（本项目显式 `danger-full-access`，`workspace-write` 曾致三席全灭）；**补席后立即 `api.py label N S-执行中`**（机械层 SPAWN-READY 按 Gitea 标签计数，不改标签会持续假报排队）。

## 4. 每轮五步巡检法

### 第一步：gate → digest → 分流

```bash
C:/Github/s3d-e3d-modelbridge/.venv/Scripts/python.exe -X utf8 \
  .agents/skills/mb-dispatch/scripts/patrol.py gate
```

处理规则：

- `NO-ACTION`：若有排队卡，按 Codex 通道补席（**补席后立即 `api.py label N S-执行中`**：机械层 SPAWN-READY 按 Gitea 标签计数，不改标签会持续假报排队）；否则安静结束，不制造工作。
- `ACTIONS`：跑 `patrol.py digest`，按类型分流。
- `REVIEW-DUE` / `DEAD-CHECK`：派 fresh T3，报告贴卡后调度席终裁。**收 T3 报告按卡上「### T3 预审报告」评论存在性查，不按时间窗过滤**（02:39 已贴报告被 02:59 时间窗漏检实录）。
- UAT 反馈 / Codex 回件：先核实，再开缺陷卡或返工件。
- `HOLD`：主动解除阻塞，不把 HOLD 当静态标签收藏。
- `META-REVIEW DUE`：`new_meta_review.py --auto --trigger "<gate 行原文>"` 开卡，并把 `ListWorkflowRuns(limit=20)` 返回内容贴到卡上；逐 run 保留 id/status/result，工具未返回 result 或运行机清单未取到时明确标待验证——**completed≠green，仅 ListWorkflowRuns 字样、XML 摘要或“同前窗”都不算补证**。
- 另一 patrol 实例持 `patrol.lock`：读 `gate-heartbeat.log` 尾轮代消化，不重跑 gate、不空转。
- `GATE-DEDUP`：复用最近一轮结果，除非确需强制重扫（`MB_GATE_FORCE=1`）。

### 第二步：企微收件轮询

每轮必查用户回复；有回复立即分流。机器人授权过期等通道故障如实记录，并在会话内继续汇报，不假装已经通知成功。

### 第三步：工作树清偿

只处理**已关单**的树，逐棵核验，禁止无差别批量清理：

1. Gitea 工单已关闭；
2. `runs.json` 没有 `running` 席位；
3. 本地 HEAD 与远端一致（已 push）；
4. 工作树无有价值未提交内容；
5. 非 primary/current 工作树。

`ls-remote` 空响应可能是瞬时假象，**push 复验才是权威判据**。门禁产生的实验输出改动要先识别并恢复，再判断树是否干净。清理后执行 `git worktree prune`。

### 第四步：housekeep 收尾

```bash
C:/Github/s3d-e3d-modelbridge/.venv/Scripts/python.exe -X utf8 \
  .agents/skills/mb-dispatch/scripts/patrol.py housekeep
```

<10 分钟内的重复调用可能 HOUSEKEEP-DEDUP，属正常去重。机械链 20 分钟节奏近乎持锁，**撞锁跳过为常态——成功即清、不追轮、不空转**。

### 第五步：机械告警消化

- `SPAWN-READY` ≥2h：补席或明确缓办原因。
- `DEPLOY-STALE`：先对比两端调度脚本确认待部署改动（**单凭提交 SHA 不同不证明工具未生效**），确认后在无在飞写操作时刷新 `mb-dispatch-main` 至 `origin/main`。仓根可能是 UE 泳道活动树，不能机械地 pull 主工作树。
- `DISK-LOW/QUOTA`：沿既有对冲处理，不重复骚扰；新恶化才升级。
- 派席/accept 前做磁盘预检，C 盘 <15GB 先清 `%TEMP%/mb-precheck-*` 中无活跃进程的陈旧残留，再派。

## 5. 派单与审查的标准动作

### 5.1 开卡先写清四件事

1. 要解决的问题和不做的事；
2. 正常入口与验收判据；
3. 知识锚、样本、输入数据位置；
4. 修改边界和必须保留的旧行为。

不要把“修好”当验收标准。验收必须可复算，例如：误差 ≤1e-6 m、对象级结果清单、读回一致、门禁真实输出、性能耗时等。

### 5.2 执行席交付必须包含

- 实现提交和远端分支；
- 修改范围与正式入口；
- 真实验证命令及输出，不只写“已验证”；
- 样本修复与正式程序接入分别陈述；
- 已知失败、跳过、环境限制、未验证面；
- 门禁输出、文件哈希/差异指纹（按卡要求）；
- 后续事项和可续跑信息。

### 5.3 T3 报告最低要求

- 首问：本卡的前提哪里可能错？
- 冻结 HEAD、审查区间和 diff 指纹，防止审查后漂移。
- 范围符合性和实现质量分别评价。
- 知识库核对：机制/接口/字段/口径断言必须指回知识锚或 kb-access 命中。
- 每个发现：`file:line` + 复算/复现命令 + 真实输出；无锚点条目退回。
- 门禁复跑的真实结果，区分全量、定向、跳过与未执行。
- `diff-sha256` 与末行 `建议：ACCEPT` 或 `建议：REWORK`，并标严重级别。

调度席只能依据报告终裁，不因“实现者说已完成”直接放行。

## 6. 知识库强制：先查后写、先查后审

遇到底层机制、接口契约、字段语义、结构口径不明确时，**禁止用反复乱测试/盲改参数代替查证**。顺序如下：

1. 本仓 `knowledge/` 卷：研报、SSoT §条目、catalogs，按条目 grep 并引用 `file:line`；
2. **kb-access 三层通道**（`~/.agents/skills/kb-access/SKILL.md`）：
   - 语义层 `kb`：机制问题、这库讲什么；
   - 符号层 `kb-sym`：类型/方法在哪个文件哪一行；
   - 关系层 `kb-asm`：调用关系、装配体依赖、IDL 权威面；
3. 官方文档或反编译证据；
4. 仍不确定才设计受控实验，并声明不确定性。

已有同版本、证据等级足够的结论就停止，不为“证明查过”重复检索。通道故障要如实登记故障形态，再回落 grep；查无覆盖写清“已检索 N 处无覆盖”，由调度席登记前置逆向单，不凭猜测定案。

T3 审查同样强制：机制/契约/口径类断言没有知识锚或查询命中，不能凭“看起来对”通过。

## 7. accept 收口的十一项机械门

accept 不是点合并按钮，而是证据链复核。当前预检主要检查：

| 项 | 关注点 |
|---|---|
| ① diff/提交数 | 变更规模、提交数、diff 口径 |
| ② ruff | 改动 Python 文件 lint |
| ③ 密扫 | 凭据/密钥泄漏 |
| ④ 三门+索引 | 正式门禁、索引一致、历史 Git 对象可用 |
| ⑤ 数值复算 | 回执声明的 experiments 自检锚点重跑 |
| ⑥ 证据包绑定 | T3 `diff-sha256` 必须等于当前补丁指纹 |
| ⑦ 审查链级 | 全链/中链/免审分级，关键文件不能降链 |
| ⑧ 渲染物取证 | 可渲染交付必须有真实截图/渲染证据，不能只靠文字声明 |
| ⑨ 知识锚点 | 新字段/格式访问有知识锚或“查无覆盖”声明 |
| ⑩ 合流探针 | 与当前 main 是否可合并；冲突先 rebase/集成，不能拖到终裁 |
| ⑪ 锚可解析性 | 回执、T3 报告和 diff 新增行中的 `file:line` 是否真实可解析 |

### 三条容易踩错的规则

1. **⑥ accept 口径不降 rebind-pending。** 只要 rebase、文档勘误或新提交改变了 diff，就必须由 fresh T3 重新声明新指纹；旧 T3 ACCEPT 不自动覆盖新补丁。
2. **⑧ 真渲染才能转绿。** 用 Edge/Chrome headless 或既有 Playwright 查看器产线生成 PNG，记录 SHA256、渲染命令、尺寸，并在 T3 评论或回执中如实登记。禁合成图、禁假截图。
3. **⑪ 语料不止评论。** 锚还可能在 diff 新增的脚本/文档里，不能只修 T3 评论就以为全部解决。

## 8. ACCEPT / REWORK 的裁决方式

### ACCEPT 的必要条件

- T3 明确建议 ACCEPT（或调度席能解释的限定范围通过）；
- 当前补丁指纹与 T3 绑定一致；
- accept 预检机械项全绿；
- 需要的 CI 门绿；
- 回执与证据覆盖验收范围，未把未验证面写成已完成。

accept 正文引用 T3 证据行（`> ` 块），写清指纹、关键验证、保留边界和处置结论。

### REWORK 的标准做法

1. 从 T3 报告中提取具体缺口，写 `t{N}_rework.md`；
2. 明确只修哪些点，不重新打开已通过的范围；
3. `spawn.py N --rework <note.md>`，标 `S-执行中`；
4. 修复后 fresh T3 复审，不能拿实现者自检替代独立审查；
5. 复审 ACCEPT 后再走 accept。

T3 判“只缺门 4c 终态/只缺一张截图/只缺现场比对”时，派小取证席即可，不要为补证重写实现。

## 9. 常见异常的固定处置模式

### 9.1 rebase 导致指纹变化或锚漂移

- 普通分支：`fetch → rebase origin/main` → 冲突按内容解 → 定向/全量验证 → `force-with-lease` 推送 → fresh T3 重绑 → accept。
- 知识卷/清单/HANDOFF：双侧条目并集，不删任何一侧；编号按 main 现序登记映射。
- T3 评论内锚漂移：原位 PATCH 评论，只改引用行号/路径，其余逐字节不变，记录前后 SHA256 和读回结果。
- diff 内文档/脚本引用漂移：纯文档勘误提交 + 新指纹 + fresh T3，不得假装 diff 没变。

### 9.2 历史失败栈、冻结摘录中的锚

**行号在当时是真实的，不得为消红改数字。** 正确做法：

- 保留行号，只把裸文件名展开为全路径，消除同名歧义；
- 若摘录与源评论存在逐字断言（如 `excerpt == comment[:240]`），采用“上溯勘误”：PATCH 源评论，再同步摘录，保证两个断言同时成立；
- 历史负例日志原字节保留，不能伪造成当前文档引用。

### 9.3 merge 分支遇 ⑩ REBASE-DUE

已经验证过的 merge 拓扑**不要 rebase 毁掉**。改为：

```bash
git fetch origin
git merge origin/main
```

解冲突、快速面复验、正常 push，再 fresh T3 重绑。普通功能分支才按 rebase 处理。

### 9.4 栈式 PR 与线归一

`merged=True` 只表示合进 PR 的 base，**不等于已进 main**。若 PR base 是 `codex/remaining102-software`，还要核实 main 是否含该提交。需要归一时用整线 merge，禁 cherry-pick 挑提交，冲突按几何事实/合同裁定，随后用对象级验证证明无回退。

api.py 的 `MERGE-FALLBACK` 兜底只在既定流程中使用：整分支 `--no-ff` 合入 main，合并后索引+三门复验再 push，并关闭对应 PR，不代替正常审查。

### 9.5 门禁红：环境伤还是产品回归

- 先在同一提交、干净工作树、C 盘 NTFS 临时目录复跑，比较失败用例与完整日志。
- 预检 ④ 必须保证完整 Git 历史可用；历史 blob 的 `git show` 在镜像里失败是环境缺口，不是被审代码回归。
- Z 盘上的 `._frag*.errors.jsonl` 等文件系统/环境问题不得作为权威产品结论；Z 盘跑出的全绿也不单独作为权威口径。
- 不能只凭“当时磁盘满”就断言 ENOSPC；要有同型日志或对照证据。无法定性就写“疑似环境伤，待验证”。
- 同提交在权威 mirror/C 盘环境全绿，而另一环境失败，通常先判环境差异；真正失败面必须另开缺陷，不得删断言消红。

### 9.6 磁盘满与 precheck 泄漏

- 先确认没有活跃 accept/precheck 进程，再删陈旧 `%TEMP%/mb-precheck-*`；正常结束会自清，**被 kill 的进程可能留残骸**。
- 多席并行时，磁盘预算先于“能并行就全并行”；accept 一律串行，避免大型 diff 的 git 操作互相饿死。
- 保留活动工作树和正式证据，不能为腾盘误删在飞构建。
- 记录释放量，但不用“移动/归档完成”冒充实际释放；迁移需复制→核对→再删源，并更新索引。

### 9.7 席位死失与 resume 失败

- `thread not found`、门禁 PID 消失、无终态日志：不能追认原运行成功。
- `codex exec resume <sessionId>` 是恢复方式；`codex resume` 需要 TTY，后台用 `codex exec resume`。
- resume 连续两次通道故障后，**直接派新的小取证席**，限同 HEAD/同环境复跑目标，不继续耗 resume。
- 只有拿到退出码、Ran/skipped、失败清单和日志位置，才能写门 4c 终态。

### 9.8 渲染/换机取证

- 用正式产线 viewer + Playwright/headless 做真实逐 OID 截图与诊断，不要求用户手工点。
- 同机双路径：`--use-angle=gl`（硬件 GL）与 `--use-angle=swiftshader`（软件光栅），区分渲染问题、加载问题和源几何问题。
- 双路径都呈整圈/缺面：进一步比原始 MBM/源 SAT 与目标网格，区分“源即如此”与“转换缺陷”。
- 浏览器上下文丢失、未载完全部块、`unmaskedRenderer=null` 等必须如实写，不能推断成硬件结论。

## 10. 并行与串行纪律

**峰时条款（先于一切派单）**：工作日 13:30–18:00（3x 额度时段）spawn 自带峰时守卫，新派单会被 `[REFUSE]`；命中即把目标卡贴 `S-排队`、18:00 后首轮自动补派，在跑单不受影响。**禁绕过峰时守卫**；峰时窗口做非派席工作（审查消化、清偿、文档、复盘）。

可以并行：

- 不同工单的独立执行席、独立知识调研、互不冲突的验证；
- 不同卡的 T3 审查，但需控制主机内存、磁盘和门禁资源；
- 多份独立回执读取和状态核验。

必须串行：

- **accept 收口**：大型 diff 的 precheck/merge 会争抢 I/O，且一卡合入会触发后卡 ⑩ 连锁冲突；
- 同一 `feedback.js`/viewer/生成链等共享文件的合并；
- 对 main 的部署、标签写入、工作树清偿；
- corpus 同步分支与 receive 发布写入。

“能并行就全并行”不等于无条件并行；先检查资源、依赖和共享写入面。

## 11. 证据与汇报口径

### 11.1 回执和审查证据

- 结论必须有当前产物的真实输出，不能只引用历史成功。
- 全量、定向、跳过、未执行分别列明；`skipped` 不算执行通过。
- 耗时、内存或体积基线至少有一项可复算数据；涉及上线/部署/生产时必须纳入验收。
- 对性能观察到的偶发共享主机耗时，不冒充稳定性能提升。
- 保留失败日志和反例，不只保留成功截图。

### 11.2 汇报频率

- 普通 `NO-ACTION` 安静，不刷状态。
- 回执 ≤1 条/卡；审查焦点锚验 ≤12；flake 重触发 1 次即收窗。
- 验收请求、磁盘专项、blocker>4h 才按通道升级；通道不可用时在会话内说明。
- **每次合并附三行简报**：合了什么、关键验证/证据、剩余边界和下一步。
- 明确区分：已交付 / 已审查通过 / 已合并 / 已部署 / 用户验收中 / 用户已验收。

## 12. 给新 AI 的一轮照做清单

```text
[ ] 读 AGENTS.md、HANDOFF.md、活模板 patrol-prompt.md，确认泳道边界
[ ] 核模型目录、C 盘余量、在飞席位和最近工单末回执
[ ] 跑 patrol.py gate；撞锁则读 gate-heartbeat.log，不重复抢跑
[ ] 按 digest 分流：补执行席/返工席/T3 席，不自己替审查
[ ] 派单前写清目标、正常入口、验收判据、知识锚和修改边界
[ ] 检查回执真实性：命令、输出、指纹、跳过、未验证面是否齐全
[ ] 用 fresh Codex T3 审查；报告无知识锚/无复算输出不得 ACCEPT
[ ] 当前补丁指纹与 T3 一致后，串行跑 api.py accept；红项逐类按本手册处置
[ ] CI 全绿后合并、关单、部署 mb-dispatch-main，不替用户签验收
[ ] 逐棵验关单树后清偿；普通 NO-ACTION 安静；有合并附三行简报
```

## 13. 十条最常见反模式（禁止）

1. 实现者自己写“已验证”，没有 fresh T3 就合并。
2. rebase/勘误改了 diff，还拿旧 T3 ACCEPT 直接 accept。
3. 预检报 `git show` 历史 blob 失败，就直接判产品回归。
4. 为消锚红修改历史失败栈的真实行号或负例日志。
5. 把 merge 分支 rebase 到失去已验证拓扑。
6. 把 PR merged 误当 main 已包含（忽视栈式 base）。
7. 把 Z 盘环境问题当产品缺陷，或把 Z 盘全绿当唯一权威证据。
8. 为让门绿而放宽 1e-6 m 容差、删测试、跳过断言或编造型号/截图。
9. 没有真实正常入口复跑，就说“正式程序已修复”。
10. 反复乱试底层接口，而不先查 knowledge/、kb-access 和既有证据。

## 14. 现场参考文件

- 活模板：`C:/Github/mb-workers/_dispatch/patrol-prompt.md`
- 仓库治理：`AGENTS.md`、`HANDOFF.md`
- 派单提示与路由：`C:/Users/admin/.agents/skills/ts-dev-dispatch/pkg/mb-dispatch/scripts/spawn.py`
- accept 预检：仓内 `.agents/skills/mb-dispatch/scripts/precheck.py`
- 知识库访问：`C:/Users/admin/.agents/skills/kb-access/SKILL.md`
- 本手册：`docs/operations/modelbridge-patrol-playbook.md`

新 AI 不需要复制任何自动化任务 ID；它需要的是上述**角色边界、证据门、五步巡检、独立审查和异常处置纪律**。版本升级时同步更新活模板与本手册，不以本手册旧版本覆盖活模板新规。

## 15. 附：巡检提示词活模板内容摘要（对应 v4.6）

本节把 `patrol-prompt.md`（每 30 分钟定时任务自动载入的执行提示词）的**结构性内容**总结进本手册，防止交接时只拿到路径拿不到内容。时效性内容（当前阶段行里的工单状态）永远只活在模板里，不复制进本手册。

### 15.1 模板结构

模板分两段，中间由 `---（复制区起点）---/---（复制区终点）---` 分隔：

- **头部区（人不复制）**：版本号与日期（首行，自升级时必更新）＋逐版变更摘要（v4.0→当前，每版一段，只增不删）＋**当前阶段行**（每窗必查区：在飞工单状态快照，由调度席按固定窗用 API 复核后覆写）。
- **复制区（automation 全文载入执行）**：即下方 15.2 的九段。

### 15.2 复制区九段摘要

1. **身份与峰时**：你是 ModelBridge 调度席，定时器触发无需用户指令，连续运营有工就干；峰时 13:30–18:00 新派单被拒（见 §10）。
2. **运行坐标**：解释器/脚本目录/cwd/状态面/Gitea/派席路径与 PATH 前缀；每轮开工先 `model_check.py` 核模型目录；工具升级后核 `sandbox_mode`（见 §3）。
3. **审查通道总规则**：所有审查一律 Codex 审查席（T3=spawn.py review，调度席只终裁，禁 Zcode 子代理代审）；审查席模型档固化 astra+high（2026-10-27 用户令）；知识库强制两级检索（2026-10-26 用户令）；机械层“中链顺带审/免裁决直过”类旧提示不得据此绕开独立审查。
4. **每轮五步**：即本手册 §4；其中 ACCEPT=`api.py accept`、REWORK=落 `t{N}_rework.md`+`spawn N --rework`+label `S-执行中`。
5. **Gitea API 坑（v4.2 三条）**：①建卡带 labels 会 HTTP 422——先建裸卡拿实返号再补标签，**号段不预猜**；②合并端点空体 200=成功，终态以 PR `merged` 字段验证，`cancelled≠success`；③收 T3 按报告评论存在性查，不按时间窗。
6. **临时根裁决（v4.2 修正）**：Z: 在 codex-exec 席会话实为远程访问（symlink/隔离夹具不可用）；夹具执行碎片=OS TEMP 随跑随清；持久产物=Z 盘工作目录；唯一成果=Git/X 保全；C 盘禁持久数据。
7. **上报触发**：仅验收请求、磁盘专项、blocker>4h 才发企微；普通 NO-ACTION 不发。效率纪律：回执≤1条/卡、审查焦点锚验≤12、flake 重触发 1 次即收窗。
8. **红线**：即本手册 §2.2（不改产品代码、knowledge/ 只读、凭据不落盘、不代签验收、活动树不删、停工须当日明令、合并附三行简报）。
9. **自升级**：每 10 轮实际业务复盘（告警消化/派席/终裁实效），CronUpdate 直接修订本任务并同步覆写本文件；旧 automation 保持 paused，本任务是唯一智能调度器。

### 15.3 版本沿革一行表

| 版本 | 日期 | 要点 |
|---|---|---|
| v4.0 | 2026-10-20 | 恢复智能调度层（叠在机械层 mb-patrol-gate 之上）；用户令：所有审查一律 Codex 审查席；派席路径迁至 ts-dev-dispatch |
| v4.1 | 2026-10-21 | 阶段行按实时工单复核；工作树清理全门槛；workflow 快照要求 result 与运行机清单 |
| v4.2 | 2026-10-21 | 十轮实录五条：sandbox 核查、补席打标、Gitea 坑三条、临时根裁决、housekeep 撞锁常态 |
| v4.3 | 2026-10-21 | 部署告警只证提交差异先对比脚本；沙箱按 #1283/#1382 裁决核对；已合待关先收口预检再剪枝 |
| v4.4 | 2026-10-24 | R 族收口状态刷新；workflow 缺 result 不算补齐、旧快照缓存须重验；持久工作目录集中 |
| v4.5 | 2026-10-27 | 机械层中链代审提示过期，统一 Codex 独立审查；XML 摘要缺 result 继续待证 |
| v4.6 | 2026-10-27 | 用户令：审查席模型档固化 astra+high，标准档派审停用，旧档在飞席就地重派 |

交接时以模板文件首行版本号为准；本表落后时先读模板头部区再动手。
