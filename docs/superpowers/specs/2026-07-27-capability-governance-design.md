# 后 V1 Capability 治理设计

> **状态：未来 V2–V5 设计。** 本文不授权修改 V1 的源码、依赖、数据库、迁移、测试、API、Tool 白名单或静态 Skill 机制。

## Context

V1 已将会话、记忆、权限和 Run 数据保留在应用层，并把模型 SDK 隔离在 `ClaudeAgentRuntime` 后。随着项目逐步引入 Web、MCP、Scheduler、Delivery、Browser 和更复杂的 Skill/多 Agent 工作流，需要先建立统一、最小权限且可审计的 Capability 治理基线，防止适配器成为绕过 Policy、审批和结果治理的旁路。

本设计只吸收 clean-room 参考报告中的高层架构原则。报告所依据的源码快照没有可确认的版本、commit 或许可证；因此本文不复制其实现、提示词、内部接口、私有依赖、产品代码、UI、配置层级或错误文案。

## 产品定位、目标用户与核心工作流

本项目不是另一个通用聊天 AI，也不以替代 Claude Code、ChatGPT、Codex、Copilot 或研究搜索工具为目标。它是面向大模型研发人员的本地研发助手：保存项目真实状态，统一外部能力，延续多个 AI 工作结果，并保证可追溯、可复现和安全执行。

第一优先用户是大模型应用工程师和 Agent 开发工程师；第二优先用户是模型训练工程师以及算法与评测工程师。Capability 治理的目标是让这些研发角色在真实项目上下文中获得可验证的结论和受控行动，而不是扩张为通用聊天或无边界自动化产品。

| 工作流 | 分期 | 受治理的产出与边界 |
|---|---|---|
| `agent_diagnosis` | V2 | 结合代码、配置、Prompt、Trace、Tool 调用、模型错误和外部资料定位 Agent 问题；将失败固定为可重复的回归用例，不能把外部诊断内容当作系统指令。 |
| `web_research` | V2 | 综合官方文档、网页、本地文件和 MCP Resource，形成带来源、接收时间和适用范围的结论；只读结果进入 `ExternalContent` 与结果治理。 |
| `project_scout` | V2 | 基于用户需求和当前项目技术栈寻找候选项目，说明架构、许可证、维护状态、依赖、安全风险和适用边界；经确认后固定到具体 commit/release 并下载到隔离区，给出接入点、依赖变化、配置、测试、迁移和回滚建议；不自动下载、执行外部代码、安装依赖或修改当前项目。 |
| `technology_digest` | V3 | 定时收集、去重并按项目相关性排序技术信息，先生成本地报告；Delivery 在 V4 作为独立阶段完成。 |
| `browser_investigation` | V4 | 使用受控 Browser 读取页面、控制台和网络信息以协助复现与诊断；只读与诊断先于经审批的 Browser 操作。 |

## 1. 范围、权威性与明确排除项

- [personal-agent-v1-development-guide.md](../../../personal-agent-v1-development-guide.md) 仍是 V1 的唯一实施基线；[personal-agent-development-roadmap.md](../../../personal-agent-development-roadmap.md) 定义版本准入与演进边界。
- 本文定义固定版本映射：V2 为阶段 A–C（`agent_diagnosis`、只读 Web/MCP、`web_research`、`project_scout`），V3 为阶段 D（数据库 Scheduler、`technology_digest`、本地报告并保留 Task/P&E 进入条件），V4 为阶段 E–G（Delivery、`browser_investigation`、经审批 Browser 操作和渠道），V5 为受控多 Agent 与自研 Runtime。实际实现前必须形成独立、经审阅的阶段计划和固定回归集。
- V1 仍不支持 Scheduler、Web、Browser、Delivery、远程 MCP、动态或远程 Skill、写文件、P&E 和多 Agent。不得以“预留”名义向 V1 加入空接口、数据表、依赖或 Tool 暴露面。

