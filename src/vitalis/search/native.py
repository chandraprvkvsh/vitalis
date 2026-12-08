"""Built-in, opt-in SearxNG research with extractive, provenance-checked evidence.

Search snippets are discovery only. Claims are exact normalised paragraphs fetched
from allowlisted HTTPS sources. This verifies provenance, not clinical truth or
entailment of a generated paraphrase. The existing answer pipeline handles that
separately. No model, credentials, personal context, or shell enters this module.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import time
from collections.abc import Callable
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

from vitalis.llm.injection import scan_markers
from vitalis.search.adapter import RawClaim, ResearchReport, ResearchUnavailable
from vitalis.search.allowlist import classify_url

MAX_BYTES = 512_000
MAX_PAGES = 4
DEADLINE_SECONDS = 45
_STOP = frozenset({
    "does", "do", "how", "what", "is", "are", "a", "an", "the", "of", "and", "in",
    "to", "for", "with", "help", "can", "should",
})


class _Page(HTMLParser):
    """Only visible block text; scripts, navigation and forms are never evidence."""

    _HIDDEN = frozenset({"script", "style", "nav", "header", "footer", "form", "noscript", "svg"})
    _BLOCK = frozenset({"p", "li", "h1", "h2", "h3", "div", "section", "article", "br"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.hidden: list[str] = []
        self.in_title = False
        self.title: list[str] = []
        self.current: list[str] = []
        self.blocks: list[str] = []

    def _flush(self) -> None:
        text = " ".join(" ".join(self.current).split())
        if text:
            self.blocks.append(text)
        self.current.clear()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._HIDDEN:
            self.hidden.append(tag)
        if self.hidden:
            return
        if tag == "title":
            self.in_title = True
        if tag in self._BLOCK:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
            return
        if tag == "title":
            self.in_title = False
        if tag in self._BLOCK:
            self._flush()

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            (self.title if self.in_title else self.current).append(data)


def _resolve(host: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(str(row[4][0]) for row in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)))


def _terms(text: str) -> set[str]:
    return {word[:-1] if len(word) > 4 and word.endswith("s") else word
            for word in re.findall(r"[a-z0-9]+", text.lower()) if word not in _STOP}


def _source(url: str) -> httpx.URL:
    verdict = classify_url(url)
    parts = urlsplit(url)
    if (
        verdict.blocked or verdict.tier > 2 or parts.scheme != "https"
        or parts.username is not None or parts.password is not None
        or parts.port not in (None, 443) or parts.fragment
        or any(ord(c) < 33 for c in url) or "\\" in url
    ):
        raise ValueError("Unsafe source")
    return httpx.URL(url)


def _provider(url: str) -> str:
    parts = urlsplit(url)
    if (
        parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "::1")
        or parts.username is not None or parts.password is not None
        or parts.path not in ("", "/") or parts.query or parts.fragment
        or (parts.port is not None and not 1 <= parts.port <= 65535)
        or any(ord(c) < 33 for c in url) or "\\" in url
    ):
        raise ValueError("Search provider must be a loopback HTTP root")
    return str(httpx.URL(url)).rstrip("/")


def _body(response: httpx.Response, deadline: float) -> bytes:
    response.raise_for_status()
    if response.headers.get("content-encoding", "identity").lower() != "identity":
        raise ValueError("Compressed responses are not supported")
    chunks: list[bytes] = []
    size = 0
    for chunk in response.iter_bytes(chunk_size=8192):
        size += len(chunk)
        if size > MAX_BYTES or time.monotonic() >= deadline:
            raise ValueError("Response too large")
        chunks.append(chunk)
    return b"".join(chunks)


class NativeResearcher:
    """Sequential bounded search/fetch. Source DNS is checked once and pinned.

    HTTPX's SNI extension keeps certificate validation against the original host
    while the connection URL uses the already-validated public IP, preventing a
    second DNS lookup/rebinding. Each source gets its own client: no cookie or
    connection reuse between differently named sources sharing an IP.
    """

    def __init__(
        self, provider: str, *, transport: httpx.BaseTransport | None = None,
        resolve: Callable[[str], tuple[str, ...]] = _resolve,
    ) -> None:
        self.provider = _provider(provider)
        self._transport = transport
        self._resolve = resolve

    def _fetch(self, url: str, deadline: float) -> tuple[str, str]:
        for _ in range(3):
            target = _source(url)
            addresses = self._resolve(target.host)
            if not addresses or any(not ipaddress.ip_address(ip).is_global for ip in addresses):
                raise ValueError("Non-public source address")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError("Research deadline")
            pinned = target.copy_with(host=addresses[0])
            with httpx.Client(
                transport=self._transport, trust_env=False, follow_redirects=False,
                timeout=min(8.0, remaining),
                headers={"User-Agent": "VitalisResearch/1.0", "Accept-Encoding": "identity"},
            ) as client, client.stream(
                "GET", pinned, headers={"Host": target.host}, extensions={"sni_hostname": target.host},
            ) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    url = urljoin(url, response.headers.get("location", ""))
                    continue
                if "text/html" not in response.headers.get("content-type", "").lower():
                    raise ValueError("Source is not HTML")
                return url, _body(response, deadline).decode("utf-8", errors="replace")
        raise ValueError("Redirect limit")

    def research(self, query: str, *, health: bool = True) -> ResearchReport:
        """The caller must minimise and confirm the query before entering here."""
        if not isinstance(query, str) or not query.strip() or len(query) > 500 or scan_markers(query):
            raise ResearchUnavailable("Invalid public query")
        deadline = time.monotonic() + DEADLINE_SECONDS
        try:
            with httpx.Client(
                transport=self._transport, trust_env=False, follow_redirects=False, timeout=8,
                headers={"Accept-Encoding": "identity"},
            ) as client, client.stream(
                "GET", self.provider + "/search", params={"q": query, "format": "json"},
            ) as res:
                data = json.loads(_body(res, deadline))
            if not isinstance(data, dict) or not isinstance(data.get("results"), list):
                raise ValueError("Malformed search response")
        except (httpx.HTTPError, ValueError, OSError) as exc:
            raise ResearchUnavailable("Search unavailable") from exc
        tokens = _terms(query)
        claims: list[RawClaim] = []
        seen: set[str] = set()
        fetched: set[str] = set()
        unreadable = 0
        attempts = 0
        for result in data["results"][:300]:
            if attempts >= MAX_PAGES or len(claims) >= 8 or time.monotonic() >= deadline:
                break
            if not isinstance(result, dict) or not isinstance(result.get("url"), str):
                continue
            url = result["url"]
            try:
                _source(url)
            except (ValueError, httpx.InvalidURL):
                continue
            if url in seen:
                continue
            seen.add(url)
            attempts += 1
            try:
                final_url, html = self._fetch(url, deadline)
                if final_url in fetched:
                    continue
                fetched.add(final_url)
                page = _Page()
                page.feed(html)
                page._flush()
                title = " ".join(" ".join(page.title).split())[:300]
                if not title or scan_markers(title):
                    continue
                passages: list[tuple[int, str]] = []
                for quote in dict.fromkeys(page.blocks):
                    if not 50 <= len(quote) <= 1500 or scan_markers(quote):
                        continue
                    score = len(tokens.intersection(_terms(quote)))
                    if score < min(2, len(tokens)) or not score:
                        continue
                    passages.append((score, quote))
                passages.sort(key=lambda item: item[0], reverse=True)
                for _, quote in passages[:2]:
                    claims.append(RawClaim(
                        quote, quote, final_url, title, classify_url(final_url).tier, True, f"S{attempts}",
                    ))
                    if len(claims) >= 8:
                        break
            except (httpx.HTTPError, ValueError, OSError):
                unreadable += 1
        return ResearchReport("answered" if claims else "no_reliable_sources", tuple(claims), ("searxng",), unreadable)


def build_researcher() -> NativeResearcher | None:
    """Explicit opt-in only. A bad configuration fails closed without logging it."""
    provider = os.environ.get("VITALIS_SEARXNG_URL", "")
    if not provider:
        return None
    try:
        return NativeResearcher(provider)
    except (ValueError, httpx.InvalidURL):
        return None
