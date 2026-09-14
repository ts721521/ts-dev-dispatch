# Issue 008 offline UAT design

## Boundary

The Issue 008 runner validates the committed Issue 007 ZCode candidates entirely inside this repository. It does not inspect a live ZCode or Codex installation, use the network, start or stop a process outside its own fixed Python workers, deploy a candidate, or mutate a remote work item. Its input has no command field. Worker argv, gate order, candidate locations, environment, temporary working directory, closed stdin, and timeout are fixed by the runner. Workers use isolated Python with `-B`, and the runner sets `sys.dont_write_bytecode`, so neither subprocess nor direct internal probes write bytecode into candidate trees.

Passing offline UAT is development evidence only. Every successful result sets `release_acceptance=blocked` and `deployment_allowed=false`. Real ZCode isolation and discovery, a local fake-provider canary, macOS validation, and independent final review remain pending.

## Exact candidate binding

The closed input schema binds `candidate_source_commit` plus native and generic candidate tree, manifest, provenance, and deterministic archive SHA-256 values. The source commit identifies the Issue 007 origin and does not require the current checkout HEAD to remain at that commit. Git verifies the candidate paths and blobs still match that source commit. The manifest gate recomputes file inventories and candidate trees, validates both provenance files, and checks the eight shared-core modules in the native tree and all three generic copies against both variants' manifest and provenance declarations. A missing or mismatched prerequisite produces a blocked result with zero passed gates.

JSON input, manifests, provenance, worker results, and final results use strict I-JSON handling. Duplicate keys, NaN or Infinity, integers outside the interoperable range, unpaired Unicode surrogates, BOMs, oversized documents, and unknown fields are rejected. Result creation is exclusive and serialization uses `allow_nan=false`.

## Gates

The runner executes exactly nine gates in order and stops on the first failure:

1. `manifest` validates exact commit, manifest, provenance, tree, shared-core, module, and writer-compatibility evidence.
2. `schema_compatibility` imports the candidate state and routing modules and checks their real schema and writer constants.
3. `adapt_anchors` imports generic `adapt.py`, performs an actual routing round trip, and proves duplicate JSON is rejected. Text anchors alone cannot pass.
4. `compile` compiles every candidate Python file into an external temporary directory.
5. `unit` imports the final native modules, calls `spawn.execute_route` with verified actual provider metadata, checks the structured selected decision, calls `appserver.record_status`, and reads the completed status back from candidate state.
6. `selftest` calls the native HUD selftest, generic mode normalization, and the generic router's exact install-blocking path. It requires the router's fixed blocked exception contract and proves candidate and temporary state are unchanged.
7. `package_safety_reproducibility` creates each deterministic archive twice and compares both bytes and the input-bound hash.
8. `discovery` calls candidate packaging discovery validation, requires the exact native and generic platform paths, rejects duplicates, and proves the generic payload is undiscoverable.
9. `fault_uat` exercises seven actual candidate interfaces: Windows pointer replace failure, SQLite lock contention, transaction rollback after writer failure, corrupt import rejection, structured 429 failover, malicious archive-path rejection, and discovery collision rejection.

After the manifest gate passes, the runner copies only the two candidates and their manifest and provenance files into a random private temporary repository. It verifies the source immediately before and after copying and verifies the snapshot before use. Compile, process-backed gates, packaging, discovery, and fault UAT read only this snapshot. Each worker also verifies the snapshot immediately before and after candidate execution, so a shared-worktree swap and restore cannot affect the signed execution bytes. The snapshot is removed on success or failure before a result is returned.

The process-backed gates write a closed result bound to a fresh nonce, both candidate trees, both manifest and provenance hashes, and the current runner SHA-256. Crash, timeout, nonzero exit, missing result, forged `PASS`, zero or wrong hash, snapshot mutation, unknown field, warning, or incomplete detail set is a hard failure. No warning can waive a gate.

## Evidence contract

The result schema closes the complete result structure, fixes the nine-item gate order and each gate's detail fields, and distinguishes a prerequisite-blocked result from a complete offline pass. The checked-in evidence binds commit `82c477adf5203e8ba595107ac0d29be9ff8adadb`; changing the runner, candidates, input, or schemas requires regeneration and another independent review.
