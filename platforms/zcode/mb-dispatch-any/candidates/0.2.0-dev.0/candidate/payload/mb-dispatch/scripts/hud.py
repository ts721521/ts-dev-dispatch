"""Pure HUD geometry and explicit release persistence."""

from dataclasses import dataclass

ERROR = "hud calculation failed"


def _pair(value):
    if (
        not isinstance(value, (tuple, list))
        or len(value) != 2
        or any(type(item) not in (int, float) for item in value)
    ):
        raise ValueError(ERROR)
    return float(value[0]), float(value[1])


def clamp_position(saved, screen, window):
    x, y = _pair(saved)
    width, height = _pair(screen)
    win_width, win_height = _pair(window)
    if min(width, height, win_width, win_height) < 0:
        raise ValueError(ERROR)
    return max(0.0, min(x, max(0.0, width - win_width))), max(
        0.0, min(y, max(0.0, height - win_height))
    )


@dataclass(frozen=True)
class DragState:
    position: tuple[float, float]
    released: bool = False


def motion(state, delta, screen, window):
    if not isinstance(state, DragState):
        raise TypeError(ERROR)
    dx, dy = _pair(delta)
    return DragState(
        clamp_position(
            (state.position[0] + dx, state.position[1] + dy), screen, window
        ),
        state.released,
    )


def release(state, writer):
    if not isinstance(state, DragState) or not callable(writer):
        raise TypeError(ERROR)
    if state.released:
        return state
    writer(state.position)
    return DragState(state.position, True)
