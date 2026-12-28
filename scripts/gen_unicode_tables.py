#!/usr/bin/env python3
"""Generate the vendored Unicode tables used by safety/normalize.py from the official Unicode data files.

Usage: gen_unicode_tables.py CONFUSABLES_TXT DERIVED_CORE_PROPERTIES_TXT

Outputs (under src/vitalis/safety/data/):
- confusables_ascii.v1.txt: UTS #39 confusables.txt entries whose source is a non-ASCII code point and whose
  prototype, lower-cased, is made only of ASCII letters and digits ("source<TAB>prototype", hex code points).
- default_ignorable.v1.txt: the Default_Ignorable_Code_Point ranges from DerivedCoreProperties.txt, plus the
  blank-looking code points U+2800 (braille blank) that are not default-ignorable.

Source data: https://www.unicode.org/Public/security/latest/confusables.txt and
https://www.unicode.org/Public/UCD/latest/ucd/DerivedCoreProperties.txt, under the Unicode License
(https://www.unicode.org/terms_of_use.html), which permits redistribution of the data files with their notice.
"""

from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "src/vitalis/safety/data"
ASCII_ALNUM = re.compile(r"^[a-z0-9]+$")
NOTICE = (
    "# Derived from Unicode data files ({name}) by scripts/gen_unicode_tables.py.\n"
    "# (c) Unicode, Inc. Unicode and the Unicode Logo are registered trademarks of Unicode, Inc.\n"
    "# Distributed under the Unicode License (https://www.unicode.org/terms_of_use.html). Do not edit by hand.\n"
)


def confusables(path: Path) -> list[tuple[int, str]]:
    rows: dict[int, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.lstrip("﻿")
        if not line.strip() or line.startswith("#"):
            continue
        fields = [f.strip() for f in line.split("#")[0].split(";")]
        if len(fields) < 3:
            continue
        source = int(fields[0], 16)
        target = "".join(chr(int(h, 16)) for h in fields[1].split())
        if source < 0x80 or unicodedata.category(chr(source)) in ("Cc", "Cs", "Co"):
            continue
        proto = target.casefold()
        if ASCII_ALNUM.match(proto) and len(proto) <= 2:
            rows[source] = proto
    return sorted(rows.items())


def ignorable(path: Path) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    in_block = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# Derived Property: Default_Ignorable_Code_Point"):
            in_block = True
            continue
        if in_block and line.startswith("# Total code points"):
            break
        if in_block and line and not line.startswith("#"):
            span = line.split(";")[0].strip()
            lo, _, hi = span.partition("..")
            ranges.append((int(lo, 16), int(hi or lo, 16)))
    ranges.append((0x2800, 0x2800))
    return sorted(set(ranges))


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    conf, derived = Path(argv[1]), Path(argv[2])
    rows = confusables(conf)
    (OUT / "confusables_ascii.v1.txt").write_text(
        NOTICE.format(name=conf.name) + "".join(f"{s:X}\t{p}\n" for s, p in rows), encoding="utf-8"
    )
    spans = ignorable(derived)
    (OUT / "default_ignorable.v1.txt").write_text(
        NOTICE.format(name=derived.name) + "".join(f"{lo:X}\t{hi:X}\n" for lo, hi in spans), encoding="utf-8"
    )
    print(f"confusables: {len(rows)} entries; default ignorable ranges: {len(spans)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
