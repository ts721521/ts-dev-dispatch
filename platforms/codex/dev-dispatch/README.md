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
