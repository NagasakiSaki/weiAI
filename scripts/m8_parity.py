"""Compare the same controlled wave in JS and Rust. Neither is treated as ground truth."""
from dataclasses import asdict, replace
import json
from simulator.runtime import GAME_VERSION
from weiai.battle import verify
from weiai.desktop import example
from weiai.packs import default_root, discover
from weiai.planner import solve


def compare(pack):
    pos = replace(example(pack), equipment=tuple(list(pack.gear)[0:4:2]))
    plans = solve(pack, pos)
    js = verify(pack, pos, plans)
    rust = verify(pack, pos, plans, rust=True)
    rows = []
    for a,b in zip(js,rust,strict=True):
        if (a.index,a.seed) != (b.index,b.seed):
            raise ValueError("unmatched wave")
        rows.append(dict(js=asdict(a), rust=asdict(b), same_clear=a.cleared==b.cleared,
                         same_leaks=a.leaks==b.leaks, damage_delta=b.damage-a.damage))
    return dict(game=pack.version, pack=pack.digest, waves=rows)


if __name__ == "__main__":
    packs, errors = discover(default_root())
    target = next((p for p in packs if p.version==GAME_VERSION),None)
    if target is None:
        raise SystemExit(f"missing current JS pack: {errors}")
    print(json.dumps(compare(target),indent=2))