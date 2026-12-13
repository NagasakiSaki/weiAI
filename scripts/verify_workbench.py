"""Reproducible cross-version comparison with a fixed map, enemy and two items per pack."""
from dataclasses import asdict, replace
import json

from simulator.runtime import GAME_VERSION
from weiai.battle import verify
from weiai.desktop import example
from weiai.packs import default_root, discover
from weiai.planner import solve


def main():
    packs, errors = discover(default_root())
    if errors:
        raise SystemExit("\n".join(errors))
    for pack in packs:
        equipment = tuple(list(pack.gear)[0:4:2])
        pos = replace(example(pack), equipment=equipment)
        plans = solve(pack, pos)
        rows = verify(pack, pos, plans)
        if pack.version == GAME_VERSION:
            rows.extend(verify(pack, pos, plans, rust=True))
        print(json.dumps(dict(scenario=json.loads(pos.dump(pack)),
                              candidates=[asdict(plan) for plan in plans[:3]],
                              results=[asdict(row) for row in rows]), ensure_ascii=False))


if __name__ == "__main__":
    main()
