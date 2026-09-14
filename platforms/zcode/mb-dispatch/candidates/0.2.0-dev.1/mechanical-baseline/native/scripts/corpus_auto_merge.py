# -*- coding: utf-8 -*-
"""corpus_auto_merge.py — corpus sync/* 分支自动并入 main（stdlib-only，工单 #436）。

协调人授权（2026-09-04，issue #436）：「你提交给知识库的分支给合并了。以后都自动
合并进去」——corpus 策略从「仅同步分支」（R-CORPUS-1）升级为「同步分支+自动并入
main」。母项目仓与 corpus 主工作树全程只读：fetch 允许（不动工作树），合并一律经
临时克隆，完事即删。

用法（解释器 Python≥3.11，需 tomllib）::

    python corpus_auto_merge.py run              # 全流程：fetch→列未合→合并→校验→PR
    python corpus_auto_merge.py run --dry-run    # 只 fetch+列清单，不合并不推送
    python corpus_auto_merge.py drive --clone <dir> [--remote <url>]
                                        # 对既有临时克隆跑合并核心（不推送；供
                                        # #436 积压批次与自检复用同一套协议核心）
    python corpus_auto_merge.py --self-test      # 离线自检（本地 fixture，不触网）

流程（run）：
  1. 本地 corpus 克隆（CORPUS_CLONE，主工作树脏、禁清禁切）fetch --prune 刷新；
  2. 列远端未合 main 的 sync/* 分支，按（日期,票号）升序；空则幂等退出；
  3. 临时克隆（复用上次残留以续跑；成功后删除）逐支先过 #480⑭ 预检门（畸形
     删除支拦截跳过）再 ``merge --no-ff``；
  4. 冲突协议（与 #436 积压批次同源，corpus _meta/git-workflow.md §3 落地）：
     - 知识文件（*.md/*.toml）同路径版本更替：一侧 blob 出现在另一侧该路径的
       提交历史（``git log --find-object``）= 快照携带被演进取代 → 取演进侧整版
       （t264 先例：t260 分支携带旧研报 vs t264 本支 REWORK-1 勘误版）；
     - 真分叉（双向均非祖先态）→ hunk 级 keep-both 双保留（同块去重）；
     - 非 *.md/*.toml 冲突 / 解析失败 → fail-closed：merge --abort、保留现场日志、
       非零退出——绝不含半合并状态静默继续，出错分支原样留在远端待人审。
  5. 索引校验：knowledge.toml（含 _meta 快照）tomllib 全解析 + 批次改动面
     ``git diff --check``（残留冲突标记即红）；
  6. 先试直推 main（#480⑮，保护未放行被拒即回落）→ 推送合并分支 → Gitea API
     建 PR（base=main，main 有分支保护，先例=PR #1
     sync/merged-20260901 代合 v1.13）→ API 合并（Do=merge，405 按 mergeable
     分诊退避，同 api.py #174 口径）→ 删合并分支；
  7. 每步一行落 `_dispatch/corpus-merge.log`（零凭据：token 形态串一律脱敏）。

#445 六缺陷加固（2026-09-04 12:31-13:1x 三次实跑全谱，#436 评论在案）：
  ① 临时克隆 core.longpaths 双路必设（新建随 ``clone -c`` 注入+仓级持久化；复用
     路径幂等补设），且克隆落短路径 C:/MBStage/corpus-auto-merge（避 Temp 长前缀
     撞 MAX_PATH）+git 超时 600s→120s 快败快报+稀疏检出排除各平台 heavy 档案
     目录（decompiled/docs-portal/install/pmllib——main 树 228,508 文件全量落盘
     ~5min 必超 120s；合并通路只需知识文本物化）+E3D 反编译 LFS 对象跳 smudge
     （GIT_LFS_SKIP_SMUDGE——19,880 对象逐个拉取即 13:29 checkout 挂死元凶）；
  ② git 身份（user.name/email）双路必设：run 经 ensure_clone、drive 经
     _set_identity（13:06:20 实录「Committer identity unknown」即 drive 漏设）；
  ③ ensure_clone fetch 后以临时克隆新鲜引用复算待合清单，剔除旧账假性待合
     （13:06 实录「29 支假待合」=对 fetch 前旧 main 复算所致）；
  ④⑤ 启动自愈 selfheal 先行：清残留 index.lock→merge --abort 回滚残留合并态
     （abort 失败机械清 MERGE_HEAD/MERGE_MSG/MERGE_MODE）→reset --hard 清脏树
     （13:29 残留 0 字节 index.lock 致 13:46-14:43 连环撞锁实录的解毒剂）；
  ⑥ 内容级幂等：合并提交对 HEAD 零改动（``diff-tree -r --quiet`` 空判）即回退
     不入账——分支内容已含 main 但 tip 非祖先（force-push/异路合流）不再被
     ``--no-merged`` 永久误列成空 PR（t433 实录）；全跳过时不推送不建 PR。
  清理链换 shutil.rmtree（#436 T3 发现 1：Windows PATH 解析 GNU rmdir 删不掉
  非空树，「稳态删除」不成立）。log 终端出口与文件出口同口径脱敏（T3 发现 5）。

#465 M-1 PR 超时对账+孤儿自清（2026-09-05 28 窗实证：corpus 仓 PR 建成/合并 POST
  连续 3 轮 60s 客户端超时（00:49/01:17 两轮自动+调度席 90s 亲试两败，#460 观察项在
  案），而服务端实际全部建成——PR #9/#10 两个 open 孤儿 PR 在案；merged-auto 产物
  分支反被下一轮列成待合输入，队列 1→3→4 自增殖）：
  ⑧ api() 捕超时（TimeoutError/URLError-timeout）→ ApiTimeout；写 API 窗口
     60s→API_TIMEOUT_S(240s)（服务端 mergeable 计算实测 >60s/>90s 两档都炸过）；
  ⑨ 建 PR 超时/失败 → 对账 GET open PRs 按 head 名找回已建成 PR 续合（响应丢失
     型成功不再 fail-closed）；合并 POST 超时/405 → 每轮先 GET 读态：merged=成功
     收口、mergeable=False=确定性失败即停；
  ⑩ 开机对账 reconcile_merged_auto_prs：远端 open 的 merged-auto 孤儿 PR 逐支
     续合+删头分支（老号先合保内容序）；全部未续合→FailClosed 防增殖暂停 fresh
     合并；run 总预算 RUN_BUDGET_S(1080s，patrol 1200s 子进程窗内留裕量)；
  ⑪ merged-auto-* 产物分支永不作合并输入（unmerged_sync_branches 过滤，
     cmd_run 落痕剔除清单）——队列自增殖根除；
  ⑫ merge 非冲突失败（01:14 实录 transient「local changes would be overwritten」，
     下轮自愈即过）→ selfheal（含 clean -fd 清未跟踪残留）后原地重试一次，仍败才
     fail-closed；selfheal 增 clean -fd（reset --hard 只清 tracked，未跟踪残留
     同样触发 merge 拒绝）。

#474 M-3 同 PR 合并超时熔断（2026-09-05 29 窗实证：PR #9 的 merge POST 服务端
  真挂起——#465⑨ 读态对账防得了「响应丢失型成功」，防不了「响应也丢、merge 也没
  成」：00:48→07:28 每轮 housekeep 重烧 240s×6 空转 6.5h+，housekeep 整体被顶到
  rc=143、gc 超时（05:35 实录），corpus 同步全堵六小时+）：
  ⑬ mergeStall 账本段（同 corpus-merge-state.json）：同 PR 合并 POST 超时连计
     ≥MERGE_STALL_CAP(3) → 置 until 冷却 MERGE_STALL_COOLDOWN_H(1h)+ESCALATION
     升级行一次；冷却窗内该 PR 直接 FailClosed 快败快报（不再每轮烧满 API 窗），
     冷却满清账放行试探一轮（再挂起须重满 CAP）；合并成功（含对账收口/人工合并
     后对账见 merged）即清账。

#448 M-2 连续失败退避+升级（2026-09-04 27 窗实证：sync/20260904-t433 合并六缺陷
  未修期间 housekeep 每 ~20min 重试一轮，13:42→18:45 连续 11 轮 rc=1 fail-closed，
  每轮空烧临时克隆 fetch/checkout（18:49 实录单轮 checkout 撞满 120s 超时），
  无退避无升级，直到 #445 修复人工跑通——根因修复属 #445，本项堵「修好之前每
  轮空烧+无人知晓」的机制洞）：
  ⑦ 退避账本 `_dispatch/corpus-merge-state.json`（consecFails/lastFailTs/lastOkTs）：
     连续失败 ≥BACKOFF_AFTER(3) 进入冷却 BACKOFF_COOLDOWN_H(1h)——期间 run 在
     「待合 >0」前提下跳过临时克隆重试（待合 0 支与 --dry-run 不受影响，照常
     幂等退出），冷却满每轮试探一次，仍败则冷却重启；成功（含幂等退出）即清零。
  达阈值轮打 ESCALATION 升级行（落 log+stdout，patrol [WARN] 同轮可见），
  之后每轮 skip 行落痕 [BACKOFF]，历史里可查不可疑。账本缺失/损坏=无失败
  记忆（fail-open 宁重试不误退避）；人工立即重试可删状态文件。

#465 M-2 TOML 降级带定位（2026-09-05 28 窗实证：knowledge.toml 基线 strict
  解析失败每轮降级落痕（20:08/00:07/00:48/01:16 四轮）全部零定位——「内容
  修复归 corpus 治理」但治理方拿不到可行动位置。现 _toml_err 返回解析器错误
  原文（含 line/column），降级行形如「基线不过 strict TOML（Illegal character
  '\\n' (at line 166, column 59)）」；真仓基线病灶已由此钉到 166:59 裸换行。

#480 三件·重计算前置本地（2026-09-05 协调人令：「把一些需要大量计算的工作前置
  到本地，减轻 Git 服务器的压力」——同日 t473 事故全谱：sync/20260905-t473 提交
  42d227761 树仅 2 文件（相对其父 afb6ec820 误删 228,508 文件）→ 自动并入产生
  deletions 46,281,969 / changed_files 228,511 病态 PR → NAS Gitea 千万行 diff
  计算即「merge POST 240s×N 挂死」表象（#474 M-3 熔断止血）→ 整机失联重启。
  服务器从未坏——是被喂了病态 diff。三件让病态 diff 根本不出本地）：
  ⑭ 畸形分支本地预检门 precheck_branch（合并每支 sync/* 前必过）：对
     merge-base..origin/<branch> 先 ``diff --name-status``（纯树比对零 blob 读，
     228k 级删除也秒级）数删除文件数，> max(50, merge-base 树文件数的 1%) →
     fail-closed 跳过该支+落痕「预检拦截」+不入 merged-auto；文件数过关才跑
     ``--numstat`` 数删除行（病态支文件级已拦，blob 级重计算永不发生），>100k
     同拦。拦截是跳支不是停跑——其余支照常合并，病态支原样留远端待人审；
  ⑮ 直推 main 优先通道 push_direct_main：本地合并完成后先试
     ``git push origin HEAD:main``——成功即零 PR 零服务端 diff/mergeable 重算
     （PR 通道服务端必算 mergeable，228k 树即挂死表象源头）；被拒（main 分支
     保护未放行）落痕「被拒→回落」走原 push_and_merge_pr，行为与旧通道完全
     一致。白名单=corpus main 保护规则放行（Gitea UI，协调人域）——放行即
     自动直推，放行/被拒双态自检锚在卷；
  ⑯ 镜像推送侧树完整性自检＝tools/corpus_push_preflight.py（执行席推 sync/*
     前跑）：分支树文件数对 origin/main 同口径比值 >0.95 才许推（防再产 2 文件
     树——t473 形态在源头拦）；全程 git 只读命令零工作树触碰，自带 --self-test。

#538 M-2 直推被拒记忆时间盒（2026-09-06 33 窗实证：白名单未放行期间每个待合
  轮先白挨一次必拒 push 再回落——06:07:41/10:11:24 两轮「直推 main 被拒（rc=1）
  ——回落」落痕在卷；保护存在时直推每轮必失败，属通道设计的可预期空烧）：
  保护签名被拒（stderr 含 hook declined/protected）落 directPushRejTs 记忆进
  退避账本（同 ⑦ 账本文件）——DIRECT_PUSH_RETRY_H(6h) 内 run 直接走 PR 通道
  （落痕「跳过直推」），超窗自动恢复试探一轮（白名单放行后无需人工清状态，
  最多延迟 6h 生效直推）；直推成功即清记忆。非保护签名（fetch first 等 main
  已前进瞬态）不记忆，下一轮照旧重试。账本缺失/损坏 fail-open=无记忆照试。

#551 M-A 直推被拒记忆被账本收口覆写根治（2026-09-06 34 窗实证：M-2 合入后
  16:47→22:46 六次「直推 main 被拒——回落」零「跳过直推」落痕，directPushRejTs
  从未活过一轮）——根因：cmd_run 以 run 起点载入的 st 调 _state_finish 整体覆写
  账本，而 run 中段 push_direct_main 已另行 load→写 directPushRejTs→save，收口
  旧字典一存记忆键即被抹（锚24 离线回归）。修法：_state_finish 改以盘上最新账本
  为基线 load-modify-save，consecFails/lastFailTs/lastOkTs 三键仍以本轮出口态为准。

#551 M-B CATALOG.md 同目标条目去重（2026-09-06 34 窗 t546 实录：REWORK 轮重建
  同名 sync 分支（历史不含已合 blob）→ 全量重并真分叉 keep-both → 同一条目新旧
  两版并存——corpus main CATALOG :471 旧版@5ed5f7c（携带已被 REWORK-1 勘正的
  失实表述）+ :473 新版@1641b9e；同病 t521×3/t531/t536 在卷，实测 25 行 4 目标
  7 行冗余）——merge_all 实质合并收尾扫 CATALOG.md，同名链接目标保留末次出现
  （末次=最新勘正版），移除行落痕+amend 入合并提交；无冗余零动作幂等（锚25
  离线复演 t546 几何全链）。

#596 M-2 直推连拒指数退避（2026-09-11 38 窗实证：白名单自 09-05 起长期未放行，
  #538 M-2 的固定 6h 记忆窗到期即恢复试探、被拒、再记 6h——全史 23 次「直推 main
  被拒」落痕（09-05 17:50→09-11 08:07），放行前每窗必白挨一次必拒 push+[WARN]
  rc=1 噪音；本窗 08:07:05 试探再拒即该形态）——directPushRejCount 计连拒次数，
  记忆窗取 DIRECT_PUSH_BACKOFF_H 第 min(count, len) 档（6h→24h→72h 封顶）；
  旧账无 count 形（仅 ts）按首拒 6h 档兼容，直推成功清 ts+count，非保护瞬态拒
  既不记忆也不计数（#538 既有口径零变化）；PR 通道始终可用，白名单放行后最多
  一个退避窗内恢复直推（锚26 离线回归）。

幂等：已合分支被 ``branch -r --no-merged`` 排除；fetch 后复算（③）二次排除；
内容已含被空判（⑥）三次排除；三轮过滤后全空即不推不 PR 幂等退出。
patrol.py v3.42 housekeep 末尾以子进程调本脚本 run，[CORPUS] 行落痕。

凭据经 git credential helper（远程 URL 只嵌用户名不嵌 token），密码绝不打印/落盘。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

API = "http://192.168.3.2:8418/api/v1"
CORPUS_REPO = "tianshuai/s3d-knowledge-corpus"
GITEA_HOST = "192.168.3.2:8418"
CORPUS_URL = f"http://tianshuai@{GITEA_HOST}/{CORPUS_REPO}.git"
CORPUS_CLONE = Path(r"C:\Github\s3d-knowledge-corpus")  # 主工作树（脏，只 fetch）
DISPATCH_DIR = Path(r"C:\Github\mb-workers\_dispatch")
LOG_PATH = DISPATCH_DIR / "corpus-merge.log"
STATE_PATH = DISPATCH_DIR / "corpus-merge-state.json"  # #448 M-2 退避账本
BACKOFF_AFTER = 3         # #448 M-2：连续失败达此值进入冷却（27 窗 11 连败无退避实证）
BACKOFF_COOLDOWN_H = 1.0  # #448 M-2：冷却时长，期间跳过临时克隆重试、满后每轮试探
MERGE_STALL_CAP = 3       # #474 M-3：同 PR 合并 POST 连续超时达此值熔断（09-05 PR #9
                          # 每轮 240s 超时+对账空转 6.5h+、gc 被顶超时实录）
MERGE_STALL_COOLDOWN_H = 1.0  # #474 M-3：熔断冷却窗（满后放行试探一轮，再挂起重计）
DIRECT_PUSH_RETRY_H = 6.0  # #538 M-2：直推 main 保护被拒记忆窗基准值（h）——
                           # #596 M-2 起窗长改由 DIRECT_PUSH_BACKOFF_H 按连拒次数
                           # 进档（本值=首档，留作口径出处）
DIRECT_PUSH_BACKOFF_H = (6.0, 24.0, 72.0)  # #596 M-2：连拒指数退避表（h）——第 N 次
                           # 连续保护被拒取第 min(N, len) 档；白名单长期未放行时
                           # 不再每 6h 白挨一次必拒 push（全史 23 次被拒落痕实证）
TEMP_CLONE = Path(r"C:\MBStage\corpus-auto-merge")  # 短路径（#445①：避 Temp 长前缀）
BRANCH_PREFIX = "sync/"
MERGE_BRANCH = "sync/merged-auto"
GIT_TIMEOUT = 120  # #445①：600s→120s 快败快报（checkout 挂 600s=巡检钩子持锁元凶）
API_RETRY_INTERVAL = 2
API_RETRY_ROUNDS = 6
API_TIMEOUT_S = 240  # #465⑧：写 API（建 PR/合并 POST）窗口 60s→240s——服务端
                     # mergeable 计算实测 >60s（00:49/01:17 两轮工具）与 >90s
                     # （调度席亲试两败）都超时过，而服务端最终全部建成
RECONCILE_WAIT_S = 5  # #465⑨：建 PR 超时后对账前的静置（让服务端把写落完）
RUN_BUDGET_S = 1080   # #465⑩：run 总预算——patrol 1200s 子进程窗内留 120s 裕量，
                      # 预算将尽即 fail-closed 留下轮对账续合（绝不超父进程窗）
MERGE_ARTIFACT_RE = re.compile(r"^sync/merged-auto-")  # #465⑪ 产物分支标识
# #480⑭ 预检门阈值（t473 事故标定：误删 228,508/merge-base 树 228,510 ≫ 1% 阈
# 2285；下限 50=小树保护，防 1% 在小分母上失灵）
PRECHECK_DEL_FILES_FLOOR = 50     # 删除文件数下限阈
PRECHECK_DEL_FILES_PCT = 0.01     # 分母=merge-base 树文件数的 1%
PRECHECK_DEL_LINES_MAX = 100_000  # 删除行数上限（>此值=病态，blob 级重算不送服务器）
# 凭据脱敏（corpus _meta/git-workflow.md §1：输出前正则脱敏 token 形态串）
_TOKEN_RE = re.compile(r"[A-Fa-f0-9]{20,}")

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

_RUN_STARTED: float | None = None  # #465⑩：cmd_run 入口置位；self-test/直调不受限


class FailClosed(Exception):
    """fail-closed：合并中止于出错分支，状态已回滚，需人工介入。"""


class ApiTimeout(Exception):
    """#465⑧：Gitea API 客户端超时——服务端可能仍然完成（响应丢失型），调用方
    必须对账读态而不是当失败处理。"""


def _budget_left() -> bool:
    """#465⑩：run 预算守卫——cmd_run 里置 deadline；self-test/直调（未置位）不限。"""
    return _RUN_STARTED is None or (time.monotonic() - _RUN_STARTED) < RUN_BUDGET_S


