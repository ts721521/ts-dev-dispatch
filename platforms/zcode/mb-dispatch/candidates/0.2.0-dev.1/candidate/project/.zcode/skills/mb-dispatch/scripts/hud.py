"""Native HUD lifecycle and position preferences."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import spawn

HUD_ERROR = "HUD operation failed"
HUD_POSITION_KEY = "native/hud/position"
_LOCAL_STAMP_FILES = ("hud.py", "huddata.py", "quota_state.py", "spawn.py")


class HudError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(HUD_ERROR)


@dataclass(slots=True)
class CodeStampCache:
    """Hash the immutable release tree once per activation generation."""

    generation: object = None
    stamp: str | None = None
    _lock: object = field(default_factory=threading.Lock, init=False, repr=False)

    def get(self, generation: object, script_directory: str | Path | None) -> str:
        fingerprint = (
            generation.fingerprint()
            if callable(getattr(generation, "fingerprint", None))
            else None
        )
        if fingerprint is None:
            raise HudError() from None
        with self._lock:
            if self.stamp is None or fingerprint != self.generation:
                self.stamp = _code_stamp(script_directory)
                self.generation = fingerprint
            return self.stamp


def worker_wd(worktrees_root: str | Path, branch: str) -> Path | None:
    """Map a native branch to its flat worktree directory."""
    try:
        path = Path(worktrees_root) / spawn.worktree_dirname(branch)
    except spawn.BranchSpecError:
        return None
    return path if path.is_dir() else None


def clamp_position(
    x: int, y: int, width: int, height: int, screen_width: int, screen_height: int
) -> tuple[int, int]:
    values = (x, y, width, height, screen_width, screen_height)
    if any(type(value) is not int for value in values) or min(values[2:]) < 1:
        raise HudError() from None
    return (
        min(max(x, 0), max(screen_width - width, 0)),
        min(max(y, 0), max(screen_height - height, 0)),
    )


def load_position(
    store: object, *, width: int, height: int, screen_width: int, screen_height: int
) -> tuple[int, int]:
    try:
        with store.snapshot() as snapshot:
            value = snapshot.get("metrics", HUD_POSITION_KEY)
        if value is None:
            value = {"x": 0, "y": 0}
        if not isinstance(value, dict) or set(value) != {"x", "y"}:
            raise HudError()
        return clamp_position(
            value["x"], value["y"], width, height, screen_width, screen_height
        )
    except Exception as exc:
        if isinstance(exc, HudError):
            raise
        raise HudError() from None


@dataclass(slots=True)
class DragController:
    store: object
    width: int
    height: int
    screen_width: int
    screen_height: int
    position: tuple[int, int]
    _released: bool = False

    def motion(self, x: int, y: int) -> tuple[int, int]:
        self.position = clamp_position(
            x, y, self.width, self.height, self.screen_width, self.screen_height
        )
        return self.position

    def release(self) -> tuple[int, int]:
        self.position = clamp_position(
            *self.position,
            self.width,
            self.height,
            self.screen_width,
            self.screen_height,
        )
        if not self._released:
            try:
                with self.store.transaction() as transaction:
                    transaction.put(
                        "metrics",
                        HUD_POSITION_KEY,
                        {"x": self.position[0], "y": self.position[1]},
                    )
            except Exception:  # noqa: BLE001 - state details stay fixed-error
                raise HudError() from None
            self._released = True
        return self.position


def _code_stamp(script_directory: str | Path | None = None) -> str:
    root = Path(__file__).parent if script_directory is None else Path(script_directory)
    digest = hashlib.sha256()
    try:
        paths = [root / name for name in _LOCAL_STAMP_FILES]
        core = root / "mb_dispatch_core"
        paths.extend(sorted(core.glob("*.py")))
        if not core.is_dir() or len(paths) == len(_LOCAL_STAMP_FILES):
            raise HudError()
        for path in paths:
            relative = path.relative_to(root).as_posix()
            digest.update(relative.encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
    except OSError:
        raise HudError() from None
    return digest.hexdigest()


def _code_drift(
    recorded_stamp: str, script_directory: str | Path | None = None
) -> bool:
    return not isinstance(recorded_stamp, str) or recorded_stamp != _code_stamp(
        script_directory
    )


@dataclass(frozen=True, slots=True)
class ProcessIdentity:
    pid: int
    creation_time: str
    image_sha256: str
    command_sha256: str
    session_id: str
    site_key: str

    def __post_init__(self) -> None:
        if (
            type(self.pid) is not int
            or self.pid < 1
            or not isinstance(self.creation_time, str)
            or not self.creation_time
            or any(
                not isinstance(value, str)
                or len(value) != 64
                or any(character not in "0123456789abcdef" for character in value)
                for value in (self.image_sha256, self.command_sha256, self.site_key)
            )
            or not isinstance(self.session_id, str)
            or not self.session_id
        ):
            raise HudError() from None


def _kill_hud_procs(
    processes: tuple[ProcessIdentity, ...],
    inspect: Callable[[int], ProcessIdentity],
    terminate: Callable[[int], None],
) -> None:
    if (
        not isinstance(processes, tuple)
        or not callable(inspect)
        or not callable(terminate)
        or any(
            not isinstance(item, ProcessIdentity) or item.pid < 1 for item in processes
        )
    ):
        raise HudError() from None
    for expected in processes:
        if inspect(expected.pid) != expected:
            raise HudError() from None
        terminate(expected.pid)


def ensure_hud(
    recorded_stamp: str,
    processes: tuple[ProcessIdentity, ...],
    inspect: Callable[[int], ProcessIdentity],
    terminate: Callable[[int], None],
    start: Callable[[str], None],
    *,
    script_directory: str | Path | None = None,
    generation: object = None,
    stamp_cache: CodeStampCache | None = None,
) -> bool:
    """Bounce only on code drift; process control is supplied by the caller."""
    if not callable(start):
        raise HudError() from None
    stamp = (
        _code_stamp(script_directory)
        if stamp_cache is None
        else stamp_cache.get(generation, script_directory)
    )
    if isinstance(recorded_stamp, str) and recorded_stamp == stamp:
        return False
    _kill_hud_procs(processes, inspect, terminate)
    start(stamp)
    return True


def windows_process_inspect(pid: int, site_key: str, *, runner=subprocess.run) -> ProcessIdentity:
    if os.name != "nt" or type(pid) is not int or pid < 1 or not callable(runner):
        raise HudError() from None
    script = ("$p=Get-CimInstance Win32_Process -Filter 'ProcessId=" + str(pid)
              + "'; if($null -eq $p){exit 4}; $p | Select-Object ProcessId,CreationDate,"
                "ExecutablePath,CommandLine,SessionId | ConvertTo-Json -Compress")
    try:
        completed = runner(("powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script),
                           text=True, capture_output=True, check=True, timeout=15)
        value = json.loads(completed.stdout)
        image = Path(value["ExecutablePath"]).resolve(strict=True)
        command = value["CommandLine"]
        if (value.get("ProcessId") != pid or not isinstance(command, str)
                or site_key not in command):
            raise HudError()
        return ProcessIdentity(pid, str(value["CreationDate"]),
            hashlib.sha256(image.read_bytes()).hexdigest(),
            hashlib.sha256(command.encode("utf-8")).hexdigest(),
            str(value["SessionId"]), site_key)
    except HudError:
        raise
    except Exception:  # noqa: BLE001 - process boundary emits one fixed error
        raise HudError() from None


def windows_process_terminate(pid: int, *, killer=os.kill) -> None:
    if os.name != "nt" or type(pid) is not int or pid < 1 or not callable(killer):
        raise HudError() from None
    try:
        killer(pid, signal.SIGTERM)
    except Exception:  # noqa: BLE001 - process boundary emits one fixed error
        raise HudError() from None


def windows_process_start(argv: tuple[str, ...], cwd: Path, site_key: str,
                          *, popen=subprocess.Popen):
    if (os.name != "nt" or not argv or any(not isinstance(item, str) or not item for item in argv)
            or not cwd.is_absolute() or not cwd.is_dir() or not callable(popen)):
        raise HudError() from None
    try:
        return popen(argv, cwd=cwd, env={**os.environ, "MB_DISPATCH_PLATFORM": "zcode",
            "MB_DISPATCH_SITE_KEY": site_key}, creationflags=0x08000000)
    except Exception:  # noqa: BLE001 - process boundary emits one fixed error
        raise HudError() from None


def ensure_hud_windows(recorded_stamp: str, processes: tuple[ProcessIdentity, ...],
                       argv: tuple[str, ...], cwd: Path, site_key: str, **kwargs) -> bool:
    """Production Windows wiring with identity reinspection before termination."""
    return ensure_hud(recorded_stamp, processes,
        lambda pid: windows_process_inspect(pid, site_key), windows_process_terminate,
        lambda _stamp: windows_process_start(argv, cwd, site_key), **kwargs)


def selftest(script_directory: str | Path | None = None) -> bool:
    stamp = _code_stamp(script_directory)
    return len(stamp) == 64 and not _code_drift(stamp, script_directory)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hud.py")
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status", description="Inspect one bound Windows HUD process.")
    status.add_argument("--pid", type=int, required=True)
    status.add_argument("--site-key", required=True,
        help="64-hex ZCode site key that must be present in the target command line.")
    args = parser.parse_args(argv)
    try:
        process = windows_process_inspect(args.pid, args.site_key)
        print(json.dumps({"status": "running", "pid": process.pid,
            "creation_time": process.creation_time, "image_sha256": process.image_sha256,
            "command_sha256": process.command_sha256, "session_id": process.session_id,
            "site_key": process.site_key}, sort_keys=True, separators=(",", ":")))
        return 0
    except Exception:  # noqa: BLE001 - CLI boundary emits one fixed error
        print(HUD_ERROR, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
