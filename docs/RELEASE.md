# ZCode build and installation

New ZCode versions use one maintained native source tree at `platforms/zcode/skill/mb-dispatch`. Historical `0.2.0-dev.0` candidates and evidence remain immutable, but new releases must not duplicate source into baseline, overlay, candidate, and release directories.

## Build

Build one native ZIP with `tools/build_zcode_release.py`. The builder vendors only the three runtime core modules required by the skill, creates a reproducible archive, and prints its SHA-256. Generated ZIPs are not committed by default.

## Install

`tools/zcode_deploy.py` performs the complete development-preview installation:

1. reject an invalid digest, unsafe ZIP, linked target, or ZCode/Codex root overlap;
2. extract beside the destination;
3. move the existing skill to one backup when present;
4. atomically rename the staged skill into `.zcode/skills/mb-dispatch`;
5. verify the skill layout and run one functional precheck smoke;
6. restore the backup, or remove a failed first install, when smoke fails.

No pointer hierarchy, deployment journal, capability matrix, authorization JSON, scheduled task, generic package, or promotion state machine participates in this path.

## Test policy

Pull requests gate on the user-visible path: package safety, root isolation, first install, replacement, rollback on smoke failure, skill layout, one functional precheck, and the core dispatch contract. Exhaustive fault injection belongs in an explicitly requested hardening or stable-release run; it must not block an ordinary development preview.

Codex and ZCode remain separate roots. No ZCode command may write the Codex `.agents` tree.
