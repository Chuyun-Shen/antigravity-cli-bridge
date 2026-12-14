"""Shared SQLite (WAL) live store for Agent CLI runs and the Antigravity MCP App workbench."""

import json
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path

LEGACY_PI_NAME = re.compile(r"^(?:Gemini \(Pi\)|Pi)(?:\s+(\d+))?$")


def format_pi_session_name(raw_name, model):
    clean_model = str(model or "").strip()
    if not clean_model:
        return raw_name or "Pi"
    text = str(raw_name or "").strip()
    if text.startswith("Pi - "):
        return text
    match = LEGACY_PI_NAME.fullmatch(text)
    if match:
        suffix = f" {match.group(1)}" if match.group(1) else ""
        return f"Pi - {clean_model}{suffix}"
    return text or f"Pi - {clean_model}"

AGENT_LABELS = {
    "codex": ("Codex", "Codex CLI"),
    "claude": ("Claude", "Claude Code"),
    "dsh": ("DeepSeek", "DSH"),
    "pi": ("Pi", "Pi CLI"),
}
MAX_ENTRY_CHARS = 65_536
MAX_PROMPT_CHARS = 24_000


def default_db_path():
    return Path.home() / ".gemini/config/plugins/agent-cli/.agent-cli/workbench.sqlite3"


def now_ms():
    return time.time_ns() // 1_000_000


def _ensure_private_db(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.exists():
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)


