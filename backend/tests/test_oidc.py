import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from authlib.jose import JsonWebKey, jwt
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from joserfc.errors import JoseError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import oidc
from app.auth.security import hash_password
from app.database import Base, get_db
from app.main import app
from app.models import OIDCFlow, OIDCIdentity, OIDCSettings, User


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")
    monkeypatch.delenv("TRUSTED_PROXY_IPS", raising=False)
    monkeypatch.setenv("OIDC_ISSUER", "https://issuer.example")
    monkeypatch.setenv("OIDC_CLIENT_ID", "client-id")
    monkeypatch.setenv("OIDC_CLIENT_SECRET", "test-client-secret")
    monkeypatch.setenv("OIDC_REDIRECT_URI", "http://localhost:5173/api/auth/oidc/callback")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr("app.main.SessionLocal", factory)

    def override():
        with factory() as db:
            yield db

    async def metadata(_config):
        return {
            "authorization_endpoint": "https://issuer.example/authorize",
            "token_endpoint": "https://issuer.example/token",
            "jwks_uri": "https://issuer.example/jwks",
        }

    monkeypatch.setattr(oidc, "discovery", metadata)
    app.dependency_overrides[get_db] = override
    with factory() as db:
        db.add(User(username="admin", password_hash=hash_password("correct horse battery"), role="admin"))
        db.commit()
    with TestClient(app) as test_client:
        yield test_client, factory
    app.dependency_overrides.clear()
    engine.dispose()


def token(client):
    return client.get("/api/auth/csrf").json()["csrf_token"]


def start(client, link=False):
    response = client.post(
        "/api/auth/oidc/start",
        params={"link": str(link).lower()},
        headers={"X-CSRF-Token": token(client)},
    )
    assert response.status_code == 200
    params = parse_qs(urlsplit(response.json()["authorization_url"]).query)
    assert params["code_challenge_method"] == ["S256"]
    assert params["nonce"]
    return params["state"][0]


def test_link_requires_session_and_rejects_replayed_or_forged_state(client, monkeypatch):
    browser, factory = client
    assert browser.post("/api/auth/oidc/start?link=true", headers={"X-CSRF-Token": token(browser)}).status_code == 401
    login = browser.post(
        "/api/auth/login",
        json={"username": "admin", "password": "correct horse battery"},
        headers={"X-CSRF-Token": token(browser)},
    )
    assert login.status_code == 200
    state = start(browser, link=True)

    async def exchange(*_args):
        return "subject-a"

    monkeypatch.setattr(oidc, "exchange", exchange)
    assert browser.get("/api/auth/oidc/callback", params={"state": "forged", "code": "code"}).status_code == 400
    result = browser.get("/api/auth/oidc/callback", params={"state": state, "code": "code"}, follow_redirects=False)
    assert result.status_code == 303
    with factory() as db:
        identity = db.scalar(select(OIDCIdentity))
        assert identity.subject == "subject-a"
        assert db.get(User, identity.user_id).username == "admin"
    assert browser.get("/api/auth/oidc/status").json()["linked"]
    browser.cookies.set(oidc.FLOW_COOKIE, state, path="/api/auth/oidc")
    assert browser.get("/api/auth/oidc/callback", params={"state": state, "code": "code"}).status_code == 400


def test_unlinked_signin_creates_viewer_and_cannot_unlink_only_method(client, monkeypatch):
    browser, factory = client

    async def exchange(*_args):
        return "new-subject"

    monkeypatch.setattr(oidc, "exchange", exchange)
    state = start(browser)
    result = browser.get("/api/auth/oidc/callback", params={"state": state, "code": "code"}, follow_redirects=False)
    assert result.status_code == 303
    me = browser.get("/api/auth/me").json()
    assert me["role"] == "viewer"
    assert not me["has_password"]
    assert browser.delete("/api/auth/oidc/link", headers={"X-CSRF-Token": token(browser)}).status_code == 409
    assert browser.get("/api/auth/users").status_code == 403
    with factory() as db:
        assert db.scalar(select(OIDCIdentity)).user_id == me["id"]


def test_link_rejects_identity_already_owned_by_another_user(client, monkeypatch):
    browser, factory = client
    with factory() as db:
        other = User(username="viewer", password_hash=None, role="viewer")
        db.add(other)
        db.flush()
        db.add(OIDCIdentity(issuer="https://issuer.example", subject="taken", user_id=other.id))
        db.commit()
    browser.post("/api/auth/login", json={"username": "admin", "password": "correct horse battery"},
                 headers={"X-CSRF-Token": token(browser)})

    async def exchange(*_args):
        return "taken"

    monkeypatch.setattr(oidc, "exchange", exchange)
    state = start(browser, link=True)
    assert browser.get("/api/auth/oidc/callback", params={"state": state, "code": "code"}).status_code == 409
    with factory() as db:
        assert len(db.scalars(select(OIDCIdentity)).all()) == 1


