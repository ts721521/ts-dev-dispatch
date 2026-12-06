"""Local, global Codex & Magpie schemes: editing is separate from applying."""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import tempfile
import threading
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import codex_runtime
import config_profiles
import desktop_sync
import dispatch_mode
import dispatch_telemetry

MODE_LABELS = {
    "tier": "A · 阶梯精研",
    "flash-all": "B · 黄金三角（默认·快工·主力协调·深审）",
    "flash-everything": "C · 极速试验（全快跑·可升级）",
    "single-model": "D · 固定单模型（可选异构审查）",
}
MODE_DESCRIPTIONS = {
    "tier": "协调与主力写码用主力模型、简单用快速模型、复杂与高难审查用强模型。",
    "flash-all": "精准落位「fast 干活 + coding-main 协调统筹 + coding-deep 全量严审」，兼顾高速度与强把关。",
    "flash-everything": "协调、执行与独立审查均优先快速模型，适合低风险批量杂活；确诊能力不足再手动升档。",
    "single-model": "默认全角色统一锁定所选单模型，仍支持在下方单独指定跨家族强审查模型。",
}
ROLE_LABELS = {
    "coordinator": "协调（仅纯命令行主窗口）",
    "worker": "执行",
    "complex": "复杂任务",
    "reviewer": "独立审查",
}
TIER_LABELS = {"T0": "简单", "T1": "普通", "T2": "较难", "T3": "复杂"}


QUICK_SCENES = [
    {
        "id": "daily-golden",
        "title": "日常开发首选：黄金三角",
        "desc": "B 阵型 + Magpie 三分组（fast 干活 · main 协调 · deep 全审）",
        "mode": "flash-all",
        "combo_id": "magpie-triangle",
    },
    {
        "id": "hard-t3-direct",
        "title": "疑难多模块：T3 免试错版",
        "desc": "B 阵型 + T3 直派 coding-main，日常小改仍走 fast",
        "mode": "flash-all",
        "combo_id": "magpie-triangle-t3main",
    },
    {
        "id": "cross-family",
        "title": "关键核心代码：跨家族防盲区",
        "desc": "B 阵型 + Composer/DeepSeek 写码 + GPT-6.2 异构盲审",
        "mode": "flash-all",
        "combo_id": "cross-claude-gpt",
    },
    {
        "id": "high-throughput",
        "title": "批量高吞吐：DeepSeek+Kimi",
        "desc": "B 阵型 + DeepSeek 快跑 + Kimi 统筹 + GPT-6.2 严审",
        "mode": "flash-all",
        "combo_id": "cn-speed-deep-guard",
    },
    {
        "id": "big-repo-500k",
        "title": "超大仓库重构：500K 长窗统筹",
        "desc": "A 阶梯阵型 + Grok 4.7@500K 统筹 + GPT-6.2 审",
        "mode": "tier",
        "combo_id": "million-context",
    },
]


def _asset_file(name: str) -> Path | None:
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / name)
    here = Path(__file__).resolve().parent
    candidates.append(here / "assets" / name)
    candidates.append(here.parent / "assets" / name)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _asset_template() -> Path:
    found = _asset_file("config_ui.html")
    if found is not None:
        return found
    return Path(__file__).resolve().parent.parent / "assets/config_ui.html"


TEMPLATE = _asset_template()


def codex_skills_root() -> Path:
    configured = os.environ.get("CODEX_SKILLS_ROOT")
    logical = Path(configured).expanduser() if configured else Path.home() / ".agents"
    # Resolve ~/.agents/skills -> ~/.codex/skills so status/install share desktop_sync roots.
    try:
        _, eff, _ = desktop_sync._resolve_sync_roots(codex_root=logical)
        return eff
    except Exception:
        return logical


def _bundled_release_dir() -> Path | None:
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "bundled_release")
    candidates.append(Path(__file__).resolve().parent / "bundled_release")
    for folder in candidates:
        if (folder / "release-info.json").is_file() and (folder / "ts-dev-dispatch.zip").is_file():
            return folder
    return None


def skill_install_status() -> dict:
    root = codex_skills_root()
    target = root / "skills" / "ts-dev-dispatch"
    installed_version = None
    try:
        installed_version = desktop_sync._detect_installed_version(root)
    except OSError:
        installed_version = None
    installed_tree = None
    try:
        man_data = json.loads((target / "MANIFEST.json").read_text(encoding="utf-8"))
        if isinstance(man_data, dict) and isinstance(man_data.get("tree_sha256"), str):
            installed_tree = man_data["tree_sha256"].strip() or None
    except (OSError, UnicodeDecodeError, ValueError, TypeError):
        pass

    bundled_dir = _bundled_release_dir()
    bundled_version = None
    bundled_tree = None
    can_install = False
    if bundled_dir is not None:
        try:
            info = json.loads((bundled_dir / "release-info.json").read_text(encoding="utf-8"))
            if isinstance(info, dict):
                if isinstance(info.get("version"), str):
                    bundled_version = info["version"].strip() or None
                if isinstance(info.get("tree_sha256"), str):
                    bundled_tree = info["tree_sha256"].strip() or None
                can_install = bool(info.get("sha256"))
        except (OSError, UnicodeDecodeError, ValueError, TypeError):
            can_install = False

    installed_newer = False
    if installed_version and bundled_version:
        try:
            installed_newer = desktop_sync.version_sort_key(installed_version) > desktop_sync.version_sort_key(
                bundled_version
            )
        except ValueError:
            installed_newer = False

    try:
        active_healthy = (
            desktop_sync._active_skill_is_healthy(root, installed_version)
            if (installed_version and (target / "MANIFEST.json").exists())
            else True
        )
    except OSError:
        active_healthy = False
    up_to_date = bool(
        installed_version
        and bundled_version
        and installed_version == bundled_version
        and active_healthy
        and (not bundled_tree or installed_tree == bundled_tree)
    )
    return {
        "codex_root": str(root),
        "target_dir": str(target),
        "installed_version": installed_version,
        "bundled_version": bundled_version,
        "installed_newer": installed_newer,
        "can_install": bool(can_install and not installed_newer),
        "up_to_date": up_to_date,
    }


