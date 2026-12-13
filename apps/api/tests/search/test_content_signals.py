"""Seam: ContentSignals.

What this catches: whether we honour the machine-readable permissions Nepali
retailers actually publish. Both neostore.com.np and smartdoko.com serve
``Content-Signal: search=yes,ai-train=no,use=reference`` in robots.txt, and
this pipeline feeds listing data to a language model -- so this is a rule the
project is directly subject to, not a hypothetical.

The spec's three-state logic is the thing to get right. A signal that is
absent means the operator "neither grants nor restricts" -- which is not the
same as denying, and treating it as denial would make us refuse sites that
never objected.

What this misses: whether a site's stated policy is legally binding. That is
not a question code can answer.
"""

from __future__ import annotations

from bhau.search.signals import ContentSignals, parse_content_signals

# Verbatim from neostore.com.np and smartdoko.com, December 2026.
REAL_ROBOTS = """\
# As a condition of accessing this website, you agree to abide by the
# following content signals:
User-agent: *
Content-Signal: search=yes,ai-train=no,use=reference
Allow: /

User-agent: ClaudeBot
Disallow: /
"""


class TestParsing:
    def test_reads_the_signal_published_by_real_nepali_retailers(self) -> None:
        signals = parse_content_signals(REAL_ROBOTS)

        assert signals.search is True
        assert signals.ai_train is False
        assert signals.use == "reference"

    def test_an_unstated_signal_is_unknown_not_denied(self) -> None:
        """The spec is explicit: no signal means the operator neither grants
        nor restricts. Reading absence as denial would make us refuse sites
        that never objected to anything."""
        signals = parse_content_signals(REAL_ROBOTS)

        assert signals.ai_input is None

    def test_robots_without_any_signal_grants_and_restricts_nothing(self) -> None:
        signals = parse_content_signals("User-agent: *\nAllow: /\n")

        assert signals.search is None
        assert signals.ai_input is None
        assert signals.ai_train is None
        assert signals.use is None

    def test_whitespace_and_case_are_tolerated(self) -> None:
        signals = parse_content_signals("content-signal:  SEARCH=YES , ai-input=no\n")

        assert signals.search is True
        assert signals.ai_input is False

    def test_unrecognised_keys_are_ignored(self) -> None:
        """New signal types will be added. An unknown one must not break
        parsing of the ones we do understand."""
        signals = parse_content_signals("Content-Signal: search=yes,quantum-use=maybe\n")

        assert signals.search is True

    def test_malformed_input_does_not_raise(self) -> None:
        assert parse_content_signals("Content-Signal: =,=,,").search is None
        assert parse_content_signals("").search is None


class TestAiInputPermission:
    def test_an_explicit_refusal_is_honoured(self) -> None:
        """This is the one that binds us.

        Stage 6 sends listing data to a language model to explain price
        differences. A site that says no to ai-input must be excluded from
        that prompt.
        """
        signals = parse_content_signals("Content-Signal: search=yes,ai-input=no\n")

        assert signals.allows_ai_input is False

    def test_an_explicit_grant_is_honoured(self) -> None:
        signals = parse_content_signals("Content-Signal: ai-input=yes\n")

        assert signals.allows_ai_input is True

    def test_silence_permits(self) -> None:
        """Neither granted nor restricted, so no restriction to honour. Any
        other reading would have us refuse the great majority of sites, which
        publish no signal at all."""
        assert ContentSignals().allows_ai_input is True

    def test_refusing_training_does_not_refuse_input(self) -> None:
        """The distinction the whole mechanism exists for.

        'ai-train=no' forbids training a model on the content. It says nothing
        about reading the content to answer a question now, which is what this
        pipeline does and is why the two signals are separate.
        """
        signals = parse_content_signals("Content-Signal: ai-train=no\n")

        assert signals.ai_train is False
        assert signals.allows_ai_input is True


class TestAttribution:
    def test_reference_use_requires_linking_back(self) -> None:
        """'use=reference' is already how every listing is rendered -- the
        comparison links out to the seller rather than reproducing the page."""
        signals = parse_content_signals(REAL_ROBOTS)

        assert signals.requires_attribution is True

    def test_silence_does_not_require_attribution(self) -> None:
        assert ContentSignals().requires_attribution is False
