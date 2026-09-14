"""Native HUD lifecycle and position preferences."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import spawn

HUD_ERROR = "HUD operation failed"
HUD_POSITION_KEY = "native/hud/position"
_LOCAL_STAMP_FILES = ("hud.py", "huddata.py", "quota_state.py", "spawn.py")


class HudError(RuntimeError):
    def __init__(self) -> None:
        super().__init__(HUD_ERROR)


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


def _kill_hud_procs(
    process_ids: tuple[int, ...], terminate: Callable[[int], None]
) -> None:
    if (
        not isinstance(process_ids, tuple)
        or not callable(terminate)
        or any(
            type(process_id) is not int or process_id < 1 for process_id in process_ids
        )
    ):
        raise HudError() from None
    for process_id in process_ids:
        terminate(process_id)


def ensure_hud(
    recorded_stamp: str,
    process_ids: tuple[int, ...],
    terminate: Callable[[int], None],
    start: Callable[[str], None],
    *,
    script_directory: str | Path | None = None,
) -> bool:
    """Bounce only on code drift; process control is supplied by the caller."""
    if not callable(start):
        raise HudError() from None
    stamp = _code_stamp(script_directory)
    if isinstance(recorded_stamp, str) and recorded_stamp == stamp:
        return False
    _kill_hud_procs(process_ids, terminate)
    start(stamp)
    return True


def selftest(script_directory: str | Path | None = None) -> bool:
    stamp = _code_stamp(script_directory)
    return len(stamp) == 64 and not _code_drift(stamp, script_directory)
