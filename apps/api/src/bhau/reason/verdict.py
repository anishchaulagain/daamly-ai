"""The one place in Stage 6 a model is allowed to speak.

What it is given is a finished table: prices already computed, rows already
ranked, drivers already read off the listings. What it is asked for is the
part arithmetic cannot supply -- which of several defensible options a
particular buyer should take, and why the spread looks the way it does.

Three constraints make that safe enough to show someone:

**It never sees raw HTML.** Only the structured table. A model given page text
will read a crossed-out "was Rs 210,000" or a bundled-accessory price and
repeat it as fact.

**It cites rows by id, and citations are checked.** A recommendation naming a
listing that is not in the table is dropped rather than shown. This is the
difference between a verdict grounded in the comparison and one that sounds
like it is.

**A failure is silence, not a guess.** Every model may be rate-limited, out of
credit or withdrawn on any given day, and the table is useful on its own. The
scan degrades to the numbers rather than failing, and says the explanation is
missing rather than inventing one.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

import httpx
from pydantic import BaseModel, Field, ValidationError

from .stats import PricedRow, PriceTable

logger = logging.getLogger(__name__)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

# Same failover set as the vision stage: none of these say anything about the
# question asked, so another model may well answer it.
_FAILOVER_STATUSES = frozenset({402, 404, 408, 429, 500, 502, 503, 504})

_JSON_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)

_SYSTEM = """\
You advise Nepali shoppers on which listing to buy. You are given a price \
comparison that has already been computed and verified. Your job is to \
explain it, not to recompute it.

Rules:
- Never state a price, total or difference that is not in the data given.
- Write for a shopper. Never mention a field name from the data -- say \
"Rs 85,999" and "the NeoStore listing", not "total_npr 85999".
- Name listings by their store in the prose, and put their ids in the \
"cites" array.
- The prices are in Nepali rupees and already include shipping where it was \
stated.
- Say plainly when the cheapest option is cheaper for a reason the buyer may \
not want, such as no warranty, no bill, or used stock.
- If the data does not support a recommendation, say so. An honest "not \
enough information" is more useful than a confident guess.
"""

_PROMPT = """\
Product: {product}

Listings:
{rows}

{statistics}

Respond with ONLY a JSON object, no prose and no code fences:

