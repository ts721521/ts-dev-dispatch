"""Read-only startup evidence; official model freshness is checked by the agent."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import codex_runtime as runtime


def inspect_models(home: Path, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    result = {"checked_at": now.isoformat(), "official_check_required": True,
              "official_sources": ["https://developers.openai.com/api/docs/models",
                                   "https://developers.openai.com/api/docs/guides/latest-model"],
              "catalog": str(home / "models_cache.json"), "warnings": [], "notes": []}
    warnings = result["warnings"]
    notes = result["notes"]
    try:
        cache = json.loads((home / "models_cache.json").read_text(encoding="utf-8"))
        fetched = datetime.fromisoformat(cache["fetched_at"].replace("Z", "+00:00"))
        age = (now - fetched).total_seconds()
        if age < 0 or age > 86400:
            warnings.append("目录时间异常或已超过 24 小时；刷新 Codex 目录后重核")
        visible = {m["slug"] for m in cache["models"]
                   if m.get("visibility") == "list"}
        result.update(catalog_fetched_at=cache["fetched_at"], visible_models=sorted(visible))
        result["unreviewed_models"] = sorted(
            visible - set(runtime.MODELS) - set(runtime.LEGACY_MODELS))
        if result["unreviewed_models"]:
            warnings.append("存在未纳入技能支持列表的型号；核实用途和兼容性，不按名称猜测升级")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as exc:
        visible = None
        warnings.append(f"无法核对 Codex 模型目录：{exc}")
    try:
        config = runtime.load_config(home / "dispatch.json")
        result["configured_models"] = {k: config[k] for k in runtime.CONFIG_KEYS}
        selected = set(result["configured_models"].values())
        selected.update(rule["model"] for roles in config["modes"].values()
                        for rule in roles.values() if rule["model"] != "auto")
        if visible is not None and selected - visible:
            warnings.append("配置型号未出现在可见目录：" + ", ".join(sorted(selected - visible)))
        if "gpt-6-sol" in selected:
            notes.append("仍配置旧 gpt-6-sol；核对是否明确固定，否则迁移标准档到 gpt-6.1-sol")
    except runtime.ConfigError as exc:
        warnings.append(str(exc))
    result["status"] = "needs-review" if warnings else "local-catalog-checked"
    return result


def require_models(home: Path, model: str) -> dict:
    """Fail closed before dispatch; the selected override must also be visible."""
    result = inspect_models(home)
    if result["status"] != "local-catalog-checked":
        raise runtime.ConfigError("model_check 拒派：" + "; ".join(result["warnings"]))
    if model not in result["visible_models"]:
        raise runtime.ConfigError(f"model_check 拒派：所选型号 {model!r} 不在可见目录")
    return result


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(json.dumps(inspect_models(runtime.codex_home()), ensure_ascii=False, indent=2))
