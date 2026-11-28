"""Regenerate the synthetic audio fixtures. Run by hand (not by pytest):

    thermal-run -- .venv/bin/python tests/voice/make_fixtures.py

Everything is machine made: a sine tone, and speech from the local espeak-ng synthesiser. No person is recorded.
Adapted from Momentum's tests/voice/make_fixtures.py (see REUSE.md).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
OUT = HERE.parent / "fixtures" / "audio"
PHRASE = "I weighed seventy two kilograms this morning."


def main() -> int:
    from voicehelpers import wav_bytes

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "tone_3s.wav").write_bytes(wav_bytes(3.0))
    subprocess.run(["espeak-ng", "-v", "en-us", "-s", "150", "-w", str(OUT / "speech_weight.wav"), PHRASE], check=True)
    for p in sorted(OUT.iterdir()):
        print(p.name, p.stat().st_size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
