"""Run JAgent PES evaluation suites (offline scripted or online real LLM)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from jagent.pes.eval import (
    EvalReport,
    compare_reports,
    format_report_markdown,
    load_cases,
    run_suite,
)

from jagent.pes.model import from_env
from jagent.pes.ports import ModelPort
from jagent.pes.wiring import load_dotenv


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run JAgent PES benchmark evals.")
    parser.add_argument("--mode", choices=("offline", "online"), default="offline")
    parser.add_argument("--cases", type=Path, default=Path("evals/cases"))
    parser.add_argument("--category", action="append", default=[])
    parser.add_argument("--tag", action="append", default=[])
    parser.add_argument("--include-mcp", action="store_true")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--compare", type=Path, default=None)
    parser.add_argument("--fail-on-regression", action="store_true")
    return parser


def _resolve_online_model() -> tuple[ModelPort | None, str]:
    env_map = dict(load_dotenv())
    env_map.update({k: v for k, v in os.environ.items() if k not in env_map})
    model = from_env(env_map)
    model_name = env_map.get("LLM_MODEL_NAME") or env_map.get("JAGENT_LLM_MODEL") or "online"
    return model, model_name


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = _build_parser().parse_args(argv)
    cases = load_cases(
        args.cases,
        categories=tuple(args.category),
        tags=tuple(args.tag),
        include_mcp=bool(args.include_mcp),
    )
    if not cases:
        print("No matching eval cases found.", file=sys.stderr)
        return 2

    model: ModelPort | None = None
    model_name = "offline-scripted"
    if args.mode == "online":
        model, model_name = _resolve_online_model()
        if model is None:
            print("Online eval requires a configured LLM in .env or environment.", file=sys.stderr)
            return 2

    report = run_suite(
        cases,
        mode=args.mode,
        model=model,
        model_name=model_name,
        with_mcp=bool(args.include_mcp),
    )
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
