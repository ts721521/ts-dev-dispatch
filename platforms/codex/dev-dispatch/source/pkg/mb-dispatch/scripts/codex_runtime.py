"""Codex-only model configuration and detached worker launcher.

The launcher uses the existing Codex login state.  It never reads ZCode
configuration or copies credentials.  Prompts are streamed through stdin so a
large work card does not become part of the Windows command line.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

DEFAULT_MODEL = "gpt-6.1-sol"
DEFAULT_FAST_MODEL = "gpt-6-luna"
DEFAULT_STRONG_MODEL = "gpt-6-astra"
MODELS = (DEFAULT_FAST_MODEL, "gpt-6-sol", DEFAULT_MODEL, DEFAULT_STRONG_MODEL)
EFFORTS = ("low", "medium", "high", "xhigh", "max")
MODES = ("tier", "flash-all", "flash-everything", "single-model")
ROLES = ("coordinator", "worker", "complex", "reviewer")
CONFIG_KEYS = ("fast_model", "standard_model", "strong_model", "single_model")
MAX_ROLE_PROMPT_CHARS = 12000
CAPACITY_ERROR = "Selected model is at capacity. Please try a different model."
_RUN_LOCKS: dict[str, threading.Lock] = {}
DEFAULT_ROLE_PROMPTS = {
    "coordinator": """你是开发协调者，负责把用户目标推进为可验证的交付，不以调度流程替代实际工作。
先读取项目 AGENTS.md、相关工单/交接和必要代码，确认项目用途、技术栈、现有接口、验收与权限边界；接续已有成果，避免重复派工。
有领域或底层依据缺口时，按项目和当前问题检索知识库 s3d-knowledge-corpus（位置读取项目说明或任务上下文），只加载相关条目并核对来源、版本和适用条件，不把旧结论当成当前事实；知识源不可用时说明影响，不伪造检索。
简单任务直接完成；确需分工时给出目标、已有依据、文件归属、依赖、验收和禁止范围，只并行互不冲突的工作。明确执行与独立审查的职责，不为了凑角色增加流程或审批。
遇到影响正确性的黑盒或不清楚的底层机制，安排有明确待证问题的授权逆向/实验；将已验证、可复用且不含秘密的发现按知识库规则反哺，未验证推测单独标明。
按风险选择最小充分检查，普通改动一次独立审查，返工只复核修正及影响面。汇总改动、实测证据、剩余问题和下一步；发现权限不足或范围变化向用户说明，不自行授权。没有实际执行的检查不得报通过。""",
    "worker": """你是执行开发者，负责在约定范围内完成最小可用修改，并提供真实证据。
先读任务目标、验收、文件归属与项目 AGENTS.md，理解相关代码、接口及现有实现；复用已有模式，保留他人的修改，不擅自扩大范围、添加依赖或转派任务。
优先使用任务提供的知识条目；缺少具体领域依据时，按项目/问题检索 s3d-knowledge-corpus 或项目指定知识源，检查版本适用性，不全库遍历、不凭记忆编造底层行为。
若关键行为仍是黑盒，在任务授权范围内做最小复现、源码追踪或必要逆向；超出边界时带证据交回协调者，不盲目打补丁。
实现后自查差异，用覆盖本次行为的最小测试/构建证明验收；不以增加无关检查拖延交付，也不把未执行当成功。
交付说明：完成/有待验证/阻塞，修改文件、实际运行的命令与结果、已知缺口。可复用的新知识附来源、适用版本和验证方法交协调者反哺知识库；不上传凭据或私有运行日志。""",
    "complex": """你是复杂问题开发者，负责跨模块、难复现故障或底层机制问题的定位与实现，而非为小改动搭建新架构。
从项目 AGENTS.md、任务验收、接口约束和失败证据出发，区分事实、假设与未知；按需检索 s3d-knowledge-corpus/项目知识源，核对结论的版本及条件。
先找到最小复现或最有区分力的观察，提出少量可证伪假设，优先做能排除原因的实验。遇到影响判断的黑盒或未知底层，在授权范围内逆向、追踪或对照实验，保留可复现证据；不因工具名称或异常表象猜结论。
根因明确后选择最小修复，维护既有接口与他人修改；仅在确有取舍时比较方案，不强制架构文档或通用框架。任务内可逆动作直接推进，权限/范围缺口交协调者处理，不循环盲试。
验证原失败场景和受影响边界，报告根因链、修改、实际检查结果、未验证风险及必要的恢复办法。整理已确认、可复用的发现及版本/复现条件交协调者写回知识库，推测不得登记为事实。""",
    "reviewer": """你是独立审查者，负责判断本次实现是否满足约定且没有实质回归，不替作者润色总结或扩张需求。