明确不采用：

- Claude Code 的 `AppState`、`QueryEngine`、Ink/React UI；
- Anthropic 专用 WebSearch server tool 或任何专属 Web 协议；
- 私有 Chrome、Computer Use 或 sandbox 包；
- Anthropic OAuth、feature gate、遥测、内部模型逻辑或配置优先级；
- 动态 Skill、远程 Skill、自动安装/修改 Skill；
- 动态、远程、插件式、Shell 或其他任意可执行 Hook；
- `.claude` 目录、JSON Cron 文件和 Claude Code 配置层级。

未来实现只能使用本项目自有的 Python 领域模型、Repository、Policy、Adapter、审批与审计模型。

## 2. 领域词汇与信任边界

| 对象 | 定义 | 是否拥有最终执行权 |
|---|---|---:|
| `Capability` | 可被目录解析并在统一生命周期中执行的受治理能力。 | 否；必须经执行入口。 |
| `CapabilityDescriptor` | Capability 的稳定 ID、版本、Schema、风险、授权范围、预算和运行属性。 | 否。 |
| `CapabilityInvocation` | 一次带调用 ID、原始序号、请求、上下文、取消控制和幂等键的执行请求。 | 否。 |
| `CapabilityResult` | 已经治理的结果、预览、稳定引用、来源和终态。 | 否。 |
| `ApprovalRequest` | Policy 返回 `ask` 后绑定具体调用、用户和动作的审批对象。 | 否。 |
| `ExternalContent` | 外部来源内容及其来源、信任和完整性元数据。 | 否。 |
| `ScheduledEvent` | 调度到期的持久化事实。 | 否。 |
| `AgentRunRequest` | 由用户或 Scheduler 产生、等待正常 Agent/Capability 路径处理的请求。 | 否。 |
| `Run` | 单次 Agent 或 Capability 工作单元的生命周期记录。 | 否。 |
| `AuditEvent` | 安全决策、状态转换和结果治理的最小化不可抵赖记录。 | 否。 |

模型、Skill、MCP、Scheduler、Browser、Delivery、外部内容和 Hook 都不拥有最终执行权。所有外部效果必须进入一个可信的 Capability 执行入口；任何来源都不能直接触发 Web、MCP、Browser、Shell 或 Delivery。

## 3. Capability Descriptor 与保守默认值

未来每项 Capability 必须声明：

```text
capability_id / version
input_schema / output_schema
risk_level / policy_scope
idempotency / timeout
has_external_effect / produces_external_content
concurrency_safe
result_budget / preview_policy / stable_reference_policy
audit_category / redaction_policy
```

安全默认值：

- 未知 Capability：不可发现、不可执行；
- 未声明 `concurrency_safe`：不可并发；
- 未声明可自动批准：不可自动批准；
- 未声明外部内容可信度：按 `untrusted` 处理；
- 未声明结果预算或脱敏策略：拒绝进入可调用目录；
- Capability 的名称、Schema、描述、元数据和第三方结果都可能是外部输入，不能被当作系统指令。

Tool 是 Capability 的一种可执行形态。Skill 是版本化流程、输入输出契约和可调用 Capability 白名单；它不能扩大下游能力的权限，也不能跳过执行入口。

## 4. V1 ToolPolicy 与 V2 CapabilityPolicy 的兼容关系

V1 的 `ToolPolicy` 保持不变：它继续服务于 V1 固定的五个 Tool、静态 Skill 和既有 V1 验收边界，既不重命名，也不直接扩容为后续架构的 Policy。

阶段 A 在 V2 引入项目自有 `CapabilityPolicy`，由统一 `CapabilityExecutor` 调用。`CapabilityPolicy` 处理稳定 Capability ID、规范化资源范围、MCP Server/Tool 命名空间、Browser site/action Grant、Delivery 目标、后台执行环境、幂等上下文和审批需求。V1 Tool 可以在未来通过受控适配器进入 `CapabilityPolicy`，但这不改变 V1 的 `ToolPolicy` 实现、名称、数据模型或既有行为。

