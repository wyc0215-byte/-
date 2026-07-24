"""Current-time tool."""

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from personal_agent.domain.errors import DomainError, ErrorCode


async def current_time(timezone: str = "UTC") -> dict[str, str]:
    try:
        zone = ZoneInfo(timezone)
    except ZoneInfoNotFoundError as error:
        raise DomainError(ErrorCode.INVALID_INPUT, "unknown timezone") from error
    value = datetime.now(zone)
    return {"iso": value.isoformat(), "timezone": timezone}
