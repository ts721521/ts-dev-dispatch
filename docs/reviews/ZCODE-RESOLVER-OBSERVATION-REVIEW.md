# Review: ZCode resolver observation and installed deltas

Review target: `docs/evidence/ZCODE-RESOLVER-OBSERVATION-20260914.json` and
`sources/installed-delta-dispositions.tsv`.

Independent verifier: native subagent `/root/locate_zcode_host_evidence`.
The verifier recalculated the bundle and descriptor hashes, compared both raw
before/after guards, checked resolver stdout/stderr and exit codes, verified the
junction with resolved path plus device/inode identity, and matched all eight
dispositions to the historical alignment plan. Result: `PASS`.

## Findings

1. **PASS — real resolver identity.** The observation binds ZCode 3.11.2.6792,
   the exact `zcode.cjs` SHA-256, successful `skills list` and `skills inspect`
   exits, and empty stderr for successful commands.
2. **PASS — platform attribution.** The ZCode resolver itself selected the real
   ModelBridge native descriptor as `project/agents`. It selected the real global
   generic descriptor through a sandbox junction whose resolved path and file ID
   equal the live source file.
3. **PASS — discovery separation.** Outside ModelBridge, only
   `mb-dispatch-any` was discovered. The nested payload descriptor was not loaded
   as global `mb-dispatch`. Inside ModelBridge, the native descriptor was selected
   from the repository-local `.agents/skills` root.
4. **PASS — no live mutation.** HOME, AppData, storage, logs, and temporary paths
   were redirected. All generated cache files stayed inside `.local-only`.
   Before/after source, real config metadata, and ModelBridge Git metadata guards
   are equal.
5. **PASS — installed delta coverage.** All eight frozen differences have one
   explicit disposition: two `supersede`, four `packaging-only`, and two `port`.
   The capture-time TSV files remain byte-preserved.

## Limits

The run does not read real ZCode config, logs, session databases, or credentials.
It therefore does not claim the absence of custom roots, disabled-path overrides,
or GUI-session drift. It does not supply macOS, promotion, deployment, or live
activation acceptance.

## Conclusion

The evidence is sufficient to replace filename/path inference with a real ZCode
resolver observation and to accept the eight installed-delta dispositions. It is
suitable for the #001/#002 acceptance audit when combined with the existing
candidate, package-safety, reproducibility, and review evidence. It does not
authorize release or live changes.
