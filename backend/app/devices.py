import re
from datetime import datetime, timezone
from ipaddress import ip_address
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.router import require_admin, require_csrf
from app.database import get_db
from app.device_secrets import DeviceSecretError, decrypt_community, encrypt_community
from app.drivers.snmp import SnmpConnectionError, identify_device
from app.models import DeviceAuditEvent, ManagedDevice, User

router = APIRouter(prefix="/api/devices", tags=["devices"])


def _validate_host(value: str) -> str:
    value = value.strip()
    if not value or len(value) > 253:
        raise ValueError("Host must be an IP address or hostname")
    try:
        return str(ip_address(value))
    except ValueError:
        pass
    labels = value.split(".")
    if ":" in value or any(
        re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label) is None
        for label in labels
    ):
        raise ValueError("Host must be an IP address or hostname")
    return value.lower()


class DeviceCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=161, ge=1, le=65535)
    kind: Literal["ups", "pdu"]
    model: str | None = Field(default=None, max_length=128)
    snmp_version: Literal["v1", "v2c"]
    community: str = Field(min_length=1, max_length=255)

    @field_validator("name", "model")
    @classmethod
    def trim_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Value cannot be empty")
        return value

    @field_validator("host")
    @classmethod
    def validate_host(cls, value: str) -> str:
        return _validate_host(value)


class DeviceUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=128)
    host: str | None = Field(default=None, min_length=1, max_length=253)
    port: int | None = Field(default=None, ge=1, le=65535)
    kind: Literal["ups", "pdu"] | None = None
    model: str | None = Field(default=None, max_length=128)
    snmp_version: Literal["v1", "v2c"] | None = None
    community: str | None = Field(default=None, min_length=1, max_length=255)

    @field_validator("name", "model")
    @classmethod
    def trim_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Value cannot be empty")
        return value

    @field_validator("host")
    @classmethod
    def validate_host(cls, value: str | None) -> str | None:
        return _validate_host(value) if value is not None else None


class DeviceResponse(BaseModel):
    id: int
    name: str
    host: str
    port: int
    kind: str
    model: str | None
    snmp_version: str
    credential_configured: bool
    connection_status: str
    last_test_at: datetime | None
    sys_description: str | None
    sys_object_id: str | None


class ConnectionTestRequest(BaseModel):
    confirmed: Literal[True]


class ConnectionTestResponse(BaseModel):
    success: bool
    message: str
    sys_description: str | None = None
    sys_object_id: str | None = None
    tested_at: datetime


class DeviceAuditResponse(BaseModel):
    id: int
    device_name: str
    actor_name: str
    action: str
    outcome: str
    details: str
    created_at: datetime


def _record_event(
    db: Session,
    device: ManagedDevice,
    actor: User,
    action: str,
    outcome: str,
    details: str,
) -> None:
    db.add(
        DeviceAuditEvent(
            device_id=device.id,
            device_name=device.name,
            actor_id=actor.id,
            actor_name=actor.username,
            action=action,
            outcome=outcome,
            details=details,
        )
    )


def _response(device: ManagedDevice) -> DeviceResponse:
    return DeviceResponse(
        id=device.id,
        name=device.name,
        host=device.host,
        port=device.port,
        kind=device.kind,
        model=device.model,
        snmp_version=device.snmp_version,
        credential_configured=bool(device.community_encrypted),
        connection_status=device.connection_status,
        last_test_at=device.last_test_at,
        sys_description=device.sys_description,
        sys_object_id=device.sys_object_id,
    )


