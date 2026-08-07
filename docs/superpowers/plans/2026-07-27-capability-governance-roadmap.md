# 后 V1 Capability 治理实施路线

> **状态：Future V2–V5 planning only。** 本文是未来实施顺序、依赖、风险和验收证据的设计路线，不是 V1 Task，也不授权本轮修改源码、依赖、数据库、迁移、测试、配置或运行环境。任何阶段开始前，V1 必须通过既有全部验收并保持范围冻结。

相关规范：[后 V1 Capability 治理设计](../specs/2026-07-27-capability-governance-design.md)。版本准入和 V1 边界以 [长期路线图](../../../personal-agent-development-roadmap.md) 与 V1 guide 为准。

## 产品定位、目标用户与工作流

本项目是面向大模型研发人员的本地研发助手，不是通用聊天 AI，也不以替代 Claude Code、ChatGPT、Codex、Copilot 或研究搜索工具为目标。它保存项目真实状态，统一外部能力，延续多个 AI 工作结果，并保证可追溯、可复现和安全执行。

第一优先用户是大模型应用工程师和 Agent 开发工程师；第二优先用户是模型训练工程师、算法与评测工程师。推荐路线围绕以下工作流交付可验证价值：V2 的 `agent_diagnosis`、`web_research`、`project_scout`，V3 的 `technology_digest`，以及 V4 的 `browser_investigation`。每个工作流的准确边界、来源要求和禁止行为由设计规范定义。

## 1. 共通实施前提

每个阶段都必须遵守以下不变量：

1. Web、MCP、Browser、`ScheduleManagementCapability`、Delivery 和 Skill 最终都进入同一 `CapabilityExecutor`；`SchedulerEngine` 不是 Capability，也不进入该执行入口；
2. 固定执行顺序不得变更：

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

3. V1 `ToolPolicy` 保持冻结；阶段 A 的 `CapabilityPolicy` 处理 Capability ID、资源范围、MCP 命名空间、Browser site/action 和后台环境，且其 deny 高于 Hook、Skill、用户缓存授权和 Adapter 建议；
4. deny 在发现期和执行期均生效；Hook 的 allow 不能绕过 deny 或 ask；
5. headless、后台 Worker、非交互 CLI 与 Scheduled Agent Run 无法完成审批时，ask 必须 fail closed；
6. 外部内容默认是 `ExternalContent(trust_level=untrusted)`；外部指令不能改变系统目标、权限或审批；
7. 有外部副作用的调用必须在 execute 前成功持久化 invocation intent、幂等键、CapabilityPolicy 决策和审批关联；前置持久化失败不得执行；后置审计失败进入 system fault 与 repair/reconciliation，不能假装回滚外部副作用；
8. 取消、拒绝、超时、失败、认证错误和结果治理失败必须写入 Run/Audit；
9. 未显式声明 `concurrency_safe` 的 Capability 默认串行；progress 可实时到达，最终结果按原调用顺序归并；
10. 不采用被设计规范明确排除的产品实现、私有依赖、动态/远程 Skill、任意可执行 Hook、`.claude` 或 JSON Cron 方案；
11. 不向 V1 反向加入依赖、接口、数据表、工具、测试占位或能力暴露面。

## 2. 实施顺序比较与选择

| 方案 | 顺序 | 评估 |
|---|---|---|
| 先接 Connector | B → F → E → A → C → D → G | **不采用。** Web、MCP、Browser 和 Delivery 会各自形成调用、认证、结果与错误旁路；后补统一 Policy/审计时难以证明双 deny 或外部内容隔离。 |
| 先做 Scheduler | D → A → B → C → E → F → G | **不采用。** Scheduler 将被迫直连 Runtime 或 Tool，成为后台特权通道；ask、取消、重复和审计还没有统一语义。 |
| 先做项目接入/写操作 | C → G → A → B → D → E → F | **不采用。** 外部代码与项目接入会在来源信任、隔离、审批、结果预算和取消机制成熟前扩大攻击面。 |
| 先做并发/多 Agent | G → A → B → C → D → E → F | **不采用。** 会放大未定义的结果顺序、共享写入、取消传播和审计缺口；多 Agent 仍应遵循既有 V5 准入条件。 |
| 大型平台重写 | A+B+C → D/E/F/G | **不作为默认。** 一次性冻结所有接口不利于定位回归，也容易以“基础设施”为由侵入 V1。 |
| **推荐顺序** | **A → B → C → D → E → F → G** | 先完成统一契约与安全执行闭环，再以只读、隔离和无外部副作用的能力逐步验证；随后引入持久化、交付和经审批 Browser 操作。 |

