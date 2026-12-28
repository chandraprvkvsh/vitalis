"""Every theme keeps body text at WCAG AA (4.5:1), the high contrast theme at AAA (7:1), for every accent."""

from __future__ import annotations

import random

import pytest

from vitalis.web import theme

TEXT_PAIRS = (
    ("fg", "bg"), ("fg", "card"), ("muted", "bg"), ("muted", "card"), ("fg", "care-bg"), ("fg", "note-bg"),
    ("alert-fg", "alert-bg"), ("muted", "care-bg"), ("muted", "note-bg"),
)  # fmt: skip


def test_contrast_function_known_values() -> None:
    assert theme.contrast("#000000", "#ffffff") == pytest.approx(21.0)
    assert theme.contrast("#777777", "#777777") == pytest.approx(1.0)
    assert theme.contrast("#767676", "#ffffff") == pytest.approx(4.54, abs=0.02)


@pytest.mark.parametrize("name", sorted(theme.PALETTES))
def test_palette_text_pairs_meet_the_minimum(name: str) -> None:
    palette = theme.PALETTES[name]
    need = theme.MIN_HC if name == "contrast" else theme.MIN_TEXT
    for fg, bg in TEXT_PAIRS:
        assert theme.contrast(palette[fg], palette[bg]) >= need, (name, fg, bg)
    assert theme.contrast(palette["focus"], palette["bg"]) >= 3.0, name
    assert theme.contrast(palette["line"], palette["bg"]) >= 3.0, name


@pytest.mark.parametrize("theme_name", sorted(theme.PALETTES))
@pytest.mark.parametrize("preset", [p[2] for p in theme.ACCENT_PRESETS])
def test_every_preset_is_readable_as_link_and_button_in_every_theme(theme_name: str, preset: str) -> None:
    accent, on = theme.accent_for(theme_name, preset)
    palette = theme.PALETTES[theme_name]
    need = theme.MIN_HC if theme_name == "contrast" else theme.MIN_TEXT
    for surface in theme.SURFACES:
        assert theme.contrast(accent, palette[surface]) >= need, (preset, surface)
    assert theme.contrast(on, accent) >= need


def test_any_custom_colour_that_is_accepted_is_readable_everywhere() -> None:
    rng = random.Random(7)  # noqa: S311 - test data only
    accepted = 0
    for _ in range(400):
        value = f"#{rng.randrange(0x1000000):06x}"
        try:
            chosen = theme.parse_accent("custom", value)
        except ValueError:
            continue
        accepted += 1
        for name in theme.PALETTES:
            accent, on = theme.accent_for(name, chosen)
            need = theme.MIN_HC if name == "contrast" else theme.MIN_TEXT
            for surface in theme.SURFACES:
                assert theme.contrast(accent, theme.PALETTES[name][surface]) >= need, (value, name, surface)
            assert theme.contrast(on, accent) >= need, (value, name)
    assert accepted > 50


@pytest.mark.parametrize("bad", ["", "blue", "#12345", "#1234567", "#gggggg", "1a5f8a", "#fff", "red;}"])
def test_custom_colour_must_be_a_full_hex_value(bad: str) -> None:
    with pytest.raises(ValueError, match="Custom accent colour"):
        theme.parse_accent("custom", bad)


@pytest.mark.parametrize("pale", ["#ffff00", "#ffffff", "#cccccc", "#aaddff"])
def test_too_light_colours_are_refused_with_a_plain_message(pale: str) -> None:
    with pytest.raises(ValueError, match="too light to read"):
        theme.parse_accent("custom", pale)


def test_generated_css_has_every_theme_and_no_foreign_text() -> None:
    css = theme.render_css(theme.Prefs(accent="custom", accent_custom="#1a5f8a"))
    for name in ("light", "dark", "contrast", "auto"):
        assert f'html[data-theme="{name}"]' in css
    assert "prefers-color-scheme: dark" in css and "url(" not in css and "@import" not in css
    assert theme.etag(css) == theme.etag(css)


def test_stored_garbage_falls_back_to_defaults() -> None:
    p = theme.normalise({"theme": "neon", "accent": "custom", "accent_custom": "#ffff00", "text": 5, "cards": "x"})
    assert p.theme == "auto" and p.accent == "blue" and p.text == "medium"
    assert [c["id"] for c in p.cards] == [c for c, _ in theme.CARDS]
