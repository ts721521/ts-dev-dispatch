"""Run one mb-dispatch work item through ZCode's stdio app server."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import TextIO

ERROR_PREFIX = "zcode worker bridge error: "
ENV_ALLOWLIST = (
    "PATH",
    "SystemRoot",
    "WINDIR",
    "COMSPEC",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "MB_DISPATCH_INPUT_JSON",
    "ZCODE_CLI_PATH",
    # ZCode desktop hosts (0.18.x) tell child processes where the built-in and
    # personal provider config files live; without them app-server exits before
    # session/create. These are file paths, not credentials; the dispatcher never
    # reads them.
    "ZCODE_BUILTIN_PROVIDER_CONFIG_FILE",
    "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE",
)
_TERMINAL_STATUSES = {"idle", "completed"}
_RESULT_STATUSES = {"complete", "blocked", "changes-requested", "comment"}
# Server-to-client requests that a desktop UI normally answers. Headless answers
# keep the app-server's own fallbacks: default reply language, no official MCP
# auth, provider credentials read from the provider config files, and no
# credential cipher (answered with an error, which the server handles).
# Nobody can answer AskUserQuestion or a plan approval in a worker session, so
# the app-server's own "decline" decision is returned and the model proceeds on
# the task card instead of waiting for a person.
HOST_REQUEST_RESULTS = {
    "session/readReplyLanguage": {"language": None},
    "interaction/requestOfficialMcpAuthHeaders": {
        "ok": False,
        "reason": "official_auth_unavailable",
    },
    "interaction/requestProviderRuntimeHeaders": {
        "headersApplied": True,
        "requestAuth": {},
    },
    "interaction/requestUserInput": {
        "action": "decline",
        "reason": "headless worker session has no user; decide from the task card",
    },
}
HOST_REQUEST_ERRORS = {
    "interaction/requestCredentialCipher": "credential cipher host is unavailable",
}


class BridgeError(RuntimeError):
    """A safe, user-actionable worker bridge failure."""


def app_server_env() -> dict[str, str]:
    return {name: os.environ[name] for name in ENV_ALLOWLIST if name in os.environ}


def _input() -> dict:
    raw = os.environ.get("MB_DISPATCH_INPUT_JSON")
    if not raw:
        raise BridgeError("MB_DISPATCH_INPUT_JSON is missing")
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        raise BridgeError("MB_DISPATCH_INPUT_JSON is not valid JSON") from None
    if not isinstance(value, dict) or not isinstance(value.get("route"), dict):
        raise BridgeError("MB_DISPATCH_INPUT_JSON is missing route data")
    route = value["route"]
    if any(not isinstance(route.get(name), str) or not route[name] for name in ("provider", "model")):
        raise BridgeError("MB_DISPATCH_INPUT_JSON is missing provider or model")
    return value


def app_server_argv() -> tuple[str, ...]:
    configured = os.environ.get("ZCODE_CLI_PATH")
    if configured:
        candidate = Path(configured).expanduser()
        if candidate.is_file():
            return _command_for(candidate)
        raise BridgeError("ZCODE_CLI_PATH does not point to a file")

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        bundled = (
            Path(local_app_data)
            / "Programs"
            / "ZCode"
            / "resources"
            / "glm"
            / "zcode.cjs"
        )
        if bundled.is_file():
            return _command_for(bundled)

    installed = shutil.which("zcode")
    if installed:
        return (installed, "app-server", "--stdio", "--surface", "terminal")
    raise BridgeError(
        "ZCode app-server is unavailable; install ZCode or set ZCODE_CLI_PATH"
    )


def _command_for(path: Path) -> tuple[str, ...]:
    if path.suffix.casefold() == ".cjs":
        node = shutil.which("node")
        if not node:
            raise BridgeError("Node.js is required to start ZCode's bundled app-server")
        return (node, str(path), "app-server", "--stdio", "--surface", "terminal")
    return (str(path), "app-server", "--stdio", "--surface", "terminal")


class Protocol:
    def __init__(self, stdin: TextIO, stdout: TextIO) -> None:
        self.stdin = stdin
        self.stdout = stdout
        self.next_id = 1

    def request(self, method: str, params: dict) -> dict:
        request_id = str(self.next_id)
        self.next_id += 1
        self._write({"id": request_id, "method": method, "params": params})
        while True:
            message = self._read()
            if "method" in message and "id" in message:
                self._handle_server_request(message)
                continue
            if message.get("id") != request_id:
                continue
            if "error" in message:
                error = message.get("error")
                error_message = error.get("message") if isinstance(error, dict) else None
                if (
                    method == "session/create"
                    and isinstance(error_message, str)
                    and error_message.startswith("Model config is missing.")
                ):
                    raise BridgeError(
                        "ZCode app-server model provider is not configured; "
                        "configure the ZCode CLI provider"
                    )
                raise BridgeError(f"app-server rejected {method}")
            result = message.get("result")
            if not isinstance(result, dict):
                raise BridgeError(f"app-server returned an invalid {method} result")
            return result

    def _write(self, message: dict) -> None:
        try:
            self.stdin.write(json.dumps(message, separators=(",", ":")) + "\n")
            self.stdin.flush()
        except (BrokenPipeError, OSError):
            raise BridgeError("app-server closed its input unexpectedly") from None

    def _read(self) -> dict:
        line = self.stdout.readline()
        if not line:
            raise BridgeError("app-server exited before completing the worker session")
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            raise BridgeError("app-server returned an unsupported stdio frame") from None
        if not isinstance(message, dict):
            raise BridgeError("app-server returned an unsupported stdio frame")
        return message

    def _handle_server_request(self, message: dict) -> None:
        request_id = message.get("id")
        method = message.get("method")
        if method in HOST_REQUEST_RESULTS:
            self._write({"id": request_id, "result": HOST_REQUEST_RESULTS[method]})
            return
        if method in HOST_REQUEST_ERRORS:
            self._write({
                "id": request_id,
                "error": {"code": -32601, "message": HOST_REQUEST_ERRORS[method]},
            })
            return
        if method != "session/requestRuntimePreferences":
            self._write(
                {
                    "id": request_id,
                    "error": {
                        "code": -32601,
                        "message": "unsupported bridge client request",
                    },
                }
            )
            raise BridgeError(f"app-server protocol is unsupported: {method}")
        self._write(
            {
                "id": request_id,
                "result": {
                    "nativeSearchEnhancementsEnabled": True,
                    "memoryEnabled": False,
                    "askUserQuestionAutoResolutionEnabled": True,
                    "modelContextBudgetStrategy": "preflight-v1",
                },
            }
        )


def _prompt(payload: dict) -> str:
    task = payload.get("task")
    role_prompt = payload.get("role_prompt")
    if not isinstance(task, dict) or not isinstance(role_prompt, str):
        raise BridgeError("MB_DISPATCH_INPUT_JSON is missing task or role prompt")
    result_contract = {
        "status": "complete|blocked|changes-requested|comment",
        "changed_files": [],
        "verification": [],
        "blockers": [],
    }
    return "\n\n".join(
        (
            role_prompt,
            "Work item:\n" + json.dumps(task, ensure_ascii=False, sort_keys=True),
            (
                "Finish the work item, then make the final assistant message only this "
                "JSON object shape, with no code fence or surrounding prose:\n"
                + json.dumps(result_contract, ensure_ascii=False)
            ),
        )
    )


def _assistant_text(snapshot: dict) -> str | None:
    messages = snapshot.get("messages")
    if not isinstance(messages, list):
        return None
    for message in reversed(messages):
        if not isinstance(message, dict):
            continue
        info = message.get("info")
        if not isinstance(info, dict) or info.get("role") != "assistant":
            continue
        parts = message.get("parts")
        if not isinstance(parts, list):
            continue
        text = "\n".join(
            part["text"]
            for part in parts
            if isinstance(part, dict)
            and part.get("type") == "text"
            and isinstance(part.get("text"), str)
        ).strip()
        if text:
            return text
    return None


def _result(text: str) -> dict:
    decoder = json.JSONDecoder()
    candidates: list[dict] = []
    for index, char in enumerate(text):
        if char != "{":
            continue
        try:
            value, _end = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            candidates.append(value)
    for value in reversed(candidates):
        if (
            value.get("status") in _RESULT_STATUSES
            and all(
                isinstance(value.get(name), list)
                for name in ("changed_files", "verification", "blockers")
            )
        ):
            return value
    raise BridgeError("worker response did not contain the required result JSON")


def _create_params(route: dict, cwd: Path) -> dict:
    workspace_key = "mb-dispatch-" + hashlib.sha256(
        os.path.normcase(str(cwd.resolve())).encode("utf-8")
    ).hexdigest()[:16]
    model = {"providerId": route["provider"], "modelId": route["model"]}
    params = {
        "workspace": {
            "workspacePath": str(cwd.resolve()),
            "workspaceKey": workspace_key,
        },
        "mode": "yolo",
        "persistence": "immediate",
        "model": model,
        "titleGenerationEnabled": False,
    }
    reasoning = route.get("reasoning_effort")
    if isinstance(reasoning, str) and reasoning:
        # ZCode 0.18.x validates the registry selection from the initial model
        # object and requires the level inside it; the top-level thoughtLevel is
        # applied only after the app exists, so older hosts still need it too.
        model["options"] = {"reasoningLevel": reasoning}
        params["thoughtLevel"] = reasoning
    return params


def _error_code(snapshot: dict) -> str | None:
    projection = snapshot.get("projection")
    if not isinstance(projection, dict):
        return None
    last_error = projection.get("lastError")
    if not isinstance(last_error, dict):
        return None
    code = last_error.get("code")
    if isinstance(code, str) and 0 < len(code) <= 64 and code.replace("_", "").isalnum():
        return code
    return None


def run(payload: dict, *, cwd: Path, timeout_seconds: float = 3600) -> dict:
    route = payload["route"]
    argv = app_server_argv()
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        process = subprocess.Popen(
            argv,
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            bufsize=1,
            creationflags=creationflags,
            env=app_server_env(),
        )
    except OSError:
        raise BridgeError("ZCode app-server could not be started") from None
    if process.stdin is None or process.stdout is None:
        process.kill()
        raise BridgeError("ZCode app-server stdio is unavailable")

    protocol = Protocol(process.stdin, process.stdout)
    create_params = _create_params(route, cwd)
    deadline = time.monotonic() + timeout_seconds
    try:
        snapshot = protocol.request("session/create", create_params)
        session = snapshot.get("session")
        projection = snapshot.get("projection")
        if not isinstance(session, dict) or not isinstance(projection, dict):
            raise BridgeError("app-server session/create response is unsupported")
        session_id = session.get("sessionId")
        baseline_turns = projection.get("turnCount")
        if not isinstance(session_id, str) or not isinstance(baseline_turns, int):
            raise BridgeError("app-server session/create response is unsupported")

        protocol.request(
            "session/send",
            {"sessionId": session_id, "content": _prompt(payload)},
        )
        final_snapshot = None
        while time.monotonic() < deadline:
            snapshot = protocol.request("session/read", {"sessionId": session_id})
            projection = snapshot.get("projection")
            if not isinstance(projection, dict):
                raise BridgeError("app-server session/read response is unsupported")
            status = projection.get("status")
            if status == "error":
                code = _error_code(snapshot)
                suffix = f" ({code})" if code else ""
                raise BridgeError("ZCode worker session ended with an error" + suffix)
            turns = projection.get("turnCount")
            if (
                isinstance(turns, int)
                and turns > baseline_turns
                and status in _TERMINAL_STATUSES
            ):
                final_snapshot = snapshot
                break
            time.sleep(0.25)
        if final_snapshot is None:
            raise BridgeError("ZCode worker session timed out")
        assistant_text = _assistant_text(final_snapshot)
        if assistant_text is None:
            raise BridgeError("ZCode worker session returned no assistant result")
        result = _result(assistant_text)
        try:
            protocol.request("session/close", {"sessionId": session_id})
        except BridgeError:
            pass
        return {
            "session_id": session_id,
            "provider": route["provider"],
            "model": route["model"],
            "api": None,
            "reasoning_effort": route.get("reasoning_effort"),
            "service_tier": route.get("service_tier"),
            "result": result,
        }
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def _utf8_stdio() -> None:
    # Worker reports carry Unicode. A piped Windows stdout defaults to the ANSI
    # code page, while the launcher decodes the result line as UTF-8, so a
    # Chinese verification string used to abort the whole launch. Force UTF-8
    # and never fail on an undecodable byte.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    _utf8_stdio()
    try:
        payload = _input()
        print(json.dumps(run(payload, cwd=Path.cwd()), ensure_ascii=True, separators=(",", ":")))
        return 0
    except BridgeError as exc:
        print(ERROR_PREFIX + str(exc), file=sys.stderr)
        return 2
    except Exception:  # noqa: BLE001 - process boundary must not leak runtime details
        print(ERROR_PREFIX + "unexpected bridge failure", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
