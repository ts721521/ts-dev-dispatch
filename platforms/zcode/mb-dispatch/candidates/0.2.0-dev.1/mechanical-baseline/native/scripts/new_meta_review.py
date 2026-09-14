# -*- coding: utf-8 -*-
"""new_meta_review.py — 开元复盘工单专用入口（#194：分支占位符三次错位根治）。

背景（#153/#187 两次事故+一次险情）：调度席手工复制 meta_review_template.md 开单，
`t<issue号>` 分支占位符替换遗漏 → 工单卡分支行原样残留 → spawn 正则取不到数字静默
回退 t<N>-work，预检 404 才暴露。本工具把「复制+替换+建单」收敛为一个命令：占位符
由代码保证替换、残留即拒开（fail-closed）。**禁止再手工复制模板开此类单**（SKILL.md 铁律）。

用法（在仓库根目录运行，解释器任意 Python≥3.10）：
  python new_meta_review.py --auto --trigger "<gate META-REVIEW DUE 行原文>"
  python new_meta_review.py <新单号> --trigger "..."   # 显式指定预测单号
  python new_meta_review.py ... --dry-run              # 只打印替换后标题/正文，不建单
  python new_meta_review.py ... --trigger-file <文件>  # 触发行从文件读（gate 行较长时）
  python new_meta_review.py ... --suffix b             # 同日第二单标题后缀（#208 W2）
                                                       # （#174/#208 实测：无后缀支持逼调度席
                                                       # 手工开卡→分支占位符残留事故复刻）
  python new_meta_review.py --self-test                # 离线自检（不触网不建单）

流程：读模板 → 分隔线取正文 → 替换全部分支占位符（t<issue号>-meta-review-YYYYMMDD
→ t<新单号>-meta-review-<当日>；t<本单号> → t<新单号>，<主题> 通配保留给工人）与
触发行 → 残留校验（有残留拒开）→ 建单（标题 `元复盘 patrol-YYYYMMDD（T1）`，
标签 S-排队）。--auto 按 issue/PR 最大号+1 预测单号；建单回执号与预测不符（号段
竞态）时 PATCH 修正正文。产出：单号+分支+spawn/check-branch 下一步命令。

密码经 git credential fill 取用（借道 api.py，延迟导入——dry-run/self-test 不触网）。
"""
import re
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]

TEMPLATE = Path(__file__).resolve().parent.parent / "meta_review_template.md"
SEPARATOR = "---（分隔线以下为工单正文模板）---"
BRANCH_PLACEHOLDER = "t<issue号>-meta-review-YYYYMMDD"   # 模板分支占位符（事故根源）
SELF_PLACEHOLDER = "t<本单号>"                            # 任务三短分支前缀占位符
TRIGGER_LINE = "触发：（粘贴 gate 的 META-REVIEW DUE 行原文）"
TITLE_FMT = "元复盘 patrol-{date}{suffix}（T1）"
# #208 W2：同日第二轮复盘单（#174 patrol-20260829b / #208 patrol-20260830b 实测形态）
# 旧版工具标题不支持后缀 → 调度席被迫手工开卡 → 分支占位符残留事故。后缀由工具收口。
SUFFIX_RE = re.compile(r"[a-z0-9]{0,3}")


def load_template(path: Path = TEMPLATE) -> tuple[str, str]:
    """读模板并按分隔线切成（头部说明, 工单正文）——issue 正文只取分隔线以下。"""
    text = path.read_text(encoding="utf-8")
    if SEPARATOR not in text:
        raise SystemExit(f"[FAIL] 模板缺分隔线 `{SEPARATOR}`（{path}）——模板被改坏，拒开")
    header, body = text.split(SEPARATOR, 1)
    return header, body


def issue_title(date: str, suffix: str = "") -> str:
    return TITLE_FMT.format(date=date, suffix=suffix)


def render_body(body: str, num: int, date: str, trigger: str | None) -> str:
    """占位符替换唯一入口：分支占位符→真实分支名、本单号→真实单号（<主题> 保留）、
    触发行→gate 原文。替换后残留校验 fail-closed——模板漂移出异形占位符即拒开，
    杜绝 #153/#187 的「替换遗漏流入工单卡」。trigger 为空（仅限 dry-run）时触发行
    原样保留，建单路径另有强制校验。"""
    out = body.replace(BRANCH_PLACEHOLDER, f"t{num}-meta-review-{date}")
    out = out.replace(SELF_PLACEHOLDER, f"t{num}")
    filled = trigger is not None and trigger.strip()
    if filled:
        out = out.replace(TRIGGER_LINE, f"触发：{trigger.strip()}")
    residue = [tok for tok in ("t<issue号>", "t<本单号>") if tok in out]
    if filled and TRIGGER_LINE in out:
        residue.append(TRIGGER_LINE)
    if residue:
        raise SystemExit(f"[FAIL] 替换后仍残留占位符 {residue}——拒开单"
                         "（fail-closed：占位符流入工单卡即 #153/#187 事故复刻）")
    return out


