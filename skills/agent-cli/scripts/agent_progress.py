"""Private progress events, tmux viewer, and live SQLite workbench sync."""

import json
import os
import selectors
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from agent_store import WorkbenchStore

FINISHED = {"completed", "failed", "cancelled"}
LABELS = {
    "starting": "准备启动", "configured": "模型已选定", "terminal": "独立终端已开启",
    "terminal_unavailable": "无法开终端，日志仍可查看",
    "workbench": "工作台会话已创建", "workbench_unavailable": "工作台同步不可用",
    "launched": "CLI 已启动", "connected": "会话已初始化", "first_output": "收到首条可见输出",
    "tool_started": "工具开始", "tool_finished": "工具结束", "completed": "已完成",
    "failed": "运行失败", "cancelled": "已取消",
}
TMUX = ("-L", "agent-cli-progress")
VIEW_CHUNK_SIZE = 16_384


class Progress:
    def __init__(self, directory, agent, display_stream=False):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, path = tempfile.mkstemp(dir=directory, prefix=f"{agent}-", suffix=".jsonl")
        self.file = os.fdopen(fd, "w", encoding="utf-8", buffering=1)
        self.path = Path(path)
        self.run = self.path.stem
        self.agent = agent
        self.start = time.monotonic()
        self.terminal = None
        self.seen = set()
        self.display_stream = display_stream
        self.store = None
        self.workbench_scope = None
        self.workbench_session_id = None
        self.secrets = ()
        self.pending = ""
        self.reply_stream = None
        self.claude_blocks = {}
        self.claude_message_id = None
        self.claude_block_index = None
        self.claude_next_stream = 0
        self.codex_messages = {}
        self.pi_msg_seq = 0
        self.pi_tools = {}
        self.pi_tool_titles = {}
        self.pi_tool_files = {}
        self.cwd = None
        self.tool_updates = {}
        self.dsh_tools = {}
        self.emit("starting", progress_file=str(self.path))

    def _redact(self, text):
        for secret in self.secrets:
            text = text.replace(secret, "[redacted]")
        return text

    def attach_workbench(self, db_path, scope, cwd, model, effort, prompt, *,
                         native_id=None, existing_session_id=None,
                         ssh_host=None, remote_bin=None):
        try:
            store = WorkbenchStore(db_path)
            sid, auto_open = store.open_session(
                scope, self.agent, cwd, model, effort, self._redact(prompt),
                native_id=native_id,
                existing_session_id=existing_session_id,
                progress_file=str(self.path),
                terminal_session=self.terminal,
                owner_pid=os.getpid(),
                ssh_host=ssh_host,
                remote_bin=remote_bin,
            )
        except (OSError, sqlite3.Error):
            self.emit("workbench_unavailable")
            return
        self.store = store
        self.workbench_scope = scope
        self.workbench_session_id = sid
        self.cwd = str(cwd)
        self.emit("workbench", scope=scope, session_id=sid, auto_open=auto_open)

    def view(self, kind, text, *, stream=None):
        if not (self.display_stream or self.store) or not isinstance(text, str) or not text:
            return
        text = self._redact(text)
        if self.store and self.workbench_session_id and kind == "reply":
            try:
                self.store.append_reply(
                    self.workbench_session_id, text,
                    stream_key=str(stream if stream is not None else "default"),
                )
            except sqlite3.Error:
                pass
        if not self.display_stream or kind == "reply_final":
            return
        for start in range(0, len(text), VIEW_CHUNK_SIZE):
            event = {"kind": kind, "text": text[start:start + VIEW_CHUNK_SIZE]}
            if stream is not None:
                event["stream"] = stream
            if start:
                event["append"] = True
            print("agent-cli-view " + json.dumps(event), file=sys.stderr, flush=True)

    def reply(self, chunk, *, stream=None):
        if not (self.display_stream or self.store) or not isinstance(chunk, str) or not chunk:
            return
        if stream != self.reply_stream:
            self.flush_reply()
            self.reply_stream = stream
        text = self._redact(self.pending + chunk)
        hold = self.secret_tail(text)
        self.pending = text[-hold:] if hold else ""
        self.view("reply", text[:-hold] if hold else text, stream=stream)

    def final_reply(self, output):
        self.flush_reply()
        if self.store and self.workbench_session_id and isinstance(output, str) and output.strip():
            try:
                self.store.set_final_reply(self.workbench_session_id, self._redact(output))
            except sqlite3.Error:
                pass

    def claude_text(self, index, text, *, snapshot=False):
        if index not in self.claude_blocks:
            self.claude_blocks[index] = (self.claude_next_stream, "")
            self.claude_next_stream += 1
        stream, previous = self.claude_blocks[index]
        if snapshot:
            if text.startswith(previous):
                self.claude_blocks[index] = (stream, text)
                self.reply(text[len(previous):], stream=stream)
            elif not previous.startswith(text):
                self.reply("\n" + text)
        else:
            self.claude_blocks[index] = (stream, previous + text)
            self.reply(text, stream=stream)

    def codex_text(self, item_id, text):
        previous = self.codex_messages.get(item_id, "")
        if text.startswith(previous):
            delta = text[len(previous):]
            self.codex_messages[item_id] = text
            if delta:
                self.reply(delta, stream=item_id)
        elif not previous.startswith(text):
            self.codex_messages[item_id] = text
            self.reply("\n" + text, stream=item_id)

    def secret_tail(self, text):
        hold = 0
        for secret in self.secrets:
            for size in range(min(len(text), len(secret) - 1), hold, -1):
                if text.endswith(secret[:size]):
                    hold = size
                    break
        return hold

    def tool_log(self, title, output=None, *, key=None, live=False):
        if not (self.display_stream or self.store):
            return
        self.flush_reply()
        detail = self._redact(tool_text(output))
        clean_title = self._redact(str(title))
        text = f"{clean_title}\n{detail}" if detail else clean_title
        if live:
            hold = self.secret_tail(text)
            if hold:
                text = text[:-hold]
                detail = detail[:-hold] if hold <= len(detail) else ""
        if self.store and self.workbench_session_id:
            try:
                store_key = json.dumps(key, ensure_ascii=False) if key is not None else None
                self.store.upsert_tool(self.workbench_session_id, store_key, clean_title, detail)
            except sqlite3.Error:
                pass
        if not self.display_stream:
            return
        if key is None:
            self.view("log", text)
            return
        index, previous = self.tool_updates.get(key, (len(self.tool_updates), ""))
        if not detail and previous.startswith(text + "\n"):
            return
        if text == previous:
            return
        self.tool_updates[key] = (index, text)
        if text.startswith(previous):
            self.view("log", text[len(previous):], stream=index)
        else:
            self.view("log", "\n" + text, stream=index)

    def dsh_tool(self, update):
        key = update.get("toolCallId")
        previous_title, previous_status = self.dsh_tools.get(key, ("工具", "pending"))
        title = update.get("title") or previous_title
        status = update.get("status") or previous_status
        if key is not None:
            self.dsh_tools[key] = (title, status)
        phase = {"pending": "等待", "in_progress": "执行中", "completed": "返回", "failed": "失败",
                 "cancelled": "已取消"}.get(status, "更新")
        if status != "pending":
            self.tool("tool_started" if status == "in_progress" else "tool_finished", key)
        content = tool_text(update.get("content"))
        raw = tool_text(update.get("rawOutput"))
        detail = "\n".join(dict.fromkeys(part for part in (content, raw) if part))
        self.tool_log(f"{title} · {phase}", detail, key=("dsh", key) if key is not None else None,
                      live=status in ("pending", "in_progress"))

    def flush_reply(self):
        self.view("reply", self.pending, stream=self.reply_stream)
        self.pending = ""

    def emit(self, event, **details):
        data = {"event": event, "run": self.run, "agent": self.agent,
                "elapsed": round(time.monotonic() - self.start, 2), **details}
        line = json.dumps(data, ensure_ascii=True)
        self.file.write(line + "\n")
        print("agent-cli-progress " + line, file=sys.stderr, flush=True)

    def once(self, event):
        if event not in self.seen:
            self.seen.add(event)
            self.emit(event)

    def tool(self, phase, key):
        marker = (phase, key)
        if marker not in self.seen:
            self.seen.add(marker)
            self.emit(phase)

    def open_terminal(self, entrypoint):
        binary = shutil.which("tmux")
        if binary:
            command = [binary, *TMUX, "-f", "/dev/null"]
            name = f"agent-cli-{self.run}"
            environment = {key: os.environ[key] for key in (
                "PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TMPDIR", "TMUX_TMPDIR",
            ) if key in os.environ}
            try:
                result = subprocess.run(
                    command + ["new-session", "-d", "-s", name, "-n", "progress",
                               sys.executable, "-B", str(entrypoint), "watch", str(self.path)],
                    capture_output=True, timeout=5, env=environment,
                )
                if result.returncode == 0:
                    subprocess.run(
                        command + ["set-option", "-w", "-t", f"{name}:0", "remain-on-exit", "on"],
                        capture_output=True, timeout=5, env=environment,
                    )
                    self.terminal = name
                    if self.store and self.workbench_session_id:
                        try:
                            self.store.set_terminal(self.workbench_session_id, name)
                        except sqlite3.Error:
                            pass
                    self.emit("terminal", terminal_session=name)
                    return
            except (OSError, subprocess.TimeoutExpired):
                pass
        self.emit("terminal_unavailable")

    def finish(self, event, **details):
        elapsed = round(time.monotonic() - self.start, 2)
        try:
            self.flush_reply()
            if self.store and self.workbench_session_id:
                try:
                    self.store.finish_session(
                        self.workbench_session_id,
                        event,
                        native_id=details.get("session_id"),
                        elapsed=elapsed,
                        usage=details.get("usage"),
                        error_text=details.get("error_text"),
                    )
                except sqlite3.Error:
                    pass
                finally:
                    self.store.close()
                    self.store = None
            emit_details = {k: v for k, v in details.items() if k not in ("usage", "error_text")}
            self.emit(event, **emit_details)
        finally:
            self.file.close()


