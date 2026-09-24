"""Codex-only model configuration and detached worker launcher.

The launcher uses the existing Codex login state.  It never reads ZCode
configuration or copies credentials.  Prompts are streamed through stdin so a
large work card does not become part of the Windows command line.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

DEFAULT_MODEL = "gpt-6-sol"
DEFAULT_FAST_MODEL = "gpt-6-luna"
DEFAULT_STRONG_MODEL = "gpt-6-astra"
MODELS = (DEFAULT_FAST_MODEL, DEFAULT_MODEL, DEFAULT_STRONG_MODEL)
EFFORTS = ("low", "medium", "high", "xhigh", "max")
MODES = ("tier", "flash-all", "flash-everything", "single-model")
ROLES = ("coordinator", "worker", "complex", "reviewer")
CONFIG_KEYS = ("fast_model", "standard_model", "strong_model", "single_model")
MAX_ROLE_PROMPT_CHARS = 12000
DEFAULT_ROLE_PROMPTS = {
    "coordinator": "负责澄清目标、拆分任务、分配角色、汇总证据并决定下一步。",
    "worker": "负责在限定范围内实现任务，保留现有行为，并用最小充分检查验证结果。",
    "complex": "负责处理高复杂度实现与疑难问题，先确认根因和边界，再完成并验证修改。",
    "reviewer": "负责独立审查实现与证据，指出具体缺陷、风险和可执行的修正要求。",
}
LEGACY_MODELS = {"gpt-5.6-luna": DEFAULT_FAST_MODEL,
                 "gpt-5.6-sol": DEFAULT_MODEL, "gpt-5.6-terra": DEFAULT_MODEL,
                 "gpt-5.5": DEFAULT_MODEL}


class ConfigError(ValueError):
    pass


def codex_home() -> Path:
    """Return the Codex home without mutating the process environment."""
    configured = os.environ.get("CODEX_HOME")
    return Path(configured).expanduser() if configured else Path.home() / ".codex"


def config_path() -> Path:
    return codex_home() / "dispatch.json"


def validate_model(model: str) -> str:
    value = str(model or "").strip()
    if value not in MODELS:
        raise ConfigError(f"不支持的 Codex GPT-6 模型 {value!r}；可选 {', '.join(MODELS)}")
    return value


def validate_config(raw: dict, *, migrate: bool = False) -> dict:
    """One schema shared by CLI, configuration UI and actual dispatch."""
    if not isinstance(raw, dict):
        raise ConfigError("Codex 派单配置必须是 JSON 对象")
    unknown = set(raw) - set(CONFIG_KEYS) - {"modes"}
    if unknown:
        raise ConfigError(f"未知配置项: {sorted(unknown)}")
    cfg = {
        "fast_model": DEFAULT_FAST_MODEL,
        "standard_model": DEFAULT_MODEL,
        "strong_model": DEFAULT_STRONG_MODEL,
        "single_model": DEFAULT_MODEL,
        "modes": {},
    }
    def model_value(value):
        if migrate and isinstance(value, str) and value in LEGACY_MODELS:
            replacement = LEGACY_MODELS[value]
            print(f"[Codex dispatch] 旧模型 {value} → {replacement}（保存后落盘）", file=sys.stderr)
            value = replacement
        return validate_model(value)

    for key in CONFIG_KEYS:
        if key in raw:
            cfg[key] = model_value(raw[key])
    modes = raw.get("modes", {})
    if not isinstance(modes, dict) or set(modes) - set(MODES):
        raise ConfigError("modes 必须是 A/B/C/D 模式标识的对象")
    for mode, roles in modes.items():
        if not isinstance(roles, dict) or set(roles) - set(ROLES):
            raise ConfigError(f"{mode}: 未知角色或角色配置不是对象")
        cfg["modes"][mode] = {}
        for role, settings in roles.items():
            if not isinstance(settings, dict) or set(settings) - {"model", "reasoning", "prompt"}:
                raise ConfigError(f"{mode}/{role}: 仅支持 model、reasoning 和 prompt")
            model = settings.get("model", "auto")
            effort = settings.get("reasoning", "auto")
            prompt = settings.get("prompt", "")
            if not isinstance(prompt, str):
                raise ConfigError(f"{mode}/{role}: prompt 必须是字符串")
            if len(prompt) > MAX_ROLE_PROMPT_CHARS:
                raise ConfigError(
                    f"{mode}/{role}: prompt 最多 {MAX_ROLE_PROMPT_CHARS} 个字符"
                )
            if model != "auto":
                model = model_value(model)
            if effort not in ("auto", *EFFORTS):
                raise ConfigError(f"{mode}/{role}: 不支持的思考强度 {effort!r}")
            if mode == "single-model" and model not in ("auto", cfg["single_model"]):
                raise ConfigError("D 模式的角色不能使用不同模型；请修改 single_model")
            if mode == "single-model":
                model = "auto"  # One pin only; later single_model edits update every role.
            normalized = {"model": model, "reasoning": effort}
            if "prompt" in settings:
                normalized["prompt"] = prompt
            cfg["modes"][mode][role] = normalized
    return cfg


def role_prompt(role: str, mode: str, config: dict | None = None) -> str:
    """Return the saved role instruction, falling back to the factory wording."""
    if role not in ROLES or mode not in MODES:
        raise ConfigError(f"非法角色/模式: {role}/{mode}")
    cfg = load_config() if config is None else validate_config(config)
    prompt = cfg.get("modes", {}).get(mode, {}).get(role, {}).get("prompt", "")
    return prompt if prompt.strip() else DEFAULT_ROLE_PROMPTS[role]


def load_config(path: Path | None = None) -> dict:
    target = path or config_path()
    try:
        text = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return validate_config({})
    except OSError as exc:
        raise ConfigError(f"无法读取 Codex 派单配置 {target}: {exc}") from exc
    try:
        raw = json.loads(text)
    except ValueError as exc:
        raise ConfigError(f"Codex 派单配置 JSON 损坏 {target}: {exc}") from exc
    return validate_config(raw, migrate=True)


def save_config(changes: dict, path: Path | None = None) -> dict:
    target = path or config_path()
    cfg = load_config(target)
    cfg.update(changes)
    cfg = validate_config(cfg)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, target)
    return cfg


def role_route(role: str, mode: str, tier: str = "T1", escalate: bool = False,
               config: dict | None = None) -> tuple[str, int, str]:
    """Resolve an actual child route, or a recommendation for the main coordinator.

    No task is launched here. Escalation is a caller's diagnosis, not an automatic
    reaction to a network error. D's model cannot be overridden or escalated.
    """
    if role not in ROLES or mode not in MODES or tier not in ("T0", "T1", "T2", "T3"):
        raise ConfigError(f"非法角色/模式/难度: {role}/{mode}/{tier}")
    cfg = load_config() if config is None else config
    turns = {"T0": 60, "T1": 100, "T2": 160, "T3": 120}[tier]
    effort = {"T0": "low", "T1": "medium", "T2": "high", "T3": "high"}[tier]
    slot = "standard_model"
    if role == "coordinator":
        effort = "medium"
        if mode == "flash-everything":
            slot = "fast_model"
    elif role == "reviewer":
        effort = "high" if tier in ("T2", "T3") or mode == "flash-all" else "medium"
        if mode == "flash-everything":
            slot = "fast_model"
        elif tier == "T3":
            slot = "strong_model"
    elif mode in ("flash-all", "flash-everything"):
        slot = "fast_model"
        effort = "low" if tier == "T0" else "medium"
    elif role == "complex" or tier == "T3":
        slot = "strong_model"
        effort = "high"
    elif tier == "T0":
        slot = "fast_model"
    override = cfg.get("modes", {}).get(mode, {}).get(role, {})
    model = override.get("model", "auto")
    model = cfg[slot] if model == "auto" else model
    if mode == "single-model":
        model = cfg["single_model"]
    elif escalate:
        # A diagnosed difficult task can skip cheap retries. Never downgrade a
        # manually chosen stronger model, even if tier aliases were rearranged.
        target = DEFAULT_STRONG_MODEL if tier in ("T2", "T3") or model == DEFAULT_MODEL else DEFAULT_MODEL
        model = MODELS[max(MODELS.index(model), MODELS.index(target))]
        effort = "high"
    if override.get("reasoning", "auto") != "auto":
        effort = override["reasoning"]
    return validate_model(model), turns, effort


def worker_route(tier: str, mode: str, escalate: bool = False) -> tuple[str, int, str]:
    return role_route("complex" if tier == "T3" else "worker", mode, tier, escalate)


def review_route(mode: str, tier: str = "T1") -> tuple[str, int, str]:
    return role_route("reviewer", mode, tier)


def codex_executable() -> str:
    candidate = shutil.which("codex.exe") if os.name == "nt" else shutil.which("codex")
    if not candidate:
        raise FileNotFoundError("codex executable not found on PATH")
    return candidate


def build_command(model: str, reasoning: str, resume: str | None = None) -> list[str]:
    model = validate_model(model)
    if reasoning not in EFFORTS:
        raise ConfigError(f"不支持的思考强度 {reasoning!r}")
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
    setter.add_argument("--standard-model")
    setter.add_argument("--strong-model")
    setter.add_argument("--single-model")
    setter.add_argument("--mode", choices=MODES)
    setter.add_argument("--role", choices=ROLES)
    setter.add_argument("--model", choices=("auto", *MODELS))
    setter.add_argument("--reasoning", choices=("auto", *EFFORTS))
    setter.add_argument("--prompt")
    role_prompt_cmd = sub.add_parser("role-prompt")
    role_prompt_cmd.add_argument("--role", choices=ROLES, required=True)
    role_prompt_cmd.add_argument("--mode", choices=MODES, required=True)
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
    if args.command == "role-prompt":
        print(role_prompt(args.role, args.mode))
        return 0
    if args.command == "config":
        if args.config_command == "show":
            print(json.dumps(load_config(), ensure_ascii=False, indent=2))
            return 0
        changes = {
            key: value for key, value in {
                "fast_model": args.fast_model,
                "standard_model": args.standard_model,
                "strong_model": args.strong_model,
                "single_model": args.single_model,
            }.items() if value is not None
        }
        if args.mode or args.role or args.model or args.reasoning or args.prompt is not None:
            role_change = args.model or args.reasoning or args.prompt is not None
            if not (args.mode and args.role and role_change):
                raise ConfigError(
                    "角色配置需要 --mode --role 和 --model/--reasoning/--prompt"
                )
            modes = load_config()["modes"]
            role = modes.setdefault(args.mode, {}).setdefault(args.role, {})
            if args.model:
                role["model"] = args.model
            if args.reasoning:
                role["reasoning"] = args.reasoning
            if args.prompt is not None:
                role["prompt"] = args.prompt
            changes["modes"] = modes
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
