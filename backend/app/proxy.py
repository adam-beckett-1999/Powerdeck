import ipaddress
import os
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette.types import ASGIApp, Receive, Scope, Send
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.auth.router import require_admin, require_csrf
from app.database import get_db
from app.models import ProxySettings, User

router = APIRouter(prefix="/api/settings/proxy", tags=["settings"])


def parse_trusted_proxies(value: str) -> list[str]:
    if not value.strip() or value.strip().lower() == "none":
        return []
    if len(value) > 2048:
        raise ValueError("Trusted proxy list is too long")
    try:
        addresses = [str(ipaddress.ip_address(part.strip())) for part in value.split(",")]
    except ValueError as exc:
        raise ValueError("Trusted proxies must be comma-separated IP addresses") from exc
    if len(addresses) > 64:
        raise ValueError("At most 64 trusted proxies are allowed")
    return list(dict.fromkeys(addresses))


def configured_proxies(db: Session) -> tuple[str, list[str]]:
    environment = os.environ.get("TRUSTED_PROXY_IPS", "").strip()
    if environment:
        return "environment", parse_trusted_proxies(environment)
    settings = db.get(ProxySettings, 1)
    return "database", parse_trusted_proxies(settings.trusted_proxies if settings else "")


class ForwardedHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        proxies = scope["app"].state.trusted_proxies
        await ProxyHeadersMiddleware(self.app, trusted_hosts=proxies)(scope, receive, send)


class ProxySettingsRequest(BaseModel):
    trusted_proxies: str = Field(max_length=2048)


@router.get("")
def read_settings(
    request: Request,
    _: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    source, configured = configured_proxies(db)
    return {
        "source": source,
        "configured": configured,
        "active": request.app.state.trusted_proxies,
    }


@router.put("", status_code=204, dependencies=[Depends(require_csrf)])
def save_settings(
    payload: ProxySettingsRequest,
    _: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    if os.environ.get("TRUSTED_PROXY_IPS", "").strip():
        raise HTTPException(409, "Trusted proxies are managed by the environment")
    try:
        proxies = parse_trusted_proxies(payload.trusted_proxies)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    settings = db.get(ProxySettings, 1)
    if settings is None:
        settings = ProxySettings(id=1)
        db.add(settings)
    settings.trusted_proxies = ",".join(proxies)
    db.commit()
    return Response(status_code=204)
