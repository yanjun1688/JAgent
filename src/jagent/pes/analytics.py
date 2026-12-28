"""只读聚合查询引擎：运行活动（Jobs + Runs）与 Eval 评测体系的分页检索和统计。"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .contracts import EventType, payload_job_id, payload_run_id
from .eval_service import load_eval_history, load_promoted_cases, validate_eval_run_id
from .harness.store import EventStore
from .job_runner import JobRunner
from .jobs import JobView
from .projection import RequestView, project


def _iso_utc(ts: float) -> str:
    if ts <= 0:
        return ""
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _paginate(
    items: Sequence[dict[str, Any]], page: int, page_size: int
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    size = max(1, min(int(page_size), 100))
    total = len(items)
    total_pages = max(1, (total + size - 1) // size)
    cur = max(1, min(int(page), total_pages))
    start = (cur - 1) * size
    return list(items[start : start + size]), {
        "page": cur,
        "page_size": size,
        "total": total,
        "total_pages": total_pages,
    }


def _group_runs(store: EventStore) -> dict[str, list[Any]]:
    grouped: dict[str, list[Any]] = {}
    for ev in store.read():
        rid = payload_run_id(ev)
        if rid:
            grouped.setdefault(rid, []).append(ev)
    return grouped


def _job_timestamps(store: EventStore) -> dict[str, tuple[float, float]]:
    bounds: dict[str, tuple[float, float]] = {}
    for ev in store.read():
        jid = payload_job_id(ev)
        if not jid:
            continue
        cur_min, cur_max = bounds.get(jid, (ev.at, ev.at))
        bounds[jid] = (min(cur_min, ev.at), max(cur_max, ev.at))
    return bounds


def _run_summary_text(rv: RequestView) -> str:
    if isinstance(rv.summary, dict):
        conclusion = str(rv.summary.get("conclusion") or "").strip()
        if conclusion:
            return conclusion[:1200]
    if isinstance(rv.clarify, dict):
        question = str(rv.clarify.get("question") or "").strip()
        if question:
            return f"[反问] {question}"[:1200]
    return (rv.failure_reason or "").strip()[:1200]


def _run_step_trace(rv: RequestView, *, prefix: str = "") -> list[dict[str, Any]]:
    ordered = rv.step_order or list(rv.steps.keys())
    rows: list[dict[str, Any]] = []
    for sid in ordered:
        step = rv.steps.get(sid)
        if step is None:
            continue
        rows.append(
            {
                "step_id": f"{prefix}{sid}",
                "tool": step.tool,
                "status": step.status,
                "duration_ms": int(step.duration_ms or 0),
                "error_code": step.error_code or "",
            }
        )
        if len(rows) >= 20:
            break
    return rows


def _build_run_row(rid: str, evs: list[Any], rv: RequestView) -> dict[str, Any]:
    title = rid
    for ev in evs:
        if ev.type is EventType.CONTEXT_CREATED:
            raw = str(ev.payload.get("text") or "").strip()
            if raw:
                title = raw
            break
    tokens_in = sum(int(m.get("tokens_in") or 0) for m in rv.model_calls)
    tokens_out = sum(int(m.get("tokens_out") or 0) for m in rv.model_calls)
    tokens_cached = sum(int(m.get("tokens_cached") or 0) for m in rv.model_calls)
    step_ms = sum(int(s.duration_ms or 0) for s in rv.steps.values())
    wall_ms = int(max(0.0, evs[-1].at - evs[0].at) * 1000) if len(evs) >= 2 else 0
    tools = sorted({s.tool for s in rv.steps.values() if s.tool})
    return {
        "id": rid,
        "kind": "run",
        "title": title,
        "status": rv.status,
        "created_at": _iso_utc(evs[0].at),
        "sort_ts": float(evs[0].at),
        "duration_ms": step_ms or wall_ms,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "tokens_cached": tokens_cached,
        "epochs_used": 0,
        "max_epochs": 0,
        "replans": len(rv.revised),
        "failure_reason": rv.failure_reason or "",
        "summary_text": _run_summary_text(rv),
        "steps": _run_step_trace(rv),
        "tools": tools,
        "detail_path": f"/runs/{rid}",
    }


def _build_job_row(
    job: JobView,
    run_views: dict[str, RequestView],
    ts_bounds: dict[str, tuple[float, float]],
) -> dict[str, Any]:
    first_at, last_at = ts_bounds.get(job.job_id, (0.0, 0.0))
    tokens_in = sum(int(m.get("tokens_in") or 0) for m in job.model_calls)
    tokens_out = sum(int(m.get("tokens_out") or 0) for m in job.model_calls)
    tokens_cached = sum(int(m.get("tokens_cached") or 0) for m in job.model_calls)
    duration_ms = sum(int(m.get("duration_ms") or 0) for m in job.model_calls)
    replans = 0
    tools_set: set[str] = set()
    steps: list[dict[str, Any]] = []
    last_summary = ""
    for ep in job.epochs:
        rv = run_views.get(ep.epoch_run_id)
        if rv is None:
            continue
        tokens_in += sum(int(m.get("tokens_in") or 0) for m in rv.model_calls)
        tokens_out += sum(int(m.get("tokens_out") or 0) for m in rv.model_calls)
        tokens_cached += sum(int(m.get("tokens_cached") or 0) for m in rv.model_calls)
        replans += len(rv.revised)
        tools_set.update(s.tool for s in rv.steps.values() if s.tool)
        if len(steps) < 20:
            steps.extend(_run_step_trace(rv, prefix=f"E{ep.epoch}:")[: 20 - len(steps)])
        ep_sum = _run_summary_text(rv)
        if ep_sum:
            last_summary = ep_sum
    wall_ms = int(max(0.0, last_at - first_at) * 1000) if last_at > first_at else duration_ms
    failure_reason = job.reason if job.status in ("failed", "blocked", "cancelled") else ""
    return {
        "id": job.job_id,
        "kind": "job",
        "title": job.goal,
        "status": job.status,
        "created_at": _iso_utc(first_at),
        "sort_ts": float(first_at),
        "duration_ms": wall_ms,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "tokens_cached": tokens_cached,
        "epochs_used": job.epochs_used,
        "max_epochs": job.max_epochs,
        "replans": replans,
        "failure_reason": failure_reason,
        "summary_text": last_summary or (job.reason or ""),
        "steps": steps,
        "tools": sorted(tools_set),
        "detail_path": "/jobs",
    }


def _matches_activity(item: dict[str, Any], *, q: str, kind: str, status: str) -> bool:
    if kind in ("job", "run") and item["kind"] != kind:
        return False
    if status and item["status"] != status:
        return False
    if q:
        needle = q.lower()
        haystack = " ".join(
            [
                str(item["id"]),
                str(item["title"]),
                str(item["failure_reason"]),
                " ".join(item["tools"]),
            ]
        ).lower()
        if needle not in haystack:
            return False
    return True


_ACTIVITY_FAILURE_RULES: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (("sandbox_denied", "越界", "protected"), "sandbox", "沙箱 / 路径拦截"),
    (("not_found", "不存在", "missing"), "not_found", "文件 / 目标不存在"),
    (("timeout", "timed out", "连接", "connection"), "timeout", "超时或网络异常"),
    (("replan_unavailable", "invalid_args", "contract"), "plan_blocked", "规划或参数受阻"),
    (("needs_input", "clarify"), "clarify", "缺少输入（反问）"),
    (("cancelled", "取消"), "cancelled", "人工取消"),
)


def _classify_activity_failure(item: dict[str, Any]) -> tuple[str, str]:
    status = str(item.get("status") or "")
    reason = str(item.get("failure_reason") or "").lower()
    step_errs = " ".join(str(s.get("error_code") or "") for s in (item.get("steps") or ()))
    text = f"{status} {reason} {step_errs}".lower()
    for needles, key, label in _ACTIVITY_FAILURE_RULES:
        if any(n in text for n in needles):
            return key, label
    return "other", "其他失败"


def _aggregate_activity(
    filtered: list[dict[str, Any]],
    *,
    skip_token_run_ids: set[str] | None = None,
) -> dict[str, Any]:
    counts: Counter[str] = Counter(str(item["status"]) for item in filtered)
    total = len(filtered)
    completed = counts.get("completed", 0)
    skip = skip_token_run_ids or set()
    token_rows = [item for item in filtered if not (item.get("kind") == "run" and str(item.get("id") or "") in skip)]
    tokens_in = sum(int(item["tokens_in"]) for item in token_rows)
    tokens_out = sum(int(item["tokens_out"]) for item in token_rows)
    tokens_cached = sum(int(item.get("tokens_cached") or 0) for item in token_rows)
    avg_ms = int(sum(int(item["duration_ms"]) for item in filtered) / total) if total else 0
    total_replans = sum(int(item["replans"]) for item in token_rows)

    reason_counts: Counter[str] = Counter()
    group_counts: Counter[tuple[str, str]] = Counter()
    for item in filtered:
        reason = str(item["failure_reason"] or "").strip()
        if reason:
            reason_counts[reason[:60]] += 1
        elif int(item["replans"]) > 0:
            reason_counts["replan_triggered"] += int(item["replans"])
        if item["status"] in ("failed", "blocked", "needs_input"):
            group_counts[_classify_activity_failure(item)] += 1

    trend_src = list(reversed(filtered[:30]))
    trend = [
        {
            "label": str(item["id"])[-6:],
            "id": item["id"],
            "kind": item["kind"],
            "title": str(item["title"])[:36],
            "created_at": str(item.get("created_at") or ""),
            "duration_ms": int(item["duration_ms"]),
            "tokens": int(item["tokens_in"]) + int(item["tokens_out"]),
            "tokens_in": int(item["tokens_in"]),
            "tokens_out": int(item["tokens_out"]),
            "status": item["status"],
        }
        for item in trend_src
    ]

    return {
        "summary": {
            "total": total,
            "completed": completed,
            "failed": counts.get("failed", 0),
            "blocked": counts.get("blocked", 0),
            "waiting_human": counts.get("waiting_human", 0),
            "cancelled": counts.get("cancelled", 0),
            "active": counts.get("active", 0) + counts.get("running", 0),
            "pass_rate": round(completed / total, 4) if total else 0.0,
            "total_tokens_in": tokens_in,
            "total_tokens_out": tokens_out,
            "total_tokens_cached": tokens_cached,
            "cache_hit_rate": round(tokens_cached / tokens_in, 4) if tokens_in else 0.0,
            "avg_duration_ms": avg_ms,
            "total_replans": total_replans,
        },
        "status_distribution": [{"status": k, "count": v} for k, v in counts.most_common()],
        "trend": trend,
        "failure_reasons": [{"reason": r, "count": c} for r, c in reason_counts.most_common(8)],
        "failure_groups": [{"key": k, "label": label, "count": cnt} for (k, label), cnt in group_counts.most_common()],
    }


def query_activity(
    store: EventStore,
    jobs: JobRunner,
    *,
    q: str = "",
    kind: str = "all",
    status: str = "",
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """聚合查询真实运行（Jobs 与 Runs），支持关键词/类型/状态过滤、图表聚合与分页。"""
    grouped_runs = _group_runs(store)
    run_views: dict[str, RequestView] = {rid: project(evs) for rid, evs in grouped_runs.items()}
    ts_bounds = _job_timestamps(store)

    job_list = jobs.list_jobs(limit=200)

    rows: list[dict[str, Any]] = []
    for rid, evs in grouped_runs.items():
        rows.append(_build_run_row(rid, evs, run_views[rid]))
    for job in job_list:
        rows.append(_build_job_row(job, run_views, ts_bounds))

    rows.sort(key=lambda item: (-float(item["sort_ts"]), str(item["id"])))
    filtered = [item for item in rows if _matches_activity(item, q=q.strip(), kind=kind, status=status.strip())]
    present_jobs = {str(item["id"]) for item in filtered if item.get("kind") == "job"}
    skip_epoch_runs = {
        ep.epoch_run_id for job in job_list if job.job_id in present_jobs for ep in job.epochs if ep.epoch_run_id
    }
    agg = _aggregate_activity(filtered, skip_token_run_ids=skip_epoch_runs)
    page_items, page_meta = _paginate(filtered, page, page_size)
    cleaned_items = [{k: v for k, v in item.items() if k != "sort_ts"} for item in page_items]
    return {**agg, "items": cleaned_items, **page_meta}


def _load_baseline(
    repo_root: Path,
    eval_runs_dir: Path | None = None,
    run_id: str = "",
) -> tuple[dict[str, Any] | None, dict[str, dict[str, Any]]]:
    cleaned = run_id.strip()
    if cleaned and cleaned != "baseline" and eval_runs_dir is not None:
        safe_id = validate_eval_run_id(cleaned)
        path = eval_runs_dir / f"{safe_id}.json"
    else:
        path = repo_root / "data" / "eval_baseline.json"
    if not path.is_file():
        return None, {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, {}
    if not isinstance(raw, dict):
        return None, {}
    raw_meta = raw.get("meta")
    meta_raw: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
    raw_summary = raw.get("summary")
    summary_raw: dict[str, Any] = raw_summary if isinstance(raw_summary, dict) else {}
    baseline_meta = {
        "run_id": cleaned or "baseline",
        "model": str(meta_raw.get("model") or ""),
        "mode": str(meta_raw.get("mode") or ""),
        "timestamp": str(meta_raw.get("timestamp") or ""),
        "task_pass_rate": float(summary_raw.get("task_pass_rate") or 0.0),
        "first_try_plan_rate": float(summary_raw.get("first_try_plan_rate") or 0.0),
        "p50_ms": int(summary_raw.get("p50_ms") or 0),
        "p95_ms": int(summary_raw.get("p95_ms") or 0),
        "total_tokens_in": int(summary_raw.get("total_tokens_in") or 0),
        "total_tokens_out": int(summary_raw.get("total_tokens_out") or 0),
        "total_tokens_cached": int(summary_raw.get("total_tokens_cached") or 0),
        "cache_hit_rate": float(summary_raw.get("cache_hit_rate") or 0.0),
    }
    by_id: dict[str, dict[str, Any]] = {}
    for entry in raw.get("cases") or ():
        if isinstance(entry, dict) and entry.get("case_id"):
            by_id[str(entry["case_id"])] = entry
    return baseline_meta, by_id


def _eval_row(
    *,
    case_id: str,
    suite: str,
    category: str,
    prompt: str,
    tags: Sequence[str],
    expected_status: str,
    baseline_entry: dict[str, Any] | None,
) -> dict[str, Any]:
    mode = "online" if "online" in tags else "offline"
    if baseline_entry is None:
        return {
            "id": case_id,
            "suite": suite,
            "category": category,
            "mode": mode,
            "prompt": prompt,
            "tags": list(tags),
            "expected_status": expected_status,
            "actual_status": "",
            "baseline_status": "unrun",
            "duration_ms": 0,
            "tokens_in": 0,
            "tokens_out": 0,
            "tokens_cached": 0,
            "revisions": 0,
            "first_try_plan_ok": None,
            "tools_used": [],
            "reasons": [],
            "checks": [],
            "actual_output": "",
            "trace_steps": [],
            "trials": 1,
            "passed_trials": 0,
        }
    passed = bool(baseline_entry.get("passed"))
    b_status = "passed" if passed else "failed"
    raw_pt = baseline_entry.get("passed_trials")
    passed_trials = int(raw_pt) if isinstance(raw_pt, int) and not isinstance(raw_pt, bool) else (1 if passed else 0)
    return {
        "id": case_id,
        "suite": suite,
        "category": category,
        "mode": mode,
        "prompt": prompt,
        "tags": list(tags),
        "expected_status": expected_status,
        "actual_status": str(baseline_entry.get("status") or ""),
        "baseline_status": b_status,
        "duration_ms": int(baseline_entry.get("duration_ms") or 0),
        "tokens_in": int(baseline_entry.get("tokens_in") or 0),
        "tokens_out": int(baseline_entry.get("tokens_out") or 0),
        "tokens_cached": int(baseline_entry.get("tokens_cached") or 0),
        "revisions": int(baseline_entry.get("revisions") or 0),
        "first_try_plan_ok": bool(baseline_entry.get("first_try_plan_ok")),
        "tools_used": [str(t) for t in (baseline_entry.get("tools_used") or ())],
        "reasons": [str(r) for r in (baseline_entry.get("reasons") or ())],
        "checks": [dict(c) for c in (baseline_entry.get("checks") or ()) if isinstance(c, dict)],
        "actual_output": str(baseline_entry.get("actual_output") or ""),
        "trace_steps": [dict(s) for s in (baseline_entry.get("trace_steps") or ()) if isinstance(s, dict)],
        "trials": max(1, int(baseline_entry.get("trials") or 1)),
        "passed_trials": passed_trials,
    }


def _matches_eval(item: dict[str, Any], *, q: str, category: str, mode: str, status: str) -> bool:
    if category and item["category"] != category:
        return False
    if mode in ("offline", "online") and item["mode"] != mode:
        return False
    if status in ("passed", "failed", "unrun") and item["baseline_status"] != status:
        return False
    if q:
        needle = q.lower()
        haystack = " ".join(
            [str(item["id"]), str(item["prompt"]), str(item["category"]), " ".join(item["tags"])]
        ).lower()
        if needle not in haystack:
            return False
    return True


_FAILURE_GROUP_LABELS = {
    "over_clarify": "过度反问 (clarify)",
    "status_mismatch": "终态不符",
    "output_missing": "输出缺失关键内容",
    "tool_missing": "必用工具未命中",
    "tool_forbidden": "误用禁用工具",
    "file_check": "产物文件校验失败",
    "sourced_reasons": "缺少可信证据引用",
    "other": "其他失败",
}


_CHECK_TO_FAILURE_KEY = {
    "output_contains": "output_missing",
    "must_use_tool": "tool_missing",
    "any_of_tools": "tool_missing",
    "must_not_use_tool": "tool_forbidden",
    "file_check": "file_check",
    "sourced_reasons": "sourced_reasons",
}


def _classify_failure(item: dict[str, Any]) -> str:
    for chk in item.get("checks") or ():
        if not isinstance(chk, dict) or chk.get("passed", True):
            continue
        name = str(chk.get("name") or "")
        if name == "status_match":
            actual = str(chk.get("actual") or item.get("actual_status") or "")
            return "over_clarify" if actual == "needs_input" else "status_mismatch"
        return _CHECK_TO_FAILURE_KEY.get(name, "other")
    joined = " ".join(str(r) for r in (item.get("reasons") or ())).lower()
    for needle, key in (
        ("needs_input", "over_clarify"),
        ("status mismatch", "status_mismatch"),
        ("output missing", "output_missing"),
        ("missing required tool", "tool_missing"),
        ("missing any of tools", "tool_missing"),
    ):
        if needle in joined:
            return key
    return "other"


def _aggregate_evals(filtered: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(filtered)
    offline = sum(1 for item in filtered if item["mode"] == "offline")
    online = total - offline
    passed = sum(1 for item in filtered if item["baseline_status"] == "passed")
    failed = sum(1 for item in filtered if item["baseline_status"] == "failed")
    unrun = total - passed - failed
    evaluated = passed + failed

    cat_buckets: dict[str, dict[str, int]] = {}
    fail_counts: Counter[str] = Counter()
    for item in filtered:
        bucket = cat_buckets.setdefault(str(item["category"]), {"total": 0, "passed": 0, "failed": 0, "unrun": 0})
        bucket["total"] += 1
        bucket[str(item["baseline_status"])] += 1
        if item["baseline_status"] == "failed":
            fail_counts[_classify_failure(item)] += 1

    by_category = [
        {
            "category": cat,
            **counts,
            "pass_rate": round(counts["passed"] / (counts["passed"] + counts["failed"]), 4)
            if (counts["passed"] + counts["failed"])
            else 0.0,
        }
        for cat, counts in sorted(cat_buckets.items())
    ]
    failure_groups = [
        {"key": key, "label": _FAILURE_GROUP_LABELS.get(key, key), "count": cnt}
        for key, cnt in fail_counts.most_common()
    ]

    return {
        "summary": {
            "total_cases": total,
            "offline_cases": offline,
            "online_cases": online,
            "baseline_passed": passed,
            "baseline_failed": failed,
            "baseline_unrun": unrun,
            "baseline_pass_rate": round(passed / evaluated, 4) if evaluated else 0.0,
        },
        "by_category": by_category,
        "failure_groups": failure_groups,
        "status_distribution": [
            {"status": "passed", "count": passed},
            {"status": "failed", "count": failed},
            {"status": "unrun", "count": unrun},
        ],
    }


def query_evals(
    repo_root: Path,
    *,
    q: str = "",
    category: str = "",
    mode: str = "all",
    status: str = "all",
    run_id: str = "",
    hide_unrun: bool = False,
    page: int = 1,
    page_size: int = 20,
    eval_runs_dir: Path | None = None,
    eval_promoted_dir: Path | None = None,
    active_run: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """聚合查询 Eval 用例库（常规 / MCP / JobMemory）与基线/指定历史结果，支持失败优先排序与分页。"""
    from .eval.contracts import load_cases
    from .eval.job_memory import load_job_memory_cases

    baseline_meta, baseline_by_id = _load_baseline(repo_root, eval_runs_dir=eval_runs_dir, run_id=run_id)
    rows: list[dict[str, Any]] = []

    cases_dir = repo_root / "evals" / "cases"
    if cases_dir.is_dir():
        for case in load_cases(cases_dir, include_mcp=True):
            rows.append(
                _eval_row(
                    case_id=case.id,
                    suite="mcp" if case.category == "mcp" else "core",
                    category=case.category,
                    prompt=case.prompt,
                    tags=case.tags,
                    expected_status=case.expected.status,
                    baseline_entry=baseline_by_id.get(case.id),
                )
            )

    jm_dir = repo_root / "evals" / "job_memory"
    if jm_dir.is_dir():
        for jm_case in load_job_memory_cases(jm_dir):
            rows.append(
                _eval_row(
                    case_id=jm_case.id,
                    suite="job_memory",
                    category="job_memory",
                    prompt=jm_case.prompt,
                    tags=jm_case.tags,
                    expected_status=jm_case.expected.status,
                    baseline_entry=baseline_by_id.get(jm_case.id),
                )
            )

    for promoted in load_promoted_cases(eval_promoted_dir):
        rows.append(
            _eval_row(
                case_id=promoted.id,
                suite="promoted",
                category=promoted.category,
                prompt=promoted.prompt,
                tags=promoted.tags,
                expected_status=promoted.expected.status,
                baseline_entry=baseline_by_id.get(promoted.id),
            )
        )

    categories = sorted({str(item["category"]) for item in rows})
    filtered = [
        item for item in rows if _matches_eval(item, q=q.strip(), category=category.strip(), mode=mode, status=status)
    ]
    if hide_unrun and status == "all":
        filtered = [item for item in filtered if item.get("baseline_status") != "unrun"]
    status_rank = {"failed": 0, "passed": 1, "unrun": 2}
    filtered.sort(key=lambda item: (status_rank.get(str(item["baseline_status"]), 3), str(item["id"])))
    agg = _aggregate_evals(filtered)
    page_items, page_meta = _paginate(filtered, page, page_size)
    return {
        "baseline_meta": baseline_meta,
        "categories": categories,
        **agg,
        "items": page_items,
        **page_meta,
        "history": load_eval_history(eval_runs_dir),
        "active_run": active_run,
    }
