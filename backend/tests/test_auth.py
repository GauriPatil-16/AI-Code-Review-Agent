import asyncio
import hashlib
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet

from app.core.config import get_settings
from app.database.db import SessionLocal
from app.database.models import GitHubConnection, GitHubOAuthState, GitHubSession
from app.services import auth_service as auth
from app.services.github_fix_service import GitHubFixClient


@pytest.fixture
def oauth(client, monkeypatch):
    settings = get_settings()
    for key, value in {
        "github_login_required": True,
        "github_client_id": "test-client-id",
        "github_client_secret": "mock-client-secret",
        "github_session_key": Fernet.generate_key().decode(),
        "github_oauth_callback_url": "http://localhost:8000/api/auth/github/callback",
        "frontend_url": "http://localhost:5173",
        "github_token": "legacy-global-token-must-not-be-used",
    }.items():
        monkeypatch.setattr(settings, key, value)
    data = {
        "token": "gho_mock_session_credential",
        "scope": "repo,read:user",
        "user": {"id": 123, "login": "workspace-owner"},
        "calls": [],
        "network_error": False,
        "user_status": 200,
        "user_headers": {},
    }
    original = httpx.AsyncClient

    def handler(request):
        data["calls"].append(request)
        if data["network_error"]:
            raise httpx.ConnectError("private provider diagnostic", request=request)
        if str(request.url) == "https://github.com/login/oauth/access_token":
            return httpx.Response(
                200,
                json={
                    "access_token": data["token"],
                    "scope": data["scope"],
                    "token_type": "bearer",
                },
            )
        if str(request.url) == "https://api.github.com/user":
            assert request.headers["authorization"] == "Bearer " + data["token"]
            return httpx.Response(
                data["user_status"], headers=data["user_headers"], json=data["user"]
            )
        raise AssertionError("Unexpected external request in OAuth test")

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs),
    )
    return client, data


def start(client):
    response = client.get("/api/auth/github/login", follow_redirects=False)
    assert response.status_code == 302
    return parse_qs(urlsplit(response.headers["location"]).query)["state"][0]


def sign_in(client):
    return client.get(
        "/api/auth/github/callback",
        params={"state": start(client), "code": "mock-single-use-code"},
        follow_redirects=False,
    )


def test_login_gate_protects_api_and_preserves_cors(oauth):
    client, _ = oauth
    status = client.get("/api/auth/session").json()
    assert status["required"] and status["configured"] and not status["authenticated"]
    for path in (
        "/api/reviews",
        "/api/dashboard/stats",
        "/api/fixes/example",
        "/api/reviews/example/events",
    ):
        response = client.get(path, headers={"Origin": "http://localhost:5173"})
        assert response.status_code == 401
        assert response.json()["code"] == "github_session_expired"
        assert (
            response.headers["access-control-allow-origin"] == "http://localhost:5173"
        )
        assert response.headers["access-control-allow-credentials"] == "true"
    assert client.post("/run", json={}).status_code == 401
    assert client.get("/health").status_code == 200
    assert client.get("/openapi.json").status_code == 200


def test_oauth_state_pkce_and_secure_cookie_contract(oauth):
    client, _ = oauth
    response = client.get("/api/auth/github/login", follow_redirects=False)
    target = urlsplit(response.headers["location"])
    params = parse_qs(target.query)
    assert target.netloc == "github.com" and target.path == "/login/oauth/authorize"
    assert params["client_id"] == ["test-client-id"] and params[
        "code_challenge_method"
    ] == ["S256"]
    state = params["state"][0]
    assert len(params["code_challenge"][0]) == 43
    assert "mock-client-secret" not in response.headers["location"]
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Max-Age=600" in cookie
    with SessionLocal() as session:
        row = session.get(GitHubOAuthState, auth.digest(state))
        verifier = auth.cipher().decrypt(row.encrypted_verifier.encode()).decode()
        assert row.id != state and verifier not in row.encrypted_verifier
        import base64

        assert (
            params["code_challenge"][0]
            == base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )


