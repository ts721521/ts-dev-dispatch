"""Offline-safe native API boundary."""

ERROR = "native API transport unavailable"


class NativeApiError(RuntimeError):
    pass


def request(*_args: object, **_kwargs: object) -> None:
    raise NativeApiError(ERROR) from None
