# Codex `dev-dispatch`

One universal development-dispatch skill for Git projects, including ModelBridge.
Project-specific build, knowledge-base and verification rules come from each project's AGENTS.md and documentation.

- Source: `source/`
- Public entry: `dev-dispatch`; replaces the generic `mb-dispatch-any` name.
- Internal `pkg/mb-dispatch/WORKFLOW.md` is supporting documentation, not a second discoverable skill.
- Live target: `%USERPROFILE%\.agents\skills\dev-dispatch`
- Releases: `%USERPROFILE%\.agents\skill-releases\dev-dispatch\<version>`
- Version and package hashes: [catalog](../catalog.json).

A/B/C/D use GPT-6 Luna, Sol and Astra, with Sol as the balanced development default.
Global `dispatch.json` contains fast/standard/strong/single model choices and optional
per-mode role model/effort overrides. `config_ui.py` edits the same configuration that
the launcher consumes; `auto` preserves risk-aware routing. Main coordinator settings
are recommendations, not a change to the running Codex conversation.
Default routing never selects max/ultra, and D never changes models automatically.
Existing Codex project worker roots remain under `~/mcw`, so project state is not silently moved.
The ModelBridge project's own `mb-dispatch` and ZCode installations are not overwritten or called.

Build with `tools/build_codex_generic.py`; install/rollback with `tools/codex_generic_deploy.py`.
The installer preserves historical packages and retires the old generic entry outside the skill discovery tree.
Historical evidence, plans and release manifests retain their original names.

## Configuration presets

The Python standard-library localhost UI (`source/pkg/mb-dispatch/scripts/config_ui.py`)
runs independently of the Codex window and uses a normal browser; it is not a bundled EXE.
Automatic options show their recommended model/effort, and the preview follows draft edits.
“加载本模式推荐” clears only that mode's role overrides, retaining the model slots.
“恢复全部默认配置” loads factory model slots/all four automatic modes and selects A.
Both require the single Save action; opening or upgrading never resets saved preferences.

## Reuse on another machine

Install Python 3.11+, Git and Codex, then sign in to Codex on that machine. Use this
repository's build/deploy tools and the versioned archive/hash in the catalog to install
the **whole** skill (including `anyinit.py`, `pkg/**` and the UI) under that user's
`.agents/skills/dev-dispatch`. Optionally transfer only `dispatch.json` and
`dispatch-mode.json` into the destination Codex home; they contain model/mode preferences.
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
