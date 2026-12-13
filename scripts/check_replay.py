"""Audit a balanced set of historical seeds and export public continuations."""
import json
import csv
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from scripts import future_eval
from weiai.curriculum import examine, group, records, learn


def audit(seed):
    case = examine(future_eval.arena,seed,back=1+seed%3,samples=2,width=3)
    expected = records()[seed]
    assert case["stage"]==expected["地图"]
    assert case["original"]==int(expected["新版通关"])
    assert case["served"]==min(14,int(expected["新版通过"])+1)
    return case


if __name__=="__main__":
    root = Path("runs/future")
    root.mkdir(exist_ok=True,parents=True)
    groups = records()
    seeds = [s for name in ("前期","后期","Boss","胜局") for s in
             [k for k,r in groups.items() if group(r)==name][:8]]
    out = []
    with ProcessPoolExecutor(2,initializer=future_eval.init) as pool:
        for case in pool.map(audit,seeds):
            out.append(case)
            (root/f"case-{case['seed']}.json").write_text(json.dumps(case,ensure_ascii=False),encoding="utf8")
            print(len(out),case["seed"],flush=True)
    with Path("reports/M65-replay.csv").open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f)
        w.writerow(["种子","原局分组","回退到轮","原路线一致","决策序号","候选","采样数","推荐","候选评分"])
        for c in out:
            l = c["lesson"] or {}
            w.writerow([c["seed"],group(groups[c["seed"]]),c["turn"],c["verified"],l.get("decision"),
                        " / ".join(l.get("names",[])),l.get("samples",0),l.get("selected"),l.get("scores")])
    print(learn(out))