@router.get("", response_model=list[DeviceResponse])
def list_devices(
    _admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> list[DeviceResponse]:
    devices = db.scalars(select(ManagedDevice).order_by(ManagedDevice.id)).all()
    return [_response(device) for device in devices]


@router.post(
    "",
    response_model=DeviceResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_csrf)],
)
def create_device(
    payload: DeviceCreateRequest,
    admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> DeviceResponse:
    try:
        encrypted = encrypt_community(payload.community)
    except DeviceSecretError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    device = ManagedDevice(
        name=payload.name,
        host=payload.host,
        port=payload.port,
        kind=payload.kind,
        model=payload.model,
        snmp_version=payload.snmp_version,
        community_encrypted=encrypted,
        connection_status="untested",
    )
    db.add(device)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A device already uses this host and port") from exc
    _record_event(db, device, admin, "device.add", "success", "Device connection settings added")
    db.commit()
    db.refresh(device)
    return _response(device)


@router.patch(
    "/{device_id}",
    response_model=DeviceResponse,
    dependencies=[Depends(require_csrf)],
)
def update_device(
    device_id: int,
    payload: DeviceUpdateRequest,
    admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> DeviceResponse:
    device = db.get(ManagedDevice, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Device not found")
    values = payload.model_dump(exclude_unset=True)
    community = values.pop("community", None)
    for key, value in values.items():
        if value is not None or key == "model":
            setattr(device, key, value)
    if community is not None:
        try:
            device.community_encrypted = encrypt_community(community)
        except DeviceSecretError as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    device.connection_status = "untested"
    device.last_test_at = None
    device.sys_description = None
    device.sys_object_id = None
    db.add(device)
    _record_event(db, device, admin, "device.update", "success", "Device connection settings updated")
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A device already uses this host and port") from exc
    db.refresh(device)
    return _response(device)


@router.delete(
    "/{device_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_csrf)],
)
def delete_device(
    device_id: int,
    admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> Response:
    device = db.get(ManagedDevice, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Device not found")
    _record_event(db, device, admin, "device.delete", "success", "Device connection settings removed")
    db.delete(device)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{device_id}/test",
    response_model=ConnectionTestResponse,
    dependencies=[Depends(require_csrf)],
)
async def test_device_connection(
    device_id: int,
    payload: ConnectionTestRequest,
    admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> ConnectionTestResponse:
    device = db.get(ManagedDevice, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Device not found")
    try:
        community = decrypt_community(device.community_encrypted)
    except DeviceSecretError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc

    tested_at = datetime.now(timezone.utc)
    try:
        description, object_id = await identify_device(
            device.host,
            device.port,
            device.snmp_version,
            community,
        )
    except SnmpConnectionError as exc:
        message = str(exc)
        device.connection_status = "failed"
        device.last_test_at = tested_at
        device.sys_description = None
        device.sys_object_id = None
        _record_event(db, device, admin, "device.connection_test", "failure", message)
        db.commit()
        return ConnectionTestResponse(success=False, message=message, tested_at=tested_at)

    device.connection_status = "connected"
    device.last_test_at = tested_at
    device.sys_description = description
    device.sys_object_id = object_id
    _record_event(
        db,
        device,
        admin,
        "device.connection_test",
        "success",
        "Read-only system identity query succeeded",
    )
    db.commit()
    return ConnectionTestResponse(
        success=True,
        message="Read-only SNMP identity query succeeded",
        sys_description=description,
        sys_object_id=object_id,
        tested_at=tested_at,
    )


@router.get("/{device_id}/audit", response_model=list[DeviceAuditResponse])
def list_device_audit(
    device_id: int,
    _admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> list[DeviceAuditResponse]:
    if db.get(ManagedDevice, device_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Device not found")
    events = db.scalars(
        select(DeviceAuditEvent)
        .where(DeviceAuditEvent.device_id == device_id)
        .order_by(DeviceAuditEvent.id.desc())
        .limit(100)
    ).all()
    return [
        DeviceAuditResponse(
            id=event.id,
            device_name=event.device_name,
            actor_name=event.actor_name,
            action=event.action,
            outcome=event.outcome,
            details=event.details,
            created_at=event.created_at,
        )
        for event in events
    ]


@router.get("/audit", response_model=list[DeviceAuditResponse])
def list_device_audit_history(
    _admin: Annotated[User, Depends(require_admin)],
    db: Annotated[Session, Depends(get_db)],
) -> list[DeviceAuditResponse]:
    events = db.scalars(
        select(DeviceAuditEvent).order_by(DeviceAuditEvent.id.desc()).limit(100)
    ).all()
    return [
        DeviceAuditResponse(
            id=event.id,
            device_name=event.device_name,
            actor_name=event.actor_name,
            action=event.action,
            outcome=event.outcome,
            details=event.details,
            created_at=event.created_at,
        )
        for event in events
    ]
