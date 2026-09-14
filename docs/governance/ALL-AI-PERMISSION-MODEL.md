# All-authenticated-AI maintenance permission

On 2026-09-14 the user explicitly cancelled the exclusive owner, main-AI, task,
and conversation binding. Any AI authenticated to the private Gitea repository
and recording its real, non-empty `CODEX_THREAD_ID` may claim, implement, review,
append evidence, reopen, or complete an existing maintenance issue.

This changes the permission subject, not the acceptance standard. Each event is a
single append-only comment with contiguous `seq`, linked `prevhash`, canonical
`eventhash`, authenticated `actor`, real `thread_id`, and chained
`predecessor_thread_id`. The comment author must equal `actor`. Closure requires
exact ordered coverage of every immutable acceptance criterion, a non-empty basis
for every pass, and no pending criterion or blocker. Required independent review
cannot be self-approved merely because the same account has write access.

Historical events are not rewritten. Events before `permission-model-changed`
retain their former owner and predecessor validation. The transition binds the
canonical SHA-256 of [permission-model.json](../../governance/permission-model.json);
later events may use any authenticated actor and real thread while chaining from
the immediately preceding event.

The overlay applies to existing issues. New scope, issues, milestones, release
promotion, deployment, installation, and live skill/configuration/process changes
remain separately gated. Shared credentials are repository access, not proof of a
particular AI identity.

Use `python tools/gitea_governance.py verify` for read-only verification.
`authorize-issue --issue KEY` records the transition once. `note --issue KEY
--note-file PATH` appends evidence. `audit --issue KEY --audit-file PATH` accepts a
JSON object containing `note` and the existing full status-audit `payload`; the
tool validates immutable acceptance coverage before changing issue state.
