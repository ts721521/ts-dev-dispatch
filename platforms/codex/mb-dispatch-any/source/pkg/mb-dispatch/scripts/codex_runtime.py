"""Codex-only model configuration and detached worker launcher.

The launcher uses the existing Codex login state.  It never reads ZCode
configuration or copies credentials.  Prompts are streamed through stdin so a
large work card does not become part of the Windows command line.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

DEFAULT_MODEL = "gpt-5.6-sol"
DEFAULT_FAST_MODEL = "gpt-5.6-luna"
DEFAULT_STRONG_MODEL = "gpt-6-astra"
CONFIG_KEYS = ("fast_model", "strong_model", "single_model")


class ConfigError(ValueError):
    pass


def codex_home() -> Path:
    """Return the Codex home without mutating the process environment."""
    configured = os.environ.get("CODEX_HOME")
    return Path(configured).expanduser() if configured else Path.home() / ".codex"


def config_path() -> Path:
    return codex_home() / "dispatch.json"


def _configured_default_model() -> str:
    try:
        text = (codex_home() / "config.toml").read_text(encoding="utf-8")
    except OSError:
        pass
    else:
        # Only the top-level model is relevant. Stop at the first TOML table so
        # a profile's nested `model` cannot become the global default.
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("["):
                break
            match = re.fullmatch(r'model\s*=\s*["\']([^"\']+)["\']\s*(?:#.*)?', stripped)
            if match and match.group(1).strip():
                return match.group(1).strip()
    return DEFAULT_MODEL


def validate_model(model: str) -> str:
    value = str(model or "").strip()
    if not (value.startswith(("gpt-", "codex-")) or re.match(r"^o[1-9](?:[-.]|$)", value)):
        raise ConfigError(f"非 Codex/OpenAI 模型 {value!r}；请配置 gpt-*、codex-* 或 o系列模型")
    return value


def load_config(path: Path | None = None) -> dict[str, str]:
    defaults = {
        "fast_model": DEFAULT_FAST_MODEL,
        "strong_model": DEFAULT_STRONG_MODEL,
        "single_model": _configured_default_model(),
    }
    for key, value in defaults.items():
        defaults[key] = validate_model(value)
    target = path or config_path()
    try:
        text = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return defaults
    except OSError as exc:
        raise ConfigError(f"无法读取 Codex 派单配置 {target}: {exc}") from exc
    try:
        raw = json.loads(text)
    except ValueError as exc:
        raise ConfigError(f"Codex 派单配置 JSON 损坏 {target}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"Codex 派单配置必须是 JSON 对象: {target}")
    for key in CONFIG_KEYS:
        value = raw.get(key)
        if value is not None:
            defaults[key] = validate_model(value)
    return defaults


def save_config(changes: dict[str, str], path: Path | None = None) -> dict[str, str]:
    target = path or config_path()
    cfg = load_config(target)
    for key, value in changes.items():
        if key not in CONFIG_KEYS:
            raise ValueError(f"unsupported config key: {key}")
        cfg[key] = validate_model(value)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)
    return cfg


def worker_route(tier: str, mode: str, escalate: bool = False) -> tuple[str, int, str]:
    """Resolve A/B/C/D worker routing using Codex models only."""
    cfg = load_config()
    thought = {"T0": "low", "T1": "medium", "T2": "high", "T3": "max"}.get(tier, "medium")
    turns = {"T0": 60, "T1": 100, "T2": 160, "T3": 120}.get(tier, 100)
    if mode == "single-model":
        return cfg["single_model"], 160, thought
    if mode in ("flash-all", "flash-everything") and not escalate:
        return cfg["fast_model"], 160, thought
    model = cfg["fast_model"] if tier in ("T0", "T1") else cfg["strong_model"]
    return model, turns, thought


def review_route(mode: str) -> tuple[str, int, str]:
    """Resolve reviewer routing; D stays on its one configured model."""
    cfg = load_config()
    if mode == "single-model":
        return cfg["single_model"], 160, "high"
    if mode == "flash-everything":
        return cfg["fast_model"], 160, "high"
    return cfg["strong_model"], 120, "max"


def codex_executable() -> str:
    candidate = shutil.which("codex.exe") if os.name == "nt" else shutil.which("codex")
    if not candidate:
        raise FileNotFoundError("codex executable not found on PATH")
    return candidate


def build_command(model: str, reasoning: str, resume: str | None = None) -> list[str]:
    model = validate_model(model)
    common = [
        "--json", "-m", model,
        "-c", f"model_reasoning_effort={reasoning}",
        "-c", 'model_provider="openai"',
    ]
    if resume:
        return [codex_executable(), "exec", "resume", resume, *common,
                "-c", 'sandbox_mode="workspace-write"', "-"]
    return [codex_executable(), "exec", *common, "--sandbox", "workspace-write", "-"]


def _read_runs(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _wait_for_parent_run_entry(path: Path, key: str, timeout: float = 10.0) -> None:
    """Let spawn.py publish the detached PID before this process mutates the run."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        entry = _read_runs(path).get(key)
        if isinstance(entry, dict) and entry.get("pid"):
            return
        time.sleep(0.02)
    raise RuntimeError(f"parent did not publish pid for runs key {key!r}")


