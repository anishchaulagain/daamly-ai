"""Why two listings for one product carry different prices.

A 20-40% spread on an identical SKU is normal in Nepal, and almost none of it
is arbitrary. Five things account for most of it, and a comparison that shows
the numbers without them is actively misleading: the cheapest row is usually
cheapest *for a reason*, and the reason is often one the buyer would have paid
to avoid.

The drivers detected here are the vocabulary the rest of Stage 6 speaks. The
price table badges them, and the LLM verdict is given them as structured facts
rather than being asked to infer them from raw text -- a model asked to guess
why a phone is Rs 30,000 cheaper will produce a fluent answer whether or not
it has grounds for one.

Everything is read from text the seller wrote, which means absence proves
nothing. A listing that does not say "official warranty" may still carry one.
So each driver is only ever asserted, never denied: :data:`PriceDriver` has an
``OFFICIAL_WARRANTY`` and a ``GREY_IMPORT``, and a listing stating neither
gets neither.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from bhau.search.listing import Condition, Listing


class PriceDriver(StrEnum):
    """A stated fact about an offer that moves its price."""

    OFFICIAL_WARRANTY = "official_warranty"
    """Manufacturer-backed warranty through an authorised Nepali distributor.

    The single largest driver for electronics. An official iPhone and a grey
    import are the same phone in the box and a different purchase.
    """

    GREY_IMPORT = "grey_import"
    """Stock brought in outside the official channel.

    Cheaper, legal to sell, and carries no local warranty -- the seller says
    so plainly, because saying so is what justifies the price.
    """

    NO_WARRANTY = "no_warranty"
    """Stated as carrying no warranty, without saying why."""

    USED = "used"
    REFURBISHED = "refurbished"

    VAT_BILL = "vat_bill"
    """A VAT invoice is issued.

    13% of the difference between two otherwise identical prices, and the
    reason a business buyer cannot simply take the cheaper row.
    """

    NO_BILL = "no_bill"
    """Explicitly sold without a bill."""

    CASH_ON_DELIVERY = "cash_on_delivery"
    """Pay when it arrives. Worth real money to a buyer with no reason to
    trust the seller, which is most of social commerce."""

    INSIDE_VALLEY_ONLY = "inside_valley_only"
    """Delivery limited to the Kathmandu valley.

    Not a discount -- it is a listing that cannot serve most of the country,
    and a price table that ranks it first for a buyer in Pokhara is wrong.
    """

    FREE_DELIVERY = "free_delivery"

    @property
    def label(self) -> str:
        """How the UI says it."""
        return _LABELS[self]


_LABELS: dict[PriceDriver, str] = {
    PriceDriver.OFFICIAL_WARRANTY: "Official warranty",
    PriceDriver.GREY_IMPORT: "Grey import",
    PriceDriver.NO_WARRANTY: "No warranty",
    PriceDriver.USED: "Used",
    PriceDriver.REFURBISHED: "Refurbished",
    PriceDriver.VAT_BILL: "VAT bill",
    PriceDriver.NO_BILL: "No bill",
    PriceDriver.CASH_ON_DELIVERY: "Cash on delivery",
    PriceDriver.INSIDE_VALLEY_ONLY: "Inside valley only",
    PriceDriver.FREE_DELIVERY: "Free delivery",
}

# Phrasings are drawn from how Nepali listings are actually written, which is
# a mix of English, Devanagari and romanised Nepali inside one sentence.
# Matching only clean English would miss the Hamrobazaar and social half of
# the market entirely.

_OFFICIAL_WARRANTY = re.compile(
    r"\bofficial(ly)?\s+(warrant|nepal)"
    r"|\b(brand|manufacturer|company|authori[sz]ed|distributor)\s+warrant"
    r"|\bwith\s+\d+\s*(year|yr|month)s?\s+warrant"
    r"|\bnepali?\s+warrant"
    r"|अधिकारिक|वारेन्टी\s*सहित",
    re.IGNORECASE,
)

_GREY_IMPORT = re.compile(
    r"\bgr[ea]y\s+(import|market|stock)"
    r"|\b(international|global|export)\s+(version|variant|model|stock)"
    r"|\b(hk|us|uk|dubai|singapore|india[n]?)\s+(version|variant|set|stock)"
    r"|\bimported\s+(piece|set|stock|unit)"
    r"|\bnon[\s-]?official",
    re.IGNORECASE,
)

# Deliberately narrow. "warranty" appearing near "no" is not enough -- "no
# compromise on warranty" would match, and a wrongly-stripped warranty is the
# most expensive thing this module can get wrong.
_NO_WARRANTY = re.compile(
    r"\b(no|without|zero|nil)\s+warrant"
    r"|\bwarranty\s*[:\-]?\s*(no|none|nil|not\s+available|n/?a)\b"
    r"|वारेन्टी\s*छैन",
    re.IGNORECASE,
)

_VAT_BILL = re.compile(
    r"\b(vat|pan)\s*(bill|invoice)"
    r"|\b(bill|invoice)\s+(available|included|provided)"
    r"|\bwith\s+(vat\s+)?bill\b"
    r"|\btax\s+invoice\b"
    r"|भ्याट\s*बिल|बिल\s*सहित",
    re.IGNORECASE,
)

# The trailing guard keeps "Bill No. 4471" off this driver. Every PDF
# quotation this pipeline ingests carries a bill number, and reading one as a
# refusal to issue a bill inverts the fact entirely.
_NO_BILL = re.compile(
    r"\b(no|without)\s+(vat\s+)?(bill|invoice)\b"
    r"|\b(bill|invoice)\s*[:\-]?\s*(no|none|nil|not\s+available)\b(?!\s*[.:\d])"
    r"|बिल\s*छैन",
    re.IGNORECASE,
)

_CASH_ON_DELIVERY = re.compile(
    r"\bcash\s+on\s+delivery\b|\bc\.?o\.?d\.?\b|\bpay\s+on\s+delivery\b"
    r"|डेलिभरीमा\s*भुक्तानी",
    re.IGNORECASE,
)

_INSIDE_VALLEY = re.compile(
    r"\b(inside|within|in)\s+(the\s+)?(kathmandu\s+)?valley\b"
    r"|\bvalley\s+only\b"
    r"|\b(kathmandu|ktm)\s+only\b"
    r"|उपत्यका\s*भित्र",
    re.IGNORECASE,
)

# "outside valley delivery available" states the opposite of a restriction and
# must not be read as one.
_OUTSIDE_VALLEY = re.compile(
    r"\boutside\s+(the\s+)?valley\b|\ball\s+over\s+nepal\b|\bnationwide\b"
    r"|उपत्यका\s*बाहिर",
    re.IGNORECASE,
)

_FREE_DELIVERY = re.compile(
    r"\bfree\s+(home\s+)?(delivery|shipping)\b|\bdelivery\s+free\b|निःशुल्क\s*डेलिभरी",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class DriverEvidence:
    """A driver and the words that asserted it.

    The quote is the point. "Grey import" as a bare badge is a claim the user
    has to take on trust; "grey import -- the listing says 'HK version, no
    Nepali warranty'" is one they can check against the link.
    """

    driver: PriceDriver
    quote: str

    @property
    def label(self) -> str:
        return self.driver.label


def _quote(pattern: re.Pattern[str], text: str) -> str | None:
    """The matched phrase, with a little of what surrounds it."""
    found = pattern.search(text)
    if found is None:
        return None

    start = max(0, found.start() - 20)
    end = min(len(text), found.end() + 20)
    return ("..." if start else "") + text[start:end].strip() + ("..." if end < len(text) else "")


def detect_drivers(listing: Listing) -> list[DriverEvidence]:
    """Read the price drivers a listing states.

    Everything the seller wrote is searched together -- title, warranty field
    and seller name. Nepali stores put the warranty terms in the product name
    about as often as in a dedicated field, so reading only the structured
    field would miss most of them.
    """
    text = " ".join(part for part in (listing.title, listing.warranty, listing.seller) if part)

    found: list[DriverEvidence] = []

    def add(driver: PriceDriver, pattern: re.Pattern[str]) -> bool:
        quote = _quote(pattern, text)
        if quote is None:
            return False
        found.append(DriverEvidence(driver=driver, quote=quote))
        return True

    # An official warranty claim settles the warranty question. A listing
    # saying "official warranty" and "no warranty" in one breath is describing
    # two things -- a bundled accessory, usually -- and the official claim is
    # the one about the product.
    #
    # Below that, grey import and "no warranty" are separate facts that
    # listings state together routinely, and both are worth badging.
    if not add(PriceDriver.OFFICIAL_WARRANTY, _OFFICIAL_WARRANTY):
        add(PriceDriver.GREY_IMPORT, _GREY_IMPORT)
        add(PriceDriver.NO_WARRANTY, _NO_WARRANTY)

    # Condition comes from the listing's own field, which the search stage has
    # already reconciled against the title.
    if listing.condition is Condition.USED:
        found.append(DriverEvidence(PriceDriver.USED, "listed as used"))
    elif listing.condition is Condition.REFURBISHED:
        found.append(DriverEvidence(PriceDriver.REFURBISHED, "listed as refurbished"))

    # The negation is tested first because it is the more specific statement:
    # "without VAT bill" contains "VAT bill", so checking the affirmative
    # first reads a refusal as a promise and puts 13% on the wrong row.
    if not add(PriceDriver.NO_BILL, _NO_BILL):
        add(PriceDriver.VAT_BILL, _VAT_BILL)

    add(PriceDriver.CASH_ON_DELIVERY, _CASH_ON_DELIVERY)

    # A listing that mentions delivering outside the valley is not restricted
    # to it, whatever else it says about Kathmandu.
    if not _OUTSIDE_VALLEY.search(text):
        add(PriceDriver.INSIDE_VALLEY_ONLY, _INSIDE_VALLEY)

    if listing.shipping_npr == 0:
        found.append(DriverEvidence(PriceDriver.FREE_DELIVERY, "shipping stated as free"))
    else:
        add(PriceDriver.FREE_DELIVERY, _FREE_DELIVERY)

    return found
