"""The speech model: pinned checksums, a configurable directory, offline flags, install without the network."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from vitalis import paths
from vitalis.voice import model_setup

EXPECTED = {
    "config.json": "f3bc3821e9fc76a27bae538e11ae5b677dcdd352b4600429ce7951d398569aeb",
    "model.bin": "2a166925539a16005f14ff328359f9b9adb9dc4fb631bb3b227526862e93e2ef",
    "tokenizer.json": "929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df",
    "vocabulary.txt": "ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf",
}


def tiny_manifest(root: Path) -> dict[str, tuple[str, int]]:
    out = {}
    for name, body in {"a.bin": b"alpha", "b.json": b"{}"}.items():
        (root / name).write_bytes(body)
        out[name] = (hashlib.sha256(body).hexdigest(), len(body))
    return out


def test_the_pins_match_the_published_revision() -> None:
    assert model_setup.PINNED_REPO == "Systran/faster-whisper-base.en"
    assert model_setup.PINNED_REVISION == "3d3d5dee26484f91867d81cb899cfcf72b96be6c"
    assert {k: v[0] for k, v in model_setup.PINNED_FILES.items()} == EXPECTED


def test_default_model_dir_is_in_the_app_data_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VITALIS_VOICE_MODEL_DIR", raising=False)
    assert model_setup.model_dir() == paths.data_dir() / "models" / "base.en"


def test_a_config_path_can_point_at_an_existing_verified_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("VITALIS_VOICE_MODEL_DIR", str(tmp_path / "models" / "base.en"))
    assert model_setup.model_dir() == tmp_path / "models" / "base.en"


@pytest.mark.parametrize("value", ["relative/dir", "", "~/x", "../up"])
def test_a_relative_or_empty_config_path_is_ignored(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("VITALIS_VOICE_MODEL_DIR", value)
    assert model_setup.model_dir() == paths.data_dir() / "models" / "base.en"


def test_verify_finds_missing_wrong_size_and_bad_checksum(tmp_path: Path) -> None:
    manifest = tiny_manifest(tmp_path)
    assert model_setup.verify_dir(tmp_path, manifest) == []
    (tmp_path / "a.bin").write_bytes(b"alphX")
    assert model_setup.verify_dir(tmp_path, manifest) == ["a.bin failed its checksum"]
    assert model_setup.verify_dir(tmp_path, manifest, quick=True) == []
    (tmp_path / "a.bin").write_bytes(b"x")
    assert model_setup.verify_dir(tmp_path, manifest) == ["a.bin has the wrong size"]
    (tmp_path / "b.json").unlink()
    assert "b.json is missing" in model_setup.verify_dir(tmp_path, manifest)


def test_a_symlinked_model_file_is_refused(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    manifest = tiny_manifest(src)
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "a.bin").symlink_to(src / "a.bin")
    (tmp_path / "d" / "b.json").write_bytes(b"{}")
    assert "a.bin is missing" in model_setup.verify_dir(tmp_path / "d", manifest)


def test_install_from_a_local_folder_checks_before_it_moves(tmp_path: Path) -> None:
    src, dest = tmp_path / "src", tmp_path / "data" / "base.en"
    src.mkdir()
    manifest = tiny_manifest(src)
    assert model_setup.install_from_directory(src, dest, manifest) == dest
    assert model_setup.verify_dir(dest, manifest) == []
    (src / "a.bin").write_bytes(b"corrupt")
    dest2 = tmp_path / "data" / "second"
    with pytest.raises(model_setup.ModelSetupError):
        model_setup.install_from_directory(src, dest2, manifest)
    assert not dest2.exists() and not list((tmp_path / "data").glob(".*partial"))


def test_install_refuses_a_symlink_source(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    manifest = tiny_manifest(src)
    real = tmp_path / "real.bin"
    real.write_bytes(b"alpha")
    (src / "a.bin").unlink()
    (src / "a.bin").symlink_to(real)
    with pytest.raises(model_setup.ModelSetupError):
        model_setup.install_from_directory(src, tmp_path / "d", manifest)


def test_offline_flags() -> None:
    env: dict[str, str] = {}
    model_setup.apply_offline_env(env)
    assert env["HF_HUB_OFFLINE"] == "1" and env["TRANSFORMERS_OFFLINE"] == "1"


def test_there_is_no_download_function() -> None:
    assert not hasattr(model_setup, "download"), "Vitalis never fetches the model itself"
    source = Path(model_setup.__file__).read_text(encoding="utf-8")
    assert "snapshot_download" not in source and "huggingface_hub" not in source and "urllib" not in source


def test_cli_verify_reports_a_missing_model(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("VITALIS_VOICE_MODEL_DIR", raising=False)
    assert model_setup.main(["--verify"]) == 1
    assert "model not ready" in capsys.readouterr().err
