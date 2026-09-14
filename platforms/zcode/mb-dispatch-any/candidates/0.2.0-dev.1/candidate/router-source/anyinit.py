"""Offline-safe generic router orchestration."""

from __future__ import annotations

import argparse
import json

from mb_dispatch_core import activation, identity

ERROR = "router operation blocked"


def _layout(value):
    if (
        not isinstance(value, activation.ActivationLayout)
        or not isinstance(value.namespace, identity.ConsumerNamespace)
        or value.namespace.platform != "zcode"
        or value.namespace.consumer != "pointer"
    ):
        raise RuntimeError(ERROR)
    return value


def read_current(layout):
    """Read one identity-bound activation pointer without changing state."""

    try:
        with activation.read_activation(_layout(layout)) as binding:
            pointer = binding.pointer
            return {
                "namespace_key": pointer.namespace_key,
                "platform": pointer.platform,
                "release_id": pointer.release_id,
                "revision": pointer.revision,
                "tree_sha256": pointer.tree_sha256,
            }
    except (OSError, RuntimeError, ValueError) as exc:
        raise RuntimeError(ERROR) from exc


def status(layout):
    return {"mode": "read-only", "current": read_current(layout)}


def activate(layout, matrix, new_record, **kwargs):
    """Run only the reviewed identity-bound activation transaction."""

    if not isinstance(new_record, activation.PointerRecord):
        raise TypeError(ERROR)
    try:
        return activation.switch_pointer(_layout(layout), matrix, new_record, **kwargs)
    except (OSError, RuntimeError, ValueError) as exc:
        raise RuntimeError(ERROR) from exc


def _explicit(operation, *args, lifecycle=None, execute=False, **kwargs):
    if not execute or lifecycle is None:
        raise RuntimeError(ERROR)
    method = getattr(lifecycle, operation, None)
    if not callable(method):
        raise TypeError(ERROR)
    try:
        return method(*args, execute=True, **kwargs)
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        raise RuntimeError(ERROR) from exc


def install(*args, **kwargs):
    return _explicit("install", *args, **kwargs)


def repair(*args, **kwargs):
    return _explicit("repair", *args, **kwargs)


def bootstrap(*args, **kwargs):
    return _explicit("bootstrap", *args, **kwargs)


def register_tasks(*args, **kwargs):
    return _explicit("register_tasks", *args, **kwargs)


def process_control(*args, **kwargs):
    return _explicit("process_control", *args, **kwargs)


class _Parser(argparse.ArgumentParser):
    def error(self, _message):
        raise RuntimeError(ERROR)


def main(argv=None, *, layout=None, matrix=None, new_record=None, switch_options=None):
    parser = _Parser(add_help=False)
    parser.add_argument(
        "command",
        choices=(
            "status",
            "activate",
            "install",
            "repair",
            "bootstrap",
            "register-tasks",
            "process-control",
        ),
    )
    args = parser.parse_args(argv)
    if args.command == "status":
        if layout is None:
            print(
                json.dumps(
                    {
                        "mode": "read-only",
                        "platform": "zcode",
                        "status": "activation-layout-required",
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                )
            )
            return 1
        print(json.dumps(status(layout), sort_keys=True, separators=(",", ":")))
        return 0
    if args.command == "activate":
        activate(layout, matrix, new_record, **(switch_options or {}))
        return 0
    blocked = {
        "install": install,
        "repair": repair,
        "bootstrap": bootstrap,
        "register-tasks": register_tasks,
        "process-control": process_control,
    }
    blocked[args.command]()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
