"""Running the suites end to end, against a scripted provider.

Nothing here calls a real model. What is under test is that a run spends
nothing until it is confirmed, goes through the scan's own stages, and leaves
a result that can be compared with the next one.
"""

from __future__ import annotations

import io
import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from bhau.core.models import Scan, ScanStatus, Stage, StageResult, StageStatus, Upload
from bhau.core.scoping import owned_session, unscoped_session
from bhau.core.storage import LocalBlobStore, upload_key
from bhau.evals.cases import (
    VerdictCase,
    load_identify_cases,
    load_verdict_cases,
    save_identify_cases,
)
from bhau.evals.cli import Environment, main
from bhau.evals.export import DRAFTED_NOTE, export_identify_cases, export_verdict_cases
from bhau.evals.results import compare, load_result
from bhau.extract.query import ProductQuery, Variant
from bhau.llm import LLMUnavailableError
from bhau.llm.factory import ModelSetup
from bhau.llm.pricing import PriceBook
from bhau.scan import serde
from bhau.search.listing import Listing
from PIL import Image
from sqlalchemy.orm import Session, sessionmaker

from ..fakes import Answer, FakeProvider

MODEL = "claude-opus-5-5"

DELL: dict[str, Any] = {
    "brand": "Dell",
    "product_type": "laptop",
    "model_guess": "Vostro 15 3520",
    "color": None,
    "visible_logos": [],
    "condition": "new",
    "distinguishing_features": [],
    "confidence": 0.9,
}


def photo() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (320, 240), (200, 200, 200)).save(buffer, format="JPEG")
    return buffer.getvalue()


def quotation() -> bytes:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((60, 130), "Item: Dell Vostro 15 3520 Laptop", fontsize=11)
    page.insert_text((60, 150), "Memory: 16GB DDR4   Storage: 512GB SSD", fontsize=10)
    page.insert_text((60, 180), "Total: Rs 1,31,500", fontsize=11)
    return bytes(doc.tobytes())


def listings() -> list[Listing]:
    return [
        Listing(
            url=f"https://{store}/p/{price}",
            title="Dell Vostro 15 3520 Laptop",
            store=store,
            price_npr=price,
        )
        for store, price in (
            ("smartdoko.com", 118_000),
            ("neostore.com.np", 126_919),
            ("itti.com.np", 124_500),
        )
    ]


def verdict_case(case_id: str = "scan-1") -> dict[str, Any]:
    query = ProductQuery(brand="Dell", model="Vostro 15 3520", category="laptop")
    return {
        "id": case_id,
        "product": "Dell Vostro 15 3520",
        "query": serde.query_to_payload(query),
        "listings": serde.listings_to_payload(listings())["listings"],
    }


@pytest.fixture
def data(tmp_path: Path) -> Path:
    files = tmp_path / "identify" / "files"
    files.mkdir(parents=True)
    (files / "photo.jpg").write_bytes(photo())
    (files / "quote.pdf").write_bytes(quotation())
    (tmp_path / "identify" / "cases.json").write_text(
        json.dumps(
            [
                {
                    "id": "photo",
                    "file": "files/photo.jpg",
                    "expect": {"brand": "Dell", "model": "Vostro 15 3520"},
                },
                {
                    "id": "quote",
                    "file": "files/quote.pdf",
                    "expect": {"brand": "Dell", "storage": "512GB", "ram": "16GB"},
                },
            ]
        )
    )
    (tmp_path / "verdict").mkdir()
    (tmp_path / "verdict" / "cases.json").write_text(json.dumps([verdict_case()]))
    return tmp_path


