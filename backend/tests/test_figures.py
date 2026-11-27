from uuid import UUID

from PIL import Image, ImageDraw
from reportlab.pdfgen.canvas import Canvas

from app.content import Contents
from app.figure_layers import is_clean_variant, raster_proposal, vector_variants
from app.figure_layout import group_figures
from app.pipeline import candidate_data, normalize, split_blocks


def test_caption_ownership_and_group_layout_across_columns():
    raw = [
        {"type": "text", "text": "1. 如图，求周长。"},
        {"type": "image", "img_path": "1.jpg", "bbox": [100, 400, 220, 510], "image_caption": ["(第1题)"]},
        {"type": "image", "img_path": "2.jpg", "bbox": [250, 400, 370, 510], "image_caption": ["(第2题)"]},
        {"type": "text", "text": "2. 如图，求面积。"},
        {"type": "text", "text": "3. 在网格中作图。", "bbox": [90, 770, 470, 820]},
        {"type": "text", "text": "(1)在图①中作图。", "bbox": [90, 830, 470, 890]},
        {"type": "text", "text": "(2)在图②中作图。", "bbox": [540, 160, 900, 205]},
        {"type": "image", "img_path": "3.jpg", "bbox": [540, 225, 650, 335], "image_caption": []},
        {"type": "image", "img_path": "4.jpg", "bbox": [655, 225, 765, 335], "image_caption": ["①", "②", "(第3题)"]},
        {"type": "text", "text": "解：如图①②所示。"},
    ]
    entries = {f"{i}.jpg": {"kind": "asset", "id": str(UUID(int=i))} for i in range(1, 5)}
    caption_boxes = [
        ("①", [585, 350, 605, 365]),
        ("②", [702, 350, 722, 365]),
        ("(第3题)", [620, 375, 680, 395]),
    ]
    layout = {"pdf_info": [{"page_idx": 0, "page_size": [1000, 1000], "para_blocks": [{
        "type": "image", "blocks": [{
            "type": "image_caption", "bbox": box, "lines": [{"spans": [{"content": label}]}],
        } for label, box in caption_boxes],
    }]}]}
    blocks, _ = normalize(raw, "content_list.json", entries, 1)
    candidates, unassigned = split_blocks(group_figures(blocks, layout))
    first, second, third = map(candidate_data, candidates)
    assert not unassigned
    assert Contents(first["content_html"]).assets == [UUID(int=1)]
    assert Contents(second["content_html"]).assets == [UUID(int=2)]
    assert Contents(third["content_html"]).assets == [UUID(int=3), UUID(int=4)]
    assert third["content_html"].count('class="exercise-figure-group"') == 1
    assert 'data-source-block="B000008"' in third["content_html"]
    assert 'alt="图①"><figcaption>①</figcaption>' in third["content_html"]
    assert 'alt="图②"><figcaption>②</figcaption>' in third["content_html"]
    assert third["content_html"].endswith("<figcaption>(第3题)</figcaption></figure>")
    assert "在图②中作图" in third["content_html"]
    assert third["analysis_html"] == "<p>如图①②所示。</p>"


def test_vector_label_and_stroke_removal_preserves_grid_and_original(tmp_path):
    path = tmp_path / "grid.pdf"
    pdf = Canvas(str(path), pagesize=(400, 400))
    for x in range(80, 181, 25):
        pdf.line(x, 100, x, 200)
    for y in range(100, 201, 25):
        pdf.line(80, y, 180, y)
    pdf.drawString(65, 145, "M")
    pdf.drawString(185, 145, "N")
    pdf.setStrokeColorCMYK(0, 1, 0, 0)
    pdf.setFillColorCMYK(0, 1, 0, 0)
    pdf.line(80, 150, 130, 200)
    pdf.drawString(125, 205, "A")
    pdf.save()
    original_pdf = path.read_bytes()

    [(clean, original)] = vector_variants(path, 1, [[0.15, 0.45, 0.5, 0.77]])
    assert is_clean_variant(original, clean)
    assert path.read_bytes() == original_pdf


def test_flattened_color_only_proposes_a_grid_when_ink_can_be_preserved():
    image = Image.new("RGB", (160, 160), "white")
    drawing = ImageDraw.Draw(image)
    for pixel in range(20, 141, 30):
        drawing.line((20, pixel, 140, pixel), fill="black", width=2)
        drawing.line((pixel, 20, pixel, 140), fill="black", width=2)
    assert raster_proposal(image) is None
    drawing.line((20, 80, 80, 20, 140, 80), fill=(248, 0, 157), width=2)
    proposal = raster_proposal(image)
    assert proposal and is_clean_variant(image, proposal)
