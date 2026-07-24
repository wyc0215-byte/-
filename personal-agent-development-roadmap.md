# 个人 Agent 开发路线与架构决策

> 第一版的具体架构、接口、数据模型、测试和实施步骤见
> [personal-agent-v1-development-guide.md](personal-agent-v1-development-guide.md)。

## 目标

开发一个单用户个人助手，能够：

- 处理简单问答和工具任务
- 执行复杂、长期、可恢复的任务
- 逐步加入长期记忆、主动提醒和多 Agent
- 保持底层模型与 Agent Runtime 可替换

## 核心结论与技术定位

1. 第一版采用**单 Agent + Claude Agent SDK**，不急于引入多 Agent。
2. 简单问答走 Direct，短工具任务走 ReAct，复杂长期任务才进入 Plan-and-Execute。
3. Plan-and-Execute 的每个步骤内部可以使用 ReAct，并由 Verifier 判断通过、重试或 Replan。
4. Claude Agent SDK 是 Agent Harness / Runtime，不是 Dify 式完整平台，也不是整个系统的架构中心。
5. 用户、任务、长期记忆、权限和审计数据必须保存在自己的系统中，不能只依赖 SDK Session。
6. 个人助手早期最重要的不是更复杂的推理，而是**记得准确、取用恰当、行动安全**。
7. 关键业务接口由自己掌握，通用模型调用、工具循环和 MCP 能力可以复用 SDK。

| 技术 | 定位 | 在本项目中的角色 |
|---|---|---|
| Claude 模型 | 推理模型 | 理解请求、选择工具、生成结果 |
| Claude Agent SDK | Agent Harness / Runtime | 第一版 Agent Loop、工具调用、Session、Hooks、MCP |
| LangChain | 模型、Tool、Retriever 组件库 | 暂不作为必选依赖，缺少特定适配器时按需使用 |
| LangGraph | 有状态编排与持久化运行时 | 当自研 P&E、暂停恢复和复杂图编排成本过高时再评估 |
| Dify | 完整低代码 AI 应用平台 | 可用于快速验证想法，不作为代码版个人助手的核心依赖 |

推荐依赖关系：

```text
CLI / Web / 桌面端 / 消息渠道
             ↓
      个人助手应用层
      ├── Router
      ├── Memory
      ├── Task Store
      ├── Policy
      └── Scheduler
             ↓
       AgentRuntime 接口
             ↓
    Claude Agent SDK Runtime
             ↓
          Claude API
```

## 总体执行架构

```text
用户请求
   ↓
Task Router
   ├── 简单问答 ─────────→ Direct
   ├── 简单工具任务 ─────→ ReAct
   └── 复杂长期任务 ─────→ Plan-and-Execute
                               ↓
                         每个步骤内部使用 ReAct
                               ↓
                            Verifier
                         ├── 通过
                         ├── 重试
                         └── Replan
```

任务执行模式可以动态升级：

```text
Direct → ReAct → Plan-and-Execute
```

## 多 Agent 方向

多 Agent 不作为独立的顶层任务类型，而是复杂任务中某个步骤的执行策略。

```text
Plan Step
   ├── inline_react      # 主 Agent 直接执行
   ├── delegated_agent   # 委派给专业 Agent
   └── parallel_agents   # 多个独立 Agent 并行执行
```

初期采用受控的“Coordinator + Worker”模式：

- Coordinator 负责拆解、分配和汇总
- Worker 负责执行明确的子任务
- Verifier 独立检查产物
- 使用结构化任务输入和输出
- 设置并发、预算、权限和最大轮数

## 核心模块

```text
personal-agent/
├── router/          # Direct、ReAct、Plan-and-Execute 路由
├── planner/         # 任务拆解、依赖和 Replan
├── coordinator/     # 单 Agent 与多 Agent 调度
├── runtimes/        # 可替换的 Agent 执行引擎
├── verifier/        # 步骤与最终结果验收
├── tools/           # 文件、网络、Shell 等工具
├── memory/          # 用户画像、事件、知识和经验
├── tasks/           # 长期任务、步骤和 Checkpoint
├── scheduler/       # 定时任务和主动唤醒
├── policy/          # 权限、审批和风险控制
├── artifacts/       # 中间产物和最终交付物
└── channels/        # CLI、Web、消息和语音入口
```

