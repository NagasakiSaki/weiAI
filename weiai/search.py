"""Deterministic, budgeted deployment search. No game IDs or hidden match state."""
from dataclasses import dataclass, replace
from itertools import combinations, zip_longest
from random import Random
from statistics import mean
from time import perf_counter

from .combat import options, contribution
from .planner import Plan, Metrics

SEEDS = (1, 7, 19)


def rank(rows):
    times = [r.seconds for r in rows if r.cleared]
    return (-len(times), sum(r.reason == "timeout" for r in rows), sum(r.leaks for r in rows),
            -sum(r.killed for r in rows), sum(times), -sum(r.damage for r in rows))


def compare(reference, other):
    """Pair by exact deployment index and seed, independent of completion order."""
    left, right = [{(r.index, r.seed): r for r in rows} for rows in (reference, other)]
    if not left or left.keys() != right.keys() or len(left) != len(reference) or len(right) != len(other):
        raise ValueError("缺少配对结果或种子重复")
    pairs = [(a, right[k]) for k, a in left.items()]
    if any(a.total != b.total for a, b in pairs):
        raise ValueError("敌人总数不一致")
    return dict(n=len(pairs), clear_diff=sum(a.cleared != b.cleared for a, b in pairs),
                outcome_diff=sum((a.reason, a.leaks, a.killed) != (b.reason, b.leaks, b.killed)
                                 for a, b in pairs),
                leak_mae=mean(abs(a.leaks-b.leaks) for a, b in pairs),
                damage_mae=mean(abs(a.damage-b.damage) for a, b in pairs),
                time_mae=mean(abs(a.seconds-b.seconds) for a, b in pairs))


def signature(plan):
    # Retain insertion order because it determines spawn uid and targeting ties.
    return tuple((k, p.tile, p.direction, plan.items.get(k, ())) for k, p in plan.places.items())


def neighbors(plan, choices, equipment, limit, rng):
    places = plan.places
    occupied = {p.tile for p in places.values()}
    rotations, moves, swaps, gear = [], [], [], []
    for key, old in places.items():
        for point in choices[key].values():
            if point.tile == old.tile and point != old:
                rotations.append({key: point})
            elif point.tile not in occupied:
                moves.append({key: point})
    for a, b in combinations(places, 2):
        x = choices[a].get((places[b].tile, places[a].direction))
        y = choices[b].get((places[a].tile, places[b].direction))
        if x and y:
            swaps.append({a: x, b: y})
    for item in equipment:
        base = {k: tuple(g for g in v if g != item) for k, v in plan.items.items()}
        base = {k: v for k, v in base.items() if v}
        for dest in [None, *places]:
            assigned = base.copy()
            if dest is not None:
                if len(assigned.get(dest, ())) >= limit:
                    continue
                assigned[dest] = tuple(g for g in equipment if g in assigned.get(dest, ()) or g == item)
            if assigned != plan.items:
                gear.append(assigned)
    for group in (moves, rotations, swaps, gear):
        rng.shuffle(group)
    moves.sort(key=lambda change: -next(iter(change.values())).factor)
    for group in zip_longest(moves, rotations, swaps, gear):
        for i, change in enumerate(group):
            if change is not None:
                yield replace(plan, items=change) if i == 3 else replace(plan, places=places | change)


def rescore(pack, pos, plan):
    levels = plan.metrics.levels
    active = tuple(sorted((k, n) for k, n in levels.items() if n))
    damage = healing = defense = 0.
    for k, place in plan.places.items():
        row = contribution(pack, k, pack.enemies[pos.enemy], active, dict(pos.layers), plan.items.get(k, ()))
        damage += row.damage * place.factor
        healing += row.healing
        if place.tile in pack.lanes[pos.lane].path:
            defense += row.defense
    return replace(plan, metrics=Metrics(damage, healing, defense, levels))


@dataclass
class SearchResult:
    plan: Plan
    origin: int
    count: int
    engine: str
    elapsed: float
    before: list
    after: list
    calibration: dict
    finalists: int
    note: str


def search(pool, plans, budget=256, seconds=None):
    """Screen on seed 1. Always adjudicate static controls and finalists together on JS."""
    if budget < 1 or (seconds is not None and seconds <= 0):
        raise ValueError("搜索预算必须为正")
    pack, pos = pool.pack, pool.pos
    choices = {k: {(x.tile, x.direction): x for x in options(pack.units[k], pack.lanes[pos.lane],
                                                               pack.enemies[pos.enemy])}
               for k in pos.field + pos.shop}
    engine = "Rust" if pool.paths else "JS"
    rng = Random(0)
    start = perf_counter()
    deadline = None
    origins, candidates, scores, streams = [], [], [], {}
    seen, exhausted = set(), set()

    def add(plan, origin):
        key = signature(plan)
        if key not in seen:
            seen.add(key)
            origins.append(origin)
            candidates.append(plan)

    for i, plan in enumerate(plans[:min(12, budget)]):
        add(plan, i)
    while True:
        batch = list(enumerate(candidates[len(scores):], len(scores)))
        try:
            rows = pool.run(batch, (SEEDS[0],), engine)
        except Exception as error:
            if engine != "Rust":
                raise
            pool.note = f"Rust 初筛失败，改用 JS · {error}"
            pool.paths = None
            return search(pool, plans, budget, seconds)
        if seconds and deadline is None:
            deadline = perf_counter() + seconds
        scores.extend(rank([row]) for row in rows)
        order = sorted(range(len(scores)), key=scores.__getitem__)
        if len(scores) >= budget or (deadline and perf_counter() >= deadline):
            break
        target = min(budget, len(scores) + 24)
        # Continue promising branches, retaining at least two distinct lineups when possible.
        beam = []
        while len(candidates) < target:
            if not beam:
                available = [i for i in order if i not in exhausted]
                if not available:
                    break
                diverse = {}
                for i in available:
                    diverse.setdefault(origins[i], i)
                beam = list(dict.fromkeys(available[:3] + list(diverse.values())[:3]))
            for i in beam.copy():
                if i not in streams:
                    streams[i] = neighbors(candidates[i], choices, pos.equipment, pack.equip_limit, rng)
                for child in streams[i]:
                    previous = len(candidates)
                    add(child, origins[i])
                    if len(candidates) != previous:
                        break
                else:
                    beam.remove(i)
                    exhausted.add(i)
                    del streams[i]
                if len(candidates) >= target:
                    break
        if len(scores) == len(candidates):
            break

    final = {}
    for i in [*range(min(3, len(plans))), next(j for j, p in enumerate(plans) if not p.buy)]:
        final[signature(plans[i])] = (i, plans[i])
    for i in order[:8]:
        final[signature(candidates[i])] = (origins[i], candidates[i])
    entries = list(final.values())
    jobs = [(i, p) for i, (_, p) in enumerate(entries)]
    ref = pool.run(jobs, SEEDS)
    calibration = {}
    if pool.paths:
        try:
            calibration = compare(ref, pool.run(jobs, SEEDS, "Rust"))
        except Exception as error:
            pool.note = f"Rust 对照失败 · {error}"
    groups = [[r for r in ref if r.index == i] for i, _ in jobs]
    best = min(range(len(entries)), key=lambda i: (rank(groups[i]), entries[i][1].cost))
    origin, plan = entries[best]
    return SearchResult(rescore(pack, pos, plan), origin, len(scores), engine, perf_counter()-start,
                        groups[0], groups[best], calibration, len(entries), pool.note)