def display(value):
    return "".join(c for c in str(value) if c.isprintable())


def watch(path):
    with path.open(encoding="utf-8") as file:
        offset = 0
        while True:
            line = file.readline()
            if not line.endswith("\n"):
                file.seek(offset)
                time.sleep(0.15)
                continue
            offset = file.tell()
            row = json.loads(line)
            event = row.get("event")
            if event not in LABELS:
                continue
            fields = "  ".join(f"{key}={display(row[key])}" for key in
                               ("model", "effort", "terminal_session", "session_id", "reason") if row.get(key))
            print(f"[{row['elapsed']:6.2f}s] {display(row['run'])} · {LABELS[event]}  {fields}".rstrip(), flush=True)
            if event in FINISHED:
                return


def stream_command(process, command, text, timeout, on_line):
    """Drain all three pipes without blocking on a long input or hiding output."""
    pending = memoryview(text.encode())
    stdout = bytearray()
    stderr = bytearray()
    offset = 0
    deadline = time.monotonic() + timeout if timeout is not None else None
    with selectors.DefaultSelector() as sel:
        for pipe in (process.stdout, process.stderr):
            sel.register(pipe, selectors.EVENT_READ)
        if pending:
            sel.register(process.stdin, selectors.EVENT_WRITE)
        else:
            process.stdin.close()
        while sel.get_map():
            time_left = deadline - time.monotonic() if deadline is not None else None
            if (time_left is not None and time_left <= 0) or not (ready := sel.select(time_left)):
                raise subprocess.TimeoutExpired(command, timeout)
            for key, _ in ready:
                pipe = key.fileobj
                if pipe is process.stdin:
                    try:
                        pending = pending[os.write(key.fd, pending[:512]):]
                    except BrokenPipeError:
                        pending = pending[:0]
                    if not pending:
                        sel.unregister(pipe)
                        pipe.close()
                    continue
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    sel.unregister(pipe)
                    continue
                if pipe is process.stderr:
                    stderr.extend(chunk)
                    continue
                stdout.extend(chunk)
                while (end := stdout.find(b"\n", offset)) != -1:
                    on_line(stdout[offset:end].decode("utf-8", errors="replace"))
                    offset = end + 1
    if offset < len(stdout):
        on_line(stdout[offset:].decode("utf-8", errors="replace"))
    process.wait(timeout=max(0, deadline - time.monotonic()) if deadline is not None else None)
    return stdout.decode("utf-8", errors="replace"), stderr.decode("utf-8", errors="replace")