def next_number(issues: list, pulls: list) -> int:
    """Gitea issue/PR 共用单调号段：两列表最大号+1=下一个可用号（纯函数，自检锚点）。"""
    nums = [i["number"] for i in issues] + [p["number"] for p in pulls]
    return max(nums) + 1 if nums else 1


def predict_next() -> int:
    import api  # noqa: PLC0415 — 延迟导入：dry-run/--auto 才触网，self-test 不取凭据
    _, issues = api.api("GET", f"/repos/{api.REPO}/issues?state=all&type=issues&limit=50")
    _, pulls = api.api("GET", f"/repos/{api.REPO}/pulls?state=all&limit=50")
    return next_number(issues, pulls)


def create_issue(predicted: int, title: str, body: str) -> tuple[int, str]:
    """建单（标签 S-排队）。返回真实单号——号段竞态下可能与预测不符，调用方负责
    据回执号重渲染正文并 PATCH。"""
    import api  # noqa: PLC0415 — 同 predict_next
    _, labels = api.api("GET", f"/repos/{api.REPO}/labels?limit=100")
    ids = {lb["name"]: lb["id"] for lb in labels}
    if "S-排队" not in ids:
        raise SystemExit("[FAIL] 仓库无 S-排队 标签——建单中止（不打无状态单）")
    st, iss = api.api("POST", f"/repos/{api.REPO}/issues",
                      {"title": title, "body": body, "labels": [ids["S-排队"]]})
    if st not in (200, 201) or not isinstance(iss, dict) or not iss.get("number"):
        raise SystemExit(f"[FAIL] 建单失败: {st} {iss}")
    return int(iss["number"]), iss.get("html_url", "")


def patch_body(num: int, body: str) -> None:
    import api  # noqa: PLC0415 — 同 predict_next
    st, resp = api.api("PATCH", f"/repos/{api.REPO}/issues/{num}", {"body": body})
    if st not in (200, 204):
        raise SystemExit(f"[FAIL] PATCH 正文失败({st})——issue #{num} 正文分支号仍是预测值，"
                         f"请手工改正: {resp}")


def self_test() -> tuple[bool, str]:
    """#194 离线自检（不触网不建单）：占位符替换/触发行填充/残留拒开/号段预测，
    以及跨工具契约——本工具写出的分支行 spawn.branch_from_body 必须能解析回同一名
    （写读两端收口；占位符卡在 spawn 侧 fail-closed 拒派，#713 起不再静默回退）。"""
    checks: list[tuple[str, bool]] = []

    def ck(name: str, ok: bool) -> None:
        checks.append((name, ok))

    header, body_tpl = load_template()
    ck("模板装载：分隔线头/正文俱在", "开单方法" in header and "META-REVIEW DUE" in body_tpl)
    ck("模板未漂移：分支占位符锚仍在", BRANCH_PLACEHOLDER in body_tpl)
    ck("模板未漂移：触发行锚仍在", TRIGGER_LINE in body_tpl)
    ck("模板加固：头部有 new_meta_review.py 专用警示", "new_meta_review.py" in header)

    rendered = render_body(body_tpl, 999, "20260830", "自检触发动轮 40≥24")
    ck("分支占位符全替换为真实分支", "t999-meta-review-20260830" in rendered
       and "t<issue号>" not in rendered)
    ck("本单号替换且 <主题> 通配保留给工人", "t999-meta-<主题>" in rendered
       and "t<本单号>" not in rendered)
    ck("触发行填充为 gate 原文", "触发：自检触发动轮 40≥24" in rendered
       and TRIGGER_LINE not in rendered)
    ck("正文指令性 YYYYMMDD（报告路径）不误伤", "docs/dispatch/YYYYMMDD-meta-review.md" in rendered)
    ck("标题格式=元复盘 patrol-YYYYMMDD（T1）", issue_title("20260830") == "元复盘 patrol-20260830（T1）")
    ck("同日第二单后缀：--suffix b → patrol-20260830b（#174/#208 实测形态，#208 W2）",
       issue_title("20260830", "b") == "元复盘 patrol-20260830b（T1）"
       and SUFFIX_RE.fullmatch("b") is not None and SUFFIX_RE.fullmatch("B1") is None
       and SUFFIX_RE.fullmatch("超长") is None)

    dry_missing = render_body(body_tpl, 999, "20260830", None)
    ck("触发缺失（仅 dry-run）：触发行原样保留不报错", TRIGGER_LINE in dry_missing)

    try:
        render_body("分支 `t<issue号>-meta-review-YYYYMMDD`\n另有 t<issue号> 异形残留", 999,
                    "20260830", "t")
        blocked = False
    except SystemExit:
        blocked = True
    ck("异形残留 fail-closed（模板漂移即拒开）", blocked)

    ck("号段预测：issue/PR 最大号+1", next_number([{"number": 3}, {"number": 10}],
                                                 [{"number": 11}]) == 12)
    ck("号段预测：空仓库从 1 起", next_number([], []) == 1)

    import spawn  # noqa: PLC0415 — 同目录延迟导入（模块级无副作用，离线安全）
    e2e = render_body(body_tpl, 999, "20260830", "自检")
    ck("跨工具契约：spawn 解析工具写出的分支行=同名",
       spawn.branch_from_body(e2e, 999) == "t999-meta-review-20260830")
    _tpl_refused = False
    try:
        spawn.branch_from_body(body_tpl, 999)
    except spawn.BranchSpecError:  # #713：占位符卡 fail-closed 拒派，不再静默回退
        _tpl_refused = True
    ck("跨工具契约：占位符卡 spawn 侧 fail-closed 拒派（#713 起不静默回退 t<N>-work）",
       _tpl_refused)

    report = "\n".join(f"  [{'PASS' if ok else 'FAIL'}] {name}" for name, ok in checks)
    return all(ok for _, ok in checks), report


