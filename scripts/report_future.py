"""Validate a frozen pair of independent regulation-20 runs and emit comparable counts."""
from collections import Counter
import csv
import json
from math import comb
from pathlib import Path
from statistics import mean,median,quantiles
from simulator.runtime import CORE_SHA256
from scripts.future_eval import panel
from scripts.report_operations import wilson


def read(folder,name):
    with (folder/(name+".csv")).open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    indexed = {int(r["seed"]):r for r in rows}
    if len(rows)!=len(indexed) or set(indexed)!=set(panel()):
        raise ValueError("unexpected, incomplete or duplicated seed list")
    if any(r["digest"]!=CORE_SHA256 or r["policy"]!=name or r["win"] not in {"0","1"} for r in rows):
        raise ValueError("invalid version or policy")
    return indexed


def summary(rows):
    n = len(rows)
    bosses = [r for r in rows if r["boss"]]
    wins = sum(int(r["win"]) for r in rows)
    return dict(n=n,wins=wins,interval=wilson(wins,n),bosses=len(bosses),
                conditional=wins/len(bosses),meanDamage=mean(float(r["fraction"]) for r in bosses),
                rounds=mean(int(r["passed"]) for r in rows),hidden=sum(int(r["hidden"]) for r in rows),
                extra=sum(int(r["extra"]) for r in rows),early=sum(int(r["passed"])<10 for r in rows),
                late=sum(10<=int(r["passed"])<13 for r in rows),
                meanSeconds=mean(float(r["seconds"]) for r in rows))


def report(folder=Path("runs/future"),dest=Path("reports/M65-paired.csv")):
    left,right = [read(folder,k) for k in ("capital","future")]
    if any(r["stage"]!=right[s]["stage"] for s,r in left.items()):
        raise ValueError("unpaired maps")
    changes = Counter(int(right[s]["win"])-int(r["win"]) for s,r in left.items())
    n = changes[1]+changes[-1]
    p = min(1,2*sum(comb(n,i) for i in range(min(changes[-1],changes[1])+1))/2**n)
    stats = Counter()
    latencies = []
    with dest.open("w",encoding="utf-8-sig",newline="") as f:
        w = csv.writer(f)
        w.writerow(["种子","地图","旧版通过","新版通过","旧版通关","新版通关","旧版Boss","新版Boss",
                    "旧版削血占比","新版削血占比","推演分支","战斗改选","运营改选","新版隐藏通过"])
        for seed in sorted(left):
            a,b=left[seed],right[seed]
            events=json.loads(b["search"])
            branches=sum(x["samples"]*len(x["actions"]) for x in events)
            stats["branches"]+=branches
            for e in events:
                k=e["kind"]
                stats[k]+=1
                stats[k+"改选"]+=bool(e["winner"])
                if "seconds" in e:
                    latencies.append(e["seconds"])
            w.writerow([seed,a["stage"],*(r[k] for k in ("passed","win","boss","fraction") for r in (a,b)),
                       branches,*(sum(x["kind"]==k and bool(x["winner"]) for x in events)
                                   for k in ("战斗","运营")),b["extra"]])
    result=dict(capital=summary(left.values()),future=summary(right.values()),rescues=changes[1],
                losses=changes[-1],p=p,events=dict(stats),p50=median(latencies),
                p95=quantiles(latencies,n=100)[94])
    dest.with_suffix(".json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    print(result)


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--out",type=Path,default=Path("runs/future-replication"))
    report(parser.parse_args().out)
