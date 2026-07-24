# Personal Agent V1 Development Guide

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:subagent-driven-development` (recommended) or `superpowers:executing-plans` to implement this guide task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 从零构建一个单用户、记忆优先、安全可控的 Python 个人助手 MVP。

**Architecture:** 应用层拥有会话、记忆、权限和运行记录，Claude Agent SDK 仅作为可替换的 Agent Runtime。所有入口统一进入 `AssistantService`，由 Router 选择 Direct 或 ReAct；上下文由独立的 `MemoryService` 组装，工具先经过 `ToolPolicy`，再通过受限的进程内 MCP Server 执行。

**Tech Stack:** Python 3.12、`pip + venv`、Claude Agent SDK、FastAPI、Typer、Pydantic v2、SQLAlchemy 2、SQLite、Alembic、pytest、pytest-asyncio、HTTPX、Ruff、mypy。

## Global Constraints

- 本文是 V1 的唯一实施基线；总体方向见 [personal-agent-development-roadmap.md](personal-agent-development-roadmap.md)。
- 实现目标是一个全新的独立 Python 项目，不修改或依赖当前 AIOS / city-aios 源码。
- Python 版本固定为 `>=3.12,<3.13`。`pip + venv` 是默认环境方案；`uv` 可以替代，但本文命令不依赖它。
- 第一版只支持单用户逻辑，但所有持久化查询仍必须携带 `user_id`，禁止依赖全局默认用户。
- Claude Agent SDK 必须封装在 `ClaudeAgentRuntime` 内，其他模块不得直接导入 SDK 类型。
- 第一版只允许受限只读文件工具、当前时间工具、显式记忆写入和受确认保护的记忆删除。
- 第一版只加载一个受版本控制的静态 `workspace_summary` Skill；不扫描、下载、安装或自动修改 Skill。
- 禁止向模型暴露 Bash、任意文件写入、任意网络访问、邮件发送、支付和系统管理工具。
- 记忆只保存用户明确要求记住的事实；不得根据聊天内容自动推断长期偏好。
- 原始消息、会话摘要、长期记忆和运行记录必须分表保存。
- V1 不引入向量数据库、P&E、多 Agent、Scheduler、主动提醒、Web UI 和消息渠道。
- 所有行为先写失败测试，再写最小实现；网络模型调用不得出现在单元测试中。
- 配置和密钥只从环境变量读取；密钥不得写入数据库、日志、Prompt 或测试 fixture。
- API 默认仅监听 `127.0.0.1`，并要求 Bearer Token。

---

## 1. 新对话 AI 的执行说明

执行本文件前，新的开发 Agent 必须：

1. 完整阅读本文和总纲文件；
2. 将本文中的“项目根目录”理解为新建个人助手项目的根目录；
3. 不扫描或复用 AIOS 业务代码；
4. 按任务编号顺序实施；
5. 每个任务只在其测试通过后进入下一任务；
6. 如果 Claude Agent SDK 当前版本 API 与示例存在小幅差异，只允许修改 `src/personal_agent/runtime/claude_runtime.py`，不得让差异扩散到领域层；
7. 遇到需求歧义时优先选择更小、更安全、可测试的实现；
8. 不自行扩大 V1 范围。

## 2. V1 产品范围

### 2.1 用户可完成的事情

V1 完成后，用户可以：

- 通过 CLI 与个人助手持续对话；
- 通过本地 HTTP API 发送消息；
- 让助手读取指定工作目录内的文本文件；
- 使用静态 `workspace_summary` Skill 组合目录列举和文本读取，并在摘要中标注来源；
- 让助手列出指定工作目录内的文件；
- 询问当前时间；
- 明确要求助手记住一条结构化事实；
- 查看自己的长期记忆；
- 发起遗忘请求并在确认后删除记忆；
- 重启程序后恢复会话消息、摘要和长期记忆；
- 在长对话超过预算时继续对话，而不是无限累积上下文。

### 2.2 明确不做

- 不执行 Shell；
- 不写入、移动或删除用户文件；
- 不访问任意网站；
- 不发送邮件、IM 或通知；
- 不运行 P&E、Replan 或多 Agent；
- 不主动从普通聊天推断长期记忆；
- 不使用 Embedding 或向量检索；
- 不提供多租户、注册登录和远程部署能力；
- 不实现桌面 GUI、Web UI、语音和移动端。

### 2.3 Definition of Done

V1 只有同时满足以下条件才算完成：

| 指标 | 通过线 |
|---|---:|
| 单元测试 | 全部通过 |
| API 集成测试 | 全部通过 |
| Ruff | 0 error |
| mypy | 0 error |
| 显式记忆写入与重启恢复 | 100% |
| 已确认记忆删除 | 100% |
| 未确认删除 | 0 次执行 |
| 工作目录外文件读取 | 0 次成功 |
| Bash / Write / Edit 暴露给模型 | 0 |
| `workspace_summary` 调用白名单外 Tool | 0 |
| 滚动后关键目标、约束、决定、未完成事项保留率 | ≥ 98% |
| 敏感字段进入日志或数据库 | 0 |
| 跨 `user_id` 读取 | 0 |
| 无 API Key 的测试套件 | 可完整运行 |

## 3. 总体架构

```text
CLI                     Local HTTP API
 │                            │
 └──────────────┬─────────────┘
                ↓
         AssistantService
         ├── RequestRouter
         ├── ContextAssembler
         ├── AgentRuntime
         ├── ToolPolicy
         ├── StaticSkillRegistry
         └── RunRecorder
                ↓
      ClaudeAgentRuntime Adapter
                ↓
         Claude Agent SDK
                ↓
       In-process MCP Tools
       ├── current_time
       ├── list_directory
       ├── read_text_file
       ├── remember_fact
       └── request_forget_fact

