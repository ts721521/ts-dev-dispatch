import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from mb_dispatch_core import _activation_windows as windows  # noqa: E402  # Import after local source-tree path bootstrap.


@unittest.skipUnless(os.name == "nt", "Windows adapter tests")
class WindowsActivationAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def test_createfile_share_zero_lock_excludes_second_holder(self):
        lock_path = self.root / "site.lock"
        with (
            windows.SiteLock(lock_path),
            self.assertRaises(windows.AdapterError),
            windows.SiteLock(lock_path),
        ):
            self.fail("second lock holder entered")

    def test_replace_retries_only_bounded_winerrors(self):
        source = self.root / "new"
        target = self.root / "current"
        source.write_text("new", encoding="utf-8")
        target.write_text("old", encoding="utf-8")
        original = os.replace
        calls = 0

        def blocked_then_replace(left, right):
            nonlocal calls
            calls += 1
            if calls < 3:
                error = OSError("blocked")
                error.winerror = (33, 32)[calls - 1]
                raise error
            return original(left, right)

        delays = []
        with patch.object(windows.os, "replace", side_effect=blocked_then_replace):
            windows.replace_with_retry(
                source, target, attempts=3, delay=0.01, sleep=delays.append
            )
        self.assertEqual(calls, 3)
        self.assertEqual(delays, [0.01, 0.01])
        self.assertEqual(target.read_text(encoding="utf-8"), "new")

    def test_retry_exhaustion_preserves_old_pointer(self):
        source = self.root / "new"
        target = self.root / "current"
        source.write_text("new", encoding="utf-8")
        target.write_text("old", encoding="utf-8")

        def blocked(left, right):
            del left, right
            error = OSError("blocked")
            error.winerror = 5
            raise error

        with (
            patch.object(windows.os, "replace", side_effect=blocked),
            self.assertRaises(windows.AdapterError),
        ):
            windows.replace_with_retry(
                source, target, attempts=2, delay=0, sleep=lambda _: None
            )
        self.assertEqual(target.read_text(encoding="utf-8"), "old")
        self.assertEqual(source.read_text(encoding="utf-8"), "new")

    def test_nonretryable_winerror_fails_immediately(self):
        source = self.root / "new"
        target = self.root / "current"
        source.write_text("new", encoding="utf-8")
        target.write_text("old", encoding="utf-8")
        error = OSError("not retryable")
        error.winerror = 87
        sleep = []
        with (
            patch.object(windows.os, "replace", side_effect=error),
            self.assertRaises(windows.AdapterError),
        ):
            windows.replace_with_retry(
                source, target, attempts=4, delay=0.01, sleep=sleep.append
            )
        self.assertEqual(sleep, [])
        self.assertEqual(target.read_text(encoding="utf-8"), "old")

    def test_real_second_process_cannot_acquire_site_lock(self):
        lock_path = self.root / "site.lock"
        code = (
            "import sys,time; from pathlib import Path; "
            "from mb_dispatch_core import _activation_windows as w; "
            "lock=w.SiteLock(Path(sys.argv[1])); lock.__enter__(); "
            "print('ready',flush=True); time.sleep(30)"
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC)
        process = subprocess.Popen(
            [sys.executable, "-c", code, str(lock_path)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            self.assertEqual(process.stdout.readline().strip(), "ready")
            with (
                self.assertRaises(windows.AdapterError),
                windows.SiteLock(lock_path),
            ):
                self.fail("contended process acquired lock")
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            process.stdout.close()
            process.stderr.close()
            for _ in range(20):
                try:
                    lock_path.unlink(missing_ok=True)
                    break
                except PermissionError:
                    time.sleep(0.01)

    def test_directory_junction_is_rejected(self):
        target = self.root / "target"
        link = self.root / "junction"
        target.mkdir()
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0)
        with self.assertRaises(windows.AdapterError):
            windows.directory_identity(link)

    def test_held_lock_detects_or_prevents_parent_aba(self):
        parent = self.root / "site"
        displaced = self.root / "site-old"
        parent.mkdir()
        lock_path = parent / "site.lock"
        with windows.SiteLock(lock_path) as lock:
            try:
                parent.rename(displaced)
            except OSError:
                lock.validate()
            else:
                parent.mkdir()
                with self.assertRaises(windows.AdapterError):
                    lock.validate()
        if displaced.exists():
            parent.rmdir()
            displaced.rename(parent)


if __name__ == "__main__":
    unittest.main()