def install_bundled_skill() -> dict:
    bundled_dir = _bundled_release_dir()
    if bundled_dir is None:
        raise ValueError("当前运行形态未内置技能离线安装包；请使用发布的绿色配置程序执行一键安装")
    info = json.loads((bundled_dir / "release-info.json").read_text(encoding="utf-8"))
    if not isinstance(info, dict):
        raise ValueError("内置技能发布信息格式无效")
    bundled_ver = str(info.get("version") or "")
    root = codex_skills_root()
    cur_ver = desktop_sync._detect_installed_version(root, strict_io=True)
    if cur_ver and bundled_ver:
        if desktop_sync._version_compare_key(cur_ver) > desktop_sync._version_compare_key(bundled_ver):
            raise ValueError(
                f"本机已安装更高版本技能 v{cur_ver}（当前打开窗口内置 v{bundled_ver}）；"
                "请从桌面打开最新版配置程序，或使用 codex_generic_deploy.py rollback 执行受控回滚"
            )
    archive = bundled_dir / "ts-dev-dispatch.zip"
    sha256 = str(info.get("sha256") or "")
    if not sha256:
        raise ValueError("内置技能包缺少完整性校验摘要")
    codex_generic_deploy, _ = desktop_sync._load_trusted_deploy_modules()
    is_frozen = bool(getattr(sys, "frozen", False))
    desk = desktop_sync.resolve_desktop_dir(codex_root=root)
    exe_sha = None
    if is_frozen and desk is not None:
        self_exe = Path(sys.executable)
        if self_exe.is_file() and not desktop_sync._is_link(self_exe):
            exe_sha = desktop_sync._sha256_file(self_exe)
    try:
        return codex_generic_deploy.install(
            archive,
            sha256,
            root,
            expected_version=bundled_ver or None,
            exe_sha256=exe_sha,
            sync_desktop=desk is not None,
            require_desktop=is_frozen and desk is not None,
            desktop_dir=desk,
            forbid_downgrade=True,
        )
    except codex_generic_deploy.DeploymentError as exc:
        raise ValueError(str(exc)) from exc


def builtin_profiles() -> list[dict]:
    return [
        {
            "id": "builtin:" + mode,
            "name": MODE_LABELS[mode],
            "mode": mode,
            "config": codex_runtime.validate_config({}),
            "builtin": True,
        }
        for mode in codex_runtime.MODES
    ]


def _normalized(
    config: dict, *, include_magpie_cli: bool = False, strict_models: bool = True
) -> dict:
    result = codex_runtime.validate_config(
        config, include_magpie_cli=include_magpie_cli, strict_models=strict_models
    )
    result.pop("hub_dir", None)
    result["modes"] = {
        mode: {
            role: {
                key: value for key, value in rule.items()
                if (key != "prompt" and value != "auto")
                or (
                    key == "prompt"
                    and value.strip()
                    and value != codex_runtime.DEFAULT_ROLE_PROMPTS[role]
                )
            }
            for role, rule in roles.items()
        }
        for mode, roles in result["modes"].items()
    }
    result["modes"] = {
        mode: {r: rule for r, rule in roles.items() if rule}
        for mode, roles in result["modes"].items()
    }
    result["modes"] = {mode: roles for mode, roles in result["modes"].items() if roles}
    return result


def _version_string() -> str:
    meipass = getattr(sys, "_MEIPASS", None)
    candidates = []
    if meipass:
        candidates.append(Path(meipass) / "RELEASE.json")
    candidates.append(Path(__file__).resolve().parents[3] / "RELEASE.json")
    for rel in candidates:
        try:
            rel_obj = json.loads(rel.read_text(encoding="utf-8"))
            if isinstance(rel_obj, dict) and isinstance(rel_obj.get("version"), str) and rel_obj["version"].strip():
                return rel_obj["version"].strip()
        except (OSError, UnicodeDecodeError, ValueError, KeyError, IndexError, TypeError):
            continue
    bundled = _bundled_release_dir()
    if bundled is not None:
        try:
            b_obj = json.loads((bundled / "release-info.json").read_text(encoding="utf-8"))
            if isinstance(b_obj, dict) and isinstance(b_obj.get("version"), str) and b_obj["version"].strip():
                return b_obj["version"].strip()
        except (OSError, UnicodeDecodeError, ValueError, KeyError, TypeError):
            pass
    return "开发版"


def _local_state(*, include_magpie_cli: bool | None = None, force_cli_refresh: bool = False) -> dict:
    use_cli = (
        codex_runtime.should_auto_probe_magpie_cli()
        if include_magpie_cli is None
        else include_magpie_cli
    )
    cli_probe = (
        codex_runtime.probe_magpie_cli(force_refresh=force_cli_refresh)
        if use_cli
        else {"installed": False, "gateway_url": "", "codex_connected": False, "codex_model": "", "models": {}}
    )
    cli_models = cli_probe["models"]
    raw_cat = codex_runtime.catalog_model_map(
        include_magpie_cli=use_cli,
        cli_models=cli_models,
    )
    disk_cat = codex_runtime.catalog_model_map(include_magpie_cli=False)
    raw_loaded = codex_runtime.load_config(strict_models=False)
    eff_val_prov = codex_runtime._effective_validation_provider(raw_loaded)
    reconciled = codex_runtime.reconcile_config_efforts(
        raw_loaded,
        include_magpie_cli=use_cli,
        cli_models=cli_models,
        catalog=raw_cat if eff_val_prov is None else None,
    )
    config = (
        codex_runtime.validate_config(
            reconciled,
            include_magpie_cli=use_cli,
            strict_models=False,
            strict_efforts=False,
        )
        if reconciled != raw_loaded
        else raw_loaded
    )
    saved = dispatch_mode.load_mode()
    profiles = builtin_profiles() + config_profiles.load_profiles(
        include_magpie_cli=use_cli, cli_models=cli_models
    )
    requested = (
        saved["note"].removeprefix("profile:")
        if saved["note"].startswith("profile:")
        else ""
    )
    matches = [
        p for p in profiles
        if p["mode"] == saved["mode"]
        and _normalized(p["config"], include_magpie_cli=use_cli, strict_models=False)
        == _normalized(config, include_magpie_cli=use_cli, strict_models=False)
    ]
    active = next(
        (p for p in matches if p["id"] == requested),
        matches[0] if matches else None,
    )
    model_catalog = codex_runtime.available_model_catalog(
        include_magpie_cli=use_cli,
        cli_models=cli_models,
    )
    models = [item["id"] for item in model_catalog]
    toml_info = codex_runtime.read_codex_toml_routing()
    eff_provider = codex_runtime.resolve_provider(config)
    explicit_prov = config.get("provider", "auto")
    cat_path, cat_kind = codex_runtime.resolve_catalog_path(
        provider=explicit_prov if explicit_prov != "auto" else None
    )
    magpie_codex_connected = bool(
        (toml_info["model_provider"] == "magpie" or toml_info["local_gateway"])
        and cat_path.is_file()
    )
    combos = codex_runtime.build_model_combos(catalog=raw_cat)
    matched_combo = codex_runtime.match_active_combo(config, saved["mode"], combos=combos)
    active_routes = []
    for role, tier, rlabel in (
        ("coordinator", "T1", "命令行协调（宿主内=当前主对话）"),
        ("worker", "T1", "日常干活"),
        ("complex", "T3", "复杂攻坚"),
        ("reviewer", "T1", "独立盲审"),
    ):
        rmodel, _, reffort = codex_runtime.role_route(
            role,
            saved["mode"],
            tier,
            config=config,
            include_magpie_cli=use_cli,
            strict_models=False,
            cli_models=cli_models,
        )
        active_routes.append({"role": role, "label": rlabel, "model": rmodel, "reasoning": reffort})
    active_preview_rows = preview(
        config,
        saved["mode"],
        include_magpie_cli=use_cli,
        strict_models=False,
        cli_models=cli_models,
    )["rows"]
    return {
        "active": {
            "id": active["id"] if active else "current",
            "name": active["name"] if active else "我的当前配置",
            "mode": saved["mode"],
            "mode_label": MODE_LABELS.get(saved["mode"], saved["mode"]),
            "combo_id": matched_combo["id"] if matched_combo else "custom",
            "combo_name": matched_combo["name"] if matched_combo else "自定义模型搭配",
            "since": saved.get("since", ""),
            "active_routes": active_routes,
            "preview_rows": active_preview_rows,
            "config": config,
        },
        "profiles": profiles,
        "models": models,
        "model_catalog": model_catalog,
        "presets": {
            "magpie": codex_runtime.default_slot_models("magpie", catalog=raw_cat),
            "openai": codex_runtime.default_slot_models("openai"),
        },
        "combos": combos,
        "quick_scenes": QUICK_SCENES,
        "channel": {
            "configured_provider": explicit_prov,
            "toml_provider": toml_info["model_provider"],
            "effective_provider": eff_provider,
            "magpie_active": codex_runtime.is_magpie_active(
                provider=explicit_prov if explicit_prov != "auto" else None
            ),
            "catalog_kind": cat_kind,
            "catalog_path": str(cat_path),
            "catalog_exists": cat_path.is_file(),
            "catalog_disk_count": len(disk_cat),
            "discovered_count": len(raw_cat),
            "magpie_cli_installed": bool(cli_probe["installed"]),
            "magpie_cli_models_count": len(cli_probe["models"]),
            "magpie_codex_connected": magpie_codex_connected,
            "magpie_gateway_url": codex_runtime._sanitize_gateway_url(
                cli_probe["gateway_url"] or toml_info.get("gateway_url") or ""
            ),
        },
        "orchestration": {
            "auto_review": codex_runtime.auto_review_enabled(config),
            "default_gate_profile": codex_runtime.default_gate_profile(config),
        },
        "skill_install": skill_install_status(),
        "efforts": codex_runtime.EFFORTS,
        "modes": MODE_LABELS,
        "descriptions": MODE_DESCRIPTIONS,
        "roles": ROLE_LABELS,
        "prompts": codex_runtime.DEFAULT_ROLE_PROMPTS,
        "version": _version_string(),
        "config_path": str(codex_runtime.config_path()),
    }


