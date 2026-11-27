from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .errors import AppError
from .models import Exercise, ParseRun, Resource, utcnow
from .review import TERMINAL, add_exercise, complete, material_figures, present, preview_for, require, snapshot, upload_figure
from .schemas import AddExerciseIn, CompleteIn, ExerciseOut, FigureAssetOut, ResourceOut, RunIn, RunOut, RunReviewOut, SnapshotOut
from .storage import DOCX_MIME, file_chunks, register, resource_path, source_metadata, store_chunks

router = APIRouter()
DB = Annotated[Session, Depends(get_db)]


def lock_source(session: Session, identifier: UUID) -> Resource:
    resource = session.get(Resource, identifier, with_for_update=True, populate_existing=True)
    if resource is None:
        raise AppError("not_found", "未找到对应记录。", 404)
    if resource.kind != "source":
        raise AppError("invalid_material", "请选择已上传的原始材料。")
    return resource


def checked_filename(name: str | None) -> str:
    filename = (name or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not filename or len(filename) > 240 or any(ord(char) < 32 for char in filename):
        raise AppError("invalid_filename", "文件名无效。")
    return filename


@router.post("/resources", response_model=ResourceOut, status_code=201)
def upload_resource(session: DB, file: Annotated[UploadFile, File()]):
    filename = checked_filename(file.filename)
    stored, metadata = store_chunks(
        file_chunks(file.file), settings().upload_max_bytes, lambda path: source_metadata(path, filename)
    )
    mime, pages = metadata
    resource = register(session, stored, "source", filename, mime, pages)
    session.commit()
    return resource


@router.get("/resources", response_model=list[ResourceOut])
def resources(session: DB, limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0),
              include_deleted: bool = False):
    query = select(Resource).where(Resource.kind == "source")
    if not include_deleted:
        query = query.where(Resource.deleted_at.is_(None))
    return list(session.scalars(query.order_by(Resource.created_at.desc(), Resource.id.desc()).limit(limit).offset(offset)))


@router.delete("/resources/{identifier}", response_model=ResourceOut)
def delete_resource(identifier: UUID, session: DB):
    resource = lock_source(session, identifier)
    if resource.deleted_at is None:
        active_run = select(ParseRun.id).where(
            ParseRun.source_resource_id == resource.id, ParseRun.status.not_in(("succeeded", "failed")),
        ).exists()
        if session.scalar(select(active_run)):
            raise AppError("material_parse_in_progress", "材料正在解析，请等解析结束后再删除。", 409)
        resource.deleted_at = utcnow()
    session.commit()
    return resource


@router.get("/resources/{identifier}/content", response_class=FileResponse,
            responses={200: {"content": {"application/octet-stream": {}}}})
def get_content(identifier: UUID, session: DB):
    resource = require(session, Resource, identifier)
    return FileResponse(
        resource_path(resource), media_type=resource.mime_type, filename=resource.original_name,
        content_disposition_type="inline" if resource.kind in {"source", "asset", "preview"} and resource.mime_type != DOCX_MIME else "attachment",
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.post("/parse-runs", response_model=RunOut, status_code=202)
def create_run(body: RunIn, session: DB):
    parent = require(session, ParseRun, body.parent_run_id) if body.parent_run_id else None
    if not parent and not body.source_resource_id:
        raise AppError("missing_material", "请选择上传的材料。")
    source_id = parent.source_resource_id if parent else body.source_resource_id
    if body.source_resource_id and body.source_resource_id != source_id:
        raise AppError("inconsistent_material", "重试必须关联原材料。")
    resource = lock_source(session, source_id)
    if resource.deleted_at is not None:
        raise AppError("material_deleted", "这份材料已从导入记录删除，请重新导入。", 409)
    if body.mode == "reprocess" and (not parent or not parent.raw_resource_id or body.model_version is not None):
        raise AppError("invalid_reprocess", "重新切题需要既有原始结果。")
    config = {}
    if body.mode == "reprocess":
        config = parent.config
    elif version := body.model_version or (parent.config.get("model_version") if parent else None):
        config["model_version"] = version
    run = ParseRun(
        source_resource_id=source_id, parent_run_id=body.parent_run_id, mode=body.mode, config=config,
        raw_resource_id=parent.raw_resource_id if body.mode == "reprocess" else None,
        raw_entries=parent.raw_entries if body.mode == "reprocess" else {},
    )
    session.add(run)
    session.commit()
    return run


@router.get("/parse-runs", response_model=list[RunOut])
def runs(session: DB, source_id: UUID | None = None, limit: int = Query(100, ge=1, le=200),
         offset: int = Query(0, ge=0), include_deleted: bool = False):
    query = select(ParseRun)
    if not include_deleted:
        query = query.join(Resource, Resource.id == ParseRun.source_resource_id).where(Resource.deleted_at.is_(None))
    if source_id:
        query = query.where(ParseRun.source_resource_id == source_id)
    return list(session.scalars(query.order_by(ParseRun.created_at.desc(), ParseRun.id.desc()).limit(limit).offset(offset)))


@router.get("/parse-runs/{identifier}", response_model=RunOut)
def run_status(identifier: UUID, session: DB):
    return require(session, ParseRun, identifier)


@router.get("/parse-runs/{identifier}/exercises", response_model=RunReviewOut)
def run_exercises(identifier: UUID, session: DB):
    run = require(session, ParseRun, identifier)
    predicted = snapshot(session, run.id, "predicted")
    ground = snapshot(session, run.id, "ground_truth")
    source = require(session, Resource, run.source_resource_id)
    exercises = list(session.scalars(
        select(Exercise).where(Exercise.parse_run_id == run.id, Exercise.status.not_in(TERMINAL))
        .order_by(Exercise.position, Exercise.id)
    ))
    return RunReviewOut(
        run=run, source=source, preview=preview_for(session, run), exercises=[present(session, item, check_duplicate=True) for item in exercises],
        figure_assets=material_figures(session, run, predicted),
        unassigned=predicted.payload["unassigned"] if predicted else [],
        warnings=predicted.payload["warnings"] if predicted else [],
        predicted_snapshot_id=predicted.id if predicted else None, ground_truth_snapshot_id=ground.id if ground else None,
    )


@router.post("/parse-runs/{identifier}/figure-assets", response_model=FigureAssetOut, status_code=201)
def add_figure_asset(identifier: UUID, session: DB, file: Annotated[UploadFile, File()]):
    result = upload_figure(session, identifier, file.file, checked_filename(file.filename))
    session.commit()
    return result


@router.post("/parse-runs/{identifier}/exercises", response_model=ExerciseOut, status_code=201)
def add_question(identifier: UUID, data: AddExerciseIn, session: DB):
    result = add_exercise(session, identifier, data)
    session.commit()
    return result


@router.post("/parse-runs/{identifier}/complete-review", response_model=SnapshotOut)
def complete_review(identifier: UUID, data: CompleteIn, session: DB):
    result = complete(session, identifier, data)
    session.commit()
    return result
