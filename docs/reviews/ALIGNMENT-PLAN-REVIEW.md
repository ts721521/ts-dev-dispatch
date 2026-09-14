# Read-only alignment planner verification

Scope: issue 001 auxiliary tooling, not skill-source implementation or release.
Implementation: `/root/baseline_delta_review`; independent review:
`/root/identity_review`; integration and validation: parent maintenance task.

| File | SHA-256 |
| --- | --- |
| `tools/alignment_plan.py` | `be2a37ab6927d340861bf2898e1246d5b81ffeaca55fc1a3e129cfe277e12e23` |
| `tests/test_alignment_plan.py` | `9367084e2a7075b2ba56022101b3fcc3e7e4094ad1b9b8dd41cd722c429cc47f` |

Final targeted verification: 12 alignment tests passed, Ruff passed, and both
files passed `py_compile`. The unchanged source-identity suite also ran this
turn: 19 passed and two skipped because Windows symlink creation was unavailable;
the Windows junction regression passed. No actual macOS execution or unavailable
LSP/typechecker result is claimed.

Review fixes cover component-level and cross-tree path collisions, conditional
file/directory conflicts involving unresolved content, invalid CLI parameters
without value echo, deep JSON, and surrogate paths. Unknown host attribution is
explicitly `pending`. All reports disable deployment. The tool reads manifests
only and cannot validate whether their claimed content hashes are truthful.

Final-tool runs on preserved captures used the prior capture as both base and
ours, with the 14:46:25 UTC capture as theirs. The results contained one native,
three installed, and two unpacked `theirs-only` entries, zero conflicts, host
`pending`, and deployment disabled. Full results are in
[alignment-plans.json](../../sources/observed/zcode/windows/20260913T144625Z-bc4e5973/alignment-plans.json).
The reviewer rechecked the regenerated artifact and approved this bounded tool;
its SHA-256 is `ac49c625a52b8375f5f3d244f298ded34d28cf18866cab7633fb8893b60fd9fc`.
Conditional conflicts are conservative: resolve the content decision, then
rerun comparison before claiming a structurally compatible result.

The successor import's 54 referenced Git index blobs were verified byte-for-byte,
and its manifest reconstructs all 30 installed files exactly. This validates
observation storage, not behavioral acceptance or the remaining
[source-attribution gate](ISSUE-001-EXECUTION-GATE.md).
