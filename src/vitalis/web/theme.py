"""Appearance: design tokens, the contrast check, the saved preferences and the generated `/theme.css`.

Boring, standard defaults. The colour palettes live here (one place) so a test can check every text and background
pair against the WCAG contrast ratio. The page itself only uses CSS variables. Preferences are stored in the app's own
`settings` table (key `ui_prefs`), never in the browser, and the page applies them with `data-*` attributes on <html>,
so it needs no script and no inline style (the CSP forbids both).
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import asdict, dataclass, field
from typing import Any

__all__ = [
    "ACCENT_PRESETS",
    "CARDS",
    "DENSITIES",
    "MOTIONS",
    "PALETTES",
    "TEXT_SIZES",
    "THEMES",
    "Prefs",
    "accent_for",
    "contrast",
    "load_prefs",
    "parse_accent",
    "render_css",
    "save_prefs",
]

PREFS_KEY = "ui_prefs"
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
MIN_TEXT = 4.5  # WCAG AA, body text
MIN_HC = 7.0  # WCAG AAA, used for the high contrast theme

THEMES = (("auto", "Match my system"), ("light", "Light"), ("dark", "Dark"), ("contrast", "High contrast"))
DENSITIES = (("comfortable", "Comfortable"), ("compact", "Compact"))
TEXT_SIZES = (("small", "Small"), ("medium", "Medium"), ("large", "Large"))
MOTIONS = (("system", "Follow my system"), ("reduce", "Reduce motion"))
ACCENT_PRESETS = (
    ("blue", "Blue", "#1a5f8a"),
    ("teal", "Teal", "#0f6b5c"),
    ("green", "Green", "#2f6b2f"),
    ("purple", "Purple", "#6b3fa0"),
    ("rose", "Rose", "#a3305a"),
    ("brown", "Brown", "#8a4b0f"),
)
CARDS = (
    ("daily", "Daily actions"),
    ("log", "Log today"),
    ("reminders", "Next reminders"),
    ("quiet", "Quiet hours and nudges"),
)

_LIGHT = {
    "bg": "#fbfbf8", "fg": "#1d1d1b", "muted": "#55554f", "line": "#8a8a80", "card": "#ffffff",
    "note-bg": "#fff3d6", "care-bg": "#e8f1f7", "alert-bg": "#fde8e8", "alert-fg": "#7a1010", "focus": "#b35c00",
}  # fmt: skip
_DARK = {
    "bg": "#17181a", "fg": "#ececea", "muted": "#b0b0a8", "line": "#6a6c70", "card": "#1f2023",
    "note-bg": "#3a3320", "care-bg": "#1d2a34", "alert-bg": "#3b1f1f", "alert-fg": "#ffd0d0", "focus": "#ffb454",
}  # fmt: skip
_CONTRAST = {
    "bg": "#000000", "fg": "#ffffff", "muted": "#ffffff", "line": "#ffffff", "card": "#000000",
    "note-bg": "#000000", "care-bg": "#000000", "alert-bg": "#7a0000", "alert-fg": "#ffffff", "focus": "#00ffff",
}  # fmt: skip
PALETTES: dict[str, dict[str, str]] = {"light": _LIGHT, "dark": _DARK, "contrast": _CONTRAST}
_HC_ACCENT = "#ffff00"
SURFACES = ("bg", "card", "care-bg", "note-bg")


def _channel(value: int) -> float:
    c = value / 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hex_colour: str) -> float:
    r, g, b = (int(hex_colour[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def contrast(a: str, b: str) -> float:
    """WCAG relative contrast ratio between two #rrggbb colours (1 to 21)."""
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _mix(hex_colour: str, other: str, amount: float) -> str:
    out = "#"
    for i in (1, 3, 5):
        a, b = int(hex_colour[i : i + 2], 16), int(other[i : i + 2], 16)
        out += f"{round(a + (b - a) * amount):02x}"
    return out


def _worst(colour: str, palette: dict[str, str]) -> float:
    return min(contrast(colour, palette[s]) for s in SURFACES)


def accent_for(theme: str, accent_hex: str) -> tuple[str, str]:
    """(accent, text colour on the accent) for one concrete theme. Dark themes lighten the chosen colour until it is
    readable as link text; the high contrast theme always uses its own accent."""
    if theme == "contrast":
        return _HC_ACCENT, "#000000"
    colour = accent_hex.lower()
    palette = PALETTES[theme]
    step = 0.0
    while _worst(colour, palette) < MIN_TEXT and step < 1.0:
        step += 0.05
        colour = _mix(accent_hex.lower(), "#ffffff" if theme == "dark" else "#000000", step)
    on = "#ffffff" if contrast("#ffffff", colour) >= contrast("#101214", colour) else "#101214"
    return colour, on


def parse_accent(value: str, custom: str) -> str:
    """The accent as #rrggbb from a preset name or a custom hex. Raises ValueError with a plain message."""
    for name, _label, hex_colour in ACCENT_PRESETS:
        if value == name:
            return hex_colour
    if value != "custom":
        raise ValueError("Accent colour: choose one of the listed colours or Custom.")
    custom = custom.strip()
    if not HEX.match(custom):
        raise ValueError("Custom accent colour: use six hexadecimal digits with a leading #, for example #1a5f8a.")
    ratio = _worst(custom.lower(), _LIGHT)
    if ratio < MIN_TEXT:
        raise ValueError(
            f"Custom accent colour: {custom} is too light to read on a light page "
            f"(contrast {ratio:.1f}:1, at least {MIN_TEXT}:1 is needed). Pick a darker colour or a preset."
        )
    return custom.lower()


