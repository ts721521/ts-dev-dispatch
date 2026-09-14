# 元复盘工单模板（调度席专用）

> **⚠ 开单工具 new_meta_review.py 专用；手工开单必须替换占位符（三次事故：#153/#187）**
>
> **用途**：patrol gate 输出「META-REVIEW DUE → 开 T1 元复盘工单派工（铁律②/R14 版）」时，
> 调度席按本模板开 T1 工单派工人席执行——元复盘本体不得在调度席主对话里做
> （R14 席位分工：主会话禁止落码/写交付物正文；铁律②：一切数据断言可复算有产物）。
> 依据：issue #147 A 项裁定（2026-08-29）。
>
> **开单方法**：一律用 `scripts/new_meta_review.py`（--dry-run 验占位符全消后真建单，
> 自动替换分支占位符/填触发行/贴 S-排队；派单后 `spawn.py check-branch <单号>` 核对）；
> 禁止手工复制本模板开此类单（占位符替换遗漏=预检 404 事故链）。手工应急时须复制
> 分隔线以下全部内容为 issue 正文并逐处替换占位符；
> 标题 `元复盘 patrol-YYYYMMDD（T1）`；标签 S-排队；分支 `t<issue号>-meta-review-YYYYMMDD`；
> 并把 gate 的 META-REVIEW DUE 行原文（含触发原因）粘贴到「触发」一栏。

---（分隔线以下为工单正文模板）---

巡检引擎已报 META-REVIEW DUE。本单是 patrol 巡检的自我更新与修正：对巡检历史做全量
复盘，找出浪费/误报/漏检模式，把改进落地为 PR。产出固定四件，缺一即返工。

触发：（粘贴 gate 的 META-REVIEW DUE 行原文）

分支 `t<issue号>-meta-review-YYYYMMDD`

数据源（只读，勿改写）：
- `C:\Github\mb-workers\_dispatch\patrol-history.jsonl`——gate 每轮动作日志
  （`{"ts","cmd","summary"}`，summary="no-action" 为空转轮，其余为动作轮）；
- `C:\Github\mb-workers\_dispatch\runs.json`——各单会话状态（含 recoveries 计数）；
- `C:\Github\mb-workers\_dispatch\patrol-meta-last.txt`——上次复盘参考点
  （新格式 `{"ts","events"}`；旧格式纯数字=history 行号）；
- Gitea issue 时间线（api.py comments / GET /repos/.../issues/{n} 与 /comments）。

复盘窗口：自 patrol-meta-last.txt 记载的复盘时刻起（文件缺失/损坏则自 history 首行），
至本次复盘执行时刻止。窗口起点必须写进报告。

Python 解释器：`C:/Github/s3d-e3d-modelbridge/.venv/Scripts/python.exe`（只读借用）。

## 任务一：指标挖掘（全量统计，逐项给复算命令+真实输出）

1. **动作分布**：窗口内 history 条目做**双轴统计**——①轮轴：总轮数、evt=true 动作轮数
   （v3.40+ history 带 `evt` 字段；`summary=="no-action"` 为旧引擎空转形态，新引擎
   空转轮以 evt=false 落痕，纯复读轮被 ECHO_REPEAT_MARKS 判 evt=false——两口径都要
   报）；②段轴：把 summary 按 `"; "` 切段后按各段首个关键字分类（单轮可携多事件段，
   首段常被 `[WAIVERS]`/`[QUOTA]` 等审计/内务段占据——**只按首关键字分类会把真动作
   段埋掉**，#569 窗实测首键 [WAIVERS] 占 43% 而其中零真动作；QUOTA 池详情内的
   `Team1（…）` 子段是切分伪影，应并入 QUOTA-DEPLETED 计）。给出总轮数、各占比。

   **首选命令（#641 M-1 起口径单源化，v3.61 `meta-stats` 子命令——窗口起点自动读
   meta-last，双轴/双口径/伪影归并/真动作段单列一次出齐；`--since "YYYY-MM-DD
   HH:MM:SS"` 可显式覆写窗口起点）**：

   ```bash
   "C:/Github/s3d-e3d-modelbridge/.venv/Scripts/python.exe" \
     .agents/skills/mb-dispatch/scripts/patrol.py meta-stats
   ```

   兜底内联命令（仅 patrol v3.61 未部署/不可用时；注意其 QUOTA 伪影归并只认
   Team1/BigModel 两变体，实测账本另存小写 team1 形态（2026-08-30 08:05 行）——
   低版本引擎跑此命令时小写变体会单列成键，读数须人工并账）：

   ```bash
   "C:/Github/s3d-e3d-modelbridge/.venv/Scripts/python.exe" -c "
   import json, collections
   seg = collections.Counter(); total = 0; evt = collections.Counter()
   for ln in open(r'C:\Github\mb-workers\_dispatch\patrol-history.jsonl', encoding='utf-8'):
       try: rec = json.loads(ln)
       except ValueError: continue
       if rec.get('ts','') < '<窗口起点>': continue
       total += 1
       evt[str(rec.get('evt'))] += 1
       s = rec.get('summary') or ''
       if s == 'no-action':
         seg['no-action'] += 1; continue
       for x in s.split('; '):
         k = x.split('（')[0].split(' ')[0].rstrip(':?')
         if k in ('Team1','team1','BigModel','bigmodel'): k = 'QUOTA-DEPLETED'  # 池详情切分伪影归并（#641 起含小写变体）
         seg[k] += 1
   print('total', total, 'evt', dict(evt)); print(seg.most_common())
   "
   ```

