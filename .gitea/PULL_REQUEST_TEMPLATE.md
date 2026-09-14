## Linked maintenance issue

Issue URL and acceptance criteria addressed:

## Change

Describe the bounded implementation and affected candidate tree.

## Evidence

- Base commit:
- Head commit:
- Native tree SHA:
- Generic tree SHA:
- Archive SHA-256, if applicable:
- Targeted tests:
- Compile/unit/self-test/package/discovery/fault UAT results:

## Safety review

- [ ] No credentials, real ZCode configuration, logs, session databases, or runtime state are included.
- [ ] Any non-secret legacy machine path, username, internal hostname, or vendor constant is confined to source evidence, classified by the `sources/` audit, and has not been promoted into a stable release candidate.
- [ ] No live installation, activation, patrol, bootstrap, or product-repository mutation was performed.
- [ ] Source identity and drift checks passed.
- [ ] Required failures were not downgraded to warnings.
- [ ] Review evidence is bound to the exact head commit and tree hashes.

Any authenticated AI may open and complete this pull request. The PR must pass `local/full-suite` and the protected Gitea Actions context; Gitea then merges it automatically and deletes the source branch. Issue, milestone, release, deployment, and live-state changes still follow their separate evidence and authorization gates.
