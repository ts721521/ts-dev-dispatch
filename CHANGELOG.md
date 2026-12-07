# Changelog

## Codex ts-dev-dispatch 0.1.0-dev.46 — 2026-12-07

- Windows 上审查席与执行席并发写 `runs.json` 时，对短暂的 WinError 5/32/33 做有限短间隔重试，保持原子替换；耗尽后再抛真实错误，避免仍在进行的审查被账本瞬时竞争标成失败（Gitea #109 / PR #110）。
- 不覆盖已发布的 0.1.0-dev.42 / .43 / .44 / .45。本版无新的 Windows EXE。

## Codex ts-dev-dispatch 0.1.0-dev.45 — 2026-12-06

- 合并已发布的 0.1.0-dev.44（GitHub Release 自动升级与共享盘离线镜像，#10 / Gitea #108）与本分支「技能升级时同步桌面配置程序」（#101 / ts721521/ts-dev-dispatch#7）。不得覆盖已发布的 0.1.0-dev.42 / .43 / .44。
- Auto-discover the LAN release hub on macOS (`/Volumes/ExchangeData/...` / `团队文件-ExchangeData`) the same way Windows uses `Z:\10_Projects\mb-dispatch-maintenance`, so `hub_latest_version` is no longer null when the share is mounted.
- Discover zip-only hub releases (skill ZIP without Windows EXE) and still upgrade the skill; place macOS `TS-Dispatch-Config.command` or Windows `TS-Dispatch-Config.cmd` when EXE is absent, and keep EXE sync when the hub ships `config_app`.
- Treat `~/.agents/skills` → `~/.codex/skills` symlink layouts as the default user install root so status/install/desktop placement can read the active skill and refresh the desktop configurator.
- Config UI / CLI / ready path: one-click and background upgrade work for zip-only releases; Mac never places Windows EXE; Windows CMD is not blocked by stale EXE and does not embed a frozen EXE as the interpreter.
- 桌面投放失败时回滚只撤销本次实际写入，不删除投放期间独立出现的桌面文件。
- 已失效的 Windows CMD（仅在注释中保留正确脚本路径、启动命令缺失）不再被判定为已同步。
- Refresh `docs/CODEX-INSTALL.md` / platform README so AI installers no longer follow the stale 0.1.0-dev.37-only configurator path. **This release still has no matching Windows EXE built on macOS** — publish official-path artifacts only.

## Codex ts-dev-dispatch 0.1.0-dev.44 — 2026-12-06

- GitHub Release 版本发现与校验安装，支持 `ready` 检查自动升级、`upgrade` / `check-update`、共享盘 ZIP-only 离线回退（#10）。

## Codex ts-dev-dispatch 0.1.0-dev.43 — 2026-12-06

- 移除旧版 HUD 悬浮窗：删除 `hud.py` / `huddata.py` / `hud_smoke.py`，`spawn.py` 不再在派单时拉起 HUD，`anyinit.py` 去掉 HUD 预置/启停/盘点，`dispatch_mode.hud_snap` 与 `adapt.py` 的 HUD 互斥体改写一并删除；ZCode 候选的 legacy 冻结基线不受影响（ts721521/ts-dev-dispatch#9）。

## Codex ts-dev-dispatch 0.1.0-dev.42 — 2026-12-06

- Magpie/openai：席位为 Magpie slug 且存在 `model_providers.magpie` 时自动选 magpie；父进程 spawn 校验；续接 `sessionProvider` 不一致时新开会话保留 worktree/返工反馈（#99/#100）。
- 配置页：刷新模型文案、灰色不可用卡片不可点、右下角提示降噪、统计/共享目录说明纠偏（#79 P2-26/27/28/33/34/40）。
- 打包：版本文件夹名不再被误拦（P2-04）；「权限不足」不再记成额度不足（P2-05）。
- Neon 主编排仍为实验项，出厂默认保持 flash-all（#89）。


## Codex ts-dev-dispatch 0.1.0-dev.41 — 2026-12-05

