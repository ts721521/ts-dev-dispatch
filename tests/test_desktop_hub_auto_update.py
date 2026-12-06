"""Hub discovery + desktop configurator auto-update for zip-only and Mac layouts."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "platforms/codex/dev-dispatch/source/pkg/mb-dispatch/scripts"
sys.path.insert(0, str(SCRIPTS))

import desktop_sync as ds  # noqa: E402
import dispatch_telemetry as dt  # noqa: E402


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_release(hub: Path, ver: str, *, zip_bytes: bytes, exe_bytes: bytes | None = None) -> None:
    rel = hub / "08_正式发布" / f"v{ver}"
    rel.mkdir(parents=True, exist_ok=True)
    zip_name = f"ts-dev-dispatch-{ver}.zip"
    (rel / zip_name).write_bytes(zip_bytes)
    mf: dict = {
        "version": ver,
        "source_commit": "a" * 40,
        "skill_archive": {
            "filename": zip_name,
            "sha256": _sha(zip_bytes),
            "size": len(zip_bytes),
            "tree_sha256": "b" * 64,
        },
    }
    if exe_bytes is not None:
        (rel / "TS-Dispatch-Config.exe").write_bytes(exe_bytes)
        mf["config_app"] = {
            "filename": "TS-Dispatch-Config.exe",
            "sha256": _sha(exe_bytes),
            "size": len(exe_bytes),
        }
    (rel / "build-manifest.json").write_text(json.dumps(mf), encoding="utf-8")


class HubDiscoveryTests(unittest.TestCase):
    def test_find_latest_prefers_newer_zip_only_over_older_complete(self) -> None:
        with tempfile.TemporaryDirectory(prefix="hub-zip-") as raw:
            hub = Path(raw)
            _write_release(hub, "0.1.0-dev.37", zip_bytes=b"ZIP37", exe_bytes=b"EXE37")
            _write_release(hub, "0.1.0-dev.41", zip_bytes=b"ZIP41")
            latest = ds.find_latest_hub_release(hub_dir=hub)
            self.assertIsNotNone(latest)
            assert latest is not None
            self.assertEqual(latest["version"], "0.1.0-dev.41")
            self.assertFalse(latest["has_config_app"])
            self.assertEqual(latest["exe_sha256"], "")
            self.assertEqual(latest["zip_sha256"], _sha(b"ZIP41"))

    def test_mac_auto_default_hub_intent_and_resolve(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mac-hub-") as raw:
            home = Path(raw) / "codex"
            home.mkdir()
            hub = Path(raw) / "ExchangeData" / "10_Projects" / "mb-dispatch-maintenance"
            (hub / "08_正式发布").mkdir(parents=True)
            with mock.patch.object(dt, "_is_default_codex_home", return_value=True), mock.patch.object(
                dt, "DEFAULT_MAC_HUB_CANDIDATES", (str(hub),)
            ), mock.patch.object(sys, "platform", "darwin"), mock.patch.object(os, "name", "posix"):
                intent, _, err = dt._read_local_hub_intent(home)
                self.assertEqual(intent, "auto_default")
                self.assertIsNone(err)
                resolved = dt.resolve_hub_dir(home=home)
                self.assertEqual(resolved, hub)

    def test_agents_skills_symlink_resolves_installed_version_and_desktop(self) -> None:
        if sys.platform != "darwin":
            self.skipTest("symlink layout check is macOS-oriented")
        with tempfile.TemporaryDirectory(prefix="agents-link-") as raw:
            root = Path(raw)
            real_codex = root / "real-codex"
            agents = root / ".agents"
            desk = root / "Desktop"
            for p in (real_codex / "skills", agents, desk):
                p.mkdir(parents=True)
            skill = real_codex / "skills" / "ts-dev-dispatch"
            skill.mkdir()
            (skill / "RELEASE.json").write_text(
                json.dumps({"platform": "codex", "variant": "generic", "version": "0.1.0-dev.42"}),
                encoding="utf-8",
            )
            (agents / "skills").symlink_to(real_codex / "skills")
            env = {k: v for k, v in os.environ.items() if k != "CODEX_SKILLS_ROOT"}
            real_reject = dt.reject_reparse_chain

            def _reject(path: Path, *, stop_at=None):  # type: ignore[no-untyped-def]
                # Temp dirs on macOS sit under /var -> /private/var; allow fixtures under root.
                try:
                    Path(path).resolve().relative_to(root.resolve())
                    return None
                except ValueError:
                    return real_reject(path, stop_at=stop_at)

            with mock.patch.object(Path, "home", return_value=root), mock.patch.dict(
                os.environ, env, clear=True
            ), mock.patch.object(dt, "reject_reparse_chain", side_effect=_reject), mock.patch.object(
                ds.dispatch_telemetry, "reject_reparse_chain", side_effect=_reject
            ):
                eff_home, eff_root, is_def = ds._resolve_sync_roots(home=real_codex, codex_root=None)
                self.assertTrue(is_def)
                self.assertEqual(eff_root.resolve(), real_codex.resolve())
                self.assertEqual(ds._detect_installed_version(eff_root), "0.1.0-dev.42")
                placed = ds.place_macos_desktop_launcher(
                    codex_root=eff_root, desktop_dir=desk, home=real_codex
                )
                self.assertIn(placed.get("status"), ("updated", "up_to_date"))
                self.assertTrue((desk / "TS-Dispatch-Config.command").is_file())


if __name__ == "__main__":
    unittest.main()
