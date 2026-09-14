"""Pure HUD geometry and explicit release persistence."""

from dataclasses import dataclass

ERROR = "hud calculation failed"
HUD_POSITION_KEY = "generic/hud/position"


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


def release(state, *, store):
    if not isinstance(state, DragState):
        raise TypeError(ERROR)
    if state.released:
        return state
    try:
        with store.transaction() as transaction:
            transaction.put(
                "metrics",
                HUD_POSITION_KEY,
                {
                    "x": format(state.position[0], ".17g"),
                    "y": format(state.position[1], ".17g"),
                },
            )
    except Exception as exc:
        raise RuntimeError(ERROR) from exc
    return DragState(state.position, True)
