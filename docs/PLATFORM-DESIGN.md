# ZCode Windows and macOS implementation direction

The user accepted this direction in task `01a09aea-64b5-7fc2-96bd-6951784a5a95`
on 2026-09-13. It supplements the implementation plan; it does not waive issue
001, transfer tracker ownership, authorize live activation, or extend this
ZCode implementation direction to the separate Codex C001–C003 planning chain.

Use Python 3 for portable core logic. Keep PowerShell and shell scripts as small
platform entry points. Do not add dependencies or rewrite in a second language
without a demonstrated requirement. Define and test supported Python versions
when actual Windows and macOS ZCode runtimes have been inventoried; the current
Windows observation uses Python 3.12.13 and is not a macOS compatibility claim.

## Independent dimensions

| Dimension | Values | Meaning |
| --- | --- | --- |
| Host | `zcode`, `codex` | Existing work targets `zcode`; `codex` is inventory only |
| Operating system | `windows`, `macos` | Each requires its own evidence and system integration |
| Distribution | `native`, `generic` | Project-local skill versus global router and inert payload |

Do not infer host from OS, directory naming, language, or the agent doing the work.
An artifact identity must bind host, distribution, source commit/tree and supported
OS capabilities. The same portable Python module may support both OSes; that does
not imply that installation or task registration is portable.

## Boundaries for later implementation

| Boundary | Portable responsibility | Platform responsibility |
| --- | --- | --- |
| Identity | Canonical remote/site identity, redaction, validation | Home and app-root discovery |
| State | SQLite schema, transactions, retries, backup/import rules | Filesystem and process capability evidence |
| Processes | Dispatch policy and exit/timeout handling | Windows creation flags; macOS process handling |
| Files | Manifests, hashes, pointer revisions and operation journal | Locks, replacement semantics, case/link/permission handling |
| Scheduling | Task intent and explicit activation plan | Windows Task Scheduler; macOS launchd |
| Providers | Requested/resolved/actual metadata and failover policy | Verified ZCode runtime integration |

Keep platform calls behind narrow interfaces selected explicitly by operating
system. Unknown required capabilities fail closed. No business module should
embed a developer home, drive letter, ZCode executable location, credential,
PowerShell command, or launchd domain. Ordinary skill activation stays read-only.

## Evidence and validation

Issue 001 inventories each OS independently. A default discovery rule is evidence
of intended discovery, not evidence that a particular active session loaded a
file. Keep configured roots, enabled state, invocation selection and sharing
pending until admissible non-secret evidence proves them.

Run portable tests on both Windows and macOS, plus real OS tests for locking,
pointer replacement, links, process lifetime and scheduling adapters. Synthetic
roots must remain separate from installed skills. A mocked macOS branch on
Windows is useful unit coverage but cannot satisfy a macOS execution gate.

The source collector compares integer mtime, file identity and hashes. It avoids
comparing ctime and executable bits across stat/fstat APIs, whose behavior differs
on the local Windows Python build. Python documents platform-dependent timestamp
semantics and the Windows ctime transition in its
[stat result reference](https://docs.python.org/3.12/library/os.html#os.stat_result).
No claim of atomic multi-file snapshot or power-loss durability follows from
two-pass hashing.

Issue 009 remains a proposal with separate user-reviewed live execution. Neither
OS receives installation, scheduled work or activation as a side effect of tests.
