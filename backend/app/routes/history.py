import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.database.models import FixWorkflow, Review, ReviewPublication, ReviewSource
from app.schemas.schemas import ReviewResponse, ReviewFile
from app.services.fix_service import delete_checkpoints
from app.services.review_service import list_reviews, serialize

router = APIRouter(prefix="/api/reviews", tags=["history"])


@router.get("/{review_id}/files", response_model=list[ReviewFile])
def files(review_id: str, db: Session = Depends(get_db)):
    review = db.get(Review, review_id)
    if not review:
        raise HTTPException(404, "Review not found.")
    source = db.get(ReviewSource, review_id)
    if source:
        return [
            {
                key: file[key]
                for key in ("path", "code", "language", "diff")
                if key in file
            }
            for file in source.snapshot["files"]
        ]
    if review.review_type == "code":
        return [
            {
                "path": "snippet",
                "code": review.original_code,
                "language": review.language,
            }
        ]
    raise HTTPException(
        409, "This older multi-file review has no source snapshot. Run a fresh review."
    )


@router.get("", response_model=list[ReviewResponse])
def history(
    search: str = Query("", max_length=250),
    language: str = Query("", max_length=30),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    return list_reviews(db, search, language, limit, offset)


@router.get("/{review_id}", response_model=ReviewResponse)
def detail(review_id: str, db: Session = Depends(get_db)):
    row = db.get(Review, review_id)
    if row is None:
        raise HTTPException(404, "Review not found.")
    return serialize(row)


@router.delete("/{review_id}", status_code=204)
async def delete(review_id: str, db: Session = Depends(get_db)):
    def remove():
        # Serialize deletion with the publisher's atomic claim in SQLite.
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        row = db.get(Review, review_id)
        if row is None:
            raise HTTPException(404, "Review not found.")
        publication = db.get(ReviewPublication, review_id)
        if publication and publication.status in ("Publishing", "Uncertain"):
            raise HTTPException(
                409,
                "Resolve the in-progress GitHub review publication before deleting this review.",
            )
        # Keep completed publication receipts as local audit/deduplication data.
        if publication and publication.status != "Published":
            db.delete(publication)
        source = db.get(ReviewSource, review_id)
        workflow = db.scalar(
            select(FixWorkflow).where(FixWorkflow.review_id == review_id)
        )
        workflow_id = workflow.id if workflow else None
        if workflow:
            db.delete(workflow)
        if source:
            db.delete(source)
        db.delete(row)
        db.commit()
        return workflow_id

    workflow_id = await asyncio.to_thread(remove)
    if workflow_id:
        await delete_checkpoints(workflow_id)
    return Response(status_code=204)
