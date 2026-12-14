#!/usr/bin/env python3
"""Run a turn in a local Claude Code, DSH, or OpenAI Codex CLI session with live workbench sync."""

import argparse
import json
import os
import re
import selectors
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager, nullcontext
from pathlib import Path

from agent_config import (
    AGENTS, NATIVE_KEYS, NATIVE_URLS, AgentError, agent_config, api_connection,
    clear_pi_quota_state, dsh_settings, find_cli, is_gpt_model_name, json_file, locked,
    native_status, normalize_pi_gpt_model_and_effort, normalize_pi_model_and_effort,
    pi_collect_secrets, pi_google_subscription_status, pi_gpt_status, pi_model_metadata,
    pi_openai_provider, pi_provider_models, read_env, record_pi_quota_issue, setup,
    update_env, write_private,
)
from agent_progress import Progress, object_line, observe_claude, observe_codex, observe_pi, stream_command, watch
from claude_review import ReviewBroker, answer as answer_review


SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,159}")
CLAUDE_AUTH_ENV = (
    *NATIVE_KEYS["claude"], NATIVE_URLS["claude"], "ANTHROPIC_CUSTOM_HEADERS",
    "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
)
CODEX_SANDBOX_MODES = ("read-only", "workspace-write", "danger-full-access")
SSH_HOST_RE = re.compile(r"[A-Za-z0-9_@.%:+-]{1,253}")


def validate_ssh_host(value):
    if not isinstance(value, str) or not value or value.startswith("-") or not SSH_HOST_RE.fullmatch(value):
        raise AgentError("--ssh-host 格式无效，请提供有效的 SSH 主机别名或 user@host。")
    return value


def validate_remote_bin(value):
    if not isinstance(value, str) or not value or value.startswith("-") or any(c.isspace() or c == "\0" for c in value):
        raise AgentError("--remote-bin 格式无效，请提供远程可执行文件名或路径（如 codex 或 ./codex-project）。")
    return value


def validate_remote_cwd(value):
    if not isinstance(value, str) or not value.strip() or any(c in value for c in "\n\r\0"):
        raise AgentError("远程工作目录 --cwd 无效。")
    return value


def valid_session_id(value, agent):
    if not isinstance(value, str) or not SESSION_ID.fullmatch(value):
        raise AgentError(f"{agent} 的会话 ID 格式无效。")
    if agent in ("claude", "codex"):
        try:
            return str(uuid.UUID(value))
        except ValueError:
            label = "Claude Code" if agent == "claude" else "Codex"
            raise AgentError(f"{label} 的会话 ID 须为 UUID。") from None
    return value


def stop_process(process):
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        except ProcessLookupError:
            process.wait()


def run_process(command, cwd, env, input_text, timeout, progress=None, observe=None):
    text_mode = not progress
    with subprocess.Popen(
        command, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=text_mode, encoding="utf-8" if text_mode else None,
        errors="replace" if text_mode else None,
        start_new_session=True,
    ) as process:
        try:
            if progress:
                progress.once("launched")
                stdout, stderr = stream_command(process, command, input_text, timeout,
                                                lambda line: observe(line, progress))
            else:
                stdout, stderr = process.communicate(input_text, timeout=timeout)
        except BaseException:
            stop_process(process)
            raise
    return process.returncode, stdout, stderr


def diagnostic(*messages):
    for message in messages:
        if isinstance(message, list):
            message = "\n".join(item for item in message if isinstance(item, str))
        if isinstance(message, str) and message.strip():
            return message.strip()[-2500:]
    return "CLI 没有返回错误详情。"


def run_claude(config, cwd, env, temporary, model, effort, session, prompt, timeout, progress,
               auto_review=False, secrets=()):
    command = [config["bin"], "--print", "--output-format", "stream-json" if progress else "json",
               "--model", model, "--effort", effort]
    if progress:
        command += ["--verbose", "--include-partial-messages"]
    session_id = session or str(uuid.uuid4())
    command += ["--resume" if session else "--session-id", session_id]
    broker = ReviewBroker(temporary, cwd, session_id, secrets) if auto_review else None
    overrides = broker.settings() if broker else {}
    if broker:
        command += ["--permission-mode", "auto", "--permission-prompts", "host"]
    if config["mode"] != "native":
        auth_env = dict.fromkeys(CLAUDE_AUTH_ENV, "")
        if config["mode"] == "account" and config["native"]["api_key_helper"]:
            raise AgentError("Claude 配置了 apiKeyHelper。请将 CLAUDE_CODE_BIN 指向你的账号配置入口。")
        if config["mode"] == "api":
            key, base = api_connection("claude", config)
            if config["header"] not in ("x-api-key", "bearer"):
                raise AgentError("CLAUDE_CODE_KEY_HEADER 请选择 x-api-key 或 bearer。")
            key_var = "ANTHROPIC_AUTH_TOKEN" if config["header"] == "bearer" else "ANTHROPIC_API_KEY"
            auth_env[key_var] = key
            auth_env["ANTHROPIC_BASE_URL"] = base or "https://api.anthropic.com"
            auth_env["CLAUDE_CODE_OAUTH_TOKEN"] = ""
        env.update(auth_env)
        overrides["env"] = auth_env
    if overrides:
        settings = temporary / "claude.json"
        write_private(settings, json.dumps(overrides))
        command += ["--settings", str(settings)]

    confirmed_auto = False

    def observe(line, progress):
        nonlocal confirmed_auto
        if broker:
            row = object_line(line)
            if row.get("type") == "system" and row.get("subtype") == "init":
                if row.get("permissionMode") != "auto":
                    raise AgentError("Claude Code 未进入 auto 模式；本次运行已停止，没有切换权限模式。")
                confirmed_auto = True
        observe_claude(line, progress)

    with broker or nullcontext():
        code, stdout, stderr = run_process(command, cwd, env, prompt, timeout, progress, observe)
    if broker and not confirmed_auto and not code:
        raise AgentError("Claude Code 没有确认 auto 模式。")
    try:
        if progress:
            result = next((row for line in reversed(stdout.splitlines())
                           if (row := object_line(line)).get("type") == "result"), None)
            if result is None:
                raise ValueError
        else:
            result = json.loads(stdout)
    except ValueError:
        raise AgentError(f"Claude Code（退出 {code}）\n{diagnostic(stderr, '' if progress else stdout)}") from None
    if not isinstance(result, dict):
        raise AgentError("Claude Code 返回了未知的 JSON 格式。")
    if code or result.get("is_error"):
        raise AgentError(f"Claude Code（退出 {code}）\n{diagnostic(result.get('errors'), result.get('result'), stderr)}")
    actual_id = valid_session_id(result.get("session_id"), "claude")
    if actual_id != session_id:
        raise AgentError("Claude Code 返回了与请求不同的会话 ID。")
    return actual_id, result.get("result", ""), result.get("usage"), {}


