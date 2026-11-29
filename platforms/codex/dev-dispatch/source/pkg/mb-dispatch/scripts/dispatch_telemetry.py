# -*- coding: utf-8 -*-
"""Zero-token mechanical telemetry ledger and LAN central aggregator for AI meta-review.

Design guarantees:
1. Zero AI token overhead & sub-millisecond local write: records sanitized lifecycle metrics
   (`run_finished`, `review_verdict`, `gate_result`, `task_closed`, `probe_finished`) to
   `<CODEX_HOME>/dispatch-telemetry.jsonl` at process boundary.
2. Lock-free multi-machine LAN aggregation on shared storage (`09_使用统计/machines/<machine>.jsonl`):
   every machine appends exclusively to its own per-host JSONL file with byte-offset catch-up,
   avoiding SMB shared-SQLite corruption while letting any workstation or AI meta-reviewer
   aggregate all LAN machines in milliseconds.
3. Strict secret & content privacy: never stores source code, prompts, or credentials; all text
   snippets pass through `redact_text` and length caps before touching disk.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import re
import secrets
import subprocess
import time
from pathlib import Path

from dispatch_lock import file_lock

TELEMETRY_SUBDIR = "09_使用统计"
MACHINES_SUBDIR = "machines"
LOCAL_LEDGER_NAME = "dispatch-telemetry.jsonl"
LOCAL_SYNC_NAME = "dispatch-telemetry.sync.json"
DEFAULT_Z_HUB = r"Z:\10_Projects\mb-dispatch-maintenance"

_URL_CRED_RE = re.compile(r"(https?://)[^/\s@]+@")
_BEARER_RE = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}")
_SK_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b")
_KV_SECRET_RE = re.compile(
    r"(?i)\b(api[_-]?key|secret|password|passwd|(?:[a-z0-9_-]*[_-])?token|private[_-]?key|authorization)"
    r"(\s*[:=]\s*[\"']?)[A-Za-z0-9_./+=-]{6,}([\"']?)"
)
_SAFE_HOST_RE = re.compile(r"[^A-Za-z0-9_-]+")
_SAFE_PROJ_RE = re.compile(r"[^A-Za-z0-9._/-]+")


def _codex_home(home: Path | None = None) -> Path:
    if home is not None:
        return home
    configured = os.environ.get("CODEX_HOME")
    return Path(configured).expanduser() if configured else Path.home() / ".codex"


def _is_default_codex_home(home: Path) -> bool:
    try:
        return os.path.normcase(str(home.resolve())) == os.path.normcase(
            str((Path.home() / ".codex").resolve())
        )
    except OSError:
        return False


def _skill_version() -> str:
    here = Path(__file__).resolve()
    for anc in (here.parent, *here.parents):
        rel = anc / "RELEASE.json"
        if rel.is_file():
            try:
                data = json.loads(rel.read_text(encoding="utf-8"))
                ver = str(data.get("version") or "").strip()
                if ver:
                    return ver
            except (OSError, ValueError, TypeError):
                pass
    return "unknown"


def machine_id() -> str:
    override = os.environ.get("TS_DISPATCH_MACHINE_ID", "").strip()
    if override:
        cleaned = _SAFE_HOST_RE.sub("-", override).strip("-_")[:40]
        if cleaned:
            return cleaned
    raw_host = platform.node() or os.environ.get("COMPUTERNAME") or "host"
    clean_host = _SAFE_HOST_RE.sub("-", raw_host).strip("-_").lower()[:24] or "host"
    try:
        anchor = f"{raw_host.lower()}|{os.path.normcase(str(Path.home()))}"
    except OSError:
        anchor = raw_host.lower()
    short_hash = hashlib.sha256(anchor.encode("utf-8")).hexdigest()[:8]
    return f"{clean_host}-{short_hash}"


def redact_text(value: object, *, max_len: int = 240) -> str:
    text = str(value or "")
    if not text:
        return ""
    text = _URL_CRED_RE.sub(r"\1***@", text)
    text = _BEARER_RE.sub(r"\1 [REDACTED]", text)
    text = _SK_RE.sub("sk-[REDACTED]", text)
    text = _KV_SECRET_RE.sub(r"\1\2[REDACTED]\3", text)
    text = " ".join(text.split())
    if len(text) > max_len:
        return text[: max_len - 1] + "…"
    return text


def sanitize_project(raw: str | None = None, *, cwd: Path | None = None) -> str:
    candidate = (raw or "").strip()
    if not candidate and cwd is not None:
        try:
            cp = subprocess.run(
                ["git", "-C", str(cwd), "remote", "get-url", "origin"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2,
                check=False,
            )
            if cp.returncode == 0 and cp.stdout.strip():
                url = _URL_CRED_RE.sub("", cp.stdout.strip()).rstrip("/")
                if url.endswith(".git"):
                    url = url[:-4]
                parts = [p for p in re.split(r"[:/]+", url) if p and p not in ("http", "https", "ssh", "git")]
                if len(parts) >= 2:
                    candidate = f"{parts[-2]}/{parts[-1]}"
        except (OSError, subprocess.SubprocessError):
            pass
        if not candidate:
            candidate = cwd.resolve().name
    cleaned = _SAFE_PROJ_RE.sub("-", candidate).strip("./-")
    return cleaned[:64] or "unknown"


def classify_error(
    error_text: str,
    *,
    policy_rejections: int = 0,
    exit_code: int = 0,
    completed: bool = True,
) -> str:
    if exit_code == 0 and completed and policy_rejections == 0 and not error_text:
        return "none"
    low = (error_text or "").lower()
    if policy_rejections > 0 or any(
        token in low
        for token in (
            "blocked by policy",
            "permission denied",
            "access to the path",
            "access is denied",
            "read-only",
            "rejected by user approval",
        )
    ):
        return "sandbox_blocked"
    if "429" in low or "too many requests" in low or "rate limit" in low:
        return "rate_limit_429"
    if "402" in low or "payment required" in low or "quota" in low:
        return "quota_402"
    if "selected model is at capacity" in low or "at capacity" in low:
        return "capacity"
    if "timeout" in low or "timed out" in low:
        return "timeout"
    if "without a turn.completed" in low:
        return "no_turn_completed"
    return "exec_failed" if (exit_code != 0 or not completed or error_text) else "none"


def _resolve_windows_unc(path_str: str) -> Path:
    """Resolve mapped drive path (e.g. Z:\\...) to UNC share dynamically when available."""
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


def resolve_hub_dir(cfg: dict | None = None, home: Path | None = None) -> Path | None:
    """Return central LAN hub directory, or None when disabled/isolated in tests."""
    env_val = os.environ.get("TS_DISPATCH_HUB_DIR")
    if env_val is not None:
        trimmed = env_val.strip()
        if not trimmed or trimmed.lower() in ("off", "none", "0", "false"):
            return None
        return Path(trimmed).expanduser()

    cfg_val = (cfg or {}).get("hub_dir")
    if isinstance(cfg_val, str) and cfg_val.strip():
        trimmed = cfg_val.strip()
        if trimmed.lower() in ("off", "none"):
            return None
        return Path(trimmed).expanduser()

    eff_home = _codex_home(home)
    if not _is_default_codex_home(eff_home):
        return None

    if os.name == "nt":
        resolved = _resolve_windows_unc(DEFAULT_Z_HUB)
        try:
            if resolved.exists() or resolved.parent.exists():
                return resolved
        except OSError:
            pass
    return None


def local_ledger_path(home: Path | None = None) -> Path:
    return _codex_home(home) / LOCAL_LEDGER_NAME


def sync_to_hub(
    *,
    home: Path | None = None,
    cfg: dict | None = None,
    hub_dir: Path | None = None,
) -> dict[str, object]:
    """Incrementally append unsynced local JSONL lines to `<hub>/09_使用统计/machines/<machine>.jsonl`."""
    eff_home = _codex_home(home)
    local_file = eff_home / LOCAL_LEDGER_NAME
    if not local_file.is_file():
        return {"ok": True, "synced_bytes": 0, "hub_file": None}

    target_hub = hub_dir if hub_dir is not None else resolve_hub_dir(cfg, eff_home)
    if target_hub is None:
        return {"ok": False, "synced_bytes": 0, "hub_file": None, "reason": "hub_unconfigured"}

    sync_state_file = eff_home / LOCAL_SYNC_NAME
    mid = machine_id()
    try:
        machines_dir = target_hub / TELEMETRY_SUBDIR / MACHINES_SUBDIR
        machines_dir.mkdir(parents=True, exist_ok=True)
        hub_file = machines_dir / f"{mid}.jsonl"

        with file_lock(eff_home / "dispatch-telemetry.lock"):
            raw_bytes = local_file.read_bytes()
            total_len = len(raw_bytes)
            offset = 0
            if sync_state_file.is_file():
                try:
                    st = json.loads(sync_state_file.read_text(encoding="utf-8"))
                    if st.get("hub_file") == str(hub_file) and isinstance(st.get("offset"), int):
                        offset = st["offset"]
                except (OSError, ValueError, TypeError):
                    offset = 0
            if offset < 0 or offset > total_len or (offset > 0 and not hub_file.is_file()):
                offset = 0
            chunk = raw_bytes[offset:]
            last_nl = chunk.rfind(b"\n")
            if last_nl < 0:
                return {"ok": True, "synced_bytes": 0, "hub_file": str(hub_file)}
            to_write = chunk[: last_nl + 1]
            with hub_file.open("ab") as hf:
                hf.write(to_write)
                hf.flush()
            new_offset = offset + len(to_write)
            tmp = sync_state_file.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(
                    {"hub_file": str(hub_file), "offset": new_offset, "updated_at": time.time()},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            os.replace(tmp, sync_state_file)
            return {"ok": True, "synced_bytes": len(to_write), "hub_file": str(hub_file)}
    except OSError as exc:
        return {"ok": False, "synced_bytes": 0, "hub_file": None, "reason": redact_text(exc, max_len=120)}


def record_event(
    event_type: str,
    payload: dict[str, object],
    *,
    home: Path | None = None,
    cfg: dict | None = None,
    cwd: Path | None = None,
    sync: bool = True,
) -> dict[str, object] | None:
    """Append one sanitized telemetry event locally and best-effort sync to LAN hub."""
    eff_home = _codex_home(home)
    now = dt.datetime.now().astimezone()
    clean_payload: dict[str, object] = {}
    for k, v in payload.items():
        if isinstance(v, str):
            clean_payload[k] = redact_text(v, max_len=240)
        elif isinstance(v, list):
            clean_payload[k] = [
                redact_text(item, max_len=120) if isinstance(item, str) else item
                for item in v[:16]
            ]
        else:
            clean_payload[k] = v

    proj = sanitize_project(str(clean_payload.pop("project", "") or ""), cwd=cwd)
    record = {
        "v": 1,
        "eid": secrets.token_hex(6),
        "ts": now.isoformat(timespec="seconds"),
        "epoch": round(now.timestamp(), 3),
        "event": event_type,
        "machine": machine_id(),
        "skill_version": _skill_version(),
        "project": proj,
        **clean_payload,
    }
    line = (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    try:
        eff_home.mkdir(parents=True, exist_ok=True)
        ledger = eff_home / LOCAL_LEDGER_NAME
        with file_lock(eff_home / "dispatch-telemetry.lock"):
            with ledger.open("ab") as lf:
                lf.write(line)
                lf.flush()
    except OSError:
        return None

    if sync:
        sync_to_hub(home=eff_home, cfg=cfg)
    return record


def _iter_jsonl(path: Path):
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    item = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(item, dict) and isinstance(item.get("event"), str):
                    yield item
    except OSError:
        return


def load_events(
    *,
    scope: str = "lan",
    days: int = 30,
    home: Path | None = None,
    cfg: dict | None = None,
    hub_dir: Path | None = None,
) -> tuple[list[dict], dict[str, object]]:
    eff_home = _codex_home(home)
    target_hub = hub_dir if hub_dir is not None else resolve_hub_dir(cfg, eff_home)
    hub_connected = False
    files: list[Path] = []

    if scope == "lan" and target_hub is not None:
        sync_to_hub(home=eff_home, cfg=cfg, hub_dir=target_hub)
        machines_dir = target_hub / TELEMETRY_SUBDIR / MACHINES_SUBDIR
        try:
            if machines_dir.is_dir():
                hub_connected = True
                files.extend(sorted(machines_dir.glob("*.jsonl")))
            elif target_hub.is_dir():
                hub_connected = True
        except OSError:
            hub_connected = False

    local_file = eff_home / LOCAL_LEDGER_NAME
    if local_file.is_file():
        files.append(local_file)

    cutoff = (time.time() - days * 86400.0) if days > 0 else 0.0
    seen_eids: set[str] = set()
    events: list[dict] = []
    for fpath in files:
        for ev in _iter_jsonl(fpath):
            eid = str(ev.get("eid") or "")
            if not eid:
                eid = hashlib.sha256(
                    json.dumps(ev, sort_keys=True, ensure_ascii=False).encode("utf-8")
                ).hexdigest()[:12]
            if eid in seen_eids:
                continue
            epoch = ev.get("epoch")
            if isinstance(epoch, (int, float)) and cutoff and epoch < cutoff:
                continue
            seen_eids.add(eid)
            events.append(ev)

    events.sort(key=lambda x: float(x.get("epoch") or 0.0))
    eff_scope = "lan" if (scope == "lan" and hub_connected) else "local"
    meta = {
        "scope_requested": scope,
        "scope_effective": eff_scope,
        "hub_dir": str(target_hub / TELEMETRY_SUBDIR) if target_hub is not None else None,
        "hub_connected": hub_connected,
        "days": days,
    }
    return events, meta


def summarize_telemetry(
    *,
    scope: str = "lan",
    days: int = 30,
    home: Path | None = None,
    cfg: dict | None = None,
    hub_dir: Path | None = None,
) -> dict[str, object]:
    events, meta = load_events(scope=scope, days=days, home=home, cfg=cfg, hub_dir=hub_dir)
    machines: set[str] = set()
    projects: set[str] = set()

    runs = 0
    completed_runs = 0
    failed_runs = 0
    durations: list[float] = []
    total_in_tok = 0
    total_out_tok = 0
    merged_tasks = 0
    accept_reviews = 0
    rework_reviews = 0
    first_pass_merges = 0

    model_buckets: dict[tuple[str, str], dict] = {}
    combo_buckets: dict[tuple[str, str], dict] = {}
    gate_fails: dict[str, int] = {}
    recent_failures: list[dict] = []

    for ev in events:
        m_name = str(ev.get("machine") or "")
        if m_name:
            machines.add(m_name)
        p_name = str(ev.get("project") or "")
        if p_name and p_name != "unknown":
            projects.add(p_name)

        kind = ev.get("event")
        if kind == "run_finished":
            runs += 1
            ok = ev.get("status") == "completed" and int(ev.get("exit_code") or 0) == 0
            if ok:
                completed_runs += 1
            else:
                failed_runs += 1
            dur = float(ev.get("duration_sec") or 0.0)
            if dur > 0:
                durations.append(dur)
            in_t = int(ev.get("input_tokens") or 0)
            out_t = int(ev.get("output_tokens") or 0)
            total_in_tok += in_t
            total_out_tok += out_t

            model = str(ev.get("model_actual") or ev.get("model_requested") or "unknown")
            role = str(ev.get("role") or "worker")
            mb = model_buckets.setdefault(
                (model, role),
                {
                    "model": model,
                    "role": role,
                    "runs": 0,
                    "ok_count": 0,
                    "sec_sum": 0.0,
                    "out_tok_sum": 0,
                    "accept_count": 0,
                    "rework_count": 0,
                    "error_429_402": 0,
                    "sandbox_blocks": 0,
                    "fallbacks": 0,
                },
            )
            mb["runs"] += 1
            if ok:
                mb["ok_count"] += 1
            mb["sec_sum"] += dur
            mb["out_tok_sum"] += out_t
            err_kind = str(ev.get("error_kind") or "none")
            if err_kind in ("rate_limit_429", "quota_402", "capacity"):
                mb["error_429_402"] += 1
            if err_kind == "sandbox_blocked" or int(ev.get("policy_rejections") or 0) > 0:
                mb["sandbox_blocks"] += 1
            if ev.get("fallback_from"):
                mb["fallbacks"] += 1

            d_mode = str(ev.get("dispatch_mode") or "unknown")
            c_id = str(ev.get("combo_id") or "custom")
            cb = combo_buckets.setdefault(
                (d_mode, c_id),
                {
                    "dispatch_mode": d_mode,
                    "combo_id": c_id,
                    "runs": 0,
                    "ok_count": 0,
                    "sec_sum": 0.0,
                    "merged_count": 0,
                    "accept_count": 0,
                    "rework_count": 0,
                },
            )
            cb["runs"] += 1
            if ok:
                cb["ok_count"] += 1
            cb["sec_sum"] += dur

            if not ok or err_kind != "none":
                recent_failures.append(
                    {
                        "ts": ev.get("ts"),
                        "machine": m_name,
                        "project": p_name,
                        "task_id": ev.get("task_id", ""),
                        "role": role,
                        "model": model,
                        "sandbox_mode": ev.get("sandbox_mode", ""),
                        "error_kind": err_kind,
                        "detail": ev.get("error_excerpt", ""),
                    }
                )

        elif kind == "review_verdict":
            verdict = str(ev.get("verdict") or "").upper()
            w_model = str(ev.get("worker_model") or "")
            d_mode = str(ev.get("dispatch_mode") or "")
            c_id = str(ev.get("combo_id") or "")
            if verdict == "ACCEPT":
                accept_reviews += 1
            elif verdict == "REWORK":
                rework_reviews += 1
                recent_failures.append(
                    {
                        "ts": ev.get("ts"),
                        "machine": m_name,
                        "project": p_name,
                        "task_id": ev.get("task_id", ""),
                        "role": "reviewer",
                        "model": w_model or str(ev.get("reviewer_model") or ""),
                        "sandbox_mode": "",
                        "error_kind": "rework_verdict",
                        "detail": f"独立盲审打回 REWORK（问题锚点数={ev.get('anchor_count', 0)}）",
                    }
                )
            if w_model:
                for (m_key, r_key), mb in model_buckets.items():
                    if m_key == w_model and r_key in ("worker", "complex"):
                        if verdict == "ACCEPT":
                            mb["accept_count"] += 1
                        elif verdict == "REWORK":
                            mb["rework_count"] += 1
                        break
            if d_mode and c_id and (d_mode, c_id) in combo_buckets:
                if verdict == "ACCEPT":
                    combo_buckets[(d_mode, c_id)]["accept_count"] += 1
                elif verdict == "REWORK":
                    combo_buckets[(d_mode, c_id)]["rework_count"] += 1

        elif kind == "gate_result":
            for rg in ev.get("red_gates") or []:
                gname = str(rg).split(":", 1)[0].strip()[:60]
                if gname:
                    gate_fails[gname] = gate_fails.get(gname, 0) + 1

        elif kind == "task_closed":
            if ev.get("outcome") == "merged":
                merged_tasks += 1
                if int(ev.get("rework_count") or 0) == 0:
                    first_pass_merges += 1
                d_mode = str(ev.get("dispatch_mode") or "")
                c_id = str(ev.get("combo_id") or "")
                if d_mode and c_id and (d_mode, c_id) in combo_buckets:
                    combo_buckets[(d_mode, c_id)]["merged_count"] += 1

        elif kind == "probe_finished":
            for pr in ev.get("probes") or []:
                if isinstance(pr, dict) and not pr.get("ok"):
                    recent_failures.append(
                        {
                            "ts": ev.get("ts"),
                            "machine": m_name,
                            "project": "probe",
                            "task_id": "",
                            "role": "probe",
                            "model": str(pr.get("model") or ""),
                            "sandbox_mode": "read-only",
                            "error_kind": str(pr.get("error_kind") or "probe_failed"),
                            "detail": str(pr.get("error") or ""),
                        }
                    )

    by_model = []
    for mb in model_buckets.values():
        r_cnt = mb["runs"]
        by_model.append(
            {
                "model": mb["model"],
                "role": mb["role"],
                "runs": r_cnt,
                "ok_rate": round(mb["ok_count"] * 100.0 / r_cnt, 1) if r_cnt else 100.0,
                "avg_sec": round(mb["sec_sum"] / r_cnt, 1) if r_cnt else 0.0,
                "avg_out_tokens": int(round(mb["out_tok_sum"] / r_cnt)) if r_cnt else 0,
                "accept_count": mb["accept_count"],
                "rework_count": mb["rework_count"],
                "error_429_402": mb["error_429_402"],
                "sandbox_blocks": mb["sandbox_blocks"],
                "fallbacks": mb["fallbacks"],
            }
        )
    by_model.sort(key=lambda x: (-x["runs"], x["model"], x["role"]))

    by_combo = []
    for cb in combo_buckets.values():
        r_cnt = cb["runs"]
        by_combo.append(
            {
                "dispatch_mode": cb["dispatch_mode"],
                "combo_id": cb["combo_id"],
                "runs": r_cnt,
                "ok_rate": round(cb["ok_count"] * 100.0 / r_cnt, 1) if r_cnt else 100.0,
                "avg_sec": round(cb["sec_sum"] / r_cnt, 1) if r_cnt else 0.0,
                "merged_count": cb["merged_count"],
                "accept_count": cb["accept_count"],
                "rework_count": cb["rework_count"],
            }
        )
    by_combo.sort(key=lambda x: (-x["runs"], x["dispatch_mode"], x["combo_id"]))

    gate_hotspots = [
        {"gate": g, "fail_count": cnt}
        for g, cnt in sorted(gate_fails.items(), key=lambda kv: (-kv[1], kv[0]))[:8]
    ]

    pain_points: list[dict[str, str]] = []
    for row in by_model:
        if row["sandbox_blocks"] > 0:
            pain_points.append(
                {
                    "severity": "high",
                    "kind": "sandbox_blocked",
                    "target": f"{row['model']} ({row['role']})",
                    "summary": f"检测到 {row['sandbox_blocks']} 次沙箱/目录写权限阻断（常见于 Windows 多工作树使用 workspace-write）",
                    "recommendation": "在配置中心将执行沙箱切换为 danger-full-access，或检查工作树跨目录写路径。",
                }
            )
        if row["error_429_402"] > 0:
            pain_points.append(
                {
                    "severity": "high" if row["error_429_402"] >= 2 else "medium",
                    "kind": "channel_quota_or_ratelimit",
                    "target": row["model"],
                    "summary": f"模型 {row['model']} 出现 {row['error_429_402']} 次 429 限流 / 402 配额耗尽 / 容量拥堵",
                    "recommendation": "优先切换至 Magpie 分组池（mac/group/coding-*）或从默认组合剔除该拥堵通道。",
                }
            )
        if row["runs"] >= 3 and row["ok_rate"] < 75.0:
            pain_points.append(
                {
                    "severity": "medium",
                    "kind": "low_completion_rate",
                    "target": f"{row['model']} ({row['role']})",
                    "summary": f"模型 {row['model']} 在 {row['role']} 角色完成率偏低（{row['ok_rate']}%，共 {row['runs']} 次）",
                    "recommendation": "复盘 recent_failures 报错摘要，考虑调高思考档位或替换该槽位模型。",
                }
            )
        rev_total = row["accept_count"] + row["rework_count"]
        if rev_total >= 2 and row["rework_count"] > row["accept_count"]:
            pain_points.append(
                {
                    "severity": "medium",
                    "kind": "high_rework_rate",
                    "target": row["model"],
                    "summary": f"执行模型 {row['model']} 盲审返工偏高（REWORK {row['rework_count']} 次 > ACCEPT {row['accept_count']} 次）",
                    "recommendation": "针对高频返工原因强化 worker 角色提示词约束，或在复杂任务启用阶梯精研/升档。",
                }
            )
    for gh in gate_hotspots[:3]:
        if gh["fail_count"] >= 2:
            pain_points.append(
                {
                    "severity": "low",
                    "kind": "gate_hotspot",
                    "target": gh["gate"],
                    "summary": f"机械预检门禁「{gh['gate']}」累计拦截 {gh['fail_count']} 次",
                    "recommendation": "将该门禁常见违规模式补充到执行席角色提示词前置自检清单中。",
                }
            )

    rev_sum = accept_reviews + rework_reviews
    pass_rate = round(accept_reviews * 100.0 / rev_sum, 1) if rev_sum else None
    avg_dur = round(sum(durations) / len(durations), 1) if durations else None

    return {
        **meta,
        "totals": {
            "events": len(events),
            "runs": runs,
            "completed_runs": completed_runs,
            "failed_runs": failed_runs,
            "ok_rate": round(completed_runs * 100.0 / runs, 1) if runs else None,
            "merged_tasks": merged_tasks,
            "first_pass_merges": first_pass_merges,
            "accept_reviews": accept_reviews,
            "rework_reviews": rework_reviews,
            "review_accept_rate": pass_rate,
            "avg_duration_sec": avg_dur,
            "total_input_tokens": total_in_tok,
            "total_output_tokens": total_out_tok,
            "machines_count": len(machines),
            "projects_count": len(projects),
            "machines": sorted(machines),
            "projects": sorted(projects),
        },
        "by_model": by_model,
        "by_combo": by_combo,
        "gate_hotspots": gate_hotspots,
        "pain_points": pain_points,
        "recent_failures": recent_failures[-10:][::-1],
    }


def format_markdown_digest(summary: dict[str, object]) -> str:
    t = summary["totals"]
    scope_txt = "全局域网汇总" if summary["scope_effective"] == "lan" else "仅本机账本"
    lines = [
        f"# TS-dev-dispatch 使用统计与 AI 复盘摘要（{scope_txt} · 近 {summary['days']} 天）",
        "",
        f"- 中央汇总目录：`{summary.get('hub_dir') or '未配置/仅本机'}`（连通={summary.get('hub_connected')}）",
        f"- 覆盖范围：**{t['machines_count']}** 台机器 · **{t['projects_count']}** 个项目 · **{t['events']}** 条事件",
        f"- 执行总览：**{t['runs']}** 次运行（成功率 `{t['ok_rate'] if t['ok_rate'] is not None else '-'}%` · 平均耗时 `{t['avg_duration_sec'] if t['avg_duration_sec'] is not None else '-'}s`）",
        f"- 盲审与合入：ACCEPT **{t['accept_reviews']}** / REWORK **{t['rework_reviews']}**（一次通过率 `{t['review_accept_rate'] if t['review_accept_rate'] is not None else '-'}%`）· 已合入 **{t['merged_tasks']}** 单",
        "",
        "## 1. 模型 × 角色实战表现",
    ]
    if not summary["by_model"]:
        lines.append("- （暂无运行记录）")
    else:
        for row in summary["by_model"]:
            lines.append(
                f"- `{row['model']}` [{row['role']}]：{row['runs']} 次 · 成功率 {row['ok_rate']}% "
                f"· 均耗 {row['avg_sec']}s · ACCEPT/REWORK={row['accept_count']}/{row['rework_count']} "
                f"· 限流/配额={row['error_429_402']} · 沙箱阻断={row['sandbox_blocks']}"
            )
    lines.append("\n## 2. AI 复盘自动诊断痛点")
    if not summary["pain_points"]:
        lines.append("- ✅ 暂未发现显著异常痛点，各模型与门禁运行平稳。")
    else:
        for p in summary["pain_points"]:
            lines.append(f"- **[{p['severity'].upper()}] {p['target']}**：{p['summary']} → *建议：{p['recommendation']}*")
    if summary["recent_failures"]:
        lines.append("\n## 3. 最近异常/返工样本（已脱敏）")
        for f in summary["recent_failures"][:5]:
            lines.append(
                f"- `{f['ts']}` [{f['machine']} · {f['project']} {f['task_id']}] "
                f"`{f['model']}` ({f['role']}) → `{f['error_kind']}`: {f['detail']}"
            )
    return "\n".join(lines) + "\n"


def _self_test() -> tuple[bool, str]:
    import tempfile

    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        home_a = root / "home_a"
        home_b = root / "home_b"
        hub = root / "lan_hub"
        old_env = {k: os.environ.get(k) for k in ("TS_DISPATCH_HUB_DIR", "TS_DISPATCH_MACHINE_ID")}
        try:
            os.environ["TS_DISPATCH_HUB_DIR"] = str(hub)
            os.environ["TS_DISPATCH_MACHINE_ID"] = "pc-alpha"
            record_event(
                "run_finished",
                {
                    "project": "https://user:secret_pass@example.invalid/org/app.git",
                    "task_id": "L1",
                    "role": "worker",
                    "dispatch_mode": "flash-all",
                    "combo_id": "magpie-triangle",
                    "model_actual": "mac/group/coding-fast",
                    "status": "completed",
                    "exit_code": 0,
                    "duration_sec": 24.5,
                    "input_tokens": 1200,
                    "output_tokens": 300,
                    "error_kind": "none",
                    "error_excerpt": "Bearer sk-1234567890abcdef token=my_secret_value",
                },
                home=home_a,
            )
            os.environ["TS_DISPATCH_MACHINE_ID"] = "pc-beta"
            record_event(
                "run_finished",
                {
                    "project": "org/app",
                    "task_id": "L2",
                    "role": "worker",
                    "dispatch_mode": "flash-all",
                    "combo_id": "magpie-triangle",
                    "model_actual": "mac/group/coding-fast",
                    "status": "failed",
                    "exit_code": 1,
                    "duration_sec": 12.0,
                    "policy_rejections": 1,
                    "error_kind": "sandbox_blocked",
                    "error_excerpt": "Permission denied index.lock",
                },
                home=home_b,
            )
            summary = summarize_telemetry(scope="lan", days=7, home=home_b, hub_dir=hub)
            assert summary["totals"]["machines_count"] == 2
            assert summary["totals"]["runs"] == 2
            assert any(p["kind"] == "sandbox_blocked" for p in summary["pain_points"])
            raw_hub = (hub / TELEMETRY_SUBDIR / MACHINES_SUBDIR / "pc-alpha.jsonl").read_text(encoding="utf-8")
            assert "secret_pass" not in raw_hub
            assert "sk-1234567890abcdef" not in raw_hub
            assert "my_secret_value" not in raw_hub
        finally:
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
    return True, "LAN per-machine sync, deduplication, secret redaction, and pain-point diagnosis passed"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TS-dev-dispatch 使用统计与局域网集中复盘工具")
    parser.add_argument("--self-test", action="store_true")
    sub = parser.add_subparsers(dest="cmd")

    p_dig = sub.add_parser("digest", help="汇总全局域网或本机使用统计并输出 AI 复盘诊断")
    p_dig.add_argument("--scope", choices=("lan", "local"), default="lan")
    p_dig.add_argument("--days", type=int, default=30)
    p_dig.add_argument("--json", action="store_true")

    sub.add_parser("sync", help="将本机未同步的使用记录增量推送至局域网汇总目录")

    p_exp = sub.add_parser("export", help="导出脱敏汇总 JSON 供归档或深度复盘")
    p_exp.add_argument("--output", required=True, type=Path)
    p_exp.add_argument("--scope", choices=("lan", "local"), default="lan")
    p_exp.add_argument("--days", type=int, default=30)

    args = parser.parse_args(argv)
    if args.self_test:
        ok, msg = _self_test()
        print(f"[dispatch_telemetry] {msg}")
        return 0 if ok else 1

    cmd = args.cmd or "digest"
    if cmd == "sync":
        res = sync_to_hub()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    scope = getattr(args, "scope", "lan")
    days = getattr(args, "days", 30)
    summary = summarize_telemetry(scope=scope, days=days)
    if cmd == "export":
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"ok": True, "output": str(args.output), "events": summary["totals"]["events"]}, ensure_ascii=False))
        return 0

    if getattr(args, "json", False):
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(format_markdown_digest(summary), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
