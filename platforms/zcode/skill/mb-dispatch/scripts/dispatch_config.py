"""Global dispatcher roles and routes backed by ZCode's live model catalog."""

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
MODEL_FIELDS = {
    "id", "label", "provider", "provider_label", "model",
    "reasoning_effort", "service_tier", "enabled",
}
DEFAULT_ROLE_PROMPTS = {
    "coordinator": "把目标拆成最少工作项，明确角色、边界、依赖和验收；只并行真正独立的工作，不写生产代码。",
    "worker": "只在 ownership 范围内完成满足 acceptance 的最小实现和验证，不增加无需求支持的抽象或门禁。",
    "complex": "遵守 worker 边界，处理跨模块、迁移或关键黑盒；逆向只做到足以决定当前实现。",
    "reviewer": "独立审查本次差异和验证证据；先查功能与回归，只报告有证据的问题，不修改代码。",
}


class ConfigError(ValueError):
    pass


def _is_flash_model(model: dict) -> bool:
    return any(
        "flash" in str(model.get(field, "")).casefold()
        for field in ("label", "model")
    )


def user_path(home: str | Path | None = None) -> Path:
    root = Path(home) if home is not None else Path.home()
    return root / ".zcode" / "mb-dispatch" / "config.json"


def zcode_path(home: str | Path | None = None) -> Path:
    root = Path(home) if home is not None else Path.home()
    return root / ".zcode" / "v2" / "config.json"


def project_path(project_root: str | Path) -> Path:
    """Legacy location retained for callers; runtime never reads or writes it."""
    return Path(project_root).resolve() / ".mb-dispatch" / "zcode.json"


def _safe_text(value: object, fallback: str) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else fallback


def read_zcode_models(home: str | Path | None = None) -> list[dict]:
    """Project only non-sensitive provider/model identity from ZCode v2 config."""
    path = zcode_path(home)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ConfigError(f"cannot read ZCode model catalog: {path}") from exc
    providers = raw.get("provider") if isinstance(raw, dict) else None
    if not isinstance(providers, dict):
        raise ConfigError("ZCode model catalog has no provider map")

    result: list[dict] = []
    for provider_key, provider in providers.items():
        if not isinstance(provider_key, str) or not provider_key.strip() or not isinstance(provider, dict):
            continue
        if provider.get("enabled") is False or provider.get("systemDisabledReason"):
            continue
        models = provider.get("models")
        if not isinstance(models, dict):
            continue
        zcode = provider.get("zcode")
        deleted_raw = zcode.get("deletedModels", []) if isinstance(zcode, dict) else []
        deleted = {item for item in deleted_raw if isinstance(item, str)} if isinstance(deleted_raw, list) else set()
        provider_label = _safe_text(provider.get("name"), provider_key)
        for model_key, model in models.items():
            if (
                not isinstance(model_key, str)
                or not model_key.strip()
                or model_key in deleted
                or not isinstance(model, dict)
                or model.get("enabled") is False
                or model.get("systemDisabledReason")
            ):
                continue
            model_label = _safe_text(model.get("name"), model_key)
            result.append({
                "id": f"{provider_key}::{model_key}",
                "label": f"{model_label} · {provider_label}",
                "provider": provider_key,
                "provider_label": provider_label,
                "model": model_key,
                "reasoning_effort": "high",
                "service_tier": "standard",
                "enabled": True,
            })
    if not result:
        raise ConfigError("ZCode model catalog has no enabled models")
    return result


def _pick_defaults(models: list[dict]) -> tuple[str, str]:
    flash = next((m["id"] for m in models if _is_flash_model(m)), models[0]["id"])
    strong = next((m["id"] for m in models if not _is_flash_model(m)), flash)
    return flash, strong


def default_config(models: list[dict] | None = None) -> dict:
    catalog = copy.deepcopy(models) if models is not None else [
        {
            "id": "z-ai::GLM-5.3-Flash", "label": "GLM Flash", "provider": "z-ai",
            "provider_label": "ZCode", "model": "GLM-5.3-Flash",
            "reasoning_effort": "high", "service_tier": "standard", "enabled": True,
        },
        {
            "id": "z-ai::GLM-5.3", "label": "GLM Strong", "provider": "z-ai",
            "provider_label": "ZCode", "model": "GLM-5.3",
            "reasoning_effort": "high", "service_tier": "standard", "enabled": True,
        },
        {
            "id": "deepseek::deepseek-flash", "label": "DeepSeek Flash", "provider": "deepseek",
            "provider_label": "ZCode", "model": "deepseek-flash",
            "reasoning_effort": "high", "service_tier": "standard", "enabled": True,
        },
    ]
    flash, strong = _pick_defaults(catalog)
    strong_first = list(dict.fromkeys((strong, flash)))
    flash_first = list(dict.fromkeys((flash, strong)))
    return {
        "schema": SCHEMA,
        "active_mode": "tier",
        "role_prompts": copy.deepcopy(DEFAULT_ROLE_PROMPTS),
        "models": catalog,
        "modes": {
            "tier": {"label": "按难度分配", "roles": {
                "coordinator": list(strong_first), "worker": list(flash_first),
                "complex": list(strong_first), "reviewer": list(strong_first),
            }},
            "flash-all": {"label": "执行全部 Flash", "roles": {
                "coordinator": list(strong_first), "worker": list(flash_first),
                "complex": list(flash_first), "reviewer": list(strong_first),
            }},
            "flash-everything": {"label": "全部 Flash", "roles": {role: list(flash_first) for role in ROLES}},
            "single-model": {"label": "单模型", "roles": {role: [flash] for role in ROLES}},
        },
    }


