"""Harvesting high-signal fragments from extracted text.

A quotation or product label is mostly noise for matching purposes. Three
kinds of fragment actually discriminate between products: model numbers,
capacities, and prices. This module finds those and ignores everything else.

The parsing is deliberately conservative. A PAN number or a mobile number
mistaken for a price would poison every statistic the comparison computes, and
a guessed variant is worse than an unknown one -- so anything ambiguous is left
out rather than guessed at.
"""

from __future__ import annotations

import re
from collections.abc import Hashable, Iterable
from dataclasses import dataclass, field

# Devanagari digits, U+0966..U+096F. Nepali shop signage, handwritten
# quotations and printed price lists use them routinely, so text reaching here
# may be in either script -- or both in one line.
_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

# A model number: letters then digits, optionally hyphenated through further
# groups. One leading letter is allowed because real model numbers often have
# only one (X1502ZA, V15, G15); at least three digits are required so "Qty: 1"
# and "VAT 13%" cannot match.
_MODEL_NUMBER = re.compile(
    r"\b([A-Z]{1,8}[-\s]?\d{3,}[A-Z\d]*(?:-[A-Z\d]+)*)\b",
    re.IGNORECASE,
)

# A dimension or resolution: "1920 x 1080", "15.6 x 9.8 inch".
#
# The separating "x" sits between two numbers and reads to the model-number
# pattern as a one-letter prefix, so "1920 x 1080" yields "X-1080". A
# single-letter prefix cannot simply be banned -- Apple's A2338 is a real
# model number of exactly that shape -- so the dimension itself is removed
# before model numbers are looked for.
_DIMENSIONS = re.compile("\\d+(?:\\.\\d+)?\\s*[x\\u00d7]\\s*\\d+(?:\\.\\d+)?", re.IGNORECASE)

# Processor families, the part of a laptop's configuration that capacities do
# not capture. An i3 and an i7 build of one model share a name, often share
# RAM and storage, and sit tens of thousands of rupees apart -- seen live,
# where the cheapest "match" for an i5 quotation was an i3 machine and the
# reported spread was 97%.
#
# Families, not exact chips. "i5-1235U" and "i5-1335U" are a generation
# apart and priced close together; an i5 and an i7 are not.
_PROCESSORS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bcore\s+ultra\s*([579])\b", re.IGNORECASE), "Ultra {0}"),
    (re.compile(r"\b(?:core\s*)?i([3579])(?:[\s-]*\d{4,5}[a-z]{0,2})?\b", re.IGNORECASE), "i{0}"),
    (re.compile(r"\bryzen\s*([3579])\b", re.IGNORECASE), "Ryzen {0}"),
    # Not followed by an SSD word: "512GB M2 NVMe" is a drive slot, and
    # reading it as an Apple chip would hand a Dell an M2 processor.
    (
        re.compile(
            r"\b(?:apple\s+)?(m[1-5])(?:\s+(pro|max|ultra))?\b(?!\s*(?:ssd|nvme|sata|slot|2280))",
            re.IGNORECASE,
        ),
        "{0}",
    ),
    (re.compile(r"\b(celeron|pentium)\b", re.IGNORECASE), "{0}"),
)


def processor_family(text: str) -> str | None:
    """The processor family a piece of text states, or ``None``.

    ``None`` both when nothing is stated and when *several* different
    families are -- "available in i5 and i7" names no one configuration, and
    picking either would be a guess presented as a fact.
    """
    found: set[str] = set()

    for pattern, template in _PROCESSORS:
        for match in pattern.finditer(text or ""):
            parts = [part for part in match.groups() if part]
            name = template.format(*[p.upper() if len(p) <= 2 else p.title() for p in parts])
            if template == "{0}" and len(parts) > 1:
                # Apple: "M2 Pro" is a different chip from "M2".
                name = f"{parts[0].upper()} {parts[1].title()}"
            found.add(name)

    return found.pop() if len(found) == 1 else None


