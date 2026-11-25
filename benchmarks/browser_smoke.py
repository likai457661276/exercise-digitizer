"""Run a local browser acceptance scenario through Chrome DevTools MCP."""
import argparse
import json
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from zipfile import ZipFile


class Chrome:
    def __init__(self, working: Path):
        profile = working / "profile"
        self.downloads = working / "downloads"
        self.downloads.mkdir()
        preferences = profile / "Default" / "Preferences"
        preferences.parent.mkdir(parents=True)
        preferences.write_text(json.dumps({
            "download": {"default_directory": str(self.downloads), "prompt_for_download": False},
        }))
        self.process = subprocess.Popen([
            "npx", "--yes", "chrome-devtools-mcp@1.14.0", "--headless",
            f"--user-data-dir={profile}", "--viewport=1440x1000", "--no-usage-statistics",
            "--no-performance-crux", "--no-source-maps",
        ], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.message_id = 0
        self.rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                "clientInfo": {"name": "digitizer-smoke", "version": "1.0"}})
        self.rpc("notifications/initialized", wait=False)

    def rpc(self, method, params=None, *, wait=True):
        self.message_id += 1
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        if wait:
            message["id"] = self.message_id
        self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.process.stdin.flush()
        if not wait:
            return None
        while line := self.process.stdout.readline():
            answer = json.loads(line)
            if answer.get("id") == self.message_id:
                if "error" in answer:
                    raise RuntimeError(answer["error"])
                return answer["result"]
        raise RuntimeError("Chrome DevTools MCP exited.")

    def call(self, name, **arguments):
        result = self.rpc("tools/call", {"name": name, "arguments": arguments})
        output = "\n".join(item["text"] for item in result.get("content", []) if item["type"] == "text")
        if result.get("isError"):
            raise RuntimeError(f"{name}: {output}")
        return output

    def open(self, url):
        response = self.call("new_page", url=url)
        matches = re.findall(r"(?m)^\s*(\d+):.*\[selected\]", response)
        if not matches:
            raise RuntimeError(f"Cannot find selected page: {response}")
        return int(matches[-1])

    def snap(self, page):
        return self.call("take_snapshot", pageId=page)

    def eval(self, page, body):
        result = self.call("evaluate_script", pageId=page, function="() => {" + body + "}")
        match = re.search(r"```(?:json)?\s*(.*?)\s*```", result, re.DOTALL)
        if match:
            return json.loads(match.group(1))
        raise RuntimeError(result)

    def click(self, page, role, label):
        snapshot = self.snap(page)
        matches = re.findall(rf'uid=([\d_]+) {role} "(?:[^"\n]+ )?{re.escape(label)}"', snapshot)
        if not matches:
            raise RuntimeError(f"Missing {role}: {label}\n{snapshot[-4000:]}")
        self.call("click", pageId=page, uid=matches[0])

    def until(self, page, body, *, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if result := self.eval(page, body):
                return result
            time.sleep(0.6)
        raise RuntimeError(f"Condition timed out: {body}\n{self.snap(page)[-4500:]}")

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            self.process.wait(timeout=8)


def option(chrome, page, selector, label):
    name = re.search(r'aria-label="([^"]+)"', selector).group(1)
    if not chrome.eval(page, f"return document.querySelector({json.dumps(selector)}).getAttribute('aria-expanded') === 'true'"):
        chrome.click(page, "combobox", name)
    chrome.eval(page, f"""
      const input = document.querySelector({json.dumps(selector)});
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, {json.dumps(label, ensure_ascii=False)});
      input.dispatchEvent(new Event('input', {{bubbles: true}})); return true;
    """)
    chrome.until(page, """
      return Array.from(document.querySelectorAll('.ant-select-item-option-content'))
        .some(node => node.getBoundingClientRect().width > 0);
    """)
    chosen = chrome.eval(page, f"""
      const target = Array.from(document.querySelectorAll('.ant-select-item-option-content'))
        .find(node => node.textContent.trim() === {json.dumps(label, ensure_ascii=False)}
           && node.getBoundingClientRect().width > 0);
      if (!target) return false;
      target.click(); return true;
    """)
    if not chosen:
        raise RuntimeError(f"Visible select option not found: {label}")
    chrome.eval(page, f"document.querySelector({json.dumps(selector)}).blur(); return true;")
    chrome.until(page, f"return document.querySelector({json.dumps(selector)}).getAttribute('aria-expanded') === 'false';")


def start(chrome, base, source, temporary):
    page = chrome.open(base + "/materials")
    copied = temporary / f"smoke-{int(time.time())}-{source.name}"
    shutil.copyfile(source, copied)
    snapshot = chrome.snap(page)
    matched = re.search(r'uid=([\d_]+) button "选择文件"', snapshot)
    assert matched, snapshot
    chrome.call("upload_file", pageId=page, uid=matched.group(1), filePaths=[str(copied)])
    filename = json.dumps(copied.name)
    review_url = chrome.until(page, f"""
      const row = [...document.querySelectorAll('tbody tr')].find(row => row.textContent.includes({filename}));
      if (row?.innerText.includes('解析失败')) throw Error(row.innerText);
      return row?.querySelector('a[href*="/materials/review/"]')?.href ?? false;
    """, timeout=95)
    chrome.call("navigate_page", pageId=page, type="url", url=review_url)
    chrome.until(page, """
      return document.querySelector('canvas')?.width > 500 && document.querySelectorAll('.question-choices button').length === 5
        && document.querySelector('.tiptap .katex') !== null;
    """)
    print("PASS real upload, scan OCR, PDF preview, 5 candidates, rendered formula", flush=True)

    chrome.eval(page, """
      const node = document.querySelector('.tiptap'); node.focus();
      const text = node.querySelector('p').firstChild;
      const range = new Range(); range.setStart(text, 4); range.collapse(true);
      const selection = getSelection(); selection.removeAllRanges(); selection.addRange(range);
      document.dispatchEvent(new Event('selectionchange'));
      return true;
    """)
    chrome.click(page, "button", "在光标处拆题")
    chrome.until(page, "return document.querySelectorAll('.question-choices button').length === 6;")
    chrome.click(page, "button", "与下一题合并")
    chrome.until(page, "return document.querySelectorAll('.question-choices button').length === 5;")
    print("PASS split at cursor and merge neighboring drafts", flush=True)

    chrome.eval(page, """
      const editor = document.querySelector('.draft .tiptap');
      editor.focus();
      getSelection().collapse(editor.lastChild, editor.lastChild.childNodes.length);
      document.execCommand('insertText', false, '（校验）'); return true;
    """)
    chrome.click(page, "button", "保存草稿")
    chrome.until(page, "return document.querySelector('.review-footer')?.innerText.includes('修订 2');")
    assert chrome.eval(page, "return document.querySelector('.draft .tiptap').innerText.includes('（校验）');")

    return page, copied.name


def scenario(chrome, base, source, output, temporary, resume):
    if resume:
        page = chrome.open(base + "/materials/review/" + resume)
        filename = chrome.until(page, "return document.querySelector('.page-heading p')?.textContent;")
        print("RESUME approval on the existing browser smoke-test material", flush=True)
    else:
        page, filename = start(chrome, base, source, temporary)
    for index in range(5):
        chrome.eval(page, f"document.querySelectorAll('.question-choices button')[{index}].click(); return true")
        chrome.until(page, f"return document.querySelectorAll('.question-choices button')[{index}]?.getAttribute('aria-pressed') === 'true';")
        if chrome.eval(page, f"return document.querySelectorAll('.question-choices button')[{index}].innerText.includes('✓');"):
            continue
        option(chrome, page, 'input[aria-label="标签"]', "数学")
        option(chrome, page, 'input[aria-label="标签"]', "未知")
        chrome.click(page, "button", "确认入库")
        chrome.until(page, f"return document.querySelectorAll('.question-choices button')[{index}]?.innerText.includes('✓');")
    chrome.eval(page, "document.querySelector('.unassigned .ant-collapse-header')?.click(); return true;")
    chrome.until(page, "return document.querySelectorAll('.unassigned li').length > 0;")
    chrome.eval(page, """
      Array.from(document.querySelectorAll('.unassigned button'))
        .filter(node => node.textContent.replace(/\\s/g, '') === '排除').forEach(node => node.click());
      return true;
    """)
    chrome.click(page, "button", "完成整份审核")
    chrome.until(page, "return document.body.innerText.includes('材料已审核');")
    print("PASS persisted edit, tags, approvals and frozen ground truth", flush=True)

    shot = temporary / "review.png"
    chrome.call("take_screenshot", pageId=page, format="png", filePath=str(shot))
    shutil.copyfile(shot, output / shot.name)
    library = chrome.open(base + "/library")
    chrome.until(library, "return document.querySelectorAll('tbody tr[data-row-key]').length >= 5;")
    chrome.eval(library, """
      const search = document.querySelector('input[aria-label="题干关键词"]');
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(search, '长方形');
      search.dispatchEvent(new Event('input', { bubbles: true }));
      document.querySelector('button.ant-input-search-button').click(); return true;
    """)
    chrome.until(library, "return document.querySelector('tbody tr[data-row-key]')?.innerText.includes('长方形');")
    chrome.click(library, "button", "查看详情")
    chrome.click(library, "link", "离线 ZIP")
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and not list(chrome.downloads.glob("exercise-*.zip")):
        time.sleep(0.3)
    archive_path = next(chrome.downloads.glob("exercise-*.zip"))
    shutil.copyfile(archive_path, output / "exercise-with-image.zip")
    extracted = temporary / "offline"
    with ZipFile(archive_path) as z:
        z.extractall(extracted)
    offline = chrome.open((extracted / "index.html").as_uri())
    chrome.until(offline, """
      return [...document.images].some(image => image.complete && image.naturalWidth > 0);
    """)
    external = chrome.eval(offline, "return performance.getEntriesByType('resource').filter(e => /^https?:/.test(e.name)).length;")
    assert external == 0
    print("PASS keyword filter, downloadable ZIP and offline image", flush=True)

    quality = chrome.open(base + "/quality")
    chrome.until(quality, "return document.querySelector('input[aria-label=自动快照]') !== null;")
    pattern = filename
    for label in ("自动快照", "人工标准"):
        chrome.click(quality, "combobox", label)
        chrome.until(quality, "return document.querySelector('.ant-select-item-option-content') !== null;")
        selected = chrome.eval(quality, f"""
          const option = [...document.querySelectorAll('.ant-select-item-option-content')]
            .find(node => node.textContent.includes({json.dumps(pattern)}) && node.getBoundingClientRect().width > 0);
          if (!option) return false; option.click(); return true;
        """)
        assert selected, chrome.snap(quality)
    chrome.click(quality, "button", "生成配对")
    chrome.until(quality, "return document.body.innerText.includes('评估结果') && document.body.innerText.includes('未评估');")
    print("PASS evaluation pairs and explicit unassessed metrics", flush=True)
    for name, browser_page in (("review", page), ("library", library), ("quality", quality), ("offline", offline)):
        (output / f"{name}-console.txt").write_text(chrome.call("list_console_messages", pageId=browser_page, types=["error"]))
        (output / f"{name}-network.txt").write_text(chrome.call("list_network_requests", pageId=browser_page, pageSize=100))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--base", default="http://127.0.0.1:5173")
    parser.add_argument("--resume", help="Resume after the edit step on an existing smoke-test run ID")
    parser.add_argument("--output", type=Path, default=Path("storage/verification"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="digitizer-chrome-") as folder:
        working = Path(folder)
        chrome = Chrome(working)
        try:
            scenario(chrome, args.base, args.source, args.output, working, args.resume)
        finally:
            chrome.close()


if __name__ == "__main__":
    main()
