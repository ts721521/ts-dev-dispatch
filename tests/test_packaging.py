import hashlib
import importlib.util
import io
import json
import os
import stat
import sys
import tempfile
import unicodedata
import unittest
import warnings
import zipfile
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "packaging", Path(__file__).resolve().parents[1] / "src/mb_dispatch_core/packaging.py"
)
packaging = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = packaging
SPEC.loader.exec_module(packaging)


COMMIT = "1" * 40


class PackagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / "source"
        (self.source / "scripts").mkdir(parents=True)
        (self.source / "00-first.txt").write_text("first\n", encoding="utf-8")
        (self.source / "SKILL.md").write_text("skill\n", encoding="utf-8")
        (self.source / "scripts" / "run.py").write_text("print('ok')\n", encoding="utf-8")

    def manifest(self, variant="generic"):
        return packaging.build_manifest(
            self.source, variant=variant, source_commit=COMMIT, version="1.2.3"
        )

    def package(self, variant="generic"):
        manifest = self.manifest(variant)
        archive = packaging.build_reproducible_zip(self.source, manifest)
        return manifest, archive, hashlib.sha256(archive).hexdigest()

    def rewrite_zip(self, archive, transform):
        source = zipfile.ZipFile(io.BytesIO(archive), "r")
        output = io.BytesIO()
        with source, zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as target:
            entries = [(info, source.read(info)) for info in source.infolist()]
            for info, data in transform(entries):
                target.writestr(info, data)
        return output.getvalue()

    def mutate_last_local_header(self, archive, *, field, value):
        with zipfile.ZipFile(io.BytesIO(archive), "r") as package:
            offset = max(info.header_offset for info in package.infolist())
        mutated = bytearray(archive)
        if field == "flags":
            mutated[offset + 6:offset + 8] = value.to_bytes(2, "little")
        elif field == "time":
            mutated[offset + 10:offset + 12] = value.to_bytes(2, "little")
        elif field == "extra":
            name_size = int.from_bytes(mutated[offset + 26:offset + 28], "little")
            extra_size = int.from_bytes(mutated[offset + 28:offset + 30], "little")
            self.assertEqual(extra_size, 0)
            insert_at = offset + 30 + name_size
            mutated[offset + 28:offset + 30] = len(value).to_bytes(2, "little")
            mutated[insert_at:insert_at] = value
            eocd = bytes(mutated).rfind(b"PK\x05\x06")
            central_offset = int.from_bytes(mutated[eocd + 16:eocd + 20], "little")
            mutated[eocd + 16:eocd + 20] = (
                central_offset + len(value)
            ).to_bytes(4, "little")
        else:
            self.fail("unknown local-header mutation")
        return bytes(mutated)

    def test_manifest_and_zip_are_reproducible_and_host_qualified(self):
        first_manifest, first, _ = self.package()
        second_manifest, second, _ = self.package()
        self.assertEqual(first_manifest, second_manifest)
        self.assertEqual(first, second)
        self.assertEqual(first_manifest["platform"], "zcode")
        self.assertEqual(first_manifest["variant"], "generic")
        self.assertEqual(
            first_manifest["tree_sha256"], packaging._tree_sha256(first_manifest["files"])
        )
        with zipfile.ZipFile(io.BytesIO(first)) as archive:
            self.assertEqual(archive.namelist(), sorted(archive.namelist()))
            for info in archive.infolist():
                self.assertEqual(info.date_time, packaging.ZIP_TIMESTAMP)
                self.assertEqual(info.create_system, 3)
                self.assertEqual(stat.S_IFMT(info.external_attr >> 16), stat.S_IFREG)

    def test_external_digest_is_required_and_embedded_manifest_is_not_authentication(self):
        _, archive, digest = self.package()
        packaging.audit_zip(archive, digest)
        for trusted in ("0" * 64, digest.upper(), "bad"):
            with self.subTest(trusted=trusted), self.assertRaises(packaging.PackagingError):
                packaging.audit_zip(archive, trusted)

    def test_verified_extract_is_bidirectional_and_destination_must_not_exist(self):
        manifest, archive, digest = self.package()
        staging = self.root / "staging"
        staging.mkdir()
        result, destination = packaging.extract_verified_zip(
            archive, digest, staging, _name_factory=lambda: "out"
        )
        self.assertEqual(result, manifest)
        self.assertEqual((destination / "SKILL.md").read_text(encoding="utf-8"), "skill\n")
        self.assertTrue((destination / packaging.MANIFEST_NAME).is_file())
        with self.assertRaises(packaging.PackagingError):
            packaging.extract_verified_zip(
                archive, digest, staging, _name_factory=lambda: "out"
            )

    def test_source_directory_swap_fails_closed(self):
        displaced = self.root / "source-displaced"
        replacement = self.root / "source-replacement"
        swapped = False

        def swap(stage, path):
            nonlocal swapped
            del path
            if stage == "after-source-file-read" and not swapped:
                swapped = True
                self.source.rename(displaced)
                replacement.mkdir()
                replacement.rename(self.source)

        with self.assertRaises(packaging.PackagingError):
            packaging.build_manifest(
                self.source, variant="generic", source_commit=COMMIT,
                version="1.2.3", _hook=swap,
            )

    def test_source_file_swap_after_read_fails_closed(self):
        changed = False

        def swap(stage, path):
            nonlocal changed
            if stage == "after-source-file-read" and not changed:
                changed = True
                path.write_bytes(b"other\n")

        with self.assertRaises(packaging.PackagingError):
            packaging.build_manifest(
                self.source, variant="generic", source_commit=COMMIT,
                version="1.2.3", _hook=swap,
            )

    def test_source_drift_against_manifest_is_rejected(self):
        manifest = self.manifest()
        (self.source / "SKILL.md").write_text("changed\n", encoding="utf-8")
        with self.assertRaises(packaging.PackagingError):
            packaging.build_reproducible_zip(self.source, manifest)

    def test_source_cannot_shadow_embedded_manifest(self):
        (self.source / "manifest.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(packaging.PackagingError):
            self.manifest()

    def test_missing_unexpected_hash_size_and_mode_are_rejected(self):
        _, archive, _ = self.package()

        def missing(entries):
            return [entry for entry in entries if entry[0].filename != "SKILL.md"]

        def extra(entries):
            info = packaging._zip_info("extra.txt", 0o644)
            return [*entries, (info, b"extra")]

        def changed(entries):
            return [(info, b"wrong" if info.filename == "SKILL.md" else data)
                    for info, data in entries]

        def bad_mode(entries):
            embedded = json.loads(next(
                data for info, data in entries
                if info.filename == packaging.MANIFEST_NAME
            ))
            expected_mode = embedded["files"]["SKILL.md"]["mode"]
            result = []
            for info, data in entries:
                if info.filename == "SKILL.md":
                    original_mode = stat.S_IMODE(info.external_attr >> 16)
                    self.assertEqual(original_mode, expected_mode)
                    mutated_mode = 0o644 if original_mode == 0o755 else 0o755
                    self.assertNotEqual(mutated_mode, expected_mode)
                    info.external_attr = (stat.S_IFREG | mutated_mode) << 16
                result.append((info, data))
            return result

        for transform in (missing, extra, changed, bad_mode):
            mutated = self.rewrite_zip(archive, transform)
            with self.subTest(transform=transform.__name__), self.assertRaises(
                packaging.PackagingError
            ):
                packaging.audit_zip(mutated, hashlib.sha256(mutated).hexdigest())

    def malicious_zip(self, entries):
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, data, mode in entries:
                archive.writestr(packaging._zip_info(name, mode), data)
        return output.getvalue()

    def test_malicious_paths_duplicates_links_and_nonregular_entries_are_rejected(self):
        bad_paths = [
            "/abs", "../escape", "a/../escape", "a\\b", "C:/ads", "x:stream",
            "CON", "com¹.txt", "trail.", "bad?name",
        ]
        for name in bad_paths:
            archive = self.malicious_zip([(name, b"x", 0o644)])
            with self.subTest(name=name), self.assertRaises(packaging.PackagingError):
                packaging.audit_zip(archive, hashlib.sha256(archive).hexdigest())

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            duplicate = self.malicious_zip([
                ("same", b"a", 0o644), ("same", b"b", 0o644)
            ])
        with self.assertRaises(packaging.PackagingError):
            packaging.audit_zip(duplicate, hashlib.sha256(duplicate).hexdigest())

        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            link = packaging._zip_info("link", 0o644)
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(link, b"target")
        link_zip = output.getvalue()
        with self.assertRaises(packaging.PackagingError):
            packaging.audit_zip(link_zip, hashlib.sha256(link_zip).hexdigest())

        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            directory = packaging._zip_info("not-regular", 0o755)
            directory.external_attr = (stat.S_IFDIR | 0o755) << 16
            archive.writestr(directory, b"")
        nonregular = output.getvalue()
        with self.assertRaises(packaging.PackagingError):
            packaging.audit_zip(nonregular, hashlib.sha256(nonregular).hexdigest())

    def test_case_parent_and_archive_bomb_limits_are_rejected(self):
        cases = [
            [("A/x", b"x", 0o644), ("a/y", b"y", 0o644)],
            [("a", b"x", 0o644), ("a/b", b"y", 0o644)],
        ]
        for entries in cases:
            archive = self.malicious_zip(entries)
            with self.assertRaises(packaging.PackagingError):
                packaging.audit_zip(archive, hashlib.sha256(archive).hexdigest())

        _, archive, digest = self.package()
        for limits in (
            packaging.ArchiveLimits(max_archive_size=len(archive) - 1),
            packaging.ArchiveLimits(max_entries=1),
            packaging.ArchiveLimits(max_file_size=2),
            packaging.ArchiveLimits(max_total_size=3),
            packaging.ArchiveLimits(max_compression_ratio=1),
            packaging.ArchiveLimits(max_compression_ratio=float("inf")),
        ):
            with self.subTest(limits=limits), self.assertRaises(packaging.PackagingError):
                packaging.audit_zip(archive, digest, limits)

        for framed in (b"prefix" + archive, archive + b"suffix"):
            with self.assertRaises(packaging.PackagingError):
                packaging.audit_zip(framed, hashlib.sha256(framed).hexdigest())
        reversed_archive = self.rewrite_zip(archive, lambda entries: reversed(entries))
        with self.assertRaises(packaging.PackagingError):
            packaging.audit_zip(
                reversed_archive, hashlib.sha256(reversed_archive).hexdigest()
            )

    def test_local_header_metadata_must_match_canonical_archive(self):
        _, archive, _ = self.package()
        mutations = (
            self.mutate_last_local_header(archive, field="flags", value=0x0008),
            self.mutate_last_local_header(archive, field="time", value=1),
            self.mutate_last_local_header(
                archive, field="extra", value=b"\x01\x00\x00\x00"
            ),
        )
        for mutated in mutations:
            with self.subTest(archive=mutated[:16]):
                with zipfile.ZipFile(io.BytesIO(mutated), "r") as readable:
                    for name in readable.namelist():
                        readable.read(name)
                with self.assertRaises(packaging.PackagingError):
                    packaging.audit_zip(mutated, hashlib.sha256(mutated).hexdigest())

    def test_non_nfc_archive_path_is_rejected(self):
        decomposed = unicodedata.normalize("NFD", "é") + ".txt"
        self.assertNotEqual(decomposed, unicodedata.normalize("NFC", decomposed))
        archive = self.malicious_zip([(decomposed, b"x", 0o644)])
        with self.assertRaises(packaging.PackagingError):
            packaging.audit_zip(archive, hashlib.sha256(archive).hexdigest())

    def test_failed_extraction_cleans_only_new_destination(self):
        _, archive, digest = self.package()
        staging = self.root / "staging"
        staging.mkdir()
        destination = staging / "new-output"
        def fail_after_write(stage, path):
            del path
            if stage == "after-file-write":
                raise OSError("synthetic failure")

        with self.assertRaises(packaging.PackagingError):
            packaging.extract_verified_zip(
                archive, digest, staging, _name_factory=lambda: "new-output",
                _hook=fail_after_write,
            )
        self.assertEqual(destination.exists(), os.name == "nt")
        self.assertTrue(self.source.exists())

    @unittest.skipUnless(os.name == "nt", "Windows directory identity regression")
    def test_windows_swap_after_file_open_leaves_replacement_without_archive_files(self):
        _, archive, digest = self.package()
        staging = self.root / "staging"
        staging.mkdir()
        destination = staging / "candidate"
        displaced = staging / "candidate-displaced"
        original_open = packaging._windows_open_exclusive
        swapped = False

        def swap_then_open(path):
            nonlocal swapped
            if not swapped:
                swapped = True
                destination.rename(displaced)
                destination.mkdir()
                (destination / "replacement-marker").write_text(
                    "keep", encoding="utf-8"
                )
            return original_open(path)

        from unittest.mock import patch
        with (
            patch.object(
                packaging, "_windows_open_exclusive", side_effect=swap_then_open
            ),
            self.assertRaises(packaging.PackagingError),
        ):
            packaging.extract_verified_zip(
                archive, digest, staging, _name_factory=lambda: "candidate"
            )
        self.assertEqual(
            sorted(path.name for path in destination.iterdir()), ["replacement-marker"]
        )
        self.assertEqual(
            (destination / "replacement-marker").read_text(encoding="utf-8"), "keep"
        )

    @unittest.skipUnless(os.name == "nt", "Windows cleanup race regression")
    def test_windows_cleanup_hook_swap_never_deletes_replacement(self):
        _, archive, digest = self.package()
        staging = self.root / "staging"
        staging.mkdir()
        destination = staging / "candidate"
        displaced = staging / "candidate-displaced"

        def fail_then_swap(stage, path):
            del path
            if stage == "after-file-write":
                raise OSError("synthetic failure")
            if stage == "before-cleanup":
                destination.rename(displaced)
                destination.mkdir()
                (destination / "replacement-marker").write_text(
                    "keep", encoding="utf-8"
                )

        with self.assertRaises(packaging.PackagingError):
            packaging.extract_verified_zip(
                archive, digest, staging, _name_factory=lambda: "candidate",
                _hook=fail_then_swap,
            )
        self.assertEqual(
            (destination / "replacement-marker").read_text(encoding="utf-8"), "keep"
        )
        self.assertTrue(displaced.exists())

    def test_destination_swap_fails_closed_without_deleting_replacement(self):
        _, archive, digest = self.package()
        staging = self.root / "staging"
        staging.mkdir()
        destination = staging / "candidate"
        displaced = staging / "candidate-displaced"
        swapped = False

        def swap(stage, path):
            nonlocal swapped
            if stage == "before-file-open" and not swapped:
                swapped = True
                destination.rename(displaced)
                destination.mkdir()
                (destination / "replacement-marker").write_text("keep", encoding="utf-8")

        with self.assertRaises(packaging.PackagingError):
            packaging.extract_verified_zip(
                archive, digest, staging, _name_factory=lambda: "candidate", _hook=swap
            )
        self.assertEqual(
            (destination / "replacement-marker").read_text(encoding="utf-8"), "keep"
        )
        self.assertTrue(displaced.exists())

    def test_destination_swap_immediately_after_creation_keeps_replacement(self):
        _, archive, digest = self.package()
        staging = self.root / "staging"
        staging.mkdir()
        destination = staging / "candidate"
        displaced = staging / "candidate-displaced"

        def swap(stage, path):
            del path
            if stage == "after-destination-created":
                destination.rename(displaced)
                destination.mkdir()
                (destination / "replacement-marker").write_text("keep", encoding="utf-8")

        with self.assertRaises(packaging.PackagingError):
            packaging.extract_verified_zip(
                archive, digest, staging, _name_factory=lambda: "candidate", _hook=swap
            )
        self.assertEqual(
            (destination / "replacement-marker").read_text(encoding="utf-8"), "keep"
        )

    def test_discovery_layout_generic_and_native(self):
        generic = self.manifest("generic")
        scan = self.root / "zcode" / "skills"
        router = scan / "mb-dispatch-any" / "SKILL.md"
        payload = self.root / "zcode" / "payload" / "generic"
        report = packaging.validate_discovery_layout(
            generic, scan_root=scan, scan_roots=[scan], discovered_skills=[router],
            payload_root=payload, router_skill=router,
        )
        self.assertEqual(report["discoverable_skill_count"], 1)
        self.assertFalse(report["deployment_allowed"])

        for discovered, bad_payload in (([router, scan / "other" / "SKILL.md"], payload),
                                        ([router], scan / "raw-payload")):
            with self.assertRaises(packaging.PackagingError):
                packaging.validate_discovery_layout(
                    generic, scan_root=scan, scan_roots=[scan], discovered_skills=discovered,
                    payload_root=bad_payload, router_skill=router,
                )

        native = self.manifest("native")
        project = self.root / "project"
        native_scan = project / ".agents" / "skills"
        native_skill = native_scan / "mb-dispatch" / "SKILL.md"
        native_payload = self.root / "zcode" / "payload" / "native"
        packaging.validate_discovery_layout(
            native, scan_root=native_scan, scan_roots=[native_scan],
            discovered_skills=[native_skill], payload_root=native_payload,
            project_root=project,
        )
        with self.assertRaises(packaging.PackagingError):
            packaging.validate_discovery_layout(
                native, scan_root=native_scan, scan_roots=[native_scan],
                discovered_skills=[project / "elsewhere" / "SKILL.md"],
                payload_root=native_payload, project_root=project,
            )

    def test_codex_is_qualified_and_unknown_or_unqualified_manifests_are_rejected(self):
        manifest = self.manifest()
        codex = dict(manifest)
        codex["platform"] = "codex"
        self.assertEqual(packaging._validate_manifest(codex)["platform"], "codex")
        for platform in ("unknown", None, ""):
            changed = dict(manifest)
            if platform is None:
                changed.pop("platform")
            else:
                changed["platform"] = platform
            with self.assertRaises(packaging.PackagingError):
                packaging._validate_manifest(changed)


if __name__ == "__main__":
    unittest.main()
