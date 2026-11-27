import hashlib
import json
import math
import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field, replace
from html import escape
from itertools import groupby
from pathlib import PurePosixPath
from uuid import UUID

from sqlalchemy.orm import Session

from .content import FORMULA, asset_url, clean_html, formula_html, inline_html
from .errors import AppError
from .figure_layers import split_drawing_figures
from .figure_layout import QUESTION_CAPTION, group_figures
from .models import Resource
from .storage import resource_path

VERSION = "rules-1.2"
QUESTION = re.compile(r"^\s*(?:第\s*(\d{1,3})\s*题[：:\s、]?|[（(]?([0-9]{1,3})[.．、](?=\D|$))\s*(.+)", re.DOTALL)
SECTION = re.compile(r"^\s*[一二三四五六七八九十]+[、．.]\s*(?:[选填判算解应阅综]|计算|口算)")
SUBPART = re.compile(r"^\s*(?:[（(]\d{1,3}[）)]|[A-D][.．、])")
PAGE_LABEL = re.compile(r"\s*第\s*\d+\s*页\s*")
REFERENCE_HEADING = re.compile(r"\s*(参考答案及解析|参考答案与解析|参考答案|答案与解析|答案解析|试卷答案|参考解析|试卷解析)\s*[：:]?\s*")
ANSWER_LABELS = {"答案", "参考答案", "答"}
LABELS = r"参考答案|答案|答|详解|解答|解析|分析|证明|解"
FIELD_LABEL = re.compile(
    rf"(?:[【〔［\[]\s*(?P<bracket>{LABELS})\s*[】〕］\]][ \t]*[：:]?|"
    rf"^[ \t\u3000]*(?P<plain>{LABELS})[ \t]*[：:])",
    re.MULTILINE,
)
SHARED = re.compile(r"(?:阅读|根据|看图|观察).{0,35}(?:回答|完成)(?:以下|下列|下面|第|\d)")
SHARED_RANGE = re.compile(r"(\d{1,3})\s*[-—–~～至到]\s*(?:第\s*)?(\d{1,3})\s*题")
IGNORE_NUMBER = re.compile(r"^(?:[\d.]+\s*)?[+×÷=≈−*/<>]|^\d+(?:\.\d+)?\s*(?:元|米|厘米|千克|克)")
IMAGE_KINDS = {"image", "img", "figure", "chart"}
FORMULA_KINDS = {"equation", "formula", "interline_equation"}
TEXT_KINDS = {"text", "paragraph", "list", "ref_text", "abstract"}
META_KINDS = {"header", "footer", "page_number", "page_footnote"}


@dataclass
class Block:
    id: str
    page: int
    kind: str
    text: str = ""
    asset_id: str | None = None
    box: list[float] | None = None
    caption: str = ""
    raw_type: str | None = None
    figure_group: str | None = None
    figure_label: str = ""
    group_caption: str = ""


@dataclass
class Candidate:
    key: str
    question_no: str | None
    blocks: list[Block] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    answer: list[Block] = field(default_factory=list)
    analysis: list[Block] = field(default_factory=list)
    base_figure_pending: bool = False

    def append(self, field_name: str, block: Block) -> None:
        {"content": self.blocks, "answer": self.answer, "analysis": self.analysis}[field_name].append(block)


def strings(value) -> str:
    if isinstance(value, list):
        return "\n".join(part for item in value if (part := strings(item)))
    return value if isinstance(value, str) else ""


def normalized_box(value) -> list[float] | None:
    if not isinstance(value, list) or len(value) != 4:
        return None
    if any(type(n) not in {int, float} or not math.isfinite(n) or n < 0 or n > 1000 for n in value):
        return None
    x1, y1, x2, y2 = value
    if x1 >= x2 or y1 >= y2:
        return None
    return [n / 1000 for n in value]


