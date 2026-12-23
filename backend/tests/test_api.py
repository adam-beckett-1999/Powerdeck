import pytest
from fastapi.testclient import TestClient
from fastapi import FastAPI, Request
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.limiter import LoginRateLimiter
from app.auth.security import hash_password, hash_session_token, verify_password
from app.database import Base, _create_engine, get_database_url, get_db
from app.device_secrets import decrypt_community
from app.drivers.snmp import SnmpConnectionError
from app.main import app
from app.models import AuthSession, DeviceAuditEvent, ManagedDevice, User
from app.proxy import ForwardedHeadersMiddleware, parse_trusted_proxies


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")
    monkeypatch.setenv("DEVICE_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.delenv("TRUSTED_PROXY_IPS", raising=False)
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    @event.listens_for(engine, "connect")
    def enable_foreign_keys(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    test_session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    app.state.test_session = test_session
    monkeypatch.setattr("app.main.SessionLocal", test_session)

    def override_get_db():
        with test_session() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    Base.metadata.drop_all(engine)
    engine.dispose()


def create_account(role="admin", username="admin"):
    with app.state.test_session() as db:
        user = User(username=username, password_hash=hash_password("correct horse battery"), role=role)
        db.add(user)
        db.commit()
        db.refresh(user)
        return user.id


def csrf(client):
    response = client.get("/api/auth/csrf")
    assert response.status_code == 200
    return response.json()["csrf_token"]


def login(client, username="admin", password="correct horse battery"):
    token = csrf(client)
    return client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
        headers={"X-CSRF-Token": token},
    )


def test_health_is_public(client):
    assert client.get("/api/health").json() == {"status": "ok"}


@pytest.mark.parametrize("value", ["*", "0.0.0.0/0", "127.0.0.1,", "proxy.example", "bad"])
def test_invalid_trusted_proxy_values_are_rejected(value):
    with pytest.raises(ValueError):
        parse_trusted_proxies(value)


def test_forwarded_headers_are_only_used_from_trusted_peers():
    test_app = FastAPI()
    test_app.state.trusted_proxies = ["192.0.2.10"]
    test_app.add_middleware(ForwardedHeadersMiddleware)

    @test_app.get("/")
    def request_info(request: Request):
        return {"client": request.client.host, "scheme": request.url.scheme}

    headers = {"X-Forwarded-For": "198.51.100.5", "X-Forwarded-Proto": "https"}
    trusted = TestClient(test_app, client=("192.0.2.10", 1234))
    untrusted = TestClient(test_app, client=("192.0.2.11", 1234))
    assert trusted.get("/", headers=headers).json() == {"client": "198.51.100.5", "scheme": "https"}
    assert untrusted.get("/", headers=headers).json() == {"client": "192.0.2.11", "scheme": "http"}
    headers["X-Forwarded-For"] = "203.0.113.1, 198.51.100.5, 192.0.2.10"
    assert trusted.get("/", headers=headers).json()["client"] == "198.51.100.5"


def test_login_rate_limit_uses_client_ip_from_trusted_proxy(client, monkeypatch):
    seen = []
    monkeypatch.setattr("app.auth.router.login_limiter.allow", lambda address: seen.append(address) or False)
    app.state.trusted_proxies = ["192.0.2.10"]
    proxy_client = TestClient(app, client=("192.0.2.10", 1234))
    token = csrf(proxy_client)
    response = proxy_client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "irrelevant"},
        headers={"X-CSRF-Token": token, "X-Forwarded-For": "198.51.100.5"},
    )
    assert response.status_code == 429
    assert seen == ["198.51.100.5"]


