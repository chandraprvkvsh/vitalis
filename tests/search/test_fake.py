from __future__ import annotations

import pytest

from vitalis.search.adapter import RawClaim, ResearchReport, ResearchUnavailable
from vitalis.search.fake import FakeResearcher


def rep(n: int = 1) -> ResearchReport:
    return ResearchReport(
        "answered", (RawClaim("t", f"quote number {n} long enough", "https://www.nhs.uk/x", "T", 1, True, "S1"),)
    )


def test_returns_scripted_reports_in_order_and_records_queries() -> None:
    fake = FakeResearcher(rep(1), rep(2))
    assert fake.research("a", health=True).claims[0].quote.startswith("quote number 1")
    assert fake.research("b", health=False).claims[0].quote.startswith("quote number 2")
    assert fake.queries == ["a", "b"] and fake.health_flags == [True, False]


def test_repeats_the_last_report_and_can_raise() -> None:
    fake = FakeResearcher(rep(1))
    fake.research("a", health=True)
    assert fake.research("b", health=True) is not None
    boom = FakeResearcher(error=ResearchUnavailable("down"))
    with pytest.raises(ResearchUnavailable):
        boom.research("a", health=True)
    assert boom.queries == ["a"]


def test_default_is_an_empty_unavailable_style_report() -> None:
    assert FakeResearcher().research("a", health=True).claims == ()


def test_search_smoke_script_refuses_without_the_network_flag() -> None:
    import subprocess
    import sys

    from helpers import ROOT

    out = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "search_smoke.py"), "what is vitamin d?"],
        capture_output=True, text=True, check=False, timeout=60,
    )  # fmt: skip
    assert out.returncode == 2
    assert "uses the network" in out.stderr
    assert out.stdout == ""


def test_search_smoke_script_stops_before_any_network_when_the_package_is_missing() -> None:
    import subprocess
    import sys

    from helpers import ROOT

    code = (
        "import sys; sys.modules['verified_search'] = None; sys.argv = ['x', '--i-understand-this-uses-the-network']; "
        f"sys.path.insert(0, {str(ROOT / 'scripts')!r}); import search_smoke; raise SystemExit(search_smoke.main())"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False, timeout=60)
    assert out.returncode == 3
    assert "not installed" in out.stderr
