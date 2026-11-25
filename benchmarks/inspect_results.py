"""Audit saved MinerU results for the original, generated benchmark sheets."""
import argparse
import json
import re
import sys
import unicodedata
from collections import Counter
from html import escape
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.archive import checked_archive
from app.content import Contents, asset_url
from app.exporting import OFFLINE_JS, STYLE
from app.pipeline import candidate_data, normalize, split_blocks
from browser_smoke import Chrome


def compact(text):
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\\(?:dfrac|tfrac|frac)\{([^}]+)\}\{([^}]+)\}", r"\1/\2", text)
    text = text.replace(r"\times", "×").replace(r"\div", "÷").replace("−", "-")
    return re.sub(r"\s+", "", text)


def comparable_formulas(items):
    return Counter(compact(item) for item in items)


def load_result(storage, record, expected, directory, namespace):
    sha = record["sha256"]
    with checked_archive(storage / "blobs" / sha[:2] / sha) as (archive, items):
        filenames = set(items)
        content = next(name for name in sorted(filenames) if name.endswith("content_list.json"))
        pictures = [name for name in sorted(filenames) if Path(name).suffix in {".jpg", ".png", ".webp"}]
        entries = {name: {"id": str(UUID(int=index)), "kind": "asset"} for index, name in enumerate(pictures, 1)}
        payload = json.loads(archive.read(items[content]))
        blocks, warnings = normalize(payload, content, entries, max(question["page"] for question in expected))
        evaluate = lambda: [candidate_data(item) for item in split_blocks(blocks)[0]]
        predicted = evaluate()
        media = {}
        for name, entry in entries.items():
            local = f"{namespace}-{Path(name).name}"
            (directory / local).write_bytes(archive.read(items[name]))
            media[entry["id"]] = local
        return predicted, media, warnings, predicted == evaluate()


def study(record, source, storage, directory, index):
    expected = source["exercises"]
    output, media, warnings, stable = load_result(storage, record, expected, directory, index)
    counts = Counter(predicted=len(output), expected=len(expected), repeatable=int(stable))
    examples = []
    problems = []
    for question in expected:
        wanted = str(question["number"])
        formulas = comparable_formulas(question.get("formula", []))
        counts["formulas"] += formulas.total()
        counts["figures"] += int("figure" in question)
        matches = [item for item in output if item["question_no"] == wanted and item["pages"] == [question["page"]]]
        if len(matches) != 1:
            problems.append({"number": wanted, "error": "boundary"})
            continue
        counts["boundaries"] += 1
        match = matches[0]
        html = match["content_html"]
        values = Contents(html)
        found = comparable_formulas(values.formulas)
        formulas_correct = (found & formulas).total()
        counts["formulas_correct"] += formulas_correct
        figure_ok = len(values.assets) == int("figure" in question)
        counts["figures_assigned"] += int(figure_ok and "figure" in question)
        table = " ".join(word for row in question.get("table", []) for word in row)
        expected_text = compact(f"{wanted}. {question['text']}{table}")
        text_ok = compact(values.plain_text) == expected_text
        pristine = text_ok and formulas == found and figure_ok
        counts["pristine"] += int(pristine)
        if not pristine:
            problems.append({"number": wanted, "error": "content_or_formula", "text_exact": text_ok,
                             "expected_formula": list(formulas.elements()), "found_formula": list(found.elements()),
                             "actual_text": values.plain_text})
        for identifier in values.assets:
            target = media[str(identifier)]
            html = html.replace(asset_url(identifier), target)
        examples.append(f"<article>{html}</article>")
    return {
        "file": record["file"], "media_type": source["media_type"], "counts": dict(counts),
        "problems": problems, "warnings": warnings,
    }, "".join(examples)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--storage", type=Path, default=ROOT / "storage")
    parser.add_argument("--report", type=Path, default=ROOT / "storage/benchmark/acceptance-probe.json")
    args = parser.parse_args()
    manifest = json.loads((args.storage / "benchmark/manifest.json").read_text())
    sources = {Path(row["file"]).name: row for row in manifest}
    reports = json.loads(args.report.read_text())
    with TemporaryDirectory(prefix="digitizer-acceptance-") as folder:
        work = Path(folder)
        parts, details = [], []
        for index, record in enumerate(reports):
            if record["status"] != "succeeded":
                details.append(record)
                continue
            row, section = study(record, sources[record["file"]], args.storage, work, index)
            parts.append(f"<h2>{escape(row['file'])}</h2>{section}")
            details.append(row)
        copytree(ROOT / "frontend/node_modules/katex/dist", work / "katex")
        (work / "exercise.css").write_text(STYLE)
        (work / "render.js").write_text(OFFLINE_JS)
        html = work / "index.html"
        html.write_text('<!doctype html><meta charset="utf-8"><title>Acceptance</title>'
                        '<link rel="stylesheet" href="katex/katex.min.css"><link rel="stylesheet" href="exercise.css">'
                        '<script defer src="katex/katex.min.js"></script><script defer src="render.js"></script>'
                        '<main>' + "".join(parts) + '</main>')
        chrome = Chrome(work)
        try:
            page = chrome.open(html.as_uri())
            rendering = chrome.eval(page, """
              const problems = (element) => element.querySelector('.formula-error') ||
                [...element.querySelectorAll('img')].some(i => !i.complete || !i.naturalWidth);
              const entries = [...document.querySelectorAll('article')];
              return {passed: entries.filter(element => !problems(element)).length, total: entries.length,
                external: performance.getEntriesByType('resource').filter(e => /^https?:/.test(e.name)).length,
                math: document.querySelectorAll('.katex').length, images: document.images.length};
            """)
        finally:
            chrome.close()
        summary = sum((Counter(row.get("counts", {})) for row in details), Counter())
        print(json.dumps({"totals": dict(summary), "rendering": rendering, "files": details}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