def test_proxy_settings_are_admin_only_csrf_protected_and_apply_after_restart(client):
    assert client.get("/api/settings/proxy").status_code == 401
    create_account()
    response = login(client)
    token = response.json()["csrf_token"]
    assert client.put("/api/settings/proxy", json={"trusted_proxies": "192.0.2.10"}).status_code == 403
    assert client.put(
        "/api/settings/proxy", json={"trusted_proxies": "*"}, headers={"X-CSRF-Token": token}
    ).status_code == 422
    assert client.put(
        "/api/settings/proxy",
        json={"trusted_proxies": "192.0.2.10, 2001:db8::1"},
        headers={"X-CSRF-Token": token},
    ).status_code == 204
    assert client.get("/api/settings/proxy").json() == {
        "source": "database", "configured": ["192.0.2.10", "2001:db8::1"], "active": [],
    }

    with TestClient(app) as restarted:
        assert restarted.get("/api/health").status_code == 200
        assert app.state.trusted_proxies == ["192.0.2.10", "2001:db8::1"]

    create_account(role="viewer", username="viewer")
    viewer = TestClient(app)
    viewer_token = login(viewer, username="viewer").json()["csrf_token"]
    assert viewer.get("/api/settings/proxy").status_code == 403
    assert viewer.put(
        "/api/settings/proxy", json={"trusted_proxies": ""}, headers={"X-CSRF-Token": viewer_token}
    ).status_code == 403


def test_proxy_environment_override_is_read_only_and_validated(client, monkeypatch):
    create_account()
    token = login(client).json()["csrf_token"]
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "192.0.2.20")
    with TestClient(app) as restarted:
        assert app.state.trusted_proxies == ["192.0.2.20"]
        restarted.cookies.update(client.cookies)
        assert restarted.get("/api/settings/proxy").json() == {
            "source": "environment", "configured": ["192.0.2.20"], "active": ["192.0.2.20"],
        }
        assert restarted.put(
            "/api/settings/proxy",
            json={"trusted_proxies": "192.0.2.10"},
            headers={"X-CSRF-Token": token},
        ).status_code == 409
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "none")
    with TestClient(app):
        assert app.state.trusted_proxies == []
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "*")
    with pytest.raises(ValueError), TestClient(app):
        pass


def test_simulated_inventory_requires_authentication(client):
    response = client.get("/api/simulator/devices")
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"


def test_login_requires_csrf_and_hides_invalid_credentials(client):
    csrf(client)
    assert client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "wrong password"},
        headers={"X-CSRF-Token": "incorrect"},
    ).status_code == 403

    response = login(client, password="wrong password")
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid username or password"


def test_invalid_password_input_is_not_reflected(client):
    oversized_password = "x" * 129
    response = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": oversized_password},
        headers={"X-CSRF-Token": csrf(client)},
    )
    assert response.status_code == 422
    assert oversized_password not in response.text


def test_login_issues_opaque_session_and_protects_inventory(client):
    user_id = create_account()
    response = login(client)
    assert response.status_code == 200
    assert response.json()["user"] == {"id": user_id, "username": "admin", "role": "admin", "has_password": True}
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    assert client.get("/api/auth/me").json()["username"] == "admin"

    inventory = client.get("/api/simulator/devices")
    assert inventory.status_code == 200
    devices = inventory.json()
    assert {device["kind"] for device in devices} == {"ups", "pdu"}
    assert all(device["manufacturer"] == "Simulated" for device in devices)
    assert client.post("/api/simulator/devices").status_code == 405


def test_admin_can_create_viewer_but_viewer_cannot_manage_accounts(client):
    create_account()
    response = login(client)
    csrf_token = response.json()["csrf_token"]
    created = client.post(
        "/api/auth/users",
        json={"username": "viewer.one", "password": "a sufficiently long password"},
        headers={"X-CSRF-Token": csrf_token},
    )
    assert created.status_code == 201
    assert created.json()["role"] == "viewer"
    assert "password" not in created.json()
    duplicate = client.post(
        "/api/auth/users",
        json={"username": "VIEWER.ONE", "password": "a sufficiently long password"},
        headers={"X-CSRF-Token": csrf_token},
    )
    assert duplicate.status_code == 409

    listed = client.get("/api/auth/users")
    assert listed.status_code == 200
    assert {user["role"] for user in listed.json()} == {"admin", "viewer"}
    assert all("password_hash" not in user for user in listed.json())

    client.post(
        "/api/auth/logout",
        headers={"X-CSRF-Token": csrf_token},
    )
    viewer_login = login(client, username="viewer.one", password="a sufficiently long password")
    assert viewer_login.status_code == 200
    assert client.get("/api/auth/users").status_code == 403
    assert client.post(
        "/api/auth/users",
        json={"username": "another.viewer", "password": "a sufficiently long password"},
        headers={"X-CSRF-Token": viewer_login.json()["csrf_token"]},
    ).status_code == 403


