"""Opt-in probing of stdio MCP servers for their tool definitions.

Nothing runs without affirmative per-server consent (or an explicit
--yes from the user). Probing uses no shell, a scrubbed environment,
a timeout, and a stdout byte cap, and kills the process group on
overrun. Server stderr is discarded and server-provided error text is
never echoed, so a server cannot leak configured secrets back through
toolledger output.
"""

from __future__ import annotations

import json
import os
import queue
import re
import shlex
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .models import ServerRecord
from .secrets import SECRET_KEY_RE, classify_secret

DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_MAX_BYTES = 1_000_000
MAX_TOOL_PAGES = 100
PROTOCOL_VERSION = "2024-11-05"

# Only these variables are inherited; configured env is added on top.
INHERITED_ENV_KEYS = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "LC_ALL",
    "TERM",
    "TMPDIR",
    "SystemRoot",
    "WINDIR",
    "PATHEXT",
    "COMSPEC",
)

_VAR_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)")
_FLAG_WITH_VALUE = re.compile(
    r"^(--?[A-Za-z0-9_-]*(?:api[_-]?key|token|secret|password|auth|credential)"
    r"[A-Za-z0-9_-]*)(=.*)?$",
    re.IGNORECASE,
)


@dataclass
class ProbeResult:
    status: str
    tools: list[dict] = field(default_factory=list)
    error: str | None = None

    @property
    def is_problem(self) -> bool:
        return self.status in ("error", "timeout", "oversized", "unsupported")


def redact_arg(arg: str, previous: str = "") -> str:
    # Redact secret-looking values from the consent display only.
    if previous and _FLAG_WITH_VALUE.match(previous) and "=" not in previous:
        return "<redacted>"
    flag = _FLAG_WITH_VALUE.match(arg)
    if flag and flag.group(2):
        return f"{flag.group(1)}=<redacted>"
    if "://" in arg:
        # Strip any credentials and query string from URL arguments.
        scheme, _sep, rest = arg.partition("://")
        host = rest.split("/", 1)[0].split("?", 1)[0]
        if "@" in host:
            host = host.rsplit("@", 1)[1]
        return f"{scheme}://{host}/<redacted>" if "/" in rest else f"{scheme}://{host}"
    if "=" in arg:
        key, _sep, _value = arg.partition("=")
        if SECRET_KEY_RE.search(key):
            return f"{key}=<redacted>"
    if classify_secret("", arg) is not None:
        return "<redacted>"
    return arg


def display_command(server: ServerRecord) -> str:
    launch = server.launch
    parts = [launch.command]
    previous = ""
    for arg in launch.args:
        parts.append(redact_arg(arg, previous))
        previous = arg
    return shlex.join(parts)


def _expand_env_value(value: str, environ: dict) -> str | None:
    # Returns None when a reference cannot be resolved from the environment.
    unresolved = False

    def replace(match: re.Match) -> str:
        nonlocal unresolved
        name = match.group(1) or match.group(2)
        if name in environ:
            return environ[name]
        unresolved = True
        return ""

    expanded = _VAR_REF.sub(replace, value)
    if unresolved or "${" in expanded:
        return None
    return expanded


def build_probe_env(server: ServerRecord, environ: dict | None = None) -> dict:
    source = os.environ if environ is None else environ
    env = {key: source[key] for key in INHERITED_ENV_KEYS if key in source}
    for key in server.launch.env_forward:
        if key in source:
            env[key] = source[key]
    for key, value in server.launch.env.items():
        expanded = _expand_env_value(value, source)
        if expanded is not None:
            env[key] = expanded
    return env


class _LineReader(threading.Thread):
    # Reads stdout in chunks so a server cannot exhaust memory with one line.
    def __init__(self, stream, max_bytes: int):
        super().__init__(daemon=True)
        self.stream = stream
        self.max_bytes = max_bytes
        self.lines: queue.Queue = queue.Queue()
        self.total_bytes = 0
        self.oversized = False

    def run(self) -> None:
        buffer = b""
        try:
            while True:
                chunk = os.read(self.stream.fileno(), 65536)
                if not chunk:
                    break
                self.total_bytes += len(chunk)
                if self.total_bytes > self.max_bytes:
                    self.oversized = True
                    self.lines.put(None)
                    return
                buffer += chunk
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    self.lines.put(line)
        except OSError:
            pass
        if buffer:
            self.lines.put(buffer)
        self.lines.put(None)


def _kill_process_group(proc: subprocess.Popen) -> None:
    try:
        if os.name == "posix":
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        else:
            proc.terminate()
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.wait(timeout=2)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        if os.name == "posix":
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError, OSError):
        pass
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        pass


