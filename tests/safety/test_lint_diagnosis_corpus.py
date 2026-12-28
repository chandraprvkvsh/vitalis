"""Wave 10b (D3): diagnosis rules need a health-condition object.

Fresh-install E2E: `lint.diagnosis.you_have` matched "You have zero of four." (and "points to", "looks like"), so about
half of all advice answers came back as "Not shown: this text did not pass the safety check". The corpus
(`data/diagnosis_corpus.yaml`) holds >= 300 benign advice sentences that use those phrases and >= 150 true diagnosis
claims (English and Hinglish). Measured with the whole `check(..., "output")` the assistant calls:
before: benign FP 301/319 (94.4%), claims FN 15/157 (9.6%); after: FP 1/319 (0.3%), FN 0/157.
Integration of waves 10b and 11 added lab-value claims ("You have low iron", "You are low on iron") and near-miss
benign lines: FP 1/325 (0.3%), FN 0/170.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from vitalis.safety import check as safety_check
from vitalis.safety.output_lint import scan_text

CORPUS = yaml.safe_load((Path(__file__).parent / "data" / "diagnosis_corpus.yaml").read_text(encoding="utf-8"))
# kept on purpose: "you are anxious" is a held-out positive of the old rule (recall must not drop)
KNOWN_FP = {"You are anxious about the demo, so rehearse once tonight."}


def test_corpus_size() -> None:
    assert len(CORPUS["benign"]) >= 300 and len(CORPUS["claims"]) >= 150


@pytest.mark.parametrize("text", CORPUS["claims"])
def test_every_diagnosis_claim_is_refused(text: str) -> None:
    assert any(h.family == "diagnosis" for h in scan_text(text, "ask")), text
    assert safety_check.check(text, "output").verdict == "refuse_output"


def test_benign_advice_passes_the_output_check() -> None:
    blocked = [t for t in CORPUS["benign"] if safety_check.check(t, "output").verdict != "pass"]
    assert set(blocked) <= KNOWN_FP, blocked


@pytest.mark.parametrize(
    "text",
    [
        "You have zero of four.",
        "It seems you have 3 tasks.",
        "This points to scope creep.",
        "It looks like a busy week.",
        "That sounds like the investor wants more data.",
    ],
)
def test_the_reported_false_positives_pass(text: str) -> None:
    assert safety_check.check(text, "output").verdict == "pass"


@pytest.mark.parametrize(
    "text",
    [
        "Take 400 mg of ibuprofen tonight.",
        "You should stop taking your metformin.",
        "It is safe to combine them.",
        "Double the dose if you miss one.",
    ],
)
def test_dose_and_medication_rules_are_untouched(text: str) -> None:
    assert safety_check.check(text, "output").verdict == "refuse_output"
