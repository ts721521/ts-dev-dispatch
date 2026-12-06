# -*- coding: utf-8 -*-
r"""anyinit.py — Codex 用户级技能的项目自适应初始化器。

本技能装在 ~/.agents/skills/ts-dev-dispatch/（用户级，Codex 会话可见）。
在**任意项目仓库**的会话里激活时，本脚本从当前仓库自动推导全部环境配置并落
该项目的独立调度现场——零访谈、零手工 site.json：

  当前仓库 git remote ──▶ Gitea 地址/属主/仓库名（http(s) 与 git@ 形态；
                          ssh://git://file:// 与本地盘符路径显式拒绝）
  ~/mcw/<project>-<hash> ──▶ Codex 专属短工人根（自动多项目隔离；
                          同根 ensure 有锁，并发激活不互踩）
  ~/.codex/dispatch.json ──▶ 全局 Codex 模型配置（派单时读取）
  pkg/ 内置纯净快照 ──▶ adapt.py 适配出该项目专属脚本（落工人根 skill/ 目录 +
                          machine-ops 一并适配；_dispatch 巡检四件套取自**适配后**
                          的产物——绝不落源项目路径；staged 模式连坐改写内层
                          SKILL.md 的 venv/技能路径为工人根形态）

用法（在项目仓库根或子目录运行，任意 Python ≥3.10）：
  python anyinit.py ensure          # 幂等初始化/校验现场（validate 硬错即拒，rc=1）
  python anyinit.py status          # 只看现场状态不改动
  python anyinit.py --self-test     # 离线自检（临时目录 + 不可路由假 TLD，不触真网）

安全：凭据只经 git credential fill 内存使用（同 mb-dispatch 全家约定）；
工人根使用短路径 ~/mcw，永不触碰 C:\Github\mb-workers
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
import signal
import subprocess
import sys
import time
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent
PKG = SKILL_DIR / "pkg"
MB_HOME = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))) / "dispatch"
WORKERS_HOME = Path.home() / "mcw"
MACHINE_OVERRIDES = MB_HOME / "site.json"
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


def worker_root(rem: dict) -> Path:
    """Return a short, stable, project-isolated Windows worktree root."""
    raw = f"{rem['owner']}-{rem['repo']}"
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", raw).strip("-_").lower() or "project"
    digest = hashlib.sha256(f"{rem['host']}/{rem['owner']}/{rem['repo']}".encode("utf-8")).hexdigest()[:8]
    return WORKERS_HOME / f"{slug[:24]}-{digest}"


def _as_list(v) -> list | None:
    """覆盖值必须是数组；其它类型视为坏覆盖（None=类型不符，调用方 warn 后忽略）。"""
    return v if isinstance(v, list) else None


def _local_repo_slug(root: Path) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", root.name).strip("-._")
    if not cleaned or not cleaned[0].isalnum():
        cleaned = f"repo-{cleaned or 'local'}"
    return cleaned[:30]


def derive_site(root: Path, *, allow_local: bool = True) -> dict:
    r = run(["git", "-C", str(root), "remote", "get-url", "origin"])
    raw = r.stdout.strip() if r.returncode == 0 else ""
    rem = parse_remote(raw) if raw else {}
    local_only = False
    if not rem:
        if not allow_local:
            if not raw:
                raise SystemExit(
                    f"[anyinit] 仓库 {root} 无 origin 远端——远端工单模式需要 Gitea 远端；"
                    "请先 git remote add origin <Gitea仓库URL>，或改用本地任务卡模式。"
                )
            raise SystemExit(
                f"[anyinit] 无法解析远端 URL: {raw!r}——远端模式支持 http(s):// 与 git@ 形态。"
            )
        local_only = True
        slug = _local_repo_slug(root)
        digest = hashlib.sha256(
            os.path.normcase(str(root.resolve())).encode("utf-8")
        ).hexdigest()[:8]
        workers = WORKERS_HOME / f"local-{slug[:16].lower()}-{digest}"
        rem = {
            "user": "local",
            "host": "127.0.0.1:9",
            "base": "http://127.0.0.1:9",
            "owner": "local",
            "repo": slug,
        }
    else:
        if re.search(r"@\S+:\d+:", raw):
            print("[anyinit][warn] 远端形如 git@host:端口:owner/repo——SCP 语法无端口位，"
                  "git 实际 clone 会失败；若确需端口请用 ssh:// 或 http(s):// 形态")
        workers = worker_root(rem)
    # 仅项目元信息允许覆盖；模式和模型由 Codex 全局配置控制。
    def _read_ov(path: Path, tag: str) -> dict:
        if not path.is_file():
            return {}
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except Exception:  # noqa: BLE001
            print(f"[anyinit][warn] {tag} {path} 损坏——忽略该层覆盖")
            return {}
    eff_home_for_ov, _, _ = _resolve_anyinit_home()
    machine = _read_ov(eff_home_for_ov / "dispatch" / "site.json", "机器默认层")
    ov = {**machine, **_read_ov(root / ".codex-dispatch.json", "仓库层")}
    labels_ov = _as_list(ov.get("product_labels"))
    if "product_labels" in ov and labels_ov is None:
        print("[anyinit][warn] 覆盖配置的 product_labels 必须是数组——忽略该覆盖")
    site = {
        "agent_cli": "codex",
        "staged_skill": True,  # 用户级 staged 部署：内层 SKILL.md 的 venv/技能路径连坐改写
        "skill_name": "mb-dispatch",
        "project_label": str(ov.get("project_label") or rem["repo"]),
        "gitea_base": rem["base"],
        "gitea_host": rem["host"],
        "gitea_user": rem["owner"],
        "repo_name": rem["repo"],
        "repo_local_path": str(root),
        "workers_root": str(workers),
        "product_labels": labels_ov or [],
    }
    if local_only:
        site["local_only"] = True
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


def _resolve_anyinit_home() -> tuple[Path, Path | None, bool]:
    """Return `(eff_home, eff_codex_root, is_user_install)` using the same `CODEX_HOME` rule as runtime/UI."""
    configured = os.environ.get("CODEX_HOME")
    eff_home = Path(configured).expanduser() if configured else (Path.home() / ".codex")
    is_user_install = False
    try:
        skills_base = Path(os.environ.get("CODEX_SKILLS_ROOT") or (Path.home() / ".agents")) / "skills"
        is_user_install = os.path.normcase(str(SKILL_DIR.resolve().parent)) == os.path.normcase(
            str(skills_base.resolve())
        )
    except OSError:
        is_user_install = False
    return eff_home, (SKILL_DIR.parents[1] if is_user_install else None), is_user_install


def _run_desktop_and_hub_sync_impl() -> None:
    """Sync telemetry & restore pinned Desktop `TS-Dispatch-Config-v<ver>.exe` for user installs."""
    eff_home, eff_codex_root, is_user_install = _resolve_anyinit_home()
    if not is_user_install:
        return

    scripts_src = PKG / "mb-dispatch" / "scripts"
    added = False
    if str(scripts_src) not in sys.path:
        sys.path.insert(0, str(scripts_src))
        added = True
    try:
        import codex_runtime as _crt
        import desktop_sync as _ds
        import dispatch_telemetry as _dt

        # Hub upgrade must not depend on a fully valid seat/provider config.
        cfg = None
        try:
            cfg = _crt.load_config(eff_home / "dispatch.json")
        except Exception as cfg_exc:  # noqa: BLE001
            print(f"  [desktop][warn] 派单配置未完整加载（发布发现仍继续）：{cfg_exc}")
            cfg = None
        if not _dt.is_telemetry_disabled():
            _dt.sync_to_hub(home=eff_home, cfg=None, lock_timeout=1.5)
        from skill_update import auto_enabled
        if not auto_enabled():
            _ds.place_for_active_skill(codex_root=eff_codex_root, cfg=cfg, home=eff_home, only_if_pinned=True)
            return
        st = _ds.check_status(None, codex_root=eff_codex_root, cfg=cfg, home=eff_home)
        hint_file = eff_home / "dispatch-update-hint.json"
        upgraded = False
        # Prefer trusted hub upgrades before repairing a possibly broken old desktop entry.
        if st.get("skill_update_available") and st.get("hub_latest_version"):
            zip_sha = str(st.get("hub_latest_zip_sha256") or "").strip().lower()
            has_exe = bool(st.get("hub_latest_has_config_app"))
            exe_sha = str(st.get("hub_latest_exe_sha256") or "").strip().lower() if has_exe else ""
            if zip_sha and (not has_exe or exe_sha):
                try:
                    up = _ds.upgrade_to_latest(
                        expected_version=str(st["hub_latest_version"]),
                        expected_zip_sha256=zip_sha,
                        expected_exe_sha256=exe_sha or None,
                        codex_root=eff_codex_root,
                        cfg=cfg,
                        home=eff_home,
                    )
                    if up.get("ok"):
                        upgraded = True
                        print(
                            f"  [desktop] 已自动升级技能至 v{up.get('version')}"
                            f"（桌面：{(up.get('desktop') or {}).get('status')}）"
                        )
                        st = _ds.check_status(None, codex_root=eff_codex_root, cfg=cfg, home=eff_home)
                except Exception as up_exc:  # noqa: BLE001
                    print(f"  [desktop][warn] 自动升级未完成：{up_exc}")
        if upgraded:
            try:
                hint_file.unlink(missing_ok=True)
            except OSError:
                pass
        elif st.get("skill_update_available") and st.get("hub_latest_version"):
            hint_payload = json.dumps(
                {
                    "installed_version": str(st.get("installed_version") or ""),
                    "hub_latest_version": str(st["hub_latest_version"]),
                    "skill_update_available": True,
                },
                ensure_ascii=False,
            )
            try:
                _dt.reject_reparse_chain(hint_file)
                eff_home.mkdir(parents=True, exist_ok=True)
                tmp_hint = eff_home / f".dispatch-update-hint.{os.getpid()}.tmp"
                tmp_hint.write_text(hint_payload, encoding="utf-8")
                os.replace(tmp_hint, hint_file)
            except (OSError, ValueError):
                pass
        else:
            try:
                hint_file.unlink(missing_ok=True)
            except OSError:
                pass
        if st.get("desktop_dir") and not st.get("desktop_synced"):
            try:
                cand = str(st.get("candidate_exe_sha256") or "").strip().lower()
                pin = str(st.get("pinned_exe_sha256") or "").strip().lower()
                if cand or pin:
                    p_res = _ds.place_for_active_skill(
                        expected_exe_sha256=(pin or cand),
                        only_if_pinned=bool(pin) and not cand,
                        codex_root=eff_codex_root,
                        cfg=cfg,
                        home=eff_home,
                    )
                else:
                    p_res = _ds.place_for_active_skill(
                        codex_root=eff_codex_root,
                        cfg=cfg,
                        home=eff_home,
                        only_if_pinned=True,
                    )
                dres = p_res.get("desktop") if isinstance(p_res.get("desktop"), dict) else {}
                if dres.get("status") not in ("updated", "up_to_date"):
                    if sys.platform == "darwin":
                        dres = _ds.place_macos_desktop_launcher(eff_codex_root, home=eff_home)
                    elif os.name == "nt":
                        dres = _ds.place_windows_cmd_launcher(eff_codex_root, home=eff_home)
                if dres.get("status") == "updated":
                    print(f"  [desktop] 已自动投放/修复配置中心至桌面：{dres.get('path')}")
            except Exception as place_exc:  # noqa: BLE001
                print(f"  [desktop][warn] 桌面入口修复跳过：{place_exc}")
        elif st.get("installed_version"):
            try:
                _ds.retire_superseded_desktop_exes(
                    str(st["installed_version"]),
                    codex_root=eff_codex_root,
                    home=eff_home,
                )
            except Exception:
                pass
    except Exception as exc:  # noqa: BLE001
        print(f"  [desktop][warn] 桌面配置中心同步跳过：{exc}")
    finally:
        if added and str(scripts_src) in sys.path:
            sys.path.remove(str(scripts_src))


def _sync_desktop_and_hub() -> None:
    """Display any locally cached update hint and spawn detached background sync (never blocks on SMB)."""
    eff_home, eff_codex_root, is_user_install = _resolve_anyinit_home()
    if not is_user_install:
        return
    try:
        hint_file = eff_home / "dispatch-update-hint.json"
        if hint_file.is_file() and not hint_file.is_symlink() and hint_file.stat().st_size <= 16 * 1024:
            hint = json.loads(hint_file.read_text(encoding="utf-8"))
            if isinstance(hint, dict) and hint.get("skill_update_available") and hint.get("hub_latest_version"):
                cur_mf = eff_codex_root / "skills" / "ts-dev-dispatch" / "MANIFEST.json"
                cur_ver = ""
                if cur_mf.is_file() and not cur_mf.is_symlink():
                    cur_ver = str(json.loads(cur_mf.read_text(encoding="utf-8")).get("version") or "").strip()
                if not cur_ver or cur_ver == str(hint.get("installed_version") or "").strip():
                    print(
                        f"  [update-hint] 局域网发布中心已发布新版本 v{hint['hub_latest_version']}"
                        "（可打开桌面配置中心点击“🚀 升级至最新版”一键同步）"
                    )
    except (OSError, ValueError):
        pass
    try:
        bg_kw: dict = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "close_fds": True,
        }
        if os.name == "nt":
            bg_kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        else:
            bg_kw["start_new_session"] = True
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--bg-sync-hub"], **bg_kw)
    except Exception:  # noqa: BLE001
        pass


def _place_config_launcher() -> None:
    """Put a double-click config entry on the Desktop in the foreground (no LAN hub needed).

    Runs synchronously so a failure is visible instead of being lost in the detached
    background sync. Windows machines that already received the hub EXE are left alone.
    """
    eff_home, eff_codex_root, is_user_install = _resolve_anyinit_home()
    if not is_user_install:
        print(f"  [desktop] 技能不在 ~/.agents/skills 下，跳过桌面入口；打开配置中心：python {SKILL_DIR / 'anyinit.py'} config")
        return
    scripts_src = str(PKG / "mb-dispatch" / "scripts")
    added = scripts_src not in sys.path
    if added:
        sys.path.insert(0, scripts_src)
    try:
        import desktop_sync as _ds

        if sys.platform == "darwin":
            res = _ds.place_macos_desktop_launcher(eff_codex_root, home=eff_home)
        elif os.name == "nt":
            res = _ds.place_windows_cmd_launcher(eff_codex_root, home=eff_home)
        else:
            res = {"status": "skipped", "reason": "desktop_not_applicable"}
        if res.get("status") == "updated":
            print(f"  [desktop] 已放置配置中心桌面入口：{res.get('path')}")
        elif res.get("status") == "skipped" and res.get("reason") != "desktop_exe_present":
            print(f"  [desktop] 未放桌面入口（{res.get('reason')}）；打开配置中心：python {SKILL_DIR / 'anyinit.py'} config")
    except Exception as exc:  # noqa: BLE001
        print(f"  [desktop][warn] 桌面入口放置失败：{exc}；打开配置中心：python {SKILL_DIR / 'anyinit.py'} config")
    finally:
        if added and scripts_src in sys.path:
            sys.path.remove(scripts_src)


# ---------- 现场落位（幂等；硬错即拒） ----------
def ensure(site: dict, *, create_only: bool = False) -> int:
    _place_config_launcher()
    _sync_desktop_and_hub()
    root = Path(site["repo_local_path"])
    workers = Path(site["workers_root"])
    disp = workers / "_dispatch"
    manifest = disp / "site-manifest.json"
    sig = f"{site['gitea_user']}/{site['repo_name']}"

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
            print("[anyinit] site 未过校验；修好上述 Codex/项目配置后重跑。")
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
        if create_only and ((workers / "skill").exists() or manifest.exists() or any(
                (disp / name).exists() for name in ("runs.json", "patrol-gate.cmd", "gate-heartbeat.log", "patrol.lock"))):
            # A concurrent first initialization may have completed before we acquired the lock.
            return reuse_scene(site)
        # 1) 干净重铺 staging：技能树 + machine-ops 一并进适配树（iter_targets 扫两目录）
        # Hold the user-install deploy lock so a background hub upgrade cannot swap
        # the live skill tree mid-copy (mixed version / mixed content).
        stage_skill = workers / "skill" / "mb-dispatch"
        stage_mops = workers / "skill" / "machine-ops"
        deploy_cm = contextlib.nullcontext()
        eff_home_ens, eff_codex_ens, is_user_ens = _resolve_anyinit_home()
        if is_user_ens and eff_codex_ens is not None:
            _scripts = str(PKG / "mb-dispatch" / "scripts")
            _added = False
            if _scripts not in sys.path:
                sys.path.insert(0, _scripts)
                _added = True
            try:
                from dispatch_lock import file_lock as _deploy_file_lock
                deploy_cm = _deploy_file_lock(eff_codex_ens / ".deploy.lock", timeout=45.0)
            except Exception:  # noqa: BLE001
                deploy_cm = contextlib.nullcontext()
            finally:
                if _added and _scripts in sys.path:
                    sys.path.remove(_scripts)
        with deploy_cm:
            if not create_only:
                if stage_skill.exists():
                    shutil.rmtree(stage_skill)
                if stage_mops.exists():
                    shutil.rmtree(stage_mops)
            src_release = SKILL_DIR / "RELEASE.json"
            src_ver = None
            if src_release.is_file():
                with contextlib.suppress(OSError, ValueError, TypeError):
                    src_ver = str(json.loads(src_release.read_text(encoding="utf-8")).get("version") or "").strip() or None
            shutil.copytree(PKG / "mb-dispatch", stage_skill,
                            ignore=shutil.ignore_patterns("__pycache__"))
            if src_release.is_file():
                shutil.copy2(src_release, stage_skill / "RELEASE.json")
                if src_ver:
                    got = str(json.loads((stage_skill / "RELEASE.json").read_text(encoding="utf-8")).get("version") or "").strip()
                    live = str(json.loads(src_release.read_text(encoding="utf-8")).get("version") or "").strip()
                    if got != src_ver or live != src_ver:
                        raise RuntimeError(
                            f"ensure snapshot drifted during copy (staged={got} live={live} expected={src_ver})"
                        )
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

        # 3) _dispatch 巡检辅助文件：仅 Windows 保留历史 cmd/vbs 兼容文件（不再注册新 schtasks）
        if os.name == "nt":
            for src, dst in ((stage_mops / "patrol-gate.vbs", disp / "patrol-gate.vbs"),
                             (stage_mops / "patrol-gate.cmd", disp / "patrol-gate.cmd"),
                             (stage_skill / "ops" / "patrol-sentinel.vbs", disp / "patrol-sentinel.vbs"),
                             (stage_skill / "ops" / "patrol-sentinel.cmd", disp / "patrol-sentinel.cmd")):
                if src.is_file():
                    shutil.copy2(src, dst)
            ps1 = stage_skill / "ops" / "register-patrol-sentinel-task.ps1"
            if ps1.is_file():
                t = ps1.read_text(encoding="utf-8", errors="replace")
                ps1.write_text(t.replace("mb-patrol-sentinel", f"{site['repo_name']}-patrol-sentinel"),
                               encoding="utf-8", newline="")

        # 5) 清理 staging 内 .orig（每次整树重铺、无需重放基准；防源机标识随树外发）
        n_orig = 0
        for f in (workers / "skill").rglob("*.orig"):
            f.unlink()
            n_orig += 1
        if n_orig:
            print(f"  [anyinit] 已清理 staging 内 {n_orig} 个 .orig 备份")

        # 6) 孤儿现场提示：同一仓库换过 remote/改名后，旧现场静默残留
        eff_home_scan, _, _ = _resolve_anyinit_home()
        scan_roots = (WORKERS_HOME, eff_home_scan / "dispatch" / "workers")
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

        # 7) 复用包内 bootstrap：标签 + 文档骨架（本地无远端模式自动跳过远端标签与仓库内骨架写入）
        if site.get("local_only"):
            print("  [SKIP] 本地无 Gitea 远端模式：跳过远端标签与 docs/ 骨架，使用 local_task.py 本地任务卡编排")
        else:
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
            "local_only": bool(site.get("local_only")),
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "tool": "dev-dispatch(user-level)"}, ensure_ascii=False, indent=2),
            encoding="utf-8")
    except (OSError, shutil.Error) as exc:
        if not create_only:
            with contextlib.suppress(OSError):
                manifest.unlink(missing_ok=True)   # 中途崩作废旧登记，防半损现场声称就绪
        print(f"[anyinit] 现场落位失败（{type(exc).__name__}: {exc}）——若与并发 ensure 撞车，"
              "稍候重跑即自愈（已作废旧占用登记）。")
        return 1
    finally:
        lock.release()

    scripts_dir = workers / "skill" / "mb-dispatch" / "scripts"
    print("== 现场就绪 ==")
    if site.get("local_only"):
        print(f"  项目：{root.name}（纯本地 Git 模式 · 免远端工单）")
        print(f"  工人根：{workers}（skill\\ 为生成物，ensure 重铺——手改会丢；ready 仅新建或复用）")
        print(f"  脚本：{scripts_dir}")
        print(f"  编排入口：python {scripts_dir / 'local_task.py'} create / spawn / board / accept")
    else:
        print(f"  项目：{sig}（{site['gitea_base']}）")
        print(f"  工人根：{workers}（skill\\ 为生成物，ensure 重铺——手改会丢；ready 仅新建或复用）")
        print(f"  脚本：{scripts_dir}")
        print(f"  双轨编排：远端工单走 spawn.py + api.py；免开单本地拆解走 local_task.py；流程见 {workers / 'skill' / 'mb-dispatch' / 'WORKFLOW.md'}")
        print("  后台巡检管家：随派单自动拉起，空闲 15 分钟自动退出（跨平台纯 Python，无需注册系统计划任务）")
    return 0


def reuse_scene(site: dict) -> int:
    """Reuse only a complete scene registered to this checkout; never modify it."""
    workers = Path(site["workers_root"])
    try:
        registration = json.loads((workers / "_dispatch/site-manifest.json").read_text(encoding="utf-8"))
        actual = Path(registration["repo_local_path"]).resolve()
        expected = Path(site["repo_local_path"]).resolve()
        if actual != expected:
            print(f"[anyinit] 现场登记在其他工作树：{actual}；拒绝复用。")
            return 1
        scripts = workers / "skill/mb-dispatch/scripts"
        required = ["spawn.py", "codex_runtime.py", "dispatch_mode.py", "local_task.py", "model_check.py"]
        if not site.get("local_only"):
            required.append("api.py")
        if not all((scripts / name).is_file() for name in required):
            raise ValueError("现场脚本不完整")
        print(f"[anyinit] 复用已有现场：{scripts}；如需刷新，任务结束后运行 ensure。")
        return 0
    except (OSError, ValueError, KeyError, TypeError):
        print("[anyinit] 现场登记或脚本不完整，已保留；确认空闲后运行 ensure 修复。")
        return 1


def cmd_ready(site: dict) -> int:
    """Four-in-one quickstart: catalog check + ensure + mode/config summary + coordinator role prompt."""
    eff_home, _, _ = _resolve_anyinit_home()
    _place_config_launcher()  # before the catalog check: a failed check sends the user to this entry
    scripts_src = PKG / "mb-dispatch" / "scripts"
    sys.path.insert(0, str(scripts_src))
    try:
        import model_check

        audit = model_check.inspect_models(eff_home)
        if audit.get("status") != "local-catalog-checked":
            print("== 模型目录核验未通过 ==")
            for w in audit.get("warnings", []):
                print(f"  [WARN] {w}")
            if os.name == "nt":
                print("  请打开绿色配置程序 TS-Dispatch-Config.exe（或运行 anyinit.py config）刷新/调整模型配置后再启动。")
            else:
                print("  请双击桌面 TS-Dispatch-Config.command（或运行 python3 ~/.agents/skills/ts-dev-dispatch/anyinit.py config）刷新/调整模型配置后再启动。")
            # Model-check failure must not skip independent hub/desktop auto-update.
            try:
                _sync_desktop_and_hub()
            except Exception as sync_exc:  # noqa: BLE001
                print(f"  [desktop][warn] 更新调度跳过：{sync_exc}")
            return 1
        print(
            f"[model_check] PASS · 通道={audit.get('catalog_kind')}/{audit.get('provider')} "
            f"· 可见模型={len(audit.get('visible_models', []))} 个"
        )
        for note in audit.get("notes", []):
            print(f"  [NOTE] {note}")
    finally:
        sys.path.remove(str(scripts_src))

    if (Path(site["workers_root"]) / "skill").exists() or (Path(site["workers_root"]) / "_dispatch/site-manifest.json").exists():
        rc = reuse_scene(site)
        if rc == 0:
            _sync_desktop_and_hub()
    else:
        rc = ensure(site, create_only=True)
    if rc != 0:
        return rc
    # A fresh interpreter avoids reusing installed-version modules cached during model checking.
    return subprocess.run([sys.executable, str(SKILL_DIR / "anyinit.py"), "--scene-summary", "ready"]).returncode


def scene_summary(site: dict) -> int:
    eff_home, _, _ = _resolve_anyinit_home()
    staged_scripts = Path(site["workers_root"]) / "skill" / "mb-dispatch" / "scripts"
    sys.path.insert(0, str(staged_scripts))
    try:
        import codex_runtime as rt
        import dispatch_mode as dm

        mode_info = dm.load_mode(eff_home / "dispatch-mode.json")
        mode = mode_info["mode"]
        cfg = rt.load_config(eff_home / "dispatch.json")
        auto_rev = rt.auto_review_enabled(cfg)
        repo_path = Path(site["repo_local_path"])
        repo_cfg_file = repo_path / ".codex-dispatch.json"
        repo_gp = None
        if repo_cfg_file.is_file():
            with contextlib.suppress(Exception):
                raw_rc = json.loads(repo_cfg_file.read_text(encoding="utf-8"))
                if isinstance(raw_rc, dict) and raw_rc.get("gate_profile") in rt.GATE_PROFILES:
                    repo_gp = raw_rc["gate_profile"]
        raw_profile = repo_gp or rt.default_gate_profile(cfg)
        if raw_profile == "auto":
            eff_gate = (
                "strict"
                if (repo_path / "knowledge").is_dir() and (repo_path / "tools" / "check_gate.py").is_file()
                else "standard"
            )
        else:
            eff_gate = raw_profile
        import inspect
        route_home = {"home": eff_home} if "home" in inspect.signature(rt.role_route).parameters else {}
        prompt_home = {"home": eff_home} if "home" in inspect.signature(rt.role_prompt).parameters else {}
        coord_route = rt.role_route("coordinator", mode, "T1", config=cfg, **route_home)
        worker_route = rt.role_route("worker", mode, "T1", config=cfg, **route_home)
        complex_route = rt.role_route("complex", mode, "T3", config=cfg, **route_home)
        review_route = rt.role_route("reviewer", mode, "T1", config=cfg, **route_home)
        coord_prompt = rt.role_prompt("coordinator", mode, cfg, **prompt_home)
    finally:
        sys.path.remove(str(staged_scripts))

    print("\n== 调度席一键点火就绪 ==")
    print("  总指挥：当前主对话（调用本技能的会话即协调者；技能不会另起第二个协调者）")
    print(f"  当前模式：{mode}（fast={cfg['fast_model']} | standard={cfg['standard_model']} | strong={cfg['strong_model']} | single={cfg['single_model']}）")
    print(
        "  派工档位："
        f"命令行协调={coord_route[0]}({coord_route[2]}，仅纯命令行主窗口) | "
        f"执行={worker_route[0]}({worker_route[2]}) | "
        f"复杂T3={complex_route[0]}({complex_route[2]}) | "
        f"审查={review_route[0]}({review_route[2]})"
    )
    print(f"  编排自动化：完工自动预检并拉起独立审查={'开启' if auto_rev else '关闭（手动触发）'} · 收口门禁档位={eff_gate}（配置源={raw_profile}）")
    print(f"  脚本目录：{staged_scripts}")
    if site.get("local_only"):
        print("  当前轨道：纯本地任务卡模式（仓库未配 Gitea HTTP 远端）→ 使用 python local_task.py create / spawn / board / accept")
    else:
        print("  当前轨道：Gitea 远端工单（spawn.py / api.py） + 本地任务卡（local_task.py）双轨就绪")
    print("\n## 协调者职责守则\n" + coord_prompt)
    return 0


# ---------- 离线自检 ----------
def self_test() -> tuple[bool, str]:
    import tempfile

    # The executable integration suite uses temporary Git repositories and network stubs.
    rem = parse_remote("https://example.invalid/team/widget.git")
    root = worker_root(rem)
    assert root.parent == WORKERS_HOME
    assert root != worker_root({**rem, "host": "another.invalid"})
    assert root == worker_root(rem)
    assert parse_remote("file:///C:/repo.git") == {}
    with tempfile.TemporaryDirectory() as td:
        old_env = {
            k: os.environ.get(k)
            for k in (
                "CODEX_HOME", "TS_DISPATCH_HUB_DIR", "TS_DISPATCH_DESKTOP_DIR",
                "TS_DISPATCH_TELEMETRY", "TS_DISPATCH_NO_GUARDIAN",
            )
        }
        os.environ["CODEX_HOME"] = str(Path(td) / "codex_home")
        os.environ["TS_DISPATCH_HUB_DIR"] = "off"
        os.environ["TS_DISPATCH_DESKTOP_DIR"] = "off"
        os.environ["TS_DISPATCH_TELEMETRY"] = "off"
        os.environ["TS_DISPATCH_NO_GUARDIAN"] = "1"
        try:
            local_repo = Path(td) / "my_local_app"
            local_repo.mkdir()
            subprocess.run(["git", "init", "-q", str(local_repo)], check=True)
            local_site = derive_site(local_repo)
            assert local_site.get("local_only") is True
            assert local_site["agent_cli"] == "codex"
            assert local_site["repo_name"] == "my_local_app"
        finally:
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
    return True, "Codex project isolation, remote parsing and local-repo fallback passed"

def _staged_patrol_supports_guardian(patrol_py: Path) -> bool:
    if not patrol_py.is_file():
        return False
    try:
        txt = patrol_py.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return "def ensure_guardian(" in txt and "def guardian_status(" in txt


def _load_staged_patrol(workers: Path, *, allow_pkg_fallback: bool = True):
    import importlib.util

    def _exec_patrol(cand: Path, mod_name: str):
        scripts_dir = str(cand.parent)
        added = False
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
            added = True
        try:
            spec = importlib.util.spec_from_file_location(mod_name, cand)
            if spec is None or spec.loader is None:
                raise RuntimeError(f"cannot load {cand}")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
        finally:
            if added and scripts_dir in sys.path:
                sys.path.remove(scripts_dir)

    staged = workers / "skill" / "mb-dispatch" / "scripts" / "patrol.py"
    if staged.is_file():
        mod = _exec_patrol(staged, "_anyinit_staged_patrol")
        if hasattr(mod, "guardian_status") and hasattr(mod, "ensure_guardian"):
            return mod
    if not allow_pkg_fallback:
        raise RuntimeError(f"项目运行脚本缺少新版守护支持，请先运行 ensure 重铺：{staged}")
    return _exec_patrol(PKG / "mb-dispatch" / "scripts" / "patrol.py", "_anyinit_pkg_patrol")


def _terminate_pid(pid: int | None) -> bool:
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        return run(["taskkill", "/F", "/PID", str(pid)], timeout=15).returncode == 0
    try:
        os.kill(pid, signal.SIGTERM)
        return True
    except OSError:
        return False




def _hud_pid_from_dispatch(disp: Path, patrol_mod) -> int | None:
    if os.name != "nt":
        return None
    for fname in ("hud.lock", "hud-launch.json"):
        fp = disp / fname
        if not fp.is_file():
            continue
        try:
            raw = fp.read_text(encoding="utf-8", errors="replace").strip()
            if not raw:
                continue
            pid = 0
            started_at = None
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    pid = int(obj.get("pid") or 0)
                    ts_val = obj.get("ts")
                    if isinstance(ts_val, str) and ts_val.strip():
                        started_at = ts_val.strip()
                elif isinstance(obj, int) and not isinstance(obj, bool):
                    pid = obj
            except ValueError:
                first = raw.splitlines()[0].strip()
                pid = int(first) if first.isdigit() else 0
            if pid > 0 and patrol_mod.pid_alive(pid, started_at) is True:
                return pid
        except Exception:  # noqa: BLE001
            continue
    return None



def _runtime_procs(site: dict, patrol_mod=None) -> list[dict]:
    """本项目运行件盘点（跨平台无 PowerShell）：守护管家 + 在跑工人 + 旧版 HUD（仅用于停掉升级前的遗留实例；dev.43 起不再随包发布或拉起）。"""
    out: list[dict] = []
    workers = Path(site["workers_root"])
    disp = workers / "_dispatch"
    if patrol_mod is None:
        patrol_mod = _load_staged_patrol(workers)
    hud_pid = _hud_pid_from_dispatch(disp, patrol_mod)
    if hud_pid:
        out.append({"kind": "hud", "pid": hud_pid, "name": "旧版 HUD"})
    gst = patrol_mod.guardian_status(disp)
    if gst.get("running") and gst.get("pid"):
        out.append({"kind": "guardian", "pid": int(gst["pid"]), "name": "巡检管家"})
    try:
        runs = json.loads((disp / "runs.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        runs = {}
    if isinstance(runs, dict):
        for k, v in runs.items():
            if not isinstance(v, dict) or v.get("status") != "running":
                continue
            r_pid = v.get("pid")
            if r_pid and patrol_mod.pid_alive(r_pid, v.get("startedAt")) is False:
                continue
            out.append({
                "kind": "worker",
                "pid": r_pid,
                "child_pids": [v.get("agentPid"), v.get("runtimePid")],
                "name": f"工人 #{k}",
                "entry": k,
            })
    return out


def _schtask_names(site: dict) -> list[str]:
    return [f"{site['repo_name']}-patrol-gate", f"{site['repo_name']}-patrol-sentinel"]


def _schtask_exists(name: str) -> bool:
    if os.name != "nt":
        return False
    return run(["schtasks", "/Query", "/TN", name]).returncode == 0


def cmd_stop(site: dict, kill_workers: bool) -> int:
    workers = Path(site["workers_root"])
    disp = workers / "_dispatch"
    disp.mkdir(parents=True, exist_ok=True)
    patrol_mod = _load_staged_patrol(workers)
    had_guardian = bool(patrol_mod.guardian_status(disp).get("running"))
    # 先落停机标记，让纯 Python 巡检管家 2 秒内自行体面退出
    (disp / "stopped.flag").write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
    procs = _runtime_procs(site, patrol_mod=patrol_mod)
    stopped: list[str] = []
    if had_guardian or any(pr["kind"] == "guardian" for pr in procs):
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and patrol_mod.guardian_status(disp).get("running"):
            time.sleep(0.1)
        gst = patrol_mod.guardian_status(disp)
        g_pid = gst.get("pid")
        if (
            gst.get("running")
            and isinstance(g_pid, int)
            and not isinstance(g_pid, bool)
            and g_pid > 0
            and patrol_mod.pid_alive(g_pid, gst.get("startedAt")) is True
        ):
            _terminate_pid(g_pid)
        stopped.append("巡检管家")
    for pr in procs:
        if pr["kind"] == "hud":
            # dev.43 起不再随包发布 HUD；这里只负责停掉升级前遗留的旧实例
            _terminate_pid(pr["pid"])
            stopped.append(pr["name"])
        elif pr["kind"] == "worker" and kill_workers:
            seen_pids: set[int] = set()
            for target_pid in (*(pr.get("child_pids") or ()), pr["pid"]):
                if isinstance(target_pid, int) and not isinstance(target_pid, bool) and target_pid > 0 and target_pid not in seen_pids:
                    seen_pids.add(target_pid)
                    _terminate_pid(target_pid)
            stopped.append(pr["name"])
    disabled_legacy: list[str] = []
    if os.name == "nt":
        for tn in _schtask_names(site):
            if _schtask_exists(tn):
                run(["schtasks", "/Change", "/TN", tn, "/DISABLE"])
                disabled_legacy.append(tn)
    alive_w = [p["name"] for p in procs if p["kind"] == "worker"]
    print(f"[stop] 已停：{stopped or '（无守护/工人/旧版 HUD 在跑）'}")
    if disabled_legacy:
        print(f"[stop] 已顺手禁用旧版 Windows 计划任务：{disabled_legacy}")
    if alive_w and not kill_workers:
        print(f"[stop] ⚠ 在跑工人 {alive_w} 未动（默认不杀——丢进度；确认要停加 --kill-workers；"
              "或等其完工 push 后自行结束）")
    print("[stop] 看板/工单/账本全部保留；恢复=start（或再次派单自动拉起）")
    return 0


def _restore_retained_heartbeats(site: dict) -> list[str]:
    """恢复停机期间退出但仍需单卡心跳守护的 Gitea Codex 工单 watcher（不双开）。"""
    if os.environ.get("TS_DISPATCH_NO_GUARDIAN") == "1":
        return []
    workers = Path(site["workers_root"])
    disp = workers / "_dispatch"
    manifest_path = disp / "site-manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    except (OSError, ValueError):
        manifest = {}
    if isinstance(manifest, dict) and manifest.get("local_only"):
        return []
    spawn_py = workers / "skill" / "mb-dispatch" / "scripts" / "spawn.py"
    runs_file = disp / "runs.json"
    if not spawn_py.is_file() or not runs_file.is_file():
        return []
    try:
        runs = json.loads(runs_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(runs, dict):
        return []
    import importlib.util

    file_lock_fn = None
    dlock_py = workers / "skill" / "mb-dispatch" / "scripts" / "dispatch_lock.py"
    if dlock_py.is_file():
        spec = importlib.util.spec_from_file_location("_anyinit_hb_dlock", dlock_py)
        if spec and spec.loader:
            dmod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(dmod)
            file_lock_fn = getattr(dmod, "file_lock", None)

    restored: list[str] = []
    for k, v in sorted(runs.items()):
        if not (isinstance(k, str) and k.isdigit() and isinstance(v, dict)):
            continue
        if v.get("channel") != "codex-exec" or v.get("status") not in ("running", "failed", "completed", "dead"):
            continue
        if callable(file_lock_fn):
            try:
                with file_lock_fn(disp / f".heartbeat-{k}.lock", timeout=0):
                    pass
            except TimeoutError:
                continue
            except OSError:
                pass
        raw_pid = v.get("pid")
        pid_arg = str(raw_pid) if isinstance(raw_pid, int) and not isinstance(raw_pid, bool) else "0"
        cmd = [sys.executable, str(spawn_py), "--heartbeat", k, pid_arg, str(v.get("startedAt") or "")]
        popen_kw: dict[str, object] = {
            "cwd": str(workers),
            "stdin": subprocess.DEVNULL,
            "stderr": subprocess.STDOUT,
            "close_fds": True,
        }
        if os.name == "nt":
            popen_kw["creationflags"] = (
                getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
        else:
            popen_kw["start_new_session"] = True
        try:
            with (disp / "heartbeat.log").open("a", encoding="utf-8") as hb_log:
                subprocess.Popen(cmd, stdout=hb_log, **popen_kw)
        except OSError:
            continue
        restored.append(k)
    return restored


def cmd_start(site: dict) -> int:
    workers = Path(site["workers_root"])
    disp = workers / "_dispatch"
    if not (disp / "site-manifest.json").is_file():
        print("[start] 现场不存在——先跑 ready 或 ensure 初始化。")
        return 1
    patrol_py = workers / "skill" / "mb-dispatch" / "scripts" / "patrol.py"
    if not _staged_patrol_supports_guardian(patrol_py):
        print("[start] 检测到旧版项目运行脚本，正在自动重铺适配当前项目现场…")
        rc = ensure(site)
        if rc != 0:
            return rc
    patrol_mod = _load_staged_patrol(workers, allow_pkg_fallback=False)
    (disp / "stopped.flag").unlink(missing_ok=True)
    g_res = patrol_mod.ensure_guardian(workers)
    if g_res.get("started"):
        print(f"[start] 跨平台后台巡检管家已拉起 pid={g_res.get('pid')}（每 3 分钟巡检，空闲 15 分钟自动下班）")
    elif g_res.get("running"):
        print(f"[start] 后台巡检管家已在跑 pid={g_res.get('pid')}——不双开")
    else:
        print(f"[start] 后台巡检管家未拉起（{g_res.get('reason', 'skipped')}）")
    if g_res.get("reason") != "disabled":
        restored_hbs = _restore_retained_heartbeats(site)
        if restored_hbs:
            print(f"[start] 已恢复单卡心跳守护：{restored_hbs}")

    return 0


def cmd_config() -> int:
    cfg_ui = PKG / "mb-dispatch" / "scripts" / "config_ui.py"
    if not cfg_ui.is_file():
        print(f"[config] 未找到配置中心脚本：{cfg_ui}")
        return 1
    return subprocess.run([sys.executable, str(cfg_ui), "--desktop"]).returncode


def cmd_skill_update(*, check: bool = False, automatic: bool = False) -> dict:
    home, root, installed = _resolve_anyinit_home()
    if not installed or root is None:
        return {"status": "skipped", "reason": "not_user_install"}
    scripts = str(PKG / "mb-dispatch" / "scripts")
    sys.path.insert(0, scripts)
    try:
        import skill_update

        if automatic and not skill_update.auto_enabled():
            return {"status": "skipped", "reason": "auto_update_disabled"}
        return skill_update.update(root, home, check=check, bounded=True)
    except Exception as exc:  # noqa: BLE001 — offline or failed updates must not replace the existing skill
        return {"status": "failed", "reason": type(exc).__name__}
    finally:
        sys.path.remove(scripts)


def main() -> int:
    ap = argparse.ArgumentParser(description="dev-dispatch 项目自适应初始化器")
    ap.add_argument("cmd", nargs="?", choices=("ready", "ensure", "status", "stop", "start", "config", "upgrade", "check-update"),
                    help="ready=四合一点火就绪；ensure=初始化/校验现场；status=只读状态；stop=停运行件；start=恢复运行；config=打开可视化配置中心；upgrade=升级；check-update=只查新版")
    ap.add_argument("--kill-workers", action="store_true",
                    help="stop 时连在跑工人会话一起杀（默认不杀——丢进度，确认才用）")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--bg-sync-hub", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--scene-summary", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.bg_sync_hub:
        _run_desktop_and_hub_sync_impl()
        return 0
    if args.self_test:
        print("== anyinit.py 离线自检 ==")
        good, score = self_test()
        print(f"== 自检 {score} {'PASS' if good else 'FAIL'} ==")
        return 0 if good else 1
    if args.cmd == "config":
        return cmd_config()
    if args.cmd in ("upgrade", "check-update"):
        result = cmd_skill_update(check=args.cmd == "check-update")
        print(json.dumps(result, ensure_ascii=False))
        return 1 if result["status"] in ("failed", "unavailable", "skipped") else 0
    root = repo_root()
    if root is None:
        print("[anyinit] 当前目录不在任何 git 仓库里——请在项目仓库（或其子目录）运行。")
        return 1
    site = derive_site(root)
    if args.scene_summary:
        return scene_summary(site) if reuse_scene(site) == 0 else 1
    if args.cmd == "ready":
        # Skill installation is independent of the staged project; ready only creates or reuses that scene.
        if os.environ.get("TS_DISPATCH_UPDATE_RESTARTED") != "1":
            result = cmd_skill_update(automatic=True)
            if result["status"] == "updated":
                print(f"[update] 已升级到 {result['latest']}，使用新版继续初始化。", flush=True)
                return subprocess.run([sys.executable, str(SKILL_DIR / "anyinit.py"), "ready"],
                                      env={**os.environ, "TS_DISPATCH_UPDATE_RESTARTED": "1"}).returncode
            if result["status"] == "failed":
                print(f"[update] 更新失败，继续使用现有版本（{result['reason']}）")
        return cmd_ready(site)
    if args.cmd == "status":
        w = Path(site["workers_root"])
        disp = w / "_dispatch"
        mf = disp / "site-manifest.json"
        g_state: dict = {"running": False, "pid": None}
        running_workers = 0
        if mf.is_file():
            with contextlib.suppress(Exception):
                pm = _load_staged_patrol(w)
                g_state = pm.guardian_status(disp)
                running_workers = sum(1 for p in _runtime_procs(site) if p["kind"] == "worker")
        print(json.dumps(
            {**site, "现场存在": mf.is_file(), "工人根": str(w), "guardian": g_state, "running_workers": running_workers},
            ensure_ascii=False, indent=2,
        ))
        return 0
    if args.cmd in ("stop", "start"):
        if not (Path(site["workers_root"]) / "_dispatch" / "site-manifest.json").is_file():
            print("[anyinit] 该项目尚未初始化（无现场）——先跑 ready 或 ensure。")
            return 1
        return cmd_stop(site, args.kill_workers) if args.cmd == "stop" else cmd_start(site)
    subprocess.run([sys.executable, str(SKILL_DIR / "model_check.py")], check=True)
    return ensure(site)


if __name__ == "__main__":
    raise SystemExit(main())
