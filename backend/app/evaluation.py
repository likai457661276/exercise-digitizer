import csv
from collections import Counter
from io import StringIO
from statistics import median
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from .content import Contents
from .errors import AppError
from .models import EvaluationRun, ParseRun, Resource, Snapshot
from .review import require
from .schemas import EvaluationIn, MatchIn

EVALUATOR_VERSION = "1.0"


def suggested_matches(candidates, exercises, same_run, events) -> list[MatchIn]:
    candidates_by_key = {item["key"]: item for item in candidates}
    by_exercise = {item["exercise_id"]: item["predicted_key"] for item in candidates if item.get("exercise_id")}
    ancestors = {identifier: {key} for identifier, key in by_exercise.items()}
    if same_run:
        for event in events:
            details = event["details"]
            input_keys = set().union(*(ancestors.get(old, set()) for old in details.get("old_ids", [])))
            ancestors.update((new, input_keys) for new in details.get("new_ids", []))

    edges = []
    for target in exercises:
        keys = set()
        if same_run:
            keys = ancestors.get(target["id"], set())
            if key := target.get("predicted_key"):
                keys = keys | {key}
        if not keys and target["question_no"]:
            choices = [item["key"] for item in candidates
                       if item["question_no"] == target["question_no"]
                       and set(item["pages"]) & set(target["source"]["pages"])]
            if len(choices) == 1:
                keys = {choices[0]}
        keys = keys & candidates_by_key.keys()
        targets = {target["id"]}
        related = [(existing, group) for existing, group in edges if existing & keys]
        for existing, group in related:
            edges.remove((existing, group))
            keys |= existing
            targets |= group
        edges.append((keys, targets))
    used = set().union(*(keys for keys, _ in edges))
    edges += [({key}, set()) for key in candidates_by_key.keys() - used]
    return [MatchIn(predicted_keys=sorted(keys), ground_truth_ids=sorted(ids))
            for keys, ids in sorted(edges, key=lambda item: (sorted(item[0]), sorted(item[1])))]


def metric(correct: int, total: int, *, pending=False, assessed=True) -> dict:
    return {
        "correct": correct if assessed else None, "total": total,
        "value": round(correct / total, 6) if total and assessed and not pending else None,
        "status": "unassessed" if not assessed else "partial" if pending else "assessed" if total else "na",
    }


def validate_matches(matches, candidate_keys, truth_keys):
    seen_predictions, seen_truth = set(), set()
    for group in matches:
        p, t = set(group.predicted_keys), {str(value) for value in group.ground_truth_ids}
        if (not (p or t) or not p <= candidate_keys or not t <= truth_keys
                or seen_predictions & p or seen_truth & t
                or len(p) != len(group.predicted_keys) or len(t) != len(group.ground_truth_ids)):
            raise AppError("invalid_alignment", "配对含有不存在或重复的题目。")
        if group.boundary_correct is True and (len(p) != 1 or len(t) != 1):
            raise AppError("invalid_boundary", "只有一对一配对可标记为边界正确。")
        seen_predictions |= p
        seen_truth |= t
    return [*matches, *(MatchIn(predicted_keys=[key]) for key in sorted(candidate_keys - seen_predictions)),
            *(MatchIn(ground_truth_ids=[UUID(key)]) for key in sorted(truth_keys - seen_truth))]


def check_units(annotation, expected, actual, kind):
    if annotation is not None:
        if annotation.total != expected or annotation.correct > actual:
            noun = "公式" if kind == "formula" else "配图"
            raise AppError(f"invalid_{kind}_count", f"{noun}分母须等于标准题中的数量，正确数不能超过自动识别数。")
        return annotation.correct, False
    return 0, bool(expected and actual)