def test_callback_connects_existing_clients_without_exposing_token(oauth):
    client, provider = oauth
    response = sign_in(client)
    assert (
        response.status_code == 303
        and response.headers["location"] == "http://localhost:5173/review?tab=github"
    )
    assert "HttpOnly" in response.headers["set-cookie"]
    status = client.get("/api/auth/session").json()
    assert status["authenticated"] and status["user"] == {
        "id": 123,
        "login": "workspace-owner",
    }
    assert status["csrf_token"] and client.get("/api/reviews").status_code == 200
    assert auth.github_token() == provider["token"]
    with SessionLocal() as session:
        connection = session.get(GitHubConnection, 1)
        assert provider["token"] not in connection.encrypted_token
        assert session.get(
            GitHubSession, auth.digest(client.cookies.get(auth.SESSION_COOKIE))
        )
    for value in (response.text, str(response.headers), str(status)):
        assert provider["token"] not in value and "mock-client-secret" not in value
    body = parse_qs(provider["calls"][0].content.decode())
    assert body["code_verifier"] and body["client_secret"] == ["mock-client-secret"]

    async def check():
        async with GitHubFixClient(
            {"repository": "acme/repo", "branch": "feature", "sha": "a" * 40}
        ) as github:
            assert (
                github.client.headers["authorization"] == "Bearer " + provider["token"]
            )

    asyncio.run(check())


@pytest.mark.parametrize(
    "problem", ["missing", "mismatch", "unicode", "expired", "no-cookie"]
)
def test_invalid_login_state_never_exchanges_code(oauth, problem):
    client, provider = oauth
    state = start(client)
    if problem == "missing":
        state = ""
    if problem == "mismatch":
        state = "a" * 43
    if problem == "unicode":
        state = "é" * 43
    if problem == "no-cookie":
        client.cookies.clear()
    if problem == "expired":
        with SessionLocal() as session:
            row = session.get(GitHubOAuthState, auth.digest(state))
            row.expires_at = time.time() - 1
            session.commit()
    response = client.get(
        "/api/auth/github/callback",
        params={"state": state, "code": "private-code"},
        follow_redirects=False,
    )
    assert response.status_code == 303 and response.headers["location"].endswith(
        "github_login=failed"
    )
    assert not provider["calls"]


def test_callback_state_is_single_use_and_rotates_sessions(oauth):
    client, provider = oauth
    state = start(client)
    assert (
        client.get(
            "/api/auth/github/callback",
            params={"state": state, "code": "first"},
            follow_redirects=False,
        ).status_code
        == 303
    )
    old_cookie = client.cookies.get(auth.SESSION_COOKIE)
    client.cookies.set(auth.STATE_COOKIE, state)
    response = client.get(
        "/api/auth/github/callback",
        params={"state": state, "code": "replay"},
        follow_redirects=False,
    )
    assert response.headers["location"].endswith("github_login=failed")
    assert len(provider["calls"]) == 2
    client.cookies.delete(auth.STATE_COOKIE)
    sign_in(client)
    assert client.cookies.get(auth.SESSION_COOKIE) != old_cookie
    assert auth.get_session(old_cookie) is None


def test_account_is_bound_to_existing_workspace(oauth):
    client, provider = oauth
    sign_in(client)
    original = auth.github_token()
    provider["user"] = {"id": 999, "login": "different-owner"}
    provider["token"] = "another-private-test-token"
    response = sign_in(client)
    assert response.headers["location"].endswith("github_login=account")
    assert auth.github_token() == original
    assert client.get("/api/auth/session").json()["user"]["id"] == 123


def test_github_token_rejection_does_not_expire_browser_session(oauth, monkeypatch):
    from unittest.mock import AsyncMock

    from app.routes import github
    from app.services.groq_service import ServiceError

    client, _ = oauth
    sign_in(client)
    state = client.get("/api/auth/session").json()
    monkeypatch.setattr(
        github.publications,
        "preview",
        AsyncMock(side_effect=ServiceError("GitHub rejected the token.", 401)),
    )
    response = client.post(
        "/api/reviews/example/github-review/preview",
        headers={
            "Origin": "http://localhost:5173",
            "X-CSRF-Token": state["csrf_token"],
        },
    )
    assert response.status_code == 401
    assert "code" not in response.json()
    assert client.get("/api/auth/session").json()["authenticated"]


