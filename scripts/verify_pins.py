"""Check the SHA-256 pins of the scenario-generation runner (v3.6) against this checkout.

    python scripts/verify_pins.py

Reads reports/scenario_generation_v3/data/hashes/sha256_runner_v36.txt and prints one line per file that is absent or
differs, then a summary. Exit code 1 if anything differs that is not listed in KNOWN below.
"""
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PINS = ROOT / "reports/scenario_generation_v3/data/hashes/sha256_runner_v36.txt"
# Documented differences from the pinned bytes in this branch (path -> sha256 here, reason).
KNOWN = {
    "marshal_bench/scenegen/library.yaml": (
        "664ba4ff75e2205011b5cfd3fcbef398a40f8ee4a190f9393c1cc5d271077379",
        "one comment line (line 3) reworded; the parsed YAML is identical to the pinned file"),
}
# Generated data that is pinned but not stored in git; scripts/scenegen.py regenerates it byte-identically.
GENERATED = "reports/scenario_generation_v2/data/gen/"


def main() -> int:
    ok = absent = known = bad = 0
    for line in PINS.read_text(encoding="utf-8").split("\n"):
        if not line.strip():
            continue
        want, rel = line.split()[0], line.split()[-1].lstrip("*")
        f = ROOT / rel
        if not f.exists():
            absent += 1
            print("ABSENT ", rel, "(generated data, see docs/QUICK_START_CARLA10.md)" if rel.startswith(GENERATED) else "")
            bad += not rel.startswith(GENERATED)
            continue
        got = hashlib.sha256(f.read_bytes()).hexdigest()
        if got == want:
            ok += 1
        elif KNOWN.get(rel, ("",))[0] == got:
            known += 1
            print("KNOWN  ", rel, "-", KNOWN[rel][1])
        else:
            bad += 1
            print("DIFFERS", rel, got[:16], "expected", want[:16])
    print(f"{ok} match, {known} documented difference, {absent} absent, {bad} unexpected")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
