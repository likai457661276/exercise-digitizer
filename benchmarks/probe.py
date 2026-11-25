"""Run the real MinerU adapter against explicitly selected, authorized samples."""
import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import httpx

from app.config import MinerUSettings
from app.errors import AppError
from app.mineru import MinerU


def probe(path, model):
    config = MinerUSettings(mineru_model_version=model)
    start = time.monotonic()

    def check_deadline():
        if time.monotonic() - start >= config.mineru_timeout_seconds:
            raise AppError("mineru_timeout", "超过解析截止时间。")

    report = {"file": path.name, "model": model, "is_ocr": True}
    stage = "submitting"
    try:
        with httpx.Client(timeout=30) as client:
            service = MinerU(config, client)
            data_id = uuid4().hex
            batch, url = service.request_upload(path.name, data_id, service.run_config())
            stage = "uploading"
            service.upload(url, path, check_deadline)
            stage = "parsing"
            while True:
                check_deadline()
                result = service.status(batch, data_id) or {}
                if result.get("state") == "failed":
                    raise AppError("mineru_failed", "供应方报告解析失败。")
                if result.get("state") == "done":
                    stage = "downloading"
                    stored = service.download(result.get("full_zip_url"), check_deadline)
                    report.update(status="succeeded", sha256=stored.sha256, bytes=stored.size)
                    break
                time.sleep(config.mineru_poll_interval_seconds)
    except AppError as exc:
        report.update(status="failed", error=exc.code, message=exc.message, stage=stage)
    except httpx.HTTPError as exc:
        response = getattr(exc, "response", None)
        report.update(status="failed", error=type(exc).__name__, stage=stage)
        if response is not None:
            report["http_status"] = response.status_code
    report["seconds"] = round(time.monotonic() - start, 2)
    print(json.dumps(report, ensure_ascii=False), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--model", default=os.environ.get("MINERU_MODEL_VERSION") or MinerUSettings().mineru_model_version,
                        choices=["vlm", "pipeline"])
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        reports = list(pool.map(lambda path: probe(path, args.model), args.files))
    if args.report:
        args.report.write_text(json.dumps(reports, ensure_ascii=False, indent=2) + "\n")
    return int(any(item["status"] != "succeeded" for item in reports))


if __name__ == "__main__":
    sys.exit(main())
