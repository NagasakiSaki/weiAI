"""Compare two fixed policies on the same independent random seeds."""
import argparse
import csv
from collections import Counter
from math import comb
from pathlib import Path
from statistics import mean

from scripts.report_operations import wilson
from scripts.select_policy import load_results


def failure(row):
    if int(row["win"]):
        return "通关"
    if not row["boss"]:
        return f"第{int(row['passed'])+1}轮出局"
    return row["boss"] + (" 削血不足一半" if float(row["fraction"]) < .5 else " 削血至少一半")


def compare(before, after, output):
    a,b = [load_results(p,"test") for p in (before,after)]
    if len(a)!=1 or len(b)!=1:
        raise ValueError("expected one frozen policy per file")
    left,right = next(iter(a.values())),next(iter(b.values()))
    if left.keys()!=right.keys() or any(left[s]["stage"]!=right[s]["stage"] for s in left):
        raise ValueError("unpaired seeds or maps")
    changes = Counter(int(right[s]["win"])-int(left[s]["win"]) for s in left)
    n = changes[1]+changes[-1]
    p = min(1.,2*sum(comb(n,i) for i in range(min(changes[-1],changes[1])+1))/2**n)
    print("paired",dict(changes),"McNemar exact",round(p,5))
    for policy,games in (next(iter(a.items())),next(iter(b.items()))):
        data = list(games.values())
        bosses = [r for r in data if r["boss"]]
        wins = sum(int(r["win"]) for r in data)
        print(policy, "outcomes", Counter(map(failure, data)).most_common())
        print(policy, "wins", wins, "CI",wilson(wins,len(data)), "boss",len(bosses),
              "mean passes",mean(int(r["passed"]) for r in data),
              "mean boss fraction",mean(float(r["fraction"]) for r in bosses) if bosses else None,
              "hidden",sum(int(r["hidden"]) for r in data),"extra",sum(int(r["extra"]) for r in data))
    with output.open("w",encoding="utf-8-sig",newline="") as out:
        w=csv.writer(out)
        w.writerow(["种子","地图","旧版通过","新版通过","旧版通关","新版通关","旧版Boss","新版Boss",
                    "旧版削血占比","新版削血占比","新版层数","新版升四","新版升五","新版末轮路线","隐藏通过",
                    "旧版结局","新版结局"])
        for s in sorted(left):
            x,y=left[s],right[s]
            w.writerow([s,x["stage"],*(r[k] for k in ("passed","win","boss","fraction") for r in (x,y)),
                        *(y[k] for k in ("layers","level4","level5","route","extra")),failure(x),failure(y)])


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("before","after","output"):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    compare(args.before,args.after,args.output)
