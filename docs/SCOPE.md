# Platform and style scope

Recorded 2026-09-13 under the maintenance handoff from thread `01a0530a-57c7-7782-b0f9-ed12254b2b78` to sole owner thread `01a09ac1-5286-77e0-bf98-6e802392de19`.

User scope statement:

> 正在使用的 mb-dispatch、mb-dispatch-any 在 ZCode 和 Codex 有两个版本，要区别分开；现在建立工单的是 ZCode 里面的。

Host platform and distribution style are independent dimensions. The environment used to perform maintenance does not determine the target platform.

| Host platform | Native style | Generic/router style |
| --- | --- | --- |
| ZCode | In scope for existing issues 001–009, subject to issue 001 host-path proof | In scope for existing issues 001–009, subject to issue 001 host-path proof |
| Codex | Excluded from existing issues 001–009; inventory separately only | Excluded from existing issues 001–009; inventory separately only |

The current maintenance owner happens to operate through a Codex task. That is execution provenance only; it does not make the archived source or the nine tickets Codex-targeted skill work.

## Source attribution gate

The host ownership of the historical 56-source set has not been proven. Its `.agents` paths, names, descriptors, and similarity to `mb-dispatch` or `mb-dispatch-any` are insufficient evidence that ZCode loads it. Preserve it as historical, capture-time evidence with host attribution `pending`.

Issue 001 must, in a future authorized maintenance turn, use safe read-only evidence without modifying any live file, configuration, task, session, or process and without reading secrets. This statement does not authorize live access during repository initialization. The future checks must:

1. identify the real ZCode skill loading paths and invocation entry points;
2. identify links, junctions, shared directories, or other indirection used by ZCode;
3. hash the files ZCode actually resolves and loads;
4. separately inventory and label the corresponding Codex paths and hashes; and
5. prove whether any path or file is shared across ZCode and Codex.

Until this evidence is recorded, source host attribution remains pending and all downstream skill modification is blocked. Unknown facts must remain `pending`; do not infer them from `.agents` paths or matching names.

Safe future evidence may read non-secret load paths, invocation entry points, links or junction metadata, and source bytes only to compute hashes. If those facts cannot be established safely without secrets or mutation, leave them `pending`.

The original [ticket definitions](../governance/tickets.json) and their recorded definition hashes remain unchanged. [scope-correction.json](../governance/scope-correction.json) is the user-authorized scope overlay, and [scope-correction-receipt.json](../governance/scope-correction-receipt.json) is the read-back evidence for the append-only remote event. The overlay narrows interpretation; it does not rewrite historical issue definitions or events.

If any source is shared, first create isolated platform-specific candidate and deployment paths. Do not modify a shared file in place or allow ZCode work to change the Codex skill. Release artifacts, tags, manifests, install targets, pointers, state namespaces, and discovery checks must name the host platform explicitly.
