# -*- coding: utf-8 -*-
r"""anyinit.py — mb-dispatch-any 用户级技能的项目自适应初始化器（ZCode 本机通用）。

本技能装在 ~/.agents/skills/mb-dispatch-any/（用户级，所有 ZCode 会话可见）。
在**任意项目仓库**的会话里激活时，本脚本从当前仓库自动推导全部环境配置并落
该项目的独立调度现场——零访谈、零手工 site.json：

  当前仓库 git remote ──▶ Gitea 地址/属主/仓库名（http(s) 与 git@ 形态；
                          ssh://git://file:// 与本地盘符路径显式拒绝）
  ~/mbw/<project>-<hash> ──▶ 该项目专属短工人根（自动多项目隔离；
                          同根 ensure 有锁，并发激活不互踩）
  ~/.zcode/v2/config.json provider 段 ──▶ 供应商池名册（全部池；类型校验）
  pkg/ 内置纯净快照 ──▶ adapt.py 适配出该项目专属脚本（落工人根 skill/ 目录 +
                          machine-ops 一并适配；_dispatch 巡检四件套取自**适配后**
                          的产物——绝不落源项目路径；staged 模式连坐改写内层
                          SKILL.md 的 venv/技能路径为工人根形态）

用法（在项目仓库根或子目录运行，任意 Python ≥3.10）：
  python anyinit.py ensure          # 幂等初始化/校验现场（validate 硬错即拒，rc=1）
  python anyinit.py status          # 只看现场状态不改动
  python anyinit.py --self-test     # 离线自检（临时目录 + 不可路由假 TLD，不触真网）

安全：凭据只经 git credential fill 内存使用（同 mb-dispatch 全家约定）；
本脚本绝不写入 ~/.zcode；工人根使用短路径 ~/mbw，永不触碰 C:\Github\mb-workers
（源项目现场）与任何仓库的工作树（docs 骨架除外——按文件族只补缺）。
注意：工人根 skill\ 目录是生成物——每次 ensure 整树重铺（秒级），手改会丢。
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent
PKG = SKILL_DIR / "pkg"
MB_HOME = Path.home() / ".mb-dispatch"
WORKERS_HOME = Path.home() / "mbw"
MACHINE_OVERRIDES = Path.home() / ".mb-dispatch.json"   # 机器级默认覆盖（仓库层 .mb-dispatch.json 优先）
SOURCE_REPO = "s3d-e3d-modelbridge"          # 源项目（有原生部署，用户级技能拒绝接管）
ENSURE_LOCK_STALE_SEC = 600                  # 锁超时视为陈锁可抢（进程崩溃残留）

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", **kw)


# ---------- 项目上下文推导 ----------
def repo_root(start: Path | None = None) -> Path | None:
    p = (start or Path.cwd()).resolve()
    for cand in [p, *p.parents]:
        if (cand / ".git").exists():
            return cand
    return None


_RE_REMOTE = re.compile(
    r"^(?:(?:https?://)?([^/@:\s]+)@)?(?:https?://)?([^/:@\s]+)(?::(\d+))?[:/](.+?)(?:\.git)?/?$",
    re.IGNORECASE)
_SCHEME_BAD = re.compile(r"^(ssh|git|file|ftp|ftps|sftp)://", re.IGNORECASE)
_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")


def parse_remote(url: str) -> dict:
    """http(s)://[user@]host[:port]/owner/repo.git 与 git@host[:port]:owner/repo.git。
    ssh://git://file:// 协议与本地盘符路径显式拒绝（按 host 形态，防静默废配置）。"""
    url = url.strip()
    if not url:
        return {}
    if _SCHEME_BAD.match(url):
        return {}
    if _DRIVE.match(url) or url.startswith("\\\\") or url.startswith("/"):
        return {}
    m = _RE_REMOTE.match(url)
    if not m:
        return {}
    user, host, port, path = m.group(1) or "", m.group(2), m.group(3) or "", m.group(4)
    parts = [x for x in path.split("/") if x]
    if len(parts) < 2:
        return {}
    owner, name = parts[-2], parts[-1]
    host = host.lower()   # 大小写归一：G.IO 与 g.io 同一主机不落两个工人根（M 席 P3）
    scheme = "https" if url[:8].lower() == "https://" else "http"
    base = f"{scheme}://{host}" + (f":{port}" if port else "")
    return {"user": user or owner, "host": host + (f":{port}" if port else ""),
            "base": base, "owner": owner, "repo": name}


