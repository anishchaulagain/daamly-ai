"""Stage 5 -- deciding whether two things are the same product.

Everything before this produces candidates. This decides which of them a user
is actually shown a price for, which makes it the stage where a mistake costs
the most.

The bias throughout is that **missing a listing is cheaper than including the
wrong one**. A comparison quoting a charger as the cheapest laptop, or a 128GB
phone against a 256GB query, is worse than one that admits it found less --
because the user acts on it.

Signals, cheapest first:

1. Published identifiers. Exact and decisive, in both directions.
2. Accessory detection. A guard, not a similarity measure.
3. Part numbers stated in the title -- the identifier Nepali stores do
   publish, even though they publish no identifier field.
4. Brand and product-line agreement, with variant constraints.

Semantic similarity is deliberately absent. It needs embeddings, and every
signal here is one that can be explained to a user in a sentence.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import StrEnum

from rapidfuzz import fuzz
from rapidfuzz.distance import Levenshtein

from bhau.extract.query import ProductQuery
from bhau.ocr.tokens import processor_family
from bhau.search.listing import Condition, Listing

logger = logging.getLogger(__name__)

# Words that mark a listing as something sold *for* a product rather than the
# product itself.
#
# This is the costliest mistake available to this stage. A charger for a Dell
# Vostro 3520 contains every word of the query and costs Rs 2,000; admitted to
# the comparison it becomes the cheapest "Dell Vostro 3520" on the page.
_ACCESSORY_TERMS = frozenset(
    {
        "charger",
        "adapter",
        "adaptor",
        "cable",
        "case",
        "cover",
        "sleeve",
        "bag",
        "backpack",
        "pouch",
        "skin",
        "sticker",
        "protector",
        "tempered",
        "screenguard",
        "stand",
        "dock",
        "battery",
        "keyboard",
        "mouse",
        "strap",
        "lens",
        "replacement",
        "spare",
        "refill",
    }
)

# "for the Vostro 3520" names a compatible product, not this one.
_COMPATIBILITY = re.compile(r"\b(for|compatible\s+with|suitable\s+for|fits)\b", re.IGNORECASE)

# "92% Battery Health" is how every Hamrobazaar seller describes a used
# phone. It is the condition of the thing being sold, not a battery for
# sale, and the accessory guard would otherwise reject the entire used
# phone market.
_BATTERY_AS_SPEC = re.compile(
    r"battery\s+(health|life|backup|capacity)|\d{1,3}\s*%\s*battery", re.IGNORECASE
)

_NON_ALPHANUMERIC = re.compile(r"[^a-z0-9]+")
_CAPACITY = re.compile(r"\b(\d{1,5})\s*(gb|tb|mb)\b", re.IGNORECASE)

# A token carrying no digits -- "vostro", "pavilion", "galaxy". These are the
# words that *name* a product line, as opposed to "3520" or "i5", which
# several lines can share.
_NAME_WORD = re.compile(r"^[a-z]+$")

# Words that distinguish one product line from its siblings rather than
# describing it.
#
# "iPhone 15 Pro Max" contains every word of "iPhone 15 Pro" and is a
# different phone at a different price -- the same trap as Vostro/Inspiron,
# but sprung by a word the listing *adds* rather than one it omits. Phones
# are where this bites hardest, because the sibling is usually the nearest
# thing in the search results.
_LINE_QUALIFIERS = frozenset(
    {"max", "plus", "pro", "ultra", "mini", "lite", "air", "fe", "neo", "prime"}
)

# Title similarity needed before brand agreement alone is enough.
_TITLE_SIMILARITY_FLOOR = 60.0

MIN_COMPARABLE_CONFIDENCE = 0.55


class MatchVerdict(StrEnum):
    """How sure we are, and what the UI may do with it."""

    EXACT = "exact"
    """An identifier agreed. Nothing is more certain than this."""

    LIKELY = "likely"
    """Same product on the evidence available."""

    VARIANT = "variant"
    """The same model in a different configuration.

    Kept and shown separately: "the 128GB is Rs 27,000 less" is worth knowing,
    but it cannot set the headline price because it is a different product.
    """

    REJECTED = "rejected"
    """Not this product."""


@dataclass(frozen=True, slots=True)
class Match:
    """One listing, judged."""

    listing: Listing
    verdict: MatchVerdict
    confidence: float
    reasons: list[str] = field(default_factory=list)
    """Human-readable evidence, for the UI's "why this matched".

    A confidence score with no reason is something the user has to take on
    trust, which is precisely what this stage has not earned.
    """

    @property
    def is_comparable(self) -> bool:
        return self.verdict in (MatchVerdict.EXACT, MatchVerdict.LIKELY)


@dataclass(frozen=True, slots=True)
class MatchOutcome:
    """Every candidate, bucketed."""

    comparable: list[Match] = field(default_factory=list)
    variants: list[Match] = field(default_factory=list)
    rejected_count: int = 0
    """Counted rather than dropped silently: a scan that found forty listings
    and showed one should be able to say why."""


def _normalise(text: str) -> str:
    return _NON_ALPHANUMERIC.sub(" ", (text or "").lower()).strip()


def _tokens(text: str) -> set[str]:
    return set(_normalise(text).split())


def _capacities(text: str) -> set[str]:
    """Capacity tokens in a string, normalised to '512GB' form."""
    return {f"{int(value)}{unit.upper()}" for value, unit in _CAPACITY.findall(text or "")}


def _gtin(code: str | None) -> str | None:
    """A product code reduced to the one width all its encodings share.

    EAN-13, UPC-A and GTIN-14 are the same number written at different
    lengths -- a UPC-A is an EAN-13 with a leading zero, which is why a US
    barcode read off a box and a Nepali store's published EAN disagree as
    strings while naming one product.

    This matters more here than anywhere else in the module, because a code
    disagreement is treated as decisive. Comparing unpadded would reject the
    *correct* listing outright, on the strongest signal available, with
    maximum confidence.
    """
    digits = re.sub(r"\D", "", code or "")
    return digits.rjust(14, "0") if digits else None


def _states(title: str, phrase: str) -> bool:
    """Whether a title contains a phrase on token boundaries.

    A plain substring test matches "FQ5111" inside "FQ51110", which is a
    different machine.
    """
    return f" {_normalise(phrase)} " in f" {_normalise(title)} "


def _looks_like_an_accessory(title: str, query: ProductQuery) -> bool:
    """Whether a listing sells something *for* the product rather than it.

    Skipped when the user is shopping for an accessory themselves -- somebody
    who photographed a charger should be shown chargers.
    """
    wanted = _tokens(query.category or "") | _tokens(query.model or "")
    if wanted & _ACCESSORY_TERMS:
        return False

    offending = _tokens(title) & _ACCESSORY_TERMS
    if offending == {"battery"} and _BATTERY_AS_SPEC.search(title or ""):
        # The only accessory word is "battery", and it is describing the
        # product's condition. A title selling an actual battery says so some
        # other way too -- "Battery Replacement", "Original Battery for".
        offending = set()

    if offending:
        return True

    # "Laptop Bag for Dell Vostro 3520" -- the compatibility phrasing is itself
    # a signal, since a product does not describe itself as being "for" the
    # thing it is.
    return bool(_COMPATIBILITY.search(title or ""))


def _missing_name_words(query: ProductQuery, title: str) -> set[str]:
    """Product-line words the query names and the title does not.

    Dell sells a Vostro 3520 and an Inspiron 3520. They share a brand, a
    screen size and a number, so a fuzzy title score rates them as near
    neighbours -- and they are two different laptops at two different prices.

    What separates them is the series word, and its absence is a
    *contradiction* rather than weak evidence: a listing for our product has
    no reason to omit the product's name. Digit-bearing tokens are exempt,
    because titles routinely drop the "15" from "Vostro 15 3520" while still
    selling that exact machine.

    Brand and category words are exempt too -- an extraction that guessed
    "Vostro 15 3520 Laptop" should not be rejected by a title that calls the
    same machine a notebook.
    """
    generic = _tokens(query.brand or "") | _tokens(query.category or "")
    named = {token for token in _tokens(query.model or "") - generic if _NAME_WORD.match(token)}
    return named - _tokens(title)


def _shape(token: str) -> str:
    """A token reduced to its run of letter and digit positions.

    "a54" and "a55" share a shape; "15" and "i5" do not.
    """
    return "".join("d" if char.isdigit() else "a" for char in token)


def _contradicted_codes(query: ProductQuery, title: str) -> set[tuple[str, str]]:
    """Model codes the title replaces with a near-identical one.

    A missing number is usually harmless -- stores write "Vostro 3520" for
    what Dell calls a "Vostro 15 3520" -- so :func:`_missing_name_words`
    exempts anything carrying a digit. That exemption is what lets "Galaxy
    A55" through a Galaxy A54 query, and the two are a year and several
    thousand rupees apart.

    The distinction is between a code the listing *omits* and one it
    *contradicts*. A title offering a code in the same *shape* -- the same
    run of letters and digits -- one character away from ours is naming a
    sibling rather than abbreviating our name: A54/A55, WH-1000XM5/XM4,
    F15/A15.

    Shape is what keeps the rule honest. Without it "i5" sits one character
    from "15", and every Core i5 listing in the country stops matching a
    Vostro 15.
    """
    generic = _tokens(query.brand or "") | _tokens(query.category or "")
    codes = {t for t in _tokens(query.model or "") - generic if not _NAME_WORD.match(t)}
    stated = _tokens(title)

    return {
        (code, token)
        for code in codes - stated
        for token in stated
        if _shape(token) == _shape(code)
        and any(char.isdigit() for char in code)
        and Levenshtein.distance(code, token) == 1
    }


def _other_part_number(query: ProductQuery, title: str) -> str | None:
    """A part number the title states in place of the one we hold.

    Reached only when the query carries an MPN and the title does not
    state it. A Nepali laptop store lists a dozen SKUs of one family --
    15s-fq5111TU, 15s-fq5327TU -- under titles identical but for that
    code, and nothing else in them disagrees: same brand, same "15s",
    often the same memory. Every other signal here would call them one
    machine.

    Shape is the test, as in :func:`_contradicted_codes`. A part number
    has a distinctive run of letters and digits, so a title token wearing
    that shape and holding different characters is another SKU rather
    than a CPU code or a capacity.
    """
    wanted = {t for t in _tokens(query.identifiers.mpn or "") if not _NAME_WORD.match(t)}
    shapes = {_shape(token) for token in wanted}

    # Sorted so the reason shown to the user does not vary between runs.
    for token in sorted(_tokens(title) - wanted):
        if _shape(token) in shapes:
            return token.upper()

    return None


def _extra_qualifiers(query: ProductQuery, title: str) -> set[str]:
    """Line-qualifying words the listing states and the query does not.

    The opposite failure to :func:`_missing_name_words`, and not covered by
    it: every word of "iPhone 15 Pro" appears in "iPhone 15 Pro Max", so
    nothing is missing and the title scores near-perfectly. The extra word is
    the whole difference between two phones tens of thousands of rupees
    apart.

    Only qualifiers count. Listings add "Laptop", "Official Warranty" and
    "Price in Nepal" freely, and none of those name a different product.
    """
    generic = _tokens(query.brand or "") | _tokens(query.category or "")
    wanted = (_tokens(query.model or "") - generic) & _LINE_QUALIFIERS
    stated = (_tokens(title) - generic) & _LINE_QUALIFIERS
    return stated - wanted


def _variant_conflict(query: ProductQuery, listing: Listing) -> tuple[str, str] | None:
    """A configuration the listing states that contradicts the query.

    Only an explicit disagreement counts. A listing that states no
    configuration is unknown, not different, and treating silence as a
    mismatch would discard most of the market.
    """
    if query.variant.cpu:
        offered = processor_family(listing.title)
        if offered and offered.lower() != query.variant.cpu.lower():
            return query.variant.cpu, offered

    stated = _capacities(listing.title)
    if not stated:
        return None

    for wanted in (query.variant.storage, query.variant.ram):
        if wanted and wanted.upper() not in stated:
            # The listing names capacities and ours is not among them.
            return wanted.upper(), ", ".join(sorted(stated))

    return None


def match_listing(query: ProductQuery, listing: Listing) -> Match:
    """Judge one listing against the product being searched for."""
    reasons: list[str] = []

    # 1. Identifiers decide it, in both directions.
    wanted_code = query.identifiers.ean or query.identifiers.upc
    if wanted_code and listing.ean:
        if _gtin(wanted_code) == _gtin(listing.ean):
            return Match(
                listing=listing,
                verdict=MatchVerdict.EXACT,
                confidence=1.0,
                reasons=[f"EAN {listing.ean} matches exactly"],
            )
        return Match(
            listing=listing,
            verdict=MatchVerdict.REJECTED,
            confidence=0.0,
            reasons=[f"EAN {listing.ean} differs from {wanted_code}"],
        )

    # 2. Accessory guard, before any similarity is computed. A charger's title
    #    scores well against the laptop it charges.
    if _looks_like_an_accessory(listing.title, query):
        return Match(
            listing=listing,
            verdict=MatchVerdict.REJECTED,
            confidence=0.0,
            reasons=["Looks like an accessory for the product, not the product"],
        )

    # 3. A manufacturer part number in the title.
    #
    #    Nepali stores publish no identifier field, but they do put the part
    #    number in the product name -- "HP 15s-fq5111TU" -- and it names one
    #    machine in one configuration. Deliberately checked *after* the
    #    accessory guard, because "Charger for HP 15s-fq5111TU" states the
    #    number too; and rated just below a published EAN, because a title is
    #    written by a shop and an EAN is not.
    if query.identifiers.mpn and _states(listing.title, query.identifiers.mpn):
        return Match(
            listing=listing,
            verdict=MatchVerdict.EXACT,
            confidence=0.95,
            reasons=[f"Part number {query.identifiers.mpn} stated in the title"],
        )

    # 4. Brand has to agree when both state one.
    if query.brand:
        if _normalise(query.brand) in _normalise(listing.title):
            reasons.append(f"Brand {query.brand} present")
        else:
            return Match(
                listing=listing,
                verdict=MatchVerdict.REJECTED,
                confidence=0.0,
                reasons=[f"Brand {query.brand} not in the listing title"],
            )

    # 5. The product line has to be named. "Dell Inspiron 15 3520 Laptop"
    #     scores 67% against a Vostro query -- comfortably over the fuzzy
    #     floor below, and a different laptop.
    missing = _missing_name_words(query, listing.title)
    if missing:
        named = ", ".join(sorted(missing))
        return Match(
            listing=listing,
            verdict=MatchVerdict.REJECTED,
            confidence=0.0,
            reasons=[f"Title does not mention {named}, so it is a different model"],
        )

    model_score = (
        fuzz.token_set_ratio(_normalise(query.model), _normalise(listing.title))
        if query.model
        else 0.0
    )

    model_tokens = _tokens(query.model or "") - _tokens(query.brand or "")
    shared = model_tokens & _tokens(listing.title)
    model_present = bool(model_tokens) and shared == model_tokens

    if model_present:
        reasons.append(f"Model {query.model} present in the title")
    elif model_score < _TITLE_SIMILARITY_FLOOR:
        return Match(
            listing=listing,
            verdict=MatchVerdict.REJECTED,
            confidence=0.0,
            reasons=[f"Title does not describe {query.model or query.category}"],
        )
    else:
        reasons.append(f"Title is {model_score:.0f}% similar")

    # 6. A code the title contradicts, rather than merely omits.
    contradicted = _contradicted_codes(query, listing.title)
    if contradicted:
        return Match(
            listing=listing,
            verdict=MatchVerdict.REJECTED,
            confidence=0.0,
            reasons=[
                "Listing states "
                + ", ".join(
                    sorted(f"{found.upper()}, not {code.upper()}" for code, found in contradicted)
                )
            ],
        )

    # 7. A different SKU of the same family.
    if query.identifiers.mpn:
        other = _other_part_number(query, listing.title)
        if other is not None:
            return Match(
                listing=listing,
                verdict=MatchVerdict.VARIANT,
                confidence=0.5,
                reasons=[
                    *reasons,
                    f"Listing is part number {other}, not {query.identifiers.mpn.upper()}",
                ],
            )

    # 8. A sibling in the same line is not this product.
    extra = _extra_qualifiers(query, listing.title)
    if extra:
        # Kept as a variant rather than rejected: somebody searching for a Pro
        # is served by seeing what the Pro Max costs, so long as it never sets
        # the headline price.
        return Match(
            listing=listing,
            verdict=MatchVerdict.VARIANT,
            confidence=0.5,
            reasons=[*reasons, f"Listing is the {', '.join(sorted(extra))} model, not this one"],
        )

    # 9. A stated configuration that contradicts ours is a different product.
    conflict = _variant_conflict(query, listing)
    if conflict is not None:
        wanted, found = conflict
        return Match(
            listing=listing,
            verdict=MatchVerdict.VARIANT,
            confidence=0.5,
            reasons=[*reasons, f"Wanted {wanted}, listing states {found}"],
        )

    confidence = 0.9 if model_present else max(0.55, model_score / 100)

    if _capacities(listing.title) and (query.variant.storage or query.variant.ram):
        reasons.append("Configuration matches")
        confidence = min(1.0, confidence + 0.05)

    if listing.condition is Condition.USED:
        # Not grounds for exclusion. A used unit is the same product at a
        # different price, which is information the comparison needs.
        reasons.append("Listed as used, so its price is not comparable to new")
    elif listing.condition is Condition.REFURBISHED:
        reasons.append("Listed as refurbished")

    return Match(
        listing=listing,
        verdict=MatchVerdict.LIKELY,
        confidence=round(confidence, 3),
        reasons=reasons,
    )


def match_all(query: ProductQuery, listings: list[Listing]) -> MatchOutcome:
    """Judge every candidate and bucket the results."""
    comparable: list[Match] = []
    variants: list[Match] = []
    rejected = 0

    for listing in listings:
        result = match_listing(query, listing)

        if result.verdict is MatchVerdict.VARIANT:
            variants.append(result)
        elif result.is_comparable and result.confidence >= MIN_COMPARABLE_CONFIDENCE:
            comparable.append(result)
        else:
            rejected += 1

    comparable.sort(key=lambda m: m.confidence, reverse=True)
    variants.sort(key=lambda m: m.confidence, reverse=True)

    logger.info(
        "matched %d comparable, %d variant, %d rejected",
        len(comparable),
        len(variants),
        rejected,
    )

    return MatchOutcome(comparable=comparable, variants=variants, rejected_count=rejected)