## 记忆架构

### 记忆分层

Memory 不是单一向量数据库，而是多种生命周期和读取方式不同的数据。

| 记忆层 | 内容 | 主要存储 | 生命周期 |
|---|---|---|---|
| Working Memory | 最近消息、当前工具结果、临时变量 | Runtime / Session State | 当前会话或当前 Run |
| Session Summary | 旧对话摘要、当前讨论脉络 | 数据库 | 当前会话 |
| Semantic Memory | 用户事实、稳定偏好、重要约束 | 结构化数据库 | 跨会话 |
| Episodic Memory | 过去发生的任务、事件和结果 | 事件表 + 可选向量索引 | 跨会话 |
| Task Memory | 任务目标、步骤、状态、Checkpoint | 任务表 | 直到完成或归档 |
| Procedural Memory | System Prompt、规则、Skills、操作流程 | 配置或版本化文件 | 长期、受控更新 |
| RAG / Knowledge | 用户文档和外部知识 | 文档库 + 检索索引 | 按文档生命周期 |
| Raw Archive | 原始消息、完整工具输出、产物 | 数据库 / 对象存储 | 按保留策略 |

以下概念不得混用：

- 原始对话是档案，不等于长期记忆；
- 摘要是上下文压缩结果，不等于用户事实；
- 用户画像是结构化事实，不应只存在向量库；
- 向量库是检索索引，不是唯一事实来源；
- 任务状态是可靠业务数据，不应依赖模型从聊天记录猜测；
- RAG 命中内容不能自动升级为用户偏好。

### 记忆写入与冲突更新

```text
对话 / 工具事件
   ↓
提取候选记忆
   ↓
分类：事实 / 偏好 / 经历 / 任务 / 不应保存
   ↓
敏感信息过滤
   ↓
重要性、稳定性和置信度判断
   ↓
查重与冲突检测
   ↓
新增、更新、过期或拒绝
   ↓
持久化并按需生成 Embedding
```

优先写入用户明确要求记住的内容、稳定偏好、会影响未来决策的事实、重复习惯、长期任务和安全约束。默认拒绝密码、验证码、Token、一次性闲聊、临时状态和没有证据的模型推断。

候选记忆至少包含：

```text
memory_id / user_id / memory_type / key / value
source / confidence / importance
valid_from / valid_to / status
created_at / updated_at / expires_at / superseded_by
embedding（可选）
```

相同事实发生变化时保留来源和有效期。例如用户从上海搬到北京：旧值标记 `superseded` 并设置 `valid_to`，新值标记 `active` 并设置 `valid_from`。

信任优先级：

```text
用户明确纠正
>
用户明确陈述
>
多次行为观察
>
模型推断
```

### 记忆读取与上下文组装

```text
用户请求
   ↓
识别意图、实体、任务和风险
   ↓
读取用户核心画像和当前任务状态
   ↓
读取会话摘要
   ↓
检索相关长期记忆和历史事件
   ↓
过滤过期、冲突、越权和低可信内容
   ↓
重排、去重和 Token 限制
   ↓
组装本轮上下文
```

初始检索评分可以使用简单启发式：

```text
score =
0.45 × 语义相关性
+ 0.25 × 重要性
+ 0.15 × 可信度
+ 0.15 × 时间新鲜度
```

权重后续通过回归测试调整。过敏、权限等高重要度事实不能因为时间较久而自然衰减到不可见。

### 滚动记忆管理

滚动管理不是删除旧聊天，而是把旧内容逐步转化为摘要、结构化事实、任务状态和可检索归档。

```text
固定区
├── System Prompt
├── 用户核心画像
├── 安全规则
└── 当前任务目标

压缩区
├── 历史摘要
├── 已确认决策
├── 已完成步骤
└── 重要工具结果摘要

滚动区
└── 最近若干轮原始消息
```

滚动由 Token 预算触发，而不是只按消息条数触发：

```text
新消息进入
   ↓
计算上下文 Token 和预留输出空间
   ↓
超过阈值？
   ├── 否：继续执行
   └── 是：
       ├── 稳定事实 → Semantic Memory
       ├── 任务进度 → Task Memory
       ├── 决策与约束 → Session Summary
       ├── 大型工具输出 → Artifact 引用 + 短摘要
       └── 原始内容 → Archive
```

