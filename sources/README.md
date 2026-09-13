# Source baseline evidence

This directory contains source-relative evidence and a deliberately inert legacy
source archive generated from a local-only, byte-preserving capture.

- `baseline-audit.json` records ZIP safety, manifest, source comparison, and
  sensitive constant scan results without copying matched values.
- `hash-map.tsv` maps source-relative file names to SHA-256 and size.
- `installed-delta.tsv` lists differences that still require an explicit
  `port`, `supersede`, `packaging-only`, or `reject` decision.
- `three-way-map.tsv` aligns native, ZIP-canonical generic, and installed-package
  hashes by source-relative logical path. Router-only files use the `router/`
  namespace. The unpacked tree is never substituted for the generic truth.
- `legacy/` contains every exact ZIP member, the installed router source, and
  the frozen native source-only working tree. It also contains the two frozen
  installed-payload overrides that differ from ZIP canonical. Every `SKILL.md`
  is stored as `SKILL.template.md`; file bytes are unchanged, so normal skill
  discovery cannot activate the archive.
- `legacy/legacy-manifest.json` records original and archived paths, both hashes,
  the rename-only transformation, the explicit restoration rule, and native
  HEAD plus dirty-tree identity.
- `live-drift-observation.json` is a timestamped, read-only comparison with the
  live inputs. It contains source-relative mismatch paths only. It is evidence
  for that observation time and does not claim the live inputs remain unchanged.

The canonical generic baseline remains the exact local-only legacy ZIP. Its source commit is
unknown because the package is not a Git checkout. The baseline is evidence for
future maintenance and is not approved as a safe or stable release.
The historical snapshot must not be described as the current live source state.

The frozen installed tree is rebuilt in memory and verified file-for-file by
copying all ZIP members beneath `pkg/`, deleting the four absent distribution
documents listed in the manifest, applying the two payload overrides, and then
adding the two router files. This reconstructs 30 frozen installed files; it
does not claim equality with the later live installation.

Recreate the evidence with `tools/capture_baseline.py`, then pass the reported
snapshot directory to `tools/source_audit.py`. The audit exports legacy source
only after high-confidence and manually reviewed secret scans pass. One exact
synthetic URI fixture is allowlisted by archived path, line, rule, and line hash;
the same text at another path is rejected. Machine-specific paths, private
network addresses, usernames, and provider identifiers are separately reported
for maintenance review; they are not credentials by themselves. Neither tool
installs, activates, or executes the captured skill.