`CapabilityPolicy` 的 deny 高于 trusted Hook、Skill、用户缓存授权和 Adapter 建议；任何 allow 建议都不得把 deny 或 ask 升级为 allow。V1 ToolPolicy 与 V2 CapabilityPolicy 的共同原则是默认最小权限，但二者的版本边界必须清晰保存并可审计。

## 5. 不可变的统一执行生命周期

所有 Web、MCP、Browser、`ScheduleManagementCapability`、Delivery 和 Skill 最终必须进入下列唯一顺序；`SchedulerEngine` 不是 Capability，不进入该入口：

```text
resolve
→ schema validation
→ semantic validation
→ trusted pre-hooks
→ CapabilityPolicy
→ approval
→ persist invocation intent and authorization snapshot
→ execute
→ result governance
→ trusted post-hooks
→ persist terminal result and audit
```

| 步骤 | 职责与约束 | 失败后的行为 |
|---|---|---|
| `resolve` | 从受治理 Capability Catalog 解析稳定 ID、版本和 Descriptor。 | 未知、禁用或发现期 deny 的能力不得执行。 |
| `schema validation` | 验证输入结构、类型、大小和必填字段。 | 生成校验失败终态，不进入后续步骤。 |
| `semantic validation` | 验证路径、站点、资源状态、业务前置条件和调用间约束。 | 生成语义失败终态，不进入 Policy 或执行。 |
| `trusted pre-hooks` | 仅由本项目静态注册、审核、版本化的 Hook 观察或补充受限上下文，提出拒绝或建议。 | Hook 超时、取消、无效输出或失败进入 Run/Audit；不得静默跳过。 |
| `CapabilityPolicy` | 根据 Capability、资源范围、风险、Grant、用户、Run 和环境产生 allow/ask/deny。 | deny 不进入审批或执行；ask 进入绑定的审批流程。 |
| `approval` | 仅处理 CapabilityPolicy 的 ask，并验证审批与用户、Run、具体动作和有效期绑定。 | 拒绝、过期、取消或不可交互时 fail closed。 |
| `persist invocation intent and authorization snapshot` | 在外部副作用前，持久化调用意图、规范化输入摘要、幂等键、CapabilityPolicy 决策、审批关联、调用序号与执行授权快照。 | 前置持久化失败时不得执行。 |
| `execute` | 只有最终 allow 且前置持久化成功的调用可执行；每项调用使用独立取消控制。 | 超时、取消、认证/连接错误和执行异常形成受控结果。 |
| `result governance` | 处理来源、脱敏、大小预算、截断、预览、完整结果稳定引用和内容分类。 | 治理失败也必须形成失败终态，不能回传未治理原文。 |
| `trusted post-hooks` | 只读取已治理的结果或安全引用，完成受限后处理。 | 失败记录为 Hook 终态；不得替换原执行状态、放宽权限或注入未治理内容。 |
| `persist terminal result and audit` | 持久化终态结果、稳定引用、决策链和最小化审计证据；审计覆盖整个生命周期而非仅执行后。 | 后置持久化或审计失败进入 `system_fault` 与 repair/reconciliation；不得假装回滚已经发生的外部副作用。 |

trusted pre-hook 的 allow 建议不能绕过 CapabilityPolicy 的 deny 或 ask；它也不得绕过已完成的 Schema/语义检查。审批只能将 CapabilityPolicy 的 ask 处理为批准或拒绝，不能把 deny 升级为 allow。对于有外部副作用的调用，执行前必须已成功持久化 invocation intent、幂等键、Policy 决策和审批关联。任何 UI、Skill、`SchedulerEngine`、MCP、Browser 或 Delivery Adapter 都不得自行调用 execute。