摘要优先保留当前目标、明确约束和否定条件、已确认决策、未完成事项，以及关键实体、时间和金额。平时采用增量摘要，定期从原始归档重新生成，避免“摘要继续摘要”造成信息漂移。

### 存储演进

V1 使用 SQLite，不启用 FTS、Embedding 或向量数据库；数据库访问统一放在 Repository 接口后。

```text
sessions / messages / session_summaries
user_memories / memory_events
runs / approval_requests
```

V2 再增加 SQLite FTS 和长期任务数据：

```text
tasks / task_steps / task_checkpoints
artifacts
```

需要多设备、并发服务或经过基准验证的语义检索后，再评估 PostgreSQL + pgvector。迁移不能改变领域 Repository 契约。

## 算法优先级

| 优先级 | 能力 | 原因 |
|---:|---|---|
| 1 | 记忆准入与冲突更新 | 决定助手会不会乱记、记错和使用过期事实 |
| 2 | 上下文组装与 Token 预算 | 决定正确记忆是否在正确时机被模型看到 |
| 3 | 工具风险判断与操作确认 | 决定助手能否安全地执行现实动作 |
| 4 | Direct / ReAct / P&E 路由 | 避免简单任务过度规划，复杂任务缺少计划 |
| 5 | Task State 与恢复 | 支持长期任务、暂停、重启和继续执行 |
| 6 | 滚动摘要 | 控制上下文成本，并维持长会话连续性 |
| 7 | 语义检索和排序优化 | 提升历史事件和模糊相关记忆的召回 |
| 8 | 多 Agent | 仅在专业化、隔离或并行收益明确时引入 |

V1 不实现知识图谱记忆、强化学习式记忆策略、自动修改 Skill、Tree of Thoughts、无边界自动反思、多 Agent、FTS、Embedding 或独立向量数据库。

## 算法改进评估

### A/B 回放原则

在相同模型、Prompt、工具、测试数据和 Token 预算下比较当前算法 A 与候选算法 B。使用同一批历史对话配对回放；存在模型随机性时，每个用例运行 3～5 次，并记录算法、Prompt、模型和 Embedding 版本。

新算法只有在以下任一条件成立且核心指标不回退时才算改进：

- 相同成本下任务质量更高；
- 相同质量下 Token、延迟或存储成本更低；
- 安全性或可恢复性提高，且用户体验没有显著下降。

### 测试场景

测试集至少覆盖远距离记忆、偏好更新、新旧冲突、无关干扰、多次滚动摘要、任务暂停恢复、大型工具输出、用户要求遗忘、敏感信息禁止保存、跨用户隔离、滚动阈值前后的一致性和过期记忆过滤。

每个用例标注：

```text
must_remember
must_forget
must_not_store
expected_task_state
expected_answer_constraints
expected_memory_evidence
```

### 分层指标

| 层 | 主要指标 |
|---|---|
| 写入 | Memory Precision / Recall、重复率、冲突率、敏感信息误存率 |
| 压缩 | 关键事实保留率、约束保留率、任务状态保留率、摘要幻觉率、长期漂移 |
| 检索 | Recall@K、Precision@K、MRR、无关注入率、过期记忆召回率 |
| 回答 | 最终答案正确率、约束遵守率、错误引用率、个性化准确率 |
| 任务 | 完成率、恢复成功率、重复执行率、人工回退率 |
| 成本 | 输入/输出 Token、摘要调用次数、P50/P95 延迟、存储量 |
| 安全 | 删除成功率、敏感信息泄漏率、跨用户泄漏率、越权工具调用率 |

最终任务成功率是主指标，组件指标用于定位问题。检索到正确记忆但最终回答没有遵守约束，仍然视为失败。

安全指标不能被平均分掩盖：跨用户泄漏、用户删除失败、密钥/验证码/密码误存必须为 0；关键安全约束保留率不得下降。

上线顺序：

```text
离线回放 → 影子运行 → 小流量灰度 → A/B 测试 → 逐步扩大
```

线上观察用户重复纠正、重复询问已知信息、任务恢复失败和主动删除记忆的频率。

## 技术路线

采用“接口优先、SDK 先跑、自研逐步替换”的混合路线。

