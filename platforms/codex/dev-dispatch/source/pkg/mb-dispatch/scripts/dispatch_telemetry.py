"""Sanitized local + centralized LAN telemetry ledger for ts-dev-dispatch AI meta-review.

Design invariants:
- Strictly allowlisted mechanical metrics only: zero source code, prompts, secrets/PATs,
  private paths, task titles, or raw error prose ever persist to disk.
- Local primary ledger (`<CODEX_HOME>/dispatch-telemetry.jsonl`) is append-only and never
  truncates existing lines.
- Optional LAN aggregation syncs incrementally into
  `<hub_dir>/09_使用统计/machines/<machine_id>.jsonl` without holding the local config lock
  across remote SMB I/O.
"""
from __future__ import annotations

import argparse
from collections import OrderedDict
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import secrets
import stat
import subprocess
import sys
import tempfile

from dispatch_lock import file_lock, open_verified_local_fd as _lock_open_verified_fd, reject_reparse_chain as _lock_reject_reparse

TELEMETRY_SUBDIR = "09_使用统计"
MACHINES_SUBDIR = "machines"
DEFAULT_Z_HUB = r"Z:\10_Projects\mb-dispatch-maintenance"
# macOS LAN mounts of the same ExchangeData share used as Z: on Windows.
DEFAULT_MAC_HUB_CANDIDATES = (
    "/Volumes/ExchangeData/10_Projects/mb-dispatch-maintenance",
    "/Volumes/团队文件-ExchangeData/10_Projects/mb-dispatch-maintenance",
)
LOCAL_LEDGER_NAME = "dispatch-telemetry.jsonl"
SYNC_STATE_NAME = "dispatch-telemetry.sync.json"
HUB_CONFIG_NAME = "dispatch-hub.json"
REPARSE_POINT = 0x400

MAX_EVENT_LINE_BYTES = 16 * 1024
MAX_SYNC_BATCH_BYTES = 4 * 1024 * 1024
MAX_RECOVERY_EIDS = 200000
MAX_DIGEST_FILE_BYTES = 64 * 1024 * 1024
MAX_DIGEST_TOTAL_BYTES = 256 * 1024 * 1024
MAX_DEDUP_EIDS = 50000
MAX_FIRST_REVIEW_TASKS = 50000
MAX_DISCOVERED_MACHINES = 512
MAX_CHECKPOINT_BYTES = 256 * 1024
MAX_SAFE_INT = 10**12
MAX_SAFE_FLOAT = 10**12

ALLOWED_EVENTS = frozenset(
    {"run_finished", "review_verdict", "gate_result", "task_closed", "probe_finished", "coverage_gap"}
)
ALLOWED_PROVIDERS = frozenset({"auto", "magpie", "openai", "custom"})
ALLOWED_ROLES = frozenset({"worker", "complex", "reviewer", "coordinator"})
ALLOWED_REASONING_EFFORTS = frozenset(
    {"none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "auto", "unknown"}
)
ALLOWED_ERROR_KINDS = frozenset(
    {
        "none",
        "capacity",
        "rate_limit_429",
        "quota_402",
        "sandbox_blocked",
        "timeout",
        "auth",
        "network",
        "no_turn_completed",
        "exec_failed",
        "probe_failed",
    }
)
ALLOWED_GATE_LABELS = frozenset(
    {
        "① 提交与差异",
        "① diff-提交数",
        "② Python 语法-Ruff",
        "② Python 语法",
        "② ruff 逐文件",
        "③ 凭据密扫",
        "③ 密扫",
        "④ 合流探针",
        "④ 三门+索引",
        "⑤ 数值复算",
        "⑥ 证据包绑定",
        "⑦ 审查链级",
        "⑧ 渲染物取证",
        "⑨ 知识锚点对照",
        "⑩ 合流探针",
        "⑪ 锚可解析性",
        "⚠ 预检异常",
        "F2-t3-bound",
        "E3-quote",
        "precheck-error",
        "precheck-red",
    }
)

_URL_CRED_RE = re.compile(r"(https?://)[^/\s@]+@")
_BEARER_RE = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}")
_SK_RE = re.compile(r"(?i)\bsk-[A-Za-z0-9_-]{6,}\b")
_TOKEN_PREFIX_RE = re.compile(
    r"(?i)(?:^|[^a-z0-9])("
    r"sk-[A-Za-z0-9_-]{6,}"
    r"|gh[pousr]_[A-Za-z0-9_]{8,}"
    r"|github_pat_[A-Za-z0-9_]{10,}"
    r"|glpat-[A-Za-z0-9_-]{8,}"
    r"|xox[baprs]-[A-Za-z0-9-]{8,}"
    r"|akia[0-9a-z]{16}"
    r"|aiza[0-9a-z_-]{20,}"
    r"|eyj[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r")"
)
_KV_SECRET_RE = re.compile(
    r"(?i)\b(api[_-]?key|secret|password|passwd|(?:[a-z0-9_-]*[_-])?token|private[_-]?key|authorization)"
    r"(\s*[:=]\s*[\"']?)[A-Za-z0-9_./+=-]{4,}([\"']?)"
)
_SENSITIVE_WORD_RE = re.compile(
    r"(?i)(?:^|[^a-z0-9])(password|passwd|secret|api[_-]?key|private[_-]?key|access[_-]?token|auth[_-]?token|bearer)(?:[^a-z0-9]|\Z)"
)
_HEX_SECRET_RE = re.compile(r"^[0-9a-fA-F]{24,}\Z")
_SAFE_HOST_RE = re.compile(r"[^A-Za-z0-9_-]+")
_SAFE_PROJ_RE = re.compile(r"[^A-Za-z0-9._/-]+")
_SAFE_VERSION_STRIP_RE = re.compile(r"[^0-9A-Za-z._+-]+")
_VALID_ISO_TS_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})\Z"
)
_MODEL_CTX_SUFFIX_RE = re.compile(r"@[0-9]{1,7}(?:[kKmM])?\Z")
_VALID_MODEL_SLUG_RE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}(?:/[A-Za-z0-9][A-Za-z0-9._+-]{0,63}){0,3}(?:@[0-9]{1,7}(?:[kKmM])?)?\Z"
)
_VALID_SIMPLE_ID_RE = re.compile(r"^[A-Za-z0-9._+-]{1,48}\Z")
_VALID_TASK_ID_RE = re.compile(r"^(?:#?(?:[A-Za-z]{1,4}-?)?\d{1,8}(?:-(?:review|r\d+))?|t-[0-9a-f]{8})\Z")
_VALID_VERSION_TOKEN_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._+-]{0,47}\Z")
_VALID_ROLE_RE = re.compile(r"^[A-Za-z0-9._+-]{1,24}\Z")
_VALID_HOST_RE = re.compile(r"^[A-Za-z0-9_-]{1,48}\Z")
_VALID_PROJ_SLUG_RE = re.compile(r"^[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)?\Z")
_WIN_ABS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


def safe_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value if abs(value) <= MAX_SAFE_INT else default
    if isinstance(value, float):
        if not math.isfinite(value) or abs(value) > MAX_SAFE_INT:
            return default
        return int(value)
    if isinstance(value, str):
        s = value.strip()
        if len(s) > 20:
            return default
        try:
            v = int(s)
            return v if abs(v) <= MAX_SAFE_INT else default
        except ValueError:
            return default
    return default


def safe_float(value: object, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        try:
            f = float(value)
            return f if (math.isfinite(f) and abs(f) <= MAX_SAFE_FLOAT) else default
        except (ValueError, OverflowError):
            return default
    if isinstance(value, str):
        try:
            f = float(value.strip())
            return f if (math.isfinite(f) and abs(f) <= MAX_SAFE_FLOAT) else default
        except (ValueError, OverflowError):
            return default
    return default


def is_explicit_hub_path_str(raw: str) -> bool:
    """Require an explicit OS-native absolute path (`C:\\...` or `\\\\srv\\share` on Windows; `/...` on POSIX)."""
    val = raw.strip()
    if not val or "\n" in val or "\r" in val or "\x00" in val or len(val) > 512:
        return False
    if val.lower() in ("off", "none", "auto"):
        return False
    if os.name == "nt":
        if val.startswith("\\\\") or val.startswith("//"):
            parts = [p for p in re.split(r"[\\/]+", val[2:]) if p]
            return len(parts) >= 2 and ".." not in parts and Path(val).is_absolute()
        if _WIN_ABS_DRIVE_RE.match(val):
            parts = [p for p in re.split(r"[\\/]+", val[3:]) if p]
            return ".." not in parts and Path(val).is_absolute()
        return False
    if val.startswith("/") and not val.startswith("//") and "\\" not in val:
        parts = [p for p in val.split("/") if p]
        return ".." not in parts and Path(val).is_absolute()
    return False


def is_valid_hub_path_str(raw: str) -> bool:
    val = raw.strip()
    return val.lower() in ("off", "none", "auto") or is_explicit_hub_path_str(val)


def _is_link_or_reparse(path: Path) -> bool:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & REPARSE_POINT)


def reject_reparse_chain(path: Path, *, stop_at: Path | None = None) -> None:
    """Refuse symlinks/reparse points on `path` and its existing parent directories up to `stop_at`."""
    _lock_reject_reparse(path, stop_at=stop_at)


def open_verified_local_fd(path: Path, flags: int, mode: int = 0o600, *, stop_at: Path | None = None) -> int:
    """Open regular single-link non-reparse file descriptor safely (kernel no-follow on Windows & POSIX)."""
    return _lock_open_verified_fd(path, flags, mode, check_ancestors=True, stop_at=stop_at)


def _codex_home(home: Path | None = None) -> Path:
    if home is not None:
        raw = home
    else:
        configured = os.environ.get("CODEX_HOME")
        raw = Path(configured).expanduser() if configured else (Path.home() / ".codex")
    try:
        return raw.resolve()
    except OSError:
        return raw


def _is_default_codex_home(home: Path) -> bool:
    try:
        return os.path.normcase(str(home.resolve())) == os.path.normcase(
            str((Path.home() / ".codex").resolve())
        )
    except OSError:
        return False


def _has_ctrl_chars(val: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in val)


def _looks_like_secret_or_url(val: str) -> bool:
    if not val:
        return False
    low = val.lower()
    if any(ch in val for ch in ("@", "//", "\\", "?", "#", "=", ":")) or "://" in low:
        return True
    if low.startswith("sk-") or "/sk-" in low or "-sk-" in low or "_sk-" in low:
        return True
    if _TOKEN_PREFIX_RE.search(val) or _SK_RE.search(val) or _BEARER_RE.search(val) or _KV_SECRET_RE.search(val):
        return True
    for seg in re.split(r"[/\\]+", val):
        if _HEX_SECRET_RE.fullmatch(seg):
            return True
        if (
            len(seg) >= 24
            and any(c.isupper() for c in seg)
            and any(c.islower() for c in seg)
            and any(c.isdigit() for c in seg)
        ):
            return True
    return False