# Labels that precede a number which is emphatically not a product.
#
# A PAN or mobile number has exactly the same letters-then-digits shape as a
# model number, and quotations carry both. Feeding one to the search stage
# sends it hunting for a product that does not exist.
_NOT_A_PRODUCT_LABEL = frozenset(
    {
        "PAN",
        "VAT",
        "GSTIN",
        "TEL",
        "PH",
        "PHONE",
        "MOB",
        "MOBILE",
        "CONTACT",
        "INV",
        "INVOICE",
        "REF",
        "BILL",
        "QTY",
        "NO",
        # Specification labels. A listing reading "RAM: 16GB Storage: 512GB"
        # offers "RAM 512" to a pattern looking for letters followed by
        # digits, and the result is worse than finding nothing: Stage 3
        # prefers an OCR model number over the vision model's answer, on the
        # grounds that OCR reads what is printed rather than inferring it. A
        # false positive here therefore *replaces* a correct identification
        # -- observed live, where "Dell Vostro 15 3520" became "RAM-512GB"
        # and the search was abandoned as too uncertain.
        "RAM",
        "ROM",
        "SSD",
        "HDD",
        "DDR",
        "EMMC",
        "CPU",
        "GPU",
        "VRAM",
        "MAH",
        "FHD",
        "UHD",
        "QHD",
        "HD",
        "USB",
        "HDMI",
        "WIFI",
        "RS",
        "NPR",
        "SIZE",
        "STORAGE",
        "MEMORY",
        "DISPLAY",
        "SCREEN",
        "BATTERY",
        "WARRANTY",
        "TOTAL",
        "PRICE",
    }
)

# A run of digits this long, with no letters after it, is an account, phone or
# registration number rather than a model. Real model numbers interleave
# letters or stay short.
_MAX_BARE_DIGIT_RUN = 7

_LEADING_LETTERS = re.compile(r"^([A-Z]+)", re.IGNORECASE)
_TRAILING_DIGIT_RUN = re.compile(r"(\d+)$")

_CAPACITY = re.compile(r"\b(\d{1,5})\s*(GB|TB|MB)\b", re.IGNORECASE)

# Capacity immediately followed by its role. Only an explicit label assigns
# one; the text saying "256GB" alone does not reveal whether that is memory or
# storage.
_RAM_LABELLED = re.compile(r"\b(\d{1,5})\s*(GB|TB|MB)\s*(?:of\s+)?(RAM|memory)\b", re.IGNORECASE)
_STORAGE_LABELLED = re.compile(
    r"\b(\d{1,5})\s*(GB|TB|MB)\s*(SSD|HDD|NVMe|eMMC|storage|ROM|disk)\b",
    re.IGNORECASE,
)

# A price must be marked as currency. An unlabelled number is never read as
# one: that is how PAN numbers and phone numbers get in.
#
# The digit group accepts both Western grouping (129,999) and South Asian lakh
# grouping (1,29,999), because Nepali price lists use both.
# The grouped branch requires at least one separator, so an ungrouped number
# cannot be partially consumed by it.
#
# With `*` instead of `+`, "55999" matched the first branch as "559" -- three
# digits, zero comma groups -- and the engine stopped there, silently turning
# a 55,999 rupee price into 559. Grouped amounts must be tried as grouped, or
# not at all.
_AMOUNT = r"\d{1,3}(?:,\d{2,3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?"
_PRICE_PREFIXED = re.compile(
    rf"(?:NPR|Rs\.?|रु\.?|₹)\s*({_AMOUNT})",
    re.IGNORECASE,
)
# "45000/-" -- ubiquitous on Kathmandu price tags.
_PRICE_SUFFIXED = re.compile(rf"({_AMOUNT})\s*/-")

_PERCENTAGE = re.compile(r"\d+(?:\.\d+)?\s*%")


@dataclass(frozen=True, slots=True)
class HarvestedTokens:
    """Fragments worth feeding into the search and matching stages."""

    model_numbers: list[str] = field(default_factory=list)
    capacities: list[str] = field(default_factory=list)
    prices_npr: list[int] = field(default_factory=list)
    ram: str | None = None
    """Memory size, set only when the text labels it as such."""
    storage: str | None = None
    """Storage size, set only when the text labels it as such."""
    cpu: str | None = None
    """Processor family -- "i5", "Ryzen 7", "M2 Pro" -- when exactly one is stated."""


