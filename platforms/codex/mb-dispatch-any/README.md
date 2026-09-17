# Codex generic `mb-dispatch-any`

This directory contains the maintained Codex router and its contained generic
`mb-dispatch` payload as one release and rollback unit.

- Platform: `codex`
- Variant: `generic`
- Current version: `0.1.0-dev.1`
- Human-edited source: `source/`
- Live target: `%USERPROFILE%\.agents\skills\mb-dispatch-any`
- Immutable release store: `%USERPROFILE%\.agents\skill-releases\mb-dispatch-any\<version>`

The release supports four routing modes:

| Mode | Behavior |
| --- | --- |
| A `tier` | Use the configured tier table. |
| B `flash-all` | Workers use Flash; review remains on the strong model. |
| C `flash-everything` | Workers and review use Flash; repeated worker rework may escalate. |
| D `single-model` | Workers and review stay on the same configured Flash model, including rework. |

Modes change model routing only. Work items remain role based and can be resumed
by any AI session that can read the issue, branch, and dispatcher ledger.

Build a reproducible package with `tools/build_codex_generic.py`. Install or
roll back an exact package with `tools/codex_generic_deploy.py`. Installation
keeps the router and contained payload together, verifies the external archive
digest, stores the immutable release, atomically replaces the live tree, and
restores the previous tree if the functional smoke fails.
