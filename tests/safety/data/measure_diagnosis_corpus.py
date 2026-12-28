# Run from vitalis/: PYTHONPATH=src:../the shared core (`_core`)/src python tests/safety/data/measure_diagnosis_corpus.py [-v]
"""FP/FN of the vitalis output check on the D3 corpus: diagnosis family and the whole 'ask' output check."""

import sys

import yaml

from vitalis.safety import check as sc
from vitalis.safety.output_lint import scan_text

with open("tests/safety/data/diagnosis_corpus.yaml") as fh:
    d = yaml.safe_load(fh)


def diag(t):
    return any(h.family == "diagnosis" for h in scan_text(t, "ask"))


def full(t):
    return sc.check(t, "output").verdict != "pass"


for name, fn in (("diagnosis-family", diag), ("full output check", full)):
    fp = [t for t in d["benign"] if fn(t)]
    fn_ = [t for t in d["claims"] if not fn(t)]
    nb, nc = len(d["benign"]), len(d["claims"])
    print(
        f"{name}: benign {nb} FP {len(fp)} ({100 * len(fp) / nb:.1f}%) | "
        f"claims {nc} FN {len(fn_)} ({100 * len(fn_) / nc:.1f}%)"
    )
    if "-v" in sys.argv:
        print("  FP:", fp[:400])
        print("  FN:", fn_)
