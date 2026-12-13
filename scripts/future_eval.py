"""Frozen independent panel for fair rollout evaluation."""
import argparse
import csv
import hashlib
import json
from time import perf_counter
from concurrent.futures import ProcessPoolExecutor
from scripts.research import evaluate_one
from weiai.solo import Arena, ProtocolSimulator, paths
from weiai.future import research_binary
from multiprocessing.util import Finalize
import random
from pathlib import Path
from scripts.research import tournament, sample


def panel():
    return random.Random(731915).sample(range(1600000000, 1900000000), 1024)


def init():
    global arena
    sim = ProtocolSimulator(binary=research_binary(),data=paths()[1])
    sim.start()
    Finalize(None,sim.shutdown,exitpriority=10)
    arena = Arena(sim)


def run_one(seed):
    return evaluate_one(arena,seed,"future")


def measure(seeds,workers,dest):
    dest.parent.mkdir(parents=True,exist_ok=True)
    journal = dest.with_suffix(".jsonl")
    rows = {}
    manifest = dest.with_suffix(".manifest.json")
    inputs = [Path(x) for x in ("weiai/future.py","weiai/horizon.py","weiai/operations.py",
                                 "weiai/roster.py","weiai/solo.py","simulator/scenario.rs",
                                 "environments/match.py","simulator/client.py")]+[research_binary()]
    signature = {"seeds":seeds,"hashes":{x.name:hashlib.sha256(x.read_bytes()).hexdigest() for x in inputs}}
    if journal.exists() and (not manifest.exists() or json.loads(manifest.read_bytes())!=signature):
        raise ValueError("运行记录的版本不匹配，请使用新的输出目录")
    manifest.write_text(json.dumps(signature),encoding="utf8")
    if journal.exists():
        for line in journal.read_text(encoding="utf8").splitlines():
            row = json.loads(line)
            if row["seed"] in rows:
                raise ValueError("duplicate journal entry")
            rows[row["seed"]]=row
    start = perf_counter()
    with ProcessPoolExecutor(workers,initializer=init) as pool, journal.open("a",encoding="utf8") as log:
        for r in pool.map(run_one,[s for s in seeds if s not in rows]):
            rows[r["seed"]]=r
            print(json.dumps(r,ensure_ascii=False),file=log,flush=True)
            if len(rows)%32==0:
                print(len(rows),round(perf_counter()-start,2),flush=True)
    assert set(rows)==set(seeds)
    with dest.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=rows[seeds[0]].keys())
        w.writeheader()
        w.writerows(rows[s] for s in seeds)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("policy", choices=["capital", "future"])
    p.add_argument("--workers",type=int,default=4)
    p.add_argument("--legacy",action="store_true")
    p.add_argument("--out",type=Path,default=Path("runs/future-replication"))
    args = p.parse_args()
    seeds = sample("test",256) if args.legacy else panel()
    dest = args.out / (("old-" if args.legacy else "")+args.policy+".csv")
    if args.policy=="future":
        measure(seeds,args.workers,dest)
    else:
        tournament(seeds,[args.policy],args.workers,dest)
    if args.legacy and args.policy=="capital":
        def read(file):
            with open(file,encoding="utf-8-sig") as f:
                return {r["seed"]:(r["stage"],r["passed"],r["win"],r["boss"]) for r in csv.DictReader(f)}
        if read(dest)!=read("runs/rtest.csv"):
            raise ValueError("baseline drift")
