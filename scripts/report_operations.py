"""Audit paired solo-13 strategy runs, including the separate boss preparation forks."""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from statistics import mean
from math import sqrt
from weiai.solo import MODE, GAME_VERSION, CORE_SHA256, paths


def wilson(wins, n):
    z = 1.96
    p = wins/n
    center = (p + z*z/(2*n))/(1+z*z/n)
    half = z*sqrt(p*(1-p)/n+z*z/(4*n*n))/(1+z*z/n)
    return (max(0.,center-half), min(1.,center+half))


def analyze(source, destination, line):
    pairs = {}
    limits = json.loads((paths()[1]/"season"/"bosses.json").read_bytes())
    for raw in source.read_text(encoding="utf8").splitlines():
        game = json.loads(raw)
        if (game["version"], game["digest"], game["mode"]) != (GAME_VERSION, CORE_SHA256, MODE):
            raise ValueError("数据或版本不匹配")
        group = pairs.setdefault(game["seed"], {})
        if game["policy"] in group or game["result"]["simErrors"]:
            raise ValueError("重复记录或模拟错误")
        group[game["policy"]] = game
    if not pairs or any(set(g) != {"roster", line} for g in pairs.values()):
        raise ValueError("缺少对应策略")
    comparison = Counter()
    common, bosses, gaps, ablation = [], [], [], []
    for seed, pair in sorted(pairs.items()):
        a, b = pair["roster"], pair[line]
        if a["stage"] != b["stage"]:
            raise ValueError("地图不同")
        gap = b["result"]["roundsPassed"]-a["result"]["roundsPassed"]
        gaps.append(gap)
        comparison[(gap>0)-(gap<0)] += 1
        for x,y in zip(a["rounds"], b["rounds"]):
            if not x["boss"] and not y["boss"] and all(
                x[k]==y[k] for k in ("round","template","limit","spawns","routes","extraRoutes","overrides")
            ):
                common.append((x["stats"]["leaks"], y["stats"]["leaks"]))
        for policy,g in pair.items():
            for w in g["rounds"]:
                if not w.get("control"):
                    continue
                other = w["control"]
                hits = {policy:w["stats"]["bossDamage"],other["policy"]:other["damage"]}
                hp = limits[w["boss"]]["bloodByMode"][MODE]
                for pool,damage in [(w["pool"],hits[policy]),(other["pool"],other["damage"])]:
                    if pool.get("maxHp",hp) != hp or (not pool and abs(damage-hp) > .01):
                        raise ValueError("Boss 血量上限不同")
                bosses.append((seed,policy,w["boss"],hp,round(hits["roster"],3),round(hits[line],3)))
                if "generic" in w:
                    ablation.append((seed,w["boss"],hp,round(w["generic"]["damage"],3),
                                     round(w["stats"]["bossDamage"],3)))
    print("paired",len(gaps),comparison,"same waves",len(common),list(map(sum,zip(*common))))
    for policy in ("roster",line):
        games = [p[policy] for p in pairs.values()]
        wins = [g["seed"] for g in games if g["result"]["victory"]]
        final = [w for g in games for w in g["rounds"] if w.get("control")]
        print(policy,"average",mean(g["result"]["roundsPassed"] for g in games),
              "boss",len(final),"wins",wins,"95%",wilson(len(wins),len(games)))
        print("normal rounds",sum(not w["boss"] for g in games for w in g["rounds"]),
              "leaks",sum(g["stats"]["leaks"] for g in games))
    if bosses:
        print("boss starts", len(bosses),"better",sum(b[5]>b[4] for b in bosses))
        for k in [4,5]:
            print("damage",sum(b[k] for b in bosses),"mean fraction",mean(b[k]/b[3] for b in bosses))
    if ablation:
        print("placement", len(ablation), "better",sum(b[4]>b[3] for b in ablation))
        for k in [3,4]:
            print("average",mean(b[k]/b[2] for b in ablation),"clears",sum(b[k]>=b[2] for b in ablation))
        with destination.with_suffix(".placement.csv").open("w",encoding="utf-8-sig",newline="") as stream:
            out=csv.writer(stream)
            out.writerow(["种子","Boss","血池上限","普通路线站位","Boss专项站位"])
            out.writerows(ablation)
    with destination.open("w",encoding="utf-8-sig",newline="") as stream:
        out=csv.writer(stream)
        out.writerow(["种子","地图","原通过","新通过","原通关","新通关","新策略Boss","Boss伤害","血池上限",
                      "第4级回合","第5级回合","第6级回合","最后休整层数"])
        for seed,pair in sorted(pairs.items()):
            a,b=pair["roster"],pair[line]
            w=next((x for x in b["rounds"] if x.get("control")),b["rounds"][-1])
            out.writerow([seed,a["stage"],a["result"]["roundsPassed"],b["result"]["roundsPassed"],
                          a["result"]["victory"],b["result"]["victory"],w["boss"],w["stats"]["bossDamage"],
                          limits[w["boss"]]["bloodByMode"][MODE] if w["boss"] else "",*(next((v["round"] for v in b["rounds"] if v["shopLevel"]>=k),
                                                        "") for k in [4,5,6]),w["operation"]["layers"]])
    with destination.with_suffix(".boss.csv").open("w",encoding="utf-8-sig",newline="") as stream:
        out=csv.writer(stream)
        out.writerow(["种子","到达策略","Boss","血池上限","M4.3伤害","运营策略伤害"])
        out.writerows(bosses)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("destination",type=Path)
    parser.add_argument("--line",default="pivot")
    args=parser.parse_args()
    analyze(args.source,args.destination,args.line)