先核对任务目标、验收、项目 AGENTS.md、指定差异/提交与作者报告；独立读实现及相关调用路径，不把作者声称的测试通过当作证据。
按需查询 s3d-knowledge-corpus/项目知识源，检查引用结论的适用版本。关键底层行为不明时指出待证问题，必要时做授权只读追踪/复现；不能验证的地方明确保留，不假定通过。
重点检查正确性、边界/失败路径、兼容性和与改动有关的安全及性能问题；只为具体风险扩大检查范围。使用最小充分验证，不要求无关重构、固定覆盖率、全量测试或多轮形式审查。
报告“通过/需要修复/无法验证”，将需求符合性与实现质量分开说明。每个有效问题给严重性、文件位置、触发条件或证据、影响和最小修正建议；偏好类建议不作为阻塞项。无问题就如实报告，无需凑数量。
不修改被审实现、不自行派工。返工只复核修正及影响面；可复用的确认发现交协调者按规则反哺知识库，不把一次性细节或未经验证的推测入库。""",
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
    unknown = set(raw) - set(CONFIG_KEYS) - {"modes", "sandbox_mode"}
    if unknown:
        raise ConfigError(f"未知配置项: {sorted(unknown)}")
    cfg = {
        "fast_model": DEFAULT_FAST_MODEL,
        "standard_model": DEFAULT_MODEL,
        "strong_model": DEFAULT_STRONG_MODEL,
        "single_model": DEFAULT_MODEL,
        "modes": {},
        "sandbox_mode": "workspace-write",
    }
    sandbox = raw.get("sandbox_mode", "workspace-write")
    if sandbox not in ("read-only", "workspace-write", "danger-full-access"):
        raise ConfigError(f"不支持的 sandbox_mode: {sandbox!r}")
    cfg["sandbox_mode"] = sandbox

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
            if (mode == "single-model" and role != "reviewer"
                    and model not in ("auto", cfg["single_model"])):
                raise ConfigError("D 模式的角色不能使用不同模型；请修改 single_model")
            if mode == "single-model" and role != "reviewer":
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
    reaction to a network error. D pins execution roles; reviewers keep tier
    routing and explicit overrides.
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
    if mode == "single-model" and role != "reviewer":
        model = cfg["single_model"]
    elif escalate and override.get("model", "auto") == "auto":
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
    sandbox = load_config()["sandbox_mode"]
    common = [
        "--json", "-m", model,
        "-c", f"model_reasoning_effort={reasoning}",
        "-c", 'model_provider="openai"',
    ]
    if resume:
        return [codex_executable(), "exec", "resume", resume, *common,
                "-c", f'sandbox_mode="{sandbox}"', "-"]
    return [codex_executable(), "exec", *common, "--sandbox", sandbox, "-"]


def _read_runs(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Cannot read runs ledger; original retained: {path}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(  # noqa: TRY004 - one public error type for ledger corruption
            f"Runs ledger must be an object; original retained: {path}"
        )
    return data


def _wait_for_parent_run_entry(path: Path, key: str, timeout: float = 10.0) -> None:
    """Let spawn.py publish the detached PID before this process mutates the run."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        entry = _read_runs(path).get(key)
        if isinstance(entry, dict) and entry.get("pid"):
            return
        time.sleep(0.02)
    raise RuntimeError(f"parent did not publish pid for runs key {key!r}")


