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

from collections.abc import Iterable, Sequence

from .query import ProductQuery

# Nepali retailers worth searching directly.
#
# Site-restricted queries find listings that a general search ranks below
# international retail. SastoDeal (closed 2023) and Gyapu (inactive 2025) are
# deliberately absent despite appearing on current "top Nepali e-commerce"
# listings.
NEPAL_SITES: tuple[str, ...] = (
    "daraz.com.np",
    "hamrobazaar.com",
    "smartdoko.com",
    "olizstore.com",
    "neostore.com.np",
    "itti.com.np",
    "jeevee.com",
    "booksmandala.com",
    "muncha.com",
)

# Appended so engines return the Nepali market rather than Indian or global
# retail, which is neither purchasable nor comparable for this user.
_MARKET = "Nepal"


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
    sites: Sequence[str] = NEPAL_SITES,
) -> list[str]:
    """Search strings for one product, most specific first.

    Returns an empty list when there is nothing to search for. Searching on
    nothing returns noise and spends a real request to do it.
    """
    core = _core_terms(query)
    keywords = " ".join(query.keywords)
    subject = core or " ".join(filter(None, [query.category, keywords])).strip()

    variant = _variant_terms(query)
    candidates: list[str] = []

    # An exact identifier first. It is the only lookup here that cannot return
    # a different product -- and it is searchable on its own, with no brand or
    # model needed. A scan that read an EAN off the packaging knows the
    # product exactly; requiring a subject as well would discard the best
    # query we will ever have.
    for code in (query.identifiers.ean, query.identifiers.upc):
        if code:
            candidates.append(f"{code} {_MARKET}")
            candidates.append(code)

    if not subject:
        return _unique(candidates)

    # Then the specific configuration, before the bare model -- otherwise the
    # comparison fills with cheaper variants of a different machine.
    if variant:
        candidates.append(f"{subject} {variant} price in {_MARKET}")
        candidates.append(f"{subject} {variant} {_MARKET}")

    candidates.append(f"{subject} price in {_MARKET}")

    if query.category and core:
        candidates.append(f"{subject} {query.category} {_MARKET}")

    # Site-restricted queries surface Nepali listings that a general search
    # ranks below international retail.
    narrowed = f"{subject} {variant}".strip() if variant else subject
    candidates.extend(f"{narrowed} site:{site}" for site in sites)

    return _unique(candidates)