2. **REVIEW-DUE 命中/漏检**：窗口内所有贴过交付回执的工单，逐单对照——patrol 是否
   自动流转 S-审查并贴预检评论（命中）？还是靠「进程死/未交」DEAD-CHECK 兜底或人工
   发现（漏检，如 #118/#135 在 #142 修复前的形态）？漏检原因逐单写明。
3. **recover 误续跑**：runs.json 中 recoveries≥1 的单，对照其 issue 时间线与 S-标签
   流转——是否存在「已交付待审/应阻塞仍被续跑」的误续跑？误续跑在 #130 修复前靠
   turnStatus/HOLD 双守卫堵住，验证修复后有无残留案例。
4. **审查延迟**：窗口内每个已关工单，取「交付回执评论 created_at → issue closed_at」
   （Gitea API），给分布（中位/最大），标出超 12h 的单及其卡点。

## 任务二：浪费模式

窗口内**重复发生 ≥2 次**的同类事件逐项列出（先例：merge 405/409 悬挂五连
#127/#129/#134/#141/#145 → 催生 #147 C 项重试加固；KB-INDEX 重建残留）。每项给：
发生次数、单号/时间戳证据、根因假设、是否已有修复、未修复的给改进建议。

## 任务三：改进项落地为 PR

每项改进一短分支（`t<本单号>-meta-<主题>`），改动+前后对比证据（改前行为 vs 改后
行为，实测或单测断言），一次 PR 可含多项但须逐项分节说明。只改工具脚本
（patrol.py/api.py/spawn.py/hud.py 等）与文档；不动 knowledge/（只读）。改码必须：
`patrol.py --self-test` 全过（含既有断言回归）+ 对改动文件显式 ruff check 通过。

**同文件改进件必须串行（#474 元复盘新规，两起会车实证）**：多项改进落在**同一个
文件**（如 patrol.py）时，禁止开并行短分支——并入**一条分支多个 commit**（回执
逐项分节），或后继分支基于前继分支（先推 M-1，M-2 从 M-1 分出）再推。先例：
#448 M-1（patrol.py）与并行工单撞文件头版本史段+版本戳双冲突被迫重定基改段号
（a3ca2ee）；#465 M-1/M-2 并行（corpus_auto_merge.py）自检锚10 撞号，M-2 被迫
rebase 顺延锚14（aed4619）——撞号/重定基/二次解冲突全是净浪费。同分支多件时
`__version__` 只 bump 一次（版本号+日期+本单号三要素，见 SKILL.md 版本规约），
自检锚号按文件内现值顺延、落码前先 `grep` 现值。

## 任务四：重置 meta 标记（收尾必做）

复盘完成后用 `patrol.py meta-reset` 重置 `patrol-meta-last.txt`（v3.25 M-2 起
唯一入口，新 JSON 格式 `{"ts","events"}`；旧格式纯数字行号已废弃，patrol 兼容读旧
格式但新写入一律 JSON）：

```bash
"C:/Github/s3d-e3d-modelbridge/.venv/Scripts/python.exe"   .agents/skills/mb-dispatch/scripts/patrol.py meta-reset
```

字段口径：`ts`=复盘完成时刻（本地，%Y-%m-%d %H:%M:%S）；`events`=此刻 history
全文件动作轮累计数，**legacy 口径**（summary != "no-action"，含内务轮——与工单卡
原参考命令一致）：该值仅供未部署 patrol v3.25 的引擎做累计差；v3.25+ 引擎触发
判定改 ts 扫描（内务轮 [RECONCILE]/[SNAPSHOT]/[QUOTA] 豁免），不读存储值。
两口径并存由 `meta-reset` 单点保证（#312 M-1/M-2）。写完跑
`patrol.py --self-test` 确认读回正常，并在报告里贴写入后的文件全文。

## 自检

- [ ] 四件产出齐备；报告落 `docs/dispatch/YYYYMMDD-meta-review.md` 并入 PR；
- [ ] 每个数字有复算命令与真实输出（铁律②）；结构声明给 file:line；
- [ ] 每项改进有前后对比证据；改码则 --self-test + ruff 全绿；
- [ ] meta-last 已更新为 JSON 格式且 self-test 读回断言通过；
- [ ] 报告含「窗口起点 / 数据源快照（history 行数等）」供下次复盘对齐口径。

## 元信息

T1；即席不占席；push 分支即交付，PR 由调度席代开。