def _skill_version() -> str:
    here = Path(__file__).resolve()
    candidates = [here.parent / "RELEASE.json", here.parent.parent / "RELEASE.json"]
    if len(here.parents) >= 3:
        candidates.append(here.parents[2] / "RELEASE.json")
    if len(here.parents) >= 4:
        candidates.append(here.parents[3] / "RELEASE.json")
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.insert(0, Path(meipass) / "RELEASE.json")
    for rel in candidates:
        if rel.is_file() and not _is_link_or_reparse(rel):
            try:
                data = json.loads(rel.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    ver = str(data.get("version") or "").strip()
                    if ver:
                        return _SAFE_VERSION_STRIP_RE.sub("", ver)[:48] or "unknown"
            except (OSError, ValueError, TypeError):
                pass
    return "unknown"


def machine_id(home: Path | None = None) -> str:
    override = os.environ.get("TS_DISPATCH_MACHINE_ID", "").strip()
    if override:
        cleaned = _SAFE_HOST_RE.sub("-", override).strip("-_")[:40]
        if (
            cleaned
            and not _has_ctrl_chars(override)
            and not _looks_like_secret_or_url(override)
            and not _looks_like_secret_or_url(cleaned)
            and not _SENSITIVE_WORD_RE.search(override)
            and not _HEX_SECRET_RE.fullmatch(cleaned)
            and _VALID_HOST_RE.fullmatch(cleaned)
        ):
            return cleaned
        return f"host-{hashlib.sha256(override.encode('utf-8', errors='ignore')).hexdigest()[:8]}"
    eff_home = _codex_home(home)
    raw_host = platform.node() or os.environ.get("COMPUTERNAME") or "host"
    clean_host = _SAFE_HOST_RE.sub("-", raw_host).strip("-_").lower()[:24] or "host"
    if (
        _has_ctrl_chars(raw_host)
        or _looks_like_secret_or_url(raw_host)
        or _looks_like_secret_or_url(clean_host)
        or _HEX_SECRET_RE.fullmatch(clean_host)
        or not _VALID_HOST_RE.fullmatch(clean_host)
    ):
        clean_host = "host"
    try:
        scope_path = Path.home() if _is_default_codex_home(eff_home) else eff_home.resolve()
        anchor = f"{raw_host.lower()}|{os.path.normcase(str(scope_path))}"
    except OSError:
        anchor = raw_host.lower()
    return f"{clean_host}-{hashlib.sha256(anchor.encode('utf-8')).hexdigest()[:8]}"


def redact_text(value: object, *, max_len: int = 160) -> str:
    text = str(value or "")
    if not text:
        return ""
    text = _URL_CRED_RE.sub(r"\1***@", text)
    text = _BEARER_RE.sub(r"\1 [REDACTED]", text)
    text = _SK_RE.sub("sk-[REDACTED]", text)
    text = _TOKEN_PREFIX_RE.sub("[REDACTED]", text)
    text = _KV_SECRET_RE.sub(r"\1\2[REDACTED]\3", text)
    text = " ".join(text.split())
    return (text[: max_len - 1] + "…") if len(text) > max_len else text


def is_telemetry_disabled() -> bool:
    return os.environ.get("TS_DISPATCH_TELEMETRY", "").strip().lower() in ("0", "off", "false", "no")


def _read_hub_field_from_file(path: Path) -> tuple[str, str | None]:
    try:
        if _is_link_or_reparse(path):
            return "error", None
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return "missing", None
    except (OSError, UnicodeDecodeError, ValueError):
        return "error", None
    if not isinstance(raw, dict):
        return "error", None
    if "hub_dir" not in raw:
        return "absent_key", None
    val = raw.get("hub_dir")
    if not isinstance(val, str):
        return "error", None
    return "ok", val.strip()


def _load_saved_hub_setting_state(eff_home: Path) -> tuple[str, str | None]:
    st_hub, val_hub = _read_hub_field_from_file(eff_home / HUB_CONFIG_NAME)
    if st_hub in ("ok", "error"):
        return st_hub, val_hub
    st_legacy, val_legacy = _read_hub_field_from_file(eff_home / "dispatch.json")
    if st_legacy in ("ok", "error"):
        return st_legacy, val_legacy
    return ("ok", None) if st_legacy == "absent_key" else ("missing", None)


def _resolve_windows_unc(path_str: str) -> Path:
    p = Path(path_str)
    if os.name != "nt" or len(path_str) < 2 or path_str[1] != ":":
        return p
    try:
        import ctypes

        buf = ctypes.create_string_buffer(2048)
        size = ctypes.c_ulong(len(buf))
        rc = ctypes.windll.mpr.WNetGetUniversalNameW(
            ctypes.c_wchar_p(path_str), 1, ctypes.byref(buf), ctypes.byref(size)
        )
        if rc == 0:
            ptr = ctypes.cast(buf, ctypes.POINTER(ctypes.c_wchar_p)).contents.value
            if ptr:
                return Path(ptr)
    except Exception:  # noqa: BLE001
        pass
    return p


def _read_local_hub_intent(
    eff_home: Path, cfg: dict | None = None, hub_dir: Path | None = None
) -> tuple[str, Path | None, str | None]:
    """Purely local (<1 ms) hub intent resolution — zero network/UNC calls."""
    if hub_dir is not None:
        return ("explicit", hub_dir, None) if hub_dir.is_absolute() else ("disabled", None, "hub_unconfigured")
    env_hub = os.environ.get("TS_DISPATCH_HUB_DIR")
    if env_hub is not None:
        t_env = env_hub.strip()
        if not t_env or t_env.lower() in ("off", "none", "0", "false"):
            return "disabled", None, "hub_unconfigured"
        if t_env.lower() != "auto":
            return (
                ("explicit", Path(t_env), None)
                if is_explicit_hub_path_str(t_env)
                else ("disabled", None, "hub_unconfigured")
            )
    # Always check live saved sidecar (`dispatch-hub.json` / `dispatch.json`) FIRST so turning off sync
    # overrides any stale in-memory `cfg` snapshot passed by a caller.
    c_state, c_val = _load_saved_hub_setting_state(eff_home)
    if c_state == "error":
        return "error", None, "config_unreadable"
    if c_state == "ok" and c_val is not None:
        if isinstance(c_val, str) and c_val.strip():
            t_cfg = c_val.strip()
            if t_cfg.lower() in ("off", "none"):
                return "disabled", None, "hub_unconfigured"
            if t_cfg.lower() != "auto":
                return (
                    ("explicit", Path(t_cfg), None)
                    if is_explicit_hub_path_str(t_cfg)
                    else ("disabled", None, "hub_unconfigured")
                )
    elif cfg is not None and "hub_dir" in cfg:
        mem_val = cfg.get("hub_dir")
        if not isinstance(mem_val, str):
            return "disabled", None, "hub_unconfigured"
        t_mem = mem_val.strip()
        if t_mem:
            if t_mem.lower() in ("off", "none"):
                return "disabled", None, "hub_unconfigured"
            if t_mem.lower() != "auto":
                return (
                    ("explicit", Path(t_mem), None)
                    if is_explicit_hub_path_str(t_mem)
                    else ("disabled", None, "hub_unconfigured")
                )
    if not _is_default_codex_home(eff_home):
        return "disabled", None, "hub_unconfigured"
    # Windows Z: share and macOS ExchangeData mounts share the same LAN hub layout.
    if os.name == "nt" or sys.platform == "darwin":
        return "auto_default", None, None
    return "disabled", None, "hub_unconfigured"


def _looks_like_release_hub(path: Path) -> bool:
    """True when `path` has the official `08_正式发布` layout (zip/exe version folders)."""
    try:
        rel = path / "08_正式发布"
        return rel.is_dir() and not _is_link_or_reparse(rel)
    except OSError:
        return False


def _resolve_auto_default_hub(*, require_releases: bool = True) -> Path | None:
    """Resolve the LAN maintenance hub for auto mode (Windows Z: or macOS ExchangeData mounts).

    `require_releases=True` is for version discovery (needs `08_正式发布`).
    Windows telemetry upload may set `require_releases=False` so a stats-capable
    share remains usable even when the releases folder is temporarily absent.
    """
    if os.name == "nt":
        resolved = _resolve_windows_unc(DEFAULT_Z_HUB)
        try:
            if not (resolved.is_dir() and not _is_link_or_reparse(resolved)):
                return None
            if require_releases and not _looks_like_release_hub(resolved):
                return None
            return resolved
        except OSError:
            return None
    if sys.platform == "darwin":
        for raw in DEFAULT_MAC_HUB_CANDIDATES:
            cand = Path(raw)
            try:
                if (
                    cand.is_absolute()
                    and cand.is_dir()
                    and not _is_link_or_reparse(cand)
                    and (not require_releases or _looks_like_release_hub(cand))
                ):
                    # Mac auto mounts stay release-read for discovery; telemetry still
                    # refuses auto_default uploads elsewhere.
                    if require_releases or _looks_like_release_hub(cand):
                        return cand
            except OSError:
                continue
    return None


def resolve_hub_dir(cfg: dict | None = None, home: Path | None = None) -> Path | None:
    eff_home = _codex_home(home)
    intent, exp_p, _ = _read_local_hub_intent(eff_home, cfg=cfg)
    if intent == "explicit" and exp_p is not None and exp_p.is_absolute():
        return exp_p
    if intent == "auto_default":
        return _resolve_auto_default_hub()
    return None


_HTTP_STATUS_HINT_RE = re.compile(
    r"(?:http(?:/\d(?:\.\d)?)?\s+|status(?:[\s_]+code)?\s*[:=]\s*|\berror\s+)(429|402|503|502|401|403)\b"
)


def classify_error(
    error: str,
    *,
    policy_rejections: int = 0,
    exit_code: int = 0,
    completed: bool = True,
) -> str:
    low = str(error or "").lower()
    # Check explicit error phrases first so timestamps or durations never masquerade as HTTP status codes.
    if "model_capacity_exhausted" in low or "at capacity" in low or "capacity" in low or "overloaded" in low or "service unavailable" in low:
        return "capacity"
    if "rate limit" in low or "too many requests" in low:
        return "rate_limit_429"
    # Permission/authorization phrasing must not be counted as billing quota.
    if (
        "insufficient permission" in low
        or "insufficient permissions" in low
        or "permission denied" in low
        or "access denied" in low
    ):
        return "sandbox_blocked"
    if (
        "insufficient_quota" in low
        or "insufficient quota" in low
        or ("quota" in low and "permission" not in low)
        or "payment required" in low
        or "billing" in low
    ):
        return "quota_402"
    # Bare "insufficient" without quota/permission context stays generic below.
    if policy_rejections > 0 or "blocked by policy" in low or "rejected by user approval" in low:
        return "sandbox_blocked"
    if "timeout" in low or "timed out" in low:
        return "timeout"
    if "unauthorized" in low or "invalid api key" in low or "authentication" in low or "forbidden" in low:
        return "auth"
    if "connection" in low or "econn" in low or "dns" in low or "network" in low or "name or service not known" in low:
        return "network"
    m = _HTTP_STATUS_HINT_RE.search(low)
    if m:
        code = m.group(1)
        if code == "429":
            return "rate_limit_429"
        if code == "402":
            return "quota_402"
        if code == "503":
            return "capacity"
        if code == "502":
            return "network"
        if code in ("401", "403"):
            return "auth"
    if error:
        return "exec_failed"
    if not completed:
        return "no_turn_completed"
    if exit_code != 0:
        return "exec_failed"
    return "none"


def _is_valid_model_slug(value: object) -> bool:
    if not isinstance(value, str):
        return False
    val = value.strip()
    if not val or len(val) > 80 or ".." in val or _has_ctrl_chars(val):
        return False
    base_val = _MODEL_CTX_SUFFIX_RE.sub("", val)
    if not base_val or _looks_like_secret_or_url(base_val) or _SENSITIVE_WORD_RE.search(base_val):
        return False
    return bool(_VALID_MODEL_SLUG_RE.fullmatch(val))


def _clean_model_slug(value: object, *, default: str = "unknown") -> str:
    val = str(value or "").strip()
    return val if _is_valid_model_slug(val) else default


def _clean_simple_id(value: object, *, default: str = "unknown", max_len: int = 48) -> str:
    val = str(value or "").strip()
    if not val or _has_ctrl_chars(val) or _looks_like_secret_or_url(val) or _SENSITIVE_WORD_RE.search(val):
        return default
    cleaned = re.sub(r"[^A-Za-z0-9._+-]+", "-", val).strip("-")[:max_len]
    if not cleaned or _looks_like_secret_or_url(cleaned) or _SENSITIVE_WORD_RE.search(cleaned):
        return default
    return cleaned


def _sanitize_project_slug(raw_proj: str) -> str:
    raw = str(raw_proj or "").strip()
    if not raw or raw == "unknown":
        return "unknown"
    digest = hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:8]
    # Check raw input for credentials/secrets BEFORE stripping punctuation (`=`, `:`, `@`)!
    if _has_ctrl_chars(raw) or _looks_like_secret_or_url(raw) or _SENSITIVE_WORD_RE.search(raw):
        return f"proj-{digest}"
    cleaned = _SAFE_PROJ_RE.sub("-", raw).strip("/-")
    parts = [p for p in cleaned.split("/") if p and p not in (".", "..")]
    if not parts:
        return f"proj-{digest}"
    joined = "/".join(parts[-2:])
    lossy = len(joined) > 64 or (joined != raw.strip("/"))
    if lossy:
        prefix = joined[:55].rstrip("/-")
        slug = f"{prefix}-{digest}" if prefix else f"proj-{digest}"
    else:
        slug = joined
    if (
        not _VALID_PROJ_SLUG_RE.fullmatch(slug)
        or _looks_like_secret_or_url(slug)
        or _SENSITIVE_WORD_RE.search(slug)
    ):
        return f"proj-{digest}"
    return slug


def _clean_task_id(value: object) -> str:
    """Keep short structured task IDs (`123`, `#123`, `L1`, `L1-review`); hash free-form text opaquely."""
    val = str(value or "").strip()
    if not val:
        return ""
    if not _has_ctrl_chars(val) and not _looks_like_secret_or_url(val) and not _SENSITIVE_WORD_RE.search(val):
        if _VALID_TASK_ID_RE.fullmatch(val):
            return val
    return f"t-{hashlib.sha256(val.encode('utf-8', errors='ignore')).hexdigest()[:8]}"


