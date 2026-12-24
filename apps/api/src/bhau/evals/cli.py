"""``npm run eval``: run the suites, compare two runs, or export cases.

    npm run eval -- check                      # validate cases, estimate, spend nothing
    npm run eval -- run                        # every suite, after asking
    npm run eval -- run identify --limit 5
    npm run eval -- run verdict --yes          # no prompt (the manual CI job)
    npm run eval -- compare results/a.json results/b.json
    npm run eval -- export-verdicts --limit 15 # cases from completed scans
    npm run eval -- export-inputs --limit 30   # photos and quotations from kept uploads

A run costs money, so it prints an estimate and asks first. Without a
terminal to ask on, it refuses unless given ``--yes``.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.exc import OperationalError

from bhau.core.db import create_db_engine, create_session_factory
from bhau.core.scoping import unscoped_session
from bhau.core.settings import Settings
from bhau.core.storage import build_blob_store
from bhau.extract.reader import TextReader
from bhau.llm.factory import ModelSetup, build_model_setup
from bhau.llm.pricing import PriceBook
from bhau.observe.recorder import RecordingProvider
from bhau.observe.tracing import configure_tracing
from bhau.ocr.text import OcrEngine
from bhau.reason.verdict import VerdictClient
from bhau.vision.client import VisionClient

from .cases import (
    DEFAULT_DATA_DIR,
    IDENTIFY_DIR,
    RESULTS_DIR,
    CaseError,
    IdentifyCase,
    VerdictCase,
    load_identify_cases,
    load_verdict_cases,
    save_identify_cases,
    save_verdict_cases,
)
from .export import export_identify_cases, export_verdict_cases
from .meter import MeteredProvider
from .results import (
    RunSetup,
    build_result,
    compare,
    describe,
    load_result,
    result_name,
    save_result,
)
from .runner import (
    EXTRACT,
    IDENTIFY,
    SUITES,
    VERDICT,
    CaseOutcome,
    Estimate,
    PlannedCall,
    PreparationError,
    PreparedInput,
    PreparedTable,
    estimate,
    plan_inputs,
    plan_tables,
    prepare_inputs,
    prepare_tables,
    run_inputs,
    run_tables,
)

Print = Callable[[str], None]
Ask = Callable[[str], str]


@dataclass(frozen=True, slots=True)
class Environment:
    """What a command needs from the outside world, swappable in tests."""

    setup: ModelSetup
    prices: PriceBook
    provider_name: str
    out: Print = print
    ask: Ask | None = input
    """``None`` when there is no terminal to ask on."""

    ocr_engine: Callable[[], OcrEngine | None] = lambda: None


def _suite(value: str) -> str:
    if value not in (*SUITES, "all"):
        raise argparse.ArgumentTypeError(
            f"{value!r} is not a suite; choose from {', '.join(SUITES)} or all"
        )
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="npm run eval --", description=__doc__.split("\n")[0])
    parser.add_argument(
        "--data",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help="the evals directory (default: %(default)s)",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    for name, help_text in (
        ("run", "run suites against the configured models"),
        ("check", "validate the cases and estimate a run, without calling a model"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument(
            "suites",
            nargs="*",
            # Checked by type= rather than choices=: argparse validates a list
            # default against choices as a single value, and rejects it.
            type=_suite,
            default=["all"],
            metavar="SUITE",
            help=f"one or more of {', '.join(SUITES)}, or all (default)",
        )
        command.add_argument("--limit", type=int, help="run at most this many cases per suite")
        command.add_argument("--case", action="append", default=[], help="run only this case id")
        if name == "run":
            command.add_argument("--yes", action="store_true", help="run without asking")
            command.add_argument(
                "--no-ocr", action="store_true", help="skip OCR in the extract suite"
            )
            command.add_argument("--compare", type=Path, help="compare with an earlier result")

    compare_command = commands.add_parser("compare", help="compare two saved runs")
    compare_command.add_argument("before", type=Path)
    compare_command.add_argument("after", type=Path)

    export = commands.add_parser(
        "export-verdicts", help="add verdict cases from completed scans in the database"
    )
    export.add_argument("--limit", type=int, default=15)

    inputs = commands.add_parser(
        "export-inputs",
        help="add identify cases from kept uploads, with labels drafted from each scan",
    )
    inputs.add_argument("--limit", type=int, default=30)

    return parser


def _selected(names: Sequence[str]) -> list[str]:
    return list(SUITES) if "all" in names else [s for s in SUITES if s in names]


def _filter[T: (IdentifyCase, VerdictCase)](
    cases: list[T], ids: Sequence[str], limit: int | None
) -> list[T]:
    if ids:
        cases = [case for case in cases if case.id in ids]
    return cases[:limit] if limit is not None else cases


@dataclass(frozen=True, slots=True)
class _Plan:
    inputs: list[PreparedInput]
    tables: list[PreparedTable]
    estimate: Estimate


def _prepare(args: argparse.Namespace, env: Environment, suites: list[str]) -> _Plan | None:
    """Load, check and estimate. Everything that can fail before spending."""
    inputs: list[PreparedInput] = []
    tables: list[PreparedTable] = []

    if IDENTIFY in suites or EXTRACT in suites:
        cases = _filter(load_identify_cases(args.data), args.case, args.limit)
        if not cases:
            env.out(
                f"No identify cases yet. Add photos and quotations to "
                f"{args.data / 'identify'} -- see {args.data / 'README.md'}."
            )
        inputs = prepare_inputs(cases, args.data)

    if VERDICT in suites:
        cases_v = _filter(load_verdict_cases(args.data), args.case, args.limit)
        if not cases_v:
            env.out("No verdict cases yet. Run `npm run eval -- export-verdicts` to add some.")
        tables = prepare_tables(cases_v)

    if not inputs and not tables:
        return None

    planned: list[PlannedCall] = plan_inputs(
        inputs, env.setup.vision_model, env.setup.text_model
    ) + plan_tables(tables, env.setup.text_model)
    return _Plan(inputs, tables, estimate(planned, env.prices))


def _show_estimate(plan: _Plan, env: Environment) -> None:
    setup = env.setup
    models = (
        setup.vision_model
        if setup.vision_model == setup.text_model
        else f"{setup.vision_model} (photos), {setup.text_model} (text)"
    )
    env.out(
        f"{len(plan.inputs)} photo/quotation case(s), {len(plan.tables)} verdict case(s): "
        f"{plan.estimate.calls} model call(s) to {env.provider_name}, {models}."
    )
    env.out(
        f"Estimated cost: about ${plan.estimate.usd:.2f}. A rough figure: "
        "the run reports what it actually cost."
    )
    if plan.estimate.unpriced_models:
        env.out(
            "No price is known for "
            + ", ".join(plan.estimate.unpriced_models)
            + ", so its calls are not in the estimate. Set BHAU_MODEL_PRICES to include them."
        )


def _check(args: argparse.Namespace, env: Environment) -> int:
    plan = _prepare(args, env, _selected(args.suites))
    if plan is None:
        return 1
    env.out("Cases are valid.")
    if env.setup.available:
        _show_estimate(plan, env)
    else:
        env.out(f"Cannot estimate the cost: {env.setup.problem}")
    return 0


def _confirmed(args: argparse.Namespace, env: Environment) -> bool:
    if args.yes:
        return True
    if env.ask is None:
        env.out("Not running: there is no terminal to confirm on. Pass --yes to run anyway.")
        return False
    return env.ask("Run it? [y/N] ").strip().lower() in {"y", "yes"}


def _run(args: argparse.Namespace, env: Environment) -> int:
    suites = _selected(args.suites)
    setup = env.setup
    if setup.provider is None:
        env.out(f"Cannot run evals: {setup.problem}")
        return 2

    plan = _prepare(args, env, suites)
    if plan is None:
        return 1
    _show_estimate(plan, env)
    if not _confirmed(args, env):
        env.out("Nothing was run.")
        return 1

    # Traced and logged like any call; metered for the results file.
    meter = MeteredProvider(RecordingProvider(setup.provider, None, env.prices), env.prices)
    started = datetime.now(UTC)
    outcomes: list[CaseOutcome] = []
    use_ocr = EXTRACT in suites and not args.no_ocr

    if plan.inputs:
        outcomes += run_inputs(
            plan.inputs,
            suites=[s for s in suites if s in (IDENTIFY, EXTRACT)],
            vision=VisionClient(meter, setup.vision_model),
            reader=TextReader(meter, setup.text_model),
            meter=meter,
            ocr_engine=env.ocr_engine() if use_ocr else None,
            progress=env.out,
        )
    if plan.tables:
        outcomes += run_tables(
            plan.tables,
            verdict=VerdictClient(meter, setup.text_model),
            meter=meter,
            progress=env.out,
        )

    run_setup = RunSetup(
        provider=env.provider_name,
        vision_model=setup.vision_model,
        text_model=setup.text_model,
        suites=sorted({outcome.suite for outcome in outcomes}, key=SUITES.index),
        ocr=use_ocr,
    )
    result = build_result(run_setup, outcomes, started_at=started, finished_at=datetime.now(UTC))
    path = save_result(result, args.data / RESULTS_DIR, result_name(run_setup, started))

    env.out("")
    for line in describe(result):
        env.out(line)
    env.out(f"Saved to {path}")

    if args.compare:
        env.out("")
        for line in compare(load_result(args.compare), result):
            env.out(line)

    return 0


def _compare(args: argparse.Namespace, env: Environment) -> int:
    for line in compare(load_result(args.before), load_result(args.after)):
        env.out(line)
    return 0


def _export(args: argparse.Namespace, env: Environment, settings: Settings) -> int:
    existing = load_verdict_cases(args.data)
    engine = create_db_engine(settings.database_url)
    try:
        with unscoped_session(create_session_factory(engine)) as session:
            added = export_verdict_cases(session, limit=args.limit, existing=existing)
    except OperationalError:
        # The URL is not printed: it carries the database password.
        env.out(
            "Cannot reach the database in BHAU_DATABASE_URL. "
            "Start it with `npm run infra:up` and try again."
        )
        return 2
    finally:
        engine.dispose()

    if not added:
        env.out("No new completed scans with priced listings to export.")
        return 0

    path = save_verdict_cases(existing + added, args.data)
    env.out(f"Added {len(added)} verdict case(s) to {path}:")
    for case in added:
        env.out(f"  {case.id}: {case.product} ({len(case.listings)} listings)")
    env.out("Check them before committing: listings carry store names and URLs, nothing personal.")
    return 0


def _export_inputs(args: argparse.Namespace, env: Environment, settings: Settings) -> int:
    store = build_blob_store(settings)
    if store is None:
        env.out(
            "Uploads are not kept (BHAU_STORAGE_BACKEND is empty), so there is nothing to export."
        )
        return 2

    existing = load_identify_cases(args.data)
    engine = create_db_engine(settings.database_url)
    try:
        with unscoped_session(create_session_factory(engine)) as session:
            added = export_identify_cases(
                session,
                store,
                limit=args.limit,
                existing=existing,
                files_dir=args.data / IDENTIFY_DIR / "files",
            )
    except OperationalError:
        env.out(
            "Cannot reach the database in BHAU_DATABASE_URL. "
            "Start it with `npm run infra:up` and try again."
        )
        return 2
    finally:
        engine.dispose()

    if not added:
        env.out("No new scans with a kept original to export.")
        return 0

    path = save_identify_cases(existing + added, args.data)
    env.out(f"Added {len(added)} identify case(s) to {path}:")
    for case in added:
        labels = ", ".join(f"{k}={v}" for k, v in case.expect.scored().items()) or "no labels"
        env.out(f"  {case.id}: {case.file} ({labels})")
    env.out(
        "The labels are the scan's own answers. Correct them, mark unclear photos "
        '"unsure": true, and cover phone and PAN numbers before committing.'
    )
    return 0


def _default_ocr() -> OcrEngine | None:
    # Imported late: loading PaddleOCR is slow and only the extract suite
    # needs it.
    from bhau.ocr.engine import PaddleEngine

    return PaddleEngine()


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Environment | None = None,
    settings: Settings | None = None,
) -> int:
    args = _parser().parse_args(argv)
    settings = settings or Settings()

    if env is None:
        configure_tracing()
        env = Environment(
            setup=build_model_setup(settings),
            prices=PriceBook(settings.model_prices),
            provider_name=settings.llm_provider or "none",
            ask=input if sys.stdin.isatty() else None,
            ocr_engine=_default_ocr,
        )

    try:
        if args.command == "run":
            return _run(args, env)
        if args.command == "check":
            return _check(args, env)
        if args.command == "compare":
            return _compare(args, env)
        if args.command == "export-inputs":
            return _export_inputs(args, env, settings)
        return _export(args, env, settings)
    except (CaseError, PreparationError) as exc:
        env.out(f"Cannot run: {exc}")
        return 2
