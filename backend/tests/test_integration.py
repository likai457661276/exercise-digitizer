import io
import os
from datetime import timedelta
from threading import Event
from uuid import UUID, uuid4
from zipfile import ZipFile

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app import db, worker
from app.config import MinerUSettings, settings
from app.main import app
from app.models import ParseRun, utcnow
from test_core import result_zip


@pytest.fixture
def integration(monkeypatch, tmp_path):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("set TEST_DATABASE_URL to a disposable PostgreSQL database")
    schema = f"digitizer_test_{uuid4().hex}"
    setup = create_engine(url)
    with setup.begin() as connection:
        connection.execute(text(f"create schema {schema}"))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(db, "engine", engine)
    monkeypatch.setattr(db, "SessionLocal", factory)
    monkeypatch.setattr(worker, "SessionLocal", factory)
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "files"))
    settings.cache_clear()
    try:
        command.upgrade(Config("alembic.ini"), "head")
        with TestClient(app) as client:
            yield client, factory
        command.check(Config("alembic.ini"))
        command.downgrade(Config("alembic.ini"), "base")
    finally:
        settings.cache_clear()
        engine.dispose()
        with setup.begin() as connection:
            connection.execute(text(f"drop schema {schema} cascade"))
        setup.dispose()


def send(client, method, path, status=200, **kwargs):
    response = client.request(method, "/api/v1" + path, **kwargs)
    assert response.status_code == status, response.text[:500]
    return response.json()


def source_pdf() -> bytes:
    stream = io.BytesIO()
    with Image.new("RGB", (150, 200), color="white") as page:
        page.save(stream, "PDF", save_all=True, append_images=[page.copy()])
    return stream.getvalue()


def provider(request):
    path = request.url.path
    if path.endswith("file-urls/batch"):
        return httpx.Response(200, json={"code": 0, "data": {
            "batch_id": "simulated-batch", "file_urls": ["https://files.example/source"],
        }})
    if path.endswith("source"):
        assert request.read().startswith(b"%PDF-")
        return httpx.Response(200)
    if path.endswith("simulated-batch"):
        return httpx.Response(200, json={"code": 0, "data": {"extract_result": [
            {"state": "done", "full_zip_url": "https://files.example/result"},
        ]}})
    if path.endswith("result"):
        return httpx.Response(200, content=result_zip())
    pytest.fail(f"Unexpected simulated request path: {path}")


def create_run(client):
    material = send(client, "POST", "/resources", 201,
                    files={"file": ("scan.pdf", source_pdf(), "application/pdf")})
    assert material["page_count"] == 2
    return send(client, "POST", "/parse-runs", 202, json={"source_resource_id": material["id"]})


