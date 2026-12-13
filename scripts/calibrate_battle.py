"""Replay a previous scripts.verify_workbench capture with the current pool."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path

from weiai.battle import Result
from weiai.packs import default_root, discover
from weiai.planner import Position, solve
from weiai.pool import BattlePool
from weiai.search import compare


def replay(record, packs):
    pack, pos = Position.restore(json.dumps(record["scenario"]), packs)
    plans = solve(pack, pos)
    if json.loads(json.dumps([asdict(p) for p in plans[:3]])) != record["candidates"]:
        raise ValueError(f"{pack.version} 静态候选变化，请单独复查部署与评分")
    cases = [(0, next(p for p in plans if not p.buy))]
    cases.extend((i, p) for i, p in enumerate(plans[:3], 1) if p.buy)
    old = [Result(**row) for row in record["results"]]
    if not old:
        raise ValueError("缺少历史结果")
    with BattlePool(pack, pos) as pool:
        for engine in dict.fromkeys(r.engine for r in old):
            reference = [r for r in old if r.engine == engine]
            seeds = tuple(dict.fromkeys(r.seed for r in reference))
            current = pool.run(cases, seeds, engine)
            delta = compare(reference, current)
            delta["changed"] = len(set(reference) - set(current))
            yield dict(version=pack.version, engine=engine, **delta)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    args = parser.parse_args()
    packs, errors = discover(default_root())
    if errors:
        raise ValueError(errors)
    count = changed = 0
    for line in args.baseline.read_text(encoding="utf-8-sig").splitlines():
        for row in replay(json.loads(line), packs):
            print(json.dumps(row), flush=True)
            count += row["n"]
            changed += row["changed"]
    if changed or not count:
        raise SystemExit(f"changed {changed} / {count}")


if __name__ == "__main__":
    main()