def build_codex_command(binary, cwd, model, effort, session, *, last_message_path=None,
                        sandbox=None, service_tier=None, api_base="", ssh_host=None, fork=False):
    if session:
        subcommand = "fork" if fork else "resume"
        inner = [
            binary, "exec", subcommand,
            "--json",
            "--skip-git-repo-check",
            "--model", model,
            "-c", f"model_reasoning_effort={json.dumps(effort)}",
        ]
        if last_message_path is not None:
            inner += ["-o", str(last_message_path)]
        if sandbox:
            inner += ["-c", f"sandbox_mode={json.dumps(sandbox)}"]
        if service_tier:
            inner += ["-c", f"service_tier={json.dumps(service_tier)}"]
        if api_base:
            inner += ["-c", f"openai_base_url={json.dumps(api_base)}"]
        inner += [session, "-"]
    else:
        inner = [
            binary, "exec",
            "--json",
            "--skip-git-repo-check",
        ]
        if not ssh_host:
            inner += ["--cd", str(cwd)]
        inner += [
            "--model", model,
            "-c", f"model_reasoning_effort={json.dumps(effort)}",
        ]
        if last_message_path is not None:
            inner += ["-o", str(last_message_path)]
        if sandbox:
            inner += ["--sandbox", sandbox]
        if service_tier:
            inner += ["-c", f"service_tier={json.dumps(service_tier)}"]
        if api_base:
            inner += ["-c", f"openai_base_url={json.dumps(api_base)}"]
        inner += ["-"]

    if ssh_host:
        remote_cmd = f"cd {shlex.quote(str(cwd))} && {shlex.join(inner)}"
        return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", ssh_host, remote_cmd]
    return inner


def run_codex(config, cwd, env, temporary, model, effort, session, prompt, timeout, progress,
              sandbox=None, service_tier=None, ssh_host=None, remote_bin=None, fork=False):
    api_base = ""
    if not ssh_host:
        if config["mode"] == "api":
            key, api_base = api_connection("codex", config)
            env["CODEX_API_KEY"] = key
            env["OPENAI_API_KEY"] = key
            env.pop("OPENAI_BASE_URL", None)
            if api_base:
                env["OPENAI_BASE_URL"] = api_base
        elif config["mode"] == "account":
            env.pop("CODEX_API_KEY", None)
            env.pop("OPENAI_API_KEY", None)
            env.pop("OPENAI_BASE_URL", None)

    binary = (remote_bin or "codex") if ssh_host else config["bin"]
    last_message_path = None if ssh_host else (temporary / "codex-last-message.txt")
    command = build_codex_command(
        binary, cwd, model, effort, session,
        last_message_path=last_message_path,
        sandbox=sandbox,
        service_tier=service_tier,
        api_base=api_base,
        ssh_host=ssh_host,
        fork=fork,
    )
    proc_cwd = Path.cwd() if ssh_host else cwd
    code, stdout, stderr = run_process(command, proc_cwd, env, prompt, timeout, progress, observe_codex)

    thread_id = None
    usage = None
    completed = False
    failed_error = None
    last_error = None
    messages = []

    for line in stdout.splitlines():
        event = object_line(line)
        kind = event.get("type")
        if kind == "thread.started" and isinstance(event.get("thread_id"), str):
            thread_id = event["thread_id"]
        elif kind == "item.completed":
            item = event.get("item") or {}
            if isinstance(item, dict) and item.get("type") == "agent_message":
                text = item.get("text")
                if isinstance(text, str) and text:
                    messages.append(text)
        elif kind == "turn.completed":
            completed = True
            if isinstance(event.get("usage"), dict):
                usage = event["usage"]
        elif kind == "turn.failed":
            err = event.get("error")
            failed_error = err.get("message") if isinstance(err, dict) else err
        elif kind == "error" and isinstance(event.get("message"), str):
            last_error = event["message"]

    if code or failed_error or not completed:
        raise AgentError(f"Codex（退出 {code}）\n{diagnostic(failed_error, last_error, stderr)}")

    if fork:
        actual_id = valid_session_id(thread_id, "codex")
    else:
        actual_id = valid_session_id(thread_id or session, "codex")
        if session and thread_id and actual_id != session:
            raise AgentError("Codex 返回了与请求不同的会话 ID。")

    output = ""
    if last_message_path is not None and last_message_path.is_file():
        try:
            output = last_message_path.read_text(encoding="utf-8")
        except OSError:
            output = ""
    if not output.strip() and messages:
        output = messages[-1]

    additional = {}
    if ssh_host:
        additional["ssh_host"] = ssh_host
        if remote_bin:
            additional["remote_bin"] = remote_bin
    if fork and session:
        additional["forked_from"] = session
    return actual_id, output, usage, additional


