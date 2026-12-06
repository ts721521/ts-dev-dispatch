"""Small personal library for Codex dispatch configuration presets."""
from __future__ import annotations

import json
import os
import tempfile
import uuid
from pathlib import Path

import codex_runtime


def profiles_path() -> Path:
    return codex_runtime.codex_home() / "dispatch-presets.json"


def _reserved(profile_id: str) -> bool:
    if not isinstance(profile_id, str):
        raise codex_runtime.ConfigError("请选择有效的个人方案")
    return profile_id == "current" or profile_id.startswith("builtin:")


def _validate_record(
    raw: object,
    *,
    migrate: bool,
    include_magpie_cli: bool = False,
    strict_models: bool = True,
    cli_models: dict[str, dict] | None = None,
) -> dict:
    if not isinstance(raw, dict) or set(raw) != {"id", "name", "mode", "config"}:
        raise codex_runtime.ConfigError(
            "个人方案必须包含且仅包含 id、name、mode、config"
        )
    profile_id = raw["id"]
    if (
        not isinstance(profile_id, str)
        or len(profile_id) != 32
        or any(char not in "0123456789abcdef" for char in profile_id)
    ):
        raise codex_runtime.ConfigError(f"个人方案 id 非法: {profile_id!r}")
    name = raw["name"]
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 60:
        raise codex_runtime.ConfigError("个人方案名称须为 1–60 个字符")
    mode = raw["mode"]
    if mode not in codex_runtime.MODES:
        raise codex_runtime.ConfigError(f"个人方案模式非法: {mode!r}")
    validated_cfg = codex_runtime.validate_config(
        raw["config"],
        migrate=migrate,
        include_magpie_cli=include_magpie_cli,
        strict_models=strict_models,
        strict_efforts=(strict_models if not migrate else False),
    )
    if migrate:
        reconciled = codex_runtime.reconcile_config_efforts(
            validated_cfg,
            include_magpie_cli=include_magpie_cli,
            cli_models=cli_models,
        )
        if reconciled != validated_cfg:
            validated_cfg = codex_runtime.validate_config(
                reconciled,
                migrate=False,
                include_magpie_cli=include_magpie_cli,
                strict_models=strict_models,
                strict_efforts=False,
            )
    # `hub_dir` is machine-level (`dispatch-hub.json`), never stored inside personal presets.
    validated_cfg.pop("hub_dir", None)
    return {
        "id": profile_id,
        "name": name.strip(),
        "mode": mode,
        "config": validated_cfg,
    }


def load_profiles(
    path: Path | None = None,
    *,
    include_magpie_cli: bool = False,
    cli_models: dict[str, dict] | None = None,
) -> list[dict]:
    target = path or profiles_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise codex_runtime.ConfigError(f"无法读取个人方案库 {target}: {exc}") from exc
    except ValueError as exc:
        raise codex_runtime.ConfigError(f"个人方案库 JSON 损坏 {target}: {exc}") from exc
    if not isinstance(raw, list):
        raise codex_runtime.ConfigError("个人方案库必须是 JSON 数组")
    profiles = [
        _validate_record(
            item,
            migrate=True,
            include_magpie_cli=include_magpie_cli,
            strict_models=False,
            cli_models=cli_models,
        )
        for item in raw
    ]
    ids = [item["id"] for item in profiles]
    names = [item["name"].casefold() for item in profiles]
    if len(ids) != len(set(ids)):
        raise codex_runtime.ConfigError("个人方案库存在重复 id")
    if len(names) != len(set(names)):
        raise codex_runtime.ConfigError("个人方案库存在重名方案")
    return profiles


def _write_profiles(profiles: list[dict], path: Path | None = None) -> None:
    target = path or profiles_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            json.dump(profiles, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
            temp_name = handle.name
        os.replace(temp_name, target)
        temp_name = ""
    finally:
        if temp_name:
            try:
                Path(temp_name).unlink(missing_ok=True)
            except OSError:
                pass


def save_profile(
    name: str,
    mode: str,
    config: dict,
    profile_id: str | None = None,
    *,
    include_magpie_cli: bool = False,
) -> dict:
    profiles = load_profiles(include_magpie_cli=include_magpie_cli)
    if profile_id is not None and _reserved(profile_id):
        raise codex_runtime.ConfigError("内置方案和当前配置不能写入个人方案库")
    candidate = _validate_record(
        {
            "id": profile_id or uuid.uuid4().hex,
            "name": name,
            "mode": mode,
            "config": config,
        },
        migrate=False,
        include_magpie_cli=include_magpie_cli,
    )
    duplicate = next(
        (
            item
            for item in profiles
            if item["name"].casefold() == candidate["name"].casefold()
            and item["id"] != candidate["id"]
        ),
        None,
    )
    if duplicate:
        raise codex_runtime.ConfigError(f"个人方案名称已存在: {candidate['name']}")
    if profile_id is None:
        profiles.append(candidate)
    else:
        index = next(
            (idx for idx, item in enumerate(profiles) if item["id"] == profile_id), None
        )
        if index is None:
            raise codex_runtime.ConfigError(f"找不到个人方案: {profile_id}")
        profiles[index] = candidate
    _write_profiles(profiles)
    return candidate


def delete_profile(profile_id: str, *, include_magpie_cli: bool = False) -> None:
    if _reserved(profile_id):
        raise codex_runtime.ConfigError("内置方案和当前配置不能从个人方案库删除")
    profiles = load_profiles(include_magpie_cli=include_magpie_cli)
    remaining = [item for item in profiles if item["id"] != profile_id]
    if len(remaining) == len(profiles):
        raise codex_runtime.ConfigError(f"找不到个人方案: {profile_id}")
    _write_profiles(remaining)
