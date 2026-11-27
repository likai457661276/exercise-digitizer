from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from .content import Contents, clean_html
from .errors import AppError
from .models import (
    Exercise, ExerciseVersion, ParseRun, Resource, ReviewEvent, Snapshot, Tag, VersionAsset, VersionTag, utcnow,
)
from .schemas import DraftFields, ExerciseOut, FigureAssetOut
from .storage import file_chunks, image_mime, register, resource_path, store_chunks

TERMINAL = {"replaced", "excluded", "archived"}


def require(session: Session, model, identifier):
    row = session.get(model, identifier)
    if row is None:
        raise AppError("not_found", "未找到对应记录。", 404)
    return row


def lock_run(session: Session, run_id: UUID) -> ParseRun:
    run = session.get(ParseRun, run_id, with_for_update=True, populate_existing=True)
    if run is None:
        raise AppError("not_found", "未找到解析执行。", 404)
    return run


def snapshot(session: Session, run_id: UUID, stage: str) -> Snapshot | None:
    return session.scalar(select(Snapshot).where(Snapshot.parse_run_id == run_id, Snapshot.stage == stage))


def solution_asset_ids(predicted: Snapshot | None) -> set[str]:
    return set(predicted.payload.get("solution_asset_ids", [])) if predicted else set()


def material_figure_ids(session: Session, run: ParseRun, predicted: Snapshot | None) -> set[str]:
    available = {entry["id"] for entry in run.raw_entries.values() if entry["kind"] == "asset"}
    if predicted:
        available.update(entry["id"] for entry in predicted.payload.get("derived_assets", []))
        available.update(session.scalars(select(ReviewEvent.details["asset_id"].as_string()).where(
            ReviewEvent.parse_run_id == run.id, ReviewEvent.action == "upload_figure",
        )))
    return available


def material_figures(session: Session, run: ParseRun, predicted: Snapshot | None) -> list[FigureAssetOut]:
    available = material_figure_ids(session, run, predicted)
    protected = solution_asset_ids(predicted)
    rows = session.scalars(select(Resource).where(Resource.id.in_(list(map(UUID, available))))
                           .order_by(Resource.original_name, Resource.id))
    return [FigureAssetOut(id=row.id, name=row.original_name, solution_only=str(row.id) in protected) for row in rows]


def upload_figure(session: Session, run_id: UUID, source, name: str) -> FigureAssetOut:
    run = reviewable(session, run_id, allow_completed=True)
    stored, mime = store_chunks(file_chunks(source), 20 * 1024 * 1024, image_mime)
    asset = register(session, stored, "asset", name, mime)
    event(session, run.id, None, "upload_figure", asset_id=str(asset.id))
    return FigureAssetOut(id=asset.id, name=asset.original_name)


def preview_for(session: Session, run: ParseRun) -> Resource | None:
    entries = [entry for entry in run.raw_entries.values() if entry["kind"] == "preview"]
    if len(entries) == 1:
        return session.get(Resource, UUID(entries[0]["id"]))
    return None



def reviewable(session: Session, run_id: UUID, allow_completed: bool = False) -> ParseRun:
    run = lock_run(session, run_id)
    if run.status != "succeeded":
        raise AppError("run_not_ready", "请等待解析完成。", 409)
    if not allow_completed and snapshot(session, run_id, "ground_truth"):
        raise AppError("review_completed", "本次材料已完成审核。", 409)
    return run


def event(session: Session, run_id: UUID, exercise_id: UUID | None, action: str, note=None, **details):
    if note and note.note.strip():
        details["note"] = note.note.strip()
    record = ReviewEvent(
        parse_run_id=run_id, exercise_id=exercise_id, action=action,
        error_types=list(dict.fromkeys(note.error_types)) if note else [],
        duration_seconds=note.duration_seconds if note else 0, details=details,
    )
    session.add(record)
    return record


def source_ref(run: ParseRun, pages: list[int], block_ids=(), boxes=None) -> dict:
    return {
        "resource_id": str(run.source_resource_id), "parse_run_id": str(run.id),
        "pages": sorted(set(pages)), "block_ids": list(dict.fromkeys(block_ids)),
        "boxes": boxes or {},
    }


def assets_for(session: Session, version: ExerciseVersion) -> list[Resource]:
    return list(session.scalars(
        select(Resource).join(VersionAsset, Resource.id == VersionAsset.resource_id)
        .where(VersionAsset.version_id == version.id).order_by(VersionAsset.display_order)
    ))


