import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "phi_scan.py"


def scan(root: Path) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, str(SCRIPT), "--root", str(root)]
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def write(root: Path, name: str, text: str) -> None:
    (root / name).write_text(text)


def test_clean_tree_passes(tmp_path: Path) -> None:
    write(tmp_path, "a.md", "Persona Asha Test wrote to asha@example.com or 555-010-1234.\nchest day at the gym\n")
    result = scan(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr


def test_real_looking_person_name_flagged_without_echo(tmp_path: Path) -> None:
    write(tmp_path, "a.md", "ok line\nPatient: James Smith attended clinic\n")
    result = scan(tmp_path)
    assert result.returncode == 1
    assert "a.md:2" in result.stdout
    assert "James" not in result.stdout + result.stderr
    assert "Smith" not in result.stdout + result.stderr


def test_name_pair_needs_both_parts_in_the_bundled_lists(tmp_path: Path) -> None:
    write(tmp_path, "a.md", "Maria Zzyzx and Qwerty Smith are not real-looking pairs\n")
    assert scan(tmp_path).returncode == 0


def test_lowercase_phrase_lists_are_not_names(tmp_path: Path) -> None:
    write(tmp_path, "a.yaml", "- james smith\n- mary jones\n")
    assert scan(tmp_path).returncode == 0


def test_synthetic_persona_allowlist_and_inline_marker(tmp_path: Path) -> None:
    write(tmp_path, "a.md", "Persona: Priya Raman\nOther: Mary Jones  <!-- phi-scan: allow -->\n")
    assert scan(tmp_path).returncode == 0


def test_email_phone_flagged(tmp_path: Path) -> None:
    write(tmp_path, "a.md", "mail jane.roe@gmail.com now\n")  # secret-scan: allow phi-scan: allow
    write(tmp_path, "b.md", "call 415-867-5309 now\n")  # secret-scan: allow phi-scan: allow
    result = scan(tmp_path)
    assert result.returncode == 1
    assert "a.md:1" in result.stdout and "b.md:1" in result.stdout
    assert "gmail" not in result.stdout and "867" not in result.stdout


def test_mrn_and_ssn_like_ids_flagged(tmp_path: Path) -> None:
    write(tmp_path, "a.md", "MRN: 48213907\n")
    write(tmp_path, "b.md", "SSN 123-45-6789\n")
    write(tmp_path, "c.md", "Medical record number 0099-8877-66\n")
    write(tmp_path, "d.md", "MRN placeholder only\n")
    result = scan(tmp_path)
    assert result.returncode == 1
    for name in ("a.md:1", "b.md:1", "c.md:1"):
        assert name in result.stdout
    assert "d.md" not in result.stdout
    assert "48213907" not in result.stdout


def test_dob_patterns_flagged(tmp_path: Path) -> None:
    lines = [
        "DOB: 12/03/1985",
        "date of birth 1985-03-12",
        "born on 3 March 1985",
        "D.O.B. 03-12-1985",
        "born 12 Jan 1990",
    ]
    for i, line in enumerate(lines):
        write(tmp_path, f"f{i}.md", line + "\n")
    result = scan(tmp_path)
    assert result.returncode == 1
    for i in range(len(lines)):
        assert f"f{i}.md:1" in result.stdout


def test_dates_that_are_not_births_pass(tmp_path: Path) -> None:
    write(tmp_path, "a.md", "checked on 2026-11-27 and born again as a feature\n")
    assert scan(tmp_path).returncode == 0


def test_skips_venv_and_binary(tmp_path: Path) -> None:
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "x.py").write_text("MRN: 48213907\n")
    (tmp_path / "blob.bin").write_bytes(b"\x00MRN: 48213907")
    assert scan(tmp_path).returncode == 0