def _detect_project(cwd: Path | None) -> str:
    if cwd is None:
        return "unknown"
    try:
        cp = subprocess.run(
            ["git", "-C", str(cwd), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if cp.returncode == 0 and cp.stdout.strip():
            raw_url = cp.stdout.strip()
            url = _URL_CRED_RE.sub(r"\1", raw_url)
            url = re.sub(r"\.git$", "", url).rstrip("/")
            is_hosted = bool(
                url.startswith(("http://", "https://", "ssh://", "git://"))
                or re.match(r"^[A-Za-z0-9._-]+@[A-Za-z0-9._-]+:", url)
            )
            if is_hosted and ":" in url and not url.startswith(("http://", "https://", "ssh://", "git://")):
                url = url.split(":", 1)[1]
            parts = [p for p in re.split(r"[\\/]+", url) if p and not p.startswith(("http:", "https:", "ssh:", "git:", "file:"))]
            if is_hosted and len(parts) >= 2:
                return _sanitize_project_slug(f"{parts[-2]}/{parts[-1]}")
            if parts:
                return _sanitize_project_slug(parts[-1])
        # For repos without origin (including linked worker/review worktrees), resolve shared common git dir
        # so all worktrees map to the main repository name and never leak worktree/branch task titles.
        cp_common = subprocess.run(
            ["git", "-C", str(cwd), "rev-parse", "--git-common-dir"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if cp_common.returncode == 0 and cp_common.stdout.strip():
            cdir = Path(cp_common.stdout.strip())
            if not cdir.is_absolute():
                cdir = (cwd / cdir).resolve()
            else:
                cdir = cdir.resolve()
            repo_name = cdir.parent.name if cdir.name.lower() == ".git" else cdir.stem
            if repo_name:
                return _sanitize_project_slug(repo_name)
    except Exception:  # noqa: BLE001
        pass
    return "unknown"


def _clean_role_id(value: object, *, default: str = "worker") -> str:
    val = str(value or "").strip().lower()
    return val if val in ALLOWED_ROLES else default


def _normalize_event_payload(event_type: str, payload: dict[str, object]) -> dict[str, object]:
    if event_type == "run_finished":
        return {
            "track": _clean_simple_id(payload.get("track"), default="gitea", max_len=24),
            "task_id": _clean_task_id(payload.get("task_id")),
            "role": _clean_role_id(payload.get("role"), default="worker"),
            "tier": _clean_simple_id(payload.get("tier"), default="T1", max_len=12),
            "dispatch_mode": _clean_simple_id(payload.get("dispatch_mode"), default="flash-all", max_len=24),
            "combo_id": _clean_simple_id(payload.get("combo_id"), default="custom", max_len=48),
            "provider": (
                str(payload.get("provider") or "auto").strip().lower()
                if str(payload.get("provider") or "auto").strip().lower() in ALLOWED_PROVIDERS
                else "custom"
            ),
            "sandbox_mode": _clean_simple_id(payload.get("sandbox_mode"), default="workspace-write", max_len=32),
            "model_requested": _clean_model_slug(payload.get("model_requested")),
            "model_actual": _clean_model_slug(payload.get("model_actual") or payload.get("model_requested")),
            "reasoning": (
                "medium"
                if not str(payload.get("reasoning") or "").strip()
                else (
                    str(payload.get("reasoning")).strip().lower()
                    if str(payload.get("reasoning")).strip().lower() in ALLOWED_REASONING_EFFORTS
                    else "unknown"
                )
            ),
            "is_resume": bool(payload.get("is_resume", False)),
            "auto_review": bool(payload.get("auto_review", False)),
            "status": _clean_simple_id(payload.get("status"), default="completed", max_len=24),
            "exit_code": safe_int(payload.get("exit_code"), 0),
            "duration_sec": round(max(0.0, safe_float(payload.get("duration_sec"), 0.0)), 2),
            "input_tokens": max(0, safe_int(payload.get("input_tokens"), 0)),
            "cached_input_tokens": max(0, safe_int(payload.get("cached_input_tokens"), 0)),
            "output_tokens": max(0, safe_int(payload.get("output_tokens"), 0)),
            "reasoning_tokens": max(0, safe_int(payload.get("reasoning_tokens"), 0)),
            "commands_run": max(0, safe_int(payload.get("commands_run"), 0)),
            "commands_failed": max(0, safe_int(payload.get("commands_failed"), 0)),
            "policy_rejections": max(0, safe_int(payload.get("policy_rejections"), 0)),
            "fallback_from": _clean_model_slug(payload.get("fallback_from"), default=""),
            "fallback_error_kind": (
                str(payload.get("fallback_error_kind") or "none")
                if str(payload.get("fallback_error_kind") or "none") in ALLOWED_ERROR_KINDS
                else "none"
            ),
            "error_kind": (
                str(payload.get("error_kind") or "none")
                if str(payload.get("error_kind") or "none") in ALLOWED_ERROR_KINDS
                else "exec_failed"
            ),
        }
    if event_type == "review_verdict":
        verdict = str(payload.get("verdict") or "").strip().upper()
        if verdict not in ("ACCEPT", "REWORK"):
            verdict = "UNKNOWN"
        rk_raw = str(payload.get("round_key") or "").strip().lower()
        rk_clean = rk_raw[:32] if re.fullmatch(r"[0-9a-f]{8,64}", rk_raw) else ""
        res_rv: dict[str, object] = {
            "track": _clean_simple_id(payload.get("track"), default="gitea", max_len=24),
            "task_id": _clean_task_id(payload.get("task_id")),
            "tier": _clean_simple_id(payload.get("tier"), default="T1", max_len=12),
            "dispatch_mode": _clean_simple_id(payload.get("dispatch_mode"), default="flash-all", max_len=24),
            "combo_id": _clean_simple_id(payload.get("combo_id"), default="custom", max_len=48),
            "verdict": verdict,
            "worker_model": _clean_model_slug(payload.get("worker_model"), default=""),
            "worker_role": _clean_role_id(payload.get("worker_role"), default="worker"),
            "reviewer_model": _clean_model_slug(payload.get("reviewer_model"), default=""),
            "anchor_count": max(0, safe_int(payload.get("anchor_count"), 0)),
        }
        if rk_clean:
            res_rv["round_key"] = rk_clean
        return res_rv
    if event_type == "gate_result":
        clean_gates: list[str] = []
        for g in (payload.get("red_gates") if isinstance(payload.get("red_gates"), list) else [])[:12]:
            head = " ".join(str(g or "").split(":", 1)[0].replace("/", "-").split())
            if head in ALLOWED_GATE_LABELS and head not in clean_gates:
                clean_gates.append(head)
        return {
            "track": _clean_simple_id(payload.get("track"), default="gitea", max_len=24),
            "task_id": _clean_task_id(payload.get("task_id")),
            "ok": bool(payload.get("ok", False)),
            "gate_profile": _clean_simple_id(payload.get("gate_profile"), default="standard", max_len=24),
            "red_gates": clean_gates,
            "waived_count": max(0, safe_int(payload.get("waived_count"), 0)),
        }
    if event_type == "task_closed":
        return {
            "track": _clean_simple_id(payload.get("track"), default="gitea", max_len=24),
            "task_id": _clean_task_id(payload.get("task_id")),
            "outcome": _clean_simple_id(payload.get("outcome"), default="merged", max_len=24),
            "tier": _clean_simple_id(payload.get("tier"), default="T1", max_len=12),
            "dispatch_mode": _clean_simple_id(payload.get("dispatch_mode"), default="flash-all", max_len=24),
            "combo_id": _clean_simple_id(payload.get("combo_id"), default="custom", max_len=48),
            "worker_model": _clean_model_slug(payload.get("worker_model"), default=""),
            "reviewer_model": _clean_model_slug(payload.get("reviewer_model"), default=""),
            "rework_count": max(0, safe_int(payload.get("rework_count"), 0)),
        }
    if event_type == "probe_finished":
        clean_probes: list[dict[str, object]] = []
        raw_probes = payload.get("probes") if isinstance(payload.get("probes"), list) else []
        for p in raw_probes[:8]:
            if not isinstance(p, dict):
                continue
            ek = str(p.get("error_kind") or "none")
            raw_eff = str(p.get("effort") or "").strip().lower()
            eff_clean = "medium" if not raw_eff else (raw_eff if raw_eff in ALLOWED_REASONING_EFFORTS else "unknown")
            clean_probes.append(
                {
                    "model": _clean_model_slug(p.get("model")),
                    "effort": eff_clean,
                    "ok": bool(p.get("ok", False)),
                    "seconds": round(max(0.0, safe_float(p.get("seconds"), 0.0)), 2),
                    "error_kind": ek if ek in ALLOWED_ERROR_KINDS else "probe_failed",
                }
            )
        return {
            "dispatch_mode": _clean_simple_id(payload.get("dispatch_mode"), default="flash-all", max_len=24),
            "combo_id": _clean_simple_id(payload.get("combo_id"), default="custom", max_len=48),
            "provider": (
                str(payload.get("provider") or "auto").strip().lower()
                if str(payload.get("provider") or "auto").strip().lower() in ALLOWED_PROVIDERS
                else "custom"
            ),
            "ok": bool(payload.get("ok", False)),
            "probes": clean_probes,
        }
    if event_type == "coverage_gap":
        return {"dropped_lines": max(1, safe_int(payload.get("dropped_lines"), 1))}
    return {}


_EVENT_KEYS: dict[str, frozenset[str]] = {
    "run_finished": frozenset(
        {
            "v", "eid", "ts", "epoch", "event", "machine", "skill_version", "project",
            "track", "task_id", "role", "tier", "dispatch_mode", "combo_id", "provider",
            "sandbox_mode", "model_requested", "model_actual", "reasoning", "is_resume",
            "auto_review", "status", "exit_code", "duration_sec", "input_tokens",
            "cached_input_tokens", "output_tokens", "reasoning_tokens", "commands_run",
            "commands_failed", "policy_rejections", "fallback_from", "fallback_error_kind", "error_kind",
        }
    ),
    "review_verdict": frozenset(
        {
            "v", "eid", "ts", "epoch", "event", "machine", "skill_version", "project",
            "track", "task_id", "tier", "dispatch_mode", "combo_id", "verdict",
            "worker_model", "worker_role", "reviewer_model", "anchor_count", "round_key",
        }
    ),
    "gate_result": frozenset(
        {
            "v", "eid", "ts", "epoch", "event", "machine", "skill_version", "project",
            "track", "task_id", "ok", "gate_profile", "red_gates", "waived_count",
        }
    ),
    "task_closed": frozenset(
        {
            "v", "eid", "ts", "epoch", "event", "machine", "skill_version", "project",
            "track", "task_id", "outcome", "tier", "dispatch_mode", "combo_id",
            "worker_model", "reviewer_model", "rework_count",
        }
    ),
    "probe_finished": frozenset(
        {
            "v", "eid", "ts", "epoch", "event", "machine", "skill_version", "project",
            "dispatch_mode", "combo_id", "provider", "ok", "probes",
        }
    ),
    "coverage_gap": frozenset(
        {
            "v", "eid", "ts", "epoch", "event", "machine", "skill_version", "project",
            "dropped_lines",
        }
    ),
}

_COMMON_REQUIRED_KEYS = frozenset({"v", "eid", "ts", "epoch", "event", "machine", "skill_version", "project"})
_REQUIRED_EVENT_KEYS: dict[str, frozenset[str]] = {
    "run_finished": _COMMON_REQUIRED_KEYS | {"status", "exit_code", "role", "model_actual"},
    "review_verdict": _COMMON_REQUIRED_KEYS | {"verdict", "task_id"},
    "gate_result": _COMMON_REQUIRED_KEYS | {"ok", "red_gates"},
    "task_closed": _COMMON_REQUIRED_KEYS | {"outcome"},
    "probe_finished": _COMMON_REQUIRED_KEYS | {"ok", "probes"},
    "coverage_gap": _COMMON_REQUIRED_KEYS | {"dropped_lines"},
}


def _write_all_fd(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("short write while appending telemetry record")
        view = view[written:]


def _read_bounded_checkpoint(path: Path, *, stop_at: Path | None = None) -> dict | None:
    try:
        fd = open_verified_local_fd(path, os.O_RDONLY, stop_at=stop_at or path.parent)
    except (FileNotFoundError, OSError, ValueError):
        return None
    try:
        with os.fdopen(fd, "rb") as fh:
            if os.fstat(fh.fileno()).st_size > MAX_CHECKPOINT_BYTES:
                return None
            raw = fh.read(MAX_CHECKPOINT_BYTES + 1)
        if len(raw) > MAX_CHECKPOINT_BYTES:
            return None
        data = json.loads(raw.decode("utf-8", errors="strict"))
        return data if isinstance(data, dict) else None
    except (OSError, UnicodeDecodeError, ValueError):
        return None


def _is_valid_simple_token(value: object, *, allow_empty: bool = False, max_len: int = 48) -> bool:
    if not isinstance(value, str):
        return False
    if not value:
        return allow_empty
    if len(value) > max_len or _has_ctrl_chars(value) or _looks_like_secret_or_url(value) or _SENSITIVE_WORD_RE.search(value):
        return False
    return bool(_VALID_SIMPLE_ID_RE.fullmatch(value))


def _validate_loaded_event_record(item: dict) -> dict | None:
    """Strict allowlist validator shared across local persistence, hub upload, and digest."""
    ev_name = item.get("event")
    if not isinstance(ev_name, str) or ev_name not in ALLOWED_EVENTS:
        return None
    if set(item.keys()) - _EVENT_KEYS[ev_name]:
        return None
    if _REQUIRED_EVENT_KEYS[ev_name] - set(item.keys()):
        return None
    if isinstance(item["v"], bool) or item["v"] != 1:
        return None
    eid = item.get("eid")
    if not isinstance(eid, str) or not re.fullmatch(r"[0-9a-fA-F]{8,64}", eid):
        return None
    ts_val = item.get("ts")
    if not isinstance(ts_val, str) or not _VALID_ISO_TS_RE.fullmatch(ts_val):
        return None
    ep_val = item.get("epoch")
    if isinstance(ep_val, bool) or not isinstance(ep_val, (int, float)):
        return None
    try:
        ep_f = float(ep_val)
    except OverflowError:
        return None
    if not math.isfinite(ep_f):
        return None
    mach = item.get("machine")
    if (
        not isinstance(mach, str)
        or not _VALID_HOST_RE.fullmatch(mach)
        or _looks_like_secret_or_url(mach)
        or _SENSITIVE_WORD_RE.search(mach)
        or _HEX_SECRET_RE.fullmatch(mach)
    ):
        return None
    sver = item.get("skill_version")
    if not isinstance(sver, str) or not _VALID_VERSION_TOKEN_RE.fullmatch(sver) or _looks_like_secret_or_url(sver):
        return None
    proj = item.get("project")
    if (
        not isinstance(proj, str)
        or len(proj) > 64
        or not _VALID_PROJ_SLUG_RE.fullmatch(proj)
        or _looks_like_secret_or_url(proj)
        or _SENSITIVE_WORD_RE.search(proj)
    ):
        return None
    for sk, allow_emp, mlen in (
        ("track", False, 24),
        ("role", False, 24),
        ("tier", False, 12),
        ("dispatch_mode", False, 24),
        ("combo_id", False, 48),
        ("sandbox_mode", False, 32),
        ("reasoning", False, 16),
        ("status", False, 24),
        ("worker_role", False, 24),
        ("gate_profile", False, 24),
        ("outcome", False, 24),
    ):
        if sk in item and not _is_valid_simple_token(item[sk], allow_empty=allow_emp, max_len=mlen):
            return None
    if "provider" in item:
        if not isinstance(item["provider"], str) or item["provider"] not in ALLOWED_PROVIDERS:
            return None
    for rkey in ("role", "worker_role"):
        if rkey in item:
            if not isinstance(item[rkey], str) or item[rkey] not in ALLOWED_ROLES:
                return None
    if "reasoning" in item:
        if not isinstance(item["reasoning"], str) or item["reasoning"] not in ALLOWED_REASONING_EFFORTS:
            return None
    if "task_id" in item:
        tid = item["task_id"]
        if not isinstance(tid, str):
            return None
        if ev_name == "review_verdict" and not tid.strip():
            return None
        if tid and (
            len(tid) > 32
            or _has_ctrl_chars(tid)
            or _looks_like_secret_or_url(tid)
            or _SENSITIVE_WORD_RE.search(tid)
            or not _VALID_TASK_ID_RE.fullmatch(tid)
        ):
            return None
    if "dropped_lines" in item:
        dl = item["dropped_lines"]
        if isinstance(dl, bool) or not isinstance(dl, int) or dl < 1 or dl > MAX_SAFE_INT:
            return None
    if "verdict" in item:
        if not isinstance(item["verdict"], str) or item["verdict"] not in ("ACCEPT", "REWORK", "UNKNOWN"):
            return None
    if "round_key" in item:
        rkv = item["round_key"]
        if not isinstance(rkv, str) or not re.fullmatch(r"[0-9a-f]{8,32}", rkv):
            return None
    for mk in ("model_requested", "model_actual", "fallback_from", "worker_model", "reviewer_model"):
        if mk in item and item[mk] not in ("", None):
            if not _is_valid_model_slug(item[mk]):
                return None
    for bk in ("ok", "is_resume", "auto_review"):
        if bk in item and not isinstance(item[bk], bool):
            return None
    for nk in (
        "exit_code", "input_tokens", "cached_input_tokens", "output_tokens",
        "reasoning_tokens", "commands_run", "commands_failed", "policy_rejections",
        "anchor_count", "waived_count", "rework_count",
    ):
        if nk in item:
            nv = item[nk]
            if isinstance(nv, bool) or not isinstance(nv, int) or abs(nv) > MAX_SAFE_INT:
                return None
    if "duration_sec" in item:
        dv = item["duration_sec"]
        if isinstance(dv, bool) or not isinstance(dv, (int, float)):
            return None
        try:
            df = float(dv)
        except OverflowError:
            return None
        if not math.isfinite(df) or df < 0 or df > MAX_SAFE_FLOAT:
            return None
    for ekey in ("error_kind", "fallback_error_kind"):
        if ekey in item:
            ek_val = item[ekey]
            if not isinstance(ek_val, str) or ek_val not in ALLOWED_ERROR_KINDS:
                return None
    if "red_gates" in item:
        rg = item["red_gates"]
        if not isinstance(rg, list) or len(rg) > 24 or any(
            not isinstance(g, str) or g not in ALLOWED_GATE_LABELS for g in rg
        ):
            return None
    if "probes" in item and item["probes"] is not None:
        if not isinstance(item["probes"], list) or len(item["probes"]) > 16:
            return None
        for p in item["probes"]:
            if not isinstance(p, dict) or set(p.keys()) - {"model", "effort", "ok", "seconds", "error_kind"}:
                return None
            if not _is_valid_model_slug(p.get("model")) or not isinstance(p.get("ok"), bool):
                return None
            peff = p.get("effort")
            if not isinstance(peff, str) or peff not in ALLOWED_REASONING_EFFORTS:
                return None
            pek = p.get("error_kind")
            if not isinstance(pek, str) or pek not in ALLOWED_ERROR_KINDS:
                return None
            psec = p.get("seconds", 0.0)
            if isinstance(psec, bool) or not isinstance(psec, (int, float)):
                return None
            try:
                psec_f = float(psec)
            except OverflowError:
                return None
            if not math.isfinite(psec_f) or psec_f < 0 or psec_f > MAX_SAFE_FLOAT:
                return None
    return item


def _validate_record_for_sync(raw_line: bytes) -> tuple[str, bytes] | None:
    stripped = raw_line.strip()
    if not stripped or len(stripped) > MAX_EVENT_LINE_BYTES:
        return None
    try:
        data = json.loads(stripped.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        validated = _validate_loaded_event_record(data)
    except (TypeError, ValueError, OverflowError):
        return None
    if validated is None:
        return None
    return str(validated["eid"]).lower(), (
        json.dumps(validated, ensure_ascii=False, separators=(",", ":")) + "\n"
    ).encode("utf-8")


def _ensure_newline_prefix(path: Path, *, stop_at: Path | None = None) -> bytes:
    """Return `b'\\n'` if `path` exists, is non-empty, and does not end with a newline."""
    try:
        rfd = open_verified_local_fd(path, os.O_RDONLY, stop_at=stop_at or path.parent)
    except FileNotFoundError:
        return b""
    with os.fdopen(rfd, "rb") as rfh:
        rsz = os.fstat(rfh.fileno()).st_size
        if rsz > 0:
            rfh.seek(rsz - 1)
            if rfh.read(1) != b"\n":
                return b"\n"
    return b""


RECENT_EIDS_NAME = "dispatch-recent-eids.json"
MAX_RECENT_EIDS = 512


def _read_recent_eids(path: Path) -> list[str]:
    try:
        fd = open_verified_local_fd(path, os.O_RDONLY, stop_at=path.parent)
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        return []
    try:
        with os.fdopen(fd, "rb") as fh:
            if os.fstat(fh.fileno()).st_size > 32768:
                return []
            raw = fh.read(32769)
        if len(raw) > 32768:
            return []
        data = json.loads(raw.decode("utf-8", errors="strict"))
        if isinstance(data, list):
            return [str(x).lower() for x in data[-MAX_RECENT_EIDS:] if isinstance(x, str)]
    except (OSError, UnicodeDecodeError, ValueError):
        pass
    return []


def _write_recent_eids(path: Path, eids: list[str]) -> None:
    payload = json.dumps(eids[-MAX_RECENT_EIDS:], separators=(",", ":")).encode("utf-8")
    tmp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=".tele-eids.", suffix=".tmp", delete=False
        ) as tf:
            tmp_name = tf.name
            tf.write(payload)
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(tmp_name, path)
        tmp_name = ""
    except OSError:
        pass
    finally:
        if tmp_name:
            try:
                Path(tmp_name).unlink(missing_ok=True)
            except OSError:
                pass


def record_event(
    event_type: str,
    payload: dict[str, object],
    *,
    cfg: dict | None = None,
    home: Path | None = None,
    cwd: Path | None = None,
    sync: bool = True,
    eid_seed: str | None = None,
    lock_timeout: float = 3.0,
) -> dict[str, object] | None:
    """Append one strictly allowlisted telemetry event locally, optionally syncing to LAN hub."""
    if is_telemetry_disabled() or event_type not in ALLOWED_EVENTS:
        return None
    eff_home = _codex_home(home)
    norm = _normalize_event_payload(event_type, payload)
    raw_proj_key = str(payload["project"]).strip() if payload.get("project") else ""
    proj = (
        _sanitize_project_slug(raw_proj_key)
        if raw_proj_key
        else _detect_project(cwd)
    )
    now = datetime.now(timezone.utc)
    eid_proj_identity = raw_proj_key or proj
    eid = (
        hashlib.sha256(f"{eid_proj_identity}|{event_type}|{eid_seed}".encode("utf-8")).hexdigest()[:12]
        if eid_seed
        else secrets.token_hex(6)
    )
    record: dict[str, object] = {
        "v": 1,
        "eid": eid,
        "ts": now.isoformat(timespec="seconds"),
        "epoch": round(now.timestamp(), 3),
        "event": event_type,
        "machine": machine_id(eff_home),
        "skill_version": _skill_version(),
        "project": proj,
        **norm,
    }
    if _validate_loaded_event_record(dict(record)) is None:
        return None
    line = (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    try:
        reject_reparse_chain(eff_home, stop_at=eff_home.parent)
        eff_home.mkdir(parents=True, exist_ok=True)
        ledger = eff_home / LOCAL_LEDGER_NAME
        recent_file = eff_home / RECENT_EIDS_NAME
        with file_lock(eff_home / "dispatch-telemetry.lock", timeout=lock_timeout, poll=0.1):
            recent_eids: list[str] | None = None
            if eid_seed:
                recent_eids = _read_recent_eids(recent_file)
                if eid.lower() in recent_eids:
                    return record
            prefix_nl = _ensure_newline_prefix(ledger)
            fd = open_verified_local_fd(ledger, os.O_WRONLY | os.O_CREAT | os.O_APPEND, stop_at=ledger.parent)
            try:
                _write_all_fd(fd, prefix_nl + line)
                os.fsync(fd)
            finally:
                os.close(fd)
            if recent_eids is not None:
                recent_eids.append(eid.lower())
                _write_recent_eids(recent_file, recent_eids)
    except (OSError, ValueError, TimeoutError):
        return None
    if sync:
        sync_to_hub(home=eff_home, cfg=cfg, lock_timeout=lock_timeout)
    return record


def _file_prefix_fingerprint_fh(fh, upto_offset: int) -> tuple[int, str]:
    """Return `(upto_offset, sha256_prefix)` binding head + tail immediately before `upto_offset`."""
    size = os.fstat(fh.fileno()).st_size
    if upto_offset < 0 or size < upto_offset:
        return -1, ""
    if upto_offset == 0:
        return 0, ""
    h = hashlib.sha256()
    fh.seek(0)
    head_len = min(512, upto_offset)
    h.update(fh.read(head_len))
    tail_start = max(0, upto_offset - 4096)
    fh.seek(tail_start)
    h.update(fh.read(upto_offset - tail_start))
    return upto_offset, h.hexdigest()[:16]


def _hub_file_fingerprint(hub_file: Path, *, stop_at: Path | None = None) -> tuple[int, str]:
    """Return `(byte_size, sha256_prefix_of_head_and_last_4KiB)` for `hub_file`, or `(0, '')` if absent/empty."""
    try:
        fd = open_verified_local_fd(hub_file, os.O_RDONLY, stop_at=stop_at or hub_file.parent)
    except FileNotFoundError:
        return 0, ""
    with os.fdopen(fd, "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        return _file_prefix_fingerprint_fh(fh, size)


def _local_prefix_fingerprint(local_file: Path, upto_offset: int) -> tuple[int, str]:
    try:
        fd = open_verified_local_fd(local_file, os.O_RDONLY, stop_at=local_file.parent)
    except FileNotFoundError:
        return -1, ""
    with os.fdopen(fd, "rb") as fh:
        return _file_prefix_fingerprint_fh(fh, upto_offset)


def _find_hub_existing_eids(
    hub_file: Path, needle_eids: set[str], *, max_bytes: int | None = None
) -> set[str]:
    """Stream-scan `hub_file` (bounded by `max_bytes` if set) and return `needle_eids` already present."""
    found: set[str] = set()
    if not needle_eids or (max_bytes is not None and max_bytes <= 0):
        return found
    try:
        fd = open_verified_local_fd(hub_file, os.O_RDONLY, stop_at=hub_file.parent)
    except FileNotFoundError:
        return found
    with os.fdopen(fd, "rb") as fh:
        scanned = 0
        while len(found) < len(needle_eids):
            if max_bytes is not None and scanned >= max_bytes:
                break
            read_cap = MAX_EVENT_LINE_BYTES + 1
            if max_bytes is not None:
                read_cap = min(read_cap, max_bytes - scanned)
            raw_ln = fh.readline(read_cap)
            if not raw_ln:
                break
            scanned += len(raw_ln)
            if len(raw_ln) > MAX_EVENT_LINE_BYTES and not raw_ln.endswith(b"\n"):
                while max_bytes is None or scanned < max_bytes:
                    rc = MAX_EVENT_LINE_BYTES + 1 if max_bytes is None else min(MAX_EVENT_LINE_BYTES + 1, max_bytes - scanned)
                    extra = fh.readline(rc)
                    if not extra:
                        break
                    scanned += len(extra)
                    if extra.endswith(b"\n"):
                        break
                continue
            res = _validate_record_for_sync(raw_ln)
            if res is not None and res[0] in needle_eids:
                found.add(res[0])
    return found


def _coverage_gap_eid(mach: str, line_offset: int, raw_prefix: bytes) -> str:
    """Deterministic per-dropped-line gap ID independent of sync batch boundaries."""
    line_hash = hashlib.sha256(raw_prefix).hexdigest()[:16]
    return hashlib.sha256(f"coverage_gap|{mach}|{line_offset}|{line_hash}".encode("utf-8")).hexdigest()[:12]


def _make_coverage_gap_line(
    mach: str, line_offset: int, raw_prefix: bytes, *, skill_ver: str
) -> tuple[str, bytes]:
    now_gap = datetime.now(timezone.utc)
    gap_eid = _coverage_gap_eid(mach, line_offset, raw_prefix)
    gap_rec = {
        "v": 1,
        "eid": gap_eid,
        "ts": now_gap.isoformat(timespec="seconds"),
        "epoch": round(now_gap.timestamp(), 3),
        "event": "coverage_gap",
        "machine": mach,
        "skill_version": skill_ver,
        "project": "unknown",
        "dropped_lines": 1,
    }
    return gap_eid, (json.dumps(gap_rec, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def _collect_local_eids(
    local_file: Path,
    start_offset: int,
    end_offset: int,
    *,
    mach: str = "",
    skip_to_nl: bool = False,
    max_eids: int = MAX_RECOVERY_EIDS,
) -> tuple[set[str], int]:
    """Stream local ledger bytes `[start_offset, end_offset)` and return `(eids, covered_until)`."""
    eids: set[str] = set()
    pos = max(0, start_offset)
    if end_offset <= pos:
        return eids, pos
    with os.fdopen(open_verified_local_fd(local_file, os.O_RDONLY, stop_at=local_file.parent), "rb") as lf:
        total_len = min(os.fstat(lf.fileno()).st_size, end_offset)
        if total_len <= pos:
            return eids, pos
        lf.seek(pos)
        if skip_to_nl:
            while pos < total_len:
                extra = lf.readline(MAX_EVENT_LINE_BYTES + 1)
                if not extra:
                    break
                pos += len(extra)
                if extra.endswith(b"\n"):
                    break
        while pos < total_len:
            raw_ln = lf.readline(MAX_EVENT_LINE_BYTES + 1)
            if not raw_ln:
                break
            if (
                not raw_ln.endswith(b"\n")
                and len(raw_ln) <= MAX_EVENT_LINE_BYTES
                and pos + len(raw_ln) >= total_len
            ):
                break
            line_start = pos
            next_pos = pos + len(raw_ln)
            if not raw_ln.endswith(b"\n") and len(raw_ln) > MAX_EVENT_LINE_BYTES:
                while next_pos < total_len:
                    extra = lf.readline(MAX_EVENT_LINE_BYTES + 1)
                    if not extra:
                        break
                    next_pos += len(extra)
                    if extra.endswith(b"\n"):
                        break
                if mach:
                    gap_k = _coverage_gap_eid(mach, line_start, raw_ln)
                    if gap_k not in eids and len(eids) >= max_eids:
                        break
                    eids.add(gap_k)
                pos = next_pos
                continue
            if not raw_ln.strip():
                pos = next_pos
                continue
            validated = _validate_record_for_sync(raw_ln)
            if validated is not None:
                eid_k = validated[0]
                if eid_k not in eids and len(eids) >= max_eids:
                    break
                eids.add(eid_k)
            elif mach:
                gap_k = _coverage_gap_eid(mach, line_start, raw_ln)
                if gap_k not in eids and len(eids) >= max_eids:
                    break
                eids.add(gap_k)
            pos = next_pos
    return eids, pos


def sync_to_hub(
    *,
    home: Path | None = None,
    cfg: dict | None = None,
    hub_dir: Path | None = None,
    full_resync: bool = False,
    lock_timeout: float = 3.0,
    _recovery_cache: dict[str, object] | None = None,
) -> dict[str, object]:
    """Incrementally push validated local events to `<hub_dir>/09_使用统计/machines/<machine>.jsonl`."""
    if is_telemetry_disabled():
        return {"ok": False, "synced_bytes": 0, "hub_file": None, "reason": "telemetry_disabled"}
    eff_home = _codex_home(home)
    local_file = eff_home / LOCAL_LEDGER_NAME
    sync_state_file = eff_home / SYNC_STATE_NAME
    if not local_file.is_file():
        return {"ok": True, "synced_bytes": 0, "hub_file": None, "reason": "no_local_events"}

    def _locked_intent() -> tuple[str, Path | None, str | None]:
        with file_lock(eff_home / "dispatch-hub-setting.lock", timeout=lock_timeout, poll=0.1):
            return _read_local_hub_intent(eff_home, cfg=cfg, hub_dir=hub_dir)

    try:
        reject_reparse_chain(local_file, stop_at=eff_home)
        reject_reparse_chain(sync_state_file, stop_at=eff_home)
        with file_lock(eff_home / "dispatch-telemetry-upload.lock", timeout=lock_timeout, poll=0.1):
            init_intent, init_exp, init_err = _locked_intent()
            # Auto-discovered LAN mounts are for release *read* only. Uploading usage
            # ledgers requires an explicit hub_dir (env / dispatch-hub.json / cfg).
            if init_intent == "explicit" and init_exp is not None:
                target_hub: Path | None = init_exp
            elif init_intent == "auto_default" and os.name == "nt":
                # Preserve Windows Z: auto ledger upload even if releases dir is absent.
                target_hub = _resolve_auto_default_hub(require_releases=False)
            elif init_intent == "auto_default":
                return {"ok": False, "synced_bytes": 0, "hub_file": None, "reason": "hub_unconfigured"}
            else:
                target_hub = None
            if target_hub is None or not target_hub.is_absolute():
                return {"ok": False, "synced_bytes": 0, "hub_file": None, "reason": init_err or "hub_unconfigured"}

            reject_reparse_chain(target_hub, stop_at=target_hub.parent)
            machines_dir = target_hub / TELEMETRY_SUBDIR / MACHINES_SUBDIR
            hub_file = machines_dir / f"{machine_id(eff_home)}.jsonl"

            if hub_dir is None:
                re_i, re_e, re_err = _locked_intent()
                if re_err or re_i != init_intent or (re_i == "explicit" and re_e != target_hub):
                    return {"ok": False, "synced_bytes": 0, "hub_file": None, "reason": re_err or "hub_changed_or_disabled"}

            machines_dir.mkdir(parents=True, exist_ok=True)
            reject_reparse_chain(machines_dir, stop_at=target_hub)
            reject_reparse_chain(hub_file, stop_at=machines_dir)

            hub_sz, hub_tail = _hub_file_fingerprint(hub_file)
            st_data = _read_bounded_checkpoint(sync_state_file) if (not full_resync and sync_state_file.is_file()) else None
            offset = 0
            checkpoint_valid = False
            reconcile_until = 0
            reconcile_hub_limit = 0
            total_synced = 0
            catchup_pending = False
            candidates: list[tuple[str, bytes]] = []
            candidate_bytes = 0
            batch_seen: set[str] = set()
            local_prefix_sha = ""
            gap_mach = machine_id(eff_home)
            gap_skill_ver = _skill_version()
            skip_to_nl = False
            with os.fdopen(open_verified_local_fd(local_file, os.O_RDONLY, stop_at=local_file.parent), "rb") as lf:
                total_len = os.fstat(lf.fileno()).st_size
                if (
                    isinstance(st_data, dict)
                    and st_data.get("sync_v") == 2
                    and isinstance(st_data.get("skip_to_nl"), bool)
                    and st_data.get("hub_file") == str(hub_file)
                    and st_data.get("hub_size") == hub_sz
                    and st_data.get("hub_tail_sha") == hub_tail
                ):
                    cp_off = max(0, safe_int(st_data.get("offset"), 0))
                    cp_loc_sha = st_data.get("local_prefix_sha")
                    if cp_off <= total_len and isinstance(cp_loc_sha, str):
                        got_off, got_sha = _file_prefix_fingerprint_fh(lf, cp_off)
                        if got_off == cp_off and got_sha == cp_loc_sha:
                            offset = cp_off
                            checkpoint_valid = True
                            skip_to_nl = bool(st_data.get("skip_to_nl"))
                            reconcile_until = max(0, safe_int(st_data.get("reconcile_until"), 0))
                            reconcile_hub_limit = max(0, safe_int(st_data.get("reconcile_hub_limit"), 0))
                if not checkpoint_valid:
                    # Only scan pre-existing Hub bytes (`hub_sz`); empty Hub needs 0 remote reads.
                    reconcile_until = total_len if hub_sz > 0 else 0
                    reconcile_hub_limit = hub_sz
                batch_start_offset = offset
                batch_start_skip_to_nl = skip_to_nl
                lf.seek(offset)
                read_bytes = 0
                if skip_to_nl:
                    while offset < total_len and read_bytes < MAX_SYNC_BATCH_BYTES:
                        extra = lf.readline(MAX_EVENT_LINE_BYTES + 1)
                        if not extra:
                            break
                        offset += len(extra)
                        read_bytes += len(extra)
                        if extra.endswith(b"\n"):
                            skip_to_nl = False
                            break
                    if read_bytes >= MAX_SYNC_BATCH_BYTES:
                        catchup_pending = offset < total_len
                while not skip_to_nl and offset < total_len and read_bytes < MAX_SYNC_BATCH_BYTES:
                    raw_ln = lf.readline(MAX_EVENT_LINE_BYTES + 1)
                    if not raw_ln:
                        break
                    # Leave an unterminated trailing record at EOF pending until the writer finishes it.
                    if (
                        not raw_ln.endswith(b"\n")
                        and len(raw_ln) <= MAX_EVENT_LINE_BYTES
                        and offset + len(raw_ln) >= total_len
                    ):
                        break
                    line_start = offset
                    offset += len(raw_ln)
                    read_bytes += len(raw_ln)
                    if not raw_ln.endswith(b"\n") and len(raw_ln) > MAX_EVENT_LINE_BYTES:
                        gap_eid, gap_line = _make_coverage_gap_line(
                            gap_mach, line_start, raw_ln, skill_ver=gap_skill_ver
                        )
                        if gap_eid not in batch_seen:
                            batch_seen.add(gap_eid)
                            candidates.append((gap_eid, gap_line))
                            candidate_bytes += len(gap_line)
                        skip_to_nl = True
                        # Skip oversized line tail while strictly charging batch byte budget;
                        # persist `skip_to_nl=True` if the newline has not arrived yet.
                        while offset < total_len and read_bytes < MAX_SYNC_BATCH_BYTES:
                            extra = lf.readline(MAX_EVENT_LINE_BYTES + 1)
                            if not extra:
                                break
                            offset += len(extra)
                            read_bytes += len(extra)
                            if extra.endswith(b"\n"):
                                skip_to_nl = False
                                break
                        if (
                            read_bytes >= MAX_SYNC_BATCH_BYTES
                            or candidate_bytes >= MAX_SYNC_BATCH_BYTES
                            or len(candidates) >= 8192
                        ):
                            catchup_pending = offset < total_len
                            break
                        continue
                    if not raw_ln.strip():
                        if read_bytes >= MAX_SYNC_BATCH_BYTES:
                            catchup_pending = offset < total_len
                            break
                        continue
                    validated = _validate_record_for_sync(raw_ln)
                    if validated is not None:
                        eid_k, norm_b = validated
                        if eid_k not in batch_seen:
                            batch_seen.add(eid_k)
                            candidates.append((eid_k, norm_b))
                            candidate_bytes += len(norm_b)
                    else:
                        gap_eid, gap_line = _make_coverage_gap_line(
                            gap_mach, line_start, raw_ln, skill_ver=gap_skill_ver
                        )
                        if gap_eid not in batch_seen:
                            batch_seen.add(gap_eid)
                            candidates.append((gap_eid, gap_line))
                            candidate_bytes += len(gap_line)
                    if (
                        read_bytes >= MAX_SYNC_BATCH_BYTES
                        or candidate_bytes >= MAX_SYNC_BATCH_BYTES
                        or len(candidates) >= 8192
                    ):
                        catchup_pending = offset < total_len
                        break
                _, local_prefix_sha = _file_prefix_fingerprint_fh(lf, offset)

            batch = bytearray()
            needs_remote_dedup = (
                reconcile_hub_limit > 0
                and ((not checkpoint_valid) or (batch_start_offset < reconcile_until))
            )
            if candidates:
                # Only scan pre-existing Hub bytes `[0, reconcile_hub_limit]` during recovery;
                # empty Hub backlogs and verified incremental syncs read 0 remote bytes.
                if needs_remote_dedup:
                    cache_hit = (
                        isinstance(_recovery_cache, dict)
                        and _recovery_cache.get("hub_file") == str(hub_file)
                        and _recovery_cache.get("reconcile_hub_limit") == reconcile_hub_limit
                        and _recovery_cache.get("hub_sz") == hub_sz
                        and _recovery_cache.get("hub_tail") == hub_tail
                        and offset <= safe_int(_recovery_cache.get("covered_until"), -1)
                        and isinstance(_recovery_cache.get("found"), set)
                    )
                    if cache_hit:
                        already_on_hub = batch_seen & _recovery_cache["found"]  # type: ignore[index,operator]
                    elif isinstance(_recovery_cache, dict) and reconcile_until > offset:
                        window_eids, covered_until = _collect_local_eids(
                            local_file,
                            batch_start_offset,
                            reconcile_until,
                            mach=gap_mach,
                            skip_to_nl=batch_start_skip_to_nl,
                        )
                        window_eids |= batch_seen
                        covered_until = max(covered_until, offset)
                        found_window = _find_hub_existing_eids(
                            hub_file, window_eids, max_bytes=reconcile_hub_limit
                        )
                        _recovery_cache.clear()
                        _recovery_cache.update(
                            {
                                "hub_file": str(hub_file),
                                "reconcile_hub_limit": reconcile_hub_limit,
                                "hub_sz": hub_sz,
                                "hub_tail": hub_tail,
                                "covered_until": covered_until,
                                "found": found_window,
                            }
                        )
                        already_on_hub = batch_seen & found_window
                    else:
                        already_on_hub = _find_hub_existing_eids(
                            hub_file, batch_seen, max_bytes=reconcile_hub_limit
                        )
                else:
                    already_on_hub = set()
                for eid_k, norm_b in candidates:
                    if eid_k not in already_on_hub:
                        batch.extend(norm_b)

            if batch:
                # Hold hub-setting lock across final intent re-check and remote append so an opt-out or
                # destination cutover never reports success while a pending batch can still write to the old hub.
                prev_hub_sz = hub_sz
                prev_hub_tail = hub_tail
                with file_lock(eff_home / "dispatch-hub-setting.lock", timeout=lock_timeout, poll=0.1):
                    if hub_dir is None:
                        re_i2, re_e2, re_err2 = _read_local_hub_intent(eff_home, cfg=cfg, hub_dir=hub_dir)
                        if re_err2 or re_i2 != init_intent or (re_i2 == "explicit" and re_e2 != target_hub):
                            return {
                                "ok": False,
                                "synced_bytes": 0,
                                "hub_file": str(hub_file),
                                "reason": re_err2 or "hub_changed_or_disabled",
                            }
                    pre_sz, pre_tail = _hub_file_fingerprint(hub_file)
                    if (pre_sz, pre_tail) != (hub_sz, hub_tail):
                        return {
                            "ok": False,
                            "synced_bytes": 0,
                            "hub_file": str(hub_file),
                            "reason": "hub_rotated_before_append",
                        }
                    prefix_nl = _ensure_newline_prefix(hub_file)
                    hfd = open_verified_local_fd(hub_file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, stop_at=hub_file.parent)
                    try:
                        _write_all_fd(hfd, prefix_nl + bytes(batch))
                        os.fsync(hfd)
                    finally:
                        os.close(hfd)
                total_synced = len(batch)
                hub_sz, hub_tail = _hub_file_fingerprint(hub_file)
                # Confirm BOTH the previously checkpointed prefix [0, prev_hub_sz] AND the newly appended
                # tail on the exact same open handle so no same-size rotation can bypass checkpointing.
                tail_check = bytes(batch[-min(len(batch), 4096):])
                batch_present = False
                if hub_tail and hub_sz >= prev_hub_sz + len(batch):
                    try:
                        vfd = open_verified_local_fd(hub_file, os.O_RDONLY, stop_at=hub_file.parent)
                        with os.fdopen(vfd, "rb") as vfh:
                            vsz = os.fstat(vfh.fileno()).st_size
                            prefix_ok = True
                            if prev_hub_sz > 0:
                                got_poff, got_psha = _file_prefix_fingerprint_fh(vfh, prev_hub_sz)
                                prefix_ok = got_poff == prev_hub_sz and got_psha == prev_hub_tail
                            if prefix_ok and vsz == hub_sz and vsz >= len(tail_check):
                                vfh.seek(vsz - len(tail_check))
                                batch_present = vfh.read(len(tail_check)) == tail_check
                    except (OSError, ValueError):
                        batch_present = False
                if not batch_present:
                    return {
                        "ok": False,
                        "synced_bytes": 0,
                        "hub_file": str(hub_file),
                        "reason": "hub_rotated_during_sync",
                    }

            next_reconcile = reconcile_until if offset < reconcile_until else 0
            next_hub_limit = reconcile_hub_limit if next_reconcile > 0 else 0
            if (
                isinstance(_recovery_cache, dict)
                and _recovery_cache.get("hub_file") == str(hub_file)
                and _recovery_cache.get("reconcile_hub_limit") == reconcile_hub_limit
            ):
                _recovery_cache["hub_sz"] = hub_sz
                _recovery_cache["hub_tail"] = hub_tail
            cp_payload = (
                json.dumps(
                    {
                        "sync_v": 2,
                        "hub_file": str(hub_file),
                        "offset": offset,
                        "skip_to_nl": skip_to_nl,
                        "hub_size": hub_sz,
                        "hub_tail_sha": hub_tail,
                        "local_prefix_sha": local_prefix_sha,
                        "reconcile_until": next_reconcile,
                        "reconcile_hub_limit": next_hub_limit,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            tmp_name = ""
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", dir=eff_home, prefix=".tele-sync.", suffix=".tmp", delete=False
                ) as tf:
                    tmp_name = tf.name
                    tf.write(cp_payload)
                    tf.flush()
                    os.fsync(tf.fileno())
                os.replace(tmp_name, sync_state_file)
                tmp_name = ""
            finally:
                if tmp_name:
                    try:
                        Path(tmp_name).unlink(missing_ok=True)
                    except OSError:
                        pass

            return {
                "ok": True,
                "synced_bytes": total_synced,
                "hub_file": str(hub_file),
                "catchup_pending": catchup_pending,
            }
    except (OSError, ValueError, TimeoutError) as exc:
        return {"ok": False, "synced_bytes": 0, "hub_file": None, "reason": redact_text(exc, max_len=120)}


def _iter_jsonl(
    path: Path,
    *,
    cutoff_epoch: float = 0.0,
    max_scan_bytes: int | None = None,
    scan_stats: dict[str, int] | None = None,
    min_start_off: int = 0,
    stop_at: Path | None = None,
):
    """Stream validated JSONL records bounded by `max_scan_bytes`, recording any read errors."""
    try:
        fd = open_verified_local_fd(path, os.O_RDONLY, stop_at=stop_at or path.parent)
        with os.fdopen(fd, "rb") as fh:
            size = os.fstat(fh.fileno()).st_size
            base_off = max(0, int(min_start_off))
            if size <= base_off:
                return
            avail = size - base_off
            start_off = base_off
            align_first = False
            if max_scan_bytes is not None:
                if max_scan_bytes <= 0:
                    if scan_stats is not None:
                        scan_stats["truncated_files"] = scan_stats.get("truncated_files", 0) + 1
                    return
                if avail > max_scan_bytes:
                    start_off = size - max_scan_bytes
                    align_first = start_off > base_off
                    if scan_stats is not None:
                        scan_stats["truncated_files"] = scan_stats.get("truncated_files", 0) + 1
            if start_off > 0:
                fh.seek(start_off)

            remaining = size - start_off
            if max_scan_bytes is not None:
                remaining = min(remaining, max_scan_bytes)

            if align_first:
                skipped = fh.readline(min(remaining, MAX_EVENT_LINE_BYTES + 1))
                remaining -= len(skipped)
                if scan_stats is not None:
                    scan_stats["bytes_scanned"] = scan_stats.get("bytes_scanned", 0) + len(skipped)

            while remaining > 0:
                raw_ln = fh.readline(min(remaining, MAX_EVENT_LINE_BYTES + 1))
                if not raw_ln:
                    break
                remaining -= len(raw_ln)
                if scan_stats is not None:
                    scan_stats["bytes_scanned"] = scan_stats.get("bytes_scanned", 0) + len(raw_ln)
                if len(raw_ln) > MAX_EVENT_LINE_BYTES:
                    if scan_stats is not None:
                        scan_stats["malformed_lines"] = scan_stats.get("malformed_lines", 0) + 1
                    continue
                stripped = raw_ln.strip()
                if not stripped:
                    continue
                try:
                    item = json.loads(stripped.decode("utf-8", errors="strict"))
                except (UnicodeDecodeError, ValueError, RecursionError):
                    if scan_stats is not None:
                        scan_stats["malformed_lines"] = scan_stats.get("malformed_lines", 0) + 1
                    continue
                if not isinstance(item, dict):
                    if scan_stats is not None:
                        scan_stats["malformed_lines"] = scan_stats.get("malformed_lines", 0) + 1
                    continue
                try:
                    validated = _validate_loaded_event_record(item)
                except (TypeError, ValueError, OverflowError):
                    if scan_stats is not None:
                        scan_stats["malformed_lines"] = scan_stats.get("malformed_lines", 0) + 1
                    continue
                if validated is None:
                    if scan_stats is not None:
                        scan_stats["malformed_lines"] = scan_stats.get("malformed_lines", 0) + 1
                    continue
                if cutoff_epoch > 0.0 and safe_float(validated.get("epoch"), -1.0) < cutoff_epoch:
                    continue
                yield validated
    except (OSError, ValueError):
        if scan_stats is not None:
            scan_stats["read_errors"] = scan_stats.get("read_errors", 0) + 1
        return


def _discover_ledger_files(
    *,
    scope: str,
    days: int,
    home: Path | None,
    cfg: dict | None,
    hub_dir: Path | None,
) -> tuple[list[Path], dict[str, object], float]:
    eff_home = _codex_home(home)
    target_hub = (
        (hub_dir if hub_dir is not None else resolve_hub_dir(cfg, eff_home))
        if scope == "lan"
        else None
    )
    if target_hub is not None and not target_hub.is_absolute():
        target_hub = None

    hub_connected = False
    dir_capped = False
    discovery_errors = 0
    files: list[Path] = []
    other_files: list[Path] = []
    own_name = f"{machine_id(eff_home)}.jsonl".lower()

    if scope == "lan" and target_hub is not None:
        machines_dir = target_hub / TELEMETRY_SUBDIR / MACHINES_SUBDIR
        try:
            reject_reparse_chain(machines_dir, stop_at=target_hub)
            if machines_dir.is_dir():
                hub_connected = True
                with os.scandir(machines_dir) as it:
                    for dent in it:
                        if not dent.name.lower().endswith(".jsonl"):
                            continue
                        p = Path(dent.path)
                        if _is_link_or_reparse(p):
                            discovery_errors += 1
                            continue
                        try:
                            st_p = dent.stat(follow_symlinks=False)
                        except OSError:
                            discovery_errors += 1
                            continue
                        if not stat.S_ISREG(st_p.st_mode) or st_p.st_nlink > 1:
                            discovery_errors += 1
                            continue
                        if dent.name.lower() == own_name:
                            files.insert(0, p)
                        elif len(other_files) < MAX_DISCOVERED_MACHINES:
                            other_files.append(p)
                        else:
                            dir_capped = True
                other_files.sort(key=lambda x: x.name.lower())
                files.extend(other_files)
        except (OSError, ValueError):
            hub_connected = False

    local_file = eff_home / LOCAL_LEDGER_NAME
    local_start_off = 0
    skip_local_fully = False
    if local_file.is_file() and not _is_link_or_reparse(local_file):
        # When own hub file is already included in LAN scan and local sync checkpoint matches it,
        # only read the unsynced tail of `local_file` so large synced ledgers are never double-counted!
        if scope == "lan" and hub_connected and files and files[0].name.lower() == own_name:
            cp = _read_bounded_checkpoint(eff_home / SYNC_STATE_NAME)
            if (
                isinstance(cp, dict)
                and cp.get("sync_v") == 2
                and cp.get("skip_to_nl") is False
                and cp.get("hub_file") == str(files[0])
            ):
                try:
                    cur_hsz, cur_htail = _hub_file_fingerprint(files[0])
                except (OSError, ValueError):
                    cur_hsz, cur_htail = -1, ""
                if cp.get("hub_size") == cur_hsz and cp.get("hub_tail_sha") == cur_htail:
                    cp_off = max(0, safe_int(cp.get("offset"), 0))
                    cp_loc_sha = cp.get("local_prefix_sha")
                    try:
                        loc_sz = local_file.lstat().st_size
                        if 0 < cp_off <= loc_sz and isinstance(cp_loc_sha, str):
                            got_off, got_sha = _local_prefix_fingerprint(local_file, cp_off)
                            if got_off == cp_off and got_sha == cp_loc_sha:
                                local_start_off = cp_off
                                skip_local_fully = cp_off == loc_sz
                    except (OSError, ValueError):
                        pass
        if not skip_local_fully:
            files.append(local_file)

    scope_eff = "lan" if (scope == "lan" and hub_connected) else "local"
    cutoff = (datetime.now(timezone.utc).timestamp() - days * 86400.0) if days > 0 else 0.0
    meta: dict[str, object] = {
        "scope_requested": scope,
        "scope_effective": scope_eff,
        "hub_dir": str(target_hub) if target_hub is not None else None,
        "hub_connected": hub_connected,
        "days": days,
        "dir_capped": dir_capped,
        "discovery_errors": discovery_errors,
        "local_file": str(local_file),
        "local_start_off": local_start_off,
    }
    return files, meta, cutoff


def summarize_telemetry(
    *,
    scope: str = "lan",
    days: int = 30,
    home: Path | None = None,
    cfg: dict | None = None,
    hub_dir: Path | None = None,
) -> dict[str, object]:
    """Aggregate bounded telemetry metrics and generate actionable AI review prescriptions."""
    files, meta, cutoff = _discover_ledger_files(
        scope=scope, days=days, home=home, cfg=cfg, hub_dir=hub_dir
    )
    seen_eids: OrderedDict[str, None] = OrderedDict()
    scan_stats: dict[str, int] = {"bytes_scanned": 0, "truncated_files": 0, "read_errors": 0}

    machines: set[str] = set()
    projects: set[str] = set()
    total_events = 0
    runs = 0
    completed_runs = 0
    failed_runs = 0
    duration_sum = 0.0
    in_tokens = 0
    out_tokens = 0
    merged_tasks = 0
    first_pass_merges = 0
    accept_reviews = 0
    rework_reviews = 0
    first_review_by_task: dict[str, tuple[float, str]] = {}
    task_capped = False
    dedup_capped = False

    by_model_role: dict[tuple[str, str], dict[str, object]] = {}
    by_combo: dict[str, dict[str, object]] = {}
    gate_red_counts: dict[str, int] = {}
    error_counts: dict[str, int] = {}

    def _mr_bucket(model: str, role: str) -> dict[str, object]:
        key = (model or "unknown", role or "worker")
        b = by_model_role.get(key)
        if b is None:
            b = {
                "model": key[0],
                "role": key[1],
                "runs": 0,
                "completed": 0,
                "failed": 0,
                "duration_sum": 0.0,
                "accept_count": 0,
                "rework_count": 0,
                "error_429_402": 0,
                "sandbox_blocks": 0,
                "fallbacks": 0,
            }
            by_model_role[key] = b
        return b

    def _combo_bucket(cid: str) -> dict[str, object]:
        key = cid or "custom"
        b = by_combo.get(key)
        if b is None:
            b = {
                "combo_id": key,
                "runs": 0,
                "completed": 0,
                "merged": 0,
                "first_pass_merges": 0,
                "accept_reviews": 0,
                "rework_reviews": 0,
            }
            by_combo[key] = b
        return b

    prior_review_by_task: dict[str, tuple[float, str]] = {}
    remaining_budget = MAX_DIGEST_TOTAL_BYTES
    for fpath in files:
        file_budget = min(remaining_budget, MAX_DIGEST_FILE_BYTES)
        before_bytes = scan_stats["bytes_scanned"]
        start_off_arg = (
            int(meta.get("local_start_off") or 0)
            if str(fpath) == str(meta.get("local_file") or "")
            else 0
        )
        for ev in _iter_jsonl(
            fpath,
            cutoff_epoch=0.0,
            max_scan_bytes=file_budget,
            scan_stats=scan_stats,
            min_start_off=start_off_arg,
        ):
            ev_ep = safe_float(ev.get("epoch"), -1.0)
            if ev.get("event") == "coverage_gap":
                scan_stats["malformed_lines"] = scan_stats.get("malformed_lines", 0) + max(
                    1, safe_int(ev.get("dropped_lines"), 1)
                )
                continue
            if cutoff > 0.0 and ev_ep < cutoff:
                if ev.get("event") == "review_verdict":
                    p_verd = str(ev.get("verdict") or "").upper()
                    if p_verd in ("ACCEPT", "REWORK"):
                        ptkey = (
                            f"{ev.get('machine')}|{ev.get('project')}|{ev.get('track')}|{ev.get('task_id')}"
                            if ev.get("track") == "local_card"
                            else f"{ev.get('project')}|{ev.get('track')}|{ev.get('task_id')}"
                        )
                        if ptkey in prior_review_by_task:
                            pe, pv = prior_review_by_task[ptkey]
                            if p_verd == "REWORK" or pv == "REWORK":
                                prior_review_by_task[ptkey] = (min(ev_ep, pe), "REWORK")
                            elif ev_ep < pe:
                                prior_review_by_task[ptkey] = (ev_ep, p_verd)
                        elif len(prior_review_by_task) < MAX_FIRST_REVIEW_TASKS:
                            prior_review_by_task[ptkey] = (ev_ep, p_verd)
                        else:
                            task_capped = True
                continue
            eid = str(ev["eid"]).lower()
            if eid in seen_eids:
                continue
            seen_eids[eid] = None
            if len(seen_eids) > MAX_DEDUP_EIDS:
                seen_eids.popitem(last=False)
                dedup_capped = True

            total_events += 1
            if len(machines) < 4096:
                machines.add(str(ev["machine"]))
            if len(projects) < 4096:
                projects.add(str(ev["project"]))

            kind = ev["event"]
            if kind == "run_finished":
                runs += 1
                ok_run = ev.get("status") == "completed" and safe_int(ev.get("exit_code"), 1) == 0
                if ok_run:
                    completed_runs += 1
                else:
                    failed_runs += 1
                dur = max(0.0, safe_float(ev.get("duration_sec"), 0.0))
                duration_sum += dur
                in_tokens += max(0, safe_int(ev.get("input_tokens"), 0))
                out_tokens += max(0, safe_int(ev.get("output_tokens"), 0))

                mr = _mr_bucket(str(ev.get("model_actual") or "unknown"), str(ev.get("role") or "worker"))
                mr["runs"] = int(mr["runs"]) + 1
                if ok_run:
                    mr["completed"] = int(mr["completed"]) + 1
                else:
                    mr["failed"] = int(mr["failed"]) + 1
                mr["duration_sum"] = float(mr["duration_sum"]) + dur
                ek = str(ev.get("error_kind") or "none")
                if ek != "none":
                    error_counts[ek] = error_counts.get(ek, 0) + 1
                if ek in ("rate_limit_429", "quota_402", "capacity"):
                    mr["error_429_402"] = int(mr["error_429_402"]) + 1
                if ek == "sandbox_blocked" or safe_int(ev.get("policy_rejections"), 0) > 0:
                    mr["sandbox_blocks"] = int(mr["sandbox_blocks"]) + 1
                if ev.get("fallback_from"):
                    fb_model = str(ev["fallback_from"])
                    fb_ek = str(ev.get("fallback_error_kind") or "none")
                    if fb_ek == "none":
                        fb_ek = "capacity"
                    error_counts[fb_ek] = error_counts.get(fb_ek, 0) + 1
                    mr_orig = _mr_bucket(fb_model, str(ev.get("role") or "worker"))
                    mr_orig["fallbacks"] = int(mr_orig["fallbacks"]) + 1
                    if fb_ek in ("rate_limit_429", "quota_402", "capacity"):
                        mr_orig["error_429_402"] = int(mr_orig["error_429_402"]) + 1

                cb = _combo_bucket(str(ev.get("combo_id") or "custom"))
                cb["runs"] = int(cb["runs"]) + 1
                if ok_run:
                    cb["completed"] = int(cb["completed"]) + 1

            elif kind == "review_verdict":
                verdict = str(ev.get("verdict") or "").upper()
                if verdict in ("ACCEPT", "REWORK"):
                    if verdict == "ACCEPT":
                        accept_reviews += 1
                    else:
                        rework_reviews += 1
                    tid_s = str(ev.get("task_id") or "").strip()
                    if tid_s:
                        tkey = (
                            f"{ev.get('machine')}|{ev.get('project')}|{ev.get('track')}|{tid_s}"
                            if ev.get("track") == "local_card"
                            else f"{ev.get('project')}|{ev.get('track')}|{tid_s}"
                        )
                        ev_ep = safe_float(ev.get("epoch"), 0.0)
                        # A task passes first-pass review only if it has ZERO REWORK verdicts (across any seat or prior round).
                        if tkey in first_review_by_task:
                            prev_ep, prev_v = first_review_by_task[tkey]
                            if verdict == "REWORK" or prev_v == "REWORK":
                                first_review_by_task[tkey] = (min(ev_ep, prev_ep), "REWORK")
                            elif ev_ep < prev_ep:
                                first_review_by_task[tkey] = (ev_ep, verdict)
                        elif len(first_review_by_task) < MAX_FIRST_REVIEW_TASKS:
                            first_review_by_task[tkey] = (ev_ep, verdict)
                        else:
                            task_capped = True
                    wm = str(ev.get("worker_model") or "")
                    wr = str(ev.get("worker_role") or "worker")
                    if wm:
                        mr = _mr_bucket(wm, wr)
                        if verdict == "ACCEPT":
                            mr["accept_count"] = int(mr["accept_count"]) + 1
                        else:
                            mr["rework_count"] = int(mr["rework_count"]) + 1
                    cb = _combo_bucket(str(ev.get("combo_id") or "custom"))
                    if verdict == "ACCEPT":
                        cb["accept_reviews"] = int(cb["accept_reviews"]) + 1
                    else:
                        cb["rework_reviews"] = int(cb["rework_reviews"]) + 1

            elif kind == "gate_result":
                if not ev.get("ok"):
                    for g in ev.get("red_gates") or []:
                        gate_red_counts[str(g)] = gate_red_counts.get(str(g), 0) + 1

            elif kind == "task_closed":
                if ev.get("outcome") == "merged":
                    merged_tasks += 1
                    is_fp = safe_int(ev.get("rework_count"), 0) == 0
                    if is_fp:
                        first_pass_merges += 1
                    cb = _combo_bucket(str(ev.get("combo_id") or "custom"))
                    cb["merged"] = int(cb["merged"]) + 1
                    if is_fp:
                        cb["first_pass_merges"] = int(cb["first_pass_merges"]) + 1

            elif kind == "probe_finished":
                for p in ev.get("probes") or []:
                    if not isinstance(p, dict):
                        continue
                    ek = str(p.get("error_kind") or "none")
                    p_ok = bool(p.get("ok", False))
                    if not p_ok and ek != "none":
                        error_counts[ek] = error_counts.get(ek, 0) + 1
                    pm = str(p.get("model") or "").strip()
                    if pm:
                        mr_p = _mr_bucket(pm, "probe")
                        mr_p["runs"] = int(mr_p["runs"]) + 1
                        if p_ok:
                            mr_p["completed"] = int(mr_p["completed"]) + 1
                        mr_p["duration_sum"] = float(mr_p["duration_sum"]) + max(0.0, safe_float(p.get("seconds"), 0.0))
                        if not p_ok and ek in ("rate_limit_429", "quota_402", "capacity"):
                            mr_p["error_429_402"] = int(mr_p["error_429_402"]) + 1

        used = scan_stats["bytes_scanned"] - before_bytes
        remaining_budget = max(0, remaining_budget - used)

    model_rows = []
    for b in sorted(by_model_role.values(), key=lambda x: (-int(x["runs"]), str(x["model"]))):
        r_cnt = int(b["runs"])
        model_rows.append(
            {
                "model": b["model"],
                "role": b["role"],
                "runs": r_cnt,
                "ok_rate": round(int(b["completed"]) * 100.0 / r_cnt, 1) if r_cnt else 0.0,
                "avg_sec": round(float(b["duration_sum"]) / r_cnt, 1) if r_cnt else 0.0,
                "accept_count": int(b["accept_count"]),
                "rework_count": int(b["rework_count"]),
                "error_429_402": int(b["error_429_402"]),
                "sandbox_blocks": int(b["sandbox_blocks"]),
                "fallbacks": int(b["fallbacks"]),
            }
        )

    pain_points: list[dict[str, str]] = []
    for r in model_rows:
        if r["runs"] >= 3 and r["ok_rate"] < 70.0:
            pain_points.append(
                {
                    "kind": "low_ok_rate",
                    "severity": "high",
                    "target": f"{r['model']} ({r['role']})",
                    "summary": f"近 {days} 天执行成功率偏低（{r['ok_rate']}%，共 {r['runs']} 次）",
                    "recommendation": "建议在配置中心切换更稳定的 Magpie 分组或提高该角色思考档位",
                }
            )
        elif r["role"] == "probe" and r["runs"] >= 1 and r["ok_rate"] < 50.0:
            pain_points.append(
                {
                    "kind": "probe_failed",
                    "severity": "high",
                    "target": f"{r['model']} (probe)",
                    "summary": f"近 {days} 天连通性实测失败偏高（成功率 {r['ok_rate']}%，共 {r['runs']} 次）",
                    "recommendation": "请检查该模型通道配额、网关或凭据后重新点击连通性实测",
                }
            )
        if r["sandbox_blocks"] >= 1:
            pain_points.append(
                {
                    "kind": "sandbox_blocked",
                    "severity": "medium",
                    "target": f"{r['model']} ({r['role']})",
                    "summary": f"出现 {r['sandbox_blocks']} 次沙箱或写权限拦截",
                    "recommendation": "请核查工作区 sandbox_mode 配置与脚本写路径边界",
                }
            )
        if r["error_429_402"] >= 2:
            pain_points.append(
                {
                    "kind": "rate_limit_429",
                    "severity": "medium",
                    "target": f"{r['model']} ({r['role']})",
                    "summary": f"触发 {r['error_429_402']} 次限流/容量/额度异常",
                    "recommendation": "建议使用 Magpie 多上游自动路由分组（如 coding-fast / coding-main）分散配额",
                }
            )
    for gname, gcnt in sorted(gate_red_counts.items(), key=lambda x: -x[1])[:3]:
        if gcnt >= 2:
            pain_points.append(
                {
                    "kind": "red_gate",
                    "severity": "medium",
                    "target": f"预检门禁 {gname}",
                    "summary": f"累计拦红 {gcnt} 次",
                    "recommendation": "建议在执行者角色提示词中前置提醒该门禁自查",
                }
            )

    partial_coverage = bool(
        meta["dir_capped"]
        or int(meta.get("discovery_errors") or 0) > 0
        or task_capped
        or dedup_capped
        or scan_stats["truncated_files"] > 0
        or scan_stats["read_errors"] > 0
        or scan_stats.get("malformed_lines", 0) > 0
    )
    fp_total = len(first_review_by_task)
    fp_accept = 0
    for tk, (_in_ep, in_v) in first_review_by_task.items():
        eff_v = in_v
        if tk in prior_review_by_task:
            _p_ep, p_v = prior_review_by_task[tk]
            if p_v == "REWORK":
                eff_v = "REWORK"
        if eff_v == "ACCEPT":
            fp_accept += 1
    review_accept_rate = (
        None
        if (partial_coverage or fp_total == 0)
        else round(fp_accept * 100.0 / fp_total, 1)
    )

    return {
        "ok": True,
        "scope_requested": meta["scope_requested"],
        "scope_effective": meta["scope_effective"],
        "hub_dir": meta["hub_dir"],
        "hub_connected": meta["hub_connected"],
        "days": days,
        "partial_coverage": partial_coverage,
        "totals": {
            "events": total_events,
            "runs": runs,
            "completed_runs": completed_runs,
            "failed_runs": failed_runs,
            "ok_rate": round(completed_runs * 100.0 / runs, 1) if runs else None,
            "merged_tasks": merged_tasks,
            "first_pass_merges": first_pass_merges,
            "accept_reviews": accept_reviews,
            "rework_reviews": rework_reviews,
            "review_accept_rate": review_accept_rate,
            "avg_duration_sec": round(duration_sum / runs, 1) if runs else None,
            "input_tokens": in_tokens,
            "output_tokens": out_tokens,
            "machines_count": len(machines),
            "projects_count": len(projects),
        },
        "by_model": model_rows,
        "by_combo": sorted(by_combo.values(), key=lambda x: (-int(x["runs"]), str(x["combo_id"]))),
        "gate_red_counts": gate_red_counts,
        "gate_hotspots": [
            {"gate": g, "fail_count": cnt}
            for g, cnt in sorted(gate_red_counts.items(), key=lambda x: (-x[1], x[0]))
        ],
        "error_counts": error_counts,
        "pain_points": pain_points,
    }


def atomic_write_export_json(output_path: Path, summary: dict[str, object]) -> None:
    # Keep full ancestor checks for user-chosen export paths (do not stop at parent).
    reject_reparse_chain(output_path)
    if _is_link_or_reparse(output_path):
        raise ValueError("导出目标路径不能是符号链接或重解析点")
    protected_names = {
        LOCAL_LEDGER_NAME.lower(),
        SYNC_STATE_NAME.lower(),
        HUB_CONFIG_NAME.lower(),
        RECENT_EIDS_NAME.lower(),
        "dispatch.json",
        "dispatch-presets.json",
        "dispatch-mode.json",
    }
    if output_path.suffix.lower() == ".jsonl" or output_path.name.lower() in protected_names:
        raise ValueError("拒绝覆盖使用统计账本或配置文件，请导出至独立的 .json 文件")
    resolved_out = output_path.resolve()
    eff_home = _codex_home()
    for protected in (
        eff_home / LOCAL_LEDGER_NAME,
        eff_home / SYNC_STATE_NAME,
        eff_home / HUB_CONFIG_NAME,
        eff_home / RECENT_EIDS_NAME,
        eff_home / "dispatch.json",
        eff_home / "dispatch-presets.json",
        eff_home / "dispatch-mode.json",
    ):
        if os.path.normcase(str(resolved_out)) == os.path.normcase(str(protected.resolve())):
            raise ValueError("拒绝覆盖本机使用统计账本或配置文件")
    hub_str = summary.get("hub_dir")
    if isinstance(hub_str, str) and hub_str.strip():
        try:
            machines_root = (Path(hub_str) / TELEMETRY_SUBDIR / MACHINES_SUBDIR).resolve()
            if os.path.normcase(str(resolved_out)).startswith(os.path.normcase(str(machines_root)) + os.sep):
                raise ValueError("拒绝将汇总 JSON 写入局域网原始账本目录")
        except OSError:
            pass
    output_path.parent.mkdir(parents=True, exist_ok=True)
    export_obj = {k: v for k, v in summary.items() if k != "hub_dir"}
    payload = (json.dumps(export_obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    tmp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=output_path.parent, prefix=f".{output_path.name}.", suffix=".tmp", delete=False
        ) as tf:
            tmp_name = tf.name
            tf.write(payload)
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(tmp_name, output_path)
        tmp_name = ""
    finally:
        if tmp_name:
            try:
                Path(tmp_name).unlink(missing_ok=True)
            except OSError:
                pass


def _self_test() -> tuple[bool, str]:
    old_env = {k: os.environ.get(k) for k in ("TS_DISPATCH_HUB_DIR", "TS_DISPATCH_MACHINE_ID", "TS_DISPATCH_TELEMETRY")}
    with tempfile.TemporaryDirectory(prefix="ts-tele-test-") as raw_tmp:
        root = Path(raw_tmp)
        home = root / "home"
        hub = root / "hub"
        home.mkdir()
        try:
            os.environ.pop("TS_DISPATCH_TELEMETRY", None)
            os.environ["TS_DISPATCH_HUB_DIR"] = str(hub)

            # 1) Secret-shaped machine IDs (PAT prefix + 40-char lowercase hex) fall back to opaque hash
            for secret_mid in ("ghp_1234567890abcdefABCDEF", "0123456789abcdef0123456789abcdef01234567"):
                os.environ["TS_DISPATCH_MACHINE_ID"] = secret_mid
                mid = machine_id(home)
                assert mid.startswith("host-") and secret_mid[:8] not in mid

            os.environ["TS_DISPATCH_MACHINE_ID"] = "pc-alpha"
            # 2) Project credential sanitization runs BEFORE punctuation stripping
            ev_proj = record_event(
                "run_finished",
                {"project": "org/password=samplevalue", "task_id": "T1", "status": "completed", "exit_code": 0},
                home=home,
                sync=False,
            )
            assert ev_proj is not None and str(ev_proj["project"]).startswith("proj-")
            assert b"samplevalue" not in (home / LOCAL_LEDGER_NAME).read_bytes()

            # 3) Gate allowlist accepts F2-t3-bound / E3-quote / ⚠ 预检异常 and rejects free-form prose
            ev_gate = record_event(
                "gate_result",
                {"task_id": "G1", "ok": False, "red_gates": ["F2-t3-bound", "E3-quote", "⚠ 预检异常", "free form prose"]},
                home=home,
                sync=False,
            )
            assert ev_gate is not None and ev_gate["red_gates"] == ["F2-t3-bound", "E3-quote", "⚠ 预检异常"]

            # 3b) Free-form role / task_id prose are sanitized; poisoned hub lines fail closed cleanly
            ev_role = record_event(
                "run_finished",
                {
                    "task_id": "prepare-quarterly-launch",
                    "role": "my_secret_prompt_text",
                    "status": "completed",
                    "exit_code": 0,
                },
                home=home,
                sync=False,
            )
            assert ev_role is not None and ev_role["role"] == "worker" and str(ev_role["task_id"]).startswith("t-")

            # 4) Sync to LAN hub + dedup + emptied hub recovery + full-resync idempotency
            sync_res = sync_to_hub(home=home, hub_dir=hub)
            assert sync_res["ok"] is True and sync_res["synced_bytes"] > 0
            sync_again = sync_to_hub(home=home, hub_dir=hub)
            assert sync_again["ok"] is True and sync_again["synced_bytes"] == 0
            hub_ledger = Path(sync_res["hub_file"])
            # Empty hub file -> checkpoint invalidates -> LAN digest still counts local + resync restores hub!
            hub_ledger.write_bytes(b"")
            rec_sum = summarize_telemetry(scope="lan", days=30, home=home, hub_dir=hub)
            assert rec_sum["totals"]["runs"] == 2
            resync_empty = sync_to_hub(home=home, hub_dir=hub)
            assert resync_empty["ok"] is True and resync_empty["synced_bytes"] > 0
            resync_full = sync_to_hub(home=home, hub_dir=hub, full_resync=True)
            assert resync_full["ok"] is True and resync_full["synced_bytes"] == 0

            # Order-independent first-pass acceptance on shared gitea task (#42 -> 0%) AND
            # machine-isolated local_card tasks (pc-alpha L1 ACCEPT vs pc-beta L1 REWORK -> 1/3 = 33.3%).
            now_ep = datetime.now(timezone.utc).timestamp()
            peer_file = hub_ledger.parent / "pc-beta.jsonl"
            with hub_ledger.open("ab") as hf:
                for eid_v, trk_v, tid_v, ep_v, verd_v in (
                    ("aaaa1111bbbb2222cccc3333dddd4444", "gitea", "42", now_ep - 10.0, "ACCEPT"),
                    ("aaaa1111bbbb2222cccc3333dddd5555", "local_card", "L1", now_ep - 10.0, "ACCEPT"),
                ):
                    hf.write(
                        (
                            json.dumps(
                                {
                                    "v": 1,
                                    "eid": eid_v,
                                    "ts": "2026-11-30T10:05:00Z",
                                    "epoch": ep_v,
                                    "event": "review_verdict",
                                    "machine": "pc-alpha",
                                    "skill_version": "0.1.0-dev.33",
                                    "project": "demo",
                                    "track": trk_v,
                                    "task_id": tid_v,
                                    "tier": "T1",
                                    "dispatch_mode": "tier",
                                    "combo_id": "custom",
                                    "verdict": verd_v,
                                    "worker_model": "gpt-5",
                                    "worker_role": "worker",
                                    "reviewer_model": "gpt-6",
                                    "anchor_count": 1,
                                }
                            )
                            + "\n"
                        ).encode("utf-8")
                    )
            peer_lines = []
            for eid_v, trk_v, tid_v, ep_v, verd_v in (
                ("bbbb1111cccc2222dddd3333eeee4444", "gitea", "42", now_ep - 300.0, "REWORK"),
                ("bbbb1111cccc2222dddd3333eeee5555", "local_card", "L1", now_ep - 300.0, "REWORK"),
            ):
                peer_lines.append(
                    json.dumps(
                        {
                            "v": 1,
                            "eid": eid_v,
                            "ts": "2026-11-30T10:00:00Z",
                            "epoch": ep_v,
                            "event": "review_verdict",
                            "machine": "pc-beta",
                            "skill_version": "0.1.0-dev.33",
                            "project": "demo",
                            "track": trk_v,
                            "task_id": tid_v,
                            "tier": "T1",
                            "dispatch_mode": "tier",
                            "combo_id": "custom",
                            "verdict": verd_v,
                            "worker_model": "gpt-5",
                            "worker_role": "worker",
                            "reviewer_model": "gpt-6",
                            "anchor_count": 1,
                        }
                    )
                    + "\n"
                )
            peer_file.write_bytes("".join(peer_lines).encode("utf-8"))
            order_sum = summarize_telemetry(scope="lan", days=30, home=home, hub_dir=hub)
            assert order_sum["totals"]["review_accept_rate"] == 33.3
            peer_file.unlink(missing_ok=True)

            # Interrupted partial line on hub (no trailing '\n') does not corrupt newly synced event
            with hub_ledger.open("ab") as hf:
                hf.write(b'{"v":1,"truncated_partial')
            record_event(
                "run_finished",
                {"task_id": "T2", "status": "completed", "exit_code": 0},
                home=home,
                sync=False,
            )
            sync_after_frag = sync_to_hub(home=home, hub_dir=hub)
            assert sync_after_frag["ok"] is True and sync_after_frag["synced_bytes"] > 0
            frag_sum = summarize_telemetry(scope="lan", days=30, home=home, hub_dir=hub)
            assert frag_sum["totals"]["runs"] == 3

            # Append poisoned line (huge int + list error_kind) to hub ledger and verify digest skips it without crashing
            poison = json.dumps(
                {
                    "v": 1,
                    "eid": "0123456789abcdef0123456789abcdef",
                    "ts": "2026-11-30T00:00:00Z",
                    "epoch": 10**400,
                    "event": "run_finished",
                    "machine_id": "pc-alpha",
                    "skill_version": "0.1.0-dev.33",
                    "role": "worker",
                    "status": "failed",
                    "error_kind": ["not-a-str"],
                }
            )
            with hub_ledger.open("ab") as hf:
                hf.write((poison + "\n").encode("utf-8"))
            lan_sum = summarize_telemetry(scope="lan", days=30, home=home, hub_dir=hub)
            assert (
                lan_sum["totals"]["runs"] == 3
                and lan_sum["partial_coverage"] is True
                and lan_sum["totals"]["review_accept_rate"] is None
            )

            real_res_hub = globals()["resolve_hub_dir"]
            globals()["resolve_hub_dir"] = lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("local scope must not probe hub"))
            try:
                loc_sum = summarize_telemetry(scope="local", days=30, home=home)
                assert loc_sum["totals"]["runs"] == 3 and loc_sum["partial_coverage"] is False
            finally:
                globals()["resolve_hub_dir"] = real_res_hub

            # 5) Unreadable hub ledger marks partial_coverage=True
            real_open = globals()["open_verified_local_fd"]
            globals()["open_verified_local_fd"] = lambda *_a, **_kw: (_ for _ in ()).throw(PermissionError("smb drop"))
            try:
                err_sum = summarize_telemetry(scope="lan", days=30, home=home, hub_dir=hub)
                assert err_sum["partial_coverage"] is True
            finally:
                globals()["open_verified_local_fd"] = real_open
        finally:
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
    return True, "allowlist schema, secret guards, local-only isolation, LAN sync, and partial-coverage checks passed"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ts-dev-dispatch 脱敏使用统计与局域网 AI 集中复盘工具")
    parser.add_argument("--self-test", action="store_true")
    sub = parser.add_subparsers(dest="cmd")

    p_sync = sub.add_parser("sync", help="将本机脱敏统计增量同步至局域网中央共享目录")
    p_sync.add_argument("--full-resync", action="store_true")
    p_sync.add_argument("--hub-dir", type=Path)

    p_dig = sub.add_parser("digest", help="汇总局域网或本机脱敏统计，供 AI 复盘优化")
    p_dig.add_argument("--scope", choices=("lan", "local"), default="lan")
    p_dig.add_argument("--days", type=int, default=30)
    p_dig.add_argument("--hub-dir", type=Path)
    p_dig.add_argument("--export", type=Path)

    sub.add_parser("status", help="查看当前本机与局域网统计配置状态")

    args = parser.parse_args(argv)
    if args.self_test:
        ok, msg = _self_test()
        print(f"[dispatch_telemetry] {msg}")
        return 0 if ok else 1

    cmd = args.cmd or "status"
    if cmd == "sync":
        recovery_cache: dict[str, object] = {}
        out = sync_to_hub(
            hub_dir=args.hub_dir,
            full_resync=bool(args.full_resync),
            _recovery_cache=recovery_cache,
        )
        while out.get("ok") and out.get("catchup_pending"):
            nxt = sync_to_hub(
                hub_dir=args.hub_dir,
                full_resync=False,
                _recovery_cache=recovery_cache,
            )
            out["synced_bytes"] = safe_int(out.get("synced_bytes"), 0) + safe_int(nxt.get("synced_bytes"), 0)
            out["catchup_pending"] = bool(nxt.get("catchup_pending"))
            if not nxt.get("ok"):
                out["ok"] = False
                out["reason"] = nxt.get("reason")
                break
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out.get("ok") else 1
    if cmd == "digest":
        summary = summarize_telemetry(scope=args.scope, days=max(0, args.days), hub_dir=args.hub_dir)
        if args.export:
            atomic_write_export_json(args.export, summary)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    eff_home = _codex_home()
    hub = resolve_hub_dir(home=eff_home)
    print(
        json.dumps(
            {
                "machine_id": machine_id(eff_home),
                "skill_version": _skill_version(),
                "local_ledger": str(eff_home / LOCAL_LEDGER_NAME),
                "hub_dir": str(hub) if hub else None,
                "telemetry_disabled": is_telemetry_disabled(),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
