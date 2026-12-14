<div align="center">

<img src="docs/images/logo.png" alt="Antigravity CLI Bridge Logo" width="96" />

# Antigravity CLI Bridge

**Run OpenAI Codex CLI, Claude Code, DeepSeek Harness, and Pi (Google Subscription / OpenAI) inside Google Gemini Antigravity with a live side-pane MCP App workbench**

[![Antigravity Plugin](https://img.shields.io/badge/Google%20Gemini-Antigravity%20Plugin-4F46E5?style=flat-square&logo=google-gemini&logoColor=white)](https://github.com/hzxwonder/antigravity-cli-bridge)
[![MCP App](https://img.shields.io/badge/MCP%20App-aux__pane%20Workbench-0EA5E9?style=flat-square)](https://github.com/hzxwonder/antigravity-cli-bridge)
[![Agents](https://img.shields.io/badge/CLI-Codex%20%C2%B7%20Claude%20%C2%B7%20DeepSeek%20%C2%B7%20Pi-10B981?style=flat-square)](#core-features)
[![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?style=flat-square&logo=python&logoColor=white)](#1-prerequisites)
[![License](https://img.shields.io/badge/License-MIT-64748B?style=flat-square)](LICENSE)

[中文](README.md) | **English** · [1-Prompt Install](#one-sentence-prompt-install) · [Highlights](#why-antigravity-cli-bridge) · [Screenshots](#workbench-screenshots) · [Installation](#installation) · [Usage](#usage-examples)

<br />

<img src="docs/images/banner.png" alt="Antigravity CLI Bridge Banner" width="100%" />

</div>

---

## One-Sentence Prompt Install

Paste this prompt into **Google Gemini Antigravity** to clone the plugin, create `.env`, refresh the MCP server, and inspect your local CLIs:

```text
Clone https://github.com/hzxwonder/antigravity-cli-bridge into ~/.gemini/config/plugins/agent-cli, copy .env.example to .env with mode 600, refresh the agent-cli_workbench MCP server, run status to inspect codex, claude, dsh, and pi, ask whether I want to install pi and prioritize pi for Gemini subagents and GPT models, and save those defaults.
```

---

## Why Antigravity CLI Bridge

| Highlight | What It Delivers |
| --- | --- |
| **Native Antigravity Fit** | Follows Antigravity plugin, always-on rule (`rules/AGENTS.md`), and MCP App standards. Each conversation keeps its own workbench view and opens changed files natively. |
| **Built-In Live Workbench UI** | Opens `aux_pane` automatically when an agent starts. Displays `Pi - <model>` cards, streaming Markdown replies, bash and file tool logs, reasoning tokens, cache hit rates, and a collapsible three-tier sidebar. |
| **Ready to Install and Switch** | Installs from one Antigravity prompt and prompts you once per session via `ask_question` before calling GPT or Gemini subagents. Switch defaults anytime in chat with natural language. |
| **Focused Chat Context & Quota Isolation** | Keeps full tool streams in the side pane and returns final replies and session IDs to chat. Tracks Google and OpenAI cooldowns separately in `pi-quota.json` and falls back to native Gemini or Codex CLI. |

---

## Workbench Screenshots

| Light Mode · Full Cards and Code Copy Bar | Dark Mode · Live Streaming and Timer |
| :---: | :---: |
| ![Light Workbench Full View](docs/images/workbench-full-light.png) | ![Dark Workbench Live View](docs/images/workbench-dark-live.png) |

| Rail Mode · Adaptive Narrow Icon Bar | Modal · Start a New Session in the Side Pane |
| :---: | :---: |
| ![Rail Icon Bar View](docs/images/workbench-rail.png) | ![New Session Modal View](docs/images/workbench-new-session.png) |

---

## Core Features

1. **Four-CLI Routing with Per-Session Confirmation**
   - `gpt`, `codex`, `o1`, `o3`, and `o4` run `gpt-route` and ask once per session (`ask_question`) to choose **Pi (`openai`)** or **Codex CLI**.
   - `gemini` subagents run `gemini-route` and ask once per session to choose **Pi (Google subscription)** or native Antigravity `invoke_subagent`.
   - `claude` routes to **Claude Code** (`run claude`) and `deepseek` routes to **DeepSeek Harness** (`run dsh`).
   - Named CLIs (`codex` or `pi`), main-session Gemini replies, `browser`, `image-generator`, and Antigravity-only MCP subagents keep their exact target runner.
2. **Natural-Language Default Switching & Isolated Cooldowns**
   - Tell Antigravity in plain words to change defaults anytime (for example, "use Codex by default for GPT"). Antigravity runs `gpt-route --set-prefer-pi` or `gemini-route --set-prefer-pi` immediately.
   - `.agent-cli/pi-quota.json` tracks Google and OpenAI cooldowns separately. When one provider hits quota limits or auth errors, `run pi` switches immediately to native Antigravity Gemini or Codex CLI.
3. **Automatic Side-Pane MCP App Workbench**
   - Writes live events to a private SQLite WAL database and opens `aux_pane`.
   - Displays `Pi - <model>` labels, streaming Markdown replies, bash commands, file read/write/edit cards, clickable `文件变更` links, token counts, and reasoning token totals.
4. **Strict Per-Conversation Isolation and 3-Tier Sidebar**
   - Each Antigravity conversation (`ANTIGRAVITY_CONVERSATION_ID`) keeps its own run list and sidebar width state. Use the top scope selector to view an older conversation.
   - Click collapse or drag left past the threshold to hide the sidebar, and double-click the divider to toggle views: `58px–108px` (`rail`), `109px–205px` (`compact`), and `>= 206px` (`full`).
5. **Interactive Workflows**
   - **Incremental DOM updates**: Streaming updates refresh changed nodes and keep selections and open tool cards intact.
   - **Session resume and shell review**: `--session-id` enforces the working directory lock across all four CLIs. `--claude-auto-review` gates nontrivial Claude shell commands, and the wrapper redacts keys and Pi OAuth tokens across outputs and logs.

---

## Installation

### 1. Prerequisites

- macOS or Linux
- Google Gemini Antigravity with plugin and MCP App support
- Python 3.9 or later
- Optional: `tmux` for `--terminal` log viewing

### 2. Install the Plugin

#### Option A: One-Sentence Prompt in Antigravity (Recommended)

Copy the prompt from **One-Sentence Prompt Install** at the top of this page and send it to Antigravity.

#### Option B: Manual Terminal Install

1. Clone this repository into your Antigravity global plugins folder.

```bash
git clone https://github.com/hzxwonder/antigravity-cli-bridge.git ~/.gemini/config/plugins/agent-cli
```

2. Copy `.env.example` to `.env` and restrict file permissions.

```bash
cp ~/.gemini/config/plugins/agent-cli/.env.example ~/.gemini/config/plugins/agent-cli/.env
chmod 600 ~/.gemini/config/plugins/agent-cli/.env
```

3. Check your local CLIs and defaults.

```bash
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py status
```

4. Restart or refresh `agent-cli_workbench` in Antigravity **MCP Servers** settings, or start a new Antigravity conversation to load the always-on routing rule.

---

### 3. Install and Configure Each CLI Harness

Install only the CLIs you plan to call.

#### A. OpenAI Codex CLI (`codex`)

1. Install Codex CLI globally (requires Node.js 18 or later).

```bash
npm install -g @openai/codex@latest
```

2. Choose one authentication method.
   - **ChatGPT account**: Run `codex login` in your terminal and keep `CODEX_AUTH=auto` in `.env`.
   - **API key**: Set `CODEX_AUTH=api` and `CODEX_API_KEY` in `.env`. Add `CODEX_BASE_URL` if you use a custom endpoint.
3. **Default fallback**: When `CODEX_DEFAULT_MODEL` and `CODEX_DEFAULT_EFFORT` are empty in `.env`, the wrapper reads `model` and `model_reasoning_effort` from `~/.codex/config.toml`.

#### B. Claude Code (`claude`)

1. Install Claude Code CLI.

```bash
curl -fsSL https://claude.ai/install.sh | bash
```

You can also install via npm.

```bash
npm install -g @anthropic-ai/claude-code
```

2. Choose one authentication method.
   - **Account login**: Run `claude auth login` in your terminal and keep `CLAUDE_CODE_AUTH=auto` in `.env`.
   - **API key or gateway**: Set `CLAUDE_CODE_AUTH=api`, `CLAUDE_CODE_API_KEY`, and optional `CLAUDE_CODE_BASE_URL` in `.env`. Add `CLAUDE_CODE_KEY_HEADER=bearer` when your gateway uses Bearer authentication (default: `x-api-key`).

#### C. DeepSeek Harness (`dsh`)

1. Install the `dsh` binary with ACP support (`dsh --profile acp`).
2. Choose one authentication method.
   - **Native credentials**: Configure your DeepSeek credentials in `dsh` and keep `DSH_AUTH=auto` in `.env`.
   - **API key**: Set `DSH_AUTH=api`, `DSH_API_KEY`, and optional `DSH_BASE_URL` in `.env`. Use `provider/model` in `DSH_DEFAULT_MODEL` if two providers share the same model name.

#### D. Pi CLI (`pi` · Google Subscription & OpenAI API)

1. Install Pi CLI globally (requires Node.js 22.19 or later).

```bash
npm install -g @earendil-works/pi-coding-agent
```

2. Sign in to the providers you plan to use.
   - **Google subscription (Gemini subagents)**:

     ```bash
     pi auth login google-ai-ultra
     ```

   - **OpenAI API key (GPT models)**:

     ```bash
     pi auth login openai --api-key
     ```

3. Persist default routing preferences (or switch anytime via natural language in chat).

```bash
# Prefer Pi for Gemini subagents (true or false)
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py gemini-route --set-prefer-pi true

# Prefer Pi for GPT models (true or false)
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py gpt-route --set-prefer-pi true
```

---

### 4. Configure `.env` with the Setup Wizard

Run the interactive setup wizard in a local terminal. It hides API key input, asks whether to install Pi and prioritize Pi for Gemini and GPT, and saves `.env` with `0600` permissions.

```bash
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py setup
```

To configure a single agent, pass `--agent`.

```bash
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py setup --agent pi
```

| Auth Mode | Behavior |
| --- | --- |
| `auto` | Finds the CLI and uses native login credentials or OAuth. Switches to `api` when you set `API_KEY` or `BASE_URL`. |
| `account` | Forces Codex and Claude Code to use account login and strips API key environment variables. |
| `api` | Reads the API key and optional base URL from `.env` or matching environment variables. |

---

## Usage Examples

### Natural Requests in Antigravity

Ask Antigravity directly and name the target CLI or model family, or switch defaults in plain language.

- `Use gpt-5.4 (high) to review the git diff in this repository. Report bugs only.`
- `Ask Claude Code (sonnet) to inspect concurrency locks in src/auth/.`
- `Use DeepSeek to explain the root cause in this error log.`
- `Use Codex by default for GPT models.` / `Use Pi by default for Gemini subagents.`
- `Open the Agent workbench.`

### Direct CLI Invocation

```bash
# Check installed CLIs, Pi subscription status, and resolved defaults
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py status

# Inspect Gemini subagent and GPT routing decisions
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py gemini-route --model gemini-2.5-pro --effort high
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py gpt-route --model gpt-5.4 --effort high

# Run Gemini or OpenAI GPT via Pi and sync to the workbench
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py run pi \
  --cwd /path/to/project \
  --model gemini-2.5-pro \
  --effort high \
  --workbench \
  --prompt "Inspect src/auth/ and list potential bugs."

# Run Codex in read-only sandbox and sync to the workbench
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py run codex \
  --cwd /path/to/project \
  --model gpt-5.4 \
  --effort high \
  --codex-sandbox read-only \
  --workbench \
  --prompt "Review recent changes and list potential bugs."

# Resume an existing native session in the same working directory
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py run pi \
  --cwd /path/to/project \
  --session-id <NATIVE_SESSION_ID> \
  --workbench \
  --prompt "Apply the fix for item 2."

# Run Codex over SSH (optional --remote-bin and --fork, streaming live into the local workbench)
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py run codex \
  --ssh-host my-gpu-box \
  --remote-bin ./codex-project \
  --cwd /data/project \
  --session-id <REMOTE_THREAD_ID> \
  --fork \
  --workbench \
  --prompt "Implement step 1 and run unit tests."
```

---

## Repository Structure and Local Storage

```text
~/.gemini/config/plugins/agent-cli/
├── plugin.json                        # Antigravity plugin manifest
├── mcp_config.json                    # Registers the agent-cli_workbench MCP App server
├── .env.example                       # Sample configuration template
├── rules/
│   └── AGENTS.md                      # Always-on rule (per-session confirmation + default switching)
├── assets/
│   ├── logo.svg                       # Plugin vector icon
│   ├── markdown-it-15.0.3.min.js      # Bundled offline Markdown parser (MIT)
│   └── markdown-it-LICENSE.txt        # markdown-it license text
├── docs/images/
│   ├── logo.png                       # Repository icon (512x512 PNG)
│   ├── banner.png                     # README hero banner and social card
│   └── workbench-*.png                # Live workbench UI screenshots
├── workbench/
│   ├── agent_mcp.py                   # MCP App server (aux_pane and global entrypoints)
│   └── workbench.html                 # Adaptive side-pane workbench UI
└── skills/agent-cli/
    ├── SKILL.md                       # Antigravity routing and invocation contract
    ├── references/setup.md            # Detailed configuration and review guide
    └── scripts/
        ├── agent_cli.py               # Unified CLI wrapper (claude, dsh, codex, pi)
        ├── agent_config.py            # CLI discovery, subscription/quota checks, and setup wizard
        ├── agent_progress.py          # Stream parser, tool cards, and tmux viewer
        ├── agent_store.py             # SQLite WAL live session store
        └── claude_review.py           # Interactive shell approval broker for Claude Code
```

- **Local storage**: `.env`, progress logs, `pi-quota.json`, and `workbench.sqlite3` stay on your machine with `0600` or `0700` permissions.
- **Secret redaction**: `agent_cli.py` and `agent_progress.py` replace configured keys and Pi OAuth tokens with `[redacted]` across outputs, errors, progress logs, and workbench entries.
- **Offline rendering**: The workbench uses the bundled `markdown-it` library to render Markdown.

---

## License

This project uses the [MIT License](LICENSE). The bundled `markdown-it` library uses the MIT license in [assets/markdown-it-LICENSE.txt](assets/markdown-it-LICENSE.txt).
