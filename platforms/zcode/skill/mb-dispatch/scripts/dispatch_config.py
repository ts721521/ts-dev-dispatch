"""Small, portable configuration model for dispatcher modes and model order."""

from __future__ import annotations

import argparse
import copy
import json
import os
import tempfile
from pathlib import Path

SCHEMA = "mb-dispatch-config-v1"
MODES = ("tier", "flash-all", "flash-everything", "single-model")
ROLES = ("coordinator", "worker", "complex", "reviewer")


class ConfigError(ValueError):
    pass


def default_config() -> dict:
    models = [
        {
            "id": "glm-flash",
            "label": "GLM Flash",
            "provider": "z-ai",
            "model": "GLM-5.3-Flash",
            "api": "https://open.bigmodel.cn/api/anthropic",
            "reasoning_effort": "high",
            "service_tier": "standard",
            "enabled": True,
        },
        {
            "id": "glm-strong",
            "label": "GLM Strong",
            "provider": "z-ai",
            "model": "GLM-5.3",
            "api": "https://open.bigmodel.cn/api/anthropic",
            "reasoning_effort": "max",
            "service_tier": "standard",
            "enabled": True,
        },
        {
            "id": "deepseek-flash",
            "label": "DeepSeek Flash",
            "provider": "deepseek",
            "model": "deepseek-flash",
            "api": "https://api.deepseek.com/anthropic",
            "reasoning_effort": "high",
            "service_tier": "standard",
            "enabled": True,
        },
    ]
    return {
        "schema": SCHEMA,
        "active_mode": "tier",
        "models": models,
        "modes": {
            "tier": {
                "label": "按难度分配",
                "roles": {
                    "coordinator": ["glm-strong", "glm-flash"],
                    "worker": ["glm-flash", "glm-strong"],
                    "complex": ["glm-strong", "glm-flash"],
                    "reviewer": ["glm-strong", "glm-flash"],
                },
            },
            "flash-all": {
                "label": "执行全部 Flash",
                "roles": {
                    "coordinator": ["glm-strong", "glm-flash"],
                    "worker": ["glm-flash", "glm-strong"],
                    "complex": ["glm-flash", "glm-strong"],
                    "reviewer": ["glm-strong", "glm-flash"],
                },
            },
            "flash-everything": {
                "label": "全部 Flash",
                "roles": {role: ["glm-flash", "glm-strong"] for role in ROLES},
            },
            "single-model": {
                "label": "单模型",
                "roles": {role: ["glm-flash"] for role in ROLES},
            },
        },
    }


def user_path(home: str | Path | None = None) -> Path:
    root = Path(home) if home is not None else Path.home()
    return root / ".zcode" / "mb-dispatch" / "config.json"


def project_path(project_root: str | Path) -> Path:
    return Path(project_root).resolve() / ".mb-dispatch" / "zcode.json"


def _read(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ConfigError(f"cannot read configuration: {path}") from exc
    validate(data)
    return data


def load(project_root: str | Path | None = None, *, home: str | Path | None = None) -> tuple[dict, str]:
    if project_root is not None:
        project = _read(project_path(project_root))
        if project is not None:
            return project, "project"
    user = _read(user_path(home))
    if user is not None:
        return user, "user"
    return default_config(), "default"


def validate(data: object) -> None:
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise ConfigError("unsupported configuration")
    if data.get("active_mode") not in MODES:
        raise ConfigError("unknown active mode")
    models = data.get("models")
    modes = data.get("modes")
    if not isinstance(models, list) or not models or not isinstance(modes, dict):
        raise ConfigError("models and modes are required")
    model_ids: set[str] = set()
    required = {
        "id", "label", "provider", "model", "api", "reasoning_effort",
        "service_tier", "enabled",
    }
    for model in models:
        if not isinstance(model, dict) or set(model) != required:
            raise ConfigError("invalid model entry")
        values = [model[key] for key in required - {"enabled"}]
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise ConfigError("model fields cannot be empty")
        if not isinstance(model["enabled"], bool) or model["id"] in model_ids:
            raise ConfigError("duplicate or invalid model")
        model_ids.add(model["id"])
    enabled_model_ids = {model["id"] for model in models if model["enabled"]}
    if set(modes) != set(MODES):
        raise ConfigError("all built-in modes are required")
    for mode_id in MODES:
        mode = modes[mode_id]
        if not isinstance(mode, dict) or set(mode) != {"label", "roles"}:
            raise ConfigError("invalid mode")
        roles = mode["roles"]
        if not isinstance(mode["label"], str) or set(roles) != set(ROLES):
            raise ConfigError("invalid mode roles")
        for sequence in roles.values():
            if (
                not isinstance(sequence, list)
                or not sequence
                or len(sequence) != len(set(sequence))
                or any(item not in model_ids for item in sequence)
            ):
                raise ConfigError("invalid model order")
            if mode_id == data["active_mode"] and not any(
                item in enabled_model_ids for item in sequence
            ):
                raise ConfigError("each route must include an enabled model")
        if mode_id == "single-model":
            sequences = list(roles.values())
            if any(len(sequence) != 1 for sequence in sequences) or len(
                {tuple(sequence) for sequence in sequences}
            ) != 1:
                raise ConfigError("single-model must use exactly one shared model")


def save(data: dict, *, scope: str, project_root: str | Path | None = None, home: str | Path | None = None) -> Path:
    validate(data)
    if scope == "user":
        destination = user_path(home)
    elif scope == "project" and project_root is not None:
        root = Path(project_root).resolve(strict=True)
        if not root.is_dir():
            raise ConfigError("project root must be a directory")
        destination = project_path(root)
    else:
        raise ConfigError("scope must be user or project")
    destination.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    descriptor, temporary = tempfile.mkstemp(prefix=".config-", suffix=".json", dir=destination.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return destination


def resolve(data: dict, role: str, *, tier: str = "T1") -> list[dict]:
    validate(data)
    if role not in ROLES:
        raise ConfigError("unknown role")
    effective_role = "complex" if data["active_mode"] == "tier" and tier.upper() in {"T2", "T3"} and role == "worker" else role
    by_id = {model["id"]: model for model in data["models"]}
    ordered = data["modes"][data["active_mode"]]["roles"][effective_role]
    return [copy.deepcopy(by_id[model_id]) for model_id in ordered if by_id[model_id]["enabled"]]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read mb-dispatch mode configuration")
    parser.add_argument("operation", choices=("show", "resolve"))
    parser.add_argument("--project-root", type=Path)
    parser.add_argument("--role", choices=ROLES, default="worker")
    parser.add_argument("--tier", default="T1")
    args = parser.parse_args(argv)
    try:
        config, source = load(args.project_root)
        payload = {"source": source, "config": config}
        if args.operation == "resolve":
            payload = {
                "source": source,
                "mode": config["active_mode"],
                "role": args.role,
                "models": resolve(config, args.role, tier=args.tier),
            }
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        return 0
    except (ConfigError, OSError) as exc:
        print(str(exc))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
