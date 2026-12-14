"""Unit tests for remote SSH Codex execution, --fork, and workbench integration."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = PLUGIN_ROOT / "skills" / "agent-cli" / "scripts"
WORKBENCH_DIR = PLUGIN_ROOT / "workbench"
for p in (SCRIPTS_DIR, WORKBENCH_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import agent_cli
import agent_mcp
from agent_config import AgentError
from agent_store import WorkbenchStore


class RemoteCodexTests(unittest.TestCase):
    def test_validate_helpers(self):
        self.assertEqual(agent_cli.validate_ssh_host("train02-light-network"), "train02-light-network")
        self.assertEqual(agent_cli.validate_ssh_host("user@10.0.0.2"), "user@10.0.0.2")
        for bad in ("", "-oProxyCommand=foo", "host with space", "host\nname"):
            with self.assertRaises(AgentError):
                agent_cli.validate_ssh_host(bad)

        self.assertEqual(agent_cli.validate_remote_bin("./codex-project"), "./codex-project")
        for bad in ("", "-bad", "codex --flag", "codex\n"):
            with self.assertRaises(AgentError):
                agent_cli.validate_remote_bin(bad)

        self.assertEqual(agent_cli.validate_remote_cwd("/data/chuyun/light_network"), "/data/chuyun/light_network")
        for bad in ("", "   ", "/tmp\nrm"):
            with self.assertRaises(AgentError):
                agent_cli.validate_remote_cwd(bad)

    def test_build_codex_command_remote_exec_resume_fork(self):
        tid = "01a273a1-244b-7872-a818-16f076498869"

        # Fresh remote exec
        cmd = agent_cli.build_codex_command(
            "./codex-project", "/data/my project", "gpt-6.3-astra", "xhigh", None,
            sandbox="workspace-write", ssh_host="train02-light-network",
        )
        self.assertEqual(cmd[:5], ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15"])
        self.assertEqual(cmd[5], "train02-light-network")
        self.assertIn("cd '/data/my project' && ./codex-project exec --json", cmd[6])
        self.assertNotIn("--cd", cmd[6])
        self.assertNotIn(" -o ", cmd[6])

        # Remote fork
        fork_cmd = agent_cli.build_codex_command(
            "./codex-project", "/data/proj", "gpt-6.3-astra", "xhigh", tid,
            ssh_host="train02-light-network", fork=True,
        )
        self.assertIn(f"./codex-project exec fork --json --skip-git-repo-check --model gpt-6.3-astra", fork_cmd[6])
        self.assertTrue(fork_cmd[6].endswith(f"{tid} -"))

        # Local fork
        local_fork = agent_cli.build_codex_command(
            "codex", Path("/tmp"), "gpt-6.3-astra", "high", tid,
            last_message_path=Path("/tmp/out.txt"), fork=True,
        )
        self.assertEqual(local_fork[:3], ["codex", "exec", "fork"])
        self.assertIn("-o", local_fork)

    def test_run_codex_remote_fork_parses_json_without_last_message_file(self):
        orig_id = "01a273a1-244b-7872-a818-16f076498869"
        forked_id = "01a274b5-9b2f-7be2-a4aa-a8fd6cc7de75"
        fake_stdout = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": forked_id}),
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Done remote fork"}}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 20}}),
        ])

        captured = {}

        def fake_run_process(command, cwd, env, input_text, timeout, progress=None, observe=None):
            captured["command"] = command
            captured["cwd"] = cwd
            return 0, fake_stdout, ""

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(agent_cli, "run_process", side_effect=fake_run_process):
            cfg = {"bin": "", "mode": "account", "key": "", "native": {"keys": ()}}
            actual_id, output, usage, additional = agent_cli.run_codex(
                cfg, "/data/chuyun/light_network", {}, Path(tmp),
                "gpt-6.3-astra", "xhigh", orig_id, "hello", None, None,
                ssh_host="train02-light-network", remote_bin="./codex-project", fork=True,
            )

        self.assertEqual(actual_id, forked_id)
        self.assertEqual(output, "Done remote fork")
        self.assertEqual(usage, {"input_tokens": 100, "output_tokens": 20})
        self.assertEqual(additional, {
            "ssh_host": "train02-light-network",
            "remote_bin": "./codex-project",
            "forked_from": orig_id,
        })
        self.assertEqual(captured["command"][0], "ssh")
        self.assertTrue(Path(captured["cwd"]).is_dir())

    def test_workbench_store_and_remote_followup_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "workbench.sqlite3"
            store = WorkbenchStore(db)
            sid, _ = store.open_session(
                "scope-1", "codex", "/data/chuyun/light_network",
                "gpt-6.3-astra", "xhigh", "initial prompt",
                native_id="01a274b5-9b2f-7be2-a4aa-a8fd6cc7de75",
                ssh_host="train02-light-network",
                remote_bin="./codex-project",
            )
            store.finish_session(sid, "completed", native_id="01a274b5-9b2f-7be2-a4aa-a8fd6cc7de75")
            sess = store.get_session(sid)
            self.assertEqual(sess["ssh_host"], "train02-light-network")
            self.assertEqual(sess["remote_bin"], "./codex-project")

            with mock.patch.object(agent_mcp.subprocess, "Popen") as popen:
                res = agent_mcp.launch_followup_turn(store, {"session_id": sid, "prompt": "follow up"})
            self.assertTrue(res["launched"])
            cmd = popen.call_args.args[0]
            spawn_cwd = popen.call_args.kwargs["cwd"]
            self.assertEqual(spawn_cwd, str(Path.home()))
            self.assertIn("--ssh-host", cmd)
            self.assertIn("train02-light-network", cmd)
            self.assertIn("--remote-bin", cmd)
            self.assertIn("./codex-project", cmd)
            self.assertIn("--cwd", cmd)
            self.assertIn("/data/chuyun/light_network", cmd)
            store.close()


if __name__ == "__main__":
    unittest.main()
