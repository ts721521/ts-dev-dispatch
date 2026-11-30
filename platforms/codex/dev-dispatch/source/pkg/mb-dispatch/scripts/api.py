# -*- coding: utf-8 -*-
"""api.py — ModelBridge 调度席 Gitea 操作台（stdlib-only，凭据走 credential store）。

用法（在仓库根目录运行，解释器用 .venv 或任意 Python≥3.10）：
  python api.py board                      # 看板快照：全部工单按状态标签分组
  python api.py issue <title> <body>       # 建工单 issue（S-排队）
  python api.py label <issue号> <状态标签>  # 替换状态标签（保留非 S- 标签）
  python api.py comment <issue号> <text>   # issue 评论
  python api.py comment <issue号> --body-file <路径>
                                        # 同上，正文自文件读（#897 M-4：正文含
                                        #   反引号/`$` 时必用——bash 位置参数会先做
                                        #   命令替换把正文吞残，#898 窗 4 次勘正重发）
  python api.py comments <issue号> [条数]  # 看最新 N 条评论（默认 2，正文全文打印）
                                        #   尾部可选 --max-chars N 显式截断（#857）
  python api.py close <issue号> [终态标签]  # 关单；带标签=关单同轮打终态标签
                                        #   （直审轻量收口一步终态，#1086 M-1）
  python api.py pr <head分支> <title> <body> # 代开 PR（base=main），打印 PR 号
  python api.py merge <PR号>               # rebase 合并
  python api.py accept <issue> <head> <title> <review正文>
                                        # [--resolve 文件=ours|theirs|keep-both ...] 声明式
                                        # 机械消解（仅限本地兜底遇非 knowledge/ 冲突，#214 C）；
                                        # 未声明的非 knowledge 冲突=abort 转返工单
                                        # [--adjudicate 8=理由] ⑧ 渲染物取证唯一红时的
                                        # 调度席 inline 裁定（#489，#351「声明的限制是否
                                        # 可接受」落点；收口评论强制自曝；混其他红照拒）
  python api.py --self-test              # #147 C 离线自检（merge 重试矩阵，不触网）

#1382：merge 命令与 accept 复用重试入口。405 给服务端 15s × 3 的计算窗口，
# 持续拒绝明确报告结构性拒绝；成功以 PR.merged 为准，不以响应 JSON 或 HTTP 200 代替。
# 2xx 后仅重试回读；超窗仍未确认则结果未知并停止，禁止转本地合并兜底。

#197（A 收口合并通道工具化 2026-08-30，教训源：#155 漏合并+4 次节号撞车+§G.13 误伤）：
  merge API 终败（6 连败或 405+冲突快停）不再 SystemExit 转人工，改为 raise MergeHanging →
  accept 内置本地整分支合并兜底 _local_merge_fallback：临时克隆 → detach origin/main →
  `git merge --no-ff origin/<分支>`（**禁止 cherry-pick 单提交**——#155 根因成文化）→
  knowledge/ 冲突自动 keep-both+节号顺延重编（`## 十X、` 章节与 GLOSSARY `§X.N` 条目两种
  形态，注释标注原号；非 knowledge 冲突 abort 转人工）→ build_kb_index → check_gate 三门
  → 失败即弃临时树回滚不推送 → 过则 push HEAD:main 并关 PR。全程临时树零残留，一行日志一步。
#197 B2：cmd_issue 建单返回号后立即回填 body 内 t<issue号>/t<本单号>/t<N> 占位符（二次
  PATCH）——占位符从此不可能活着到达工人（#153/#187 卡占位符事故链源头堵口）。

#214（R14 白名单收口 2026-08-31，教训源：主对话「收口/消解/一行修复」滑坡三连违例）：
  accept 本地合并消解分支硬边界化——非 knowledge/ 冲突仅接受声明式机械消解
  `--resolve 文件=ours|theirs|keep-both`（整块选边/双保留，R14 v1.10「冲突消解三选一」），
  未声明或声明值非法（=需要改内容/改语法的冲突）一律 merge --abort 转返工单；
  合并提交以 `git diff-tree --cc` 做消解落痕检测（组合 diff 只列与两个亲本都不同的文件
  =消解时改过内容；纯整块选边与单一亲本全等不列；knowledge/ 的 keep-both+重编为白名单
  机械域不计），命中即收口时自动在 issue 贴一行「⚠ 本次消解含内容修改——请核对是否应
  转返工单」警示条（事后自曝，防无意识滑坡）。

#338（密扫误报豁免通路 2026-09-02，教训源：密扫③对中文注释解析术语 token
  PLAN_DRIFT_ROW_RE 形态误报，#329/#323 两例裁定只能存评论、收口走人工通道）：
  accept 对「预检红全为豁免项」的单放行收口——豁免消化的主判定在 precheck 侧
  （命中行查调度席手写 _dispatch/fp-waivers.json，issue+检查项+行号三元组，读侧
  fail-closed：损坏/缺 reason+ts/issue 已关单一律视为无豁免）；本脚本不提供豁免
  写入口（防滥用①），且 red=True（含任一非豁免真红）照旧拒绝——豁免只消化误报，
  永不越过红门。收口评论自动附「含 N 项密扫豁免（理由）」自曝行（#338 防滥用
  自曝要求），元复盘每轮抽查豁免表全量（patrol gate [WAIVERS] history 段）。

#438（元复盘改进 2026-09-04，教训源：窗口 2026-09-04 06:36:30→11:48 实测——
  RECONCILE 三轮「修正 1 条」（#415/#413/#434-review→merged，修正时刻落后收口
  4.3~56.6min，全部是 accept 漏终态化的 `<n>-review` 兄弟条目）；11:08/11:23 两轮
  DEPLOY-STALE（main 772b825 vs 本机 15a616c）——合并与部署之间无自动化步骤，
  #375 误续跑即发生在修复已合入未部署的同类空窗）：
  W-3 `_runs_terminal` 同步终态化 `<n>-review` 审查席兄弟条目（status==running 才动，
    幂等不覆盖人工态）——accept 即全链终局，审查席条目不再滞留 running 等下一轮
    housekeep RECONCILE 兜底；
  W-4 accept/merge 合并成功后 `_auto_deploy()`——生产工作树 `git pull --ff-only`
    快进（守卫链：MB_AUTO_DEPLOY=0 禁用/非 git 树/非 main 分支/工作树不干净均跳过，
    pull 失败只 WARN 不阻断收口链）——合并→部署闭环，DEPLOY-STALE 漂移窗收敛到零。

#857（2026-09-22）：comments 读回执正文不再硬截 700 字——调度席/审查席标准读回执入口
  在长回执（>700 字，几乎全部）上必然丢信息（#842 回执行截在修复面表格中途、#849 截
  在产出清单中途，两席被迫改用 api() 直取全文，多一次往返且读者易误判「回执就这些」）。
  改为默认全文打印；截断降级为尾部可选 `--max-chars N` 显式选限，真发生截断时同屏
  打印截断字数+全文长提示行，防误读。

#1086 M-1（2026-10-06 元复盘）：close 增可选终态标签——直审（非 accept）收口链
  merge→close 后标签滞留流转中态，每单必由 housekeep RECONCILE 兜底翻终态
  （#1086 窗 5/5：#1076/#1079/#1074/#1073/#1082，滞后 2.2–13.5min，期间看板失真；
  Gitea 标签时间线 S-已合 加入时刻=RECONCILE 修正时刻逐单吻合）。accept 主路径
  本就 cmd_label(num,"S-已合")（#197 起，本地兜底路径同），轻量 close 是唯一
  不带打标能力的终态操作；本参补齐——`api.py close <n> S-已合` 一行命令
  关单+打标，RECONCILE 回归纯兜底定位。

密码经 git credential fill 取用，绝不打印/落盘。
"""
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
REPO = "tianshuai/s3d-e3d-modelbridge"
GITEA_HOST = "192.168.3.2:8418"
# #197 A：本地合并兜底的克隆源（凭据经 git credential helper，与 spawn.prepare_worktree 同配方）
REPO_URL = f"http://tianshuai@{GITEA_HOST}/{REPO}.git"
# #174：合并悬挂证据日志（一行一次终败，供元复盘取证；绝不写凭据）
MERGE_FAIL_LOG = Path(r"C:\Github\mb-workers\_dispatch\merge-fail.log")
# #195 E3：盲抽计数（每 5 单强制盲抽 1 单绕过证据包直读 diff）
ACCEPT_COUNTER = Path(r"C:\Github\mb-workers\_dispatch\accept-counter.json")
# #269 PLAN-STALE 配套：计划快照（HUD 计划页数据源）——里程碑单收口时提示式半刷
# （patrol.PLAN_STATUS 同源独立实现，先例同 patrol.PRODUCT_POOLS 对 huddata 的复制；
# 只提示不代写：全自动写需防误刷，#269 首版提示式，调度席确认后手写）
PLAN_STATUS = Path(r"C:\Github\mb-workers\_dispatch\plan_status.json")
# 里程碑号形态=patrol.MILESTONE_ID_RE 同款（章程 TRACK-*.md 里程碑表 ID 实测全集
# A-M1~A-M4/B-M0~B-M6/B-M2.5；(?<![A-Za-z]) 防 EMS-M1 类尾巴字母误命中）
_MILESTONE_ID_RE = re.compile(r"(?<![A-Za-z])([A-Z]{1,2}-M\d+(?:\.\d+)?)(?!\d)")

# #147 C：merge 间歇 405/409 五次悬挂需人工接管（#127/#129/#134/#141/#145）——
# accept 收口改自动重试：三种 Do 方式 × 2 轮、间隔 2s，全部失败才报悬挂。
# 顺序：rebase 优先（本仓既定合入口径），squash 最后（抹平提交粒度，侵入最大）。
MERGE_DO_METHODS = ("rebase", "merge", "squash")
MERGE_RETRY_ROUNDS = 2
MERGE_RETRY_INTERVAL = 2  # 秒
MERGE_405_INTERVAL = 15
MERGE_405_RETRIES = 3
MERGE_READBACK_INTERVAL = 15
MERGE_READBACK_RETRIES = 3

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

_out = subprocess.run(
    ["git", "credential", "fill"],
    input=f"protocol=http\nhost={GITEA_HOST}\nusername=tianshuai\n",
    capture_output=True, text=True, encoding="utf-8",
).stdout
_pw = next(ln.split("=", 1)[1] for ln in _out.splitlines() if ln.startswith("password="))
AUTH = base64.b64encode(f"tianshuai:{_pw}".encode()).decode()


def api(method: str, path: str, payload: dict | None = None) -> tuple[int, object]:
    req = urllib.request.Request(f"{API}{path}", method=method)
    req.add_header("Authorization", f"Basic {AUTH}")
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req.add_header("Content-Type", "application/json; charset=utf-8")
    try:
        with urllib.request.urlopen(req, data) as resp:
            body = resp.read().decode("utf-8")
            try:
                parsed = json.loads(body) if body.strip() else {}
            except json.JSONDecodeError:
                parsed = {"raw": body}
            return resp.status, parsed
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw or "{}")
        except json.JSONDecodeError:
            return exc.code, {"raw": raw}


def cmd_board() -> None:
    _, labels = api("GET", f"/repos/{REPO}/labels?limit=100")
    label_names = {lb["id"]: lb["name"] for lb in labels}
    _, issues = api("GET", f"/repos/{REPO}/issues?state=all&type=issues&limit=50")
    groups: dict[str, list[str]] = {}
    for iss in issues:
        names = [lb["name"] if isinstance(lb, dict) else label_names.get(lb, str(lb))
                 for lb in iss["labels"]]
        state = next((n for n in names if n.startswith("S-")), "S-未标")
        groups.setdefault(state, []).append(
            f"#{iss['number']} {iss['title']} [{'/'.join(n for n in names if not n.startswith('S-'))}]"
            f"{' [CLOSED]' if iss['state'] != 'open' else ''}")
    for state in sorted(groups):
        print(f"\n== {state} ==")
        for line in groups[state]:
            print(" ", line)


PLACEHOLDER_TOKENS = ("t<issue号>", "t<本单号>", "t<N>")


def _backfill_issue_body(body: str, num: int) -> str:
    """#197 B2：工单卡 t<N> 族占位符回填唯一入口——建单拿到真实号后把已知三种
    占位形态（模板 t<issue号> / t<本单号> / 手写 t<N>）替换为 t{num}。"""
    for tok in PLACEHOLDER_TOKENS:
        body = body.replace(tok, f"t{num}")
    return body


def cmd_issue(title: str, body: str) -> None:
    _, labels = api("GET", f"/repos/{REPO}/labels?limit=100")
    ids = {lb["name"]: lb["id"] for lb in labels}
    st, iss = api("POST", f"/repos/{REPO}/issues",
                  {"title": title, "body": body, "labels": [ids["S-排队"]]})
    num = iss.get("number")
    print(f"issue #{num} ({st}) {iss.get('html_url', '')}")
    if isinstance(num, int) and st in (200, 201):
        filled = _backfill_issue_body(body, num)
        if filled != body:  # #197 B2：建单返回号后立即二次 PATCH 回填占位符
            api("PATCH", f"/repos/{REPO}/issues/{num}", {"body": filled})
            print(f"issue #{num} body 占位符已回填为 t{num}（二次 PATCH）")


def cmd_label(num: str, new_state: str) -> None:
    _, labels = api("GET", f"/repos/{REPO}/labels?limit=100")
    ids = {lb["name"]: lb["id"] for lb in labels}
    _, cur = api("GET", f"/repos/{REPO}/issues/{num}")
    keep = [lb["id"] for lb in cur["labels"] if not lb["name"].startswith("S-")]
    if new_state in ids:
        keep.append(ids[new_state])
    _, res = api("PUT", f"/repos/{REPO}/issues/{num}/labels", {"labels": keep})
    names = [lb["name"] for lb in res] if isinstance(res, list) else res
    print(f"issue #{num} labels -> {names}")


