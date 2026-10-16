import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from mb_dispatch_core import activation, identity  # noqa: E402  # Import after local source-tree path bootstrap.

NOW = datetime(2026, 9, 14, 1, 0, tzinfo=timezone.utc)
OBSERVED_AT = "2026-09-14T01:00:00Z"


def verified_matrix():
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
            source="tests/activation",
        )
        checks[name] = identity.CapabilityCheck("verified", evidence)
    return identity.CapabilityMatrix(operating_system, checks)


class ActivationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        site = identity.parse_site_identity(
            "https://example.com/owner/repo", platform="zcode"
        )
        self.namespace = identity.derive_consumer_namespaces(site, "activation-v1")[
            "pointer"
        ]
        self.site_root = (
            self.root
            / "platform=zcode"
            / "schema=activation-v1"
            / f"site={self.namespace.site_key}"
        )
        (self.site_root / "pointer").mkdir(parents=True)
        (self.site_root / "releases").mkdir()
        self.layout = activation.ActivationLayout.from_root(self.root, self.namespace)
        self.old = self.make_release("release-1", 1, "1" * 64)
        self.layout.pointer.write_bytes(self.old.encoded())
        self.old_hash = activation.raw_sha256(self.old.encoded())
        self.matrix = verified_matrix()

    def make_release(self, release_id, revision, tree_hash):
        record = activation.PointerRecord(
            revision=revision,
            release_id=release_id,
            tree_sha256=tree_hash,
            namespace_key=self.namespace.key,
        )
        directory = self.site_root / "releases" / release_id
        directory.mkdir()
        (directory / "RELEASE.json").write_bytes(activation._release_marker(record))
        return record

    def test_ordinary_activation_reads_one_pointer_snapshot_and_no_sqlite_or_mutation(
        self,
    ):
        before = {
            path.relative_to(self.root).as_posix(): (
                path.stat().st_size,
                path.stat().st_mtime_ns,
            )
            for path in self.root.rglob("*")
            if path.is_file()
        }
        original_read = activation._read_once
        pointer_reads = 0

        def counted(path):
            nonlocal pointer_reads
            if path == self.layout.pointer:
                pointer_reads += 1
            return original_read(path)

        with (
            patch.object(activation, "_read_once", side_effect=counted),
            patch.object(sqlite3, "connect", side_effect=AssertionError),
            patch.object(activation.os, "replace", side_effect=AssertionError),
            activation.read_activation(self.layout) as binding,
        ):
            self.assertEqual(binding.pointer, self.old)
            self.assertEqual(binding.release_directory.name, "release-1")
        after = {
            path.relative_to(self.root).as_posix(): (
                path.stat().st_size,
                path.stat().st_mtime_ns,
            )
            for path in self.root.rglob("*")
            if path.is_file()
        }
        self.assertEqual(pointer_reads, 1)
        self.assertEqual(before, after)

    def test_switch_validates_capabilities_then_cas_and_journals_every_phase(self):
        new = self.make_release("release-2", 2, "2" * 64)
        states = []
        original_replace = activation._replace_file

        def observe(adapter, path, raw, attempts, delay, guard):
            if path == self.layout.journal:
                states.append(json.loads(raw)["history"][-1]["state"])
            return original_replace(adapter, path, raw, attempts, delay, guard)

        with (
            patch.object(activation, "_replace_file", side_effect=observe),
            activation.switch_pointer(
                self.layout,
                self.matrix,
                new,
                expected_revision=1,
                expected_raw_sha256=self.old_hash,
                now=NOW,
            ) as binding,
        ):
            self.assertEqual(binding.pointer, new)
        self.assertEqual(
            states,
            [
                "PREPARED",
                "PREPARED",
                "TEMP_DURABLE",
                "REPLACE_STARTED",
                "COMMITTED",
            ],
        )
        self.assertEqual(
            json.loads(self.layout.journal.read_bytes())["history"][-1]["state"],
            "COMMITTED",
        )

    def test_revision_and_raw_hash_cas_fail_under_lock_without_pointer_change(self):
        new = self.make_release("release-2", 2, "2" * 64)
        for revision, digest in ((0, self.old_hash), (1, "0" * 64)):
            with self.subTest(revision=revision, digest=digest):
                with self.assertRaises(activation.ActivationError):
                    activation.switch_pointer(
                        self.layout,
                        self.matrix,
                        new,
                        expected_revision=revision,
                        expected_raw_sha256=digest,
                        now=NOW,
                    )
                self.assertEqual(self.layout.pointer.read_bytes(), self.old.encoded())

    def test_failure_after_prepared_is_journaled_aborted(self):
        new = self.make_release("release-2", 2, "2" * 64)

        def fail_pointer_temp(adapter, path, raw):
            del adapter, path, raw
            raise activation.ActivationError()

        with (
            patch.object(
                activation, "_write_bound_temp", side_effect=fail_pointer_temp
            ),
            self.assertRaises(activation.ActivationError),
        ):
            activation.switch_pointer(
                self.layout,
                self.matrix,
                new,
                expected_revision=1,
                expected_raw_sha256=self.old_hash,
                now=NOW,
            )
        self.assertEqual(
            json.loads(self.layout.journal.read_bytes())["history"][-1]["state"],
            "ABORTED",
        )
        self.assertEqual(self.layout.pointer.read_bytes(), self.old.encoded())

    def test_incomplete_capability_matrix_fails_before_lock_or_journal_write(self):
        new = self.make_release("release-2", 2, "2" * 64)
        checks = dict(self.matrix.checks)
        missing = next(iter(checks))
        checks[missing] = identity.CapabilityCheck("unknown")
        incomplete = identity.CapabilityMatrix(self.matrix.operating_system, checks)
        adapter = activation._adapter(self.matrix.operating_system)
        with (
            patch.object(adapter, "SiteLock", side_effect=AssertionError),
            self.assertRaises(activation.ActivationError),
        ):
            activation.switch_pointer(
                self.layout,
                incomplete,
                new,
                expected_revision=1,
                expected_raw_sha256=self.old_hash,
                now=NOW,
            )
        self.assertFalse(self.layout.lock.exists())
        self.assertFalse(self.layout.journal.exists())

    def write_journal(self, state, new):
        journal = activation._new_journal(
            namespace_key=self.namespace.key,
            operation_id="a" * 32,
            expected_revision=1,
            expected_raw_sha256=self.old_hash,
            new_revision=2,
            new_raw_sha256=activation.raw_sha256(new.encoded()),
            temp_basename="current-test.tmp",
            temp_length=len(new.encoded()),
            temp_raw_sha256=activation.raw_sha256(new.encoded()),
        )
        if state != "PREPARED":
            journal["temp"]["identity"] = [1, 1]
            activation._append_stage(journal, "TEMP_DURABLE")
        if state in {"REPLACE_STARTED", "COMMITTED"}:
            activation._append_stage(journal, "REPLACE_STARTED")
        if state == "COMMITTED":
            activation._append_stage(journal, "COMMITTED")
        if state == "ABORTED":
            activation._append_stage(journal, "ABORTED")
        self.layout.journal.write_bytes(activation._journal_bytes(journal))

    def test_recovery_classifies_old_new_or_neither_and_never_replaces_pointer(self):
        new = self.make_release("release-2", 2, "2" * 64)
        adapter = activation._adapter(self.matrix.operating_system)
        cases = ((self.old.encoded(), "ABORTED"), (new.encoded(), "COMMITTED"))
        for pointer_raw, expected in cases:
            with self.subTest(expected=expected):
                self.layout.pointer.write_bytes(pointer_raw)
                self.write_journal("REPLACE_STARTED", new)
                original_replace = adapter.replace_with_retry

                def reject_pointer_replace(
                    source, destination, replace=original_replace, **kwargs
                ):
                    if destination == self.layout.pointer:
                        raise AssertionError("recovery repeated pointer replacement")
                    return replace(source, destination, **kwargs)

                with patch.object(
                    adapter, "replace_with_retry", side_effect=reject_pointer_replace
                ):
                    outcome = activation.recover_pointer(
                        self.layout, self.matrix, now=NOW
                    )
                self.assertEqual(outcome, expected)

        self.layout.pointer.write_bytes(b"{}\n")
        self.write_journal("REPLACE_STARTED", new)
        with self.assertRaises(activation.ActivationError):
            activation.recover_pointer(self.layout, self.matrix, now=NOW)

    def test_recovery_aborts_pre_replace_states(self):
        new = self.make_release("release-2", 2, "2" * 64)
        for state in ("PREPARED", "TEMP_DURABLE"):
            with self.subTest(state=state):
                self.layout.pointer.write_bytes(self.old.encoded())
                self.write_journal(state, new)
                self.assertEqual(
                    activation.recover_pointer(self.layout, self.matrix, now=NOW),
                    "ABORTED",
                )
                self.assertEqual(self.layout.pointer.read_bytes(), self.old.encoded())

    def test_terminal_journal_states_require_matching_pointer_side(self):
        new = self.make_release("release-2", 2, "2" * 64)
        cases = (
            ("ABORTED", self.old.encoded(), "ABORTED"),
            ("COMMITTED", new.encoded(), "COMMITTED"),
        )
        for state, pointer, expected in cases:
            with self.subTest(state=state, expected=expected):
                self.layout.pointer.write_bytes(pointer)
                self.write_journal(state, new)
                self.assertEqual(
                    activation.recover_pointer(self.layout, self.matrix, now=NOW),
                    expected,
                )
        contradictions = (
            ("ABORTED", new.encoded()),
            ("COMMITTED", self.old.encoded()),
        )
        for state, pointer in contradictions:
            with self.subTest(state=state, contradiction=True):
                self.layout.pointer.write_bytes(pointer)
                self.write_journal(state, new)
                with self.assertRaises(activation.ActivationError):
                    activation.recover_pointer(self.layout, self.matrix, now=NOW)

    def test_journal_chain_rejects_tamper_skip_and_replay_identity(self):
        new = self.make_release("release-2", 2, "2" * 64)
        self.write_journal("REPLACE_STARTED", new)
        original = json.loads(self.layout.journal.read_bytes())
        mutations = []
        tampered = json.loads(json.dumps(original))
        tampered["history"][1]["state"] = "COMMITTED"
        mutations.append(tampered)
        skipped = json.loads(json.dumps(original))
        skipped["history"][1]["seq"] = 9
        mutations.append(skipped)
        replayed = json.loads(json.dumps(original))
        replayed["operation_id"] = "b" * 32
        mutations.append(replayed)
        for value in mutations:
            with self.subTest(value=value["operation_id"]):
                self.layout.journal.write_bytes(activation._canonical(value))
                with self.assertRaises(activation.ActivationError):
                    activation.recover_pointer(self.layout, self.matrix, now=NOW)

    def test_recovery_does_not_delete_replaced_bound_temp(self):
        new = self.make_release("release-2", 2, "2" * 64)
        raw = new.encoded()
        operation_id = "c" * 32
        basename = "current-bound.tmp"
        path = self.layout.pointer_directory / basename
        adapter = activation._adapter(self.matrix.operating_system)
        identity_value = activation._write_bound_temp(adapter, path, raw)
        journal = activation._new_journal(
            namespace_key=self.namespace.key,
            operation_id=operation_id,
            expected_revision=1,
            expected_raw_sha256=self.old_hash,
            new_revision=2,
            new_raw_sha256=activation.raw_sha256(raw),
            temp_basename=basename,
            temp_length=len(raw),
            temp_raw_sha256=activation.raw_sha256(raw),
        )
        journal["temp"]["identity"] = identity_value
        activation._append_stage(journal, "TEMP_DURABLE")
        self.layout.journal.write_bytes(activation._journal_bytes(journal))
        path.unlink()
        path.write_bytes(raw)
        self.assertEqual(
            activation.recover_pointer(self.layout, self.matrix, now=NOW), "ABORTED"
        )
        self.assertTrue(path.exists())

    def test_binding_holds_release_identity_across_rename_or_fails_explicitly(self):
        payload = self.layout.releases / "release-1" / "payload.txt"
        payload.write_text("old", encoding="utf-8")
        replacement = self.layout.releases / "replacement"
        with activation.read_activation(self.layout) as binding:
            try:
                binding.release_directory.rename(replacement)
            except OSError:
                self.assertEqual(binding.read_relative("payload.txt"), b"old")
            else:
                binding.release_directory.mkdir()
                (binding.release_directory / "payload.txt").write_text(
                    "new", encoding="utf-8"
                )
                try:
                    observed = binding.read_relative("payload.txt")
                except activation.ActivationError:
                    observed = b"failed"
                self.assertIn(observed, {b"old", b"failed"})

    def test_real_child_process_crash_at_every_journal_checkpoint(self):
        code = """
import os
from datetime import datetime, timezone
from mb_dispatch_core import activation, identity
ns=identity.ConsumerNamespace('pointer','zcode','activation-v1',os.environ['ACT_SITE'])
operating_system=os.environ['ACT_OS']
checks={}
for name in identity.OS_REQUIRED_CAPABILITIES[operating_system]:
 e=identity.CapabilityEvidence.from_observation(capability=name,operating_system=operating_system,basis='behavior',kind='synthetic-test',observation={'verified':True},observed_at='2026-09-14T01:00:00Z',source='tests/activation')
 checks[name]=identity.CapabilityCheck('verified',e)
matrix=identity.CapabilityMatrix(operating_system,checks)
layout=activation.ActivationLayout.from_root(os.environ['ACT_ROOT'],ns)
record=activation.PointerRecord(2,'release-2','2'*64,ns.key)
activation.switch_pointer(layout,matrix,record,expected_revision=1,expected_raw_sha256=os.environ['ACT_OLD_HASH'],now=datetime(2026,9,14,1,0,tzinfo=timezone.utc),_crash_at=os.environ['ACT_CRASH'])
"""
        checkpoints = {
            "PREPARED": "ABORTED",
            "TEMP_DURABLE": "ABORTED",
            "REPLACE_STARTED": "ABORTED",
            "after-replace": "COMMITTED",
            "COMMITTED": "COMMITTED",
        }
        for checkpoint, expected in checkpoints.items():
            with self.subTest(checkpoint=checkpoint):
                root = self.root / f"crash-{checkpoint}"
                site_root = (
                    root
                    / "platform=zcode"
                    / "schema=activation-v1"
                    / f"site={self.namespace.site_key}"
                )
                (site_root / "pointer").mkdir(parents=True)
                (site_root / "releases" / "release-1").mkdir(parents=True)
                (site_root / "releases" / "release-2").mkdir()
                layout = activation.ActivationLayout.from_root(root, self.namespace)
                old = activation.PointerRecord(
                    1, "release-1", "1" * 64, self.namespace.key
                )
                new = activation.PointerRecord(
                    2, "release-2", "2" * 64, self.namespace.key
                )
                layout.pointer.write_bytes(old.encoded())
                (layout.releases / "release-1" / "RELEASE.json").write_bytes(
                    activation._release_marker(old)
                )
                (layout.releases / "release-2" / "RELEASE.json").write_bytes(
                    activation._release_marker(new)
                )
                env = dict(os.environ)
                env.update(
                    {
                        "ACT_ROOT": str(root),
                        "ACT_SITE": self.namespace.site_key,
                        "ACT_OLD_HASH": activation.raw_sha256(old.encoded()),
                        "ACT_OS": self.matrix.operating_system,
                        "ACT_CRASH": checkpoint,
                        "PYTHONPATH": str(SRC),
                    }
                )
                result = subprocess.run(
                    [sys.executable, "-c", code],
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=30,
                )
                self.assertEqual(result.returncode, 91, (result.stdout, result.stderr))
                self.assertEqual(
                    activation.recover_pointer(layout, self.matrix, now=NOW), expected
                )
                with activation.read_activation(layout) as binding:
                    self.assertEqual(
                        binding.pointer, new if expected == "COMMITTED" else old
                    )

    def test_errors_are_fixed_and_do_not_echo_sensitive_input(self):
        secret = "secret-site-path-and-hash"
        self.layout.pointer.write_text(secret, encoding="ascii")
        with self.assertRaises(activation.ActivationError) as caught:
            activation.read_activation(self.layout)
        self.assertEqual(str(caught.exception), activation.ERROR)
        self.assertNotIn(secret, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
