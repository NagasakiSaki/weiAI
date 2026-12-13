"""Fixed-seed whole-match tournaments and paired boss comparisons."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
from time import perf_counter
from weiai.solo import chunk, paired, worker_limit, paths, MODE
from weiai.operations import LINES


def stats(rows):
    limits = json.loads((paths()[1]/"season"/"bosses.json").read_bytes())
    for name in sorted({g["policy"] for g in rows}):
        games = [g for g in rows if g["policy"] == name]
        wins = [g["seed"] for g in games if g["result"]["victory"]]
        bosses = [w for g in games for w in g["rounds"] if w.get("control")]
        ratios = [w["stats"]["bossDamage"]/limits[w["boss"]]["bloodByMode"][MODE] for w in bosses]
        print(name, len(games), "passed", round(sum(g["result"]["roundsPassed"] for g in games)/len(games),2),
              "boss", len(bosses), "avg%", round(100*sum(ratios)/max(1,len(ratios)),2),
              "max%",round(100*max(ratios,default=0),2), "wins",wins,flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("lines",nargs="+", choices=LINES)
    parser.add_argument("--start",type=int,default=21)
    parser.add_argument("--count",type=int,default=8)
    parser.add_argument("--paired",action="store_true")
    args = parser.parse_args()
    seeds = range(args.start, args.start+args.count)
    start = perf_counter()
    n = worker_limit()
    if args.paired:
        if len(args.lines)!=1:
            parser.error("paired requires one line")
        rows = paired(seeds,n,line=args.lines[0],ablate=True)
    else:
        jobs = [(s,line,True) for s in seeds for line in args.lines]
        with ProcessPoolExecutor(n) as pool:
            rows = [g for batch in pool.map(chunk,[jobs[i::n] for i in range(n)]) for g in batch]
    args.output.parent.mkdir(exist_ok=True,parents=True)
    with args.output.open("w", encoding="utf8") as out:
        for game in rows:
            print(json.dumps(game,ensure_ascii=False,separators=(",",":")),file=out)
    print(n, "workers",round(perf_counter()-start,2),"seconds")
    stats(rows)


if __name__=="__main__":
    main()
