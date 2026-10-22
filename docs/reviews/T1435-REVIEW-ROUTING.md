# 工单 #1435：审查路由与容量回退

保留初交证据；本轮 F1/F2/F3 修复与复验见末节。F4 全量环境问题按协调人反馈另处，不改其文件或断言。

## 范围与依据

- 工作树 `C:/Github/mb-workers/t1382-dispatch`，分支 `t1431-review-routing`。
- 起点 `1b3dc7ec41a323a4dbac0968e095900738ea01c0`；继承该起点已有提交，不重写前序维护工作。
- 依据：工单 #1435 A/B/C/D、维护仓 `AGENTS.md`、`CONTRIBUTING.md` 的隔离与验证约定，以及下列正式入口。
- 不涉及 AVEVA/S3D 实机、专用格式或二进制访问；维护仓无 `knowledge/`，不产生领域知识条目。未改 ModelBridge、安装面、门禁阈值或依赖声明。
- 采用既有配置、进程启动器和账本；只抽取共享报告头识别及单席启动函数，避免另建路由框架。删除 HUD 三项未使用导入以通过整目录 lint。

## 根因与前后行为

源文件前缀为 `platforms/codex/dev-dispatch/source/pkg/mb-dispatch/`。

| 项 | 根因与修复 | 代码锚点 |
| --- | --- | --- |
| A | D 模式无条件覆盖 reviewer；现在 reviewer T0/T1/T2 用 standard、T3 用 strong，effort 为 medium/medium/high/high，显式配置优先。worker/complex 的 pin 与既有 effort 配置保持。 | `scripts/codex_runtime.py:186`；`scripts/config_ui.py`、`assets/config_ui.html` |
| B | review CLI 未传递覆盖值；现在 argparse 校验并传递 model/thought，未知、缺值及冲突参数拒绝。合法旧 sol 的迁移提示改为 notes，目录、型号和配置错误仍阻止派单。 | `scripts/spawn.py:1457`；`scripts/model_check.py:19` |
| C | 容量错误直接结束；现在精确识别错误后，按派单时冻结的 standard_model 重试一次，记录 fallback_from/reason/实际模型；审查报告首行要求 fallback 标记。 | `scripts/codex_runtime.py:344`；`scripts/spawn.py:1214`、`:1530` |
| D | 单一 review 键及目录无法容纳双席；现在 strong/standard high 两席使用独立 key、目录、prompt、log。敏感 diff 仅打印 DUAL-RECOMMENDED；两席报告交协调人终裁。 | `scripts/spawn.py:1439`、`:1571` |
| 双审边界 | 同工单派审检查至 PID 落账受跨进程锁保护；单键账本更新合并保留其他席；第二席启动失败可只补失败席。 | `scripts/spawn.py:1457`；`scripts/codex_runtime.py:291`、`:321` |
| 报告消费 | precheck/patrol/HUD/metrics 使用同一识别器兼容旧标题及 fallback 两行头，保持 diff 指纹等既有验收。巡检及 API 能识别双席；逐席告警限频键包含 issue+seat。 | `scripts/review_report.py:13`；`scripts/patrol.py:2993`、`:3733`；`scripts/precheck.py`、`scripts/huddata.py`、`scripts/api.py` |

## 真实验证证据

所有日志、虚拟环境和临时夹具位于 `X:/MBStage/t1435-review-routing/`。解释器为该目录 `venv/Scripts/python.exe`，Python 3.13.14；Ruff 0.15.7。命令在维护工作树执行，`PYTHONPATH=src`、`TEMP/TMP` 指向 X:、`PYTHONDONTWRITEBYTECODE=1`；需要 Git 临时仓的运行仅进程级信任该证据目录，不修改全局配置。