def test_publication_exports_and_metrics(integration):
    client, _ = integration
    run = create_run(client)
    config = MinerUSettings(mineru_api_key="simulated", mineru_base_url="https://mineru.example/api/v4")
    with httpx.Client(transport=httpx.MockTransport(provider)) as transport:
        assert worker.run_once(config, transport, Event())
    work = send(client, "GET", f'/parse-runs/{run["id"]}/exercises')
    assert work["run"]["status"] == "succeeded", work["run"]
    assert work["run"]["config"]["is_ocr"] is True
    original = work["exercises"][0]
    split = send(client, "POST", f'/exercises/{original["id"]}/split', json={
        "revision": 1, "parts": [{"content_html": "<p>第一段</p>"}, {"content_html": "<p>第二段</p>"}],
    })
    merged = send(client, "POST", "/exercises/merge", json={
        "first_id": split[0]["id"], "first_revision": 1, "second_id": split[1]["id"], "second_revision": 1,
        "result": {"question_no": original["question_no"], "content_html": original["content_html"]},
    })
    assert merged["content_html"] == original["content_html"]
    work = send(client, "GET", f'/parse-runs/{run["id"]}/exercises')
    tags = send(client, "GET", "/tags")
    ids = [next(tag["id"] for tag in tags if tag["name"] == name) for name in ("数学", "未知")]
    publications = []
    for item in work["exercises"]:
        revised = send(client, "PATCH", f'/exercises/{item["id"]}/draft', json={
            "revision": 1, "content_html": item["content_html"], "tag_ids": ids, "question_no": item["question_no"],
        })
        assert revised["revision"] == 2
        error = send(client, "POST", f'/exercises/{item["id"]}/approve', 409, json={"revision": 1})
        assert error["code"] == "revision_conflict"
        approved = send(client, "POST", f'/exercises/{item["id"]}/approve', json={"revision": 2})
        assert send(client, "POST", f'/exercises/{item["id"]}/approve', json={"revision": 2})["version_id"] == approved["version_id"]
        publications.append(approved)
    verified = send(client, "POST", f'/parse-runs/{run["id"]}/complete-review', json={
        "disposition": {entry["id"]: "exclude" for entry in work["unassigned"]},
    })
    assert send(client, "POST", f'/parse-runs/{run["id"]}/complete-review', json={})["id"] == verified["id"]
    detail = send(client, "GET", "/exercises", params=[("q", "长方形"), ("tag_id", ids[0]), ("tag_id", ids[1])])
    assert detail["total"] == 1
    exercise = detail["items"][0]
    item_path = f'/exercises/{exercise["id"]}'
    payload = send(client, "GET", item_path + "/export")
    assert payload["schema_version"] == "1.0" and payload["assets"]
    response = client.get("/api/v1" + item_path + "/export?format=zip")
    assert response.status_code == 200
    with ZipFile(io.BytesIO(response.content)) as archive:
        markup = archive.read("index.html").decode()
        assert "assets/" in markup and "/api/v1/resources" not in markup
        assert "katex/katex.min.js" in archive.namelist() and "exercise.json" in archive.namelist()
    changed = send(client, "PATCH", item_path + "/draft", json={
        "revision": 2, "content_html": "<p>修订题干</p>", "tag_ids": ids,
    })
    assert send(client, "GET", item_path)["version_id"] == exercise["version_id"]
    assert send(client, "POST", item_path + "/approve", json={"revision": changed["revision"]})["content_html"] == "<p>修订题干</p>"
    compare = send(client, "POST", "/evaluation-runs", 201, json={
        "prediction_snapshot_id": work["predicted_snapshot_id"], "ground_truth_snapshot_id": verified["id"],
    })
    assert compare["metrics"]["boundary_precision"]["status"] == "unassessed"
    assert any(match["predicted_keys"] == ["Q0001"] for match in compare["details"]["matches"])

    source_id = run["source_resource_id"]
    assert send(client, "DELETE", f"/resources/{source_id}")["deleted_at"]
    assert send(client, "GET", item_path)["content_html"] == "<p>修订题干</p>"
    assert client.get(f"/api/v1/resources/{source_id}/content").content.startswith(b"%PDF-")
    assert send(client, "GET", f'/evaluation-runs/{compare["id"]}') == compare


def test_delete_failed_import_hides_only_that_record(integration):
    client, factory = integration
    files = {"file": ("scan.pdf", source_pdf(), "application/pdf")}
    original = send(client, "POST", "/resources", 201, files=files)
    source_id = original["id"]
    run = send(client, "POST", "/parse-runs", 202, json={"source_resource_id": source_id})
    path = f"/resources/{source_id}"
    assert send(client, "DELETE", path, 409)["code"] == "material_parse_in_progress"

    with factory.begin() as session:
        session.get(ParseRun, UUID(run["id"])).status = "failed"
    duplicate = send(client, "POST", "/resources", 201, files=files)
    assert duplicate["sha256"] == original["sha256"]

    deleted = send(client, "DELETE", path)
    assert deleted["deleted_at"] and send(client, "DELETE", path) == deleted
    assert [item["id"] for item in send(client, "GET", "/resources")] == [duplicate["id"]]
    assert [item["id"] for item in send(client, "GET", "/resources?include_deleted=true")] == [
        duplicate["id"], source_id,
    ]
    assert send(client, "GET", "/parse-runs", params={"source_id": source_id}) == []
    assert send(client, "GET", "/parse-runs?include_deleted=true")[0]["id"] == run["id"]
    assert send(client, "GET", f'/parse-runs/{run["id"]}')["status"] == "failed"
    assert client.get(f"/api/v1/resources/{duplicate['id']}/content").content.startswith(b"%PDF-")
    for request in ({"parent_run_id": run["id"]}, {"source_resource_id": source_id}):
        assert send(client, "POST", "/parse-runs", 409, json=request)["code"] == "material_deleted"


