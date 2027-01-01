"""Run the long-task memory evaluation suite (offline Scripted or online real model)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from jagent.pes.eval import EvalReport, JobMemoryCase, load_job_memory_cases, run_job_memory_suite
from jagent.pes.eval.contracts import compare_reports, format_report_markdown

from jagent.pes.model import from_env
from jagent.pes.wiring import load_dotenv


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run JAgent long-task memory evals.")
    parser.add_argument("--mode", choices=("offline", "online"), default="offline")
    parser.add_argument("--cases", type=Path, default=Path("evals/job_memory"))
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--compare", type=Path, default=None)
    parser.add_argument("--fail-on-regression", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = _parser().parse_args(argv)
    cases: tuple[JobMemoryCase, ...] = load_job_memory_cases(args.cases)
    if not cases:
        print("No matching job memory eval cases found.", file=sys.stderr)
        return 2
    model = None
    model_name = "offline-scripted"
    if args.mode == "online":
        env_map = dict(load_dotenv())
        env_map.update({key: value for key, value in os.environ.items() if key not in env_map})
        model = from_env(env_map)
        if model is None:
            print("Online eval requires a configured LLM in .env or environment.", file=sys.stderr)
            return 2
        model_name = env_map.get("LLM_MODEL_NAME") or env_map.get("JAGENT_LLM_MODEL") or "online"
    report = run_job_memory_suite(cases, mode=args.mode, model=model, model_name=model_name)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    diff = None
    if args.compare is not None:
        baseline = EvalReport.from_dict(json.loads(args.compare.read_text(encoding="utf-8")))
        diff = compare_reports(baseline, report)
    print(format_report_markdown(report, diff=diff))
    if args.fail_on_regression and diff is not None and diff.regressions:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
