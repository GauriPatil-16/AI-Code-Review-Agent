"""Browser OAuth and cookie sessions for the existing single-owner workspace.

GitHub credentials are encrypted at rest and used by the existing services and
approved background jobs. A second GitHub account cannot claim this workspace.
"""

import base64
import hashlib
import hmac
import re
import secrets
import time
from urllib.parse import urlencode, urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken
from dotenv import set_key
from sqlalchemy import delete, update
from sqlalchemy.exc import IntegrityError

from app.core.config import BACKEND_ROOT, get_settings
from app.database.db import SessionLocal
from app.database.models import GitHubConnection, GitHubOAuthState, GitHubSession
from app.services.groq_service import ServiceError

SESSION_COOKIE = "review_session"
STATE_COOKIE = "review_oauth_state"


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def initialize():
    settings = get_settings()
    if settings.github_login_required and not settings.github_session_key:
        value = Fernet.generate_key().decode()
        set_key(str(BACKEND_ROOT / ".env"), "GITHUB_SESSION_KEY", value)
        settings.github_session_key = value


def cipher():
    try:
        return Fernet(get_settings().github_session_key.encode())
    except (ValueError, TypeError):
        raise ServiceError(
            "GitHub session encryption is not configured correctly.", 503
        ) from None


def configured():
    settings = get_settings()
    return bool(
        settings.github_client_id
        and settings.github_client_secret
        and settings.github_session_key
    )


def urls():
    settings = get_settings()
    callback, frontend = (
        settings.github_oauth_callback_url,
        settings.frontend_url.rstrip("/"),
    )
    for value in (callback, frontend):
        parsed = urlsplit(value)
        if (
            parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or not parsed.hostname
            or parsed.scheme not in ("http", "https")
            or (
                parsed.scheme == "http"
                and parsed.hostname not in ("localhost", "127.0.0.1", "::1")
            )
        ):
            raise ServiceError(
                "OAuth URLs require HTTPS, or HTTP on loopback for local development.",
                503,
            )
    return callback, frontend


def github_token():
    settings = get_settings()
    if not settings.github_login_required:
        return settings.github_token
    with SessionLocal() as session:
        row = session.get(GitHubConnection, 1)
        if not row:
            return ""
        try:
            return cipher().decrypt(row.encrypted_token.encode()).decode()
        except InvalidToken:
            raise ServiceError(
                "GitHub credentials cannot be unlocked. Restore the session key or sign in again.",
                503,
            ) from None


def get_session(raw_cookie):
    if not raw_cookie or len(raw_cookie) > 200:
        return None
    with SessionLocal() as session:
        row = session.get(GitHubSession, digest(raw_cookie))
        if not row or row.expires_at <= time.time():
            if row:
                session.delete(row)
                session.commit()
            return None
        account = session.get(GitHubConnection, 1)
        if not account:
            return None
        return {
            "csrf_token": row.csrf_token,
            "user": {"login": account.login, "id": account.github_id},
        }


def session_status(raw_cookie):
    settings = get_settings()
    state = get_session(raw_cookie) if settings.github_login_required else None
    callback, frontend = urls()
    return {
        "required": settings.github_login_required,
        "configured": configured(),
        "authenticated": bool(state),
        "user": state["user"] if state else None,
        "csrf_token": state["csrf_token"] if state else None,
        "login_url": callback.rsplit("/", 1)[0] + "/login",
        "callback_url": callback,
        "frontend_url": frontend,
    }


