from io import BytesIO
from pathlib import Path
from uuid import UUID
from zipfile import ZipFile

import httpx
import pytest
from fastapi.testclient import TestClient

from app.archive import checked_archive
from app.config import MinerUSettings
from app.content import Contents, clean_html
from app.errors import AppError
from app.main import app
from app.mineru import MinerU
from app.pipeline import candidate_data, normalize, split_blocks

FIXTURE = Path(__file__).resolve().parents[2] / "benchmarks/fixtures/mineru-scan"


def result_zip() -> bytes:
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for item in sorted(FIXTURE.rglob("*")):
            if item.is_file():
                archive.write(item, item.relative_to(FIXTURE))
    return buffer.getvalue()


def test_health():
    response = TestClient(app).get("/api/health")
    assert response.json() == {"status": "ok"}
    assert response.headers["X-Request-ID"]


def test_real_mineru_fixture_normalizes_and_renders():
    import json

    raw = json.loads((FIXTURE / "content_list.json").read_text())
    entries = {str(path.relative_to(FIXTURE)): {"id": str(UUID(int=index)), "kind": "asset"}
               for index, path in enumerate(sorted((FIXTURE / "images").glob("*.jpg")), 1)}
    blocks, warnings = normalize(raw, "content_list.json", entries, 2)
    first, leftovers = split_blocks(blocks)
    second, _ = split_blocks(blocks)
    assert [candidate_data(row) for row in first] == [candidate_data(row) for row in second]
    assert [row.question_no for row in first] == ["1", "2", "3", "4", "5"]
    assert len(Contents(candidate_data(first[0])["content_html"]).formulas) == 2
    assert Contents(candidate_data(first[2])["content_html"]).assets
    assert "<table>" in candidate_data(first[3])["content_html"]
    assert candidate_data(first[3])["pages"] == [2]
    assert not warnings
    assert any(row.kind == "metadata" for row in leftovers)


def test_partial_and_fully_unreadable_material():
    blocks, warnings = normalize([{"type": "text", "page_idx": 0, "text": "1. 计算。"}], "content_list.json", {}, 2)
    assert blocks[-1].kind == "empty_page"
    assert warnings == ["第 2 页待校验"]
    with pytest.raises(AppError, match="没有识别到可用"):
        normalize([{"type": "image", "page_idx": 0}], "content_list.json", {}, 1)


def test_cross_page_subparts_and_decimal_do_not_split():
    payload = [
        {"type": "text", "page_idx": 0, "text": "1. 计算下列各题。"},
        {"type": "text", "page_idx": 0, "text": "（1）3.14 × 2"},
        {"type": "equation", "page_idx": 1, "text": "$$5 + 3$$"},
        {"type": "text", "page_idx": 1, "text": "2. 求周长。"},
        {"type": "unrecognized", "page_idx": 1, "text": "留存"},
    ]
    blocks, warnings = normalize(payload, "content_list.json", {}, 2)
    candidates, unassigned = split_blocks(blocks)
    assert [item.question_no for item in candidates] == ["1", "2"]
    assert candidate_data(candidates[0])["pages"] == [1, 2]
    assert "data-type=\"block-math\"" in candidate_data(candidates[0])["content_html"]
    assert unassigned[-1].text == "留存"
    assert warnings


def test_archive_rejects_traversal(tmp_path):
    archive_path = tmp_path / "reply.zip"
    with ZipFile(archive_path, "w") as archive:
        archive.writestr("../outside", "unsafe")
    with pytest.raises(AppError) as failure:
        with checked_archive(archive_path):
            pytest.fail("unsafe archive accepted")
    assert failure.value.code == "unsafe_archive_path"


def test_html_sanitizer_preserves_math_and_rejects_external_assets():
    html = clean_html('<p onclick="alert(1)">题干</p><img src="https://example.invalid/a">'
                      '<span data-type="inline-math" data-latex="1+2"></span><script>x</script>')
    text = Contents(html)
    assert text.formulas == ["1+2"]
    assert text.invalid_images == 1
    assert "onclick" not in html and "<script>" not in html and "https://" not in html


def test_ocr_request_and_signed_link_isolation(tmp_path):
    import json

    source = tmp_path / "scan.pdf"
    source.write_bytes(b"file")
    seen = []

    def handler(request):
        seen.append(request.url.path)
        if request.url.host == "mineru.example":
            assert request.headers["Authorization"] == "Bearer simulated"
            payload = json.loads(request.content)
            assert payload["files"] == [{"name": source.name, "data_id": "test", "is_ocr": True}]
            assert payload["enable_formula"] and payload["enable_table"]
            assert payload["model_version"] == "vlm" and payload["language"] == "ch"
            return httpx.Response(200, json={"code": 0, "data": {
                "batch_id": "batch", "file_urls": ["https://storage.example/upload"],
            }})
        assert request.headers.get("Authorization") is None
        assert request.read() == b"file"
        return httpx.Response(200)

    config = MinerUSettings(mineru_api_key="simulated", mineru_base_url="https://mineru.example/api/v4",
                            mineru_model_version="vlm", mineru_language="ch")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        remote = MinerU(config, client)
        _, url = remote.request_upload(source.name, "test", remote.run_config())
        remote.upload(url, source, lambda: None)
    assert seen == ["/api/v4/file-urls/batch", "/upload"]


