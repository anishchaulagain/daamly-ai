"""What a run found, saved so the next run has something to be compared to.

A score on its own says little: 0.8 is good or bad depending on what the last
model scored. So every run is written to ``evals/results/`` with the setup
that produced it, and ``compare`` lines two of them up.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bhau.observe.usage import percentile

from .runner import SUITES, CaseOutcome

_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True, slots=True)
class RunSetup:
    provider: str
    vision_model: str
    text_model: str
    suites: Sequence[str]
    ocr: bool


def _rates(outcomes: Sequence[CaseOutcome]) -> dict[str, float]:
    """Per check, the share of cases that passed it."""
    totals: dict[str, list[bool]] = {}
    for outcome in outcomes:
        if outcome.score is None:
            continue
        for name, ok in outcome.score.checks.items():
            totals.setdefault(name, []).append(ok)
    return {name: round(sum(oks) / len(oks), 3) for name, oks in sorted(totals.items())}


def _suite_summary(outcomes: Sequence[CaseOutcome]) -> dict[str, Any]:
    passed = sum(outcome.passed for outcome in outcomes)
    return {
        "cases": len(outcomes),
        "passed": passed,
        "errors": sum(outcome.error is not None for outcome in outcomes),
        "score": round(passed / len(outcomes), 3) if outcomes else 0.0,
        "checks": _rates(outcomes),
    }


def build_result(
    setup: RunSetup,
    outcomes: Sequence[CaseOutcome],
    *,
    started_at: datetime,
    finished_at: datetime,
) -> dict[str, Any]:
    calls = [call for outcome in outcomes for call in outcome.calls]
    priced = [call.cost_usd for call in calls if call.cost_usd is not None]
    latencies = [call.latency_ms for call in calls if call.outcome == "ok"]

    return {
        "run": {
            "provider": setup.provider,
            "vision_model": setup.vision_model,
            "text_model": setup.text_model,
            "suites": list(setup.suites),
            "ocr": setup.ocr,
            "started_at": started_at.isoformat(),
            "finished_at": finished_at.isoformat(),
        },
        "suites": {
            suite: _suite_summary([o for o in outcomes if o.suite == suite])
            for suite in SUITES
            if suite in setup.suites
        },
        "usage": {
            "calls": len(calls),
            "failed_calls": sum(call.outcome != "ok" for call in calls),
            "input_tokens": sum(call.input_tokens for call in calls),
            "output_tokens": sum(call.output_tokens for call in calls),
            "cost_usd": round(sum(priced), 6),
            "unpriced_calls": len(calls) - len(priced),
            "latency_p50_ms": percentile(latencies, 0.5),
            "latency_p95_ms": percentile(latencies, 0.95),
        },
        "cases": [
            {
                "suite": outcome.suite,
                "id": outcome.case_id,
                "passed": outcome.passed,
                "error": outcome.error,
                "checks": outcome.score.checks if outcome.score else {},
                "detail": outcome.score.detail if outcome.score else [],
                "got": outcome.score.got if outcome.score else {},
            }
            for outcome in outcomes
        ],
    }


def result_name(setup: RunSetup, when: datetime) -> str:
    """``<provider>-<model>-<date>.json``, as the plan names them.

    Both models appear when the two roles use different ones. The time is
    included so two runs on one day do not overwrite each other.
    """
    models = (
        setup.vision_model
        if setup.vision_model == setup.text_model
        else f"{setup.vision_model}+{setup.text_model}"
    )
    stamp = when.astimezone(UTC).strftime("%Y-%m-%d-%H%M%S")
    return _UNSAFE.sub("_", f"{setup.provider}-{models}-{stamp}") + ".json"


def save_result(result: dict[str, Any], directory: Path, name: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def load_result(path: Path) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return loaded


def _label(result: dict[str, Any]) -> str:
    run = result["run"]
    models = (
        run["vision_model"]
        if run["vision_model"] == run["text_model"]
        else f"{run['vision_model']} + {run['text_model']}"
    )
    return f"{run['provider']} {models} ({run['started_at'][:16]})"


def _delta(before: float, after: float) -> str:
    change = after - before
    return "" if abs(change) < 1e-9 else f"{change:+.3f}"


def describe(result: dict[str, Any]) -> list[str]:
    """A run in a few lines, for the end of a run."""
    lines = [_label(result)]
    for suite, summary in result["suites"].items():
        lines.append(
            f"  {suite:<9} {summary['passed']}/{summary['cases']} passed "
            f"(score {summary['score']:.3f})"
            + (f", {summary['errors']} errored" if summary["errors"] else "")
        )
        for name, rate in summary["checks"].items():
            lines.append(f"    {name:<18} {rate:.3f}")
    usage = result["usage"]
    lines.append(
        f"  cost ${usage['cost_usd']:.4f} for {usage['calls']} calls"
        + (f" ({usage['unpriced_calls']} unpriced)" if usage["unpriced_calls"] else "")
        + f", latency p50 {usage['latency_p50_ms']} ms, p95 {usage['latency_p95_ms']} ms"
    )
    for case in result["cases"]:
        if not case["passed"]:
            why = case["error"] or "; ".join(case["detail"]) or "failed"
            lines.append(f"  FAIL {case['suite']}/{case['id']}: {why}")
    return lines


def compare(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """Two runs side by side: scores, per-check rates, cost, latency, and the
    cases that changed."""
    lines = [f"before: {_label(before)}", f"after:  {_label(after)}", ""]

    for suite in SUITES:
        a, b = before["suites"].get(suite), after["suites"].get(suite)
        if a is None or b is None:
            continue
        lines.append(
            f"{suite:<20} {a['score']:>7.3f} {b['score']:>7.3f} {_delta(a['score'], b['score']):>7}"
        )
        for name in sorted(set(a["checks"]) | set(b["checks"])):
            ra, rb = a["checks"].get(name, 0.0), b["checks"].get(name, 0.0)
            lines.append(f"  {name:<18} {ra:>7.3f} {rb:>7.3f} {_delta(ra, rb):>7}")

    ua, ub = before["usage"], after["usage"]
    lines += [
        "",
        f"{'cost (USD)':<20} {ua['cost_usd']:>7.4f} {ub['cost_usd']:>7.4f}",
        f"{'latency p50 (ms)':<20} {ua['latency_p50_ms']:>7} {ub['latency_p50_ms']:>7}",
        f"{'latency p95 (ms)':<20} {ua['latency_p95_ms']:>7} {ub['latency_p95_ms']:>7}",
    ]

    was = {(c["suite"], c["id"]): c["passed"] for c in before["cases"]}
    changed = [
        f"  {'fixed' if case['passed'] else 'broke'}: {case['suite']}/{case['id']}"
        for case in after["cases"]
        if (case["suite"], case["id"]) in was and was[(case["suite"], case["id"])] != case["passed"]
    ]
    if changed:
        lines += ["", "changed cases:", *changed]

    return lines
