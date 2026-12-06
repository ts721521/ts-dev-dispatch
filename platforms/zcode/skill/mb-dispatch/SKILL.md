---
name: mb-dispatch
description: Dispatch ZCode issue work through small role-based work items with explicit model routing, proportional review, and optional engineering-knowledge support.
---

# ZCode dispatcher

Use this skill to plan or launch work for a numbered issue. Keep ZCode and Codex roots separate, use one worktree per issue, and prefer the shortest workflow that can safely deliver the requested result.

Before choosing a model, load the global configuration with `scripts/dispatch_config.py`. Entry scripts (`spawn.py`, `control.py`, `host_adapter.py`) add their own `scripts/` directory to `sys.path`, so `python -I scripts/spawn.py ...` works; `api.py --help` stays offline and does not open the API factory. Modes, role prompts, and role model order are shared by every project; legacy `<project>/.mb-dispatch/zcode.json` files are ignored. The available model catalog is re-read from ZCode's own `~/.zcode/v2/config.json` provider/model entries on each load and spawn. The dispatcher stores no provider credentials, endpoints, headers, tokens, or environment values. The modes are `tier`, `flash-all`, `flash-everything`, and `single-model`; modes choose models and their order, not role responsibilities. Configuration changes affect new work only. A `worker` remains a worker in every mode; choose `complex` explicitly when the work requires it.

## Roles

- `coordinator`: understand the goal, create the fewest necessary work items, assign ownership and dependencies, and aggregate product and knowledge status. It normally does not edit production code.
- `worker`: implement a bounded ordinary change within ownership, reuse existing patterns, and run the smallest checks that prove the acceptance criteria. Do not add unrequested abstractions, gates, dependencies, or cleanup.
- `complex`: follow the worker contract for cross-module, migration, or blocking black-box work. Reverse only enough of a black box to decide and verify the current implementation.
- `reviewer`: use a fresh session to inspect the fixed diff and verification evidence. Report functional or directly relevant risks with concrete evidence and the smallest repair; do not edit code or block on style preferences.

Do not create a fifth role, controller service, state machine, approval file, knowledge adapter, or persistent orchestration layer. The current dispatcher session performs the small amount of controller logic described below.

## Work item contract

Launch role work through `python scripts/spawn.py launch ... --task-json '<JSON>'`. Keep the input small:

The default worker channel is `scripts/zcode_worker_bridge.py`, which uses the installed ZCode CLI's `app-server --stdio` interface. It is discovered from the bundled ZCode installation and receives only the work item, role prompt, and safe provider/model route through `MB_DISPATCH_INPUT_JSON`; it does not read dispatcher credentials or activation state. `--worker-argv-json` remains an explicit test/integration override. If ZCode, Node.js, or the required app-server protocol is unavailable, launch returns a specific bridge error and never reports synthetic success.

On Windows, omit `--worktrees-root` to use the stable, user-writable short default `<user-home>\\mbw\\<project-key>`, where the project key is a safe repository basename plus a short path hash (at most 24 characters). Prepare the issue worktree directly beneath that root, using the branch as its single directory name; the dispatcher only locates and verifies it and never creates a worktree. Do not default to drive-root paths that may require elevated permissions or deep roots such as `.mb-dispatch\\workers\\...`. Existing callers may still pass an explicit `--worktrees-root`; it is preserved unchanged. If the selected root plus branch exceeds the lightweight path budget, shorten the root or branch before launch rather than changing Windows long-path policy.

```json
{
  "role": "coordinator|reviewer|worker|complex",
  "task": "current work item",
  "ownership": ["allowed files or read-only scope"],
  "acceptance": ["observable completion conditions"],
  "context": "optional",
  "id": "optional",
  "depends_on": ["optional"],
  "reverse_required": "optional"
}
```

Each role returns the minimum useful result:

```json
{
  "status": "complete|blocked|changes-requested|comment",
  "changed_files": [],
  "verification": [],
  "blockers": []
}
```

Every `worker` and `complex` final report must use ordinary Markdown and Unicode spaces. Do not emit HTML space entities such as `&#x20;`.

Knowledge and reverse fields are added only when their flows are triggered. Preserve the launcher's `actual` provider metadata and returned `session_id`; do not replace real launch failures with synthetic business success.

## Workflow

1. Run `python scripts/precheck.py issue ISSUE --skill-root SKILL_ROOT` once before managed work. Add a probe only when the invoked feature needs a direct smoke test.
2. Load configuration and preview routing with `scripts.spawn.dry_route(...)`. Preview must not write state or advance routing cursors.
3. Choose the shortest path:
   - One bounded, dependency-free implementation item: launch `worker` directly.
   - Multiple items, dependencies, migration, or a complex blocking black box: ask `coordinator` for the minimum work-item plan, then launch the assigned `worker` or `complex` roles.