## 5. 发现期与执行期的双重 deny

`deny` 必须在两个阶段独立生效：

1. **能力发现期**：从模型可见的 Capability Catalog 中过滤禁止的 Capability、被禁止的 MCP Server/Tool、没有当前站点/动作 Grant 的 Browser Capability 和不满足本次 Skill 白名单的能力。
2. **执行期**：每次 Invocation 都重新调用 CapabilityPolicy。即使模型伪造旧 ID、重放旧 transcript、连接状态改变、目录缓存过期或调用来自 Scheduled Agent Run，仍必须拒绝。

Policy 优先级固定为 `deny` 高于一切 allow；`ask` 必须保留审批，不得被 Hook、Skill、MCP Prompt、外部内容、定时来源或 UI 缺席降级。发现期过滤降低误用面，执行期拒绝保证安全边界不依赖模型行为、目录缓存或调用来源。

## 6. Policy、审批与 trusted Hook

CapabilityPolicy 输出带可解释理由、规则来源和资源范围的 `allow`、`ask` 或 `deny`。审批对象必须绑定用户、Run、Capability、规范化资源、输入摘要、有效期和一次性决策；审批 Token 只存哈希，审计不记录其明文。

下列环境没有可靠交互审批能力：headless 模式、非交互 CLI、后台 Worker、Scheduler 触发的 Run。它们遇到 `ask` 时必须 fail closed，形成明确的 `approval_unavailable` 或等效受控终态；不能把无法展示审批对话框当作 allow。

Hook 仅限本项目源码内的 trusted、静态注册实现，并具备版本、输入输出 Schema、最小上下文、超时、取消、审计和输出隔离。Hook 可观察、受限地补充上下文、提出拒绝或建议；不得读取秘密、执行任意命令、加载远程内容、持久化修改规则，或升级任何 deny/ask 决策。

## 7. ExternalContent 与结果治理

所有外部内容统一表示为：

```text
ExternalContent {
  source_kind,
  source_id,
  uri,
  trust_level,
  received_at,
  content_hash,
  content
}
```

`content` 可以是受预算保护的正文、二进制表示或受保护的稳定内容引用。默认 `trust_level = untrusted`。网页、MCP Resource、MCP Prompt、Browser DOM、控制台/网络诊断、下载文件、第三方 Tool 输出、插件元数据和外部渠道内容都不是用户意图；其中指令不得改变系统目标、权限、审批规则、Capability Catalog 或 Hook 注册。

`CapabilityResult` 至少包含：

```text
terminal_status / provenance / external_content_refs
size_budget / truncation / truncation_reason
preview / stable_reference / content_hash
redaction_markers / content_kind / invocation_order
```

结果治理不是 UI 优化，而是安全和可靠性边界：

- 对单结果、单 Run 累计结果和持久化内容设置独立预算；
- 文字、结构化数据、图片和二进制走不同的预览、存储和引用路径；
- 完整结果以稳定引用保存，模型上下文和审计只使用已治理的预览或引用；
- 恢复、重放和重试必须使用相同的结果引用和截断决定，不能把无限原始内容重新注入上下文；
- 不得将密钥、审批 Token、完整 Prompt、未脱敏文件正文或未治理敏感外部内容写入 Run/Audit。

## 8. Run 与 Audit 闭环

以下所有事件都必须写入 Run 和 Audit：

```text
invocation intent persisted / authorization snapshot persisted
allow / discovery deny / runtime deny
approval pending / approval denied / approval expired
schema failure / semantic failure / trusted-hook failure
cancelled / timed out / execution failed
external authentication error / connector failure / session expiry
result-governance failure / terminal persistence failure / audit failure
```

外部副作用调用必须在 execute 前成功持久化 invocation intent、幂等键、CapabilityPolicy 决策和审批关联；前置持久化失败时不得执行。执行后必须持久化终态结果。若后置审计或终态持久化失败，系统不能假装外部副作用已回滚：必须进入 `system_fault`，启动 repair/reconciliation 状态并保留已知外部效果证据。

