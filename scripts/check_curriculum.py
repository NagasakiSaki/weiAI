"""Small paired ablation: same budgets, different restart sampling."""
import csv
import json
import random
from pathlib import Path
from weiai.curriculum import examine, training_seeds, learn, experiment
from weiai.future import research_binary
from weiai.solo import ProtocolSimulator, Arena


def main():
    directory = Path("runs/future/restarts")
    directory.mkdir(parents=True,exist_ok=True)
    params = dict(samples=2,width=3)
    policies = {}
    with ProtocolSimulator(binary=research_binary()) as sim:
        arena = Arena(sim)
        for name in ("uniform","lesson"):
            cases = []
            for seed in training_seeds(16,65742,name=="uniform"):
                file = directory/f"{seed}.json"
                if file.exists():
                    case = json.loads(file.read_bytes())
                else:
                    case = examine(arena,seed,back=1,**params)
                    file.write_text(json.dumps(case,ensure_ascii=False),encoding="utf8")
                cases.append(case)
            policies[name] = dict(params,table=learn(cases))
            print(name,len(cases),len(policies[name]["table"]),flush=True)
        seeds = random.Random(65742).sample(range(1900000000,2100000000),16)
        with open("reports/M65-restarts.csv","w",encoding="utf-8-sig",newline="") as f:
            w = csv.writer(f)
            w.writerow(["seed","policy","win","passed","boss","fraction","overrides"])
            for seed in seeds:
                for name,c in policies.items():
                    row = experiment(arena,seed,"future",c)
                    events = json.loads(row["search"])
                    w.writerow([seed,name,row["win"],row["passed"],row["boss"],row["fraction"],
                                sum(x["kind"]=="回溯经验" for x in events)])
                f.flush()
                print(seed,flush=True)


if __name__=="__main__":
    main()
