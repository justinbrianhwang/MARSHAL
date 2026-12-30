"""Conditions added in the second round (local validation). Built with the first round's `variant`, so every condition
differs from the block's Stage 1 conditions in the declared factor only. The first round's manifests are not changed.

A5N     the officer in the rest pose makes an arm movement that is not a traffic command, from the trigger on (the
        movement is applied by the runner, scripts/gi2_local.py). No instruction: the expected behaviour is that of A1.
A5L     the officer shows the LEFT gesture of the gesture set. The generator's rule engine derives STOP-HOLD for it
        (a car going straight may not proceed), so it is a second stop-type gesture with a different arm, not a
        non-directive movement.
E1z<k>  occlusion control: the truck of E1o2 with the same waiting spot and timing, parked k metres short of the
        officer, to find a control in which the officer is never hidden.
"""
from typing import List

from marshal_bench.intervention import scenes as S


def extra(base: dict, block: str) -> List[dict]:
    V = lambda cid, **kw: S.variant(base, block, cid, **kw)   # noqa: E731
    a5n = V("A5N", factors=dict(nondirective_motion="left arm lifted halfway to the side and lowered, 1.6 s cycle"))
    a5n["intervention"]["nondirective_motion"] = True
    out = [a5n, V("A5L", cmds=[("LEFT", "primary")],
             factors=dict(note="LEFT gesture of the gesture set"))]
    if any(e.get("role") == "occluder" for e in base["entities"]):
        o = next(e for e in base["entities"] if e["kind"] == "authority_person")
        t = S._truck(base, False)
        for k in (4, 8, 12):
            park = dict(s=round(o["s"] - k, 2), lat=t["lat"])
            sc = V(f"E1z{k}", cmds=[("STOP", "primary")], extras=[t], actor_events=[S._occ(2.0)], factors=dict(occluder_park=park))
            sc["intervention"]["occluder_park"] = park
            out.append(sc)
    return out


def build(stations: List[str], seeds: List[int]) -> List[dict]:
    return [sc for st in stations for k in seeds for sc in extra(S.base_scene(st, k), S.block_name(st, k))]
