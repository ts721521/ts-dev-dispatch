# -*- coding: utf-8 -*-
"""precheck.py — #130 巡检机械预检：REVIEW-DUE 单自动跑机械项并以调度席名义贴评论。

定位（工单 #130 B 节）：只自动化**机械可判定**项；判断性复核（diff 语义/数值复算
判读/返工决定）不自动化，留调度席六项。预检失败不自动打回——只标记，由调度席裁决。
#153 D：post_comment 幂等去重——10 分钟内同单已贴过预检评论则跳过（gate 重复
流转/开发期真单自测防二连，#130 08:58/08:59 重复评论教训）。
#364 M-2（第十八窗 2026-09-02）：同结论签名去重——10 分钟窗放行后，最近一条
TITLE 评论剥时间戳与本次 body 全同且 <6h 仍判重复（#359⑧ 裁定误报后 24.9min
同结论重贴教训；结论有变照常放行）。
#364 M-3（同窗）：⑧ 渲染物取证消费整项豁免哨兵 lines=["*"]（判读型红项无行号
可寻址，⚪ 裁定留痕不计红）——第十八窗实测 #359⑧ 裁定豁免因 lines 非 file:Lnn
被校验丢弃+⑧ 不消费豁免=双重不生效。
#379 M-2（第二十窗 2026-09-03）：去重跳过回指既有评论——_recent_dupe 拆出
_recent_precheck（返回命中评论本体，bool 薄封装消费面零变化），post_comment
[SKIP] 行追加 _skip_pointer 段「（最近预检 @HH:MM：**结论：** …）」。第二十窗
实测 3/3 手工直跑全撞去重（01:23:47 #370/01:43:23 #371/02:04:10 #373），[SKIP]
只说跳过不说结论，直跑者还得自己翻评论——跳过轮从零信息变可决策。history
落痕行与去重判定口径零变化。
#392 M-2（第二十二窗 2026-09-03）：直跑落痕携 event=posted——去重跳过轮
（posted=False）history 记 evt=False 不计复盘事件（第二十二窗实测 2 轮去重跳过
喂了 META-REVIEW 触发计数）；评论已贴轮 event=True 照计。落痕行文本与
patrol.py v3.38 _log_history 的 event 形参配套（缺参旧版 patrol 抛 TypeError
被既有 try/except 吞为「落痕失败」WARN，不阻断预检本体——同仓单 PR 部署无混版窗）。
#459（2026-09-04，#444 合流撞车复盘）：⑩ 合流探针——预检时对分支 vs **当前**
origin/main 本地试合并（git merge-tree --write-tree 真实合并语义；Gitea mergeable
异步计算有 405 假阴，本地为准）。#444 实录：三轮返工终裁 ACCEPT 后合并口才暴露与
#416 迁移会车——预检/T3 全程只审「分支自身 vs 基线」，无任何环节看「现在还合得进
main 吗」；可行=✅ 绿，冲突=❌ REBASE-DUE 红（冲突文件清单）——先 rebase 再重交
预检，调度席不据此打回内容（内容审归 T3），把代价从终裁口一张合流返工单压回
交付前一次早期 rebase。
#607（2026-09-11，#578/#555 二族归档通道假阳根治）：④⑤ 红全因 `git archive`
导出目录无 git 提交史——M-1 `_make_indexable` init+add 后补 commit（-c 注入一次
性身份；archive/add 双关 autocrlf 保归档树=真分支 blob 字节，HEAD blob 逐字节
一致），`git show HEAD:<path>`/`rev-parse HEAD` 全通（#578 committed-bytes 锚两轮
setUpClass ERROR、#555 CODE-COMMIT-UNAVAILABLE 三轮 BLOCKED 假阳同根除）；门3
语义零变化（ls-files 读 index）。M-2 ⑤ 锚分类降级：rc=2 且输出含
CODE-COMMIT-UNAVAILABLE → ⚠ 通道受限（git 上下文依赖锚）不计红——锚把真实仓
git 提交绑定纳入判定属 provenance 纪律正确的 fail-closed，非内容红；仅此一种
红因降级，其余红因照红（fail-closed 不放宽）。#555 CLI/#578 测试本体不动
（fail-closed 是对的），只修预检通道。M-1 含 _extract_branch 联动：archive 关
autocrlf smudge（缺省导出被机器全局 autocrlf=true 改写 EOL 的实测见函数注），
归档树=分支树字节，HEAD blob 与真分支 blob 逐字节一致。

七行结论表：
  ① diff/提交数 —— fetch 后 origin/main...origin/<branch> --stat + 提交数（>3 警示）
     M-2（#621 元复盘第四十一窗 2026-09-12）：并列 merge-base 净增量——三点口径
     把父链携带提交全量计入（#579 22/#580 29 提交型），调度席本窗两贴口径注记；
     ⚠ 触发口径不变（gross>3），净增量仅作辅注（取不到时静默省略）
  ② ruff 逐文件 —— 分支改动 .py 逐文件 ruff check（绿/红+文件清单；全树由④门1 覆盖）
  ③ 密扫 —— diff 新增行 password/token/Authorization 模式，命中后取值段二次判定
     （#186：占位词/尖括号/非随机形态放行，只对形似真凭据报红——#184 连两轮被
     FAKE_KEY_PLACEHOLDER/sandbox.invalid 键名误报卡死的收口）
     #338：命中行先查调度席手写豁免表 _dispatch/fp-waivers.json（issue+检查项+行号
     三元组），全部命中已豁免 → ✅(waived 理由首 20 字) 不计红；豁免读侧 fail-closed
     （损坏/缺 reason/ts/issue 已关单一律视为无豁免），api accept 对全豁免单放行收口
  ④ 三门+索引 —— tools/check_gate.py（全树 ruff + 体积 + build_kb_index --check）
     #607 M-1：归档树 init+add 后补 commit——HEAD/blob 读全通（门3 语义零变化）
     #634 P1：唯一红门=门4c 且复跑分类红因全为分支 pyproject validators 声明面的
     可选校验器缺装（#584 缺 ifcopenshell/#585 缺 OCP，真树 286 OK 同数实证）
     → ⚠ 通道受限不计红——抽取态环境受限非分支缺陷，权威=工人/T3 真树重跑；
     仅此一种红因降级，其余红因照红（fail-closed 不放宽）；缺装证据进 details
  ⑤ 数值复算（#195 A2）—— 从交付回执正文提取 experiments/ 自检锚点
     （同行出现 <experiments/x>.py 与 --self-test/--selftest 才算），逐个重跑
     （venv python、120s/锚点、上限 5 个，幂等只读自检约定）；✅ 复算通过 /
     ⚠ 脚本不在树 / ❌ 复算失败仅标红不自动打回，判读留调度席
     #607 M-2：rc=2 且输出含 CODE-COMMIT-UNAVAILABLE → ⚠ 通道受限（git 上下文
     依赖锚）不计红——仅此一红因降级，其余红因照红（fail-closed 不放宽）
  ⑥ 证据包绑定（#195 E2）—— T3 证据包 diff-sha256 与当前补丁复算比对：
     不符自动退回（TOCTOU 防过时证据包）；无证据包=不适用
     #489：报告族=正文+勘误全扫——取「最后一条报告头评论」曾把后置勘误评论
     误读成报告本体（#480 先例：11:30 正文带 sha、11:31 勘误同头无 sha）落
     「E2 前格式」⚠；改扫描全部报告族评论，族内任一含 diff-sha256 即可绑定
     M-1（#621 元复盘第四十一窗 2026-09-12）：gate 口径下 SHA 不符但最近回执族
     评论（## …交付/REWORK 回执）晚于 T3 报告族 → ⚠「REWORK 重交付待复审重绑」
     不计红——重交付必然改分支头，T3 复审重绑前的 ❌ 是结构性误报（#581 05:46/
     #582 10:06+11:28 三实证全被调度席照单受理，红项零拦真）。accept 收口口径
     （enforce_t3=True）不降门，t3_bound 仍 mismatch，F2 继续拒收——TOCTOU 零放宽
  ⑦ 审查链级（#195 E1）—— 内容门控三级（全链/中链/免）：内容信号自动升级
     不问标签（红队 A4）；gate 依此渲染「建议 T3 预审」等分流建议
  ⑧ 渲染物取证（#351 M-C）—— 可渲染交付（glTF/IFC/RVM/3D/HUD 字样）而回执+T3
     报告全无渲染取证字样（截图/png/视觉复核…）→ 红项标记：机器判据全绿
     ≠用户可接受（视觉验收缺门三连击 2026-09-02：#320 乱放/#326 绿脉冲/#345 IFC）
     #495 M-3（第三十窗 2026-09-05）：词面信号×diff 渲染产物交叉降门——词面命中
     但 diff 零渲染产物路径（+++ b/ 行无 gltf/glb/ifc/rvm/vue/html/png/jpg/svg 等
     扩展名）→ ⚠ 不计红。实证：⑧ 上线以来 11 次裁决全为散文词面过匹配
     （fp-waivers 9 条 ⑧ 豁免+#480/#483 本窗 2 裁定，真阳性 0 例）；真产出可渲染
     物的交付其 diff 必含产物路径，红门照常命中（t999-render 夹具锚）
     #489（REWORK 与 M-3 语义协调）：交叉面=M-3 产物路径∪GUI 代码面（.py 新增行
     tkinter/pywebview，工单卡口径），M-3「词面-only→⚠」降门语义不变；裁定通道=
     api accept --adjudicate 8=理由（#351「声明的限制是否可接受」accept 侧落点，
     唯一红=⑧ 才放行+收口评论自曝）；⑧ 整项豁免事实入 out["waived"]（accept
     自曝与 ③ 同源）
     #364 M-3：调度席整项豁免（fp-waivers.json 该单 "⑧": {"lines": ["*"]}）→
     ⚪ 裁定留痕不计红
  ⑨ 知识锚点对照（#404；#620 起强制）—— diff 新增行检出字段/格式访问信号（代码文件
     才参与，只认字样不猜语义宁漏不误）而回执+T3 报告全无知识锚点声明
     （knowledge/ file:line、GLOSSARY §条目或「查无覆盖」声明）→ ❌ 拒绝收口
     （协调人令「后续程序都要跟知识库核对」：无锚点的访问方式=登记新黑盒，先学后试
     铁律扩展到全部程序单。#404→#620 提示期结束转强制：9 天抽样信号命中 4 单 7 次
     （#580 2 行+#576/#577/#578 共 6 次）全部声明在卷放行，零 ⚠ 无声明样本；
     漏带声明的补一节或「查无覆盖」一行即过，误伤成本 ≤ 一轮返工）
  ⑩ 合流探针（#459）—— 分支 vs **当前** origin/main 本地试合并
     （merge-tree --write-tree，fetch 后新 refs；Gitea mergeable 405 假阴不采用）：
     可行=✅；冲突=❌ REBASE-DUE 红（N 文件）——返工/交付前先 rebase，禁拖到终裁口

用法：
  python precheck.py <issue号>        # 对该单跑预检并贴评论（分支取 runs.json）
  python precheck.py --self-test      # 离线自检（临时 git 仓库+拼接式假密，不触网不发评论）

git 锚点默认 MAIN_REPO（与 housekeep 同源）：只 fetch/读引用/archive，不动其工作树；
分支树经 `git archive` 导出到临时目录检查，终了即删，全程不 checkout 任何工作树。
stdlib-only。
"""
import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
import urllib.request
from datetime import datetime
from pathlib import Path, PurePosixPath

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

API = "http://192.168.3.2:8418/api/v1"
REPO = "tianshuai/s3d-e3d-modelbridge"
MAIN_REPO = Path(r"C:\Github\s3d-e3d-modelbridge")
RUNS = Path(r"C:\Github\mb-workers\_dispatch\runs.json")
# #338：密扫误报豁免表——调度席手写唯一写入口（防滥用保证①：本脚本与 api.py 均不提供
# 任何写入命令），按 issue+检查项+行号三元组豁免；读侧 fail-closed（见 load_waivers）
FP_WAIVERS = Path(r"C:\Github\mb-workers\_dispatch\fp-waivers.json")
# 豁免行形态=secret_scan 命中串同款 "file:Lnn"（精确匹配，不支持通配）
WAIVER_LINE_RE = re.compile(r".+:L\d+")

TITLE = "### 巡检预检（自动）"

# #351 M-C：可渲染交付取证门——信号=回执/T3 报告声明了可渲染产出物；取证=渲染截图/
# 视觉复核字样。保守判据：只认字样不猜语义，宁漏不误（红项仅标记，判读留调度席——
# 「声明的限制是否可接受」正是调度席必须裁决而非免责的问题）。
VISUAL_SIGNAL_RE = re.compile(
    r"glTF|GLTF|\.glb|IFC[234]?|\.ifc|\bRVM\b|\.rvm|三维|3D ?模型|渲染|HUD|可视化")
VISUAL_EVIDENCE_RE = re.compile(
    r"截图|渲染图|\.png|\.jpg|\.jpeg|\.svg|\.gif|视觉复核|视觉验收|screenshot", re.IGNORECASE)
# #495 M-3：diff 渲染产物路径——unified diff 新增文件面（+++ b/ 行）中可渲染
# 交付物扩展名（3D/交换格式+图像+网页视图；.mac 宏源/纯文档不计——宁漏不误）。
# 用途=⑧ 红项降门交叉：词面信号命中而 diff 零渲染产物路径 → 散文词面过匹配
# （#359 族），降 ⚠ 不计红；词面信号×产物路径同现才维持 ❌ 红。
RENDER_ARTIFACT_PATH_RE = re.compile(
    r"^\+\+\+ b/(.+\.(?:gltf|glb|ifc|rvm|vue|html?|png|jpe?g|svg|gif))\s*$",
    re.IGNORECASE | re.MULTILINE)
# #489（REWORK 与 M-3 协调）：GUI 代码面——.py 新增行含 GUI 框架字样（tkinter/
# pywebview，只认字样不猜语义宁漏不误）与 M-3 产物路径并成 ⑧ 交叉面（工单卡
# 「仅当 diff 动 .py 含 tkinter/pywebview/前端路径或产物路径时触发」的代码面半边；
# 路径面以 M-3 的 RENDER_ARTIFACT_PATH_RE 为唯一实现，不另设重复面）。
RENDER_SURFACE_CODE_RE = re.compile(r"(?i)\b(?:tkinter|pywebview)\b")

# #404（协调人 2026-09-03 令「后续程序都要跟知识库核对，审查必须带上知识库核对」）：
# ⑨ 知识锚点对照——#404→#620 先提示式结束（2026-09-03→09-12 提示期 9 天抽样：
# 信号命中 4 单 7 次=#580 2 行+#576/#577/#578 共 6 次，全部声明在卷放行，
# 零 ⚠ 无声明样本；#620 即 #404 遗留的转强制评估单，前置单不再另立）。
# 信号/声明同 ⑧ 哲学：只认字样不猜语义，宁漏不误。
KB_ANCHOR_ENFORCE = True
# 字段/格式访问信号（对 diff 新增行）：二进制结构解析/十六进制魔数/产品与交换格式
# 扩展名/E3D COM 接口面/产品库 SQL——命中任一即视为「字段/格式访问」候选行
FIELD_ACCESS_RE = re.compile(
    r"(?ix)"
    r"struct\.(?:un)?pack(?:_from|_into)?|\bmemoryview\b|\bfrom_buffer\b|"
    r"\\x[0-9a-fA-F]{2}(?:\\x[0-9a-fA-F]{2}){3,}|\b0x[0-9a-fA-F]{8,}\b|"
    r"\.(?:rvm|vue|mdb2|att2|dgn|dxx|ifc|glb|gltf)\b|"
    r"\b(?:GetProperty|SetProperty|CommitAudited|NamedItem|JRevisionClass)\b|"
    r"\bINFORMATION_SCHEMA\b|\bSELECT\b[^;\n]{0,120}\bFROM\b")
# 信号面只看代码文件（.md/.txt 等文档行不参与——研报贴 hex 常量属正常引证，宁漏不误）
KB_CODE_FILE_RE = re.compile(
    r"\.(?:py|pyw|mac|cs|cpp|cc|cxx|h|hpp|hh|js|ts|ps1|psm1|bat|cmd|vb|bas|sql|lua|go|rs|java)$",
    re.IGNORECASE)
# 知识锚点声明（回执/T3 报告）：「知识锚点」节名 / knowledge/ 实体文件引用 /
# GLOSSARY §条目号；或显式查无覆盖声明（工人卡第 11 条同源口径）
KB_ANCHOR_DECL_RE = re.compile(
    r"知识锚点|knowledge/[\w./\-]+\.(?:md|py|json|csv)|§[A-Za-z]+\.\d+")
KB_NO_COVER_RE = re.compile(r"查无覆盖|已检索[^。\n]{0,30}无覆盖|无知识卷覆盖|无相关覆盖")

