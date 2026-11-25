from collections import defaultdict
from uuid import UUID

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select

from .errors import AppError
from .exporting import exchange, zip_export
from .material_routes import DB
from .models import Exercise, ExerciseVersion, Tag, VersionTag
from .review import approve, archive_exercise, merge, present, require, save_draft, split
from .schemas import DraftIn, ExchangeOut, ExerciseOut, LibraryOut, MergeIn, RevisionIn, SplitIn, TagIn, TagOut, TagPatch

router = APIRouter()


@router.get("/tags", response_model=list[TagOut])
def list_tags(session: DB):
    return list(session.scalars(select(Tag).order_by(Tag.category, Tag.name, Tag.id)))


@router.post("/tags", response_model=TagOut, status_code=201)
def create_tag(body: TagIn, session: DB):
    tag = Tag(category=body.category, name=body.name.strip())
    session.add(tag)
    session.commit()
    return tag


@router.patch("/tags/{identifier}", response_model=TagOut)
def update_tag(identifier: UUID, body: TagPatch, session: DB):
    tag = require(session, Tag, identifier)
    if body.name is not None:
        tag.name = body.name.strip()
    if body.active is not None:
        tag.active = body.active
    session.commit()
    return tag


@router.get("/exercises", response_model=LibraryOut)
def library(session: DB, q: str = Query("", max_length=200), tag_id: list[UUID] = Query(default_factory=list),
            page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
    query = select(Exercise).join(ExerciseVersion, Exercise.published_version_id == ExerciseVersion.id).where(
        Exercise.status == "approved"
    )
    if q.strip():
        query = query.where(ExerciseVersion.plain_text.icontains(q.strip(), autoescape=True))
    if tag_id:
        tags = list(session.scalars(select(Tag).where(Tag.id.in_(set(tag_id)))))
        if len(tags) != len(set(tag_id)):
            raise AppError("invalid_tags", "部分筛选标签不存在。")
        grouped = defaultdict(list)
        for tag in tags:
            grouped[tag.category].append(tag.id)
        for values in grouped.values():
            query = query.where(select(VersionTag.version_id).where(
                VersionTag.version_id == ExerciseVersion.id, VersionTag.tag_id.in_(values),
            ).exists())
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    rows = list(session.scalars(query.order_by(Exercise.created_at.desc(), Exercise.id.desc())
                               .offset((page - 1) * page_size).limit(page_size)))
    return LibraryOut(items=[present(session, row, published=True) for row in rows],
                      total=total or 0, page=page, page_size=page_size)


@router.post("/exercises/merge", response_model=ExerciseOut)
def merge_questions(data: MergeIn, session: DB):
    result = merge(session, data)
    session.commit()
    return result


def published_exercise(session, identifier):
    row = require(session, Exercise, identifier)
    if row.status != "approved":
        raise AppError("exercise_not_published", "题目尚未发布或已归档。", 404)
    return row


@router.get("/exercises/{identifier}", response_model=ExerciseOut)
def get_exercise(identifier: UUID, session: DB):
    return present(session, published_exercise(session, identifier), published=True)


@router.patch("/exercises/{identifier}/draft", response_model=ExerciseOut)
def draft(identifier: UUID, data: DraftIn, session: DB):
    result = save_draft(session, identifier, data)
    session.commit()
    return result


@router.post("/exercises/{identifier}/approve", response_model=ExerciseOut)
def approve_question(identifier: UUID, data: RevisionIn, session: DB):
    result = approve(session, identifier, data)
    session.commit()
    return result


@router.post("/exercises/{identifier}/split", response_model=list[ExerciseOut])
def split_question(identifier: UUID, data: SplitIn, session: DB):
    result = split(session, identifier, data)
    session.commit()
    return result


@router.post("/exercises/{identifier}/exclude", response_model=ExerciseOut)
def exclude_question(identifier: UUID, data: RevisionIn, session: DB):
    result = archive_exercise(session, identifier, data, exclude=True)
    session.commit()
    return result


@router.post("/exercises/{identifier}/archive", response_model=ExerciseOut)
def archive_question(identifier: UUID, data: RevisionIn, session: DB):
    result = archive_exercise(session, identifier, data, exclude=False)
    session.commit()
    return result


@router.get("/exercises/{identifier}/export", response_model=ExchangeOut,
            responses={200: {"content": {"application/zip": {}}}})
def export_question(identifier: UUID, session: DB, format: str = Query("json", pattern=r"^(json|zip)$")):
    row = published_exercise(session, identifier)
    if format == "zip":
        return StreamingResponse(zip_export(session, row), media_type="application/zip",
                                 headers={"Content-Disposition": f'attachment; filename="exercise-{identifier}.zip"'})
    return exchange(session, row)[0]