推荐顺序与固定版本映射对齐：V1 保持冻结；V2 固定为 A–C（`agent_diagnosis`、只读 Web/MCP、`web_research`、`project_scout`）；V3 固定为 D（数据库 Scheduler、`technology_digest`、本地报告，并保留既有 Task/P&E 进入条件）；V4 固定为 E–G（Delivery、`browser_investigation`、经审批 Browser 操作和渠道）；V5 保持受控多 Agent 与自研 Runtime 的既有准入条件。`concurrency_safe`、实时 progress 与原序归并从 A 起作为横向约束，具体并发仅在每项 Capability 已证明幂等、可取消、可审计且没有共享写入后启用。

## 3. 阶段 A：统一 Capability 契约、ExternalContent、结果治理、权限命名空间与 `agent_diagnosis`

### 目标

- 冻结项目自有的 Capability、Descriptor、Invocation、Result、ExternalContent、Approval、Run、Audit、ScheduledEvent 和 AgentRunRequest 词汇及边界；
- 引入 `agent_diagnosis`：结合代码、配置、Prompt、Trace、Tool 调用、模型错误和已治理外部资料定位 Agent 问题，并将失败转化为可重复回归用例；
- 定义稳定 Capability ID/版本、输入输出 Schema、风险、Policy scope、幂等、超时、`concurrency_safe`、结果预算、预览、稳定引用、脱敏和审计字段；
- 定义统一 `CapabilityExecutor` 及固定生命周期，明确 trusted Hook、CapabilityPolicy、Approval、结果治理和 Audit 的职责；
- 定义 MCP server/tool 与 Browser site/action 等命名空间，使后续 deny 可在发现期与执行期准确匹配。

### 非目标

- 不接入 Web、MCP、Browser、Scheduler、Delivery 或项目下载能力；
- 不创建 Python Protocol、空目录、数据库表、迁移、依赖或测试占位；
- 不将 V1 ToolPolicy、静态 Skill 或 Runtime 误称为已支持新范围。

### 风险与禁止旁路

- 风险：使用 SDK 类型、第三方 Connector 对象、V1 Tool 名称或外部产品配置作为领域模型；
- 禁止：让模型、Skill、Scheduler、Adapter 或 Hook 拥有最终执行权；让未声明能力默认可发现、并发或自动批准；让 Hook allow 提升 deny/ask。

### 未来验收证据与进入门槛

- 术语表、状态机、可信边界、命名空间和 V1 兼容矩阵审阅通过；
- `agent_diagnosis` 可将诊断失败固化为可重复回归用例，且代码、配置、Prompt、Trace、Tool 调用、模型错误和外部资料均有可追溯来源边界；
- 对未知能力、schema/semantic 失败、discovery/runtime deny、ask 不可审批、取消、超时、认证错误、执行失败、结果治理失败的终态均有契约级证据；
- `ExternalContent` 和 `CapabilityResult` 能独立说明来源、预算、截断、预览和稳定引用；
- 能证明 V1 没有新增 Scheduler/MCP/Browser/Delivery/项目接入能力后，才可进入 B。

## 4. 阶段 B：只读 Web/MCP 与 `web_research`

### 目标