def update_run(path: Path, key: str, updates: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = _read_runs(path)
    current = data.get(key)
    data[key] = {**(current if isinstance(current, dict) else {}), **updates}
    temp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=path.parent,
            prefix=f".{path.name}.codex-", suffix=".tmp", delete=False,
        ) as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            temp_name = handle.name
        os.replace(temp_name, path)
    finally:
        if temp_name:
            try:
                Path(temp_name).unlink(missing_ok=True)
            except OSError:
                pass


def run_worker(
    *, prompt_file: Path, log_path: Path, runs_path: Path, runs_key: str,
    cwd: Path, model: str, reasoning: str, resume: str | None = None,
    popen: Callable[..., subprocess.Popen] = subprocess.Popen,
) -> int:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    thread_id = resume
    final_status = "failed"
    completed = False
    error = ""
    with prompt_file.open("r", encoding="utf-8") as prompt, log_path.open(
        "w", encoding="utf-8"
    ) as log:
        try:
            _wait_for_parent_run_entry(runs_path, runs_key)
            command = build_command(model, reasoning, resume)
            proc = popen(
                command, cwd=str(cwd), stdin=prompt, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
            )
            assert proc.stdout is not None
            for line in proc.stdout:
                log.write(line)
                log.flush()
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("type") == "thread.started" and event.get("thread_id"):
                    thread_id = str(event["thread_id"])
                    update_run(runs_path, runs_key, {"sessionId": thread_id})
                elif event.get("type") == "turn.completed":
                    final_status = "completed"
                    completed = True
                elif event.get("type") in ("turn.failed", "error"):
                    final_status = "failed"
                    completed = False
                    error = str(event.get("message") or event.get("error") or event)
            rc = proc.wait()
        except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
            rc = 1
            error = f"{type(exc).__name__}: {exc}"
            log.write(error + "\n")
        if rc == 0 and not completed and not error:
            error = "Codex exited without a turn.completed event"
        updates = {"status": final_status if rc == 0 and completed else "failed", "exitCode": rc,
                   "finishedAt": time.strftime("%Y-%m-%d %H:%M:%S")}
        if thread_id:
            updates["sessionId"] = thread_id
        if error:
            updates["error"] = error
        update_run(runs_path, runs_key, updates)
        return rc if rc != 0 else (0 if completed else 1)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Codex dispatch runtime")
    sub = parser.add_subparsers(dest="command", required=True)
    config = sub.add_parser("config")
    config_sub = config.add_subparsers(dest="config_command", required=True)
    config_sub.add_parser("show")
    setter = config_sub.add_parser("set")
    setter.add_argument("--fast-model")
    setter.add_argument("--strong-model")
    setter.add_argument("--single-model")
    run = sub.add_parser("run")
    run.add_argument("--prompt-file", type=Path, required=True)
    run.add_argument("--log", type=Path, required=True)
    run.add_argument("--runs", type=Path, required=True)
    run.add_argument("--runs-key", required=True)
    run.add_argument("--cwd", type=Path, required=True)
    run.add_argument("--model", required=True)
    run.add_argument("--reasoning", required=True)
    run.add_argument("--resume")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "config":
        if args.config_command == "show":
            print(json.dumps(load_config(), ensure_ascii=False, indent=2))
            return 0
        changes = {
            key: value for key, value in {
                "fast_model": args.fast_model,
                "strong_model": args.strong_model,
                "single_model": args.single_model,
            }.items() if value is not None
        }
        if not changes:
            print("config set requires at least one model option", file=sys.stderr)
            return 2
        print(json.dumps(save_config(changes), ensure_ascii=False, indent=2))
        return 0
    return run_worker(
        prompt_file=args.prompt_file, log_path=args.log, runs_path=args.runs,
        runs_key=args.runs_key, cwd=args.cwd, model=args.model,
        reasoning=args.reasoning, resume=args.resume,
    )


if __name__ == "__main__":
    raise SystemExit(main())