def begin_login():
    if not get_settings().github_login_required or not configured():
        raise ServiceError(
            "Register the GitHub OAuth App and configure its client ID and secret in backend/.env first.",
            503,
        )
    callback, _ = urls()
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    with SessionLocal() as session:
        session.execute(
            delete(GitHubOAuthState).where(GitHubOAuthState.expires_at < time.time())
        )
        session.add(
            GitHubOAuthState(
                id=digest(state),
                encrypted_verifier=cipher().encrypt(verifier.encode()).decode(),
                expires_at=time.time() + 600,
            )
        )
        session.commit()
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    return state, "https://github.com/login/oauth/authorize?" + urlencode(
        {
            "client_id": get_settings().github_client_id,
            "redirect_uri": callback,
            "scope": "repo read:user",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )


def consume_state(state, cookie):
    if (
        not state
        or not re.fullmatch(r"[A-Za-z0-9_-]{43}", state)
        or not cookie
        or not hmac.compare_digest(state.encode(), cookie.encode())
    ):
        raise ServiceError(
            "GitHub login state is invalid or expired. Start sign-in again.", 400
        )
    with SessionLocal() as session:
        row = session.get(GitHubOAuthState, digest(state))
        if not row or row.expires_at <= time.time():
            raise ServiceError(
                "GitHub login state is invalid or expired. Start sign-in again.", 400
            )
        verifier = row.encrypted_verifier
        count = session.execute(
            delete(GitHubOAuthState).where(
                GitHubOAuthState.id == row.id, GitHubOAuthState.expires_at > time.time()
            )
        ).rowcount
        session.commit()
        if count != 1:
            raise ServiceError(
                "This GitHub sign-in was already used. Start again.", 400
            )
    try:
        return cipher().decrypt(verifier.encode()).decode()
    except InvalidToken:
        raise ServiceError("GitHub sign-in expired. Start again.", 400) from None


async def exchange_code(code, verifier):
    if not code or len(code) > 1000:
        raise ServiceError("GitHub did not return a valid authorization code.", 400)
    settings = get_settings()
    callback, _ = urls()
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
            response = await client.post(
                "https://github.com/login/oauth/access_token",
                headers={"Accept": "application/json"},
                data={
                    "client_id": settings.github_client_id,
                    "client_secret": settings.github_client_secret,
                    "code": code,
                    "redirect_uri": callback,
                    "code_verifier": verifier,
                },
            )
            response.raise_for_status()
            result = response.json()
            token = result.get("access_token")
            scopes = set(re.split(r"[, ]+", result.get("scope", "")))
            if (
                result.get("error")
                or not isinstance(token, str)
                or not token
                or result.get("token_type", "").lower() != "bearer"
                or "repo" not in scopes
            ):
                raise ServiceError(
                    "GitHub did not grant the repository access needed for PR changes. Sign in again and authorize the requested access.",
                    403,
                )
            user_response = await client.get(
                "https://api.github.com/user",
                headers={
                    "Authorization": "Bearer " + token,
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
            user_response.raise_for_status()
            user = user_response.json()
            if (
                type(user.get("id")) is not int
                or user["id"] <= 0
                or not re.fullmatch(r"[A-Za-z0-9-]{1,39}", user.get("login", ""))
            ):
                raise ServiceError("GitHub returned an invalid account identity.", 502)
            return token, user
    except (httpx.HTTPError, ValueError, TypeError):
        raise ServiceError(
            "GitHub sign-in could not be completed. Try again; no credential was exposed.",
            502,
        ) from None


async def validate_token(token):
    """Validate a pasted credential without exposing provider bodies or the token."""
    if not re.fullmatch(r"[A-Za-z0-9_]{20,255}", token):
        raise ServiceError("Enter a valid GitHub personal access token.", 400)
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
            response = await client.get(
                "https://api.github.com/user",
                headers={
                    "Authorization": "Bearer " + token,
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
        if response.status_code == 401:
            raise ServiceError(
                "GitHub rejected this token. Check whether it expired or was revoked.",
                401,
            )
        if response.status_code == 429 or (
            response.status_code == 403
            and (
                response.headers.get("x-ratelimit-remaining") == "0"
                or response.headers.get("retry-after")
            )
        ):
            raise ServiceError(
                "GitHub rate limit reached. Wait before connecting again.", 429
            )
        if response.status_code == 403:
            raise ServiceError(
                "GitHub denied access. Check token permissions and organization approval.",
                403,
            )
        if response.status_code != 200:
            raise ServiceError(
                "GitHub could not validate this token. Try again later.", 502
            )
        user = response.json()
        if (
            not isinstance(user, dict)
            or type(user.get("id")) is not int
            or user["id"] <= 0
            or not isinstance(user.get("login"), str)
            or not re.fullmatch(r"[A-Za-z0-9-]{1,39}", user["login"])
        ):
            raise ServiceError("GitHub returned an invalid account identity.", 502)
        return user
    except (httpx.HTTPError, ValueError, TypeError):
        raise ServiceError(
            "Cannot reach GitHub to validate the token. Try again.", 502
        ) from None


def establish_session(token, user, previous_cookie):
    raw, csrf = secrets.token_urlsafe(48), secrets.token_urlsafe(32)
    encrypted = cipher().encrypt(token.encode()).decode()
    try:
        with SessionLocal() as session:
            account = session.get(GitHubConnection, 1)
            if account and account.github_id != user["id"]:
                raise ServiceError(
                    "This local workspace belongs to another GitHub account. Sign in as its owner.",
                    403,
                )
            if account:
                # Compare identity inside the write; an unrelated login cannot replace it.
                session.execute(
                    update(GitHubConnection)
                    .where(
                        GitHubConnection.id == 1,
                        GitHubConnection.github_id == user["id"],
                    )
                    .values(login=user["login"], encrypted_token=encrypted)
                )
            else:
                session.add(
                    GitHubConnection(
                        id=1,
                        github_id=user["id"],
                        login=user["login"],
                        encrypted_token=encrypted,
                    )
                )
            if previous_cookie:
                session.execute(
                    delete(GitHubSession).where(
                        GitHubSession.id == digest(previous_cookie)
                    )
                )
            session.execute(
                delete(GitHubSession).where(GitHubSession.expires_at < time.time())
            )
            session.add(
                GitHubSession(
                    id=digest(raw),
                    csrf_token=csrf,
                    expires_at=time.time()
                    + max(1, min(24, get_settings().github_session_hours)) * 3600,
                )
            )
            session.commit()
    except IntegrityError:
        raise ServiceError(
            "Another sign-in claimed this workspace. Sign in again with its owner account.",
            409,
        ) from None
    return raw


def logout(raw_cookie):
    with SessionLocal() as session:
        session.execute(
            delete(GitHubSession).where(GitHubSession.id == digest(raw_cookie or ""))
        )
        session.commit()