def log(line: str) -> None:
    """一行落 corpus-merge.log（时间戳+脱敏；终端出口同口径脱敏——#436 T3 发现5）。"""
    DISPATCH_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    with LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(f"[{stamp}] {_TOKEN_RE.sub('<redacted>', line)}\n")
    print(f"[CORPUS] {_TOKEN_RE.sub('<redacted>', line)}")


def git(clone: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    """在 clone 里跑 git（#445：120s 超时快败；LFS 跳 smudge——合并通路只碰知识
    文本，E3D 反编译 19,880 个 LFS 对象逐个拉取即 13:29 checkout 挂死元凶）。"""
    cmd = ["git", "-C", str(clone), *args]
    env = {**os.environ, "GIT_LFS_SKIP_SMUDGE": "1"}
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=GIT_TIMEOUT, env=env)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"git {' '.join(args)} 超时 {GIT_TIMEOUT}s——快败快报(#445①)") from exc
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失败 rc={proc.returncode}: "
                           f"{_TOKEN_RE.sub('<redacted>', proc.stderr.strip()[:400])}")
    return proc


# ---------------------------------------------------------------- 分支清单与排序
def unmerged_sync_branches(clone: Path, keep_artifacts: bool = False) -> list[str]:
    """远端未合 main 的 sync/* 名单（去掉 origin/ 前缀），按（日期,票号）升序。

    merged-auto-* 产物分支默认剔除（#465⑪：本工具自己的合并产物，50s 超时留下
    的未合孤儿经开机对账续合，绝不再当输入合并——28 窗队列 1→3→4 自增殖根因）；
    keep_artifacts=True 由 cmd_run 取全量后自行分流剔除并落痕。

    祖先级粗滤（#445⑥ 内容级空判在 merge_all 兜底——tip 非祖先但内容已含的
    误列支在此仍会列出，由合并核心空判跳过）。"""
    out = git(clone, "branch", "-r", "--no-merged", "origin/main").stdout
    names = [ln.strip() for ln in out.splitlines() if ln.strip().startswith(f"origin/{BRANCH_PREFIX}")]
    names = [n[len("origin/"):] for n in names]
    if not keep_artifacts:
        names = [n for n in names if not MERGE_ARTIFACT_RE.match(n)]

    def key(name: str) -> tuple[str, int, str]:
        m = re.search(r"(\d{8})", name)
        date = m.group(1) if m else "00000000"  # 无日期前缀的老支（sync/t258-…）排最前
        t = re.search(r"t(\d+)", name)
        return (date, int(t.group(1)) if t else 0, name)

    return sorted(names, key=key)


# ---------------------------------------------------------------- 冲突协议核心
_KNOWN_EXT = {".md", ".toml"}  # 知识文件白名单；此外一律 fail-closed


def _stage_blob(clone: Path, stage: int, path: str) -> str | None:
    proc = git(clone, "ls-files", "-u", "--", path, check=False)
    for ln in proc.stdout.splitlines():
        parts = ln.split()
        if len(parts) >= 2 and parts[2] == str(stage):
            return parts[1]
    return None


def _blob_in_history(clone: Path, rev: str, path: str, blob: str) -> bool:
    """blob 是否曾为 rev 侧该路径的状态（出现过=已被该侧演进取代）。"""
    proc = git(clone, "log", "--format=%H", f"--find-object={blob}", rev, "--", path, check=False)
    return bool(proc.stdout.strip())


def _keepboth_union(text: str) -> str | None:
    """hunk 级 keep-both：两侧块都保留（相同块去重）；无冲突标记返回 None。"""
    if "<<<<<<<" not in text:
        return None
    out: list[str] = []
    state = 0  # 0=common 1=ours 2=theirs
    ours: list[str] = []
    theirs: list[str] = []
    for ln in text.splitlines():
        if ln.startswith("<<<<<<<"):
            state = 1
            ours, theirs = [], []
        elif ln.startswith("=======") and state == 1:
            state = 2
        elif ln.startswith(">>>>>>>") and state == 2:
            if ours and ours == theirs:
                out.extend(ours)  # 同块去重
            else:
                out.extend(ours)
                out.extend(theirs)
            state = 0
        elif state == 0:
            out.append(ln)
        elif state == 1:
            ours.append(ln)
        else:
            theirs.append(ln)
    if state != 0:
        return None  # 标记不闭合=解析失败，交 fail-closed
    return "\n".join(out) + "\n"


def resolve_conflict(clone: Path, path: str, branch: str) -> str:
    """按协议消解单个冲突文件，git add 后返回决策描述。

    决策顺序：版本更替（祖先态检测）> keep-both 双保留；白名单外 fail-closed。
    """
    if Path(path).suffix.lower() not in _KNOWN_EXT:
        raise FailClosed(f"{branch}: 非 knowledge 文件冲突 {path}——fail-closed 停在 {branch}")
    s1, s2, s3 = (_stage_blob(clone, i, path) for i in (1, 2, 3))
    if s2 is None and s3 is None:
        raise FailClosed(f"{branch}: {path} 两侧均无内容，无法消解")
    if s2 is not None and s3 is not None and not s1:
        # add/add：t264 先例——快照携带(ours) vs 本支演进(theirs) 取历史更晚侧整版。
        # 方向语义：被弃侧的当前 blob 出现在保留侧该路径历史中=已被其演进取代
        if _blob_in_history(clone, "MERGE_HEAD", path, s2):
            git(clone, "checkout", "--theirs", "--", path)
            git(clone, "add", "--", path)
            return f"{path}=theirs（ours 为祖先态，演进侧整版更替）"
        if _blob_in_history(clone, "HEAD", path, s3):
            git(clone, "checkout", "--ours", "--", path)
            git(clone, "add", "--", path)
            return f"{path}=ours（theirs 为祖先态，演进侧整版更替）"
    elif s2 is not None and s3 is None:
        git(clone, "checkout", "--ours", "--", path)
        git(clone, "add", "--", path)
        return f"{path}=ours（theirs 删除、ours 有修订——keep 保留内容）"
    elif s3 is not None and s2 is None:
        git(clone, "checkout", "--theirs", "--", path)
        git(clone, "add", "--", path)
        return f"{path}=theirs（ours 删除、theirs 有修订——keep 保留内容）"
    else:  # modify/modify：先试祖先态更替，再退化到 hunk keep-both
        if s1 and s2 == s1 and s3:
            git(clone, "checkout", "--theirs", "--", path)
            git(clone, "add", "--", path)
            return f"{path}=theirs（ours 未动，取 theirs）"
        if s1 and s3 == s1 and s2:
            git(clone, "checkout", "--ours", "--", path)
            git(clone, "add", "--", path)
            return f"{path}=ours（theirs 未动，取 ours）"
        if s2 and s3:
            if _blob_in_history(clone, "MERGE_HEAD", path, s2):
                git(clone, "checkout", "--theirs", "--", path)
                git(clone, "add", "--", path)
                return f"{path}=theirs（ours 为祖先态，演进侧整版更替）"
            if _blob_in_history(clone, "HEAD", path, s3):
                git(clone, "checkout", "--ours", "--", path)
                git(clone, "add", "--", path)
                return f"{path}=ours（theirs 为祖先态，演进侧整版更替）"
    wf = Path(git(clone, "rev-parse", "--show-toplevel").stdout.strip()) / path
    merged = _keepboth_union(wf.read_text(encoding="utf-8", errors="replace"))
    if merged is None:
        raise FailClosed(f"{branch}: {path} 冲突标记解析失败——fail-closed")
    wf.write_text(merged, encoding="utf-8", newline="")
    git(clone, "add", "--", path)
    return f"{path}=keep-both（真分叉双保留）"


# ---------------------------------------------------------------- 索引校验
def _toml_err(clone: Path, rev_path: str) -> str | None:
    """strict TOML 解析一个 rev:path 对象（含 #: 树对象路径语法）；失败返回解析器
    错误原文（#465 M-2：含行/列定位——降级不能是黑箱，corpus 治理要拿得到可行动
    位置，28 窗 4 轮降级落痕全部零定位）。成功返回 None。"""
    import tomllib
    proc = git(clone, "show", rev_path, check=False)
    if proc.returncode != 0:
        return f"git show 失败 rc={proc.returncode}"
    try:
        tomllib.loads(proc.stdout)
        return None
    except Exception as exc:
        return str(exc)


