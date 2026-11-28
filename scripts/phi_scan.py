#!/usr/bin/env python3
"""Scan a tree for real-looking personal and health identifiers.

Flags: person names (a capitalised first name and surname that are both in a small bundled
list of common names, outside an allowlist of synthetic personas), emails other than
example.* or test domains, phone numbers other than 555 numbers, MRN/SSN/NHS-number-like ID
runs, and date-of-birth patterns. Reports `file:line: rule` only and never prints the matched
text. Exit 1 on findings. A line carrying `phi-scan: allow` is skipped (deliberate test data).
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterator
from pathlib import Path

SKIP_DIRS = {
    ".git",
    ".venv",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    "node_modules",
    ".hypothesis",
}
# Files that must contain the patterns they test for.
SELF_FILES = {"scripts/phi_scan.py", "tests/unit/test_phi_scan.py"}
MAX_BYTES = 2_000_000
ALLOW_MARKER = "phi-scan: " + "allow"

# Synthetic personas used in tests and scenarios. Add a persona here before using it.
SYNTHETIC_PERSONAS = frozenset(
    {
        "priya raman",
        "asha test",
        "sam example",
        "lena example",
        "omar example",
        "tess example",
        "alex example",
        "jordan example",
    }
)

FIRST_NAMES = frozenset(
    [
        "james",
        "john",
        "robert",
        "michael",
        "william",
        "david",
        "richard",
        "joseph",
        "thomas",
        "charles",
        "christopher",
        "daniel",
        "matthew",
        "anthony",
        "mark",
        "donald",
        "steven",
        "paul",
        "andrew",
        "joshua",
        "kenneth",
        "kevin",
        "brian",
        "george",
        "timothy",
        "ronald",
        "edward",
        "jason",
        "jeffrey",
        "ryan",
        "jacob",
        "gary",
        "nicholas",
        "eric",
        "jonathan",
        "stephen",
        "larry",
        "justin",
        "scott",
        "brandon",
        "benjamin",
        "samuel",
        "gregory",
        "alexander",
        "patrick",
        "frank",
        "raymond",
        "jack",
        "dennis",
        "jerry",
        "tyler",
        "aaron",
        "jose",
        "adam",
        "nathan",
        "henry",
        "mary",
        "patricia",
        "jennifer",
        "linda",
        "elizabeth",
        "barbara",
        "susan",
        "jessica",
        "sarah",
        "karen",
        "nancy",
        "lisa",
        "betty",
        "margaret",
        "sandra",
        "ashley",
        "kimberly",
        "emily",
        "donna",
        "michelle",
        "carol",
        "amanda",
        "dorothy",
        "melissa",
        "deborah",
        "stephanie",
        "rebecca",
        "sharon",
        "laura",
        "cynthia",
        "kathleen",
        "amy",
        "shirley",
        "angela",
        "helen",
        "anna",
        "brenda",
        "pamela",
        "nicole",
        "emma",
        "samantha",
        "katherine",
        "christine",
        "debra",
        "rachel",
        "catherine",
        "carolyn",
        "janet",
        "ruth",
        "maria",
        "heather",
        "diane",
        "virginia",
        "julie",
        "joyce",
        "victoria",
        "olivia",
        "kelly",
        "christina",
        "lauren",
        "joan",
        "evelyn",
        "judith",
        "megan",
        "cheryl",
        "andrea",
        "hannah",
        "martha",
        "jacqueline",
        "frances",
        "gloria",
        "ann",
        "teresa",
        "kathryn",
        "sara",
        "janice",
        "jean",
        "alice",
        "madison",
        "doris",
        "abigail",
        "julia",
        "judy",
        "grace",
        "denise",
        "amber",
        "marilyn",
        "beverly",
        "danielle",
        "theresa",
        "sophia",
        "marie",
        "diana",
        "brittany",
        "natalie",
        "isabella",
        "charlotte",
        "rose",
        "alexis",
        "kayla",
    ]
)
LAST_NAMES = frozenset(
    [
        "smith",
        "johnson",
        "williams",
        "brown",
        "jones",
        "garcia",
        "miller",
        "davis",
        "rodriguez",
        "martinez",
        "hernandez",
        "lopez",
        "gonzalez",
        "wilson",
        "anderson",
        "thomas",
        "taylor",
        "moore",
        "jackson",
        "martin",
        "lee",
        "perez",
        "thompson",
        "white",
        "harris",
        "sanchez",
        "clark",
        "ramirez",
        "lewis",
        "robinson",
        "walker",
        "young",
        "allen",
        "king",
        "wright",
        "scott",
        "torres",
        "nguyen",
        "hill",
        "flores",
        "green",
        "adams",
        "nelson",
        "baker",
        "hall",
        "rivera",
        "campbell",
        "mitchell",
        "carter",
        "roberts",
        "gomez",
        "phillips",
        "evans",
        "turner",
        "diaz",
        "parker",
        "cruz",
        "edwards",
        "collins",
        "reyes",
        "stewart",
        "morris",
        "morales",
        "murphy",
        "cook",
        "rogers",
        "gutierrez",
        "ortiz",
        "morgan",
        "cooper",
        "peterson",
        "bailey",
        "reed",
        "kelly",
        "howard",
        "ramos",
        "kim",
        "cox",
        "ward",
        "richardson",
        "watson",
        "brooks",
        "chavez",
        "wood",
        "james",
        "bennett",
        "gray",
        "mendoza",
        "ruiz",
        "hughes",
        "price",
        "alvarez",
        "castillo",
        "sanders",
        "patel",
        "myers",
        "long",
        "ross",
        "foster",
        "jimenez",
        "powell",
        "jenkins",
        "perry",
        "russell",
        "sullivan",
        "bell",
        "coleman",
        "butler",
        "henderson",
        "barnes",
        "gonzales",
        "fisher",
        "vasquez",
        "simmons",
        "romero",
        "jordan",
        "patterson",
        "alexander",
        "hamilton",
        "graham",
        "reynolds",
        "griffin",
        "wallace",
        "moreno",
        "west",
        "cole",
        "hayes",
        "bryant",
        "herrera",
        "gibson",
        "ellis",
        "tran",
        "medina",
        "aguilar",
        "stevens",
        "murray",
        "ford",
        "castro",
        "marshall",
        "owens",
        "harrison",
        "fernandez",
        "mcdonald",
        "woods",
        "washington",
        "kennedy",
        "wells",
        "vargas",
        "henry",
        "chen",
        "freeman",
        "webb",
        "tucker",
        "guzman",
        "burns",
        "crawford",
        "olson",
        "simpson",
        "porter",
        "hunter",
        "gordon",
        "mendez",
        "silva",
        "shaw",
        "snyder",
        "mason",
        "dixon",
        "munoz",
        "hunt",
        "hicks",
        "holmes",
        "palmer",
        "wagner",
        "black",
        "robertson",
        "boyd",
        "rose",
        "stone",
        "salazar",
        "fox",
        "warren",
        "mills",
        "meyer",
        "rice",
        "schmidt",
        "garza",
        "daniels",
        "ferguson",
        "nichols",
        "stephens",
        "soto",
        "weaver",
        "ryan",
        "gardner",
        "payne",
        "grant",
        "dunn",
        "kelley",
        "spencer",
        "hawkins",
    ]
)

RULES: list[tuple[str, re.Pattern[str]]] = [
    (
        "mrn/record-number-like id",
        re.compile(
            r"(?i)\b(?:mrn|medical record (?:number|no\.?)|patient id|nhs number|member id|insurance id)\b"
            r"[\s:#=-]*\d[\d -]{5,}\d"
        ),
    ),
    ("ssn-like number", re.compile(r"(?<![\d-])\d{3}-\d{2}-\d{4}(?![\d-])")),
    (
        "date of birth",
        re.compile(
            r"(?i)\b(?:d\.?o\.?b\.?|date of birth)\b[\s:.-]*\d"
            r"|\bborn\s+(?:on\s+)?(?:\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}|[A-Za-z]{3,9}\s+\d{1,2}(?:st|nd|rd|th)?)"
            r",?\s+(?:19|20)\d{2}\b"
        ),
    ),
]
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})")
PHONE = re.compile(r"(?<![\d.])(?:\+\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?![\d-])")
NAME_PAIR = re.compile(r"\b([A-Z][a-z]{2,})\s+([A-Z][a-z]{2,})\b")
ALLOWED_EMAIL_TLDS = {"example", "test", "invalid", "localhost"}


def email_allowed(domain: str) -> bool:
    labels = domain.lower().split(".")
    return labels[-1] in ALLOWED_EMAIL_TLDS or any(label.startswith("example") for label in labels)


def phone_allowed(text: str) -> bool:
    national = re.sub(r"\D", "", text)[-10:]
    return "555" in (national[:3], national[3:6])


def scan_text(text: str) -> list[tuple[int, str]]:
    findings: list[tuple[int, str]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if ALLOW_MARKER in line:
            continue
        for rule, pattern in RULES:
            if pattern.search(line):
                findings.append((number, rule))
        for match in EMAIL.finditer(line):
            if not email_allowed(match.group(1)):
                findings.append((number, "real-looking email address"))
        for match in PHONE.finditer(line):
            if not phone_allowed(match.group(0)):
                findings.append((number, "real-looking phone number"))
        for match in NAME_PAIR.finditer(line):
            first, last = match.group(1).lower(), match.group(2).lower()
            if first in FIRST_NAMES and last in LAST_NAMES and f"{first} {last}" not in SYNTHETIC_PERSONAS:
                findings.append((number, "real-looking person name"))
    return findings


def iter_files(root: Path) -> Iterator[Path]:
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts) or rel.as_posix() in SELF_FILES:
            continue
        if path.is_file() and not path.is_symlink():
            yield path


def scan_tree(root: Path) -> list[tuple[str, int, str]]:
    results: list[tuple[str, int, str]] = []
    for path in iter_files(root):
        try:
            if path.stat().st_size > MAX_BYTES:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in data[:8192]:
            continue
        rel = str(path.relative_to(root))
        for number, rule in scan_text(data.decode("utf-8", errors="replace")):
            results.append((rel, number, rule))
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    findings = scan_tree(args.root.resolve())
    for rel, number, rule in findings:
        print(f"{rel}:{number}: {rule}")
    if findings:
        print(f"phi scan: {len(findings)} finding(s); matched text is deliberately not shown", file=sys.stderr)
        return 1
    print("phi scan: clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
