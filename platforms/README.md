# Platform registry

This directory separates host platform from distribution style. It contains governance skeletons only: no `SKILL.md`, executable source, installer, activation hook, configuration, task, session, or process control.

| Platform | Governance track | Variants |
| --- | --- | --- |
| [ZCode](zcode/README.md) | Existing issues 001–009 and milestones M0–M4 | `mb-dispatch` native and `mb-dispatch-any` generic/router |
| [Codex](codex/README.md) | C001–C003 and milestones C0–C1 | `mb-dispatch` native and `mb-dispatch-any` generic/router |

Every work item has exactly one platform label. Versions, packages, tags, manifests, installation targets, acceptance evidence, and releases are platform-specific. Shared components require explicit compatibility evidence and a pinned version; one platform never auto-updates or overwrites the other.