def _normalise_digits(text: str) -> str:
    return text.translate(_DEVANAGARI_DIGITS)


def _looks_like_a_model_number(token: str) -> bool:
    """Reject matches that are registration or contact numbers in disguise."""
    prefix = _LEADING_LETTERS.match(token)
    if prefix and prefix.group(1).upper() in _NOT_A_PRODUCT_LABEL:
        return False

    tail = _TRAILING_DIGIT_RUN.search(token)
    return not (tail and len(tail.group(1)) > _MAX_BARE_DIGIT_RUN)


def _normalise_capacity(value: str, unit: str) -> str:
    return f"{int(value)}{unit.upper()}"


def _to_rupees(amount: str) -> int | None:
    """Parse a grouped amount into whole rupees.

    Separators are simply stripped rather than validated by position, so
    Western and South Asian grouping both parse to the same number. Paisa are
    discarded: Nepali retail prices are quoted in whole rupees, and a stray
    decimal is far more likely to be OCR noise than a real fraction.
    """
    cleaned = amount.replace(",", "")
    try:
        return int(float(cleaned))
    except ValueError:
        return None


def _unique[T: Hashable](values: Iterable[T]) -> list[T]:
    """Deduplicate while preserving first-seen order.

    Order carries meaning here: the first model number on a quotation is
    usually the product being quoted, and later ones are accessories.
    """
    seen: set[T] = set()
    out: list[T] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            out.append(value)
    return out


def parse_price_npr(text: str) -> int | None:
    """Read a single currency-marked price out of a fragment, in rupees.

    Shares the harvester's rules, so a listing price and a quotation price are
    parsed identically: Devanagari digits, both Western and lakh grouping, and
    the trailing '45000/-' form all behave the same wherever they appear.

    Returns ``None`` when the fragment states no price. An unmarked number is
    never read as one -- that is how a phone number becomes a price.
    """
    if not text or not text.strip():
        return None

    normalised = _PERCENTAGE.sub(" ", _normalise_digits(text))

    for pattern in (_PRICE_PREFIXED, _PRICE_SUFFIXED):
        for raw in pattern.findall(normalised):
            rupees = _to_rupees(raw)
            if rupees is not None and rupees > 0:
                return rupees

    return None


def harvest_tokens(text: str) -> HarvestedTokens:
    """Extract model numbers, capacities and prices from text."""
    if not text or not text.strip():
        return HarvestedTokens()

    normalised = _normalise_digits(text)

    # Model numbers are read from text with dimensions removed; prices and
    # capacities are not, because a dimension never looks like either.
    for_models = _DIMENSIONS.sub(" ", normalised)

    # Percentages are removed before price scanning so "13% on Rs. 20,000"
    # cannot contribute 13 as an amount.
    for_prices = _PERCENTAGE.sub(" ", normalised)

    capacities = [_normalise_capacity(value, unit) for value, unit in _CAPACITY.findall(normalised)]

    ram_match = _RAM_LABELLED.search(normalised)
    storage_match = _STORAGE_LABELLED.search(normalised)

    prices: list[int] = []
    for pattern in (_PRICE_PREFIXED, _PRICE_SUFFIXED):
        for raw in pattern.findall(for_prices):
            rupees = _to_rupees(raw)
            if rupees is not None and rupees > 0:
                prices.append(rupees)

    return HarvestedTokens(
        model_numbers=_unique(
            token
            for token in (
                match.upper().replace(" ", "-") for match in _MODEL_NUMBER.findall(for_models)
            )
            if _looks_like_a_model_number(token)
        ),
        capacities=_unique(capacities),
        prices_npr=_unique(prices),
        ram=_normalise_capacity(*ram_match.groups()[:2]) if ram_match else None,
        storage=_normalise_capacity(*storage_match.groups()[:2]) if storage_match else None,
        cpu=processor_family(normalised),
    )
