import asyncio

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from app.routes.fixes import trusted_origin
from app.services import workflow_service, auth_service
from app.core.config import get_settings
from app.schemas.schemas import WorkflowResponse

from app.rag import rag_service
from app.schemas.schemas import (
    CodeRequest,
    IndexRequest,
    IndexResponse,
    PRRequest,
    ReviewResponse,
)
from app.services.groq_service import ServiceError
from app.services.review_service import review_code, review_pull_request

router = APIRouter(tags=["reviews"])


@router.post(
    "/api/review/code/jobs",
    response_model=WorkflowResponse,
    status_code=202,
    dependencies=[Depends(trusted_origin)],
)
async def start_code(request: CodeRequest):
    return await workflow_service.start("code", request)


@router.post(
    "/api/review/github/jobs",
    response_model=WorkflowResponse,
    status_code=202,
    dependencies=[Depends(trusted_origin)],
)
async def start_github(request: PRRequest):
    return await workflow_service.start("github", request)


@router.get("/api/reviews/{review_id}/workflow", response_model=WorkflowResponse | None)
async def workflow_status(review_id: str):
    return await asyncio.to_thread(workflow_service.snapshot, review_id)


@router.get("/api/reviews/{review_id}/events")
async def workflow_events(
    review_id: str,
    request: Request,
    after: int = 0,
    last_event_id: str | None = Header(default=None),
):
    if not await asyncio.to_thread(workflow_service.snapshot, review_id):
        raise HTTPException(404, "Workflow not found.")
    try:
        cursor = max(after, int(last_event_id or 0))
        if cursor < 0:
            raise ValueError
    except ValueError:
        raise HTTPException(422, "Invalid workflow event cursor.") from None

    async def disconnected():
        if await request.is_disconnected():
            return True
        return get_settings().github_login_required and not await asyncio.to_thread(
            auth_service.get_session, request.cookies.get(auth_service.SESSION_COOKIE)
        )

    return StreamingResponse(
        workflow_service.events(review_id, cursor, disconnected),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/review/code", response_model=ReviewResponse)
@router.post("/run", response_model=ReviewResponse)
async def code_review(request: CodeRequest):
    return await review_code(request)


@router.post("/api/review/github", response_model=ReviewResponse)
async def github_review(request: PRRequest):
    return await review_pull_request(request)


@router.post("/api/rag/index", response_model=IndexResponse)
async def index_context(request: IndexRequest):
    if not rag_service.available():
        raise ServiceError("ChromaDB is not installed.", 503)
    try:
        count = await asyncio.to_thread(
            rag_service.index_documents,
            request.repository_id,
            [d.model_dump() for d in request.documents],
        )
        return {"indexed_chunks": count}
    except Exception:
        raise ServiceError(
            "Repository context indexing failed. Check backend storage permissions."
        ) from None
