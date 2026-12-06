# TS-dev-dispatch · Codex 调度

One universal development-dispatch skill for Git projects, including ModelBridge.
Project-specific build, knowledge-base and verification rules come from each project's AGENTS.md and documentation.

- Source: `source/`
- Public source entry: `ts-dev-dispatch` (`TS-dev-dispatch`); source version `0.1.0-dev.37`.
- Internal `pkg/mb-dispatch/WORKFLOW.md` is supporting documentation, not a second discoverable skill.
- Canonical install target: `%USERPROFILE%\.agents\skills\ts-dev-dispatch`
- Releases: `%USERPROFILE%\.agents\skill-releases\ts-dev-dispatch\<version>`
- Portable green configurator: built on demand via `tools/build_codex_config_app.py` (`TS-Dispatch-Config.exe`), with one-click skill install/upgrade, 9 curated multi-model combos (including Magpie Golden Triangle `coding-fast` + `coding-main` + `coding-deep` and cross-family Claude/GPT/DeepSeek/GLM combinations), live 4-step pipeline preview, automatic post-delivery review handoff (`auto_review`), and default gate profile selection (`default_gate_profile`).
- Dual-track orchestration: quickstart with `anyinit.py ready`; supports both Gitea ticket workflows (`spawn.py` + `api.py`) and ticketless local task card workflows (`local_task.py`) including repositories without a Gitea remote.
- Version and package hashes: [catalog](../catalog.json).

B (flash-all, Golden Triangle) is the default; A/B/C/D support both Magpie local gateway routing (`mac/group/coding-fast`, `mac/group/coding-main`, `mac/group/coding-deep` and custom `magpie-models.json` entries) and OpenAI GPT-6 (`gpt-6-luna`, `gpt-6.2-sol`, `gpt-6.2-astra`), automatically following `~/.codex/config.toml` or explicit `dispatch.json` provider selection.
Every invocation first runs `source/model_check.py`, then checks current official model
guidance against the Codex-visible catalog before dispatch. The read-only helper reports
stale/missing catalogs, unknown models and old Sol configuration; it never claims global
freshness or changes explicit pins. `anyinit.py ensure` also prints this audit.
Global `dispatch.json` contains fast/standard/strong/single model choices and optional
per-mode role model/effort overrides. `config_ui.py` edits the same configuration that
the launcher consumes; `auto` preserves risk-aware routing. Main coordinator settings
are recommendations, not a change to the running Codex conversation.
Default routing never selects max/ultra, and D never changes models automatically.
The D routing self-test reads the selected model and role efforts from `dispatch.json`,
while checking risk-based defaults for `auto` and retaining the existing turn budgets.
Existing Codex project worker roots remain under `~/mcw`, so project state is not silently moved.
The ModelBridge project's own `mb-dispatch` and ZCode installations are not overwritten or called.

Build with `tools/build_codex_generic.py`; install/rollback with `tools/codex_generic_deploy.py`.
The installer preserves historical packages and retires the old generic entry outside the skill discovery tree.
Historical evidence, plans and release manifests retain their original names.

## Configuration presets

The Python standard-library localhost UI (`source/pkg/mb-dispatch/scripts/config_ui.py`)
runs independently of the Codex window and uses a normal browser; it is not a bundled EXE.
The first screen shows the active global scheme, A/B/C/D recommendations and one Apply
action. Advanced model/effort/prompt controls are collapsed; route previews follow drafts.
Save creates or updates a named personal scheme in `dispatch-presets.json`, without
changing active dispatch. Apply alone changes future dispatch. Copy creates another
personal scheme; deleting one never deletes the already-applied configuration.
Recommendations restore complete factory model slots, role efforts and role prompts.
Factory reset loads B (flash-all, Golden Triangle) into a draft and keeps personal schemes. Opening/upgrading never
resets saved preferences. Repeated desktop launches reuse one localhost service per
Codex home instead of starting more servers. After a skill upgrade, restart an already
running configuration service once to load the updated Python code.

## Reuse on another machine

Install Python 3.11+, Git and Codex, then sign in to Codex on that machine. Use this
repository's build/deploy tools and the versioned archive/hash in the catalog to install
the **whole** skill (including `anyinit.py`, `pkg/**` and the UI) under that user's
`.agents/skills/ts-dev-dispatch`. Optionally transfer only `dispatch.json` and
`dispatch-mode.json` and `dispatch-presets.json` into the destination Codex home; they
contain model/mode preferences and user-written role prompts, not login credentials.
Do not copy the entire `.codex` tree, logins, sessions, logs or generated worker trees.
Regenerate desktop shortcuts using that machine's Python and skill paths; the existing
Windows `.lnk` is not portable. The stdlib UI is portable in design; this release is
locally smoke-tested on Windows, not claimed tested on macOS/Linux.

