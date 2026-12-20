"""The canonical product query.

Everything the pipeline learned about an upload, reduced to the one structure
the search and matching stages work from.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Below this, a field is not trustworthy enough to search on unconfirmed.
#
# Asking the user to confirm costs one interaction. Searching on a wrong model
# number costs a request from the daily allowance and returns prices for a
# different product, which is worse than asking.
CONFIRMATION_THRESHOLD = 0.6


@dataclass(frozen=True, slots=True)
class Variant:
    """What distinguishes this unit from others of the same model.

    Every field is optional and stays unset unless something actually said so.
    A guessed variant produces a confident mismatch -- comparing a 128GB price
    against a 256GB listing -- which is worse than an unknown one.
    """

    storage: str | None = None
    ram: str | None = None
    color: str | None = None
    size: str | None = None
    cpu: str | None = None
    """Processor family. An i3 and an i7 build share a model name and often
    their RAM and storage, and are tens of thousands of rupees apart."""

    @property
    def is_empty(self) -> bool:
        return not any((self.storage, self.ram, self.color, self.size, self.cpu))


@dataclass(frozen=True, slots=True)
class Identifiers:
    """Codes that identify a product exactly rather than approximately."""

    ean: str | None = None
    upc: str | None = None
    mpn: str | None = None

    @property
    def is_exact(self) -> bool:
        """Whether we hold something that identifies the product outright.

        The only non-guess in the pipeline. When present, matching can stop
        comparing titles and simply look the code up.
        """
        return bool(self.ean or self.upc)


@dataclass(frozen=True, slots=True)
class ProductQuery:
    """What to go looking for."""

    brand: str | None = None
    model: str | None = None
    category: str | None = None
    condition: str = "unknown"
    variant: Variant = field(default_factory=Variant)
    identifiers: Identifiers = field(default_factory=Identifiers)
    keywords: list[str] = field(default_factory=list)
    confidence: dict[str, float] = field(default_factory=dict)
    uncertain_fields: list[str] = field(default_factory=list)
    observed_prices_npr: list[int] = field(default_factory=list)
    """Prices read off the upload itself -- a shop quotation states one.

    Never mixed into the comparison as a listing. It is what the user was
    quoted, which is the number the comparison is meant to judge.
    """

    @property
    def display_name(self) -> str:
        """What to call this product on screen.

        Vision models return the brand inside the model string as often as
        not -- "Dell Vostro 15 3520" rather than "Vostro 15 3520" -- so
        joining brand and model naively yields "Dell Dell Vostro 15 3520".
        Observed live on the first real scan.
        """
        brand = (self.brand or "").strip()
        model = (self.model or "").strip()

        if brand and model.lower().startswith(brand.lower()):
            return model

        return " ".join(part for part in (brand, model) if part)

    @property
    def is_empty(self) -> bool:
        """Whether there is anything here worth searching on."""
        return not any((self.brand, self.model, self.identifiers.is_exact, self.keywords))

    @property
    def needs_confirmation(self) -> bool:
        """Whether to ask the user before spending a search on this.

        An exact identifier overrides everything: a barcode is not a guess, so
        there is nothing to confirm even when the rest is blank.
        """
        if self.identifiers.is_exact:
            return False
        return self.is_empty or bool(self.uncertain_fields)
