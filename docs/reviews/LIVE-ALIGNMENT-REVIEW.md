# Live baseline alignment review — 2026-09-13

Independent source reviewer: Codex native subagent `/root/identity_review`.
Workflow reviewer: `/root/alignment_workflow_review`.
Capture: `20260913T141723Z-3e0e90d7`.

Disposition: **preserve as observed intake; do not promote the live code wholesale
to a candidate or tested release.** Static review found regressions worth tracking.
No live script was executed and no installed file was repaired by this review.

The findings below refer to the exact source hashes in the
[import manifest](../../sources/observed/zcode/windows/20260913T141723Z-3e0e90d7/manifest.json).
Paths are original paths within that manifest; line numbers refer to those bytes.

| Finding | Evidence | Follow-up disposition |
| --- | --- | --- |
| Native HUD lost native safeguards | `native/scripts/hud.py:475,795`; new native HUD equals installed generic HUD byte-for-byte. Compared with historical native, code-stamp reload protection and worktree dirname mapping/self-test are removed | Reject wholesale replacement; preserve native behavior and selectively port new preferences |
| Strong lane includes Flash-only pools | `generic-zip/adapt.py:264`; `generic-zip/mb-dispatch/scripts/quota_state.py:80` takes all `GLM_POOLS` | Fix explicit strong/Flash lane separation and test disjoint pools |
| Fallback can reselect exhausted Flash lane | `generic-zip/mb-dispatch/scripts/spawn.py:1161` reroutes fallback model through `_lane_for`; `glm-5.3-flash` selects Flash again | Pass explicit fallback capability/lane and test exhausted/all-unavailable cases |
| Fallback model inserted into generated code without validation/escaping | `generic-zip/adapt.py:285`; `_site_guard` validates other model fields but not this one | Validate fallback model and serialize it as a Python string literal safely |
| Fallback plan is misleading | `generic-zip/mb-dispatch/scripts/spawn.py:1172`; dry-run returns before fallback metadata is applied | Report actual fallback and preserve or explicitly define model override semantics |
| New HUD position persistence writes during each drag event | `generic-zip/mb-dispatch/scripts/hud.py:1978` | Keep feature, debounce/release-write and clamp restored position |
| Quota alias lookup fixes a real mapping gap | `native/scripts/quota_state.py:154,164` and matching generic source | Keep intent; add tests for canonical/original-key option conflicts |

`installed-router/anyinit.py` plumbing for Flash pools, fallback and first-run
floating HUD preferences is potentially useful, but depends on the adapt/spawn
fixes above. Intake must not silently classify all current live changes as good.

Workflow review recommends separate observed-import, Git-candidate and tested-
release states; per-target last-import/last-deploy manifests; three-way merge;
and a pre-deployment live-hash check. It specifically rejects claiming that the
existing capture tools already implement a complete synchronization/deployment
engine. [LIVE-ITERATION.md](../LIVE-ITERATION.md) records that as future work.

The baseline-alignment acceptance is narrower: stable native/global source
capture, original baseline preserved, exact differences recorded in Git, shared
Codex/product-repository boundaries recorded, and no live mutation. Source
association is backed by current projected settings and vendor discovery rules;
particular-session invocation and macOS evidence remain outside this observation.

Final intake representation review: `/root/alignment_workflow_review` accepted
this bounded package with no remaining material blocker. It verified all 54
hash-bound references (45 reused, 9 stored), the last-import manifest binding,
null managed-deployment records, byte-preserving attributes, unchanged historical
sources, and a fresh all-true live recheck. This acceptance is for intake only;
the source regressions above still require candidate fixes and tests.
