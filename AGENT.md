# Personal Agent Development Instructions

## Required reading

开始开发前必须完整阅读：

1. `personal-agent-development-roadmap.md`
2. `personal-agent-v1-development-guide.md`

## Current scope

- 当前只开发 V1。
- 不提前实现 V2～V5。
- 这是独立 Python 项目，不依赖 city-aios。
- 使用 Python 3.12 和 pip + venv。
- Claude Agent SDK 必须封装在 AgentRuntime 后。
- 按 V1 指导文件中的 Task 顺序开发。
- 每项功能先写测试，再写实现。
- 未通过当前 Task 的测试，不得进入下一个 Task。
- 不向模型开放 Shell、任意写文件或任意网络访问。
- 不得把 API Key 写入源码、日志、数据库或测试数据。

## Source of truth

如果文件之间存在冲突，优先级为：

1. 用户当前明确指令
2. `personal-agent-v1-development-guide.md`
3. `personal-agent-development-roadmap.md`
4. 其他说明文件