def test_restart_deadline_and_reprocess(integration):
    client, factory = integration
    queued = create_run(client)
    with factory.begin() as session:
        run = session.get(ParseRun, UUID(queued["id"]))
        run.status = "parsing"
        run.provider_task_id = "simulated-batch"
        run.config = {"model_version": "vlm", "is_ocr": True}
        run.started_at = utcnow()
        run.deadline_at = utcnow() + timedelta(seconds=60)
        original_deadline = run.deadline_at
    config = MinerUSettings(mineru_api_key="simulated", mineru_base_url="https://mineru.example/api/v4")
    paths = []

    def exact_provider(request):
        paths.append(request.url.path)
        return provider(request)

    with httpx.Client(transport=httpx.MockTransport(exact_provider)) as transport:
        worker.run_once(config, transport, Event())
        replay = send(client, "POST", "/parse-runs", 202, json={"parent_run_id": queued["id"], "mode": "reprocess"})
        worker.run_once(config, transport, Event())
        assert paths == ["/api/v4/extract-results/batch/simulated-batch", "/result"]
        resumed = send(client, "GET", f'/parse-runs/{queued["id"]}')
        assert resumed["status"] == "succeeded" and resumed["deadline_at"] == original_deadline.isoformat().replace("+00:00", "Z")
        assert send(client, "GET", f'/parse-runs/{replay["id"]}')["status"] == "succeeded"
    with factory.begin() as session:
        record = session.scalar(select(ParseRun).where(ParseRun.id == UUID(queued["id"])))
        expired = ParseRun(source_resource_id=record.source_resource_id, mode="parse", status="parsing",
                           started_at=utcnow() - timedelta(hours=1), deadline_at=utcnow() - timedelta(seconds=1))
        session.add(expired)
    with httpx.Client(transport=httpx.MockTransport(exact_provider)) as transport:
        worker.run_once(config, transport, Event())
    latest = send(client, "GET", "/parse-runs")
    assert latest[0]["status"] == "failed" and latest[0]["error"]["code"] == "parse_timeout"


def test_docx_keeps_original_and_uses_provider_pdf_for_coordinates(integration):
    client, _ = integration
    original = io.BytesIO()
    with ZipFile(original, "w") as document:
        document.writestr("[Content_Types].xml", "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml")
        document.writestr("word/document.xml", "<w:document/>")
    material = send(client, "POST", "/resources", 201,
                    files={"file": ("exercise.docx", original.getvalue(), "application/octet-stream")})
    assert material["page_count"] is None
    run = send(client, "POST", "/parse-runs", 202, json={"source_resource_id": material["id"]})
    bundle = io.BytesIO(result_zip())
    with ZipFile(bundle, "a") as archive:
        archive.writestr("exercise_origin.pdf", source_pdf())

    def simulated_docx(request):
        if request.url.path.endswith("source"):
            assert request.read() == original.getvalue()
            return httpx.Response(200)
        if request.url.path.endswith("result"):
            return httpx.Response(200, content=bundle.getvalue())
        return provider(request)

    config = MinerUSettings(mineru_api_key="simulated", mineru_base_url="https://mineru.example/api/v4")
    with httpx.Client(transport=httpx.MockTransport(simulated_docx)) as transport:
        worker.run_once(config, transport, Event())
    result = send(client, "GET", f'/parse-runs/{run["id"]}/exercises')
    assert result["run"]["status"] == "succeeded"
    assert result["preview"]["mime_type"] == "application/pdf" and result["preview"]["page_count"] == 2
    assert result["source"]["id"] == material["id"]
    assert result["exercises"][2]["source"]["boxes"]
    preview = client.get(f'/api/v1/resources/{result["preview"]["id"]}/content')
    assert preview.content.startswith(b"%PDF-")
    original_response = client.get(f'/api/v1/resources/{material["id"]}/content')
    assert original_response.headers["Content-Disposition"].startswith("attachment")
    assert original_response.content == original.getvalue()


def test_worker_saves_answer_and_analysis_drafts_and_replays_them(integration):
    import json
    from app.content import Contents

    client, _ = integration
    run = create_run(client)
    package = io.BytesIO()
    with ZipFile(package, "w") as archive:
        archive.writestr("actual_content_list.json", json.dumps([
            {"type": "text", "page_idx": 0, "text": "1. 计算结果。"},
            {"type": "text", "page_idx": 0, "text": "【答案】D"},
            {"type": "text", "page_idx": 1, "text": "【解析】根据 $2+2=4$。"},
        ]))

    def archive_with_answers(request):
        if request.url.path.endswith("/result"):
            return httpx.Response(200, content=package.getvalue())
        return provider(request)

    config = MinerUSettings(mineru_api_key="simulated", mineru_base_url="https://mineru.example/api/v4")
    with httpx.Client(transport=httpx.MockTransport(archive_with_answers)) as transport:
        worker.run_once(config, transport, Event())
        replay = send(client, "POST", "/parse-runs", 202, json={"parent_run_id": run["id"], "mode": "reprocess"})
        worker.run_once(config, transport, Event())

    for item in (run, replay):
        result = send(client, "GET", f'/parse-runs/{item["id"]}/exercises')
        assert result["run"]["status"] == "succeeded"
        assert len(result["exercises"]) == 1
        question = result["exercises"][0]
        assert question["content_html"] == "<p>1. 计算结果。</p>"
        assert question["answer_html"] == "<p>D</p>"
        assert Contents(question["analysis_html"]).formulas == ["2+2=4"]
        assert question["source"]["pages"] == [1, 2]
