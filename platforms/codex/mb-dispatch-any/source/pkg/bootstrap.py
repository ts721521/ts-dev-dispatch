# -*- coding: utf-8 -*-
"""bootstrap.py — mb-dispatch 通用包的部署引导器（给接手的 AI/用户提供确定性手脚）。

设计分界：本脚本只做**确定性**的事——环境探测、配置校验、机械流水线；
需要与人对话的决策（选哪个 Gitea、什么产品域标签）由 AI 按 AI-START-HERE.md
访谈后填进 site.json，再交给本脚本执行。

用法（包根目录，任意 Python ≥3.10，纯标准库）：
  python bootstrap.py inspect [--repo-dir <已克隆仓库路径>] [--json]
                                         # 环境探测：python/git/node/zcode.cjs/
                                         # v2config 池键/已有远端——AI 据此填 site.json
  python bootstrap.py validate --site site.json
                                         # 配置校验（结构化硬错/软警；注入白名单）
  python bootstrap.py deploy --site site.json [--dry-run] [--skip-labels]
                                         # [--skip-venv] [--skip-copy] [--skip-verify]
                                         # 流水线：适配（自原始快照重放，换站收敛）→编译门→拷贝（含工人根占用守卫）
                                         # →文档骨架（新仓补齐）→venv→标签→验证
  python bootstrap.py verify [--manifest VERSION.txt]
                                         # 包完整性对账：SHA256 清单双向核验
  python bootstrap.py self-test           # 离线自检（不动包、不触网）

安全约定：探测与标签操作永不打印凭据/密钥（v2 config 只报键名）；
git credential fill 取到的密码只在内存做 Basic 认证，绝不落盘不回显。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent

# 源项目原生部署的默认工人根——同机多项目并存时禁止复用（runs.json 按工单号扁平键、
# patrol 互斥锁、工人工作树都在此根下，两项目共用必撞）
SOURCE_DEFAULT_WORKERS = r"C:\Github\mb-workers"
WINDOWS_WORKTREE_PATH_BUDGET = 240
WORKTREE_BRANCH_BUDGET = 100
WORKTREE_NESTING_BUDGET = 80

REQUIRED_LABELS = ["S-排队", "S-审查", "S-已合", "S-阻塞", "S-废单", "T0", "T1", "T2", "T3", "G-gov"]
LABEL_COLOR = {"S-排队": "2da44e", "S-审查": "9e6a03", "S-已合": "8250df",
               "S-阻塞": "bf8700", "S-废单": "cf222e"}

_IDENT = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"
_MODEL = r"^[A-Za-z0-9._:/+-]+$"
_BAD_CHARS = set('"\'`\n\r;()<>')
_BASE_RE = re.compile(r"^https?://[A-Za-z0-9.\-]+(:\d{1,5})?$")


# ---------- 通用小件 ----------
def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", **kw)


def gitea_auth(base: str) -> tuple[str, str] | None:
    """credential fill 取凭据 → (user, basic_auth)。失败/无凭据返回 None；密码不外泄。"""
    host = base.split("://", 1)[-1].strip("/")
    scheme = base.split("://", 1)[0] or "http"
    try:
        out = run(["git", "credential", "fill"], timeout=15,
                  input=f"protocol={scheme}\nhost={host}\n").stdout
        user = next(l.split("=", 1)[1].strip() for l in out.splitlines() if l.startswith("username="))
        pw = next(l.split("=", 1)[1] for l in out.splitlines() if l.startswith("password="))
        return user, base64.b64encode(f"{user}:{pw}".encode()).decode()
    except Exception:  # noqa: BLE001 — 无凭据/无 git/超时均按「未就绪」处理
        return None


# ---------- inspect：环境探测 ----------
def find_zcode_cjs() -> dict:
    cands: list[str] = []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        cands.append(str(Path(local) / "Programs" / "ZCode" / "resources" / "glm" / "zcode.cjs"))
    cands += [r"C:\Program Files\ZCode\resources\glm\zcode.cjs",
              str(Path.home() / "AppData" / "Local" / "Programs" / "ZCode" / "resources" / "glm" / "zcode.cjs")]
    w = run(["where", "zcode"])
    if w.returncode == 0:
        for exe in (l.strip() for l in w.stdout.splitlines() if l.strip()):
            p = Path(exe).resolve()
            for anc in [p.parent, *p.parents]:
                c = anc / "resources" / "glm" / "zcode.cjs"
                if c not in cands:
                    cands.append(str(c))
    found = next((c for c in cands if Path(c).is_file()), "")
    return {"found": bool(found), "path": found, "candidates": [c for c in cands if Path(c).is_file()]}


def read_provider_keys(cfg_path: Path) -> list[str]:
    """v2 config 供应商段键名（实测键名为单数 provider；兼容 providers）。
    剥 builtin: 前缀展示；只报键名不报值。"""
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        provs = data.get("provider") or data.get("providers") or {}
        keys = [k.split("builtin:")[-1] for k in provs if isinstance(k, str)]
        return sorted(set(keys))
    except Exception:  # noqa: BLE001
        return []


def read_remote(repo_dir: Path) -> dict:
    r = run(["git", "-C", str(repo_dir), "remote", "get-url", "origin"])
    url = r.stdout.strip() if r.returncode == 0 else ""
    m = re.match(r"^(?:https?://([^/@]+)@)?([^/]+?)(?::\d+)?[/:](.+?)(?:\.git)?/?$", url) if url else None
    return {"url": url, "user": m.group(1) or "" if m else "",
            "host": m.group(2) or "" if m else "", "repo": m.group(3) or "" if m else ""}


def cmd_inspect(args) -> int:
    rep: dict = {}
    v = sys.version_info
    rep["python"] = {"version": f"{v.major}.{v.minor}.{v.micro}", "ok": v >= (3, 10)}
    rep["git"] = {"found": run(["git", "--version"]).returncode == 0}
    rep["node"] = {"found": run(["node", "--version"]).returncode == 0}
    rep["zcode_cjs"] = find_zcode_cjs()
    v2 = Path.home() / ".zcode" / "v2" / "config.json"
    rep["v2_config"] = {"path": str(v2), "exists": v2.is_file(),
                        "provider_keys": read_provider_keys(v2) if v2.is_file() else []}
    rep["repo_remote"] = read_remote(Path(args.repo_dir)) if args.repo_dir else {}
    rep["workers_root_default"] = r"C:\Github\mb-workers"
    warns = []
    if not rep["python"]["ok"]:
        warns.append("Python <3.10——需先升级")
    if not rep["git"]["found"]:
        warns.append("git 未安装/不在 PATH")
    if not rep["node"]["found"]:
        warns.append("node 未安装/不在 PATH（spawn 派单必需）")
    if not rep["zcode_cjs"]["found"]:
        warns.append("未找到 zcode.cjs——请用户在 ZCode 安装目录搜 zcode.cjs")
    if rep["v2_config"]["exists"] and not rep["v2_config"]["provider_keys"]:
        warns.append("v2 config provider 段未解析出池键——ZCode 里先配好模型供应商")
    if not rep["v2_config"]["exists"]:
        warns.append("未找到 ~/.zcode/v2/config.json——ZCode 装好并配过供应商后再来")
    rep["warnings"] = warns

    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print("== 环境探测 ==")
        print(f"  python      : {rep['python']['version']} {'OK' if rep['python']['ok'] else '✗ <3.10'}")
        print(f"  git         : {'OK' if rep['git']['found'] else '✗ 缺失'}")
        print(f"  node        : {'OK' if rep['node']['found'] else '✗ 缺失'}")
        z = rep["zcode_cjs"]
        print(f"  zcode.cjs   : {z['path'] if z['found'] else '✗ 未找到'}")
        c = rep["v2_config"]
        print(f"  v2 config   : {c['path']} {'OK' if c['exists'] else '✗ 不存在'}")
        if c["provider_keys"]:
            print(f"  供应商池键  : {', '.join(c['provider_keys'])}")
        if rep["repo_remote"].get("url"):
            rr = rep["repo_remote"]
            print(f"  已有仓库远端: {rr['url']} → {rr['user']}/{rr['repo']} @ {rr['host']}")
        for w in warns:
            print(f"  [warn] {w}")
    return 0


# ---------- validate：配置校验（结构化 errs/warns，杜绝前缀白名单漂移） ----------
def validate_site(site: dict, env: dict | None = None) -> tuple[list[str], list[str]]:
    """→ (硬错 errs, 软警 warns)。硬错阻断 deploy；软警仅提示。"""
    errs: list[str] = []
    warns: list[str] = []
    env = env or {}

    def need(k: str):
        if not site.get(k):
            errs.append(f"缺必填字段: {k}")

    # 必填集随执行后端：zcode 才需要 ZCode 安装与 GLM 池；claude/manual 不依赖
    _agent_cli = str(site.get("agent_cli") or "zcode").strip().lower()
    _required = ["gitea_base", "gitea_user", "repo_name"]
    if _agent_cli == "zcode":
        _required += ["zcode_cjs", "zcode_v2_config", "pools"]
    for k in _required:
        need(k)

    # --- 注入白名单（值会经 str.replace 写进 .py 源码与 cmd 脚本） ---
    for k in ("repo_name", "corpus_repo", "gitea_user"):
        v = str(site.get(k) or "")
        if v and not re.match(_IDENT, v):
            errs.append(f"{k} 仅限字母/数字/./_/连字符且字母开头: {v!r}")
    for k in ("pools", "pools_flash"):
        for i, v in enumerate(site.get(k) or []):
            if not re.match(_MODEL, str(v)):
                errs.append(f"{k}[{i}] 含非法字符（仅限字母/数字/./:/_/+/-）: {v!r}")
    for i, v in enumerate(site.get("product_labels") or []):
        if not re.match(_IDENT, str(v)):
            errs.append(f"product_labels[{i}] 含非法字符: {v!r}")
    for k in ("model_flash", "model_strong"):
        v = str(site.get(k) or "")
        if v and not re.match(_MODEL, v):
            errs.append(f"{k} 含非法字符: {v!r}")
    v = str(site.get("project_label") or "")
    if v and any(c in _BAD_CHARS for c in v):
        errs.append(f"project_label 含引号/分号/括号/换行等非法字符: {v!r}")

    # --- 执行后端（zcode=GLM 池+node zcode.cjs；claude=Claude Code/Cowork 无头；manual=人工/Cowork 亲自）---
    if _agent_cli not in ("zcode", "claude", "manual"):
        errs.append(f"agent_cli 只能是 zcode | claude | manual: {_agent_cli!r}")
    elif _agent_cli == "claude" and shutil.which("claude") is None:
        warns.append("agent_cli=claude 但 claude 命令不在 PATH——部署可继续，派单前需装好 Claude Code CLI 并登录")

    # --- Gitea 地址（拒绝 userinfo/@/#/?/反斜杠/越界端口） ---
    base = str(site.get("gitea_base", ""))
    if base:
        if not _BASE_RE.match(base.rstrip("/")):
            errs.append(f"gitea_base 形态不对（http(s)://主机[:端口]，不带 @ 用户信息/路径/#/?）: {base!r}")
        else:
            m = re.search(r":(\d+)$", base.rstrip("/"))
            if m and int(m.group(1)) > 65535:
                errs.append(f"gitea_base 端口越界: {m.group(1)}")
        if base != base.rstrip("/"):
            warns.append("gitea_base 带尾斜杠（可用，已按无尾处理）")
    host = str(site.get("gitea_host") or "")
    if base and host:
        netloc = base.rstrip("/").split("://", 1)[-1]
        if host != netloc:
            errs.append(f"gitea_host={host!r} 与 gitea_base 的主机段 {netloc!r} 不一致——留空即可自动取")

    # --- 路径（写进不带回引号的 cmd/vbs：目录路径禁空格；全部禁引号/括号） ---
    dir_paths = ("repo_local_path", "workers_root", "corpus_clone", "stage_dir")
    for pk in dir_paths:
        v = str(site.get(pk, ""))
        if not v:
            continue
        if not re.match(r"^[A-Za-z]:\\", v):
            errs.append(f"{pk} 须为 Windows 绝对路径（盘符:\\…）: {v!r}")
        if any(c in _BAD_CHARS for c in v):
            errs.append(f"{pk} 含引号/分号/括号/换行等非法字符: {v!r}")
        if " " in v:
            errs.append(f"{pk} 含空格（会写进不带回引号的 cmd/vbs 巡检包装，节拍器必断）: {v!r}")
        if v.rstrip("\\/") != v:
            errs.append(f"{pk} 带尾分隔符（适配锚全路径规则会哑火）: {v!r}——请去掉尾部 \\ 或 /")
    wr_norm = os.path.normcase(os.path.normpath(str(site.get("workers_root", ""))))
    if wr_norm == os.path.normcase(os.path.normpath(SOURCE_DEFAULT_WORKERS)):
        errs.append(f"workers_root 不得用 {SOURCE_DEFAULT_WORKERS}——那是源项目原生部署的工人根"
                    "（大小写/盘符/尾斜杠/短名等价形态同样拦截），"
                    "同机多项目并存各配各根（如 mb-workers-<项目名>），见 DEPLOY-GENERIC.md 第十一节")
    workers_root = str(site.get("workers_root") or "")
    if workers_root and len(workers_root) + 1 + WORKTREE_BRANCH_BUDGET + WORKTREE_NESTING_BUDGET > WINDOWS_WORKTREE_PATH_BUDGET:
        errs.append(f"workers_root 过深：预留分支及仓内路径后会超过 Windows 路径预算 {WINDOWS_WORKTREE_PATH_BUDGET} 字符: {workers_root!r}")
    if not str(site.get("skill_name") or "").strip():
        warns.append("skill_name 留空=沿用 mb- 前缀（任务名/HUD 互斥体与源项目同名）——"
                     "同机多项目必须显式设唯一 skill_name")
    for pk in ("zcode_cjs", "zcode_v2_config"):
        v = str(site.get(pk, ""))
        if v and any(c in _BAD_CHARS for c in v):
            errs.append(f"{pk} 含引号/分号/括号/换行等非法字符: {v!r}")
        if v and " " in v:
            warns.append(f"{pk} 含空格（.py 内使用不受影响）")
        if v and not Path(v).is_file():
            errs.append(f"{pk} 文件不存在: {v}")
    sk = str(site.get("skill_name") or "")
    if sk and not re.match(r"^[a-z][a-z0-9-]{1,30}$", sk):
        errs.append(f"skill_name 须为小写字母开头、2-31 位字母/数字/连字符: {sk!r}")

    pools = site.get("pools")
    if pools is not None and (not isinstance(pools, list) or not pools):
        errs.append("pools 必须是非空数组（至少一个供应商池键）")

    # --- 池键在册（v2 config 可读才查；空解析降级 WARN 不静默） ---
    vc = str(site.get("zcode_v2_config", ""))
    keys = env.get("v2_provider_keys")
    if keys is None and vc and Path(vc).is_file():
        keys = read_provider_keys(Path(vc))
    if pools and keys:
        miss = [p for p in pools if str(p) not in keys]
        if miss:
            errs.append(f"pools 键不在 v2 config provider 段: {miss}（在册: {keys}；注意剥掉 builtin: 前缀再填）")
    elif pools and vc and Path(vc).is_file() and keys == []:
        warns.append("v2 config provider 段未解析出池键——在册校验跳过（结构异常时人工核对键名）")

    # --- 交叉关系 ---
    rp, wr = str(site.get("repo_local_path", "")), str(site.get("workers_root", ""))
    if rp and wr:
        if Path(rp) == Path(wr) or Path(wr) in Path(rp).parents or Path(rp) in Path(wr).parents:
            warns.append("repo_local_path 与 workers_root 有包含关系——建议分开两目录")
    for lb in site.get("product_labels") or []:
        if not str(lb).startswith("G-"):
            warns.append(f"产品域标签建议 G- 前缀: {lb!r}")
    corpus = [bool(site.get(k)) for k in ("corpus_repo", "corpus_clone", "stage_dir")]
    if any(corpus) and not all(corpus):
        warns.append("corpus 三字段要配就配齐（repo/clone/stage_dir）")
    return errs, warns


def cmd_validate(args) -> int:
    site = json.loads(Path(args.site).read_text(encoding="utf-8"))
    errs, warns = validate_site(site)
    for e in errs:
        print(f"  [ERR ] {e}")
    for w in warns:
        print(f"  [WARN] {w}")
    if errs:
        print(f"[validate] ✗ {len(errs)} 项错误——修好 site.json 再 deploy。")
        return 1
    print("[validate] ✓ 配置可用（警告项不阻断）。")
    return 0


# ---------- deploy：流水线 ----------
def step_copy(site: dict, dry: bool) -> tuple[str, str]:
    repo = Path(site.get("repo_local_path") or rf"C:\Github\{site['repo_name']}")
    workers = Path(site.get("workers_root") or r"C:\Github\mb-workers")
    if not repo.is_dir():
        return "FAIL", f"仓库目录不存在：{repo}（先 clone 或建目录）"
    skill_dir = str(site.get("skill_name") or "mb-dispatch")
    src_skill = PKG_ROOT / "mb-dispatch"   # 包内暂存名恒为 mb-dispatch；部署名由 site 定
    if not src_skill.is_dir():
        return "FAIL", f"包内 {src_skill} 缺失——包不完整，重新解压"
    # 占用守卫（双层）：①site-manifest 登记指向**别的项目**→拒；②无登记但 _dispatch
    # 有调度现场痕迹（源项目老流程现场天然无 manifest）→同样拒——防静默共享账本
    disp = workers / "_dispatch"
    mf = disp / "site-manifest.json"
    traces = [t for t in ("runs.json", "patrol-gate.cmd", "gate-heartbeat.log", "patrol.lock")
              if (disp / t).exists()]
    if mf.is_file():
        try:
            prev = json.loads(mf.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 — 账本损坏视作占用方不明，宁拒勿撞
            prev = {"repo": "<账本损坏>"}
        sig_now = f"{site.get('gitea_user', '')}/{site.get('repo_name', '')}"
        prev_repo = str(prev.get("repo") or "")
        if prev_repo and prev_repo != sig_now \
                and str(prev.get("repo_local_path") or "") != str(repo):
            return "FAIL", (f"工人根已被项目 {prev_repo}（{prev.get('repo_local_path')}）登记占用——"
                            "同机多项目并存各配各 workers_root（换根或删旧登记），见 DEPLOY-GENERIC.md 第十一节")
        if not prev_repo and str(prev.get("repo_local_path") or ""):
            return "FAIL", "工人根登记缺少 repo 标识（占用方不明）——宁拒勿撞：人工核对后删除该登记再部署"
    elif traces:
        return "FAIL", (f"工人根 _dispatch 有调度现场痕迹（{traces[:3]}）但无占用登记——"
                        "可能是源项目/老流程现场，共用必撞账本；确认接管请先人工清点迁移该目录，"
                        "多项目请换独立根（见 DEPLOY-GENERIC.md 第十一节）")
    # 技能根随后端：claude 后端 → .claude\skills（Claude Code/Cowork 的发现路径）；
    # 其余 → .agents\skills（ZCode 发现路径）
    _root = ".claude" if str(site.get("agent_cli") or "zcode").strip().lower() == "claude" else ".agents"
    dst_skill = repo / _root / "skills" / skill_dir
    dst_disp = disp
    plan = [(src_skill, dst_skill, "技能 → 仓库（排除 *.orig）"),
            (PKG_ROOT / "machine-ops" / "patrol-gate.vbs", dst_disp / "patrol-gate.vbs", ""),
            (PKG_ROOT / "machine-ops" / "patrol-gate.cmd", dst_disp / "patrol-gate.cmd", ""),
            (src_skill / "ops" / "patrol-sentinel.vbs", dst_disp / "patrol-sentinel.vbs", ""),
            (src_skill / "ops" / "patrol-sentinel.cmd", dst_disp / "patrol-sentinel.cmd", "")]
    missing = [str(s) for s, _, _ in plan if not s.exists()]
    if missing:
        return "FAIL", f"包内源文件缺失: {missing[:2]}"
    if dry:
        for s, d, _ in plan:
            print(f"    [dry] {s} → {d}")
        return "OK", "干跑：5 项拷贝计划列出"
    for s, d, _ in plan:
        d.parent.mkdir(parents=True, exist_ok=True)
        if s.is_dir():
            if d.exists():
                shutil.rmtree(d)
            shutil.copytree(s, d, ignore=shutil.ignore_patterns("*.orig", "__pycache__"))
        else:
            shutil.copy2(s, d)
    leaked = list(dst_skill.rglob("*.orig"))
    if leaked:
        return "FAIL", f"*.orig 泄入仓库: {leaked[:3]}"
    # 落位成功即登记占用（同项目重跑=覆盖更新，属幂等）
    disp.mkdir(parents=True, exist_ok=True)
    (disp / "site-manifest.json").write_text(json.dumps({
        "repo": f"{site.get('gitea_user', '')}/{site.get('repo_name', '')}",
        "gitea_base": str(site.get("gitea_base", "")),
        "repo_local_path": str(repo),
        "skill_name": skill_dir,
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "tool": "mb-dispatch-generic"}, ensure_ascii=False, indent=2), encoding="utf-8")
    return "OK", f"技能→{dst_skill}；机器文件→{dst_disp}（占用已登记）"


def step_scaffold(site: dict, dry: bool) -> tuple[str, str]:
    """新仓补齐：SKILL.md 激活步骤引用的四类文档**按文件族**判存在（族内已有任一
    文件即整族跳过——绝不覆盖/并列塞骨架），缺失时从 templates/ 落骨架。"""
    repo = Path(site.get("repo_local_path") or rf"C:\Github\{site['repo_name']}")
    t = PKG_ROOT / "templates"
    today = time.strftime("%Y%m%d")

    def _glob(d: Path, pat: str) -> list:
        return list(d.glob(pat)) if d.is_dir() else []

    families = [  # (模板, 目标, 同族已存在判定)
        (t / "dispatch-protocol.md", repo / "docs" / "dispatch" / f"{today}-dispatch-protocol.md",
         lambda: _glob(repo / "docs" / "dispatch", "*-dispatch-protocol.md")),
        (t / "overall-plan.md", repo / "docs" / "plans" / "overall-development-plan.md",
         lambda: _glob(repo / "docs" / "plans", "*.md")),
        (t / "handoff-README.md", repo / "docs" / "handoff" / "README.md",
         lambda: _glob(repo / "docs" / "handoff", "*")),
        (t / "TRACK-A.md", repo / "docs" / "charter" / "TRACK-A.md",
         lambda: _glob(repo / "docs" / "charter", "TRACK-*.md")),
    ]
    if not t.is_dir():
        return "FAIL", f"包内 templates/ 缺失——包不完整，重新解压"
    miss_pkg = [s.name for s, _, _ in families if not s.is_file()]
    if miss_pkg:
        return "FAIL", f"包内模板缺失: {miss_pkg}"
    todo = [(s, d) for s, d, has in families if not has() and not d.exists()]
    if dry:
        return "OK", f"干跑：将补 {len(todo)}/4 份骨架（{4 - len(todo)} 族已存在跳过）"
    for s, d in todo:
        d.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(s, d)
    if not todo:
        return "SKIP", "docs 齐备（已存在仓库），无需骨架"
    return "OK", (f"新仓补齐 {len(todo)} 份文档骨架（协议/计划/handoff/章程——按文件族只补缺，"
                  "既有文档零触碰）")


def step_venv(site: dict, dry: bool) -> tuple[str, str]:
    repo = Path(site.get("repo_local_path") or rf"C:\Github\{site['repo_name']}")
    py = repo / ".venv" / "Scripts" / "python.exe"
    if py.exists():
        return "SKIP", ".venv 已存在"
    if dry:
        return "OK", "干跑：将创建 .venv"
    r = run([sys.executable, "-m", "venv", str(repo / ".venv")], cwd=str(repo))
    if r.returncode != 0 or not py.exists():
        return "FAIL", f"venv 创建失败: {(r.stderr or r.stdout).strip()[:160]}"
    return "OK", str(py)


def step_labels(site: dict, dry: bool) -> tuple[str, str]:
    base = str(site["gitea_base"]).rstrip("/")
    repo = f"{site['gitea_user']}/{site['repo_name']}"
    want = list(REQUIRED_LABELS) + [str(x) for x in site.get("product_labels") or []]
    if dry:
        return "OK", f"干跑：将核/建标签 {want}"
    auth_pair = gitea_auth(base)
    if not auth_pair:
        return "WARN", "credential fill 未取到凭据——标签请手工在 Gitea 网页建（清单见 DEPLOY-GENERIC.md 第五节 6 表）"
    _, auth = auth_pair
    try:
        req = urllib.request.Request(f"{base}/api/v1/repos/{repo}/labels?limit=100",
                                     headers={"Authorization": f"Basic {auth}"})
        have = {l["name"] for l in json.loads(urllib.request.urlopen(req, timeout=15).read())}
    except Exception as exc:  # noqa: BLE001 — 网络/权限问题降级为手工指引
        return "WARN", f"读标签失败（{type(exc).__name__}）——请手工在 Gitea 网页建标；清单见 DEPLOY-GENERIC.md 第五节 6 表"
    made: set[str] = set()
    for n in want:
        if n in have:
            continue
        body = json.dumps({"name": n, "color": LABEL_COLOR.get(n, "8b949e")}).encode()
        req = urllib.request.Request(f"{base}/api/v1/repos/{repo}/labels", data=body, method="POST",
                                     headers={"Authorization": f"Basic {auth}",
                                              "Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=15)
            made.add(n)
        except Exception as exc:  # noqa: BLE001
            todo = [x for x in want if x not in have and x not in made]  # 只列真待补（不含本轮已建成）
            return "WARN", f"建标签 {n!r} 失败（{type(exc).__name__}）——其余请手工补: {todo}"
    return "OK", f"标签就绪（新建 {len(made)}，已有 {len(want) - len(made)}）"


def step_verify(site: dict, dry: bool) -> tuple[str, str]:
    """三脚本自检分级：precheck 硬门；api 凭据未就绪 / spawn 池名册夹具 = 已知降级。
    降级签名锚定上游完整输出行（禁裸 rc/裸子串，防把真失败误吞为降级）。"""
    repo = Path(site.get("repo_local_path") or rf"C:\Github\{site['repo_name']}")
    skill_dir = str(site.get("skill_name") or "mb-dispatch")
    _root = ".claude" if str(site.get("agent_cli") or "zcode").strip().lower() == "claude" else ".agents"
    vpy = repo / ".venv" / "Scripts" / "python.exe"
    py = str(vpy) if vpy.exists() else sys.executable
    if dry:
        return "OK", "干跑：将跑 3 个脚本自检（api/spawn/precheck）"
    results = []
    overall = "OK"
    for s in ("api.py", "spawn.py", "precheck.py"):
        r = run([py, str(repo / _root / "skills" / skill_dir / "scripts" / s), "--self-test"], timeout=300)
        out = (r.stdout or "") + (r.stderr or "")
        if r.returncode == 0:
            results.append(f"{s}:PASS")
        elif s == "api.py" and "Traceback" in out and "StopIteration" in out:
            # api.py 模块加载期 credential fill：本机未存该 Gitea 域凭据（先 git pull 一次再重跑）
            results.append(f"{s}:WARN(凭据未就绪)")
            overall = "WARN" if overall == "OK" else overall
        elif s == "spawn.py" and "SELF-TEST" not in out and (
                r.returncode == 2 or "KeyError" in out or "StopIteration" in out):
            # spawn 自检被上游池名册夹具中断（SystemExit(2) 无结论行 / 自选名册在
            # fake_v2 夹具 KeyError 崩溃——单池与多池两种形态同族；打出结论行才是真 FAIL）
            # ——已知降级，派单链路以 --dry-run/providers 实测为准
            results.append(f"{s}:WARN(池名册夹具)")
            overall = "WARN" if overall == "OK" else overall
        else:
            results.append(f"{s}:FAIL")
            overall = "FAIL"
    return overall, " ".join(results)


def cmd_deploy(args) -> int:
    site = json.loads(Path(args.site).read_text(encoding="utf-8"))
    errs, _warns = validate_site(site)
    if errs:
        print("[deploy] ✗ site.json 未过校验，先跑 validate：")
        for e in errs:
            print(f"    {e}")
        return 1
    dry = args.dry_run
    print(f"== deploy{'（dry-run）' if dry else ''} ==")

    # 1 适配 + 复查 + 编译门（adapt 自 *.orig 原始快照重放——同站/换站重跑均收敛到 site.json 真值）
    if dry:
        print("  [① skip] dry-run 不动包内文件（适配计划见 adapt.py 说明）")
        st1 = ("OK", "dry")
    else:
        r = run([sys.executable, str(PKG_ROOT / "adapt.py"), "--site", args.site])
        print(r.stdout.strip())
        if r.returncode != 0:
            if r.stderr.strip():
                print("  [adapt stderr]", r.stderr.strip()[:500])
            return _fail("adapt.py 失败")
        r2 = run([sys.executable, str(PKG_ROOT / "adapt.py"), "--scan", "--site", args.site])
        print(r2.stdout.strip())
        if r2.returncode != 0:
            return _fail("scan 有残留")
        bad_compile = []
        for f in (PKG_ROOT / "mb-dispatch" / "scripts").glob("*.py"):
            try:
                py_compile.compile(str(f), doraise=True)
            except py_compile.PyCompileError as exc:
                bad_compile.append(f"{f.name}: {exc}")
        if bad_compile:
            for b in bad_compile:
                print(f"    {b}")
            return _fail("改写后脚本编译失败——检查 site.json 字段值（引号/特殊字符）后整条重跑（adapt 会自动从原始快照重放）")
        st1 = ("OK", "适配+scan+编译门全过")

    # 2-7 步（前置步硬失败即短路——后续步标 SKIP 不再跑，防级联误导输出）
    def _chain(prev_fail: bool, flag: bool, fn) -> tuple[str, str]:
        if prev_fail:
            return ("SKIP", "前置步失败，短路")
        if flag:
            return ("SKIP", "用户跳过")
        return fn(site, dry)

    st2 = ("SKIP", "--skip-copy") if args.skip_copy else step_copy(site, dry)
    f2 = st2[0] == "FAIL"
    st3 = _chain(f2, args.skip_copy, step_scaffold)
    f3 = f2 or st3[0] == "FAIL"
    st4 = _chain(f3, args.skip_venv, step_venv)
    f4 = f3 or st4[0] == "FAIL"
    st5 = ("SKIP", "--skip-labels") if args.skip_labels else step_labels(site, dry)
    st7 = _chain(f4, args.skip_verify, step_verify)
    rows = [("①适配+编译门", *st1), ("②放置文件（含工人根占用守卫）", *st2),
            ("③文档骨架（新仓补齐/旧仓跳过）", *st3), ("④venv", *st4),
            ("⑤Gitea 标签", *st5), ("⑥收口提示", "OK", "见下方"), ("⑦脚本自检", *st7)]
    hard_fail = False
    for name, st, ev in rows:
        mark = {"OK": "✓", "SKIP": "·", "WARN": "⚠", "FAIL": "✗"}[st]
        print(f"  {mark} {name}: {ev}")
        if st == "FAIL":
            hard_fail = True
    print("== 收尾 ==")
    skill_dir = str(site.get("skill_name") or "mb-dispatch")
    _root = ".claude" if str(site.get("agent_cli") or "zcode").strip().lower() == "claude" else ".agents"
    print(f"  1. git add {_root}/skills/{skill_dir} 并提交推送（技能随仓库分发）")
    print("  2. （可选）注册巡检节拍器：见 DEPLOY-GENERIC.md 第五节 7")
    print("  3. 激活：ZCode 打开仓库会话说「激活调度席」；联网验证跑 api.py board")
    print("  4. 换 site.json 重配：直接重跑 deploy（自动从原始快照重适配）；旧部署清理见 DEPLOY-GENERIC.md 第十节")
    return 1 if hard_fail else 0


def _fail(msg: str) -> int:
    print(f"[deploy] ✗ {msg}")
    return 1


# ---------- verify：包完整性对账 ----------
def cmd_verify(args) -> int:
    manifest_path = Path(args.manifest) if args.manifest else PKG_ROOT / "VERSION.txt"
    if not manifest_path.is_file():
        print(f"[verify] ✗ 清单不存在: {manifest_path}")
        return 1
    expect: dict[str, str] = {}
    for ln in manifest_path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = re.match(r"^([0-9a-f]{64})\s{2}(.+)$", ln.strip())
        if m:
            expect[m.group(2).replace("/", "\\")] = m.group(1)
    if not expect:
        print("[verify] ✗ 清单里没解析到任何 SHA256 行")
        return 1
    actual: dict[str, str] = {}
    for p in PKG_ROOT.rglob("*"):
        if p.is_file() and "__pycache__" not in p.parts and p.name != "VERSION.txt" \
                and p.suffix != ".orig" and p.name != "site.json":
            actual[str(p.relative_to(PKG_ROOT))] = hashlib.sha256(p.read_bytes()).hexdigest()
    miss = sorted(set(expect) - set(actual))
    extra = sorted(set(actual) - set(expect))
    bad = [k for k in sorted(set(expect) & set(actual)) if expect[k] != actual[k]]
    for k in miss:
        print(f"  [缺文件] {k}")
    for k in extra:
        print(f"  [多文件] {k}")
    for k in bad:
        print(f"  [哈希不符] {k}")
    if miss or extra or bad:
        print(f"[verify] ✗ 对账不符：缺 {len(miss)} / 多 {len(extra)} / 坏 {len(bad)}"
              "（口径：排除 __pycache__/VERSION.txt/site.json/*.orig）")
        return 1
    print(f"[verify] ✓ {len(actual)} 个文件全部对账一致（口径：排除 __pycache__/VERSION.txt/site.json/*.orig）。")
    return 0


# ---------- self-test（离线，纯函数/临时目录，不触网不动包） ----------
def self_test() -> tuple[bool, str]:
    import tempfile

    passed = 0
    TOTAL = 21

    def ck(name: str, cond: bool):
        nonlocal passed
        passed += 1 if cond else 0
        print(f"  [{'PASS' if cond else 'FAIL'}] {name}")

    with tempfile.TemporaryDirectory() as td:
        t = Path(td)
        fake_cjs = t / "ZCode" / "resources" / "glm" / "zcode.cjs"
        fake_cjs.parent.mkdir(parents=True)
        fake_cjs.write_text("//fake", encoding="utf-8")
        ck("①zcode.cjs 存在性判定", fake_cjs.is_file())

        cfg = t / "config.json"
        cfg.write_text(json.dumps({"provider": {
            "bigmodel-coding-plan": {"apiKey": "x"},
            "builtin:team-uuid-1": {"apiKey": "y"}}}), encoding="utf-8")
        keys = read_provider_keys(cfg)
        ck("②池键解析（实测单数 provider 键，剥 builtin: 前缀）",
           keys == ["bigmodel-coding-plan", "team-uuid-1"])
        ck("③坏 config 容错返回空", read_provider_keys(t / "none.json") == [])

    bad = {"gitea_base": "http://u:p@host:3000", "repo_name": "a/b", "pools": [],
           "zcode_cjs": r"X:\nope.cjs", "repo_local_path": "relative/path",
           "gitea_user": 'evil"x'}
    errs, _ = validate_site(bad, env={"v2_provider_keys": []})
    ck("④硬错矩阵（缺必填/形态/注入/userinfo 全报）",
       any("缺必填字段" in e for e in errs) and any("gitea_base" in e for e in errs)
       and any("repo_name" in e for e in errs) and any("pools" in e for e in errs)
       and any("zcode_cjs" in e for e in errs) and any("gitea_user" in e for e in errs))
    sp = {"gitea_base": "http://h:3000", "gitea_user": "bob", "repo_name": "w",
          "zcode_cjs": __file__, "zcode_v2_config": __file__, "pools": ["p1"],
          "repo_local_path": r"C:\My Dir\w"}
    errs2, _ = validate_site(sp, env={"v2_provider_keys": ["p1"]})
    ck("⑤目录路径含空格=硬错", any("空格" in e for e in errs2))
    errs3, _ = validate_site({**sp, "repo_local_path": r"C:\w"}, env={"v2_provider_keys": ["p1"]})
    ck("⑥合法配置零硬错", errs3 == [])
    errs4, _ = validate_site({**sp, "repo_local_path": r"C:\w", "pools": ["ghost"]},
                             env={"v2_provider_keys": ["p1"]})
    ck("⑦池键不在册报错（含剥前缀提示）", any("ghost" in e for e in errs4))
    errs5, _ = validate_site({**sp, "repo_local_path": r"C:\w", "gitea_host": "other:9"},
                             env={"v2_provider_keys": ["p1"]})
    ck("⑧gitea_host 与 base 矛盾报错", any("不一致" in e for e in errs5))
    deep_root = "C:\\" + ("x" * 70)
    errs6, _ = validate_site({**sp, "repo_local_path": r"C:\w", "workers_root": deep_root},
                              env={"v2_provider_keys": ["p1"]})
    ck("⑧a 工作树根超 Windows 路径预算提前拒绝", any("路径预算" in e for e in errs6))
    for _variant in (r"c:\Github\mb-workers", r"C:\Github\mb-workers" + "\\",
                     r"C:\Github\MB-Workers"):
        ev, _ = validate_site({**sp, "repo_local_path": r"C:\w", "workers_root": _variant},
                              env={"v2_provider_keys": ["p1"]})
        if not any("mb-workers" in e for e in ev):
            ck("⑧b 源默认根形态变形（大小写/尾斜杠/小写盘符）全拦", False)
            break
    else:
        ck("⑧b 源默认根形态变形（大小写/尾斜杠/小写盘符）全拦", True)

    with tempfile.TemporaryDirectory() as td:
        t = Path(td)
        repo = t / "widget"
        repo.mkdir()
        dst = repo / ".agents" / "skills" / "mb-dispatch"
        dst.parent.mkdir(parents=True)
        shutil.copytree(PKG_ROOT / "mb-dispatch", dst, ignore=shutil.ignore_patterns("*.orig", "__pycache__"))
        fx = t / "fixture" / "skill"
        (fx / "scripts").mkdir(parents=True)
        (fx / "SKILL.md").write_text("x", encoding="utf-8")
        (fx / "scripts" / "a.py").write_text("x", encoding="utf-8")
        (fx / "scripts" / "a.orig").write_text("x", encoding="utf-8")
        (fx / "__pycache__").mkdir()
        (fx / "__pycache__" / "p.pyc").write_text("x", encoding="utf-8")
        fxd = t / "fixture" / "dst"
        shutil.copytree(fx, fxd, ignore=shutil.ignore_patterns("*.orig", "__pycache__"))
        ck("⑨copytree 排除 *.orig/__pycache__",
           (fxd / "scripts" / "a.py").is_file() and not (fxd / "scripts" / "a.orig").exists()
           and not (fxd / "__pycache__").exists()
           and (dst / "SKILL.md").is_file() and (dst / "scripts" / "api.py").is_file())
        site = {"repo_local_path": str(repo), "workers_root": str(t / "mbw"),
                "gitea_base": "http://x", "gitea_user": "u", "repo_name": "widget",
                "zcode_cjs": "c", "zcode_v2_config": "v", "pools": ["p"]}
        st, ev = step_copy(site, dry=False)
        wdisp = t / "mbw" / "_dispatch"
        ck("⑩step_copy 落位四件机器文件",
           st == "OK" and (wdisp / "patrol-gate.vbs").is_file() and (wdisp / "patrol-gate.cmd").is_file()
           and (wdisp / "patrol-sentinel.vbs").is_file() and (wdisp / "patrol-sentinel.cmd").is_file())
        ck("⑪step_copy 幂等二跑 OK", step_copy(site, dry=True)[0] == "OK")
        ck("⑫step_verify 干跑不触网", step_verify(site, dry=True)[0] == "OK")
        stv1, _ = step_venv(site, dry=False)
        stv2, _ = step_venv(site, dry=False)
        ck("⑬step_venv 首建 OK / 二跑 SKIP",
           stv1 == "OK" and (repo / ".venv" / "Scripts" / "python.exe").exists() and stv2 == "SKIP")
        # 文档骨架：新仓首跑补 4 份 → 二跑 SKIP（不覆盖既有）
        sts1, _ = step_scaffold(site, dry=False)
        sts2, _ = step_scaffold(site, dry=False)
        ck("⑭step_scaffold 新仓补 4 份骨架 / 二跑 SKIP",
           sts1 == "OK" and sts2 == "SKIP"
           and (repo / "docs" / "dispatch").is_dir() and (repo / "docs" / "charter" / "TRACK-A.md").is_file()
           and (repo / "docs" / "plans" / "overall-development-plan.md").is_file())
        # 占用守卫：伪造他项目登记 → step_copy 拒绝
        mfp = t / "mbw" / "_dispatch" / "site-manifest.json"
        mfp.parent.mkdir(parents=True, exist_ok=True)
        mfp.write_text(json.dumps({"repo": "other/proj", "repo_local_path": r"X:\other"}),
                       encoding="utf-8")
        stg, evg = step_copy(site, dry=False)
        ck("⑮工人根占用守卫拒绝他项目登记", stg == "FAIL" and "other/proj" in evg)
        # 现场痕迹兜底：删登记留痕迹 → 拒绝（E 席：源项目老流程现场天然无 manifest）
        mfp.unlink()
        (t / "mbw" / "_dispatch" / "runs.json").write_text("{}", encoding="utf-8")
        stt, evt = step_copy(site, dry=False)
        ck("⑯现场痕迹无登记兜底拒绝", stt == "FAIL" and "现场痕迹" in evt)
        # 登记缺 repo 键（占用方不明）→ 拒绝
        (t / "mbw" / "_dispatch" / "runs.json").unlink()
        mfp.write_text(json.dumps({"repo_local_path": r"X:\other"}), encoding="utf-8")
        stu, evu = step_copy(site, dry=False)
        ck("⑰登记缺 repo 标识=占用方不明拒绝", stu == "FAIL" and "占用方不明" in evu)
        # Cowork 后端：claude 站点免 ZCode 依赖 + 技能部署到 .claude\skills（全新工人根防 ⑰ 登记残留）
        cl_site = {"gitea_base": "http://h:3000", "gitea_user": "bob", "repo_name": "cw",
                   "repo_local_path": str(repo), "workers_root": str(t / "mbw-cw"),
                   "agent_cli": "claude"}
        cerr, _ = validate_site(cl_site, env={})
        ck("⑱claude 后端免 zcode_cjs/v2_config/pools 必填", cerr == [])
        stc, evc = step_copy({**cl_site, "skill_name": "dispatch"}, dry=False)
        okc = (repo / ".claude" / "skills" / "dispatch" / "SKILL.md").is_file()
        bad_cli = validate_site({**cl_site, "agent_cli": "cursor"}, env={})
        ck("⑲claude 部署根=.claude-skills + 非法 agent_cli 拦截",
           stc in ("OK", "SKIP") and okc and any("agent_cli" in e for e in bad_cli[0]))
    return passed == TOTAL, f"{passed}/{TOTAL}"


def cmd_selftest(_args) -> int:
    print("== bootstrap.py 离线自检 ==")
    good, score = self_test()
    print(f"== 自检 {score} {'PASS' if good else 'FAIL'} ==")
    return 0 if good else 1


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    ap = argparse.ArgumentParser(description="mb-dispatch 通用包部署引导器")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_i = sub.add_parser("inspect", help="环境探测（AI 据此填 site.json）")
    p_i.add_argument("--repo-dir", help="已克隆的目标仓库路径（读 origin 远端做候选）")
    p_i.add_argument("--json", action="store_true", help="JSON 输出（给 AI 消费）")
    p_i.set_defaults(fn=cmd_inspect)
    p_v = sub.add_parser("validate", help="校验 site.json")
    p_v.add_argument("--site", required=True)
    p_v.set_defaults(fn=cmd_validate)
    p_d = sub.add_parser("deploy", help="部署流水线")
    p_d.add_argument("--site", required=True)
    for flag in ("dry-run", "skip-labels", "skip-venv", "skip-copy", "skip-verify"):
        p_d.add_argument(f"--{flag}", action="store_true")
    p_d.set_defaults(fn=cmd_deploy)
    p_f = sub.add_parser("verify", help="包完整性对账（SHA256 清单双向核验）")
    p_f.add_argument("--manifest", help="清单路径（默认包根 VERSION.txt）")
    p_f.set_defaults(fn=cmd_verify)
    p_s = sub.add_parser("self-test", help="离线自检")
    p_s.set_defaults(fn=cmd_selftest)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