def _attach_deferred_external_state(base: dict, *, tele_scope: str = "lan") -> dict:
    """Fast local-only placeholder for `GET /?desktop=1` so initial window open never blocks on SMB."""
    inst_ver = base["skill_install"].get("installed_version")
    base["deferred_external"] = True
    base["desktop_sync"] = {
        "installed_version": inst_ver,
        "desktop_kind": "macos_command" if sys.platform == "darwin" else "windows_exe",
        "desktop_dir": None,
        "desktop_app": None,
        "desktop_synced": False,
        "desktop_verified": False,
        "hub_latest_version": None,
        "skill_update_available": False,
        "can_sync_or_upgrade": False,
    }
    base["telemetry"] = {
        "ok": True,
        "loading": True,
        "scope_requested": tele_scope,
        "scope_effective": "local",
        "hub_dir": None,
        "hub_connected": False,
        "days": 30,
        "totals": {
            "events": 0,
            "runs": 0,
            "completed_runs": 0,
            "failed_runs": 0,
            "ok_rate": None,
            "merged_tasks": 0,
            "first_pass_merges": 0,
            "accept_reviews": 0,
            "rework_reviews": 0,
            "review_accept_rate": None,
            "review_round_accept_rate": None,
            "avg_duration_sec": None,
            "total_input_tokens": 0,
            "total_output_tokens": 0,
            "machines_count": 0,
            "projects_count": 0,
            "machines": [],
            "projects": [],
        },
        "by_model": [],
        "by_combo": [],
        "gate_hotspots": [],
        "pain_points": [],
        "recent_failures": [],
    }
    return base


def _attach_external_state(base: dict, *, tele_scope: str = "lan") -> dict:
    """Populate LAN/Desktop status outside `config_lock` so SMB latency never blocks UI mutations."""
    cfg = base["active"]["config"]
    inst_ver = base["skill_install"].get("installed_version")
    base["desktop_sync"] = _safe_desktop_status(inst_ver, cfg)
    base["telemetry"] = _safe_telemetry_summary(tele_scope, cfg)
    return base


def state(*, include_magpie_cli: bool = False, tele_scope: str = "lan") -> dict:
    return _attach_external_state(_local_state(include_magpie_cli=include_magpie_cli), tele_scope=tele_scope)


def _safe_desktop_status(installed_version: str | None, config: dict) -> dict:
    try:
        return desktop_sync.check_status(
            installed_version,
            codex_root=codex_skills_root(),
            cfg=config,
        )
    except Exception as exc:  # noqa: BLE001
        return {
            "installed_version": installed_version,
            "desktop_kind": "macos_command" if sys.platform == "darwin" else "windows_exe",
            "desktop_dir": None,
            "desktop_app": None,
            "desktop_synced": False,
            "desktop_verified": False,
            "hub_latest_version": None,
            "skill_update_available": False,
            "can_sync_or_upgrade": False,
            "error": dispatch_telemetry.redact_text(exc, max_len=120) or "桌面状态检查失败",
        }


def _safe_telemetry_summary(scope: str, config: dict, *, days: int = 30) -> dict:
    eff_scope = scope if scope in ("lan", "local") else "lan"
    try:
        eff_home, _, _ = desktop_sync._resolve_sync_roots(None, codex_skills_root())
        return dispatch_telemetry.summarize_telemetry(
            scope=eff_scope, days=days, home=eff_home, cfg=config
        )
    except Exception as exc:  # noqa: BLE001
        err_msg = dispatch_telemetry.redact_text(exc, max_len=120) or "统计账本读取失败"
        return {
            "ok": False,
            "scope_requested": eff_scope,
            "scope_effective": "local",
            "hub_dir": None,
            "hub_connected": False,
            "days": days,
            "totals": {
                "events": 0,
                "runs": 0,
                "completed_runs": 0,
                "failed_runs": 0,
                "ok_rate": None,
                "merged_tasks": 0,
                "first_pass_merges": 0,
                "accept_reviews": 0,
                "rework_reviews": 0,
                "review_accept_rate": None,
                "review_round_accept_rate": None,
                "avg_duration_sec": None,
                "total_input_tokens": 0,
                "total_output_tokens": 0,
                "machines_count": 0,
                "projects_count": 0,
                "machines": [],
                "projects": [],
            },
            "by_model": [],
            "by_combo": [],
            "gate_hotspots": [],
            "pain_points": [],
            "recent_failures": [],
            "error": err_msg,
        }