def main() -> int:
    argv = sys.argv[1:]
    if "--self-test" in argv:
        ok, report = self_test()
        print(report)
        print("SELF-TEST:", "PASS" if ok else "FAIL")
        return 0 if ok else 1

    def opt(name: str) -> str | None:
        if name not in argv:
            return None
        i = argv.index(name)
        if i + 1 >= len(argv):
            raise SystemExit(f"[FAIL] {name} 缺值")
        return argv[i + 1]

    trigger = opt("--trigger")
    tfile = opt("--trigger-file")
    if tfile:
        trigger = Path(tfile).read_text(encoding="utf-8").strip()
    suffix = opt("--suffix") or ""  # #208 W2：同日第二单标题后缀（patrol-20260830b 形态）
    if suffix and SUFFIX_RE.fullmatch(suffix) is None:
        raise SystemExit("[FAIL] --suffix 仅接受 ≤3 位小写字母/数字（如 b/c/2），"
                         "防标题歧义与手工开卡回潮")
    dry = "--dry-run" in argv
    auto = "--auto" in argv
    pos = []
    skip = False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--trigger", "--trigger-file"):
            skip = True
            continue
        if a.startswith("--"):
            continue
        pos.append(a)
    if len(pos) > 1:
        print(__doc__)
        return 2
    num = int(pos[0]) if pos else None
    if num is not None and auto:
        print("[FAIL] <新单号> 与 --auto 二选一")
        return 2
    if num is None and not auto:
        print(__doc__)
        return 2

    date = time.strftime("%Y%m%d")
    title = issue_title(date, suffix)
    if num is None:
        num = predict_next()
        print(f"[auto] 号段预测：下一个可用号 #{num}")
    header, body_tpl = load_template()
    body = render_body(body_tpl, num, date, trigger)

    if dry:
        print(f"[DRY-RUN] 预测单号 #{num}｜标题: {title}｜分支: t{num}-meta-review-{date}")
        if not (trigger and trigger.strip()):
            print("[NOTE] 未提供 --trigger：触发行保留占位（真建单时必填）")
        print("---- 替换后正文 ----")
        print(body)
        clean = "t<issue号>" not in body and "t<本单号>" not in body
        print(f"---- 占位符残留检查: {'PASS 全消' if clean else 'FAIL 有残留'} ----")
        return 0 if clean else 1

    if not (trigger and trigger.strip()):
        raise SystemExit('[FAIL] 真建单必须带 --trigger "<gate META-REVIEW DUE 行原文>"'
                         "（触发栏是复盘窗口的证据锚，缺失即拒开）")
    real, url = create_issue(num, title, body)
    if real != num:
        body = render_body(body_tpl, real, date, trigger)
        patch_body(real, body)
        print(f"[WARN] 实际单号 #{real} ≠ 预测 #{num}（号段竞态）——正文已 PATCH 修正分支")
    print(f"[OK] issue #{real} created {url}")
    print(f"     标题: {title}")
    print(f"     分支: t{real}-meta-review-{date}")
    print(f"     下一步: python .agents/skills/mb-dispatch/scripts/spawn.py {real}")
    print(f"     派单后核对: python .agents/skills/mb-dispatch/scripts/spawn.py check-branch {real}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
