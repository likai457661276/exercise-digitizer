import logging
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException

from . import exercise_routes, material_routes, quality_routes
from .errors import AppError
from .schemas import ErrorResponse

app = FastAPI(title="Exercise Digitizer", version="0.1.0", docs_url="/api/docs", openapi_url="/api/openapi.json")
log = logging.getLogger("digitizer.api")


def error(request, status, code, message):
    request_id = request.state.request_id
    return JSONResponse(status_code=status, content={"request_id": request_id, "code": code, "message": message},
                        headers={"X-Request-ID": request_id})


@app.middleware("http")
async def request_id(request: Request, call_next):
    request.state.request_id = uuid4().hex
    try:
        response = await call_next(request)
    except Exception as exc:
        log.error("request_id=%s exception=%s", request.state.request_id, type(exc).__name__)
        return error(request, 500, "internal_error", "服务暂时无法完成请求。")
    response.headers["X-Request-ID"] = request.state.request_id
    return response


@app.exception_handler(AppError)
async def app_error(request, exc):
    return error(request, exc.status, exc.code, exc.message)


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    return error(request, 422, "invalid_request", "请求参数格式有误或超出允许范围。")


@app.exception_handler(IntegrityError)
async def integrity_error(request, exc):
    return error(request, 409, "record_conflict", "记录已存在或与当前数据状态冲突。")


@app.exception_handler(HTTPException)
async def http_error(request, exc):
    return error(request, exc.status_code, "http_error", "无法访问请求的资源。")


@app.get("/api/health")
@app.get("/health", include_in_schema=False)
def health():
    return {"status": "ok"}


for router in (material_routes.router, exercise_routes.router, quality_routes.router):
    app.include_router(router, prefix="/api/v1", responses={
        404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, 422: {"model": ErrorResponse},
    })
