"""Generate self-authored practice materials and their source annotations."""
import argparse
import json
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FONT = Path("/System/Library/Fonts/STHeiti Medium.ttc")
FORMATS = ("screenshot", "scan_pdf", "mixed_pdf", "jpeg", "scan_pdf", "mixed_pdf", "screenshot")


def questions(sheet):
    a = 12 + sheet
    b = 4 + sheet % 5
    return [
        {"text": f"计算下面各题。\n（1）{a} × {b} + 18\n（2）{a + 4} ÷ 2 − 3", "kind": "subparts",
         "formula": [f"{a}\\times {b}+18", f"{a + 4}\\div 2-3"]},
        {"text": f"小华读了一本 {a * 3} 页的书。第一天读了全书的 1/3，\n第二天读了 {b} 页。还剩多少页没有读？", "kind": "prose",
         "formula": [r"\frac{1}{3}"]},
        {"text": f"一个长方形的长是 {a} 厘米，宽是 {b} 厘米。\n根据下图，求这个长方形的周长和面积。", "kind": "geometry",
         "figure": {"id": f"s{sheet:02}-rect", "width_cm": a, "height_cm": b}},
        {"text": "下表记录了三个小组收集的树叶数量。\n哪个小组收集得最多？三个小组一共收集多少片？", "kind": "table",
         "table": [["小组", "一组", "二组", "三组"], ["片数", str(a), str(a + b), str(b + 2)]]},
        {"text": f"用竖式计算 {a * 17} × {b}。再把积四舍五入到最接近的整十数。", "kind": "calculation",
         "formula": [f"{a * 17}\\times {b}"]},
    ]


def raster(sheet, indexed, font_path, image_height, heading):
    image = Image.new("RGB", (1280, image_height), "white")
    draw = ImageDraw.Draw(image)
    title = ImageFont.truetype(str(font_path), 46)
    text = ImageFont.truetype(str(font_path), 32)
    small = ImageFont.truetype(str(font_path), 26)
    draw.text((76, 46), f"小学数学练习 · {sheet:02}", fill="#182234", font=title)
    draw.text((79, 111), heading, fill="#455065", font=small)
    draw.line((78, 151, 1196, 151), fill="#8192ab", width=2)
    y = 186
    for number, item in indexed:
        lines = item["text"].splitlines()
        for index, line in enumerate(lines):
            draw.text((80, y), f"{number}.  {line}" if index == 0 else f"      {line}", fill="#101620", font=text)
            y += 45
        if figure := item.get("figure"):
            draw.rectangle((145, y + 17, 478, y + 110), outline="#132033", width=4)
            draw.text((255, y + 116), f'{figure["width_cm"]} cm', fill="#182234", font=small)
            draw.text((493, y + 50), f'{figure["height_cm"]} cm', fill="#182234", font=small)
            y += 156
        if table := item.get("table"):
            for row_index, row in enumerate(table):
                for column, value in enumerate(row):
                    x, top = 146 + column * 148, y + row_index * 50
                    draw.rectangle((x, top, x + 148, top + 50), outline="#27394d", width=2)
                    draw.text((x + 28, top + 8), value, fill="#152435", font=small)
            y += 117
        y += 34
    return image


def add_raster_page(pdf, image):
    data = BytesIO()
    image.save(data, "JPEG", quality=90)
    data.seek(0)
    pdf.drawImage(ImageReader(data), 0, 0, width=612, height=792)
    pdf.showPage()


def add_vector_page(pdf, indexed, heading):
    pdf.setFont("STSong-Light", 21)
    pdf.drawString(46, 740, heading)
    pdf.setFont("STSong-Light", 15)
    y = 700
    for number, item in indexed:
        for index, line in enumerate(item["text"].splitlines()):
            pdf.drawString(46, y, f"{number}.  {line}" if index == 0 else f"      {line}")
            y -= 27
        if table := item.get("table"):
            for row_index, row in enumerate(table):
                for column, value in enumerate(row):
                    x, top = 70 + column * 72, y - row_index * 24
                    pdf.rect(x, top - 18, 72, 24)
                    pdf.drawString(x + 12, top - 10, value)
            y -= 70
        y -= 25
    pdf.showPage()


def write_source(folder, sheet, style, entries, font_path):
    if style in {"screenshot", "jpeg"}:
        suffix = ".png" if style == "screenshot" else ".jpg"
        path = folder / f"math-{sheet:02}{suffix}"
        image = raster(sheet, entries, font_path, 1280, "计算与应用")
        image.save(path, quality=82)
    else:
        path = folder / f"math-{sheet:02}-{style}.pdf"
        pdf = canvas.Canvas(str(path), pagesize=(612, 792), invariant=True)
        first_page = raster(sheet, entries[:3], font_path, 1664, "计算与应用")
        if sheet % 5 == 0:
            first_page = first_page.resize((850, 1105)).filter(ImageFilter.GaussianBlur(0.5))
        add_raster_page(pdf, first_page)
        if style == "mixed_pdf":
            add_vector_page(pdf, entries[3:], "统计表与计算")
        else:
            add_raster_page(pdf, raster(sheet, entries[3:], font_path, 1664, "统计表与计算"))
        pdf.save()
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "storage/benchmark")
    parser.add_argument("--font", type=Path, default=DEFAULT_FONT)
    args = parser.parse_args()
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    manifest = []
    for sheet in range(1, 21):
        style = FORMATS[(sheet - 1) % len(FORMATS)]
        split = "development" if sheet <= 14 else "acceptance"
        folder = args.output / split
        folder.mkdir(parents=True, exist_ok=True)
        entries = list(enumerate(questions(sheet), start=1))
        path = write_source(folder, sheet, style, entries, args.font)
        manifest.append({
            "file": str(path.relative_to(args.output)), "split": split, "media_type": style,
            "exercises": [
                dict(question, number=number, page=2 if path.suffix == ".pdf" and number > 3 else 1)
                for number, question in entries
            ],
        })
    (args.output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print("Generated 20 original source files and 100 authored question annotations.")


if __name__ == "__main__":
    main()