PI_QUOTA_PATTERNS = re.compile(
    r"reached (?:your monthly|today's) .*?(?:allowance|limit)"
    r"|monthly google ai ultra allowance reached"
    r"|insufficient_quota|quota exceeded|resource_exhausted|exceeded your current quota"
    r"|billing_hard_limit_reached|billing limit"
    r"|rate limit exceeded.*per (?:month|day)"
    r"|429.*(?:allowance|quota|limit)",
    re.I,
)
PI_AUTH_PATTERNS = re.compile(
    r"sign-in is no longer valid|run /login"
    r"|does not have an eligible google ai ultra plan"
    r"|is not available on the google ai ultra plan"
    r"|google ai ultra plan is currently unavailable in pi"
    r"|oauth client is not authorized|access_token_scope_insufficient"
    r"|invalid_api_key|incorrect api key provided"
    r"|401.*(?:api.?key|unauthorized|auth)",
    re.I,
)
PI_RESET_DURATION = re.compile(r"resets in\s+(?:(\d+)d)?\s*(?:(\d+)h)?\s*(?:(\d+)m)?", re.I)


def classify_pi_error(provider, text):
    if not text:
        return None, 0
    is_openai = str(provider or "").lower().startswith("openai")
    if PI_QUOTA_PATTERNS.search(text):
        seconds = 3600
        match = PI_RESET_DURATION.search(text)
        if match and any(match.groups()):
            days = int(match.group(1) or 0)
            hours = int(match.group(2) or 0)
            minutes = int(match.group(3) or 0)
            seconds = min(max(days * 86400 + hours * 3600 + minutes * 60, 300), 86400 * 7)
        reason = "pi_openai_quota_exhausted" if is_openai else "pi_quota_exhausted"
        return ("exhausted", reason, seconds)
    if PI_AUTH_PATTERNS.search(text):
        reason = "pi_openai_auth_invalid" if is_openai else "pi_auth_invalid"
        return ("auth_invalid", reason, 900)
    return None, 0


def _pi_message_text(message):
    parts = []
    for block in message.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
    return "".join(parts)


def _normalize_pi_usage(usage):
    if not isinstance(usage, dict):
        return None
    inp = int(usage.get("input") or 0)
    cached = int(usage.get("cacheRead") or 0)
    out = int(usage.get("output") or 0)
    reasoning = int(usage.get("reasoning") or 0)
    total = int(usage.get("totalTokens") or 0)
    return {
        "input_tokens": inp + cached,
        "output_tokens": out,
        "cached_input_tokens": cached,
        "reasoning_tokens": reasoning,
        "reasoning_output_tokens": reasoning,
        "total_tokens": total,
    }


def _merge_pi_usage(total, message_usage):
    normalized = _normalize_pi_usage(message_usage)
    if normalized is None:
        return total
    if total is None:
        return dict(normalized)
    for key in normalized:
        total[key] = total.get(key, 0) + normalized[key]
    return total


