"""Validate paired ledgers before aggregating them. Write one CSV row per seed."""
import argparse
import csv
import json
from pathlib import Path

from simulator.runtime import CORE_SHA256, GAME_VERSION
from weiai.solo import MODE, summary


def collect(files):
    pairs = {}
    for path in files:
        with path.open(encoding="utf8") as stream:
            for line in stream:
                row = json.loads(line)
                if (row["digest"], row["version"], row["mode"]) != (CORE_SHA256, GAME_VERSION, MODE):
                    raise ValueError("数据指纹、赛季或规程不符")
                group = pairs.setdefault(row["seed"], {})
                if row["policy"] in group or row["result"]["simErrors"]:
                    raise ValueError("同策略种子重复或模拟错误")
                group[row["policy"]] = row
    if not pairs or any(set(pair) != {"v2", "roster"} for pair in pairs.values()):
        raise ValueError("缺少完整的配对结果")
    return pairs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--csv", type=Path, required=True)
    args = parser.parse_args()
    groups = collect(args.files)
    rows = [g for pair in groups.values() for g in pair.values()]
    stats = summary(rows)
    for policy in ("v2", "roster"):
        normal = [w for g in rows if g["policy"] == policy for w in g["rounds"] if not w["boss"]]
        stats[policy]["normal"] = len(normal)
        stats[policy]["normalLeaks"] = sum(w["stats"]["leaks"] for w in normal)
    print(json.dumps(stats))
    with args.csv.open("w", encoding="utf-8-sig", newline="") as stream:
        out = csv.writer(stream)
        out.writerow(["种子", "地图", "V2通过", "新版通过", "共同普通波次", "V2共同漏怪", "新版共同漏怪",
                      "V2合成", "新版合成", "V2装备合成", "新版装备合成", "V2穿戴", "新版穿戴",
                      "Boss及到达策略", "同起点V2总伤害", "同起点新版总伤害"])
        for seed, pair in sorted(groups.items()):
            games = [pair["v2"], pair["roster"]]
            p = summary(games)["paired"]
            bosses = [w["boss"]+"/"+g["policy"] for g in games for w in g["rounds"] if "control" in w]
            out.writerow([seed, games[0]["stage"], *(g["result"]["roundsPassed"] for g in games),
                          p["common"], *p["leaks"],
                          *(g["stats"][k] for k in ("merges", "itemMerges", "itemsEquipped") for g in games),
                          "、".join(bosses), *(p["bossDamage"] if bosses else ("", ""))])


if __name__ == "__main__":
    main()
