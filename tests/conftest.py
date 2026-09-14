"""Local suite adapters for macOS / missing private ZIP captures."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def pytest_configure() -> None:
    tmp = ROOT / ".pytest-tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    # Force override: inherited macOS TMPDIR under /private/var/folders fails
    # source_identity FORBIDDEN_PARTS checks ("private").
    os.environ["TMPDIR"] = str(tmp)
    os.environ["TEMP"] = str(tmp)
    os.environ["TMP"] = str(tmp)

    spec = importlib.util.spec_from_file_location(
        "materialize_canonical_zip",
        ROOT / "tools/materialize_canonical_zip.py",
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.main()
