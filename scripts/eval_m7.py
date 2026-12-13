"""Frozen 1,024-seed paired blind evaluation: M6.5 Future vs M7 trained model."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
import hashlib
import json
from multiprocessing.util import Finalize
from pathlib import Path
import random
from time import perf_counter

from scripts.future_eval import panel
from scripts.research import summarize
from simulator import ProtocolSimulator
from simulator.runtime import solo_mode, SOLO_DIFFICULTY
from weiai.analyzer import classify_failure, extract_telemetry, summarize_failures
from weiai.curriculum import learned_policy
from weiai.future import Future, research_binary
from weiai.quality import compute_behavior_divergence, mcnemar_exact, wilson_interval
from weiai.solo import Arena


def _init_eval(model_payload, difficulty=SOLO_DIFFICULTY):
    global _arena, _model
    _model = model_payload
    sim = ProtocolSimulator(binary=research_binary())
    sim.start()
    Finalize(None, sim.shutdown, exitpriority=10)
    _arena = Arena(sim,solo_mode(difficulty))


def _eval_pair(seed: int) -> dict:
    from weiai.strategy_v2 import AdaptiveFuture

    g_base = _arena.play(seed, "future", controls=False)
    r_base = summarize(_arena, g_base, seed, "m65_future")
    r_base["telemetry"] = extract_telemetry(_arena, g_base)
    r_base["failure"] = classify_failure(r_base)
    r_base["action_hash"] = hashlib.sha1(
        json.dumps([[w["round"], w["actions"]] for w in g_base["rounds"]], separators=(",", ":")).encode()
    ).hexdigest()[:12]

    def m7_factory(stage):
        cp = (_model or {}).get("checkpoint") or {}
        champ = cp.get("champion") or {}
        pref = learned_policy(champ) if champ and "_m7" not in champ else None
        return AdaptiveFuture(
            _arena.catalog,
            _arena.tables,
            stage,
            genome=cp.get("genome"),
            value_model=cp.get("value_model"),
            preference=pref,
        )

    g_m7 = _arena.play(seed, "m7_adaptive", controls=False, factory=m7_factory)
    r_m7 = summarize(_arena, g_m7, seed, "m7_adaptive")
    r_m7["telemetry"] = extract_telemetry(_arena, g_m7)
    r_m7["failure"] = classify_failure(r_m7)
    r_m7["action_hash"] = hashlib.sha1(
        json.dumps([[w["round"], w["actions"]] for w in g_m7["rounds"]], separators=(",", ":")).encode()
    ).hexdigest()[:12]

    return {"mode": _arena.mode, "seed": seed, "m65": r_base, "m7": r_m7}


def load_active_model(db_path: Path, difficulty=SOLO_DIFFICULTY) -> dict | None:
    if not db_path.is_file():
        return None
    from weiai.lab import Lab
    lab = Lab(db_path,difficulty)
    try:
        return lab.active_model() or lab.best_model()
    finally:
        lab.db.close()


def summarize_paired(pairs: list[dict], elapsed: float) -> dict:
    base_rows = [p["m65"] for p in pairs]
    m7_rows = [p["m7"] for p in pairs]
    n = len(pairs)

    def agg(rows):
        wins = sum(r["win"] for r in rows)
        bosses = [r for r in rows if r["boss"]]
        early = sum(1 for r in rows if not r["win"] and r["passed"] < 10)
        late = sum(1 for r in rows if not r["win"] and 10 <= r["passed"] <= 13 and not r["boss"])
        return {
            "n": n,
            "wins": wins,
            "winRate": round(100.0 * wins / max(1, n), 2),
            "wilsonCI": [round(100.0 * x, 2) for x in wilson_interval(wins, n)],
            "bosses": len(bosses),
            "bossArrivalRate": round(100.0 * len(bosses) / max(1, n), 2),
            "conditionalBossWinRate": round(100.0 * wins / max(1, len(bosses)), 2),
            "meanBossDamage": round(100.0 * sum(r["fraction"] for r in bosses) / max(1, len(bosses)), 2),
            "avgRounds": round(sum(r["passed"] for r in rows) / max(1, n), 2),
            "earlyDeaths": early,
            "lateDeaths": late,
            "meanSeconds": round(sum(r["seconds"] for r in rows) / max(1, n), 3),
        }

    rescued = sum(1 for p in pairs if p["m7"]["win"] and not p["m65"]["win"])
    regressed = sum(1 for p in pairs if p["m65"]["win"] and not p["m7"]["win"])
    div = compute_behavior_divergence(base_rows, m7_rows)
    return {
        "m65_future": agg(base_rows),
        "m7_adaptive": agg(m7_rows),
        "rescued": rescued,
        "regressed": regressed,
        "netGainWins": rescued - regressed,
        "mcnemarP": round(mcnemar_exact(rescued, regressed), 6),
        "behaviorDivergenceRate": round(div * 100.0, 2),
        "elapsedSeconds": round(elapsed, 2),
        "failures": summarize_failures(m7_rows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path)
    parser.add_argument("--difficulty", type=int, choices=range(1,21), default=SOLO_DIFFICULTY)
    parser.add_argument("--count", type=int, default=1024)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    seeds = panel()[: args.count]
    mode = solo_mode(args.difficulty)
    args.out = args.out or Path(f"reports/M81-solo{args.difficulty}-paired")
    model = load_active_model(args.db,args.difficulty) if args.db else None
    print(f"Loaded model: {model['id'] if model else 'default M7 AdaptiveFuture'} | evaluating {len(seeds)} frozen seeds with {args.workers} workers", flush=True)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    journal = args.out.with_suffix(".jsonl")
    done: dict[int, dict] = {}
    if journal.exists():
        for line in journal.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                if rec.get("mode") != mode:
                    raise ValueError("incompatible evaluation journal")
                done[int(rec["seed"])] = rec

    todo = [s for s in seeds if s not in done]
    t0 = perf_counter()
    if todo:
        with ProcessPoolExecutor(args.workers, initializer=_init_eval, initargs=(model,args.difficulty)) as pool, journal.open("a", encoding="utf-8") as log:
            for rec in pool.map(_eval_pair, todo):
                done[rec["seed"]] = rec
                print(json.dumps(rec, ensure_ascii=False), file=log, flush=True)
                if len(done) % 64 == 0:
                    w65 = sum(v["m65"]["win"] for v in done.values())
                    wm7 = sum(v["m7"]["win"] for v in done.values())
                    print(f"[{len(done)}/{len(seeds)}] M6.5={w65} vs M7={wm7} ({perf_counter()-t0:.1f}s)", flush=True)

    ordered = [done[s] for s in seeds]
    summary = summarize_paired(ordered, perf_counter() - t0)
    summary["modelId"] = model["id"] if model else None
    summary["mode"] = mode
    summary["count"] = len(ordered)

    args.out.with_suffix(".json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    with args.out.with_suffix(".csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["种子", "地图", "M65通过", "M7通过", "M65通关", "M7通关", "M65Boss", "M7Boss", "M65削血", "M7削血", "M7主死因", "行为变化"])
        for p in ordered:
            a, b = p["m65"], p["m7"]
            w.writerow([
                p["seed"], a["stage"], a["passed"], b["passed"], a["win"], b["win"],
                a["boss"], b["boss"], a["fraction"], b["fraction"],
                (b.get("failure") or {}).get("primaryLabel", ""),
                int(a.get("action_hash") != b.get("action_hash")),
            ])
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
