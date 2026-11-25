from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Resource(Base):
    __tablename__ = "resources"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    kind: Mapped[str] = mapped_column(String(16), index=True)
    storage_key: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    mime_type: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column()
    original_name: Mapped[str] = mapped_column(Text)
    page_count: Mapped[int | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ParseRun(Base):
    __tablename__ = "parse_runs"
    __table_args__ = (
        CheckConstraint(
            "status in ('queued','submitting','parsing','downloading','processing','succeeded','failed')",
            name="ck_parse_run_status",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    source_resource_id: Mapped[UUID] = mapped_column(ForeignKey("resources.id"), index=True)
    parent_run_id: Mapped[UUID | None] = mapped_column(ForeignKey("parse_runs.id"))
    mode: Mapped[str] = mapped_column(String(12))
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    provider_task_id: Mapped[str | None] = mapped_column(Text)
    raw_resource_id: Mapped[UUID | None] = mapped_column(ForeignKey("resources.id"))
    raw_entries: Mapped[dict] = mapped_column(JSONB, default=dict)
    config: Mapped[dict] = mapped_column(JSONB, default=dict)
    pipeline_version: Mapped[str | None] = mapped_column(String(40))
    error: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Snapshot(Base):
    __tablename__ = "exercise_snapshots"
    __table_args__ = (UniqueConstraint("parse_run_id", "stage"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    parse_run_id: Mapped[UUID] = mapped_column(ForeignKey("parse_runs.id"), index=True)
    stage: Mapped[str] = mapped_column(String(20))
    schema_version: Mapped[str] = mapped_column(String(16), default="1.0")
    payload: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Exercise(Base):
    __tablename__ = "exercises"
    __table_args__ = (Index("ix_exercise_library_order", "status", "created_at", "id"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    source_resource_id: Mapped[UUID] = mapped_column(ForeignKey("resources.id"), index=True)
    parse_run_id: Mapped[UUID] = mapped_column(ForeignKey("parse_runs.id"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="draft")
    position: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    predicted_key: Mapped[str | None] = mapped_column(String(40))
    published_version_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("exercise_versions.id", name="fk_exercise_published", use_alter=True)
    )
    draft_version_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("exercise_versions.id", name="fk_exercise_draft", use_alter=True)
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ExerciseVersion(Base):
    __tablename__ = "exercise_versions"
    __table_args__ = (UniqueConstraint("exercise_id", "revision"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    exercise_id: Mapped[UUID] = mapped_column(ForeignKey("exercises.id"), index=True)
    revision: Mapped[int] = mapped_column()
    review_status: Mapped[str] = mapped_column(String(16), default="draft")
    question_no: Mapped[str | None] = mapped_column(String(40))
    content_html: Mapped[str] = mapped_column(Text)
    answer_html: Mapped[str | None] = mapped_column(Text)
    analysis_html: Mapped[str | None] = mapped_column(Text)
    plain_text: Mapped[str] = mapped_column(Text)
    source_ref: Mapped[dict] = mapped_column(JSONB)
    warnings: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class VersionAsset(Base):
    __tablename__ = "exercise_version_assets"

    version_id: Mapped[UUID] = mapped_column(ForeignKey("exercise_versions.id"), primary_key=True)
    resource_id: Mapped[UUID] = mapped_column(ForeignKey("resources.id"), primary_key=True)
    display_order: Mapped[int] = mapped_column()


class Tag(Base):
    __tablename__ = "tags"
    __table_args__ = (UniqueConstraint("category", "name"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    category: Mapped[str] = mapped_column(String(24))
    name: Mapped[str] = mapped_column(String(100))
    active: Mapped[bool] = mapped_column(default=True)


class VersionTag(Base):
    __tablename__ = "exercise_version_tags"
    __table_args__ = (Index("ix_version_tags_tag", "tag_id", "version_id"),)

    version_id: Mapped[UUID] = mapped_column(ForeignKey("exercise_versions.id"), primary_key=True)
    tag_id: Mapped[UUID] = mapped_column(ForeignKey("tags.id"), primary_key=True)


class ReviewEvent(Base):
    __tablename__ = "review_events"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    parse_run_id: Mapped[UUID] = mapped_column(ForeignKey("parse_runs.id"), index=True)
    exercise_id: Mapped[UUID | None] = mapped_column(ForeignKey("exercises.id"))
    action: Mapped[str] = mapped_column(String(32))
    error_types: Mapped[list] = mapped_column(JSONB, default=list)
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    duration_seconds: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EvaluationRun(Base):
    __tablename__ = "evaluation_runs"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    prediction_snapshot_id: Mapped[UUID] = mapped_column(ForeignKey("exercise_snapshots.id"), index=True)
    ground_truth_snapshot_id: Mapped[UUID] = mapped_column(ForeignKey("exercise_snapshots.id"), index=True)
    evaluator_version: Mapped[str] = mapped_column(String(16))
    metrics: Mapped[dict] = mapped_column(JSONB)
    details: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
