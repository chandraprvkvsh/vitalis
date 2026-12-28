"""The speech model: pinned revision and sha256 manifest, verification, offline flags, install from a local folder.

Copied from Momentum (see REUSE.md) and changed so that this app never touches the network: there is no
download step. The model folder is found in this order:

1. `VITALIS_VOICE_MODEL_DIR`, an absolute path to a folder that already holds the verified files (this lets two
   projects share one copy without copying 145 MB);
2. the app data folder, `.../vitalis/models/base.en`.

Install from a folder that already holds the model (no network):
    python -m vitalis.voice.model_setup --from-dir DIR
The files are copied to a temporary folder, checked against the manifest and only then moved into place, so a
mismatch leaves nothing installed. At runtime the app is offline (`HF_HUB_OFFLINE=1`).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import sys
from collections.abc import Mapping, MutableMapping, Sequence
from pathlib import Path

from vitalis import paths

__all__ = [
    "ENV_MODEL_DIR",
    "PINNED_FILES",
    "PINNED_REPO",
    "PINNED_REVISION",
    "ModelSetupError",
    "apply_offline_env",
    "install_from_directory",
    "main",
    "model_dir",
    "verify_dir",
]

ENV_MODEL_DIR = "VITALIS_VOICE_MODEL_DIR"
PINNED_REPO = "Systran/faster-whisper-base.en"
PINNED_REVISION = "3d3d5dee26484f91867d81cb899cfcf72b96be6c"
# file name -> (sha256, size in bytes), computed from the revision above
PINNED_FILES: dict[str, tuple[str, int]] = {
    "config.json": ("f3bc3821e9fc76a27bae538e11ae5b677dcdd352b4600429ce7951d398569aeb", 2227),
    "model.bin": ("2a166925539a16005f14ff328359f9b9adb9dc4fb631bb3b227526862e93e2ef", 145216508),
    "tokenizer.json": ("929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df", 2128466),
    "vocabulary.txt": ("ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf", 422309),
}
_CHUNK = 1024 * 1024


class ModelSetupError(Exception):
    pass


def model_dir() -> Path:
    """The configured folder (absolute paths only), else the default one in the app data folder."""
    value = os.environ.get(ENV_MODEL_DIR, "")
    if value and os.path.isabs(value):
        return Path(value)
    return paths.data_dir() / "models" / "base.en"


def apply_offline_env(env: MutableMapping[str, str]) -> None:
    """Make the hub and transformers libraries refuse the network."""
    env["HF_HUB_OFFLINE"] = "1"
    env["TRANSFORMERS_OFFLINE"] = "1"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(_CHUNK):
            h.update(chunk)
    return h.hexdigest()


def verify_dir(root: Path, manifest: Mapping[str, tuple[str, int]], *, quick: bool = False) -> list[str]:
    """Problems found (empty list = fine). `quick` checks presence and size only; the full check hashes the files."""
    problems: list[str] = []
    for name, (digest, size) in manifest.items():
        path = root / name
        if path.is_symlink() or not path.is_file():
            problems.append(f"{name} is missing")
            continue
        if path.stat().st_size != size:
            problems.append(f"{name} has the wrong size")
            continue
        if not quick and _sha256(path) != digest:
            problems.append(f"{name} failed its checksum")
    return problems


def install_from_directory(
    src: Path, dest: Path | None = None, manifest: Mapping[str, tuple[str, int]] | None = None
) -> Path:
    """Copy the manifest files from `src` into `dest` after verifying them. Nothing is left behind on failure."""
    manifest = PINNED_FILES if manifest is None else manifest
    dest = dest or model_dir()
    for name in manifest:
        if (src / name).is_symlink():
            raise ModelSetupError(f"{name} in the source folder is a symlink; refusing to copy it")
    stage = dest.parent / f".{dest.name}.partial"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(mode=0o700)
    try:
        for name in manifest:
            if not (src / name).is_file():
                raise ModelSetupError(f"{name} is missing from the source folder")
            shutil.copyfile(src / name, stage / name)
        problems = verify_dir(stage, manifest)
        if problems:
            raise ModelSetupError("; ".join(problems))
        if dest.exists():
            shutil.rmtree(dest)
        stage.rename(dest)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    return dest


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m vitalis.voice.model_setup")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--from-dir", type=Path, help="install from a folder that already has the model files")
    group.add_argument("--verify", action="store_true", help="check the model folder against the manifest")
    args = parser.parse_args(argv)
    try:
        if args.verify:
            problems = verify_dir(model_dir(), PINNED_FILES)
            for p in problems:
                print(p, file=sys.stderr)
            print("model ok" if not problems else "model not ready", file=sys.stderr if problems else sys.stdout)
            return 1 if problems else 0
        target = install_from_directory(args.from_dir)
    except ModelSetupError as exc:
        print(f"model setup refused: {exc}", file=sys.stderr)
        return 1
    print(f"installed {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
