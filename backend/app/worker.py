import logging
import signal
from datetime import timedelta
from threading import Event

import httpx
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .archive import index_archive
from .config import MinerUSettings
from .db import SessionLocal, engine
from .errors import AppError
from .mineru import MinerU
from .models import ParseRun, Resource, Snapshot, utcnow
from .pipeline import VERSION, process
from .review import new_exercise, preview_for, require, source_ref
from .schemas import DraftFields
from .storage import DOCX_MIME, register, resource_path

log = logging.getLogger("digitizer.worker")
ACTIVE = ("queued", "submitting", "parsing", "downloading", "processing")


class Stopping(Exception):
    pass


def run_once(config: MinerUSettings, client: httpx.Client, stop: Event) -> bool:
    remote = MinerU(config, client)
    with SessionLocal() as session:
        run = session.scalar(
            select(ParseRun).where(ParseRun.status.in_(ACTIVE))
            .order_by(ParseRun.started_at.asc().nulls_last(), ParseRun.created_at, ParseRun.id)
            .with_for_update(skip_locked=True).limit(1)
        )
        if run is None:
            return False

        started_here = run.status == "queued"
        if started_here:
            run.started_at = utcnow()
            run.deadline_at = run.started_at + timedelta(seconds=config.mineru_timeout_seconds)
            run.pipeline_version = VERSION
            if run.mode == "parse":
                run.config = remote.run_config() | run.config
                run.status = "submitting"
            else:
                run.status = "processing"
        session.commit()

        def check_deadline():
            if stop.is_set():
                raise Stopping
            remaining = (run.deadline_at - utcnow()).total_seconds() if run.deadline_at else 0
            if remaining <= 0:
                raise AppError("parse_timeout", "解析超过执行截止时间。")
            return min(30.0, remaining)

        try:
            check_deadline()
            work(session, run, remote, started_here, check_deadline, stop)
            log.info("run=%s state=succeeded", run.id)
        except Stopping:
            session.rollback()
        except AppError as exc:
            fail(session, run, exc.code, exc.message)
        except httpx.HTTPStatusError as exc:
            fail(session, run, "mineru_http_error", f"MinerU 请求失败（HTTP {exc.response.status_code}）。")
        except httpx.HTTPError:
            fail(session, run, "mineru_network_error", "连接 MinerU 或传输文件失败。")
        except OSError:
            fail(session, run, "storage_io_error", "无法读取或保存解析文件。")
        except Exception as exc:
            log.error("run=%s processing error=%s", run.id, type(exc).__name__)
            fail(session, run, "pipeline_error", "处理解析结果时发生内部错误。")
        return True


def poll(run, remote, check_deadline, stop):
    transient = 0
    while True:
        check_deadline()
        try:
            result = remote.status(run.provider_task_id, run.id.hex, check_deadline()) or {}
            transient = 0
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code not in {429, 500, 502, 503, 504}:
                raise
            transient += 1
            if transient >= 5:
                raise
            result = {}
        check_deadline()
        if result.get("state") == "failed":
            raise AppError("mineru_failed", "MinerU 报告解析失败。")
        if result.get("state") == "done":
            return result
        remaining = (run.deadline_at - utcnow()).total_seconds()
        stop.wait(min(remote.config.mineru_poll_interval_seconds, max(0, remaining)))


def submit(remote, source, run, check_deadline, stop):
    for attempt in range(3):
        try:
            return remote.request_upload(source.original_name, run.id.hex, run.config, check_deadline())
        except (httpx.ConnectError, httpx.ConnectTimeout):
            if attempt == 2:
                raise
            stop.wait(min(1.0, check_deadline()))



def work(session: Session, run: ParseRun, remote: MinerU, started_here: bool, check_deadline, stop) -> None:
    source = require(session, Resource, run.source_resource_id)
    if not run.raw_resource_id:
        if run.mode != "parse":
            raise AppError("raw_result_missing", "上次执行没有可重用的原始结果。")
        if run.status == "submitting" and started_here:
            batch, url = submit(remote, source, run, check_deadline, stop)
            run.provider_task_id = batch
            session.commit()
            check_deadline()
            remote.upload(url, resource_path(source), check_deadline)
            run.status = "parsing"
            session.commit()
        if not run.provider_task_id:
            raise AppError("submission_interrupted", "上次提交中断。请创建一次新的重试。")
        result = poll(run, remote, check_deadline, stop)
        run.status = "downloading"
        if version := result.get("model_version"):
            if isinstance(version, str):
                run.config = run.config | {"provider_version": version}
        session.commit()
        stored = remote.download(result.get("full_zip_url"), check_deadline)
        raw = register(session, stored, "raw_zip", f"{source.original_name}.mineru.zip", "application/zip")
        run.raw_resource_id = raw.id
        run.status = "processing"
        session.commit()

    docx = source.mime_type == DOCX_MIME
    if not run.raw_entries:
        run.raw_entries = index_archive(session, require(session, Resource, run.raw_resource_id), docx_preview=docx)
        session.commit()
    check_deadline()
    preview = preview_for(session, run) if docx else None
    if docx:
        if preview is None:
            raise AppError("docx_preview_missing", "MinerU 未提供可定位的 DOCX 原文预览。")
        source.page_count = preview.page_count
    predicted = process(session, run.raw_entries, (preview or source).page_count or 1, preview or source, check_deadline)
    derived_ids = {asset["id"] for asset in predicted["derived_assets"]}
    check_deadline()
    for position, item in enumerate(predicted["candidates"], 1):
        exercise = new_exercise(
            session, run, DraftFields(
                question_no=item["question_no"], content_html=item["content_html"],
                answer_html=item["answer_html"], analysis_html=item["analysis_html"],
            ),
            source_ref(run, item["pages"], item["block_ids"], item["boxes"]), position,
            item["key"], item["warnings"], derived_asset_ids=derived_ids,
        )
        item["exercise_id"] = str(exercise.id)
        item["predicted_key"] = exercise.predicted_key
    session.add(Snapshot(parse_run_id=run.id, stage="predicted", payload=predicted))
    check_deadline()
    run.status = "succeeded"
    run.finished_at = utcnow()
    session.commit()


def fail(session: Session, run: ParseRun, code: str, message: str):
    identifier = run.id
    session.rollback()
    run = session.get(ParseRun, identifier)
    stage = run.status
    run.status = "failed"
    run.error = {"code": code, "message": message, "stage": stage}
    run.finished_at = utcnow()
    session.commit()
    log.warning("run=%s state=failed stage=%s code=%s", identifier, stage, code)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    stop = Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    config = MinerUSettings()
    with engine.connect() as lock, httpx.Client(timeout=30) as client:
        if not lock.scalar(text("select pg_try_advisory_lock(1773984011)")):
            log.error("A worker is already running.")
            return
        lock.commit()
        log.info("Worker ready.")
        while not stop.is_set():
            if not run_once(config, client, stop):
                stop.wait(1)


if __name__ == "__main__":
    main()
