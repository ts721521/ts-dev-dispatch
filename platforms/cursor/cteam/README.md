# cteam (Cursor)

| Field | Value |
| --- | --- |
| Host platform | **Cursor** (`platform:cursor`) |
| Skill name | `cteam` |
| Relation to mb-dispatch | **None as a package.** Ideas only (lanes, evidence, dry route). |
| Install target | Cursor personal skill `~/.cursor/skills/cteam/` or project `.cursor/skills/cteam/` |
| Status | Source mirror / candidate documentation — not a ZCode or Codex release artifact |

## Files

| Path | Role |
| --- | --- |
| [skill/SKILL.md](skill/SKILL.md) | Cursor Agent skill entry (discoverable as `cteam`) |
| [skill/reference.md](skill/reference.md) | State, handoff, evidence templates |
| [skill/prompts.md](skill/prompts.md) | Task sub-agent prompt skeletons |

## Install (Cursor)

```bash
# Personal (all projects)
mkdir -p ~/.cursor/skills
cp -R skill ~/.cursor/skills/cteam

# Or project-local
mkdir -p .cursor/skills
cp -R skill .cursor/skills/cteam
```

Then in Cursor Agent chat: `/cteam <task>` or ask to run the `cteam` skill.

## Explicit non-goals

- Does not replace `mb-dispatch` native/generic skills on ZCode or Codex.
- Does not use Claude Code TeamCreate, tmux, or `omc team`.
- Does not satisfy any ZCode 001–009 or Codex C001–C003 acceptance criterion.