def _clean_channel_switch_overrides(raw_cfg: object, *, include_magpie_cli: bool) -> object:
    """Clear previous-provider role model overrides when switching between OpenAI and Magpie channels."""
    if not isinstance(raw_cfg, dict) or not isinstance(raw_cfg.get("modes"), dict):
        return raw_cfg
    target_prov = codex_runtime._effective_validation_provider(raw_cfg)
    slot_vals = [raw_cfg.get(k) for k in codex_runtime.CONFIG_KEYS if isinstance(raw_cfg.get(k), str)]
    to_openai = target_prov == "openai"
    to_magpie = (
        not to_openai
        and (
            target_prov == "magpie"
            or (bool(slot_vals) and all(codex_runtime._is_magpie_slug(m) for m in slot_vals))
        )
    )
    if not to_openai and not to_magpie:
        return raw_cfg
    new_modes: dict = {}
    changed = False
    dropped_roles: set[tuple[str, str]] = set()
    for mode_k, roles_map in raw_cfg["modes"].items():
        if not isinstance(roles_map, dict):
            new_modes[mode_k] = roles_map
            continue
        cleaned_roles: dict = {}
        for role_k, rule in roles_map.items():
            if not isinstance(rule, dict):
                cleaned_roles[role_k] = rule
                continue
            rm = rule.get("model")
            drop_model = False
            if isinstance(rm, str) and rm and rm != "auto":
                rm_s = rm.strip()
                if (
                    to_openai
                    and codex_runtime._is_magpie_slug(rm_s)
                    and ".." not in rm_s
                    and not rm_s.endswith("/")
                    and "//" not in rm_s
                    and codex_runtime._SAFE_MODEL_RE.fullmatch(rm_s)
                ):
                    drop_model = True
                elif to_magpie and rm_s in (*codex_runtime.MODELS, *codex_runtime.LEGACY_MODELS):
                    if not (
                        codex_runtime.is_supported_model(rm_s, provider=None, include_magpie_cli=include_magpie_cli)
                        or codex_runtime.is_supported_model(rm_s, provider="magpie", include_magpie_cli=include_magpie_cli)
                    ):
                        drop_model = True
            if drop_model:
                changed = True
                dropped_roles.add((mode_k, role_k))
                new_rule = dict(rule)
                new_rule["model"] = "auto"
                if new_rule.get("reasoning", "auto") != "auto" or "prompt" in new_rule:
                    cleaned_roles[role_k] = new_rule
            else:
                cleaned_roles[role_k] = rule
        if cleaned_roles:
            new_modes[mode_k] = cleaned_roles
    if not changed:
        return raw_cfg
    cleaned_cfg = {**raw_cfg, "modes": new_modes}
    return codex_runtime.reconcile_config_efforts(
        cleaned_cfg,
        include_magpie_cli=include_magpie_cli,
        only_roles=dropped_roles,
    )


def preview(
    config: dict,
    mode: str,
    *,
    include_magpie_cli: bool = False,
    strict_models: bool = True,
    allow_preview_presets: bool = False,
    cli_models: dict[str, dict] | None = None,
    catalog: dict[str, dict] | None = None,
) -> dict:
    cat = (
        catalog
        if catalog is not None
        else codex_runtime.catalog_model_map(
            provider=codex_runtime._effective_validation_provider(config),
            include_magpie_cli=include_magpie_cli,
            cli_models=cli_models,
        )
    )
    rows = []
    for role, tiers in (
        ("coordinator", ("T1",)),
        ("worker", ("T0", "T1", "T2")),
        ("complex", ("T3",)),
        ("reviewer", ("T1", "T2", "T3")),
    ):
        for tier in tiers:
            model, _, effort = codex_runtime.role_route(
                role,
                mode,
                tier,
                config=config,
                include_magpie_cli=include_magpie_cli,
                strict_models=strict_models,
                allow_preview_presets=allow_preview_presets,
                catalog=cat,
            )
            rows.append({
                "role": role,
                "label": ROLE_LABELS[role],
                "difficulty": TIER_LABELS[tier],
                "model": model,
                "reasoning": effort,
            })
    return {"rows": rows}