def run_pi(config, env_path, cwd, env, model, effort, session, prompt, timeout, progress,
           provider_override=None):
    gpt_mode = is_gpt_model_name(model)
    if provider_override:
        provider = provider_override
    elif gpt_mode:
        provider, _, _ = pi_openai_provider(config["bin"], cwd=cwd)
    else:
        provider = config.get("provider") or "google-ai-ultra"

    if config["mode"] == "api" and not gpt_mode:
        key, base = api_connection("pi", config)
        env["GEMINI_API_KEY"] = key
        if base:
            env["GOOGLE_GEMINI_BASE_URL"] = base
        if not provider_override and not config.get("provider"):
            provider = "google"

    available_models = pi_provider_models(provider)
    if gpt_mode or provider.lower().startswith("openai"):
        model_meta = pi_model_metadata(provider)
        resolved_model, resolved_effort = normalize_pi_gpt_model_and_effort(
            model, effort, available_models, model_meta=model_meta,
        )
    else:
        resolved_model, resolved_effort, _ = normalize_pi_model_and_effort(model, effort, available_models)
    command = [
        config["bin"], "-p", "--mode", "json",
        "--provider", provider,
        "--model", resolved_model,
    ]
    if resolved_effort:
        command += ["--thinking", resolved_effort]
    if session:
        command += ["--session-id", session]

    code, stdout, stderr = run_process(command, cwd, env, prompt, timeout, progress, observe_pi)

    actual_id = session
    assistant_messages = []
    for line in stdout.splitlines():
        row = object_line(line)
        kind = row.get("type")
        if kind == "session" and isinstance(row.get("id"), str) and row["id"]:
            actual_id = row["id"]
        elif kind == "message_end":
            msg = row.get("message")
            if isinstance(msg, dict) and msg.get("role") == "assistant":
                assistant_messages.append(msg)
        elif kind == "agent_end" and not assistant_messages:
            for msg in row.get("messages") or []:
                if isinstance(msg, dict) and msg.get("role") == "assistant":
                    assistant_messages.append(msg)

    last_assistant = assistant_messages[-1] if assistant_messages else None
    output = ""
    for msg in reversed(assistant_messages):
        candidate = _pi_message_text(msg)
        if candidate.strip():
            output = candidate
            break
    usage = None
    for msg in assistant_messages:
        usage = _merge_pi_usage(usage, msg.get("usage"))
    stop_reason = last_assistant.get("stopReason") if isinstance(last_assistant, dict) else None
    err_msg = last_assistant.get("errorMessage") if isinstance(last_assistant, dict) else None

    if code or stop_reason in ("error", "aborted") or (not output.strip() and err_msg):
        detail = diagnostic(err_msg, stderr)
        classified = classify_pi_error(provider, f"{err_msg or ''}\n{stderr or ''}")
        if classified[0] is not None:
            q_status, q_reason, cooldown = classified
            recorded = record_pi_quota_issue(env_path, provider, q_status, q_reason, cooldown)
            is_gpt = gpt_mode or provider.lower().startswith("openai")
            fallback_to = "codex" if is_gpt else "native_agy"
            fallback_label = "Codex CLI" if is_gpt else "Antigravity 原生 Gemini subagent"
            print("agent-cli-fallback " + json.dumps({
                "fallback_to": fallback_to,
                "fallback_to_native_agy": not is_gpt,
                "agent": "pi",
                "provider": provider,
                "error_kind": q_reason,
                "cooldown_until": recorded["cooldown_until"],
            }, ensure_ascii=True), file=sys.stderr, flush=True)
            raise AgentError(f"Pi ({provider}) 不可用，请立即降级使用 {fallback_label}。{detail}")
        raise AgentError(f"Pi（退出 {code}）\n{detail}")

    clear_pi_quota_state(env_path, provider=provider)
    session_id = valid_session_id(actual_id, "pi")
    return session_id, output, usage, {"provider": provider, "resolved_model": resolved_model}


class DshConnection:
    """Exchange newline-delimited ACP messages with the dsh process."""

    def __init__(self, process, timeout):
        self.process = process
        self.reader = selectors.DefaultSelector()
        self.reader.register(process.stdout, selectors.EVENT_READ)
        self.deadline = time.monotonic() + timeout if timeout is not None else None
        self.next_id = 0
        self.buffer = b""
        self.text = []
        self.usage = None
        self.permissions_cancelled = 0
        self.progress = None

    def send(self, data):
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", **data}).encode() + b"\n")
        self.process.stdin.flush()

    def read(self):
        while True:
            line, separator, rest = self.buffer.partition(b"\n")
            if separator:
                self.buffer = rest
                try:
                    frame = json.loads(line)
                except ValueError:
                    continue
                if isinstance(frame, dict):
                    return frame
            else:
                remaining = self.deadline - time.monotonic() if self.deadline is not None else None
                if (remaining is not None and remaining <= 0) or not self.reader.select(remaining):
                    raise AgentError("DSH ACP 等待响应超时。")
                data = os.read(self.process.stdout.fileno(), 65536)
                if not data:
                    raise AgentError("DSH ACP 在完成调用前退出。")
                self.buffer += data

    def request(self, method, params):
        self.next_id += 1
        self.send({"id": self.next_id, "method": method, "params": params})
        while True:
            frame = self.read()
            incoming = frame.get("method")
            if incoming and "id" in frame:
                if incoming == "session/request_permission":
                    self.permissions_cancelled += 1
                    result = {"result": {"outcome": {"outcome": "cancelled"}}}
                else:
                    result = {"error": {"code": -32601, "message": "Unsupported client request"}}
                self.send({"id": frame["id"], **result})
            elif incoming == "session/update":
                update = frame.get("params", {}).get("update", {})
                kind = update.get("sessionUpdate")
                if kind == "agent_message_chunk":
                    content = update.get("content", {})
                    if content.get("type") == "text":
                        text = content.get("text", "")
                        self.text.append(text)
                        if self.progress:
                            if text.strip():
                                self.progress.once("first_output")
                            self.progress.reply(text)
                elif self.progress and kind in {"tool_call", "tool_call_update"}:
                    self.progress.dsh_tool(update)
                elif self.progress and kind == "plan":
                    states = {"pending": "等待", "in_progress": "执行中", "completed": "已完成"}
                    plan = [f"{states.get(item.get('status'), '计划')}：{item['content']}"
                            for item in update.get("entries") or [] if isinstance(item, dict)
                            and isinstance(item.get("content"), str)]
                    if plan:
                        self.progress.tool_log("计划更新", plan, key=("dsh-plan",))
                elif kind == "usage_update":
                    self.usage = {key: value for key, value in update.items() if key != "sessionUpdate"}
            elif not incoming and frame.get("id") == self.next_id:
                if "error" in frame:
                    raise AgentError(f"DSH {method}\n{diagnostic(frame['error'].get('message'))}")
                return frame.get("result") or {}