def find_zcode_cjs() -> str:
    cands = []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        cands.append(str(Path(local) / "Programs" / "ZCode" / "resources" / "glm" / "zcode.cjs"))
    cands += [r"C:\Program Files\ZCode\resources\glm\zcode.cjs",
              str(Path.home() / "AppData" / "Local" / "Programs" / "ZCode" / "resources" / "glm" / "zcode.cjs")]
    return next((c for c in cands if Path(c).is_file()), "")


def read_pools(v2: Path) -> list[str]:
    try:
        data = json.loads(v2.read_text(encoding="utf-8"))
        provs = data.get("provider") or data.get("providers") or {}
        return sorted({k.split("builtin:")[-1] for k in provs if isinstance(k, str)})
    except Exception:  # noqa: BLE001
        return []


def worker_root(rem: dict) -> Path:
    """Return a short, stable, project-isolated Windows worktree root."""
    raw = f"{rem['owner']}-{rem['repo']}"
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", raw).strip("-_").lower() or "project"
    digest = hashlib.sha256(f"{rem['host']}/{rem['owner']}/{rem['repo']}".encode("utf-8")).hexdigest()[:8]
    return WORKERS_HOME / f"{slug[:24]}-{digest}"


def _as_list(v) -> list | None:
    """覆盖值必须是数组；其它类型视为坏覆盖（None=类型不符，调用方 warn 后忽略）。"""
    return v if isinstance(v, list) else None


def derive_site(root: Path) -> dict:
    r = run(["git", "-C", str(root), "remote", "get-url", "origin"])
    if r.returncode != 0 or not r.stdout.strip():
        raise SystemExit(f"[anyinit] 仓库 {root} 无 origin 远端——调度体系需要 Gitea 远端；"
                         "请先 git remote add origin <你的Gitea仓库URL>（http(s) 或 git@ 形态；"
                         "本地路径/ssh:// 不支持）")
    raw = r.stdout.strip()
    rem = parse_remote(raw)
    if not rem:
        raise SystemExit(f"[anyinit] 无法解析远端 URL: {raw!r}——支持 http(s)://[user@]host[:port]/"
                         "owner/repo 与 git@host[:port]:owner/repo 形态；ssh:///file:///本地盘符路径"
                         "被拒绝（Gitea API 需要 http 端点）")
    if re.search(r"@\S+:\d+:", raw):
        print("[anyinit][warn] 远端形如 git@host:端口:owner/repo——SCP 语法无端口位，"
              "git 实际 clone 会失败；若确需端口请用 ssh:// 或 http(s):// 形态")
    v2 = Path.home() / ".zcode" / "v2" / "config.json"
    zc = find_zcode_cjs()
    workers = worker_root(rem)
    # 覆盖配置两层（键同名时**仓库层赢**）：机器默认 ~/.mb-dispatch.json ← 仓库 .mb-dispatch.json。
    # 支持键：pools / pools_flash / product_labels / model_flash / model_strong / project_label。
    def _read_ov(path: Path, tag: str) -> dict:
        if not path.is_file():
            return {}
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except Exception:  # noqa: BLE001
            print(f"[anyinit][warn] {tag} {path} 损坏——忽略该层覆盖")
            return {}
    machine = _read_ov(MACHINE_OVERRIDES, "机器默认层")
    ov = {**machine, **_read_ov(root / ".mb-dispatch.json", "仓库层")}
    pools_ov = _as_list(ov.get("pools"))
    if "pools" in ov and pools_ov is None:
        print("[anyinit][warn] 覆盖配置的 pools 必须是数组——忽略该覆盖")
    labels_ov = _as_list(ov.get("product_labels"))
    if "product_labels" in ov and labels_ov is None:
        print("[anyinit][warn] 覆盖配置的 product_labels 必须是数组——忽略该覆盖")
    site = {
        "agent_cli": "zcode",
        "local_pools": True,   # 本机自用：池键就是本机 v2 config 的键（可能含 UUID），不中性化
        "staged_skill": True,  # 用户级 staged 部署：内层 SKILL.md 的 venv/技能路径连坐改写
        "skill_name": "mb-dispatch",
        "project_label": str(ov.get("project_label") or rem["repo"]),
        "gitea_base": rem["base"],
        "gitea_host": rem["host"],
        "gitea_user": rem["owner"],
        "repo_name": rem["repo"],
        "repo_local_path": str(root),
        "workers_root": str(workers),
        "zcode_cjs": zc,
        "zcode_v2_config": str(v2),
        "pools": pools_ov if pools_ov is not None else read_pools(v2),
        "product_labels": labels_ov or [],
    }
    # pools_flash：Flash 泳道独立名册（如 Flash 走 opencodego、强模型走 GLM 三池）
    pools_flash_ov = _as_list(ov.get("pools_flash"))
    if "pools_flash" in ov and pools_flash_ov is None:
        print("[anyinit][warn] 覆盖配置的 pools_flash 必须是数组——忽略该覆盖")
    if pools_flash_ov is not None:
        site["pools_flash"] = pools_flash_ov
    if ov.get("model_flash"):
        site["model_flash"] = ov["model_flash"]
    if ov.get("model_strong"):
        site["model_strong"] = ov["model_strong"]
    if ov.get("flash_fallback_model"):
        site["flash_fallback_model"] = ov["flash_fallback_model"]
    return site


