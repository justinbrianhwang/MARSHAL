"""Independent, read-only checks for the REV8 environment manifest."""

from __future__ import annotations

import csv
import hashlib
import json
import random
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


WORKSPACE = Path(__file__).resolve().parents[3]
MANIFEST = WORKSPACE / "c2_stage2" / "e4" / "E4_ENV_MANIFEST.csv"
SEED = 8_2026_11_28
FORBIDDEN = ("api", "key", "\uD0A4", ".env")
ROOTS = {
    "simulator interpreter env (transfuser_ui)": Path("C:/Users/sunju/miniconda3/envs/transfuser_ui"),
    "pose sidecar env (naruto)": Path("C:/Users/sunju/miniconda3/envs/naruto"),
    "CARLA PythonAPI": WORKSPACE.parent / "CARLA_0.9.16" / "PythonAPI",
}


def forbidden(name: str) -> bool:
    lowered = name.lower()
    return any(term in lowered for term in FORBIDDEN)


def digest(path: Path) -> str:
    assert not forbidden(path.name), f"refusing forbidden basename: {path.name}"
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(4 << 20), b""):
            value.update(block)
    return value.hexdigest()


def eligible_files(root: Path):
    for path in sorted(root.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        if forbidden(path.name):
            continue
        yield path


def verify(row: dict[str, str]) -> tuple[str, str | None]:
    root = ROOTS[row["tree"]]
    path = root / Path(row["path"])
    if forbidden(path.name):
        return row["path"], "forbidden basename appears in manifest"
    if not path.is_file():
        return row["path"], "missing"
    if path.stat().st_size != int(row["bytes"]):
        return row["path"], "size mismatch"
    if digest(path) != row["sha256"]:
        return row["path"], "sha256 mismatch"
    return row["path"], None


def main() -> None:
    with MANIFEST.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    by_key = {(row["tree"], Path(row["path"]).as_posix()): row for row in rows}

    completeness = {}
    forbidden_counts = {}
    bytecode_counts = {}
    for label, root in ROOTS.items():
        current = {
            path.relative_to(root).as_posix()
            for path in eligible_files(root)
        }
        listed = {path for tree, path in by_key if tree == label}
        completeness[label] = {
            "current": len(current),
            "listed": len(listed),
            "missing_from_manifest": sorted(current - listed),
            "stale_in_manifest": sorted(listed - current),
        }
        forbidden_counts[label] = sum(
            1 for path in root.rglob("*")
            if path.is_file()
            and "__pycache__" not in path.parts
            and path.suffix != ".pyc"
            and forbidden(path.name)
        )
        bytecode_counts[label] = sum(
            1 for path in root.rglob("*")
            if path.is_file() and ("__pycache__" in path.parts or path.suffix == ".pyc")
        )

    rng = random.Random(SEED)
    sample = rng.sample(rows, 300)
    env_binary_rows = [
        row for row in rows
        if row["tree"] != "CARLA PythonAPI"
        and Path(row["path"]).suffix.lower() in {".exe", ".dll"}
    ]
    python_binary_rows = [
        row for row in env_binary_rows
        if re.fullmatch(r"python.*\.(?:exe|dll)", Path(row["path"]).name, re.IGNORECASE)
    ]
    nav_rows = [
        row for row in rows
        if row["tree"] == "CARLA PythonAPI"
        and Path(row["path"]).as_posix().startswith("carla/agents/navigation/")
    ]

    unique = {}
    for row in sample + env_binary_rows + nav_rows:
        unique[(row["tree"], row["path"])] = row
    with ThreadPoolExecutor(max_workers=4) as pool:
        checked = list(pool.map(verify, unique.values()))
    failures = [{"path": path, "problem": problem} for path, problem in checked if problem]

    carla_label = "CARLA PythonAPI"
    carla_root = ROOTS[carla_label]
    lines = []
    carla_failures = []
    for path in eligible_files(carla_root):
        rel = path.relative_to(carla_root).as_posix()
        actual = digest(path)
        row = by_key.get((carla_label, rel))
        if row is None or row["sha256"] != actual or int(row["bytes"]) != path.stat().st_size:
            carla_failures.append(rel)
        lines.append(f"{actual} *{rel}\n")
    combined = hashlib.sha256("".join(lines).encode()).hexdigest()

    result = {
        "seed": SEED,
        "manifest_rows": len(rows),
        "duplicate_tree_paths": len(rows) - len(by_key),
        "manifest_sha256": hashlib.sha256(MANIFEST.read_bytes()).hexdigest(),
        "sample_rows": len(sample),
        "python_executable_dll_rows": len(python_binary_rows),
        "all_safe_env_exe_dll_rows": len(env_binary_rows),
        "navigation_rows": len(nav_rows),
        "unique_rows_hashed": len(unique),
        "hash_failures": failures,
        "completeness": completeness,
        "forbidden_file_counts": forbidden_counts,
        "excluded_bytecode_file_counts": bytecode_counts,
        "carla_full_tree_rows_hashed": len(lines),
        "carla_full_tree_failures": carla_failures,
        "carla_combined_sha256": combined,
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