def object_line(line):
    try:
        row = json.loads(line)
        return row if isinstance(row, dict) else {}
    except ValueError:
        return {}


def tool_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(filter(None, map(tool_text, value)))
    if isinstance(value, dict):
        if value.get("type") not in (None, "text", "content", "resource", "resource_link"):
            return ""
        return "\n".join(filter(None, (tool_text(value[key]) for key in
                                      ("stdout", "stderr", "output", "text", "content") if key in value)))
    return ""


def observe_claude(line, progress):
    row = object_line(line)
    kind = row.get("type")
    if kind == "system" and row.get("subtype") == "init":
        progress.once("connected")
    elif kind == "stream_event":
        event = row.get("event") or {}
        delta = event.get("delta") or {}
        block = event.get("content_block") or {}
        event_type = event.get("type")
        if event_type == "message_start":
            progress.claude_blocks.clear()
            progress.claude_message_id = (event.get("message") or {}).get("id")
            progress.claude_block_index = None
        elif event_type == "content_block_start":
            progress.claude_block_index = event.get("index")
        if event_type == "content_block_start" and block.get("type") == "tool_use":
            claude_tool(block, progress)
        text = (delta.get("text") if event_type == "content_block_delta" and delta.get("type") == "text_delta"
                else block.get("text") if event_type == "content_block_start" and block.get("type") == "text" else None)
        if isinstance(text, str) and text:
            if text.strip():
                progress.once("first_output")
            progress.claude_text(event.get("index", 0), text)
    elif kind == "assistant":
        message = row.get("message") or {}
        content = message.get("content", [])
        same_message = bool(progress.claude_message_id and message.get("id") == progress.claude_message_id)
        for index, block in enumerate(content):
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and block.get("text", "").strip():
                progress.once("first_output")
                if same_message and len(content) == 1 and progress.claude_block_index is not None:
                    index = progress.claude_block_index
                progress.claude_text(index, block["text"], snapshot=True)
            elif block.get("type") == "tool_use":
                claude_tool(block, progress)
        if not same_message:
            progress.claude_blocks.clear()
    elif kind == "user":
        content = (row.get("message") or {}).get("content")
        if isinstance(content, list) and any(isinstance(block, dict) and block.get("type") == "tool_result" for block in content):
            progress.emit("tool_finished")
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    key = block.get("tool_use_id")
                    progress.tool_log("工具出错" if block.get("is_error") else "工具返回", block.get("content"),
                                      key=("claude-result", key) if key is not None else None)


