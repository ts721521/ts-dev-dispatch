"""Small personal library for Codex dispatch configuration presets."""
from __future__ import annotations

import json
import os
import stat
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


def _validate_record(raw: object, *, migrate: bool, home: Path | None = None) -> dict:
    if not isinstance(raw, dict) or set(raw) != {"id", "name", "mode", "config"}:
        raise codex_runtime.ConfigError(
            "个人方案必须包含且仅包含 id、name、mode、config"
        )
    profile_id = raw["id"]
    if (not isinstance(profile_id, str) or len(profile_id) != 32
            or any(char not in "0123456789abcdef" for char in profile_id)):
        raise codex_runtime.ConfigError(f"个人方案 id 非法: {profile_id!r}")
    name = raw["name"]
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 60:
        raise codex_runtime.ConfigError("个人方案名称须为 1–60 个字符")
    mode = raw["mode"]
    if mode not in codex_runtime.MODES:
        raise codex_runtime.ConfigError(f"个人方案模式非法: {mode!r}")
    return {
        "id": profile_id,
        "name": name.strip(),
        "mode": mode,
        "config": codex_runtime.validate_config(raw["config"], migrate=migrate, home=home),
    }


def _load_pre_rollback_presets_list(pre_rb: Path, home: Path) -> list | None:
    try:
        st_rb = os.lstat(pre_rb)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise codex_runtime.ConfigError(f"无法读取个人方案回滚备份 {pre_rb}: {exc}") from exc
    if (
        stat.S_ISLNK(st_rb.st_mode)
        or not stat.S_ISREG(st_rb.st_mode)
        or (getattr(st_rb, "st_file_attributes", 0) & 0x400)
        or getattr(st_rb, "st_nlink", 1) > 1
    ):
        raise codex_runtime.ConfigError(f"个人方案回滚备份不是安全的单硬链普通文件: {pre_rb}")
    try:
        bak_raw = json.loads(pre_rb.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise codex_runtime.ConfigError(f"无法读取或解析个人方案回滚备份 {pre_rb}: {exc}") from exc
    if not isinstance(bak_raw, list):
        raise codex_runtime.ConfigError(f"个人方案回滚备份必须是 JSON 数组: {pre_rb}")
    for b_item in bak_raw:
        if isinstance(b_item, dict) and isinstance(b_item.get("config"), dict) and "hub_dir" in b_item["config"]:
            codex_runtime.validate_config({"hub_dir": b_item["config"]["hub_dir"]}, home=home)
    return bak_raw


def _inherit_pre_rollback_presets_hub_dir(target: Path, raw_list: list, home: Path) -> list:
    if target.name != "dispatch-presets.json":
        return raw_list
    bak_raw = _load_pre_rollback_presets_list(target.parent / "dispatch-presets.pre-rollback.json", home)
    if bak_raw is None:
        return raw_list
    bak_hub_by_id: dict[str, object] = {}
    for b_item in bak_raw:
        if (
            isinstance(b_item, dict)
            and isinstance(b_item.get("id"), str)
            and isinstance(b_item.get("config"), dict)
            and "hub_dir" in b_item["config"]
        ):
            bak_hub_by_id[b_item["id"]] = b_item["config"]["hub_dir"]
    if not bak_hub_by_id:
        return raw_list
    merged_list: list = []
    for item in raw_list:
        if (
            isinstance(item, dict)
            and isinstance(item.get("id"), str)
            and item["id"] in bak_hub_by_id
            and isinstance(item.get("config"), dict)
            and "hub_dir" not in item["config"]
        ):
            new_cfg = dict(item["config"])
            new_cfg["hub_dir"] = bak_hub_by_id[item["id"]]
            new_item = dict(item)
            new_item["config"] = new_cfg
            merged_list.append(new_item)
        else:
            merged_list.append(item)
    return merged_list


def _load_profiles_snapshot(target: Path, home: Path) -> list[dict]:
    pre_rb = target.parent / "dispatch-presets.pre-rollback.json"
    for _ in range(4):
        try:
            b1: bytes | None = target.read_bytes()
        except FileNotFoundError:
            b1 = None
        except OSError as exc:
            raise codex_runtime.ConfigError(f"无法读取个人方案库 {target}: {exc}") from exc

        if b1 is None:
            raw_list = (
                _load_pre_rollback_presets_list(pre_rb, home)
                if target.name == "dispatch-presets.json"
                else None
            )
        else:
            try:
                parsed = json.loads(b1.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                raise codex_runtime.ConfigError(f"个人方案库 JSON 损坏 {target}: {exc}") from exc
            if not isinstance(parsed, list):
                raise codex_runtime.ConfigError("个人方案库必须是 JSON 数组")
            raw_list = _inherit_pre_rollback_presets_hub_dir(target, parsed, home)

        try:
            b2: bytes | None = target.read_bytes()
        except FileNotFoundError:
            b2 = None
        except OSError:
            b2 = b1
        if b1 == b2:
            return raw_list or []
    return raw_list or []


def load_profiles(path: Path | None = None, *, _already_locked: bool = False) -> list[dict]:
    target = path or profiles_path()
    home = target.parent if path is not None else codex_runtime.codex_home()
    lock_file = home / "dispatch-telemetry-sync.lock"
    if not _already_locked and lock_file.exists() and not lock_file.is_symlink():
        with codex_runtime.file_lock(lock_file):
            raw = _load_profiles_snapshot(target, home)
    else:
        raw = _load_profiles_snapshot(target, home)
    if not raw:
        return []
    profiles = [_validate_record(item, migrate=True, home=home) for item in raw]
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
    pre_rb = (
        target.parent / "dispatch-presets.pre-rollback.json"
        if target.name == "dispatch-presets.json"
        else None
    )
    need_clean_rb = False
    if pre_rb is not None:
        try:
            os.lstat(pre_rb)
            need_clean_rb = True
        except FileNotFoundError:
            need_clean_rb = False
    prev_target_bytes: bytes | None = None
    if need_clean_rb:
        try:
            st_tgt = os.lstat(target)
        except FileNotFoundError:
            prev_target_bytes = None
        else:
            if stat.S_ISLNK(st_tgt.st_mode) or (getattr(st_tgt, "st_file_attributes", 0) & 0x400):
                raise OSError(f"个人方案库目标不能是符号链接或重解析点: {target}")
            prev_target_bytes = target.read_bytes()

    payload = (json.dumps(profiles, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    temp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            "wb",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_name = handle.name
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, target)
        temp_name = ""
        if need_clean_rb and pre_rb is not None:
            try:
                pre_rb.unlink()
            except OSError as unlk_exc:
                rname = ""
                try:
                    if prev_target_bytes is None:
                        target.unlink(missing_ok=True)
                    else:
                        with tempfile.NamedTemporaryFile(
                            "wb",
                            dir=target.parent,
                            prefix=f".{target.name}.rev.",
                            suffix=".tmp",
                            delete=False,
                        ) as rf:
                            rname = rf.name
                            rf.write(prev_target_bytes)
                            rf.flush()
                            os.fsync(rf.fileno())
                        os.replace(rname, target)
                        rname = ""
                except OSError as rev_exc:
                    if rname:
                        try:
                            Path(rname).unlink(missing_ok=True)
                        except OSError:
                            pass
                    raise OSError(
                        f"清理回滚备份 {pre_rb} 失败（{unlk_exc}），且恢复原方案库 {target} 也失败（{rev_exc}；新方案变更可能已写入生效）"
                    ) from unlk_exc
                raise
    finally:
        if temp_name:
            try:
                Path(temp_name).unlink(missing_ok=True)
            except OSError:
                pass


def save_profile(name: str, mode: str, config: dict,
                 profile_id: str | None = None) -> dict:
    home = codex_runtime.codex_home()
    home.mkdir(parents=True, exist_ok=True)
    with codex_runtime.file_lock(home / "dispatch-telemetry-sync.lock"):
        profiles = load_profiles(_already_locked=True)
        if profile_id is not None and _reserved(profile_id):
            raise codex_runtime.ConfigError("内置方案和当前配置不能写入个人方案库")
        candidate = _validate_record({
            "id": profile_id or uuid.uuid4().hex,
            "name": name,
            "mode": mode,
            "config": config,
        }, migrate=False, home=home)
        duplicate = next((item for item in profiles
                          if item["name"].casefold() == candidate["name"].casefold()
                          and item["id"] != candidate["id"]), None)
        if duplicate:
            raise codex_runtime.ConfigError(f"个人方案名称已存在: {candidate['name']}")
        if profile_id is None:
            profiles.append(candidate)
        else:
            index = next((index for index, item in enumerate(profiles)
                          if item["id"] == profile_id), None)
            if index is None:
                raise codex_runtime.ConfigError(f"找不到个人方案: {profile_id}")
            profiles[index] = candidate
        _write_profiles(profiles)
        return candidate


def delete_profile(profile_id: str) -> None:
    if _reserved(profile_id):
        raise codex_runtime.ConfigError("内置方案和当前配置不能从个人方案库删除")
    home = codex_runtime.codex_home()
    home.mkdir(parents=True, exist_ok=True)
    with codex_runtime.file_lock(home / "dispatch-telemetry-sync.lock"):
        profiles = load_profiles(_already_locked=True)
        remaining = [item for item in profiles if item["id"] != profile_id]
        if len(remaining) == len(profiles):
            raise codex_runtime.ConfigError(f"找不到个人方案: {profile_id}")
        _write_profiles(remaining)