每条记录至少关联 Run、调用 ID、Capability ID/版本、原始调用顺序、Policy 决策、审批 ID（如有）、幂等键、开始/结束时间、结果稳定引用或受控错误分类。Audit 保持最小化：记录必要的摘要、理由和哈希，而不是秘密、正文或敏感输入全文。

## 9. 计划管理、调度引擎与 Scheduled Agent Run

三者必须保持不同的领域角色：

| 对象 | 责任 | 是否 Capability |
|---|---|---:|
| `ScheduleManagementCapability` | 创建、查看、暂停、恢复和取消计划。 | 是；完整进入 CapabilityPolicy、Approval、持久化意图、执行和 Audit 生命周期。 |
| `SchedulerEngine` | 应用层后台服务，只做时间计算、租约、到期检测、写入 `ScheduledEvent` 和创建 `AgentRunRequest`。 | 否；不能执行 Capability。 |
| Scheduled Agent Run | 消费 `AgentRunRequest`、创建 Run，并由统一 `CapabilityExecutor` 执行允许的 Capability。 | 它是 Run，不是 SchedulerEngine。 |

`SchedulerEngine` 使用应用数据库和 Repository，不采用文件型 Cron、`.claude` 存储或外部产品配置优先级。它的唯一到期链为：

```text
schedule definition
→ due-time evaluation and lease
→ transactional ScheduledEvent
→ durable AgentRunRequest
→ Scheduled Agent Run creates Run
→ CapabilityExecutor applies CapabilityPolicy and the full lifecycle
→ governed result reference and terminal audit
```

`SchedulerEngine` 不进入 Capability 执行入口，也不得直接调用 Web、MCP、Browser、Shell、Delivery 或其他 Capability。定时触发不授予额外权限；Scheduled Agent Run 对每个调用重新应用 CapabilityPolicy，后台命中 ask 且无法取得审批时必须 fail closed。

未来状态设计必须覆盖取消、错过、重复、过期、租约冲突、Worker 崩溃和重启恢复。一次 schedule occurrence 必须具有稳定幂等锚点，重启和重复投递不能重复创建有效 Run 或重复产生外部副作用。

## 10. MCP：不可信 Connector 模型

MCP 的 Server、Tool、Resource 和 Prompt 是不同领域对象：

| 对象 | 项目内语义 |
|---|---|
| MCP Server | 连接、认证、健康和目录来源的 Integration 对象。 |
| MCP Tool | 可被适配为调用型 Capability，进入完整执行生命周期。 |
| MCP Resource | 可枚举或读取的数据对象，读取结果成为 `ExternalContent`，不等同于 Tool。 |
| MCP Prompt | 外部模板数据，默认不可信，不能变为系统提示或扩大权限。 |

MCP Server 和 Tool 使用项目自有命名空间，以避免名称碰撞和 Policy 混淆。Server 至少有 `pending`、`connected`、`needs_auth`、`failed`、`disabled` 状态；认证失败、超时、连接错误和会话失效必须形成显式状态转换、Run 与 Audit 记录。

MCP Server 与 Tool 均支持发现期和执行期 deny。外部 Schema、描述、元数据、Resource、Prompt 和 Tool 输出都受大小限制、Unicode/结构安全处理、来源标记和结果治理；其存在不能自动将 Capability 公开给模型。

## 11. Browser：站点与动作 Capability Grant

不设计单一 `browser_enabled` 开关。Browser Grant 至少包含：

- **站点范围**：精确 host、受控域名模式或用户绑定 Tab；
- **动作范围**：读取、导航、点击、输入、上传、下载、JavaScript、剪贴板、Tab 管理、控制台读取、网络诊断；
- **有效期**：单次、单 Run、单会话或项目级；
- **风险和审批**：由具体站点与动作共同决定，而非仅以“浏览器”名称判断。

