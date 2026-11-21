"""The published MARSHAL Score surfaces agree with the released per-episode grades and with each other."""
import contextlib
import hashlib
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AREA = os.path.join(ROOT, "reports", "marshal_score_area")
sys.path.insert(0, AREA)
sys.path.insert(0, ROOT)

import make_tables  # noqa: E402
import start  # noqa: E402

FROZEN_EVALUATOR_SHA256 = "e4ac93083a1167ad1d56c07c6854f4a85926fb4090584bcb5b9a3c6f7e65b694"


def _read(*parts):
    return open(os.path.join(ROOT, *parts), encoding="utf-8").read()


def test_evaluator_is_the_frozen_version():
    blob = open(os.path.join(AREA, "area_eval.py"), "rb").read()
    assert hashlib.sha256(blob).hexdigest() == FROZEN_EVALUATOR_SHA256


def test_readme_tables_are_generated_from_the_csv():
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        make_tables.main()
    readme = _read("README.md")
    blocks = [b for b in buf.getvalue().strip().split("\n\n") if b.strip()]
    assert len(blocks) == 8   # Tables 1, 2, 3 (+ their headers), not-graded note, Table 4 (+ header)
    for block in blocks:
        assert block in readme, block[:120]


def test_index_results_rows_are_generated_from_the_csv():
    html = _read("index.html")
    body = html.split("<!-- results:begin", 1)[1].split("-->", 1)[1].split("<!-- results:end -->", 1)[0]
    assert body.strip().splitlines() == make_tables.html_rows(make_tables.load()[0])


def test_scored_and_excluded_scenarios_are_consistent():
    scored = [s for s, _, _ in make_tables.SCENARIOS]
    assert len(start.ALL_SCENARIOS) == 25
    assert start.EXCLUDED_FROM_MARSHAL_SCORE == ["ambulance_yield"]
    assert sorted(start.SCORED_SCENARIOS) == sorted(scored) and len(scored) == 24
    doc = _read("docs", "scenarios.md")
    main_table = doc.split("## The 24 scored scenarios", 1)[1].split("## Implemented but not scored", 1)[0]
    assert sorted(re.findall(r"^\| \d+ \| `(\w+)`", main_table, re.M)) == sorted(scored)
    assert "`ambulance_yield`" in doc.split("## Implemented but not scored", 1)[1]
    readme_rows = re.findall(r"^\| \d+ \| `(\w+)` \|", _read("README.md"), re.M)
    assert sorted(readme_rows) == sorted(scored)


def test_every_gallery_gif_exists_and_every_gif_is_shown():
    demo = os.path.join(ROOT, "Oracle_demo")
    on_disk = {f for f in os.listdir(demo) if f.endswith(".gif")}
    for page in ("README.md", "index.html"):
        refs = set(re.findall(r"Oracle_demo/([\w-]+\.gif)", _read(page)))
        assert refs == on_disk, (page, refs ^ on_disk)
    for f in on_disk:
        with open(os.path.join(demo, f), "rb") as fh:
            assert fh.read(6) in (b"GIF89a", b"GIF87a"), f


def test_region_validity_lists_match_the_csv():
    want = {s: v for s, _, v in make_tables.SCENARIOS}
    counts = {k: sum(v == k for v in want.values()) for k in ("VALID", "INVALID", "UNVERIFIED")}
    assert counts == {"VALID": 14, "INVALID": 3, "UNVERIFIED": 7}
    readme = _read("README.md")
    section = readme.split("### Region-validity status", 1)[1].split("**Table 1", 1)[0]
    for label in counts:
        bullet = section.split(f"- **{label} ({counts[label]})", 1)[1].split("\n- **", 1)[0]
        named = set(re.findall(r"`(\w+)`", bullet))
        assert named == {s for s, v in want.items() if v == label}, (label, named)
    doc = _read("docs", "scenarios.md").split("## The 24 scored scenarios", 1)[1].split("## Implemented", 1)[0]
    for s, v in re.findall(r"^\| \d+ \| `(\w+)` \|.*\| (VALID|INVALID|UNVERIFIED) \|$", doc, re.M):
        assert want[s] == v, s
    assert len(re.findall(r"^\| \d+ \| `", doc, re.M)) == 24