def find_asset(name: str, document: str, entries: dict) -> str | None:
    if not name:
        return None
    path = PurePosixPath(name.removeprefix("./"))
    if path.is_absolute() or ".." in path.parts or ":" in name or "\\" in name:
        return None
    local = PurePosixPath(document).parent / path
    for key in dict.fromkeys((str(local), str(path))):
        if (entry := entries.get(key)) and entry["kind"] == "asset":
            return entry["id"]
    compatible = [value["id"] for key, value in entries.items()
                  if value["kind"] == "asset" and PurePosixPath(key).name == path.name]
    return compatible[0] if len(compatible) == 1 else None


def content_document(entries: dict) -> str:
    matches = [name for name in entries if PurePosixPath(name).name.endswith("content_list.json")]
    if len(matches) != 1:
        raise AppError("missing_content_list", "结果包缺少唯一的结构化 content_list.json，原始结果已保留。")
    return matches[0]


def normalize(payload, document: str, entries: dict, page_count: int) -> tuple[list[Block], list[str]]:
    if not isinstance(payload, list):
        raise AppError("invalid_content_list", "结构化内容列表格式无效。")
    blocks = []
    warnings = []
    for index, item in enumerate(payload, 1):
        identifier = f"B{index:06}"
        if not isinstance(item, dict):
            blocks.append(Block(identifier, 1, "unknown", raw_type="invalid_block"))
            continue
        page_index = item.get("page_idx", 0)
        page = page_index + 1 if type(page_index) is int and 0 <= page_index < page_count else 1
        raw_type = str(item.get("type", "unknown"))
        text = strings(item.get("text")) or strings(item.get("latex"))
        caption = strings(item.get("image_caption") or item.get("table_caption") or item.get("chart_caption"))
        footnote = strings(item.get("image_footnote") or item.get("table_footnote"))
        caption = "\n".join(filter(None, (caption, footnote)))
        asset = find_asset(strings(item.get("img_path") or item.get("image_path")), document, entries)
        if raw_type in IMAGE_KINDS:
            kind = "image"
        elif raw_type in FORMULA_KINDS:
            kind = "formula"
        elif raw_type == "table":
            kind, text = "table", strings(item.get("table_body")) or text
        elif raw_type == "title" or (raw_type in TEXT_KINDS and isinstance(item.get("text_level"), int) and item["text_level"] > 0):
            kind = "title"
        elif raw_type in TEXT_KINDS:
            kind = "text"
        elif raw_type in META_KINDS:
            kind = "metadata"
        else:
            kind = "unknown"
            text = text or json.dumps(item, ensure_ascii=False)
        box = normalized_box(item.get("bbox"))
        blocks.append(Block(identifier, page, kind, text, asset, box, caption, raw_type))
    readable = {block.page for block in blocks if block.kind in {"text", "formula", "table"} and block.text.strip()}
    if not readable:
        raise AppError("no_recognizable_content", "没有识别到可用的文字或公式，原始结果已保留。")
    for page in range(1, page_count + 1):
        if page not in readable:
            blocks.append(Block(f"page-{page}-empty", page, "empty_page", "未识别到可用文字或公式"))
            warnings.append(f"第 {page} 页待校验")
    if any(block.kind == "unknown" for block in blocks):
        warnings.append("结果含有无法映射的内容块")
    return blocks, warnings


def boundary(block: Block) -> str | None:
    if block.kind not in {"text", "title"} or SUBPART.match(block.text):
        return None
    match = QUESTION.match(block.text)
    if match and (match[1] or not IGNORE_NUMBER.match(match[3]) or re.search(r"[\u4e00-\u9fff]", match[3])):
        return match[1] or match[2]
    return None


def separated_items(blocks: list[Block]) -> list[Block]:
    result = []
    for block in blocks:
        if block.kind != "text" or "\n" not in block.text:
            result.append(block)
            continue
        lines = block.text.splitlines(keepends=True)
        starts = [index for index, line in enumerate(lines[1:], 1) if boundary(replace(block, text=line))]
        if not starts:
            result.append(block)
            continue
        ends = starts + [len(lines)]
        for sequence, (start, end) in enumerate(zip([0, *starts], ends, strict=True), 1):
            result.append(replace(block, id=f"{block.id}-{sequence}",
                                  text="".join(lines[start:end]).rstrip("\n"), box=None))
    return result


