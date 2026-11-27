from html import escape
from tempfile import SpooledTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

from sqlalchemy.orm import Session

from .config import settings
from .content import asset_url
from .errors import AppError
from .models import Exercise
from .review import assets_for, tags_for, version_for
from .schemas import ExchangeOut
from .storage import file_chunks, resource_path

SUFFIXES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
OFFLINE_JS = """
for (const node of document.querySelectorAll("[data-latex]")) {
  const source = node.getAttribute("data-latex");
  try {
    katex.render(source, node, {displayMode: node.dataset.type === "block-math",
        throwOnError: true, trust: false, maxExpand: 1000, maxSize: 50});
  } catch {
    node.textContent = source;
    node.classList.add("formula-error");
  }
}
"""
STYLE = """
body{margin:3rem auto;padding:0 1rem;max-width:60rem;font:1rem/1.75 system-ui,sans-serif;color:#202d32}
img{display:block;max-width:100%;height:auto}
.exercise-figure-group,.exercise-figure{margin:.5rem 0;text-align:center}
.exercise-figure-items{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(112px,100%),1fr));gap:.75rem}
.exercise-figure{min-width:0;display:flex;flex-direction:column;align-items:center;justify-content:end}
.exercise-figure img{max-height:12rem;object-fit:contain}
.exercise-figure-group figcaption{margin-top:.35rem;white-space:pre-line}
td,th{border:1px solid #b6c5c5;padding:.3rem .6rem}
table{border-collapse:collapse}
.formula-error{color:#a23c28;white-space:pre-wrap}
"""


def exchange(session: Session, exercise: Exercise, *, offline=False):
    version = version_for(session, exercise, published=True)
    assets = assets_for(session, version)
    html = [version.content_html, version.answer_html, version.analysis_html]
    entries = []
    for asset in assets:
        suffix = SUFFIXES.get(asset.mime_type, "bin")
        relative = f"assets/{asset.id}.{suffix}"
        url = relative if offline else asset_url(asset.id)
        html = [part.replace(asset_url(asset.id), url) if part is not None else part for part in html]
        entries.append({"id": str(asset.id), "name": asset.original_name, "mime_type": asset.mime_type,
                        "sha256": asset.sha256, "path": url})
    return ExchangeOut(
        id=exercise.id, version_id=version.id, revision=version.revision, question_no=version.question_no,
        content_html=html[0], answer_html=html[1], analysis_html=html[2], assets=entries,
        source=version.source_ref, tags=tags_for(session, version), status=exercise.status,
    ), assets


def zip_export(session: Session, exercise: Exercise):
    data, assets = exchange(session, exercise, offline=True)
    katex = settings().katex_dir
    required = [katex / "katex.min.js", katex / "katex.min.css"]
    if any(not path.is_file() for path in required) or not (katex / "fonts").is_dir():
        raise AppError("export_resources_unavailable", "离线公式资源暂不可用。", 503)
    title = escape(f"习题 {data.question_no or ''}".strip())
    optional = "".join(f"<h2>{label}</h2>{value}" for label, value in
                       (("答案", data.answer_html), ("解析", data.analysis_html)) if value)
    markup = (
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width">'
        f'<title>{title}</title><link rel="stylesheet" href="katex/katex.min.css">'
        '<link rel="stylesheet" href="exercise.css"><script src="katex/katex.min.js" defer></script>'
        '<script src="formula.js" defer></script>'
        f'<body><main>{data.content_html}{optional}</main></body></html>'
    )
    files = [(resource_path(asset), entry["path"]) for asset, entry in zip(assets, data.assets, strict=True)]
    output = SpooledTemporaryFile(max_size=8 * 1024 * 1024)
    try:
        with ZipFile(output, "w", ZIP_DEFLATED) as archive:
            archive.writestr("exercise.json", data.model_dump_json(indent=2))
            archive.writestr("index.html", markup)
            archive.writestr("exercise.css", STYLE)
            archive.writestr("formula.js", OFFLINE_JS)
            for item in required:
                archive.write(item, f"katex/{item.name}")
            for path in sorted((katex / "fonts").iterdir()):
                if path.is_file():
                    archive.write(path, f"katex/fonts/{path.name}")
            for item, name in files:
                archive.write(item, name)
        output.seek(0)
    except Exception:
        output.close()
        raise

    def stream():
        with output:
            yield from file_chunks(output)

    return stream()
