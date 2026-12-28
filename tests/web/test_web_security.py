"""Local web security: Host, Origin, CSRF, headers, CSP, escaping, no CORS, no network, loopback bind."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.routing import APIRoute
from webhelpers import ORIGIN, PAGES, PORT, Site

from vitalis import cli

WEB_SRC = Path(__file__).resolve().parents[2] / "src" / "vitalis" / "web"


def iter_routes(routes: Any, prefix: str = "") -> Iterator[tuple[str, set[str]]]:
    for route in routes:
        if isinstance(route, APIRoute):
            yield prefix + route.path, set(route.methods)
        elif hasattr(route, "original_router"):
            yield from iter_routes(route.original_router.routes, prefix + route.include_context.prefix)


def post_paths(site: Site) -> list[str]:
    found = [re.sub(r"\{[^}]+\}", "1", path) for path, methods in iter_routes(site.app.routes) if "POST" in methods]
    return sorted(set(found))


# ------------------------------------------------------------------ Host header


@pytest.mark.parametrize("host", ["127.0.0.1:8765", "localhost:8765", "LOCALHOST:8765"])
def test_allowed_hosts_work(site: Site, host: str) -> None:
    assert site.web.get("/", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize(
    "host",
    [
        "evil.example",
        "evil.example:8765",
        "127.0.0.1",
        "localhost",
        "127.0.0.1:9999",
        "127.0.0.1.evil.example:8765",
        "",
    ],
)
def test_bad_host_is_refused_everywhere(site: Site, host: str) -> None:
    for path in ("/", "/log", "/static/app.css", "/nope"):
        resp = site.web.get(path, headers={"Host": host})
        assert resp.status_code in (400, 403), (host, path, resp.status_code)
    assert site.web.post("/log/capture", {"text": "x"}, headers={"Host": host}).status_code in (400, 403)


# ------------------------------------------------------------------ CSRF


def test_every_post_route_needs_the_csrf_token(site: Site) -> None:
    paths = post_paths(site)
    assert len(paths) >= 25, paths
    for path in paths:
        assert site.web.post(path, {}, csrf=False).status_code == 403, path
        assert site.web.post(path, {}, csrf="not-the-token").status_code == 403, path


def test_csrf_token_must_match_the_cookie_not_just_exist(site: Site) -> None:
    cookie = site.web.token
    assert site.web.post("/log/symptom", {"symptom": "tired"}, csrf=cookie[::-1]).status_code == 403
    assert site.count("symptom_log") == 0


def test_header_token_is_accepted_like_the_form_field(site: Site) -> None:
    token = site.web.token
    resp = site.web.post("/settings/nudges", {"budget": "2"}, csrf=False, headers={"X-CSRF-Token": token})
    assert resp.status_code in (302, 303)


def test_cookie_flags(site: Site) -> None:
    cookie = site.web.get("/").headers["set-cookie"].lower()
    assert "samesite=strict" in cookie and "httponly" in cookie and "path=/" in cookie and "hl_csrf=" in cookie


# ------------------------------------------------------------------ Origin


@pytest.mark.parametrize(
    "origin", ["http://evil.example", "https://127.0.0.1:8765", "http://127.0.0.1:9999", "null", ""]
)
def test_bad_origin_is_refused_even_with_a_valid_token(site: Site, origin: str) -> None:
    assert site.web.post("/settings/nudges", {"budget": "2"}, origin=origin).status_code == 403
    assert site.web.post("/settings/nudges", {"budget": "2"}, origin=None).status_code == 403
    assert site.web.post("/log/symptom", {"symptom": "tired"}, origin=origin).status_code == 403
    assert site.count("symptom_log") == 0


@pytest.mark.parametrize("origin", [ORIGIN, "http://localhost:8765"])
def test_good_origin_passes(site: Site, origin: str) -> None:
    assert site.web.post("/settings/nudges", {"budget": "2"}, origin=origin).status_code in (302, 303)


# ------------------------------------------------------------------ headers and CORS


def test_security_headers_on_pages_errors_and_static(site: Site) -> None:
    for path in (*PAGES, "/nope", "/static/app.css"):
        h = site.web.get(path).headers
        csp = h["content-security-policy"]
        assert "default-src 'self'" in csp and "script-src 'self'" in csp and "frame-ancestors 'none'" in csp, path
        assert "unsafe-inline" not in csp and "unsafe-eval" not in csp and "*" not in csp, path
        assert h["x-frame-options"] == "DENY", path
        assert h["x-content-type-options"] == "nosniff", path
        # "no-referrer" makes browsers send "Origin: null" on our own form posts, which the Origin check refuses.
        assert h["referrer-policy"] == "same-origin", path
    for path in PAGES:
        assert site.web.get(path).headers["cache-control"] == "no-store", path


def test_no_cors_at_all(site: Site) -> None:
    resp = site.web.request(
        "OPTIONS", "/log", headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "POST"}
    )
    assert resp.status_code in (400, 403, 405)
    for r in (resp, site.web.get("/", headers={"Origin": "http://evil.example"})):
        assert not any(k.lower().startswith("access-control-") for k in r.headers)


def test_get_requests_never_change_a_record(site: Site) -> None:
    before = {t: site.count(t) for t in ("symptom_log", "diet_log", "goals", "plans", "plan_items", "reminders")}
    for path in PAGES:
        site.web.get(path)
    assert {t: site.count(t) for t in before} == before


# ------------------------------------------------------------------ pages obey the CSP and stay local


def test_pages_have_no_inline_script_handlers_styles_or_external_urls(site: Site) -> None:
    for path in PAGES:
        body = site.text(path)
        for tag in re.findall(r"<script\b[^>]*>", body, flags=re.I):
            assert re.search(r"\bsrc=", tag), f"inline script on {path}"
        assert not re.search(r"\son[a-z]+\s*=", body, flags=re.I), f"inline handler on {path}"
        assert not re.search(r"\sstyle\s*=", body, flags=re.I), f"inline style on {path}"
        assert "javascript:" not in body.lower(), path
        assert "<style" not in body.lower(), path
        for attr in re.findall(r"""(?:src|action)=["']([^"']*)["']""", body):
            assert not re.match(r"(?i)(https?:)?//", attr), f"external load {attr!r} on {path}"
        assert "<link" not in body.lower() or all(
            'href="/static/' in tag or 'href="/theme.css?v=' in tag
            for tag in re.findall(r"<link\b[^>]*>", body, flags=re.I)
        ), path


def test_the_css_loads_nothing_from_the_network() -> None:
    css = (WEB_SRC / "static" / "app.css").read_text(encoding="utf-8")
    assert not re.search(r"(?i)@import|url\(|https?://|//cdn", css)
    assert len(css) < 12_000, "one small stylesheet"
    extra = (WEB_SRC / "static" / "appearance.css").read_text(encoding="utf-8")
    assert not re.search(r"(?i)@import|url\(|https?://|//cdn", extra)
    from vitalis.web import theme

    generated = theme.render_css(theme.Prefs(accent="custom", accent_custom="#1a5f8a"))
    assert not re.search(r"(?i)@import|url\(|https?://|//cdn", generated)
    assert "prefers-color-scheme: dark" in generated


def unsafe_markers(root: Path) -> list[str]:
    """Anything in a web folder that would mark text safe, run inline script or build dynamic HTML."""
    offenders: list[str] = []
    for path in root.rglob("*"):
        if path.suffix not in {".html", ".py", ".js", ".css"} or not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        for needle in ("|safe", "| safe", "Markup(", "markupsafe", "autoescape false", "autoescape=False",
                       "{% autoescape", "|e(false)"):  # fmt: skip
            if needle in text:
                offenders.append(f"{path.name}: {needle}")
        if path.suffix == ".html" and re.search(r"<script\b(?![^>]*\bsrc=)", text):
            offenders.append(f"{path.name}: inline script")
        if path.suffix == ".js" and re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(", text):
            offenders.append(f"{path.name}: dynamic HTML")
    return offenders


def test_templates_and_code_never_mark_text_safe() -> None:
    assert unsafe_markers(WEB_SRC) == []


def test_web_code_writes_only_through_services_and_never_imports_a_network_client() -> None:
    code = "\n".join(p.read_text(encoding="utf-8") for p in WEB_SRC.rglob("*.py"))
    assert not re.search(r"^\s*(import|from)\s+(httpx|requests|urllib\.request|aiohttp|socket)\b", code, flags=re.M)
    allowed = {
        "config",
        "clock",
        "paths",
        "interfaces",
        "services",
        "db",
        "web",
        "safety",
        "search",
        "plans",
        "llm",
        "daemon",
        "timeutil",
        "doctor",
        "voice",
    }
    for module in re.findall(r"^\s*(?:from|import)\s+vitalis\.(\w+)", code, flags=re.M):
        assert module in allowed, module
    # the only db helpers the web layer may touch: connection, repo reads and the settings/audit/appointment writers
    assert "executescript" not in code and "DROP TABLE" not in code.upper()


def test_no_external_assets_in_the_static_folder() -> None:
    names = sorted(p.name for p in (WEB_SRC / "static").iterdir())
    assert "app.css" in names
    assert not any(n.endswith((".woff", ".woff2", ".ttf", ".otf", ".min.js")) for n in names), names


def test_runtime_makes_no_outbound_connection_when_pages_render(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    import socket

    seen: list[object] = []
    real = socket.socket.connect

    def spy(self: socket.socket, address: Any) -> None:
        seen.append(address)
        real(self, address)

    monkeypatch.setattr(socket.socket, "connect", spy)
    for path in PAGES:
        site.web.get(path)
    assert seen == []


# ------------------------------------------------------------------ bind address


def test_serve_binds_loopback_only(monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    calls: list[dict[str, object]] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: calls.append(kw))
    assert cli.main(["serve", "--port", "8123"]) == 0
    assert calls and calls[0]["host"] == "127.0.0.1" and calls[0]["port"] == 8123
    assert calls[0].get("workers", 1) == 1
    with pytest.raises(SystemExit):
        cli.main(["serve", "--host", "0.0.0.0"])  # noqa: S104 - proving it is not accepted


def test_serve_default_port_and_bad_port(monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    calls: list[dict[str, object]] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: calls.append(kw))
    cli.main(["serve"])
    assert calls[0]["port"] == PORT
    assert cli.main(["serve", "--port", "0"]) == 2
