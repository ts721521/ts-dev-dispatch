# -*- coding: utf-8 -*-
"""patrol.py v3 — 巡检引擎（四席审查修复批次 2026-08-28，issue 见 PR 描述）。

 v3.61（#641 元复盘第四十五窗批次 2026-09-13；教训源：窗 2026-09-12 21:44:26→
   09-13 04:27 实测——54 轮 evt=True 13（24%）零漏检零超 12h 延迟，#585 误续跑
   成案即 #638 根治（v3.60 04:06 部署后残留复查零案例）；本窗唯一结构性缺口=
   元复盘「参考命令」python -c 内联件第三度手抄漂移（v3.51 M-2 修模板一次后
   #641 卡再携变体，且 QUOTA 池详情归并漏小写 team1——2026-08-30 08:05 实录行））：
  M-1 meta-stats 子命令——双轴统计（轮轴 evt true/false/无字段三分+legacy/
    结构化动作轮双口径+GATE-DEDUP 跳过轮单列；段轴剥段首键+QUOTA 池详情伪影
    四变体归并+真动作段单列）收敛为一等只读命令，窗口起点回退链
    --since>meta-last>history 首行机械化（工单卡「窗口起点必须写进报告」）。
    自检 +6（起点回退链/双口径计数/伪影归并+真动作段单列/--since 覆盖/
    损坏 --since 拒绝/确定序）。

 v3.60（#638 批次 2026-09-13；教训源：#585 实证 2026-09-12——已交付单（回执
   20:46+T3 21:09+调度席勘正 23:27 三层在卷）被 schtasks 侧 recover --execute
   误续跑（机器代笔 23:47→工人重交付 00:22）；结果歪打正着（#392 口径：机制
   缺陷不受结果正当性开脱））：
  M-1 recover 回执守卫全卷倒查升级——新增 _receipt_on_record（新→旧跨一切
    非回执评论：调度席勘正/终裁/受理/进展汇报全透明；patrol/T3 自产动静
    （预检/机器代笔/T3 报告头）显式跳过；REWORK 令不截停——回执在卷即不续跑
    的 fail-closed 口径（无论标签态/夹层），REWORK 待重交付态由调度席重派
    驱动）替换 cmd_recover 的 _find_receipt_comment 保守走查（后者被勘正夹层
    截停 → 守卫未命中 → 误续跑）；走查查询失败跳过本轮不冒进（改前守卫查询
    失败返回 None 会落到候选放行=fail-open）。守卫命中尾巴接 _rework_wait_on_record
    伴生信号：REWORK 待重交付态如实指「待调度席重派 worker」（勿重叫审）。
  M-2 滞留标签补流转（打标通路补全）——新增 _stuck_label_flow：交付回执在卷
    而标签滞留 S-执行中/S-排队（REVIEW-DUE 判据=最新评论命中回执无倒查，T3
    报告/勘正夹层一压顶即永久错过流转，#585 标签滞留根因）→ 补流转 S-审查
    （只前进）；recover 守卫命中与 DEAD-CHECK 已交付分支同接。S-返工 不动
    （REWORK 重交付回执叫审由 #495 M-2 域内通路接管）。
  M-3 DEAD-CHECK 未交分支全卷兜底——保守走查未命中时 _receipt_on_record
    再查：命中回执 → 按「已交付待审」分类（不再产出被 cron 机械执行链喂的
    「未交——recover --execute」误判建议，#585 根因③ patrol 侧半边）；
    _rework_wait_on_record 区分 REWORK 待重交付态给准尾巴；真无回执 →
    未交行零变化（防把真死单也堵死）。保守命中路径（seen_report/尾巴文案）
    逐字节零变化。

 v3.59（#634 批次 2026-09-12；教训源：#630 二轮 T3 建议②——M-1（#613）
   _report_on_record 与 _rework_wait_on_record 走查不对称：伴生判定 v3.58 已
   巡检预检头 continue 透明化，主判定漏同款——预检⑥在顶（正文携 #621 M-1
   「REWORK 重交付待复审重绑」文案）而 T3 报告在下时 walk 在预检评论截停误判
   REWORK 令 → rpt=False → 叫审尾退化「api.py comments N 2 审查」，停滞
   ≥DC_STALL_ESCALATE_H 的 DISPATCH-STALL 升级语（真卡点=终裁）随之失实）：
  P3 _report_on_record 增巡检预检头 continue 不截停（_rework_wait_on_record
    2186 同款透明化；自产动静正文 REWORK 文案不再被当终裁令/受理）。T3 在下
    即 True → 叫审尾保持终裁提醒/正确口径；_rework_wait_on_record、
    _receipt_scan、REVIEW-DUE/recover 回执检测零触碰。自检 +1（预检在顶携
    REWORK 文案+T3 在下→True）。

 v3.58（#630 REWORK-1 批次 2026-09-12；教训源：调度席 D3 独立复现——
   comments_583 快照「预检 17:25 在顶 + REWORK 回执 17:09 在下 + T3 未贴」复合态
   喂 v3.57 → rpt_after=False 且 rework_wait=True，尾巴误指「勿重叫审·待重派
   worker」，而该态真实等待=T3 审查（v3.56 正确）——预检正文携 #621 M-1 ⑥ 行
   「REWORK 重交付待复审重绑」文案被 walk 当终裁令截停）：
  M-1 R1 _rework_wait_on_record 复合态透明化——①巡检预检头（`### 巡检预检`
    前缀，_receipt_scan 同款）continue 不截停（patrol 自产动静，正文 REWORK
    文案不再被当终裁令）；②「受理」类 REWORK 评论 continue 不截停（受理后于
    worker 重交付，其下回执仍是在途待审的最新交付，v3.57 判 True 系语义纠错）；
    终裁令（非受理）在顶判 True 语义零变化，15:45 实证态回放不变。自检 +2
    （预检在顶+回执在下→False / 受理在顶+回执在下→False）。

 v3.57（#630 元复盘第四十二窗批次 2026-09-12；教训源：窗 2026-09-12 12:49:33→
   19:54:59 实测——50 轮 evt=True 12（24%）/evt=False 38 全 v3.56；#583 REWORK-2
   终裁 14:58:24 在手、T3 14:16:22 证据已用尽、worker 重交付被配额拖到 17:09:33，
   中间 15:45 催办行仍建议「api.py comments 583 2 审查」——_report_on_record 对
   「返工令为最新审查相关评论」态返回 False（旧证据作废口径正确），叫审尾却把
   「等 worker 重交付」态也指向审查动作=空转指挥（#341 M-2 同族新形态））：
  M-1 DEAD-CHECK「REWORK 终裁后待重交付」态尾巴校准——新增 _rework_wait_on_record
    （与 _report_on_record 同源走查的伴生第二信号，仅 rpt_after=False 时短路调用，
    常规路径零额外拉取）：新→旧走查 T3 报告头/交付回执先截（→False，等终裁/新
    交付待审两态叫审口径零变化），REWORK 字样非回执评论为最新审查相关事件 →
    True；_dc_nag_tail 增 rework_wait 入参：尾巴改「REWORK 终裁已贴——待调度席
    重派 worker 重交付（勿重叫审：T3 证据已用尽）」，复读附「（同首轮口径，限频
    重报）」固定语（ECHO_REPEAT_MARKS 族 → 纯复读轮 evt=False），停滞
    ≥DC_STALL_ESCALATE_H 改 DISPATCH-STALL 升级语（#427 W1 双守卫对称）。
    查询失败 → False 回落既有叫审口径（宁叫审勿静默零变化）；rpt_after=True
    与回执回退分支（receipt_scan[1] 路径）零触碰。自检 +9（判定矩阵 6 + 尾巴
    三态 3）。

 v3.56（#613 元复盘第四十窗批次 2026-09-12；教训源：窗 2026-09-11 20:30:36→
   09-12 01:11:01 实测——40 轮 evt=True 12（30%）/evt=False 28，S-审查队列 4-6 单
   在终裁活跃期（调度席 20-60min 级连发勘正/终裁/受理评论）下，DEAD-CHECK
   「已交付待审」每 0.5-0.8h（REVIEW_ACTIVE_QUIET_H 静默窗一过）即全文首报一轮，
   4/12 轮为纯复读 nag 轮；其中 #578 22:45:04 叫审行建议「api.py comments 578 2
   审查」而 T3 报告 21:23:57 已在卷 1.4h——调度席勘正评论 22:12:57 截停
   _receipt_scan 走查致证据就绪信号失明，#341 M-2 校准目标被同族形态击穿；
   另 runs 终态席条目 turnStatus=running 死账上窗记观察项后本窗复发成家族）：
  M-1 _report_on_record T3 证据在卷判定（叫审尾专用）——新→旧走查越过非审查
    评论继续前翻：正文含 REWORK_ORDER_KW（返工终裁令/受理 REWORK/REWORK 回执，
    旧证据作废或新交付待审）或命中交付回执（新交付比报告新）即 False，遇 T3
    报告头即 True。只接 DEAD-CHECK 已交付待审首分支的 rpt_after（原
    _receipt_scan seen_report 截停盲区）；REVIEW-DUE/recover 回执检测语义零
    变化（保守截停防「旧回执+新状态」误判，#231/#227 设计不动）。自检 +8。
  M-2 RECONCILE 终态席条目 turnStatus 死账清理——status 已对账 merged 而
    turnStatus 残留 running（473-review/578-review 实证，gate 扫描域外纯台账
    失真），pid 死+主单关单+终态标签同守卫下归位 done，明细落史同格式
    （#376 M-1 口径）。自检 +2。
  M-3 RSD 重派指引措辞收窄（#605 REWORK-1 留档待办件）——docstring/行注释两处
    「重派指引文本恒在行内/仍在行内不断」改为「仅首见轮与 DISPATCH-STALL 升级
    轮携带」与压缩分支实际行为一致；版本史段内同源措辞属历史记录不改写。
    零行为变化。

 v3.55（#605 元复盘第三十九窗批次 2026-09-11；教训源：窗 2026-09-11 10:42:09→
   19:52 实测——60 轮 evt=True 30/evt=False 30，其中 #578 调度席暂停评论
   （「前序产物未交付」+本单号）11:24 被 is_receipt「交付」二字宽口径误判成交付
   回执 → REVIEW-DUE 误流转 S-审查+误贴预检+人工掰标签 3 次+DEAD-CHECK「已交付
   待审」空转 6 轮（含 2 次 DISPATCH-STALL 升级）；REVIEW-SEAT-DEAD #593/#599
   席死即弃+峰时停派无法重派下各 15 轮全文连报零动作 6.3h，为窗内 evt 触发预算
   最大单一噪音源——「不限频」设计与 META-DUE M-6 前的 105 轮复读同族退化）：
  M-1 is_receipt 交付关键词否定语守卫——DELIVERY_KW_RE（#142 死常量收编）改
    「(?<![未不没无非])交付」：否定语境不算交付关键词；窗内另有干净「交付」
    （回执标题行等）仍判真不连坐。宁漏勿误口径落码——暂停/阻塞类调度评论不再
    能触发误流转+误预检+幽灵待审复读链。自检 +4（#578 实测形态反例/干净共存
    不连坐/四否定变体/标题行回执不受影响）。
  M-2 REVIEW-SEAT-DEAD 复读压缩+停滞升级——首见全文（连带失联检测尾不变）；
    同席（起=startedAt 同值）复读尾附「（同首轮口径，限频重报）」固定语
    （ECHO_REPEAT_MARKS 族 → 纯复读轮 evt=False，重派指引文本仍在行内不断）；
    席死停滞 ≥RSD_STALL_ESCALATE_H（4h，与 DC_STALL_ESCALATE_H 对齐）改
    DISPATCH-STALL 升级语（无固定语=恢复计事件=真升级信号），升级节拍
    RM_REANNOUNCE_H 同款、基准落 rev["rsdAnnouncedAt"]（调用方持久化检测
    rm_before 快照扩 rsd 字段）；滑窗缺失退化为首见全文（fail-open）；
    重派后新席 startedAt 变 → 复读键变不误压新死亡。自检 +7（首见全文/同席
    压缩/滑窗缺失退化/停滞升级+落账/节拍内回落/超节拍再升级续期/新席不误压）。

 v3.53（#596 元复盘第三十八窗批次 2026-09-11；教训源：窗 2026-09-10 21:54:09→
   09-11 10:10 实测——111 轮 evt=True 仅 9 轮，其中 REVIEW-MANDATORY #592 五连
   红行（08:44/09:06/09:26/09:45/10:05，每 gate 动作轮一报、间隔 ~20min）——
   #592 系续跑席代开单不入 runs 账，r_top 恒为一次性空 dict，rmAnnouncedAt
   无处落，#227 W-F 的 2h 限频对无条目单结构性失效（旧 docstring 明写「runs
   无条目时不落基准（每轮照报）」——#215 警报疲劳教训在无条目形态下破防））：
  M-1 无条目单限频基准落侧账本——RM_SIDECAR=patrol-rm-announced.json
    （RUNS.parent 小账本先例=PLAN_DRAIN_FILE）：无 runs 条目单首报把
    rmAnnouncedAt 同步落侧账本（JSON {工单号: ts}，保存时修剪 >168h 旧键
    防涨），限频窗内静默、超窗重报并续期——「宁可重复不可漏报」语义不变
    （仍每 2h 重报），只压 ~20min 级连刷；有 runs 条目单仍走条目内基准，
    行为零变化。账本缺失/损坏 fail-open=无基准照报。自检 +4（无条目首报落
    侧账/窗内静默/超窗重报续期/损坏账本 fail-open）。
 v3.54（#593 quota due 单调+跨年推断批次 2026-09-11；教训源：fresh 审查 e2575ec
   实锤 #573 M-1 首版两缺口——①record_balance depleted 分支无条件复写
   _depleted_probe_due（now 基准），HUD 45s poll/5min TTL 余额轮询每 5min 重算：
   缺 reset 的 30min 回退与远期 reset 的 24h 封顶持续推迟、due 永不到期，且
   record_429 排下的 30min 半窗被远期 reset 复写成 24h；②无年份推断只试
   (year, year+1) 且同年命中即用，跨年「刚过去」形态（now=2027-01-01 00:01 +
   next_reset="12-31 23:55"=6min 前刚重置）被同年解释误读为 2027-12-31 远未来
   → 误 24h 封顶，正确语义=5min 下限）：
  M-1 record_balance due 单调不推迟——仅旧 due 空/无效或新值更早时写；相同余额
    每 5min 重复入账，到 30min/24h 仍进 due_probe_pools，推迟只允许发生在真正
    探测路径 record_probe（探测退避续期；record_429/record_probe/record_ok 语义
    不变），恢复余额 pct<100 清 depleted 不变。
  M-2 _depleted_probe_due 年份候选 (year-1, year, year+1) 取 ≥now-1d 最近解释 +
    now_ep 注入（自检时钟隔离）；02-29 ValueError break→continue（换年再试）；
    对称边界 Dec31→Jan1 未来由 year+1 候选覆盖。勘正 v3.52「重置前 housekeep
    零空探」表述：24h 封顶（PROBE_RESET_MAX_DELAY_MIN）语义=重置前每日至多一次
    空探、非零空探（同 docs/dispatch/20260908-meta-review.md REWORK-2 勘误）。
  自检：#573 M-1 锚段按新语义重写+扩锚（同值轮询不推迟/429 半窗保留/24h 同值
    不推迟/真正探测续期闭环/跨年 Jan1↔Dec31 双边界/真实 quota_recover_probes
    连续两轮 1→0 回归门/名单联动成员化；旧「复写续期」锚断言的正是本单所修
    bug 行为，改写非放水）。

 v3.52（#573 元复盘第三十七窗批次 2026-09-08；教训源：窗 2026-09-07 21:35:07→
   09-08 10:45 实测——104 轮 evt=True 仅 7 轮全为真实事件零复读（#560 M-1+#569
   M-1 收窄机制整窗二连验证）；但 quota-state 账本两 depleted 池
   （bigmodel-coding-plan/Team1 346fcdfd，余额 API pct=100、next_reset=09-10
   07:16）recover_probe_due 停在 2026-09-07 08:07:42 过期 26h 不续期——
   due_probe_pools「未排程视作到期」→ 35/35 个 housekeep 轮各携双池
   QUOTA-PROBE → depleted 空探行 ~70 次，而余额 API 回包本就携 next_reset）：
  M-1 depleted 探测排程按余额重置时刻对表（quota_state.py 单源
    _depleted_probe_due）——next_reset 可解析时 due=重置+5min（夹 [5min,24h]，
    过远按日探保提前买额/恢复可见）；解析失败回退半窗 30min（fail-open）；
    record_balance 与 record_probe depleted 分支由「仅空时设一次」改「每次
    depleted 判定都续期」。重置前 housekeep 零空探（零到期零噪音既有设计闭合），
    429 路径 record_429 半窗续期语义不变。自检 +6（近重置对表/复写续期/24h 封顶/
    无 next_reset 回退/探测路径同源/到期名单联动）。

 v3.51（#569 元复盘第三十五窗批次 2026-09-07；教训源：窗 2026-09-07 10:26:49→
   21:07 实测——76 轮中 33 轮 gate 携「QUOTA-DEPLETED: 池耗尽 [两池 429 详情]」
   同文行（池自 2026-09-06 19:10/20:22 起 ~26h 持续耗尽），#560 M-1 修复后复读轮
   evt 已静默（本窗 12 个 evt=True 轮全部真实事件——v3.50 修复有效性首获整窗
   验证），但复读轮仍逐轮复读整行 ~400 字静态池详情：台账噪音+元复盘首键分布
   被 [WAIVERS]/QUOTA 段顶占（33/76 段）真动作段难辨——#256 W-A 🟠 行收窄同病）：
  M-1 QUOTA-DEPLETED 复读收窄——_quota_depleted_echo（W-A 同机制第七次推广）：
    复读丢静态池详情括注+固定建议尾，保「QUOTA-DEPLETED: 池耗尽」短键（全文/
    收窄形均含，自压缩不断档）+「已连续 N 轮；恢复时全行播报」；内嵌「（同上轮，
    已连续」∈ ECHO_REPEAT_MARKS——纯复读轮 evt=False 判定零变化。首见全文、
    断档归零、恢复后行自然消失。解析失败原样透传（fail-open 宁全文勿误伤）。
    自检 +8（首见全文/复读收窄/收窄形回喂不断档/断档归零/ECHO_REPEAT_MARK 在位/
    非 quota 行透传/组合器复读收窄形/组合器首见全文；勘误注记：首版头注误写
    「+5」，T3 #569 F6 勘正——diff 实增 8 个 ck 锚）。
  M-2 meta_review_template.md 参考统计命令 evt 口径修正——首键分类在多事件段
    「; 」拼接+审计段打头形态下失真（本窗 [WAIVERS] 首键 43% 无一真动作），
    改「分段统计+evt 轴」双口径参考命令（纯文档件）。

 v3.50（#560 元复盘第三十四窗批次 2026-09-07；教训源：窗 2026-09-07 00:06:52→
   09:47 实测——77 轮中 evt=True 13 轮，其中 4 轮为 QUOTA-DEPLETED 纯复读
   （08:04/08:24/09:05/09:24 与首报逐字同文零压缩），正是它们把「自上次复盘
   动作轮」推过 12≥12 阈值提前触发本单；而「（同上轮，已连续」压缩标记全史
   末次触发停在 2026-09-04 17:47，早于 GATE-DEDUP 首现（2026-09-06 04:47）——
   #524 M-2 防重入跳过轮 cmd 同为 "gate"，双相位稳态下与动作轮 1:1 交错，
   首不匹配即断的连计扫描在跳过轮恒断档：W5 以来六族行键压缩器
   （quota/unstable/hold/deferred/spawn-gated/deploy-stale）结构性全部失效，
   复读行全部按首见全文计事件烧触发预算）：
  M-1 连计扫描域单源收口——①_recent_gate_summaries 过滤 GATE-DEDUP 前缀轮
    （跳过轮 summary 只含固定语永不含行键，滤除零判定面变化）；②_quota_repeat_suffix
    与 _gate_quota_normal 缺省域、cmd_gate 配额滑窗生产域三处由全量尾 50 改走
    该单源（#351 W4「gate 同源连扫防交错断档」教训的补全批——当年五处行键
    连计改了，_quota_repeat_suffix 两处缺省域与一处生产域漏网）。修复后纯复读
    轮自动携「（同上轮，已连续 N 轮）」→ ECHO_REPEAT_MARKS → _emit_gate 判
    evt=False（#392 观察项③设计通路恢复贯通），首见/升级/混合动作轮照计不变。
    自检 +3（单源滤 GATE-DEDUP/缺省域跨跳过轮连计/连计计数不被跳过轮断档）。

 v3.49（#538 元复盘第三十三窗批次 2026-09-06；教训源：窗 2026-09-06 04:13:44→
   13:26 实测——69 轮 history 中 29 轮 gate 全部打 [WAIVERS] 全量键清单横幅，
   其中 27 轮逐字重复（fp=5751553414f2 十小时不变），横幅段落占 history 字节
   大头且把真动作段（PRECHECK/REVIEW-DUE/DEAD-CHECK）挤到可视尾部；#364 指纹
   设计目的即「指纹可核对轮间表未变」——表未变时键清单逐轮复读属审计段自造
   浪费（v3.7 W5 配额行 22/22 轮逐字重复同病先例，当年以复读压缩收口）：
  M-1 [WAIVERS] 审计段 fp 未变压缩——_emit_gate 落痕前倒查 history 上一条带
    [WAIVERS] 段的记录，指纹一致即压成短形式 `[WAIVERS] n=N · fp=<d> · 同上轮
    未变（全量见 fp-waivers.json · 快照留痕）`（fp 保留=下一轮可比对；键清单
    见上一轮+fp-waivers.json+每小时 [SNAPSHOT] 快照，审计链不断）。表变更/首
    轮无前历/INVALID 长鸣/指纹解析失败一律回全量原样（fail-open 只省噪音不改
    语义）；[WAIVERS] 打头语义与 _is_action_rec 剥段判定消费面零变化。自检 +3
    （fp 未变压缩/变更恢复全量/无前历与异常形态原样）。

 v3.48（#524 元复盘第三十二窗批次 2026-09-06；教训源：窗 2026-09-05 19:23:54→
   2026-09-06 03:28 实测——①#489 @19:25:27 LIVENESS? Δcpu=-24.9s/Δt=77min 打在
   已交付待审单上（回执 18:06:42 在手、REVIEW-DUE 18:25:06 已流转、19:28:20 关单），
   同代基线——v3.47 代际守卫防不了同代滞留，全史第 4 例（#509 窗 3 例在案未修）；
   ②#518 调度席 01:37:14 贴「【调度席·暂停 01:37】」→ 01:48:10 定时包装器仍按
   DEAD-CHECK 建议自动续跑（gate-heartbeat.log:2157「第 1 次自动恢复」），三档
   recover 守卫都不覆盖评论形态叫停，结果歪打正着（#392 口径：机制缺陷不受结果
   正当性开脱）；③窗内 42 轮 gate=x4 系 24+x7 系 18——schtasks mb-patrol-gate
   start=2026-09-01T12:47:00 PT20M 只产 :x7 系，:x4 系=SKILL.md 3.5 工作区 cron
   『ModelBridge 调度循环』残留（红队#7 删 cron 判定逾期 5 天未执行，登记调度席），
   #518 双门 DEAD-CHECK 公告 74s 二连（01:46:59+01:48:05）即其产物；④meta-last
   legacy 计数漂移 6.9×（窗前 events=1003 vs 结构化 evt=True=145：v3.46+ 每轮
   [WAIVERS] 审计段打头使纯空转轮 summary != "no-action"）：
  M-1 liveness_scan 交付态守卫——reviewSince/finishedAt 在册的记录跳过采样与判定
    （进程滞留=收尾常态非活挂，照报「taskkill+重派」=诱导对已交付单重派，W3 误派族
    新入口）；该状态由 DEAD-CHECK「已交付待审」既有线接管。自检 +3（reviewSince 跳过/
    finishedAt 跳过/无标记同参数照报回归守卫）。
  M-2 gate 防重入门 GATE-DEDUP——距上一条 history gate 轮 <GATE_MIN_INTERVAL_MIN(10)
    分钟即在 board_state 拉网前轻量跳过（patrol.lock 只防并发重叠防不了错相背靠背
    双扫）；跳过轮落 GATE-DEDUP 痕 evt=False（不烧 META-REVIEW 触发预算）+版本行
    （哨兵内容判活签名不断）；MB_GATE_FORCE=1 强制全扫。单轨 20min 节拍永不触发，
    只拦双触发源错相双扫。自检 +4（3min 跳过+落痕 evt=False/21min 全扫回归/
    强制通道）+自检级 MB_GATE_FORCE 沙箱（桩跑 gate 背靠背秒级间隔，全局强制全扫，
    M-2 断言显式 force 走守卫路径）。
  M-3 cmd_recover 调度席暂停令守卫——评论首行「【调度席·暂停」前缀且 created_at
    晚于本代 startedAt ⇒ 不自动续跑（解除=重派新代自然解禁或转 S-阻塞 走
    HOLD_LABELS）；查询失败/字段损坏 fail-open 不拦截（不引入新误阻）。自检 +3
    （活跃暂停不续跑/新代解禁照常候选/散文引用不误伤）。
  M-4 meta-reset 双口径——events 键 legacy 口径逐字不动（工单卡定义锚定，旧引擎
    累计差兼容），新增 events_action=结构化口径动作轮累计（_is_action_rec），每个
    meta-last 快照自带真动作轮读数，口径漂移观察零成本。自检 +2（legacy=3/新键=1
    夹具直接复现漂移形态）。

 v3.47（#509 元复盘第三十一窗批次 2026-09-05；教训源：窗 2026-09-05 13:40:13→18:45
   实测——#486 @14:28:12 LIVENESS? Δcpu=-11.6s/Δt=179min、#489 @18:05:05 Δcpu=
   -54.9s/Δt=297min 两例，Δcpu 皆负，而两会话分别于 14:25:19/17:48:03 才重派
   （实际年龄 3min/17min）——spawn 换代合并保留了旧代 liveness 基线，扫描侧拿
   新进程采样对旧代基线做差必然 Δcpu<0 且 Δt 虚高，对健康新会话误报「活挂嫌疑
   ——挂死须重启」，该指引若被执行会误杀健康会话）：
  M-2 liveness_scan 代际守卫——基线 ts 早于本代记录 startedAt ⇒ 视为换代残留
    （写路径漏清的防御面；根因修在 spawn.py #509 M-1 换代清基线），当「无基准」
    仅重新采样不判定；同代基准判定逐字不变。自检 +2（跨代基准不报警/同代基准
    同参数照常报警回归守卫）。

 v3.46（#495 元复盘第三十窗批次 2026-09-05；教训源：窗 2026-09-05 08:23:37→12:46
   实测——spawn --rework 把 #473 打 S-返工（08:40:34），REWORK 回执 08:56:55+pid 死
   后 09:04-09:24 四轮 gate 静默（S-返工 不在 REVIEW-DUE 扫描域），直到调度席
   09:30:59 手工掰回 S-审查才在 09:43:55 触发，叫审延迟 47min 全悬人工兜底；
   机器两度休眠致哨兵红文件长期在册，SENTINEL-RED 每轮全文复读，窗内 8 轮携红、
   其中 5 轮纯复读全 evt=True，占当窗 META-REVIEW 触发压力 5/12）：
  M-1 SENTINEL-RED 复读压缩——sentinel_watch_note 增 prev_summaries 注入：
    近 50 轮已现 SENTINEL-RED → 尾附「（同首轮口径，限频重报）」（ECHO_REPEAT_
    MARKS 族）→ 纯复读轮 evt=False；首见全文计事件不变；gate 滑窗单源上提
    （QUOTA 压缩 #208 W5 与本件共用，零额外读盘）。
  M-2 S-返工 整域纳入 REVIEW-DUE 扫描域——detect_review_due 域检查与一次性闸
    扩到 S-返工（#341 M-1 同族第三型盲区：S-执行中 #130→S-审查 #341→S-返工 本件）；
    transition_review 增 state 参，S-返工 触发时动作行如实写「S-返工 → S-审查」
    不假称「维持」；REWORK 重交付回执+pid 死从此自动叫审，无需调度席手工掰标签。

 v3.45（#474 元复盘第二十九窗批次 2026-09-05；教训源：窗 2026-09-05 02:15:50→07:4x
   实测——#473 首席 04:43→07:39 活挂约 3h，pid 恒活→DEAD-CHECK 盲区 12 轮 gate
   全 no-action 零告警，调度席人肉判活又误读 CPU 累计值；git credential fill
   5s 单试超时致死轮 ×4（heartbeat.log:1661/1759/1760/1864）账本零痕；
   META-REVIEW DUE 开单滞后期全文复读全史 105 轮实录）：
  M-1 活挂嫌疑探针——liveness_scan：status=running 且 pid 活的单逐轮采样 CPU
    累计值落 runs[n]["liveness"]，间隔 ≥LIVENESS_STALL_MIN(20min) 且增量
    <LIVENESS_CPU_EPS(5s) → LIVENESS? 行（首见全文计事件，复读携「（同首轮口径，
    限频重报）」evt=False；嫌疑解除清基准重新首见）；gate 接线+落账条件并入
    live_marked；digest 增 cpu累计+Δcpu/Δt 双读数（防累计值误读复发）。
  M-4 credential fill 两试+致死轮可见化——_credential_token（run_fn 可注入）：
    5s 首试+10s 补试；两试全败 _auth 落 [CRED-STALL] 行再 SystemExit（原实现只
    落 heartbeat log，账本对「监控盲窗」零痕）。
  M-6 META-REVIEW DUE 复读压缩——_meta_due_line 单点：近 50 轮已现 DUE 行 →
    尾附固定语（ECHO_REPEAT_MARKS 族）→ 纯复读轮 evt=False 不烧触发预算。

 v3.44（#448 元复盘第二十七窗批次 2026-09-04；教训源：窗 2026-09-04 12:32:49→20:22
   实测 #432 REWORK-1 回执 12:44:45 后 T3 二审 18:20:43 才跑，5.6h 空窗内叫审行
   3 轮（13:27/15:27/17:47）因行间唯一差异=「已等 X.Xh」数字增长而全部计事件——
   本窗 gate 触发事件 15 个中占 3 个（20%），且「回执已贴、T3 未跑」态升级通路
   为空（v3.41 M-1 只覆盖 report_after=True 半边））：
  M-1 证据未就绪叫审行复读回声化+审查停滞升级——_dc_nag_tail report_after=False
    路径对称补齐 v3.41 双守卫：非首见（repeat=True）附「（同首轮口径，限频重报）」
    固定语→纯复读轮 evt=False；停滞 ≥DC_STALL_ESCALATE_H 改 DISPATCH-STALL 升级
    语（「T3 预审未跑已超 4h——无审查动作」，无固定语计事件=真升级信号）。首见
    文案逐字不变；调用点零改动（两路径本就同参直传）。

 v3.43（#446 派单模式实验批次 2026-09-04；协调人令「到底是按照难度分，还是活都 FLASH
   干 5.3 审核——做个切换功能，随时切换两种模式，每种模式运行一段时间验证哪种更优」）：
  B-1 gate 模式横幅——_emit_gate 两分支（NO-ACTION/ACTIONS）紧随首行恒落一行
    [MODE] 横幅：当前派单模式+自切换起运行时长（防 flash-all 实验期忘记切回）。
    首行 ACTIONS(n):/NO-ACTION 分流协议永不让位（cron 调度席按首行分流），横幅
    只做第二行。配置单源=dispatch_mode.py（spawn.py mode set/show 写读；
    _dispatch/dispatch-mode.json 缺失/损坏回退 tier=现状零变化）。自检 +1
    （两分支横幅行形态+时长格式锚，版本行/首行协议既有断言不放松）。

 v3.42（#436 corpus 自动并入批次 2026-09-04；协调人授权「你提交给知识库的分支给
   合并了。以后都自动合并进去」——corpus 策略从「仅同步分支」（R-CORPUS-1）升级
   为「同步分支+自动并入 main」）：
  H-1 housekeep 末尾新增 corpus 合并通道——子进程调 corpus_auto_merge.py run
    （fetch→列未合 sync/*→按（日期,票号）升序逐支 --no-ff→知识冲突 keep-both/
    演进更替机械消解（t264 先例：携带旧版 vs 本支 REWORK 取演进侧）→toml 条件
    解析+冲突标记校验→推合并分支→API 建 PR→API 合并→删分支，main 有分支保护
    走 PR 代合，先例 PR #1）；[CORPUS] 行落痕 housekeep history，失败/超时只
    [WARN] 不阻断其余清扫——fail-closed 在脚本内实现（出错分支留在远端待人审，
    绝不半合并静默继续）；临时克隆固定路径复用续跑、稳态删除；凭据走 git
    credential helper，日志零凭据；corpus 主工作树（脏）与母项目全程只读零触碰。

 v3.41（#427 元复盘第二十五窗批次 2026-09-04；教训源：窗口 2026-09-04 02:23:14→
   06:07 实测——14 个 evt 事件轮中 8 轮（57%）为 DEAD-CHECK「已交付待审——待调度席
   终裁」复读轮（#409/#411/#415 各 ×2+#422/#423 各 ×1，行间唯一信息=「已等 X.Xh」
   数字增长；对应调度席终裁等待 3.5h×2+#415 挂 4h+），t281 F3 限频只压频率不压
   事件预算——META-REVIEW 触发读数 13 中 8 轮为该族复读，与 v3.39 M-2 消化的
   SPAWN-GATED/未交复读同型（复读烧触发预算），但「未交」族 M-1 已有压缩器而
   「已交付待审」族漏配）：
  M-1 等终裁复读回声化+停滞升级——①_dc_nag_tail 增 stall_h/repeat 入参：非首见
    （dcAnnouncedAt 基准已在）且停滞 <DC_STALL_ESCALATE_H 的「T3 报告已贴——待
    调度席终裁」行附「（同首轮口径，限频重报）」固定语（ECHO_REPEAT_MARKS 既有
    标记零新表项）→ 纯复读轮 _emit_gate echo_only 判 evt=False，不再烧触发预算；
    ②停滞 ≥DC_STALL_ESCALATE_H（新常量 4.0h，依据：上窗关单最大 241.6min、本窗
    #409/#411 终裁等待 3.5h 为常态上限）→ 行改 DISPATCH-STALL 升级语（无固定语，
    恢复计事件=真升级信号；升级轮每 DC_REANNOUNCE_H 节拍重复属报警语义「宁多
    触发」）；③新 _review_wait_hours（_review_wait_note 数值版，基准缺失/损坏
    返回 None）供升级判定，_review_wait_note 改基于其实现（行为逐字不变）。
    首见行（无基准）与证据未就绪路径（报告未贴仍建议叫审）文案零变化。
    本窗回放（复算见研报）：触发读数 13→10——窗内 8 轮已交付待审行中 5 轮为首报
    （行 707/710/713/714/724，窗前 history 无该族行=零基准，照计）保留，3 轮复读
    （行 726 已等 2.6h/行 730 已等 3.4h/行 733 已等 3.5h）转 evt=False；本单 #427
    的 05:47/06:02 触发将顺延至后续真事件凑满（本窗已等最久 #415 若仍无终裁，
    06:27 前后以 ≥4h DISPATCH-STALL 升级轮重现 evt=True——升级语义宁多触发）。
    自检 +7（418→425：首见/复读/升级三态文案、证据未就绪路径不变、
    _review_wait_hours 数值口径、复读行与升级行 _emit_gate 落痕 evt 两态）；
    M-2 催办基准周期重置——_refresh_review_cycle 基准前移时同步清除 dcAnnouncedAt
    （返工重交付/T3 新报告后的首次等待播报=新状态回归全文首报，不被误标「同首轮
    口径」回声；本窗 742 行 #422 新周期首报形态实证）。自检 +2（425→427：
    前移清基准/未前移保留两态）。

 v3.40（#423 元复盘第二十四窗批次 2026-09-04；教训源：窗口 2026-09-03 21:21:45→
   2026-09-04 01:47:44 实测——patrol-sentinel.log TypeError ×44 全部落在 00:00-09:59
   单数字小时（09-02 夜 20/09-03 夜 20/09-04 凌晨 4），哨兵 30min 轮次整夜全灭：
   包装器 cmd `%time%` 夜间输出「 1:07:01.46」（单位数字小时+双空格），
   HB_ROUND_TS_RE 原要求恰好一空格+两位小时必不匹配 → heartbeat_status
   state="none"（age_min=None）→ cmd_sentinel 的 reason 字典字面量三值急切求值，
   「stale」键 f-string {age_min:.0f} 对 None 直接 TypeError——红文件路径永不达，
   夜间 gate 真停摆时哨兵恰在最需报红的场景全盲（#289④ 互查另一半失守）：
  M-1 心跳时间戳解析鲁棒化+哨兵崩溃护栏——①HB_ROUND_TS_RE 分隔放宽为任意空白
    （含双空格）、小时放宽一位或两位数字（strptime %H 本就接受非补零，两位小时
    旧格式零变化）；
    ②cmd_sentinel reason 改预计算 age_txt（age_min None → "?"，仅影响不可判活
    场景文案）——state=none 不再崩，SENTINEL-RED 红文件+告警行照常落盘。
    自检 +3（415→418：夜格式 ok/stale 两态解析、none 态 cmd_sentinel 无异常落红）。

 v3.39（#405 元复盘第二十三窗批次 2026-09-03；教训源：窗口 2026-09-03 10:28:53→
   18:08:14 实测——#400 交付回执 13:55:33 在案，被调度席 14:01:06 增补卡保守截停
   （_receipt_scan #231 口径），REVIEW-DUE（只看末条）与 DEAD-CHECK 倒查分支双双
   漏检 → 14:27→18:07 recover 每轮判「异常退出候选」：①机器代笔 SESSION-HANDOFF
   逐轮重贴 12 条同文评论刷屏 issue（进程死后 session.log 尾部不变→代笔内容逐字
   相同，去重缺位；REWORK-1 勘误：首版误转录 ×13，heartbeat/时间线复算真值 12，
   下同——候选轮 12/rc=4 11/代笔 12）；②spawn 连续 11 次 rc=4 撞峰时停派守卫（spawn.py [REFUSE]
   打在 stdout，cmd_recover 只回显 stderr →「spawn 失败(rc=4)：」空因只在
   heartbeat 日志，gate/history 双盲）；③gate DEAD-CHECK「进程死/未交——查评论，
   无报告则 recover --execute」同文复读 13 段+PEAK-HOURS 同文复读 13 段（各=首见 1+复读 12，
   DC#400 distinct texts=1；REWORK-2 勘误：段级口径勿与 recover 候选轮 12 混记），
   M-2 触发读数 23 计数轮中 13 轮为含该复读段轮（其中 11 纯复读轮 v3.39 转 evt=False，
   56% 触发预算烧在零新信息轮；18:07:39 spawn 成功=
   已交付单被真实续跑，恰因调度席增补卡新增四题而「歪打正着」，机制缺陷不受
   结果正当性开脱）：
  M-1 DEAD-CHECK 未交分支复读压缩+真实状态——新 _dc_dead_line：①recover 自动
    续跑被拒时 runs 落 recoverFailStreak/recoverFailAt/recoverFailNote（spawn
    失败原因自 stdout [REFUSE]/[provider] 行提取，_spawn_fail_note；成功续跑即
    清除），gate 行改携「recover 自动续跑已连续被拒 N 轮（原因）——恢复后自动
    重试，无需人工」；②同单同文复读首见全文、复读压缩为键+「同首轮全文，已
    连续复读 N 轮」（_hold_echo 同机制第六次推广，键=「DEAD-CHECK #N（进程死/
    未交——<变体>」全文行与压缩行均含；被拒次数/原因为活值随行携带，键变
    （查评论⇄recover被拒）断档回全文）。
  M-2 复读压缩行纳入 evt 静默判定——新常量 ECHO_REPEAT_MARKS=既有四族压缩行
    固定语「（同首轮全文/（同首轮口径/（同首轮，/（同上轮，已连续」，_emit_gate
    echo_only 判定由「全动作 ∈ ECHO_ONLY_LEADS 前缀」扩为「前缀 ∨ 含压缩标记」
    （ patrol 自产压缩行固定语，机械子串判定零形态匹配；#392 观察项③同窗收口：
    QUOTA-DEPLETED 复读行携 _quota_repeat_suffix 后缀即可机械区分首报/复读）。
    本窗回放：触发读数 23→12（11 纯复读轮转 evt=False，14:07 轮含
    SESSIONID 回填真动作仍计），复读不再燃烧触发预算。
  M-3 机器代笔防刷屏+防自掩蔽——①cmd_recover 贴代笔前 _machine_handoff_dupe
    查同文（逐字相等）已在案则跳过（fail-open：查询失败宁重贴不漏贴）；②
    _receipt_scan 审查动静跳过族增机器代笔行（patrol 自产、首行形态固定
    MACHINE_HANDOFF_MARK，前翻不截停——代笔是 recover 留痕非新状态，其下即
    回执时不得自掩蔽；调度席/工人评论仍照旧保守截停）。
    自检 +19（396→415）。

 v3.38（#392 元复盘第二十二窗批次 2026-09-03；教训源：窗口 2026-09-03 07:45:20→
   09:27:28 实测——#375 已于 07:20 合入 main（2fed9e3）+调度席裁定+「S-已合」标签在案，
   gate v3.36 仍三轮误报「进程死/未交」（07:26/07:43/07:47，回执被裁定评论掩蔽），
   07:47:58 定时包装器（gate+recover 错峰节拍）按误报自动执行 recover --execute 误续跑
   已合并单（#118 类事态首次自动成真：空转 T2 会话 07:47:56→07:50:48 自报「交付本体
   零缺陷、零改动」，REVIEW-DUE 对旧回执重检测致 S-审查 标签回流，调度席 08:05:06
   重关留痕；I1 止血修复滞留 t388-meta-deadcheck-merged-guard 分支未合入——#388 终裁
   「尽快合入」在案，部署空窗期危害实证）；同窗 META-REVIEW 触发 13 计数轮中 6 轮为
   零新信息复读（SPAWN-GATED 连计行 ×4+precheck 去重跳过 ×2），距上窗仅 1h42m 再触发）：
  M-1 recover 终态标签硬守卫——cmd_recover 在 HOLD_LABELS 之后新增 FINAL_LABEL_STATUS
    档：issue 标签 ∈ {S-已合, S-废单} → 打印「终态标签在案——不续跑」并跳过。与 I1
    （gate 侧建议行改写，t388 分支在途）互补分层：建议行防「人按误报执行」，本守卫在
    自动续跑执行点物理截停——部署空窗期（修复滞留分支未合入）实测危害即 #375。
    自检 +3（S-已合 桩跑拒绝/S-已合 桩跑 runs 零变化；S-执行中 同形态照走候选
    分支不误伤）。
  M-2 复盘事件口径三级收口——history 记录新增结构化 "evt" 键（v3.38 起每行携带）：
    _log_history 增 event= 形参（显式 False 仅用于两类零新信息轮：①gate 全动作均为
    可解释静默族（SPAWN-GATED:/SPAWN-DEFERRED:/SPAWN-HELD: 打头，新常量
    ECHO_ONLY_LEADS，_emit_gate 判定——首见全文与压缩行同前缀，机械判定零形态匹配）
    ②precheck 手工直跑去重跳过（precheck.py event=posted）；缺省按既有 summary 口径
    计算=全部既有调用方落痕零变化；[GAP] 断档恒 evt=True（断档即事件口径不变）。
    _is_action_rec 优先读 evt、缺字段走 legacy（旧记录同文件混读兼容）；summary 文本/
    五处连计扫描（_recent_gate_summaries 走原文）/meta-reset legacy 口径
    （summary!=no-action，工单卡口径）三处不动。本窗复算：触发时刻事件 12→6
    （21 行窗口 14→8）。自检 +7。

 v3.36（#379 元复盘第二十窗批次 2026-09-03；教训源：窗口 2026-09-03 00:43:04→
   02:23:27（触发轮冻结 20 行/动作轮 13 剔触发=12 与引擎读数零漂移）实测——
   SPAWN-READY 连续 5 轮广告（#375 已等 1.7h→3.0h、#374 已等 1.7h→2.0h）零补席
   行动，夜间调度席被 #370/#371/#372 三线审查+返工占满，普通广告无提醒级差；
   同窗 precheck 手工直跑 3 轮全「去重跳过」改在 precheck.py（#379 M-2））：
  M-1 SPAWN-READY 排队积压升级语——最久排队 ≥2h（新常量 SPAWN_QUEUE_BACKLOG_H）
    _queue_age_note 老化后缀内追加「；⚠排队积压≥2h——请调度席优先补席或显式
    缓办」（类比 #376 M-2 决策债升级语；引擎不代派，补席/缓办都是调度席决策；
    created 解析失败走既有空串路径不升级）。自检 +3（3.6h 触发/10min 不触发/
    恰 2h 边界与 1.9h 不触发）。

 v3.35（#376 元复盘第十九窗批次 2026-09-03；教训源：窗口 2026-09-02 22:06:50→
   2026-09-03 00:23:10（触发轮冻结 24 行）实测——[RECONCILE]「修正 N 条」窗内
   3 轮共 4 条目（#320-review/#364/#364-review/#365）但明细 print 即逝，history/
   heartbeat 均不落痕，复盘只能快照 diff 反推（违铁律②可复算精神）；同窗
   SPAWN-GATED #303 挂卡 76→89 轮·13→16h 全窗 14/14 轮 gate 复读无升级机制，
   #364 W2 缓办项到期）：
  M-1 RECONCILE 明细落史——reconcile_runs 返回值 int→(条数, 紧凑明细串)
    （「#n→终态/补关/zombie-cleaned」顿号连接），cmd_housekeep 汇总行携
    「修正 N 条（明细）」进 history 落痕；对账判定/幂等/守卫/人工态不覆盖
    等消费面零变化。自检 +4（明细串三形态主单/-review/僵尸键 + housekeep
    落痕明细断言），既有 7 处计数断言同步解包收紧。
  M-2 SPAWN-GATED 决策债升级语——挂卡 ≥24h（新常量 SPAWN_GATED_ESCALATE_H）
    压缩行追加「；⚠决策债≥24h——请调度席裁决（放行/废单/改派）」（age None/
    未满阈值段省略；行键连计匹配不受影响）。引擎不代裁，只把「该裁决了」
    随卡面置顶。自检 +2（阈值上界触发改前无此段/下界 23.9h 与 age 缺省省略）。

 v3.34（#364 元复盘第十八窗批次 2026-09-02；教训源：窗口 2026-09-02 20:00:00→
   21:22:37 实测豁免表 4 条 1.3KB、每 gate 轮全量复读（80min 内 9 轮 ×~1.4KB），
   且 >900 字符截断把表尾 359⑧ 条目 reason 切烂只剩「交付物=spa」——审计自己
   造浪费还丢证据；同窗另两例（#359⑧ 裁定后 24.9min 同结论评论重贴、⑧ 豁免
   双重不生效）改在 precheck.py（#364 M-2/M-3），本文件只动审计段）：
  M-1 豁免审计段压缩——_waiver_audit_note 全量 JSON 复读改「n=<条数> · <issue><项>
    键清单 · sha256 前 12 位指纹」（_emit_gate 注入出口不变）；全量内容以
    fp-waivers.json 为唯一权威（housekeep [SNAPSHOT] 每小时快照留痕+指纹核对轮
    间一致性），900 字符截断分支撤销——键清单天然有界，「JSON 断裂+（截断 标记
    粘连后续段」烂尾形态不再可能出现。[WAIVERS] 打头/「; 」分段/内务豁免口径
    零变化（_is_action_rec 消费面不变）。自检 +2（指纹确定性/60 条表 <600 字符
    防膨胀），338 非空表断言改键清单形态。

 v3.33（#358 元复盘第十七窗批次 2026-09-02；教训源：第十七窗实测 SPAWN-GATED #303
   「已连续 51 轮」19:02:36 与 19:07:12 两轮同显而真值 59/60——v3.32 先滤后切只除
   了交错稀释，[-50:] 截尾上限仍在，双轨 gate（:04×:07 双相位）增速×2 下数小时再
   饱和；同窗 #303 卡自 08:26 起连挂 10.7h 仅以连计行复读，挂卡时长不透明）：
  M-1 连计取真值——_recent_gate_summaries 默认去截尾（limit 归 None，先滤后不再
    切），五处行键连计（spawn_gated_line/_hold_echo/_deferred_echo/deploy_stale_
    check/_pool_unstable_echo）打印真实轮数；连计扫描首不匹配即断，全量域零额外
    成本（_read_history_entries 本就整读文件）；显式传 limit 的既有调用（无）行为
    不变，配额族四处既有口径零变化。自检 +2（120 行 1:1 交错夹具：v3.32 饱和于 51/
    本版 61 真值；显式 limit 截尾单元）。
  M-2 挂卡时长可见——spawn_gated_line 压缩行增「·挂卡 Nh」段（新 helper
    _gate_key_first_age_hours：当前键在 history gate 轮首见 ts 距今小时数，键变自
    动重计；ts 解析失败/键未出现段省略不阻断）。门槛卡解除靠调度席放行句手动动作
    无自动超时，时长随卡面可见化供裁决「是否继续持有」。自检 +4（时长值/键变重
    计/坏 ts 省略/键未出现）。

 v3.32（#351 元复盘第十六窗批次 2026-09-02；教训源：第十六窗实测 SPAWN-GATED #303
   连计「已连续 25 轮」两轮不增——[-50:] 先切物理行后滤 cmd=gate，gate/housekeep
   1:1 交错下窗内只容 ~25 个 gate 轮，行键连计饱和失真）：
  W4 连计窗口先滤后切——新增 _recent_gate_summaries 单源（先滤 cmd=gate 再截尾
    50），spawn_gated_line/_hold_echo/_deferred_echo/deploy_stale_check/
    _pool_unstable_echo 五处自读改走同一helper，「已连续 N 轮」恢复真实增长；
    配额族（_quota_repeat_suffix/_gate_quota_normal/cmd_gate/quota_recover_probes）
    四处既有口径零变化。自检 +2（饱和夹具 60 行×1:1 交错：改前 26/改后 31；
    helper 单元：housekeep 轮不计入）。

 v3.31（#341 元复盘第十五窗批次二 2026-09-02，基于 v3.30 叠加；教训源：第十五窗
   实测「已交付待审」叫审 6 次、5 次发生在 T3 预审报告已贴 22-52 分钟之后——
   建议行「api.py comments N 2 审查」全程空转，审查证据已上板，卡的是终裁）：
  M-2 已交付待审叫审行建议校准——_find_receipt_comment 重构为 _receipt_scan
    （同一次 limit=50 拉取双产出：倒查回执 + 回执后是否已贴 T3 报告 seen_report，
    走查口径不变：审查动静前翻、非审查评论截停、#231 防误判语义零变化），
    原函数委托改写、recover 守卫等既有调用方零变化；回执后已有 T3 报告时叫审行
    尾巴改写「T3 报告已贴——待调度席终裁」（_dc_nag_tail），无报告保持原取证
    命令。叫审本身不停（停滞 >0.5h 仍照报，静默窗/限频口径不动）——只修建议
    指向，不削减提醒。自检 +13：_receipt_scan 矩阵 6 + 委托一致 1 + 叫审尾巴
    2 + 桩跑 cmd_gate 4（三单最新评论非回执 REVIEW-DUE 静默前置/T3 已贴改写/
    预检掩蔽改写/无报告保持原建议对照）。

 v3.30（#341 元复盘第十五窗批次 2026-09-02，教训源：#318 REWORK-2 重交付 08:10:31
   贴出后 gate 全静默、08:23:41 调度席手工直跑预检接管——#242 同族第二例）：
  M-1 REVIEW-DUE 扫描域补齐 S-审查 无打标通路——#256 W-B 只覆盖 spawn 打标
    （labelHeld 注记）的 REWORK 重交付；REWORK 经原会话续跑修复时不经 spawn、
    无注记，单据停留 S-审查 即成扫描盲区（#242 实证 + #318 第二例）。现把
    S-审查 整域纳入扫描（超集，labelHeld 例外撤销），并加「同张回执只回诊一次」
    一次性闸：触发时把最新评论 id 记入 runs[n]["recallReceiptId"]，同 id 不重报
    （终裁/T3 报告/新回执贴出后 id 变化自动再武装）——防 S-审查 域内每轮重报
    预检（一次性语义同 labelHeld 触发即清）。动作行如实写「维持 S-审查——REWORK
    重交付回诊（无打标通路，S-审查 域内补扫）」，不假称 spawn 打标。
    自检同步：原「已流转 S-审查 不再触发」「W-B 无注记 S-审查 仍不触发」两条
    反例断言按新口径翻转为「补扫一次+同回执不重报」，#341 形态 +4 断言。

 v3.29（#338 密扫误报豁免通路批次 2026-09-02，教训源：密扫③对中文注释解析术语
   token PLAN_DRIFT_ROW_RE 形态误报，#329/#323 两例调度席裁定只能存评论、收口被迫
   走人工通道——同类第三例=机制问题非个案）：
  防滥用保证③豁免审计段——gate 每轮把 _dispatch/fp-waivers.json 全量内容落
    patrol-history（`[WAIVERS] <json>` 打头段，_emit_gate 统一出口注入；表缺失/空=
    零噪音不落，损坏=[WAIVERS] INVALID 行长鸣直到修复）。主判定在 precheck/api
    （命中行查豁免 ✅ 不计红+accept 全豁免放行+收口评论自曝），本文件只做审计
    落痕与事件口径豁免：HOUSEKEEP_LEAD_TAGS 入 [WAIVERS]（每轮审计段不改变任何
    工单命运，同 [RECONCILE]/[SNAPSHOT]/[QUOTA] 内务前缀口径——否则表非空期间
    每个 no-action 轮都会被 _is_action_rec 计成事件轮，META-REVIEW 被审计行
    误触发；显式列举防误伤原则不变，v3.25 M-1 同款）。

 v3.28（#323 PLAN-DRIFT 计划漂移机械检测批次 2026-09-02，协调人令「可以让巡检一起
   检查下，一个小时检查一次计划」；REWORK-1 变基 origin/main 20c88dd——首版 v3.24
   号已被 #305 占用（v3.25=#312/v3.26=#314/v3.27=#321 亦均占），按合序顺延 v3.28；
   09-02 实锤事故：plan_status.json mtime 新但内容五处过期——PLAN-STALE 只看
   mtime，对内容漂移全盲）：
  plan_drift_check(board)+gate 集成——检查 A 快照↔看板（plan_status.json 各条目
    issue 字段 #(\\d+) 引用逐条对看板裁决）+检查 B 章程↔快照（里程碑表行尾格「待办」
    而快照同 id=done）。60min 频控=_dispatch/plan-drift-last.txt（先例
    patrol-meta-last.txt），命中频控不静默吞——gate 尾注一行 drift-check deferred
    供心跳对账；零漂移=零动作行（对齐 PLAN-STALE 静默惯例）+尾注跑痕；复用 gate
    轮已取 board_state 零重复拉板。检查 A 判据按仓规「宁漏报不误报」收窄（工单卡
    字面口径会误报 #322 调度席 07:11 curated 快照的六处注记形态，验收要求真实现况
    零漂移——收窄对照证据见函数 docstring；REWORK-1 T3 复核认定收窄成立，实现逻辑
    不动只做变基适配）：done→引用单全 open 才报（≥1 已合引用=进度佐证不判，B-M4
    done+#317 在跑注记实证）；running/pending→引用单现处 S-阻塞/S-废单 才报（已合
    历史引用=登记/佐证注记不判，SAVEWORK running+#262、B-M6 pending+#241 实证）；
    非板引用（PR/已删）不裁决不猜。检查 B 双门防误报：里程碑表头签名（远景/依赖表
    不参与）+行首 ^[AB]-M token 全匹配（B-P0b/D0b 类跳过）。SKILL.md 巡检处置行
    同步（发现漂移→调度席直修快照；章程类开 T0 刷新单，先例 #322）。

 v3.27（#321 元复盘第十四窗批次 2026-09-02；v3.26 已被 t314-meta-gated-queue 占用，
   本批基于其上叠加，按合序先 t314 后本支）：
  M-1 前置列表形识别——#320 实证（2026-09-02 07:04 轮 SPAWN-READY 广告「2 排队
    （303,320）」）：卡面「前置 SAVEWORK 修复/#317/#318」，#317/#318 均 open 但
    DEP_MARK_RE（前置\\s*#N）要求 #N 紧随前置二字，列表形全盲 → 穿透广告。
    _dep_blocking 增段级扫描兜底：按 ；/。/换行 分段，含「前置|依赖」段内收集
    全部 #N（须位于关键词之后，排除「#N 的前置」反向指称），首个 open 前置即拦。
    原紧邻形优先语义不变（先跑 DEP_MARK_RE 再段扫，零回归）；宁少广告不假催
    同 #314 M-1 判例（漏广告=晚一轮回流，假催=每轮失实紧急）。
  M-2 reconcile 陈键隔离——runs.json「951」僵尸键三连窗实证（#314 §6.1 观察、
    #321 窗口复核仍在：status=running/pid="123"/startedAt 2026-08-30，系 t295
    自检漏沙箱事故夹具残留，v3.22 I-1 有档）：issue 号在 board 查无此号 →
    reconcile_runs 旧码直接 continue 永不清理。增隔离守卫：数字键+board≥50
    （防部分拉取误伤）+running+pid 死+startedAt>24h → status=zombie-cleaned
    落痕，幂等不再复发。
  M-3 VERSION-LAG 改进批次登记-部署积压报警——W2 三连窗实证（#312 W2→#314 W2→
    #321 窗口 history 全程 v=3.23，v3.24/v3.25/v3.26 三支未合）：改进批次合入
    无在带报警，J-2 报警器一直在抽屉里。housekeep 增 version_lag_lines()：
    扫 MAIN_REPO main log 的元复盘「改进指针」（<分支>@<sha> patrol v<版本>，
    #312/#314 报告提交先例、模板规约），登记的最高改进版本>运行版才报——
    离线零网络零写入，老批次版本追平自动静默，log 失败静默不产假噪音。
 v3.26（#314 元复盘第十三窗批次 2026-09-02；v3.24 已被 t305-meta-patrol-noise2
   预留未合、v3.25 已被 t312-meta-trigger-scope 预留未合，按合序顺延 v3.26）：
  M-1 SPAWN-GATED 登记/放行门槛单识别——#303 实证：卡面「前置 #280 且产品线全
    收口后放行，协调人令」复合门槛，#280 合入后 _dep_blocking 失明（剩余条件
    「产品线全收口」无 #M 可机读）→ 穿透 queued_spawnable，窗口 10 轮 gate 携
    「SPAWN-READY: …立即按优先级 spawn 补席（最久 #303 已等 5.3h→6.7h）」假紧急
    广告（本单禁提前执行，催了也不能派）。queued_spawnable 增 _gate_hold 过滤
    （GATE_HOLD_RE：标题/正文头 400 字「禁止提前执行|仅登记」），gate 出
    SPAWN-GATED 可解释静默行（对称 SPAWN-DEFERRED）+ _hold_echo 同机制复读压缩
    （首见全文、同键连计「已连续 N 轮」，卡面解除自动回 SPAWN-READY）。
    宁少广告不假催：漏广告代价=放行晚一轮 gate 回流；假催代价=调度席每轮读一条
    失实建议+假 SLA 老化计时。

 v3.25（#312 元复盘第十二窗批次 2026-09-02，窗口 00:13:08→02:47 快照实证驱动；
   v3.24 已被 t305-meta-patrol-noise2 预留（未合入），按合序顺延 v3.25）：
  M-1 META 触发事件口径收口——_is_action_rec 不再把纯内务轮计为复盘事件
    （[RECONCILE]/[SNAPSHOT]/[QUOTA] 三前缀显式豁免；全文件实测 261 动作轮中
    87 轮=33% 为内务，静夜被内务燃烧触发预算；[GAP] 断档与未来未知前缀仍计
    事件——断档即事件设计不变，豁免表宁缺勿滥防误伤）；空 summary/缺失不再
    误计事件（旧口径 ""!="no-action" 恒真）。
  M-2 meta-reset 子命令 + 事件路径 ts 扫描——meta-last 重置收敛到唯一入口
    （meta_review_template.md 任务四内联 python 废弃，双源漂移无生根处）；存储
    events 维持工单卡 legacy 口径（summary!="no-action" 含内务，供 v3.24- 旧引擎
    累计差，部署混版期零迁移风险），v3.25 引擎判定改 ts 扫描（数 ts>=ref_ts 的
    新谓词事件轮，不读存储值）——若存储新口径值，旧引擎会把内务轮全算成新增量
    → 元复盘单关单即虚假 DUE（本席推演阻断）；history 清空/轮转时 ts 扫描退化
    全量起算（偏高保守，时间路径兜底）。

 v3.24（#305 元复盘第十一窗改进批 REWORK-2 变基收口 2026-09-02；v3.23 已被 #301
   占用（池册批+REWORK-2 版本顺延），按 main 现值顺延 v3.24；基 origin/main
   f839be8 语义合并——#301 删除的 opencodego 三符号（OPENCODEGO_KEY/
   opencodego_days_left/opencodego_window_note）随其载体（#191 C 窗口提醒块）
   一并不再重放，J-1/J-2 两块挂新骨架）：
  J-1 SPAWN-DEFERRED 复读压缩（键模式第四次推广，_pool_unstable_echo 同款键连计
    非 _hold_echo 全文匹配）——前置未合入单每 gate 轮全文复读零增量信息（窗口
    实证 #303 前置未合入期间 19 轮中 9 轮携同一行，轮占比 47%）；首见全文、复读
    压缩为键+「已连续复读 N 轮」短行，压缩行含键自连计不断档，前置集合变化键变
    自动回全文；gate 调用点不传 prev_summaries（gate 段现值未过滤 cmd，混扫会被
    housekeep 轮 1:1 交错断档——_hold_echo docstring 同坑），函数内自读过滤
    cmd=gate 同款守卫；
  J-2 DEPLOY-STALE 部署漂移报警——Gitea API 只读 branches/main tip sha 对
    MAIN_REPO git rev-parse HEAD（只读零写），不一致→「main 已前进 X、本机
    HEAD Y——合并后主工作树未 pull 部署」；连续两窗实证漂移（v3.21/v3.22 整晚
    未部署，v3.22 账本保护生产未生效）；API/git 异常 fail-open 静默，复读键压缩。

 v3.23（#301 池册三级序/双泳道适配批次 2026-09-01；v3.22 已被 #300 占用，按合序顺延
   v3.23）：
  OPENCODEGO-WINDOW 提醒行随 opencodego/DeepSeek 备胎退场删除（quota_state.
  opencodego_window_note/OPENCODEGO_EXPIRES 整块撤销）——gate 输出少一行，哨兵/
  心跳/互斥锁口径不变；自检夹具同步：池序断言改三级名册+退场 hasattr 反证、六处
  夹具打桩去 window_note 对、urgent 全池耗尽行改无兜底口径、W-A/QUOTA-PROBE 夹具
  池换现役池（Team1/bigmodel，后者打 id 前缀夹具标签复现压缩键先例形）、
  due_probe_pools 夹具换名册池（ALL_POOLS=三级名册）。
 v3.22（#300 元复盘第十窗批次 2026-09-01，窗口 18:51:29→21:5x 实证驱动；v3.21 已被
   #284 远端占用（t284-work REWORK-3），按合序顺延 v3.22）：
  I-1 自检 harness 级账本沙箱——self_test() 入口枚举全部指向生产 _dispatch 的
    Path 全局（含 quota_state.PATH）整体重定向临时目录、退出恢复；根因=事故实证：
    t295(v3.19) I-3 桩漏沙箱 RUNS，生产 runs.json 18:51:54/19:32:05 两次被覆写为
    {"951":…}（89 条→10 条，recoveries/reviewSince/记忆链批量丢失）——harness 级
    兜底不再依赖每个新测试自觉沙箱化（对后续合入的带漏测试同样生效）；
  I-2 save_runs_atomic 写前滚动 .bak——runs.json.bak 常驻上一版，wipe/误写类事故
    恢复点从「小时级快照」前移到「上一次写盘」；
  I-3 POOL-UNSTABLE 长鸣降频——端点异常持续超 UNSTABLE_QUIET_AFTER_MIN(6h) 后每
    UNSTABLE_QUIET_EVERY_MIN(3h) 重播一次（行内落「已长鸣 X.Xh」真实时长，静默窗
    整行缺席；恢复后行自然消失）——窗口实测 opencodego 404 持续 >19h、🟠 行占段级
    15/21 轮、首键 42.9%，长鸣稀释红色信道；
  I-4 「第 N 次退避续期」计数有状态化——consec_fail/consec_429（quota_state 落盘，
    record_probe 探测时已递增）替换 history 滑窗 streak 主路径（无计数 verdict 回退
    旧 streak）；窗口实测旧口径 13→12→12→11→首见 递减失真（[-50:] 滑窗被 gate 轮
    稀释+退避静默轮断链，模拟逐轮复现）。

 v3.21（#284 峰时避让窗口前移批次 2026-09-01，协调人令「周一到周五两点开始进入
   高峰，一点半就不要派活了，而不是等到两点」驱动；REWORK-3 变基 origin/main
   2de5efa——v3.19 已被 #295 占用、v3.20 已被 #289 合入占用，按 main 最新顺延
   v3.21（调度席令：与 #289 已统一的编号对齐））：
  峰时窗口 14:00-18:00 → 13:30-18:00（UTC+8，工作日 3x 额度）——PEAK_HOURS 改
    （时,分）二元组、is_peak 改分钟粒度比较（now 参数可注入供自检），PEAK-HOURS
    行文案同步「13:30-18:00」；SPAWN-READY 抑制口径不变（is_peak 为真不广告）。
    14:00 前的缓冲带防刚派的单撞进高峰。SKILL.md 调度循环峰时段文案同步；cron
    prompt 由调度席先行同步（协议 v1.3⑦ 对应修订=changelog v1.14）；hud.py
    _peak_now 同一窗口常量同步（HUD 峰时状态行与 gate 判定不脱钩）。

 v3.20（#289 巡检节拍器切换·硬化批 REWORK-1 2026-09-01，多席审查 8 设防落地；
   REWORK-1 变基 origin/main 4e59dde——v3.18 已被 #274 合入占用、v3.19 已被 #295
   远端占用，按合序顺延 v3.20；巡检节拍已从 cron 切至 schtasks mb-patrol-gate
   （vbs 隐藏窗跑 cmd 包装=gate+recover，错峰 :07/:27/:47，日志
   _dispatch/gate-heartbeat.log））：
  REWORK-1a 哨兵 hung 宽限（T3 发现①）——gate 实测轮长 4'43"，mb-patrol-sentinel
    :47 刻度撞轮头（末轮标记后版本行未落）恒判 hung 写红 → 每小时红 30min 假警
    侵蚀信道；改法（T3 处方 a）：hung 需 age_min>SENTINEL_HUNG_GRACE_MIN（15=
    轮时长+5min 余量）才写红，宽限窗内=进行中静默；stale>60min 判据不变；
    huddata alert 口径本就只认 stale∨红文件无需随改；工单卡「>1h 写红」旧口径
    作废，以本实现为准（发现②回执对齐）；
  ①文件互斥锁——gate/housekeep/recover 全程持 _dispatch/patrol.lock（msvcrt 非阻塞
    独占，OS 进程退出自动释放），双轨并发（schtasks 轨×调度席手动轨）后到者打印
    GATE-SKIP 退出，堵 runs.json stale-save→double-spawn（红队#2）；
  ②gate 网络兜底——board_state 异常不再抛栈零痕：GATE-UNREACHABLE 行+逐轮追加
    gate-pending.txt，恢复后首个成功轮消化并出 GATE-PENDING 已消化行（红队#3）；
  ③巡检台——ACTIONS 自动贴 Gitea 巡检台 issue（调度席建单后配 patrol-desk.json）：
    行类型短键去重（QUOTA-PROBE 短键先例）+类型级 2h 限频+🔴 升级强制放行；启动
    校验 issue open 否则本地红文件 patrol-desk-red.txt；日更单评论原地编辑防膨胀
    （系统席#5/红队#4）；⑦ALL-DONE-SLEEP 免贴（休眠指令属调度对话不进台，系统席#10）；
  ④心跳内容判活+本地哨兵——heartbeat_status 解析 gate-heartbeat.log：新鲜判据=末轮
    轮次标记后有 patrol vX.Y 版本行签名（完整轮才落，mtime 休眠/补写会失真故不用）；
    新增第二计划任务 mb-patrol-sentinel（`patrol.py sentinel`，每 30min 错峰 :17/:47）
    查心跳停更（hung 超宽限 ∨ stale>60min）→ 红文件 patrol-sentinel-red.txt+HUD
    顶红条（异构互查零 Gitea）；gate 反查哨兵停摆 >2h → SENTINEL-STALE 行（红队#3/#5）；
  ⑤housekeep 截断 gate-heartbeat.log 保留尾部 512KB（红队#8）；
  ⑥配套 SKILL.md 三处（3.5 schtasks 形态+SLEEP 处置 schtasks /DISABLE+SLEEP_LINE
    文案去「重建 cron」）与 spawn.py 峰时停派守卫（⑧13:30 对齐 #284）。

 v3.18（#274 PLAN-DRAIN 排队盲区定界批次 2026-09-01，首战实测 #262-264 在场仍报
   空转驱动；REWORK-1 变基 origin/main 836f48a，v3.17 已被 #269 占用顺延）：
  定界结论——非采集缺陷：board_state 落 pool 字段自 v3.14（#261）即在、
    PLAN_DRAIN_BUSY_STATES 含 S-排队 自首版即在；timeline API 实证 #262-264 三单
    从未挂 G- 标签（S- 标签外零 G- 事件），忙判定按契约把无标签单视同工具池
    （SKILL.md 席位池口径同源）——首战误报=打标缺失的正确显形。本次零运行时语义
    改动（红线：不动 PLAN-DRAIN 其余语义；bump 仅为批次可观测）：自检补 gate 级
    「在/不在」成对断言（排队产品单挂 G- 标签 → gate 零 PLAN-DRAIN；同形态缺标签
    单照报=首战根因锁定）+验收② 桩实测；配套 SKILL.md 开单纪律一行（开产品池单
    必须当场挂 G- 标签）。

 v3.17（#269 PLAN-STALE 计划快照停更检测 2026-09-01，协调人反馈「HUD 计划内容感觉
   不对」——plan_status 停更 19h 失真实锤驱动；REWORK-1 变基 origin/main ae2d8c0，
   v3.15/v3.16 已被 #265/#267 占用顺延）：
  gate 读 plan_status.json 的 updated 字段，落后最近一次里程碑级 S-已合 时间戳
    >PLAN_STALE_HOURS（2h）→ 动作行「PLAN-STALE：计划快照停更 Xh（最近里程碑合并
    #N <里程碑号> @t）——调度席刷 plan_status」。里程碑单判据=卡面（标题+正文头部）
    带里程碑号（A-M4/B-M2.5 形态，章程 TRACK-*.md 里程碑表 ID 同款；lookbehind 防
    EMS-M1 类误命中）。宁漏报不误报：快照缺失/损坏/updated 不可解析、板上无里程碑级
    合并（closed+S-已合+卡面带号三条件齐）→ 全部静默；closed_at 随 board_state 列表
    API 白拿零额外请求。检测故障只上报不阻断 gate（既有守卫同口径）。配套 api.py
    accept 收口提示式半刷（里程碑单收口时打印候选条目 id，调度席确认后手写——全自动
    写需防误刷，#269 首版提示式）+SKILL.md 调度循环节 PLAN-STALE 处置行。

 v3.16（#267 决策队列+巡检休眠批次 2026-09-01，协调人两项反馈「决策可见性+巡检休眠」
   与裁定「我只决策需求和结果」驱动；REWORK-1 变基 origin/main 52a9ed9，v3.15 已被
   #265 占用顺延）：
  A DECISION-PENDING 决策队列——标题前缀【待协调人决策】的 open 单（决策载体规约：
    S-排队+G-gov+T0）→ gate 置顶行「DECISION-PENDING: N 项待协调人需求/结果决策
    （#单 标题摘要…）——通知协调人并等待；运营操作（合并/排期/流程/工具取舍）调度席
    自决禁升级（R11 v1.13）」。语义收窄（协调人裁定「我只决策需求和结果」）：只收
    需求级/结果级裁决（方向取舍/验收判定/资源边界/风险授权），误升级运营项=调度席
    违例。同单 2h 限频防刷屏（#227 W-F 同机制：首报落痕 patrol-decision.json
    {单号: 时刻}，窗内静默超时重报；账本损坏/缺失 fail-open 重报宁重复不漏报）。
    决策单同时不进 SPAWN-READY 广告（等裁决的单派工=预替协调人裁决）。
  B ALL-DONE-SLEEP 巡检休眠——真·全完成=看板全清（无 open 单，空板同成立）+
    PLAN-DRAIN 未触发（章程已无待办可开；检测故障按已触发口径不休眠）+无
    DECISION-PENDING+无 META due 四条全立 → 输出「ALL-DONE-SLEEP：计划与工单全清
    ——建议巡检休眠（恢复=协调人下条消息或 SKILL 激活重建 cron）」；调度席见行停
    自动巡检 cron（SKILL.md 调度循环节处置：CronDelete 留痕+通知协调人一次），恢复=
    协调人下条消息或 SKILL 激活（步骤 3.5 重建 cron）闭环。HUD「待决」区同步落
    huddata/hud（决策前缀单置顶独立分组，🔔 琥珀+计数）。

 v3.15（#265 元复盘改进批次 2026-09-01，窗口实测 v3.13 部署后 🟠 行整行消失/
   43min 巡检断档 history 零痕驱动；变基 origin/main 9fabc98，v3.14 已被 #261 占用顺延）：
  W-A2 gate 🟠 行组合序回归修复——#256 W-A 把 v3.12 的
    `q_normal = [a + _quota_repeat_suffix(a, ...)]` 改写为
    `[_quota_repeat_suffix(_pool_unstable_echo(a), ...)]` 时丢掉 `a +` 前缀：
    _quota_repeat_suffix 返回值只有「（同上轮…）」后缀或 ""（不含原行），压缩行
    内嵌「已连续 N 轮」逐轮递增→逐字恒不命中→恒返 ""→🟠 行部署后每轮整行丢弃
    （2026-09-01 08:29:05/08:29:30 两轮 gate 配额段真空、summary 留 `; ;` 空段
    实证；池全程 unstable 有账本为证）。v3.12 同写法不炸只因全行内嵌 probe@时刻
    逐轮刷新、逐字永不命中、行原样透传——W-A 压缩激活了潜伏组合缺陷。修法：组合
    序固化为 _gate_quota_normal 一等函数（先 W-A 压缩、再拼「行+逐字后缀」），
    行恒在场：首见全文、复读压缩形、断档归零复全文。
  W-C 巡检断档 [GAP] 落痕——_log_history 与上一条 history 间隔 ≥GAP_STALL_MIN
    （40min=2×20min 节拍）时 summary 头部落「[GAP] 巡检断档 Nmin（上一轮 ts）」：
    2026-09-01 窗口 07:47:45→08:29:05 断档 41.3min history 零痕（gate/housekeep
    双双缺勤），期间 #265 原始会话死亡 ~40min 无人接管、#262-264 排队等席 0.8h、
    叫审延迟拉到 28.3min——停摆只能靠复盘法证反推。断档段使 no-action 轮也计入
    动作轮事件口径（_is_action_rec）——断档即事件，设计内；空史/坏 ts 不标注
    （fail-open）；now 参数可注入供自检。

 v3.14（#261 产品池空转根治批次 2026-09-01，协调人令「空转一晚上是巨大浪费，要解决」驱动）：
  PLAN-DRAIN 产品池空转检测——看板无在跑且无排队的产品池单（G-sp3d/G-trackb，busy 口径
    含 S-审查：产品池含 T3 审查席，审查在途≠空转；S-阻塞/S-废单/未标不算 busy——唯一
    产品单全阻塞恰是「开前置链头」的空转形态）+ 章程里程碑表（docs/charter/TRACK-*.md
    的 |ID|内容|关卡|状态| 表）存在待办 → ACTIONS 置顶动作行「PLAN-DRAIN：产品池空转
    （已连续 N 轮）——按总计划 §3/章程下一待办里程碑开单派发（依赖未就绪则开其前置链头）」；
    连续空转轮数记独立小账本 patrol-plan-drain.txt（每 gate 轮 ±1，busy/无待办即归零落痕），
    ≥3 轮升级 🔴 红色置顶。board_state 顺带落 pool 字段（零额外请求，同 huddata.PROD_LABELS
    口径；patrol 不引 huddata——独立实现同口径先例=set_state_label 对 spawn 的复制）。
    配套 SKILL.md 调度循环节：gate 报 PLAN-DRAIN = 调度席立即按章程开单，禁止以
    「等协调人」为由空转。

 v3.13（#256 元复盘改进批次 2026-09-01，窗口实测供应商池异常探测回声刷屏/
   REWORK 重交付全静默驱动）：
  W-A 池异常回声复读压缩——opencodego 端点异常持续期（2026-09-01 窗口 02:08 起
    probe http_404/unreachable 交替 2.7h+），18/19 个动作轮携同态回声（gate
    🟠 POOL-UNSTABLE ×9 + housekeep QUOTA-PROBE 仍异常 ×9，轮间仅内嵌 @时刻/
    verdict 刷新）：既有 _quota_repeat_suffix 逐字口径对 unstable 行死letter（时刻
    每轮变→永不命中，9/9 实测零压缩）。改归一化键匹配（🟠 行=「🟠 POOL-UNSTABLE:
    <池名>」gate 同源连扫；探测行=「QUOTA-PROBE <池id>」housekeep 同源连计，
    verdict 在 http_404/unreachable 间翻转仍算同态、恢复 ok 恒全文）——首见全文，
    复读丢静态标签括注+固定建议尾、保新鲜 probe 判定@时刻、落「已连续 N 轮/第 N
    次退避续期」连计（_hold_echo/_quota_repeat_suffix 同机制第三次推广；键取全文/
    压缩行均含的短形态，防自压缩断档——W-B 开发期缺陷同款预防）。
  W-B REWORK 重交付回诊——spawn 向 S-审查 单派 REWORK 会话时 R2 只前进守卫
    （spawn._set_state_label）持有打标且无任何落痕 → 重交付贴回执后 patrol 全静默
    （REVIEW-DUE 扫描域只有 S-执行中/S-排队；DEAD-CHECK 叫审又被 #243 W-B 0.5h
    静默窗+#215 D2 基准前移压住——#242 实证：REWORK 回执 02:51 贴出，03:05/03:26
    两轮 gate 零动作，03:08 靠调度席手工直跑预检接管）。修法：spawn 持有态落
    runs[n]["labelHeld"]="S-审查" 注记，detect_review_due 对持有注记的单把 S-审查
    纳入扫描域（重交付+pid 死+最新评论命中回执 → 重新叫审，gate 触发即清注记保
    一次性）；无注记的 S-审查 仍不触发（只前进不变，防已流转单每轮重报）。

v3.12（#247 元复盘改进批次 2026-09-01，窗口实测部署滞后盲区/HOLD 复读刷屏/
  评论级 HOLD 机器盲驱动）：
  W-A history 落痕版本号——_log_history 增加 "v" 字段：v3.11 W-B 00:46 合入后
    00:45/01:05/01:25 三轮 gate 仍按 v3.10 行为复读叫审（#240 活跃期 3 连叫），
    01:45 轮才首次生效——merge→生效 ~60min 部署滞后只能靠 echo 文本形态反推
    （2026-09-01 窗口实测）；history 带版本后未来复盘可直读每轮行为版本，
    滞后从推断变测量（gate stdout 版本行 #217 已有，history 侧此前全盲）；
  W-B HOLD 建议行复读压缩——同单同标签逐字重复的 200+ 字符主动解阻塞建议块
    每 gate 轮全文复读（2026-09-01 窗口 #239 S-阻塞 ×4 轮实证，首轮后零增量
    信息）；#208 W5 同机制推广：首现全文，逐字复读压缩为「×N 复读」一行指针
    （标签变/文案变自动恢复全文，历史扫描零新状态）；
  W-C SPAWN-READY 尊重调度席评论级 HOLD——前置过滤（#227 W-E）只认卡面「前置 #M」
    号，依赖写成里程碑号（#241「前置 B-M3/A-M」）或只存在于调度席 HOLD 评论
    （#241 23:48 裁决）时机器盲：01:25 轮仍广告「排队（241）——立即 spawn 补席」
    与自家 HOLD 裁决互相矛盾（2026-09-01 窗口实测）；最新评论 HOLD（调度席
    开头 → 不广告，改出 SPAWN-HELD 可解释静默（HOLD 解除/换标签自动回队）。

v3.11（#243 元复盘改进批次 2026-08-31，窗口实测 W-A review 席陈态对账盲区/
  W-B 活跃期重复叫审驱动）：
  W-A RECONCILE 覆盖 -review 条目——board 只收 issue 号，`<n>-review` key 查不到
    board 恒跳过：211-review 起 13 条 running 陈态（主单早已 S-已合关单、席 pid 死）
    8 轮 housekeep「无需修正」全部漏过（2026-08-31 窗口实测）；补 review 分支——
    issue closed+终态标签+席 pid 死 → 席随主单终态（幂等；issue open 审查中不动）；
  W-B 「已交付待审」活跃期静默——reviewSince 已是审查停滞度口径（#215 W-B），但
    停滞 <0.5h（T3 报告/处置刚贴、调度席推进中）仍每 gate 轮重复喊
    「api.py comments N 2 审查」：22:45 轮 #226/#227 报告贴出后 8/15min 仍叫审、
    #228 23:31/23:45 两轮同形态；活跃期不叫审（首见必报、≥0.5h 停滞照报）；
  W-D 已交付判定改新→旧倒查 _find_receipt_comment——最新评论是审查动静（T3 报告/
    巡检预检）时前翻找回执，普通评论截停；#231 22:26 轮实证 T3 报告（22:20）掩蔽
    回执（22:07）→「进程死/未交——recover --execute」误报（#211 两轮同族第三例；
    v3.10 W-D 豁免收窄不解决掩蔽），recover 回执守卫同口径——守卫被掩蔽则盲从即
    #130 类误续跑。

v3.10（#227 元复盘改进批次 2026-08-31，窗口实测 W-D REWORK 回执误豁免/W-E 前置盲广告/
  W-F 红行三连驱动）：
  W-D is_receipt T3 报告豁免收窄为标题行级——#211 19:14:01 REWORK 回执正文引「对审：
    T3 预审报告」被前 200 字整段豁免 → 两轮「进程死/未交——recover --execute」未遂
    误续跑（已交付待审形态）；只锚首行后回执命中、报告豁免不失效；
  W-E SPAWN-READY 前置依赖过滤——board_state 白拿 body 头 400 字，标题/卡头「前置 #M」
    且 M open 即不广告，gate 改出 SPAWN-DEFERRED 可解释静默（#216/#217/#221 三张 HOLD
    裁决工机器化，前置合入自动回队）；
  W-F REVIEW-MANDATORY 同单 2h 限频——首报落 runs rmAnnouncedAt，窗内静默超时重报
    （#215 窗口 49min 三连红行=警报疲劳），REVIEW-SEAT-DEAD 不限频；#596 M-1 起
    runs 无条目单（续跑席/代开）基准落侧账本 RM_SIDECAR 同限频。

v3.9（#217 巡检迁移+版本可观测批次 2026-08-31，协调人「更新了你也写上版本和时间，
  让我知道这个巡检是有自动优化过的」驱动）：
  版本戳集中文件头 __version__/__version_note__（版本号+日期+工单号三要素，元复盘
    改进批次合入必 bump——规约入 SKILL.md），gate/digest 末行输出
    `patrol vX.Y · 日期 · #工单` 版本行；首行 ACTIONS(n):/NO-ACTION 分流协议不变
    （cron 调度席按首行分流，版本行只走末行）。
  E4 自检断言对齐 #220 不限次口径（恒放行+按单观测计数）——旧「第 5 单拒」断言自
    e7a5fd0 合入起红（T3 实测呈报），门禁静默失守第二例（第一例见 v3.7 W8）。
  #215 T3 移交收编：D2 回执回退分支 _refresh_review_cycle 返回值并入 cycle_moved
    （S-审查 态内返工重交付的基准前移此前不持久化，runs.json 留旧值致下轮 gate 重演
    同幕）；D1 报告断言计数勘误 107→106（docs/dispatch/20260831-meta-review.md）。

v3.8（#215 元复盘改进批次 2026-08-31，窗口实测 W-B 审查轮内基准失真驱动）：
  W-B 审查轮内基准前移 _refresh_review_cycle——W3 只在 REVIEW-DUE 流转时落基准，
    但返工/多轮审查发生在 S-审查 态内（状态机只前进不再流转），基准永远停在首轮：
    #207 窗口实测连续 5 轮 echo「已等 16.1h→17.0h」而最近审查动静（T3 三轮报告）
    距 echo 仅 0.1-0.6h，虚报 25 倍+，「审查积压」与「审查活跃推进」不可分辨。
    口径改为「审查停滞度」：工单有任何新评论基准即前移，无新评论时钟照走。
  （precheck 直跑落痕 W-A 在 precheck.py 侧落地：13:42/18:24 两轮幽灵预检
    ——评论已贴而 history/runs/标签三处零痕迹——直跑即写 cmd=precheck 行。）

v3.7（#208 元复盘改进批次 2026-08-30，窗口实测 W3 reviewSince 基准双失真/W4 housekeep
  对元复盘全盲/W5 配额行 22/22 轮逐字重复/W8 E4 按单计口径修正后断言未同步驱动）：
  W3 REVIEW-DUE 流转即落 reviewSince 基准（每交付周期重置）——基准原落在首个
    DEAD-CHECK echo（#207 回执 16:50/流转 17:06/首 echo 20:03 → 真实 4.1h 低报 0.9h），
    且跨交付周期不重置（#195 残留基准 → 真实 0.6h 虚报 5.0h）；
  W4 housekeep 动作落痕 history（cmd=housekeep 一行汇总）——窗口 7 份快照=7 次
    housekeep 全有执行（含 QUOTA-PROBE 恢复探测）而 history 0 行，元复盘非 gate 轮全盲；
  W5 配额行连计压缩——与上轮逐字相同的 QUOTA-DEPLETED 行附「（同上轮，已连续 N 轮）」，
    首现零噪音断档归零，台账重复长行不再刷屏；
  W8 E4 日配额自检断言对齐按单计新口径（ef7b0d4 改语义漏改断言 → self-test 自
    20:xx 起红无人察觉——门禁静默失守即本批次的反面教材）。

v3.6（#193 _dispatch 清空事故加固 2026-08-30）：
  H housekeep 账本快照：runs/patrol-history/quota-state/plan_status/meta-last 每小时
    复制进 _dispatch/snapshots/<YYYYMMDD_HHMMSS>/，滚动保留 48 份；间隔不足 1h 零噪音
    跳过；仅复制绝不动原账本；单账本缺席不失败。2026-08-30 07:55 _dispatch 整目录被
    工人自检 rmtree 地雷清空（runs 71 条会话账+数月巡检史不可逆丢失）——取证、时间线
    与恢复演练见 docs/dispatch/20260830-incident-dispatch-wipe.md。

v3.5（#184 额度真实态 2026-08-29，协调人严批「额度判断不准」驱动）：
  A gate QUOTA-DEPLETED：读 quota-state.json 账本——任一 GLM 池 depleted → ACTIONS；
    全池耗尽 → 🔴 行置顶（先于 REVIEW-DUE：派单通道瘫痪时根因第一眼可见），
    DeepSeek 备胎同时耗尽附升级提示；账本故障只报异常行不阻断巡检。
  B housekeep 半窗恢复探测：对到期（recover_probe_due≤now）depleted 池跑
    quota-probe 同径轻量 GET（不耗模型额度），探测通过即恢复 ok；注入点
    （probe_fn/state/now）供自检，零到期零噪音。
v3.5（#187 元复盘改进批次 2026-08-30，窗口实测 #183 漏检链/待审 5.8h 无老化/recover 不留痕驱动）：
  A SPAWN-READY 排队过滤收口：closed 单仍在排队广告（#183 关单 1h 后 00:38 被广告补席）
    + S-排队 挂 runs running 记录被广告（=double-spawn 邀请）→ 排队单须 open 且无
    running 记录；C REVIEW-DUE 标签放宽到 S-排队（#183 spawn 标签失败滞留排队、
    交付后漏检，靠 DEAD-CHECK 兜底才没漏——直接命中流转而非兜底）；D history
    summary 截断 200→2000（窗口 3/8 动作轮被拦腰截断，SPAWN-READY 尾部证据丢失）；
    E recover 落痕 recoveredAt 时间戳（#118/#125/#130 误续跑指控无法事后审计）；
    F 已交付待审 echo 附「已等 X.Xh」（#179/#184 待审 5.8-6.0h 无量化，对称 #174 E）。

v3.4（#174 元复盘改进批次 2026-08-29，窗口实测 #152 排队 3.6h/9 轮广告无年龄信息驱动）：
  E SPAWN-READY 广告行附最久排队等待时长（board_state 增记 created_at）——排队饥饿
    从「可感知」到「可量化」，调度席可据此显式裁决优先级（#152 在 12:41-16:01 连续
    9 轮被广告却无任何老化信息，事后只能靠人肉对时间戳）。

v3.3（#153 元复盘改进批次 2026-08-29，窗口实测 12 次「未交」误报/2 单漏关驱动）：
  A is_receipt 再放宽：标题行 T<N> 形态（「## T150 交付回执」#150 实测漏检）——仅标题行
    放行，散文分支名 t<N>- 不可触；B recover 回执守卫：最新评论已是交付回执的 env 通道
    单（无 turnStatus）不续跑转审查，gate DEAD-CHECK 未交分支同口径回退，移除 v2 遗留
    每轮死查询（comments_meta 结果未用）；C runs 终态对账补反向：issue open+终态标签+
    pid 死 → 补关 issue（#117/#118 漏点收口实测形态，幂等，失败下轮重试）。

v3（#130 复核自动化 2026-08-29）：
  A REVIEW-DUE：gate 扫 open 单最新评论，命中交付回执且 runs pid 死
    （含 #128 CreationDate 守卫）→ 自动流转 S-审查（只前进）+ ACTIONS 置顶输出，
    并跑 precheck.py 机械预检贴评论；

v3.1（#142 回执判定放宽 2026-08-29）：#118/#135 交付回执标题「## 工单 #N 交付回执」
  「## #N 交付回执（三件套）」未触发 REVIEW-DUE（靠 gate「进程死/未交」兜底才没漏检），
  原因是精确标题匹配过窄。放宽为：最新评论前 200 字符命中交付关键词+本单号语境+pid 死；
  保守排除（宁可漏判有兜底，不可误判）：单号绑定本单、回执-only 须为标题行形态。
  「进程死/未交」分类与 recover 路径不变。
  C housekeep runs 终态对账：issue closed 且 S-已合/S-废单 且 pid 死 →
    status 置 merged/aborted（幂等，一行一条日志）。

v3.2（#147 元复盘触发器升级 2026-08-29）：
  A META-REVIEW 双触发：纯轮次差 ≥24 是差代理变量（NO-ACTION 轮与重动作轮等价
    对待），夜间停滞/排队时轮次不涨会无限推迟复盘 → 改「事件∨时间」任一满足即
    DUE：①自上次复盘动作轮（summary != "no-action"）≥12；②距上次复盘 ≥12h。
    meta-last 从「行号」升级为「时间戳+事件计数」JSON（{"ts","events"}），兼容读
    旧格式纯数字（取该行 ts+前 N 行动作数作参考点）。DUE 输出改为提示开 T1
    元复盘工单（meta_review_template.md）——patrol 只检测，复盘本体由工人席按
    铁律②/R14 完成，主对话不再自己分析。

v1 缺陷与修复对照：
  P1/B1/B2 时区错配+不辨交付态 → fromisoformat 统一 UTC；recover 跳过 turnStatus==done
    与 S-阻塞/S-审查/S-废单 标签单（#13"故意停单"类不再误续跑）；
  P2/B5  recover 回写覆盖 spawn 新 pid / 失败仍计数 → 查 returncode + 重读合并 + 原子写；
  P4     board 无分页 → 分页拉全（issue>50 静默漏检修复）；
  P5     comments 无 limit/错误混淆 → limit=50；错误显式 ERR 不再冒充零评论；
  P6/B3  pid_alive 异常即判死 → 三态（True/False/None=未知），未知不触发动作；
  F2     zombie 无年龄过滤×PID 复用误杀 → 仅 status==running 且 startedAt<24h 且给
    "核对进程名后再杀"提示（不自动 taskkill）；
  C1/C2  sessionId 捕获缺口 → gate 每轮自动回填（app-server 取 created/resumed 行，
    env 取 final JSON），修复 11 张历史单的返工记忆链；
  F4     housekeep 清零冷静期 → 0.25h；分支删除用严格 t\\d+- 正则；gc 超时捕获。

用法：
  python patrol.py gate | digest | meta-stats [--since "YYYY-MM-DD HH:MM:SS"] \
                | housekeep | recover [--execute]
  python patrol.py --self-test          # #130 D-1 离线自检（不触网不动真实 issue）
"""
import atexit
import base64
import functools
import hashlib
import json
import msvcrt  # #289①：Windows 文件区域锁（巡检互斥锁；本项目 Windows-only）
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import dispatch_mode  # #446：派单模式配置单源（gate [MODE] 横幅；零依赖模块）
import quota_state  # #184：额度真实态账本（gate 报警 + housekeep 半窗恢复探测）
import spawn  # #720：分支→工作树目录短键单源（worktree_dirname；codex/ 前缀卡读侧消歧）

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

# #217：版本戳集中声明（元复盘改进批次合入 patrol.py 必 bump——版本号+日期+工单号
# 三要素，规约见 SKILL.md「patrol 版本规约」；先例：文件头 v3.5~v3.9 段落）
__version__ = "3.62"
__version_note__ = "2026-09-13 #718"


def version_line() -> str:
    """#217：可观测版本行（如 `patrol v3.9 · 2026-08-31 · #217`）——gate/digest 输出
    末行；首行 ACTIONS(n):/NO-ACTION 分流协议不让位（cron 调度席按首行分流）。"""
    date, _, issue = __version_note__.partition(" ")
    return f"patrol v{__version__} · {date} · {issue}"


API = "http://192.168.3.2:8418/api/v1"
REPO = "tianshuai/s3d-e3d-modelbridge"
# #376 M-2：SPAWN-GATED 决策债升级阈值（h）——挂卡超过该时长，压缩行追加裁决
# 升级语（引擎不代裁，只把「该裁决了」置顶；#303 实测 16h/89 轮仍无尽复读）
SPAWN_GATED_ESCALATE_H = 24.0
# #379 M-1：SPAWN-READY 排队积压升级阈值（h）——最久排队等待超过该值，广告行
# 追加补席催办升级语（引擎不代派；第二十窗实测 5 轮广告 #375 已等 1.7h→3.0h
# 零补席行动，普通广告在夜间调度席被审查+返工占满时无提醒级差）
SPAWN_QUEUE_BACKLOG_H = 2.0
MAIN_REPO = Path(r"C:\Github\s3d-e3d-modelbridge")
RUNS = Path(r"C:\Github\mb-workers\_dispatch\runs.json")
CONTINUE_FILE = Path(r"C:\Github\mb-workers\_dispatch\_recover_continue.md")
WORKERS_ROOT = RUNS.parent.parent  # C:\Github\mb-workers（工作树根；D2 代笔查 git status 用）
# #195 D1/D4：工人级 SESSION-HANDOFF 机制——D2 recover 机器代笔 / D4 gate 每日首轮聚合
HANDOFF_MARK = "### SESSION-HANDOFF"
# #405 M-3：机器代笔行首（recover 自产留痕，区别于工人自觉写的 SESSION-HANDOFF）——
# _receipt_scan 审查动静跳过族与 _machine_handoff_dupe 同此单源，防两处文案漂移。
MACHINE_HANDOFF_MARK = HANDOFF_MARK + "（机器代笔）"
HANDOFF_LAST = RUNS.parent / "patrol-handoff-last.txt"
HISTORY = Path(r"C:\Github\mb-workers\_dispatch\patrol-history.jsonl")
META_LAST = Path(r"C:\Github\mb-workers\_dispatch\patrol-meta-last.txt")
# #338：密扫误报豁免表（调度席手写唯一写入口）——本文件只读它做 gate 每轮审计
# 落痕（防滥用保证③），豁免主判定在 precheck.load_waivers（读侧 fail-closed）
FP_WAIVERS = Path(r"C:\Github\mb-workers\_dispatch\fp-waivers.json")
# #193 B1：账本快照——2026-08-30 07:55 _dispatch 整目录被清空事故（取证与防再发见
# docs/dispatch/20260830-incident-dispatch-wipe.md）驱动：runs 71 条会话账与数月巡检史
# 不可逆丢失。housekeep 顺带每小时把关键账本复制进 snapshots/<YYYYMMDD_HHMMSS>/，
# 保留 48 份滚动；仅复制、绝不动原账本。
SNAPSHOTS = Path(r"C:\Github\mb-workers\_dispatch\snapshots")
SNAPSHOT_FILES = ("runs.json", "patrol-history.jsonl", "quota-state.json",
                  "plan_status.json", "patrol-meta-last.txt", "patrol-decision.json",
                  "patrol-desk-ledger.json")
                   # 末项 #267：决策限频小账本入快照（缺席自动跳过，尽力而为口径不变）
                   # #289：巡检台限频账本入快照（红文件/心跳日志为可再生态不入——512KB×48 份过重）
SNAPSHOT_KEEP = 48               # 滚动保留份数（48h @ 每小时 1 份）
SNAPSHOT_MIN_INTERVAL = 3600.0   # 秒；距上份快照不足此间隔零噪音跳过
_SNAPSHOT_DIR_RE = re.compile(r"^\d{8}_\d{6}$")
# #147 A：元复盘触发器双条件（任一满足即 DUE）——替代 v3.1 纯轮次差 ≥24。
#   轮次是差代理变量（24 个 NO-ACTION 轮与 24 个重动作轮等价对待），且夜间停滞/
#   排队时轮次不涨会把复盘无限推迟，故改「事件数∨时间」。
META_EVENT_EVERY = 12  # 事件触发：自上次复盘以来 gate 输出过动作的轮次 ≥12
META_TIME_HOURS = 12   # 时间触发：距上次复盘 ≥12h
# t281 F1：去重闸——已有元复盘单在办时静默；超此时长仍 open 视为烂尾，恢复触发可重启
META_OPEN_STALL_H = 24.0
# #284：峰时窗口（时, 分）二元组——协调人 2026-09-01 令「一点半就不要派活了」：
# 峰时=周一至五 13:30-18:00 UTC+8（3x 额度；原 14:00-18:00 前移 30 分钟，
# 14:00 前的缓冲带防刚派的单撞进高峰）。hud.py _peak_now 为同一常量的复制，
# 改窗必须两处同步。
PEAK_HOURS = ((13, 30), (18, 0))


def is_peak(now: datetime | None = None) -> bool:
    """峰时=工作日 13:30-18:00 北京时（模型调用 3 倍额度）。

    now 参数可注入（aware/naive datetime 均可，naive 按北京时理解）供 self-test
    边界断言；生产路径 now=None 走实时时钟。"""
    from datetime import datetime, timedelta, timezone
    cst = timezone(timedelta(hours=8))
    if now is None:
        now = datetime.now(cst)
    cur = now.hour * 60 + now.minute
    start = PEAK_HOURS[0][0] * 60 + PEAK_HOURS[0][1]
    end = PEAK_HOURS[1][0] * 60 + PEAK_HOURS[1][1]
    return now.weekday() < 5 and start <= cur < end


def patrol_lock_acquire() -> "int | None":
    """#289①：非阻塞独占文件锁——msvcrt 区域锁 1 字节（LK_NBLCK），同进程新 fd 与
    异进程一律冲突（实测 errno 13），持锁 fd 关闭/进程退出自动释放（无死锁残留）。
    返回 fd（调用方退出时 patrol_lock_release）；None=他席持锁（调用方打印跳过行）。
    锁文件常驻不删（删文件会解锁他人句柄 region，Windows 语义）。"""
    try:
        PATROL_LOCK.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(PATROL_LOCK, os.O_CREAT | os.O_RDWR)
    except OSError:
        return None  # 锁文件不可建（目录权限）——按拿不到锁处理，宁跳过不并发
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    except OSError:
        os.close(fd)
        return None
    return fd


def patrol_lock_release(fd: int) -> None:
    """#289①：解锁并关 fd（解锁失败也必须关 fd——关闭即释放本进程全部该文件锁）。"""
    try:
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
    os.close(fd)

NO_ACTION = "NO-ACTION"
HOLD_LABELS = ("S-阻塞", "S-审查", "S-废单")  # 这些状态的单绝不自动续跑
# #130 A → #142 放宽：交付回执判定不再依赖精确标题。实测自然变体（真实评论）：
#   「## 工单 #118 交付回执（REWORK 复核后重交付）」「## #135 交付回执（三件套）」
#   「**工单 #119 交付回执（R-RE-A6 · OCX SAT）**」「# R-RE-A3 工单92 执行回执（三件套）」。
# 保守优先（宁可漏判——gate「进程死/未交」DEAD-CHECK 兜底不变；不可误判普通评论）：
#   ① 单号绑定本单：他单回执/无单号散文不误触（沿 #130 跨单守卫自检）；
#   ② 窗口仅「回执」无「交付」字样时须为标题行形态——排除协调人散文提及回执
#      （如 #130 复核评论「…按回执口径验证过」）。
# #605 M-1：交付关键词否定语守卫——「未/不/没/无/非」紧邻「交付」的否定语境不算
#   交付关键词（#578 实证 2026-09-11 11:24：调度席暂停评论「前序产物未交付」含
#   本单号即被判真 → REVIEW-DUE 误流转 S-审查+误贴预检，DEAD-CHECK「已交付待审」
#   空转 6 轮含 2 次 DISPATCH-STALL 升级；宁漏勿误原则下否定语境视为非交付）。
#   窗内另有干净「交付」（如回执标题行）仍照常判真，单处否定不连坐。
DELIVERY_KW_RE = re.compile(r"(?<![未不没无非])交付")
RECEIPT_HEADING_RE = re.compile(r"^#{1,6}\s.*回执")
# #195 A1：T3 预审席报告头——是审查产出不是交付回执，绝不触发 REVIEW-DUE/交付判定
# （报告正文会引用「工单 #N …交付回执」，必须先于交付关键词判定豁免）
REVIEW_REPORT_MARK = "T3 预审报告"
# #613 M-1：返工作废关键字——评论正文含此字样（调度席返工终裁令/受理 REWORK/
# REWORK 回执）= 其前的 T3 证据对下一轮审查已作废或新交付待审，叫审建议回归
# 保守口径（_report_on_record 截停，见该函数 docstring）。
REWORK_ORDER_KW = "REWORK"
REVIEW_LABEL = "S-审查"  # REVIEW-DUE 流转目标（S-执行中→S-审查，只前进）
# #187 C：REVIEW-DUE 接受的交付中标签——S-执行中之外收 S-排队（#183 实测形态：
# spawn 打标签失败（spawn._set_state_label 无兜底）滞留 S-排队，会话照跑照交付，
# 死后 REVIEW-DUE 因标签不匹配漏检）。S-审查/HOLD 仍不触发（只前进不变）。
REVIEW_DUE_STATES = ("S-执行中", "S-排队")
# #227 W-E：卡面「前置 #M」依赖标记（#216←#211、#217←#215、#221←#220 三张 HOLD
# 裁决单的实标形态——依赖只在标题/卡头，机器判定看不到 → SPAWN-READY 盲广告，
# 调度席被迫逐单写 HOLD 裁决+改标签消音）
DEP_MARK_RE = re.compile(r"前置\s*#(\d+)")
# #314 M-1：登记/放行门槛单标记（#303 形态——复合放行条件剩余项无 #M 可依：
# 「前置 #M」全合入后 _dep_blocking 失明，卡面仍带协调人硬门槛禁提前执行）。
# 锚定协调人令原话保守识别——只认「禁止提前执行/仅登记」两个强标记，不猜放行
# 条件本体（条件千形，误判广告的代价小于误判门槛的单被盲派）。
GATE_HOLD_RE = re.compile(r"禁止提前执行|仅登记")
# #247 W-C：调度席评论级 HOLD 标记——依赖只写在 HOLD 评论（卡面写里程碑号非 # 号）
# 时 DEP_MARK_RE 盲（#241 实证：23:48「HOLD（调度席 巡检轮）：本单随 #239 ADR-002
# 同批落卷」，01:25 轮仍 SPAWN-READY 广告）。锚定行首前缀保守识别，只认调度席口径。
DISPATCH_HOLD_MARK = "HOLD（调度席"
# #227 W-F：REVIEW-MANDATORY 同单重报最小间隔（小时）——#215 窗口实测 19:43-20:32
# 三连红行（49min 3 次），调度席顺延裁决后每 ~20min 重复刷屏=警报疲劳
RM_REANNOUNCE_H = 2.0
# #243 W-B：审查活跃期静默阈值——reviewSince 停滞度基准（#215 W-B）距今不足该值
# 视为审查推进中，「已交付待审」叫审行静默（首见必报；窗口实测 #226/#227 T3 报告
# 贴出后 8/15min 仍被叫审、#228 23:31/23:45 两轮同形态）
REVIEW_ACTIVE_QUIET_H = 0.5
# t281 F3：「已交付待审」echo 同单重报最小间隔（小时，RM_REANNOUNCE_H 同款）——
# 活跃期闸只压「审查推进中」的重复，停滞期仍每 ~20min 重复叫审（窗口实测 #258
# 09:26-10:26 五连 echo「已等 0.8h→1.9h」）；限频后首报+超时重报，等待时长照走真停滞钟
DC_REANNOUNCE_H = 2.0
# #427 W1：等终裁停滞升级阈值（h）——「已交付待审」复读行停滞超过该值不再作回声
# 压缩，行改 DISPATCH-STALL 升级语（恢复计事件=真升级信号）。依据：上窗关单最大
# 241.6min、本窗 #409/#411 终裁等待 3.5h 为常态上限，4h 之外即异常停滞。
DC_STALL_ESCALATE_H = 4.0
# #605 M-2：REVIEW-SEAT-DEAD 停滞升级阈值（h，与 DC_STALL_ESCALATE_H 对齐）——
# 席死复读行超过该值改 DISPATCH-STALL 升级语（重派节奏脱离峰时停派/终裁积压时，
# 每轮全文复读只产警报疲劳：#605 窗实测 #593/#599 各 15 轮连报零动作 6.3h）。
RSD_STALL_ESCALATE_H = 4.0
# #130 C：runs 终态对账映射（issue 终态标签 → runs.status）
FINAL_LABEL_STATUS = {"S-已合": "merged", "S-废单": "aborted"}
# #261 PLAN-DRAIN：产品池空转检测——产品池=G-sp3d/G-trackb（同 huddata.PROD_LABELS 口径，
# patrol 不引 huddata：独立实现同口径先例=set_state_label 对 spawn 的复制）
PRODUCT_POOLS = ("G-sp3d", "G-trackb")
# busy 口径：S-执行中/S-排队 之外把 S-审查 也计在途（双池制 v1.12 产品池含 T3 审查席，
# 审查积压已有 REVIEW-MANDATORY/REVIEW-SEAT-DEAD 红行覆盖，不叠加空转报警）；S-阻塞/
# S-废单/S-未标 不算 busy——唯一产品单全阻塞恰是「开前置链头」的空转形态，照报
PLAN_DRAIN_BUSY_STATES = ("S-执行中", "S-排队", "S-审查")
PLAN_DRAIN_RED_AT = 3  # 连续空转 ≥N 轮升级红色置顶（工单卡 #261 验收口径）
PLAN_DRAIN_FILE = RUNS.parent / "patrol-plan-drain.txt"  # 独立小账本：连续空转轮数
# #596 M-1：REVIEW-MANDATORY 无 runs 条目单的限频基准侧账本——#592 形态（续跑席/
# 代开单不入 runs 账）下 rmAnnouncedAt 无处落、2h 限频失效（2026-09-11 窗五连红行
# 每 ~20min 一报）。有 runs 条目单仍走条目内基准，行为零变化。
RM_SIDECAR = RUNS.parent / "patrol-rm-announced.json"
CHARTER_DIR = MAIN_REPO / "docs" / "charter"  # 章程里程碑表（TRACK-*.md）
# #267 A：DECISION-PENDING 决策队列——需协调人需求级/结果级裁决的事项以
# 【待协调人决策】前缀开单承载（决策载体规约：S-排队+G-gov+T0）。语义收窄
# （协调人 2026-09-01 裁定「这种为什么需要我决策？我只决策需求和结果」）：仅
# 方向取舍/验收判定/资源边界/风险授权可入队；运营操作（分支合并/排期/流程选择/
# 工具修复取舍）归调度席职权，误升级=违例（协议 R11 v1.13）
DECISION_PREFIX = "【待协调人决策】"
DP_REANNOUNCE_H = 2.0  # 同单重报最小间隔（小时）——#227 W-F RM_REANNOUNCE_H 同机制
DP_LEDGER = RUNS.parent / "patrol-decision.json"  # 限频小账本 {单号: 首报/重报时刻}
# #269 PLAN-STALE：计划快照停更检测——plan_status.json=HUD 计划页数据源（huddata.PLAN
# 同源独立实现，patrol 不引 huddata 先例同 #261 PRODUCT_POOLS）；快照由调度席手工维护
# （patrol/api 只读+提示不代写：全自动写需防误刷，#269 首版提示式）
PLAN_STATUS = RUNS.parent / "plan_status.json"
PLAN_STALE_HOURS = 2.0  # updated 落后最近里程碑合并超过该值即报（工单卡 #269 验收口径）
# 里程碑号形态=章程 TRACK-*.md 里程碑表 ID 实测全集（A-M1~A-M4/B-M0~B-M6/B-M2.5）；
# (?<![A-Za-z]) 防 EMS-M1 类尾巴字母误命中（"S-M1" 假捕获），(?!\d) 防 B-M2 命中 B-M25
MILESTONE_ID_RE = re.compile(r"(?<![A-Za-z])([A-Z]{1,2}-M\d+(?:\.\d+)?)(?!\d)")
# #323 PLAN-DRIFT：计划漂移机械检测——快照↔看板↔章程三面一致性（协调人 2026-09-02
# 令「可以让巡检一起检查下，一个小时检查一次计划」；09-02 实锤：快照 mtime 新但内容
# 五处过期，PLAN-STALE 只看 mtime 对内容漂移全盲）
PLAN_DRIFT_LAST = RUNS.parent / "plan-drift-last.txt"  # 频控账本（epoch 秒，先例 META_LAST）
PLAN_DRIFT_FREQ_MIN = 60.0  # 距上次检查 <60min 跳过（协调人令：一小时检查一次计划）
# running 态引用单的「活跃」态集（#187 A REVIEW_DUE_STATES 同族口径）；running/pending
# 条目引用单现处 S-阻塞/S-废单=与「在跑/待办」机械矛盾（已合历史引用=登记/佐证注记
# 不判——#322 curated 快照实证，收窄论证见 plan_drift_check docstring）
PLAN_DRIFT_RUNNING_BAD = ("S-阻塞", "S-废单")
PLAN_DRIFT_PENDING_BAD = ("S-废单",)
# 检查 B 行首 token：章程里程碑表行首格全匹配（B-P0b/D0b 类非里程碑行跳过；
# 小数 B-M2.5 含内）；配合表头签名双门（远景/依赖表不参与）
PLAN_DRIFT_ROW_RE = re.compile(r"[AB]-M\d+(?:\.\d+)?")
# #289①：巡检文件互斥锁——gate/housekeep/recover 全程持 _dispatch/patrol.lock
# （msvcrt 非阻塞独占区域锁，OS 进程退出自动释放无死锁残留），双轨并发（schtasks
# 轨 × 调度席手动轨）后到者 GATE-SKIP 退出，堵 runs.json stale-save→double-spawn
#（红队#2；hud.lock 先例=hud.py LOCK 常量，互斥语义此处升级为真区域锁）
PATROL_LOCK = RUNS.parent / "patrol.lock"
# #289②：gate 网络兜底——board_state 拉取失败不抛栈不零痕：GATE-UNREACHABLE 行+
# 逐轮追加 gate-pending.txt（断网轮留痕），Gitea 恢复后首个成功轮消化（红队#3）
GATE_PENDING = RUNS.parent / "gate-pending.txt"
# #289③：巡检台——ACTIONS 自动贴 Gitea 巡检台 issue（系统席#5/红队#4）。issue 号
# 由调度席建单后配置（本工单不越权建单）；行类型短键去重+类型级 2h 限频+🔴 升级
# 强制放行；启动校验 issue open 否则本地红文件；日更单评论原地编辑防膨胀
DESK_CONFIG = RUNS.parent / "patrol-desk.json"         # {"issue": <号>}（调度席维护）
DESK_LEDGER = RUNS.parent / "patrol-desk-ledger.json"  # {短键: {"ts","line"}} 限频账本
DESK_RED = RUNS.parent / "patrol-desk-red.txt"         # 巡检台不可用时的本地兜底红文件
DESK_REANNOUNCE_H = 2.0                                # 同型行重贴最小间隔（小时）
DESK_DAY_MARK = "<!-- patrol-desk {date} -->"          # 日更评论锚（原地编辑防膨胀）
# #289④：心跳内容判活——判活用末轮 patrol vX.Y 版本行签名而非 mtime（mtime 在机器
# 休眠/事后补写时会失真；完整跑完的 gate 轮必以版本行收尾，#217 可观测行复用）
GATE_HEARTBEAT_LOG = RUNS.parent / "gate-heartbeat.log"
HEARTBEAT_STALE_MIN = 60        # 心跳停更阈值（分钟，工单卡 #289④ 口径 >1h）
HB_LOG_MAX_BYTES = 512 * 1024   # #289⑤：heartbeat log 尾部截断上限（红队#8）
ROUND_MARK = "mb-patrol-gate round"  # cmd 包装每轮时间戳头（运营文件 _dispatch/patrol-gate.cmd）
# #423 M-1：分隔 \s+（包装器 %date%%time% 夜间为双空格）、小时 \d{1,2}（%time%
# 零点档输出「 1:07:01.46」单位数字小时）——两位小时+单空格旧格式零变化
HB_ROUND_TS_RE = re.compile(r"(\d{4}[-/]\d{2}[-/]\d{2})\s+(\d{1,2}:\d{2}:\d{2})")
HB_VERSION_RE = re.compile(r"patrol v(\d+\.\d+)")
# #289④：哨兵落痕——last=哨兵自身心跳（gate/HUD 反查哨兵活没活）；red=gate 心跳
# 停更红文件（HUD 顶红条数据源，异构互查零 Gitea 依赖）
SENTINEL_LAST = RUNS.parent / "patrol-sentinel-last.txt"
SENTINEL_RED = RUNS.parent / "patrol-sentinel-red.txt"
SENTINEL_STALE_H = 2.0          # gate 反查哨兵停摆阈值（哨兵 30min 节拍的四倍余）
# REWORK-1a（T3 发现①）：hung 写红宽限——gate 实测轮长 4'43"，哨兵 :47 刻度撞轮头
# （末轮标记后版本行未落）曾恒判 hung 假红 30min/时侵蚀信道；age_min>15（轮时长
# +5min 余量）才写红，宽限窗内=轮次进行中静默
SENTINEL_HUNG_GRACE_MIN = 15


@functools.lru_cache(maxsize=64)
def _tnum_heading_re(num: int) -> re.Pattern[str]:
    r"""#153 A：标题行 T<N>/t<N> 形态（「## T150 交付回执」，#150 实测漏检变体）。

    仅标题行放行：散文里的分支名 `t<N>-` 无 #/工单 前缀，本就不入 _num_ctx；这里若不限
    标题行会把「分支 t150-xxx 已交付」类他单散文误判成 150 的回执，故锚定行首。
    """
    return re.compile(rf"^#{{1,6}}\s+(?:\*\*)?\s*(?:工单\s*)?[Tt#]?{num}(?!\d)"
                      rf"\s*[^#\n]{{0,40}}?(?:交付|回执)")


def _credential_token(run_fn=None) -> str:
    """#474 M-4：git credential fill 取 Basic token——5s 首试+10s 补试一次。

    背景：凭据管理器偶发挂起（2026-09-04 18:27 / 09-05 00:28×2 / 07:47 四轮
    `[FAIL] credential fill 失败` 实录，gate-heartbeat.log:1661/1759/1760/1864），
    5s 单试即弃轮；瞬时慢取 10s 补试可救回整轮监控。run_fn 可注入供自检。
    取不到 password 行（StopIteration）与超时/启动失败（SubprocessError）同待。
    """
    fn = run_fn or subprocess.run
    last_exc: Exception | None = None
    for timeout in (5, 10):
        try:
            out = fn(["git", "credential", "fill"],
                     input="protocol=http\nhost=192.168.3.2:8418\nusername=tianshuai\n",
                     capture_output=True, text=True, encoding="utf-8",
                     timeout=timeout).stdout
            pw = next(ln.split("=", 1)[1] for ln in out.splitlines()
                      if ln.startswith("password=")).strip()
            return base64.b64encode(f"tianshuai:{pw}".encode()).decode()
        except (StopIteration, subprocess.SubprocessError) as exc:
            last_exc = exc
    raise last_exc  # type: ignore[misc]


@functools.lru_cache(maxsize=1)
def _auth() -> str:
    try:
        return _credential_token()
    except (StopIteration, subprocess.SubprocessError) as exc:
        # #474 M-4：致死轮可见化——原实现 SystemExit 只落 gate-heartbeat.log，
        # 账本零痕（复盘对「监控盲窗」无从对账，GAP 注记也无法与凭据挂起区分）。
        try:
            _log_history("gate", "[CRED-STALL] credential fill 失败（5s+10s 两试超时/"
                         "无 password 行）——凭据管理器挂起，本轮监控盲跑；恢复后下轮自愈")
        except Exception:  # noqa: BLE001 — 落痕失败不改变原失败语义
            pass
        raise SystemExit(f"[FAIL] credential fill 失败: {exc}") from exc


def api(method: str, path: str, payload: dict | None = None, timeout: int = 15) -> object:
    req = urllib.request.Request(f"{API}{path}", method=method)
    req.add_header("Authorization", f"Basic {_auth()}")
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req.add_header("Content-Type", "application/json; charset=utf-8")
    with urllib.request.urlopen(req, data, timeout=timeout) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body) if body else {}


@functools.lru_cache(maxsize=64)
def _proc_start_min(pid) -> str | None:
    """进程创建时刻（本地时间，分钟粒度）；查询失败/格式异常返回 None。"""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-Process -Id {pid}).StartTime.ToString('yyyy-MM-dd HH:mm')"],
            capture_output=True, text=True, timeout=10)
        s = (r.stdout or "").strip()
        time.strptime(s, "%Y-%m-%d %H:%M")  # 只做格式校验
        return s
    except (subprocess.SubprocessError, ValueError):
        return None


def _proc_cpu_sec(pid) -> float | None:
    """#474 M-1：进程累计 CPU 时间（秒，一位小数）；查询失败/进程消失返回 None。

    注意「累计」≠「增量」——#473 事故（2026-09-05 首席活挂 3h）调度席以累计值
    判活误报「干活中」；本值只作 liveness_scan 的差分原料，不得直接当活性证据。
    """
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-Process -Id {pid}).TotalProcessorTime.TotalSeconds"],
            capture_output=True, text=True, timeout=10)
        return round(float((r.stdout or "").strip()), 1)
    except (ValueError, OSError, subprocess.SubprocessError):
        return None


# #474 M-1：活挂判据两参数（2026-09-05 协调人判据成文：「20min 无产物+CPU 增量
# 近零=挂死须重启」）。「无产物」半边巡检侧不可靠观测（工作树广散、不可枚举），
# 由行文案指引人工核对；巡检侧机械判据取采样间隔与 CPU 增量两轴。
LIVENESS_STALL_MIN = 20   # 相邻采样间隔下限（分钟）
LIVENESS_CPU_EPS = 5.0    # CPU 增量近零阈值（秒）


def liveness_scan(runs: dict, *, now: float | None = None,
                  cpu_fn=None) -> tuple[list[str], bool]:
    """#474 M-1：活挂嫌疑探针——DEAD-CHECK「只看 pid 死亡」盲区的补丁。

    背景：#473 首席 04:43→07:39 活挂约 3h，pid 恒活 → pid_alive 恒 True →
    12 轮 gate 全 no-action 零告警。本探针对 status=running 且有 pid 的单逐轮
    采样 CPU 累计值落 runs[n]["liveness"]，相邻两轮间隔 ≥LIVENESS_STALL_MIN
    分钟且增量 <LIVENESS_CPU_EPS 秒 → 活挂嫌疑行。首见全文行（计事件）；持续期
    复读行携「（同首轮口径，限频重报）」固定语（ECHO_REPEAT_MARKS 族）→
    echo_only 判定 evt=False 不烧触发预算；嫌疑解除（增量恢复/进程死）即清
    livenessNagged，新嫌疑期重新首见。CPU 查询失败/无 pid 单不写不报（不引入
    新误报，进程死走 DEAD-CHECK 既有通路）。返回（动作行, 是否有落账改动）；
    now/cpu_fn 可注入供自检。"""
    ts = time.time() if now is None else now
    fn = cpu_fn or _proc_cpu_sec
    lines: list[str] = []
    marked = False
    for n, v in runs.items():
        if not isinstance(v, dict) or v.get("status") != "running" or not v.get("pid"):
            continue
        if v.get("reviewSince") or v.get("finishedAt"):
            continue  # #524 M-1：已交付待审（reviewSince）/会话已完工（finishedAt）——
            # 进程滞留是收尾常态非活挂，照报「taskkill+重派」=诱导对已交付单重派
            # （#489 实证 2026-09-05 19:25:27：交付回执 18:06:42 后 79min 仍报活挂；
            # #491-review 19:04:51 同型。v3.47 代际守卫只防基线跨代，防不了同代滞留）
            # ——该状态由 DEAD-CHECK「已交付待审」既有线接管，探针不适用
        cpu = fn(v["pid"])
        if cpu is None:
            continue  # 进程消失/查询失败——不写不报，DEAD-CHECK 既有通路接管
        marked = True  # 有新采样即有落账（runs 写盘由调用方按返回值决定）
        prev = v.get("liveness")
        v["liveness"] = {"ts": ts, "cpu": cpu,
                         "at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))}
        stall = False
        if isinstance(prev, dict) and isinstance(prev.get("ts"), (int, float)) \
                and isinstance(prev.get("cpu"), (int, float)):
            started = v.get("startedAt")
            started_ts = _parse_local_ts(started) if isinstance(started, str) else None
            if started_ts is not None and float(prev["ts"]) < started_ts:
                pass  # #509 M-2 代际守卫：基线早于本代 startedAt=换代残留（写路径漏清
                # 时的扫描侧防御面，根因修在 spawn.py M-1 换代清基线）——跨代 Δcpu 必负、
                # Δt 必虚高，不当活挂证据；上方 v["liveness"] 已刷新，下轮即为同代基准
            else:
                dt_min = (ts - float(prev["ts"])) / 60.0
                dcpu = cpu - float(prev["cpu"])
                stall = dt_min >= LIVENESS_STALL_MIN and dcpu < LIVENESS_CPU_EPS
        if stall:
            tail = (f"Δcpu={dcpu:.1f}s/Δt={dt_min:.0f}min"
                    "——新判据=20min 无产物+CPU 增量近零=挂死须重启")
            if v.get("livenessNagged"):
                lines.append(f"LIVENESS? #{n}（活挂嫌疑（同首轮口径，限频重报）——{tail}）")
            else:
                v["livenessNagged"] = True
                lines.append(f"LIVENESS? #{n}（活挂嫌疑——{tail}；核对 session.log/"
                             f"工作树产物后 taskkill+重派）")
        else:
            v.pop("livenessNagged", None)  # 嫌疑解除——下轮新嫌疑重新首见
    return lines, marked


def pid_alive(pid, started_at: str | None = None) -> bool | None:
    """三态：True 活 / False 死 / None 查询失败（调用方不得把 None 当死）。

    PID 复用守卫（#128，#96 误报教训）：OS 会把死进程的 pid 发给新进程，仅查
    tasklist 存在性会把复用者误判成原会话存活。故传 started_at 时用进程
    CreationDate（Get-Process StartTime，分钟粒度）交叉核验，相差>±2 分钟
    → 判 pid 已被复用、原会话进程早死 → False（照常走 DEAD-CHECK 分流）。
    started_at 缺失/不可解析或 CreationDate 查询失败时不否决（不引入新误杀）。
    """
    if not pid:
        return False
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"],
                             capture_output=True, text=True, timeout=5).stdout
        if str(pid) not in out:
            return False
    except Exception:  # noqa: BLE001 — 查询失败≠进程死亡
        return None
    if not started_at:
        return True
    try:
        start_ts = time.mktime(time.strptime(started_at, "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return True
    created = _proc_start_min(pid)
    if created is None:
        return True
    created_ts = time.mktime(time.strptime(created, "%Y-%m-%d %H:%M"))
    return abs(created_ts - start_ts) <= 120


def load_runs() -> dict:
    if not RUNS.exists():
        return {}
    last_exc: Exception | None = None
    for _ in range(3):  # #718 M-1：Windows 并发写瞬时占用先重试——空表降级是清屠家族入口
        try:
            return json.loads(RUNS.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 — 半截 JSON/占用冲突重试后再降级
            last_exc = exc
            time.sleep(0.2)
    print(f"[WARN] runs.json 读取失败({last_exc})——重试 3 次仍失败，监控本轮降级")
    return {}


def save_runs_atomic(runs: dict) -> None:
    # #300 I-2：写前把当前版滚存 runs.json.bak（单代）——wipe/误写类事故（t295 v3.19
    # I-3 桩实测生产账本两次被覆写）恢复点从「小时级快照」前移到「上一次写盘」。
    if RUNS.exists():
        try:
            shutil.copy2(RUNS, RUNS.with_name(RUNS.name + ".bak"))
        except OSError:
            pass  # 备份失败不阻断写盘（尽力而为，快照仍是兜底）
    tmp = RUNS.with_suffix(".tmp")
    tmp.write_text(json.dumps(runs, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, RUNS)


def merge_save_runs_atomic(base: dict, cur: dict) -> None:
    """#718 M-1：三方合并落盘——以盘上现值为底，只叠加本轮相对 base 的改动键。

    窗口实证（2026-09-13 #718 元复盘）：gate 轮首 load_runs 后经数分钟 issue API
    才落账（backfill/RM/DC 共用同一陈旧快照整体 save_runs_atomic），期间 app-server
    席位的 C2/done 写入被滚回——650/663-review 的 done 证据（usage）整包丢失、
    644-review 条目被删致 09:16 轮误报 REVIEW-MANDATORY「无 review 会话」；
    08:24→09:51 快照对账实证的 150+条→5 条清屠同属本家族（空表/陈旧表整体落盘，
    2026-09-01 沙箱覆写事故 89→10 条为前科）。规则：盘上条目以盘为准；本轮确有
    改动的键（base≠cur）叠加其上；本轮未动的键不回写、cur 缺的键不代删。空表/
    降级 load 后经此保存自动退化为 no-op——清屠形态在写入端根治，不依赖调用方自觉。"""
    disk = load_runs()
    merged = json.loads(json.dumps(disk, ensure_ascii=False))
    for n, v_cur in cur.items():
        v_base = base.get(n)
        v_disk = disk.get(n)
        if v_disk == v_base:  # 盘上此条无人动过 → 整条采纳本轮
            merged[n] = v_cur
            continue
        if not isinstance(v_disk, dict):
            merged[n] = v_cur  # 盘上被并发删除/形态异常 → 本轮整条兜回
            continue
        m = dict(v_disk)  # 盘值为底
        for k, vv in v_cur.items():
            if not isinstance(v_base, dict) or v_base.get(k) != vv:
                m[k] = vv  # 只叠加本轮确有改动的键
        merged[n] = m
    save_runs_atomic(merged)


def _parse_iso(ts: str) -> float | None:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return None


def board_state() -> dict:
    """分页拉全 issue（v1 limit=50 单页在 issue>50 后静默漏检）。"""
    out, page = {}, 1
    while True:
        batch = api("GET", f"/repos/{REPO}/issues?state=all&type=issues&limit=50&page={page}")
        for iss in batch:
            labels = [lb["name"] if isinstance(lb, dict) else lb for lb in iss.get("labels", [])]
            st = next((n for n in labels if n.startswith("S-")), "S-未标")
            tier = next((n for n in labels if n in ("T0", "T1", "T2", "T3")), "")  # #195 A1
            # #261：产品池判据随列表 API 白拿（零额外请求），PLAN-DRAIN 空转检测用
            pool = next((n for n in labels if n in PRODUCT_POOLS), "")
            out[str(iss["number"])] = {"state": st, "title": iss["title"],
                                       "closed": iss["state"] == "closed", "lca": "",
                                       "tier": tier, "created": iss.get("created_at", ""),
                                       "pool": pool,
                                       # #269：关单时刻随列表 API 白拿（零额外请求），
                                       # PLAN-STALE「最近里程碑合并」时刻用（ISO 带时区）
                                       "closed_at": iss.get("closed_at") or "",
                                       # #227 W-E：正文头部随列表 API 白拿（零额外请求），
                                       # 供「前置 #M」依赖识别（依赖工单字段普遍在卡头）
                                       "body": (iss.get("body") or "")[:400]}
        if len(batch) < 50:
            return out
        page += 1


def _queue_age_note(board: dict, queued: list[str], now: float | None = None) -> str:
    """#174 E：最久排队等待时长后缀（「（最久 #152 已等 3.6h）」）。

    #152 实测：12:41-16:01 连续 9 轮 SPAWN-READY 广告都不含任何老化信息，排队饥饿
    只能事后人肉对时间戳。created 缺失/不可解析返回空串（不产出「已等 0.0h」噪音）。
    #379 M-1：最久排队 ≥SPAWN_QUEUE_BACKLOG_H 追加升级语——第二十窗实测
    （2026-09-03 00:43-02:23）SPAWN-READY 连续 5 轮广告（#375 已等 1.7h→3.0h、
    #374 已等 1.7h→2.0h）零补席行动：夜间调度席被 #370/#371/#372 三线审查+返工
    占满，普通广告无提醒级差。类比 #376 M-2 决策债升级语，只升级措辞不代派
    （补席/显式缓办都是调度席决策）；age 解析失败（空串路径）不升级。
    """
    best_n, best_ts = "", None
    for n in queued:
        ts = _parse_iso((board.get(n) or {}).get("created") or "")
        if ts is not None and (best_ts is None or ts < best_ts):
            best_n, best_ts = n, ts
    if not best_n:
        return ""
    hours = ((now if now is not None else time.time()) - best_ts) / 3600
    esc = ""
    if hours >= SPAWN_QUEUE_BACKLOG_H:
        esc = (f"；⚠排队积压≥{SPAWN_QUEUE_BACKLOG_H:.0f}h——请调度席优先补席"
               f"或显式缓办")
    return f"（最久 #{best_n} 已等 {hours:.1f}h{esc}）"


def queued_spawnable(board: dict, runs: dict) -> list[str]:
    """#187 A：SPAWN-READY 可派发排队单 = open + S-排队 + runs 无 running 记录。

    #183 窗口实测双形态，旧过滤 `state=="S-排队"` 都放行：
      ①已关单仍挂 S-排队（22:13:53 关单，00:38:55 仍被广告「排队（183）补席」）；
      ②S-排队 挂 runs running 记录（spawn 标签失败滞留单）= double-spawn 邀请。
    running 记录无论 pid 活死一律排除（保守）：活=绝对不重派；死=该走 recover/审查
    裁决而非盲补席（spawn 侧另有 #187 B 活会话拒绝守卫兜底）。
    #267 A：决策前缀单（【待协调人决策】）也不广告——等的是协调人需求/结果裁决，
    spawn 派工=预替协调人裁决（其态由 gate 的 DECISION-PENDING 置顶行单列）。
    #314 M-1：登记/放行门槛单（#303 形态）也不广告——等的是放行条件达成，
    其态由 gate 的 SPAWN-GATED 行单列（可解释静默）。
    """
    return sorted(
        (n for n, v in board.items()
         if v.get("state") == "S-排队" and not v.get("closed")
         and (runs.get(n) or {}).get("status") != "running"
         and not _dep_blocking(board, n)  # #227 W-E：前置未合不广告
         and not _gate_hold(board, n)  # #314 M-1：登记/放行门槛单不广告
         and not (v.get("title") or "").lstrip().startswith(DECISION_PREFIX)),
        key=int)


DEP_LIST_SEG_RE = re.compile(r"[；;。\n]")
DEP_LIST_KW_RE = re.compile(r"前置|依赖")
# t321 M-1 注：括号不切段——「（前置 SAVEWORK 修复/#317/#318）」整段须同窗扫描


def _dep_blocking(board: dict, n: str) -> str:
    """#227 W-E：单 n 未合入的前置号——标题/正文头部「前置 #M」且 M 仍 open 返回 "M"。

    前置已 closed（合入）或标记指向不存在的单（手误）→ 空串不阻塞：宁可多广告、
    不可因坏标记漏广告。正文只看头部 400 字符（依赖工单字段普遍在卡头，board_state
    随列表 API 白拿）。

    #321 M-1：前置列表形兜底——#320 卡面「前置 SAVEWORK 修复/#317/#318」（#317/#318
    均 open）DEP_MARK_RE 全盲（#N 不紧随「前置」二字）→ 07:04 轮穿透 SPAWN-READY
    广告。增段级扫描：按 ；/。/换行 分段，段内含「前置|依赖」时收集该段全部 #N
    （须位于关键词之后——排除「#N 的前置」反向指称），首个 open 前置即拦。紧邻形
    DEP_MARK_RE 优先语义不变（先紧邻后段扫）；取舍同 #314 M-1：宁少广告不假催。"""
    v = board.get(n) or {}
    hay = f"{v.get('title') or ''} {(v.get('body') or '')[:400]}"
    for m in DEP_MARK_RE.finditer(hay):
        dep = board.get(m.group(1))
        if dep is not None and not dep.get("closed"):
            return m.group(1)
    for seg in DEP_LIST_SEG_RE.split(hay):
        kw = DEP_LIST_KW_RE.search(seg)
        if not kw:
            continue
        for m in re.finditer(r"#(\d+)", seg):
            if m.start() < kw.end():
                continue  # #N 在关键词之前=反向指称（「#N 的前置」），不算依赖
            dep = board.get(m.group(1))
            if dep is not None and not dep.get("closed"):
                return m.group(1)
    return ""


def _gate_hold(board: dict, n: str) -> str:
    """#314 M-1：单 n 的登记/放行门槛标记——标题/正文头 400 字命中 GATE_HOLD_RE
    返回首个命中词，否则空串。

    #303 窗口实证（2026-09-02 03:25-04:47 十轮）：卡面「（前置 #280 且产品线全收口
    后放行，协调人令）」，#280 合入后 _dep_blocking 失明（「产品线全收口+看板产品池
    空」是里程碑语义，无 open #M 可机读）→ 每轮穿透 queued_spawnable 出
    「SPAWN-READY: …立即按优先级 spawn 补席（最久 #303 已等 X.Xh）」——而卡面明文
    禁止提前执行，广告与老化计时全为假紧急。门槛单等的是放行条件（协调人/调度席
    裁决），gate 改出 SPAWN-GATED 可解释静默行；卡面解除标记（放行时删改门槛句）
    自动回 SPAWN-READY，无状态残留。方向取舍与 _dep_blocking 相反（宁少广告不假
    催）：漏广告代价=放行晚一轮 gate 才回流；假催代价=每轮一条失实建议+假 SLA
    计时稀释真排队信号。"""
    v = board.get(n) or {}
    hay = f"{v.get('title') or ''} {(v.get('body') or '')[:400]}"
    m = GATE_HOLD_RE.search(hay)
    return m.group(0) if m else ""


def gate_held_queued(board: dict) -> dict[str, str]:
    """#314 M-1：S-排队中带登记/放行门槛的单 → {单号: 命中标记}（升序）——gate 据
    此输出 SPAWN-GATED 可解释静默行（对称 dep_blocked_queued→SPAWN-DEFERRED）。"""
    out: dict[str, str] = {}
    for n, v in sorted(board.items(),
                       key=lambda kv: int(kv[0]) if kv[0].isdigit() else 10 ** 9):
        if v.get("state") == "S-排队" and not v.get("closed"):
            mark = _gate_hold(board, n)
            if mark:
                out[n] = mark
    return out


def spawn_gated_line(board: dict, prev_summaries: list[str] | None = None) -> str:
    """#314 M-1：SPAWN-GATED 全文行+复读压缩（_hold_echo 同机制第六次推广）。

    门槛单挂起期 gate 每轮携同键行——首见全文、复读压缩为键+「已连续 N 轮」短行
    （门槛单挂起常以天计，全文行逐轮复读同样稀释 digest，#305 J-1 对 SPAWN-DEFERRED
    同判）。键=「SPAWN-GATED: <映射段>」（全文行与压缩行均含，自压缩不断档），
    映射段随单集/命中标记变化自动破计回全文；历史扫描零新状态（对称 _hold_echo），
    prev_summaries 缺省只取 history 尾部 50 条中 cmd=gate 的 summary（gate 同源连扫
    ——gate/housekeep 1:1 交错时混扫会断档，_hold_echo docstring 同坑）。空板返回 ""
    （gate 侧零噪音）。"""
    gated = gate_held_queued(board)
    if not gated:
        return ""
    key = "SPAWN-GATED: " + "、".join(f"#{n}←{gated[n]}"
                                      for n in sorted(gated, key=int))
    full = (key + "——登记/放行门槛单，不广告不补席"
            "（放行条件达成/卡面解除门槛句后自动回 SPAWN-READY）")
    if prev_summaries is None:
        prev_summaries = _recent_gate_summaries()  # #358 M-1：全量域真值连计
    streak = 0
    for prev in reversed(prev_summaries):
        if key in prev:
            streak += 1
        else:
            break
    if not streak:
        return full
    age = _gate_key_first_age_hours(key)  # #358 M-2：挂卡时长随卡面可见
    age_seg = f"·挂卡 {age:.0f}h" if age is not None else ""
    esc = ""
    if age is not None and age >= SPAWN_GATED_ESCALATE_H:
        # #376 M-2：决策债升级语——门槛卡无自动超时（#358 M-2 时长可见后仍是
        # 无尽复读），#364 W2 遗留缓办项：挂卡超阈值把「该裁决了」随卡面置顶。
        # 引擎不代裁（放行/废单是调度席决策），只升级措辞；age None/未满省略。
        esc = (f"；⚠决策债≥{SPAWN_GATED_ESCALATE_H:.0f}h——请调度席裁决"
               f"（放行/废单/改派）")
    return (f"{key}——（同首轮口径，已连续 {streak + 1} 轮{age_seg}{esc}；"
            f"放行后自动回 SPAWN-READY）")


def dep_blocked_queued(board: dict) -> dict[str, str]:
    """#227 W-E：S-排队中被前置阻塞的单 → {单号: 前置号}（升序）——gate 据此输出
    SPAWN-DEFERRED（解释为何有席不派），前置合入后自动回到 SPAWN-READY。"""
    out: dict[str, str] = {}
    for n, v in sorted(board.items(),
                       key=lambda kv: int(kv[0]) if kv[0].isdigit() else 10 ** 9):
        if v.get("state") == "S-排队" and not v.get("closed"):
            dep = _dep_blocking(board, n)
            if dep:
                out[n] = dep
    return out


def _product_pool_idle(board: dict) -> bool:
    """#261：产品池空转判定——open 的 G-sp3d/G-trackb 单无一处于 busy 态（见
    PLAN_DRAIN_BUSY_STATES）。board 未落 pool 字段（旧调用方构造的板）视同工具单，
    不算 busy——宁报警不漏报（空转检测是发现线，不是执法线）。"""
    for v in board.values():
        if (not v.get("closed") and v.get("pool") in PRODUCT_POOLS
                and v.get("state") in PLAN_DRAIN_BUSY_STATES):
            return False
    return True


def charter_pending_milestones(charter_dir=None) -> list[str]:
    """#261：章程里程碑表待办清单——扫描 docs/charter/TRACK-*.md 中表头为
    |ID|内容|关卡|状态| 的里程碑表，状态列含「待办」的行（"文件名:ID" 形态）。
    只认里程碑表签名（远景/依赖表表头无「ID…状态」不参与）：远景表「现状=待办」
    行与里程碑行重复登记，混算会让动作行的待办 ID 失真。目录缺失/文件不可读 →
    空表（待办前提不成立不报警，宁漏报不误报）。charter_dir 可注入供自检。"""
    d = Path(charter_dir) if charter_dir is not None else CHARTER_DIR
    out: list[str] = []
    try:
        files = sorted(d.glob("TRACK-*.md"))
    except OSError:
        return []
    for f in files:
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        in_milestone = False
        for ln in lines:
            if not ln.lstrip().startswith("|"):
                in_milestone = False
                continue
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            if cells[0] == "ID" and cells[-1] == "状态":
                in_milestone = True  # 里程碑表头签名
                continue
            if not in_milestone or len(cells) < 4:
                continue
            if set("".join(cells)) <= set("-: "):
                continue  # 表头分隔行
            if "待办" in cells[-1]:
                out.append(f"{f.stem}:{cells[0]}")
    return out


def _read_drain_count(ledger: Path) -> int:
    """#261：读连续空转轮数小账本（缺失/损坏按 0——账本故障不放大报警）。"""
    try:
        return int(ledger.read_text(encoding="utf-8").strip() or "0")
    except (OSError, ValueError):
        return 0


def milestone_id_of(title: str, body: str = "") -> str:
    """#269：里程碑单判据（纯函数）——卡面（标题+正文头部 400 字，与 DEP_MARK_RE
    同域）出现里程碑号（A-M4/B-M2.5 形态）即返回该号，否则空串。章程行=里程碑号
    在卡面出现即认（工单卡 #269 口径「卡面带里程碑号/章程行」）。"""
    m = MILESTONE_ID_RE.search(f"{title or ''} {(body or '')[:400]}")
    return m.group(1) if m else ""


def _parse_plan_updated(txt: object) -> float | None:
    """plan_status.json 顶层 updated（"YYYY-MM-DD HH:MM" 本地时）→ epoch；缺失/不可
    解析返回 None（调用方静默——宁漏报不误报，快照格式漂移不制造假警报）。"""
    try:
        return time.mktime(time.strptime(str(txt).strip(), "%Y-%m-%d %H:%M"))
    except (ValueError, TypeError):
        return None


def plan_stale_check(board: dict, *, plan_file: Path | None = None,
                     now: float | None = None) -> str:
    """#269：PLAN-STALE 计划快照停更检测——plan_status.json 顶层 updated 落后最近
    一次里程碑级 S-已合 时间戳 >PLAN_STALE_HOURS → 动作行（协调人 2026-09-01 反馈
    「HUD 计划内容感觉不对」，plan_status 停更 19h 失真实锤）。里程碑级合并=closed
    +S-已合+卡面带里程碑号（milestone_id_of）三条件齐，取 closed_at 最新（#242
    B-M6 实测形态）；落后量=merge-updated（快照在合并后刷新过即新鲜，不看来波龄）。
    「停更 Xh」=now-updated（快照绝对年龄，调度席直读还要拖多久）。宁漏报不误报：
    快照缺失/损坏/updated 不可解析、板上无里程碑级合并 → 全部静默。plan_file/now
    可注入供自检。返回动作行，空串=不触发。"""
    now_t = time.time() if now is None else now
    best_n, best_ts, best_mid = "", None, ""
    for n, v in board.items():
        if not (v.get("closed") and v.get("state") == "S-已合"):
            continue
        mid = milestone_id_of(v.get("title") or "", v.get("body") or "")
        if not mid:
            continue
        ts = _parse_iso(v.get("closed_at") or "")
        if ts is not None and (best_ts is None or ts > best_ts):
            best_n, best_ts, best_mid = str(n), ts, mid
    if best_ts is None:
        return ""
    try:
        plan = json.loads(Path(plan_file or PLAN_STATUS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    upd = _parse_plan_updated((plan or {}).get("updated"))
    if upd is None or best_ts - upd <= PLAN_STALE_HOURS * 3600:
        return ""
    lag_txt = time.strftime("%m-%d %H:%M", time.localtime(best_ts))
    hours = max(0.0, (now_t - upd) / 3600)
    return (f"PLAN-STALE：计划快照停更 {hours:.1f}h（最近里程碑合并 #{best_n} "
            f"{best_mid} @{lag_txt}）——调度席刷 plan_status")


def _charter_pending_milestone_rows(charter_dir=None) -> dict[str, str]:
    """#323 检查 B：章程里程碑表中状态列含「待办」的行 → {里程碑号: 文件名}。

    双门防误报：①表头签名 |ID|…|状态|（同 charter_pending_milestones，远景表/
    依赖表不参与）②行首格 token PLAN_DRIFT_ROW_RE 全匹配（B-P0b/D0b 类非里程碑
    行跳过，工单卡锚点⑤）。目录缺失/文件不可读 → 空表（宁漏报不误报）。"""
    d = Path(charter_dir) if charter_dir is not None else CHARTER_DIR
    out: dict[str, str] = {}
    try:
        files = sorted(d.glob("TRACK-*.md"))
    except OSError:
        return out
    for f in files:
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        in_milestone = False
        for ln in lines:
            if not ln.lstrip().startswith("|"):
                in_milestone = False
                continue
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            if cells[0] == "ID" and cells[-1] == "状态":
                in_milestone = True  # 里程碑表头签名
                continue
            if not in_milestone or len(cells) < 2:
                continue
            if set("".join(cells)) <= set("-: "):
                continue  # 表头分隔行
            if PLAN_DRIFT_ROW_RE.fullmatch(cells[0]) and "待办" in cells[-1]:
                out.setdefault(cells[0], f.name)
    return out


def plan_drift_check(board: dict, *, plan_file: Path | None = None,
                     charter_dir=None, now: float | None = None,
                     ledger: Path | None = None) -> tuple[list[str], str]:
    """#323：PLAN-DRIFT 计划漂移机械检测（协调人 2026-09-02 令「一个小时检查一次
    计划」）——返回（漂移动作行表, gate 尾注）。动作行前缀 PLAN-DRIFT：，零漂移=
    零动作行（对齐 PLAN-STALE 静默惯例）；尾注每轮必出（ok/hit/deferred）供心跳
    对账。60min 频控：账本 plan-drift-last.txt 记 epoch 秒（先例 patrol-meta-last），
    距上次 <PLAN_DRIFT_FREQ_MIN 整体跳过且不静默吞——尾注 drift-check deferred。
    复用 gate 轮已取的 board（零重复拉看板）。plan_file/charter_dir/now/ledger 可
    注入供自检（board+plan 双 fixture 桩注入）。

    检查 A（快照↔看板）：解析各条目 issue 字段 #(\\d+) 引用，只裁决板上存在的引用
    （PR/已删单不可裁决，保守不猜）；无可裁决引用的条目整条跳过。按仓规「宁漏报
    不误报」收窄字面口径——09-02 实锤：#322 调度席 07:11 curated 快照六处注记形态
    （B-M4 done+#317 在跑 / 度量协议 done+#318 评审在跑 / A-M4 running+#259/#264
    已合佐证 / SAVEWORK running+#262 已合+#319 在跑 / G4 pending+#169/#190 已合基
    准 / B-M6 pending+#241 已合登记）按字面「done 有 open 即漂移/closed 即漂移」
    全数误报，而 #322 卡面明示「#317 在跑（不阻塞达成判定）」+验收要求真实现况零
    漂移，故：
      done    → 引用单全 open 才报（≥1 已合引用=进度佐证，注记态不判）；
      running → 引用单现处 S-阻塞/S-废单 才报（已合历史引用与活跃引用均不判）；
      pending → 引用单现处 S-废单 才报（已合登记/佐证引用与在跑前置引用不判）；
      其余 status 值不裁决（保守）。
    检查 B（章程↔快照）：章程里程碑表「待办」行（_charter_pending_milestone_rows
    双门）而快照同里程碑号条目 status=done → 报（#322 修前实况：B-M4 章程待办 vs
    快照 done）；快照 done 而章程已达成=一致零输出；非里程碑条目（SAVEWORK/ADR
    线）无章程行→跳过。快照缺失/损坏 → 检查 A 静默（跑痕尾注仍在，宁漏报）。
    """
    now_t = time.time() if now is None else now
    led = ledger or PLAN_DRIFT_LAST
    try:
        last = float(led.read_text(encoding="utf-8").strip() or "0")
    except (OSError, ValueError):
        last = 0.0  # 账本缺失/损坏 fail-open（先例 _read_drain_count）
    age_min = (now_t - last) / 60.0
    if 0 <= age_min < PLAN_DRIFT_FREQ_MIN:
        return [], (f"drift-check deferred（距上次 {age_min:.0f}min <"
                    f"{PLAN_DRIFT_FREQ_MIN:.0f}，心跳对账）")
    try:
        led.write_text(str(now_t), encoding="utf-8")  # 跑痕落盘（OSError 尽力而为）
    except OSError:
        pass
    lines: list[str] = []
    try:
        plan = json.loads(Path(plan_file or PLAN_STATUS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        plan = {}
    items = [it for ph in (plan or {}).get("phases") or [] if isinstance(ph, dict)
             for it in (ph.get("items") or []) if isinstance(it, dict)]
    # ---- 检查 A：快照↔看板（引用单逐条裁决；非板引用=不可裁决不猜）----
    for it in items:
        refs: list[str] = []
        for m in re.finditer(r"#(\d+)", str(it.get("issue") or "")):
            if m.group(1) in board and m.group(1) not in refs:
                refs.append(m.group(1))
        if not refs:
            continue  # 无（可裁决）引用条目跳过——保守，不猜
        status = str(it.get("status") or "")
        iid = str(it.get("id") or "?")
        if status == "done":
            open_refs = [n for n in refs if not (board.get(n) or {}).get("closed")]
            if len(open_refs) == len(refs):  # 全 open=done 无一佐证
                lines.append(f"PLAN-DRIFT：快照「{iid}」标 done 但引用单全 open"
                             f"（{'、'.join('#' + n for n in open_refs)}）"
                             "——调度席直修 plan_status")
        elif status == "running":
            bad = [(n, (board.get(n) or {}).get("state") or "") for n in refs
                   if (board.get(n) or {}).get("state") in PLAN_DRIFT_RUNNING_BAD]
            if bad:
                lines.append(f"PLAN-DRIFT：快照「{iid}」标 running 但引用单已阻/废"
                             f"（{'、'.join(f'#{n} {st}' for n, st in bad)}）"
                             "——调度席直修 plan_status")
        elif status == "pending":
            bad = [n for n in refs
                   if (board.get(n) or {}).get("state") in PLAN_DRIFT_PENDING_BAD]
            if bad:
                lines.append(f"PLAN-DRIFT：快照「{iid}」标 pending 但引用单已废"
                             f"（{'、'.join('#' + n for n in bad)}）"
                             "——调度席直修 plan_status")
    # ---- 检查 B：章程↔快照（里程碑表「待办」行 vs 快照同 id done）----
    pend_rows = _charter_pending_milestone_rows(charter_dir)
    for it in items:
        if str(it.get("status") or "") != "done":
            continue
        mid = MILESTONE_ID_RE.search(str(it.get("id") or ""))
        if mid and mid.group(1) in pend_rows:
            lines.append(f"PLAN-DRIFT：章程 {pend_rows[mid.group(1)]} "
                         f"{mid.group(1)} 行「待办」但快照「{it.get('id')}」已 done"
                         "——调度席开 T0 章程刷新单（先例 #322）")
    note = (f"drift-check hit（漂移 {len(lines)} 处→PLAN-DRIFT 行）" if lines else
            f"drift-check ok（快照 {len(items)} 条核验，章程待办 {len(pend_rows)} 行，"
            "漂移 0）")
    return lines, note


def plan_drain_check(board: dict, *, charter_dir=None,
                     ledger: Path | None = None) -> str:
    """#261：PLAN-DRAIN 产品池空转检测——产品池无在跑且无排队单且章程里程碑表
    存在待办 → 置顶动作行；连续空转轮数记独立小账本（缺省 PLAN_DRAIN_FILE，每
    gate 轮调用一次）：条件成立 +1（首轮=1），不成立归零落痕（仅在非零时写盘，
    零噪音口径）——空转中断（来了产品单/章程清空）后重新从 1 计。
    ≥PLAN_DRAIN_RED_AT（3）轮升级 🔴 红色置顶（协调人 2026-09-01 令：空转一晚上
    是巨大浪费）。返回动作行，空串=不触发。charter_dir/ledger 可注入供自检。"""
    led = ledger or PLAN_DRAIN_FILE
    idle = _product_pool_idle(board)
    pending = charter_pending_milestones(charter_dir) if idle else []
    if not (idle and pending):
        if _read_drain_count(led):
            try:
                led.write_text("0", encoding="utf-8")
            except OSError:
                pass
        return ""
    n = _read_drain_count(led) + 1
    try:
        led.write_text(str(n), encoding="utf-8")
    except OSError:
        pass
    ids = "、".join(pending[:4]) + ("等" if len(pending) > 4 else "")
    line = (f"PLAN-DRAIN：产品池空转（已连续 {n} 轮）——按总计划 §3/章程下一待办"
            f"里程碑开单派发（依赖未就绪则开其前置链头）（章程待办：{ids}）")
    if n >= PLAN_DRAIN_RED_AT:
        line += (f"——红色置顶升级（连续 ≥{PLAN_DRAIN_RED_AT} 轮）：空转=巨大浪费，"
                 "本轮必须开单，禁止再等")
        line = f"🔴 {line}"
    return line


def decision_pending_nums(board: dict) -> list[str]:
    """#267 A：待协调人决策单清单——open + 标题前缀【待协调人决策】命中（升序）。
    已关（已裁决）与非前缀单不入队；标题容忍首部空白。纯函数零落痕零请求。"""
    return sorted(
        (n for n, v in board.items()
         if not v.get("closed")
         and (v.get("title") or "").lstrip().startswith(DECISION_PREFIX)),
        key=int)


def _dp_label(title: str) -> str:
    """决策单标题证据：剥掉前缀取正文头段（动作行括注用，过长者由调用方截断）。"""
    t = (title or "").lstrip()
    return t[len(DECISION_PREFIX):].strip() if t.startswith(DECISION_PREFIX) else t


def decision_pending_check(board: dict, *, ledger: Path | None = None,
                           now: float | None = None) -> str:
    """#267 A：DECISION-PENDING 置顶检测——标题前缀命中的 open 单 → 动作行
    「DECISION-PENDING: N 项待协调人需求/结果决策（#单 标题摘要…）——通知协调人
    并等待；运营操作（合并/排期/流程/工具取舍）调度席自决禁升级（R11 v1.13）」。
    同单 2h 限频（#227 W-F 同机制防警报疲劳）：首报落痕 DP_LEDGER {单号: 时刻}，
    窗内静默、超窗重报并刷新基准——未解决每 2h 重现一次而非每轮刷屏；账本缺失/
    损坏按未报处理（fail-open 重报，宁重复不漏报）；未到期单不动其基准。返回动作
    行，空串=本轮静默。ledger/now 可注入供自检。"""
    led = ledger or DP_LEDGER
    nums = decision_pending_nums(board)
    if not nums:
        return ""
    try:
        book = json.loads(led.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        book = {}
    now_t = time.time() if now is None else now
    due = [n for n in nums
           if (base := _parse_local_ts(book.get(n) or "")) is None
           or now_t - base >= DP_REANNOUNCE_H * 3600]
    if not due:
        return ""
    try:
        book.update({n: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_t))
                     for n in due})
        led.write_text(json.dumps(book, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    ev = "、".join(f"#{n} {_dp_label((board.get(n) or {}).get('title') or '')[:20]}"
                   for n in due[:4]) + ("等" if len(due) > 4 else "")
    return (f"DECISION-PENDING: {len(due)} 项待协调人需求/结果决策（{ev}）——"
            "通知协调人并等待；运营操作（合并/排期/流程/工具取舍）调度席自决禁升级（R11 v1.13）")


# #267 B：ALL-DONE-SLEEP 动作行文案（SKILL.md 调度循环节按「ALL-DONE-SLEEP」处置）
# #289⑥：去「重建 cron」改 schtasks 口径（巡检节拍器已切 schtasks mb-patrol-gate/
#   mb-patrol-sentinel；cron prompt 文本零触碰=红线，本行是 patrol 输出非 cron prompt）
SLEEP_LINE = ("ALL-DONE-SLEEP：计划与工单全清——建议巡检休眠"
              "（恢复=协调人下条消息或 SKILL 激活；停巡检=schtasks /Change /DISABLE "
              "mb-patrol-gate + mb-patrol-sentinel）")


def sleep_check(board: dict, *, plan_drain_fired: bool, decision_pending: bool,
                meta_due: bool) -> str:
    """#267 B：巡检休眠判定——真·全完成四条全立才出 ALL-DONE-SLEEP 行：①看板全清
    （无任何 open 单，board 空板同成立）②PLAN-DRAIN 未触发（章程已无待办可开）③无
    待协调人决策单 ④无 META due。调度席见行停自动巡检（SKILL.md 调度循环节处置：
    schtasks mb-patrol-gate/mb-patrol-sentinel 双双 /DISABLE——#289⑥ 去 CronDelete
    口径；旧 cron 形态仍 CronDelete——+删哨兵红文件+通知协调人一次），恢复=协调人
    下条消息或 SKILL 激活（步骤 3.5 重建节拍器）闭环。任一不成立 → 空串照常巡检。
    纯函数：PLAN-DRAIN/DECISION/META 三条由调用方判好传入（cmd_gate 同轮现值），
    board 只看 open 面；PLAN-DRAIN 检测故障轮按已触发口径传参（四条件之一不可知
    即不宣布休眠）。"""
    clear = all((v or {}).get("closed", False) for v in board.values())
    if not (clear and not plan_drain_fired and not decision_pending and not meta_due):
        return ""
    return SLEEP_LINE


def _dispatch_hold_note(num: str, fetch=None) -> str:
    """#247 W-C：调度席评论级 HOLD 甄别——最新评论行首「HOLD（调度席…」即返回该
    首行头段作证据，否则空串。只认最新评论：调度席后续任何发言（解除/推进）即
    自动解锁，不产生永久遮蔽；查询失败/无评论 → 空串（宁多广告不漏广告，W-E 同口径）。"""
    f = fetch or _fetch_last_comment
    last = f(str(num))
    if not last:
        return ""
    body = (last.get("body") or "").lstrip()
    if not body.startswith(DISPATCH_HOLD_MARK):
        return ""
    return body.splitlines()[0][:60]


def _partition_held(queued: list[str], hold_fetch=None) -> tuple[list[str], dict[str, str]]:
    """#247 W-C：排队单分流（可广告, 调度席已 HOLD）——held 携带 HOLD 评论头段
    供 SPAWN-HELD 行可解释静默（对称 SPAWN-DEFERRED）。"""
    held: dict[str, str] = {}
    for n in queued:
        note = _dispatch_hold_note(n, hold_fetch)
        if note:
            held[n] = note
    return [n for n in queued if n not in held], held


def _review_wait_hours(v: dict, now: float | None = None) -> float | None:
    """#427 W1：已交付待审停滞时长（小时，_review_wait_note 的数值版）——升级判定
    （DC_STALL_ESCALATE_H）用。基准缺失/损坏返回 None（与 _review_wait_note 的
    零噪音口径一致）。"""
    base = _parse_local_ts(v.get("reviewSince") or "")
    if base is None:
        return None
    return ((now if now is not None else time.time()) - base) / 3600


def _review_wait_note(v: dict, now: float | None = None) -> str:
    """#187 F：已交付待审 echo 老化后缀（「，已等 5.8h」；对称 #174 E 排队时长）。

    #179/#184 窗口实测：末张回执到关单 5.8-6.0h，期间 3 轮「已交付待审」echo 无任何
    等待时长，审查积压无法量化。首见 echo 落 reviewSince 基准（返回空串零噪音），
    调用方负责把 runs 持久化；此后每轮附「，已等 X.Xh」，<0.1h 不输出（#174 E 同口径）。
    基准损坏返回空串（不产出「已等负数」类噪音）。
    """
    ts = v.get("reviewSince")
    if not ts:
        v["reviewSince"] = time.strftime("%Y-%m-%d %H:%M:%S")
        return ""
    hours = _review_wait_hours(v, now)
    if hours is None:
        return ""
    return f"，已等 {hours:.1f}h" if hours >= 0.1 else ""


def _dc_echo_due(v: dict, now: float | None = None) -> bool:
    """t281 F3：「已交付待审」echo 同单限频闸——无基准（首见）必报；距上报
    <DC_REANNOUNCE_H 静默、超时重报（True=本轮该报）。基准损坏视为首见
    （宁重复不漏报，与 reviewSince 损坏返回空串的保守方向相反——这里是报警闸，
    fail-open）。调用方报后须 _mark_dc_announced 落基准并持久化 runs。"""
    prev = _parse_local_ts(v.get("dcAnnouncedAt") or "")
    return prev is None or ((now if now is not None else time.time()) - prev) >= DC_REANNOUNCE_H * 3600


def _mark_dc_announced(v: dict, now: float | None = None) -> None:
    """t281 F3：落/刷 dcAnnouncedAt 基准（与 _reset_review_baseline 同款时刻口径）。"""
    v["dcAnnouncedAt"] = time.strftime(
        "%Y-%m-%d %H:%M:%S",
        time.localtime(now if now is not None else time.time()))


def _review_active(v: dict, now: float | None = None) -> bool:
    """#243 W-B：审查活跃期判定——reviewSince（#215 W-B 停滞度基准）距今不足
    REVIEW_ACTIVE_QUIET_H 即审查推进中（T3 报告/处置刚贴）。gate「已交付待审」
    叫审行活跃期静默：echo 的唯一目的是催审查，审查正在推进时重复指挥是噪音
    （2026-08-31 窗口 22:45 轮 #226/#227 实测）。无基准（首见）不算活跃——首见
    必报，积压发现不受影响；基准损坏同口径（对称 _review_wait_note 零噪音）。"""
    base = _parse_local_ts(v.get("reviewSince") or "")
    if base is None:
        return False
    return ((now if now is not None else time.time()) - base) < REVIEW_ACTIVE_QUIET_H * 3600


def _reset_review_baseline(v: dict, now: float | None = None) -> bool:
    """#208 W3：REVIEW-DUE 流转即落 reviewSince 基准（每个交付周期重置一次）。

    窗口实测双失真：①基准落在首个 DEAD-CHECK echo 而非流转时刻——#207 回执 16:50、
    流转 17:06，首 echo 20:03 才落基准 →「已等 0.9h」把真实 4.1h 低报 4.5 倍；
    ②基准跨交付周期不重置——#195 首周期基准 10:09 残留到返工 2 周期，
    15:08 echo「已等 5.0h」而返工 2 回执 14:31 才贴，真实 0.6h 虚报 8 倍。
    流转时刻落基准双修（REVIEW-DUE 每周期恰触发一次=天然周期锚点）。
    返回 True=本轮新写（调用方据此持久化 runs）。
    """
    ts = time.strftime("%Y-%m-%d %H:%M:%S",
                       time.localtime(now if now is not None else time.time()))
    changed = v.get("reviewSince") != ts
    v["reviewSince"] = ts
    return changed


def _refresh_review_cycle(v: dict, last: dict | None) -> bool:
    """#215 W-B：审查轮内基准前移——reviewSince 落后于工单最新评论即前移到该时刻。

    W3 的残留盲区：返工/多轮审查发生在 S-审查 态内（状态机只前进，不再触发
    REVIEW-DUE 流转），基准停在首轮流转/首 echo 时刻——#215 窗口实测 #207 连续
    5 轮 echo「已等 16.1h→17.0h」而最近审查动静（T3 三轮报告 12:25:33）距 echo
    仅 0.1-0.6h，虚报 25 倍+，「审查积压待办」与「审查活跃推进」不可分辨。
    口径改为「审查停滞度」：工单有任何新评论（T3 报告/处置/回执/补充说明）即算
    审查有动静，基准前移；无新评论则时钟照走（真停滞如实累计）。
    无基准/基准损坏/缺评论/评论不新于基准 → 不动（首见落基准仍归
    _review_wait_note，不越权）。返回 True=基准有移动（调用方据此持久化 runs）。
    v3.41 #427 W1：基准前移时同步清除 dcAnnouncedAt（t281 F3 催办基准）——「同轮
    口径」复读标记的语义=自上次催办以来毫无变化；审查 Timeline 有任何新动静
    （T3 报告/处置/返工回执）后的首次等待播报是新状态非复读，回归全文首报
    （本窗 742 行实证：#422 返工重交付后的新周期首报若不清基准将被误标回声）。
    """
    if not last:
        return False
    raw = ((last.get("created_at") or "")[:19]).replace("T", " ")
    t = _parse_local_ts(raw)
    cur = _parse_local_ts(v.get("reviewSince") or "")
    if t is None or cur is None or t <= cur:
        return False
    v["reviewSince"] = raw
    v.pop("dcAnnouncedAt", None)  # #427 W1：新动静 → 催办基准重置（下轮等待=首报）
    return True


def _note_recovery(v: dict) -> int:
    """#187 E：recover 账目落痕——recoveries 计数 + recoveredAt 时间戳列表。

    #118/#125/#130 形态：recover 动作本身不进 history，窗口内「是否误续跑已交付单」
    只能靠「未交判定时刻 vs 回执时刻」间接推断，无法直证。落痕后元复盘可直接复算
    每次 recover 的时刻与次数。返回累计计数。
    """
    v["recoveries"] = v.get("recoveries", 0) + 1
    v.setdefault("recoveredAt", []).append(time.strftime("%Y-%m-%d %H:%M:%S"))
    v["status"] = "running"
    return v["recoveries"]


def comments_meta(nums: list[str]) -> dict:
    """最后评论时刻；'ERR'=查询失败（调用方不得当零评论处理）。"""
    meta = {}
    for n in nums:
        try:
            cs = api("GET", f"/repos/{REPO}/issues/{n}/comments?limit=50")
            meta[n] = cs[-1]["created_at"] if cs else ""
        except Exception:  # noqa: BLE001
            meta[n] = "ERR"
    return meta


def _fetch_last_comment(num: str) -> dict | None:
    """最新一条评论（无评论/查询失败→None，调用方按不触发处理——P5/B3 同口径）。"""
    try:
        cs = api("GET", f"/repos/{REPO}/issues/{num}/comments?limit=50")
        return cs[-1] if cs else None
    except Exception:  # noqa: BLE001
        return None


def _receipt_scan(num) -> tuple[dict | None, bool]:
    """#243 W-D 倒查 + #341 M-2 审查证据信号——同源一次拉取（limit=50）双产出：
    （倒查命中的交付回执, 该回执之后是否已贴 T3 预审报告）。

    新→旧走查：T3 报告/巡检预检头（patrol/precheck 自产、首行形态固定）属审查
    动静——跳过，其中 T3 报告头记 seen_report；#405 M-3：机器代笔 SESSION-HANDOFF
    （recover 自产留痕、MACHINE_HANDOFF_MARK 单源）同为自产动静——跳过不截停
    （#400 实证 2026-09-03：代笔刷屏 12 条后每轮走查首轮即撞代笔，其下回执永不
    可达=守卫自掩蔽固化；代笔是留痕非新状态，跳过不破坏「不越过非审查评论」
    保守性——调度席/工人评论照旧截停）；遇第一张非审查评论即截停：命中
    回执 → (回执, seen_report)（跳过的报告都在回执之后=审查证据已就绪）；
    不命中 → (None, False)（保守：不越过非审查评论，防「旧回执+新状态」误判
    已交付。#231 实证 2026-08-31 22:26 轮：最新评论 22:20 T3 报告掩蔽 22:07 回执
    →「进程死/未交——recover --execute」误报（#211 两轮同族第三例）；recover 守卫
    同此口径——守卫也被掩蔽则盲从即 #130 类误续跑）。
    无评论/查询失败 → (None, False)（同 _fetch_last_comment，调用方按不触发处理）。
    #341 M-2：已交付待审叫审行据 seen_report 把「api.py comments N 2 审查」过期
    建议改写为终裁提醒——回执后报告已贴，下一步是调度席终裁不是再叫一遍审
    （第十五窗实测 6 次叫审 5 次报告已贴 22-52 分钟，建议行全程空转）。
    """
    try:
        cs = api("GET", f"/repos/{REPO}/issues/{num}/comments?limit=50")
    except Exception:  # noqa: BLE001
        return None, False
    seen_report = False
    for c in reversed(cs or []):
        head = ((c.get("body") or "").strip().splitlines() or [""])[0]
        if REVIEW_REPORT_MARK in head or head.startswith("### 巡检预检") \
                or head.startswith(MACHINE_HANDOFF_MARK):
            seen_report = seen_report or (REVIEW_REPORT_MARK in head)
            continue  # 审查动静/自产留痕掩蔽回执——前翻（#405 M-3 增机器代笔）
        return (c if is_receipt(c.get("body") or "", int(num)) else None), seen_report
    return None, False


def _find_receipt_comment(num) -> dict | None:
    """#243 W-D：已交付判定改新→旧倒查——最新评论是审查动静（T3 预审报告/巡检
    预检，patrol/precheck 自产、首行形态固定）时继续前翻，遇交付回执即返回；
    遇任何其他评论（进展汇报/调度席裁决等）立即截停返回 None（保守：不越过
    非审查评论，防「旧回执+新状态」误判已交付）。实现委托 _receipt_scan
    （#341 M-2 起同一走查兼产审查证据信号，本函数语义与调用方零变化）。"""
    return _receipt_scan(num)[0]


def _report_on_record(num) -> bool:
    """#613 M-1：T3 证据在卷判定（跨人工评论前翻）——叫审建议尾专用。

    _receipt_scan 的 seen_report 信号有截停盲区：T3 报告贴出后调度席任何非审查
    评论（勘正/口径注记等）都让新→旧走查在那条截停，报告在下不可达 →
    seen_report=False → DEAD-CHECK「已交付待审」仍建议 `api.py comments N 2`
    审查，而证据早在卷（#578 实证 2026-09-11：T3 21:23:57 在卷，调度席勘正
    22:12:57 截停走查，22:45:04 叫审行仍空转指挥——#341 M-2「报告已贴改终裁
    提醒」校准被同族形态击穿）。本走查只伺叫审尾：新→旧越过非审查评论继续
    前翻，但 ①正文含 REWORK_ORDER_KW（调度席返工终裁令/受理 REWORK/REWORK
    回执——旧证据已作废或新交付待审）即 False；②命中交付回执（is_receipt，
    回执比任何已见报告新=新交付待审）即 False；③遇 T3 报告头即 True。
    回执检测语义零变化（REVIEW-DUE/recover 仍走 _receipt_scan 保守截停，
    #231/#227 防「旧回执+新状态」误判设计不动）。#634 P3：巡检预检头 continue
    不截停（_rework_wait_on_record 同款透明化——预检正文可能携 #621 M-1 ⑥ 行
    REWORK 文案，在顶截停会把「T3 在卷+预检⑥在顶」态误判 False → 尾巴退化
    叫审+DISPATCH-STALL 升级语失实）。查询失败 → False（宁叫审
    勿静默，与 _fetch_last_comment 失败按不触发处理同向）。"""
    try:
        cs = api("GET", f"/repos/{REPO}/issues/{num}/comments?limit=50")
    except Exception:  # noqa: BLE001
        return False
    for c in reversed(cs or []):
        body = c.get("body") or ""
        head = (body.strip().splitlines() or [""])[0]
        if head.startswith("### 巡检预检"):
            continue  # #634 P3：patrol 自产动静透明化（正文含 REWORK 文案不截停）
        if REVIEW_REPORT_MARK in head:
            return True
        if REWORK_ORDER_KW in body or is_receipt(body, int(num)):
            return False
    return False


def _rework_wait_on_record(num) -> bool:
    """#630 M-1：REWORK 终裁后「待 worker 重交付」态判定（叫审尾伴生第二信号）。

    只在 _report_on_record 返回 False 时短路调用（rpt_after=True 的「等终裁」态
    无需本判定，常规路径零额外拉取）。_report_on_record 对「REWORK 终裁令为最新
    审查相关评论」态返回 False（返工令=旧证据作废，口径正确），但叫审尾巴随之
    回归「api.py comments N 2 审查」——该态的真实等待是 worker 重交付而非审查
    （#583 实证 2026-09-12 15:45：REWORK-2 终裁 14:58 在手、T3 14:16 证据已用尽、
    worker 重交付被配额拖到 17:09，中间催办行仍建议叫审=空转指挥，#341 M-2
    同族新形态）。本走查判此态：新→旧 巡检预检头 continue 不截停（patrol 自产
    审查动静，正文可能含 REWORK 字样——#621 M-1 ⑥ 行「REWORK 重交付待复审重绑」
    文案，v3.57 在此误判 True 的复合态回归即 D3 实证）；T3 报告头 → False（等
    终裁，不是等重交付）；交付回执 → False（新交付待审，叫审正确——回执判定
    先于 REWORK 字样，REWORK 回执标题行不误判）；REWORK_ORDER_KW 非回执评论：
    含「受理」→ continue 不截停（调度席受理后于 worker 重交付，其下回执仍是
    在途待审的最新交付，v3.57 判 True 系 D3 复核纠错），不含 → True（终裁令为
    最新审查相关事件且无新回执）；其余评论（进展汇报等）不截停继续前翻。
    查询失败/零评论 → False（回落既有叫审口径，宁叫审勿静默零变化）。"""
    try:
        cs = api("GET", f"/repos/{REPO}/issues/{num}/comments?limit=50")
    except Exception:  # noqa: BLE001
        return False
    for c in reversed(cs or []):
        body = c.get("body") or ""
        head = (body.strip().splitlines() or [""])[0]
        if head.startswith("### 巡检预检"):
            continue  # #630 D3：patrol 自产动静透明化（正文含 REWORK 文案不截停）
        if REVIEW_REPORT_MARK in head:
            return False
        if is_receipt(body, int(num)):
            return False
        if REWORK_ORDER_KW in body:
            if "受理" in body:
                continue  # #630 D3：受理后于重交付，其下回执在途待审
            return True
    return False


def _receipt_on_record(num) -> tuple[dict | None, bool]:
    """#638 守卫①：回执在卷全卷倒查——新→旧跨「一切非回执评论」前翻，命中交付
    回执即返回 (回执, True)；全卷无回执 → (None, True)；查询失败 → (None, False)。

    与 _receipt_scan（保守截停：不越过非审查评论，防「旧回执+新状态」误判）的
    分工：recover 续跑守卫与 DEAD-CHECK 未交分支兜底的 fail-closed 方向是
    「宁误报勿误续跑」——#585 实证 2026-09-12 23:27 调度席勘正（非审查非回执
    夹层）截停保守走查 → recover 回执守卫未命中 → 23:47 recover --execute 误续跑
    已交付单（机器代笔 SESSION-HANDOFF 留痕；#392 口径：结果歪打正着不开脱机制
    缺陷）。本走查对勘正/终裁/受理/进展汇报等一切夹层透明，只认回执；patrol/T3
    自产动静（巡检预检/机器代笔/T3 报告头）显式跳过（is_receipt 的 T3 豁免只锚
    前 200 字窗口，头部跳过双保险防自产正文早段引述回执误命中）。
    REWORK 令不截停（语义=回执在卷即不续跑，无论其后有无返工指令——返工态的
    重交付重派由调度席驱动（#630 M-1 叫审尾口径），recover 对该态的盲续正是
    #585 机制缺陷家族：机器越过后置勘正注盲续旧会话；DEAD-CHECK 兜底分支以
    _rework_wait_on_record 区分该态给准尾巴，不依赖 recover 盲续）。全卷无回执
    → (None, True)：验收③「真无回执态照常续跑」的合法通道（防把真死单也堵死）。
    """
    try:
        cs = api("GET", f"/repos/{REPO}/issues/{num}/comments?limit=50")
    except Exception:  # noqa: BLE001
        return None, False
    for c in reversed(cs or []):
        body = c.get("body") or ""
        head = (body.strip().splitlines() or [""])[0]
        if head.startswith("### 巡检预检") or head.startswith(MACHINE_HANDOFF_MARK) \
                or REVIEW_REPORT_MARK in head:
            continue  # patrol/T3 自产动静透明化（#634 P3 同款头部判定）
        if is_receipt(body, int(num)):
            return c, True
    return None, True


def _stuck_label_flow(num: str, state: str) -> str:
    """#638 守卫②：交付回执在卷而标签滞留交付中态（S-执行中/S-排队）→ 补流转
    S-审查（只前进，同 REVIEW-DUE 流转语义）。返回动作尾巴；非交付中态返回空串；
    流转失败不抛（返回人工提示尾巴，守卫主语义不受影响）。

    打标通路补全——REVIEW-DUE 判据=最新评论命中回执（detect_review_due
    comments_fetch 无倒查），T3 报告/调度席勘正夹层一压顶即永久错过流转（#585
    实证：回执 20:46 标签滞留 S-执行中，T3 21:09 压顶后 REVIEW-DUE 对该单结构性
    失明，标签无人再流转 → 23:47 recover 侧 HOLD_LABELS 守卫同因失明）。S-返工
    不动：REWORK 重交付回执的叫审/流转由 REVIEW-DUE #495 M-2 域内通路接管，
    本流转只补「已交付而打标通路漏转」缺口。"""
    if state not in REVIEW_DUE_STATES:
        return ""
    try:
        set_state_label(num, REVIEW_LABEL)
    except Exception as exc:  # noqa: BLE001 — 流转失败不阻断守卫
        return f"；标签补流转失败({exc!r})——请调度席手工贴 {REVIEW_LABEL}"
    return f"；标签滞留补流转 {state} → {REVIEW_LABEL}（#638 ②打标通路补全）"


def _dc_nag_tail(num: str, report_after: bool, *,
                 stall_h: float | None = None,
                 repeat: bool = False,
                 rework_wait: bool = False) -> str:
    """#341 M-2：已交付待审叫审行的建议尾巴——审查证据未就绪照旧给取证命令；
    回执后已贴 T3 报告=证据包已就绪，改写为终裁提醒（再建议「审查」属空转指挥：
    审查会话产出已上板，卡的是调度席终裁动作）。

    #427 W1：等终裁复读回声化+停滞升级——非首见（dcAnnouncedAt 基准已在，
    repeat=True）且停滞 <DC_STALL_ESCALATE_H 时终裁提醒附「（同首轮口径，限频
    重报）」固定语（ECHO_REPEAT_MARKS 既有标记）：纯复读 gate 轮据此判 evt=False
    不烧触发预算（同 v3.39 M-2 对 SPAWN-GATED/未交复读的消化，「已交付待审」族
    本窗实测 8/14 事件轮漏配）；停滞 ≥DC_STALL_ESCALATE_H 改 DISPATCH-STALL
    升级语（无固定语=恢复计事件，升级轮按 DC_REANNOUNCE_H 节拍重复属报警语义）。
    首见（repeat=False）文案零变化。

    #448 M-1：证据未就绪路径（回执已贴、T3 预审未跑）补齐同款双守卫——v3.41 只
    覆盖「T3 已贴待终裁」态，本态裸奔（#427 窗 8/14 事件轮漏配的残余半边）：2026-09-04
    27 窗实测 #432 REWORK-1 回执 12:44 后 T3 二审 18:20 才跑，5.6h 内 3 轮叫审行
    （13:27/15:27/17:47）行间唯一差异=「已等 X.Xh」数字增长，无固定语→echo_only
    判不出→全计 evt=True，单票烧掉本窗 15 个触发事件中的 3 个（20%）；且该态
    升级通路为空（DISPATCH-STALL 只认 report_after=True），调度席迟跑审查无升级。
    对称处理：①复读（repeat=True）附「（同首轮口径，限频重报）」→ 纯复读轮
    evt=False；②停滞 ≥DC_STALL_ESCALATE_H 改 DISPATCH-STALL 升级语（无固定语，
    计事件=真升级信号；审查动作停滞与终裁停滞同阈值同语义）。

    #630 M-1：rework_wait=True（仅 report_after=False 时由调用方传入）改写为
    「REWORK 终裁后待重交付」尾巴——该态卡的是调度席重派 worker 不是审查动作，
    建议叫审属空转指挥（#583 15:45 实证）；复读固定语与 DISPATCH-STALL 升级
    双守卫同款对称，查询失败时调用方传 False 回落叫审口径。"""
    if rework_wait and not report_after:
        if stall_h is not None and stall_h >= DC_STALL_ESCALATE_H:
            return (f"REWORK 终裁已贴——待重派 worker 重交付已超 "
                    f"{DC_STALL_ESCALATE_H:.0f}h"
                    "（DISPATCH-STALL：限频重报多次无重交付动作——请调度席过问）")
        tail = "REWORK 终裁已贴——待调度席重派 worker 重交付（勿重叫审：T3 证据已用尽）"
        if repeat:
            tail += "（同首轮口径，限频重报）"
        return tail
    if not report_after:
        if stall_h is not None and stall_h >= DC_STALL_ESCALATE_H:
            return (f"`api.py comments {num} 2` 审查——T3 预审未跑已超 "
                    f"{DC_STALL_ESCALATE_H:.0f}h"
                    "（DISPATCH-STALL：限频重报多次无审查动作——请调度席/协调人过问）")
        tail = f"`api.py comments {num} 2` 审查"
        if repeat:
            tail += "（同首轮口径，限频重报）"
        return tail
    if stall_h is not None and stall_h >= DC_STALL_ESCALATE_H:
        return (f"T3 报告已贴——待调度席终裁已超 {DC_STALL_ESCALATE_H:.0f}h"
                "（DISPATCH-STALL：限频重报多次无终裁动作——请调度席/协调人过问）")
    tail = "T3 报告已贴——待调度席终裁"
    if repeat:
        tail += "（同首轮口径，限频重报）"
    return tail


def _spawn_fail_note(ret) -> str:
    """#405 M-1：spawn 失败原因提取——[REFUSE]/[provider] 行（峰时停派/额度耗尽
    等守卫拒绝，spawn 打在 stdout）优先，其次首个非空 stdout 行，再次 stderr 尾，
    全空兜底 rc（#400 实证：cmd_recover 只回显 stderr，「spawn 失败(rc=4)：」空因，
    真相（峰时停派 11 连拒）只在 heartbeat 不可达）。"""
    out = (getattr(ret, "stdout", "") or "").splitlines()
    for ln in out:
        s = ln.strip()
        if s.startswith(("[REFUSE]", "[provider]")):
            return s[:160]
    for ln in out:
        s = ln.strip()
        if s:
            return s[:160]
    err = (getattr(ret, "stderr", "") or "").strip()
    return err[-160:] if err else f"rc={getattr(ret, 'returncode', '?')}（无输出）"


def _dc_dead_line(num, v, prev_summaries: list[str] | None = None) -> str:
    """#405 M-1：DEAD-CHECK「进程死/未交」行构造（原 :3060 裸 append 抽出）。

    ①真实状态：recover 自动续跑被 spawn 守卫拒绝（峰时停派/额度耗尽等）期间，
    runs 落 recoverFailStreak/recoverFailNote（cmd_recover 失败路径写、成功清除），
    行文改「recover 自动续跑已连续被拒 N 轮（原因）——恢复后自动重试，无需人工」
    （改前 gate 行持续误导「查评论…recover --execute」而 recover 其实在跑且被拒，
    11 轮零真相）。②复读压缩（_hold_echo 同机制第六次推广）：同单同文复读首见
    全文、复读压缩为键+「同首轮全文，已连续复读 N 轮」（键=「DEAD-CHECK #N（
    进程死/未交——<变体>」，全文行与压缩行均含；变体（查评论⇄recover）变=键变
    断档回全文；被拒次数/原因为活值随压缩行携带不断档）。压缩行含「（同首轮全文」
    标记 → ECHO_REPEAT_MARKS 表可判 evt（#405 M-2）。prev_summaries 口径同
    _hold_echo（gate 同源连扫防 housekeep 交错断档）。"""
    fails = int((v or {}).get("recoverFailStreak") or 0)
    note = ((v or {}).get("recoverFailNote") or "").strip()
    if fails:
        key = f"DEAD-CHECK #{num}（进程死/未交——recover"
        full = (f"{key} 自动续跑已连续被拒 {fails} 轮（{note}）"
                "，恢复后自动重试，无需人工）")
    else:
        key = f"DEAD-CHECK #{num}（进程死/未交——查评论"
        full = f"{key}，无报告则 recover --execute）"
    if prev_summaries is None:
        prev_summaries = _recent_gate_summaries()
    streak = 0
    for prev in reversed(prev_summaries):
        if key in prev:
            streak += 1
        else:
            break
    if not streak:
        return full
    if fails:
        return (f"{key} 仍被拒（同首轮全文，已连续复读 {streak + 1} 轮；"
                f"累计 {fails} 轮：{note}）")
    return f"{key}，无报告则 recover --execute（同首轮全文，已连续复读 {streak + 1} 轮）"


def _num_ctx(num: int) -> re.Pattern[str]:
    r"""本单号语境：「工单 #N / 工单#N / 工单 N / 工单N / #N」；尾随 (?!\d) 防 #N 命中 #N0。

    不用票面字面 `#\d+`（任意单号）：不绑定本单会让 #902 的回执误触 #901，
    回归 #130「跨单回执号不误触」守卫。
    """
    return re.compile(rf"(?:工单\s*#?|#){num}(?!\d)")


def is_receipt(body: str, num: int) -> bool:
    """#142：该单最新评论前 200 字符窗口是否为交付回执（替代 #130 精确标题匹配）。

    命中 = 交付关键词（交付/回执）与本单号语境同现于前 200 字符；仅「回执」无
    「交付」字样时须为标题行（## …回执），排除协调人散文提及。宁可漏判（gate
    DEAD-CHECK 兜底），不可误判（把普通评论当交付）。
    #153 A：单号语境缺失时回退标题行 T<N> 形态（「## T150 交付回执」），仍守
    保守优先——散文分支名 t<N>- 非标题行不可触，跨单号（#151 对 150）不误触。
    #195 A1：T3 预审报告头豁免——预审报告引用回执原文（「工单 #N …交付回执」），
    不豁免会把审查产出误判成交付、甚至把预审席的话当新交付。
    #227 W-D：豁免收窄为标题行级——REWORK 回执正文引用「对审：T3 预审报告」不再
    连坐豁免（#211 19:14:01 REWORK 回执整段被豁免 → 19:22/19:35 两轮「进程死/未交
    ——recover --execute」误报，已交付单险被续跑）；报告豁免只看首行是否 T3 报告头。
    #605 M-1：交付关键词走 DELIVERY_KW_RE 否定语守卫——「未交付」等否定语境不再
    判真（#578 实证：调度席暂停评论首行「前序产物未交付」+正文 #578 → 误判成交付
    回执；窗内另有干净「交付」出现仍判真，不因单处否定连坐漏判）。
    """
    head = (body or "").strip()[:200]
    if not head:
        return False
    first_line = head.splitlines()[0]
    t3_head = REVIEW_REPORT_MARK in first_line  # #227 W-D：豁免只锚标题行
    if _num_ctx(num).search(head):
        if DELIVERY_KW_RE.search(head) and not t3_head:
            return True
        return bool(RECEIPT_HEADING_RE.match(first_line))
    return not t3_head and bool(_tnum_heading_re(num).match(first_line))


def detect_review_due(board: dict, runs: dict, *, comments_fetch=_fetch_last_comment,
                      alive_fn=None) -> list[str]:
    """#130 A（#142 放宽）：REVIEW-DUE 检测——open + 交付中标签（S-执行中/S-排队，
    #187 C）+ 最新评论命中交付回执窗口模式（is_receipt）+ runs pid 确认死。

    状态机只前进：HOLD/未标 不再触发（流转后由既有 DEAD-CHECK 接管）；
    pid 活或查询失败（None）不触发；无 runs 条目无 pid 可判死，不触发。
    #256 W-B 例外：runs 落有 labelHeld="S-审查" 注记（spawn 打标被 R2 只前进守卫
    持有=调度席向审查中单派 REWORK 会话）时，S-审查 也纳入扫描域——重交付+pid 死
    +最新评论命中回执 → 重新叫审（预检+流转行，触发后 gate 清注记保一次性）。
    #341 M-1：S-审查 整域纳入（W-B 例外升级为超集）——REWORK 经原会话续跑修复时
    不经 spawn、无 labelHeld，单据停留 S-审查 即成扫描盲区（#242 实证 2026-09-01
    02:51 回执全静默 03:08 手工直跑；#318 第二例 2026-09-02 08:10:31 REWORK-2 回执
    全静默 08:23:41 手工直跑）。一次性闸防域内重报：触发时把最新评论 id 记入
    runs[n]["recallReceiptId"]，同 id 不重报（终裁/T3 报告/新回执贴出后 id 变化
    自动再武装）；回执评论缺 id（测试桩/异常数据）不记不闸——宁可重报不静默吞。
    #495 M-2：S-返工 整域纳入（同族第三型盲区）——spawn --rework 把单据打 S-返工
    （Gitea timeline 实证 #473 2026-09-05 08:40:34 S-审查→S-返工），而 S-返工 不在
    本域 → REWORK 重交付回执+pid 死对 gate 结构性不可见，直到调度席手工把标签
    掰回 S-审查（#473 实录：REWORK 回执 08:56:55，pid 死后 09:04/09:09/09:18/09:24
    四轮静默（离线复算 detect 对 S-返工+回执+死 pid 返回 []），调度席 09:30:59
    手工改标签后才在 09:43:55 触发——叫审延迟 47min 全部悬在人工兜底上）。
    实证 #242（2026-09-01）：REWORK 回执 02:51 贴出后 03:05/03:26 两轮 gate 全静默
    （REVIEW-DUE 扫描域无此单+DEAD-CHECK 静默窗被新回执刷新），03:08 靠调度席
    手工直跑预检接管——REWORK 重交付在 patrol 侧无任何自动回诊路径。
    """
    check_alive = alive_fn or pid_alive
    due: list[str] = []
    for n, v in runs.items():
        info = board.get(n)
        if not info or info.get("closed"):
            continue
        if info.get("state") not in REVIEW_DUE_STATES \
                and info.get("state") not in ("S-审查", "S-返工"):  # #341 M-1/#495 M-2 整域
            continue
        if v.get("status") != "running":
            continue
        if check_alive(v.get("pid"), v.get("startedAt")) is not False:
            continue
        last = comments_fetch(n)
        if not last or not is_receipt(last.get("body") or "", int(n)):
            continue
        if info.get("state") in ("S-审查", "S-返工"):  # #341 M-1+#495 M-2：一次性闸
            rid = last.get("id")  # 流转后离开本域；幂等留守须防每轮重报
            if rid is not None:
                if v.get("recallReceiptId") == rid:
                    continue
                v["recallReceiptId"] = rid  # 触发即记；调用方随 review_marked 持久化
        due.append(n)
    return due


def set_state_label(num: str, state: str) -> None:
    """整组重写 S-标签（保留非 S- 标签）；与 spawn._set_state_label 同语义，独立实现
    以满足「spawn.py 零改动」约束。"""
    labels = api("GET", f"/repos/{REPO}/labels?limit=100")
    ids = {lb["name"]: lb["id"] for lb in labels}
    cur = api("GET", f"/repos/{REPO}/issues/{num}")
    names = [lb["name"] if isinstance(lb, dict) else lb for lb in cur["labels"]]
    keep = [ids[n] for n in names if not n.startswith("S-") and n in ids]
    if state in ids:
        keep.append(ids[state])
    api("PUT", f"/repos/{REPO}/issues/{num}/labels", {"labels": keep})


# #195 A1：工单卡「元信息」节行首 T<N> 难度解析——近月工单普遍未挂 T 标签（实测
# 2026-08-30 最近 36/50 单无 T 标签），标签-only 口径会让两段式建议成死代码。
# 行首锚定+标点收尾：正文叙述「T2/T3 级工单」类不误命中。
TIER_META_RE = re.compile(r"(?m)^T([0-3])\s*[；;，,：:]")


def issue_tier(num: str, label_tier: str = "") -> str:
    """工单难度单查：T 标签优先，缺标签回退工单卡「元信息」节行首 T<N> 解析。
    仅 REVIEW-DUE 候选调用（每轮至多几单，单查 API 开销可忽略）；查询失败返回
    空串不阻断流转。"""
    if label_tier in ("T0", "T1", "T2", "T3"):
        return label_tier
    try:
        iss = api("GET", f"/repos/{REPO}/issues/{num}")
    except Exception:  # noqa: BLE001 — 查询失败不阻断流转
        return ""
    m = TIER_META_RE.search(iss.get("body") or "")
    return f"T{m.group(1)}" if m else ""


def transition_review(num: str, meta: dict | None = None,
                      held: bool = False, recall: bool = False,
                      state: str = "") -> str:
    """REVIEW-DUE 流转：S-执行中 → S-审查。返回动作行（失败不抛，转人工提示）。
    #195 E1（E 卡重构）：分流建议按内容门控链级渲染（meta=precheck.run_precheck 的
    out 元数据）——全链→建议 T3 预审；中链→主对话顺带审；免→直过+10% 抽检。
    内容信号自动升级不问标签（红队 A4：标签由受益方贴）。
    #256 W-B：held=True（REWORK 重交付，labelHeld 持有注记）时标签本就是 S-审查
    （重贴幂等），动作行如实写「维持」不写「已流转」。
    #341 M-1：recall=True（S-审查 域内补扫，无 labelHeld 打标通路）同为重贴幂等，
    动作行写「回诊」如实区分于 spawn 打标形态——不假称打标持有。
    #495 M-2：state="S-返工"（触发时点标签仍是 S-返工，M-2 域内直达新形态）——
    动作行写「S-返工 → S-审查」如实反映标签变化，不假称「维持」。"""
    meta = meta or {}
    chain = meta.get("chain", "")
    if chain == "全链":
        sig = "、".join(meta.get("chain_signals") or []) or "tier=T3"
        hint = (f"；建议 T3 预审：`spawn.py review {num}`（E1 全链：{sig}——"
                f"fresh 席证据包，调度席只终裁）")
    elif chain == "中链":
        hint = "；中链：主对话顺带审（precheck+六项快审，不派 T3）"
    elif chain == "免":
        if meta.get("red"):
            hint = "；免裁决链但预检有红项——调度席过目后再收口"
        elif meta.get("diff_lines", 0) >= 50:
            hint = "；免裁决链但 diff≥50 行——主对话快审后收口（事后 10% 抽检）"
        else:
            hint = "；免裁决直过（precheck 全绿+diff<50 行；事后 10% 抽检）"
    else:
        hint = ""
    try:
        set_state_label(num, REVIEW_LABEL)
        if held:
            if state == "S-返工":  # #495 M-2：M-2 域内直达——标签真变化，不写「维持」
                verb = "S-返工 → S-审查——REWORK 重交付叫审（labelHeld 持有，#495 M-2 域内直达）"
            else:
                verb = "维持 S-审查——REWORK 重交付（spawn 打标被只前进守卫持有，重新叫审）"
        elif recall:  # #341 M-1：S-审查 域内补扫（无打标通路，#318 形态）
            if state == "S-返工":  # #495 M-2：同上，标签真变化
                verb = "S-返工 → S-审查——REWORK 重交付回诊（S-返工 域内补扫，#495 M-2）"
            else:
                verb = "维持 S-审查——REWORK 重交付回诊（无打标通路，S-审查 域内补扫）"
        else:
            verb = f"已流转 {REVIEW_LABEL}"
        return (f"REVIEW-DUE #{num}（最新评论命中交付回执+pid 死 → {verb}）" + hint)
    except Exception as exc:  # noqa: BLE001 — 流转失败不阻断其余巡检
        return (f"REVIEW-DUE #{num}（回执+pid 死）；标签流转失败({exc!r})"
                f"——请调度席手工贴 {REVIEW_LABEL}" + hint)


def reconcile_runs(board: dict | None = None) -> tuple[int, str]:
    """#130 C：runs 终态对账——issue closed 且 S-已合/S-废单 且 pid 死 → 终态。

    幂等：已是对应终态即跳过；zombie-cleaned 等人工态不覆盖；pid 活/未知不动。
    返回（修正条数, 紧凑明细串）。gate 的 closed+running→merged 静默修正不辨
    S-废单，这里按终态标签纠正（merged→aborted 亦属对账）。

    #153 C 反向收口：issue 仍 open 但已贴终态标签（调度席复核结论）且 runs 已终态、
    pid 死 → 补关 issue（#117/#118「已合漏关」实测形态——看板口径失真+对账永远
    跳过）。同守卫：pid 活/未知不动；PATCH 失败只报警不阻断，下轮重试（幂等）。

    #376 M-1 明细落史：第十九窗实测「修正 N 条」只进计数、明细 print 即逝
    （history/heartbeat 均不落痕，事后只能快照 diff 反推 #320-review 等 4 条目）——
    现每条修正同步记「#n→终态」，housekeep 汇总行携明细进 history 落痕。
    """
    board = board if board is not None else board_state()
    runs = load_runs()
    changed = 0
    details: list[str] = []  # #376 M-1：紧凑明细（#n→终态），随汇总行落痕
    for n, v in runs.items():
        if n.endswith("-review"):
            # #243 W-A：审查席条目对账——board 只收 issue 号，`<n>-review` key 查
            # 不到 board 恒 continue，211-review 起 13 条 running 陈态在 8 轮
            # 「无需修正」中全部漏过（2026-08-31 窗口实测）。issue 已关+终态标签+
            # 席 pid 死 → 席随主单终态；issue open（审查进行中）与 pid 活不动。
            info = board.get(n[: -len("-review")])
            final = FINAL_LABEL_STATUS.get((info or {}).get("state", ""))
            if (info and info.get("closed") and final is not None
                    and pid_alive(v.get("pid"), v.get("startedAt")) is False):
                if v.get("status") == "running":
                    v["status"] = final
                    v["closedAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
                    changed += 1
                    details.append(f"#{n}→{final}")
                    print(f"[RECONCILE] #{n} 主单 {info.get('state')} + pid 死 → status={final}")
                if v.get("status") == final and v.get("turnStatus") == "running":
                    # #613 M-2：终态席条目 turnStatus=running 死账清理——status 已
                    # 对账 merged 而 turnStatus 残留 running（473-review/578-review
                    # 实证：gate 扫描域外无行为影响、纯台账失真，上窗记观察项后
                    # 本窗复发成家族），pid 死+主单关单+终态标签同守卫下归位 done。
                    v["turnStatus"] = "done"
                    changed += 1
                    details.append(f"#{n}→turnStatus done")
                    print(f"[RECONCILE] #{n} status={final} + turnStatus 残留 running → done（死账清理）")
            continue
        info = board.get(n)
        if not info:
            # #321 M-2：board 查无此号的 running 陈键隔离——「951」键三连窗实证
            # （#314 §6.1 观察、#321 窗口复核仍在：running/pid="123"/startedAt
            # 2026-08-30，t295 自检漏沙箱事故夹具残留，v3.22 I-1 有档）；旧码
            # 直接 continue 永不清理。隔离守卫（防部分拉取/手误误伤，五条全满足
            # 才动）：数字键+board 规模正常（≥50，board_state 分页拉全后实测
            # 300+）+running+pid 死（三态 False，活/未知不动）+startedAt>24h。
            # zombie-cleaned 属人工态（本函数幂等跳过），落痕后不再复发。
            started = _parse_local_ts(v.get("startedAt") or "")
            if (n.isdigit() and len(board) >= 50
                    and v.get("status") == "running"
                    and started is not None
                    and time.time() - started > 24 * 3600
                    and pid_alive(v.get("pid"), v.get("startedAt")) is False):
                v["status"] = "zombie-cleaned"
                v["closedAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
                changed += 1
                details.append(f"#{n}→zombie-cleaned")
                print(f"[RECONCILE] #{n} issue 不存在+pid 死+running>24h → status=zombie-cleaned（陈键隔离）")
            continue
        final = FINAL_LABEL_STATUS.get(info.get("state", ""))
        if final is None:
            continue
        if not info.get("closed"):
            if v.get("status") == final and pid_alive(v.get("pid"), v.get("startedAt")) is False:
                try:
                    api("PATCH", f"/repos/{REPO}/issues/{n}", {"state": "closed"})
                except Exception as exc:  # noqa: BLE001 — 补关失败不阻断其余对账
                    print(f"[WARN] #{n} 补关失败({exc!r})——下轮重试")
                    continue
                changed += 1
                details.append(f"#{n}→补关")
                print(f"[RECONCILE] #{n} open+{info.get('state')}+pid 死 → issue 补关（漏点收口）")
            continue
        if v.get("status") == final:
            continue
        if v.get("status") not in ("running", "merged", "aborted"):
            continue
        if pid_alive(v.get("pid"), v.get("startedAt")) is not False:
            continue
        v["status"] = final
        v["closedAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
        changed += 1
        details.append(f"#{n}→{final}")
        print(f"[RECONCILE] #{n} {info.get('state')} + pid 死 → status={final}")
    if changed:
        save_runs_atomic(runs)
    return changed, "、".join(details)


def backfill_session_ids(runs: dict) -> int:
    """C1/C2：sessionId 为空且日志存在 → 解析回填（app-server 取首行 created/resumed；
    env 取 final JSON）。修复返工 --resume 记忆链。"""
    n_filled = 0
    for n, v in runs.items():
        if v.get("sessionId"):
            continue
        log = Path(v.get("log", ""))
        if not log.exists():
            continue
        try:
            text = log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        sid = None
        m = re.search(r"session (?:created|resumed): (sess_[0-9a-f-]+)", text)
        if m:
            sid = m.group(1)
        else:
            m = re.search(r'"sessionId":\s*"(sess_[0-9a-f-]+)"', text)
            sid = m.group(1) if m else None
        if sid:
            v["sessionId"] = sid
            n_filled += 1
    # #718 M-1：不再就地 save_runs_atomic——调用方（cmd_gate）改 merge_save_runs_atomic
    # 统一落账；本函数收到的是轮首陈旧快照，整体回写会把窗口期并发写入滚回
    # （650/663-review done 证据丢失、644-review 条目被删实锤）
    return n_filled


GAP_STALL_MIN = 40  # #265 W-C：与上一条 history 间隔 ≥ 此值（2×20min 节拍）视为巡检断档


def _log_history(cmd: str, summary: str, *, now: float | None = None,
                 event: bool | None = None) -> None:
    """巡检历史落盘（元复盘的原料）。#187 D：截断 200→2000——窗口实测 3/8 动作轮被
    200 上限拦腰截断（SPAWN-READY 尾部/排队时长证据丢失），全史另有 5 轮同形态。
    #247 W-A：每行落 "v"=写入时 patrol 版本——merge→生效的部署滞后窗内新旧版本
    行为混流（v3.11 合入后 3 轮仍按 v3.10 复读叫审），复盘靠文本形态反推不可持续，
    行级版本直读（多出的键对 summary!=no-action 事件口径零影响）。
    #265 W-C：与上一条 history 间隔 ≥GAP_STALL_MIN 分钟时 summary 头部落
    「[GAP] 巡检断档 Nmin（上一轮 ts）」——巡检停摆从「history 无痕、复盘法证反推」
    变一等公民事件（2026-09-01 窗口 07:47:45→08:29:05 断档 41.3min：#265 原始会话
    死亡 ~40min 无人接管、#262-264 排队等席 0.8h、叫审延迟拉到 28.3min，均零落痕）。
    断档段使 no-action 轮也计入动作轮事件口径（_is_action_rec）——断档即事件，设计内；
    空史/上一轮 ts 损坏不标注（fail-open）；now 可注入供自检（缺省取当前时刻）。
    #392 M-2：每行落 "evt"=结构化事件标记（复盘事件判定的写入时真值）——event 形参
    显式给定（零新信息轮传 False：gate 可解释静默复读/precheck 去重跳过）；缺省按
    既有 summary 口径计算（_is_action_rec）=既有调用方落痕结果逐字节不变；[GAP]
    断档恒 True（断档即事件）。旧记录无 evt 键，消费端缺字段走 legacy 口径，
    同文件混读兼容。"""
    ts = time.time() if now is None else now
    prev_ts: float | None = None
    for _, rec in reversed(_read_history_entries()):
        if rec:
            prev_ts = _parse_local_ts((rec or {}).get("ts") or "")
            break
    gap = prev_ts is not None and (ts - prev_ts) >= GAP_STALL_MIN * 60
    if gap:
        summary = (f"[GAP] 巡检断档 {int(round((ts - prev_ts) / 60))}min"
                   f"（上一轮 {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(prev_ts))}）"
                   f"; {summary}")
    evt = True if gap else (
        _is_action_rec({"summary": summary}) if event is None else bool(event))
    try:
        with HISTORY.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)),
                                 "cmd": cmd, "summary": summary[:2000],
                                 "v": __version__, "evt": evt},
                                ensure_ascii=False) + "\n")
    except OSError:
        pass


# v3.25 M-1：纯内务轮前缀豁免表——这三个 tag 打头的轮次（终态对账/账本快照/配额
# 探测播报）不改变任何工单命运，计入复盘事件等于让静夜内务燃烧触发预算（#312
# 窗口实测：02:07 触发计数 22 中 6 轮为内务，全文件 87/261=33%）。显式列举而非
# 泛 "[" 前缀：[GAP] 断档必须照计（断档即事件，:1357 设计口径）；未来新 tag 未
# 入表前照计事件（宁可多触发——时间路径本就兜底，漏触发才是不可逆损失）。
# v3.29 #338 入表第四员 [WAIVERS]：豁免表每轮审计段（_emit_gate 注入）同为
# 零工单命运内务——表非空期间若计事件轮，每个 no-action 轮都会触发 META-REVIEW
# 预算（审计行自己的反噬，故随批入表）。
HOUSEKEEP_LEAD_TAGS = ("[RECONCILE]", "[SNAPSHOT]", "[QUOTA]", "[WAIVERS]")

# #392 M-2：可解释静默族行前缀——全动作均为这些前缀打头的 gate 轮是「零新信息」
# 复读（SPAWN-GATED/SPAWN-DEFERRED/SPAWN-HELD 三族，首见全文行与压缩连计行同前缀，
# 机械前缀判定零形态匹配），evt=False 不计复盘事件。HOLD 首现含完整建议块、QUOTA
# 首报即真实池态，均不入表照计。审计面不变：行照落 history 原文，digest/连计
# （_recent_gate_summaries 走 summary 原文）零变化。
ECHO_ONLY_LEADS = ("SPAWN-GATED:", "SPAWN-DEFERRED:", "SPAWN-HELD:")

# #405 M-2：复读压缩行固定语标记——四族既有压缩器（_hold_echo/_deferred_echo/
# spawn_gated_line/deploy_stale_check/_quota_repeat_suffix）的压缩行均内嵌其一，
# 首见全文行必不含。_emit_gate echo_only 判定「全动作 ∈ ECHO_ONLY_LEADS 前缀 ∨
# 含本表标记」——压缩复读行=零新信息（首见轮已计过事件），机械子串判定零形态
# 匹配（#211 教训口径）；#392 观察项③同窗收口：QUOTA-DEPLETED 复读行携
# _quota_repeat_suffix 后缀即可区分首报/复读，不再依赖前缀穷举。文案改动须同步
# 本表（新增压缩器时把其固定语入表），漏入表方向=复读照计事件（宁多触发）。
# v3.41 #427 W1 入第五员：_dc_nag_tail 等终裁复读行携「（同首轮口径，限频重报）」。
ECHO_REPEAT_MARKS = ("（同首轮全文", "（同首轮口径", "（同首轮，", "（同上轮，已连续")


def _is_action_rec(rec: object) -> bool:
    """#147 A 事件口径（v3.25 M-1 收口）：该 history 条目是否复盘事件轮。

    旧口径 `summary != "no-action"` 把纯内务轮与空 summary 一并计入：内务轮
    （[RECONCILE]/[SNAPSHOT]/[QUOTA] 打头）每 ~20min 必然发生，静夜也会把事件
    计数推过阈值，META-REVIEW 被内务轮误触发（#312 任务二 W3）。现口径：无
    summary / no-action / 内务前缀（v3.29 #338 增 [WAIVERS] 豁免表审计段）→
    非事件；其余（含 [GAP] 断档轮）→ 事件。
    #338：携带 [WAIVERS] 审计段的轮次先剥段再判定——审计段不掩盖真动作
    （`[WAIVERS] …; X` 仍是事件轮；否则豁免表非空期间的每个动作轮都被打头
    前缀吞掉，META-REVIEW 漏触发——漏触发才是不可逆损失，v3.25 M-1 同令）。
    #392 M-2：记录带结构化 "evt" 键（v3.38 起写入时真值）→ 直接采信，本谓词
    的 summary 形态判定仅用于缺字段的旧记录（同文件混读兼容）。
    """
    if isinstance(rec, dict) and rec.get("evt") is not None:
        return bool(rec["evt"])
    try:
        s = (rec.get("summary") or "").strip()
    except AttributeError:
        return False
    if s.startswith("[WAIVERS] "):
        parts = s.split("; ", 1)
        s = parts[1].strip() if len(parts) == 2 else ""
    return bool(s) and s != "no-action" and not s.startswith(HOUSEKEEP_LEAD_TAGS)


def _recent_gate_summaries(limit: int | None = None) -> list[str]:
    """history gate 轮 summary 全量（时序）；显式传 limit 时截尾部 limit 个。

    v3.32 先滤后切（#351 W4）除掉了 gate/housekeep 1:1 交错的稀释，但保留的
    [-50:] 截尾上限在长挂卡场景再度饱和——第十七窗实测（#358，2026-09-02
    19:02:36 与 19:07:12）两轮同显「已连续 51 轮」而真值 59/60（SPAWN-GATED #303
    自 08:26 起连挂，双轨 gate :04×:07 双相位下每 20min 增 2 轮，数小时越限）。
    #358 M-1：默认去截尾取真值——连计扫描（首不匹配即断）与截尾域无关，
    _read_history_entries 本就整读文件，全量域零额外成本；五处行键连计
    （spawn_gated_line/_hold_echo/_deferred_echo/deploy_stale_check/
    _pool_unstable_echo）共用本单源，显式传 limit 的调用与配额族四处口径零变化。
    #560 M-1：再滤 GATE-DEDUP 前缀轮——#524 M-2 起防重入跳过轮 cmd 同为 "gate"，
    双相位稳态下动作轮与跳过轮严格交错（每 ~20min 一对），首不匹配即断的连计
    扫描在跳过轮恒断档：全部行键压缩器结构性失效（2026-09-07 窗实测 07:44→
    09:45 六轮 QUOTA-DEPLETED 逐字同文零压缩，「（同上轮，已连续」全史末次触发
    停在 2026-09-04 17:47——早于 GATE-DEDUP 首现 2026-09-06 04:47）。跳过轮
    summary 只含 GATE-DEDUP 固定语、永不含任何行键，滤除只修复断档不改任何
    判定面（消费方全是找行键的连计/any-match 扫描）。"""
    sums = [(rec or {}).get("summary") or ""
            for _, rec in _read_history_entries()
            if (rec or {}).get("cmd") == "gate"
            and not ((rec or {}).get("summary") or "").startswith("GATE-DEDUP:")]
    return sums[-limit:] if limit else sums


def _gate_key_first_age_hours(key: str, now: float | None = None) -> float | None:
    """行键在 history gate 轮的首次出现距今小时数（#358 M-2 挂卡时长可见）。

    SPAWN-GATED 卡面解除靠调度席「放行门槛句」手动动作，无自动解除/超时——
    第十七窗实测 #303 卡自 08:26 起连挂 10.7h/59+ 轮仅以连计行复读，时长不透明。
    首见 ts 距今小时数随压缩行携带（不足 1h 显示 0h 属诚实下限）；键变（单集/
    命中标记变化）自动重计。键从未出现返回 None；首见行 ts 解析失败亦 None
    （段省略，不阻断）。now 可注入供自检。"""
    if now is None:
        now = time.time()
    for _, rec in _read_history_entries():
        r = rec or {}
        if r.get("cmd") != "gate" or key not in (r.get("summary") or ""):
            continue
        first = _parse_local_ts(r.get("ts") or "")
        if first is None:
            return None
        return max(0.0, (now - first) / 3600.0)
    return None


def _parse_local_ts(ts: str) -> float | None:
    """history/meta-last 统一口径的本地时刻解析（%Y-%m-%d %H:%M:%S），失败 None。"""
    try:
        return time.mktime(time.strptime(ts, "%Y-%m-%d %H:%M:%S"))
    except (ValueError, TypeError):
        return None


def _read_history_entries() -> list[tuple[str, object]]:
    """读 history 全部条目（坏行/空行保留 None，物理行号对齐，供旧格式兼容读）。"""
    try:
        lines = HISTORY.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out: list[tuple[str, object]] = []
    for ln in lines:
        rec = None
        if ln.strip():
            try:
                rec = json.loads(ln)
            except ValueError:
                rec = None
        out.append((ln, rec))
    return out


def _read_meta_last() -> tuple[float | None, int | None]:
    """#147 A：读 meta-last 参考点 → (复盘时刻 epoch, 复盘时动作轮累计数)。

    新格式 JSON {"ts": "YYYY-MM-DD HH:MM:SS", "events": N}（events=写入时刻全文件
    动作轮累计数；v3.25 M-2 起该值维持 legacy 口径「含内务轮」仅供 v3.24- 引擎
    累计差，本引擎事件路径改 ts 扫描不读它）；旧格式纯数字=history 物理行号（兼容
    读：取该行 ts 为复盘时刻、前 N 行动作数为事件基准）。文件缺失/空 → (None, 0)
    （从未复盘：事件从零起算、时间触发不可用）；损坏/行号越界 → (None, None)
    （参考点失效，调用方 fail-open）。
    """
    try:
        raw = META_LAST.read_text(encoding="utf-8").strip()
    except OSError:
        return None, 0
    if not raw:
        return None, 0
    if raw.startswith("{"):  # 新格式 JSON
        try:
            data = json.loads(raw)
            ev = data.get("events")
            return _parse_local_ts(data["ts"]), int(ev) if ev is not None else None
        except (ValueError, KeyError, TypeError):
            return None, None
    try:  # 旧格式：纯数字 = history 物理行号
        line_no = int(raw)
    except ValueError:
        return None, None
    try:
        lines = HISTORY.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None, None
    if not (1 <= line_no <= len(lines)):
        return None, None
    try:
        ref_ts = _parse_local_ts(json.loads(lines[line_no - 1])["ts"])
    except (ValueError, KeyError, TypeError):
        return None, None
    events = 0
    for ln in lines[:line_no]:
        try:
            if ln.strip() and _is_action_rec(json.loads(ln)):
                events += 1
        except ValueError:
            continue
    return ref_ts, events


def _meta_review_due(meta_open: bool = False) -> str | None:
    """#147 A：META-REVIEW 双触发判定——事件∨时间任一满足即 DUE（返回触发原因），
    未到返回 None。

    事件：自上次复盘以来 gate 输出过动作的轮次 ≥META_EVENT_EVERY（从 history 统计
      summary != "no-action"——轮次差把 NO-ACTION 轮与重动作轮等价对待，是差代理
      变量）；时间：距上次复盘 ≥META_TIME_HOURS（夜间停滞/排队时轮次不涨，纯轮次
      触发会被无限推迟）。
    t281 F1 去重闸：meta_open=True（看板已有 open 元复盘单在办）且距上次复盘
      <META_OPEN_STALL_H → 不重复触发（22h 窗口实测 28 次重复告警+5 单连开：
      #215/#227/#243/#256/#265，触发后单未完成前每轮重复 DUE）；≥META_OPEN_STALL_H
      仍 open 视为烂尾，恢复触发可重启（参考点不可用同样不拦——fail-open 同口径）。
    fail-open：meta-last 损坏/行号越界 → DUE（与 v3.1 except→True 同口径）——复盘
      重写 meta-last 即自愈。
    """
    ref_ts, ref_events = _read_meta_last()
    if ref_ts is None and ref_events is None:
        return "meta-last 参考点失效（损坏/行号越界）——立即开单重置"
    if meta_open:
        if ref_ts is None or (time.time() - ref_ts) < META_OPEN_STALL_H * 3600:
            return None
    if ref_events is not None or ref_ts is not None:
        # v3.25 M-2：事件增量改为 ts 扫描（新谓词逐条数 ts>=ref_ts 的复盘事件轮），
        # 不再读存储 events 做累计差——存储值口径（legacy=含内务，工单卡/模板口径）
        # 与引擎判定口径（v3.25 起豁免内务）就此解耦，部署混版期（v3.24- 引擎读同一
        # 文件）两侧各自自洽：旧引擎累计差口径不变（无虚假提前触发），新引擎 ts
        # 扫描豁免内务。history 被清/轮转时 ts 扫描退化=从文件头起算（偏高保守，
        # 时间路径兜底；ref_ts 缺失同口径=全量起算）。
        if ref_ts is None:
            events_since = sum(1 for _, rec in _read_history_entries()
                               if rec is not None and _is_action_rec(rec))
        else:
            events_since = sum(1 for _, rec in _read_history_entries()
                               if rec is not None and _is_action_rec(rec)
                               and (_parse_local_ts(
                                   rec.get("ts") if isinstance(rec, dict) else None)
                                   or 0) >= ref_ts)
        if events_since >= META_EVENT_EVERY:
            return f"自上次复盘动作轮 {events_since}≥{META_EVENT_EVERY}"
    if ref_ts is not None:
        hours = (time.time() - ref_ts) / 3600
        if hours >= META_TIME_HOURS:
            return f"距上次复盘 {hours:.1f}h≥{META_TIME_HOURS}h"
    return None


def _meta_reset_payload() -> dict:
    """v3.25 M-2：meta-last 新 JSON 载荷，ts=当前本地时刻。events 存 **legacy 口径**
    （summary != "no-action"，即工单卡/旧模板参考命令口径，含内务轮）——该值仅供
    未部署 v3.25 的引擎（v3.24-）做累计差，与它们的判定口径一致，混版期零迁移
    风险；v3.25+ 引擎事件路径改 ts 扫描（_meta_review_due）不读本值。若存新口径
    值，旧引擎累计差会把内务轮全算成新增量 → 关单即虚假 DUE（#312 本席推演）。
    双口径并存注记同 #280 ops 29/30 先例。
    #524 M-4：新增 events_action=结构化口径动作轮累计（_is_action_rec：evt 真值
    优先，缺字段走剥 [WAIVERS] 前缀的 summary 形态判定）——legacy 键口径逐字不动
    （工单卡定义锚定），但第三十二窗实测两口径漂移 6.9×（窗前 legacy=1003 vs
    evt=True=145：v3.46+ 每轮 [WAIVERS] 审计段打头使纯空转轮 summary 也 !=
    "no-action"），events_action 让每个 meta-last 快照自带真动作轮读数，复盘对窗
    与口径漂移观察零成本。"""
    events = 0
    for _, rec in _read_history_entries():
        try:
            if rec.get("summary") != "no-action":
                events += 1
        except AttributeError:
            continue
    events_action = sum(1 for _, rec in _read_history_entries()
                        if _is_action_rec(rec))
    return {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "events": events,
            "events_action": events_action}


def cmd_meta_reset() -> None:
    """v3.25 M-2：`patrol.py meta-reset`——meta-last 重置唯一入口（元复盘任务四）。
    旧口径为 meta_review_template.md 内联 python（summary!="no-action"），与引擎
    谓词两处手工维护必然漂移；现收敛到本子命令。不持 patrol.lock：单写者=复盘
    收尾的工人席，gate 对 META_LAST 只读（#289① 双轨防重入不涉及）。"""
    payload = _meta_reset_payload()
    META_LAST.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    print("meta-last ->", META_LAST.read_text(encoding="utf-8"))


# #641 M-1：QUOTA 池详情切分伪影的首键四变体——「; 」切段会把
# 「QUOTA-DEPLETED: 池耗尽 [BigModel Coding Plan（…）…」「team1（…）…」拆成独立段
# （2026-08-30 08:05 实录行含小写 team1；工单卡参考命令只归并 Team1/BigModel 两变体）
QUOTA_SEG_ALIASES = ("Team1", "team1", "BigModel", "bigmodel")


def _meta_stats_since_arg(argv: list[str]) -> str | None:
    """#641 M-1：--since VALUE / --since=VALUE 两形态取值，缺省 None。"""
    for i, a in enumerate(argv):
        if a == "--since" and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith("--since="):
            return a.split("=", 1)[1]
    return None


def _meta_stats_window_start(since: str | None) -> tuple[str, str]:
    """#641 M-1：复盘窗口起点回退链——--since 显式 > meta-last 参考点 ts
    （新 JSON/旧格式行号统一走 _read_meta_last 单源）> history 首行 ts > 全量。
    返回 (起点串, 来源标签)——工单卡「窗口起点必须写进报告」由此机械化，
    复盘报告直接引用本行输出对齐口径。"""
    if since:
        if _parse_local_ts(since) is None:
            raise SystemExit(f"meta-stats: --since 非本地时刻形态"
                             f"（%Y-%m-%d %H:%M:%S）: {since!r}")
        return since, "--since"
    ref_ts, _ = _read_meta_last()
    if ref_ts is not None:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ref_ts)), "meta-last"
    for _ln, rec in _read_history_entries():
        ts = rec.get("ts") if isinstance(rec, dict) else None
        if ts and _parse_local_ts(ts) is not None:
            return ts, "history 首行"
    return "", "全量（无参考点）"


def cmd_meta_stats(since: str | None = None, out=print) -> None:
    """#641 M-1：元复盘任务一双轴统计一等子命令（只读零落痕零网络，digest 同款
    不持锁；out 可注入供自检）。

    元复盘「参考命令」此前以 python -c 内联件形态逐单手抄，口径已三度漂移
    （v3.51 M-2 修模板一次，#641 卡再携第三变体且 QUOTA 池详情归并漏小写
    team1），固化为本命令单源：
    轮轴——evt 结构化字段 true/false/无字段三分（v3.40+ 带字段；旧引擎空转轮
    summary=no-action、新引擎空转轮 evt=false、ECHO_REPEAT_MARKS 复读压缩轮
    evt=false，两形态并列可辨）+ legacy 动作轮（summary != "no-action"，工单卡/
    v3.24- 引擎口径，内务轮计入=已知漂移 #524 M-4 实测 6.9×）+ 结构化动作轮
    （_is_action_rec，引擎判定口径）+ 防重入跳过轮（GATE-DEDUP 前缀，evt=False
    落痕不计事件）单列；
    段轴——summary 按 "; " 切段取首关键字（QUOTA 池详情切分伪影四变体并入
    QUOTA-DEPLETED），另列真动作段（剥 "[ " 打头内务/审计段与 GATE-DEDUP 跳过
    段）——#569 实测首键 [WAIVERS] 占 43% 埋掉真动作段，单列后免误读。"""
    start, src = _meta_stats_window_start(since)
    in_win = [rec for _ln, rec in _read_history_entries()
              if isinstance(rec, dict)
              and (not start or ((rec.get("ts") or "") >= start))]
    total = len(in_win)
    evt_true = sum(1 for r in in_win if r.get("evt") is True)
    evt_false = sum(1 for r in in_win if r.get("evt") is False)
    evt_absent = sum(1 for r in in_win if "evt" not in r)
    legacy_action = sum(1 for r in in_win
                        if (r.get("summary") or "") != "no-action")
    struct_action = sum(1 for r in in_win if _is_action_rec(r))
    dedup = sum(1 for r in in_win
                if (r.get("summary") or "").startswith("GATE-DEDUP:"))
    seg_all: dict[str, int] = {}
    seg_action: dict[str, int] = {}
    for r in in_win:
        s = (r.get("summary") or "").strip()
        if s == "no-action":
            seg_all["no-action"] = seg_all.get("no-action", 0) + 1
            continue
        for x in s.split("; "):
            k = x.split("（")[0].split(" ")[0].rstrip(":?")
            if k in QUOTA_SEG_ALIASES:
                k = "QUOTA-DEPLETED"
            seg_all[k] = seg_all.get(k, 0) + 1
            if k and not k.startswith("[") and k != "GATE-DEDUP" \
                    and k != "no-action":
                seg_action[k] = seg_action.get(k, 0) + 1

    def _fmt(d: dict[str, int]) -> str:
        body = ", ".join(f"{k}×{c}" for k, c in
                         sorted(d.items(), key=lambda kv: (-kv[1], kv[0])))
        return body or "（无）"

    pct = f"{dedup / total * 100:.1f}%" if total else "—"
    out(f"窗口起点={start or '（全量）'}（来源={src}）")
    out(f"轮轴: 总轮数={total} | evt=true {evt_true} / evt=false {evt_false}"
        f" / 无字段 {evt_absent} | legacy 动作轮(≠no-action)={legacy_action}"
        f" | 结构化动作轮={struct_action} | 防重入跳过轮={dedup}（{pct}）")
    out(f"段轴(全段首键): {_fmt(seg_all)}")
    out(f"段轴(真动作段): {_fmt(seg_action)}")


def _meta_review_action(reason: str) -> str:
    """#147 A：DUE 动作行——patrol 只检测+提示开单；元复盘本体由独立工人席按
    meta_review_template.md 完成（铁律②证据链 / R14 席位分工：主对话不做复盘分析）。"""
    return (f"META-REVIEW DUE → 开 T1 元复盘工单派工（铁律②/R14 版）[{reason}]"
            "——按 .agents/skills/mb-dispatch/meta_review_template.md 开单，"
            "完成后按模板任务四更新 patrol-meta-last.txt")


def _meta_due_line(reason: str,
                   prev_summaries: list[str] | None = None) -> str:
    """#474 M-6：DUE 行构造单点——开单滞后期复读压缩。

    工单未开的每个 gate 轮都全文复读且计事件（全史 105 轮同文复读实录，
    2026-08-30 20:03→08-31 18:54 跨 23h 每轮复读烧触发预算）。首见全文；
    近 50 轮已出现过 META-REVIEW DUE → 尾附「（同首轮口径，限频重报）」固定语
    （ECHO_REPEAT_MARKS 族）→ 纯复读轮被 _emit_gate echo_only 判定 evt=False。
    prev_summaries 可注入供自检（缺省由调用方传 gate 现成滑窗，零额外读盘）。
    """
    line = _meta_review_action(reason)
    if prev_summaries and any("META-REVIEW DUE" in p for p in prev_summaries):
        line += "（同首轮口径，限频重报）"
    return line


def _issue_has_t3_report(num: str) -> bool:
    """F1 判据半边：该单评论是否已有 `### T3 预审报告`。查询失败保守返回 True
    （F1 是置顶提醒线，硬拦截在 F2/precheck——宁可漏报不误报阻断）。"""
    try:
        cs = api("GET", f"/repos/{REPO}/issues/{num}/comments?limit=50") or []
    except Exception:  # noqa: BLE001
        return True
    return any((c.get("body") or "").startswith("### T3 预审报告") for c in cs)


def _rm_side_load() -> dict:
    """#596 M-1：读 REVIEW-MANDATORY 无条目单限频侧账本（JSON {工单号: ts}）。
    缺失/损坏 fail-open=无基准照报（宁重复勿漏报——#538 corpus 退避账本同款口径）。"""
    try:
        st = json.loads(RM_SIDECAR.read_text(encoding="utf-8"))
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def _rm_side_save(side: dict) -> None:
    """#596 M-1：写侧账本；顺带修剪 >168h 旧键（closed 单不再入 board，键自然
    过期，修剪只防久置涨盘）。写失败静默——下轮重写，宁重复勿漏报。"""
    now_t = time.time()
    keep: dict = {}
    for k, v in side.items():
        ts = _parse_local_ts(v) if isinstance(v, str) else None
        if ts is None or now_t - ts <= 168 * 3600:
            keep[k] = v
    try:
        RM_SIDECAR.parent.mkdir(parents=True, exist_ok=True)
        RM_SIDECAR.write_text(json.dumps(keep, ensure_ascii=False, indent=1) + "\n",
                              encoding="utf-8")
    except OSError:
        pass


def _review_mandatory_lines(board: dict, runs: dict, *, report_scan=None,
                            alive_fn=None, now: float | None = None,
                            prev_summaries: list[str] | None = None) -> list[str]:
    """补充卡 F1（#195 T3 发现①）：REVIEW-MANDATORY 置顶红行 + 审查席失联连带检测。

    判据（每 open S-审查 单）：链级触发=tier∈{T2,T3}（runs 派单记账优先、board 标签兜底）
    或 chain=="全链"（gate 预检/spawn review 落账 runs[n]["chain"]），且——
      · runs 无 `<n>-review` 会话且评论无 T3 报告 → 「REVIEW-MANDATORY …禁止 accept」；
      · 有 review 会话但已死且无报告 → 「REVIEW-SEAT-DEAD …重派或调度席直审」（连带）；
      · 会话在跑或报告已在 → 静默。
    report_scan/alive_fn/now/prev_summaries 可注入（self-test 不触网）；调用方把返回
    行置顶 insert。
    #227 W-F：MANDATORY 红行同单限频——首报把 rmAnnouncedAt 写进 runs 条目（调用方
    负责持久化），RM_REANNOUNCE_H 内静默、超时重报（#215 窗口 19:43-20:32 三连刷屏）；
    REVIEW-SEAT-DEAD 不限频（席死更急，重派指引不可断）。runs 无条目单（#592 形态：
    续跑席/代开不入 runs 账）基准落侧账本 RM_SIDECAR（#596 M-1）——首报写、窗内静默、
    超窗重报续期，账本缺失/损坏 fail-open 照报。
    #605 M-2：SEAT-DEAD 复读压缩+停滞升级——「不限频」实测退化为警报疲劳（#605 窗
    #593/#599 各 15 轮全文连报零动作 6.3h，正是 META-REVIEW DUE M-6 前的 105 轮复读
    同族形态）。首见全文；同席（起=startedAt 同值）复读尾附「（同首轮口径，限频重报）」
    固定语（ECHO_REPEAT_MARKS 族 → 纯复读轮 evt=False）；席死停滞 ≥RSD_STALL_ESCALATE_H
    改 DISPATCH-STALL 升级语（无固定语=恢复计事件，升级节拍 RM_REANNOUNCE_H 同款、
    基准落 rev["rsdAnnouncedAt"]，调用方负责持久化）——重派指引仅首见轮与
    DISPATCH-STALL 升级轮行内携带，纯复读压缩行为「短键+固定语」不含重派命令
    （#613 M-3 措辞收窄：原「重派指引文本仍在行内不断」与压缩分支不符，
    #605 REWORK-1 留档待办件；版本史段内同源措辞属历史记录不改写），
    只压触发预算与全文复读。prev_summaries 缺省 None=退化为首见全文（fail-open 宁
    全文勿误伤，滑窗读取故障不改变旧行为）。
    """
    scan = report_scan or _issue_has_t3_report
    alive = alive_fn or pid_alive
    lines: list[str] = []
    side = _rm_side_load()
    side_dirty = False
    for n, info in sorted(board.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 10 ** 9):
        if info.get("closed") or info.get("state") != "S-审查":
            continue
        r_top = runs.get(n) or {}
        entryless = not runs.get(n)
        tier = r_top.get("tier") or info.get("tier") or ""
        if tier not in ("T2", "T3") and r_top.get("chain") != "全链":
            continue
        rev = runs.get(f"{n}-review")
        if rev and rev.get("status") == "running" \
                and alive(rev.get("pid"), rev.get("startedAt")) is True:
            continue  # 审中
        if scan(n):
            continue  # 证据包已贴
        if rev is None:
            now_t = time.time() if now is None else now
            last = r_top.get("rmAnnouncedAt") or (side.get(n) if entryless else None)
            if last:
                base = _parse_local_ts(last)
                if base is not None and now_t - base < RM_REANNOUNCE_H * 3600:
                    continue  # #227 W-F：限频窗内静默（已报过，等审查席启动/报告贴出）
            ts_s = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_t))
            r_top["rmAnnouncedAt"] = ts_s
            if entryless:
                side[n] = ts_s
                side_dirty = True
            lines.append(f"REVIEW-MANDATORY #{n}——证据包审查未跑（无 review 会话+无 T3 报告），"
                         f"禁止 accept——`spawn.py review {n}`（F 卡 F1，全链单必过 T3 审）")
        else:
            # #605 M-2：同席复读压缩 + 停滞升级（重派指引仅首见/升级轮携带——
            # #613 M-3 措辞收窄，原「恒在行内」与下方压缩分支不符）
            started = rev.get("startedAt") or "?"
            base_line = (f"REVIEW-SEAT-DEAD #{n}——T3 审查席已死且无证据包"
                         f"（起={started}）")
            now_t = time.time() if now is None else now
            st = _parse_local_ts(started) if started != "?" else None
            stalled = (st is not None
                       and now_t - st >= RSD_STALL_ESCALATE_H * 3600)
            if stalled:
                last = rev.get("rsdAnnouncedAt")
                base = _parse_local_ts(last) if last else None
                if base is not None and now_t - base < RM_REANNOUNCE_H * 3600:
                    lines.append(base_line + "（同首轮口径，限频重报）")
                else:
                    rev["rsdAnnouncedAt"] = time.strftime(
                        "%Y-%m-%d %H:%M:%S", time.localtime(now_t))
                    lines.append(base_line
                                 + f"——重派 `spawn.py review {n}` 或调度席直审"
                                 f"——席死停滞已超 {RSD_STALL_ESCALATE_H:.0f}h"
                                 "（DISPATCH-STALL：限频重报多次无重派动作"
                                 "——请调度席/协调人过问）")
            elif prev_summaries and any(base_line in p for p in prev_summaries):
                lines.append(base_line
                             + f"——重派 `spawn.py review {n}` 或调度席直审"
                             "（同首轮口径，限频重报）")
            else:
                lines.append(base_line
                             + f"——重派 `spawn.py review {n}` 或调度席直审"
                             "（连带失联检测）")
    if side_dirty:
        _rm_side_save(side)
    return lines


def _hold_action(num: str, label: str) -> str:
    """HOLD 分流动作行。#195 C1：解阻塞立单/留协调人均适用定性反证条款——
    #121「环境级阻塞」误诊（后被 #150 推翻）教训成文，防自信跑偏。"""
    return (f"HOLD #{num}（{label}）——**主动解阻塞**：检查该单是否已有在跑的解锁单"
            f"（看 digest 在跑席）；没有 → 按其阻塞根因立能力/资料解锁单并派发"
            f"（先例：#13 输入免疫阻塞催生 #78/#80）；仅物理/凭据级无解时才留协调人；"
            f"解锁单与「无解」结论均须附 C1 反证口径：**已排除假设清单**（每项证据指针）+"
            f"至少一次反证尝试记录，禁止单次现象定性「环境级无解」（#121 误诊教训）")


def _hold_echo(num: str, label: str,
               prev_summaries: list[str] | None = None) -> str:
    """#247 W-B：HOLD 建议行复读压缩（#208 W5 配额行同机制推广）——同单同标签
    逐字重复的 200+ 字符建议块每 gate 轮全文复读零增量信息（2026-09-01 窗口
    #239 S-阻塞 ×5 轮实证），首现全文、逐字复读压缩为一行指针；标签变/文案变
    （解锁单落地改写口径等）自动恢复全文。历史扫描零新状态（对称 _quota_repeat_suffix）；
    prev_summaries 缺省只取 history 尾部 50 条中 cmd=gate 的 summary——gate/housekeep
    轮 1:1 交错（2026-09-01 窗口实测），混扫会在 housekeep 轮断档致压缩永不触发；
    gate 同源连扫才对齐「连续 gate 轮复读」语义。行全文子串匹配。"""
    full = _hold_action(num, label)
    if prev_summaries is None:
        prev_summaries = _recent_gate_summaries()  # #351 W4：先滤后切，连计不饱和
    streak = 0
    for prev in reversed(prev_summaries):
        if full in prev:
            streak += 1
        else:
            break
    if not streak:
        return full
    return (f"HOLD #{num}（{label}）——（同首轮全文，已连续复读 {streak + 1} 轮；"
            f"主动解阻塞+C1 反证口径照 #195 C1/首见轮）")


def _deferred_fp(blocked: dict[str, str]) -> str:
    """#718 M-2：前置映射内容指纹（8 hex）——集合/映射任何变化即键变，复读连计与
    断档回全文的判定基准；全文行与压缩行均内嵌同一指纹，连计不断档。"""
    body = "、".join(f"#{n}←前置#{d}" for n, d in blocked.items())
    return hashlib.md5(body.encode("utf-8")).hexdigest()[:8]


def _deferred_action(blocked: dict[str, str]) -> str:
    """SPAWN-DEFERRED 全文行（#227 W-E 原口径抽出成函数——J-1 压缩与 gate 共用
    同一构造，防两处文案漂移后压缩死 letter）。#718 M-2 起尾注内嵌内容指纹，
    供次轮起压缩行短键连计（改前键=全映射段本身，复读行被迫逐字复读全列表——
    2026-09-13 窗实测 6 连复读、单行 ~500 字符，稀释 digest 并淹没同行真动作）。"""
    return ("SPAWN-DEFERRED: " + "、".join(f"#{n}←前置#{d}" for n, d in blocked.items())
            + f"——前置未合入，不广告不补席（合入后自动回到 SPAWN-READY，键{_deferred_fp(blocked)}）")


def _deferred_echo(blocked: dict[str, str],
                   prev_summaries: list[str] | None = None) -> str:
    """#305 J-1：SPAWN-DEFERRED 行复读压缩（键模式第四次推广——_pool_unstable_echo
    同款键连计，非 _hold_echo 全文匹配）。#718 M-2 键改短：键=「键<8hex指纹>」，
    全文行/压缩行均内嵌——改前压缩行键=全映射段（21 项 ≈500 字符逐字复读，
    2026-09-13 窗 11:06→12:20 五连实证），改后压缩行只报项数+指纹+连计。

    首见全文；复读压缩为「SPAWN-DEFERRED: N 项前置映射（同首轮，键<fp>，已连续
    复读 N 轮；前置合入后自动回 SPAWN-READY）」——「（同首轮，」固定语保 #405
    M-2 evt 静默判定；前置集合变化（前置合入移出/新单进队）→ 指纹变 → 断档回全文。
    prev_summaries 缺省只取 history 尾部 50 条中 cmd=gate 的 summary（gate/housekeep
    1:1 交错，_hold_echo 同款守卫）。blocked 为空返回空串。"""
    if not blocked:
        return ""
    full = _deferred_action(blocked)
    key = f"键{_deferred_fp(blocked)}"
    if prev_summaries is None:
        prev_summaries = _recent_gate_summaries()  # #351 W4：先滤后切，连计不饱和
    streak = 0
    for prev in reversed(prev_summaries):
        if "SPAWN-DEFERRED" in prev and key in prev:
            streak += 1
        else:
            break
    if not streak:
        return full
    return (f"SPAWN-DEFERRED: {len(blocked)} 项前置映射（同首轮，{key}，"
            f"已连续复读 {streak + 1} 轮；前置合入后自动回 SPAWN-READY）")


def deploy_stale_check(*, fetch_main_sha=None, head_sha=None,
                       prev_summaries: list[str] | None = None) -> str:
    """#305 J-2：DEPLOY-STALE 部署漂移检测——origin/main tip 与生产工作树 HEAD 比对。

    背景（连续两窗实证）：#289 v3.20 于 20:40 部署后，v3.21（#284 22:00 合入）与
    v3.22（#300 23:28 合入）整晚未 pull 部署——v3.22 的账本保护（I-1 自检沙箱+
    I-2 滚动 .bak）生产未生效，W1 事故（runs.json 被桩覆写）同类风险敞口持续；
    合并（Gitea 侧）与部署（主工作树 pull）是两个动作，中间无报警。

    实现：MAIN_REPO（生产 patrol 所在工作树）`git rev-parse HEAD` 对 Gitea API
    `GET /repos/{REPO}/branches/main` 的 commit.id——不一致 → 行
    「DEPLOY-STALE: main 已前进 {main7}，本机 HEAD {head7}（patrol v{__version__}
    运行中）——合并后主工作树未 pull 部署（巡检增强/修复未生效）」。
    读 HEAD 只读零写操作；API/git 任一异常 → 静默（fail-open 宁漏报不误报）；
    sha 一致或 HEAD 取不到 → 静默。复读压缩键=「DEPLOY-STALE:」（J-1 同款键连计，
    压缩行保留双 sha7——main 再前进时行内 sha 自新，计数续走）。
    fetch_main_sha/head_sha 可注入供自检（None=真实取数）。"""
    if head_sha is None:
        try:
            head_sha = subprocess.run(
                ["git", "-C", str(MAIN_REPO), "rev-parse", "HEAD"],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=30).stdout.strip()
        except Exception:  # noqa: BLE001 — fail-open 宁漏报不误报
            return ""
    if not head_sha:
        return ""
    if fetch_main_sha is None:
        def fetch_main_sha():
            r = api("GET", f"/repos/{REPO}/branches/main")
            return (r or {}).get("commit", {}).get("id", "") if isinstance(r, dict) else ""
    try:
        main_sha = fetch_main_sha() or ""
    except Exception:  # noqa: BLE001 — API 故障静默不阻断 gate
        return ""
    if not main_sha or main_sha == head_sha:
        return ""
    key = "DEPLOY-STALE:"
    if prev_summaries is None:
        prev_summaries = _recent_gate_summaries()  # #351 W4：先滤后切，连计不饱和
    streak = 0
    for prev in reversed(prev_summaries):
        if key in prev:
            streak += 1
        else:
            break
    line = (f"DEPLOY-STALE: main 已前进 {main_sha[:7]}，本机 HEAD {head_sha[:7]}"
            f"（patrol v{__version__} 运行中）——合并后主工作树未 pull 部署"
            f"（巡检增强/修复未生效）")
    if not streak:
        return line
    return f"{line}（同首轮，已连续复读 {streak + 1} 轮）"


def _machine_handoff(v: dict, num: str) -> str:
    """#195 D2：recover 机器代笔——崩掉的会话没自觉写 SESSION-HANDOFF，巡检从
    session.log 尾部（最后动作/错误）+ worktree git status 抽骨架代笔，零自觉依赖。"""
    lines = [MACHINE_HANDOFF_MARK, ""]
    log = Path(v.get("log", ""))
    if log.is_file():
        try:
            tail = log.read_text(encoding="utf-8", errors="replace").strip()[-800:]
        except OSError:
            tail = ""
        lines += ["**session.log 尾部（最后动作/错误）**：", "```", tail or "（无日志）", "```", ""]
    branch = v.get("branch", "")
    # #720 读侧消歧：codex/ 前缀卡的目录恒为剥前缀平面短键（spawn.worktree_dirname
    # 单源）——旧码 WORKERS_ROOT/codex/<name> 嵌套路径 .git 探测必 False，代笔缺 worktree 段
    wt = WORKERS_ROOT / spawn.worktree_dirname(branch)
    if (wt / ".git").exists():
        try:
            st = subprocess.run(["git", "-C", str(wt), "status", "--short"],
                                capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=30).stdout
        except Exception:  # noqa: BLE001 — status 查询失败不阻断代笔
            st = ""
        lines += [f"**worktree**：`{wt}`（分支 `{branch}`）", "**git status --short**：",
                  "```", (st.strip() or "（干净）")[:500], "```", ""]
    lines += [f"**续跑入口**：`spawn.py {num} --rework <反馈文件>`（--resume 原会话）"]
    return "\n".join(lines)


def _machine_handoff_dupe(num, body: str) -> bool:
    """#405 M-3：机器代笔同文去重——issue 已有逐字相同的代笔评论则不再重贴。

    #400 实证 2026-09-03：14:27→18:07 recover 每轮撞 spawn 失败仍重贴代笔，
    12 条同文 SESSION-HANDOFF（机器代笔）刷屏 issue（进程死后 session.log 尾部
    与 worktree 态不变 → 代笔内容逐字相同，天然可精确去重）。查询失败/异常按
    未重复处理（fail-open：宁重贴不漏贴——留痕缺失比重复更伤复盘）。"""
    try:
        cs = api("GET", f"/repos/{REPO}/issues/{num}/comments?limit=50")
    except Exception:  # noqa: BLE001 — 查询失败按未重复（宁重贴不漏贴）
        return False
    return any((c.get("body") or "").strip() == (body or "").strip()
               for c in (cs or []))


def handoff_due(board: dict, *, fetch_comments=None, today: str | None = None) -> str:
    """#195 D4：gate 每日首轮 HANDOFF-DUE——聚合当日各工人 SESSION-HANDOFF 段+看板
    快照提示生成日 handoff，调度席只补大事记判断（聚合编撰口径）。每日至多触发一次
    （HANDOFF_LAST 记日期）；零 handoff 也提示（看板快照本身有价值）。返回动作行/空串。"""
    td = today or time.strftime("%Y-%m-%d")
    try:
        if HANDOFF_LAST.read_text(encoding="utf-8").strip() == td:
            return ""
    except OSError:
        pass
    fetch = fetch_comments or (
        lambda n: api("GET", f"/repos/{REPO}/issues/{n}/comments?limit=50"))
    marks: list[str] = []
    for n, v in sorted(board.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else 10 ** 9):
        if v.get("closed"):
            continue
        try:
            cs = fetch(n) or []
        except Exception:  # noqa: BLE001 — 单 issue 评论失败不阻断聚合
            continue
        if any(HANDOFF_MARK in (c.get("body") or "")
               and (c.get("created_at") or "")[:10] == td for c in cs):
            marks.append(f"#{n}")
    try:
        HANDOFF_LAST.write_text(td, encoding="utf-8")
    except OSError:
        pass
    states: dict[str, int] = {}
    for v in board.values():
        states[v["state"]] = states.get(v["state"], 0) + 1
    snap = " ".join(f"{k}×{c}" for k, c in sorted(states.items()))
    return (f"HANDOFF-DUE：今日工人 SESSION-HANDOFF {len(marks)} 份"
            f"（{'、'.join(marks) if marks else '暂无'}）+看板快照[{snap}]"
            f"→ 聚合写 docs/handoff/{td.replace('-', '')}_handoff.md（调度席只补大事记判断）")


def _quota_repeat_suffix(line: str, prev_summaries: list[str] | None = None) -> str:
    """#208 W5：与上一轮逐字相同的配额行压缩为「（同上轮，已连续 N 轮）」。

    窗口实测：22/22 轮全部携带逐字相同的 QUOTA-DEPLETED 行（两池全天 429），台账
    每轮重复同一长行零增量信息，元复盘口径A 首关键字分布被其顶成 59%。首现零噪音；
    中断（恢复/换池文案变化）后重新从零计。prev_summaries=历史 summary 列表（旧→新），
    缺省读 gate 动作轮单源（#560 M-1：原全量尾 50 含 housekeep/GATE-DEDUP 轮，
    交错稳态下连计恒在首个非 gate 动作轮断档——2026-09-07 窗 4 个纯复读轮烧
    META-REVIEW 触发预算实证）；行在 summary 中为子串匹配（子动作并回不拆分）。
    """
    if prev_summaries is None:
        prev_summaries = _recent_gate_summaries()
    streak = 0
    for prev in reversed(prev_summaries):
        if line in prev:
            streak += 1
        else:
            break
    return f"（同上轮，已连续 {streak + 1} 轮）" if streak else ""


# #569 M-1：QUOTA-DEPLETED normal 行识别（quota_state.quota_gate_actions 部分池
# 耗尽分支行首；全部 GLM 池耗尽的 🔴 urgent 行不匹配——置顶根因行保持全文）
_QUOTA_DEPLETED_NORM_RE = re.compile(r"^QUOTA-DEPLETED: 池耗尽 \[")
_QUOTA_DEPLETED_KEY = "QUOTA-DEPLETED: 池耗尽"


def _quota_depleted_echo(line: str,
                         prev_summaries: list[str] | None = None) -> str:
    """#569 M-1：QUOTA-DEPLETED normal 行复读收窄（_pool_unstable_echo 同机制
    第七次推广）。

    窗 2026-09-07 10:26→21:07 实测：33/76 轮携同文「QUOTA-DEPLETED: 池耗尽
    [两池 429 详情]——spawn 已自动避开，housekeep 半窗探测恢复」行（池 ~26h
    持续耗尽）。_quota_repeat_suffix（#560 M-1）已令复读轮 evt 静默，但整行
    ~400 字静态池详情仍逐轮复读——台账噪音+元复盘分段统计被顶占。收窄形丢
    静态括注+固定建议尾，保「QUOTA-DEPLETED: 池耗尽」短键（全文/收窄形均含，
    自压缩不断档——W-B 自压缩缺陷预防同款）+「已连续 N 轮；恢复时全行播报」；
    内嵌「（同上轮，已连续」∈ ECHO_REPEAT_MARKS——纯复读轮 evt=False 判定
    零变化。首见全文、断档归零、池恢复后该行自然消失无需恢复播报（quota_state
    ok 即无行）。行形态解析失败原样透传（fail-open 宁全文勿误伤）；🔴 urgent
    全池耗尽行不匹配本 regex（置顶根因行保持全文）。"""
    if not _QUOTA_DEPLETED_NORM_RE.match(line):
        return line
    if prev_summaries is None:
        prev_summaries = _recent_gate_summaries()
    streak = 0
    for prev in reversed(prev_summaries):
        if _QUOTA_DEPLETED_KEY in prev:
            streak += 1
        else:
            break
    if not streak:
        return line
    return (f"{_QUOTA_DEPLETED_KEY}（同上轮，已连续 {streak + 1} 轮；"
            f"恢复时全行播报）")


_POOL_UNSTABLE_RE = re.compile(
    r"^🟠 POOL-UNSTABLE: ([^（\s]+).*?端点异常（probe (.+?)）——")


# #300 I-3：长鸣降频阈值——端点异常持续超 6h 进入降频期，每 3h 重播一次
# （窗口实证：opencodego http_404 持续 >19h，🟠 行段级 15/21 轮、首键 42.9%，
# 长鸣稀释红色信道；恢复后该行自然消失无需恢复播报——quota_state ok 即无行）。
UNSTABLE_QUIET_AFTER_MIN = 360.0
UNSTABLE_QUIET_EVERY_MIN = 180.0


def _unstable_pool_key(name: str) -> str:
    """行内池名（标签首段）→ quota_state 规范键：canon 直映，未中再按标签前缀扫
    （fail-open：均未中返回 canon 结果，查不到 last_fail 时静默不降频）。"""
    k = quota_state.canon(name)
    if quota_state.POOL_LABELS.get(k):
        return k
    for pk, pv in quota_state.POOL_LABELS.items():
        if pv.startswith(name):
            return pk
    return k


def _pool_unstable_echo(line: str,
                        prev_summaries: list[str] | None = None, *,
                        state: dict | None = None,
                        now: float | None = None) -> str:
    """#256 W-A：POOL-UNSTABLE 行复读压缩（#208 W5→#247 W-B 同机制第三次推广）。

    opencodego 端点异常持续期 gate 每轮携同态 🟠 行，轮间仅内嵌 probe 判定@时刻
    刷新——逐字口径（_quota_repeat_suffix）永不命中死letter（2026-09-01 窗口
    7/7 gate 轮实测零压缩）。归一化键=「🟠 POOL-UNSTABLE: <池名>」短形态（全文行
    与压缩行均含，自压缩不断档；标签括注改版不破连计），gate 同源连扫（_hold_echo
    同款——gate/housekeep 1:1 交错时混扫会断档）；首见全文，复读丢静态标签括注+
    固定建议尾、保新鲜 probe 判定@时刻、落「已连续 N 轮」连计；恢复后该行消失，
    连计自然归零。行形态解析失败原样透传（fail-open 宁全文勿误伤）。

    #300 I-3 长鸣降频：quota_state last_fail 距今超 UNSTABLE_QUIET_AFTER_MIN 后
    进入降频期——last_unstable_echo 基准（落盘 quota_state）每
    UNSTABLE_QUIET_EVERY_MIN 放行一次重播，静默窗整行缺席（返回 ""，由
    _gate_quota_normal 过滤）；重播行带真实持续时长「已长鸣 X.Xh」取代滑窗连计
    （滑窗被 gate 轮稀释不失真化，见 quota_recover_probes I-4 同族）。state/now
    可注入供自检（state 注入时仅内存改写不落盘）。"""
    m = _POOL_UNSTABLE_RE.match(line)
    if not m:
        return line
    now_t = time.time() if now is None else now
    st = quota_state.load_state() if state is None else state
    pool_key = _unstable_pool_key(m.group(1))
    e = st.get(pool_key) or {}
    lf = quota_state._parse_ts(e.get("last_fail") or "")  # 不可解析→0.0（falsy 无数据）
    if lf and now_t - lf >= UNSTABLE_QUIET_AFTER_MIN * 60:
        le = quota_state._parse_ts(e.get("last_unstable_echo") or "")
        if le and now_t - le < UNSTABLE_QUIET_EVERY_MIN * 60:
            return ""  # 长鸣静默窗：本轮整行缺席（非 #265 W-A2 丢行 bug——组合器过滤）
        e["last_unstable_echo"] = quota_state._ts(now_t)
        st[pool_key] = e
        if state is None:
            quota_state.save_state(st)
        key = f"🟠 POOL-UNSTABLE: {m.group(1)}"
        hours = (now_t - lf) / 3600.0
        return (f"{key} 仍端点异常（probe {m.group(2)}，已长鸣 {hours:.1f}h，"
                f"降频每 {UNSTABLE_QUIET_EVERY_MIN / 60:.0f}h 重播；恢复时全行播报）")
    if prev_summaries is None:
        prev_summaries = _recent_gate_summaries()  # #351 W4：先滤后切，连计不饱和
    key = f"🟠 POOL-UNSTABLE: {m.group(1)}"
    streak = 0
    for prev in reversed(prev_summaries):
        if key in prev:
            streak += 1
        else:
            break
    if not streak:
        return line
    return (f"{key} 仍端点异常（probe {m.group(2)}，已连续 {streak + 1} 轮；"
            f"恢复时全行播报）")


def _gate_quota_normal(q_normal: list[str],
                       prev_summaries: list[str] | None = None,
                       echo_prev: list[str] | None = None,
                       echo_state: dict | None = None,
                       now: float | None = None) -> list[str]:
    """#265 W-A2：gate 🟠 normal 行组合器——先 W-A 归一化键压缩，再拼「行+逐字后缀」。
    #569 M-1 起 🟠 压缩后加 QUOTA-DEPLETED 复读收窄步（收窄形自携 evt 标记）。

    v3.13 回归根因：#256 把 v3.12 的 `a + _quota_repeat_suffix(a)` 改写为
    `_quota_repeat_suffix(_pool_unstable_echo(a))` 时丢掉 `a +` 前缀——
    _quota_repeat_suffix 返回值只有后缀或 ""（不含原行），而压缩行内嵌
    「已连续 N 轮」逐轮递增→逐字恒不命中→恒返 ""→🟠 行每轮整行丢弃
    （2026-09-01 08:29:05/08:29:30 两轮 gate 配额段真空、summary 留 `; ;`
    空段实证；账本 last_fail/last_probe 证池全程 unstable）。v3.12 同写法
    不炸只因全行内嵌 probe@时刻逐轮刷新永不逐字命中、行原样透传。本函数
    把组合序固化为一等函数锁死回归：行恒在场（首见全文/复读压缩形/断档归零）。
    echo_prev=注入 _pool_unstable_echo 的连计扫描域（自检用；None=函数内
    缺省读 gate 动作轮单源——#560 M-1 与 _quota_repeat_suffix 缺省域同批改齐，
    原全量域在交错稳态下恒断档）。#300 I-3：echo_state/now 透传长鸣降频判定；
    静默窗返回 "" 的行整行缺席本轮（显式过滤，不留空段——区别于 v3.13 丢行 bug，
    ACTIONS 计数随行数走）。"""
    if prev_summaries is None:
        prev_summaries = _recent_gate_summaries()
    out = []
    for x in q_normal:
        a = _pool_unstable_echo(x, prev_summaries=echo_prev,
                                state=echo_state, now=now)
        if not a:
            continue  # I-3 长鸣静默窗
        # #569 M-1：QUOTA-DEPLETED 复读收窄（先于逐字后缀——收窄形自携
        # ECHO_REPEAT_MARK 与连计，逐字后缀对之恒返 "" 不叠加）
        a = _quota_depleted_echo(a, prev_summaries)
        out.append(a + _quota_repeat_suffix(a, prev_summaries))
    return out


def _waiver_audit_note(path: Path | None = None) -> str:
    """#338 防滥用保证③：豁免表审计段——gate 每轮落 patrol-history 的原料。

    v3.34 #364 M-1 改键清单+指纹压缩：全量 JSON 复读在表 4 条时已 1.3KB/轮
    （第十八窗 80min 内 9 轮 gate ×~1.4KB），且 >900 字符截断把表尾条目 reason
    切烂（同窗 359⑧ 条目只剩「交付物=spa」）——审计自己造浪费还丢证据。现落
    `[WAIVERS] n=<条数> · <issue><项> 键清单 · sha256 前 12 位指纹`：全量内容以
    fp-waivers.json 为唯一权威（housekeep [SNAPSHOT] 每小时快照留痕，指纹可核对
    轮间表未变）；键清单天然有界，900 截断分支撤销——「JSON 断裂+（截断 标记
    粘连后续段」形态不再可能出现。文件损坏/非 dict → `[WAIVERS] INVALID …`
    （fail-closed 已让豁免失效，此处长鸣催修复）；文件缺失/空表 → ""（零噪音，
    对齐静默惯例）。path 可注入供自检；缺省读全局 FP_WAIVERS。
    消费面零变化：[WAIVERS] 打头/「; 」分段语义（_is_action_rec 剥段判定）不变。"""
    p = path or FP_WAIVERS
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError:
        return ""
    try:
        data = json.loads(raw)
    except ValueError:
        return "[WAIVERS] INVALID（fp-waivers.json 损坏——本轮按无豁免 fail-closed，请修复）"
    if not isinstance(data, dict) or not data:
        return ""
    keys = []
    for iss in sorted(data, key=lambda k: (int(k) if str(k).isdigit() else 10 ** 9,
                                           str(k))):
        items = data[iss]
        if isinstance(items, dict) and items:
            for item in sorted(items):
                keys.append(f"{iss}{item}")
        else:
            keys.append(f"{iss}?")  # 条目形态异常也留痕（键可见，内容人工查文件）
    digest = hashlib.sha256(
        json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:12]
    return (f"[WAIVERS] n={len(keys)} · {' '.join(keys)}"
            f" · fp={digest}（全量见 fp-waivers.json · 快照留痕）")


def _waivers_echo_note(wnote: str) -> str:
    """#538 M-1：[WAIVERS] 审计段 fp 未变压缩——上一条带 [WAIVERS] 段 history
    记录指纹一致即压短形式（fp 保留供下一轮比对，键清单见上一轮+fp-waivers.json
    +每小时 [SNAPSHOT] 快照，审计链不断）。表变更/首轮无前历/INVALID 长鸣/指纹
    解析失败一律回原样（fail-open 只省噪音不改语义）；history 读不到同样回原样。
    消费面零变化：仍以 [WAIVERS] 打头（_is_action_rec 剥段判定/内务豁免口径不变），
    分段「; 」协议不变。"""
    if not wnote or "INVALID" in wnote:
        return wnote
    m = re.search(r"fp=([0-9a-f]{12})", wnote)
    nm = re.search(r"n=(\d+)", wnote)
    if not m or not nm:
        return wnote
    prev_fp: str | None = None
    for _ln, rec in reversed(_read_history_entries()):
        if not isinstance(rec, dict):
            continue
        s = rec.get("summary") or ""
        if "[WAIVERS]" not in s:
            continue
        pm = re.search(r"fp=([0-9a-f]{12})", s.split("; ", 1)[0])
        if pm:
            prev_fp = pm.group(1)
        break
    if prev_fp is None or prev_fp != m.group(1):
        return wnote
    return (f"[WAIVERS] n={nm.group(1)} · fp={m.group(1)}"
            " · 同上轮未变（全量见 fp-waivers.json · 快照留痕）")


def _emit_gate(actions: list[str], tail_note: str = "") -> None:
    """gate 输出统一出口（#217 可测化）：首行协议 ACTIONS(n):/NO-ACTION 不变
    （cron 调度席按首行分流），版本行恒为末行；history 落痕口径不变
    （无动作 summary=no-action，元复盘事件计数依赖）。#323：tail_note 为
    PLAN-DRIFT 尾注（drift-check ok/hit/deferred）——不进 actions（零漂移轮
    保持 NO-ACTION 首行、history 不计动作轮），只打印进心跳日志供对账。
    #338：豁免表非空/损坏时 summary 头部追加 [WAIVERS] 审计段（防滥用保证③
    每轮落痕，v3.34 #364 M-1 起为键清单+指纹压缩形态；[WAIVERS] 在
    HOUSEKEEP_LEAD_TAGS 内→不计事件轮）。"""
    summary = "; ".join(actions) or "no-action"
    wnote = _waivers_echo_note(_waiver_audit_note())  # #538 M-1：fp 未变压短形式
    if wnote:
        summary = f"{wnote}; {summary}"
    # #392 M-2：全动作均为可解释静默族（ECHO_ONLY_LEADS）→ 零新信息轮，evt=False
    # 不计复盘事件（行照落 history，审计/连计零变化）；有任一真实动作则缺省口径。
    # #405 M-2：判定扩展——全动作均含 ECHO_REPEAT_MARKS 压缩固定语（四族压缩器
    # 复读行）亦属零新信息（首见轮已计过事件，复读只烧触发预算；2026-09-03 窗
    # 23 触发计数轮中 13 轮含 DEAD-CHECK+PEAK-HOURS 复读段（11 纯复读轮）实证），
    # 机械子串判定。
    echo_only = bool(actions) and all(
        a.startswith(ECHO_ONLY_LEADS)
        or any(m in a for m in ECHO_REPEAT_MARKS) for a in actions)
    _log_history("gate", summary, event=False if echo_only else None)
    if not actions:
        print(NO_ACTION)
        print(dispatch_mode.banner())  # #446：模式横幅紧随首行（分流协议不让位，防忘记切回）
        if tail_note:
            print(f"（{tail_note}）")
        print(version_line())
        return
    print(f"ACTIONS({len(actions)}):")
    print(dispatch_mode.banner())  # #446：同上，两分支对称可见
    for a in actions:
        print(" -", a)
    print("（digest 看详情；housekeep 顺带清扫；DEAD-CHECK 无报告项跑 recover --execute）")
    if tail_note:
        print(f"（{tail_note}）")
    print(version_line())


def heartbeat_status(log_path: Path | None = None,
                     *, now: float | None = None) -> dict:
    """#289④：gate 心跳内容判活（纯本地读文件，零网络零 mtime）。

    新鲜判据（红队#3/#5）：最后一条轮次标记（cmd 包装每轮时间戳头）之后存在
    `patrol vX.Y` 版本行签名 → 该轮完整跑完（#217 可观测行每轮必落）；只看内容
    不看 mtime——机器休眠/事后补写都会让 mtime 失真。state：
      ok     末轮完整且距今 ≤HEARTBEAT_STALE_MIN
      hung   末轮无版本行但距今 ≤阈值（轮次进行中/中途死；哨兵写红另有
             SENTINEL_HUNG_GRACE_MIN=15min 宽限，REWORK-1a——:47 刻度撞轮头不假红）
      stale  末轮距今 >阈值（无论轮次是否完整——超时即停摆）
      none   日志缺失/无轮次标记/标记行时间不可解析（无法判活=按不健康上报）
    返回 {"state", "age_min", "round"(末轮 MM-DD HH:MM), "ver"(版本串|"")}。"""
    path = log_path or GATE_HEARTBEAT_LOG
    now_t = time.time() if now is None else now
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {"state": "none", "age_min": None, "round": "", "ver": ""}
    last_i = -1
    for i in range(len(lines) - 1, -1, -1):
        if ROUND_MARK in lines[i]:
            last_i = i
            break
    if last_i < 0:
        return {"state": "none", "age_min": None, "round": "", "ver": ""}
    m = HB_ROUND_TS_RE.search(lines[last_i])
    ts = None
    if m:
        for fmt in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
            try:
                ts = time.mktime(time.strptime(f"{m.group(1)} {m.group(2)}", fmt))
                break
            except ValueError:
                continue
    if ts is None:
        return {"state": "none", "age_min": None, "round": "", "ver": ""}
    age_min = max(0.0, (now_t - ts) / 60.0)
    round_txt = time.strftime("%m-%d %H:%M", time.localtime(ts))
    vm = HB_VERSION_RE.search("\n".join(lines[last_i + 1:]))
    if age_min > HEARTBEAT_STALE_MIN:
        return {"state": "stale", "age_min": round(age_min, 1),
                "round": round_txt, "ver": vm.group(1) if vm else ""}
    return {"state": "ok" if vm else "hung", "age_min": round(age_min, 1),
            "round": round_txt, "ver": vm.group(1) if vm else ""}


def cmd_sentinel() -> None:
    """#289④：本地哨兵（计划任务 mb-patrol-sentinel 每 30min 跑 `patrol.py sentinel`）——
    查 gate 心跳内容新鲜度，停更/hung 超宽限/日志缺失 → 写红文件 SENTINEL_RED（HUD 顶
    红条数据源）并打 SENTINEL-RED 行；新鲜 → 自愈清红（红文件存在即删）打 SENTINEL-OK。
    每轮落 SENTINEL_LAST 哨兵自身心跳（gate 反查哨兵停摆用）。异构互查全程本地文件，
    零 Gitea 依赖（红线）；不持 patrol.lock——gate 卡死持锁时哨兵恰须能独立报红。"""
    now_t = time.time()
    hb = heartbeat_status(now=now_t)
    try:
        SENTINEL_LAST.write_text(
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now_t)) + "\n",
            encoding="utf-8")
    except OSError:
        pass  # 落痕失败不阻断判定（红文件才是关键产物）
    if hb["state"] == "ok":
        try:
            SENTINEL_RED.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass
        print(f"SENTINEL-OK: gate 心跳新鲜（末轮 {hb['round']}，patrol v{hb['ver'] or '?'}）")
        return
    if hb["state"] == "hung" and hb["age_min"] <= SENTINEL_HUNG_GRACE_MIN:
        # REWORK-1a：宽限窗内=轮次进行中（哨兵 :47 刻度撞轮头属常态）——宁静默不写红，
        # 也不清既有红（自愈只认 ok，防真停更红被宽限窗误清）
        print(f"SENTINEL-GRACE: 末轮 {hb['round']} 无版本行但仅 {hb['age_min']:.0f}min"
              f"（≤{SENTINEL_HUNG_GRACE_MIN}min 宽限，轮次进行中）")
        return
    # #423 M-1：age_txt 护栏——state="none" 时 age_min=None，reason 字典字面量
    # 三值急切求值曾使「stale」键 f-string 对 None 直接 TypeError（2026-09-02 起
    # 生产 44 崩、全部 00:00-09:59 夜间轮，哨兵报红路径整夜不可达）；None → "?"
    # 仅影响不可判活场景文案，stale/hung 态 age 恒在不受影响。
    age_txt = f"{hb['age_min']:.0f}" if hb["age_min"] is not None else "?"
    reason = {
        "stale": f"心跳停更 {age_txt}min（> {HEARTBEAT_STALE_MIN}min）",
        "hung": f"末轮 {hb['round']} 无版本行签名且已 {age_txt}min"
                f"（>{SENTINEL_HUNG_GRACE_MIN}min 宽限，轮次卡死/中途死）",
        "none": "心跳日志缺失/无轮次标记/标记行时间不可解析（无法判活）",
    }[hb["state"]]
    detail = (f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now_t))} "
              f"SENTINEL-RED: {reason}——查 schtasks mb-patrol-gate 与机器是否关机/休眠")
    try:
        SENTINEL_RED.write_text(detail + "\n", encoding="utf-8")
    except OSError:
        pass  # 红文件写失败时输出仍带全量信息（包装器有日志兜底）
    print(f"SENTINEL-RED: {reason}——红文件已落盘（HUD 顶红条）")


def sentinel_watch_note(*, last_file: Path | None = None,
                        red_file: Path | None = None,
                        now: float | None = None,
                        prev_summaries: list[str] | None = None) -> str:
    """#289④：gate 反查哨兵（异构互查另一半）——SENTINEL_LAST 缺失 → 静默（哨兵未
    注册/首装前宁静默不误报）；停摆 >SENTINEL_STALE_H → SENTINEL-STALE 行（哨兵自身
    也死了，互查兜底闭环）；哨兵新鲜但红文件在册 → SENTINEL-RED 行（gate 心跳停更
    已被哨兵实报）。last/red/now 可注入供自检。返回动作行，空串=不触发。
    #495 M-1：红文件在册复读压缩（_meta_due_line #474 M-6 同款第五族）——机器
    休眠期红文件长时间在册，gate 每轮全文复读且计事件（2026-09-05 #495 窗实测
    窗内 8 轮携 SENTINEL-RED、其中 5 轮纯复读全 evt=True，占当窗 META-REVIEW
    触发压力 5/12）：近 50 轮已现 SENTINEL-RED → 尾附「（同首轮口径，限频重报）」
    固定语（ECHO_REPEAT_MARKS 族）→ 纯复读轮被 _emit_gate echo_only 判 evt=False。
    首见（滑窗无 SENTINEL-RED）全文计事件不变；SENTINEL-STALE 行不复读压缩
    （哨兵自身停摆=互查失守，报警语义须每轮可达）。"""
    last_f = last_file or SENTINEL_LAST
    red_f = red_file or SENTINEL_RED
    now_t = time.time() if now is None else now
    try:
        raw = last_f.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    ts = _parse_local_ts(raw)
    if ts is None:
        return ""
    age_h = (now_t - ts) / 3600
    if age_h > SENTINEL_STALE_H:
        return (f"SENTINEL-STALE: 哨兵停摆 {age_h:.1f}h（> {SENTINEL_STALE_H:.0f}h）"
                "——查 schtasks mb-patrol-sentinel（互查另一半也失守）")
    try:
        red_f.read_text(encoding="utf-8")
    except OSError:
        return ""
    note = ("SENTINEL-RED: 哨兵红文件在册（gate 心跳停更已被实报）——查机器休眠/"
            "schtasks mb-patrol-gate，恢复后哨兵自愈清红")
    if prev_summaries and any("SENTINEL-RED" in p for p in prev_summaries):
        note += "（同首轮口径，限频重报）"
    return note


def truncate_heartbeat_log(path: Path | None = None,
                           max_bytes: int = HB_LOG_MAX_BYTES) -> str:
    """#289⑤：heartbeat log 尾部截断（红队#8）——超 max_bytes 保留末尾并对齐到
    行边界（丢半行头防解析撕裂）。原子替换（tmp+os.replace）；目标被并发 append
    句柄占用致替换失败 → OSError 上抛由调用方 [WARN]（housekeep 尽力而为口径）。
    未超限零动作零噪音（返回空串）。path 可注入供自检。"""
    p = path or GATE_HEARTBEAT_LOG
    try:
        size = p.stat().st_size
    except OSError:
        return ""
    if size <= max_bytes:
        return ""
    with p.open("rb") as fh:
        fh.seek(size - max_bytes)
        data = fh.read()
    nl = data.find(b"\n")
    if nl >= 0:
        data = data[nl + 1:]
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)
    return f"[HEARTBEAT] gate-heartbeat.log 截断 {size // 1024}KB → 尾部 {max_bytes // 1024}KB"


_DESK_KEY_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    # 键在空白/全角括注处截断（池名带「（标签）」括注、QUOTA-DEPLETED 带「（429）」——
    # 括注每轮刷新，进键=永不命中；QUOTA-PROBE 短键先例=裸池 id 不带标签括注）
    (re.compile(r"^POOL-UNSTABLE[:：]\s*([^\s（(]+)"), r"POOL-UNSTABLE \1"),
    (re.compile(r"^QUOTA-PROBE ([^\s（(]+)"), r"QUOTA-PROBE \1"),
    (re.compile(r"^DEAD-CHECK #(\d+)"), r"DEAD-CHECK \1"),
    (re.compile(r"^REVIEW-MANDATORY #(\d+)"), r"REVIEW-MANDATORY \1"),
    (re.compile(r"^REVIEW-SEAT-DEAD #(\d+)"), r"REVIEW-SEAT-DEAD \1"),
    (re.compile(r"^REVIEW-DUE #(\d+)"), r"REVIEW-DUE \1"),
    (re.compile(r"^PRECHECK #(\d+)"), r"PRECHECK \1"),
    (re.compile(r"^HOLD #(\d+)"), r"HOLD \1"),
    (re.compile(r"^ZOMBIE\? #(\d+)"), r"ZOMBIE \1"),
    (re.compile(r"^QUOTA-DEPLETED[:：]?\s*([^\s（(]+)"), r"QUOTA-DEPLETED \1"),
)


def desk_key(line: str) -> str:
    """#289③：行类型短键——巡检台去重/限频的键（QUOTA-PROBE 短键先例）。已知行型
    提取「类型+单号/池名」短形态（🔴 升级换行文不变键，复读不重贴）；未知行型取
    首个空白/冒号前词（GATE-PENDING/SESSIONID/ERROR-LOOP/PEAK-HOURS 等单发型自然
    同键）。前导严重度 emoji（🔴🟠 等）先剥再提键——🔴 PLAN-DRAIN 是 PLAN-DRAIN 的
    升级态同键，红行贴完刷新基准、窗内后续灰行照常静默。空行 → 空串。"""
    s = line.strip()
    if not s:
        return ""
    s = re.sub(r"^(?:[🔴🟠🔔🟢⚪🟡✅❌■▲]\s*)+", "", s)
    for pat, fmt in _DESK_KEY_RULES:
        m = pat.match(s)
        if m:
            return fmt.replace(r"\1", m.group(1))
    return re.split(r"[\s：:（]", s, 1)[0][:24]


def desk_escalated(line: str, prev_line: str) -> bool:
    """#289③：数值升级强制放行——🔴 升级标记新现即放行（PLAN-DRAIN 连续空转 ≥3 轮
    红色置顶形态：灰→红是量变到质变，2h 窗不再压它；「已等 X.Xh」类回声老化不算
    升级，照常限频）。"""
    return "🔴" in line and "🔴" not in (prev_line or "")


def desk_post(actions: list[str], *, api_fn=None, now: float | None = None,
              config_file: Path | None = None, ledger_file: Path | None = None,
              red_file: Path | None = None) -> str:
    """#289③⑦：ACTIONS 贴 Gitea 巡检台 issue——去重与限频（系统席#5/红队#4）。

    流程：①ALL-DONE-SLEEP 免贴（⑦休眠指令属调度对话）；②短键去重+类型级
    DESK_REANNOUNCE_H 限频（账本 {短键: {ts, line}}，损坏 fail-open 重报宁重复）+
    🔴 升级强制放行；③启动校验巡检台 issue open（closed/不可达 → 本地红文件落痕
    返回提示行，不抛栈）；④日更单评论原地编辑防膨胀（当日锚评论 PATCH 追加，
    无则 POST 新建）；⑤成功静默（台本身即留痕），失败/降级返回提示行。
    api_fn/config_file/ledger_file/red_file/now 可注入供自检（离线桩不触网）。
    配置缺失（patrol-desk.json 无 {"issue": N}）→ 特性未启用，静默空串。"""
    rows = [ln for ln in actions if ln.strip() and not ln.startswith("ALL-DONE-SLEEP")]
    if not rows:
        return ""
    cfg = config_file or DESK_CONFIG
    led_f = ledger_file or DESK_LEDGER
    red_f = red_file or DESK_RED
    try:
        issue = int((json.loads(cfg.read_text(encoding="utf-8")) or {}).get("issue", 0))
    except (OSError, ValueError):
        return ""  # 未配置=特性关闭（调度席建单后配 patrol-desk.json）
    if issue <= 0:
        return ""
    now_t = time.time() if now is None else now
    try:
        book = json.loads(led_f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        book = {}
    due: list[str] = []
    for ln in rows:
        key = desk_key(ln)
        prev = book.get(key) or {}
        base = _parse_local_ts(prev.get("ts") or "")
        if base is not None and now_t - base < DESK_REANNOUNCE_H * 3600 \
                and not desk_escalated(ln, prev.get("line") or ""):
            continue  # 限频窗内且无升级 → 去重静默
        due.append(ln)
    if not due:
        return ""
    fn = api_fn or api
    try:  # 启动校验：巡检台必须 open（红队#4——closed 单贴不进等于零痕）
        info = fn("GET", f"/repos/{REPO}/issues/{issue}")
        if not isinstance(info, dict) or info.get("state") != "open":
            raise ValueError(f"巡检台 #{issue} 非 open（{info.get('state') if isinstance(info, dict) else '坏回包'}）")
    except Exception as exc:  # noqa: BLE001 — 台不可用降级本地红文件，不抛栈
        try:
            red_f.write_text("\n".join(
                [f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now_t))} "
                 f"DESK-RED: 巡检台 #{issue} 不可用（{exc}）——{len(due)} 行本地落痕："]
                + [f"  - {ln}" for ln in due]) + "\n", encoding="utf-8")
        except OSError:
            pass
        return (f"DESK-POST 降级: 巡检台 #{issue} 不可用（{exc}）——{len(due)} 行落本地红文件")
    stamp = time.strftime("%H:%M", time.localtime(now_t))
    today = time.strftime("%Y-%m-%d", time.localtime(now_t))
    marker = DESK_DAY_MARK.format(date=today)
    append_txt = "\n".join(f"- {stamp} {ln}" for ln in due)
    try:
        cs = fn("GET", f"/repos/{REPO}/issues/{issue}/comments?limit=50")
        cur = next((c for c in (cs or [])
                    if isinstance(c, dict) and (c.get("body") or "").startswith(marker)), None)
        if cur is not None:  # 日更原地编辑（防膨胀：每日至多一条巡检台聚合评论）
            fn("PATCH", f"/repos/{REPO}/issues/{issue}/comments/{cur['id']}",
               {"body": f"{cur.get('body') or ''}\n{append_txt}"})
        else:
            fn("POST", f"/repos/{REPO}/issues/{issue}/comments",
               {"body": f"{marker}\n### 巡检台 {today}（patrol 自动贴）\n\n{append_txt}"})
    except Exception as exc:  # noqa: BLE001 — 贴台失败降级红文件（不抛栈不零痕）
        try:
            red_f.write_text("\n".join(
                [f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now_t))} "
                 f"DESK-RED: 贴台失败（{exc}）——{len(due)} 行本地落痕："]
                + [f"  - {ln}" for ln in due]) + "\n", encoding="utf-8")
        except OSError:
            pass
        return f"DESK-POST 降级: 贴台失败（{exc}）——{len(due)} 行落本地红文件"
    book.update({desk_key(ln): {"ts": time.strftime("%Y-%m-%d %H:%M:%S",
                                                  time.localtime(now_t)),
                                "line": ln} for ln in due})
    try:
        led_f.write_text(json.dumps(book, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass  # 账本写失败=下轮重报（fail-open 宁重复不漏报）
    return ""


def gate_unreachable(exc: BaseException) -> None:
    """#289②：board_state 网络异常兜底——打印 GATE-UNREACHABLE 动作行（首行协议让位：
    调度席/cron 按 GATE-UNREACHABLE 分流）+逐轮追加 gate-pending.txt（断网轮留痕，
    不抛栈不零痕），Gitea 恢复后首个成功轮消化（gate_pending_consume）。history 同步
    落痕（元复盘可见断网轮），版本行收尾不变。"""
    now_s = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        with GATE_PENDING.open("a", encoding="utf-8") as fh:
            fh.write(f"{now_s} board_state 失败: {exc!r}\n")
    except OSError:
        pass
    _log_history("gate", f"GATE-UNREACHABLE: {exc!r}")
    print(f"GATE-UNREACHABLE: Gitea 不可达（{exc}）——本轮巡检跳过，断网轮已落盘"
          "（恢复后下轮消化）")
    print(version_line())


def gate_pending_consume(actions: list[str]) -> None:
    """#289②：恢复轮消化 gate-pending.txt——存在即删并出可解释动作行（断网轮数+
    起始时刻+历时），断网期不零痕；读取失败按无 pending（宁静默不误报）。"""
    try:
        lines = [ln for ln in GATE_PENDING.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        return
    first = lines[0].split(" ", 1)[0] if lines else ""
    base = _parse_local_ts(first)
    span = (f"，历时 ~{(time.time() - base) / 60:.0f}min" if base is not None else "")
    try:
        GATE_PENDING.unlink()
    except OSError:
        pass
    actions.append(f"GATE-PENDING 已消化：断网 {len(lines)} 轮未巡检（自 {first}{span}）"
                   "——本轮恢复巡检")


# #524 M-2：gate 防重入门间隔（min）——距上一条 history gate 轮不足该值即轻量跳过。
# 单轨 schtasks 节拍 20min（SKILL.md 3.5）下永不触发；只拦「双触发源错相背靠背」
# （第三十二窗实测 :x4 cron 残留轨与 :x7 schtasks 轨错相 ~3min，窗内 42 轮 gate
# 近半为 3min 内重复扫描，#518 双门公告 74s 二连即其产物）。跳过轮照落 history
# （evt=False 不烧 META-REVIEW 触发预算）+ 版本行（哨兵内容判活签名不断）；
# MB_GATE_FORCE=1 强制全扫（人工调试/部署后立即复扫用）。
GATE_MIN_INTERVAL_MIN = 10


def _gate_dedup_skip(*, now: float | None = None,
                     history: list | None = None,
                     force: str | None = None) -> bool:
    """#524 M-2：gate 防重入门——上一 gate 轮 <GATE_MIN_INTERVAL_MIN 分钟则轻量跳过。

    patrol.lock（#289①）只防并发重叠，防不了错相数分钟的背靠背双扫：cron 残留轨
    （:x4 系，SKILL.md 3.5 红队#7「跑满 24h 删 cron 保险丝」逾期未删，schtasks
    2026-09-01 12:47 上线后已双轨 5 天）与 schasks 轨（:x7 系）每 20min 各扫一遍，
    全量看板+进程+评论 API 双倍燃烧、history 双倍噪声、DEAD-CHECK 双门公告
    （#518 01:46:59+01:48:05 实证）。本门在 board_state 拉网前判定：跳过轮落
    GATE-DEDUP 痕（evt=False）+ 版本行后退出；强制重扫=MB_GATE_FORCE=1。
    now/history/force 可注入供自检（缺省读真实 history/env，零额外读盘——
    _read_history_entries 本就有 gate 内多路消费）。"""
    if (force if force is not None
            else os.environ.get("MB_GATE_FORCE", "").strip()) not in ("", "0"):
        return False
    ts = time.time() if now is None else now
    recs = history if history is not None else [rec for _, rec in _read_history_entries()]
    last_gate_ts: float | None = None
    for rec in recs:
        if isinstance(rec, dict) and rec.get("cmd") == "gate" and rec.get("ts"):
            last_gate_ts = _parse_local_ts(str(rec["ts"])) or last_gate_ts
    if last_gate_ts is None:
        return False
    gap_min = (ts - last_gate_ts) / 60.0
    if gap_min >= GATE_MIN_INTERVAL_MIN:
        return False
    reason = (f"GATE-DEDUP: 距上一 gate 轮 {gap_min:.1f}min < "
              f"{GATE_MIN_INTERVAL_MIN}min——双触发源防重入轻量跳过"
              "（#524 M-2；强制重扫=MB_GATE_FORCE=1）")
    _log_history("gate", reason, now=ts, event=False)
    print(reason)
    print(version_line())
    return True


def cmd_gate() -> None:
    if _gate_dedup_skip():  # #524 M-2：双触发源防重入——全扫描前置，省 API/算力
        return
    try:  # #289②：网络兜底——board_state 拉取失败不抛栈，GATE-UNREACHABLE+pending 落盘
        board = board_state()
    except Exception as exc:  # noqa: BLE001 — 网络异常是预期态（Gitea 检修/断网）
        gate_unreachable(exc)
        return
    runs = load_runs()
    runs_at_load = json.loads(json.dumps(runs, ensure_ascii=False))  # #718 M-1：轮首快照（三方合并 base）
    actions: list[str] = []
    gate_pending_consume(actions)  # #289②：恢复轮消化断网期 pending（可解释落痕）
    # A(#130)：REVIEW-DUE 交付检测先行——输出置顶（优先于 SPAWN-READY 等一切动作）
    due: list[str] = []
    try:
        due = detect_review_due(board, runs)
    except Exception as exc:  # noqa: BLE001 — 检测故障不阻断其余巡检
        actions.append(f"REVIEW-DUE 检测异常: {exc!r}")
    due_set = set(due)
    # B(#130)+E1(#195)：预检先行并回传链级元数据——REVIEW-DUE 动作行据此渲染分流建议
    #（原在 gate 末尾；#195 E1 起前移：流转行与预检结论/链级需同轮一致）
    pre_meta: dict[str, dict] = {}
    chain_persisted = False  # F1/G 卡数据源：预检链级落账 runs[n]["chain"]
    for n in due:
        meta_d: dict = {}
        try:
            import precheck  # noqa: PLC0415 — 与 patrol 同目录，延迟导入避免常态开销
            body, red = precheck.run_precheck(
                int(n), runs.get(n, {}).get("branch", ""),
                tier=issue_tier(n, (board.get(n) or {}).get("tier", "")), out=meta_d)
            posted = precheck.post_comment(int(n), body)
            pre_meta[n] = meta_d
            if meta_d.get("chain"):
                runs.setdefault(n, {})["chain"] = meta_d["chain"]
                chain_persisted = True
            actions.append(f"PRECHECK #{n}（{'有红项——待调度席裁决' if red else '机械项全绿'}，"
                           + ("评论已贴）" if posted else "10 分钟内已贴过——去重跳过）"))
        except Exception as exc:  # noqa: BLE001 — 预检故障只上报，不阻断 gate
            actions.append(f"PRECHECK #{n} 异常: {exc!r}——请调度席手工跑 precheck.py {n}")
    review_marked = False  # #187 F：本轮新落 reviewSince 基准（有则持久化 runs）；
    # #208 W3 起流转路径也落基准，故提前到 due 流转循环之前
    cycle_moved = False  # #215 W-B：审查轮内基准前移（有则持久化 runs）
    dc_marked = False  # t281 F3：本轮新落 dcAnnouncedAt 限频基准（有则持久化 runs）
    for n in due:
        held = (runs.get(n, {}).get("labelHeld") == "S-审查")  # #256 W-B：REWORK 重交付回诊
        # #341 M-1：S-审查 无打标通路的 REWORK 重交付（原会话续跑修复形态）——同补扫，
        # recallReceiptId 一次性闸已由 detect_review_due 落入 runs[n]，此处随
        # _reset_review_baseline→review_marked 的既有持久化路径一并落盘
        recall = (not held and (board.get(n) or {}).get("state")
                  in ("S-审查", "S-返工"))  # #495 M-2：S-返工 补扫同入 recall 语义
        actions.append(transition_review(n, pre_meta.get(n), held=held, recall=recall,
                                         state=(board.get(n) or {}).get("state", "")))
        if held:
            runs[n].pop("labelHeld", None)  # 一次性叫审——触发即清，防下轮重报
        if _reset_review_baseline(runs.setdefault(n, {})):  # #208 W3：流转即落基准
            review_marked = True
    # #184 D：QUOTA-DEPLETED 报警——任一池 depleted → ACTIONS；全池耗尽置顶红色
    # （置顶优先于 REVIEW-DUE：派单通道瘫痪时调度席第一眼要看到根因）
    # #208 W5：连计压缩同文重复行——滑窗单源上提（#495 M-1）：QUOTA 压缩与
    # SENTINEL-RED 复读压缩（sentinel_watch_note）共用同一 50 轮窗，零额外读盘
    # #560 M-1：滑窗改走 _recent_gate_summaries()（gate 动作轮单源，含 GATE-DEDUP
    # 过滤）——原全量尾 50 域在双相位交错稳态下连计恒断档（本窗 4 个纯复读
    # QUOTA-DEPLETED 轮烧 evt 预算实证），与 #351 W4「gate 同源连扫」教训同批收口
    try:
        prev_summaries = _recent_gate_summaries()
    except Exception:  # noqa: BLE001 — 滑窗读取故障不阻断轮（复读压缩退化为首见全文）
        prev_summaries = []
    try:
        q_urgent, q_normal = quota_state.quota_gate_actions()
        q_urgent = [a + _quota_repeat_suffix(a, prev_summaries) for a in q_urgent]
        q_normal = _gate_quota_normal(q_normal, prev_summaries)  # #265 W-A2：行+后缀组合序锁死
        for a in reversed(q_urgent):
            actions.insert(0, a)
        actions.extend(q_normal)
    except Exception as exc:  # noqa: BLE001 — 账本故障不阻断其余巡检
        actions.append(f"QUOTA-CHECK 异常: {exc!r}")
    # F 卡 F1（#195 T3 发现①）：REVIEW-MANDATORY 置顶红行——插在配额行之前（最顶），
    # 协调人「看不出来是不是在被审查」质询指向的流程真空就此闭合
    rm_before = {n: ((runs.get(n) or {}).get("rmAnnouncedAt"),
                     (runs.get(n) or {}).get("rsdAnnouncedAt")) for n in runs}
    try:
        for m in reversed(_review_mandatory_lines(board, runs,
                                                  prev_summaries=prev_summaries)):
            actions.insert(0, m)
    except Exception as exc:  # noqa: BLE001 — 检测故障只上报不阻断 gate
        actions.append(f"REVIEW-MANDATORY 检测异常: {exc!r}")
    rm_marked = any(((runs.get(n) or {}).get("rmAnnouncedAt"),
                     (runs.get(n) or {}).get("rsdAnnouncedAt")) != rm_before.get(n)
                    for n in runs)  # #227 W-F：限频基准有落账才写盘（#605 M-2 含 rsd 基准）
    # #301 增补 B：opencodego 11 天窗口提醒随池退场作废删除（OPENCODEGO-WINDOW 行不再输出）
    filled = backfill_session_ids(runs)
    if filled:
        actions.append(f"SESSIONID 回填 {filled} 条（返工记忆链修复）")
    now = time.time()
    for n, v in runs.items():
        if n in due_set:
            continue  # REVIEW-DUE 已置顶报告，不再重复 DEAD-CHECK
        info = board.get(n, {})
        alive = pid_alive(v.get("pid"), v.get("startedAt"))
        if not info:
            continue
        # 元复盘修复（2026-08-28 首次 META-REVIEW）：issue 已关但 runs 状态仍 running → 静默修正
        if info.get("closed") and v.get("status") == "running":
            v["status"] = "merged"
            v["closedAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
            continue  # 已修正，不进后续判定
        # ① 待审/待查：开着 + 进程死/未知
        if not info.get("closed") and alive is False and v.get("status") == "running":
            label = info.get("state", "")
            if v.get("turnStatus") == "done" or label == "S-审查":
                had_ts = bool(v.get("reviewSince"))
                cycle_moved = _refresh_review_cycle(  # #215 W-B：停滞度基准前移
                    v, _fetch_last_comment(n)) or cycle_moved
                wait = _review_wait_note(v, now)
                review_marked = review_marked or not had_ts
                # #243 W-B：首见必报；活跃期（停滞 <0.5h，T3 报告/处置刚贴）静默叫审；
                # t281 F3：停滞期同单限频（DC_REANNOUNCE_H 内静默超时重报，#258 五连 echo）
                if (not had_ts or not _review_active(v, now)) and _dc_echo_due(v, now):
                    # #613 M-1：跨人工评论证据在卷判定（#578 实证 _receipt_scan 截停失明）；
                    # #341 M-2：证据就绪→建议改终裁
                    rpt_after = _report_on_record(n)
                    # #427 W1：非首见且停滞未升级 → 复读行附固定语（纯复读轮 evt=False）；
                    # 停滞 ≥DC_STALL_ESCALATE_H → DISPATCH-STALL 升级语（计事件）
                    # #630 M-1：rpt_after=False 时短路伴生判定「REWORK 终裁后待重交付」
                    # 态并改写尾巴（True 短路零额外拉取；查询失败回落叫审口径）
                    tail = _dc_nag_tail(n, rpt_after, stall_h=_review_wait_hours(v, now),
                                        repeat=bool(v.get("dcAnnouncedAt")),
                                        rework_wait=not rpt_after and _rework_wait_on_record(n))
                    actions.append(f"DEAD-CHECK #{n}（已交付待审{wait}——{tail}）")
                    _mark_dc_announced(v, now)
                    dc_marked = True
            elif label in HOLD_LABELS:
                actions.append(_hold_echo(n, label))  # #247 W-B：复读压缩
            elif (receipt_scan := _receipt_scan(n))[0] \
                    or (full_rec := _receipt_on_record(n))[0]:
                # #153 B：未交分支回执回退——env 通道无 turnStatus，REVIEW-DUE 检测异常/
                # 非 S-执行中标签路径下，按交付回执判「已交付待审」（窗口内 12 次误报收官）；
                # #243 W-D：判定改新→旧倒查（审查动静掩蔽回执不再误报，#231 形态）
                # #638 ①：保守走查未命中时全卷倒查兜底——#585 实证 2026-09-12 23:27
                # 调度席勘正（非审查非回执夹层）截停保守走查 → 「未交——recover
                # --execute」误判被 cron 机械执行 → 23:47 误续跑；命中即按已交付待审
                # 分类（根因③ patrol 侧半边：gate 不再给机械执行链喂误判建议）
                last = receipt_scan[0] or full_rec[0]
                had_ts = bool(v.get("reviewSince"))
                # #215 T3 D2：返回值必须并入 cycle_moved——本分支（env 通道回执回退）此前
                # 丢弃返回值，S-审查 态内返工重交付的基准前移不持久化（echo 靠前移后即时
                # 计算仍正确，runs.json 留旧值→下轮 gate 重演同幕）
                cycle_moved = _refresh_review_cycle(  # #215 W-B：S-审查 态内返工重交付→基准前移到新回执
                    v, last) or cycle_moved
                wait = _review_wait_note(v, now)
                review_marked = review_marked or not had_ts
                # #243 W-B：首见必报；活跃期（停滞 <0.5h）静默叫审；t281 F3 同款限频
                if (not had_ts or not _review_active(v, now)) and _dc_echo_due(v, now):
                    if receipt_scan[0]:
                        # 保守命中：seen_report 信号+尾巴原口径零变化（零额外拉取）
                        tail_rpt, tail_rw = receipt_scan[1], False
                        src = "倒查命中交付回执，env 通道无 turnStatus 亦按交付判定"
                    else:
                        # #638 ①全卷命中：报告/返工态判定补齐（#613/#630 M-1 同源信号）
                        # ——REWORK 待重交付态尾巴如实指调度席重派（勿重叫审），
                        # 叫审建议对该态属空转指挥（#583 15:45 实证）
                        tail_rpt = _report_on_record(n)
                        tail_rw = (not tail_rpt) and _rework_wait_on_record(n)
                        src = "全卷倒查命中交付回执（跨非审查夹层，#638 守卫同源）"
                    # #427 W1：同上——复读回声化+停滞升级（对称 S-审查 标签路径）
                    tail = _dc_nag_tail(n, tail_rpt, stall_h=_review_wait_hours(v, now),
                                        repeat=bool(v.get("dcAnnouncedAt")),
                                        rework_wait=tail_rw)
                    actions.append(f"DEAD-CHECK #{n}（已交付待审{wait}——{src}；{tail}）"
                                   + _stuck_label_flow(n, label))  # #638 ②滞留标签补流转
                    _mark_dc_announced(v, now)
                    dc_marked = True
            else:
                actions.append(_dc_dead_line(n, v))  # #405 M-1：真实状态+复读压缩
        # ② 僵尸：issue 已关但 pid 活（仅近期单；PID 复用防误杀——只提示核对不自动杀）
        if info.get("closed") and alive is True and v.get("status") == "running":
            try:
                age_h = (now - time.mktime(time.strptime(
                    v.get("startedAt", "2000-01-01 00:00:00"), "%Y-%m-%d %H:%M:%S"))) / 3600
            except ValueError:
                age_h = 1e9
            if age_h < 24:
                actions.append(f"ZOMBIE? #{n} pid={v['pid']}（先 tasklist/FI 核对进程名属 zcode/node 再 taskkill，"
                               f"杀后把 runs 该条 status 置 zombie-cleaned）")
    # #474 M-1：活挂嫌疑探针（CPU 增量口径）——DEAD-CHECK 只看 pid 死亡，#473 首席
    # 活挂 3h 十二轮 no-action 零告警的盲区补丁；采样落 runs（live_marked 并入落账）
    live_marked = False
    try:
        live_lines, live_marked = liveness_scan(runs)
        actions.extend(live_lines)
    except Exception as exc:  # noqa: BLE001 — 探针故障只上报，不阻断其余巡检
        actions.append(f"LIVENESS-CHECK 异常: {exc!r}")
    if is_peak():
        # #405 M-2：峰时同文复读压缩（_quota_repeat_suffix 同款，静态文案逐字
        # 复读首见全文、复读附「（同上轮，已连续 N 轮）」——2026-09-03 窗 13 轮同文
        # （首见全文+复读 12 轮）实证；压缩行含「（同上轮，已连续」标记 → evt 静默判定可依）
        actions.append("PEAK-HOURS（13:30-18:00 工作日 3x 额度）——**暂停新 spawn**，在跑单等完工；"
                       "非峰时（18:00 后）再恢复派单"
                       + _quota_repeat_suffix(
                           "PEAK-HOURS（13:30-18:00 工作日 3x 额度）——**暂停新 spawn**，在跑单等完工；"
                           "非峰时（18:00 后）再恢复派单",
                           prev_summaries=_recent_gate_summaries()))
    if (review_marked or chain_persisted or cycle_moved or rm_marked or dc_marked
            or live_marked or filled):  # live_marked：#474 M-1 liveness 采样落账；filled：#718 M-1 回填落账
        # #187 F：reviewSince 基准 + #195 F1 链级落账 + #227 W-F 限频基准 +
        # t281 F3 dcAnnouncedAt 限频基准（顺带终态修正）；#718 M-1 改三方合并——
        # 本函数自 4130 行 load 至此已历数分钟 issue API，整体回写会把窗口期
        # app-server 的 C2/done 写入滚回（650/663/687-review 台账矛盾实锤）
        merge_save_runs_atomic(runs_at_load, runs)
    # 空席+排队检测（2026-08-28 元复盘修复：巡检要主动派发而非只报问题）
    running = sum(1 for v in runs.values()
                  if pid_alive(v.get("pid"), v.get("startedAt")))
    free_seats = 3 - running  # 工单席上限 3（即席任务不占席——协调人 2026-08-29 裁定）
    queued = queued_spawnable(board, runs)  # #187 A：过滤已关单与在跑记录（#183 形态）
    if free_seats > 0 and queued and not is_peak():
        # #247 W-C：评论级 HOLD 甄别——调度席 HOLD 裁决（#241 形态）不广告不补席
        spawnable, held = _partition_held(queued)
        if spawnable:
            actions.append(f"SPAWN-READY: {free_seats} 空席 + {len(spawnable)} 排队"
                           f"（{','.join(sorted(spawnable, key=int))}）"
                           "——立即按优先级 spawn 补席" + _queue_age_note(board, spawnable))
        if held:
            actions.append("SPAWN-HELD: " + "、".join(f"#{n}←{held[n]}" for n in sorted(held, key=int))
                           + "——调度席评论级 HOLD，不广告不补席（HOLD 解除/标签流转后自动回 SPAWN-READY）")
    blocked = dep_blocked_queued(board)  # #227 W-E：前置未合不广告，但留一行可解释的静默
    if blocked:  # #305 J-1：复读压缩——不传 prev_summaries（gate 段现值未过滤 cmd，
        # 混扫会被 housekeep 轮 1:1 交错断档；函数内自读并过滤 cmd=gate 同 _hold_echo）
        actions.append(_deferred_echo(blocked))
    sg = spawn_gated_line(board)  # #314 M-1：登记/放行门槛单——可解释静默+复读压缩
    if sg:
        actions.append(sg)
    # #261 PLAN-DRAIN：产品池空转检测——置顶动作行（协调人 2026-09-01 令「空转一晚上
    # 是巨大浪费，要解决」；连续 ≥3 轮升级 🔴 红色置顶，账本 patrol-plan-drain.txt）
    pd_line, pd_ok = "", True
    try:
        pd_line = plan_drain_check(board)
        if pd_line:
            actions.insert(0, pd_line)
    except Exception as exc:  # noqa: BLE001 — 检测故障只上报不阻断 gate
        pd_ok = False  # #267：检测故障轮不宣布休眠（休眠四条件之一不可知即不判全清）
        actions.append(f"PLAN-DRAIN 检测异常: {exc!r}")
    # #267 A DECISION-PENDING：决策队列检测——置顶（压 PLAN-DRAIN 一头：等协调人的
    # 事最优先转达）；同单 2h 限频防刷屏（W-F 同机制，账本 patrol-decision.json）
    dp_pending = False
    try:
        dp_pending = bool(decision_pending_nums(board))
        dp = decision_pending_check(board)
        if dp:
            actions.insert(0, dp)
    except Exception as exc:  # noqa: BLE001 — 检测故障只上报不阻断 gate
        actions.append(f"DECISION-PENDING 检测异常: {exc!r}")
    # #269 PLAN-STALE：计划快照停更检测——HUD 计划页失真根治（协调人 2026-09-01 反馈
    # 「HUD 计划内容感觉不对」，plan_status 停更 19h 实锤）；普通动作行不置顶（非紧急，
    # 且不动 PLAN-DRAIN 置顶语义）
    try:
        ps = plan_stale_check(board)
        if ps:
            actions.append(ps)
    except Exception as exc:  # noqa: BLE001 — 检测故障只上报不阻断 gate
        actions.append(f"PLAN-STALE 检测异常: {exc!r}")
    # #305 J-2：DEPLOY-STALE 部署漂移——合并（Gitea 侧）与部署（主工作树 pull）是
    # 两个动作，连续两窗实证 v3.21/v3.22 合入后整晚未部署（v3.22 账本保护生产未生效）；
    # HEAD 只读零写、API/git 异常函数内 fail-open 静默
    try:
        ds = deploy_stale_check()
        if ds:
            actions.append(ds)
    except Exception as exc:  # noqa: BLE001 — 检测故障只上报不阻断 gate
        actions.append(f"DEPLOY-STALE 检测异常: {exc!r}")
    # #323 PLAN-DRIFT：计划漂移机械检测——快照↔看板↔章程三面一致性（协调人 2026-09-02
    # 令「一个小时检查一次计划」；60min 频控账本 plan-drift-last.txt，命中频控尾注
    # drift-check deferred 供心跳对账；零漂移=零动作行对齐 PLAN-STALE 静默惯例；
    # 复用本轮 board_state 零重复拉板；普通动作行不置顶，同 PLAN-STALE）
    drift_note = ""
    try:
        drift_lines, drift_note = plan_drift_check(board)
        actions.extend(drift_lines)
    except Exception as exc:  # noqa: BLE001 — 检测故障只上报不阻断 gate
        drift_note = "drift-check error（异常见 PLAN-DRIFT 检测异常行）"
        actions.append(f"PLAN-DRIFT 检测异常: {exc!r}")
    # AVEVA 错误循环检测（协调人 2026-08-29 令：巡检要能检查出工人卡在错误里）
    import glob
    error_logs = sorted(glob.glob(
        r"C:\Users\Public\Documents\AVEVA\USERDATA\AVEVA_Application_Error*.log"),
        key=os.path.getmtime)
    if len(error_logs) >= 3:
        recent = [f for f in error_logs if time.time() - os.path.getmtime(f) < 1800]
        if len(recent) >= 3:
            actions.append(f"ERROR-LOOP: 30 分钟内 {len(recent)} 个 E3D Application Error "
                           f"(最新: {Path(recent[-1]).name})——立即 taskkill 所有 AVEVA 进程+检查 worker 是否在盲目重试")

    # t281 F1：看板已有 open 元复盘单（标题「元复盘 patrol-」前缀）即在办——
    # 去重闸入参；板查询失败不影响（board 已在上文构造，异常时 meta_open 取 False 保守照报）
    try:
        meta_open = any(
            not (info or {}).get("closed")
            and ((info or {}).get("title") or "").startswith("元复盘 patrol-")
            for info in board.values())
    except Exception:  # noqa: BLE001
        meta_open = False
    meta_reason = _meta_review_due(meta_open=meta_open)
    if meta_reason:
        # #474 M-6：滑窗走 _recent_gate_summaries()（gate 轮全量单源）——配额节的
        # prev_summaries 在 try 块内定义，quota 异常路径下未赋值不可复用
        actions.append(_meta_due_line(meta_reason, _recent_gate_summaries()))
    try:  # #195 D4：每日首轮 HANDOFF-DUE（聚合当日工人 handoff+看板快照）
        hd = handoff_due(board)
        if hd:
            actions.append(hd)
    except Exception as exc:  # noqa: BLE001 — 聚合故障不阻断 gate
        actions.append(f"HANDOFF-DUE 异常: {exc!r}")
    # #267 B：巡检休眠判定——四条全立输出 ALL-DONE-SLEEP（处置见 SKILL.md 调度循环节：
    # 调度席停 cron+通知协调人一次；PLAN-DRAIN 检测故障轮按已触发口径不休眠）
    try:
        sl = sleep_check(board, plan_drain_fired=bool(pd_line) or not pd_ok,
                         decision_pending=dp_pending, meta_due=bool(meta_reason))
        if sl:
            actions.append(sl)
    except Exception as exc:  # noqa: BLE001 — 判定故障只上报不阻断 gate
        actions.append(f"ALL-DONE-SLEEP 判定异常: {exc!r}")
    try:  # #289④：哨兵反查（互查另一半）——哨兵停摆/红文件在册 → 动作行
        sn = sentinel_watch_note(prev_summaries=prev_summaries)  # #495 M-1 复读压缩
        if sn:
            actions.append(sn)
    except Exception as exc:  # noqa: BLE001 — 检测故障只上报不阻断 gate
        actions.append(f"SENTINEL 检测异常: {exc!r}")
    try:  # #289③⑦：ACTIONS 贴巡检台（短键去重+2h 限频+🔴 升级放行；SLEEP 免贴；
        # 未配 patrol-desk.json=特性关闭静默）
        dn = desk_post(actions)
        if dn:
            actions.append(dn)
    except Exception as exc:  # noqa: BLE001 — 贴台故障只上报不阻断 gate
        actions.append(f"DESK-POST 异常: {exc!r}")
    _emit_gate(actions, tail_note=drift_note)  # #323：尾注随出口落心跳日志


def cmd_digest() -> None:
    board = board_state()
    runs = load_runs()
    counts: dict[str, int] = {}
    for v in board.values():
        counts[v["state"]] = counts.get(v["state"], 0) + 1
    print("看板:", " ".join(f"{k}×{v}" for k, v in sorted(counts.items())))
    print("在跑会话:")
    for n, v in runs.items():
        if pid_alive(v.get("pid"), v.get("startedAt")):
            thought = v.get("thoughtLevel") or v.get("thought") or "(env默认)"
            # #474 M-1：累计与增量双读数——#473 事故调度席单看累计值误判「干活中」；
            # 增量取 gate 落账的上轮采样差分（digest 只读不落账，不与 gate 抢状态）
            prev = v.get("liveness") or {}
            cpu_now = _proc_cpu_sec(v.get("pid"))
            delta = ""
            if cpu_now is not None and isinstance(prev.get("ts"), (int, float)) \
                    and isinstance(prev.get("cpu"), (int, float)):
                delta = (f" Δcpu={cpu_now - float(prev['cpu']):.1f}s"
                         f"/Δt={(time.time() - float(prev['ts'])) / 60:.0f}min")
            cpu_s = f" cpu累计={cpu_now:.0f}s" if cpu_now is not None else " cpu累计=?"
            print(f"  #{n} {v['model']} 通道={v.get('channel', 'env')} 思={thought} "
                  f"pid={v['pid']} 起={v['startedAt']}{cpu_s}{delta}")
    live = [n for n, v in runs.items() if pid_alive(v.get("pid"), v.get("startedAt"))]
    meta = comments_meta(live)
    print("最新评论时刻:", " ".join(f"#{n}={at[11:16] or '无'}" for n, at in meta.items()) or "（无在跑）")
    print(version_line())  # #217：版本可观测（digest 与 gate 同末行口径）


def _probe_one(pool: str) -> str:
    """#184 D 缺省探测实现：凭据解析单源 quota_state（load_v2_config/pool_opts，
    #191：零 spawn 依赖——spawn 顶层 reconfigure stdio 在 pythonw 下炸且防 import 环）→
    quota_state.probe_pool 轻量 GET（不耗模型额度）；200 且余额>0 即恢复 ok、
    200+余额=0 → depleted（#191 D）、429 续期退避、401/无凭据不改状态；
    #246：403/404/5xx/不可达 → unstable（fail-closed 派单避开，次轮探测过再回队）。"""
    key = quota_state.canon(pool)
    opts = quota_state.pool_opts(key)
    if opts is None:
        return "no-creds"
    return quota_state.probe_pool(key, opts["apiKey"], opts["baseURL"])


def quota_recover_probes(probe_fn=None, state=None, now=None,
                         prev_summaries: list[str] | None = None) -> list[str]:
    """#184 D：housekeep 顺带半窗恢复探测——对到期（recover_probe_due<=now）的
    depleted/unstable 池跑 quota-probe 同径探测，探测通过即恢复 ok。可注入
    probe_fn/state/now/prev_summaries 供自检；返回动作行（一行一池，零到期返回
    空表零噪音）。#256 W-A：连续同态失败退避行压缩——键=「QUOTA-PROBE <池id>」
    （不带 →/标签：全文行形态「QUOTA-PROBE <池id>（标签） →」、压缩行形态
    「QUOTA-PROBE <池id> →」均含短键，自压缩不断档；verdict 在
    http_404/unreachable 间翻转仍算同态——gate 🟠 行已带新鲜判定；恢复 ok 恒全文），
    首见全文、复读丢静态标签括注落「第 N 次退避续期」。#300 I-4：第 N 计数主路径
    改 quota_state 落盘计数（consec_fail/consec_429，含本轮），history 滑窗 streak
    仅作无计数 verdict 的回退（滑窗稀释/退避断档会递减失真，窗口实测 13→12→11）。"""
    fn = probe_fn or _probe_one
    st = quota_state.load_state() if state is None else state
    if prev_summaries is None:
        prev_summaries = [(rec or {}).get("summary") or ""
                          for _, rec in _read_history_entries()[-50:]
                          if (rec or {}).get("cmd") == "housekeep"]
    lines = []
    for p in quota_state.due_probe_pools(st, now):
        try:
            verdict = fn(p)
        except Exception as exc:  # noqa: BLE001 — 单池失败不阻断其余探测
            verdict = f"error({exc!r})"
        label = quota_state.POOL_LABELS.get(p, p)
        if verdict == "ok":
            lines.append(f"QUOTA-PROBE {label} → {verdict}（恢复 ok）")
            continue
        tail = ("（仍 depleted，探测退避续期）" if verdict == "rate_limited" else
                ("（仍端点异常，探测退避续期）" if quota_state.is_endpoint_fail(verdict)
                 else ""))
        if not tail:
            lines.append(f"QUOTA-PROBE {label} → {verdict}")
            continue
        # #300 I-4：连计有状态化——主路径用 quota_state 落盘计数（consec_fail/
        # consec_429，真实路径 record_probe 已在本次探测时递增，含本轮），单调可信、
        # 退避静默期不清零；无计数 verdict（depleted 等不入账连续数的）回退旧
        # history 滑窗 streak。窗口实证旧口径失真：[-50:] 滑窗被 gate 轮稀释+
        # 未到期探测轮静默断链 → 连续失败期显示 13→12→12→11→首见 递减（模拟逐轮
        # 复现，2026-09-01 18:55-21:17 生产 history）。
        key = f"QUOTA-PROBE {p}"
        live = quota_state.load_state() if state is None else state
        e_live = live.get(p) or {}
        if quota_state.is_endpoint_fail(verdict):
            n = int(e_live.get("consec_fail") or 0)
        elif verdict == "rate_limited":
            n = int(e_live.get("consec_429") or 0)
        else:
            n = 0
        if n < 2:
            streak = 0
            for prev in reversed(prev_summaries):
                if key in prev:
                    streak += 1
                else:
                    break
            n = streak + 1 if streak else 0
        lines.append(f"QUOTA-PROBE {label} → {verdict}{tail}" if not n else
                     f"QUOTA-PROBE {p} → {verdict}（第 {n} 次退避续期）")
    return lines


def snapshot_ledgers(now: float | None = None, src_dir: Path | None = None,
                     snap_dir: Path | None = None, keep: int = SNAPSHOT_KEEP,
                     min_interval: float = SNAPSHOT_MIN_INTERVAL) -> str:
    """#193 B1：关键账本每小时快照（housekeep 顺带步骤）。

    把 _dispatch 顶层账本文件（SNAPSHOT_FILES，缺席者静默跳过）复制到
    snapshots/<YYYYMMDD_HHMMSS>/，滚动保留 keep 份；距上份快照不足 min_interval
    秒则零噪音跳过（返回空串）。上次快照时刻=目录名解析（无独立标记文件，
    外来物/损坏名不参与计时，自愈）。now/src_dir/snap_dir/keep 可注入供自检。
    只复制绝不动原账本；单文件复制失败不阻断其余（尽力而为口径同 housekeep 全节）。
    """
    src = Path(src_dir) if src_dir else RUNS.parent
    dst = Path(snap_dir) if snap_dir else SNAPSHOTS
    ts = now if now is not None else time.time()
    last = 0.0
    if dst.is_dir():
        for d in dst.iterdir():
            if not _SNAPSHOT_DIR_RE.match(d.name):
                continue
            try:
                last = max(last, datetime.strptime(d.name, "%Y%m%d_%H%M%S").timestamp())
            except ValueError:
                continue
    if ts - last < min_interval:
        return ""
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime(ts))
    target = dst / stamp
    target.mkdir(parents=True, exist_ok=True)
    n = 0
    for name in SNAPSHOT_FILES:
        f = src / name
        if f.is_file():
            shutil.copy2(f, target / name)  # copy2 留 mtime——恢复后时间线仍可读
            n += 1
    snaps = sorted((d for d in dst.iterdir()
                    if d.is_dir() and _SNAPSHOT_DIR_RE.match(d.name)),
                   key=lambda d: d.name)
    for d in snaps[:-keep] if len(snaps) > keep else []:
        shutil.rmtree(d, ignore_errors=True)
    return f"[SNAPSHOT] 账本快照 → snapshots/{stamp}（{n} 个文件，滚动保留 {keep} 份）"


VERSION_LAG_RE = re.compile(
    r"(t\d+-meta-[^\s@，、；()）]+)@([0-9a-f]{7,12})\s+patrol\s+v(\d+(?:\.\d+)+)")


def _version_tuple(txt: str) -> tuple:
    return tuple(int(x) for x in txt.split("."))


def version_lag_lines(repo: "Path | None" = None,
                      log_fn=None, deployed: str | None = None) -> list[str]:
    """#321 M-3：元复盘改进批次登记-部署积压报警（[VERSION-LAG] 行，无积压返回 []）。

    W2 三连窗实证（#312 W2 部署滞后→#314 W2 v3.24+v3.25 双支未合→#321 窗口
    history 全程 v=3.23，v3.24/v3.25/v3.26 三支未合）：改进批次合入无在带报警，
    每窗元复盘都重新发现同一积压（报警器一直在抽屉里）。

    信号源=main 自身 git log 的「改进指针」：本仓元复盘规约（meta_review_template
    任务三+#312/#314 报告提交信息先例）要求报告提交主题携带
    「<分支>@<sha> patrol v<版本>」，main 合并即登记、MAIN_REPO 本地 log 白拿
    （离线零网络零写入）。判据=纯版本对照：登记的最高改进版本 > 本机已部署版
    （模块 __version__，即运行中代码）才报警——(a) 老批次换形落主干/版本追平
    自动静默不假警；(b) 「已登记未合/未部署」持续在报（W2 本义），部署完成
    （MAIN_REPO patrol.py 追平）行自然消失。git log 失败/无指针 → 静默 []
    （不产假噪音）。log_fn/deployed 可注入（自检离线桩）。"""
    repo = repo or MAIN_REPO
    deployed_v = _version_tuple(deployed) if deployed else _version_tuple(__version__)
    try:
        if log_fn is None:
            def log_fn():
                r = subprocess.run(
                    ["git", "log", "--max-count=80", "--format=%s"],
                    cwd=str(repo), capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=20)
                if r.returncode != 0:
                    raise RuntimeError(r.stderr[-120:])
                return r.stdout.splitlines()
        subjects = log_fn() or []
    except Exception:  # noqa: BLE001 — 读取失败=放弃本轮报警，绝不产假噪音
        return []
    best: dict[str, tuple] = {}
    for s in subjects:
        for m in VERSION_LAG_RE.finditer(s or ""):
            ver = _version_tuple(m.group(3))
            if m.group(1) not in best or ver > best[m.group(1)][1]:
                best[m.group(1)] = (m.group(2), ver)
    lag = [f"{name}@{sha}(v{'.'.join(map(str, ver))})"
           for name, (sha, ver) in sorted(best.items())
           if ver > deployed_v]
    if not lag:
        return []
    shown = "、".join(lag[:5]) + ("…" if len(lag) > 5 else "")
    dep_show = deployed if deployed else __version__
    return [f"[VERSION-LAG] 元复盘改进批次已登记未部署 {len(lag)} 支"
            f"（{shown}）——main 已收录指针而运行版仍 v{dep_show}，请调度席合并部署"]


def cmd_housekeep() -> None:
    out: list[str] = []  # #208 W4：housekeep 动作落痕 history——窗口实测 7 份快照=
    # 7 次 housekeep 全有执行（含 QUOTA-PROBE 恢复探测），而 history 0 行（_log_history
    # 只记 gate）——元复盘对非 gate 轮全盲，恢复探测节奏/对账频次无法复盘
    # #193 B1：账本每小时快照——先于一切清扫执行（清扫自身也可能误伤，快照须在最前）
    try:
        ln = snapshot_ledgers()
        if ln:
            out.append(ln)
    except Exception as exc:  # noqa: BLE001 — 快照故障只报警，不阻断其余清扫
        out.append(f"[WARN] 账本快照失败: {exc!r}")
    try:  # #289⑤：heartbeat log 尾部截断 512KB（红队#8：20min 一轮追加无限膨胀）
        ln = truncate_heartbeat_log()
        if ln:
            out.append(ln)
    except Exception as exc:  # noqa: BLE001 — 截断失败（并发 append 句柄占用等）只报警
        out.append(f"[WARN] heartbeat 截断失败: {exc!r}")
    # #184 D：半窗恢复探测——depleted 池到期即探（quota-probe 同径），探测通过即恢复
    try:
        out.extend(f"[QUOTA] {ln}" for ln in quota_recover_probes())
    except Exception as exc:  # noqa: BLE001 — 探测故障只报警，不阻断其余清扫
        out.append(f"[WARN] 额度恢复探测失败: {exc!r}")
    # C(#130)：runs 终态对账——closed+S-已合/S-废单+pid 死 → merged/aborted（幂等）
    try:
        n, det = reconcile_runs()  # #376 M-1：明细随汇总行落痕（#n→终态紧凑串）
        out.append(f"[RECONCILE] runs 终态对账：修正 {n} 条（{det}）" if n
                   else "[RECONCILE] runs 终态对账：无需修正")
    except Exception as exc:  # noqa: BLE001 — 对账失败只报警，不阻断其余清扫
        out.append(f"[WARN] runs 终态对账失败: {exc!r}")
    try:
        gc = subprocess.run([sys.executable,
                             str(MAIN_REPO / ".agents/skills/mb-dispatch/scripts/gc.py"),
                             "run", "--min-age-hours", "0.25"],
                            capture_output=True, text=True, encoding="utf-8", timeout=300)
        for ln in gc.stdout.splitlines():
            if "RECLAIMED" in ln or "可释放" in ln:
                out.append(ln.strip())
    except subprocess.TimeoutExpired:
        out.append("[WARN] gc 超时(300s)——本轮跳过回收")
    try:
        res = subprocess.run(["git", "branch", "-r", "--merged", "origin/main"], cwd=MAIN_REPO,
                             capture_output=True, text=True, encoding="utf-8", timeout=60).stdout
        merged = [b.split("/")[-1] for b in res.splitlines()
                  if re.search(r"origin/t\d+-", b)]
        if merged:
            subprocess.run(["git", "push", "origin", "--delete", *merged], cwd=MAIN_REPO,
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
            out.append(f"[BRANCH] 已删已合并远端分支: {', '.join(merged)}")
        else:
            out.append("[BRANCH] 无已合并分支待清")
    except subprocess.TimeoutExpired:
        out.append("[WARN] 分支清理超时——跳过")
    try:  # #321 M-3：改进分支合并部署积压在带报警（W2 三连窗实证）
        out.extend(version_lag_lines())
    except Exception as exc:  # noqa: BLE001 — 报警失败不阻断其余清扫
        out.append(f"[WARN] VERSION-LAG 检查失败: {exc!r}")
    try:  # #436：corpus sync/* 自动并入（2026-09-04 协调人授权「同步分支+自动并入
        # main」；临时克隆操作、fail-closed 停在出错分支——详见 corpus_auto_merge.py 头注）
        cm = subprocess.run([sys.executable,
                             str(MAIN_REPO / ".agents/skills/mb-dispatch/scripts/corpus_auto_merge.py"),
                             "run"],
                            capture_output=True, text=True, encoding="utf-8", timeout=1200)
        out.extend(ln.strip() for ln in cm.stdout.splitlines() if "[CORPUS]" in ln)
        if cm.returncode != 0:
            out.append(f"[WARN] corpus 合并 rc={cm.returncode}（fail-closed 留场，"
                       f"详见 _dispatch/corpus-merge.log）")
    except subprocess.TimeoutExpired:
        out.append("[WARN] corpus 合并超时(1200s)——本轮中止，临时树留场下轮续跑")
    except Exception as exc:  # noqa: BLE001 — 合并通道故障只报警，不阻断其余清扫
        out.append(f"[WARN] corpus 合并调用失败: {exc!r}")
    for ln in out:
        print(ln)
    _log_history("housekeep", "; ".join(out) or "no-action")


# #524 M-3：调度席暂停令评论头标记——只认首行前缀，防误判散文引用（:821 保守优先
# 同口径；#518 01:37:14 实证形态=「【调度席·暂停 01:37】协调人…令：…」）
DISPATCHER_PAUSE_MARK = "【调度席·暂停"


def _dispatcher_pause_active(num, started_at: str | None) -> str | None:
    """#524 M-3：调度席暂停令守卫判定——该单有无「晚于本代 startedAt」的暂停令评论。

    HOLD_LABELS（S-阻塞标签）与 FINAL_LABEL_STATUS 之外的第三种叫停形态是调度席
    评论（#518 实证：01:37:14「【调度席·暂停 …】」→ 01:48:10 定时包装器
    recover --execute 仍自动续跑——三档既有守卫都不覆盖评论形态暂停）。判定：
    评论首行以 DISPATCHER_PAUSE_MARK 打头且 created_at 晚于当前代 startedAt
    ⇒ 活跃暂停，返回该评论 created_at（显示用）；否则 None。解除路径：调度席
    重派（新代 startedAt 晚于暂停令，判定自然失效）或转 S-阻塞（HOLD_LABELS
    先档拦截）。评论查询失败/无 startedAt/created_at 损坏一律 fail-open 不拦截
    （不引入新误阻——宁放行给回执守卫与新鲜度守卫兜底，不凭缺失证据叫停）。"""
    if not started_at:
        return None
    started_ts = _parse_local_ts(str(started_at))
    if started_ts is None:
        return None
    try:
        cs = api("GET", f"/repos/{REPO}/issues/{num}/comments?limit=50") or []
    except Exception:  # noqa: BLE001 — 查询失败不拦截（fail-open，同 _receipt_scan 口径）
        return None
    for c in reversed(cs or []):
        head = ((c.get("body") or "").strip().splitlines() or [""])[0]
        if not head.startswith(DISPATCHER_PAUSE_MARK):
            continue
        cat = _parse_iso(c.get("created_at") or "")
        if cat is not None and cat > started_ts:
            return (c.get("created_at") or "")[:19].replace("T", " ")
    return None


def cmd_recover(execute: bool) -> None:
    board = board_state()
    runs = load_runs()
    for n, v in runs.items():
        info = board.get(n, {})
        if not info or info.get("closed"):
            continue
        if info.get("state") in HOLD_LABELS:
            continue  # 阻塞/审查/废单绝不自动续跑（B2：#13 类保护）
        if info.get("state") in FINAL_LABEL_STATUS:
            # #392 M-1：终态标签硬守卫——S-已合/S-废单 即已合并/废单落账，自动续跑
            # 通道在此物理截停（#375 实证 2026-09-03：07:20 合入+裁定+「S-已合」在案，
            # 07:47:58 包装器按 gate 误报自动 recover 误续跑；gate 侧 I1 建议行防
            # 「人按误报执行」，本守卫堵「自动执行」本身，部署空窗期互补）
            print(f"#{n}: 终态标签 {info.get('state')} 在案——不续跑"
                  f"（已合并/废单已落账，提醒调度席关单）")
            continue
        if v.get("turnStatus") == "done":
            continue  # 正常交付待审（P1：v1 会把完工单整单重跑）
        if v.get("status") != "running" or v.get("recoveries", 0) >= 2:
            continue
        alive = pid_alive(v.get("pid"), v.get("startedAt"))
        if alive is not False:
            continue  # 活着或查询失败都不动（B3）
        last = comments_meta([n]).get(n, "ERR")
        if last == "ERR":
            print(f"#{n}: 评论查询失败，本轮跳过（不冒进）")
            continue
        if last:
            ts = _parse_iso(last)
            if ts and time.time() - ts < 600:  # 10 分钟内刚有动静（UTC 正解，v1 是 15h 死窗口）
                print(f"#{n}: 最近评论在 10 分钟内，跳过")
                continue
        last_c, rec_ok = _receipt_on_record(n)  # #638 ①：全卷倒查（跨非审查夹层）
        if not rec_ok:
            # 走查查询失败不冒进（改前 _find_receipt_comment 失败返回 None 会落到
            # 候选放行——守卫自身查询失败即放行属 fail-open，#638 ① 改 fail-closed）
            print(f"#{n}: 回执在卷判定查询失败，本轮跳过（不冒进，宁误报勿误续跑）")
            continue
        if last_c:
            # #153 B：回执守卫——env 通道无 turnStatus，交付后超 10 分钟新鲜度守卫仍会被
            # 当「未交」续跑；倒查命中交付回执 → 转审查，绝不重跑已交付工单
            # #638 ①：走查升级全卷倒查——#585 实证 2026-09-12 23:27 调度席勘正夹层
            # 截停保守走查 → 守卫未命中 → 23:47 recover --execute 误续跑（守卫不再被
            # 夹层评论掩蔽）；#630 M-1 同源伴生信号区分 REWORK 待重交付态——尾巴
            # 如实指调度席重派（勿重叫审），补流转只伺真已交付态（回执即最新交付）
            rework_wait = _rework_wait_on_record(n)
            _tail = ("（待调度席重派 worker 重交付，勿重叫审：T3 证据已用尽）"
                     if rework_wait else
                     f"，转 `api.py comments {n} 2` 审查")
            _flow = "" if rework_wait else _stuck_label_flow(n, info.get("state", ""))
            print(f"#{n}: 已有交付回执在卷（全卷倒查命中 comment {last_c.get('id')}）"
                  f"——不续跑{_tail}{_flow}")
            continue
        pause_at = _dispatcher_pause_active(n, v.get("startedAt"))
        if pause_at:
            # #524 M-3：调度席暂停令守卫——评论形态暂停（HOLD_LABELS 标签之外的第三种
            # 叫停形态）不截停自动续跑（#518 实证 2026-09-06：01:37:14 暂停令 →
            # 01:48:10 定时包装器仍自动续跑，结果歪打正着，按 #392 先例口径
            # 「机制缺陷不受结果正当性开脱」入守卫）
            print(f"#{n}: 调度席暂停令在案（评论头「{DISPATCHER_PAUSE_MARK}…」@ {pause_at}，"
                  "晚于本代 startedAt）——不自动续跑（解除=调度席重派即新代自动解禁，"
                  "或转 S-阻塞 走 HOLD_LABELS）")
            continue
        print(f"#{n}: 异常退出候选（死进程+无近期报告），recoveries={v.get('recoveries', 0)}")
        if not execute:
            print("  （--execute 才自动续跑）")
            continue
        CONTINUE_FILE.write_text(
            "继续指令（patrol 自动恢复）：上一会话疑似异常中断（非交付缺陷）。"
            "查看当前工作树与已完成产物状态，从中断处继续完成工单直至三件套汇报；"
            "已完成步骤勿重复。", encoding="utf-8")
        try:  # #195 D2：recover 机器代笔——续跑前把骨架 handoff 贴回 issue 留痕
            _hb = _machine_handoff(v, n)
            if _machine_handoff_dupe(n, _hb):  # #405 M-3：同文已在案不重贴（#400 12 条刷屏实证）
                print("  [SKIP] SESSION-HANDOFF（机器代笔）同文已在案——不重贴（#405 M-3）")
            else:
                api("POST", f"/repos/{REPO}/issues/{n}/comments", {"body": _hb})
        except Exception as exc:  # noqa: BLE001 — 代笔失败不阻断续跑
            print(f"  [WARN] SESSION-HANDOFF 机器代笔贴评论失败: {exc!r}")
        args = [sys.executable, str(MAIN_REPO / ".agents/skills/mb-dispatch/scripts/spawn.py"),
                n, "--rework", str(CONTINUE_FILE)]
        if v.get("channel") == "app-server":
            args += ["--thought", v.get("thought") or "max"]
        _fail: str | None = None
        ret = None  # 超时路径无返回对象（getattr 兜底 'timeout'）
        try:
            ret = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                                 timeout=300)
        except subprocess.TimeoutExpired:
            _fail = "spawn 超时(300s)，下轮重试"
        else:
            if ret.returncode != 0:
                _fail = _spawn_fail_note(ret)  # #405 M-1：原因自 stdout [REFUSE] 等提取
        if _fail is not None:
            # #405 M-1：失败原因落账（runs 三键）——gate DEAD-CHECK 行据此改携真实
            # 状态（改前「spawn 失败(rc=4)：」空因只在 heartbeat，gate/history 双盲，
            # #400 11 连拒 4h 实证）；成功续跑即清除（下方 success 路径 pop）
            runs = load_runs()
            v = runs.get(n, v)
            v["recoverFailStreak"] = int(v.get("recoverFailStreak") or 0) + 1
            v["recoverFailAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
            v["recoverFailNote"] = _fail
            runs[n] = v
            save_runs_atomic(runs)
            print(f"  -> spawn 失败(rc={getattr(ret, 'returncode', 'timeout')})：{_fail}"
                  "，不计数不置 running（已落账，gate DEAD-CHECK 行同步状态）")
            continue
        runs = load_runs()  # P2：重读拿 spawn 写入的新 pid，绝不覆盖（v1 在此丢新 pid）
        v = runs.get(n, v)
        for _k in ("recoverFailStreak", "recoverFailAt", "recoverFailNote"):
            v.pop(_k, None)  # #405 M-1：续跑成功即清失败账（行文回「查评论」变体）
        cnt = _note_recovery(v)  # #187 E：计数+recoveredAt 时间戳落痕
        runs[n] = v
        save_runs_atomic(runs)
        print(f"  -> 已续跑（第 {cnt} 次自动恢复 @ {v['recoveredAt'][-1]}，新记录已合并）")


_SB_QPATH_KEY = "__quota_state_PATH__"  # I-1：quota_state.PATH 在快照 dict 中的保留键


def _selftest_sandbox_enter() -> dict:
    """#300 I-1：自检 harness 级账本沙箱——枚举模块全局里所有指向生产 _dispatch 的
    Path（含 quota_state.PATH），整体重定向到临时目录；_selftest_sandbox_exit 恢复。

    事故实证（#300 W1）：t295(v3.19) I-3 用例沙箱了 board_state/load_runs/HISTORY
    等却漏了 RUNS——cmd_gate 内 RM/DC 限频落账 save_runs_atomic 把生产 runs.json
    整体覆写为桩 {"951": …}（2026-09-01 18:51:54/19:32:05 两次，89 条记录→10 条，
    recoveries/reviewSince/记忆链批量丢失，并连锁 #295 回执 REVIEW-DUE 漏检）。
    harness 级兜底不依赖每个新用例自觉沙箱化——对后续合入的带漏测试同样生效。
    判据用路径字符串含 "_dispatch"（缺省账本全部落 _dispatch；测试自带 tmp 注入
    不含该串不受影响）。"""
    sand = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-sandbox-"))
    saved: dict = {}
    for k, v in list(globals().items()):
        if isinstance(v, Path) and "_dispatch" in str(v):
            saved[k] = v
            globals()[k] = sand / f"{k}__{v.name}"
    if "_dispatch" in str(quota_state.PATH):
        saved[_SB_QPATH_KEY] = quota_state.PATH
        quota_state.PATH = sand / "quota_state__quota-state.json"
    return {"sand": sand, "saved": saved, "done": False}


def _selftest_sandbox_exit(snap: dict) -> None:
    """恢复 _selftest_sandbox_enter 重定向的全部路径并清理临时目录（幂等）。"""
    if snap.get("done"):
        return
    snap["done"] = True
    for k, v in snap["saved"].items():
        if k == _SB_QPATH_KEY:
            quota_state.PATH = v
        else:
            globals()[k] = v
    shutil.rmtree(snap["sand"], ignore_errors=True)


def self_test() -> tuple[bool, str]:
    """#130 D-1 离线自检（不触网、不动真实 issue）：REVIEW-DUE 用例+流转 PUT+对账幂等。

    #300 追加 13 断言（元复盘第十窗批次 v3.22）：I-1 harness 级账本沙箱（全部
    _dispatch 路径全局重定向临时目录，含 quota_state.PATH——t295 v3.19 I-3 桩漏
    沙箱 RUNS 致生产 runs.json 两次被覆写的事故兜底）；I-2 save_runs_atomic 写前
    滚动 .bak（bak=上一版）；I-3 POOL-UNSTABLE 长鸣降频（>6h 进入、每 3h 重播、
    真实时长行、静默窗整行缺席、组合器过滤、无态 fail-open、池名映射）；I-4
    「第 N 次退避续期」有状态化（consec_fail/consec_429 含本轮直接显示、<2 回退
    滑窗、429 链用 consec_429）。

    #142 追加 6 断言：放宽窗口模式的三种已知真实回执变体（#118/#135/#119 形态）全命中，
    协调人散文/调度席预检评论/无单号散文三类反例不误判。

    #147 D 节 13 断言：META-REVIEW 事件∨时间双触发——meta-last 旧格式纯数字兼容读
    （行号→该行 ts+前 N 行动作数）、新 JSON {"ts","events"} 两路径（事件 12 次/
    时间 12h）命中与不达、缺文件、损坏/行号越界 fail-open、DUE 文案=开 T1 工单。

    #153 追加 7 断言：A 标题行 T<N> 回执变体（#150 实测形态命中+跨单/散文反例）；
    B recover 回执守卫（env 通道已交付单不续跑+非回执照常候选）；C 反向收口
    （open+终态标签+pid 死 → PATCH 补关+pid 活不补关）。

    #174 追加 3 断言：E SPAWN-READY 排队等待时长——双排队取最久+小时数、
    created 缺失/空排队/损坏返回空串零噪音。

    #184 追加 11 断言：F QUOTA-DEPLETED——单池 depleted normal 行/全池耗尽 urgent
    🔴 置顶行/备胎同耗升级提示/零耗尽零噪音；429 铁证签名命中与 seq/散文反例不误报；
    半窗到期才探+恢复/退避文案/零到期零噪音（probe_fn 注入不触网）。
    #187 追加 12 断言（元复盘批次 v3.5）：A queued_spawnable 过滤（已关单/在跑记录/
    非排队排除+排序）；C REVIEW-DUE 标签放宽 S-排队（#183 形态命中）；D history
    截断上限 2000；E recover 落痕 recoveredAt；F 待审 echo 老化后缀（首见零噪音/
    <0.1h 不输出/超时输出/损坏基准）；B1 spawn double-spawn 拒绝守卫（活会话
    SystemExit(3)、死会话放行越过守卫）。

    #195 追加 7 断言：A1 T2/T3 流转行附「建议 T3 预审」（T0/T1/缺 tier 不附）、
    T3 预审报告头不误判交付回执（报告引用回执原文也不触发）、C1 HOLD 行含反证口径、
    spawn 侧 T3 审查卡（六项+分支+回执指针+报告头）/latest_receipt 跳过预检预审评论/
    工人卡 B1 三件套自检门+C1 反证条款（纯函数断言不触网）。

    #217 追加 2 断言（V 版本戳可观测）+改写 1 断言：gate 末行 `patrol vX.Y · 日期 · #单`
    三要素+首行 NO-ACTION/ACTIONS(n): 分流协议不变+history 落痕口径不变（元复盘事件
    计数依赖）；E4 日配额断言改 #220 不限次口径（恒放行+按单观测计数账面=5）。

    #247 追加 10 断言（元复盘批次 v3.12）：W-A history 每行落 v=写入时版本（部署滞后
    窗内新旧版本行为混流可直读）；W-B HOLD 建议行复读压缩（首现全文/逐字复读 → ×N
    指针/连读计数/标签变恢复全文/断档归零）；W-C SPAWN-READY 尊重调度席评论级 HOLD
    （HOLD 首行命中/普通评论·无评论·行中提及不误判/分流出列携证据/全 HOLD 队空）。

    #261 追加 13 断言（产品池空转根治批次 v3.14）：PLAN-DRAIN——章程解析（里程碑表待办
    行收录/已合完成不收/远景表现状列不混算/目录缺失空表）、空板+待办→固定句式行出、
    连续计数（2 轮落痕/≥3 轮 🔴 红色置顶/归零后重新从 1 计）、busy 口径（在跑/排队/
    在审→不出+账本归零、已关/工具池单不算 busy）、章程无待办→不出；验收②空板桩跑
    cmd_gate 三连轮（置顶行出场→已连续 2 轮→🔴 升级）+在跑产品单桩板零 PLAN-DRAIN。

    #267 追加 16 断言（决策队列+巡检休眠批次 v3.15）：DECISION-PENDING——前缀命中行出
    （计数+标题证据剥前缀+R11 收窄提示/已关与无前缀不入账）、限频账本落痕、2h 窗内静默
    （基准不动）、超窗重报、账本损坏 fail-open 重报、无前缀零噪音、>4 项证据截断带「等」；
    SLEEP 四条全立行出+板上 open 单不出+pd/dp/meta 三反例；决策前缀单不进 SPAWN-READY
    排队广告；验收桩跑 cmd_gate 三态实测（态①有待决→DECISION-PENDING 置顶+无 SLEEP+
    无 SPAWN-READY/态②全清有章程序→PLAN-DRAIN 照报无 SLEEP/态③真空→ALL-DONE-SLEEP
    出且真空轮零落痕）。
    #269 追加 10 断言（PLAN-STALE 计划快照停更批次 v3.17）：里程碑单判据（标题 B-M6/
    小数 B-M2.5/正文头部 A-M4 命中、无号散文/EMS-M1 lookbehind 反例不命中）、停更→
    固定句式行出（停更 Xh+合并单号+里程碑号+@t）、新鲜→静默、落后恰 2h 边界静默
    （>2h 才报）、宁漏报不误报族（快照缺失/损坏/updated 不可解析全静默）、里程碑级
    三条件（非里程碑已合/未关已合/废单带号都不算合并）、多合并取最近；验收②桩跑
    cmd_gate（停更板 PLAN-STALE 行出+PLAN-DRAIN 零串扰/新鲜板 NO-ACTION 静默）。
    #289 追加 33 断言（巡检节拍器硬化批 v3.18）：①互斥锁（首取/同进程二次冲突/
    释放重取）；②网络兜底（断网桩 GATE-UNREACHABLE 首行+pending 逐轮追加+history
    落痕/恢复轮消化行+文件删/正常轮零噪音）；③巡检台（desk_key 六行型+fallback/
    首贴 POST 日锚+SLEEP 免贴/窗内去重零 API/🔴 升级强制放行原地 PATCH/键级独立
    2h 窗/台 closed 降级红文件/贴台失败降级不抛栈/配置缺失静默）；④心跳内容判活
    （ok 三字段/hung 短窗/stale 超窗/none 缺失+坏时刻/哨兵 ok 清红+stale 写红+自身
    落痕/gate 反查哨兵三态；REWORK-1a hung 宽限——宽限内 GRACE 静默零红+不清既有红/
    恰 15m 边界静默/16m 超宽限写红）；⑤heartbeat 截断（600KB→≤512KB 行对齐保最新/小文件
    零动作）；验收③桩跑 cmd_gate 全链贴台（PLAN-DRAIN 经短键 POST #291/二轮同型
    去重零 POST/SENTINEL-STALE 反查行出）——全程 api/账本/路径桩注入零触网。

    #284 追加 10 断言（峰时前移批次 v3.21）：is_peak 边界注入 7 断言（周二 13:15/13:29
    非峰、13:30/13:31 峰、17:59 峰/18:00 非峰、周五生效、周六非峰——weekday 内联自证）；
    桩跑 cmd_gate 两态 3 断言（峰时→PEAK-HOURS 行文案 13:30-18:00 且旧 14:00 不残留+
    排队单不广告 SPAWN-READY；非峰→同板 SPAWN-READY 出）。_fetch_last_comment 打桩
    保离线（SPAWN-READY 分流 HOLD 甄别默认抓评论）。

    #323 追加 20 断言（PLAN-DRIFT 计划漂移批次 v3.28）：频控三态（60min 内整体跳过
    +尾注 deferred 不静默吞、61min 放行+账本落痕刷新、账本损坏 fail-open）；检查 A
    收窄口径（done+全 closed 静默/done+全 open 报/done+混合佐证静默=收窄主锚——
    #322 curated 形态字面口径在此六处误报/running 已合历史+活跃引用静默、引 S-阻塞
    报/pending 已合登记+排队引用静默、引 S-废单 报/非板引用 PR 不猜+无引用条目跳过）；
    检查 B 双门（章程「待办」vs 快照 done 报、待办 vs running 静默=A-M4 实况形态、
    行首 token+表头签名门：B-P0b/D0b/远景 B-M9 三反例不误报）；宁漏报族（快照缺失/
    损坏静默+尾注跑痕仍在、章程目录缺失静默）；验收②桩跑 cmd_gate 三态（频控内
    deferred 尾注零动作/零漂移 ok 尾注 NO-ACTION/漂移桩 ACTIONS 行出+hit 尾注），
    板挂 open 工具单压 ALL-DONE-SLEEP。

    #427 追加 9 断言（元复盘第二十五窗批次 v3.41）W1 等终裁复读回声化：终裁尾巴
    首见文案逐字不变、非首见停滞 <4h 附「（同首轮口径，限频重报）」固定语（纯复读
    gate 轮 _emit_gate 落痕 evt=False）、停滞 ≥DC_STALL_ESCALATE_H 改 DISPATCH-STALL
    升级语（落痕 evt=True）、证据未就绪路径不受升级影响、_review_wait_hours 数值
    口径（与 _review_wait_note 同基准/损坏返回 None）、_refresh_review_cycle 基准
    前移清 dcAnnouncedAt 两态（新动静回归首报/未动保留复读标记）。

    #638 追加 18 断言（recover 误续跑根治批次 v3.60）①_receipt_on_record 全卷
    倒查：#585 实测形态（回执+T3+勘正三层）命中、无回执/空卷 (None, True)、查询
    失败 (None, False)、预检/机器代笔/T3 头透明、REWORK 令不截停；②recover 桩跑：
    回执在卷+标签滞留态 → 不续跑+补流转 S-审查（验收③前半）、REWORK 待重交付态
    尾巴指调度席重派不叫审+不流转、真无回执态 → 照常候选（验收③后半，防堵真死
    单）、走查失败不冒进；③_stuck_label_flow 域（S-返工/S-审查 不动/失败转人工）；
    ④桩跑 cmd_gate：勘正夹层未交分支兜底 → 已交付待审+补流转（不再喂 cron
    「未交——recover --execute」误判）、S-返工 REWORK 态准尾巴、真无回执未交行
    零变化。

    全部依赖注入/猴子补丁：board、runs、评论、pid 三态均为假值；流转经假 api 捕获
    PUT 载荷断言；对账写临时 runs.json；双触发用临时 history/meta-last；
    终了恢复全局并清理。
    """
    import shutil
    import tempfile
    checks: list[tuple[str, bool]] = []

    # ---- #300 I-1：harness 级账本沙箱（先于一切用例）----
    snap_sb = _selftest_sandbox_enter()
    atexit.register(_selftest_sandbox_exit, snap_sb)  # 异常/中途退出兜底
    _env_gf524 = os.environ.get("MB_GATE_FORCE")
    os.environ["MB_GATE_FORCE"] = "1"  # #524 M-2：自检桩跑 gate 连续背靠背（间隔秒级），
    # 防重入门会把第二轮起全跳过——自检全程强制全扫；M-2 专属断言显式传 force 走守卫路径
    print(f"SELFTEST-SANDBOX: 生产 _dispatch 路径 {len(snap_sb['saved'])} 项已重定向"
          f"（{snap_sb['sand']}，零生产落痕）")

    # ---- #329 J-2 harness 级静默桩：cmd_gate 内 deploy_stale_check() 无参调用走
    # 真实 Gitea API + 真实 MAIN_REPO git rev-parse——主工作树落后远端 main 时
    # DEPLOY-STALE 报警行混入桩跑 gate 输出（#261/#267/#269 三段桩跑断言全挂；
    # 部署机恰好同步故 #305 自检全绿未暴露，本机复跑即现形）。J-2 专属断言走
    # _dsc_orig 注入式调用不受影响；--self-test 独立进程退出即消散。----
    _dsc_orig = globals()["deploy_stale_check"]
    globals()["deploy_stale_check"] = lambda *a, **k: ""

    def ck(name: str, ok: bool) -> None:
        checks.append((name, ok))

    ck("I-1 沙箱：全部被重定向全局均指向临时目录（含 quota_state.PATH）",
       all("_dispatch" not in str(globals()[k])
           for k in snap_sb["saved"] if k != _SB_QPATH_KEY)
       and "_dispatch" not in str(quota_state.PATH))

    # ---- #300 I-2：save_runs_atomic 写前滚动 .bak ----
    tmp_r = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-bak-")) / "runs.json"
    _runs_orig = globals()["RUNS"]
    globals()["RUNS"] = tmp_r
    try:
        save_runs_atomic({"900": {"status": "running"}})  # 首写：无上一版，不产 .bak
        save_runs_atomic({"900": {"status": "merged"}})   # 二写：.bak 滚存第一版
        bak = tmp_r.with_name(tmp_r.name + ".bak")
        ck("I-2 .bak 滚存：二写后 bak=上一版、正本=新版（wipe 类事故恢复点=上次写盘）",
           bak.exists()
           and json.loads(bak.read_text(encoding="utf-8")) == {"900": {"status": "running"}}
           and json.loads(tmp_r.read_text(encoding="utf-8")) == {"900": {"status": "merged"}})
    finally:
        globals()["RUNS"] = _runs_orig
        shutil.rmtree(tmp_r.parent, ignore_errors=True)

    # ---- #718 M-1：merge_save_runs_atomic 三方合并（陈旧快照/空表落盘=清屠滚回家族）----
    tmp_m = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-merge-")) / "runs.json"
    _runs_orig_m = globals()["RUNS"]
    globals()["RUNS"] = tmp_m
    try:
        _seed = {"647": {"status": "running", "pid": 111},
                 "647-review": {"status": "running", "turnStatus": "running"}}
        save_runs_atomic(json.loads(json.dumps(_seed)))
        base_m = json.loads(json.dumps(_seed))
        # 并发写（模拟 app-server 席 done 落盘）：盘上前进一步
        save_runs_atomic({"647": {"status": "running", "pid": 111},
                          "647-review": {"status": "done", "turnStatus": "done",
                                         "finishedAt": "2026-09-13 12:01:02",
                                         "usage": {"outputTokens": 27955}}})
        # 陈旧轮快照只改 647 的 reviewSince → 落盘不得滚回 647-review 的 done/usage
        stale_m = json.loads(json.dumps(base_m))
        stale_m["647"]["reviewSince"] = "2026-09-13 11:23:24"
        merge_save_runs_atomic(base_m, stale_m)
        disk_m = json.loads(tmp_m.read_text(encoding="utf-8"))
        ck("M-1 三方合并：陈旧快照落盘保留并发 done/usage（650/663-review 滚回家族根治）",
           disk_m["647-review"].get("turnStatus") == "done"
           and disk_m["647-review"].get("usage", {}).get("outputTokens") == 27955
           and disk_m["647"].get("reviewSince") == "2026-09-13 11:23:24")
        # 降级空表落盘=no-op：并发新增键与既有条目全保留（0824→0951 清屠家族根治）
        save_runs_atomic({**disk_m, "648": {"status": "running", "pid": 222}})
        merge_save_runs_atomic(base_m, {})
        disk_m2 = json.loads(tmp_m.read_text(encoding="utf-8"))
        ck("M-1 空表/陈旧表退化 no-op：并发新增键与既有条目全保留",
           "648" in disk_m2 and disk_m2["647-review"].get("turnStatus") == "done"
           and len(disk_m2) == 3)
        # cur 缺键不代删（并发环境保守让位）
        merge_save_runs_atomic(base_m, {"647": disk_m2["647"]})
        disk_m3 = json.loads(tmp_m.read_text(encoding="utf-8"))
        ck("M-1 不代删：cur 缺键不清盘上条目",
           "648" in disk_m3 and "647-review" in disk_m3 and "647" in disk_m3)
        # load_runs：损坏 JSON 重试后降级空表（不抛栈不断轮）
        globals()["RUNS"] = tmp_m.parent / "corrupt.json"
        tmp_m.parent.joinpath("corrupt.json").write_text("{oops", encoding="utf-8")
        ck("M-1 load_runs 损坏文件重试 3 次后降级空表（不抛栈）", load_runs() == {})
    finally:
        globals()["RUNS"] = _runs_orig_m
        shutil.rmtree(tmp_m.parent, ignore_errors=True)

    # ---- A：REVIEW-DUE 检测（注入板/runs/评论/pid）----
    def rcpt(n: int) -> str:
        return f"## 工单 #{n} 执行席交付\n\n## 一、自检清单\n（假回执样例）"

    board = {
        "901": {"state": "S-执行中", "closed": False, "tier": "T2"},  # 假回执+死 pid → 应触发
        "902": {"state": "S-执行中", "closed": False},  # pid 活 → 不触发
        "903": {"state": "S-执行中", "closed": False},  # 无回执 → 不触发
        "904": {"state": "S-审查", "closed": False},    # #341 M-1：S-审查 补扫回诊（最新评论仍是回执时）
        "905": {"state": "S-执行中", "closed": True},   # 已关 → 不触发
    }
    runs = {n: {"status": "running", "pid": int(n), "startedAt": None}
            for n in board}
    last_comments = {"901": {"body": rcpt(901)}, "902": {"body": rcpt(902)},
                     "903": {"body": "中途进展汇报，尚未交付"}, "904": {"body": rcpt(904)},
                     "905": {"body": rcpt(905)}}

    def fetch(num: str) -> dict | None:
        return last_comments.get(num)

    def alive_fn(pid, _started_at=None) -> bool | None:
        return pid == 902  # 仅 902 活

    due = detect_review_due(board, runs, comments_fetch=fetch, alive_fn=alive_fn)
    ck("假回执+死 pid → REVIEW-DUE（含 #341 M-1 补扫的 904）", due == ["901", "904"])
    ck("活 pid 不触发", "902" not in due)
    ck("无回执不触发", "903" not in due)
    # #341 M-1 口径翻转：原「已流转 S-审查 不再触发（只前进）」——#318 实证该口径
    # 把无打标通路的 REWORK 重交付留在盲区；现 S-审查+最新仍是回执 → 补扫回诊一次
    #（本组桩评论无 id，一次性闸不记，见下方 M-1 专块）
    ck("S-审查+最新仍是回执 → 补扫回诊（#341 M-1）", due == ["901", "904"])
    ck("已关单不触发", "905" not in due)
    ck("跨单回执号不误触", not is_receipt(rcpt(902), 901))
    ck("REWORK 回执可识别", is_receipt("## 工单 #906 REWORK 回执\n要点", 906))
    ck("预检评论不算回执", not is_receipt("### 巡检预检（自动）", 906))

    # ---- #256 W-B：REWORK 重交付回诊——labelHeld 持有注记把 S-审查 纳入扫描域 ----
    board_wb = {"907": {"state": "S-审查", "closed": False}}
    runs_wb = {"907": {"status": "running", "pid": 907, "startedAt": None,
                       "labelHeld": "S-审查"}}
    last_comments["907"] = {"body": "## 工单 #907 REWORK 回执\n**REWORK-2 收口**。"}
    due_wb = detect_review_due(board_wb, runs_wb, comments_fetch=fetch,
                               alive_fn=lambda pid, _s=None: False)
    ck("W-B labelHeld+S-审查+REWORK 回执+pid 死 → 重新叫审（#242 形态）",
       due_wb == ["907"])
    ck("M-1 无注记 S-审查 同样补扫（原 W-B 反例升级为正例，907 同板无 labelHeld）",
       detect_review_due(board_wb,
                         {"907": {k: v for k, v in runs_wb["907"].items()
                                  if k != "labelHeld"}},
                         comments_fetch=fetch,
                         alive_fn=lambda pid, _s=None: False) == ["907"])
    ck("W-B pid 活不触发", detect_review_due(
        board_wb, runs_wb, comments_fetch=fetch,
        alive_fn=lambda pid, _s=None: True) == [])
    ck("W-B 最新评论非回执不触发（重交付未完）", detect_review_due(
        board_wb, runs_wb,
        comments_fetch=lambda n: {"body": "中途进展汇报"},
        alive_fn=lambda pid, _s=None: False) == [])

    # ---- #341 M-1：S-审查 无打标通路补扫一次性闸（#318 形态：原会话续跑修复、
    #      不经 spawn 无 labelHeld，REWORK-2 回执 08:10:31 后 gate 全静默）----
    board_m1 = {"908": {"state": "S-审查", "closed": False}}

    def m1_runs(**extra) -> dict:
        v = {"status": "running", "pid": 908, "startedAt": None}
        v.update(extra)
        return {"908": v}

    rcpt_id1 = {"id": 5001, "body": "## 工单 #908 REWORK 回执\n原会话续跑修复。"}
    ck("M-1 无打标+回执(id=5001)+pid 死 → 补扫回诊（#318 形态，改前全静默）",
       detect_review_due(board_m1, m1_runs(), comments_fetch=lambda n: rcpt_id1,
                         alive_fn=lambda p, _s=None: False) == ["908"])
    _probe = m1_runs()
    detect_review_due(board_m1, _probe, comments_fetch=lambda n: rcpt_id1,
                      alive_fn=lambda p, _s=None: False)
    ck("M-1 触发写入 recallReceiptId=5001（探测 runs 实录，调用方随 review_marked 持久化）",
       _probe["908"].get("recallReceiptId") == 5001)
    ck("M-1 同张回执（同 id）不重报——一次性闸",
       detect_review_due(board_m1, m1_runs(recallReceiptId=5001),
                         comments_fetch=lambda n: rcpt_id1,
                         alive_fn=lambda p, _s=None: False) == [])
    rcpt_id2 = {"id": 5002, "body": "## 工单 #908 REWORK 回执\nREWORK-2 再交付。"}
    ck("M-1 新回执（新 id）自动再武装",
       detect_review_due(board_m1, m1_runs(recallReceiptId=5001),
                         comments_fetch=lambda n: rcpt_id2,
                         alive_fn=lambda p, _s=None: False) == ["908"])
    ck("M-1 终裁贴出（新 id 非回执）不触发",
       detect_review_due(board_m1, m1_runs(),
                         comments_fetch=lambda n: {"id": 5003,
                                                   "body": "## 终裁：ACCEPT（阻断 0）"},
                         alive_fn=lambda p, _s=None: False) == [])
    ck("M-1 T3 报告贴出（新 id 非回执）不触发",
       detect_review_due(board_m1, m1_runs(),
                         comments_fetch=lambda n: {"id": 5004,
                                                   "body": "### T3 预审报告\n工单 #908 六项复核。"},
                         alive_fn=lambda p, _s=None: False) == [])
    ck("M-1 回执缺 id（异常数据/旧桩）不记闸不静默吞——宁可重报",
       detect_review_due(board_m1, m1_runs(),
                         comments_fetch=lambda n: {"body": rcpt(908)},
                         alive_fn=lambda p, _s=None: False) == ["908"])

    # ---- #495 M-2：S-返工 整域纳入——spawn --rework 打 S-返工 后，重交付回执+
    #      pid 死自动叫审（#473 实录 2026-09-05 08:40:34 S-审查→S-返工，REWORK
    #      回执 08:56:55 后 09:04-09:24 四轮静默，调度席 09:30:59 手工掰标签才触发）----
    board_m2 = {"908": {"state": "S-返工", "closed": False}}
    ck("M-2 S-返工+回执+pid 死 → 叫审（#473 形态，改前结构性盲区）",
       detect_review_due(board_m2, m1_runs(), comments_fetch=lambda n: rcpt_id1,
                         alive_fn=lambda p, _s=None: False) == ["908"])
    ck("M-2 S-返工 pid 活不触发（rework 会话在跑）",
       detect_review_due(board_m2, m1_runs(), comments_fetch=lambda n: rcpt_id1,
                         alive_fn=lambda p, _s=None: True) == [])
    ck("M-2 S-返工 最新评论非回执不触发（重交付未完）",
       detect_review_due(board_m2, m1_runs(),
                         comments_fetch=lambda n: {"id": 5005,
                                                   "body": "中途进展汇报"},
                         alive_fn=lambda p, _s=None: False) == [])
    ck("M-2 S-返工 同 id 一次性闸（幂等留守防重报）",
       detect_review_due(board_m2, m1_runs(recallReceiptId=5001),
                         comments_fetch=lambda n: rcpt_id1,
                         alive_fn=lambda p, _s=None: False) == [])
    ck("M-2 S-返工 新回执新 id 再武装（二次重交付）",
       detect_review_due(board_m2, m1_runs(recallReceiptId=5001),
                         comments_fetch=lambda n: rcpt_id2,
                         alive_fn=lambda p, _s=None: False) == ["908"])

    # ---- A+（#142）：放宽窗口模式——三种已知真实变体全命中 + 三类保守反例不误判 ----
    ck("变体①「## 工单 #N 交付回执（…）」命中（#118 实测形态）", is_receipt(
        "## 工单 #921 交付回执（REWORK 复核后重交付）\n\n### 一、自检清单\n", 921))
    ck("变体②「## #N 交付回执（三件套）」命中（#135 实测形态）", is_receipt(
        "## #922 交付回执（三件套）\n\n**commit `abcd123`**，分支已 push。", 922))
    ck("变体③粗体前缀「**工单 #N 交付回执（…）**」命中（#119 实测形态）", is_receipt(
        "**工单 #923 交付回执（R-RE-A6 · OCX SAT）** — 分支已 push（即交付）。", 923))
    ck("协调人散文提及「回执」不误判（无交付语义→须标题行）", not is_receipt(
        "工单 #924 的回执口径已按规范复核归档，无需重贴。", 924))
    ck("调度席预检评论不误判（真实 compose 形态：无交付关键词）", not is_receipt(
        "### 巡检预检（自动）\n\n工单 #925 · 分支 `t925-x` · 机械项自动化——"
        "红项仅标记不自动打回，由调度席裁决。", 925))
    ck("交付关键词但无本单号语境不误判（无号散文）", not is_receipt(
        "已交付，三件套已贴对应工单，请审查。", 926))
    ck("T3 预审报告不误判交付回执（#195 A1：报告引用回执原文也不触发）", not is_receipt(
        "### T3 预审报告\n\n工单 #901 六项复核完毕，交付回执与分支树均已独立验证。\n"
        "**建议：ACCEPT**", 901))

    # ---- A+（#153 A）：标题行 T<N> 形态——#150 实测漏检变体命中 + 两类保守反例 ----
    ck("变体④「## T150 交付回执」命中（#150 实测形态，#153 A）", is_receipt(
        "## T150 交付回执（分支 `t150-connectless-modswitch` @ abbb79d）\n\n**结论一句话**：实证完成。", 150))
    ck("T 形态跨单不误触：#151 回执对 150 不触发", not is_receipt(
        "## #151 交付回执（与 t150 同机互斥单错峰排队）", 150))
    ck("T 形态散文分支名不误触（非标题行）", not is_receipt(
        "分支 `t150-connectless-modswitch` 已交付，请审查。", 150))

    # ---- W-D（#227）：T3 报告豁免收窄为标题行级——REWORK 回执正文引用不再连坐 ----
    ck("W-D REWORK 回执正文引「对审：T3 预审报告」仍命中（#211 19:14:01 实测形态）",
       is_receipt("## 工单 #211 REWORK 回执\n\n**分支** `t211-title-wrap` @ af2af67\n"
                  "**对审**：T3 预审报告（18:40）D1【严重】逐条收口，另附验证。", 211))
    ck("W-D T3 报告头豁免不失效：正文引 REWORK 回执/交付字样仍不触发",
       not is_receipt("### T3 预审报告\n\n工单 #901 六项复核，REWORK 回执与"
                      "交付回执均已独立验证。\n**建议：REWORK**", 901))

    # ---- #605 M-1：交付关键词否定语守卫——「未交付」暂停评论不误判成交付回执 ----
    ck("M-1 调度席暂停评论「前序产物未交付」不误判（#578 实测形态 2026-09-11 11:24）",
       not is_receipt("### 调度暂停：前序产物未交付（2026-09-11 / #592）\n"
                      "#578 依赖 #576/#577 的受审构造/曲面/独立资格包；目前两席刚启动，"
                      "不能越级执行。", 578))
    ck("M-1 干净「交付」与否定语同窗共存仍判真（单处否定不连坐）",
       is_receipt("## 工单 #931 交付回执\n\n前序产物未交付问题已解决，本单交付如下。", 931))
    ck("M-1 否定语变体（不/没/无/非+交付）均不判真",
       not is_receipt("工单 #932 依赖 #930，暂不交付，等前置合入。", 932)
       and not is_receipt("工单 #933 尚没交付，进程已死。", 933)
       and not is_receipt("工单 #934 无交付记录，请调度席过问。", 934)
       and not is_receipt("工单 #935 非交付状态（S-阻塞），勿按回执处理。", 935))
    ck("M-1 标题行回执判定不受否定语影响（REWORK 回执仍命中）",
       is_receipt("## 工单 #936 REWORK 回执\n\n前序未交付项已逐条收口。", 936))

    # ---- A：流转（假 api 捕获 PUT）与 C：对账（临时 runs 文件）----
    orig = (api, RUNS, pid_alive)
    try:
        puts: list[tuple[str, str, dict | None]] = []

        def fake_api(method: str, path: str, payload: dict | None = None,
                     timeout: int = 15) -> object:
            if method == "GET" and path.endswith("/labels?limit=100"):
                return [{"name": "S-执行中", "id": 1}, {"name": "S-审查", "id": 2},
                        {"name": "T-工单", "id": 3}]
            if method == "GET" and path == f"/repos/{REPO}/issues/901":
                return {"labels": [{"name": "S-执行中"}, {"name": "T-工单"}]}
            if method == "GET" and path == f"/repos/{REPO}/issues/907":
                return {"labels": [{"name": "S-审查"}, {"name": "T-工单"}]}
            if method == "GET" and path == f"/repos/{REPO}/issues/931":
                return {"labels": [], "body": "元信息\n\nT2；工单席（前置满足后）\n\n正文"}
            if method == "GET" and path == f"/repos/{REPO}/issues/932":
                return {"labels": [], "body": "大单复核下沉：T2/T3 级工单的六项复核改为两段式"}
            if method in ("PUT", "PATCH"):
                puts.append((method, path, payload))
            return {}

        globals()["api"] = fake_api
        ck("流转动作行文案", transition_review("901").startswith("REVIEW-DUE #901"))
        ck("W-B held 动作行：如实写「维持 S-审查」不谎报「已流转」（#242 形态）",
           "维持 S-审查" in transition_review("907", held=True)
           and "已流转" not in transition_review("907", held=True))
        ck("M-1 recall 动作行：回诊文案如实区分打标形态（不假称 spawn 打标）",
           "REWORK 重交付回诊（无打标通路" in transition_review("907", recall=True)
           and "spawn 打标" not in transition_review("907", recall=True))
        ck("M-2 动作行 state=S-返工：held/recall 均写「S-返工 → S-审查」不写「维持」",
           "S-返工 → S-审查" in transition_review("907", held=True, state="S-返工")
           and "维持" not in transition_review("907", held=True, state="S-返工")
           and "S-返工 → S-审查" in transition_review("907", recall=True, state="S-返工")
           and "维持" not in transition_review("907", recall=True, state="S-返工"))
        ck("M-2 动作行缺省 state（#341 形态）文案不回退——维持 S-审查 两路径原样",
           "维持 S-审查" in transition_review("907", held=True)
           and "维持 S-审查" in transition_review("907", recall=True))
        ck("E1 全链：内容信号→建议 T3 预审（不问标签，红队 A4）",
           "建议 T3 预审" in transition_review(
               "901", {"chain": "全链", "chain_signals": ["动 src/ 生产码"],
                       "red": False, "diff_lines": 420})
           and "spawn.py review 901" in transition_review("901", {"chain": "全链"}))
        ck("E1 中链/免/红项/diff≥50 分流文案（#195 E1）",
           "中链" in transition_review("901", {"chain": "中链"})
           and "免裁决直过" in transition_review(
               "901", {"chain": "免", "red": False, "diff_lines": 30})
           and "有红项" in transition_review("901", {"chain": "免", "red": True, "diff_lines": 30})
           and "快审" in transition_review("901", {"chain": "免", "red": False, "diff_lines": 80}))
        ck("issue_tier：缺标签回退元信息节解析、正文叙述不误命中、标签优先（#195 A1）",
           issue_tier("931") == "T2" and issue_tier("932") == ""
           and issue_tier("901", "T3") == "T3" and issue_tier("999") == "")
        ck("流转 PUT=保留非S-标签+贴 S-审查",
           puts and puts[0][0] == "PUT" and puts[0][1].endswith("/issues/901/labels")
           and puts[0][2] == {"labels": [3, 2]})
        tmp = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-")) / "runs.json"
        globals()["RUNS"] = tmp

        def dead(_pid, _started_at=None) -> bool | None:
            return False

        globals()["pid_alive"] = dead
        tmp.write_text(json.dumps(
            {"901": {"status": "running", "pid": 1},
             "907": {"status": "zombie-cleaned", "pid": 2},
             "908": {"status": "merged", "pid": 3},
             "909": {"status": "merged", "pid": 4}}, ensure_ascii=False), encoding="utf-8")
        rboard = {"901": {"closed": True, "state": "S-已合"},
                  "907": {"closed": True, "state": "S-已合"},
                  "908": {"closed": True, "state": "S-废单"},
                  "909": {"closed": False, "state": "S-已合"}}
        changed, det = reconcile_runs(rboard)
        data = json.loads(tmp.read_text(encoding="utf-8"))
        ck("对账 running→merged", changed == 3 and data["901"]["status"] == "merged")
        ck("M-1 明细串落史：条数一致且 #n→终态/补关 全齐（#376）",
           det == "#901→merged、#908→aborted、#909→补关")
        ck("对账 merged+废单标签→aborted 纠正", data["908"]["status"] == "aborted")
        ck("zombie-cleaned 人工态不覆盖", data["907"]["status"] == "zombie-cleaned")
        patches = [p for p in puts if p[0] == "PATCH"]
        ck("反向收口：open+S-已合+pid 死 → PATCH 补关（#153 C）",
           patches and patches[0][1].endswith("/issues/909")
           and patches[0][2] == {"state": "closed"})
        rboard["909"]["closed"] = True  # 模拟 PATCH 已生效（Gitea 侧 issue 已关）
        ck("重复跑幂等（0 条）", reconcile_runs(rboard) == (0, ""))

        # ---- W-A（#243）：RECONCILE 覆盖 -review 条目（board 只收 issue 号的盲区）----
        # 真实形态：211-review 起 13 条 running 陈态，主单早已 S-已合关单、席 pid 死
        tmp.write_text(json.dumps(
            {"901": {"status": "merged", "pid": 1},
             "901-review": {"status": "running", "pid": 5},
             "902-review": {"status": "running", "pid": 6}}, ensure_ascii=False), encoding="utf-8")
        rboard_rw = {"901": {"closed": True, "state": "S-已合"},
                     "902": {"closed": False, "state": "S-审查"}}
        changed_rw, det_rw = reconcile_runs(rboard_rw)
        data_rw = json.loads(tmp.read_text(encoding="utf-8"))
        ck("对账 -review：主单已合+席 pid 死 → merged（#243 W-A）",
           changed_rw == 1 and data_rw["901-review"]["status"] == "merged")
        ck("M-1 明细串：-review 键同格式（#376）", det_rw == "#901-review→merged")
        ck("对账 -review：issue open 审查中不动（#243 W-A）",
           data_rw["902-review"]["status"] == "running")
        ck("对账 -review 幂等（0 条）", reconcile_runs(rboard_rw) == (0, ""))

        # ---- M-2（#613）：终态席条目 turnStatus=running 死账清理——473-review/
        # 578-review 实证形态（status 已 merged、turnStatus 残留 running）----
        tmp.write_text(json.dumps(
            {"901-review": {"status": "merged", "pid": 5, "turnStatus": "running"},
             "902-review": {"status": "merged", "pid": 6, "turnStatus": "done"},
             "903-review": {"status": "zombie-cleaned", "pid": 7, "turnStatus": "running"},
             "904-review": {"status": "merged", "pid": 8, "turnStatus": "running"}},
            ensure_ascii=False), encoding="utf-8")
        rboard_ts = {"901": {"closed": True, "state": "S-已合"},
                     "903": {"closed": True, "state": "S-已合"},
                     "904": {"closed": False, "state": "S-审查"}}
        changed_ts, det_ts = reconcile_runs(rboard_ts)
        data_ts = json.loads(tmp.read_text(encoding="utf-8"))
        ck("M-2 死账清理：终态席条目 turnStatus running→done（473/578-review 实证形）",
           changed_ts == 1 and data_ts["901-review"]["turnStatus"] == "done")
        ck("M-2 明细串同格式（#376 口径）", det_ts == "#901-review→turnStatus done")
        ck("M-2 守卫：turnStatus 已 done 不重复计/人工态不覆盖/open 主单不动",
           data_ts["902-review"]["turnStatus"] == "done"
           and data_ts["903-review"]["turnStatus"] == "running"
           and data_ts["904-review"]["turnStatus"] == "running")
        ck("M-2 幂等：清理后 0 条", reconcile_runs(rboard_ts) == (0, ""))

        # ---- M-2（#321）：board 查无此号的 running 陈键隔离（951 僵尸键三连窗实证）----
        old_s = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 25 * 3600))
        young_s = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 3600))
        zboard = {str(i): {"closed": False, "state": "S-执行中"} for i in range(1000, 1055)}
        tmp.write_text(json.dumps(
            {"951": {"status": "running", "pid": "123", "startedAt": old_s},
             "952": {"status": "running", "startedAt": young_s},
             "abc": {"status": "running", "startedAt": old_s}}, ensure_ascii=False), encoding="utf-8")
        zchanged, det_z = reconcile_runs(zboard)
        zdata = json.loads(tmp.read_text(encoding="utf-8"))
        ck("M-2 僵尸键隔离：无此号+running+pid 死+startedAt>24h → zombie-cleaned（951 实证形）",
           zchanged == 1 and zdata["951"]["status"] == "zombie-cleaned"
           and zdata["951"].get("closedAt"))
        ck("M-1 明细串：zombie-cleaned 同格式（#376）", det_z == "#951→zombie-cleaned")
        ck("M-2 守卫：startedAt<24h/非数字键 → 不隔离（小板由 ≥50 守卫同拦）",
           zdata["952"]["status"] == "running" and zdata["abc"]["status"] == "running")
        ck("M-2 幂等：zombie-cleaned 人工态不再复发", reconcile_runs(zboard) == (0, ""))

        def alivewithruns(_pid, _started_at=None) -> bool | None:
            return True

        globals()["pid_alive"] = alivewithruns
        data["901"]["status"] = "running"
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        puts.clear()
        unchanged = reconcile_runs(rboard) == (0, "") and \
            json.loads(tmp.read_text(encoding="utf-8"))["901"]["status"] == "running"
        ck("pid 活不对账", unchanged)
        ck("pid 活不补关（反向收口同守卫）", not [p for p in puts if p[0] == "PATCH"])
        shutil.rmtree(tmp.parent, ignore_errors=True)
    finally:
        globals()["api"], globals()["RUNS"], globals()["pid_alive"] = orig

    # ---- B（#153）：recover 回执守卫——env 通道已交付单（无 turnStatus）不续跑 ----
    # #243 W-D：守卫判定改 _find_receipt_comment（内部走 api 拉评论倒查），打桩随迁
    import contextlib
    import io
    grig = (board_state, load_runs, comments_meta, api, pid_alive)
    try:
        globals()["board_state"] = lambda: {"930": {"state": "S-执行中", "closed": False}}
        globals()["load_runs"] = lambda: {"930": {"status": "running", "pid": 1,
                                                  "recoveries": 0}}
        globals()["comments_meta"] = lambda nums: {"930": "2026-08-28 00:00:00"}  # 评论>10min
        globals()["pid_alive"] = lambda p, s=None: False
        globals()["api"] = lambda m, u, body=None: [
            {"body": "## T930 交付回执（env 通道无 turnStatus）"}]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_recover(False)
        ck("recover 回执守卫：已交付单不续跑转审查（#153 B）",
           "不续跑" in buf.getvalue() and "异常退出候选" not in buf.getvalue())
        globals()["api"] = lambda m, u, body=None: [{"body": "中途进展汇报，尚未交付"}]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_recover(False)
        ck("recover 非回执照常候选（不误伤真中断单）", "异常退出候选" in buf.getvalue())
        globals()["api"] = lambda m, u, body=None: [
            {"body": "## T930 交付回执"},
            {"body": "### T3 预审报告\n（结论：…）"}]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_recover(False)
        ck("W-D recover 守卫：T3 报告掩蔽回执仍不续跑（#231 22:26 形态，倒查兜住）",
           "不续跑" in buf.getvalue() and "异常退出候选" not in buf.getvalue())
    finally:
        (globals()["board_state"], globals()["load_runs"], globals()["comments_meta"],
         globals()["api"], globals()["pid_alive"]) = grig

    # ---- #524 M-3：调度席暂停令守卫——评论形态暂停（晚于本代 startedAt）不自动续跑 ----
    grig524 = (board_state, load_runs, comments_meta, api, pid_alive)
    try:
        globals()["board_state"] = lambda: {"931": {"state": "S-执行中", "closed": False}}
        globals()["comments_meta"] = lambda nums: {"931": "2026-08-28 00:00:00"}
        globals()["pid_alive"] = lambda p, s=None: False
        globals()["api"] = lambda m, u, body=None: [
            {"body": "【调度席·暂停 01:37】改逐步打法，新卡拆分",
             "created_at": "2026-09-06T01:37:14+08:00"}]
        globals()["load_runs"] = lambda: {"931": {"status": "running", "pid": 2,
                                                  "startedAt": "2026-09-06 01:00:00",
                                                  "recoveries": 0}}  # 本代早于暂停令
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_recover(False)
        ck("recover 暂停令守卫：调度席评论暂停（晚于本代）不自动续跑（#518 01:48:10 实证）",
           "不自动续跑" in buf.getvalue() and "异常退出候选" not in buf.getvalue())
        globals()["load_runs"] = lambda: {"931": {"status": "running", "pid": 2,
                                                  "startedAt": "2026-09-06 02:00:00",
                                                  "recoveries": 0}}  # 重派新代晚于暂停令
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_recover(False)
        ck("recover 暂停令守卫：新代 startedAt 晚于暂停令=已解禁照常候选（不误伤真中断单）",
           "异常退出候选" in buf.getvalue())
        globals()["api"] = lambda m, u, body=None: [
            {"body": "调度席提到【调度席·暂停这个词只是散文引用", "created_at": "2026-09-06T01:37:14+08:00"}]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_recover(False)
        ck("recover 暂停令守卫：非首行前缀散文引用不拦截（保守优先同口径）",
           "异常退出候选" in buf.getvalue())
    finally:
        (globals()["board_state"], globals()["load_runs"], globals()["comments_meta"],
         globals()["api"], globals()["pid_alive"]) = grig524

    # ---- #638 ①②：recover 全卷倒查回执守卫 + 滞留标签补流转——#585 实证
    # 2026-09-12 23:27 调度席勘正（非审查非回执夹层）截停保守走查 → 守卫未命中
    # → 23:47 recover --execute 误续跑已交付单（机器代笔留痕）----
    grig638 = (board_state, load_runs, comments_meta, api, pid_alive, set_state_label)
    try:
        globals()["board_state"] = lambda: {"585": {"state": "S-执行中", "closed": False}}
        globals()["load_runs"] = lambda: {"585": {"status": "running", "pid": 1,
                                                  "recoveries": 0}}
        globals()["comments_meta"] = lambda nums: {"585": "2026-08-28 00:00:00"}  # 评论>10min
        globals()["pid_alive"] = lambda p, s=None: False
        flow_puts: list[tuple[str, str]] = []
        globals()["set_state_label"] = lambda num, state: flow_puts.append((num, state))
        # #585 真实评论序列（api 时序=旧→新；comment id 与 2026-09-12 23:47 时刻在卷一致）
        globals()["api"] = lambda m, u, body=None: [
            {"id": 23410, "created_at": "2026-09-12T20:46:00+08:00",
             "body": "## 工单 #585 交付回执\n**判定：PASS_STEP_EXACT_GEOMETRY_LOCAL**"},
            {"id": 23425, "created_at": "2026-09-12T21:09:40+08:00",
             "body": "### T3 预审报告\n工单 #585 0 阻断 / 0 严重 / 6 建议。"},
            {"id": 23666, "created_at": "2026-09-12T23:27:54+08:00",
             "body": "### 调度席终裁前置勘正（accept 尝试被 ④真红拦下——拦截正确）\n"
                     "venv 缺 OCP 环境面缺口，处置=#634 P0。"}]
        buf638 = io.StringIO()
        with contextlib.redirect_stdout(buf638):
            cmd_recover(False)
        ck("#638 ①验收：回执在卷+勘正/T3 夹层+标签滞留 → 不续跑（#585 23:47 误续跑形态）",
           "不续跑" in buf638.getvalue() and "异常退出候选" not in buf638.getvalue())
        ck("#638 ②验收：滞留 S-执行中补流转 S-审查（打标通路补全，恰好一次）",
           flow_puts == [("585", "S-审查")])
        ck("#638 全卷命中证据：尾巴携 comment id（可审计）",
           "comment 23410" in buf638.getvalue())
        # REWORK 待重交付态（终裁令为最新审查相关事件+旧回执在卷）——不续跑但尾巴
        # 如实指调度席重派（勿重叫审），补流转不触发（重交付回执由 #495 M-2 通路接管）
        flow_puts.clear()
        globals()["api"] = lambda m, u, body=None: [
            {"id": 1, "created_at": "2026-09-12T20:46:00+08:00",
             "body": "## 工单 #585 交付回执"},
            {"id": 2, "created_at": "2026-09-12T23:30:00+08:00",
             "body": "调度席终裁：REWORK——按勘正注 ③⑤⑥ 收口后重交付"}]
        buf638 = io.StringIO()
        with contextlib.redirect_stdout(buf638):
            cmd_recover(False)
        ck("#638 ①：REWORK 终裁后待重交付态（旧回执在卷）仍不续跑（fail-closed）",
           "不续跑" in buf638.getvalue() and "异常退出候选" not in buf638.getvalue())
        ck("#638 尾巴校准：待重交付态指调度席重派不叫审，且不触发补流转",
           "待调度席重派 worker" in buf638.getvalue()
           and "`api.py comments 585 2` 审查" not in buf638.getvalue()
           and flow_puts == [])
        # 验收③后半：真无回执态（勘正+进展汇报在卷、零回执）→ 照常候选（防堵真死单）
        globals()["api"] = lambda m, u, body=None: [
            {"id": 3, "created_at": "2026-09-12T23:27:54+08:00",
             "body": "### 调度席终裁前置勘正\n工单 #585 预检④未交付域真红拦下 accept"},
            {"id": 4, "created_at": "2026-09-12T22:00:00+08:00",
             "body": "进展汇报：编码中，尚未交付"}]
        buf638 = io.StringIO()
        with contextlib.redirect_stdout(buf638):
            cmd_recover(False)
        ck("#638 验收③：真无回执态照常候选（防把真死单也堵死）",
           "异常退出候选" in buf638.getvalue() and "不续跑" not in buf638.getvalue())
        # 守卫走查查询失败 → 跳过本轮不冒进（改前 fail-open 落到候选放行）
        globals()["api"] = lambda m, u, body=None: (_ for _ in ()).throw(OSError("net"))
        buf638 = io.StringIO()
        with contextlib.redirect_stdout(buf638):
            cmd_recover(False)
        ck("#638 ①：走查查询失败 → 跳过本轮不冒进（fail-closed）",
           "查询失败" in buf638.getvalue() and "异常退出候选" not in buf638.getvalue())

        # ---- #638 纯函数：_receipt_on_record 判定矩阵 ----
        globals()["api"] = lambda m, u, body=None: [
            {"id": 23410, "body": "## 工单 #585 交付回执"},
            {"id": 23425, "body": "### T3 预审报告\n工单 #585 复核。"},
            {"id": 23666, "body": "### 调度席终裁前置勘正\nvenv 缺 OCP"}]
        ck("#638 scan：#585 实测三层序列 → 命中回执 comment 23410",
           (_receipt_on_record(585)[0] or {}).get("id") == 23410
           and _receipt_on_record(585)[1] is True)
        globals()["api"] = lambda m, u, body=None: [
            {"id": 5, "body": "调度席终裁：ACCEPT——REWORK 已收口"},
            {"id": 4, "body": "### 巡检预检（自动）\n| ⑥ 证据包绑定 | ⚠ REWORK 重交付待复审重绑 |"},
            {"id": 3, "body": "### SESSION-HANDOFF（机器代笔）\n续跑留痕"},
            {"id": 2, "body": "## 工单 #586 交付回执"}]
        rc638 = _receipt_on_record(586)
        ck("#638 scan：终裁/预检（携 REWORK 文案）/机器代笔全透明 → 回执在下仍命中",
           (rc638[0] or {}).get("id") == 2)
        globals()["api"] = lambda m, u, body=None: [{"id": 1, "body": "进展汇报"}]
        ck("#638 scan：真无回执 → (None, True)（续跑合法通道）",
           _receipt_on_record(587) == (None, True))
        globals()["api"] = lambda m, u, body=None: []
        ck("#638 scan：空评论 → (None, True)", _receipt_on_record(587) == (None, True))
        globals()["api"] = lambda m, u, body=None: (_ for _ in ()).throw(OSError("net"))
        ck("#638 scan：查询失败 → (None, False)（调用方按不冒进处理）",
           _receipt_on_record(587) == (None, False))
        ck("#638 flow：S-返工 不在补流转域（REWORK 重交付由 #495 M-2 通路接管）",
           _stuck_label_flow("585", "S-返工") == "" and flow_puts == [])
        ck("#638 flow：S-审查 已在 HOLD 域不重复流转",
           _stuck_label_flow("585", "S-审查") == "" and flow_puts == [])
        globals()["set_state_label"] = lambda num, state: (_ for _ in ()).throw(OSError("api"))
        ck("#638 flow：流转失败转人工提示不抛（守卫主语义不受影响）",
           "标签补流转失败" in _stuck_label_flow("585", "S-执行中")
           and "请调度席手工贴" in _stuck_label_flow("585", "S-执行中"))
    finally:
        (globals()["board_state"], globals()["load_runs"], globals()["comments_meta"],
         globals()["api"], globals()["pid_alive"],
         globals()["set_state_label"]) = grig638

    # ---- W-D（#243）：已交付判定倒查 _find_receipt_comment——审查动静掩蔽回执不再误报 ----
    orig_api = globals().get("api")
    try:
        globals()["api"] = lambda m, u, body=None: [
            {"body": "## T930 交付回执（env 通道无 turnStatus）"},
            {"body": "### T3 预审报告\n（结论：…）"}]
        ck("W-D 倒查：T3 报告掩蔽回执 → 前翻命中（#231 22:26 轮误报形态）",
           (_find_receipt_comment(930) or {}).get("body", "").startswith("## T930"))
        globals()["api"] = lambda m, u, body=None: [
            {"body": "## T930 交付回执"},
            {"body": "调度席：顺延登记（普通评论，非审查动静）"}]
        ck("W-D 倒查：普通评论截停（不越过非审查评论，防旧回执+新状态误判）",
           _find_receipt_comment(930) is None)
        globals()["api"] = lambda m, u, body=None: []
        ck("W-D 倒查：无评论 → None（同 _fetch_last_comment 不触发口径）",
           _find_receipt_comment(930) is None)
    finally:
        globals()["api"] = orig_api

    # ---- M-2（#341）：_receipt_scan 双产出 + 叫审行建议校准（api 桩，不触网） ----
    orig_api = globals().get("api")
    try:
        globals()["api"] = lambda m, u, body=None: [
            {"id": 2, "body": "## 工单 #930 REWORK 回执\n交付。"},
            {"id": 3, "body": "### T3 预审报告\n工单 #930 二轮复核。"}]
        rc, rpt = _receipt_scan(930)
        ck("M-2 scan：T3 报告在回执之后 → (回执, True)（证据就绪信号）",
           (rc or {}).get("id") == 2 and rpt is True)
        ck("M-2 委托一致：_find_receipt_comment 恒等于 scan[0]（既有调用方零变化）",
           (_find_receipt_comment(930) or {}).get("id") == 2)
        globals()["api"] = lambda m, u, body=None: [
            {"id": 2, "body": "## 工单 #930 REWORK 回执\n交付。"}]
        ck("M-2 scan：仅回执无报告 → (回执, False)",
           (_receipt_scan(930)[0] or {}).get("id") == 2 and _receipt_scan(930)[1] is False)
        globals()["api"] = lambda m, u, body=None: [
            {"id": 2, "body": "## 工单 #930 REWORK 回执"},
            {"id": 4, "body": "### 巡检预检（自动）\n工单 #930 机械项"}]
        ck("M-2 scan：预检评论不算审查证据（patrol 自产，不触发改写）",
           _receipt_scan(930)[1] is False)
        globals()["api"] = lambda m, u, body=None: [
            {"id": 5, "body": "调度席终裁：ACCEPT"}]
        ck("M-2 scan：普通评论截停 → (None, False)",
           _receipt_scan(930) == (None, False))
        globals()["api"] = lambda m, u, body=None: []
        ck("M-2 scan：空评论 → (None, False)", _receipt_scan(930) == (None, False))
        globals()["api"] = lambda m, u, body=None: (_ for _ in ()).throw(OSError("net"))
        ck("M-2 scan：查询失败 → (None, False)（不触发口径）",
           _receipt_scan(930) == (None, False))
        ck("M-2 叫审尾巴：无报告保持取证命令原样",
           _dc_nag_tail(930, False) == "`api.py comments 930 2` 审查")
        ck("M-2 叫审尾巴：报告已贴改写终裁提醒",
           _dc_nag_tail(930, True) == "T3 报告已贴——待调度席终裁")

        # ---- M-1（#613）：_report_on_record 跨人工评论证据在卷判定——#578 实证
        # 形态（T3 21:23 在卷，调度席勘正 22:12 截停 _receipt_scan → 22:45 叫审
        # 行仍建议「api.py comments 578 2 审查」空转指挥）----
        def _c613(i, body):
            return {"id": i, "body": body}

        t3_613 = "### T3 预审报告\n**工单 #578 · 分支 t578-drum-head-conformance**"
        globals()["api"] = lambda m, u, body=None: [  # #578 实测时间线（api 时序=旧→新）
            _c613(6, "## 工单 #578 交付回执\n**交付**：PASS_DRUM_BODY_HEADS_LOCAL"),
            _c613(5, "### 巡检预检（自动）\n工单 #578 机械项自动化"),
            _c613(4, "调度席对预检④红的裁定：推流竞态假阳，不阻断"),
            _c613(3, t3_613),
            _c613(2, "### 巡检预检（自动）\n工单 #578 机械项自动化"),
            _c613(1, "调度席勘正（22:07）：本席 21:08 裁定「④红=推流竞态假阳」判断有误"),
        ]
        ck("M-1 证据在卷：T3 被人工勘正评论掩蔽仍判在卷（#578 22:45 实证形态）",
           _report_on_record(578) is True)
        ck("M-1 对照：_receipt_scan 同数据保守截停 seen_report=False（回执检测语义零变化）",
           _receipt_scan(578) == (None, False))
        globals()["api"] = lambda m, u, body=None: [  # 返工终裁令在 T3 之后=旧证据作废
            _c613(2, t3_613), _c613(1, "调度席终裁：REWORK-2——T3 复审判词照单执行")]
        ck("M-1 返工令在 T3 之后 → False（旧证据作废，叫审建议保守不变）",
           _report_on_record(555) is False)
        globals()["api"] = lambda m, u, body=None: [  # REWORK 重交付回执在 T3 之后=待审查
            _c613(2, t3_613),
            _c613(1, "## 工单 #599 REWORK 回执\n**REWORK-1 交付**：F1 必修已落地")]
        ck("M-1 新回执（REWORK 重交付）在 T3 之后 → False",
           _report_on_record(599) is False)
        globals()["api"] = lambda m, u, body=None: [  # 无掩蔽：T3 在回执后=原口径 True
            _c613(2, "## 工单 #605 交付回执"), _c613(1, t3_613)]
        ck("M-1 T3 在回执后无掩蔽 → True（与 seen_report 原口径一致）",
           _report_on_record(605) is True)
        globals()["api"] = lambda m, u, body=None: [_c613(1, "进展汇报：编码中")]
        ck("M-1 T3 不在卷 → False", _report_on_record(607) is False)
        globals()["api"] = lambda m, u, body=None: []
        ck("M-1 零评论 → False", _report_on_record(613) is False)
        globals()["api"] = lambda m, u, body=None: (_ for _ in ()).throw(OSError("net"))
        ck("M-1 查询失败 → False（宁叫审勿静默）", _report_on_record(613) is False)
        globals()["api"] = lambda m, u, body=None: [  # #634 P3：预检⑥在顶（携 #621 M-1
            # REWORK 文案）+ T3 在下——walk 曾在预检截停误 False，尾巴退化叫审
            _c613(3, "### 巡检预检（自动）\n| ⑥ 证据包绑定 | ⚠ REWORK 重交付待复审重绑"
                     "（证据包…≠当前…，accept 收口仍强制绑定） |"),
            _c613(2, "调度席口径注记：① 净增量辅注（merge-base 口径）"),
            _c613(1, t3_613),
        ]
        ck("#634 P3 预检在顶（携 REWORK 文案）+T3 在下 → True"
           "（自产动静透明化，叫审尾不退化）",
           _report_on_record(578) is True)

        # ---- M-1（#630）：_rework_wait_on_record REWORK 终裁后待重交付判定——
        # #583 实证形态（REWORK-2 终裁 14:58:24 为最新审查相关评论、T3 14:16:22
        # 证据已用尽、worker 重交付被配额拖到 17:09:33，15:45 催办行仍建议叫审
        # =空转指挥；api 时序=旧→新）----
        t3_630 = "### T3 预审报告\n**工单 #583 · 分支 t583-frozen-input-pins**"
        globals()["api"] = lambda m, u, body=None: [  # 14:57 态：T3 最新=等终裁
            _c613(1, "## 工单 #583 交付回执\n**交付**"),
            _c613(2, "### 巡检预检（自动）\n工单 #583 机械项"),
            _c613(3, "调度席终裁：**REWORK-1**——④门4c 红系真缺陷"),
            _c613(4, "## 工单 #583 REWORK 回执\n**REWORK-1 交付**"),
            _c613(5, "### 巡检预检（自动）\n工单 #583 机械项"),
            _c613(6, t3_630),
        ]
        ck("#630 M-1 T3 压顶 → False（等终裁态尾巴不变）",
           _rework_wait_on_record(583) is False)
        globals()["api"] = lambda m, u, body=None: [  # 15:45 态：终裁 R2 最新
            _c613(1, "## 工单 #583 交付回执\n**交付**"),
            _c613(2, "### 巡检预检（自动）\n工单 #583 机械项"),
            _c613(3, "调度席终裁：**REWORK-1**——④门4c 红系真缺陷"),
            _c613(4, "## 工单 #583 REWORK 回执\n**REWORK-1 交付**"),
            _c613(5, "### 巡检预检（自动）\n工单 #583 机械项"),
            _c613(6, t3_630),
            _c613(7, "调度席终裁：**REWORK-2（一行修）**——F1 GLOSSARY 消解"),
        ]
        ck("#630 M-1 REWORK 终裁令最新且无新回执 → True（#583 15:45 实证态）",
           _rework_wait_on_record(583) is True)
        globals()["api"] = lambda m, u, body=None: [  # D3 复合态：预检在顶+回执在下
            _c613(1, "调度席终裁：**REWORK-2（一行修）**——F1 GLOSSARY 消解"),
            _c613(2, "## 工单 #583 REWORK 回执\n**REWORK-2 交付**"),
            _c613(3, "### 巡检预检（自动）\n| ⑥ diff/证据包 | ⚠ REWORK 重交付待复审重绑"
                     "（证据包…≠当前…，accept 收口仍强制绑定） |"),
        ]
        ck("#630 D3 预检在顶（正文携 REWORK ⑥文案）+回执在下 → False"
           "（新交付待审叫审正确；v3.57 复合态回归修复）",
           _rework_wait_on_record(583) is False)
        globals()["api"] = lambda m, u, body=None: [  # D3 复核：受理在顶+回执在下
            _c613(1, "## 工单 #553 REWORK 回执\n**REWORK-2 交付**"),
            _c613(2, "### 巡检预检（自动）\n工单 #553 机械项"),
            _c613(3, "调度席受理 REWORK-2：研报数字勘正——处置符合反馈"),
        ]
        ck("#630 D3 受理在顶+回执在下 → False（受理后于重交付，回执在途待审）",
           _rework_wait_on_record(553) is False)
        globals()["api"] = lambda m, u, body=None: [  # 17:09 后：新回执在卷=该叫审
            _c613(1, "调度席终裁：**REWORK-2（一行修）**——F1 GLOSSARY 消解"),
            _c613(2, "## 工单 #583 REWORK 回执\n**REWORK-2 交付**"),
        ]
        ck("#630 M-1 新 REWORK 回执 → False（回执判定先于 REWORK 字样，叫审正确）",
           _rework_wait_on_record(583) is False)
        globals()["api"] = lambda m, u, body=None: [  # 终裁后 worker 进展汇报在最新
            _c613(1, "调度席终裁：**REWORK-2（一行修）**——F1 GLOSSARY 消解"),
            _c613(2, "进展汇报：F1 修改中，稍后重交付"),
        ]
        ck("#630 M-1 非审查评论不截停前翻 → True（最新审查相关事件仍=终裁令）",
           _rework_wait_on_record(583) is True)
        globals()["api"] = lambda m, u, body=None: [_c613(1, "进展汇报：编码中")]
        ck("#630 M-1 全程无 T3/回执/REWORK → False（叫审口径不变）",
           _rework_wait_on_record(607) is False)
        globals()["api"] = lambda m, u, body=None: []
        ck("#630 M-1 零评论 → False", _rework_wait_on_record(613) is False)
        globals()["api"] = lambda m, u, body=None: (_ for _ in ()).throw(OSError("net"))
        ck("#630 M-1 查询失败 → False（回落叫审口径，宁叫审勿静默）",
           _rework_wait_on_record(613) is False)
    finally:
        globals()["api"] = orig_api

    # ---- M-2（#341）桩跑 cmd_gate：叫审行建议校准端到端（全桩注入不触网） ----
    dcg = (globals()["board_state"], globals()["load_runs"], globals()["HISTORY"],
           globals()["META_LAST"], globals()["HANDOFF_LAST"], globals()["PLAN_DRAIN_FILE"],
           globals()["CHARTER_DIR"], globals()["is_peak"], globals()["pid_alive"],
           globals()["comments_meta"], globals()["api"],
           globals()["GATE_PENDING"], globals()["SENTINEL_LAST"], globals()["SENTINEL_RED"],
           globals()["DESK_CONFIG"], globals()["DESK_LEDGER"], globals()["DESK_RED"],
           globals()["DP_LEDGER"], globals()["GATE_HEARTBEAT_LOG"])
    dcg_sq = quota_state.quota_gate_actions
    dc_tmp2 = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-dcm2-"))
    try:
        (dc_tmp2 / "charter").mkdir()
        (dc_tmp2 / "handoff.txt").write_text(time.strftime("%Y-%m-%d"), encoding="utf-8")
        (dc_tmp2 / "meta.json").write_text(json.dumps(
            {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "events": 10 ** 6},
            ensure_ascii=False), encoding="utf-8")
        globals()["board_state"] = lambda: {
            "940": {"state": "S-审查", "closed": False},
            "941": {"state": "S-审查", "closed": False},
            "942": {"state": "S-审查", "closed": False}}
        globals()["load_runs"] = lambda: {
            str(k): {"status": "running", "pid": k, "startedAt": None}
            for k in (940, 941, 942)}
        globals()["pid_alive"] = lambda p, s=None: False
        globals()["comments_meta"] = lambda nums: {n: "2000-01-01 00:00:00" for n in nums}
        globals()["HISTORY"] = dc_tmp2 / "gate-h.jsonl"
        globals()["META_LAST"] = dc_tmp2 / "meta.json"
        globals()["HANDOFF_LAST"] = dc_tmp2 / "handoff.txt"
        globals()["PLAN_DRAIN_FILE"] = dc_tmp2 / "drain.txt"
        globals()["CHARTER_DIR"] = dc_tmp2 / "charter"
        globals()["is_peak"] = lambda: False
        for _g in ("GATE_PENDING", "SENTINEL_LAST", "SENTINEL_RED",
                   "DESK_CONFIG", "DESK_LEDGER", "DESK_RED", "DP_LEDGER",
                   "GATE_HEARTBEAT_LOG"):
            globals()[_g] = dc_tmp2 / f"absent-{_g}"
        quota_state.quota_gate_actions = lambda *a, **k: ([], [])

        def fake_api_dc(m, u, body=None):
            if u.endswith("/issues/940/comments?limit=50"):
                return [{"id": 21, "created_at": "2026-09-02T01:00:00+08:00",
                         "body": "## 工单 #940 REWORK 回执\n交付。"},
                        {"id": 22, "created_at": "2026-09-02T02:00:00+08:00",
                         "body": "### T3 预审报告\n工单 #940 复核。"}]
            if u.endswith("/issues/941/comments?limit=50"):
                return [{"id": 31, "created_at": "2026-09-02T02:00:00+08:00",
                         "body": "## 工单 #941 REWORK 回执\n交付。"},
                        {"id": 32, "created_at": "2026-09-02T02:30:00+08:00",
                         "body": "### T3 预审报告\n工单 #941 复核。"},
                        {"id": 33, "created_at": "2026-09-02T03:00:00+08:00",
                         "body": "### 巡检预检（自动）\n工单 #941 机械项"}]
            if u.endswith("/issues/942/comments?limit=50"):
                return [{"id": 41, "created_at": "2026-09-02T02:00:00+08:00",
                         "body": "## 工单 #942 REWORK 回执\n交付。"},
                        {"id": 43, "created_at": "2026-09-02T03:00:00+08:00",
                         "body": "### 巡检预检（自动）\n工单 #942 机械项"}]
            return []

        globals()["api"] = fake_api_dc
        buf_dc = io.StringIO()
        with contextlib.redirect_stdout(buf_dc):
            cmd_gate()
        out_dc = buf_dc.getvalue().splitlines()
        ck("M-2 桩跑 gate 前置：三单最新评论均非回执 → REVIEW-DUE 静默（不与 M-1 干扰）",
           not any("REVIEW-DUE" in ln for ln in out_dc))
        ck("M-2 桩跑 gate #940：S-审查+报告已贴 → 叫审行改终裁提醒（第十五窗 #319/#321 形态）",
           any("DEAD-CHECK #940" in ln and "T3 报告已贴——待调度席终裁" in ln
               for ln in out_dc))
        ck("M-2 桩跑 gate #941：预检掩蔽+报告已贴 → 同改写",
           any("DEAD-CHECK #941" in ln and "待调度席终裁" in ln for ln in out_dc))
        ck("M-2 桩跑 gate #942：报告未贴 → 保持原建议行（对照不误伤）",
           any("DEAD-CHECK #942" in ln and "`api.py comments 942 2` 审查" in ln
               for ln in out_dc))
    finally:
        (globals()["board_state"], globals()["load_runs"], globals()["HISTORY"],
         globals()["META_LAST"], globals()["HANDOFF_LAST"], globals()["PLAN_DRAIN_FILE"],
         globals()["CHARTER_DIR"], globals()["is_peak"], globals()["pid_alive"],
         globals()["comments_meta"], globals()["api"],
         globals()["GATE_PENDING"], globals()["SENTINEL_LAST"], globals()["SENTINEL_RED"],
         globals()["DESK_CONFIG"], globals()["DESK_LEDGER"], globals()["DESK_RED"],
         globals()["DP_LEDGER"], globals()["GATE_HEARTBEAT_LOG"]) = dcg
        quota_state.quota_gate_actions = dcg_sq
        shutil.rmtree(dc_tmp2, ignore_errors=True)

    # ---- #638 M-3 桩跑 cmd_gate：未交分支全卷兜底端到端（全桩注入不触网）——
    # #585 实证形态（勘正夹层截停保守走查 → 「未交——recover --execute」误判被
    # cron 机械执行 → 23:47 误续跑）三态对照 ----
    g638 = (globals()["board_state"], globals()["load_runs"], globals()["HISTORY"],
            globals()["META_LAST"], globals()["HANDOFF_LAST"], globals()["PLAN_DRAIN_FILE"],
            globals()["CHARTER_DIR"], globals()["is_peak"], globals()["pid_alive"],
            globals()["comments_meta"], globals()["api"],
            globals()["GATE_PENDING"], globals()["SENTINEL_LAST"], globals()["SENTINEL_RED"],
            globals()["DESK_CONFIG"], globals()["DESK_LEDGER"], globals()["DESK_RED"],
            globals()["DP_LEDGER"], globals()["GATE_HEARTBEAT_LOG"])
    g638_sq = quota_state.quota_gate_actions
    g638_tmp = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-t638-"))
    try:
        (g638_tmp / "charter").mkdir()
        (g638_tmp / "handoff.txt").write_text(time.strftime("%Y-%m-%d"), encoding="utf-8")
        (g638_tmp / "meta.json").write_text(json.dumps(
            {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "events": 10 ** 6},
            ensure_ascii=False), encoding="utf-8")
        globals()["board_state"] = lambda: {
            "950": {"state": "S-执行中", "closed": False},  # #585 形态：标签滞留
            "951": {"state": "S-返工", "closed": False},   # REWORK 终裁后待重交付
            "952": {"state": "S-执行中", "closed": False}}  # 真无回执（对照不误伤）
        globals()["load_runs"] = lambda: {
            str(k): {"status": "running", "pid": k, "startedAt": None}
            for k in (950, 951, 952)}
        globals()["pid_alive"] = lambda p, s=None: False
        globals()["comments_meta"] = lambda nums: {n: "2000-01-01 00:00:00" for n in nums}
        globals()["HISTORY"] = g638_tmp / "gate-h.jsonl"
        globals()["META_LAST"] = g638_tmp / "meta.json"
        globals()["HANDOFF_LAST"] = g638_tmp / "handoff.txt"
        globals()["PLAN_DRAIN_FILE"] = g638_tmp / "drain.txt"
        globals()["CHARTER_DIR"] = g638_tmp / "charter"
        globals()["is_peak"] = lambda: False
        for _g in ("GATE_PENDING", "SENTINEL_LAST", "SENTINEL_RED",
                   "DESK_CONFIG", "DESK_LEDGER", "DESK_RED", "DP_LEDGER",
                   "GATE_HEARTBEAT_LOG"):
            globals()[_g] = g638_tmp / f"absent-{_g}"
        quota_state.quota_gate_actions = lambda *a, **k: ([], [])
        flow_puts638: list[tuple[str, str]] = []

        def fake_api_638(m, u, body=None):
            if m == "GET" and u.endswith("/comments?limit=50"):
                if u.endswith("/issues/950/comments?limit=50"):  # #585 实测序列（旧→新）
                    return [{"id": 61, "created_at": "2026-09-12T20:46:00+08:00",
                             "body": "## 工单 #950 交付回执"},
                            {"id": 62, "created_at": "2026-09-12T21:09:40+08:00",
                             "body": "### T3 预审报告\n工单 #950 复核。"},
                            {"id": 63, "created_at": "2026-09-12T23:27:54+08:00",
                             "body": "### 调度席终裁前置勘正（accept 尝试被 ④真红拦下）\n"
                                     "venv 缺 OCP 环境面缺口"}]
                if u.endswith("/issues/951/comments?limit=50"):
                    return [{"id": 71, "created_at": "2026-09-12T20:46:00+08:00",
                             "body": "## 工单 #951 交付回执"},
                            {"id": 72, "created_at": "2026-09-12T23:30:00+08:00",
                             "body": "调度席终裁：REWORK——按勘正注 ③⑤⑥ 收口后重交付"}]
                if u.endswith("/issues/952/comments?limit=50"):
                    return [{"id": 81, "created_at": "2026-09-12T22:00:00+08:00",
                             "body": "进展汇报：编码中，尚未交付"},
                            {"id": 82, "created_at": "2026-09-12T23:27:54+08:00",
                             "body": "### 调度席终裁前置勘正\n预检④真红拦下 accept"}]
                return []
            if m == "GET" and u.endswith("/labels?limit=100"):
                return [{"name": "S-执行中", "id": 1}, {"name": "S-审查", "id": 2},
                        {"name": "S-返工", "id": 4}]
            if m == "GET" and u.endswith("/issues/950"):
                return {"labels": [{"name": "S-执行中"}]}
            if m == "GET" and u.endswith("/issues/951"):
                return {"labels": [{"name": "S-返工"}]}
            if m == "GET" and u.endswith("/issues/952"):
                return {"labels": [{"name": "S-执行中"}]}
            if m == "PUT":
                flow_puts638.append((u.rsplit("/issues/", 1)[1].split("/", 1)[0],
                                     (body or {}).get("labels")))
            return {}

        globals()["api"] = fake_api_638
        buf638g = io.StringIO()
        with contextlib.redirect_stdout(buf638g):
            cmd_gate()
        out638 = buf638g.getvalue().splitlines()
        ln950 = [ln for ln in out638 if "DEAD-CHECK #950" in ln]
        ln951 = [ln for ln in out638 if "DEAD-CHECK #951" in ln]
        ln952 = [ln for ln in out638 if "DEAD-CHECK #952" in ln]
        ck("#638 桩跑前置：三单最新评论均非回执 → REVIEW-DUE 静默（不与流转双报）",
           not any("REVIEW-DUE" in ln for ln in out638))
        ck("#638 桩跑 #950（#585 形态）：勘正夹层 → 已交付待审分类（不再出「未交」误判）",
           len(ln950) == 1 and "已交付待审" in ln950[0]
           and "全卷倒查命中交付回执" in ln950[0]
           and "进程死/未交" not in ln950[0]
           and "recover --execute" not in ln950[0])
        ck("#638 桩跑 #950：T3 在卷 → 终裁提醒尾巴 + 滞留标签补流转（PUT 捕获）",
           "T3 报告已贴——待调度席终裁" in ln950[0]
           and "标签滞留补流转 S-执行中 → S-审查" in ln950[0]
           and ("950", [2]) in flow_puts638)
        ck("#638 桩跑 #951（S-返工 REWORK 态）：准尾巴指调度席重派，不叫审不流转",
           len(ln951) == 1 and "已交付待审" in ln951[0]
           and "待调度席重派 worker" in ln951[0]
           and "`api.py comments 951 2` 审查" not in ln951[0]
           and not any(nid == "951" for nid, _ in flow_puts638))
        ck("#638 桩跑 #952（真无回执对照）：未交行零变化（防把真死单也堵死）",
           len(ln952) == 1 and "进程死/未交" in ln952[0]
           and "recover --execute" in ln952[0]
           and not any(nid == "952" for nid, _ in flow_puts638))
    finally:
        (globals()["board_state"], globals()["load_runs"], globals()["HISTORY"],
         globals()["META_LAST"], globals()["HANDOFF_LAST"], globals()["PLAN_DRAIN_FILE"],
         globals()["CHARTER_DIR"], globals()["is_peak"], globals()["pid_alive"],
         globals()["comments_meta"], globals()["api"],
         globals()["GATE_PENDING"], globals()["SENTINEL_LAST"], globals()["SENTINEL_RED"],
         globals()["DESK_CONFIG"], globals()["DESK_LEDGER"], globals()["DESK_RED"],
         globals()["DP_LEDGER"], globals()["GATE_HEARTBEAT_LOG"]) = g638
        quota_state.quota_gate_actions = g638_sq
        shutil.rmtree(g638_tmp, ignore_errors=True)

    # ---- C1（#195）：HOLD 解阻塞行附定性反证口径（#121 误诊教训成文） ----
    ck("HOLD 动作行含 C1 反证条款（已排除假设清单+反证尝试）",
       "已排除假设清单" in _hold_action("941", "S-阻塞")
       and "反证" in _hold_action("941", "S-阻塞")
       and "#121" in _hold_action("941", "S-阻塞"))

    # ---- W-B（#247）：HOLD 建议行复读压缩（#208 W5 同机制推广） ----
    full941 = _hold_action("941", "S-阻塞")
    ck("W-B 首现全文（零历史 → 完整建议块+C1 条款不丢）",
       _hold_echo("941", "S-阻塞", prev_summaries=[]) == full941)
    ck("W-B 逐字复读 → 压缩指针（×2、不含建议正文）",
       (lambda e: "已连续复读 2 轮" in e and "已排除假设清单" not in e
        and e.startswith("HOLD #941（S-阻塞）"))(
           _hold_echo("941", "S-阻塞", prev_summaries=[f"PRE; {full941}"])))
    ck("W-B 连读计数：两轮复读 → ×3",
       "已连续复读 3 轮" in _hold_echo(
           "941", "S-阻塞", prev_summaries=[full941, f"X; {full941}"]))
    ck("W-B 标签变化 → 新口径恢复全文（S-阻塞→S-审查）",
       _hold_echo("941", "S-审查",
                  prev_summaries=[full941, full941]) == _hold_action("941", "S-审查"))
    ck("W-B 断档归零（中间一轮无此行 → 重新全文首报）",
       _hold_echo("941", "S-阻塞", prev_summaries=[full941, "OTHER-LINE"])
       == full941)
    _rhe = globals()["_read_history_entries"]
    try:  # 缺省扫描路径打桩：gate/gate/housekeep 交错（2026-09-01 窗口 1:1 实测形态）
        globals()["_read_history_entries"] = lambda: [
            ("t1", {"cmd": "gate", "summary": full941}),
            ("t2", {"cmd": "gate", "summary": f"DEAD-CHECK x; {full941}"}),
            ("t3", {"cmd": "housekeep", "summary": "[RECONCILE] 无需修正"})]
        ck("W-B 缺省扫描 gate 同源：housekeep 轮交错不断档（混扫此场景退化全文）",
           "已连续复读 3 轮" in _hold_echo("941", "S-阻塞"))
    finally:
        globals()["_read_history_entries"] = _rhe

    # ---- D2/D4（#195）：recover 机器代笔骨架 + HANDOFF-DUE 每日首轮聚合 ----
    # #208：D2 断言原依赖 t195-dispatch-thinning 真实工作树存在——本窗实测该树被
    # 并行 housekeep gc 清掉后断言翻红（自检依赖活环境=flaky），改沙箱假树：
    # .git 目录桩令 worktree 分支命中，git status 在非仓目录失败由 _machine_handoff 捕获
    orig_wr = WORKERS_ROOT
    sand_wr = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-mh-"))
    (sand_wr / "t195-dispatch-thinning" / ".git").mkdir(parents=True)
    globals()["WORKERS_ROOT"] = sand_wr
    try:
        mh = _machine_handoff({"log": "", "branch": "t195-dispatch-thinning"}, "941")
    finally:
        globals()["WORKERS_ROOT"] = orig_wr
        shutil.rmtree(sand_wr, ignore_errors=True)
    ck("D2 机器代笔骨架：标记+worktree+续跑入口（#195 D2）",
       mh.startswith("### SESSION-HANDOFF") and "spawn.py 941" in mh
       and "t195-dispatch-thinning" in mh and "git status" in mh)
    # #720：codex/ 前缀卡正例——目录走剥前缀平面短键（旧码拼嵌套 codex/ 路径时
    # .git 探测必 False、代笔缺 worktree 段，本锚回归即红）；上锚 legacy 形态即负例
    orig_wr2 = WORKERS_ROOT
    sand_cx = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-mh-codex-"))
    (sand_cx / "t683-language-m18" / ".git").mkdir(parents=True)
    globals()["WORKERS_ROOT"] = sand_cx
    try:
        mh_cx = _machine_handoff({"log": "", "branch": "codex/t683-language-m18"}, "683")
    finally:
        globals()["WORKERS_ROOT"] = orig_wr2
        shutil.rmtree(sand_cx, ignore_errors=True)
    ck("D2-#720 codex/ 卡代笔 worktree 段在位：目录短键剥前缀命中平面树+分支名保真",
       "**worktree**" in mh_cx and str(sand_cx / "t683-language-m18") in mh_cx
       and "分支 `codex/t683-language-m18`" in mh_cx)
    orig_hl = HANDOFF_LAST
    tmp_hd = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-hd-")) / "hd.txt"
    globals()["HANDOFF_LAST"] = tmp_hd
    try:
        hboard = {"960": {"closed": False, "state": "S-执行中"},
                  "961": {"closed": True, "state": "S-已合"}}

        def fake_hcomments(n):
            # T3 208 F1：日期参数化（昨日基准），断言跨日可复现
            _yd = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
            _td = time.strftime("%Y-%m-%d")
            return {"960": [{"created_at": f"{_yd}T10:00:00+08:00",
                             "body": "## 工单 #960 交付回执\n### SESSION-HANDOFF\nsessionId"}],
                    "961": []}[n]

        _yd = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
        _td = time.strftime("%Y-%m-%d")
        a1 = handoff_due(hboard, fetch_comments=fake_hcomments, today=_yd)
        ck("D4 HANDOFF-DUE：聚合当日 handoff+看板快照（#195 D4）",
           a1.startswith("HANDOFF-DUE") and "#960" in a1 and "S-执行中×1" in a1)
        ck("D4 同日幂等（第二轮零噪音）",
           handoff_due(hboard, fetch_comments=fake_hcomments, today=_yd) == "")
        a2 = handoff_due(hboard, fetch_comments=fake_hcomments, today=_td)
        ck("D4 跨日再触发且隔日 handoff 不计入（#195 D4）",
           a2.startswith("HANDOFF-DUE") and "暂无" in a2)
    finally:
        globals()["HANDOFF_LAST"] = orig_hl
        shutil.rmtree(tmp_hd.parent, ignore_errors=True)

    # ---- F1（#195 T3 发现①）：REVIEW-MANDATORY 置顶红行 + 审查席失联连带（构造用例） ----
    fboard = {"970": {"state": "S-审查", "closed": False, "tier": "T2"}}
    fruns = {"970": {"status": "running", "pid": 1, "tier": "T2", "chain": "全链"}}
    l1 = _review_mandatory_lines(fboard, fruns, report_scan=lambda n: False,
                                 alive_fn=lambda p, s=None: False)
    ck("F1 无会话无报告 → REVIEW-MANDATORY 红行（禁止 accept）",
       len(l1) == 1 and "REVIEW-MANDATORY #970" in l1[0] and "禁止 accept" in l1[0])
    ck("F1 报告已贴 → 静默",
       _review_mandatory_lines(fboard, fruns, report_scan=lambda n: True,
                               alive_fn=lambda p, s=None: False) == [])
    ck("F1 审查席在跑 → 静默",
       _review_mandatory_lines(
           fboard, {**fruns, "970-review": {"status": "running", "pid": 9,
                                            "startedAt": "2026-08-30 09:00:00"}},
           report_scan=lambda n: False, alive_fn=lambda p, s=None: True) == [])
    l2 = _review_mandatory_lines(
        fboard, {**fruns, "970-review": {"status": "running", "pid": 9,
                                         "startedAt": "2026-08-30 09:00:00"}},
        report_scan=lambda n: False, alive_fn=lambda p, s=None: False)
    ck("F1 连带：审查席死且无报告 → REVIEW-SEAT-DEAD（重派指引）",
       "REVIEW-SEAT-DEAD #970" in "".join(l2) and "spawn.py review 970" in "".join(l2))
    ck("F1 中链/免/未触发单 → 静默",
       _review_mandatory_lines(
           {"971": {"state": "S-审查", "closed": False}},
           {"971": {"tier": "T1", "chain": "中链"}},
           report_scan=lambda n: False, alive_fn=lambda p, s=None: False) == []
       and _review_mandatory_lines(
           {"972": {"state": "S-执行中", "closed": False}},
           {"972": {"tier": "T3", "chain": "全链"}},
           report_scan=lambda n: False, alive_fn=lambda p, s=None: False) == [])

    # ---- W-F（#227）：REVIEW-MANDATORY 限频——首报落基准、窗内静默、超时重报、SEAT-DEAD 不限 ----
    wf_board = {"980": {"state": "S-审查", "closed": False, "tier": "T2"}}
    wf_runs = {"980": {"status": "running", "pid": 1, "tier": "T2", "chain": "全链"}}
    w0 = time.time()
    ck("W-F 首报：红行+rmAnnouncedAt 落 runs 条目",
       len(_review_mandatory_lines(wf_board, wf_runs, report_scan=lambda n: False,
                                   alive_fn=lambda p, s=None: False, now=w0)) == 1
       and bool(wf_runs["980"].get("rmAnnouncedAt")))
    ck("W-F 窗内（<2h）重报静默",
       _review_mandatory_lines(wf_board, wf_runs, report_scan=lambda n: False,
                               alive_fn=lambda p, s=None: False, now=w0 + 3600) == [])
    ck("W-F 超 2h 间隔重报",
       len(_review_mandatory_lines(wf_board, wf_runs, report_scan=lambda n: False,
                                   alive_fn=lambda p, s=None: False,
                                   now=w0 + int(2.1 * 3600))) == 1)
    # ---- #605 M-2：SEAT-DEAD 复读压缩+停滞升级（取代旧「不限频」——旧语义在
    # #605 窗实测退化为 #593/#599 各 15 轮全文连报零动作 6.3h 的警报疲劳）----
    seat_fresh = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(w0))
    wf_runs["980-review"] = {"status": "running", "pid": 9, "startedAt": seat_fresh}
    sd1 = _review_mandatory_lines(wf_board, wf_runs, report_scan=lambda n: False,
                                  alive_fn=lambda p, s=None: False,
                                  now=w0 + int(2.2 * 3600), prev_summaries=[])
    ck("M-2 SEAT-DEAD 首见全文（连带失联检测尾，无固定语=计事件）",
       len(sd1) == 1 and sd1[0].startswith("REVIEW-SEAT-DEAD #980")
       and "（连带失联检测）" in sd1[0])
    sd2 = _review_mandatory_lines(wf_board, wf_runs, report_scan=lambda n: False,
                                  alive_fn=lambda p, s=None: False,
                                  now=w0 + int(2.3 * 3600), prev_summaries=sd1)
    ck("M-2 SEAT-DEAD 同席复读压缩（固定语∈ECHO_REPEAT_MARKS → 纯复读轮 evt=False）",
       len(sd2) == 1 and "（同首轮口径，限频重报）" in sd2[0]
       and any(m in sd2[0] for m in ECHO_REPEAT_MARKS))
    sd3 = _review_mandatory_lines(wf_board, wf_runs, report_scan=lambda n: False,
                                  alive_fn=lambda p, s=None: False,
                                  now=w0 + int(2.3 * 3600), prev_summaries=None)
    ck("M-2 SEAT-DEAD 滑窗缺失退化为首见全文（fail-open 宁全文勿误伤）",
       len(sd3) == 1 and "（连带失联检测）" in sd3[0])
    seat_stale = time.strftime("%Y-%m-%d %H:%M:%S",
                               time.localtime(w0 - int(RSD_STALL_ESCALATE_H * 3600) - 60))
    wf_runs["980-review"]["startedAt"] = seat_stale
    sd4 = _review_mandatory_lines(wf_board, wf_runs, report_scan=lambda n: False,
                                  alive_fn=lambda p, s=None: False,
                                  now=w0, prev_summaries=sd3)
    ck("M-2 SEAT-DEAD 停滞 ≥4h 升级 DISPATCH-STALL（无固定语=恢复计事件）+基准落账",
       len(sd4) == 1 and "DISPATCH-STALL" in sd4[0]
       and "席死停滞已超 4h" in sd4[0]
       and bool(wf_runs["980-review"].get("rsdAnnouncedAt")))
    sd5 = _review_mandatory_lines(wf_board, wf_runs, report_scan=lambda n: False,
                                  alive_fn=lambda p, s=None: False,
                                  now=w0 + 3600, prev_summaries=sd4)
    ck("M-2 升级节拍内（<2h）回落压缩复读（不逐轮烧触发预算）",
       len(sd5) == 1 and "（同首轮口径，限频重报）" in sd5[0]
       and "DISPATCH-STALL" not in sd5[0])
    _rsd_base_before = wf_runs["980-review"]["rsdAnnouncedAt"]
    sd6 = _review_mandatory_lines(wf_board, wf_runs, report_scan=lambda n: False,
                                  alive_fn=lambda p, s=None: False,
                                  now=w0 + int(2.1 * 3600), prev_summaries=sd5)
    ck("M-2 超 2h 节拍再升级并续期基准（RM_REANNOUNCE_H 同款）",
       len(sd6) == 1 and "DISPATCH-STALL" in sd6[0]
       and wf_runs["980-review"]["rsdAnnouncedAt"] != _rsd_base_before)
    wf_runs["980-review"]["startedAt"] = time.strftime(
        "%Y-%m-%d %H:%M:%S", time.localtime(w0 + int(2.4 * 3600)))
    sd7 = _review_mandatory_lines(wf_board, wf_runs, report_scan=lambda n: False,
                                  alive_fn=lambda p, s=None: False,
                                  now=w0 + int(2.4 * 3600), prev_summaries=sd6)
    ck("M-2 重派后新席再死=新首见全文（startedAt 变 → 复读键变不误压）",
       len(sd7) == 1 and "（连带失联检测）" in sd7[0]
       and "DISPATCH-STALL" not in sd7[0])

    # ---- #596 M-1：无 runs 条目单限频基准落侧账本——#592 五连红行反例收口 ----
    ne_board = {"981": {"state": "S-审查", "closed": False, "tier": "T2"}}
    ne_runs: dict = {}
    real_rm_side = globals()["RM_SIDECAR"]
    tmp_rm = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-rmside-"))
    try:
        globals()["RM_SIDECAR"] = tmp_rm / "rm-side.json"
        ck("M-1 无条目首报：红行+基准落侧账本",
           len(_review_mandatory_lines(ne_board, ne_runs, report_scan=lambda n: False,
                                       alive_fn=lambda p, s=None: False, now=w0)) == 1
           and json.loads(globals()["RM_SIDECAR"].read_text(encoding="utf-8"))
           .get("981", "").startswith(time.strftime(
               "%Y-%m-%d", time.localtime(w0))))
        ck("M-1 无条目窗内（<2h）静默",
           _review_mandatory_lines(ne_board, ne_runs, report_scan=lambda n: False,
                                   alive_fn=lambda p, s=None: False,
                                   now=w0 + 3600) == [])
        ck("M-1 无条目超窗重报+基准续期",
           len(_review_mandatory_lines(ne_board, ne_runs, report_scan=lambda n: False,
                                       alive_fn=lambda p, s=None: False,
                                       now=w0 + int(2.1 * 3600))) == 1
           and json.loads(globals()["RM_SIDECAR"].read_text(encoding="utf-8"))["981"]
           == time.strftime("%Y-%m-%d %H:%M:%S",
                            time.localtime(w0 + int(2.1 * 3600))))
        globals()["RM_SIDECAR"] = tmp_rm / "corrupt.json"
        globals()["RM_SIDECAR"].write_text("not-json{", encoding="utf-8")
        ck("M-1 侧账本损坏 fail-open 照报",
           len(_review_mandatory_lines(ne_board, ne_runs, report_scan=lambda n: False,
                                       alive_fn=lambda p, s=None: False,
                                       now=w0)) == 1
           and isinstance(json.loads(globals()["RM_SIDECAR"].read_text(
               encoding="utf-8")), dict))  # 损坏件被首报落账覆写回合法 JSON
    finally:
        globals()["RM_SIDECAR"] = real_rm_side

    # ---- D（#147 A）：META-REVIEW 事件∨时间双触发 + meta-last 新旧格式兼容 ----
    orig_paths = (HISTORY, META_LAST)
    tmpdir = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-meta-"))
    try:
        hpath, mpath = tmpdir / "h.jsonl", tmpdir / "meta-last.txt"
        globals()["HISTORY"], globals()["META_LAST"] = hpath, mpath
        now_s = time.strftime("%Y-%m-%d %H:%M:%S")
        old13_s = time.strftime("%Y-%m-%d %H:%M:%S",
                                time.localtime(time.time() - 13 * 3600))

        def hline(i: int, ts: str, action: bool) -> str:
            return json.dumps({"ts": ts, "cmd": "gate",
                               "summary": f"ACTION-{i}" if action else "no-action"},
                              ensure_ascii=False)

        def write_h(count: int, ts: str) -> None:
            hpath.write_text("".join(hline(i, ts, True) + "\n"
                                     for i in range(count)), encoding="utf-8")

        hpath.write_text("\n".join([hline(1, now_s, True), hline(2, now_s, False),
                                    hline(3, old13_s, True)]) + "\n", encoding="utf-8")
        mpath.write_text("2", encoding="utf-8")
        ck("旧格式兼容读：行号 2 → (该行 ts, 前 2 行动作数=1)",
           _read_meta_last() == (_parse_local_ts(now_s), 1))
        mpath.write_text("3", encoding="utf-8")
        ck("旧格式：标记行 13h 前+动作增量 0 → 时间路径 DUE",
           (_meta_review_due() or "").startswith("距上次复盘 13."))
        mpath.write_text("999", encoding="utf-8")
        ck("旧格式行号越界 → fail-open DUE（参考点失效）",
           "参考点失效" in (_meta_review_due() or ""))
        mpath.write_text("not-a-number", encoding="utf-8")
        ck("meta-last 损坏 → fail-open DUE（v3.1 except→True 同口径）",
           "参考点失效" in (_meta_review_due() or ""))
        mpath.unlink()
        write_h(12, now_s)
        ck("缺 meta-last+全史动作轮 12 → 事件路径 DUE",
           "动作轮 12≥12" in (_meta_review_due() or ""))
        write_h(11, now_s)
        ck("缺 meta-last+动作轮 11 → 不 DUE", _meta_review_due() is None)
        write_h(12, now_s)
        mpath.write_text(json.dumps({"ts": now_s, "events": 999}, ensure_ascii=False),
                         encoding="utf-8")
        ck("新 JSON：ts 扫描 12 事件轮 ≥12 → DUE（v3.25 存储值 events 不参与判定）",
           "动作轮 12≥12" in (_meta_review_due() or ""))
        write_h(11, now_s)
        mpath.write_text(json.dumps({"ts": now_s, "events": 999}, ensure_ascii=False),
                         encoding="utf-8")
        ck("新 JSON：11<12 且 0h<12h → 不 DUE", _meta_review_due() is None)
        mpath.write_text(json.dumps({"ts": old13_s, "events": 15}, ensure_ascii=False),
                         encoding="utf-8")
        ck("新 JSON：事件增量 11<12 但 13h≥12h → 时间路径 DUE",
           (_meta_review_due() or "").startswith("距上次复盘 13."))
        mpath.write_text(json.dumps({"ts": now_s}, ensure_ascii=False),
                         encoding="utf-8")
        ck("新 JSON 缺 events → ts 扫描照判（11<12 且 0h<12h 不 DUE）",
           _meta_review_due() is None)
        # t281 F1：去重闸——已有元复盘单在办（meta_open=True）静默；烂尾（≥24h）/
        # 参考点失效不拦（fail-open 可重启）
        mpath.write_text(json.dumps({"ts": old13_s, "events": 15}, ensure_ascii=False),
                         encoding="utf-8")
        ck("F1 去重闸：13h 时间路径本应 DUE，meta_open=True → 在办静默",
           _meta_review_due(meta_open=True) is None
           and (_meta_review_due() or "").startswith("距上次复盘 13."))
        old25_s = time.strftime("%Y-%m-%d %H:%M:%S",
                                time.localtime(time.time() - 25 * 3600))
        mpath.write_text(json.dumps({"ts": old25_s, "events": 15}, ensure_ascii=False),
                         encoding="utf-8")
        ck("F1 烂尾重启：meta_open=True 但 25h≥24h → 恢复 DUE",
           (_meta_review_due(meta_open=True) or "").startswith("距上次复盘 25."))
        write_h(12, now_s)
        mpath.write_text(json.dumps({"ts": now_s, "events": 3}, ensure_ascii=False),
                         encoding="utf-8")
        ck("F1 去重闸对事件路径同效：ts 扫描 12 本应 DUE，meta_open=True → 静默",
           _meta_review_due(meta_open=True) is None
           and "动作轮 12≥12" in (_meta_review_due() or ""))
        mpath.write_text("not-a-number", encoding="utf-8")
        ck("F1 fail-open：参考点失效时 meta_open 不拦（仍 DUE）",
           "参考点失效" in (_meta_review_due(meta_open=True) or ""))
        # v3.25 M-1：事件口径收口——内务轮/空 summary 不计事件，[GAP] 断档照计
        ck("M-1 [RECONCILE] 打头内务轮不计事件",
           not _is_action_rec({"summary": "[RECONCILE] runs 终态对账：无需修正"}))
        ck("M-1 [SNAPSHOT]/[QUOTA] 打头内务轮不计事件",
           not _is_action_rec({"summary": "[SNAPSHOT] 账本快照 → snapshots/x"})
           and not _is_action_rec({"summary": "[QUOTA] Team1 探测 ok"}))
        ck("M-1 [GAP] 断档轮照计事件（断档即事件设计不变）",
           _is_action_rec({"summary": "[GAP] 巡检断档 50min（上一轮 X）; no-action"}))
        ck("M-1 空/缺失 summary 不计事件（旧口径空串误计）",
           not _is_action_rec({"summary": ""}) and not _is_action_rec({}))
        # v3.25 M-2：meta-reset 唯一入口——存储 legacy 口径供 v3.24- 旧引擎；引擎判定走 ts 扫描
        hpath.write_text("".join([
            hline(1, now_s, True), "\n",
            json.dumps({"ts": now_s, "cmd": "housekeep",
                        "summary": "[RECONCILE] runs 终态对账：无需修正"},
                       ensure_ascii=False), "\n",
            hline(2, now_s, True), "\n",
            hline(3, now_s, False), "\n"]), encoding="utf-8")
        cmd_meta_reset()  # 经 D 节沙箱重定向写 mpath（META_LAST 全局已换）
        data = json.loads(mpath.read_text(encoding="utf-8"))
        ck("M-2 meta-reset 落盘 legacy 口径 events=3（2 动作+1 内务，工单卡口径供旧引擎）",
           data["events"] == 3 and _parse_local_ts(data["ts"]) is not None)
        ck("M-2 引擎判定=ts 扫描新谓词：同刻重置 2 事件 <12 → 不 DUE（内务不计）",
           _meta_review_due() is None)
        # #329：now_s 刷新到 reset 之后——ref_ts=reset 落盘时刻，若沿用上文 now_s 构造
        # history，执行跨秒时 history ts < ref_ts → ts 扫描数 0 事件轮，下一条断言偶发
        # FAIL（本机实测一现；锚定同刻后稳定）。
        now_s = time.strftime("%Y-%m-%d %H:%M:%S")
        hpath.write_text("".join([hline(i, now_s, True) + "\n" for i in range(12)]
                                 + [json.dumps({"ts": now_s, "cmd": "housekeep",
                                                "summary": "[SNAPSHOT] 账本快照 → s"},
                                               ensure_ascii=False) + "\n",
                                    hline(13, now_s, False) + "\n"]),
                         encoding="utf-8")
        ck("M-2 ts 扫描豁免内务：旧口径 13 条动作（12 事件+1 内务+1 空转）→ 引擎恰 12≥12",
           "动作轮 12≥12" in (_meta_review_due() or ""))
        act = _meta_review_action("自上次复盘动作轮 12≥12")
        ck("DUE 文案=开 T1 元复盘工单（铁律②/R14 版）",
           act.startswith("META-REVIEW DUE → 开 T1 元复盘工单派工（铁律②/R14 版）")
           and "meta_review_template.md" in act)
        # ---- #641 M-1：meta-stats 双轴统计一等子命令（沙箱夹具逐项口径锚） ----
        _m0 = time.time() - 3600

        def _mts(off: int) -> str:
            return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(_m0 + off))

        stat_recs = [
            {"ts": _mts(0), "cmd": "gate", "summary": "ACTION-old"},  # 窗外（60min 前）
            {"ts": _mts(2940), "cmd": "gate",
             "summary": "PRECHECK #1（机械项全绿，评论已贴）"},  # 旧引擎轮：无 evt 字段
            {"ts": _mts(3000), "cmd": "gate", "evt": True,
             "summary": "[WAIVERS] n=2 · fp=aa · 同上轮未变; "
                        "REVIEW-DUE #2（最新评论命中交付回执+pid 死 → 已流转 S-审查）"
                        "; QUOTA-DEPLETED: 池耗尽 [BigModel Coding Plan（GLM 主力）"
                        " 429@(连0次); team1（d236f9de） 429@(连0次)]——spawn 已自动避开"},
            {"ts": _mts(3060), "cmd": "gate", "evt": False, "summary": "no-action"},
            {"ts": _mts(3120), "cmd": "gate", "evt": False,
             "summary": "GATE-DEDUP: 距上一 gate 轮 5.9min < 10min"
                        "——双触发源防重入轻量跳过"},
            {"ts": _mts(3180), "cmd": "gate", "evt": False,
             "summary": "[RECONCILE] runs 终态对账：无需修正; no-action"}]
        hpath.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n"
                                 for r in stat_recs), encoding="utf-8")
        mpath.write_text(json.dumps({"ts": _mts(2940), "events": 0},
                                    ensure_ascii=False), encoding="utf-8")
        _ms_lines: list[str] = []
        cmd_meta_stats(out=_ms_lines.append)
        _ms = "\n".join(_ms_lines)
        ck("#641 窗口起点回退链 meta-last ts：窗外 1 轮剔除总轮数=5（来源=meta-last）",
           f"窗口起点={_mts(2940)}（来源=meta-last）" in _ms and "总轮数=5" in _ms)
        ck("#641 轮轴双口径：evt 三分 1/3/1（无字段=旧引擎轮）+legacy 4 vs 结构化 2"
           "（[RECONCILE] 混装 no-action 轮 legacy 计入=已知漂移形态）+防重入跳过轮 1 单列",
           "evt=true 1 / evt=false 3 / 无字段 1" in _ms
           and "legacy 动作轮(≠no-action)=4" in _ms
           and "结构化动作轮=2" in _ms and "防重入跳过轮=1" in _ms)
        ck("#641 段轴：QUOTA 池详情伪影 BigModel/team1 双变体归并 QUOTA-DEPLETED×2"
           "（工单卡参考命令漏小写 team1）+内务/跳过段在全段留痕",
           "QUOTA-DEPLETED×2" in _ms and "no-action×2" in _ms
           and "[WAIVERS]×1" in _ms and "GATE-DEDUP×1" in _ms)
        ck("#641 真动作段单列确定序（次数降序+同数次字典序；无 [WAIVERS]/GATE-DEDUP 混入）",
           "段轴(真动作段): QUOTA-DEPLETED×2, PRECHECK×1, REVIEW-DUE×1" in _ms)
        _ms2_lines: list[str] = []
        cmd_meta_stats(since=_mts(3120), out=_ms2_lines.append)  # 显式 --since 覆盖 meta-last
        _ms2 = "\n".join(_ms2_lines)
        ck("#641 --since 显式覆盖 meta-last：窗口缩至 2 轮（跳过轮+内务轮）",
           "（来源=--since）" in _ms2 and "总轮数=2" in _ms2
           and "防重入跳过轮=1" in _ms2)
        _ms_bad = False
        try:
            cmd_meta_stats(since="2026-09-13 04:0x:00", out=lambda _s: None)
        except SystemExit:
            _ms_bad = True
        ck("#641 损坏 --since 拒绝（SystemExit 显式报错，非静默回退全量）", _ms_bad)
        _log_history("gate", "LONG" * 250)  # 1000 字符 > 旧 200 上限
        logged = json.loads(hpath.read_text(encoding="utf-8").splitlines()[-1])
        ck("history 截断上限 200→2000：1000 字符完整落盘（#187 D）",
           len(logged["summary"]) == 1000)
        _log_history("housekeep", "版本落痕探针")
        logged_v = json.loads(hpath.read_text(encoding="utf-8").splitlines()[-1])
        ck("W-A history 每行落 v=写入时版本（#247，部署滞后窗可直读）",
           logged_v.get("v") == __version__ and logged_v["cmd"] == "housekeep"
           and logged_v["summary"] == "版本落痕探针")
        # #265 W-C：巡检断档 [GAP] 落痕（now 注入；空史 fail-open 不标注）
        t_gap = _parse_local_ts(logged_v["ts"]) or time.time()
        _log_history("gate", "间隔 10min 普通轮", now=t_gap + 600)
        rec_g1 = json.loads(hpath.read_text(encoding="utf-8").splitlines()[-1])
        ck("W-C 间隔 <40min 不标注（普通续轮零噪音）",
           "[GAP]" not in rec_g1["summary"] and rec_g1["summary"] == "间隔 10min 普通轮")
        _log_history("housekeep", "no-action", now=t_gap + 3600)  # 距上轮 50min
        rec_g2 = json.loads(hpath.read_text(encoding="utf-8").splitlines()[-1])
        ck("W-C ≥40min 断档 summary 头部落 [GAP] 段含上一轮时刻"
           "（no-action 轮转为动作轮口径=断档即事件）",
           rec_g2["summary"].startswith("[GAP] 巡检断档 50min（上一轮 ")
           and rec_g2["summary"].endswith("）; no-action"))
        globals()["HISTORY"] = tmpdir / "h-empty.jsonl"
        _log_history("gate", "空史首轮不标注", now=t_gap + 3700)
        rec_g3 = json.loads(
            (tmpdir / "h-empty.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        ck("W-C 空史首轮不标注（无上一轮可比，fail-open）",
           "[GAP]" not in rec_g3["summary"] and rec_g3["summary"] == "空史首轮不标注")
        globals()["HISTORY"] = hpath
    finally:
        globals()["HISTORY"], globals()["META_LAST"] = orig_paths
        shutil.rmtree(tmpdir, ignore_errors=True)

    # ---- E（#174）：SPAWN-READY 排队等待时长可见化 ----
    t0 = time.time()
    created_36h_ago = time.strftime("%Y-%m-%dT%H:%M:%S+08:00",
                                    time.localtime(t0 - 12960))  # 恰 3.6h 前
    qboard = {"952": {"state": "S-排队", "closed": False, "created": created_36h_ago},
              "953": {"state": "S-排队", "closed": False,
                      "created": time.strftime("%Y-%m-%dT%H:%M:%S+08:00",
                                               time.localtime(t0 - 600))}}
    note = _queue_age_note(qboard, ["952", "953"], now=t0)
    ck("排队等待时长：双排队取最久且小时数正确（3.6h）",
       "#952 已等 3.6h" in note and "953" not in note)
    ck("排队等待时长：created 缺失/空排队返回空串（零噪音）",
       _queue_age_note({"954": {"state": "S-排队"}}, ["954"], now=t0) == ""
       and _queue_age_note(qboard, [], now=t0) == "")
    ck("排队等待时长：created 损坏不抛异常返回空串",
       _queue_age_note({"955": {"created": "not-a-time"}}, ["955"], now=t0) == "")
    # ---- #379 M-1：SPAWN-READY 排队积压升级语（≥2h 追加催办，<2h 零噪音） ----
    ck("379 M-1 最久排队 3.6h≥2h → 升级语随老化后缀追加",
       "⚠排队积压≥2h" in note and "请调度席优先补席或显式缓办" in note
       and note.index("已等 3.6h") < note.index("⚠排队积压"))
    ck("379 M-1 最久排队 10min<2h → 不升级（零噪音）",
       "⚠" not in _queue_age_note(qboard, ["953"], now=t0))
    ck("379 M-1 恰 2h 边界 → 升级（≥ 判定）与 1.9h → 不升级",
       "⚠排队积压" in _queue_age_note(
           {"956": {"created": time.strftime("%Y-%m-%dT%H:%M:%S+08:00",
                                             time.localtime(t0 - 7200))}},
           ["956"], now=t0)
       and "⚠" not in _queue_age_note(
           {"957": {"created": time.strftime("%Y-%m-%dT%H:%M:%S+08:00",
                                             time.localtime(t0 - 6840))}},
           ["957"], now=t0))

    # ---- F（#184）：QUOTA-DEPLETED gate 报警 + 429 铁证扫描 + 半窗恢复探测 ----
    pool_sub = quota_state.GLM_POOLS[1]  # 次位池（#301 增补 C 三级序=Team1 团队套餐 346fcdfd）
    fmt = lambda ep: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ep))  # noqa: E731
    st_one = {pool_sub: {"state": "depleted", "last_429": "2026-08-29 11:02:00",
                         "consec_429": 2, "recover_probe_due": ""}}
    urg, nor = quota_state.quota_gate_actions(st_one)
    ck("单池 depleted → normal 动作行（池名+429 时刻+连次），urgent 空",
       not urg and len(nor) == 1 and quota_state.POOL_LABELS[pool_sub] in nor[0]
       and "11:02" in nor[0] and "连2次" in nor[0])
    st_all = {p: {"state": "depleted", "last_429": "2026-08-29 11:02:00", "consec_429": 1,
                  "recover_probe_due": ""} for p in quota_state.GLM_POOLS}
    urg, nor = quota_state.quota_gate_actions(st_all)
    ck("全池耗尽 → urgent 置顶级行（🔴+无兜底派单将失败声明，#301 增补 B）",
       len(urg) == 1 and urg[0].startswith("🔴 QUOTA-DEPLETED: 全部 GLM 池")
       and "派单将失败" in urg[0] and "无兜底" in urg[0]
       and "opencodego" not in urg[0] and not nor)
    ck("零耗尽 → 两表皆空（零噪音）", quota_state.quota_gate_actions({}) == ([], []))
    ck("429 签名：responseStatus 实录形态命中（#184 铁证口径）",
       quota_state.scan_log('x" responseStatus: 429 y')[0] == "depleted")
    ck("429 签名：JSON status 形态命中",
       quota_state.scan_log('{"status": 429, "error": "quota"}')[0] == "depleted")
    ck("反例：seq 429/token 计数/散文提及不误报",
       quota_state.scan_log('"seq": 429, "sessionId": "s", totalInputTokens 43200')[1] is False
       and quota_state.scan_log("上次遇到 429 后我改为分批提交了")[1] is False)
    ck("输出迹象：turn.completed/toolCallId 判正常跑",
       quota_state.scan_log('"type":"e" turn.completed "toolName":"Bash"')[0] == "output")
    due_st = {pool_sub: {"state": "depleted", "last_429": "2026-08-29 11:02:00",
                         "consec_429": 1, "recover_probe_due": fmt(t0 - 60)},
              quota_state.GLM_POOLS[0]: {"state": "depleted", "last_429": "2026-08-29 11:02:00",
                                         "consec_429": 1, "recover_probe_due": fmt(t0 + 1800)}}
    probes = quota_recover_probes(probe_fn=lambda p: "ok", state=due_st, now=t0)
    ck("半窗到期才探：过期池在列且报恢复、未到期池不探",
       len(probes) == 1 and quota_state.POOL_LABELS[pool_sub] in probes[0]
       and "恢复 ok" in probes[0])
    ck("探测退避续期文案（仍 429，首见全文）", "退避续期" in quota_recover_probes(
        probe_fn=lambda p: "rate_limited", state=due_st, now=t0, prev_summaries=[])[0])
    ck("零到期零噪音", quota_recover_probes(probe_fn=lambda p: "ok", state={}, now=t0) == [])
    # ---- F（#187）：元复盘批次——SPAWN-READY 过滤/REVIEW-DUE 放宽/截断上限/落痕/待审老化 ----
    qboard = {"971": {"state": "S-排队", "closed": True},    # #183 形态①：已关仍挂排队
              "972": {"state": "S-排队", "closed": False},   # runs running → 排除（死活都不盲补席）
              "973": {"state": "S-排队", "closed": False},   # 干净排队 → 入选
              "974": {"state": "S-执行中", "closed": False}}  # 非排队 → 排除
    qruns = {"972": {"status": "running", "pid": 1}, "974": {"status": "running"}}
    ck("SPAWN-READY 过滤：已关单/在跑记录/非排队全排除（#187 A）",
       queued_spawnable(qboard, qruns) == ["973"])
    ck("SPAWN-READY 过滤：多单按号升序", queued_spawnable(
        {"976": {"state": "S-排队", "closed": False},
         "975": {"state": "S-排队", "closed": False}}, {}) == ["975", "976"])

    # ---- W-E（#227）：前置未合不广告——#216←#211/#217←#215/#221←#220 三张 HOLD 裁决工机器化 ----
    eboard = {"981": {"state": "S-排队", "closed": False,
                      "title": "A（协调人令，前置 #980）", "body": ""},
              "980": {"state": "S-执行中", "closed": False, "title": "前置单", "body": ""},
              "982": {"state": "S-排队", "closed": False,
                      "title": "B（前置 #980 同文件互斥）", "body": ""},
              "983": {"state": "S-排队", "closed": False,
                      "title": "C 无依赖标记", "body": "正文无标记"},
              "984": {"state": "S-排队", "closed": False,
                      "title": "D（前置 #999 不存在的单）", "body": ""}}
    ck("W-E 前置 open → 不进 SPAWN-READY",
       "981" not in queued_spawnable(eboard, {})
       and "982" not in queued_spawnable(eboard, {}))
    ck("W-E dep_blocked_queued 收录+升序",
       dep_blocked_queued(eboard) == {"981": "980", "982": "980"})
    ck("W-E 无标记/前置号不存在 → 照常广告（宁多广告不漏广告）",
       "983" in queued_spawnable(eboard, {}) and "984" in queued_spawnable(eboard, {}))
    eboard["980"]["closed"] = True  # 前置合入
    ck("W-E 前置合入（closed）→ 自动回到 SPAWN-READY",
       "981" in queued_spawnable(eboard, {}) and dep_blocked_queued(eboard) == {})
    orig_bs = globals()["api"]
    try:
        def fake_bs_api(method, path, payload=None, timeout=15):
            if method == "GET" and "/issues?" in path:
                return [{"number": 985, "title": "X", "state": "open",
                         "labels": [{"name": "S-排队"}],
                         "created_at": "2026-08-31T10:00:00+08:00",
                         "body": "依赖工单：#986（前置 #986 同文件互斥）" + "详" * 500},
                        {"number": 986, "title": "Y", "state": "open",
                         "labels": [{"name": "S-执行中"}], "created_at": "", "body": ""}]
            return {}
        globals()["api"] = fake_bs_api
        bs = board_state()
        ck("W-E board_state 落 body 头部 400 字符（零额外请求）",
           len(bs["985"]["body"]) == 400 and "前置 #986" in bs["985"]["body"])
        ck("W-E 依赖标记在正文头部 → 同样不广告",
           "985" not in queued_spawnable(bs, {})
           and dep_blocked_queued(bs) == {"985": "986"})
    finally:
        globals()["api"] = orig_bs

    # ---- M-1（#314）：SPAWN-GATED 登记/放行门槛单——#303 十轮假紧急催促收口 ----
    # 夹具复刻 #303 卡面形态：前置 #980 已合入（closed），剩余门槛=复合放行条件
    # （「产品线全收口后放行」无 open #M 可机读）+「禁止提前执行/仅登记」协调人令
    gboard = {"987": {"state": "S-排队", "closed": False,
                      "title": "HUD 美化（登记·收官项）（前置 #980 且产品线全收口后放行，协调人令）",
                      "body": "### 工单目标（登记单 · 协调人令）\n**执行时点（硬门槛）**：产品线里程碑"
                              "全部收口且看板产品池空——调度席按 PLAN-DRAIN/看板判定放行；"
                              "在此之前本单仅登记，**禁止提前执行**（协调人令）。",
                      "created": "2026-09-01T22:07:17+08:00"},
              "980": {"state": "S-执行中", "closed": True, "title": "前置单", "body": ""},
              "988": {"state": "S-排队", "closed": False,
                      "title": "普通排队单无门槛", "body": "正文无门槛标记"}}
    ck("M-1 门槛单（前置已合+禁止提前执行）→ 不进 SPAWN-READY",
       "987" not in queued_spawnable(gboard, {}) and "988" in queued_spawnable(gboard, {}))
    ck("M-1 gate_held_queued 收录命中标记（键=首个命中词原样）",
       gate_held_queued(gboard) == {"987": "仅登记"})
    ck("M-1 标记在标题也命中（「仅登记」卡头形）",
       _gate_hold(gboard, "987") == "仅登记"
       and _gate_hold({"989": {"state": "S-排队", "closed": False,
                               "title": "XX（仅登记·放行另令）", "body": ""}}, "989") == "仅登记")
    ck("M-1 无标记单照常广告（宁少广告不误伤正常排队）",
       gate_held_queued({"988": gboard["988"]}) == {}
       and _gate_hold(gboard, "988") == "")
    ck("M-1 前置 open 仍由 W-E 先拦（两过滤器正交，_dep_blocking 优先语义不变）",
       _dep_blocking({"990": {"state": "S-排队", "closed": False,
                              "title": "A（前置 #991）", "body": ""},
                      "991": {"state": "S-执行中", "closed": False,
                              "title": "前置", "body": ""}}, "990") == "991")
    ck("M-1 卡面解除门槛句 → 自动回 SPAWN-READY（无状态残留）",
       (lambda b: (_gate_hold(b, "987") == ""
                   and "987" in queued_spawnable(b, {})
                   and gate_held_queued(b) == {}))(
           dict(gboard, **{"987": dict(gboard["987"], body="放行令：产品线已全收口，本单可执行。")})))
    full_g = spawn_gated_line(gboard, prev_summaries=[])
    ck("M-1 SPAWN-GATED 行：首见全文（键+门槛语义尾）",
       full_g.startswith("SPAWN-GATED: #987←仅登记")
       and full_g.endswith("（放行条件达成/卡面解除门槛句后自动回 SPAWN-READY）"))
    ck("M-1 SPAWN-GATED 行：复读压缩为键+连计短行（含键自连计不断档）",
       "已连续 3 轮" in spawn_gated_line(
           gboard, prev_summaries=[f"PRE; {full_g}", full_g])
       and "SPAWN-GATED: #987←仅登记" in spawn_gated_line(
           gboard, prev_summaries=[full_g]))
    ck("M-1 SPAWN-GATED 行：单集变化键变自动回全文",
       spawn_gated_line(gboard, prev_summaries=[
           "SPAWN-GATED: #999←禁止提前执行——登记/放行门槛单，不广告不补席"
           "（放行条件达成/卡面解除门槛句后自动回 SPAWN-READY）"]) == full_g)
    ck("M-1 空门槛板 → 空串（gate 零噪音）",
       spawn_gated_line({"988": gboard["988"]}, prev_summaries=[]) == "")

    # ---- M-2（#376）：SPAWN-GATED 决策债升级语（挂卡 ≥24h 随压缩行置顶）----
    # _gate_key_first_age_hours 桩注入（真函数读 history 不可注入时刻）：
    # 25h 触发升级 / 23.9h 阈下无段 / None 缺省无段，键连计行为不受影响
    _orig_age376 = globals()["_gate_key_first_age_hours"]
    try:
        globals()["_gate_key_first_age_hours"] = lambda _k, now=None: 25.0
        esc_on = spawn_gated_line(gboard, prev_summaries=[full_g])
        globals()["_gate_key_first_age_hours"] = lambda _k, now=None: 23.9
        esc_off = spawn_gated_line(gboard, prev_summaries=[full_g])
        globals()["_gate_key_first_age_hours"] = lambda _k, now=None: None
        esc_na = spawn_gated_line(gboard, prev_summaries=[full_g])
    finally:
        globals()["_gate_key_first_age_hours"] = _orig_age376
    ck("M-2 决策债升级语：挂卡≥24h 压缩行携「⚠决策债≥24h——请调度席裁决」（#376）",
       "已连续 2 轮" in esc_on and "·挂卡 25h" in esc_on
       and "⚠决策债≥24h——请调度席裁决（放行/废单/改派）" in esc_on)
    ck("M-2 阈值下界与 age 缺省：23.9h/None 均无升级段且连计不受影响（#376）",
       "决策债" not in esc_off and "决策债" not in esc_na
       and "已连续 2 轮" in esc_off and "已连续 2 轮" in esc_na)

    # ---- M-1（#321）：前置列表形识别——#320 卡面真形回放（2026-09-02 07:04 轮穿透）----
    lboard = {"317": {"state": "S-执行中", "closed": False, "title": "B-M4 顺延收口", "body": ""},
              "318": {"state": "S-执行中", "closed": False, "title": "度量协议 v1.0 冻结评审", "body": ""},
              "320": {"state": "S-排队", "closed": False,
                      "title": "B-M6 执行卡——Training↔Training 双向全量对搬"
                               "（S3D Training→AvevaPlantSample + 反向；前置 SAVEWORK 修复/#317/#318）",
                      "body": "**前置**：SAVEWORK 修复（协调人令：没有保存不可以）；#317/#318 收口；"}}
    ck("M-1 紧邻形确认盲（v3.26 回放：DEP_MARK_RE 对 #320 卡面零命中）",
       DEP_MARK_RE.search(f"{lboard['320']['title']} {lboard['320']['body'][:400]}") is None)
    ck("M-1 列表形段扫：#320 前置 open（#317）→ 拦截+SPAWN-DEFERRED 可解释",
       _dep_blocking(lboard, "320") == "317"
       and "320" not in queued_spawnable(lboard, {})
       and dep_blocked_queued(lboard) == {"320": "317"})
    lboard["317"]["closed"] = True  # 前置①合入，②仍 open
    ck("M-1 列表形多前置：首个合入后仍拦（段内回退 #318）",
       _dep_blocking(lboard, "320") == "318" and "320" not in queued_spawnable(lboard, {}))
    lboard["318"]["closed"] = True  # 前置全合入
    ck("M-1 列表形前置全合入 → 自动回 SPAWN-READY",
       _dep_blocking(lboard, "320") == "" and "320" in queued_spawnable(lboard, {}))
    ck("M-1 反向指称不误伤（#N 位于关键词前=非依赖，排除「#N 的前置」）",
       _dep_blocking({"993": {"state": "S-排队", "closed": False,
                              "title": "收尾单（本单是 #992 的前置复述）", "body": ""},
                      "992": {"state": "S-执行中", "closed": False, "title": "主单", "body": ""}},
                     "993") == "")
    ck("M-1 紧邻形语义不变（前置 #N 直接命中，W-E 回归）",
       _dep_blocking({"994": {"state": "S-排队", "closed": False,
                              "title": "A（前置 #995）", "body": ""},
                      "995": {"state": "S-执行中", "closed": False, "title": "前置", "body": ""}},
                     "994") == "995")

    # ---- M-3（#321）：VERSION-LAG 改进批次登记-部署积压报警（纯注入离线桩）----
    def _mk_logs(subjects):
        return lambda: list(subjects)

    _subs = [
        "feat(gov): #314 元复盘第十三窗报告——改进 t314-meta-gated-queue@fddf3ed patrol v3.26（M-1）",
        "feat(gov): #312 元复盘第十二窗报告——改进指针 t312-meta-trigger-scope@3575894 patrol v3.25（M-1/M-2）",
        "feat(gov): #227 老批次换形落干——t227-meta-x@abc1234 patrol v3.10",
        "fix(bm4): 无指针普通提交 patrol 修订",
        "docs: 无版本戳报告提交"]
    _lag = version_lag_lines(log_fn=_mk_logs(_subs), deployed="3.23")
    ck("M-3 登记指针版本对照：v3.26/v3.25>3.23 双支点名、v3.10 老支静默",
       len(_lag) == 1 and _lag[0].startswith("[VERSION-LAG]")
       and "t314-meta-gated-queue@fddf3ed(v3.26)" in _lag[0]
       and "t312-meta-trigger-scope@3575894(v3.25)" in _lag[0]
       and "t227-meta-x" not in _lag[0] and "2 支" in _lag[0])
    ck("M-3 部署追平 → 消行（MAIN_REPO patrol.py 版本到 3.26 后 v3.25/3.26 静默）",
       version_lag_lines(log_fn=_mk_logs(_subs), deployed="3.26") == [])
    ck("M-3 无指针 log → 静默零行",
       version_lag_lines(log_fn=_mk_logs(["fix: 普通提交", "docs: 文档"]),
                         deployed="3.23") == [])

    def _log_broken():
        raise RuntimeError("git log down")
    ck("M-3 git log 失败 → 静默返回空（不产假报警）",
       version_lag_lines(log_fn=_log_broken, deployed="3.23") == [])

    _subs6 = [f"feat: #90{i} 报告——改进 t90{i}-meta-x@aaa000{i} patrol v3.99" for i in range(7)]
    _many = version_lag_lines(log_fn=_mk_logs(_subs6), deployed="3.27")
    ck("M-3 展示上限 5 支+计数完整（7 支→5 支…省略号）",
       len(_many) == 1 and "已登记未部署 7 支" in _many[0]
       and "t904-meta-x@aaa0004(v3.99)…" in _many[0]
       and "t905-meta-x" not in _many[0])

    # ---- W-C（#247）：SPAWN-READY 尊重调度席评论级 HOLD（#241 形态） ----
    hold_body = ("HOLD（调度席 巡检轮）：本单随 #239 ADR-002 同批落卷"
                 "（章程远景登记内容依赖 ADR 条文定稿）；ADR 合入后本单即刻 spawn")
    ck("W-C HOLD 评论首行命中（行首「HOLD（调度席」）",
       _dispatch_hold_note("241", fetch=lambda n: {"body": hold_body})
       .startswith("HOLD（调度席"))
    ck("W-C 普通评论/无评论/查询异常 → 空串不误判（宁多广告不漏广告）",
       _dispatch_hold_note("242", fetch=lambda n: {"body": "正常推进汇报，今日可交付"})
       == "" and _dispatch_hold_note("243", fetch=lambda n: None) == ""
       and _dispatch_hold_note("244", fetch=lambda n: {"body": "讨论 HOLD（调度席 用语"})
       == "")
    sp, hd = _partition_held(
        ["241", "243"],
        hold_fetch=lambda n: {"body": hold_body} if n == "241" else None)
    ck("W-C 分流：HOLD 单出列（携证据头段）、普通单保留可广告",
       sp == ["243"] and list(hd) == ["241"] and hd["241"].startswith("HOLD（调度席"))
    ck("W-C 分流：全 HOLD → 可广告队列为空（不再盲喊立即 spawn）",
       _partition_held(["241"], hold_fetch=lambda n: {"body": hold_body})
       == ([], {"241": hold_body.splitlines()[0][:60]}))

    # ---- #261：PLAN-DRAIN 产品池空转检测（空板+章程待办→行出/在跑→不出/连续计数→🔴） ----
    pd_tmp = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-pd-"))
    pd_led = pd_tmp / "plan-drain.txt"
    pd_charter = pd_tmp / "charter"
    pd_charter.mkdir()
    (pd_charter / "TRACK-T.md").write_text(
        "# 章程\n\n## 里程碑\n\n| ID | 内容 | 关卡 | 状态 |\n|---|---|---|:--:|\n"
        "| T-M0 | 待办里程碑 | 评审 | 待办 |\n"
        "| T-M1 | 已合里程碑 | 评审 | 已合（#1） |\n"
        "| T-M2 | 完成里程碑 | 评审 | 完成（#2） |\n"
        "| T-P0 | 样本征集 | 登记卡 | 待办 |\n\n"
        "## 远景\n\n| 计划物 | 定位 | 现状 |\n|---|---|---|\n"
        "| T-M9 | 远景件 | 待办 |\n", encoding="utf-8")
    pd_done = pd_tmp / "charter-done"
    pd_done.mkdir()
    (pd_done / "TRACK-DONE.md").write_text(
        "| ID | 内容 | 关卡 | 状态 |\n|---|---|---|:--:|\n"
        "| D-M0 | 全部完成 | 评审 | 完成（#1） |\n", encoding="utf-8")
    try:
        ck("PLAN-DRAIN 章程解析：里程碑表待办行收录、已合/完成不收、远景表「现状」列不混算",
           charter_pending_milestones(pd_charter) == ["TRACK-T:T-M0", "TRACK-T:T-P0"])
        ck("PLAN-DRAIN 章程目录缺失 → 空表不报警（宁漏报不误报）",
           charter_pending_milestones(pd_tmp / "nope") == [])
        ck("PLAN-DRAIN 空板+章程待办 → 行出（工单卡固定句式+已连续 1 轮+待办 ID 证据）",
           plan_drain_check({}, charter_dir=pd_charter, ledger=pd_led)
           == "PLAN-DRAIN：产品池空转（已连续 1 轮）——按总计划 §3/章程下一待办里程碑"
              "开单派发（依赖未就绪则开其前置链头）（章程待办：TRACK-T:T-M0、TRACK-T:T-P0）")
        ck("PLAN-DRAIN 连续计数：第二轮已连续 2 轮（小账本落痕）",
           "已连续 2 轮" in plan_drain_check({}, charter_dir=pd_charter, ledger=pd_led)
           and pd_led.read_text(encoding="utf-8") == "2")
        red3 = plan_drain_check({}, charter_dir=pd_charter, ledger=pd_led)
        ck("PLAN-DRAIN 连续 ≥3 轮升级 🔴 红色置顶（升级文案不换掉固定句式）",
           red3.startswith("🔴 PLAN-DRAIN：产品池空转（已连续 3 轮）")
           and "禁止再等" in red3 and pd_led.read_text(encoding="utf-8") == "3")
        ck("PLAN-DRAIN 有在跑产品单 → 不出（账本归零落痕）",
           plan_drain_check({"1": {"pool": "G-sp3d", "state": "S-执行中", "closed": False}},
                            charter_dir=pd_charter, ledger=pd_led) == ""
           and pd_led.read_text(encoding="utf-8") == "0")
        ck("PLAN-DRAIN busy 口径：排队/在审产品单也算在途（在审积压有 REVIEW-MANDATORY 覆盖）",
           plan_drain_check({"2": {"pool": "G-sp3d", "state": "S-排队", "closed": False}},
                            charter_dir=pd_charter, ledger=pd_led) == ""
           and plan_drain_check({"3": {"pool": "G-trackb", "state": "S-审查", "closed": False}},
                                charter_dir=pd_charter, ledger=pd_led) == "")
        ck("PLAN-DRAIN 归零后重新从 1 计：已关产品单/工具池单不算 busy（空转照报）",
           "已连续 1 轮" in plan_drain_check(
               {"4": {"pool": "G-sp3d", "state": "S-执行中", "closed": True}},
               charter_dir=pd_charter, ledger=pd_led)
           and "已连续 2 轮" in plan_drain_check(
               {"5": {"pool": "G-gov", "state": "S-执行中", "closed": False}},
               charter_dir=pd_charter, ledger=pd_led))
        ck("PLAN-DRAIN 章程无待办 → 空板也不出（产品线完成≠空转，账本归零）",
           plan_drain_check({}, charter_dir=pd_done, ledger=pd_led) == ""
           and pd_led.read_text(encoding="utf-8") == "0")

        # ---- #261 验收②：空板桩跑 cmd_gate——实测 PLAN-DRAIN 置顶行出场（全桩注入不触网） ----
        pdg = (globals()["board_state"], globals()["load_runs"], globals()["HISTORY"],
               globals()["META_LAST"], globals()["HANDOFF_LAST"], globals()["PLAN_DRAIN_FILE"],
               globals()["CHARTER_DIR"], globals()["is_peak"],
               globals()["GATE_PENDING"], globals()["SENTINEL_LAST"], globals()["SENTINEL_RED"],
               globals()["DESK_CONFIG"], globals()["DESK_LEDGER"], globals()["DESK_RED"])
        pdg_sq = quota_state.quota_gate_actions
        pdg_led = pd_tmp / "gate-drain.txt"
        pdg_meta = pd_tmp / "gate-meta.txt"
        pdg_meta.write_text(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                                        "events": 10 ** 6}, ensure_ascii=False),
                            encoding="utf-8")
        pdg_hand = pd_tmp / "gate-handoff.txt"
        pdg_hand.write_text(time.strftime("%Y-%m-%d"), encoding="utf-8")
        try:
            globals()["board_state"] = lambda: {}  # 空板桩
            globals()["load_runs"] = lambda: {}
            globals()["HISTORY"] = pd_tmp / "gate-h.jsonl"
            globals()["META_LAST"] = pdg_meta
            globals()["HANDOFF_LAST"] = pdg_hand
            globals()["PLAN_DRAIN_FILE"] = pdg_led
            globals()["CHARTER_DIR"] = pd_charter
            globals()["is_peak"] = lambda: False
            # #289：新 gating 面沙箱——巡检台未配置/哨兵无落痕/无 pending（桩跑零触网零真实文件）
            for _g in ("GATE_PENDING", "SENTINEL_LAST", "SENTINEL_RED",
                       "DESK_CONFIG", "DESK_LEDGER", "DESK_RED"):
                globals()[_g] = pd_tmp / f"absent-{_g}"
            quota_state.quota_gate_actions = lambda *a, **k: ([], [])
            outs = []
            for _ in range(3):  # 连续三轮空转 gate
                buf_g = io.StringIO()
                with contextlib.redirect_stdout(buf_g):
                    cmd_gate()
                outs.append(buf_g.getvalue().splitlines())
            ck("验收② 空板桩跑 gate：首行 ACTIONS(1) + PLAN-DRAIN 置顶首动作（已连续 1 轮）",
               outs[0][0] == "ACTIONS(1):"
               and outs[0][2] == " - PLAN-DRAIN：产品池空转（已连续 1 轮）——按总计划 §3/章程"
                                 "下一待办里程碑开单派发（依赖未就绪则开其前置链头）"
                                 "（章程待办：TRACK-T:T-M0、TRACK-T:T-P0）")  # [1]=#446 [MODE] 横幅
            ck("验收② 连续第二轮 gate：已连续 2 轮（小账本跨 gate 轮持久）",
               any("已连续 2 轮" in ln for ln in outs[1]))
            ck("验收② 连续第三轮 gate：🔴 红色置顶升级（置顶首动作+升级文案）",
               outs[2][0] == "ACTIONS(1):"
               and outs[2][2].startswith(" - 🔴 PLAN-DRAIN：产品池空转（已连续 3 轮）")
               and "禁止再等" in outs[2][2])
            globals()["board_state"] = lambda: {  # 有在跑产品单的桩板
                "1": {"state": "S-执行中", "closed": False, "title": "产品单", "lca": "",
                      "tier": "", "created": "", "body": "", "pool": "G-sp3d"}}
            buf_g = io.StringIO()
            with contextlib.redirect_stdout(buf_g):
                cmd_gate()
            ck("验收② 有在跑产品单 → gate 零 PLAN-DRAIN（NO-ACTION+账本归零）",
               "PLAN-DRAIN" not in buf_g.getvalue()
               and pdg_led.read_text(encoding="utf-8") == "0")
            # #274：排队产品单的 gate 级「在/不在」成对实测。首战 2026-09-01 09:09 误报
            # 复盘：#262-264（产品单）在场却报空转——timeline API 实证三单从未挂 G- 标签
            # （S- 标签之外零 G- 事件），而 board_state 采集 pool 自 #261 即在、忙判定按
            # 契约把无标签单视同工具池。池归属的机器判据唯一落在 G- 标签上，故成对锁定：
            # 挂标签的排队单必须压住空转报警；缺标签的同形态单照报（该轮恰是数据缺陷的
            # 正确显形，非采集缺陷）。
            globals()["board_state"] = lambda: {  # 在：排队产品单挂 G- 标签 → 计在途不报
                "2": {"state": "S-排队", "closed": False, "title": "产品单（排队）", "lca": "",
                      "tier": "", "created": "", "body": "", "pool": "G-trackb"}}
            buf_g = io.StringIO()
            with contextlib.redirect_stdout(buf_g):
                cmd_gate()
            ck("验收② 排队产品单在场（挂 G- 标签）→ gate 零 PLAN-DRAIN（#274：S-排队 计在途）",
               "PLAN-DRAIN" not in buf_g.getvalue()
               and pdg_led.read_text(encoding="utf-8") == "0")
            globals()["board_state"] = lambda: {  # 不在：同形态单缺 G- 标签=首战实况 → 照报
                "2": {"state": "S-排队", "closed": False, "title": "产品单（排队）", "lca": "",
                      "tier": "", "created": "", "body": "", "pool": ""}}
            buf_g = io.StringIO()
            with contextlib.redirect_stdout(buf_g):
                cmd_gate()
            ck("验收② 排队单缺 G- 标签 → PLAN-DRAIN 照报（#274 首战根因锁定：无标签=工具池）",
               "PLAN-DRAIN：产品池空转（已连续 1 轮）" in buf_g.getvalue()
               and pdg_led.read_text(encoding="utf-8") == "1")
        finally:
            (globals()["board_state"], globals()["load_runs"], globals()["HISTORY"],
             globals()["META_LAST"], globals()["HANDOFF_LAST"], globals()["PLAN_DRAIN_FILE"],
             globals()["CHARTER_DIR"], globals()["is_peak"],
             globals()["GATE_PENDING"], globals()["SENTINEL_LAST"], globals()["SENTINEL_RED"],
             globals()["DESK_CONFIG"], globals()["DESK_LEDGER"], globals()["DESK_RED"]) = pdg
            quota_state.quota_gate_actions = pdg_sq
    finally:
        shutil.rmtree(pd_tmp, ignore_errors=True)

    # ---- #267：DECISION-PENDING 决策队列 + ALL-DONE-SLEEP 巡检休眠（三态桩实测） ----
    dp_tmp = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-dp-"))
    dp_led = dp_tmp / "decision.json"
    board_dp = {
        "266": {"state": "S-排队", "closed": False,
                "title": "【待协调人决策】corpus sync 分支合并（攒了 0831-0901 全部产品知识，跨仓动作留协调人）"},
        "270": {"state": "S-排队", "closed": False,
                "title": "【待协调人决策】B-M6 验收判定口径与晋级门"},
        "271": {"state": "S-执行中", "closed": False, "title": "普通工单无前缀"},
        "260": {"state": "S-已合", "closed": True, "title": "【待协调人决策】已裁决旧单"},
    }
    t_dp = 1_800_000_000.0
    try:
        first = decision_pending_check(board_dp, ledger=dp_led, now=t_dp)
        ck("DECISION-PENDING 前缀命中 → 行出（计数=到期单数+标题证据剥前缀+R11 收窄提示）",
           first.startswith("DECISION-PENDING: 2 项待协调人需求/结果决策（#266 corpus sync 分支合并")
           and "#270 B-M6 验收判定口径与晋级门" in first
           and "运营操作" in first and "R11 v1.13" in first
           and "#260" not in first and "#271" not in first)
        ck("DECISION-PENDING 落痕：限频账本写入到期单基准（已关/无前缀不入账）",
           set(json.loads(dp_led.read_text(encoding="utf-8"))) == {"266", "270"})
        ck("DECISION-PENDING 2h 窗内静默（W-F 同机制防刷屏，基准不动）",
           decision_pending_check(board_dp, ledger=dp_led, now=t_dp + 60) == ""
           and set(json.loads(dp_led.read_text(encoding="utf-8"))) == {"266", "270"}
           and decision_pending_check(board_dp, ledger=dp_led, now=t_dp + 60) == "")
        ck("DECISION-PENDING 超窗重报（未解决每 2h 重现）",
           decision_pending_check(board_dp, ledger=dp_led, now=t_dp + 3 * 3600)
           .startswith("DECISION-PENDING: 2 项"))
        (dp_tmp / "broken.json").write_text("{not json", encoding="utf-8")
        ck("DECISION-PENDING 账本损坏 fail-open 重报（宁重复不漏报）",
           decision_pending_check({"266": board_dp["266"]},
                                  ledger=dp_tmp / "broken.json", now=t_dp)
           .startswith("DECISION-PENDING: 1 项"))
        ck("DECISION-PENDING 无前缀/全关板 → 空串零噪音",
           decision_pending_check({"271": board_dp["271"], "260": board_dp["260"]},
                                  ledger=dp_tmp / "none.json", now=t_dp) == "")
        many = decision_pending_check(
            {str(i): {"state": "S-排队", "closed": False,
                      "title": f"【待协调人决策】待裁事项{i}"} for i in range(1, 6)},
            ledger=dp_tmp / "many.json", now=t_dp)
        ck("DECISION-PENDING >4 项证据截断带「等」（计数仍为全数）",
           many.startswith("DECISION-PENDING: 5 项待协调人需求/结果决策")
           and "#5" not in many and "、#4 待裁事项4等）——通知协调人" in many)
        ck("SLEEP 四条全立 → 行出（空板=全清；#289⑥ 文案=schtasks /DISABLE 口径）",
           sleep_check({}, plan_drain_fired=False, decision_pending=False,
                       meta_due=False)
           == "ALL-DONE-SLEEP：计划与工单全清——建议巡检休眠"
              "（恢复=协调人下条消息或 SKILL 激活；停巡检=schtasks /Change /DISABLE "
              "mb-patrol-gate + mb-patrol-sentinel）")
        ck("SLEEP 板上有 open 单 → 不出（全清不成立）",
           sleep_check({"1": {"closed": False}}, plan_drain_fired=False,
                       decision_pending=False, meta_due=False) == "")
        ck("SLEEP 单条件破功即不出（pd 触发/dp 在场/meta due 三反例）",
           sleep_check({}, plan_drain_fired=True, decision_pending=False,
                       meta_due=False) == ""
           and sleep_check({}, plan_drain_fired=False, decision_pending=True,
                           meta_due=False) == ""
           and sleep_check({}, plan_drain_fired=False, decision_pending=False,
                           meta_due=True) == "")
        ck("SPAWN-READY 排队过滤：决策前缀单不广告（等裁决≠可派工，#267 A）",
           queued_spawnable(
               {"301": {"state": "S-排队", "closed": False,
                        "title": "【待协调人决策】待裁事项"},
                "302": {"state": "S-排队", "closed": False, "title": "普通排队单"}},
               {}) == ["302"])

        # ---- #267 验收：桩跑 cmd_gate 三态实测（有待决/全清有章程序/真空，全桩不触网） ----
        dg = (globals()["board_state"], globals()["load_runs"], globals()["HISTORY"],
              globals()["META_LAST"], globals()["HANDOFF_LAST"], globals()["PLAN_DRAIN_FILE"],
              globals()["CHARTER_DIR"], globals()["DP_LEDGER"], globals()["is_peak"],
              globals()["GATE_PENDING"], globals()["SENTINEL_LAST"], globals()["SENTINEL_RED"],
              globals()["DESK_CONFIG"], globals()["DESK_LEDGER"], globals()["DESK_RED"])
        dg_sq = quota_state.quota_gate_actions
        dg_pend = dp_tmp / "charter-pending"
        dg_pend.mkdir()
        (dg_pend / "TRACK-T.md").write_text(
            "| ID | 内容 | 关卡 | 状态 |\n|---|---|---|:--:|\n"
            "| T-M0 | 待办里程碑 | 评审 | 待办 |\n", encoding="utf-8")
        dg_done = dp_tmp / "charter-done"
        dg_done.mkdir()
        (dg_done / "TRACK-D.md").write_text(
            "| ID | 内容 | 关卡 | 状态 |\n|---|---|---|:--:|\n"
            "| D-M0 | 全部完成 | 评审 | 完成（#1） |\n", encoding="utf-8")
        dg_meta = dp_tmp / "g-meta.txt"
        dg_meta.write_text(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                                       "events": 10 ** 6}, ensure_ascii=False),
                           encoding="utf-8")
        dg_hand = dp_tmp / "g-hand.txt"
        dg_hand.write_text(time.strftime("%Y-%m-%d"), encoding="utf-8")

        def run_gate() -> list[str]:
            buf_d = io.StringIO()
            with contextlib.redirect_stdout(buf_d):
                cmd_gate()
            return buf_d.getvalue().splitlines()

        try:
            globals()["load_runs"] = lambda: {}
            globals()["HISTORY"] = dp_tmp / "g-h.jsonl"
            globals()["META_LAST"] = dg_meta
            globals()["HANDOFF_LAST"] = dg_hand
            globals()["is_peak"] = lambda: False
            quota_state.quota_gate_actions = lambda *a, **k: ([], [])
            for _g in ("GATE_PENDING", "SENTINEL_LAST", "SENTINEL_RED",
                       "DESK_CONFIG", "DESK_LEDGER", "DESK_RED"):  # #289 沙箱（零触网）
                globals()[_g] = dp_tmp / f"absent-{_g}"
            # 态① 有待决：决策单在场 → DECISION-PENDING 置顶、无 SLEEP、不进 SPAWN-READY
            globals()["board_state"] = lambda: {
                "266": {"state": "S-排队", "closed": False,
                        "title": "【待协调人决策】corpus sync 分支合并——跨仓动作留协调人",
                        "lca": "", "tier": "T0", "created": "", "body": "", "pool": "G-gov"}}
            globals()["CHARTER_DIR"] = dg_done  # 章程无待办——隔离 PLAN-DRAIN 干扰
            globals()["PLAN_DRAIN_FILE"] = dp_tmp / "g-drain1.txt"
            globals()["DP_LEDGER"] = dp_tmp / "g-dp1.json"
            out1 = run_gate()
            ck("验收态① 有待决桩跑 gate：DECISION-PENDING 置顶首动作（1 项+需求/结果口径）",
               out1[0] == "ACTIONS(1):"
               and out1[2].startswith(" - DECISION-PENDING: 1 项待协调人需求/结果决策"
                                      "（#266 corpus sync 分支合并"))  # [1]=#446 [MODE] 横幅
            ck("验收态① 有待决 → 无 ALL-DONE-SLEEP（看板未清）+决策单不进 SPAWN-READY",
               not any("ALL-DONE-SLEEP" in ln for ln in out1)
               and not any("SPAWN-READY" in ln for ln in out1))
            # 态② 全清有章程序：空板+章程待办 → PLAN-DRAIN 照报、无 SLEEP（工单卡三态之二）
            globals()["board_state"] = lambda: {}
            globals()["CHARTER_DIR"] = dg_pend
            globals()["PLAN_DRAIN_FILE"] = dp_tmp / "g-drain2.txt"
            globals()["DP_LEDGER"] = dp_tmp / "g-dp2.json"
            out2 = run_gate()
            ck("验收态② 全清+章程待办 → PLAN-DRAIN 照报、无 SLEEP（计划未清不许休眠）",
               any(ln.startswith(" - PLAN-DRAIN：产品池空转") for ln in out2)
               and not any("ALL-DONE-SLEEP" in ln for ln in out2))
            # 态③ 真空：全清+章程无待办+无决策+无 META → ALL-DONE-SLEEP（工单卡三态之三）
            globals()["CHARTER_DIR"] = dg_done
            globals()["PLAN_DRAIN_FILE"] = dp_tmp / "g-drain3.txt"
            globals()["DP_LEDGER"] = dp_tmp / "g-dp3.json"
            out3 = run_gate()
            ck("验收态③ 真空桩跑 gate：ALL-DONE-SLEEP 出（PLAN-DRAIN/DECISION 静默）",
               out3[0] == "ACTIONS(1):"
               and out3[2].startswith(" - ALL-DONE-SLEEP：计划与工单全清——建议巡检休眠"))  # [1]=#446 [MODE] 横幅
            ck("验收态③ 真空轮零落痕：空转/决策两账本均零写入（全新账本不落 0=零噪音口径）",
               not (dp_tmp / "g-drain3.txt").exists()
               and not (dp_tmp / "g-dp3.json").exists())
        finally:
            (globals()["board_state"], globals()["load_runs"], globals()["HISTORY"],
             globals()["META_LAST"], globals()["HANDOFF_LAST"], globals()["PLAN_DRAIN_FILE"],
             globals()["CHARTER_DIR"], globals()["DP_LEDGER"], globals()["is_peak"],
             globals()["GATE_PENDING"], globals()["SENTINEL_LAST"], globals()["SENTINEL_RED"],
             globals()["DESK_CONFIG"], globals()["DESK_LEDGER"], globals()["DESK_RED"]) = dg
            quota_state.quota_gate_actions = dg_sq
    finally:
        shutil.rmtree(dp_tmp, ignore_errors=True)
    # ---- #269：PLAN-STALE 计划快照停更检测（里程碑合并识别/新鲜→静默/停更→行出/
    #      边界 2h/宁漏报不误报族/桩跑 cmd_gate 实测） ----
    ps_tmp = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-ps-"))
    try:
        iso = lambda ep: time.strftime("%Y-%m-%dT%H:%M:%S+08:00", time.localtime(ep))  # noqa: E731
        ep_merge = time.mktime(time.strptime("2026-09-01 12:00:00", "%Y-%m-%d %H:%M:%S"))
        ep_now = time.mktime(time.strptime("2026-09-01 20:00:00", "%Y-%m-%d %H:%M:%S"))
        ms_board = {"242": {"state": "S-已合", "closed": True,
                            "title": "E3D 设计库原生写入通道首次实证（B-M6）",
                            "closed_at": iso(ep_merge)}}
        ck("里程碑单判据：标题 B-M6/小数 B-M2.5/正文头部 A-M4 命中，无号散文不命中",
           milestone_id_of("t242 写入 PoC（B-M6）") == "B-M6"
           and milestone_id_of("t228 评审单 B-M2.5") == "B-M2.5"
           and milestone_id_of("", "前置里程碑 A-M4 拆两段先行") == "A-M4"
           and milestone_id_of("工具单：通用导出器改造") == "")
        ck("里程碑单判据：EMS-M1 尾巴字母不误命中（lookbehind 守卫）",
           milestone_id_of("EMS-M1 组件清单") == "")
        (ps_tmp / "plan.json").write_text(
            json.dumps({"updated": "2026-09-01 05:00"}, ensure_ascii=False),
            encoding="utf-8")
        ck("PLAN-STALE 停更→行出（固定句式：停更 Xh+合并单号+里程碑号+@t）",
           plan_stale_check(ms_board, plan_file=ps_tmp / "plan.json", now=ep_now)
           == "PLAN-STALE：计划快照停更 15.0h（最近里程碑合并 #242 B-M6 @09-01 12:00）"
              "——调度席刷 plan_status")
        (ps_tmp / "fresh.json").write_text(
            json.dumps({"updated": "2026-09-01 13:00"}, ensure_ascii=False),
            encoding="utf-8")
        ck("PLAN-STALE 新鲜（合并在快照后刷新过）→ 静默",
           plan_stale_check(ms_board, plan_file=ps_tmp / "fresh.json", now=ep_now) == "")
        (ps_tmp / "edge.json").write_text(
            json.dumps({"updated": "2026-09-01 10:00"}, ensure_ascii=False),
            encoding="utf-8")
        (ps_tmp / "edge2.json").write_text(
            json.dumps({"updated": "2026-09-01 09:59"}, ensure_ascii=False),
            encoding="utf-8")
        ck("PLAN-STALE 边界：落后恰 2h 静默（>2h 才报）",
           plan_stale_check(ms_board, plan_file=ps_tmp / "edge.json", now=ep_now) == ""
           and "停更 10.0h" in plan_stale_check(ms_board, plan_file=ps_tmp / "edge2.json",
                                                now=ep_now))
        (ps_tmp / "bad.json").write_text("not json{", encoding="utf-8")
        (ps_tmp / "badupd.json").write_text(
            json.dumps({"updated": "2026/09/01 05:00"}, ensure_ascii=False),
            encoding="utf-8")
        ck("PLAN-STALE 宁漏报不误报：快照缺失/损坏/updated 不可解析 → 全部静默",
           plan_stale_check(ms_board, plan_file=ps_tmp / "nope.json", now=ep_now) == ""
           and plan_stale_check(ms_board, plan_file=ps_tmp / "bad.json", now=ep_now) == ""
           and plan_stale_check(ms_board, plan_file=ps_tmp / "badupd.json", now=ep_now) == "")
        ck("PLAN-STALE 里程碑级三条件齐：非里程碑已合/未关已合/废单里带号 → 都不算合并",
           plan_stale_check(
               {"250": {"state": "S-已合", "closed": True,
                        "title": "索引漂移修复（非里程碑单）", "closed_at": iso(ep_merge)},
                "251": {"state": "S-已合", "closed": False,
                        "title": "B-M5 假想单未关", "closed_at": iso(ep_merge)},
                "252": {"state": "S-废单", "closed": True,
                        "title": "B-M9 废单带号", "closed_at": iso(ep_merge)}},
               plan_file=ps_tmp / "plan.json", now=ep_now) == "")
        ck("PLAN-STALE 多个里程碑合并取最近（含正文章节号的旧单不遮新单）",
           plan_stale_check(
               {"117": {"state": "S-已合", "closed": True, "title": "写入工具 B-M3 落卷",
                        "closed_at": iso(ep_merge - 86400)},
                "242": {"state": "S-已合", "closed": True,
                        "title": "写入 PoC（B-M6）", "closed_at": iso(ep_merge)},
                "243": {"state": "S-已合", "closed": True, "title": "元复盘（非里程碑）",
                        "closed_at": iso(ep_merge - 3600)}},
               plan_file=ps_tmp / "plan.json", now=ep_now)
           .startswith("PLAN-STALE：计划快照停更 15.0h（最近里程碑合并 #242 B-M6 @09-01 12:00）"))

        # ---- #269 验收②：桩跑 cmd_gate——停更板行出/新鲜板静默（全桩注入不触网） ----
        psg = (globals()["board_state"], globals()["load_runs"], globals()["HISTORY"],
               globals()["META_LAST"], globals()["HANDOFF_LAST"], globals()["PLAN_DRAIN_FILE"],
               globals()["CHARTER_DIR"], globals()["PLAN_STATUS"], globals()["is_peak"],
               globals()["GATE_PENDING"], globals()["SENTINEL_LAST"], globals()["SENTINEL_RED"],
               globals()["DESK_CONFIG"], globals()["DESK_LEDGER"], globals()["DESK_RED"])
        psg_sq = quota_state.quota_gate_actions
        psg_meta = ps_tmp / "gate-meta.txt"
        psg_meta.write_text(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                                        "events": 10 ** 6}, ensure_ascii=False),
                            encoding="utf-8")
        psg_hand = ps_tmp / "gate-hand.txt"
        psg_hand.write_text(time.strftime("%Y-%m-%d"), encoding="utf-8")
        psg_stale = ps_tmp / "gate-stale.json"
        psg_stale.write_text(json.dumps(
            {"updated": time.strftime("%Y-%m-%d %H:%M", time.localtime(t0 - 10 * 3600))},
            ensure_ascii=False), encoding="utf-8")
        psg_fresh = ps_tmp / "gate-fresh.json"
        psg_fresh.write_text(json.dumps(
            {"updated": time.strftime("%Y-%m-%d %H:%M")}, ensure_ascii=False),
            encoding="utf-8")
        try:
            globals()["board_state"] = lambda: {  # 最近里程碑合并 5h 前（快照落后 5h>2h）；
                # 另挂一张 open 工具单压住 #267 ALL-DONE-SLEEP（板全清会触发休眠行干扰断言）
                "942": {"state": "S-已合", "closed": True, "title": "桩里程碑单（B-M4）",
                        "lca": "", "tier": "", "created": "",
                        "body": "", "pool": "",
                        "closed_at": iso(t0 - 5 * 3600)},
                "999": {"state": "S-阻塞", "closed": False, "title": "桩工具单（压 SLEEP）",
                        "lca": "", "tier": "", "created": "",
                        "body": "", "pool": "", "closed_at": ""}}
            globals()["load_runs"] = lambda: {}
            globals()["HISTORY"] = ps_tmp / "gate-h.jsonl"
            globals()["META_LAST"] = psg_meta
            globals()["HANDOFF_LAST"] = psg_hand
            globals()["PLAN_DRAIN_FILE"] = ps_tmp / "gate-drain.txt"
            globals()["CHARTER_DIR"] = ps_tmp / "gate-charter-empty"  # 无章程→PLAN-DRAIN 静默
            globals()["PLAN_STATUS"] = psg_stale
            globals()["is_peak"] = lambda: False
            for _g in ("GATE_PENDING", "SENTINEL_LAST", "SENTINEL_RED",
                       "DESK_CONFIG", "DESK_LEDGER", "DESK_RED"):  # #289 沙箱（零触网）
                globals()[_g] = ps_tmp / f"absent-{_g}"
            quota_state.quota_gate_actions = lambda *a, **k: ([], [])
            buf_p = io.StringIO()
            with contextlib.redirect_stdout(buf_p):
                cmd_gate()
            gate_out = buf_p.getvalue()
            ck("验收② 桩跑 gate：停更板 → PLAN-STALE 行出（ACTIONS 首行分流+普通动作行）",
               gate_out.startswith("ACTIONS(1):")
               and "PLAN-STALE：计划快照停更 " in gate_out
               and "最近里程碑合并 #942 B-M4 @" in gate_out
               and "——调度席刷 plan_status" in gate_out
               and "PLAN-DRAIN" not in gate_out)
            globals()["PLAN_STATUS"] = psg_fresh
            buf_p = io.StringIO()
            with contextlib.redirect_stdout(buf_p):
                cmd_gate()
            ck("验收② 桩跑 gate：新鲜快照板 → PLAN-STALE 静默（NO-ACTION）",
               buf_p.getvalue().startswith("NO-ACTION")
               and "PLAN-STALE" not in buf_p.getvalue())
        finally:
            (globals()["board_state"], globals()["load_runs"], globals()["HISTORY"],
             globals()["META_LAST"], globals()["HANDOFF_LAST"], globals()["PLAN_DRAIN_FILE"],
             globals()["CHARTER_DIR"], globals()["PLAN_STATUS"], globals()["is_peak"],
             globals()["GATE_PENDING"], globals()["SENTINEL_LAST"], globals()["SENTINEL_RED"],
             globals()["DESK_CONFIG"], globals()["DESK_LEDGER"], globals()["DESK_RED"]) = psg
            quota_state.quota_gate_actions = psg_sq
    finally:
        shutil.rmtree(ps_tmp, ignore_errors=True)

    # ---- #323：PLAN-DRIFT 计划漂移检测（频控 deferred/检查 A 收窄口径/检查 B 双门/
    #      宁漏报族/桩跑 cmd_gate 三态尾注对账；board+plan 双 fixture 桩注入零触网） ----
    pd_tmp = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-pd-"))
    try:
        t0pd = time.mktime(time.strptime("2026-09-02 10:00:00", "%Y-%m-%d %H:%M:%S"))
        pd_board = {"117": {"state": "S-已合", "closed": True},    # B-M3 佐证
                    "280": {"state": "S-已合", "closed": True},    # B-M4 前半
                    "311": {"state": "S-已合", "closed": True},    # B-M4 后半
                    "317": {"state": "S-执行中", "closed": False},  # B-M4 顺延在跑
                    "262": {"state": "S-已合", "closed": True},    # SAVEWORK 定性
                    "319": {"state": "S-执行中", "closed": False},  # SAVEWORK 修复在跑
                    "241": {"state": "S-已合", "closed": True},    # B-M6 登记单
                    "320": {"state": "S-排队", "closed": False},   # B-M6 执行卡
                    "888": {"state": "S-执行中", "closed": False},  # 桩：done 引全 open
                    "889": {"state": "S-阻塞", "closed": False},   # 桩：running 引阻
                    "890": {"state": "S-废单", "closed": True}}    # 桩：pending 引废
        (pd_tmp / "TRACK-T323-TEST.md").write_text(
            "|ID|内容|关卡|状态|\n|---|---|---|---|\n"
            "| B-M4 | 双向保真验收 | 审计 | 待办 |\n"
            "| B-M3 | RVM 写出器 | 门禁 | 已合（#117） |\n"
            "| B-P0b | 现场样本征集 | 补充 | 待办 |\n"
            "\n|里程碑|定位|状态|\n|---|---|---|\n| B-M9 | 远景行 | 待办 |\n"
            "\n|ID|依赖物|说明|状态|\n|---|---|---|---|\n| D0b | 某依赖 | 前置 | 待办 |\n",
            encoding="utf-8")
        pd_seq = [0]

        def pd_write(items: list[dict]) -> Path:
            pd_seq[0] += 1
            p = pd_tmp / f"plan{pd_seq[0]}.json"
            p.write_text(json.dumps({"updated": "2026-09-02 08:00",
                                     "phases": [{"name": "桩", "items": items}]},
                                    ensure_ascii=False), encoding="utf-8")
            return p

        pd_led = pd_tmp / "last.txt"

        def pd_run(items: list[dict]) -> tuple[list[str], str]:
            pd_led.write_text(str(t0pd - 3600), encoding="utf-8")  # 置于频控外
            return plan_drift_check(pd_board, plan_file=pd_write(items),
                                    charter_dir=pd_tmp, now=t0pd, ledger=pd_led)

        ln, nt = pd_run([])
        ck("PLAN-DRIFT 频控外放行：账本 61min 前 → 照跑+账本落痕刷新（跑痕可对账）",
           ln == [] and nt.startswith("drift-check ok")
           and abs(float(pd_led.read_text(encoding="utf-8")) - t0pd) < 5)
        pd_led.write_text(str(t0pd - 30 * 60), encoding="utf-8")
        ln, nt = plan_drift_check(pd_board, plan_file=pd_write(
            [{"id": "坏桩", "status": "done", "issue": "#888"}]),
            charter_dir=pd_tmp, now=t0pd, ledger=pd_led)
        ck("锚点④ 频控命中：距上次 30min<60 整体跳过（漂移桩在场也不查）+尾注 "
           "drift-check deferred 不静默吞",
           ln == [] and nt.startswith("drift-check deferred") and "30min" in nt)
        pd_led.write_text("garbage", encoding="utf-8")
        ln, nt = pd_run([])
        ck("PLAN-DRIFT 账本损坏 fail-open：照跑不抛栈（先例 _read_drain_count）",
           ln == [] and nt.startswith("drift-check ok"))
        ln, nt = pd_run([{"id": "B-M3 RVM 写出器", "status": "done", "issue": "#117"}])
        ck("锚点① 检查 A done+引用全 closed → 零漂移静默（尾注 ok 跑痕在）",
           ln == [] and nt.startswith("drift-check ok"))
        ln, nt = pd_run([{"id": "坏桩", "status": "done", "issue": "#888"}])
        ck("锚点② 检查 A done+引用单全 open → 报漂移（固定句式+处置指针）",
           ln == ["PLAN-DRIFT：快照「坏桩」标 done 但引用单全 open（#888）"
                  "——调度席直修 plan_status"])
        ln, nt = pd_run([{"id": "混合桩", "status": "done",
                          "issue": "#280 前半+#311 后半已合；复写顺延 #317 在跑"}])
        ck("检查 A 收窄主锚 done+混合（已合佐证+open 注记）→ 静默（#322 curated 形态，"
           "字面口径在此六处误报）", ln == [] and nt.startswith("drift-check ok"))
        ln, nt = pd_run([{"id": "SAVEWORK 持久化解锁", "status": "running",
                          "issue": "#262=定性收口≠解锁；修复② #319 在跑"}])
        ck("检查 A running+已合历史引用+活跃引用 → 静默（SAVEWORK curated 形态）", ln == [])
        ln, nt = pd_run([{"id": "阻桩", "status": "running", "issue": "#889"}])
        ck("检查 A running+引用单现处 S-阻塞 → 报漂移（与「在跑」机械矛盾）",
           len(ln) == 1 and ln[0].startswith(
               "PLAN-DRIFT：快照「阻桩」标 running 但引用单已阻/废（#889 S-阻塞）"))
        ln, nt = pd_run([{"id": "B-M6 全量互重建验收", "status": "pending",
                          "issue": "#241 登记+#320 执行卡已立"}])
        ck("检查 A pending+已合登记引用+排队引用 → 静默（B-M6 curated 形态）", ln == [])
        ln, nt = pd_run([{"id": "废桩", "status": "pending", "issue": "#890"}])
        ck("检查 A pending+引用单现处 S-废单 → 报漂移",
           len(ln) == 1 and ln[0].startswith(
               "PLAN-DRIFT：快照「废桩」标 pending 但引用单已废"))
        ln, nt = pd_run([{"id": "PR 引用条目", "status": "done", "issue": "评审 PASS PR #40"}])
        ck("检查 A 非板引用（PR/已删）不裁决不猜 → 静默；无引用条目整条跳过 → 静默",
           ln == [] and pd_run([{"id": "手写条目", "status": "done",
                                 "issue": "无单号"}])[0] == [])
        ln, nt = pd_run([{"id": "B-M4 双向保真≥95%", "status": "done", "issue": ""}])
        ck("锚点③ 检查 B 章程「待办」行 vs 快照同 id done → 报漂移（文件名+里程碑号"
           "+T0 刷新单指针）",
           ln == ["PLAN-DRIFT：章程 TRACK-T323-TEST.md B-M4 行「待办」但快照"
                  "「B-M4 双向保真≥95%」已 done——调度席开 T0 章程刷新单（先例 #322）"])
        ln, nt = pd_run([{"id": "A-M4 读出器 PoC", "status": "running", "issue": ""}])
        ck("检查 B 章程待办 vs 快照 running → 静默（判据只锚 done；A-M4 实况形态）",
           ln == [])
        ck("检查 B 行首 token 门+表头签名门：B-P0b/D0b 待办行、远景表 B-M9 待办行"
           "三反例对 done 快照全不误报（锚点⑤；已达成 vs done=一致零输出同证）",
           pd_run([{"id": "B-P0b 样本", "status": "done", "issue": ""},
                   {"id": "D0b 依赖", "status": "done", "issue": ""},
                   {"id": "B-M9 远景", "status": "done", "issue": ""}])[0] == [])
        pd_led.write_text(str(t0pd - 3600), encoding="utf-8")
        ln, nt = plan_drift_check(pd_board, plan_file=pd_tmp / "absent.json",
                                  charter_dir=pd_tmp, now=t0pd, ledger=pd_led)
        ck("宁漏报族：快照缺失 → 检查 A 静默+尾注跑痕仍在",
           ln == [] and nt.startswith("drift-check ok"))
        (pd_tmp / "bad.json").write_text("not json{", encoding="utf-8")
        pd_led.write_text(str(t0pd - 3600), encoding="utf-8")
        ln, nt = plan_drift_check(pd_board, plan_file=pd_tmp / "bad.json",
                                  charter_dir=pd_tmp, now=t0pd, ledger=pd_led)
        ck("宁漏报族：快照损坏 → 检查 A 静默（宁漏报不误报）",
           ln == [] and nt.startswith("drift-check ok"))
        pd_led.write_text(str(t0pd - 3600), encoding="utf-8")
        ln, nt = plan_drift_check(pd_board, plan_file=pd_write([]),
                                  charter_dir=pd_tmp / "absent-dir",
                                  now=t0pd, ledger=pd_led)
        ck("宁漏报族：章程目录缺失 → 检查 B 静默（检查 A 照跑，尾注章程待办 0 行）",
           ln == [] and "章程待办 0 行" in nt)

        # ---- #323 验收②：桩跑 cmd_gate 三态（deferred 尾注/零漂移 ok 尾注/漂移行出）
        #      ——全桩注入零触网，板挂 open 工具单压 ALL-DONE-SLEEP ----
        gd = (globals()["board_state"], globals()["load_runs"], globals()["HISTORY"],
              globals()["META_LAST"], globals()["HANDOFF_LAST"], globals()["PLAN_DRAIN_FILE"],
              globals()["CHARTER_DIR"], globals()["PLAN_STATUS"], globals()["PLAN_DRIFT_LAST"],
              globals()["is_peak"], globals()["GATE_PENDING"], globals()["SENTINEL_LAST"],
              globals()["SENTINEL_RED"], globals()["DESK_CONFIG"], globals()["DESK_LEDGER"],
              globals()["DESK_RED"])
        gd_sq = quota_state.quota_gate_actions
        try:
            def gitem(state: str, closed: bool, title: str, closed_at: str = "") -> dict:
                return {"state": state, "closed": closed, "title": title, "lca": "",
                        "tier": "", "created": "", "body": "", "pool": "",
                        "closed_at": closed_at}

            gd_board = {"942": gitem("S-已合", True, "桩已合单（B-M3）",
                                     time.strftime("%Y-%m-%dT%H:%M:%S+08:00",
                                                   time.localtime(t0pd - 3600))),
                        "999": gitem("S-阻塞", False, "桩工具单（压 SLEEP）")}
            gd_ok = pd_tmp / "gd-ok.json"    # 引用全 closed → 零漂移
            gd_hit = pd_tmp / "gd-hit.json"  # done+open → 漂移
            for p, iid, ref in ((gd_ok, "B-M3 RVM 写出器", "942"),
                                (gd_hit, "坏桩", "999")):
                p.write_text(json.dumps(
                    {"updated": time.strftime("%Y-%m-%d %H:%M", time.localtime(t0pd)),
                     "phases": [{"name": "桩", "items": [
                         {"id": iid, "status": "done", "issue": f"#{ref}"}]}]},
                    ensure_ascii=False), encoding="utf-8")
            gd_meta = pd_tmp / "gd-meta.txt"
            gd_meta.write_text(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                                           "events": 10 ** 6}, ensure_ascii=False),
                                encoding="utf-8")
            gd_hand = pd_tmp / "gd-hand.txt"
            gd_hand.write_text(time.strftime("%Y-%m-%d"), encoding="utf-8")
            (pd_tmp / "gd-charter-empty").mkdir()
            globals()["board_state"] = lambda: gd_board
            globals()["load_runs"] = lambda: {}
            globals()["HISTORY"] = pd_tmp / "gd-h.jsonl"
            globals()["META_LAST"] = gd_meta
            globals()["HANDOFF_LAST"] = gd_hand
            globals()["PLAN_DRAIN_FILE"] = pd_tmp / "gd-drain.txt"
            globals()["CHARTER_DIR"] = pd_tmp / "gd-charter-empty"  # PLAN-DRAIN/B 检查静默
            globals()["PLAN_DRIFT_LAST"] = pd_tmp / "gd-last.txt"
            globals()["is_peak"] = lambda: False
            for _g in ("GATE_PENDING", "SENTINEL_LAST", "SENTINEL_RED",
                       "DESK_CONFIG", "DESK_LEDGER", "DESK_RED"):
                globals()[_g] = pd_tmp / f"absent-{_g}"
            quota_state.quota_gate_actions = lambda *a, **k: ([], [])
            globals()["PLAN_DRIFT_LAST"].write_text(str(time.time()), encoding="utf-8")
            globals()["PLAN_STATUS"] = gd_hit  # 漂移桩在场，频控内也不许查
            buf_g = io.StringIO()
            with contextlib.redirect_stdout(buf_g):
                cmd_gate()
            gout = buf_g.getvalue()
            ck("验收② gate 态① 频控内：NO-ACTION 首行+尾注 drift-check deferred+末行"
               "版本行（漂移桩在场也不查，心跳可对账）",
               gout.startswith("NO-ACTION") and "drift-check deferred" in gout
               and "PLAN-DRIFT" not in gout and gout.rstrip().endswith(version_line()))
            globals()["PLAN_DRIFT_LAST"].write_text(str(time.time() - 3600),
                                                    encoding="utf-8")
            globals()["PLAN_STATUS"] = gd_ok
            buf_g = io.StringIO()
            with contextlib.redirect_stdout(buf_g):
                cmd_gate()
            gout = buf_g.getvalue()
            ck("验收② gate 态② 零漂移：NO-ACTION 首行+尾注 drift-check ok"
               "（零漂移=零动作行，PLAN-STALE 静默惯例不破+跑痕尾注在）",
               gout.startswith("NO-ACTION") and "drift-check ok" in gout
               and "PLAN-DRIFT" not in gout)
            globals()["PLAN_DRIFT_LAST"].write_text(str(time.time() - 3600),
                                                    encoding="utf-8")
            globals()["PLAN_STATUS"] = gd_hit
            buf_g = io.StringIO()
            with contextlib.redirect_stdout(buf_g):
                cmd_gate()
            gout = buf_g.getvalue()
            ck("验收② gate 态③ 漂移桩：ACTIONS 首行分流+PLAN-DRIFT 行出+尾注 hit",
               gout.startswith("ACTIONS(1):")
               and "PLAN-DRIFT：快照「坏桩」标 done 但引用单全 open（#999）" in gout
               and "drift-check hit" in gout)
        finally:
            (globals()["board_state"], globals()["load_runs"], globals()["HISTORY"],
             globals()["META_LAST"], globals()["HANDOFF_LAST"], globals()["PLAN_DRAIN_FILE"],
             globals()["CHARTER_DIR"], globals()["PLAN_STATUS"], globals()["PLAN_DRIFT_LAST"],
             globals()["is_peak"], globals()["GATE_PENDING"], globals()["SENTINEL_LAST"],
             globals()["SENTINEL_RED"], globals()["DESK_CONFIG"], globals()["DESK_LEDGER"],
             globals()["DESK_RED"]) = gd
            quota_state.quota_gate_actions = gd_sq
    finally:
        shutil.rmtree(pd_tmp, ignore_errors=True)

    # ---- #289：巡检硬化批——①互斥锁/②网络兜底/③巡检台（短键去重+2h 限频+🔴 升级
    #      放行+SLEEP 免贴+降级红文件）/④心跳内容判活+哨兵/⑤heartbeat 截断/桩跑 gate 贴台 ----
    hb_tmp = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-hb-"))
    try:
        g289 = (globals()["PATROL_LOCK"], globals()["GATE_PENDING"],
                globals()["SENTINEL_LAST"], globals()["SENTINEL_RED"],
                globals()["GATE_HEARTBEAT_LOG"], globals()["DESK_CONFIG"],
                globals()["DESK_LEDGER"], globals()["DESK_RED"], globals()["api"])
        # ---- ① 互斥锁：非阻塞独占+同进程新 fd 冲突+释放可重取（msvcrt 区域锁实测语义） ----
        globals()["PATROL_LOCK"] = hb_tmp / "patrol.lock"
        fd1 = patrol_lock_acquire()
        ck("#289① 锁：首取成功（fd 落地）", fd1 is not None)
        ck("#289① 锁：持锁期间二次获取被拒（同进程新 fd 区域锁冲突，双轨并发后到者跳过）",
           patrol_lock_acquire() is None)
        patrol_lock_release(fd1)
        fd2 = patrol_lock_acquire()
        ck("#289① 锁：释放后可重取（无死锁残留；OS 进程退出自动释放同语义）",
           fd2 is not None)
        patrol_lock_release(fd2)

        # ---- ③ 巡检台短键（QUOTA-PROBE 短键先例；同型行复读不重贴的键基础） ----
        ck("#289③ desk_key：已知行型提类型+单号/池（PLAN-DRAIN/POOL-UNSTABLE/DEAD-CHECK/"
           "REVIEW-MANDATORY/PRECHECK/HOLD）",
           desk_key("PLAN-DRAIN：产品池空转（已连续 15 轮）——x") == "PLAN-DRAIN"
           and desk_key("🟠 POOL-UNSTABLE: opencodego（GLM） 端点异常（probe http_404）——x")
           == "POOL-UNSTABLE opencodego"
           and desk_key("DEAD-CHECK #258（已交付待审，已等 0.7h——`api.py comments 258 2` 审查）")
           == "DEAD-CHECK 258"
           and desk_key("REVIEW-MANDATORY #207——证据包审查未跑，禁止 accept") == "REVIEW-MANDATORY 207"
           and desk_key("PRECHECK #287（机械项全绿，评论已贴）") == "PRECHECK 287"
           and desk_key("HOLD #239（S-阻塞）——主动解阻塞") == "HOLD 239")
        ck("#289③ desk_key：QUOTA-DEPLETED 池键/ZOMBIE/未知行型 fallback/空行",
           desk_key("QUOTA-DEPLETED: bigmodel（429）") == "QUOTA-DEPLETED bigmodel"
           and desk_key("ZOMBIE? #211 pid=123") == "ZOMBIE 211"
           and desk_key("SESSIONID 回填 3 条（返工记忆链修复）") == "SESSIONID"
           and desk_key("   ") == "")

        # ---- ③ desk_post 全形态（api_fn 全桩离线：POST/PATCH 捕获，closed/异常降级） ----
        cfg = hb_tmp / "desk.json"
        cfg.write_text('{"issue": 291}', encoding="utf-8")
        led = hb_tmp / "desk-ledger.json"
        red = hb_tmp / "desk-red.txt"
        calls: list[tuple] = []

        def fake_api(method, path, payload=None, timeout=15):  # noqa: ANN001, ARG001
            calls.append((method, path, payload))
            if method == "GET" and path.endswith("/issues/291"):
                return {"state": fake_api.state}
            if method == "GET" and "/comments?" in path:
                return fake_api.comments
            if method == "POST" and "/comments" in path:
                fake_api.comments.append({"id": 8001, "body": (payload or {}).get("body", "")})
                return {"id": 8001}
            if method == "PATCH":
                for c in fake_api.comments:
                    if str(c["id"]) == path.rsplit("/", 1)[-1]:
                        c["body"] = (payload or {}).get("body", "")
                return {}
            return {}

        fake_api.state = "open"
        fake_api.comments = []
        t_dk = time.mktime(time.strptime("2026-09-01 10:00:00", "%Y-%m-%d %H:%M:%S"))
        rows1 = ["PLAN-DRAIN：产品池空转（已连续 1 轮）——按总计划开单",
                 "DEAD-CHECK #258（已交付待审，已等 0.7h——审查）",
                 "ALL-DONE-SLEEP：计划与工单全清——建议巡检休眠（不该进台）"]
        out = desk_post(rows1, api_fn=fake_api, now=t_dk, config_file=cfg,
                        ledger_file=led, red_file=red)
        ck("#289③ 首贴：POST 命中+日更锚评论+SLEEP 免贴+行带 HH:MM 前缀+成功静默",
           out == "" and len(fake_api.comments) == 1
           and fake_api.comments[0]["body"].startswith("<!-- patrol-desk 2026-09-01 -->")
           and "ALL-DONE-SLEEP" not in fake_api.comments[0]["body"]
           and "- 10:00 PLAN-DRAIN：" in fake_api.comments[0]["body"]
           and "DEAD-CHECK #258" in fake_api.comments[0]["body"]
           and set(json.loads(led.read_text(encoding="utf-8"))) == {"PLAN-DRAIN", "DEAD-CHECK 258"})
        out = desk_post(rows1, api_fn=fake_api, now=t_dk + 600, config_file=cfg,
                        ledger_file=led, red_file=red)
        ck("#289③ 窗内同型行去重（2h 限频：键同即静默，去重路径零 API 调用）",
           out == "" and len(fake_api.comments) == 1 and len(calls) == 3)
        out = desk_post(["PLAN-DRAIN：产品池空转（已连续 8 轮）——升级文案"],
                        api_fn=fake_api, now=t_dk + 1200, config_file=cfg,
                        ledger_file=led, red_file=red)
        ck("#289③ 未升级未超窗的换文案行仍被去重（键不变就不重贴）",
           out == "" and len(fake_api.comments) == 1)
        red_line = "🔴 PLAN-DRAIN：产品池空转（已连续 3 轮）——红色置顶升级"
        out = desk_post([red_line], api_fn=fake_api, now=t_dk + 1800, config_file=cfg,
                        ledger_file=led, red_file=red)
        ck("#289③ 🔴 数值升级强制放行（窗内也贴；原地 PATCH 追加防膨胀）",
           out == "" and len(fake_api.comments) == 1
           and fake_api.comments[0]["body"].count("PLAN-DRAIN") == 2
           and "- 10:30 🔴 PLAN-DRAIN" in fake_api.comments[0]["body"]
           and any(m == "PATCH" for m, _, _ in calls))
        out = desk_post(rows1, api_fn=fake_api, now=t_dk + DESK_REANNOUNCE_H * 3600 + 60,
                        config_file=cfg, ledger_file=led, red_file=red)
        ck("#289③ 键级独立窗：DEAD-CHECK 超 2h 重报；PLAN-DRAIN 因 10:30 升级刷新基准仍在窗内",
           out == "" and "- 12:01 DEAD-CHECK #258" in fake_api.comments[0]["body"]
           and "- 12:01 PLAN-DRAIN" not in fake_api.comments[0]["body"])
        fake_api.state = "closed"
        out = desk_post(["DEAD-CHECK #999（进程死/未交——查评论）"], api_fn=fake_api,
                        now=t_dk, config_file=cfg, ledger_file=hb_tmp / "led2.json",
                        red_file=red)
        ck("#289③ 巡检台非 open → 降级本地红文件（行落痕+返回提示行，零 POST）",
           out.startswith("DESK-POST 降级") and "非 open" in out
           and red.exists() and "#999" in red.read_text(encoding="utf-8"))
        fake_api.state = "open"

        def dead_api(method, path, payload=None, timeout=15):  # noqa: ANN001, ARG001
            raise RuntimeError("连接被拒")

        out = desk_post(["PLAN-STALE：计划快照停更 3.0h"], api_fn=dead_api, now=t_dk,
                        config_file=cfg, ledger_file=hb_tmp / "led3.json", red_file=red)
        ck("#289③ 贴台网络失败 → 降级红文件不抛栈（不零痕）",
           out.startswith("DESK-POST 降级") and "连接被拒" in out
           and "PLAN-STALE" in red.read_text(encoding="utf-8"))
        ck("#289③ 配置缺失=特性关闭（静默空串，调度席建单配 patrol-desk.json 前零噪音）",
           desk_post(rows1, api_fn=fake_api, now=t_dk,
                     config_file=hb_tmp / "nope.json", ledger_file=led,
                     red_file=red) == "")

        # ---- ② gate 网络兜底：board_state 异常 → GATE-UNREACHABLE+pending 落盘+恢复消化 ----
        saved_g2 = (globals()["board_state"], globals()["HISTORY"], globals()["load_runs"],
                    globals()["META_LAST"], globals()["HANDOFF_LAST"],
                    globals()["PLAN_DRAIN_FILE"], globals()["CHARTER_DIR"],
                    globals()["is_peak"], globals()["GATE_PENDING"],
                    globals()["SENTINEL_LAST"], globals()["SENTINEL_RED"],
                    globals()["DESK_CONFIG"], globals()["DESK_LEDGER"], globals()["DESK_RED"])
        _q2 = quota_state.quota_gate_actions
        try:
            pend = hb_tmp / "gate-pending.txt"
            hist = hb_tmp / "gate-h2.jsonl"
            meta = hb_tmp / "gate-meta2.txt"
            meta.write_text(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                                        "events": 10 ** 6}, ensure_ascii=False),
                            encoding="utf-8")
            hand = hb_tmp / "gate-hand2.txt"
            hand.write_text(time.strftime("%Y-%m-%d"), encoding="utf-8")
            globals()["HISTORY"] = hist
            globals()["META_LAST"] = meta
            globals()["HANDOFF_LAST"] = hand
            globals()["PLAN_DRAIN_FILE"] = hb_tmp / "drain2.txt"
            globals()["CHARTER_DIR"] = hb_tmp / "charter-empty2"
            globals()["is_peak"] = lambda: False
            for _g in ("GATE_PENDING", "SENTINEL_LAST", "SENTINEL_RED",
                       "DESK_CONFIG", "DESK_LEDGER", "DESK_RED"):
                globals()[_g] = hb_tmp / f"absent2-{_g}"
            globals()["GATE_PENDING"] = pend

            def boom() -> dict:
                raise OSError("connection refused（断网桩）")

            globals()["board_state"] = boom
            buf_n = io.StringIO()
            with contextlib.redirect_stdout(buf_n):
                cmd_gate()
            gout = buf_n.getvalue().splitlines()
            ck("#289② 断网桩：首行 GATE-UNREACHABLE+版本行收尾（不抛栈不零痕）",
               gout[0].startswith("GATE-UNREACHABLE: Gitea 不可达")
               and "断网桩" in gout[0]
               and gout[-1] == version_line())
            ck("#289② 断网桩：pending 逐轮追加+history 落痕（元复盘可见断网轮）",
               pend.exists() and len(pend.read_text(encoding="utf-8").strip().splitlines()) == 1
               and hist.exists() and "GATE-UNREACHABLE" in hist.read_text(encoding="utf-8"))
            with contextlib.redirect_stdout(io.StringIO()):
                cmd_gate()
            ck("#289② 连续断网轮 pending 逐轮累积（2 行）",
               len(pend.read_text(encoding="utf-8").strip().splitlines()) == 2)
            # 恢复轮：board_state 正常（空板桩）→ 消化 pending 出可解释行
            globals()["board_state"] = lambda: {}
            globals()["load_runs"] = lambda: {}
            quota_state.quota_gate_actions = lambda *a, **k: ([], [])
            buf_n = io.StringIO()
            with contextlib.redirect_stdout(buf_n):
                cmd_gate()
            rec = buf_n.getvalue()
            ck("#289② 恢复轮消化：GATE-PENDING 已消化行（轮数+时长）+文件已删",
               "GATE-PENDING 已消化：断网 2 轮未巡检" in rec and not pend.exists())
            buf_n = io.StringIO()
            with contextlib.redirect_stdout(buf_n):
                cmd_gate()
            ck("#289② 无 pending 的正常轮零噪音（消化行不重复出现）",
               "GATE-PENDING" not in buf_n.getvalue())
        finally:
            (globals()["board_state"], globals()["HISTORY"], globals()["load_runs"],
             globals()["META_LAST"], globals()["HANDOFF_LAST"],
             globals()["PLAN_DRAIN_FILE"], globals()["CHARTER_DIR"],
             globals()["is_peak"], globals()["GATE_PENDING"],
             globals()["SENTINEL_LAST"], globals()["SENTINEL_RED"],
             globals()["DESK_CONFIG"], globals()["DESK_LEDGER"], globals()["DESK_RED"]) = saved_g2
            quota_state.quota_gate_actions = _q2

        # ---- ④ 心跳内容判活（版本行签名非 mtime）+哨兵 cmd+gate 反查哨兵 ----
        hb_log = hb_tmp / "gate-heartbeat.log"

        def hb_round(ep: float, ver: bool = True) -> None:
            head = time.strftime("[%Y/%m/%d %H:%M:%S] ==== mb-patrol-gate round ====",
                                 time.localtime(ep))
            hb_log.write_text(
                head + "\n" + ("ACTIONS(1):\npatrol v3.18 · 2026-09-01 · #289\n" if ver
                               else "（进行中）\n"), encoding="utf-8")

        globals()["GATE_HEARTBEAT_LOG"] = hb_log
        now_hb = time.time()
        hb_round(now_hb - 18 * 60)
        ck("#289④ 心跳 ok：末轮完整（版本行签名）+18m 新鲜（age/round/ver 三字段）",
           heartbeat_status(now=now_hb)["state"] == "ok"
           and heartbeat_status(now=now_hb)["ver"] == "3.18"
           and heartbeat_status(now=now_hb)["age_min"] == 18.0)
        hb_round(now_hb - 3 * 60, ver=False)
        ck("#289④ 心跳 hung：末轮无版本行且在窗内（进行中/中途死，不算停摆）",
           heartbeat_status(now=now_hb)["state"] == "hung")
        hb_round(now_hb - 95 * 60)
        ck("#289④ 心跳 stale：95m 前末轮（>60m 即停摆，mtime 未参与判定）",
           heartbeat_status(now=now_hb)["state"] == "stale"
           and heartbeat_status(now=now_hb)["age_min"] == 95.0)
        ck("#289④ 心跳 none：日志缺失/标记行时间坏（无法判活=按不健康上报）",
           heartbeat_status(hb_tmp / "nope.log", now=now_hb)["state"] == "none"
           and heartbeat_status(hb_tmp / "bad.log", now=now_hb)["state"] == "none")
        (hb_tmp / "bad.log").write_text("[garbage] no ts ==== mb-patrol-gate round ====\n",
                                        encoding="utf-8")
        ck("#289④ 心跳 none：标记行时间不可解析（包装器格式漂移不制造假新鲜）",
           heartbeat_status(hb_tmp / "bad.log", now=now_hb)["state"] == "none")
        sent_last = hb_tmp / "sentinel-last.txt"
        sent_red = hb_tmp / "sentinel-red.txt"
        globals()["SENTINEL_LAST"] = sent_last
        globals()["SENTINEL_RED"] = sent_red
        sent_red.write_text("旧红痕", encoding="utf-8")
        hb_round(now_hb - 5 * 60)
        buf_s = io.StringIO()
        with contextlib.redirect_stdout(buf_s):
            cmd_sentinel()
        ck("#289④ 哨兵 ok 轮：SENTINEL-OK+自愈清红+自身落痕 SENTINEL_LAST",
           "SENTINEL-OK" in buf_s.getvalue() and not sent_red.exists()
           and _parse_local_ts(sent_last.read_text(encoding="utf-8").strip()) is not None)
        hb_round(now_hb - 95 * 60)
        buf_s = io.StringIO()
        with contextlib.redirect_stdout(buf_s):
            cmd_sentinel()
        ck("#289④ 哨兵 stale 轮：SENTINEL-RED+红文件落盘（查 schtasks 指引在案）",
           "SENTINEL-RED" in buf_s.getvalue() and sent_red.exists()
           and "mb-patrol-gate" in sent_red.read_text(encoding="utf-8"))
        # ---- #423 M-1：夜格式单数字小时（%time%「 1:07:01.46」）解析+none 态哨兵不崩 ----
        hb_log.write_text(
            "[周五 2026/09/04  1:07:01.46] ==== mb-patrol-gate round ====\n"
            "ACTIONS(1):\npatrol v3.39 · 2026-09-03 · #405\n", encoding="utf-8")
        now_night = time.mktime(time.strptime(
            "2026/09/04 01:25:00", "%Y/%m/%d %H:%M:%S"))
        ck("#423 M-1 心跳夜格式 ok：单位数字小时+双空格可解析（age/round/ver 三字段）",
           heartbeat_status(now=now_night)["state"] == "ok"
           and heartbeat_status(now=now_night)["age_min"] == 18.0
           and heartbeat_status(now=now_night)["ver"] == "3.39")
        ck("#423 M-1 心跳夜格式 stale：age 数值在（非 None，红报文案可用）",
           heartbeat_status(now=now_night + 95 * 60)["state"] == "stale"
           and heartbeat_status(now=now_night + 95 * 60)["age_min"] == 113.0)
        globals()["GATE_HEARTBEAT_LOG"] = hb_tmp / "bad.log"  # 时间不可解析→state none
        buf_s = io.StringIO()
        with contextlib.redirect_stdout(buf_s):
            cmd_sentinel()  # 改前 TypeError：reason 字典急切求值 {None:.0f}（生产 44 崩同型）
        ck("#423 M-1 哨兵 none 态不崩：SENTINEL-RED 照常告警+红文件落盘",
           "SENTINEL-RED" in buf_s.getvalue() and sent_red.exists()
           and "mb-patrol-gate" in sent_red.read_text(encoding="utf-8"))
        globals()["GATE_HEARTBEAT_LOG"] = hb_log
        # REWORK-1a（T3 发现①）：hung 写红宽限——gate 实测轮长 4'43"，哨兵 :47 刻度
        # 撞轮头（末轮标记后版本行未落）不得假红；宽限窗也不得误清既有红（自愈只认 ok）
        sent_red.write_text("在册红痕", encoding="utf-8")  # 预置红：验证宽限窗不清红
        hb_round(now_hb - 10 * 60, ver=False)
        buf_s = io.StringIO()
        with contextlib.redirect_stdout(buf_s):
            cmd_sentinel()
        ck("#289R1a 哨兵 hung 宽限内（10m<15m）：SENTINEL-GRACE 静默零红+既有红不被误清",
           "SENTINEL-GRACE" in buf_s.getvalue() and "SENTINEL-RED" not in buf_s.getvalue()
           and sent_red.exists()
           and sent_red.read_text(encoding="utf-8") == "在册红痕")
        hb_round(now_hb - SENTINEL_HUNG_GRACE_MIN * 60, ver=False)
        buf_s = io.StringIO()
        with contextlib.redirect_stdout(buf_s):
            cmd_sentinel()
        ck("#289R1a 哨兵 hung 恰 15m（宽限边界）：仍按进行中静默（age>15 才写红）",
           "SENTINEL-GRACE" in buf_s.getvalue() and "SENTINEL-RED" not in buf_s.getvalue()
           and sent_red.read_text(encoding="utf-8") == "在册红痕")
        hb_round(now_hb - (SENTINEL_HUNG_GRACE_MIN + 1) * 60, ver=False)
        buf_s = io.StringIO()
        with contextlib.redirect_stdout(buf_s):
            cmd_sentinel()
        ck("#289R1a 哨兵 hung 超宽限（16m>15m）：SENTINEL-RED 重写红文件+宽限语义在案",
           "SENTINEL-RED" in buf_s.getvalue()
           and "宽限" in sent_red.read_text(encoding="utf-8"))
        ck("#289R1a 宽限常量口径：SENTINEL_HUNG_GRACE_MIN=15（轮时长 4'43\"+5min 余量）",
           SENTINEL_HUNG_GRACE_MIN == 15)
        ck("#289④ gate 反查哨兵：无落痕静默（未注册不误报）",
           sentinel_watch_note(last_file=hb_tmp / "none-last.txt",
                               red_file=sent_red, now=now_hb) == "")
        stale_last = hb_tmp / "stale-last.txt"
        stale_last.write_text(time.strftime("%Y-%m-%d %H:%M:%S",
                                            time.localtime(now_hb - 3 * 3600)),
                              encoding="utf-8")
        fresh_last = hb_tmp / "fresh-last.txt"
        fresh_last.write_text(time.strftime("%Y-%m-%d %H:%M:%S",
                                            time.localtime(now_hb - 300)),
                              encoding="utf-8")
        note = sentinel_watch_note(last_file=stale_last, red_file=sent_red, now=now_hb)
        ck("#289④ gate 反查哨兵：停摆 >2h → SENTINEL-STALE（互查另一半失守也报警）",
           note.startswith("SENTINEL-STALE: 哨兵停摆 3.0h"))
        note = sentinel_watch_note(last_file=fresh_last, red_file=sent_red, now=now_hb)
        ck("#289④ gate 反查哨兵：哨兵新鲜+红文件在册 → SENTINEL-RED（停更已被实报）",
           note.startswith("SENTINEL-RED: 哨兵红文件在册"))
        note = sentinel_watch_note(last_file=fresh_last,
                                   red_file=hb_tmp / "no-red.txt", now=now_hb)
        ck("#289④ gate 反查哨兵：哨兵新鲜+无红文件 → 静默",
           note == "")
        red_full = sentinel_watch_note(last_file=fresh_last, red_file=sent_red,
                                       now=now_hb)
        ck("#495 M-1 首见：滑窗无 SENTINEL-RED → 全文且无固定语（计事件）",
           red_full.startswith("SENTINEL-RED: 哨兵红文件在册")
           and "（同首轮口径" not in red_full)
        red_rep = sentinel_watch_note(
            last_file=fresh_last, red_file=sent_red, now=now_hb,
            prev_summaries=["[WAIVERS] n=1 · x①; SENTINEL-RED: 哨兵红文件在册"
                            "（gate 心跳停更已被实报）——查机器休眠/schtasks"
                            " mb-patrol-gate，恢复后哨兵自愈清红"])
        ck("#495 M-1 复读：滑窗已现 SENTINEL-RED → 尾附固定语 ∈ ECHO_REPEAT_MARKS"
           "（纯复读轮 echo_only 判 evt=False）",
           red_rep.startswith("SENTINEL-RED: 哨兵红文件在册")
           and red_rep.endswith("（同首轮口径，限频重报）")
           and any(m in red_rep for m in ECHO_REPEAT_MARKS))
        ck("#495 M-1 首见行与复读行同前缀（echo 机械判定零形态匹配）",
           red_rep[:30] == red_full[:30])
        ck("#495 M-1 SENTINEL-STALE 不复读压缩（互查失守=报警语义须每轮可达）",
           "（同首轮口径" not in sentinel_watch_note(
               last_file=stale_last, red_file=sent_red, now=now_hb,
               prev_summaries=["x; SENTINEL-RED: y"]))

        # ---- ⑤ heartbeat log 尾部截断 512KB（红队#8） ----
        big = hb_tmp / "big-heartbeat.log"
        old_round = time.strftime("[%Y/%m/%d %H:%M:%S] ==== mb-patrol-gate round ====\n",
                                  time.localtime(now_hb - 7200))
        new_round = time.strftime("[%Y/%m/%d %H:%M:%S] ==== mb-patrol-gate round ====\n",
                                  time.localtime(now_hb - 300)) + "patrol v3.18 · 2026-09-01 · #289\n"
        big.write_bytes(b"x" * (600 * 1024) + b"\n" + old_round.encode("utf-8")
                        + b"y" * 1024 + b"\n" + new_round.encode("utf-8"))
        note = truncate_heartbeat_log(big)
        data = big.read_bytes()
        ck("#289⑤ 截断：600KB→≤512KB+行对齐起头+最新轮标记保留在尾部",
           note.startswith("[HEARTBEAT]") and len(data) <= HB_LOG_MAX_BYTES
           and data[:1] != b"x" and new_round.encode("utf-8") in data[-4096:])
        small = hb_tmp / "small-heartbeat.log"
        small.write_text(new_round, encoding="utf-8")
        ck("#289⑤ 小文件零动作零噪音（<512KB 不重写不落行）",
           truncate_heartbeat_log(small) == ""
           and small.read_text(encoding="utf-8") == new_round)

        # ---- 验收③：桩跑 cmd_gate 全链贴台（PLAN-DRAIN 动作→巡检台 POST；二轮去重；
        #      SENTINEL-STALE 反查行出场——全桩离线） ----
        saved_g3 = (globals()["board_state"], globals()["load_runs"], globals()["HISTORY"],
                    globals()["META_LAST"], globals()["HANDOFF_LAST"],
                    globals()["PLAN_DRAIN_FILE"], globals()["CHARTER_DIR"],
                    globals()["is_peak"], globals()["GATE_PENDING"],
                    globals()["SENTINEL_LAST"], globals()["SENTINEL_RED"],
                    globals()["DESK_CONFIG"], globals()["DESK_LEDGER"], globals()["DESK_RED"],
                    globals()["api"], globals()["GATE_HEARTBEAT_LOG"])
        _q_saved = quota_state.quota_gate_actions
        try:
            g3_calls: list[tuple] = []

            def g3_api(method, path, payload=None, timeout=15):  # noqa: ANN001, ARG001
                g3_calls.append((method, path, payload))
                if method == "GET" and path.endswith("/issues/291"):
                    return {"state": "open"}
                if method == "GET" and "/comments?" in path:
                    return []
                if method == "POST" and "/comments" in path:
                    return {"id": 9001}
                return {}

            (hb_tmp / "charter-p3").mkdir()
            (hb_tmp / "charter-p3" / "TRACK-T.md").write_text(
                "| ID | 内容 | 关卡 | 状态 |\n|---|---|---|:--:|\n"
                "| T-M0 | 待办里程碑 | 评审 | 待办 |\n", encoding="utf-8")
            g3_meta = hb_tmp / "g3-meta.txt"
            g3_meta.write_text(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                                           "events": 10 ** 6}, ensure_ascii=False),
                                encoding="utf-8")
            g3_hand = hb_tmp / "g3-hand.txt"
            g3_hand.write_text(time.strftime("%Y-%m-%d"), encoding="utf-8")
            g3_cfg = hb_tmp / "g3-desk.json"
            g3_cfg.write_text('{"issue": 291}', encoding="utf-8")
            globals()["board_state"] = lambda: {}
            globals()["load_runs"] = lambda: {}
            globals()["HISTORY"] = hb_tmp / "g3-h.jsonl"
            globals()["META_LAST"] = g3_meta
            globals()["HANDOFF_LAST"] = g3_hand
            globals()["PLAN_DRAIN_FILE"] = hb_tmp / "g3-drain.txt"
            globals()["CHARTER_DIR"] = hb_tmp / "charter-p3"
            globals()["is_peak"] = lambda: False
            globals()["GATE_PENDING"] = hb_tmp / "absent3-pending"
            globals()["SENTINEL_LAST"] = hb_tmp / "g3-sent-last.txt"
            globals()["SENTINEL_RED"] = hb_tmp / "absent3-sent-red"
            globals()["DESK_CONFIG"] = g3_cfg
            globals()["DESK_LEDGER"] = hb_tmp / "g3-desk-led.json"
            globals()["DESK_RED"] = hb_tmp / "absent3-desk-red"
            globals()["api"] = g3_api
            globals()["GATE_HEARTBEAT_LOG"] = hb_tmp / "absent3-hb.log"
            sent_last = hb_tmp / "g3-sent-last.txt"
            sent_last.write_text(time.strftime("%Y-%m-%d %H:%M:%S",
                                               time.localtime(time.time() - 4 * 3600)),
                                  encoding="utf-8")
            buf_g3 = io.StringIO()
            with contextlib.redirect_stdout(buf_g3):
                cmd_gate()
            g3out = buf_g3.getvalue()
            ck("验收③ 桩跑 gate 贴台：PLAN-DRAIN 动作行经短键贴进巡检台（POST #291+日锚+HH:MM 前缀）",
               " - PLAN-DRAIN：产品池空转" in g3out
               and any(m == "POST" and "/issues/291/comments" in p
                       and "patrol-desk" in (pl or {}).get("body", "")
                       and "PLAN-DRAIN" in (pl or {}).get("body", "")
                       for m, p, pl in g3_calls))
            posts_before = sum(1 for m, _, _ in g3_calls if m == "POST")
            buf_g3 = io.StringIO()
            with contextlib.redirect_stdout(buf_g3):
                cmd_gate()
            ck("验收③ 桩跑 gate 二轮：同型行巡检台去重（零新 POST）+SENTINEL-STALE 反查行出",
               sum(1 for m, _, _ in g3_calls if m == "POST") == posts_before
               and "SENTINEL-STALE: 哨兵停摆 4.0h" in buf_g3.getvalue())
        finally:
            (globals()["board_state"], globals()["load_runs"], globals()["HISTORY"],
             globals()["META_LAST"], globals()["HANDOFF_LAST"],
             globals()["PLAN_DRAIN_FILE"], globals()["CHARTER_DIR"],
             globals()["is_peak"], globals()["GATE_PENDING"],
             globals()["SENTINEL_LAST"], globals()["SENTINEL_RED"],
             globals()["DESK_CONFIG"], globals()["DESK_LEDGER"], globals()["DESK_RED"],
             globals()["api"], globals()["GATE_HEARTBEAT_LOG"]) = saved_g3
            quota_state.quota_gate_actions = _q_saved
    finally:
        (globals()["PATROL_LOCK"], globals()["GATE_PENDING"],
         globals()["SENTINEL_LAST"], globals()["SENTINEL_RED"],
         globals()["GATE_HEARTBEAT_LOG"], globals()["DESK_CONFIG"],
         globals()["DESK_LEDGER"], globals()["DESK_RED"], globals()["api"]) = g289
        shutil.rmtree(hb_tmp, ignore_errors=True)
    # ---- #284：峰时避让窗口前移 14:00→13:30（协调人令「一点半就不要派活了」） ----
    # 边界注入断言（is_peak now 参数可注入，不触网）+ 桩跑 cmd_gate 两态实测
    # （峰时抑制/非峰恢复，板=1 张普通排队单）。2026-09-01=周二、09-04=周五、
    # 09-05=周六（断言内联 weekday 自证，防日历算错假绿）。
    ck("#284 峰时边界：周二 13:15 → 非峰（缓冲带仍可派，验收口径①）",
       datetime(2026, 9, 1, 13, 15).weekday() == 1
       and not is_peak(datetime(2026, 9, 1, 13, 15)))
    ck("#284 峰时边界：周二 13:29 → 非峰（最后一分钟可派）",
       not is_peak(datetime(2026, 9, 1, 13, 29)))
    ck("#284 峰时边界：周二 13:30 → 峰（窗口含起点）",
       is_peak(datetime(2026, 9, 1, 13, 30)))
    ck("#284 峰时边界：周二 13:31 → 峰（验收口径②：抑制）",
       is_peak(datetime(2026, 9, 1, 13, 31)))
    ck("#284 峰时边界：周二 17:59 → 峰 / 18:00 → 非峰（终点不含，18:00 恢复派单）",
       is_peak(datetime(2026, 9, 1, 17, 59))
       and not is_peak(datetime(2026, 9, 1, 18, 0)))
    ck("#284 峰时边界：周五 13:30 → 峰（工作日全覆盖）",
       datetime(2026, 9, 4, 13, 30).weekday() == 4
       and is_peak(datetime(2026, 9, 4, 13, 30)))
    ck("#284 峰时边界：周六 14:00 → 非峰（工作日口径不变）",
       datetime(2026, 9, 5, 14, 0).weekday() == 5
       and not is_peak(datetime(2026, 9, 5, 14, 0)))

    pk_tmp = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-pk-"))
    try:
        pk = (globals()["board_state"], globals()["load_runs"], globals()["HISTORY"],
              globals()["META_LAST"], globals()["HANDOFF_LAST"], globals()["PLAN_DRAIN_FILE"],
              globals()["CHARTER_DIR"], globals()["DP_LEDGER"], globals()["is_peak"],
              globals()["_fetch_last_comment"], globals()["PATROL_LOCK"],
              globals()["GATE_PENDING"], globals()["SENTINEL_LAST"], globals()["SENTINEL_RED"],
              globals()["DESK_CONFIG"], globals()["DESK_LEDGER"], globals()["DESK_RED"],
              globals()["api"], globals()["GATE_HEARTBEAT_LOG"])
        pk_sq = quota_state.quota_gate_actions
        (pk_tmp / "charter-done").mkdir()
        (pk_tmp / "charter-done" / "TRACK-D.md").write_text(
            "| ID | 内容 | 关卡 | 状态 |\n|---|---|---|:--:|\n"
            "| D-M0 | 全部完成 | 评审 | 完成（#1） |\n", encoding="utf-8")
        (pk_tmp / "meta.txt").write_text(json.dumps(
            {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "events": 10 ** 6},
            ensure_ascii=False), encoding="utf-8")
        (pk_tmp / "hand.txt").write_text(time.strftime("%Y-%m-%d"), encoding="utf-8")

        def run_pk_gate() -> list[str]:
            buf_pk = io.StringIO()
            with contextlib.redirect_stdout(buf_pk):
                cmd_gate()
            return buf_pk.getvalue().splitlines()

        globals()["load_runs"] = lambda: {}
        globals()["HISTORY"] = pk_tmp / "h.jsonl"
        globals()["META_LAST"] = pk_tmp / "meta.txt"
        globals()["HANDOFF_LAST"] = pk_tmp / "hand.txt"
        globals()["CHARTER_DIR"] = pk_tmp / "charter-done"
        globals()["PLAN_DRAIN_FILE"] = pk_tmp / "drain.txt"
        globals()["DP_LEDGER"] = pk_tmp / "dp.json"
        quota_state.quota_gate_actions = lambda *a, **k: ([], [])
        globals()["_fetch_last_comment"] = lambda num: None  # 离线：无评论 → 无 HOLD
        # #289 新全局随批入沙箱（REWORK-3 变基）：锁/pending/哨兵/台/心跳日志全指临时区，
        # 台未配置=特性关闭；api 双保险桩死——自检全程零触网零真实 _dispatch 落痕。
        globals()["PATROL_LOCK"] = pk_tmp / "patrol.lock"
        globals()["GATE_PENDING"] = pk_tmp / "absent-pending"
        globals()["SENTINEL_LAST"] = pk_tmp / "absent-sent-last"
        globals()["SENTINEL_RED"] = pk_tmp / "absent-sent-red"
        globals()["DESK_CONFIG"] = pk_tmp / "absent-desk.json"
        globals()["DESK_LEDGER"] = pk_tmp / "desk-led.json"
        globals()["DESK_RED"] = pk_tmp / "absent-desk-red"
        globals()["GATE_HEARTBEAT_LOG"] = pk_tmp / "hb.log"
        globals()["api"] = lambda *a, **k: {}
        globals()["board_state"] = lambda: {
            "801": {"state": "S-排队", "closed": False, "title": "普通排队单",
                    "lca": "", "tier": "T0", "created": "", "body": "", "pool": "G-gov"}}

        globals()["is_peak"] = lambda: True
        out_peak = run_pk_gate()
        globals()["is_peak"] = lambda: False
        out_off = run_pk_gate()

        pk_line = next((ln for ln in out_peak if "PEAK-HOURS" in ln), "")
        ck("#284 桩跑 gate 峰时：PEAK-HOURS 行文案=13:30-18:00（旧 14:00 不残留）",
           "PEAK-HOURS（13:30-18:00 工作日 3x 额度）" in pk_line
           and "14:00" not in pk_line)
        ck("#284 桩跑 gate 峰时：有排队单不广告 SPAWN-READY（13:30 起停派）",
           out_peak and not any("SPAWN-READY" in ln for ln in out_peak))
        ck("#284 桩跑 gate 非峰：同板 SPAWN-READY 广告出（18:00 恢复派单口径）",
           any("SPAWN-READY" in ln for ln in out_off))
    finally:
        (globals()["board_state"], globals()["load_runs"], globals()["HISTORY"],
         globals()["META_LAST"], globals()["HANDOFF_LAST"], globals()["PLAN_DRAIN_FILE"],
         globals()["CHARTER_DIR"], globals()["DP_LEDGER"], globals()["is_peak"],
         globals()["_fetch_last_comment"], globals()["PATROL_LOCK"],
         globals()["GATE_PENDING"], globals()["SENTINEL_LAST"], globals()["SENTINEL_RED"],
         globals()["DESK_CONFIG"], globals()["DESK_LEDGER"], globals()["DESK_RED"],
         globals()["api"], globals()["GATE_HEARTBEAT_LOG"]) = pk
        quota_state.quota_gate_actions = pk_sq
        shutil.rmtree(pk_tmp, ignore_errors=True)

    board_q = {"906": {"state": "S-排队", "closed": False}}  # #183 形态②：排队标签挂已交付死会话
    runs_q = {"906": {"status": "running", "pid": 1, "startedAt": None}}
    due_q = detect_review_due(board_q, runs_q,
                              comments_fetch=lambda num: {"body": rcpt(906)},
                              alive_fn=lambda p, s=None: False)
    ck("REVIEW-DUE 标签放宽：S-排队+回执+pid 死 → 触发（#187 C）", due_q == ["906"])
    board_q2 = {"907": {"state": "S-排队", "closed": True}}
    ck("REVIEW-DUE：S-排队 但已关 → 不触发（#187 C 同守卫）",
       detect_review_due(board_q2, runs_q,
                         comments_fetch=lambda num: {"body": rcpt(907)},
                         alive_fn=lambda p, s=None: False) == [])

    vr = {"recoveries": 1}
    ck("recover 落痕：计数递增+recoveredAt 时间戳格式（#187 E）",
       _note_recovery(vr) == 2 and len(vr["recoveredAt"]) == 1
       and time.strptime(vr["recoveredAt"][0], "%Y-%m-%d %H:%M:%S"))

    vw: dict = {}
    ck("待审老化：首见落 reviewSince 且零噪音（#187 F）",
       _review_wait_note(vw, now=t0) == "" and bool(vw.get("reviewSince")))
    ck("待审老化：<0.1h 不输出（零噪音）",
       _review_wait_note(vw, now=t0 + 300) == "")
    ck("待审老化：超时输出「，已等 X.Xh」",
       _review_wait_note(vw, now=t0 + 2 * 3600) == "，已等 2.0h")
    ck("待审老化：损坏基准返回空串",
       _review_wait_note({"reviewSince": "not-a-time"}, now=t0) == "")

    # ---- W3（#208）：REVIEW-DUE 流转即落基准+每交付周期重置 ----
    vb: dict = {}
    ck("REVIEW-DUE 基准：流转即落 reviewSince（#207 真实 4.1h 被低报 0.9h 形态双修）",
       _reset_review_baseline(vb, now=t0) is True and vb.get("reviewSince") == fmt(t0))
    ck("REVIEW-DUE 基准：同刻重入返回 False（持久化旗标不空转）",
       _reset_review_baseline(vb, now=t0) is False)
    ck("REVIEW-DUE 基准：新交付周期重置（#195 残留基准虚报 5.0h 实际 0.6h 形态双修）",
       _reset_review_baseline(vb, now=t0 + 5 * 3600) is True
       and _review_wait_note(vb, now=t0 + 5 * 3600 + 300) == "")

    # ---- W-B（#215）：审查轮内基准前移（S-审查 态内多轮返工 echo 失真收口）----
    # #207 反事实：基准残留 08-30 20:03（首 echo 旧口径所落），08-31 12:25 T3 三轮报告
    # 在后——改前 12:31 echo「已等 16.5h」，改后基准前移到 12:25 →「已等 0.1h」
    vcy: dict = {"reviewSince": "2026-08-30 20:03:59"}
    ck("审查轮基准：新评论(T3 报告)在基准后 → 前移（#207 已等 16.5h 虚报 0.1h 形态收口）",
       _refresh_review_cycle(vcy, {"created_at": "2026-08-31T12:25:33+08:00"}) is True
       and vcy["reviewSince"] == "2026-08-31 12:25:33"
       and _review_wait_note(vcy, now=_parse_local_ts("2026-08-31 12:31:44")) == "，已等 0.1h")
    ck("审查轮基准：评论不新于基准/同刻 → 不动（时钟照走）",
       _refresh_review_cycle({"reviewSince": "2026-08-31 13:00:00"},
                             {"created_at": "2026-08-31T12:25:33+08:00"}) is False
       and _refresh_review_cycle({"reviewSince": "2026-08-31 12:25:33"},
                                 {"created_at": "2026-08-31T12:25:33+08:00"}) is False)
    ck("审查轮基准：无基准/损坏基准/缺评论 → 不越权（首见落基准仍归 _review_wait_note）",
       _refresh_review_cycle({}, {"created_at": "2026-08-31T12:25:33+08:00"}) is False
       and _refresh_review_cycle({"reviewSince": "garbage"},
                                 {"created_at": "2026-08-31T12:25:33+08:00"}) is False
       and _refresh_review_cycle({"reviewSince": "2026-08-30 20:03:59"}, None) is False)

    # ---- W-B（#243）：审查活跃期静默（_review_active 判定）----
    va: dict = {"reviewSince": fmt(t0)}
    ck("活跃期判定：停滞 <0.5h → active（22:45 轮 #226/#227 T3 报告后 8/15min 叫审形态）",
       _review_active(va, now=t0 + 8 * 60) is True
       and _review_active(va, now=t0 + 15 * 60) is True)
    ck("活跃期判定：停滞 ≥0.5h → 非 active（真积压照报，#179/#184 5.8h 形态）",
       _review_active(va, now=t0 + 31 * 60) is False)
    ck("活跃期判定：无基准/损坏基准 → 非 active（首见必报，积压发现不受影响）",
       _review_active({}, now=t0) is False
       and _review_active({"reviewSince": "garbage"}, now=t0) is False)

    # ---- F3（t281）：已交付待审 echo 同单限频（_dc_echo_due/_mark_dc_announced）----
    vd: dict = {}
    ck("F3 待审限频：无基准首见必报",
       _dc_echo_due(vd, now=t0) is True)
    _mark_dc_announced(vd, now=t0)
    ck("F3 待审限频：落基准后 40min（<2h）→ 静默（#258 五连 echo 0.8h→1.9h 形态）",
       _dc_echo_due(vd, now=t0 + 40 * 60) is False)
    ck("F3 待审限频：≥2h 超时重报",
       _dc_echo_due(vd, now=t0 + 2 * 3600 + 60) is True)
    ck("F3 待审限频：基准损坏视为首见（报警闸 fail-open，宁重复不漏报）",
       _dc_echo_due({"dcAnnouncedAt": "garbage"}, now=t0) is True)

    # ---- W5（#208）：配额同文行连计压缩（首现零噪音/断档归零）----
    ck("配额连计：首现零噪音", _quota_repeat_suffix("Q", []) == "")
    ck("配额连计：上轮同文 → 已连续 2 轮（子串口径，行内子动作不拆分）",
       _quota_repeat_suffix("Q", ["no-action", "x; Q; y"]) == "（同上轮，已连续 2 轮）")
    ck("配额连计：断档归零、连 N 轮计数",
       _quota_repeat_suffix("Q", ["Q", "Q", "其他行"]) == ""
       and _quota_repeat_suffix("Q", ["Q", "Q", "Q"]) == "（同上轮，已连续 4 轮）")

    # ---- G（#187 B1）：spawn double-spawn 拒绝守卫（活会话 SystemExit(3)；死会话放行） ----
    try:
        import spawn as spawn_mod  # noqa: PLC0415 — 同目录延迟导入（模块级无副作用）
    except ImportError:
        spawn_mod = None
    if spawn_mod is None:
        ck("spawn.py 同目录可导入（#187 B1 自测前提）", False)
    else:
        orig_spawn = (spawn_mod.load_runs, spawn_mod.gitea, spawn_mod.is_peak)
        try:
            spawn_mod.load_runs = lambda: {"980": {"status": "running", "pid": 1}}
            spawn_mod._pid_alive = lambda p, s=None: True
            spawn_mod.is_peak = lambda now=None: False  # #289⑧：本块测 B1 守卫，
            # 峰时守卫（先于 B1 触发 exit 4）关桩——峰时断言归 spawn 自检离线注入钟
            try:
                spawn_mod.cmd_spawn(980, True, None, None, None, None)
                ck("spawn 守卫：活会话拒绝派单 SystemExit(3)（#187 B1）", False)
            except SystemExit as exc:
                ck("spawn 守卫：活会话拒绝派单 SystemExit(3)（#187 B1）", exc.code == 3)
            spawn_mod._pid_alive = lambda p, s=None: False

            def _no_net(*_a, **_k):
                raise AssertionError("self-test 不触网")

            spawn_mod.gitea = _no_net
            reached = False
            try:
                spawn_mod.cmd_spawn(980, True, None, None, None, None)
            except AssertionError:  # 越过守卫到达首个 gitea 调用 = 死会话放行
                reached = True
            except SystemExit as exc:
                reached = exc.code != 3  # 非 3 退出 ≠ 守卫拦截，同样视为放行路径异常
            ck("spawn 守卫 fail-open：死会话放行越过守卫（#187 B1）", reached)
        finally:
            (spawn_mod.load_runs, spawn_mod.gitea, spawn_mod.is_peak) = orig_spawn

    # ---- H（#193 B1）：账本快照——每小时滚动 48 份，_dispatch 清空事故防再发 ----
    sand = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-snap-"))
    try:
        src, dst = sand / "dispatch", sand / "snapshots"
        src.mkdir()
        (src / "runs.json").write_text('{"901": {}}', encoding="utf-8")
        (src / "patrol-history.jsonl").write_text("h1\n", encoding="utf-8")
        t0 = time.mktime(time.strptime("2026-08-30 10:00:00", "%Y-%m-%d %H:%M:%S"))
        ln = snapshot_ledgers(now=t0, src_dir=src, snap_dir=dst)
        got = dst / "20260830_100000"
        ck("首次快照：目录名=时刻、账本逐字复制、原账本零触碰",
           ln.startswith("[SNAPSHOT]")
           and (got / "runs.json").read_text(encoding="utf-8") == '{"901": {}}'
           and (got / "patrol-history.jsonl").is_file()
           and (src / "runs.json").read_text(encoding="utf-8") == '{"901": {}}')
        ck("间隔不足 1h → 零噪音跳过（返回空串）",
           snapshot_ledgers(now=t0 + 1800, src_dir=src, snap_dir=dst) == ""
           and not (dst / "20260830_103000").exists())
        ln = snapshot_ledgers(now=t0 + 3600, src_dir=src, snap_dir=dst)
        ck("满 1h → 第二份快照落地", (dst / "20260830_110000" / "runs.json").is_file())
        for i in range(1, 51):  # 造 50 份 10:00:01-10:00:50 的旧快照撑爆滚动窗
            (dst / f"20260830_1000{i:02d}").mkdir()
        snapshot_ledgers(now=t0 + 7200, src_dir=src, snap_dir=dst)
        kept = sorted(d.name for d in dst.iterdir() if _SNAPSHOT_DIR_RE.match(d.name))
        ck("滚动保留 48 份：最旧被清、最新在保",
           len(kept) == 48 and kept[-1] == "20260830_120000" and kept[0] == "20260830_100005")
        (src / "runs.json").unlink()
        snapshot_ledgers(now=t0 + 3 * 3600, src_dir=src, snap_dir=dst)
        ck("个别账本缺席不失败（尽力而为，仅快照在册者）",
           (dst / "20260830_130000").is_dir()
           and not (dst / "20260830_130000" / "runs.json").exists())
        (dst / "foreign-junk").mkdir()
        snapshot_ledgers(now=t0 + 4 * 3600, src_dir=src, snap_dir=dst)
        ck("外来物/坏名目录不参与计时与清理（自愈不误删）",
           (dst / "foreign-junk").is_dir())
    finally:
        shutil.rmtree(sand, ignore_errors=True)

    # ---- W4（#208）：housekeep 动作落痕 history（非 gate 轮对元复盘可见）----
    orig_hk = (globals()["snapshot_ledgers"], globals()["quota_recover_probes"],
               globals()["reconcile_runs"], globals()["HISTORY"])
    real_subproc_run = subprocess.run
    tmp_hk = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-hk-")) / "h.jsonl"
    globals()["HISTORY"] = tmp_hk

    class _FakeCompleted:
        returncode = 0
        stdout = ""

    try:
        globals()["snapshot_ledgers"] = lambda *a, **k: "[SNAPSHOT] 账本快照 → snapshots/x（5 个文件）"
        globals()["quota_recover_probes"] = lambda *a, **k: ["QUOTA-PROBE team1 → ok（恢复 ok）"]
        globals()["reconcile_runs"] = lambda *a, **k: (2, "#901→merged、#907→merged")
        subprocess.run = lambda *a, **k: _FakeCompleted()  # type: ignore[assignment]
        buf_hk = io.StringIO()
        with contextlib.redirect_stdout(buf_hk):
            cmd_housekeep()
        rec = json.loads(tmp_hk.read_text(encoding="utf-8").splitlines()[-1])
        ck("housekeep 落痕：cmd=housekeep 含快照/探测/对账摘要（#208 W4）",
           rec["cmd"] == "housekeep" and "[SNAPSHOT]" in rec["summary"]
           and "[QUOTA] QUOTA-PROBE" in rec["summary"] and "修正 2 条" in rec["summary"])
        ck("M-1 落痕明细：汇总行携「修正 N 条（明细）」进 history（#376）",
           "修正 2 条（#901→merged、#907→merged）" in rec["summary"])
        globals()["snapshot_ledgers"] = lambda *a, **k: ""
        globals()["quota_recover_probes"] = lambda *a, **k: []
        globals()["reconcile_runs"] = lambda *a, **k: (0, "")
        tmp_hk.write_text("", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            cmd_housekeep()
        rec2 = json.loads(tmp_hk.read_text(encoding="utf-8").splitlines()[-1])
        ck("housekeep 零动作仍落痕（例行行存证=确曾执行；#208 W4）",
           rec2["cmd"] == "housekeep" and "无需修正" in rec2["summary"]
           and "无已合并分支待清" in rec2["summary"])
    finally:
        (globals()["snapshot_ledgers"], globals()["quota_recover_probes"],
         globals()["reconcile_runs"], globals()["HISTORY"]) = orig_hk
        subprocess.run = real_subproc_run  # type: ignore[assignment]
        shutil.rmtree(tmp_hk.parent, ignore_errors=True)
    # ---- H（#191→#301 增补 B/C）：三级序轮换 + 余额数据驱动 depleted（opencodego/窗口提醒退场）----
    #（编号 G 已被 #187 B1 spawn 守卫占用——rebase 到 patrol v3.5 后顺延）
    import spawn  # noqa: PLC0415 — 仅断言池名单同源（自检进程有 stdout，无 pythonw 炸点）
    ck("池序：三级序=[个人 coding-plan（GLM Coding Max）→团队 Team1（346fcdfd，251775）→"
       "按月席位 bigmodel]，opencodego/DeepSeek 已退场（#301 增补 B/C）",
       quota_state.GLM_POOLS == ["bigmodel-coding-plan",
                                 "346fcdfd-6023-4211-91fe-a2e5a6a5cdcb", "bigmodel"]
       and "opencodego" not in quota_state.GLM_POOLS
       and not hasattr(quota_state, "opencodego_window_note")
       and not hasattr(quota_state, "DEEPSEEK_KEY")
       and spawn.PROVIDER_POOL == quota_state.GLM_POOLS)
    # ---- E1/E2/E4（#195 E 卡）：T3 证据包审查卡 + 验收段剥离 + 日配额（纯函数/沙箱断言） ----
    card = spawn.build_review_prompt(
        {"title": "T", "body": "工单卡正文"}, 195, "t195-x", Path("W"), 120,
        {"id": 42, "created_at": "2026-08-30T00:00:00+08:00", "user": {"login": "u"}},
        diff_sha="ab" * 32, diff_stat="3 files changed", degraded=False)
    ck("T3 证据包审查卡：首问+SHA 绑定+回执指针+报告头+fresh（#195 E2）",
       "这份卡的前提哪里可能错" in card and ("diff-sha256: " + "ab" * 32) in card
       and "id=42" in card and "### T3 预审报告" in card and "t195-x" in card
       and "建议：REWORK" in card and "fresh" in card)
    ck("E2 验收/自检段剥离：目标保留、验收词消失（红队 A1 回声室防护）",
       "禁检词" not in spawn.strip_card_acceptance(
           "## 目标\n做 X\n## 自检\n禁检词片段\n## 元信息\nT2；")
       and "做 X" in spawn.strip_card_acceptance("## 目标\n做 X\n## 自检\n禁检词片段")
       and "元信息" in spawn.strip_card_acceptance("## 目标\n做 X\n## 验收\n禁检词\n## 元信息\nT2"))
    dg = spawn.build_review_prompt({"title": "T", "body": "b"}, 195, "b", Path("W"), 120,
                                   {"id": 1}, degraded=True)
    ck("E4 备胎降级 → 非独立审标注（#195 E4）", "非独立审" in dg)
    p195 = spawn.build_prompt({"body": "卡"}, 195, "t195-x", 100, None)
    ck("build_prompt 含 B1 三件套门+D1 SESSION-HANDOFF+C1 反证条款（#195）",
       "交付自检门" in p195 and "check_gate.py" in p195 and "build_kb_index.py --check" in p195
       and "SESSION-HANDOFF" in p195 and "已排除假设清单" in p195 and "反证尝试" in p195)
    qfile = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-q-")) / "rq.json"
    orig_qf = spawn.REVIEW_QUOTA_FILE
    spawn.REVIEW_QUOTA_FILE = qfile
    try:
        ok1 = spawn._review_quota_consume(195)          # 恒放行（#220：拦截已解除）
        repeat = all(spawn._review_quota_consume(195)   # 同单重入免计（按单观测计数沿袭）
                     for _ in range(3))  # 字面 3：不再引 spawn.REVIEW_DAILY_LIMIT（#217 后该常量可删）
        others = [spawn._review_quota_consume(n) for n in (196, 197, 198)]  # 旧额度 4 单逐单计数
        over = spawn._review_quota_consume(199)         # 旧口径第 5 单拒 → 现恒放行
        full_count = json.loads(  # 跨日重写前取：观测账面=当日已审 distinct 单数（5）
            qfile.read_text(encoding="utf-8")).get("count")
        qfile.write_text(json.dumps({"date": "2000-01-01", "count": 99},
                                    ensure_ascii=False), encoding="utf-8")
        nextday = spawn._review_quota_consume(199)      # 跨日归零 → True
    finally:
        spawn.REVIEW_QUOTA_FILE = orig_qf
        shutil.rmtree(qfile.parent, ignore_errors=True)
    ck("E4 全链审不限次（#220 恒放行）：超额仍放行、按单观测计数（账面=5）、同单重入免计、跨日归零"
       "（旧「第 5 单拒」断言自 e7a5fd0 起红——T3 实测呈报，#217 收编改不限次口径）",
       ok1 and repeat and all(others) and over and nextday and full_count == 5)

    # ---- V（#217）：版本戳可观测——末行版本行 + 首行分流协议不变（cron 按首行分流）----
    orig_hist_v = globals()["HISTORY"]
    tmp_v = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-ver-")) / "h.jsonl"
    globals()["HISTORY"] = tmp_v
    try:
        buf_v = io.StringIO()
        with contextlib.redirect_stdout(buf_v):
            _emit_gate([])
        lines_noact = buf_v.getvalue().splitlines()
        buf_v = io.StringIO()
        with contextlib.redirect_stdout(buf_v):
            _emit_gate(["X"])
        lines_act = buf_v.getvalue().splitlines()
        ck("版本行：gate 末行=`patrol vN.M · 日期 · #单` 三要素（#217），"
           "首行 NO-ACTION/ACTIONS(n): 分流协议不变",
           lines_noact[0] == "NO-ACTION" and lines_noact[-1] == version_line()
           and lines_act[0] == "ACTIONS(1):" and lines_act[-1] == version_line()
           and re.fullmatch(r"patrol v\d+\.\d+ · \d{4}-\d{2}-\d{2} · #\d+", version_line())
           is not None)
        ck("版本行：history 落痕口径不变（无动作=no-action，动作轮=原文）——元复盘事件计数依赖",
           json.loads(tmp_v.read_text(encoding="utf-8").splitlines()[0])["summary"] == "no-action"
           and json.loads(tmp_v.read_text(encoding="utf-8").splitlines()[1])["summary"] == "X")
        ck("#446 模式横幅：gate 两分支第二行恒 [MODE] 打头（当前模式+运行时长，防忘记切回）"
           "——首行 ACTIONS/NO-ACTION 分流协议不让位",
           lines_noact[1].startswith("[MODE] ") and "（自 " in lines_noact[1]
           and lines_act[1].startswith("[MODE] ") and "（自 " in lines_act[1])
    finally:
        globals()["HISTORY"] = orig_hist_v
        shutil.rmtree(tmp_v.parent, ignore_errors=True)
    # ---- #338：豁免表审计段——_waiver_audit_note 三态 + _emit_gate 注入 + 事件口径豁免 ----
    wv_tmp = Path(tempfile.mkdtemp(prefix="mb-patrol-selftest-wv-"))
    wv_f = wv_tmp / "fp-waivers.json"
    ck("338 审计段：文件缺失/空表 → 零噪音（静默惯例）",
       _waiver_audit_note(wv_tmp / "absent.json") == "")
    wv_f.write_text("{}", encoding="utf-8")
    ck("338 审计段：空 dict → 零噪音", _waiver_audit_note(wv_f) == "")
    wv_f.write_text(json.dumps(
        {"323": {"③": {"lines": ["patrol.py:L1037"], "reason": "解析术语 token 非凭据",
                       "by": "dispatcher", "ts": "2026-09-02T10:00:00"}}},
        ensure_ascii=False), encoding="utf-8")
    note_a = _waiver_audit_note(wv_f)
    ck("338/364 M-1 审计段：键清单+指纹形态（[WAIVERS] 打头+issue项键+n 计数+fp 12 位十六进制；reason 不再全文复读）",
       note_a.startswith("[WAIVERS] ") and "323③" in note_a and "n=1" in note_a
       and re.search(r"fp=[0-9a-f]{12}（", note_a) is not None
       and "解析术语" not in note_a and "patrol.py:L1037" not in note_a)
    note_a2 = _waiver_audit_note(wv_f)
    wv_f.write_text(json.dumps(
        {"323": {"③": {"lines": ["patrol.py:L1037"], "reason": "解析术语 token 非凭据",
                       "by": "dispatcher", "ts": "2026-09-02T10:00:00"}},
         "324": {"⑧": {"lines": ["*"], "reason": "r", "by": "d", "ts": "t"}}},
        ensure_ascii=False), encoding="utf-8")
    note_a3 = _waiver_audit_note(wv_f)
    ck("364 M-1 指纹确定性：同表两次 note 全同；表变（+324⑧）键清单与指纹随变",
       note_a == note_a2 and note_a3 != note_a and "323③" in note_a3
       and "324⑧" in note_a3 and "n=2" in note_a3)
    wv_f.write_text(json.dumps(
        {str(300 + i): {"③": {"lines": [f"a{i}.py:L1"], "reason": "r" * 60,
                               "by": "d", "ts": "t"}} for i in range(60)},
        ensure_ascii=False), encoding="utf-8")
    note_big = _waiver_audit_note(wv_f)
    ck("364 M-1 防膨胀：60 条表审计段 <600 字符且永无截断烂尾（改前 >900 字符截断切烂表尾证据）",
       len(note_big) < 600 and "（截断" not in note_big
       and "300③" in note_big and "359③" in note_big)
    wv_f.write_text("{broken", encoding="utf-8")
    ck("338 审计段：损坏 → INVALID 长鸣（fail-closed 已无豁免，落痕催修复）",
       _waiver_audit_note(wv_f).startswith("[WAIVERS] INVALID"))
    orig_hist_w = globals()["HISTORY"]
    orig_wv = globals()["FP_WAIVERS"]
    globals()["HISTORY"] = wv_tmp / "h.jsonl"
    globals()["FP_WAIVERS"] = wv_f
    try:
        wv_f.write_text(json.dumps(
            {"323": {"③": {"lines": ["patrol.py:L1037"], "reason": "解析术语",
                           "by": "dispatcher", "ts": "2026-09-02T10:00:00"}}},
            ensure_ascii=False), encoding="utf-8")
        buf_w = io.StringIO()
        with contextlib.redirect_stdout(buf_w):
            _emit_gate([])
        rec_w = json.loads(
            globals()["HISTORY"].read_text(encoding="utf-8").splitlines()[0])
        ck("338 gate 注入：表非空 → summary 头部 [WAIVERS] 全量段；首行 NO-ACTION 协议不变",
           rec_w["summary"].startswith("[WAIVERS] ")
           and rec_w["summary"].endswith("; no-action")
           and buf_w.getvalue().splitlines()[0] == "NO-ACTION"
           and rec_w["summary"].endswith("; no-action"))
        ck("338 事件口径：[WAIVERS] 打头轮不计复盘事件（随批入 HOUSEKEEP_LEAD_TAGS）",
           _is_action_rec(rec_w) is False and "[WAIVERS]" in HOUSEKEEP_LEAD_TAGS)
        buf_w = io.StringIO()
        with contextlib.redirect_stdout(buf_w):
            _emit_gate(["X"])
        rec_w2 = json.loads(
            globals()["HISTORY"].read_text(encoding="utf-8").splitlines()[1])
        ck("338 事件口径：动作轮照计事件（审计段不掩盖真动作）",
           _is_action_rec(rec_w2) is True and rec_w2["summary"].endswith("; X"))
    finally:
        globals()["HISTORY"] = orig_hist_w
        globals()["FP_WAIVERS"] = orig_wv
        shutil.rmtree(wv_tmp, ignore_errors=True)
    ck("latest_receipt：跳过预检/预审评论取回执（#195 A1）",
       (spawn.latest_receipt([
            {"id": 1, "body": "### 巡检预检（自动）\n工单 #195 …"},
            {"id": 2, "body": "### T3 预审报告\n建议 ACCEPT"},
            {"id": 3, "body": "## 工单 #195 交付回执\n三件套"}]) or {}).get("id") == 3
       and spawn.latest_receipt([{"id": 1, "body": "普通进展汇报"}]) is None)
    bal_out = {"pool": "bigmodel-coding-plan", "kind": "quota_limit", "tokens_pct": 100,
               "next_reset": "08-31 11:30"}
    saved_bal = quota_state.fetch_balance
    saved_path = quota_state.PATH
    tmp_state = Path(tempfile.mkdtemp(prefix="patrol-selftest-")) / "quota-state.json"
    quota_state.PATH = tmp_state
    try:
        quota_state.fetch_balance = lambda p, **kw: dict(bal_out, pool=p)  # type: ignore[assignment]
        e = quota_state.record_balance(quota_state.fetch_balance("bigmodel-coding-plan"))
        ck("余额数据驱动：quota/limit pct=100 → depleted 且 last_balance 入账本",
           e["state"] == "depleted" and e["last_balance"]["tokens_pct"] == 100
           and quota_state.state_of("bigmodel-coding-plan") == "depleted")
        bal_out["tokens_pct"] = 40
        e = quota_state.record_balance(quota_state.fetch_balance("bigmodel-coding-plan"))
        ck("余额数据驱动：pct=40 → 恢复 ok、consec 清零、探测排程清空（t593 加强：恢复即清 depleted+due）",
           e["state"] == "ok" and e["consec_429"] == 0
           and e["recover_probe_due"] == "")
        bal_out["kind"] = "none"
        bal_out.pop("tokens_pct", None)
        quota_state.record_429(pool_sub)
        e = quota_state.record_balance(quota_state.fetch_balance(pool_sub))
        ck("kind=none（无余额接口）→ 不改状态（429 depleted 保持）",
           e["state"] == "depleted" and e["last_balance"]["kind"] == "none")
        # ---- #246：端点异常 fail-closed——http_4xx/5xx/不可达 → unstable，探测恢复回队 ----
        e = quota_state.record_probe("opencodego", "http_404", 404)
        ck("#246 探测 404 → unstable（旧口径只记诊断不改态=整夜 state=ok 漏判根源）",
           e["state"] == "unstable" and e["last_probe"]["verdict"] == "http_404"
           and e["last_fail"] and e["recover_probe_due"])
        # ---- t281 F2：unstable 探测失败指数退避续期（30→60→120→240min 封顶），
        #      恢复 ok 清零回常——旧口径失败不重排，opencodego http_404 实测 8.7h 连探 25 次
        def _f2_delay(ent: dict) -> float:
            base = _parse_local_ts(ent["last_fail"]) or 0.0
            due = _parse_local_ts(ent["recover_probe_due"]) or 0.0
            return due - base

        fp = "pool-t281f2"
        e1 = quota_state.record_probe(fp, "http_404", 404)
        e2 = quota_state.record_probe(fp, "http_404", 404)
        e3 = quota_state.record_probe(fp, "unreachable")
        e4 = quota_state.record_probe(fp, "http_503", 503)
        e5 = quota_state.record_probe(fp, "http_404", 404)
        ck("F2 指数退避：连续失败续期间隔 30→60→120→240min，第 5 次封顶不再翻倍（consec_fail 递增）",
           e5["consec_fail"] == 5
           and abs(_f2_delay(e1) - 1800) <= 5 and abs(_f2_delay(e2) - 3600) <= 5
           and abs(_f2_delay(e3) - 7200) <= 5 and abs(_f2_delay(e4) - 14400) <= 5
           and abs(_f2_delay(e5) - 14400) <= 5)
        eok = quota_state.record_ok(fp)
        ck("F2 恢复清零：探测 200 → consec_fail 归零、排程清空（下次端点异常从 30min 重走）",
           eok["consec_fail"] == 0 and eok["recover_probe_due"] == ""
           and eok["state"] == "ok")
        ck("#246 探测 5xx/不可达同判端点异常；429/401/auth_failed 不在列",
           quota_state.is_endpoint_fail("http_503") and quota_state.is_endpoint_fail("http_403")
           and quota_state.is_endpoint_fail("unreachable")
           and not quota_state.is_endpoint_fail("rate_limited")
           and not quota_state.is_endpoint_fail("auth_failed"))
        e = quota_state.record_probe("opencodego", "auth_failed", 401)
        ck("#246 auth_failed 不改态（凭据问题≠端点不稳；既有 unstable 不被鉴权失败洗白）",
           e["state"] == "unstable")
        due_st = {"bigmodel": {"state": "unstable", "recover_probe_due": fmt(t0 - 60)}}
        ck("#246 unstable 池到期进半窗恢复探测名单（探测 200 即回队）",
           quota_state.due_probe_pools(due_st, now=t0) == ["bigmodel"]
           and "bigmodel" not in quota_state.due_probe_pools(
               {"bigmodel": {"state": "unstable",
                             "recover_probe_due": fmt(t0 + 1800)}}, now=t0))
        # ---- #573 M-1 + #593：depleted 探测排程按余额重置时刻对表；余额轮询 due
        #      单调不推迟 ----（旧口径 due 仅空时设一次、过期永不续期——生产窗
        #   2026-09-07 21:35→09-08 10:45 实测两 depleted 池 due 停 09-07 08:07:42
        #   过期 26h，35/35 个 housekeep 轮各携双池 QUOTA-PROBE 空探行；#593 再修
        #   M-1 首版「每次判定都续期」被 5min 余额轮询无限推迟：record_balance 复写
        #   覆盖 429 半窗+同值重算永不到期、跨年刚过去形态误 24h。本段用真实时钟
        #   就近取 next_reset，期望值按字符串重新解析出的 epoch 对表——"MM-DD HH:MM"
        #   截断秒须计入公差）
        now_m1 = time.time()
        nr_near = time.strftime("%m-%d %H:%M", time.localtime(now_m1 + 600))
        ep_near = time.mktime(time.strptime(
            f"{time.localtime(now_m1).tm_year}-{nr_near}", "%Y-%m-%d %H:%M"))
        bal_out["kind"] = "quota_limit"
        bal_out["tokens_pct"] = 100
        bal_out["next_reset"] = nr_near
        e = quota_state.record_balance(quota_state.fetch_balance("bigmodel-coding-plan"))
        due1 = _parse_local_ts(e["recover_probe_due"]) or 0.0
        ck("M-1 余额 depleted 首判：due=next_reset+5min（重置前不再每 housekeep 空探）",
           e["state"] == "depleted" and abs(due1 - (ep_near + 300)) <= 10)
        # t593 P1：相同余额每 5min 轮询重复入账不得推迟——due 保持首判值、到点仍进名单
        quota_state.record_balance(quota_state.fetch_balance("bigmodel-coding-plan"))
        quota_state.record_balance(quota_state.fetch_balance("bigmodel-coding-plan"))
        e = quota_state.entry(quota_state.load_state(), "bigmodel-coding-plan")
        due1b = _parse_local_ts(e["recover_probe_due"]) or 0.0
        ck("t593 同余额轮询复写不推迟：复写 ×2 后 due 仍=首判 next_reset+5min、到点进名单",
           abs(due1b - due1) <= 10
           and "bigmodel-coding-plan" in quota_state.due_probe_pools(
               quota_state.load_state(), now=ep_near + 300 + 10))
        # t593 P1：record_429 排下的 30min 半窗不被余额复写推迟（不被远期 reset 改 24h）
        t_429 = time.time()
        quota_state.record_429("pool-t593-429")
        quota_state.record_balance(
            {"pool": "pool-t593-429", "kind": "quota_limit", "tokens_pct": 100,
             "next_reset": time.strftime("%m-%d %H:%M",
                                         time.localtime(t_429 + 40 * 86400))})
        e = quota_state.entry(quota_state.load_state(), "pool-t593-429")
        due_429 = _parse_local_ts(e["recover_probe_due"]) or 0.0
        ck("t593 record_429→record_balance：余额复写保留 429 半窗 30min（不被改 24h）",
           e["state"] == "depleted" and abs(due_429 - (t_429 + 1800)) <= 10)
        # t593：24h 封顶形态同值轮询同样不推迟（M-1 首版每 5min 重算=永不到期缺口）
        t_far = time.time()
        nr_cap = time.strftime("%m-%d %H:%M", time.localtime(t_far + 40 * 86400))
        e = quota_state.record_balance({"pool": "pool-t593-cap", "kind": "quota_limit",
                                        "tokens_pct": 100, "next_reset": nr_cap})
        due_cap = _parse_local_ts(e["recover_probe_due"]) or 0.0
        ck("M-1 重置 >24h 封顶按日探（保提前买额/恢复 ≤24h 可见）",
           e["state"] == "depleted" and abs(due_cap - (t_far + 86400)) <= 10)
        quota_state.record_balance({"pool": "pool-t593-cap", "kind": "quota_limit",
                                    "tokens_pct": 100, "next_reset": nr_cap})
        e = quota_state.entry(quota_state.load_state(), "pool-t593-cap")
        due_cap2 = _parse_local_ts(e["recover_probe_due"]) or 0.0
        ck("t593 远期 reset 同值轮询不推迟：due 保持首轮 now+24h（到 24h 仍进 due）",
           abs(due_cap2 - due_cap) <= 10)
        # t593：真正探测路径 record_probe 才是唯一续期点——探测续期后再轮询仍不推迟
        t_p = time.time()
        e = quota_state.record_probe("pool-t593-cap", "depleted",
                                     extra={"balance": {"kind": "quota_limit",
                                                        "tokens_pct": 100,
                                                        "next_reset": nr_cap}})
        due_p = _parse_local_ts(e["recover_probe_due"]) or 0.0
        ck("t593 真正探测续期：record_probe depleted 重排 now+24h（唯一推迟点）",
           e["state"] == "depleted" and abs(due_p - (t_p + 86400)) <= 10)
        quota_state.record_balance({"pool": "pool-t593-cap", "kind": "quota_limit",
                                    "tokens_pct": 100, "next_reset": nr_cap})
        e = quota_state.entry(quota_state.load_state(), "pool-t593-cap")
        due_p2 = _parse_local_ts(e["recover_probe_due"]) or 0.0
        ck("t593 探测续期不被余额轮询推迟：同值复写 due 不变（直至下次真正探测）",
           abs(due_p2 - due_p) <= 10)
        # t593：缺 next_reset 回退 30min 只在首判（无既有 due）生效——已排更早 due
        # 不被 fail-open 回退值覆盖推迟
        t_nr = time.time()
        e = quota_state.record_balance({"pool": "pool-t593-noreset", "kind": "quota_limit",
                                        "tokens_pct": 100})
        due_nr = _parse_local_ts(e["recover_probe_due"]) or 0.0
        ck("M-1 无 next_reset 回退半窗 30min（fail-open 零行为回归）",
           e["state"] == "depleted" and abs(due_nr - (t_nr + 1800)) <= 10)
        quota_state.record_balance(quota_state.fetch_balance("bigmodel-coding-plan"))
        e = quota_state.entry(quota_state.load_state(), "bigmodel-coding-plan")
        due4 = _parse_local_ts(e["recover_probe_due"]) or 0.0
        ck("t593 缺 next_reset 回退值不覆盖既有更早 due（半窗只兜首判）",
           e["state"] == "depleted" and abs(due4 - due1b) <= 10)
        e = quota_state.record_probe(pool_sub, "depleted", 504,
                                     extra={"balance": {"kind": "quota_limit",
                                                        "tokens_pct": 100,
                                                        "next_reset": nr_near}})
        due5 = _parse_local_ts(e["recover_probe_due"]) or 0.0
        ck("M-1 探测 depleted 同源对表：extra.balance.next_reset+5min",
           e["state"] == "depleted" and abs(due5 - (ep_near + 300)) <= 10)
        ck("M-1 到期名单联动：due 未到不进 due_probe_pools、到点即进（零到期零噪音闭环）",
           quota_state.due_probe_pools(quota_state.load_state(), now=now_m1 + 60) == []
           and {"bigmodel-coding-plan", pool_sub}
           <= set(quota_state.due_probe_pools(quota_state.load_state(),
                                              now=ep_near + 300 + 10)))
        # t593 P2：跨年边界——无年份 "MM-DD HH:MM" 就近年推断取 ≥now-1d 最近解释
        # （时钟经 now_ep 注入，不动系统时钟）
        jan1 = time.mktime(time.strptime("2027-01-01 00:01", "%Y-%m-%d %H:%M"))
        due_past = _parse_local_ts(quota_state._depleted_probe_due(
            "12-31 23:55", now_ep=jan1)) or 0.0
        ck("t593 跨年 Jan1→Dec31 刚过去：去年 12-31 23:55 不被同年误读远未来（5min 下限非 24h）",
           abs(due_past - (jan1 + 300)) <= 10)
        dec31 = time.mktime(time.strptime("2026-12-31 23:59", "%Y-%m-%d %H:%M"))
        due_fut = _parse_local_ts(quota_state._depleted_probe_due(
            "01-01 00:05", now_ep=dec31)) or 0.0
        ck("t593 跨年 Dec31→Jan1 未来：明年 01-01 00:05 就近解释（due=reset+5min 非 24h）",
           abs(due_fut - (dec31 + 660)) <= 10)
        # t593：真实 quota_recover_probes 连续两轮 1→0——首轮探测经 record_probe
        # 续期 due，次轮零到期零探测（「仅空时设一次」35/35 轮空探与「轮询无限
        # 推迟」两条旧路径的共同回归门）
        quota_state.record_balance({"pool": "bigmodel", "kind": "quota_limit",
                                    "tokens_pct": 100})   # depleted，due=now+30min
        st_rp = quota_state.load_state()
        st_rp["bigmodel"] = {**quota_state.entry(st_rp, "bigmodel"),
                             "recover_probe_due": fmt(t0 - 60)}   # 强制到期
        quota_state.save_state(st_rp)

        def _rp_probe(p: str) -> str:
            quota_state.record_probe(p, "depleted")   # 同 probe_pool 落账续期行为
            return "depleted"

        n1 = len(quota_recover_probes(probe_fn=_rp_probe, now=time.time()))
        n2 = len(quota_recover_probes(probe_fn=_rp_probe, now=time.time()))
        ck("t593 真实 quota_recover_probes 连续两轮 1→0：首轮探测续期后次轮零到期零探测",
           n1 == 1 and n2 == 0)
        st_rp = quota_state.load_state()
        st_rp.pop("bigmodel", None)   # 复原名册池现场（后续锚按无条目/ok 语义断言）
        quota_state.save_state(st_rp)
        e = quota_state.record_output("bigmodel", now_ep=t0)
        ck("#246 新鲜输出迹象翻案 unstable → ok（端点能出活=最强反证，不设半窗）",
           e["state"] == "ok" and e["consec_429"] == 0 and e["recover_probe_due"] == "")
        urg, nor = quota_state.quota_gate_actions({
            "bigmodel": {"state": "unstable", "last_fail": fmt(t0 - 60),
                         "last_probe": {"verdict": "http_502"}}})
        ck("#246 gate：unstable 单列 🟠 POOL-UNSTABLE 行（不污染 QUOTA-DEPLETED 语义）",
           not urg and len(nor) == 1 and "POOL-UNSTABLE" in nor[0]
           and "BigModel API" in nor[0] and "http_502" in nor[0])
        # ---- #256 W-A：池异常回声复读压缩（gate 🟠 行归一化键 + housekeep 退避连计）----
        # （t300 I-3 起缺省读真实 quota_state 判长鸣降频——本段各用例注入 state={}/
        #   echo_state={} 走 legacy 路径，长鸣降频独立成段断言）
        pool_full = ("🟠 POOL-UNSTABLE: opencodego（GLM Flash 优先+DeepSeek 备胎） "
                     "端点异常（probe http_404@02:27）——spawn 已自动避开，半窗探测恢复后自动回队")
        ck("W-A 🟠 首见全文",
           _pool_unstable_echo(pool_full, prev_summaries=[], state={}) == pool_full)
        comp = _pool_unstable_echo(
            pool_full.replace("@02:27", "@03:27"),
            prev_summaries=[f"DEAD-CHECK x; {pool_full}", pool_full], state={})
        ck("W-A 🟠 复读压缩：丢静态标签括注+建议尾、保新鲜 probe 判定@时刻、连计 ×3",
           comp == "🟠 POOL-UNSTABLE: opencodego 仍端点异常"
                   "（probe http_404@03:27，已连续 3 轮；恢复时全行播报）")
        ck("W-A 🟠 压缩行回喂自键不断档（短键=全文/压缩行均含，W-B 自压缩缺陷预防）",
           "已连续 4 轮" in _pool_unstable_echo(
               pool_full.replace("@02:27", "@04:27"),
               prev_summaries=[comp, f"X; {pool_full}", pool_full], state={}))
        ck("W-A 🟠 断档归零（中间一轮无此行 → 重新全文首报）",
           _pool_unstable_echo(pool_full, prev_summaries=[pool_full, "OTHER"],
                               state={}) == pool_full)
        _rhe = globals()["_read_history_entries"]
        try:  # 缺省扫描 gate 同源：housekeep 轮交错不断档（_hold_echo 同款守卫）
            globals()["_read_history_entries"] = lambda: [
                ("t1", {"cmd": "gate", "summary": pool_full}),
                ("t2", {"cmd": "gate", "summary": f"X; {pool_full}"}),
                ("t3", {"cmd": "housekeep",
                        "summary": "[QUOTA] QUOTA-PROBE opencodego → http_404（仍端点异常，探测退避续期）"})]
            ck("W-A 🟠 缺省扫描 gate 同源：housekeep 轮交错不断档（混扫此场景退化全文）",
               "已连续 3 轮" in _pool_unstable_echo(pool_full, state={}))
        finally:
            globals()["_read_history_entries"] = _rhe
        ck("W-A 非 🟠 行原样透传（fail-open）",
           _pool_unstable_echo("QUOTA-DEPLETED: 池耗尽 [x]", prev_summaries=[], state={}) ==
           "QUOTA-DEPLETED: 池耗尽 [x]")
        # ---- #300 I-3：长鸣降频（>6h 后每 3h 重播，真实时长行，静默窗整行缺席）----
        st_q = {"opencodego": {"state": "unstable", "consec_fail": 40,
                               "last_fail": fmt(t0 - 7 * 3600)}}  # 已持续 7h
        echo1 = _pool_unstable_echo(pool_full.replace("@02:27", "@05:27"),
                                    prev_summaries=[], state=st_q, now=t0)
        ck("I-3 长鸣首播：真实时长行（已长鸣 7.0h+降频口径），echo 基准落注入态",
           echo1 == "🟠 POOL-UNSTABLE: opencodego 仍端点异常"
                    "（probe http_404@05:27，已长鸣 7.0h，降频每 3h 重播；恢复时全行播报）"
           and "last_unstable_echo" in st_q["opencodego"])
        echo2 = _pool_unstable_echo(pool_full.replace("@02:27", "@06:27"),
                                    prev_summaries=[], state=st_q, now=t0 + 3600)
        ck("I-3 长鸣静默窗（<3h）：整行缺席（返回空串，由组合器过滤）",
           echo2 == "")
        echo3 = _pool_unstable_echo(pool_full.replace("@02:27", "@08:27"),
                                    prev_summaries=[], state=st_q, now=t0 + 3 * 3600)
        ck("I-3 长鸣到期重播（≥3h）：行回归且时长随时钟增长（8.0h）、基准刷新",
           "已长鸣 10.0h" in echo3 and "降频每 3h 重播" in echo3
           and st_q["opencodego"]["last_unstable_echo"] == fmt(t0 + 3 * 3600))
        st_fresh = {"opencodego": {"state": "unstable", "consec_fail": 2,
                                   "last_fail": fmt(t0 - 2 * 3600),
                                   "last_unstable_echo": fmt(t0 - 1 * 3600)}}
        ck("I-3 未满 6h 不降频：legacy 连计压缩路径不变（短鸣期每轮在场）",
           "已连续" in _pool_unstable_echo(pool_full.replace("@02:27", "@08:27"),
                                           prev_summaries=[pool_full],
                                           state=st_fresh, now=t0))
        ck("I-3 无态池 fail-open：查不到 last_fail 静默不降频（走 legacy）",
           _pool_unstable_echo(pool_full, prev_summaries=[], state={}, now=t0) == pool_full)
        st_other = {"bigmodel-coding-plan": {"state": "unstable",
                                             "last_fail": fmt(t0 - 9 * 3600)}}
        ck("I-3 池隔离：他池长鸣不误伤本行（本池无 last_fail → legacy 全文）",
           _pool_unstable_echo(
               pool_full.replace("（GLM Flash 优先+DeepSeek 备胎）", ""),
               prev_summaries=[], state=st_other, now=t0).endswith("半窗探测恢复后自动回队"))
        ck("I-3 池名→规范键映射：canon 直映命中在册池",
           _unstable_pool_key("opencodego") == "opencodego")
        # ---- #265 W-A2：gate 🟠 normal 行组合序回归锁死（行恒在场）----
        ck("W-A2 首见全文+零后缀（组合器不吞行）",
           _gate_quota_normal([pool_full], prev_summaries=[], echo_prev=[],
                              echo_state={}) == [pool_full])
        gq = _gate_quota_normal([pool_full.replace("@02:27", "@03:27")],
                                prev_summaries=[pool_full],
                                echo_prev=[pool_full], echo_state={})
        ck("W-A2 复读：压缩行整行在场（v3.13 旧组合序此场景恒返 ''→🟠 整行丢弃）",
           len(gq) == 1 and gq[0].startswith("🟠 POOL-UNSTABLE: opencodego 仍端点异常")
           and "已连续 2 轮" in gq[0])
        ck("W-A2 断档归零：echo 连计断档回全文（行仍在场）",
           _gate_quota_normal([pool_full], prev_summaries=["OTHER"],
                              echo_prev=[pool_full, "OTHER"],
                              echo_state={}) == [pool_full])
        ck("I-3 组合器静默窗过滤：长鸣 <3h → 返回空表（不留空段，ACTIONS 计数随行数走）",
           _gate_quota_normal([pool_full.replace("@02:27", "@06:27")],
                              prev_summaries=[], echo_prev=[],
                              echo_state=st_q, now=t0 + 3600) == [])
        # ---- #569 M-1：QUOTA-DEPLETED normal 行复读收窄（W-A 同机制第七次推广）----
        qde_full = ("QUOTA-DEPLETED: 池耗尽 [BigModel（GLM 主力） 429@20:22(连0次); "
                    "Team1（346fcdfd） 429@19:10(连0次)]——spawn 已自动避开，"
                    "housekeep 半窗探测恢复")
        ck("#569 M-1 QUOTA 首见全文（无前历→原样，不收窄）",
           _quota_depleted_echo(qde_full, prev_summaries=[]) == qde_full)
        qde_comp = _quota_depleted_echo(qde_full, prev_summaries=[qde_full])
        ck("#569 M-1 QUOTA 复读收窄：丢静态池详情括注+建议尾、保短键+连计+恢复播报语",
           qde_comp == "QUOTA-DEPLETED: 池耗尽（同上轮，已连续 2 轮；恢复时全行播报）")
        ck("#569 M-1 QUOTA 收窄形回喂自键不断档（短键=全文/收窄形均含，W-B 缺陷预防）",
           "已连续 3 轮" in _quota_depleted_echo(qde_full, prev_summaries=[qde_comp, qde_full]))
        ck("#569 M-1 QUOTA 断档归零（中间一轮无此行 → 重新全文首报）",
           _quota_depleted_echo(qde_full, prev_summaries=[qde_full, "OTHER"]) == qde_full)
        ck("#569 M-1 QUOTA 收窄形内嵌 ECHO_REPEAT_MARK（纯复读轮 evt=False 判定零变化）",
           any(m in qde_comp for m in ECHO_REPEAT_MARKS))
        ck("#569 M-1 非 QUOTA-DEPLETED 行原样透传（fail-open；🔴 urgent 全池行不收窄）",
           _quota_depleted_echo("🔴 QUOTA-DEPLETED: 全部 GLM 池额度耗尽 [x]——派单将失败",
                                prev_summaries=[qde_full]) ==
           "🔴 QUOTA-DEPLETED: 全部 GLM 池额度耗尽 [x]——派单将失败")
        ck("#569 M-1 组合器 QUOTA 复读输出收窄形（收窄后逐字后缀恒空不叠加）",
           _gate_quota_normal(
               [qde_full], prev_summaries=[qde_full], echo_prev=[qde_full],
               echo_state={}) == ["QUOTA-DEPLETED: 池耗尽（同上轮，已连续 2 轮；恢复时全行播报）"])
        ck("#569 M-1 组合器 QUOTA 首见输出全文（无前历零后缀——W5 后缀通路对 quota 行由收窄形接管）",
           _gate_quota_normal([qde_full], prev_summaries=["OTHER"],
                              echo_prev=[], echo_state={}) == [qde_full])
        # QUOTA-PROBE 压缩键要求标签以池 id 开头（原 opencodego「id（标签）」先例形）——
        # 生产展示名不以 id 开头的池恒全文无此路径；本块给 bigmodel 打 id 前缀夹具标签
        # 复现压缩回归（生产 POOL_LABELS 不动）
        saved_labels = quota_state.POOL_LABELS
        quota_state.POOL_LABELS = {**saved_labels, "bigmodel": "bigmodel（按月团队席位）"}
        probes = quota_recover_probes(probe_fn=lambda p: "http_404",
                                      state={"bigmodel": {"state": "unstable",
                                                          "recover_probe_due": fmt(t0 - 60)}},
                                      now=t0, prev_summaries=[])
        ck("W-A 退避首见全文（标签括注+原文案）",
           probes == ["QUOTA-PROBE bigmodel（按月团队席位） → "
                      "http_404（仍端点异常，探测退避续期）"])
        prev_probe = probes[0]
        probes = quota_recover_probes(
            probe_fn=lambda p: "http_404",
            state={"bigmodel": {"state": "unstable", "recover_probe_due": fmt(t0 - 60)}},
            now=t0, prev_summaries=[f"[RECONCILE] x; [QUOTA] {prev_probe}", prev_probe])
        ck("W-A 退避复读压缩（第 3 次退避续期，丢标签括注）",
           probes == ["QUOTA-PROBE bigmodel → http_404（第 3 次退避续期）"])
        probes = quota_recover_probes(
            probe_fn=lambda p: "unreachable",
            state={"bigmodel": {"state": "unstable", "recover_probe_due": fmt(t0 - 60)}},
            now=t0, prev_summaries=[prev_probe])
        ck("W-A verdict 翻转（http_404→unreachable）仍算同态连计",
           probes == ["QUOTA-PROBE bigmodel → unreachable（第 2 次退避续期）"])
        probes = quota_recover_probes(
            probe_fn=lambda p: "ok",
            state={"bigmodel": {"state": "unstable", "recover_probe_due": fmt(t0 - 60)}},
            now=t0, prev_summaries=[prev_probe, prev_probe])
        ck("W-A 恢复 ok 恒全文（状态变化不压缩）",
           probes == ["QUOTA-PROBE bigmodel（按月团队席位） → ok（恢复 ok）"])
        # ---- #300 I-4：第 N 计数有状态化（consec_fail/consec_429 主路径）----
        probes = quota_recover_probes(
            probe_fn=lambda p: "http_404",
            state={"bigmodel": {"state": "unstable", "consec_fail": 7,
                                "recover_probe_due": fmt(t0 - 60)}},
            now=t0, prev_summaries=[])
        ck("I-4 有状态计数：consec_fail=7（含本轮，record_probe 先递增）→ 第 7 次",
           probes == ["QUOTA-PROBE bigmodel → http_404（第 7 次退避续期）"])
        probes = quota_recover_probes(
            probe_fn=lambda p: "http_404",
            state={"bigmodel": {"state": "unstable", "consec_fail": 1,
                                "recover_probe_due": fmt(t0 - 60)}},
            now=t0, prev_summaries=[])
        ck("I-4 计数 <2 回退滑窗：prev 空 → 首见全文（边界不跳号）",
           probes == ["QUOTA-PROBE bigmodel（按月团队席位） → "
                      "http_404（仍端点异常，探测退避续期）"])
        quota_state.POOL_LABELS = saved_labels   # 夹具标签还原（生产 POOL_LABELS 不动）
        probes = quota_recover_probes(
            probe_fn=lambda p: "rate_limited",
            state={"bigmodel-coding-plan": {"state": "depleted", "consec_429": 3,
                                            "recover_probe_due": fmt(t0 - 60)}},
            now=t0, prev_summaries=[])
        ck("I-4 429 链用 consec_429：=3（含本轮）→ 第 3 次",
           probes == ["QUOTA-PROBE bigmodel-coding-plan → rate_limited（第 3 次退避续期）"])
        # ---- #305 J-1：SPAWN-DEFERRED 复读压缩（键连计，集合变化回全文）----
        # #718 M-2：键改短指纹（改前键=全映射段，压缩行被迫逐字复读全列表——
        # 2026-09-13 窗 11:06→12:20 五连实证，单行 ~500 字符×5 轮）
        full_def = _deferred_action({"303": "280"})
        ck("J-1 空映射返回空串（gate 侧 if blocked 已挡，双保险）",
           _deferred_echo({}, prev_summaries=[]) == "")
        ck("J-1 首见全文（#227 W-E 口径+#718 M-2 尾注内嵌指纹，冻结值）",
           _deferred_echo({"303": "280"}, prev_summaries=[]) == full_def
           and full_def == "SPAWN-DEFERRED: #303←前置#280——前置未合入，不广告不补席"
                           "（合入后自动回到 SPAWN-READY，键88633bb3）")
        comp_def = _deferred_echo({"303": "280"}, prev_summaries=[full_def])
        ck("J-1 复读压缩：短键+连计（丢全映射与静态尾注，计数含本轮）",
           comp_def == "SPAWN-DEFERRED: 1 项前置映射（同首轮，键88633bb3，"
                       "已连续复读 2 轮；前置合入后自动回 SPAWN-READY）")
        ck("M-2 压缩行不复读全映射（浪费本体切除）且保留 ECHO 前缀+（同首轮，固定语"
           "（#405 M-2 evt 静默依凭）",
           "#303←前置#280" not in comp_def
           and comp_def.startswith("SPAWN-DEFERRED:")
           and "（同首轮，" in comp_def)
        ck("J-1 压缩自连计不断档（键模式——对照 _hold_echo 全文匹配的交替全文）",
           "已连续复读 3 轮" in _deferred_echo({"303": "280"},
                                               prev_summaries=[full_def, comp_def]))
        ck("J-1 前置集合变化 → 新键首见全文（前置合入移出/新单进队同型）",
           _deferred_echo({"303": "280", "306": "280"},
                          prev_summaries=[full_def, comp_def]) == _deferred_action(
                              {"303": "280", "306": "280"})
           and "SPAWN-DEFERRED: #303←前置#280、#306←前置#280——" in _deferred_echo(
               {"303": "280", "306": "280"},
               prev_summaries=[full_def, comp_def])
           and "键a93b62f8" in _deferred_echo({"303": "280", "306": "280"},
                                              prev_summaries=[]))
        # ---- #351 W4：连计窗口先滤后切（gate/housekeep 1:1 交错饱和修复）----
        _rhe351 = globals()["_read_history_entries"]
        _key351 = ("SPAWN-DEFERRED: #303←前置#280——前置未合入，不广告不补席"
                   "（合入后自动回到 SPAWN-READY，键88633bb3）")
        _fake351 = []
        for _i in range(60):  # 60 物理行 1:1 交错 → 旧口径 [-50:] 先切后滤窗内仅 ~25 gate 轮
            _fake351.append((f"t{_i}", {"cmd": "gate" if _i % 2 == 0 else "housekeep",
                                        "summary": _key351 if _i % 2 == 0 else "[RECONCILE] x"}))
        try:
            globals()["_read_history_entries"] = lambda: list(_fake351)
            ck("W4 连计窗先滤后切：60 行 1:1 交错下 30 gate 轮全连计（旧口径饱和于 26）",
               "已连续复读 31 轮" in _deferred_echo({"303": "280"}))
            globals()["_read_history_entries"] = lambda: [
                ("t1", {"cmd": "gate", "summary": _key351}),
                ("t2", {"cmd": "housekeep", "summary": "[SNAPSHOT] x"})]
            ck("W4 helper 单元：housekeep 轮不计入 gate 连计（1 gate 轮 → 计数 2）",
               "已连续复读 2 轮" in _deferred_echo({"303": "280"}))
        finally:
            globals()["_read_history_entries"] = _rhe351
        # ---- #358 M-1：连计去截尾（[-50:] 上限在长挂卡+双轨 gate 下再度饱和）----
        _rhe358 = globals()["_read_history_entries"]
        _key358 = ("SPAWN-DEFERRED: #303←前置#280——前置未合入，不广告不补席"
                   "（合入后自动回到 SPAWN-READY，键88633bb3）")
        _fake358 = []
        for _i in range(120):  # 120 物理行 1:1 交错 → 60 gate 轮全同键；
            # v3.32 显式 [-50:] 截尾下第 17 窗实测饱和于 51 轮（真值 59/60）
            _fake358.append((f"t{_i}", {"cmd": "gate" if _i % 2 == 0 else "housekeep",
                                        "summary": _key358 if _i % 2 == 0 else "[RECONCILE] x"}))
        try:
            globals()["_read_history_entries"] = lambda: list(_fake358)
            ck("M-1 连计去截尾：120 行交错 60 gate 轮真值 61 全显（v3.32 截尾饱和于 51）",
               "已连续复读 61 轮" in _deferred_echo({"303": "280"}))
            ck("M-1 显式 limit 截尾语义保留：limit=50 → 恰返回 50 条",
               len(_recent_gate_summaries(limit=50)) == 50)
        finally:
            globals()["_read_history_entries"] = _rhe358
        # ---- #358 M-2：挂卡时长可见（首见 ts 距今小时数随压缩行携带）----
        _age358 = [
            ("{\"ts\": \"2026-09-02 08:26:00\"}",
             {"ts": "2026-09-02 08:26:00", "cmd": "gate",
              "summary": "SPAWN-GATED #303（第十七窗实测键）"}),
            ("{\"ts\": \"2026-09-02 17:26:00\"}",
             {"ts": "2026-09-02 17:26:00", "cmd": "gate",
              "summary": "SPAWN-GATED #306（键变后新键）"})]
        try:
            globals()["_read_history_entries"] = lambda: list(_age358)
            _now358 = _parse_local_ts("2026-09-02 19:26:00")
            ck("M-2 挂卡时长：键首见 08:26 → now 19:26 = 11.0h",
               _gate_key_first_age_hours("SPAWN-GATED #303", now=_now358) == 11.0)
            ck("M-2 键变重计：新键 #306 首见 17:26 → 同 now 下 2.0h",
               _gate_key_first_age_hours("SPAWN-GATED #306", now=_now358) == 2.0)
            globals()["_read_history_entries"] = lambda: [
                ("bad-ts", {"cmd": "gate", "summary": "SPAWN-GATED #303 x"})]
            ck("M-2 首见行 ts 解析失败 → None（段省略不阻断）",
               _gate_key_first_age_hours("SPAWN-GATED #303", now=_now358) is None)
            ck("M-2 键从未出现 → None",
               _gate_key_first_age_hours("SPAWN-GATED #999", now=_now358) is None)
        finally:
            globals()["_read_history_entries"] = _rhe358
        # ---- #305 J-2：DEPLOY-STALE 部署漂移（sha 注入式，零触网零 git）----
        ck("J-2 sha 一致 → 静默（生产已同步）",
           _dsc_orig(fetch_main_sha=lambda: "abc1234def",
                              head_sha="abc1234def", prev_summaries=[]) == "")
        ck("J-2 sha 缺失（HEAD 取不到）→ 静默",
           _dsc_orig(fetch_main_sha=lambda: "abc1234def",
                              head_sha="", prev_summaries=[]) == "")
        ds1 = _dsc_orig(fetch_main_sha=lambda: "f839be8cafe00000000000000000000000000000",
                                 head_sha="74ade541738bcb59c0a9e07002fec738131cd049",
                                 prev_summaries=[])
        ck("J-2 main 前进 → 报警行含双短 sha+版本+未 pull 语义",
           ds1.startswith("DEPLOY-STALE: main 已前进 f839be8，本机 HEAD 74ade54")
           and f"（patrol v{__version__} 运行中）" in ds1 and "未 pull 部署" in ds1)
        ds2 = _dsc_orig(fetch_main_sha=lambda: "f839be8cafe00000000000000000000000000000",
                                 head_sha="74ade541738bcb59c0a9e07002fec738131cd049",
                                 prev_summaries=[ds1])
        ck("J-2 复读压缩：键连计（行内 sha 随取数自新）",
           ds2.endswith("（同首轮，已连续复读 2 轮）") and ds2.startswith("DEPLOY-STALE:"))

        def _boom():
            raise OSError("api down")
        ck("J-2 API 异常 → fail-open 静默（宁漏报不误报）",
           _dsc_orig(fetch_main_sha=_boom,
                              head_sha="74ade541738bcb59c0a9e07002fec738131cd049",
                              prev_summaries=[]) == "")
    finally:
        quota_state.fetch_balance = saved_bal  # type: ignore[assignment]
        quota_state.PATH = saved_path
        shutil.rmtree(tmp_state.parent, ignore_errors=True)  # 只删沙箱目录（勿碰真实 _dispatch）
    # ---- #392 M-1：recover 终态标签硬守卫（#375 形态 1:1：S-已合+running+pid 死+recoveries<2）----
    _g = globals()
    _sv = {k: _g[k] for k in ("board_state", "load_runs", "save_runs_atomic",
                              "comments_meta", "pid_alive", "_receipt_on_record",
                              "subprocess")}
    import io  # noqa: PLC0415 — 自检内局部导入
    import contextlib  # noqa: PLC0415 — 自检内局部导入
    try:
        class _NoSpawn:
            @staticmethod
            def run(*_a, **_k):
                raise AssertionError("spawn 不得被调用（终态守卫应先行截停）")

        _g["subprocess"] = _NoSpawn
        _g["board_state"] = lambda: {"950": {"state": "S-已合", "closed": False}}
        _g["load_runs"] = lambda: {"950": {"status": "running", "pid": 123,
                                           "startedAt": "2026-09-03 07:00:00",
                                           "recoveries": 0, "channel": "env"}}
        _saved_runs: list = []
        _g["save_runs_atomic"] = lambda d: _saved_runs.append(d)
        _buf = io.StringIO()
        with contextlib.redirect_stdout(_buf):
            cmd_recover(True)
        _out = _buf.getvalue()
        ck("M-1 桩跑 recover #950：S-已合+未关单 → 「终态标签在案——不续跑」（#375 形态）",
           "终态标签 S-已合 在案——不续跑" in _out and "提醒调度席关单" in _out)
        ck("M-1 桩跑 recover #950：runs 零变化（不计数不落 recoveredAt 不 spawn）",
           _saved_runs == [])
        _g["board_state"] = lambda: {"950": {"state": "S-执行中", "closed": False}}
        _g["comments_meta"] = lambda nums: {"950": "2026-09-01T00:00:00+08:00"}
        _g["pid_alive"] = lambda pid, started: False
        # #638 ①：守卫改调 _receipt_on_record（打桩随迁；(None, True)=全卷无回执 → 照走候选）
        _g["_receipt_on_record"] = lambda n: (None, True)
        _buf2 = io.StringIO()
        with contextlib.redirect_stdout(_buf2):
            cmd_recover(False)
        _out2 = _buf2.getvalue()
        ck("M-1 对照：S-执行中 同形态 → 照走「异常退出候选」（守卫不误伤真未交单）",
           "异常退出候选" in _out2 and "才自动续跑" in _out2)
    finally:
        _g.update(_sv)

    # ---- #392 M-2：evt 结构化事件口径 ----
    _echo_sum = ("[WAIVERS] n=1 · 375⑧; SPAWN-GATED: #303←仅登记——"
                 "（同首轮口径，已连续 130 轮）")
    ck("M-2 evt 优先：evt=False → 不计事件（同 summary 无 evt 时 legacy 计 True）",
       _is_action_rec({"summary": _echo_sum, "evt": False}) is False
       and _is_action_rec({"summary": _echo_sum}) is True)
    ck("M-2 evt 优先：evt=True → 计事件（写入时真值不被 summary 形态推翻）",
       _is_action_rec({"summary": "no-action", "evt": True}) is True)
    ck("M-2 缺字段兼容：旧记录（无 evt）走 legacy 口径逐字不变",
       _is_action_rec({"summary": "[RECONCILE] runs 终态对账：无需修正"}) is False
       and _is_action_rec({"summary": "DEAD-CHECK #950（x）"}) is True)
    _bufg = io.StringIO()
    with contextlib.redirect_stdout(_bufg):
        _emit_gate(["SPAWN-GATED: #303←仅登记——（同首轮口径，已连续 131 轮）"])
    _rec1 = json.loads(HISTORY.read_text(encoding="utf-8").splitlines()[-1])
    ck("M-2 落痕：纯静默复读 gate 轮 evt=False（summary 原文照落可审计）",
       _rec1["evt"] is False and _rec1["cmd"] == "gate"
       and "SPAWN-GATED:" in _rec1["summary"])
    _bufg2 = io.StringIO()
    with contextlib.redirect_stdout(_bufg2):
        _emit_gate(["DEAD-CHECK #950（进程死/未交——查评论，无报告则 recover --execute）",
                    "SPAWN-GATED: #303←仅登记——（同首轮口径，已连续 132 轮）"])
    _rec2 = json.loads(HISTORY.read_text(encoding="utf-8").splitlines()[-1])
    ck("M-2 落痕：静默行混真实动作 → evt=True（复读不稀释真事件）",
       _rec2["evt"] is True)
    _bufg3 = io.StringIO()
    with contextlib.redirect_stdout(_bufg3):
        _log_history("precheck", "PRECHECK #950（手工直跑——有红项，去重跳过）",
                     event=False)
    _rec3 = json.loads(HISTORY.read_text(encoding="utf-8").splitlines()[-1])
    ck("M-2 落痕：precheck 去重跳过 evt=False（cmd=precheck 口径直读）",
       _rec3["evt"] is False and _rec3["cmd"] == "precheck")
    # ---- #427 W1：等终裁复读回声化+停滞升级（_dc_nag_tail stall_h/repeat）----
    # （落痕两断言须在下方合成旧记录注入前跑——否则 GAP 断档强制 evt=True 掩蔽本口径）
    ck("W1 终裁尾巴：首见（无基准）文案与 v3.34 逐字同（无固定语）",
       _dc_nag_tail("258", True) == "T3 报告已贴——待调度席终裁")
    ck("W1 终裁尾巴：非首见停滞 <4h → 附（同首轮口径 固定语（纯复读轮 evt 静默依凭）",
       _dc_nag_tail("258", True, stall_h=2.6, repeat=True)
       == "T3 报告已贴——待调度席终裁（同首轮口径，限频重报）")
    ck("W1 终裁尾巴：停滞 ≥DC_STALL_ESCALATE_H → DISPATCH-STALL 升级语（无固定语）",
       "DISPATCH-STALL" in _dc_nag_tail("258", True, stall_h=DC_STALL_ESCALATE_H, repeat=True)
       and "已超 4h" in _dc_nag_tail("258", True, stall_h=4.75, repeat=True)
       and "（同首轮口径" not in _dc_nag_tail("258", True, stall_h=5.0, repeat=True))
    ck("#448 M-1 证据未就绪首见文案逐字不变：报告未贴仍建议叫审",
       _dc_nag_tail("258", False) == "`api.py comments 258 2` 审查"
       and _dc_nag_tail("258", False, stall_h=2.6, repeat=True)
       == "`api.py comments 258 2` 审查（同首轮口径，限频重报）")
    ck("#448 M-1 证据未就绪停滞 ≥DC_STALL_ESCALATE_H → DISPATCH-STALL 升级语"
       "（无固定语计事件；含叫审命令与「无审查动作」语义）",
       _dc_nag_tail("258", False, stall_h=DC_STALL_ESCALATE_H, repeat=True)
       == "`api.py comments 258 2` 审查——T3 预审未跑已超 4h"
          "（DISPATCH-STALL：限频重报多次无审查动作——请调度席/协调人过问）"
       and "（同首轮口径" not in _dc_nag_tail("258", False, stall_h=9.0))
    ck("#448 M-1 证据未就绪复读行含 ECHO_REPEAT_MARKS 固定语（echo_only 判定依凭）",
       any(m in _dc_nag_tail("258", False, stall_h=0.5, repeat=True)
           for m in ECHO_REPEAT_MARKS)
       and not any(m in _dc_nag_tail("258", False, stall_h=DC_STALL_ESCALATE_H + 1,
                                     repeat=True) for m in ECHO_REPEAT_MARKS))
    # ---- #630 M-1：REWORK 终裁后待重交付尾巴三态（复读固定语/升级语对称 #427 W1）----
    ck("#630 M-1 rework_wait 首见文案：指向重派 worker 非叫审",
       _dc_nag_tail("583", False, rework_wait=True)
       == "REWORK 终裁已贴——待调度席重派 worker 重交付（勿重叫审：T3 证据已用尽）")
    ck("#630 M-1 rework_wait 复读行含 ECHO_REPEAT_MARKS 固定语（纯复读轮 evt=False 依凭）",
       _dc_nag_tail("583", False, stall_h=2.6, repeat=True, rework_wait=True)
       == "REWORK 终裁已贴——待调度席重派 worker 重交付（勿重叫审：T3 证据已用尽）"
          "（同首轮口径，限频重报）")
    ck("#630 M-1 rework_wait 停滞 ≥DC_STALL_ESCALATE_H → DISPATCH-STALL 升级语（无固定语）",
       _dc_nag_tail("583", False, stall_h=DC_STALL_ESCALATE_H, repeat=True, rework_wait=True)
       == "REWORK 终裁已贴——待重派 worker 重交付已超 4h"
          "（DISPATCH-STALL：限频重报多次无重交付动作——请调度席过问）"
       and "（同首轮口径" not in _dc_nag_tail("583", False, stall_h=9.0, rework_wait=True))
    ck("#630 M-1 rework_wait=False 零外溢：report_after=True/False 两态文案逐字不变",
       _dc_nag_tail("583", True, rework_wait=False) == "T3 报告已贴——待调度席终裁"
       and _dc_nag_tail("583", False, rework_wait=False) == "`api.py comments 583 2` 审查")
    ck("W1 停滞时长数值版：_review_wait_hours 与 _review_wait_note 同基准同损坏口径",
       abs(_review_wait_hours({"reviewSince": fmt(t0)}, now=t0 + 7900) - 7900 / 3600) < 1e-9
       and _review_wait_hours({}, now=t0) is None
       and _review_wait_hours({"reviewSince": "garbage"}, now=t0) is None)
    _bufg5 = io.StringIO()
    with contextlib.redirect_stdout(_bufg5):
        _emit_gate(["DEAD-CHECK #258（已交付待审，已等 2.6h——T3 报告已贴——"
                    "待调度席终裁（同首轮口径，限频重报））"])
    _rec5 = json.loads(HISTORY.read_text(encoding="utf-8").splitlines()[-1])
    ck("W1 落痕：等终裁纯复读轮 evt=False（固定语入 ECHO_REPEAT_MARKS 判定同源）",
       _rec5["evt"] is False and "已等 2.6h" in _rec5["summary"])
    _bufg6 = io.StringIO()
    with contextlib.redirect_stdout(_bufg6):
        _emit_gate(["DEAD-CHECK #258（已交付待审，已等 4.8h——T3 报告已贴——待调度席"
                    "终裁已超 4h（DISPATCH-STALL：限频重报多次无终裁动作——请调度席/协调人过问））"])
    _rec6 = json.loads(HISTORY.read_text(encoding="utf-8").splitlines()[-1])
    ck("W1 落痕：DISPATCH-STALL 升级轮 evt=True（真升级信号照计触发预算）",
       _rec6["evt"] is True and "DISPATCH-STALL" in _rec6["summary"])
    # ---- #448 M-1：证据未就绪路径（report_after=False）同款落痕断言 ----
    _bufg7 = io.StringIO()
    with contextlib.redirect_stdout(_bufg7):
        _emit_gate(["DEAD-CHECK #258（已交付待审，已等 2.7h——"
                    "`api.py comments 258 2` 审查（同首轮口径，限频重报））"])
    _rec7 = json.loads(HISTORY.read_text(encoding="utf-8").splitlines()[-1])
    ck("#448 M-1 落痕：证据未就绪纯复读轮 evt=False（#432 窗 3 事件轮形态不再烧预算）",
       _rec7["evt"] is False and "已等 2.7h" in _rec7["summary"])
    _bufg8 = io.StringIO()
    with contextlib.redirect_stdout(_bufg8):
        _emit_gate(["DEAD-CHECK #258（已交付待审，已等 5.6h——`api.py comments 258 2` "
                    "审查——T3 预审未跑已超 4h（DISPATCH-STALL：限频重报多次无审查动作"
                    "——请调度席/协调人过问））"])
    _rec8 = json.loads(HISTORY.read_text(encoding="utf-8").splitlines()[-1])
    ck("#448 M-1 落痕：证据未就绪 DISPATCH-STALL 升级轮 evt=True（审查停滞升级信号）",
       _rec8["evt"] is True and "DISPATCH-STALL" in _rec8["summary"]
       and "无审查动作" in _rec8["summary"])
    _v427: dict = {"reviewSince": "2026-08-31 12:00:00",
                   "dcAnnouncedAt": "2026-08-31 12:30:00"}
    _moved = _refresh_review_cycle(
        _v427, {"created_at": "2026-08-31T12:25:33+08:00"})
    ck("W1 周期重置：基准前移返回 True 且 dcAnnouncedAt 已清、reviewSince=新评论时刻",
       _moved is True and "dcAnnouncedAt" not in _v427
       and _v427["reviewSince"] == "2026-08-31 12:25:33")
    _v427b: dict = {"reviewSince": "2026-08-31 12:25:33",
                    "dcAnnouncedAt": "2026-08-31 12:30:00"}
    _movedb = _refresh_review_cycle(
        _v427b, {"created_at": "2026-08-31T12:20:00+08:00"})
    ck("W1 周期重置：评论不新于基准 → 基准与催办基准均不动（复读标记不受扰）",
       _movedb is False and _v427b["dcAnnouncedAt"] == "2026-08-31 12:30:00"
       and _v427b["reviewSince"] == "2026-08-31 12:25:33")
    with HISTORY.open("a", encoding="utf-8") as _fh:
        _fh.write(json.dumps({"ts": "2026-09-03 00:00:00", "cmd": "gate",
                              "summary": "no-action", "v": "3.36"},
                             ensure_ascii=False) + "\n")
    _bufg4 = io.StringIO()
    with contextlib.redirect_stdout(_bufg4):
        _log_history("gate", "no-action", now=time.mktime(
            time.strptime("2026-09-03 02:00:00", "%Y-%m-%d %H:%M:%S")))
    _rec4 = json.loads(HISTORY.read_text(encoding="utf-8").splitlines()[-1])
    ck("M-2 断档口径不变：[GAP] 轮恒 evt=True（断档即事件）",
       _rec4["summary"].startswith("[GAP]") and _rec4["evt"] is True)

    # ---- #405 M-1：DEAD-CHECK 未交行真实状态+复读压缩 ----
    _dc_full0 = _dc_dead_line(950, {}, prev_summaries=[])
    ck("M-1 未交首见：无失败账 → 全文行（查评论变体，与 v3.38 逐字同）",
       _dc_full0 == "DEAD-CHECK #950（进程死/未交——查评论，无报告则 recover --execute）")
    _dc_rep0 = _dc_dead_line(950, {}, prev_summaries=["x; " + _dc_full0])
    ck("M-1 复读压缩：同文第 2 轮 → 键+同首轮全文标记+连计 2",
       _dc_rep0 == "DEAD-CHECK #950（进程死/未交——查评论，无报告则 recover --execute"
       "（同首轮全文，已连续复读 2 轮）")
    _v_fail = {"recoverFailStreak": 13,
               "recoverFailNote": "[REFUSE] #400 峰时停派（工作日 13:30-18:00 3x 额度）——18:00 后重派"}
    _dc_fail0 = _dc_dead_line(400, _v_fail, prev_summaries=[])
    ck("M-1 被拒变体：失败账在案 → 全文携被拒轮数+原因+无需人工语义（#400 形态）",
       "已连续被拒 13 轮" in _dc_fail0 and "峰时停派" in _dc_fail0
       and "恢复后自动重试" in _dc_fail0 and _dc_fail0.endswith("）"))
    _dc_fail_rep = _dc_dead_line(400, dict(_v_fail, recoverFailStreak=14),
                                 prev_summaries=[_dc_fail0])
    ck("M-1 被拒复读：压缩行携活值（累计轮数+原因）不丢真相",
       "（同首轮全文，已连续复读 2 轮" in _dc_fail_rep and "累计 14 轮" in _dc_fail_rep
       and "峰时停派" in _dc_fail_rep)
    ck("M-1 变体切换断档：查评论→被拒 键变 → 回全文（不误标同首轮）",
       _dc_dead_line(400, _v_fail, prev_summaries=["x; " + _dc_full0]) == _dc_fail0)

    class _Ret405:
        def __init__(self, rc, out, err):
            self.returncode, self.stdout, self.stderr = rc, out, err
    ck("M-1 _spawn_fail_note：[REFUSE] stdout 行优先（#400 rc=4 空因形态）",
       _spawn_fail_note(_Ret405(4, "[REFUSE] #400 峰时停派——18:00 后重派\n", ""))
       == "[REFUSE] #400 峰时停派——18:00 后重派")
    ck("M-1 _spawn_fail_note：stdout 首行次选；全空兜底 rc",
       _spawn_fail_note(_Ret405(1, "warn line\n", "boom")) == "warn line"
       and _spawn_fail_note(_Ret405(4, "", "")) == "rc=4（无输出）")

    # ---- #405 M-2：压缩标记纳入 evt 静默判定 + PEAK-HOURS 峰时复读压缩 ----
    _log_history("gate", "no-action", now=time.time())  # 基线：压 [GAP] 断档强制 evt=True 的干扰
    _bufg5 = io.StringIO()
    with contextlib.redirect_stdout(_bufg5):
        _emit_gate([_dc_rep0,
                    "PEAK-HOURS（13:30-18:00 工作日 3x 额度）——**暂停新 spawn**，在跑单等完工；"
                    "非峰时（18:00 后）再恢复派单（同上轮，已连续 13 轮）"])
    _rec5 = json.loads(HISTORY.read_text(encoding="utf-8").splitlines()[-1])
    ck("M-2 落痕：DC 复读+PEAK 复读全压缩轮 evt=False（#400 DC 同文 13 段形态，触发预算不再燃烧）",
       _rec5["evt"] is False)
    _bufg6 = io.StringIO()
    with contextlib.redirect_stdout(_bufg6):
        _emit_gate(["PEAK-HOURS（13:30-18:00 工作日 3x 额度）——**暂停新 spawn**，在跑单等完工；"
                    "非峰时（18:00 后）再恢复派单"])
    _rec6 = json.loads(HISTORY.read_text(encoding="utf-8").splitlines()[-1])
    ck("M-2 落痕：PEAK 首见全文（无标记）→ evt=True（首报即真实池态照计）",
       _rec6["evt"] is True)
    _rhe405 = globals()["_read_history_entries"]
    _pk405 = ("PEAK-HOURS（13:30-18:00 工作日 3x 额度）——**暂停新 spawn**，在跑单等完工；"
              "非峰时（18:00 后）再恢复派单")
    try:
        globals()["_read_history_entries"] = lambda: [
            ("a", {"cmd": "gate", "summary": _pk405}),
            ("b", {"cmd": "housekeep", "summary": "[RECONCILE] x"})]
        ck("M-2 PEAK 复读后缀：gate 同源连扫（housekeep 交错不断档，#351 W4 教训口径）"
           "→ 同上轮标记",
           _quota_repeat_suffix(_pk405, prev_summaries=_recent_gate_summaries())
           == "（同上轮，已连续 2 轮）")
    finally:
        globals()["_read_history_entries"] = _rhe405

    # ---- #560 M-1：连计扫描域单源收口（GATE-DEDUP 交错断档根治）----
    _rhe560 = globals()["_read_history_entries"]
    try:
        # 失败形态还原：双相位稳态下动作轮与 GATE-DEDUP 跳过轮 1:1 交错，紧邻
        # 当前轮的上一 gate 轮恰是跳过轮（2026-09-07 窗 08:24 前即 08:07 跳过轮）——
        # 改前连计在跳过轮断档恒返 ""，复读行按首见全文计事件。
        globals()["_read_history_entries"] = lambda: [
            ("a", {"cmd": "gate", "summary": _pk405}),
            ("b", {"cmd": "gate", "summary": "GATE-DEDUP: 距上一 gate 轮 2.5min < 10min"})]
        ck("M-1 单源滤 GATE-DEDUP：跳过轮不入连计域（行键压缩器断档根治）",
           _recent_gate_summaries() == [_pk405])
        ck("M-1 配额缺省域：紧邻跳过轮不断档（2026-09-07 窗 4 纯复读轮回归锚，改前恒 \"\"）",
           _quota_repeat_suffix(_pk405) == "（同上轮，已连续 2 轮）")
        globals()["_read_history_entries"] = lambda: [
            ("a", {"cmd": "gate", "summary": "Q"}),
            ("b", {"cmd": "gate", "summary": "GATE-DEDUP: x"}),
            ("c", {"cmd": "gate", "summary": "Q"}),
            ("d", {"cmd": "gate", "summary": "GATE-DEDUP: x"}),
            ("e", {"cmd": "gate", "summary": "Q"})]
        ck("M-1 连计计数：交错跳过轮不断档亦不计数",
           _quota_repeat_suffix("Q") == "（同上轮，已连续 4 轮）")
    finally:
        globals()["_read_history_entries"] = _rhe560

    # ---- #405 M-3：机器代笔去重+走查跳过（#400 刷屏/自掩蔽形态）----
    _sv_api405 = globals()["api"]
    _shelf405: list = []
    _posted405: list = []

    def _fake_api405(method, path, payload=None, timeout=15):
        if method == "GET":
            return list(_shelf405)
        if method == "POST":
            _posted405.append(payload["body"])
            _shelf405.append({"body": payload["body"]})
            return {}
        return {}
    try:
        globals()["api"] = _fake_api405
        _hb405 = MACHINE_HANDOFF_MARK + "\n\n同文内容"
        _shelf405[:] = [{"body": _hb405}]  # Gitea 评论序=旧→新
        ck("M-3 去重：同文已在案 → True（不重贴）", _machine_handoff_dupe(400, _hb405) is True)
        ck("M-3 去重：新文 → False（照贴）",
           _machine_handoff_dupe(400, _hb405 + "不同") is False)
        globals()["api"] = lambda *a, **k: (_ for _ in ()).throw(OSError("api down"))
        ck("M-3 去重 fail-open：api 异常 → False（宁重贴不漏贴）",
           _machine_handoff_dupe(400, _hb405) is False)
        globals()["api"] = _fake_api405
        _shelf405[:] = [  # 旧→新：进展汇报 → 回执 → 代笔（最新）
            {"body": "进展汇报"},
            {"body": "## 工单 #400 交付回执\n\n六任务全交付"},
            {"body": MACHINE_HANDOFF_MARK + "\n\nx"}]
        _hit405, _ = _receipt_scan(400)
        ck("M-3 走查：代笔行前翻跳过 → 其下交付回执命中（自掩蔽解除）",
           _hit405 is not None and (_hit405["body"] or "").startswith("## 工单 #400 交付回执"))
        _shelf405[:] = [  # 旧→新：回执 → 调度席增补卡 → 代笔（最新）
            {"body": "## 工单 #400 交付回执\n\n六任务全交付"},
            {"body": "【调度席增补卡】新增四题约束"},
            {"body": MACHINE_HANDOFF_MARK + "\n\nx"}]
        _hit405b, _ = _receipt_scan(400)
        ck("M-3 走查：代笔跳过后撞调度席增补卡 → 保守截停（#231 口径不越过非自产评论）",
           _hit405b is None)
    finally:
        globals()["api"] = _sv_api405

    # ---- #405 M-1：cmd_recover 失败落账/成功清除（#400 形态桩跑）----
    _g405 = globals()
    _sv405 = {k: _g405[k] for k in ("board_state", "load_runs", "save_runs_atomic",
                                    "comments_meta", "pid_alive", "_receipt_on_record",
                                    "api", "subprocess")}
    try:
        class _FakeCompleted405:
            def __init__(self, rc=0, out="", err=""):
                self.returncode, self.stdout, self.stderr = rc, out, err

        _runs405 = {"951": {"status": "running", "pid": 35120,
                            "startedAt": "2026-09-03 13:00:00",
                            "recoveries": 0, "channel": "env",
                            "log": r"C:\nonexistent-405\session.log"}}
        _spawn_rc = {"rc": 4}
        _spawn_calls405: list = []

        def _fake_run405(args, **k):
            _spawn_calls405.append(list(args))
            if any("spawn.py" in str(a) for a in args):
                return _FakeCompleted405(
                    _spawn_rc["rc"],
                    out="[REFUSE] #951 峰时停派（工作日 13:30-18:00 3x 额度）——18:00 后重派；在跑单不受影响\n")
            return _FakeCompleted405(0)
        import types  # noqa: PLC0415 — 自检内局部导入
        _g405["subprocess"] = types.SimpleNamespace(
            run=_fake_run405, TimeoutExpired=subprocess.TimeoutExpired)
        _g405["board_state"] = lambda: {"951": {"state": "S-执行中", "closed": False}}
        _g405["load_runs"] = lambda: json.loads(json.dumps(_runs405))
        _g405["save_runs_atomic"] = lambda d: _runs405.update(json.loads(json.dumps(d)))
        _g405["comments_meta"] = lambda nums: {"951": "2026-09-03T10:00:00+08:00"}
        _g405["pid_alive"] = lambda pid, started: False
        _g405["_receipt_on_record"] = lambda n: (None, True)  # #638 ①打桩随迁：全卷无回执
        _shelf405[:] = []
        _posted405[:] = []
        globals()["api"] = _fake_api405
        _buf405a = io.StringIO()
        with contextlib.redirect_stdout(_buf405a):
            cmd_recover(True)
        _o405a = _buf405a.getvalue()
        _e951 = _runs405["951"]
        ck("M-1 桩跑 recover #951：spawn rc=4 撞峰 → 失败原因自 stdout 提取落账（改前空因）",
           "[REFUSE] #951 峰时停派" in _o405a and "已落账" in _o405a
           and _e951.get("recoverFailStreak") == 1
           and "峰时停派" in (_e951.get("recoverFailNote") or ""))
        ck("M-1 桩跑 recover #951：失败不计数不置 running（recoveries 仍 0）",
           _e951.get("recoveries") == 0 and _e951.get("recoveredAt") is None)
        _spawn_rc["rc"] = 0
        _buf405b = io.StringIO()
        with contextlib.redirect_stdout(_buf405b):
            cmd_recover(True)
        _o405b = _buf405b.getvalue()
        _e951 = _runs405["951"]
        ck("M-1 桩跑 recover #951：续跑成功 → 失败账三键清除+recoveredAt 落痕",
           "recoverFailStreak" not in _e951 and "recoverFailNote" not in _e951
           and _e951.get("recoveries") == 1 and len(_e951.get("recoveredAt") or []) == 1)
        ck("M-3 集成：两轮代笔同文 → 第 2 轮 SKIP 不重贴（#400 12 条刷屏消除）",
           len(_posted405) == 1 and "同文已在案——不重贴" in _o405b)
    finally:
        _g405.update(_sv405)

    # ---- #474 M-1：liveness_scan 活挂探针（CPU 增量口径，now/cpu_fn 注入离线） ----
    _t474 = {"cpu": 100.0}

    def _cpu474(pid):
        return _t474["cpu"]

    _t0_474 = 1_000_000.0
    _r474a = {"950": {"status": "running", "pid": 111}}
    _ll, _lm = liveness_scan(_r474a, now=_t0_474, cpu_fn=_cpu474)
    ck("#474 M-1 首轮只采样零报警（无基准不判定）",
       _ll == [] and _lm is True and isinstance(_r474a["950"]["liveness"]["cpu"], float))
    _r474b = {"950": {"status": "running", "pid": 111,
                      "liveness": {"ts": _t0_474, "cpu": 100.0}}}
    _ll, _lm = liveness_scan(_r474b, now=_t0_474 + 21 * 60, cpu_fn=_cpu474)
    ck("#474 M-1 零增量 21min → 首见活挂行（含判据+处置指引，nagged 落账）",
       len(_ll) == 1 and "活挂嫌疑" in _ll[0] and "Δcpu=0.0s/Δt=21min" in _ll[0]
       and "挂死须重启" in _ll[0] and _r474b["950"].get("livenessNagged") is True)
    _ll, _ = liveness_scan(_r474b, now=_t0_474 + 42 * 60, cpu_fn=_cpu474)
    ck("#474 M-1 持续活挂复读行携 ECHO_REPEAT_MARKS 固定语（echo_only 判定依凭）",
       len(_ll) == 1 and "（同首轮口径，限频重报）" in _ll[0]
       and any(m in _ll[0] for m in ECHO_REPEAT_MARKS))
    _t474["cpu"] = 300.0  # 200s 增量=在干活
    _ll, _ = liveness_scan(_r474b, now=_t0_474 + 63 * 60, cpu_fn=_cpu474)
    ck("#474 M-1 增量恢复不报警+清 nagged（新嫌疑期重新首见）",
       _ll == [] and "livenessNagged" not in _r474b["950"])
    _r474c = {"950": {"status": "running", "pid": 111,
                      "liveness": {"ts": _t0_474, "cpu": 100.0}}}
    _ll, _ = liveness_scan(_r474c, now=_t0_474 + 10 * 60, cpu_fn=_cpu474)
    ck("#474 M-1 间隔 10min<20min 不报警（间隔下限）", _ll == [])
    _ll, _lm = liveness_scan({"950": {"status": "running", "pid": 111}},
                             now=_t0_474, cpu_fn=lambda p: None)
    ck("#474 M-1 CPU 查询失败不写不报（不引新误报，进程死走 DEAD-CHECK）",
       _ll == [] and _lm is False)
    _ll, _lm = liveness_scan({"951": {"status": "merged", "pid": 111},
                              "952": {"status": "running"},
                              "953": {"status": "running", "pid": 0}},
                             now=_t0_474, cpu_fn=_cpu474)
    ck("#474 M-1 非 running/无 pid 单跳过", _ll == [] and _lm is False)

    # ---- #509 M-2：代际守卫——基线早于本代 startedAt=换代残留，不作活挂证据 ----
    def _ts509(ep: float) -> str:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ep))

    _r509a = {"950": {"status": "running", "pid": 111,
                      "startedAt": _ts509(_t0_474 + 20 * 60),  # 本代 20min 前才重派
                      "liveness": {"ts": _t0_474, "cpu": 100.0}}}  # 基线=旧代遗留
    _ll, _ = liveness_scan(_r509a, now=_t0_474 + 50 * 60, cpu_fn=_cpu474)
    ck("#509 M-2 跨代基线（早于 startedAt）不当活挂证据——仅刷新基准零报警",
       _ll == [] and "livenessNagged" not in _r509a["950"]
       and _r509a["950"]["liveness"]["ts"] == _t0_474 + 50 * 60)
    _r509b = {"950": {"status": "running", "pid": 111,
                      "startedAt": _ts509(_t0_474 - 60),  # 同代：startedAt 早于基线
                      "liveness": {"ts": _t0_474, "cpu": 300.0}}}  # 与当前采样同值=零增量
    _ll, _ = liveness_scan(_r509b, now=_t0_474 + 21 * 60, cpu_fn=_cpu474)
    ck("#509 M-2 同代基线照常判定（回归守卫：守卫不得弱化既有报警）",
       len(_ll) == 1 and "活挂嫌疑" in _ll[0])

    # ---- #524 M-1：已交付/已完工会话不进活挂探针（进程滞留=收尾常态） ----
    _r524a = {"950": {"status": "running", "pid": 111,
                      "startedAt": _ts509(_t0_474 - 60),
                      "reviewSince": _ts509(_t0_474 + 5 * 60),  # 已交付待审
                      "liveness": {"ts": _t0_474 + 5 * 60, "cpu": 300.0}}}
    _ll, _lm = liveness_scan(_r524a, now=_t0_474 + 90 * 60, cpu_fn=_cpu474)
    ck("#524 M-1 已交付单（reviewSince）不做活挂判定（#489 19:25:27 同型：交付后滞留零报警）",
       _ll == [] and _lm is False and "livenessNagged" not in _r524a["950"])
    _r524b = {"950": {"status": "running", "pid": 111,
                      "startedAt": _ts509(_t0_474 - 60),
                      "finishedAt": _ts509(_t0_474 + 5 * 60),  # 会话已完工
                      "liveness": {"ts": _t0_474 + 5 * 60, "cpu": 300.0}}}
    _ll, _lm = liveness_scan(_r524b, now=_t0_474 + 90 * 60, cpu_fn=_cpu474)
    ck("#524 M-1 已完工会话（finishedAt）不做活挂判定（#491-review 19:04:51 同型）",
       _ll == [] and _lm is False)
    _r524c = {"950": {"status": "running", "pid": 111,
                      "startedAt": _ts509(_t0_474 - 60),
                      "liveness": {"ts": _t0_474 + 5 * 60, "cpu": 300.0}}}  # 无交付标记
    _ll, _ = liveness_scan(_r524c, now=_t0_474 + 90 * 60, cpu_fn=_cpu474)
    ck("#524 M-1 无交付标记同参数照常报警（回归守卫：交付态守卫不得弱化探针本体）",
       len(_ll) == 1 and "活挂嫌疑" in _ll[0])

    # ---- #524 M-2：gate 防重入门——距上一 gate 轮 <10min 轻量跳过（now/history 注入离线） ----
    _h524 = [{"ts": "2026-09-06 03:00:00", "cmd": "housekeep",
              "summary": "[RECONCILE] runs 终态对账：无需修正", "evt": False},
             {"ts": "2026-09-06 03:05:00", "cmd": "gate",
              "summary": "[WAIVERS] x; no-action", "evt": False}]
    _t524g = time.mktime(time.strptime("2026-09-06 03:08:00", "%Y-%m-%d %H:%M:%S"))
    ck("#524 M-2 距上一 gate 轮 3min<10min → 轻量跳过（#518 双门公告同型）",
       _gate_dedup_skip(now=_t524g, history=_h524, force="0") is True)
    ck("#524 M-2 跳过轮落 GATE-DEDUP 痕且 evt=False（不烧 META-REVIEW 触发预算）",
       _read_history_entries()[-1][1].get("summary", "").startswith("GATE-DEDUP")
       and _read_history_entries()[-1][1].get("evt") is False)
    _t524h = time.mktime(time.strptime("2026-09-06 03:26:00", "%Y-%m-%d %H:%M:%S"))
    ck("#524 M-2 距上一 gate 轮 21min≥10min → 照常全扫（单轨 20min 节拍零影响）",
       _gate_dedup_skip(now=_t524h, history=_h524, force="0") is False)
    ck("#524 M-2 MB_GATE_FORCE=1 → 强制全扫（人工调试/部署后立即复扫通道）",
       _gate_dedup_skip(now=_t524g, history=_h524, force="1") is False)

    # ---- #524 M-4：meta-reset 双口径——events=legacy 原口径逐字不动，events_action=结构化口径 ----
    _rhe524 = globals()["_read_history_entries"]
    globals()["_read_history_entries"] = lambda: [
        (1, {"ts": "2026-09-06 01:00:00", "cmd": "gate",
             "summary": "[WAIVERS] x; no-action", "evt": False}),
        (2, {"ts": "2026-09-06 02:00:00", "cmd": "gate",
             "summary": "[WAIVERS] x; DEAD-CHECK #9（x）", "evt": True}),
        (3, {"ts": "2026-09-06 03:00:00", "cmd": "housekeep",
             "summary": "[RECONCILE] runs 终态对账：无需修正", "evt": False}),
        (4, {"ts": "2026-09-06 04:00:00", "cmd": "gate", "summary": "no-action"})]
    try:
        _pl524 = _meta_reset_payload()
    finally:
        globals()["_read_history_entries"] = _rhe524
    ck("#524 M-4 events=legacy 口径逐字不动（[WAIVERS] 空转轮也计入=3，旧引擎累计差兼容）",
       _pl524.get("events") == 3)
    ck("#524 M-4 events_action=结构化口径动作轮（evt 真值优先=1，1003 vs 145 漂移可观察）",
       _pl524.get("events_action") == 1 and bool(_pl524.get("ts")))

    # ---- #538 M-1：[WAIVERS] 审计段 fp 未变压缩（短形式保留 fp 供下一轮比对） ----
    _rhe538 = globals()["_read_history_entries"]
    _full538 = ("[WAIVERS] n=2 · 341③ 351③"
                " · fp=aaaabbbbcccc（全量见 fp-waivers.json · 快照留痕）")
    _full538b = ("[WAIVERS] n=2 · 341③ 351③"
                 " · fp=dddd1111eeee（全量见 fp-waivers.json · 快照留痕）")
    globals()["_read_history_entries"] = lambda: [
        (1, {"ts": "2026-09-06 04:00:00", "cmd": "gate", "summary": _full538,
             "evt": True}),
        (2, {"ts": "2026-09-06 04:20:00", "cmd": "gate",
             "summary": "GATE-DEDUP: 距上一 gate 轮 0.5min < 10min", "evt": False})]
    try:
        _echo538 = _waivers_echo_note(_full538)
        _chg538 = _waivers_echo_note(_full538b)
    finally:
        globals()["_read_history_entries"] = _rhe538
    ck("#538 M-1 fp 未变压短形式（fp 保留+同上轮未变+键清单不再复读）",
       _echo538 == "[WAIVERS] n=2 · fp=aaaabbbbcccc"
       " · 同上轮未变（全量见 fp-waivers.json · 快照留痕）")
    ck("#538 M-1 fp 变更回全量（表变更必须整轮键清单落痕）",
       _chg538 == _full538b)

    globals()["_read_history_entries"] = lambda: [
        (1, {"ts": "2026-09-06 04:00:00", "cmd": "housekeep",
             "summary": "[RECONCILE] runs 终态对账：无需修正", "evt": False})]
    try:
        _first538 = _waivers_echo_note(_full538)
        _inv538 = _waivers_echo_note(
            "[WAIVERS] INVALID（fp-waivers.json 损坏——本轮按无豁免 fail-closed，请修复）")
        _bad538 = _waivers_echo_note("[WAIVERS] 异常形态无指纹")
    finally:
        globals()["_read_history_entries"] = _rhe538
    ck("#538 M-1 无前历/INVALID/无指纹形态一律原样（fail-open）",
       _first538 == _full538 and _inv538.startswith("[WAIVERS] INVALID")
       and _bad538 == "[WAIVERS] 异常形态无指纹")

    # ---- #474 M-4：credential fill 两试+致死轮落痕（run_fn 注入离线） ----
    _c474: list = []

    def _run_ok(cmd, **kw):
        _c474.append(kw.get("timeout"))

        class _R474:
            stdout = "password=abc\n"
        return _R474()

    ck("#474 M-4 credential 首试即成（不再补试）",
       _credential_token(_run_ok) != "" and _c474 == [5])

    _flaky474 = {"n": 0}

    def _run_flaky(cmd, **kw):
        _flaky474["n"] += 1
        if _flaky474["n"] == 1:
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))

        class _R474:
            stdout = "password=abc\n"
        return _R474()

    ck("#474 M-4 首试超时 10s 补试成功（瞬时慢取救回整轮）",
       _credential_token(_run_flaky) != "" and _flaky474["n"] == 2)

    def _run_dead(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))

    try:
        _credential_token(_run_dead)
        _ok474 = False
    except subprocess.SubprocessError:
        _ok474 = True
    ck("#474 M-4 两试全败抛 SubprocessError（_auth 接手落 CRED-STALL）", _ok474)

    def _run_nopw(cmd, **kw):
        class _R474:
            stdout = "username=tianshuai\n"
        return _R474()

    try:
        _credential_token(_run_nopw)
        _ok474 = False
    except StopIteration:
        _ok474 = True
    ck("#474 M-4 无 password 行抛 StopIteration（同待超时）", _ok474)
    _auth_orig474 = globals()["_credential_token"]
    _hpath474 = globals()["HISTORY"]

    def _raise474(run_fn=None):
        raise subprocess.TimeoutExpired(["git"], 5)

    globals()["_credential_token"] = _raise474
    _auth.cache_clear()  # 早前用例可能已实填凭据缓存——清空保 SystemExit 路径可达
    _se474: SystemExit | None = None
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                _auth()
            except SystemExit as exc474:
                _se474 = exc474
        _rec474 = json.loads(HISTORY.read_text(encoding="utf-8").splitlines()[-1])
        ck("#474 M-4 _auth 致死轮落 [CRED-STALL] 行（账本对监控盲窗留痕）",
           _se474 is not None and "[CRED-STALL]" in _rec474["summary"]
           and _rec474["cmd"] == "gate"
           and "credential fill 失败" in str(_se474))
    finally:
        globals()["_credential_token"] = _auth_orig474
        globals()["HISTORY"] = _hpath474
        _auth.cache_clear()

    # ---- #474 M-6：META-REVIEW DUE 复读压缩 ----
    ck("#474 M-6 DUE 首见全文无压缩尾注",
       "（同首轮口径" not in _meta_due_line("距上次复盘 13.0h≥12h", []))
    _due474 = _meta_due_line("距上次复盘 13.0h≥12h",
                             ["[WAIVERS] …; META-REVIEW DUE → 开 T1 元复盘工单派工（铁律②/R14 版）[x]"])
    ck("#474 M-6 滑窗已现 DUE → 复读行携固定语（纯复读轮 evt=False 不烧预算）",
       "（同首轮口径，限频重报）" in _due474
       and any(m in _due474 for m in ECHO_REPEAT_MARKS)
       and _due474.startswith("META-REVIEW DUE → 开 T1 元复盘工单派工（铁律②/R14 版）"))

    # ---- #436：corpus 自动并入接线自检（源级断言——真跑触网/动真实仓，self-test 不做）----
    _cam = Path(__file__).with_name("corpus_auto_merge.py")
    _cam_src = _cam.read_text(encoding="utf-8", errors="replace") if _cam.exists() else ""
    ck("#436 接线：corpus_auto_merge.py 在树且带 run/--self-test 入口",
       "def cmd_run" in _cam_src and '"--self-test"' in _cam_src
       and "def merge_all" in _cam_src and "class FailClosed" in _cam_src)
    _psrc = Path(__file__).read_text(encoding="utf-8", errors="replace")
    ck("#436 接线：cmd_housekeep 已挂 corpus 合并通道（v3.42，[CORPUS] 落痕+WARN 不阻断）",
       "corpus_auto_merge.py" in _psrc and "[CORPUS]" in _psrc
       and 'corpus-merge.log' in _psrc)

    _selftest_sandbox_exit(snap_sb)  # #300 I-1：显式恢复（atexit 仅异常路径兜底）
    if _env_gf524 is None:  # #524 M-2：自检级强制全扫开关恢复
        os.environ.pop("MB_GATE_FORCE", None)
    else:
        os.environ["MB_GATE_FORCE"] = _env_gf524
    globals()["deploy_stale_check"] = _dsc_orig  # #329：J-2 静默桩恢复（正常路径显式）
    report = "\n".join(f"  [{'PASS' if ok else 'FAIL'}] {name}" for name, ok in checks)
    return all(ok for _, ok in checks), report


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    cmd = sys.argv[1]
    if cmd == "--self-test":
        ok, report = self_test()
        print(report)
        print("SELF-TEST:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    if cmd == "sentinel":  # #289④：本地哨兵——不持 patrol.lock（gate 卡死持锁时恰须能独立报红）
        cmd_sentinel()
        return 0
    if cmd == "digest":  # digest 只读观察者——不持锁不阻塞（gate 长跑期间 digest 仍可用）
        cmd_digest()
        return 0
    if cmd == "meta-reset":  # v3.25 M-2：meta-last 重置唯一入口——不持锁（gate 对其只读）
        cmd_meta_reset()
        return 0
    if cmd == "meta-stats":  # #641 M-1：元复盘双轴统计——只读零落痕不持锁（digest 同款）
        cmd_meta_stats(since=_meta_stats_since_arg(sys.argv[2:]))
        return 0
    # #289①：gate/housekeep/recover 全程持互斥锁——双轨并发（schtasks 轨×手动轨）
    # 后到者跳过退出，堵 runs.json stale-save→double-spawn（红队#2）
    if cmd not in ("gate", "housekeep", "recover"):
        print(__doc__)
        return 2
    fd = patrol_lock_acquire()
    if fd is None:
        kind = {"gate": "GATE-SKIP", "housekeep": "HOUSEKEEP-SKIP",
                "recover": "RECOVER-SKIP"}[cmd]
        print(f"{kind}: 另一 patrol 实例持 patrol.lock（#289① 双轨并发防重入）——本轮跳过")
        print(version_line())
        return 0
    try:
        if cmd == "gate":
            cmd_gate()
        elif cmd == "housekeep":
            cmd_housekeep()
        elif cmd == "recover":
            cmd_recover("--execute" in sys.argv)
    finally:
        patrol_lock_release(fd)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