def claude_tool(block, progress):
    tool_id = block.get("id")
    if tool_id:
        progress.tool("tool_started", tool_id)
    else:
        progress.emit("tool_started")
    tool = block.get("name") or "工具"
    params = block.get("input") or {}
    title = f"调用 {tool}"
    command = params.get("command") if tool == "Bash" else None
    path = params.get("file_path") if tool in ("Read", "Write", "Edit") else None
    detail = f"$ {command}" if isinstance(command, str) else path if isinstance(path, str) else None
    progress.tool_log(title, detail, key=("claude-tool", tool_id) if tool_id else None)


def observe_codex(line, progress):
    row = object_line(line)
    kind = row.get("type")
    if kind in ("thread.started", "turn.started"):
        progress.once("connected")
        return
    if kind not in ("item.started", "item.updated", "item.completed"):
        return
    item = row.get("item") or {}
    if not isinstance(item, dict):
        return
    item_type = item.get("type")
    item_id = item.get("id")
    is_done = kind == "item.completed"

    if item_type == "agent_message":
        text = item.get("text")
        if isinstance(text, str) and text.strip():
            progress.once("first_output")
            progress.codex_text(item_id or "agent_message", text)
    elif item_type == "command_execution":
        status = item.get("status") or ("completed" if is_done else "in_progress")
        phase = {"in_progress": "执行中", "completed": "返回", "failed": "失败",
                 "declined": "已拒绝"}.get(status, "返回" if is_done else "执行中")
        progress.tool("tool_started" if status == "in_progress" else "tool_finished", item_id or "cmd")
        command = item.get("command")
        label = f"$ {command}" if isinstance(command, str) and command.strip() else f"命令执行 · {phase}"
        parts = []
        output = item.get("aggregated_output")
        if isinstance(output, str) and output.strip():
            parts.append(output.strip())
        exit_code = item.get("exit_code")
        if exit_code not in (None, 0):
            parts.append(f"退出码：{exit_code}")
        progress.tool_log(label, "\n".join(parts) or None,
                          key=("codex-cmd", item_id) if item_id is not None else None,
                          live=status == "in_progress")
    elif item_type == "file_change":
        status = item.get("status") or ("completed" if is_done else "in_progress")
        progress.tool("tool_started" if status == "in_progress" else "tool_finished", item_id or "file")
        changes = []
        for entry in item.get("changes") or []:
            if isinstance(entry, dict) and isinstance(entry.get("path"), str):
                changes.append(f"{entry.get('kind', 'update')}: {entry['path']}")
        progress.tool_log("文件变更", "\n".join(changes) or None,
                          key=("codex-file", item_id) if item_id is not None else None,
                          live=status == "in_progress")
    elif item_type == "mcp_tool_call":
        status = item.get("status") or ("completed" if is_done else "in_progress")
        progress.tool("tool_started" if status == "in_progress" else "tool_finished", item_id or "mcp")
        server = item.get("server") or ""
        tool = item.get("tool") or "tool"
        title = f"MCP {server}/{tool}" if server else f"MCP {tool}"
        detail = tool_text(item.get("result")) or tool_text(item.get("error"))
        progress.tool_log(title, detail or None,
                          key=("codex-mcp", item_id) if item_id is not None else None,
                          live=status == "in_progress")
    elif item_type == "web_search":
        progress.tool("tool_started" if not is_done else "tool_finished", item_id or "search")
        query = item.get("query")
        progress.tool_log("网页搜索", f"搜索词：{query}" if isinstance(query, str) and query.strip() else None,
                          key=("codex-search", item_id) if item_id is not None else None,
                          live=not is_done)
    elif item_type == "todo_list":
        entries = []
        for entry in item.get("items") or []:
            if isinstance(entry, dict) and isinstance(entry.get("text"), str):
                state = "已完成" if entry.get("completed") else "待办"
                entries.append(f"{state}：{entry['text']}")
        if entries:
            progress.tool_log("计划更新", entries, key=("codex-plan",))


