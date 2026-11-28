from vitalis.safety import _engine as e


def toks(text: str) -> list[str]:
    return text.split()


def test_ordered_pattern_respects_gap_and_order() -> None:
    p = e.compile_pattern({"seq": "elephant on|sitting chest", "gap": 2})
    assert p.find(toks("an elephant on my chest")) == [(1, 5)]
    assert p.find(toks("chest elephant on")) == []
    assert p.find(toks("elephant on a very big heavy chest")) == []  # four tokens skipped: over the gap
    assert e.compile_pattern("a b").find(toks("a b a x x b")) == [(0, 2), (2, 6)]


def test_unordered_pattern_needs_distinct_tokens_inside_the_window() -> None:
    p = e.compile_pattern({"all": ["face", "droop*"], "window": 3})
    assert p.find(toks("droopy face")) == [(0, 2)]
    assert p.find(toks("face a b droopy")) == []
    same = e.compile_pattern({"all": ["pain", "pain|ache"], "window": 4})
    assert same.find(toks("pain")) == []  # one token cannot fill two slots
    assert same.find(toks("pain ache")) == [(0, 2)]
    assert e.compile_pattern({"all": ["x", "y"]}).find(toks("x z")) == []


def test_prefix_exact_and_list_expansion() -> None:
    p = e.compile_pattern({"all": ["@meds", "now"], "window": 2}, {"meds": ["pill", "statin*"]})
    assert p.find(toks("pill now")) == [(0, 2)]
    assert p.find(toks("statins now")) == [(0, 2)]
    assert p.find(toks("pills now")) == []


def test_fuzzy_matching_distance_and_first_letter() -> None:
    slot = e.parse_slot("pressure|breathe|slurred|attack")
    assert slot.matches("presure")  # 1 deletion
    assert slot.matches("brethe")
    assert slot.matches("slured")
    assert slot.matches("atack")
    assert not slot.matches("pressurizes")  # too far
    assert not slot.matches("ressure")  # first letter differs
    assert not slot.matches("brea")  # short tokens are exact-only
    assert e.parse_slot("pain").matches("pian")  # the short critical words allow one edit
    assert not e.parse_slot("jaws").matches("jaes")  # other 4-letter words stay exact-only
    assert not e.parse_slot("pain").matches("pxxn")  # but only one edit
    nine = e.parse_slot("anaphylaxis")
    assert nine.matches("anaphylaxsis")  # 2 edits allowed for 9+ letters
    assert not nine.matches("anaphylaxxxxs")


def test_never_fuzzy_words_do_not_match_fuzzily() -> None:
    assert "heard" in e.never_fuzzy()
    assert not e.parse_slot("heart").matches("heard")
    assert e.parse_slot("heart").matches("heart")


def test_rule_exclusions_veto_overlapping_hits_only() -> None:
    rule = e.compile_rule(
        {"id": "r", "version": 1, "source_url": "x", "patterns": ["stroke"], "exclude": ["stroke of"]},
    )
    assert rule.find(toks("a stroke of luck")) == []
    assert rule.find(toks("a stroke of luck and a stroke")) == [(6, 7)]
    assert rule.find(toks("stroke")) == [(0, 1)]


def test_scan_reports_sentence_index() -> None:
    from vitalis.safety.normalize import prepare

    rule = e.compile_rule({"id": "r", "version": 1, "source_url": "x", "patterns": ["pain"]})
    found = e.scan([rule], prepare("fine. pain here. more pain"))
    assert [(r.id, i, span) for r, i, span in found] == [("r", 1, (0, 1)), ("r", 2, (1, 2))]


def test_many_candidates_do_not_hide_a_late_match() -> None:
    p = e.compile_pattern({"all": ["a", "b", "c"], "window": 3})
    assert p.find(["a"] * 500 + ["b", "c"]) == [(499, 502)]
    assert p.find(["a"] * 500) == []


def test_missing_never_fuzzy_file_means_an_empty_list(tmp_path: object, monkeypatch: object) -> None:
    import pytest

    mp = monkeypatch
    assert isinstance(mp, pytest.MonkeyPatch)
    mp.setattr(e, "DATA_DIR", tmp_path)
    e.never_fuzzy.cache_clear()
    try:
        assert e.never_fuzzy() == frozenset()
    finally:
        mp.undo()
        e.never_fuzzy.cache_clear()
    assert "heard" in e.never_fuzzy()