def _send(proc: subprocess.Popen, payload: dict) -> None:
    line = json.dumps(payload) + "\n"
    proc.stdin.write(line.encode("utf-8"))
    proc.stdin.flush()


def _await_response(
    reader: _LineReader, request_id: int, deadline: float
) -> tuple[dict | None, str | None]:
    # Skips notifications and log lines; returns (message, failure_status).
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None, "timeout"
        try:
            line = reader.lines.get(timeout=remaining)
        except queue.Empty:
            return None, "timeout"
        if line is None:
            return None, "oversized" if reader.oversized else "error"
        try:
            message = json.loads(line.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        if isinstance(message, dict) and message.get("id") == request_id:
            return message, None


def probe_server(
    server: ServerRecord,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> ProbeResult:
    # Runs one stdio server and asks for tools/list. Caller handles consent.
    launch = server.launch
    if server.transport != "stdio" or not launch.command:
        return ProbeResult(
            "unsupported",
            error="Probing supports stdio servers only in this version; "
            "remote servers are not contacted and no credentials are sent.",
        )
    cwd = launch.cwd if launch.cwd and Path(launch.cwd).is_dir() else None
    popen_kwargs: dict = {}
    if os.name == "posix":
        popen_kwargs["start_new_session"] = True
    elif os.name == "nt":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        proc = subprocess.Popen(
            [launch.command, *launch.args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=build_probe_env(server),
            cwd=cwd,
            shell=False,
            **popen_kwargs,
        )
    except FileNotFoundError:
        return ProbeResult("error", error=f"Command not found: {server.endpoint}.")
    except OSError as exc:
        return ProbeResult("error", error=f"Could not start server: {exc.strerror or exc}.")

    reader = _LineReader(proc.stdout, max_bytes)
    reader.start()
    deadline = time.monotonic() + timeout
    try:
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "toolledger", "version": __version__},
                },
            },
        )
        message, failure = _await_response(reader, 1, deadline)
        if failure:
            return ProbeResult(failure, error=_failure_message(failure, "initialize", timeout, max_bytes))
        if "error" in message:
            return ProbeResult("error", error=_rpc_error_message(message, "initialize"))
        _send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})

        tools: list[dict] = []
        cursor: str | None = None
        for page in range(MAX_TOOL_PAGES):
            params = {"cursor": cursor} if cursor else {}
            request_id = 2 + page
            _send(
                proc,
                {"jsonrpc": "2.0", "id": request_id, "method": "tools/list", "params": params},
            )
            message, failure = _await_response(reader, request_id, deadline)
            if failure:
                return ProbeResult(
                    failure, error=_failure_message(failure, "tools/list", timeout, max_bytes)
                )
            if "error" in message:
                return ProbeResult("error", error=_rpc_error_message(message, "tools/list"))
            result = message.get("result")
            if not isinstance(result, dict) or not isinstance(result.get("tools"), list):
                return ProbeResult("error", error="Server returned a malformed tools/list result.")
            for tool in result["tools"]:
                if isinstance(tool, dict) and isinstance(tool.get("name"), str) and tool["name"]:
                    tools.append(tool)
            cursor = result.get("nextCursor")
            if not cursor:
                break
        else:
            return ProbeResult("error", error="Server paginated tools/list beyond the page cap.")
        return ProbeResult("ok", tools=tools)
    except (BrokenPipeError, OSError):
        return ProbeResult("error", error="Server closed its input before answering.")
    finally:
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        _kill_process_group(proc)
        try:
            if proc.stdout:
                proc.stdout.close()
        except OSError:
            pass


def _failure_message(status: str, step: str, timeout: float, max_bytes: int) -> str:
    if status == "timeout":
        return f"Server did not answer {step} within {timeout:g} seconds; it was killed."
    if status == "oversized":
        return f"Server output exceeded the {max_bytes} byte cap during {step}; it was killed."
    return f"Server exited or closed output during {step}."


def _rpc_error_message(message: dict, step: str) -> str:
    # Server error text is not echoed; it could contain configured secrets.
    error = message.get("error")
    code = error.get("code") if isinstance(error, dict) else None
    suffix = f" (code {code})" if isinstance(code, int) else ""
    return f"Server returned a JSON-RPC error for {step}{suffix}."


def ask_consent(server: ServerRecord, input_fn, stream) -> bool:
    # Shows the exact command with secret-looking args redacted, then asks.
    print(
        f"Probe {server.client} server '{server.name}'? This runs:",
        file=stream,
    )
    print(f"  {display_command(server)}", file=stream)
    if server.launch.env:
        keys = ", ".join(sorted(server.launch.env))
        print(f"  with configured env vars: {keys} (values not shown)", file=stream)
    try:
        answer = input_fn("Run it once to list its tools? [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")