def _pi_tool_detail(name, args):
    if not isinstance(args, dict) or not args:
        return None
    if name in ("bash", "powershell") and isinstance(args.get("command"), str):
        return f"$ {args['command']}"
    if isinstance(args.get("path"), str):
        return args["path"]
    try:
        return json.dumps(args, ensure_ascii=False)[:1500]
    except (TypeError, ValueError):
        return None


def _pi_tool_summary(name, args):
    if not isinstance(args, dict):
        args = {}
    if name in ("bash", "powershell"):
        cmd = args.get("command")
        if isinstance(cmd, str) and cmd.strip():
            one = " ".join(cmd.split())
            title = f"$ {one[:137]}..." if len(one) > 140 else f"$ {one}"
            detail = f"$ {cmd}" if ("\n" in cmd or len(one) > 140) else None
            return title, detail, None
    path = args.get("path") if isinstance(args.get("path"), str) else ""
    if name == "read":
        return (f"读取 {path}" if path else "读取文件"), None, None
    if name == "write":
        return (f"写入 {path}" if path else "写入文件"), None, ("create", path) if path else None
    if name == "edit":
        return (f"编辑 {path}" if path else "编辑文件"), None, ("edit", path) if path else None
    if name == "grep":
        pat = args.get("pattern") if isinstance(args.get("pattern"), str) else ""
        base = f"搜索 {pat}" if pat else "搜索代码"
        return (f"{base} · {path}" if path else base), None, None
    if name == "find":
        pat = args.get("pattern") if isinstance(args.get("pattern"), str) else ""
        base = f"查找 {pat}" if pat else "查找文件"
        return (f"{base} · {path}" if path else base), None, None
    if name == "ls":
        return f"列出目录 {path or '.'}", None, None
    return f"调用 {name}", _pi_tool_detail(name, args), None


