"""Read-only local catalog audit for Codex and Magpie model catalogs."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import codex_runtime as runtime


def inspect_models(home: Path, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    config: dict | None = None
    config_error = ""
    try:
        config = runtime.load_config(home / "dispatch.json")
    except runtime.ConfigError as exc:
        config_error = str(exc)

    provider = runtime.resolve_provider(config, home)
    catalog_path, catalog_kind = runtime.resolve_catalog_path(home, provider)
    result: dict = {
        "checked_at": now.isoformat(),
        "provider": provider,
        "catalog_kind": catalog_kind,
        "official_check_required": catalog_kind == "openai",
        "official_sources": (
            [
                "https://developers.openai.com/api/docs/models",
                "https://developers.openai.com/api/docs/guides/latest-model",
            ]
            if catalog_kind == "openai"
            else []
        ),
        "catalog": str(catalog_path),
        "warnings": [],
        "notes": [],
    }
    warnings = result["warnings"]
    notes = result["notes"]
    visible: set[str] | None = None
    try:
        cache = json.loads(catalog_path.read_text(encoding="utf-8"))
        models_raw = cache.get("models") if isinstance(cache, dict) else None
        if not isinstance(models_raw, list):
            raise ValueError("models 字段必须是列表")
        if catalog_kind == "openai" and any(
            isinstance(m, dict) and runtime._is_magpie_slug(m.get("slug"))
            for m in models_raw
        ):
            catalog_kind = "magpie"
            result["catalog_kind"] = "magpie"
            result["official_check_required"] = False
            result["official_sources"] = []
        fetched_raw = cache.get("fetched_at") if isinstance(cache, dict) else None
        if catalog_kind == "openai" or (
            isinstance(fetched_raw, str) and not fetched_raw.startswith("1970-01-01")
        ):
            fetched = datetime.fromisoformat(str(cache["fetched_at"]).replace("Z", "+00:00"))
            age = (now - fetched).total_seconds()
            if catalog_kind == "openai" and (age < 0 or age > 86400):
                warnings.append("目录时间异常或已超过 24 小时；刷新 Codex 目录后重核")
            result["catalog_fetched_at"] = cache["fetched_at"]
        else:
            mtime = datetime.fromtimestamp(catalog_path.stat().st_mtime, tz=timezone.utc)
            result["catalog_fetched_at"] = mtime.isoformat()
        visible = {
            m["slug"] for m in models_raw
            if isinstance(m, dict) and isinstance(m.get("slug"), str)
            and m.get("visibility", "list") == "list"
        }
        result["visible_models"] = sorted(visible)
        known = set(runtime.MODELS) | set(runtime.LEGACY_MODELS) | set(runtime.MAGPIE_MODELS)
        if catalog_kind == "openai":
            result["unreviewed_models"] = sorted(visible - known)
            if result["unreviewed_models"]:
                notes.append("目录包含新型号，可在配置程序中查看并按需选用")
        else:
            result["unreviewed_models"] = []
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        if catalog_kind == "magpie":
            cli_entries = runtime.discover_magpie_cli_models()
            if cli_entries:
                visible = set(cli_entries)
                result["catalog"] = "magpie models codex"
                result["visible_models"] = sorted(visible)
                result["unreviewed_models"] = []
                notes.append("未找到 magpie-models.json，已从本机 Magpie CLI 读取实时目录")
            else:
                warnings.append(f"无法核对 Magpie 模型目录（请确认 Magpie 已启动并连接 Codex）：{exc}")
        else:
            warnings.append(f"无法核对 Codex 模型目录：{exc}")

    if config_error:
        warnings.append(config_error)
    elif config is not None:
        result["configured_models"] = {k: config[k] for k in runtime.CONFIG_KEYS}
        selected = set(result["configured_models"].values())
        selected.update(
            rule["model"] for roles in config["modes"].values()
            for rule in roles.values() if rule["model"] != "auto"
        )
        if visible is not None and selected - visible:
            missing = sorted(selected - visible)
            extra_hint = ""
            if catalog_kind == "magpie" and runtime.should_auto_probe_magpie_cli(home):
                cli_live = runtime.discover_magpie_cli_models()
                if any(m in cli_live for m in missing):
                    extra_hint = "（本机 Magpie 已有该型号，请点配置中心“同步并对接 Magpie”或运行 magpie codex 更新 magpie-models.json）"
            warnings.append("配置型号未出现在可见目录：" + ", ".join(missing) + extra_hint)
        if "gpt-6-sol" in selected:
            notes.append("仍配置旧 gpt-6-sol；核对是否明确固定，否则迁移标准档到 gpt-6.1-sol")
    result["status"] = "needs-review" if warnings else "local-catalog-checked"
    return result


def require_models(home: Path, model: str) -> dict:
    """Fail closed before dispatch; the selected model must be visible in active catalog."""
    result = inspect_models(home)
    if result["status"] != "local-catalog-checked":
        raise runtime.ConfigError("model_check 拒派：" + "; ".join(result["warnings"]))
    if model not in result["visible_models"]:
        raise runtime.ConfigError(f"model_check 拒派：所选型号 {model!r} 不在可见目录")
    return result


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(json.dumps(inspect_models(runtime.codex_home()), ensure_ascii=False, indent=2))