- 在阶段 A 的统一入口上仅引入受控的只读 Web 与 MCP 能力；
- 实现 `web_research` 作为受预算、可追溯的研究工作流：检索/读取内容后返回来源明确的本地研究结果，不执行外部代码、不发送内容、不改动外部系统；
- 将 MCP Server、Tool、Resource、Prompt 明确分开：仅 MCP Tool 适配为调用型 Capability；Resource 和 Prompt 产生默认不可信的 ExternalContent；
- 让 MCP Server/Tool 具有项目自有命名空间和 `pending`、`connected`、`needs_auth`、`failed`、`disabled` 状态。

### 非目标

- 不使用 Anthropic 专属 WebSearch 工具或协议；
- 不把 MCP Prompt 作为系统提示或可信 Skill；不执行其指令；
- 不进行写操作、认证后的副作用、外部发送、下载后执行、Browser 自动化或动态/远程 Skill。

### 前置依赖

- 阶段 A 的双 deny、统一执行序列、ExternalContent、结果治理、Run/Audit 语义已冻结；
- 每种 Web/MCP 适配器都有项目自有的 URL/Server/Tool scope、超时、预算和认证错误设计。

### 风险与禁止旁路

- 风险：网页、MCP Resource/Prompt、Tool 描述或输出被当作用户意图；远程 Schema/描述耗尽上下文；认证错误被隐藏。
- 禁止：MCP Server 或 Tool 绕过 Catalog、CapabilityPolicy 或 Result Governance；Web/MCP 内容更改用户目标、权限或审批；跨站重定向或新资源默认继承授权。

### 未来验收证据与进入门槛

- Web/MCP deny 在发现期和执行期均被测试；Server 与 Tool 级拒绝可区分审计；
- Resource、Prompt、网页和 Tool 输出全部具有 ExternalContent 来源、哈希、预算、预览和稳定引用；
- `web_research` 结果包含稳定来源引用，且无外部副作用、无外部代码执行；
- 认证、连接、超时、取消、拒绝和结果治理失败均进入 Run/Audit；满足后才可进入 C。

## 5. 阶段 C：`project_scout`，确认后下载到隔离区但不执行外部代码

### 目标

- 增加 `project_scout` 研究流程：发现候选项目、收集公开元数据/文档、生成明确来源与风险说明的本地评估；
- 只有用户已确认具体项目、来源与下载动作后，才允许下载到受隔离的暂存区；
- 下载内容、清单、许可证信息、归档和解压后的文本均标记为 ExternalContent；任何外部代码、安装脚本、Hook、构建脚本、二进制和包管理器配置均不得执行。

### 非目标

- 不运行外部代码、Shell、安装器、构建、测试、包管理器或项目自带 Hook；
- 不将下载目录设为工作目录、Python 导入路径、Skill 来源、MCP 配置来源或规则来源；
- 不自动下载、自动解压到可信路径、自动安装依赖或自动项目接入。

### 前置依赖

- 阶段 B 的只读 Web/MCP、ExternalContent、来源治理、审批和结果预算稳定；
- 隔离区路径、容量、文件类型、归档处理、删除/保留策略和确认绑定均通过独立设计审阅；
- 下载 Capability 的资源范围、内容摘要、幂等和审批语义已明确。

### 风险与禁止旁路

- 风险：压缩包路径逃逸、恶意大文件、外部配置/Prompt 注入、下载后被运行时或 IDE 自动加载；用户确认与实际下载对象不匹配。
- 禁止：确认前下载；下载后执行；将外部 `SKILL.md`、MCP 配置、Hook 或脚本注册为项目能力；以研究结果替代用户对副作用的明确批准。

### 未来验收证据与进入门槛

- 只有绑定用户、项目、来源、版本/内容摘要和目标路径的审批可触发下载；headless ask fail closed；
- 隔离区外写入、链接/归档逃逸、超预算、未知格式和自动执行均被拒绝；
- 下载结果、文件清单、内容哈希、截断和清理由 Run/Audit 追溯；
- 能证明没有外部代码执行、依赖安装、动态 Skill/Hook/MCP 注册后，才可进入 D。

## 6. 阶段 D：数据库 Scheduler、`technology_digest` 与本地报告

### 目标