- Default to B (flash-all, Golden Triangle), including the factory configuration. Refresh OpenAI fallback slots to GPT-6 Luna / GPT-6.2 Sol / GPT-6.2 Astra; keep Magpie coding-fast / coding-main / coding-deep routing and retain explicit legacy model selections. Reserve dev.40 for the separate experimental Neon branch (#92).

## Unreleased — neon-orchestrator experimental (#89)

- Add the experimental `neon-orchestrator` model combo (tianshuai/mb-dispatch-maintenance#89) as a tenth curated combo beside the existing nine, labelled `实验组合` in `spawn.py combos`, `codex_runtime.py config set --combo`, and `TS-Dispatch-Config`: Gemini 4 Neon as coordinator (`auto/gemini-4-neon` → `gs/copilot/gemini-4-neon` → `group/coding-main`), GPT-6.2 Sol as fast worker (`auto/gpt-6.2-sol` → `openai/` → `codex/` → `group/coding-fast`), and GPT-6.2 Astra as blind reviewer (`auto/gpt-6.2-astra` → `codex/` → `chatgpt-api/` → `group/coding-deep`). Default slots, default combos, and the Magpie Golden Triangle are unchanged.

## Codex ts-dev-dispatch 0.1.0-dev.39 — 2026-12-03

- Clarify host coordination: the session that invokes the skill is the only coordinator. The `ready` banner and config UI now label the coordinator model slot as CLI-only, and the coordinator brief plus `SKILL.md` require coding, complex work and review to go through the skill's configured model slots instead of host-native coding subagents (ts721521/ts-dev-dispatch#2).
- Place a desktop config entry in the foreground on `ready` / `ensure`: macOS `TS-Dispatch-Config.command`, and a new Windows `TS-Dispatch-Config.cmd` when no hub-delivered EXE is present. Failures are printed instead of being lost in the detached background sync.

## Codex ts-dev-dispatch 0.1.0-dev.37 — 2026-12-01

- Fix startup preview error on existing `dispatch.json` / `dispatch-presets.json` containing legacy or catalog-drifted reasoning efforts (such as `max` saved on a model whose Magpie catalog now advertises `medium, high`): automatically reconcile out-of-range persisted efforts to the nearest supported effort on UI load (`_local_state`, `load_profiles`), scope `/api/preview` strict effort checks to the currently previewed mode, filter UI effort `<select>` options (`#route-effort-<role>`, `#<role>-reasoning`, `#single-reasoning`) to each role's actual model capabilities, and reconcile inactive-mode efforts when switching combos or presets.

## Codex ts-dev-dispatch 0.1.0-dev.36 — 2026-12-01

- Replace hardcoded `mac/...` Magpie model assumptions with universal live Magpie discovery and dynamic slot/combo inference (`codex_runtime.py`, `model_check.py`, `huddata.py`, `local_task.py`): automatically read live models from `magpie models codex` + `magpie-models.json` + LAN gateway `config.toml` on any client machine (supporting standalone `group/*`, vendor `deepseek/*` / `claude/*` / `auto/*`, and arbitrary remote node prefixes `<node>/*`), infer real `fast`/`standard`/`strong` slots from the client's actual discovered catalog, remove phantom hardcoded `mac/group/*` dropdown entries when a real catalog is present, and sort available combos first.
- Add sanctioned one-click Magpie ↔ Codex connection and sync (`connect_or_sync_magpie` via official `magpie sync` + `magpie codex <model>`, exposed as `POST /api/connect-magpie` and `#connect-magpie` in `TS-Dispatch-Config`, plus automatic Codex wiring on `POST /api/apply` when a fresh client has Magpie installed locally) without reading or copying any API credentials.

## Codex ts-dev-dispatch 0.1.0-dev.35 — 2026-12-01

- Fix `TS-Dispatch-Config` (`config_ui.html`) personal profile saving UX in default Wizard mode: surface inline **`💾 存为我的方案`** (`#wiz-save-btn` + `#quick-save-open`), inline `#save-box` (`#quick-save-name` with auto-deduped default name, `#quick-save-and-apply`, `#quick-save-only`), Update/Copy/Delete controls in `#personal-bar`, and a fixed bottom-right floating **`#toast`** so save/apply feedback is immediately visible regardless of scroll position.
- Surface high-frequency runtime controls directly in Wizard Step 3 (`#wiz-sandbox-mode`, `#wiz-auto-review`, `#wiz-gate-profile`, per-role `.route-effort-sel` reasoning selectors) two-way synced with Advanced `#editor`, plus a 3-way LAN Hub switch (`auto` / `custom` / `off`) in both Advanced Mode and the Telemetry tab, and fix `renderQuickScenes` so clicking a quick-scene pill no longer mutates a previously selected personal profile's cached draft.
- Fix user-selected Issue #79 `P2` items: distinguish custom non-standard T3 model (`P2-19`: `"· 已自定义 T3 模型"` / `"自定义 T3"`) from T3-direct (`"· 已开 T3 直派主力"`), and track `draft._t3AutoHigh` in `setT3Direct` (`P2-20`) so disabling T3-direct preserves manually configured `complex.reasoning === 'high'`.

## Codex ts-dev-dispatch 0.1.0-dev.34 — 2026-12-01

- Redesign `TS-Dispatch-Config` (`config_ui.html`) UX around a calm **3-step Wizard mode** by default (`① 选分工打法 → ② 选上场模型组合 + T3 直派开关 → ③ 核对变更 · 实测 · 应用生效`), with a one-click toggle to **Advanced mode** (`🛠️ 高级模式（全部展开）`) and a dedicated top-level **`📊 使用统计与 AI 复盘` tab** so telemetry never bisects configuration steps.
- Fix model-combo & quick-scene double-highlighting and "silent T3 click" bugs: eliminate duplicate `magpie-triangle-t3main` card confusion in `#combos` via an explicit `#t3-direct-toggle` checkbox with live plain-Chinese explanation, enforce exact `flash-all.complex.model` parity in `activeQuickScene()`, highlight changed Step-3 roles with `已变更` (`原 → 现`) diff badges, and fix `desktop_app` basename display (`TS-Dispatch-Config-v<version>.exe` instead of `undefined`), stale async `extReqSeq` refresh after install/sync, and telemetry refresh error banner.

## Codex ts-dev-dispatch 0.1.0-dev.33 — 2026-11-29

- Add zero-token mechanical telemetry ledger and lock-free LAN central hub (`dispatch_telemetry.py` -> `<CODEX_HOME>/dispatch-telemetry.jsonl` + `<hub_dir>/09_使用统计/machines/<machine>.jsonl`) for AI meta-review: captures sanitized `run_finished` (tokens, latency, sandbox/policy blocks, 429/402/capacity errors, fallbacks), `review_verdict` (`ACCEPT`/`REWORK`, anchor count), `gate_result` (`red_gates`), `task_closed`, and `probe_finished`, with `digest --scope lan|local` pain-point diagnosis and a live telemetry dashboard (`GET /api/telemetry`) in `TS-Dispatch-Config`.
- Add automatic versioned Desktop configurator placement and LAN release auto-sync (`desktop_sync.py`): `codex_generic_deploy.py install`, `TS-Dispatch-Config.exe --install-skill`, `anyinit.py ready`/`ensure`, and UI `POST /api/sync-desktop` verify SHA-256 digests, atomically place `TS-Dispatch-Config-v<version>.exe` onto the Windows Desktop, remove superseded Desktop copies, and auto-upgrade from `<hub_dir>/08_正式发布/v<version>/`.

## Codex ts-dev-dispatch 0.1.0-dev.32 — 2026-11-29

- Upgrade `TS-Dispatch-Config.exe` (`config_ui.py` / `config_ui.html`) UX: display current live active Formation (`A/B/C/D`), active Model Combo name, and all 4 roles' active models/efforts in the top dashboard; preserve selected Model Combos when switching Formations (`switchFormation`); add 5 one-click Quick Scene pills (`quick_scenes`) pairing Formation + Combo in one click and an explicit draft sync indicator.
- Design and bundle a custom emerald-green + Golden Triangle emblem (`assets/logo.svg` + multi-size `assets/app.ico`), wired into PyInstaller (`--icon`), window/browser `/favicon.ico`, and header branding while keeping all API routes token-protected.
- Replace rate-limited/stalled upstream defaults (`glm-*` 429, `gemini-4-argon` 402, stalled `claude-*`) discovered during live Magpie probes with 15 live-verified healthy models (`coding-fast/main/deep`, `gpt-6.2-astra/sol`, `deepseek-v4.1-flash/v4-pro`, `kimi-k3.1-pro`, `composer-2.5`, `grok-4.7@500k`, `deepseek-v4.1-flash-free`), and add live `codex_runtime.py probe` + UI `POST /api/probe` button.

## Codex ts-dev-dispatch 0.1.0-dev.31 — 2026-11-29

- Upgrade Mode B (`flash-all`) and Mode A (`tier`) reviewer routing in `codex_runtime.py`: in Mode B (Golden Triangle), workers run on `fast_model` (`mac/group/coding-fast`), coordinator stays on `standard_model` (`mac/group/coding-main`), and every independent review (`T0`–`T3`) routes to `strong_model` (`mac/group/coding-deep`); in Mode A, `T2`/`T3` reviews route to `strong_model`.
- Auto-detect Magpie local-proxy configurations (`openai_base_url = http://127.0.0.1:...` or `mac/` catalog entries) in `validate_config()` so fresh configurations and built-in schemes default to Magpie's `coding-fast` / `coding-main` / `coding-deep` tiers instead of legacy OpenAI slots.
- Add curated 9-combo multi-model orchestration library (`build_model_combos` / `apply_combo_to_config` / `config set --combo` / `spawn.py combos`) covering Magpie 3-group Golden Triangle, T3-direct variant, cross-family Claude ↔ GPT-6.2 adversarial verification combos, DeepSeek/GLM high-throughput combo, GLM+Kimi+Opus 3-family combo, 1M context combo, zero-cost drill combo, and OpenAI native baseline; surface the combo selector and 4-step pipeline visualizer in `TS-Dispatch-Config.exe` (`config_ui.html`) and 4-role lineup output in `anyinit.py ready`.

## Codex ts-dev-dispatch 0.1.0-dev.30 — 2026-11-29

- Tighten automatic trigger boundaries in `SKILL.md` so trivial single-file edits stay in the main session while multi-module, ticketed, or blind-reviewed work invokes the dispatcher; add `anyinit.py ready` four-in-one quickstart (catalog check + project staging + mode/config summary + coordinator role prompt).
- Add automatic post-delivery orchestration chaining (`auto_review`, default enabled, configurable in `TS-Dispatch-Config.exe` and `dispatch.json` or via `--auto-review` / `--no-auto-review`): worker completion automatically runs mechanical precheck and launches a fresh blind reviewer without waiting for external 20-minute scheduled tasks.
- Decouple repository initialization and orchestration from mandatory Gitea remotes: `anyinit.py` adapts local/non-Gitea Git repositories automatically (`local_only`), and `local_task.py` provides full ticketless local task card orchestration (`create`, `spawn`, `review`, `board`, `accept`) with isolated worktrees, blind acceptance masking, `diff-sha256` tamper protection, base gates, and safe worktree cleanup.
- Split precheck gates into universal `standard` vs corpus-heavy `strict` profiles (`gate_profile` in `.codex-dispatch.json` and `default_gate_profile` in `dispatch.json` / `TS-Dispatch-Config.exe`), and sync HUD model/source display, project scaffold templates, deploy payload checks, and documentation across the whole package.

## Codex ts-dev-dispatch 0.1.0-dev.29 — 2026-11-29

- Support Magpie's `openai_base_url` local-proxy integration mode alongside `model_provider = "magpie"`: detect Magpie catalogs written into `models_cache.json` with epoch-0 (`1970-01-01T00:00:00Z`) sentinel timestamps without triggering false >24h staleness rejections, keep `provider` auto-following `config.toml` on one-click Magpie preset selection, and accept `@`-qualified Magpie model slugs (e.g. `mac/cursor/claude-opus-5-5@1m`).

## Codex ts-dev-dispatch 0.1.0-dev.28 — 2026-11-29

- Support Magpie local gateway models (`model_provider = "magpie"`, `magpie-models.json` / `magpie models codex`, default `mac/group/coding-fast` / `coding-main` / `coding-deep` tiers) alongside OpenAI GPT-6, automatically aligning reasoning effort to each model's supported levels and avoiding cross-provider session resume mismatches.
- Unify Mode D (`single-model`) so all roles including reviewer default to `single_model` (while keeping explicit reviewer model overrides available), replace hardcoded index escalation with configured slot step-up (`fast` → `standard` → `strong`), and remove the legacy weekday 13:30–18:00 dispatch block on Codex.
- Streamline `SKILL.md`, `WORKFLOW.md`, and worker/reviewer task prompts: remove self-modifying official-catalog web scraping instructions, deduplicate repeated knowledge-base rules, decouple legacy AVEVA/NAS project text from universal dispatch, and make review checklists proportional to change scope.
- Upgrade the global Configuration UI (`config_ui.py` / `config_ui.html`) with channel selection, live model refresh, one-click Magpie/OpenAI slot presets, and one-click skill install/upgrade; add `tools/build_codex_config_app.py` to build a portable standalone Windows green executable (`TS-Dispatch-Config.exe`).

## Codex ts-dev-dispatch 0.1.0-dev.27 — 2026-10-30

- #1511: monitor each new Codex worker every 300 seconds; recover a dead generation without a receipt once, preserving original prompt/session/model/branch, then escalate. Dispatch and ledger locks share stable files across seat TEMP directories.
- E2 prefers report base_ref/diff_rng and matching spawn snapshots; recomputes against the current branch head and never uses an old right endpoint to conceal new changes.
- Serialize full precheck gates with a machine-wide `~/.codex/_dispatch/gate4c.lock`, record PID/wait, bound waits to 1800 seconds, and let OS locks release on process death without evicting live owners.
- Regression evidence includes real Git rebase, process lock contention/death and recovery lifecycle; existing installations and running seats are not hot-patched by registry publication.
- D: stream Git archives to disk (MB_ARCHIVE_TIMEOUT defaults to 1800s); omit unchanged experiments/*/output/asm/*.json from exports and gate checkouts, with full fallback on any change or unknown ancestry and explicit scope/bytes/timing reports. Preserve full Git objects and review diffs.
- Build releases from the specified commit's blobs, independent of working-tree CRLF or uncommitted edits; still verify staged bytes against that commit and report the failing build stage.

## Codex dev-dispatch 0.1.0-dev.26 — 2026-10-27

- Carry the patrol prompt content inside the handover: `PATROL-PLAYBOOK.md` now inlines the v4.2–v4.6 live-template additions (review seat pinned to astra+high by user order, peak-hour guard, label after respawning a worker, T3 collection by report existence, Gitea API traps, temporary-root ruling, housekeep lock-skip norm) and adds a §15 summary of the template structure, its nine copy-block sections, and the version history, so a handover no longer ships a path to the prompt without its content.
- Per-window ticket state stays only in the live template file; the playbook copies structure and durable rules, never the perishable stage line.

## Codex dev-dispatch 0.1.0-dev.25 — 2026-10-27

- Port the packaged precheck self-test's #982 live fixture to the Codex-lineage patrol: the second real symbol becomes `snapshot_ledgers` (unique def, separate text face) because `_stuck_label_flow` exists only in the ZCode project-site lineage. The def/text quantifier verification is unchanged in strength, and `precheck.py --self-test` inside the package is green again; the failing state was caught by that same embedded gate after the dev.24 merge.
- Record the platform-lineage boundary explicitly: the ModelBridge project site keeps its own ZCode-flavored chain (GLM pools, PROVIDER_POOL, disk-low helpers); the published Codex package carries the platform-neutral mechanisms (full-history mirror, bounded gate budgets, fallback-report binding, archive safety) on the Codex lineage. No ZCode provider configuration enters this package.
- Same-version content changed after the dev.24 merge, so the release version moves to dev.25 per the install contract (a version never maps to two different trees).

## Codex dev-dispatch 0.1.0-dev.24 — 2026-10-26

- Sync the production-proven dispatch, review, patrol, precheck and accept chain into the maintained source, including review checkout/report and model-check dependencies that a fresh install would otherwise lack.
- Add the full-history precheck mirror so gate tests can read historical Git objects instead of failing on synthetic single-commit mirrors. Preserve the frozen byte contract, evidence fingerprint binding and anchor/merge probes.
- Require knowledge-first implementation and review: project knowledge, kb-access semantic/symbol/relation layers, then official or decompiled evidence before controlled experiments; repeated blind trial is not a substitute.
- Add `PATROL-PLAYBOOK.md` and `docs/CODEX-INSTALL.md` covering reproducible builds, other-AI installation roots, project initialization, isolated smoke checks, upgrades, rollback, and platform support boundaries.
- Record real verification only. No production issue, provider session, live merge or host task is changed by this maintenance edit.

## Codex dev-dispatch 0.1.0-dev.16 — 2026-10-16

- Preserve existing corpus clones: no destructive selfheal or recursive cleanup. Only a new standalone clone gains ownership; reuse requires matching identity, an exclusive tool lock, clean state and a HEAD integrated into freshly fetched main. Empty merges can abort only this run's verified merge. Successful clones are retained too.
- Preserve depletion and recovery scheduling when required quota evidence is unknown. Codex usage explicitly reports unsupported before ZCode configuration/database access; HUD displays N/A rather than zero usage. Keep ZCode data collection in its own source.
- Parse documented meta-review suffix arguments correctly; represent unknown process probes visibly rather than as lost or live workers. Require explicit bounded pagination completion, handle an empty usage-log directory and retain the host-follow timer while undocked.
- Add isolated regression modules to portable CI; preserve historical published dev.10 and installed consumers. Central tracking: #74–#81. No real sessions, providers, cleanup, product merge or GUI acceptance executed by this change.

## Codex dev-dispatch 0.1.0-dev.15 — 2026-10-16

- Refuse recovery ledger writes after an unknown/missing ledger or target record; retain valid originals and require a successful backup before replacement. Valid first creation remains supported. No cross-writer transaction guarantee.
- Preserve issue-owned nonstate label IDs and resolve the destination through the full paginated label catalog before any update.
- Report full local tracking branch candidates without automatically deleting remote branches; local merged refs do not attest the current remote tip.
- Publish/prune ledger snapshots only after all seven files copy and verify without detected drift; keep incomplete copies as PARTIAL evidence. No cross-file atomic-snapshot claim.
- Add isolated synthetic regression tests to portable CI. Published dev.10 and installed consumers remain unchanged. Central tracking: #69–#72.

## Codex dev-dispatch 0.1.0-dev.7 — 2026-09-23

- Restore both preference files after an ordinary save failure, retain valid mode/model/effort and reset-all drafts for retry, and report incomplete rollback explicitly.
- Serialize UI load/save operations within the server. Preserve installed user preferences; no crash-transaction or cross-process locking claim.
- Verify the staged release file set and bytes against the declared Git commit before packaging. Historical releases and ZCode remain unchanged.

## Codex generic 0.1.0-dev.2

- Import `mb-dispatch-any` and its contained payload as one maintained Codex source tree.
- Add D `single-model` mode, keeping workers and reviewers on one configured Flash model.
- Add reproducible Codex package manifests and versioned atomic install/rollback tooling.
- State explicitly that work items can move between AI sessions and are not bound to a main conversation or model.

All notable changes follow this file. Versions follow Semantic Versioning; pre-1.0 versions may change incompatible maintenance internals, but every release must still pass the documented gates.

## [Unreleased]

### Added

- Cursor host platform skeleton at `platforms/cursor/` with skill **`cteam`**
  (Cursor Agent team orchestrator). Explicitly separate from ZCode/Codex
  `mb-dispatch` tracks; conceptual affinity only (lanes, dry_route, evidence).

### Changed

- `cteam` 0.1.1: multi-agent review fixes — exec waves + integrate, mandatory
  verify/dry_route, authorized_actions, prompt injection hierarchy, evidence
  redaction, self-test checklist, catalog version/install metadata.
- macOS/Linux dev bootstrap: `.python-version`, `requirements-dev.txt`,
  `tools/bootstrap_dev_env.sh`, `tools/with_dev_python.sh` (Python ≥3.12 venv).
- Local canonical ZIP materialization from `sources/legacy` when the historical
  Windows capture is absent (`tools/materialize_canonical_zip.py`, pytest
  `conftest.py`, rebuilt-pin aware zip verification).
- macOS full-suite fixes: sibling TMPDIR outside the repo (avoids `/private`
  and in-repo scratch), casefold ZIP ordering for release archive rebuilds,
  and checked-in SQLite fixtures for Issue 009 rehearsal snapshot hashes.

- Replaced exclusive owner/task binding with authenticated-AI maintenance of existing issues while preserving immutable acceptance, evidence, event-chain, release, deployment, and live-change gates.

### Changed

- Repository governance expanded to cover both ZCode and Codex while keeping existing issues 001–009 exclusively ZCode-scoped.
- Added an independent Codex governance chain: C001 current-state inventory, C002 read-only independent review, and C003 evidence-based improvement planning, with milestones C0–C1.
- Added platform and variant governance skeletons without `SKILL.md`, source, installer, or activation content.
- Issue 001 now gates all downstream skill modification on proof of actual ZCode load paths, invocation entry points, shared-path topology, resolved hashes, and separate Codex inventory.
- Release versions, packages, installation targets, and acceptance are platform-specific and independently governed; compatibility-verified shared components use pinned versions and never auto-overwrite another platform.

## [0.1.0-dev.0] - 2026-09-13

### Added

- Independent repository governance, contribution, catalog, release, plan, and review documentation.
- Gitea issue and pull request templates.
- Maintenance roadmap covering baseline capture, packaging, identity, state, activation, model routing, candidate trees, UAT, and controlled migration.
- Private Gitea repository with nine open maintenance issues and five open milestones mapped by `governance/remote-index.json`.
- Audited source-only freezes of legacy generic ZIP members including its payload, two installed router files, installed-payload `hud.py`/`huddata.py` overrides, and native skill under a non-discoverable layout. A hash-verified recipe reconstructs the captured installed tree without duplicating it file-for-file.
- Capture-time provenance records that the frozen snapshot is internally consistent while later live-source drift makes current-live verification exit non-zero for issue 001 follow-up.
- Read-only source capture, audit, and Gitea governance verification tools.
- Frozen source-relative hash, three-way comparison, installed delta, and baseline audit evidence.

### Security

- Legacy inputs are classified as evidence and blocked from stable release until secrets and machine constants are audited.
- Exact original source bytes and the canonical legacy ZIP remain local-only.

[Unreleased]: http://192.168.3.2:8418/tianshuai/mb-dispatch-maintenance/compare/v0.1.0-dev.0...main
[0.1.0-dev.0]: http://192.168.3.2:8418/tianshuai/mb-dispatch-maintenance/src/tag/v0.1.0-dev.0
