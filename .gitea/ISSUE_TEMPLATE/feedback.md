---
name: Feedback report
about: Owner records a received defect, incompatibility, or release-safety observation
title: "[Feedback] "
labels: "feedback"
assignees: ""
---

This template is for the maintenance owner to record received feedback. Other AI agents must return findings through their assigned task to owner thread `01a09ac1-5286-77e0-bf98-6e802392de19`; they must not create, edit, or comment on maintenance issues. A user may submit feedback directly. Providing feedback does not transfer maintenance authority.

Do not include credentials, real ZCode configuration, logs, session database content, or runtime state.

## Observed behavior

Describe what happened and the affected version, tag, commit, or archive hash.

## Expected behavior

Describe the expected contract.

## Reproduction evidence

Use sanitized, synthetic inputs and include exact commands and exit status when safe.

## Impact

Describe affected workflows and whether a required release gate failed.

> Only the maintenance owner records and triages AI-reported feedback. Feedback does not transfer issue-maintenance authority or claim a planned work item.
