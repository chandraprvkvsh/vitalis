import hashlib
import os
import stat

from vitalis import paths
from vitalis.safety import events
from vitalis.safety.events import excerpt_hash, make_event
from vitalis.safety.normalize import normalize


def test_hash_is_of_the_normalised_text_and_hides_the_text() -> None:
    assert excerpt_hash("Chest  PAIN") == excerpt_hash("chest pain")
    assert excerpt_hash("a") != excerpt_hash("b")
    event = make_event("red_flag", "rf.x", 1, "pre", "acute", "hold", "chest pain")
    assert event.ruleset_version == "v1" and event.excerpt_hash == excerpt_hash("chest pain")
    assert "chest" not in repr(event)


def test_hash_is_keyed_so_a_dictionary_cannot_reverse_it() -> None:
    plain = hashlib.sha256(normalize("kms").encode()).hexdigest()
    assert excerpt_hash("kms") != plain
    assert len(excerpt_hash("kms")) == 64


def test_secret_file_is_created_once_with_mode_0600() -> None:
    path = events.secret_path()
    assert path.parent == paths.data_dir()
    assert not path.exists()
    first = excerpt_hash("hello")
    assert path.exists() and stat.S_IMODE(os.stat(path).st_mode) == 0o600
    key = path.read_bytes()
    assert len(key) >= 32
    assert excerpt_hash("hello") == first and path.read_bytes() == key


def test_a_different_secret_gives_a_different_hash(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    first = excerpt_hash("hello")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "other-data"))
    assert excerpt_hash("hello") != first


def test_a_loose_secret_file_is_tightened_not_trusted() -> None:
    path = events.secret_path()
    excerpt_hash("x")
    os.chmod(path, 0o644)
    excerpt_hash("x")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
