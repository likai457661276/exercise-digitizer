import re
from html import escape
from html.parser import HTMLParser
from uuid import UUID

from bleach.sanitizer import Cleaner

ASSET_PREFIX = "/api/v1/resources/"
ASSET_URL = re.compile(r"^/api/v1/resources/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})/content$")
FORMULA = re.compile(r"\$\$([^$]+)\$\$|(?<!\\)\$([^$\n]+)\$|\\\((.*?)\\\)|\\\[(.*?)\\\]", re.DOTALL)
SAFE_TAGS = {
    "p", "br", "h2", "h3", "strong", "b", "em", "i", "u", "s", "sub", "sup",
    "div", "span", "pre", "code", "ul", "ol", "li", "blockquote", "hr",
    "img", "figure", "figcaption", "table", "thead", "tbody", "tfoot", "tr", "th", "td",
}


def asset_url(resource_id: UUID | str) -> str:
    return f"{ASSET_PREFIX}{resource_id}/content"


def allowed_attribute(tag: str, name: str, value: str) -> bool:
    if name == "class" and tag in {"figure", "div"}:
        return value in {"exercise-figure-group", "exercise-figure"} if tag == "figure" else value == "exercise-figure-items"
    if tag == "figure" and name == "data-source-block":
        return bool(re.fullmatch(r"B[0-9]{6}", value))
    if tag in {"span", "div"} and name == "data-type":
        return value == ("inline-math" if tag == "span" else "block-math")
    if tag in {"span", "div"} and name == "data-latex":
        return len(value) <= 10_000
    if tag == "img":
        return (name == "src" and bool(ASSET_URL.fullmatch(value))) or name in {"alt", "title"}
    if (tag in {"th", "td"} and name in {"rowspan", "colspan"}) or (tag == "ol" and name == "start"):
        return value.isascii() and value.isdecimal() and len(value) < 4
    return False


def clean_html(value: str) -> str:
    cleaner = Cleaner(tags=SAFE_TAGS, attributes=allowed_attribute, protocols={"https"}, strip=True)
    return cleaner.clean(value)


class Contents(HTMLParser):
    def __init__(self, html: str):
        super().__init__(convert_charrefs=True)
        self.text: list[str] = []
        self.formulas: list[str] = []
        self.assets: list[UUID] = []
        self.invalid_images = 0
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "img":
            match = ASSET_URL.fullmatch(attrs.get("src") or "")
            if match:
                self.assets.append(UUID(match.group(1)))
            else:
                self.invalid_images += 1
        if tag in {"span", "div"} and attrs.get("data-type") in {"inline-math", "block-math"}:
            if latex := attrs.get("data-latex"):
                self.formulas.append(latex)
                self.text.append(latex)
        if tag in {"br", "td", "th", "li"}:
            self.text.append(" ")

    def handle_endtag(self, tag):
        if tag in {"p", "div", "tr", "li", "h2", "h3", "figcaption"}:
            self.text.append(" ")

    def handle_data(self, data):
        self.text.append(data)

    @property
    def plain_text(self) -> str:
        return " ".join("".join(self.text).split())


def formula_html(value: str, block: bool = False) -> str:
    tag, kind = ("div", "block-math") if block else ("span", "inline-math")
    return f'<{tag} data-type="{kind}" data-latex="{escape(value, quote=True)}"></{tag}>'


def inline_html(text: str) -> str:
    result = []
    last = 0
    for match in FORMULA.finditer(text):
        result.append(escape(text[last:match.start()]).replace("\n", "<br>"))
        result.append(formula_html(next(group for group in match.groups() if group is not None)))
        last = match.end()
    result.append(escape(text[last:]).replace("\n", "<br>"))
    return "".join(result)
