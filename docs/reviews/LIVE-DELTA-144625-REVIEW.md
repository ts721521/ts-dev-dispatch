# Source increment review — 14:46:25 UTC observation

Scope: differences from observation `20260913T141723Z-3e0e90d7` to
`20260913T144625Z-bc4e5973`. Independent reviewer: native Codex agent
`/root/alignment_workflow_review`. Static review only; no skill execution,
process changes, deployment, or issue-state changes.

Exact source bytes and hashes are bound by the successor
[manifest](../../sources/observed/zcode/windows/20260913T144625Z-bc4e5973/manifest.json).

| Increment | Disposition | Reason and prerequisite |
| --- | --- | --- |
| Native `scripts/appserver.py` | reject whole replacement | Generic code replaced native code, restoring writes to `finishedAt` while status is `running` and removing the native regression self-test. Selectively port dynamic model registration only after preserving native behavior. |
| Installed `pkg/mb-dispatch/scripts/appserver.py` | port intent | Dynamic requested-model registration is useful. Validate against the resolved provider's allowed models and real context/output/reasoning capabilities; do not assign arbitrary models universal capabilities. |
| Distribution `mb-dispatch/scripts/appserver.py` | port intent | Identical to installed code; maintain as the same logical change. Test unknown/invalid models and providers without reasoning support. |
| Installed `anyinit.py` | supersede | Stop/start semantics are useful, but recorded PIDs can be stale or reused; validate process identity before termination. Check task/kill command results and preserve truthful state on failure. Separate Windows commands from a future macOS adapter. Flag-only self-tests do not cover these failure paths. |
| Installed `SKILL.md` | port, deferred | Stop/start documentation depends on a correctly implemented and tested operation. Existing automatic ensure/upgrade instructions still need replacement. |
| Distribution `VERSION.txt` | packaging-only | Hash refresh accompanies the accepted source version; it is not provenance authentication. |

The reviewer scanned 141 added lines without finding new high-confidence
credential assignments, private-key blocks, token literals, or userinfo URLs.
The full intake audit also found no unresolved high-confidence secret patterns.
Neither result proves absence of all secrets or release safety.

Earlier HUD, quota-lane, fallback and generated-code findings in the
[prior review](LIVE-ALIGNMENT-REVIEW.md) remain unresolved. Intake records latest
bytes without accepting regressions as fixes. No issue completion is claimed.