| 命令/检查 | 真实输出 | 日志 |
| --- | --- | --- |
| `python -B -W error::ResourceWarning -m unittest tests.test_codex_dispatch_runtime tests.test_codex_config_ui tests.test_codex_model_check tests.test_codex_dispatch_defaults tests.test_codex_spawn_routing -q` | `Ran 79 tests ... OK` | `final-targeted.log` |
| `python -B -m unittest tests.test_dispatch_boundaries tests.test_codex_generic_release` | `Ran 21 tests in 53.511s ... OK`，保留原 conclusive-death、provider 隔离断言并更新 A 的分层契约。 | `final-preservation-green.log` |
| `python -B -m unittest tests.test_hud_preservation tests.test_patrol_preservation tests.test_dispatch_preservation tests.test_codex_precheck_budget tests.test_codex_source_inventory -q` | `Ran 47 tests in 30.667s ... OK (skipped=1)`，平台能力跳过项保留。 | `final-preservation-remaining.log` |
| `ruff check platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts tests` | `All checks passed!` | `final-ruff.log` |
| `python -B platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts/spawn.py --self-test` | `SELF-TEST: PASS`；使用独立 `selftest-tmp` 与隔离 CODEX_HOME。前一次 SMB replace 失败也保留，不掩盖。 | `final-spawn-selftest-isolated.log`、`final-spawn-selftest.log` |
| `python tools/portable_ci.py --base origin/main --quiet --skip-tests` | `compile=True ... governance=True diff=True`，exit 0；只证明静态/治理检查，脚本的 `tests=skipped-after-full-suite` 文案不代表本次全量已通过。 | `final-portable-static.log` |
| `python tools/check_gate.py` | exit 2：维护仓不存在该文件；没有复制或伪造产品门禁。 | `check-gate.log` |
| `python -B -m unittest discover -s tests -f -q` | `Ran 7 tests ... FAILED (failures=1)`；未改的 activation 测试 REPLACE_STARTED 预期子进程 91，实际 1/ActivationError。 | `final-discover-failfast.log` |

### 负例确实变红

`python -B X:/MBStage/t1435-review-routing/negative_probes.py` 在内存逐项禁用修复，不修改仓库：4 项测试产生 6 个 assertion failure（A 的三个 tier 分别失败），exit 1；日志 `final-negative-probes.log`。

- A：astra 与预期 standard 不同。
- B：忽略 CLI 后保留 saved luna，与显式 sol 不同。
- C：注入原文容量错误，关闭识别后返回 1 而非 0。正常专项还覆盖真实本地 Python 子进程 stdin、第二次失败不再重试、其他错误不回退。
- D：忽略 dual 后仅启动 1 次而非 2 次。
- 并发双调用修复前真实 `4 != 2`，修后只启动两席且另一请求拒绝：`concurrent-dual-red.log` / `concurrent-dual-green.log`。
- 多工单/逐席告警先红后绿：`baseline-red-desk-keys.txt` / `targeted-green-desk-keys.txt`。

## 未完成验收与已排除项

- X: 映射 SMB。最小反证：同一数据库 drive-path 连接通过，`Path.resolve().as_uri()` 后只读连接报 `invalid uri authority: 192.168.3.2`（`sqlite-path-probe.log`）。不能据此宣称环境无解。
- Git 临时仓 ownership 提示已通过进程级、目录限定信任消除；依赖已装于 X: 隔离 venv。全量失败仍不能算通过。
- 已请求仅允许仓库约定的本地临时夹具目录 `C:/Github/mb-workers/.mb-dispatch-pytest-tmp`，与用户 X: 临时目录约束存在冲突；未获答复时不使用该目录。
- `precheck.py --self-test` 的原锚点/豁免夹具也有未通过记录。报告识别专项有正负例，但不等于全自检通过。
- 未跑真实付费模型饱和、真实派审或真实安装；没有降低任何门禁。fresh 独立复审生产差异结论为 APPROVE，不能替代尚未通过的全量测试。

## 安装面差异与恢复

本席未安装。协调人安装前备份以下对应旧文件，逐项覆盖源前缀到 `C:/Users/admin/.agents/skills/ts-dev-dispatch/pkg/mb-dispatch/`：

