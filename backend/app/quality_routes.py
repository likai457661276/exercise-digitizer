from uuid import UUID

from fastapi import APIRouter, Query
from fastapi.responses import Response
from sqlalchemy import select

from .evaluation import evaluate, report_csv
from .material_routes import DB
from .models import EvaluationRun, Snapshot
from .review import require
from .schemas import EvaluationIn, EvaluationOptions, EvaluationOut

router = APIRouter()


@router.get("/evaluation-runs/snapshots", response_model=EvaluationOptions)
def snapshots(session: DB):
    rows = list(session.scalars(select(Snapshot).order_by(Snapshot.created_at.desc(), Snapshot.id.desc())))
    return EvaluationOptions(predictions=[row for row in rows if row.stage == "predicted"],
                             standards=[row for row in rows if row.stage == "ground_truth"])


@router.get("/evaluation-runs", response_model=list[EvaluationOut])
def evaluations(session: DB, limit: int = Query(100, ge=1, le=200)):
    return list(session.scalars(select(EvaluationRun)
                                .order_by(EvaluationRun.created_at.desc(), EvaluationRun.id.desc()).limit(limit)))


@router.post("/evaluation-runs", response_model=EvaluationOut, status_code=201)
def create_evaluation(data: EvaluationIn, session: DB):
    result = evaluate(session, data)
    session.commit()
    return result


@router.get("/evaluation-runs/{identifier}", response_model=EvaluationOut)
def evaluation(identifier: UUID, session: DB):
    return require(session, EvaluationRun, identifier)


@router.get("/evaluation-runs/{identifier}/export", response_model=EvaluationOut,
            responses={200: {"content": {"text/csv": {}}}})
def export_evaluation(identifier: UUID, session: DB, format: str = Query("json", pattern=r"^(json|csv)$")):
    result = require(session, EvaluationRun, identifier)
    if format == "csv":
        return Response(report_csv(result), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="evaluation-{identifier}.csv"'})
    return result