def tags_for(session: Session, version: ExerciseVersion) -> list[Tag]:
    return list(session.scalars(
        select(Tag).join(VersionTag, Tag.id == VersionTag.tag_id)
        .where(VersionTag.version_id == version.id).order_by(Tag.category, Tag.name, Tag.id)
    ))


def version_for(session: Session, exercise: Exercise, published: bool = False) -> ExerciseVersion:
    version_id = exercise.published_version_id if published else exercise.draft_version_id or exercise.published_version_id
    if version_id is None:
        raise AppError("version_missing", "这道题没有可读取的版本。", 404)
    return require(session, ExerciseVersion, version_id)


def duplicate(session: Session, exercise: Exercise, version: ExerciseVersion) -> bool:
    source = require(session, Resource, exercise.source_resource_id)
    if not version.question_no and not version.plain_text:
        return False
    matching = []
    if version.question_no:
        matching.append(ExerciseVersion.question_no == version.question_no)
    if version.plain_text:
        matching.append(ExerciseVersion.plain_text == version.plain_text)
    return bool(session.scalar(select(Exercise.id)
        .join(Resource, Exercise.source_resource_id == Resource.id)
        .join(ExerciseVersion, Exercise.published_version_id == ExerciseVersion.id)
        .where(Resource.sha256 == source.sha256, Exercise.parse_run_id != exercise.parse_run_id,
               Exercise.status == "approved", or_(*matching)).limit(1)))


def present(session: Session, exercise: Exercise, version: ExerciseVersion | None = None,
            *, published=False, check_duplicate=False) -> ExerciseOut:
    version = version or version_for(session, exercise, published)
    return ExerciseOut.model_validate({
        "id": exercise.id, "version_id": version.id,
        "revision": version.revision if published else exercise.revision,
        "position": exercise.position, "status": exercise.status, "review_status": version.review_status,
        "question_no": version.question_no, "content_html": version.content_html,
        "answer_html": version.answer_html, "analysis_html": version.analysis_html,
        "tag_ids": [tag.id for tag in tags_for(session, version)], "assets": assets_for(session, version),
        "source": version.source_ref, "warnings": version.warnings, "predicted_key": exercise.predicted_key,
        "possible_duplicate": check_duplicate and duplicate(session, exercise, version),
    })


def create_version(session: Session, run: ParseRun, exercise: Exercise, fields: DraftFields, reference: dict,
                   warnings=(), *, derived_asset_ids=None) -> ExerciseVersion:
    parts = [clean_html(value) if value is not None else None for value in
             (fields.content_html, fields.answer_html, fields.analysis_html)]
    contexts = [Contents(value) for value in parts if value is not None]
    if any(context.invalid_images for context in contexts):
        raise AppError("invalid_asset_reference", "图片须引用当前材料的已归档附件。")
    asset_ids = list(dict.fromkeys(asset for context in contexts for asset in context.assets))
    prediction = snapshot(session, run.id, "predicted") if asset_ids and derived_asset_ids is None else None
    available = material_figure_ids(session, run, prediction) | (derived_asset_ids or set())
    if any(str(asset) not in available for asset in asset_ids):
        raise AppError("invalid_asset_reference", "图片须引用当前材料的已归档附件。")
    tags = list(dict.fromkeys(fields.tag_ids))
    if tags and len(list(session.scalars(select(Tag.id).where(Tag.id.in_(tags))))) != len(tags):
        raise AppError("invalid_tags", "部分标签不存在。")
    version = ExerciseVersion(
        exercise_id=exercise.id, revision=exercise.revision, question_no=fields.question_no,
        content_html=parts[0], answer_html=parts[1], analysis_html=parts[2],
        plain_text=contexts[0].plain_text, source_ref=reference, warnings=list(warnings),
    )
    session.add(version)
    session.flush()
    session.add_all(VersionAsset(version_id=version.id, resource_id=asset_id, display_order=index)
                    for index, asset_id in enumerate(asset_ids))
    session.add_all(VersionTag(version_id=version.id, tag_id=tag_id) for tag_id in tags)
    exercise.draft_version_id = version.id
    session.flush()
    return version


def new_exercise(session: Session, run: ParseRun, fields: DraftFields, reference: dict, position: int,
                 predicted_key=None, warnings=(), *, derived_asset_ids=None) -> Exercise:
    exercise = Exercise(
        source_resource_id=run.source_resource_id, parse_run_id=run.id, position=position, predicted_key=predicted_key,
    )
    session.add(exercise)
    session.flush()
    create_version(session, run, exercise, fields, reference, warnings, derived_asset_ids=derived_asset_ids)
    return exercise


