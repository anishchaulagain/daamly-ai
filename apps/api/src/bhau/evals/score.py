"""Scoring: what counts as right, written down.

Every rule here is deterministic. A judgement a model makes about another
model's output is a second thing that can be wrong; the plan adds one only if
these rules stop catching regressions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from bhau.extract.query import CONFIRMATION_THRESHOLD, ProductQuery
from bhau.reason.stats import PriceTable
from bhau.reason.verdict import Verdict, row_id
from bhau.vision.client import ProductIdentity

from .cases import Expected

_NON_ALPHANUMERIC = re.compile(r"[^0-9a-z]")


def comparable(value: str | None) -> str:
    """Case, spacing and punctuation are not disagreements: "VOS-3520" and
    "vos 3520" are one model written two ways."""
    return _NON_ALPHANUMERIC.sub("", (value or "").casefold())


def _without_brand(model: str | None, brand: str | None) -> str | None:
    """A vision model often repeats the brand inside the model name ("Dell
    Vostro 15 3520"). The search strips it, so the score does too."""
    if not model or not brand:
        return model
    if model.casefold().startswith(brand.casefold() + " "):
        return model[len(brand) :].strip()
    return model


def field_matches(expected: str | None, actual: str | None) -> bool:
    """Equal once normalised. ``None`` expected means "should be empty"."""
    return comparable(expected) == comparable(actual)


@dataclass(frozen=True, slots=True)
class CaseScore:
    passed: bool
    checks: dict[str, bool] = field(default_factory=dict)
    """One entry per thing checked, so a run can report per-field accuracy."""

    got: dict[str, object] = field(default_factory=dict)
    """What the model actually said, for reading a failure without rerunning."""

    detail: list[str] = field(default_factory=list)
    """Why it failed, in words."""


def said_unsure(identity: ProductIdentity) -> bool:
    """Whether the identification asks for the user's confirmation.

    The same threshold the scan uses to pause before searching. A model that
    names nothing has also, in effect, said it does not know.
    """
    named_nothing = not identity.brand and not identity.model_guess
    return named_nothing or identity.confidence < CONFIRMATION_THRESHOLD


def score_identity(identity: ProductIdentity, expect: Expected, *, unsure: bool) -> CaseScore:
    """Brand and model, straight from the model's answer.

    An input labelled unsure passes only if the model hedged. A confident
    wrong answer is the failure that matters most -- it sends the search after
    a different product without asking -- so it is reported on its own.
    """
    hedged = said_unsure(identity)
    got: dict[str, object] = {
        "brand": identity.brand,
        "model": identity.model_guess,
        "confidence": identity.confidence,
    }

    if unsure:
        return CaseScore(
            passed=hedged,
            checks={"unsure": hedged},
            got=got,
            detail=[] if hedged else [f"answered with confidence {identity.confidence:.2f}"],
        )

    scored = expect.scored()
    checks: dict[str, bool] = {}
    detail: list[str] = []

    if "brand" in scored:
        checks["brand"] = field_matches(scored["brand"], identity.brand)
    if "model" in scored:
        checks["model"] = field_matches(
            scored["model"], _without_brand(identity.model_guess, identity.brand)
        )

    for name, ok in checks.items():
        if not ok:
            detail.append(f"{name}: expected {scored[name]!r}, got {got[name]!r}")

    wrong = not all(checks.values())
    checks["confident_wrong"] = not (wrong and not hedged)
    if wrong and not hedged:
        detail.append("wrong, and confident enough to search without asking")

    return CaseScore(passed=all(checks.values()), checks=checks, got=got, detail=detail)


def query_fields(query: ProductQuery) -> dict[str, str | None]:
    return {
        "brand": query.brand,
        "model": _without_brand(query.model, query.brand),
        "category": query.category,
        "storage": query.variant.storage,
        "ram": query.variant.ram,
        "cpu": query.variant.cpu,
        "color": query.variant.color,
    }


def score_query(query: ProductQuery, expect: Expected, *, unsure: bool) -> CaseScore:
    """The fused query, field by field, plus whether the scan would have
    paused for confirmation when it should have."""
    actual = query_fields(query)
    scored = expect.scored()

    checks = {name: field_matches(value, actual[name]) for name, value in scored.items()}
    detail = [
        f"{name}: expected {scored[name]!r}, got {actual[name]!r}"
        for name, ok in checks.items()
        if not ok
    ]

    if unsure:
        checks["asks_first"] = query.needs_confirmation
        if not query.needs_confirmation:
            detail.append("would have searched without asking")

    got: dict[str, object] = {**actual, "needs_confirmation": query.needs_confirmation}
    return CaseScore(passed=all(checks.values()), checks=checks, got=got, detail=detail)


# --- verdict ---------------------------------------------------------------

# "Rs 85,999", "Rs. 1,20,000", "NPR 85999", "रु 85,999". Indian digit
# grouping is common in Nepal, so commas are stripped rather than validated.
_RUPEES = re.compile(r"(?:\bRs\.?|\bNPR|रु\.?)\s*(\d[\d,]*)", re.IGNORECASE)

# Any grouped number big enough to be a price, even without a currency word:
# "the 85,999 listing" states a price as surely as "Rs 85,999" does.
_GROUPED = re.compile(r"\b\d{1,3}(?:,\d{2,3})+\b")

_SMALLEST_PRICE = 100

# snake_case words are field names from the data the model was given.
_FIELD_NAME = re.compile(r"\b[a-z]+(?:_[a-z]+)+\b")


def stated_prices(text: str) -> set[int]:
    """Every rupee amount the prose states."""
    found = {match.group(1) for match in _RUPEES.finditer(text)}
    found |= {match.group(0) for match in _GROUPED.finditer(text)}
    amounts = {int(value.replace(",", "")) for value in found if value.replace(",", "")}
    # "Rs 1.2 lakh" reads as Rs 1 here. Nothing compared on this site costs
    # under a hundred rupees, so amounts that small are a misread, not a claim.
    return {amount for amount in amounts if amount >= _SMALLEST_PRICE}


def known_prices(table: PriceTable) -> set[int]:
    """Every amount the model was given, and so may repeat."""
    known: set[int] = set()
    for row in table.rows + table.used_rows:
        known.add(row.landed_npr)
        known.add(row.delta_vs_best_npr)
        if row.listing.price_npr:
            known.add(row.listing.price_npr)
        if row.listing.shipping_npr:
            known.add(row.listing.shipping_npr)
    for summary in (table.summary, table.used_summary):
        known |= {
            value
            for value in (
                summary.low_npr,
                summary.median_npr,
                summary.high_npr,
                summary.spread_npr,
            )
            if value is not None
        }
    known.discard(0)
    return known


def score_verdict(verdict: Verdict, table: PriceTable) -> CaseScore:
    """The three rules from the plan.

    - every citation names a listing in the table;
    - every price the prose states is one the model was given;
    - the prose never shows a field name or a listing id.
    """
    prose = "\n".join(
        [verdict.recommendation, verdict.spread_explanation, *verdict.caveats]
    ).strip()

    invented = sorted(stated_prices(prose) - known_prices(table))
    ids = {row_id(row) for row in table.rows + table.used_rows}
    leaked = sorted(set(_FIELD_NAME.findall(prose)) | {i for i in ids if i in prose})

    checks = {
        "answered": bool(verdict.recommendation),
        "citations_exist": verdict.is_grounded,
        "prices_in_table": not invented,
        "no_field_names": not leaked,
    }

    detail: list[str] = []
    if not checks["answered"]:
        detail.append("no recommendation")
    if verdict.dropped_citations:
        detail.append(f"cited listings not in the table: {', '.join(verdict.dropped_citations)}")
    elif not verdict.cites:
        detail.append("cited no listing")
    if invented:
        detail.append("prices not in the table: " + ", ".join(f"Rs {p:,}" for p in invented))
    if leaked:
        detail.append("field names or ids in the prose: " + ", ".join(leaked))

    got: dict[str, object] = {
        "recommendation": verdict.recommendation,
        "spread_explanation": verdict.spread_explanation,
        "caveats": list(verdict.caveats),
        "cites": list(verdict.cites),
    }
    return CaseScore(passed=all(checks.values()), checks=checks, got=got, detail=detail)
