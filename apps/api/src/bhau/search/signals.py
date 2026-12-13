"""Content Signals published in robots.txt.

A machine-readable statement of what a site permits, served alongside the
usual Allow/Disallow rules. Both neostore.com.np and smartdoko.com publish
``Content-Signal: search=yes,ai-train=no,use=reference``, so this is a policy
the project is directly subject to rather than a hypothetical.

The signals, as defined in the preamble those sites serve:

``search``
    Building a search index and returning hyperlinks and short excerpts.
``ai-input``
    Feeding content into a model to answer something now -- retrieval
    augmented generation and the like.
``ai-train``
    Training or fine-tuning a model on the content.
``use``
    How an AI system may consume it: immediate, reference, or full.

Three states, not two. A signal that is absent means the operator "neither
grants nor restricts", which is *not* denial -- reading it as denial would
have us refuse the great majority of sites, which publish nothing at all.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

logger = logging.getLogger(__name__)

_SIGNAL_LINE = re.compile(r"^\s*content-signal\s*:\s*(.+)$", re.IGNORECASE | re.MULTILINE)

_KNOWN = frozenset({"search", "ai-input", "ai-train", "use"})


@dataclass(frozen=True, slots=True)
class ContentSignals:
    """What a site has said about machine use of its content.

    ``None`` throughout means unstated, which grants and restricts nothing.
    """

    search: bool | None = None
    ai_input: bool | None = None
    ai_train: bool | None = None
    use: str | None = None

    @property
    def allows_ai_input(self) -> bool:
        """Whether this site's content may go into a model prompt.

        Stage 6 sends listing data to a language model to explain price
        differences, so an explicit ``ai-input=no`` has to exclude the site
        from that prompt.

        ``ai-train=no`` deliberately does not block this. Forbidding training
        says nothing about reading content to answer a question now -- that
        distinction is the reason the two signals exist separately.
        """
        return self.ai_input is not False

    @property
    def allows_training(self) -> bool:
        """Whether the content may train a model.

        This project never trains on scraped content, so the property exists
        to record the restriction rather than to gate anything.
        """
        return self.ai_train is not False

    @property
    def requires_attribution(self) -> bool:
        """Whether use must credit and link back to the source.

        Already how every listing is rendered: the comparison links out to the
        seller rather than reproducing the page.
        """
        return self.use == "reference"


def _as_bool(value: str) -> bool | None:
    lowered = value.strip().lower()
    if lowered == "yes":
        return True
    if lowered == "no":
        return False
    return None


def parse_content_signals(robots_text: str) -> ContentSignals:
    """Read Content-Signal directives out of a robots.txt body.

    Never raises. A malformed or unrecognised directive is ignored rather than
    treated as a restriction -- new signal types will be added over time, and
    failing closed on an unknown one would block sites that said nothing
    relevant to us.
    """
    if not robots_text:
        return ContentSignals()

    found: dict[str, str] = {}

    for match in _SIGNAL_LINE.finditer(robots_text):
        for pair in match.group(1).split(","):
            key, separator, value = pair.partition("=")
            key = key.strip().lower()

            if not separator or key not in _KNOWN:
                continue

            found[key] = value.strip().lower()

    if not found:
        return ContentSignals()

    logger.debug("content signals: %s", found)

    return ContentSignals(
        search=_as_bool(found["search"]) if "search" in found else None,
        ai_input=_as_bool(found["ai-input"]) if "ai-input" in found else None,
        ai_train=_as_bool(found["ai-train"]) if "ai-train" in found else None,
        use=found.get("use") or None,
    )