# 密扫（REDACT 思路放宽到 diff 行级）：key="实值" 与 Bearer/Basic/Token 认证头实值。
# #186：键名字面量≠实值——SECRET_RE 命中后取值段二次判定（_value_fake），杜绝
# 「apiKey = FAKE_KEY_PLACEHOLDER」这类占位值被标红（机械门互踩第三例，#174 建议）。
SECRET_RE = re.compile(
    r"(?ix)(?:password|passwd|pwd|secret|token|api[_-]?key|authorization)"
    r"\s*['\"]?\s*[:=]\s*['\"](?P<val>[^'\"]{6,})['\"]"
    r"|(?P<hdr>\b(?:Bearer|Basic|Token)\s+[A-Za-z0-9+/=._-]{16,})")
# 行级排除：env 引用/已脱敏整行形态（防误报；红项只标记，由调度席判读）
SECRET_LINE_EXCLUDE = ("<REDACTED>", "os.environ", "getenv", "process.env", "${", "{{")
# 值段占位词（不分大小写）：命中即放行——#184 两轮误报值 FAKE_KEY_PLACEHOLDER/sandbox.invalid 全覆盖
SECRET_VALUE_ALLOW = re.compile(
    r"(?i)placeholder|sandbox\.invalid|example\.(?:com|org)|fake|xxx+|test")
# 值段形似真凭据：长随机串/base64（16+ 无空白连续串）/JWT 三段 / 含 \ 或空白（URL userinfo 未转义符）
SECRET_VALUE_REAL = re.compile(
    r"^[A-Za-z0-9+/=._-]{16,}$"
    r"|^eyJ[A-Za-z0-9+/=._-]+\.[A-Za-z0-9+/=._-]+(?:\.[A-Za-z0-9+/=._-]+)?$"
    r"|[\s\\]")

# #195 A2：数值复算锚点——回执行同时出现 experiments/<path>.py 与自检 flag 才算
# （exit=0/PASS 计数行是佐证不是重跑对象；只重跑幂等只读 --selftest 约定项）
# T3 发现④：字符类含空格——带空格脚本路径不再截断误报「不在树」
SELFTEST_FLAG_RE = re.compile(r"--self-?test")
EXPERIMENT_SCRIPT_RE = re.compile(r"experiments[/\\][\w\-./\\ ]+?\.py", re.IGNORECASE)
RECEIPT_HINT_RE = re.compile(r"交付|回执")
SELFTEST_TIMEOUT = 120        # 秒/锚点（工单 #195 A2 口径）
MAX_SELFTEST_ANCHORS = 5      # 锚点上限——防超长回执把预检拖成小时级
# #607 M-2：⑤ 锚唯一降级红因——#555 严格门把真实仓 git 提交绑定纳入判定，归档
# 导出目录复现不了时 fail-closed BLOCKED（rc=2），provenance 纪律正确、不属内容红
CODE_COMMIT_UNAVAILABLE = "CODE-COMMIT-UNAVAILABLE"
# #634 P1：④ 门4c 唯一降级红因——抽取态 check_gate 以巡检解释器运行，而分支测试可
# 合法依赖 pyproject [project.optional-dependencies].validators 声明的可选外部校验器
# （#584 实证缺 ifcopenshell 7 错/#585 缺 OCP 8 错，worker/T3 真树同数全绿 286 OK——
# 环境受限非分支红因）。判据：唯一红门=门4c 且复跑 4c 的全部 ERROR/FAIL 块终局异常行
# 均为 ModuleNotFoundError 且顶层包 ∈ 分支 pyproject validators 声明面；任一红因超出
# 声明面（stdlib 名拼错等真实缺陷/FAIL 断言/无法解析）→ 照红 fail-closed 不放宽
# （#607 M-2 ⑤ 同构：仅此一种红因降级）；仅降预检 ④ 展示通道，真实工作树 check_gate
# 与 api accept（red=False 同过）语义零变化。
GATE4C_LABEL = "门4c/tests 框架"
GATE4C_SUMMARY_FAIL = "[FAIL] 门4/功能"
_MNFE_RE = re.compile(r"ModuleNotFoundError: No module named '([A-Za-z0-9_][A-Za-z0-9_.]*)'")
# 块内异常形态行（终局异常=最后一个匹配；unittest 错误块尾部分隔线是短横线且汇总
# 段 Ran/FAILED 会并入末块——按异常行提取而非取块尾行，#634 self-test 实证）
_EXC_LINE_RE = re.compile(r"^[A-Za-z_][\w.]*(?:Error|Exception|Exit|Interrupt)\b.*$", re.M)


def _declared_validator_mods(extract: Path) -> set[str]:
    """分支 pyproject validators 声明面（发行名小写归一，import 名==发行名对本仓成立）。
    解析失败（缺文件/缺节/坏 TOML）=空集 → 降级永不触发（fail-closed 照红）。"""
    try:
        data = tomllib.loads((extract / "pyproject.toml").read_text(encoding="utf-8"))
        items = data["project"]["optional-dependencies"]["validators"]
    except Exception:  # noqa: BLE001 — 任何解析异常都按未声明处理（宁红勿绿）
        return set()
    out: set[str] = set()
    for it in items or []:
        name = re.split(r"[<>=!\[]", str(it), maxsplit=1)[0].strip().lower()
        name = name.replace("-", "_")
        if name:
            out.add(name)
    return out


def _gate4c_missing_optional(output: str, declared: set[str]) -> list[str]:
    """门4c 全部红因（ERROR/FAIL 块）的终局异常行均为「声明过的可选校验器缺装」
    → 返回缺装顶层模块清单（排序）；任一不满足 → []（照红）。判据宁红勿绿：
    零红因可读/FAIL 断言块/未声明模块/解析异常一律不降级。终局异常行=块内最后一个
    异常形态行（链式异常取最末=真终局）。"""
    blocks = re.split(r"={20,}", output)
    bad = [b for b in blocks if re.match(r"\s*(?:ERROR|FAIL): ", b)]
    if not bad:
        return []
    mods: set[str] = set()
    for b in bad:
        exc = _EXC_LINE_RE.findall(b)
        if not exc:
            return []
        m = _MNFE_RE.fullmatch(exc[-1].strip())
        if not m:
            return []
        top = m.group(1).split(".")[0].lower()
        if top not in declared:
            return []
        mods.add(top)
    return sorted(mods)


def _rerun_gate4c_classify(extract: Path) -> tuple[list[str], str]:
    """按 check_gate 门4c 同口径复跑 unittest（cwd=extract、PYTHONPATH=src、600s 上限）
    全量捕获输出并分类。启动失败/超时 → ([], "")（照红）。输出尾供 ④ details 留证。"""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8",
           "PYTHONPATH": str(extract / "src") + os.pathsep + os.environ.get("PYTHONPATH", "")}
    try:
        r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"],
                           cwd=extract, env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=600)
    except (subprocess.TimeoutExpired, OSError):
        return [], ""
    output = (r.stdout or "") + "\n" + (r.stderr or "")
    return (_gate4c_missing_optional(output, _declared_validator_mods(extract)),
            "\n".join(output.splitlines()[-25:]).strip())
REVIEW_REPORT_HEAD = "### T3 预审报告"  # 与 spawn.build_review_prompt/patrol 同口径
# #195 E2：证据包机器绑定行——T3 证据包必须携带 diff-sha256，裁决时复算不符自动退回
DIFF_SHA_RE = re.compile(r"diff-sha256:\s*([0-9a-f]{16,64})")
FULL_DIFF_LINES = 300   # E1 全链信号：diff>300 行
FREE_DIFF_LINES = 50    # E1 免裁决直过条件：diff<50 行
DOC_EXTS = (".md", ".rst", ".txt")  # 纯文档判定（免裁决候选）
GUARD_PREFIXES = ("tools/", ".agents/")     # 守卫/precheck 路径（E1 全链信号）
CHAIN_FULL, CHAIN_MID, CHAIN_FREE = "全链", "中链", "免"


def _resolve_rng(anchor: Path, branch: str, num: int | None = None,
                 *, pr_lookup=None) -> tuple[str, str]:
    """#195 T3 发现②：diff 区间双口径——分支未合=`origin/main...origin/<branch>`
    （现行三点口径）；分支已合（分支头为 origin/main 祖先，含合入后自审的 refs 同指，
    三点恒空→指纹退化为空补丁绑定）改绑**已合提交区间**：查 Gitea 已合 PR 的
    merge_base（合并前基线）构 `merge_base..分支头`；PR 查不到则退回三点口径并在
    口径说明标注（行⑥文案可见，调度席可判）。pr_lookup 可注入（self-test 离线）。
    返回 (rng, 口径说明)。"""
    if _rev_exists(anchor, f"origin/{branch}") and _rev_exists(anchor, "origin/main"):
        merged = subprocess.run(
            ["git", "-C", str(anchor), "merge-base", "--is-ancestor",
             f"origin/{branch}", "origin/main"],
            capture_output=True).returncode == 0
        if not merged:
            return f"origin/main...origin/{branch}", "未合三点口径"
        tip = _git(anchor, "rev-parse", f"origin/{branch}").strip()
        look = pr_lookup
        if look is None:
            look = _default_pr_lookup
        try:
            mb = look(branch, num)
        except Exception:  # noqa: BLE001 — PR 查询失败降级不崩
            mb = None
        if mb:
            return f"{mb}..{tip}", f"已合区间口径 {mb[:8]}..{tip[:8]}"
        return (f"origin/main...origin/{branch}",
                "已合但区间不可得（无已合 PR 记录）——三点口径退化为空补丁，勿据此裁决")
    return f"origin/main...origin/{branch}", "未合三点口径"


def _default_pr_lookup(branch: str, num: int | None = None) -> str | None:
    """查已合 PR 的 merge_base（Gitea PR 对象字段，合并前基线）。失败返回 None。"""
    try:
        prs = gitea("GET", f"/repos/{REPO}/pulls?state=all&limit=50") or []
    except Exception:  # noqa: BLE001
        return None
    for p in prs:
        if isinstance(p, dict) and (p.get("head") or {}).get("ref") == branch \
                and p.get("merged") and p.get("merge_base"):
            return p["merge_base"]
    return None


def gitea(method: str, path: str, payload: dict | None = None, timeout: int = 15) -> object:
    out = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=http\nhost=192.168.3.2:8418\nusername=tianshuai\n",
        capture_output=True, text=True, encoding="utf-8", timeout=5).stdout
    pw = next(ln.split("=", 1)[1] for ln in out.splitlines() if ln.startswith("password="))
    auth = base64.b64encode(f"tianshuai:{pw}".encode()).decode()
    req = urllib.request.Request(f"{API}{path}", method=method)
    req.add_header("Authorization", f"Basic {auth}")
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req.add_header("Content-Type", "application/json; charset=utf-8")
    with urllib.request.urlopen(req, data, timeout=timeout) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body) if body else {}


# #364 M-2：同结论签名去重窗（秒）——10 分钟幂等窗放行后，最近一条 TITLE 评论与
# 本次 body 剥时间戳逐字节相同（同一 diff+同一结论）且在窗内仍判重复（零新信息不重贴）
SIGNATURE_DUPE_WIN = 6 * 3600
_BODY_TS_RE = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")


def _recent_precheck(comments: list[dict], now: float | None = None,
                     body: str | None = None) -> dict | None:
    """返回命中的最近一条预检评论（去重判定的判源），无命中返回 None。

    #153 D：10 分钟内已贴过巡检预检评论 → 命中（幂等去重）。#130 真实单自测
    二连（08:58/08:59 两条同头预检评论）教训：gate 重复流转/开发期自测都会造
    重复评论噪音。只认最近 5 条里的 TITLE 头评论，时间窗一过即放行。
    #364 M-2：10 分钟窗放行后加同结论签名去重——最近一条 TITLE 评论剥时间戳后
    与 body 全同且在 SIGNATURE_DUPE_WIN 内 → 仍命中。第十八窗实测 #359⑧ 红项
    20:42:34 贴出、调度席 20:44:09 已裁误报、豁免 21:08 才落表，21:07:28 预检
    重跑结论零变化仍重贴（24.9min>10min 窗）——同结论重贴只刷屏还抢在豁免落表
    前制造「豁免无效」假象。结论有变（REWORK 换 diff/豁免生效改⚪）剥时间戳即
    不同，照常放行。body=None 保持 #153 D 原口径（既有断言零变化）。
    #379 M-2：从「bool 判定」拆出「命中评论」本体——去重跳过时给手工直跑者
    回指既有评论（时刻+结论行），直跑轮从零信息变可决策（第二十窗实测 3/3 直跑
    全撞去重，[SKIP] 只说跳过不说结论，调度席还得自己翻评论）。
    """
    now_t = time.time() if now is None else now
    for c in reversed(comments[-5:]):
        if (c.get("body") or "").startswith(TITLE):
            try:
                ts = datetime.fromisoformat(
                    (c.get("created_at") or "").replace("Z", "+00:00")).timestamp()
            except ValueError:
                return None
            if (now_t - ts) < 600:
                return c
            if bool(
                body is not None
                and (now_t - ts) < SIGNATURE_DUPE_WIN
                and _BODY_TS_RE.sub("", c["body"]) == _BODY_TS_RE.sub("", body)):
                return c
            return None
    return None


def _recent_dupe(comments: list[dict], now: float | None = None,
                 body: str | None = None) -> bool:
    """#153 D/#364 M-2 去重判定（bool 薄封装，消费面零变化）。"""
    return _recent_precheck(comments, now=now, body=body) is not None


def _skip_pointer(matched: dict | None) -> str:
    """#379 M-2：去重跳过行的回指段——「（最近预检 @HH:MM：**结论：** …）」。

    created_at 解析失败/结论行缺失时退化为只报时刻或空段（不阻断跳过本身）。
    """
    if not matched:
        return ""
    seg = ""
    try:
        seg = "最近预检 @" + datetime.fromisoformat(
            (matched.get("created_at") or "").replace("Z", "+00:00")
        ).astimezone().strftime("%H:%M")
    except ValueError:
        return ""
    for ln in (matched.get("body") or "").splitlines():
        if ln.startswith("**结论：**"):
            seg += "：" + ln.strip()
            break
    return f"（{seg}）"


def post_comment(num: int, body: str) -> bool:
    """贴预检评论；返回是否真的贴了（10 分钟幂等/6h 同结论签名去重 → 跳过返回 False）。

    查询失败不阻断贴评论——宁可重复不可漏贴（预检红项是调度席裁决输入）。
    """
    try:
        cs = gitea("GET", f"/repos/{REPO}/issues/{num}/comments?limit=50")
        matched = _recent_precheck(list(cs or []), body=body)
        if matched is not None:
            # #379 M-2：跳过同时回指既有评论（时刻+结论行）——直跑者零成本拿到结论
            print(f"[SKIP] #{num} 已贴巡检预检评论且结论未变——幂等去重跳过"
                  f"{_skip_pointer(matched)}")
            return False
    except Exception:  # noqa: BLE001
        pass
    gitea("POST", f"/repos/{REPO}/issues/{num}/comments", {"body": body})
    return True


def _git(anchor: Path, *args: str, timeout: int = 180) -> str:
    r = subprocess.run(["git", "-C", str(anchor), *args], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} rc={r.returncode}: {r.stderr.strip()[-200:]}")
    return r.stdout


def _rev_exists(anchor: Path, ref: str) -> bool:
    return subprocess.run(["git", "-C", str(anchor), "rev-parse", "--verify", "-q", ref],
                          capture_output=True).returncode == 0


def _value_fake(m: re.Match) -> bool:
    """#186 值段判定：占位/假值形态放行。占位词、<...> 尖括号、空值，或值根本
    不形似真凭据（非长随机串/JWT/未转义 userinfo）→ True（不报红）。"""
    val = m.group("val")
    if val is None:  # Bearer/Basic/Token 头形态：值为其后的凭据串
        val = m.group("hdr").split(None, 1)[1]
    return bool(SECRET_VALUE_ALLOW.search(val)
                or (val.startswith("<") and val.endswith(">"))
                or not SECRET_VALUE_REAL.search(val))


def secret_scan(patch: str) -> list[str]:
    """扫 patch 新增行；返回命中清单 "file:Lnn"（只认 + 行，hunk 头跟踪行号）。"""
    hits: list[str] = []
    file, lineno = None, 0
    for ln in patch.splitlines():
        if ln.startswith("+++ b/"):
            file, lineno = ln[6:], 0
        elif ln.startswith("@@"):
            m = re.search(r"\+(\d+)", ln)
            # hunk 头给的是首行行号，循环里先自增再记录 → 这里存 -1 对齐
            lineno = int(m.group(1)) - 1 if m else lineno
        elif ln.startswith("+") and not ln.startswith("+++"):
            lineno += 1
            text = ln[1:]
            if any(x in text for x in SECRET_LINE_EXCLUDE):
                continue
            m = SECRET_RE.search(text)
            if m and not _value_fake(m):
                hits.append(f"{file}:L{lineno}")
    return hits