def test_link_fails_if_original_session_was_revoked(client, monkeypatch):
    browser, factory = client
    login = browser.post(
        "/api/auth/login",
        json={"username": "admin", "password": "correct horse battery"},
        headers={"X-CSRF-Token": token(browser)},
    )
    state = start(browser, link=True)
    browser.post("/api/auth/logout", headers={"X-CSRF-Token": token(browser)})

    async def exchange(*_args):
        return "subject"

    monkeypatch.setattr(oidc, "exchange", exchange)
    assert login.status_code == 200
    assert browser.get("/api/auth/oidc/callback", params={"state": state, "code": "code"}).status_code == 401
    with factory() as db:
        assert db.scalar(select(OIDCIdentity)) is None


def test_admin_manages_encrypted_settings_and_invalidates_flows(client, monkeypatch):
    browser, factory = client
    for key in ("OIDC_ISSUER", "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET", "OIDC_REDIRECT_URI"):
        monkeypatch.delenv(key)
    monkeypatch.setenv("OIDC_ENCRYPTION_KEY", Fernet.generate_key().decode())
    settings = {
        "issuer": "https://issuer.example", "client_id": "client-id",
        "client_secret": "private-client-value", "redirect_uri": "http://localhost:5173/api/auth/oidc/callback",
    }
    assert browser.get("/api/auth/oidc/settings").status_code == 401
    login = browser.post("/api/auth/login", json={"username": "admin", "password": "correct horse battery"},
                         headers={"X-CSRF-Token": token(browser)})
    headers = {"X-CSRF-Token": login.json()["csrf_token"]}
    assert browser.put("/api/auth/oidc/settings", json=settings).status_code == 403
    assert browser.put("/api/auth/oidc/settings", json={**settings, "issuer": "http://invalid"},
                       headers=headers).status_code == 422
    assert browser.put("/api/auth/oidc/settings", json=settings, headers=headers).status_code == 204
    assert browser.get("/api/auth/oidc/status").json()["enabled"]
    result = browser.get("/api/auth/oidc/settings")
    assert result.json() == {
        "source": "database", "issuer": settings["issuer"], "client_id": settings["client_id"],
        "redirect_uri": settings["redirect_uri"],
    }
    assert settings["client_secret"] not in result.text
    with factory() as db:
        assert settings["client_secret"] not in db.get(OIDCSettings, 1).client_secret_encrypted
        assert oidc.get_config(db).client_secret == settings["client_secret"]
    state = start(browser)
    headers = {"X-CSRF-Token": token(browser)}
    assert browser.put("/api/auth/oidc/settings", json=settings, headers=headers).status_code == 204
    with factory() as db:
        assert db.scalar(select(OIDCFlow)) is None
    assert browser.get("/api/auth/oidc/callback", params={"state": state, "code": "code"}).status_code == 400
    monkeypatch.setenv("OIDC_ENCRYPTION_KEY", Fernet.generate_key().decode())
    assert browser.get("/api/auth/oidc/status").status_code == 503
    assert browser.delete("/api/auth/oidc/settings", headers=headers).status_code == 204
    assert not browser.get("/api/auth/oidc/status").json()["enabled"]


def test_settings_require_admin_key_and_do_not_override_environment(client, monkeypatch):
    browser, factory = client
    payload = {"issuer": "https://issuer.example", "client_id": "id", "client_secret": "secret",
               "redirect_uri": "http://localhost/api/auth/oidc/callback"}
    login = browser.post("/api/auth/login", json={"username": "admin", "password": "correct horse battery"},
                         headers={"X-CSRF-Token": token(browser)})
    headers = {"X-CSRF-Token": login.json()["csrf_token"]}
    assert browser.get("/api/auth/oidc/settings").json() == {"source": "environment"}
    assert browser.put("/api/auth/oidc/settings", json=payload, headers=headers).status_code == 409
    assert browser.delete("/api/auth/oidc/settings", headers=headers).status_code == 409
    for key in ("OIDC_ISSUER", "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET", "OIDC_REDIRECT_URI", "OIDC_ENCRYPTION_KEY"):
        monkeypatch.delenv(key, raising=False)
    assert browser.put("/api/auth/oidc/settings", json=payload, headers=headers).status_code == 503
    with factory() as db:
        assert db.get(OIDCSettings, 1) is None
        db.add(User(username="viewer", password_hash=hash_password("correct horse battery"), role="viewer"))
        db.commit()
    viewer = TestClient(app)
    login = viewer.post("/api/auth/login", json={"username": "viewer", "password": "correct horse battery"},
                        headers={"X-CSRF-Token": token(viewer)})
    headers = {"X-CSRF-Token": login.json()["csrf_token"]}
    assert viewer.get("/api/auth/oidc/settings").status_code == 403
    assert viewer.put("/api/auth/oidc/settings", json=payload, headers=headers).status_code == 403
    assert viewer.delete("/api/auth/oidc/settings", headers=headers).status_code == 403


