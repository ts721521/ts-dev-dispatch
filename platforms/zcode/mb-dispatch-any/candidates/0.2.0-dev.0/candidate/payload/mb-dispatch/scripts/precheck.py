"""Issue 004 capability precheck."""

from mb_dispatch_core import identity

ERROR = "precheck failed"


def require_verified(matrix, *, now=None):
    if not isinstance(matrix, identity.CapabilityMatrix):
        raise TypeError(ERROR)
    try:
        matrix.require_verified(now=now)
    except identity.CapabilityError as exc:
        raise RuntimeError(ERROR) from exc
    return True