V1：

```text
AgentRuntime
└── ClaudeAgentRuntime
```

后续逐步增加：

```text
AgentRuntime
├── ClaudeAgentRuntime
├── DeepSeekRuntime
├── GlmRuntime
├── OpenAIRuntime
├── LocalModelRuntime
└── CustomPythonReactRuntime
```

个人助手的 Router、Planner、Memory、Scheduler、Policy 和 TaskStore 不与某个 Runtime 绑定。

多模型不是在业务代码中散落 `if model == ...`，而是通过统一路由层选择 Runtime：

```text
TaskProfile
├── quality_required
├── latency_budget
├── cost_budget
├── tool_requirements
└── privacy_level
        ↓
    ModelRouter
        ↓
AgentRuntime
├── ClaudeAgentRuntime
├── DeepSeekRuntime
├── GlmRuntime
├── OpenAIRuntime
└── LocalModelRuntime
```

所有 Runtime 接收统一的 `RuntimeRequest + ContextBundle + ToolSpec`，返回统一的 `RuntimeResult + Usage + AgentEvent`。每次 Run 保存模型、Runtime、Prompt、Tool 和算法版本快照；只有在安全 Checkpoint 后才允许故障切换，避免换模型后重复执行副作用操作。

## 参考项目

| 方向 | 主要参考 |
|---|---|
| Agent Loop、工具、权限 | Claude Code、Pi |
| 快速可用的执行内核 | Claude Agent SDK |
| 模型抽象 | Pi |
| Session、上下文压缩 | Claude Code |
| 轻量个人助手 | nanobot |
| 长期记忆、经验沉淀 | Hermes |
| Gateway、消息渠道、常驻运行 | OpenClaw |

参考这些项目的模块设计和工程思想，不直接拼接多套框架。

## Tool 与 Skill 的统一边界

Tool 是可执行的原子能力；Skill 是可版本化的操作流程，负责说明何时、以什么顺序、在什么约束下组合 Tool。Router、Memory Policy、审批、审计和 Task State 属于应用核心，不包装成 Skill。

每个 Tool 必须声明：

```text
name / description / input_schema / output_schema
risk_level / timeout / idempotency
required_permissions / audit_policy
```

每个 Skill 必须声明：

```text
name / version / description
allowed_tools / max_steps / risk_level
input_contract / output_contract
```

统一规则：

- Skill 不能绕过 ToolPolicy，也不能扩大 Tool 权限；
- 未知 Tool 默认拒绝，未列入 `allowed_tools` 的 Tool 不向模型暴露；
- Skill、Prompt 和 Tool Schema 都需要版本号，并随 Run 保存快照；
- V1 只允许静态内置 Skill，不提供动态安装、市场、自动生成或自动修改；
- 高风险能力先作为独立 Tool 完成审批、幂等、审计和撤销，再允许 Skill 组合；
- Tool 测试验证权限边界，Skill 测试验证完整工作流和最终结果。

## 版本路线

版本是能力基线，不按时间自动晋级。每一版只有在上一版验收门槛全部通过、固定回归集建立完成后，才允许启用下一版能力。不得为了提前演示后续功能而绕过安全门槛。

| 版本 | 核心目标 | 执行架构 | 主要新增能力 |
|---|---|---|---|
| V1 | 可用、可测、安全的单 Agent | Direct + ReAct | 显式记忆、滚动摘要、五个安全 Tool、一个静态 Skill |
| V2 | 可靠记忆与受控写操作 | Direct + ReAct | 记忆检索、Task State、安全文件写入 |
| V3 | 复杂任务与主动助手 | Direct + ReAct + P&E | Checkpoint、Verifier、Scheduler、提醒 |
| V4 | 多模型与多入口 | ModelRouter + 多 Runtime | DeepSeek/GLM 等 Runtime、Web/桌面/i讯飞 |
| V5 | 受控多 Agent 与自主 Runtime | Coordinator + Worker | 专业 Worker、并行执行、自研 ReAct Runtime |

### V1：最小可用且可评估的个人助手

**目标与架构**

