import os
import re
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.limiter import login_limiter
from app.auth.security import (
    PASSWORD_MAX_LENGTH,
    csrf_tokens_match,
    hash_password,
    hash_session_token,
    new_csrf_token,
    new_session_token,
    validate_password,
    verify_password,
)
from app.database import get_db
from app.models import AuthSession, User

router = APIRouter(prefix="/api/auth", tags=["authentication"])
SESSION_COOKIE = "powerdeck_session"
CSRF_COOKIE = "powerdeck_csrf"
SESSION_DURATION = timedelta(hours=12)
SESSION_MAX_AGE = int(SESSION_DURATION.total_seconds())
DUMMY_PASSWORD_HASH = hash_password("invalid-login-timing-placeholder")


class LoginRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(max_length=PASSWORD_MAX_LENGTH)


class UserCreateRequest(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=12, max_length=PASSWORD_MAX_LENGTH)

    @field_validator("username")
    @classmethod
    def normalize_username(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,63}", normalized):
            raise ValueError("Username must be 3-64 ASCII letters, numbers, '.', '_' or '-'")
        return normalized


class PasswordChangeRequest(BaseModel):
    current_password: str = Field(max_length=PASSWORD_MAX_LENGTH)
    new_password: str = Field(min_length=12, max_length=PASSWORD_MAX_LENGTH)


class PasswordResetRequest(BaseModel):
    new_password: str = Field(min_length=12, max_length=PASSWORD_MAX_LENGTH)


class UserResponse(BaseModel):
    id: int
    username: str
    role: str
    has_password: bool


class UserListResponse(UserResponse):
    is_active: bool


class AuthResponse(BaseModel):
    user: UserResponse
    csrf_token: str


def _cookie_secure() -> bool:
    value = os.environ.get("SESSION_COOKIE_SECURE", "true").lower()
    if value not in {"true", "false"}:
        raise RuntimeError("SESSION_COOKIE_SECURE must be 'true' or 'false'")
    return value == "true"


def _set_csrf_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        CSRF_COOKIE,
        token,
        max_age=SESSION_MAX_AGE,
        httponly=False,
        secure=_cookie_secure(),
        samesite="strict",
        path="/",
    )


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        secure=_cookie_secure(),
        samesite="strict",
        path="/",
    )


def require_csrf(request: Request) -> None:
    cookie_token = request.cookies.get(CSRF_COOKIE)
    header_token = request.headers.get("x-csrf-token")
    if not cookie_token or not header_token or not csrf_tokens_match(cookie_token, header_token):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid CSRF token")


def get_current_user(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> User:
    raw_token = request.cookies.get(SESSION_COOKIE)
    if not raw_token or not raw_token.isascii():
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")

    session = db.get(AuthSession, hash_session_token(raw_token))
    now = datetime.now(timezone.utc)
    if session is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    expires_at = session.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= now or not session.user.is_active:
        db.delete(session)
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    return session.user


def require_admin(user: Annotated[User, Depends(get_current_user)]) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator access required")
    return user


def _make_auth_response(user: User, response: Response) -> AuthResponse:
    csrf_token = new_csrf_token()
    _set_csrf_cookie(response, csrf_token)
    response.headers["Cache-Control"] = "no-store"
    return AuthResponse(
        user=UserResponse(id=user.id, username=user.username, role=user.role, has_password=user.password_hash is not None),
        csrf_token=csrf_token,
    )


@router.get("/csrf")
def csrf_token(response: Response) -> dict[str, str]:
    token = new_csrf_token()
    _set_csrf_cookie(response, token)
    response.headers["Cache-Control"] = "no-store"
    return {"csrf_token": token}


@router.post("/login", response_model=AuthResponse, dependencies=[Depends(require_csrf)])
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
) -> AuthResponse:
    client_key = request.client.host if request.client else "unknown"
    if not login_limiter.allow(client_key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Try again later.",
            headers={"Retry-After": "60"},
        )

    username = payload.username.strip().lower()
    user = db.scalar(select(User).where(User.username == username))
    password_hash = user.password_hash if user and user.password_hash else DUMMY_PASSWORD_HASH
    password_matches = verify_password(payload.password, password_hash)
    if user is None or not user.is_active or not user.password_hash or not password_matches:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid username or password")

    login_limiter.clear(client_key)
    raw_token = new_session_token()
    now = datetime.now(timezone.utc)
    db.execute(delete(AuthSession).where(AuthSession.expires_at <= now))
    db.add(
        AuthSession(
            token_hash=hash_session_token(raw_token),
            user_id=user.id,
            created_at=now,
            expires_at=now + SESSION_DURATION,
        )
    )
    db.commit()
    _set_session_cookie(response, raw_token)
    return _make_auth_response(user, response)


@router.get("/me", response_model=UserResponse)
def current_user(user: Annotated[User, Depends(get_current_user)]) -> UserResponse:
    return UserResponse(id=user.id, username=user.username, role=user.role, has_password=user.password_hash is not None)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_csrf)])
def logout(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    raw_token = request.cookies.get(SESSION_COOKIE)
    if raw_token and raw_token.isascii():
        session = db.get(AuthSession, hash_session_token(raw_token))
        if session is not None:
            db.delete(session)
            db.commit()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(SESSION_COOKIE, path="/", secure=_cookie_secure(), httponly=True, samesite="strict")
    response.delete_cookie(CSRF_COOKIE, path="/", secure=_cookie_secure(), samesite="strict")
    return response


@router.post(
    "/password",
    response_model=AuthResponse,
    dependencies=[Depends(require_csrf)],
)
def change_password(
    payload: PasswordChangeRequest,
    response: Response,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> AuthResponse:
    if not user.password_hash or not verify_password(payload.current_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Current password is incorrect",
        )
    try:
        validate_password(payload.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    if verify_password(payload.new_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="New password must differ from the current password",
        )

    user.password_hash = hash_password(payload.new_password)
    raw_token = new_session_token()
    now = datetime.now(timezone.utc)
    db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
    db.add(
        AuthSession(
            token_hash=hash_session_token(raw_token),
            user_id=user.id,
            created_at=now,
            expires_at=now + SESSION_DURATION,
        )
    )
    db.commit()
    _set_session_cookie(response, raw_token)
    return _make_auth_response(user, response)


@router.get("/users", response_model=list[UserListResponse])
def list_users(
    _: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> list[UserListResponse]:
    users = db.scalars(select(User).order_by(User.username)).all()
    return [
        UserListResponse(id=user.id, username=user.username, role=user.role, is_active=user.is_active, has_password=user.password_hash is not None)
        for user in users
    ]


@router.post(
    "/users",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_csrf)],
)
def create_user(
    payload: UserCreateRequest,
    _: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> UserResponse:
    try:
        validate_password(payload.password)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    user = User(username=payload.username, password_hash=hash_password(payload.password), role="viewer")
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username already exists") from None
    db.refresh(user)
    return UserResponse(id=user.id, username=user.username, role=user.role, has_password=True)


@router.post(
    "/users/{user_id}/password",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_csrf)],
)
def reset_user_password(
    user_id: int,
    payload: PasswordResetRequest,
    _: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Account not found")
    if target.role != "viewer" or not target.password_hash:
        raise HTTPException(status_code=409, detail="Only local viewer passwords can be reset")
    target.password_hash = hash_password(payload.new_password)
    db.execute(delete(AuthSession).where(AuthSession.user_id == target.id))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
