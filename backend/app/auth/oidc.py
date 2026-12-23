import hmac
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Annotated
from urllib.parse import urlsplit

import httpx
from authlib.integrations.httpx_client import AsyncOAuth2Client
from authlib.jose import JsonWebToken
from authlib.jose.errors import JoseError
from authlib.oauth2.rfc6749 import OAuth2Error
from authlib.oidc.core import CodeIDToken
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from joserfc.errors import JoseError as ClaimValidationError
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.router import (
    SESSION_COOKIE,
    SESSION_DURATION,
    _cookie_secure,
    _set_session_cookie,
    get_current_user,
    require_admin,
    require_csrf,
)
from app.auth.security import hash_session_token, new_session_token
from app.database import get_db
from app.models import AuthSession, OIDCFlow, OIDCIdentity, OIDCSettings, User

router = APIRouter(prefix="/api/auth/oidc", tags=["authentication"])
FLOW_COOKIE = "powerdeck_oidc"
FLOW_SECONDS = 600


@dataclass(frozen=True)
class OIDCConfig:
    issuer: str
    client_id: str
    client_secret: str
    redirect_uri: str


class OIDCSettingsRequest(BaseModel):
    issuer: str = Field(min_length=1, max_length=512)
    client_id: str = Field(min_length=1, max_length=512)
    client_secret: str = Field(min_length=1, max_length=4096)
    redirect_uri: str = Field(min_length=1, max_length=2048)


def _https_url(value: str) -> bool:
    parts = urlsplit(value)
    return (
        parts.scheme == "https" and bool(parts.hostname)
        and not parts.username and not parts.password and not parts.fragment
    )


def _environment_config() -> tuple[str, str, str, str]:
    return tuple(os.environ.get(key, "") for key in (
        "OIDC_ISSUER", "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET", "OIDC_REDIRECT_URI"
    ))