def _pi_result_body(result):
    body = tool_text(result)
    if isinstance(result, dict):
        details = result.get("details")
        if isinstance(details, dict) and isinstance(details.get("diff"), str) and details["diff"].strip():
            diff = details["diff"].strip()
            if diff not in body:
                body = f"{body}\n\n{diff}".strip() if body else diff
    return body


def observe_pi(line, progress):
    row = object_line(line)
    kind = row.get("type")
    if kind in ("session", "turn_start", "message_start"):
        progress.once("connected")
        if kind in ("turn_start", "message_start"):
            progress.pi_msg_seq += 1
        return
    if kind == "message_update":
        ev = row.get("assistantMessageEvent") or {}
        if not isinstance(ev, dict):
            return
        ev_type = ev.get("type")
        if ev_type == "text_delta":
            delta = ev.get("delta")
            if isinstance(delta, str) and delta:
                if delta.strip():
                    progress.once("first_output")
                progress.reply(delta, stream=f"pi-{progress.pi_msg_seq}-{ev.get('contentIndex', 0)}")
        elif ev_type == "toolcall_start":
            tid = ev.get("id")
            tname = ev.get("toolName") or "工具"
            if tid:
                progress.pi_tools[tid] = tname
            progress.tool("tool_started", tid or tname)
        return
    if kind == "tool_execution_start":
        tid = row.get("toolCallId")
        tname = row.get("toolName") or progress.pi_tools.get(tid) or "工具"
        if tid:
            progress.pi_tools[tid] = tname
        title, detail, file_info = _pi_tool_summary(tname, row.get("args"))
        if tid:
            progress.pi_tool_titles[tid] = title
            if file_info and file_info[1]:
                fkind, fpath = file_info
                if progress.cwd and not os.path.isabs(fpath):
                    fpath = str((Path(progress.cwd) / fpath).resolve())
                progress.pi_tool_files[tid] = (fkind, fpath)
        progress.tool("tool_started", tid or tname)
        progress.tool_log(title, detail, key=("pi-tool", tid) if tid else None, live=True)
        return
    if kind == "tool_execution_update":
        tid = row.get("toolCallId")
        tname = row.get("toolName") or progress.pi_tools.get(tid) or "工具"
        title = progress.pi_tool_titles.get(tid) or f"调用 {tname}"
        detail = tool_text(row.get("partialResult"))
        if detail:
            progress.tool_log(title, detail, key=("pi-tool", tid) if tid else None, live=True)
        return
    if kind == "tool_execution_end":
        tid = row.get("toolCallId")
        tname = row.get("toolName") or progress.pi_tools.get(tid) or "工具"
        is_err = bool(row.get("isError"))
        base_title = progress.pi_tool_titles.get(tid) or f"调用 {tname}"
        final_title = f"{base_title} · 失败" if is_err else base_title
        progress.tool("tool_finished", tid or tname)
        progress.tool_log(final_title, _pi_result_body(row.get("result")) or None,
                          key=("pi-tool", tid) if tid else None)
        if not is_err and tid and tid in progress.pi_tool_files:
            fkind, fpath = progress.pi_tool_files[tid]
            progress.tool_log("文件变更", f"{fkind}: {fpath}", key=("pi-file", tid))
