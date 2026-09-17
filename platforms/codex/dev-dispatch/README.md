# Codex `dev-dispatch`

One universal development-dispatch skill for Git projects, including ModelBridge.
Project-specific build, knowledge-base and verification rules come from each project's AGENTS.md and documentation.

- Source: `source/`
- Public entry: `dev-dispatch`; replaces the generic `mb-dispatch-any` name.
- Internal `pkg/mb-dispatch/WORKFLOW.md` is supporting documentation, not a second discoverable skill.
- Live target: `%USERPROFILE%\.agents\skills\dev-dispatch`
- Releases: `%USERPROFILE%\.agents\skill-releases\dev-dispatch\<version>`
- Version and package hashes: [catalog](../catalog.json).

A/B/C/D modes and global Codex model configuration are unchanged by the rename.
Existing Codex project worker roots remain under `~/mcw`, so project state is not silently moved.
The ModelBridge project's own `mb-dispatch` and ZCode installations are not overwritten or called.

Build with `tools/build_codex_generic.py`; install/rollback with `tools/codex_generic_deploy.py`.
The installer preserves historical packages and retires the old generic entry outside the skill discovery tree.
Historical evidence, plans and release manifests retain their original names.
