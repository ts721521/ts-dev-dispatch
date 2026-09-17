# Platform registry

This directory separates host platform from distribution style. ZCode and Codex
entries remain governance skeletons only (no live installer, activation hook,
configuration, task, session, or process control in the registry root). The
**Cursor** tree may ship Agent `SKILL.md` sources under `cursor/*/skill/` for
install into Cursor skill directories; that does not authorize ZCode/Codex live
activation.

| Platform | Governance track | Variants |
| --- | --- | --- |
| [ZCode](zcode/README.md) | Existing issues 001–009 and milestones M0–M4 | `mb-dispatch` native and `mb-dispatch-any` generic/router |
| [Codex](codex/README.md) | C001–C003 and milestones C0–C1 | `mb-dispatch` native and `mb-dispatch-any` generic/router |
| [Cursor](cursor/README.md) | Orthogonal Cursor Agent skills (not mb-dispatch issues) | `cteam` Cursor-native team orchestrator |

Every work item has exactly one platform label. Versions, packages, tags, manifests, installation targets, acceptance evidence, and releases are platform-specific. Shared components require explicit compatibility evidence and a pinned version; one platform never auto-updates or overwrites the other.

Cursor entries are **not** `mb-dispatch` variants. They must not be filed under ZCode 001–009 or Codex C001–C003, and must not share install paths or release archives with those platforms.
