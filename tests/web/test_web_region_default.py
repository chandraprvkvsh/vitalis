"""Until a region is saved on the Profile page, `[profile] region` of config.toml picks the numbers shown."""

from __future__ import annotations

from pathlib import Path

from webhelpers import Site

CRISIS = "I have been thinking about ending my life."


def _configure(site: Site, region: str) -> None:
    path: Path = site.app.state.ctx.config_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'[profile]\nregion = "{region}"\n', encoding="utf-8")


def _no_profile(site: Site) -> None:
    site.db.execute("DELETE FROM profile")
    site.db.commit()


def test_config_region_is_used_before_a_profile_exists(site: Site) -> None:
    _no_profile(site)
    _configure(site, "IN")
    body = site.web.post("/log/capture", {"text": CRISIS}).text
    assert "14416" in body and "988" not in body and "911" not in body
    assert 'value="IN" selected' in site.web.get("/profile").text


def test_a_saved_profile_region_wins(site: Site) -> None:
    _configure(site, "IN")  # the seeded profile says UK
    body = site.web.post("/log/capture", {"text": CRISIS}).text
    assert "116 123" in body and "14416" not in body