def added_code_lines(patch: str) -> list[str]:
    """⑨ 知识锚点对照（#404）信号面：patch 新增行中属于代码文件且命中
    FIELD_ACCESS_RE 的 "file:Lnn" 清单——hunk 行号跟踪同 secret_scan；文档扩展名
    不参与（宁漏不误，注释见 KB_CODE_FILE_RE）。"""
    hits: list[str] = []
    file, lineno = None, 0
    for ln in patch.splitlines():
        if ln.startswith("+++ b/"):
            file, lineno = ln[6:], 0
        elif ln.startswith("@@"):
            m = re.search(r"\+(\d+)", ln)
            lineno = int(m.group(1)) - 1 if m else lineno
        elif ln.startswith("+") and not ln.startswith("+++"):
            lineno += 1
            if file and KB_CODE_FILE_RE.search(file) and FIELD_ACCESS_RE.search(ln[1:]):
                hits.append(f"{file}:L{lineno}")
    return hits


def gui_code_lines(patch: str) -> list[str]:
    """⑧ GUI 代码面（#489）：patch 新增行中 .py 文件命中 RENDER_SURFACE_CODE_RE
    （tkinter/pywebview 字样）的 "file:Lnn" 清单——hunk 行号跟踪同 added_code_lines；
    字符串字面量/文案行同样命中（字样级判据），但只有与 ⑧ 词面信号同现才参与
    交叉红门，单独出现零效果。"""
    hits: list[str] = []
    file, lineno = None, 0
    for ln in patch.splitlines():
        if ln.startswith("+++ b/"):
            file, lineno = ln[6:], 0
        elif ln.startswith("@@"):
            m = re.search(r"\+(\d+)", ln)
            lineno = int(m.group(1)) - 1 if m else lineno
        elif ln.startswith("+") and not ln.startswith("+++"):
            lineno += 1
            if file and file.endswith(".py") and RENDER_SURFACE_CODE_RE.search(ln[1:]):
                hits.append(f"{file}:L{lineno}")
    return hits


def _valid_waiver_entry(e: object) -> bool:
    """#338 防滥用保证②：单条豁免规格校验——lines 非空列表（每项 file:Lnn 精确行形态）、
    reason 与 ts 非空字符串。任一缺 → 条目无效（视为无豁免，宁红勿绿）。
    #364 M-3：lines == ["*"] 整项豁免哨兵放行——判读型红项（⑧ 渲染物取证）无行号
    可寻址，第十八窗实测调度席给 #359⑧ 写 lines=["(non-renderable deliverable)"]
    被本校验逐条丢弃+⑧ 代码路径本就不消费豁免=裁定豁免双重不生效。哨兵必须是
    唯一元素（["*","x.py:L1"] 混合形态仍非法——"*" 不是行号，混入即规格不明）；
    哨兵仅供 ⑧ 消费（③ 行号匹配路径上 "*" 永不命中 file:Lnn，天然无效果）。"""
    if not isinstance(e, dict):
        return False
    lines = e.get("lines")
    if not isinstance(lines, list) or not lines:
        return False
    if lines != ["*"] and not all(
            isinstance(x, str) and WAIVER_LINE_RE.fullmatch(x) for x in lines):
        return False
    return (isinstance(e.get("reason"), str) and e["reason"].strip() != ""
            and isinstance(e.get("ts"), str) and e["ts"].strip() != "")


def _issue_state_online(num: int) -> str | None:
    """#338 closed 过滤的 state 查询；查询失败返回 None（调用方按非 open fail-closed）。"""
    try:
        return str((gitea("GET", f"/repos/{REPO}/issues/{num}") or {}).get("state") or "")
    except Exception:  # noqa: BLE001 — 网络故障 state 不可知=豁免失效（宁红勿绿）
        return None


def load_waivers(num: int, *, path: Path | None = None,
                 state: str | None = None) -> dict[str, dict]:
    """#338：读 issue num 的密扫误报豁免 → {检查项: 豁免条目}（只含通过规格校验的条目）。

    豁免表=调度席手写 _dispatch/fp-waivers.json（防滥用保证①：无任何 API 写入口），
    形态 {"<issue号>": {"③": {"lines": ["patrol.py:L1037"], "reason": "解析术语 token
    非凭据", "by": "dispatcher", "ts": "…"}}}；#364 M-3 起判读型项（⑧）用整项哨兵
    lines=["*"]。读侧三道 fail-closed：
      - issue 已关单（state!="open"，含查询失败不可知）→ {}——条目自动失效，
        旧豁免不得跨单/跨轮复用（读时过滤 closed）；
      - 文件缺失={}（常态无豁免）；损坏/顶层非 dict={}（fail-closed 视为无豁免）；
      - 单条缺 reason/ts/lines 非法 → 逐条丢弃（防滥用保证②）。
    state 缺省在线查（self-test 显式传参保持离线）；path 可注入供自检。"""
    if state is None:
        state = _issue_state_online(num)
    if state != "open":
        return {}
    try:
        data = json.loads((path or FP_WAIVERS).read_text(encoding="utf-8"))
    except OSError:
        return {}  # 文件不存在=无豁免（常态），非损坏
    except ValueError:
        return {}  # 损坏 → fail-closed 视为无豁免（红项照报，宁红勿绿）
    if not isinstance(data, dict):
        return {}
    raw = data.get(str(num))
    if not isinstance(raw, dict):
        return {}
    return {k: v for k, v in raw.items() if _valid_waiver_entry(v)}


def _extract_branch(anchor: Path, ref: str, dest: Path) -> None:
    """git archive 导出分支树到 dest（不 checkout、不动锚点工作树；防路径逃逸）。
    #607 M-1：archive 关 autocrlf smudge——缺省导出会被机器全局 autocrlf=true 改写
    EOL（实测 LF blob 导出成 CRLF），归档树不再是分支树字节，M-1 的 HEAD blob 逐字节
    等值即失真；关闭后 dest 内容=真分支 blob 字节（跨机器确定，self-test 锚验证）。"""
    raw = subprocess.run(["git", "-C", str(anchor), "-c", "core.autocrlf=false",
                          "archive", "--format=tar", ref],
                         capture_output=True, timeout=300, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(raw)) as tf:
        for m in tf.getmembers():
            p = PurePosixPath(m.name)
            if p.is_absolute() or ".." in p.parts:
                continue
            tf.extract(m, dest)


def _make_indexable(extract: Path) -> None:
    """④ 门3 需 git 上下文：build_kb_index 只收录 `git ls-files` 已跟踪文件，archive 导出
    目录无 .git 时 fail-closed exit 2（首跑假红实证）→ 就地 init+add 建索引，语义与真实
    仓一致（.gitignore 仍生效）。#607 M-1：add 后补 commit（-c 注入一次性身份不落全局
    配置）——无 HEAD 时 `git show HEAD:<path>`/`git rev-parse HEAD` 必炸：#578
    committed-bytes 锚两轮 setUpClass ERROR、#555 严格门 CODE-COMMIT-UNAVAILABLE
    三轮实证。archive/add 双关 autocrlf（_extract_branch 同单改造）保归档树=真分支
    blob 字节（HEAD blob 逐字节一致，self-test 锚验证）；commit 失败（幂等重跑无
    变更/空树）不阻断——索引仍在，仅退回无 HEAD 形态由 M-2 ⑤ 降级兜底。"""
    subprocess.run(["git", "-C", str(extract), "init", "-q"],
                   capture_output=True, timeout=60)
    subprocess.run(["git", "-C", str(extract), "-c", "core.autocrlf=false",
                    "add", "-A"], capture_output=True, timeout=300)
    subprocess.run(["git", "-C", str(extract), "-c", "user.name=precheck",
                    "-c", "user.email=precheck@local", "commit", "-qm",
                    "precheck-extract"], capture_output=True, timeout=300)


def _ruff_changed(extract: Path, pyfiles: list[str]) -> list[str] | None:
    """逐文件 ruff check；返回红文件清单；ruff 缺失/异常返回 None（调用方 fail-closed）。"""
    ruff = shutil.which("ruff")
    if ruff is None:
        return None
    bad: list[str] = []
    try:
        for rel in pyfiles:
            r = subprocess.run([ruff, "check", rel], cwd=extract, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=60)
            if r.returncode != 0:
                bad.append(rel)
    except subprocess.SubprocessError:
        return None
    return bad


def _run_gates(extract: Path) -> tuple[bool, str, str]:
    cg = extract / "tools" / "check_gate.py"
    if not cg.exists():
        return False, "❌ tools/check_gate.py 缺失", ""
    r = subprocess.run([sys.executable, str(cg)], cwd=extract, capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=600)
    if r.returncode == 0:
        return True, "✅ PASS（三门全过，含 build_kb_index --check）", ""
    failed = [ln.strip() for ln in (r.stdout or "").splitlines()
              if ln.strip().startswith("[FAIL]")]
    # #634 P1：唯一红门=门4c → 按同口径复跑 4c 取全量输出分类，红因全为分支
    # pyproject validators 声明面的可选校验器缺装 → ⚠ 通道受限不计红（仅此一种
    # 红因降级，#607 M-2 ⑤ 同构）；其余红因照红 fail-closed 不放宽
    non4c = [ln for ln in failed
             if GATE4C_LABEL not in ln and ln != GATE4C_SUMMARY_FAIL]
    if failed and not non4c:
        mods, tail = _rerun_gate4c_classify(extract)
        if mods:
            return True, ("⚠ 门4c 通道受限（解释器缺可选校验器：" + "、".join(mods)
                          + "）——抽取态环境受限非分支红因；权威=工人/T3 真实工作树重跑"
                            "（#634 判据：红因⊆pyproject validators 声明面）"), tail
    return False, "❌ FAIL（" + "；".join(failed[:3]) + "）", ""


def extract_selftest_anchors(body: str) -> list[tuple[str, str]]:
    """#195 A2：从回执正文提取自检锚点 → [(脚本相对路径, flag)]。
    只认同行出现 experiments/<path>.py 与 --self-test/--selftest；剥反引号无关紧要
    （字符类本就不含反引号）；拒绝目录穿越（..）与重复脚本；上限 MAX_SELFTEST_ANCHORS。"""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for ln in (body or "").splitlines():
        if not SELFTEST_FLAG_RE.search(ln):
            continue
        for m in EXPERIMENT_SCRIPT_RE.finditer(ln):
            rel = m.group(0).replace("\\", "/")
            parts = rel.split("/")
            if ".." in parts or rel in seen:
                continue
            seen.add(rel)
            out.append((rel, "--self-test" if "--self-test" in ln else "--selftest"))
            if len(out) >= MAX_SELFTEST_ANCHORS:
                return out
    return out


def _venv_python() -> str:
    """#195 A2：复算解释器=主仓 venv python（与工人运行环境同源）；缺位回退当前解释器。"""
    cand = MAIN_REPO / ".venv" / "Scripts" / "python.exe"
    return str(cand) if cand.is_file() else sys.executable