@pytest.mark.anyio
async def test_exchange_validates_signed_token_nonce_audience_and_issuer(monkeypatch):
    key = JsonWebKey.generate_key("RSA", 2048, is_private=True)
    public = key.as_dict(is_private=False)
    public["kid"] = "test-key"
    config = oidc.OIDCConfig("https://issuer.example", "client-id", "secret", "http://localhost/callback")
    now = int(time.time())
    payload = {
        "iss": config.issuer, "sub": "subject", "aud": config.client_id,
        "exp": now + 60, "iat": now, "nonce": "nonce",
    }

    async def metadata(_config):
        return {"token_endpoint": "https://issuer.example/token", "jwks_uri": "https://issuer.example/keys"}

    class OAuthClient:
        def __init__(self, *_args, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        async def fetch_token(self, _url, **kwargs):
            assert kwargs["code_verifier"] == "verifier"
            return {"id_token": jwt.encode({"alg": "RS256", "kid": "test-key"}, payload, key).decode()}

    class KeyClient(OAuthClient):
        async def get(self, url):
            return httpx.Response(200, json={"keys": [public]}, request=httpx.Request("GET", url))

    monkeypatch.setattr(oidc, "discovery", metadata)
    monkeypatch.setattr(oidc, "AsyncOAuth2Client", OAuthClient)
    monkeypatch.setattr(oidc.httpx, "AsyncClient", KeyClient)
    assert await oidc.exchange(config, "code", "verifier", "nonce") == "subject"
    for claim, bad_value in (("nonce", "wrong"), ("iss", "https://wrong.example"), ("aud", "wrong")):
        original = payload[claim]
        payload[claim] = bad_value
        with pytest.raises(JoseError):
            await oidc.exchange(config, "code", "verifier", "nonce")
        payload[claim] = original
    payload["exp"] = now - 60
    with pytest.raises(JoseError):
        await oidc.exchange(config, "code", "verifier", "nonce")


@pytest.mark.anyio
async def test_real_oauth_client_sends_code_verifier_and_client_credentials(monkeypatch):
    key = JsonWebKey.generate_key("RSA", 2048, is_private=True)
    public = key.as_dict(is_private=False)
    public["kid"] = "test-key"
    now = int(time.time())
    signed = jwt.encode({"alg": "RS256", "kid": "test-key"}, {
        "iss": "https://issuer.example", "sub": "subject", "aud": "client-id",
        "exp": now + 60, "iat": now, "nonce": "nonce",
    }, key).decode()

    def handle(request):
        if request.url.path == "/token":
            body = parse_qs(request.content.decode())
            assert body["grant_type"] == ["authorization_code"]
            assert body["code"] == ["code"]
            assert body["code_verifier"] == ["verifier"]
            assert request.headers["authorization"].startswith("Basic ")
            return httpx.Response(200, json={"access_token": "access", "token_type": "Bearer", "id_token": signed})
        return httpx.Response(200, json={"keys": [public]})

    async def metadata(_config):
        return {"token_endpoint": "https://issuer.example/token", "jwks_uri": "https://issuer.example/keys"}

    oauth_client = oidc.AsyncOAuth2Client
    http_client = httpx.AsyncClient
    transport = httpx.MockTransport(handle)
    monkeypatch.setattr(oidc, "discovery", metadata)
    monkeypatch.setattr(oidc, "AsyncOAuth2Client", lambda *args, **kwargs: oauth_client(
        *args, transport=transport, **kwargs
    ))
    monkeypatch.setattr(oidc.httpx, "AsyncClient", lambda *args, **kwargs: http_client(
        *args, transport=transport, **kwargs
    ))
    config = oidc.OIDCConfig("https://issuer.example", "client-id", "secret", "http://localhost/callback")
    assert await oidc.exchange(config, "code", "verifier", "nonce") == "subject"


@pytest.fixture
def anyio_backend():
    return "asyncio"