- `scripts/spawn.py`、`scripts/codex_runtime.py`、`scripts/config_ui.py`、`assets/config_ui.html`
- `scripts/api.py`、`scripts/hud.py`、`scripts/huddata.py`、`scripts/model_check.py`、`scripts/patrol.py`、`scripts/precheck.py`
- 新增 `scripts/review_report.py`，必须与消费者一同交付。

测试及本报告不安装。回滚用协调人安装前备份恢复十个原有文件；新增 helper 仅在回滚到无消费者的旧版本时移除。没有运行时配置迁移；已产生的双席 runs 记录需保留用于审查追踪，不手工覆盖账本。

## REWORK：F1 / F2 / F3（2026-10-22）

本轮仅改 `scripts/spawn.py`、新增 `scripts/review_checkout.py`、三个测试文件及本报告；上述安装目录未写入。执行席 `prepare_worktree` 的保留本地分支/未推提交语义不变。删除旧 `_diff_fingerprint` 中吞掉 Git 失败并返回空指纹的路径，用同一份冻结目标贯穿取补丁、专用 checkout、提示和 runs。

| 反馈 | 前因 → 本轮行为 | 锚点（脚本前缀同上） |
| --- | --- | --- |
| F1 | 审查复用执行席的本地分支优先策略 → 单审/双审使用专用目录，先拒绝 tracked/untracked 脏文件，再 fetch 冻结区间两端并 detached checkout，核验 HEAD；日志/手动卡在 checkout 外。 | `scripts/review_checkout.py:116`；`scripts/spawn.py:1388`、`:1544` |
| F2 | 纯逻辑测试导入 Windows 锁模块失败 → 仅测试加载 patrol 时提供受控 `msvcrt` 依赖桩；真实 Windows 仍用原模块，桩的 locking 主动报错，退出后恢复 `sys.modules`，原消费者断言保留。 | `tests/test_codex_dispatch_defaults.py:29`、`:99` |
| F3 | issue 仓与被审源码仓共用全局锚点，fetch 失败被吞 → 从卡内“审查目标重绑定”或 `--repo` 本地路径 / `--branch` 解析源目标，显式参数优先；远端缺失/旧 rng 右端/空补丁硬失败；报告绑定源仓、冻结 SHA 与指纹，评论仍回原 issue。 | `scripts/review_checkout.py:11`、`:60`；`scripts/spawn.py:1378`、`:1484`、`:3136` |

卡内“本单增量区间”保留左端基线，历史右端由本次远端 head 替代。`--rng` 显式给定时右端必须等于本次远端 head。未提供区间时，冻结 main 与 head 的 merge-base。自指路径建议扫描同一源仓和冻结区间；双席共用快照，恢复失败席时也比较源目标，避免复用错仓证据。

### 新回归及负例

证据根：`X:/MBStage/t1435-rework/`。真实临时 bare origin + author + anchor + reviewer checkout，仅服务、额度观测和模型进程是桩；不 stub Git 或 checkout。

- F1/F3 修前 `python -B -m unittest tests.test_codex_spawn_routing.ReviewGitCheckoutTests -v`：`Ran 4 tests in 65.838s`、`FAILED (failures=4)`。二次派审 HEAD 不等于新提交；脏目录 `RuntimeError not raised`；卡重绑定未生效；远端已删却未拒绝。日志 `f1-f3-red.log`。
- F2 修前模拟缺少 `msvcrt`：`Ran 1 test in 0.222s`、`FAILED (errors=1)`，真实 `ModuleNotFoundError` 指向未改的 patrol.py:872。修后同消费者模块 `Ran 22 tests in 3.105s`、`OK`。日志 `f2-red.log` / `f2-target-interface.log`。
- 独立复核又发现显式非祖先基线未传入复用 checkout：补充测试修前 `128 != 0 / Invalid revision range`、`FAILED (failures=1)`，日志 `range-endpoints-red.log`；现在同次 fetch 两个端点，断言在审查目录重算 SHA-256。
- 最终 `python -B -m unittest tests.test_codex_spawn_routing.ReviewGitCheckoutTests -v`：`Ran 8 tests in 136.641s`、`OK`，日志 `final-real-git.log`。覆盖首审→远端推进→复审、tracked/untracked 脏目录保留、日志归档、冻结后远端再推进、卡/CLI 重绑定、旧 rng/空补丁/删除远端拒绝、执行席未推提交保留，以及新非祖先基线对象。

