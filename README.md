# Personal Agent V1

Personal Agent V1 是一个本地优先、显式记忆、安全工具白名单驱动的单 Agent 助手。
它提供 CLI 和仅监听 `127.0.0.1` 的 HTTP API；应用层持有 Session、Memory、
Tool Policy、Run 和审批数据，Claude Agent SDK 只存在于可替换的 Runtime 适配器中。

## V1 能力与边界

V1 支持：

- Direct 与确定性 ReAct 路由；
- SQLite 持久化消息、结构化摘要、显式长期记忆、Run 和审批；
- `current_time`、`list_directory`、`read_text_file`、`remember_fact`、
  `request_forget_fact` 五个 Tool；
- 静态 `workspace_summary` Skill；
- 带一次性确认 Token 的记忆删除；
- CLI 与 Bearer 保护的本地 HTTP API。

V1 不包含 Shell、任意网络访问、文件写入、动态 Skill、向量数据库、Scheduler、
主动提醒、P&E、多模型、多 Agent、Web UI、桌面端或消息渠道。

## 环境

- Python `>=3.12,<3.13`
- Windows PowerShell
- `pip + venv`，本项目虚拟环境目录固定为 `agent`

```powershell
py -3.12 -m venv agent
.\agent\Scripts\python.exe -m pip install --upgrade pip
.\agent\Scripts\python.exe -m pip install -e ".[dev]"
```

配置只从环境变量读取。不要把真实值写入源码、数据库、日志、Prompt、测试或 Git。
`.env.example` 仅列出变量名和非敏感默认值，应用不会自动读取密钥文件。

公共配置：

```powershell
$env:PERSONAL_AGENT_WORKSPACE_ROOT = "D:\path\to\allowed-workspace"
$env:PERSONAL_AGENT_DATABASE_URL = "sqlite+aiosqlite:///data/personal_agent.db"
$env:PERSONAL_AGENT_API_TOKEN = "<生成的高熵随机 Bearer Token>"
$env:PERSONAL_AGENT_CLAUDE_MODEL = "claude-sonnet-4-5"
```

直连 Anthropic 时配置：

```powershell
$env:ANTHROPIC_API_KEY = "<Claude API Key>"
```

使用企业 Claude 兼容网关时改为配置：

```powershell
$env:ANTHROPIC_BASE_URL = "<企业网关 URL>"
$env:ANTHROPIC_AUTH_TOKEN = "<企业网关 Bearer Token>"
$env:PERSONAL_AGENT_CLAUDE_MODEL = "sonnet"
```

两种凭据模式只选择一种，不要同时配置。应用不会读取 Claude Code
`settings.json`；企业网关 URL 和 Token 也必须由启动进程的环境变量提供。

## 运行

先检查本地配置：

```powershell
.\agent\Scripts\personal-agent.exe doctor
```

CLI：

```powershell
.\agent\Scripts\personal-agent.exe chat --session default
.\agent\Scripts\personal-agent.exe memories remember "称呼=小郑"
.\agent\Scripts\personal-agent.exe memories list
.\agent\Scripts\personal-agent.exe memories forget <memory_id>
```

交互式 `chat` 会动态显示“准备上下文、调用模型、执行只读/受控工具、保存结果”
以及已耗时，结束后只输出一次完整答案。进度信息不会包含 Prompt、Tool 参数、
文件内容、记忆内容或密钥。请求不会被自动超时中断；等待期间按 `Ctrl+C` 可安全
取消当前请求并返回聊天输入，取消记录会以 `RUNTIME_CANCELLED` 写入 Run 审计。

启动本地 API：

```powershell
.\agent\Scripts\personal-agent.exe serve
```

服务默认绑定 `127.0.0.1:8000`。除 `/health` 外，所有 `/v1/*` 请求都必须携带：

```text
Authorization: Bearer ${PERSONAL_AGENT_API_TOKEN}
```

主要端点：

```text
GET    /health
POST   /v1/messages
GET    /v1/sessions/{session_id}/messages?user_id=...
GET    /v1/memories?user_id=...
POST   /v1/memories
POST   /v1/memories/{memory_id}/forget-requests
POST   /v1/approvals/{approval_token}/confirm
POST   /v1/approvals/{approval_token}/deny
```

## V2 isolated experiment (explicit and opt-in)

`coding-agent-isolated-experiment` is a separate V2 governance surface; it is not
available through chat or `workspace_summary`. Enable it only after applying the V2
migrations and configuring all controlled experiment roots outside the V1 workspace.
The initial API supports explicit proposal, plan, reservation, and user-scoped status
operations under `/v1/experiments`. It accepts structured metadata and registered
command identifiers only—never shell text, executable paths, argv, `cwd`, environment
variables, arbitrary URLs, or arbitrary network policy.

A real run remains fail-closed until a dedicated Windows sandbox can prove restricted
identity, ACL, process-tree containment, and deny-by-default network enforcement. A
blocked preflight does not consume approval, create a workspace, apply a patch, launch
a process, or fetch GitHub content. The feature never selects a candidate winner,
merges, commits, pushes, publishes, installs dependencies, or performs GitHub writes.

## 数据与安全

- 文件 Tool 使用解析后的真实路径检查 workspace 边界，并拒绝目录逃逸和符号链接逃逸。
- 文本读取只接受安全 UTF-8/UTF-8-SIG，单文件上限 256 KiB。
- 长期记忆只接受明确意图；密码、验证码、Token、密钥等敏感字段会在持久化前拒绝。
- 遗忘请求不会立即删除；确认 Token 有效期 10 分钟、只返回一次，数据库只保存哈希。
- 确认删除会物理移除记忆明文，只留下不含 key/value 的不可逆摘要事件。
- 滚动摘要不会删除原始消息。

## 测试与质量门禁

```powershell
.\agent\Scripts\python.exe -m pytest -m "not live" -q
.\agent\Scripts\python.exe -m ruff check .
.\agent\Scripts\python.exe -m mypy src
```

只有在所有非 live 门禁通过后才运行 Claude live smoke：

```powershell
.\agent\Scripts\python.exe -m pytest tests\live\test_claude_runtime.py -m live -v
```

既未配置 `ANTHROPIC_API_KEY`，也未完整配置
`ANTHROPIC_BASE_URL + ANTHROPIC_AUTH_TOKEN` 时，live smoke 会安全跳过。

V1 的架构和验收基线见
[`personal-agent-v1-development-guide.md`](personal-agent-v1-development-guide.md)；
长期演进边界见
[`personal-agent-development-roadmap.md`](personal-agent-development-roadmap.md)。