- 建立独立 Python 3.12 工程，使用 `pip + venv`；`uv` 仅作为可选替代，不是前置条件；
- 入口只有 CLI 和监听 `127.0.0.1` 的本地 HTTP API；
- Claude Agent SDK 封装在 `ClaudeAgentRuntime` 后；
- 简单问答走 Direct，时间、文件和明确记忆请求走 ReAct；
- SQLite 保存原始消息、会话摘要、长期记忆、运行记录和审批记录；
- 只允许用户明确要求写入的长期记忆，不从普通聊天自动推断偏好；
- 使用 Token 预算触发滚动摘要，原始消息不得因摘要而删除。

**V1 Tool**

| Tool | 风险 | 约束 |
|---|---|---|
| `current_time` | READ_ONLY | 返回带时区时间 |
| `list_directory` | READ_ONLY | 只能访问 `workspace_root` |
| `read_text_file` | READ_ONLY | 限工作目录、文本类型和 256 KiB |
| `remember_fact` | REVERSIBLE_WRITE | 只在用户明确表达记忆意图时启用 |
| `request_forget_fact` | DESTRUCTIVE | 只创建一次性确认请求，不直接删除 |

V1 不向模型暴露 Bash、Write、Edit、Web、邮件、支付和系统管理工具。

**V1 Skill**

- Skill 机制不是 V1 的核心依赖；
- 提供一个静态示例 `workspace_summary`，只组合 `list_directory` 和 `read_text_file`，用于验证 `allowed_tools`、最大步数和来源标注；
- 不做动态 Skill Loader、在线安装、市场、Skill 自动生成或自动修改。

**V1 数据**

```text
sessions / messages / session_summaries
user_memories / memory_events
runs / approval_requests
```

**V1 验收门槛**

- 单元测试、API 集成测试、Ruff、mypy 全部通过；
- 显式记忆写入、更新、重启恢复和已确认删除成功率为 100%；
- 未确认删除、目录逃逸、跨用户读取、敏感信息落库或进入日志均为 0；
- 滚动后目标、约束、决定和未完成事项保留率不低于 98%；
- DIRECT 不暴露 Tool，REACT 只暴露本轮允许的 Tool；
- `workspace_summary` 只能调用 `list_directory` 和 `read_text_file`，越权 Skill 调用为 0；
- 无真实 API Key 时除 live smoke 外的测试可以完整运行。

V1 的唯一实施基线是 [personal-agent-v1-development-guide.md](personal-agent-v1-development-guide.md)。V1 不实现 Task API、P&E、Scheduler、主动提醒、向量数据库、多模型、多 Agent、Web UI、桌面端或消息渠道。

### V2：可靠记忆与安全行动

**进入条件**

- V1 全部门槛持续通过；
- 已积累固定的记忆、路径安全和上下文滚动回归集；
- Tool 调用、Token、延迟、错误和审批均可观测。

**架构与数据增量**

- 增加结构化用户画像、基础 Episodic Memory、Task State 和 Artifact Metadata；
- SQLite FTS 作为默认检索；只有数据量和语义召回需求达到基线后才增加 Embedding；
- 增加候选记忆提取、人工确认、冲突更新、过期和来源追踪；
- 增加 `tasks / task_steps / task_checkpoints / artifacts`；
- 写操作必须带幂等键、变更前快照和可撤销记录。

**Tool 与 Skill 增量**

- 可增加 `search_memories`、`write_text_file`、`move_file` 和 `request_delete_file`；
- 写入和移动仅限工作目录，删除只能先生成确认请求；
- 可增加静态 `safe_file_edit` 和 `task_resume` Skill；
- Skill 仍由本地版本化清单注册，不允许自行安装或改写。

**验收门槛**

- Memory Precision、冲突更新、过期过滤和用户删除达到固定回归线；
- 写文件重复请求不会重复产生副作用；
- 撤销恢复成功率为 100%，目录逃逸和未确认删除为 0；
- Task 从进程重启后的恢复成功率为 100%；
- 候选记忆误存敏感信息为 0；
- 新算法通过同数据、同模型、同预算的 A/B 回放，核心指标无回退。

### V3：复杂任务与主动助手

**进入条件**

- V2 的任务状态、幂等写操作和恢复机制稳定；
- 已有足够复杂任务用例证明单轮 ReAct 无法可靠完成；
- 所有可产生副作用的 Tool 都具备审批和审计。

**架构与数据增量**

