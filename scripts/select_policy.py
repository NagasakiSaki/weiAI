"""Successive screening from development data; refuse any test seed in policy selection."""
from pathlib import Path
import argparse
import csv
from collections import defaultdict
from statistics import mean

from simulator.runtime import CORE_SHA256
from scripts.research import sample, tournament, worker_limit


def load_results(path, split):
    results = defaultdict(dict)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            seed = int(row["seed"])
            group = results[row["policy"]]
            if row["digest"] != CORE_SHA256 or seed in group:
                raise ValueError("unknown data digest or duplicate seed")
            group[seed] = row
    if not results:
        raise ValueError("no matches")
    seeds = set(sample(split,len(next(iter(results.values())))))
    if any(set(group) != seeds for group in results.values()):
        raise ValueError("unpaired results or incorrect split")
    for seed in seeds:
        if len({g[seed]["stage"] for g in results.values()}) > 1:
            raise ValueError("maps differ")
    return results


def shortlist(path, keep):
    scores = {}
    for name, group in load_results(path,"train").items():
        if name != "pivot":
            scores[name] = tuple(mean(float(row[k]) for row in group.values())
                                 for k in ("win","fraction","passed"))
    return sorted(scores,key=scores.get,reverse=True)[:keep]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("training",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--keep",type=int,default=3)
    parser.add_argument("--count",type=int,default=48)
    parser.add_argument("--workers",type=int,default=worker_limit())
    args = parser.parse_args()
    if not 1 <= args.keep <= 32 or not 1 <= args.count <= 4096 or not 1 <= args.workers <= 6:
        parser.error("invalid tournament settings")
    finalists = shortlist(args.training,args.keep)
    if not finalists:
        parser.error("missing challengers")
    print("shortlist",finalists,flush=True)
    rank = tournament(sample("select",args.count),finalists,args.workers,args.output)
    print("selected",rank[0])


if __name__ == "__main__":
    main()