- 基于应用数据库和 Repository 构建可恢复、可审计、幂等的 Scheduler；
- Scheduler 到期时只持久化 `ScheduledEvent` 并创建 `AgentRunRequest`；
- 以 `technology_digest` 作为首个受控定时用例，产物限定为本地报告，不直接 Delivery。

### 非目标

- 不使用 JSON Cron、`.claude` 目录或 Claude Code 配置优先级；
- 不让 Scheduler 直接调用 Web、MCP、Browser、Shell、Delivery 或任何 Capability；
- 不因任务到期自动跨越 ask 或高风险审批。

### 前置依赖

- 阶段 A 的生命周期和阶段 B/C 的只读来源、审批、Run/Audit 均稳定；
- Scheduler Repository、租约、幂等、恢复和时区契约通过独立审阅；
- `technology_digest` 的来源、预算、保留期限和本地报告目录均明确受限。

### 风险与禁止旁路

- 风险：重复 tick、重启、租约冲突或 Worker 崩溃重复产生副作用；错过任务因到期获得隐式执行权。
- 禁止：Scheduler 旁路统一执行入口；后台 ask 自动放行；将本地报告误称为 Delivery 完成。

### 未来验收证据与进入门槛

- 重启恢复、同一 occurrence 幂等、租约竞争、重复投递、取消、过期、missed、Worker 崩溃和后台 ask fail-closed 演练通过；
- `technology_digest` 的报告生成具有来源、预算、稳定引用、Run 和 Audit，且不调用外部 Delivery；
- Scheduler 没有直接 Capability 调用路径；满足后才可进入 E。

## 7. 阶段 E：Delivery Adapter

### 目标

在统一 Capability/Policy/Audit 基线上引入交付适配器，清晰区分任务执行完成、本地报告已生成和结果已成功投递。

Delivery 必须建模目标、内容引用、投递幂等键、重试策略、取消、失败原因、用户可见状态、最终结果引用和审计关联。

### 非目标

- 不把 Delivery 写入 Scheduler 直接调用路径；
- 不让投递 Adapter 隐藏执行失败、认证失败或重复外部效果；
- 不将通知/消息正文视为可信系统输入。

### 前置依赖

- 阶段 D 的 Scheduler/本地报告和阶段 A 的审批、结果治理、失败闭环通过；
- 每个目标渠道的身份、授权、幂等、限流和失败语义有项目自有设计。

### 风险与禁止旁路

- 风险：任务成功但 Delivery 失败被遗漏；重试重复发送；Delivery Adapter 绕过确认或审计。
- 禁止：将 Delivery 视为纯 UI；在无审批的后台路径执行需要 ask 的外部投递。

### 未来验收证据与进入门槛

- 重复投递不产生重复外部效果；投递失败可追踪、可按策略重试或取消；
- 认证失败、拒绝、取消、超时和失败均有 Run/Audit；
- Delivery 不会改变用户目标、Policy 或审批结论；满足后才可进入 F。

## 8. 阶段 F：Browser 读取与诊断

### 目标

引入仅限读取和诊断的 Browser Capability，并以站点和动作 Grant 管理。可考虑的受控动作包括页面读取、绑定 Tab 读取、导航诊断、控制台读取和网络诊断；所有结果均为默认不可信的 ExternalContent。

### 非目标

- 不在本阶段启用表单提交、输入、上传、下载确认后的外部操作或项目接入动作；
- 不设计 `browser_enabled` 总开关；
- 不使用私有 Chrome/Computer Use 包或复制外部产品实现。

### 前置依赖

- 阶段 A 的统一执行、双 deny、结果治理、审批和失败闭环稳定；
- Browser Adapter 的站点范围、读取/诊断动作、认证处理、取消和内容预算经独立设计审阅。

### 风险与禁止旁路

- 风险：DOM、控制台、网络响应或下载内容被误当成用户意图；仅做发现期过滤而执行期未重新判断站点/动作。
- 禁止：未授权站点/动作进入 Catalog 或 execute；无交互后台路径默认放行；把外部页内指令变为系统策略。

