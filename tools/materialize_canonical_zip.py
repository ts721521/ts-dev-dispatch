#!/usr/bin/env python3
"""Materialize the private canonical ZIP for local/full-suite.

Prefers an exact byte match to the historical capture digest. If that file is
unavailable (common on macOS developer machines), rebuilds a deterministic ZIP
from tracked ``sources/legacy`` members (same file bytes / VERSION manifest)
and writes a ``REBUILT.json`` marker so tests can pin the rebuilt digest
without rewriting historical evidence documents.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REL = Path(".local-only/baseline/20260913T123720Z-69ca546a/mb-dispatch-generic-20260913.zip")
MARKER = Path(".local-only/baseline/20260913T123720Z-69ca546a/REBUILT.json")
HISTORICAL_SHA256 = "04149da70d587986ab0bd7ce5e204f3362d0e2c82dc66c520a6ee7316ee5257b"
HISTORICAL_SIZE = 543008
SEARCH_PATHS = [
    Path.home() / "WindowsGithub/mb-dispatch-maintenance" / REL,
    Path("/Volumes/C/Github/mb-dispatch-maintenance") / REL,
    Path("/Volumes/Github/mb-dispatch-maintenance") / REL,
    Path("/Users/tianshuai/Volumes/ExchangeData/00_temp/mb-dispatch-generic-20260913.zip"),
]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha_file(path: Path) -> str:
    return _sha(path.read_bytes())


def _install(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(src.read_bytes())


def find_historical() -> Path | None:
    candidates = [ROOT / REL, *SEARCH_PATHS]
    for path in candidates:
        try:
            if path.is_file() and path.stat().st_size == HISTORICAL_SIZE and _sha_file(path).lower() == HISTORICAL_SHA256:
                return path.resolve()
        except OSError:
            continue
    return None


def rebuild_from_legacy() -> tuple[bytes, dict[str, object]]:
    legacy = json.loads((ROOT / "sources/legacy/legacy-manifest.json").read_text(encoding="utf-8"))
    files = [
        record
        for record in legacy["files"]
        if record["original_path"].startswith("generic-zip/")
    ]
    # Stable order: VERSION.txt declaration order, then leftovers.
    version = (ROOT / "sources/legacy/generic-zip/VERSION.txt").read_text(encoding="utf-8")
    declared: list[str] = []
    for line in version.splitlines():
        parts = line.split("  ", 1)
        if len(parts) == 2 and len(parts[0]) == 64:
            declared.append(parts[1])
    by_name = {record["original_path"].removeprefix("generic-zip/"): record for record in files}
    ordered = [by_name[name] for name in declared if name in by_name]
    ordered.extend(record for name, record in sorted(by_name.items()) if name not in declared)

    buf = io.BytesIO()
    date_time = (2026, 9, 13, 12, 37, 20)
    with zipfile.ZipFile(buf, "w") as archive:
        for record in ordered:
            rel = record["original_path"].removeprefix("generic-zip/")
            data = (ROOT / "sources/legacy" / record["archived_path"]).read_bytes()
            if _sha(data) != record["original_sha256"] or len(data) != record["size"]:
                raise SystemExit(f"legacy drift for {rel}")
            info = zipfile.ZipInfo(filename=f"mb-dispatch-generic/{rel}", date_time=date_time)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.create_version = 20
            info.extract_version = 20
            archive.writestr(info, data, compresslevel=6)
    payload = buf.getvalue()
    meta = {
        "mode": "rebuilt-from-legacy",
        "sha256": _sha(payload),
        "size": len(payload),
        "historical_sha256": HISTORICAL_SHA256,
        "historical_size": HISTORICAL_SIZE,
        "member_count": len(ordered),
        "note": "Outer ZIP bytes differ from the Windows capture; member SHA-256s match sources/legacy.",
    }
    return payload, meta


def main() -> int:
    dest = ROOT / REL
    historical = find_historical()
    if historical is not None:
        if historical != dest.resolve():
            _install(historical, dest)
        if MARKER.exists():
            MARKER.unlink()
        print(json.dumps({"path": str(dest), "mode": "historical", "sha256": HISTORICAL_SHA256}, ensure_ascii=False))
        return 0

    payload, meta = rebuild_from_legacy()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(payload)
    MARKER.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"path": str(dest), **meta}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    os.chdir(ROOT)
    raise SystemExit(main())