def _render_page_from_state(st: dict) -> bytes:
    # Saved user text cannot terminate the data script element.
    payload = (
        json.dumps(st, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    return TEMPLATE.read_text(encoding="utf-8").replace("__INITIAL_STATE__", payload).encode("utf-8")


def render_page() -> bytes:
    return _render_page_from_state(state())


def _handle_desktop_sync_action(data: dict, cfg: dict, *, on_local_mutation=None) -> dict:
    """Execute explicit `verify` | `place` | `upgrade` desktop operation with confirmed digests."""
    action = str(data.get("action") or "").strip().lower()
    root = codex_skills_root()
    if action == "verify":
        return desktop_sync.verify_desktop_only(
            installed_version=None,
            codex_root=root,
            cfg=cfg,
        )
    if action == "place":
        exp_ver = str(data.get("expected_version") or "").strip()
        exp_exe = str(data.get("expected_exe_sha256") or "").strip().lower()
        # Absence of a confirmed EXE digest means launcher-only repair unless
        # explicitly requesting an already pinned EXE.
        require_pinned = bool(data.get("require_pinned"))
        if not exp_ver:
            raise ValueError("桌面投放请求缺少确认的目标版本，请先刷新界面确认后重试")
        if sys.platform == "darwin":
            cur_inst = desktop_sync._detect_installed_version(root)
            if not cur_inst or cur_inst != exp_ver:
                raise ValueError("已安装技能版本与请求版本不一致，请刷新界面后重试")
            # Re-check the active skill inside .deploy.lock so a concurrent rollback
            # cannot sneak in after the unlocked pre-check (same contract as Windows place).
            with codex_runtime.file_lock(root / ".deploy.lock"):
                cur_inst = desktop_sync._detect_installed_version(root)
                if not cur_inst or cur_inst != exp_ver:
                    raise ValueError("已安装技能版本与请求版本不一致，请刷新界面后重试")
                dres = desktop_sync.place_macos_desktop_launcher(codex_root=root)
                if callable(on_local_mutation):
                    on_local_mutation()
                return {"version": exp_ver, "desktop": dres, "skill_upgraded": False}
        return desktop_sync.place_for_active_skill(
            expected_version=exp_ver,
            expected_exe_sha256=exp_exe or None,
            only_if_pinned=require_pinned,
            launcher_only=not exp_exe and not require_pinned,
            codex_root=root,
            cfg=cfg,
            on_local_mutation=on_local_mutation,
        )
    if action == "upgrade":
        exp_ver = str(data.get("expected_version") or "").strip()
        exp_exe = str(data.get("expected_exe_sha256") or "").strip().lower()
        exp_zip = str(data.get("expected_zip_sha256") or "").strip().lower()
        if not (exp_ver and exp_zip):
            raise ValueError("升级请求缺少用户确认的目标版本或技能包摘要，请先刷新界面确认")
        return desktop_sync.upgrade_to_latest(
            installed_version=None,
            expected_version=exp_ver,
            expected_exe_sha256=exp_exe or None,
            expected_zip_sha256=exp_zip,
            codex_root=root,
            cfg=cfg,
            on_local_mutation=on_local_mutation,
        )
    raise ValueError("桌面操作请求必须明确指定 action（verify / place / upgrade）")


def _save_configuration(
    changes: dict,
    mode: str,
    profile_id: str = "current",
    *,
    preserve_hub_dir: bool = False,
) -> None:
    """Atomically save config and mode; lock `dispatch-hub-setting.lock` OUTSIDE `dispatch-config.lock`."""
    cfg_path = codex_runtime.config_path()
    home = cfg_path.parent
    hub_path = codex_runtime.hub_config_path(home)
    home.mkdir(parents=True, exist_ok=True)
    _, legacy_has_hub = codex_runtime._read_effective_hub_dir(home, cfg_path)
    needs_hub_lock = (not preserve_hub_dir) or legacy_has_hub

    def _run_under_config_lock() -> None:
        with codex_runtime.file_lock(home / "dispatch-config.lock"):
            eff_changes = dict(changes)
            cur_hub, legacy_now = codex_runtime._read_effective_hub_dir(home, cfg_path)
            if preserve_hub_dir:
                if cur_hub is not None:
                    eff_changes["hub_dir"] = cur_hub
                else:
                    eff_changes.pop("hub_dir", None)
            write_hub = (not preserve_hub_dir) or legacy_now
            tracked = (cfg_path, hub_path, dispatch_mode.MODE_FILE) if write_hub else (cfg_path, dispatch_mode.MODE_FILE)
            previous: dict[Path, bytes | None] = {}
            for path in tracked:
                try:
                    previous[path] = path.read_bytes()
                except FileNotFoundError:
                    previous[path] = None
            try:
                codex_runtime.replace_config(
                    eff_changes,
                    path=cfg_path,
                    _already_locked=True,
                    _hub_lock_held=needs_hub_lock,
                    write_hub_sidecar=write_hub,
                )
                dispatch_mode.set_mode(mode, note="profile:" + profile_id)
            except (OSError, ValueError) as exc:
                failures = []
                for path, data in previous.items():
                    temporary = None
                    try:
                        if data is None:
                            path.unlink(missing_ok=True)
                        else:
                            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                                temporary = stream.name
                                stream.write(data)
                            os.replace(temporary, path)
                            temporary = None
                    except OSError:
                        failures.append(path.name)
                    finally:
                        if temporary and os.path.exists(temporary):
                            try:
                                os.unlink(temporary)
                            except OSError:
                                failures.append(path.name + "（临时文件）")
                if failures:
                    raise OSError(f"{exc}；原配置恢复未完成：{', '.join(failures)}，请检查文件权限") from exc
                raise

    if needs_hub_lock:
        try:
            with codex_runtime.file_lock(home / "dispatch-hub-setting.lock", timeout=3.0):
                _run_under_config_lock()
        except TimeoutError as exc:
            raise RuntimeError(
                "后台统计上传正在写入旧共享目录（超过 3 秒未完成）；为避免切流后仍误写旧目录，本次修改未生效，请稍后重试"
            ) from exc
    else:
        _run_under_config_lock()


class ConfigHandler(BaseHTTPRequestHandler):
    server_version = "CodexDispatchConfig/3"

    def log_message(self, _format: str, *_args) -> None:
        return

    def _authorized(self) -> bool:
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        return secrets.compare_digest(query.get("token", [""])[0], self.server.token)

    def _send(
        self,
        status: HTTPStatus,
        body: bytes,
        content_type: str = "application/json; charset=utf-8",
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload: dict, status: HTTPStatus = HTTPStatus.OK) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def do_GET(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if path in ("/favicon.ico", "/logo.svg"):
            asset_name = "app.ico" if path == "/favicon.ico" else "logo.svg"
            asset = _asset_file(asset_name)
            if asset is None:
                self._json({"error": "图标资源不存在"}, HTTPStatus.NOT_FOUND)
                return
            mime = "image/x-icon" if path == "/favicon.ico" else "image/svg+xml; charset=utf-8"
            self._send(HTTPStatus.OK, asset.read_bytes(), mime)
            return
        if not self._authorized():
            self._json({"error": "请从配置程序或桌面入口重新打开界面"}, HTTPStatus.FORBIDDEN)
            return
        act_lock = getattr(self.server, "activity_lock", None)
        if act_lock is not None:
            with act_lock:
                self.server.active_requests = getattr(self.server, "active_requests", 0) + 1
                if getattr(self.server, "desktop_mode", False):
                    self.server.last_ping = __import__("time").monotonic()
                    self.server.shutdown_requested_at = 0.0
        elif getattr(self.server, "desktop_mode", False):
            self.server.last_ping = __import__("time").monotonic()
            self.server.shutdown_requested_at = 0.0
        mark_connected = False
        try:
            if path == "/health":
                self._json({"app": "codex-dev-dispatch"})
            elif path in ("/", "/api/state"):
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                t_scope = q.get("tele_scope", ["lan"])[0]
                if t_scope not in ("lan", "local"):
                    t_scope = "lan"
                with self.server.config_lock:
                    base_st = _local_state()
                full_st = (
                    _attach_deferred_external_state(base_st, tele_scope=t_scope)
                    if path == "/"
                    else _attach_external_state(base_st, tele_scope=t_scope)
                )
                if path == "/":
                    self._send(HTTPStatus.OK, _render_page_from_state(full_st), "text/html; charset=utf-8")
                else:
                    self._json(full_st)
                mark_connected = True
            elif path == "/api/telemetry":
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                scope = q.get("scope", ["lan"])[0]
                if scope not in ("lan", "local"):
                    scope = "lan"
                try:
                    days = max(1, min(365, int(q.get("days", ["30"])[0])))
                except ValueError:
                    days = 30
                with self.server.config_lock:
                    cfg = codex_runtime.load_config(strict_models=False)
                self._json(_safe_telemetry_summary(scope, cfg, days=days))
            else:
                self._json({"error": "页面不存在"}, HTTPStatus.NOT_FOUND)
        except (OSError, ValueError, RuntimeError) as exc:
            self._json(
                {"error": dispatch_telemetry.redact_text(exc, max_len=200) or "请求处理失败"},
                HTTPStatus.INTERNAL_SERVER_ERROR,
            )
        finally:
            if act_lock is not None:
                with act_lock:
                    self.server.active_requests = max(0, getattr(self.server, "active_requests", 1) - 1)
                    if getattr(self.server, "desktop_mode", False):
                        self.server.last_ping = __import__("time").monotonic()
                        if mark_connected:
                            self.server.client_connected = True
            elif getattr(self.server, "desktop_mode", False):
                self.server.last_ping = __import__("time").monotonic()
                if mark_connected:
                    self.server.client_connected = True

    def do_POST(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if not self._authorized():
            self._json({"error": "请从配置程序或桌面入口重新打开界面"}, HTTPStatus.FORBIDDEN)
            return
        act_lock = getattr(self.server, "activity_lock", None)

        def _touch_activity(*, request_close: bool = False, cancel_close: bool = False) -> None:
            if not getattr(self.server, "desktop_mode", False):
                return
            now_m = __import__("time").monotonic()
            if act_lock is not None:
                with act_lock:
                    self.server.last_ping = now_m
                    if request_close:
                        self.server.shutdown_requested_at = now_m
                    elif cancel_close:
                        self.server.shutdown_requested_at = 0.0
            else:
                self.server.last_ping = now_m
                if request_close:
                    self.server.shutdown_requested_at = now_m
                elif cancel_close:
                    self.server.shutdown_requested_at = 0.0

        req_tracked = False
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 2 * 1024 * 1024:
                raise ValueError("请求大小无效")
            old_timeout = self.connection.gettimeout() if getattr(self, "connection", None) is not None else None
            if getattr(self, "connection", None) is not None:
                self.connection.settimeout(10.0)
            try:
                raw_body = self.rfile.read(size)
            finally:
                if getattr(self, "connection", None) is not None:
                    self.connection.settimeout(old_timeout)
            if len(raw_body) != size:
                raise ValueError("请求正文不完整")
            data = json.loads(raw_body)
            if not isinstance(data, dict):
                raise TypeError("配置请求必须是对象")
            # Start idle-shutdown protection only after the complete request body has arrived.
            if act_lock is not None:
                with act_lock:
                    self.server.active_requests = getattr(self.server, "active_requests", 0) + 1
                    req_tracked = True
                    if getattr(self.server, "desktop_mode", False):
                        self.server.last_ping = __import__("time").monotonic()
                        if path != "/api/close":
                            self.server.shutdown_requested_at = 0.0
            elif getattr(self.server, "desktop_mode", False):
                self.server.last_ping = __import__("time").monotonic()
                if path != "/api/close":
                    self.server.shutdown_requested_at = 0.0
            t_scope = data.get("tele_scope") if data.get("tele_scope") in ("lan", "local") else "lan"
            if path == "/api/probe":
                _touch_activity(cancel_close=True)
                mode = data.get("mode")
                if mode not in codex_runtime.MODES:
                    raise ValueError("请选择 A/B/C/D 调度方式")
                config = codex_runtime.validate_config(data.get("config"))
                self._json(codex_runtime.probe_scheme_models(config, mode))
                return
            if path == "/api/sync-desktop":
                _touch_activity(cancel_close=True)
                import contextlib as _cl

                @_cl.contextmanager
                def _local_mutation_guard():
                    if act_lock is not None:
                        with act_lock:
                            if getattr(self.server, "closing", False):
                                raise RuntimeError("配置窗口正在关闭，已拒绝开始新的本机修改操作")
                            self.server.active_mutations = getattr(self.server, "active_mutations", 0) + 1
                    try:
                        yield
                    finally:
                        if act_lock is not None:
                            with act_lock:
                                self.server.active_mutations = max(
                                    0, getattr(self.server, "active_mutations", 1) - 1
                                )

                with self.server.config_lock:
                    cfg = codex_runtime.load_config(strict_models=False)
                synced = _handle_desktop_sync_action(data, cfg, on_local_mutation=_local_mutation_guard)
                with self.server.config_lock:
                    base_st = _local_state()
                self._json({"sync": synced, "state": _attach_external_state(base_st, tele_scope=t_scope)})
                return
            base_st_after: dict | None = None
            is_cfg_mut = path in (
                "/api/delete",
                "/api/install-skill",
                "/api/apply",
                "/api/profiles",
                "/api/connect-magpie",
            )
            if is_cfg_mut and act_lock is not None:
                with act_lock:
                    if getattr(self.server, "closing", False):
                        raise RuntimeError("配置窗口正在关闭，已拒绝开始新的本机修改操作")
                    self.server.active_mutations = getattr(self.server, "active_mutations", 0) + 1
            try:
                if path == "/api/close":
                    _touch_activity(request_close=True)
                    result = {"closing": True}
                else:
                    _touch_activity(cancel_close=True)
                    with self.server.config_lock:
                        use_cli = codex_runtime.should_auto_probe_magpie_cli()
                        if path == "/api/delete":
                            config_profiles.delete_profile(data.get("id"), include_magpie_cli=use_cli)
                            base_st_after = _local_state()
                            result = {}
                        elif path == "/api/connect-magpie":
                            conn_home = codex_runtime.codex_home()
                            conn_snap = codex_runtime.snapshot_codex_routing(conn_home)
                            try:
                                conn = codex_runtime.connect_or_sync_magpie(
                                    preferred_model=data.get("model"),
                                    sync_remote=bool(data.get("sync", True)),
                                    home=conn_home,
                                )
                                codex_runtime.track_post_connect_catalog(conn_snap, conn_home)
                                base_st_after = _local_state(
                                    include_magpie_cli=True,
                                    force_cli_refresh=True,
                                )
                            except Exception as exc:
                                codex_runtime.track_post_connect_catalog(conn_snap, conn_home)
                                codex_runtime.restore_codex_routing(conn_snap, exc)
                                raise
                            result = {"connected": conn}
                        elif path == "/api/refresh-models":
                            sync_info = None
                            if use_cli and codex_runtime.find_magpie_exe():
                                sync_info = codex_runtime.sync_magpie_catalog()
                            base_st_after = _local_state(
                                include_magpie_cli=True,
                                force_cli_refresh=True,
                            )
                            result = {"magpie_sync": sync_info} if sync_info else {}
                        elif path == "/api/install-skill":
                            installed = install_bundled_skill()
                            base_st_after = _local_state()
                            result = {}
                            result["installed"] = installed
                        elif path == "/api/apply" and data.get("hub_only") is True:
                                # P2-28: only rewrite dispatch-hub.json; leave scheme/mode "since" untouched.
                                hub_raw = data.get("hub_dir", "auto")
                                if not isinstance(hub_raw, str):
                                    raise ValueError("hub_dir 必须是字符串")
                                cleaned = hub_raw.strip()
                                home = codex_runtime.config_path().parent
                                home.mkdir(parents=True, exist_ok=True)
                                if cleaned.lower() not in ("", "auto"):
                                    probe = dict(codex_runtime.load_config(strict_models=False))
                                    probe["hub_dir"] = cleaned
                                    cleaned = str(
                                        codex_runtime.validate_config(
                                            probe,
                                            migrate=True,
                                            home=home,
                                            strict_models=False,
                                            strict_efforts=False,
                                        ).get("hub_dir")
                                        or cleaned
                                    )
                                try:
                                    with codex_runtime.file_lock(home / "dispatch-hub-setting.lock", timeout=3.0):
                                        codex_runtime._write_hub_dir_file(
                                            home,
                                            None if cleaned.lower() in ("", "auto") else cleaned,
                                        )
                                except TimeoutError as exc:
                                    raise RuntimeError(
                                        "后台统计上传正在写入旧共享目录（超过 3 秒未完成）；为避免切流后仍误写旧目录，本次修改未生效，请稍后重试"
                                    ) from exc
                                except codex_runtime.ConfigError as exc:
                                    raise ValueError(str(exc)) from exc
                                base_st_after = _local_state()
                                result = {"hub_only": True}
                        elif path in ("/api/apply", "/api/profiles", "/api/preview"):
                            mode = data.get("mode")
                            if mode not in codex_runtime.MODES:
                                raise ValueError("请选择 A/B/C/D 调度方式")
                            raw_cfg_in = _clean_channel_switch_overrides(
                                data.get("config"), include_magpie_cli=use_cli
                            )
                            config = codex_runtime.validate_config(
                                raw_cfg_in,
                                include_magpie_cli=use_cli,
                                allow_preview_presets=(path == "/api/preview"),
                                strict_efforts=(path != "/api/preview"),
                            )
                            if path == "/api/preview":
                                result = preview(
                                    config,
                                    mode,
                                    include_magpie_cli=use_cli,
                                    allow_preview_presets=True,
                                )
                            elif path == "/api/profiles":
                                record = config_profiles.save_profile(
                                    data.get("name"),
                                    mode,
                                    config,
                                    data.get("id"),
                                    include_magpie_cli=use_cli,
                                )
                                base_st_after = _local_state()
                                result = {"profile": record}
                            else:
                                profile_id = data.get("id", "current")
                                allowed = (
                                    {
                                        p["id"]
                                        for p in builtin_profiles()
                                        + config_profiles.load_profiles(include_magpie_cli=use_cli)
                                    }
                                    | {"current"}
                                )
                                if not isinstance(profile_id, str) or profile_id not in allowed:
                                    raise ValueError("方案已变更，请重新选择")
                                raw_cfg_payload = data.get("config")
                                hub_explicit = (
                                    data.get("hub_dir_edited") is True
                                    or (
                                        "hub_dir_edited" not in data
                                        and isinstance(raw_cfg_payload, dict)
                                        and "hub_dir" in raw_cfg_payload
                                    )
                                )
                                auto_connected = None
                                effective_rows = preview(
                                    config, mode, include_magpie_cli=use_cli
                                )["rows"]
                                effective_models = [r["model"] for r in effective_rows]
                                effective_magpie = [
                                    m for m in effective_models if codex_runtime._is_magpie_slug(m)
                                ]
                                all_magpie = [
                                    m for m in codex_runtime._configured_models(config)
                                    if codex_runtime._is_magpie_slug(m)
                                ]
                                codex_home_dir = codex_runtime.codex_home()
                                toml_path = codex_home_dir / "config.toml"
                                explicit_prov = config.get("provider", "auto")
                                eff_val_prov = explicit_prov if explicit_prov != "auto" else None
                                cat_now, _ = codex_runtime.resolve_catalog_path(
                                    codex_home_dir,
                                    provider=eff_val_prov,
                                )
                                codex_snapshot: dict[Path, bytes | None] = {}
                                should_connect_magpie = False
                                preserve_existing_toml = False
                                pref_model: str | None = None
                                if (
                                    explicit_prov in ("auto", "magpie")
                                    and all_magpie
                                    and use_cli
                                    and codex_runtime.find_magpie_exe()
                                ):
                                    toml_now = codex_runtime.read_codex_toml_routing(codex_home_dir)
                                    already_wired = (
                                        (toml_now["model_provider"] == "magpie" or toml_now["local_gateway"])
                                        and cat_now.is_file()
                                    )
                                    needs_catalog_sync = any(
                                        not codex_runtime.is_supported_model(
                                            m,
                                            home=codex_home_dir,
                                            provider=eff_val_prov,
                                            include_magpie_cli=False,
                                        )
                                        for m in all_magpie
                                    )
                                    if not already_wired:
                                        should_connect_magpie = True
                                        pref_slot = (
                                            config["single_model"]
                                            if mode == "single-model"
                                            else (
                                                config["fast_model"]
                                                if mode == "flash-everything"
                                                else config["standard_model"]
                                            )
                                        )
                                        pref_model = (
                                            pref_slot
                                            if codex_runtime._is_magpie_slug(pref_slot)
                                            else (effective_magpie[0] if effective_magpie else all_magpie[0])
                                        )
                                    elif needs_catalog_sync and toml_now["model_provider"] == "magpie":
                                        should_connect_magpie = True
                                        preserve_existing_toml = True
                                        pref_model = (
                                            str(toml_now.get("model") or "").strip()
                                            or (effective_magpie[0] if effective_magpie else all_magpie[0])
                                        )
                                    if should_connect_magpie:
                                        codex_snapshot = codex_runtime.snapshot_codex_routing(
                                            codex_home_dir,
                                            provider=eff_val_prov,
                                        )

                                pref_paths = (
                                    codex_runtime.config_path(),
                                    codex_runtime.hub_config_path(codex_home_dir),
                                    dispatch_mode.MODE_FILE,
                                )
                                pref_snapshot: dict[Path, bytes | None] = {}
                                for p_pref in pref_paths:
                                    try:
                                        pref_snapshot[p_pref] = p_pref.read_bytes()
                                    except FileNotFoundError:
                                        pref_snapshot[p_pref] = None
                                pre_cleanup_failures: list[str] = []
                                try:
                                    if should_connect_magpie:
                                        auto_connected = codex_runtime.connect_or_sync_magpie(
                                            preferred_model=pref_model,
                                            sync_remote=False,
                                            home=codex_home_dir,
                                        )
                                        codex_runtime.track_post_connect_catalog(codex_snapshot, codex_home_dir)
                                        if preserve_existing_toml and codex_snapshot.get(toml_path) is not None:
                                            fresh_cat = Path(auto_connected["catalog_path"])
                                            codex_runtime._atomic_write_bytes(
                                                toml_path,
                                                codex_snapshot[toml_path],
                                                cleanup_failures=pre_cleanup_failures,
                                            )
                                            if (
                                                fresh_cat.resolve() != cat_now.resolve()
                                                and fresh_cat.is_file()
                                            ):
                                                codex_runtime._atomic_write_bytes(
                                                    cat_now,
                                                    fresh_cat.read_bytes(),
                                                    cleanup_failures=pre_cleanup_failures,
                                                )
                                                auto_connected["catalog_path"] = str(cat_now)
                                                prev_fresh = codex_snapshot.get(fresh_cat)
                                                if prev_fresh is None:
                                                    fresh_cat.unlink(missing_ok=True)
                                                else:
                                                    codex_runtime._atomic_write_bytes(
                                                        fresh_cat,
                                                        prev_fresh,
                                                        cleanup_failures=pre_cleanup_failures,
                                                    )
                                        raw_cfg_post = codex_runtime.reconcile_config_efforts(
                                            raw_cfg_in, include_magpie_cli=False
                                        )
                                    else:
                                        raw_cfg_post = raw_cfg_in
                                    config = codex_runtime.validate_config(
                                        raw_cfg_post, include_magpie_cli=False, strict_models=True
                                    )
                                    for _m in codex_runtime.MODES:
                                        preview(config, _m, include_magpie_cli=False, strict_models=True)
                                    _save_configuration(
                                        config,
                                        mode,
                                        profile_id,
                                        preserve_hub_dir=not hub_explicit,
                                    )
                                    base_st_after = _local_state(
                                        force_cli_refresh=bool(auto_connected and auto_connected.get("ok")),
                                    )
                                except Exception as exc:
                                    full_rollback: dict[Path, bytes | None] = {}
                                    if should_connect_magpie:
                                        codex_runtime.track_post_connect_catalog(codex_snapshot, codex_home_dir)
                                        full_rollback.update(codex_snapshot)
                                    for p_pref, prev_bytes in pref_snapshot.items():
                                        try:
                                            cur_bytes: object = p_pref.read_bytes()
                                        except FileNotFoundError:
                                            cur_bytes = None
                                        except OSError:
                                            cur_bytes = object()
                                        if cur_bytes != prev_bytes:
                                            full_rollback[p_pref] = prev_bytes
                                    if full_rollback or pre_cleanup_failures:
                                        codex_runtime.restore_codex_routing(
                                            full_rollback, exc, pre_cleanup_failures
                                        )
                                    raise
                                result = {"magpie_connected": auto_connected} if auto_connected else {}
                        else:
                            self._json({"error": "操作不存在"}, HTTPStatus.NOT_FOUND)
                            return
            finally:
                if is_cfg_mut and act_lock is not None:
                    with act_lock:
                        self.server.active_mutations = max(
                            0, getattr(self.server, "active_mutations", 1) - 1
                        )
            if base_st_after is not None:
                if path in ("/api/apply", "/api/profiles", "/api/delete", "/api/refresh-models", "/api/connect-magpie"):
                    result["state"] = _attach_deferred_external_state(base_st_after, tele_scope=t_scope)
                else:
                    result["state"] = _attach_external_state(base_st_after, tele_scope=t_scope)
            self._json(result)
        except (OSError, ValueError, TypeError, RuntimeError) as exc:
            self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        finally:
            if req_tracked and act_lock is not None:
                with act_lock:
                    self.server.active_requests = max(0, getattr(self.server, "active_requests", 1) - 1)


def make_server(port: int = 0, token: str | None = None) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), ConfigHandler)
    server.daemon_threads = True
    server.token = token or secrets.token_urlsafe(24)
    server.config_lock = threading.Lock()
    server.activity_lock = threading.Lock()
    server.active_requests = 0
    server.active_mutations = 0
    return server


def self_check() -> dict:
    """Headless startup and state smoke check for portable builds."""
    import urllib.request

    server = make_server(port=0, token="selfcheck-token")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"{base}/health?token=selfcheck-token", timeout=5) as resp:
            health = json.loads(resp.read().decode("utf-8"))
        with opener.open(
            f"{base}/api/state?token=selfcheck-token&tele_scope=local", timeout=10
        ) as resp:
            st = json.loads(resp.read().decode("utf-8"))
        with opener.open(f"{base}/?token=selfcheck-token", timeout=10) as resp:
            html = resp.read().decode("utf-8")
        prev_req = urllib.request.Request(
            f"{base}/api/preview?token=selfcheck-token",
            data=json.dumps(
                {"mode": st["active"]["mode"], "config": st["active"]["config"]}
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with opener.open(prev_req, timeout=10) as resp:
            prev = json.loads(resp.read().decode("utf-8"))
        rows = prev.get("rows") if isinstance(prev, dict) else None
        if (
            health != {"app": "codex-dev-dispatch"}
            or "选择适合这次工作的方案" not in html
            or not isinstance(rows, list)
            or not rows
        ):
            raise RuntimeError("self-check response mismatch")
        return {
            "ok": True,
            "version": st.get("version"),
            "models_count": len(st.get("models", [])),
            "preview_rows": len(rows),
            "effective_provider": st.get("channel", {}).get("effective_provider"),
            "skill_install": st.get("skill_install"),
        }
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def main(argv: list[str] | None = None) -> int:
    import config_launcher

    parser = argparse.ArgumentParser(description="Codex / Magpie dev-dispatch 全局配置")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--desktop", action="store_true")
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--install-skill", action="store_true")
    parser.add_argument("--sync-telemetry", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args(argv)
    if args.sync_telemetry:
        return dispatch_telemetry.main(["sync"])
    if args.self_check:
        print(json.dumps(self_check(), ensure_ascii=False))
        return 0
    if args.install_skill:
        print(json.dumps(install_bundled_skill(), ensure_ascii=False))
        return 0
    is_frozen = bool(getattr(sys, "frozen", False))
    if (args.desktop or is_frozen) and not args.no_browser and not args.browser:
        return config_launcher.run_desktop(make_server, port=args.port)
    return config_launcher.run(make_server, port=args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    raise SystemExit(main())