def get_mutable(session: Session, identifier: UUID, revision: int, *, structural=False):
    original = require(session, Exercise, identifier)
    run = reviewable(session, original.parse_run_id, allow_completed=not structural)
    current = session.get(Exercise, identifier, with_for_update=True, populate_existing=True)
    if current.status in TERMINAL or (structural and current.status != "draft"):
        raise AppError("exercise_not_editable", "当前题目状态无法执行这项操作。", 409)
    if current.revision != revision:
        raise AppError("revision_conflict", "题目已更新，请重新载入后再保存。", 409)
    return run, current


def save_draft(session: Session, identifier: UUID, data) -> ExerciseOut:
    run, exercise = get_mutable(session, identifier, data.revision)
    previous = version_for(session, exercise)
    exercise.revision += 1
    version = create_version(session, run, exercise, data, previous.source_ref, previous.warnings)
    event(session, run.id, exercise.id, "save", data, revision=version.revision)
    return present(session, exercise, version)


def add_exercise(session: Session, identifier: UUID, data) -> ExerciseOut:
    run = reviewable(session, identifier)
    material = preview_for(session, run) or require(session, Resource, run.source_resource_id)
    page_count = material.page_count or 1
    if any(not 1 <= page <= page_count for page in data.pages):
        raise AppError("invalid_source_page", "来源页码超出材料范围。")
    position = session.scalar(select(func.max(Exercise.position)).where(Exercise.parse_run_id == run.id)) or 0
    exercise = new_exercise(session, run, data, source_ref(run, data.pages), position + 1)
    event(session, run.id, exercise.id, "add", data)
    return present(session, exercise)


def split(session: Session, identifier: UUID, data) -> list[ExerciseOut]:
    run, exercise = get_mutable(session, identifier, data.revision, structural=True)
    previous = version_for(session, exercise)
    session.execute(update(Exercise).where(Exercise.parse_run_id == run.id, Exercise.position > exercise.position)
                    .values(position=Exercise.position + len(data.parts) - 1))
    exercise.status = "replaced"
    results = []
    for index, part in enumerate(data.parts):
        created = new_exercise(session, run, part, previous.source_ref, exercise.position + index)
        results.append(present(session, created))
    event(session, run.id, exercise.id, "split", data, old_ids=[str(exercise.id)],
          new_ids=[str(item.id) for item in results])
    return results


def merge(session: Session, data) -> ExerciseOut:
    run, first = get_mutable(session, data.first_id, data.first_revision, structural=True)
    second = require(session, Exercise, data.second_id)
    if second.parse_run_id != run.id or second.id == first.id:
        raise AppError("not_adjacent", "只能合并同一次执行中的相邻草稿。", 409)
    _, second = get_mutable(session, second.id, data.second_revision, structural=True)
    pair = sorted((first, second), key=lambda item: (item.position, item.id))
    left, right = pair
    between = session.scalar(select(Exercise.id).where(
        Exercise.parse_run_id == run.id, Exercise.position > left.position, Exercise.position < right.position,
        Exercise.status.not_in(TERMINAL),
    ).limit(1))
    if between or left.position == right.position:
        raise AppError("not_adjacent", "只能合并同一次执行中的相邻草稿。", 409)
    lref, rref = (version_for(session, which).source_ref for which in pair)
    reference = source_ref(run, lref["pages"] + rref["pages"],
                           lref["block_ids"] + rref["block_ids"], lref["boxes"] | rref["boxes"])
    merged = new_exercise(session, run, data.result, reference, left.position)
    left.status = right.status = "replaced"
    event(session, run.id, merged.id, "merge", data, old_ids=[str(left.id), str(right.id)], new_ids=[str(merged.id)])
    return present(session, merged)