@pytest.mark.parametrize(
    "origin,csrf",
    [
        (None, None),
        ("https://attacker.example", None),
        ("http://localhost:5173", None),
        ("http://localhost:5173", "wrong"),
        ("http://localhost:5173", "é"),
    ],
)
def test_cookie_mutations_need_trusted_origin_and_session_csrf(oauth, origin, csrf):
    client, _ = oauth
    sign_in(client)
    headers = {}
    if origin:
        headers["Origin"] = origin
    if csrf:
        headers["X-CSRF-Token"] = csrf.encode("latin-1")
    assert client.post("/api/auth/logout", headers=headers).status_code == 403
    assert client.get("/api/auth/session").json()["authenticated"]


def test_logout_revokes_browser_session_but_keeps_approved_job_credential(oauth):
    client, provider = oauth
    sign_in(client)
    cookie = client.cookies.get(auth.SESSION_COOKIE)
    csrf = client.get("/api/auth/session").json()["csrf_token"]
    response = client.post(
        "/api/auth/logout",
        headers={"Origin": "http://localhost:5173", "X-CSRF-Token": csrf},
    )
    assert response.status_code == 200
    assert not client.get("/api/auth/session").json()["authenticated"]
    assert auth.get_session(cookie) is None
    assert client.get("/api/reviews").status_code == 401
    assert (
        auth.github_token() == provider["token"]
    )  # Existing explicitly approved jobs can finish.


def test_expired_session_does_not_authorize_approval(oauth):
    client, _ = oauth
    sign_in(client)
    cookie = client.cookies.get(auth.SESSION_COOKIE)
    with SessionLocal() as session:
        row = session.get(GitHubSession, auth.digest(cookie))
        row.expires_at = time.time() - 1
        session.commit()
    assert client.post("/api/fixes/example/decision", json={}).status_code == 401
    assert not client.get("/api/auth/session").json()["authenticated"]


@pytest.mark.parametrize("problem", ["scope", "token", "network", "identity", "denied"])
def test_oauth_failures_are_safe_and_do_not_connect(oauth, problem):
    client, provider = oauth
    if problem == "scope":
        provider["scope"] = "read:user"
    if problem == "token":
        provider["token"] = None
    if problem == "network":
        provider["network_error"] = True
    if problem == "identity":
        provider["user"] = {"id": None, "login": "bad"}
    state = start(client)
    params = {"state": state, "code": "private-code"}
    if problem == "denied":
        params = {
            "state": state,
            "error": "access_denied",
            "error_description": "private-provider-diagnostic",
        }
    response = client.get(
        "/api/auth/github/callback", params=params, follow_redirects=False
    )
    assert response.status_code == 303
    assert not client.get("/api/auth/session").json()["authenticated"]
    assert (
        "private" not in response.headers["location"] and "private" not in response.text
    )
    with SessionLocal() as session:
        assert session.get(GitHubConnection, 1) is None


def test_https_oauth_sets_secure_cookie_and_missing_setup_is_disclosed(
    oauth, monkeypatch
):
    client, _ = oauth
    monkeypatch.setattr(
        get_settings(),
        "github_oauth_callback_url",
        "https://api.example.com/api/auth/github/callback",
    )
    response = client.get("/api/auth/github/login", follow_redirects=False)
    assert "Secure" in response.headers["set-cookie"]
    monkeypatch.setattr(get_settings(), "github_client_secret", "")
    assert not client.get("/api/auth/session").json()["configured"]
    assert (
        client.get("/api/auth/github/login", follow_redirects=False).status_code == 503
    )


def test_session_key_initialization_preserves_other_configuration(
    oauth, monkeypatch, tmp_path
):
    monkeypatch.setattr(auth, "BACKEND_ROOT", tmp_path)
    monkeypatch.setattr(get_settings(), "github_session_key", "")
    (tmp_path / ".env").write_text(
        "GROQ_API_KEY=mock-groq-key\nGITHUB_TOKEN=mock-legacy-token\n"
    )
    auth.initialize()
    first = get_settings().github_session_key
    assert first and "GROQ_API_KEY=mock-groq-key" in (tmp_path / ".env").read_text()
    assert "GITHUB_TOKEN=mock-legacy-token" in (tmp_path / ".env").read_text()
    auth.initialize()
    assert get_settings().github_session_key == first


TOKEN_ORIGIN = {"Origin": "http://localhost:5173"}


