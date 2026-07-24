"""FastAPI dependencies for application access and bearer authentication."""

import hmac
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from personal_agent.bootstrap import Application
from personal_agent.domain.errors import ErrorCode

_bearer = HTTPBearer(auto_error=False)


def get_application(request: Request) -> Application:
    application = getattr(request.app.state, "application", None)
    if not isinstance(application, Application):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": ErrorCode.RUNTIME_UNAVAILABLE.value, "message": "not ready"},
        )
    return application


def require_bearer(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    application = get_application(request)
    configured = application.settings.api_token
    supplied = credentials.credentials if credentials is not None else ""
    if configured is None or not hmac.compare_digest(configured.get_secret_value(), supplied):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": ErrorCode.UNAUTHORIZED.value, "message": "unauthorized"},
            headers={"WWW-Authenticate": "Bearer"},
        )