def approve(session: Session, identifier: UUID, data) -> ExerciseOut:
    original = require(session, Exercise, identifier)
    reviewable(session, original.parse_run_id, allow_completed=True)
    existing = session.scalar(select(ExerciseVersion).where(
        ExerciseVersion.exercise_id == identifier, ExerciseVersion.revision == data.revision,
        ExerciseVersion.review_status == "published",
    ))
    if existing:
        return present(session, original, existing, published=True)
    run, exercise = get_mutable(session, identifier, data.revision)
    version = version_for(session, exercise)
    content = Contents(version.content_html)
    if not content.plain_text and not content.assets:
        raise AppError("empty_question", "请补全题干后再确认。")
    if prediction := snapshot(session, run.id, "predicted"):
        if solution_asset_ids(prediction).intersection(map(str, content.assets)):
            raise AppError("solution_figure_in_stem", "题干包含解图，请将解图移入答案或解析后再确认。")
        if not content.assets and exercise.predicted_key and any(
            candidate.get("exercise_id") == str(exercise.id) and candidate.get("base_figure_pending")
            for candidate in prediction.payload["candidates"]
        ):
            raise AppError("missing_base_figure", "请核对并补充作图题的底图后再确认。")
    for asset in assets_for(session, version):
        resource_path(asset)
    tags = tags_for(session, version)
    if any(not tag.active for tag in tags) or not {"subject", "grade"}.issubset({tag.category for tag in tags}):
        raise AppError("required_tags", "请选择有效的学科和年级标签。")
    version.review_status = "published"
    exercise.status = "approved"
    exercise.published_version_id = version.id
    exercise.draft_version_id = None
    event(session, run.id, exercise.id, "approve", data, version_id=str(version.id))
    return present(session, exercise, version, published=True)


def archive_exercise(session: Session, identifier: UUID, data, *, exclude: bool) -> ExerciseOut:
    if exclude:
        run, exercise = get_mutable(session, identifier, data.revision, structural=True)
    else:
        original = require(session, Exercise, identifier)
        run = reviewable(session, original.parse_run_id, allow_completed=True)
        exercise = session.get(Exercise, identifier, with_for_update=True, populate_existing=True)
        if exercise.status != "approved":
            raise AppError("exercise_not_published", "请使用排除操作来处置草稿。", 409)
        if version_for(session, exercise, published=True).revision != data.revision:
            raise AppError("revision_conflict", "已发布版本有更新，请重新载入。", 409)
    exercise.status = "excluded" if exclude else "archived"
    event(session, run.id, exercise.id, "exclude" if exclude else "archive", data)
    return present(session, exercise)


def complete(session: Session, run_id: UUID, data) -> Snapshot:
    run = reviewable(session, run_id, allow_completed=True)
    if previous := snapshot(session, run_id, "ground_truth"):
        return previous
    predicted = snapshot(session, run_id, "predicted")
    exercise_rows = list(session.scalars(select(Exercise).where(Exercise.parse_run_id == run_id)
                                        .order_by(Exercise.position, Exercise.id)))
    if any(row.status == "draft" or row.draft_version_id for row in exercise_rows if row.status not in TERMINAL):
        raise AppError("pending_exercises", "请处置剩余草稿再完成审核。", 409)
    confirmed = [present(session, row, published=True).model_dump(mode="json")
                 for row in exercise_rows if row.status == "approved"]
    assigned = {item["id"]: {asset["id"] for asset in item["assets"]} for item in confirmed}
    dispositions = dict(data.disposition)
    for block in predicted.payload["unassigned"]:
        block_id, asset_id = block["id"], block["asset_id"]
        choice = dispositions.get(block_id)
        if choice == "exclude":
            continue
        if choice in assigned:
            if asset_id and asset_id in assigned[choice]:
                continue
            owner = next(item for item in confirmed if item["id"] == choice)
            block_text = " ".join(block["text"].split())
            if not asset_id and block["kind"] != "empty_page" and block_text and (
                block_text in Contents(owner["content_html"]).plain_text
            ):
                continue
        if asset_id and choice is None:
            if owner := next((owner for owner, assets in assigned.items() if asset_id in assets), None):
                dispositions[block_id] = owner
                continue
        raise AppError("pending_blocks", "请归属或排除所有未分配内容。", 409)
    event(session, run.id, None, "complete", data)
    session.flush()
    events = list(session.scalars(select(ReviewEvent).where(ReviewEvent.parse_run_id == run.id)
                                  .order_by(ReviewEvent.created_at, ReviewEvent.id)))
    now = utcnow()
    truth = Snapshot(parse_run_id=run.id, stage="ground_truth", payload={
        "exercises": confirmed, "disposition": dispositions,
        "excluded_ids": [str(row.id) for row in exercise_rows if row.status == "excluded"],
        "events": [
            {"exercise_id": str(item.exercise_id) if item.exercise_id else None, "action": item.action,
             "errors": item.error_types, "details": item.details, "duration_seconds": item.duration_seconds}
            for item in events
        ],
        "wall_seconds": int((now - events[0].created_at).total_seconds()) + events[0].duration_seconds,
    })
    session.add(truth)
    session.flush()
    return truth