class WorkbenchStore:
    def __init__(self, path=None):
        self.path = Path(path or default_db_path()).expanduser()
        _ensure_private_db(self.path)
        self.conn = sqlite3.connect(str(self.path), timeout=5.0, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA synchronous = NORMAL")
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA busy_timeout = 5000")
        self._init_schema()

    def close(self):
        try:
            self.conn.close()
        except sqlite3.Error:
            pass

    def _init_schema(self):
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            INSERT OR IGNORE INTO meta(key, value) VALUES ('version', '1');
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                scope TEXT NOT NULL,
                agent TEXT NOT NULL,
                name TEXT NOT NULL,
                cli TEXT NOT NULL,
                model TEXT NOT NULL,
                effort TEXT NOT NULL,
                cwd TEXT NOT NULL,
                native_id TEXT,
                status TEXT NOT NULL,
                busy INTEGER NOT NULL DEFAULT 0,
                archived INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                elapsed REAL,
                usage_json TEXT,
                error_text TEXT,
                progress_file TEXT,
                terminal_session TEXT,
                owner_pid INTEGER,
                ssh_host TEXT,
                remote_bin TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_sessions_scope_updated
                ON sessions(scope, updated_at DESC);
            CREATE TABLE IF NOT EXISTS entries (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                seq INTEGER NOT NULL,
                kind TEXT NOT NULL,
                stream_key TEXT,
                title TEXT,
                text TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_entries_session_seq
                ON entries(session_id, seq ASC);
            CREATE TABLE IF NOT EXISTS scope_prefs (
                scope TEXT PRIMARY KEY,
                sidebar_width INTEGER,
                sidebar_collapsed INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL
            );
            """
        )
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(sessions)").fetchall()}
        if "owner_pid" not in cols:
            self.conn.execute("ALTER TABLE sessions ADD COLUMN owner_pid INTEGER")
        if "ssh_host" not in cols:
            self.conn.execute("ALTER TABLE sessions ADD COLUMN ssh_host TEXT")
        if "remote_bin" not in cols:
            self.conn.execute("ALTER TABLE sessions ADD COLUMN remote_bin TEXT")

    def _bump(self):
        self.conn.execute(
            "UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key = 'version'"
        )

    def version(self):
        row = self.conn.execute("SELECT value FROM meta WHERE key = 'version'").fetchone()
        return int(row["value"]) if row else 1

    def _next_seq(self, session_id):
        row = self.conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS m FROM entries WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        return int(row["m"]) + 1

    def open_session(
        self,
        scope,
        agent,
        cwd,
        model,
        effort,
        prompt,
        *,
        native_id=None,
        existing_session_id=None,
        progress_file=None,
        terminal_session=None,
        owner_pid=None,
        ssh_host=None,
        remote_bin=None,
    ):
        scope = str(scope or "default")
        ts = now_ms()
        base_label, cli_label = AGENT_LABELS.get(agent, (agent, agent))
        if agent == "pi" and str(model or "").strip():
            base_label = f"Pi - {str(model).strip()}"
        prompt_text = (prompt or "")[:MAX_PROMPT_CHARS]

        self.conn.execute("BEGIN IMMEDIATE")
        try:
            row = None
            if existing_session_id:
                row = self.conn.execute(
                    "SELECT * FROM sessions WHERE id = ?", (existing_session_id,)
                ).fetchone()
            if row is None and native_id:
                row = self.conn.execute(
                    "SELECT * FROM sessions WHERE scope = ? AND agent = ? AND native_id = ? ORDER BY updated_at DESC LIMIT 1",
                    (scope, agent, native_id),
                ).fetchone()

            existing_count = self.conn.execute(
                "SELECT COUNT(*) AS c FROM sessions WHERE scope = ?", (scope,)
            ).fetchone()["c"]
            auto_open = existing_count == 0

            if row is not None:
                sid = row["id"]
                updated_name = format_pi_session_name(row["name"], model) if agent == "pi" else row["name"]
                self.conn.execute(
                    """
                    UPDATE sessions
                    SET name = ?, model = ?, effort = ?, cwd = ?, status = 'running', busy = 1,
                        archived = 0, updated_at = ?, error_text = NULL,
                        progress_file = COALESCE(?, progress_file),
                        terminal_session = COALESCE(?, terminal_session),
                        owner_pid = ?,
                        ssh_host = COALESCE(?, ssh_host),
                        remote_bin = COALESCE(?, remote_bin)
                    WHERE id = ?
                    """,
                    (updated_name, model, effort, str(cwd), ts, progress_file, terminal_session, owner_pid,
                     ssh_host, remote_bin, sid),
                )
            else:
                names = {
                    r["name"]
                    for r in self.conn.execute(
                        "SELECT name FROM sessions WHERE scope = ?", (scope,)
                    ).fetchall()
                }
                name = base_label
                idx = 1
                while name in names:
                    idx += 1
                    name = f"{base_label} {idx}"
                sid = uuid.uuid4().hex
                self.conn.execute(
                    """
                    INSERT INTO sessions (
                        id, scope, agent, name, cli, model, effort, cwd, native_id,
                        status, busy, archived, created_at, updated_at,
                        progress_file, terminal_session, owner_pid, ssh_host, remote_bin
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'running', 1, 0, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sid, scope, agent, name, cli_label, model, effort, str(cwd),
                        native_id, ts, ts, progress_file, terminal_session, owner_pid,
                        ssh_host, remote_bin,
                    ),
                )

            seq = self._next_seq(sid)
            self.conn.execute(
                """
                INSERT INTO entries(id, session_id, seq, kind, stream_key, title, text, created_at, updated_at)
                VALUES (?, ?, ?, 'user', NULL, NULL, ?, ?, ?)
                """,
                (uuid.uuid4().hex, sid, seq, prompt_text, ts, ts),
            )
            self._bump()
            self.conn.execute("COMMIT")
            return sid, auto_open
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def set_terminal(self, session_id, terminal_session):
        ts = now_ms()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.conn.execute(
                "UPDATE sessions SET terminal_session = ?, updated_at = ? WHERE id = ?",
                (terminal_session, ts, session_id),
            )
            self._bump()
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def append_reply(self, session_id, chunk, *, stream_key="default"):
        if not chunk:
            return
        ts = now_ms()
        key = f"reply:{stream_key}"
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            # Find the latest entry after the last user prompt with this stream_key.
            last_user = self.conn.execute(
                "SELECT COALESCE(MAX(seq), 0) AS s FROM entries WHERE session_id = ? AND kind = 'user'",
                (session_id,),
            ).fetchone()["s"]
            row = self.conn.execute(
                "SELECT id, text FROM entries WHERE session_id = ? AND kind = 'reply' AND stream_key = ? AND seq > ? ORDER BY seq DESC LIMIT 1",
                (session_id, key, last_user),
            ).fetchone()
            if row is not None:
                merged = (row["text"] + chunk)
                if len(merged) > MAX_ENTRY_CHARS:
                    merged = merged[:MAX_ENTRY_CHARS] + "\n\n…(output truncated in workbench preview)"
                self.conn.execute(
                    "UPDATE entries SET text = ?, updated_at = ? WHERE id = ?",
                    (merged, ts, row["id"]),
                )
            else:
                seq = self._next_seq(session_id)
                text = chunk[:MAX_ENTRY_CHARS]
                self.conn.execute(
                    """
                    INSERT INTO entries(id, session_id, seq, kind, stream_key, title, text, created_at, updated_at)
                    VALUES (?, ?, ?, 'reply', ?, NULL, ?, ?, ?)
                    """,
                    (uuid.uuid4().hex, session_id, seq, key, text, ts, ts),
                )
            self.conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (ts, session_id))
            self._bump()
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def set_final_reply(self, session_id, output):
        if not isinstance(output, str) or not output.strip():
            return
        ts = now_ms()
        text = output if len(output) <= MAX_ENTRY_CHARS else (output[:MAX_ENTRY_CHARS] + "\n\n…(output truncated in workbench preview)")
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            last_user = self.conn.execute(
                "SELECT COALESCE(MAX(seq), 0) AS s FROM entries WHERE session_id = ? AND kind = 'user'",
                (session_id,),
            ).fetchone()["s"]
            row = self.conn.execute(
                "SELECT id FROM entries WHERE session_id = ? AND kind = 'reply' AND seq > ? ORDER BY seq DESC LIMIT 1",
                (session_id, last_user),
            ).fetchone()
            if row is not None:
                self.conn.execute(
                    "UPDATE entries SET text = ?, updated_at = ? WHERE id = ?",
                    (text, ts, row["id"]),
                )
            else:
                seq = self._next_seq(session_id)
                self.conn.execute(
                    """
                    INSERT INTO entries(id, session_id, seq, kind, stream_key, title, text, created_at, updated_at)
                    VALUES (?, ?, ?, 'reply', 'reply:final', NULL, ?, ?, ?)
                    """,
                    (uuid.uuid4().hex, session_id, seq, text, ts, ts),
                )
            self.conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (ts, session_id))
            self._bump()
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def upsert_tool(self, session_id, stream_key, title, detail=""):
        ts = now_ms()
        key = f"tool:{stream_key}" if stream_key is not None else None
        body = detail or ""
        if len(body) > MAX_ENTRY_CHARS:
            body = body[:MAX_ENTRY_CHARS] + "\n…(truncated)"
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            row = None
            if key is not None:
                last_user = self.conn.execute(
                    "SELECT COALESCE(MAX(seq), 0) AS s FROM entries WHERE session_id = ? AND kind = 'user'",
                    (session_id,),
                ).fetchone()["s"]
                row = self.conn.execute(
                    "SELECT id FROM entries WHERE session_id = ? AND kind = 'tool' AND stream_key = ? AND seq > ? ORDER BY seq DESC LIMIT 1",
                    (session_id, key, last_user),
                ).fetchone()
            if row is not None:
                self.conn.execute(
                    "UPDATE entries SET title = ?, text = ?, updated_at = ? WHERE id = ?",
                    (title, body, ts, row["id"]),
                )
            else:
                seq = self._next_seq(session_id)
                self.conn.execute(
                    """
                    INSERT INTO entries(id, session_id, seq, kind, stream_key, title, text, created_at, updated_at)
                    VALUES (?, ?, ?, 'tool', ?, ?, ?, ?, ?)
                    """,
                    (uuid.uuid4().hex, session_id, seq, key, title, body, ts, ts),
                )
            self.conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (ts, session_id))
            self._bump()
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def finish_session(self, session_id, status, *, native_id=None, elapsed=None, usage=None, error_text=None):
        ts = now_ms()
        usage_json = json.dumps(usage, ensure_ascii=False) if isinstance(usage, dict) else None
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            self.conn.execute(
                """
                UPDATE sessions
                SET status = ?, busy = 0, owner_pid = NULL, updated_at = ?,
                    native_id = COALESCE(?, native_id),
                    elapsed = COALESCE(?, elapsed),
                    usage_json = COALESCE(?, usage_json),
                    error_text = ?
                WHERE id = ?
                """,
                (status, ts, native_id, elapsed, usage_json, error_text, session_id),
            )
            if error_text:
                seq = self._next_seq(session_id)
                self.conn.execute(
                    """
                    INSERT INTO entries(id, session_id, seq, kind, stream_key, title, text, created_at, updated_at)
                    VALUES (?, ?, ?, 'error', NULL, '运行异常', ?, ?, ?)
                    """,
                    (uuid.uuid4().hex, session_id, seq, str(error_text)[:MAX_ENTRY_CHARS], ts, ts),
                )
            self._bump()
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def get_session(self, session_id):
        row = self.conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return self._session_dict(row) if row else None

    @staticmethod
    def _session_dict(row):
        usage = None
        if row["usage_json"]:
            try:
                usage = json.loads(row["usage_json"])
            except ValueError:
                usage = None
        name = format_pi_session_name(row["name"], row["model"]) if row["agent"] == "pi" else row["name"]
        return {
            "id": row["id"],
            "scope": row["scope"],
            "agent": row["agent"],
            "name": name,
            "cli": row["cli"],
            "model": row["model"],
            "effort": row["effort"],
            "cwd": row["cwd"],
            "native_id": row["native_id"],
            "status": row["status"],
            "busy": bool(row["busy"]),
            "archived": bool(row["archived"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "elapsed": row["elapsed"],
            "usage": usage,
            "error_text": row["error_text"],
            "progress_file": row["progress_file"],
            "terminal_session": row["terminal_session"],
            "ssh_host": row["ssh_host"] if "ssh_host" in row.keys() else None,
            "remote_bin": row["remote_bin"] if "remote_bin" in row.keys() else None,
        }

    def get_prefs(self, scope):
        if not scope:
            return None
        row = self.conn.execute(
            "SELECT sidebar_width, sidebar_collapsed FROM scope_prefs WHERE scope = ?",
            (str(scope),),
        ).fetchone()
        if not row:
            return None
        return {
            "sidebar_width": row["sidebar_width"],
            "sidebar_collapsed": bool(row["sidebar_collapsed"]),
        }

    def save_prefs(self, scope, *, sidebar_width=None, sidebar_collapsed=None):
        key = str(scope or "default")
        ts = now_ms()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            existing = self.conn.execute(
                "SELECT sidebar_width, sidebar_collapsed FROM scope_prefs WHERE scope = ?",
                (key,),
            ).fetchone()
            width = sidebar_width if sidebar_width is not None else (existing["sidebar_width"] if existing else None)
            collapsed = (
                1 if sidebar_collapsed else 0
            ) if sidebar_collapsed is not None else (existing["sidebar_collapsed"] if existing else 0)
            self.conn.execute(
                """
                INSERT INTO scope_prefs(scope, sidebar_width, sidebar_collapsed, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(scope) DO UPDATE SET
                    sidebar_width = excluded.sidebar_width,
                    sidebar_collapsed = excluded.sidebar_collapsed,
                    updated_at = excluded.updated_at
                """,
                (key, width, collapsed, ts),
            )
            self.conn.execute("COMMIT")
            return {"scope": key, "sidebar_width": width, "sidebar_collapsed": bool(collapsed)}
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def list_scopes(self):
        rows = self.conn.execute(
            """
            SELECT scope,
                   COUNT(*) AS session_count,
                   SUM(busy) AS busy_count,
                   MAX(updated_at) AS last_updated
            FROM sessions
            GROUP BY scope
            ORDER BY last_updated DESC
            LIMIT 40
            """
        ).fetchall()
        return [
            {
                "scope": r["scope"],
                "session_count": int(r["session_count"]),
                "busy_count": int(r["busy_count"] or 0),
                "last_updated": r["last_updated"],
            }
            for r in rows
        ]

    @staticmethod
    def _pid_alive(pid):
        try:
            pid_int = int(pid)
        except (TypeError, ValueError):
            return False
        if pid_int <= 0:
            return False
        try:
            os.kill(pid_int, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False

    @staticmethod
    def _progress_terminal_event(progress_file):
        if not progress_file:
            return None
        try:
            path = Path(progress_file)
            if not path.is_file():
                return None
            with path.open("rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                fh.seek(max(0, size - 4096))
                tail = fh.read().decode("utf-8", errors="replace").splitlines()
            for line in reversed(tail):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                ev = obj.get("event")
                if ev in ("completed", "failed", "cancelled"):
                    return ev
                break
        except OSError:
            return None
        return None

    def reap_stale_sessions(self):
        rows = self.conn.execute(
            "SELECT id, owner_pid, progress_file, created_at, updated_at FROM sessions WHERE status = 'running' OR busy = 1"
        ).fetchall()
        if not rows:
            return 0
        ts = now_ms()
        reaped = []
        for r in rows:
            sid = r["id"]
            owner_pid = r["owner_pid"]
            term_ev = self._progress_terminal_event(r["progress_file"])
            if term_ev:
                reaped.append((sid, term_ev, None if term_ev == "completed" else "进程已结束（自动同步终态）"))
                continue
            if owner_pid is not None:
                if not self._pid_alive(owner_pid):
                    reaped.append((sid, "failed", f"进程 (PID {owner_pid}) 已中止或被外部超时强杀"))
                continue
            # Legacy pre-upgrade row without owner_pid: reap only if clearly orphaned
            idle_ms = ts - int(r["updated_at"] or r["created_at"] or ts)
            if idle_ms > 4 * 3600 * 1000:
                reaped.append((sid, "failed", "旧版会话长时间无响应且已失去进程追踪（自动回收）"))
                continue
            if idle_ms > 15 * 60 * 1000:
                act = self.conn.execute(
                    "SELECT COUNT(*) AS c FROM entries WHERE session_id = ? AND kind IN ('reply', 'tool')",
                    (sid,),
                ).fetchone()["c"]
                if int(act or 0) == 0:
                    reaped.append((sid, "failed", "旧版会话无输出且可能已被外部超时中止（自动回收）"))
        if not reaped:
            return 0
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            for sid, status, err in reaped:
                self.conn.execute(
                    """
                    UPDATE sessions
                    SET status = ?, busy = 0, owner_pid = NULL, updated_at = ?,
                        error_text = COALESCE(error_text, ?)
                    WHERE id = ? AND (status = 'running' OR busy = 1)
                    """,
                    (status, ts, err, sid),
                )
            self._bump()
            self.conn.execute("COMMIT")
            return len(reaped)
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    def snapshot(self, *, scope=None, session_id=None, include_all_scopes=False, since_version=None):
        self.reap_stale_sessions()
        ver = self.version()
        if since_version is not None and int(since_version) == ver:
            return {"unchanged": True, "version": ver}

        scopes = self.list_scopes()
        resolved_scope = scope
        if not include_all_scopes and not resolved_scope:
            if session_id:
                found = self.get_session(session_id)
                if found:
                    resolved_scope = found["scope"]
            if not resolved_scope and scopes:
                resolved_scope = scopes[0]["scope"]

        if include_all_scopes:
            rows = self.conn.execute(
                "SELECT * FROM sessions ORDER BY busy DESC, updated_at DESC LIMIT 80"
            ).fetchall()
        elif resolved_scope:
            rows = self.conn.execute(
                "SELECT * FROM sessions WHERE scope = ? ORDER BY busy DESC, updated_at DESC LIMIT 80",
                (resolved_scope,),
            ).fetchall()
        else:
            rows = []

        sessions = [self._session_dict(r) for r in rows]
        if sessions:
            ids = [s["id"] for s in sessions]
            placeholders = ",".join("?" for _ in ids)
            preview_rows = self.conn.execute(
                f"""
                SELECT session_id,
                       MIN(CASE WHEN kind = 'user' THEN seq END) AS first_user_seq,
                       SUM(CASE WHEN kind = 'user' THEN 1 ELSE 0 END) AS turn_count,
                       SUM(CASE WHEN kind = 'tool' THEN 1 ELSE 0 END) AS tool_count
                FROM entries
                WHERE session_id IN ({placeholders})
                GROUP BY session_id
                """,
                ids,
            ).fetchall()
            stats = {r["session_id"]: r for r in preview_rows}
            first_texts = {}
            for r in preview_rows:
                if r["first_user_seq"] is not None:
                    trow = self.conn.execute(
                        "SELECT text FROM entries WHERE session_id = ? AND seq = ?",
                        (r["session_id"], r["first_user_seq"]),
                    ).fetchone()
                    if trow and trow["text"]:
                        first_texts[r["session_id"]] = " ".join(trow["text"].split())[:120]
            for s in sessions:
                st = stats.get(s["id"])
                s["preview"] = first_texts.get(s["id"], "")
                s["turn_count"] = int(st["turn_count"]) if st and st["turn_count"] else 0
                s["tool_count"] = int(st["tool_count"]) if st and st["tool_count"] else 0
        active = None
        if session_id:
            active = next((s for s in sessions if s["id"] == session_id), None)
            if active is None:
                found = self.get_session(session_id)
                if found and (include_all_scopes or not resolved_scope or found["scope"] == resolved_scope):
                    found.setdefault("preview", "")
                    found.setdefault("turn_count", 0)
                    found.setdefault("tool_count", 0)
                    sessions.insert(0, found)
                    active = found
        if active is None and sessions:
            active = next((s for s in sessions if not s["archived"]), sessions[0])

        entries = []
        if active is not None:
            entry_rows = self.conn.execute(
                "SELECT id, seq, kind, title, text, created_at, updated_at FROM entries WHERE session_id = ? ORDER BY seq ASC",
                (active["id"],),
            ).fetchall()
            entries = [
                {
                    "id": r["id"],
                    "seq": r["seq"],
                    "kind": r["kind"],
                    "title": r["title"],
                    "text": r["text"],
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
                for r in entry_rows
            ]

        return {
            "unchanged": False,
            "version": ver,
            "scope": resolved_scope or "",
            "scopes": scopes,
            "prefs": self.get_prefs(resolved_scope or "default"),
            "sessions": sessions,
            "active_session": active,
            "entries": entries,
        }

    def manage_session(self, session_id, action):
        if action == "delete":
            self.reap_stale_sessions()
        ts = now_ms()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            row = self.conn.execute("SELECT busy FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if row is None:
                self.conn.execute("ROLLBACK")
                return False, "找不到该会话。"
            if action == "delete":
                if row["busy"]:
                    self.conn.execute("ROLLBACK")
                    return False, "该会话正在运行，请等待结束后再删除。"
                self.conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            elif action == "archive":
                self.conn.execute(
                    "UPDATE sessions SET archived = 1, updated_at = ? WHERE id = ?", (ts, session_id)
                )
            elif action == "unarchive":
                self.conn.execute(
                    "UPDATE sessions SET archived = 0, updated_at = ? WHERE id = ?", (ts, session_id)
                )
            else:
                self.conn.execute("ROLLBACK")
                return False, f"不支持的操作：{action}"
            self._bump()
            self.conn.execute("COMMIT")
            return True, "ok"
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