{{
  "recommendation": string,     // which listing to buy and why, 1-2 sentences
  "cites": array of listing ids mentioned in the recommendation,
  "spread_explanation": string, // why the prices differ, 1-3 sentences
  "caveats": array of strings   // what the buyer should check before paying
}}
"""


class ModelResolver(Protocol):
    """Anything that can name the models worth trying, best first."""

    def models(self, *, force_refresh: bool = False) -> list[str]: ...


class VerdictError(Exception):
    """Base class for verdict stage failures."""


class NoVerdictModelAvailableError(VerdictError):
    """Every candidate model refused or failed.

    Deliberately not fatal to a scan: the caller is expected to show the table
    without an explanation rather than show nothing.
    """


class VerdictAuthError(VerdictError):
    """The API key was rejected.

    Raised immediately rather than failing over -- every model shares the one
    credential, so trying them all reports 'everything failed' when the fault
    is a single environment variable.
    """


class _ModelRefusedError(Exception):
    """Internal: this model did not answer, try the next one."""


class _RawVerdict(BaseModel):
    recommendation: str = ""
    cites: list[str] = Field(default_factory=list)
    spread_explanation: str = ""
    caveats: list[str] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Verdict:
    """What the model said, after its citations were checked."""

    recommendation: str = ""
    spread_explanation: str = ""
    caveats: list[str] = field(default_factory=list)
    cites: list[str] = field(default_factory=list)
    """Listing ids, every one of which exists in the table it was given."""

    model_used: str | None = None
    """Traceable back to the model that said it."""

    dropped_citations: list[str] = field(default_factory=list)
    """Ids the model named that were not in the table.

    Recorded rather than discarded quietly. A model inventing listings is a
    signal about that model, and the admin view needs to see it.
    """

    @property
    def is_grounded(self) -> bool:
        """Whether this is safe to show as advice.

        A recommendation that cites nothing is a recommendation about no
        particular listing, which is indistinguishable from a model talking
        around the question.
        """
        return bool(self.recommendation and self.cites and not self.dropped_citations)


def row_id(row: PricedRow) -> str:
    """A short, stable handle for one row.

    The model is given these rather than URLs: a URL invites it to reason
    about the domain in one, and the point is that it reasons only about what
    the table says.

    Readable, because the model quotes these back in its recommendation and a
    user reads the result. An earlier version used the URL's last path
    segment, which for a search-redirect URL is forty characters of base64 --
    and produced advice reading "buy listing AcVVfwUdHqX5ax7xhAHzZViX".
    Store name plus a short digest of the URL keeps it both legible and
    unique.
    """
    host = row.listing.store.split(".")[0] or "listing"
    digest = hashlib.sha256(row.listing.url.encode()).hexdigest()[:4]
    return f"{host}-{digest}"


def _describe(row: PricedRow) -> dict[str, object]:
    """One row, reduced to what may be reasoned about."""
    described: dict[str, object] = {
        "id": row_id(row),
        "store": row.listing.store,
        "title": row.listing.title,
        "total_npr": row.landed_npr,
        "condition": row.listing.condition.value,
        "drivers": [found.driver.label for found in row.drivers],
    }

    if row.delta_vs_best_npr:
        described["more_than_cheapest_npr"] = row.delta_vs_best_npr
    if not row.shipping_known:
        described["shipping"] = "not stated, so this total may be low"
    if row.is_outlier:
        described["warning"] = "price looks wrong; excluded from the statistics"

    return described


def _statistics(table: PriceTable) -> str:
    """The caveats the table knows about itself.

    Each is stated on its own terms. An earlier version gated the used-stock
    warning behind having enough *new* listings for a median, which got it
    exactly backwards: the fewer new prices there are, the likelier a model is
    to reach for a used one and call it the market rate.
    """
    summary = table.summary
    lines: list[str] = []

    if summary.is_meaningful:
        lines.append(
            f"Across {summary.count} new listings: "
            f"cheapest Rs {summary.low_npr:,}, "
            f"median Rs {summary.median_npr:,}, "
            f"dearest Rs {summary.high_npr:,} "
            f"(a spread of {summary.spread_pct}%)."
        )
    elif summary.count:
        lines.append(
            "Too few listings for a meaningful median. Do not describe any of "
            "these as a typical or average market price."
        )

    if table.has_used_stock:
        lines.append(
            f"Separately, {table.used_summary.count} used or refurbished "
            f"listings from Rs {table.used_summary.low_npr:,}. These are not "
            f"comparable to the new prices above and must not be recommended "
            f"as a cheaper way to buy a new unit."
        )

    if table.shipping_incomplete:
        lines.append("At least one listing did not state delivery cost, so its total may be low.")

    return "\n".join(lines)


def build_prompt(product: str, table: PriceTable) -> str:
    """The exact text the model is given.

    Exposed so a test can assert what does *not* reach it. The guarantee that
    no raw HTML is sent is only worth something if it is checkable.
    """
    rows = [_describe(row) for row in table.rows] + [_describe(row) for row in table.used_rows]

    return _PROMPT.format(
        product=product or "unidentified",
        rows=json.dumps(rows, indent=2, ensure_ascii=False),
        statistics=_statistics(table),
    )


def _extract_json(content: str) -> dict[str, object]:
    """Pull a JSON object out of a model's reply.

    Models wrap JSON in markdown fences whatever the prompt asks, and
    stripping them is cheaper than spending another request from the daily
    allowance on a second model.
    """
    fenced = _JSON_FENCE.search(content)
    if fenced:
        content = fenced.group(1)

    parsed = json.loads(content)
    if not isinstance(parsed, dict):
        raise ValueError(f"expected a JSON object, got {type(parsed).__name__}")
    return parsed


class VerdictClient:
    """Explains a computed price table, in preference order across models."""

    def __init__(
        self,
        api_key: str,
        models: Sequence[str] = (),
        http: httpx.Client | None = None,
        *,
        registry: ModelResolver | None = None,
        timeout: float = 60.0,
    ) -> None:
        """
        ``registry`` resolves the model list at call time instead of freezing
        it here. Free model IDs churn -- one of the two this previously
        hardcoded stopped existing and every request to it returned 400 -- so
        a list fixed at construction goes stale inside a running process.
        """
        self._api_key = api_key
        self._models = list(models)
        self._registry = registry
        self._http = http or httpx.Client(base_url=OPENROUTER_BASE_URL, timeout=timeout)

    def explain(self, product: str, table: PriceTable) -> Verdict:
        """Recommend one of the priced listings and explain the spread.

        Raises:
            NoVerdictModelAvailableError: no model produced a usable answer.
                The caller should show the table without an explanation.
        """
        if not table.has_prices:
            # Nothing to recommend between. Asking anyway spends a request
            # from a 50-a-day allowance to be told there is no best price.
            logger.info("no priced listings; skipping the verdict call")
            return Verdict()

        models = self._candidates()

        if not self._api_key:
            raise NoVerdictModelAvailableError(
                "No OpenRouter API key is configured, so the prices cannot be explained"
            )

        if not models:
            raise NoVerdictModelAvailableError("No verdict models are configured")

        prompt = build_prompt(product, table)
        known = {row_id(row) for row in table.rows + table.used_rows}
        failures: list[str] = []

        for model in models:
            try:
                raw = self._ask(model, prompt)
            except _ModelRefusedError as refusal:
                logger.info("verdict model %s unavailable: %s", model, refusal)
                failures.append(f"{model} ({refusal})")
                continue

            return _ground(raw, known, model)

        raise NoVerdictModelAvailableError("Every verdict model failed: " + "; ".join(failures))

    def _candidates(self) -> list[str]:
        """The models to try. Resolved per call when a registry is given."""
        return self._registry.models() if self._registry is not None else list(self._models)

    def _ask(self, model: str, prompt: str) -> _RawVerdict:
        try:
            response = self._http.post(
                "/chat/completions",
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": _SYSTEM},
                        {"role": "user", "content": prompt},
                    ],
                    # Asked for, never relied upon: support is uneven across
                    # free models, so the reply is parsed defensively anyway.
                    "response_format": {"type": "json_object"},
                    # The table is the creative input; the prose should stay
                    # close to it.
                    "temperature": 0.2,
                },
            )
        except httpx.HTTPError as exc:
            raise _ModelRefusedError(f"transport error: {exc}") from exc

        if response.status_code in (401, 403):
            raise VerdictAuthError(f"OpenRouter rejected the API key (HTTP {response.status_code})")

        if response.status_code in _FAILOVER_STATUSES:
            raise _ModelRefusedError(f"HTTP {response.status_code}")

        if response.status_code >= 400:
            raise _ModelRefusedError(f"HTTP {response.status_code}: {response.text[:200]}")

        try:
            content = response.json()["choices"][0]["message"]["content"]
            return _RawVerdict.model_validate(_extract_json(content))
        except (KeyError, IndexError, TypeError, ValueError, ValidationError) as exc:
            raise _ModelRefusedError(f"unparseable answer: {exc}") from exc


def _ground(raw: _RawVerdict, known: set[str], model: str) -> Verdict:
    """Check every citation against the table the model was given.

    A model naming a listing that does not exist has stopped describing the
    comparison and started composing one. The invented ids are stripped and
    recorded, which leaves :attr:`Verdict.is_grounded` false and the caller
    free to show the table on its own.
    """
    cited = [listing_id for listing_id in raw.cites if listing_id in known]
    invented = [listing_id for listing_id in raw.cites if listing_id not in known]

    if invented:
        logger.warning("%s cited listings that do not exist: %s", model, ", ".join(invented))

    return Verdict(
        recommendation=raw.recommendation.strip(),
        spread_explanation=raw.spread_explanation.strip(),
        caveats=[caveat.strip() for caveat in raw.caveats if caveat.strip()],
        cites=cited,
        model_used=model,
        dropped_citations=invented,
    )
