# Exercise Digitizer

面向内部校验的小学数学习题数字化工具。导入截图或 PDF 后，MinerU OCR 提取文字、公式、表格和配图。审核员在双栏工作台编辑、拆合、确认，正式题可检索并导出为 JSON 或离线 ZIP。

## 启动

需要 Docker Compose。仓库根目录的 `.env` 用于 worker。首次部署可以从 `.env.example` 创建并填写 MinerU 精准解析 Key。

```sh
test -f .env || cp .env.example .env
docker compose up --build -d --wait
```

默认端口为 8080，可在根目录 `.env` 设置 `DIGITIZER_WEB_PORT`。当前本地实例使用 [18080](http://127.0.0.1:18080)，[API 文档](http://127.0.0.1:18080/api/docs) 使用同一端口。支持 PNG、JPEG、PDF 和 DOCX，包括纯扫描与混合 PDF。DOCX 保留原件，审核时使用 MinerU 返回的 PDF 预览和定位。导入即提交 OCR，存储原件和解析快照。可在材料列表打开解析记录，下载原始结果或重新切题。

工作台选择学科和年级后确认入库。处理完候选题和未分配内容后，点「完成整份审核」可创建人工标准。质量页选择同一材料的自动和人工快照，生成配对并录入判断。正式资源的修订生成新版本，离线 ZIP 解压后打开 `index.html`。

PostgreSQL 使用 Compose 命名卷，二进制文件位于仓库的 `storage/blobs`。当前文件大小上限 200 MB，PDF 页数上限 200。服务面向本机使用。

## 开发与验证

```sh
docker compose up -d --wait db
cd backend
uv sync --frozen --dev
uv run --frozen alembic upgrade head
uv run --frozen uvicorn app.main:app --host 127.0.0.1 --port 8000
```

在另一终端执行 `cd backend && uv run --frozen python -m app.worker`，前端使用 `cd frontend && pnpm install --frozen-lockfile && pnpm dev`。Vite 将请求转发到后端，打开 [本地前端](http://127.0.0.1:5173)。

- 后端检查使用 `cd backend && uv run --frozen pytest`。设置 `TEST_DATABASE_URL` 指向可供测试的 PostgreSQL 数据库后，集成测试在随机命名的隔离 schema 应用、校验并回滚迁移。
- 前端检查使用 `cd frontend && pnpm build`。更新契约时在后端执行 `uv run --frozen python -m app.openapi > ../docs/openapi.json`，然后在前端执行 `pnpm api:generate`。
- 生成自编样本和标注使用 `backend/.venv/bin/python benchmarks/generate.py`。可用 `--font` 指定 CJK 字体。同一来源文件固定进入开发集或验收集。
- Chrome DevTools MCP 冒烟使用 `python3 benchmarks/browser_smoke.py storage/benchmark/development/math-02-scan_pdf.pdf`，默认连接本地 Vite，`--base http://127.0.0.1:18080` 可验证容器前端。该命令会创建并审核一份可识别的自编样本，证据存入本地 `storage/verification`。
- 真实 MinerU 对照通过 `benchmarks/probe.py` 执行，显式传入已获准上传的样本文件。脱离网络的测试使用固定真实输出片段和明确标记的 HTTP 模拟。

详见 [数据与运维](docs/operations.md) 和 [验证记录](docs/validation.md)。
