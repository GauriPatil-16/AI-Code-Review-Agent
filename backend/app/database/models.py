from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import DateTime, JSON, String, Text, Float, Boolean, Integer
from sqlalchemy.orm import Mapped, mapped_column

from app.database.db import Base


class GitHubConnection(Base):
    """One GitHub owner per local workspace; credentials never reach the browser."""

    __tablename__ = "github_connection"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    github_id: Mapped[int] = mapped_column(Integer)
    login: Mapped[str] = mapped_column(String)
    encrypted_token: Mapped[str] = mapped_column(Text)


class GitHubSession(Base):
    __tablename__ = "github_sessions"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    csrf_token: Mapped[str] = mapped_column(String)
    expires_at: Mapped[float] = mapped_column(Float)


class GitHubOAuthState(Base):
    __tablename__ = "github_oauth_states"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    encrypted_verifier: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[float] = mapped_column(Float)


class Review(Base):
    __tablename__ = "reviews"
    id: Mapped[str] = mapped_column(
        String, primary_key=True, default=lambda: str(uuid4())
    )
    title: Mapped[str] = mapped_column(String(300))
    language: Mapped[str] = mapped_column(String(30))
    review_type: Mapped[str] = mapped_column(String(20))
    source_reference: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[str] = mapped_column(Text)
    original_code: Mapped[str] = mapped_column(Text)
    improved_code: Mapped[str] = mapped_column(Text)
    findings: Mapped[list] = mapped_column(JSON)
    warnings: Mapped[list] = mapped_column(JSON)
    context_sources: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc)
    )


class ReviewSource(Base):
    """Immutable inputs retained separately to avoid changing existing review rows."""

    __tablename__ = "review_sources"
    review_id: Mapped[str] = mapped_column(String, primary_key=True)
    snapshot: Mapped[dict] = mapped_column(JSON)


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    mode: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, default="Running")
    started_at: Mapped[float] = mapped_column(Float)
    finished_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class WorkflowEvent(Base):
    __tablename__ = "workflow_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String, index=True)
    timestamp: Mapped[float] = mapped_column(Float)
    payload: Mapped[dict] = mapped_column(JSON)


class ReviewPublication(Base):
    """One immutable, explicitly approved GitHub review per saved review."""

    __tablename__ = "review_publications"
    review_id: Mapped[str] = mapped_column(String, primary_key=True)
    status: Mapped[str] = mapped_column(String, default="Preview")
    proposal: Mapped[dict] = mapped_column(JSON)
    proposal_hash: Mapped[str] = mapped_column(String)
    approved_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    approved_at: Mapped[str | None] = mapped_column(String, nullable=True)
    github_review_id: Mapped[str | None] = mapped_column(String, nullable=True)
    github_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class FixWorkflow(Base):
    __tablename__ = "fix_workflows"
    id: Mapped[str] = mapped_column(
        String, primary_key=True, default=lambda: str(uuid4())
    )
    review_id: Mapped[str] = mapped_column(String, unique=True, index=True)
    status: Mapped[str] = mapped_column(String, default="Analyzing")
    proposal: Mapped[dict] = mapped_column(JSON, default=dict)
    proposal_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    decision: Mapped[str | None] = mapped_column(String, nullable=True)
    publish_mode: Mapped[str] = mapped_column(
        String, default="fix_pr", server_default="fix_pr"
    )
    approved_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    approved_at: Mapped[str | None] = mapped_column(String, nullable=True)
    branch: Mapped[str | None] = mapped_column(String, nullable=True)
    commit_sha: Mapped[str | None] = mapped_column(String, nullable=True)
    merge_target: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    merge_commit_sha: Mapped[str | None] = mapped_column(String, nullable=True)
    merge_requested: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0"
    )
    git_identity: Mapped[dict] = mapped_column(JSON, default=dict)
    pr_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    lease_until: Mapped[float] = mapped_column(Float, default=0)
    lease_owner: Mapped[str | None] = mapped_column(String, nullable=True)
    finished: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(timezone.utc)
    )
