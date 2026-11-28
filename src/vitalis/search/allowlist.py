"""Allowlist routing for health claims.

Only a source in tier 1 (health services, regulators, national agencies, guideline bodies, PubMed, MedlinePlus,
Cochrane) or tier 2 (reputable medical organisations and journals) can support a claim. Anything else is tier 3:
blogs, forums, news and aggregator sites may be read but can never be the sole source. Commercial sellers and
misinformation sites are blocked outright. The list is `data/allowlist.v1.yaml`; it is curated by hand and is the
authority here, whatever tier another package assigns (the adapter takes the worse of the two).
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import yaml

__all__ = ["Classification", "allowlist_version", "classify_url", "supports_health_claim"]

DATA_FILE = Path(__file__).parent / "data" / "allowlist.v1.yaml"
Kind = Literal["official", "reputable", "forum", "blog", "shop", "other", "invalid"]


@dataclass(frozen=True)
class Classification:
    tier: int
    """1 or 2 for an allowlisted source, 3 for everything else (including blocked)."""
    blocked: bool
    kind: str
    domain: str
    """The matching allowlist entry for tier 1 and 2, otherwise the host without a leading `www.`."""


@dataclass(frozen=True)
class _Lists:
    version: int
    tier1: tuple[str, ...]
    tier2: tuple[str, ...]
    blocked_domains: tuple[str, ...]
    blocked_labels: frozenset[str]
    blocked_prefixes: frozenset[str]
    forum_domains: tuple[str, ...]
    forum_prefixes: frozenset[str]
    blog_domains: tuple[str, ...]
    blog_prefixes: frozenset[str]


def _strings(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v and v == v.lower().strip() for v in value):
        raise ValueError(f"allowlist: {where} must be a list of lowercase strings")
    return tuple(value)


@lru_cache(maxsize=1)
def _lists() -> _Lists:
    data = yaml.safe_load(DATA_FILE.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("version"), int):
        raise ValueError("allowlist: needs a numeric version")
    tier1 = _strings(data["tier1"]["domains"], "tier1.domains")
    tier2 = _strings(data["tier2"]["domains"], "tier2.domains")
    if set(tier1) & set(tier2):
        raise ValueError("allowlist: a domain cannot be in both tiers")
    blocked = data["blocked"]
    kinds = data["kinds"]
    return _Lists(
        int(data["version"]),
        tier1,
        tier2,
        _strings(blocked["domains"], "blocked.domains"),
        frozenset(_strings(blocked["labels"], "blocked.labels")),
        frozenset(_strings(blocked["host_prefixes"], "blocked.host_prefixes")),
        _strings(kinds["forum"]["domains"], "kinds.forum.domains"),
        frozenset(_strings(kinds["forum"]["host_prefixes"], "kinds.forum.host_prefixes")),
        _strings(kinds["blog"]["domains"], "kinds.blog.domains"),
        frozenset(_strings(kinds["blog"]["host_prefixes"], "kinds.blog.host_prefixes")),
    )


def allowlist_version() -> int:
    return _lists().version


def _host(url: str) -> str | None:
    """The lowercase ASCII host of an http(s) URL without credentials, or None when the URL is unusable."""
    if not isinstance(url, str) or not url.strip() or len(url) > 2048 or any(ord(c) < 33 for c in url.strip()):
        return None
    try:
        parts = urlsplit(url.strip())
        host = parts.hostname
        _ = parts.port  # raises ValueError for a bad port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not host:
        return None
    if parts.username is not None or parts.password is not None:
        return ""  # credentials in a URL are a classic disguise: usable as a URL, trusted as nothing
    host = host.lower().rstrip(".")
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    return host or None


def _under(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


def classify_url(url: str) -> Classification:
    """Tier, blocked flag and kind for a URL. Fail-closed: anything unparseable is blocked, tier 3."""
    lists = _lists()
    host = _host(url)
    if host is None:
        return Classification(3, True, "invalid", "")
    bare = host.removeprefix("www.")
    if host == "":
        return Classification(3, False, "other", "")
    if _is_ip(host):
        return Classification(3, False, "other", bare)
    labels = host.split(".")
    if (
        any(_under(host, d) for d in lists.blocked_domains)
        or labels[0] in lists.blocked_prefixes
        or any(label in lists.blocked_labels for label in labels[:-1])
    ):
        return Classification(3, True, "shop", bare)
    for domain in lists.tier1:
        if _under(host, domain):
            return Classification(1, False, "official", domain)
    for domain in lists.tier2:
        if _under(host, domain):
            return Classification(2, False, "reputable", domain)
    if labels[0] in lists.forum_prefixes or any(_under(host, d) for d in lists.forum_domains):
        return Classification(3, False, "forum", bare)
    if labels[0] in lists.blog_prefixes or any(_under(host, d) for d in lists.blog_domains):
        return Classification(3, False, "blog", bare)
    return Classification(3, False, "other", bare)


def supports_health_claim(url: str) -> bool:
    """True only for an allowlisted tier 1 or 2 source that is not blocked."""
    c = classify_url(url)
    return not c.blocked and c.tier in (1, 2)
