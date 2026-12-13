"""Reproducible CPU tournaments. Disjoint train, selection and blind seed ranges."""
import argparse
import csv
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from random import Random
from statistics import mean
from time import perf_counter

from simulator import ProtocolSimulator
from weiai.solo import Arena, paths, worker_limit, MODE
from scripts.report_operations import wilson


def sample(split, count):
    offset = {"train": 100000, "select": 200000, "test": 300000}[split]
    return Random(offset).sample(range(offset, offset + 100000), 4096)[:count]


def evaluate_one(arena, seed, policy):
    g = arena.play(seed, policy, controls=False)
    return summarize(arena,g,seed,policy)


def summarize(arena,g,seed,policy):
    result = g["result"]
    last = g["rounds"][min(len(g["rounds"]),14)-1]
    hp = arena.tables["bosses"][last["boss"]]["bloodByMode"][arena.mode] if last["boss"] else 0
    row = dict(seed=seed, policy=policy, stage=g["stage"], passed=result["roundsPassed"],
                     boss=last["boss"] or "", win=int(result["victory"]),
                     hidden=int(result["hiddenReached"]), extra=int(result["hiddenCleared"]),
                     fraction=round(last["stats"]["bossDamage"]/hp,6) if hp else 0,
                     layers=int(last["operation"]["layers"]), lp=last["lp"], seconds=round(g["elapsed"],3),
                     route=last["operation"].get("route",""), digest=g["digest"],
                     level4=next((w["round"] for w in g["rounds"] if w["shopLevel"]>=4),0),
                     level5=next((w["round"] for w in g["rounds"] if w["shopLevel"]>=5),0))


    if policy=="future" or g.get("search"):
        row.update(search=json.dumps(g["search"],ensure_ascii=False,separators=(",",":")))
    return row


def evaluate(jobs):
    binary, data = paths()
    if any(p=="future" for _,p in jobs):
        from weiai.future import research_binary
        binary = research_binary()
    rows = []
    with ProtocolSimulator(binary=binary, data=data) as sim:
        arena = Arena(sim)
        for seed, policy in jobs:
            rows.append(evaluate_one(arena, seed, policy))
    return rows


def tournament(seeds, policies, workers, dest):
    start = perf_counter()
    jobs = [(s,p) for p in policies for s in seeds]
    n = min(workers, len(jobs))
    # Rotate submission order so all workers see every strategy.
    Random(51).shuffle(jobs)
    with ProcessPoolExecutor(n) as pool:
        results = [r for group in pool.map(evaluate,[jobs[i::n] for i in range(n)]) for r in group]
    if len({(r["seed"],r["policy"]) for r in results}) != len(jobs):
        raise ValueError("duplicate seed or policy")
    results.sort(key=lambda x:(x["seed"],x["policy"]))
    dest.parent.mkdir(parents=True,exist_ok=True)
    with dest.open("w",encoding="utf-8-sig",newline="") as stream:
        w = csv.DictWriter(stream,fieldnames=results[0])
        w.writeheader()
        w.writerows(results)
    print(n, "workers",len(jobs),"matches",round(perf_counter()-start,2),"seconds")
    scores = {}
    for p in policies:
        games = [r for r in results if r["policy"] == p]
        bosses = [r for r in games if r["boss"]]
        wins = sum(r["win"] for r in games)
        damage = mean(r["fraction"] for r in games)
        passed = mean(r["passed"] for r in games)
        scores[p] = (wins, damage, passed)
        print(p, "wins", wins, "boss",len(bosses),"passed",round(passed,2),
              "damage/all",round(damage,3),"CI",tuple(round(x,3) for x in wilson(wins,len(games))))
    return sorted(policies,key=scores.get,reverse=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("policies",nargs="+")
    parser.add_argument("--count",type=int,default=32)
    parser.add_argument("--workers",type=int,default=worker_limit())
    parser.add_argument("--split",choices=("train","select","test"),default="train")
    args = parser.parse_args()
    if not 1 <= args.count <= 4096 or not 1 <= args.workers <= 6:
        parser.error("invalid count or workers")
    tournament(sample(args.split,args.count),args.policies,args.workers,args.output)


if __name__=="__main__":
    main()
