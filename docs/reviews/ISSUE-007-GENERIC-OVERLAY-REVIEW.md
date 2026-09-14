# Issue 007 generic overlay review

- **Status:** APPROVE for pre-integration offline candidate source
- **Platform:** ZCode
- **Variant:** generic/router
- **Deployment allowed:** `false`

## Reviewed artifacts

- Overlay manifest SHA-256: `fffd7a95166401982b7b2d1a41a67b2d7209b2d0ce823301254566b3c4bd986d`
- 23-file business tree SHA-256: `d10ac91b24ba0087e563927346b3766424211cd4f73f392c0225033529cc9438`
- Generic test SHA-256: `33f5a367b18e60f7d48a5b4f46f9fad3b50f59cf290b16a68810a6fcb194562a`

The business-tree digest sorts entries by relative POSIX path, concatenates
UTF-8 path, `0x00`, lowercase ASCII SHA-256, `0x00`, decimal ASCII size, and
`0x0A` for each entry, then hashes the complete byte sequence with SHA-256.

## Verification evidence

- Generic overlay tests: 9 of 9 passed.
- Ruff checks passed.
- Ruff format checks passed.
- Python compilation passed for 17 files.
- The module provenance regression preloaded the repository core, cleared the
  module cache, then proved that imports resolved to the temporary candidate's
  vendored core.
- Entry imports passed from an external working directory with an empty
  `PYTHONPATH`.
- Secret, machine-path, Codex-target, and process-primitive scans passed.

## Approval boundary

This approval covers the reviewed pre-integration offline candidate source only.
Candidate registration and integration remain pending. Real ZCode and macOS
verification remain pending.

This review does not authorize a release, installation, activation, or
deployment.
