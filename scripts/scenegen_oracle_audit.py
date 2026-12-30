"""Static audit + freeze record of the experimental oracle before the expanded run.

    python scripts/scenegen_oracle_audit.py <out.json>

Checks the experimental oracle source for anything that would tie its behaviour to specific scenes: scenario ids,
seeds, station / scenario names, map-coordinate literals, evaluator modules or evaluator outputs. Records its sha256
and version, and the sha256 of the frozen oracle it inherits from.
"""
import ast
import hashlib
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
EXP = os.path.join(ROOT, "marshal_bench/controllers/oracle_exp.py")
FROZEN = os.path.join(ROOT, "marshal_bench/controllers/oracle.py")


def main():
    src = open(EXP, encoding="utf-8").read()
    tree = ast.parse(src)
    stations = json.load(open(os.path.join(ROOT, "marshal_bench/configs/stations.json"), encoding="utf-8"))
    names = set(stations) if isinstance(stations, dict) else set()
    docs = {ast.get_docstring(n, clean=False) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef))} - {None}
    strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
               and n.value not in docs]
    numbers = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, (int, float))
               and not isinstance(n.value, bool)]
    imports = sorted({a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} |
                     {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module})
    attrs = sorted({n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)})
    code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
    body = ast.get_docstring(tree) or ""
    code_wo_doc = code.replace(body, "")
    checks = {
        "scenario_id_or_generator_field_read": [s for s in strings if re.search(r"scenario_id|config_hash|scenario|station|seed", s)],
        "station_or_scenario_name_literal": sorted(n for n in names if n in code_wo_doc),
        "seed_reference": re.findall(r"\bseed\b|MARSHAL_SEED|random", code_wo_doc),
        "large_numeric_literal_(possible_map_coordinate)": [x for x in numbers if abs(x) > 60.0],
        "evaluator_import": [m for m in imports if re.search(r"eval|criteria|score|area", m)],
        "evaluator_output_attribute": [a for a in attrs if re.search(r"grade|score|verdict|area_", a)],
    }
    out = dict(
        version=re.search(r'VERSION = "([^"]+)"', src).group(1),
        sha256=hashlib.sha256(open(EXP, "rb").read()).hexdigest(),
        inherits_frozen_oracle_sha256=hashlib.sha256(open(FROZEN, "rb").read()).hexdigest(),
        imports=imports, numeric_literals=sorted(set(numbers)),
        overridden_methods=[n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)],
        checks=checks, clean=all(not v for v in checks.values()))
    json.dump(out, open(sys.argv[1], "w"), indent=1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
