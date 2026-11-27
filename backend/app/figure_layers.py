import re
from contextlib import closing
from ctypes import c_int, c_uint
from dataclasses import replace
from io import BytesIO
from itertools import groupby
from typing import TYPE_CHECKING
from uuid import UUID

from PIL import Image, ImageFilter, ImageOps
from pypdfium2 import PdfDocument, PdfiumError
from pypdfium2 import raw as pdf

from .figure_layout import PANEL_LABELS
from .models import Resource
from .storage import register, resource_path, store_chunks

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from .pipeline import Block, Candidate

GRID_TASK = re.compile(r"网格|格点")
CONSTRUCTION = re.compile(r"作图|画出|画图|找(?:到|出)格点")
FIGURE_REFERENCE = re.compile(rf"图\s*([{PANEL_LABELS}](?:[、，,\s和及与]*[{PANEL_LABELS}])*)")


def referenced_panels(text: str) -> set[str]:
    return set("".join(FIGURE_REFERENCE.findall(text))).intersection(PANEL_LABELS)


def pink(r: int, g: int, b: int) -> bool:
    return r - g >= 35 and b - g >= 12


def dark_ink(r: int, g: int, b: int) -> bool:
    return max(r, g, b) < 150 and max(r, g, b) - min(r, g, b) < 28


def raster_pixels(image: Image.Image):
    return image.get_flattened_data() if hasattr(image, "get_flattened_data") else image.getdata()


def is_clean_variant(original: Image.Image, base: Image.Image) -> bool:
    if original.size != base.size:
        return False
    colored = retained_ink = erased_ink = 0
    for before, after in zip(raster_pixels(original), raster_pixels(base), strict=True):
        colored += pink(*before)
        if pink(*after):
            return False
        if dark_ink(*before):
            retained_ink += dark_ink(*after)
            erased_ink += not dark_ink(*after)
    return colored >= 18 and retained_ink >= 60 and erased_ink <= retained_ink * 0.025


def pink_paint(obj) -> bool:
    if obj.type == pdf.FPDF_PAGEOBJ_PATH:
        fill, stroke = c_int(), c_int()
        if not pdf.FPDFPath_GetDrawMode(obj, fill, stroke):
            return False
        has_fill, has_stroke = bool(fill.value), bool(stroke.value)
    else:
        mode = pdf.FPDFTextObj_GetTextRenderMode(obj)
        has_fill, has_stroke = mode in (0, 2), mode in (1, 2)
    getters = []
    if has_fill:
        getters.append(pdf.FPDFPageObj_GetFillColor)
    if has_stroke:
        getters.append(pdf.FPDFPageObj_GetStrokeColor)
    for read_color in getters:
        r, g, b, alpha = (c_uint() for _ in range(4))
        if not read_color(obj, r, g, b, alpha) or not alpha.value or not pink(r.value, g.value, b.value):
            return False
    return bool(getters)


def render_region(page, rect: tuple[float, float, float, float]) -> Image.Image:
    width, height = page.get_size()
    left, bottom, right, top = rect
    scale = min(4, 1000 / max(right - left, top - bottom))
    with closing(page.render(scale=scale, crop=(left, bottom, width - right, height - top))) as bitmap:
        return bitmap.to_pil().convert("RGB")