4. Parallelize at most two execution roles, and only when files and shared resources such as lockfiles, generated outputs, test databases, caches, and worktrees do not conflict.
5. Review proportionally. If there is no code diff, skip review. A normal code diff gets one `reviewer` in a fresh session, bound to the current base, diff, and allowed files. Add a second reviewer only when the user requests it or the change has a concrete security or irreversible data/migration risk.
6. Treat `comment` as non-blocking. For `changes-requested`, repair only the cited item and run at most one fresh re-review. If it still fails, report `blocked` with evidence instead of entering a review loop.
7. Aggregate fixed result fields directly. Reuse `coordinator` for final synthesis only when results genuinely require model judgment.
8. After a PR or branch is confirmed merged, preserve required evidence and immediately clean up its temporary Git worktree as part of that work item's closeout. Remove only the exact, non-primary, non-current path when it is clean, unlocked, has no active task, and its `HEAD` is verified reachable from the target branch. Use `git worktree remove <exact-path>` without `--force`, then `git worktree prune`, and delete the merged local branch with `git branch -d`. Never use `git clean`, raw recursive directory deletion, or forced worktree or branch removal for this cleanup. Report `cleanup=removed(<exact-path>)`; if any condition fails, retain the worktree and report `cleanup=retained(<exact-path>: <reason>)`.

Use `scripts/api.py` for issue reads and requested updates. External mutations use deterministic operation keys and reconcile an unknown comment outcome before a retry. Do not invent separate approval artifacts.

Open the local configuration page with `python scripts/control.py` only when the user wants to change modes, role prompts, or model order. `--project-root` remains a deprecated compatibility argument and is ignored. Add, remove, enable, or edit models and providers in ZCode itself; the page shows a read-only safe projection and can re-read it on demand. Store credentials and endpoints only in ZCode's provider configuration, never dispatcher JSON.

## Engineering knowledge

The fixed engineering corpus is [`tianshuai/s3d-knowledge-corpus`](http://192.168.3.2:8418/tianshuai/s3d-knowledge-corpus). Consult it only when project code, tests, applicable `AGENTS.md`, configuration, and README do not already answer a material engineering question.

- Resolve the selected corpus ref once per task and keep that commit as the task's snapshot. Do not continually refresh it during the task.
- Navigate from `AI_START.md` to the relevant platform entry, preferring `TASKS.md`, then README or `00_INDEX.md`.
- Use semantic, symbol, or relation search according to the question. Keep at most five relevant knowledge items per work item; stop when the implementation decision is supported.
- Recheck every critical corpus fact with `git show <corpus_commit>:<path>`. If search services are unavailable, use this exact Git reading path as the fallback.
- Record only exposed snapshot metadata. Mark unavailable or inferred evidence `needs-verification`; do not fabricate index revisions.
- Treat the local `C:/Github/s3d-knowledge-corpus` worktree as read-only: do not checkout, reset, pull, or clean it.

User requirements and reproducible project evidence outrank corpus material. Report material conflicts rather than silently selecting the more convenient source.

## Blocking black boxes

Reverse engineering is a fallback, not a standard stage. Trigger it only when an undocumented API, binary, COM/Interop surface, file format, protocol, or host behavior blocks implementation, or when documentation conflicts with observed behavior in a way that changes the design.

1. Check the project and corpus for an existing answer.
2. State one to three questions that must be answered.
3. Prefer static evidence. Add the smallest dynamic observation only when static evidence cannot answer a blocking question.
4. Keep dynamic work on an authorized target in a local or isolated environment, read-only and reversible by default.
5. Link each finding to evidence, mark limitations or unreproduced claims `needs-verification`, and stop as soon as the current product decision can be implemented and tested.

Do not expand a blocking question into full-target reverse engineering, a reusable reverse platform, or exhaustive evidence collection.

## Knowledge delta and external writes

Create a knowledge delta only for a newly verified mechanism that is reusable across projects. Record it first in the consuming project's existing research location when one exists; do not create a documentation hierarchy for ordinary known facts. Keep one canonical body and propose the smallest matching corpus update.

Creating or updating an `R-CORPUS` issue, pushing a branch, or opening a PR changes an external repository and requires explicit user authorization. Without it, return a handoff containing the target path, proposed patch or diff, commit summary, and reproduction evidence. Never push directly to corpus `main` and never create an approval file.

Report completion on two independent axes:

- `product_status=complete|blocked`
- `knowledge_status=none|handoff-required|pr-open|merged`

`none` means no reusable delta. `handoff-required` means a reusable delta exists but no corpus PR is open. `pr-open` requires a real PR URL. Only a merge reachable from corpus `main` is `merged`. Product completion does not wait for the knowledge change to merge.

## Boundaries

- Never write Codex's `.agents` tree from a ZCode flow.
- Do not register scheduled tasks or start background patrols merely because the skill was discovered.
- Validate provider capabilities when dispatch invokes that provider, not during installation.
- Allow private-network HTTP only for a trusted RFC1918 or loopback IP; reject public HTTP origins.
- Run only checks needed for the changed user journey. Stop after the requested outcome and proportional verification pass; record optional hardening as follow-up work.