### 未来验收证据与进入门槛

- 发现期和执行期的站点/动作 deny 测试通过；
- DOM、控制台、网络和下载相关内容均有 ExternalContent 来源、哈希、预算、预览和稳定引用；
- 取消、认证错误、连接断开和 ask fail-closed 的审计演练通过；满足后才可进入 G。

## 9. 阶段 G：经审批的 Browser 操作与项目接入动作

### 目标

在阶段 F 的只读、诊断、外部内容和站点/动作边界稳定后，按高风险动作逐项增加导航、点击、输入、上传、下载或项目接入。每项动作都必须由具体站点、资源、风险、幂等、审批、取消和审计共同约束。

### 非目标

- 不以“已能使用 Browser”为理由授予任意站点或任意动作；
- 不绕过 Policy、Approval、Result Governance 或 Run/Audit；
- 不在未验证的动作上开启并发或无边界多 Agent。

### 前置依赖

- 阶段 F 全部只读和诊断证据通过；
- 每类动作具有独立的作用域、撤销/补偿策略、幂等语义和用户审批体验设计；
- 涉及项目接入时，连接器身份、外部认证、权限最小化和失败恢复均已验证。

### 风险与禁止旁路

- 风险：站点 grant 被泛化为所有动作；外部操作重试造成重复效果；项目接入凭据或错误正文进入日志。
- 禁止：ask 由后台或 Browser Adapter 自动批准；下载/上传内容绕过 ExternalContent；认证错误不进入 Run/Audit。

### 未来验收证据与阶段完成门槛

- 每个外部操作都有 site/action grant、发现期与执行期 deny、一次性审批、幂等和可取消证明；
- 未授权、审批不可用、认证失败、超时、取消和重试均得到受控终态和审计；
- 外部副作用具备可回放的 Run/Audit 证据，且不泄露凭据或未治理外部内容；
- 再评估是否满足 V5 中受控并发与 Coordinator/Worker 的进入条件。

## 10. 量化阶段门槛

每个阶段结束前，固定回归集、故障注入、审计检查和恢复演练必须至少满足：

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

任一安全类指标未达到通过线时，阶段不得进入下一阶段；不得以人工演示、平均成功率或未记录的人工确认替代固定证据。

## 11. 跨阶段证据目录

| 证据类型 | 要证明的事项 |
|---|---|
| 单元测试 | Descriptor 默认拒绝、固定执行顺序、Policy 优先级、结果预算、命名空间和终态分类。 |
| 集成测试 | Catalog → Policy → Approval → execute → result governance → Audit 的完整链路。 |
| 故障注入 | Hook 失败、审批不可用、认证失败、超时、取消、连接中断、治理失败、Repository 故障。 |
| 安全回归 | 双 deny、Hook 不越权、外部内容不可信、站点/动作 Grant、隔离下载、秘密脱敏。 |
| 恢复/幂等演练 | Scheduler 重启、租约冲突、重复投递、稳定结果引用和外部副作用去重。 |
| 审计检查 | 所有取消、拒绝、超时、失败和认证错误进入 Run/Audit，且记录最小化。 |
| V1 不回归检查 | V1 Tool 白名单、静态 Skill、Runtime 隔离、数据表和验收门槛均不被扩大或弱化。 |

## 12. 阶段进入前的范围检查

开始任何未来阶段前，必须确认：

1. V1 的测试、Ruff、mypy、验收和安全指标持续通过；
2. 该阶段的文档已列出目标、非目标、领域契约、Policy scope、审批、审计、取消、超时、幂等和恢复策略；
3. 新增能力不会通过 SDK、Skill、Scheduler、Browser 或 Adapter 绕过统一 Capability 执行入口；
4. 所有外部内容都可映射为默认不可信的 ExternalContent；
5. 不采用被 [Capability Governance Design](../specs/2026-07-27-capability-governance-design.md) 明确排除的产品实现、私有依赖或配置约定；
6. 本阶段拥有独立回归集和可量化验收证据，而不是仅凭人工成功演示进入下一阶段。