def test_pasted_token_connects_without_oauth_and_is_encrypted(oauth, monkeypatch):
    client, provider = oauth
    monkeypatch.setattr(get_settings(), "github_client_id", "")
    monkeypatch.setattr(get_settings(), "github_client_secret", "")
    response = client.post(
        "/api/auth/token",
        json={"token": "  " + provider["token"] + "  "},
        headers=TOKEN_ORIGIN,
    )
    assert response.status_code == 200
    result = response.json()
    assert result["authenticated"] and not result["configured"]
    assert result["user"]["login"] == "workspace-owner" and result["csrf_token"]
    assert (
        provider["token"] not in response.text
        and provider["token"] not in response.headers["set-cookie"]
    )
    assert (
        "HttpOnly" in response.headers["set-cookie"]
        and response.headers["cache-control"] == "no-store"
    )
    assert len(provider["calls"]) == 1 and provider["calls"][0].method == "GET"
    with SessionLocal() as session:
        account = session.get(GitHubConnection, 1)
        assert provider["token"] not in account.encrypted_token
    assert auth.github_token() == provider["token"]
    assert client.get("/api/reviews").status_code == 200
    assert client.post("/api/auth/logout", headers=TOKEN_ORIGIN).status_code == 403
    assert (
        client.post(
            "/api/auth/logout",
            headers={**TOKEN_ORIGIN, "X-CSRF-Token": result["csrf_token"]},
        ).status_code
        == 200
    )
    assert client.get("/api/reviews").status_code == 401


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"token": None},
        {"token": ["private_token_value"]},
        {"token": "private_token_value", "unexpected": "private_token_value"},
        {"token": "short"},
        {"token": "ghp_" + "a" * 300},
        {"token": "ghp_private_token\r\nheader"},
    ],
)
def test_invalid_token_input_never_echoes_credentials(oauth, payload):
    client, provider = oauth
    response = client.post("/api/auth/token", json=payload, headers=TOKEN_ORIGIN)
    assert response.status_code in (400, 422)
    assert "private_token" not in response.text and "aaa" not in response.text
    assert not provider["calls"]
    assert not client.get("/api/auth/session").json()["authenticated"]


@pytest.mark.parametrize("origin", [None, "https://attacker.example"])
def test_token_bootstrap_requires_trusted_origin(oauth, origin):
    client, provider = oauth
    response = client.post(
        "/api/auth/token",
        json={"token": provider["token"]},
        headers={"Origin": origin} if origin else {},
    )
    assert response.status_code == 403 and not provider["calls"]


@pytest.mark.parametrize(
    "status,headers,expected",
    [
        (401, {}, 401),
        (403, {}, 403),
        (403, {"x-ratelimit-remaining": "0"}, 429),
        (429, {}, 429),
        (500, {}, 502),
        (302, {"location": "https://attacker.example"}, 502),
    ],
)
def test_token_provider_failures_do_not_store_or_expose_credentials(
    oauth, status, headers, expected
):
    client, provider = oauth
    provider["user_status"] = status
    provider["user_headers"] = headers
    provider["user"] = {"message": provider["token"]}
    response = client.post(
        "/api/auth/token", json={"token": provider["token"]}, headers=TOKEN_ORIGIN
    )
    assert response.status_code == expected and provider["token"] not in response.text
    with SessionLocal() as session:
        assert session.get(GitHubConnection, 1) is None


def test_token_owner_lock_rotation_and_network_errors(oauth):
    client, provider = oauth
    assert (
        client.post(
            "/api/auth/token", json={"token": provider["token"]}, headers=TOKEN_ORIGIN
        ).status_code
        == 200
    )
    first = client.cookies.get(auth.SESSION_COOKIE)
    assert (
        client.post(
            "/api/auth/token", json={"token": provider["token"]}, headers=TOKEN_ORIGIN
        ).status_code
        == 200
    )
    assert auth.get_session(first) is None
    original_token = auth.github_token()
    provider["user"] = {"id": 999, "login": "other-owner"}
    provider["token"] = "ghp_different_private_credential"
    response = client.post(
        "/api/auth/token", json={"token": provider["token"]}, headers=TOKEN_ORIGIN
    )
    assert response.status_code == 403 and auth.github_token() == original_token
    provider["network_error"] = True
    response = client.post(
        "/api/auth/token", json={"token": provider["token"]}, headers=TOKEN_ORIGIN
    )
    assert response.status_code == 502 and "private" not in response.text
    assert auth.github_token() == original_token
