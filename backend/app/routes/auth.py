import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse

from app.core.config import get_settings
from app.schemas.schemas import AuthSessionResponse, GitHubTokenRequest
from app.services import auth_service as auth
from app.services.groq_service import ServiceError

router = APIRouter(prefix="/api/auth", tags=["GitHub login"])


def cookies(response, name, value, max_age):
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        httponly=True,
        secure=auth.urls()[0].startswith("https:"),
        samesite="lax",
        path="/",
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@router.get("/session", response_model=AuthSessionResponse)
async def status(request: Request):
    result = await asyncio.to_thread(
        auth.session_status, request.cookies.get(auth.SESSION_COOKIE)
    )
    return JSONResponse(
        AuthSessionResponse.model_validate(result).model_dump(),
        headers={"Cache-Control": "no-store"},
    )


@router.get("/github/login")
async def login():
    state, url = await asyncio.to_thread(auth.begin_login)
    return cookies(
        RedirectResponse(url, status_code=302), auth.STATE_COOKIE, state, 600
    )


@router.post("/token", response_model=AuthSessionResponse)
async def connect_token(body: GitHubTokenRequest, request: Request):
    if request.headers.get("origin") not in get_settings().cors_origins:
        raise ServiceError("Connect GitHub from the project's frontend.", 403)
    if not get_settings().github_login_required:
        raise ServiceError(
            "Enable GITHUB_LOGIN_REQUIRED for browser token connections.", 409
        )
    token = body.token.get_secret_value().strip()
    user = await auth.validate_token(token)
    raw = await asyncio.to_thread(
        auth.establish_session, token, user, request.cookies.get(auth.SESSION_COOKIE)
    )
    result = await asyncio.to_thread(auth.session_status, raw)
    return cookies(
        JSONResponse(AuthSessionResponse.model_validate(result).model_dump()),
        auth.SESSION_COOKIE,
        raw,
        max(1, min(24, get_settings().github_session_hours)) * 3600,
    )


@router.get("/github/callback")
async def callback(request: Request):
    query = dict(request.query_params)
    # Authorization codes must not appear in the Uvicorn access log.
    request.scope["query_string"] = b""
    _, frontend = auth.urls()
    try:
        verifier = await asyncio.to_thread(
            auth.consume_state,
            query.get("state"),
            request.cookies.get(auth.STATE_COOKIE),
        )
        if query.get("error"):
            raise ServiceError("GitHub sign-in was cancelled.", 400)
        token, user = await auth.exchange_code(query.get("code"), verifier)
        raw = await asyncio.to_thread(
            auth.establish_session,
            token,
            user,
            request.cookies.get(auth.SESSION_COOKIE),
        )
        response = cookies(
            RedirectResponse(frontend + "/review?tab=github", status_code=303),
            auth.SESSION_COOKIE,
            raw,
            max(1, min(24, get_settings().github_session_hours)) * 3600,
        )
    except ServiceError as error:
        # Never put GitHub error bodies, codes or tokens in redirects.
        reason = (
            "account"
            if "another GitHub account" in str(error)
            else "cancelled"
            if query.get("error")
            else "failed"
        )
        response = RedirectResponse(
            frontend + "/?github_login=" + reason, status_code=303
        )
    response.delete_cookie(
        auth.STATE_COOKIE,
        path="/",
        httponly=True,
        secure=auth.urls()[0].startswith("https:"),
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@router.post("/logout")
async def logout(request: Request):
    await asyncio.to_thread(auth.logout, request.cookies.get(auth.SESSION_COOKIE))
    response = JSONResponse({"authenticated": False})
    response.delete_cookie(
        auth.SESSION_COOKIE,
        path="/",
        httponly=True,
        secure=auth.urls()[0].startswith("https:"),
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"
    return response
