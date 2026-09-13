# Frozen source baseline

The maintenance repository freezes four read-only inputs: the native
repository-local skill, the installed global router and payload, the exact
generic ZIP, and its unpacked directory. Original ZIP bytes and native dirty
patches remain under `.local-only/` and must never be pushed. Source-relative
hashes, redacted audit locations, and an inert legacy source archive belong in
`sources/`.

## Identity and status

- Native baseline: Git HEAD and working-tree evidence are sampled without
  optional Git locks. The capture records dirty patches and hashes any untracked
  files inside the skill subtree without staging or resetting them.
- Generic canonical baseline: exact ZIP bytes. The expected SHA-256 is
  `04149da70d587986ab0bd7ce5e204f3362d0e2c82dc66c520a6ee7316ee5257b`.
  All generic hashes and installed-package comparisons use ZIP member bytes;
  unpacked-tree differences are reported separately and never replace them.
- Generic source commit: `unknown`. The text inside `VERSION.txt` describes a
  fork base, but it is not proof of the package's source commit.
- Installed baseline: router plus raw payload. Raw payload remains data inside
  the local snapshot and is never exposed as a discoverable skill here.
- Installed and unpacked source commits: `unknown`; neither input is a Git
  checkout. Native `source_commit` identifies HEAD and does not imply a clean
  working tree.

`sources/legacy` makes the actual legacy ZIP members, installed router source,
and frozen native source-only working tree available to authorized readers of
the private repository. Every original `SKILL.md` path is renamed to
`SKILL.template.md` without changing file bytes. The manifest records the old
and new path, both hashes, native HEAD, five dirty paths, and dirty patch hashes.
Restoration requires an isolated candidate tree plus review; this archive is not
directly usable by skill discovery.

This material is a legacy, unremediated baseline. It is not a current, safe, or
stable release and must not be installed or activated from this repository.

## Capture and validation

`tools/capture_baseline.py` inventories each source before copying, excludes
runtime state, logs, credentials, caches, repository metadata, and reparse
points, then inventories the source again. A changed source leaves only an
explicit incomplete local capture and fails.

`tools/source_audit.py` validates ZIP CRC, archive paths, case collisions,
Windows reserved names, ADS-like names, symlinks, size and compression limits,
the embedded two-way SHA manifest, and the unpacked copy. It emits no matched
secret or machine-constant value. Findings contain only source-relative path,
line number, and rule identifier. A separate high-confidence credential scan
gates the legacy export. An approved synthetic URI fixture is bound to its exact
archive path, line, rule, and line-content hash; copies or altered bytes fail the
gate. Machine paths, private addresses, usernames, and provider identifiers
remain reviewable machine constants and are not credentials without additional
evidence.

The installed-to-generic delta is intentionally undecided. Every difference
must later be classified as `port`, `supersede`, `packaging-only`, or `reject`
and reviewed before candidate implementation or release work begins.

For reproducibility, the legacy manifest gives a verified reconstruction order
for the 30-file frozen installed baseline: copy the 32 ZIP members beneath
`pkg/`, remove the four distribution-only files absent from the installation,
overlay the two differing `hud.py` and `huddata.py` files, then add the two
installed router files. The audit rebuilds this tree in memory and requires all
30 relative paths, sizes, and hashes to match before export. Across the three
source tracks the inert archive contains 56 source files.

## Post-capture drift

The initial capture and its first read-only recheck matched every live input.
Later rechecks correctly rejected live equality as inputs changed. The latest
recorded point-in-time comparison is `sources/live-drift-observation.json`; its
timestamp and source-relative deltas are evidence only for that observation and
do not promise a continuously current view. The frozen snapshot remains
internally exact and is the identity exported here; it must not be described as
the current live source state. Issue 001 must classify later drift before any
candidate work.

## Trust boundary

The embedded manifest checks package self-consistency; it does not authenticate
the package's origin. A future release requires an external trusted digest,
repository commit and tree identity, tag binding, reproducible package evidence,
and a fresh sensitive-data review.