def _validate_config(config: OIDCConfig) -> None:
    issuer, client_id, secret, redirect = config.issuer, config.client_id, config.client_secret, config.redirect_uri
    try:
        parts = urlsplit(redirect)
        issuer_parts = urlsplit(issuer)
        local_http = parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1", "::1")
        valid = (
            all((issuer, client_id, secret, redirect))
            and _https_url(issuer)
            and not issuer_parts.query
            and len(issuer) <= 512
            and (_https_url(redirect) or local_http)
            and not parts.username
            and not parts.password
            and parts.path == "/api/auth/oidc/callback"
            and not parts.query
            and not parts.fragment
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("OIDC configuration is incomplete or invalid")


def _encryption() -> Fernet:
    try:
        return Fernet(os.environ.get("OIDC_ENCRYPTION_KEY", "").encode("ascii"))
    except (ValueError, UnicodeError) as exc:
        raise HTTPException(503, "OIDC encryption key is missing or invalid") from exc


def get_config(db: Session) -> OIDCConfig | None:
    values = _environment_config()
    if any(values):
        config = OIDCConfig(*values)
    else:
        settings = db.get(OIDCSettings, 1)
        if settings is None:
            return None
        try:
            secret = _encryption().decrypt(settings.client_secret_encrypted.encode("ascii")).decode("utf-8")
        except (InvalidToken, UnicodeError) as exc:
            raise HTTPException(503, "Unable to decrypt OIDC configuration") from exc
        config = OIDCConfig(settings.issuer, settings.client_id, secret, settings.redirect_uri)
    try:
        _validate_config(config)
    except ValueError as exc:
        raise HTTPException(503, "OIDC configuration is incomplete or invalid") from exc
    return config


@router.get("/settings")
def read_settings(
    _: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    if any(_environment_config()):
        return {"source": "environment"}
    settings = db.get(OIDCSettings, 1)
    if settings is None:
        return {"source": "none"}
    return {
        "source": "database", "issuer": settings.issuer,
        "client_id": settings.client_id, "redirect_uri": settings.redirect_uri,
    }


@router.put("/settings", status_code=204, dependencies=[Depends(require_csrf)])
def save_settings(
    payload: OIDCSettingsRequest,
    _: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    if any(_environment_config()):
        raise HTTPException(409, "OIDC is managed by the environment")
    config = OIDCConfig(payload.issuer, payload.client_id, payload.client_secret, payload.redirect_uri)
    try:
        _validate_config(config)
    except ValueError as exc:
        raise HTTPException(422, "OIDC configuration is incomplete or invalid") from exc
    encrypted = _encryption().encrypt(payload.client_secret.encode("utf-8")).decode("ascii")
    settings = db.get(OIDCSettings, 1)
    if settings is None:
        settings = OIDCSettings(id=1)
        db.add(settings)
    settings.issuer = payload.issuer
    settings.client_id = payload.client_id
    settings.client_secret_encrypted = encrypted
    settings.redirect_uri = payload.redirect_uri
    db.execute(delete(OIDCFlow))
    db.commit()
    return Response(status_code=204)


@router.delete("/settings", status_code=204, dependencies=[Depends(require_csrf)])
def delete_settings(
    _: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    if any(_environment_config()):
        raise HTTPException(409, "OIDC is managed by the environment")
    db.execute(delete(OIDCFlow))
    db.execute(delete(OIDCSettings).where(OIDCSettings.id == 1))
    db.commit()
    return Response(status_code=204)


async def discovery(config: OIDCConfig) -> dict:
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
        response = await client.get(f"{config.issuer.rstrip('/')}/.well-known/openid-configuration")
        response.raise_for_status()
        metadata = response.json()
    if (
        not isinstance(metadata, dict)
        or metadata.get("issuer") != config.issuer
        or not all(
            isinstance(metadata.get(key), str) and _https_url(metadata[key])
            for key in ("authorization_endpoint", "token_endpoint", "jwks_uri")
        )
        or "RS256" not in metadata.get("id_token_signing_alg_values_supported", [])
        or "S256" not in metadata.get("code_challenge_methods_supported", [])
    ):
        raise ValueError("Invalid OIDC provider metadata")
    return metadata


async def exchange(config: OIDCConfig, code: str, verifier: str, nonce: str) -> str:
    metadata = await discovery(config)
    async with AsyncOAuth2Client(
        config.client_id,
        config.client_secret,
        redirect_uri=config.redirect_uri,
        code_challenge_method="S256",
        timeout=10.0,
        follow_redirects=False,
    ) as client:
        token = await client.fetch_token(
            metadata["token_endpoint"],
            code=code,
            code_verifier=verifier,
        )
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
        response = await client.get(metadata["jwks_uri"])
        response.raise_for_status()
        keys = response.json()
    id_token = token.get("id_token")
    if not isinstance(id_token, str) or len(id_token) > 16384:
        raise ValueError("Invalid ID token")
    claims = JsonWebToken(["RS256"]).decode(
        id_token,
        keys,
        claims_cls=CodeIDToken,
        claims_options={"iss": {"essential": True, "value": config.issuer}},
        claims_params={
            "nonce": nonce,
            "client_id": config.client_id,
            "access_token": token.get("access_token"),
        },
    )
    claims.validate(leeway=30)
    subject = claims.get("sub")
    if not isinstance(subject, str) or not subject or len(subject) > 255 or not subject.isascii():
        raise ValueError("Invalid OIDC subject")
    return subject


@router.get("/status")
def oidc_status(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> dict[str, bool]:
    config = get_config(db)
    if config is None:
        return {"enabled": False, "linked": False}
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return {"enabled": True, "linked": False}
    try:
        user = get_current_user(request, db)
    except HTTPException as exc:
        if exc.status_code != 401:
            raise
        return {"enabled": True, "linked": False}
    linked = db.scalar(
        select(OIDCIdentity.id).where(OIDCIdentity.user_id == user.id, OIDCIdentity.issuer == config.issuer)
    )
    return {"enabled": True, "linked": linked is not None}


@router.post("/start", dependencies=[Depends(require_csrf)])
async def start(
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    link: bool = False,
) -> dict[str, str]:
    config = get_config(db)
    if config is None:
        raise HTTPException(404, "OIDC is not configured")
    session_hash = None
    if link:
        get_current_user(request, db)
        session_hash = hash_session_token(request.cookies[SESSION_COOKIE])
    try:
        metadata = await discovery(config)
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, "Unable to initialize OIDC provider") from exc

    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    async with AsyncOAuth2Client(
        config.client_id,
        config.client_secret,
        redirect_uri=config.redirect_uri,
        scope="openid",
        code_challenge_method="S256",
    ) as client:
        url, _ = client.create_authorization_url(
            metadata["authorization_endpoint"], state=state, nonce=nonce, code_verifier=verifier
        )
    now = datetime.now(timezone.utc)
    db.execute(delete(OIDCFlow).where(OIDCFlow.expires_at <= now))
    db.add(OIDCFlow(
        state_hash=hash_session_token(state),
        verifier=verifier,
        nonce=nonce,
        session_hash=session_hash,
        expires_at=now + timedelta(seconds=FLOW_SECONDS),
    ))
    db.commit()
    response.set_cookie(
        FLOW_COOKIE, state, max_age=FLOW_SECONDS, httponly=True,
        secure=_cookie_secure(), samesite="lax", path="/api/auth/oidc",
    )
    return {"authorization_url": url}


@router.get("/callback")
async def callback(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    state: str = "",
    code: str = "",
) -> Response:
    config = get_config(db)
    if config is None:
        raise HTTPException(404, "OIDC is not configured")
    cookie = request.cookies.get(FLOW_COOKIE, "")
    if not state.isascii() or not cookie.isascii() or not state or not hmac.compare_digest(state, cookie):
        raise HTTPException(400, "Invalid OIDC state")
    result = db.execute(
        delete(OIDCFlow)
        .where(OIDCFlow.state_hash == hash_session_token(state), OIDCFlow.expires_at > datetime.now(timezone.utc))
        .returning(OIDCFlow.verifier, OIDCFlow.nonce, OIDCFlow.session_hash)
    ).one_or_none()
    db.commit()
    if result is None or not code or len(code) > 4096:
        raise HTTPException(400, "OIDC flow expired or was already used")
    try:
        subject = await exchange(config, code, result.verifier, result.nonce)
    except (httpx.HTTPError, OAuth2Error, JoseError, ClaimValidationError, ValueError, KeyError) as exc:
        raise HTTPException(502, "OIDC authentication failed") from exc

    identity = db.scalar(select(OIDCIdentity).where(
        OIDCIdentity.issuer == config.issuer, OIDCIdentity.subject == subject
    ))
    if result.session_hash:
        session = db.get(AuthSession, result.session_hash)
        now = datetime.now(timezone.utc)
        expires = session.expires_at if session else None
        if expires and expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if not session or not expires or expires <= now or not session.user.is_active:
            raise HTTPException(401, "The linking session has expired")
        if identity and identity.user_id != session.user_id:
            raise HTTPException(409, "OIDC identity is already linked to another account")
        if not identity:
            db.add(OIDCIdentity(issuer=config.issuer, subject=subject, user_id=session.user_id))
        destination = "/#settings"
    else:
        if identity:
            user = db.get(User, identity.user_id)
            if not user or not user.is_active:
                raise HTTPException(403, "Account is disabled")
        else:
            user = User(username=f"oidc-{secrets.token_hex(12)}", password_hash=None, role="viewer")
            db.add(user)
            db.flush()
            db.add(OIDCIdentity(issuer=config.issuer, subject=subject, user_id=user.id))
        raw_token = new_session_token()
        now = datetime.now(timezone.utc)
        db.add(AuthSession(
            token_hash=hash_session_token(raw_token), user_id=user.id,
            created_at=now, expires_at=now + SESSION_DURATION,
        ))
        destination = "/"
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "OIDC identity is already linked") from exc
    response = RedirectResponse(destination, status_code=303)
    response.delete_cookie(FLOW_COOKIE, path="/api/auth/oidc", secure=_cookie_secure(), httponly=True, samesite="lax")
    if not result.session_hash:
        _set_session_cookie(response, raw_token)
    return response


@router.delete("/link", status_code=204, dependencies=[Depends(require_csrf)])
def unlink(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    config = get_config(db)
    if config is None:
        raise HTTPException(404, "OIDC is not configured")
    if not user.password_hash:
        raise HTTPException(409, "Cannot unlink the only sign-in method")
    db.execute(delete(OIDCIdentity).where(
        OIDCIdentity.user_id == user.id, OIDCIdentity.issuer == config.issuer
    ))
    db.commit()
    return Response(status_code=204)