def field_parts(block: Block) -> list[tuple[str | None, Block]]:
    if block.kind not in {"text", "title"}:
        return [(None, block)]
    markers = list(FIELD_LABEL.finditer(block.text))
    if not markers:
        return [(None, block)]
    formulas = [(formula.start(), formula.end()) for formula in FORMULA.finditer(block.text)]
    markers = [match for match in markers if not any(start <= match.start() < end for start, end in formulas)]
    if not markers:
        return [(None, block)]
    prefix = block.text[:markers[0].start()].strip()
    parts = [(None, replace(block, text=prefix))] if prefix else []
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(block.text)
        label = marker["bracket"] or marker["plain"]
        role = "answer" if label in ANSWER_LABELS else "analysis"
        parts.append((role, replace(block, text=block.text[marker.end():end].strip())))
    return parts


def attach_fields(candidate: Candidate, parts: list[tuple[str | None, Block]], role: str) -> str:
    for explicit_role, block in parts:
        role = explicit_role or role
        candidate.append(role, block)
    return role


def attach_references(candidates: list[Candidate], references: list[Block]) -> list[Block]:
    by_number: dict[str, list[Candidate]] = {}
    for candidate in candidates:
        if candidate.question_no:
            by_number.setdefault(candidate.question_no, []).append(candidate)

    unassigned = []
    default_role = "answer"
    target: Candidate | None = None
    role = default_role
    for block in references:
        if block.kind in {"metadata", "unknown", "empty_page"} or PAGE_LABEL.fullmatch(block.text):
            unassigned.append(block)
            continue
        if block.kind in {"text", "title"}:
            heading = REFERENCE_HEADING.fullmatch(block.text)
            if heading or SECTION.match(block.text):
                if heading:
                    default_role = "analysis" if heading[1] in {"参考解析", "试卷解析"} else "answer"
                target = None
                unassigned.append(block)
                continue
            if number := boundary(block):
                matches = by_number.get(number, [])
                target = matches[0] if len(matches) == 1 else None
                role = default_role
                if target:
                    match = QUESTION.match(block.text)
                    block = replace(block, text=match[3])
        if target:
            role = attach_fields(target, field_parts(block), role)
        else:
            unassigned.append(block)
    return unassigned


def figure_question(block: Block) -> str | None:
    numbers = {int(match[1]) for line in (block.group_caption or block.caption).splitlines()
               if (match := QUESTION_CAPTION.fullmatch(line))}
    return str(numbers.pop()) if len(numbers) == 1 else None


def attach_numbered_figures(candidates: list[Candidate], figures: list[tuple[Block, str]],
                            blocks: list[Block], unassigned: list[Block]) -> None:
    order = {block.id: i for i, block in enumerate(blocks)}
    by_number = defaultdict(list)
    attached = defaultdict(list)
    for candidate in candidates:
        if match := re.fullmatch(r"([0-9]{1,3})(?:–([0-9]{1,3}))?", candidate.question_no or ""):
            for number in range(int(match[1]), int(match[2] or match[1]) + 1):
                by_number[str(number)].append(candidate)
    for block, number in figures:
        matches = by_number[number]
        same_page = [item for item in matches if any(part.page == block.page for part in item.blocks)]
        if len(same_page) == 1:
            attached[same_page[0].key].append(block)
        elif not same_page and len(matches) == 1:
            attached[matches[0].key].append(block)
        else:
            unassigned.append(block)
            for candidate in same_page or matches:
                candidate.warnings.append("题号重复，配图待确认")
    for candidate in candidates:
        figures = attached.get(candidate.key)
        if not figures:
            continue
        stem_start = next((order[part.id] for part in candidate.blocks if boundary(part)), 0)
        stem_end = order[candidate.blocks[-1].id]
        candidate.blocks = sorted([*candidate.blocks, *figures], key=lambda part: (
            (stem_end, 1) if order[part.id] < stem_start and part.kind == "image"
            else (order[part.id], 0)
        ))