def grounded(answer_for: str = "smartdoko") -> Answer:
    """A verdict citing the cheapest listing, whose id is computed the way
    the client computes it."""
    from bhau.evals.runner import build_table
    from bhau.reason.verdict import row_id

    table = build_table(VerdictCase.model_validate(verdict_case()))
    cheapest = next(r for r in table.rows if r.listing.store.startswith(answer_for))
    return {
        "recommendation": "Buy the Smartdoko listing at Rs 1,18,000.",
        "cites": [row_id(cheapest)],
        "spread_explanation": "Prices differ by warranty.",
        "caveats": [],
    }


class Run:
    def __init__(self, data: Path, *answers: Answer, reply: str | None = "y") -> None:
        self.provider = FakeProvider(*answers, model=MODEL)
        self.lines: list[str] = []
        self.asked: list[str] = []

        def ask(question: str) -> str:
            self.asked.append(question)
            return reply or ""

        self.env = Environment(
            setup=ModelSetup(provider=self.provider, vision_model=MODEL, text_model=MODEL),
            prices=PriceBook(),
            provider_name="anthropic",
            out=self.lines.append,
            ask=ask if reply is not None else None,
        )
        self.data = data

    def __call__(self, *argv: str) -> int:
        return main(["--data", str(self.data), *argv], env=self.env, settings=_settings())

    @property
    def output(self) -> str:
        return "\n".join(self.lines)

    def result(self) -> dict[str, Any]:
        saved = sorted((self.data / "results").glob("*.json"))
        assert len(saved) == 1
        return load_result(saved[0])


def _settings() -> Any:
    from bhau.core.settings import Settings

    return Settings(database_url="sqlite://", _env_file=None)  # type: ignore[call-arg]


class TestSpending:
    def test_nothing_is_called_until_the_run_is_confirmed(self, data: Path) -> None:
        run = Run(data, reply="n")
        assert run("run") == 1
        assert run.provider.requests == []
        assert "Estimated cost: about $" in run.output
        assert "Nothing was run." in run.output

    def test_without_a_terminal_it_refuses_unless_told_to_proceed(self, data: Path) -> None:
        run = Run(data, reply=None)
        assert run("run") == 1
        assert run.provider.requests == []
        assert "--yes" in run.output

    def test_yes_runs_without_asking(self, data: Path) -> None:
        run = Run(data, DELL, DELL, grounded())
        assert run("run", "--yes") == 0
        assert run.asked == []

    def test_check_estimates_without_calling_a_model(self, data: Path) -> None:
        run = Run(data)
        assert run("check") == 0
        assert run.provider.requests == []
        assert "3 model call(s)" in run.output

    def test_an_unknown_model_is_named_rather_than_priced_at_zero(self, data: Path) -> None:
        run = Run(data)
        run.env = Environment(
            setup=ModelSetup(provider=run.provider, vision_model="mystery", text_model="mystery"),
            prices=PriceBook(),
            provider_name="gateway",
            out=run.lines.append,
        )
        run("check")
        assert "No price is known for mystery" in run.output

    def test_a_missing_input_file_stops_the_run_before_it_starts(self, data: Path) -> None:
        (data / "identify" / "files" / "photo.jpg").unlink()
        run = Run(data)
        assert run("run", "--yes") == 2
        assert run.provider.requests == []
        assert "photo.jpg" in run.output

    def test_no_provider_says_what_to_set(self, data: Path) -> None:
        run = Run(data)
        run.env = Environment(
            setup=ModelSetup(provider=None, problem="Set BHAU_LLM_PROVIDER."),
            prices=PriceBook(),
            provider_name="none",
            out=run.lines.append,
        )
        assert run("run", "--yes") == 2
        assert "Set BHAU_LLM_PROVIDER." in run.output


