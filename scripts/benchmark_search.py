"""Paired cold/warm timings and unseen-seed deployment tests, one JSON record per line."""
import argparse
from dataclasses import asdict, replace
import json
from statistics import median, mean
from time import perf_counter

from weiai.battle import verify
from weiai.desktop import example
from weiai.packs import discover, default_root, load_pack
from weiai.planner import solve
from weiai.pool import BattlePool
from weiai.search import SEEDS, search, compare, rank

TEST = (101, 211, 307, 401, 503)
TARGET = ("act3autochess@V3_1_1", "2460ba000d01c264e5761acb158f1692e6163b8b05fcb0dd7c2f9cd3abcb6a5e")


def timed(call):
    start = perf_counter()
    value = call()
    return value, perf_counter() - start


def speed(pack, pos, plans):
    cases = [(0, next(p for p in plans if not p.buy))]
    cases.extend((i, p) for i, p in enumerate(plans[:3], 1) if p.buy)
    with BattlePool(pack, pos) as pool:
        for engine in ["JS"] + (["Rust"] if pool.paths else []):
            cold, old = timed(lambda: verify(pack, pos, plans, rust=engine == "Rust"))
            run = lambda: pool.run(cases, SEEDS, engine)
            first, startup = timed(run)
            assert first == cold
            times = []
            for _ in range(5):
                rows, dt = timed(run)
                assert rows == cold
                times.append(dt)
            print(json.dumps(dict(engine=engine, workers=pool.workers, n=len(rows), old=old,
                                  startup=startup, warm=median(times), samples=times)), flush=True)


def evaluate(pack, pos):
    plans, static = timed(lambda: solve(pack, pos))
    with BattlePool(pack, pos) as pool:
        result = search(pool, plans, budget=252)
        if result.note:
            raise RuntimeError(result.note)
        controls = list(enumerate(plans[:3]))
        train = pool.run(controls, SEEDS)
        reranked = min(range(len(controls)), key=lambda i: rank([r for r in train if r.index == i]))
        paired = list(enumerate([plans[0], plans[reranked], result.plan]))
        test = pool.run(paired, TEST)
        delta = compare(test, pool.run(paired, TEST, "Rust")) if pool.paths else {}
        groups = [[r for r in test if r.index == i] for i, _ in paired]
        print(json.dumps(dict(scenario=json.loads(pos.dump(pack)), workers=pool.workers, static=static,
                              search=asdict(result), reranked=reranked, test=[asdict(r) for r in test],
                              leaks=[mean(r.leaks for r in g) for g in groups],
                              clears=[sum(r.cleared for r in g) for g in groups], drift=delta)), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", action="store_true", help="仅用于复现历史六版对照")
    if parser.parse_args().history:
        packs, errors = discover(default_root())
        if errors:
            raise ValueError(errors)
    else:
        pack = load_pack(default_root() / "versions" / "act3autochess-v3_1_1")
        if (pack.version, pack.digest) != TARGET:
            raise ValueError("研究版本或指纹变化，请核对更新并重新建立基线")
        packs = [pack]
    for i, pack in enumerate(packs):
        pos = replace(example(pack), equipment=tuple(list(pack.gear)[0:4:2]))
        if i == 0:
            speed(pack, pos, solve(pack, pos))
        evaluate(pack, pos)
        if "enemy_1010_demon_2" in pack.enemies and len(pack.lanes) >= 2:
            evaluate(pack, replace(pos, enemy="enemy_1010_demon_2", lane=list(pack.lanes)[1], wave_size=12))


if __name__ == "__main__":
    main()