def split_blocks(blocks: list[Block]) -> tuple[list[Candidate], list[Block]]:
    blocks = separated_items(blocks)
    reference_start = next((index for index, block in enumerate(blocks)
                            if block.kind in {"text", "title"} and REFERENCE_HEADING.fullmatch(block.text)), len(blocks))
    references = blocks[reference_start:]
    blocks = blocks[:reference_start]
    candidates: list[Candidate] = []
    unassigned = []
    numbered_figures = []
    current: Candidate | None = None
    shared: list[Block] = []
    pending_range: tuple[int, int] | None = None
    active_range: tuple[int, int] | None = None
    role = "content"
    numbers = {block.id: boundary(block) for block in blocks}
    saw_boundary = any(numbers.values())
    following_number: dict[str, str | None] = {}
    upcoming = None
    for block in reversed(blocks):
        following_number[block.id] = upcoming
        if block.kind in {"text", "title"}:
            upcoming = numbers[block.id]

    for block in blocks:
        if block.kind in {"unknown", "metadata", "empty_page"}:
            unassigned.append(block)
            continue
        if block.kind in {"text", "title"} and PAGE_LABEL.fullmatch(block.text):
            unassigned.append(block)
            continue
        if block.kind in {"text", "title"} and SECTION.match(block.text):
            current = None
            active_range = None
            unassigned.append(block)
            continue
        number = numbers[block.id]
        parts = field_parts(block)
        has_label = any(label for label, _ in parts)
        if block.kind in {"text", "title"} and SHARED.search(block.text) and not number and not has_label:
            current = None
            active_range = None
            shared.append(block)
            interval = SHARED_RANGE.search(block.text)
            pending_range = (int(interval[1]), int(interval[2])) if interval and int(interval[1]) < int(interval[2]) else None
            continue
        if not number and block.kind == "title" and not has_label:
            unassigned.append(block)
            continue
        inside_range = bool(number and active_range and active_range[0] <= int(number) <= active_range[1])
        fallback = current is None and not saw_boundary and block.kind in {"text", "formula"} and parts[0][0] is None
        if (number and not inside_range) or fallback:
            active_range = pending_range if pending_range and number and int(number) == pending_range[0] else None
            pending_range = None
            identifier = f"{active_range[0]}–{active_range[1]}" if active_range else number
            candidate = Candidate(f"Q{len(candidates) + 1:04}", identifier)
            if not number:
                candidate.warnings.append("未能确认题目边界")
            candidate.blocks.extend(shared)
            shared.clear()
            candidates.append(candidate)
            current = candidate
            role = "content"
        if block.kind == "image":
            if block.asset_id and (owner := figure_question(block)):
                numbered_figures.append((block, owner))
                continue
            stem_reference = current and any(
                re.search(r"如图|下图|看图|图中|图示|配图", item.text) for item in current.blocks
            )
            follows_stem = current and current.blocks and current.blocks[-1].page == block.page
            risky = role == "content" and (not follows_stem or (following_number[block.id] and not stem_reference))
            if not current or risky or not block.asset_id:
                unassigned.append(block)
                if current:
                    current.warnings.append("配图待确认" if block.asset_id else "缺少图片资源")
                continue
        if current:
            role = attach_fields(current, parts, role)
        else:
            unassigned.append(block)
    attach_numbered_figures(candidates, numbered_figures, blocks, unassigned)
    return candidates, unassigned + shared + attach_references(candidates, references)


def block_html(block: Block) -> str:
    if block.kind == "formula":
        latex = block.text.strip()
        for start, end in (("$$", "$$"), (r"\[", r"\]"), (r"\(", r"\)"), ("$", "$")):
            if latex.startswith(start) and latex.endswith(end) and len(latex) > len(start) + len(end):
                latex = latex[len(start):-len(end)].strip()
                break
        return formula_html(latex, block=True)
    image = ""
    if block.asset_id:
        image = f'<img src="{asset_url(block.asset_id)}" alt="{escape(block.caption or "题目配图", quote=True)}">'
    caption = f"<p>{inline_html(block.caption)}</p>" if block.caption else ""
    if block.kind == "image":
        return image + caption
    if block.kind == "table":
        if re.search(r"<table[\s>]", block.text, re.IGNORECASE):
            return block.text + caption
        if image:
            return image + caption
    return f"<p>{inline_html(block.text)}</p>" + caption