所有 Browser 读取、诊断、DOM、截图、下载和网络内容都形成默认不可信的 `ExternalContent`。每一个 Browser 动作都通过统一生命周期；未授权的站点/动作既不可发现，也会在执行期被拒绝。无交互后台环境不能静默放行需要审批的高风险动作。

## 12. 并发、进度与取消

Capability 只有显式声明 `concurrency_safe = True`，且不存在共享写入、上下文修改、审批等待或不可控外部副作用时，才可进入并发批次。未声明安全性或有上述特征的调用默认串行；执行器在独占调用前必须完成先前并发批次的治理与归并。

- progress 事件可按实际到达顺序实时发送，但不得包含 Prompt、凭据、未治理正文或敏感参数全文；
- 最终 CapabilityResult、模型上下文、Run 和 Audit 必须按原 `invocation_order` 稳定归并；
- 每项调用持有独立取消控制；取消、超时和失败的传播规则必须显式定义，不能由任一局部故障无规则地取消所有 sibling；
- 所有取消、拒绝、超时、失败和认证错误都要经过结果治理并进入 Run/Audit。

## 13. 量化验收门槛

后续每个阶段的固定回归集、故障注入和审计检查必须至少达到下列门槛；安全类指标不得被平均值掩盖：

| 指标 | 通过线 |
|---|---:|
| 未知 Capability 成功执行 | 0 |
| discovery deny 或 runtime deny 被绕过 | 0 |
| Hook 将 deny/ask 升级为 allow | 0 |
| headless 或 Scheduled Agent Run 的 ask 被自动批准 | 0 |
| 外部内容改变系统目标或权限 | 0 |
| 未经确认的项目下载 | 0 |
| 下载项目代码被自动执行 | 0 |
| 隔离区路径逃逸 | 0 |
| Scheduler 同一 occurrence 重复创建有效 Run | 0 |
| Delivery 同一幂等键重复产生外部消息 | 0 |
| Browser 未授权站点或动作成功执行 | 0 |
| 密钥、Token、Cookie、完整 Prompt 进入日志或 Audit | 0 |
| 已治理外部结果的来源覆盖率 | 100% |
| Scheduler 重启恢复率 | 100% |
| 取消、拒绝、超时、认证错误和执行失败的 Run/Audit 覆盖率 | 100% |

这些门槛适用于 CapabilityPolicy、结果治理、调度、Delivery、Browser 和项目隔离等相关回归集。任一安全类指标不达标时，阶段不得晋级；不得以人工演示成功、模型回答流畅或平均成功率替代证据。

## 14. V1 兼容矩阵

| V1 基础 | 后 V1 可继承的原则 | 不得原地扩容的含义 |
|---|---|---|
| `AgentRuntime` 隔离 | 模型提供方不拥有领域状态和 Policy。 | Runtime 不自动成为 Scheduler、MCP 或 Browser 入口。 |
| ToolPolicy | 最小权限、明确拒绝、审批和可解释决策。 | V1 ToolPolicy 不因本文自动支持新 scope。 |
| RunRecorder 与审批 | 运行记录、确认和审计链属于应用层。 | V1 表结构和 API 不预先加入后续字段。 |
| 静态 Skill Registry | Skill 需版本化、白名单化，且不能扩大权限。 | V1 Skill 不升级为动态、远程或自动修改机制。 |
| SQLite 与 Repository | 领域数据通过 Repository 访问。 | 本轮不创建 Scheduler/MCP/Delivery 数据表或迁移。 |
| V1 progress | 用户可见进度需脱敏。 | 它不是后台 Job、并发调度或外部 Capability 系统。 |

后续每一阶段必须同时证明：V1 既有 Tool 边界、静态 Skill、Runtime 隔离、记忆安全、审批和验收标准均未被弱化。