def measure(matches, predictions, standards, events, *, assessed):
    boundaries = pristine = rendered = correct_formulas = correct_figures = 0
    reviewed_complete = 0
    pending_boundary = pending_content = pending_render = pending_formula = pending_figure = pending_reviewed = False
    errors = Counter()
    expected_formulas = sum(len(Contents(item["content_html"]).formulas) for item in standards.values())
    expected_figures = sum(len(Contents(item["content_html"]).assets) for item in standards.values())
    items = []
    for match in matches:
        p, t = len(match.predicted_keys), len(match.ground_truth_ids)
        kinds = set(match.error_types)
        if not p:
            kinds.add("missing")
        if not t:
            kinds.add("duplicate" if "duplicate" in kinds else "unexpected")
        if p and t and (p != 1 or t != 1 or match.boundary_correct is False):
            kinds.add("boundary")
        exact = p == t == 1 and match.boundary_correct is True
        boundaries += int(exact)
        pending_boundary |= p == t == 1 and match.boundary_correct is None
        pending_render |= p > 0 and match.render_correct is None
        if match.render_correct is True:
            rendered += p
        formula_total = sum(len(Contents(standards[str(key)]["content_html"]).formulas) for key in match.ground_truth_ids)
        figure_total = sum(len(Contents(standards[str(key)]["content_html"]).assets) for key in match.ground_truth_ids)
        actual_formulas = sum(len(Contents(predictions[key]["content_html"]).formulas) for key in match.predicted_keys)
        actual_figures = sum(len(Contents(predictions[key]["content_html"]).assets) for key in match.predicted_keys)
        group_formulas, pending_group_formulas = check_units(match.formula, formula_total, actual_formulas, "formula")
        group_figures, pending_group_figures = check_units(match.figure, figure_total, actual_figures, "figure")
        if match.reviewed_complete_count is not None and match.reviewed_complete_count > t:
            raise AppError("invalid_reviewed_count", "完整题数不能超过本组标准题数。")
        pending_reviewed |= t > 0 and match.reviewed_complete_count is None
        reviewed_complete += match.reviewed_complete_count or 0
        pending_formula |= pending_group_formulas
        pending_figure |= pending_group_figures
        correct_formulas += group_formulas
        correct_figures += group_figures
        if p and not pending_group_formulas and group_formulas < formula_total:
            kinds.add("formula")
        if p and not pending_group_figures and group_figures < figure_total:
            kinds.add("figure")
        if match.content_correct is False:
            kinds.add("text")
        if match.render_correct is False:
            kinds.add("render")
        pending_content |= p == t == 1 and (match.boundary_correct is None or (
            exact and (match.content_correct is None or pending_group_formulas or pending_group_figures)
        ))
        pristine += int(exact and match.content_correct is True and group_formulas == formula_total
                        and group_figures == figure_total and not kinds)
        errors.update(kinds)
        items.append(match.model_dump(mode="json") | {"errors": sorted(kinds)})
    activity = Counter()
    for event in events:
        if event["exercise_id"] and event["duration_seconds"]:
            activity[event["exercise_id"]] += event["duration_seconds"]
        errors.update(event["errors"])
    times = sorted(activity.values())
    metrics = {
        "boundary_precision": metric(boundaries, len(predictions), pending=pending_boundary, assessed=assessed),
        "boundary_recall": metric(boundaries, len(standards), pending=pending_boundary, assessed=assessed),
        "formula_accuracy": metric(correct_formulas, expected_formulas, pending=pending_formula, assessed=assessed),
        "figure_accuracy": metric(correct_figures, expected_figures, pending=pending_figure, assessed=assessed),
        "without_edit": metric(pristine, len(standards), pending=pending_content, assessed=assessed),
        "html_render": metric(rendered, len(predictions), pending=pending_render, assessed=assessed),
        "reviewed_completeness": metric(reviewed_complete, len(standards), pending=pending_reviewed, assessed=assessed),
        "active_seconds": sum(times),
        "seconds_median": median(times) if times else None,
        "seconds_p90": times[(len(times) * 9 + 9) // 10 - 1] if times else None,
    }
    return metrics, {"matches": items, "errors": dict(errors) if assessed else {}, "assessed": assessed}


def determinism(session: Session, run: ParseRun, pred: Snapshot):
    comparable = list(session.scalars(
        select(Snapshot).join(ParseRun, Snapshot.parse_run_id == ParseRun.id)
        .where(Snapshot.id != pred.id, Snapshot.stage == "predicted", ParseRun.raw_resource_id == run.raw_resource_id,
               ParseRun.pipeline_version == run.pipeline_version, ParseRun.config == run.config)
    ))
    return metric(sum(item.payload.get("digest") == pred.payload.get("digest") for item in comparable),
                  len(comparable), assessed=bool(comparable))


def evaluate(session: Session, data: EvaluationIn) -> EvaluationRun:
    predicted = require(session, Snapshot, data.prediction_snapshot_id)
    truth = require(session, Snapshot, data.ground_truth_snapshot_id)
    if (predicted.stage, truth.stage) != ("predicted", "ground_truth"):
        raise AppError("invalid_snapshot_pair", "请选择自动预测与人工标准快照。")
    predicted_run = require(session, ParseRun, predicted.parse_run_id)
    truth_run = require(session, ParseRun, truth.parse_run_id)
    raw_source = require(session, Resource, predicted_run.source_resource_id)
    if raw_source.sha256 != require(session, Resource, truth_run.source_resource_id).sha256:
        raise AppError("different_materials", "只能比较同一材料的执行。")
    candidates = predicted.payload["candidates"]
    exercises = truth.payload["exercises"]
    events = truth.payload.get("events", [])
    predictions = {item["key"]: item for item in candidates}
    standards = {item["id"]: item for item in exercises}
    matches = (suggested_matches(candidates, exercises, predicted_run.id == truth_run.id, events)
               if data.matches is None else validate_matches(data.matches, set(predictions), set(standards)))
    metrics, details = measure(matches, predictions, standards, events, assessed=data.matches is not None)
    metrics["determinism"] = determinism(session, predicted_run, predicted)
    metrics["review_wall_seconds"] = truth.payload.get("wall_seconds")
    details.update(source=raw_source.original_name, rule_version=predicted_run.pipeline_version)
    result = EvaluationRun(
        prediction_snapshot_id=predicted.id, ground_truth_snapshot_id=truth.id,
        evaluator_version=EVALUATOR_VERSION, metrics=metrics, details=details,
    )
    session.add(result)
    session.flush()
    return result


def report_csv(result: EvaluationRun) -> str:
    output = StringIO()
    rows = csv.writer(output)
    rows.writerow(["metric", "correct", "total", "value", "status"])
    for key, value in result.metrics.items():
        if isinstance(value, dict):
            rows.writerow([key, value["correct"], value["total"], value["value"], value["status"]])
        else:
            rows.writerow([key, "", "", value, "assessed" if value is not None else "unassessed"])
    rows.writerow([])
    rows.writerow(["error", "count"])
    rows.writerows(sorted(result.details["errors"].items()))
    return "\ufeff" + output.getvalue()