def dsh_options(configs, name):
    return next((item for item in configs if item.get("id") == name), {})


def select_dsh_model(option, model, explicit_api):
    matches = set()
    for group in option.get("options", []):
        for choice in group.get("options", [group]):
            value = choice.get("value")
            if not isinstance(value, str):
                continue
            try:
                route = json.loads(value)
            except ValueError:
                continue
            if isinstance(route, list) and len(route) == 2:
                provider, identifier = route
                if explicit_api and provider != "deepseek-official":
                    continue
                if model == identifier or model == f"{provider}/{identifier}":
                    matches.add(value)
    if len(matches) == 1:
        return matches.pop()
    if matches:
        raise AgentError(f"DSH 有多个名为 {model} 的模型，请指定 provider/model。")
    raise AgentError(f"DSH ACP 没有公布模型 {model}。请在 DSH 的模型设置中检查 ID 和 provider。")


def run_dsh(config, cwd, env, temporary, model, effort, session, prompt, timeout, progress):
    command = [config["bin"], "--profile", "acp"]
    explicit_api = config["mode"] == "api"
    if explicit_api:
        key, base = api_connection("dsh", config)
        env["DEEPSEEK_API_KEY"] = key
        settings = dsh_settings()
        settings["llm-deepseek"] = {
            **(settings.get("llm-deepseek") or {}), "apiKeyEnv": "DEEPSEEK_API_KEY",
            "baseURL": base or "https://api.deepseek.com",
        }
        settings_path = temporary / "dsh-settings.json"
        write_private(settings_path, json.dumps(settings, default=str))
        patch_path = temporary / "dsh-patch.yaml"
        write_private(patch_path, json.dumps([{"id": "settings", "config": {"path": str(settings_path)}}]))
        command += ["--patch", str(patch_path)]

    with tempfile.TemporaryFile(mode="w+b", dir=temporary) as stderr, subprocess.Popen(
        command, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=stderr, start_new_session=True,
    ) as process:
        acp = DshConnection(process, timeout)
        try:
            if progress:
                progress.once("launched")
            handshake = acp.request("initialize", {
                "protocolVersion": 1, "clientCapabilities": {},
                "clientInfo": {"name": "agent-cli", "version": "1.0.0"},
            })
            capabilities = handshake.get("agentCapabilities", {}).get("sessionCapabilities", {})
            if handshake.get("protocolVersion") != 1 or "resume" not in capabilities:
                raise AgentError("当前 DSH ACP 版本缺少按 ID 续接的能力，请检查 CLI 版本。")
            session_params = {"cwd": str(cwd), "mcpServers": []}
            if session:
                session_params["sessionId"] = session
            reply = acp.request("session/resume" if session else "session/new", session_params)
            session_id = valid_session_id(session or reply.get("sessionId"), "dsh")
            if progress:
                progress.once("connected")
            configs = reply.get("configOptions") or []
            model_option = dsh_options(configs, "model")
            model_value = select_dsh_model(model_option, model, explicit_api)
            if model_option.get("currentValue") != model_value:
                reply = acp.request("session/set_config_option", {
                    "sessionId": session_id, "configId": "model", "value": model_value,
                })
                configs = reply.get("configOptions") or []
                if dsh_options(configs, "model").get("currentValue") != model_value:
                    raise AgentError("DSH ACP 未应用所选模型。")
            effort_option = dsh_options(configs, "reasoning_effort")
            efforts = [item["value"] for item in effort_option.get("options", [])]
            if effort not in efforts:
                raise AgentError(f"DSH 模型 {model} 的 effort 可选值为 {', '.join(efforts) or '无'}。")
            if effort_option.get("currentValue") != effort:
                reply = acp.request("session/set_config_option", {
                    "sessionId": session_id, "configId": "reasoning_effort", "value": effort,
                })
                updated = dsh_options(reply.get("configOptions") or [], "reasoning_effort")
                if updated.get("currentValue") != effort:
                    raise AgentError("DSH ACP 未应用所选 effort。")
            acp.text.clear()
            acp.usage = None
            acp.progress = progress
            reply = acp.request("session/prompt", {
                "sessionId": session_id, "prompt": [{"type": "text", "text": prompt}],
            })
            output = "".join(acp.text)
            stop_reason = reply.get("stopReason")
            if not output.strip() or stop_reason in ("cancelled", "refusal"):
                raise AgentError(f"DSH 未完成回答（{stop_reason}）。")
            if "close" in capabilities:
                acp.deadline = time.monotonic() + 5
                acp.request("session/close", {"sessionId": session_id})
            return session_id, output, acp.usage, {
                "stop_reason": stop_reason, "permission_requests_cancelled": acp.permissions_cancelled,
            }
        except (AgentError, BrokenPipeError) as error:
            stderr.seek(max(0, os.fstat(stderr.fileno()).st_size - 2500))
            details = stderr.read().decode("utf-8", errors="replace").strip()
            message = str(error)
            if details and details not in message:
                message += "\n" + details
            raise AgentError(message) from None
        finally:
            acp.reader.close()
            try:
                process.stdin.close()
                process.wait(timeout=3)
            except (subprocess.TimeoutExpired, BrokenPipeError, KeyboardInterrupt):
                stop_process(process)