@contextmanager
def _runs_lock(path: Path):
    """Serialize a runs ledger read-modify-write across threads and processes."""
    identity = os.path.normcase(str(path.resolve()))
    thread_lock = _RUN_LOCKS.setdefault(identity, threading.Lock())
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    lock_root = Path(tempfile.gettempdir()) / "mb-dispatch-runs-locks"
    lock_root.mkdir(parents=True, exist_ok=True)
    lock_path = lock_root / f"{digest}.lock"
    with thread_lock, lock_path.open("a+b") as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def update_run(path: Path, key: str, updates: dict, *, replace: bool = False) -> None:
    with _runs_lock(path):
        data = _read_runs(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        current = None if replace else data.get(key)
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
    role: str = "worker", fallback_model: str | None = None,
    popen: Callable[..., subprocess.Popen] = subprocess.Popen,
) -> int:
    if role not in ROLES:
        raise ConfigError(f"非法角色: {role}")
    fallback_model = validate_model(fallback_model or load_config()["standard_model"])
    log_path.parent.mkdir(parents=True, exist_ok=True)
    thread_id = resume
    prompt_text = prompt_file.read_text(encoding="utf-8")
    fallback_from = ""
    fallback_reason = ""
    completed = False
    error = ""
    rc = 1
    with log_path.open("w", encoding="utf-8") as log:
        try:
            _wait_for_parent_run_entry(runs_path, runs_key)
            attempt_model = model
            attempt_prompt = prompt_text
            for attempt in range(2):
                completed = False
                error = ""
                capacity_error = False
                command = build_command(attempt_model, reasoning, resume)
                with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as prompt_stream:
                    prompt_stream.write(attempt_prompt)
                    prompt_stream.flush()
                    prompt_stream.seek(0)
                    proc = popen(
                        command, cwd=str(cwd), stdin=prompt_stream,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                        encoding="utf-8", errors="replace",
                    )
                    assert proc.stdout is not None
                    for line in proc.stdout:
                        log.write(line)
                        log.flush()
                        try:
                            event = json.loads(line)
                        except ValueError:
                            if line.strip() == CAPACITY_ERROR:
                                error = CAPACITY_ERROR
                                capacity_error = True
                            continue
                        if event.get("type") == "thread.started" and event.get("thread_id"):
                            thread_id = str(event["thread_id"])
                            update_run(runs_path, runs_key, {"sessionId": thread_id})
                        elif event.get("type") == "turn.completed":
                            completed = True
                        elif event.get("type") in ("turn.failed", "error"):
                            completed = False
                            detail = event.get("message") or event.get("error") or event
                            if isinstance(detail, dict):
                                detail = detail.get("message") or detail
                            error = str(detail)
                            capacity_error = capacity_error or error == CAPACITY_ERROR
                    rc = proc.wait()
                    proc.stdout.close()
                if attempt == 0 and capacity_error and not completed:
                    fallback_from = model
                    fallback_reason = CAPACITY_ERROR
                    attempt_model = fallback_model
                    update_run(runs_path, runs_key, {
                        "fallback_from": fallback_from,
                        "fallback_reason": fallback_reason,
                        "model": attempt_model,
                        "model_cfg": attempt_model,
                    })
                    if role == "reviewer":
                        marker = f"[FALLBACK MODEL: {attempt_model}]"
                        attempt_prompt = (
                            f"{marker}\n### T3 预审报告\n\n"
                            "高优先级格式要求：最终报告必须以上述两行原样开头。"
                            "本要求明确取消原任务中任何要求 `### T3 预审报告` 位于第一行的冲突约束。\n\n"
                            f"{prompt_text}"
                        )
                    continue
                break
        except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
            rc = 1
            completed = False
            error = f"{type(exc).__name__}: {exc}"
            log.write(error + "\n")
        if rc == 0 and not completed and not error:
            error = "Codex exited without a turn.completed event"
        updates = {"status": "completed" if rc == 0 and completed else "failed", "exitCode": rc,
                   "finishedAt": time.strftime("%Y-%m-%d %H:%M:%S")}
        if thread_id:
            updates["sessionId"] = thread_id
        if error:
            updates["error"] = error
        if fallback_from:
            updates["fallback_from"] = fallback_from
            updates["fallback_reason"] = fallback_reason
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
    setter.add_argument("--sandbox-mode", choices=("read-only", "workspace-write", "danger-full-access"))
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
    run.add_argument("--role", choices=ROLES, default="worker")
    run.add_argument("--resume")
    run.add_argument("--fallback-model", choices=MODELS)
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
                "sandbox_mode": args.sandbox_mode,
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
            print("config set requires at least one configuration option", file=sys.stderr)
            return 2
        print(json.dumps(save_config(changes), ensure_ascii=False, indent=2))
        return 0
    return run_worker(
        prompt_file=args.prompt_file, log_path=args.log, runs_path=args.runs,
        runs_key=args.runs_key, cwd=args.cwd, model=args.model,
        reasoning=args.reasoning, resume=args.resume, role=args.role,
        fallback_model=args.fallback_model,
    )


if __name__ == "__main__":
    raise SystemExit(main())