def index_check(clone: Path, range_ref: str = "origin/main..HEAD") -> list[str]:
    """知识索引校验：toml 条件解析 + 改动面冲突标记扫描。返回降级说明行。

    口径（#436 实测）：strict 解析只对顶层 knowledge.toml 且仅当 origin/main 基线
    本身可解析时才要求（基线 2026-09-04 实测不过 strict——字符串内裸换行，#465
    M-2 钉到 line 166 column 59；内容修复归 corpus 自身治理，不属合并单）；
    _meta/knowledge_toml_snippets/* 是待拼接片段，本就不保证独立可解析，一律只做
    冲突标记扫描。
    """
    import tomllib
    notes: list[str] = []
    toplevel = Path(git(clone, "rev-parse", "--show-toplevel").stdout.strip())
    baseline_err = _toml_err(clone, "origin/main:knowledge.toml")
    if baseline_err is None:
        raw = (toplevel / "knowledge.toml").read_bytes()
        try:
            tomllib.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise FailClosed(f"knowledge.toml strict 解析失败: {exc!r}") from exc
    else:
        notes.append(f"knowledge.toml 基线不过 strict TOML（{baseline_err}）"
                     "——降级为冲突标记校验（内容修复归 corpus 治理）")
    changed = git(clone, "diff", "--name-only", range_ref).stdout.splitlines()
    for rel in changed:
        if not rel.endswith((".md", ".toml")):
            continue
        wf = toplevel / rel
        if not wf.exists():
            continue
        for i, ln in enumerate(wf.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if ln.startswith(("<<<<<<< ", ">>>>>>> ")) or ln.rstrip() == "=======":
                raise FailClosed(f"残留冲突标记 {rel}:{i}")
    return notes


# ---------------------------------------------------------------- 启动自愈与克隆就绪
def selfheal(clone: Path) -> list[str]:
    """启动自愈（#445④⑤，13:29 残留 0 字节 index.lock+残留合并态两代实录解毒）：
    清残锁→merge --abort 回滚残留合并态（失败机械清场）→reset --hard 清脏树→
    clean -fd 清未跟踪残留（#465⑫：reset --hard 只清 tracked，未跟踪文件同样
    触发「would be overwritten by merge」拒绝）。

    临时克隆为本脚本私产（固定路径、单写者），残锁按陈旧垃圾直接清；返回实际
    修复动作行（无残留=空表，reset --hard/clean 照跑但不入账）。"""
    acts: list[str] = []
    residue = False
    lock = clone / ".git" / "index.lock"
    if lock.exists():
        lock.unlink(missing_ok=True)
        acts.append("清残留 index.lock")
        residue = True
    if (clone / ".git" / "MERGE_HEAD").exists():
        git(clone, "merge", "--abort", check=False)
        if (clone / ".git" / "MERGE_HEAD").exists():  # abort 被现场绊住→机械清场
            for st in ("MERGE_HEAD", "MERGE_MSG", "MERGE_MODE"):
                (clone / ".git" / st).unlink(missing_ok=True)
            acts.append("merge --abort 失败，机械清除合并态文件")
        else:
            acts.append("merge --abort 回滚残留合并态")
        residue = True
    st_out = git(clone, "status", "--porcelain", check=False).stdout
    if st_out.strip():
        residue = True
    if any(ln.startswith("??") for ln in st_out.splitlines()):
        git(clone, "clean", "-fdq", check=False)
        acts.append("clean -fd 清未跟踪残留")
    git(clone, "reset", "--hard", check=False)
    if residue:
        acts.append("reset --hard 清工作树")
    return acts


def _set_identity(clone: Path) -> None:
    """临时克隆 git 身份（#445②：merge commit 必需；源=主工作树配置，缺省兜底）。

    13:06:20 实录「Committer identity unknown」=drive 路径漏设+本机无全局身份。"""
    git(clone, "config", "user.name",
        git(CORPUS_CLONE, "config", "user.name", check=False).stdout.strip() or "ModelBridge Dispatcher")
    git(clone, "config", "user.email",
        git(CORPUS_CLONE, "config", "user.email", check=False).stdout.strip() or "dispatcher@modelbridge.local")


def _apply_sparse(clone: Path) -> None:
    """稀疏检出排除各平台 heavy 档案目录（#445①实测补强：main 树 228,508 文件，
    全量落盘 ~5min 必超 120s；合并通路只需知识文本物化——冲突消解与索引扫描只读
    *.md/*.toml，heavy 目录只进索引不落盘）。幂等；模式语义已 fixture 实证。"""
    git(clone, "sparse-checkout", "set", "--no-cone",
        "/*", "!/*/*/decompiled", "!/*/*/docs-portal", "!/*/*/install", "!/*/*/pmllib")


def ensure_clone(remote: str, clone: Path | None = None) -> Path:
    """临时克隆就绪（#445 重排）：⑤自愈先行→复用/新建→①longpaths+稀疏→②身份→③fetch。

    新建随 ``clone -c core.longpaths=true`` 注入+仓级持久化，复用路径幂等补设
    （longpaths 只在仓级 config，残留克隆若缺则 checkout 长路径必炸）；fetch 放
    checkout 之前，调用方以 fetch 后的新鲜引用复算待合（#445③）。"""
    if clone is None:
        clone = TEMP_CLONE
    if (clone / ".git").exists():
        for a in selfheal(clone):  # ⑤：残锁/残留合并态/脏树，清完再干活
            log(f"自愈 {a}")
        git(clone, "remote", "set-url", "origin", remote)
        git(clone, "config", "core.longpaths", "true")  # ①：复用路径幂等补设
        _apply_sparse(clone)  # ①：幂等（存量满树复用时先裁剪再 checkout）
        git(clone, "fetch", "--prune", "origin")  # ③：fetch 先于待合复算与 checkout
    else:
        if clone.exists():  # 半拉子残树（clone 中途崩）——强删（T3 发现1：rmdir 不可用）
            _force_rmtree(clone)
        clone.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "-c", "core.longpaths=true", "clone", "--no-checkout",
                        remote, str(clone)],
                       capture_output=True, text=True, check=True, timeout=GIT_TIMEOUT * 3,
                       env={**os.environ, "GIT_LFS_SKIP_SMUDGE": "1"})
        git(clone, "config", "core.longpaths", "true")  # ①：仓级持久化（checkout 长路径必需）
        _apply_sparse(clone)  # ①：先定稀疏再 checkout（228k 全量落盘必超 120s）
        git(clone, "fetch", "--prune", "origin")
    _set_identity(clone)  # ②：merge commit 必需
    git(clone, "checkout", "-f", "-B", "merge-work", "origin/main")
    return clone


def _force_rmtree(path: Path) -> None:
    """强删树：git 对象文件只读（-r--r--r--），Windows 直删 PermissionError——
    onerror chmod 后重删（#436 T3 发现1 第二形态；ignore_errors 会静默留残）。"""
    def _force(func, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass
    try:
        shutil.rmtree(path, onexc=_force)  # Python≥3.12
    except TypeError:
        shutil.rmtree(path, onerror=_force)  # Python 3.11


def _cleanup_temp() -> None:
    """成功收尾删临时树（稳态删除；只读对象也删得净——见 _force_rmtree）。"""
    if TEMP_CLONE.exists():
        _force_rmtree(TEMP_CLONE)


# ---------------------------------------------------------------- 畸形分支本地预检门（#480⑭）
def precheck_threshold(base_count: int) -> int:
    """#480⑭：删除文件数拦截阈 = max(50, 分母(merge-base 树文件数) 的 1%)。"""
    return max(PRECHECK_DEL_FILES_FLOOR, int(base_count * PRECHECK_DEL_FILES_PCT))


def precheck_branch(clone: Path, branch: str) -> tuple[bool, str]:
    """#480⑭：合并每支 sync/* 前的本地畸形预检——重计算前置本地，服务器永不算
    病态 diff（2026-09-05 t473 事故：sync 分支 42d227761 树仅 2 文件=相对其父误删
    228,508 文件，自动并入后千万行 diff 把 NAS Gitea 算到「merge POST 挂死」+整机
    失联）。判据（对 merge-base..origin/<branch>，按重计算量升序逐门）：
    1. merge-base 求不出（无共同祖先）→ 拦截（来历不明支不送服务器）；
    2. 删除文件数 > max(50, merge-base 树文件数的 1%) → 拦截。``diff --name-status``
       纯树比对零 blob 读——病态支在此已被拦，blob 级重计算永不发生；
    3. 删除行数 > 100k → 拦截（仅文件数过关后才算 ``--numstat``，正常支 diff 小，
       本地瞬间）。
    返回（放行?, 拦截理由或放行口径）。"""
    mb = git(clone, "merge-base", "HEAD", f"origin/{branch}", check=False)
    if mb.returncode != 0:
        return False, "merge-base 求不出（无共同祖先）"
    base_ref = mb.stdout.strip()
    base_count = len(git(clone, "ls-tree", "-r", "--name-only", base_ref).stdout.splitlines())
    thr = precheck_threshold(base_count)
    del_files = sum(1 for ln in git(clone, "diff", "--name-status",
                                    f"{base_ref}..origin/{branch}").stdout.splitlines()
                    if ln.startswith("D\t"))
    if del_files > thr:
        return False, (f"删除文件数 {del_files} > 阈 {thr}"
                       f"（max({PRECHECK_DEL_FILES_FLOOR}, merge-base 树 {base_count} 文件的"
                       f" {int(PRECHECK_DEL_FILES_PCT * 100)}%)）")
    del_lines = 0
    for ln in git(clone, "diff", "--numstat", f"{base_ref}..origin/{branch}").stdout.splitlines():
        parts = ln.split("\t")
        if len(parts) >= 2 and parts[1] != "-":
            del_lines += int(parts[1])
    if del_lines > PRECHECK_DEL_LINES_MAX:
        return False, f"删除行数 {del_lines} > {PRECHECK_DEL_LINES_MAX}"
    return True, f"删除 {del_files} 文件/{del_lines} 行（阈 {thr} 文件/{PRECHECK_DEL_LINES_MAX} 行）"


# ---------------------------------------------------------------- 合并核心
_CAT_ENTRY_RE = re.compile(r"^\s*-\s*\[[^\]]+\]\(([^)\s]+)\)")


def dedup_catalog(clone: Path) -> list[str]:
    """#551 M-B：CATALOG.md 同链接目标条目去重，保留末次出现（末次=最新勘正版，
    t521 三版 :461/:463/:464 时序在卷）。REWORK 轮重建同名 sync 分支（历史不含
    已合 blob）全量重并时，add/add 真分叉 keep-both 会把新旧两版条目都留下
    （34 窗 t546 实录 corpus CATALOG :471 旧版@5ed5f7c + :473 新版@1641b9e 并存，
    旧版还携带已被 REWORK-1 勘正的失实表述；corpus main 实测 4 目标 7 行冗余）
    ——每轮实质合并收尾机械清扫，移除行落痕返回；无冗余零动作幂等。"""
    top = git(clone, "rev-parse", "--show-toplevel").stdout.strip()
    wf = Path(top) / "CATALOG.md"
    if not wf.exists():
        return []
    lines = wf.read_text(encoding="utf-8", errors="replace").splitlines()
    last: dict[str, int] = {}
    for i, ln in enumerate(lines):
        m = _CAT_ENTRY_RE.match(ln)
        if m:
            last[m.group(1)] = i
    drop = [i for i, ln in enumerate(lines)
            if (m := _CAT_ENTRY_RE.match(ln)) and last[m.group(1)] != i]
    if not drop:
        return []
    dropped = set(drop)
    wf.write_text("\n".join(ln for i, ln in enumerate(lines) if i not in dropped) + "\n",
                  encoding="utf-8", newline="")
    git(clone, "add", "--", "CATALOG.md")
    targets = sorted({_CAT_ENTRY_RE.match(lines[i]).group(1) for i in drop})
    return [f"CATALOG 去重（#551 M-B）：移除 {len(drop)} 行旧版重复条目"
            f"（同名链接目标保留末次版本）: {', '.join(Path(t).name for t in targets)}"]


def merge_all(clone: Path, branches: list[str]) -> tuple[list[str], int]:
    """逐支 merge --no-ff；返回（落痕行, 实质合并数）。

    每支合并前先过 #480⑭ 本地预检门（畸形删除支 fail-closed 跳过不入
    merged-auto——跳支不停跑，其余支照常；拦截汇总行由本函数追加，cmd_run/cmd_drive
    落 corpus-merge.log）。冲突按协议消解，白名单外 fail-closed；内容已含 main 的
    误列支（tip 非祖先）空判幂等跳过且不计入实质合并（#445⑥，t433 实录）。"""
    done: list[str] = []
    blocked: list[str] = []
    n_merged = 0
    for b in branches:
        base = git(clone, "merge-base", "--is-ancestor", f"origin/{b}", "HEAD", check=False)
        if base.returncode == 0:
            done.append(f"{b} 已合/同址——幂等跳过")
            continue
        ok, detail = precheck_branch(clone, b)
        if not ok:
            blocked.append(b)
            done.append(f"{b} 预检拦截（{detail}）——fail-closed 跳过，不入 merged-auto")
            continue
        msg = (f"merge: {b}——corpus 自动并入（工单 #436 协调人授权 2026-09-04；"
               f"冲突按 keep-both/演进更替机械消解）")
        proc = git(clone, "merge", "--no-ff", "--no-edit", "-m", msg, f"origin/{b}", check=False)
        if proc.returncode != 0:
            conflicted = [ln for ln in git(clone, "diff", "--name-only", "--diff-filter=U").stdout.splitlines() if ln]
            if not conflicted:
                # #465⑫：非冲突失败=现场脏（28 窗 01:14 实录 transient「local changes
                # would be overwritten」，同一克隆下轮自愈即过）——自愈后原地重试一次，
                # 仍非冲突失败才 fail-closed（确定性错误多烧一次自愈可忽略）
                for a in selfheal(clone):
                    log(f"合并重试前自愈 {a}")
                proc = git(clone, "merge", "--no-ff", "--no-edit", "-m", msg, f"origin/{b}", check=False)
                if proc.returncode != 0:
                    conflicted = [ln for ln in
                                  git(clone, "diff", "--name-only", "--diff-filter=U").stdout.splitlines() if ln]
                    if not conflicted:
                        raise FailClosed(f"{b}: 合并失败且非冲突（{_TOKEN_RE.sub('<redacted>', proc.stderr[:200])}）")
        if proc.returncode == 0:
            # ⑥内容级幂等：合并提交对 HEAD 零改动=分支内容已含（tip 非祖先的误列），
            # 回退空合并不入账——绝不为旧账制造空 PR/空推送
            if git(clone, "diff-tree", "-r", "--quiet", "HEAD^1", "HEAD", check=False).returncode == 0:
                git(clone, "reset", "--hard", "HEAD^1")
                done.append(f"{b} 内容已含 main（tip 非祖先误列）——空判幂等跳过")
                continue
            done.append(f"{b} 合并 OK")
            n_merged += 1
            continue
        try:
            for p in conflicted:
                decision = resolve_conflict(clone, p, b)
                done.append(f"{b} 消解 {decision}")
            if git(clone, "diff", "--name-only", "--diff-filter=U").stdout.strip():
                raise FailClosed(f"{b}: 消解后仍有未合路径——fail-closed")
            git(clone, "commit", "--no-edit")
        except FailClosed:
            git(clone, "merge", "--abort", check=False)  # 现场回滚：绝不留半合并状态
            raise
        done.append(f"{b} 合并 OK（含 {len(conflicted)} 处消解）")
        n_merged += 1
        index_check(clone, "HEAD^1..HEAD")  # 只扫当支 footprint；降级 notes 由终检统一发
    if n_merged:  # #551 M-B：合并收尾机械清扫——CATALOG 同目标旧版条目去重（amend 入账）
        dlines = dedup_catalog(clone)
        if dlines:
            git(clone, "commit", "--amend", "--no-edit")
            done.extend(dlines)
    if blocked:  # #480⑭ 降载留痕：拦截汇总行（HUD/patrol 经 [CORPUS] 透传可读）
        done.append(f"本地预检拦截 {len(blocked)} 支（不入 merged-auto，留人工）: {', '.join(blocked)}")
    return done, n_merged


# ---------------------------------------------------------------- Gitea API
def _credential() -> str:
    out = subprocess.run(["git", "credential", "fill"],
                         input=f"protocol=http\nhost={GITEA_HOST}\nusername=tianshuai\n",
                         capture_output=True, text=True, encoding="utf-8").stdout
    pw = next((ln.split("=", 1)[1] for ln in out.splitlines() if ln.startswith("password=")), "")
    if not pw:
        raise FailClosed("git credential fill 未取到凭据")
    return base64.b64encode(f"tianshuai:{pw}".encode()).decode()


def api(method: str, path: str, payload: dict | None, auth: str) -> tuple[int, object]:
    req = urllib.request.Request(f"{API}{path}", method=method)
    req.add_header("Authorization", f"Basic {auth}")
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req.add_header("Content-Type", "application/json; charset=utf-8")
    try:
        with urllib.request.urlopen(req, data, timeout=API_TIMEOUT_S) as resp:
            body = resp.read().decode("utf-8")
            return resp.status, (json.loads(body) if body else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw or "{}")
        except json.JSONDecodeError:
            return exc.code, {"raw": raw}
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError) or "timed out" in str(exc.reason):
            raise ApiTimeout(f"{method} {path.split('?')[0]} 超时 {API_TIMEOUT_S}s") from exc
        raise
    except TimeoutError as exc:
        # 3.10+ 读超时直接抛 TimeoutError（socket.timeout 别名）——服务端可能仍完成
        raise ApiTimeout(f"{method} {path.split('?')[0]} 超时 {API_TIMEOUT_S}s") from exc