@contextmanager
def session_guard(env_path, agent, session_id, cwd, ssh_host=None):
    state = env_path.parent / ".agent-cli" / agent
    record = state / f"{session_id}.json"
    with locked(record.with_suffix(".lock"), nonblocking=True):
        existing = json_file(record)
        old = existing.get("cwd")
        old_host = existing.get("ssh_host")
        if old and (old != str(cwd) or old_host != ssh_host):
            where = f"{old_host}:{old}" if old_host else old
            raise AgentError(f"这个 {agent} 会话的工作目录是 {where}。请用原主机与原目录续接。")
        yield record


def run_turn(args, env_path, progress):
    _, values = read_env(env_path)
    ssh_host = validate_ssh_host(args.ssh_host) if getattr(args, "ssh_host", None) else None
    remote_bin = validate_remote_bin(args.remote_bin) if getattr(args, "remote_bin", None) else None
    fork = bool(getattr(args, "fork", False))
    if ssh_host:
        cwd = validate_remote_cwd(args.cwd)
        config = agent_config(args.agent, values, Path.cwd())
    else:
        cwd = Path(args.cwd).expanduser().resolve(strict=True)
        if not cwd.is_dir():
            raise AgentError(f"工作目录不存在或不是目录。{cwd}")
        config = agent_config(args.agent, values, cwd)
        if not config["bin"]:
            binary = config["bin_override"] or args.agent
            raise AgentError(f"未找到 CLI {binary}。运行 status 检查路径，或设置 {AGENTS[args.agent]}_BIN。")
    model = args.model or config["model"]
    effort = args.effort or config["effort"]
    for name, value in (("model", model), ("effort", effort)):
        if not value or value.startswith("-") or any(c in value for c in "\n\r\0"):
            raise AgentError(f"请为 {args.agent} 指定有效的 --{name} 或设置相应默认值。")
    session = valid_session_id(args.session_id, args.agent) if args.session_id is not None else None
    if args.prompt is not None:
        prompt = args.prompt
    elif args.prompt_file:
        prompt = Path(args.prompt_file).expanduser().read_text(encoding="utf-8")
    elif not sys.stdin.isatty():
        prompt = sys.stdin.read()
    else:
        raise AgentError("请提供 --prompt、--prompt-file 或 stdin。")
    if not prompt.strip():
        raise AgentError("消息为空。")

    secrets = {
        value for value in (config["key"], *config["native"]["keys"], os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"))
        if isinstance(value, str) and value
    }
    if args.agent == "pi":
        secrets.update(pi_collect_secrets())
    env = os.environ.copy()
    env["AGENT_CLI_NESTED"] = "1"
    guard = session_guard(env_path, args.agent, session, cwd, ssh_host=ssh_host) if (session and not fork) else nullcontext()
    try:
        with guard as known_record, tempfile.TemporaryDirectory(prefix="agent-cli-") as temp:
            if progress:
                progress.secrets = sorted(secrets, key=len, reverse=True)
                progress.emit("configured", model=redact(model, secrets), effort=redact(effort, secrets))
                if args.workbench:
                    scope = args.workbench_scope or os.getenv("ANTIGRAVITY_CONVERSATION_ID") or "default"
                    db_path = env_path.parent / ".agent-cli" / "workbench.sqlite3"
                    progress.attach_workbench(
                        db_path, scope, cwd, redact(model, secrets), redact(effort, secrets), prompt,
                        native_id=None if fork else session,
                        existing_session_id=args.workbench_session,
                        ssh_host=ssh_host,
                        remote_bin=remote_bin,
                    )
            if args.agent == "claude":
                reply = run_claude(config, cwd, env, Path(temp), model, effort, session, prompt, args.timeout, progress,
                                   args.claude_auto_review, secrets)
            elif args.agent == "dsh":
                reply = run_dsh(config, cwd, env, Path(temp), model, effort, session, prompt, args.timeout, progress)
            elif args.agent == "pi":
                reply = run_pi(config, env_path, cwd, env, model, args.effort or "", session, prompt, args.timeout,
                               progress, args.pi_provider)
            else:
                codex_tier = "fast" if getattr(args, "fast", False) else getattr(args, "service_tier", None)
                reply = run_codex(
                    config, cwd, env, Path(temp), model, effort, session, prompt, args.timeout, progress,
                    args.codex_sandbox, service_tier=codex_tier,
                    ssh_host=ssh_host, remote_bin=remote_bin, fork=fork,
                )
            session_id, output, usage, additional = reply
            if progress:
                if isinstance(output, str) and output.strip():
                    progress.once("first_output")
                    progress.final_reply(output)
                additional.update(progress_file=str(progress.path), terminal_session=progress.terminal)
                if progress.workbench_session_id:
                    additional["workbench_scope"] = progress.workbench_scope
                    additional["workbench_session_id"] = progress.workbench_session_id
            record_obj = {"cwd": str(cwd)}
            if ssh_host:
                record_obj["ssh_host"] = ssh_host
            if remote_bin:
                record_obj["remote_bin"] = remote_bin
            record_data = json.dumps(record_obj, ensure_ascii=False) + "\n"
            try:
                if known_record:
                    write_private(known_record, record_data)
                else:
                    with session_guard(env_path, args.agent, session_id, cwd, ssh_host=ssh_host) as new_record:
                        write_private(new_record, record_data)
            except OSError as error:
                additional["session_warning"] = redact(f"本地工作目录记录保存失败。{error}", secrets)
    except (OSError, AgentError) as error:
        raise AgentError(redact(str(error), secrets)) from None
    return {
        "agent": args.agent, "cwd": str(cwd), "model": model, "effort": effort,
        "session_id": session_id, "resumed": (session is not None) and (not fork),
        "output": redact(output, secrets) if isinstance(output, str) else output,
        "usage": usage, **additional,
    }


def redact(text, secrets):
    for secret in sorted(secrets, key=len, reverse=True):
        text = text.replace(secret, "[redacted]")
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default_env = Path.home() / ".gemini/config/plugins/agent-cli/.env"
    parser.add_argument("--env-file", type=Path, default=default_env)
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status", help="detect local CLIs and their config")
    status.add_argument("--agent", choices=AGENTS)
    configure = commands.add_parser("setup", help="configure local CLIs")
    configure.add_argument("--agent", choices=AGENTS)
    run = commands.add_parser("run", help="send one prompt and return the native session ID")
    run.add_argument("agent", choices=AGENTS)
    run.add_argument("--cwd", required=True)
    run.add_argument("--model")
    run.add_argument("--effort")
    run.add_argument("--session-id")
    run.add_argument("--claude-auto-review", action="store_true",
                     help="start Claude in auto mode with Antigravity reviewing nontrivial shell commands")
    run.add_argument("--codex-sandbox", choices=CODEX_SANDBOX_MODES,
                     help="override Codex CLI sandbox policy (read-only, workspace-write, danger-full-access)")
    run.add_argument("--pi-provider", help="override Pi provider (default: google-ai-ultra)")
    run.add_argument("--fast", action="store_true",
                     help="Codex CLI only: enable fast mode (-c service_tier=fast)")
    run.add_argument("--service-tier", choices=("fast", "priority", "default"),
                     help="Codex CLI only: override service_tier (defaults to ~/.codex/config.toml)")
    run.add_argument("--ssh-host",
                     help="Codex CLI only: run Codex on a remote host via SSH (e.g. my-gpu-box or user@host)")
    run.add_argument("--remote-bin",
                     help="Codex CLI with --ssh-host only: remote Codex binary or wrapper (default: codex, e.g. ./codex-project)")
    run.add_argument("--fork", action="store_true",
                     help="Codex CLI only: fork --session-id into a new thread instead of resuming in-place")
    run.add_argument("--progress", action="store_true", help="emit progress milestones on stderr and to a private run log")
    run.add_argument("--display-stream", action="store_true", help="stream visible reply and tool events to stderr without storing them")
    run.add_argument("--workbench", action=argparse.BooleanOptionalAction,
                     help="sync live run state to the Antigravity side-pane MCP App workbench (default on in Antigravity)")
    run.add_argument("--workbench-scope", help="conversation scope ID for grouping runs in the workbench")
    run.add_argument("--workbench-session", help="existing workbench session ID to append this turn to")
    run.add_argument("--terminal", action="store_true", help="also open a separate tmux terminal session for this run")
    run.add_argument("--timeout", type=int, default=0, metavar="SECONDS",
                     help="optional run time limit in seconds (default 0: no limit)")
    prompts = run.add_mutually_exclusive_group()
    prompts.add_argument("--prompt")
    prompts.add_argument("--prompt-file")
    monitor = commands.add_parser("watch", help="follow one private run log until completion")
    monitor.add_argument("log", type=Path)
    review = commands.add_parser("review", help="return one decision to a pending Claude shell review")
    review.add_argument("--socket", type=Path, required=True)
    gemini_route = commands.add_parser("gemini-route", help="decide whether Gemini subagents should use pi or native AGY")
    gemini_route.add_argument("--model")
    gemini_route.add_argument("--effort")
    gemini_route.add_argument("--provider")
    gemini_route.add_argument("--cwd")
    gemini_route.add_argument("--clear-quota-cooldown", action="store_true")
    gemini_route.add_argument("--set-prefer-pi", choices=("true", "false", "auto"),
                              help="persist PI_PREFER_FOR_GEMINI_SUBAGENT in .env")
    gpt_route = commands.add_parser("gpt-route", help="decide whether GPT models should use pi or Codex CLI")
    gpt_route.add_argument("--model")
    gpt_route.add_argument("--effort")
    gpt_route.add_argument("--provider")
    gpt_route.add_argument("--cwd")
    gpt_route.add_argument("--clear-quota-cooldown", action="store_true")
    gpt_route.add_argument("--set-prefer-pi", choices=("true", "false", "auto"),
                           help="persist PI_PREFER_FOR_GPT in .env")
    args = parser.parse_args()
    env_path = args.env_file.expanduser().absolute()
    progress = None
    try:
        if args.command == "run":
            if args.timeout < 0:
                raise AgentError("--timeout 须为非负整数；0 表示不设运行时限。")
            args.timeout = args.timeout or None
            signal.signal(signal.SIGINT, signal.default_int_handler)
            signal.signal(signal.SIGTERM, signal.default_int_handler)
            if args.claude_auto_review:
                if args.agent != "claude":
                    raise AgentError("--claude-auto-review 仅适用于 Claude Code。")
                args.progress = True
            if args.codex_sandbox and args.agent != "codex":
                raise AgentError("--codex-sandbox 仅适用于 Codex CLI。")
            if args.ssh_host and args.agent != "codex":
                raise AgentError("--ssh-host 仅适用于 Codex CLI。")
            if args.remote_bin:
                if args.agent != "codex":
                    raise AgentError("--remote-bin 仅适用于 Codex CLI。")
                if not args.ssh_host:
                    raise AgentError("--remote-bin 须与 --ssh-host 一起使用。")
            if args.fork:
                if args.agent != "codex":
                    raise AgentError("--fork 仅适用于 Codex CLI。")
                if not args.session_id:
                    raise AgentError("--fork 须与 --session-id 一起使用。")
            if args.workbench is None:
                is_nested = os.getenv("AGENT_CLI_NESTED") == "1"
                args.workbench = (not is_nested) and env_path == default_env and bool(
                    args.workbench_scope or os.getenv("ANTIGRAVITY_CONVERSATION_ID") or args.workbench_session
                )
            if args.progress or args.terminal or args.display_stream or args.workbench:
                progress = Progress(env_path.parent / ".agent-cli" / "progress", args.agent, args.display_stream)
                if args.terminal:
                    progress.open_terminal(Path(__file__).resolve())
            result = run_turn(args, env_path, progress)
            if progress:
                progress.finish("completed", session_id=result["session_id"], usage=result.get("usage"))
            print(json.dumps(result, ensure_ascii=False))
        elif args.command == "watch":
            watch(args.log.expanduser())
        elif args.command == "review":
            try:
                answer_review(args.socket)
            except (KeyError, ValueError, TypeError) as error:
                raise AgentError(f"未提交审查决定：{error}") from None
        elif args.command == "gemini-route":
            cwd = Path(args.cwd).expanduser().resolve() if args.cwd else Path.cwd()
            if args.set_prefer_pi is not None:
                val = "" if args.set_prefer_pi == "auto" else args.set_prefer_pi
                update_env(env_path, {"PI_PREFER_FOR_GEMINI_SUBAGENT": val})
            _, values = read_env(env_path)
            config = agent_config("pi", values, cwd)
            target_provider = args.provider or config.get("provider") or "google-ai-ultra"
            if args.clear_quota_cooldown:
                clear_pi_quota_state(env_path, provider=target_provider)
            info = pi_google_subscription_status(
                config["bin"], env_path=env_path, cwd=cwd,
                provider_override=args.provider or config.get("provider") or None,
                requested_model=args.model or config.get("model"),
                requested_effort=args.effort or config.get("effort"),
                prefer_enabled=config.get("prefer_pi_enabled", True),
                prefer_setting=config.get("prefer_pi_setting", "auto"),
            )
            print(json.dumps(info, ensure_ascii=False, indent=2))
        elif args.command == "gpt-route":
            cwd = Path(args.cwd).expanduser().resolve() if args.cwd else Path.cwd()
            if args.set_prefer_pi is not None:
                val = "" if args.set_prefer_pi == "auto" else args.set_prefer_pi
                update_env(env_path, {"PI_PREFER_FOR_GPT": val})
            _, values = read_env(env_path)
            config = agent_config("pi", values, cwd)
            codex_cfg = agent_config("codex", values, cwd)
            if args.clear_quota_cooldown:
                target_provider = args.provider or pi_openai_provider(config["bin"], cwd=cwd)[0]
                clear_pi_quota_state(env_path, provider=target_provider)
            info = pi_gpt_status(
                config["bin"], codex_bin=codex_cfg["bin"], env_path=env_path, cwd=cwd,
                provider_override=args.provider,
                requested_model=args.model or codex_cfg.get("model") or "gpt-5.4",
                requested_effort=args.effort or codex_cfg.get("effort") or "high",
                prefer_enabled=config.get("prefer_pi_gpt_enabled", True),
                prefer_setting=config.get("prefer_pi_gpt_setting", "auto"),
            )
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            agents = (args.agent,) if args.agent else AGENTS
            cwd = Path.cwd()
            if args.command == "setup":
                setup(env_path, agents, cwd)
            else:
                _, values = read_env(env_path)
                info = []
                for agent in agents:
                    try:
                        info.append(native_status(agent, agent_config(agent, values, cwd), cwd, env_path=env_path))
                    except AgentError as error:
                        info.append({"agent": agent, "error": str(error)})
                print(json.dumps({"env_file": str(env_path), "agents": info}, ensure_ascii=False, indent=2))
        return 0
    except subprocess.TimeoutExpired as error:
        if progress:
            progress.finish("failed", reason="timeout", error_text=f"CLI 调用超过 {error.timeout} 秒。")
        print(f"CLI 调用超过 {error.timeout} 秒。", file=sys.stderr)
    except (AgentError, OSError, EOFError) as error:
        if progress and not progress.file.closed:
            progress.finish("failed", reason="cli_or_config_error", error_text=str(error))
        print(f"agent-cli · {error}", file=sys.stderr)
    except KeyboardInterrupt:
        if progress and not progress.file.closed:
            progress.finish("cancelled", error_text="用户已取消。")
        print("agent-cli · 已取消。", file=sys.stderr)
        return 130
    return 1


if __name__ == "__main__":
    sys.exit(main())
