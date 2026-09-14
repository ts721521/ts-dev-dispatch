import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mb_dispatch_core import activation, identity, packaging
from tools import zcode_deploy

OBSERVED_AT = "2026-09-14T01:00:00Z"


def matrix():
    operating_system = "windows" if os.name == "nt" else "macos"
    checks = {}
    for name in identity.OS_REQUIRED_CAPABILITIES[operating_system]:
        evidence = identity.CapabilityEvidence.from_observation(
            capability=name,
            operating_system=operating_system,
            basis="behavior",
            kind="synthetic-test",
            observation={"verified": True},
            observed_at=OBSERVED_AT,
            source="tests/zcode-deploy",
        )
        checks[name] = identity.CapabilityCheck("verified", evidence)
    return identity.CapabilityMatrix(operating_system, checks)


class ZCodeDeployTests(unittest.TestCase):
    RELEASE_ID = "zcode-native-0.2.0"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.root = base / "zcode"
        self.root.mkdir()
        product = base / "product"
        (product / "resources").mkdir(parents=True)
        app_asar = product / "resources" / "app.asar"
        build_info = product / "build-info.json"
        app_asar.write_bytes(b"zcode-app")
        build_info.write_bytes(b"zcode-build")
        self.resolver_evidence = {
            "zcode_build_sha256": hashlib.sha256(b"zcode-build").hexdigest(),
            "zcode_build_info_path": str(build_info),
            "app_asar_sha256": hashlib.sha256(b"zcode-app").hexdigest(),
            "app_asar_path": str(app_asar),
            "zcode_user_root": str(self.root),
            "agents_root": str(base / "agents"),
            "resolved_skill_root": str(self.root / "skills" / "mb-dispatch"),
            "precedence": ["zcode_user_root", "agents_root"],
        }
        site = identity.parse_site_identity(
            "https://example.com/owner/repo", platform="zcode"
        )
        self.namespace = identity.derive_consumer_namespaces(site, "activation-v1")[
            "pointer"
        ]
        self.layout = zcode_deploy.prepare_layout(
            self.root,
            self.namespace,
            codex_shared_root=base / "codex",
            resolver_evidence=self.resolver_evidence,
            execute=True,
        )
        old = activation.PointerRecord(1, "old", "1" * 64, self.namespace.key)
        old_dir = self.layout.releases / "old"
        old_dir.mkdir()
        (old_dir / "RELEASE.json").write_bytes(activation._release_marker(old))
        self.layout.pointer.write_bytes(old.encoded())

    def install(self, *args, **kwargs):
        kwargs.setdefault("resolver_evidence", self.resolver_evidence)
        return zcode_deploy.install_without_switch(*args, **kwargs)

    def activate(self, *args, **kwargs):
        kwargs.setdefault("resolver_evidence", self.resolver_evidence)
        return zcode_deploy.activate_installed(*args, **kwargs)

    def rollback(self, *args, **kwargs):
        kwargs.setdefault("resolver_evidence", self.resolver_evidence)
        return zcode_deploy.rollback(*args, **kwargs)

    def make_archive(self):
        source = self.root.parent / "source"
        source.mkdir()
        (source / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")
        manifest = packaging.build_manifest(
            source, variant="native", version="0.2.0", source_commit="a" * 40
        )
        archive = packaging.build_reproducible_zip(source, manifest)
        path = self.root.parent / "release.zip"
        path.write_bytes(archive)
        return path, hashlib.sha256(archive).hexdigest(), manifest

    def write_matrix(self, path):
        value = matrix()
        raw = {
            "operating_system": value.operating_system,
            "checks": {
                name: {
                    "status": check.status,
                    "evidence": asdict(check.evidence) if check.evidence else None,
                }
                for name, check in value.checks.items()
            },
        }
        path.write_text(json.dumps(raw), encoding="utf-8")
        return path

    def windows_task_identity(self, *, extra_trigger=""):
        command_path = self.root.parent / "pwsh.exe"
        runner_path = self.root.parent / "patrol-runner.ps1"
        command_path.write_bytes(b"pwsh")
        runner_path.write_bytes(b"runner")
        command_sha256 = hashlib.sha256(b"pwsh").hexdigest()
        runner_sha256 = hashlib.sha256(b"runner").hexdigest()
        hashes = {
            name: character * 64
            for name, character in zip(
                ("config_sha256", "pointer_sha256", "task_sha256", "source_sha256"),
                "1234",
                strict=True,
            )
        }
        state_root = self.root.parent / "state"
        site_url = "https://example.com/owner/repo"
        arguments = (
            f'-NoProfile -NonInteractive -File "{runner_path}" sentinel '
            f'--state-root "{state_root}" --site-url "{site_url}" '
            "--release-id zcode-native-0.2.0-dev.1 --pointer-revision 4 "
            f"--config-sha256 {hashes['config_sha256']} "
            f"--pointer-sha256 {hashes['pointer_sha256']} "
            f"--task-sha256 {hashes['task_sha256']} "
            f"--source-sha256 {hashes['source_sha256']}"
        )
        return {
            "name": "zcode.mb-dispatch.patrol",
            "command_path": str(command_path),
            "command_sha256": command_sha256,
            "runner_path": str(runner_path),
            "runner_sha256": runner_sha256,
            "state_root": str(state_root),
            "site_url": site_url,
            "release_id": "zcode-native-0.2.0-dev.1",
            "revision": 4,
            **hashes,
            "desired_xml": (
                "<Task><Triggers><TimeTrigger/>"
                f"{extra_trigger}</Triggers><Actions><Exec>"
                f"<Command>{command_path}</Command><Arguments>{arguments}</Arguments>"
                "</Exec></Actions></Task>"
            ),
        }

    def test_missing_resolver_evidence_blocks_before_layout_or_release_mutation(self):
        missing = self.root.parent / "unverified"
        with self.assertRaisesRegex(zcode_deploy.DeploymentError, "resolver isolation"):
            zcode_deploy.prepare_layout(
                missing,
                self.namespace,
                codex_shared_root=self.root.parent / "codex",
                execute=True,
            )
        self.assertFalse(missing.exists())
        archive, digest, _ = self.make_archive()
        with self.assertRaisesRegex(zcode_deploy.DeploymentError, "resolver isolation"):
            zcode_deploy.install_without_switch(
                archive,
                digest,
                self.layout,
                release_id=self.RELEASE_ID,
                revision=2,
                execute=True,
                codex_shared_root=self.root.parent / "codex",
            )
        self.assertFalse((self.layout.releases / self.RELEASE_ID).exists())

    def test_cli_requires_hash_bound_authorization_before_any_write(self):
        base = self.root.parent
        cli_root = base / "cli-root"
        evidence = {
            **self.resolver_evidence,
            "zcode_user_root": str(cli_root),
            "resolved_skill_root": str(cli_root / "skills" / "mb-dispatch"),
        }
        evidence_path = base / "resolver-evidence.json"
        evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
        arguments = [
            "prepare",
            "--root",
            str(cli_root),
            "--site-url",
            "https://example.com/owner/repo",
            "--resolver-evidence",
            str(evidence_path),
            "--codex-shared-root",
            str(base / "codex"),
        ]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(zcode_deploy.main(arguments), 0)
            self.assertEqual(zcode_deploy.main([*arguments, "--execute"]), 2)
        self.assertFalse(cli_root.exists())
        evidence_raw = evidence_path.read_bytes()
        authorization = {
            "schema": 1,
            "platform": "zcode",
            "operation": "prepare",
            "deployment_root": str(cli_root.resolve()),
            "resolver_evidence_sha256": hashlib.sha256(evidence_raw).hexdigest(),
            "inputs": {
                "codex_shared_root": str((base / "codex").resolve()),
                "schema": "activation-v1",
                "site_url": "https://example.com/owner/repo",
            },
            "approved": True,
        }
        authorization_path = base / "authorization.json"
        authorization_path.write_text(json.dumps(authorization), encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(
                zcode_deploy.main(
                    [
                        *arguments,
                        "--execute",
                        "--authorization",
                        str(authorization_path),
                    ]
                ),
                0,
            )
        self.assertTrue(cli_root.is_dir())

    def test_execution_authorization_is_exactly_bound_to_operation_inputs(self):
        evidence_raw = b'{"resolver":"verified"}'
        inputs = {
            "archive_sha256": "1" * 64,
            "release_id": self.RELEASE_ID,
            "revision": 2,
            "tree_sha256": "2" * 64,
            "variant": "native",
        }
        authorization = {
            "schema": 1,
            "platform": "zcode",
            "operation": "install",
            "deployment_root": str(self.root),
            "resolver_evidence_sha256": hashlib.sha256(evidence_raw).hexdigest(),
            "inputs": inputs,
            "approved": True,
        }
        path = self.root.parent / "exact-authorization.json"
        path.write_text(json.dumps(authorization), encoding="utf-8")
        self.assertTrue(
            zcode_deploy._authorized_execute(
                path,
                operation="install",
                root=self.root,
                evidence_raw=evidence_raw,
                inputs=inputs,
            )
        )
        with self.assertRaisesRegex(zcode_deploy.DeploymentError, "invalid"):
            zcode_deploy._authorized_execute(
                path,
                operation="install",
                root=self.root,
                evidence_raw=evidence_raw,
                inputs={**inputs, "archive_sha256": "3" * 64},
            )

    def test_existing_task_identity_requires_production_protocol_before_pointer_switch(
        self,
    ):
        archive, digest, _ = self.make_archive()
        installed = self.install(
            archive,
            digest,
            self.layout,
            release_id=self.RELEASE_ID,
            revision=2,
            execute=True,
        )
        before = self.layout.pointer.read_bytes()
        with self.assertRaisesRegex(
            zcode_deploy.DeploymentError, "task mutation protocol"
        ):
            self.activate(
                self.layout,
                matrix(),
                installed,
                expected_revision=1,
                expected_raw_sha256=activation.raw_sha256(before),
                execute=True,
                task_identity={"name": "zcode.mb-dispatch.patrol"},
            )
        self.assertEqual(self.layout.pointer.read_bytes(), before)

    @unittest.skipUnless(os.name == "nt", "Windows scheduled task protocol")
    def test_windows_task_protocol_wires_snapshot_apply_restore(self):
        calls = []
        protocol = zcode_deploy.windows_scheduled_task_protocol(
            lambda operation, name, payload: (
                calls.append((operation, name, payload)) or "old-xml"
            )
        )
        task = self.windows_task_identity()
        snapshot = protocol.snapshot(task)
        self.assertIs(protocol.apply(task, 4), task)
        self.assertIs(protocol.restore(task, snapshot), task)
        self.assertEqual([item[0] for item in calls], ["snapshot", "apply", "restore"])

    @unittest.skipUnless(os.name == "nt", "Windows scheduled task protocol")
    def test_windows_task_identity_rejects_extra_trigger_and_revision_drift(self):
        protocol = zcode_deploy.windows_scheduled_task_protocol(
            lambda *_arguments: None
        )
        task = self.windows_task_identity(extra_trigger="<LogonTrigger/>")
        with self.assertRaisesRegex(zcode_deploy.DeploymentError, "identity"):
            protocol.snapshot(task)
        task["desired_xml"] = task["desired_xml"].replace(
            "<TimeTrigger/><LogonTrigger/>", "<TimeTrigger/>"
        )
        attacked = {
            **task,
            "desired_xml": task["desired_xml"].replace(
                f"<Command>{task['command_path']}</Command>",
                "<Command>C:\\Windows\\System32\\calc.exe</Command>",
            ),
        }
        with self.assertRaisesRegex(zcode_deploy.DeploymentError, "binding"):
            protocol.snapshot(attacked)
        with self.assertRaisesRegex(zcode_deploy.DeploymentError, "revision"):
            protocol.apply(task, 5)

    @unittest.skipUnless(os.name == "nt", "Windows scheduled task protocol")
    def test_packaged_task_generator_round_trips_deployment_identity(self):
        skill_root = (
            Path(__file__).resolve().parents[1]
            / "platforms/zcode/overlays/0.2.0-dev.1/native/project/.zcode/skills/mb-dispatch"
        )
        script = skill_root / "ops/register-patrol-sentinel-task.ps1"
        generated = subprocess.run(
            [
                "pwsh",
                "-NoProfile",
                "-File",
                str(script),
                "-SkillRoot",
                str(skill_root),
                "-StateRoot",
                str(skill_root),
                "-SiteUrl",
                "https://example.com/owner/repo",
                "-ReleaseId",
                "zcode-native-0.2.0-dev.1",
                "-PointerRevision",
                "4",
                "-ConfigSha256",
                "1" * 64,
                "-PointerSha256",
                "2" * 64,
                "-TaskSha256",
                "3" * 64,
                "-SourceSha256",
                "4" * 64,
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        task_identity = json.loads(generated.stdout)["TaskIdentity"]
        calls = []
        protocol = zcode_deploy.windows_scheduled_task_protocol(
            lambda *arguments: calls.append(arguments) or None
        )
        self.assertIsNone(protocol.snapshot(task_identity))
        self.assertIs(protocol.apply(task_identity, 4), task_identity)
        self.assertEqual([call[0] for call in calls], ["snapshot", "apply"])

    @unittest.skipUnless(os.name == "nt", "Windows scheduled task runner")
    def test_default_windows_task_runner_uses_fixed_schtasks_protocol(self):
        completed = zcode_deploy.subprocess.CompletedProcess
        with patch.object(
            zcode_deploy.subprocess,
            "run",
            side_effect=[
                completed([], 0, stdout="<Task/>", stderr=""),
                completed([], 0, stdout="created", stderr=""),
                completed([], 0, stdout="<Task/>", stderr=""),
                completed([], 0, stdout="deleted", stderr=""),
            ],
        ) as runner:
            snapshot = zcode_deploy._default_windows_task_runner(
                "snapshot", "zcode.mb-dispatch.patrol", None
            )
            payload = {"xml": "<Task/>", "revision": 2}
            self.assertIs(
                zcode_deploy._default_windows_task_runner(
                    "apply", "zcode.mb-dispatch.patrol", payload
                ),
                payload,
            )
            self.assertIsNone(
                zcode_deploy._default_windows_task_runner(
                    "restore", "zcode.mb-dispatch.patrol", None
                )
            )
        self.assertEqual(snapshot, {"xml": "<Task/>"})
        self.assertEqual(
            runner.call_args_list[0].args[0][:4],
            ["schtasks.exe", "/Query", "/TN", "zcode.mb-dispatch.patrol"],
        )
        self.assertIn("/XML", runner.call_args_list[1].args[0])
        self.assertEqual(runner.call_args_list[2].args[0][1], "/Query")
        self.assertEqual(runner.call_args_list[3].args[0][-1], "/F")

    @unittest.skipUnless(os.name == "nt", "Windows scheduled task runner")
    def test_windows_task_snapshot_rejects_ambiguous_query_failure(self):
        completed = zcode_deploy.subprocess.CompletedProcess
        with (
            patch.object(
                zcode_deploy.subprocess,
                "run",
                return_value=completed([], 1, stdout="", stderr="access denied"),
            ),
            self.assertRaisesRegex(zcode_deploy.DeploymentError, "snapshot"),
        ):
            zcode_deploy._default_windows_task_runner(
                "snapshot", "zcode.mb-dispatch.patrol", None
            )

    @unittest.skipUnless(os.name == "nt", "Windows scheduled task runner")
    def test_windows_task_absent_restore_rejects_access_denied(self):
        completed = zcode_deploy.subprocess.CompletedProcess
        with (
            patch.object(
                zcode_deploy.subprocess,
                "run",
                return_value=completed([], 1, stdout="", stderr="access denied"),
            ),
            self.assertRaisesRegex(zcode_deploy.DeploymentError, "restore"),
        ):
            zcode_deploy._default_windows_task_runner(
                "restore", "zcode.mb-dispatch.patrol", None
            )

    @unittest.skipUnless(os.name == "nt", "Windows scheduled task runner")
    def test_windows_task_apply_requires_canonical_xml_equivalence(self):
        completed = zcode_deploy.subprocess.CompletedProcess
        with (
            patch.object(
                zcode_deploy.subprocess,
                "run",
                side_effect=[
                    completed([], 0, stdout="created", stderr=""),
                    completed([], 0, stdout="<Task><Other/></Task>", stderr=""),
                ],
            ),
            self.assertRaisesRegex(zcode_deploy.DeploymentError, "mismatch"),
        ):
            zcode_deploy._default_windows_task_runner(
                "apply",
                "zcode.mb-dispatch.patrol",
                {"xml": "<Task><Actions/></Task>", "revision": 2},
            )

    @staticmethod
    def task_protocol(events, *, fail_apply=False):
        def apply(identity_value, revision):
            events.append(("apply", revision))
            if fail_apply:
                raise RuntimeError("partial task mutation")
            return identity_value

        return zcode_deploy.TaskMutationProtocol(
            snapshot=lambda _identity: events.append(("snapshot", 1)) or {"xml": "old"},
            apply=apply,
            restore=lambda identity_value, _snapshot: (
                events.append(("restore", 1)) or identity_value
            ),
        )

    def test_dry_run_has_no_effect_and_install_is_idempotent_without_switch(self):
        archive, digest, manifest = self.make_archive()
        before = self.layout.pointer.read_bytes()
        plan = self.install(
            archive, digest, self.layout, release_id=self.RELEASE_ID, revision=2
        )
        self.assertTrue(plan["would_execute"])
        self.assertFalse((self.layout.releases / self.RELEASE_ID).exists())
        installed = self.install(
            archive,
            digest,
            self.layout,
            release_id=self.RELEASE_ID,
            revision=2,
            execute=True,
        )
        again = self.install(
            archive,
            digest,
            self.layout,
            release_id=self.RELEASE_ID,
            revision=2,
            execute=True,
        )
        self.assertEqual(installed, again)
        self.assertEqual(installed.tree_sha256, manifest["tree_sha256"])
        self.assertEqual(self.layout.pointer.read_bytes(), before)

    def test_fresh_root_native_activate_and_rollback_restore_absent_state(self):
        self.layout.pointer.unlink()
        shutil.rmtree(self.layout.releases / "old")
        archive, digest, manifest = self.make_archive()
        installed = self.install(
            archive,
            digest,
            self.layout,
            release_id=self.RELEASE_ID,
            revision=0,
            execute=True,
        )
        self.assertFalse(self.layout.pointer.exists())
        resolved = Path(self.resolver_evidence["resolved_skill_root"])
        result = self.activate(
            self.layout,
            matrix(),
            installed,
            expected_revision=-1,
            expected_raw_sha256=zcode_deploy.ABSENT_POINTER_SHA256,
            execute=True,
        )
        self.assertEqual(result["revision"], 0)
        self.assertTrue((resolved / "SKILL.md").is_file())
        with activation.read_activation(self.layout) as binding:
            self.assertEqual(binding.pointer.tree_sha256, manifest["tree_sha256"])
        rolled = self.rollback(
            self.layout,
            matrix(),
            backup_path=Path(result["backup"]),
            expected_revision=0,
            expected_raw_sha256=result["pointer_raw_sha256"],
            execute=True,
        )
        self.assertEqual(rolled["pointer_state"], "absent")
        self.assertFalse(self.layout.pointer.exists())
        self.assertFalse(resolved.exists())

    def test_incomplete_journal_blocks_new_activation_until_recovered(self):
        archive, digest, _ = self.make_archive()
        installed = self.install(
            archive,
            digest,
            self.layout,
            release_id=self.RELEASE_ID,
            revision=2,
            execute=True,
        )
        zcode_deploy._write_journal(self.layout, "activate", "prepared", 1, {})
        with self.assertRaisesRegex(zcode_deploy.DeploymentError, "recovery required"):
            self.activate(
                self.layout,
                matrix(),
                installed,
                expected_revision=1,
                expected_raw_sha256=activation.raw_sha256(
                    self.layout.pointer.read_bytes()
                ),
                execute=True,
            )

    def test_recover_consumes_prepared_phase_without_changing_old_pointer(self):
        old_raw = self.layout.pointer.read_bytes()
        backup = zcode_deploy._backup_pointer(self.layout, old_raw)
        evidence = {
            "backup": str(backup.relative_to(self.layout.pointer_directory)),
            "expected_raw_sha256": activation.raw_sha256(old_raw),
            "expected_revision": 1,
            "release_id": "old",
            "resolved_skill_root": str(
                Path(self.resolver_evidence["resolved_skill_root"])
            ),
            "task_backup": None,
            "tree_sha256": "1" * 64,
        }
        zcode_deploy._write_journal(self.layout, "activate", "prepared", 1, evidence)
        result = zcode_deploy.recover_deployment(
            self.layout,
            matrix(),
            execute=True,
            codex_shared_root=self.root.parent / "codex",
            resolver_evidence=self.resolver_evidence,
        )
        self.assertEqual(result["phase"], "recovered")
        self.assertEqual(self.layout.pointer.read_bytes(), old_raw)

    def test_recover_compensates_genesis_pointer_switched_phase(self):
        self.layout.pointer.unlink()
        shutil.rmtree(self.layout.releases / "old")
        archive, digest, _ = self.make_archive()
        installed = self.install(
            archive,
            digest,
            self.layout,
            release_id=self.RELEASE_ID,
            revision=0,
            execute=True,
        )
        backup = zcode_deploy._backup_absent_pointer(self.layout)
        mutation = zcode_deploy._prepare_native_skill_mutation(
            installed,
            Path(self.resolver_evidence["resolved_skill_root"]),
            backup,
            0,
        )
        record = activation.PointerRecord(
            0, installed.release_id, installed.tree_sha256, self.namespace.key
        )
        binding = zcode_deploy._switch_pointer_from_absent(
            self.layout, matrix(), record
        )
        switched_hash = binding.pointer_raw_sha256
        binding.close()
        zcode_deploy._apply_native_skill_mutation(mutation)
        evidence = {
            "backup": str(backup.relative_to(self.layout.pointer_directory)),
            "expected_raw_sha256": zcode_deploy.ABSENT_POINTER_SHA256,
            "expected_revision": -1,
            "release_id": installed.release_id,
            "resolved_skill_root": str(mutation.resolved_root),
            "switched_raw_sha256": switched_hash,
            "task_backup": None,
            "tree_sha256": installed.tree_sha256,
        }
        zcode_deploy._write_journal(
            self.layout, "activate", "pointer-switched", 0, evidence
        )
        result = zcode_deploy.recover_deployment(
            self.layout,
            matrix(),
            execute=True,
            codex_shared_root=self.root.parent / "codex",
            resolver_evidence=self.resolver_evidence,
        )
        self.assertEqual(result["phase"], "compensated")
        self.assertFalse(self.layout.pointer.exists())
        self.assertFalse(mutation.resolved_root.exists())

    def test_subprocess_kill_after_native_switch_is_recoverable(self):
        self.layout.pointer.unlink()
        shutil.rmtree(self.layout.releases / "old")
        archive, digest, _ = self.make_archive()
        installed = self.install(
            archive,
            digest,
            self.layout,
            release_id=self.RELEASE_ID,
            revision=0,
            execute=True,
        )
        code = (
            "from pathlib import Path; "
            "from tests.test_zcode_deploy import matrix; "
            "from tools import zcode_deploy as z; "
            f"e={self.resolver_evidence!r}; "
            "s=z.identity.parse_site_identity('https://example.com/owner/repo',platform='zcode'); "
            "n=z.identity.derive_consumer_namespaces(s,'activation-v1')['pointer']; "
            f"l=z.prepare_layout(Path({str(self.root)!r}),n,codex_shared_root=Path({str(self.root.parent / 'codex')!r}),resolver_evidence=e,execute=True); "
            f"i=z.InstalledRelease({installed.release_id!r},{installed.tree_sha256!r},'native',l.releases/{installed.release_id!r}); "
            "z.activate_installed(l,matrix(),i,expected_revision=-1,"
            "expected_raw_sha256=z.ABSENT_POINTER_SHA256,execute=True,"
            f"codex_shared_root=Path({str(self.root.parent / 'codex')!r}),"
            "resolver_evidence=e,_crash_at='after-native-switch')"
        )
        child = subprocess.run(
            [sys.executable, "-c", code],
            cwd=Path(__file__).resolve().parents[1],
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(child.returncode, 91, child.stderr)
        result = zcode_deploy.recover_deployment(
            self.layout,
            matrix(),
            execute=True,
            codex_shared_root=self.root.parent / "codex",
            resolver_evidence=self.resolver_evidence,
        )
        self.assertEqual(result["phase"], "compensated")
        self.assertFalse(self.layout.pointer.exists())
        self.assertFalse(Path(self.resolver_evidence["resolved_skill_root"]).exists())

    def test_recover_compensates_rollback_after_native_mutation_before_phase_write(
        self,
    ):
        archive, digest, _ = self.make_archive()
        installed = self.install(
            archive,
            digest,
            self.layout,
            release_id=self.RELEASE_ID,
            revision=2,
            execute=True,
        )
        activated = self.activate(
            self.layout,
            matrix(),
            installed,
            expected_revision=1,
            expected_raw_sha256=activation.raw_sha256(self.layout.pointer.read_bytes()),
            execute=True,
        )
        desired_backup = Path(activated["backup"])
        current_raw = self.layout.pointer.read_bytes()
        current_backup = zcode_deploy._backup_pointer(self.layout, current_raw)
        resolved = Path(self.resolver_evidence["resolved_skill_root"])
        mutation = zcode_deploy._prepare_native_skill_restore(
            resolved, desired_backup, 3
        )
        desired = json.loads(desired_backup.read_bytes())
        record = activation.PointerRecord(
            3, desired["release_id"], desired["tree_sha256"], self.namespace.key
        )
        binding = activation.switch_pointer(
            self.layout,
            matrix(),
            record,
            expected_revision=2,
            expected_raw_sha256=activation.raw_sha256(current_raw),
        )
        switched_hash = binding.pointer_raw_sha256
        binding.close()
        zcode_deploy._apply_native_skill_mutation(mutation)
        task_identity = {"name": "zcode.mb-dispatch.patrol"}
        task_backup = zcode_deploy._persist_task_snapshot(
            self.layout, "rollback", 2, task_identity, {"xml": "old"}
        )
        evidence = {
            "backup": str(desired_backup.relative_to(self.layout.pointer_directory)),
            "current_backup": str(
                current_backup.relative_to(self.layout.pointer_directory)
            ),
            "expected_raw_sha256": activation.raw_sha256(current_raw),
            "expected_revision": 2,
            "resolved_skill_root": str(resolved),
            "switched_raw_sha256": switched_hash,
            "target_state": "release",
            "task_backup": str(task_backup.relative_to(self.layout.pointer_directory)),
        }
        zcode_deploy._write_journal(
            self.layout, "rollback", "pointer-switched", 3, evidence
        )
        with self.assertRaisesRegex(
            zcode_deploy.DeploymentError, "task recovery protocol"
        ):
            zcode_deploy.recover_deployment(
                self.layout,
                matrix(),
                execute=True,
                codex_shared_root=self.root.parent / "codex",
                resolver_evidence=self.resolver_evidence,
            )
        protocol = zcode_deploy.TaskMutationProtocol(
            snapshot=lambda value: value,
            apply=lambda value, _revision: value,
            restore=lambda value, _snapshot: value,
        )
        result = zcode_deploy.recover_deployment(
            self.layout,
            matrix(),
            execute=True,
            task_identity=task_identity,
            task_protocol=protocol,
            codex_shared_root=self.root.parent / "codex",
            resolver_evidence=self.resolver_evidence,
        )
        self.assertEqual(result["phase"], "compensated")
        self.assertTrue((resolved / "SKILL.md").is_file())
        with activation.read_activation(self.layout) as active:
            self.assertEqual(active.pointer.release_id, self.RELEASE_ID)
            self.assertEqual(active.pointer.revision, 4)

    def test_fresh_root_cli_activate_remains_fail_closed(self):
        self.layout.pointer.unlink()
        shutil.rmtree(self.layout.releases / "old")
        archive, digest, manifest = self.make_archive()
        self.install(
            archive,
            digest,
            self.layout,
            release_id=self.RELEASE_ID,
            revision=0,
            execute=True,
        )
        base = self.root.parent
        evidence_path = base / "fresh-evidence.json"
        evidence_path.write_text(json.dumps(self.resolver_evidence), encoding="utf-8")
        matrix_path = self.write_matrix(base / "matrix.json")
        arguments = [
            "activate",
            "--root",
            str(self.root),
            "--site-url",
            "https://example.com/owner/repo",
            "--resolver-evidence",
            str(evidence_path),
            "--codex-shared-root",
            str(base / "codex"),
            "--release-id",
            self.RELEASE_ID,
            "--tree-sha256",
            manifest["tree_sha256"],
            "--variant",
            "native",
            "--expected-revision",
            "-1",
            "--expected-raw-sha256",
            zcode_deploy.ABSENT_POINTER_SHA256,
            "--capability-matrix",
            str(matrix_path),
        ]
        evidence_raw = evidence_path.read_bytes()
        authorization = {
            "schema": 1,
            "platform": "zcode",
            "operation": "activate",
            "deployment_root": str(self.root.resolve()),
            "resolver_evidence_sha256": hashlib.sha256(evidence_raw).hexdigest(),
            "inputs": {
                "codex_shared_root": str((base / "codex").resolve()),
                "schema": "activation-v1",
                "site_url": "https://example.com/owner/repo",
                "capability_matrix_path": str(matrix_path.resolve()),
                "capability_matrix_sha256": hashlib.sha256(
                    matrix_path.read_bytes()
                ).hexdigest(),
                "expected_raw_sha256": zcode_deploy.ABSENT_POINTER_SHA256,
                "expected_revision": -1,
                "task_identity_path": None,
                "task_identity_sha256": None,
                "release_id": self.RELEASE_ID,
                "tree_sha256": manifest["tree_sha256"],
                "variant": "native",
            },
            "approved": True,
        }
        authorization_path = base / "fresh-authorization.json"
        authorization_path.write_text(json.dumps(authorization), encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(
                zcode_deploy.main(
                    [
                        *arguments,
                        "--execute",
                        "--authorization",
                        str(authorization_path),
                    ]
                ),
                2,
            )
        self.assertFalse(self.layout.pointer.exists())
        self.assertFalse(Path(self.resolver_evidence["resolved_skill_root"]).exists())

    def test_generic_release_can_install_but_cannot_activate(self):
        source = self.root.parent / "generic-source"
        source.mkdir()
        (source / "SKILL.md").write_text("generic", encoding="utf-8")
        manifest = packaging.build_manifest(
            source, variant="generic", version="0.2.0", source_commit="b" * 40
        )
        archive_raw = packaging.build_reproducible_zip(source, manifest)
        archive = self.root.parent / "generic.zip"
        archive.write_bytes(archive_raw)
        installed = self.install(
            archive,
            hashlib.sha256(archive_raw).hexdigest(),
            self.layout,
            release_id="zcode-generic-0.2.0",
            revision=2,
            execute=True,
        )
        with self.assertRaisesRegex(zcode_deploy.DeploymentError, "only native"):
            self.activate(
                self.layout,
                matrix(),
                installed,
                expected_revision=1,
                expected_raw_sha256=activation.raw_sha256(
                    self.layout.pointer.read_bytes()
                ),
            )
        with self.assertRaisesRegex(zcode_deploy.DeploymentError, "only native"):
            self.activate(
                self.layout,
                matrix(),
                installed,
                expected_revision=1,
                expected_raw_sha256=activation.raw_sha256(
                    self.layout.pointer.read_bytes()
                ),
                execute=True,
            )

    def test_activate_backs_up_pointer_fences_cache_and_preserves_task_identity(self):
        archive, digest, _ = self.make_archive()
        installed = self.install(
            archive,
            digest,
            self.layout,
            release_id=self.RELEASE_ID,
            revision=2,
            execute=True,
        )
        old_hash = activation.raw_sha256(self.layout.pointer.read_bytes())
        codex = self.root.parent / "codex"
        codex.mkdir()
        codex_marker = codex / "unchanged.txt"
        codex_marker.write_text("codex", encoding="utf-8")
        events = []
        result = self.activate(
            self.layout,
            matrix(),
            installed,
            expected_revision=1,
            expected_raw_sha256=old_hash,
            execute=True,
            task_identity={"name": "patrol-zcode"},
            task_protocol=self.task_protocol(events),
        )
        self.assertEqual(result["cache_generation"], 2)
        self.assertEqual(result["task_identity"], {"name": "patrol-zcode"})
        self.assertTrue(Path(result["backup"]).is_file())
        task_backup = Path(result["task_backup"])
        self.assertTrue(task_backup.is_file())
        self.assertEqual(
            json.loads(task_backup.read_text("ascii"))["snapshot"], {"xml": "old"}
        )
        self.assertEqual(events, [("snapshot", 1), ("apply", 2)])
        resolved = Path(self.resolver_evidence["resolved_skill_root"])
        self.assertTrue((resolved / "SKILL.md").is_file())
        self.assertEqual(result["resolved_skill_root"], str(resolved))
        self.assertEqual(codex_marker.read_text("utf-8"), "codex")
        self.assertEqual(
            json.loads(Path(result["journal"]).read_text("utf-8"))["phase"], "completed"
        )
        with activation.read_activation(self.layout) as binding:
            self.assertEqual(binding.pointer.release_id, self.RELEASE_ID)

    def test_rejects_bad_digest_before_release_write(self):
        archive, _, _ = self.make_archive()
        with self.assertRaises(zcode_deploy.DeploymentError):
            self.install(
                archive,
                "0" * 64,
                self.layout,
                release_id=self.RELEASE_ID,
                revision=2,
                execute=True,
            )
        self.assertFalse((self.layout.releases / self.RELEASE_ID).exists())

    def test_release_id_must_bind_archive_variant_and_version(self):
        archive, digest, _ = self.make_archive()
        with self.assertRaisesRegex(
            zcode_deploy.DeploymentError, "bind archive version"
        ):
            self.install(
                archive,
                digest,
                self.layout,
                release_id="zcode-native-wrong-version",
                revision=2,
                execute=True,
            )

    def test_idempotent_install_rejects_payload_drift(self):
        archive, digest, _ = self.make_archive()
        installed = self.install(
            archive,
            digest,
            self.layout,
            release_id=self.RELEASE_ID,
            revision=2,
            execute=True,
        )
        (installed.directory / "SKILL.md").write_text("drift", encoding="utf-8")
        with self.assertRaisesRegex(zcode_deploy.DeploymentError, "drift"):
            self.install(
                archive,
                digest,
                self.layout,
                release_id=self.RELEASE_ID,
                revision=2,
                execute=True,
            )

    def test_task_identity_failure_compensates_pointer(self):
        archive, digest, _ = self.make_archive()
        installed = self.install(
            archive,
            digest,
            self.layout,
            release_id=self.RELEASE_ID,
            revision=2,
            execute=True,
        )
        old_hash = activation.raw_sha256(self.layout.pointer.read_bytes())
        with self.assertRaisesRegex(zcode_deploy.DeploymentError, "restored"):
            self.activate(
                self.layout,
                matrix(),
                installed,
                expected_revision=1,
                expected_raw_sha256=old_hash,
                execute=True,
                task_identity={"name": "patrol-zcode"},
                task_protocol=zcode_deploy.TaskMutationProtocol(
                    snapshot=lambda _identity: "old-xml",
                    apply=lambda _identity, _revision: {"wrong": True},
                    restore=lambda identity_value, _snapshot: identity_value,
                ),
            )
        with activation.read_activation(self.layout) as binding:
            self.assertEqual(binding.pointer.release_id, "old")
            self.assertEqual(binding.pointer.revision, 3)

    def test_task_hook_exception_compensates_without_echoing_exception(self):
        archive, digest, _ = self.make_archive()
        installed = self.install(
            archive,
            digest,
            self.layout,
            release_id=self.RELEASE_ID,
            revision=2,
            execute=True,
        )

        events = []
        with self.assertRaises(zcode_deploy.DeploymentError) as caught:
            self.activate(
                self.layout,
                matrix(),
                installed,
                expected_revision=1,
                expected_raw_sha256=activation.raw_sha256(
                    self.layout.pointer.read_bytes()
                ),
                execute=True,
                task_identity={"name": "patrol-zcode"},
                task_protocol=self.task_protocol(events, fail_apply=True),
            )
        self.assertEqual(
            str(caught.exception), "activation failed; task and pointer restored"
        )
        self.assertIsNone(caught.exception.__cause__)
        self.assertEqual(events, [("snapshot", 1), ("apply", 2), ("restore", 1)])
        journal = json.loads(
            (self.layout.pointer_directory / "deployment-journal.json").read_text(
                "utf-8"
            )
        )
        self.assertEqual(journal["phase"], "compensated")
        with activation.read_activation(self.layout) as binding:
            self.assertEqual(
                (binding.pointer.release_id, binding.pointer.revision), ("old", 3)
            )
        self.assertFalse(Path(self.resolver_evidence["resolved_skill_root"]).exists())

    def test_native_skill_root_cas_rejects_concurrent_creation(self):
        archive, digest, _ = self.make_archive()
        installed = self.install(
            archive,
            digest,
            self.layout,
            release_id=self.RELEASE_ID,
            revision=2,
            execute=True,
        )
        resolved = Path(self.resolver_evidence["resolved_skill_root"])
        task = {"name": "patrol-zcode"}

        def snapshot(_identity):
            resolved.mkdir(parents=True)
            (resolved / "SKILL.md").write_text("concurrent", encoding="utf-8")
            return "old-task"

        protocol = zcode_deploy.TaskMutationProtocol(
            snapshot=snapshot,
            apply=lambda identity_value, _revision: identity_value,
            restore=lambda identity_value, _snapshot: identity_value,
        )
        with self.assertRaisesRegex(zcode_deploy.DeploymentError, "restored"):
            self.activate(
                self.layout,
                matrix(),
                installed,
                expected_revision=1,
                expected_raw_sha256=activation.raw_sha256(
                    self.layout.pointer.read_bytes()
                ),
                execute=True,
                task_identity=task,
                task_protocol=protocol,
            )
        self.assertEqual((resolved / "SKILL.md").read_text("utf-8"), "concurrent")
        with activation.read_activation(self.layout) as binding:
            self.assertEqual(binding.pointer.release_id, "old")

    def test_forged_layout_cannot_redirect_release_outside_root(self):
        outside = self.root.parent / "outside-releases"
        outside.mkdir()
        forged = replace(self.layout, releases=outside)
        archive, digest, _ = self.make_archive()
        with self.assertRaisesRegex(zcode_deploy.DeploymentError, "noncanonical"):
            self.install(
                archive,
                digest,
                forged,
                release_id="escape",
                revision=2,
                execute=True,
            )
        self.assertEqual(list(outside.iterdir()), [])

    def test_exact_backup_rollback_uses_new_generation(self):
        archive, digest, _ = self.make_archive()
        installed = self.install(
            archive,
            digest,
            self.layout,
            release_id=self.RELEASE_ID,
            revision=2,
            execute=True,
        )
        result = self.activate(
            self.layout,
            matrix(),
            installed,
            expected_revision=1,
            expected_raw_sha256=activation.raw_sha256(self.layout.pointer.read_bytes()),
            execute=True,
        )
        rolled = self.rollback(
            self.layout,
            matrix(),
            backup_path=Path(result["backup"]),
            expected_revision=2,
            expected_raw_sha256=result["pointer_raw_sha256"],
            execute=True,
        )
        self.assertEqual((rolled["release_id"], rolled["cache_generation"]), ("old", 3))
        self.assertFalse(Path(self.resolver_evidence["resolved_skill_root"]).exists())

    def test_generic_router_mutation_requires_explicit_injected_lifecycle(self):
        path = (
            Path(__file__).resolve().parents[1]
            / "platforms/zcode/overlays/0.2.0-dev.1/generic/router-source/anyinit.py"
        )
        spec = importlib.util.spec_from_file_location("zcode_overlay_anyinit", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        class Lifecycle:
            def install(self, value, *, execute):
                return value, execute

        with self.assertRaises(RuntimeError):
            module.install("release")
        self.assertEqual(
            module.install("release", lifecycle=Lifecycle(), execute=True),
            ("release", True),
        )