def _find_open_pr_by_head(head: str, auth: str) -> dict | None:
    """#465⑨：按 head 分支名在 open PR 里找已建成 PR（建 PR POST 客户端超时、
    服务端实际建成的响应丢失型场景——28 窗 PR #9/#10 实录）。"""
    code, pulls = api("GET", f"/repos/{CORPUS_REPO}/pulls?state=open&limit=50", None, auth)
    if code != 200 or not isinstance(pulls, list):
        return None
    for p in pulls:
        if isinstance(p, dict) and p.get("head", {}).get("ref") == head:
            return p
    return None


def _merge_stall_entries(st: dict) -> dict:
    """#474 M-3：取账本 mergeStall 段（缺型回空，不咬其余键）。"""
    v = st.get("mergeStall")
    return v if isinstance(v, dict) else {}


def _merge_stall_tick(num: int) -> None:
    """#474 M-3：PR 合并 POST 超时连计+1；达 MERGE_STALL_CAP 置冷却+升级行一次。

    背景（09-05 实录，corpus-merge.log 00:48→07:28）：corpus 仓 22.8 万文件规模下
    Gitea merge POST 服务端 >240s 真挂起——#465⑨ 读态对账只防「响应丢失型成功」
    （GET 见 merged 即收口），防不了「响应也丢、merge 也没成」形态：每轮 housekeep
    重烧 240s×6 还把 housekeep 整体顶到 rc=143、gc 超时（05:35 实录）。熔断=冷却窗
    内该 PR 不再尝试，快败快报留人工。"""
    st = _load_merge_state()
    entries = _merge_stall_entries(st)
    ent = entries.get(str(num)) or {}
    ent["consec"] = int(ent.get("consec") or 0) + 1
    ent["lastTs"] = time.strftime("%Y-%m-%d %H:%M:%S")
    if ent["consec"] >= MERGE_STALL_CAP and not ent.get("until"):
        ent["until"] = time.time() + MERGE_STALL_COOLDOWN_H * 3600
        log(f"ESCALATION PR #{num} 合并 POST 连续 {ent['consec']} 轮超时（{API_TIMEOUT_S}s/轮）"
            f"——服务端疑似挂起：熔断 {MERGE_STALL_COOLDOWN_H:.0f}h 留待人工"
            "（人工在 Gitea 合并/关闭后下轮开机对账自清；冷却满每窗试探一轮）")
    entries[str(num)] = ent
    st["mergeStall"] = entries
    _save_merge_state(st)


def _merge_stall_clear(num: int) -> None:
    """#474 M-3：PR 合并成功（含响应丢失型对账收口）清其熔断账。"""
    st = _load_merge_state()
    entries = _merge_stall_entries(st)
    if str(num) in entries:
        entries.pop(str(num))
        st["mergeStall"] = entries
        _save_merge_state(st)


def _merge_pr_with_reconcile(num: int, auth: str) -> bool:
    """合并 PR #num（#465⑨）：超时/405 每轮先 GET 读态对账——merged=响应丢失型
    成功即收口；mergeable=False=确定性冲突即停；其余退避重试。预算将尽 fail-closed
    留下轮开机对账续合。#474 M-3：同 PR 连续 ≥MERGE_STALL_CAP 轮 POST 超时 →
    冷却窗内直接 FailClosed 快败快报（真挂起不再每轮烧满 API 窗）；冷却满清账放行
    试探一轮，再挂起须重满 CAP。"""
    stall = _merge_stall_entries(_load_merge_state()).get(str(num)) or {}
    if int(stall.get("consec") or 0) >= MERGE_STALL_CAP:
        until = float(stall.get("until") or 0)
        if time.time() < until:
            raise FailClosed(f"PR #{num} 合并熔断冷却中（连续 {stall['consec']} 轮 POST 超时，"
                             f"至 {time.strftime('%H:%M', time.localtime(until))}）"
                             "——留待人工过问 corpus 仓")
        _merge_stall_clear(num)  # 冷却满——清账放行试探
    for i in range(1, API_RETRY_ROUNDS + 1):
        if not _budget_left():
            raise FailClosed(f"PR #{num} 合并前 run 预算将尽（{RUN_BUDGET_S}s 窗）——留下轮对账续合")
        code: int | None
        try:
            code, _resp = api("POST", f"/repos/{CORPUS_REPO}/pulls/{num}/merge", {"Do": "merge"}, auth)
        except ApiTimeout as exc:
            code = None
            _merge_stall_tick(num)  # #474 M-3：真挂起连计
            log(f"PR #{num} 合并 POST 第 {i} 轮超时（{exc}）——读态对账")
        if code in (200, 201):
            _merge_stall_clear(num)  # #474 M-3：成功即清熔断账
            log(f"PR #{num} 已合并（Do=merge）")
            return True
        gcode, pr = api("GET", f"/repos/{CORPUS_REPO}/pulls/{num}", None, auth)
        if gcode == 200 and isinstance(pr, dict):
            if pr.get("merged"):
                _merge_stall_clear(num)  # #474 M-3：人工合并过也清账
                log(f"PR #{num} 对账发现已合并（响应丢失型成功）")
                return True
            if code == 405 and pr.get("mergeable") is False:
                raise FailClosed(f"PR #{num} 与 main 冲突/落后——确定性失败，留待人审")
        time.sleep(API_RETRY_INTERVAL * i)
    raise FailClosed(f"PR #{num} 合并 {API_RETRY_ROUNDS} 连败——留待人工")


def reconcile_merged_auto_prs(auth: str | None = None) -> bool:
    """#465⑩：开机对账——续合远端 open 的 merged-auto 孤儿 PR（60s 客户端超时但
    服务端已建成实录：PR #9/#10）并删头分支。老号先合（merged-auto 内容序=生成序，
    后支包含前支内容）。全部未续合 → FailClosed 防增殖暂停本轮 fresh 合并。
    返回是否有续合动作。"""
    auth = auth or _credential()
    code, pulls = api("GET", f"/repos/{CORPUS_REPO}/pulls?state=open&limit=50", None, auth)
    if code != 200 or not isinstance(pulls, list):
        return False  # 列表拿不到=无对账能力，交常规流程
    orphans = sorted(
        (p for p in pulls if isinstance(p, dict)
         and str(p.get("head", {}).get("ref", "")).startswith(f"{MERGE_BRANCH}-")
         and not p.get("merged")),
        key=lambda p: p.get("number") or 0)
    acted = False
    for p in orphans:
        num = p.get("number")
        head_ref = p["head"]["ref"]
        if not _budget_left():
            raise FailClosed(f"对账续合 PR #{num} 前 run 预算将尽——留下轮")
        log(f"对账：发现未合 merged-auto 孤儿 PR #{num}（head={head_ref}）——续合")
        try:
            if _merge_pr_with_reconcile(num, auth):
                api("DELETE", f"/repos/{CORPUS_REPO}/branches/{head_ref}", None, auth)
                acted = True
        except FailClosed as exc:
            log(f"对账续合 PR #{num} 未成：{exc}")
    if orphans and not acted:
        raise FailClosed(f"merged-auto 孤儿 PR {len(orphans)} 支均未续合——"
                         "防增殖暂停本轮 fresh 合并（人工过问 corpus 仓 open PR）")
    return acted


