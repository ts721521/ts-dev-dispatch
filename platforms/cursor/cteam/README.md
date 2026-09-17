# cteam (Cursor)

| Field | Value |
| --- | --- |
| Host platform | **Cursor** (`platform:cursor`) |
| Skill name | `cteam` |
| Relation to mb-dispatch | **None as a package.** Ideas only (lanes, evidence, dry route). |
| Install target | Cursor personal skill `~/.cursor/skills/cteam/` or project `.cursor/skills/cteam/` |
| Status | Candidate documentation / skill source — not a ZCode or Codex release artifact |
| Version | See `platforms/cursor/catalog.json` (`cteam.version`) |
| Canonical | **This tree** (`platforms/cursor/cteam/skill/`) |
| Install copies | `~/.cursor/skills/cteam/` or `.cursor/skills/cteam/` (must be re-copied after edits) |

## Files

| Path | Role |
| --- | --- |
| [skill/SKILL.md](skill/SKILL.md) | Cursor Agent skill entry (discoverable as `cteam`) |
| [skill/reference.md](skill/reference.md) | State, handoff, evidence, self-test |
| [skill/prompts.md](skill/prompts.md) | Task sub-agent prompt skeletons |

## Install (Cursor)

Edit **canonical** files here first, then copy:

```bash
# Personal (all projects)
mkdir -p ~/.cursor/skills
rm -rf ~/.cursor/skills/cteam
cp -R skill ~/.cursor/skills/cteam

# Or project-local
mkdir -p .cursor/skills
rm -rf .cursor/skills/cteam
cp -R skill .cursor/skills/cteam

# Smoke
test -f ~/.cursor/skills/cteam/SKILL.md && wc -l ~/.cursor/skills/cteam/SKILL.md
```

Runtime artifacts: add `.cteam/` to the **target project's** `.gitignore`.

Then in Cursor Agent chat: `/cteam <task>` (do not re-route to `/omc-teams` inside Cursor).

## Explicit non-goals

- Does not replace `mb-dispatch` native/generic skills on ZCode or Codex.
- Does not use Claude Code TeamCreate, tmux, or `omc team`.
- Does not satisfy any ZCode 001–009 or Codex C001–C003 acceptance criterion.
