from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

Category = Literal["subject", "stage", "grade", "knowledge", "type", "difficulty"]
ErrorKind = Literal["missing", "duplicate", "boundary", "text", "formula", "figure", "asset", "render"]


class ErrorResponse(BaseModel):
    code: str
    message: str
    request_id: str


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ResourceOut(ORMModel):
    id: UUID
    kind: str
    original_name: str
    mime_type: str
    sha256: str
    size: int
    page_count: int | None
    created_at: datetime
    deleted_at: datetime | None = None


class RunIn(BaseModel):
    source_resource_id: UUID | None = None
    parent_run_id: UUID | None = None
    mode: Literal["parse", "reprocess"] = "parse"
    model_version: Literal["vlm", "pipeline"] | None = None


class RunOut(ORMModel):
    id: UUID
    source_resource_id: UUID
    parent_run_id: UUID | None
    mode: str
    status: str
    provider_task_id: str | None
    raw_resource_id: UUID | None
    config: dict[str, Any]
    pipeline_version: str | None
    error: dict[str, Any] | None
    created_at: datetime
    started_at: datetime | None
    deadline_at: datetime | None
    finished_at: datetime | None


class TagIn(BaseModel):
    category: Category
    name: str = Field(min_length=1, max_length=100, pattern=r"\S")


class TagPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100, pattern=r"\S")
    active: bool | None = None


class TagOut(ORMModel):
    id: UUID
    category: Category
    name: str
    active: bool


class DraftFields(BaseModel):
    question_no: str | None = Field(default=None, max_length=40)
    content_html: str = Field(max_length=300_000)
    answer_html: str | None = Field(default=None, max_length=300_000)
    analysis_html: str | None = Field(default=None, max_length=300_000)
    tag_ids: list[UUID] = Field(default_factory=list, max_length=100)


class ReviewNote(BaseModel):
    error_types: list[ErrorKind] = Field(default_factory=list, max_length=8)
    note: str = Field(default="", max_length=2000)
    duration_seconds: int = Field(default=0, ge=0, le=3600)


class DraftIn(DraftFields, ReviewNote):
    revision: int = Field(ge=1)


class AddExerciseIn(DraftFields, ReviewNote):
    pages: list[int] = Field(default_factory=list, max_length=200)


class RevisionIn(ReviewNote):
    revision: int = Field(ge=1)


class SplitIn(RevisionIn):
    parts: list[DraftFields] = Field(min_length=2, max_length=20)


class MergeIn(ReviewNote):
    first_id: UUID
    first_revision: int = Field(ge=1)
    second_id: UUID
    second_revision: int = Field(ge=1)
    result: DraftFields


class CompleteIn(ReviewNote):
    disposition: dict[str, str] = Field(default_factory=dict)


class SourceRef(BaseModel):
    resource_id: UUID
    parse_run_id: UUID
    pages: list[int]
    block_ids: list[str]
    boxes: dict[str, list[float]] = Field(default_factory=dict)


class ExerciseOut(BaseModel):
    id: UUID
    version_id: UUID
    revision: int
    position: int
    status: str
    review_status: str
    question_no: str | None
    content_html: str
    answer_html: str | None
    analysis_html: str | None
    tag_ids: list[UUID]
    assets: list[ResourceOut]
    source: SourceRef
    warnings: list[str]
    predicted_key: str | None
    possible_duplicate: bool = False


class LibraryOut(BaseModel):
    items: list[ExerciseOut]
    total: int
    page: int
    page_size: int


class BlockOut(BaseModel):
    id: str
    page: int
    kind: str
    text: str = ""
    caption: str = ""
    asset_id: UUID | None = None
    box: list[float] | None = None


class FigureAssetOut(BaseModel):
    id: UUID
    name: str
    solution_only: bool = False


class RunReviewOut(BaseModel):
    run: RunOut
    source: ResourceOut
    preview: ResourceOut | None = None
    exercises: list[ExerciseOut]
    figure_assets: list[FigureAssetOut] = Field(default_factory=list)
    unassigned: list[BlockOut]
    warnings: list[str]
    predicted_snapshot_id: UUID | None = None
    ground_truth_snapshot_id: UUID | None = None


class SnapshotOut(ORMModel):
    id: UUID
    parse_run_id: UUID
    stage: str
    schema_version: str
    payload: dict[str, Any]
    created_at: datetime


class ExchangeOut(BaseModel):
    schema_version: Literal["1.0"] = "1.0"
    id: UUID
    version_id: UUID
    revision: int
    question_no: str | None
    content_html: str
    answer_html: str | None
    analysis_html: str | None
    assets: list[dict[str, Any]]
    source: SourceRef
    tags: list[TagOut]
    status: str


class TagUpdateOut(BaseModel):
    tags: list[TagOut]


class QualityCount(BaseModel):
    correct: int = Field(ge=0)
    total: int = Field(ge=0)

    @model_validator(mode="after")
    def check_total(self):
        if self.correct > self.total:
            raise ValueError("correct cannot exceed total")
        return self


class MatchIn(BaseModel):
    predicted_keys: list[str] = Field(default_factory=list)
    ground_truth_ids: list[UUID] = Field(default_factory=list)
    boundary_correct: bool | None = None
    content_correct: bool | None = None
    render_correct: bool | None = None
    reviewed_complete_count: int | None = Field(default=None, ge=0)
    formula: QualityCount | None = None
    figure: QualityCount | None = None
    error_types: list[ErrorKind] = Field(default_factory=list)


class EvaluationIn(BaseModel):
    prediction_snapshot_id: UUID
    ground_truth_snapshot_id: UUID
    matches: list[MatchIn] | None = None


class EvaluationOut(ORMModel):
    id: UUID
    prediction_snapshot_id: UUID
    ground_truth_snapshot_id: UUID
    evaluator_version: str
    metrics: dict[str, Any]
    details: dict[str, Any]
    created_at: datetime


class EvaluationOptions(BaseModel):
    predictions: list[SnapshotOut]
    standards: list[SnapshotOut]