def push_direct_main(clone: Path, n_branches: int,
                     now: float | None = None) -> bool:
    """#480⑮：直推 main 优先通道——本地合并完成后先试 ``git push origin HEAD:main``，
    成功=零 PR 零服务端 diff/mergeable 重算（PR 通道服务端必算 mergeable，228k 树
    即 t473 挂死表象源头；重计算前置本地）。被拒（main 分支保护白名单未放行）落痕
    「被拒→回落」返回 False，由 push_main_then_pr 走原 PR 通道——未放行时行为与
    旧通道完全一致。白名单放行=协调人 Gitea UI 动作（调度席不可代办）。
    #538 M-2：保护签名被拒（stderr 含 hook declined/protected）落 directPushRejTs
    记忆进退避账本——记忆窗内跳过直推直落 PR 通道（落痕「跳过直推」，
    不再每轮白挨必拒 push），超窗自动恢复试探（放行后无需人工清状态）；直推成功
    即清记忆；非保护签名（fetch first 等瞬态）不记忆。账本缺失/损坏 fail-open=
    无记忆照试。now 可注入供自检（缺省取当前时刻）。
    #596 M-2：连拒指数退避——directPushRejCount 计连续保护被拒次数，窗长取
    DIRECT_PUSH_BACKOFF_H 第 min(count, len) 档（6h→24h→72h 封顶）；旧账无
    count 形按首拒 6h 档兼容；成功清 ts+count；瞬态拒不记忆亦不计数。"""
    st = _load_merge_state()
    try:
        rej_ts = time.mktime(time.strptime(st.get("directPushRejTs") or "",
                                           "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        rej_ts = None
    try:
        rej_n = int(st.get("directPushRejCount") or 0)
    except (TypeError, ValueError):
        rej_n = 0
    cur = time.time() if now is None else now
    if rej_ts is not None:
        # #596 M-2：窗长按连拒次数进档；旧账无 count（rej_n=0）按首拒 6h 档兼容
        window_h = DIRECT_PUSH_BACKOFF_H[min(max(rej_n, 1),
                                            len(DIRECT_PUSH_BACKOFF_H)) - 1]
        if (cur - rej_ts) < window_h * 3600:
            log(f"跳过直推 main（上次保护被拒 {(cur - rej_ts) / 3600:.1f}h 前，"
                f"<{window_h:.0f}h 退避窗，连拒 {max(rej_n, 1)} 次，"
                f"#538+#596）——直落 PR 通道")
            return False
    proc = git(clone, "push", "origin", "HEAD:main", check=False)
    if proc.returncode == 0:
        log(f"PUSH 直推 main OK（携带 {n_branches} 支）——零 PR 零服务端 diff 重算（#480 直推通道）")
        if st.get("directPushRejTs") or st.get("directPushRejCount"):
            st.pop("directPushRejTs", None)
            st.pop("directPushRejCount", None)
            _save_merge_state(st)
        return True
    err = f"{proc.stderr or ''}{proc.stdout or ''}"
    if "hook declined" in err or "protected" in err:
        st["directPushRejTs"] = time.strftime("%Y-%m-%d %H:%M:%S",
                                              time.localtime(cur))
        st["directPushRejCount"] = rej_n + 1
        _save_merge_state(st)
    log(f"直推 main 被拒（rc={proc.returncode}，保护未放行或 main 已前进）——回落 推分支+PR 通道")
    return False


def push_main_then_pr(clone: Path, n_branches: int,
                      now: float | None = None) -> str:
    """#480⑮：直推优先→PR fallback 编排。返回 RUN DONE 落点（'direct:main' 或
    PR url）——直推成功行与 PR fallback 行分列落痕，HUD/patrol 可读。
    #538 M-2：now 透传 push_direct_main（被拒记忆窗判定可注入供自检）。"""
    if push_direct_main(clone, n_branches, now=now):
        return "direct:main"
    return push_and_merge_pr(clone, n_branches)


def push_and_merge_pr(clone: Path, n_branches: int) -> str:
    """推合并分支→建 PR→合并（main 有分支保护，先例 PR #1）→删分支。返回 PR url。

    #465⑨：建 PR 超时/失败先对账服务端是否已建成（响应丢失型），找回即续合。"""
    auth = _credential()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    head = f"{MERGE_BRANCH}-{stamp}"
    git(clone, "push", "origin", f"HEAD:refs/heads/{head}")
    log(f"PUSH 合并分支 {head}（携带 {n_branches} 支）")
    title = f"merge: corpus 自动并入 {n_branches} 支 sync/*（工单 #436 授权）"
    body = (f"corpus_auto_merge.py run 自动合并 {n_branches} 支未合 sync/* 分支"
            f"（按（日期,票号）升序逐支 --no-ff；冲突 keep-both/演进更替机械消解，"
            f"toml+冲突标记校验 PASS）。授权：协调人 2026-09-04 issue #436。")
    pr: dict | None = None
    via_reconcile = False
    try:
        code, resp = api("POST", f"/repos/{CORPUS_REPO}/pulls",
                         {"title": title, "body": body, "head": head, "base": "main"}, auth)
        if code in (200, 201) and isinstance(resp, dict):
            pr = resp
    except ApiTimeout as exc:
        log(f"建 PR POST 超时（{exc}）——对账服务端是否已建成（#465：60s 客户端超时"
            "但 PR #9/#10 实际建成的响应丢失型）")
    if pr is None:
        time.sleep(RECONCILE_WAIT_S)
        found = _find_open_pr_by_head(head, auth)
        if found is not None:
            pr = found
            via_reconcile = True
    if not isinstance(pr, dict) or not pr.get("number"):
        raise FailClosed(f"建 PR 失败（含超时对账无果）head={head}")
    num, url = pr["number"], pr.get("html_url", "")
    log(f"PR #{num} 已建 {url}" + ("（超时后对账找回——响应丢失型）" if via_reconcile else ""))
    _merge_pr_with_reconcile(num, auth)
    api("DELETE", f"/repos/{CORPUS_REPO}/branches/{head}", None, auth)
    return url


# ---------------------------------------------------------------- 子命令
def _load_merge_state() -> dict:
    """#448 M-2：读退避账本；缺失/损坏=无失败记忆（fail-open 宁重试不误退避）。"""
    try:
        st = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_merge_state(st: dict) -> None:
    DISPATCH_DIR.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(st, ensure_ascii=False, indent=1) + "\n",
                          encoding="utf-8")


def _backoff_active(st: dict, now: float | None = None) -> bool:
    """#448 M-2：连续失败 ≥BACKOFF_AFTER 且距上次失败 <BACKOFF_COOLDOWN_H → 冷却中。"""
    if int(st.get("consecFails") or 0) < BACKOFF_AFTER:
        return False
    try:
        ts = time.mktime(time.strptime(st.get("lastFailTs") or "",
                                       "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return False
    return ((now if now is not None else time.time()) - ts) < BACKOFF_COOLDOWN_H * 3600


def _state_finish(st: dict, ok: bool) -> None:
    """#448 M-2：run 各出口的账本收口——成功清零（consecFails/lastOkTs）；
    失败 +1 并在恰达 BACKOFF_AFTER 那轮打 ESCALATION 升级行（升级只宣告一次，
    之后每轮 [BACKOFF] skip 行落痕，属报警语义「宁多触发」同 patrol DISPATCH-STALL）。
    #551 M-A：写回基线改为盘上最新账本（load-modify-save）——run 中段
    push_direct_main 可能已另行 load→写 directPushRejTs→save（#538 M-2），
    用 run 起点的 st 整体覆写会把该键抹掉（34 窗 16:47→22:46 六次直推被拒
    零记忆的根因）；st 参数保留只为签名兼容，不再作写回基线。"""
    st = _load_merge_state()
    now_s = time.strftime("%Y-%m-%d %H:%M:%S")
    if ok:
        st["consecFails"] = 0
        st["lastOkTs"] = now_s
    else:
        st["consecFails"] = int(st.get("consecFails") or 0) + 1
        st["lastFailTs"] = now_s
        if st["consecFails"] == BACKOFF_AFTER:
            log(f"ESCALATION corpus 合并连续 {BACKOFF_AFTER} 次失败——进入 "
                f"{BACKOFF_COOLDOWN_H:.0f}h 退避（冷却满每轮试探一次）；"
                "请人工过问 _dispatch/corpus-merge.log")
    _save_merge_state(st)


def cmd_run(dry_run: bool) -> int:
    global _RUN_STARTED  # noqa: PLW0603 — #465⑩ run 预算起点（self-test 不经此路径）
    _RUN_STARTED = time.monotonic()
    st = _load_merge_state()
    if not CORPUS_CLONE.exists():
        log(f"本地 corpus 克隆缺失 {CORPUS_CLONE}——fail-closed")
        _state_finish(st, ok=False)
        return 2
    git(CORPUS_CLONE, "fetch", "--prune", "origin", check=False)
    pool = unmerged_sync_branches(CORPUS_CLONE, keep_artifacts=True)
    art = [b for b in pool if MERGE_ARTIFACT_RE.match(b)]
    pending = [b for b in pool if not MERGE_ARTIFACT_RE.match(b)]
    if art:  # #465⑪：产物分支绝不作输入——剔除落痕，未合孤儿走开机对账续合
        log(f"剔除 {len(art)} 支 merged-auto 产物分支（不作合并输入）: {', '.join(art)}")
    if not pool:
        log("待合 0 支——幂等跳过")
        _state_finish(st, ok=True)
        return 0
    if pending:
        log(f"待合 {len(pending)} 支：{', '.join(pending)}")
    if dry_run:
        return 0
    try:
        if reconcile_merged_auto_prs():  # #465⑩：孤儿 PR 续合成功→main 前进→复算待合
            git(CORPUS_CLONE, "fetch", "--prune", "origin", check=False)
            pending = unmerged_sync_branches(CORPUS_CLONE)  # 默认已滤产物分支
            if not pending:
                log("对账续合后待合 0 支——幂等退出")
                _state_finish(st, ok=True)
                return 0
            log(f"对账续合后仍待合 {len(pending)} 支：{', '.join(pending)}")
        if _backoff_active(st):
            # #448 M-2：冷却期跳过临时克隆重试（27 窗 11 连败×每轮 120s 级 checkout 空烧消除）；
            # 待合清单照常列出新账——冷却满下轮试探，人工立即重试可删状态文件
            log(f"[BACKOFF] 连续 {st.get('consecFails')} 次合并失败，冷却中（上次失败 "
                f"{st.get('lastFailTs')}，{BACKOFF_COOLDOWN_H:.0f}h 内不重试）——"
                f"下轮试探；人工立即重试可删 {STATE_PATH.name}")
            return 0
        clone = ensure_clone(CORPUS_URL)
        fresh_pool = unmerged_sync_branches(clone, keep_artifacts=True)  # ③：ensure_clone 已 fetch
        fresh = [b for b in fresh_pool if not MERGE_ARTIFACT_RE.match(b)]
        stale = [b for b in pending if b not in fresh]
        if stale:
            log(f"③复算剔除 {len(stale)} 支旧账（临时克隆 fetch 后已非待合）: {', '.join(stale)}")
        if not fresh:
            log("fetch 后复算待合 0 支——幂等退出")
            _cleanup_temp()
            _state_finish(st, ok=True)
            return 0
        lines, n_merged = merge_all(clone, fresh)
        for ln in lines:
            log(ln)
        if n_merged == 0:
            log("实质合并 0 支（其余内容已含 main，⑥空判幂等）——不推不 PR 幂等退出")
            _cleanup_temp()
            _state_finish(st, ok=True)
            return 0
        for ln in index_check(clone):
            log(ln)
        url = push_main_then_pr(clone, n_merged)  # #480⑮：直推优先，被拒回落 PR
        log(f"RUN DONE {url}")
        _cleanup_temp()
        _state_finish(st, ok=True)
        return 0
    except FailClosed as exc:
        # fail-closed：临时树保留现场（含已合进度，供下轮续跑与人工排查）；
        # 下轮 ensure_clone 的 selfheal 先行清场——残锁/合并态不再连环撞（#445④⑤）
        log(f"FAIL-CLOSED {exc}")
        _state_finish(st, ok=False)
        return 1
    except ApiTimeout as exc:
        # #465⑧：对账/读态 GET 超时也按失败收口（写路径超时已在各步内对账消化）
        log(f"FAIL-CLOSED ApiTimeout: {exc}——留下轮开机对账续合")
        _state_finish(st, ok=False)
        return 1
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        # 快败快报（#445①）：超时/锁冲突等硬错误也落痕一行，不再静默死在钩子里
        log(f"FAIL-CLOSED {type(exc).__name__}: {_TOKEN_RE.sub('<redacted>', str(exc)[:300])}")
        _state_finish(st, ok=False)
        return 1


def cmd_drive(clone: Path, remote: str | None) -> int:
    """对既有克隆跑合并核心（#436 积压批次；self-test 复用）。"""
    try:
        for a in selfheal(clone):  # ⑤：drive 同病（13:06 实录撞残场）
            log(f"drive 自愈 {a}")
        if remote:
            git(clone, "remote", "set-url", "origin", remote)
            git(clone, "fetch", "--prune", "origin")
        _set_identity(clone)  # ②：drive 路径身份（13:06:20 实录 identity unknown）
        pending = unmerged_sync_branches(clone)
        log(f"drive: 待合 {len(pending)} 支")
        lines, n_merged = merge_all(clone, pending)
        for ln in lines:
            log(ln)
        for ln in index_check(clone):
            log(ln)
        tip = git(clone, "rev-parse", "HEAD").stdout.strip()
        log(f"DRIVE DONE 实质 {n_merged} 支 tip={tip}")
    except FailClosed as exc:
        log(f"FAIL-CLOSED {exc}")
        return 1
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        log(f"FAIL-CLOSED {type(exc).__name__}: {_TOKEN_RE.sub('<redacted>', str(exc)[:300])}")
        return 1
    return 0


# ---------------------------------------------------------------- 自检
def _fixture(tmp: Path) -> Path:
    """造离线 fixture 仓：main + 多支 sync（排序/幂等/keep-both/演进更替/白名单外停住）。"""
    origin = tmp / "origin"
    origin.mkdir()
    def g(*args: str, cwd: Path = origin, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", check=check, timeout=60)
    g("init", "-q", "-b", "main", ".")
    g("config", "user.name", "fixture")
    g("config", "user.email", "fixture@local")
    (origin / "knowledge.toml").write_text('[meta]\nname = "fixture"\n', encoding="utf-8")
    ssot = origin / "platforms" / "demo" / "ssot"
    ssot.mkdir(parents=True)
    (ssot / "GLOSSARY.snapshot.md").write_text("# GLOSSARY\n\n## 基线\n\n- base entry\n", encoding="utf-8")
    tools = origin / "tools"
    tools.mkdir()
    (tools / "code.py").write_text("VALUE = 1\n", encoding="utf-8")
    g("add", "-A")
    g("commit", "-q", "-m", "base")
    glos = ssot / "GLOSSARY.snapshot.md"

    def commit_all(msg: str) -> None:
        g("add", "-A")
        g("commit", "-q", "-am", msg)

    # t101：GLOSSARY 尾追加 §A（与 t102 同点追加 → keep-both 场景）
    g("checkout", "-q", "-b", "sync/20260901-t101", "main")
    glos.write_text("# GLOSSARY\n\n## 基线\n\n- base entry\n\n## A\n\n- alpha entry\n", encoding="utf-8")
    commit_all("t101: append A")
    # t102：GLOSSARY 尾追加不同 §B + code.py 改法（供 t103 构造非知识冲突）
    g("checkout", "-q", "-b", "sync/20260902-t102", "main")
    glos.write_text("# GLOSSARY\n\n## 基线\n\n- base entry\n\n## B\n\n- beta entry\n", encoding="utf-8")
    (tools / "code.py").write_text("VALUE = 102\n", encoding="utf-8")
    commit_all("t102: append B + code 102")
    # t103：非知识文件冲突锚（tools/code.py 与 t102 互斥改法）——fail-closed 用
    g("checkout", "-q", "-b", "sync/20260903-t103", "main")
    (tools / "code.py").write_text("VALUE = 103\n", encoding="utf-8")
    commit_all("t103: code edit (non-knowledge conflict)")
    # t103c：研报「携带」支——从 main 建一支提交 report v1（同 t104 首提交同 blob）
    g("checkout", "-q", "-b", "sync/20260903-t103c", "main")
    rep = origin / "platforms" / "demo" / "api_research"
    rep.mkdir(parents=True)
    (rep / "20260904-t104-report.md").write_text("# t104 report\n\nv1 content\n", encoding="utf-8")
    commit_all("t103c: deliver report v1 (carrier)")
    # t104：研报本支——自身历史内 v1→v2 演进（t264 几何：add/add 时 ours 的 v1
    # blob 在 theirs 该路径历史中 → 演进侧整版更替）
    g("checkout", "-q", "-b", "sync/20260904-t104", "main")
    rep.mkdir(parents=True, exist_ok=True)  # checkout main 后 worktree 目录被清，需重建
    (rep / "20260904-t104-report.md").write_text("# t104 report\n\nv1 content\n", encoding="utf-8")
    commit_all("t104: deliver report v1")
    (rep / "20260904-t104-report.md").write_text("# t104 report\n\nv2 reworked\n", encoding="utf-8")
    commit_all("t104: rework report to v2")
    g("checkout", "-q", "main")
    g("clone", "-q", "--no-local", str(origin), str(tmp / "clone"))
    cl = tmp / "clone"
    g("config", "core.longpaths", "true", cwd=cl)
    g("config", "user.name", "fixture", cwd=cl)
    g("config", "user.email", "fixture@local", cwd=cl)
    g("fetch", "-q", "--prune", "origin", cwd=cl)
    return cl


def cmd_self_test() -> int:
    """离线自检二十四锚：⓪排序 ①已合跳过 ②keep-both ②b演进更替 ③失败停住
    （#445 六缺陷每缺陷一锚）④⑤残锁/合并态自愈 ①②longpaths+身份双路
    ③fetch 后复算消假待合 ⑥内容已含空判幂等 ⑧只读对象稳态删除
    ⑨#448 M-2 连败退避+达阈升级+成功清零+账本读回
    ⑩#465 产物分支不入待合 ⑪建 PR 超时对账找回 ⑫合并超时读态重试
    ⑬瞬时脏树自愈重试（未跟踪+已跟踪两形态）
    ⑭#465 M-2 TOML 降级行携带解析器行/列定位（#471 rebase 两侧合并，
    原 M-2 单侧锚10 顺延⑭避免与 M-1 ⑩撞号）
    ⑮⑯#474 M-3 同 PR 合并 POST 超时熔断（满 CAP 落账+冷却窗快败+冷却满放行）
    17-20 #480⑭ 预检门（畸形拦截/正常放行/阈值边界/删除行数拦截）
    21-22 #480⑮ 直推 main 通道（放行直推零 API/被拒回落 PR fallback）；
    23 #538 直推被拒记忆时间盒（窗内跳过/超窗试探再落记忆/瞬态拒不记忆）；
    24 #551 M-A 收口 load-modify-save（不覆写 run 中段写入的 directPushRejTs）；
    25 #551 M-B CATALOG 同目标条目去重（REWORK 重建同名支重并 keep-both 后保留末次）。"""
    ok = 0
    with tempfile.TemporaryDirectory(prefix="corpus-am-test-") as td:
        tmp = Path(td)
        global CORPUS_CLONE, TEMP_CLONE, git  # noqa: PLW0603 — 自检中把身份回读源/临时树/git 指向 fixture（隔离真仓/锚22 假打桩）
        global STATE_PATH, LOG_PATH, DISPATCH_DIR  # noqa: PLW0603 — #448 M-2 锚9 同理（隔离真账本/真日志）
        cl = _fixture(tmp)
        real_corpus = CORPUS_CLONE
        CORPUS_CLONE = tmp / "origin"
        try:
            pending = unmerged_sync_branches(cl)
            assert pending == ["sync/20260901-t101", "sync/20260902-t102", "sync/20260903-t103",
                               "sync/20260903-t103c", "sync/20260904-t104"], f"排序锚失败: {pending}"
            ok += 1
            print(f"self-test 锚0 排序 PASS: {pending}")

            # 锚2：t101+t102 同点追加真分叉 → keep-both 双保留
            lines, n = merge_all(cl, ["sync/20260901-t101", "sync/20260902-t102"])
            assert n == 2 and any("keep-both" in s for s in lines), f"keep-both 锚失败: {lines}"
            glos_txt = (cl / "platforms/demo/ssot/GLOSSARY.snapshot.md").read_text(encoding="utf-8")
            assert "alpha entry" in glos_txt and "beta entry" in glos_txt, "双保留内容缺失"
            index_check(cl)
            ok += 1
            print("self-test 锚2 未合合并 keep-both PASS")

            # 锚1：已合跳过（重复合同一支=幂等）
            lines, n = merge_all(cl, ["sync/20260901-t101"])
            assert n == 0 and any("幂等跳过" in s for s in lines), f"幂等锚失败: {lines}"
            ok += 1
            print("self-test 锚1 已合跳过 PASS")

            # 锚2b：t103c 携带 v1 先入 main，t104（自身历史 v1→v2 演进）合并时
            # add/add 且 ours blob 在 theirs 路径历史中 → 演进侧整版更替取 theirs
            lines, n = merge_all(cl, ["sync/20260903-t103c", "sync/20260904-t104"])
            assert n == 2 and any("演进侧整版更替" in s for s in lines), f"演进更替锚失败: {lines}"
            rep_txt = (cl / "platforms/demo/api_research/20260904-t104-report.md").read_text(encoding="utf-8")
            assert "v2 reworked" in rep_txt and "v1 content" not in rep_txt, "演进版未整替"
            index_check(cl)
            ok += 1
            print("self-test 锚2b 演进更替 PASS")

            # 锚3：非 knowledge 冲突 → fail-closed，HEAD 不动、无未合路径残留
            before = git(cl, "rev-parse", "HEAD").stdout.strip()
            try:
                merge_all(cl, ["sync/20260903-t103"])
                raise AssertionError("白名单外冲突未被拦截")
            except FailClosed as exc:
                assert "非 knowledge" in str(exc), f"拦截理由异常: {exc}"
            assert git(cl, "rev-parse", "HEAD").stdout.strip() == before, "fail-closed 后 HEAD 漂移"
            assert not git(cl, "diff", "--name-only", "--diff-filter=U").stdout.strip(), "未合路径残留"
            ok += 1
            print("self-test 锚3 失败停住 PASS")

            # ---- #445 六缺陷锚（每缺陷一锚）----
            origin = tmp / "origin"

            def og(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
                return subprocess.run(["git", "-C", str(origin), *args], capture_output=True,
                                      text=True, encoding="utf-8", errors="replace",
                                      check=check, timeout=60)

            cl2 = tmp / "cl2"  # 裸克隆（不设 longpaths/身份——供 ensure_clone 补装验证）
            subprocess.run(["git", "clone", "-q", "--no-local", str(origin), str(cl2)],
                           capture_output=True, text=True, check=True, timeout=120)

            # 锚4（#445④⑤ 残锁自愈）：伪造残锁+残留合并态+脏树 → selfheal 清场，
            # 后续 git 操作不再撞锁（13:29 残锁→13:46 起连环撞实录的解毒剂）
            (cl2 / "tools" / "code.py").write_text("VALUE = 999\n", encoding="utf-8")
            (cl2 / ".git" / "index.lock").write_bytes(b"")
            (cl2 / ".git" / "MERGE_HEAD").write_text(
                git(cl2, "rev-parse", "HEAD").stdout.strip(), encoding="utf-8")
            acts = selfheal(cl2)
            assert any("index.lock" in a for a in acts), f"残锁未清: {acts}"
            assert any(("abort" in a or "合并态" in a) for a in acts), f"合并态未回滚: {acts}"
            assert not (cl2 / ".git" / "index.lock").exists(), "index.lock 残留"
            assert not (cl2 / ".git" / "MERGE_HEAD").exists(), "MERGE_HEAD 残留"
            assert not git(cl2, "status", "--porcelain").stdout.strip(), "脏树未清"
            ok += 1
            print(f"self-test 锚4 残锁/合并态/脏树自愈 PASS: {acts}")

            # 锚5（#445①② longpaths 路径桩+身份双路）：裸克隆经 ensure_clone 后
            # 仓级必设（复用路径幂等补设；全新路径随 clone -c 注入）
            ensure_clone(str(origin), cl2)  # 复用路径
            assert git(cl2, "config", "core.longpaths").stdout.strip() == "true", "①复用路径 longpaths 未设"
            assert git(cl2, "config", "user.name").stdout.strip(), "②复用路径 user.name 未设"
            assert git(cl2, "config", "user.email").stdout.strip(), "②复用路径 user.email 未设"
            assert git(cl2, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "merge-work"
            cl3 = tmp / "cl3"  # 全新路径（clone -c 注入）
            ensure_clone(str(origin), cl3)
            assert git(cl3, "config", "core.longpaths").stdout.strip() == "true", "①全新路径 longpaths 未设"
            assert git(cl3, "config", "user.name").stdout.strip(), "②全新路径 user.name 未设"
            ok += 1
            print("self-test 锚5 longpaths+身份双路 PASS")

            # 锚6（#445③ fetch 后复算）：cl2 先拿到分支 ref（main 未含）→ origin 并
            # main → cl2 对旧 main 复算=假性待合（13:06 实录 29 支同构）；fetch 后即消
            og("checkout", "-q", "-b", "sync/20260905-t105", "main")
            (origin / "tools" / "t105.md").write_text("# t105\n", encoding="utf-8")
            og("add", "-A")
            og("commit", "-q", "-m", "t105")
            ensure_clone(str(origin), cl2)  # cl2 拿到 t105 ref（此时 main 未并）
            og("checkout", "-q", "main")
            og("merge", "-q", "--no-ff", "-m", "merge t105", "sync/20260905-t105")
            assert "sync/20260905-t105" in unmerged_sync_branches(cl2), "对旧 main 应假性待合"
            ensure_clone(str(origin), cl2)  # ③fetch → 新鲜 main，复算即消
            assert "sync/20260905-t105" not in unmerged_sync_branches(cl2), "fetch 后复算仍误列"
            ok += 1
            print("self-test 锚6 fetch 后复算消假待合 PASS")

            # 锚7（#445⑥ 误列幂等）：内容已含 main 但 tip 非祖先（同内容异提交）→
            # --no-merged 仍列、merge_all 空判跳过且 HEAD 树零动、不计实质合并
            og("checkout", "-q", "-b", "sync/20260905-t106", "main")
            (origin / "tools" / "t106.md").write_text("# t106 same\n", encoding="utf-8")
            og("add", "-A")
            og("commit", "-q", "-m", "t106")
            og("checkout", "-q", "main")
            (origin / "tools" / "t106.md").write_text("# t106 same\n", encoding="utf-8")
            og("add", "-A")
            og("commit", "-q", "-m", "main: same content directly")
            ensure_clone(str(origin), cl2)
            assert "sync/20260905-t106" in unmerged_sync_branches(cl2), "t106 tip 非祖先应被误列"
            before_tree = git(cl2, "rev-parse", "HEAD^{tree}").stdout.strip()
            lines, n_merged = merge_all(cl2, ["sync/20260905-t106"])
            assert n_merged == 0 and any("内容已含" in s for s in lines), f"⑥空判失败: n={n_merged}, {lines}"
            assert git(cl2, "rev-parse", "HEAD^{tree}").stdout.strip() == before_tree, "⑥ HEAD 树漂移"
            ok += 1
            print(f"self-test 锚7 内容已含误列幂等 PASS: {lines}")

            # 锚8（#436 T3 发现1 第二形态×#445 稳态删除）：git 只读对象文件（-r--r--r--）
            # 也删得净——实跑实录 21 个 .git/objects 只读残留致 ignore_errors 静默失败
            fake = tmp / "temp-clone-stub"
            (fake / ".git" / "objects" / "ab").mkdir(parents=True)
            ro = fake / ".git" / "objects" / "ab" / "cdef"
            ro.write_bytes(b"x")
            ro.chmod(stat.S_IREAD)
            real_temp = TEMP_CLONE
            TEMP_CLONE = fake
            try:
                _cleanup_temp()
            finally:
                TEMP_CLONE = real_temp
            assert not fake.exists(), "只读对象残留——稳态删除失败"
            ok += 1
            print("self-test 锚8 只读对象稳态删除 PASS")

            # 锚9（#448 M-2）：连败退避+达阈升级+成功清零+账本读回（真账本/真日志隔离到 fixture）
            real_state, real_log, real_ddir = STATE_PATH, LOG_PATH, DISPATCH_DIR
            STATE_PATH = tmp / "corpus-merge-state.json"
            LOG_PATH = tmp / "corpus-merge.log"
            DISPATCH_DIR = tmp
            try:
                t0 = time.time()
                st: dict = {}
                assert not _backoff_active(st, now=t0), "空账本误退避"
                _state_finish(st, ok=False)
                st = _load_merge_state()  # #551 M-A：收口写回基线=盘上账本，每轮 run 各自 load
                _state_finish(st, ok=False)
                st = _load_merge_state()
                assert st["consecFails"] == 2 and not _backoff_active(st, now=t0), \
                    "未达阈误退避"
                _state_finish(st, ok=False)  # 第 3 败=恰达 BACKOFF_AFTER
                st = _load_merge_state()
                assert st["consecFails"] == 3 and _backoff_active(st, now=t0), "达阈未入冷却"
                esc = LOG_PATH.read_text(encoding="utf-8")
                assert "ESCALATION" in esc and "连续 3 次失败" in esc, "达阈升级行未落日志"
                st["lastFailTs"] = time.strftime(
                    "%Y-%m-%d %H:%M:%S", time.localtime(t0 - BACKOFF_COOLDOWN_H * 3600 + 60))
                assert _backoff_active(st, now=t0), "冷却未满未拦截"
                st["lastFailTs"] = time.strftime(
                    "%Y-%m-%d %H:%M:%S", time.localtime(t0 - BACKOFF_COOLDOWN_H * 3600 - 61))
                assert not _backoff_active(st, now=t0), "冷却满未放行试探"
                _state_finish(st, ok=True)
                st = _load_merge_state()  # #551 M-A：成功清零以盘上账本读回断言
                assert st["consecFails"] == 0 and "lastOkTs" in st and \
                    not _backoff_active(st, now=t0), "成功未清零"
                st2 = _load_merge_state()
                assert st2.get("consecFails") == 0 and st2.get("lastOkTs"), "账本读回失败"
                (tmp / "corpus-merge-state.json").write_text("not-json{", encoding="utf-8")
                assert _load_merge_state() == {}, "损坏账本未 fail-open"
                ok += 1
                print("self-test 锚9 连败退避+达阈升级+成功清零 PASS")

                # ---- #465 M-1 锚10-13（产物不入队/PR 超时对账/合并超时读态/瞬时脏树自愈）----
                global api, _credential  # noqa: PLW0603 — 假打桩隔离真网（同上真账本隔离同理）
                origin = tmp / "origin"

                # 锚10（#465⑪）：远端 merged-auto 产物分支默认不入待合（keep_artifacts 才可见）
                og("checkout", "-q", "-b", "sync/merged-auto-20991231-000000", "main")
                (origin / "tools" / "artifact.md").write_text("# artifact\n", encoding="utf-8")
                og("add", "-A")
                og("commit", "-q", "-m", "artifact branch (orphan)")
                ensure_clone(str(origin), cl2)
                names10 = unmerged_sync_branches(cl2)
                assert not any(MERGE_ARTIFACT_RE.match(n) for n in names10), f"产物分支漏进待合: {names10}"
                keep = unmerged_sync_branches(cl2, keep_artifacts=True)
                assert "sync/merged-auto-20991231-000000" in keep, "keep_artifacts 应可见产物支"
                ok += 1
                print("self-test 锚10 merged-auto 产物分支不入待合 PASS")

                # 锚11（#465⑨）：建 PR POST 超时→对账按 head 找回已建成 PR→续合+删头分支
                from unittest import mock as _mock  # noqa: PLC0415 — 仅自检用
                calls11: list[str] = []
                head11 = f"{MERGE_BRANCH}-20991231-010203"

                def fake_api11(method: str, path: str, payload: dict | None, auth: str):
                    calls11.append(f"{method} {path.split('?')[0]}")
                    if method == "POST" and path.endswith("/pulls"):
                        raise ApiTimeout("POST /pulls 超时 240s（假）")
                    if method == "GET" and path.startswith(f"/repos/{CORPUS_REPO}/pulls"):
                        return 200, [{"number": 77, "state": "open", "merged": False,
                                      "head": {"ref": head11}, "html_url": "http://x/77"}]
                    if method == "POST" and path.endswith("/pulls/77/merge"):
                        return 200, {}
                    if method == "DELETE" and path.endswith(f"/branches/{head11}"):
                        return 200, {}
                    raise AssertionError(f"假api未预期: {method} {path}")

                real_api, real_cred = api, _credential
                api = fake_api11
                try:
                    def _fake_cred() -> str:
                        return "fake-auth"
                    _credential = _fake_cred
                    with _mock.patch("time.strftime", return_value="20991231-010203"), \
                            _mock.patch("time.sleep"):
                        url11 = push_and_merge_pr(cl2, 1)
                    assert url11 == "http://x/77", f"url 异常: {url11}"
                    assert any(c.startswith("GET /repos/") and "pulls" in c for c in calls11), \
                        f"超时后未对账: {calls11}"
                    assert any(c.startswith("DELETE ") for c in calls11), f"头分支未删: {calls11}"
                finally:
                    api, _credential = real_api, real_cred
                ok += 1
                print("self-test 锚11 建 PR 超时对账找回 PASS")

                # 锚12（#465⑨）：合并 POST 超时→GET 读态（未合）→重试第 2 轮成功
                calls12: list[str] = []
                rounds12 = {"n": 0}
                head12 = f"{MERGE_BRANCH}-20991231-010204"

                def fake_api12(method: str, path: str, payload: dict | None, auth: str):
                    calls12.append(f"{method} {path.split('?')[0]}")
                    if method == "POST" and path.endswith("/pulls"):
                        return 201, {"number": 88, "state": "open", "merged": False,
                                     "head": {"ref": head12}, "html_url": "http://x/88"}
                    if method == "POST" and path.endswith("/pulls/88/merge"):
                        rounds12["n"] += 1
                        if rounds12["n"] == 1:
                            raise ApiTimeout("POST merge 超时 240s（假）")
                        return 200, {}
                    if method == "GET" and path.endswith("/pulls/88"):
                        return 200, {"number": 88, "merged": False, "mergeable": True}
                    if method == "DELETE" and path.endswith(f"/branches/{head12}"):
                        return 200, {}
                    raise AssertionError(f"假api未预期: {method} {path}")

                api = fake_api12
                _credential = _fake_cred
                try:
                    with _mock.patch("time.strftime", return_value="20991231-010204"), \
                            _mock.patch("time.sleep"):
                        url12 = push_and_merge_pr(cl2, 1)
                    assert url12 == "http://x/88" and rounds12["n"] == 2, \
                        f"重试锚失败: {url12}, rounds={rounds12}"
                    assert any(c.endswith("/pulls/88") and c.startswith("GET") for c in calls12), \
                        "超时轮未读态对账"
                finally:
                    api, _credential = real_api, real_cred
                ok += 1
                print("self-test 锚12 合并超时读态重试 PASS")

                # 锚13（#465⑫）：瞬时脏树（未跟踪/已跟踪两形态）→selfheal 后原地重试合并成功
                og("checkout", "-q", "-b", "sync/20260905-t107", "main")
                (origin / "tools" / "t107.md").write_text("# t107\n", encoding="utf-8")
                og("add", "-A")
                og("commit", "-q", "-m", "t107")
                og("checkout", "-q", "-b", "sync/20260905-t108", "main")
                (origin / "tools" / "code.py").write_text("VALUE = 108\n", encoding="utf-8")
                og("add", "-A")
                og("commit", "-q", "-m", "t108")
                ensure_clone(str(origin), cl2)
                (cl2 / "tools" / "t107.md").write_text("untracked residue\n", encoding="utf-8")
                lines13, n13 = merge_all(cl2, ["sync/20260905-t107"])
                assert n13 == 1 and any("合并 OK" in s for s in lines13), f"锚13a 未自愈重试: {lines13}"
                assert (cl2 / "tools" / "t107.md").read_text(encoding="utf-8") == "# t107\n", "13a 内容异常"
                (cl2 / "tools" / "code.py").write_text("VALUE = dirty\n", encoding="utf-8")
                lines13, n13 = merge_all(cl2, ["sync/20260905-t108"])
                assert n13 == 1 and any("合并 OK" in s for s in lines13), f"锚13b 未自愈重试: {lines13}"
                assert "VALUE = 108" in (cl2 / "tools" / "code.py").read_text(encoding="utf-8"), "13b 内容异常"
                ok += 1
                print("self-test 锚13 瞬时脏树自愈重试 PASS")

                # 锚14（#465 M-2，#471 rebase 自单侧锚10 顺延）：基线 strict TOML 失败
                # →降级说明行携带解析器行/列定位
                # （真仓 knowledge.toml 同病灶：Illegal character '\n' at line 166 column 59）
                origin2 = tmp / "origin2"
                origin2.mkdir()

                def g2(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
                    return subprocess.run(["git", "-C", str(origin2), *args], capture_output=True,
                                          text=True, encoding="utf-8", errors="replace",
                                          check=check, timeout=60)

                g2("init", "-q", "-b", "main", ".")
                g2("config", "user.name", "fixture")
                g2("config", "user.email", "fixture@local")
                (origin2 / "knowledge.toml").write_text('a = "x\ny"\n', encoding="utf-8")
                (origin2 / "tools").mkdir()
                (origin2 / "tools" / "code.py").write_text("VALUE = 1\n", encoding="utf-8")
                g2("add", "-A")
                g2("commit", "-q", "-m", "base (broken toml)")
                cl4 = tmp / "cl4"
                subprocess.run(["git", "clone", "-q", "--no-local", str(origin2), str(cl4)],
                               capture_output=True, text=True, check=True, timeout=120)
                notes14 = index_check(cl4)
                assert any("基线不过 strict TOML（" in n and "line" in n for n in notes14), \
                    f"降级行缺解析定位: {notes14}"
                ok += 1
                print(f"self-test 锚14 TOML 降级行携带解析定位 PASS: {notes14}")

                # ---- #474 M-3 锚15-16（同 PR 合并 POST 超时熔断——09-05 PR #9 每轮
                # 240s 超时+对账空转 6.5h+ 实录的根治）----
                # 锚15：merge POST 恒超时 → 逐轮连计；满 MERGE_STALL_CAP 置 until+升级行
                calls15: list[str] = []

                def fake_api15(method: str, path: str, payload: dict | None, auth: str):
                    calls15.append(f"{method} {path.split('?')[0]}")
                    if method == "POST" and path.endswith("/pulls/901/merge"):
                        raise ApiTimeout(f"POST merge 超时 {API_TIMEOUT_S}s（假）")
                    if method == "GET" and path.endswith("/pulls/901"):
                        return 200, {"number": 901, "merged": False, "mergeable": True}
                    raise AssertionError(f"假api未预期: {method} {path}")

                api = fake_api15
                _credential = _fake_cred
                try:
                    with _mock.patch("time.sleep"):
                        try:
                            _merge_pr_with_reconcile(901, "fake-auth")
                            raise AssertionError("恒超时应 FailClosed")
                        except FailClosed as exc15:
                            assert "6 连败" in str(exc15), f"收口语异常: {exc15}"
                    st15 = _load_merge_state()
                    ent15 = (st15.get("mergeStall") or {}).get("901") or {}
                    assert int(ent15.get("consec") or 0) == API_RETRY_ROUNDS, \
                        f"超时连计缺失: {st15}"
                    assert float(ent15.get("until") or 0) > time.time(), \
                        f"满 CAP 未置冷却: {ent15}"
                finally:
                    api, _credential = real_api, real_cred
                ok += 1
                print("self-test 锚15 合并 POST 连超满 CAP 熔断落账+升级行 PASS")

                # 锚16：冷却窗内快败快报（零 API 调用）；冷却满清账放行试探成功即清账
                calls16: list[str] = []

                def fake_api16(method: str, path: str, payload: dict | None, auth: str):
                    calls16.append(f"{method} {path.split('?')[0]}")
                    if method == "POST" and path.endswith("/pulls/901/merge"):
                        return 200, {}
                    raise AssertionError(f"假api未预期: {method} {path}")

                st16 = _load_merge_state()
                st16.setdefault("mergeStall", {})["901"] = {
                    "consec": MERGE_STALL_CAP, "until": time.time() + 3600,
                    "lastTs": time.strftime("%Y-%m-%d %H:%M:%S")}
                _save_merge_state(st16)
                api = fake_api16
                _credential = _fake_cred
                try:
                    with _mock.patch("time.sleep"):
                        try:
                            _merge_pr_with_reconcile(901, "fake-auth")
                            raise AssertionError("冷却窗内应 FailClosed")
                        except FailClosed as exc16:
                            assert "熔断冷却中" in str(exc16), f"收口语异常: {exc16}"
                    assert calls16 == [], f"冷却窗内不应有 API 调用: {calls16}"
                    st16b = _load_merge_state()
                    st16b["mergeStall"]["901"]["until"] = time.time() - 1  # 冷却满
                    _save_merge_state(st16b)
                    assert _merge_pr_with_reconcile(901, "fake-auth") is True, "冷却满应放行"
                    assert "901" not in (_load_merge_state().get("mergeStall") or {}), \
                        "合并成功未清熔断账"
                finally:
                    api, _credential = real_api, real_cred
                ok += 1
                print("self-test 锚16 冷却窗快败快报+冷却满放行试探+成功清账 PASS")
                # ---- #480 锚17-22（⑭预检门 + ⑮直推 main 通道——t473 2 文件树
                # 事故的重演拦截与降载通道；fixture 独立仓 origin3，受控文件数）----
                origin3 = tmp / "origin3"
                origin3.mkdir()

                def g3(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
                    return subprocess.run(["git", "-C", str(origin3), *args], capture_output=True,
                                          text=True, encoding="utf-8", errors="replace",
                                          check=check, timeout=60)

                g3("init", "-q", "-b", "main", ".")
                g3("config", "user.name", "fixture")
                g3("config", "user.email", "fixture@local")
                bulk = origin3 / "bulk"
                bulk.mkdir()
                (bulk / "keep.txt").write_text("keep\n", encoding="utf-8")
                for i in range(120):  # base 树 121 文件 → 阈 max(50, 1)=50
                    (bulk / f"f{i:03d}.txt").write_text(f"v{i}\nline2\n", encoding="utf-8")
                g3("add", "-A")
                g3("commit", "-q", "-m", "base 121 files")

                def branch_from_main(name: str, delete: range, add: str | None = None) -> None:
                    g3("checkout", "-q", "-b", name, "main")
                    for i in delete:
                        (bulk / f"f{i:03d}.txt").unlink()
                    if add is not None:
                        (bulk / add).write_text("new\n", encoding="utf-8")
                    g3("add", "-A")
                    g3("commit", "-q", "-m", name)

                branch_from_main("sync/20260905-t480cut", range(100))            # 删 100 → 拦截
                branch_from_main("sync/20260905-t480ok", range(100, 101), "ok.txt")  # 删 1+增 1 → 放行
                branch_from_main("sync/20260905-t480b50", range(70, 120))        # 恰删 50 → 放行（边界）
                branch_from_main("sync/20260905-t480b51", range(69, 120))        # 删 51 → 拦截（边界）
                g3("checkout", "-q", "main")
                (origin3 / "big.txt").write_text("L\n" * (PRECHECK_DEL_LINES_MAX + 1),
                                                 encoding="utf-8")
                g3("add", "-A")
                g3("commit", "-q", "-m", "big line file")
                g3("checkout", "-q", "-b", "sync/20260905-t480lines", "main")
                (origin3 / "big.txt").write_text("only\n", encoding="utf-8")
                g3("add", "-A")
                g3("commit", "-q", "-m", "truncate big (100_001 deleted lines)")
                cl5 = tmp / "cl5"
                subprocess.run(["git", "clone", "-q", "--no-local", str(origin3), str(cl5)],
                               capture_output=True, text=True, check=True, timeout=120)

                # 锚17：畸形拦截——删 100/121 文件（阈 50）→ 跳支不入账，HEAD 树零动
                ensure_clone(str(origin3), cl5)
                head17 = git(cl5, "rev-parse", "HEAD").stdout.strip()
                lines17, n17 = merge_all(cl5, ["sync/20260905-t480cut"])
                assert n17 == 0 and any("预检拦截" in s and "不入 merged-auto" in s for s in lines17), \
                    f"预检拦截失败: {lines17}"
                assert any("本地预检拦截 1 支" in s for s in lines17), f"拦截汇总行缺失: {lines17}"
                assert git(cl5, "rev-parse", "HEAD").stdout.strip() == head17, "拦截支动了 HEAD"
                ok += 1
                print(f"self-test 锚17 预检门畸形拦截（删 100 文件>阈 50）PASS: {lines17[-1]}")

                # 锚18：正常放行——删 1+增 1（阈内）→ 照常合并
                lines18, n18 = merge_all(cl5, ["sync/20260905-t480ok"])
                assert n18 == 1 and any("合并 OK" in s for s in lines18), f"正常支误拦: {lines18}"
                assert (cl5 / "bulk" / "ok.txt").exists(), "放行支内容未落"
                ok += 1
                print(f"self-test 锚18 预检门正常放行 PASS: {lines18}")

                # 锚19：阈值边界——恰删 50 放行（50>50 假）；删 51 拦截；阈值函数双点
                assert precheck_threshold(228510) == 2285 and precheck_threshold(1000) == 50, \
                    "阈值函数口径漂移（t473 分母 228,510 应得 2285；小分母应落地 50）"
                lines19, n19 = merge_all(cl5, ["sync/20260905-t480b50"])
                assert n19 == 1, f"恰在阈值应放行: {lines19}"
                lines19, n19 = merge_all(cl5, ["sync/20260905-t480b51"])
                assert n19 == 0 and any("删除文件数 51 > 阈 50" in s for s in lines19), \
                    f"阈上 1 支未拦: {lines19}"
                ok += 1
                print("self-test 锚19 预检门阈值边界（50 放行/51 拦截+函数双点）PASS")

                # 锚20：删除行数拦截——文件级过关（0 删文件）但 >100k 删行 → 拦
                lines20, n20 = merge_all(cl5, ["sync/20260905-t480lines"])
                assert n20 == 0 and any("删除行数 100001 > 100000" in s for s in lines20), \
                    f"删行拦截失败: {lines20}"
                ok += 1
                print("self-test 锚20 预检门删除行数拦截 PASS")

                # 锚21：直推放行——本地 origin 无保护 → push HEAD:main 成功，零 API 调用
                real_api, real_cred = api, _credential
                real_git = git

                def api_fail(*_a: object, **_k: object) -> tuple[int, object]:
                    raise AssertionError("直推成功路径不应触 API")

                api = api_fail
                _credential = _fake_cred
                try:
                    tip21 = git(cl5, "rev-parse", "HEAD").stdout.strip()
                    ret21 = push_main_then_pr(cl5, 2)
                    assert ret21 == "direct:main", f"直推落点异常: {ret21}"
                    assert git(cl5, "rev-parse", "HEAD").stdout.strip() == tip21, "直推动了对端以外的东西"
                    assert real_git(origin3, "rev-parse", "main").stdout.strip() == tip21, \
                        "origin3 main 未快进到合并 tip"
                    logtxt21 = LOG_PATH.read_text(encoding="utf-8")
                    assert "PUSH 直推 main OK" in logtxt21, "直推成功行未落痕"
                finally:
                    api, _credential = real_api, real_cred
                ok += 1
                print("self-test 锚21 直推 main 放行（零 PR 零 API）PASS")

                # 锚22：被拒回落——假 git 拦 HEAD:main 推送（保护拒绝形态）→ 落「被拒」
                # 行+走 PR fallback（假 api：建 PR→合并→删头分支）
                push_calls22: list[str] = []

                def fake_git(clone: Path, *args: str, check: bool = True):
                    if args[:3] == ("push", "origin", "HEAD:main"):
                        push_calls22.append("HEAD:main")
                        return subprocess.CompletedProcess(args, 1, stdout="",
                                                           stderr="remote: error: protected branch")
                    return real_git(clone, *args, check=check)

                calls22: list[str] = []
                head22 = f"{MERGE_BRANCH}-20991231-010205"

                def fake_api22(method: str, path: str, payload: dict | None, auth: str):
                    calls22.append(f"{method} {path.split('?')[0]}")
                    if method == "POST" and path.endswith("/pulls"):
                        return 201, {"number": 91, "state": "open", "merged": False,
                                     "head": {"ref": head22}, "html_url": "http://x/91"}
                    if method == "POST" and path.endswith("/pulls/91/merge"):
                        return 200, {}
                    if method == "DELETE" and path.endswith(f"/branches/{head22}"):
                        return 200, {}
                    raise AssertionError(f"假api未预期: {method} {path}")

                git = fake_git
                api = fake_api22
                _credential = _fake_cred
                try:
                    with _mock.patch("time.strftime", return_value="20991231-010205"), \
                            _mock.patch("time.sleep"):
                        url22 = push_main_then_pr(cl5, 1)
                    assert url22 == "http://x/91", f"回落 PR 落点异常: {url22}"
                    assert push_calls22 == ["HEAD:main"], f"直推未先试: {push_calls22}"
                    assert any(c.endswith("/pulls") and c.startswith("POST") for c in calls22), \
                        "回落未走 PR 通道"
                    logtxt22 = LOG_PATH.read_text(encoding="utf-8")
                    assert "直推 main 被拒" in logtxt22 and "回落" in logtxt22, "被拒行未落痕"
                finally:
                    git, api, _credential = real_git, real_api, real_cred
                ok += 1
                print("self-test 锚22 直推被拒回落 PR fallback PASS")

                # 锚23：#538 直推被拒记忆时间盒——保护被拒落 directPushRejTs，
                # 记忆窗内跳过直推直落 PR；超窗恢复试探并再落记忆；瞬态拒不记忆
                push_calls23: list[str] = []

                def fake_git23(clone: Path, *args: str, check: bool = True):
                    if args[:3] == ("push", "origin", "HEAD:main"):
                        push_calls23.append("HEAD:main")
                        return subprocess.CompletedProcess(
                            args, 1, stdout="",
                            stderr="! [remote rejected] HEAD:main (hook declined)")
                    return real_git(clone, *args, check=check)

                head23 = "sync/merged-auto-anchor23"

                def fake_api23(method: str, path: str, payload: dict | None,
                               auth: str):
                    if method == "POST" and path.endswith("/pulls"):
                        return 201, {"number": 93, "state": "open",
                                     "merged": False, "head": {"ref": head23},
                                     "html_url": "http://x/93"}
                    if method == "POST" and path.endswith("/pulls/93/merge"):
                        return 200, {}
                    if method == "DELETE" and "/branches/" in path:
                        return 200, {}
                    raise AssertionError(f"假api23未预期: {method} {path}")

                t23 = time.mktime(time.strptime("2099-01-01 00:00:00",
                                                "%Y-%m-%d %H:%M:%S"))
                api = fake_api23
                git = fake_git23
                _credential = _fake_cred
                try:
                    STATE_PATH.write_text(json.dumps(
                        {"directPushRejTs": "2098-12-31 23:00:00"}),
                        encoding="utf-8")
                    push_calls23.clear()
                    ret23 = push_main_then_pr(cl5, 1, now=t23)
                    assert push_calls23 == [], f"记忆窗内仍试直推: {push_calls23}"
                    assert ret23 == "http://x/93", f"记忆窗内未直落 PR: {ret23}"
                    assert "跳过直推 main" in LOG_PATH.read_text(encoding="utf-8"), \
                        "跳过行未落痕"
                    STATE_PATH.write_text(json.dumps(
                        {"directPushRejTs": "2098-12-31 17:00:00"}),
                        encoding="utf-8")
                    push_calls23.clear()
                    ret23b = push_main_then_pr(cl5, 1, now=t23)
                    assert push_calls23 == ["HEAD:main"], \
                        f"超窗未恢复试探: {push_calls23}"
                    assert ret23b == "http://x/93", f"超窗试探被拒未回落: {ret23b}"
                    st23 = json.loads(STATE_PATH.read_text(encoding="utf-8"))
                    assert st23.get("directPushRejTs") == "2099-01-01 00:00:00", \
                        f"被拒未落记忆: {st23}"

                    def fake_git23t(clone: Path, *args: str, check: bool = True):
                        if args[:3] == ("push", "origin", "HEAD:main"):
                            push_calls23.append("HEAD:main")
                            return subprocess.CompletedProcess(
                                args, 1, stdout="",
                                stderr="! [rejected] HEAD:main (fetch first)")
                        return real_git(clone, *args, check=check)

                    git = fake_git23t
                    try:
                        STATE_PATH.write_text("{}", encoding="utf-8")
                        push_calls23.clear()
                        push_main_then_pr(cl5, 1, now=t23)
                    finally:
                        git = fake_git23
                    st23t = json.loads(STATE_PATH.read_text(encoding="utf-8"))
                    assert push_calls23 == ["HEAD:main"], "瞬态拒未试探"
                    assert "directPushRejTs" not in st23t, \
                        f"瞬态拒误记忆: {st23t}"
                finally:
                    git, api, _credential = real_git, real_api, real_cred
                ok += 1
                print("self-test 锚23 直推被拒记忆时间盒（窗内跳过/超窗试探/瞬态不记忆）PASS")

                # 锚24：#551 M-A——run 收口 _state_finish 以盘上最新账本为基线
                # （load-modify-save），不再用 run 起点旧 dict 覆写掉 run 中段
                # push_direct_main 写入的 directPushRejTs（34 窗六次被拒零记忆根因）
                STATE_PATH.write_text(json.dumps(
                    {"consecFails": 0, "lastOkTs": "2098-12-31 00:00:00"}),
                    encoding="utf-8")
                st_run24 = _load_merge_state()  # cmd_run 起点快照
                st_mid24 = _load_merge_state()  # push_direct_main 中段读-写-存
                st_mid24["directPushRejTs"] = "2099-01-01 00:00:00"
                _save_merge_state(st_mid24)
                _state_finish(st_run24, ok=True)  # 收口（改前此处整体覆写抹键）
                st24 = json.loads(STATE_PATH.read_text(encoding="utf-8"))
                assert st24.get("directPushRejTs") == "2099-01-01 00:00:00", \
                    f"M-A 失守：收口覆写抹掉 directPushRejTs: {st24}"
                assert st24.get("consecFails") == 0 and st24.get("lastOkTs"), \
                    f"收口三键未落: {st24}"
                ok += 1
                print("self-test 锚24 收口 load-modify-save 不覆写 directPushRejTs PASS")
            finally:
                STATE_PATH, LOG_PATH, DISPATCH_DIR = real_state, real_log, real_ddir

            # 锚25：#551 M-B——REWORK 重建同名 sync 分支全量重并，keep-both 双版本
            # 落痕后 CATALOG 同目标条目去重保留末次（t546 几何复演，离线 fixture）
            origin4 = tmp / "origin4"
            origin4.mkdir()

            def g4(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
                return subprocess.run(["git", "-C", str(origin4), *args], capture_output=True,
                                      text=True, encoding="utf-8", errors="replace",
                                      check=check, timeout=60)

            g4("init", "-q", "-b", "main", ".")
            g4("config", "user.name", "fixture")
            g4("config", "user.email", "fixture@local")
            (origin4 / "knowledge.toml").write_text('[meta]\nname = "fixture4"\n',
                                                    encoding="utf-8")
            (origin4 / "CATALOG.md").write_text("# CATALOG\n", encoding="utf-8")
            g4("add", "-A")
            g4("commit", "-q", "-m", "base")
            g4("checkout", "-q", "-b", "sync/20260906-t551x", "main")
            (origin4 / "CATALOG.md").write_text(
                "# CATALOG\n- [rep](platforms/demo/api_research/r.md) — v1 原版（源 @ aaa1111）\n",
                encoding="utf-8")
            g4("add", "-A")
            g4("commit", "-q", "-m", "t551x v1")
            cl6 = tmp / "cl6"
            subprocess.run(["git", "clone", "-q", "--no-local", str(origin4), str(cl6)],
                           capture_output=True, text=True, check=True, timeout=120)
            subprocess.run(["git", "-C", str(cl6), "config", "user.name", "fixture"],
                           capture_output=True, text=True, check=True, timeout=60)
            subprocess.run(["git", "-C", str(cl6), "config", "user.email", "fixture@local"],
                           capture_output=True, text=True, check=True, timeout=60)
            subprocess.run(["git", "-C", str(cl6), "checkout", "-q", "main"],
                           capture_output=True, text=True, check=True, timeout=60)
            lines25a, n25a = merge_all(cl6, ["sync/20260906-t551x"])
            assert n25a == 1 and not any("去重" in s for s in lines25a), \
                f"首并不该去重: {lines25a}"
            g4("checkout", "-q", "main")
            g4("checkout", "-q", "-B", "sync/20260906-t551x", "main")  # 重建：历史不含 v1 blob
            (origin4 / "CATALOG.md").write_text(
                "# CATALOG\n- [rep](platforms/demo/api_research/r.md) — v2 REWORK 勘正版（源 @ bbb2222）\n",
                encoding="utf-8")
            g4("add", "-A")
            g4("commit", "-q", "-m", "t551x v2 rebuilt")
            subprocess.run(["git", "-C", str(cl6), "fetch", "-q", "origin"],
                           capture_output=True, text=True, check=True, timeout=60)
            lines25b, n25b = merge_all(cl6, ["sync/20260906-t551x"])
            assert n25b == 1 and any("CATALOG 去重" in s for s in lines25b), \
                f"去重未触发: {lines25b}"
            cat25 = (cl6 / "CATALOG.md").read_text(encoding="utf-8")
            ent25 = [ln for ln in cat25.splitlines() if ln.startswith("- [")]
            assert len(ent25) == 1 and "v2 REWORK 勘正版" in ent25[0], \
                f"去重后条目异常: {ent25}"
            assert dedup_catalog(cl6) == [], "二次去重不幂等"
            ok += 1
            print("self-test 锚25 CATALOG 同目标条目去重保留末次 PASS")

            # 锚26：#596 M-2——直推连拒指数退避：首拒 6h 档（旧账无 count 形兼容）、
            # 再拒进 24h 档、退避窗内零试探；成功直推清 ts+count
            real_state26, real_log26 = STATE_PATH, LOG_PATH
            try:
                STATE_PATH = tmp / "state26.json"  # noqa: PLW0603
                LOG_PATH = tmp / "log26.txt"  # noqa: PLW0603
                push_calls26: list[str] = []

                def fake_git26(clone: Path, *args: str, check: bool = True):
                    if args[:3] == ("push", "origin", "HEAD:main"):
                        push_calls26.append("HEAD:main")
                        return subprocess.CompletedProcess(
                            args, 1, stdout="",
                            stderr="! [remote rejected] HEAD:main (hook declined)")
                    return real_git(clone, *args, check=check)

                def fake_api26(method: str, path: str, payload: dict | None,
                               auth: str):
                    if method == "POST" and path.endswith("/pulls"):
                        return 201, {"number": 94, "state": "open",
                                     "merged": False,
                                     "head": {"ref": "sync/merged-auto-anchor26"},
                                     "html_url": "http://x/94"}
                    if method == "POST" and path.endswith("/pulls/94/merge"):
                        return 200, {}
                    if method == "DELETE" and "/branches/" in path:
                        return 200, {}
                    raise AssertionError(f"假api26未预期: {method} {path}")

                t26 = time.mktime(time.strptime("2099-01-01 00:00:00",
                                                "%Y-%m-%d %H:%M:%S"))
                STATE_PATH.write_text("{}", encoding="utf-8")
                git, api, _credential = fake_git26, fake_api26, _fake_cred
                try:
                    ret26 = push_main_then_pr(cl6, 1, now=t26)  # 首拒→count=1
                    assert ret26 == "http://x/94", f"首拒未回落 PR: {ret26}"
                    st26a = json.loads(STATE_PATH.read_text(encoding="utf-8"))
                    assert st26a.get("directPushRejCount") == 1, \
                        f"首拒未计数: {st26a}"
                    push_calls26.clear()
                    ret26b = push_main_then_pr(cl6, 1, now=t26 + 5 * 3600)
                    assert push_calls26 == [], f"6h 档窗内仍试探直推: {push_calls26}"
                    assert ret26b == "http://x/94", "退避窗内未直落 PR"
                    ret26c = push_main_then_pr(cl6, 1, now=t26 + 7 * 3600)  # 超窗试探再拒
                    st26c = json.loads(STATE_PATH.read_text(encoding="utf-8"))
                    assert ret26c == "http://x/94" and \
                        st26c.get("directPushRejCount") == 2, \
                        f"再拒未进档: {st26c}"
                    push_calls26.clear()
                    push_main_then_pr(cl6, 1, now=t26 + 10 * 3600)
                    assert push_calls26 == [], "24h 档窗内仍试探直推"
                    logtxt26 = LOG_PATH.read_text(encoding="utf-8")
                    assert "24h 退避窗" in logtxt26 and "连拒 2 次" in logtxt26, \
                        f"退避档未落痕: {logtxt26[-400:]}"

                    def fake_git26s(clone: Path, *args: str, check: bool = True):
                        if args[:3] == ("push", "origin", "HEAD:main"):
                            push_calls26.append("HEAD:main")
                            return subprocess.CompletedProcess(
                                args, 0, stdout="", stderr="")
                        return real_git(clone, *args, check=check)

                    git = fake_git26s
                    STATE_PATH.write_text(json.dumps(
                        {"directPushRejTs": "2098-12-31 17:00:00",
                         "directPushRejCount": 1}), encoding="utf-8")
                    push_calls26.clear()
                    assert push_direct_main(cl6, 1, now=t26) is True, "成功直推未落"
                    st26d = json.loads(STATE_PATH.read_text(encoding="utf-8"))
                    assert "directPushRejTs" not in st26d \
                        and "directPushRejCount" not in st26d, \
                        f"成功未清记忆: {st26d}"
                finally:
                    git, api, _credential = real_git, real_api, real_cred
                ok += 1
                print("self-test 锚26 直推连拒指数退避（6h→24h 进档/窗内零试探/成功清账）PASS")
            finally:
                STATE_PATH, LOG_PATH = real_state26, real_log26  # noqa: PLW0603
        finally:
            CORPUS_CLONE = real_corpus  # noqa: PLW0603
    print(f"self-test {ok}/28 锚全绿")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="corpus sync/* 自动并入 main（工单 #436）")
    sub = p.add_subparsers(dest="cmd")
    run_p = sub.add_parser("run", help="全流程")
    run_p.add_argument("--dry-run", action="store_true")
    drv = sub.add_parser("drive", help="对既有克隆跑合并核心（不推送）")
    drv.add_argument("--clone", required=True)
    drv.add_argument("--remote", default=None)
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args(argv)
    if a.self_test:
        return cmd_self_test()
    if a.cmd == "run":
        return cmd_run(a.dry_run)
    if a.cmd == "drive":
        return cmd_drive(Path(a.clone), a.remote)
    p.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
