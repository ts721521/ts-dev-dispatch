import hashlib
import json
import multiprocessing
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from mb_dispatch_core import identity, state  # noqa: E402  # Import after local source-tree path bootstrap.

NOW = datetime(2026, 9, 14, 0, 0, tzinfo=timezone.utc)
PROCESS_TIMEOUT = 60


def _namespace():
    site = identity.parse_site_identity(
        "https://example.com/owner/repo", platform="zcode"
    )
    return identity.derive_consumer_namespaces(site, "state-v1")["state"]


def _increment_worker(base, namespace, count):
    with state.StateStore.open(base, namespace) as store:
        for _ in range(count):
            with store.transaction() as transaction:
                current = transaction.get("metrics", "counter") or 0
                transaction.put("metrics", "counter", current + 1)


def _crash_worker(base, namespace):
    store = state.StateStore.open(base, namespace)
    with store.transaction() as transaction:
        transaction.put("runs", "crashed", {"visible": True})
        os._exit(23)


def _busy_worker(base, namespace, ready, start, results):
    store = state.StateStore.open(
        base,
        namespace,
        retry_attempts=3,
        retry_base_seconds=0.01,
        retry_max_seconds=0.02,
    )
    ready.set()
    start.wait(10)
    try:
        with store.transaction() as transaction:
            transaction.put("runs", "busy", True)
    except state.StateError as error:
        results.put(str(error))
    else:
        results.put("unexpected-success")
    finally:
        store.close()


class StateStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.namespace = _namespace()

    def create(self, **kwargs):
        store = state.StateStore.create(self.root, self.namespace, **kwargs)
        self.addCleanup(store.close)
        return store

    def test_path_is_site_schema_namespaced_and_rejects_wrong_consumer(self):
        path = state.database_path(self.root, self.namespace)
        self.assertEqual(path.name, "state.sqlite3")
        self.assertEqual(path.parent.name, self.namespace.site_key)
        self.assertEqual(path.parent.parent.name, "state-v1")
        wrong = identity.ConsumerNamespace(
            "hud", "zcode", "state-v1", self.namespace.site_key
        )
        with self.assertRaisesRegex(state.StateError, "^state operation failed$"):
            state.database_path(self.root, wrong)
        with self.assertRaises(state.StateError):
            state.database_path("relative", self.namespace)

    def test_all_logical_ledgers_share_transaction_and_version_contract(self):
        store = self.create()
        self.assertEqual(
            store._connection.execute("PRAGMA journal_mode").fetchone()[0], "wal"
        )
        self.assertEqual(
            store._connection.execute("PRAGMA foreign_keys").fetchone()[0], 1
        )
        self.assertEqual(
            store._connection.execute("PRAGMA busy_timeout").fetchone()[0], 0
        )
        with store.transaction() as transaction:
            for domain in state.LEDGER_DOMAINS:
                self.assertEqual(transaction.put(domain, "item", {"domain": domain}), 1)
                transaction.append(domain, "item", "created", {"ok": True})
        for domain in state.LEDGER_DOMAINS:
            self.assertEqual(store.get(domain, "item"), {"domain": domain})
            self.assertEqual(store.events(domain, "item")[0]["version"], 1)
        with self.assertRaises(state.StateError), store.transaction() as transaction:
            transaction.put("runs", "bad", {}, version=2)
        with self.assertRaises(state.StateError), store.transaction() as transaction:
            transaction.put("runs", "bad", {}, version=True)
        self.assertIsNone(store.get("runs", "bad"))
        with self.assertRaises(state.StateError):
            store.reject_legacy_writer_token("legacy-json-writer")

    def test_transaction_rollback_is_atomic(self):
        store = self.create()
        with (
            self.assertRaisesRegex(RuntimeError, "abort"),
            store.transaction() as transaction,
        ):
            transaction.put("runs", "one", 1)
            transaction.put("quota", "two", 2)
            raise RuntimeError("abort")
        self.assertIsNone(store.get("runs", "one"))
        self.assertIsNone(store.get("quota", "two"))

    def test_transaction_handle_is_invalid_after_context_exit(self):
        store = self.create()
        with store.transaction() as transaction:
            transaction.put("runs", "one", 1)
        for operation in (
            lambda: transaction.get("runs", "one"),
            lambda: transaction.put("runs", "two", 2),
            lambda: transaction.append("runs", "one", "late", {}),
        ):
            with self.assertRaisesRegex(state.StateError, "^state operation failed$"):
                operation()
        self.assertIsNone(store.get("runs", "two"))

    def test_real_multiprocess_concurrent_writes_have_no_loss(self):
        store = self.create()
        with store.transaction() as transaction:
            transaction.put("metrics", "counter", 0)
        context = multiprocessing.get_context("spawn")
        processes = [
            context.Process(
                target=_increment_worker, args=(str(self.root), self.namespace, 20)
            )
            for _ in range(4)
        ]
        for process in processes:
            process.start()
        for process in processes:
            process.join(PROCESS_TIMEOUT)
            self.assertEqual(process.exitcode, 0)
        self.assertEqual(store.get("metrics", "counter"), 80)

    def test_busy_retry_exhaustion_is_fixed_error(self):
        store = self.create()
        context = multiprocessing.get_context("spawn")
        ready = context.Event()
        start = context.Event()
        results = context.Queue()
        process = context.Process(
            target=_busy_worker,
            args=(str(self.root), self.namespace, ready, start, results),
        )
        process.start()
        self.assertTrue(ready.wait(PROCESS_TIMEOUT))
        with store.transaction() as transaction:
            transaction.put("runs", "holder", True)
            start.set()
            self.assertEqual(results.get(timeout=PROCESS_TIMEOUT), state.STATE_ERROR)
        process.join(PROCESS_TIMEOUT)
        self.assertEqual(process.exitcode, 0)
        self.assertIsNone(store.get("runs", "busy"))

    def test_process_exit_rolls_back_and_releases_writer_lock(self):
        store = self.create()
        context = multiprocessing.get_context("spawn")
        process = context.Process(
            target=_crash_worker, args=(str(self.root), self.namespace)
        )
        process.start()
        process.join(PROCESS_TIMEOUT)
        self.assertEqual(process.exitcode, 23)
        self.assertIsNone(store.get("runs", "crashed"))
        with store.transaction() as transaction:
            transaction.put("runs", "after-crash", True)
        self.assertTrue(store.get("runs", "after-crash"))

    def test_reader_transaction_is_stale_and_new_snapshot_sees_commit(self):
        store = self.create()
        with store.transaction() as transaction:
            transaction.put("cursor", "main", 1)
        old = store.snapshot()
        self.addCleanup(old.close)
        self.assertEqual(old.get("cursor", "main"), 1)
        with store.transaction() as transaction:
            transaction.put("cursor", "main", 2)
        self.assertEqual(old.get("cursor", "main"), 1)
        with store.snapshot() as fresh:
            self.assertEqual(fresh.get("cursor", "main"), 2)
        with self.assertRaises(state.StateError):
            state.ReadSnapshot(
                store.base, store.namespace, store.writer_version, "0" * 64
            )

    def test_online_backup_is_new_safe_and_integral(self):
        store = self.create()
        with store.transaction() as transaction:
            transaction.put("plan", "active", {"step": 3})
        backup_root = self.root / "backups"
        backup_root.mkdir()
        target = backup_root / "snapshot.sqlite3"
        self.assertEqual(store.backup(target, destination_root=backup_root), target)
        connection = sqlite3.connect(target)
        try:
            self.assertEqual(
                connection.execute("PRAGMA integrity_check").fetchone()[0], "ok"
            )
            self.assertEqual(
                connection.execute("SELECT count(*) FROM ledger").fetchone()[0], 1
            )
        finally:
            connection.close()
        with self.assertRaises(state.StateError):
            store.backup(target, destination_root=backup_root)
        with self.assertRaises(state.StateError):
            store.backup(self.root / "escape.sqlite3", destination_root=backup_root)
        nested = backup_root / "nested"
        nested.mkdir()
        with self.assertRaises(state.StateError):
            store.backup(
                nested / ".." / "alternate.sqlite3",
                destination_root=backup_root,
            )

    def test_backup_rejects_active_transaction_and_cleans_failed_stage(self):
        store = self.create()
        backup_root = self.root / "backups"
        backup_root.mkdir()
        target = backup_root / "snapshot.sqlite3"
        with store.transaction(), self.assertRaises(state.StateError):
            store.backup(target, destination_root=backup_root)
        with (
            patch.object(state, "_validate_database", side_effect=state.StateError()),
            self.assertRaises(state.StateError),
        ):
            store.backup(target, destination_root=backup_root)
        self.assertFalse(target.exists())
        self.assertEqual(list(backup_root.iterdir()), [])

    def test_backup_publish_remains_success_when_first_stage_unlink_fails(self):
        store = self.create()
        backup_root = self.root / "backups"
        backup_root.mkdir()
        target = backup_root / "snapshot.sqlite3"
        original_unlink = Path.unlink
        failed_once = False

        def fail_first_stage_unlink(path, *args, **kwargs):
            nonlocal failed_once
            if path.name.startswith(".mb-state-backup-") and not failed_once:
                failed_once = True
                raise OSError("injected cleanup failure")
            return original_unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", new=fail_first_stage_unlink):
            self.assertEqual(store.backup(target, destination_root=backup_root), target)
        self.assertTrue(failed_once)
        self.assertTrue(target.is_file())
        self.assertEqual([item.name for item in backup_root.iterdir()], [target.name])
        connection = sqlite3.connect(target)
        try:
            self.assertEqual(
                connection.execute("PRAGMA integrity_check").fetchone()[0], "ok"
            )
        finally:
            connection.close()

    def test_unknown_user_schema_and_writer_compat_fail_closed(self):
        with self.assertRaises(state.StateError):
            state.StateStore.create(
                self.root / "unsupported-writer",
                self.namespace,
                writer_version=2,
            )
        mutations = (
            "PRAGMA user_version=99",
            "UPDATE metadata SET value='other' WHERE key='schema'",
            "UPDATE writer_compat SET min_writer_version=2,max_writer_version=3",
            "ALTER TABLE ledger ADD COLUMN unexpected TEXT",
        )
        for index, statement in enumerate(mutations):
            with self.subTest(statement=statement):
                nested = self.root / str(index)
                nested.mkdir()
                store = state.StateStore.create(nested, self.namespace)
                path = store.path
                store.close()
                connection = sqlite3.connect(path)
                connection.execute(statement)
                connection.commit()
                connection.close()
                with self.assertRaises(state.StateError):
                    state.StateStore.open(nested, self.namespace)

    def test_duplicate_database_json_and_invalid_domain_fail_open_scan(self):
        mutations = (
            'UPDATE ledger SET value_json=\'{"x":1,"x":2}\'',
            "UPDATE ledger SET domain='invented'",
            "UPDATE ledger SET value_version=2",
        )
        for index, statement in enumerate(mutations):
            nested = self.root / f"scan-{index}"
            nested.mkdir()
            store = state.StateStore.create(nested, self.namespace)
            with store.transaction() as transaction:
                transaction.put("runs", "one", {"ok": True})
            path = store.path
            store.close()
            connection = sqlite3.connect(path)
            connection.execute(statement)
            connection.commit()
            connection.close()
            with self.subTest(statement=statement), self.assertRaises(state.StateError):
                state.StateStore.open(nested, self.namespace)

    def test_database_swap_between_checks_is_rejected(self):
        other_root = self.root / "other"
        other_root.mkdir()
        first = self.create()
        second = state.StateStore.create(other_root, self.namespace)
        self.addCleanup(second.close)
        first.close()
        second.close()
        original_connect = state._connect
        calls = 0

        def swap_before_second(path, *, read_only=False):
            nonlocal calls
            calls += 1
            if calls == 2:
                os.replace(second.path, first.path)
            return original_connect(path, read_only=read_only)

        with (
            patch.object(state, "_connect", side_effect=swap_before_second),
            self.assertRaises(state.StateError),
        ):
            state.StateStore.open(self.root, self.namespace)

    @unittest.skipIf(os.name == "nt", "POSIX permits replacing an open database path")
    def test_open_store_rejects_posix_database_path_replacement(self):
        other_root = self.root / "other-posix"
        other_root.mkdir()
        store = self.create()
        other = state.StateStore.create(other_root, self.namespace)
        other.close()
        os.replace(other.path, store.path)
        with self.assertRaisesRegex(state.StateError, "^state operation failed$"):
            store.get("runs", "one")

    @unittest.skipUnless(os.name == "nt", "Windows junction test")
    def test_intermediate_junction_cannot_redirect_database_creation(self):
        outside = self.root / "outside"
        outside.mkdir()
        platform_directory = self.root / "platform=zcode"
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "New-Item -ItemType Junction -Path $env:STATE_LINK -Target $env:STATE_OUTSIDE | Out-Null",
            ],
            env={
                **os.environ,
                "STATE_LINK": str(platform_directory),
                "STATE_OUTSIDE": str(outside),
            },
            capture_output=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0)
        try:
            with self.assertRaises(state.StateError):
                state.StateStore.create(self.root, self.namespace)
            self.assertFalse((outside / self.namespace.schema).exists())
        finally:
            os.rmdir(platform_directory)

    @unittest.skipUnless(os.name == "nt", "Windows junction test")
    def test_backup_root_junction_is_rejected(self):
        store = self.create()
        outside = self.root / "outside-backups"
        outside.mkdir()
        link = self.root / "backup-link"
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "New-Item -ItemType Junction -Path $env:STATE_LINK -Target $env:STATE_OUTSIDE | Out-Null",
            ],
            env={
                **os.environ,
                "STATE_LINK": str(link),
                "STATE_OUTSIDE": str(outside),
            },
            capture_output=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0)
        try:
            with self.assertRaises(state.StateError):
                store.backup(link / "snapshot.sqlite3", destination_root=link)
            self.assertEqual(list(outside.iterdir()), [])
        finally:
            os.rmdir(link)


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.namespace = _namespace()
        self.store = state.StateStore.create(self.root, self.namespace)
        self.addCleanup(self.store.close)
        self.source_root = self.root / "imports"
        self.source_root.mkdir()

    def payload(self):
        ledgers = {domain: {} for domain in state.LEDGER_DOMAINS}
        ledgers["runs"] = {"one": {"version": 1, "value": {"status": "done"}}}
        return {
            "schema": state.IMPORT_SCHEMA,
            "platform": "zcode",
            "site_key": self.namespace.site_key,
            "schema_namespace": self.namespace.schema,
            "ledgers": ledgers,
        }

    def write_payload(self, data=None):
        source = self.source_root / "legacy.json"
        source.write_text(
            json.dumps(self.payload() if data is None else data, separators=(",", ":")),
            encoding="utf-8",
        )
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        return source, digest

    def proof(self, source, **changes):
        observation = state.observe_import_source(source, source_root=self.source_root)
        proof = state.DrainedWritersProof.from_observation(
            self.namespace,
            observation,
            observed_writers=(),
            observed_at="2026-09-14T00:00:00Z",
        )
        return proof if not changes else replace(proof, **changes)

    def test_import_requires_drain_proof_and_marks_single_snapshot(self):
        source, _digest = self.write_payload()
        self.store.import_json(
            source, self.proof(source), source_root=self.source_root, now=NOW
        )
        self.assertEqual(self.store.get("runs", "one"), {"status": "done"})
        with self.assertRaises(state.StateError):
            self.store.import_json(
                source, self.proof(source), source_root=self.source_root, now=NOW
            )

    def test_import_after_close_has_fixed_error(self):
        source, _digest = self.write_payload()
        proof = self.proof(source)
        self.store.close()
        with self.assertRaisesRegex(state.StateError, "^state operation failed$"):
            self.store.import_json(source, proof, source_root=self.source_root, now=NOW)

    def test_import_tamper_wrong_proof_and_mixed_state_fail_closed(self):
        source, _digest = self.write_payload()
        proof = self.proof(source)
        source.write_text("{}", encoding="utf-8")
        with self.assertRaises(state.StateError):
            self.store.import_json(source, proof, source_root=self.source_root, now=NOW)
        source, _digest = self.write_payload()
        with self.assertRaises(state.StateError):
            self.store.import_json(
                source,
                replace(self.proof(source), site_key="0" * 64),
                source_root=self.source_root,
                now=NOW,
            )
        with self.assertRaises(state.StateError):
            self.store.import_json(
                source,
                replace(self.proof(source), schema="other"),
                source_root=self.source_root,
                now=NOW,
            )
        with self.assertRaises(state.StateError):
            self.store.import_json(
                source,
                replace(self.proof(source), observed_at="2026-09-13T00:00:00Z"),
                source_root=self.source_root,
                now=NOW,
            )
        with self.assertRaises(state.StateError):
            state.DrainedWritersProof.from_observation(
                self.namespace,
                state.observe_import_source(source, source_root=self.source_root),
                observed_writers=("writer-1",),
                observed_at="2026-09-14T00:00:00Z",
            )
        with self.store.transaction() as transaction:
            transaction.put("mode", "active", "strong")
        with self.assertRaises(state.StateError):
            self.store.import_json(
                source, self.proof(source), source_root=self.source_root, now=NOW
            )

    def test_import_rejects_events_only_state_and_changed_source_identity(self):
        source, _digest = self.write_payload()
        proof = self.proof(source)
        with self.assertRaises(state.StateError):
            replace(proof, source_mtime_ns=proof.source_mtime_ns + 1)

        event_root = self.root / "event-db"
        event_root.mkdir()
        with state.StateStore.create(event_root, self.namespace) as store:
            with store.transaction() as transaction:
                transaction.append("runs", "one", "legacy", {"seen": True})
            with self.assertRaises(state.StateError):
                store.import_json(source, proof, source_root=self.source_root, now=NOW)

    @unittest.skipUnless(os.name == "nt", "Windows junction test")
    def test_import_parent_junction_is_rejected(self):
        outside = self.root / "outside-import"
        outside.mkdir()
        external = outside / "legacy.json"
        external.write_text(json.dumps(self.payload()), encoding="utf-8")
        link = self.source_root / "linked"
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "New-Item -ItemType Junction -Path $env:STATE_LINK -Target $env:STATE_OUTSIDE | Out-Null",
            ],
            env={
                **os.environ,
                "STATE_LINK": str(link),
                "STATE_OUTSIDE": str(outside),
            },
            capture_output=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0)
        try:
            with self.assertRaises(state.StateError):
                state.observe_import_source(
                    link / external.name, source_root=self.source_root
                )
        finally:
            os.rmdir(link)

    def test_duplicate_non_json_deep_and_unsafe_source_are_rejected(self):
        source = self.source_root / "legacy.json"
        source.write_text('{"schema":1,"schema":2}', encoding="utf-8")
        with self.assertRaises(state.StateError):
            self.store.import_json(
                source, self.proof(source), source_root=self.source_root, now=NOW
            )

        deep = None
        for _ in range(state.MAX_JSON_DEPTH + 1):
            deep = [deep]
        source, _digest = self.write_payload(deep)
        with self.assertRaises(state.StateError):
            self.store.import_json(
                source, self.proof(source), source_root=self.source_root, now=NOW
            )

        outside = self.root / "outside.json"
        outside.write_text("{}", encoding="utf-8")
        with self.assertRaises(state.StateError):
            self.store.import_json(
                outside,
                self.proof(source),
                source_root=self.source_root,
                now=NOW,
            )
        nested = self.source_root / "nested"
        nested.mkdir()
        with self.assertRaises(state.StateError):
            self.store.import_json(
                nested / ".." / source.name,
                self.proof(source),
                source_root=self.source_root,
                now=NOW,
            )


if __name__ == "__main__":
    unittest.main()
