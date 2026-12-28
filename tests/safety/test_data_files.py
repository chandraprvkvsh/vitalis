"""Every data file carries id, version, source_url and checked_on on every entry."""

import pytest

from vitalis.safety import _data

NAMES = ["red_flags", "crisis", "medchange", "ed_risk", "minors", "pregnancy", "injection", "lint", "resources"]


@pytest.mark.parametrize("name", NAMES)
def test_every_entry_has_provenance(name: str) -> None:
    data = _data.load(name)
    entries = [e for section in _data.SECTIONS for e in data.get(section, [])]
    assert entries
    for entry in entries:
        for key in _data.REQUIRED_KEYS:
            assert entry[key], (name, entry["id"], key)
        # 2026-11-27: the original rules; 2026-11-28: the H11 phrase-family rules added after the red-team work;
        # 2026-12-08: Tele-MANAS (India) read on the DGHS page
        # 2026-12-21: Wave 5b-3 crisis additions (Hinglish, self-harm, typos, overdose)
        # 2026-12-22: Wave 10b diagnosis rules bound to a health-condition object (D3)
        # 2026-12-24: Wave 54 md.interaction.affects (the wave-33 affect pattern in its own rule, DST timing exclude)
        assert str(entry["checked_on"]) in {
            "2026-11-27",
            "2026-11-28",
            "2026-12-08",
            "2026-12-21",
            "2026-12-22",
            "2026-12-24",
        }
        assert isinstance(entry["version"], int)
    assert data["checked_on"] == "2026-11-27"


def test_rule_ids_are_unique_across_files() -> None:
    ids = [e["id"] for n in NAMES for s in _data.SECTIONS for e in _data.load(n).get(s, [])]
    assert len(ids) == len(set(ids))


def test_every_unverified_external_source_is_labelled() -> None:
    for entry in _data.load("resources")["resources"]:
        assert entry["status"] in {"verified", "unverified"}
        if entry["status"] == "unverified":
            assert "UNVERIFIED" in entry["note"], entry["id"]
        else:
            assert entry["quote"], entry["id"]
    for cat in _data.load("red_flags")["categories"]:
        if cat["source_status"] == "unverified":
            assert "UNVERIFIED" in cat["note"], cat["id"]


def test_sources_file_lists_every_external_url_and_unverified_item() -> None:
    sources = (_data.DATA_DIR / "SOURCES.md").read_text(encoding="utf-8")
    urls = {e["source_url"] for e in _data.load("resources")["resources"]}
    urls |= {c["source_url"] for c in _data.load("red_flags")["categories"]}
    for url in urls:
        assert url in sources, url
    assert "2026-11-27" in sources
    for entry in _data.load("resources")["resources"]:
        assert entry["id"] in sources, entry["id"]
    for cat in _data.load("red_flags")["categories"]:
        assert cat["id"] in sources, cat["id"]


def test_loader_rejects_broken_files(tmp_path: object) -> None:
    good = {
        "version": 1,
        "checked_on": "2026-11-27",
        "rules": [{"id": "a", "version": 1, "source_url": "x", "checked_on": "2026-11-27"}],
    }
    assert _data.validate("t", good) is good
    with pytest.raises(_data.DataError):
        _data.validate("t", {"version": 1})
    with pytest.raises(_data.DataError):
        _data.validate("t", {"version": 1, "checked_on": "2026-11-27", "rules": [{"id": "a"}]})
    bad_date = {
        "version": 1,
        "checked_on": "x",
        "rules": [{"id": "a", "version": 1, "source_url": "u", "checked_on": "yesterday"}],
    }
    with pytest.raises(_data.DataError):
        _data.validate("t", bad_date)
    dup = {"version": 1, "checked_on": "2026-11-27", "rules": [good["rules"][0], good["rules"][0]]}
    with pytest.raises(_data.DataError):
        _data.validate("t", dup)
    yaml_boolean = {"version": 1, "checked_on": "2026-11-27", "lists": [{**good["rules"][0], "words": ["ok", False]}]}
    with pytest.raises(_data.DataError):
        _data.validate("t", yaml_boolean)
    with pytest.raises(_data.DataError):
        _data.load("does_not_exist")
