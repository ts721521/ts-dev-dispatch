---
name: Maintenance work item
about: Owner-only template for planned mb-dispatch maintenance work
title: "[NNN] "
labels: "maintenance"
assignees: ""
---

> Issue state may be mutated only by owner thread `01a09ac1-5286-77e0-bf98-6e802392de19`. Other agents return implementation or review evidence without claiming or editing the issue.

## Authority

- Owner thread: `01a09ac1-5286-77e0-bf98-6e802392de19`
- Transferred from: `01a0530a-57c7-7782-b0f9-ed12254b2b78`
- Original authorization: user-directed independent maintenance handoff

## Scope

Describe the bounded result.

## Prerequisites

- List issue dependencies.

## Acceptance criteria

- [ ] Add measurable acceptance evidence.

## Evidence

- Commit/tree/archive hashes:
- Tests/review:
- Known gaps:

## Append-only events

```json
{"seq":1,"prevhash":"0000000000000000000000000000000000000000000000000000000000000000","actor":"AUTHENTICATED_GITEA_LOGIN","thread_id":"01a09ac1-5286-77e0-bf98-6e802392de19","predecessor_thread_id":"01a0530a-57c7-7782-b0f9-ed12254b2b78","timestamp":"RFC3339","issue_key":"NNN","action":"issue-created","payload":{},"eventhash":"TO_COMPUTE"}
```

The event is embedded in a `maintenance-event` HTML comment. Compute `eventhash` from canonical JSON with `eventhash` omitted. Only the owner governance tool may append it.