class TestRunning:
    def test_a_full_run_scores_every_suite_and_saves_the_result(self, data: Path) -> None:
        run = Run(data, DELL, DELL, grounded())
        assert run("run", "--yes") == 0

        result = run.result()
        assert set(result["suites"]) == {"identify", "extract", "verdict"}
        assert result["suites"]["verdict"]["score"] == 1.0
        assert result["suites"]["extract"]["checks"]["storage"] == 1.0
        assert result["usage"]["calls"] == 3
        assert result["usage"]["cost_usd"] > 0
        assert result["run"]["vision_model"] == MODEL

    def test_photos_go_to_the_vision_model_and_quotations_to_the_reader(self, data: Path) -> None:
        run = Run(data, DELL, DELL)
        run("run", "identify", "--yes")
        assert [request.purpose for request in run.provider.requests] == ["vision", "reader"]

    def test_identify_and_extract_share_one_call_per_input(self, data: Path) -> None:
        run = Run(data, DELL, DELL)
        run("run", "identify", "extract", "--yes")
        assert len(run.provider.requests) == 2
        assert run.result()["usage"]["calls"] == 2

    def test_a_failed_call_is_recorded_and_the_run_goes_on(self, data: Path) -> None:
        run = Run(data, LLMUnavailableError("rate limited"), DELL)
        assert run("run", "identify", "--yes") == 0

        result = run.result()
        assert result["suites"]["identify"] == {
            "cases": 2,
            "passed": 1,
            "errors": 1,
            "score": 0.5,
            "checks": {"brand": 1.0, "confident_wrong": 1.0},
        }
        assert result["usage"]["failed_calls"] == 1
        assert "rate limited" in run.output

    def test_case_and_limit_narrow_the_run(self, data: Path) -> None:
        run = Run(data, DELL)
        run("run", "identify", "--case", "quote", "--yes")
        assert [request.purpose for request in run.provider.requests] == ["reader"]


class TestComparing:
    def test_compare_shows_score_changes_and_the_cases_that_broke(self, data: Path) -> None:
        first = Run(data, DELL, DELL)
        first("run", "identify", "--yes")
        before = first.result()

        wrong = {**DELL, "model_guess": "Inspiron 15 3520"}
        (data / "results").rename(data / "earlier")
        second = Run(data, wrong, DELL)
        second("run", "identify", "--yes")
        after = second.result()

        lines = "\n".join(compare(before, after))
        assert "-0.500" in lines
        assert "broke: identify/photo" in lines

    def test_compare_flag_prints_the_comparison_after_the_run(self, data: Path) -> None:
        first = Run(data, DELL, DELL)
        first("run", "identify", "--yes")
        earlier = next((data / "results").glob("*.json"))
        moved = data / "earlier.json"
        earlier.rename(moved)

        second = Run(data, DELL, DELL)
        second("run", "identify", "--yes", "--compare", str(moved))
        assert "before: anthropic claude-opus-5-5" in second.output


class TestExport:
    def _scan(
        self,
        factory: sessionmaker[Session],
        owner: uuid.UUID,
        *,
        status: ScanStatus = ScanStatus.COMPLETE,
        with_listings: bool = True,
    ) -> uuid.UUID:
        with owned_session(factory, owner) as session:
            upload = Upload(sha256="a" * 64, mime_type="image/jpeg", byte_size=1, storage_key="k")
            session.add(upload)
            session.flush()
            scan = Scan(upload_id=upload.id, status=status)
            session.add(scan)
            session.flush()
            query = ProductQuery(brand="Dell", model="Vostro 15 3520", category="laptop")
            session.add(
                StageResult(
                    scan_id=scan.id,
                    stage=Stage.EXTRACT,
                    status=StageStatus.SUCCEEDED,
                    payload=serde.query_to_payload(query),
                )
            )
            session.add(
                StageResult(
                    scan_id=scan.id,
                    stage=Stage.SEARCH,
                    status=StageStatus.SUCCEEDED,
                    payload=serde.listings_to_payload(listings() if with_listings else []),
                )
            )
            return scan.id

    def test_completed_scans_with_prices_become_cases(
        self, factory: sessionmaker[Session], alice: uuid.UUID
    ) -> None:
        scan_id = self._scan(factory, alice)
        self._scan(factory, alice, status=ScanStatus.FAILED)
        self._scan(factory, alice, with_listings=False)

        with unscoped_session(factory) as session:
            cases = export_verdict_cases(session, limit=15, existing=[])

        assert [case.id for case in cases] == [f"scan-{str(scan_id)[:8]}"]
        assert cases[0].product == "Dell Vostro 15 3520"
        assert len(cases[0].listings) == 3

    def test_scans_already_exported_are_skipped(
        self, factory: sessionmaker[Session], alice: uuid.UUID, tmp_path: Path
    ) -> None:
        scan_id = self._scan(factory, alice)
        existing = [VerdictCase.model_validate(verdict_case(f"scan-{str(scan_id)[:8]}"))]

        with unscoped_session(factory) as session:
            assert export_verdict_cases(session, limit=15, existing=existing) == []

    def test_cases_round_trip_through_the_file(self, data: Path) -> None:
        cases = load_verdict_cases(data)
        assert cases[0].product == "Dell Vostro 15 3520"