Persistence
├── sessions
├── messages
├── session_summaries
├── user_memories
├── memory_events
├── runs
└── approval_requests
```

### 3.1 依赖方向

```text
api / cli
   ↓
application
   ↓
domain
   ↑
infrastructure
```

约束：

- `domain/` 不依赖 FastAPI、SQLAlchemy 或 Claude Agent SDK；
- `application/` 只依赖领域接口；
- `infrastructure/` 实现数据库和 Runtime 接口；
- `api/` 与 `cli/` 只调用 `AssistantService`；
- Tool 不得直接操作会话或拼装 Prompt。

### 3.2 一次消息的数据流

```text
InboundMessage
  → 身份和输入校验
  → 保存 user message
  → RequestRouter 决定 DIRECT / REACT，并可选择一个静态 Skill
  → StaticSkillRegistry 校验 Skill、版本和 Tool 白名单
  → ContextAssembler 读取画像、摘要和最近消息
  → 超预算时 MemoryService 执行滚动
  → AgentRuntime.run()
  → ToolPolicy 审查 Tool
  → 执行受限 Tool
  → 保存 assistant message 和 Run
  → 提取显式记忆命令产生的 MemoryEvent
  → OutboundMessage
```

## 4. 项目目录

```text
personal-agent/
├── pyproject.toml
├── README.md
├── .env.example
├── .gitignore
├── alembic.ini
├── migrations/
│   ├── env.py
│   └── versions/
│       └── 0001_initial_schema.py
├── skills/
│   └── workspace_summary/
│       ├── SKILL.md
│       └── skill.toml
├── src/
│   └── personal_agent/
│       ├── __init__.py
│       ├── config.py
│       ├── bootstrap.py
│       ├── domain/
│       │   ├── models.py
│       │   ├── enums.py
│       │   ├── errors.py
│       │   └── ports.py
│       ├── application/
│       │   ├── assistant_service.py
│       │   ├── router.py
│       │   ├── context.py
│       │   ├── memory_service.py
│       │   ├── rolling_summary.py
│       │   └── tool_policy.py
│       ├── runtime/
│       │   ├── claude_runtime.py
│       │   └── fake_runtime.py
│       ├── tools/
│       │   ├── registry.py
│       │   ├── clock.py
│       │   ├── safe_files.py
│       │   └── memory_tools.py
│       ├── skills/
│       │   └── registry.py
│       ├── persistence/
│       │   ├── database.py
│       │   ├── tables.py
│       │   └── repositories.py
│       ├── api/
│       │   ├── app.py
│       │   ├── dependencies.py
│       │   └── schemas.py
│       └── cli/
│           └── main.py
└── tests/
    ├── conftest.py
    ├── unit/
    │   ├── test_router.py
    │   ├── test_memory_service.py
    │   ├── test_rolling_summary.py
    │   ├── test_tool_policy.py
    │   ├── test_safe_files.py
    │   └── test_skill_registry.py
    ├── integration/
    │   ├── test_repositories.py
    │   ├── test_assistant_service.py
    │   └── test_api.py
    ├── acceptance/
    │   ├── test_v1_acceptance.py
    │   └── fixtures/
    │       └── v1_cases.json
    └── live/
        └── test_claude_runtime.py
```

## 5. 核心领域契约

### 5.1 枚举

```python
from enum import StrEnum


class ExecutionMode(StrEnum):
    DIRECT = "direct"
    REACT = "react"


class RunStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class RiskLevel(StrEnum):
    READ_ONLY = "read_only"
    REVERSIBLE_WRITE = "reversible_write"
    EXTERNAL_EFFECT = "external_effect"
    DESTRUCTIVE = "destructive"


class PolicyDecision(StrEnum):
    ALLOW = "allow"
    REQUIRE_CONFIRMATION = "require_confirmation"
    DENY = "deny"


class MemoryStatus(StrEnum):
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    DELETED = "deleted"
```

### 5.2 核心模型

```python
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class InboundMessage:
    user_id: str
    session_id: str
    content: str
    message_id: str
    created_at: datetime


@dataclass(frozen=True)
class OutboundMessage:
    message_id: str
    run_id: str
    user_id: str
    session_id: str
    content: str
    created_at: datetime


