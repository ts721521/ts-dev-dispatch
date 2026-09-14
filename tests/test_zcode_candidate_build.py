from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from tests.zcode_candidate_support import CANONICAL_ZIP_RELATIVE, canonical_zip

ROOT = Path(__file__).parents[1]
CANONICAL_ZIP = canonical_zip(ROOT)
SPEC = importlib.util.spec_from_file_location(
    "build_zcode_candidates", ROOT / "tools/build_zcode_candidates.py"
)
builder = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(builder)


def snapshot(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*")
        if path.is_file()
    }


def copy_inputs(destination: Path) -> Path:
    repo = destination / "repo"
    shutil.copytree(ROOT / "sources", repo / "sources")
    shutil.copytree(ROOT / "tools", repo / "tools")
    shutil.copytree(ROOT / "src", repo / "src")
    (repo / "platforms/zcode").mkdir(parents=True)
    shutil.copy2(
        ROOT / "platforms/zcode/candidate-inputs.json",
        repo / "platforms/zcode/candidate-inputs.json",
    )
    shutil.copytree(
        ROOT / "platforms/zcode/overlays", repo / "platforms/zcode/overlays"
    )
    return repo


class CandidateBuildTests(unittest.TestCase):
    def test_canonical_zip_resolution_uses_git_common_root_without_parent_depth(
        self,
    ) -> None:
        with TemporaryDirectory() as temporary:
            repository = Path(temporary) / "r"
            repository.mkdir()
            subprocess.run(
                ["git", "init", "-q"],
                cwd=repository,
                check=True,
                capture_output=True,
            )
            baseline = repository / CANONICAL_ZIP_RELATIVE
            baseline.parent.mkdir(parents=True)
            baseline.write_bytes(b"test-only baseline marker")
            self.assertEqual(canonical_zip(repository), baseline.resolve())
        for name in (
            "test_zcode_candidate_build.py",
            "test_zcode_candidate_discovery.py",
            "test_zcode_candidate_integration.py",
        ):
            fixed_depth_lookup = "ROOT." + "parents[2]"
            self.assertNotIn(fixed_depth_lookup, (ROOT / "tests" / name).read_text())

    def test_staged_candidate_crlf_is_allowed_but_real_trailing_space_is_rejected(
        self,
    ) -> None:
        with TemporaryDirectory() as temporary:
            repository = Path(temporary) / "repository"
            (repository / "tools").mkdir(parents=True)
            (repository / "tests").mkdir()
            shutil.copy2(ROOT / ".gitattributes", repository / ".gitattributes")
            shutil.copy2(
                ROOT / "tools/build_zcode_candidates.py",
                repository / "tools/build_zcode_candidates.py",
            )
            for name in (
                "test_zcode_candidate_build.py",
                "test_zcode_candidate_discovery.py",
            ):
                shutil.copy2(ROOT / "tests" / name, repository / "tests" / name)
            shutil.copytree(ROOT / "platforms/zcode", repository / "platforms/zcode")
            subprocess.run(
                ["git", "init", "-q"], cwd=repository, check=True, capture_output=True
            )
            subprocess.run(
                ["git", "add", "."], cwd=repository, check=True, capture_output=True
            )
            clean = subprocess.run(
                ["git", "diff", "--cached", "--check"],
                cwd=repository,
                check=False,
                capture_output=True,
            )
            self.assertEqual(clean.returncode, 0, clean.stderr)
            relative = Path(
                "platforms/zcode/mb-dispatch/candidates/0.2.0-dev.0/"
                "mechanical-baseline/native/ops/patrol-sentinel.cmd"
            )
            candidate = repository / relative
            data = candidate.read_bytes()
            self.assertIn(b"\r\n", data)
            candidate.write_bytes(data.replace(b"\r\n", b" \r\n", 1))
            subprocess.run(
                ["git", "add", "--", relative.as_posix()],
                cwd=repository,
                check=True,
                capture_output=True,
            )
            dirty = subprocess.run(
                ["git", "diff", "--cached", "--check"],
                cwd=repository,
                check=False,
                capture_output=True,
            )
            self.assertNotEqual(dirty.returncode, 0)

    def test_git_attributes_preserve_candidate_blobs(self) -> None:
        relative = (
            "platforms/zcode/mb-dispatch/candidates/0.2.0-dev.0/"
            "mechanical-baseline/native/SKILL.template.md"
        )
        attr = subprocess.run(
            ["git", "check-attr", "text", "--", relative],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        self.assertTrue(attr.rstrip().endswith("text: unset"))
        raw = subprocess.run(
            ["git", "hash-object", "--no-filters", "--", relative],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        indexed = subprocess.run(
            ["git", "hash-object", f"--path={relative}", "--", relative],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        self.assertEqual(raw, indexed)

    def test_fresh_git_checkout_rebuilds_identical_candidates(self) -> None:
        with TemporaryDirectory() as temporary:
            temp = Path(temporary)
            repository = temp / "repository"
            checkout = temp / "checkout"
            (repository / "tools").mkdir(parents=True)
            shutil.copy2(ROOT / ".gitattributes", repository / ".gitattributes")
            shutil.copy2(
                ROOT / "tools/build_zcode_candidates.py",
                repository / "tools/build_zcode_candidates.py",
            )
            shutil.copy2(
                ROOT / "tools/source_audit.py", repository / "tools/source_audit.py"
            )
            shutil.copytree(ROOT / "sources", repository / "sources")
            shutil.copytree(ROOT / "src", repository / "src")
            shutil.copytree(ROOT / "platforms/zcode", repository / "platforms/zcode")
            commands = (
                ["git", "init", "-q"],
                ["git", "config", "user.name", "candidate-test"],
                ["git", "config", "user.email", "candidate-test@example.invalid"],
                ["git", "add", "."],
                ["git", "commit", "-qm", "fixture"],
            )
            for command in commands:
                subprocess.run(command, cwd=repository, check=True, capture_output=True)
            subprocess.run(
                ["git", "clone", "-q", "--no-local", str(repository), str(checkout)],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                [
                    sys.executable,
                    str(checkout / "tools/build_zcode_candidates.py"),
                    "--repo-root",
                    str(checkout),
                    "--output-root",
                    str(checkout / "rebuilt"),
                    "--canonical-zip",
                    str(CANONICAL_ZIP),
                ],
                check=True,
                capture_output=True,
            )
            for skill in ("mb-dispatch", "mb-dispatch-any"):
                original = checkout / f"platforms/zcode/{skill}/candidates/0.2.0-dev.0"
                rebuilt = checkout / f"rebuilt/{skill}/candidates/0.2.0-dev.0"
                self.assertEqual(snapshot(original), snapshot(rebuilt))

    def test_two_mechanical_builds_are_byte_identical(self) -> None:
        with TemporaryDirectory() as temporary:
            temp = Path(temporary)
            builder.build(ROOT, temp / "one", CANONICAL_ZIP)
            builder.build(ROOT, temp / "two", CANONICAL_ZIP)
            self.assertEqual(snapshot(temp / "one"), snapshot(temp / "two"))

    def test_manifests_bind_baseline_candidate_and_provenance(self) -> None:
        with TemporaryDirectory() as temporary:
            output = Path(temporary)
            builder.build(ROOT, output, CANONICAL_ZIP)
            for skill, baseline in (
                ("mb-dispatch", "native"),
                ("mb-dispatch-any", "installed_recipe"),
            ):
                root = output / skill / "candidates/0.2.0-dev.0"
                manifest = json.loads((root / "candidate-manifest.json").read_text())
                provenance = (root / "provenance.json").read_bytes()
                self.assertEqual(
                    manifest["input_baseline_tree_sha256"], builder.HASHES[baseline]
                )
                self.assertEqual(
                    manifest["provenance_sha256"],
                    hashlib.sha256(provenance).hexdigest(),
                )
                self.assertEqual(manifest["blocking_placeholder_count"], 0)
                self.assertTrue(manifest["candidate_clean"])
                self.assertFalse(manifest["deployment_allowed"])
                builder._verify_output(root)
                provenance_data = json.loads(provenance)
                audit = provenance_data["audit"]
                self.assertTrue(audit["status"].startswith("pass"))
                self.assertNotIn(
                    "blocking-placeholder",
                    {item["transform"] for item in provenance_data["files"]},
                )
                if skill == "mb-dispatch-any":
                    self.assertEqual(
                        audit["input_approved_secret_fixtures"],
                        [builder.SECRET_FIXTURE],
                    )

    def test_overlay_extra_drift_and_link_are_rejected(self) -> None:
        with TemporaryDirectory() as temporary:
            temp = Path(temporary)
            repo = copy_inputs(temp)
            root = repo / "platforms/zcode/overlays/0.2.0-dev.0/native"
            (root / "extra.py").write_text("extra")
            with self.assertRaises(builder.BuildError):
                builder.build(repo, temp / "out-extra", CANONICAL_ZIP)
        with TemporaryDirectory() as temporary:
            temp = Path(temporary)
            repo = copy_inputs(temp)
            root = repo / "platforms/zcode/overlays/0.2.0-dev.0/native"
            overlay = root / "project/.zcode/skills/mb-dispatch/scripts/hud.py"
            builder.build(repo, temp / "out-valid", CANONICAL_ZIP)
            overlay.write_bytes(b"drift\n")
            with self.assertRaises(builder.BuildError):
                builder.build(repo, temp / "out-drift", CANONICAL_ZIP)
        with TemporaryDirectory() as temporary:
            temp = Path(temporary)
            repo = copy_inputs(temp)
            root = repo / "platforms/zcode/overlays/0.2.0-dev.0/native"
            target = temp / "outside.py"
            target.write_text("outside")
            try:
                os.symlink(target, root / "link.py")
            except OSError:
                pass
            else:
                with self.assertRaises(builder.BuildError):
                    builder.build(repo, temp / "out-link", CANONICAL_ZIP)

    def test_overlay_paths_use_strict_candidate_rules_and_reparse_guard(self) -> None:
        config = builder._load(
            ROOT, ROOT / "platforms/zcode/candidate-inputs.json", CANONICAL_ZIP
        )
        invalid_sets = (
            ["COM1.py"],
            ["file:stream"],
            ["e\u0301.py"],
            ["A/x.py", "a/y.py"],
            ["a", "a/b.py"],
        )
        for paths in invalid_sets:
            changed = deepcopy(config)
            changed["overlays"]["native"]["files"] = [
                {"path": path, "sha256": "0" * 64, "size": 0} for path in paths
            ]
            with self.subTest(paths=paths), self.assertRaises(builder.BuildError):
                builder._overlay_data(ROOT, changed, "native")
        with TemporaryDirectory() as temporary:
            repo = Path(temporary)
            (repo / "overlay").mkdir()
            minimal = {
                "version": "0.2.0-dev.0",
                "overlays": {
                    "native": {"root": "overlay", "files": []},
                },
            }
            with (
                mock.patch.object(builder, "_is_link", return_value=True),
                self.assertRaises(builder.BuildError),
            ):
                builder._overlay_data(repo, minimal, "native")

    def test_vendor_trees_match_and_import_without_maintenance_pythonpath(self) -> None:
        with TemporaryDirectory() as temporary:
            output = Path(temporary)
            builder.build(ROOT, output, CANONICAL_ZIP)
            native_entry = (
                output
                / "mb-dispatch/candidates/0.2.0-dev.0/candidate/project/.zcode/skills/mb-dispatch/scripts"
            )
            payload_entry = (
                output
                / "mb-dispatch-any/candidates/0.2.0-dev.0/candidate/payload/mb-dispatch/scripts"
            )
            router_entry = (
                output
                / "mb-dispatch-any/candidates/0.2.0-dev.0/candidate/router-source"
            )
            cores = [
                entry / "mb_dispatch_core"
                for entry in (native_entry, payload_entry, router_entry)
            ]
            adapt_core = payload_entry.parents[1] / "mb_dispatch_core"
            self.assertEqual(snapshot(cores[0]), snapshot(cores[1]))
            self.assertEqual(snapshot(cores[0]), snapshot(cores[2]))
            self.assertEqual(snapshot(cores[0]), snapshot(adapt_core))
            outside = output / "outside"
            outside.mkdir()
            for entry, core in zip(
                (native_entry, payload_entry, router_entry), cores, strict=True
            ):
                probe = entry / "vendor_import_probe.py"
                probe.write_text(
                    "import mb_dispatch_core.activation, mb_dispatch_core.packaging, "
                    "mb_dispatch_core.provider_routing\n"
                    "print(mb_dispatch_core.__file__)\n",
                    encoding="utf-8",
                )
                result = subprocess.run(
                    [sys.executable, str(probe)],
                    cwd=outside,
                    env={**os.environ, "PYTHONPATH": ""},
                    check=True,
                    capture_output=True,
                    text=True,
                )
                self.assertIn(str(core), result.stdout.strip())
                for path in core.glob("*.py"):
                    self.assertNotIn("sys.path", path.read_text("utf-8"))
            generic_root = payload_entry.parents[1]
            adapt_probe = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import adapt,mb_dispatch_core;print(mb_dispatch_core.__file__)",
                ],
                cwd=generic_root,
                env={**os.environ, "PYTHONPATH": ""},
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertIn(str(adapt_core), adapt_probe.stdout)
            for manifest in output.glob(
                "*/candidates/0.2.0-dev.0/candidate-manifest.json"
            ):
                self.assertNotIn("_vendor", manifest.read_text("utf-8"))

    def test_shared_core_source_change_is_rejected(self) -> None:
        with TemporaryDirectory() as temporary:
            temp = Path(temporary)
            repo = copy_inputs(temp)
            source = repo / "src/mb_dispatch_core/identity.py"
            source.write_bytes(source.read_bytes() + b"drift")
            with self.assertRaises(builder.BuildError):
                builder.build(repo, temp / "out", CANONICAL_ZIP)

    def test_shared_core_new_machine_or_codex_target_fails_even_with_synced_metadata(
        self,
    ) -> None:
        for injected in (
            b'\nNEW_ROOT = r"C:\\new-target"\n',
            b'\nNEW_ROOT = ".codex/skills"\n',
        ):
            with self.subTest(injected=injected), TemporaryDirectory() as temporary:
                temp = Path(temporary)
                repo = copy_inputs(temp)
                source = repo / "src/mb_dispatch_core/packaging.py"
                source.write_bytes(source.read_bytes() + injected)
                metadata_path = (
                    repo
                    / "platforms/zcode/overlays/0.2.0-dev.0/_shared/shared-core.json"
                )
                metadata = json.loads(metadata_path.read_text())
                for module in metadata["modules"]:
                    if module["path"] == "packaging.py":
                        raw = source.read_bytes()
                        module["source_sha256"] = hashlib.sha256(raw).hexdigest()
                        module["source_size"] = len(raw)
                        module["output_sha256"] = module["source_sha256"]
                        module["output_size"] = module["source_size"]
                metadata["tree_sha256"] = builder._tree(
                    {
                        module["path"]: {
                            "sha256": module["output_sha256"],
                            "size": module["output_size"],
                        }
                        for module in metadata["modules"]
                    }
                )
                metadata_path.write_text(json.dumps(metadata, indent=2) + "\n")
                with self.assertRaises(builder.BuildError):
                    builder.build(repo, temp / "out", CANONICAL_ZIP)

    def test_missing_wrong_zip_or_legacy_manifest_is_rejected(self) -> None:
        with TemporaryDirectory() as temporary:
            temp = Path(temporary)
            with self.assertRaises((builder.BuildError, OSError)):
                builder.build(ROOT, temp / "out-a", temp / "missing.zip")
            wrong = temp / "wrong.zip"
            wrong.write_bytes(b"wrong")
            with self.assertRaises(builder.BuildError):
                builder.build(ROOT, temp / "out-b", wrong)
            repo = copy_inputs(temp)
            (repo / "sources/legacy/legacy-manifest.json").unlink()
            with self.assertRaises((builder.BuildError, OSError)):
                builder.build(repo, temp / "out-c", CANONICAL_ZIP)

    def test_missing_extra_byte_drift_and_link_are_rejected(self) -> None:
        for mutation in ("missing", "extra", "byte"):
            with self.subTest(mutation=mutation), TemporaryDirectory() as temporary:
                temp = Path(temporary)
                repo = copy_inputs(temp)
                selected = repo / "sources/legacy/native/SKILL.template.md"
                if mutation == "missing":
                    selected.unlink()
                elif mutation == "extra":
                    (repo / "sources/legacy/native/extra.py").write_text("x")
                else:
                    selected.write_bytes(selected.read_bytes() + b"drift")
                with self.assertRaises((builder.BuildError, OSError)):
                    builder.build(repo, temp / "out", CANONICAL_ZIP)
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "target"
            target.write_text("x")
            link = root / "link"
            try:
                os.symlink(target, link)
            except OSError:
                pass
            else:
                with self.assertRaises(builder.BuildError):
                    builder._scan(root)
        with (
            TemporaryDirectory() as temporary,
            mock.patch.object(builder, "_is_link", return_value=True),
            self.assertRaises(builder.BuildError),
        ):
            builder._scan(Path(temporary))

    def test_strict_paths_reject_aliases_and_structural_collisions(self) -> None:
        invalid = [
            "/absolute",
            "C:/absolute",
            "a/../b",
            "a\\b",
            "file:stream",
            "COM1.txt",
            "LPT².log",
            "trail. ",
            "bad?.py",
            "e\u0301.txt",
        ]
        for path in invalid:
            with self.subTest(path=path), self.assertRaises(builder.BuildError):
                builder._safe_relative(path)
        for paths in (["A/x", "a/y"], ["a", "a/b"]):
            with self.assertRaises(builder.BuildError):
                builder._validate_path_set(paths)

    def test_mapping_destination_and_provenance_tamper_fail_closed(self) -> None:
        config = builder._load(
            ROOT, ROOT / "platforms/zcode/candidate-inputs.json", CANONICAL_ZIP
        )
        with (
            TemporaryDirectory() as temporary,
            mock.patch.object(builder, "_candidate_layout", return_value="CON.txt"),
            self.assertRaises(builder.BuildError),
        ):
            builder._write_variant(
                ROOT, Path(temporary) / "candidate", config, "native"
            )
        with TemporaryDirectory() as temporary:
            output = Path(temporary)
            builder.build(ROOT, output, CANONICAL_ZIP)
            root = output / "mb-dispatch/candidates/0.2.0-dev.0"
            (root / "provenance.json").write_bytes(b"tampered")
            with self.assertRaises(builder.BuildError):
                builder._verify_output(root)
        with TemporaryDirectory() as temporary:
            output = Path(temporary)
            builder.build(ROOT, output, CANONICAL_ZIP)
            root = output / "mb-dispatch/candidates/0.2.0-dev.0"
            (root / "extra.txt").write_text("extra")
            with self.assertRaises(builder.BuildError):
                builder._verify_output(root)

    def test_secret_machine_and_codex_gates(self) -> None:
        audit = builder._load_audit(ROOT)
        with self.assertRaises(builder.BuildError):
            builder._gate_bytes(
                audit,
                "candidate/payload/unknown.py",
                b'x="sk-abcdefghijklmnopqrstuvwxyz"\n',
            )
        for content, gate in (
            (b'x="C:\\\\Users\\\\alice\\\\state"\n', "machine-constant"),
            (b'x=".codex/skills"\n', "codex-target"),
        ):
            transformed, gates = builder._gate_bytes(
                audit, "candidate/payload/example.py", content
            )
            self.assertIn(gate, gates)
            self.assertNotEqual(content, transformed)


if __name__ == "__main__":
    unittest.main()
