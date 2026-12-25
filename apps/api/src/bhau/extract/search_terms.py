"""Turning a product query into search strings.

The identification can be perfect and still produce a useless comparison if
the query is phrased badly. Two failures dominate:

- Omitting the market. A search for "Dell Vostro 3520 price" returns Indian
  and global retail, which the user cannot buy and which is not comparable to
  a Kathmandu price.
- Omitting the variant. A bare-model search returns every configuration at
  every price, and the cheapest result is nearly always a different machine.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from .query import ProductQuery

# Nepali retailers worth searching directly, in the order they are tried.
#
# Order matters: a scan fires only the first few queries. The stores whose
# pages we can read come first, then the two marketplaces, whose listings
# arrive as search results. ITTI once sat sixth here, behind a cap of six
# queries, and so was never searched at all.
#
# SastoDeal (closed 2023) and Gyapu (inactive 2025) are deliberately absent
# despite appearing on current "top Nepali e-commerce" listings. SmartDoko
# and Oliz Store are absent because both refuse our crawler, and a query for
# them came back with none of their products.
NEPAL_SITES: tuple[str, ...] = (
    "itti.com.np",
    "neostore.com.np",
    "daraz.com.np",
    "hamrobazaar.com",
    "jeevee.com",
    "muncha.com",
    "booksmandala.com",
)

# For a book, the bookshop first and the laptop shops last.
_BOOK_SITES: tuple[str, ...] = (
    "booksmandala.com",
    "daraz.com.np",
    "hamrobazaar.com",
    "muncha.com",
    "jeevee.com",
    "neostore.com.np",
    "itti.com.np",
)

# Whole words, so "notebook" and "MacBook" stay laptops.
_BOOK = re.compile(r"\b(books?|textbooks?|novels?|paperbacks?|hardcovers?)\b", re.IGNORECASE)

# Appended so engines return the Nepali market rather than Indian or global
# retail, which is neither purchasable nor comparable for this user.
_MARKET = "Nepal"


def sites_for(category: str | None) -> tuple[str, ...]:
    """The stores to try for a category, most likely to stock it first."""
    return _BOOK_SITES if category and _BOOK.search(category) else NEPAL_SITES


def _core_terms(query: ProductQuery) -> str:
    """Brand and model, without repeating a brand the model already names."""
    model = (query.model or "").strip()
    brand = (query.brand or "").strip()

    if not model:
        return brand

    quoted = f'"{model}"'
    if brand and brand.lower() not in model.lower():
        return f"{brand} {quoted}"
    return quoted


def _variant_terms(query: ProductQuery) -> str:
    """The configuration, in the order a listing title usually states it."""
    parts = [
        query.variant.ram,
        query.variant.storage,
        query.variant.size,
        query.variant.color,
    ]
    return " ".join(part for part in parts if part)


def _unique(values: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        cleaned = " ".join(value.split())
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return out


def build_query_strings(
    query: ProductQuery,
    sites: Sequence[str] | None = None,
) -> list[str]:
    """Search strings for one product, in the order worth firing them.

    The caller fires only the first few, so the order is a budget: the best
    identifier and the most specific general searches, then the stores one by
    one, and only then the looser rephrasings of what was already asked.

    Returns an empty list when there is nothing to search for. Searching on
    nothing returns noise and spends a real request to do it.
    """
    core = _core_terms(query)
    keywords = " ".join(query.keywords)
    subject = core or " ".join(filter(None, [query.category, keywords])).strip()

    variant = _variant_terms(query)
    candidates: list[str] = []
    rephrased: list[str] = []

    # An exact identifier first. It is the only lookup here that cannot return
    # a different product -- and it is searchable on its own, with no brand or
    # model needed. A scan that read an EAN off the packaging knows the
    # product exactly; requiring a subject as well would discard the best
    # query we will ever have.
    for code in (query.identifiers.ean, query.identifiers.upc):
        if code:
            candidates.append(f"{code} {_MARKET}")
            rephrased.append(code)

    if not subject:
        return _unique(candidates + rephrased)

    # Then the specific configuration, before the bare model -- otherwise the
    # comparison fills with cheaper variants of a different machine.
    if variant:
        candidates.append(f"{subject} {variant} price in {_MARKET}")
        rephrased.append(f"{subject} {variant} {_MARKET}")

    candidates.append(f"{subject} price in {_MARKET}")

    if query.category and core:
        rephrased.append(f"{subject} {query.category} {_MARKET}")

    # Site-restricted queries surface Nepali listings that a general search
    # ranks below international retail.
    narrowed = f"{subject} {variant}".strip() if variant else subject
    stores = sites if sites is not None else sites_for(query.category)
    candidates.extend(f"{narrowed} site:{site}" for site in stores)

    return _unique(candidates + rephrased)