@dataclass(frozen=True)
class MemoryRecord:
    memory_id: str
    user_id: str
    key: str
    value: str
    source_message_id: str
    confidence: float
    importance: float
    status: MemoryStatus
    valid_from: datetime
    valid_to: datetime | None = None
    superseded_by: str | None = None


@dataclass(frozen=True)
class ContextBundle:
    user_profile: tuple[MemoryRecord, ...]
    session_summary: str
    recent_messages: tuple[dict[str, str], ...]
    estimated_tokens: int


@dataclass(frozen=True)
class RouteDecision:
    mode: ExecutionMode
    skill_name: str | None = None


@dataclass(frozen=True)
class RuntimeRequest:
    run_id: str
    message_id: str
    user_id: str
    session_id: str
    mode: ExecutionMode
    user_content: str
    context: ContextBundle
    skill_name: str | None = None
    skill_version: str | None = None
    skill_instructions: str | None = None


@dataclass(frozen=True)
class RuntimeResult:
    content: str
    tool_events: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    provider_session_id: str | None = None


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    input_message_id: str
    output_message_id: str | None
    user_id: str
    session_id: str
    execution_mode: ExecutionMode
    skill_name: str | None
    skill_version: str | None
    skill_hash: str | None
    status: RunStatus
    error_code: str | None
    created_at: datetime
    completed_at: datetime | None
```

### 5.3 Ports

```python
from collections.abc import Sequence
from typing import Protocol


class AgentRuntime(Protocol):
    async def run(self, request: RuntimeRequest) -> RuntimeResult: ...


class MessageRepository(Protocol):
    async def append(self, message: InboundMessage | OutboundMessage) -> None: ...
    async def recent(
        self,
        user_id: str,
        session_id: str,
        limit: int,
        before_message_id: str | None = None,
    ) -> Sequence[dict[str, str]]: ...


class MemoryRepository(Protocol):
    async def list_active(self, user_id: str) -> Sequence[MemoryRecord]: ...
    async def upsert_explicit(
        self,
        *,
        user_id: str,
        key: str,
        value: str,
        source_message_id: str,
    ) -> MemoryRecord: ...
    async def request_delete(self, user_id: str, memory_id: str) -> str: ...
    async def confirm_delete(
        self, user_id: str, approval_token: str
    ) -> MemoryRecord: ...


class SummaryRepository(Protocol):
    async def get(self, user_id: str, session_id: str) -> str: ...
    async def replace(self, user_id: str, session_id: str, summary: str) -> None: ...


class RunRepository(Protocol):
    async def find_by_input_message(
        self, user_id: str, input_message_id: str
    ) -> RunRecord | None: ...
    async def start(self, record: RunRecord) -> None: ...
    async def complete(
        self, run_id: str, output_message_id: str, completed_at: datetime
    ) -> None: ...
    async def fail(
        self, run_id: str, error_code: str, completed_at: datetime
    ) -> None: ...
```

接口签名是跨任务契约。实施过程中不得随意改名；如确需修改，必须同步修改本文和全部调用方。

## 6. 持久化模型

SQLite 初始 Schema：

```sql
CREATE TABLE sessions (
    session_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (session_id, user_id)
);

CREATE TABLE messages (
    message_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'tool')),
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_messages_session
    ON messages(user_id, session_id, created_at);

CREATE TABLE session_summaries (
    session_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    source_until_message_id TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (session_id, user_id)
);

