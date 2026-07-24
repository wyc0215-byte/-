"""Deterministic Direct/ReAct router for V1."""

from personal_agent.application.memory_service import has_explicit_memory_intent
from personal_agent.domain.enums import ExecutionMode
from personal_agent.domain.models import RouteDecision


class RequestRouter:
    def route(self, content: str) -> RouteDecision:
        normalized = content.casefold()
        if (
            any(marker in normalized for marker in ("工作目录", "工作区", "workspace"))
            and any(marker in normalized for marker in ("总结", "摘要", "summary"))
        ):
            return RouteDecision(ExecutionMode.REACT, "workspace_summary")
        if has_explicit_memory_intent(content) or any(
            marker in normalized for marker in ("遗忘", "忘记", "forget")
        ):
            return RouteDecision(ExecutionMode.REACT)
        if any(
            marker in normalized
            for marker in (
                "文件",
                "目录",
                "路径",
                "读取",
                "read file",
                "list directory",
                "path",
            )
        ):
            return RouteDecision(ExecutionMode.REACT)
        if any(
            marker in normalized
            for marker in ("当前时间", "几点", "日期", "时区", "time", "date")
        ):
            return RouteDecision(ExecutionMode.REACT)
        return RouteDecision(ExecutionMode.DIRECT)
