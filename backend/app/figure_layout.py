import math
import re
from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import groupby
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .pipeline import Block

PANEL_LABELS = "①②③④⑤⑥⑦⑧⑨⑩"
QUESTION_CAPTION = re.compile(r"\s*[（(]?\s*第\s*([0-9]{1,3})\s*题\s*[）)]?\s*")


@dataclass(frozen=True)
class Caption:
    text: str
    box: list[float]

    @property
    def center(self) -> float:
        return (self.box[0] + self.box[2]) / 2


def records(value):
    return (item for item in value if isinstance(item, dict)) if isinstance(value, list) else ()


def page_captions(layout: object) -> dict[int, list[Caption]]:
    result = defaultdict(list)
    pages = layout.get("pdf_info", []) if isinstance(layout, dict) else []
    for page in records(pages):
        if type(page.get("page_idx")) is not int:
            continue
        size = page.get("page_size")
        if not isinstance(size, list) or len(size) != 2 or any(
            not isinstance(n, (int, float)) or not math.isfinite(n) or n <= 0 for n in size
        ):
            continue
        seen = set()
        for block in records(page.get("para_blocks")):
            if block.get("type") != "image":
                continue
            for part in records(block.get("blocks")):
                if part.get("type") != "image_caption":
                    continue
                box = part.get("bbox")
                if not isinstance(box, list) or len(box) != 4 or any(
                    not isinstance(n, (int, float)) or not math.isfinite(n) for n in box
                ):
                    continue
                text = "".join(
                    span["content"] for line in records(part.get("lines"))
                    for span in records(line.get("spans")) if isinstance(span.get("content"), str)
                ).strip()
                key = (text, *box)
                if not text or key in seen:
                    continue
                seen.add(key)
                scaled = [value / size[i % 2] for i, value in enumerate(box)]
                if 0 <= scaled[0] < scaled[2] <= 1 and 0 <= scaled[1] < scaled[3] <= 1:
                    result[page["page_idx"] + 1].append(Caption(text, scaled))
    return result


def same_row(left: "Block", right: "Block") -> bool:
    a, b = left.box, right.box
    overlap = min(a[3], b[3]) - max(a[1], b[1])
    return overlap >= 0.6 * min(a[3] - a[1], b[3] - b[1]) and -0.01 <= b[0] - a[2] <= 0.045


def group_figures(blocks: list["Block"], layout: object) -> list["Block"]:
    captions = page_captions(layout)
    if not captions:
        return blocks
    by_page = defaultdict(list)
    for block in blocks:
        if block.kind == "image" and block.box and block.asset_id:
            by_page[block.page].append(block)
    labels = defaultdict(list)
    for page, images in by_page.items():
        for caption in captions[page]:
            if len(caption.text) != 1 or caption.text not in PANEL_LABELS:
                continue
            nearby = [
                image for image in images if image.box[0] <= caption.center <= image.box[2]
                and -0.004 <= caption.box[1] - image.box[3] <= 0.055
            ]
            if nearby:
                closest = min(nearby, key=lambda image: (
                    abs(caption.center - (image.box[0] + image.box[2]) / 2),
                    abs(caption.box[1] - image.box[3]),
                ))
                labels[closest.id].append(caption)

    result = []
    for (page, is_image), consecutive in groupby(
        blocks, key=lambda block: (block.page, block.kind == "image" and bool(block.box and block.asset_id))
    ):
        row = list(consecutive)
        if not is_image or not any(block.id in labels for block in row):
            result.extend(row)
            continue
        # Keep ungrouped blocks in reading order. Within a recovered row, emit panels left to right.
        spatial = sorted(row, key=lambda block: block.box[0])
        groups = {}
        start = 0
        while start < len(spatial):
            end = start
            while end < len(spatial) and end - start < len(PANEL_LABELS):
                panel = spatial[end]
                marks = labels.get(panel.id, [])
                if len(marks) != 1 or marks[0].text != PANEL_LABELS[end - start]:
                    break
                if end > start and not same_row(spatial[end - 1], panel):
                    break
                end += 1
            if end - start >= 2:
                panels = spatial[start:end]
                group = labeled_group(panels, labels, captions[page])
                groups.update((panel.id, group) for panel in panels)
            start = max(end, start + 1)
        emitted = set()
        for block in row:
            group = groups.get(block.id)
            if group is None:
                result.append(block)
            elif group[0].id not in emitted:
                emitted.add(group[0].id)
                result.extend(group)
    return result


def labeled_group(panels: list["Block"], labels: dict, captions: list[Caption]) -> list["Block"]:
    left, right = panels[0].box[0], panels[-1].box[2]
    label_bottom = max(labels[panel.id][0].box[3] for panel in panels)
    centered = [caption for caption in captions if QUESTION_CAPTION.fullmatch(caption.text)
                and abs(caption.center - (left + right) / 2) <= (right - left) * 0.23
                and -0.004 <= caption.box[1] - label_bottom <= 0.05]
    title = min(centered, key=lambda caption: caption.box[1], default=None)
    return [
        replace(panel, figure_group=panels[0].id, figure_label=labels[panel.id][0].text,
                group_caption=title.text if title else "",
                caption="\n".join(line for line in panel.caption.splitlines()
                                  if line.strip() not in PANEL_LABELS and not (title and line.strip() == title.text)))
        for panel in panels
    ]
