"""Print the observation stream and the state transitions of selected rules for one recorded episode (markdown).

    $PY c2_stage4/postaudit/p2/case_timeline.py <episode dir> [rules...]
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import decision_replay as dr  # noqa: E402


def transitions(states, ticks):
    out, prev = [], None
    for t, s in zip(ticks, states):
        if s != prev:
            out.append(f"{t:.2f} s → {s}")
            prev = s
    return out


def main():
    ep = Path(sys.argv[1])
    rules = sys.argv[2:] or ["B1:4,2", "B2", "B5"]
    s = dr.load_stream(ep)
    print(f"**{ep.parent.parent.name}/{ep.parent.name}/{ep.name}**\n")
    print("| rule | state transitions |\n|---|---|")
    for r in rules:
        print(f"| {r} | {'; '.join(transitions(dr.run_variant(r, s), s['ticks'])) or 'none'} |")
    print("\n| delivered at (s) | captured at (s) | class | track | source of reading | reason |\n|---|---|---|---|---|---|")
    for o in s["obs"]:
        if o["cls"] in ("NO_AUTHORITY", "UNOBSERVED") and o["source"] is None:   # no-track readings omitted
            continue
        print(f"| {o['rho']} | {o['tau']} | {o['cls']} | {o['source']} | {o.get('gesture_src') or ''} | {o.get('why') or ''} |")
    if s["aliases"]:
        print("\naliases: " + "; ".join(f"{a['t']} s {a['old']}→{a['new']} ({a['confidence']})" for a in s["aliases"]))


if __name__ == "__main__":
    main()