def test_logout_invalidates_database_session_and_cookie(client):
    create_account()
    response = login(client)
    raw_token = client.cookies.get("rackfuse_session")
    assert raw_token
    assert response.status_code == 200

    with app.state.test_session() as db:
        stored = db.scalar(select(AuthSession))
        assert stored is not None
        assert stored.token_hash != raw_token

    logout = client.post(
        "/api/auth/logout",
        headers={"X-CSRF-Token": response.json()["csrf_token"]},
    )
    assert logout.status_code == 204
    assert client.get("/api/auth/me").status_code == 401


def test_expired_session_is_rejected_and_deleted(client):
    user_id = create_account()
    token = "expired-session-token"
    from datetime import datetime, timedelta, timezone

    with app.state.test_session() as db:
        db.add(
            AuthSession(
                token_hash=hash_session_token(token),
                user_id=user_id,
                created_at=datetime.now(timezone.utc) - timedelta(hours=13),
                expires_at=datetime.now(timezone.utc) - timedelta(hours=1),
            )
        )
        db.commit()
    client.cookies.set("rackfuse_session", token)

    assert client.get("/api/auth/me").status_code == 401
    with app.state.test_session() as db:
        assert db.get(AuthSession, hash_session_token(token)) is None


def test_password_change_rotates_current_session_and_revokes_others(client):
    create_account()
    first_login = login(client)
    other_client = TestClient(app)
    other_login = login(other_client)
    assert other_login.status_code == 200

    changed = client.post(
        "/api/auth/password",
        json={
            "current_password": "correct horse battery",
            "new_password": "another sufficiently long password",
        },
        headers={"X-CSRF-Token": first_login.json()["csrf_token"]},
    )
    assert changed.status_code == 200
    assert client.get("/api/auth/me").status_code == 200
    assert other_client.get("/api/auth/me").status_code == 401

    old_password = login(TestClient(app), password="correct horse battery")
    new_password = login(TestClient(app), password="another sufficiently long password")
    assert old_password.status_code == 401
    assert new_password.status_code == 200


def test_admin_resets_only_local_viewer_password_and_revokes_sessions(client):
    admin_id = create_account()
    viewer_id = create_account(role="viewer", username="viewer")
    other_client = TestClient(app)
    viewer_login = login(other_client, username="viewer")
    admin_login = login(client)
    headers = {"X-CSRF-Token": admin_login.json()["csrf_token"]}
    payload = {"new_password": "a new sufficiently long password"}

    assert other_client.post(f"/api/auth/users/{viewer_id}/password", json=payload, headers={
        "X-CSRF-Token": viewer_login.json()["csrf_token"]
    }).status_code == 403
    assert client.post(f"/api/auth/users/{viewer_id}/password", json=payload).status_code == 403
    assert client.post(f"/api/auth/users/{admin_id}/password", json=payload, headers=headers).status_code == 409
    assert client.post("/api/auth/users/9999/password", json=payload, headers=headers).status_code == 404
    assert client.post(f"/api/auth/users/{viewer_id}/password", json={"new_password": "short"},
                       headers=headers).status_code == 422
    assert client.post(f"/api/auth/users/{viewer_id}/password", json=payload, headers=headers).status_code == 204
    assert other_client.get("/api/auth/me").status_code == 401
    assert login(TestClient(app), username="viewer").status_code == 401
    assert login(TestClient(app), username="viewer", password=payload["new_password"]).status_code == 200
    with app.state.test_session() as db:
        assert payload["new_password"] not in db.get(User, viewer_id).password_hash