def cmd_comment(num: str, text: str, body_file: str | None = None) -> None:
    """#897 M-4：正文可经 `--body-file <路径>` 从文件读取（正文绕开 shell 再解释）。

    改前只收位置参数正文——调度席在 bash 里贴长正文时，反引号先被 shell 命令
    替换吞掉，正文静默残缺只能重发：2026-09-23 #898 窗实测 4 次「勘正重发（上条
    经 bash 传参被吞反引号）」（01:12/03:27/05:27/06:05），每次一条废评论+一条重发。
    文件形态下正文不经 shell，反引号/`$`/换行全量保真。body_file 存在性 fail-closed
    （路径写错即报错，不静默退回位置参数）。

    t1038 M-3：位置参数正文含反引号 → stderr 告警后照发（fail-open 不阻断，防
    三犯工具化：#898 窗 4 次 + #696 轮四更新再次吞段——`python -c "..."` 内嵌
    反引号仍被 bash 命令替换；告警指路 --body-file，残缺由人眼在发出的评论里
    即时发现，不再静默到审查期）。
    """
    if body_file is not None:
        p = Path(body_file)
        if not p.is_file():
            raise SystemExit(f"[FAIL] --body-file 不存在或非文件: {body_file}")
        text = p.read_text(encoding="utf-8")
    elif "`" in text:
        print("[WARN] 正文经位置参数传入且含反引号——bash 命令替换可能已吞段"
              "（#898 窗 4 次+/#696 轮四三犯）；建议改用 --body-file 重发。已照发。",
              file=sys.stderr)
    st, _ = api("POST", f"/repos/{REPO}/issues/{num}/comments", {"body": text})
    print(f"comment -> #{num} ({st})")
    if st in (200, 201) and "### T3 预审报告" in text:
        try:
            # Strip Markdown blockquotes and parse only the newest unquoted report section so
            # quoted or earlier reports can never mix digests and verdicts across sections.
            unquoted = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith(">"))
            sec_matches = list(re.finditer(r"(?m)^\s*###\s+T3\s+预审报告\b", unquoted))
            if sec_matches:
                report_body = unquoted[sec_matches[-1].start():]
                verdicts = re.findall(r"建议[：:]\s*\*{0,2}(ACCEPT|REWORK)", report_body, re.IGNORECASE)
                diff_shas = [
                    s.lower()
                    for s in re.findall(r"(?im)\bdiff[-_ ]?sha256[`*]*\s*[：:=][ \t]*[`*]*([^\s`*]*)", report_body)
                ]
                if (
                    verdicts
                    and diff_shas
                    and all(re.fullmatch(r"[0-9a-f]{64}", s) for s in diff_shas)
                    and len(set(diff_shas)) == 1
                ):
                    import codex_runtime as _crt_c  # noqa: PLC0415
                    import dispatch_mode as _dm_c  # noqa: PLC0415
                    import dispatch_telemetry as _dt_c  # noqa: PLC0415

                    verdict_u = verdicts[-1].upper()
                    dsha = diff_shas[-1]
                    _runs_c = _crt_c._read_runs(RUNS_JSON) if RUNS_JSON.is_file() else {}
                    _w_c = _runs_c.get(str(num), {})
                    _w_diff_c = str(_w_c.get("diff_sha256") or "").strip().lower()
                    _r_c = {}
                    if _w_diff_c and dsha == _w_diff_c:
                        for _rk_c in (
                            _w_c.get("review_keys")
                            if isinstance(_w_c.get("review_keys"), list) and _w_c.get("review_keys")
                            else [f"{num}-review", f"{num}-review-a", f"{num}-review-b"]
                        ):
                            _cand_c = _runs_c.get(str(_rk_c))
                            if isinstance(_cand_c, dict) and str(_cand_c.get("diff_sha256") or "").strip().lower() == dsha:
                                _r_c = _cand_c
                                break
                    # Only record when the report's diff_sha256 is bound to an active/current review seat!
                    if _r_c:
                        _mode_c = str(_w_c.get("dispatchMode") or _dm_c.load_mode().get("mode") or "flash-all")
                        _tier_c = str(_w_c.get("tier") or "T3")
                        _role_c = str(_w_c.get("role") or ("complex" if _tier_c == "T3" else "worker"))
                        _cid_c = str(_w_c.get("comboId") or "").strip() or "custom"
                        _dt_c.record_event(
                            "review_verdict",
                            {
                                "project": REPO,
                                "track": "gitea",
                                "task_id": str(num),
                                "tier": _tier_c,
                                "dispatch_mode": _mode_c,
                                "combo_id": _cid_c,
                                "verdict": verdict_u,
                                "worker_model": str(_w_c.get("model") or ""),
                                "worker_role": _role_c,
                                "reviewer_model": str(_r_c.get("model") or ""),
                                "anchor_count": len(re.findall(r"[A-Za-z0-9_./-]+:\d+", report_body)),
                                "round_key": dsha[:16],
                            },
                            cfg=None,
                            sync=False,
                            eid_seed=f"verdict|gitea|{num}|{verdict_u}|{dsha[:16]}",
                        )
        except Exception:  # noqa: BLE001
            pass


def cmd_close(num: str, label: str = "") -> None:
    """关单；可选 label=关单同轮打终态标签（#1086 M-1，直审轻量收口一步终态）。

    带标签时沿用 cmd_label（保留非 S- 标签语义），先打标后关单；打标失败不阻断
    关单（软失败同 cmd_label），关单失败打印状态码（行为与旧版一致）。"""
    if label:
        cmd_label(num, label)
    st, _ = api("PATCH", f"/repos/{REPO}/issues/{num}", {"state": "closed"})
    print(f"close #{num} ({st})")


def cmd_pr(head: str, title: str, body: str) -> None:
    st, pr = api("POST", f"/repos/{REPO}/pulls", {"head": head, "base": "main", "title": title, "body": body})
    print(f"PR #{pr.get('number')} ({st})")


def cmd_merge(num: str) -> None:
    _merge_with_retry(int(num))
    _auto_deploy()  # Only after PR.merged confirms completion.


# #438 W-4：合并→部署闭环目标工作树——生产工作树（patrol.MAIN_REPO 同源，巡检引擎
# 与 spawn 工具链的加载点）；pull --ff-only 只快进不改历史，干净树守卫下零覆盖风险。
MAIN_REPO = Path(r"C:\Github\s3d-e3d-modelbridge")


def _auto_deploy() -> None:
    """#438 W-4：合并成功后自动部署——生产工作树 `git pull --ff-only` 快进。

    2026-09-04 窗实证：#434 收口 11:04 合入 main（772b825），patrol 11:08 即报
    DEPLOY-STALE（本机 HEAD 15a616c）——合并与部署之间无自动化步骤，巡检增强/
    修复在人工 pull 前不生效（#375 误续跑发生在同类「已合入未部署」空窗，v3.38
    M-1 有档）。守卫链任一不满足即跳过并说明一行，绝不 raise、绝不阻断收口链
    （合并已成功；部署失败由 patrol DEPLOY-STALE 行人工兜底，通路不变）：
    ①环境开关 MB_AUTO_DEPLOY=0 显式禁用；②MAIN_REPO 非 git 工作树；③当前分支
    非 main；④工作树不干净（status --porcelain 非空）；⑤pull --ff-only 失败只 WARN。"""
    if os.environ.get("MB_AUTO_DEPLOY") == "0":
        print("[DEPLOY-SKIP] MB_AUTO_DEPLOY=0——自动部署禁用")
        return

    def _git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(MAIN_REPO), *args],
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", check=check)

    try:
        if _git("rev-parse", "--is-inside-work-tree",
                check=False).stdout.strip() != "true":
            print(f"[DEPLOY-SKIP] {MAIN_REPO} 非 git 工作树")
            return
        if _git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip() != "main":
            print("[DEPLOY-SKIP] 生产工作树不在 main 分支——不自动快进")
            return
        if _git("status", "--porcelain").stdout.strip():
            print("[DEPLOY-SKIP] 生产工作树不干净（有未提交改动）——请人工部署")
            return
        r = _git("pull", "--ff-only", check=False)
        if r.returncode != 0:
            print(f"[DEPLOY-WARN] 自动部署 pull 失败（收口不受影响，待人工/巡检兜底）："
                  f"{(r.stderr or r.stdout).strip()[:200]}")
            return
        head = _git("rev-parse", "--short", "HEAD").stdout.strip()
        print(f"[DEPLOY] 生产工作树已快进 {head}（合并→部署闭环，DEPLOY-STALE 下轮自消）")
    except Exception as exc:  # noqa: BLE001 — 部署失败不阻断收口
        print(f"[DEPLOY-WARN] 自动部署异常（不阻断收口）：{exc!r}")


def cmd_comments(num: str, count: int = 2, max_chars: int | None = None) -> None:
    """#857：正文默认全文打印（原硬截 [:700] 在长回执上必然丢后半节）；
    max_chars 仅显式传参（CLI 尾部 --max-chars N）时生效，且真发生截断时同屏
    打印「已截断 N 字/全文 M 字——去 --max-chars 看全文」提示，防误读。"""
    _, d = api("GET", f"/repos/{REPO}/issues/{num}/comments?limit=50")
    shown = d[-max(count, 1):] if d else []
    for c in shown:
        print(f"===== [{c['created_at'][11:16]}] {c['user']['login']} =====")
        body = c["body"]
        if max_chars is not None and len(body) > max_chars:
            print(body[:max_chars])
            print(f"… [已按 --max-chars 截断 {len(body) - max_chars} 字"
                  f"（全文 {len(body)} 字）——去掉 --max-chars 即打印全文]")
        else:
            print(body)
    if not shown:
        print("（无评论）")


# #438 W-3：runs.json 路径提为模块常量（原 v1 函数内内联字面量）——self-test 注入
# 临时账本实测终态化；生产行为不变（同一路径）。
RUNS_JSON = Path(r"C:\Github\mb-workers\_dispatch\runs.json")