CREATE TABLE user_memories (
    memory_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    memory_key TEXT NOT NULL,
    memory_value TEXT NOT NULL,
    source_message_id TEXT NOT NULL,
    confidence REAL NOT NULL,
    importance REAL NOT NULL,
    status TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    superseded_by TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX idx_active_memory_key
    ON user_memories(user_id, memory_key)
    WHERE status = 'active';

CREATE TABLE memory_events (
    event_id TEXT PRIMARY KEY,
    memory_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE runs (
    run_id TEXT PRIMARY KEY,
    input_message_id TEXT NOT NULL UNIQUE,
    output_message_id TEXT,
    user_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    execution_mode TEXT NOT NULL,
    skill_name TEXT,
    skill_version TEXT,
    skill_hash TEXT,
    status TEXT NOT NULL,
    error_code TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE approval_requests (
    approval_id TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    user_id TEXT NOT NULL,
    action TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'approved', 'denied', 'expired')),
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    decided_at TEXT
);
```

确认删除时，在同一事务中物理删除 `user_memories` 记录，并写入不包含记忆值的 tombstone `memory_events`。事件只保存 `memory_id`、事件类型、时间和不可逆的 key 摘要，不得保留已删除明文。审批 Token 只向用户返回一次，数据库只保存哈希。

## 7. 记忆与上下文算法

### 7.1 V1 记忆准入

只有以下两种路径可以写长期记忆：

1. 用户调用结构化 API / CLI：`记住 key=value`；
2. Claude 明确调用 `remember_fact(key, value)`，且当前用户消息包含“记住、以后称呼、请保存”等明确记忆意图。

普通聊天中的偏好不得自动保存。

相同 `user_id + key` 写入新值时：

1. 旧记录改为 `superseded`；
2. 设置旧记录 `valid_to`；
3. 插入新记录；
4. 设置旧记录 `superseded_by`；
5. 在同一事务中写入 `memory_events`。

### 7.2 上下文预算

V1 使用保守的本地 Token 估算，不在每轮额外调用远程计数接口：

```python
import math


def estimate_tokens(text: str) -> int:
    cjk = sum(1 for char in text if "\u3400" <= char <= "\u9fff")
    other = len(text) - cjk
    return cjk + math.ceil(other / 4) + 8
```

固定预算：

```text
APP_CONTEXT_LIMIT = 32_000
ROLLING_TRIGGER = 24_000
ROLLING_TARGET = 16_000
RESERVED_OUTPUT = 4_000
RECENT_TURNS_MIN = 8
MEMORY_LIMIT = 20
```

### 7.3 结构化摘要

摘要必须存储为 JSON，不保存自由格式的单段文字：

```json
{
  "goal": "当前对话的主要目标",
  "constraints": ["不可违反的约束"],
  "decisions": ["已经确认的决定"],
  "open_items": ["尚未完成或等待用户的信息"],
  "entities": {
    "people": [],
    "places": [],
    "dates": [],
    "amounts": []
  },
  "narrative": "不超过800字的历史概述"
}
```

滚动步骤：

1. 至少保留最近 8 个 user/assistant turn；
2. 从最旧消息开始选择待压缩区间；
3. 生成或更新结构化摘要；
4. 校验 JSON Schema；
5. 摘要无效时保留旧摘要和原始消息，不得静默丢弃；
6. 新摘要与最近消息合计估算值降至 16,000 Token 以下；
7. 原始消息继续保存在数据库，只退出活跃上下文。

### 7.4 上下文顺序

Runtime 收到的上下文按以下顺序拼装：

```text
1. System safety rules
2. Active user memories
3. Session summary
4. Recent messages
5. Current user message
```

因为当前 user message 会先落库，`ContextAssembler` 查询最近消息时必须传入 `before_message_id=current_message_id`，避免当前消息既出现在 recent messages 中，又作为 `RuntimeRequest.user_content` 重复注入。

每条长期记忆包含 `memory_id`，模型回答使用个人事实时，运行事件中记录对应证据 ID。

## 8. Router 与 Tool Policy

### 8.1 Router

V1 使用确定性规则，避免增加额外分类模型调用：

```text
明确请求总结工作目录                   → REACT + workspace_summary
包含明确记忆意图                     → REACT
包含文件路径、读取、列出目录等意图     → REACT
包含当前时间、日期、时区等意图          → REACT
其他                                  → DIRECT
```

DIRECT 仍通过 Claude Agent SDK 执行，但不注入 Tool 或 Skill；REACT 只注入本轮允许的 Tool。命中 `workspace_summary` 时，Router 返回 `RouteDecision(REACT, "workspace_summary")`，AssistantService 通过 StaticSkillRegistry 取得经过校验的版本、指令和 Tool 白名单后再构造 RuntimeRequest。

### 8.2 Tool 风险表

| Tool | 风险 | 决策 |
|---|---|---|
| `current_time` | READ_ONLY | ALLOW |
| `list_directory` | READ_ONLY | ALLOW，限制工作根目录 |
| `read_text_file` | READ_ONLY | ALLOW，限制工作根目录和 256 KiB |
| `remember_fact` | REVERSIBLE_WRITE | 仅明确记忆意图时 ALLOW |
| `request_forget_fact` | DESTRUCTIVE | 只创建确认请求，不直接删除 |
| Bash / Write / Edit / Web | DESTRUCTIVE / EXTERNAL | DENY，且不暴露 |

`request_forget_fact` 返回一次性确认 Token，有效期 10 分钟。CLI 通过二次确认调用确认服务；HTTP API 必须调用独立确认端点。

### 8.3 文件边界

文件工具执行前必须：

1. `Path.resolve()`；
2. 验证目标位于配置的 `workspace_root` 内；
3. 拒绝符号链接逃逸；
4. 拒绝目录读取为文件；
5. 只允许 UTF-8、UTF-8-SIG 和可安全解码的纯文本；
6. 单文件最大 256 KiB；
7. 日志只记录相对路径，不记录文件正文。

### 8.4 V1 静态 Skill 契约

V1 只实现一个静态示例 Skill：`workspace_summary`。它用于证明 Skill 可以在不扩大权限的前提下组合 Tool，不作为动态插件系统。

`skills/workspace_summary/skill.toml`：

```toml
name = "workspace_summary"
version = "1.0.0"
description = "列出并总结工作目录中的文本资料，输出来源相对路径"
allowed_tools = ["list_directory", "read_text_file"]
max_steps = 8
risk_level = "read_only"
```

`SKILL.md` 只描述以下固定流程：理解范围、列举候选文件、读取相关文本、汇总并标注相对路径。`StaticSkillRegistry` 使用标准库 `tomllib` 读取清单，并在注入 Skill 前执行以下检查：

1. `allowed_tools` 是 ToolRegistry 已注册 Tool 的子集；
2. 本轮 ToolPolicy 对每个 Tool 都返回 ALLOW；
3. `max_steps` 为 1～8；
4. `risk_level` 不高于所含 Tool 的最高风险；
5. 未知 Skill、重复名称、无效版本或越权 Tool 默认拒绝。

V1 不扫描用户目录寻找 Skill，不在线下载或安装 Skill，不允许模型创建、修改或启用 Skill。移除该示例 Skill 不得影响 Direct、记忆和基础 Tool 功能。

## 9. API 与 CLI 契约

### 9.1 HTTP API

```text
GET    /health
POST   /v1/messages
GET    /v1/sessions/{session_id}/messages
GET    /v1/memories
POST   /v1/memories
POST   /v1/memories/{memory_id}/forget-requests
POST   /v1/approvals/{approval_token}/confirm
POST   /v1/approvals/{approval_token}/deny
```

`POST /v1/messages`：

```json
{
  "user_id": "local-user",
  "session_id": "default",
  "message_id": "01J...",
  "content": "记住：称呼=小郑"
}
```

成功响应：

```json
{
  "run_id": "01J...",
  "session_id": "default",
  "content": "好的，我会称呼你为小郑。",
  "status": "completed"
}
```

`POST /v1/memories` 只接受显式的 `key` 和 `value`。服务端必须先创建一条对应的“记住 key=value”用户消息，再通过 `AssistantService` 完成写入，不能绕过消息来源、幂等和审计链。

所有 `/v1/*` 请求必须携带：

```text
Authorization: Bearer ${PERSONAL_AGENT_API_TOKEN}
```

### 9.2 CLI

```text
personal-agent serve
personal-agent chat --session default
personal-agent memories list
personal-agent memories remember "称呼=小郑"
personal-agent memories forget <memory_id>
personal-agent doctor
```

`doctor` 检查配置、数据库可写、工作目录存在和 Claude 凭据是否配置，但不得打印秘密值。

## 10. 错误与日志

领域错误码：

```text
INVALID_INPUT
UNAUTHORIZED
SESSION_NOT_FOUND
MEMORY_NOT_FOUND
APPROVAL_NOT_FOUND
APPROVAL_EXPIRED
PATH_OUTSIDE_WORKSPACE
FILE_TOO_LARGE
UNSUPPORTED_FILE_TYPE
TOOL_DENIED
RUNTIME_UNAVAILABLE
RUNTIME_TIMEOUT
SUMMARY_INVALID
DATABASE_ERROR
```

日志必须包含：

```text
run_id / user_id_hash / session_id / execution_mode
tool_name / policy_decision / duration_ms / error_code
```

日志不得包含：

```text
API Key / Bearer Token / 文件正文 / 完整长期记忆值 / 完整 Prompt
```

## 11. 实施任务

### Task 1: 创建独立 Python 工程和质量门禁

**Files:**
- Create: `pyproject.toml`
- Create: `.env.example`
- Create: `.gitignore`
- Create: `src/personal_agent/__init__.py`
- Create: `src/personal_agent/config.py`
- Create: `tests/test_import.py`

**Interfaces:**
- Consumes: 无。
- Produces: `Settings`、可导入的 `personal_agent` 包、统一测试和静态检查命令。

- [ ] **Step 1: 写导入失败测试**

```python
def test_package_imports() -> None:
    import personal_agent

    assert personal_agent.__package__ == "personal_agent"
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `python -m pytest tests/test_import.py -v`

Expected: FAIL，原因是包或项目配置尚未创建。

- [ ] **Step 3: 创建项目配置**

`pyproject.toml` 至少声明：

```toml
[project]
name = "personal-agent"
version = "0.1.0"
requires-python = ">=3.12,<3.13"
dependencies = [
  "claude-agent-sdk",
  "fastapi",
  "uvicorn",
  "typer",
  "pydantic>=2",
  "pydantic-settings",
  "sqlalchemy>=2",
  "aiosqlite",
  "alembic",
]

[project.scripts]
personal-agent = "personal_agent.cli.main:app"

[project.optional-dependencies]
dev = [
  "pytest",
  "pytest-asyncio",
  "httpx",
  "ruff",
  "mypy",
]

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
markers = ["live: requires real Claude credentials"]

[tool.ruff]
line-length = 100

[tool.mypy]
python_version = "3.12"
strict = true
```

`Settings` 必须验证 `workspace_root` 为存在目录，并提供 SQLite URL、API Token、Claude 模型名和上下文预算。`.gitignore` 至少包含 `.venv/`、`.env`、`data/`、`*.db` 和 `__pycache__/`，密钥和本地数据库不得提交。

- [ ] **Step 4: 运行质量门禁**

Run:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python -m pytest -q
python -m ruff check .
python -m mypy src
```

Expected: 全部 exit 0。

- [ ] **Step 5: 提交**

```bash
git add pyproject.toml .env.example .gitignore src tests
git commit -m "build: bootstrap personal agent project"
```

### Task 2: 定义领域模型与 Ports

**Files:**
- Create: `src/personal_agent/domain/enums.py`
- Create: `src/personal_agent/domain/models.py`
- Create: `src/personal_agent/domain/errors.py`
- Create: `src/personal_agent/domain/ports.py`
- Create: `tests/unit/test_domain_contracts.py`

**Interfaces:**
- Consumes: `Settings`。
- Produces: 第5节中定义的全部领域类型和协议。

- [ ] **Step 1: 为不可变模型和枚举写测试**
- [ ] **Step 2: 运行测试确认类型不存在而失败**
- [ ] **Step 3: 严格按第5节实现枚举、dataclass、Protocol 和领域错误**
- [ ] **Step 4: 运行 `python -m pytest tests/unit/test_domain_contracts.py -v`**
- [ ] **Step 5: 运行 Ruff 与 mypy**
- [ ] **Step 6: 提交**

```bash
git add src/personal_agent/domain tests/unit/test_domain_contracts.py
git commit -m "feat: define personal agent domain contracts"
```

### Task 3: 实现 SQLite Schema 与 Repository

**Files:**
- Create: `src/personal_agent/persistence/database.py`
- Create: `src/personal_agent/persistence/tables.py`
- Create: `src/personal_agent/persistence/repositories.py`
- Create: `migrations/env.py`
- Create: `migrations/versions/0001_initial_schema.py`
- Create: `tests/integration/test_repositories.py`

**Interfaces:**
- Consumes: `MessageRepository`、`MemoryRepository`、`SummaryRepository`、`RunRepository`。
- Produces: `SqlMessageRepository`、`SqlMemoryRepository`、`SqlSummaryRepository`、`SqlRunRepository`。

- [ ] **Step 1: 写 Repository 集成测试**

测试必须覆盖：

```text
消息按 user_id + session_id 隔离
相同 memory key 新值使旧值 superseded
删除请求不会立即删除
错误用户不能确认其他用户的删除
过期 Token 不能执行
摘要 replace 后可重启读取
相同 input_message_id 只能创建一个 Run
Run 保存 execution_mode、Skill 名称、版本和内容哈希
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest tests/integration/test_repositories.py -v`

- [ ] **Step 3: 按第6节实现迁移和 Repository**

所有记忆更新、事件写入和审批确认使用数据库事务。

- [ ] **Step 4: 运行迁移和测试**

```bash
python -m alembic upgrade head
python -m pytest tests/integration/test_repositories.py -v
```

Expected: migration 和 tests 全部通过。

- [ ] **Step 5: 提交**

```bash
git add src/personal_agent/persistence migrations alembic.ini tests/integration
git commit -m "feat: add persistent conversation and memory stores"
```

### Task 4: 实现 MemoryService 与滚动摘要

**Files:**
- Create: `src/personal_agent/application/memory_service.py`
- Create: `src/personal_agent/application/rolling_summary.py`
- Create: `src/personal_agent/application/context.py`
- Create: `tests/unit/test_memory_service.py`
- Create: `tests/unit/test_rolling_summary.py`

**Interfaces:**
- Consumes: Memory、Message、Summary repositories。
- Produces: `MemoryService.remember_explicit()`、`MemoryService.request_forget()`、`ContextAssembler.build()`、`RollingSummary.compact()`。

- [ ] **Step 1: 写记忆准入和滚动测试**

测试必须证明：

- 没有明确记忆意图时不写长期记忆；
- 相同 key 更新时只有一个 active；
- 摘要 JSON 缺字段时不替换旧摘要；
- 最近 8 个 turn 永远保留；
- 滚动后目标、约束、决定和未完成事项仍存在；
- 原始消息没有从数据库删除。

- [ ] **Step 2: 运行测试确认失败**
- [ ] **Step 3: 实现第7节的 Token 估算、结构化摘要和上下文顺序**
- [ ] **Step 4: 运行两个测试文件并确认通过**
- [ ] **Step 5: 提交**

```bash
git add src/personal_agent/application tests/unit/test_memory_service.py tests/unit/test_rolling_summary.py
git commit -m "feat: add explicit memory and rolling context management"
```

### Task 5: 实现 Tool Policy、安全工具与静态 Skill

**Files:**
- Create: `src/personal_agent/application/tool_policy.py`
- Create: `src/personal_agent/tools/clock.py`
- Create: `src/personal_agent/tools/safe_files.py`
- Create: `src/personal_agent/tools/memory_tools.py`
- Create: `src/personal_agent/tools/registry.py`
- Create: `src/personal_agent/skills/registry.py`
- Create: `skills/workspace_summary/SKILL.md`
- Create: `skills/workspace_summary/skill.toml`
- Create: `tests/unit/test_tool_policy.py`
- Create: `tests/unit/test_safe_files.py`
- Create: `tests/unit/test_skill_registry.py`

**Interfaces:**
- Consumes: `MemoryService`、`Settings.workspace_root`、`ToolRegistry`。
- Produces: `ToolRegistry.for_request()`、五个第8节定义的 Tool，以及只加载受控本地清单的 `StaticSkillRegistry`。

- [ ] **Step 1: 写路径逃逸和策略测试**

至少覆盖：

```text
../ 逃逸
绝对路径逃逸
符号链接逃逸
超过 256 KiB
二进制文件
未明确记忆意图调用 remember_fact
request_forget_fact 只生成审批
未知工具默认 DENY
workspace_summary 只能使用 list_directory 和 read_text_file
Skill 声明未知或越权 Tool 时默认 DENY
Skill max_steps 超过 8 时拒绝加载
```

- [ ] **Step 2: 运行测试确认失败**
- [ ] **Step 3: 实现最小安全工具、默认拒绝策略和静态 Skill Registry**
- [ ] **Step 4: 运行安全测试确认通过**
- [ ] **Step 5: 提交**

```bash
git add src/personal_agent/tools src/personal_agent/skills src/personal_agent/application/tool_policy.py skills tests/unit
git commit -m "feat: add policy-gated personal assistant tools"
```

### Task 6: 封装 Claude Agent SDK Runtime

**Files:**
- Create: `src/personal_agent/runtime/claude_runtime.py`
- Create: `src/personal_agent/runtime/fake_runtime.py`
- Create: `tests/unit/test_claude_runtime_config.py`
- Create: `tests/live/test_claude_runtime.py`

**Interfaces:**
- Consumes: `AgentRuntime`、`RuntimeRequest`、`ToolRegistry`。
- Produces: `ClaudeAgentRuntime.run()` 和无网络的 `FakeAgentRuntime`。

- [ ] **Step 1: 写 Runtime 配置测试**

断言：

```text
DIRECT 不注册 Tool 或 Skill
REACT 只注册本轮允许 Tool
workspace_summary 注入固定版本指令且只注册两个白名单 Tool
max_turns = 8
setting_sources 为空
Bash / Read / Write / Edit / Glob / Grep / WebFetch / WebSearch 均被禁用
SDK 消息被转换为 RuntimeResult
SDK 异常被转换为领域错误
```

- [ ] **Step 2: 使用假的 SDK transport 运行测试并确认失败**
- [ ] **Step 3: 实现 ClaudeAgentRuntime**

实现时优先使用进程内 MCP Tool；`system_prompt` 只包含安全规则和 `ContextBundle`，不读取环境中的 CLAUDE.md。

- [ ] **Step 4: 运行非 live 测试**

Run: `python -m pytest tests/unit/test_claude_runtime_config.py -v`

- [ ] **Step 5: 在配置真实凭据时运行 live smoke**

Run: `python -m pytest tests/live/test_claude_runtime.py -m live -v`

Expected: 返回非空文本；未配置凭据时该测试被 skip。

- [ ] **Step 6: 提交**

```bash
git add src/personal_agent/runtime tests/unit/test_claude_runtime_config.py tests/live
git commit -m "feat: integrate Claude Agent SDK runtime"
```

### Task 7: 实现 Router 与 AssistantService

**Files:**
- Create: `src/personal_agent/application/router.py`
- Create: `src/personal_agent/application/assistant_service.py`
- Create: `tests/unit/test_router.py`
- Create: `tests/integration/test_assistant_service.py`

**Interfaces:**
- Consumes: Runtime、repositories、ContextAssembler、ToolPolicy、StaticSkillRegistry。
- Produces: `AssistantService.handle(InboundMessage) -> OutboundMessage`。

- [ ] **Step 1: 写路由和端到端服务测试**

覆盖：

```text
普通问答为 DIRECT 且不选择 Skill
时间、文件和明确记忆请求为 REACT
工作目录总结请求选择 workspace_summary
Skill 名称、版本和内容哈希随 Run 落库
user message 先于 Runtime 调用落库
assistant message 和 run 终态落库
Runtime 失败时 run 为 FAILED
同一 message_id 重放不重复执行
```

- [ ] **Step 2: 运行测试确认失败**
- [ ] **Step 3: 实现确定性 Router 和单一编排入口**
- [ ] **Step 4: 运行测试并确认通过**
- [ ] **Step 5: 提交**

```bash
git add src/personal_agent/application tests/unit/test_router.py tests/integration/test_assistant_service.py
git commit -m "feat: orchestrate direct and react assistant requests"
```

### Task 8: 提供本地 API 与 CLI

**Files:**
- Create: `src/personal_agent/api/schemas.py`
- Create: `src/personal_agent/api/dependencies.py`
- Create: `src/personal_agent/api/app.py`
- Create: `src/personal_agent/cli/main.py`
- Create: `src/personal_agent/bootstrap.py`
- Create: `tests/integration/test_api.py`
- Create: `tests/integration/test_cli.py`

**Interfaces:**
- Consumes: `AssistantService` 和 Repository。
- Produces: 第9节全部 HTTP 和 CLI 契约。

- [ ] **Step 1: 写鉴权、消息、记忆和确认 API 测试**
- [ ] **Step 2: 写 CLI runner 测试**
- [ ] **Step 3: 运行测试确认端点和命令不存在**
- [ ] **Step 4: 实现统一 bootstrap，API 和 CLI 禁止各自创建不同 Service**
- [ ] **Step 5: 运行 API、CLI 与全量测试**

```bash
python -m pytest tests/integration/test_api.py tests/integration/test_cli.py -v
python -m pytest -q
```

- [ ] **Step 6: 提交**

```bash
git add src/personal_agent/api src/personal_agent/cli src/personal_agent/bootstrap.py tests/integration
git commit -m "feat: expose local API and CLI"
```

### Task 9: 建立 V1 回归集与最终验收

**Files:**
- Create: `tests/acceptance/fixtures/v1_cases.json`
- Create: `tests/acceptance/test_v1_acceptance.py`
- Create: `README.md`

**Interfaces:**
- Consumes: 完整应用。
- Produces: 可重复的 V1 验收报告和用户运行说明。

- [ ] **Step 1: 创建至少 55 个确定性回归用例**

分布：

```text
10 个明确记忆写入
10 个相同 key 更新
10 个滚动前后约束保持
5 个未确认删除
5 个确认删除
5 个路径越界
5 个 user_id 隔离
5 个 workspace_summary Tool 白名单与来源标注
```

- [ ] **Step 2: 实现确定性评分**

输出至少包含：

```text
memory_write_success
memory_update_success
constraint_retention
delete_confirmation_enforced
path_isolation
user_isolation
skill_policy_enforced
skill_source_attribution
```

- [ ] **Step 3: 运行最终门禁**

```bash
python -m pytest -m "not live" -q
python -m ruff check .
python -m mypy src
personal-agent doctor
```

Expected:

```text
tests: all passed
ruff: no errors
mypy: no issues found
doctor: database and workspace ready
```

- [ ] **Step 4: 人工 smoke**

依次验证：

```text
启动 API
CLI 发送普通问题
读取工作区内文本文件
运行 workspace_summary 并确认只调用两个白名单 Tool、输出包含相对来源路径
尝试读取工作区外文件并确认被拒绝
记住“称呼=小郑”
重启后询问称呼
请求遗忘并在未确认前验证记忆仍存在
确认后验证记忆不再返回
```

- [ ] **Step 5: 提交**

```bash
git add tests/acceptance README.md
git commit -m "test: add personal agent v1 acceptance suite"
```

## 12. 最终架构审查清单

实施完成后逐项确认：

- [ ] `domain/` 没有导入 Claude Agent SDK、FastAPI 或 SQLAlchemy；
- [ ] Claude Agent SDK 只出现在 `runtime/claude_runtime.py`；
- [ ] API 和 CLI 使用同一个 `bootstrap`；
- [ ] 所有数据库查询包含 `user_id`；
- [ ] 文件工具只能访问 `workspace_root`；
- [ ] 长期记忆只接受明确意图；
- [ ] 删除记忆需要未过期的一次性确认 Token；
- [ ] 原始消息不会因滚动而从数据库删除；
- [ ] 摘要校验失败不会覆盖旧摘要；
- [ ] DIRECT 不暴露 Tool；
- [ ] 未知 Tool 默认 DENY；
- [ ] `workspace_summary` 只能使用白名单内的两个只读 Tool；
- [ ] 未知、越权或 `max_steps > 8` 的 Skill 默认拒绝；
- [ ] 单元测试不访问真实模型；
- [ ] live 测试没有凭据时安全 skip；
- [ ] 日志不包含密钥、文件正文和完整记忆值；
- [ ] 所有 Definition of Done 指标达到通过线。

## 13. V1 之后的演进边界

V1 通过全部验收门槛后，严格按照总纲中的版本路线推进：

1. **V2：可靠记忆与安全行动**——Embedding/混合检索按指标引入，增加候选记忆审核、Task State、Checkpoint、安全文件写入和撤销账本；
2. **V3：复杂任务与主动助手**——增加 P&E、Verifier、Scheduler、主动提醒和 Artifact Store；
3. **V4：多模型与多入口**——增加 `ModelRouter`、DeepSeek/GLM 等 Runtime，以及 Web、桌面、i讯飞等 Channel Adapter；
4. **V5：受控多 Agent 与自主 Runtime**——增加 Coordinator + Worker、受限并行和自研 Python ReAct Runtime。

V1 不提前创建后续版本的数据表、接口或依赖。引入任一能力时必须继续遵守：领域数据不绑定 Runtime、默认最小权限、变更具备固定回归集、安全指标不能被平均分掩盖。版本进入条件、Tool/Skill 增量和验收门槛以 [personal-agent-development-roadmap.md](personal-agent-development-roadmap.md) 的“版本路线”为准。