# ZCode resolver observation — 2026-09-14

This observation uses the installed ZCode 3.11.2.6792 resolver from
`resources/glm/zcode.cjs` with SHA-256
`e9f1868c0fdb863537ed910ee3828b9be96b8c2fd805473f63b439e1113266b8`.
The complete sanitized record is
[ZCODE-RESOLVER-OBSERVATION-20260914.json](ZCODE-RESOLVER-OBSERVATION-20260914.json).
Raw command output, source guards, the empty native patch, and generated plugin
cache remain under `.local-only/`.

## Isolation and live guard

The command ran with `HOME`, `USERPROFILE`, `APPDATA`, `LOCALAPPDATA`, `TEMP`,
`ZCODE_STORAGE_DIR`, `ZCODE_DATA_BASE_DIR`, and `ZCODE_LOG_DIR` redirected below
`.local-only`. The sandbox user config was absent. The real ZCode config content,
logs, session database, credentials, and live process state were not read.

ZCode seeded 347 plugin cache/marketplace files inside the sandbox. Before and
after guards matched for the real config metadata, both source trees, and the
ModelBridge Git `HEAD` and index metadata. No live source or Git metadata changed.

## Resolver results

In an unrelated workspace, `zcode skills list --json` discovered
`mb-dispatch-any` as a user `agents` skill and did not discover `mb-dispatch`.
`zcode skills inspect mb-dispatch --json` exited 1 with `Skill not found`.
The sandbox descriptor was a junction to the real global descriptor; resolved
path, device/inode identity, byte count, and SHA-256 matched the real file at
`C:\Users\admin\.agents\skills\mb-dispatch-any\SKILL.md`.

In the ModelBridge workspace, the same resolver selected:

- native `mb-dispatch` from
  `C:\Github\s3d-e3d-modelbridge\.agents\skills\mb-dispatch\SKILL.md` with
  `scope=project`, `source=agents`, and root
  `C:\Github\s3d-e3d-modelbridge\.agents\skills`;
- generic `mb-dispatch-any` from the isolated user root with `scope=user` and
  `source=agents`.

The generic payload descriptor at `pkg/mb-dispatch/SKILL.md` was not discovered
as a global `mb-dispatch` skill. This directly supports the required separation:
the router is global, while the native skill is project-local.

The native skill tree is clean within its exact path at ModelBridge commit
`3d8650467f94f3d3348a0d26b9bae608bbf76707`. The scoped binary patch is empty.
The current source-tree hashes are:

- generic: `05f74be6b0670e8e6c4bbb19b0870605469fd032a52f4354c6758db2b21c8642`
  across 30 source files;
- native: `42bb81fac6df7c15abe60e279dfe54ced613dff2c3d5bbc89a8c981447430160`
  across 20 source files.

## Boundary of the claim

This proves the installed ZCode resolver, the selected descriptors, their
user/project scopes, file identity, and the absence of global discovery for the
nested payload. The real user and project config files were deliberately not
read, so custom roots, disabled-path overrides, and the catalog of an already
running GUI session remain outside this observation. macOS real-machine behavior,
release promotion, deployment, and live activation also remain separate gates.

The eight frozen installed differences now have explicit accepted dispositions
in [installed-delta-dispositions.tsv](../../sources/installed-delta-dispositions.tsv).
The original observation tables remain unchanged as capture-time evidence.
