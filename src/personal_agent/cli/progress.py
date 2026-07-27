"""Interactive, secret-free rendering for application progress events."""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager

from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, TimeElapsedColumn

from personal_agent.domain.enums import ProgressStage, RiskLevel
from personal_agent.domain.models import ProgressEvent
from personal_agent.domain.ports import ProgressReporter

ProgressFactory = Callable[[], AbstractContextManager[ProgressReporter]]


def progress_description(event: ProgressEvent) -> str:
    """Map provider-neutral stages to concise CLI text."""
    if event.stage is ProgressStage.PREPARING_CONTEXT:
        return "准备上下文"
    if event.stage is ProgressStage.CALLING_MODEL:
        return "调用模型"
    if event.stage is ProgressStage.EXECUTING_TOOL:
        category = (
            "执行只读工具"
            if event.tool_risk is RiskLevel.READ_ONLY
            else "执行受控工具"
        )
        return f"{category}：{event.tool_name or 'unknown'}"
    if event.stage is ProgressStage.SAVING_RESULT:
        return "保存结果"
    return "已完成"


@contextmanager
def rich_progress_session() -> Iterator[ProgressReporter]:
    """Yield a reporter backed by an interactive spinner and elapsed timer."""
    console = Console(stderr=True)
    progress = Progress(
        SpinnerColumn(),
        TextColumn("{task.description}"),
        TimeElapsedColumn(),
        console=console,
        transient=True,
        disable=not console.is_terminal,
    )
    with progress:
        task_id = progress.add_task("准备上下文", total=None)

        def report(event: ProgressEvent) -> None:
            progress.update(task_id, description=progress_description(event))

        yield report
