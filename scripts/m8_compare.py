"""Replay both frozen strategies on a development slice. No training or model writes."""
import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor
from multiprocessing.util import Finalize
from pathlib import Path

from scripts.future_eval import panel
from scripts import eval_m7
from simulator import ProtocolSimulator
from simulator.runtime import SOLO_DIFFICULTY, solo_mode, DEFAULT_DATA, file_sha256
from weiai.solo import Arena
from weiai.future import research_binary


def init(binary,mode):
    sim = ProtocolSimulator(binary=binary, data=DEFAULT_DATA)
    sim.start()
    Finalize(None, sim.shutdown, exitpriority=10)
    eval_m7._arena = Arena(sim,mode)
    eval_m7._model = None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--binary", type=Path, default=research_binary())
    parser.add_argument("--workers", type=int, choices=range(1,7), default=3)
    parser.add_argument("--count", type=int, choices=range(1,1025), default=16, metavar="N")
    parser.add_argument("--difficulty", type=int, choices=range(1,21), default=SOLO_DIFFICULTY)
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    data = dict(mode=solo_mode(args.difficulty), binary=file_sha256(args.binary),
                settings={k:os.environ[k] for k in ("SIMCORE_SOLO_SCALE","SIMCORE_COMBAT_TIME_SCALE")
                          if k in os.environ}, games=[])
    with ProcessPoolExecutor(args.workers, initializer=init, initargs=(args.binary, data["mode"])) as pool:
        for pair in pool.map(eval_m7._eval_pair, panel()[:args.count]):
            item = {"seed":pair["seed"]}
            for policy in ("m65","m7"):
                item[policy] = {k:pair[policy][k] for k in
                                ("stage","win","passed","boss","fraction","action_hash")}
            data["games"].append(item)
            args.out.write_text(json.dumps(data,indent=2),encoding="utf8")
    for p in ("m65","m7"):
        print(p, sum(r[p]["win"] for r in data["games"]), "/", args.count)


if __name__ == "__main__":
    main()