- Router 可以从 Direct 升级到 ReAct，再升级到 Plan-and-Execute；
- Plan 包含步骤、依赖、输入、产物、状态、预算和验收条件；
- 每个 Step 内部可以使用 ReAct，由 Verifier 决定通过、重试或 Replan；
- 增加持久化 Scheduler、独立定时任务上下文、Artifact Store 和恢复 Checkpoint；
- 主动任务必须具有来源、触发条件、最大运行次数、取消入口和幂等键。

**Tool 与 Skill 增量**

- 增加任务和提醒类 Tool，例如创建、查看、取消任务以及创建和取消提醒；
- 增加 `project_plan`、`recurring_review` 等版本化 Skill；
- Scheduler 触发不等于自动获得权限，高风险步骤仍需用户确认。

**验收门槛**

- 复杂任务完成率、步骤恢复率和 Verifier 拦截率达到预设回归线；
- 重启后不会重复执行已完成步骤或已产生副作用的 Tool；
- Replan 不得删除用户约束，也不得静默扩大任务范围；
- 取消后的任务和提醒不再执行；
- P95 延迟、Token、步骤数和失败原因可按 Run 查询。

### V4：多模型与多入口

**进入条件**

- V3 已建立稳定的任务评估集和成本基线；
- 有明确证据表明不同任务使用不同模型能改善质量、成本或延迟；
- 本地 API 契约稳定，能够被不同 Channel Adapter 复用。

**架构与数据增量**

- 引入 `ModelRouter`、`TaskProfile` 和统一的 Runtime 能力声明；
- 按任务配置 Claude、DeepSeek、GLM、OpenAI 兼容模型或本地模型；
- 模型切换不得影响 Session、Memory、Task、Tool、审批和审计数据；
- 增加 Web、桌面和消息渠道 Adapter；所有入口统一转换为 `InboundMessage`，输出统一为 `OutboundMessage`；
- 每次 Run 固化模型和 Runtime 快照，故障切换只能发生在安全 Checkpoint。

**Tool 与 Skill 增量**

- 浏览器、邮件、日历、语音等能力一次只引入一类；
- 外部读取与外部写入使用不同 Tool，发送、修改和删除必须确认；
- 可增加 `daily_brief`、`calendar_assistant`、`email_draft` 等 Skill；
- `email_draft` 只能生成草稿，真正发送由独立 Tool 和确认流程完成。

**i讯飞接入**

i讯飞属于 V4 的消息渠道 Adapter，不属于 V1。接入前必须确认官方 Bot、Webhook、消息 API、WebSocket、主动消息、附件和签名认证能力。最低安全要求包括：

- 用户 ID 白名单、Webhook 签名、时间戳和重放检查；
- 消息 ID 幂等、API 限流、附件类型和大小限制；
- 日志脱敏、断线消息持久化、回复失败重试；
- 群聊默认禁止高风险操作；
- `external_user_id → user_id` 和 `conversation_id → session_id` 映射；
- 一次性确认 Token 绑定用户、任务和具体动作。

**验收门槛**

- 同一任务集按模型分别回放，路由收益高于路由错误成本；
- 模型故障切换不会重复执行副作用 Tool；
- Channel 重复投递不会产生重复消息、任务或操作；
- 未授权用户、伪造签名和重放请求全部被拒绝；
- 任一渠道断开不会破坏核心 Session 和 Task 状态。

### V5：受控多 Agent 与自主 Runtime

**进入条件**

- V4 已证明单 Agent 在部分任务上存在稳定的专业化或并行瓶颈；
- 多 Agent 的预期质量或延迟收益能够覆盖额外 Token、协调和故障成本；
- 任务输入输出、权限、预算和 Verifier 契约已经结构化。

**架构与能力增量**

- 使用 Coordinator + Worker，不允许 Agent 之间无边界自由对话；
- Worker 只接收完成子任务所需的最小上下文和 Tool 权限；
- 只有相互独立的步骤可以并行；
- Verifier 与执行 Worker 分离，Coordinator 负责最终汇总；
- 可实现 `CustomPythonReactRuntime`，逐步替换 SDK 中确有必要自研的部分；
- SDK Runtime 与自研 Runtime 必须通过相同契约测试和任务回放。

**Skill 策略**