@dataclass
class Prefs:
    theme: str = "auto"
    accent: str = "blue"  # a preset name, or "custom"
    accent_custom: str = "#1a5f8a"
    density: str = "comfortable"
    text: str = "medium"
    motion: str = "system"
    shortcuts: bool = False
    cards: list[dict[str, Any]] = field(default_factory=lambda: [{"id": c, "show": True} for c, _ in CARDS])

    def accent_hex(self) -> str:
        try:
            return parse_accent(self.accent, self.accent_custom)
        except ValueError:
            return ACCENT_PRESETS[0][2]

    def card_order(self) -> list[tuple[str, str, bool]]:
        names = dict(CARDS)
        return [(c["id"], names[c["id"]], bool(c["show"])) for c in self.cards]

    def shown_cards(self) -> list[str]:
        return [c["id"] for c in self.cards if c["show"]]


def _clean_cards(raw: Any) -> list[dict[str, Any]]:
    """The saved order, with unknown ids dropped and missing cards added at the end (shown)."""
    known = {c for c, _ in CARDS}
    seen: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and item.get("id") in known and all(item["id"] != s["id"] for s in seen):
                seen.append({"id": item["id"], "show": item.get("show") is not False})
    seen.extend({"id": c, "show": True} for c, _ in CARDS if all(c != s["id"] for s in seen))
    return seen


def normalise(raw: Any) -> Prefs:
    """Prefs from stored JSON. Anything invalid falls back to the default for that one field."""
    p = Prefs()
    if not isinstance(raw, dict):
        return p
    if raw.get("theme") in dict(THEMES):
        p.theme = raw["theme"]
    if raw.get("density") in dict(DENSITIES):
        p.density = raw["density"]
    if raw.get("text") in dict(TEXT_SIZES):
        p.text = raw["text"]
    if raw.get("motion") in dict(MOTIONS):
        p.motion = raw["motion"]
    p.shortcuts = raw.get("shortcuts") is True
    custom = raw.get("accent_custom")
    if isinstance(custom, str) and HEX.match(custom):
        p.accent_custom = custom.lower()
    if raw.get("accent") in {n for n, _l, _h in ACCENT_PRESETS} | {"custom"}:
        try:
            parse_accent(raw["accent"], p.accent_custom)
            p.accent = raw["accent"]
        except ValueError:
            pass
    p.cards = _clean_cards(raw.get("cards"))
    return p


def load_prefs(db: sqlite3.Connection) -> Prefs:
    row = db.execute("SELECT value_json FROM settings WHERE key=?", (PREFS_KEY,)).fetchone()
    if row is None:
        return Prefs()
    try:
        return normalise(json.loads(row["value_json"]))
    except ValueError:
        return Prefs()


def to_json(prefs: Prefs) -> dict[str, Any]:
    return asdict(prefs)


def save_prefs(db: sqlite3.Connection, now_utc: int, prefs: Prefs) -> None:
    from vitalis.db import repo
    from vitalis.db.connection import write_tx

    with write_tx(db):
        repo.set_setting(db, PREFS_KEY, to_json(prefs), now_utc)
        repo.write_audit(
            db, now_utc, table_name="settings", row_id=0, action="update", actor="user", diff={"key": PREFS_KEY}
        )


def _block(selector: str, tokens: dict[str, str], accent: tuple[str, str], scheme: str) -> str:
    lines = [f"  --{name}: {value};" for name, value in tokens.items()]
    lines += [
        f"  --accent: {accent[0]};",
        f"  --accent-text: {accent[0]};",  # the accent is already adjusted to read as text on every surface
        f"  --accent-fg: {accent[1]};",
        f"  color-scheme: {scheme};",
    ]
    # `:root` raises the specificity above suite-tokens.css (`:root[data-theme=...]`), so the saved choice wins.
    return f"{selector}:root {{\n" + "\n".join(lines) + "\n}\n"


def render_css(prefs: Prefs) -> str:
    """The per-person stylesheet: every theme's tokens, with the chosen accent adjusted to stay readable in each."""
    chosen = prefs.accent_hex()
    light, dark, hc = accent_for("light", chosen), accent_for("dark", chosen), accent_for("contrast", chosen)
    out = ["/* generated from the saved Appearance settings; see docs/CUSTOMISING.md */\n"]
    out.append(_block('html[data-theme="light"]', _LIGHT, light, "light"))
    out.append(_block('html[data-theme="dark"]', _DARK, dark, "dark"))
    out.append(_block('html[data-theme="contrast"]', _CONTRAST, hc, "dark"))
    out.append(_block('html[data-theme="auto"]', _LIGHT, light, "light"))
    out.append(
        "@media (prefers-color-scheme: dark) {\n" + _block('html[data-theme="auto"]', _DARK, dark, "dark") + "}\n"
    )
    return "".join(out)


def etag(css: str) -> str:
    return '"' + hashlib.sha256(css.encode()).hexdigest()[:16] + '"'