The intended central catalog is
[`ai-skills-central`](http://192.168.3.2:8418/tianshuai/ai-skills-central): keep this
repository as the authoritative external source, pin immutable commits/releases there,
and distribute the full package. Do not fork a second UI/skill implementation into the
center. Its external sync must preserve the complete payload before it can replace
this repository's installer; registration alone is not a successful installation.

## TS source identity

The public name and active install directory are `ts-dev-dispatch`. The maintained source path stays `platforms/codex/dev-dispatch/source`; internal `pkg/mb-dispatch` paths and project instance names are unchanged. New installs and rollbacks use `skills/ts-dev-dispatch` and releases use `skill-releases/ts-dev-dispatch`. Upgrades move positively identified old `skills/dev-dispatch` entries outside discovery, preserving them under the historical release store; unknown entries are retained and explicitly reported. Old release stores remain historical evidence. Global Codex configuration and generated project worker roots are preserved.

The catalog current source entry names `ts-dev-dispatch` and its source version. `loader_path` is null until separately verified deployment; `legacy_loader_path` records the previous compatibility path. The catalog top-level version, published release manifest, generic release hashes and historical observations still describe the existing `0.1.0-dev.10` publication. They are not evidence that the renamed source has been packaged, released or loaded.

## Project gate budget

Precheck runs the checked branch's complete `tools/check_gate.py` with a default
600-second parent timeout. A project can commit `.codex-dispatch.json` containing
`{"gate_timeout_seconds": 7200}` to allow a longer gate. The value must be an integer
from 600 to 14400 seconds; booleans, strings, malformed JSON, non-object roots and
unreadable files fail the gate before launching it. Existing metadata keys may
share this file. The budget is read from the checked tree, including an archive
export, and does not use machine overrides or paths identifying a particular project.

The parent budget covers the entire serial gate, not each child step. ModelBridge
uses 7200 seconds to accommodate its 5400-second child limit plus 1800 seconds for
other checks; this is an operational budget, not a guarantee that every child can
consume its maximum sequentially. A nonzero gate exit still fails, and
`TimeoutExpired` still propagates. No checks are removed. Build/install and
`anyinit.py ensure` distribute this code; do not edit generated MCW scripts.

## Dispatch defaults (ModelBridge #1382)

`spawn` and `review` check the local model catalog before preparing a worktree or
launching a process, including dry runs and explicit model overrides. Missing,
malformed, stale (>24 hours), unknown or unavailable catalog entries require review;
no model is selected by guessing its name. The universal `model_check.py` entry and
project script share the same implementation. Official model review remains separate.
After a successful launch both paths set `S-执行中`; an existing `S-审查` is held
with the existing `labelHeld` record. Label API failure remains a visible warning
because the worker is already running. Dry runs and failed launches do not label.

`dispatch.json` now accepts `sandbox_mode`: `read-only`, `workspace-write` (default),
or `danger-full-access`. Both `exec` and `exec resume` use it. On the ModelBridge
machine, explicitly preserve the previously approved full-access setting with:

```powershell
python <skill-root>/pkg/mb-dispatch/scripts/codex_runtime.py config set --sandbox-mode danger-full-access
```

Install the new package before setting this new key; older packages reject unknown
keys. Before rollback to dev.19 remove the new key (that release hardcodes full access).
The configuration belongs to the active Codex home, not to a model name or repository
allowlist. No other machine inherits the ModelBridge exception.

`api.py merge` now uses the same bounded retry path as `accept`: three 15-second
waits for persistent HTTP 405, then an explicit structural-rejection diagnostic.
The existing method order and acceptance gates remain. Success requires PR `merged`
readback, including for empty or non-JSON HTTP 200 responses. After any HTTP 2xx,
only reads are retried (three 15-second waits). If `merged=true` remains unconfirmed,
the command stops with an unknown-outcome diagnostic: no further merge POST, local
merge fallback, closeout or deployment. The local fallback remains available only
after explicit non-2xx failures. Tests exercise these service responses offline,
without merging a real PR or weakening project gates.
