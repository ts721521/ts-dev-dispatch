# Issue 002 ZCode packaging design

This design applies only to isolated ZCode candidates. It does not install, activate,
promote, or inspect a live skill.

## Package identity

Every manifest uses schema 1 and records `platform=zcode`, `variant=native|generic`,
an authoritative lowercase Git commit, candidate tree SHA-256, version, and a complete
path-to-file map. Each file entry records SHA-256, byte size, and normalized mode
(`0644` or `0755`). The tree hash is the SHA-256 of canonical JSON for that complete
file map.

`MANIFEST.json` is embedded as content evidence. It is never an authenticity root.
Consumers must receive and verify an archive SHA-256 through a separate trusted
channel before opening the ZIP.

## Reproducible construction

Construction reads one explicit source directory, rejects links and reparse points,
and compares the source inventory to the supplied manifest. Source directory identity
is recorded and rechecked around every file read; an identity change fails the build.
ZIP entries are sorted,
use the fixed DOS epoch timestamp, normalized POSIX permissions, Unix file type bits,
and deterministic DEFLATE settings. No runtime files, host discovery, or skill code is
executed.

## Safe extraction

The archive gate rejects unsafe or non-NFC paths, duplicates, case and parent/child
collisions, links, non-regular entries, encrypted entries, manifest asymmetry,
incorrect hashes, sizes or modes, prepended/trailing data, non-reproducible ZIP
metadata, and configured archive-size and compression bomb limits.
After member validation, the complete archive is rebuilt with the canonical writer
and compared byte-for-byte. This also binds local-file-header flags, timestamps,
extra fields, framing, and compressed representation.

Extraction never calls `extractall` and does not accept an arbitrary destination.
The caller supplies an existing owner-controlled staging root; the core generates a
single-component random child name. POSIX creation uses held directory descriptors,
`dir_fd`, exclusive create, and `O_NOFOLLOW`. Windows records volume/file-index
identity from `CreateFileW` directory handles opened with
`FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS`, and rechecks every known
directory before and after parent creation, file open/write, and final verification.
It performs another full directory-identity check after each file handle is
opened and before any archive byte is written. Windows does not automatically remove
a failed child: it leaves the random staging remnant for a later owner-controlled,
identity-aware cleanup pass, avoiding a path-based check/delete race. POSIX cleanup
uses held parent descriptors and is limited to entries created by the transaction.

Extraction verifies the resulting file set in both directions. On POSIX, normalized
mode bits are applied directly. Windows cannot express POSIX executable bits with the
same fidelity; archive mode metadata remains authoritative there and later
cross-platform UAT must verify macOS behavior.

## Discovery layout

The generic ZCode package permits exactly one declared router `SKILL.md` directly
under an explicit scan root. Its raw payload must be outside every scan root in both
containment directions. The native variant uses the same direct
`<scan-root>/<skill>/SKILL.md` shape, and its scan root must be project-local. A
missing, unqualified, or Codex platform identity is rejected.

These checks validate declared offline layout only. They do not prove actual ZCode
discovery, authorize deployment, or satisfy real-environment acceptance.
