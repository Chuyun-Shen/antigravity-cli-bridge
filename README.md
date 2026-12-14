<div align="center">

<img src="docs/images/logo.png" alt="Antigravity CLI Bridge Logo" width="96" />

# Antigravity CLI Bridge

**在 Google Gemini Antigravity 中直连 OpenAI Codex CLI、Claude Code、DeepSeek Harness 与 Pi（Google 订阅 / OpenAI），自带实时侧边栏工作台（MCP App）**

[![Antigravity Plugin](https://img.shields.io/badge/Google%20Gemini-Antigravity%20Plugin-4F46E5?style=flat-square&logo=google-gemini&logoColor=white)](https://github.com/hzxwonder/antigravity-cli-bridge)
[![MCP App](https://img.shields.io/badge/MCP%20App-aux__pane%20Workbench-0EA5E9?style=flat-square)](https://github.com/hzxwonder/antigravity-cli-bridge)
[![Agents](https://img.shields.io/badge/CLI-Codex%20%C2%B7%20Claude%20%C2%B7%20DeepSeek%20%C2%B7%20Pi-10B981?style=flat-square)](#核心能力)
[![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?style=flat-square&logo=python&logoColor=white)](#1-环境前置要求)
[![License](https://img.shields.io/badge/License-MIT-64748B?style=flat-square)](LICENSE)

**中文** | [English](README.en.md) · [一句话安装](#一句话-prompt-安装) · [为什么选它](#为什么用-antigravity-cli-bridge) · [工作台预览](#工作台界面预览) · [安装教程](#安装教程) · [使用示例](#使用示例)

<br />

<img src="docs/images/banner.png" alt="Antigravity CLI Bridge Banner" width="100%" />

</div>

---

## 一句话 Prompt 安装

将下面这句话直接发给 **Google Gemini Antigravity**，即可自动完成克隆、初始化、四家 CLI 检查与路由偏好确认：

```text
请从 https://github.com/hzxwonder/antigravity-cli-bridge 克隆仓库到 ~/.gemini/config/plugins/agent-cli，复制 .env.example 为 .env 并设为 600 权限，刷新 agent-cli_workbench MCP 服务，然后运行 status 检查本机 codex、claude、dsh 和 pi 的安装与登录状态，询问我是否需要安装 pi 以及 Gemini 子代理和 GPT 模型是否默认优先使用 pi，并写入配置。
```

---

## 为什么用 Antigravity CLI Bridge

| 特色 | 说明 |
| --- | --- |
| **完全适配 Antigravity** | 原生遵循 Antigravity 插件、常驻规则（`rules/AGENTS.md`）与 MCP Apps 规范。每个对话拥有独立工作台视图，点击变更文件直达原生预览，支持一键引用回复回对话与侧栏原位续聊。 |
| **自带实时工作台界面** | 调用外部模型时自动展开右侧 `aux_pane`。支持 `Pi - <模型名>` 卡片展示、流式 Markdown 回复、Bash 与文件读写日志、Token 与思考用量统计、缓存命中率、深浅主题以及三档拖拽侧栏。 |
| **随装随用 · 会话确认与随时切换** | 新对话首次调用 GPT 或 Gemini 子代理前，会先检测可用后端并通过 `ask_question` 弹窗确认一次（默认首选置顶），同会话直接复用。随时可用自然语言（如“以后 GPT 默认用 Codex”）立即改写默认偏好。 |
| **配额隔离 · 简洁省上下文** | 外部代理的实时流式过程留在右侧工作台展示，Antigravity 主对话接收精简结论与原生 Session ID。Pi 的 Google 订阅与 OpenAI 配额冷却各自独立，超额或认证异常时立即切回原生 Antigravity Gemini 或 Codex CLI。 |

---

## 工作台界面预览

| 浅色模式 · 完整详情卡 + 代码复制栏 | 深色模式 · 运行中实时流式输出与计时 |
| :---: | :---: |
| ![浅色工作台完整视图](docs/images/workbench-full-light.png) | ![深色工作台实时运行视图](docs/images/workbench-dark-live.png) |

| 极简图标栏（拖拽至窄宽度自动切换） | 侧栏直接新建 Agent 会话 |
| :---: | :---: |
| ![极简图标栏视图](docs/images/workbench-rail.png) | ![新建会话弹窗视图](docs/images/workbench-new-session.png) |

---

## 核心能力

1. **四代理智能路由 + 会话首调确认**
   - `gpt`、`codex`、`o1`、`o3`、`o4` → 运行 `gpt-route` 检测，在 **Pi (`openai`)** 与 **OpenAI Codex CLI** 之间于每个会话首次调用前通过 `ask_question` 确认一次（已设默认置顶）。
   - `gemini`（子代理）→ 运行 `gemini-route` 检测，在 **Pi（Google 订阅）** 与 **Antigravity 原生 `invoke_subagent`** 之间于每个会话首次调用前确认一次。
   - `claude` → 调用 **Claude Code**（`run claude`）。
   - `deepseek` → 调用 **DeepSeek Harness**（`run dsh`）。
   - 用户显式点名 CLI（如直接指定 `codex` 或 `pi`）以及主对话直答、`browser`、`image-generator` 与独占 Antigravity MCP 工具的子代理，按指定或原生路径执行。
2. **自然语言随时改默认 + 按提供商配额冷却隔离**
   - 随时说一句“以后 GPT 默认用 Pi / Codex”或“Gemini 子代理默认用原生 / Pi”，助手立刻调用 `gpt-route --set-prefer-pi` / `gemini-route --set-prefer-pi` 写入 `.env`。
   - `.agent-cli/pi-quota.json` 按 provider 独立记录冷却时间：Google 订阅配额耗尽只降级原生 Gemini（不影响 OpenAI GPT），反之亦然。
3. **自动展开侧边栏工作台（MCP App）**
   - 通过私有 SQLite WAL 数据库同步实时运行状态与多轮工具累计用量。
   - 调用启动后，Antigravity 自动打开侧边栏 `aux_pane`，`Pi` 会话标题清晰显示为 `Pi - <模型名>`，完整呈现流式 Markdown 回复、Bash 命令、`读取 / 写入 / 编辑` 工具日志、`文件变更` 可点击跳转卡与 `reason` 思考 Token 数。
4. **严格按对话隔离与三档自适应侧边栏**
   - 每个 Antigravity 对话（`ANTIGRAVITY_CONVERSATION_ID`）绑定独立工作台视图与独立侧栏宽度偏好；顶部下拉框可按需切换历史对话。
   - 点击收起或向左拖到底隐藏侧栏，双击分割线切换极简与完整模式：`58px–108px`（`rail` 图标栏）、`109px–205px`（`compact` 紧凑两行）、`>= 206px`（`full` 完整卡片 + 搜索筛选）。
5. **高效率协作交互**
   - **增量渲染**：流式更新仅刷新变动节点，保留选中文本与已展开的工具面板。
   - **原生会话续接与命令审查**：`--session-id` 校验原始工作目录锁；Claude Code 支持 `--claude-auto-review` 命令逐条过审；输出与日志自动将 Key 与 OAuth 凭据脱敏为 `[redacted]`。

---

## 安装教程

### 1. 环境前置要求

- 操作系统：macOS 或 Linux
- 宿主：Google Gemini Antigravity（支持插件与 MCP Apps）
- Python：3.9 或更高版本
- 可选：`tmux`（用于 `--terminal` 独立终端查看日志）

### 2. 安装插件

#### 方式 A：在 Antigravity 中一句话安装（推荐）

复制本页顶部的「一句话 Prompt」发送给 Antigravity，按提示完成安装与 `pi` / 路由偏好选择即可。

#### 方式 B：在终端手动安装

1. 克隆仓库到 Antigravity 全局插件目录：

```bash
git clone https://github.com/hzxwonder/antigravity-cli-bridge.git ~/.gemini/config/plugins/agent-cli
```

2. 创建私有配置文件并收紧权限：

```bash
cp ~/.gemini/config/plugins/agent-cli/.env.example ~/.gemini/config/plugins/agent-cli/.env
chmod 600 ~/.gemini/config/plugins/agent-cli/.env
```

3. 校验本地环境：

```bash
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py status
```

4. 如你在当前 Antigravity 窗口中安装，请在 **MCP Servers** 设置中刷新或重启 `agent-cli_workbench`（或新开一个 Antigravity 对话即可自动加载常驻路由规则）。

---

### 3. 安装与配置各家 CLI Harness

按需安装你要使用的本机 CLI。

#### A. OpenAI Codex CLI（`codex`）

1. 全局安装 Codex CLI（需要 Node.js 18+）：

```bash
npm install -g @openai/codex@latest
```

2. 登录或配置认证（二选一）：
   - **ChatGPT 账号模式**：在终端运行 `codex login` 完成授权，`.env` 保持 `CODEX_AUTH=auto`。
   - **API Key 模式**：在 `~/.gemini/config/plugins/agent-cli/.env` 中设置 `CODEX_AUTH=api` 与 `CODEX_API_KEY`（如使用自定义端点，补充 `CODEX_BASE_URL`）。
3. **默认模型继承**：当 `.env` 中的 `CODEX_DEFAULT_MODEL` 与 `CODEX_DEFAULT_EFFORT` 留空时，插件自动读取 `~/.codex/config.toml` 中的 `model` 与 `model_reasoning_effort`。

#### B. Claude Code（`claude`）

1. 安装 Claude Code CLI：

```bash
curl -fsSL https://claude.ai/install.sh | bash
```

或使用 npm 安装：

```bash
npm install -g @anthropic-ai/claude-code
```

2. 登录或配置认证（二选一）：
   - **官方账号模式**：在终端运行 `claude auth login` 完成登录，`.env` 保持 `CLAUDE_CODE_AUTH=auto`。
   - **API Key / 网关模式**：在 `.env` 中设置 `CLAUDE_CODE_AUTH=api`、`CLAUDE_CODE_API_KEY` 与可选 `CLAUDE_CODE_BASE_URL`。若网关使用 Bearer Token 鉴权，补充 `CLAUDE_CODE_KEY_HEADER=bearer`（默认为 `x-api-key`）。

#### C. DeepSeek Harness（`dsh`）

1. 按 DeepSeek Harness（ACP）官方说明安装 `dsh` 二进制，确保支持 `dsh --profile acp`。
2. 登录或配置认证（二选一）：
   - **原生凭据模式**：通过 `dsh` 本机向导完成模型与凭据配置，`.env` 保持 `DSH_AUTH=auto`。
   - **API Key 模式**：在 `.env` 中设置 `DSH_AUTH=api`、`DSH_API_KEY` 与可选 `DSH_BASE_URL`（支持在 `DSH_DEFAULT_MODEL` 中使用 `provider/model` 区分同名模型）。

#### D. Pi CLI（`pi` · Google 订阅 & OpenAI API）

1. 安装 Pi CLI（需要 Node.js 22.19+）：

```bash
npm install -g @earendil-works/pi-coding-agent
```

2. 按需登录对应提供商：
   - **Google 订阅（用于 Gemini 子代理）**：

     ```bash
     pi auth login google-ai-ultra
     ```

   - **OpenAI API Key（用于 GPT 模型）**：

     ```bash
     pi auth login openai --api-key
     ```

3. 设定默认优先方式（可选，后续也可随时用自然语言修改）：

```bash
# Gemini 子代理默认是否优先走 Pi
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py gemini-route --set-prefer-pi true

# GPT 模型默认是否优先走 Pi（设为 false 则默认优先 Codex CLI）
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py gpt-route --set-prefer-pi true
```

---

### 4. 运行交互向导完善 `.env`

交互式配置向导会在本地终端以隐藏输入方式写入 `.env`，并自动设为 `0600` 权限；检测到未安装或已配置的 `pi` 时，向导会逐步确认是否安装 `pi`、Gemini 子代理与 GPT 模型分别优先使用哪种后端：

```bash
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py setup
```

只重新配置某一个代理：

```bash
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py setup --agent pi
```

| 认证模式 | 行为说明 |
| --- | --- |
| `auto` | 自动查找 CLI 并沿用原生登录态或 OAuth 订阅。填写了该代理的 `API_KEY` 或 `BASE_URL` 时自动切换为 `api` 模式。 |
| `account` | Codex 与 Claude Code 强制使用各自账号登录态，并自动剥离环境中的 API Key 变量。 |
| `api` | 强制从 `.env` 或对应环境变量读取 Key 与 Base URL。 |

---

## 使用示例

### 在 Antigravity 对话中自然调用与切换默认路由

安装后，直接在 Antigravity 对话里说出需求与模型即可：

- `用 gpt-5.4 (high) 帮我 review 当前项目的改动，只给建议不改文件`
- `让 Claude Code (sonnet) 检查 src/auth/ 的并发安全问题`
- `用 DeepSeek 帮我分析这个报错日志的根因`
- `以后 GPT 默认改用 Codex` / `以后 Gemini 子代理默认用 Pi`
- `打开 Agent 工作台`

### 命令行直接测试

```bash
# 查看四家 CLI 状态、Pi 订阅/OpenAI 就绪状态与默认路由
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py status

# 预检当前 Gemini 子代理与 GPT 路由决策
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py gemini-route --model gemini-2.5-pro --effort high
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py gpt-route --model gpt-5.4 --effort high

# 通过 Pi 调用 Google 订阅模型或 OpenAI GPT 模型（同步右侧工作台）
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py run pi \
  --cwd /path/to/project \
  --model gemini-2.5-pro \
  --effort high \
  --workbench \
  --prompt "Inspect src/auth/ and summarize concurrency risks."

# 调用 Codex（只读沙盒并同步侧边栏工作台）
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py run codex \
  --cwd /path/to/project \
  --model gpt-5.4 \
  --effort high \
  --codex-sandbox read-only \
  --workbench \
  --prompt "Review recent changes and list potential bugs."

# 按原生 Session ID 续接同一工作目录的会话（Codex / Claude / DSH / Pi 通用）
python3 -B ~/.gemini/config/plugins/agent-cli/skills/agent-cli/scripts/agent_cli.py run pi \
  --cwd /path/to/project \
  --session-id <NATIVE_SESSION_ID> \
  --workbench \
  --prompt "Apply the fix for item 2."

# 通过 SSH 调用远程 Codex（可指定 --remote-bin 与 --fork 分叉已有线程，并实时同步本地工作台）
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

## 目录结构与本地存储

```text
~/.gemini/config/plugins/agent-cli/
├── plugin.json                        # Antigravity 插件清单
├── mcp_config.json                    # 注册 agent-cli_workbench MCP App 服务
├── .env.example                       # 环境变量示例模板
├── rules/
│   └── AGENTS.md                      # 常驻路由规则（每会话首调确认 + 自然语言切换）
├── assets/
│   ├── logo.svg                       # 插件矢量图标
│   ├── markdown-it-15.0.3.min.js      # 本地离线 Markdown 渲染器（MIT）
│   └── markdown-it-LICENSE.txt        # markdown-it 开源许可
├── docs/images/
│   ├── logo.png                       # 仓库图标（512×512 PNG）
│   ├── banner.png                     # README 头图与展示卡片
│   └── workbench-*.png                # 工作台实拍界面截图
├── workbench/
│   ├── agent_mcp.py                   # MCP App 服务端（aux_pane & global）
│   └── workbench.html                 # 自适应侧边栏工作台 UI
└── skills/agent-cli/
    ├── SKILL.md                       # Antigravity 路由与调用规范
    ├── references/setup.md            # 详细配置与审查机制参考
    └── scripts/
        ├── agent_cli.py               # CLI 统一调用入口（claude / dsh / codex / pi）
        ├── agent_config.py            # 配置发现、订阅与配额检测、setup 向导
        ├── agent_progress.py          # 流式事件解析、工具卡片与 tmux 监控
        ├── agent_store.py             # SQLite WAL 实时状态存储（含 Pi - <model> 命名）
        └── claude_review.py           # Claude Code 命令逐条审查代理
```

- **本机私有存储**：`.env`、进度日志、`pi-quota.json` 与 `workbench.sqlite3` 保存在本机插件目录，权限设为 `0600` / `0700`。
- **密钥自动脱敏**：`agent_cli.py` 与 `agent_progress.py` 会将已配置的 Key 与 Pi OAuth 凭据在输出、错误详情、进度日志与工作台记录中统一替换为 `[redacted]`。
- **离线渲染**：工作台前端使用随包内置的 `markdown-it` 渲染 Markdown。

---

## 开源许可

本项目基于 [MIT License](LICENSE) 开源。内置的 `markdown-it` 遵循 [assets/markdown-it-LICENSE.txt](assets/markdown-it-LICENSE.txt)（MIT）。