def test_reset_does_not_add_password_to_oidc_only_account(client):
    create_account()
    with app.state.test_session() as db:
        user = User(username="oidc-viewer", password_hash=None, role="viewer")
        db.add(user)
        db.commit()
        user_id = user.id
    headers = {"X-CSRF-Token": login(client).json()["csrf_token"]}
    assert client.post(f"/api/auth/users/{user_id}/password", headers=headers,
                       json={"new_password": "a sufficiently long password"}).status_code == 409


def test_login_rate_limit_blocks_excess_attempts():
    limiter = LoginRateLimiter(limit=2, window_seconds=60)
    assert limiter.allow("client")
    assert limiter.allow("client")
    assert not limiter.allow("client")
    limiter.clear("client")
    assert limiter.allow("client")


def test_password_hash_is_salted_and_malformed_parameters_are_rejected():
    first = hash_password("correct horse battery")
    second = hash_password("correct horse battery")
    assert first != second
    assert verify_password("correct horse battery", first)
    assert not verify_password("wrong password", first)
    assert not verify_password("correct horse battery", "scrypt$999999999$8$1$x$y")


def test_postgres_configuration_does_not_silently_use_sqlite(monkeypatch):
    for key in ("DATABASE_URL", "POSTGRES_PORT", "POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("POSTGRES_HOST", "db")
    with pytest.raises(RuntimeError, match="migrate to SQLite"):
        get_database_url()


def test_non_sqlite_database_url_is_rejected(monkeypatch):
    for key in ("POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/rackfuse")
    with pytest.raises(RuntimeError, match="must use SQLite"):
        get_database_url()


def test_sqlite_engine_enforces_foreign_keys(monkeypatch, tmp_path):
    for key in ("POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    engine = _create_engine()
    Base.metadata.create_all(engine)
    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(text(
            "INSERT INTO oidc_identities (issuer, subject, user_id) VALUES ('issuer', 'subject', 999)"
        ))
    engine.dispose()


def create_managed_device(client):
    create_account()
    auth = login(client)
    response = client.post(
        "/api/devices",
        json={
            "name": "Rack PDU",
            "host": "192.0.2.10",
            "port": 161,
            "kind": "pdu",
            "model": "AP7920",
            "snmp_version": "v2c",
            "community": "private-test-community",
        },
        headers={"X-CSRF-Token": auth.json()["csrf_token"]},
    )
    return auth, response


def test_device_management_is_admin_only(client):
    assert client.get("/api/devices").status_code == 401
    assert client.get("/api/devices/audit").status_code == 401
    create_account(role="viewer", username="viewer")
    login(client, username="viewer")
    assert client.get("/api/devices").status_code == 403


def test_device_secrets_are_encrypted_and_never_returned(client):
    _, response = create_managed_device(client)
    assert response.status_code == 201
    assert response.json()["credential_configured"] is True
    assert "private-test-community" not in response.text
    device_id = response.json()["id"]
    with app.state.test_session() as db:
        device = db.get(ManagedDevice, device_id)
        assert device is not None
        assert device.community_encrypted != "private-test-community"
        assert decrypt_community(device.community_encrypted) == "private-test-community"
        event = db.scalar(select(DeviceAuditEvent).where(DeviceAuditEvent.device_id == device_id))
        assert event is not None
        assert "private-test-community" not in event.details
    assert client.get("/api/devices").json()[0]["credential_configured"] is True


def test_device_connection_test_requires_explicit_confirmation(client, monkeypatch):
    auth, response = create_managed_device(client)
    assert response.status_code == 201
    monkeypatch.setattr(
        "app.devices.identify_device",
        lambda *_args: pytest.fail("unconfirmed request must not connect"),
    )
    result = client.post(
        f"/api/devices/{response.json()['id']}/test",
        json={"confirmed": False},
        headers={"X-CSRF-Token": auth.json()["csrf_token"]},
    )
    assert result.status_code == 422


def test_device_connection_test_records_read_only_result(client, monkeypatch):
    auth, response = create_managed_device(client)
    device_id = response.json()["id"]

    async def identify(host, port, version, community):
        assert (host, port, version, community) == (
            "192.0.2.10", 161, "v2c", "private-test-community"
        )
        return "Example managed device", "1.3.6.1.2.1"

    monkeypatch.setattr("app.devices.identify_device", identify)
    result = client.post(
        f"/api/devices/{device_id}/test",
        json={"confirmed": True},
        headers={"X-CSRF-Token": auth.json()["csrf_token"]},
    )
    assert result.status_code == 200
    assert result.json()["success"] is True
    assert result.json()["sys_description"] == "Example managed device"
    assert "private-test-community" not in result.text
    with app.state.test_session() as db:
        device = db.get(ManagedDevice, device_id)
        event = db.scalar(
            select(DeviceAuditEvent).where(
                DeviceAuditEvent.device_id == device_id,
                DeviceAuditEvent.action == "device.connection_test",
            )
        )
        assert device.connection_status == "connected"
        assert device.sys_object_id == "1.3.6.1.2.1"
        assert event is not None and event.outcome == "success"
        assert event.details == "Read-only system identity query succeeded"


def test_failed_device_connection_is_audited_without_secret_details(client, monkeypatch):
    auth, response = create_managed_device(client)
    device_id = response.json()["id"]

    async def identify(*_args):
        raise SnmpConnectionError("No SNMP response received")

    monkeypatch.setattr("app.devices.identify_device", identify)
    result = client.post(
        f"/api/devices/{device_id}/test",
        json={"confirmed": True},
        headers={"X-CSRF-Token": auth.json()["csrf_token"]},
    )
    assert result.status_code == 200
    assert result.json()["success"] is False
    assert result.json()["message"] == "No SNMP response received"
    with app.state.test_session() as db:
        device = db.get(ManagedDevice, device_id)
        event = db.scalar(
            select(DeviceAuditEvent).where(
                DeviceAuditEvent.device_id == device_id,
                DeviceAuditEvent.action == "device.connection_test",
            )
        )
        assert device.connection_status == "failed"
        assert event is not None and event.outcome == "failure"
        assert "private-test-community" not in event.details


def test_device_credentials_require_encryption_key(client, monkeypatch):
    create_account()
    auth = login(client)
    monkeypatch.delenv("DEVICE_ENCRYPTION_KEY")
    response = client.post(
        "/api/devices",
        json={
            "name": "UPS",
            "host": "192.0.2.11",
            "kind": "ups",
            "snmp_version": "v1",
            "community": "test",
        },
        headers={"X-CSRF-Token": auth.json()["csrf_token"]},
    )
    assert response.status_code == 503
    assert "encryption key" in response.json()["detail"]


def test_device_update_rotates_secret_and_delete_preserves_audit(client):
    auth, response = create_managed_device(client)
    device_id = response.json()["id"]
    token = auth.json()["csrf_token"]
    updated = client.patch(
        f"/api/devices/{device_id}",
        json={"name": "Rack PDU 2", "community": "new-read-only-community"},
        headers={"X-CSRF-Token": token},
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Rack PDU 2"
    assert "new-read-only-community" not in updated.text
    with app.state.test_session() as db:
        device = db.get(ManagedDevice, device_id)
        assert device.connection_status == "untested"
        assert decrypt_community(device.community_encrypted) == "new-read-only-community"
    assert [event["action"] for event in client.get(f"/api/devices/{device_id}/audit").json()] == [
        "device.update",
        "device.add",
    ]
    deleted = client.delete(
        f"/api/devices/{device_id}",
        headers={"X-CSRF-Token": token},
    )
    assert deleted.status_code == 204
    with app.state.test_session() as db:
        assert db.get(ManagedDevice, device_id) is None
        removal = db.scalar(
            select(DeviceAuditEvent).where(DeviceAuditEvent.action == "device.delete")
        )
        assert removal is not None
        assert removal.device_id is None
        assert removal.device_name == "Rack PDU 2"
        assert removal.actor_name == "admin"
    history = client.get("/api/devices/audit")
    assert history.status_code == 200
    assert history.json()[0]["action"] == "device.delete"
    assert history.json()[0]["actor_name"] == "admin"