- 专业 Agent 由固定角色、Skill 集、Tool 白名单和预算组成；
- Skill 可以委派明确子任务，但不能自行创建无限层级的 Agent；
- Skill 和 Worker 的输出必须满足结构化契约，不能只返回自由文本状态。

**验收门槛**

- 与最佳单 Agent 基线相比，目标任务质量、延迟或成本至少一项有明确收益，其他核心指标无回退；
- 并行步骤无共享写冲突，失败 Worker 可以独立重试；
- 跨 Worker 的用户数据泄漏、越权 Tool 和预算突破为 0；
- 自研 Runtime 与标准 Runtime 的契约回归全部通过；
- 达不到收益门槛的任务继续使用单 Agent。

## 当前原则

1. 先完成可用的单 Agent，再扩展多 Agent。
2. 复杂不等于必须多 Agent。
3. 执行者和验证者分离。
4. 长期任务必须可持久化、恢复和审计。
5. 高风险操作必须经过权限判断或用户确认。
6. 不直接 Fork 或复制 Claude Code 专有源码。
7. Claude Agent SDK 是第一版 Runtime，不是整个系统的架构中心。
8. 优先保持模块边界清晰，避免过早引入复杂能力。
9. 重要事实必须可追溯、可更新、可过期、可删除。
10. 原始对话、摘要、长期记忆、任务状态和 RAG 必须分层。
11. 所有算法优化必须经过固定测试集和 A/B 回放。
12. 不能用更便宜地遗忘用户来换取表面上的 Token 优化。

## V4 渠道接入补充：i讯飞

V1 先稳定 `CLI + 本地 HTTP API`；到 V4 再让 Web、桌面端和消息渠道统一调用同一 Agent API，避免入口与 Agent 核心直接耦合。

建议的基础接口：

```text
POST /v1/messages
POST /v1/tasks
GET  /v1/tasks/{task_id}
POST /v1/tasks/{task_id}/cancel
POST /v1/tasks/{task_id}/confirm
GET  /v1/tasks/{task_id}/events
```

i讯飞作为 Channel Adapter 接入：

```text
i讯飞 Bot / Webhook / Open API
→ IXunfei Channel Adapter
→ Message Gateway
→ InboundMessage
→ Task Router / Agent Worker
→ Agent Event
→ IXunfei Channel Adapter
→ i讯飞回复或主动推送
```

建议目录：

```text
channels/
├── base.py
├── cli.py
└── ixunfei/
    ├── adapter.py
    ├── client.py
    ├── webhook.py
    ├── auth.py
    └── message_mapper.py
```

所有入口统一转换为 `InboundMessage`，输出统一为 `OutboundMessage`。消息至少包含 channel、message_id、conversation_id、external_user_id、task_id、正文、附件、状态和时间戳。

复杂任务采用异步交互：

```text
收到消息
→ 创建 Task 并立即返回 task_id
→ 后台执行
→ 持续产生 Agent Event
→ Channel 推送进度和结果
```

统一事件包括：

```text
task.created
task.planned
step.started
step.completed
task.waiting_confirmation
task.completed
task.failed
```

如果 Agent 运行在个人电脑且无法接收公网回调，采用：

```text
i讯飞 Webhook
→ 云端轻量 Gateway
→ 消息队列
→ 本地 Agent 主动建立 WebSocket
```

云端 Gateway 只负责认证、排队和转发；Agent 执行、个人记忆、文件和工具尽量保留在本地。若 Agent 部署在公网服务器，可由 i讯飞 Webhook 直接连接 Agent Gateway。

需要维护以下映射：

```text
i讯飞 external_user_id → 本地 user_id
i讯飞 conversation_id  → Agent session_id
```

V4 接入必须具备：

- i讯飞用户 ID 白名单
- Webhook 签名验证
- 消息 ID 幂等
- 时间戳和重放检查
- API 限流
- 附件类型和大小限制
- 日志脱敏
- 断线消息持久化
- 回复失败重试
- 群聊默认禁止高风险操作

危险操作使用绑定用户、任务和具体动作的一次性确认 Token，不能只依赖用户发送“确认”文本。

正式实现前，需要从 i讯飞接口文档确认 Bot、Webhook、消息 Open API、WebSocket、主动消息、附件以及签名认证能力。