def render_field(blocks: list[Block]) -> str:
    parts = []
    for group, members in groupby(blocks, key=lambda block: block.figure_group):
        if group:
            parts.append(figure_group_html(list(members)))
        else:
            parts.extend(block_html(block) for block in members if block.text or block.asset_id or block.caption)
    return clean_html("".join(parts))


def figure_group_html(panels: list[Block]) -> str:
    figures = []
    for panel in panels:
        label = f"图{panel.figure_label}"
        caption = escape("\n".join(filter(None, (panel.figure_label, panel.caption))))
        figures.append(
            f'<figure class="exercise-figure" data-source-block="{panel.id}">'
            f'<img src="{asset_url(panel.asset_id)}" alt="{label}">'
            f"<figcaption>{caption}</figcaption></figure>"
        )
    title = panels[0].group_caption
    caption = f"<figcaption>{escape(title)}</figcaption>" if title else ""
    return (f'<figure class="exercise-figure-group"><div class="exercise-figure-items">'
            f'{"".join(figures)}</div>{caption}</figure>')


def candidate_data(candidate: Candidate) -> dict:
    blocks = candidate.blocks + candidate.answer + candidate.analysis
    return {
        "key": candidate.key,
        "question_no": candidate.question_no,
        "content_html": render_field(candidate.blocks),
        "answer_html": render_field(candidate.answer) or None,
        "analysis_html": render_field(candidate.analysis) or None,
        "block_ids": list(dict.fromkeys(block.id for block in blocks)),
        "pages": list(dict.fromkeys(block.page for block in blocks)),
        "boxes": {block.id: [block.page, *block.box] for block in blocks if block.box is not None},
        "warnings": list(dict.fromkeys(candidate.warnings)),
        "base_figure_pending": candidate.base_figure_pending,
    }


def archived_json(session: Session, entries: dict, name: str):
    resource = session.get(Resource, UUID(entries[name]["id"]))
    if not resource:
        raise AppError("missing_content_resource", "结构化内容的文件记录不存在。")
    return json.loads(resource_path(resource).read_bytes())


def process(session: Session, entries: dict, page_count: int, source: Resource, check_deadline) -> dict:
    document = content_document(entries)
    try:
        payload = archived_json(session, entries, document)
    except (UnicodeError, ValueError) as exc:
        raise AppError("invalid_content_list", "结构化内容列表无法读取。") from exc
    blocks, warnings = normalize(payload, document, entries, page_count)
    if layout_name := next((name for name in entries if PurePosixPath(name).name == "layout.json"), None):
        try:
            blocks = group_figures(blocks, archived_json(session, entries, layout_name))
        except (UnicodeError, ValueError, AppError):
            warnings.append("图注坐标无法读取，已使用原始配图顺序")
    candidates, unassigned = split_blocks(blocks)
    derived_assets, solution_asset_ids = split_drawing_figures(session, source, candidates, check_deadline)
    if not candidates:
        warnings.append("没有检测到题目边界，请查看未分配内容并手动补题")
    result = {
        "pipeline_version": VERSION,
        "candidates": [candidate_data(item) for item in candidates],
        "unassigned": [asdict(block) for block in unassigned],
        "warnings": warnings,
        "derived_assets": derived_assets,
        "solution_asset_ids": solution_asset_ids,
    }
    comparable = json.dumps(result, ensure_ascii=False, sort_keys=True)
    for metadata in [*entries.values(), *derived_assets]:
        if metadata["kind"] == "asset":
            comparable = comparable.replace(metadata["id"], metadata["sha256"])
    result["digest"] = hashlib.sha256(comparable.encode("utf-8")).hexdigest()
    return result
