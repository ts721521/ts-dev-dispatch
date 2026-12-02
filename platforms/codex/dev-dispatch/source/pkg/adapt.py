# -*- coding: utf-8 -*-
"""adapt.py — mb-dispatch 通用部署包的站点适配器：把快照里的环境耦合常量
机械改写为目标环境取值，使调度技能可部署到与源环境毫无关系的新机器。

用法（在包根目录，任意 Python ≥3.10，纯标准库）：
  python adapt.py --site site.json          # 执行适配（首次改写自动留 *.orig 备份）
  python adapt.py --scan [--site site.json] # 复查残留旧环境 token（全清 exit 0）
  python adapt.py --restore                 # 用 *.orig 恢复全部被改文件
  python adapt.py --self-test               # 离线自检（不触网不改文件，锚点矩阵）

改写范围：mb-dispatch/（SKILL.md、scripts/*.py、ops/*、模板）与 machine-ops/*。

改写基准（v3，审查席 A/D P0 修复）：**每次 apply 一律从 *.orig 原始快照重放**——
同 site 重跑零漂移（块注释不累积）、换 site 重跑自动收敛到新配置（不再产出
"旧地址+新名册"混合态）；包内文件是生成物，手改会在下次 apply 被覆盖。

规则三类：
  ① 字面量替换（str.replace，非正则）：URL/主机（含 userinfo 形态）、Gitea 用户名
     （含 credential fill 内联串与 auth 拼接）、仓库名、本机路径（反斜杠/正斜杠/
     bash根 三形态）、技能名与 schtasks 任务前缀、项目显示名。
     注意：.py 源码里 fill 输入的 "\n" 是字面反斜杠+n 两字符，SCHEME 规则按此锚定。
  ② 块改写（锚定正则，含行尾注释吞噬，未命中显式告警）：GLM_POOLS / LANE_FLASH
     （供应商池名册）、PROD_LABELS / PRODUCT_POOLS（产品域标签）；元素经 json.dumps
     安全化为合法 Python 字面量（防注入）；模型名可选改写（仅 spawn.py，长串先行）。
  ③ 无条件中性化（不依赖 site）：源机内网 NAS IP、四个源机池 UUID、内部订阅号——
     任何部署形态下都不应随包进入目标仓库。

注入防护（审查席 C P1）：apply 前置 _site_guard 字符白名单（与 bootstrap.validate
同口径）——含引号/换行/分号/括号的值直接拒绝，杜绝"语法合法的注入代码"写进 .py。

自检口径：--self-test 31 项锚点矩阵（含工人提示词通用化/互斥体掺名/舞台派生）；fail 任一项 exit 1。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent

# ---- 源环境常量（快照里的旧值；适配即把它们全部映射到 site.json 新值） ----
OLD_BASE = "http://192.168.3.2:8418"
OLD_HOST = "192.168.3.2:8418"
OLD_USER = "tianshuai"
OLD_REPO = "s3d-e3d-modelbridge"
OLD_REPO_LOCAL = r"C:\Github\s3d-e3d-modelbridge"
OLD_WORKERS = r"C:\Github\mb-workers"
OLD_ZCODE_CJS = r"C:\Users\admin\AppData\Local\Programs\ZCode\resources\glm\zcode.cjs"
OLD_V2_CONFIG = r"C:\Users\admin\.zcode\v2\config.json"
OLD_CORPUS_REPO = "s3d-knowledge-corpus"
OLD_CORPUS_CLONE = r"C:\Github\s3d-knowledge-corpus"
OLD_STAGE = r"C:\MBStage\corpus-auto-merge"

# ---- 无条件中性化（源机标识，外发部署不外带） ----
# 基础项（NAS 内网地址/内部订阅号）任何部署都中性化；池 UUID 项默认中性化，
# 但 site.local_pools=True 时豁免——本机自用场景池键可能本就是这些 UUID
# （v2 config 的 Team1 键=裸 UUID），它们是机器自己的池名而非外泄标识。
_SCRUB_BASE = [
    ("SCRUB-NAS", "192.168.3.4", "internal-nas"),
    ("SCRUB-SUB", "251775", "legacy-sub"),
]
_SCRUB_UUIDS = [
    ("SCRUB-UUID1", "346fcdfd-6023-4211-91fe-a2e5a6a5cdcb", "archived-pool-team1"),
    ("SCRUB-UUID2", "10bc6b0d-1df8-4a34-8bf5-2a4e60194c39", "archived-pool-oc"),
    ("SCRUB-UUID3", "d236f9de-2bfa-4edc-b6c4-0eae58eaf86e", "archived-pool-team1-old"),
    ("SCRUB-UUID4", "b7f53037-9b82-4171-affb-b1a3f685cc3d", "archived-pool-team2"),
    ("SCRUB-UUID1s", "346fcdfd", "team1-pool"),
    ("SCRUB-UUID2s", "10bc6b0d", "oc-pool"),
    ("SCRUB-UUID3s", "d236f9de", "team1-old-pool"),
    ("SCRUB-UUID4s", "b7f53037", "team2-pool"),
]
ALWAYS_SCRUB = _SCRUB_BASE + _SCRUB_UUIDS   # 兼容旧引用（scan 无 site 模式仍全查）

TARGET_EXTS = {".py", ".md", ".cmd", ".vbs", ".ps1"}

# 字符白名单（与 bootstrap.validate_site 同口径；adapt 独立运行时的自卫底线）
_IDENT = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"
_MODEL = r"^[A-Za-z0-9._:@/+-]+$"
_BAD_LABEL_CHARS = set('"\'`\n\r;()<>')
_BAD_PATH_CHARS = set('"\'`\n\r;()<>')


def _site_guard(site: dict) -> None:
    """注入防护：白名单/黑名单不过直接拒绝（值会经 str.replace 进 .py 源码）。"""
    bad: list[str] = []
    for k in ("repo_name", "corpus_repo", "gitea_user"):
        v = str(site.get(k) or "")
        if v and not re.match(_IDENT, v):
            bad.append(f"{k}={v!r}（仅限字母/数字/./_/连字符，字母开头）")
    for k in ("pools", "pools_flash", "product_labels"):
        for i, v in enumerate(site.get(k) or []):
            v = str(v)
            if not re.match(_MODEL if k == "pools" or k == "pools_flash" else _IDENT, v):
                bad.append(f"{k}[{i}]={v!r} 含非法字符")
    for k in ("model_flash", "model_strong"):
        v = str(site.get(k) or "")
        if v and not re.match(_MODEL, v):
            bad.append(f"{k}={v!r} 含非法字符")
    v = str(site.get("project_label") or "")
    if v and any(c in _BAD_LABEL_CHARS for c in v):
        bad.append(f"project_label={v!r} 含引号/分号/括号/换行等非法字符")
    for k in ("repo_local_path", "workers_root", "corpus_clone", "stage_dir"):
        v = str(site.get(k) or "")
        if v and any(c in _BAD_PATH_CHARS for c in v):
            bad.append(f"{k}={v!r} 含引号/分号/括号/换行等非法字符")
        if v and v.rstrip("\\/") != v:
            bad.append(f"{k}={v!r} 带尾分隔符（锚全路径规则会哑火致拼接，审查 Q-2）——请去掉尾部 \\ 或 /")
        if v and k in ("repo_local_path", "workers_root", "corpus_clone", "stage_dir") and " " in v:
            bad.append(f"{k}={v!r} 含空格（会写进不带回引号的 cmd/vbs，巡检节拍器必断）")
    if bad:
        raise SystemExit("[adapt] site.json 值未过注入白名单，拒绝执行：\n  - " + "\n  - ".join(bad))


def path_forms_three(p: str) -> list[str]:
    """Windows 路径 → (原样反斜杠, 正斜杠, /c/ bash根) 去重形态列表。"""
    fwd = p.replace("\\", "/")
    bash = "/" + fwd[0].lower() + fwd[2:]
    seen: list[str] = []
    for v in (p, fwd, bash):
        if v and v not in seen:
            seen.append(v)
    return seen


def _pair3(old_win: str, new_win: str, tag: str) -> list[tuple[str, str, str]]:
    """old/new 各三形态对齐 → [(规则名, 旧串, 新串)]。目标为 POSIX 绝对路径时三源形态统一映射为 POSIX 形态。"""
    olds = path_forms_three(old_win)
    if new_win.startswith("/"):
        norm = new_win.rstrip("/") or "/"
        return [(tag, o, norm) for o in olds]
    news = path_forms_three(new_win)
    if len(olds) != len(news):
        raise SystemExit(f"[adapt] 路径形态数不一致（目标路径须为盘符+反斜杠或 POSIX 绝对形态，如 D:\\work\\x 或 /Users/u/x）: "
                         f"{old_win!r} vs {new_win!r}")
    return [(tag, o, n) for o, n in zip(olds, news)]


def build_rules(site: dict) -> list[tuple[str, str, str]]:
    """→ [(规则名, 旧串, 新串)]，按执行顺序。全部 str.replace 字面量替换。"""
    base = str(site.get("gitea_base") or OLD_BASE).rstrip("/")
    host = str(site.get("gitea_host") or base.split("://", 1)[-1])
    scheme = base.split("://", 1)[0] or "http"
    user = str(site.get("gitea_user") or OLD_USER)
    repo = str(site.get("repo_name") or OLD_REPO)
    repo_local = str(site.get("repo_local_path") or rf"C:\Github\{repo}")
    workers = str(site.get("workers_root") or OLD_WORKERS)

    rules: list[tuple[str, str, str]] = []
    # 执行后端（Cowork 支持）：claude 后端把技能根从 .agents 连坐改到 .claude（发现路径差异）
    agent_cli = str(site.get("agent_cli") or "codex").strip().lower()
    if agent_cli != "codex":
        raise SystemExit("Codex 包仅支持 agent_cli=codex")
    # 通用化改写（与源项目解耦）：技能目录名 / schtasks 任务前缀 / HUD 互斥体 / 项目显示名
    # 任务名用**完整 skill_name**（首段作前缀时 alpha-dispatch 与 alpha-ops 会撞名互覆）
    skill = str(site.get("skill_name") or "").strip()
    if skill and skill != "mb-dispatch":
        rules.append(("SKILL-NAME", "mb-dispatch", skill))
        rules.append(("TASK-PREFIX", "mb-patrol", f"{skill}-patrol"))
    label = str(site.get("project_label") or "").strip() or repo
    # HUD 互斥体掺 skill_name：label 留空退化 repo_name 时跨 Gitea 同名仓仍互不撞
    mutex_new = f"{skill or 'mb-dispatch'}-{label}HUD-singleton"
    if mutex_new != "ModelBridgeHUD-singleton":
        rules.append(("HUD-MUTEX", "ModelBridgeHUD-singleton", mutex_new))
    if label != "ModelBridge":
        rules.append(("PROJECT-LABEL", "ModelBridge", label))
    if scheme != "http":
        # userinfo 形态 http://user@host（spawn.py REPO_URL 字面串与 api.py f-string 两处）
        rules.append(("URL-USER", f"http://{OLD_USER}@", f"{scheme}://{user}@"))
        # credential fill 内联输入里的协议字样（源码中 \n 为字面反斜杠+n）
        rules.append(("SCHEME", "protocol=http\\nhost=", f"protocol={scheme}\\nhost="))
    if base != OLD_BASE:
        rules.append(("URL", OLD_BASE, base))
    if host != OLD_HOST:
        rules.append(("HOST", OLD_HOST, host))
    if user != OLD_USER:
        rules.append(("USER", OLD_USER, user))
    # 路径规则先于仓库名（路径串包含旧仓库名）
    if repo_local.startswith("/"):
        r_clean = repo_local.rstrip("/") or "/"
        rules.append(("PATH-REPO-ESC", "C:\\\\Github\\\\" + OLD_REPO, r_clean))
    rules += _pair3(OLD_REPO_LOCAL, repo_local, "PATH-REPO")
    if workers.startswith("/"):
        w_clean = workers.rstrip("/") or "/"
        rules.append(("PATH-WORKERS-DISP", OLD_WORKERS + "\\_dispatch\\", w_clean + "/_dispatch/"))
        rules.append(("PATH-WORKERS-DISP-ROOT", OLD_WORKERS + "\\_dispatch", w_clean + "/_dispatch"))
        rules.append(("PATH-WORKERS-MARK", "c:\\\\github\\\\mb-workers", w_clean.lower()))
    rules += _pair3(OLD_WORKERS, workers, "PATH-WORKERS")
    zc = str(site.get("zcode_cjs") or OLD_ZCODE_CJS)
    if zc != OLD_ZCODE_CJS:
        rules += _pair3(OLD_ZCODE_CJS, zc, "PATH-ZCODECJS")
    vc = str(site.get("zcode_v2_config") or OLD_V2_CONFIG)
    if vc != OLD_V2_CONFIG:
        rules += _pair3(OLD_V2_CONFIG, vc, "PATH-V2CONFIG")
    if repo != OLD_REPO:
        rules.append(("REPO", OLD_REPO, repo))
    # corpus：路径先于裸名（裸名串出现在路径里）；repo 只填裸名（_site_guard 已拦 owner/name 形态）
    if site.get("corpus_clone"):
        rules += _pair3(OLD_CORPUS_CLONE, str(site["corpus_clone"]), "PATH-CORPUS")
    if site.get("corpus_repo"):
        rules.append(("CORPUS-REPO", OLD_CORPUS_REPO, str(site["corpus_repo"])))
    # corpus 临时舞台：配了 corpus 而 stage_dir 留空 → 派生到本站工人根下（源缺省
    # C:\MBStage\... 是机器级全局路径，同机多项目并发会互删——E 席 P1）
    if (site.get("corpus_repo") or site.get("corpus_clone")) and not site.get("stage_dir"):
        stage_default = (
            f"{workers.rstrip('/')}/_dispatch/corpus-stage"
            if workers.startswith("/")
            else str(Path(workers) / "_dispatch" / "corpus-stage")
        )
        rules += _pair3(OLD_STAGE, stage_default, "PATH-STAGE")
    elif site.get("stage_dir"):
        rules += _pair3(OLD_STAGE, str(site["stage_dir"]), "PATH-STAGE")
    # 用户级 staged 部署（mb-dispatch-any）：技能脚本不在仓库里而在工人根 skill\ 目录，
    # 内层 SKILL.md/模板/巡检 cmd 的 venv 解释器与仓库内技能路径连坐改写为「裸 python +
    # 工人根路径」。必须排在 PATH 规则之后（绝对路径先换成新仓库路径才匹配得上）；
    # **正斜杠与反斜杠两形态都要**——md/py 里是正斜杠、machine-ops 巡检 cmd 里是反斜杠
    # （审查 L/M：只写正斜杠形态时适配后 cmd 指向不存在的 repo\.venv，节拍器整链死）。
    # 路径规则按技能**根**改写（覆盖 scripts 段与 meta_review_template 等全部子路径）。
    if site.get("staged_skill"):
        if agent_cli not in ("codex", "zcode"):
            raise SystemExit("[adapt] staged_skill 部署只支持 agent_cli=zcode（claude 后端技能落"
                             "仓库 .claude\\skills，与「技能在工人根」假设互斥）——审查 Q-1")
        _skill = str(site.get("skill_name") or "").strip()
        if _skill and _skill != "mb-dispatch":
            raise SystemExit("[adapt] staged_skill 部署的 skill_name 必须是 mb-dispatch（staging "
                             f"落位/路径规则按该名硬约定），当前 {_skill!r}——审查 N P2-3："
                             "SKILL-NAME 先行改写会让 STAGED 规则静默哑火")
        rules.append(("STAGED-VENV-P", "<仓库根>/.venv/Scripts/python.exe ", "python "))
        rules.append(("STAGED-VENV-A",
                      f"{repo_local.replace(chr(92), '/')}/.venv/Scripts/python.exe", "python"))
        rules.append(("STAGED-VENV-AW", repo_local + "\\.venv\\Scripts\\python.exe", "python"))
        if workers.startswith("/"):
            sk_root_fwd = f"{workers.rstrip('/')}/skill/mb-dispatch"
            sk_root_win = sk_root_fwd
        else:
            sk_root_fwd = str(Path(workers) / "skill" / "mb-dispatch").replace("\\", "/")
            sk_root_win = str(Path(workers) / "skill" / "mb-dispatch")
        # 绝对形态（正/反斜杠）一律**锚全路径**：裸后缀匹配会把工人根粘在仓库前缀后面
        # （反斜杠形态真机实锤；正斜杠形态审查 N/O 实验复现——虽当前包内不存在，按
        # 规则完备性而非侥幸完备闭合）。裸相对正斜杠（md/py 引用）殿后。
        rules.append(("STAGED-PATH-FWD",
                      f"{repo_local.replace(chr(92), '/')}/.agents/skills/mb-dispatch", sk_root_fwd))
        rules.append(("STAGED-PATH-W", repo_local + "\\.agents\\skills\\mb-dispatch", sk_root_win))
        rules.append(("STAGED-PATH", ".agents/skills/mb-dispatch", sk_root_fwd))
    # 无条件中性化（local_pools=True 的本机自用站点豁免池 UUID 项——那是机器自己的池键名）
    rules += list(_SCRUB_BASE)
    if not site.get("local_pools"):
        rules += list(_SCRUB_UUIDS)
    # 站点保持源值（如用户名同叫 admin）的项不算待改——否则 scan 会误报残留
    return [r for r in rules if r[1] != r[2]]


# ---- 块改写（锚定正则：只认定义行起手的字面量块；行尾注释一并吞噬防累积） ----
def _lit(s: str) -> str:
    """json.dumps 产合法 Python 字符串字面量（转义引号/反斜杠，防注入）。"""
    return json.dumps(str(s), ensure_ascii=False)


def _fmt_list(name: str, items: list[str], eol: str = "\n") -> str:
    body = ("," + eol).join(f"    {_lit(it)}" for it in items)
    return f"{name} = [{eol}{body},{eol}]   # ← adapt.py 按 site.json 重写（本站点名册）"


def _fmt_tuple(name: str, items: list[str]) -> str:
    inner = ", ".join(_lit(it) for it in items)
    inner = f"({inner},)" if items else "()"
    return f"{name} = {inner}  # ← adapt.py 按 site.json 重写（本站点产品域标签）"


def block_rewrites(site: dict, eol: str = "\n") -> list[tuple[str, "re.Pattern[str]", str]]:
    """→ [(块名, 编译正则, 替换文本)]。正则 DOTALL 非贪婪到首个闭括号+吞噬行尾。"""
    out: list[tuple[str, re.Pattern[str], str]] = []
    pools = [str(p) for p in site.get("pools") or []]
    if pools:
        flash = [str(p) for p in site.get("pools_flash") or pools]
        # 主名册=两泳道并集：泳道可独立配置（如 Flash=opencodego/强模型=GLM 三池），
        # 并集写回 GLM_POOLS 保住上游不变量 LANE_* ⊆ GLM_POOLS（分离配置实测断言炸）
        master = pools + [f for f in flash if f not in pools]
        out.append(("GLM_POOLS", re.compile(r"GLM_POOLS = \[.*?\][^\n]*", re.S),
                    _fmt_list("GLM_POOLS", master, eol)))
        out.append(("LANE_FLASH", re.compile(r"LANE_FLASH = \[.*?\][^\n]*", re.S),
                    _fmt_list("LANE_FLASH", flash, eol)))
    if "product_labels" in site:
        prods = [str(p) for p in site["product_labels"] or []]
        out.append(("PROD_LABELS", re.compile(r"PROD_LABELS = \(.*?\)[^\n]*", re.S),
                    _fmt_tuple("PROD_LABELS", prods)))
        out.append(("PRODUCT_POOLS", re.compile(r"PRODUCT_POOLS = \(.*?\)[^\n]*", re.S),
                    _fmt_tuple("PRODUCT_POOLS", prods)))
    return out


def model_rules(site: dict) -> list[tuple[str, str, str]]:
    """可选模型名改写（仅 spawn.py）：先长串后短串，防前缀误吞。"""
    out: list[tuple[str, str, str]] = []
    if site.get("model_flash"):
        out.append(("MODEL-FLASH", "GLM-5.3-Flash", str(site["model_flash"])))
    if site.get("flash_fallback_model"):
        out.append(("MODEL-FALLBACK", 'FLASH_FALLBACK_MODEL = ""',
                    f'FLASH_FALLBACK_MODEL = "{site["flash_fallback_model"]}"'))
    if site.get("model_strong"):
        out.append(("MODEL-STRONG", "GLM-5.3", str(site["model_strong"])))
    return out


# ---- 目标文件枚举 ----
def iter_targets(root: Path):
    for sub in ("mb-dispatch", "machine-ops"):
        d = root / sub
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*")):
            if p.is_file() and p.suffix.lower() in TARGET_EXTS:
                yield p


BLOCK_FILE_GATE = {  # 块改写只落在定义所在文件，防同名误伤
    "GLM_POOLS": {"quota_state.py"},
    "LANE_FLASH": {"quota_state.py"},
    "PROD_LABELS": {"huddata.py"},
    "PRODUCT_POOLS": {"patrol.py"},
}

# ---- 工人提示词通用化（spawn.py 卡面条目 5-8 的源项目叙事 → 通用等义条目） ----
# 保留承重规则（先学后试/连续 2 错停试/知识回写/自检三件套/不盲重试），剥离源项目
# 专属操作叙事（NAS/AVEVA 手册站/GUI 看门狗/指定三件套命令）。
PROMPT_SCRUB = [
    ("PROMPT-5", re.compile(r'5\. \*\*排障资料序.*?环境问题重试无意义——立即上报。\\n"', re.S),
     '5. **排障资料序（搞不懂就查，不要硬猜）**：①本仓 README / docs / knowledge（若有）→ '
     '②所用依赖/框架/工具的官方文档（可直接 WebFetch/WebSearch 检索）→ '
     '③仍无覆盖才允许实验，并在回执登记「已检索 N 处无覆盖」。'
     '**铁律：环境搭建与实机操作先学后试**——动手前先从资料定位依据写进操作计划。'
     '**连续 2 次同类型报错即停止重试**——改为读完整错误日志→分析根因→换方法或标 S-阻塞汇报，'
     '严禁盲目重试。\\n"'),
    ("PROMPT-6", re.compile(r'6\. \*\*逆向/研究类守则.*?缺一即返工。\\n"', re.S),
     '6. **研究类守则**：动手前必读本仓 knowledge/（研报/SSoT/catalogs，若有），避免重复造轮或踩已知坑；'
     '产出新事实按本仓卷宗规程回写（新增条目带证据出处）。本仓无 knowledge/ 卷时如实声明「查无覆盖」即可。\\n"'),
    ("PROMPT-7", re.compile(r'7\. \*\*领域知识速查.*?这是你的义务而非可选项。\\n"', re.S),
     '7. **领域知识速查**：操作任何领域专用软件/协议前，必读本仓 knowledge/ 下的速查卷（*quickref*.md，若存在）；'
     '发现新领域常识必须追加到速查卷（只加不删，引出处）——积累经验，不要每次都学。\\n"'),
    ("PROMPT-8", re.compile(r'8\. \*\*交付自检门.*?责任前移到工人自查）。\\n"', re.S),
     '8. **交付自检门**：交付回执必须附自检三件套**真实输出**——按本仓工具链执行'
     '（工单卡/README 声明的 linter/门禁脚本/索引校验；仓库未配置的项如实标「脚本不在树」）；'
     '缺任一=回执不合格直接返工。\\n"'),
]


# ---- corpus 站点裁剪（未配置 corpus 时把 fail-closed 早退改为干净跳过） ----
CORPUS_SKIP_OLD = (
    '    if not CORPUS_CLONE.exists():\n'
    '        log(f"本地 corpus 克隆缺失 {CORPUS_CLONE}——fail-closed")\n'
    '        _state_finish(st, ok=False)\n'
    '        return 2\n'
)
CORPUS_SKIP_NEW = (
    '    if not CORPUS_CLONE.exists():  # [adapt.py 站点裁剪] 本站点未配置 corpus——干净跳过\n'
    '        log(f"[CORPUS] 未配置 corpus（克隆缺失 {CORPUS_CLONE}）——跳过")\n'
    '        _state_finish(st, ok=True)\n'
    '        return 0\n'
)


def corpus_disable(site: dict) -> bool:
    """site 未配置任何 corpus 字段 → True（裁剪）；配了任意一个 → False（保留原 fail-closed）。"""
    return not any(site.get(k) for k in ("corpus_repo", "corpus_clone", "stage_dir"))


def _cross_guard(rules: list[tuple[str, str, str]]) -> list[str]:
    """规则交叉污染检查（A 席 P3）：某规则新值含任一旧串 → 提示产物会被后续规则二次改写。"""
    olds = [old for _, old, _ in rules]
    warns = []
    for name, _, new in rules:
        hits = [o for o in olds if o and o in new]
        if hits:
            warns.append(f"规则 {name} 的新值包含其它规则的旧串 {hits[:2]}——将按执行顺序连坐改写，请确认符合预期")
    return warns


# ---- 三动作 ----
def blocks_needed(site: dict) -> bool:
    return bool(site.get("pools")) or "product_labels" in site


def cmd_apply(root: Path, site: dict) -> int:
    _site_guard(site)
    rules = build_rules(site)
    models = model_rules(site)
    corpus_cut = corpus_disable(site)
    warns = _cross_guard(rules)
    if (root / "mb-dispatch").is_dir() is False:
        print("[adapt][warn] 包内 mb-dispatch/ 目录缺失——本次适配只覆盖 machine-ops/")
    if not rules and not blocks_needed(site) and not models and not corpus_cut:
        print("[adapt] site.json 与源环境无差异——无需适配。")
        return 0
    total = touched = 0
    for f in iter_targets(root):
        orig = f.with_suffix(f.suffix + ".orig")
        base_raw = orig.read_bytes() if orig.exists() else f.read_bytes()  # 一律从原始快照重放
        text = base_raw.decode("utf-8")
        eol = "\r\n" if "\r\n" in text else "\n"
        counts: dict[str, int] = {}
        for name, old, new in rules:
            n = text.count(old)
            if n:
                text = text.replace(old, new)
                counts[name] = counts.get(name, 0) + n
        if f.name == "spawn.py":
            for name, old, new in models:
                n = text.count(old)
                if n:
                    text = text.replace(old, new)
                    counts[name] = counts.get(name, 0) + n
        for name, pat, repl in block_rewrites(site, eol):
            if f.name not in BLOCK_FILE_GATE.get(name, set()):
                continue
            if pat.search(text):
                text = pat.sub(lambda _m, _r=repl: _r, text, count=1)
                counts[name] = counts.get(name, 0) + 1
            else:
                warns.append(f"块改写锚未命中：{name}（{f.name}）——site 对应配置不会生效，"
                             "上游脚本定义形态可能已变")
        if f.name == "spawn.py" and "AVEVA" in text:
            for name, pat, repl in PROMPT_SCRUB:
                if pat.search(text):
                    text = pat.sub(lambda _m, _r=repl: _r, text, count=1)
                    counts[name] = counts.get(name, 0) + 1
                else:
                    warns.append(f"提示词通用化锚未命中：{name}——工人卡将保留源项目叙事条目，"
                                 "上游提示词形态可能已变")
        if f.name == "corpus_auto_merge.py" and corpus_cut:
            variants = ((CORPUS_SKIP_OLD, CORPUS_SKIP_NEW),
                        (CORPUS_SKIP_OLD.replace("\n", "\r\n"),
                         CORPUS_SKIP_NEW.replace("\n", "\r\n")))
            for old, new in variants:
                if old in text:
                    text = text.replace(old, new, 1)
                    counts["CORPUS-SKIP"] = counts.get("CORPUS-SKIP", 0) + 1
                    break
            else:
                warns.append("corpus 站点裁剪锚未命中（corpus_auto_merge.py 早退块形态已变）"
                             "——未配置 corpus 时 housekeep 每轮会出 [WARN] corpus rc=2 噪音，不阻断")
        new_raw = text.encode("utf-8")
        if new_raw == f.read_bytes():
            continue  # 与当前盘上内容一致（幂等重放），零写入
        if not orig.exists():
            orig.write_bytes(base_raw)
        f.write_bytes(new_raw)
        touched += 1
        total += sum(counts.values())
        detail = " ".join(f"{k}×{v}" for k, v in sorted(counts.items()))
        print(f"  {f.relative_to(root)}  {detail}")
    for w in warns:
        print(f"  [warn] {w}")
    print(f"[adapt] 完成：{touched} 个文件改写、{total} 处命中（一律自 *.orig 原始快照重放；换 site 重跑自动收敛）。")
    print("[adapt] 下一步：python adapt.py --scan 复查残留。")
    return 0


def cmd_scan(root: Path, site: dict | None) -> int:
    # 中性化 token 集：local_pools 站点（本机自用）豁免池 UUID 项，与 build_rules 同口径
    _scrub_set = _SCRUB_BASE if (site and site.get("local_pools")) else ALWAYS_SCRUB
    scrub_olds = [old for _, old, _ in _scrub_set]
    if site:
        # 有 site：查「计划要改的旧值」+ 无条件中性化项——站点与源相同的项（如同名用户）不误报
        toks: list[str] = []
        for _, old, _ in build_rules(site):
            if old not in toks:
                toks.append(old)
        toks += [t for t in scrub_olds if t not in toks]
        mode = "按 site.json 计划复查"
    else:
        # 无 site：全量旧 token（假定彻底换环境意图）
        toks = [OLD_HOST, OLD_USER, OLD_REPO,
                *path_forms_three(OLD_REPO_LOCAL), *path_forms_three(OLD_WORKERS),
                *path_forms_three(OLD_ZCODE_CJS), *path_forms_three(OLD_V2_CONFIG),
                *scrub_olds]
        mode = "全量旧 token 扫描（未给 site.json）"
    hits = 0
    for f in iter_targets(root):
        for i, ln in enumerate(f.read_bytes().decode("utf-8", errors="replace").splitlines(), 1):
            for tok in toks:
                if tok and tok in ln:
                    print(f"[scan] 残留 {f.relative_to(root)}:{i}  token={tok!r}")
                    hits += 1
    if hits:
        print(f"[scan] ✗ {hits} 处残留——{mode}未清零，对照 site.json 补跑适配。")
        return 1
    print(f"[scan] ✓ {mode}全清（含源机标识中性化项）。")
    return 0


def cmd_restore(root: Path) -> int:
    n = 0
    for orig in sorted(root.rglob("*.orig")):
        target = orig.with_suffix("")
        target.write_bytes(orig.read_bytes())
        orig.unlink()
        n += 1
        print(f"  restored {target.relative_to(root)}")
    # 完备性：带适配标记但无备份的文件（restore 后仍处适配态）
    stranded = 0
    for f in iter_targets(root):
        if f.with_suffix(f.suffix + ".orig").exists():
            continue
        try:
            if "← adapt.py 按 site.json 重写" in f.read_text(encoding="utf-8", errors="replace"):
                stranded += 1
                print(f"  [warn] {f.relative_to(root)} 带适配标记但无 .orig 备份——保持现态（restore 无法回到原始快照）")
        except OSError:
            pass
    print(f"[restore] 恢复 {n} 个文件到原始快照态。")
    if n or stranded:
        print("[restore] 提示：restore 后包为源环境原始形态；下次 deploy/apply 会按 site.json 自动重适配。")
    return 0


# ---- 离线自检（不触网、不动包内文件；临时目录干跑 apply/scan/restore） ----
def self_test() -> tuple[bool, str]:
    import tempfile

    siteA = {
        "gitea_base": "https://gitea.corp:3000",
        "gitea_user": "alice",
        "repo_name": "new-proj",
        "repo_local_path": r"D:\work\new-proj",
        "workers_root": r"D:\work\mb-workers",
        "zcode_cjs": r"C:\Users\bob\AppData\Local\Programs\ZCode\resources\glm\zcode.cjs",
        "zcode_v2_config": r"C:\Users\bob\.zcode\v2\config.json",
        "pools": ["pool-a", "pool-b"],
        "product_labels": ["G-core"],
        "model_flash": "GLM-X-Flash",
        "model_strong": "GLM-X",
        "skill_name": "dispatch",
    }
    passed = 0
    TOTAL = 36

    def ck(name: str, cond: bool):
        nonlocal passed
        passed += 1 if cond else 0
        print(f"  [{'PASS' if cond else 'FAIL'}] {name}")

    rules = build_rules(siteA)
    sample = (
        'API = "http://192.168.3.2:8418/api/v1"\n'
        'REPO = "tianshuai/s3d-e3d-modelbridge"\n'
        'REPO_URL = "http://tianshuai@192.168.3.2:8418/tianshuai/s3d-e3d-modelbridge.git"\n'
        'REPO_URL2 = f"http://tianshuai@{GITEA_HOST}/{REPO}.git"\n'
        'MAIN_REPO = Path(r"C:\\Github\\s3d-e3d-modelbridge")\n'
        'RUNS = Path(r"C:\\Github\\mb-workers\\_dispatch\\runs.json")\n'
        'ZCODE_CJS = r"C:\\Users\\admin\\AppData\\Local\\Programs\\ZCode\\resources\\glm\\zcode.cjs"\n'
        'V2_CONFIG = r"C:\\Users\\admin\\.zcode\\v2\\config.json"\n'
        'input="protocol=http\\nhost=192.168.3.2:8418\\nusername=tianshuai\\n"\n'
        'auth = base64.b64encode(f"tianshuai:{pw}".encode()).decode()\n'
    )
    text = sample
    for _, old, new in rules:
        text = text.replace(old, new)
    ck("①API 基址（scheme+host）", 'API = "https://gitea.corp:3000/api/v1"' in text)
    ck("②仓库名/属主", 'REPO = "alice/new-proj"' in text)
    ck("③字面 REPO_URL（userinfo 形态）", '"https://alice@gitea.corp:3000/alice/new-proj.git"' in text)
    ck("④f-string REPO_URL（userinfo 形态）", 'f"https://alice@{GITEA_HOST}/{REPO}.git"' in text)
    ck("⑤仓库本地路径（raw 串）", r'Path(r"D:\work\new-proj")' in text)
    ck("⑥工人根路径", r"D:\work\mb-workers\_dispatch\runs.json" in text)
    ck("⑦zcode.cjs 与 v2 config 路径", r"C:\Users\bob\AppData" in text and "admin" not in text)
    ck("⑧credential fill（字面\\n + 协议 + 主机 + 用户）",
       "protocol=https\\nhost=gitea.corp:3000\\nusername=alice" in text)
    ck("⑨auth 拼接串", 'f"alice:{pw}"' in text)
    ck("⑩旧 token 零残留", all(t not in text for t in (OLD_HOST, OLD_USER, OLD_REPO, "C:\\Github")))

    mtext = '"T0": ("GLM-5.3-Flash", 60, "low"),\n"T3": ("GLM-5.3", 120, "max"),\nFLASH_ALL_MODEL = "GLM-5.3-Flash"\n'
    for _, old, new in model_rules(siteA):
        mtext = mtext.replace(old, new)
    ck("⑪模型名改写（长串先行防误吞）",
       mtext.count("GLM-X-Flash") == 2 and '"GLM-X", 120' in mtext and "GLM-5.3" not in mtext)

    qtext = ('GLM_POOLS = [\n    "bigmodel-coding-plan",  # 旧注释\n]\n'
             'LANE_53 = list(GLM_POOLS)\n'
             'LANE_FLASH = ["346fcdfd-6023-4211-91fe-a2e5a6a5cdcb", "bigmodel",\n'
             '              "bigmodel-coding-plan"]   # 旧注释\n'
             'assert set(LANE_53) <= set(GLM_POOLS) and set(LANE_FLASH) <= set(GLM_POOLS)\n')
    for name, pat, repl in block_rewrites(siteA):
        if pat.search(qtext):
            qtext = pat.sub(lambda _m, _r=repl: _r, qtext, count=1)
    ck("⑫GLM_POOLS 块改写命中且旧池名出局",
       '"pool-a"' in qtext.split("LANE_53")[0] and "bigmodel" not in qtext.split("LANE_53")[0])
    ck("⑬LANE_FLASH 块改写（内联闭括号+行尾注释吞噬）",
       "pool-b" in qtext.split("LANE_FLASH")[1].split("assert")[0]
       and qtext.count("adapt.py 按 site.json 重写") == 2)
    try:
        ns: dict = {}
        exec(qtext, ns)  # noqa: S102 — 自检沙箱：纯字面量名册，自带断言即验证
        ck("⑭改写后名册可执行且轮换断言成立", ns["LANE_FLASH"] == ["pool-a", "pool-b"])
    except Exception as exc:  # noqa: BLE001
        ck("⑭改写后名册可执行且轮换断言成立", False)
        print(f"      异常: {exc}")

    ptext = 'PROD_LABELS = ("G-sp3d", "G-trackb")\nPRODUCT_POOLS = ("G-sp3d", "G-trackb")\n'
    for name, pat, repl in block_rewrites(siteA):
        if name.startswith("PROD"):
            ptext = pat.sub(lambda _m, _r=repl: _r, ptext, count=1)
    ck("⑮产品域标签元组改写（空域=() 语义交由 site 控制）", ptext.count('("G-core",)') == 2)

    # 注入防护：恶意值在 adapt 层被拒
    evil = {**siteA, "repo_name": 'x"+__import__("os").system("echo PWN")+"'}
    try:
        _site_guard(evil)
        ck("⑯注入白名单拒绝恶意 repo_name", False)
    except SystemExit:
        ck("⑯注入白名单拒绝恶意 repo_name", True)
    evil2 = {**siteA, "pools": ['a"\nimport os']}
    try:
        _site_guard(evil2)
        ck("⑰注入白名单拒绝恶意池键", False)
    except SystemExit:
        ck("⑰注入白名单拒绝恶意池键", True)
    # 块元素字面量安全化：含引号的值经 _lit 产合法字面量
    safe = _fmt_list("X", ['has"quote'], "\n")
    try:
        ns2: dict = {}
        exec(safe, ns2)
        ck("⑱块元素 json.dumps 安全化（含引号值可执行且不逃逸）", ns2["X"] == ['has"quote'])
    except Exception:
        ck("⑱块元素 json.dumps 安全化（含引号值可执行且不逃逸）", False)

    # 通用化改写：技能重命名 / 项目显示名 / 中性化
    utext = ('---\nname: mb-dispatch\ndescription: x\n---\n'
             'Register-ScheduledTask -TaskName "mb-patrol-sentinel" | Out-Null\n'
             'HUD_MUTEX = "ModelBridgeHUD-singleton"\n'
             'self._t(SP4, 18, "ModelBridge 执行席", font=FT_TITLE)\n'
             'MAIN_REPO / ".agents/skills/mb-dispatch/scripts/corpus_auto_merge.py"\n'
             'NAS = "\\\\192.168.3.4\\ExchangeData"\n'
             'UUID = "346fcdfd-6023-4211-91fe-a2e5a6a5cdcb" 套餐 251775 短提 346fcdfd\n')
    for _, old, new in rules:
        utext = utext.replace(old, new)
    ck("⑲技能重命名（frontmatter/路径/任务前缀连坐）",
       "name: dispatch" in utext and '"dispatch-patrol-sentinel"' in utext
       and "skills/dispatch/scripts" in utext and "mb-dispatch" not in utext
       and "mb-patrol" not in utext)
    ck("⑳项目显示名（默认取 repo_name）", '"new-proj 执行席"' in utext and "ModelBridge" not in utext)
    ck("㉑源机标识中性化（NAS/UUID/订阅号）",
       "192.168.3.4" not in utext and "346fcdfd" not in utext and "251775" not in utext and "346fcdfd" not in utext
       and "internal-nas" in utext and "archived-pool-team1" in utext)
    ck("㉒corpus 站点裁剪判定（未配置=裁剪，配置=保留 fail-closed）",
       corpus_disable({}) is True and corpus_disable({"corpus_repo": "kb"}) is False)

    # 工人提示词通用化：源项目叙事段（5-8 条）→ 通用等义条目
    psample = (
        '        "5. **排障资料序（搞不懂就查，不要硬猜）**：①本地介质文档——C:\\\\MBStage（指南，"\n'
        '        "NAS \\\\\\\\192.168.3.4\\\\ExchangeData\\\\1_Aveva（AVEVA 手册全套）**；AVEVA 报错感知铁律。"\n'
        '        "环境问题重试无意义——立即上报。\\n"\n'
        '        "6. **逆向/研究类守则**：动手前必读本仓 knowledge/（sp3d/e3d 研报+ssot/GLOSSARY）；"\n'
        '        "产出新事实双回写 corpus 分支（C:/Github/s3d-knowledge-corpus）。缺一即返工。\\n"\n'
        '        "7. **领域知识速查**：操作任何 AVEVA/S3D 产品前必读 knowledge/aveva-domain-quickref.md。"\n'
        '        "发现新领域常识必须追加到该速查卷——这是你的义务而非可选项。\\n"\n'
        '        "8. **交付自检门（B1，#195）**：交付回执必须附三件套真实输出——`ruff check <改动目录>`、"\n'
        '        "`python tools/check_gate.py`；缺任一不合格直接返工（责任前移到工人自查）。\\n"\n'
    )
    for name, pat, repl in PROMPT_SCRUB:
        psample = pat.sub(lambda _m, _r=repl: _r, psample, count=1) if pat.search(psample) else psample
    ck("㉙工人提示词通用化（源项目叙事段全清、承重规则保留）",
       "AVEVA" not in psample and "ruff check" not in psample and "s3d-knowledge-corpus" not in psample
       and "排障资料序" in psample and "连续 2 次同类型报错即停止重试" in psample
       and "交付自检门" in psample)

    # corpus 规则顺序：PATH-CORPUS 先于 CORPUS-REPO（A 席 P1 修复的自证）
    ordered = [name for name, _, _ in build_rules({**siteA, "corpus_repo": "kb",
                                                   "corpus_clone": r"E:\kb"})]
    ck("㉓corpus 规则顺序（路径先于裸名）",
       ordered.index("PATH-CORPUS") < ordered.index("CORPUS-REPO"))
    # staged 形态矩阵（审查 N P2-4/O-1：上轮拼接 bug 若有此锚当场上游防住）
    st_site = {**siteA, "staged_skill": True, "skill_name": "mb-dispatch"}
    st_rules = build_rules(st_site)
    st_sample = "\n".join([
        'A = "<仓库根>/.venv/Scripts/python.exe board"',
        'B = "D:/work/new-proj/.venv/Scripts/python.exe" -c x',
        "C = D:\\work\\new-proj\\.venv\\Scripts\\python.exe y",
        "D1 = .agents/skills/mb-dispatch/scripts/api.py",
        "D2 = D:/work/new-proj/.agents/skills/mb-dispatch/scripts/gc.py",
        "D3 = D:\\work\\new-proj\\.agents\\skills\\mb-dispatch\\scripts\\gc.py",
    ])
    st_out = st_sample
    for _, o, nw in st_rules:
        st_out = st_out.replace(o, nw)
    _wf = "D:/work/mb-workers/skill/mb-dispatch"
    ck("㉓b staged 形态矩阵（占位/绝对正/绝对反 venv→python；.agents 三形态→工人根零拼接）",
       'A = "python board"' in st_out
       and 'B = "python" -c x' in st_out
       and "C = python y" in st_out
       and f"D1 = {_wf}/scripts/api.py" in st_out
       and f"D2 = {_wf}/scripts/gc.py" in st_out
       and "new-proj" not in st_out)   # 全部旧仓库路径清零=零拼接（含 D3 反斜杠形态）
    try:
        build_rules({**siteA, "staged_skill": True, "skill_name": "ops-desk"})
        ck("㉓c staged+异名 skill_name 组合守卫拒绝", False)
    except SystemExit:
        ck("㉓c staged+异名 skill_name 组合守卫拒绝", True)
    ck("㉓d flash 降级模型改写（空串常量→站点值）",
       ("MODEL-FALLBACK", 'FLASH_FALLBACK_MODEL = ""', 'FLASH_FALLBACK_MODEL = "glm-5.3-flash"')
       in model_rules({**siteA, "flash_fallback_model": "glm-5.3-flash"}))
    # corpus 舞台缺省派生（E 席 P1）：配 corpus 未配 stage_dir → 派生本站工人根
    stage_news = [nw for n, _o, nw in build_rules({**siteA, "corpus_repo": "kb",
                                                   "corpus_clone": r"E:\kb"}) if n == "PATH-STAGE"]
    ck("㉔corpus 舞台缺省派生本站工人根（避开机器级全局路径）",
       r"D:\work\mb-workers\_dispatch\corpus-stage" in stage_news)
    # HUD 互斥体掺 skill_name（E 席 P2）
    ck("㉕HUD 互斥体掺技能名（label 退化仓库名也不跨项目撞）",
       ("HUD-MUTEX", "ModelBridgeHUD-singleton", "dispatch-new-projHUD-singleton")
       in build_rules(siteA))
    # Codex 后端单源守卫：非 codex 的 agent_cli 一律拒绝，codex 默认保持零 AGENT_CLI 改写
    non_codex_rejected = False
    try:
        build_rules({**siteA, "agent_cli": "claude"})
    except SystemExit:
        non_codex_rejected = True
    zr = build_rules(siteA)
    ck("㉛b local_pools 豁免（本机自用：池 UUID 不中性化，NAS/订阅号仍中性化）",
       not any(n.startswith("SCRUB-UUID") for n, _, _ in build_rules({**siteA, "local_pools": True}))
       and any(n.startswith("SCRUB-UUID") for n, _, _ in build_rules(siteA))
       and any(n == "SCRUB-NAS" for n, _, _ in build_rules({**siteA, "local_pools": True})))
    ck("㉛Codex 后端专属边界（非 codex 显式拒绝；codex 零篡改 AGENT_CLI）",
       non_codex_rejected and not any(n == "AGENT-CLI" for n, _, _ in zr))

    with tempfile.TemporaryDirectory() as td:
        troot = Path(td)
        (troot / "mb-dispatch" / "scripts").mkdir(parents=True)
        f = troot / "mb-dispatch" / "scripts" / "api.py"
        f.write_text(sample, encoding="utf-8")
        ck("㉖scan 对未适配样本报警", cmd_scan(troot, siteA) == 1)
        cmd_apply(troot, siteA)
        patched = f.read_text(encoding="utf-8")
        ck("㉗scan 对适配样本放行", cmd_scan(troot, siteA) == 0)
        cmd_apply(troot, siteA)  # 同 site 二跑：自 orig 重放，字节级零漂移（含块注释不累积）
        ck("㉘幂等（同 site 二跑字节零变化）", f.read_text(encoding="utf-8") == patched)
        # 换 site 重跑收敛（审查席 A/D P0 场景）：不 restore 直接换 siteB（含独立本机路径）
        siteB = {**siteA, "gitea_user": "operator", "repo_name": "proj-two",
                 "repo_local_path": r"D:\work\proj-two", "workers_root": r"D:\work\mbw-two",
                 "skill_name": "ops-desk", "pools": ["p1"], "product_labels": []}
        cmd_apply(troot, siteB)
        tb = f.read_text(encoding="utf-8")
        ck("㉙换 site 收敛（旧站值清零、新站值在位）",
           "tianshuai" not in tb and "alice" not in tb and "new-proj" not in tb
           and "operator" in tb and "proj-two" in tb and cmd_scan(troot, siteB) == 0)
        cmd_restore(troot)
        ck("㉚restore 复原", f.read_text(encoding="utf-8") == sample)
    return passed == TOTAL, f"{passed}/{TOTAL}"


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    ap = argparse.ArgumentParser(description="mb-dispatch 通用包站点适配器")
    ap.add_argument("--site", help="site.json 路径（apply 必填；scan 可选——提供则连 corpus 项一起查）")
    ap.add_argument("--root", default=str(PKG_ROOT), help="包根目录（默认=脚本所在目录）")
    ap.add_argument("--scan", action="store_true", help="只复查残留旧环境 token")
    ap.add_argument("--restore", action="store_true", help="用 *.orig 恢复全部被改文件")
    ap.add_argument("--self-test", action="store_true", help="离线自检")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    if args.self_test:
        print("== adapt.py 离线自检 ==")
        good, score = self_test()
        print(f"== 自检 {score} {'PASS' if good else 'FAIL'} ==")
        return 0 if good else 1
    if args.restore:
        return cmd_restore(root)
    site: dict = {}
    if args.site:
        try:
            site = json.loads(Path(args.site).read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            print(f"[adapt] site.json 读取/解析失败: {type(exc).__name__}: {exc}")
            return 1
    if args.scan:
        return cmd_scan(root, site or None)
    if not args.site:
        ap.error("apply 需要 --site site.json（先复制 site.example.json 填写）")
    return cmd_apply(root, site)


if __name__ == "__main__":
    raise SystemExit(main())
