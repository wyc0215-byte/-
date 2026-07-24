"""Deterministic runtime for unit and integration tests."""

from personal_agent.domain.models import RuntimeRequest, RuntimeResult


class FakeAgentRuntime:
    def __init__(self, result: RuntimeResult) -> None:
        self._result = result
        self.requests: list[RuntimeRequest] = []

    async def run(self, request: RuntimeRequest) -> RuntimeResult:
        self.requests.append(request)
        return self._result