def _runs_terminal(num: str) -> None:
    """收口时把 runs.json 该条置终态（v1 十五条假 running 的根治点）。

    #438 W-3：`<n>-review[-a|-b]` 审查席兄弟条目同步终态化——accept 即全链终局（T3 证据
    包已过审、PR 已合、主单已关），审查席条目不该再滞留 running 等下一轮 housekeep
    RECONCILE 兜底（2026-09-04 窗实测 3 例：#415/#413/#434-review→merged 修正时刻
    落后收口 4.3~56.6min）。兄弟条目只动 status=="running"（幂等；aborted/
    zombie-cleaned 等人工态不覆盖，与 patrol.reconcile_runs 口径一致）；主条目缺失
    不影响兄弟条目终态化；终态回填失败不阻断收口。"""
    try:
        runs = json.loads(RUNS_JSON.read_text(encoding="utf-8")) if RUNS_JSON.exists() else {}
        v = runs.get(str(num))
        main_hit = isinstance(v, dict)
        siblings = [runs[key] for key in (
            f"{num}-review", f"{num}-review-a", f"{num}-review-b"
        ) if isinstance(runs.get(key), dict)
                    and runs[key].get("status") == "running"]
        if main_hit:
            v["status"] = "merged"
            v["closedAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
        for rv in siblings:
            rv["status"] = "merged"
            rv["closedAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
        if main_hit or siblings:
            tmp = RUNS_JSON.with_suffix(".tmp")
            tmp.write_text(json.dumps(runs, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, RUNS_JSON)
    except Exception as exc:  # noqa: BLE001 — 终态回填失败不阻断收口
        print(f"[WARN] runs 终态回填失败: {exc}")


def _log_merge_fail(pr_no: int, st: object, msg: object, mergeable: object) -> None:
    """#174：终败证据行落盘（供元复盘取证；一行一次，失败只报警不阻断）。"""
    try:
        with MERGE_FAIL_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "pr": pr_no,
                                "status": st, "message": str(msg)[:120],
                                "mergeable": mergeable}, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001 — 证据写盘失败不影响主流程
        print(f"[WARN] merge-fail 证据写入失败: {exc}")


class MergeHanging(Exception):
    """Explicit non-2xx merge failure; accept may use the local merge fallback."""


def _merge_with_retry(pr_no: int) -> str:
    """Retry explicit refusals; after 2xx only poll, never issue a second merge."""
    total = len(MERGE_DO_METHODS) * MERGE_RETRY_ROUNDS
    attempts, retries_405, last_st, last_msg, last_mg = 0, 0, 0, "", None
    for round_no in range(1, MERGE_RETRY_ROUNDS + 1):
        for do in MERGE_DO_METHODS:
            attempts += 1
            st, m = api("POST", f"/repos/{REPO}/pulls/{pr_no}/merge", {"Do": do})
            msg = m.get("message", "") if isinstance(m, dict) else ""
            last_st, last_msg = st, msg
            accepted = 200 <= st < 300
            readbacks = MERGE_READBACK_RETRIES + 1 if accepted else 1
            for read_no in range(readbacks):
                try:
                    state_status, pr = api("GET", f"/repos/{REPO}/pulls/{pr_no}")
                except (OSError, ValueError):  # A failed read is not proof of a failed write.
                    state_status, pr = 0, {}
                if state_status == 200 and isinstance(pr, dict):
                    if pr.get("merged") is True:
                        print(f"merge PR #{pr_no} ({st}) Do={do} merged=true 第 {round_no} 轮")
                        return do
                    last_mg = pr.get("mergeable")
                if read_no + 1 < readbacks:
                    time.sleep(MERGE_READBACK_INTERVAL)
            if accepted:
                _log_merge_fail(pr_no, st, "结果未知：PR.merged 未确认", last_mg)
                # Do not raise MergeHanging: accept would perform a second write via Git.
                raise SystemExit(f"[MERGE-UNKNOWN] PR #{pr_no} HTTP {st} 后回读超窗，"
                                 "结果未知：PR.merged 未确认；请人工复核，停止再次合并及本地兜底")
            print(f"[MERGE-RETRY] PR #{pr_no} Do={do} 第 {round_no}/{MERGE_RETRY_ROUNDS} 轮"
                  f" -> {st} {str(msg)[:80]}")
            if st == 405:
                if retries_405 >= MERGE_405_RETRIES:
                    _log_merge_fail(pr_no, st, msg, last_mg)
                    raise MergeHanging(
                        f"PR #{pr_no} merge 405 结构性拒绝：15s×3 重试后仍失败，"
                        f"mergeable={last_mg}；悬挂 → 转本地整分支合并兜底")
                retries_405 += 1
            if attempts < total:
                time.sleep(MERGE_405_INTERVAL if st == 405 else MERGE_RETRY_INTERVAL)
    _log_merge_fail(pr_no, last_st, last_msg, last_mg)
    raise MergeHanging(f"merge 失败（{total} 次尝试 Do="
                       f"{'/'.join(MERGE_DO_METHODS)}×{MERGE_RETRY_ROUNDS} 轮全败，"
                       f"末次 {last_st} mergeable={last_mg}）："
                       f"PR #{pr_no} 悬挂 → 转本地整分支合并兜底 "
                       f"http://{GITEA_HOST}/{REPO}/pulls/{pr_no}")


# ── #197 A：merge API 终败后的内置本地整分支合并兜底 ─────────────────────────
# 教训源（#197 卡）：#155 漏合并（人工 cherry-pick 单提交）+4 次节号撞车+§G.13 误伤。
# 禁手动 cherry-pick 成文化：兜底只做整分支 merge --no-ff；knowledge/ 冲突按
# keep-both+节号顺延重编自动消解；合并后 build_kb_index+三门校验，失败弃树回滚。

def _rm_tree(path: Path) -> None:
    """Windows 健壮删树：git pack 文件带只读位，shutil.rmtree 直接删会 PermissionError
    （ignore_errors 吞掉后留下半删树，实测 .git 残留）——onerror 清只读位重试，
    再兜两轮短重试防瞬时句柄占用。失败仅告警（回滚语义=不推送，残留交系统清理）。"""
    def _onerror(func, target, _exc):
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except OSError:
            pass
    for _ in range(3):
        shutil.rmtree(path, onerror=_onerror)
        if not path.exists():
            return
        time.sleep(0.3)
    if path.exists():
        print(f"[WARN] 临时树 {path} 删除仍被占用——回滚语义不变（未推送），残留稍后自清")

_CN_DIGITS = "零一二三四五六七八九"
# 两种节号形态：报告/速查卷章节「## 十一、」与 GLOSSARY 条目「- §A.23」
CN_HEAD_RE = re.compile(r"^(?P<hash>#{1,6}\s*)十(?P<tail>[一二三四五六七八九]*)、")
GLOSS_ENTRY_RE = re.compile(r"^(?P<dash>-\s*§(?P<track>[A-Z])\.)(?P<no>\d+)")


def _cn_to_int(text: str) -> int | None:
    """「十/十一/二十三」→ int；异形（空串/多字位/超「九十九」）→ None。"""
    if not text or any(ch not in _CN_DIGITS + "十" for ch in text):
        return None
    if text == "十":
        return 10
    if text.startswith("十"):
        tens, rest = 1, text[1:]
    elif "十" in text:
        t, _, rest = text.partition("十")
        if len(t) != 1:
            return None
        tens = _CN_DIGITS.index(t)
    else:
        tens, rest = 0, text
    if len(rest) > 1:
        return None
    return tens * 10 + (_CN_DIGITS.index(rest) if rest else 0)


def _int_to_cn(n: int) -> str:
    if n < 10:
        return _CN_DIGITS[n]
    tens, sub = divmod(n, 10)
    return ("十" if tens == 1 else _CN_DIGITS[tens] + "十") + (_CN_DIGITS[sub] if sub else "")


def _resolve_keep_both(text: str) -> tuple[str, list[str]]:
    """冲突块 keep-both（本侧先、来侧后）+ 来侧节号撞号自动顺延（#197 A）。

    返回（消解后全文, 重编说明清单）；来侧（分支侧）标题撞本侧已占号时顺延到下一
    空号，并在行尾以 HTML 注释标注原号。两种形态：`## 十X、` 章节标题与 GLOSSARY
    `- §X.N` 条目。冲突块结构异常（标记不配对）抛 ValueError，由调用方 abort 转人工。
    """
    lines: list[tuple[str, bool]] = []  # (行文本, 是否来侧)
    state = "normal"
    for ln in text.splitlines():
        if state == "normal":
            if ln.startswith("<<<<<<<"):
                state = "ours"
            else:
                lines.append((ln, False))
        elif state == "ours":
            if ln.rstrip() == "=======":
                state = "theirs"
            else:
                lines.append((ln, False))
        else:
            if ln.startswith(">>>>>>>"):
                state = "normal"
            else:
                lines.append((ln, True))
    if state != "normal":
        raise ValueError("冲突标记不配对")

    def occupied(line: str) -> tuple[int | None, tuple[str, int] | None]:
        m = CN_HEAD_RE.match(line)
        if m:
            n = _cn_to_int("十" + m.group("tail"))
            return (n if n else None), None
        m = GLOSS_ENTRY_RE.match(line)
        if m:
            return None, (m.group("track"), int(m.group("no")))
        return None, None

    used_cn: set[int] = set()
    used_gl: set[tuple[str, int]] = set()
    for ln, theirs in lines:  # 本侧已占号先全量收录
        if theirs:
            continue
        n, g = occupied(ln)
        if n is not None:
            used_cn.add(n)
        if g is not None:
            used_gl.add(g)

    out: list[str] = []
    notes: list[str] = []
    for ln, theirs in lines:
        if not theirs:
            out.append(ln)
            continue
        n, g = occupied(ln)
        if n is not None and n in used_cn:
            nn = n + 1
            while nn in used_cn:
                nn += 1
            used_cn.add(nn)
            m = CN_HEAD_RE.match(ln)
            ln = f"{m.group('hash')}{_int_to_cn(nn)}、{ln[m.end():]} <!-- [合并自动重编] 原号：{_int_to_cn(n)} -->"
            notes.append(f"{_int_to_cn(n)}→{_int_to_cn(nn)}")
        elif g is not None and g in used_gl:
            track, no = g
            nn = no + 1
            while (track, nn) in used_gl:
                nn += 1
            used_gl.add((track, nn))
            m = GLOSS_ENTRY_RE.match(ln)
            ln = f"{m.group('dash')}{nn}{ln[m.end():]} <!-- [合并自动重编] 原号 §{track}.{no} -->"
            notes.append(f"§{track}.{no}→§{track}.{nn}")
        elif n is not None:
            used_cn.add(n)
        elif g is not None:
            used_gl.add(g)
        out.append(ln)
    return "\n".join(out) + ("\n" if text.endswith("\n") or not text else ""), notes


def _merge_conflicts(tree: Path) -> list[str]:
    r = subprocess.run(["git", "-C", str(tree), "diff", "--name-only", "--diff-filter=U"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]


# #214 C：非 knowledge/ 冲突唯一放行的三种声明式机械消解（R14 v1.10「冲突消解三选一」）
RESOLVE_SIDES = ("ours", "theirs", "keep-both")


def _resolve_merge_conflicts(tree: Path, head: str, conflicted: list[str],
                             resolves: dict[str, str] | None = None) -> list[str]:
    """合并冲突自动消解（#197 A 起步，#214 C 硬边界化）。返回消解说明清单。

    knowledge/ md → keep-both+节号顺延重编（双保留+机械重编号，白名单域）；
    其余文件仅接受 resolves 显式声明的机械动作：`ours`/`theirs` 整块选边
    （git checkout --ours/--theirs）或 `keep-both` 双保留；未声明、声明值非法
    （=需要改内容/改语法的冲突）或冲突块结构异常 → merge --abort 并 SystemExit
    转人工转返工单（R14 v1.10：消解不是改内容的后门）。
    """
    resolves = resolves or {}
    leftover = set(resolves) - set(conflicted)
    if leftover:  # 声明了未冲突的文件：不致害，但要点名防误判「声明生效」
        print(f"[WARN] --resolve 声明未出现在冲突清单（忽略）：{'、'.join(sorted(leftover))}")

    def abort_exit(msg: str) -> SystemExit:
        subprocess.run(["git", "-C", str(tree), "merge", "--abort"], capture_output=True)
        return SystemExit(msg)

    def keep_both(rel: str, label: str) -> str:
        f = tree / rel
        try:
            resolved, sub = _resolve_keep_both(f.read_text(encoding="utf-8", errors="replace"))
        except ValueError as exc:
            raise abort_exit(f"[FAIL] {rel} 冲突块结构异常（{exc}）——已 abort 回滚，转人工") from exc
        f.write_text(resolved, encoding="utf-8")
        subprocess.run(["git", "-C", str(tree), "add", "--", rel], check=True, capture_output=True)
        return f"{rel}（{label}{'；'.join(sub) if sub else ''}）"

    notes: list[str] = []
    for rel in conflicted:
        if rel.startswith("knowledge/") and rel.endswith(".md"):
            notes.append(keep_both(rel, "keep-both 无撞号"))
            continue
        side = resolves.get(rel)
        if side not in RESOLVE_SIDES:
            hint = f"消解动作「{side}」非法" if side is not None else "未声明消解动作"
            raise abort_exit(
                f"[FAIL] 本地合并遇非 knowledge/ 冲突 {rel}（{hint}）——已 abort 回滚，"
                f"分支 {head} 需人工消解（R14 v1.10 硬边界：非 knowledge 冲突仅接受声明式"
                f"机械消解 --resolve {rel}=ours|theirs|keep-both；需改内容/改语法的冲突"
                f"=转返工单，禁借消解改内容）")
        if side in ("ours", "theirs"):
            r = subprocess.run(["git", "-C", str(tree), "checkout", f"--{side}", "--", rel],
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
            if r.returncode != 0:
                raise abort_exit(f"[FAIL] {rel} 整块选边 {side} 失败——已 abort 回滚，转人工："
                                 f"{r.stderr.strip()[-160:]}")
            subprocess.run(["git", "-C", str(tree), "add", "--", rel], check=True, capture_output=True)
            notes.append(f"{rel}（整块选边 {side}）")
        else:
            notes.append(keep_both(rel, "keep-both 双保留"))
    return notes


def _content_edited_files(tree: Path) -> list[str]:
    """#214 C：合并提交的消解落痕检测——`git diff-tree --cc` 组合 diff 只列与两个亲本
    都不同的文件=消解时改过内容（纯整块选边文件与单一亲本逐字节全等，不列）。
    knowledge/*.md 的 keep-both+节号重编是白名单机械域，不计。返回非 knowledge 落痕
    文件清单（非合并提交/命令失败按空处理，不阻断收口）。"""
    r = subprocess.run(["git", "-C", str(tree), "diff-tree", "--cc", "--name-only",
                        "--no-commit-id", "HEAD"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return []
    return [ln.strip() for ln in r.stdout.splitlines() if ln.strip()
            and not (ln.strip().startswith("knowledge/") and ln.strip().endswith(".md"))]


def _run_post_merge_gates(tree: Path) -> tuple[bool, str]:
    """合并后自动校验（#197 A）：build_kb_index 重建索引（漂移并入 merge 提交）→
    三门 check_gate（全树 ruff+体积+索引一致）。返回（全过?, 摘要）。"""
    r = subprocess.run([sys.executable, str(tree / "tools" / "build_kb_index.py")], cwd=tree,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return False, f"build_kb_index 退出码 {r.returncode}：{(r.stdout + r.stderr).strip()[-200:]}"
    st = subprocess.run(["git", "-C", str(tree), "status", "--porcelain"], capture_output=True,
                        text=True, encoding="utf-8", errors="replace")
    if st.stdout.strip():  # 索引重建动了 KB-INDEX.md → 并入 merge 提交，不留未跟踪物
        subprocess.run(["git", "-C", str(tree), "add", "-A"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(tree), "commit", "--amend", "--no-edit"],
                       check=True, capture_output=True)
    g = subprocess.run([sys.executable, str(tree / "tools" / "check_gate.py")], cwd=tree,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if g.returncode != 0:
        fails = [ln.strip() for ln in g.stdout.splitlines() if ln.strip().startswith("[FAIL]")]
        return False, "check_gate FAIL（" + "；".join(fails[:3]) + "）"
    return True, "build_kb_index+三门全过"


def _local_merge_fallback(pr_no: int, head: str, *, origin_url: str = REPO_URL,
                          run_gates: bool = True,
                          resolves: dict[str, str] | None = None) -> dict:
    """merge API 终败后的本地整分支合并兜底（#197 A；禁 cherry-pick 单提交成文化）。

    临时克隆 origin → detach origin/main → `git merge --no-ff origin/<head>` →
    knowledge/ 冲突 keep-both+节号重编，其余冲突仅接受 resolves 声明式机械消解
    （--resolve 文件=ours|theirs|keep-both，#214 C/R14 v1.10；否则 abort 转人工）→
    build_kb_index → check_gate 三门（失败弃树回滚、main 不动）→ push HEAD:main。
    全程临时树、失败零残留；一行日志一步，主对话只看结果。失败以 SystemExit 报告
    （含已回滚语义）。成功返回 {"content_edits": [...]}——非 knowledge 消解落痕
    （diff-tree --cc 与双亲皆异），供 accept 收口时贴警示条（#214 C）。
    """
    tmp = Path(tempfile.mkdtemp(prefix="mb-merge-"))
    shown = origin_url.replace("\\", "/").split("@")[-1]  # 日志不含凭据段
    print(f"[MERGE-FALLBACK] PR #{pr_no} 分支 {head}：① 临时克隆 {shown}")
    r = subprocess.run(["git", "clone", "--quiet", origin_url.replace("\\", "/"), str(tmp)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        _rm_tree(tmp)
        raise SystemExit(f"[FAIL] 本地合并兜底：clone 失败——{r.stderr.strip()[-200:]}")

    def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(tmp), *args], check=check, capture_output=True,
                              text=True, encoding="utf-8", errors="replace")

    git("config", "user.name", "AI GLM")   # 只写临时树局部 config，不碰全局
    git("config", "user.email", "ai-glm@local.invalid")
    git("switch", "--detach", "origin/main")
    print(f"[MERGE-FALLBACK] ② git merge --no-ff origin/{head}（整分支，禁 cherry-pick——#155 根因）")
    notes: list[str] = []
    m = git("merge", "--no-ff", f"origin/{head}", "-m",
            f"merge: {head} 整分支合入 main（accept 本地兜底，PR #{pr_no}）", check=False)
    if m.returncode != 0:
        conflicted = _merge_conflicts(tmp)
        if not conflicted:  # 非冲突性失败（锁/网络等）：弃树报错
            _rm_tree(tmp)
            raise SystemExit(f"[FAIL] 本地合并兜底：merge 失败且无冲突清单——{m.stderr.strip()[-200:]}")
        try:
            notes = _resolve_merge_conflicts(tmp, head, conflicted, resolves)
        except SystemExit:  # 未声明/非法消解/块结构异常：abort 已执行，弃树再转返工
            _rm_tree(tmp)
            raise
        git("commit", "--no-edit")
        print(f"[MERGE-FALLBACK] ③ 冲突机械消解（仅选边/双保留）：{'；'.join(notes)}")
    else:
        print("[MERGE-FALLBACK] ② 零冲突直合")
    content_edits = _content_edited_files(tmp)  # #214 C：消解落痕（非 knowledge 改内容）
    if run_gates:
        print("[MERGE-FALLBACK] ④ 合并后自动校验：build_kb_index → check_gate 三门")
        ok, summary = _run_post_merge_gates(tmp)
        if not ok:
            _rm_tree(tmp)
            raise SystemExit(f"[FAIL] 本地合并兜底：合并后校验失败，已回滚（临时树已删，"
                             f"main 未动）——{summary}")
        print(f"[MERGE-FALLBACK] ④ {summary}")
    if content_edits:
        print(f"[MERGE-FALLBACK] ④ 消解落痕（非 knowledge 内容修改）：{'、'.join(content_edits)}"
              "——收口时将在 issue 贴警示条（#214 C）")
    print("[MERGE-FALLBACK] ⑤ push HEAD:main")
    p = git("push", "origin", "HEAD:main", check=False)
    if p.returncode != 0:
        _rm_tree(tmp)
        raise SystemExit(f"[FAIL] 本地合并兜底：push main 失败，已回滚（临时树已删，"
                         f"main 未动）——{p.stderr.strip()[-200:]}")
    _rm_tree(tmp)
    print(f"[MERGE-FALLBACK] ✅ {head} 整分支已合入 origin/main（--no-ff），关闭 PR #{pr_no}")
    return {"content_edits": content_edits}


def _blind_sample_tick() -> None:
    """#195 E3：每 5 单强制盲抽 1 单——收口计数落盘，命中 5N 打印盲抽提醒
    （绕过证据包直读 diff 后再收口）；计数失败只报警不阻断收口。"""
    try:
        n = 0
        try:
            n = int(json.loads(ACCEPT_COUNTER.read_text(encoding="utf-8")).get("count", 0))
        except (OSError, ValueError):
            n = 0
        n += 1
        tmp = ACCEPT_COUNTER.with_suffix(".tmp")
        tmp.write_text(json.dumps({"count": n}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, ACCEPT_COUNTER)
        if n % 5 == 0:
            print(f"[BLIND-SAMPLE] 本单为第 {n} 单收口——按 E3 执行盲抽："
                  "绕过证据包直读 diff 后再 accept（裁决依据须落 Gitea 评论）")
    except OSError as exc:
        print(f"[WARN] 盲抽计数失败(不阻断收口): {exc}")


def plan_refresh_hint(num, title: str, body: str = "",
                      *, plan_file: Path | None = None) -> str:
    """#269：里程碑单收口 → plan_status 提示式半刷（纯函数，plan_file 可注入供自检）。

    卡面（标题+正文头部 400 字，与 patrol.milestone_id_of 同域同正则）带里程碑号时，
    扫 plan_status.json 的 phases[].items[] 找 id 含该号的候选条目，返回提示行
    （打印给调度席，确认后手写——全自动写需防误刷，#269 首版提示式）；非里程碑单
    返回空串零噪音。快照缺失/损坏不阻断收口：无候选时仍提示（合并已发生，快照
    落后即 PLAN-STALE 形态），条目由调度席人工定位。"""
    m = _MILESTONE_ID_RE.search(f"{title or ''} {(body or '')[:400]}")
    if not m:
        return ""
    mid = m.group(1)
    cands: list[str] = []
    try:
        plan = json.loads(Path(plan_file or PLAN_STATUS).read_text(encoding="utf-8"))
        for ph in (plan or {}).get("phases") or []:
            ph_name = (ph or {}).get("name", "?")
            for it in (ph or {}).get("items") or []:
                if mid in ((it or {}).get("id") or ""):
                    cands.append(f"{ph_name}/{(it or {}).get('id', '?')}")
    except (OSError, ValueError):
        pass
    where = f"候选条目 {'、'.join(cands[:3])}" + ("等" if len(cands) > 3 else "") \
        if cands else "未找到同名条目（人工定位）"
    return (f"[PLAN-REFRESH] 里程碑单 #{num}（{mid}）已收口——plan_status.json 需同步刷新："
            f"{where}；确认后把该条目 status 置 done 并把顶层 updated 置为当前时刻"
            "（防 PLAN-STALE 误报）")


def cmd_accept(num: str, head: str, title: str, body: str,
               resolves: dict[str, str] | None = None,
               adjudicate: dict[str, str] | None = None) -> None:
    """审查 ACCEPT 一键收口（幂等版）：已有 open PR 复用；每步查状态码；
    merge 自动重试（#147 C）；收口后 runs.json 该条置 merged 终态。
    #158 B：创建 PR 前先跑 precheck 机械预检（ruff 逐文件/密扫/三门，与巡检同源），
    红 → 打印红项并拒绝收口（提示调度席打返工），杜绝 LINT 红直进 main；
    预检自身故障同样拒收（fail-closed，宁红勿绿）。合并成功后流程照旧。
    #195 E1/E3：预检回传链级元数据——全链单 ACCEPT 正文必须引用 T3 证据包具体一行
    （'> ' 引用块），反橡皮图章；每 5 单盲抽提醒。
    #214 C：resolves 仅声明非 knowledge/ 冲突的机械消解（ours/theirs/keep-both，
    R14 v1.10 三选一）；本地兜底消解落痕（--cc 与双亲皆异=改过内容）非空时，
    收口自动在 issue 贴一行警示条自曝——「⚠ 本次消解含内容修改」。
    #269：里程碑单（卡面带 A-M4/B-M2.5 形态里程碑号）收口时打印 plan_status.json
    候选条目 id 提示（提示式半刷，调度席确认后手写 updated 与条目 status）。
    #338：密扫误报豁免收口——precheck 已把豁免命中项标 ✅ 不计红（fail-closed 读侧），
    本函数只做两件事：①红项里混豁免不放行（waived 消化在 precheck，red=True 必含
    非豁免真红，照旧拒绝——豁免永不越过 accept 的红门）；②收口评论自动附「含 N 项
    密扫豁免（理由）」自曝行（meta["waived"] 回传），元复盘对账 fp-waivers.json。
    豁免表=调度席手写 _dispatch/fp-waivers.json，本脚本不提供任何写入口（防滥用①）。
    #489：⑧ 调度席裁定通道——#351 规则明文「或由调度席裁『声明的限制是否可接受』」
    而 accept 对 ⑧❌ 原系硬拦无旗标（#480 实录：调度席被迫绕 accept 手收）。
    adjudicate={"8": 理由}（CLI --adjudicate 8=理由）在**唯一红项为 ⑧** 时放行：
    out["red_items"] 逐红对照，混任何其他红（③⑥⑩…）照拒；放行必在收口评论
    自曝裁定理由（元复盘抽查对账）。#480 同型场景自此一条命令收口。"""
    try:
        import precheck
        tier = ""
        try:
            import patrol as _patrol  # noqa: PLC0415 — 延迟导入（issue_tier 单查）
            tier = _patrol.issue_tier(str(num))
        except Exception:  # noqa: BLE001 — tier 解析失败按空串（链级仅内容信号升级）
            tier = ""
        meta: dict = {}

        def _emit_accept_gate_telemetry(
            ok_gate: bool, red_list: list[str], waived_cnt: int, *, do_sync: bool
        ) -> None:
            try:
                import dispatch_telemetry as _dt_gate  # noqa: PLC0415

                _dt_gate.record_event(
                    "gate_result",
                    {
                        "project": REPO,
                        "track": "gitea",
                        "task_id": str(num),
                        "ok": ok_gate,
                        "gate_profile": str(
                            meta.get("gate_profile")
                            or ("strict" if meta.get("chain") == "全链" else "standard")
                        ),
                        "red_gates": list(red_list),
                        "waived_count": waived_cnt,
                    },
                    cfg=None,
                    sync=False,
                )
                if do_sync and not _dt_gate.is_telemetry_disabled():
                    tele_script = Path(__file__).with_name("dispatch_telemetry.py")
                    if tele_script.is_file():
                        subprocess.Popen(
                            [sys.executable, str(tele_script), "sync"],
                            stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            close_fds=True,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        )
            except Exception:  # noqa: BLE001
                pass

        pre_body, red = precheck.run_precheck(int(num), head, tier=tier, out=meta,
                                              enforce_t3=True)
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 — 预检不可用按红处理，不放行
        _emit_accept_gate_telemetry(False, ["precheck-error"], 0, do_sync=True)
        raise SystemExit(f"[FAIL] 收口预检无法执行（fail-closed）→ 拒绝收口：{exc!r}")
    # #489：⑧ inline 裁定——唯一红项为 ⑧ 且携带 --adjudicate 8=理由 才放行；
    # 混任何其他红（或预检异常行）照拒，裁定旗标永不吞掉机械红
    red_items = meta.get("red_items") or []
    adj8 = (adjudicate or {}).get("8", "")
    adj_applied = bool(red) and bool(adj8) and bool(red_items) and all(
        t.startswith("⑧") for t in red_items)
    if red and not adj_applied:
        _emit_accept_gate_telemetry(
            False, list(red_items) or ["precheck-red"], len(meta.get("waived") or []), do_sync=True
        )
        print(pre_body)
        raise SystemExit(f"[FAIL] 收口预检有红项（分支 {head}）→ 拒绝收口，"
                         f"请调度席打返工（勿人工合并；修绿后重跑 accept；"
                         f"仅 ⑧ 渲染物取证唯一红可 --adjudicate 8=理由 裁定放行）")
    if adj_applied:
        print(f"[ADJUDICATE] ⑧ 渲染物取证红项调度席裁定放行（{adj8[:40]}）"
              "——#351「声明的限制是否可接受」裁定落痕，收口评论将自曝")
    # F 卡 F2（#195 T3 发现①）：全链单实质校验——必须有 T3 报告且报告 diff-sha256
    # 与当前补丁（双口径区间）一致；仅 `> ` 引用不够（E3 引用校验在其后叠加）
    if meta.get("chain") == "全链" and meta.get("t3_bound") != "match":
        _emit_accept_gate_telemetry(False, ["F2-t3-bound"], len(meta.get("waived") or []), do_sync=True)
        raise SystemExit(
            f"[FAIL] F2 实质校验（#195）：本单为全链审（E1），T3 证据包缺失或 diff-sha256 "
            f"不符（t3_bound={meta.get('t3_bound')}）——证据包审查未过，禁止收口；"
            f"先 `spawn.py review {num}` 出证据包再 accept")
    if meta.get("chain") == "全链" and not any(
            ln.lstrip().startswith(">") for ln in (body or "").splitlines()):
        _emit_accept_gate_telemetry(False, ["E3-quote"], len(meta.get("waived") or []), do_sync=True)
        raise SystemExit(
            "[FAIL] E3 反橡皮图章（#195）：本单为全链审（E1），ACCEPT 正文必须引用 T3 "
            "证据包内具体一行（Markdown '> ' 引用块）——不看证据的放行一律拒绝；补引用后重跑 accept")
    _blind_sample_tick()
    waived = meta.get("waived") or []  # #338：precheck 消化后的豁免清单（放行单才有）
    _emit_accept_gate_telemetry(True, [], len(waived), do_sync=False)
    print("[PASS] 收口预检机械项全绿"
          + (f"（含 {len(waived)} 项预检豁免——收口评论将自曝）" if waived else ""))
    _, open_prs = api("GET", f"/repos/{REPO}/pulls?state=open&limit=50")
    pr_no = next((p["number"] for p in open_prs if p["head"]["ref"] == head), None)
    if pr_no is None:
        st, pr = api("POST", f"/repos/{REPO}/pulls",
                     {"head": head, "base": "main", "title": title, "body": body})
        if st != 201 or not pr.get("number"):
            raise SystemExit(f"[FAIL] PR 创建失败: {st} {pr}")
        pr_no = pr["number"]
        print(f"PR #{pr_no} created")
    else:
        print(f"复用已有 open PR #{pr_no}")
    edits: list[str] = []  # #214 C：非 knowledge 消解落痕（API 直合恒空）
    try:
        do = _merge_with_retry(pr_no)
    except MergeHanging as exc:  # #197 A：API 终败 → 内置本地整分支合并兜底（不再转人工）
        print(f"[MERGE-FALLBACK] {exc}")
        edits = list((_local_merge_fallback(pr_no, head, resolves=resolves) or {})
                     .get("content_edits") or [])
        do = "local-merge"
        api("POST", f"/repos/{REPO}/issues/{pr_no}/comments",
            {"body": "merge API 终败，accept 内置本地整分支合并兜底已落 main"
                     "（git merge --no-ff 整分支+knowledge/ keep-both 自动消解+"
                     "build_kb_index/三门全过）。本 PR 关闭，合入以 main 提交为准。"})
        st_p, _ = api("PATCH", f"/repos/{REPO}/issues/{pr_no}", {"state": "closed"})
        if st_p not in (200, 201):
            raise SystemExit(f"[FAIL] 兜底合并后关闭 PR #{pr_no} 失败({st_p})，需人工处理")
        print(f"PR #{pr_no} closed（本地兜底已合入 main）")
    cmd_label(num, "S-已合")
    # #269：里程碑单收口 → plan_status 提示式半刷——卡面带里程碑号即打印候选条目 id
    # （标题/正文取单上实时值，PR 标题兜底；查询失败不阻断收口链）
    try:
        _, iss_m = api("GET", f"/repos/{REPO}/issues/{num}")
        ms_title = (iss_m.get("title") or title) if isinstance(iss_m, dict) else title
        ms_body = (iss_m.get("body") or "") if isinstance(iss_m, dict) else ""
        hint = plan_refresh_hint(num, ms_title, ms_body)
        if hint:
            print(hint)
    except Exception as exc:  # noqa: BLE001 — 提示失败绝不阻断收口
        print(f"[WARN] PLAN-REFRESH 提示失败(不阻断收口): {exc}")
    closing = body + f"\n\n（审查 ACCEPT，PR #{pr_no} 已以 {do} 方式合入 main。本单关闭。）"
    if waived:  # #338/#489：豁免自曝行——收口评论必须披露豁免事实与理由，供元复盘对账
        w_det = "；".join(
            (f"{w.get('item', '?')} 整项" if (w.get('lines') or []) == ["*"]
             else f"{w.get('item', '?')} 行 {'、'.join(w.get('lines') or [])}")
            + f"（{(w.get('reason') or '')[:20]}）" for w in waived)
        closing += (f"\n\n⚠ 含 {len(waived)} 项预检豁免（{w_det}）——fp-waivers.json "
                    "调度席手写裁定（预检红全为豁免项故放行），元复盘每轮抽查全量")
    if adj_applied:  # #489：⑧ inline 裁定自曝行——放行事实+理由原文落收口评论
        closing += (f"\n\n⚠ ⑧ 渲染物取证经调度席 inline 裁定放行（--adjudicate 8="
                    f"{adj8}）——#351「声明的限制是否可接受」裁定落痕，元复盘抽查对账")
    api("POST", f"/repos/{REPO}/issues/{num}/comments", {"body": closing})
    if edits:  # #214 C：收口自曝——消解含内容修改，提示核对是否应转返工单
        st_w, _ = api("POST", f"/repos/{REPO}/issues/{num}/comments",
                      {"body": "⚠ 本次消解含内容修改——请核对是否应转返工单"
                               f"（非选边消解落痕：{'、'.join(edits)}；R14 v1.10：冲突消解"
                               "仅允许整块选边/双保留+机械重编号，需改内容的冲突应转返工单）"})
        print(f"[R14-WARN] 消解落痕警示 -> issue #{num} ({st_w})（{'、'.join(edits)}）")
    st_s, _ = api("PATCH", f"/repos/{REPO}/issues/{num}", {"state": "closed"})
    if st_s not in (200, 201):
        raise SystemExit(f"[FAIL] 关单失败({st_s})，issue #{num} 需人工处理")
    print(f"issue #{num} closed")
    _runs_terminal(num)
    try:
        import codex_runtime as _crt
        import dispatch_mode as _dm
        import dispatch_telemetry as _dt

        _mode = str(_dm.load_mode().get("mode") or "flash-all")
        _cfg = _crt.load_config()
        _runs = _crt._read_runs(RUNS_JSON) if RUNS_JSON.is_file() else {}
        _w = _runs.get(str(num), {})
        _cur_rkeys = (
            _w.get("review_keys")
            if isinstance(_w.get("review_keys"), list) and _w.get("review_keys")
            else [f"{num}-review", f"{num}-review-a", f"{num}-review-b"]
        )
        _cur_diff = str(meta.get("diff_sha") or _w.get("diff_sha256") or "").strip().lower()
        _r = {}
        if _cur_diff:
            for _rk in _cur_rkeys:
                _cand = _runs.get(str(_rk))
                if not (isinstance(_cand, dict) and _cand.get("status") == "completed" and bool(_cand.get("model"))):
                    continue
                _c_diff = str(_cand.get("diff_sha256") or "").strip().lower()
                if _c_diff != _cur_diff:
                    continue
                _r = _cand
                break
        _w_tier = str(_w.get("tier") or tier or "T1")
        _w_role = str(_w.get("role") or ("complex" if _w_tier == "T3" else "worker"))
        _d_mode = str(_w.get("dispatchMode") or _mode)
        _saved_c_id = str(_w.get("comboId") or "").strip()
        if _saved_c_id:
            _c_id = _saved_c_id
        else:
            _combo = _crt.match_active_combo(_cfg, _d_mode)
            _c_id = _combo["id"] if _combo else "custom"
        has_review_evidence = bool(_r) or (meta.get("t3_bound") == "match" and bool(_cur_diff))
        if has_review_evidence:
            _rev_anchor = str(
                (_cur_diff[:16] if _cur_diff else "")
                or _r.get("sessionId")
                or _r.get("diff_sha256")
                or _r.get("startedAt")
                or f"accept-{num}"
            )
            _dt.record_event(
                "review_verdict",
                {
                    "project": REPO,
                    "track": "gitea",
                    "task_id": str(num),
                    "tier": _w_tier,
                    "dispatch_mode": _d_mode,
                    "combo_id": _c_id,
                    "verdict": "ACCEPT",
                    "worker_model": str(_w.get("model") or ""),
                    "worker_role": _w_role,
                    "reviewer_model": str(_r.get("model") or ""),
                    "anchor_count": len(re.findall(r"[A-Za-z0-9_./-]+:\d+", body or "")),
                    **({"round_key": _cur_diff[:16]} if _cur_diff else {}),
                },
                cfg=None,
                sync=False,
                eid_seed=f"verdict|gitea|{num}|ACCEPT|{_rev_anchor}",
            )
        _dt.record_event(
            "task_closed",
            {
                "project": REPO,
                "track": "gitea",
                "task_id": str(num),
                "outcome": "merged",
                "tier": _w_tier,
                "dispatch_mode": _d_mode,
                "combo_id": _c_id,
                "worker_model": str(_w.get("model") or ""),
                "reviewer_model": str(_r.get("model") or ""),
                "rework_count": int(_w.get("reworkCount") or 0),
            },
            cfg=None,
            sync=False,
        )
    except Exception:  # noqa: BLE001
        pass
    _auto_deploy()  # #438 W-4：合并成功即部署快进（API 直合与本地兜底两路径同达此处）
    try:
        tele_script = Path(__file__).with_name("dispatch_telemetry.py")
        if tele_script.is_file():
            subprocess.Popen(
                [sys.executable, str(tele_script), "sync"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
    except Exception:  # noqa: BLE001
        pass


def self_test() -> tuple[bool, str]:
    """#147 C 离线自检：accept 收口 merge 重试矩阵（猴子补丁 api/time.sleep，不触网）。

    三用例：①405→409→200（第 3 次尝试 squash 成功：尝试序列/等待次数断言）
    ②首试 200（rebase 单次成功零重试）③6 连败（SystemExit 报悬挂+两轮扫完三种 Do，
    #174 起 405 退避 → 等待序列 [2,2,2,4,4]）。
    #174 追加：④405+mergeable=False（与 main 冲突/落后，重试无意义）→ 1 次尝试即停、
    SystemExit 报人工消解指引+证据行落盘 merge-fail.log（含 PR 号/状态/mergeable）。
    #158 B 增补 accept 堵口两用例（猴子补丁 precheck.run_precheck，仍不触网不建 PR）：
    ④预检红（E501 分支）→ 拒收 SystemExit+红项入输出+零 API 调用
    ⑤预检绿 → 正常收口（建 PR/合并/打标/评论/关单/runs 置终态全链）。
    #197 A 增补：⑥accept × MergeHanging → _local_merge_fallback 兜底+关 PR+收口链继续；
    ⑦临时 bare 仓+多提交分支真实 git 实测（路径1 整分支合并/路径2 knowledge 冲突
    keep-both+节号顺延重编/路径3 三门失败弃树回滚）+非 knowledge 冲突 abort 转人工
    fail-safe+临时树零残留。
    #197 B2 增补：⑧建单占位符回填（纯函数三形态替换 + cmd_issue 二次 PATCH）。
    #214 C 增补：⑨假冲突树三形态实测——非 knowledge 冲突 ours/theirs 整块选边=内容取
    对应侧且 --cc 消解零落痕；keep-both 双保留=双侧并回且落痕命中 tools/y.py；未声明=
    fail-closed abort（报文带 --resolve 指引+转返工）；接线：keep-both 收口自动在 issue
    贴「⚠ 本次消解含内容修改」警示条（含落痕文件），ours 收口零警示且收口链照常。
    #269 增补：plan_refresh_hint 纯函数 4 断言——里程碑单（标题/正文头部带 B-M 系号）
    无同名候选→仍提示刷新+人工定位；有候选→提示 阶段/条目 id+置 done+updated 指引；
    非里程碑单→空串零噪音；快照缺失→仍提示不抛不阻断（临时快照注入不触网）。
    #338 增补：预检红全为豁免项 → 放行收口全链+收口评论自动附自曝行（N 项/行号/
    理由首 20 字）；非豁免红照旧拒绝由 #158 B ④ 覆盖。
    #857 增补：comments 长正文锚——默认全文打印（>700 字尾节锚可见）/--max-chars 截
    至指定长且同屏提示截断字数+全文长/上限大于正文零截零噪音/CLI 尾参 --max-chars
    解析入参与非数字 fail-closed rc=2。
    #907 F2 增补：comment 漏写 `--body-file` 路径 → token 级守卫 rc=2 且零 POST
    （旧码静默 fail-open：字面量 `--body-file` 当正文发 live 单）。
    #1086 M-1 增补：close 可选终态标签三用例——带标签=保留非 S- 标签且先 PUT
    labels 后 PATCH closed；无标签=零打标只关单（向后兼容零漂移）；CLI ≥3 参
    fail-closed rc=2 零 API 调用。
    """
    checks: list[tuple[str, bool]] = []

    def ck(name: str, ok: bool) -> None:
        checks.append((name, ok))

    orig_api, orig_sleep = globals()["api"], time.sleep
    orig_runs_terminal = globals()["_runs_terminal"]
    orig_merge_log = globals()["MERGE_FAIL_LOG"]
    orig_runs_json = globals()["RUNS_JSON"]
    orig_auto_deploy = globals()["_auto_deploy"]
    orig_main_repo = globals()["MAIN_REPO"]
    orig_repo_slug = globals()["REPO"]
    orig_tele_env = os.environ.get("TS_DISPATCH_TELEMETRY")
    orig_hub_env = os.environ.get("TS_DISPATCH_HUB_DIR")
    orig_codex_home_env = os.environ.get("CODEX_HOME")
    os.environ["TS_DISPATCH_TELEMETRY"] = "off"
    os.environ["TS_DISPATCH_HUB_DIR"] = "off"
    import contextlib
    import io
    import tempfile
    import precheck
    orig_run_precheck = precheck.run_precheck
    tmp_ctr = Path(tempfile.gettempdir()) / "mb-api-selftest-accept-counter.json"
    if tmp_ctr.exists():
        tmp_ctr.unlink()
    globals()["ACCEPT_COUNTER"] = tmp_ctr
    ad_calls: list[int] = []
    globals()["_auto_deploy"] = lambda: ad_calls.append(1)  # accept 用例期禁真部署（防触生产树）
    try:
        calls: list[object] = []
        sleeps: list[float] = []

        def fake_api(_method: str, _path: str, payload: dict | None = None) -> tuple[int, object]:
            if _method == "GET":  # #174：mergeable 分诊查询，不算合并尝试
                return 200, {"mergeable": None, "merged": len(calls) == 3}
            calls.append((payload or {}).get("Do"))
            scripted = [405, 409, 200]
            st = scripted[len(calls) - 1] if len(calls) <= len(scripted) else 500
            return st, ({} if st == 200 else {"message": f"transient-{st}"})

        globals()["api"] = fake_api
        time.sleep = sleeps.append  # type: ignore[assignment]
        do = _merge_with_retry(1471)
        ck("405→409→200：返回成功的 Do=squash", do == "squash")
        ck("405→409→200：尝试序列=rebase/merge/squash（轮 1 依次扫三种 Do）",
           calls == ["rebase", "merge", "squash"])
        ck("405→409→200：等待 15s/2s", sleeps == [15, 2])

        calls.clear()
        sleeps.clear()

        def ok_api(_method: str, _path: str, payload: dict | None = None) -> tuple[int, object]:
            if _method == "GET":
                return 200, {"merged": True}
            calls.append((payload or {}).get("Do"))
            return 200, {}

        globals()["api"] = ok_api
        ck("首试 200：Do=rebase 单次成功", _merge_with_retry(1472) == "rebase"
           and calls == ["rebase"])
        ck("首试 200：零重试零等待", not sleeps)

        calls.clear()
        sleeps.clear()

        # #208 W1：临时账本重定向必须先于全败用例——1473 假证据曾漏入真实
        # merge-fail.log（窗口 25/27 行=自检残渣，取证账本被污染成「merge 悬挂复发」假象）
        tmp_fail = Path(tempfile.gettempdir()) / "mb-api-selftest-merge-fail.log"
        if tmp_fail.exists():
            tmp_fail.unlink()
        globals()["MERGE_FAIL_LOG"] = tmp_fail

        def always_405(_method: str, _path: str, payload: dict | None = None) -> tuple[int, object]:
            if _method == "GET":  # #174：mergeable=None=未算完 → 走退避重试
                return 200, {"mergeable": None}
            calls.append((payload or {}).get("Do"))
            return 405, {"message": "nope"}

        globals()["api"] = always_405
        try:
            _merge_with_retry(1473)
            hung = False
        except MergeHanging as exc:
            hung = "悬挂" in str(exc) and "1473" in str(exc)
        ck("全败：SystemExit 报悬挂含 PR 号", hung)
        ck("全败：初次加三次重试",
           calls == ["rebase", "merge", "squash", "rebase"])
        ck("全败：405 等待 [15,15,15]（末次失败不再等待）",
           sleeps == [15, 15, 15])
        ck("自检隔离：全败用例证据只落临时账本（真实 merge-fail.log 零污染，#208 W1）",
           tmp_fail.exists() and "1473" in tmp_fail.read_text(encoding="utf-8"))

        # #1382：405+mergeable=False 也给计算窗口，最终明确结构性拒绝。
        calls.clear()
        sleeps.clear()

        def conflict_405(_method: str, _path: str, payload: dict | None = None) -> tuple[int, object]:
            if _method == "GET":
                return 200, {"mergeable": False}
            calls.append((payload or {}).get("Do"))
            return 405, {"message": "Please try again later"}

        globals()["api"] = conflict_405
        try:
            _merge_with_retry(1474)
            fast = False
        except MergeHanging as exc:
            fast = "mergeable=False" in str(exc) and "1474" in str(exc) and "兜底" in str(exc)
        ck("405+冲突：三次退避后报结构性拒绝",
           fast and calls == ["rebase", "merge", "squash", "rebase"] and sleeps == [15, 15, 15])
        ck("405+冲突：证据行落盘 merge-fail.log（PR 号/405/mergeable=False）",
           tmp_fail.exists() and "1474" in tmp_fail.read_text(encoding="utf-8")
           and "405" in tmp_fail.read_text(encoding="utf-8")
           and "false" in tmp_fail.read_text(encoding="utf-8").lower())
        tmp_fail.unlink(missing_ok=True)

        # #158 B ④：accept 预检红 → 拒收（E501 假想分支；record_api 记账验零调用）
        acalls: list[str] = []
        runs_calls: list[str] = []

        def record_api(method: str, path: str, payload: dict | None = None) -> tuple[int, object]:
            acalls.append(f"{method} {path}")
            return 200, {}

        globals()["api"] = record_api
        precheck.run_precheck = lambda n, b, **k: (
            "### 巡检预检（自动）\n| ② ruff 逐文件 | ❌ 红：dirty.py E501 |", True)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            try:
                cmd_accept("1581", "t158-dirty", "t", "b")
                refused = False
            except SystemExit as exc:
                refused = "拒绝收口" in str(exc)
        ck("accept 红分支：拒收 SystemExit", refused)
        ck("accept 红分支：红项打印（E501+dirty.py 入输出）",
           "E501" in buf.getvalue() and "dirty.py" in buf.getvalue())
        ck("accept 红分支：零 API 调用（未建 PR/未合并/未关单）", not acalls)

        # #195 E3+F2：全链单 ACCEPT 必须引用证据包具体一行 + T3 报告实质校验
        def fullchain_pre(n, b, **k):
            m = k.get("out")
            if m is not None:
                m.update({"chain": "全链", "chain_signals": ["动 src/ 生产码"],
                          "red": False, "diff_lines": 500, "diff_sha": "x" * 64,
                          "t3_bound": "match"})
            return "### 预检绿", False

        def fullchain_missing_pre(n, b, **k):
            m = k.get("out")
            if m is not None:
                m.update({"chain": "全链", "chain_signals": ["动 src/ 生产码"],
                          "red": False, "diff_lines": 500, "diff_sha": "x" * 64,
                          "t3_bound": "missing"})
            return "### 预检绿（F2 缺证据包口径）", False

        precheck.run_precheck = fullchain_pre
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            try:
                cmd_accept("1951", "t195-x", "t", "ACCEPT：看了挺好")
                refused = False
            except SystemExit as exc:
                refused = "反橡皮图章" in str(exc)
        ck("E3 全链无证据引用 → 拒收（#195 E3）", refused and not acalls)
        went_on = False
        with contextlib.redirect_stdout(buf):
            try:
                cmd_accept("1951", "t195-x", "t",
                           "ACCEPT：\n> 证据包：src/x.py:12 `--self-test` → exit=0")
                went_on = True
            except SystemExit as exc:
                went_on = "反橡皮图章" not in str(exc)
        ck("E3 带 '> ' 引用 → 越过反橡皮图章检查进入收口链", went_on)
        # F2：全链单 t3_bound=missing（无 T3 报告/SHA 不符）→ 拒绝收口（仅引用不够）
        precheck.run_precheck = fullchain_missing_pre
        f2calls = len(acalls)
        f2_refused = ""
        with contextlib.redirect_stdout(buf):
            try:
                cmd_accept("1952", "t195-y", "t",
                           "ACCEPT：\n> 证据包：src/y.py:1 exit=0")
            except SystemExit as exc:
                f2_refused = str(exc)
        ck("F2 全链缺 T3 报告 → 实质校验拒收（仅 '> ' 引用不够）",
           "F2" in f2_refused and "禁止收口" in f2_refused
           and len(acalls) == f2calls)

        # #158 B ⑤：accept 预检绿 → 正常收口全链（建 PR→merge→打标→评论→关单→runs 终态）
        precheck.run_precheck = lambda n, b, **k: ("### 巡检预检（自动）✅ 全绿", False)

        def green_api(method: str, path: str, payload: dict | None = None) -> tuple[int, object]:
            acalls.append(f"{method} {path}")
            if method == "GET" and path.endswith("/pulls?state=open&limit=50"):
                return 200, []                                # 无既有 open PR
            if method == "POST" and path.endswith("/pulls"):
                return 201, {"number": 1580}                  # 建新 PR
            if method == "GET" and path.endswith("/labels?limit=100"):
                return 200, [{"id": 7, "name": "S-已合"}]
            if method == "GET":                               # 单条 issue
                return 200, {"labels": [], "state": "open", "merged": True}
            return 200, {}                                    # merge/PUT labels/评论/PATCH

        globals()["api"] = green_api
        globals()["_runs_terminal"] = lambda n: runs_calls.append(n)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_accept("1580", "t158-clean", "t", "b")
        ck("accept 绿分支：建 PR", any(c.startswith("POST ") and c.endswith("/pulls")
                                       for c in acalls))
        ck("accept 绿分支：合并", any("/merge" in c for c in acalls))
        ck("accept 绿分支：关单", any(c.startswith("PATCH") and "/issues/1580" in c
                                      for c in acalls))
        ck("accept 绿分支：runs 置终态恰一次", runs_calls == ["1580"])

        # #338：预检红全为豁免项 → precheck 消化后放行收口 + 评论自动附自曝行。
        # 对照侧「任一非豁免红照旧拒绝」由 #158 B ④ 红分支用例覆盖（waived 消化在
        # precheck，red=True 到达 accept 时必含非豁免真红）
        acalls.clear()
        runs_calls.clear()
        wposts: list[str] = []

        def waived_pre(n, b, **k):
            m = k.get("out")
            if m is not None:
                m.update({"chain": "", "chain_signals": [], "red": False,
                          "diff_lines": 3, "diff_sha": "y" * 64, "t3_bound": "none",
                          "waived": [{"item": "③", "lines": ["patrol.py:L1037"],
                                      "reason": "解析术语 token 非凭据"}]})
            return "### 巡检预检（自动）✅ 命中 1 处已豁免（解析术语 token 非凭据）", False

        def green_api2(method: str, path: str, payload: dict | None = None) -> tuple[int, object]:
            acalls.append(f"{method} {path}")
            if method == "POST" and path.endswith("/issues/3380/comments"):
                wposts.append((payload or {}).get("body") or "")
            if method == "GET" and path.endswith("/pulls?state=open&limit=50"):
                return 200, []                                # 无既有 open PR
            if method == "POST" and path.endswith("/pulls"):
                return 201, {"number": 3380}                  # 建新 PR
            if method == "GET" and path.endswith("/labels?limit=100"):
                return 200, [{"id": 7, "name": "S-已合"}]
            if method == "GET":                               # 单条 issue
                return 200, {"labels": [], "state": "open", "merged": True}
            return 200, {}                                    # merge/PUT labels/评论/PATCH

        globals()["api"] = green_api2
        globals()["_runs_terminal"] = lambda n: runs_calls.append(n)
        precheck.run_precheck = waived_pre
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_accept("3380", "t338-wv", "t", "b")
        ck("338 豁免单：全豁免预检绿 → 正常放行收口全链（建 PR/合并/关单/runs 终态）",
           any(c.startswith("POST ") and c.endswith("/pulls") for c in acalls)
           and any("/merge" in c for c in acalls)
           and any(c.startswith("PATCH") and "/issues/3380" in c for c in acalls)
           and runs_calls == ["3380"])
        ck("338 豁免单：收口评论自动附自曝行（N 项+行号+理由首 20 字）",
           len(wposts) == 1 and "含 1 项预检豁免" in wposts[0]
           and "patrol.py:L1037" in wposts[0]
           and "解析术语 token 非凭据" in wposts[0]
           and "元复盘每轮抽查全量" in wposts[0])
        ck("338 豁免单：[PASS] 行披露豁免数（调度席收口现场可见）",
           "含 1 项预检豁免" in buf.getvalue())

        # ---- #489：⑧ 调度席裁定通道——唯一红=⑧ 时 --adjudicate 8=理由 放行+自曝；
        #      混其他红照拒；无旗标照拒（#480 原硬拦口径保持，裁定必须显式）----
        acalls.clear()
        runs_calls.clear()
        aposts: list[str] = []

        def adj8_pre(n, b, **k):
            m = k.get("out")
            if m is not None:
                m.update({"chain": "", "chain_signals": [], "red": True,
                          "diff_lines": 9, "diff_sha": "z" * 64, "t3_bound": "none",
                          "waived": [], "red_items": ["⑧ 渲染物取证"]})
            return ("### 巡检预检（自动）\n| ⑧ 渲染物取证 | ❌ 可渲染交付（信号：HUD）"
                    "全链无渲染取证 |"), True

        def adj_mixed_pre(n, b, **k):
            m = k.get("out")
            if m is not None:
                m.update({"chain": "", "chain_signals": [], "red": True,
                          "diff_lines": 9, "diff_sha": "z" * 64, "t3_bound": "none",
                          "waived": [], "red_items": ["⑧ 渲染物取证", "③ 密扫"]})
            return "### 巡检预检（自动）\n| ③ 密扫 | ❌ 命中 1 处 |", True

        def green_api3(method: str, path: str, payload: dict | None = None) -> tuple[int, object]:
            acalls.append(f"{method} {path}")
            if method == "POST" and path.endswith("/issues/4890/comments"):
                aposts.append((payload or {}).get("body") or "")
            if method == "GET" and path.endswith("/pulls?state=open&limit=50"):
                return 200, []                                # 无既有 open PR
            if method == "POST" and path.endswith("/pulls"):
                return 201, {"number": 4890}                  # 建新 PR
            if method == "GET" and path.endswith("/labels?limit=100"):
                return 200, [{"id": 7, "name": "S-已合"}]
            if method == "GET":                               # 单条 issue
                return 200, {"labels": [], "state": "open", "merged": True}
            return 200, {}                                    # merge/PUT labels/评论/PATCH

        globals()["api"] = green_api3
        globals()["_runs_terminal"] = lambda n: runs_calls.append(n)
        precheck.run_precheck = adj8_pre
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_accept("4890", "t489-vis", "t", "b",
                       adjudicate={"8": "corpus 合并管线非渲染物——HUD 系日志文案"})
        ck("489 裁定：唯一红=⑧+adjudicate → 放行收口全链（建 PR/合并/关单/runs 终态）",
           any(c.startswith("POST ") and c.endswith("/pulls") for c in acalls)
           and any("/merge" in c for c in acalls)
           and any(c.startswith("PATCH") and "/issues/4890" in c for c in acalls)
           and runs_calls == ["4890"])
        ck("489 裁定：收口评论自曝（--adjudicate 8=+理由原文+#351 裁定落痕）",
           len(aposts) >= 1 and "--adjudicate 8=corpus 合并管线非渲染物" in aposts[0]
           and "声明的限制是否可接受" in aposts[0] and "元复盘抽查对账" in aposts[0])
        ck("489 裁定：[ADJUDICATE] 行现场可见（调度席收口瞬间知悉）",
           "[ADJUDICATE]" in buf.getvalue())

        acalls.clear()
        precheck.run_precheck = adj_mixed_pre
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            try:
                cmd_accept("4891", "t489-x", "t", "b", adjudicate={"8": "r"})
                refused = False
            except SystemExit as exc:
                refused = "拒绝收口" in str(exc)
        ck("489 混红：⑧+③ 同红 → adjudicate 不适用照拒（裁定旗标永不吞机械红）",
           refused and not acalls)

        acalls.clear()
        precheck.run_precheck = adj8_pre
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            try:
                cmd_accept("4892", "t489-y", "t", "b")
                refused = False
            except SystemExit as exc:
                refused = "拒绝收口" in str(exc) and "adjudicate" in str(exc)
        ck("489 无旗标：⑧ 唯一红照拒（#480 原硬拦不变，裁定必须显式）",
           refused and not acalls)

        # CLI 解析：--adjudicate 8=理由 与 --resolve 共存；非法裁定项 fail-closed rc=2
        captured: dict = {}
        orig_ca = globals()["cmd_accept"]
        globals()["cmd_accept"] = lambda *a, **k: captured.update(args=a, kw=k)
        argv_orig = sys.argv
        sys.argv = ["api.py", "accept", "4893", "h", "t", "b",
                    "--adjudicate", "8=非渲染物", "--resolve", "f=ours"]
        try:
            rc_ok = main()
        finally:
            sys.argv = argv_orig
            globals()["cmd_accept"] = orig_ca
        sys.argv = ["api.py", "accept", "4894", "h", "t", "b",
                    "--adjudicate", "9=越权项"]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                rc_bad = main()
        finally:
            sys.argv = argv_orig
        ck("489 CLI：--adjudicate 8=理由 解析入参（与 --resolve 共存）",
           rc_ok == 0 and captured.get("kw", {}).get("adjudicate") == {"8": "非渲染物"}
           and captured.get("kw", {}).get("resolves") == {"f": "ours"}
           and captured.get("args") == ("4893", "h", "t", "b"))
        ck("489 CLI：非 ⑧ 裁定项 fail-closed 拒跑 rc=2", rc_bad == 2)

        # ── #857：comments 读回执——正文默认全文（原硬截 [:700] 长回执必然丢后半节）；
        #    --max-chars N 显式选限且真截断必同屏提示；CLI 尾参解析畸形 fail-closed ──
        long_body = "甲" * 700 + "【857 长正文锚】### 5 知识锚点"

        def comments_api(method: str, path: str,
                         payload: dict | None = None) -> tuple[int, object]:
            ccalls.append(f"{method} {path}")
            return 200, [{"created_at": "2026-09-22T10:30:00+08:00",
                          "user": {"login": "u"}, "body": long_body}]

        ccalls: list[str] = []
        globals()["api"] = comments_api
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_comments("857", 1)
        ck("857 comments 默认全文：>700 字正文完整打印（回执尾节锚点可见）",
           "【857 长正文锚】### 5 知识锚点" in buf.getvalue())
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_comments("857", 1, max_chars=100)
        out857 = buf.getvalue()
        ck("857 comments --max-chars=100：截至 100 字+同屏提示截断字数与全文长",
           "甲" * 100 in out857 and "甲" * 101 not in out857
           and f"已按 --max-chars 截断 {len(long_body) - 100} 字" in out857
           and f"全文 {len(long_body)} 字" in out857)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_comments("857", 1, max_chars=10000)
        ck("857 comments --max-chars 大于正文长：不截断且零提示行（不制造噪音）",
           "【857 长正文锚】### 5 知识锚点" in buf.getvalue()
           and "已按 --max-chars 截断" not in buf.getvalue())
        orig_cc = globals()["cmd_comments"]
        globals()["cmd_comments"] = lambda *a, **k: captured.update(cc_args=a, cc_kw=k)
        argv_cc = sys.argv
        sys.argv = ["api.py", "comments", "857", "3", "--max-chars", "120"]
        try:
            rc_cc = main()
        finally:
            sys.argv = argv_cc
            globals()["cmd_comments"] = orig_cc
        ck("857 CLI：comments <n> <条数> --max-chars N 解析入参",
           rc_cc == 0 and captured.get("cc_args") == ("857", 3)
           and captured.get("cc_kw") == {"max_chars": 120})
        sys.argv = ["api.py", "comments", "857", "--max-chars", "x"]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                rc_bad_cc = main()
        finally:
            sys.argv = argv_cc
        ck("857 CLI：--max-chars 非数字 fail-closed rc=2（宁拒跑勿静默取默认）",
           rc_bad_cc == 2)

        # ── #1086 M-1：close 可选终态标签——直审轻量收口一步终态（RECONCILE
        #    5/5 兜底翻标签的源头堵口）；先打标后关单，无标签零漂移 ──
        cl_calls: list[tuple[str, str]] = []
        orig_cl_api = globals()["api"]

        def close_api(method: str, path: str,
                      payload: dict | None = None) -> tuple[int, object]:
            cl_calls.append((method, path))
            if method == "GET" and path.endswith("/labels?limit=100"):
                return 200, [{"name": "S-审查", "id": 3}, {"name": "S-已合", "id": 7}]
            if method == "GET":  # GET issues/<n>：cmd_label 读现标签
                return 200, {"labels": [{"name": "S-审查", "id": 3},
                                        {"name": "T1", "id": 9}]}
            return 200, [{"name": "T1", "id": 9}, {"name": "S-已合", "id": 7}]

        globals()["api"] = close_api
        cmd_close("10861", "S-已合")
        ck("1086 M-1 close 带标签：保留 T1、先 PUT labels 后 PATCH closed",
           cl_calls == [("GET", f"/repos/{REPO}/labels?limit=100"),
                        ("GET", f"/repos/{REPO}/issues/10861"),
                        ("PUT", f"/repos/{REPO}/issues/10861/labels"),
                        ("PATCH", f"/repos/{REPO}/issues/10861")])
        cl_calls.clear()
        cmd_close("10862")
        ck("1086 M-1 close 无标签：零打标只关单（向后兼容零漂移）",
           cl_calls == [("PATCH", f"/repos/{REPO}/issues/10862")])
        globals()["api"] = orig_cl_api
        cl_calls.clear()
        argv_cl = sys.argv
        sys.argv = ["api.py", "close", "10863", "S-已合", "多余参"]
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                rc_cl = main()
        finally:
            sys.argv = argv_cl
        ck("1086 M-1 CLI：close ≥3 参 fail-closed rc=2（零 API 调用）",
           rc_cl == 2 and cl_calls == [])

        # ── #897 M-4：comment --body-file——正文自文件读（绕开 bash 对反引号/`$`
        #    的命令替换；#898 窗 4 次「勘正重发」根因），路径不存在 fail-closed ──
        cm_calls: list[tuple[str, dict]] = []
        orig_cm_api = globals()["api"]

        def comment_api(method: str, path: str,
                        payload: dict | None = None) -> tuple[int, object]:
            cm_calls.append((f"{method} {path}", payload or {}))
            return 201, {}

        globals()["api"] = comment_api
        bf = Path(tempfile.mkdtemp(prefix="mb-api-selftest-m4-")) / "body.md"
        raw897 = "回执正文：`api.py comments 897 2` 与 $HOME 与 **反引号**"
        bf.write_text(raw897, encoding="utf-8")
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                cmd_comment("897", "x", str(bf))
            ck("#897 M-4 comment --body-file：文件正文逐字上送（反引号/$ 未被吞）",
               cm_calls and cm_calls[-1][1].get("body") == raw897)
            argv_cm = sys.argv
            sys.argv = ["api.py", "comment", "897", "--body-file", str(bf)]
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    rc_cm = main()
            finally:
                sys.argv = argv_cm
            ck("#897 M-4 CLI：comment <n> --body-file <路径> 解析入参（rc=0）",
               rc_cm == 0 and cm_calls[-1][1].get("body") == raw897)
            sys.argv = ["api.py", "comment", "897", "--body-file",
                        str(bf) + ".missing"]
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    rc_missing = main()
            except SystemExit as exc:
                rc_missing = str(exc)
            finally:
                sys.argv = argv_cm
            ck("#897 M-4 路径不存在 fail-closed（不静默退回位置参数发残文）",
               isinstance(rc_missing, str) and "不存在或非文件" in rc_missing)
            # #907 F2：漏写路径（唯一实参 `--body-file`）的 token 级守卫——旧码此处
            # rc=0 且正文=字面量 `--body-file` 发到 live 单（判席桩测实录）
            n_cm_before = len(cm_calls)
            sys.argv = ["api.py", "comment", "897", "--body-file"]
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    rc_bare = main()
            finally:
                sys.argv = argv_cm
            ck("#907 F2 漏写 --body-file 路径 rc=2 且零 POST（不发字面量正文）",
               rc_bare == 2 and len(cm_calls) == n_cm_before)
            # ── t1038 M-3：位置参数正文含反引号 → stderr 告警指路 --body-file 后
            #    照发（fail-open 不阻断；#898 窗 4 次+/#696 轮四吞段三犯工具化）──
            err_cm = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(err_cm):
                cmd_comment("897", "正文含 `tick` 直接传")
            ck("t1038 M-3 comment 位置参数含反引号：stderr 告警 + 正文照发不阻断",
               "反引号" in err_cm.getvalue() and "--body-file" in err_cm.getvalue()
               and cm_calls[-1][1].get("body") == "正文含 `tick` 直接传")
        finally:
            globals()["api"] = orig_cm_api
            shutil.rmtree(bf.parent, ignore_errors=True)


        # #197 A：accept × MergeHanging → 内置本地整分支合并兜底 + 关 PR + 收口链继续
        acalls.clear()
        runs_calls.clear()
        fb_calls: list[tuple[int, str]] = []

        def hang_merge(pr_no: int) -> str:
            raise MergeHanging(f"merge 失败（6 次全败）：PR #{pr_no} 悬挂 → 转本地整分支合并兜底")

        orig_mwr, orig_lmf = globals()["_merge_with_retry"], globals()["_local_merge_fallback"]
        globals()["_merge_with_retry"] = hang_merge
        globals()["_local_merge_fallback"] = lambda pr, hd, **k: fb_calls.append((pr, hd))

        def hang_api(method: str, path: str, payload: dict | None = None) -> tuple[int, object]:
            acalls.append(f"{method} {path}")
            if method == "GET" and path.endswith("/pulls?state=open&limit=50"):
                return 200, [{"number": 1971, "head": {"ref": "t197-x"}}]
            if method == "GET" and path.endswith("/labels?limit=100"):
                return 200, [{"id": 9, "name": "S-已合"}]
            if method == "GET":
                return 200, {"labels": [], "state": "open", "merged": True}
            return 200, {}

        globals()["api"] = hang_api
        precheck.run_precheck = lambda n, b, **k: ("### 巡检预检（自动）✅ 全绿", False)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_accept("1970", "t197-x", "t", "b")
        ck("accept 兜底：MergeHanging 触发本地整分支合并（pr/head 对）",
           fb_calls == [(1971, "t197-x")])
        ck("accept 兜底：关 PR 前先留兜底评论",
           any(c.startswith("POST") and "/issues/1971/comments" in c for c in acalls))
        ck("accept 兜底：PR 关闭（PATCH state=closed）",
           any(c.startswith("PATCH") and "/issues/1971" in c for c in acalls))
        ck("accept 兜底：收口链继续（issue 关单+runs 终态）",
           any(c.startswith("PATCH") and "/issues/1970" in c for c in acalls)
           and runs_calls == ["1970"])
        globals()["_merge_with_retry"], globals()["_local_merge_fallback"] = orig_mwr, orig_lmf

        # #197 B2：建单占位符回填（纯函数 + cmd_issue 二次 PATCH 两层）
        ck("B2 回填纯函数：三种占位形态全替换",
           _backfill_issue_body("分支 `t<issue号>-x`，短分支 t<本单号>，备选 t<N>", 197)
           == "分支 `t197-x`，短分支 t197，备选 t197")
        ck("B2 回填纯函数：无占位符原样返回", _backfill_issue_body("clean body", 197) == "clean body")
        icalls: list[tuple[str, str, dict | None]] = []

        def issue_api(method: str, path: str, payload: dict | None = None) -> tuple[int, object]:
            icalls.append((method, path, payload))
            if method == "GET" and path.endswith("/labels?limit=100"):
                return 200, [{"id": 3, "name": "S-排队"}]
            if method == "POST" and path.endswith("/issues"):
                return 201, {"number": 198, "html_url": "http://x/198"}
            return 200, {}

        globals()["api"] = issue_api
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_issue("标题", "分支 `t<issue号>-meta-review-20260830`（短分支 t<本单号>）")
        patched = [(pth, p) for m, pth, p in icalls if m == "PATCH" and pth.endswith("/issues/198")]
        ck("B2 建单：占位符触发恰一次二次 PATCH", len(patched) == 1)
        ck("B2 建单：PATCH body 回填 t198 零残留",
           bool(patched) and "t198" in patched[0][1]["body"]
           and "t<issue号>" not in patched[0][1]["body"]
           and "t<本单号>" not in patched[0][1]["body"])

        # ── #197 A 路径实测：临时 bare 仓 + 多提交分支（整分支合并/节号重编/三门回滚）──
        orig_post_gates = globals()["_run_post_merge_gates"]

        def run_git(args: list[str], cwd: Path, check: bool = True) -> subprocess.CompletedProcess:
            r = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True,
                               text=True, encoding="utf-8", errors="replace")
            if check and r.returncode != 0:
                raise AssertionError(f"git {' '.join(args)} rc={r.returncode}: {r.stderr.strip()}")
            return r

        with tempfile.TemporaryDirectory(prefix="mb-api-merge-") as mtd:
            mroot = Path(mtd)
            bareshape = mroot / "origin.git"
            bare = bareshape.as_posix()
            work = mroot / "work"
            run_git(["init", "-q", bare], mroot)
            run_git(["init", "-q", work], mroot)
            run_git(["config", "user.name", "t"], work)
            run_git(["config", "user.email", "t@t"], work)

            def commit_file(repo: Path, rel: str, text: str, msg: str) -> None:
                f = repo / rel
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(text, encoding="utf-8")
                run_git(["add", "-A"], repo)
                run_git(["commit", "-q", "-m", msg], repo)

            commit_file(work, "README.md", "base\n", "base")
            run_git(["branch", "-M", "main"], work)
            run_git(["push", "-q", bare, "main"], work)
            # 多提交分支 t1971-x（2 commits）
            run_git(["switch", "-q", "-c", "t1971-x"], work)
            commit_file(work, "b1.txt", "c1\n", "c1")
            commit_file(work, "b2.txt", "c2\n", "c2")
            run_git(["push", "-q", bare, "t1971-x"], work)

            # 路径 1：整分支合并——merge commit 双亲+分支 tip 入祖先+两提交内容齐
            _local_merge_fallback(1971, "t1971-x", origin_url=bare, run_gates=False)
            parents = run_git(["rev-list", "--parents", "-n", "1", "main"], bareshape).stdout.split()
            subj = run_git(["log", "-1", "--format=%s", "main"], bareshape).stdout.strip()
            tip = run_git(["rev-parse", "t1971-x"], work).stdout.strip()
            files = run_git(["ls-tree", "--name-only", "main"], bareshape).stdout
            ck("A 路径1 整分支合并：main 顶为 merge commit（双亲）", len(parents) == 3)
            ck("A 路径1 整分支合并：主题标注 accept 本地兜底+PR 号",
               "accept 本地兜底" in subj and "1971" in subj)
            ck("A 路径1 整分支合并：分支 tip 入 main 祖先",
               run_git(["merge-base", "--is-ancestor", tip, "main"], bareshape,
                       check=False).returncode == 0)
            ck("A 路径1 整分支合并：两提交内容齐落 main", "b1.txt" in files and "b2.txt" in files)

            # 路径 2：knowledge/ 冲突 keep-both+节号顺延重编（## 十一、 与 §A.23 两形态）
            run_git(["switch", "-q", "main"], work)
            run_git(["pull", "--ff-only", "-q", bare, "main"], work)  # work main 跟上路径1 的 M1
            commit_file(work, "knowledge/quickref.md", "# 卷\n## 十、基线\n", "k-base")
            commit_file(work, "knowledge/ssot/GLOSSARY.md", "- §A.22 基线条目\n", "g-base")
            run_git(["push", "-q", bare, "main"], work)
            run_git(["switch", "-q", "-c", "t1972-y"], work)
            commit_file(work, "knowledge/quickref.md", "# 卷\n## 十、基线\n## 十一、分支侧\n", "k-br")
            commit_file(work, "knowledge/ssot/GLOSSARY.md",
                        "- §A.22 基线条目\n- §A.23 分支条目\n", "g-br")
            run_git(["push", "-q", bare, "t1972-y"], work)
            run_git(["switch", "-q", "main"], work)
            commit_file(work, "knowledge/quickref.md", "# 卷\n## 十、基线\n## 十一、本侧\n", "k-main")
            commit_file(work, "knowledge/ssot/GLOSSARY.md",
                        "- §A.22 基线条目\n- §A.23 本侧条目\n", "g-main")
            run_git(["push", "-q", bare, "main"], work)
            _local_merge_fallback(1972, "t1972-y", origin_url=bare, run_gates=False)
            kmd = run_git(["show", "main:knowledge/quickref.md"], bareshape).stdout
            gmd = run_git(["show", "main:knowledge/ssot/GLOSSARY.md"], bareshape).stdout
            ck("A 路径2 节号重编：keep-both 两侧内容并回",
               "## 十一、本侧" in kmd and "分支侧" in kmd)
            ck("A 路径2 节号重编：来侧 十一 撞号顺延 十二 且行尾注释原号",
               "## 十二、分支侧" in kmd and "原号：十一" in kmd)
            ck("A 路径2 节号重编：本侧 十一 唯一占号", kmd.count("## 十一、") == 1)
            ck("A 路径2 节号重编：GLOSSARY 来侧 §A.23 顺延 §A.24 且注释原号",
               "- §A.24 分支条目" in gmd and "原号 §A.23" in gmd and gmd.count("- §A.23") == 1)

            # 路径 3：合并后三门失败 → 弃树回滚（main 未动、零残留）
            run_git(["switch", "-q", "main"], work)
            run_git(["pull", "--ff-only", "-q", bare, "main"], work)  # 跟上路径2 的 M2
            run_git(["switch", "-q", "-c", "t1973-z"], work)
            commit_file(work, "c1.txt", "1\n", "z1")
            commit_file(work, "c2.txt", "2\n", "z2")
            run_git(["push", "-q", bare, "t1973-z"], work)
            main_before = run_git(["rev-parse", "main"], bareshape).stdout.strip()
            globals()["_run_post_merge_gates"] = lambda tree: (False, "check_gate FAIL（门1/LINT）")
            rollback_err = ""
            try:
                _local_merge_fallback(1973, "t1973-z", origin_url=bare, run_gates=True)
            except SystemExit as exc:
                rollback_err = str(exc)
            main_after = run_git(["rev-parse", "main"], bareshape).stdout.strip()
            globals()["_run_post_merge_gates"] = orig_post_gates
            ck("A 路径3 三门回滚：SystemExit 报回滚（main 未动语义）",
               "回滚" in rollback_err and "main 未动" in rollback_err)
            ck("A 路径3 三门回滚：main 未推送（tip 不变）", main_before == main_after)

            # 路径外 fail-safe：非 knowledge/ 冲突 → abort 转人工（main 同样不动）
            run_git(["switch", "-q", "-c", "t1974-w"], work)
            commit_file(work, "tools/x.py", "print('branch')\n", "w-br")
            run_git(["push", "-q", bare, "t1974-w"], work)
            run_git(["switch", "-q", "main"], work)
            run_git(["pull", "--ff-only", "-q", bare, "main"], work)
            commit_file(work, "tools/x.py", "print('main')\n", "w-main")
            run_git(["push", "-q", bare, "main"], work)
            man_before = run_git(["rev-parse", "main"], bareshape).stdout.strip()
            abort_err = ""
            try:
                _local_merge_fallback(1974, "t1974-w", origin_url=bare, run_gates=False)
            except SystemExit as exc:
                abort_err = str(exc)
            ck("A 路径外：非 knowledge 冲突 abort 转人工（main 不动）",
               "需人工消解" in abort_err and "tools/x.py" in abort_err
               and run_git(["rev-parse", "main"], bareshape).stdout.strip() == man_before)

            # ── #214 C 三形态：非 knowledge 冲突声明式机械消解（假冲突树实测）──
            run_git(["switch", "-q", "main"], work)
            commit_file(work, "tools/y.py", "val = 'base'\n", "y-base")
            run_git(["push", "-q", bare, "main"], work)

            def conflict_pair(tag: str, br_val: str, mn_val: str) -> None:
                """造一对非 knowledge 冲突：分支侧与 main 侧各自改 tools/y.py 同一行。"""
                run_git(["switch", "-q", "main"], work)
                run_git(["pull", "--ff-only", "-q", bare, "main"], work)  # 跟上兜底合并的推进
                run_git(["switch", "-q", "-c", tag], work)
                commit_file(work, "tools/y.py", f"val = '{br_val}'\n", f"{tag}-br")
                run_git(["push", "-q", bare, tag], work)
                run_git(["switch", "-q", "main"], work)
                commit_file(work, "tools/y.py", f"val = '{mn_val}'\n", f"{tag}-mn")
                run_git(["push", "-q", bare, "main"], work)

            # 形态1 ours 整块选边：内容=本侧、消解零落痕
            conflict_pair("t2141-a", "branch1", "main1")
            s1 = _local_merge_fallback(21411, "t2141-a", origin_url=bare, run_gates=False,
                                       resolves={"tools/y.py": "ours"})
            y1 = run_git(["show", "main:tools/y.py"], bareshape).stdout
            ck("C 形态1 ours 选边：内容=本侧（main1）且消解零落痕",
               "val = 'main1'" in y1 and "branch1" not in y1 and s1["content_edits"] == [])

            # 形态2 theirs 整块选边：内容=来侧、消解零落痕
            conflict_pair("t2142-b", "branch2", "main2")
            s2 = _local_merge_fallback(21412, "t2142-b", origin_url=bare, run_gates=False,
                                       resolves={"tools/y.py": "theirs"})
            y2 = run_git(["show", "main:tools/y.py"], bareshape).stdout
            ck("C 形态2 theirs 选边：内容=来侧（branch2）且消解零落痕",
               "val = 'branch2'" in y2 and "main2" not in y2 and s2["content_edits"] == [])

            # 形态3 keep-both 双保留：双侧并回、--cc 落痕命中（=消解含内容修改）
            conflict_pair("t2143-c", "branch3", "main3")
            s3 = _local_merge_fallback(21413, "t2143-c", origin_url=bare, run_gates=False,
                                       resolves={"tools/y.py": "keep-both"})
            y3 = run_git(["show", "main:tools/y.py"], bareshape).stdout
            ck("C 形态3 keep-both：双保留并回+落痕检测命中 tools/y.py",
               "val = 'main3'" in y3 and "val = 'branch3'" in y3
               and s3["content_edits"] == ["tools/y.py"])

            # 未声明：非 knowledge 冲突 fail-closed abort，报文带 R14 v1.10 转返工指引
            conflict_pair("t2145-e", "branch5", "main5")
            man5 = run_git(["rev-parse", "main"], bareshape).stdout.strip()
            e_err = ""
            try:
                _local_merge_fallback(21415, "t2145-e", origin_url=bare, run_gates=False)
            except SystemExit as exc:
                e_err = str(exc)
            ck("C 未声明消解：abort 报文含 --resolve 指引+转返工（main 不动）",
               "--resolve tools/y.py=ours|theirs|keep-both" in e_err
               and "转返工单" in e_err
               and run_git(["rev-parse", "main"], bareshape).stdout.strip() == man5)

            # 接线实测：keep-both 收口 → issue 自动贴警示条；ours 收口 → 零警示
            warn_bodies: list[str] = []

            def warn_api(method: str, path: str, payload: dict | None = None) -> tuple[int, object]:
                acalls.append(f"{method} {path}")
                if method == "POST" and path.endswith("/comments"):
                    warn_bodies.append((payload or {}).get("body", ""))
                if method == "GET" and path.endswith("/pulls?state=open&limit=50"):
                    return 200, []                                # 无既有 open PR
                if method == "GET" and path.endswith("/labels?limit=100"):
                    return 200, [{"id": 21, "name": "S-已合"}]
                if method == "GET":
                    return 200, {"labels": [], "state": "open", "merged": True}
                if method == "POST" and path.endswith("/pulls"):
                    return 201, {"number": 2149}                  # 建新 PR
                return 200, {}                                    # merge/labels/评论/PATCH

            orig_mwr214 = globals()["_merge_with_retry"]
            real_lmf = globals()["_local_merge_fallback"]
            # 真兜底逻辑但钉死 origin=临时 bare 仓+免三门——cmd_accept 默认 REPO_URL
            # 指向生产远端，自检绝不触碰（#214 自检自伤防线）
            globals()["_local_merge_fallback"] = (
                lambda pr, hd, **k: real_lmf(pr, hd, origin_url=bare, run_gates=False,
                                             resolves=k.get("resolves")))

            def hang214(pr_no: int) -> str:
                raise MergeHanging(f"merge 失败：PR #{pr_no} 悬挂 → 转本地整分支合并兜底")

            globals()["_merge_with_retry"] = hang214  # 真兜底：假冲突树真实走消解+落痕检测
            globals()["api"] = warn_api
            precheck.run_precheck = lambda n, b, **k: ("### 巡检预检（自动）✅ 全绿", False)

            conflict_pair("t2146-f", "branch6", "main6")
            acalls.clear()
            runs_calls.clear()
            warn_bodies.clear()
            with contextlib.redirect_stdout(io.StringIO()):
                cmd_accept("2146", "t2146-f", "t", "b", resolves={"tools/y.py": "keep-both"})
            ck("C 接线 keep-both：收口 issue 贴「⚠ 本次消解含内容修改」警示（含落痕文件）",
               any("⚠ 本次消解含内容修改" in b and "tools/y.py" in b for b in warn_bodies))
            ck("C 接线 keep-both：警示外收口链完整（关单+runs 终态）",
               any(c.startswith("PATCH") and c.endswith("/issues/2146") for c in acalls)
               and runs_calls == ["2146"])

            conflict_pair("t2147-g", "branch7", "main7")
            acalls.clear()
            runs_calls.clear()
            warn_bodies.clear()
            with contextlib.redirect_stdout(io.StringIO()):
                cmd_accept("2147", "t2147-g", "t", "b", resolves={"tools/y.py": "ours"})
            ck("C 接线 ours：纯选边零警示且收口链照常（评论/关单/runs）",
               warn_bodies and all("⚠ 本次消解含内容修改" not in b for b in warn_bodies)
               and runs_calls == ["2147"]
               and any(c.startswith("PATCH") and c.endswith("/issues/2147") for c in acalls))
            globals()["_merge_with_retry"] = orig_mwr214
            globals()["_local_merge_fallback"] = real_lmf
        ck("A 回滚收尾：临时合并树零残留",
           not list(Path(tempfile.gettempdir()).glob("mb-merge-*")))

        # #269：plan_refresh_hint——里程碑单收口提示式半刷（纯函数，临时快照注入不触网）
        psd = Path(tempfile.mkdtemp(prefix="mb-api-selftest-ps-"))
        psf = psd / "plan.json"
        psf.write_text(json.dumps({"updated": "2026-09-01 08:26", "phases": [
            {"name": "阶段2", "items": [{"id": "B-M2.5 双读端", "status": "done"}]},
            {"name": "阶段3", "items": [{"id": "B-M4 本体", "status": "doing"},
                                        {"id": "B-M4 L1 先行", "status": "todo"}]},
        ]}, ensure_ascii=False), encoding="utf-8")
        hint = plan_refresh_hint("241", "t241 B-M6 全量互重建验收登记单落卷", "",
                                 plan_file=psf)
        ck("#269 里程碑单无同名候选：仍提示刷新+人工定位（合并已发生，宁提示勿漏）",
           hint.startswith("[PLAN-REFRESH] 里程碑单 #241（B-M6）已收口")
           and "人工定位" in hint and "updated" in hint)
        hint_m = plan_refresh_hint("228", "评审单 B-M2.5 收口", "正文", plan_file=psf)
        hint2 = plan_refresh_hint("117", "写入工具落卷", "前置 B-M3 已合", plan_file=psf)
        ck("#269 标题/正文头部带里程碑号：提示命中 阶段/条目 id+置 done+updated 指引",
           "阶段2/B-M2.5 双读端" in hint_m and "updated" in hint_m
           and "人工定位" in hint2)  # B-M3 不在快照条目里→人工定位，仍提示
        ck("#269 非里程碑单 → 空串零噪音",
           plan_refresh_hint("261", "patrol PLAN-DRAIN 检测（无里程碑号）", "",
                             plan_file=psf) == "")
        ck("#269 快照缺失 → 仍提示刷新（人工定位），不抛不阻断",
           plan_refresh_hint("241", "B-M6 登记单", "",
                             plan_file=psd / "nope.json").startswith("[PLAN-REFRESH]"))

        # #438 W-3：_runs_terminal 兄弟条目终态化（临时账本注入，不触生产 runs.json）。
        # 先恢复真函数——前序 accept 用例把本名补丁成记账 lambda，用例之间不恢复
        globals()["_runs_terminal"] = orig_runs_terminal
        rsf = Path(tempfile.mkdtemp(prefix="mb-api-selftest-runs-")) / "runs.json"
        rsf.write_text(json.dumps({
            "3151": {"status": "running", "pid": 100},
            "3151-review": {"status": "running", "pid": 200},
            "3152": {"status": "running"},
            "3152-review": {"status": "aborted"},
            "3153-review": {"status": "running"},
        }, ensure_ascii=False), encoding="utf-8")
        globals()["RUNS_JSON"] = rsf
        _runs_terminal("3151")
        _runs_terminal("3152")
        _runs_terminal("3153")
        d2 = json.loads(rsf.read_text(encoding="utf-8"))
        ck("#438 W-3 主条目+running 兄弟条目同轮终态化（主单 closedAt 照旧）",
           d2["3151"]["status"] == "merged" and d2["3151-review"]["status"] == "merged"
           and "closedAt" in d2["3151"] and "closedAt" in d2["3151-review"])
        ck("#438 W-3 非 running 兄弟条目不覆盖（幂等）+主条目缺失兄弟照常终态化",
           d2["3152"]["status"] == "merged" and d2["3152-review"]["status"] == "aborted"
           and d2["3153-review"]["status"] == "merged")

        # #438 W-4：_auto_deploy 守卫矩阵+快进实测（临时 bare 仓真实 git，零网络、
        # 零生产工作树触碰）。先恢复真函数与 MAIN_REPO 注入临时仓
        globals()["_auto_deploy"] = orig_auto_deploy
        ad_rsd = Path(tempfile.mkdtemp(prefix="mb-api-selftest-deploy-"))

        def _rg(*args: str, cwd: str | Path | None = None,
                check: bool = True) -> subprocess.CompletedProcess:
            return subprocess.run(["git", *(["-C", str(cwd)] if cwd else []), *args],
                                  capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", check=check)

        bare = ad_rsd / "origin.git"
        _rg("init", "--bare", str(bare))
        seed = ad_rsd / "seed"
        _rg("init", str(seed))
        _rg("config", "user.email", "t@t", cwd=seed)
        _rg("config", "user.name", "t", cwd=seed)
        (seed / "a.txt").write_text("v1\n", encoding="utf-8")
        _rg("add", ".", cwd=seed)
        _rg("commit", "-m", "v1", cwd=seed)
        _rg("branch", "-M", "main", cwd=seed)
        _rg("push", str(bare), "main", cwd=seed)
        _rg("symbolic-ref", "HEAD", "refs/heads/main", cwd=bare)
        wt = ad_rsd / "wt"
        _rg("clone", str(bare), str(wt))
        _rg("config", "user.email", "t@t", cwd=wt)
        _rg("config", "user.name", "t", cwd=wt)
        (seed / "a.txt").write_text("v2\n", encoding="utf-8")
        _rg("add", ".", cwd=seed)
        _rg("commit", "-m", "v2", cwd=seed)
        _rg("push", str(bare), "main", cwd=seed)
        v2 = _rg("rev-parse", "main", cwd=bare).stdout.strip()
        globals()["MAIN_REPO"] = wt
        # ① 快进成功路径
        buf_d = io.StringIO()
        with contextlib.redirect_stdout(buf_d):
            _auto_deploy()
        ck("#438 W-4 干净树落后一提交 → pull --ff-only 快进到 origin tip",
           _rg("rev-parse", "HEAD", cwd=wt).stdout.strip() == v2
           and "[DEPLOY]" in buf_d.getvalue() and v2[:7] in buf_d.getvalue())
        # ② 工作树不干净 → 跳过
        (wt / "dirty.txt").write_text("x\n", encoding="utf-8")
        buf_d = io.StringIO()
        with contextlib.redirect_stdout(buf_d):
            _auto_deploy()
        ck("#438 W-4 工作树不干净 → [DEPLOY-SKIP] 不干净（不覆盖人工现场）",
           "[DEPLOY-SKIP]" in buf_d.getvalue() and "不干净" in buf_d.getvalue())
        (wt / "dirty.txt").unlink()
        # ③ 非 main 分支 → 跳过
        _rg("checkout", "-b", "side", cwd=wt)
        buf_d = io.StringIO()
        with contextlib.redirect_stdout(buf_d):
            _auto_deploy()
        ck("#438 W-4 非 main 分支 → [DEPLOY-SKIP] 不自动快进",
           "[DEPLOY-SKIP]" in buf_d.getvalue() and "main 分支" in buf_d.getvalue())
        _rg("checkout", "main", cwd=wt)
        # ④ 环境开关禁用 → 跳过
        os.environ["MB_AUTO_DEPLOY"] = "0"
        try:
            buf_d = io.StringIO()
            with contextlib.redirect_stdout(buf_d):
                _auto_deploy()
        finally:
            os.environ.pop("MB_AUTO_DEPLOY", None)
        ck("#438 W-4 MB_AUTO_DEPLOY=0 → [DEPLOY-SKIP] 显式禁用",
           "MB_AUTO_DEPLOY=0" in buf_d.getvalue())
        # ⑤ 目标非 git 工作树 → 跳过
        globals()["MAIN_REPO"] = ad_rsd / "nope"
        buf_d = io.StringIO()
        with contextlib.redirect_stdout(buf_d):
            _auto_deploy()
        ck("#438 W-4 目标非 git 工作树 → [DEPLOY-SKIP]",
           "[DEPLOY-SKIP]" in buf_d.getvalue() and "非 git" in buf_d.getvalue())
        # ⑥ 分叉历史 pull --ff-only 失败 → WARN 不抛
        globals()["MAIN_REPO"] = wt
        _rg("commit", "--amend", "-m", "v2-rewritten", cwd=seed)
        _rg("push", "--force", str(bare), "main", cwd=seed)
        buf_d = io.StringIO()
        with contextlib.redirect_stdout(buf_d):
            _auto_deploy()  # 不得 raise
        ck("#438 W-4 分叉历史 pull 失败 → [DEPLOY-WARN] 只告警不抛不阻断",
           "[DEPLOY-WARN]" in buf_d.getvalue())
        # ⑦ accept 用例期 _auto_deploy 补丁记账：恰 6 条走到收口链尾部的用例各触发
        # 一次（⑤绿/⑥兜底/#214 keep-both/ours/#338 豁免/#489 ⑧裁定放行）。盲抽计数
        # 为 7 但 E3 引用用例过 E3 门后即被 PR 创建桩截停（负对照：未完成收口链不
        # 触发部署钩子），红拒/F2/无引用/#489 混红/无旗标各提前 SystemExit 同样不计
        ck("#438 W-4 accept 完整收口链每次触发部署钩子（恰 6 次，未完成链不计）",
           len(ad_calls) == 6)
        globals()["MAIN_REPO"] = orig_main_repo

        # #195 E3：盲抽计数落盘（tmp 隔离）。计 7 次=E3 带引用收口+绿分支⑤+MergeHanging ⑥
        # +#214 C 接线 keep-both/ours 各 1+#338 豁免收口 1+#489 ⑧裁定收口 1；拒绝路径
        # （红预检/反橡皮图章/abort/#489 混红/无旗标）不计数
        ck("E3 盲抽计数落盘（tmp 隔离；恰 7 次 accept 收口路径，含 #338 豁免+#489 裁定）",
           tmp_ctr.exists() and int(json.loads(
               tmp_ctr.read_text(encoding="utf-8")).get("count", 0)) == 7)

        # Gitea 收口遥测门禁 & 跨仓同单号 EID 隔离自检（独立临时 CODEX_HOME，绝不写本机或局域网账本）
        with tempfile.TemporaryDirectory(prefix="mb-api-selftest-tele-") as tdir:
            thome = Path(tdir) / "codex_home"
            thome.mkdir()
            globals()["_auto_deploy"] = lambda: None
            globals()["_runs_terminal"] = lambda _n: None
            globals()["RUNS_JSON"] = Path(tdir) / "runs_empty.json"
            os.environ["CODEX_HOME"] = str(thome)
            os.environ["TS_DISPATCH_TELEMETRY"] = "1"
            os.environ["TS_DISPATCH_HUB_DIR"] = "off"
            try:
                def _red_gate_pre(n, b, **k):
                    m = k.get("out")
                    if m is not None:
                        m.update({"chain": "", "red": True, "red_items": ["③ 密扫"], "waived": []})
                    return "### 巡检预检\n| ③ 密扫 | ❌ |", True

                precheck.run_precheck = _red_gate_pre
                with contextlib.redirect_stdout(io.StringIO()):
                    try:
                        cmd_accept("9901", "t9901-red", "t", "b")
                    except SystemExit:
                        pass

                def _tele_green_api(method: str, path: str, payload: dict | None = None):
                    if method == "GET" and path.endswith("/pulls?state=open&limit=50"):
                        return 200, []
                    if method == "POST" and path.endswith("/pulls"):
                        return 201, {"number": 9902}
                    if method == "GET" and path.endswith("/labels?limit=100"):
                        return 200, [{"id": 7, "name": "S-已合"}]
                    if method == "GET":
                        return 200, {"labels": [], "state": "open", "merged": True}
                    return 200, {}

                globals()["api"] = _tele_green_api
                precheck.run_precheck = lambda n, b, **k: ("### 巡检预检 ✅", False)
                r_runs_multi = Path(tdir) / "runs_reviewed.json"
                r_runs_multi.write_text(
                    json.dumps(
                        {
                            "9902": {"diff_sha256": "a" * 64},
                            "9902-review": {
                                "status": "completed",
                                "sessionId": "sess-9902",
                                "model": "gpt-6-astra",
                                "diff_sha256": "a" * 64,
                            },
                            "9903": {"diff_sha256": "b" * 64},
                            "9903-review": {
                                "status": "completed",
                                "sessionId": "sess-9903",
                                "model": "gpt-6-astra",
                                "diff_sha256": "b" * 64,
                            },
                        }
                    ),
                    encoding="utf-8",
                )
                globals()["RUNS_JSON"] = r_runs_multi
                for r_slug in ("org/alpha", "org/beta"):
                    globals()["REPO"] = r_slug
                    with contextlib.redirect_stdout(io.StringIO()):
                        cmd_accept("9902", "t9902-ok", "t", "b")

                import dispatch_telemetry as _dt_chk
                # 同项目同单号先由 reviewer 记一次 ACCEPT（sessionId=sess-9903），accept 收口必须复用同 EID 去重为 1！
                globals()["REPO"] = "org/alpha"
                _dt_chk.record_event(
                    "review_verdict",
                    {"project": "org/alpha", "track": "gitea", "task_id": "9903", "verdict": "ACCEPT"},
                    home=thome,
                    sync=False,
                    eid_seed=f"verdict|gitea|9903|ACCEPT|{'b' * 16}",
                )
                with contextlib.redirect_stdout(io.StringIO()):
                    cmd_accept("9903", "t9903-ok", "t", "b")
                # 无独立审查记录的轻量收口(#9904)只记 task_closed，不虚构 review_verdict！
                with contextlib.redirect_stdout(io.StringIO()):
                    cmd_accept("9904", "t9904-ok", "t", "b")

                tsum = _dt_chk.summarize_telemetry(scope="local", days=7, home=thome)
                ck("Gitea accept 红预检写入 gate_result 门禁热点（③ 密扫=1）",
                   any(g["gate"] == "③ 密扫" and g["fail_count"] == 1 for g in tsum["gate_hotspots"]))
                ck("Gitea accept 跨项目同单号(#9902)独立 EID + 同会话(#9903)去重 + 无审(#9904)不虚构（accept=3, merged=4）",
                   tsum["totals"]["accept_reviews"] == 3 and tsum["totals"]["merged_tasks"] == 4)
            finally:
                globals()["REPO"] = orig_repo_slug
                os.environ["TS_DISPATCH_TELEMETRY"] = "off"
    finally:
        globals()["api"], time.sleep = orig_api, orig_sleep  # type: ignore[assignment]
        globals()["_runs_terminal"] = orig_runs_terminal
        globals()["MERGE_FAIL_LOG"] = orig_merge_log
        globals()["ACCEPT_COUNTER"] = ACCEPT_COUNTER
        globals()["RUNS_JSON"] = orig_runs_json
        globals()["_auto_deploy"] = orig_auto_deploy
        globals()["MAIN_REPO"] = orig_main_repo
        globals()["REPO"] = orig_repo_slug
        precheck.run_precheck = orig_run_precheck
        for ek_name, orig_ev in (
            ("TS_DISPATCH_TELEMETRY", orig_tele_env),
            ("TS_DISPATCH_HUB_DIR", orig_hub_env),
            ("CODEX_HOME", orig_codex_home_env),
        ):
            if orig_ev is None:
                os.environ.pop(ek_name, None)
            else:
                os.environ[ek_name] = orig_ev
        if tmp_ctr.exists():
            tmp_ctr.unlink()
    report = "\n".join(f"  [{'PASS' if ok else 'FAIL'}] {name}" for name, ok in checks)
    return all(ok for _, ok in checks), report


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "--self-test":
        ok, report = self_test()
        print(report)
        print("SELF-TEST:", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    table = {
        "board": (cmd_board, 0), "issue": (cmd_issue, 2), "label": (cmd_label, 2),
        "pr": (cmd_pr, 3), "merge": (cmd_merge, 1),
    }
    if cmd == "close":  # #1086 M-1：`close <issue号> [终态标签]`——关单同轮打终态
        if len(args) in (1, 2):
            cmd_close(args[0], args[1] if len(args) == 2 else "")
            return 0
        print(__doc__)  # 残留畸形参数：fail-closed 拒跑
        return 2
    if cmd == "comment":
        # #897 M-4：`comment <issue号> <text>` | `comment <issue号> --body-file <路径>`
        # （正文走文件绕开 shell 对反引号/`$` 的再解释——#898 窗 4 次勘正重发的根因）
        rest = list(args)
        body_file = None
        if len(rest) >= 2 and rest[-2] == "--body-file":
            body_file, rest = rest[-1], rest[:-2]
        want = 1 if body_file is not None else 2
        # #907 F2 token 级守卫：漏写路径（`comment 897 --body-file`）时旧码把字面量
        # `--body-file` 当正文 POST 到 live 单且 rc=0——静默 fail-open（评论面污染无
        # 红信号）。位置参数量对上≠形态合法，故残留 `--body-file` 令牌一律拒跑。
        if len(rest) != want or "--body-file" in rest:
            print("[FAIL] 用法：comment <issue号> <text> | "
                  "comment <issue号> --body-file <路径>")
            return 2
        cmd_comment(rest[0], rest[1] if want == 2 else "", body_file)
        return 0
    if cmd == "accept":  # #214 C 尾部 --resolve 声明式消解；#489 尾部 --adjudicate ⑧ 裁定
        rest, resolves, adjudicate = list(args), {}, {}
        while len(rest) >= 2 and rest[-2] == "--resolve" and "=" in rest[-1]:
            rel, side = rest[-1].split("=", 1)
            resolves[rel] = side
            rest = rest[:-2]
        while len(rest) >= 2 and rest[-2] == "--adjudicate" and "=" in rest[-1]:
            item, reason = rest[-1].split("=", 1)
            if item not in ("8", "⑧"):  # #489：仅 ⑧ 可 inline 裁定，其余红项照拒
                print(__doc__)
                return 2
            adjudicate["8"] = reason
            rest = rest[:-2]
        if len(rest) != 4 or "--resolve" in rest or "--adjudicate" in rest:
            print(__doc__)  # 残留畸形选项：fail-closed 拒跑
            return 2
        cmd_accept(*rest, resolves=resolves or None, adjudicate=adjudicate or None)
        return 0
    if cmd == "comments":  # #857：尾部可选 --max-chars N（缺省全文）；畸形残留 fail-closed
        rest, max_chars = list(args), None
        while len(rest) >= 2 and rest[-2] == "--max-chars" and rest[-1].isdigit():
            max_chars = int(rest[-1])
            rest = rest[:-2]
        if len(rest) in (1, 2) and (len(rest) == 1 or rest[1].isdigit()):
            cmd_comments(rest[0], int(rest[1]) if len(rest) == 2 else 2, max_chars=max_chars)
            return 0
        print(__doc__)
        return 2
    if cmd not in table or len(args) != table[cmd][1]:
        print(__doc__)
        return 2
    table[cmd][0](*args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
