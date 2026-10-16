import errno
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from mb_dispatch_core import _activation_macos as macos  # noqa: E402  # Import after local source-tree path bootstrap.


class MacOSActivationAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def test_replace_retries_only_bounded_contention_errors(self):
        source = self.root / "new"
        target = self.root / "current"
        source.write_text("new", encoding="utf-8")
        target.write_text("old", encoding="utf-8")
        original = os.replace
        calls = 0

        def blocked_then_replace(left, right, **kwargs):
            del left, right, kwargs
            nonlocal calls
            calls += 1
            if calls == 1:
                raise OSError(errno.EBUSY, "blocked")
            return original(source, target)

        delays = []
        with patch.object(macos.os, "replace", side_effect=blocked_then_replace):
            macos.replace_with_retry(
                source, target, attempts=2, delay=0.01, sleep=delays.append
            )
        self.assertEqual(calls, 2)
        self.assertEqual(delays, [0.01])
        self.assertEqual(target.read_text(encoding="utf-8"), "new")

    def test_nonretryable_replace_error_preserves_old_pointer(self):
        source = self.root / "new"
        target = self.root / "current"
        source.write_text("new", encoding="utf-8")
        target.write_text("old", encoding="utf-8")
        with (
            patch.object(macos.os, "replace", side_effect=OSError(errno.EIO, "io")),
            self.assertRaises(macos.AdapterError),
        ):
            macos.replace_with_retry(source, target, attempts=3, delay=0)
        self.assertEqual(target.read_text(encoding="utf-8"), "old")

    @unittest.skipUnless(
        sys.platform == "darwin", "real macOS evidence remains pending"
    )
    def test_flock_and_parent_directory_fsync_on_macos(self):
        lock = self.root / "site.lock"
        with macos.SiteLock(lock):
            self.assertTrue(lock.is_file())
        macos.fsync_directory(self.root)


if __name__ == "__main__":
    unittest.main()
