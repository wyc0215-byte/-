"""Default-deny V1 tool policy and deterministic exposure rules."""

from personal_agent.application.memory_service import has_explicit_memory_intent
from personal_agent.domain.enums import PolicyDecision, RiskLevel

_TOOL_RISKS = {
    "current_time": RiskLevel.READ_ONLY,
    "list_directory": RiskLevel.READ_ONLY,
    "read_text_file": RiskLevel.READ_ONLY,
    "remember_fact": RiskLevel.REVERSIBLE_WRITE,
    "request_forget_fact": RiskLevel.DESTRUCTIVE,
}


class ToolPolicy:
    def decide(self, tool_name: str, user_content: str) -> PolicyDecision:
        if tool_name not in _TOOL_RISKS:
            return PolicyDecision.DENY
        if tool_name == "remember_fact" and not has_explicit_memory_intent(user_content):
            return PolicyDecision.DENY
        return PolicyDecision.ALLOW

    def risk_for(self, tool_name: str) -> RiskLevel | None:
        return _TOOL_RISKS.get(tool_name)

    def relevant_tools(self, user_content: str) -> tuple[str, ...]:
        normalized = user_content.casefold()
        if any(marker in normalized for marker in ("遗忘", "忘记", "forget")):
            return ("request_forget_fact",)
        if has_explicit_memory_intent(user_content):
            return ("remember_fact",)
        if any(marker in normalized for marker in ("当前时间", "几点", "日期", "时区", "time")):
            return ("current_time",)
        if any(marker in normalized for marker in ("列出目录", "目录列表", "list directory")):
            return ("list_directory",)
        if any(
            marker in normalized
            for marker in ("读取", "读文件", "文件内容", "read file", "path")
        ):
            return ("list_directory", "read_text_file")
        return ()