def _read_saved(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ConfigError(f"cannot read configuration: {path}") from exc
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise ConfigError("unsupported configuration")
    return data


def _legacy_id_map(saved: dict, catalog: list[dict]) -> dict[str, str]:
    by_pair = {(m["provider"].casefold(), m["model"].casefold()): m["id"] for m in catalog}
    by_model: dict[str, list[str]] = {}
    for model in catalog:
        by_model.setdefault(model["model"].casefold(), []).append(model["id"])
    mapped: dict[str, str] = {model["id"]: model["id"] for model in catalog}
    for old in saved.get("models", []) if isinstance(saved.get("models"), list) else []:
        if not isinstance(old, dict) or not isinstance(old.get("id"), str):
            continue
        provider = old.get("provider")
        model = old.get("model")
        if not isinstance(model, str):
            continue
        target = by_pair.get((provider.casefold(), model.casefold())) if isinstance(provider, str) else None
        if target is None:
            candidates = by_model.get(model.casefold(), [])
            target = candidates[0] if candidates else None
        if target:
            mapped[old["id"]] = target
    return mapped


def align_config(
    saved: dict | None, catalog: list[dict], *, strict_routes: bool = False,
    allow_stale: bool = False, route_errors: list[str] | None = None,
) -> dict:
    base = default_config(catalog)
    if saved is None:
        return base
    mapping = _legacy_id_map(saved, catalog)
    current_ids = {model["id"] for model in catalog}
    prompts = saved.get("role_prompts")
    if isinstance(prompts, dict):
        for role in ROLES:
            value = prompts.get(role)
            if isinstance(value, str) and value.strip():
                base["role_prompts"][role] = value
    if saved.get("active_mode") in MODES:
        base["active_mode"] = saved["active_mode"]
    saved_modes = saved.get("modes")
    if isinstance(saved_modes, dict):
        for mode_id in MODES:
            mode = saved_modes.get(mode_id)
            roles = mode.get("roles") if isinstance(mode, dict) else None
            if not isinstance(roles, dict):
                continue
            for role in ROLES:
                sequence = roles.get(role)
                if not isinstance(sequence, list):
                    continue
                resolved: list[str] = []
                stale_items: list[str] = []
                for item in sequence:
                    target = (
                        item if strict_routes and item in current_ids
                        else None if strict_routes
                        else mapping.get(item)
                    )
                    if target in current_ids and target not in resolved:
                        resolved.append(target)
                    elif isinstance(item, str):
                        stale_items.append(item)
                    else:
                        stale_items.append("<invalid>")
                if stale_items or not resolved:
                    unavailable = ", ".join(stale_items or ["<empty>"])
                    message = (
                        f"已保存的 {mode_id}/{role} 路线包含不可用的 ZCode 模型 "
                        f"{unavailable}；请打开全局配置页面重新选择并保存"
                    )
                    if not allow_stale:
                        raise ConfigError(message)
                    if route_errors is not None:
                        route_errors.append(f"{mode_id}/{role}: {unavailable}")
                if resolved:
                    base["modes"][mode_id]["roles"][role] = resolved
                else:
                    base["modes"][mode_id]["roles"][role] = []
    if base["active_mode"] == "single-model":
        coordinator = base["modes"]["single-model"]["roles"]["coordinator"]
        if coordinator:
            base["modes"]["single-model"]["roles"] = {
                role: [coordinator[0]] for role in ROLES
            }
    single_sequence = base["modes"]["single-model"]["roles"]["coordinator"]
    model_by_id = {model["id"]: model for model in catalog}
    if (
        allow_stale and single_sequence
        and not _is_flash_model(model_by_id.get(single_sequence[0], {}))
        and route_errors is not None
    ):
        route_errors.append("single-model: D · 纯 Flash 模式只能选择名称包含 Flash 的模型")
    if not allow_stale:
        validate(base)
    return base


def load(project_root: str | Path | None = None, *, home: str | Path | None = None) -> tuple[dict, str]:
    """Load the one global config; project_root is deprecated and ignored."""
    del project_root
    catalog = read_zcode_models(home)
    saved = _read_saved(user_path(home))
    return align_config(saved, catalog), "user" if saved is not None else "default"


def load_for_control(*, home: str | Path | None = None) -> tuple[dict, str, list[str]]:
    """Load editable state while exposing, never replacing, stale saved routes."""
    catalog = read_zcode_models(home)
    saved = _read_saved(user_path(home))
    errors: list[str] = []
    config = align_config(saved, catalog, allow_stale=True, route_errors=errors)
    return config, "user" if saved is not None else "default", errors


def validate(data: object) -> None:
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise ConfigError("unsupported configuration")
    if data.get("active_mode") not in MODES:
        raise ConfigError("unknown active mode")
    models, modes = data.get("models"), data.get("modes")
    if not isinstance(models, list) or not models or not isinstance(modes, dict):
        raise ConfigError("models and modes are required")
    role_prompts = data.get("role_prompts")
    if not isinstance(role_prompts, dict) or set(role_prompts) != set(ROLES) or any(
        not isinstance(value, str) or not value.strip() for value in role_prompts.values()
    ):
        raise ConfigError("invalid role prompts")
    model_ids: set[str] = set()
    flash_ids: set[str] = set()
    for model in models:
        if not isinstance(model, dict) or set(model) != MODEL_FIELDS:
            raise ConfigError("invalid model entry")
        if any(not isinstance(model[key], str) or not model[key].strip() for key in MODEL_FIELDS - {"enabled"}):
            raise ConfigError("model fields cannot be empty")
        if model["enabled"] is not True or model["id"] in model_ids:
            raise ConfigError("duplicate or unavailable model")
        model_ids.add(model["id"])
        if _is_flash_model(model):
            flash_ids.add(model["id"])
    if set(modes) != set(MODES):
        raise ConfigError("all built-in modes are required")
    for mode_id in MODES:
        mode = modes[mode_id]
        if not isinstance(mode, dict) or set(mode) != {"label", "roles"} or not isinstance(mode["label"], str):
            raise ConfigError("invalid mode")
        roles = mode["roles"]
        if not isinstance(roles, dict) or set(roles) != set(ROLES):
            raise ConfigError("invalid mode roles")
        for sequence in roles.values():
            if not isinstance(sequence, list) or not sequence or len(sequence) != len(set(sequence)) or any(item not in model_ids for item in sequence):
                raise ConfigError("invalid model order")
        if mode_id == "single-model":
            sequences = list(roles.values())
            if any(len(sequence) != 1 for sequence in sequences) or len({tuple(sequence) for sequence in sequences}) != 1:
                raise ConfigError("single-model must use exactly one shared model")
            if sequences[0][0] not in flash_ids:
                raise ConfigError("D · 纯 Flash 模式只能选择名称包含 Flash 的模型")


def save(
    data: dict, *, scope: str = "user", project_root: str | Path | None = None,
    home: str | Path | None = None,
) -> Path:
    """Persist only global routing choices; project scope is intentionally rejected."""
    del project_root
    if scope != "user":
        raise ConfigError("only global configuration is supported")
    safe = align_config(data, read_zcode_models(home), strict_routes=True)
    destination = user_path(home)
    destination.parent.mkdir(parents=True, exist_ok=True)
    persisted = {
        "schema": SCHEMA,
        "active_mode": safe["active_mode"],
        "role_prompts": safe["role_prompts"],
        "modes": safe["modes"],
    }
    raw = json.dumps(persisted, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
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


def resolve(data: dict, role: str) -> list[dict]:
    validate(data)
    if role not in ROLES:
        raise ConfigError("unknown role")
    by_id = {model["id"]: model for model in data["models"]}
    return [copy.deepcopy(by_id[model_id]) for model_id in data["modes"][data["active_mode"]]["roles"][role]]


def resolve_prompt(data: dict, role: str) -> str:
    validate(data)
    if role not in ROLES:
        raise ConfigError("unknown role")
    return data["role_prompts"][role]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read global mb-dispatch mode configuration")
    parser.add_argument("operation", choices=("show", "resolve"))
    parser.add_argument("--project-root", type=Path, help="deprecated compatibility option; ignored")
    parser.add_argument("--role", choices=ROLES, default="worker")
    args = parser.parse_args(argv)
    try:
        config, source = load(args.project_root)
        payload = {"source": source, "config": config}
        if args.operation == "resolve":
            payload = {"source": source, "mode": config["active_mode"], "role": args.role, "models": resolve(config, args.role)}
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        return 0
    except (ConfigError, OSError) as exc:
        print(str(exc))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