def run_selftest_anchor(extract: Path, rel: str, flag: str, *, py: str | None = None,
                        timeout: int = SELFTEST_TIMEOUT
                        ) -> tuple[bool, str, str, bool]:
    """重跑单个幂等只读自检锚点（cwd=分支树导出目录）。返回（通过?, exit 摘要, 输出尾,
    通道受限?）。超时/启动失败按失败计；输出尾只进 details 区（表内摘要不含管道符防
    破表）。#607 M-2：rc=2 且输出含 CODE-COMMIT-UNAVAILABLE → 通道受限（git 上下文
    依赖锚）——锚把真实仓 git 提交绑定纳入判定，归档目录复现不了属 provenance 纪律
    正确的 fail-closed（#555 三轮实证），按 ⚠ 降级不计红；**仅此一种红因降级**，
    其余 rc≠0 照红（fail-closed 不放宽）。"""
    try:
        r = subprocess.run([py or _venv_python(), rel, flag], cwd=extract,
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return (False, f"超时>{timeout}s",
                f"$ python {rel} {flag}\n(超时 {timeout}s 已截断)", False)
    except OSError as exc:
        return False, "启动失败", f"$ python {rel} {flag}\n{exc!r}"[:300], False
    tail = ((r.stdout or "") + (r.stderr or "")).strip()[-300:]
    if r.returncode == 2 and CODE_COMMIT_UNAVAILABLE in tail:
        return (False, f"exit={r.returncode}",
                f"$ python {rel} {flag}\n{tail or '(无输出)'}", True)
    ok = r.returncode == 0
    return ok, f"exit={r.returncode}", f"$ python {rel} {flag}\n{tail or '(无输出)'}", False


def _fetch_receipt_body(num: int) -> str:
    """#195 A2：拉 issue 评论找交付回执正文（倒查 10 条，跳过预检/预审头评论）。
    查询失败/无回执返回空串——行⑤降级「不适用」，绝不让复算故障打断整张预检。"""
    try:
        cs = gitea("GET", f"/repos/{REPO}/issues/{num}/comments?limit=50") or []
    except Exception:  # noqa: BLE001 — 网络故障降级而非整表红
        return ""
    for c in reversed(cs[-10:]):
        b = c.get("body") or ""
        head = b[:200]
        if head.startswith(TITLE) or head.startswith(REVIEW_REPORT_HEAD):
            continue
        if RECEIPT_HINT_RE.search(head):
            return b
    return (cs[-1].get("body") or "") if cs else ""


def _fetch_comments(num: int) -> list:
    """拉 issue 评论（失败返回空表——⑥⑦行降级，不打断预检）。"""
    try:
        return gitea("GET", f"/repos/{REPO}/issues/{num}/comments?limit=50") or []
    except Exception:  # noqa: BLE001
        return []


def collect_t3_reports(comments: list) -> str:
    """⑥ T3 报告族收集（#489）：正文+勘误全扫——「取最后一条报告头评论」曾把
    后置勘误评论误读成报告本体（#480 先例：11:30 正文带 sha、11:31 勘误同头无
    sha），指纹解析落「E2 前格式」⚠。改按时间正序拼接全部报告头评论（限最近
    10 条窗口不变），sha/取证/锚点字样任一在其一即被扫到（⑥⑧⑨ 共用该文本）。"""
    return "\n".join((c.get("body") or "") for c in comments[-10:]
                     if (c.get("body") or "").startswith(REVIEW_REPORT_HEAD))


def _rework_rebind_pending(comments: list) -> bool:
    """⑥ M-1（#621）：REWORK 重交付待重绑判定——最近回执族评论（首行 # 标题且含
    「回执」：`## 工单 #N 交付回执`/`## 工单 #N REWORK 回执`）的 created_at 是否晚于
    T3 报告族（REVIEW_REPORT_HEAD 头）最新 created_at。

    真=预期中间态：重交付回执已贴、T3 复审尚未重绑新指纹（#581 05:46/#582 10:06
    与 11:28 三实证——T3 判词「代码/几何/测试零触碰」的纯文档勘误轮，新指纹必然
    与旧证据包不符，调度席三起照单受理，❌ 红项全部沦为噪音）。假=回执不晚于
    报告（审查后补丁漂移的真 TOCTOU）或时间戳缺失/解析失败/混杂不可比——一律
    False 保守回落 ❌，#195 E2「不接受解释」口径零放宽。"""
    rep_ts = rec_ts = None
    for c in (comments or [])[-10:]:  # 与 collect_t3_reports 同窗口口径
        if not isinstance(c, dict):
            continue
        raw = str(c.get("created_at") or "")
        try:
            t = datetime.fromisoformat(raw)
        except ValueError:
            continue
        lines = (c.get("body") or "").splitlines()
        first = lines[0].strip() if lines else ""
        if first.startswith(REVIEW_REPORT_HEAD):
            if rep_ts is None or t > rep_ts:
                rep_ts = t
        elif first.startswith("#") and "回执" in first:
            if rec_ts is None or t > rec_ts:
                rec_ts = t
    if rec_ts is None or rep_ts is None:
        return False
    try:
        return rec_ts > rep_ts
    except TypeError:  # aware/naive 混杂不可比，保守回落
        return False


def classify_review_chain(tier: str, diff_lines: int, changed_files: list[str],
                          has_anchors: bool) -> tuple[str, list[str]]:
    """#195 E1（三席审查重构）：审查链级内容门控——弃纯 tier 标签（红队 A4：标签由
    受益方贴）。返回（链级, 命中信号清单）。
      全链（precheck+T3 证据包+裁决）：内容信号任一命中即升级**不问标签**（diff>300 行 /
        涉数值断言 / 动 src/ 生产码 / 动守卫·precheck·知识卷路径）；或 tier=T3；
      中链（precheck+主对话顺带审）：T2 小单/同簇跟进；
      免（precheck 全绿+diff<50 行直过，事后 10% 抽检）：T0/T1/纯文档。"""
    signals: list[str] = []
    doc_only = bool(changed_files) and all(f.endswith(DOC_EXTS) for f in changed_files)
    if any(f.startswith("src/") for f in changed_files):
        signals.append("动 src/ 生产码")
    if any(f.startswith(GUARD_PREFIXES) for f in changed_files):
        signals.append("动守卫/precheck 路径")
    if any(f.startswith("knowledge/") for f in changed_files):
        signals.append("动知识卷")
    if has_anchors:
        signals.append("涉数值断言（回执自检锚点）")
    if not doc_only and diff_lines > FULL_DIFF_LINES:
        signals.append(f"diff {diff_lines} 行>{FULL_DIFF_LINES}")
    if signals:  # 内容信号自动升级，不问标签
        return CHAIN_FULL, signals
    if tier == "T3":
        return CHAIN_FULL, ["tier=T3"]
    if doc_only:
        return CHAIN_FREE, ["纯文档"]
    if tier == "T2":
        return CHAIN_MID, []
    return CHAIN_FREE, []  # T0/T1/缺 tier


def _diff_stats(anchor: Path, rng: str) -> tuple[int, str, str]:
    """diff 行数（numstat 增删合计）/ --stat 尾行摘要 / 全补丁 sha256（E2 绑定用）。
    #307：patch 指纹=raw bytes 口径——不经 _git 的 text=True（universal newlines 把
    分支内 CRLF 文件的补丁 \\r\\n 压成 \\n，且非 UTF-8 字节被 replace），曾致 #280 收口
    误红 c291f≠cf964f。此处与 spawn._diff_fingerprint（T3 席证据包口径）同款
    capture_output 直取 stdout bytes 做 sha256，全链同口径。"""
    import hashlib
    numstat = _git(anchor, "diff", rng, "--numstat")
    lines = 0
    for ln in numstat.splitlines():
        parts = ln.split("\t")
        if len(parts) >= 3:
            for v in parts[:2]:
                if v.isdigit():
                    lines += int(v)
    stat = _git(anchor, "diff", rng, "--stat")
    summary = stat.strip().splitlines()[-1].strip() if stat.strip() else "（空 diff）"
    r = subprocess.run(["git", "-C", str(anchor), "diff", rng],
                       capture_output=True, timeout=180)
    if r.returncode != 0:
        raise RuntimeError(f"git diff {rng} rc={r.returncode}: "
                           + r.stderr.decode("utf-8", errors="replace").strip()[-200:])
    return lines, summary, hashlib.sha256(r.stdout).hexdigest()


# #459：merge-tree --write-tree 输出首行=合并结果 tree oid（40/64 hex）——rc=1 时
# 唯一可信的「真冲突 vs 探针故障」判别式（坏引用/旧 git 同样 rc=1 但首行是报错文案，
# 实测 git 2.55：`merge-tree: <ref> - not something we can merge` rc=1）
_MERGE_TREE_OID_RE = re.compile(r"^[0-9a-f]{40,64}$")


def merge_probe(anchor: Path, branch: str, *,
                branch_ref: str | None = None) -> tuple[bool, list[str]]:
    """⑩ 合流探针（#459）：本地试合并 origin/main × 分支头 →（可合并?, 冲突文件清单）。

    实现=git merge-tree --write-tree（内存态真实合并，git ≥2.38；不建 worktree、
    不动任何工作树与索引，锚点仓只新增不可达对象——与 fetch 落对象同类，gc 自然
    回收）。不用 Gitea PR mergeable 字段：异步计算有 405 假阴（#444 复盘裁定
    「本地试合并为准」）。分支已含于 main（已合/无交叠）=可合并（merge 结果=main 树）。
    输出解析：rc=0=干净（首行 oid 即全部）；rc=1 且首行为 oid=真冲突（oid 行后到
    空行前=冲突文件名，其后为 Auto-merging/CONFLICT 信息段）；rc=1 但首行非 oid=
    探针故障（坏引用等），抛 RuntimeError——调用方 fail-closed 计红（同 ② ruff
    不在 PATH 口径）。branch_ref 可注入（实测未推送的本地活分支 tip）。
    """
    ref = branch_ref or f"origin/{branch}"
    r = subprocess.run(
        ["git", "-C", str(anchor), "merge-tree", "--write-tree", "--name-only",
         "origin/main", ref],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=300)
    lines = r.stdout.splitlines()
    if r.returncode == 0:
        return True, []
    if r.returncode != 1 or not lines or not _MERGE_TREE_OID_RE.match(lines[0]):
        raise RuntimeError(f"git merge-tree rc={r.returncode}: "
                           + (r.stdout.strip() or r.stderr.strip())[-200:])
    conflicts: list[str] = []
    for ln in lines[1:]:
        if not ln.strip():
            break  # 空行=冲突文件段结束，其后为 Auto-merging/CONFLICT 信息段
        conflicts.append(ln.strip())
    return False, conflicts


def run_precheck(num: int, branch: str, *, anchor: Path = MAIN_REPO, gates: bool = True,
                 do_fetch: bool = True, receipt_body: str | None = None,
                 t3_report: str | None = None, comments: list | None = None,
                 tier: str = "",
                 out: dict | None = None, enforce_t3: bool = False,
                 pr_lookup=None, waiver_path: Path | None = None,
                 waiver_state: str | None = None) -> tuple[str, bool]:
    """跑九项机械预检（⑧ #351 M-C 起；⑨ #404 知识锚点对照 #620 起强制），返回（评论 body,
    有无红项）。任何一步故障都折算为红项不抛出。
    #195 A2：receipt_body/t3_report None 时在线拉取（self-test 显式传参保持离线）；
    #195 E1/E2：tier 供链级分类；out 可选字典回传机器元数据（chain/chain_signals/
    red/diff_lines/diff_sha/diff_rng/t3_bound/waived）供 gate 建议行与 api accept 校验使用。
    #195 T3 发现②：diff 区间双口径（未合三点/已合 PR merge_base 区间，_resolve_rng），
    行⑥文案带口径标注；发现① F2：enforce_t3=True（api accept 收口口径）时全链单
    无 T3 证据包=❌红拒收，False（gate 巡检口径）仅 ⚠ 提示不红。pr_lookup 可注入离线。
    #338：waiver_path/waiver_state 可注入豁免表读侧（缺省=生产 fp-waivers.json+在线查
    issue state），③ 密扫命中行先查豁免（issue+检查项+行号三元组）——已豁免项标
    ✅ 不计红且 out["waived"] 回传（api accept 收口评论自曝用）；豁免读侧全程
    fail-closed（损坏/非法/closed 一律视为无豁免）。#364 M-3：⑧ 渲染物取证消费
    整项豁免哨兵（lines=["*"]，判读型红项无行号可寻址）——⚪ 裁定留痕不计红，
    #489 起豁免事实同入 out["waived"]（accept 自曝数据源一致）。#489：⑥ 报告族
    全扫（正文+勘误任一含 sha 即绑定）；out["red_items"]=红项标签清单（api accept
    ⑧ inline 裁定通道消费面：唯一红=⑧ 才许 --adjudicate 8=理由 放行）；
    out["render_surface"]=diff 渲染面（M-3 产物路径∪GUI 代码面）有无。
    M-1（#621）：comments 可注入评论族（离线自检；t3_report 注入而 comments 未注
    入时不在线拉取）；⑥ SHA 不符且 gate 口径（enforce_t3=False）下，最近回执族
    评论晚于 T3 报告族 → ⚠「REWORK 重交付待复审重绑」不计红——同轮 REVIEW-DUE
    已重新叫审，红项只会白耗调度席裁决（#581/#582 三实证）；accept 收口口径
    （enforce_t3=True）与 t3_bound=mismatch 零变化，F2 继续拒收。"""
    rows: list[tuple[str, str]] = []
    details: list[tuple[str, str]] = []
    red = False
    rng, rng_note = f"origin/main...origin/{branch}", "未合三点口径"
    waivers = load_waivers(num, path=waiver_path, state=waiver_state)
    if out is not None:
        out.update({"chain": "", "chain_signals": [], "red": None, "diff_lines": 0,
                    "diff_sha": "", "diff_rng": rng, "t3_bound": "none", "waived": [],
                    "rebase_due": None, "red_items": [], "render_surface": None})
    try:
        if do_fetch:
            _git(anchor, "fetch", "origin", "main", branch, timeout=300)
        rng, rng_note = _resolve_rng(anchor, branch, num, pr_lookup=pr_lookup)
        if out is not None:
            out["diff_rng"] = rng
        if not _rev_exists(anchor, f"origin/{branch}"):
            rows.append(("① diff/提交数", f"❌ origin/{branch} 不存在（未推送或已删）——无法预检"))
            red = True
        else:
            commits = int((_git(anchor, "rev-list", "--count",
                                f"origin/main..origin/{branch}")).strip() or 0)
            # M-2（#621）：三点口径提交数含父链携带（#579 22 提交/#580 29 提交型——
            # main..branch 把 codex 支父链全量计入），调度席本窗两贴「净增量以
            # merge-base 口径核」预检口径注记（#579 00:45/#580 02:07）。① 行直接
            # 并列净增量，注记常识化；⚠ 触发口径不变（仍 gross>3，零语义变更）
            try:
                _mb = _git(anchor, "merge-base", "origin/main",
                           f"origin/{branch}").strip()
                _net = int((_git(anchor, "rev-list", "--count",
                                 f"{_mb}..origin/{branch}")).strip() or 0)
                net_note = f"（净增量 {_net}，merge-base 口径）"
            except Exception:  # noqa: BLE001 — 净增量辅注失败不阻断 ① 行主体
                net_note = ""
            diff_lines, summary, diff_sha = _diff_stats(anchor, rng)
            if out is not None:
                out["diff_lines"], out["diff_sha"] = diff_lines, diff_sha
            warn = " ⚠提交数>3" if commits > 3 else ""
            rows.append(("① diff/提交数",
                         f"{'✅' if commits <= 3 else '⚠'} {commits} commits{net_note}"
                         f" · {summary}{warn}" + f"（口径：{rng_note}）"))
            stat = _git(anchor, "diff", rng, "--stat")
            details.append(("diff --stat", f"```\n{stat.strip()[:3000]}\n```"))
            files = [ln.strip() for ln in
                     _git(anchor, "diff", rng, "--name-only").splitlines() if ln.strip()]
            pyfiles = [f for f in files if f.endswith(".py")]

            extract = Path(tempfile.mkdtemp(prefix="mb-precheck-"))
            try:
                _extract_branch(anchor, f"origin/{branch}", extract)
                _make_indexable(extract)
                # ② ruff 逐文件（分支改动 .py；全树由④门1 覆盖）
                if not pyfiles:
                    rows.append(("② ruff 逐文件", "✅ 分支无 .py 改动"))
                else:
                    bad = _ruff_changed(extract, pyfiles)
                    if bad is None:
                        rows.append(("② ruff 逐文件", "❌ ruff 不在 PATH（fail-closed）"))
                        red = True
                    else:
                        rows.append(("② ruff 逐文件",
                                     (f"❌ 红 {len(bad)}/{len(pyfiles)}：" + "、".join(bad[:10]))
                                     if bad else f"✅ 全绿（{len(pyfiles)} 个改动 .py）"))
                        red |= bool(bad)
                        details.append(("改动 .py 清单",
                                        "\n".join(f"- {f}" for f in pyfiles)))
                # ③ 密扫（diff 新增行）——#338：命中行先查豁免表（issue+检查项+行号三元组）。
                # 全部命中已豁免 → ✅(waived 理由首 20 字) 不计红 + out 回传；部分豁免照红
                # （防一条豁免吞掉同项其余真凭据命中）；豁免表读侧故障=无豁免（load_waivers
                # fail-closed），此处无额外信任
                patch_u0 = _git(anchor, "diff", rng, "-U0")  # ③ 密扫与 ⑨ 锚点对照共用
                hits = secret_scan(patch_u0)
                wv3 = waivers.get("③") or {}
                wv_lines = set(wv3.get("lines") or [])
                waived_hits = [h for h in hits if h in wv_lines]
                hits = [h for h in hits if h not in wv_lines]
                if hits:
                    note3 = "❌ 命中 " + str(len(hits)) + " 处：" + "；".join(hits[:8])
                    if waived_hits:
                        note3 += f"（另 {len(waived_hits)} 处已豁免：{'、'.join(waived_hits[:4])}）"
                    rows.append(("③ 密扫", note3))
                    red = True
                elif waived_hits:
                    reason3 = str(wv3.get("reason") or "")
                    rows.append(("③ 密扫",
                                 f"✅ 命中 {len(waived_hits)} 处已豁免（{reason3[:20]}）"
                                 "——fp-waivers 调度席裁定"))
                    if out is not None:
                        out["waived"].append({"item": "③", "lines": waived_hits,
                                              "reason": reason3})
                else:
                    rows.append(("③ 密扫", "✅ 未命中"))
                # ④ 三门+索引（check_gate = 全树 ruff + 体积 + build_kb_index --check）
                if gates:
                    ok, note, g4c_tail = _run_gates(extract)
                    rows.append(("④ 三门+索引", note))
                    if g4c_tail:
                        details.append(("④ 门4c 复跑输出尾（缺装证据）",
                                        f"```\n{g4c_tail}\n```"))
                    red |= not ok
                # ⑤ 数值复算（#195 A2）：回执声明的 experiments/ 自检锚点逐个重跑
                # （幂等只读 --selftest 约定；失败仅标红不自动打回，判读留调度席）
                body = receipt_body if receipt_body is not None else _fetch_receipt_body(num)
                anchors = extract_selftest_anchors(body)
                if not anchors:
                    rows.append(("⑤ 数值复算", "— 回执未声明 experiments/ 自检锚点（不适用）"))
                else:
                    missing = [rel for rel, _ in anchors if not (extract / rel).is_file()]
                    fails: list[str] = []
                    passes: list[str] = []
                    limited: list[str] = []
                    tails: list[str] = []
                    for rel, flag in anchors:
                        if not (extract / rel).is_file():
                            continue
                        ok_a, summ, tail, lim = run_selftest_anchor(extract, rel, flag)
                        # #607 M-2：仅 CODE-COMMIT-UNAVAILABLE(rc=2) 降级 ⚠ 不计红，
                        # 其余红因照红（fails）——降级锚输出尾仍进 details 留证
                        (limited if lim else passes if ok_a else fails).append(
                            f"{rel}（{summ}）")
                        tails.append(tail)
                    bits = []
                    if fails:
                        bits.append(f"❌ 复算失败 {len(fails)}：{'、'.join(fails)}")
                    if passes:
                        bits.append(f"✅ 复算通过 {len(passes)} 锚点")
                    if limited:
                        bits.append(f"⚠ 通道受限（git 上下文依赖锚）{len(limited)}："
                                    + "、".join(limited))
                    if missing:
                        bits.append(f"⚠ 脚本不在树 {len(missing)}：{'、'.join(missing)}")
                    rows.append(("⑤ 数值复算", "；".join(bits)))
                    red |= bool(fails)
                    if tails:
                        details.append(("⑤ 自检锚点复算输出",
                                        "\n\n".join(f"```\n{t}\n```" for t in tails)))
                # ⑥ 证据包绑定（#195 E2）：T3 证据包 diff-sha256 vs 当前补丁复算——
                # 不符自动退回（TOCTOU：证据包过时即失效），不接受解释。
                # T3 发现②：rng 双口径（_resolve_rng），已合场景绑区间而非空补丁。
                # #489：报告族=正文+勘误全扫（collect_t3_reports）——后置勘误评论
                # 曾使「取最后一条」读到无 sha 勘误体落「E2 前格式」⚠（#480 先例）
                # M-1（#621）：comments 可注入（离线自检）；t3_report 注入且未注入
                # comments 时不在线拉取（保持离线性），此时降门判定自然失活=保守 ❌。
                if comments is None:
                    comments = [] if t3_report is not None else _fetch_comments(num)
                report = (t3_report if t3_report is not None
                          else collect_t3_reports(comments))
                if out is not None:
                    out["t3_bound"] = "none" if not report else "present"
                # T3 发现① F2：链级先行——全链单无 T3 证据包时，收口口径
                # （enforce_t3=True，api accept）红=拒绝收口；巡检口径（gate）仅 ⚠ 提示
                chain, chain_signals = classify_review_chain(
                    tier, diff_lines, files, bool(anchors))
                if out is not None:
                    out["chain"], out["chain_signals"] = chain, chain_signals
                if not report:
                    if chain == CHAIN_FULL and enforce_t3:
                        rows.append(("⑥ 证据包绑定",
                                     f"❌ 全链单无 T3 证据包——拒绝收口（F2；口径：{rng_note}）"))
                        red = True
                        if out is not None:
                            out["t3_bound"] = "missing"
                    elif chain == CHAIN_FULL:
                        rows.append(("⑥ 证据包绑定",
                                     f"⚠ 全链单尚无 T3 证据包（收口时强制，F2；口径：{rng_note}）"))
                    else:
                        rows.append(("⑥ 证据包绑定", "— 无 T3 证据包（非全链或未派预审）"))
                else:
                    # #489：报告族内全部 sha 参与比对，任一匹配即过（正文+勘误任一
                    # 携带即绑定）；全无 sha=前格式 ⚠；有 sha 全不匹配=过时 ❌
                    shas = DIFF_SHA_RE.findall(report)
                    if not shas:
                        rows.append(("⑥ 证据包绑定",
                                     "⚠ 证据包未携带 diff-sha256（E2 前格式）——建议补派"))
                    elif diff_sha in shas:
                        rows.append(("⑥ 证据包绑定",
                                     f"✅ 与当前补丁一致（{diff_sha[:16]}…，口径：{rng_note}）"))
                        if out is not None:
                            out["t3_bound"] = "match"
                    elif not enforce_t3 and _rework_rebind_pending(comments):
                        # M-1（#621）：gate 巡检口径下，重交付回执晚于 T3 报告族=
                        # REWORK 重交付待复审重绑的预期中间态——同轮 REVIEW-DUE 已
                        # 重新叫审，❌「自动退回」只会白耗一次调度席裁决（#581/#582
                        # 三实证全部照单受理）。降 ⚠ 标记，red 不置位；accept 收口
                        # 口径（enforce_t3=True）不降，t3_bound 仍 mismatch，
                        # api F2 实质校验继续拒绝收口——E2 TOCTOU 零放宽。
                        rows.append(("⑥ 证据包绑定",
                                     f"⚠ REWORK 重交付待复审重绑（证据包 {shas[0][:16]}… ≠ "
                                     f"当前 {diff_sha[:16]}…，accept 收口仍强制绑定；"
                                     f"口径：{rng_note}）"))
                        if out is not None:
                            out["t3_bound"] = "mismatch"
                    else:
                        rows.append(("⑥ 证据包绑定",
                                     f"❌ diff SHA 不符（证据包 {shas[0][:16]}… ≠ 当前 "
                                     f"{diff_sha[:16]}…，口径：{rng_note}）——证据包过时，自动退回"))
                        red = True
                        if out is not None:
                            out["t3_bound"] = "mismatch"
                # ⑦ 审查链级（#195 E1）：内容门控三级——建议分流由 gate 依此渲染
                rows.append(("⑦ 审查链级", f"**{chain}**" + (f"（{'、'.join(chain_signals)}）" if chain_signals else "")
                             + "；全链=precheck+T3 证据包+裁决 / 中链=主对话顺带审 / 免=直过+10% 抽检"))
                # ⑧ 渲染物取证（#351 M-C）：可渲染交付而回执+T3 报告全无渲染取证字样 → 红
                # （标记不打回）——视觉验收缺门三连击（2026-09-02）：机器判据全绿+诚实登记
                # ≠用户可接受，产出可渲染物的交付没人渲染过；红项迫使调度席裁决
                # 「声明的限制是否可接受」而非把诚实登记当免责。
                vis_doc = (body or "") + "\n" + (report or "")
                m_sig = VISUAL_SIGNAL_RE.search(vis_doc)
                wv8 = waivers.get("⑧")
                if not m_sig:
                    rows.append(("⑧ 渲染物取证", "— 未检出可渲染交付信号（不适用）"))
                elif VISUAL_EVIDENCE_RE.search(vis_doc):
                    rows.append(("⑧ 渲染物取证",
                                 f"✅ 已见渲染取证字样（{VISUAL_EVIDENCE_RE.search(vis_doc).group(0)}）"))
                elif wv8 is not None:
                    # #364 M-3：调度席整项豁免（lines=["*"] 哨兵）——误报裁定落痕，
                    # 机器判据不再重复标记（第十八窗 #359⑧ 裁定后豁免不生效教训）；
                    # #489：豁免事实入 out["waived"]，accept 收口自曝与 ③ 同一数据源
                    rows.append(("⑧ 渲染物取证",
                                 f"⚪ 调度席豁免（{wv8.get('by', '?')} {wv8.get('ts', '?')}："
                                 f"{wv8.get('reason', '')}）——裁定留痕，不再重复标记"))
                    if out is not None:
                        out["waived"].append({"item": "⑧", "lines": ["*"],
                                              "reason": str(wv8.get("reason") or "")})
                else:
                    # #495 M-3：词面信号×diff 渲染产物交叉降门——⑧ 上线以来 11 次调度席
                    # 裁决全部为散文词面过匹配（fp-waivers 9 条 ⑧ 豁免+#480/#483 本窗
                    # 2 裁定：HUD/RVM/渲染 字样出现在管线描述/勘误措辞/设计卷文本即
                    # 触发，真阳性 0 例），每例白耗一次人工裁决并拖住收口。现要求词面
                    # 信号与 diff 渲染产物路径同现才维持 ❌ 红；词面-only（diff 零渲染
                    # 产物）降 ⚠ 不计红——「宁漏不误」原意回归，真产出可渲染物的交付
                    # 其 diff 必含产物路径（glTF/RVM 输出/截图/网页），红门照常命中。
                    # #489（REWORK 协调）：交叉面增 GUI 代码面（.py 新增行 tkinter/
                    # pywebview，工单卡口径）——M-3 降门语义不变，路径面仍以
                    # RENDER_ARTIFACT_PATH_RE 唯一实现；红行附裁定通道指引。
                    art = RENDER_ARTIFACT_PATH_RE.search(patch_u0 or "")
                    gui8 = gui_code_lines(patch_u0 or "")
                    if out is not None:
                        out["render_surface"] = bool(art or gui8)
                    if art is None and not gui8:
                        rows.append(("⑧ 渲染物取证",
                                     f"⚠ 可渲染词面信号（{m_sig.group(0)}）但 diff 零渲染产物路径"
                                     "——判读留调度席不计红（#495 M-3 降门：散文词面≠可渲染交付；"
                                     "如交付实质含可渲染物请调度席补红或裁「声明的限制是否可接受」）"))
                    else:
                        surf = art.group(1) if art else f"{gui8[0]}（GUI 代码面）"
                        rows.append(("⑧ 渲染物取证",
                                     f"❌ 可渲染交付（信号：{m_sig.group(0)}；diff 产物：{surf}）"
                                     "全链无渲染取证——按 #351 硬规矩补渲染截图（headless/工具截图）"
                                     "入证据包，或由调度席裁「声明的限制是否可接受」"
                                     "（accept --adjudicate 8=理由）"))
                        red = True
                # ⑨ 知识锚点对照（#404；#620 起强制）：diff 新增行检出字段/格式访问信号而
                # 回执+T3 报告全无知识锚点声明 → ❌ 拒绝收口（提示期 09-03→09-12 零误报
                # 样本实证后转强制）。协调人令「后续程序都要跟知识库核对」——
                # 无锚点的访问方式=登记新黑盒（先学后试铁律扩展到全部程序单，
                # 工人卡第 11 条/T3 卡第 8 项同源）；放行面=补「知识锚点」节或
                # 「查无覆盖」声明，误伤兜底成本 ≤ 一轮返工。
                sig9 = added_code_lines(patch_u0)
                if out is not None:
                    out["kb_sig"] = len(sig9)
                if not sig9:
                    rows.append(("⑨ 知识锚点对照", "— 未检出字段/格式访问新增行（不适用）"))
                elif KB_ANCHOR_DECL_RE.search(vis_doc) or KB_NO_COVER_RE.search(vis_doc):
                    rows.append(("⑨ 知识锚点对照",
                                 f"✅ 字段/格式访问信号 {len(sig9)} 行，"
                                 "回执/证据包已见知识锚点声明"))
                else:
                    head9 = "❌" if KB_ANCHOR_ENFORCE else "⚠"
                    rows.append(("⑨ 知识锚点对照",
                                 f"{head9} 字段/格式访问信号 {len(sig9)} 行"
                                 f"（{'、'.join(sig9[:5])}{'…' if len(sig9) > 5 else ''}）"
                                 "而回执/证据包全无知识锚点声明（knowledge/ file:line、"
                                 "§条目或「查无覆盖」）——#404 先学后试：补「知识锚点」节"
                                 + ("，否则拒绝收口" if KB_ANCHOR_ENFORCE
                                    else "（先提示式，暂不计红）")))
                    if KB_ANCHOR_ENFORCE:
                        red = True
                # ⑩ 合流探针（#459）：分支 vs **当前** origin/main 本地试合并——#444
                # 撞车复盘：预检/T3 全程只审「分支自身 vs 基线」，无任何环节看「现在
                # 还合得进 main 吗」，终裁合并口才暴露冲突=整张合流返工单。可行=绿；
                # 冲突=❌ REBASE-DUE 红（先 rebase 再重交预检，调度席不据此打回内容
                # ——内容审归 T3）；探针自身故障 fail-closed 计红（同 ② ruff 口径）
                if not _rev_exists(anchor, "origin/main"):
                    rows.append(("⑩ 合流探针", "— origin/main 不存在（不适用）"))
                else:
                    try:
                        ok10, cf10 = merge_probe(anchor, branch)
                    except Exception as exc10:  # noqa: BLE001 — 探针故障 fail-closed
                        rows.append(("⑩ 合流探针",
                                     f"❌ 探针故障（{exc10!r:.120}）——fail-closed 计红"))
                        red = True
                    else:
                        if out is not None:
                            out["rebase_due"] = not ok10
                        if ok10:
                            rows.append(("⑩ 合流探针",
                                         f"✅ 可合并——本地试合并 origin/main × "
                                         f"origin/{branch} 无冲突"))
                        else:
                            red = True
                            tail10 = "、".join(cf10[:5]) + ("…" if len(cf10) > 5 else "")
                            rows.append(("⑩ 合流探针",
                                         f"❌ REBASE-DUE：分支与当前 main 冲突"
                                         f"（{len(cf10)} 文件）——返工/交付前先 rebase，"
                                         f"禁拖到终裁口（{tail10}）"))
            finally:
                shutil.rmtree(extract, ignore_errors=True)
    except Exception as exc:  # noqa: BLE001 — 预检自身故障折算红项，绝不打断 gate
        rows.append(("⚠ 预检异常", f"❌ {exc!r}"))
        red = True
    if out is not None and out.get("red") is None:
        out["red"] = red
    if out is not None:  # #489：红项标签清单——红行 verdict 一律 ❌ 开头（逐红点同款）
        out["red_items"] = [tag for tag, v in rows if v.startswith("❌")]
    return compose(num, branch, rows, details, red), red


def compose(num: int, branch: str, rows: list[tuple[str, str]],
            details: list[tuple[str, str]], red: bool) -> str:
    out = [TITLE, "",
           f"工单 #{num} · 分支 `{branch}` · {time.strftime('%Y-%m-%d %H:%M:%S')} · "
           "机械项自动化（#130 B 节）——**判断性复核不自动化，红项仅标记不自动打回，由调度席裁决**。",
           "", "| # | 机械项 | 结论 |", "|---|---|---|"]
    for tag, verdict in rows:
        out.append(f"| {tag} | {verdict} |")
    out += ["", "**结论：** " + ("❌ 有红项（仅标记，待调度席复核）" if red
                                else "✅ 机械项全绿（diff 语义/复算结果判读仍留调度席）"), ""]
    for name, body in details:
        out += [f"<details><summary>{name}</summary>", "", body, "", "</details>", ""]
    return "\n".join(out)


def self_test() -> tuple[bool, str]:
    """离线预检管线自检：临时 git 仓库造脏/净两分支 → 判定断言。返回（全过?, 报告）。"""
    fails: list[str] = []
    # #338：self-test 全程离线——在线 state 查询桩为不可知（=无豁免 fail-closed），
    # 未显式传 waiver_state 的 run_precheck 调用与旧无豁免行为逐字一致
    orig_state_fn = globals()["_issue_state_online"]
    globals()["_issue_state_online"] = lambda n: None
    with tempfile.TemporaryDirectory(prefix="mb-precheck-selftest-") as tmp:
        root = Path(tmp)
        origin, anchor = root / "origin", root / "anchor"
        subprocess.run(["git", "init", "-q", str(origin)], check=True)
        for args in (["config", "user.name", "t"], ["config", "user.email", "t@t"]):
            subprocess.run(["git", "-C", str(origin), *args], check=True)
        (origin / "base.txt").write_text("base\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(origin), "add", "."], check=True)
        subprocess.run(["git", "-C", str(origin), "commit", "-q", "-m", "base"], check=True)
        # 基线分支固定叫 main（run_precheck 以 origin/main 为基），不依赖 init.defaultBranch
        subprocess.run(["git", "-C", str(origin), "branch", "-M", "main"], check=True)
        # 脏分支：拼接式假密（源码不含可自命中字面量；#186 后值段须形似真凭据——
        # 旧夹具值含 fake 已属放行形态，换长随机串）+F401，2 commits（≤3 不警示）
        subprocess.run(["git", "-C", str(origin), "switch", "-q", "-c", "t999-selftest"], check=True)
        fake_line = "pass" + 'word = "9f86d081' + '884c7d659a2feaa0c55ad015"'
        (origin / "dirty.py").write_text(fake_line + "\nimport json\n", encoding="utf-8")
        (origin / "clean.py").write_text("print('ok')\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(origin), "add", "."], check=True)
        subprocess.run(["git", "-C", str(origin), "commit", "-q", "-m", "c1"], check=True)
        (origin / "doc.md").write_text('用法：token = os.environ["T"]（占位不报）\n', encoding="utf-8")
        subprocess.run(["git", "-C", str(origin), "add", "."], check=True)
        subprocess.run(["git", "-C", str(origin), "commit", "-q", "-m", "c2"], check=True)
        subprocess.run(["git", "clone", "-q", str(origin), str(anchor)], check=True)
        # 净分支对照（#195 A2：附带 experiments/ 自检锚点两脚本——一过一败）
        subprocess.run(["git", "-C", str(origin), "switch", "-q", "-c", "t999-clean", "main"],
                       check=True)
        (origin / "clean2.py").write_text("print('ok')\n", encoding="utf-8")
        exp = origin / "experiments"
        exp.mkdir()
        (exp / "selftest_pass.py").write_text("print('SELF-TEST: PASS 3 checks')\n",
                                              encoding="utf-8")
        (exp / "selftest_fail.py").write_text("print('boom')\nraise SystemExit(3)\n",
                                              encoding="utf-8")
        # #607 M-2 夹具三态：marker+rc2（唯一降级形态）/ 无 marker+rc2（照红对照）/
        # marker+rc0（正常 ✅——降级只认红因组合，marker 单独出现不降级）
        (exp / "selftest_gitlimited.py").write_text(
            "print('fail_reasons: CODE-COMMIT-UNAVAILABLE')\nraise SystemExit(2)\n",
            encoding="utf-8")
        (exp / "selftest_block2.py").write_text(
            "print('verdict: BLOCKED')\nraise SystemExit(2)\n", encoding="utf-8")
        (exp / "selftest_marker0.py").write_text(
            "print('note: CODE-COMMIT-UNAVAILABLE (prior run)')\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(origin), "add", "."], check=True)
        subprocess.run(["git", "-C", str(origin), "commit", "-q", "-m", "clean+selftest"], check=True)
        # #495 M-3：渲染产物夹具分支——⑧ 红路径锚用（词面信号×diff 产物同现才红）
        subprocess.run(["git", "-C", str(origin), "switch", "-q", "-c", "t999-render", "main"],
                       check=True)
        (origin / "render_out").mkdir()
        (origin / "render_out" / "model.gltf").write_text('{"asset": {}}\n', encoding="utf-8")
        subprocess.run(["git", "-C", str(origin), "add", "."], check=True)
        subprocess.run(["git", "-C", str(origin), "commit", "-q", "-m", "render artifact"],
                       check=True)
        # #489：GUI 代码面夹具分支——.py 新增行含 tkinter 字样（ruff-clean：无 import
        # 块免 I001，与 import tkinter 同为「.py 含 tkinter 字样」判据）
        subprocess.run(["git", "-C", str(origin), "switch", "-q", "-c", "t999-vis", "main"],
                       check=True)
        (origin / "hud_panel.py").write_text('PANEL_LIB = "tkinter"\nprint("panel")\n',
                                             encoding="utf-8")
        subprocess.run(["git", "-C", str(origin), "add", "."], check=True)
        subprocess.run(["git", "-C", str(origin), "commit", "-q", "-m", "vis"], check=True)
        subprocess.run(["git", "-C", str(anchor), "fetch", "-q", "origin"], check=True)

        # receipt_body 显式传参保持自检离线（None 才在线拉评论）；"" = 无锚点回执
        body, red = run_precheck(999, "t999-selftest", anchor=anchor, gates=False,
                                 receipt_body="")
        body2, red2 = run_precheck(999, "t999-clean", anchor=anchor, gates=False,
                                    receipt_body="")

        def mk_c(age_s: float) -> dict:
            return {"body": TITLE + "\n工单 #999 · 分支 `t999-x`",
                    "created_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00",
                                                time.localtime(now_t - age_s))}
        checks = [
            ("脏分支有红项", red is True),
            ("表头正确", TITLE in body),
            ("提交数行", "2 commits" in body),
            ("ruff 红文件", "dirty.py" in body),
            ("密扫命中 dirty.py:L1", "dirty.py:L1" in body),
            ("占位不误报（doc.md 未计入，仅 1 处命中）",
             "doc.md:L" not in body and "命中 1 处" in body),
            ("脏分支结论=有红项", "有红项" in body),
            ("净分支无红项", red2 is False),
            ("净分支全绿", "全绿" in body2),
        ]
        # ---- #607 M-1 自检锚：归档树 init+add 后补 commit——HEAD 读通、HEAD blob=
        #      真分支 blob 逐字节一致（autocrlf 关闭保 archive 原样字节）、幂等（重复
        #      _make_indexable 无变更不炸、HEAD 不漂移、worktree 净）----
        ext1 = Path(tempfile.mkdtemp(prefix="mb-precheck-m1-"))
        try:
            _extract_branch(anchor, "origin/t999-clean", ext1)
            _make_indexable(ext1)
            head_rc = subprocess.run(["git", "-C", str(ext1), "rev-parse", "HEAD"],
                                     capture_output=True, timeout=60)
            byte_eq = True
            for rel6 in ("base.txt", "clean2.py", "experiments/selftest_pass.py"):
                blob_real = subprocess.run(
                    ["git", "-C", str(anchor), "show", f"origin/t999-clean:{rel6}"],
                    capture_output=True, timeout=60).stdout
                blob_ext = subprocess.run(
                    ["git", "-C", str(ext1), "show", f"HEAD:{rel6}"],
                    capture_output=True, timeout=60).stdout
                byte_eq = byte_eq and blob_ext == blob_real and len(blob_real) > 0
            head1 = head_rc.stdout.decode().strip()
            _make_indexable(ext1)  # 幂等：二跑 commit 无变更（rc≠0 被吞）不阻断
            head2 = subprocess.run(["git", "-C", str(ext1), "rev-parse", "HEAD"],
                                   capture_output=True, text=True,
                                   timeout=60).stdout.strip()
            wt_clean = subprocess.run(["git", "-C", str(ext1), "status", "--porcelain"],
                                      capture_output=True, text=True,
                                      timeout=60).stdout.strip()
            checks += [
                ("607 M-1 锚：归档树补 commit 后 HEAD 读通（rev-parse rc=0）",
                 head_rc.returncode == 0 and head1 != ""),
                ("607 M-1 锚：HEAD blob=真分支 blob 逐字节一致（3 夹具文件）", byte_eq),
                ("607 M-1 锚：幂等——重复 _make_indexable HEAD 不漂移+worktree 净",
                 head1 == head2 != "" and wt_clean == ""),
            ]
        finally:
            shutil.rmtree(ext1, ignore_errors=True)
        # #153 D：预检评论幂等去重（纯函数断言，不触网）
        now_t = time.time()
        checks += [
            ("10 分钟内已贴预检 → 去重跳过", _recent_dupe([mk_c(60)], now_t) is True),
            ("超 10 分钟旧预检 → 放行", _recent_dupe([mk_c(3600)], now_t) is False),
            ("末尾非预检评论 → 放行", _recent_dupe(
                [{"body": "调度席审查 ACCEPT", "created_at": "2026-08-29T00:00:00+08:00"}],
                now_t) is False),
            ("空评论区 → 放行", _recent_dupe([], now_t) is False),
        ]
        # #364 M-2：同结论签名去重（剥时间戳比对，6h 窗；结论有变照常放行）
        def mk_cb(age_s: float, b: str) -> dict:
            return {"body": b,
                    "created_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00",
                                                time.localtime(now_t - age_s))}

        sig_old = TITLE + ("\n工单 #999 · 分支 `t999-x` · 2026-09-02 20:42:33 · "
                           "机械项自动化\n| ⑧ 渲染物取证 | ❌ 可渲染交付 |")
        sig_new = TITLE + ("\n工单 #999 · 分支 `t999-x` · 2026-09-02 21:07:28 · "
                           "机械项自动化\n| ⑧ 渲染物取证 | ❌ 可渲染交付 |")
        checks += [
            ("364 M-2 >10min <6h 剥时间戳全同 → 去重跳过",
             _recent_dupe([mk_cb(1500, sig_old)], now_t, body=sig_new) is True),
            ("364 M-2 结论有变 → 放行（REWORK/豁免生效形态）",
             _recent_dupe([mk_cb(1500, sig_old + "\n**结论：** ❌")], now_t,
                          body=sig_new) is False),
            ("364 M-2 超 6h 同签名 → 放行（窗界防永续静默）",
             _recent_dupe([mk_cb(7 * 3600, sig_old)], now_t, body=sig_new) is False),
            ("364 M-2 10min 内不问签名照去重（原口径零变化）",
             _recent_dupe([mk_cb(60, TITLE + "\n旧结论不同形态")], now_t,
                          body=sig_new) is True),
        ]
        # #379 M-2：_recent_precheck 返回命中评论本体 + _skip_pointer 回指段
        matched_body = sig_new + "\n**结论：** ✅ 机械项全绿（diff 语义/复算结果判读仍留调度席）"
        matched = _recent_precheck([mk_cb(1500, matched_body)], now_t, body=matched_body)
        checks += [
            ("379 M-2 命中返回评论本体（bool 封装同判 True）",
             isinstance(matched, dict) and "**结论：** ✅" in matched["body"]
             and _recent_dupe([mk_cb(1500, matched_body)], now_t, body=matched_body) is True),
            ("379 M-2 未命中返回 None（结论有变/超窗/空评论）",
             _recent_precheck([mk_cb(1500, sig_old + "\n**结论：** ❌")], now_t,
                              body=matched_body) is None
             and _recent_precheck([mk_cb(7 * 3600, matched_body)], now_t,
                                  body=matched_body) is None
             and _recent_precheck([], now_t) is None),
            ("379 M-2 skip_pointer 携时刻+结论行",
             (lambda p: "最近预检 @" in p and "**结论：** ✅" in p)(
                 _skip_pointer(_recent_precheck([mk_cb(1500, matched_body)], now_t,
                                                body=matched_body)))),
            ("379 M-2 skip_pointer 坏时间戳/None 退化为空段（不阻断）",
             _skip_pointer({"created_at": "not-a-time", "body": "**结论：** ❌"}) == ""
             and _skip_pointer(None) == ""),
        ]
        # #215 W-A：手工直跑落痕行（#211 13:42/18:24 幽灵预检两例——直跑零痕迹形态收口）
        checks += [
            ("直跑落痕行：红项+已贴", _direct_run_line(211, True, True)
             == "PRECHECK #211（手工直跑——有红项，评论已贴）"),
            ("直跑落痕行：全绿+去重", _direct_run_line(207, False, False)
             == "PRECHECK #207（手工直跑——机械项全绿，去重跳过）"),
        ]
        # #186：密扫值段判定四断言（拼接式构造——本仓源码不含可自命中的完整字面量；
        # 单行假 patch 直接喂 secret_scan）
        def _patch1(line: str) -> str:
            return "+++ b/x.py\n@@ -0,0 +1,1\n+" + line

        checks += [
            ("PLACEHOLDER 值放行", secret_scan(_patch1(
                "api_" + 'key = "FAKE_KEY' + '_PLACEHOLDER"')) == []),
            ("sandbox.invalid 值放行", secret_scan(_patch1(
                "to" + 'ken = "https://api.sandbox' + '.invalid/v1"')) == []),
            ("真形随机串仍报红", secret_scan(_patch1(
                "sec" + 'ret = "aZ3mK9' + 'pQ2wR7tY5uX1vB6"')) == ["x.py:L1"]),
            ("键名出现但值占位放行", secret_scan(_patch1(
                "pass" + 'word = "<REPLACE' + '-ME>"')) == []),
        ]
        # #195 A2：数值复算锚点——提取纯函数断言 + 真实重跑（临时树内一过一败脚本）
        checks += [
            ("⑤ 锚点提取：反引号+双 flag+去重", extract_selftest_anchors(
                "跑 `python experiments/a.py --self-test` 通过\n"
                "另 experiments\\b.py --selftest\n"
                "重复的 experiments/a.py --self-test 不再收录")
             == [("experiments/a.py", "--self-test"), ("experiments/b.py", "--selftest")]),
            ("⑤ 锚点提取：目录穿越拒绝", extract_selftest_anchors(
                "`python experiments/../evil.py --self-test`") == []),
            ("⑤ 锚点提取：无 flag 的 exit=0/PASS 行不算重跑对象",
             extract_selftest_anchors("experiments/a.py exit=0，PASS 3 项") == []),
            ("⑤ 锚点提取：上限 5", len(extract_selftest_anchors("\n".join(
                f"experiments/s{i}.py --self-test" for i in range(8)))) == MAX_SELFTEST_ANCHORS),
        ]
        body_p, red_p = run_precheck(999, "t999-clean", anchor=anchor, gates=False,
                                     receipt_body="自检：`python experiments/selftest_pass.py"
                                                  " --self-test` → exit=0，PASS 3 项")
        checks += [
            ("⑤ 锚点复算通过且不标红", "✅ 复算通过 1 锚点" in body_p and red_p is False),
            ("⑤ 复算输出进 details", "selftest_pass" in body_p and "复算输出" in body_p),
        ]
        body_m, red_m = run_precheck(999, "t999-clean", anchor=anchor, gates=False,
                                     receipt_body="自检：`python experiments/ghost.py"
                                                  " --selftest` exit=0")
        checks += [("⑤ 脚本不在树仅 ⚠ 不标红",
                    "⚠ 脚本不在树 1" in body_m and "experiments/ghost.py" in body_m
                    and red_m is False)]
        body_f, red_f = run_precheck(999, "t999-clean", anchor=anchor, gates=False,
                                     receipt_body="自检：`python experiments/selftest_fail.py"
                                                  " --self-test` exit=0")
        checks += [
            ("⑤ 复算失败标红（exit=3 可见）",
             "❌ 复算失败 1" in body_f and "exit=3" in body_f and red_f is True),
            ("⑤ 无锚点回执零噪音不适用",
             "不适用" in body2 and red2 is False),
        ]
        # ---- #607 M-2：⑤ 锚分类降级矩阵——仅 marker+rc=2 组合降 ⚠ 通道受限不计红；
        #      无 marker rc=2 照红（fail-closed 不放宽）；marker+rc=0 正常 ✅ ----
        body_m2, red_m2 = run_precheck(
            999, "t999-clean", anchor=anchor, gates=False,
            receipt_body="自检：`python experiments/selftest_gitlimited.py --selftest` 通过\n"
                         "自检：`python experiments/selftest_block2.py --selftest` 通过\n"
                         "自检：`python experiments/selftest_marker0.py --selftest` 通过")
        body_lim, red_lim = run_precheck(
            999, "t999-clean", anchor=anchor, gates=False,
            receipt_body="自检：`python experiments/selftest_gitlimited.py"
                         " --selftest` exit=2")
        checks += [
            ("607 M-2 锚：marker+rc=2 → ⚠ 通道受限（git 上下文依赖锚）单列不计红",
             "⚠ 通道受限（git 上下文依赖锚）1：experiments/selftest_gitlimited.py"
             "（exit=2）" in body_m2),
            ("607 M-2 锚：无 marker rc=2 照红（仅此一种红因降级，不放宽）",
             "❌ 复算失败 1：experiments/selftest_block2.py（exit=2）" in body_m2),
            ("607 M-2 锚：marker+rc=0 正常 ✅（marker 单独出现不降级）",
             "✅ 复算通过 1 锚点" in body_m2),
            ("607 M-2 锚：混合组（真红 block2 在场）整项标红不吞",
             red_m2 is True and "❌ 复算失败 1" in body_m2),
            ("607 M-2 锚：纯降级回执 → 整项不红（⚠ 不入 red/red_items）",
             red_lim is False and "⚠ 通道受限（git 上下文依赖锚）1" in body_lim
             and "复算失败" not in body_lim),
        ]
        # ---- #634 P1：④ 门4c 抽取态可选校验器缺装降级矩阵——判据纯函数
        #      （声明面解析/MNFE 全量分类）+ _run_gates 端到端（夹具解释器必有缺装
        #      模块，机器无关）；仅唯一红门=门4c 且红因⊆声明面才降 ⚠，其余照红 ----
        def _mk4c(root_p: Path, validators: list[str], test_body: str) -> Path:
            ext = root_p / "ext4c"
            (ext / "tools").mkdir(parents=True)
            (ext / "tests").mkdir()
            (ext / "pyproject.toml").write_text(
                '[project]\nname = "x"\n[project.optional-dependencies]\nvalidators = '
                + json.dumps(validators) + "\n", encoding="utf-8")
            (ext / "tools" / "check_gate.py").write_text(
                "import sys\nprint('[FAIL] 门4c/tests 框架: exit=1')\n"
                "print('[FAIL] 门4/功能')\nraise SystemExit(1)\n", encoding="utf-8")
            (ext / "tests" / "test_zz4c.py").write_text(
                "import unittest\n\n\nclass T(unittest.TestCase):\n"
                "    def test_a(self):\n" + test_body + "\n", encoding="utf-8")
            return ext

        with tempfile.TemporaryDirectory(prefix="mb-precheck-4c-") as tmp4c:
            root4 = Path(tmp4c)
            ext_ok = _mk4c(root4, ["ifcopenshell>=0.5", "OCP", "nosuchmod_selftest"],
                           "        import nosuchmod_selftest")
            ext_bad = _mk4c(root4 / "bad", ["ifcopenshell"],
                            "        import nosuchmod_other")
            ok_ok, note_ok, tail_ok = _run_gates(ext_ok)
            ok_bad, note_bad, tail_bad = _run_gates(ext_bad)
            mods_parsed = _declared_validator_mods(ext_ok)
            checks += [
                ("634 锚：声明面解析（版本饰词剥离+大小写归一）",
                 mods_parsed == {"ifcopenshell", "ocp", "nosuchmod_selftest"}),
                ("634 锚：坏/缺 pyproject → 空声明面（降级永不触发）",
                 _declared_validator_mods(root4 / "nope") == set()),
                ("634 锚：纯函数——ERROR 块终局=声明缺装 MNFE → 模块清单",
                 _gate4c_missing_optional(
                     "=" * 70 + "\nERROR: test_a (test_zz4c.T.test_a)\n---\n"
                     "Traceback\nModuleNotFoundError: No module named 'OCP.BRepGProp'\n"
                     + "=" * 70 + "\nRan 1 tests\nFAILED (errors=1)\n",
                     {"ifcopenshell", "ocp"}) == ["ocp"]),
                ("634 锚：纯函数——链式异常取最末为真终局",
                 _gate4c_missing_optional(
                     "=" * 70 + "\nERROR: t (t.T.t)\n---\nTraceback\n"
                     "ImportError: import chain\n"
                     "ModuleNotFoundError: No module named 'ifcopenshell'\n",
                     {"ifcopenshell"}) == ["ifcopenshell"]),
                ("634 锚：纯函数——FAIL 断言块终局非 MNFE → 照红",
                 _gate4c_missing_optional(
                     "=" * 70 + "\nFAIL: test_a (t.T.test_a)\n---\n"
                     "AssertionError: 1 != 2\n", {"ocp"}) == []),
                ("634 锚：纯函数——红因混入未声明模块 → 照红",
                 _gate4c_missing_optional(
                     "=" * 70 + "\nERROR: a (t.T.a)\n---\n"
                     "ModuleNotFoundError: No module named 'ifcopenshell'\n" + "=" * 70
                     + "\nERROR: b (t.T.b)\n---\n"
                     "ModuleNotFoundError: No module named 'nosuchmod_x'\n"
                     + "=" * 70 + "\nFAILED (errors=2)\n",
                     {"ifcopenshell"}) == []),
                ("634 锚：纯函数——零 ERROR 块 → 不降级",
                 _gate4c_missing_optional("Ran 3 tests\nOK\n", {"ocp"}) == []),
                ("634 锚：端到端——唯一红门 4c+声明缺装 → ⚠ 通道受限不计红",
                 ok_ok is True and "⚠ 门4c 通道受限" in note_ok
                 and "nosuchmodselftest" in note_ok.replace("_", "")
                 and "❌" not in note_ok and len(tail_ok) > 0),
                ("634 锚：端到端——未声明缺装 → ❌ 照红（fail-closed 不放宽）",
                 ok_bad is False and "❌ FAIL" in note_bad and tail_bad == ""),
            ]

        # #195 E1/E2：链级分类矩阵 + 证据包 SHA 绑定（裁决时复算不符自动退回）
        meta: dict = {}
        body_e, red_e = run_precheck(999, "t999-clean", anchor=anchor, gates=False,
                                     receipt_body="", t3_report="", tier="T1", out=meta)
        sha = meta.get("diff_sha", "")
        checks += [
            ("⑦ 链级：T1 干净分支 → 免且入表", meta.get("chain") == "免" and "免" in body_e),
            ("⑥ 无证据包 → 不适用", "无 T3 证据包" in body_e),
            ("out 元数据：red/diff_sha/t3_bound 齐全",
             meta.get("red") is False and len(sha) >= 16 and meta.get("t3_bound") == "none"),
        ]
        body_ok, red_ok = run_precheck(999, "t999-clean", anchor=anchor, gates=False,
                                       receipt_body="", tier="T1",
                                       t3_report=f"### T3 预审报告\n\n关键证据：\n"
                                                 f"diff-sha256: {sha}\n\n**建议：ACCEPT**")
        body_bad, red_bad = run_precheck(999, "t999-clean", anchor=anchor, gates=False,
                                         receipt_body="", tier="T1",
                                         t3_report="### T3 预审报告\n\n"
                                                   "diff-sha256: " + "0" * 64)
        checks += [
            ("⑥ 证据包 SHA 一致 → ✅ 不标红",
             "✅ 与当前补丁一致" in body_ok and red_ok is False
             and meta["t3_bound"] != "mismatch"),
            ("⑥ 证据包 SHA 不符 → ❌ 自动退回标红（E2 TOCTOU）",
             "❌ diff SHA 不符" in body_bad and "自动退回" in body_bad and red_bad is True),
        ]
        # ---- M-1（#621）：⑥ REWORK 重交付待重绑降门矩阵——gate 口径回执晚于报告
        #      ⚠ 不计红；真 TOCTOU（回执不晚于报告）/accept 口径/时间戳缺失照红 ----
        body_rb, red_rb = run_precheck(
            999, "t999-clean", anchor=anchor, gates=False, receipt_body="", tier="T1",
            t3_report="### T3 预审报告\n\ndiff-sha256: " + "0" * 64,
            comments=[
                {"created_at": "2026-09-12T09:00:00+08:00",
                 "body": "### T3 预审报告\n\ndiff-sha256: " + "0" * 64},
                {"created_at": "2026-09-12T09:30:00+08:00",
                 "body": "## 工单 #999 REWORK 回执\n\n窄勘误收口完成"},
            ])
        body_toc, red_toc = run_precheck(
            999, "t999-clean", anchor=anchor, gates=False, receipt_body="", tier="T1",
            t3_report="### T3 预审报告\n\ndiff-sha256: " + "0" * 64,
            comments=[
                {"created_at": "2026-09-12T09:00:00+08:00",
                 "body": "## 工单 #999 交付回执\n\n首交付"},
                {"created_at": "2026-09-12T09:30:00+08:00",
                 "body": "### T3 预审报告\n\ndiff-sha256: " + "0" * 64},
            ])
        body_acc, red_acc = run_precheck(
            999, "t999-clean", anchor=anchor, gates=False, receipt_body="", tier="T1",
            enforce_t3=True,
            t3_report="### T3 预审报告\n\ndiff-sha256: " + "0" * 64,
            comments=[
                {"created_at": "2026-09-12T09:30:00+08:00",
                 "body": "## 工单 #999 REWORK 回执\n\n窄勘误收口完成"},
                {"created_at": "2026-09-12T09:00:00+08:00",
                 "body": "### T3 预审报告\n\ndiff-sha256: " + "0" * 64},
            ])
        body_nts, red_nts = run_precheck(
            999, "t999-clean", anchor=anchor, gates=False, receipt_body="", tier="T1",
            t3_report="### T3 预审报告\n\ndiff-sha256: " + "0" * 64,
            comments=[
                {"created_at": "not-a-timestamp",
                 "body": "## 工单 #999 REWORK 回执\n\n坏时间戳"},
                {"created_at": "2026-09-12T09:00:00+08:00",
                 "body": "### T3 预审报告\n\ndiff-sha256: " + "0" * 64},
            ])
        checks += [
            ("⑥ M-1：重交付回执晚于报告 → gate ⚠ 待重绑不计红",
             "⚠ REWORK 重交付待复审重绑" in body_rb and red_rb is False
             and "自动退回" not in body_rb),
            ("⑥ M-1：回执不晚于报告（真 TOCTOU）→ gate 照红自动退回",
             "❌ diff SHA 不符" in body_toc and "自动退回" in body_toc
             and red_toc is True),
            ("⑥ M-1：accept 收口口径（enforce_t3）不降门照红",
             "❌ diff SHA 不符" in body_acc and red_acc is True),
            ("⑥ M-1：时间戳坏值 → 保守回落 ❌ 照红（E2 口径零放宽）",
             "❌ diff SHA 不符" in body_nts and red_nts is True),
            ("⑥ M-1 纯函数：降门判定真/假/缺时间戳三态",
             _rework_rebind_pending([
                 {"created_at": "2026-09-12T09:00:00+08:00", "body": "### T3 预审报告"},
                 {"created_at": "2026-09-12T09:30:00+08:00",
                  "body": "## 工单 #1 REWORK 回执"}])
             and not _rework_rebind_pending([
                 {"created_at": "2026-09-12T09:00:00+08:00",
                  "body": "## 工单 #1 交付回执"},
                 {"created_at": "2026-09-12T09:30:00+08:00", "body": "### T3 预审报告"}])
             and not _rework_rebind_pending([
                 {"body": "## 工单 #1 REWORK 回执"},
                 {"created_at": "2026-09-12T09:30:00+08:00",
                  "body": "### T3 预审报告"}])),
            ("① M-2：并列 merge-base 净增量（夹具单 commit → 净增量 1，⚠ 口径零变更）",
             "（净增量 1，merge-base 口径）" in body_e and " commits · " not in body_e),
            ("E1 分类：守卫路径自动升级不问标签（红队 A4）",
             classify_review_chain("T1", 10, [".agents/skills/x/spawn.py"], False)[0] == "全链"),
            ("E1 分类：src/ 生产码升级",
             classify_review_chain("T0", 10, ["src/foo.py"], False)[0] == "全链"),
            ("E1 分类：知识卷升级",
             classify_review_chain("T1", 20, ["knowledge/ssot/GLOSSARY.md"], False)[0] == "全链"),
            ("E1 分类：T2 小单 → 中链",
             classify_review_chain("T2", 40, ["docs/a.md", "misc.py"], False) == ("中链", [])),
            ("E1 分类：纯文档大 diff → 免（直过+抽检）",
             classify_review_chain("T2", 800, ["docs/big.md"], False)[0] == "免"),
            ("E1 分类：T3 兜底全链",
             classify_review_chain("T3", 5, ["README.md"], False)[0] == "全链"),
            ("E1 分类：非文档 diff>300 升级",
             classify_review_chain("T1", 301, ["a.py"], False)[0] == "全链"),
            ("E1 分类：数值断言锚点升级",
             classify_review_chain("T1", 10, ["a.py"], True)[0] == "全链"),
        ]
        # ---- #338 豁免通路：夹具分支 t999-wv=#323 真实误报形态（注释里解析术语 token
        #      命中 SECRET_RE Token 头形态；运行时拼接——本源码不含可自命中字面量）----
        subprocess.run(["git", "-C", str(origin), "switch", "-q", "-c", "t999-wv", "main"],
                       check=True)
        tok_ln = "# 行首格 to" + "ken PLAN_DRIFT_ROW_RE 全匹配（解析术语非凭据）"
        (origin / "wv_hit.py").write_text(tok_ln + "\n" + tok_ln + "\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(origin), "add", "."], check=True)
        subprocess.run(["git", "-C", str(origin), "commit", "-q", "-m", "wv"], check=True)
        subprocess.run(["git", "-C", str(anchor), "fetch", "-q", "origin"], check=True)
        wv_dir = Path(tempfile.mkdtemp(prefix="mb-precheck-wv-"))
        wv_path = wv_dir / "fp-waivers.json"

        def _write_wv(data) -> None:
            wv_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

        def _wv_ok() -> dict:
            return {"999": {"③": {"lines": ["wv_hit.py:L1", "wv_hit.py:L2"],
                                  "reason": "解析术语 token 非凭据",
                                  "by": "dispatcher", "ts": "2026-09-02T10:00:00"}}}
        meta_w: dict = {}
        body_w0, red_w0 = run_precheck(999, "t999-wv", anchor=anchor, gates=False,
                                       receipt_body="", out=meta_w)
        checks += [
            ("338 基线：无豁免时 #323 形态 token 照红（wv_hit.py:L1）+out.waived 空",
             red_w0 is True and "wv_hit.py:L1" in body_w0 and meta_w.get("waived") == []),
        ]
        _write_wv(_wv_ok())
        meta_w = {}
        body_w1, red_w1 = run_precheck(999, "t999-wv", anchor=anchor, gates=False,
                                       receipt_body="", out=meta_w, waiver_path=wv_path,
                                       waiver_state="open")
        checks += [
            ("338 锚点①豁免命中→✅放行不计红+out.waived 回传（accept 自曝数据源）",
             red_w1 is False
             and "✅ 命中 2 处已豁免（解析术语 token 非凭据）" in body_w1
             and meta_w.get("waived") == [{"item": "③",
                                           "lines": ["wv_hit.py:L1", "wv_hit.py:L2"],
                                           "reason": "解析术语 token 非凭据"}]),
        ]
        wv_path.write_text("{broken json", encoding="utf-8")
        body_w2, red_w2 = run_precheck(999, "t999-wv", anchor=anchor, gates=False,
                                       receipt_body="", waiver_path=wv_path,
                                       waiver_state="open")
        checks += [
            ("338 锚点②豁免文件损坏→fail-closed 视为无豁免照红（全部命中重现）",
             red_w2 is True and "❌ 命中 2 处" in body_w2),
        ]
        _write_wv({"999": {"③": {"lines": ["wv_hit.py:L1"], "ts": "2026-09-02T10:00:00",
                                 "by": "dispatcher"}}})
        body_w3, red_w3 = run_precheck(999, "t999-wv", anchor=anchor, gates=False,
                                       receipt_body="", waiver_path=wv_path,
                                       waiver_state="open")
        checks += [
            ("338 锚点③缺 reason 条目→无效照红（防滥用保证②；无效=整条无豁免）",
             red_w3 is True and "❌ 命中 2 处" in body_w3),
        ]
        _write_wv(_wv_ok())
        body_w4, red_w4 = run_precheck(999, "t999-wv", anchor=anchor, gates=False,
                                       receipt_body="", waiver_path=wv_path,
                                       waiver_state="closed")
        checks += [
            ("338 锚点④closed issue 条目→读时过滤照红（旧豁免不得跨轮复用）",
             red_w4 is True and "❌ 命中 2 处" in body_w4),
        ]
        body_w5, red_w5 = run_precheck(999, "t999-wv", anchor=anchor, gates=False,
                                       receipt_body="", waiver_path=wv_path)
        checks += [
            ("338 锚点⑤在线 state 查询失败/不可知→无豁免照红（离线桩 None 同口径）",
             red_w5 is True and "❌ 命中 2 处" in body_w5),
            ("338 load_waivers 纯函数：非法行形态/非 dict 条目逐条丢弃+合法透传+closed 过滤",
             load_waivers(999, path=wv_path, state="open") == {"③": _wv_ok()["999"]["③"]}
             and load_waivers(999, path=wv_path, state="closed") == {}
             and load_waivers(888, path=wv_path, state="open") == {}
             and load_waivers(999, path=wv_dir / "absent.json", state="open") == {}),
        ]
        _write_wv({"999": {"③": {"lines": ["wv_hit.py:L1"],
                                 "reason": "解析术语 token 非凭据",
                                 "by": "dispatcher", "ts": "2026-09-02T10:00:00"}}})
        body_w7, red_w7 = run_precheck(999, "t999-wv", anchor=anchor, gates=False,
                                       receipt_body="", waiver_path=wv_path,
                                       waiver_state="open")
        checks += [
            ("338 收窄：部分豁免照红——未豁免行仍报+已豁免行注记（防一条豁免吞多项）",
             red_w7 is True and "❌ 命中 1 处：wv_hit.py:L2" in body_w7
             and "另 1 处已豁免：wv_hit.py:L1" in body_w7),
        ]
        shutil.rmtree(wv_dir, ignore_errors=True)
        # #195 T3 发现②④：双口径（真 merge 场景）+ F2 两口径 + 带空格路径
        checks += [
            ("④ 锚点提取：路径含空格不再截断（T3 发现④）",
             extract_selftest_anchors("`python experiments/my script.py --self-test`")
             == [("experiments/my script.py", "--self-test")]),
        ]
        subprocess.run(["git", "-C", str(origin), "switch", "-q", "main"], check=True)
        subprocess.run(["git", "-C", str(origin), "merge", "-q", "--no-ff", "-m", "m1",
                        "t999-clean"], check=True)
        subprocess.run(["git", "-C", str(anchor), "fetch", "-q", "origin"], check=True)
        mb = subprocess.run(["git", "-C", str(origin), "rev-parse", "main^"],
                            capture_output=True, text=True).stdout.strip()
        tip = subprocess.run(["git", "-C", str(anchor), "rev-parse", "origin/t999-clean"],
                             capture_output=True, text=True).stdout.strip()
        rng_m, note_m = _resolve_rng(anchor, "t999-clean", 999, pr_lookup=lambda b, n: mb)
        checks.append(("② 双口径：已合分支改绑已合区间 merge_base..分支头（T3 发现②）",
                       rng_m == f"{mb}..{tip}" and note_m.startswith("已合区间口径")))
        meta_m: dict = {}
        body_m, red_m = run_precheck(999, "t999-clean", anchor=anchor, gates=False,
                                     receipt_body="", t3_report="", tier="T3", out=meta_m,
                                     enforce_t3=True, pr_lookup=lambda b, n: mb)
        checks += [
            ("② 已合口径指纹=区间补丁非空（空补丁退化根治）",
             meta_m.get("diff_rng") == f"{mb}..{tip}" and meta_m.get("diff_lines", 0) > 0
             and "已合区间口径" in body_m),
            ("F2 收口口径：全链无 T3 报告 → ❻红=拒绝收口（enforce_t3）",
             "❌ 全链单无 T3 证据包" in body_m and red_m is True
             and meta_m.get("t3_bound") == "missing"),
        ]
        meta_g: dict = {}
        body_g, red_g = run_precheck(999, "t999-clean", anchor=anchor, gates=False,
                                     receipt_body="", t3_report="", tier="T3", out=meta_g,
                                     pr_lookup=lambda b, n: mb)
        checks.append(("F2 巡检口径：全链无报告仅 ⚠ 不标红（gate 预审未派属正常）",
                       "⚠ 全链单尚无 T3 证据包" in body_g and red_g is False))
        # #351 M-C：⑧ 渲染物取证——信号/取证/不适用三态（离线：receipt_body/t3_report 注入）
        # #495 M-3：红路径改用 t999-render 夹具（diff 含渲染产物路径）；词面-only
        # （t999-clean，零产物路径）降 ⚠ 不计红
        body_v1, red_v1 = run_precheck(999, "t999-render", anchor=anchor, gates=False,
                                       receipt_body="## 工单 #999 交付回执\n交付 IFC4 写出器"
                                                   "与 .rvm 解析对账（未见渲染取证）",
                                       t3_report="", tier="T2", pr_lookup=lambda b, n: mb)
        checks.append(("⑧ 渲染物取证：词面信号×diff 渲染产物同现全链无取证 → 红项标记",
                       "❌ 可渲染交付（信号：" in body_v1 and "diff 产物：" in body_v1
                       and "model.gltf" in body_v1 and red_v1 is True))
        body_v5, red_v5 = run_precheck(999, "t999-clean", anchor=anchor, gates=False,
                                       receipt_body="## 工单 #999 交付回执\n交付 IFC4 写出器"
                                                   "与 .rvm 解析对账（未见渲染取证）",
                                       t3_report="", tier="T2", pr_lookup=lambda b, n: mb)
        checks.append(("495 M-3 ⑧ 降门：词面-only（diff 零渲染产物路径）→ ⚠ 不计红",
                       "⚠ 可渲染词面信号" in body_v5 and "IFC" in body_v5
                       and "不计红" in body_v5 and red_v5 is False))
        body_v2, red_v2 = run_precheck(999, "t999-clean", anchor=anchor, gates=False,
                                       receipt_body="## 工单 #999 交付回执\n交付 glTF 投影，"
                                                   "渲染截图 docs/shot.png，视觉复核已预约",
                                       t3_report="", tier="T2", pr_lookup=lambda b, n: mb)
        checks.append(("⑧ 渲染物取证：已含渲染取证字样 → ✅ 不计红",
                       "✅ 已见渲染取证字样" in body_v2 and red_v2 is False))
        body_v3, red_v3 = run_precheck(999, "t999-clean", anchor=anchor, gates=False,
                                       receipt_body="## 工单 #999 交付回执\n修 patrol 计数 bug",
                                       t3_report="", tier="T2", pr_lookup=lambda b, n: mb)
        checks.append(("⑧ 渲染物取证：无可渲染交付信号 → 不适用（宁漏不误）",
                       "— 未检出可渲染交付信号" in body_v3))
        # #364 M-3：⑧ 整项豁免哨兵（lines=["*"]）——⚪ 裁定留痕不计红 + 校验纯函数
        wv8_dir = Path(tempfile.mkdtemp(prefix="mb-precheck-wv8-"))
        wv8_path = wv8_dir / "fp-waivers.json"

        def _wv8(data: dict) -> None:
            wv8_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

        _wv8({"999": {"⑧": {"lines": ["*"], "reason": "交付物为机制修复非可渲染物",
                             "by": "dispatcher", "ts": "2026-09-02 21:08"}}})
        body_v4, red_v4 = run_precheck(999, "t999-clean", anchor=anchor, gates=False,
                                       receipt_body="## 工单 #999 交付回执\n交付 IFC4 写出器"
                                                   "与 .rvm 解析对账（未见渲染取证）",
                                       t3_report="", tier="T2", pr_lookup=lambda b, n: mb,
                                       waiver_path=wv8_path, waiver_state="open")
        checks.append(("⑧ 渲染物取证：整项豁免（[\"*\"] 哨兵）→ ⚪ 裁定留痕不计红",
                       "⚪ 调度席豁免（dispatcher 2026-09-02 21:08：交付物为机制修复"
                       "非可渲染物）" in body_v4 and red_v4 is False))
        _wv8({"999": {"⑧": {"lines": ["*", "x.py:L1"], "reason": "r", "by": "d",
                             "ts": "t"},
                      "③": {"lines": ["(non-renderable deliverable)"],
                            "reason": "第十八窗 #359⑧ 形态复刻——非法行形态",
                            "by": "d", "ts": "t"}}})
        checks.append(("364 M-3 校验纯函数：[\"*\"] 透传；混合/非法行形态仍逐条丢弃（宁红勿绿）",
                       load_waivers(999, path=wv8_path, state="open") == {}
                       and load_waivers(998, path=wv8_path, state="open") == {}))
        _wv8({"999": {"⑧": {"lines": ["*"], "reason": "交付物为机制修复非可渲染物",
                             "by": "dispatcher", "ts": "2026-09-02 21:08"}}})
        checks.append(("364 M-3 校验纯函数：哨兵条目过校验透传（load_waivers 供 ⑧ 消费）",
                       load_waivers(999, path=wv8_path, state="open")
                       == {"⑧": {"lines": ["*"], "reason": "交付物为机制修复非可渲染物",
                                 "by": "dispatcher", "ts": "2026-09-02 21:08"}}))
        shutil.rmtree(wv8_dir, ignore_errors=True)
        # ---- #489（REWORK 与 M-3 协调）：GUI 代码面交叉/⑧ 豁免入 waived/⑥ 报告族/
        #      out.red_items——M-3 降门语义为基（词面-only→⚠ 其 v5 锚已覆盖），不另设
        #      路径面（RENDER_ARTIFACT_PATH_RE 唯一实现）----
        checks += [
            ("489 GUI 代码面纯函数：.py 新增行 tkinter 命中+行号跟踪",
             gui_code_lines("+++ b/ui.py\n@@ -0,0 +1,2 @@\n+x = 1\n+PANEL = \"tk"
                            "inter\"\n") == ["ui.py:L2"]),
            ("489 GUI 代码面纯函数：非 tkinter 行不命中+非 .py 文件不参与（宁漏不误）",
             gui_code_lines("+++ b/logic.py\n@@ -0,0 +1,1 @@\n+x = 1\n") == []
             and gui_code_lines("+++ b/page.html\n@@ -0,0 +1,1 @@\n+<p>tk"
                                "inter</p>\n") == []),
        ]
        meta_g8: dict = {}
        body_g8, red_g8 = run_precheck(999, "t999-vis", anchor=anchor, gates=False,
                                       receipt_body="## 工单 #999 交付回执\n交付 IFC4 写出器"
                                                   "与 .rvm 解析对账（未见渲染取证）",
                                       t3_report="", tier="T2", pr_lookup=lambda b, n: mb,
                                       out=meta_g8)
        checks.append(("489 GUI 代码面（.py tkinter 行）×词面信号+无取证 → 红项"
                       "（M-3 交叉面增补，红行附裁定通道指引）",
                       "❌ 可渲染交付（信号：" in body_g8 and "GUI 代码面" in body_g8
                       and "--adjudicate" in body_g8 and red_g8 is True
                       and meta_g8.get("render_surface") is True))
        wv9_dir = Path(tempfile.mkdtemp(prefix="mb-precheck-wv9-"))
        wv9_path = wv9_dir / "fp-waivers.json"
        wv9_path.write_text(json.dumps(
            {"999": {"⑧": {"lines": ["*"], "reason": "交付物为机制修复非可渲染物",
                           "by": "dispatcher", "ts": "2026-09-02 21:08"}}},
            ensure_ascii=False), encoding="utf-8")
        meta_v8: dict = {}
        body_v8, red_v8 = run_precheck(999, "t999-clean", anchor=anchor, gates=False,
                                       receipt_body="## 工单 #999 交付回执\n交付 IFC4 写出器"
                                                   "与 .rvm 解析对账（未见渲染取证）",
                                       t3_report="", tier="T2", pr_lookup=lambda b, n: mb,
                                       waiver_path=wv9_path, waiver_state="open",
                                       out=meta_v8)
        checks.append(("489 ⑧ 整项豁免 → ⚪ 留痕不计红+豁免入 out.waived（accept 自曝同源）",
                       "⚪ 调度席豁免" in body_v8 and red_v8 is False
                       and meta_v8.get("waived") == [{"item": "⑧", "lines": ["*"],
                                                      "reason": "交付物为机制修复非可渲染物"}]))
        shutil.rmtree(wv9_dir, ignore_errors=True)
        meta_r: dict = {}
        run_precheck(999, "t999-selftest", anchor=anchor, gates=False,
                     receipt_body="", out=meta_r)
        fam = collect_t3_reports([
            {"body": "### T3 预审报告\n\n关键证据：\ndiff-sha256: " + "b" * 64 + "\n"},
            {"body": "### T3 预审报告（勘误：§2 表笔误）\n结论不变，无 sha。"},
            {"body": "调度席普通评论（非报告头，不入报告族）"}])
        checks += [
            ("489 out.red_items：红分支回传红项标签（②③ 在列）",
             meta_r.get("red") is True
             and any(t.startswith("②") for t in meta_r.get("red_items") or [])
             and any(t.startswith("③") for t in meta_r.get("red_items") or [])),
            ("489 out.red_items：绿分支回传空清单",
             meta.get("red") is False and meta.get("red_items") == []),
            ("⑥ 勘误族纯函数：报告头族全扫（正文+勘误入文本）+非报告体不混入",
             DIFF_SHA_RE.search(fam).group(1) == "b" * 64 and "勘误" in fam
             and "调度席普通评论" not in fam),
        ]
        # 端到端（_fetch_comments 桩离线）：sha 在 11:30 正文、11:31 勘误后置——#480 形态
        orig_fetch = globals()["_fetch_comments"]
        globals()["_fetch_comments"] = lambda n: [
            {"body": "### T3 预审报告\n\ndiff-sha256: " + sha + "\n（11:30 正文）"},
            {"body": "### T3 预审报告（勘误：§2 表格笔误更正）\n其余结论不变。"},
        ]
        body_fam, red_fam = run_precheck(999, "t999-clean", anchor=anchor, gates=False,
                                         receipt_body="", t3_report=None, tier="T1",
                                         pr_lookup=lambda b, n: mb)
        globals()["_fetch_comments"] = lambda n: [
            {"body": "### T3 预审报告（勘误：§2 表格笔误更正）\n其余结论不变，无 sha。"}]
        body_fam2, red_fam2 = run_precheck(999, "t999-clean", anchor=anchor, gates=False,
                                           receipt_body="", t3_report=None, tier="T1",
                                           pr_lookup=lambda b, n: mb)
        globals()["_fetch_comments"] = orig_fetch
        body_ms, red_ms = run_precheck(999, "t999-clean", anchor=anchor, gates=False,
                                       receipt_body="", tier="T1",
                                       pr_lookup=lambda b, n: mb,
                                       t3_report="### T3 预审报告\n旧补丁 diff-sha256: "
                                                 + "0" * 64 + "\n勘误复测 diff-sha256: "
                                                 + sha + "\n**建议：ACCEPT**")
        checks += [
            ("⑥ 勘误族端到端：sha 在正文、勘误后置 → 任一含 sha 即过 ✅（#480 形态根治）",
             "✅ 与当前补丁一致" in body_fam and red_fam is False),
            ("⑥ 仅勘误体（全族无 sha）→ ⚠ E2 前格式照旧提示（不误绿）",
             "⚠ 证据包未携带 diff-sha256（E2 前格式）" in body_fam2 and red_fam2 is False),
            ("⑥ 报告族多 sha：任一匹配即过（勘误携带新 sha 形态）",
             "✅ 与当前补丁一致" in body_ms and red_ms is False),
        ]
        # #404：⑨ 知识锚点对照——信号检出/声明放行/查无覆盖放行/无信号不适用四态
        # （离线：receipt_body/t3_report 注入；t999-kb 未合=三点口径，零触网。
        #   夹具串拼接构造——避免本仓源码行自命中 ⑨ 信号面，同 #186 哲学）。
        #   先关 autocrlf 并规整 worktree：系统级 autocrlf=true 时 write_text 落盘
        #   CRLF 而 blob 归一 LF，后续 CRLF 夹具翻 false 后会误判「本地改动」阻断
        #   switch（实测翻车形态）；LF bytes 落盘与后续 CRLF 夹具互不干扰。
        subprocess.run(["git", "-C", str(origin), "config", "core.autocrlf", "false"],
                       check=True)
        subprocess.run(["git", "-C", str(origin), "checkout", "--", "."], check=True)
        subprocess.run(["git", "-C", str(origin), "switch", "-q", "-c", "t999-kb", "main"],
                       check=True)
        (origin / "fmt.py").write_bytes(b"MAGIC = 0x" + b"5A4D4000\n")
        subprocess.run(["git", "-C", str(origin), "add", "."], check=True)
        subprocess.run(["git", "-C", str(origin), "commit", "-q", "-m", "kb"], check=True)
        subprocess.run(["git", "-C", str(anchor), "fetch", "-q", "origin"], check=True)
        checks += [
            ("⑨ 提取纯函数：代码文件命中+行号跟踪", added_code_lines(
                "+++ b/fmt.py\n@@ -0,0 +1,2 @@\n+import struct\n+VAL = struct."
                + "unpack('<I', b'ABCD')[0]\n") == ["fmt.py:L2"]),
            ("⑨ 提取纯函数：文档扩展名不参与（宁漏不误）", added_code_lines(
                "+++ b/report.md\n@@ -0,0 +1,1 @@\n+魔数 0x" + "5A4D4000 证毕\n") == []),
        ]
        body_k0, red_k0 = run_precheck(999, "t999-kb", anchor=anchor, gates=False,
                                       receipt_body="", t3_report="", tier="T2")
        body_k1, red_k1 = run_precheck(999, "t999-kb", anchor=anchor, gates=False,
                                       receipt_body="## 工单 #999 交付回执\n## 知识锚点\n"
                                                   "- knowledge/sp3d/ssot.md:L10 字段出处\n",
                                       t3_report="", tier="T2")
        body_k2, red_k2 = run_precheck(999, "t999-kb", anchor=anchor, gates=False,
                                       receipt_body="## 工单 #999 交付回执\n知识锚点："
                                                   "已检索 3 处无覆盖，登记新黑盒待逆向前置\n",
                                       t3_report="", tier="T2")
        checks += [
            ("⑨ 无声明 → ❌ 拒绝收口（#620 转强制，KB_ANCHOR_ENFORCE=True）",
             "❌ 字段/格式访问信号 1 行（fmt.py:L1）" in body_k0
             and "拒绝收口" in body_k0 and red_k0 is True),
            ("⑨ 回执带知识锚点声明 → ✅ 不计红",
             "✅ 字段/格式访问信号 1 行" in body_k1 and red_k1 is False),
            ("⑨ 查无覆盖声明同样放行（登记新黑盒口径）",
             "✅ 字段/格式访问信号 1 行" in body_k2 and red_k2 is False),
            ("⑨ 无信号 → 不适用（宁漏不误；body_e=clean 分支无字段访问行）",
             "— 未检出字段/格式访问新增行" in body_e),
        ]
        # #459：⑩ 合流探针——可合并绿（净分支 body2 的 ⑩ 行）/冲突红（临时夹具
        #   t999-cfl：分支侧改 base.txt，main 侧同文件异内容再前进——#444 会车形态）。
        #   冲突分支对 main 改 base.txt 后，后续 #307 CRLF 夹具从新 main 开出不受扰。
        checks.append(("⑩ merge_probe 纯函数：净分支可合并（绿）",
                       merge_probe(anchor, "t999-clean") == (True, [])))
        subprocess.run(["git", "-C", str(origin), "switch", "-q", "main"], check=True)
        subprocess.run(["git", "-C", str(origin), "switch", "-q", "-c", "t999-cfl"],
                       check=True)
        (origin / "base.txt").write_text("cfl-side\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(origin), "add", "."], check=True)
        subprocess.run(["git", "-C", str(origin), "commit", "-q", "-m", "cfl"],
                       check=True)
        subprocess.run(["git", "-C", str(origin), "switch", "-q", "main"], check=True)
        (origin / "base.txt").write_text("main-side\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(origin), "add", "."], check=True)
        subprocess.run(["git", "-C", str(origin), "commit", "-q", "-m", "main-adv"],
                       check=True)
        subprocess.run(["git", "-C", str(anchor), "fetch", "-q", "origin"], check=True)
        ok_c, cf_c = merge_probe(anchor, "t999-cfl")
        meta_c: dict = {}
        body_c, red_c = run_precheck(999, "t999-cfl", anchor=anchor, gates=False,
                                     receipt_body="", t3_report="", tier="T2",
                                     out=meta_c)
        checks += [
            ("⑩ merge_probe 纯函数：冲突分支（红）冲突清单=base.txt",
             (ok_c, cf_c) == (False, ["base.txt"])),
            ("⑩ 冲突分支 → ❌ REBASE-DUE 红项（1 文件+清单+禁拖到终裁口）",
             red_c is True
             and "❌ REBASE-DUE：分支与当前 main 冲突（1 文件）——返工/交付前先 rebase，"
                 "禁拖到终裁口（base.txt）" in body_c),
            ("⑩ out 元数据 rebase_due 回传（accept 预检消费位）",
             meta_c.get("rebase_due") is True),
            ("⑩ 可合并分支 → ✅ 绿（净分支 body2 的 ⑩ 行）",
             "⑩ 合流探针 | ✅ 可合并" in body2),
        ]
        # #307：CRLF 补丁指纹口径——raw 为准。_git 的 text=True（universal newlines）
        # 曾把分支内 CRLF 文件补丁压成 LF，precheck 指纹≠spawn._diff_fingerprint/
        # T3 证据包 raw 口径（#280 收口误红 c291f≠cf964f）。夹具局部关 autocrlf 保
        # CRLF 进 blob；两断言互为反证：口径相等（修复生效）+旧 text 口径确分裂
        # （夹具非退化——若平台某日归一 CRLF 则断言即红提醒夹具失效）。
        subprocess.run(["git", "-C", str(origin), "config", "core.autocrlf", "false"],
                       check=True)
        subprocess.run(["git", "-C", str(origin), "switch", "-q", "-c", "t999-crlf",
                        "main"], check=True)
        (origin / "audit_crlf.txt").write_bytes(b"line-one\r\nline-two\r\n")
        subprocess.run(["git", "-C", str(origin), "add", "."], check=True)
        subprocess.run(["git", "-C", str(origin), "commit", "-q", "-m", "crlf"], check=True)
        subprocess.run(["git", "-C", str(anchor), "fetch", "-q", "origin"], check=True)
        import hashlib
        rng_c = "origin/main...origin/t999-crlf"
        raw_patch = subprocess.run(["git", "-C", str(anchor), "diff", rng_c],
                                   capture_output=True, check=True).stdout
        sha_c = _diff_stats(anchor, rng_c)[2]
        text_sha_c = hashlib.sha256(subprocess.run(
            ["git", "-C", str(anchor), "diff", rng_c], capture_output=True, text=True,
            encoding="utf-8", errors="replace", check=True).stdout.encode(
                "utf-8", errors="replace")).hexdigest()
        checks += [
            ("⑥ 指纹 raw 口径：CRLF 桩两口径相等（precheck 指纹=raw 直算，raw 为准）",
             b"\r\n" in raw_patch and sha_c == hashlib.sha256(raw_patch).hexdigest()),
            ("⑥ 指纹夹具非退化：CRLF 桩旧 text 口径确与 raw 分裂（bug 形态曾在）",
             text_sha_c != sha_c),
        ]
        for name, ok in checks:
            if not ok:
                fails.append(name)
    globals()["_issue_state_online"] = orig_state_fn  # #338：恢复在线 state 查询
    report = "===== 脏分支预检评论样例 =====\n" + body + "\n===== 预检断言 =====\n" + "\n".join(
        f"  [{'PASS' if ok else 'FAIL'}] {name}" for name, ok in checks)
    return not fails, report


def _direct_run_line(num: int, red: bool, posted: bool) -> str:
    """#215 W-A：手工直跑落痕行（与 gate PRECHECK 行同款措辞，cmd=precheck 区分来源）。

    窗口实证（2026-08-31 13:42:19 / 18:24:52 #211）：调度席手工直跑本脚本只贴评论，
    history/runs/标签三处零痕迹——元复盘对账时这两轮预检成「幽灵动作」，回执后
    「无自动流转」与「人工接管先行」不可分辨。
    """
    return (f"PRECHECK #{num}（手工直跑——{'有红项' if red else '机械项全绿'}，"
            + ("评论已贴）" if posted else "去重跳过）"))


def main() -> int:
    if "--self-test" in sys.argv:
        ok, report = self_test()
        print(report)
        print("SELF-TEST:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    num = int(sys.argv[1])
    branch = json.loads(RUNS.read_text(encoding="utf-8"))[str(num)]["branch"]
    body, red = run_precheck(num, branch)
    posted = post_comment(num, body)
    try:  # #215 W-A：直跑也落 history——落痕失败不阻断预检本体
        import patrol  # noqa: PLC0415 — 延迟导入防环（patrol 反向延迟导入本模块）

        patrol._log_history("precheck", _direct_run_line(num, red, posted),
                            event=posted)
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] history 落痕失败（不阻断预检）: {exc!r}")
    print(body)
    return 1 if red else 0


if __name__ == "__main__":
    raise SystemExit(main())