# ---------- 并发锁 ----------
class _EnsureLock:
    """工人根级 ensure 互斥锁（O_CREAT|O_EXCL）；陈锁（>10min）可抢。"""

    def __init__(self, disp: Path):
        self.path = disp / ".ensure.lock"
        self.fd = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if self.path.exists() and time.time() - self.path.stat().st_mtime > ENSURE_LOCK_STALE_SEC:
                self.path.unlink(missing_ok=True)   # 陈锁（进程崩溃残留）可抢
            self.fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(self.fd, str(os.getpid()).encode())
            return True
        except FileExistsError:
            return False
        except PermissionError:
            # 陈锁但原主进程仍持 fd（如持锁休眠>10min 唤醒竞争）——删不掉，视为他方持有
            return False

    def release(self) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        try:
            # pid 比对：陈锁被抢后原主不得误删新主的锁（L 席 P3-7）
            if self.path.read_text(encoding="utf-8", errors="replace").strip() == str(os.getpid()):
                self.path.unlink(missing_ok=True)
        except OSError:
            pass


# ---------- 现场落位（幂等；硬错即拒） ----------
def ensure(site: dict) -> int:
    root = Path(site["repo_local_path"])
    workers = Path(site["workers_root"])
    disp = workers / "_dispatch"
    manifest = disp / "site-manifest.json"
    sig = f"{site['gitea_user']}/{site['repo_name']}"

    if site["repo_name"] == SOURCE_REPO:
        print(f"[anyinit] 这是源项目 {sig}——它有仓库内原生部署（.agents/skills/mb-dispatch），"
              "在该仓库请直接用原生技能；用户级技能不接管，防双现场。")
        return 2

    # 0) 先过 validate（硬错即拒，不动现场）——复用包内 bootstrap 的机器校验
    sys.path.insert(0, str(PKG))
    try:
        import bootstrap
        errs, warns = bootstrap.validate_site(site)
        for e in errs:
            print(f"  [ERR ] {e}")
        for w in warns:
            print(f"  [WARN] {w}")
        if errs:
            print("[anyinit] ✗ site 未过校验——现场未改动；修好上述问题（如装 ZCode/补 v2 config"
                  "或在 .mb-dispatch.json 用 pools 覆盖）后重跑。")
            return 1
    finally:
        sys.path.remove(str(PKG))

    # 0.5) 并发锁：同工人根双会话同时激活时后来者明确让路
    lock = _EnsureLock(disp)
    if not lock.acquire():
        print(f"[anyinit] 另一 ensure 正在本工人根运行（并发激活）——稍候几秒重跑即可，现场不会损坏；"
              f"若持续失败请人工核查锁 {lock.path} 是否可删（原主长眠/ACL 异常时删后重跑）。")
        return 1
    try:
        # 1) 干净重铺 staging：技能树 + machine-ops 一并进适配树（iter_targets 扫两目录）
        stage_skill = workers / "skill" / "mb-dispatch"
        stage_mops = workers / "skill" / "machine-ops"
        if stage_skill.exists():
            shutil.rmtree(stage_skill)
        if stage_mops.exists():
            shutil.rmtree(stage_mops)
        shutil.copytree(PKG / "mb-dispatch", stage_skill,
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(PKG / "machine-ops", stage_mops)
        disp.mkdir(parents=True, exist_ok=True)

        # 2) 适配（复用包内 adapt.py 全套规则；staged 模式连坐改写内层 SKILL.md 命令形态）
        site_file = workers / "site.json"
        site_file.write_text(json.dumps(site, ensure_ascii=False, indent=2), encoding="utf-8")
        r = run([sys.executable, str(PKG / "adapt.py"), "--site", str(site_file),
                 "--root", str(workers / "skill")])
        print(r.stdout.strip())
        if r.returncode != 0:
            print("  [adapt stderr]", (r.stderr or "").strip()[:400])
            with contextlib.suppress(OSError):
                manifest.unlink(missing_ok=True)   # 旧登记随失败作废，防"声称就绪"的半损现场
            print("[anyinit] ✗ 适配失败——已作废旧占用登记；修正后重跑即自愈。")
            return 1
        r2 = run([sys.executable, str(PKG / "adapt.py"), "--scan", "--site", str(site_file),
                  "--root", str(workers / "skill")])
        print(r2.stdout.strip())
        if r2.returncode != 0:
            with contextlib.suppress(OSError):
                manifest.unlink(missing_ok=True)
            return 1

        # 3) _dispatch 巡检四件套取自**适配后**的产物（审查 H/I/J P0：原版直拷会落
        #    源项目路径，注册节拍器即打源现场）；注册脚本任务名掺仓库名（多项目不互覆）
        for src, dst in ((stage_mops / "patrol-gate.vbs", disp / "patrol-gate.vbs"),
                         (stage_mops / "patrol-gate.cmd", disp / "patrol-gate.cmd"),
                         (stage_skill / "ops" / "patrol-sentinel.vbs", disp / "patrol-sentinel.vbs"),
                         (stage_skill / "ops" / "patrol-sentinel.cmd", disp / "patrol-sentinel.cmd")):
            shutil.copy2(src, dst)
        # 任务名与心跳标记**解耦**（审查 L P0-2）：_dispatch 的 cmd/vbs 一字不改——
        # 心跳标记 ==== mb-patrol-gate round ==== 是 huddata/patrol ROUND_MARK 的
        # 解析契约（改了=判活恒 none=哨兵恒红）；只有 ps1 的任务名掺仓库名
        # （裸 token 全替换——TaskName/输出行/注释三处一致，多项目注册不互覆）。
        ps1 = stage_skill / "ops" / "register-patrol-sentinel-task.ps1"
        if ps1.is_file():
            t = ps1.read_text(encoding="utf-8", errors="replace")
            ps1.write_text(t.replace("mb-patrol-sentinel", f"{site['repo_name']}-patrol-sentinel"),
                           encoding="utf-8", newline="")

        # 4.5) HUD 多开预置：staged 项目默认**自由悬浮**（docked=false，不跟对话切换——
        #      多项目双 HUD 各摆半屏；已有用户偏好不覆盖；🧲 可随时切回停靠且被记住）
        hud_pref = disp / "hud-pref.json"
        if not hud_pref.exists():
            hud_pref.write_text(json.dumps({"docked": False}), encoding="utf-8")
            print("  [anyinit] HUD 预置自由悬浮（🧲 可切停靠；拖到哪边重启记哪边）")

        # 5) 清理 staging 内 .orig（每次整树重铺、无需重放基准；防源机标识随树外发）
        n_orig = 0
        for f in (workers / "skill").rglob("*.orig"):
            f.unlink()
            n_orig += 1
        if n_orig:
            print(f"  [anyinit] 已清理 staging 内 {n_orig} 个 .orig 备份")

        # 6) 孤儿现场提示：同一仓库换过 remote/改名后，旧现场静默残留
        scan_roots = (WORKERS_HOME, MB_HOME / "workers")
        for scan_root in dict.fromkeys(scan_roots):
            for other in scan_root.iterdir() if scan_root.is_dir() else []:
                om = other / "_dispatch" / "site-manifest.json"
                if other == workers or not om.is_file():
                    continue
                try:
                    prev = json.loads(om.read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001
                    continue
                if prev.get("repo_local_path") == str(root):
                    print(f"  [anyinit][warn] 检测到本仓库的旧现场 {other}（登记为 {prev.get('repo')}）"
                          "——换过 remote 后的孤儿现场，确认无用可整目录删除")

        # 7) 复用包内 bootstrap：标签 + 文档骨架（validate 已在步 0 过——此处只做动作）
        try:
            stl, evl = bootstrap.step_labels(site, dry=False)
            print(f"  [{stl}] Gitea 标签：{evl}")
        except Exception as exc:  # noqa: BLE001 — 标签失败不阻断（WARN 口径），下次 ensure 自愈
            print(f"  [WARN] Gitea 标签：{type(exc).__name__}——可重跑自愈")
        stsc, evsc = bootstrap.step_scaffold(site, dry=False)
        print(f"  [{stsc}] 文档骨架：{evsc}")

        # 8) 占用登记放最后（审查 L P3-8：全步骤成功才登记——尾步失败不会留下
        #    "已登记但半损"的现场；失败路径由 validate/adapt 分支各自拒绝）
        manifest.write_text(json.dumps({
            "repo": sig, "gitea_base": site["gitea_base"],
            "repo_local_path": str(root), "skill_name": "mb-dispatch",
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "tool": "mb-dispatch-any(user-level)"}, ensure_ascii=False, indent=2),
            encoding="utf-8")
    except (OSError, shutil.Error) as exc:
        with contextlib.suppress(OSError):
            manifest.unlink(missing_ok=True)   # 中途崩作废旧登记——防半损现场"声称就绪"（O 席 P2；suppress 防占用时二次抛，Q 席 P3）
        print(f"[anyinit] 现场落位失败（{type(exc).__name__}: {exc}）——若与并发 ensure 撞车，"
              "稍候重跑即自愈（已作废旧占用登记）。")
        return 1
    finally:
        lock.release()

    print("== 现场就绪 ==")
    print(f"  项目：{sig}（{site['gitea_base']}）")
    print(f"  工人根：{workers}（skill\\ 为生成物，每次 ensure 重铺——手改会丢）")
    print(f"  脚本：{workers / 'skill' / 'mb-dispatch' / 'scripts'}")
    print(f"  激活：ZCode 本仓库会话说「激活调度席」→ 按 {workers / 'skill' / 'mb-dispatch' / 'SKILL.md'} 执行")
    print(f"  巡检任务名：{site['repo_name']}-patrol-gate / {site['repo_name']}-patrol-sentinel（patrol 排障文案里的 mb-patrol-* 为历史名，按本行查询）")
    return 0


# ---------- 离线自检 ----------
def self_test() -> tuple[bool, str]:
    passed = 0
    TOTAL = 18

    sys.path.insert(0, str(PKG))
    try:
        import bootstrap as bootstrap_module
    finally:
        sys.path.remove(str(PKG))
    original_step_labels = bootstrap_module.step_labels
    bootstrap_module.step_labels = lambda _site, dry=False: ("SKIP", "self-test offline")

    def ck(name, cond):
        nonlocal passed
        passed += 1 if cond else 0
        print(f"  [{'PASS' if cond else 'FAIL'}] {name}")

    # 远端解析矩阵（含新增拒绝形态）
    ck("①远端解析：http 带用户带端口",
       parse_remote("http://bob@10.0.0.9:3000/team/widget.git")
       == {"user": "bob", "host": "10.0.0.9:3000", "base": "http://10.0.0.9:3000",
           "owner": "team", "repo": "widget"})
    ck("②远端解析：ssh 形态 + https 大小写归一",
       parse_remote("git@g.corp:acme/svc.git")["base"] == "http://g.corp"
       and parse_remote("HTTPS://g.io/x/y")["base"] == "https://g.io")
    ck("③坏远端拒绝：ssh:// file:// 盘符路径 非法串",
       parse_remote("ssh://git@h/o/r.git") == {} and parse_remote("file:///C:/x.git") == {}
       and parse_remote("D:/labs/xy.git") == {} and parse_remote("not-a-url") == {}
       and parse_remote("https://g.io/onlyone") == {})
    with tempfile.TemporaryDirectory(dir="C:\\") as td:
        t = Path(td)
        for name in ("projA", "projB"):
            d = t / name
            (d / "sub").mkdir(parents=True)
            run(["git", "-C", str(d), "init", "-q"])
            run(["git", "-C", str(d), "remote", "add", "origin",
                 f"https://bob@selftest.invalid:9/{'team' if name == 'projA' else 'bob'}/{name}.git"])
        ck("④仓库根上溯（子目录里真的找到 .git）", repo_root(t / "projA" / "sub") == t / "projA")
        global MB_HOME, WORKERS_HOME, MACHINE_OVERRIDES
        old_home = MB_HOME
        old_workers_home = WORKERS_HOME
        old_machine_overrides = MACHINE_OVERRIDES
        MB_HOME = t / "mbhome"
        WORKERS_HOME = t / "mbw"
        MACHINE_OVERRIDES = t / "machine-default.json"
        try:
            site_a, site_b = derive_site(t / "projA"), derive_site(t / "projB")
            rcA = ensure(site_a)
            rcB = ensure(site_b)
            wa, wb = Path(site_a["workers_root"]), Path(site_b["workers_root"])
            gate_a = (wa / "_dispatch" / "patrol-gate.cmd").read_text(encoding="utf-8")
            gate_b = (wb / "_dispatch" / "patrol-gate.cmd").read_text(encoding="utf-8")
            ck("⑤短工人根隔离落位（各指各仓 + validate 前置通过）",
               rcA == 0 and rcB == 0
               and wa.parent == WORKERS_HOME and wb.parent == WORKERS_HOME and wa != wb
               and 'REPO = "team/projA"' in (wa / "skill" / "mb-dispatch" / "scripts" / "api.py").read_text(encoding="utf-8")
               and (wa / "_dispatch" / "site-manifest.json").is_file())
            ck("⑥P0 修复：_dispatch 巡检件=精确可执行形态（无拼接/无 venv/无源路径）",
               ("python " + str(wa / "skill" / "mb-dispatch" / "scripts") + "\\patrol.py") in gate_a
               and ".venv" not in gate_a and "C:\\Github" not in gate_a
               and str(t / "projA") + str(wa) not in gate_a   # 防仓库前缀+工人根拼接
               and ".venv" not in gate_b and "C:\\Github" not in gate_b
               and ("python " + str(wb / "skill" / "mb-dispatch" / "scripts") + "\\patrol.py") in gate_b)
            ps1_a = (wa / "skill" / "mb-dispatch" / "ops" / "register-patrol-sentinel-task.ps1").read_text(encoding="utf-8")
            ck("⑦任务名与心跳标记解耦（ps1 掺仓库名；cmd 心跳标记原样=解析契约不破）",
               "projA-patrol-sentinel" in ps1_a and "mb-patrol-sentinel" not in ps1_a
               and "mb-patrol-gate round" in gate_a
               and "projA-patrol-gate round" not in gate_a)
            ck("⑧staged 改写：内层 SKILL.md 命令=裸 python + 工人根脚本路径",
               (lambda s: "<仓库根>/.venv" not in s and ".agents/skills/mb-dispatch/scripts" not in s
                and "python board" not in s and str(wa / "skill" / "mb-dispatch" / "scripts").replace("\\", "/") in s)
               ((wa / "skill" / "mb-dispatch" / "SKILL.md").read_text(encoding="utf-8")))
            ck("⑨.orig 清零（staging 无备份残留）",
               not list((wa / "skill").rglob("*.orig")))
            ck("⑩幂等 ensure 二跑仍 0（重铺自愈 + 锁正常释放）", ensure(derive_site(t / "projA")) == 0)
            # validate 硬错阻断：坏覆盖不落现场
            bad_dir = t / "projBad"
            bad_dir.mkdir()
            run(["git", "-C", str(bad_dir), "init", "-q"])
            run(["git", "-C", str(bad_dir), "remote", "add", "origin",
                 "https://bob@selftest.invalid:9/team/projBad.git"])
            (bad_dir / ".mb-dispatch.json").write_text('{"pools": "abcdef"}', encoding="utf-8")
            bad_site = derive_site(bad_dir)
            rc_bad = ensure(bad_site)
            qs_bad = (Path(bad_site["workers_root"]) / "skill" / "mb-dispatch"
                      / "scripts" / "quota_state.py").read_text(encoding="utf-8")
            ck("⑪坏覆盖类型（pools 字符串）warn 忽略→默认池整装落位",
               rc_bad == 0 and "abcdef" not in qs_bad and '"a",' not in qs_bad.split("GLM_POOLS")[1][:200]
               and (Path(bad_site["workers_root"]) / "_dispatch" / "site-manifest.json").is_file())
            # 并发锁：手工持锁再 ensure → 让路 rc=1
            lk = _EnsureLock(wa / "_dispatch")
            ok_lock = lk.acquire()
            rc_locked = ensure(derive_site(t / "projA"))
            lk.release()
            ck("⑫并发锁：他方持锁时明确让路", ok_lock and rc_locked == 1)
            docs = t / "projA" / "docs"
            ck("⑬文档骨架只补缺（projA 得到章程族）", (docs / "charter" / "TRACK-A.md").is_file())
            # ⑭ 源仓守卫真锚：构造源仓名 site（假路径，守卫在 validate/落盘之前——零副作用）
            src_site = {**derive_site(t / "projA"), "repo_name": SOURCE_REPO}
            ck("⑭源仓守卫：repo_name 命中即拒 rc=2（先于一切落盘）", ensure(src_site) == 2)
            # ⑮ 两层覆盖合并：机器默认层 ← 仓库层优先（deepseek 等模型切换的载体机制）
            old_mo = MACHINE_OVERRIDES
            MACHINE_OVERRIDES = t / "machine.json"
            MACHINE_OVERRIDES.write_text(json.dumps(
                {"model_flash": "glm-5.3-flash", "pools": ["bigmodel-coding-plan"]}), encoding="utf-8")
            (t / "projA" / ".mb-dispatch.json").write_text(
                json.dumps({"model_flash": "deepseek-v4.1-flash"}), encoding="utf-8")
            site_m = derive_site(t / "projA")
            MACHINE_OVERRIDES = old_mo
            ck("⑮两层覆盖合并（机器默认层兜底，仓库层同名键胜出）",
               site_m["model_flash"] == "deepseek-v4.1-flash"
               and site_m["pools"] == ["bigmodel-coding-plan"])
            hp = wa / "_dispatch" / "hud-pref.json"
            pref_seeded = json.loads(hp.read_text(encoding="utf-8")).get("docked") is False
            hp.write_text(json.dumps({"docked": True, "mode": "top"}), encoding="utf-8")  # 模拟用户偏好
            ensure(derive_site(t / "projA"))   # 重跑 ensure：既有偏好不得被覆盖
            kept = json.loads(hp.read_text(encoding="utf-8"))
            ck("⑯HUD 多开预置：首跑 seed docked=false；既有偏好 ensure 不覆盖",
               pref_seeded and kept == {"docked": True, "mode": "top"})
            # ⑰ stop/start：stop 幂等（停无运行件的现场 rc=0 + flag 落盘 + start 侧清 flag 路径存在）
            rc_stop = cmd_stop(derive_site(t / "projA"), kill_workers=False)
            flag = wa / "_dispatch" / "stopped.flag"
            ck("⑰stop 幂等落 flag（无 HUD/无任务也 rc=0）", rc_stop == 0 and flag.is_file())
            flag.unlink()
        finally:
            MB_HOME = old_home
            WORKERS_HOME = old_workers_home
            MACHINE_OVERRIDES = old_machine_overrides
            bootstrap_module.step_labels = original_step_labels
    return passed == TOTAL, f"{passed}/{TOTAL}"


# ---------- 运行件管理：stop / start（幂等，只动运行件不碰账本） ----------
def _runtime_procs(site: dict) -> list[dict]:
    """本项目运行件盘点：HUD（按本项目 hud.py 路径匹配）+ 在跑工人（runs.json status=running）。"""
    out = []
    hud_path = (Path(site["workers_root"]) / "skill" / "mb-dispatch" / "scripts" / "hud.py")
    probe = hud_path.as_posix().lower()          # 统一正斜杠小写作匹配基准
    r = run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" "
             "| ForEach-Object { \"$($_.ProcessId)|$($_.CommandLine)\" }"])
    for ln in (r.stdout or "").splitlines():
        p = ln.strip().partition("|")
        cmdl = (p[2] or "").lower().replace("\\", "/")
        if p[0].isdigit() and probe in cmdl:
            out.append({"kind": "hud", "pid": int(p[0]), "name": "HUD"})
    try:
        runs = json.loads((Path(site["workers_root"]) / "_dispatch" / "runs.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        runs = {}
    for k, v in runs.items():
        if v.get("status") == "running":
            out.append({"kind": "worker", "pid": v.get("pid"), "name": f"工人 #{k}", "entry": k})
    return out


def _schtask_names(site: dict) -> list[str]:
    return [f"{site['repo_name']}-patrol-gate", f"{site['repo_name']}-patrol-sentinel"]


def _schtask_exists(name: str) -> bool:
    return run(["schtasks", "/Query", "/TN", name]).returncode == 0


def cmd_stop(site: dict, kill_workers: bool) -> int:
    workers = Path(site["workers_root"])
    procs = _runtime_procs(site)
    stopped = []
    for pr in procs:
        if pr["kind"] == "hud":
            run(["taskkill", "/F", "/PID", str(pr["pid"])], timeout=15)
            stopped.append(pr["name"])
        elif pr["kind"] == "worker" and kill_workers:
            run(["taskkill", "/F", "/PID", str(pr["pid"])], timeout=15)
            stopped.append(pr["name"])
    disabled = []
    for tn in _schtask_names(site):
        if _schtask_exists(tn):
            run(["schtasks", "/Change", "/TN", tn, "/DISABLE"])
            disabled.append(tn)
    # 停机标记（gate 恢复判断用；不动 runs/manifest 等账本）
    (workers / "_dispatch" / "stopped.flag").write_text(
        time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
    alive_w = [p["name"] for p in procs if p["kind"] == "worker"]
    print(f"[stop] 已停：{stopped or '（无 HUD 在跑）'}；节拍器已禁用：{disabled or '（未注册）'}")
    if alive_w and not kill_workers:
        print(f"[stop] ⚠ 在跑工人 {alive_w} 未动（默认不杀——丢进度；确认要停加 --kill-workers；"
              "或等其完工 push 后自行结束）")
    print("[stop] 看板/工单/账本全部保留；恢复=start（或说「激活调度席」重跑 ensure 亦可）")
    return 0


def cmd_start(site: dict) -> int:
    workers = Path(site["workers_root"])
    if not (workers / "skill" / "mb-dispatch" / "scripts" / "hud.py").is_file():
        print("[start] 现场不存在——先跑 ensure 初始化。")
        return 1
    enabled = []
    for tn in _schtask_names(site):
        if _schtask_exists(tn):
            run(["schtasks", "/Change", "/TN", tn, "/ENABLE"])
            enabled.append(tn)
    # HUD：按 pref 记忆模式拉起（pythonw 无窗；解释器取 sys.executable 同族）
    pyw = Path(sys.executable).with_name("pythonw.exe")
    if not pyw.is_file():
        pyw = Path(sys.executable)  # 无 pythonw 的环境退化为控制台版（罕见）
    hud = workers / "skill" / "mb-dispatch" / "scripts" / "hud.py"
    if not any(p["kind"] == "hud" for p in _runtime_procs(site)):  # 只看 HUD（工人不算）
        subprocess.Popen([str(pyw), str(hud)], cwd=str(hud.parent),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        print(f"[start] HUD 已拉起（{hud}）")
    else:
        print("[start] HUD 已在跑——不双开")
    (workers / "_dispatch" / "stopped.flag").unlink(missing_ok=True)
    print(f"[start] 节拍器已启用：{enabled or '（未注册——无人值守才需要，见 SKILL.md 第 5 步）'}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="mb-dispatch-any 项目自适应初始化器")
    ap.add_argument("cmd", nargs="?", choices=("ensure", "status", "stop", "start"),
                    help="ensure=初始化/校验现场；status=只读状态；stop=停运行件（保账本）；start=恢复运行")
    ap.add_argument("--kill-workers", action="store_true",
                    help="stop 时连在跑工人会话一起杀（默认不杀——丢进度，确认才用）")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        print("== anyinit.py 离线自检 ==")
        good, score = self_test()
        print(f"== 自检 {score} {'PASS' if good else 'FAIL'} ==")
        return 0 if good else 1
    root = repo_root()
    if root is None:
        print("[anyinit] 当前目录不在任何 git 仓库里——请在项目仓库（或其子目录）运行。")
        return 1
    site = derive_site(root)
    if args.cmd == "status":
        w = Path(site["workers_root"])
        mf = w / "_dispatch" / "site-manifest.json"
        print(json.dumps({**site, "现场存在": mf.is_file(), "工人根": str(w)},
                         ensure_ascii=False, indent=2))
        if site["repo_name"] == SOURCE_REPO:
            print("[anyinit] 这是源项目仓库——ensure 会拒绝接管（该仓用原生技能），status 仅展示推导。")
        return 0
    if args.cmd in ("stop", "start"):
        if site["repo_name"] == SOURCE_REPO:
            print("[anyinit] 源项目仓库不接管（stop/start 请用原生部署自己的流程）。")
            return 2
        if not (Path(site["workers_root"]) / "_dispatch" / "site-manifest.json").is_file():
            print(f"[anyinit] 该项目尚未初始化（无现场）——先跑 ensure。")
            return 1
        return cmd_stop(site, args.kill_workers) if args.cmd == "stop" else cmd_start(site)
    return ensure(site)


if __name__ == "__main__":
    raise SystemExit(main())