### 其他真实检查

解释器仍为 `X:/MBStage/t1435-review-routing/venv/Scripts/python.exe`。临时数据全在 X:。真实 Git 夹具只在测试进程中通过 `GIT_CONFIG_GLOBAL=X:/MBStage/t1435-rework/fixture.gitconfig` 使用隔离文件，限该证据目录的 `safe.directory`；没有修改用户全局配置，也未将信任例外写入生产代码。

| 命令 | 输出与证据 |
| --- | --- |
| `python -B -W error::ResourceWarning -m unittest tests.test_codex_dispatch_runtime tests.test_codex_config_ui tests.test_codex_model_check tests.test_codex_dispatch_defaults tests.test_codex_spawn_routing tests.test_dispatch_boundaries -q` | `Ran 97 tests in 161.246s` / `OK`，`final-targeted.log`（新增显式基线补充回归另见最终 8 项）。 |
| `python -B -m unittest tests.test_codex_generic_release -q` | `Ran 12 tests in 34.491s` / `OK`，`generic-release-git-config.log`。最初遗漏 Git 夹具配置的失败保留在 `final-preservation.log`，该次其他 47 项没有失败，1 项既有 skip。 |
| `ruff check platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts tests` | `All checks passed!`，`final-ruff.log`。 |
| `python -B platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts/spawn.py --self-test` | `SELF-TEST: PASS`，`final-selftest.log`；TEMP/TMP 使用独立 `selftest-tmp`。此前缺夹具配置及 SMB replace 的失败原样保留在 `selftest-missing-fixture-config.log` / `selftest-smb-replace.log`。 |
| `python tools/check_gate.py` | exit 2，`No such file or directory`，`check-gate.log`。维护仓不存在该脚本，未伪造产品门禁。 |
| `git diff --check` | exit 0。 |

独立代码复核修正上述唯一发现后给出 ACCEPT。同 head 的 Linux `PR verify / portable (pull_request)` 状态及日志在推送后读取，并附 issue #1435 的同条 REWORK 回执；本表不把 Windows 模拟缺模块当作 Linux CI 证据。F4 不修改、不放宽，也不据此声称 Windows 全量已绿。

### 文档依据、安装与恢复

- 维护仓 `AGENTS.md`、`CONTRIBUTING.md`、`docs/SCOPE.md`、`docs/PR-AUTOMATION.md`、`tools/portable_ci.py:45` 与 `.gitea/workflows/pr-verify.yml:10` 明确作用域和 Ubuntu 验证入口。
- 本机 Git 2.55.0 文档 `C:/Tools/PortableGit/mingw64/share/doc/git-doc/git-config.html`：ENVIRONMENT / GIT_CONFIG_GLOBAL 与 safe.directory 小节支持隔离测试配置；Gitea 1.27.3 `/swagger.v1.json` 核对状态、日志及 issue 评论 API。
- 知识锚点：维护仓无 `knowledge/` 卷；本单不访问 AVEVA/S3D 领域格式、接口、二进制或 GUI，不产生领域事实，不改产品卷宗或 corpus。
- 本轮安装增量为覆盖 `C:/Users/admin/.agents/skills/ts-dev-dispatch/pkg/mb-dispatch/scripts/spawn.py` 并新增同目录 `review_checkout.py`；初交的安装清单继续适用。helper 必须随 spawn 一起安装，测试与报告不安装。安装前后由调度席备份、验收；本席未执行安装。
- 回滚恢复安装前的 spawn 并在无消费者后移除新增 helper，保留 runs/日志。旧双审目录若含原来写入 checkout 的日志，会依脏目录规则拒绝；调度席核查并归档后再派审，工具不强制清理。跨仓 PR 合流仍由协调席在维护仓 #66 处理。