def test_combined_ocr_block_and_explicit_shared_range():
    payload = [
        {"type": "text", "page_idx": 0, "text": "阅读下面资料，回答第 1–2 题。"},
        {"type": "text", "page_idx": 0, "text": "1. 求周长。\n2. 求面积。\n3. 独立的计算题。"},
    ]
    blocks, warnings = normalize(payload, "content_list.json", {}, 1)
    candidates, leftover = split_blocks(blocks)
    assert [row.question_no for row in candidates] == ["1–2", "3"]
    assert "求周长" in candidate_data(candidates[0])["content_html"]
    assert "求面积" in candidate_data(candidates[0])["content_html"]
    assert not leftover and not warnings


def test_answer_and_analysis_follow_labels_in_combined_and_cross_page_blocks():
    raw = [
        {"type": "text", "page_idx": 0, "text": r"1. 选择正确项。 【答案】D 【解析】根据 $x^2=4$。"},
        {"type": "page_number", "page_idx": 0, "text": "第 1 页"},
        {"type": "interline_equation", "page_idx": 1, "text": "$$x=2$$"},
        {"type": "text", "page_idx": 1, "text": "故答案为：D。"},
        {"type": "text", "page_idx": 1, "text": "2. 写出题干结果。"},
        {"type": "text", "page_idx": 1, "text": "【解析】"},
        {"type": "text", "page_idx": 1, "text": "解：按运算法则可得。"},
        {"type": "text", "page_idx": 1, "text": "3. 只有题干。"},
    ]
    blocks, _ = normalize(raw, "content_list.json", {}, 2)
    candidates, _ = split_blocks(blocks)
    first, second, third = map(candidate_data, candidates)
    assert first["content_html"] == "<p>1. 选择正确项。</p>"
    assert first["answer_html"] == "<p>D</p>"
    assert Contents(first["analysis_html"]).formulas == ["x^2=4", "x=2"]
    assert "故答案为：D。" in first["analysis_html"]
    assert first["pages"] == [1, 2] and len(first["block_ids"]) == 3
    assert second["answer_html"] is None and second["analysis_html"] == "<p>按运算法则可得。</p>"
    assert third["answer_html"] is None and third["analysis_html"] is None


def test_numbered_reference_section_uses_unique_question_number():
    raw = [
        {"type": "text", "page_idx": 0, "text": "1. 第一道选择题。"},
        {"type": "text", "page_idx": 0, "text": "二、填空题"},
        {"type": "text", "page_idx": 0, "text": "1. 重复使用题号的选择题。"},
        {"type": "text", "page_idx": 0, "text": "2. 独立编号的题目。"},
        {"type": "title", "page_idx": 1, "text": "参考答案"},
        {"type": "text", "page_idx": 1, "text": "1. B\n2. D【解析】用公式直接代入。"},
    ]
    blocks, _ = normalize(raw, "content_list.json", {}, 2)
    candidates, unassigned = split_blocks(blocks)
    first, duplicate, unique = map(candidate_data, candidates)
    assert first["answer_html"] is None and duplicate["answer_html"] is None
    assert unique["answer_html"] == "<p>D</p>"
    assert unique["analysis_html"] == "<p>用公式直接代入。</p>"
    assert any(block.text == "1. B" for block in unassigned)


def test_label_inside_formula_and_question_figure_are_kept_in_stem():
    asset = str(UUID(int=1))
    raw = [
        {"type": "text", "page_idx": 0, "text": r"1. 如图，求 $\text{【答案】}$。"},
        {"type": "text", "page_idx": 0, "text": "证明：先连接对角线。"},
        {"type": "image", "page_idx": 0, "img_path": "images/stem.jpg", "image_caption": ["(第 1 题)"]},
        {"type": "image", "page_idx": 0, "img_path": "images/solution.jpg", "image_caption": ["辅助线"]},
        {"type": "text", "page_idx": 0, "text": "所以结论成立。"},
    ]
    entries = {
        "images/stem.jpg": {"id": asset, "kind": "asset"},
        "images/solution.jpg": {"id": str(UUID(int=2)), "kind": "asset"},
    }
    blocks, _ = normalize(raw, "content_list.json", entries, 1)
    output = candidate_data(split_blocks(blocks)[0][0])
    assert Contents(output["content_html"]).formulas == [r"\text{【答案】}"]
    assert Contents(output["content_html"]).assets == [UUID(int=1)]
    assert Contents(output["analysis_html"]).assets == [UUID(int=2)]
    assert "所以结论成立。" in output["analysis_html"]