def vector_variants(path, page_number: int, boxes: list[list[float]]) -> list[tuple[Image.Image, Image.Image]]:
    with closing(PdfDocument(path)) as document, closing(document[page_number - 1]) as page:
        width, height = page.get_size()
        if page.get_rotation() or page.get_bbox()[:2] != (0, 0):
            return []
        top = (1 - min(box[1] for box in boxes)) * height
        bottom = (1 - max(box[3] for box in boxes)) * height
        regions = [(box[0] * width, bottom, box[2] * width, top) for box in boxes]
        if any(right - left < 12 or top - bottom < 12 for left, bottom, right, top in regions):
            return []
        original = [render_region(page, region) for region in regions]
        to_remove = []
        for obj in page.get_objects(filter=[pdf.FPDF_PAGEOBJ_PATH, pdf.FPDF_PAGEOBJ_TEXT], max_depth=1):
            left, bottom, right, top = obj.get_bounds()
            if any(x0 - 1 <= left <= right <= x1 + 1 and y0 - 1 <= bottom <= top <= y1 + 1
                   for x0, y0, x1, y1 in regions) and pink_paint(obj):
                to_remove.append(obj)
        if not to_remove:
            return []
        for obj in to_remove:
            page.remove_obj(obj)
            obj.close()
        clean = [render_region(page, region) for region in regions]
        if not all(is_clean_variant(before, after) and has_grid(after)
                   for before, after in zip(original, clean, strict=True)):
            return []
        width = max(image.width for image in original)

        def pad(image):
            missing = width - image.width
            return ImageOps.expand(image, border=(missing // 2, 0, missing - missing // 2, 0), fill="white")

        return [(pad(after), pad(before)) for before, after in zip(original, clean, strict=True)]


def has_grid(image: Image.Image) -> bool:
    def has_lines(crop: Image.Image) -> bool:
        width, height = crop.size
        bands = 0
        previous = -height
        for y in range(height):
            if y - previous >= height * 0.07 and sum(dark_ink(*p) for p in raster_pixels(
                crop.crop((0, y, width, y + 1))
            )) >= width * 0.19:
                bands += 1
                previous = y
        return bands >= 3

    return has_lines(image) and has_lines(image.transpose(Image.Transpose.TRANSPOSE))


def raster_proposal(image: Image.Image) -> Image.Image | None:
    image = image.convert("RGB")
    image.thumbnail((800, 800))
    # Keep the proposal out of the stem. Flattened pixels can hide an intersection
    # of a grid line and the colored stroke, even if most of the grid is visible.
    mask = Image.new("L", image.size)
    mask.putdata([255 if pink(*pixel) else 0 for pixel in raster_pixels(image)])
    mask = mask.filter(ImageFilter.MaxFilter(3))
    lightest = Image.new("RGB", image.size)
    lightest.putdata([(max(p),) * 3 for p in raster_pixels(image)])
    clean = Image.composite(lightest, image, mask)
    return clean if is_clean_variant(image, clean) and has_grid(clean) else None


def save_figure(session: "Session", image: Image.Image, name: str, derived: list[dict]) -> str:
    png = BytesIO()
    image.save(png, format="PNG")
    stored, _ = store_chunks((png.getbuffer(),), png.tell())
    asset = register(session, stored, "asset", name + ".png", "image/png")
    derived.append({"id": str(asset.id), "sha256": stored.sha256, "kind": "asset"})
    return str(asset.id)


def split_drawing_figures(session: "Session", source: Resource, candidates: list["Candidate"],
                          check_deadline) -> tuple[list[dict], list[str]]:
    derived = []
    solution_ids = []
    for candidate in candidates:
        stem = "\n".join(block.text for block in candidate.blocks)
        if not (GRID_TASK.search(stem) and CONSTRUCTION.search(stem)):
            continue
        solution_field = candidate.analysis if candidate.analysis else candidate.answer
        if any(block.asset_id for block in solution_field):
            continue
        solution = "\n".join(block.text for block in solution_field)
        shared_labels = referenced_panels(stem) & referenced_panels(solution)
        if not shared_labels:
            continue
        content = []
        for group, members in groupby(candidate.blocks, key=lambda block: block.figure_group):
            panels = list(members)
            if not group or not all(panel.figure_label in shared_labels for panel in panels):
                content.extend(panels)
                continue
            check_deadline()
            variants = []
            if source.mime_type == "application/pdf":
                try:
                    variants = vector_variants(resource_path(source), panels[0].page, [p.box for p in panels])
                except (PdfiumError, IndexError):
                    pass
            solution_ids.extend(panel.asset_id for panel in panels)
            if variants:
                for panel, (base, combined) in zip(panels, variants, strict=True):
                    name = f"第 {candidate.question_no} 题 图{panel.figure_label}"
                    base_id = save_figure(session, base, f"{name} 题图", derived)
                    solution_id = save_figure(session, combined, f"{name} 解图", derived)
                    solution_ids.append(solution_id)
                    content.append(replace(panel, asset_id=base_id))
                    solution_field.append(replace(panel, asset_id=solution_id))
                continue
            for panel in panels:
                solution_field.append(panel)
                asset = session.get(Resource, UUID(panel.asset_id))
                if asset:
                    with Image.open(resource_path(asset)) as original:
                        proposal = raster_proposal(original)
                    if proposal:
                        name = f"第 {candidate.question_no} 题 图{panel.figure_label} 待校验题图"
                        save_figure(session, proposal, name, derived)
            candidate.warnings.append("作图题底图待校验。原图已放入解答，确认底图后请补到题干。")
            candidate.base_figure_pending = True
        candidate.blocks = content
    return derived, list(dict.fromkeys(solution_ids))
