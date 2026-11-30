import asyncio
import hmac
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.database.db import init_db
from app.routes import assistant, auth, dashboard, fixes, github, history, review
from app.services import auth_service, workflow_service
from app.services.fix_service import worker
from app.services.groq_service import ServiceError


@asynccontextmanager
async def lifespan(app):
    init_db()
    await asyncio.to_thread(auth_service.initialize)
    await asyncio.to_thread(workflow_service.recover)
    task = asyncio.create_task(worker()) if get_settings().fix_worker_enabled else None
    try:
        yield
    finally:
        await workflow_service.shutdown()
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(title="AI Code Review Agent", version="1.0.0", lifespan=lifespan)


@app.middleware("http")
async def request_limit(request: Request, call_next):
    public = {
        "/api/auth/session",
        "/api/auth/github/login",
        "/api/auth/github/callback",
        "/api/auth/token",
        "/api/webhooks/github",
    }
    protected = request.url.path.startswith("/api/") or request.url.path == "/run"
    if (
        get_settings().github_login_required
        and protected
        and request.url.path not in public
        and request.method != "OPTIONS"
    ):
        state = await asyncio.to_thread(
            auth_service.get_session, request.cookies.get(auth_service.SESSION_COOKIE)
        )
        if not state:
            return JSONResponse(
                status_code=401,
                content={
                    "detail": "Connect GitHub to continue.",
                    "code": "github_session_expired",
                },
                headers={"Cache-Control": "no-store"},
            )
        if request.method not in ("GET", "HEAD") and (
            request.headers.get("origin") not in get_settings().cors_origins
            or not hmac.compare_digest(
                request.headers.get("x-csrf-token", "").encode(),
                state["csrf_token"].encode(),
            )
        ):
            return JSONResponse(
                status_code=403,
                content={
                    "detail": "The sign-in session could not authorize this request. Refresh the app and try again."
                },
            )
        request.state.github_user = state["user"]
    # Bound streamed and chunked bodies as well as Content-Length requests.
    if request.method in ("POST", "PUT", "PATCH"):
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 1_500_000:
                return JSONResponse(
                    status_code=413, content={"detail": "Request body exceeds 1.5 MB."}
                )
        request._body = bytes(body)
    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type", "Last-Event-ID", "X-CSRF-Token"],
)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, error: RequestValidationError):
    if request.url.path == "/api/auth/token":
        # Pydantic's default response includes rejected input, possibly a credential.
        return JSONResponse(
            status_code=422,
            content={
                "detail": "Provide a GitHub personal access token in the token field."
            },
            headers={"Cache-Control": "no-store"},
        )
    return await request_validation_exception_handler(request, error)


@app.exception_handler(ServiceError)
async def service_error(request: Request, error: ServiceError):
    return JSONResponse(
        status_code=error.status_code,
        content={"detail": str(error)},
        headers={"Cache-Control": "no-store"}
        if request.url.path == "/api/auth/token"
        else None,
    )


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": "1.0.0"}


for router in (
    review.router,
    assistant.router,
    github.router,
    history.router,
    dashboard.router,
    fixes.router,
    auth.router,
):
    app.include_router(router)
