#!/usr/bin/env python3
"""Antigravity MCP App server for the live Agent CLI side-pane workbench."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN_ROOT = HERE.parent
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "agent-cli" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from agent_config import AGENTS, agent_config, read_env
from agent_store import AGENT_LABELS, WorkbenchStore, default_db_path

RESOURCE_URI = "ui://agent-cli/workbench"
MIME_TYPE = "text/html;profile=mcp-app"
PROTOCOL_VERSIONS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
SERVER_VERSION = "1.2.1-agy"


def configured_defaults():
    env_path = PLUGIN_ROOT / ".env"
    _, values = read_env(env_path)
    cwd = Path.cwd()
    out = {}
    for agent in AGENTS:
        try:
            cfg = agent_config(agent, values, cwd)
            out[agent] = {
                "model": cfg.get("model") or "",
                "effort": cfg.get("effort") or "",
                "available": bool(cfg.get("bin")),
            }
        except Exception:
            out[agent] = {"model": "", "effort": "", "available": False}
    return out

TOOLS = [
    {
        "name": "agent_cli_open_workbench",
        "title": "Agent 工作台",
        "description": "Open or focus the live Agent CLI side-pane workbench showing streaming replies, tool execution logs, token usage, and sessions for Codex, Claude Code, DSH, and Pi (Gemini).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "scope": {"type": "string", "description": "Optional conversation scope ID (ANTIGRAVITY_CONVERSATION_ID)."},
                "session_id": {"type": "string", "description": "Optional workbench session ID to focus."},
            },
            "additionalProperties": False,
        },
        "_meta": {
            "ui": {"resourceUri": RESOURCE_URI, "visibility": ["model"]},
            "com.google.antigravity/ui": {
                "entrypoints": [
                    {"type": "aux_pane", "title": "Agent 工作台"},
                    {"type": "global", "title": "Agent 工作台"},
                ]
            },
        },
    },
    {
        "name": "agent_cli_state",
        "title": "Read workbench state",
        "description": "Fetch the latest sessions list and active session transcript from the local Agent CLI store.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "scope": {"type": "string"},
                "session_id": {"type": "string"},
                "include_all_scopes": {"type": "boolean"},
                "since_version": {"type": "integer"},
            },
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
    {
        "name": "agent_cli_action",
        "title": "Workbench session action",
        "description": "Archive, unarchive, delete a workbench session, save sidebar layout prefs, or start a follow-up turn.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["archive", "unarchive", "delete", "send_turn", "save_prefs"]},
                "session_id": {"type": "string"},
                "scope": {"type": "string"},
                "agent": {"type": "string", "enum": ["codex", "claude", "dsh", "pi"]},
                "cwd": {"type": "string"},
                "model": {"type": "string"},
                "effort": {"type": "string"},
                "prompt": {"type": "string"},
                "sidebar_width": {"type": "integer"},
                "sidebar_collapsed": {"type": "boolean"},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
        "_meta": {"ui": {"visibility": ["app"]}},
    },
]


class RpcError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def build_html():
    html = (HERE / "workbench.html").read_text(encoding="utf-8")
    md_path = PLUGIN_ROOT / "assets" / "markdown-it-15.0.3.min.js"
    if md_path.is_file():
        md_js = md_path.read_text(encoding="utf-8")
        md_js = re.sub(r"</script", r"<\\/script", md_js, flags=re.I)
        html = html.replace("<!-- __MARKDOWN_IT__ -->", f"<script>{md_js}</script>")
    else:
        html = html.replace("<!-- __MARKDOWN_IT__ -->", "")
    return html


def launch_followup_turn(store, args):
    prompt = (args.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("消息内容不能为空。")
    sid = args.get("session_id")
    existing = store.get_session(sid) if sid else None

    if existing is not None:
        if existing["busy"]:
            raise ValueError("该会话仍在运行中，请等待当前轮次结束。")
        agent = existing["agent"]
        cwd = existing["cwd"]
        model = args.get("model") or existing["model"]
        effort = args.get("effort") or existing["effort"]
        scope = existing["scope"]
        native_id = existing["native_id"]
        target_sid = existing["id"]
        ssh_host = existing.get("ssh_host")
        remote_bin = existing.get("remote_bin")
    else:
        agent = args.get("agent") or "codex"
        if agent not in AGENT_LABELS:
            raise ValueError(f"不支持的 Agent：{agent}")
        cwd = args.get("cwd") or str(Path.home())
        if not Path(cwd).is_dir():
            raise ValueError(f"工作目录不存在：{cwd}")
        model = args.get("model") or ""
        effort = args.get("effort") or ""
        scope = args.get("scope") or os.getenv("ANTIGRAVITY_CONVERSATION_ID") or "default"
        native_id = None
        target_sid = None
        ssh_host = None
        remote_bin = None

    cli_script = SCRIPTS_DIR / "agent_cli.py"
    command = [
        sys.executable, "-B", str(cli_script), "run", agent,
        "--cwd", cwd, "--workbench", "--workbench-scope", scope,
    ]
    if ssh_host:
        command += ["--ssh-host", ssh_host]
        if remote_bin:
            command += ["--remote-bin", remote_bin]
    if model:
        command += ["--model", model]
    if effort:
        command += ["--effort", effort]
    if target_sid:
        command += ["--workbench-session", target_sid]
    if native_id:
        command += ["--session-id", native_id]
    command += ["--prompt", prompt]

    spawn_cwd = str(Path.home()) if ssh_host else cwd
    subprocess.Popen(
        command,
        cwd=spawn_cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return {"launched": True, "session_id": target_sid, "scope": scope, "agent": agent}


class AgentWorkbenchServer:
    def __init__(self, db_path=None):
        self.db_path = Path(db_path) if db_path else default_db_path()

    def _store(self):
        return WorkbenchStore(self.db_path)

    def dispatch(self, method, params):
        if method == "initialize":
            version = params.get("protocolVersion")
            if not isinstance(version, str) or not version.strip():
                raise RpcError(-32602, "Expected a protocol version string.")
            return {
                "protocolVersion": version if version in PROTOCOL_VERSIONS else "2025-11-25",
                "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": {"name": "agent-cli-workbench", "title": "Agent CLI", "version": SERVER_VERSION},
            }
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "resources/list":
            return [{"uri": RESOURCE_URI, "name": "Agent 工作台", "mimeType": MIME_TYPE}] if False else {
                "resources": [{"uri": RESOURCE_URI, "name": "Agent 工作台", "mimeType": MIME_TYPE}]
            }
        if method == "resources/read":
            if params.get("uri") != RESOURCE_URI:
                raise RpcError(-32602, "Unknown resource.")
            return {
                "contents": [{
                    "uri": RESOURCE_URI,
                    "mimeType": MIME_TYPE,
                    "text": build_html(),
                    "_meta": {
                        "ui": {
                            "prefersBorder": False,
                            "csp": {"connectDomains": [], "resourceDomains": []},
                        }
                    },
                }]
            }
        if method == "tools/call":
            return self.call_tool(params)
        raise RpcError(-32601, "Method not found.")

    def call_tool(self, params):
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            return {"content": [{"type": "text", "text": "参数须为对象。"}], "isError": True}
        store = self._store()
        try:
            if name == "agent_cli_open_workbench":
                scope = args.get("scope") or os.getenv("ANTIGRAVITY_CONVERSATION_ID") or ""
                sid = args.get("session_id")
                snap = store.snapshot(scope=scope or None, session_id=sid)
                snap["defaults"] = configured_defaults()
                snap["home"] = str(Path.home())
                active = snap.get("active_session")
                if active:
                    summary = f"已打开 Agent 工作台：{active['name']}（{active['model']} · {active['effort']}，状态：{active['status']}）。"
                else:
                    summary = "已打开 Agent 工作台。当前暂无活跃运行会话。"
                return {
                    "content": [{"type": "text", "text": summary}],
                    "structuredContent": snap,
                }
            if name == "agent_cli_state":
                snap = store.snapshot(
                    scope=args.get("scope") or None,
                    session_id=args.get("session_id") or None,
                    include_all_scopes=bool(args.get("include_all_scopes")),
                    since_version=args.get("since_version"),
                )
                if not snap.get("unchanged"):
                    snap["defaults"] = configured_defaults()
                    snap["home"] = str(Path.home())
                return {"content": [], "structuredContent": snap}
            if name == "agent_cli_action":
                action = args.get("action")
                if action == "send_turn":
                    result = launch_followup_turn(store, args)
                    return {"content": [], "structuredContent": result}
                if action == "save_prefs":
                    width = args.get("sidebar_width")
                    if width is not None:
                        width = max(56, min(460, int(width)))
                    saved = store.save_prefs(
                        args.get("scope") or "default",
                        sidebar_width=width,
                        sidebar_collapsed=args.get("sidebar_collapsed"),
                    )
                    return {"content": [], "structuredContent": saved}
                sid = args.get("session_id")
                if not sid:
                    raise ValueError("缺少 session_id。")
                ok, msg = store.manage_session(sid, action)
                if not ok:
                    raise ValueError(msg)
                return {"content": [], "structuredContent": {"ok": True, "action": action, "session_id": sid}}
            raise ValueError(f"未知工具：{name}")
        except (OSError, ValueError, TypeError) as error:
            return {"content": [{"type": "text", "text": str(error)}], "isError": True}
        finally:
            store.close()

    def handle(self, message):
        request_id = None
        try:
            if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
                raise RpcError(-32600, "Invalid JSON-RPC request.")
            request_id = message.get("id")
            if "id" in message and (isinstance(request_id, bool) or not isinstance(request_id, (str, int))):
                request_id = None
                raise RpcError(-32600, "Invalid request id.")
            if not isinstance(message.get("method"), str):
                raise RpcError(-32600, "Invalid method.")
            if "id" not in message:
                return None
            params = message.get("params", {})
            if not isinstance(params, dict):
                raise RpcError(-32602, "Expected object parameters.")
            result = self.dispatch(message["method"], params)
            return {"jsonrpc": "2.0", "id": request_id, "result": result}
        except RpcError as error:
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": error.code, "message": str(error)}}


def main():
    server = AgentWorkbenchServer()
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            response = {"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32700, "message": "Invalid JSON."}}
        else:
            response = server.handle(message)
        if response is not None:
            print(json.dumps(response, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