class TestExportInputs:
    def _kept_scan(
        self,
        factory: sessionmaker[Session],
        owner: uuid.UUID,
        store: LocalBlobStore,
        *,
        kept: bool = True,
    ) -> uuid.UUID:
        key = upload_key(owner, uuid.uuid4().hex)
        if kept:
            store.put(key, quotation(), "application/pdf")
        with owned_session(factory, owner) as session:
            upload = Upload(
                sha256="b" * 64, mime_type="application/pdf", byte_size=1, storage_key=key
            )
            session.add(upload)
            session.flush()
            scan = Scan(upload_id=upload.id, status=ScanStatus.COMPLETE)
            session.add(scan)
            session.flush()
            query = ProductQuery(
                brand="Dell",
                model="Dell Vostro 15 3520",
                category="laptop",
                variant=Variant(storage="512GB", ram="16GB"),
            )
            session.add(
                StageResult(
                    scan_id=scan.id,
                    stage=Stage.EXTRACT,
                    status=StageStatus.SUCCEEDED,
                    payload=serde.query_to_payload(query),
                )
            )
            return scan.id

    def test_kept_uploads_become_cases_with_drafted_labels(
        self, factory: sessionmaker[Session], alice: uuid.UUID, tmp_path: Path
    ) -> None:
        store = LocalBlobStore(tmp_path / "store")
        scan_id = self._kept_scan(factory, alice, store)
        self._kept_scan(factory, alice, store, kept=False)
        files = tmp_path / "evals" / "identify" / "files"

        with unscoped_session(factory) as session:
            cases = export_identify_cases(session, store, limit=30, existing=[], files_dir=files)

        assert [case.id for case in cases] == [f"scan-{str(scan_id)[:8]}"]
        case = cases[0]
        assert case.file == f"files/scan-{str(scan_id)[:8]}.pdf"
        assert (files / f"scan-{str(scan_id)[:8]}.pdf").read_bytes().startswith(b"%PDF")
        assert case.expect.scored() == {
            "brand": "Dell",
            "category": "laptop",
            "model": "Vostro 15 3520",
            "ram": "16GB",
            "storage": "512GB",
        }
        assert case.notes == DRAFTED_NOTE

    def test_saved_cases_load_back_with_only_the_drafted_fields(
        self, factory: sessionmaker[Session], alice: uuid.UUID, tmp_path: Path
    ) -> None:
        store = LocalBlobStore(tmp_path / "store")
        self._kept_scan(factory, alice, store)
        data = tmp_path / "evals"

        with unscoped_session(factory) as session:
            cases = export_identify_cases(
                session, store, limit=30, existing=[], files_dir=data / "identify" / "files"
            )
        save_identify_cases(cases, data)

        loaded = load_identify_cases(data)
        assert loaded[0].expect.scored() == cases[0].expect.scored()
        assert "cpu" not in loaded[0].expect.scored()
