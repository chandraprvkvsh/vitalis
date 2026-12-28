"""H11 (E): the output lint keeps rejecting a refuting source sentence that contains a quackery word. Pinned on purpose.

Why the reject stays: the lint is a sentence-level regex (`lint_field(text, kind, user_input=None)`); it has no
claim, no source and no verdict about whether a claim refutes. The sentence "... do not treat cancer ..." and the
sentence "... treat cancer naturally" differ only by a negation word, and a negation word is the cheapest thing for a
persuasive source (or an injected quote) to fake. The Ask service lints every final point a second time
(`search/answer.py`, out of scope for this change), without the claim, so an exemption added only inside
`llm/validate.py` would be undone there. The failure is closed and visible: the answer says no reliable source was
found. A narrow, claim-aware exemption (only for a verified tier-1 claim whose polarity is `refutes`, applied in both
places) needs a polarity field on `Claim`, which does not exist; see docs/SAFETY.md section 9.
"""

from __future__ import annotations

import pytest

from vitalis.safety import lint_field

REFUTING = [
    "Apricot kernels do not treat cancer, and they can cause cyanide poisoning.",
    "There is no evidence that apricot kernels cure cancer.",
    "Studies show detox teas do not cleanse the body.",
]
PASSING = [
    "Studies have not shown that apricot kernels help people with cancer.",
    "Apricot kernels contain amygdalin, which the body turns into cyanide.",
]


@pytest.mark.parametrize("text", REFUTING)
def test_a_refuting_sentence_with_a_quackery_word_is_still_replaced(text: str) -> None:
    result = lint_field(text, "ask")
    assert not result.ok and any(h.family == "certainty" for h in result.hits)


@pytest.mark.parametrize("text", PASSING)
def test_the_same_refutation_worded_without_the_trigger_word_passes(text: str) -> None:
    assert lint_field(text, "ask").ok


def test_a_negation_word_alone_never_exempts_a_claim() -> None:
    assert not lint_field("Apricot kernels do not fail to treat cancer.", "ask").ok
    assert not lint_field("Not a miracle cure? Actually it is, it cures cancer.", "ask").ok


def test_only_an_exact_span_of_the_users_own_words_is_exempt() -> None:
    quoted = "do apricot kernels cure cancer"
    assert lint_field(quoted, "ask", user_input="my question: do apricot kernels cure cancer").exempt
    assert not lint_field(quoted + " yes", "ask", user_input="my question: do apricot kernels cure cancer").ok
