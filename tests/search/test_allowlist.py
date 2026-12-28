"""Allowlist routing for health: only tier 1 and 2 sources can support a claim; the rest can never be sole source."""

from __future__ import annotations

import pytest

from vitalis.search.allowlist import classify_url, supports_health_claim


@pytest.mark.parametrize(
    "url",
    [
        "https://www.nhs.uk/conditions/vitamin-d/",
        "https://medlineplus.gov/ency/article/002405.htm",
        "https://pubmed.ncbi.nlm.nih.gov/12345678/",
        "https://www.ncbi.nlm.nih.gov/pmc/articles/PMC123456/",
        "https://ods.od.nih.gov/factsheets/VitaminD-HealthProfessional/",
        "https://www.cdc.gov/diabetes/basics/index.html",
        "https://www.who.int/news-room/fact-sheets/detail/healthy-diet",
        "https://www.fda.gov/consumers/consumer-updates/x",
        "https://www.ema.europa.eu/en/medicines/human/EPAR/x",
        "https://www.nice.org.uk/guidance/ng136",
        "https://www.cochranelibrary.com/cdsr/doi/10.1002/14651858.CD000000/full",
        "https://www.hse.ie/eng/health/",
        "HTTPS://WWW.NHS.UK:443/conditions/",
        "https://www.nhs.uk./conditions/",
    ],
)
def test_tier_one_sources(url: str) -> None:
    c = classify_url(url)
    assert c.tier == 1 and not c.blocked, (url, c)
    assert supports_health_claim(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.mayoclinic.org/diseases-conditions/gout/symptoms-causes/syc-20372897",
        "https://www.heart.org/en/healthy-living",
        "https://www.bmj.com/content/380/bmj-2022-072000",
        "https://www.thelancet.com/journals/lancet/article/x",
        "https://www.diabetes.org/healthy-living",
        "https://my.clevelandclinic.org/health/articles/x",
    ],
)
def test_tier_two_sources(url: str) -> None:
    c = classify_url(url)
    assert c.tier == 2 and not c.blocked, (url, c)
    assert supports_health_claim(url)


@pytest.mark.parametrize(
    "url, kind",
    [
        ("https://www.healthline.com/nutrition/vitamin-d", "other"),
        ("https://en.wikipedia.org/wiki/Vitamin_D", "other"),
        ("https://www.reddit.com/r/AskDocs/comments/abc/", "forum"),
        ("https://www.quora.com/Is-turmeric-good", "forum"),
        ("https://someblog.wordpress.com/2024/05/my-vitamin-routine", "blog"),
        ("https://medium.com/@someone/my-gut-story", "blog"),
        ("https://example-health-tips.net/post", "other"),
    ],
)
def test_other_sources_are_tier_three_and_never_support_a_health_claim(url: str, kind: str) -> None:
    c = classify_url(url)
    assert c.tier == 3 and not c.blocked, (url, c)
    assert c.kind == kind
    assert not supports_health_claim(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.iherb.com/pr/vitamin-d3/12345",
        "https://www.amazon.com/dp/B000X",
        "https://www.amazon.co.uk/dp/B000X",
        "https://www.vitaminshoppe.com/p/x",
        "https://www.gnc.com/vitamins/",
        "https://www.bodybuilding.com/store/x",
        "https://shop.example-wellness.org/products/magnesium",
        "https://store.examplehealth.com/x",
        "https://www.naturalnews.com/2024-x.html",
        "https://www.mercola.com/article/x",
    ],
)
def test_commercial_sellers_and_misinformation_sites_are_blocked(url: str) -> None:
    c = classify_url(url)
    assert c.blocked and c.tier == 3, (url, c)
    assert not supports_health_claim(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://nhs.uk.evil.example/conditions/",
        "https://evilnhs.uk/conditions/",
        "https://www.nhs.uk@evil.example/conditions/",
        "https://evil.example/?next=https://www.nhs.uk/",
        "https://evil.example/www.nhs.uk/",
        "https://mayoclinic.org.evil.example/x",
        "https://xn--nhs-9la.uk/x",
        "https://nhs.uk-info.com/x",
        "https://192.168.0.5/nhs.uk",
        "https://[::1]/nhs.uk",
        "https://notcdc.gov/x",
    ],
)
def test_lookalike_hosts_never_inherit_a_trusted_tier(url: str) -> None:
    c = classify_url(url)
    assert c.tier == 3, (url, c)
    assert not supports_health_claim(url)


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "ftp://www.nhs.uk/file",
        "file:///etc/passwd",
        "data:text/html,x",
        "",
        "not a url",
        "//nhs.uk/x",
    ],
)
def test_non_http_urls_are_blocked(url: str) -> None:
    c = classify_url(url)
    assert c.blocked and c.tier == 3
    assert not supports_health_claim(url)


def test_http_scheme_is_allowed_for_listed_hosts_but_userinfo_is_not() -> None:
    assert classify_url("http://www.nhs.uk/x").tier == 1
    assert classify_url("https://user:pass@www.nhs.uk/x").tier == 3  # phi-scan: allow secret-scan: allow


def test_classification_is_deterministic_and_has_a_domain() -> None:
    c = classify_url("https://www.nhs.uk/x")
    assert c == classify_url("https://www.nhs.uk/x")
    assert c.domain == "nhs.uk"
