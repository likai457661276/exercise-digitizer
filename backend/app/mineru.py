from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .config import MinerUSettings, settings
from .errors import AppError
from .storage import CHUNK_SIZE, StoredFile, file_chunks, store_chunks


class MinerU:
    def __init__(self, config: MinerUSettings, client: httpx.Client):
        self.config = config
        self.client = client

    def run_config(self) -> dict:
        return {
            "provider": "mineru",
            "provider_version": None,
            "model_version": self.config.mineru_model_version,
            "language": self.config.mineru_language,
            "is_ocr": True,
            "enable_formula": True,
            "enable_table": True,
        }

    def api(self, method: str, suffix: str, **kwargs) -> dict:
        token = self.config.mineru_api_key.get_secret_value()
        if not token:
            raise AppError("mineru_key_missing", "未配置 MinerU API Key。")
        url = self.config.mineru_base_url.rstrip("/") + suffix
        response = self.client.request(method, url, headers={"Authorization": f"Bearer {token}"}, **kwargs)
        if response.status_code in (401, 403):
            raise AppError("mineru_unauthorized", "MinerU 拒绝了认证，请核对 API Key。")
        response.raise_for_status()
        try:
            payload = response.json()
        except ValueError as exc:
            raise AppError("mineru_invalid_response", "MinerU 返回了无法读取的响应。") from exc
        if not isinstance(payload, dict):
            raise AppError("mineru_invalid_response", "MinerU 返回了无效的响应结构。")
        if payload.get("code") != 0:
            code = payload.get("code")
            detail = f"（代码 {code}）" if isinstance(code, int) else ""
            raise AppError("mineru_rejected", f"MinerU 拒绝了请求{detail}。")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise AppError("mineru_invalid_response", "MinerU 返回的数据结构无效。")
        return data

    def request_upload(self, filename: str, data_id: str, config: dict, timeout: float = 30) -> tuple[str, str]:
        data = self.api("POST", "/file-urls/batch", timeout=timeout, json={
            "model_version": config["model_version"], "language": config["language"],
            "enable_formula": config["enable_formula"], "enable_table": config["enable_table"],
            "files": [{"name": filename, "data_id": data_id, "is_ocr": config["is_ocr"]}],
        })
        batch_id, urls = data.get("batch_id"), data.get("file_urls")
        if not isinstance(batch_id, str) or not batch_id or not isinstance(urls, list) or len(urls) != 1:
            raise AppError("mineru_missing_upload", "MinerU 未返回有效的上传信息。")
        validate_signed_url(urls[0])
        return batch_id, urls[0]

    def upload(self, url: str, path: Path, check_deadline: Callable[[], float | None]) -> None:
        validate_signed_url(url)
        with path.open("rb") as source:
            def chunks():
                for part in file_chunks(source):
                    check_deadline()
                    yield part

            response = self.client.put(url, content=chunks(), timeout=check_deadline() or 30,
                                       headers={"Content-Length": str(path.stat().st_size)})
            response.raise_for_status()

    def status(self, batch_id: str, data_id: str, timeout: float = 30) -> dict | None:
        result = self.api("GET", f"/extract-results/batch/{batch_id}", timeout=timeout).get("extract_result")
        if not isinstance(result, list):
            raise AppError("mineru_invalid_status", "MinerU 未返回任务列表。")
        if not result:
            return None
        if len(result) != 1 or not isinstance(result[0], dict):
            raise AppError("mineru_invalid_status", "无法确定 MinerU 返回的任务。")
        if result[0].get("data_id") not in (None, "", data_id):
            raise AppError("mineru_invalid_status", "MinerU 返回的任务标识与本地执行不符。")
        return result[0]

    def download(self, url: str, check_deadline: Callable[[], float | None]) -> StoredFile:
        validate_signed_url(url)
        with self.client.stream("GET", url, timeout=check_deadline() or 30) as response:
            response.raise_for_status()

            def chunks():
                for part in response.iter_bytes(CHUNK_SIZE):
                    check_deadline()
                    yield part

            stored, _ = store_chunks(chunks(), settings().result_max_bytes)
            return stored


def validate_signed_url(value: object) -> None:
    if not isinstance(value, str):
        raise AppError("mineru_invalid_url", "MinerU 未返回有效的文件链接。")
    url = urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.username or url.password:
        raise AppError("mineru_invalid_url", "MinerU 未返回有效的 HTTPS 文件链接。")
